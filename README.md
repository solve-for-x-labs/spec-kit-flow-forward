<p align="center">
  <img src="docs/assets/hero.svg" alt="Spec Flow-Forward — Official Spec Kit Community Extension" width="100%">
</p>

<h1 align="center">Spec Flow-Forward for Spec Kit</h1>

<p align="center">
  <strong>Keep delivered specs immutable, verify cross-feature requirement links, and share a 1-file visual HTML traceability board with your team.</strong>
</p>

<p align="center">
  <a href="README.md"><strong>English</strong></a> · <a href="README.ko.md">한국어 (비개발자·PM 가이드 포함)</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Spec%20Kit-Official%20Community%20Catalog-0f62fe?style=flat-square" alt="Official Spec Kit Community Catalog">
  <img src="https://img.shields.io/badge/python-%3E%3D3.9%20stdlib%20only-3776ab?style=flat-square" alt="Python 3.9+ stdlib only">
  <img src="https://img.shields.io/badge/license-MIT-10b981?style=flat-square" alt="MIT License">
</p>

---

## Why Spec Flow-Forward?

Under the **flow-forward** persistence model in [Spec Kit](https://github.com/github/spec-kit), completed feature directories (`specs/<feature-id>/`) remain intact as historical records. When requirements evolve, teams create a new feature directory instead of overwriting delivered specs.

Without automated verification, two silent mistakes creep into fast-moving teams:

1. A follow-up `spec.md` links to a feature directory or requirement ID that does not exist (or was retired).
2. A pull request accidentally edits or adds files inside a previously delivered feature directory.

**Spec Flow-Forward** catches both deterministically using zero-dependency Python 3.9+ — and turns the result into a **self-contained HTML visual board (`flow-forward-report.html`)** with an inline SVG traceability map, Korean/English toggle, and 1-click PR/Slack summary copy so **PMs, founders, and non-developers** can verify project integrity in seconds.

## 30-Second Install & Quickstart

Listed in the official [Spec Kit Community Extension Catalog](https://github.com/github/spec-kit):

```bash
# Install directly from the official Spec Kit catalog
specify extension add flow-forward

# Or install directly from a release tag archive
specify extension add flow-forward --from https://github.com/solve-for-x-labs/spec-kit-flow-forward/archive/refs/tags/v0.1.0.zip

# Or install from a local checkout
specify extension add --dev /path/to/spec-kit-flow-forward
```

### Generate the visual HTML board in 1 command

```bash
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py report --out flow-forward-report.html
open flow-forward-report.html
```

Or invoke `/speckit.flow-forward.report` directly inside your coding agent.

## Commands

| Command | Purpose |
| --- | --- |
| `/speckit.flow-forward.report` | Generate a self-contained bilingual HTML traceability & immutability board (`flow-forward-report.html`) with inline SVG dependency graph |
| `/speckit.flow-forward.check` | Verify cross-feature requirement links in `## Related requirements` and locked feature directory immutability |
| `/speckit.flow-forward.lock` | Record Git tree hashes for delivered feature directories into `.specify/flow-forward-locks.json` |

Optional hooks are registered for `after_specify` and `after_tasks` (configurable in `.specify/extensions.yml`).

## Architectural Boundary

- **Opt-in only**: Nothing is enforced unless a team installs this extension.
- **No core delivery changes**: Leaves Spec Kit's `specify -> plan -> tasks -> implement -> converge` loop completely unchanged.
- **No spec or code mutation**: `check`, `verify-immutable`, `graph`, and `report` never edit `spec.md`, `plan.md`, `tasks.md`, completed tasks, or application code. `lock` only writes Git tree-hash metadata to `.specify/flow-forward-locks.json`.

## Reference Conventions

Add a `## Related requirements` section (or `## Supersedes` / `## Extends`, configurable in `flow-forward-config.yml`) to a follow-up `spec.md`. Both Markdown links and canonical shorthand are supported; fenced code blocks and HTML comments are ignored.

```markdown
## Related requirements

- [FR-001](../001-backup-retry/spec.md): Alert operator only after the single retry also fails.
- 001-backup-retry NFR-001
```

### Verification Statuses

| Status | Meaning | Default Exit Code |
| --- | --- | --- |
| `linked` | Target `spec.md` exists and requirement ID is active | `0` |
| `retired_target` | Target requirement exists but is marked `RETIRED`, `CANCELLED`, or `SUPERSEDED` | `0` (`1` with `--fail-on-retired`) |
| `duplicate_reference` | Identical `(target_feature, target_requirement)` repeated in the same spec | `0` (`1` with `--fail-on-duplicate` or `--strict`) |
| `missing_spec` | Target feature directory or `spec.md` does not exist | `1` |
| `missing_requirement` | Target `spec.md` exists but does not define the requirement ID | `1` |
| `self_reference` | Feature references itself | `1` |

## CLI Usage & CI Gating

```bash
# 1-file visual HTML traceability board (KO/EN toggle + inline SVG graph)
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py report --out flow-forward-report.html --lang en

# Cross-feature links & locked feature verification (text, json, markdown, or html)
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py check
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py check --format json > report.json
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py check --format html --out board.html

# Lock completed feature directories (preview first with --dry-run)
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py lock --all-complete --dry-run
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py lock 001-backup-retry

# Verify locked directories (or compare since a specific Git ref)
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py verify-immutable
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py verify-immutable --feature 001-backup-retry --since main

# Emit dependency graph (Mermaid or JSON) and detect cycles
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py graph --format mermaid
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py graph --format json --fail-on-cycle
```

### CI Contract (`jq`)

```bash
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py check --format json > report.json
jq -e 'all(.features[]; all(.related_requirements[]?; .status == "linked"))' report.json
```

## Configuration

Installing the extension scaffolds `.specify/extensions/flow-forward/flow-forward-config.yml` from `config/flow-forward-config.template.yml`. Personal overrides go in `flow-forward-config.local.yml`.

```yaml
specs_dir: "specs"
related_section_headings:
  - "Related requirements"
  - "Supersedes"
  - "Extends"
requirement_id_pattern: "(?:FR|NFR|SC|US)-\\d+"
immutable_features: []
fail_on_retired: false
lock_file: ".specify/flow-forward-locks.json"
```

Environment overrides: `SPECKIT_FLOW_FORWARD_SPECS_DIR`, `SPECKIT_FLOW_FORWARD_LOCK_FILE`, `SPECKIT_FLOW_FORWARD_REQUIREMENT_ID_PATTERN`, `SPECKIT_FLOW_FORWARD_FAIL_ON_RETIRED`.

## Development & Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT
