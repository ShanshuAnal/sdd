"""Deterministic Markdown views generated from canonical JSON artifacts."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable

from .io import atomic_write_text, read_json, resolve_within
from .planning import load_feature


ARTIFACT_VIEWS = {
    "model": (".sdd/artifacts/business-model.json", "docs/sdd/business/business-model.md", "Business Model"),
    "spec": (".sdd/artifacts/system-spec.json", "docs/sdd/spec/system-spec.md", "System Specification"),
    "design": (".sdd/artifacts/technical-design.json", "docs/sdd/design/technical-design.md", "Technical Design"),
    "plan": (".sdd/artifacts/system-plan.json", "docs/sdd/features/system-plan.md", "System Plan"),
}


SECTION_ORDER = {
    "model": [
        "metadata",
        "roles",
        "activities",
        "tasks",
        "commands",
        "rules",
        "domain_objects",
        "business_modules",
        "unknowns",
    ],
    "spec": [
        "metadata",
        "scope",
        "actors",
        "requirements",
        "business_rules",
        "state_machines",
        "nfrs",
        "acceptance_criteria",
        "unknowns",
    ],
    "design": [
        "metadata",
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
    ],
    "plan": ["metadata", "features", "unknowns"],
    "feature": [
        "metadata",
        "feature_id",
        "name",
        "requirement_ids",
        "acceptance_criteria_ids",
        "business_rule_ids",
        "design_refs",
        "scope",
        "out_of_scope",
        "contracts",
        "tasks",
        "unknowns",
    ],
    "verification": [
        "metadata",
        "feature_id",
        "status",
        "requirements",
        "acceptance_criteria",
        "checks",
        "evidence_ids",
        "issues",
    ],
    "convergence": ["metadata", "status", "checks", "issues", "metrics", "human_decisions_required"],
    "change": ["change_id", "requirement", "status", "created_at", "baseline_hashes", "unknowns"],
}


def _humanize(name: str) -> str:
    return name.replace("_", " ").strip().title()


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        if all(not isinstance(item, (dict, list)) for item in value):
            text = ", ".join(str(item) for item in value)
        else:
            text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    elif isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        text = str(value)
    return text.replace("|", "\\|").replace("\r", "").replace("\n", "<br>")


def _preferred_columns(rows: list[dict[str, object]]) -> list[str]:
    all_keys: list[str] = []
    for preferred in (
        "id",
        "feature_id",
        "task_id",
        "name",
        "title",
        "description",
        "status",
        "source_ids",
        "requirement_ids",
        "acceptance_criteria_ids",
        "depends_on",
    ):
        if any(preferred in row for row in rows):
            all_keys.append(preferred)
    for row in rows:
        for key in row:
            if key not in all_keys:
                all_keys.append(key)
    return all_keys


def _render_table(rows: list[dict[str, object]]) -> list[str]:
    if not rows:
        return ["_None._"]
    columns = _preferred_columns(rows)
    lines = [
        "| " + " | ".join(_humanize(column) for column in columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_cell(row.get(column)) for column in columns) + " |")
    return lines


def _render_value(value: object) -> list[str]:
    if isinstance(value, list):
        if all(isinstance(item, dict) for item in value):
            return _render_table(value)
        if not value:
            return ["_None._"]
        return [f"- {_cell(item)}" for item in value]
    if isinstance(value, dict):
        return _render_table([value])
    if value in (None, ""):
        return ["_Not specified._"]
    return [str(value)]


def _approval_for(root: Path, source: Path) -> dict[str, object] | None:
    approvals_path = root / ".sdd" / "approvals.json"
    if not approvals_path.exists():
        return None
    approvals = read_json(approvals_path)
    relative = source.relative_to(root).as_posix()
    for value in approvals.values():
        if isinstance(value, dict) and str(value.get("artifact", "")).replace("\\", "/") == relative:
            return value
    return None


def render_document(
    project_root: Path | str,
    source: Path,
    destination: Path,
    *,
    title: str,
    kind: str,
) -> Path:
    root = Path(project_root).resolve()
    source = resolve_within(root, source)
    destination = resolve_within(root, destination)
    data = read_json(source)
    metadata = data.get("metadata", {}) if isinstance(data.get("metadata"), dict) else {}
    artifact_id = metadata.get("artifact_id", data.get("id", data.get("feature_id", source.stem)))
    approval = _approval_for(root, source)
    lines = [
        f"# {title}",
        "",
        f"- Artifact ID: `{artifact_id}`",
        f"- Canonical source: `{source.relative_to(root).as_posix()}`",
        f"- Trace reference: `.sdd/traceability.json#{artifact_id}`",
        f"- Approval: `{'APPROVED' if approval else 'NOT APPROVED'}`",
    ]
    if approval:
        lines.extend(
            [
                f"- Approved at: `{approval.get('approved_at', '')}`",
                f"- Approved SHA-256: `{approval.get('sha256', '')}`",
            ]
        )
    lines.extend(["", "> Generated by `sdd render`. Edit the JSON source, never this view.", ""])

    ordered = SECTION_ORDER.get(kind, [])
    keys = ordered + [key for key in data if key not in ordered]
    seen: set[str] = set()
    for key in keys:
        if key in seen or key not in data:
            continue
        seen.add(key)
        lines.extend([f"## {_humanize(key)}", ""])
        lines.extend(_render_value(data[key]))
        lines.append("")
    atomic_write_text(destination, "\n".join(lines).rstrip() + "\n")
    return destination


def render_artifact(project_root: Path | str, kind: str, identifier: str | None = None) -> list[Path]:
    root = Path(project_root).resolve()
    if kind in ARTIFACT_VIEWS:
        source_relative, destination_relative, title = ARTIFACT_VIEWS[kind]
        source = root / source_relative
        if not source.exists():
            raise FileNotFoundError(f"Canonical {kind} artifact not found: {source_relative}")
        return [render_document(root, source, root / destination_relative, title=title, kind=kind)]
    if kind == "feature":
        if not identifier:
            raise ValueError("Feature id is required")
        if not re.fullmatch(r"F[0-9]{3,}", identifier):
            raise ValueError(f"Invalid feature id: {identifier}")
        source = feature_source = (root / ".sdd" / "features" / f"{identifier}.json")
        if not source.exists():
            nested = root / ".sdd" / "features" / identifier / "feature.json"
            source = nested
        if not source.exists():
            raise FileNotFoundError(f"Feature artifact not found: {identifier}")
        destination = root / "docs" / "sdd" / "features" / f"{identifier}.md"
        return [render_document(root, source, destination, title=f"Feature {identifier}", kind="feature")]
    if kind == "verification":
        if not identifier:
            raise ValueError("Feature id is required")
        if not re.fullmatch(r"F[0-9]{3,}", identifier):
            raise ValueError(f"Invalid feature id: {identifier}")
        source = root / ".sdd" / "verification" / f"{identifier}.json"
        destination = root / "docs" / "sdd" / "verification" / f"{identifier}.md"
        return [render_document(root, source, destination, title=f"Verification {identifier}", kind="verification")]
    if kind == "convergence":
        source = root / ".sdd" / "convergence" / "report.json"
        destination = root / "docs" / "sdd" / "convergence" / "report.md"
        return [render_document(root, source, destination, title="Convergence Report", kind="convergence")]
    if kind == "change":
        if not identifier:
            raise ValueError("Change id is required")
        if not re.fullmatch(r"CHG-[A-Z0-9][A-Z0-9-]*", identifier):
            raise ValueError(f"Invalid change id: {identifier}")
        source = root / ".sdd" / "changes" / identifier / "change.json"
        destination = root / "docs" / "sdd" / "changes" / f"{identifier}.md"
        return [render_document(root, source, destination, title=f"Change {identifier}", kind="change")]
    raise ValueError(f"Unknown render kind: {kind}")


def render_all(project_root: Path | str) -> list[Path]:
    root = Path(project_root).resolve()
    rendered: list[Path] = []
    for kind, (source_relative, _, _) in ARTIFACT_VIEWS.items():
        if (root / source_relative).exists():
            rendered.extend(render_artifact(root, kind))
    features_dir = root / ".sdd" / "features"
    if features_dir.exists():
        identifiers: set[str] = {path.stem for path in features_dir.glob("*.json")}
        identifiers.update(path.parent.name for path in features_dir.glob("*/feature.json"))
        for feature_id in sorted(identifiers):
            rendered.extend(render_artifact(root, "feature", feature_id))
    verification_dir = root / ".sdd" / "verification"
    if verification_dir.exists():
        for path in sorted(verification_dir.glob("*.json")):
            rendered.extend(render_artifact(root, "verification", path.stem))
    convergence_path = root / ".sdd" / "convergence" / "report.json"
    if convergence_path.exists():
        rendered.extend(render_artifact(root, "convergence"))
    return rendered
