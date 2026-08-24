#!/usr/bin/env python3
"""Mechanical validator for cmb-yun-design Markdown artifacts.

Python 3.11 standard library only. This validator checks document shape, IDs,
links, dependency graphs, and planned paths. It cannot establish semantic truth,
completeness, feasibility, or the identity/authority of a human approver.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile
from typing import Iterable, Sequence


ID_PATTERN = re.compile(
    r"\b(?:ROLE|ACT|TASK|CMD|RULE|DOM|MOD|UNK|REQ|NFR|AC|STATE|TRANS|"
    r"SVC|ENT|VO|REL|RESP|ORM|ARCH|API|EVT|DATA|ADR)-\d{3}\b|"
    r"\b(?:F|T)\d{3}\b|\bCHG-\d{3}\b"
)
STAGE_FILES = {
    "model": "model.md",
    "spec": "spec.md",
    "design": "design.md",
    "plan": "plan.md",
}
STAGE_ORDER = ("model", "spec", "design", "plan")
REQUIRED_SECTIONS = {
    "model": (
        "Purpose and Scope", "Actors and Goals", "Business Activities",
        "Business Tasks", "Business Commands", "Business Rules",
        "Domain Concepts", "Business Modules", "Unknowns", "Traceability",
    ),
    "spec": (
        "Scope", "Functional Requirements", "Non-Functional Requirements",
        "Acceptance Criteria", "States", "Transitions", "Unknowns", "Coverage",
    ),
    "design": (
        "Design Inputs", "D1 System Architecture", "D1 Services",
        "D2 Data Design", "D2 Responsibilities and Mapping",
        "D2 Interfaces and Events", "Architecture Decisions", "Unknowns",
        "Traceability",
    ),
    "plan": (
        "Plan Inputs", "Features", "Tasks", "Execution Checkpoints",
        "Superpowers Handoff", "Unknowns",
    ),
    "change": (
        "Change Request", "Impact Analysis", "Earliest Affected Stage",
        "Stable ID Decisions", "Affected Artifacts", "Review Checkpoints",
        "Unknowns",
    ),
}
TABLE_HEADERS = {
    ("model", "Actors and Goals"): ("ID", "Actor", "Goal", "Source"),
    ("model", "Business Activities"): ("ID", "Activity", "Trigger", "Outcome", "Roles", "Tasks", "Source"),
    ("model", "Business Tasks"): ("ID", "Task", "Activity", "Role", "Description", "Source"),
    ("model", "Business Commands"): ("ID", "Command", "Initiator", "Task", "Intended Result", "Source"),
    ("model", "Business Rules"): ("ID", "Rule", "Applies To", "Source"),
    ("model", "Domain Concepts"): ("ID", "Term", "Meaning", "Business Evidence IDs", "Source"),
    ("model", "Business Modules"): ("ID", "Module", "Responsibility", "Owns Concepts", "Source"),
    ("model", "Unknowns"): ("ID", "Question", "Blocking", "Status", "Resolution", "Affects"),
    ("model", "Traceability"): ("Source ID", "Covered By", "Rationale"),
    ("spec", "Functional Requirements"): ("ID", "Requirement", "Source Model IDs", "Priority"),
    ("spec", "Non-Functional Requirements"): ("ID", "Quality or Constraint", "Measurement", "Threshold", "Source IDs"),
    ("spec", "Acceptance Criteria"): ("ID", "Requirement IDs", "Given", "When", "Then"),
    ("spec", "States"): ("ID", "Name", "Meaning", "Entry Condition", "Exit Condition"),
    ("spec", "Transitions"): ("ID", "From", "To", "Trigger", "Guard", "Result", "Requirement IDs"),
    ("spec", "Unknowns"): ("ID", "Question", "Blocking", "Status", "Resolution", "Affects"),
    ("spec", "Coverage"): ("Source ID", "Covered By", "Evidence Intent"),
    ("design", "D1 System Architecture"): ("ID", "Concern", "Decision", "Trace IDs"),
    ("design", "D1 Services"): ("ID", "Service or Component", "Responsibility", "Owns Modules", "Depends On", "Trace IDs"),
    ("design", "D2 Data Design"): ("ID", "Kind", "Name", "Definition or Mapping", "Trace IDs"),
    ("design", "D2 Responsibilities and Mapping"): ("ID", "Owner", "Responsibility or Mapping", "Trace IDs"),
    ("design", "D2 Interfaces and Events"): ("ID", "Kind", "Producer or Endpoint", "Consumer", "Contract or Payload Intent", "Trace IDs"),
    ("design", "Architecture Decisions"): ("ID", "Decision", "Alternatives", "Rationale", "Consequences", "Trace IDs"),
    ("design", "Unknowns"): ("ID", "Question", "Blocking", "Status", "Resolution", "Affects"),
    ("design", "Traceability"): ("Source ID", "Covered By", "Design Evidence"),
    ("plan", "Features"): ("ID", "Outcome", "Trace IDs", "Depends On", "Verification Summary"),
    ("plan", "Tasks"): ("ID", "Feature", "Trace IDs", "Depends On", "Expected Paths", "TDD Steps", "Verification", "Done Condition"),
    ("plan", "Execution Checkpoints"): ("After", "Review or Verification", "Required Evidence"),
    ("plan", "Unknowns"): ("ID", "Question", "Blocking", "Status", "Resolution", "Affects"),
    ("change", "Impact Analysis"): ("Area", "Current Fact or ID", "Requested Effect", "Risk or Compatibility Impact", "Evidence"),
    ("change", "Stable ID Decisions"): ("ID", "Decision", "Reason", "Replacement ID"),
    ("change", "Affected Artifacts"): ("Artifact", "Affected IDs", "Required Update", "Checkpoint Status"),
    ("change", "Review Checkpoints"): ("Stage", "Review Condition", "Approval or Validation State"),
    ("change", "Unknowns"): ("ID", "Question", "Blocking", "Status", "Resolution", "Affects"),
}
DEFINITION_SECTIONS = {
    "model": set(REQUIRED_SECTIONS["model"][1:8]) | {"Unknowns"},
    "spec": {"Functional Requirements", "Non-Functional Requirements", "Acceptance Criteria", "States", "Transitions", "Unknowns"},
    "design": {"D1 System Architecture", "D1 Services", "D2 Data Design", "D2 Responsibilities and Mapping", "D2 Interfaces and Events", "Architecture Decisions", "Unknowns"},
    "plan": {"Features", "Tasks", "Unknowns"},
    "change": {"Unknowns"},
}
ALLOWED_PREFIXES = {
    "model": {"ROLE", "ACT", "TASK", "CMD", "RULE", "DOM", "MOD", "UNK"},
    "spec": {"REQ", "NFR", "AC", "STATE", "TRANS", "UNK"},
    "design": {"ARCH", "SVC", "ENT", "VO", "REL", "RESP", "ORM", "API", "EVT", "DATA", "ADR", "UNK"},
    "plan": {"F", "T", "UNK"},
    "change": {"UNK"},
}
REQUIRED_PREFIX_GROUPS = {
    "model": tuple(({prefix}, prefix) for prefix in ("ROLE", "ACT", "TASK", "CMD", "RULE", "DOM", "MOD")),
    "spec": (({"REQ"}, "REQ"), ({"AC"}, "AC")),
    "design": (({"ARCH"}, "ARCH"), ({"SVC"}, "SVC"), ({"ENT", "VO", "REL", "RESP", "ORM", "API", "EVT", "DATA", "ADR"}, "a D2 design")),
    "plan": (({"F"}, "Fnnn feature"), ({"T"}, "Tnnn task")),
    "change": (({"CHG"}, "CHG"),),
}
TECH_TERMS = re.compile(
    r"\b(?:Java|Spring(?:\s+Boot)?|PostgreSQL|JWT|React|Kubernetes|Docker|"
    r"GraphQL|Kafka|Redis|MySQL|MongoDB|AWS|Azure|microservices?)\b",
    re.IGNORECASE,
)
PLACEHOLDER_PATTERN = re.compile(
    r"\bexample-project\b|\breplace\s+(?:with|the|every|all|examples?|this)\b|示例占位",
    re.IGNORECASE,
)
MODEL_RELATIONSHIPS = {
    "Business Activities": {
        "Roles": ({"ROLE"}, {"ROLE"}),
        "Tasks": ({"TASK"}, {"TASK"}),
    },
    "Business Tasks": {
        "Activity": ({"ACT"}, {"ACT"}),
        "Role": ({"ROLE"}, {"ROLE"}),
    },
    "Business Commands": {
        "Task": ({"TASK"}, {"TASK"}),
    },
    "Business Rules": {
        "Applies To": ({"CMD", "TASK"}, {"CMD", "TASK"}),
    },
    "Domain Concepts": {
        "Business Evidence IDs": ({"TASK", "CMD", "RULE"}, {"TASK", "CMD", "RULE"}),
    },
    "Business Modules": {
        "Owns Concepts": ({"DOM"}, {"DOM"}),
    },
}


@dataclass(frozen=True)
class Issue:
    level: str
    code: str
    path: Path
    message: str


@dataclass
class Table:
    heading: str
    headers: tuple[str, ...]
    rows: list[dict[str, str]]


@dataclass
class Document:
    stage: str
    path: Path
    meta: dict[str, str]
    headings: set[str]
    tables: dict[str, Table]
    text: str


def normalized(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def split_row(line: str) -> list[str]:
    stripped = line.strip().strip("|")
    return [cell.strip() for cell in stripped.split("|")]


def is_separator(line: str) -> bool:
    cells = split_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def parse_document(path: Path, expected_stage: str) -> tuple[Document | None, list[Issue]]:
    issues: list[Issue] = []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return None, [Issue("ERROR", "file.read", path, f"cannot read UTF-8 Markdown: {exc}")]

    lines = text.splitlines()
    meta: dict[str, str] = {}
    body_start = 0
    if not lines or lines[0].strip() != "---":
        issues.append(Issue("ERROR", "frontmatter.missing", path, "file must start with YAML frontmatter"))
    else:
        try:
            end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        except StopIteration:
            issues.append(Issue("ERROR", "frontmatter.unclosed", path, "frontmatter has no closing ---"))
            end = 0
        if end:
            body_start = end + 1
            for number, line in enumerate(lines[1:end], start=2):
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                if ":" not in line:
                    issues.append(Issue("ERROR", "frontmatter.scalar", path, f"line {number} is not a scalar key/value"))
                    continue
                key, value = line.split(":", 1)
                key = key.strip()
                if not key or key in meta:
                    issues.append(Issue("ERROR", "frontmatter.key", path, f"line {number} has an empty or duplicate key"))
                    continue
                meta[key] = scalar(value)

    headings: set[str] = set()
    tables: dict[str, Table] = {}
    current_heading = ""
    index = body_start
    while index < len(lines):
        heading_match = re.match(r"^##\s+(.+?)\s*$", lines[index])
        if heading_match:
            current_heading = heading_match.group(1).strip()
            headings.add(current_heading)
            index += 1
            continue
        if (
            current_heading
            and lines[index].lstrip().startswith("|")
            and index + 1 < len(lines)
            and is_separator(lines[index + 1])
        ):
            headers = tuple(split_row(lines[index]))
            if current_heading in tables:
                issues.append(Issue("ERROR", "table.duplicate", path, f"multiple tables under section '{current_heading}'"))
            rows: list[dict[str, str]] = []
            index += 2
            while index < len(lines) and lines[index].lstrip().startswith("|"):
                cells = split_row(lines[index])
                if len(cells) != len(headers):
                    issues.append(Issue("ERROR", "table.width", path, f"section '{current_heading}' row has {len(cells)} cells; expected {len(headers)}"))
                else:
                    rows.append(dict(zip(headers, cells)))
                index += 1
            tables[current_heading] = Table(current_heading, headers, rows)
            continue
        index += 1

    return Document(expected_stage, path, meta, headings, tables, text), issues


def id_prefix(identifier: str) -> str:
    if identifier.startswith("CHG-"):
        return "CHG"
    if re.fullmatch(r"[FT]\d{3}", identifier):
        return identifier[0]
    return identifier.split("-", 1)[0]


def ids_in(value: str) -> set[str]:
    return set(ID_PATTERN.findall(value))


def table_for(doc: Document, heading: str) -> Table | None:
    return doc.tables.get(heading)


def value_for(row: dict[str, str], header: str) -> str:
    wanted = normalized(header)
    for key, value in row.items():
        if normalized(key) == wanted:
            return value
    return ""


def definition_rows(doc: Document) -> Iterable[tuple[str, str, dict[str, str]]]:
    for heading in DEFINITION_SECTIONS.get(doc.stage, set()):
        table = doc.tables.get(heading)
        if not table:
            continue
        for row in table.rows:
            identifier = value_for(row, "ID")
            if identifier:
                yield heading, identifier, row


def required_stages(selected: str) -> tuple[str, ...]:
    if selected == "model":
        return ("model",)
    if selected == "spec":
        return ("model", "spec")
    if selected == "design":
        return ("model", "spec", "design")
    return STAGE_ORDER


def load_documents(root: Path, selected: str) -> tuple[list[Document], list[Issue]]:
    documents: list[Document] = []
    issues: list[Issue] = []
    if not root.exists() or not root.is_dir():
        return [], [Issue("ERROR", "root.missing", root, "docs root is not an existing directory")]
    for stage in required_stages(selected):
        path = root / STAGE_FILES[stage]
        if not path.is_file():
            issues.append(Issue("ERROR", "file.missing", path, f"required {stage} artifact is missing"))
            continue
        document, parse_issues = parse_document(path, stage)
        issues.extend(parse_issues)
        if document:
            documents.append(document)

    if selected in {"all", "change"}:
        changes_root = root / "changes"
        if changes_root.exists():
            resolved_root = root.resolve()
            for path in sorted(changes_root.glob("CHG-*/impact.md")):
                try:
                    resolved = path.resolve()
                    resolved.relative_to(resolved_root)
                except (OSError, ValueError):
                    issues.append(Issue("ERROR", "change.path", path, "change artifact resolves outside docs root"))
                    continue
                document, parse_issues = parse_document(path, "change")
                issues.extend(parse_issues)
                if document:
                    documents.append(document)
    return documents, issues


def validate_shape(doc: Document) -> list[Issue]:
    issues: list[Issue] = []
    required_meta = {"schema-version", "stage", "project", "status", "template"}
    for key in sorted(required_meta - doc.meta.keys()):
        issues.append(Issue("ERROR", "frontmatter.required", doc.path, f"missing frontmatter key '{key}'"))
    if doc.meta.get("stage") != doc.stage:
        issues.append(Issue("ERROR", "frontmatter.stage", doc.path, f"stage must be '{doc.stage}'"))
    if doc.meta.get("schema-version") != "1":
        issues.append(Issue("ERROR", "frontmatter.version", doc.path, "schema-version must be 1"))
    template_is_false = doc.meta.get("template", "").lower() == "false"
    if not template_is_false:
        issues.append(Issue("ERROR", "template.active", doc.path, "template must be false after replacing every example"))
    elif PLACEHOLDER_PATTERN.search(doc.text):
        issues.append(Issue("ERROR", "template.placeholder", doc.path, "template=false artifact still contains an example/replacement marker"))

    allowed_statuses = {
        "model": {"draft", "approved"},
        "spec": {"draft", "approved"},
        "design": {"draft", "approved"},
        "plan": {"draft", "validated"},
        "change": {"draft", "assessed"},
    }[doc.stage]
    status = doc.meta.get("status", "")
    if status not in allowed_statuses:
        issues.append(Issue("ERROR", "status.value", doc.path, f"status must be one of {sorted(allowed_statuses)}"))
    elif status == "draft":
        issues.append(Issue("WARNING", "status.draft", doc.path, "artifact is still draft"))
    if status == "approved":
        if not doc.meta.get("approved-by") or not doc.meta.get("approved-at"):
            issues.append(Issue("ERROR", "approval.fields", doc.path, "approved status requires approved-by and approved-at; fields do not prove identity"))

    if doc.stage == "change":
        change_id = doc.meta.get("change-id", "")
        if not re.fullmatch(r"CHG-\d{3}", change_id):
            issues.append(Issue("ERROR", "change.id", doc.path, "change-id must match CHG-NNN"))
        elif doc.path.parent.name != change_id:
            issues.append(Issue("ERROR", "change.directory", doc.path, "parent directory must equal change-id"))
        if doc.meta.get("earliest-stage") not in STAGE_ORDER:
            issues.append(Issue("ERROR", "change.earliest", doc.path, "earliest-stage must be model, spec, design, or plan"))

    for heading in REQUIRED_SECTIONS[doc.stage]:
        if heading not in doc.headings:
            issues.append(Issue("ERROR", "section.missing", doc.path, f"missing section '## {heading}'"))
    for (stage, heading), expected in TABLE_HEADERS.items():
        if stage != doc.stage:
            continue
        table = doc.tables.get(heading)
        if not table:
            issues.append(Issue("ERROR", "table.missing", doc.path, f"missing table under '## {heading}'"))
            continue
        actual = {normalized(header) for header in table.headers}
        missing = [header for header in expected if normalized(header) not in actual]
        if missing:
            issues.append(Issue("ERROR", "table.headers", doc.path, f"table '{heading}' is missing columns: {', '.join(missing)}"))
    return issues


def collect_definitions(documents: Sequence[Document]) -> tuple[dict[str, tuple[Document, str]], list[Issue]]:
    definitions: dict[str, tuple[Document, str]] = {}
    issues: list[Issue] = []
    for doc in documents:
        if doc.stage == "change":
            change_id = doc.meta.get("change-id", "")
            if re.fullmatch(r"CHG-\d{3}", change_id):
                if change_id in definitions:
                    issues.append(Issue("ERROR", "id.duplicate", doc.path, f"duplicate definition '{change_id}'"))
                else:
                    definitions[change_id] = (doc, "frontmatter")
        for heading, identifier, _row in definition_rows(doc):
            if not ID_PATTERN.fullmatch(identifier):
                issues.append(Issue("ERROR", "id.format", doc.path, f"'{identifier}' in '{heading}' is not a supported stable ID"))
                continue
            prefix = id_prefix(identifier)
            if prefix not in ALLOWED_PREFIXES[doc.stage]:
                issues.append(Issue("ERROR", "id.stage", doc.path, f"'{identifier}' cannot be defined in {doc.stage}"))
            if identifier in definitions:
                owner = definitions[identifier][0].path
                issues.append(Issue("ERROR", "id.duplicate", doc.path, f"duplicate definition '{identifier}'; first defined in {owner}"))
            else:
                definitions[identifier] = (doc, heading)
    return definitions, issues


def validate_references(documents: Sequence[Document], definitions: dict[str, tuple[Document, str]]) -> list[Issue]:
    issues: list[Issue] = []
    for doc in documents:
        definition_headings = DEFINITION_SECTIONS.get(doc.stage, set())
        for heading, table in doc.tables.items():
            for row in table.rows:
                definition_id = value_for(row, "ID") if heading in definition_headings else ""
                for value in row.values():
                    for identifier in ids_in(value):
                        if identifier == definition_id:
                            continue
                        if identifier not in definitions:
                            issues.append(Issue("ERROR", "ref.missing", doc.path, f"'{identifier}' referenced in '{heading}' has no loaded definition"))
    return issues


def validate_required_ids(documents: Sequence[Document], definitions: dict[str, tuple[Document, str]]) -> list[Issue]:
    issues: list[Issue] = []
    for doc in documents:
        prefixes = {id_prefix(identifier) for identifier, (owner, _) in definitions.items() if owner is doc}
        for alternatives, label in REQUIRED_PREFIX_GROUPS[doc.stage]:
            if not prefixes & alternatives:
                issues.append(Issue("ERROR", "id.required", doc.path, f"{doc.stage} requires at least one {label} definition"))
    return issues


def validate_model_relationships(documents: Sequence[Document]) -> list[Issue]:
    model = doc_by_stage(documents, "model")
    if not model:
        return []
    issues: list[Issue] = []
    for heading, fields in MODEL_RELATIONSHIPS.items():
        table = table_for(model, heading)
        if not table:
            continue
        for row in table.rows:
            owner = value_for(row, "ID") or f"row in {heading}"
            for field, (allowed, required) in fields.items():
                raw = value_for(row, field).strip()
                references = ids_in(raw)
                if not raw or not references:
                    issues.append(Issue("ERROR", "relationship.empty", model.path, f"{owner} field '{field}' requires stable-ID links"))
                    continue
                prefixes = {id_prefix(identifier) for identifier in references}
                disallowed = prefixes - allowed
                if disallowed:
                    issues.append(Issue("ERROR", "relationship.prefix", model.path, f"{owner} field '{field}' contains disallowed prefixes: {', '.join(sorted(disallowed))}"))
                if not prefixes & required:
                    issues.append(Issue("ERROR", "relationship.required", model.path, f"{owner} field '{field}' needs at least one of: {', '.join(sorted(required))}"))
    return issues


def validate_unknowns(documents: Sequence[Document]) -> list[Issue]:
    issues: list[Issue] = []
    for doc in documents:
        table = doc.tables.get("Unknowns")
        if not table:
            continue
        for row in table.rows:
            identifier = value_for(row, "ID") or "unknown row"
            blocking = value_for(row, "Blocking").strip().lower()
            status = value_for(row, "Status").strip().lower()
            if blocking in {"yes", "true", "y", "1"} and status in {"open", "unresolved", "pending", ""}:
                issues.append(Issue("ERROR", "unknown.blocking", doc.path, f"{identifier} is open and blocking"))
    return issues


def doc_by_stage(documents: Sequence[Document], stage: str) -> Document | None:
    return next((doc for doc in documents if doc.stage == stage), None)


def validate_gates(documents: Sequence[Document], selected: str) -> list[Issue]:
    issues: list[Issue] = []
    required_approved: tuple[str, ...]
    if selected == "model":
        required_approved = ()
    elif selected == "spec":
        required_approved = ("model",)
    elif selected == "design":
        required_approved = ("model", "spec")
    else:
        required_approved = ("model", "spec", "design")
    for stage in required_approved:
        doc = doc_by_stage(documents, stage)
        if doc and doc.meta.get("status") != "approved":
            issues.append(Issue("ERROR", "gate.approval", doc.path, f"{stage} must be explicitly approved before validating {selected}"))
    return issues


def first_id(row: dict[str, str], header: str) -> str:
    values = sorted(ids_in(value_for(row, header)))
    return values[0] if values else ""


def validate_spec(documents: Sequence[Document], definitions: dict[str, tuple[Document, str]]) -> list[Issue]:
    spec = doc_by_stage(documents, "spec")
    if not spec:
        return []
    issues: list[Issue] = []
    model_ids = {identifier for identifier, (doc, _) in definitions.items() if doc.stage == "model" and id_prefix(identifier) != "UNK"}
    sourced_model: set[str] = set()
    requirements: set[str] = set()
    for heading, source_header in (("Functional Requirements", "Source Model IDs"), ("Non-Functional Requirements", "Source IDs")):
        table = table_for(spec, heading)
        if not table:
            continue
        for row in table.rows:
            requirement = value_for(row, "ID")
            requirements.add(requirement)
            sources = ids_in(value_for(row, source_header)) & model_ids
            sourced_model.update(sources)
            if not sources:
                issues.append(Issue("ERROR", "coverage.requirement-source", spec.path, f"{requirement} has no model source ID"))
    for identifier in sorted(model_ids - sourced_model):
        issues.append(Issue("ERROR", "coverage.model", spec.path, f"model definition {identifier} is not sourced by any REQ/NFR"))

    covered_requirements: set[str] = set()
    ac_table = table_for(spec, "Acceptance Criteria")
    if ac_table:
        for row in ac_table.rows:
            criterion = value_for(row, "ID")
            refs = ids_in(value_for(row, "Requirement IDs"))
            valid = refs & requirements
            covered_requirements.update(valid)
            if not valid:
                issues.append(Issue("ERROR", "coverage.acceptance", spec.path, f"{criterion} does not reference a defined REQ/NFR"))
    for identifier in sorted(requirements - covered_requirements):
        issues.append(Issue("ERROR", "coverage.requirement", spec.path, f"{identifier} has no acceptance criterion"))

    state_ids = {identifier for identifier, (doc, _) in definitions.items() if doc is spec and id_prefix(identifier) == "STATE"}
    functional_ids = {identifier for identifier in requirements if id_prefix(identifier) == "REQ"}
    transition_table = table_for(spec, "Transitions")
    if transition_table:
        for row in transition_table.rows:
            transition = value_for(row, "ID")
            for endpoint_name in ("From", "To"):
                endpoint = first_id(row, endpoint_name)
                if endpoint not in state_ids:
                    issues.append(Issue("ERROR", "transition.endpoint", spec.path, f"{transition} {endpoint_name.lower()} endpoint '{endpoint or value_for(row, endpoint_name)}' is not a defined STATE"))
            if not (ids_in(value_for(row, "Requirement IDs")) & functional_ids):
                issues.append(Issue("ERROR", "transition.requirement", spec.path, f"{transition} must reference at least one defined REQ"))
    return issues


def validate_design_coverage(documents: Sequence[Document], definitions: dict[str, tuple[Document, str]]) -> list[Issue]:
    design = doc_by_stage(documents, "design")
    if not design:
        return []
    issues: list[Issue] = []
    upstream = {identifier for identifier, (doc, _) in definitions.items() if doc.stage == "spec" and id_prefix(identifier) in {"REQ", "NFR", "AC"}}
    covered: set[str] = set()
    for heading, identifier, row in definition_rows(design):
        if id_prefix(identifier) == "UNK":
            continue
        traces = ids_in(value_for(row, "Trace IDs")) & upstream
        covered.update(traces)
        if not traces:
            issues.append(Issue("ERROR", "coverage.design-trace", design.path, f"{identifier} in '{heading}' has no REQ/NFR/AC trace"))
    for identifier in sorted(upstream - covered):
        issues.append(Issue("ERROR", "coverage.design", design.path, f"{identifier} is not covered by a design definition"))
    return issues


def dependency_map(table: Table | None, id_header: str = "ID") -> dict[str, set[str]]:
    if not table:
        return {}
    result: dict[str, set[str]] = {}
    for row in table.rows:
        identifier = value_for(row, id_header)
        if identifier:
            result[identifier] = ids_in(value_for(row, "Depends On"))
    return result


def graph_issues(graph: dict[str, set[str]], path: Path, label: str) -> list[Issue]:
    issues: list[Issue] = []
    nodes = set(graph)
    for node, deps in graph.items():
        for dep in sorted(deps - nodes):
            issues.append(Issue("ERROR", "dag.missing", path, f"{label} {node} depends on undefined {dep}"))

    visiting: set[str] = set()
    visited: set[str] = set()
    stack: list[str] = []
    reported: set[tuple[str, ...]] = set()

    def visit(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            start = stack.index(node)
            cycle = tuple(stack[start:] + [node])
            if cycle not in reported:
                reported.add(cycle)
                issues.append(Issue("ERROR", "dag.cycle", path, f"{label} dependency cycle: {' -> '.join(cycle)}"))
            return
        visiting.add(node)
        stack.append(node)
        for dep in sorted(graph.get(node, set()) & nodes):
            visit(dep)
        stack.pop()
        visiting.remove(node)
        visited.add(node)

    for node in sorted(nodes):
        visit(node)
    return issues


def safe_relative_path(value: str) -> bool:
    candidate = value.strip().replace("\\", "/")
    if not candidate or candidate == "-":
        return False
    if candidate.startswith(("/", "//")) or re.match(r"^[A-Za-z]:", candidate):
        return False
    path = PurePosixPath(candidate)
    return path.is_absolute() is False and ".." not in path.parts and candidate not in {".", ""}


def split_paths(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"<br\s*/?>|[,;\n]", value, flags=re.IGNORECASE) if part.strip()]


def validate_plan(documents: Sequence[Document], definitions: dict[str, tuple[Document, str]]) -> list[Issue]:
    plan = doc_by_stage(documents, "plan")
    if not plan:
        return []
    issues: list[Issue] = []
    feature_table = table_for(plan, "Features")
    task_table = table_for(plan, "Tasks")
    issues.extend(graph_issues(dependency_map(feature_table), plan.path, "feature"))
    issues.extend(graph_issues(dependency_map(task_table), plan.path, "task"))

    design_prefixes = {"ARCH", "SVC", "ENT", "VO", "REL", "RESP", "ORM", "API", "EVT", "DATA", "ADR"}
    requirement_prefixes = {"REQ", "NFR", "AC"}
    spec_trace_ids = {identifier for identifier, (owner, _) in definitions.items() if owner.stage == "spec" and id_prefix(identifier) in requirement_prefixes}
    design_trace_ids = {identifier for identifier, (owner, _) in definitions.items() if owner.stage == "design" and id_prefix(identifier) in design_prefixes}
    feature_ids = set(dependency_map(feature_table))
    feature_traces: dict[str, set[str]] = {}
    task_traces_by_feature: dict[str, set[str]] = {}
    used_features: set[str] = set()
    if feature_table:
        for row in feature_table.rows:
            identifier = value_for(row, "ID")
            traces = ids_in(value_for(row, "Trace IDs"))
            feature_traces[identifier] = traces
            if not {item for item in traces if id_prefix(item) in requirement_prefixes}:
                issues.append(Issue("ERROR", "coverage.feature-requirement", plan.path, f"{identifier} has no REQ/NFR/AC trace"))
            if not {item for item in traces if id_prefix(item) in design_prefixes}:
                issues.append(Issue("ERROR", "coverage.feature-design", plan.path, f"{identifier} has no design trace"))
    if task_table:
        for row in task_table.rows:
            identifier = value_for(row, "ID")
            feature = first_id(row, "Feature")
            if feature not in feature_ids:
                issues.append(Issue("ERROR", "task.feature", plan.path, f"{identifier} references undefined feature '{feature or value_for(row, 'Feature')}'"))
            else:
                used_features.add(feature)
            traces = ids_in(value_for(row, "Trace IDs"))
            if feature in feature_ids:
                task_traces_by_feature.setdefault(feature, set()).update(traces)
            if not {item for item in traces if id_prefix(item) in requirement_prefixes}:
                issues.append(Issue("ERROR", "coverage.task-requirement", plan.path, f"{identifier} has no REQ/NFR/AC trace"))
            if not {item for item in traces if id_prefix(item) in design_prefixes}:
                issues.append(Issue("ERROR", "coverage.task-design", plan.path, f"{identifier} has no design trace"))
            paths = split_paths(value_for(row, "Expected Paths"))
            if not paths:
                issues.append(Issue("ERROR", "path.missing", plan.path, f"{identifier} has no expected paths"))
            for path_value in paths:
                if not safe_relative_path(path_value):
                    issues.append(Issue("ERROR", "path.traversal", plan.path, f"{identifier} planned path '{path_value}' is absolute, empty, or traverses upward"))
            for header, code in (("TDD Steps", "task.tdd"), ("Verification", "task.verification"), ("Done Condition", "task.done")):
                if not value_for(row, header).strip() or value_for(row, header).strip() == "-":
                    issues.append(Issue("ERROR", code, plan.path, f"{identifier} requires '{header}'"))
    for feature in sorted(feature_ids - used_features):
        issues.append(Issue("ERROR", "coverage.feature-task", plan.path, f"{feature} has no implementation task"))
    covered_specs = set().union(*(traces & spec_trace_ids for traces in feature_traces.values())) if feature_traces else set()
    missing_specs = spec_trace_ids - covered_specs
    if missing_specs:
        issues.append(Issue("ERROR", "coverage.plan-feature", plan.path, f"REQ/NFR/AC definitions missing from all feature traces: {', '.join(sorted(missing_specs))}"))
    for feature, traces in feature_traces.items():
        required_task_traces = traces & (spec_trace_ids | design_trace_ids)
        missing_task_traces = required_task_traces - task_traces_by_feature.get(feature, set())
        if missing_task_traces:
            issues.append(Issue("ERROR", "coverage.feature-task-trace", plan.path, f"{feature} trace IDs not covered by any task in that feature: {', '.join(sorted(missing_task_traces))}"))
    return issues


def validate_service_graph(documents: Sequence[Document]) -> list[Issue]:
    design = doc_by_stage(documents, "design")
    if not design:
        return []
    return graph_issues(dependency_map(table_for(design, "D1 Services")), design.path, "service")


def validate_technology_leakage(documents: Sequence[Document]) -> list[Issue]:
    issues: list[Issue] = []
    for doc in documents:
        if doc.stage not in {"model", "spec"}:
            continue
        matches = sorted({match.group(0) for match in TECH_TERMS.finditer(doc.text)}, key=str.lower)
        if matches:
            issues.append(Issue("WARNING", "boundary.technology", doc.path, f"possible technology leakage in {doc.stage}: {', '.join(matches)}; explicit constraints may be legitimate but require review"))
    return issues


def validate_docs(root: Path, selected: str) -> list[Issue]:
    documents, issues = load_documents(root, selected)
    for doc in documents:
        issues.extend(validate_shape(doc))
    definitions, definition_issues = collect_definitions(documents)
    issues.extend(definition_issues)
    issues.extend(validate_required_ids(documents, definitions))
    issues.extend(validate_references(documents, definitions))
    issues.extend(validate_model_relationships(documents))
    issues.extend(validate_unknowns(documents))
    issues.extend(validate_gates(documents, selected))
    issues.extend(validate_spec(documents, definitions))
    issues.extend(validate_design_coverage(documents, definitions))
    issues.extend(validate_service_graph(documents))
    issues.extend(validate_plan(documents, definitions))
    issues.extend(validate_technology_leakage(documents))
    return sorted(issues, key=lambda item: (str(item.path), item.level != "ERROR", item.code, item.message))


def print_issues(issues: Sequence[Issue]) -> None:
    errors = sum(issue.level == "ERROR" for issue in issues)
    warnings = sum(issue.level == "WARNING" for issue in issues)
    print("Scope: mechanical Markdown/frontmatter, stable IDs, references, coverage, DAGs, and planned paths.")
    print("Limit: this cannot prove semantic truth, completeness, feasibility, or human approval identity/authority.")
    if not issues:
        print("OK: 0 errors, 0 warnings")
        return
    for issue in issues:
        print(f"{issue.level} [{issue.code}] {issue.path}: {issue.message}")
    print(f"Result: {errors} error(s), {warnings} warning(s)")


def replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise AssertionError(f"self-test fixture text missing in {path.name}: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def run_self_test() -> int:
    templates = Path(__file__).resolve().parent.parent / "templates"
    failures: list[str] = []

    def expect(condition: bool, message: str) -> None:
        if not condition:
            failures.append(message)

    def set_table_cell(path: Path, heading: str, row_id: str, header: str, new_value: str) -> str:
        lines = path.read_text(encoding="utf-8").splitlines()
        section = f"## {heading}"
        section_index = lines.index(section)
        header_index = next(index for index in range(section_index + 1, len(lines)) if lines[index].startswith("|"))
        headers = split_row(lines[header_index])
        column = headers.index(header)
        row_index = next(index for index in range(header_index + 2, len(lines)) if split_row(lines[index])[0] == row_id)
        cells = split_row(lines[row_index])
        old_value = cells[column]
        cells[column] = new_value
        lines[row_index] = "| " + " | ".join(cells) + " |"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return old_value

    with tempfile.TemporaryDirectory(prefix="cmb-yun-design-self-test-") as temp:
        root = Path(temp) / "docs"
        root.mkdir()
        for stage in STAGE_ORDER:
            shutil.copyfile(templates / f"{stage}.md", root / f"{stage}.md")
        change_dir = root / "changes" / "CHG-001"
        change_dir.mkdir(parents=True)
        shutil.copyfile(templates / "change-impact.md", change_dir / "impact.md")

        draft_issues = validate_docs(root, "all")
        draft_codes = {issue.code for issue in draft_issues}
        expect("template.active" in draft_codes, "copied templates must be rejected while template=true")
        expect("template.placeholder" not in draft_codes, "template=true must retain usable replacement instructions without placeholder errors")
        expect("unknown.blocking" in draft_codes, "open blocking unknowns must be rejected")
        expect("gate.approval" in draft_codes, "draft upstream stages must fail promotion gates")

        model = root / "model.md"
        replace_once(model, "template: true", "template: false")
        placeholder_codes = {issue.code for issue in validate_docs(root, "model")}
        expect("template.placeholder" in placeholder_codes, "template=false must reject retained fixture placeholders")

        for path in [root / f"{stage}.md" for stage in STAGE_ORDER] + [change_dir / "impact.md"]:
            text = path.read_text(encoding="utf-8")
            text = text.replace("template: true", "template: false")
            text = text.replace("| Yes | Open |", "| No | Resolved |")
            text = text.replace("example-project", "self-test-project")
            text = re.sub(r"(?i)\breplace\b", "derive", text)
            text = re.sub(r"(?i)\bexamples?\b", "fixture", text)
            path.write_text(text, encoding="utf-8")
        for stage in ("model", "spec", "design"):
            path = root / f"{stage}.md"
            text = path.read_text(encoding="utf-8")
            text = text.replace("status: draft", "status: approved", 1)
            text = text.replace('approved-by: ""', "approved-by: explicit-user-invocation", 1)
            text = text.replace('approved-at: ""', "approved-at: 2026-01-01T00:00:00Z", 1)
            path.write_text(text, encoding="utf-8")
        replace_once(root / "plan.md", "status: draft", "status: validated")
        replace_once(change_dir / "impact.md", "status: draft", "status: assessed")

        clean_issues = validate_docs(root, "all")
        clean_errors = [issue for issue in clean_issues if issue.level == "ERROR"]
        expect(not clean_errors, "resolved fixture should have no errors: " + "; ".join(f"{issue.code}: {issue.message}" for issue in clean_errors))

        rule_source = set_table_cell(model, "Business Rules", "RULE-001", "Applies To", "CMD-001")
        rule_source_codes = {issue.code for issue in validate_docs(root, "model")}
        expect("relationship.required" not in rule_source_codes, "a rule may use one valid CMD or TASK business source")
        set_table_cell(model, "Business Rules", "RULE-001", "Applies To", rule_source)

        concept_source = set_table_cell(model, "Domain Concepts", "DOM-001", "Business Evidence IDs", "RULE-001")
        concept_source_codes = {issue.code for issue in validate_docs(root, "model")}
        expect("relationship.required" not in concept_source_codes, "a domain concept may use one valid TASK, CMD, or RULE business source")
        set_table_cell(model, "Domain Concepts", "DOM-001", "Business Evidence IDs", concept_source)

        model_text = model.read_text(encoding="utf-8")
        role_row = next(line for line in model_text.splitlines() if line.startswith("| ROLE-001 |"))
        model.write_text(model_text.replace(role_row + "\n", "", 1), encoding="utf-8")
        missing_definition_codes = {issue.code for issue in validate_docs(root, "model")}
        expect("id.required" in missing_definition_codes, "core stage definition types must not be empty")
        model.write_text(model_text, encoding="utf-8")

        replace_once(model, "stage: model", "stage: spec")
        wrong_stage_codes = {issue.code for issue in validate_docs(root, "model")}
        expect("frontmatter.stage" in wrong_stage_codes, "artifact filename/stage mismatch must be rejected")
        replace_once(model, "stage: spec", "stage: model")

        for heading, row_id, header in (
            ("Business Tasks", "TASK-001", "Activity"),
            ("Business Tasks", "TASK-001", "Role"),
            ("Business Commands", "CMD-001", "Task"),
        ):
            old_value = set_table_cell(model, heading, row_id, header, "")
            relationship_codes = {issue.code for issue in validate_docs(root, "model")}
            expect("relationship.empty" in relationship_codes, f"empty {row_id} {header} relationship must be rejected")
            set_table_cell(model, heading, row_id, header, old_value)

        spec = root / "spec.md"
        old_requirements = set_table_cell(spec, "Transitions", "TRANS-001", "Requirement IDs", "")
        transition_codes = {issue.code for issue in validate_docs(root, "spec")}
        expect("transition.requirement" in transition_codes, "transition without a REQ trace must be rejected")
        set_table_cell(spec, "Transitions", "TRANS-001", "Requirement IDs", old_requirements)

        plan = root / "plan.md"
        replace_once(plan, "src/request_domain.py", "../outside.py")
        traversal_codes = {issue.code for issue in validate_docs(root, "plan")}
        expect("path.traversal" in traversal_codes, "upward planned path must be rejected")
        replace_once(plan, "../outside.py", "src/request_domain.py")

        feature_trace = set_table_cell(plan, "Features", "F001", "Trace IDs", "REQ-001, AC-001, ARCH-001, API-001")
        feature_coverage_codes = {issue.code for issue in validate_docs(root, "plan")}
        expect("coverage.plan-feature" in feature_coverage_codes, "all REQ/NFR/AC definitions must be covered by a feature")
        set_table_cell(plan, "Features", "F001", "Trace IDs", feature_trace)

        task_trace = set_table_cell(plan, "Tasks", "T002", "Trace IDs", "REQ-001, AC-001, API-001")
        task_coverage_codes = {issue.code for issue in validate_docs(root, "plan")}
        expect("coverage.feature-task-trace" in task_coverage_codes, "feature NFR/AC/design traces must be covered by one of its tasks")
        set_table_cell(plan, "Tasks", "T002", "Trace IDs", task_trace)

        text = plan.read_text(encoding="utf-8")
        feature_row = next(line for line in text.splitlines() if line.startswith("| F001 |"))
        cells = split_row(feature_row)
        cells[3] = "F001"
        cycle_row = "| " + " | ".join(cells) + " |"
        plan.write_text(text.replace(feature_row, cycle_row, 1), encoding="utf-8")
        cycle_codes = {issue.code for issue in validate_docs(root, "plan")}
        expect("dag.cycle" in cycle_codes, "feature self-cycle must be rejected")

    if failures:
        for failure in failures:
            print(f"SELF-TEST FAIL: {failure}")
        return 1
    print("SELF-TEST PASS: template markers, gates/blockers, model relationships, transition trace, feature/task coverage, stage/path checks, and DAG cycles")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Mechanically validate cmb-yun-design Markdown artifacts.",
        epilog=(
            "This tool cannot prove semantic truth, completeness, feasibility, or "
            "human approval identity/authority. Technology leakage is a heuristic warning."
        ),
    )
    parser.add_argument(
        "root",
        nargs="?",
        default="docs/cmb-yun-design",
        help="design docs root (default: docs/cmb-yun-design)",
    )
    parser.add_argument(
        "--stage",
        choices=("model", "spec", "design", "plan", "change", "all"),
        default="all",
        help="validate a stage with its prerequisites, or all (default: all)",
    )
    parser.add_argument(
        "--strict-warnings",
        action="store_true",
        help="return failure when warnings are present",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run deterministic temporary-fixture tests and exit",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.self_test:
        return run_self_test()
    issues = validate_docs(Path(args.root), args.stage)
    print_issues(issues)
    has_errors = any(issue.level == "ERROR" for issue in issues)
    has_warnings = any(issue.level == "WARNING" for issue in issues)
    return 1 if has_errors or (args.strict_warnings and has_warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
