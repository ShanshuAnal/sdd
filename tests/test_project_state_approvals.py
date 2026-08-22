from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from sdd.constants import HARNESS_VERSION
from sdd.errors import (
    ApprovedArtifactDriftError,
    BlockedError,
    InvalidStateError,
    ProjectAlreadyInitializedError,
    UnsafePathError,
    ValidationError,
)
from sdd.runtime.approvals import (
    approval_status,
    approve_artifact,
    assert_approval_valid,
    check_approved_drift,
)
from sdd.runtime.io import atomic_write_json, read_json, resolve_within
from sdd.runtime.project import (
    detect_build_commands,
    doctor_project,
    find_project_root,
    init_project,
)
from sdd.runtime.resources import list_resources, read_resource
from sdd.runtime.state import (
    WorkflowState,
    current_state,
    load_state,
    save_state,
    transition_state,
)


class ProjectInitializationTests(unittest.TestCase):
    def test_init_creates_metadata_but_no_empty_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "示例 Project"
            paths = init_project(root)

            project = read_json(paths.project_file)
            self.assertEqual(project["project_name"], "示例 Project")
            self.assertEqual(project["harness_version"], HARNESS_VERSION)
            self.assertEqual(project["build"], {"commands": [], "test_commands": []})
            self.assertEqual(current_state(root), WorkflowState.INITIALIZED)
            self.assertTrue(paths.lock_file.is_file())
            self.assertTrue(paths.approvals_file.is_file())
            self.assertEqual(list(paths.artifacts.iterdir()), [])
            self.assertEqual(find_project_root(paths.artifacts), root.resolve())
            self.assertEqual(doctor_project(root)["status"], "PASS")

    def test_duplicate_init_never_overwrites_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            init_project(root)
            marker = root / ".sdd" / "runtime" / "marker"
            marker.write_text("keep", encoding="utf-8")
            with self.assertRaises(ProjectAlreadyInitializedError):
                init_project(root)
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_failed_init_rolls_back_partial_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "existing-project"
            conflict = root / "docs" / "sdd" / "spec"
            conflict.parent.mkdir(parents=True)
            conflict.write_text("pre-existing project file", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                init_project(root, project_name="should-rollback")

            self.assertFalse((root / ".sdd").exists())
            self.assertEqual(
                conflict.read_text(encoding="utf-8"),
                "pre-existing project file",
            )

    def test_detects_wrapped_maven_and_python(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "pom.xml").write_text("<project/>", encoding="utf-8")
            (root / "mvnw.cmd").write_text("", encoding="utf-8")
            (root / "pyproject.toml").write_text("", encoding="utf-8")
            detected = detect_build_commands(root)
            self.assertIn("python -m compileall -q .", detected["commands"])
            self.assertIn("python -m unittest discover -s tests", detected["test_commands"])
            self.assertTrue(any("mvnw" in item for item in detected["commands"]))

    def test_doctor_reports_lock_version_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = init_project(temporary)
            lock = read_json(paths.lock_file)
            lock["schemas"]["feature"] = "0.0.0"
            atomic_write_json(paths.lock_file, lock)
            result = doctor_project(temporary)
            self.assertEqual(result["status"], "FAIL")
            self.assertTrue(
                any(issue["code"] == "SDD-LOCK-VERSION-MISMATCH" for issue in result["issues"])
            )

    def test_doctor_reports_corrupt_execution_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = init_project(temporary)
            execution_lock = paths.runtime / "execution-lock.json"
            execution_lock.write_text("{", encoding="utf-8")

            result = doctor_project(temporary)

            self.assertEqual(result["status"], "FAIL")
            self.assertTrue(
                any(
                    issue["code"] == "SDD-EXECUTION-LOCK-UNREADABLE"
                    for issue in result["issues"]
                )
            )

    def test_utf8_json_and_safe_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "data.json"
            atomic_write_json(target, {"text": "中文"})
            self.assertIn("中文", target.read_text(encoding="utf-8"))
            self.assertNotIn("\\u4e2d", target.read_text(encoding="utf-8"))
            with self.assertRaises(UnsafePathError):
                resolve_within(root, "../escape.json")

    def test_packaged_resource_discovery(self) -> None:
        self.assertIn("model", list_resources("command"))
        self.assertIn("Command Contract", read_resource("command", "model"))


class StateMachineTests(unittest.TestCase):
    def test_valid_transition_and_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = init_project(temporary)
            document = transition_state(paths, WorkflowState.MODEL_DRAFT)
            self.assertEqual(document["state"], "MODEL_DRAFT")
            self.assertEqual(document["history"][-1]["from"], "INITIALIZED")
            document["active_feature"] = "F001"
            saved = save_state(paths, document)
            self.assertEqual(load_state(paths)["active_feature"], "F001")
            self.assertEqual(saved["state"], "MODEL_DRAFT")

    def test_invalid_and_implicit_approval_transitions_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = init_project(temporary)
            with self.assertRaises(InvalidStateError):
                transition_state(paths, WorkflowState.SPEC_DRAFT)
            transition_state(paths, WorkflowState.MODEL_DRAFT)
            with self.assertRaises(InvalidStateError):
                transition_state(paths, WorkflowState.MODEL_APPROVED)


class ApprovalTests(unittest.TestCase):
    def _model_artifact(self, paths, unknowns=None) -> Path:
        path = paths.artifacts / "business-model.json"
        atomic_write_json(
            path,
            {
                "metadata": {
                    "artifact_id": "BUSINESS-MODEL",
                    "version": "1.0.0",
                },
                "roles": [],
                "activities": [],
                "tasks": [],
                "commands": [],
                "rules": [],
                "domain_objects": [],
                "business_modules": [],
                "unknowns": unknowns or [],
            },
        )
        return path

    def test_explicit_approval_records_hash_and_detects_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = init_project(temporary)
            artifact = self._model_artifact(paths)
            transition_state(paths, WorkflowState.MODEL_DRAFT)

            record = approve_artifact(paths, "model", validation={"status": "PASS"})
            self.assertEqual(len(record["sha256"]), 64)
            self.assertEqual(current_state(paths), WorkflowState.MODEL_APPROVED)
            self.assertEqual(approval_status(paths, "model")["status"], "PASS")
            self.assertEqual(assert_approval_valid(paths, "model"), record)
            self.assertEqual(check_approved_drift(paths), {})
            self.assertFalse(check_approved_drift(paths, "model"))

            model = read_json(artifact)
            model["roles"].append({"id": "ROLE-001", "name": "buyer"})
            atomic_write_json(artifact, model)
            self.assertEqual(approval_status(paths, "model")["status"], "DRIFT")
            self.assertIn("model", check_approved_drift(paths))
            self.assertTrue(check_approved_drift(paths, "model"))
            with self.assertRaises(ApprovedArtifactDriftError):
                assert_approval_valid(paths, "model")

    def test_blocking_unknown_prevents_approval(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = init_project(temporary)
            self._model_artifact(
                paths,
                [{"id": "UNK-001", "blocking": True, "status": "OPEN"}],
            )
            transition_state(paths, WorkflowState.MODEL_DRAFT)
            with self.assertRaises(BlockedError):
                approve_artifact(paths, "model", validation={"status": "PASS"})
            self.assertEqual(current_state(paths), WorkflowState.MODEL_DRAFT)

    def test_malformed_approval_record_is_treated_as_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = init_project(temporary)
            self._model_artifact(paths)
            transition_state(paths, WorkflowState.MODEL_DRAFT)
            approve_artifact(paths, "model", validation={"status": "PASS"})

            approvals = read_json(paths.approvals_file)
            approvals["model"]["artifact"] = "../outside.json"
            atomic_write_json(paths.approvals_file, approvals)

            status = approval_status(paths, "model")
            self.assertEqual(status["status"], "DRIFT")
            self.assertIn("approval artifact", status["reason"])
            with self.assertRaises(ApprovedArtifactDriftError):
                assert_approval_valid(paths, "model")

    def test_caller_cannot_forge_validation_pass_for_invalid_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = init_project(temporary)
            artifact_path = self._model_artifact(paths)
            artifact = read_json(artifact_path)
            artifact["activities"] = [
                {"id": "ACT-INVALID", "name": "invalid", "task_ids": ["TASK-MISSING"]}
            ]
            atomic_write_json(artifact_path, artifact)
            transition_state(paths, WorkflowState.MODEL_DRAFT)

            with self.assertRaises(ValidationError):
                approve_artifact(paths, "model", validation={"status": "PASS"})
            self.assertEqual(current_state(paths), WorkflowState.MODEL_DRAFT)


if __name__ == "__main__":
    unittest.main()
