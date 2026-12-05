---
description: "Verify cross-feature requirement references and immutability of locked feature directories."
scripts:
  sh: scripts/bash/check-links.sh check --format json
  ps: scripts/powershell/check-links.ps1 check --format json
  py: scripts/python/flow_forward.py check --format json
---

## User Input

```text
$ARGUMENTS
```

## Goal

Verify cross-feature requirement traceability and historical immutability under the **flow-forward**
persistence model. Every check is deterministic and read-only: feature specifications, plans,
completed task records, and application code are never modified.

## Steps

1. From the repository root, run the deterministic checker:

   ```text
   {SCRIPT}
   ```

   Pass additional flags only when requested by the user:
   - `--fail-on-retired` to exit non-zero when a reference targets a `RETIRED`, `CANCELLED`, or `SUPERSEDED` requirement
   - `--skip-immutability` to validate cross-feature links only
   - `--format markdown` or `--format text` if the user wants a rendered table instead of JSON
   - `--config <path>` to load a custom configuration file

2. Inspect the JSON output directly (do not manually re-scan or guess counts):
   - Report the number of features scanned and total cross-feature references checked.
   - List every non-`linked` reference with its source file, line number, target feature, target requirement, and status (`missing_spec`, `missing_requirement`, `retired_target`, `self_reference`, or `duplicate_reference`).
   - If immutability checks ran, report the lockfile status and list any `modified` or `missing` locked feature directories along with their changed paths.

3. Suggest next steps without mutating any artifact:
   - For broken links (`missing_spec`, `missing_requirement`, `self_reference`), explain which target feature or requirement ID does not resolve so the author can correct the follow-up spec.
   - For `retired_target`, note the retirement marker and suggest linking the superseding feature requirement if one exists.
   - For immutability violations on a delivered feature directory, recommend reverting the accidental edit and capturing new intended behavior in a new feature directory via `__SPECKIT_COMMAND_SPECIFY__`.
   - To lock newly delivered feature directories, point the user to `__SPECKIT_COMMAND_FLOW-FORWARD_LOCK__`.

## Non-Mutation Safeguards

- **Read-only by default**: This command MUST NOT edit `spec.md`, `plan.md`, `tasks.md`, completed `[x]`/`[X]` tasks, lock files, or application code.
- **Core delivery boundary**: Never alter or replace `specify -> plan -> tasks -> implement -> converge`. Passing a link or immutability check verifies traceability only; it does not prove delivery convergence or authorize code changes.
- **No suppression**: Never silence broken references, immutability violations, or unresolved findings from `__SPECKIT_COMMAND_CONVERGE__`.
