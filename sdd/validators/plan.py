"""System-plan validation and feature coverage checks."""

from __future__ import annotations

from typing import Any, Mapping

from .common import (
    ValidationBuilder,
    ValidationResult,
    find_cycle,
    get_refs,
    item_id,
    items,
    merge_context,
    validate_references,
)
from .feature import FEATURE_ID, _validate_task_dag


def validate_plan(
    plan: Mapping[str, Any],
    spec: Mapping[str, Any] | None = None,
    context: Mapping[str, Any] | None = None,
) -> ValidationResult:
    builder = ValidationBuilder()
    if not isinstance(plan, Mapping):
        builder.error("SDD-PLAN-TYPE", "System plan must be a JSON object.", path="/")
        return builder.result()

    ctx = merge_context(context, system_spec=spec)
    spec = spec or ctx.get("spec") or ctx.get("system_spec")
    spec = spec if isinstance(spec, Mapping) else None
    if "features" not in plan:
        builder.incomplete(
            "SDD-PLAN-FEATURES-MISSING", "System plan has no features section.", path="/features"
        )
        return builder.result()

    feature_index: dict[str, Mapping[str, Any]] = {}
    graph: dict[str, list[str]] = {}
    covered_requirements: set[str] = set()
    requirement_ids = (
        {item_id(entry) for entry in items(spec.get("requirements")) if item_id(entry)}
        if spec
        else set()
    )
    acceptance_ids = (
        {
            item_id(entry)
            for entry in items(spec.get("acceptance_criteria"))
            if item_id(entry)
        }
        if spec
        else set()
    )

    for offset, feature in enumerate(items(plan.get("features"))):
        if not isinstance(feature, Mapping):
            builder.error(
                "SDD-PLAN-FEATURE-TYPE",
                "Plan features must be objects.",
                path=f"/features/{offset}",
            )
            continue
        identifier = feature.get("feature_id") or item_id(feature)
        if not isinstance(identifier, str) or not FEATURE_ID.fullmatch(identifier):
            builder.error(
                "SDD-PLAN-FEATURE-ID",
                "Feature ID must use the stable F001-style format.",
                artifact_id=identifier if isinstance(identifier, str) else None,
                path=f"/features/{offset}/feature_id",
            )
            continue
        if identifier in feature_index:
            builder.error(
                "SDD-PLAN-FEATURE-ID-DUPLICATE",
                f"Duplicate feature ID '{identifier}'.",
                artifact_id=identifier,
                path=f"/features/{offset}/feature_id",
            )
        else:
            feature_index[identifier] = feature
        dependencies = get_refs(feature, "depends_on", "dependency_ids", "dependencies")
        graph[identifier] = dependencies
        req_refs = get_refs(feature, "requirement_ids", "requirements")
        ac_refs = get_refs(
            feature, "acceptance_criteria_ids", "acceptance_criteria", "ac_ids"
        )
        covered_requirements.update(req_refs)
        if spec is not None:
            validate_references(
                builder,
                feature,
                req_refs,
                requirement_ids,
                code="SDD-PLAN-FEATURE-REQ-REF",
                path=f"/features/{offset}/requirement_ids",
                allowed_prefixes=("REQ-",),
            )
            validate_references(
                builder,
                feature,
                ac_refs,
                acceptance_ids,
                code="SDD-PLAN-FEATURE-AC-REF",
                path=f"/features/{offset}/acceptance_criteria_ids",
                allowed_prefixes=("AC-",),
            )
        if "tasks" in feature:
            _validate_task_dag(builder, feature, req_refs, ac_refs)

    known_features = set(feature_index)
    for identifier, dependencies in graph.items():
        for dependency in dependencies:
            if dependency not in known_features:
                builder.error(
                    "SDD-PLAN-FEATURE-DEPENDENCY-REF",
                    f"Feature '{identifier}' depends on missing feature '{dependency}'.",
                    artifact_id=identifier,
                    path="/features",
                    related_ids=(dependency,),
                )
    cycle = find_cycle(graph)
    if cycle:
        builder.error(
            "SDD-PLAN-FEATURE-CYCLE",
            f"Feature dependency graph contains a cycle: {' -> '.join(cycle)}.",
            artifact_id=cycle[0],
            path="/features",
            related_ids=cycle,
        )

    if spec is not None:
        for requirement_id in sorted(requirement_ids - covered_requirements):
            builder.error(
                "SDD-PLAN-REQ-UNCOVERED",
                f"Requirement '{requirement_id}' is not assigned to a feature.",
                artifact_id=requirement_id,
                path="/features",
            )
    return builder.result()


validate_system_plan = validate_plan

