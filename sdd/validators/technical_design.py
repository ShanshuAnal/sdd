"""Deterministic checks for ``technical-design.json``."""

from __future__ import annotations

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
    validate_sections,
    validate_unknowns,
)


_ID_SECTIONS = {
    "services": ("SVC-", "SERVICE-"),
    "entities": "ENT-",
    "value_objects": "VO-",
    "entity_relations": "REL-",
    "responsibility_allocations": ("RESP-", "ALLOC-"),
    "orm": "ORM-",
    "api_contracts": "API-",
    "event_contracts": ("EVT-", "EVENT-"),
    "data_contracts": "DATA-",
    "adrs": "ADR-",
    "unknowns": "UNK-",
}

_ALL_SECTIONS = (
    "services",
    "entities",
    "value_objects",
    "entity_relations",
    "responsibility_allocations",
    "orm",
    "system_architecture",
    "application_architecture",
    "api_contracts",
    "event_contracts",
    "data_contracts",
    "adrs",
    "unknowns",
)

_SOURCE_FIELDS = (
    "source_ids",
    "source_refs",
    "sources",
    "requirement_ids",
    "acceptance_criteria_ids",
    "command_ids",
    "domain_object_ids",
    "business_refs",
)


def validate_design(
    design: Mapping[str, Any],
    spec: Mapping[str, Any] | None = None,
    model: Mapping[str, Any] | None = None,
    context: Mapping[str, Any] | None = None,
) -> ValidationResult:
    builder = ValidationBuilder()
    if not isinstance(design, Mapping):
        builder.error("SDD-DESIGN-TYPE", "Technical design must be a JSON object.", path="/")
        return builder.result()

    ctx = merge_context(context, system_spec=spec, business_model=model)
    spec = spec or ctx.get("spec") or ctx.get("system_spec")
    model = model or ctx.get("model") or ctx.get("business_model")
    spec = spec if isinstance(spec, Mapping) else None
    model = model if isinstance(model, Mapping) else None

    index = validate_sections(
        builder,
        design,
        _ID_SECTIONS,
        code_prefix="SDD-DESIGN",
        required=_ID_SECTIONS,
    )
    for section in _ALL_SECTIONS:
        if section not in design:
            builder.incomplete(
                "SDD-DESIGN-SECTION-MISSING",
                f"Required design section '{section}' is missing.",
                path=f"/{section}",
            )

    known_sources = all_defined_ids(spec, model)
    has_source_context = spec is not None or model is not None
    service_ids = {
        item_id(entry) for entry in items(design.get("services")) if item_id(entry)
    }
    entity_ids = {
        item_id(entry) for entry in items(design.get("entities")) if item_id(entry)
    }
    value_object_ids = {
        item_id(entry) for entry in items(design.get("value_objects")) if item_id(entry)
    }
    adr_ids = {item_id(entry) for entry in items(design.get("adrs")) if item_id(entry)}

    graph: dict[str, list[str]] = {}
    for offset, service in enumerate(items(design.get("services"))):
        if not isinstance(service, Mapping):
            continue
        identifier = item_id(service)
        dependencies = get_refs(
            service, "depends_on", "dependency_ids", "service_dependencies", "dependencies"
        )
        if identifier:
            graph[identifier] = dependencies
        validate_references(
            builder,
            service,
            dependencies,
            service_ids,
            code="SDD-DESIGN-SERVICE-DEPENDENCY-REF",
            path=f"/services/{offset}/depends_on",
            allowed_prefixes=("SVC-", "SERVICE-"),
        )
        _validate_source_refs(
            builder, service, offset, "services", known_sources, has_source_context
        )
        _validate_adr_refs(builder, service, offset, "services", adr_ids)
    cycle = find_cycle(graph)
    if cycle:
        builder.error(
            "SDD-DESIGN-SERVICE-CYCLE",
            f"Service dependency graph contains a cycle: {' -> '.join(cycle)}.",
            artifact_id=cycle[0],
            path="/services",
            related_ids=cycle,
        )

    entity_modules: dict[str, str | None] = {}
    for offset, entity in enumerate(items(design.get("entities"))):
        if not isinstance(entity, Mapping):
            continue
        identifier = item_id(entity)
        module_refs = get_refs(entity, "module_id", "business_module_id", "module")
        entity_modules[identifier or f"#{offset}"] = module_refs[0] if module_refs else None
        _validate_source_refs(
            builder, entity, offset, "entities", known_sources, has_source_context
        )
        service_refs = get_refs(entity, "service_id", "service_ids")
        validate_references(
            builder,
            entity,
            service_refs,
            service_ids,
            code="SDD-DESIGN-ENTITY-SERVICE-REF",
            path=f"/entities/{offset}/service_id",
            allowed_prefixes=("SVC-", "SERVICE-"),
        )
        domain_refs = get_refs(entity, "domain_object_ids", "domain_objects")
        if model is not None:
            model_domain_ids = {
                item_id(entry)
                for entry in items(model.get("domain_objects"))
                if item_id(entry)
            }
            validate_references(
                builder,
                entity,
                domain_refs,
                model_domain_ids,
                code="SDD-DESIGN-ENTITY-DOMAIN-REF",
                path=f"/entities/{offset}/domain_object_ids",
                allowed_prefixes=("DOM-",),
            )
        value_refs = get_refs(entity, "value_object_ids", "value_objects")
        validate_references(
            builder,
            entity,
            value_refs,
            value_object_ids,
            code="SDD-DESIGN-ENTITY-VALUE-REF",
            path=f"/entities/{offset}/value_object_ids",
            allowed_prefixes=("VO-",),
        )
        _validate_adr_refs(builder, entity, offset, "entities", adr_ids)

    for offset, value_object in enumerate(items(design.get("value_objects"))):
        if isinstance(value_object, Mapping):
            _validate_source_refs(
                builder,
                value_object,
                offset,
                "value_objects",
                known_sources,
                has_source_context,
            )

    for offset, relation in enumerate(items(design.get("entity_relations"))):
        if not isinstance(relation, Mapping):
            continue
        endpoints = get_refs(
            relation,
            "source_entity_id",
            "from_entity_id",
            "source",
            "target_entity_id",
            "to_entity_id",
            "target",
        )
        if len(endpoints) != 2:
            builder.error(
                "SDD-DESIGN-RELATION-ENDPOINT-MISSING",
                "An entity relation needs exactly two entity endpoints.",
                artifact_id=item_id(relation),
                path=f"/entity_relations/{offset}",
            )
        validate_references(
            builder,
            relation,
            endpoints,
            entity_ids,
            code="SDD-DESIGN-RELATION-ENTITY-REF",
            path=f"/entity_relations/{offset}",
            allowed_prefixes=("ENT-",),
        )
        _validate_source_refs(
            builder,
            relation,
            offset,
            "entity_relations",
            known_sources,
            has_source_context,
        )
        explicit_cross_module = relation.get("cross_module") is True
        inferred_cross_module = False
        if len(endpoints) == 2 and all(endpoint in entity_modules for endpoint in endpoints):
            source_module = entity_modules[endpoints[0]]
            target_module = entity_modules[endpoints[1]]
            inferred_cross_module = bool(
                source_module and target_module and source_module != target_module
            )
        if explicit_cross_module or inferred_cross_module:
            representation = str(
                relation.get("reference_type")
                or relation.get("reference_mode")
                or relation.get("representation")
                or relation.get("mapping")
                or ""
            ).upper().replace(" ", "_")
            if representation not in {"ID", "ID_REF", "ID_REFERENCE", "IDENTIFIER"}:
                builder.error(
                    "SDD-DESIGN-CROSS-MODULE-RELATION",
                    "Cross-module entity relations must use an ID reference.",
                    artifact_id=item_id(relation),
                    path=f"/entity_relations/{offset}/reference_type",
                    related_ids=endpoints,
                )
            serialized = repr(dict(relation)).lower()
            if "foreign_key" in serialized or "object_reference" in serialized:
                builder.error(
                    "SDD-DESIGN-CROSS-MODULE-FORBIDDEN",
                    "Cross-module relations cannot use an object reference or database foreign key.",
                    artifact_id=item_id(relation),
                    path=f"/entity_relations/{offset}",
                    related_ids=endpoints,
                )

    for offset, allocation in enumerate(items(design.get("responsibility_allocations"))):
        if not isinstance(allocation, Mapping):
            continue
        _validate_source_refs(
            builder,
            allocation,
            offset,
            "responsibility_allocations",
            known_sources,
            has_source_context,
        )
        target_refs = get_refs(
            allocation,
            "target_id",
            "owner_id",
            "allocated_to",
            "entity_id",
            "service_id",
        )
        if target_refs:
            validate_references(
                builder,
                allocation,
                target_refs,
                service_ids | entity_ids,
                code="SDD-DESIGN-RESPONSIBILITY-TARGET-REF",
                path=f"/responsibility_allocations/{offset}/target_id",
            )
        kind = str(
            allocation.get("kind")
            or allocation.get("type")
            or allocation.get("allocation")
            or ""
        ).upper()
        if kind in {"DOMAIN_SERVICE", "DOMAINSERVICE"}:
            for rationale in (
                "why_not_entity",
                "why_not_application_service",
                "business_concept_evidence",
            ):
                if not allocation.get(rationale):
                    builder.warning(
                        "SDD-DESIGN-DOMAIN-SERVICE-RATIONALE",
                        f"Domain-service allocation is missing '{rationale}'.",
                        artifact_id=item_id(allocation),
                        path=f"/responsibility_allocations/{offset}/{rationale}",
                    )
        _validate_adr_refs(
            builder, allocation, offset, "responsibility_allocations", adr_ids
        )

    for section in ("api_contracts", "event_contracts", "data_contracts"):
        for offset, contract in enumerate(items(design.get(section))):
            if not isinstance(contract, Mapping):
                continue
            _validate_source_refs(
                builder, contract, offset, section, known_sources, has_source_context
            )
            _validate_adr_refs(builder, contract, offset, section, adr_ids)

    for offset, orm_decision in enumerate(items(design.get("orm"))):
        if not isinstance(orm_decision, Mapping):
            continue
        owner_refs = get_refs(orm_decision, "owner_id")
        validate_references(
            builder,
            orm_decision,
            owner_refs,
            entity_ids | value_object_ids,
            code="SDD-DESIGN-ORM-OWNER-REF",
            path=f"/orm/{offset}/owner_id",
            allowed_prefixes=("ENT-", "VO-"),
        )
        _validate_source_refs(
            builder,
            orm_decision,
            offset,
            "orm",
            known_sources,
            has_source_context,
        )

    for offset, adr in enumerate(items(design.get("adrs"))):
        if isinstance(adr, Mapping):
            _validate_source_refs(
                builder, adr, offset, "adrs", known_sources, has_source_context
            )

    # Any explicit ADR links elsewhere must resolve to a declared ADR.
    for section in ("system_architecture", "application_architecture"):
        value = design.get(section)
        if isinstance(value, Mapping):
            _validate_adr_refs(builder, value, 0, section, adr_ids)
            for offset, decision in enumerate(items(value.get("decisions"))):
                if isinstance(decision, Mapping):
                    _validate_source_refs(
                        builder,
                        decision,
                        offset,
                        f"{section}/decisions",
                        known_sources,
                        has_source_context,
                    )

    for offset, unknown in enumerate(items(design.get("unknowns"))):
        if isinstance(unknown, Mapping):
            validate_references(
                builder,
                unknown,
                get_refs(unknown, "affects"),
                set(index) | known_sources,
                code="SDD-DESIGN-UNKNOWN-AFFECTS-REF",
                path=f"/unknowns/{offset}/affects",
            )

    validate_unknowns(builder, design, code_prefix="SDD-DESIGN")
    return builder.result()


def _validate_source_refs(
    builder: ValidationBuilder,
    entry: Mapping[str, Any],
    offset: int,
    section: str,
    known_sources: set[str],
    has_context: bool,
) -> None:
    refs = get_refs(entry, *_SOURCE_FIELDS)
    if not refs:
        builder.error(
            "SDD-DESIGN-SOURCE-MISSING",
            "Technical decisions must reference an approved REQ/AC/CMD/DOM source.",
            artifact_id=item_id(entry),
            path=f"/{section}/{offset}/source_ids",
        )
        return
    for ref in refs:
        if not ref.startswith(("REQ-", "AC-", "CMD-", "DOM-")):
            builder.error(
                "SDD-DESIGN-SOURCE-PREFIX",
                f"Design source '{ref}' is not a REQ/AC/CMD/DOM ID.",
                artifact_id=item_id(entry),
                path=f"/{section}/{offset}/source_ids",
                related_ids=(ref,),
            )
    if has_context:
        validate_references(
            builder,
            entry,
            refs,
            known_sources,
            code="SDD-DESIGN-SOURCE-REF",
            path=f"/{section}/{offset}/source_ids",
        )


def _validate_adr_refs(
    builder: ValidationBuilder,
    entry: Mapping[str, Any],
    offset: int,
    section: str,
    adr_ids: set[str],
) -> None:
    refs = get_refs(entry, "adr_id", "adr_ids", "adrs")
    if refs:
        validate_references(
            builder,
            entry,
            refs,
            adr_ids,
            code="SDD-DESIGN-ADR-REF",
            path=f"/{section}/{offset}/adr_ids",
            allowed_prefixes=("ADR-",),
        )


validate_technical_design = validate_design
