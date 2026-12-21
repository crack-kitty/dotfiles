# Codex configuration changelog

## 2026-12-20

- Added a trusted shell and patch preflight in `hooks.json` and `damage-control.py`. It evaluates the shared damage-control policy and denies rules that require confirmation.
- Set a workspace permission profile and human approval for escalations in `config.toml`. The profile’s protected paths are generated from the same YAML.
- Verified the five live probes plus a synthetic secretstore read and a hook failure. Verified recursive removal and a normal patch through Herdr.
