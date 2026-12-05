# Spec Flow-Forward for Spec Kit

Opt-in cross-feature requirement traceability and immutability verification for
[Spec Kit](https://github.com/github/spec-kit) projects using the **flow-forward** persistence
model.

## Why

Under the flow-forward persistence model, completed feature directories (`specs/<feature-id>/`)
stay intact as historical records. When requirements evolve, teams create a new feature directory
instead of editing delivered specifications, plans, or task records in place.

Because related decisions span multiple feature directories, two things are easy to miss in review:

1. A follow-up `spec.md` links to a feature directory or requirement ID that does not exist (or was
   retired).
2. A pull request accidentally edits or adds files inside a previously delivered feature directory.

This extension verifies both with a deterministic Python standard-library script. It is strictly
opt-in, read-only by default, and leaves Spec Kit's core `specify -> plan -> tasks -> implement ->
converge` delivery loop unchanged.

## Architectural boundary

- **Opt-in only**: Nothing is enforced unless a team installs this extension.
- **No core delivery changes**: Does not modify `specify`, `plan`, `tasks`, `implement`, or
  `converge`, and never suppresses unresolved convergence findings.
- **No spec or code mutation**: `check`, `verify-immutable`, and `graph` are strictly read-only.
  `lock` only writes Git tree-hash metadata to `.specify/flow-forward-locks.json` and never edits
  `spec.md`, `plan.md`, `tasks.md`, completed tasks, or application code.
- **No implicit code authorization**: Passing link or immutability checks verifies traceability and
  history preservation only; subsequent implementation work still flows through the normal Spec Kit
  delivery loop.

## Install

Requires Spec Kit `>=1.3.0,<2.0.0` and Python 3.9+ (no third-party runtime dependencies). Git is
optional for link checking and required for `lock` and `verify-immutable`.

From a release archive:

```bash
specify extension add flow-forward --from https://github.com/solve-for-x-labs/spec-kit-flow-forward/archive/refs/tags/v0.1.0.zip
```

From a local checkout while developing:

```bash
specify extension add --dev /path/to/spec-kit-flow-forward
```

Optional hooks are registered for `after_specify` and `after_tasks`. You can disable or customize
them in `.specify/extensions.yml`.

## Commands

After installation, two commands are available in your coding agent (rendered as skills or slash
commands depending on the active integration):

- `/speckit.flow-forward.check` (`/speckit-flow-forward-check`): verify cross-feature links in
  `## Related requirements` and check any locked feature directories for unexpected modifications.
- `/speckit.flow-forward.lock` (`/speckit-flow-forward-lock`): record Git tree hashes for delivered
  feature directories into `.specify/flow-forward-locks.json`.

## Reference conventions

Add a `## Related requirements` section (or `## Supersedes` / `## Extends`, configurable in
`flow-forward-config.yml`) to a follow-up `spec.md`. Both Markdown links and canonical shorthand
are supported; fenced code blocks and HTML comments are ignored.

```markdown
## Related requirements

- [FR-001](../001-backup-retry/spec.md): Alert operator only after the single retry also fails.
- 001-backup-retry NFR-001
```

Supported forms:

- Markdown links: `[FR-001](../001-backup-retry/spec.md)`,
  `[001-backup-retry FR-001](../001-backup-retry/spec.md#fr-001)`,
  `[Retry criterion](../001-backup-retry/spec.md#sc-001)`
- Canonical shorthand: `001-backup-retry FR-001`, `` `001-backup-retry FR-001` ``,
  `001-backup-retry: FR-001`, `001-backup-retry#NFR-001`, or table rows
  `| 001-backup-retry | FR-001 |`

### Verification statuses

| Status | Meaning | Default exit code |
| --- | --- | --- |
| `linked` | Target `spec.md` exists and requirement ID is active | `0` |
| `retired_target` | Target requirement exists but is marked `RETIRED`, `CANCELLED`, or `SUPERSEDED` | `0` (`1` with `--fail-on-retired`) |
| `duplicate_reference` | Identical `(target_feature, target_requirement)` repeated in the same spec | `0` (`1` with `--fail-on-duplicate` or `--strict`) |
| `missing_spec` | Target feature directory or `spec.md` does not exist | `1` |
| `missing_requirement` | Target `spec.md` exists but does not define the requirement ID | `1` |
| `self_reference` | Feature references itself | `1` |

## CLI usage & CI gating

Run the script directly without an agent:

```bash
# Check cross-feature links (and locked directories if a lockfile exists)
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py check

# Machine-readable JSON report (or --format markdown for PR summaries)
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py check --format json > report.json

# Lock completed feature directories (preview first with --dry-run)
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py lock --all-complete --dry-run
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py lock 001-backup-retry

# Verify locked directories (or compare a feature since a specific Git ref)
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py verify-immutable
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py verify-immutable --feature 001-backup-retry --since main

# Emit dependency graph (Mermaid or JSON) and detect cycles
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py graph --format mermaid
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py graph --format json --fail-on-cycle
```

### CI contract (`jq`)

The JSON output of `check --format json` supports strict `jq` gating:

```bash
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py check --format json > report.json
jq -e 'all(.features[]; all(.related_requirements[]?; .status == "linked"))' report.json
```

Exit codes:

- `0`: all references resolve (`linked`) and all locked features remain unchanged.
- `1`: any `missing_spec`, `missing_requirement`, `self_reference`, immutability violation, or
  configured strict failure (`--fail-on-retired`, `--fail-on-duplicate`, `--strict`).

## Configuration

Installing the extension scaffolds `.specify/extensions/flow-forward/flow-forward-config.yml` from
`config/flow-forward-config.template.yml`. Personal overrides can be placed in
`flow-forward-config.local.yml`.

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

Environment overrides: `SPECKIT_FLOW_FORWARD_SPECS_DIR`, `SPECKIT_FLOW_FORWARD_LOCK_FILE`,
`SPECKIT_FLOW_FORWARD_REQUIREMENT_ID_PATTERN`, `SPECKIT_FLOW_FORWARD_FAIL_ON_RETIRED`.

## Development

```bash
python3 -m unittest discover -s tests -v
pytest -v
```

## License

MIT
