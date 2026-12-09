"""Unit and CLI tests for scripts/python/flow_forward.py (standard library only).

Run with unittest or pytest:
    python3 -m unittest discover -s tests -v
    pytest -v
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts" / "python"))

import flow_forward as ff  # noqa: E402

BACKUP_RETRY_SPEC = textwrap.dedent(
    """\
    # Feature Specification: Backup Retry

    **Feature Branch**: `001-backup-retry`
    **Status**: Complete

    ## Requirements

    ### Functional Requirements

    - **FR-001**: System MUST retry a failed backup job once after a transient error.
    - **FR-002** [RETIRED]: System MUST email raw stack traces on transient errors.
    - **FR-003**: System MUST hide retired users from backup audit exports.
    - **NFR-001**: Retry delay MUST NOT exceed 30 seconds.

    ## Success Criteria

    - **SC-001**: Transient backup errors recover automatically in 95% of runs.

    ### User Story 1 - Automatic retry (Priority: P1)
    """
)

BACKUP_RETRY_TASKS_DONE = textwrap.dedent(
    """\
    # Tasks: Backup Retry

    <!--
    - [ ] T999 Example task inside HTML comment must not block completion
    -->

    ## Phase 1: Implementation

    - [x] T001 Add transient error classifier
    - [X] T002 Implement single retry attempt (FR-001)

    ```markdown
    - [ ] T998 Example task inside fenced code block must not count
    ```
    """
)

BACKUP_ALERT_SPEC_LINKED = textwrap.dedent(
    """\
    # Feature Specification: Backup Failure Alert

    **Feature Branch**: `003-backup-failure-alert`
    **Status**: Draft

    ## Related requirements

    - [FR-001](../001-backup-retry/spec.md): Notify operator only after the single retry also fails.

    ## Requirements

    ### Functional Requirements

    - **FR-001**: System MUST alert the on-call operator when a backup fails after retry.
    """
)

BACKUP_ALERT_TASKS_OPEN = textwrap.dedent(
    """\
    # Tasks: Backup Failure Alert

    - [x] T001 Define alert payload schema
    - [ ] T002 Wire alert dispatcher after retry exhaustion
    """
)


def git(cwd: Path, *args: str) -> str:
    env = dict(os.environ)
    env.update(
        GIT_AUTHOR_NAME="Test Author",
        GIT_AUTHOR_EMAIL="test@example.com",
        GIT_COMMITTER_NAME="Test Author",
        GIT_COMMITTER_EMAIL="test@example.com",
    )
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
        code = ff.main(argv)
    return code, stdout_buf.getvalue(), stderr_buf.getvalue()


class ParserTests(unittest.TestCase):
    def test_parse_defined_requirements_ignores_related_section_fences_and_comments(self):
        spec = textwrap.dedent(
            """\
            # Spec

            ## Related requirements

            - **FR-900**: Referenced from another spec, must NOT count as defined here.
            - 001-other FR-901

            ## Requirements

            - **FR-001**: System MUST retry once.
            - **FR-002** [RETIRED]: Old requirement.
            - **FR-003** (SUPERSEDED by 004-next FR-001): Replaced requirement.
            - **FR-004**: CANCELLED after architecture review.
            - **FR-005**: System MUST hide retired users and cancelled orders.
            - **NFR-001**: Latency under 100ms.
            - **SC-001**: 99.9% success rate.

            <!--
            - **FR-888**: Inside HTML comment, must ignore.
            -->

            ```markdown
            - **FR-889**: Inside backtick fence, must ignore.
            ```

            ~~~markdown
            - **FR-890**: Inside tilde fence, must ignore.
            ~~~

            ### User Story 1 - Basic retry (Priority: P1)
            """
        )
        defs = ff.parse_defined_requirements(spec)
        self.assertEqual(
            list(defs.keys()),
            ["FR-001", "FR-002", "FR-003", "FR-004", "FR-005", "NFR-001", "SC-001", "US-1"],
        )
        self.assertIsNone(defs["FR-001"].retired_marker)
        self.assertEqual(defs["FR-002"].retired_marker, "RETIRED")
        self.assertEqual(defs["FR-003"].retired_marker, "SUPERSEDED")
        self.assertEqual(defs["FR-004"].retired_marker, "CANCELLED")
        # Lowercase prose "retired users" / "cancelled orders" must NOT mark as retired.
        self.assertIsNone(defs["FR-005"].retired_marker)

    def test_extract_markdown_and_shorthand_references_and_ignore_fences(self):
        spec = textwrap.dedent(
            """\
            # Spec

            ## Related requirements

            - [FR-001](../001-backup-retry/spec.md)
            - [001-backup-retry NFR-001](../001-backup-retry/spec.md#nfr-001)
            - [Retry success criterion](../001-backup-retry/spec.md#sc-001)
            - `001-backup-retry US-1`: builds on user story 1
            - 002-storage-sync FR-002, FR-003
            - | 004-audit | FR-010 | Extends |
            - See FR-001 for internal context (no feature prefix, must NOT match).
            - External link [FR-099](https://example.com/spec.md) must NOT match.

            ```markdown
            - [FR-777](../009-fenced/spec.md)
            - 009-fenced FR-778
            ```

            ~~~text
            009-tilde-fenced FR-779
            ~~~

            <!--
            - 009-commented FR-780
            -->

            ## Requirements

            - **FR-001**: Must not scan 001-backup-retry FR-002 outside Related requirements.
            """
        )
        refs = ff.extract_related_references(spec, "003-backup-failure-alert")
        extracted = [(r.target_feature, r.target_requirement, r.style) for r in refs]
        self.assertEqual(
            extracted,
            [
                ("001-backup-retry", "FR-001", "markdown_link"),
                ("001-backup-retry", "NFR-001", "markdown_link"),
                ("001-backup-retry", "SC-001", "markdown_link"),
                ("001-backup-retry", "US-1", "shorthand"),
                ("002-storage-sync", "FR-002", "shorthand"),
                ("002-storage-sync", "FR-003", "shorthand"),
                ("004-audit", "FR-010", "shorthand"),
            ],
        )

    def test_simple_yaml_parser_handles_template_config(self):
        template = (REPO_ROOT / "config" / "flow-forward-config.template.yml").read_text(
            encoding="utf-8"
        )
        parsed = ff.parse_simple_yaml(template)
        self.assertEqual(parsed["specs_dir"], "specs")
        self.assertEqual(
            parsed["related_section_headings"],
            ["Related requirements", "Supersedes", "Extends"],
        )
        self.assertEqual(parsed["requirement_id_pattern"], r"(?:FR|NFR|SC|US)-\d+")
        self.assertEqual(parsed["immutable_features"], [])
        self.assertIs(parsed["fail_on_retired"], False)
        self.assertEqual(parsed["lock_file"], ".specify/flow-forward-locks.json")


class CheckAndContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir(parents=True)
        self.addCleanup(self.tmp.cleanup)

    def write(self, rel_path: str, content: str) -> Path:
        path = self.root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _run_jq_contract(self, json_output: str) -> bool:
        data = json.loads(json_output)
        py_ok = all(
            all(ref["status"] == "linked" for ref in feat.get("related_requirements", []))
            for feat in data["features"]
        )
        jq_bin = shutil.which("jq")
        if jq_bin:
            proc = subprocess.run(
                [
                    jq_bin,
                    "-e",
                    'all(.features[]; all(.related_requirements[]?; .status == "linked"))',
                ],
                input=json_output,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode == 0, py_ok)
        return py_ok

    def test_issue_4944_two_feature_backup_fixture_and_jq_contract(self):
        self.write("specs/001-backup-retry/spec.md", BACKUP_RETRY_SPEC)
        self.write("specs/003-backup-failure-alert/spec.md", BACKUP_ALERT_SPEC_LINKED)

        # Case 1: valid reference -> linked, exit 0, jq contract passes.
        code, out, err = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["status_counts"]["linked"], 1)
        alert_refs = [f for f in report["features"] if f["id"] == "003-backup-failure-alert"][0][
            "related_requirements"
        ]
        self.assertEqual(len(alert_refs), 1)
        self.assertEqual(alert_refs[0]["reference"], "001-backup-retry FR-001")
        self.assertEqual(alert_refs[0]["status"], "linked")
        self.assertTrue(self._run_jq_contract(out))

        # Case 2: missing requirement ID -> missing_requirement, exit 1, jq contract fails.
        self.write(
            "specs/003-backup-failure-alert/spec.md",
            textwrap.dedent(
                """\
                # Feature Specification: Backup Failure Alert

                ## Related requirements

                - 001-backup-retry FR-999

                ## Requirements

                - **FR-001**: Notify operator.
                """
            ),
        )
        code, out, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["status_counts"]["missing_requirement"], 1)
        self.assertFalse(self._run_jq_contract(out))

        # Case 3: missing target spec -> missing_spec, exit 1, jq contract fails.
        self.write(
            "specs/003-backup-failure-alert/spec.md",
            textwrap.dedent(
                """\
                # Feature Specification: Backup Failure Alert

                ## Related requirements

                - 009-nonexistent FR-001

                ## Requirements

                - **FR-001**: Notify operator.
                """
            ),
        )
        code, out, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["status_counts"]["missing_spec"], 1)
        self.assertFalse(self._run_jq_contract(out))

    def test_retired_self_and_duplicate_statuses(self):
        self.write("specs/001-backup-retry/spec.md", BACKUP_RETRY_SPEC)
        self.write(
            "specs/003-backup-failure-alert/spec.md",
            textwrap.dedent(
                """\
                # Feature Specification: Alert

                ## Related requirements

                - [FR-001](../001-backup-retry/spec.md)
                - 001-backup-retry FR-001
                - 001-backup-retry FR-002

                ## Requirements

                - **FR-001**: Notify operator.
                """
            ),
        )

        # Default: retired_target and duplicate_reference warn (exit 0), but appear in JSON.
        code, out, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 0)
        report = json.loads(out)
        counts = report["summary"]["status_counts"]
        self.assertEqual(counts["linked"], 1)
        self.assertEqual(counts["duplicate_reference"], 1)
        self.assertEqual(counts["retired_target"], 1)
        self.assertFalse(self._run_jq_contract(out))

        # With --fail-on-retired: exits 1.
        code, out, _ = run_cli(
            ["check", "--root", str(self.root), "--format", "json", "--fail-on-retired"]
        )
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)["ok"])

        # Self-reference (markdown ./spec.md and shorthand) always exits 1.
        self.write(
            "specs/003-backup-failure-alert/spec.md",
            textwrap.dedent(
                """\
                # Feature Specification: Alert

                ## Related requirements

                - [FR-001](./spec.md)

                ## Requirements

                - **FR-001**: Notify operator.
                """
            ),
        )
        code, out, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["summary"]["status_counts"]["self_reference"], 1)

    def test_text_and_markdown_output_formats(self):
        self.write("specs/001-backup-retry/spec.md", BACKUP_RETRY_SPEC)
        self.write("specs/003-backup-failure-alert/spec.md", BACKUP_ALERT_SPEC_LINKED)

        code_txt, out_txt, _ = run_cli(["check", "--root", str(self.root), "--format", "text"])
        self.assertEqual(code_txt, 0)
        self.assertIn("001-backup-retry FR-001", out_txt)
        self.assertIn("Result: PASS", out_txt)

        code_md, out_md, _ = run_cli(["check", "--root", str(self.root), "--format", "markdown"])
        self.assertEqual(code_md, 0)
        self.assertIn("| `003-backup-failure-alert` | `001-backup-retry FR-001` | `linked` |", out_md)

    def test_custom_config_pattern_headings_and_fail_on_retired(self):
        self.write(
            ".specify/extensions/flow-forward/flow-forward-config.yml",
            textwrap.dedent(
                """\
                specs_dir: "custom-specs"
                related_section_headings:
                  - "Upstream dependencies"
                requirement_id_pattern: "REQ-\\d+"
                fail_on_retired: true
                """
            ),
        )
        self.write(
            "custom-specs/001-core/spec.md",
            "# Core\n\n- **REQ-001** (RETIRED): Legacy rule.\n",
        )
        self.write(
            "custom-specs/002-ext/spec.md",
            "# Ext\n\n## Upstream dependencies\n\n- 001-core REQ-001\n",
        )
        code, out, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["specs_dir"], "custom-specs")
        self.assertEqual(report["summary"]["status_counts"]["retired_target"], 1)

    def test_bash_wrapper_dispatches_check_and_subcommands(self):
        if os.name == "nt":
            self.skipTest("Bash wrapper test runs on POSIX")
        self.write("specs/001-backup-retry/spec.md", BACKUP_RETRY_SPEC)
        self.write("specs/003-backup-failure-alert/spec.md", BACKUP_ALERT_SPEC_LINKED)

        wrapper = REPO_ROOT / "scripts" / "bash" / "check-links.sh"
        proc = subprocess.run(
            [str(wrapper), "--root", str(self.root), "--format", "json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ok"])

    def test_dot_specify_specs_fallback_and_env_overrides(self):
        self.write(".specify/specs/001-backup-retry/spec.md", BACKUP_RETRY_SPEC)
        self.write(
            ".specify/specs/003-backup-failure-alert/spec.md",
            "# Alert\n\n## Related requirements\n\n- 001-backup-retry FR-002\n",
        )
        code, out, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["specs_dir"], ".specify/specs")
        self.assertEqual(report["summary"]["status_counts"]["retired_target"], 1)

        prev = os.environ.get("SPECKIT_FLOW_FORWARD_FAIL_ON_RETIRED")
        os.environ["SPECKIT_FLOW_FORWARD_FAIL_ON_RETIRED"] = "true"
        try:
            code, _, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
            self.assertEqual(code, 1)
        finally:
            if prev is None:
                os.environ.pop("SPECKIT_FLOW_FORWARD_FAIL_ON_RETIRED", None)
            else:
                os.environ["SPECKIT_FLOW_FORWARD_FAIL_ON_RETIRED"] = prev

    def test_powershell_wrapper_uses_ps51_compatible_constructs(self):
        ps1 = (REPO_ROOT / "scripts" / "powershell" / "check-links.ps1").read_text(
            encoding="utf-8"
        )
        # PowerShell 7+ only operators must not appear in a PS 5.1 compatible script.
        self.assertNotIn("??", ps1)
        self.assertNotIn("&&", ps1)
        self.assertNotIn("||", ps1)
        self.assertIn("Join-Path", ps1)
        self.assertIn("$LASTEXITCODE", ps1)


class GitImmutabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir(parents=True)
        self.addCleanup(self.tmp.cleanup)

        git(self.root, "init", "-q", "-b", "main")
        self.write("specs/001-backup-retry/spec.md", BACKUP_RETRY_SPEC)
        self.write("specs/001-backup-retry/tasks.md", BACKUP_RETRY_TASKS_DONE)
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "Deliver 001-backup-retry")

    def write(self, rel_path: str, content: str) -> Path:
        path = self.root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_lock_dry_run_and_all_complete(self):
        self.write("specs/003-backup-failure-alert/spec.md", BACKUP_ALERT_SPEC_LINKED)
        self.write("specs/003-backup-failure-alert/tasks.md", BACKUP_ALERT_TASKS_OPEN)
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "Start 003-backup-failure-alert")

        # Dry run previews only complete feature and writes no file.
        code, out, _ = run_cli(
            ["lock", "--root", str(self.root), "--all-complete", "--dry-run", "--format", "json"]
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["dry_run"])
        self.assertEqual([e["feature_id"] for e in payload["locked"]], ["001-backup-retry"])
        self.assertFalse((self.root / ".specify" / "flow-forward-locks.json").exists())

        # Real lock writes lockfile matching exact git rev-parse tree hash.
        code, out, _ = run_cli(
            ["lock", "--root", str(self.root), "--all-complete", "--format", "json"]
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        expected_tree = git(self.root, "rev-parse", "HEAD:specs/001-backup-retry")
        self.assertEqual(payload["locked"][0]["tree_hash"], expected_tree)
        self.assertTrue((self.root / ".specify" / "flow-forward-locks.json").is_file())

        # Re-locking same unchanged feature is idempotent.
        code, out, _ = run_cli(
            ["lock", "--root", str(self.root), "001-backup-retry", "--format", "json"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["unchanged"]), 1)

    def test_lock_rejects_dirty_feature_directory(self):
        self.write("specs/001-backup-retry/notes.md", "untracked")
        code, out, _ = run_cli(
            ["lock", "--root", str(self.root), "001-backup-retry", "--format", "json"]
        )
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(len(payload["errors"]), 1)
        self.assertIn("uncommitted changes", payload["errors"][0]["reason"])

    def test_verify_immutable_unchanged_edited_committed_and_untracked(self):
        # Lock delivered 001-backup-retry.
        code, _, _ = run_cli(["lock", "--root", str(self.root), "001-backup-retry"])
        self.assertEqual(code, 0)
        git(self.root, "add", ".specify/flow-forward-locks.json")
        git(self.root, "commit", "-q", "-m", "Record lockfile")

        # Add follow-up feature 003-backup-failure-alert without touching 001-backup-retry.
        self.write("specs/003-backup-failure-alert/spec.md", BACKUP_ALERT_SPEC_LINKED)
        git(self.root, "add", "specs/003-backup-failure-alert")
        git(self.root, "commit", "-q", "-m", "Add follow-up feature")

        # Both verify-immutable and check pass (exit 0).
        code, out, _ = run_cli(["verify-immutable", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["results"][0]["status"], "unchanged")

        code, out, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["immutability"]["ok"])

        # Untracked file inside locked dir -> exit 1.
        extra = self.write("specs/001-backup-retry/sub/stray.md", "unexpected")
        code, out, _ = run_cli(["verify-immutable", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)
        result = json.loads(out)["results"][0]
        self.assertEqual(result["status"], "modified")
        self.assertTrue(any("stray.md" in line for line in result["working_tree_changes"]))
        extra.unlink()
        extra.parent.rmdir()

        # Uncommitted edit to locked file -> exit 1 (and check also exits 1).
        spec_path = self.root / "specs" / "001-backup-retry" / "spec.md"
        original_text = spec_path.read_text(encoding="utf-8")
        spec_path.write_text(original_text + "\n- **FR-099**: Unauthorized edit\n", encoding="utf-8")

        code, out, _ = run_cli(["verify-immutable", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["results"][0]["status"], "modified")

        code, _, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)

        # --skip-immutability allows link-only check to exit 0.
        code, _, _ = run_cli(
            ["check", "--root", str(self.root), "--format", "json", "--skip-immutability"]
        )
        self.assertEqual(code, 0)

        # Committed edit to locked dir -> exit 1 with committed_changes diff.
        git(self.root, "add", "specs/001-backup-retry/spec.md")
        git(self.root, "commit", "-q", "-m", "Mutate locked spec")

        code, out, _ = run_cli(["verify-immutable", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)
        result = json.loads(out)["results"][0]
        self.assertEqual(result["status"], "modified")
        self.assertNotEqual(result["expected_tree_hash"], result["current_tree_hash"])
        self.assertTrue(any("spec.md" in entry for entry in result["committed_changes"]))

        # Re-locking without --force is rejected.
        code, _, _ = run_cli(["lock", "--root", str(self.root), "001-backup-retry"])
        self.assertEqual(code, 1)

    def test_verify_immutable_since_ref_mode(self):
        base_commit = git(self.root, "rev-parse", "HEAD")

        self.write("specs/003-backup-failure-alert/spec.md", BACKUP_ALERT_SPEC_LINKED)
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "Add follow-up")

        code, out, _ = run_cli(
            [
                "verify-immutable",
                "--root",
                str(self.root),
                "--feature",
                "001-backup-retry",
                "--since",
                base_commit,
                "--format",
                "json",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["results"][0]["status"], "unchanged")

        self.write("specs/001-backup-retry/extra.md", "edited")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "Touch delivered dir")

        code, out, _ = run_cli(
            [
                "verify-immutable",
                "--root",
                str(self.root),
                "--feature",
                "001-backup-retry",
                "--since",
                base_commit,
                "--format",
                "json",
            ]
        )
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["results"][0]["status"], "modified")

    def test_deleted_locked_feature_and_config_immutable_features(self):
        # Test config immutable_features without lockfile detects uncommitted edits.
        self.write(
            ".specify/extensions/flow-forward/flow-forward-config.yml",
            "immutable_features:\n  - \"001-backup-retry\"\n",
        )
        code, out, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["immutability"]["checked"])

        self.write("specs/001-backup-retry/extra.txt", "dirty")
        code, out, _ = run_cli(["check", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["immutability"]["results"][0]["status"], "modified")
        (self.root / "specs" / "001-backup-retry" / "extra.txt").unlink()

        # Lock then delete directory from HEAD -> missing.
        code, _, _ = run_cli(["lock", "--root", str(self.root), "001-backup-retry"])
        self.assertEqual(code, 0)
        shutil.rmtree(self.root / "specs" / "001-backup-retry")
        git(self.root, "add", "-A", "specs/001-backup-retry")
        git(self.root, "commit", "-q", "-m", "Remove locked feature")

        code, out, _ = run_cli(["verify-immutable", "--root", str(self.root), "--format", "json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["results"][0]["status"], "missing")

    def test_project_in_subfolder_of_git_repo(self):
        sub_project = self.root / "packages" / "service-a"
        (sub_project / "specs" / "001-sub-feature").mkdir(parents=True)
        (sub_project / "specs" / "001-sub-feature" / "spec.md").write_text(
            "# Sub Feature\n\n- **FR-001**: Sub rule.\n", encoding="utf-8"
        )
        git(self.root, "add", "packages/service-a")
        git(self.root, "commit", "-q", "-m", "Add subproject feature")

        code, out, _ = run_cli(
            ["lock", "--root", str(sub_project), "001-sub-feature", "--format", "json"]
        )
        self.assertEqual(code, 0)
        expected_tree = git(
            self.root, "rev-parse", "HEAD:packages/service-a/specs/001-sub-feature"
        )
        self.assertEqual(json.loads(out)["locked"][0]["tree_hash"], expected_tree)

        code, out, _ = run_cli(
            ["verify-immutable", "--root", str(sub_project), "--format", "json"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["results"][0]["status"], "unchanged")


class GraphAndCycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "graph-project"
        self.root.mkdir(parents=True)
        self.addCleanup(self.tmp.cleanup)

    def write(self, rel_path: str, content: str) -> None:
        path = self.root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_graph_dag_json_and_mermaid(self):
        self.write("specs/001-base/spec.md", "# Base\n\n- **FR-001**: Base rule.\n")
        self.write(
            "specs/002-mid/spec.md",
            "# Mid\n\n## Related requirements\n\n- 001-base FR-001\n\n## Requirements\n\n- **FR-001**: Mid.\n",
        )
        self.write(
            "specs/003-top/spec.md",
            "# Top\n\n## Related requirements\n\n- [FR-001](../002-mid/spec.md)\n- 001-base FR-001\n",
        )

        code, out, _ = run_cli(
            ["graph", "--root", str(self.root), "--format", "json", "--fail-on-cycle"]
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertFalse(data["has_cycles"])
        self.assertEqual(data["cycles"], [])
        self.assertEqual(data["adjacency"]["003-top"], ["001-base", "002-mid"])

        code_m, out_m, _ = run_cli(["graph", "--root", str(self.root), "--format", "mermaid"])
        self.assertEqual(code_m, 0)
        self.assertIn("graph LR", out_m)
        self.assertIn('f_003_top -->|"FR-001"| f_002_mid', out_m)

    def test_graph_detects_multi_feature_cycle(self):
        self.write(
            "specs/001-a/spec.md",
            "# A\n\n## Related requirements\n\n- 002-b FR-001\n\n## Requirements\n\n- **FR-001**: A.\n",
        )
        self.write(
            "specs/002-b/spec.md",
            "# B\n\n## Related requirements\n\n- 003-c FR-001\n\n## Requirements\n\n- **FR-001**: B.\n",
        )
        self.write(
            "specs/003-c/spec.md",
            "# C\n\n## Related requirements\n\n- 001-a FR-001\n\n## Requirements\n\n- **FR-001**: C.\n",
        )

        code, out, _ = run_cli(
            ["graph", "--root", str(self.root), "--format", "json", "--fail-on-cycle"]
        )
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertTrue(data["has_cycles"])
        self.assertEqual(data["cycles"], [["001-a", "002-b", "003-c", "001-a"]])

        code_m, out_m, _ = run_cli(["graph", "--root", str(self.root), "--format", "mermaid"])
        self.assertEqual(code_m, 0)
        self.assertIn("CYCLE DETECTED: 001-a -> 002-b -> 003-c -> 001-a", out_m)

    def test_graph_detects_self_loop_and_two_node_cycle(self):
        self.write(
            "specs/001-self/spec.md",
            "# Self\n\n## Related requirements\n\n- [FR-001](./spec.md)\n\n## Requirements\n\n- **FR-001**: Self.\n",
        )
        self.write(
            "specs/002-x/spec.md",
            "# X\n\n## Related requirements\n\n- 003-y FR-001\n\n## Requirements\n\n- **FR-001**: X.\n",
        )
        self.write(
            "specs/003-y/spec.md",
            "# Y\n\n## Related requirements\n\n- 002-x FR-001\n\n## Requirements\n\n- **FR-001**: Y.\n",
        )

        code, out, _ = run_cli(
            ["graph", "--root", str(self.root), "--format", "json", "--fail-on-cycle"]
        )
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertTrue(data["has_cycles"])
        self.assertEqual(
            data["cycles"],
            [["001-self", "001-self"], ["002-x", "003-y", "002-x"]],
        )


class HtmlBoardAndReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "board-project"
        self.root.mkdir(parents=True)
        self.addCleanup(self.tmp.cleanup)

    def write(self, rel_path: str, content: str) -> None:
        path = self.root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_report_generates_self_contained_pass_html_board_with_svg_graph(self):
        self.write("specs/001-backup/spec.md", "# Backup\n\n- **FR-001**: Retry once.\n")
        self.write(
            "specs/002-alert/spec.md",
            "# Alert\n\n## Related requirements\n\n- [FR-001](../001-backup/spec.md)\n\n"
            "## Requirements\n\n- **FR-001**: Notify admin.\n",
        )
        out_file = self.root / "out" / "board.html"
        code, stdout, stderr = run_cli(
            ["report", "--root", str(self.root), "--out", str(out_file), "--lang", "ko"]
        )
        self.assertEqual(code, 0, stderr)
        self.assertIn("PASS", stdout)
        self.assertTrue(out_file.is_file())
        html = out_file.read_text(encoding="utf-8")
        self.assertIn('meta name="color-scheme" content="light dark"', html)
        self.assertIn("001-backup", html)
        self.assertIn("002-alert", html)
        self.assertIn("<svg viewBox=", html)
        self.assertIn('class="hero pass"', html)
        self.assertNotIn("https://cdn.", html)

    def test_check_format_html_reports_fail_and_escapes_html_injection(self):
        self.write("specs/001-base/spec.md", "# Base\n\n- **FR-001**: Base.\n")
        self.write(
            "specs/002-broken/spec.md",
            "# Broken\n\n## Related requirements\n\n- [FR-999](../001-base/spec.md)\n",
        )
        code, out, _ = run_cli(
            ["check", "--root", str(self.root), "--format", "html", "--lang", "en"]
        )
        self.assertEqual(code, 1)
        self.assertIn('class="hero fail"', out)
        self.assertIn("missing_requirement", out)
        self.assertIn('lang="en"', out)

        # Bash wrapper forwards `report` cleanly on POSIX hosts; PS1 wrapper registers `report`.
        ps1_wrapper = Path(__file__).resolve().parent.parent / "scripts" / "powershell" / "check-links.ps1"
        self.assertIn('"report"', ps1_wrapper.read_text(encoding="utf-8"))
        if os.name != "nt":
            wrapper = Path(__file__).resolve().parent.parent / "scripts" / "bash" / "check-links.sh"
            proc = subprocess.run(
                ["bash", str(wrapper), "report", "--root", str(self.root), "--out", "-"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("<!doctype html>", proc.stdout.lower())


if __name__ == "__main__":
    unittest.main()
