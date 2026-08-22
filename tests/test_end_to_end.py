from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest

from sdd.cli import main
from sdd.runtime.io import atomic_write_json, read_json

from tests.test_validators import business_model, feature, system_spec, technical_design


class EndToEndWorkflowTests(unittest.TestCase):
    def call(self, root: Path | None, *arguments: str) -> tuple[int, str, str]:
        argv = (["--project", str(root)] if root is not None else []) + list(arguments)
        stdout = StringIO()
        stderr = StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def assert_command(self, root: Path | None, *arguments: str) -> str:
        code, stdout, stderr = self.call(root, *arguments)
        self.assertEqual(code, 0, f"{' '.join(arguments)} failed\nstdout={stdout}\nstderr={stderr}")
        return stdout

    def test_complete_baseline_then_create_isolated_change(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            self.assert_command(None, "init", str(root), "--name", "e2e-shop", "--id", "e2e-shop")
            self.assert_command(root, "doctor")

            self.assert_command(root, "gate", "model")
            atomic_write_json(root / ".sdd" / "artifacts" / "business-model.json", business_model())
            self.assert_command(root, "validate", "model")
            self.assert_command(root, "approve", "model", "--approved-by", "test-human")

            self.assert_command(root, "gate", "spec")
            atomic_write_json(root / ".sdd" / "artifacts" / "system-spec.json", system_spec())
            self.assert_command(root, "validate", "spec")
            self.assert_command(root, "approve", "spec", "--approved-by", "test-human")

            self.assert_command(root, "gate", "design")
            atomic_write_json(root / ".sdd" / "artifacts" / "technical-design.json", technical_design())
            self.assert_command(root, "validate", "design")
            self.assert_command(root, "approve", "design", "--approved-by", "test-human")

            feature_artifact = feature()
            feature_artifact["tasks"][0]["verification"] = {
                "required_kinds": ["build", "test"],
                "acceptance_criteria_ids": ["AC-ORDER-001"],
            }
            plan_feature = {key: deepcopy(value) for key, value in feature_artifact.items() if key != "tasks"}
            plan_feature["status"] = "PLANNED"
            atomic_write_json(
                root / ".sdd" / "artifacts" / "system-plan.json",
                {"metadata": {"artifact_id": "SYSTEM-PLAN", "version": "1.0.0"}, "features": [plan_feature]},
            )
            atomic_write_json(root / ".sdd" / "features" / "F001.json", feature_artifact)
            self.assert_command(root, "validate", "plan")
            self.assertEqual(read_json(root / ".sdd" / "state.json")["state"], "PLANNED")
            self.assert_command(root, "validate", "feature", "F001")
            self.assert_command(root, "render")

            self.assert_command(root, "task", "start", "F001")
            source = root / "src" / "order" / "service.py"
            source.parent.mkdir(parents=True)
            source.write_text("def create_order():\n    return 'created'\n", encoding="utf-8")
            for kind in ("build", "test"):
                self.assert_command(
                    root,
                    "evidence",
                    "run",
                    "--feature",
                    "F001",
                    "--task",
                    "T001",
                    "--kind",
                    kind,
                    "--",
                    sys.executable,
                    "-c",
                    f"print('{kind} passed')",
                )
            self.assert_command(
                root,
                "evidence",
                "run",
                "--feature",
                "F001",
                "--task",
                "T001",
                "--kind",
                "acceptance",
                "--acceptance-criteria",
                "AC-ORDER-001",
                "--",
                sys.executable,
                "-c",
                "print('acceptance passed')",
            )
            self.assert_command(root, "task", "complete", "F001", "T001")
            self.assert_command(root, "trace", "build")
            trace_output = self.assert_command(root, "trace", "REQ-ORDER-001")
            self.assertIn("AC-ORDER-001", trace_output)

            self.assert_command(root, "verify", "F001")
            self.assert_command(root, "validate", "verification", "F001")
            self.assert_command(root, "converge")
            self.assert_command(root, "validate", "convergence")
            self.assertEqual(read_json(root / ".sdd" / "state.json")["state"], "CONVERGED")

            model_hash = read_json(root / ".sdd" / "approvals.json")["model"]["sha256"]
            output = self.assert_command(root, "change", "create", "支持部分退款")
            self.assertIn("CHG-", output)
            self.assertEqual(read_json(root / ".sdd" / "approvals.json")["model"]["sha256"], model_hash)
            change_dirs = list((root / ".sdd" / "changes").glob("CHG-*"))
            self.assertEqual(len(change_dirs), 1)
            self.assertTrue((change_dirs[0] / "impact.json").is_file())
            self.assertTrue((change_dirs[0] / "artifacts").is_dir())


if __name__ == "__main__":
    unittest.main()
