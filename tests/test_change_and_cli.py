from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sdd import __version__
from sdd.cli import main
from sdd.runtime.changes import (
    approve_change,
    change_root,
    change_status,
    create_change,
    merge_change,
)
from sdd.runtime.hashing import sha256_file
from sdd.runtime.io import atomic_write_json, read_json
from sdd.runtime.project import init_project
from sdd.runtime.state import current_state


def business_model() -> dict[str, object]:
    return {
        "metadata": {"artifact_id": "BUSINESS-MODEL", "version": "1.0.0"},
        "roles": [{"id": "ROLE-CUSTOMER", "name": "Customer"}],
        "activities": [
            {
                "id": "ACT-ORDER",
                "name": "Place order",
                "role_ids": ["ROLE-CUSTOMER"],
                "task_ids": ["TASK-CREATE-ORDER"],
            }
        ],
        "tasks": [
            {
                "id": "TASK-CREATE-ORDER",
                "name": "Create order",
                "activity_id": "ACT-ORDER",
                "activity_ids": ["ACT-ORDER"],
                "role_ids": ["ROLE-CUSTOMER"],
            }
        ],
        "commands": [
            {
                "id": "CMD-CREATE-ORDER",
                "name": "Create order",
                "task_id": "TASK-CREATE-ORDER",
            }
        ],
        "rules": [
            {
                "id": "RULE-STOCK",
                "name": "Stock must be available",
                "description": "Stock must be available",
                "source_ids": ["CMD-CREATE-ORDER"],
                "command_id": "CMD-CREATE-ORDER",
            }
        ],
        "domain_objects": [
            {
                "id": "DOM-ORDER",
                "name": "Order",
                "source_ids": ["CMD-CREATE-ORDER", "RULE-STOCK"],
            }
        ],
        "business_modules": [
            {
                "id": "MOD-ORDER",
                "name": "Order",
                "domain_object_ids": ["DOM-ORDER"],
            }
        ],
        "unknowns": [],
    }


def system_spec() -> dict[str, object]:
    return {
        "metadata": {"artifact_id": "SYSTEM-SPEC", "version": "1.0.0"},
        "scope": {"in": ["Create order"], "out": []},
        # Actors and business rules are references to model facts rather than
        # duplicate definitions, which also keeps the generated trace unique.
        "actors": [],
        "requirements": [
            {
                "id": "REQ-ORDER-001",
                "statement": "The system shall create an order when stock is available.",
                "source_ids": [
                    "TASK-CREATE-ORDER",
                    "CMD-CREATE-ORDER",
                    "RULE-STOCK",
                ],
            }
        ],
        "business_rules": [],
        "state_machines": [
            {
                "id": "STATE-ORDER",
                "name": "Order lifecycle",
                "states": [
                    {"id": "STATE-DRAFT", "name": "Draft"},
                    {"id": "STATE-CREATED", "name": "Created"},
                ],
                "transitions": [
                    {
                        "id": "TRANS-CREATE",
                        "from": "STATE-DRAFT",
                        "to": "STATE-CREATED",
                        "trigger": "CMD-CREATE-ORDER",
                        "from_state_id": "STATE-DRAFT",
                        "to_state_id": "STATE-CREATED",
                    }
                ],
            }
        ],
        "nfrs": [{"id": "NFR-AVAILABILITY", "statement": "Remain available."}],
        "acceptance_criteria": [
            {
                "id": "AC-ORDER-001",
                "requirement_id": "REQ-ORDER-001",
                "requirement_ids": ["REQ-ORDER-001"],
                "rule_ids": ["RULE-STOCK"],
                "given": "Stock is available",
                "when": "Customer creates an order",
                "then": "The order is created",
            }
        ],
        "unknowns": [],
    }


def technical_design() -> dict[str, object]:
    return {
        "metadata": {"artifact_id": "TECHNICAL-DESIGN", "version": "1.0.0"},
        "services": [
            {
                "id": "SVC-ORDER",
                "name": "Order service",
                "source_refs": ["REQ-ORDER-001"],
                "source_ids": ["REQ-ORDER-001"],
                "dependencies": [],
                "depends_on": [],
                "why_split": "Single bounded service for the order capability.",
                "why_not_merge": "There is no other service in this fixture.",
                "consistency_cost": "Local transaction.",
                "network_cost": "None.",
                "alternatives": [],
            }
        ],
        "entities": [
            {
                "id": "ENT-ORDER",
                "name": "Order",
                "domain_object_ids": ["DOM-ORDER"],
                "service_id": "SVC-ORDER",
                "source_refs": ["DOM-ORDER"],
                "module_id": "MOD-ORDER",
                "source_ids": ["DOM-ORDER"],
                "value_object_ids": ["VO-ORDER-NUMBER"],
            }
        ],
        "value_objects": [
            {
                "id": "VO-ORDER-NUMBER",
                "name": "Order number",
                "source_refs": ["DOM-ORDER"],
            }
        ],
        "entity_relations": [],
        "responsibility_allocations": [
            {
                "id": "RESP-CREATE-ORDER",
                "name": "Create order",
                "allocation": "ENTITY_METHOD",
                "source_refs": ["CMD-CREATE-ORDER", "REQ-ORDER-001"],
                "source_ids": ["CMD-CREATE-ORDER", "REQ-ORDER-001"],
                "target_id": "ENT-ORDER",
                "kind": "ENTITY_METHOD",
            }
        ],
        "orm": [],
        "system_architecture": {"decisions": []},
        "application_architecture": {"decisions": []},
        "api_contracts": [
            {
                "id": "API-CREATE-ORDER",
                "name": "Create order",
                "source_refs": ["REQ-ORDER-001"],
                "source_ids": ["REQ-ORDER-001"],
            }
        ],
        "event_contracts": [],
        "data_contracts": [],
        "adrs": [],
        "unknowns": [],
    }


def feature_summary() -> dict[str, object]:
    return {
        "feature_id": "F001",
        "name": "Create order",
        "requirement_ids": ["REQ-ORDER-001"],
        "acceptance_criteria_ids": ["AC-ORDER-001"],
        "business_rule_ids": ["RULE-STOCK"],
        "design_refs": ["API-CREATE-ORDER"],
        "scope": ["Create order"],
        "out_of_scope": [],
        "contracts": ["API-CREATE-ORDER"],
        "depends_on": [],
        "status": "PLANNED",
    }


def system_plan() -> dict[str, object]:
    return {
        "metadata": {"artifact_id": "SYSTEM-PLAN", "version": "1.0.0"},
        "features": [feature_summary()],
    }


ARTIFACT_DOCUMENTS = {
    "business-model.json": business_model,
    "system-spec.json": system_spec,
    "technical-design.json": technical_design,
    "system-plan.json": system_plan,
}


def write_artifacts(root: Path) -> None:
    for filename, factory in ARTIFACT_DOCUMENTS.items():
        atomic_write_json(root / ".sdd" / "artifacts" / filename, factory())


def seed_converged_baseline(root: Path) -> dict[str, str]:
    init_project(root, project_name="change-tests", project_id="change-tests")
    write_artifacts(root)
    approval_files = {
        "model": "business-model.json",
        "spec": "system-spec.json",
        "design": "technical-design.json",
    }
    approvals: dict[str, object] = {}
    for stage, filename in approval_files.items():
        artifact = root / ".sdd" / "artifacts" / filename
        approvals[stage] = {
            "artifact": f".sdd/artifacts/{filename}",
            "version": "1.0.0",
            "approved_at": "2026-01-01T00:00:00Z",
            "sha256": sha256_file(artifact),
        }
    atomic_write_json(root / ".sdd" / "approvals.json", approvals)
    state = read_json(root / ".sdd" / "state.json")
    state["state"] = "CONVERGED"
    atomic_write_json(root / ".sdd" / "state.json", state)
    return {
        filename: sha256_file(root / ".sdd" / "artifacts" / filename)
        for filename in ARTIFACT_DOCUMENTS
    }


class ChangeWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.baseline_hashes = seed_converged_baseline(self.root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def current_artifact_hashes(self) -> dict[str, str]:
        return {
            filename: sha256_file(self.root / ".sdd" / "artifacts" / filename)
            for filename in ARTIFACT_DOCUMENTS
        }

    def create_prepared_change(self) -> tuple[str, Path]:
        change = create_change(self.root, "Support a checkout note")
        change_id = str(change["change_id"])
        scope = change_root(self.root, change_id)

        impact = read_json(scope / "impact.json")
        impact["status"] = "PASS"
        impact["summary"] = "Only plan metadata changes."
        atomic_write_json(scope / "impact.json", impact)
        atomic_write_json(
            scope / "verification" / "report.json",
            {
                "change_id": change_id,
                "status": "PASS",
                "checks": [{"name": "candidate_validation", "status": "PASS"}],
                "evidence_ids": [],
                "unknowns": [],
            },
        )
        atomic_write_json(
            scope / "convergence" / "report.json",
            {
                "change_id": change_id,
                "status": "PASS",
                "checks": [{"name": "trace_integrity", "status": "PASS"}],
                "issues": [],
                "unknowns": [],
            },
        )
        atomic_write_json(
            scope / "artifacts" / "system-plan.delta.json",
            {"metadata": {"change_id": change_id}},
        )
        # Legacy candidate fixtures still model a fully reviewed change; the
        # runtime now correctly requires that explicit local lifecycle state.
        state = read_json(scope / "state.json")
        state["state"] = "CONVERGED"
        atomic_write_json(scope / "state.json", state)
        manifest = read_json(scope / "change.json")
        manifest["status"] = "CONVERGED"
        atomic_write_json(scope / "change.json", manifest)
        return change_id, scope

    def test_create_is_isolated_and_leaves_baseline_unchanged(self) -> None:
        change = create_change(self.root, "Support partial refund")
        change_id = str(change["change_id"])
        scope = change_root(self.root, change_id)

        self.assertTrue((scope / "change.json").is_file())
        self.assertTrue((scope / "impact.json").is_file())
        self.assertTrue((scope / "artifacts").is_dir())
        self.assertEqual(list((scope / "artifacts").iterdir()), [])
        self.assertEqual(self.current_artifact_hashes(), self.baseline_hashes)
        self.assertEqual(read_json(self.root / ".sdd" / "state.json")["active_change"], change_id)
        status = change_status(self.root, change_id)
        self.assertEqual(status["state"], "IMPACT_ANALYSIS")
        self.assertEqual(status["impact_status"], "INCOMPLETE")
        self.assertFalse(status["approved"])

    def test_merge_is_blocked_without_explicit_approval(self) -> None:
        change_id, scope = self.create_prepared_change()
        plan_before = sha256_file(self.root / ".sdd" / "artifacts" / "system-plan.json")

        with self.assertRaisesRegex(RuntimeError, "explicit change approval is missing"):
            merge_change(self.root, change_id)

        self.assertEqual(
            sha256_file(self.root / ".sdd" / "artifacts" / "system-plan.json"),
            plan_before,
        )
        self.assertFalse((scope / "approval.json").exists())

    def test_placeholder_reports_cannot_be_approved(self) -> None:
        change_id, scope = self.create_prepared_change()

        with self.assertRaisesRegex(RuntimeError, "revalidation|explicitly approved"):
            approve_change(self.root, change_id, approved_by="reviewer")

        self.assertFalse((scope / "approval.json").exists())
        self.assertEqual(self.current_artifact_hashes(), self.baseline_hashes)


class CLITests(unittest.TestCase):
    def call(self, *arguments: str) -> tuple[int, object]:
        with patch("sdd.cli._emit") as emit:
            exit_code = main(list(arguments))
        self.assertTrue(emit.called, f"CLI emitted no result for: {arguments}")
        return exit_code, emit.call_args.args[0]

    def assert_cli_pass(self, *arguments: str) -> object:
        exit_code, payload = self.call(*arguments)
        self.assertEqual(exit_code, 0, payload)
        return payload

    def test_entrypoint_version_resource_and_init(self) -> None:
        from sdd.__main__ import main as module_main

        self.assertIs(module_main, main)
        output = StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            main(["--version"])
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(output.getvalue().strip(), f"sdd {__version__}")

        resource = self.assert_cli_pass("resource", "command", "model")
        self.assertIsInstance(resource, str)
        self.assertIn("# `/model` Command Contract", resource)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "cli-project"
            result = self.assert_cli_pass(
                "init", str(root), "--name", "CLI Project", "--id", "cli-project"
            )
            self.assertEqual(result["status"], "PASS")
            project = read_json(root / ".sdd" / "project.json")
            self.assertEqual(project["project_name"], "CLI Project")
            self.assertEqual(project["project_id"], "cli-project")

    def test_key_lifecycle_e2e_reaches_planned_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            project_args = ("--project", str(root))
            self.assert_cli_pass("init", str(root), "--name", "E2E")

            self.assert_cli_pass(*project_args, "gate", "model")
            atomic_write_json(
                root / ".sdd" / "artifacts" / "business-model.json",
                business_model(),
            )
            self.assert_cli_pass(*project_args, "validate", "model")
            self.assert_cli_pass(*project_args, "approve", "model", "--approved-by", "human")

            self.assert_cli_pass(*project_args, "gate", "spec")
            atomic_write_json(
                root / ".sdd" / "artifacts" / "system-spec.json",
                system_spec(),
            )
            self.assert_cli_pass(*project_args, "validate", "spec")
            self.assert_cli_pass(*project_args, "approve", "spec", "--approved-by", "human")

            self.assert_cli_pass(*project_args, "gate", "design")
            atomic_write_json(
                root / ".sdd" / "artifacts" / "technical-design.json",
                technical_design(),
            )
            self.assert_cli_pass(*project_args, "validate", "design")
            self.assert_cli_pass(*project_args, "approve", "design", "--approved-by", "human")

            atomic_write_json(
                root / ".sdd" / "artifacts" / "system-plan.json",
                system_plan(),
            )
            self.assert_cli_pass(*project_args, "validate", "plan")
            self.assertEqual(current_state(root).value, "PLANNED")

            next_feature = self.assert_cli_pass(*project_args, "plan", "next-feature")
            self.assertEqual(next_feature["feature"]["feature_id"], "F001")
            trace = self.assert_cli_pass(*project_args, "trace", "build")
            self.assertEqual(trace["status"], "PASS")
            rendered = self.assert_cli_pass(*project_args, "render")
            self.assertGreaterEqual(len(rendered["rendered"]), 4)
            self.assertTrue(
                (root / "docs" / "sdd" / "business" / "business-model.md").is_file()
            )
            status = self.assert_cli_pass(*project_args, "status")
            self.assertEqual(status["baseline_state"], "PLANNED")
            self.assertEqual(status["approved_artifact_hash_status"]["model"]["status"], "PASS")
            self.assertIn("implement", status["allowed_commands"])


if __name__ == "__main__":
    unittest.main()
