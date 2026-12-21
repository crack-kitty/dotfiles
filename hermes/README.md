# Hermes shared policy

`hooks.yaml` is the tracked Hermes configuration fragment. The Linux dotfiles installer merges it into the selected Hermes profile and preserves existing hooks. For a targeted sync, run `uv run --script scripts/sync-agent-hooks.py --client hermes` from dotfiles with the intended profile’s `HERMES_HOME` set. Accept only the reviewed commands through Hermes’s first-use consent. The tool hook uses the same tracked `patterns.yaml` as Claude Code and Codex. The context hook loads `agent-instructions/shared.md` on each turn.

The tool hook screens the configured terminal and file tools. It denies `ask` decisions and refuses raw `execute_code` because that tool can use direct file I/O. File tools require absolute or home-relative paths because the shell hook receives the Hermes process working directory. A terminal call's explicit `workdir` takes precedence over that process directory. `search_files` requires a single file because a recursive search can reach protected descendants.

This hook applies to the local Hermes tool dispatch where it is configured and trusted. Use backend filesystem and network restrictions for shell scripts, remote sessions, and other execution surfaces that can access data outside the hook’s view. Verify consent independently for each configured Hermes profile and gateway before relying on the hook.

Run `uv run --script hermes/test-damage-control.py` from the repository to exercise the adapter with synthetic events.
