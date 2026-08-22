"""Verification-report, evidence, and trace-integrity validation."""

from __future__ import annotations

from typing import Any, Mapping

from .common import (
    ValidationBuilder,
    ValidationResult,
    all_defined_ids,
    flatten_refs,
    get_refs,
    item_id,
    items,
    merge_context,
)


VERIFICATION_STATUSES = {"PASS", "FAIL", "BLOCKED", "INCOMPLETE"}


def validate_verification(
    report: Mapping[str, Any],
    feature: Mapping[str, Any] | None = None,
    evidence: Any = None,
    trace: Mapping[str, Any] | None = None,
    context: Mapping[str, Any] | None = None,
) -> ValidationResult:
    builder = ValidationBuilder()
    if not isinstance(report, Mapping):
        builder.error(
            "SDD-VERIFY-TYPE", "Verification report must be a JSON object.", path="/"
        )
        return builder.result()

    ctx = merge_context(context, feature=feature, trace=trace)
    feature = feature or ctx.get("feature")
    trace = trace or ctx.get("trace") or ctx.get("traceability")
    if evidence is None:
        evidence = ctx.get("evidence")
    if evidence is None and isinstance(report.get("evidence"), (list, tuple, Mapping)):
        evidence = report.get("evidence")
    feature = feature if isinstance(feature, Mapping) else None
    trace = trace if isinstance(trace, Mapping) else None

    report_status = str(report.get("status", "INCOMPLETE")).upper()
    if report_status not in VERIFICATION_STATUSES:
        builder.error(
            "SDD-VERIFY-STATUS",
            f"Invalid verification status '{report_status}'.",
            path="/status",
        )
    elif report_status == "BLOCKED":
        builder.blocked(
            "SDD-VERIFY-REPORTED-BLOCKED",
            "Verification report declares a blocked result.",
            path="/status",
        )
    elif report_status == "INCOMPLETE":
        builder.incomplete(
            "SDD-VERIFY-REPORTED-INCOMPLETE",
            "Verification report declares an incomplete result.",
            path="/status",
        )
    elif report_status == "FAIL":
        builder.error(
            "SDD-VERIFY-REPORTED-FAIL",
            "Verification report declares a failed result.",
            path="/status",
        )

    evidence_index = _evidence_index(evidence)
    _validate_evidence_records(builder, evidence_index)

    feature_requirements = (
        set(get_refs(feature, "requirement_ids", "requirements")) if feature else set()
    )
    feature_acceptance = (
        set(
            get_refs(
                feature, "acceptance_criteria_ids", "acceptance_criteria", "ac_ids"
            )
        )
        if feature
        else set()
    )
    feature_tasks: dict[str, Mapping[str, Any]] = {}
    if feature:
        for task in items(feature.get("tasks")):
            if isinstance(task, Mapping) and item_id(task):
                feature_tasks[str(item_id(task))] = task
    _validate_report_checks(builder, report)
    _validate_task_evidence_contract(builder, feature_tasks, evidence_index)
    design = ctx.get("design") or ctx.get("technical_design")
    if feature is not None and isinstance(design, Mapping):
        _validate_design_compliance(builder, feature, feature_tasks, design)
    req_coverage = _coverage_index(
        report.get("requirement_coverage") or report.get("requirements"),
        ("requirement_id", "artifact_id", "id"),
    )
    ac_coverage = _coverage_index(
        report.get("acceptance_coverage")
        or report.get("acceptance_criteria_coverage")
        or report.get("acceptance_criteria"),
        ("acceptance_criteria_id", "criterion_id", "artifact_id", "id"),
    )

    if feature is not None:
        for requirement_id in sorted(feature_requirements - set(req_coverage)):
            builder.incomplete(
                "SDD-VERIFY-REQ-UNCOVERED",
                f"Requirement '{requirement_id}' has no verification coverage record.",
                artifact_id=requirement_id,
                path="/requirement_coverage",
            )
        for criterion_id in sorted(feature_acceptance - set(ac_coverage)):
            builder.incomplete(
                "SDD-VERIFY-AC-UNCOVERED",
                f"Acceptance criterion '{criterion_id}' has no verification coverage record.",
                artifact_id=criterion_id,
                path="/acceptance_coverage",
            )

    referenced_evidence: set[str] = set(get_refs(report, "evidence_ids", "evidence"))
    for section, coverage in (
        ("requirement_coverage", req_coverage),
        ("acceptance_coverage", ac_coverage),
    ):
        for artifact_id, entry in coverage.items():
            status = str(entry.get("status", "INCOMPLETE")).upper()
            if status not in VERIFICATION_STATUSES:
                builder.error(
                    "SDD-VERIFY-COVERAGE-STATUS",
                    f"Coverage for '{artifact_id}' has invalid status '{status}'.",
                    artifact_id=artifact_id,
                    path=f"/{section}",
                )
            elif status == "BLOCKED":
                builder.blocked(
                    "SDD-VERIFY-COVERAGE-BLOCKED",
                    f"Coverage for '{artifact_id}' is blocked.",
                    artifact_id=artifact_id,
                    path=f"/{section}",
                )
            elif status == "INCOMPLETE":
                builder.incomplete(
                    "SDD-VERIFY-COVERAGE-INCOMPLETE",
                    f"Coverage for '{artifact_id}' is incomplete.",
                    artifact_id=artifact_id,
                    path=f"/{section}",
                )
            elif status == "FAIL":
                builder.error(
                    "SDD-VERIFY-COVERAGE-FAIL",
                    f"Coverage for '{artifact_id}' failed.",
                    artifact_id=artifact_id,
                    path=f"/{section}",
                )
            evidence_refs = get_refs(entry, "evidence_ids", "evidence")
            test_refs = get_refs(entry, "tests", "test_ids")
            covered_tasks = get_refs(entry, "covered_by", "task_ids")
            for task_id in covered_tasks:
                task = feature_tasks.get(task_id)
                if task is None:
                    builder.error(
                        "SDD-VERIFY-TASK-REF",
                        f"Coverage for '{artifact_id}' references missing task '{task_id}'.",
                        artifact_id=artifact_id,
                        path=f"/{section}",
                        related_ids=(task_id,),
                    )
                elif status == "PASS" and str(task.get("status", "PENDING")).upper() != "DONE":
                    builder.error(
                        "SDD-VERIFY-TASK-NOT-DONE",
                        f"Passing coverage for '{artifact_id}' uses task '{task_id}' which is not DONE.",
                        artifact_id=artifact_id,
                        path=f"/{section}",
                        related_ids=(task_id,),
                    )
            referenced_evidence.update(evidence_refs)
            if section == "acceptance_coverage" and status == "PASS" and not evidence_refs:
                builder.incomplete(
                    "SDD-VERIFY-AC-EVIDENCE-MISSING",
                    f"Passing acceptance criterion '{artifact_id}' has no evidence.",
                    artifact_id=artifact_id,
                    path=f"/{section}",
                )
            if section == "acceptance_coverage" and status == "PASS" and not test_refs:
                builder.incomplete(
                    "SDD-VERIFY-AC-TEST-MISSING",
                    f"Passing acceptance criterion '{artifact_id}' has no test reference.",
                    artifact_id=artifact_id,
                    path=f"/{section}",
                )
            if status == "PASS":
                matching_records = [evidence_index[ref] for ref in evidence_refs if ref in evidence_index]
                if not matching_records:
                    builder.incomplete(
                        "SDD-VERIFY-COVERAGE-EVIDENCE-MISSING",
                        f"Passing coverage for '{artifact_id}' has no persisted evidence record.",
                        artifact_id=artifact_id,
                        path=f"/{section}",
                    )
                elif section == "acceptance_coverage" and not any(
                    str(record.get("kind", "")).lower() == "acceptance"
                    and artifact_id in get_refs(record, "acceptance_criteria_ids")
                    and (not covered_tasks or record.get("task_id") in covered_tasks)
                    for record in matching_records
                ):
                    builder.error(
                        "SDD-VERIFY-AC-EVIDENCE-MISMATCH",
                        f"No acceptance evidence explicitly covers '{artifact_id}' and its task.",
                        artifact_id=artifact_id,
                        path=f"/{section}",
                    )
                elif section == "requirement_coverage" and not any(
                    str(record.get("kind", "")).lower() == "test"
                    and (not covered_tasks or record.get("task_id") in covered_tasks)
                    for record in matching_records
                ):
                    builder.error(
                        "SDD-VERIFY-REQ-EVIDENCE-MISMATCH",
                        f"No test evidence belongs to a task covering '{artifact_id}'.",
                        artifact_id=artifact_id,
                        path=f"/{section}",
                    )

    for evidence_id in sorted(referenced_evidence):
        if not evidence_id.startswith("EVID-"):
            builder.error(
                "SDD-VERIFY-EVIDENCE-ID-PREFIX",
                f"Evidence ID '{evidence_id}' must start with EVID-.",
                artifact_id=evidence_id,
                path="/evidence",
            )
        if evidence_id not in evidence_index:
            builder.incomplete(
                "SDD-VERIFY-EVIDENCE-MISSING",
                f"Referenced evidence '{evidence_id}' does not exist.",
                artifact_id=evidence_id,
                path="/evidence",
            )

    if evidence is None and referenced_evidence:
        builder.incomplete(
            "SDD-VERIFY-EVIDENCE-CONTEXT-MISSING",
            "Evidence records were not supplied for deterministic verification.",
            path="/evidence",
        )

    if trace is None:
        builder.incomplete(
            "SDD-VERIFY-TRACE-MISSING",
            "Traceability graph was not supplied.",
            path="/trace",
        )
    else:
        _validate_trace(builder, trace, ctx)
        trace_ids, _ = trace_nodes_and_edges(trace)
        for artifact_id in sorted(feature_requirements | feature_acceptance):
            if artifact_id not in trace_ids:
                builder.error(
                    "SDD-VERIFY-TRACE-COVERAGE",
                    f"Verified artifact '{artifact_id}' is absent from traceability.",
                    artifact_id=artifact_id,
                    path="/trace",
                )

    if report_status == "PASS" and any(
        issue.code.startswith("SDD-VERIFY-COVERAGE-")
        or issue.code.startswith("SDD-VERIFY-AC-")
        or issue.code.startswith("SDD-VERIFY-EVIDENCE-")
        for issue in builder.issues
    ):
        builder.error(
            "SDD-VERIFY-PASS-INCONSISTENT",
            "A PASS report cannot contain incomplete, failed, or missing coverage/evidence.",
            path="/status",
        )
    return builder.result()


def _validate_report_checks(
    builder: ValidationBuilder, report: Mapping[str, Any]
) -> None:
    """Treat every emitted deterministic check as a gate, not decoration."""

    for offset, check in enumerate(items(report.get("checks"))):
        if not isinstance(check, Mapping):
            builder.error(
                "SDD-VERIFY-CHECK-TYPE",
                "Verification checks must be objects.",
                path=f"/checks/{offset}",
            )
            continue
        name = str(check.get("name", f"check-{offset}"))
        status = str(check.get("status", "INCOMPLETE")).upper()
        if status == "BLOCKED":
            builder.blocked(
                "SDD-VERIFY-CHECK-BLOCKED",
                f"Verification check '{name}' is blocked.",
                path=f"/checks/{offset}",
            )
        elif status == "FAIL":
            builder.error(
                "SDD-VERIFY-CHECK-FAIL",
                f"Verification check '{name}' failed.",
                path=f"/checks/{offset}",
            )
        elif status == "INCOMPLETE":
            builder.incomplete(
                "SDD-VERIFY-CHECK-INCOMPLETE",
                f"Verification check '{name}' is incomplete.",
                path=f"/checks/{offset}",
            )
        elif status != "PASS":
            builder.error(
                "SDD-VERIFY-CHECK-STATUS",
                f"Verification check '{name}' has invalid status '{status}'.",
                path=f"/checks/{offset}/status",
            )


def _evidence_passes(record: Mapping[str, Any]) -> bool:
    status = str(record.get("status", "")).upper()
    return record.get("exit_code") == 0 and status in {"", "PASS"}


def _validate_task_evidence_contract(
    builder: ValidationBuilder,
    tasks: Mapping[str, Mapping[str, Any]],
    evidence: Mapping[str, Mapping[str, Any]],
) -> None:
    """Re-evaluate explicit task evidence requirements from raw facts."""

    by_task: dict[str, list[Mapping[str, Any]]] = {}
    for evidence_id, record in evidence.items():
        task_id = record.get("task_id")
        if not isinstance(task_id, str) or task_id not in tasks:
            builder.error(
                "SDD-VERIFY-EVIDENCE-TASK-MISSING",
                f"Evidence '{evidence_id}' does not identify a task in the feature.",
                artifact_id=evidence_id,
                path="/evidence/task_id",
            )
            continue
        if str(tasks[task_id].get("status", "PENDING")).upper() != "DONE":
            builder.error(
                "SDD-VERIFY-EVIDENCE-TASK-NOT-DONE",
                f"Evidence '{evidence_id}' belongs to task '{task_id}', which is not DONE.",
                artifact_id=evidence_id,
                path="/evidence/task_id",
                related_ids=(task_id,),
            )
            continue
        by_task.setdefault(task_id, []).append(record)

    for task_id, task in tasks.items():
        verification = task.get("verification")
        if not isinstance(verification, Mapping):
            continue
        raw_required = verification.get("required_kinds")
        declared_kinds = (
            list(dict.fromkeys(str(value).lower() for value in raw_required))
            if isinstance(raw_required, list)
            and all(isinstance(value, str) for value in raw_required)
            else []
        )
        required_kinds = list(dict.fromkeys(["build", "test", *declared_kinds]))
        raw_acceptance = verification.get("acceptance_criteria_ids")
        declared_acceptance = (
            list(dict.fromkeys(value for value in raw_acceptance if isinstance(value, str)))
            if isinstance(raw_acceptance, list)
            else []
        )
        required_acceptance = list(
            dict.fromkeys(
                [
                    *get_refs(task, "acceptance_criteria_ids", "acceptance_criteria", "ac_ids"),
                    *declared_acceptance,
                ]
            )
        )
        records = by_task.get(task_id, [])
        for kind in required_kinds:
            matching = [
                record
                for record in records
                if str(record.get("kind", "")).lower().replace("_", "-")
                == kind.replace("_", "-")
            ]
            if not matching:
                builder.incomplete(
                    "SDD-VERIFY-EVIDENCE-KIND-MISSING",
                    f"Task '{task_id}' is missing required '{kind}' evidence.",
                    artifact_id=task_id,
                    path="/tasks/verification/required_kinds",
                )
            elif any(not _evidence_passes(record) for record in matching):
                builder.error(
                    "SDD-VERIFY-EVIDENCE-KIND-FAILED",
                    f"Task '{task_id}' has failing required '{kind}' evidence.",
                    artifact_id=task_id,
                    path="/tasks/verification/required_kinds",
                )
        for acceptance_id in required_acceptance:
            matching = [
                record
                for record in records
                if str(record.get("kind", "")).lower() == "acceptance"
                and acceptance_id in get_refs(record, "acceptance_criteria_ids")
            ]
            if not matching:
                builder.incomplete(
                    "SDD-VERIFY-AC-EVIDENCE-MISSING",
                    f"Task '{task_id}' is missing acceptance evidence for '{acceptance_id}'.",
                    artifact_id=acceptance_id,
                    path="/tasks/verification/acceptance_criteria_ids",
                    related_ids=(task_id,),
                )
            elif any(not _evidence_passes(record) for record in matching):
                builder.error(
                    "SDD-VERIFY-AC-EVIDENCE-FAILED",
                    f"Task '{task_id}' has failing acceptance evidence for '{acceptance_id}'.",
                    artifact_id=acceptance_id,
                    path="/tasks/verification/acceptance_criteria_ids",
                    related_ids=(task_id,),
                )


def _validate_design_compliance(
    builder: ValidationBuilder,
    feature: Mapping[str, Any],
    tasks: Mapping[str, Mapping[str, Any]],
    design: Mapping[str, Any],
) -> None:
    design_ids = all_defined_ids(design)
    references = set(get_refs(feature, "design_refs"))
    for task in tasks.values():
        references.update(get_refs(task, "design_refs"))
    for reference in sorted(references - design_ids):
        builder.error(
            "SDD-VERIFY-ARCHITECTURE-DRIFT",
            f"Design reference '{reference}' is absent from the effective design.",
            artifact_id=reference,
            path="/design_refs",
        )

    contract_kinds: dict[str, str] = {}
    for section, kind in (
        ("api_contracts", "API"),
        ("event_contracts", "EVENT"),
        ("data_contracts", "DATA"),
    ):
        for entry in items(design.get(section)):
            if isinstance(entry, Mapping) and item_id(entry):
                contract_kinds[str(item_id(entry))] = kind
    for offset, contract in enumerate(items(feature.get("contracts"))):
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
        actual_kind = contract_kinds.get(reference)
        if actual_kind is None or (
            expected_kind is not None and expected_kind != actual_kind
        ):
            builder.error(
                "SDD-VERIFY-CONTRACT-DRIFT",
                f"Feature contract '{reference or offset}' does not match the effective design.",
                artifact_id=reference or None,
                path=f"/contracts/{offset}",
            )


def _coverage_index(value: Any, id_fields: tuple[str, ...]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for entry in items(value):
        if not isinstance(entry, Mapping):
            continue
        identifier = next(
            (entry.get(field) for field in id_fields if isinstance(entry.get(field), str)), None
        )
        if isinstance(identifier, str):
            result[identifier] = entry
    return result


def _evidence_index(value: Any) -> dict[str, Mapping[str, Any]]:
    if isinstance(value, Mapping) and "records" in value:
        value = value.get("records")
    result: dict[str, Mapping[str, Any]] = {}
    for entry in items(value):
        if not isinstance(entry, Mapping):
            continue
        identifier = item_id(entry) or (
            entry.get("evidence_id") if isinstance(entry.get("evidence_id"), str) else None
        )
        if identifier:
            result[identifier] = entry
    return result


def _validate_evidence_records(
    builder: ValidationBuilder, evidence_index: Mapping[str, Mapping[str, Any]]
) -> None:
    for evidence_id, record in evidence_index.items():
        if not evidence_id.startswith("EVID-"):
            builder.error(
                "SDD-VERIFY-EVIDENCE-ID-PREFIX",
                f"Evidence ID '{evidence_id}' must start with EVID-.",
                artifact_id=evidence_id,
                path="/evidence",
            )
        exit_code = record.get("exit_code")
        if not isinstance(exit_code, int):
            builder.incomplete(
                "SDD-VERIFY-EVIDENCE-EXIT-MISSING",
                f"Evidence '{evidence_id}' has no integer exit_code.",
                artifact_id=evidence_id,
                path="/evidence/exit_code",
            )
        elif exit_code != 0:
            builder.error(
                "SDD-VERIFY-EVIDENCE-FAILED",
                f"Evidence '{evidence_id}' records failing exit code {exit_code}.",
                artifact_id=evidence_id,
                path="/evidence/exit_code",
            )
        if not record.get("command"):
            builder.incomplete(
                "SDD-VERIFY-EVIDENCE-COMMAND-MISSING",
                f"Evidence '{evidence_id}' has no recorded command.",
                artifact_id=evidence_id,
                path="/evidence/command",
            )


def trace_nodes_and_edges(trace: Mapping[str, Any]) -> tuple[set[str], list[tuple[str, str]]]:
    nodes: set[str] = set()
    edges: list[tuple[str, str]] = []
    raw_nodes = trace.get("nodes")
    for node in items(raw_nodes):
        if isinstance(node, str):
            nodes.add(node)
        elif isinstance(node, Mapping):
            identifier = item_id(node) or (
                node.get("artifact_id") if isinstance(node.get("artifact_id"), str) else None
            )
            if identifier:
                nodes.add(identifier)

    for edge in items(trace.get("edges")):
        if not isinstance(edge, Mapping):
            continue
        sources = get_refs(edge, "from", "source", "source_id")
        targets = get_refs(edge, "to", "target", "target_id")
        if len(sources) == 1 and len(targets) == 1:
            edges.append((sources[0], targets[0]))

    adjacency = trace.get("adjacency") or trace.get("forward")
    if isinstance(adjacency, Mapping):
        for source, targets in adjacency.items():
            if not isinstance(source, str):
                continue
            nodes.add(source)
            for target in flatten_refs(targets):
                nodes.add(target)
                edges.append((source, target))
    return nodes, edges


def _validate_trace(
    builder: ValidationBuilder,
    trace: Mapping[str, Any],
    context: Mapping[str, Any] | None = None,
) -> None:
    nodes, edges = trace_nodes_and_edges(trace)
    context_ids = all_defined_ids(
        *(
            value
            for key, value in (context or {}).items()
            if key not in {"trace", "traceability"} and isinstance(value, Mapping)
        )
    )
    known = nodes | context_ids
    graph_status = str(trace.get("status", "PASS")).upper()
    if graph_status == "BLOCKED":
        builder.blocked(
            "SDD-VERIFY-TRACE-BLOCKED",
            "Traceability graph reports a blocked status.",
            path="/trace/status",
        )
    elif graph_status == "FAIL":
        builder.error(
            "SDD-VERIFY-TRACE-FAILED",
            "Traceability graph reports broken or duplicate references.",
            path="/trace/status",
        )
    elif graph_status == "INCOMPLETE":
        builder.incomplete(
            "SDD-VERIFY-TRACE-INCOMPLETE",
            "Traceability graph is incomplete.",
            path="/trace/status",
        )
    elif graph_status != "PASS":
        builder.error(
            "SDD-VERIFY-TRACE-STATUS",
            f"Traceability graph has invalid status '{graph_status}'.",
            path="/trace/status",
        )
    for offset, broken in enumerate(items(trace.get("broken_references"))):
        if isinstance(broken, Mapping):
            reference = broken.get("reference") or broken.get("target") or "unknown"
            related = tuple(
                value
                for value in (broken.get("source"), reference)
                if isinstance(value, str)
            )
        else:
            reference = str(broken)
            related = (reference,)
        builder.error(
            "SDD-VERIFY-TRACE-BROKEN",
            f"Traceability contains broken reference '{reference}'.",
            artifact_id=reference if isinstance(reference, str) else None,
            path=f"/trace/broken_references/{offset}",
            related_ids=related,
        )
    for offset, duplicate in enumerate(items(trace.get("duplicate_ids"))):
        identifier = (
            duplicate.get("id") if isinstance(duplicate, Mapping) else str(duplicate)
        )
        builder.error(
            "SDD-VERIFY-TRACE-DUPLICATE",
            f"Traceability contains duplicate ID '{identifier}'.",
            artifact_id=identifier if isinstance(identifier, str) else None,
            path=f"/trace/duplicate_ids/{offset}",
        )
    if not nodes and not edges:
        builder.incomplete(
            "SDD-VERIFY-TRACE-EMPTY", "Traceability graph is empty.", path="/trace"
        )
    for source, target in edges:
        for endpoint in (source, target):
            if endpoint not in known:
                builder.error(
                    "SDD-VERIFY-TRACE-BROKEN",
                    f"Trace edge references missing node '{endpoint}'.",
                    artifact_id=endpoint,
                    path="/trace/edges",
                    related_ids=(source, target),
                )
