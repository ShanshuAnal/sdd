from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from sdd.errors import BlockedError, UnsafePathError
from sdd.runtime.changes import (
    change_root,
    create_change,
    merge_change,
    scope_digest,
)
from sdd.runtime.evidence import load_provenanced_evidence, run_evidence
from sdd.runtime.execution import abort_task, complete_task, completion_check, start_task
from sdd.runtime.guard import begin_guard
from sdd.runtime.hashing import sha256_file
from sdd.runtime.io import atomic_write_json, read_json
from sdd.runtime.planning import save_feature
from sdd.runtime.project import init_project
from sdd.runtime.rendering import render_artifact, render_document
from sdd.runtime.status import project_status
from sdd.runtime.convergence import generate_convergence
from sdd.runtime.verification import generate_verification


APPROVED_ARTIFACTS = {
    "model": ".sdd/artifacts/business-model.json",
    "spec": ".sdd/artifacts/system-spec.json",
    "design": ".sdd/artifacts/technical-design.json",
}


def execution_feature(
    *,
    required_kinds: list[str] | None = None,
    acceptance_criteria_ids: list[str] | None = None,
) -> dict[str, object]:
    required = [] if required_kinds is None else list(required_kinds)
    acceptance = [] if acceptance_criteria_ids is None else list(acceptance_criteria_ids)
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
        "tasks": [
            {
                "id": "T001",
                "title": "Implement order creation",
                "description": "Implement order creation",
                "depends_on": [],
                "requirement_ids": ["REQ-ORDER-001"],
                "acceptance_criteria_ids": ["AC-ORDER-001"],
                "design_refs": ["ENT-ORDER"],
                "allowed_paths": ["src/order/**"],
                "verification": {
                    "required_kinds": required,
                    "acceptance_criteria_ids": acceptance,
                },
                "status": "PENDING",
            }
        ],
    }


class SecurityRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name).resolve()
        self.root = self._new_project("project")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _new_project(self, name: str) -> Path:
        root = self.base / name
        init_project(root, project_name=name, project_id=name)
        return root

    def _set_state(self, root: Path, state_name: str) -> None:
        state_path = root / ".sdd" / "state.json"
        state = read_json(state_path)
        state["state"] = state_name
        state["active_feature"] = None
        state["active_task"] = None
        state["active_execution"] = None
        state["execution_lock_sha256"] = None
        atomic_write_json(state_path, state)

    def _approve_baselines(self, root: Path, *, state: str) -> None:
        from tests.test_validators import business_model, system_spec, technical_design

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
        for stage, relative in APPROVED_ARTIFACTS.items():
            artifact = root / relative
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
        atomic_write_json(root / ".sdd" / "approvals.json", approvals)
        self._set_state(root, state)

    def _prepare_execution(
        self,
        *,
        required_kinds: list[str] | None = None,
        acceptance_criteria_ids: list[str] | None = None,
    ) -> None:
        self._approve_baselines(self.root, state="PLANNED")
        value = execution_feature(
            required_kinds=required_kinds,
            acceptance_criteria_ids=acceptance_criteria_ids,
        )
        save_feature(self.root, value)
        planned_feature = {key: child for key, child in value.items() if key != "tasks"}
        planned_feature.update({"depends_on": [], "status": "PLANNED"})
        atomic_write_json(
            self.root / ".sdd" / "artifacts" / "system-plan.json",
            {
                "metadata": {"artifact_id": "SYSTEM-PLAN", "version": "1.0.0"},
                "features": [planned_feature],
            },
        )

    def test_execution_lock_allowed_paths_tampering_cannot_expand_scope(self) -> None:
        self._prepare_execution()
        start_task(self.root, "F001", "T001")

        lock_path = self.root / ".sdd" / "runtime" / "execution-lock.json"
        lock = read_json(lock_path)
        lock["allowed_paths"] = ["**"]
        atomic_write_json(lock_path, lock)
        (self.root / "README.md").write_text("outside task scope\n", encoding="utf-8")

        result = completion_check(self.root, "F001", "T001")

        self.assertEqual(result["status"], "BLOCKED")
        codes = {issue["code"] for issue in result["violations"]}
        self.assertIn("SDD-TASK-LOCK-TAMPERED", codes)
        self.assertIn("SDD-GUARD-CONTRACT", codes)
        self.assertIn("SDD-GUARD-SCOPE", codes)

    def test_evidence_runner_cannot_launder_a_tampered_execution_lock(self) -> None:
        self._prepare_execution()
        start_task(self.root, "F001", "T001")
        lock_path = self.root / ".sdd" / "runtime" / "execution-lock.json"
        lock = read_json(lock_path)
        lock["allowed_paths"] = ["**"]
        atomic_write_json(lock_path, lock)
        marker = self.root / "should-not-run.txt"

        with self.assertRaisesRegex(RuntimeError, "execution lock changed"):
            run_evidence(
                self.root,
                feature="F001",
                task="T001",
                kind="build",
                command=[
                    sys.executable,
                    "-c",
                    "from pathlib import Path; Path('should-not-run.txt').write_text('ran')",
                ],
            )

        self.assertFalse(marker.exists())
        self.assertEqual(list((self.root / ".sdd" / "evidence").glob("EVID-*.json")), [])

    def test_invalid_feature_cannot_enter_execution(self) -> None:
        self._prepare_execution()
        feature_path = self.root / ".sdd" / "features" / "F001.json"
        invalid = read_json(feature_path)
        invalid.pop("name")
        atomic_write_json(feature_path, invalid)

        with self.assertRaisesRegex(RuntimeError, "current feature validation"):
            start_task(self.root, "F001", "T001")

        self.assertFalse((self.root / ".sdd" / "runtime" / "execution-lock.json").exists())
        self.assertEqual(read_json(feature_path)["tasks"][0]["status"], "PENDING")

    def test_feature_verification_contract_tampering_cannot_remove_evidence(self) -> None:
        self._prepare_execution(
            required_kinds=["test"],
            acceptance_criteria_ids=["AC-ORDER-001"],
        )
        start_task(self.root, "F001", "T001")

        feature_path = self.root / ".sdd" / "features" / "F001.json"
        feature = read_json(feature_path)
        task = feature["tasks"][0]
        task["acceptance_criteria_ids"] = []
        task["verification"] = {
            "required_kinds": [],
            "acceptance_criteria_ids": [],
        }
        atomic_write_json(feature_path, feature)

        result = completion_check(self.root, "F001", "T001")

        self.assertEqual(result["status"], "BLOCKED")
        codes = {issue["code"] for issue in result["violations"]}
        self.assertIn("SDD-TASK-CONTRACT-DRIFT", codes)
        self.assertIn("SDD-EVIDENCE-MISSING", codes)
        self.assertIn("SDD-AC-EVIDENCE-MISSING", codes)

    def test_running_task_cannot_mark_a_sibling_task_done(self) -> None:
        self._prepare_execution()
        feature_path = self.root / ".sdd" / "features" / "F001.json"
        feature = read_json(feature_path)
        sibling = deepcopy(feature["tasks"][0])
        sibling.update(
            {
                "id": "T002",
                "title": "Implement order payment",
                "description": "Implement order payment",
                "depends_on": ["T001"],
            }
        )
        feature["tasks"].append(sibling)
        atomic_write_json(feature_path, feature)

        start_task(self.root, "F001", "T001")
        for kind in ("build", "test"):
            run_evidence(
                self.root,
                feature="F001",
                task="T001",
                kind=kind,
                command=[sys.executable, "-c", f"print('{kind}-pass')"],
            )
        run_evidence(
            self.root,
            feature="F001",
            task="T001",
            kind="acceptance",
            command=[sys.executable, "-c", "print('acceptance-pass')"],
            acceptance_criteria=["AC-ORDER-001"],
        )

        feature = read_json(feature_path)
        feature["tasks"][1]["status"] = "DONE"
        atomic_write_json(feature_path, feature)

        result = completion_check(self.root, "F001", "T001")
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn(
            "SDD-TASK-CONTRACT-DRIFT",
            {issue["code"] for issue in result["violations"]},
        )
        with self.assertRaisesRegex(RuntimeError, "Task completion blocked"):
            complete_task(self.root, "F001", "T001")
        with self.assertRaisesRegex(RuntimeError, "feature/task contract changed"):
            abort_task(self.root, "F001", "T001")

    def test_no_lock_evidence_is_blocked_and_prestart_evidence_is_not_reused(self) -> None:
        self._prepare_execution(required_kinds=["test"])
        evidence_dir = self.root / ".sdd" / "evidence"

        with self.assertRaisesRegex(RuntimeError, "no active execution lock"):
            run_evidence(
                self.root,
                feature="F001",
                task="T001",
                kind="test",
                command=[sys.executable, "-c", "print('must-not-run')"],
            )
        self.assertEqual(list(evidence_dir.glob("EVID-*.json")), [])

        historical = run_evidence(
            self.root,
            feature="F001",
            task="T001",
            kind="test",
            command=[sys.executable, "-c", "print('historical-pass')"],
            require_active_lock=False,
        )
        start_task(self.root, "F001", "T001")

        result = completion_check(self.root, "F001", "T001")

        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn(
            "SDD-EVIDENCE-MISSING",
            {issue["code"] for issue in result["violations"]},
        )
        self.assertNotIn(historical["evidence_id"], result["evidence_ids"])

    def test_feature_contract_cannot_disable_build_test_or_task_acceptance_evidence(self) -> None:
        self._prepare_execution(required_kinds=[], acceptance_criteria_ids=[])
        start_task(self.root, "F001", "T001")
        run_evidence(
            self.root,
            feature="F001",
            task="T001",
            kind="test",
            command=[sys.executable, "-c", "print('test-only-pass')"],
        )

        result = completion_check(self.root, "F001", "T001")

        self.assertEqual(result["status"], "BLOCKED")
        codes = {issue["code"] for issue in result["violations"]}
        self.assertIn("SDD-EVIDENCE-MISSING", codes)
        self.assertIn("SDD-AC-EVIDENCE-MISSING", codes)

    def test_task_guard_rejects_report_docs_and_state_tampering(self) -> None:
        self._prepare_execution()
        start_task(self.root, "F001", "T001")
        for relative in (
            ".sdd/verification/F001.json",
            ".sdd/convergence/report.json",
            "docs/sdd/injected.md",
        ):
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("{}\n", encoding="utf-8")
        state_path = self.root / ".sdd" / "state.json"
        state = read_json(state_path)
        state["injected"] = "not-a-harness-state-field"
        atomic_write_json(state_path, state)

        result = completion_check(self.root, "F001", "T001")

        self.assertEqual(result["status"], "BLOCKED")
        codes = {issue["code"] for issue in result["violations"]}
        self.assertIn("SDD-TASK-STATE-TAMPERED", codes)
        self.assertIn("SDD-GUARD-SCOPE", codes)

    def test_handwritten_or_modified_evidence_is_not_accepted(self) -> None:
        self._prepare_execution(required_kinds=["test"])
        lock = start_task(self.root, "F001", "T001")
        evidence_dir = self.root / ".sdd" / "evidence"
        forged = {
            "id": "EVID-FORGED",
            "evidence_id": "EVID-FORGED",
            "execution_id": lock["execution_id"],
            "guard_id": lock["guard_id"],
            "feature_id": "F001",
            "task_id": "T001",
            "kind": "build",
            "acceptance_criteria_ids": [],
            "exit_code": 0,
            "status": "PASS",
        }
        atomic_write_json(evidence_dir / "EVID-FORGED.json", forged)
        real = run_evidence(
            self.root,
            feature="F001",
            task="T001",
            kind="test",
            command=[sys.executable, "-c", "print('anchored-pass')"],
        )
        (self.root / str(real["stdout_log"])).write_text("tampered\n", encoding="utf-8")

        result = completion_check(self.root, "F001", "T001")

        self.assertEqual(result["status"], "BLOCKED")
        codes = {issue["code"] for issue in result["violations"]}
        self.assertIn("SDD-EVIDENCE-UNANCHORED", codes)
        self.assertIn("SDD-EVIDENCE-TAMPERED", codes)

    def test_completed_evidence_requires_receipt_and_unchanged_logs(self) -> None:
        self._prepare_execution(required_kinds=["build", "test"])
        start_task(self.root, "F001", "T001")
        records = {}
        for kind in ("build", "test"):
            records[kind] = run_evidence(
                self.root,
                feature="F001",
                task="T001",
                kind=kind,
                command=[sys.executable, "-c", f"print('{kind}-pass')"],
            )
        records["acceptance"] = run_evidence(
            self.root,
            feature="F001",
            task="T001",
            kind="acceptance",
            acceptance_criteria=["AC-ORDER-001"],
            command=[sys.executable, "-c", "print('acceptance-pass')"],
        )
        complete_task(self.root, "F001", "T001")
        feature = read_json(self.root / ".sdd" / "features" / "F001.json")

        verified, issues = load_provenanced_evidence(
            self.root,
            feature,
            feature_id="F001",
        )
        self.assertEqual(issues, [])
        self.assertEqual(
            {record["evidence_id"] for record in verified},
            {record["evidence_id"] for record in records.values()},
        )

        # A plausible PASS record that was not accepted by task completion is
        # stale/untrusted data and must not enter verification facts.
        forged = deepcopy(records["build"])
        forged.update({"id": "EVID-FORGED-AFTER-DONE", "evidence_id": "EVID-FORGED-AFTER-DONE"})
        atomic_write_json(
            self.root / ".sdd" / "evidence" / "EVID-FORGED-AFTER-DONE.json",
            forged,
        )
        verified, issues = load_provenanced_evidence(
            self.root,
            feature,
            feature_id="F001",
        )
        self.assertEqual(issues, [])
        self.assertNotIn(
            "EVID-FORGED-AFTER-DONE",
            {record["evidence_id"] for record in verified},
        )

        # After the lock is gone, the durable receipt still detects a changed
        # full log and prevents a PASS verification transition.
        build_log = self.root / str(records["build"]["stdout_log"])
        build_log.write_text("tampered after task completion\n", encoding="utf-8")
        verified, issues = load_provenanced_evidence(
            self.root,
            feature,
            feature_id="F001",
        )
        self.assertTrue(any(issue["code"] == "SDD-EVIDENCE-PROVENANCE-MISMATCH" for issue in issues))
        self.assertNotIn(
            records["build"]["evidence_id"],
            {record["evidence_id"] for record in verified},
        )
        report = generate_verification(self.root, "F001")
        self.assertEqual(report["status"], "FAIL", report)
        self.assertEqual(read_json(self.root / ".sdd" / "state.json")["state"], "IMPLEMENTING")

    def test_local_change_approval_forgery_has_no_authority(self) -> None:
        self._approve_baselines(self.root, state="CONVERGED")
        change = create_change(self.root, "Attempt a locally forged approval")
        change_id = str(change["change_id"])
        scope = change_root(self.root, change_id)
        forged = {
            "change_id": change_id,
            "artifact": f".sdd/changes/{change_id}/change.json",
            "version": "1.0.0",
            "approved_at": "2026-01-01T00:00:00Z",
            "sha256": sha256_file(scope / "change.json"),
            "scope_sha256": scope_digest(scope),
        }
        atomic_write_json(scope / "approval.json", forged)

        with self.assertRaisesRegex(RuntimeError, "protected project approval anchor"):
            merge_change(self.root, change_id)

        approvals = read_json(self.root / ".sdd" / "approvals.json")
        self.assertNotIn(f"change:{change_id}", approvals)

    def test_failed_change_creation_does_not_leave_an_orphan_scope(self) -> None:
        self._set_state(self.root, "CONVERGED")
        changes_dir = self.root / ".sdd" / "changes"
        before = {path.name for path in changes_dir.iterdir()}

        with self.assertRaisesRegex(BlockedError, "baseline is not approved"):
            create_change(self.root, "Cannot start without approved baselines")

        self.assertEqual({path.name for path in changes_dir.iterdir()}, before)
        self.assertIsNone(read_json(self.root / ".sdd" / "state.json")["active_change"])

    def test_verification_and_convergence_enforce_state_and_approvals(self) -> None:
        save_feature(self.root, execution_feature())

        self._set_state(self.root, "PLANNED")
        with self.assertRaisesRegex(RuntimeError, "Verification is blocked in workflow state"):
            generate_verification(self.root, "F001")

        self._set_state(self.root, "IMPLEMENTING")
        with self.assertRaisesRegex(BlockedError, "has not been approved"):
            generate_verification(self.root, "F001")

        with self.assertRaisesRegex(RuntimeError, "Convergence is blocked in workflow state"):
            generate_convergence(self.root)

        self._set_state(self.root, "VERIFIED")
        with self.assertRaisesRegex(BlockedError, "has not been approved"):
            generate_convergence(self.root)

        self.assertFalse((self.root / ".sdd" / "verification" / "F001.json").exists())
        self.assertFalse((self.root / ".sdd" / "convergence" / "report.json").exists())

    def test_render_rejects_identifier_and_direct_path_traversal(self) -> None:
        outside_source = self.base / "outside.json"
        outside_source.write_text("{}\n", encoding="utf-8")

        for kind, identifier in (
            ("feature", "../../outside"),
            ("verification", "F001/../../../outside"),
            ("change", "CHG-../../outside"),
        ):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                render_artifact(self.root, kind, identifier)

        with self.assertRaises(UnsafePathError):
            render_document(
                self.root,
                outside_source,
                self.root / "docs" / "sdd" / "outside.md",
                title="Outside",
                kind="feature",
            )
        with self.assertRaises(UnsafePathError):
            render_document(
                self.root,
                self.root / ".sdd" / "project.json",
                self.base / "outside.md",
                title="Outside",
                kind="feature",
            )

    def _make_directory_link(self, link: Path, target: Path) -> None:
        link.rmdir()
        target.mkdir(parents=True)
        if os.name == "nt":
            completed = subprocess.run(
                [
                    os.environ.get("COMSPEC", "cmd.exe"),
                    "/c",
                    "mklink",
                    "/J",
                    str(link),
                    str(target),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if completed.returncode != 0:
                link.mkdir()
                self.skipTest(f"directory junction is unavailable: {completed.stderr.strip()}")
        else:
            try:
                os.symlink(target, link, target_is_directory=True)
            except OSError as exc:
                link.mkdir()
                self.skipTest(f"directory symlink is unavailable: {exc}")

    def _remove_directory_link(self, link: Path) -> None:
        if os.name == "nt":
            os.rmdir(link)
        else:
            link.unlink()

    def test_directory_links_cannot_redirect_sdd_writes_outside_project(self) -> None:
        cases = ("evidence", "guards", "features", "changes")
        for name in cases:
            with self.subTest(directory=name):
                root = self._new_project(f"link-project-{name}")
                outside = self.base / f"link-outside-{name}"
                if name == "changes":
                    self._approve_baselines(root, state="CONVERGED")
                link = root / ".sdd" / name
                self._make_directory_link(link, outside)
                try:
                    with self.assertRaises((UnsafePathError, ValueError)):
                        if name == "evidence":
                            run_evidence(
                                root,
                                feature="F001",
                                task="T001",
                                kind="test",
                                command=[sys.executable, "-c", "print('no escape')"],
                                require_active_lock=False,
                            )
                        elif name == "guards":
                            begin_guard(root, allowed_paths=["src/**"])
                        elif name == "features":
                            save_feature(root, execution_feature())
                        else:
                            create_change(root, "No write through a directory link")
                    self.assertEqual(list(outside.rglob("*")), [])
                finally:
                    self._remove_directory_link(link)

    def test_status_blocks_commands_whose_required_approvals_are_missing(self) -> None:
        self._set_state(self.root, "CONVERGED")

        status = project_status(self.root)

        self.assertEqual(status["status"], "BLOCKED")
        self.assertEqual(
            set(status["missing_required_approvals"]),
            {"model", "spec", "design"},
        )
        self.assertNotIn("change", status["allowed_commands"])
        self.assertNotIn("converge", status["allowed_commands"])
        blocked = {
            item["command"]: item["reason"]
            for item in status["blocked_commands"]
            if item["command"] in {"change", "converge"}
        }
        self.assertEqual(set(blocked), {"change", "converge"})
        self.assertTrue(all("approvals" in reason for reason in blocked.values()))


if __name__ == "__main__":
    unittest.main()
