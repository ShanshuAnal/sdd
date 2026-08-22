from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

from sdd.runtime.evidence import load_evidence, run_evidence
from sdd.runtime.execution import (
    completion_check,
    inspect_execution_lock,
    start_task,
)
from sdd.runtime.guard import begin_guard, check_guard, end_guard
from sdd.runtime.hashing import sha256_file
from sdd.runtime.io import atomic_write_json, read_json
from sdd.runtime.planning import (
    assert_valid_dag,
    executable_task_ids,
    load_feature,
    next_task,
    save_feature,
)
from sdd.runtime.project import init_project
from sdd.runtime.traceability import build_trace, query_trace


def task(
    identifier: str,
    *,
    depends_on: list[str] | None = None,
    status: str = "PENDING",
) -> dict[str, object]:
    return {
        "id": identifier,
        "title": identifier,
        "description": f"Implement {identifier}",
        "depends_on": list(depends_on or []),
        "requirement_ids": ["REQ-ORDER-001"],
        "acceptance_criteria_ids": ["AC-ORDER-001"],
        "design_refs": ["ENT-ORDER"],
        "allowed_paths": ["src/order/**", "tests/order/**"],
        # Empty requirements let lock tests focus on ownership rather than
        # completion evidence, which is covered independently below.
        "verification": {"required_kinds": [], "acceptance_criteria_ids": []},
        "status": status,
    }


def feature(tasks: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {
        "feature_id": "F001",
        "name": "Create order",
        "requirement_ids": ["REQ-ORDER-001"],
        "acceptance_criteria_ids": ["AC-ORDER-001"],
        "business_rule_ids": ["RULE-STOCK"],
        "design_refs": ["ENT-ORDER"],
        "scope": ["Create order"],
        "out_of_scope": [],
        "contracts": [],
        "tasks": tasks if tasks is not None else [task("T001")],
    }


class TemporaryProjectTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        init_project(self.root, project_name="runtime-tests", project_id="runtime-tests")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write_feature(self, value: dict[str, object] | None = None) -> Path:
        return save_feature(self.root, value or feature())

    def set_planned(self) -> None:
        from tests.test_validators import business_model, system_spec, technical_design

        approval_paths = {
            "model": ".sdd/artifacts/business-model.json",
            "spec": ".sdd/artifacts/system-spec.json",
            "design": ".sdd/artifacts/technical-design.json",
        }
        factories = {
            "model": business_model,
            "spec": system_spec,
            "design": technical_design,
        }
        artifact_ids = {
            "model": "BUSINESS-MODEL",
            "spec": "SYSTEM-SPEC",
            "design": "TECHNICAL-DESIGN",
        }
        approvals: dict[str, object] = {}
        for stage, relative in approval_paths.items():
            artifact = self.root / relative
            document = factories[stage]()
            document.setdefault("metadata", {}).update(
                {"artifact_id": artifact_ids[stage], "version": "1.0.0"}
            )
            atomic_write_json(artifact, document)
            approvals[stage] = {
                "artifact": relative,
                "version": "1.0.0",
                "approved_at": "2026-01-01T00:00:00Z",
                "sha256": sha256_file(artifact),
            }
        atomic_write_json(self.root / ".sdd" / "approvals.json", approvals)
        planned_feature = {
            key: value
            for key, value in feature().items()
            if key != "tasks"
        }
        planned_feature.update({"depends_on": [], "status": "PLANNED"})
        atomic_write_json(
            self.root / ".sdd" / "artifacts" / "system-plan.json",
            {
                "metadata": {"artifact_id": "SYSTEM-PLAN", "version": "1.0.0"},
                "features": [planned_feature],
            },
        )
        state_path = self.root / ".sdd" / "state.json"
        state = read_json(state_path)
        state["state"] = "PLANNED"
        atomic_write_json(state_path, state)


class PlanningRuntimeTests(TemporaryProjectTestCase):
    def test_next_task_respects_dependency_order(self) -> None:
        value = feature(
            [
                task("T001", status="DONE"),
                task("T002", depends_on=["T001"]),
                task("T003", depends_on=["T002"]),
            ]
        )
        self.write_feature(value)

        self.assertEqual(executable_task_ids(value), ["T002"])
        selected = next_task(self.root, "F001")
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["id"], "T002")
        self.assertEqual(selected["effective_status"], "READY")

    def test_missing_dependency_is_rejected(self) -> None:
        value = feature([task("T001", depends_on=["T404"])])
        with self.assertRaisesRegex(ValueError, "missing task T404"):
            assert_valid_dag(value)

    def test_dependency_cycle_is_rejected(self) -> None:
        value = feature(
            [task("T001", depends_on=["T002"]), task("T002", depends_on=["T001"])]
        )
        with self.assertRaisesRegex(ValueError, "cycle"):
            assert_valid_dag(value)


class ExecutionLockTests(TemporaryProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_planned()
        self.write_feature(feature([task("T001"), task("T002", depends_on=["T001"])]))

    def test_only_one_task_lock_can_be_active(self) -> None:
        lock = start_task(self.root, "F001", "T001")
        self.assertEqual(lock["feature"], "F001")
        self.assertEqual(lock["task"], "T001")
        self.assertEqual(inspect_execution_lock(self.root), lock)
        self.assertEqual(load_feature(self.root, "F001")["tasks"][0]["status"], "RUNNING")

        with self.assertRaisesRegex(RuntimeError, "Execution lock is active"):
            start_task(self.root, "F001", "T002")

    def test_wrong_task_completion_is_blocked_without_releasing_lock(self) -> None:
        start_task(self.root, "F001", "T001")

        result = completion_check(self.root, "F001", "T002")

        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("SDD-TASK-WRONG-LOCK", {item["code"] for item in result["violations"]})
        active = inspect_execution_lock(self.root)
        self.assertIsNotNone(active)
        assert active is not None
        self.assertEqual(active["task"], "T001")


class FileGuardTests(TemporaryProjectTestCase):
    def test_allowed_modification_passes(self) -> None:
        source = self.root / "src" / "order" / "service.py"
        source.parent.mkdir(parents=True)
        source.write_text("before\n", encoding="utf-8")
        guard = begin_guard(self.root, allowed_paths=["src/order/**"])

        source.write_text("after\n", encoding="utf-8")
        result = check_guard(self.root, str(guard["guard_id"]))

        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(result.diff.modified, ["src/order/service.py"])
        end_result = end_guard(self.root, str(guard["guard_id"]))
        self.assertTrue(end_result.ok)
        self.assertFalse(Path(str(guard["snapshot_file"])).exists())

    def test_out_of_scope_modification_is_rejected(self) -> None:
        guard = begin_guard(self.root, allowed_paths=["src/order/**"])
        (self.root / "README.md").write_text("out of scope\n", encoding="utf-8")

        result = check_guard(self.root, str(guard["guard_id"]))

        self.assertFalse(result.ok)
        self.assertIn(
            ("SDD-GUARD-SCOPE", "README.md"),
            {(item["code"], item["path"]) for item in result.violations},
        )

    def test_approved_artifact_modification_is_always_rejected(self) -> None:
        artifact = self.root / ".sdd" / "artifacts" / "business-model.json"
        atomic_write_json(artifact, {"metadata": {"version": "1.0.0"}})
        guard = begin_guard(self.root, allowed_paths=[".sdd/**"])

        atomic_write_json(artifact, {"metadata": {"version": "2.0.0"}})
        result = check_guard(self.root, str(guard["guard_id"]))

        self.assertFalse(result.ok)
        self.assertIn(
            ("SDD-GUARD-PROTECTED", ".sdd/artifacts/business-model.json"),
            {(item["code"], item["path"]) for item in result.violations},
        )


class EvidenceRuntimeTests(TemporaryProjectTestCase):
    def test_passing_and_failing_commands_are_persisted(self) -> None:
        passing = run_evidence(
            self.root,
            feature="F001",
            task="T001",
            kind="test",
            command=[sys.executable, "-c", "print('evidence-pass')"],
            require_active_lock=False,
        )
        failing = run_evidence(
            self.root,
            feature="F001",
            task="T001",
            kind="test",
            command=[sys.executable, "-c", "import sys; print('evidence-fail'); sys.exit(7)"],
            require_active_lock=False,
        )

        self.assertEqual(passing["status"], "PASS")
        self.assertEqual(passing["exit_code"], 0)
        self.assertIn("evidence-pass", passing["stdout_summary"])
        self.assertEqual(failing["status"], "FAIL")
        self.assertEqual(failing["exit_code"], 7)
        self.assertIn("evidence-fail", failing["stdout_summary"])

        persisted = load_evidence(self.root, feature="F001", task="T001")
        self.assertEqual(
            {item["evidence_id"] for item in persisted},
            {passing["evidence_id"], failing["evidence_id"]},
        )
        for record in (passing, failing):
            identifier = str(record["evidence_id"])
            self.assertTrue((self.root / ".sdd" / "evidence" / f"{identifier}.json").is_file())
            self.assertTrue((self.root / str(record["stdout_log"])).is_file())
            self.assertTrue((self.root / str(record["stderr_log"])).is_file())


class TraceabilityRuntimeTests(TemporaryProjectTestCase):
    def write_trace_fixture(self, *, broken: bool = False) -> None:
        source_id = "CMD-MISSING" if broken else "CMD-ORDER-001"
        atomic_write_json(
            self.root / ".sdd" / "artifacts" / "business-model.json",
            {
                "metadata": {"artifact_id": "BUSINESS-MODEL", "version": "1.0.0"},
                "commands": [{"id": "CMD-ORDER-001", "name": "Create order"}],
                "rules": [{"id": "RULE-STOCK", "source_ids": ["CMD-ORDER-001"]}],
            },
        )
        atomic_write_json(
            self.root / ".sdd" / "artifacts" / "system-spec.json",
            {
                "metadata": {"artifact_id": "SYSTEM-SPEC", "version": "1.0.0"},
                "requirements": [
                    {"id": "REQ-ORDER-001", "source_ids": [source_id, "RULE-STOCK"]}
                ],
                "business_rules": [{"id": "RULE-STOCK", "statement": "Stock is available."}],
                "acceptance_criteria": [
                    {"id": "AC-ORDER-001", "requirement_ids": ["REQ-ORDER-001"]}
                ],
            },
        )
        atomic_write_json(
            self.root / ".sdd" / "artifacts" / "technical-design.json",
            {
                "metadata": {"artifact_id": "TECHNICAL-DESIGN", "version": "1.0.0"},
                "entities": [{"id": "ENT-ORDER", "name": "Order"}],
            },
        )
        self.write_feature(feature([task("T001")]))

    def test_build_and_query_support_forward_and_reverse_trace(self) -> None:
        self.write_trace_fixture()

        graph = build_trace(self.root)

        self.assertEqual(graph["status"], "PASS", graph)
        node_ids = {node["id"] for node in graph["nodes"]}
        self.assertTrue(
            {"CMD-ORDER-001", "REQ-ORDER-001", "AC-ORDER-001", "F001", "T001"}
            <= node_ids
        )
        node_types = {node["id"]: node["type"] for node in graph["nodes"]}
        self.assertEqual(node_types["F001"], "FEATURE")
        self.assertEqual(node_types["T001"], "IMPLEMENTATION_TASK")
        forward = query_trace(self.root, "CMD-ORDER-001")
        self.assertIn("REQ-ORDER-001", {node["id"] for node in forward["forward"]})
        self.assertIn("F001", {node["id"] for node in forward["forward"]})
        reverse = query_trace(self.root, "F001")
        self.assertIn("REQ-ORDER-001", {node["id"] for node in reverse["reverse"]})

    def test_broken_reference_is_reported(self) -> None:
        self.write_trace_fixture(broken=True)

        graph = build_trace(self.root)

        self.assertEqual(graph["status"], "FAIL")
        self.assertIn(
            ("REQ-ORDER-001", "CMD-MISSING"),
            {(item["source"], item["reference"]) for item in graph["broken_references"]},
        )


if __name__ == "__main__":
    unittest.main()
