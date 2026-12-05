---
description: "Record Git tree hashes for delivered feature directories to verify flow-forward immutability."
scripts:
  sh: scripts/bash/check-links.sh lock --format json
  ps: scripts/powershell/check-links.ps1 lock --format json
  py: scripts/python/flow_forward.py lock --format json
---

## User Input

```text
$ARGUMENTS
```

## Goal

Record Git tree hashes (`git rev-parse HEAD:specs/<feature-id>`) for delivered feature directories
in `.specify/flow-forward-locks.json` so subsequent checks can detect accidental edits to historical
specifications, plans, or task records.

## Steps

1. Determine which delivered feature directories to lock from `$ARGUMENTS`:
   - Explicit feature IDs (for example `001-backup-retry`), OR
   - `--all-complete` to select every feature whose `tasks.md` has at least one task and all tasks marked `[x]`/`[X]`.
   - If `$ARGUMENTS` is empty, run `{SCRIPT} --all-complete --dry-run` first to preview eligible features and ask the user to confirm before writing the lockfile.

2. Execute the lock command from the repository root:

   ```text
   {SCRIPT} <feature-id-or-flags>
   ```

   Useful flags:
   - `--dry-run` to inspect the tree hashes without writing `.specify/flow-forward-locks.json`
   - `--ref <git-ref>` to record hashes from a specific commit or tag instead of `HEAD`
   - `--lock-file <path>` to target a custom lockfile path

3. Report the result using only values returned by the script:
   - Newly locked features with their recorded Git tree hashes and commit SHA
   - Already-locked features that remained unchanged
   - Any features rejected because of uncommitted changes, untracked files, or missing Git history (tell the user to commit the feature directory before locking)

4. Remind the user that `__SPECKIT_COMMAND_FLOW-FORWARD_CHECK__` (or `verify-immutable` in CI) will now verify these directories against the recorded tree hashes.

## Non-Mutation Safeguards

- **No spec or code edits**: This command ONLY writes lock metadata to `.specify/flow-forward-locks.json` (and writes nothing when `--dry-run` is set). It MUST NOT edit `spec.md`, `plan.md`, `tasks.md`, completed tasks, or application code.
- **No silent lock overwrites**: Never pass `--force` unless the user explicitly asks to re-baseline an existing lock entry and understands the audit impact.
- **Core delivery boundary**: Locking records historical immutability after delivery. It does not substitute for `__SPECKIT_COMMAND_CONVERGE__`, suppress open findings, or implicitly authorize application-code changes.
