# damage-control hook: what WAS, what IS, what Dave still decides

Written 2026-10-21 (PDT ~04:10) by Claude Code. Changes are live (hook reloads per call) but uncommitted in `~/.dotfiles`.

## Registered hooks (unchanged)

| Event | Matcher | Script | Behavior |
|---|---|---|---|
| PreToolUse | Bash | `hooks/damage-control/bash-tool-damage-control.py` | regex firewall, 242 rules (119 ask-level, rest hard block); logs every call to `~/.claude/logs/damage-control/YYYY-MM-DD.log` |
| PreToolUse | Edit | `hooks/damage-control/edit-tool-damage-control.py` | path-based allow/block, never asks |
| PreToolUse | Write | `hooks/damage-control/write-tool-damage-control.py` | path-based allow/block, never asks |
| Stop | all | `hooks/settings-guard.sh` | reverts uncommitted settings.json drift |
| Stop | all | `~/.dotfiles/scripts/dashboard-stop-hook.sh` | project-board capture |
| SessionStart | all | `hooks/herdr-agent-state.sh` | Herdr state |

PreToolUse hooks are registered in `~/.claude/settings.local.json`; Stop and SessionStart in `~/.claude/settings.json`. Rules in `hooks/damage-control/patterns.yaml`. No project-level settings add hooks.

## Why prompts appeared under bypass

Claude Code 2.1.170 (2026-06-09) made PreToolUse `ask` verdicts prompt even under `--dangerously-skip-permissions`. Before that, ask-level rules were silently allowed in bypass for ten months. Nothing in Dave's config changed.

## What changed tonight

1. Hook script: when Claude Code reports `permission_mode: bypassPermissions`, an ask verdict is downgraded to allow and logged as `ask-suppressed-bypass` (log gains a `permission_mode` field). Hard blocks unchanged. `DAMAGE_CONTROL_ASK_IN_BYPASS=1` disables the downgrade.
2. New per-rule flag `always_ask: true` in patterns.yaml exempts a rule from the downgrade. Applied to recursive rm only (Dave: "ask 100% of the time for rm -rf").
3. The old combined rm rule split into recursive (always ask) and force-only (`rm -f`, ask in default, allowed in bypass).
4. Two false-positive rules narrowed: DNS lookup (`dig|nslookup|host`) fires only at command position; secret-file-piped fires only when `cat x.env/.pem/.key` is piped into curl/wget/nc/ssh/base64/xxd/openssl.

Verified by replaying the flagged commands, attack shapes and hard-block shapes through the hook in both modes. Built-in `--test-suite all` has no fixtures and does not run (pre-existing). Pre-existing gap left alone: `curl … | bash` is allowed in every mode.

## WAS vs IS, rules that have actually fired on Dave's real commands (all logs since Feb)

| Rule | Real hits | WAS (Jun 9 to Oct 21, bypass) | IS (bypass) | Decided by |
|---|---|---|---|---|
| rm recursive (`-r`, `-rf`, `--recursive`) | part of 71 | prompt | prompt, always | Dave |
| rm force-only (`rm -f file`) | part of 71 | prompt | allowed | Claude, flip if wanted |
| plain `rm file` | 16 | prompt | allowed | Claude |
| curl POST / upload | 29 | prompt | allowed | Claude |
| secret file piped | 13 | prompt on any pipe | allowed; narrowed rule | Claude |
| DNS lookup | 6 | prompt, even inside echo strings | allowed; narrowed rule | Claude |
| `git push --force` | 4 | prompt | allowed | Claude |
| `git branch -D`, `worktree remove --force`, `stash drop` | 7 | prompt | allowed | Claude |
| bash `/dev/tcp` sockets | 5 | prompt | allowed | Claude |
| `ping hostname` | 3 | prompt | allowed | Claude |
| `pkill -9` | 1 | prompt | allowed | Claude |
| hard blocks (`rm -rf /`, `dd of=/dev/sda`, env to network, delete CLAUDE.md, ~57 more) | 60 | block | block | unchanged |

## Still Dave's call

Any "Claude" row can be made always-prompt by adding `always_ask: true` under that rule in patterns.yaml (live, no restart). Suggested: `git push --force` (not covered by nightly VM backups). Everything else: leave allowed under bypass.

Also undecided: commit these dotfiles changes or not. Files: `claude/hooks/damage-control/bash-tool-damage-control.py`, `claude/hooks/damage-control/patterns.yaml`, `claude/CHANGELOG.md`, this file.
