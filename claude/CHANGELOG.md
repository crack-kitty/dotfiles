## 2026-12-21: Two-tier secrets that agents can actually use

**Added:** `scripts/agent_secret.py` (`~/.local/bin/agent-secret`, linked by install.conf.yaml, which also creates `~/.config/agent-secrets/` mode 700). Agents run `agent-secret list` and `agent-secret run SERVICE -- CMD`; Dave runs `grant`, `set`, `revoke`, `seal`, `unseal`, and `names` in his own terminal. `seal` encrypts the master store's `secrets.env` with gpg (AES256, throwaway gpg home, no cached passphrase), shreds the plain copy, and offers to seal any other store file the scanner flags. `grant` only works on a sealed store, so it always needs Dave's passphrase.

**Changed:** `scripts/pii_scan.py` flags the exact value of every granted key (and `~/.config/codex/env`), so none can reach a commit, a push, or a compaction summary. Damage control hard-blocks the admin subcommands for agents (`never_relaxed`), with fixtures. The shared policy describes both tiers for Claude Code, Codex, and Hermes.

**Restored:** `hooks/settings-guard.sh` reverts uncommitted `settings.json` drift again (it had been changed to report only), per Dave's standing rule.

**Why:** blocking the whole master store also blocked keys made for agents, such as the LubeLogger API key. Passwordless sudo means file ownership cannot keep a secret from an agent running as Dave, so the master store is protected by encryption, not permissions.

## 2026-12-20

- Tracked the damage-control hook registration in `settings.json` and migrated older local registrations. The same policy now supplies Claude Code, Codex, and Hermes.
- Added zero-access protection for `~/.secretstore/`, generated native Read denies for fixed paths, and limited the shared SSH exception to the exact approved `-i` argument.
- Updated `hooks/settings-guard.sh` to report settings drift without restoring the file over working-tree edits.

## 2026-12-18: Compaction hook names the entry a duplicate matched

**Fixed:** `hooks/compact-to-openbrain.sh` read the duplicate's id from the wrong field (`id` instead of OpenBrain's `ref_id`), so the log said "matches None". The first real `/compact` exposed it, together with a server-side problem: OpenBrain's duplicate check treated parts of the same summary as duplicates of each other because they share a headline. That part is fixed in the OpenBrain server, which now exempts "part N of M" siblings from the duplicate check.

## 2026-12-18: Shared secret/PII scanner for every agent and every push

**Added:**
- `scripts/pii_scan.py`, linked to `~/.local/bin/pii-scan` by install.conf.yaml: one scanner for Claude Code, Codex, Hermes, and the git hooks. Catches emails, phone numbers, SSNs, Luhn-valid card numbers, street addresses, dates of birth, private key blocks, credentials in URLs, bearer tokens, JWTs, password/secret/token/key values, and unlabeled high-entropy strings. `--redact` cleans text; `--git-staged` / `--git-range` scan added lines. Findings print masked. Exact non-sensitive values go in `.pii-allow` (repo) or `~/.config/pii-scan/allow` (machine). Tests: `scripts/test_pii_scan.py` (fixtures base32-encoded so the file passes both scanners).
- `githooks/pre-commit` now runs `pii-scan --git-staged` after gitleaks. New `githooks/pre-push` runs gitleaks and `pii-scan` over every commit being pushed, so commits made with skipped hooks are still caught before they leave the machine.
- `.github/workflows/secret-scan.yml`: the same two scans on GitHub for every push and pull request, as a backstop for pushes that skip local hooks. No third-party actions; gitleaks 8.30.1 pinned by sha256.
- `hooks/damage-control`: hard blocks (not asks, so bypass mode cannot wave them through) on `--no-verify` for commit/push/merge/rebase/am/cherry-pick/revert/pull, `git commit -n`, and `core.hooksPath` overrides other than `githooks`. New per-rule flag `never_relaxed: true` keeps a rule active in relaxed contexts such as commit messages.
- `agent-instructions/shared.md`: run `pii-scan` before committing, pushing, or saving to shared stores; never bypass git hooks. Regenerated `codex/AGENTS.md` and `claude/shared-agent-policy.md`. The same rule was added to Hermes's `~/.hermes/SOUL.md` (outside this repo; backup `SOUL.md.bak-pii-scan-20261218`).

**Changed:** `hooks/compact-to-openbrain.sh` imports the shared scanner instead of carrying its own copy, from an absolute path only (never the session's working directory).

**Why:** gitleaks only knows vendor token formats. Dave's rule: anything that misses personal data or generic secrets needs our own catcher, and it must cover every agent that can push this public repo. Verified: 21 must-catch and 20 must-keep cases, a scan of the two unpushed commits (clean), a throwaway clone where pre-commit blocked a leak and pre-push blocked the same leak after a skipped-hook commit, and 18 damage-control block/allow cases.

**Files:** ~/.dotfiles/scripts/pii_scan.py, ~/.dotfiles/scripts/test_pii_scan.py, ~/.dotfiles/.pii-allow, ~/.dotfiles/githooks/pre-commit, ~/.dotfiles/githooks/pre-push, ~/.dotfiles/.github/workflows/secret-scan.yml, ~/.dotfiles/claude/hooks/damage-control/patterns.yaml, ~/.dotfiles/claude/hooks/damage-control/bash-tool-damage-control.py, ~/.dotfiles/claude/hooks/compact-to-openbrain.sh, ~/.dotfiles/install.conf.yaml, ~/.dotfiles/agent-instructions/shared.md, ~/.dotfiles/codex/AGENTS.md, ~/.dotfiles/claude/shared-agent-policy.md, ~/.dotfiles/README.md, ~/.dotfiles/claude/CHANGELOG.md

## 2026-12-18: Compaction summaries saved to OpenBrain

**Added:**
- `hooks/compact-to-openbrain.sh`, wired to the `PostCompact` event (`manual|auto`) in `settings.json`. It writes the hook input to `~/.local/state/claude-compact/` first, runs the summary through gitleaks plus the script's own secret/PII catcher (emails, phone numbers, SSNs, Luhn-valid card numbers, street addresses, dates of birth, private keys, URL credentials, bearer tokens, JWTs, password/secret/token/key values, unlabeled high-entropy strings) and replaces findings with `[REDACTED:<rule>]` (a rescan by either scanner that still matches blocks the send; `gitleaks:allow` markers in the text are neutralized), splits it on line boundaries into parts of at most 400 words, and saves each part as a `fact` tagged `session-summary`, `compaction` with headline "Session summary: compaction <date time> part X of Y". Failed sends stay queued and are retried on the next compaction or with `--flush`; duplicate warnings and write-gate refusals move to `rejected/` and are logged as not saved. `--status` shows queue counts and recent log lines. The script always exits 0.
- Runtime files live outside the repo, mode 700/600: `config` (OpenBrain URL plus the path of the file that holds `OPENBRAIN_MCP_ACCESS_KEY`; the env var wins), `projects.conf` (folder-to-project mapping with a `*` catch-all; names must already exist in OpenBrain, and the script never creates a project), optional `catcher-allow` (exact random-looking ids the high-entropy rule may keep), queue, sent, rejected, and `hook.log`.
- `agent-instructions/shared.md`: agents save key decisions, completed work, and next steps to OpenBrain at each milestone of a long session. Regenerated `codex/AGENTS.md` and `claude/shared-agent-policy.md`.

**Why:** Compaction summaries were lost when a session ended. They are now searchable across agents.

**Other machines:** after `git pull`, create `~/.local/state/claude-compact/config` and `projects.conf`, and make the access key available. Without them the hook queues summaries locally and exits cleanly. Windows (`settings.windows.json`) is not wired.

**Files:** ~/.dotfiles/claude/hooks/compact-to-openbrain.sh, ~/.dotfiles/claude/settings.json, ~/.dotfiles/agent-instructions/shared.md, ~/.dotfiles/codex/AGENTS.md, ~/.dotfiles/claude/shared-agent-policy.md, ~/.dotfiles/claude/CHANGELOG.md

## 2026-11-01: Shared homelab login identity

**Changed:** Added the shared `aibot` SSH identity policy for eight configured homelab hosts, key location and failure handling, sudo/shared-workspace guidance, and Home Assistant's persistent SSH add-on account. Added Dave's preference for questions and copyable commands in the main chat. Regenerated both clients' shared instructions; `CLAUDE.md` already imports the generated policy.

**Why:** Distinguish bot sessions from Dave's personal login while retaining equivalent administrative access and shared editing.

**Files:** `agent-instructions/shared.md`, `codex/AGENTS.md`, `claude/shared-agent-policy.md`, `claude/CHANGELOG.md`.

## 2026-10-21: damage-control honors bypass mode; false-positive de-noise, round 2

**Changed:**
- `hooks/damage-control/bash-tool-damage-control.py`: when the hook input carries `permission_mode: bypassPermissions`, an `ask` verdict is downgraded to allow and logged as `ask-suppressed-bypass` (new `permission_mode` field in the JSONL log). Hard blocks are unchanged. `DAMAGE_CONTROL_ASK_IN_BYPASS=1` restores prompting.
- `hooks/damage-control/bash-tool-damage-control.py` + `patterns.yaml`: new per-rule flag `always_ask: true` keeps a rule prompting even in bypass mode. Applied to recursive rm (`rm -r/-R/-rf/-fr/--recursive`, including inside ssh/`cd &&` chains). The old combined rm rule was split: recursive rm is always-ask; force-only `rm -f` and plain `rm file` ask in default mode and are allowed under bypass. Dave's call 2026-10-21: "ask 100% of the time for rm -rf; everything is backed up nightly, we can live a little dangerously."
- `hooks/damage-control/patterns.yaml`: DNS-exfil rule (`dig|nslookup|host`) now anchored to command position and handles `$(...)` in the hostname; "sensitive file piped" rule now requires the secret file as `cat`'s own argument and a pipe into a network or encoding tool

**Why:** Since Claude Code 2.1.170, hook `ask` decisions prompt even under `--dangerously-skip-permissions`, which Dave runs permanently and expects to be prompt-free (it was for the ten months before June). The hook now restores that contract itself instead of depending on the CLI. The two regex rules also fired on ordinary chained read-only commands and on a heredoc writing prose that mentioned the rules. Verified by replaying the flagged commands, eleven attack shapes and hard-block shapes through the hook in both modes: legitimate commands allowed, attacks still ask in default mode, hard blocks (`rm -rf /`, `printenv | nc`, `dd of=/dev/sda`) block in both modes; live hook input confirmed to carry `permission_mode`. Built-in `--test-suite all` has no fixtures file and does not run (pre-existing). Known pre-existing gap: `curl … | bash` is allowed in both modes.

**Files:** ~/.dotfiles/claude/hooks/damage-control/bash-tool-damage-control.py, ~/.dotfiles/claude/hooks/damage-control/patterns.yaml, ~/.dotfiles/claude/CHANGELOG.md

## 2026-09-29: Home-directory CLAUDE.md

**Added:**
- `home/CLAUDE.md`, linked to `~/CLAUDE.md` by install.conf.yaml

**Why:** Claude Code 2.1.285's built-in agents-md fallback loads `~/AGENTS.md` (the Codex instructions) when a session starts in `~` with no project CLAUDE.md. A home CLAUDE.md stops that fallback.

**Files:** ~/.dotfiles/home/CLAUDE.md, ~/.dotfiles/install.conf.yaml, ~/.dotfiles/claude/CHANGELOG.md

## 2026-07-19: OpenSkills private pilot integration

**Added:**
- Private OpenSkills repo submodule at `~/.dotfiles/openskills`
- Claude Code pilot skill symlinks for `session-to-skill-extractor`, `agentic-harness-designer`, and `browser-qa`
- CLAUDE.md guidance to treat OpenSkills as a portable package layer across Claude Code, Codex, and Hermes
- Codex AGENTS.md guidance to load only specific OpenSkills packages and keep model routing explicit

**Why:** OpenSkills contains private Nate B. Jones source material, so the source lives in a private repo while public dotfiles carry only submodule metadata and symlink paths. Existing Dave-specific skills remain the default; pilots merge into existing skills rather than replacing them.

**Files:** ~/.dotfiles/.gitmodules, ~/.dotfiles/openskills, ~/.dotfiles/claude/skills/session-to-skill-extractor, ~/.dotfiles/claude/skills/agentic-harness-designer, ~/.dotfiles/claude/skills/browser-qa, ~/.dotfiles/claude/CLAUDE.md, ~/.dotfiles/codex/AGENTS.md, ~/.dotfiles/claude/CHANGELOG.md

## 2026-05-02: Added Session End — Mandatory section

**Added:**
- "Session End — Mandatory" section with OpenBrain Auto-Save instructions
- Requires session summary capture to OpenBrain at end of every session
- Requires project board updates when project status/scope/next-steps change

**Files:** ~/.dotfiles/claude/CLAUDE.md, ~/.dotfiles/claude/CHANGELOG.md

## 2026-05-13: Retire OpenBrain project board

**Removed:**
- "Update project board" step from Session End — Mandatory section
- "Never skip this. The user does not update the board." trailing instruction

**Why:** User retired the project board system; it wasn't working for them. OpenBrain BLOCKER rule 8d9f01fc enforces at runtime so future sessions cannot revive it.

**Files:** ~/.claude/CLAUDE.md, ~/.claude/CHANGELOG.md

## 2026-05-25: Anti-slop writing rules

**Added:**
- `Writing and Prose Quality` section to CLAUDE.md — 12 inline rules covering em-dashes, filler, AI verbs/transitions, intensifiers, hollow claims, fabricated attribution, headings
- `Facts, Sources, and Claims` subsection under `Deterministic by Default` — extends grounding with live-verification and no-failed-research-narration rules
- `no-ai-slop` skill (SKILL.md + references/ai-writing-detection.md) — adapted from realrossmanngroup/no_ai_slop_writing_rules; source attribution line at top of each file
- Skipped `rossmann-voice` skill — too opinionated and domain-specific for general use

**Why:** Prose output from Claude (commits, PR descriptions, docs, replies) drifts toward em-dashes, "delve/leverage/utilize," dramatic headings, and hollow claims. Inline rules catch the common cases in all output; skill carries the full banned-words catalog and WRONG/RIGHT examples for dedicated writing tasks.

**Files:** ~/.dotfiles/claude/CLAUDE.md, ~/.dotfiles/claude/skills/no-ai-slop/SKILL.md, ~/.dotfiles/claude/skills/no-ai-slop/references/ai-writing-detection.md, ~/.dotfiles/claude/CHANGELOG.md

## 2026-05-25: Install jq via dotbot, harden statusline PATH

**Added:**
- `install.conf.yaml` shell block that downloads jq 1.8.1 to `~/.local/bin/jq` if missing (no sudo, mirrors the gitleaks prebuilt-binary pattern; cross-platform via `uname`-derived `${os}-${arch}` suffix)
- `export PATH="$HOME/.local/bin:$PATH"` at top of `statusline-command.sh` so it finds jq regardless of how Claude Code launches the script

**Why:** Statusline silently broke (empty model, 0% context, empty rate limits) on a machine where jq wasn't installed; every `jq` subshell failed and Bash treated the empty `$(...)` as a blank field. Claude Code launches the statusline with a PATH that excludes `~/.local/bin`, so installing there alone wasn't enough — the script needs to extend PATH itself.

**Files:** ~/.dotfiles/install.conf.yaml, ~/.dotfiles/claude/statusline-command.sh, ~/.dotfiles/claude/CHANGELOG.md

## 2026-05-25: Install GitHub CLI via dotbot

**Added:**
- `install.conf.yaml` shell block that extracts gh 2.92.0 to `~/.local/bin/gh` if missing (Linux only; uses `curl | tar -xzC --strip-components=2` to pull just the binary out of the official tarball)

**Why:** gh was the actual missing piece on a fresh machine (git/node/python ship with Ubuntu, gh doesn't). Matches the gitleaks/jq prebuilt-binary user-prefix pattern, no sudo required.

**Files:** ~/.dotfiles/install.conf.yaml, ~/.dotfiles/claude/CHANGELOG.md

## 2026-07-23: Add skill-fitness audit skill

**Added:**
- skill-fitness OpenSkills package: quarterly keep/merge/delete audit of the installed skill library, with deterministic inventory script

**Why:** The library grew to 38 skills with a creation gate (session-to-skill-extractor) but no deletion side. Skills that never fire or restate harness defaults cost context on every session.

**Note:** Helper scripts live in `scripts/`, not `bin/`. The damage-control hook blocks any Bash command containing `/bin/`, so a `bin/` directory would trip a false positive on every chmod and invocation.

**Files:** ~/.dotfiles/openskills/packages/skill-fitness/*, ~/.dotfiles/claude/skills/skill-fitness (symlink), ~/.dotfiles/claude/CHANGELOG.md

## 2026-07-23: Add feedback-flywheel distill skill

**Added:**
- feedback-flywheel OpenSkills package: monthly distill of history/lessons/memory/OpenBrain into proposed CLAUDE.md rule diffs, 3+ occurrence threshold

**Why:** Corrections were captured in four places (history JSONL, tasks/lessons.md, auto-memory, OpenBrain) but nothing harvested them into durable rules, so the same correction recurred across sessions.

**Files:** ~/.dotfiles/openskills/packages/feedback-flywheel/*, ~/.dotfiles/claude/skills/feedback-flywheel (symlink), ~/.dotfiles/claude/CHANGELOG.md

## 2026-07-23: Schedule the monthly flywheel distill via local cron

**Added:**
- `scripts/monthly-distill.sh` in the feedback-flywheel package: first-Monday guard evaluated in America/New_York, idempotent per day, explicit PATH for cron, headless `claude -p` run
- User crontab entry `0 9 1-7 * *` tagged `# flywheel-monthly-distill`

**Why:** A claude.ai cloud routine cannot do this job. Three of the distill's four capture surfaces (~/.claude/history, auto-memory, the report path) are local-only, so a cloud run would silently harvest OpenBrain alone. Cron cannot express "first Monday" (it ORs day-of-month with day-of-week), hence the in-script guard. CRON_TZ was deliberately NOT set at crontab scope because that would have shifted the existing graphify and dashboard jobs by four hours.

**Files:** ~/.dotfiles/openskills/packages/feedback-flywheel/scripts/monthly-distill.sh, ~/.dotfiles/openskills/packages/feedback-flywheel/SKILL.md, user crontab, ~/.dotfiles/claude/CHANGELOG.md

## 2026-07-23: Add dark-factory builder skill and pipeline

**Added:**
- dark-factory OpenSkills package: builder protocol for headless spec-to-branch runs
- ~/factory pipeline: spec inbox, factory-run runner, verify gate, report flow

**Why:** Spec-in/branch-out autonomy where the verify command is the entire quality system. Safe defaults for solo use: the runner rejects a spec whose verify already passes (a gate that cannot fail is not a gate), rejects a build that commits nothing, and lands work on a `factory/<runid>` branch unless a spec opts into `auto_merge`.

**Note:** The pipeline is versioned at `~/.dotfiles/factory` with `~/factory` symlinked by dotbot, so `./install` sets it up on a fresh machine. Runtime state (inbox/running/done/failed/work/logs) is gitignored.

**Files:** ~/.dotfiles/openskills/packages/dark-factory/*, ~/.dotfiles/claude/skills/dark-factory (symlink), ~/factory/*, ~/.dotfiles/claude/CHANGELOG.md

## 2026-07-23: Register new pilots in CLAUDE.md

**Changed:**
- OpenSkills pilots list now includes skill-fitness, feedback-flywheel, dark-factory

**Files:** ~/.dotfiles/claude/CLAUDE.md, ~/.dotfiles/claude/CHANGELOG.md

## 2026-07-27: Verification Before Done — proportional to blast radius

**Changed:**
- Expanded the "Verification Before Done" section with a mechanical three-question gate that
  runs before claiming a change is done: what could be wrong, what is the cheapest check that
  catches it, run it and report the real output.
- Listed the four non-verifications explicitly (tool returned success, validation passed,
  execution was green, it looked right), a ranked list of cheap checks, and the rule that
  verification scales UP with change size.
- Prompted by a live outage: a three-node n8n Code edit was left unverified while a smaller
  one-node edit in the same session was verified. The validator reported 0 errors on a node
  that could not compile, and the failure only surfaced when the node was first reached at
  runtime the next trading morning.

**Files:** ~/.claude/CLAUDE.md, ~/.claude/CHANGELOG.md

## 2026-08-18: Layer and thin global agent instructions

**Changed:**
- Added one canonical cross-client policy in `~/.dotfiles/agent-instructions/shared.md`
- Reduced the user-level `CLAUDE.md` to a stable user-level shared-policy import plus a thin Claude Code adapter
- Added generated `claude/shared-agent-policy.md` so the import works regardless of the dotfiles clone location
- Split Codex-only routing into `agent-instructions/codex.md` and made `codex/AGENTS.md` deterministic committed output
- Added `scripts/render-agent-instructions.py` with write, working-tree `--check`, and staged `--check-index` modes
- Added index-aware generated-output verification to the repository’s versioned pre-commit hook
- Updated the Windows installer to copy the shared-policy bridge into `~/.claude`
- Preserved explicit user authorization before commits, pushes, merges, tags, deployments, publication, or pull requests
- Documented Linux live-symlink and Windows installer behavior

**Why:** The former global files mixed durable policy, client routing, project procedures, tool mechanics, and writing catalogs. The layered design keeps one shared source, preserves client-specific behavior, substantially reduces always-loaded Claude context, and remains reproducible from the dotfiles repository.

**Files:** ~/.dotfiles/agent-instructions/*, ~/.dotfiles/codex/AGENTS.md, ~/.dotfiles/claude/CLAUDE.md, ~/.dotfiles/claude/shared-agent-policy.md, ~/.dotfiles/scripts/render-agent-instructions.py, ~/.dotfiles/scripts/install-windows-config.ps1, ~/.dotfiles/githooks/pre-commit, ~/.dotfiles/README.md, ~/.dotfiles/execplan/2026-08-18-thin-global-agent-instructions.md, ~/.dotfiles/claude/CHANGELOG.md

## 2026-08-19: Root dashboard Stop hooks at home

**Changed:**
- Updated the Claude Code and Codex Stop hook wiring so dashboard hooks run with `DASHBOARD_HOOK_CWD="$HOME"`
- Preserved the original shell cwd separately as `DASHBOARD_TRANSCRIPT_CWD` for exact transcript discovery
- Project attribution now comes from observed tool workdirs or the session's last durable candidate before the launch cwd is considered

**Why:** The prior Stop commands conflated transcript discovery with project attribution. A stale launch cwd could label cross-repository work as the wrong project even when the transcript contained the actual tool workdir.

**Files:** ~/.dotfiles/codex/hooks.json, ~/.dotfiles/claude/settings.json, ~/.dotfiles/claude/CHANGELOG.md, ~/appdev/dashboard/src/dashboard/report.py

## 2026-09-18: Herdr config and agent integrations under dotfiles

**Changed:**
- Moved `~/.config/herdr/config.toml` into `herdr/config.toml` and symlinked it back through dotbot
- Expanded the config from two lines to a full setup: catppuccin theme, sidebar sizing and row gaps, branch/git-status rows for spaces, in-app toasts on background agent state changes, and `resume_agents_on_restore`
- Added a prefix-free F-key layer (F2 workspace picker, F3/F4 workspace, F5/F6 agent, F7/F8 tab, F9 new tab, F10 sidebar, F12 navigate) alongside the unchanged `ctrl+b` prefix; bound `last_pane`, `switch_workspace`, and `focus_agent`, which Herdr ships empty
- Added two popup commands: scratch shell on `prefix+alt+t`, git status/log on `prefix+alt+s`
- Linked `~/.agents/skills/herdr` into `~/.codex/skills/` so Codex can use the Herdr skill for agent delegation, matching the existing `claude/skills/herdr` link
- Added install steps that fetch Herdr if missing, install the `claude` and `codex` integrations separately (`herdr integration install` takes one harness per invocation), and regenerate the skill from the installed binary
- Restored the Herdr `SessionStart` hook in `claude/settings.json`

**Why:** The Herdr config was unmanaged and would not survive a rebuild, and the skill was only visible to Claude Code, so Codex could not delegate. F-keys rather than `ctrl+<letter>` because Herdr intercepts direct bindings before the pane sees them and the shell and agent TUIs already claim nearly every control chord. The `SessionStart` hook had been absent from the committed settings, so the settings guard reverted it on every install; without it Claude panes do not resume their native conversations after a server restart.

**Files:** ~/.dotfiles/herdr/config.toml, ~/.dotfiles/install.conf.yaml, ~/.dotfiles/claude/settings.json, ~/.dotfiles/claude/CHANGELOG.md

## 2026-11-03

- Set `feedbackSurveyRate` to 0 in `claude/settings.json`

**Why:** Dave found the "How is Claude doing this session?" survey annoying and asked for it to stop.

**Files:** ~/.dotfiles/claude/settings.json, ~/.dotfiles/claude/CHANGELOG.md

## 2026-11-08

- Added `identityKeyUseExceptions` to the damage-control hook: an `ssh`/`scp`/`sftp` command may pass `~/.ssh/aibot_ed25519` as its identity file (`-i KEY` or `-o IdentityFile=KEY`). All other references to the key, and the rest of `~/.ssh/`, remain blocked.

**Why:** The zero-access rule on `~/.ssh/` blocked the shared `aibot` key outright, so agents could not use the homelab login the shared policy requires. Verified with 14 allow/block cases (cat, cp, `.pub`, chained commands, piped input and copying the key all still blocked) and a live `aibot@192.168.60.38` login.

**Files:** ~/.dotfiles/claude/hooks/damage-control/bash-tool-damage-control.py, ~/.dotfiles/claude/hooks/damage-control/patterns.yaml, ~/.dotfiles/claude/CHANGELOG.md

## 2026-11-14 — Spotify playlists must land in Dave's library

- Added a Dave's-defaults rule to `agent-instructions/shared.md` (rendered into `claude/shared-agent-policy.md` and `codex/AGENTS.md`): playlists created for Dave must be saved to his library and verified `SAVED`.
- Why: a Codex-created connector playlist (2026-11-13) was Spotify-owned and `NOT_SAVED`, so it didn't appear in the Spotify app.

## 2026-11-29

- Restored `feedbackSurveyRate: 0` in `claude/settings.json` (the 2026-11-03 change was never committed, so the settings guard reverted it).
- Codex `config.toml`: replaced deprecated `[features].multi_agent` with `[agents].enabled = true`.
- `.gitignore`: ignore `claude/state/`, `claude/skills/synced/`, and all `__pycache__/`.

**Files:** ~/.dotfiles/claude/settings.json, ~/.dotfiles/codex/config.toml, ~/.dotfiles/.gitignore, ~/.dotfiles/claude/CHANGELOG.md
