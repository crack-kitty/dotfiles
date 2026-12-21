# /// script
# requires-python = ">=3.10"
# dependencies = ["ruamel.yaml==0.18.16"]
# ///
"""Install shared agent hook registrations while preserving local settings."""

import argparse
from io import StringIO
import json
import os
from pathlib import Path
import shlex
import stat
import tempfile

from ruamel.yaml import YAML


REPO = Path(__file__).resolve().parents[1]
CLAUDE_TOOLS = {"Bash": "bash", "Edit": "edit", "Write": "write"}


def remove_legacy_claude_hooks(text, home):
    settings = json.loads(text)
    hooks = settings.get("hooks", {})
    groups = hooks.get("PreToolUse", [])
    updated = []
    for group in groups:
        filename = CLAUDE_TOOLS.get(group.get("matcher"))
        command_args = [
            "uv", "run",
            str(home / ".claude/hooks/damage-control" / f"{filename}-tool-damage-control.py"),
        ]
        kept = []
        for hook in group.get("hooks", []):
            command = hook.get("command", "")
            if filename and hook.get("type") == "command" and shlex.split(command) == command_args:
                continue
            kept.append(hook)
        if kept == group.get("hooks", []):
            updated.append(group)
        elif kept:
            updated.append({**group, "hooks": kept})
    if groups == updated:
        return text
    if updated:
        hooks["PreToolUse"] = updated
    else:
        hooks.pop("PreToolUse")
        if not hooks:
            settings.pop("hooks")
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


def merge_hermes_hooks(text):
    yaml = YAML()
    yaml.preserve_quotes = True
    config = yaml.load(text)
    fragment = yaml.load((REPO / "hermes/hooks.yaml").read_text(encoding="utf-8"))
    hooks = config.setdefault("hooks", {})
    changed = False
    for event, desired in fragment["hooks"].items():
        current = hooks.setdefault(event, [])
        for entry in desired:
            owned = [hook for hook in current if hook.get("command") == entry["command"]]
            if len(owned) > 1:
                raise ValueError("duplicate managed Hermes hook")
            if not owned:
                current.append(entry)
                changed = True
            elif owned[0] != entry:
                owned[0].update(entry)
                changed = True
    if not changed:
        return text
    output = StringIO()
    yaml.dump(config, output)
    return output.getvalue()


def update_file(path, transform):
    if not path.is_file():
        return False
    path = path.resolve()
    original = path.read_text(encoding="utf-8")
    rendered = transform(original)
    if rendered == original:
        return False
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".agent-hooks-", delete=False,
    ) as staged:
        staged_path = Path(staged.name)
        try:
            os.fchmod(staged.fileno(), stat.S_IMODE(path.stat().st_mode))
            staged.write(rendered)
            staged.flush()
            if path.read_text(encoding="utf-8") != original:
                raise RuntimeError("configuration changed during migration")
            staged_path.replace(path)
        finally:
            staged_path.unlink(missing_ok=True)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", choices=("claude", "hermes", "all"), default="all")
    args = parser.parse_args()

    home = Path.home()
    hermes_home = Path(os.environ.get("HERMES_HOME", str(home / ".hermes")))
    jobs = {
        "claude": (
            home / ".claude/settings.local.json",
            lambda text: remove_legacy_claude_hooks(text, home),
        ),
        "hermes": (hermes_home / "config.yaml", merge_hermes_hooks),
    }
    for client, (path, transform) in jobs.items():
        if args.client not in (client, "all"):
            continue
        try:
            if update_file(path, transform):
                print(f"Updated {client} hook registrations.")
        except Exception:
            # Local configuration may include sensitive values in parser diagnostics.
            parser.exit(1, f"Could not safely update {client} hook registrations.\n")


if __name__ == "__main__":
    main()
