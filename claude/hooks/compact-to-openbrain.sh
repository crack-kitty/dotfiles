#!/usr/bin/env bash
# compact-to-openbrain: PostCompact hook that saves every compaction summary to
# OpenBrain as one or more `fact` memories.
#
# Order of operations, each run:
#   1. Write the hook's input (it carries `compact_summary`) to the local state
#      directory before doing anything else, so nothing is lost.
#   2. Under a lock, turn new input into queue items and try to send every
#      queued item, oldest first. Anything that cannot be sent stays queued and
#      is retried on the next compaction (or `--flush`).
#   3. Exit 0 in every case, including machines with no OpenBrain access.
#
# Before sending, each summary goes through two scanners and every finding is
# replaced with [REDACTED:<rule>]: gitleaks (vendor token formats) and this
# script's own catcher (emails, phone numbers, SSNs, Luhn-valid card numbers,
# street addresses, dates of birth, private keys, URL credentials, bearer
# tokens, JWTs, password/secret/token/key values, and unlabeled high-entropy
# strings). If gitleaks is missing or fails, or a rescan by either scanner
# still matches, the item is not sent. Long summaries are split on
# line boundaries into parts that fit OpenBrain's 400-word body limit; the
# script checks that the parts add up to every word of the summary, so it
# never truncates. A duplicate warning from OpenBrain counts as "not saved":
# the item moves to rejected/ and the log says so.
#
# All runtime data lives outside this public repo, readable only by the user:
#   ${XDG_STATE_HOME:-$HOME/.local/state}/claude-compact/
#     incoming/      raw hook input, written first
#     queue/         items waiting to be sent (retried every run)
#     sent/          items fully saved, with the OpenBrain memory ids
#     rejected/      duplicates and write-gate refusals (not retried)
#     hook.log       one line per event; never contains summary text
#     config         url=<OpenBrain MCP URL>
#                    key_file=<file holding OPENBRAIN_MCP_ACCESS_KEY=...>
#                    (OPENBRAIN_MCP_URL / OPENBRAIN_MCP_ACCESS_KEY env vars win)
#     catcher-allow  optional: exact random-looking ids (one per line) that the
#                    high-entropy rule should not redact; nothing else is exempt
#     projects.conf  folder-to-project mapping, one per line:
#                      <folder> = <existing OpenBrain project>
#                      * = <existing project for unmapped folders>
#                    The longest matching folder wins. A project name that does
#                    not already exist in OpenBrain is never used: the item stays
#                    queued and the log says why. This script never creates one.
#
# Usage:
#   compact-to-openbrain.sh            hook mode (reads hook JSON on stdin)
#   compact-to-openbrain.sh --flush    retry the queue without new input
#   compact-to-openbrain.sh --status   show queue counts and recent log lines
set -u
umask 077

[[ -n "${HOME:-}" || -n "${CLAUDE_COMPACT_STATE_DIR:-}" || -n "${XDG_STATE_HOME:-}" ]] || exit 0
STATE="${CLAUDE_COMPACT_STATE_DIR:-${XDG_STATE_HOME:-${HOME:-}/.local/state}/claude-compact}"
mode="${1:-hook}"

mkdir -p "$STATE/incoming" "$STATE/queue" "$STATE/sent" "$STATE/rejected" 2>/dev/null || exit 0
chmod 700 "$STATE" "$STATE/incoming" "$STATE/queue" "$STATE/sent" "$STATE/rejected" 2>/dev/null || true

if [[ "$mode" == "hook" ]]; then
  incoming="$STATE/incoming/$(date -u +%Y%m%dT%H%M%SZ)-$$.json"
  cat > "$incoming.tmp" 2>/dev/null || true
  if [[ -s "$incoming.tmp" ]]; then mv -f "$incoming.tmp" "$incoming"; else rm -f "$incoming.tmp"; fi
fi

command -v python3 >/dev/null 2>&1 || {
  printf '%s python3 not found; input kept in incoming/\n' "$(date -u +%FT%TZ)" >> "$STATE/hook.log" 2>/dev/null
  exit 0
}

timeout_bin="$(command -v timeout 2>/dev/null || true)"
runner=(python3 -I -c)
[[ -n "$timeout_bin" ]] && runner=("$timeout_bin" --kill-after=5s 100s python3 -I -c)

"${runner[@]}" "$(cat <<'PY'
import datetime
import fcntl
import glob
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

STATE, MODE = sys.argv[1], sys.argv[2]
LOG = os.path.join(STATE, "hook.log")
BODY_MAX_WORDS = 400
HTTP_TIMEOUT = 15
RUN_BUDGET_SECONDS = 60
TAGS = ["session-summary", "compaction"]
STARTED = time.monotonic()

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo("America/New_York")
except Exception:  # missing tzdata: fall back to the machine's zone
    LOCAL_TZ = None


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def log(message):
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{now_utc().strftime('%Y-%m-%dT%H:%M:%SZ')} {message}\n")
    except OSError:
        pass


def write_json(path, data):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


class Unreachable(Exception):
    """OpenBrain could not be reached or refused auth: keep everything queued."""


class Hold(Exception):
    """This item cannot be sent yet (config, mapping, scanner): keep it queued."""


# ---------------------------------------------------------------- status mode
if MODE == "--status":
    for name in ("incoming", "queue", "sent", "rejected"):
        count = len(glob.glob(os.path.join(STATE, name, "*.json")))
        print(f"{name:9} {count}")
    if os.path.exists(LOG):
        with open(LOG, encoding="utf-8") as fh:
            lines = fh.readlines()[-15:]
        print("--- last log lines")
        sys.stdout.write("".join(lines))
    sys.exit(0)

# ---------------------------------------------------------------- lock
lock_fh = open(os.path.join(STATE, ".lock"), "w")
try:
    fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    log("another run holds the lock; new input left for the next run")
    sys.exit(0)

# ---------------------------------------------------------------- ingest
for path in sorted(glob.glob(os.path.join(STATE, "incoming", "*.json"))):
    name = os.path.basename(path)
    item_id = name[:-5]
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        log(f"{item_id} incoming file is not valid JSON; moved to rejected/")
        shutil.move(path, os.path.join(STATE, "rejected", name))
        continue
    summary = data.get("compact_summary") if isinstance(data, dict) else None
    if not isinstance(summary, str) or not summary.strip():
        log(f"{item_id} hook input has no compact_summary; moved to rejected/")
        shutil.move(path, os.path.join(STATE, "rejected", name))
        continue
    stamp = item_id.split("-", 1)[0]
    try:
        queued_at = datetime.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(
            tzinfo=datetime.timezone.utc
        )
    except ValueError:
        queued_at = now_utc()
    item = {
        "id": item_id,
        "queued_at": queued_at.isoformat(),
        "trigger": str(data.get("trigger") or "unknown"),
        "session_id": str(data.get("session_id") or ""),
        "cwd": str(data.get("cwd") or ""),
        "summary": summary,
        "plan": None,
        "attempts": 0,
    }
    write_json(os.path.join(STATE, "queue", name), item)
    os.remove(path)
    log(f"{item_id} queued ({len(summary.split())} words, trigger={item['trigger']})")

queue = sorted(glob.glob(os.path.join(STATE, "queue", "*.json")))
if not queue:
    sys.exit(0)

# ---------------------------------------------------------------- config
def read_config():
    cfg = {}
    path = os.path.join(STATE, "config")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    cfg[k.strip()] = v.strip()
    url = os.environ.get("OPENBRAIN_MCP_URL") or cfg.get("url", "")
    key = os.environ.get("OPENBRAIN_MCP_ACCESS_KEY", "")
    key_file = os.path.expandvars(os.path.expanduser(cfg.get("key_file", "")))
    if not key and key_file and os.path.exists(key_file):
        with open(key_file, encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"\s*(?:export\s+)?OPENBRAIN_MCP_ACCESS_KEY\s*=\s*(.*)$", line)
                if m:
                    key = m.group(1).strip().strip("'\"")
    return url, key


def read_mapping():
    path = os.path.join(STATE, "projects.conf")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(
                "# Folder-to-OpenBrain-project mapping for compact-to-openbrain.sh\n"
                "# <folder> = <exact existing OpenBrain project name>\n"
                "# * = <existing project that catches unmapped folders>\n"
            )
        return {}
    mapping = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if " = " not in line:
                log("projects.conf: ignoring line without ' = ' separator")
                continue
            folder, project = line.rsplit(" = ", 1)
            folder = folder.strip()
            if folder != "*":
                folder = os.path.realpath(os.path.expandvars(os.path.expanduser(folder)))
            mapping[folder] = project.strip()
    return mapping


def resolve_project(cwd, mapping):
    cwd = os.path.realpath(cwd) if cwd else ""
    best, best_len = None, -1
    for folder, project in mapping.items():
        if folder == "*":
            continue
        if cwd == folder or cwd.startswith(folder.rstrip("/") + "/"):
            if len(folder) > best_len:
                best, best_len = project, len(folder)
    return best or mapping.get("*")


# ---------------------------------------------------------------- OpenBrain
URL, KEY = read_config()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # never forward the key elsewhere
        return None


OPENER = urllib.request.build_opener(NoRedirect)
TRANSIENT_HTTP = {401, 403, 408, 429}


def url_allowed(url):
    if url.startswith("https://"):
        return True
    host = re.sub(r"^http://([^/:]+).*$", r"\1", url)
    return url.startswith("http://") and host in ("127.0.0.1", "localhost", "::1")


def call_tool(name, arguments):
    payload = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": name, "arguments": arguments}}
    ).encode("utf-8")
    request = urllib.request.Request(
        URL, data=payload, method="POST",
        headers={
            "Authorization": f"Bearer {KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
    )
    try:
        with OPENER.open(request, timeout=HTTP_TIMEOUT) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code in TRANSIENT_HTTP or exc.code >= 500 or 300 <= exc.code < 400:
            raise Unreachable(f"HTTP {exc.code}") from None
        raise Hold(f"OpenBrain answered HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError,
            http.client.HTTPException, ValueError) as exc:
        raise Unreachable(type(exc).__name__) from None
    data_lines = [l[5:].strip() for l in raw.splitlines() if l.startswith("data:")]
    try:
        message = json.loads(data_lines[-1] if data_lines else raw)
    except ValueError:
        raise Unreachable("unparseable response") from None
    if not isinstance(message, dict):
        raise Unreachable("unexpected response")
    if "error" in message:
        raise Hold(f"MCP error {(message.get('error') or {}).get('code')}")
    result = message.get("result") or {}
    if result.get("isError"):
        raise Hold("OpenBrain tool error (will retry)")
    content = result.get("structuredContent")
    if content is None:
        try:
            content = json.loads(result["content"][0]["text"])
        except (KeyError, IndexError, TypeError, ValueError):
            content = None
    if not isinstance(content, dict) or "ok" not in content:
        raise Unreachable("unparseable tool result")
    return content


_known_projects = {}


def project_exists(project):
    if project not in _known_projects:
        stats = call_tool("stats", {"project": project})
        rows = stats.get("by_project")
        if not stats.get("ok") or not isinstance(rows, list):
            raise Hold("could not verify the project exists")
        _known_projects[project] = any(
            isinstance(row, dict) and row.get("project") == project for row in rows
        )
    return _known_projects[project]


# ---------------------------------------------------------------- redaction
ALLOW_MARKER = re.compile(r"gitleaks:allow", re.IGNORECASE)


def neutralize(text):
    """Untrusted text must not be able to switch the scanner off."""
    return ALLOW_MARKER.sub("gitleaks_allow", text)


def scan(text):
    gitleaks = shutil.which("gitleaks") or (
        os.path.expanduser("~/go/bin/gitleaks")
        if os.access(os.path.expanduser("~/go/bin/gitleaks"), os.X_OK) else None
    )
    if not gitleaks:
        raise Hold("gitleaks not installed; not sending unscanned text")
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GITLEAKS_")}
        proc = subprocess.run(
            [gitleaks, "stdin", "--no-banner", "--exit-code", "0", "-l", "error",
             "-f", "json", "-r", "-"],
            input=neutralize(text), capture_output=True, text=True, timeout=30,
            cwd=STATE, env=env,  # no project .gitleaks.toml / .gitleaksignore
        )
        findings = json.loads(proc.stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        raise Hold("gitleaks failed; not sending unscanned text") from None
    if proc.returncode != 0:
        raise Hold(f"gitleaks exited {proc.returncode}; not sending unscanned text")
    return findings or []


# Our own catcher. gitleaks only knows vendor token formats; these rules cover
# personal data and generic credentials it misses. Each rule is
# (label, compiled regex, group to replace or 0 for the whole match).
_SECRET_WORDS = (
    r"pass(?:word|wd|phrase)?|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|"
    r"private[_-]?key|client[_-]?secret|auth(?:orization)?|credentials?|session[_-]?key|"
    r"signing[_-]?key|encryption[_-]?key|pin|otp|mfa[_-]?code|recovery[_-]?code"
)
CATCHER_RULES = [
    ("private-key", re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
        re.S), 0),
    ("url-credentials", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@]+:([^\s@/]+)@", re.I), 1),
    ("bearer-token", re.compile(r"\b(?:bearer|basic|token)\s+([A-Za-z0-9._~+/=-]{12,})", re.I), 1),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), 0),
    ("credential-value", re.compile(
        r"(?i)\b(?:[a-z0-9]+[_-])*(?:" + _SECRET_WORDS + r")(?:[_-][a-z0-9]+)*\b[\"']?"
        r"\s*(?:=|:|=>)\s*[\"'`]?([^\s\"'`,;)}\]]{4,})"), 1),
    # prose form ("the password is X"): value must not be a plain word
    ("credential-value", re.compile(
        r"(?i)\b(?:" + _SECRET_WORDS + r")\s+(?:is|was|=)\s+[\"'`]?"
        r"((?=[^\s\"'`]*[^A-Za-z\s\"'`.,;:!?)])[^\s\"'`,;)}\]]{4,})"), 1),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), 0),
    ("ssn", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"), 0),
    ("phone", re.compile(
        r"(?<![\w.-])(?:\+?1[\s.-]?)?\(?[2-9]\d{2}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\w-])"), 0),
    ("street-address", re.compile(
        r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z][a-z]+\s+){1,3}"
        r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Court|Ct|Way|"
        r"Place|Pl|Terrace|Ter|Circle|Cir|Parkway|Pkwy|Highway|Hwy)\b\.?"
        r"(?:,?\s+(?:Apt|Suite|Unit|#)\s*[\w-]+)?"), 0),
    ("dob", re.compile(r"(?i)\b(?:dob|date of birth|born(?: on)?)\s*[:=]?\s*([0-9][0-9/.-]{5,9}[0-9])"), 1),
]
CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
TOKEN_CANDIDATE = re.compile(r"[A-Za-z0-9_+=-]{20,}")
# base64 secrets can contain "/"; paths are excluded by the no-"." class,
# the no-leading-"/" lookbehind, and the mixed-case/digit/entropy test.
SLASH_TOKEN_CANDIDATE = re.compile(r"(?<![\w/.~-])[A-Za-z0-9+=_-]+(?:/[A-Za-z0-9+=_-]+)+(?![\w/.])")
PLACEHOLDER = re.compile(r"\[REDACTED:[a-z-]+\]")


def _luhn(digits):
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _entropy(value):
    import math
    counts = {c: value.count(c) for c in set(value)}
    return -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values())


def _looks_random(token):
    """A long mixed-case alphanumeric run with high entropy: an unlabeled key."""
    if re.fullmatch(r"[0-9a-fA-F-]+", token):  # uuids, git shas, hashes
        return False
    if not (re.search(r"[a-z]", token) and re.search(r"[A-Z]", token)):
        return False
    if len(re.findall(r"\d", token)) < 2:
        return False
    return _entropy(token) >= 3.8


def _allowlist():
    """Exact strings (e.g. known workflow ids) the high-entropy rule may keep."""
    path = os.path.join(STATE, "catcher-allow")
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as fh:
        return {l.strip() for l in fh if l.strip() and not l.startswith("#")}


ALLOWED = _allowlist()


def catcher_findings(text):
    """Return [(start, end, label)] spans our own rules want redacted."""
    spans = []
    for label, rx, group in CATCHER_RULES:
        for m in rx.finditer(text):
            g = group if m.lastindex and group else 0
            value = m.group(g)
            if value and not PLACEHOLDER.fullmatch(value) and "REDACTED" not in value:
                spans.append((m.start(g), m.end(g), label))
    for m in CARD_CANDIDATE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits) and len(set(digits)) > 1:
            spans.append((m.start(), m.end(), "card-number"))
    for m in TOKEN_CANDIDATE.finditer(text):
        if m.group(0) not in ALLOWED and _looks_random(m.group(0)):
            spans.append((m.start(), m.end(), "high-entropy"))
    for m in SLASH_TOKEN_CANDIDATE.finditer(text):
        token = m.group(0)
        segments = token.split("/")
        if any(re.fullmatch(r"[a-z0-9_-]*[a-z]{2}[a-z0-9_-]*", seg) for seg in segments):
            continue  # an all-lowercase segment means a path, not a key
        if (len(token) >= 30 and re.search(r"[a-z]", token) and re.search(r"[A-Z]", token)
                and re.search(r"\d", token) and _entropy(token) >= 4.0):
            spans.append((m.start(), m.end(), "high-entropy"))
    return spans


def catcher_redact(text):
    spans = sorted(catcher_findings(text), key=lambda s: (s[0], -s[1]))
    merged = []
    for start, end, label in spans:
        if merged and start < merged[-1][1]:
            prev = merged[-1]
            merged[-1] = (prev[0], max(prev[1], end), prev[2])
        else:
            merged.append((start, end, label))
    for start, end, label in reversed(merged):
        text = text[:start] + f"[REDACTED:{label}]" + text[end:]
    return text, len(merged)


def redact(text):
    text = neutralize(text)
    findings = scan(text)
    secrets = {}
    for f in findings:
        value = f.get("Secret") or f.get("Match") or ""
        if value:
            secrets[value] = f.get("RuleID") or "secret"
    for value in sorted(secrets, key=len, reverse=True):
        text = text.replace(value, f"[REDACTED:{secrets[value]}]")
    text, caught = catcher_redact(text)
    if scan(text):
        raise Hold("gitleaks still finds secrets after redaction; not sending")
    if catcher_findings(text):
        raise Hold("secret/PII catcher still matches after redaction; not sending")
    return text, len(findings) + caught


# ---------------------------------------------------------------- splitting
def chunk(text, limit):
    parts, current, count = [], [], 0

    def flush():
        nonlocal current, count
        joined = "\n".join(current).strip()
        if joined:
            parts.append(joined)
        current, count = [], 0

    for line in text.strip().splitlines():
        words = len(line.split())
        if words > limit:
            flush()
            tokens = line.split()
            for i in range(0, len(tokens), limit):
                parts.append(" ".join(tokens[i:i + limit]))
            continue
        if count + words > limit and count:
            flush()
        current.append(line)
        count += words
    flush()
    return parts


def build_plan(item, project, text, redactions):
    queued = datetime.datetime.fromisoformat(item["queued_at"])
    local = queued.astimezone(LOCAL_TZ) if LOCAL_TZ else queued.astimezone()
    stamp = local.strftime("%Y-%m-%d %H:%M")
    zone = local.strftime("%Z") or "local"

    def header(x, y):
        return (
            f"Claude Code compaction summary, part {x} of {y}. "
            f"Compacted {stamp} {zone}, trigger {item['trigger']}.\n"
            f"Session {item['session_id'] or 'unknown'}. Folder {item['cwd'] or 'unknown'}.\n"
            f"Secrets and personal data redacted: {redactions}.\n\n"
        )

    budget = BODY_MAX_WORDS - len(header(1, 1).split())
    if budget < 50:
        raise Hold("header leaves too little room for the summary")
    parts = chunk(text, budget)
    if sum(len(p.split()) for p in parts) != len(text.split()):
        raise Hold("split check failed (word count mismatch); not sending")
    total = len(parts)
    plan = []
    for n, part in enumerate(parts, 1):
        body = header(n, total) + part
        if len(body.split()) > BODY_MAX_WORDS:
            raise Hold(f"part {n} exceeds {BODY_MAX_WORDS} words; not sending")
        if scan(body) or catcher_findings(body):
            raise Hold(f"secret or PII found in part {n} header; not sending")
        plan.append({
            "headline": f"Session summary: compaction {stamp} part {n} of {total}",
            "body": body,
            "status": "pending",
            "ref_id": None,
        })
    return {"project": project, "redactions": redactions, "parts": plan}


# ---------------------------------------------------------------- send
def finish(path, item, folder, note):
    write_json(path, item)
    shutil.move(path, os.path.join(STATE, folder, os.path.basename(path)))
    log(f"{item['id']} {note}")


if URL and not url_allowed(URL):
    log("configured URL is not https (or localhost); not sending the key there")
    sys.exit(0)

if not URL or not KEY:
    log(f"OpenBrain not configured on this machine; {len(queue)} item(s) stay queued")
    sys.exit(0)

mapping = read_mapping()

for path in queue:
    if time.monotonic() - STARTED > RUN_BUDGET_SECONDS:
        log("time budget used; remaining items stay queued")
        break
    item = None
    try:
        with open(path, encoding="utf-8") as fh:
            item = json.load(fh)
        item["attempts"] = item.get("attempts", 0) + 1
        if not item.get("plan"):
            project = resolve_project(item["cwd"], mapping)
            if not project:
                raise Hold("no mapping for this folder and no '*' catch-all in projects.conf")
            if not project_exists(project):
                raise Hold(f"mapped project '{project}' does not exist in OpenBrain; not creating it")
            text, redactions = redact(item["summary"])
            item["plan"] = build_plan(item, project, text, redactions)
            item.pop("summary", None)  # keep only the redacted copy from here on
            write_json(path, item)
        plan = item["plan"]
        if not project_exists(plan["project"]):
            raise Hold(f"project '{plan['project']}' no longer exists in OpenBrain; not creating it")
        for n, part in enumerate(plan["parts"], 1):
            if part["status"] != "pending":
                continue
            if time.monotonic() - STARTED > RUN_BUDGET_SECONDS:
                raise Hold("time budget used mid-item; remaining parts retry next run")
            if part.get("maybe_sent"):
                part["attempted_before"] = True
            part["maybe_sent"] = True  # a retry that hits "duplicate" may be our own write
            write_json(path, item)
            result = call_tool("capture", {
                "kind": "fact",
                "headline": part["headline"],
                "body": part["body"],
                "project": plan["project"],
                "tags": TAGS,
                "source": "claude-code",
            })
            if result.get("ok"):
                part["status"] = "saved"
                part["ref_id"] = (result.get("memory") or {}).get("id")
            elif result.get("duplicate") and part.get("attempted_before"):
                dup = result["duplicate"]
                part["status"] = "saved"
                part["ref_id"] = dup.get("id") if isinstance(dup, dict) else str(dup)
                log(f"{item['id']} part {n}/{len(plan['parts'])} was saved by an earlier "
                    f"interrupted attempt ({part['ref_id']}); verify it if unsure")
            elif result.get("duplicate"):
                dup = result["duplicate"]
                part["status"] = "duplicate"
                part["duplicate_of"] = dup.get("id") if isinstance(dup, dict) else str(dup)
                log(f"{item['id']} part {n}/{len(plan['parts'])} DUPLICATE warning: NOT saved "
                    f"(matches {part['duplicate_of']})")
            else:
                part["status"] = "refused"
                part["error"] = str(result.get("error"))[:200]
                log(f"{item['id']} part {n}/{len(plan['parts'])} refused by OpenBrain: {part['error']}")
            write_json(path, item)
        statuses = [p["status"] for p in plan["parts"]]
        saved = statuses.count("saved")
        if saved == len(statuses):
            finish(path, item, "sent",
                   f"saved {saved} part(s) to project '{plan['project']}' "
                   f"(redactions: {plan['redactions']}): "
                   + ",".join(p["ref_id"] or "?" for p in plan["parts"]))
        else:
            finish(path, item, "rejected",
                   f"NOT fully saved: {saved} of {len(statuses)} part(s) saved; see rejected/")
    except Hold as exc:
        write_json(path, item)
        log(f"{item['id']} kept in queue: {exc}")
    except Unreachable as exc:
        write_json(path, item)
        log(f"OpenBrain unreachable ({exc}); {item['id']} and later items stay queued")
        break
    except Exception as exc:  # never let one bad item block the queue
        if isinstance(item, dict):
            try:
                write_json(path, item)
            except Exception:
                pass
        else:
            shutil.move(path, os.path.join(STATE, "rejected", os.path.basename(path)))
        log(f"{os.path.basename(path)} not processed: unexpected {type(exc).__name__}")
PY
)" "$STATE" "$mode" 2>> "$STATE/hook.log"

exit 0
