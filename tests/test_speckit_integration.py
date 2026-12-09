"""Spec Kit ExtensionManifest validation and `specify extension add --dev` integration tests.

Runs automatically whenever `specify-cli` is installed in the active Python environment.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

try:
    from specify_cli.extensions import ExtensionManifest
except ImportError:  # pragma: no cover - stdlib-only environment without specify-cli
    ExtensionManifest = None


@unittest.skipIf(ExtensionManifest is None, "specify-cli is not installed in this Python environment")
class SpecKitIntegrationTests(unittest.TestCase):
    def test_extension_manifest_validates_with_zero_warnings(self):
        manifest_path = REPO_ROOT / "extension.yml"
        manifest = ExtensionManifest(manifest_path)

        self.assertEqual(manifest.id, "flow-forward")
        self.assertEqual(manifest.name, "Spec Flow-Forward")
        self.assertEqual(manifest.version, "0.2.0")
        self.assertEqual(manifest.warnings, [])
        self.assertRegex(manifest.id, r"^[a-z][a-z0-9-]*$")
        self.assertRegex(manifest.version, r"^\d+\.\d+\.\d+$")
        self.assertLess(len(manifest.description), 200)

        cmd_names = [c["name"] for c in manifest.commands]
        self.assertEqual(
            cmd_names,
            [
                "speckit.flow-forward.check",
                "speckit.flow-forward.lock",
                "speckit.flow-forward.report",
            ],
        )
        for cmd in manifest.commands:
            self.assertTrue((REPO_ROOT / cmd["file"]).is_file(), f"Missing {cmd['file']}")

        self.assertEqual(len(manifest.config), 1)
        cfg_entry = manifest.config[0]
        self.assertEqual(cfg_entry["name"], "flow-forward-config.yml")
        self.assertTrue((REPO_ROOT / cfg_entry["template"]).is_file())

        self.assertIn("after_specify", manifest.hooks)
        self.assertIn("after_tasks", manifest.hooks)

    def test_specify_extension_add_dev_installs_and_runs(self):
        specify_bin = Path(sys.executable).parent / "specify"
        if not specify_bin.is_file():
            found = shutil.which("specify")
            if not found:
                self.skipTest("specify CLI executable not found")
            specify_bin = Path(found)

        with tempfile.TemporaryDirectory() as tmp_dir:
            project = Path(tmp_dir) / "sample-project"
            (project / ".specify").mkdir(parents=True)
            (project / "specs" / "001-backup-retry").mkdir(parents=True)
            (project / "specs" / "003-backup-failure-alert").mkdir(parents=True)
            (project / "specs" / "001-backup-retry" / "spec.md").write_text(
                "# Backup Retry\n\n- **FR-001**: Retry once after transient error.\n",
                encoding="utf-8",
            )
            (project / "specs" / "003-backup-failure-alert" / "spec.md").write_text(
                "# Backup Alert\n\n## Related requirements\n\n- [FR-001](../001-backup-retry/spec.md)\n\n"
                "## Requirements\n\n- **FR-001**: Alert operator.\n",
                encoding="utf-8",
            )

            # Install extension via `specify extension add --dev`
            add_proc = subprocess.run(
                [str(specify_bin), "extension", "add", "--dev", str(REPO_ROOT)],
                cwd=project,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                add_proc.returncode,
                0,
                f"specify extension add --dev failed:\nSTDOUT:\n{add_proc.stdout}\nSTDERR:\n{add_proc.stderr}",
            )

            installed_dir = project / ".specify" / "extensions" / "flow-forward"
            self.assertTrue(installed_dir.is_dir())
            self.assertTrue((installed_dir / "flow-forward-config.yml").is_file())
            self.assertTrue((installed_dir / "scripts" / "python" / "flow_forward.py").is_file())
            # Verify .extensionignore kept dev-only files out of installed directory.
            self.assertFalse((installed_dir / "tests").exists())
            self.assertFalse((installed_dir / "pyproject.toml").exists())

            # Verify `specify extension list` shows the installed extension.
            list_proc = subprocess.run(
                [str(specify_bin), "extension", "list"],
                cwd=project,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(list_proc.returncode, 0, list_proc.stderr)
            self.assertIn("Spec Flow-Forward", list_proc.stdout)

            # Run the installed script directly inside the project.
            run_proc = subprocess.run(
                [
                    sys.executable,
                    str(installed_dir / "scripts" / "python" / "flow_forward.py"),
                    "check",
                    "--format",
                    "json",
                ],
                cwd=project,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run_proc.returncode, 0, run_proc.stderr)
            report = json.loads(run_proc.stdout)
            self.assertTrue(report["ok"])
            self.assertEqual(report["summary"]["status_counts"]["linked"], 1)

            # Remove cleanly.
            rm_proc = subprocess.run(
                [str(specify_bin), "extension", "remove", "flow-forward", "--force"],
                cwd=project,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(rm_proc.returncode, 0, rm_proc.stderr)
            self.assertFalse(installed_dir.exists())

    def test_specify_init_copilot_skills_registers_rendered_commands(self):
        specify_bin = Path(sys.executable).parent / "specify"
        if not specify_bin.is_file():
            found = shutil.which("specify")
            if not found:
                self.skipTest("specify CLI executable not found")
            specify_bin = Path(found)

        with tempfile.TemporaryDirectory() as tmp_dir:
            init_proc = subprocess.run(
                [
                    str(specify_bin),
                    "init",
                    "demo",
                    "--integration",
                    "copilot",
                    "--integration-options=--skills",
                    "--script",
                    "sh",
                ],
                cwd=tmp_dir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                init_proc.returncode,
                0,
                f"specify init failed:\n{init_proc.stdout}\n{init_proc.stderr}",
            )
            project = Path(tmp_dir) / "demo"

            add_proc = subprocess.run(
                [str(specify_bin), "extension", "add", "--dev", str(REPO_ROOT)],
                cwd=project,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                add_proc.returncode,
                0,
                f"specify extension add --dev failed:\n{add_proc.stdout}\n{add_proc.stderr}",
            )

            check_skill = (
                project / ".github" / "skills" / "speckit-flow-forward-check" / "SKILL.md"
            )
            lock_skill = (
                project / ".github" / "skills" / "speckit-flow-forward-lock" / "SKILL.md"
            )
            report_skill = (
                project / ".github" / "skills" / "speckit-flow-forward-report" / "SKILL.md"
            )
            self.assertTrue(check_skill.is_file())
            self.assertTrue(lock_skill.is_file())
            self.assertTrue(report_skill.is_file())

            check_text = check_skill.read_text(encoding="utf-8")
            lock_text = lock_skill.read_text(encoding="utf-8")
            report_text = report_skill.read_text(encoding="utf-8")
            self.assertIn(
                ".specify/extensions/flow-forward/scripts/bash/check-links.sh check --format json",
                check_text,
            )
            self.assertIn(
                ".specify/extensions/flow-forward/scripts/bash/check-links.sh lock --format json",
                lock_text,
            )
            self.assertIn(
                ".specify/extensions/flow-forward/scripts/bash/check-links.sh report --out flow-forward-report.html",
                report_text,
            )
            self.assertNotIn("__SPECKIT_COMMAND_", check_text)
            self.assertNotIn("__SPECKIT_COMMAND_", lock_text)
            self.assertNotIn("__SPECKIT_COMMAND_", report_text)
            self.assertNotIn("{SCRIPT}", check_text)
            self.assertNotIn("{SCRIPT}", lock_text)
            self.assertNotIn("{SCRIPT}", report_text)


if __name__ == "__main__":
    unittest.main()
