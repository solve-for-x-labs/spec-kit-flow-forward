# Changelog

## 0.2.0 (2026-12-09)

- Added `report` subcommand and `check --format html` (`--lang ko|en`, `--out <file>`): generates a
  self-contained single-file HTML Traceability & Immutability Board with traffic-light verdicts,
  zero-dependency inline SVG dependency graph, feature cards, Korean/English toggle, and one-click
  PR/Slack Markdown copy.
- Added `/speckit.flow-forward.report` extension command (`commands/report.md`) and updated bash and
  Windows PowerShell 5.1 wrappers to forward `report`.
- Added bilingual documentation (`README.md`, `README.ko.md`) and visual hero (`docs/assets/hero.svg`).

## 0.1.0 (2026-12-05)

- Initial release of the opt-in `flow-forward` Spec Kit extension.
- Added `speckit.flow-forward.check` and `speckit.flow-forward.lock` commands with optional
  `after_specify` and `after_tasks` hooks.
- Added zero-dependency Python 3.9+ engine (`scripts/python/flow_forward.py`) with `check`, `lock`,
  `verify-immutable`, and `graph` subcommands, plus bash and Windows PowerShell 5.1 wrappers.
- Added configurable settings template (`config/flow-forward-config.template.yml`) and `jq`-compatible
  JSON output for CI gating.
