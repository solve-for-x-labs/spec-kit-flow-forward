# Changelog

## 0.1.0 (2026-12-05)

- Initial release of the opt-in `flow-forward` Spec Kit extension.
- Added `speckit.flow-forward.check` and `speckit.flow-forward.lock` commands with optional
  `after_specify` and `after_tasks` hooks.
- Added zero-dependency Python 3.9+ engine (`scripts/python/flow_forward.py`) with `check`, `lock`,
  `verify-immutable`, and `graph` subcommands, plus bash and Windows PowerShell 5.1 wrappers.
- Added configurable settings template (`config/flow-forward-config.template.yml`) and `jq`-compatible
  JSON output for CI gating.
