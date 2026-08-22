"""Build and query traceability from references already present in JSON artifacts."""

from __future__ import annotations

import re
from collections import deque
from pathlib import Path
from typing import Iterator

from .io import atomic_write_json, read_json, resolve_within


ID_PATTERN = re.compile(r"^[A-Z][A-Z0-9]*(?:-[A-Za-z0-9][A-Za-z0-9._-]*)+$")
IDENTITY_KEYS = ("id", "evidence_id", "change_id", "feature_id")
REFERENCE_KEYS = {
    "activity_id",
    "role_id",
    "task_id",
    "command_id",
    "rule_id",
    "requirement_id",
    "entity_id",
    "service_id",
    "module_id",
    "depends_on",
    "affects",
    "covered_by",
    "sources",
    "source_ids",
    "source_refs",
    "references",
    "design_refs",
    "requirement_ids",
    "acceptance_criteria_ids",
    "business_rule_ids",
    "domain_object_ids",
    "role_ids",
    "task_ids",
    "command_ids",
    "rule_ids",
    "entity_ids",
    "service_ids",
    "feature_ids",
    "evidence_ids",
    "test_ids",
    "contracts",
}
PATH_REFERENCE_KEYS = {"code_paths", "test_paths", "files", "implementation_paths"}
NON_TRACE_REFERENCE_KEYS = {
    "execution_id",
    "guard_id",
    "project_id",
    "artifact_id",
    "change_id",
}


def _type_for(identifier: str) -> str:
    if identifier.startswith("F") and identifier[1:].isdigit():
        prefix = "F"
    elif identifier.startswith("T") and identifier[1:].isdigit():
        prefix = "T"
    else:
        prefix = identifier.split("-", 1)[0]
    return {
        "ROLE": "ROLE",
        "ACT": "ACTIVITY",
        "TASK": "BUSINESS_TASK",
        "CMD": "COMMAND",
        "RULE": "RULE",
        "DOM": "DOMAIN_OBJECT",
        "MOD": "BUSINESS_MODULE",
        "REQ": "REQUIREMENT",
        "AC": "ACCEPTANCE_CRITERION",
        "NFR": "NFR",
        "STATE": "STATE",
        "TRANS": "TRANSITION",
        "SVC": "SERVICE",
        "ENT": "ENTITY",
        "VO": "VALUE_OBJECT",
        "RESP": "RESPONSIBILITY",
        "API": "API_CONTRACT",
        "EVT": "EVENT_CONTRACT",
        "DATA": "DATA_CONTRACT",
        "ADR": "ADR",
        "F": "FEATURE",
        "T": "IMPLEMENTATION_TASK",
        "TEST": "TEST",
        "EVID": "EVIDENCE",
        "CHG": "CHANGE",
        "UNK": "UNKNOWN",
    }.get(prefix, prefix)


def _label(value: dict[str, object], identifier: str) -> str:
    for key in ("name", "title", "question", "description"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip().splitlines()[0][:200]
    return identifier


def _identity(value: dict[str, object]) -> str | None:
    for key in IDENTITY_KEYS:
        candidate = value.get(key)
        if isinstance(candidate, str) and (
            ID_PATTERN.match(candidate)
            or (candidate.startswith(("F", "T")) and candidate[1:].isdigit())
        ):
            return candidate
    # Nested implementation tasks conventionally use an ``id`` such as T001.
    task_id = value.get("task_id")
    if isinstance(task_id, str) and task_id.startswith("T") and task_id[1:].replace("-", "").isalnum():
        return task_id
    return None


def _walk(value: object) -> Iterator[dict[str, object]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _json_sources(root: Path) -> list[Path]:
    candidates: list[Path] = []
    for relative in (
        ".sdd/artifacts",
        ".sdd/features",
        ".sdd/verification",
        ".sdd/evidence",
        ".sdd/changes",
    ):
        base = resolve_within(root, relative)
        if base.exists():
            for path in base.rglob("*.json"):
                if "logs" in path.parts:
                    continue
                relative_parts = path.relative_to(root).parts
                if any(
                    relative_parts[offset : offset + 2] == (".sdd", "runtime")
                    for offset in range(max(0, len(relative_parts) - 1))
                ):
                    # Execution receipts are integrity anchors, not business
                    # or implementation graph artifacts.
                    continue
                resolved = path.resolve()
                if not resolved.is_relative_to(root):
                    raise ValueError(f"Trace source escapes project root: {path}")
                candidates.append(resolved)
    return sorted(set(candidates))


def _reference_values(key: str, value: object) -> list[str]:
    if key in NON_TRACE_REFERENCE_KEYS:
        return []
    if (
        key not in REFERENCE_KEYS
        and not key.endswith("_ref")
        and not key.endswith("_refs")
        and not key.endswith("_id")
        and not key.endswith("_ids")
    ):
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        values: list[str] = []
        for item in value:
            if isinstance(item, str):
                values.append(item)
            elif isinstance(item, dict):
                for candidate_key in ("id", "ref", "source_id"):
                    candidate = item.get(candidate_key)
                    if isinstance(candidate, str):
                        values.append(candidate)
                        break
        return values
    return []


def _owner_to_child(owner: str, key: str) -> bool:
    return (
        (owner.startswith("ACT-") and key == "task_ids")
        or (owner.startswith("TASK-") and key == "command_ids")
        or (owner.startswith("CMD-") and key == "rule_ids")
        or (owner.startswith("MOD-") and key == "domain_object_ids")
        or (owner.startswith("T") and owner[1:].isdigit() and key == "evidence_ids")
    )


def build_trace(
    project_root: Path | str,
    *,
    persist: bool = True,
) -> dict[str, object]:
    root = Path(project_root).resolve()
    nodes: dict[str, dict[str, object]] = {}
    records: list[tuple[dict[str, object], str]] = []
    duplicate_ids: list[dict[str, str]] = []

    for source in _json_sources(root):
        try:
            document = read_json(source)
        except (ValueError, OSError) as exc:
            duplicate_ids.append({"id": "", "source": source.relative_to(root).as_posix(), "message": str(exc)})
            continue
        source_name = source.relative_to(root).as_posix()
        for record in _walk(document):
            records.append((record, source_name))
            identifier = _identity(record)
            if identifier is None:
                continue
            node = {
                "id": identifier,
                "type": _type_for(identifier),
                "label": _label(record, identifier),
                "source": source_name,
            }
            if identifier in nodes and nodes[identifier]["source"] != source_name:
                existing_sources = nodes[identifier].setdefault("sources", [nodes[identifier]["source"]])
                if isinstance(existing_sources, list) and source_name not in existing_sources:
                    existing_sources.append(source_name)
            else:
                nodes[identifier] = node

    edges: dict[tuple[str, str, str], dict[str, str]] = {}
    broken: list[dict[str, str]] = []
    for record, source_name in records:
        owner = _identity(record)
        if owner is None:
            continue
        identity_key_values = {record.get(key) for key in IDENTITY_KEYS if isinstance(record.get(key), str)}
        for key, raw_value in record.items():
            if key in IDENTITY_KEYS or (key == "task_id" and raw_value in identity_key_values):
                continue
            for reference in _reference_values(key, raw_value):
                if not ID_PATTERN.match(reference) and not (reference.startswith("T") and reference[1:].isalnum()):
                    continue
                if reference not in nodes:
                    broken.append({"source": owner, "reference": reference, "field": key, "artifact": source_name})
                    continue
                if _owner_to_child(owner, key):
                    edge_from, edge_to = owner, reference
                else:
                    edge_from, edge_to = reference, owner
                relation = key
                edges[(edge_from, edge_to, relation)] = {"from": edge_from, "to": edge_to, "relation": relation}
            if key in PATH_REFERENCE_KEYS and isinstance(raw_value, list):
                for path_value in raw_value:
                    if not isinstance(path_value, str) or not path_value:
                        continue
                    normalized_path = path_value.replace("\\", "/")
                    external_id = f"PATH:{normalized_path}"
                    node_type = "TEST" if key == "test_paths" else "CODE"
                    nodes.setdefault(
                        external_id,
                        {"id": external_id, "type": node_type, "label": path_value, "source": source_name},
                    )
                    edges[(owner, external_id, key)] = {"from": owner, "to": external_id, "relation": key}

    graph: dict[str, object] = {
        "status": "PASS" if not broken and not duplicate_ids else "FAIL",
        "nodes": sorted(nodes.values(), key=lambda item: str(item["id"])),
        "edges": sorted(edges.values(), key=lambda item: (item["from"], item["to"], item["relation"])),
        "broken_references": sorted(broken, key=lambda item: (item["source"], item["reference"], item["field"])),
        "duplicate_ids": duplicate_ids,
    }
    if persist:
        atomic_write_json(resolve_within(root, ".sdd/traceability.json"), graph)
    return graph


def query_trace(project_root: Path | str, artifact_id: str, *, rebuild: bool = False) -> dict[str, object]:
    root = Path(project_root).resolve()
    graph_path = resolve_within(root, ".sdd/traceability.json")
    graph = build_trace(root) if rebuild or not graph_path.exists() else read_json(graph_path)
    nodes = {str(item["id"]): item for item in graph.get("nodes", []) if isinstance(item, dict) and "id" in item}
    if artifact_id not in nodes:
        raise KeyError(f"Trace node not found: {artifact_id}")
    edges = [item for item in graph.get("edges", []) if isinstance(item, dict)]
    forward_adjacency: dict[str, list[dict[str, str]]] = {}
    reverse_adjacency: dict[str, list[dict[str, str]]] = {}
    for edge in edges:
        source = str(edge.get("from"))
        target = str(edge.get("to"))
        forward_adjacency.setdefault(source, []).append(edge)
        reverse_adjacency.setdefault(target, []).append(edge)

    def traverse(adjacency: dict[str, list[dict[str, str]]], direction: str) -> list[dict[str, object]]:
        queue: deque[tuple[str, int]] = deque([(artifact_id, 0)])
        seen = {artifact_id}
        result: list[dict[str, object]] = []
        while queue:
            current, distance = queue.popleft()
            for edge in adjacency.get(current, []):
                other = str(edge["to"] if direction == "forward" else edge["from"])
                if other in seen:
                    continue
                seen.add(other)
                result.append(
                    {
                        "id": other,
                        "type": nodes.get(other, {}).get("type", "UNKNOWN"),
                        "label": nodes.get(other, {}).get("label", other),
                        "distance": distance + 1,
                        "via": edge.get("relation"),
                    }
                )
                queue.append((other, distance + 1))
        return sorted(result, key=lambda item: (item["distance"], item["id"]))

    return {
        "node": nodes[artifact_id],
        "forward": traverse(forward_adjacency, "forward"),
        "reverse": traverse(reverse_adjacency, "reverse"),
        "graph_status": graph.get("status", "INCOMPLETE"),
    }
