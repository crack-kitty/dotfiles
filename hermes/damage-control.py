#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml"]
# ///
"""Translate Hermes shell hook events to the shared dotfiles policy."""

import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]


def absolute_target(path):
    if not isinstance(path, str) or not Path(path).expanduser().is_absolute():
        raise ValueError("Hermes file operations require an absolute path.")
    return path


def check_tool(payload):
    sys.path.insert(0, str(REPO / "scripts"))
    from damage_control import check_file, check_shell, load_policy, patch_targets

    tool = payload["tool_name"]
    args = payload["tool_input"]
    cwd = Path(payload["cwd"])
    policy = load_policy()

    if tool == "terminal":
        # An explicit workdir is authoritative. The Hermes hook wire supplies
        # only the process cwd when the terminal uses its own session cwd.
        workdir = args.get("workdir")
        if workdir:
            cwd = Path(absolute_target(workdir)).expanduser()
        return check_shell(args["command"], cwd, policy)
    if tool == "execute_code":
        return "Shared damage-control policy cannot inspect direct execute_code operations."
    if tool == "patch" and args.get("mode", "replace") == "patch":
        targets = patch_targets(args["patch"])
        if args.get("path"):
            targets.append((args["path"], "write"))
        for path, operation in targets:
            reason = check_file(absolute_target(path), cwd, policy, operation)
            if reason:
                return reason
        return None
    if tool in {"read_file", "search_files", "write_file", "patch"}:
        path = absolute_target(args["path"])
        operation = "read" if tool in {"read_file", "search_files"} else "write"
        reason = check_file(path, cwd, policy, operation)
        if tool == "search_files" and reason is None and not Path(path).expanduser().is_file():
            # A recursive search can open protected descendants independently
            # of its root path, even when its result list is subsequently filtered.
            return "Shared damage-control policy requires a single file as the search target."
        return reason
    raise ValueError("unsupported Hermes tool")


def main():
    try:
        payload = json.load(sys.stdin)
        event = payload["hook_event_name"]
        if event == "pre_llm_call":
            context = (REPO / "agent-instructions" / "shared.md").read_text(encoding="utf-8")
            print(json.dumps({"context": context}))
            return
        if event != "pre_tool_call":
            raise ValueError("unsupported Hermes event")
        reason = check_tool(payload)
    except Exception:
        # Hermes may display the hook's diagnostics to the model. Keep raw
        # arguments, local paths, dependency errors, and payload data out of them.
        reason = "Shared damage-control policy could not validate the Hermes call. File targets must be absolute."

    print(json.dumps({"action": "block", "message": reason} if reason else {}))


if __name__ == "__main__":
    main()
