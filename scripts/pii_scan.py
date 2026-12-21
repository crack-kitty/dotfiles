#!/usr/bin/env python3
"""pii-scan: find and redact secrets and personal data in text.

Complements gitleaks, which only knows vendor token formats. Rules cover
emails, phone numbers, SSNs, Luhn-valid card numbers, street addresses, dates
of birth, private key blocks, credentials inside URLs, bearer tokens, JWTs,
password/secret/token/key values, unlabeled high-entropy strings, and the
exact values of keys granted to agents (~/.config/agent-secrets/*.env and
~/.config/codex/env), however ordinary they look.

Shared by every agent (Claude Code, Codex, Hermes) and by the dotfiles git
hooks. Standard library only.

Usage:
  pii-scan [FILE ...]          scan files (or stdin); exit 1 if anything found
  pii-scan --redact [FILE]     print the text with findings replaced by
                               [REDACTED:<rule>]; count goes to stderr
  pii-scan --git-staged        scan lines added in the staged diff
  pii-scan --git-range A..B    scan lines added in a commit range
  pii-scan --allow-file PATH   extra exact strings to ignore (repeatable)

Allowlists (exact matched values, one per line, # comments):
  <repo root>/.pii-allow in git modes, and
  ${XDG_CONFIG_HOME:-~/.config}/pii-scan/allow on this machine.
Findings are reported masked (rule, location, first two characters, length);
the full value is never printed.

Exit codes: 0 clean, 1 findings, 2 usage or runtime error.
"""
import argparse
import math
import os
import re
import subprocess
import sys

_SECRET_WORDS = (
    r"pass(?:word|wd|phrase)|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|"
    r"private[_-]?key|client[_-]?secret|auth(?:orization)?|credentials?|session[_-]?key|"
    r"signing[_-]?key|encryption[_-]?key|key|pin|otp|mfa[_-]?code|recovery[_-]?code"
)

# (label, regex, group to report; 0 means the whole match)
RULES = [
    ("private-key", re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?"
        r"(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S), 0),
    ("url-credentials", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@]+:([^\s@/]+)@", re.I), 1),
    ("bearer-token", re.compile(r"\b(?:bearer|basic|token)\s+([A-Za-z0-9._~+/=-]{12,})", re.I), 1),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), 0),
    ("credential-value", re.compile(
        r"(?i)\b(?:[a-z0-9]+[_-])*(?:" + _SECRET_WORDS + r")(?:[_-][a-z0-9]+)*\b[\"']?"
        r"\s*(?:=|:|=>)\s*[\"'`]?([^\s\"'`,;)}\]]{4,})"), 1),
    # prose form ("the password is X"): the value must not be a plain word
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
# base64 secrets can contain "/"; paths are excluded by the no-"." class, the
# lookbehind, the all-lowercase-segment test, and the mixed-case/entropy test.
SLASH_TOKEN_CANDIDATE = re.compile(r"(?<![\w/.~-])[A-Za-z0-9+=_-]+(?:/[A-Za-z0-9+=_-]+)+(?![\w/.])")
PLACEHOLDER = re.compile(r"\[REDACTED:[a-z-]+\]")
# credential values that are references, not secrets: $VAR, ${VAR}, <placeholder>,
# {{template}}, %(name)s, obj.attr / call() / index[...] in code, *** / xxx masks
REFERENCE_VALUE = re.compile(
    r"^(?:\$\{?[A-Za-z_]|\$\(|<[^>]*>?$|\{\{|\{[A-Za-z_][\w.]*(?:\}|$)|%\(|\*{3,}|x{3,}$|X{3,}$|\.{3}|"
    r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+(?:\(|\[|$)|"
    r"[A-Za-z_][A-Za-z0-9_]*(?:\(|\[))"
)
STRONG_LABEL = re.compile(
    r"(?i)pass(?:word|wd|phrase)|pwd|secret|\bpin\b|\botp\b|recovery[_-]?code|mfa[_-]?code")
ALLOW_MARKER = re.compile(r"gitleaks:allow", re.IGNORECASE)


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


_KNOWN = None


def known_secret_values():
    """Exact values of secrets agents hold on this machine (never printed).

    The real home directory comes from the password database, so an agent cannot
    hide granted values by changing HOME; environment overrides only add places.
    """
    global _KNOWN
    if _KNOWN is None:
        homes = {os.environ.get("HOME") or ""}
        try:
            import pwd
            homes.add(pwd.getpwuid(os.getuid()).pw_dir)
        except (ImportError, KeyError):
            pass
        dirs = {os.path.join(h, ".config", "agent-secrets") for h in homes if h}
        if os.environ.get("AGENT_SECRETS_DIR"):
            dirs.add(os.environ["AGENT_SECRETS_DIR"])
        files = sorted({os.path.join(h, ".config", "codex", "env") for h in homes if h})
        for base in sorted(dirs):
            if os.path.isdir(base):
                files += sorted(os.path.join(base, f) for f in os.listdir(base) if f.endswith(".env"))
        values = set()
        for path in files:
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    lines = fh.read().split("\n")
            except OSError:
                continue
            for line in lines:
                line = line.rstrip("\r").lstrip()
                if line.startswith("export "):
                    line = line[7:]
                if "=" not in line or line.startswith("#"):
                    continue
                raw = line.split("=", 1)[1]
                for value in (raw, raw.strip(), raw.strip().strip("'\"")):
                    if len(value) >= 8 and "\ufffd" not in value:
                        values.add(value)
        _KNOWN = sorted(values, key=len, reverse=True)
    return _KNOWN


def find(text, allow=frozenset()):
    """Return [(start, end, label)] for every finding, overlaps merged."""
    spans = []
    for value in known_secret_values():
        if value in allow:
            continue
        start = text.find(value)
        while start != -1:
            spans.append((start, start + len(value), "agent-secret"))
            start = text.find(value, start + 1)
    for label, rx, group in RULES:
        for m in rx.finditer(text):
            g = group if m.lastindex and group else 0
            value = m.group(g)
            if not value or value in allow or PLACEHOLDER.fullmatch(value) or "REDACTED" in value:
                continue
            if label == "credential-value":
                if REFERENCE_VALUE.match(value):
                    continue
                key = re.search(r"[\w-]+(?=[\"']?\s*(?:=|:|=>|is|was)\s*\S*$)",
                                text[max(0, m.start() - 1):m.start(g)])
                if key and re.search(r"(?i)(?:_env_var|_env|_var|_file|_path|_name|_id|_url)$",
                                     key.group(0)):
                    continue  # names a variable, file, or path, not the secret itself
                # A plain word after a generic label (auth, token, key) is code or
                # prose ("self.token = token"); after a password-type label it is
                # still a finding (password followed by any single word).
                lead = text[m.start():m.start(g)]
                if re.fullmatch(r"[A-Za-z]+", value) and not STRONG_LABEL.search(lead):
                    continue
                # bare "key" is everywhere (keybindings, dict keys, state paths):
                # only a value with a digit in it counts
                if re.search(r"(?i)(?:^|[^a-z_-])key[\"']?\s*(?:=|:|=>)\s*[\"'`]?$", lead) \
                        and not re.search(r"\d", value):
                    continue
            spans.append((m.start(g), m.end(g), label))
    for m in CARD_CANDIDATE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits) and len(set(digits)) > 1 \
                and m.group(0).strip() not in allow:
            spans.append((m.start(), m.end(), "card-number"))
    for m in TOKEN_CANDIDATE.finditer(text):
        if m.group(0) not in allow and _looks_random(m.group(0)):
            spans.append((m.start(), m.end(), "high-entropy"))
    for m in SLASH_TOKEN_CANDIDATE.finditer(text):
        token = m.group(0)
        if token in allow:
            continue
        if any(re.fullmatch(r"[a-z0-9_-]*[a-z]{2}[a-z0-9_-]*", seg) for seg in token.split("/")):
            continue  # an all-lowercase segment means a path, not a key
        if (len(token) >= 30 and re.search(r"[a-z]", token) and re.search(r"[A-Z]", token)
                and re.search(r"\d", token) and _entropy(token) >= 4.0):
            spans.append((m.start(), m.end(), "high-entropy"))
    spans.sort(key=lambda s: (s[0], -s[1]))
    merged = []
    for start, end, label in spans:
        if merged and start < merged[-1][1]:
            prev = merged[-1]
            merged[-1] = (prev[0], max(prev[1], end), prev[2])
        else:
            merged.append((start, end, label))
    return merged


def redact(text, allow=frozenset()):
    """Return (redacted text, number of findings). gitleaks:allow is neutralized."""
    text = ALLOW_MARKER.sub("gitleaks_allow", text)
    spans = find(text, allow)
    for start, end, label in reversed(spans):
        text = text[:start] + f"[REDACTED:{label}]" + text[end:]
    return text, len(spans)


def mask(value):
    value = value.replace("\n", " ")
    return f"{value[:2]}… (len {len(value)})"


def load_allow(paths):
    allow = set()
    for path in paths:
        if path and os.path.isfile(path):
            with open(path, encoding="utf-8", errors="replace") as fh:
                allow.update(l.strip() for l in fh if l.strip() and not l.lstrip().startswith("#"))
    return frozenset(allow)


def _git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def added_lines(diff_args):
    """Yield (path, line number, text) for each added line in a git diff."""
    out = _git("diff", "--no-color", "--no-ext-diff", "-U0", "--diff-filter=d", *diff_args)
    path, lineno = None, 0
    for line in out.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            lineno = int(m.group(1)) if m else 0
        elif line.startswith("+") and path:
            yield path, lineno, line[1:]
            lineno += 1


def scan_lines(items, allow):
    findings = []
    for where, text in items:
        for start, end, label in find(ALLOW_MARKER.sub("gitleaks_allow", text), allow):
            findings.append((where, label, text[start:end]))
    return findings


def main(argv=None):
    p = argparse.ArgumentParser(prog="pii-scan", description=__doc__.split("\n\n")[0])
    p.add_argument("files", nargs="*")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--redact", action="store_true")
    mode.add_argument("--git-staged", action="store_true")
    mode.add_argument("--git-range")
    p.add_argument("--allow-file", action="append", default=[])
    p.add_argument("-q", "--quiet", action="store_true")
    a = p.parse_args(argv)

    config_home = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    allow_paths = [os.path.join(config_home, "pii-scan", "allow"), *a.allow_file]
    try:
        if a.git_staged or a.git_range:
            root = _git("rev-parse", "--show-toplevel").strip()
            allow_paths.append(os.path.join(root, ".pii-allow"))
            os.chdir(root)
        allow = load_allow(allow_paths)

        if a.redact:
            if len(a.files) > 1:
                p.error("--redact takes at most one file")
            src = open(a.files[0], encoding="utf-8") if a.files else sys.stdin
            text, n = redact(src.read(), allow)
            sys.stdout.write(text)
            print(f"pii-scan: redacted {n} finding(s)", file=sys.stderr)
            return 0

        if a.git_staged:
            items = [(f"{f}:{n}", t) for f, n, t in added_lines(["--cached"])]
        elif a.git_range:
            items = [(f"{f}:{n}", t) for f, n, t in added_lines([a.git_range])]
        elif a.files:
            items = []
            for f in a.files:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    items += [(f"{f}:{i}", t) for i, t in enumerate(fh.read().splitlines(), 1)]
        else:
            items = [(f"stdin:{i}", t) for i, t in enumerate(sys.stdin.read().splitlines(), 1)]
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError) as exc:
        print(f"pii-scan: error: {exc}", file=sys.stderr)
        return 2

    findings = scan_lines(items, allow)
    if not a.quiet:
        for where, label, value in findings:
            print(f"{where}: {label}: {mask(value)}", file=sys.stderr)
        if findings:
            print(f"pii-scan: {len(findings)} finding(s). Remove them, or if a value is "
                  "not sensitive add it exactly to .pii-allow (repo) or "
                  "~/.config/pii-scan/allow (this machine).", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
