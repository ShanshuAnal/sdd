"""Deterministic checks for ``business-model.json``."""

from __future__ import annotations

from typing import Any, Mapping

from .common import (
    ValidationBuilder,
    ValidationResult,
    get_refs,
    item_id,
    items,
    validate_references,
    validate_sections,
    validate_technical_leakage,
    validate_unknowns,
)


_SECTIONS = {
    "roles": "ROLE-",
    "activities": "ACT-",
    "tasks": "TASK-",
    "commands": "CMD-",
    "rules": "RULE-",
    "domain_objects": "DOM-",
    "business_modules": "MOD-",
    "unknowns": "UNK-",
}


def validate_model(
    model: Mapping[str, Any], context: Mapping[str, Any] | None = None
) -> ValidationResult:
    """Validate a business model without performing any I/O.

    ``context`` is accepted for API symmetry and future schema-version facts;
    all current business-model references are deliberately self-contained.
    """

    del context
    builder = ValidationBuilder()
    if not isinstance(model, Mapping):
        builder.error("SDD-MODEL-TYPE", "Business model must be a JSON object.", path="/")
        return builder.result()

    index = validate_sections(
        builder,
        model,
        _SECTIONS,
        code_prefix="SDD-MODEL",
        required=_SECTIONS,
    )
    known = set(index)

    roles = {item_id(entry) for entry in items(model.get("roles")) if item_id(entry)}
    activities = {
        item_id(entry) for entry in items(model.get("activities")) if item_id(entry)
    }
    tasks = {item_id(entry) for entry in items(model.get("tasks")) if item_id(entry)}
    commands = {item_id(entry) for entry in items(model.get("commands")) if item_id(entry)}
    rules = {item_id(entry) for entry in items(model.get("rules")) if item_id(entry)}
    domain_objects = {
        item_id(entry) for entry in items(model.get("domain_objects")) if item_id(entry)
    }

    activity_task_refs: dict[str, set[str]] = {identifier: set() for identifier in activities}
    for offset, activity in enumerate(items(model.get("activities"))):
        if not isinstance(activity, Mapping):
            continue
        identifier = item_id(activity)
        task_refs = get_refs(activity, "task_id", "task_ids", "tasks")
        role_refs = get_refs(activity, "role_id", "role_ids", "roles", "actor_ids")
        if identifier:
            activity_task_refs[identifier].update(task_refs)
        validate_references(
            builder,
            activity,
            task_refs,
            tasks,
            code="SDD-MODEL-ACTIVITY-TASK-REF",
            path=f"/activities/{offset}/task_ids",
            allowed_prefixes=("TASK-",),
        )
        validate_references(
            builder,
            activity,
            role_refs,
            roles,
            code="SDD-MODEL-ACTIVITY-ROLE-REF",
            path=f"/activities/{offset}/role_ids",
            allowed_prefixes=("ROLE-",),
        )

    for offset, task in enumerate(items(model.get("tasks"))):
        if not isinstance(task, Mapping):
            continue
        identifier = item_id(task)
        activity_refs = get_refs(task, "activity_id", "activity_ids", "activities")
        role_refs = get_refs(task, "role_id", "role_ids", "roles", "actor_ids")
        if not activity_refs:
            builder.error(
                "SDD-MODEL-TASK-ACTIVITY-MISSING",
                "Every task must reference at least one activity.",
                artifact_id=identifier,
                path=f"/tasks/{offset}/activity_ids",
            )
        if not role_refs:
            builder.error(
                "SDD-MODEL-TASK-ROLE-MISSING",
                "Every task must reference at least one role.",
                artifact_id=identifier,
                path=f"/tasks/{offset}/role_ids",
            )
        validate_references(
            builder,
            task,
            activity_refs,
            activities,
            code="SDD-MODEL-TASK-ACTIVITY-REF",
            path=f"/tasks/{offset}/activity_ids",
            allowed_prefixes=("ACT-",),
        )
        validate_references(
            builder,
            task,
            role_refs,
            roles,
            code="SDD-MODEL-TASK-ROLE-REF",
            path=f"/tasks/{offset}/role_ids",
            allowed_prefixes=("ROLE-",),
        )
        for activity_ref in activity_refs:
            if activity_ref in activity_task_refs and identifier:
                activity_task_refs[activity_ref].add(identifier)

    for identifier, refs in activity_task_refs.items():
        if not refs:
            builder.error(
                "SDD-MODEL-ACTIVITY-TASK-MISSING",
                "Every activity must contain or be referenced by at least one task.",
                artifact_id=identifier,
                path="/activities",
            )

    for offset, command in enumerate(items(model.get("commands"))):
        if not isinstance(command, Mapping):
            continue
        refs = get_refs(command, "task_id", "task_ids", "tasks")
        if not refs:
            builder.error(
                "SDD-MODEL-COMMAND-TASK-MISSING",
                "Every command must reference its business task.",
                artifact_id=item_id(command),
                path=f"/commands/{offset}/task_id",
            )
        validate_references(
            builder,
            command,
            refs,
            tasks,
            code="SDD-MODEL-COMMAND-TASK-REF",
            path=f"/commands/{offset}/task_id",
            allowed_prefixes=("TASK-",),
        )

    for offset, rule in enumerate(items(model.get("rules"))):
        if not isinstance(rule, Mapping):
            continue
        refs = get_refs(
            rule,
            "source_ids",
            "sources",
            "command_id",
            "command_ids",
            "commands",
            "task_id",
            "task_ids",
            "tasks",
        )
        if not refs:
            builder.error(
                "SDD-MODEL-RULE-SOURCE-MISSING",
                "Every rule must reference a command or task.",
                artifact_id=item_id(rule),
                path=f"/rules/{offset}",
            )
        validate_references(
            builder,
            rule,
            refs,
            commands | tasks,
            code="SDD-MODEL-RULE-SOURCE-REF",
            path=f"/rules/{offset}",
            allowed_prefixes=("CMD-", "TASK-"),
        )

    for offset, domain_object in enumerate(items(model.get("domain_objects"))):
        if not isinstance(domain_object, Mapping):
            continue
        refs = get_refs(
            domain_object,
            "source_ids",
            "sources",
            "task_ids",
            "command_ids",
            "rule_ids",
            "business_sources",
        )
        if not refs:
            builder.error(
                "SDD-MODEL-DOMAIN-SOURCE-MISSING",
                "A domain object needs evidence from a task, command, or rule.",
                artifact_id=item_id(domain_object),
                path=f"/domain_objects/{offset}/source_ids",
            )
        validate_references(
            builder,
            domain_object,
            refs,
            tasks | commands | rules,
            code="SDD-MODEL-DOMAIN-SOURCE-REF",
            path=f"/domain_objects/{offset}/source_ids",
            allowed_prefixes=("TASK-", "CMD-", "RULE-"),
        )

    assigned_objects: set[str] = set()
    for offset, module in enumerate(items(model.get("business_modules"))):
        if not isinstance(module, Mapping):
            continue
        refs = get_refs(
            module, "domain_object_ids", "domain_objects", "object_ids", "members"
        )
        if not refs:
            builder.error(
                "SDD-MODEL-MODULE-OBJECT-MISSING",
                "Every business module must contain at least one domain object.",
                artifact_id=item_id(module),
                path=f"/business_modules/{offset}/domain_object_ids",
            )
        validate_references(
            builder,
            module,
            refs,
            domain_objects,
            code="SDD-MODEL-MODULE-OBJECT-REF",
            path=f"/business_modules/{offset}/domain_object_ids",
            allowed_prefixes=("DOM-",),
        )
        assigned_objects.update(ref for ref in refs if ref in domain_objects)

    for domain_id in sorted(domain_objects - assigned_objects):
        builder.error(
            "SDD-MODEL-DOMAIN-UNASSIGNED",
            f"Domain object '{domain_id}' is not assigned to a business module.",
            artifact_id=domain_id,
            path="/business_modules",
        )

    # UNKNOWN affects references must remain traceable too.
    for offset, unknown in enumerate(items(model.get("unknowns"))):
        if isinstance(unknown, Mapping):
            validate_references(
                builder,
                unknown,
                get_refs(unknown, "affects"),
                known,
                code="SDD-MODEL-UNKNOWN-AFFECTS-REF",
                path=f"/unknowns/{offset}/affects",
            )

    validate_unknowns(builder, model, code_prefix="SDD-MODEL")
    normative = {key: value for key, value in model.items() if key != "metadata"}
    validate_technical_leakage(builder, normative, code_prefix="SDD-MODEL")
    return builder.result()


validate_business_model = validate_model
