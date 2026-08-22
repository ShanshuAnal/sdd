from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from sdd.errors import ValidationError
from sdd.runtime.approvals import approve_artifact
from sdd.runtime.changes import approve_change, change_root, create_change
from sdd.runtime.io import atomic_write_json, read_json
from sdd.runtime.planning import next_feature
from sdd.runtime.project import init_project
from sdd.runtime.state import WorkflowState, current_state, transition_state
from sdd.runtime.validation import validate_artifact
from sdd.validators.schema import validate_packaged_schema

from tests.schema_fixture_support import (
    canonical_business_model,
    canonical_system_plan,
    initialize_canonical_project,
)


class RuntimeSchemaGateTests(unittest.TestCase):
    def test_validate_artifact_rejects_missing_schema_required_fields(self) -> None:
        cases = (
            ("model", None, ".sdd/artifacts/business-model.json", "metadata"),
            ("spec", None, ".sdd/artifacts/system-spec.json", "metadata"),
            ("design", None, ".sdd/artifacts/technical-design.json", "metadata"),
            ("plan", None, ".sdd/artifacts/system-plan.json", "metadata"),
            ("feature", "F001", ".sdd/features/F001.json", "name"),
            (
                "verification",
                "F004",
                ".sdd/verification/F004.json",
                "metadata",
            ),
        )
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            for offset, (kind, identifier, relative, required_field) in enumerate(cases):
                with self.subTest(kind=kind):
                    root = initialize_canonical_project(base / f"case-{offset}")
                    baseline = validate_artifact(root, kind, identifier)
                    self.assertEqual(
                        baseline.status.value,
                        "PASS",
                        baseline.to_dict(),
                    )
                    path = root / relative
                    document = read_json(path)
                    document.pop(required_field)
                    atomic_write_json(path, document)

                    result = validate_artifact(root, kind, identifier)

                    self.assertNotEqual(result.status.value, "PASS")
                    required = [
                        issue for issue in result.issues if issue.code == "SDD-SCHEMA-REQUIRED"
                    ]
                    self.assertTrue(required, result.to_dict())
                    self.assertTrue(
                        any(issue.path.endswith(f"/{required_field}") for issue in required),
                        result.to_dict(),
                    )

    def test_schema_violations_merge_with_semantic_issues(self) -> None:
        document = {"feature_id": "bad"}

        schema = validate_packaged_schema(document, "feature", artifact_id="bad")

        self.assertEqual(schema.status.value, "FAIL")
        self.assertIn("SDD-SCHEMA-PATTERN", {issue.code for issue in schema.issues})
        self.assertIn("SDD-SCHEMA-REQUIRED", {issue.code for issue in schema.issues})

    def test_non_object_artifact_is_a_schema_type_error_not_a_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = initialize_canonical_project(
                Path(temporary).resolve() / "wrong-root-type"
            )
            model_path = root / ".sdd" / "artifacts" / "business-model.json"
            atomic_write_json(model_path, [])

            result = validate_artifact(root, "model")

            codes = {issue.code for issue in result.issues}
            self.assertIn("SDD-SCHEMA-TYPE", codes)
            self.assertIn("SDD-MODEL-TYPE", codes)
            self.assertNotIn("SDD-ARTIFACT-MISSING", codes)

    def test_approve_artifact_revalidates_packaged_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            paths = init_project(root, project_name="schema-approval", project_id="schema-approval")
            model = canonical_business_model()
            model.pop("metadata")
            atomic_write_json(paths.artifacts / "business-model.json", model)
            transition_state(paths, WorkflowState.MODEL_DRAFT)

            with self.assertRaises(ValidationError):
                approve_artifact(paths, "model", validation={"status": "PASS"})

            self.assertEqual(current_state(paths), WorkflowState.MODEL_DRAFT)

    def test_approve_change_reports_manifest_schema_violation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = initialize_canonical_project(
                Path(temporary).resolve() / "change-project",
                converged=True,
            )
            change = create_change(root, "Exercise change schema approval boundary")
            change_id = str(change["change_id"])
            manifest_path = change_root(root, change_id) / "change.json"
            manifest = read_json(manifest_path)
            manifest.pop("requirement")
            atomic_write_json(manifest_path, manifest)

            result = validate_artifact(root, "change", change_id)
            self.assertIn("SDD-SCHEMA-REQUIRED", {issue.code for issue in result.issues})
            with self.assertRaisesRegex(RuntimeError, "SDD-SCHEMA-REQUIRED"):
                approve_change(root, change_id, approved_by="reviewer")

    def test_next_feature_accepts_canonical_planned_status(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="planned-feature", project_id="planned-feature")
            plan = deepcopy(canonical_system_plan())
            self.assertEqual(plan["features"][0]["status"], "PLANNED")
            atomic_write_json(root / ".sdd" / "artifacts" / "system-plan.json", plan)

            selected = next_feature(root)

            self.assertIsNotNone(selected)
            self.assertEqual(selected["feature_id"], "F001")
            self.assertEqual(selected["effective_status"], "READY")


if __name__ == "__main__":
    unittest.main()
