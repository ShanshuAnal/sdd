"""Feature-context and task-DAG validation."""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any, Mapping

from .common import (
    ValidationBuilder,
    ValidationResult,
    all_defined_ids,
    find_cycle,
    get_refs,
    item_id,
    items,
    merge_context,
    validate_references,
)


FEATURE_ID = re.compile(r"^F\d{3,}$")
TASK_ID = re.compile(r"^T(?:ASK-)?[A-Za-z0-9][A-Za-z0-9._-]*$")
TASK_STATUSES = {"PENDING", "READY", "RUNNING", "DONE", "FAILED", "BLOCKED"}


def validate_feature(
    feature: Mapping[str, Any],
    spec: Mapping[str, Any] | None = None,
    design: Mapping[str, Any] | None = None,
    context: Mapping[str, Any] | None = None,
) -> ValidationResult:
    builder = ValidationBuilder()
    if not isinstance(feature, Mapping):
        builder.error("SDD-FEATURE-TYPE", "Feature must be a JSON object.", path="/")
        return builder.result()

    ctx = merge_context(context, system_spec=spec, technical_design=design)
    spec = spec or ctx.get("spec") or ctx.get("system_spec")
    design = design or ctx.get("design") or ctx.get("technical_design")
    spec = spec if isinstance(spec, Mapping) else None
    design = design if isinstance(design, Mapping) else None

    feature_id = feature.get("feature_id") or feature.get("id")
    if not isinstance(feature_id, str) or not FEATURE_ID.fullmatch(feature_id):
        builder.error(
            "SDD-FEATURE-ID",
            "Feature ID must use the stable F001-style format.",
            artifact_id=feature_id if isinstance(feature_id, str) else None,
            path="/feature_id",
        )

    requirement_refs = get_refs(feature, "requirement_ids", "requirements")
    acceptance_refs = get_refs(
        feature, "acceptance_criteria_ids", "acceptance_criteria", "ac_ids"
    )
    rule_refs = get_refs(feature, "business_rule_ids", "rule_ids", "business_rules")
    design_refs = get_refs(feature, "design_refs", "design_ids")
    if not requirement_refs:
        builder.error(
            "SDD-FEATURE-REQ-MISSING",
            "Feature context must reference at least one requirement.",
            artifact_id=feature_id if isinstance(feature_id, str) else None,
            path="/requirement_ids",
        )
    if not acceptance_refs:
        builder.error(
            "SDD-FEATURE-AC-MISSING",
            "Feature context must reference acceptance criteria.",
            artifact_id=feature_id if isinstance(feature_id, str) else None,
            path="/acceptance_criteria_ids",
        )
    if spec is not None:
        requirement_ids = {
            item_id(entry) for entry in items(spec.get("requirements")) if item_id(entry)
        }
        acceptance_ids = {
            item_id(entry)
            for entry in items(spec.get("acceptance_criteria"))
            if item_id(entry)
        }
        spec_rule_ids = {
            item_id(entry) for entry in items(spec.get("business_rules")) if item_id(entry)
        }
        validate_references(
            builder,
            feature,
            requirement_refs,
            requirement_ids,
            code="SDD-FEATURE-REQ-REF",
            path="/requirement_ids",
            allowed_prefixes=("REQ-",),
        )
        validate_references(
            builder,
            feature,
            acceptance_refs,
            acceptance_ids,
            code="SDD-FEATURE-AC-REF",
            path="/acceptance_criteria_ids",
            allowed_prefixes=("AC-",),
        )
        validate_references(
            builder,
            feature,
            rule_refs,
            spec_rule_ids,
            code="SDD-FEATURE-RULE-REF",
            path="/business_rule_ids",
            allowed_prefixes=("RULE-",),
        )
        # An AC brought into a feature must belong to one of that feature's REQs.
        for criterion in items(spec.get("acceptance_criteria")):
            if not isinstance(criterion, Mapping) or item_id(criterion) not in acceptance_refs:
                continue
            criterion_requirements = get_refs(
                criterion, "requirement_id", "requirement_ids", "requirements", "req_ids"
            )
            if not set(criterion_requirements) & set(requirement_refs):
                builder.error(
                    "SDD-FEATURE-AC-OUT-OF-SCOPE",
                    f"Acceptance criterion '{item_id(criterion)}' is not linked to a feature requirement.",
                    artifact_id=feature_id if isinstance(feature_id, str) else None,
                    path="/acceptance_criteria_ids",
                    related_ids=(item_id(criterion) or "",),
                )
    else:
        _validate_prefixes(builder, feature_id, requirement_refs, "REQ-", "/requirement_ids")
        _validate_prefixes(builder, feature_id, acceptance_refs, "AC-", "/acceptance_criteria_ids")
        _validate_prefixes(builder, feature_id, rule_refs, "RULE-", "/business_rule_ids")

    if design is not None:
        validate_references(
            builder,
            feature,
            design_refs,
            all_defined_ids(design),
            code="SDD-FEATURE-DESIGN-REF",
            path="/design_refs",
        )

    _validate_task_dag(builder, feature, requirement_refs, acceptance_refs, design)
    return builder.result()


def _validate_prefixes(
    builder: ValidationBuilder,
    feature_id: Any,
    refs: list[str],
    prefix: str,
    path: str,
) -> None:
    for ref in refs:
        if not ref.startswith(prefix):
            builder.error(
                "SDD-FEATURE-REF-PREFIX",
                f"Reference '{ref}' must start with {prefix}.",
                artifact_id=feature_id if isinstance(feature_id, str) else None,
                path=path,
                related_ids=(ref,),
            )


def _validate_task_dag(
    builder: ValidationBuilder,
    feature: Mapping[str, Any],
    feature_requirements: list[str] | None = None,
    feature_acceptance: list[str] | None = None,
    design: Mapping[str, Any] | None = None,
) -> None:
    task_entries = items(feature.get("tasks"))
    task_index: dict[str, Mapping[str, Any]] = {}
    graph: dict[str, list[str]] = {}
    covered_requirements: set[str] = set()
    covered_acceptance: set[str] = set()
    design_ids = all_defined_ids(design)

    if "tasks" not in feature:
        builder.incomplete(
            "SDD-FEATURE-TASKS-MISSING",
            "Feature task DAG is missing.",
            artifact_id=str(feature.get("feature_id") or feature.get("id") or "") or None,
            path="/tasks",
        )
        return

    for offset, task in enumerate(task_entries):
        if not isinstance(task, Mapping):
            builder.error(
                "SDD-FEATURE-TASK-TYPE", "Task must be an object.", path=f"/tasks/{offset}"
            )
            continue
        identifier = item_id(task)
        if not identifier:
            builder.error(
                "SDD-FEATURE-TASK-ID-MISSING",
                "Task has no stable ID.",
                path=f"/tasks/{offset}/id",
            )
            continue
        if not TASK_ID.fullmatch(identifier):
            builder.error(
                "SDD-FEATURE-TASK-ID-PREFIX",
                f"Task ID '{identifier}' must use T001 or TASK-* format.",
                artifact_id=identifier,
                path=f"/tasks/{offset}/id",
            )
        if identifier in task_index:
            builder.error(
                "SDD-FEATURE-TASK-ID-DUPLICATE",
                f"Duplicate task ID '{identifier}'.",
                artifact_id=identifier,
                path=f"/tasks/{offset}/id",
            )
        else:
            task_index[identifier] = task
        status = str(task.get("status", "PENDING")).upper()
        if status not in TASK_STATUSES:
            builder.error(
                "SDD-FEATURE-TASK-STATUS",
                f"Task '{identifier}' has invalid status '{status}'.",
                artifact_id=identifier,
                path=f"/tasks/{offset}/status",
            )
        for field in ("title", "description"):
            if not isinstance(task.get(field), str) or not str(task.get(field)).strip():
                builder.error(
                    "SDD-FEATURE-TASK-FIELD-MISSING",
                    f"Task '{identifier}' needs a non-empty {field}.",
                    artifact_id=identifier,
                    path=f"/tasks/{offset}/{field}",
                )
        for field in ("depends_on", "requirement_ids", "acceptance_criteria_ids", "design_refs"):
            if not isinstance(task.get(field), list):
                builder.error(
                    "SDD-FEATURE-TASK-FIELD-TYPE",
                    f"Task '{identifier}' field {field} must be an array.",
                    artifact_id=identifier,
                    path=f"/tasks/{offset}/{field}",
                )
        verification = task.get("verification")
        if not isinstance(verification, Mapping):
            builder.error(
                "SDD-FEATURE-TASK-VERIFICATION",
                f"Task '{identifier}' needs a verification contract.",
                artifact_id=identifier,
                path=f"/tasks/{offset}/verification",
            )
        else:
            for flag in ("build_required", "test_required"):
                if verification.get(flag) is False:
                    builder.error(
                        "SDD-FEATURE-TASK-MANDATORY-EVIDENCE",
                        f"Task '{identifier}' cannot disable mandatory build or test evidence.",
                        artifact_id=identifier,
                        path=f"/tasks/{offset}/verification/{flag}",
                    )
        dependencies = get_refs(task, "depends_on", "dependency_ids", "dependencies")
        graph[identifier] = dependencies
        task_requirements = get_refs(task, "requirement_ids", "requirements")
        task_acceptance = get_refs(
            task, "acceptance_criteria_ids", "acceptance_criteria", "ac_ids"
        )
        task_design = get_refs(task, "design_refs", "design_ids")
        covered_requirements.update(task_requirements)
        covered_acceptance.update(task_acceptance)
        if feature_requirements is not None:
            validate_references(
                builder,
                task,
                task_requirements,
                set(feature_requirements),
                code="SDD-FEATURE-TASK-REQ-REF",
                path=f"/tasks/{offset}/requirement_ids",
                allowed_prefixes=("REQ-",),
            )
        if feature_acceptance is not None:
            validate_references(
                builder,
                task,
                task_acceptance,
                set(feature_acceptance),
                code="SDD-FEATURE-TASK-AC-REF",
                path=f"/tasks/{offset}/acceptance_criteria_ids",
                allowed_prefixes=("AC-",),
            )
        if design is not None:
            validate_references(
                builder,
                task,
                task_design,
                design_ids,
                code="SDD-FEATURE-TASK-DESIGN-REF",
                path=f"/tasks/{offset}/design_refs",
            )
        allowed_paths = task.get("allowed_paths")
        if not isinstance(allowed_paths, list) or not allowed_paths:
            builder.error(
                "SDD-FEATURE-TASK-WRITE-SCOPE",
                "Every implementation task needs a non-empty allowed_paths list.",
                artifact_id=identifier,
                path=f"/tasks/{offset}/allowed_paths",
            )
        elif any(
            not isinstance(pattern, str)
            or not pattern.strip()
            or ".." in PurePosixPath(pattern.replace("\\", "/")).parts
            or pattern.startswith(("/", "\\"))
            or re.match(r"^[A-Za-z]:", pattern) is not None
            for pattern in allowed_paths
        ):
            builder.error(
                "SDD-FEATURE-TASK-WRITE-SCOPE-UNSAFE",
                "allowed_paths must contain only project-relative patterns without '..'.",
                artifact_id=identifier,
                path=f"/tasks/{offset}/allowed_paths",
            )

    known_tasks = set(task_index)
    for identifier, dependencies in graph.items():
        for dependency in dependencies:
            if dependency not in known_tasks:
                builder.error(
                    "SDD-FEATURE-TASK-DEPENDENCY-REF",
                    f"Task '{identifier}' depends on missing task '{dependency}'.",
                    artifact_id=identifier,
                    path="/tasks",
                    related_ids=(dependency,),
                )
            if dependency == identifier:
                builder.error(
                    "SDD-FEATURE-TASK-SELF-DEPENDENCY",
                    f"Task '{identifier}' cannot depend on itself.",
                    artifact_id=identifier,
                    path="/tasks",
                )
    cycle = find_cycle(graph)
    if cycle:
        builder.error(
            "SDD-FEATURE-TASK-CYCLE",
            f"Task DAG contains a cycle: {' -> '.join(cycle)}.",
            artifact_id=cycle[0],
            path="/tasks",
            related_ids=cycle,
        )

    if feature_requirements is not None:
        for ref in sorted(set(feature_requirements) - covered_requirements):
            builder.error(
                "SDD-FEATURE-REQ-UNCOVERED",
                f"Feature requirement '{ref}' is not allocated to a task.",
                artifact_id=str(feature.get("feature_id") or feature.get("id") or "") or None,
                path="/tasks",
                related_ids=(ref,),
            )
    if feature_acceptance is not None:
        for ref in sorted(set(feature_acceptance) - covered_acceptance):
            builder.error(
                "SDD-FEATURE-AC-UNCOVERED",
                f"Feature acceptance criterion '{ref}' is not allocated to a task.",
                artifact_id=str(feature.get("feature_id") or feature.get("id") or "") or None,
                path="/tasks",
                related_ids=(ref,),
            )


def validate_task_dag(feature: Mapping[str, Any]) -> ValidationResult:
    builder = ValidationBuilder()
    _validate_task_dag(builder, feature)
    return builder.result()


def next_executable_task(feature: Mapping[str, Any]) -> str | None:
    """Return the first deterministic executable task after validating the DAG."""

    if not validate_task_dag(feature).ok:
        return None
    task_entries = [task for task in items(feature.get("tasks")) if isinstance(task, Mapping)]
    statuses = {
        item_id(task): str(task.get("status", "PENDING")).upper() for task in task_entries
    }
    candidates = []
    for task in task_entries:
        identifier = item_id(task)
        if not identifier or statuses[identifier] not in {"PENDING", "READY"}:
            continue
        dependencies = get_refs(task, "depends_on", "dependency_ids", "dependencies")
        if all(statuses.get(dependency) == "DONE" for dependency in dependencies):
            candidates.append(identifier)
    return sorted(candidates)[0] if candidates else None
