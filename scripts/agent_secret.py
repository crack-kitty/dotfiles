#!/usr/bin/env python3
"""agent-secret, two-tier secrets for Dave's agents (Claude Code, Codex, Hermes).

Tier 1, the master store (~/.secretstore/secrets.env), is human-only. Agents are
blocked from it by the damage-control hooks, and `seal` encrypts it with a
passphrase only Dave knows, so a process running as Dave cannot read it either.

Tier 2, the agent store (~/.config/agent-secrets/<service>.env), holds only the
keys Dave has granted to agents. Agents use them through `run`, which puts the
values in a command's environment without printing them.

Agent commands (no terminal needed):
  agent-secret list                         services and variable names, never values
  agent-secret run SERVICE[,SERVICE] -- CMD run CMD with those variables set

Dave's commands (need a real terminal and the master passphrase; the hooks also
block agents from running them):
  agent-secret names                        variable names in the master store
  agent-secret grant SERVICE NAME[=AS] ...  copy keys from the master store to SERVICE
  agent-secret set SERVICE NAME             type a value for SERVICE (not from the store)
  agent-secret revoke SERVICE [NAME ...]    remove keys (or the whole service)
  agent-secret seal                         encrypt the master store (first time: choose
                                            the passphrase; later: re-seal after editing)
  agent-secret unseal                       decrypt a working copy for editing
"""

import getpass
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HOME = Path(os.environ.get("HOME") or Path("~").expanduser())
STORE = HOME / ".secretstore"
PLAIN = STORE / "secrets.env"
SEALED = STORE / "secrets.env.gpg"
AGENT_DIR = Path(os.environ.get("AGENT_SECRETS_DIR") or HOME / ".config/agent-secrets")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class Refuse(Exception):
    pass


# ---------------------------------------------------------------- parsing

BAD_CHARS = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029]")


def parse_dotenv(text, strip_quotes=True):
    """Master store: dotenv with quotes. Agent store (strip_quotes=False): raw values."""
    values = {}
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        head = line.lstrip()
        if not head or head.startswith("#") or "=" not in head:
            continue
        if head.startswith("export "):
            head = head[7:].lstrip()
        name, value = head.split("=", 1)
        name = name.strip()
        if not NAME_RE.match(name):
            continue
        if strip_quotes:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] == "'":
                value = value[1:-1]
            elif len(value) >= 2 and value[0] == value[-1] == '"':
                value = re.sub(r'\\(["\\$`])', r"\1", value[1:-1])
        values[name] = value
    return values


def service_path(service):
    if not SERVICE_RE.match(service):
        raise Refuse(f"bad service name {service!r}: use lowercase letters, digits, . _ -")
    return AGENT_DIR / f"{service}.env"


def read_service(service):
    path = service_path(service)
    if not path.is_file():
        raise Refuse(f"no agent secrets for {service!r}. Dave grants them with: "
                     f"agent-secret grant {service} NAME")
    return parse_dotenv(path.read_text(encoding="utf-8"), strip_quotes=False)


def write_service(service, values):
    path = service_path(service)
    AGENT_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(AGENT_DIR, 0o700)
    if not values:
        path.unlink(missing_ok=True)
        return
    for name, value in values.items():
        if BAD_CHARS.search(value) or value != value.strip():
            raise Refuse(f"{name}: values with control characters or leading/trailing "
                         "spaces are not supported; nothing changed")
    body = "".join(f"{n}={v}\n" for n, v in sorted(values.items()))
    fd, tmp = tempfile.mkstemp(dir=AGENT_DIR, prefix=f".{service}.")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(f"# agent-secret service {service}; manage with agent-secret\n{body}")
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        fsync_dir(AGENT_DIR)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ---------------------------------------------------------------- terminal gate

class Terminal:
    """Prompts go through /dev/tty so agents (which have none) cannot answer them."""

    def __init__(self):
        try:
            self.inp = open("/dev/tty", "r", encoding="utf-8")
            self.out = open("/dev/tty", "w", encoding="utf-8")
        except OSError:
            raise Refuse("this command is for Dave in a real terminal, not for agents. "
                         "Agents use: agent-secret list / agent-secret run") from None

    def say(self, text):
        self.out.write(text + "\n")
        self.out.flush()

    def ask(self, prompt):
        self.out.write(prompt)
        self.out.flush()
        return self.inp.readline().strip()

    def confirm(self, prompt):
        return self.ask(prompt + " [y/N] ").lower() in ("y", "yes")

    def secret(self, prompt):
        return getpass.getpass(prompt, stream=self.out)


# ---------------------------------------------------------------- encryption

def gpg(args, passphrase, data=None):
    """Symmetric gpg in a throwaway home: no keyring, no cached passphrase."""
    if not shutil.which("gpg"):
        raise Refuse("gpg is not installed")
    home = tempfile.mkdtemp(prefix="agent-secret-gpg-")
    try:
        r_fd, w_fd = os.pipe()
        os.write(w_fd, passphrase.encode() + b"\n")
        os.close(w_fd)
        proc = subprocess.run(
            ["gpg", "--homedir", home, "--batch", "--quiet", "--yes", "--no-symkey-cache",
             "--pinentry-mode", "loopback", "--passphrase-fd", str(r_fd), *args],
            input=data, capture_output=True, pass_fds=(r_fd,), check=False)
        os.close(r_fd)
        if proc.returncode != 0:
            raise Refuse("gpg failed (wrong passphrase?): "
                         + proc.stderr.decode(errors="replace").strip()[-200:])
        return proc.stdout
    finally:
        subprocess.run(["gpgconf", "--homedir", home, "--kill", "gpg-agent"],
                       capture_output=True, check=False)
        shutil.rmtree(home, ignore_errors=True)


def unlock(term):
    """Every admin action proves the master passphrase. Returns (store, passphrase)."""
    if not SEALED.is_file() or SEALED.is_symlink():
        raise Refuse("the master store is not sealed. Run `agent-secret seal` first, "
                     "so every change to agent access needs your passphrase")
    if PLAIN.exists():
        raise Refuse(f"the master store is unsealed for editing ({PLAIN.name} exists). "
                     "Run `agent-secret seal` when you are done, then try again")
    passphrase = term.secret("Master store passphrase: ")
    store = parse_dotenv(gpg(["--decrypt", str(SEALED)], passphrase).decode("utf-8"))
    return store, passphrase


def load_master(term):
    return unlock(term)[0]


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_durable(path, data, exclusive=False):
    """Write bytes so they survive a crash before anything else is deleted."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    if exclusive and path.exists():
        tmp.unlink()
        raise Refuse(f"{path} already exists; nothing changed")
    os.replace(tmp, path)
    fsync_dir(path.parent)


def plain_file(path):
    """A regular file with no other names: safe to read and then shred."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    import stat as _stat
    return _stat.S_ISREG(st.st_mode) and st.st_nlink == 1


def shred(path):
    if not plain_file(path):
        raise Refuse(f"refusing to shred {path}: not a single-link regular file")
    if shutil.which("shred"):
        subprocess.run(["shred", "-u", "-z", str(path)], check=False)
    if path.exists():
        path.unlink()
    fsync_dir(path.parent)


# ---------------------------------------------------------------- commands

def cmd_list(_args):
    if not AGENT_DIR.is_dir():
        print(f"No agent secrets yet ({AGENT_DIR}). Dave grants them with agent-secret grant.")
        return 0
    found = False
    for path in sorted(AGENT_DIR.glob("*.env")):
        values = parse_dotenv(path.read_text(encoding="utf-8"), strip_quotes=False)
        print(f"{path.stem}: {', '.join(sorted(values)) or '(empty)'}")
        found = True
    if not found:
        print("No agent secrets yet. Dave grants them with agent-secret grant.")
    return 0


def cmd_run(args):
    if "--" not in args or args.index("--") != 1 or len(args) < 3:
        raise Refuse("usage: agent-secret run SERVICE[,SERVICE] -- COMMAND [ARGS]")
    env = dict(os.environ)
    for service in args[0].split(","):
        env.update(read_service(service))
    command = args[2:]
    try:
        os.execvpe(command[0], command, env)
    except OSError as exc:
        raise Refuse(f"cannot run {command[0]!r}: {exc.strerror}") from None


def cmd_names(_args):
    term = Terminal()
    for name in sorted(load_master(term)):
        term.say(name)
    return 0


def cmd_grant(args):
    if len(args) < 2:
        raise Refuse("usage: agent-secret grant SERVICE NAME[=AS] [NAME[=AS] ...]")
    service, specs = args[0], args[1:]
    service_path(service)
    pairs = []
    for spec in specs:
        src, _, dst = spec.partition("=")
        dst = dst or src
        if not NAME_RE.match(src) or not NAME_RE.match(dst):
            raise Refuse(f"bad variable name in {spec!r}")
        pairs.append((src, dst))
    term = Terminal()
    master = load_master(term)
    missing = [src for src, _ in pairs if src not in master]
    if missing:
        raise Refuse(f"not in the master store: {', '.join(missing)} "
                     "(see `agent-secret names`)")
    plan = ", ".join(src if src == dst else f"{src} as {dst}" for src, dst in pairs)
    if not term.confirm(f"Give every agent access to {plan} under '{service}'?"):
        term.say("Nothing changed.")
        return 1
    current = read_service(service) if service_path(service).is_file() else {}
    current.update({dst: master[src] for src, dst in pairs})
    write_service(service, current)
    term.say(f"Granted. Agents use it with: agent-secret run {service} -- COMMAND")
    return 0


def cmd_set(args):
    if len(args) != 2 or not NAME_RE.match(args[1]):
        raise Refuse("usage: agent-secret set SERVICE NAME")
    service, name = args
    service_path(service)
    term = Terminal()
    unlock(term)
    value = term.secret(f"Value for {name} (not shown): ")
    if not value or value != term.secret("Again: "):
        raise Refuse("values were empty or did not match; nothing changed")
    current = read_service(service) if service_path(service).is_file() else {}
    current[name] = value
    write_service(service, current)
    term.say(f"Saved {name} for agents under '{service}'.")
    return 0


def cmd_revoke(args):
    if not args:
        raise Refuse("usage: agent-secret revoke SERVICE [NAME ...]")
    service, names = args[0], args[1:]
    current = read_service(service)
    term = Terminal()
    unlock(term)
    what = ", ".join(names) if names else f"all of '{service}'"
    if not term.confirm(f"Remove agent access to {what}?"):
        term.say("Nothing changed.")
        return 1
    for name in names:
        current.pop(name, None)
    write_service(service, current if names else {})
    term.say("Removed.")
    return 0


def encrypt(passphrase, data):
    sealed = gpg(["--symmetric", "--cipher-algo", "AES256", "--output", "-"], passphrase, data)
    if gpg(["--decrypt"], passphrase, sealed) != data:
        raise Refuse("round-trip check failed; nothing changed")
    return sealed


def cmd_seal(_args):
    term = Terminal()
    if not plain_file(PLAIN):
        raise Refuse(f"nothing to seal: {PLAIN} is missing or not a plain file"
                     + (" (already sealed)" if SEALED.is_file() else ""))
    if SEALED.exists():
        # Re-sealing after `unseal`: the existing passphrase must open the old copy,
        # so nobody can lock the store under a passphrase Dave does not know.
        passphrase = term.secret("Master store passphrase: ")
        gpg(["--decrypt", str(SEALED)], passphrase)
    else:
        term.say("Choose a passphrase you will remember. Without it the sealed store cannot "
                 "be opened; the harvest scripts can rebuild it from the original files.")
        passphrase = term.secret("New passphrase: ")
        if len(passphrase) < 12:
            raise Refuse("use at least 12 characters; nothing changed")
        if passphrase != term.secret("Again: "):
            raise Refuse("passphrases did not match; nothing changed")
    write_durable(SEALED, encrypt(passphrase, PLAIN.read_bytes()))
    shred(PLAIN)
    term.say(f"Sealed {SEALED}; the plain copy was shredded.")
    leftovers = scan_leftovers()
    if leftovers:
        term.say("These other files in the store look like they hold secret values:")
        for path in leftovers:
            term.say(f"  {path.relative_to(STORE)}")
        if term.confirm("Encrypt each of them with the same passphrase?"):
            for path in leftovers:
                out = path.with_name(path.name + ".gpg")
                try:
                    write_durable(out, encrypt(passphrase, path.read_bytes()), exclusive=True)
                except Refuse as exc:
                    term.say(f"  skipped {path.relative_to(STORE)}: {exc}")
                    continue
                shred(path)
                term.say(f"  sealed {out.relative_to(STORE)}")
    return 0


def scan_leftovers():
    """Plain files in the store that the shared scanner flags as holding secrets."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import pii_scan
    except ImportError:
        return []
    hits = []
    for path in sorted(STORE.rglob("*")):
        if path.suffix in (".gpg", ".tmp") or not plain_file(path) \
                or path.stat().st_size > 5_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        spans = pii_scan.find(text, set())
        if any(label not in ("email", "phone", "street-address", "dob") for _, _, label in spans):
            hits.append(path)
    return hits


def cmd_unseal(_args):
    term = Terminal()
    if PLAIN.exists() or PLAIN.is_symlink():
        raise Refuse(f"{PLAIN} already exists")
    _, passphrase = unlock(term)
    data = gpg(["--decrypt", str(SEALED)], passphrase)
    write_durable(PLAIN, data, exclusive=True)
    term.say(f"Unsealed to {PLAIN} for editing; the sealed copy is kept. Run "
             "`agent-secret seal` when you are done (same passphrase). Agent access "
             "changes are paused until then.")
    return 0


COMMANDS = {"list": cmd_list, "run": cmd_run, "names": cmd_names, "grant": cmd_grant,
            "set": cmd_set, "revoke": cmd_revoke, "seal": cmd_seal, "unseal": cmd_unseal}


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help") or argv[0] not in COMMANDS:
        print(__doc__.strip())
        return 0 if argv and argv[0] in ("-h", "--help", "help") else 2
    os.umask(0o077)
    try:
        return COMMANDS[argv[0]](argv[1:]) or 0
    except Refuse as exc:
        print(f"agent-secret: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
