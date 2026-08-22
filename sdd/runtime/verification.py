"""Read-only feature verification synthesis from tasks, contracts, and evidence."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .approvals import assert_approval_valid, check_approved_drift
from .execution import execution_context_root, inspect_execution_lock
from .evidence import load_provenanced_evidence
from .io import atomic_write_json, read_json
from .planning import load_feature, task_map
from .rendering import render_artifact
from .traceability import build_trace


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _status_from(values: list[str]) -> str:
    if "BLOCKED" in values:
        return "BLOCKED"
    if "FAIL" in values:
        return "FAIL"
    if "INCOMPLETE" in values or not values:
        return "INCOMPLETE"
    return "PASS"


def _feature_evidence(
    root: Path,
    feature_id: str,
    feature: dict[str, object],
) -> tuple[
    list[dict[str, object]],
    dict[str, list[dict[str, object]]],
    list[dict[str, str]],
]:
    evidence, provenance_issues = load_provenanced_evidence(
        root,
        feature,
        feature_id=feature_id,
    )
    by_task: dict[str, list[dict[str, object]]] = {}
    for item in evidence:
        task_id = item.get("task_id")
        if isinstance(task_id, str):
            by_task.setdefault(task_id, []).append(item)
    return evidence, by_task, provenance_issues


def _refs(value: object, key: str) -> list[str]:
    if not isinstance(value, dict):
        return []
    raw = value.get(key, [])
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return list(dict.fromkeys(item for item in raw if isinstance(item, str)))
    return []


def _record_passes(record: dict[str, object]) -> bool:
    return record.get("exit_code") == 0 and str(record.get("status", "")).upper() == "PASS"


def _task_state_status(task: dict[str, object]) -> str:
    state = str(task.get("status", "PENDING")).upper()
    if state == "DONE":
        return "PASS"
    if state == "FAILED":
        return "FAIL"
    if state == "BLOCKED":
        return "BLOCKED"
    return "INCOMPLETE"


def _verification_issue(
    code: str,
    message: str,
    *,
    status: str,
    path: str,
    related_ids: list[str] | None = None,
) -> dict[str, object]:
    return {
        "code": code,
        "severity": "ERROR" if status in {"FAIL", "BLOCKED"} else "WARNING",
        "message": message,
        "status": status,
        "path": path,
        "related_ids": list(related_ids or []),
    }


def _defined_ids(value: object) -> set[str]:
    identifiers: set[str] = set()
    if isinstance(value, dict):
        identifier = value.get("id")
        if isinstance(identifier, str):
            identifiers.add(identifier)
        for child in value.values():
            identifiers.update(_defined_ids(child))
    elif isinstance(value, list):
        for child in value:
            identifiers.update(_defined_ids(child))
    return identifiers


def _design_contract_index(design: dict[str, object]) -> dict[str, str]:
    result: dict[str, str] = {}
    for section, kind in (
        ("api_contracts", "API"),
        ("event_contracts", "EVENT"),
        ("data_contracts", "DATA"),
    ):
        raw = design.get(section, [])
        if not isinstance(raw, list):
            continue
        for entry in raw:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                result[str(entry["id"])] = kind
    return result


def _assess_task_evidence(
    tasks: dict[str, dict[str, object]],
    evidence: list[dict[str, object]],
) -> tuple[
    dict[str, list[dict[str, object]]],
    list[dict[str, object]],
    dict[str, dict[str, object]],
]:
    """Return DONE-task evidence, issues, and per-task contract results."""

    from .execution import _required_evidence

    eligible: dict[str, list[dict[str, object]]] = {}
    issues: list[dict[str, object]] = []
    invalid_statuses: list[str] = []
    for record in evidence:
        evidence_id = str(record.get("evidence_id", record.get("id", "UNKNOWN")))
        task_id = record.get("task_id")
        if not isinstance(task_id, str) or task_id not in tasks:
            issues.append(
                _verification_issue(
                    "SDD-VERIFY-EVIDENCE-TASK-MISSING",
                    f"Evidence {evidence_id} does not identify a task in this feature.",
                    status="FAIL",
                    path="evidence",
                    related_ids=[evidence_id],
                )
            )
            invalid_statuses.append("FAIL")
            continue
        if str(tasks[task_id].get("status", "PENDING")).upper() != "DONE":
            issues.append(
                _verification_issue(
                    "SDD-VERIFY-EVIDENCE-TASK-NOT-DONE",
                    f"Evidence {evidence_id} belongs to task {task_id}, which is not DONE.",
                    status="FAIL",
                    path="evidence",
                    related_ids=[evidence_id, task_id],
                )
            )
            invalid_statuses.append("FAIL")
            continue
        eligible.setdefault(task_id, []).append(record)

    results: dict[str, dict[str, object]] = {}
    for task_id, task in tasks.items():
        records = eligible.get(task_id, [])
        required_kinds, required_acceptance = _required_evidence(task)
        requirements: list[dict[str, object]] = []
        statuses = [_task_state_status(task)]
        for kind in required_kinds:
            matching = [record for record in records if record.get("kind") == kind]
            if not matching:
                item_status = "INCOMPLETE"
                issues.append(
                    _verification_issue(
                        "SDD-VERIFY-EVIDENCE-KIND-MISSING",
                        f"Task {task_id} is missing required {kind} evidence.",
                        status=item_status,
                        path=f"tasks/{task_id}/verification/required_kinds",
                        related_ids=[task_id],
                    )
                )
            elif any(not _record_passes(record) for record in matching):
                item_status = "FAIL"
                issues.append(
                    _verification_issue(
                        "SDD-VERIFY-EVIDENCE-KIND-FAILED",
                        f"Task {task_id} has failing required {kind} evidence.",
                        status=item_status,
                        path=f"tasks/{task_id}/verification/required_kinds",
                        related_ids=[
                            task_id,
                            *[
                                str(record.get("evidence_id", record.get("id", "")))
                                for record in matching
                            ],
                        ],
                    )
                )
            else:
                item_status = "PASS"
            statuses.append(item_status)
            requirements.append(
                {
                    "kind": kind,
                    "status": item_status,
                    "evidence_ids": [
                        record.get("evidence_id", record.get("id")) for record in matching
                    ],
                }
            )
        for acceptance_id in required_acceptance:
            matching = [
                record
                for record in records
                if record.get("kind") == "acceptance"
                and acceptance_id in _refs(record, "acceptance_criteria_ids")
            ]
            if not matching:
                item_status = "INCOMPLETE"
                issues.append(
                    _verification_issue(
                        "SDD-VERIFY-AC-EVIDENCE-MISSING",
                        f"Task {task_id} has no acceptance evidence for {acceptance_id}.",
                        status=item_status,
                        path=f"tasks/{task_id}/verification/acceptance_criteria_ids",
                        related_ids=[task_id, acceptance_id],
                    )
                )
            elif any(not _record_passes(record) for record in matching):
                item_status = "FAIL"
                issues.append(
                    _verification_issue(
                        "SDD-VERIFY-AC-EVIDENCE-FAILED",
                        f"Task {task_id} has failing acceptance evidence for {acceptance_id}.",
                        status=item_status,
                        path=f"tasks/{task_id}/verification/acceptance_criteria_ids",
                        related_ids=[task_id, acceptance_id],
                    )
                )
            else:
                item_status = "PASS"
            statuses.append(item_status)
            requirements.append(
                {
                    "acceptance_criteria_id": acceptance_id,
                    "status": item_status,
                    "evidence_ids": [
                        record.get("evidence_id", record.get("id")) for record in matching
                    ],
                }
            )
        results[task_id] = {
            "task_id": task_id,
            "status": _status_from(statuses),
            "required": requirements,
            "evidence_ids": [record.get("evidence_id", record.get("id")) for record in records],
        }
    if invalid_statuses:
        results["__invalid_evidence__"] = {
            "task_id": None,
            "status": _status_from(invalid_statuses),
            "required": [],
            "evidence_ids": [],
        }
    return eligible, issues, results


def _coverage_status(
    covered: list[str],
    tasks: dict[str, dict[str, object]],
    task_evidence: dict[str, list[dict[str, object]]],
    task_evidence_results: dict[str, dict[str, object]],
    *,
    evidence_kind: str,
    acceptance_id: str | None = None,
) -> tuple[str, list[dict[str, object]]]:
    if not covered:
        return "INCOMPLETE", []
    statuses = [_task_state_status(tasks[task_id]) for task_id in covered]
    statuses.extend(
        str(task_evidence_results.get(task_id, {}).get("status", "INCOMPLETE"))
        for task_id in covered
    )
    records = [record for task_id in covered for record in task_evidence.get(task_id, [])]
    matching = [record for record in records if record.get("kind") == evidence_kind]
    if acceptance_id is not None:
        matching = [
            record
            for record in matching
            if acceptance_id in _refs(record, "acceptance_criteria_ids")
        ]
    if not matching:
        statuses.append("INCOMPLETE")
    elif any(not _record_passes(record) for record in matching):
        statuses.append("FAIL")
    else:
        statuses.append("PASS")
    return _status_from(statuses), records


def generate_verification(
    project_root: Path | str,
    feature_id: str,
    *,
    persist: bool = True,
    advance_state: bool = True,
) -> dict[str, object]:
    root = Path(project_root).resolve()
    from .changes import (
        active_change_scope,
        assert_change_stage_valid,
        build_change_trace,
        is_change_scope,
        load_change_state,
        transition_change_state,
    )
    from .state import current_state

    if is_change_scope(root):
        root = root.parents[2]
    scope = active_change_scope(root)
    state = str(load_change_state(scope)["state"]) if scope is not None else current_state(root).value
    allowed_states = {"IMPLEMENTING", "VERIFIED"}
    if not persist:
        allowed_states.add("CONVERGED")
    if state not in allowed_states:
        raise RuntimeError(f"Verification is blocked in workflow state {state}")
    if inspect_execution_lock(root):
        raise RuntimeError("Verification is blocked while an execution lock is active")
    for stage in ("model", "spec", "design"):
        assert_approval_valid(root, stage)
        if scope is not None:
            assert_change_stage_valid(root, stage)
    feature = load_feature(root, feature_id)
    tasks = task_map(feature)
    evidence_root = execution_context_root(root)
    evidence, _, provenance_issues = _feature_evidence(
        evidence_root,
        feature_id,
        feature,
    )
    issues: list[dict[str, object]] = []
    task_evidence, evidence_issues, task_evidence_results = _assess_task_evidence(
        tasks, evidence
    )
    issues.extend(evidence_issues)
    for provenance_issue in provenance_issues:
        issues.append(
            _verification_issue(
                provenance_issue["code"],
                provenance_issue["message"],
                status="FAIL",
                path="evidence",
                related_ids=[
                    value
                    for key in ("task_id", "evidence_id")
                    if (value := provenance_issue.get(key))
                ],
            )
        )
    if provenance_issues:
        task_evidence_results["__invalid_provenance__"] = {
            "task_id": None,
            "status": "FAIL",
            "required": [],
            "evidence_ids": [],
        }
    eligible_evidence = [
        record for task_id in tasks for record in task_evidence.get(task_id, [])
    ]

    drift = check_approved_drift(root)
    if drift:
        issues.append(
            {
                "code": "SDD-VERIFY-APPROVAL-DRIFT",
                "severity": "ERROR",
                "message": f"APPROVED ARTIFACT DRIFT: {drift}",
                "status": "BLOCKED",
                "path": ".sdd/approvals.json",
                "related_ids": sorted(drift),
            }
        )

    requirement_results: list[dict[str, object]] = []
    raw_requirements = feature.get("requirement_ids", [])
    requirement_ids = raw_requirements if isinstance(raw_requirements, list) else []
    for requirement_id in requirement_ids:
        covered = [
            task_id
            for task_id, task in tasks.items()
            if requirement_id in (task.get("requirement_ids", []) if isinstance(task.get("requirement_ids"), list) else [])
        ]
        status, related_evidence = _coverage_status(
            covered,
            tasks,
            task_evidence,
            task_evidence_results,
            evidence_kind="test",
        )
        requirement_results.append(
            {
                "id": requirement_id,
                "covered_by": covered,
                "tests": [
                    item["command_display"]
                    for item in related_evidence
                    if item.get("kind") == "test"
                    and isinstance(item.get("command_display"), str)
                ],
                "evidence": [
                    item.get("evidence_id", item.get("id")) for item in related_evidence
                ],
                "status": status,
            }
        )

    acceptance_results: list[dict[str, object]] = []
    raw_acceptance = feature.get("acceptance_criteria_ids", [])
    acceptance_ids = raw_acceptance if isinstance(raw_acceptance, list) else []
    for acceptance_id in acceptance_ids:
        covered = [
            task_id
            for task_id, task in tasks.items()
            if acceptance_id
            in (task.get("acceptance_criteria_ids", []) if isinstance(task.get("acceptance_criteria_ids"), list) else [])
        ]
        status, related_evidence = _coverage_status(
            covered,
            tasks,
            task_evidence,
            task_evidence_results,
            evidence_kind="acceptance",
            acceptance_id=acceptance_id,
        )
        matching_evidence = [
            item
            for item in related_evidence
            if item.get("kind") == "acceptance"
            and acceptance_id in _refs(item, "acceptance_criteria_ids")
        ]
        acceptance_results.append(
            {
                "id": acceptance_id,
                "covered_by": covered,
                "tests": [
                    item["command_display"]
                    for item in matching_evidence
                    if isinstance(item.get("command_display"), str)
                ],
                "evidence": [
                    item.get("evidence_id", item.get("id")) for item in matching_evidence
                ],
                "status": status,
            }
        )

    rule_results: list[dict[str, object]] = []
    raw_rules = feature.get("business_rule_ids", [])
    rule_ids = raw_rules if isinstance(raw_rules, list) else []
    for rule_id in rule_ids:
        explicit = [
            task_id
            for task_id, task in tasks.items()
            if rule_id in _refs(task, "business_rule_ids")
        ]
        # A feature-level rule applies to the whole feature when the task
        # schema does not repeat business_rule_ids on every implementation task.
        covered = explicit or list(tasks)
        status, related_evidence = _coverage_status(
            covered,
            tasks,
            task_evidence,
            task_evidence_results,
            evidence_kind="test",
        )
        rule_results.append(
            {
                "id": rule_id,
                "covered_by": covered,
                "tests": [
                    item["command_display"]
                    for item in related_evidence
                    if item.get("kind") == "test"
                    and isinstance(item.get("command_display"), str)
                ],
                "evidence": [
                    item.get("evidence_id", item.get("id")) for item in related_evidence
                ],
                "status": status,
            }
        )

    if scope is not None:
        from .changes import effective_change_artifact

        design = effective_change_artifact(root, "design")
    else:
        design_path = root / ".sdd" / "artifacts" / "technical-design.json"
        design = read_json(design_path) if design_path.exists() else {}
    design_ids = _defined_ids(design)
    architecture_refs = list(dict.fromkeys([
        *_refs(feature, "design_refs"),
        *[
            reference
            for task in tasks.values()
            for reference in _refs(task, "design_refs")
        ],
    ]))
    missing_architecture = sorted(set(architecture_refs) - design_ids)
    for reference in missing_architecture:
        issues.append(
            _verification_issue(
                "SDD-VERIFY-ARCHITECTURE-DRIFT",
                f"Design reference {reference} does not exist in the approved effective design.",
                status="FAIL",
                path="design_refs",
                related_ids=[feature_id, reference],
            )
        )

    contract_index = _design_contract_index(design)
    contract_results: list[dict[str, object]] = []
    raw_contracts = feature.get("contracts", [])
    for offset, contract in enumerate(raw_contracts if isinstance(raw_contracts, list) else []):
        if isinstance(contract, str):
            contract_id = contract
            design_ref = contract
            expected_kind = None
        elif isinstance(contract, dict):
            contract_id = str(contract.get("id", contract.get("design_ref", f"contract-{offset}")))
            design_ref = str(contract.get("design_ref", contract.get("id", "")))
            expected_kind = contract.get("kind") if isinstance(contract.get("kind"), str) else None
        else:
            contract_id = f"contract-{offset}"
            design_ref = ""
            expected_kind = None
        actual_kind = contract_index.get(design_ref)
        contract_status = "PASS"
        if actual_kind is None or (expected_kind is not None and expected_kind != actual_kind):
            contract_status = "FAIL"
            issues.append(
                _verification_issue(
                    "SDD-VERIFY-CONTRACT-DRIFT",
                    f"Feature contract {contract_id} does not match an effective design contract.",
                    status=contract_status,
                    path=f"contracts/{offset}",
                    related_ids=[feature_id, contract_id, design_ref],
                )
            )
        contract_results.append(
            {
                "id": contract_id,
                "design_ref": design_ref,
                "expected_kind": expected_kind,
                "actual_kind": actual_kind,
                "status": contract_status,
            }
        )

    # Verification derives a graph from the current facts, but must not replace
    # the explicitly-built trace artifact as a side effect.
    graph = (
        build_change_trace(root, persist=False)
        if scope is not None
        else build_trace(root, persist=False)
    )
    checks = [
        {
            "name": "task_completion",
            "label": "Task Completion",
            "status": "PASS"
            if tasks and all(str(task.get("status", "PENDING")).upper() == "DONE" for task in tasks.values())
            else "INCOMPLETE",
        },
        {
            "name": "requirement_coverage",
            "label": "Requirement Coverage",
            "status": _status_from([str(item["status"]) for item in requirement_results]),
        },
        {
            "name": "rule_coverage",
            "label": "Rule Coverage",
            "status": (
                _status_from([str(item["status"]) for item in rule_results])
                if rule_results
                else "PASS"
            ),
        },
        {
            "name": "acceptance_coverage",
            "label": "Acceptance Coverage",
            "status": _status_from([str(item["status"]) for item in acceptance_results]),
        },
        {
            "name": "architecture_compliance",
            "label": "Architecture Compliance",
            "status": "FAIL" if missing_architecture else "PASS",
        },
        {
            "name": "contract_compliance",
            "label": "Contract Compliance",
            "status": (
                _status_from([str(item["status"]) for item in contract_results])
                if contract_results
                else "PASS"
            ),
        },
        {
            "name": "test_evidence",
            "label": "Test Evidence",
            "status": _status_from(
                [str(item.get("status", "INCOMPLETE")) for item in task_evidence_results.values()]
            ),
        },
        {
            "name": "trace_integrity",
            "label": "Trace Integrity",
            "status": str(graph.get("status", "INCOMPLETE")),
        },
        {
            "name": "approved_baseline",
            "label": "Approved Baseline",
            "status": "BLOCKED" if drift else "PASS",
        },
    ]
    status = _status_from([str(item["status"]) for item in checks])
    report: dict[str, object] = {
        "metadata": {
            "artifact_id": f"VERIFICATION-{feature_id}",
            "version": "1.0.0",
            "created_at": _utc_now(),
            "generated_at": _utc_now(),
            "generated_by": "sdd-harness",
        },
        "feature_id": feature_id,
        "status": status,
        "requirements": requirement_results,
        "rules": rule_results,
        "acceptance_criteria": acceptance_results,
        "requirement_coverage": [
            {
                "requirement_id": item["id"],
                "covered_by": item["covered_by"],
                "tests": item["tests"],
                "evidence_ids": item["evidence"],
                "status": item["status"],
            }
            for item in requirement_results
        ],
        "acceptance_coverage": [
            {
                "acceptance_criteria_id": item["id"],
                "covered_by": item["covered_by"],
                "tests": item["tests"],
                "evidence_ids": item["evidence"],
                "status": item["status"],
            }
            for item in acceptance_results
        ],
        "rule_coverage": [
            {
                "business_rule_id": item["id"],
                "covered_by": item["covered_by"],
                "tests": item["tests"],
                "evidence_ids": item["evidence"],
                "status": item["status"],
            }
            for item in rule_results
        ],
        "architecture_compliance": {
            "status": "FAIL" if missing_architecture else "PASS",
            "referenced_design_ids": architecture_refs,
            "missing_design_ids": missing_architecture,
        },
        "contract_compliance": contract_results,
        "task_evidence": list(task_evidence_results.values()),
        "checks": checks,
        "evidence_ids": [item.get("evidence_id") for item in eligible_evidence],
        "evidence": [
            {
                "id": item.get("evidence_id"),
                "kind": str(item.get("kind", "other")).upper().replace("-", "_"),
                "command": item.get("command", []),
                "started_at": item.get("started_at"),
                "ended_at": item.get("ended_at"),
                "exit_code": item.get("exit_code"),
                "stdout_summary": item.get("stdout_summary", ""),
                "stderr_summary": item.get("stderr_summary", ""),
                **({"log_path": item["stdout_log"]} if isinstance(item.get("stdout_log"), str) else {}),
            }
            for item in eligible_evidence
        ],
        "issues": issues + [
            {
                "code": "SDD-VERIFY-CHECK",
                "severity": "ERROR" if item["status"] in {"FAIL", "BLOCKED"} else "WARNING",
                "message": f"{item['name']} is {item['status']}",
                "status": item["status"],
                "path": f"checks/{item['name']}",
                "related_ids": [],
            }
            for item in checks
            if item["status"] != "PASS"
        ],
    }
    # The pure validator is the transition authority.  It receives the
    # computed four-state result plus the raw feature, evidence, design, and
    # trace facts and independently evaluates their consistency.
    from sdd.validators import validate_verification

    validation = validate_verification(
        report,
        feature,
        eligible_evidence,
        graph,
        context={"design": design},
    )
    report["status"] = validation.status.value
    report["validation"] = validation.to_dict()
    from .io import resolve_within

    if persist:
        report_path = (
            resolve_within(scope, Path("verification") / f"{feature_id}.json")
            if scope is not None
            else resolve_within(root, Path(".sdd") / "verification" / f"{feature_id}.json")
        )
        atomic_write_json(report_path, report)
        if scope is None:
            render_artifact(root, "verification", feature_id)

    if advance_state and validation.ok and _all_planned_features_verified(root, scope, graph, design):
        from .state import transition_state

        if scope is not None and str(load_change_state(scope)["state"]) == "IMPLEMENTING":
            transition_change_state(scope, "VERIFIED", reason="All change features verified")
        elif scope is None and current_state(root).value == "IMPLEMENTING":
            transition_state(root, "VERIFIED", reason="All planned features verified")
    return report


def _all_planned_features_verified(
    root: Path,
    scope: Path | None = None,
    trace: dict[str, object] | None = None,
    design: dict[str, object] | None = None,
) -> bool:
    if scope is not None:
        from .changes import effective_change_artifact

        plan = effective_change_artifact(root, "plan", require_local=True)
    else:
        plan_path = root / ".sdd" / "artifacts" / "system-plan.json"
        if not plan_path.exists():
            return False
        plan = read_json(plan_path)
    features = plan.get("features", [])
    if not isinstance(features, list) or not features:
        return False
    from sdd.validators import validate_verification

    from .planning import effective_feature_paths

    feature_sources = effective_feature_paths(root)
    for entry in features:
        if not isinstance(entry, dict):
            return False
        feature_id = entry.get("feature_id", entry.get("id"))
        if not isinstance(feature_id, str):
            return False
        feature_source = feature_sources.get(feature_id)
        if feature_source is None:
            return False
        is_local = scope is not None and feature_source.resolve().is_relative_to(scope.resolve())
        report_root = scope if is_local and scope is not None else root
        report_path = (
            report_root / "verification" / f"{feature_id}.json"
            if is_local and scope is not None
            else report_root / ".sdd" / "verification" / f"{feature_id}.json"
        )
        if not report_path.exists():
            return False
        feature = read_json(feature_source)
        report = read_json(report_path)
        evidence_root = scope if is_local and scope is not None else root
        validation = validate_verification(
            report,
            feature,
            load_provenanced_evidence(
                evidence_root,
                feature,
                feature_id=feature_id,
            )[0],
            trace,
            context={"design": design or {}},
        )
        if not validation.ok:
            return False
    return True
