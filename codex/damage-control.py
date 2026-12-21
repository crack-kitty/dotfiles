# /// script
# requires-python = ">=3.9"
# dependencies = ["pyyaml"]
# ///
"""Translate Codex PreToolUse calls into shared damage-control decisions."""

import json
from pathlib import Path
import sys


def evaluate(event):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from damage_control import check_patch, check_shell, load_policy

    if event["hook_event_name"] != "PreToolUse":
        raise ValueError("unexpected hook event")
    if event.get("tool_target_is_remote"):
        return "Shared damage-control policy cannot verify the remote tool target."
    tool_name = event["tool_name"]
    command = event["tool_input"]["command"]
    cwd = Path(event["cwd"])
    policy = load_policy()
    if tool_name == "Bash":
        return check_shell(command, cwd, policy)
    if tool_name == "apply_patch":
        return check_patch(command, cwd, policy)
    raise ValueError("unexpected tool name")


def main():
    try:
        reason = evaluate(json.load(sys.stdin))
    except Exception:
        reason = "Shared damage-control policy could not validate the tool input."
    if reason:
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }))


if __name__ == "__main__":
    main()
