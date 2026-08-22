"""System-level reverse trace and drift report; never mutates source facts."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Mapping

from sdd.errors import BlockedError

from .approvals import approval_status
from .evidence import load_provenanced_evidence
from .execution import inspect_execution_lock
from .io import atomic_write_json, read_json, resolve_within
from .rendering import render_artifact
from .traceability import build_trace


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _status_from(values: list[str]) -> str:
    normalized = [value.upper() for value in values]
    if "BLOCKED" in normalized:
        return "BLOCKED"
    if "FAIL" in normalized:
        return "FAIL"
    if "INCOMPLETE" in normalized or not normalized:
        return "INCOMPLETE"
    return "PASS"


def _issue(
    code: str,
    message: str,
    *,
    status: str,
    path: str = "",
    artifact_id: str | None = None,
    related_ids: list[str] | None = None,
) -> dict[str, object]:
    issue: dict[str, object] = {
        "code": code,
        "severity": "ERROR" if status in {"FAIL", "BLOCKED"} else "WARNING",
        "status": status,
        "blocking": status == "BLOCKED",
        "path": path,
        "message": message,
        "related_ids": list(related_ids or []),
    }
    if artifact_id is not None:
        issue["artifact_id"] = artifact_id
    return issue


def _items(value: object) -> list[object]:
    if isinstance(value, list):
        return value
    if isinstance(value, Mapping):
        result: list[object] = []
        for key, item in value.items():
            if isinstance(item, Mapping) and "id" not in item:
                result.append({"id": str(key), **item})
            else:
                result.append(item)
        return result
    return []


def _ids(document: Mapping[str, object], collection: str) -> set[str]:
    result: set[str] = set()
    for item in _items(document.get(collection)):
        if isinstance(item, Mapping):
            identifier = item.get("id", item.get("feature_id"))
            if isinstance(identifier, str):
                result.add(identifier)
    return result


def _defined_ids(value: object) -> set[str]:
    result: set[str] = set()
    if isinstance(value, Mapping):
        identifier = value.get("id")
        if isinstance(identifier, str):
            result.add(identifier)
        feature_id = value.get("feature_id")
        if isinstance(feature_id, str):
            result.add(feature_id)
        for child in value.values():
            result.update(_defined_ids(child))
    elif isinstance(value, list):
        for child in value:
            result.update(_defined_ids(child))
    return result


def _collect_refs(value: object) -> set[str]:
    result: set[str] = set()
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key.endswith("_id") or key.endswith("_ids") or key.endswith("_refs") or key in {
                "sources",
                "references",
                "covered_by",
            }:
                if isinstance(child, str):
                    result.add(child)
                elif isinstance(child, list):
                    for item in child:
                        if isinstance(item, str):
                            result.add(item)
                        elif isinstance(item, Mapping):
                            candidate = item.get("id", item.get("ref"))
                            if isinstance(candidate, str):
                                result.add(candidate)
            result.update(_collect_refs(child))
    elif isinstance(value, list):
        for child in value:
            result.update(_collect_refs(child))
    return result


def _refs(value: Mapping[str, object], *keys: str) -> set[str]:
    result: set[str] = set()
    for key in keys:
        raw = value.get(key)
        if isinstance(raw, str):
            result.add(raw)
        elif isinstance(raw, list):
            result.update(item for item in raw if isinstance(item, str))
    return result


def _design_records(design: Mapping[str, object]) -> Iterator[tuple[str, Mapping[str, object]]]:
    for section in (
        "services",
        "entities",
        "value_objects",
        "entity_relations",
        "responsibility_allocations",
        "orm",
        "api_contracts",
        "event_contracts",
        "data_contracts",
        "adrs",
    ):
        for item in _items(design.get(section)):
            if isinstance(item, Mapping) and isinstance(item.get("id"), str):
                yield section, item
    for section in ("system_architecture", "application_architecture"):
        architecture = design.get(section)
        if not isinstance(architecture, Mapping):
            continue
        for item in _items(architecture.get("decisions")):
            if isinstance(item, Mapping) and isinstance(item.get("id"), str):
                yield f"{section}/decisions", item


def _contract_index(design: Mapping[str, object]) -> dict[str, str]:
    result: dict[str, str] = {}
    for section, kind in (
        ("api_contracts", "API"),
        ("event_contracts", "EVENT"),
        ("data_contracts", "DATA"),
    ):
        for item in _items(design.get(section)):
            if isinstance(item, Mapping) and isinstance(item.get("id"), str):
                result[str(item["id"])] = kind
    return result


def _feature_id(feature: Mapping[str, object]) -> str:
    value = feature.get("feature_id", feature.get("id", ""))
    return str(value) if isinstance(value, str) else ""


def _tasks(feature: Mapping[str, object]) -> list[Mapping[str, object]]:
    return [item for item in _items(feature.get("tasks")) if isinstance(item, Mapping)]


def _coverage_entry(
    report: Mapping[str, object], acceptance_id: str
) -> Mapping[str, object] | None:
    raw = report.get("acceptance_coverage", report.get("acceptance_criteria", []))
    for entry in _items(raw):
        if not isinstance(entry, Mapping):
            continue
        identifier = entry.get("acceptance_criteria_id", entry.get("id"))
        if identifier == acceptance_id:
            return entry
    return None


def _evidence_passes(record: Mapping[str, object]) -> bool:
    status = str(record.get("status", "")).upper()
    return record.get("exit_code") == 0 and status in {"", "PASS"}


def _check_status(issues: list[dict[str, object]], *prefixes: str) -> str:
    statuses = [
        str(issue.get("status", "FAIL"))
        for issue in issues
        if any(str(issue.get("code", "")).startswith(prefix) for prefix in prefixes)
    ]
    return _status_from(statuses) if statuses else "PASS"


def generate_convergence(
    project_root: Path | str,
    *,
    persist: bool = True,
    advance_state: bool = True,
) -> dict[str, object]:
    root = Path(project_root).resolve()
    from .changes import (
        active_change_scope,
        assert_change_stage_valid,
        build_change_trace,
        effective_change_artifact,
        is_change_scope,
        load_change_state,
        transition_change_state,
    )
    from .planning import effective_feature_paths
    from .state import current_state

    if is_change_scope(root):
        root = root.parents[2]
    scope = active_change_scope(root)
    state = str(load_change_state(scope)["state"]) if scope is not None else current_state(root).value
    if state not in {"VERIFIED", "CONVERGED"}:
        raise RuntimeError(f"Convergence is blocked in workflow state {state}")
    if inspect_execution_lock(root):
        raise RuntimeError("Convergence is blocked while an execution lock is active")

    # Missing approval is a hard gate. Drift is reported as a convergence fact.
    baseline_approval_status: dict[str, dict[str, object]] = {}
    for stage in ("model", "spec", "design"):
        stage_status = approval_status(root, stage)
        if not stage_status.get("approved"):
            raise BlockedError(
                f"Artifact has not been approved: {stage}",
                code="SDD-APPROVAL-MISSING",
            )
        baseline_approval_status[stage] = stage_status
        if scope is not None:
            assert_change_stage_valid(root, stage)

    issues: list[dict[str, object]] = []
    if scope is not None:
        effective = {
            kind: effective_change_artifact(root, kind)
            for kind in ("model", "spec", "design", "plan")
        }
        model = effective["model"]
        spec = effective["spec"]
        design = effective["design"]
        plan = effective["plan"]
    else:
        paths = {
            "model": root / ".sdd" / "artifacts" / "business-model.json",
            "spec": root / ".sdd" / "artifacts" / "system-spec.json",
            "design": root / ".sdd" / "artifacts" / "technical-design.json",
            "plan": root / ".sdd" / "artifacts" / "system-plan.json",
        }
        documents: dict[str, dict[str, object]] = {}
        for kind, path in paths.items():
            if path.exists():
                documents[kind] = read_json(path)
            else:
                documents[kind] = {}
                issues.append(
                    _issue(
                        "SDD-CONVERGE-ARTIFACT-MISSING",
                        f"Required canonical {kind} artifact is missing.",
                        status="INCOMPLETE",
                        path=path.relative_to(root).as_posix(),
                    )
                )
        model = documents["model"]
        spec = documents["spec"]
        design = documents["design"]
        plan = documents["plan"]

    for stage, stage_status in baseline_approval_status.items():
        if stage_status.get("drift"):
            issues.append(
                _issue(
                    "SDD-CONVERGE-APPROVAL-DRIFT",
                    f"Approved {stage} artifact has drifted.",
                    status="BLOCKED",
                    path=".sdd/approvals.json",
                    artifact_id=stage,
                    related_ids=[stage],
                )
            )

    graph = (
        build_change_trace(root, persist=False)
        if scope is not None
        else build_trace(root, persist=False)
    )
    for broken in _items(graph.get("broken_references")):
        artifact = str(broken.get("artifact", "")) if isinstance(broken, Mapping) else ""
        related = []
        if isinstance(broken, Mapping):
            related = [
                str(value)
                for value in (broken.get("source"), broken.get("reference"))
                if isinstance(value, str)
            ]
        issues.append(
            _issue(
                "SDD-CONVERGE-BROKEN-TRACE",
                f"Broken trace: {broken}",
                status="FAIL",
                path=artifact,
                related_ids=related,
            )
        )
    for duplicate in _items(graph.get("duplicate_ids")):
        identifier = (
            str(duplicate.get("id", "")) if isinstance(duplicate, Mapping) else str(duplicate)
        )
        issues.append(
            _issue(
                "SDD-CONVERGE-BROKEN-TRACE",
                f"Duplicate trace identity: {identifier}",
                status="FAIL",
                path="trace/duplicate_ids",
                artifact_id=identifier or None,
            )
        )

    requirement_ids = _ids(spec, "requirements")
    acceptance_ids = _ids(spec, "acceptance_criteria")
    rule_ids = _ids(model, "rules")
    design_ids = _defined_ids(design)
    design_refs = _collect_refs(design)
    upstream_ids = _defined_ids(model) | _defined_ids(spec)

    feature_sources = effective_feature_paths(root)
    planned_feature_ids = {
        str(entry.get("feature_id", entry.get("id")))
        for entry in _items(plan.get("features"))
        if isinstance(entry, Mapping)
        and isinstance(entry.get("feature_id", entry.get("id")), str)
    }
    selected_feature_ids = planned_feature_ids or set(feature_sources)
    feature_documents: list[dict[str, object]] = []
    selected_sources: dict[str, Path] = {}
    for feature_id in sorted(selected_feature_ids):
        source = feature_sources.get(feature_id)
        if source is None or not source.exists():
            issues.append(
                _issue(
                    "SDD-CONVERGE-FEATURE-MISSING",
                    f"Planned feature {feature_id} has no canonical feature artifact.",
                    status="INCOMPLETE",
                    path="features",
                    artifact_id=feature_id,
                )
            )
            continue
        document = read_json(source)
        feature_documents.append(document)
        selected_sources[feature_id] = source

    feature_requirement_refs: set[str] = set()
    task_acceptance_refs: set[str] = set()
    downstream_rule_refs = _collect_refs(spec) | _collect_refs(design) | _collect_refs(plan)
    task_business_sources: dict[str, set[str]] = {}
    contract_index = _contract_index(design)
    acceptance_tests: set[str] = set()
    acceptance_evidence: set[str] = set()

    from sdd.validators import validate_verification

    verification_results: dict[str, dict[str, object]] = {}
    for feature in feature_documents:
        feature_id = _feature_id(feature)
        feature_requirement_refs.update(_refs(feature, "requirement_ids"))
        downstream_rule_refs.update(_refs(feature, "business_rule_ids"))
        downstream_rule_refs.update(_collect_refs(feature))

        for task in _tasks(feature):
            task_id = task.get("id", task.get("task_id"))
            if not isinstance(task_id, str):
                continue
            sources = _refs(
                task,
                "requirement_ids",
                "acceptance_criteria_ids",
                "business_rule_ids",
                "source_ids",
                "source_refs",
            ) & upstream_ids
            task_business_sources[task_id] = sources
            task_acceptance_refs.update(_refs(task, "acceptance_criteria_ids"))
            if not sources:
                issues.append(
                    _issue(
                        "SDD-CONVERGE-TASK-NO-SOURCE",
                        f"Implementation task {task_id} has no business source.",
                        status="INCOMPLETE",
                        path=f"features/{feature_id}/tasks",
                        artifact_id=task_id,
                        related_ids=[feature_id],
                    )
                )

        architecture_refs = _refs(feature, "design_refs")
        for task in _tasks(feature):
            architecture_refs.update(_refs(task, "design_refs"))
        for reference in sorted(architecture_refs - design_ids):
            issues.append(
                _issue(
                    "SDD-CONVERGE-ARCHITECTURE-DRIFT",
                    f"Feature {feature_id} references missing design element {reference}.",
                    status="FAIL",
                    path=f"features/{feature_id}/design_refs",
                    artifact_id=reference,
                    related_ids=[feature_id],
                )
            )

        for offset, contract in enumerate(_items(feature.get("contracts"))):
            if isinstance(contract, str):
                reference = contract
                expected_kind = None
            elif isinstance(contract, Mapping):
                reference = str(contract.get("design_ref", contract.get("id", "")))
                expected_kind = (
                    str(contract.get("kind")).upper()
                    if isinstance(contract.get("kind"), str)
                    else None
                )
            else:
                reference = ""
                expected_kind = None
            actual_kind = contract_index.get(reference)
            if actual_kind is None or (
                expected_kind is not None and expected_kind != actual_kind
            ):
                issues.append(
                    _issue(
                        "SDD-CONVERGE-CONTRACT-DRIFT",
                        f"Feature {feature_id} contract {reference or offset} does not match design.",
                        status="FAIL",
                        path=f"features/{feature_id}/contracts/{offset}",
                        artifact_id=reference or None,
                        related_ids=[feature_id],
                    )
                )

        for test in _items(feature.get("tests")):
            if isinstance(test, Mapping):
                acceptance_tests.update(_refs(test, "acceptance_criteria_ids"))

        source = selected_sources[feature_id]
        is_local = scope is not None and source.resolve().is_relative_to(scope.resolve())
        report_path = (
            scope / "verification" / f"{feature_id}.json"
            if is_local and scope is not None
            else root / ".sdd" / "verification" / f"{feature_id}.json"
        )
        evidence_root = scope if is_local and scope is not None else root
        raw_evidence, provenance_issues = load_provenanced_evidence(
            evidence_root,
            feature,
            feature_id=feature_id,
        )
        for provenance_issue in provenance_issues:
            issues.append(
                _issue(
                    provenance_issue["code"],
                    provenance_issue["message"],
                    status="FAIL",
                    path="evidence",
                    artifact_id=provenance_issue.get("evidence_id"),
                    related_ids=[
                        value
                        for key in ("task_id", "evidence_id")
                        if (value := provenance_issue.get(key))
                    ],
                )
            )
        if not report_path.exists():
            issues.append(
                _issue(
                    "SDD-CONVERGE-VERIFY-NOT-PASS",
                    f"Feature {feature_id} has no verification report.",
                    status="INCOMPLETE",
                    path=report_path.as_posix(),
                    artifact_id=feature_id,
                )
            )
            continue
        verification = read_json(report_path)
        validation = validate_verification(
            verification,
            feature,
            raw_evidence,
            graph,
            context={"design": design},
        )
        verification_results[feature_id] = validation.to_dict()
        if not validation.ok:
            result_status = validation.status.value
            issues.append(
                _issue(
                    "SDD-CONVERGE-VERIFY-NOT-PASS",
                    f"Feature {feature_id} verification facts validate as {result_status}.",
                    status=(
                        "BLOCKED"
                        if result_status == "BLOCKED"
                        else "FAIL"
                        if result_status == "FAIL"
                        else "INCOMPLETE"
                    ),
                    path=report_path.as_posix(),
                    artifact_id=feature_id,
                )
            )
            continue
        for acceptance_id in acceptance_ids:
            coverage = _coverage_entry(verification, acceptance_id)
            if coverage is not None:
                if _refs(coverage, "tests", "test_ids"):
                    acceptance_tests.add(acceptance_id)
                evidence_ids = _refs(coverage, "evidence_ids", "evidence")
                matching = [
                    record
                    for record in raw_evidence
                    if str(record.get("evidence_id", record.get("id", ""))) in evidence_ids
                    and str(record.get("kind", "")).lower() == "acceptance"
                    and acceptance_id in _refs(record, "acceptance_criteria_ids")
                    and _evidence_passes(record)
                ]
                if matching:
                    acceptance_evidence.add(acceptance_id)

    for requirement_id in sorted(requirement_ids - design_refs):
        issues.append(
            _issue(
                "SDD-CONVERGE-REQ-NO-DESIGN",
                "Specification requirement has no design trace.",
                status="INCOMPLETE",
                artifact_id=requirement_id,
                related_ids=[requirement_id],
            )
        )
    for requirement_id in sorted(requirement_ids - feature_requirement_refs):
        issues.append(
            _issue(
                "SDD-CONVERGE-REQ-NO-FEATURE",
                "Requirement has no feature coverage.",
                status="INCOMPLETE",
                artifact_id=requirement_id,
                related_ids=[requirement_id],
            )
        )
    for acceptance_id in sorted(acceptance_ids - task_acceptance_refs):
        issues.append(
            _issue(
                "SDD-CONVERGE-AC-NO-TASK",
                "Acceptance criterion has no implementation task.",
                status="INCOMPLETE",
                artifact_id=acceptance_id,
                related_ids=[acceptance_id],
            )
        )
    for rule_id in sorted(rule_ids - downstream_rule_refs):
        issues.append(
            _issue(
                "SDD-CONVERGE-RULE-NO-FEATURE",
                "Business rule has no downstream specification, design, feature, or test coverage.",
                status="INCOMPLETE",
                artifact_id=rule_id,
                related_ids=[rule_id],
            )
        )

    for section, record in _design_records(design):
        identifier = str(record["id"])
        sources = _refs(
            record,
            "source_ids",
            "source_refs",
            "sources",
            "requirement_ids",
            "business_rule_ids",
        )
        if not sources:
            issues.append(
                _issue(
                    "SDD-CONVERGE-DESIGN-NO-BUSINESS-SOURCE",
                    f"Design element {identifier} has no business source.",
                    status="FAIL",
                    path=f"technical-design/{section}",
                    artifact_id=identifier,
                )
            )
        elif not sources & upstream_ids:
            issues.append(
                _issue(
                    "SDD-CONVERGE-DESIGN-SOURCE-MISSING",
                    f"Design element {identifier} has no resolvable business source.",
                    status="FAIL",
                    path=f"technical-design/{section}",
                    artifact_id=identifier,
                    related_ids=sorted(sources),
                )
            )

    adr_ids = _ids(design, "adrs")
    for section in ("system_architecture", "application_architecture"):
        architecture = design.get(section)
        if not isinstance(architecture, Mapping):
            continue
        for decision in _items(architecture.get("decisions")):
            if not isinstance(decision, Mapping) or not isinstance(decision.get("id"), str):
                continue
            decision_id = str(decision["id"])
            recorded = _refs(decision, "adr_ids")
            if not recorded or recorded - adr_ids:
                issues.append(
                    _issue(
                        "SDD-CONVERGE-ADR-MISSING",
                        f"Architecture decision {decision_id} has no complete ADR record.",
                        status="INCOMPLETE",
                        path=f"technical-design/{section}/decisions",
                        artifact_id=decision_id,
                        related_ids=sorted(recorded - adr_ids),
                    )
                )

    nodes = {
        str(node.get("id")): node
        for node in _items(graph.get("nodes"))
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }
    reverse: dict[str, set[str]] = {}
    for edge in _items(graph.get("edges")):
        if not isinstance(edge, Mapping):
            continue
        source = edge.get("from")
        target = edge.get("to")
        if isinstance(source, str) and isinstance(target, str):
            reverse.setdefault(target, set()).add(source)
    sourced_tasks = {task_id for task_id, sources in task_business_sources.items() if sources}
    for code_id, node in nodes.items():
        if str(node.get("type", "")).upper() != "CODE":
            continue
        queue = list(reverse.get(code_id, set()))
        seen = {code_id}
        has_business_source = False
        while queue:
            current = queue.pop(0)
            if current in seen:
                continue
            seen.add(current)
            if current in sourced_tasks:
                has_business_source = True
                break
            queue.extend(sorted(reverse.get(current, set()) - seen))
        if not has_business_source:
            issues.append(
                _issue(
                    "SDD-CONVERGE-CODE-NO-TASK",
                    f"Code node {code_id} has no trace to a business-sourced task.",
                    status="INCOMPLETE",
                    path=str(node.get("source", "")),
                    artifact_id=code_id,
                )
            )

    for acceptance_id in sorted(acceptance_ids - acceptance_tests):
        issues.append(
            _issue(
                "SDD-CONVERGE-AC-NO-TEST",
                "Acceptance criterion has no deterministic test coverage.",
                status="INCOMPLETE",
                artifact_id=acceptance_id,
                related_ids=[acceptance_id],
            )
        )
    for acceptance_id in sorted(acceptance_ids - acceptance_evidence):
        issues.append(
            _issue(
                "SDD-CONVERGE-AC-NO-EVIDENCE",
                "Acceptance criterion has no passing persisted evidence.",
                status="INCOMPLETE",
                artifact_id=acceptance_id,
                related_ids=[acceptance_id],
            )
        )

    checks = [
        {"name": "approved_artifact_drift", "label": "Approved Artifact Drift", "status": _check_status(issues, "SDD-CONVERGE-APPROVAL-")},
        {"name": "trace_integrity", "label": "Broken Trace", "status": _check_status(issues, "SDD-CONVERGE-BROKEN-TRACE")},
        {"name": "requirement_design_coverage", "label": "Specification to Design Coverage", "status": _check_status(issues, "SDD-CONVERGE-REQ-NO-DESIGN")},
        {"name": "requirement_feature_coverage", "label": "Requirement to Feature Coverage", "status": _check_status(issues, "SDD-CONVERGE-REQ-NO-FEATURE", "SDD-CONVERGE-FEATURE-MISSING")},
        {"name": "acceptance_task_coverage", "label": "Acceptance to Task Coverage", "status": _check_status(issues, "SDD-CONVERGE-AC-NO-TASK")},
        {"name": "rule_coverage", "label": "Rule Coverage", "status": _check_status(issues, "SDD-CONVERGE-RULE-")},
        {"name": "business_source_integrity", "label": "Code and Task Business Sources", "status": _check_status(issues, "SDD-CONVERGE-DESIGN-NO-", "SDD-CONVERGE-DESIGN-SOURCE-", "SDD-CONVERGE-TASK-NO-", "SDD-CONVERGE-CODE-NO-")},
        {"name": "architecture_compliance", "label": "Architecture Drift", "status": _check_status(issues, "SDD-CONVERGE-ARCHITECTURE-")},
        {"name": "contract_compliance", "label": "Contract Drift", "status": _check_status(issues, "SDD-CONVERGE-CONTRACT-")},
        {"name": "adr_integrity", "label": "ADR Recording", "status": _check_status(issues, "SDD-CONVERGE-ADR-")},
        {"name": "acceptance_test_evidence", "label": "Acceptance Test and Evidence", "status": _check_status(issues, "SDD-CONVERGE-AC-NO-TEST", "SDD-CONVERGE-AC-NO-EVIDENCE")},
        {"name": "verification_integrity", "label": "Revalidated Verification", "status": _check_status(issues, "SDD-CONVERGE-VERIFY-")},
    ]
    computed_status = _status_from([str(check["status"]) for check in checks])
    report: dict[str, object] = {
        "metadata": {
            "artifact_id": "CONVERGENCE-REPORT",
            "version": "1.0.0",
            "generated_at": _utc_now(),
            "generated_by": "sdd-harness",
        },
        "status": computed_status,
        "checks": checks,
        "issues": issues,
        "verification_results": verification_results,
        "metrics": {
            "rules": len(rule_ids),
            "requirements": len(requirement_ids),
            "acceptance_criteria": len(acceptance_ids),
            "features": len(feature_documents),
            "trace_nodes": len(_items(graph.get("nodes"))),
            "trace_edges": len(_items(graph.get("edges"))),
        },
        "human_decisions_required": [
            "For every disagreement, a human decides whether the source artifact or implementation changes."
        ]
        if issues
        else [],
    }

    from sdd.validators import validate_convergence

    validation = validate_convergence(
        report,
        {
            "model": model,
            "spec": spec,
            "design": design,
            "plan": plan,
            "trace": graph,
            "approved_hash_status": {
                stage: not bool(value.get("drift"))
                for stage, value in baseline_approval_status.items()
            },
        },
    )
    report["status"] = validation.status.value
    report["validation"] = validation.to_dict()

    if persist:
        report_path = (
            resolve_within(scope, "convergence/report.json")
            if scope is not None
            else resolve_within(root, ".sdd/convergence/report.json")
        )
        atomic_write_json(report_path, report)
        if scope is None:
            render_artifact(root, "convergence")
    if advance_state and validation.ok:
        from .state import transition_state

        if scope is not None and str(load_change_state(scope)["state"]) == "VERIFIED":
            transition_change_state(scope, "CONVERGED", reason="Change convergence report passed")
        elif scope is None and current_state(root).value == "VERIFIED":
            transition_state(root, "CONVERGED", reason="Convergence report passed")
    return report
