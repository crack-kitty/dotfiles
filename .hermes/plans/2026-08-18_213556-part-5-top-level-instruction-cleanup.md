# Part 5 Top-Level Instruction Cleanup Plan

> **For Hermes:** Execute this plan in review-gated batches. Use fresh read-only subagents for semantic audits, then separate implementation and review passes. Do not begin file edits until Dave approves the audit matrix.

**Goal:** Review every inferred top-level project instruction source from `/home/dave/agentinstruct.md`, remove stale or duplicated former-global policy, preserve verified project-specific guidance, and add only locally relevant missing rules.

**Architecture:** The Step 4 global shared policy remains canonical and unchanged unless the audit exposes a genuine cross-client omission. Project-root files should contain only repository-specific commands, architecture, invariants, safety boundaries, and client mechanics. Import shims and symlink aliases remain entrypoints rather than independent policy bodies.

**Scope boundary:** Part 5 covers inferred top-level project/check-out instructions only. It excludes the two completed global entrypoints and excludes Part 6’s vendor, generated, cache, nested, fixture, and remaining-inventory files.

---

## Current context and assumptions

Step 4 is committed and pushed on `/home/dave/.dotfiles` `production` at `f50ea4c1d5474b8ba9194b8244cbd5bce774807f`. The current global policy sources are:

- `/home/dave/.dotfiles/agent-instructions/shared.md`
- `/home/dave/.dotfiles/agent-instructions/codex.md`
- `/home/dave/.dotfiles/claude/CLAUDE.md`

Part 5 must compare each project file against:

1. the new effective shared/global policy;
2. the former-global clusters preserved in `/home/dave/agentinstruct.md`’s Step 3 appendix;
3. the project’s current code, manifests, scripts, docs, and live configuration;
4. relevant OpenBrain project facts and tasks before any web research.

Do not assume a large file is wrong. For example, OnRamp and Hermes may legitimately need detailed project contracts. The target is stale or misplaced policy, not an arbitrary line-count reduction.

## Canonical target inventory

### Production and infrastructure roots

- `/apps/onramp/.agents/README.md`
  - Alias only: `/apps/onramp/.claude/CLAUDE.md`
- `/home/dave/.hermes/hermes-agent/AGENTS.md`
  - Nested `apps/desktop/AGENTS.md` is Part 6, not Part 5.
- `/home/dave/mission-control/CLAUDE.md`

### Application and tool roots

- `/home/dave/appdev/appointbook/CLAUDE.md`
- `/home/dave/appdev/fli/AGENTS.md`
- `/home/dave/appdev/fli/CLAUDE.md`
- `/home/dave/appdev/mcp/claudememkeep/CLAUDE.md`
- `/home/dave/appdev/openbrain/CLAUDE.md`
- `/home/dave/appdev/pp-cli/cli-printing-press/AGENTS.md`
  - Import shim only: `/home/dave/appdev/pp-cli/cli-printing-press/CLAUDE.md`
- `/home/dave/apps2build/apidash/CLAUDE.md`
  - This directory is not currently a Git worktree; no edit should occur without an explicit handling decision.

### n8n and trading roots

- `/home/dave/n8n/clearhead/AGENTS.md`
  - Import shim only: `/home/dave/n8n/clearhead/CLAUDE.md`
- `/home/dave/n8n/stockagent/AGENTS.md`
- `/home/dave/n8n/stockagent/CLAUDE.md`
- `/home/dave/n8n/stockmaster/AGENTS.md`
- `/home/dave/n8n/stockmaster/CLAUDE.md`

### Temporary checkouts: classify, do not edit by default

- `/home/dave/temp/onramp-main-review/.agents/README.md`
- `/home/dave/temp/onramp-pr72-review/AGENTS.md`

These are review checkouts, not durable policy sources. Compare them with `/apps/onramp`, record whether they are mirrors or branch-specific, and skip edits unless Dave explicitly promotes one to a durable source.

## Existing-work protection

At planning time, several target repositories are not clean. Before execution, re-read every status and capture file hashes. Never reset, restore, clean, or overwrite these changes.

| Repository | Existing state observed during planning |
|---|---|
| `/apps/onramp` | untracked `.graphifyignore`, `external-available/hermes.yml` |
| `/home/dave/appdev/appointbook` | untracked `output.md`, `r2-storage-options.md`, `tasks/` |
| `/home/dave/appdev/fli` | modified `AGENTS.md` |
| `/home/dave/appdev/pp-cli/cli-printing-press` | modified canonical and generated/fixture `AGENTS.md` files |
| `/home/dave/n8n/clearhead` | modified `AGENTS.md` |
| `/home/dave/n8n/stockmaster` | untracked `AGENTS.md`, `CLAUDE.md` |
| `/home/dave/temp/onramp-pr72-review` | modified `AGENTS.md` |

The current working-tree version, not `HEAD`, is the user-owned baseline where an instruction file is already modified. The audit must separate pre-existing edits from proposed Part 5 edits.

---

## Execution plan

### Task 1: Freeze scope and baselines

**Objective:** Produce a reproducible, non-destructive baseline before analysis.

**Actions:**

1. Re-scan `/home/dave` and `/apps/onramp` without following directory symlinks.
2. Verify that the top-level classifications in `/home/dave/agentinstruct.md` still resolve.
3. For each canonical target, record:
   - resolved path and alias relationship;
   - line/byte count and SHA-256;
   - Git root, branch, tracked/untracked state, and file-specific diff;
   - whether it is an import shim, symlink, generated file, or independent body.
4. Reconcile any inventory drift before continuing.
5. Save the audit baseline outside target repositories or append it to `/home/dave/agentinstruct.md` only after Dave approves that documentation change.

**Validation:** Every inferred top-level scope maps to exactly one or, where intentionally client-specific, two canonical bodies. No alias is counted as an independent policy.

### Task 2: Build a global-duplication taxonomy

**Objective:** Define what project files should inherit globally versus retain locally.

**Shared/global rules to remove from project files when duplicated without local nuance:**

- generic instruction precedence;
- secrets and destructive-operation boilerplate;
- generic commit/push/deploy approval wording;
- generic evidence, root-cause, verification, and completion prose;
- generic OpenBrain/OpenSkills routing;
- Dave’s timezone and generic writing style;
- generic delegation/model-selection rules;
- former global planning, warning, citation, provenance, vocabulary, and task-file catalogs.

**Rules to retain locally when project-specific:**

- exact build, test, lint, release, and deployment commands;
- architecture, ownership, schemas, generated-file boundaries, and invariants;
- repository-specific safety constraints and recovery procedures;
- verified environment/service names and operational workflows;
- project naming distinctions such as AutoTrader versus StockMaster;
- client-specific mechanics that cannot be inherited from the global adapter.

**Validation:** The taxonomy must not remove project-specific safety merely because a shorter global rule exists.

### Task 3: Run parallel read-only semantic audits

**Objective:** Produce a file-by-file recommendation matrix without editing.

Use separate review groups so one project’s conventions do not contaminate another:

1. **Infrastructure/harness:** OnRamp, Hermes Agent, Mission Control.
2. **Applications/tools:** AppointBook, Fli, claudememkeep, OpenBrain, CLI Printing Press, API Dash.
3. **n8n/trading:** Clearhead, AutoTrader/stockagent, StockMaster.
4. **Temporary checkout classification:** both OnRamp review checkouts compared to production and their branch baseline.

For every canonical body, report:

- verified project-specific content to preserve;
- duplicated former-global content to remove;
- stale factual claims requiring source verification;
- client-specific content that belongs in an adapter rather than shared project policy;
- contradictions with the new global safety policy;
- alias/import structure to preserve or simplify;
- recommended action: `keep`, `thin`, `split`, `convert to import shim`, `archive`, or `skip`;
- expected line/context change, without using size as the deciding criterion.

Read manifests, scripts, neighboring documentation, tests, Git history, and OpenBrain. Use web research only for external current facts that cannot be established locally.

### Task 4: Present the Part 5 audit matrix for approval

**Objective:** Add a deliberate checkpoint before wholesale edits.

Write the complete audit and request list to `/home/dave/agentinstruct-part5-review.md`. Treat that file as the full reference, not as a single chat response.

Present the review conversationally in small chunks of roughly two to four related project scopes. Each chat section should contain only:

- the project names and canonical files;
- concise `keep`/`thin`/`split`/`shim`/`skip` recommendations;
- the most important proposed removals and additions;
- the explicit decisions Dave needs to make for that chunk.

Do not paste the complete matrix, large diffs, or hundreds of lines into chat. Record Dave’s decisions in the review file before presenting the next chunk.

The complete file should contain one compact table covering every target scope:

| Scope | Canonical body | Current condition | Proposed action | Key removals | Key additions | Risk |
|---|---|---|---|---|---|---|

Explicitly call out:

- files recommended for no change;
- repositories with pre-existing dirty instruction files;
- any proposed `AGENTS.md`/`CLAUDE.md` consolidation;
- API Dash’s lack of a Git worktree;
- temporary checkouts recommended for exclusion;
- any change that could alter more than one client’s effective instructions.

**Approval gate:** Do not edit target files until Dave approves this matrix or adjusts scope.

### Task 5: Implement approved edits in isolated repository batches

**Objective:** Apply only the approved changes while preserving repository ownership.

Process one repository at a time:

1. Re-read the exact current file and status immediately before editing.
2. Preserve pre-existing user changes and distinguish them in the diff.
3. Apply the smallest approved policy edit.
4. Keep import-only files as one-line imports unless the audit demonstrates a real client-specific requirement.
5. Do not create a second project instruction body merely to force symmetry between clients.
6. Do not edit generated, vendored, cache, nested, fixture, or Part 6 files.
7. Do not modify OnRamp service configuration or lifecycle state; this task concerns instruction documentation only.
8. Stop the batch if repository state changes concurrently.

Suggested batch order, from lowest coupling to highest operational risk:

1. claudememkeep and OpenBrain;
2. AppointBook and Fli;
3. CLI Printing Press;
4. Clearhead;
5. Mission Control;
6. AutoTrader and StockMaster;
7. Hermes Agent;
8. OnRamp last, only if its audit identifies real stale or duplicated content;
9. API Dash only after a repository/backup decision.

Do not commit or push any repository unless Dave separately authorizes it after reviewing the implemented diffs.

### Task 6: Validate each repository independently

**Objective:** Prove instruction behavior and avoid cross-repository collateral changes.

For each edited repository:

1. Run `git diff --check` scoped to edited files.
2. Confirm aliases/imports resolve and contain no accidental recursive imports.
3. Confirm no secrets, credentials, machine-local transient values, or dead URLs were introduced.
4. Run the repository’s documented focused checks when instruction edits changed command claims.
5. Verify every retained command against the actual manifest/script or a non-destructive help/dry-run path.
6. Compare effective global-plus-project instructions for duplication and contradiction.
7. Run fresh bounded Claude/Codex loading checks for representative import/pair patterns, not every file indiscriminately.
8. Re-check full Git status and prove pre-existing unrelated work remains unchanged.

### Task 7: Independent review and final report

**Objective:** Review policy quality separately from implementation.

Use two read-only passes:

- **Scope/policy review:** Did each file retain local invariants while removing only inherited or stale material?
- **Repository-safety review:** Were aliases, current dirty work, Git boundaries, and project-specific commands preserved?

Address findings in the owning repository only, rerun focused checks, then present:

- per-file before/after line and byte counts;
- exact files changed and intentionally skipped;
- preserved safety and project invariants;
- unresolved claims or repositories needing Dave’s decision;
- explicit confirmation that Part 6 was not started.

### Task 8: Update durable records

**Objective:** Keep the inventory and project memory aligned with reality.

After Dave approves the final diffs:

1. Update `/home/dave/agentinstruct.md` classifications and canonical/alias notes only where architecture changed.
2. Update the OpenBrain Part 5 task with completed, skipped, and blocked scopes.
3. Capture concise durable facts or incidents per affected project; do not store secrets or raw credentials.
4. Do not mark Part 5 complete until all approved repositories are verified.

---

## Likely files to change

The audit decides the final set. Candidate canonical files are:

- `/apps/onramp/.agents/README.md`
- `/home/dave/.hermes/hermes-agent/AGENTS.md`
- `/home/dave/appdev/appointbook/CLAUDE.md`
- `/home/dave/appdev/fli/AGENTS.md`
- `/home/dave/appdev/fli/CLAUDE.md`
- `/home/dave/appdev/mcp/claudememkeep/CLAUDE.md`
- `/home/dave/appdev/openbrain/CLAUDE.md`
- `/home/dave/appdev/pp-cli/cli-printing-press/AGENTS.md`
- `/home/dave/apps2build/apidash/CLAUDE.md`
- `/home/dave/mission-control/CLAUDE.md`
- `/home/dave/n8n/clearhead/AGENTS.md`
- `/home/dave/n8n/stockagent/AGENTS.md`
- `/home/dave/n8n/stockagent/CLAUDE.md`
- `/home/dave/n8n/stockmaster/AGENTS.md`
- `/home/dave/n8n/stockmaster/CLAUDE.md`

Aliases and temporary review checkouts are not presumed edit targets.

## Risks and tradeoffs

- **Inherited-policy assumptions:** Claude and Codex discover project instructions differently. A rule is removable only if the relevant client still receives it globally.
- **Current factual drift:** Version numbers, coverage claims, URLs, commands, and architecture summaries may be stale. Verify rather than rephrase.
- **Dirty repositories:** Several instruction files already contain uncommitted user work. Any implementation must preserve that baseline exactly.
- **Over-thinning:** Large project guides may be justified. Remove duplication, not operational knowledge.
- **Cross-client consolidation:** Converting a pair to one canonical body reduces drift but can erase legitimate client-specific behavior.
- **Temporary checkouts:** Editing review clones creates disposable policy drift and should normally be skipped.
- **API Dash:** Without Git history or rollback, editing carries higher recovery risk.
- **Scope creep:** Part 6 entries, nested instructions, generated copies, fixtures, caches, and vendor files remain out of scope.

## Approval questions

The plan recommends these defaults unless Dave changes them:

1. Treat temporary OnRamp review checkouts as compare-only and do not edit them.
2. Treat API Dash as audit-only until it is placed under Git or Dave explicitly accepts non-versioned edits.
3. Preserve detailed OnRamp and Hermes guides unless specific duplicated/stale sections are proven.
4. Require the audit matrix approval checkpoint before any Part 5 file edits.
5. Leave all commits and pushes for separate explicit authorization after the Part 5 diffs are reviewed.
