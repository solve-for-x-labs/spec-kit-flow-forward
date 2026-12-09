---
description: "Generate a self-contained visual HTML traceability and immutability board for stakeholders."
scripts:
  sh: scripts/bash/check-links.sh report --out flow-forward-report.html
  ps: scripts/powershell/check-links.ps1 report --out flow-forward-report.html
  py: scripts/python/flow_forward.py report --out flow-forward-report.html
---

## User Input

```text
$ARGUMENTS
```

## Goal

Generate a single-file, zero-dependency HTML traceability and immutability board (`flow-forward-report.html`)
that non-developers, PMs, and reviewers can open directly in any browser with Korean/English toggle,
an inline SVG dependency map, and one-click Markdown summary copying.

## Steps

1. From the repository root, run the deterministic visual board generator:

   ```text
   {SCRIPT}
   ```

   Pass optional flags only when requested by the user:
   - `--lang en` or `--lang ko` to set the default board language
   - `--out <path>` to write the HTML board to a custom path
   - `--strict` to exit non-zero on retired targets or duplicate references
   - `--skip-immutability` to inspect cross-feature links only

2. Report the output file path and overall verdict (`PASS` or `FAIL`) clearly to the user, noting any broken
   links, retired references, or modified locked feature directories surfaced on the board.

## Non-Mutation Safeguards

- **No spec or code mutation**: This command only writes the requested HTML report file and NEVER alters
  `spec.md`, `plan.md`, `tasks.md`, completed tasks, lockfiles, or application code.
- **Core delivery boundary**: Never alter or suppress `specify -> plan -> tasks -> implement -> converge`.
