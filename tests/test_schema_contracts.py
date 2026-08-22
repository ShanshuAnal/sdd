from __future__ import annotations

from pathlib import Path
import tempfile
import tests as tests_package
import unittest

from sdd.runtime.changes import change_root, create_change
from sdd.runtime.hashing import sha256_file
from sdd.runtime.io import atomic_write_json, read_json
from sdd.runtime.project import init_project
from sdd.validators.schema import (
    DRAFT_2020_12,
    MiniDraft202012Validator,
    load_packaged_schema,
)
from tests.schema_fixture_support import initialize_canonical_project


class PackagedSchemaContractTests(unittest.TestCase):
    def assert_valid(self, instance: object, schema_name: str, label: str) -> None:
        schema = load_packaged_schema(schema_name)
        self.assertEqual(schema.get("$schema"), DRAFT_2020_12, schema_name)
        errors = MiniDraft202012Validator(schema).errors(instance)
        self.assertEqual(errors, [], f"{label} violates {schema_name}:\n" + "\n".join(errors))

    def test_canonical_artifacts_match_packaged_schemas(self) -> None:
        artifact_cases = {
            "business-model.schema.json": "business-model.json",
            "system-spec.schema.json": "system-spec.json",
            "technical-design.schema.json": "technical-design.json",
            "system-plan.schema.json": "system-plan.json",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = initialize_canonical_project(Path(temporary))
            for schema_name, artifact_name in artifact_cases.items():
                path = root / ".sdd" / "artifacts" / artifact_name
                with self.subTest(artifact=artifact_name):
                    self.assert_valid(read_json(path), schema_name, path.as_posix())

    def test_fixture_support_imports_from_repository_tests_package(self) -> None:
        package_file = getattr(tests_package, "__file__", None)
        self.assertIsNotNone(package_file)
        self.assertEqual(
            Path(str(package_file)).resolve(),
            Path(__file__).resolve().parent / "__init__.py",
        )

    def test_canonical_features_cover_valid_contract_and_task_variants(self) -> None:
        expected_variants = {
            "F001": ("API", "READY", {"required_kinds"}),
            "F002": ("EVENT", "READY", {"build_required", "test_required"}),
            "F003": ("DATA", "DONE", {"required_kinds"}),
            "F004": (
                "API",
                "DONE",
                {"build_required", "test_required", "required_kinds"},
            ),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = initialize_canonical_project(Path(temporary))
            for feature_id, (kind, status, verification_keys) in expected_variants.items():
                path = root / ".sdd" / "features" / f"{feature_id}.json"
                with self.subTest(feature=feature_id):
                    feature = read_json(path)
                    self.assertEqual(feature["contracts"][0]["kind"], kind)
                    self.assertEqual(feature["tasks"][0]["status"], status)
                    self.assertTrue(
                        verification_keys <= set(feature["tasks"][0]["verification"])
                    )
                    self.assert_valid(
                        feature,
                        "feature.schema.json",
                        path.as_posix(),
                    )

    def test_canonical_verifications_match_packaged_verification_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = initialize_canonical_project(Path(temporary))
            for feature_id in ("F001", "F002", "F003", "F004"):
                path = root / ".sdd" / "verification" / f"{feature_id}.json"
                with self.subTest(verification=feature_id):
                    self.assert_valid(
                        read_json(path),
                        "verification.schema.json",
                        path.as_posix(),
                    )

    def test_runtime_created_change_matches_packaged_change_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "change-project"
            init_project(root, project_name="change-project", project_id="change-project")
            approvals: dict[str, object] = {}
            for stage, filename in (
                ("model", "business-model.json"),
                ("spec", "system-spec.json"),
                ("design", "technical-design.json"),
            ):
                relative = f".sdd/artifacts/{filename}"
                artifact = root / relative
                atomic_write_json(
                    artifact,
                    {
                        "metadata": {
                            "artifact_id": stage.upper(),
                            "version": "1.0.0",
                        },
                        "unknowns": [],
                    },
                )
                approvals[stage] = {
                    "artifact": relative,
                    "version": "1.0.0",
                    "approved_at": "2026-01-01T00:00:00Z",
                    "sha256": sha256_file(artifact),
                }
            atomic_write_json(root / ".sdd" / "approvals.json", approvals)
            state_path = root / ".sdd" / "state.json"
            state = read_json(state_path)
            state["state"] = "CONVERGED"
            atomic_write_json(state_path, state)

            change = create_change(root, "Add a schema-contract regression test")
            change_id = str(change["change_id"])
            change_path = change_root(root, change_id) / "change.json"

            self.assert_valid(
                read_json(change_path),
                "change.schema.json",
                change_path.as_posix(),
            )

    def test_production_validator_rejects_each_supported_constraint_family(self) -> None:
        schema = {
            "$defs": {
                "token": {"type": "string", "minLength": 2, "pattern": "^[A-Z]+$"}
            },
            "type": "object",
            "required": ["tokens", "choice", "variant", "metadata"],
            "properties": {
                "tokens": {
                    "type": "array",
                    "minItems": 3,
                    "uniqueItems": True,
                    "items": {"$ref": "#/$defs/token"},
                },
                "choice": {"enum": ["A", "B"]},
                "variant": {
                    "oneOf": [
                        {"type": "integer"},
                        {"type": "string", "pattern": "^V"},
                    ]
                },
                "metadata": {
                    "type": "object",
                    "minProperties": 1,
                    "additionalProperties": {"type": ["string", "null"]},
                },
            },
            "anyOf": [{"required": ["fallback"]}, {"required": ["alternative"]}],
            "additionalProperties": False,
        }
        invalid = {
            "tokens": ["a", "a"],
            "choice": "C",
            "variant": True,
            "metadata": {},
            "extra": "not allowed",
        }

        errors = MiniDraft202012Validator(schema).errors(invalid)

        rendered = "\n".join(errors)
        for expected in (
            "minItems",
            "duplicate array item",
            "minLength",
            "does not match pattern",
            "is not in enum",
            "anyOf",
            "oneOf",
            "minProperties",
            "additional property is not allowed",
        ):
            self.assertIn(expected, rendered)


if __name__ == "__main__":
    unittest.main()
