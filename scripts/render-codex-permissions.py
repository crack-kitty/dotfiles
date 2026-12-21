# /// script
# requires-python = ">=3.9"
# dependencies = ["pyyaml"]
# ///
"""Render native permission rules from shared damage-control paths."""

import argparse
import json
from pathlib import Path

import yaml


REPO = Path(__file__).resolve().parents[1]
POLICY = REPO / "claude/hooks/damage-control/patterns.yaml"
CONFIG = REPO / "codex/config.toml"
CLAUDE_SETTINGS = REPO / "claude/settings.json"
BEGIN = "# BEGIN GENERATED DAMAGE-CONTROL PATHS"
END = "# END GENERATED DAMAGE-CONTROL PATHS"


def permission_block(policy):
    rules = {}
    for field, access in (("readOnlyPaths", "read"), ("zeroAccessPaths", "deny")):
        for path in policy[field]:
            # Protect canonical write targets since sandbox mounts reject
            # writable symlinks.
            home_entry = path.startswith("~/") and "/" not in path[2:].rstrip("/")
            canonical = path.startswith("~/.dotfiles/")
            in_scope = home_entry if access == "deny" else canonical
            if in_scope and not any(char in path for char in "*?["):
                rules[path.rstrip("/")] = access
    lines = [
        BEGIN,
        "# Regenerate with uv run --script scripts/render-codex-permissions.py.",
        "[permissions.dotfiles-workspace.filesystem]",
    ]
    for path, access in sorted(rules.items()):
        if any(rules.get(str(parent)) == access for parent in Path(path).parents):
            continue
        # The workspace sandbox creates a reserved .aws mount even when it
        # does not exist. A literal glob lets the deny layer skip that case.
        target = "~/[.]aws" if path == "~/.aws" else path
        lines.append(f'{json.dumps(target)} = "{access}"')
    return "\n".join((*lines, END))


def claude_permissions(text, policy):
    settings = json.loads(text)
    permissions = settings.setdefault("permissions", {})
    # Global Read denies are generated. Other permission types remain editable.
    denied = [rule for rule in permissions.get("deny", []) if not rule.startswith("Read(")]
    for path in policy["zeroAccessPaths"]:
        if not path.startswith(("~/", "/")) or any(char in path for char in "*?["):
            continue
        normalized = ("/" + path if path.startswith("/") else path).rstrip("/")
        denied.append(f"Read({normalized})")
        if path.endswith("/"):
            denied.append(f"Read({normalized}/**)")
    permissions["deny"] = list(dict.fromkeys(denied))
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check for drift without writing")
    args = parser.parse_args()

    config = CONFIG.read_text(encoding="utf-8")
    prefix, middle = config.split(BEGIN, 1)
    _, suffix = middle.split(END, 1)
    policy = yaml.safe_load(POLICY.read_text(encoding="utf-8"))
    settings = CLAUDE_SETTINGS.read_text(encoding="utf-8")
    targets = (
        (CONFIG, config, prefix + permission_block(policy) + suffix),
        (CLAUDE_SETTINGS, settings, claude_permissions(settings, policy)),
    )
    for path, original, rendered in targets:
        if rendered != original:
            if args.check:
                parser.exit(1, f"{path.name} permissions are out of sync with the shared policy.\n")
            path.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
