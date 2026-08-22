from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from sdd.cli import main
from sdd.errors import BlockedError
from sdd.runtime.changes import approve_change_stage, create_change
from sdd.runtime.gate import gate_command
from sdd.runtime.hashing import sha256_file
from sdd.runtime.io import atomic_write_json, read_json

from tests.test_change_and_cli import (
    ARTIFACT_DOCUMENTS,
    business_model,
    seed_converged_baseline,
    system_plan,
    system_spec,
    technical_design,
)
from tests.test_validators import feature


class ActiveChangeScopeTests(unittest.TestCase):
    def call(self, root: Path, *arguments: str) -> tuple[int, object]:
        with patch("sdd.cli._emit") as emit:
            code = main(["--project", str(root), *arguments])
        self.assertTrue(emit.called, arguments)
        return code, emit.call_args.args[0]

    def assert_pass(self, root: Path, *arguments: str) -> object:
        code, payload = self.call(root, *arguments)
        self.assertEqual(code, 0, payload)
        return payload

    def test_full_change_pipeline_is_isolated_until_approved_merge(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            baseline_hashes = seed_converged_baseline(root)
            approvals_before = sha256_file(root / ".sdd" / "approvals.json")
            baseline_trace = (root / ".sdd" / "traceability.json").read_bytes()

            created = self.assert_pass(root, "change", "create", "Add isolated order implementation")
            change_id = str(created["change_id"])
            scope = root / ".sdd" / "changes" / change_id

            initial_status = self.assert_pass(root, "status")
            self.assertNotIn("model", initial_status["allowed_commands"])
            self.assertEqual(initial_status["active_change_status"]["state"], "IMPACT_ANALYSIS")

            blocked_code, blocked = self.call(root, "gate", "model")
            self.assertEqual(blocked_code, 2, blocked)
            self.assertIn("impact", str(blocked).lower())

            impact = read_json(scope / "impact.json")
            impact["status"] = "PASS"
            impact["summary"] = "Order implementation changes only inside the active scope."
            atomic_write_json(scope / "impact.json", impact)
            ready_status = self.assert_pass(root, "status")
            self.assertIn("model", ready_status["allowed_commands"])

            stages = (
                ("model", "business-model.json", business_model),
                ("spec", "system-spec.json", system_spec),
                ("design", "technical-design.json", technical_design),
            )
            for stage, filename, factory in stages:
                self.assert_pass(root, "gate", stage)
                document = factory()
                document.setdefault("metadata", {})["change_id"] = change_id
                atomic_write_json(scope / "artifacts" / filename, document)
                validation = self.assert_pass(root, "validate", stage)
                self.assertEqual(validation["status"], "PASS")
                self.assert_pass(root, "approve", stage, "--approved-by", "change-reviewer")

            self.assert_pass(root, "gate", "plan")
            plan = system_plan()
            plan.setdefault("metadata", {})["change_id"] = change_id
            atomic_write_json(scope / "artifacts" / "system-plan.json", plan)
            local_feature = feature()
            local_feature["business_rule_ids"] = []
            local_feature["tasks"][0]["allowed_paths"] = ["src/order/**"]
            local_feature["tasks"][0]["verification"] = {
                "required_kinds": ["build", "test"],
                "acceptance_criteria_ids": ["AC-ORDER-001"],
            }
            atomic_write_json(scope / "features" / "F001.json", local_feature)
            self.assertEqual(self.assert_pass(root, "validate", "plan")["status"], "PASS")
            self.assertEqual(read_json(scope / "state.json")["state"], "PLANNED")
            self.assertEqual(read_json(root / ".sdd" / "state.json")["state"], "CONVERGED")
            self.assertEqual(self.assert_pass(root, "validate", "feature", "F001")["status"], "PASS")

            self.assert_pass(root, "gate", "implement")
            self.assert_pass(root, "task", "start", "F001", "T001")
            doctor = self.assert_pass(root, "doctor")
            self.assertEqual(doctor["execution_context"], scope.relative_to(root).as_posix())
            self.assertTrue(str(doctor["execution_lock"]).endswith(".sdd/runtime/execution-lock.json"))
            source = scope / "src" / "order" / "service.py"
            source.parent.mkdir(parents=True)
            source.write_text("def create_order():\n    return 'created'\n", encoding="utf-8")
            self.assertFalse((root / "src" / "order" / "service.py").exists())

            for kind in ("build", "test"):
                self.assert_pass(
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
                    f"print('change {kind} passed')",
                )
            self.assert_pass(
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
                "print('change acceptance passed')",
            )
            self.assert_pass(root, "task", "complete", "F001", "T001")
            self.assertFalse((scope / ".sdd" / "runtime" / "execution-lock.json").exists())
            self.assertTrue(any((scope / ".sdd" / "evidence").glob("EVID-*.json")))
            self.assertFalse(any((root / ".sdd" / "evidence").glob("EVID-*.json")))

            trace = self.assert_pass(root, "trace", "build")
            self.assertEqual(trace["status"], "PASS")
            self.assertIn("PATH:src/order/service.py", {node["id"] for node in trace["nodes"]})
            self.assertIn(
                ("T001", "PATH:src/order/service.py"),
                {(edge["from"], edge["to"]) for edge in trace["edges"]},
            )
            self.assertTrue((scope / "traceability.json").is_file())
            self.assertEqual((root / ".sdd" / "traceability.json").read_bytes(), baseline_trace)

            self.assert_pass(root, "gate", "verify")
            verification = self.assert_pass(root, "verify", "F001")
            self.assertEqual(verification["status"], "PASS")
            self.assertEqual(self.assert_pass(root, "validate", "verification", "F001")["status"], "PASS")
            self.assertEqual(read_json(scope / "state.json")["state"], "VERIFIED")

            self.assert_pass(root, "gate", "converge")
            convergence = self.assert_pass(root, "converge")
            self.assertEqual(convergence["status"], "PASS")
            self.assertEqual(self.assert_pass(root, "validate", "convergence")["status"], "PASS")
            self.assertEqual(read_json(scope / "state.json")["state"], "CONVERGED")
            self.assert_pass(root, "render")
            self.assertTrue((scope / "docs" / "features" / "F001.md").is_file())
            self.assertTrue((scope / "docs" / "verification" / "F001.md").is_file())
            self.assertTrue((scope / "docs" / "convergence" / "report.md").is_file())

            # Every canonical baseline artifact, its approvals, and business
            # source remain untouched through convergence.
            self.assertEqual(
                {
                    filename: sha256_file(root / ".sdd" / "artifacts" / filename)
                    for filename in ARTIFACT_DOCUMENTS
                },
                baseline_hashes,
            )
            self.assertEqual(sha256_file(root / ".sdd" / "approvals.json"), approvals_before)
            self.assertFalse((root / "src" / "order" / "service.py").exists())

            verification_path = scope / "verification" / "F001.json"
            canonical_verification = read_json(verification_path)
            forged_verification = dict(canonical_verification)
            forged_verification["evidence_ids"] = []
            atomic_write_json(verification_path, forged_verification)
            forged_code, forged_result = self.call(
                root,
                "approve",
                "change",
                change_id,
                "--approved-by",
                "merge-reviewer",
            )
            self.assertNotEqual(forged_code, 0, forged_result)
            self.assertIn("verification report drifted", str(forged_result))
            atomic_write_json(verification_path, canonical_verification)

            feature_path = scope / "features" / "F001.json"
            canonical_feature = read_json(feature_path)
            schema_invalid_feature = deepcopy(canonical_feature)
            schema_invalid_feature.pop("name")
            atomic_write_json(feature_path, schema_invalid_feature)
            schema_code, schema_result = self.call(
                root,
                "approve",
                "change",
                change_id,
                "--approved-by",
                "merge-reviewer",
            )
            self.assertNotEqual(schema_code, 0, schema_result)
            self.assertIn("schema", str(schema_result).lower())
            atomic_write_json(feature_path, canonical_feature)

            approval = self.assert_pass(
                root,
                "approve",
                "change",
                change_id,
                "--approved-by",
                "merge-reviewer",
            )
            self.assertEqual(approval["approval"]["change_id"], change_id)

            # A late merge failure restores canonical JSON, candidate source,
            # approvals, trace, histories, and both workflow anchors.
            with patch(
                "sdd.runtime.changes.build_trace",
                side_effect=RuntimeError("synthetic post-apply trace failure"),
            ):
                failed_code, failed = self.call(root, "change", "merge", change_id)
            self.assertNotEqual(failed_code, 0, failed)
            self.assertFalse((root / "src" / "order" / "service.py").exists())
            self.assertEqual(
                {
                    filename: sha256_file(root / ".sdd" / "artifacts" / filename)
                    for filename in ARTIFACT_DOCUMENTS
                },
                baseline_hashes,
            )
            self.assertEqual(read_json(scope / "state.json")["state"], "APPROVED")
            self.assertEqual(read_json(root / ".sdd" / "state.json")["active_change"], change_id)

            merged = self.assert_pass(root, "change", "merge", change_id)
            self.assertEqual(merged["status"], "MERGED")
            self.assertEqual(read_json(scope / "state.json")["state"], "MERGED")
            self.assertEqual(
                (root / "src" / "order" / "service.py").read_text(encoding="utf-8"),
                source.read_text(encoding="utf-8"),
            )
            self.assertIsNone(read_json(root / ".sdd" / "state.json")["active_change"])

    def test_change_stage_approval_revalidates_instead_of_trusting_caller(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            seed_converged_baseline(root)
            change = create_change(root, "Reject forged stage validation")
            scope = root / ".sdd" / "changes" / str(change["change_id"])
            impact = read_json(scope / "impact.json")
            impact["status"] = "PASS"
            impact["summary"] = "Validation-boundary regression."
            atomic_write_json(scope / "impact.json", impact)
            gate_command(root, "model")

            invalid = business_model()
            invalid["activities"][0]["task_ids"] = ["TASK-MISSING"]
            atomic_write_json(scope / "artifacts" / "business-model.json", invalid)

            with self.assertRaises(BlockedError):
                approve_change_stage(root, "model", validation={"status": "PASS"})
            self.assertEqual(read_json(scope / "state.json")["state"], "MODEL_DRAFT")


if __name__ == "__main__":
    unittest.main()
