"""Deterministic checks for ``system-spec.json``."""

from __future__ import annotations

from typing import Any, Mapping

from .common import (
    ValidationBuilder,
    ValidationResult,
    all_defined_ids,
    get_refs,
    item_id,
    items,
    merge_context,
    validate_references,
    validate_sections,
    validate_technical_leakage,
    validate_unknowns,
)


_SECTIONS = {
    "actors": ("ROLE-", "ACTOR-"),
    "requirements": "REQ-",
    "business_rules": "RULE-",
    "state_machines": ("STATE-", "SM-"),
    "nfrs": "NFR-",
    "acceptance_criteria": "AC-",
    "unknowns": "UNK-",
}


def _model_ids(model: Mapping[str, Any] | None, section: str) -> set[str]:
    if not model:
        return set()
    return {
        identifier
        for entry in items(model.get(section))
        if (identifier := item_id(entry)) is not None
    }


def validate_spec(
    spec: Mapping[str, Any],
    model: Mapping[str, Any] | None = None,
    context: Mapping[str, Any] | None = None,
) -> ValidationResult:
    builder = ValidationBuilder()
    if not isinstance(spec, Mapping):
        builder.error("SDD-SPEC-TYPE", "System specification must be a JSON object.", path="/")
        return builder.result()

    ctx = merge_context(context, business_model=model)
    model = model or ctx.get("model") or ctx.get("business_model")
    if not isinstance(model, Mapping):
        model = None

    index = validate_sections(
        builder,
        spec,
        _SECTIONS,
        code_prefix="SDD-SPEC",
        required=(
            "actors",
            "requirements",
            "business_rules",
            "state_machines",
            "nfrs",
            "acceptance_criteria",
            "unknowns",
        ),
    )
    requirement_ids = {
        item_id(entry) for entry in items(spec.get("requirements")) if item_id(entry)
    }
    business_source_ids = (
        _model_ids(model, "tasks")
        | _model_ids(model, "commands")
        | _model_ids(model, "rules")
    )
    covered_rules: set[str] = set()

    for offset, requirement in enumerate(items(spec.get("requirements"))):
        if not isinstance(requirement, Mapping):
            continue
        refs = get_refs(
            requirement,
            "source_ids",
            "sources",
            "business_refs",
            "task_ids",
            "command_ids",
            "rule_ids",
        )
        if not refs:
            builder.error(
                "SDD-SPEC-REQ-SOURCE-MISSING",
                "Every requirement must reference a task, command, or rule.",
                artifact_id=item_id(requirement),
                path=f"/requirements/{offset}/source_ids",
            )
        else:
            invalid_prefix = [
                ref for ref in refs if not ref.startswith(("TASK-", "CMD-", "RULE-"))
            ]
            for ref in invalid_prefix:
                builder.error(
                    "SDD-SPEC-REQ-SOURCE-PREFIX",
                    f"Requirement source '{ref}' is not a TASK/CMD/RULE ID.",
                    artifact_id=item_id(requirement),
                    path=f"/requirements/{offset}/source_ids",
                    related_ids=(ref,),
                )
            if model is not None:
                validate_references(
                    builder,
                    requirement,
                    refs,
                    business_source_ids,
                    code="SDD-SPEC-REQ-SOURCE-REF",
                    path=f"/requirements/{offset}/source_ids",
                )
        covered_rules.update(ref for ref in refs if ref.startswith("RULE-"))

    for offset, criterion in enumerate(items(spec.get("acceptance_criteria"))):
        if not isinstance(criterion, Mapping):
            continue
        refs = get_refs(
            criterion, "requirement_id", "requirement_ids", "requirements", "req_ids"
        )
        if not refs:
            builder.error(
                "SDD-SPEC-AC-REQ-MISSING",
                "Every acceptance criterion must reference a requirement.",
                artifact_id=item_id(criterion),
                path=f"/acceptance_criteria/{offset}/requirement_ids",
            )
        validate_references(
            builder,
            criterion,
            refs,
            requirement_ids,
            code="SDD-SPEC-AC-REQ-REF",
            path=f"/acceptance_criteria/{offset}/requirement_ids",
            allowed_prefixes=("REQ-",),
        )
        rule_refs = get_refs(criterion, "rule_id", "rule_ids", "business_rule_ids")
        covered_rules.update(rule_refs)
        if model is not None:
            validate_references(
                builder,
                criterion,
                rule_refs,
                _model_ids(model, "rules"),
                code="SDD-SPEC-AC-RULE-REF",
                path=f"/acceptance_criteria/{offset}/rule_ids",
                allowed_prefixes=("RULE-",),
            )

    # A copied/expanded rule in the spec counts as coverage of its same-ID
    # business-model rule, as does an explicit model_rule/source reference.
    for offset, rule in enumerate(items(spec.get("business_rules"))):
        if not isinstance(rule, Mapping):
            continue
        identifier = item_id(rule)
        if identifier:
            covered_rules.add(identifier)
        refs = get_refs(rule, "source_id", "source_ids", "model_rule_id", "model_rule_ids")
        covered_rules.update(refs)
        if model is not None and refs:
            validate_references(
                builder,
                rule,
                refs,
                _model_ids(model, "rules"),
                code="SDD-SPEC-RULE-SOURCE-REF",
                path=f"/business_rules/{offset}/source_ids",
                allowed_prefixes=("RULE-",),
            )

    if model is not None:
        important_rules = {
            item_id(rule)
            for rule in items(model.get("rules"))
            if isinstance(rule, Mapping)
            and item_id(rule)
            and rule.get("important", True) is not False
        }
        for rule_id in sorted(important_rules - covered_rules):
            builder.error(
                "SDD-SPEC-RULE-UNCOVERED",
                f"Business rule '{rule_id}' is not covered by a requirement or acceptance criterion.",
                artifact_id=rule_id,
                path="/requirements",
            )

    _validate_state_machines(builder, spec)
    for offset, unknown in enumerate(items(spec.get("unknowns"))):
        if isinstance(unknown, Mapping):
            validate_references(
                builder,
                unknown,
                get_refs(unknown, "affects"),
                set(index) | _nested_state_ids(spec),
                code="SDD-SPEC-UNKNOWN-AFFECTS-REF",
                path=f"/unknowns/{offset}/affects",
            )
    validate_unknowns(builder, spec, code_prefix="SDD-SPEC")
    normative = {key: value for key, value in spec.items() if key != "metadata"}
    validate_technical_leakage(builder, normative, code_prefix="SDD-SPEC")
    return builder.result()


def _validate_state_machines(builder: ValidationBuilder, spec: Mapping[str, Any]) -> None:
    seen: set[str] = set()
    for machine_offset, machine in enumerate(items(spec.get("state_machines"))):
        if not isinstance(machine, Mapping):
            continue
        states = items(machine.get("states"))
        state_ids: set[str] = set()
        for state_offset, state in enumerate(states):
            identifier = item_id(state)
            if not identifier:
                builder.error(
                    "SDD-SPEC-STATE-ID-MISSING",
                    "State has no stable ID.",
                    path=f"/state_machines/{machine_offset}/states/{state_offset}/id",
                )
            elif identifier in seen:
                builder.error(
                    "SDD-SPEC-STATE-ID-DUPLICATE",
                    f"Duplicate state ID '{identifier}'.",
                    artifact_id=identifier,
                    path=f"/state_machines/{machine_offset}/states/{state_offset}/id",
                )
            else:
                state_ids.add(identifier)
                seen.add(identifier)

        transition_ids: set[str] = set()
        for transition_offset, transition in enumerate(items(machine.get("transitions"))):
            if not isinstance(transition, Mapping):
                continue
            path = f"/state_machines/{machine_offset}/transitions/{transition_offset}"
            identifier = item_id(transition)
            if not identifier:
                builder.error(
                    "SDD-SPEC-TRANSITION-ID-MISSING",
                    "Transition has no stable ID.",
                    path=f"{path}/id",
                )
            elif not identifier.startswith("TRANS-"):
                builder.error(
                    "SDD-SPEC-TRANSITION-ID-PREFIX",
                    f"Transition ID '{identifier}' must start with TRANS-.",
                    artifact_id=identifier,
                    path=f"{path}/id",
                )
            elif identifier in transition_ids:
                builder.error(
                    "SDD-SPEC-TRANSITION-ID-DUPLICATE",
                    f"Duplicate transition ID '{identifier}'.",
                    artifact_id=identifier,
                    path=f"{path}/id",
                )
            else:
                transition_ids.add(identifier)
            from_refs = get_refs(transition, "from", "from_state", "from_state_id")
            to_refs = get_refs(transition, "to", "to_state", "to_state_id")
            if len(from_refs) != 1 or len(to_refs) != 1:
                builder.error(
                    "SDD-SPEC-TRANSITION-ENDPOINT-MISSING",
                    "A transition needs exactly one from-state and one to-state.",
                    artifact_id=identifier,
                    path=path,
                )
            validate_references(
                builder,
                transition,
                from_refs + to_refs,
                state_ids,
                code="SDD-SPEC-TRANSITION-STATE-REF",
                path=path,
            )


def _nested_state_ids(spec: Mapping[str, Any]) -> set[str]:
    result: set[str] = set()
    for machine in items(spec.get("state_machines")):
        if not isinstance(machine, Mapping):
            continue
        for state in items(machine.get("states")):
            if identifier := item_id(state):
                result.add(identifier)
        for transition in items(machine.get("transitions")):
            if identifier := item_id(transition):
                result.add(identifier)
    return result


validate_system_spec = validate_spec
