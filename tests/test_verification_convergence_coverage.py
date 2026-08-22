from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sdd.runtime.convergence import generate_convergence
from sdd.runtime.hashing import sha256_file
from sdd.runtime.io import atomic_write_json, read_json
from sdd.runtime.project import init_project
from sdd.runtime.traceability import build_trace
from sdd.runtime.verification import generate_verification

from tests.test_change_and_cli import (
    business_model,
    system_plan,
    system_spec,
    technical_design,
)
from tests.test_validators import feature as feature_fixture


SEVEN_VERIFICATION_CHECKS = {
    "requirement_coverage",
    "rule_coverage",
    "acceptance_coverage",
    "architecture_compliance",
    "contract_compliance",
    "test_evidence",
    "trace_integrity",
}


class VerificationConvergenceCoverageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        init_project(
            self.root,
            project_name="verification-convergence-coverage",
            project_id="verification-convergence-coverage",
        )
        self._seed_valid_baseline()
        self._evidence_counter = 0

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _seed_valid_baseline(self) -> None:
        artifacts = {
            "business-model.json": business_model(),
            "system-spec.json": system_spec(),
            "technical-design.json": technical_design(),
            "system-plan.json": system_plan(),
        }
        for filename, document in artifacts.items():
            atomic_write_json(self.root / ".sdd" / "artifacts" / filename, document)

        feature = feature_fixture()
        feature["contracts"] = [
            {
                "id": "API-CREATE-ORDER",
                "kind": "API",
                "design_ref": "API-CREATE-ORDER",
            }
        ]
        task = feature["tasks"][0]
        task["status"] = "DONE"
        task["verification"] = {
            "required_kinds": ["build", "test"],
            "acceptance_criteria_ids": ["AC-ORDER-001"],
        }
        atomic_write_json(self.root / ".sdd" / "features" / "F001.json", feature)
        self._refresh_approvals()
        self._set_state("IMPLEMENTING")

    def _refresh_approvals(self) -> None:
        filenames = {
            "model": "business-model.json",
            "spec": "system-spec.json",
            "design": "technical-design.json",
        }
        approvals: dict[str, object] = {}
        for stage, filename in filenames.items():
            artifact = self.root / ".sdd" / "artifacts" / filename
            document = read_json(artifact)
            metadata = document.get("metadata", {})
            version = metadata.get("version", "1.0.0") if isinstance(metadata, dict) else "1.0.0"
            approvals[stage] = {
                "artifact": f".sdd/artifacts/{filename}",
                "version": version,
                "approved_at": "2026-01-01T00:00:00Z",
                "sha256": sha256_file(artifact),
            }
        atomic_write_json(self.root / ".sdd" / "approvals.json", approvals)

    def _set_state(self, state_name: str) -> None:
        path = self.root / ".sdd" / "state.json"
        state = read_json(path)
        state["state"] = state_name
        state["active_feature"] = None
        state["active_task"] = None
        state["active_execution"] = None
        state["execution_lock_sha256"] = None
        atomic_write_json(path, state)

    def _feature(self) -> dict[str, object]:
        return read_json(self.root / ".sdd" / "features" / "F001.json")

    def _write_feature(self, feature: dict[str, object]) -> None:
        atomic_write_json(self.root / ".sdd" / "features" / "F001.json", feature)

    def _write_evidence(
        self,
        kind: str,
        *,
        task_id: str = "T001",
        exit_code: int = 0,
        acceptance_criteria_ids: list[str] | None = None,
    ) -> dict[str, object]:
        self._evidence_counter += 1
        evidence_id = f"EVID-COVERAGE-{self._evidence_counter:03d}"
        acceptance = list(acceptance_criteria_ids or [])
        execution_id = f"EXEC-COVERAGE-{task_id}"
        guard_id = f"GUARD-COVERAGE-{task_id}"
        task_contract_sha256 = f"fixture-contract-{task_id}"
        logs = self.root / ".sdd" / "evidence" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        stdout_path = logs / f"{evidence_id}.stdout.log"
        stderr_path = logs / f"{evidence_id}.stderr.log"
        stdout_path.write_text("fixture command output\n", encoding="utf-8")
        stderr_path.write_text("", encoding="utf-8")
        record: dict[str, object] = {
            "id": evidence_id,
            "evidence_id": evidence_id,
            "execution_id": execution_id,
            "guard_id": guard_id,
            "task_contract_sha256": task_contract_sha256,
            "feature_id": "F001",
            "task_id": task_id,
            "kind": kind,
            "acceptance_criteria_ids": acceptance,
            "command": ["coverage-check", kind],
            "command_display": f"coverage-check {kind}",
            "working_directory": ".",
            "started_at": "2026-01-01T00:00:00Z",
            "ended_at": "2026-01-01T00:00:01Z",
            "exit_code": exit_code,
            "status": "PASS" if exit_code == 0 else "FAIL",
            "stdout_summary": "",
            "stderr_summary": "",
            "stdout_log": stdout_path.relative_to(self.root).as_posix(),
            "stderr_log": stderr_path.relative_to(self.root).as_posix(),
        }
        record_path = self.root / ".sdd" / "evidence" / f"{evidence_id}.json"
        atomic_write_json(record_path, record)

        feature = self._feature()
        task = next(
            (
                candidate
                for candidate in feature.get("tasks", [])
                if isinstance(candidate, dict) and candidate.get("id") == task_id
            ),
            None,
        )
        if isinstance(task, dict):
            evidence_ids = task.setdefault("evidence_ids", [])
            self.assertIsInstance(evidence_ids, list)
            evidence_ids.append(evidence_id)
            task["execution_id"] = execution_id
            task["task_contract_sha256"] = task_contract_sha256
            receipt_relative = Path(".sdd") / "runtime" / "executions" / f"{execution_id}.json"
            receipt_path = self.root / receipt_relative
            existing = read_json(receipt_path) if receipt_path.exists() else {}
            anchors = existing.get("evidence_records", [])
            anchors = list(anchors) if isinstance(anchors, list) else []
            anchors.append(
                {
                    "evidence_id": evidence_id,
                    "record": record_path.relative_to(self.root).as_posix(),
                    "record_sha256": sha256_file(record_path),
                    "stdout_log": stdout_path.relative_to(self.root).as_posix(),
                    "stdout_sha256": sha256_file(stdout_path),
                    "stderr_log": stderr_path.relative_to(self.root).as_posix(),
                    "stderr_sha256": sha256_file(stderr_path),
                }
            )
            receipt = {
                "receipt_id": f"RECEIPT-{execution_id}",
                "execution_id": execution_id,
                "feature_id": "F001",
                "task_id": task_id,
                "guard_id": guard_id,
                "task_contract_sha256": task_contract_sha256,
                "status": "PASS",
                "evidence_ids": evidence_ids,
                "evidence_records": anchors,
            }
            atomic_write_json(receipt_path, receipt)
            task["execution_receipt"] = receipt_relative.as_posix()
            task["execution_receipt_sha256"] = sha256_file(receipt_path)
            self._write_feature(feature)
        return record

    def _write_passing_evidence(self) -> dict[str, dict[str, object]]:
        return {
            "build": self._write_evidence("build"),
            "test": self._write_evidence("test"),
            "acceptance": self._write_evidence(
                "acceptance",
                acceptance_criteria_ids=["AC-ORDER-001"],
            ),
        }

    @staticmethod
    def _check_statuses(report: dict[str, object]) -> dict[str, str]:
        return {
            str(check["name"]): str(check["status"])
            for check in report.get("checks", [])
            if isinstance(check, dict) and "name" in check
        }

    @staticmethod
    def _issues(report: dict[str, object]) -> dict[str, list[dict[str, object]]]:
        result: dict[str, list[dict[str, object]]] = {}
        for issue in report.get("issues", []):
            if isinstance(issue, dict) and isinstance(issue.get("code"), str):
                result.setdefault(str(issue["code"]), []).append(issue)
        return result

    def _prepare_passing_verification(self) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
        evidence = self._write_passing_evidence()
        report = generate_verification(self.root, "F001")
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(read_json(self.root / ".sdd" / "state.json")["state"], "VERIFIED")
        return report, evidence

    def test_baseline_happy_path_emits_all_seven_checks_without_changing_trace_hash(self) -> None:
        self._write_passing_evidence()
        trace_path = self.root / ".sdd" / "traceability.json"
        build_trace(self.root)
        trace_hash_before = sha256_file(trace_path)

        report = generate_verification(self.root, "F001")

        checks = self._check_statuses(report)
        self.assertTrue(SEVEN_VERIFICATION_CHECKS <= set(checks), checks)
        self.assertEqual(
            {name: checks[name] for name in SEVEN_VERIFICATION_CHECKS},
            {name: "PASS" for name in SEVEN_VERIFICATION_CHECKS},
        )
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(sha256_file(trace_path), trace_hash_before)
        self.assertEqual(read_json(self.root / ".sdd" / "state.json")["state"], "VERIFIED")

    def test_missing_required_kind_is_incomplete_and_cannot_advance_state(self) -> None:
        feature = self._feature()
        feature["tasks"][0]["verification"]["required_kinds"].append("lint")
        self._write_feature(feature)
        self._write_passing_evidence()

        report = generate_verification(self.root, "F001")

        self.assertEqual(report["status"], "INCOMPLETE", report)
        self.assertEqual(self._check_statuses(report)["test_evidence"], "INCOMPLETE")
        self.assertEqual(self._check_statuses(report)["rule_coverage"], "INCOMPLETE")
        self.assertIn("SDD-VERIFY-EVIDENCE-KIND-MISSING", self._issues(report))
        self.assertEqual(read_json(self.root / ".sdd" / "state.json")["state"], "IMPLEMENTING")

    def test_failing_required_security_evidence_fails_and_cannot_advance_state(self) -> None:
        feature = self._feature()
        feature["tasks"][0]["verification"]["required_kinds"].append("security")
        self._write_feature(feature)
        self._write_passing_evidence()
        self._write_evidence("security", exit_code=9)

        report = generate_verification(self.root, "F001")

        self.assertEqual(report["status"], "FAIL", report)
        self.assertEqual(self._check_statuses(report)["test_evidence"], "FAIL")
        self.assertIn("SDD-VERIFY-EVIDENCE-KIND-FAILED", self._issues(report))
        self.assertEqual(read_json(self.root / ".sdd" / "state.json")["state"], "IMPLEMENTING")

    def test_non_done_task_evidence_is_rejected_and_cannot_cover_requirements_or_acceptance(self) -> None:
        feature = self._feature()
        feature["tasks"][0]["status"] = "RUNNING"
        self._write_feature(feature)
        self._write_passing_evidence()

        report = generate_verification(self.root, "F001")

        self.assertEqual(report["status"], "FAIL", report)
        self.assertEqual(self._check_statuses(report)["test_evidence"], "FAIL")
        self.assertIn("SDD-VERIFY-EVIDENCE-TASK-NOT-DONE", self._issues(report))
        self.assertEqual(report["requirements"][0]["status"], "INCOMPLETE")
        self.assertEqual(report["acceptance_criteria"][0]["status"], "INCOMPLETE")
        self.assertEqual(read_json(self.root / ".sdd" / "state.json")["state"], "IMPLEMENTING")

    def test_architecture_and_contract_drift_fail_their_verification_checks(self) -> None:
        feature = self._feature()
        feature["design_refs"] = ["ENT-MISSING"]
        feature["tasks"][0]["design_refs"] = ["ENT-MISSING"]
        feature["contracts"] = [
            {
                "id": "API-MISSING",
                "kind": "API",
                "design_ref": "API-MISSING",
            }
        ]
        self._write_feature(feature)
        self._write_passing_evidence()

        report = generate_verification(self.root, "F001")

        checks = self._check_statuses(report)
        self.assertEqual(checks["architecture_compliance"], "FAIL")
        self.assertEqual(checks["contract_compliance"], "FAIL")
        self.assertEqual(report["status"], "FAIL", report)
        issues = self._issues(report)
        self.assertIn("SDD-VERIFY-ARCHITECTURE-DRIFT", issues)
        self.assertIn("SDD-VERIFY-CONTRACT-DRIFT", issues)

    def test_broken_trace_fails_verification_trace_integrity(self) -> None:
        self._write_passing_evidence()
        broken_trace = {
            "status": "FAIL",
            "nodes": [{"id": "REQ-ORDER-001", "type": "REQUIREMENT"}],
            "edges": [],
            "broken_references": [
                {
                    "source": "REQ-ORDER-001",
                    "reference": "CMD-MISSING",
                    "field": "source_ids",
                    "artifact": ".sdd/artifacts/system-spec.json",
                }
            ],
            "duplicate_ids": [],
        }

        with patch("sdd.runtime.verification.build_trace", return_value=broken_trace):
            report = generate_verification(self.root, "F001")

        self.assertEqual(self._check_statuses(report)["trace_integrity"], "FAIL")
        self.assertEqual(report["status"], "FAIL", report)

    def test_convergence_reports_rule_without_feature_coverage(self) -> None:
        self._prepare_passing_verification()
        model_path = self.root / ".sdd" / "artifacts" / "business-model.json"
        model = read_json(model_path)
        model["rules"].append(
            {
                "id": "RULE-ORPHAN",
                "name": "An intentionally uncovered business rule",
                "command_id": "CMD-CREATE-ORDER",
            }
        )
        atomic_write_json(model_path, model)
        self._refresh_approvals()

        report = generate_convergence(self.root)

        issue = self._issues(report)["SDD-CONVERGE-RULE-NO-FEATURE"][0]
        self.assertEqual(issue["status"], "INCOMPLETE")
        self.assertEqual(report["status"], "INCOMPLETE", report)

    def test_convergence_happy_path_passes_without_changing_trace_hash(self) -> None:
        self._prepare_passing_verification()
        trace_path = self.root / ".sdd" / "traceability.json"
        build_trace(self.root)
        trace_hash_before = sha256_file(trace_path)

        report = generate_convergence(self.root)

        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(report["issues"], [])
        self.assertEqual(sha256_file(trace_path), trace_hash_before)
        self.assertEqual(read_json(self.root / ".sdd" / "state.json")["state"], "CONVERGED")

    def test_convergence_reports_untraced_task_and_code(self) -> None:
        self._prepare_passing_verification()
        feature = self._feature()
        feature["tasks"].append(
            {
                "id": "T999",
                "title": "Orphan task",
                "description": "Intentionally has no business or design source.",
                "depends_on": [],
                "requirement_ids": [],
                "acceptance_criteria_ids": [],
                "design_refs": [],
                "allowed_paths": ["src/orphan.py"],
                "verification": {"required_kinds": [], "acceptance_criteria_ids": []},
                "status": "DONE",
            }
        )
        self._write_feature(feature)
        for kind in ("build", "test"):
            self._write_evidence(kind, task_id="T999")
        graph = build_trace(self.root, persist=False)
        graph["nodes"].append(
            {
                "id": "PATH:src/orphan.py",
                "type": "CODE",
                "label": "src/orphan.py",
                "source": "src/orphan.py",
            }
        )

        with patch("sdd.runtime.convergence.build_trace", return_value=graph):
            report = generate_convergence(self.root)

        issues = self._issues(report)
        self.assertEqual(issues["SDD-CONVERGE-TASK-NO-SOURCE"][0]["status"], "INCOMPLETE")
        self.assertEqual(issues["SDD-CONVERGE-CODE-NO-TASK"][0]["status"], "INCOMPLETE")
        self.assertEqual(report["status"], "INCOMPLETE", report)

    def test_convergence_reports_architecture_and_contract_drift(self) -> None:
        self._prepare_passing_verification()
        feature = self._feature()
        feature["design_refs"] = ["ENT-MISSING"]
        feature["tasks"][0]["design_refs"] = ["ENT-MISSING"]
        feature["contracts"] = [
            {
                "id": "API-MISSING",
                "kind": "API",
                "design_ref": "API-MISSING",
            }
        ]
        self._write_feature(feature)

        report = generate_convergence(self.root)

        issues = self._issues(report)
        self.assertEqual(issues["SDD-CONVERGE-ARCHITECTURE-DRIFT"][0]["status"], "FAIL")
        self.assertEqual(issues["SDD-CONVERGE-CONTRACT-DRIFT"][0]["status"], "FAIL")
        self.assertEqual(report["status"], "FAIL", report)

    def test_convergence_reports_missing_referenced_adr(self) -> None:
        self._prepare_passing_verification()
        clean_graph = build_trace(self.root, persist=False)
        design_path = self.root / ".sdd" / "artifacts" / "technical-design.json"
        design = read_json(design_path)
        design["system_architecture"] = {
            "decisions": [
                {
                    "id": "ARCH-ORDER",
                    "description": "Keep order creation isolated.",
                    "source_refs": ["REQ-ORDER-001"],
                    "adr_ids": ["ADR-MISSING"],
                }
            ]
        }
        atomic_write_json(design_path, design)
        self._refresh_approvals()

        with patch("sdd.runtime.convergence.build_trace", return_value=clean_graph):
            report = generate_convergence(self.root)

        issue = self._issues(report)["SDD-CONVERGE-ADR-MISSING"][0]
        self.assertEqual(issue["status"], "INCOMPLETE")
        self.assertEqual(report["status"], "INCOMPLETE", report)

    def test_convergence_reports_acceptance_without_test_evidence(self) -> None:
        _, evidence = self._prepare_passing_verification()
        report_path = self.root / ".sdd" / "verification" / "F001.json"
        verification = read_json(report_path)
        for key in ("acceptance_criteria", "acceptance_coverage"):
            for entry in verification[key]:
                entry["tests"] = []
                if "evidence" in entry:
                    entry["evidence"] = []
                if "evidence_ids" in entry:
                    entry["evidence_ids"] = []
        acceptance_id = str(evidence["acceptance"]["evidence_id"])
        verification["evidence_ids"] = [
            value for value in verification["evidence_ids"] if value != acceptance_id
        ]
        verification["evidence"] = [
            value for value in verification["evidence"] if value.get("id") != acceptance_id
        ]
        atomic_write_json(report_path, verification)
        (self.root / ".sdd" / "evidence" / f"{acceptance_id}.json").unlink()

        report = generate_convergence(self.root)

        issue = self._issues(report)["SDD-CONVERGE-AC-NO-TEST"][0]
        self.assertEqual(issue["status"], "INCOMPLETE")
        self.assertEqual(self._check_statuses(report)["acceptance_test_evidence"], "INCOMPLETE")

    def test_convergence_reports_broken_trace(self) -> None:
        self._prepare_passing_verification()
        spec_path = self.root / ".sdd" / "artifacts" / "system-spec.json"
        spec = read_json(spec_path)
        spec["requirements"][0]["source_ids"].append("CMD-MISSING")
        atomic_write_json(spec_path, spec)
        self._refresh_approvals()

        report = generate_convergence(self.root)

        issue = self._issues(report)["SDD-CONVERGE-BROKEN-TRACE"][0]
        self.assertEqual(issue["status"], "FAIL")
        self.assertEqual(report["status"], "FAIL", report)

    def test_convergence_reports_approved_artifact_drift_as_blocked(self) -> None:
        self._prepare_passing_verification()
        model_path = self.root / ".sdd" / "artifacts" / "business-model.json"
        model = read_json(model_path)
        model["rules"].append(
            {
                "id": "RULE-ORPHAN",
                "name": "An intentionally uncovered business rule",
                "command_id": "CMD-CREATE-ORDER",
            }
        )
        atomic_write_json(model_path, model)
        feature = self._feature()
        feature["design_refs"] = ["ENT-MISSING"]
        feature["tasks"][0]["design_refs"] = ["ENT-MISSING"]
        feature["contracts"] = [
            {
                "id": "API-MISSING",
                "kind": "API",
                "design_ref": "API-MISSING",
            }
        ]
        self._write_feature(feature)
        self._refresh_approvals()
        design_path = self.root / ".sdd" / "artifacts" / "technical-design.json"
        design = deepcopy(read_json(design_path))
        design["metadata"]["tampered"] = True
        atomic_write_json(design_path, design)

        report = generate_convergence(self.root)

        issues = self._issues(report)
        issue = issues["SDD-CONVERGE-APPROVAL-DRIFT"][0]
        self.assertEqual(issue["status"], "BLOCKED")
        self.assertEqual(issues["SDD-CONVERGE-ARCHITECTURE-DRIFT"][0]["status"], "FAIL")
        self.assertEqual(issues["SDD-CONVERGE-RULE-NO-FEATURE"][0]["status"], "INCOMPLETE")
        self.assertEqual(report["status"], "BLOCKED", report)


if __name__ == "__main__":
    unittest.main()
