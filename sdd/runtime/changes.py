"""Isolated change scopes, explicit approval, and guarded baseline merge."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections import deque
from datetime import datetime, timezone
from fnmatch import fnmatch
from pathlib import Path
from typing import Any
from uuid import uuid4

from sdd.errors import BlockedError

from .approvals import check_all_approvals, load_approvals
from .hashing import sha256_file, sha256_json
from .io import atomic_write_json, atomic_write_text, read_json, resolve_within
from .rendering import render_all
from .traceability import build_trace


CHANGE_CATEGORIES = (
    "activities",
    "tasks",
    "commands",
    "rules",
    "domain_objects",
    "business_modules",
    "requirements",
    "acceptance_criteria",
    "entities",
    "responsibilities",
    "apis",
    "events",
    "data_contracts",
    "features",
    "implementation_tasks",
    "tests",
)
BASELINE_ARTIFACTS = {
    "business-model.json": "model",
    "system-spec.json": "spec",
    "technical-design.json": "design",
    "system-plan.json": None,
}

CHANGE_STAGE_ARTIFACTS = {
    "model": "business-model.json",
    "spec": "system-spec.json",
    "design": "technical-design.json",
    "plan": "system-plan.json",
}
CHANGE_STAGE_REQUIRED_STATES = {
    "model": "MODEL_DRAFT",
    "spec": "SPEC_DRAFT",
    "design": "DESIGN_DRAFT",
}
CHANGE_STAGE_APPROVED_STATES = {
    "model": "MODEL_APPROVED",
    "spec": "SPEC_APPROVED",
    "design": "DESIGN_APPROVED",
}
CHANGE_TRANSITIONS: dict[str, set[str]] = {
    "IMPACT_ANALYSIS": {"MODEL_DRAFT"},
    "MODEL_DRAFT": {"MODEL_APPROVED"},
    "MODEL_APPROVED": {"SPEC_DRAFT"},
    "SPEC_DRAFT": {"SPEC_APPROVED"},
    "SPEC_APPROVED": {"DESIGN_DRAFT"},
    "DESIGN_DRAFT": {"DESIGN_APPROVED"},
    "DESIGN_APPROVED": {"PLANNED"},
    "PLANNED": {"IMPLEMENTING"},
    "IMPLEMENTING": {"VERIFIED"},
    "VERIFIED": {"CONVERGED"},
    "CONVERGED": {"APPROVED"},
    "APPROVED": {"MERGED"},
    "MERGED": set(),
}


def _as_project_root(project_root: Path | str) -> Path:
    candidate = Path(project_root).resolve()
    if (
        candidate.name.startswith("CHG-")
        and (candidate / "change.json").is_file()
        and candidate.parent.name == "changes"
    ):
        return candidate.parent.parent.parent.resolve()
    return candidate


def active_change_id(project_root: Path | str) -> str | None:
    """Return the active change id without changing project state."""

    root = _as_project_root(project_root)
    state_path = resolve_within(root, ".sdd/state.json")
    if not state_path.exists():
        return None
    state = read_json(state_path)
    value = state.get("active_change") if isinstance(state, dict) else None
    return value if isinstance(value, str) and value else None


def active_change_scope(project_root: Path | str) -> Path | None:
    root = _as_project_root(project_root)
    identifier = active_change_id(root)
    if identifier is None:
        return None
    scope = change_root(root, identifier)
    if not (scope / "change.json").is_file() or not (scope / "state.json").is_file():
        raise RuntimeError(f"Active change scope is missing or corrupt: {identifier}")
    return scope


def is_change_scope(path: Path | str) -> bool:
    candidate = Path(path).resolve()
    return (
        candidate.name.startswith("CHG-")
        and candidate.parent.name == "changes"
        and (candidate / "change.json").is_file()
        and (candidate / "state.json").is_file()
    )


def load_change_state(project_root: Path | str) -> dict[str, object]:
    scope = Path(project_root).resolve() if is_change_scope(project_root) else active_change_scope(project_root)
    if scope is None:
        raise RuntimeError("No active change scope")
    state = read_json(scope / "state.json")
    if not isinstance(state, dict) or not isinstance(state.get("state"), str):
        raise RuntimeError(f"Invalid change state: {scope / 'state.json'}")
    state.setdefault("history", [])
    state.setdefault("active_feature", None)
    state.setdefault("active_task", None)
    state.setdefault("active_execution", None)
    state.setdefault("execution_lock_sha256", None)
    return state


def save_change_state(project_root: Path | str, state: dict[str, object]) -> dict[str, object]:
    scope = Path(project_root).resolve() if is_change_scope(project_root) else active_change_scope(project_root)
    if scope is None:
        raise RuntimeError("No active change scope")
    if not isinstance(state, dict) or str(state.get("state", "")) not in CHANGE_TRANSITIONS:
        raise ValueError("Invalid change state payload")
    state.setdefault("history", [])
    state["updated_at"] = _utc_now()
    atomic_write_json(scope / "state.json", state)
    return state


def transition_change_state(
    project_root: Path | str,
    target: str,
    *,
    reason: str | None = None,
) -> dict[str, object]:
    scope = Path(project_root).resolve() if is_change_scope(project_root) else active_change_scope(project_root)
    if scope is None:
        raise RuntimeError("No active change scope")
    state = load_change_state(scope)
    source = str(state["state"])
    if source == target:
        return state
    if target not in CHANGE_TRANSITIONS.get(source, set()):
        raise RuntimeError(f"Illegal change transition: {source} -> {target}")
    entry: dict[str, object] = {"from": source, "to": target, "at": _utc_now()}
    if reason:
        entry["reason"] = reason
    history = state.setdefault("history", [])
    if not isinstance(history, list):
        raise ValueError("Change state history must be a list")
    history.append(entry)
    state["state"] = target
    save_change_state(scope, state)
    manifest = read_json(scope / "change.json")
    if isinstance(manifest, dict):
        manifest["status"] = target
        manifest["updated_at"] = _utc_now()
        atomic_write_json(scope / "change.json", manifest)
    return state


def assert_change_impact_ready(project_root: Path | str) -> dict[str, object]:
    scope = active_change_scope(project_root)
    if scope is None:
        raise RuntimeError("No active change scope")
    impact = read_json(scope / "impact.json")
    if not isinstance(impact, dict) or str(impact.get("status", "")).upper() not in {"PASS", "COMPLETE"}:
        raise BlockedError("Change modeling is blocked until impact analysis is PASS")
    blocking = _blocking_unknowns(impact)
    if blocking:
        raise BlockedError(
            "Change modeling is blocked by impact UNKNOWNs: " + ", ".join(sorted(set(blocking)))
        )
    status = change_status(_as_project_root(project_root), scope.name)
    if status["baseline_drift"]:
        raise BlockedError("Change modeling is blocked because approved baseline drifted")
    return impact


def _artifact_source(scope: Path, kind: str) -> Path | None:
    filename = CHANGE_STAGE_ARTIFACTS[kind]
    full = resolve_within(scope, Path("artifacts") / filename)
    delta = resolve_within(scope, Path("artifacts") / f"{filename[:-5]}.delta.json")
    if full.exists() and delta.exists():
        raise ValueError(f"Change cannot contain both full artifact and delta for {filename}")
    return full if full.exists() else delta if delta.exists() else None


def effective_change_artifact(
    project_root: Path | str,
    kind: str,
    *,
    require_local: bool = False,
) -> dict[str, object]:
    root = _as_project_root(project_root)
    scope = active_change_scope(root)
    if scope is None:
        raise RuntimeError("No active change scope")
    normalized = kind.replace("_", "-").lower()
    aliases = {
        "business-model": "model",
        "system-spec": "spec",
        "technical-design": "design",
        "system-plan": "plan",
    }
    normalized = aliases.get(normalized, normalized)
    if normalized not in CHANGE_STAGE_ARTIFACTS:
        raise ValueError(f"Unknown change artifact kind: {kind}")
    filename = CHANGE_STAGE_ARTIFACTS[normalized]
    baseline_path = resolve_within(root, Path(".sdd/artifacts") / filename)
    baseline = read_json(baseline_path) if baseline_path.exists() else {}
    source = _artifact_source(scope, normalized)
    if source is None:
        if require_local:
            raise FileNotFoundError(f"Change-local {normalized} artifact is missing")
        value = baseline
    elif source.name.endswith(".delta.json"):
        value = _merge_patch(baseline, read_json(source))
    else:
        value = read_json(source)
    if not isinstance(value, dict):
        raise ValueError(f"Effective change {normalized} artifact must be an object")
    return value


def change_stage_approvals(project_root: Path | str) -> dict[str, object]:
    scope = active_change_scope(project_root)
    if scope is None:
        raise RuntimeError("No active change scope")
    value = read_json(scope / "stage-approvals.json", default={})
    if not isinstance(value, dict):
        raise ValueError("stage-approvals.json must contain an object")
    return value


def approve_change_stage(
    project_root: Path | str,
    stage: str,
    *,
    validation: Any,
    approved_by: str | None = None,
) -> dict[str, object]:
    root = _as_project_root(project_root)
    scope = active_change_scope(root)
    normalized = stage.strip().lower()
    if scope is None or normalized not in CHANGE_STAGE_REQUIRED_STATES:
        raise ValueError(f"Unsupported change stage approval: {stage}")
    state = load_change_state(scope)
    expected = CHANGE_STAGE_REQUIRED_STATES[normalized]
    if state["state"] != expected:
        raise BlockedError(f"Change {normalized} approval requires {expected}, found {state['state']}")
    # Recompute validation from the current effective artifact.  A caller may
    # provide a result for display/audit, but cannot forge a PASS payload to
    # cross the approval boundary.
    from .validation import validate_artifact

    runtime_validation = validate_artifact(root, normalized)
    if runtime_validation.status.value != "PASS":
        raise BlockedError(
            f"Change {normalized} validation must PASS before approval; "
            f"found {runtime_validation.status.value}"
        )
    raw_status = validation.get("status") if isinstance(validation, dict) else getattr(validation, "status", None)
    status = str(getattr(raw_status, "value", raw_status)).upper()
    if status != "PASS":
        raise BlockedError(f"Change {normalized} validation must PASS before approval; found {status}")
    # Never treat a caller-supplied PASS as authority.  Re-run the canonical
    # validator against the effective change view at the approval boundary.
    from .validation import validate_artifact

    deterministic = validate_artifact(root, normalized)
    if deterministic.status.value != "PASS":
        raise BlockedError(
            f"Change {normalized} deterministic validation must PASS before approval; "
            f"found {deterministic.status.value}"
        )
    source = _artifact_source(scope, normalized)
    if source is None:
        raise FileNotFoundError(f"Change-local {normalized} artifact is missing")
    effective = effective_change_artifact(root, normalized, require_local=True)
    record: dict[str, object] = {
        "stage": normalized,
        "artifact": source.relative_to(scope).as_posix(),
        "approved_at": _utc_now(),
        "sha256": sha256_file(source),
        "effective_sha256": sha256_json(effective),
    }
    if approved_by:
        record["approved_by"] = approved_by
    approvals = change_stage_approvals(root)
    approvals[normalized] = record
    atomic_write_json(scope / "stage-approvals.json", approvals)
    transition_change_state(
        scope,
        CHANGE_STAGE_APPROVED_STATES[normalized],
        reason=f"Explicit change-stage approval: {normalized}",
    )
    return record


def assert_change_stage_valid(project_root: Path | str, stage: str) -> dict[str, object]:
    root = _as_project_root(project_root)
    scope = active_change_scope(root)
    normalized = stage.strip().lower()
    if scope is None or normalized not in CHANGE_STAGE_REQUIRED_STATES:
        raise BlockedError(f"No active approval exists for change stage {stage}")
    record = change_stage_approvals(root).get(normalized)
    source = _artifact_source(scope, normalized)
    if not isinstance(record, dict) or source is None:
        raise BlockedError(f"Change {normalized} is not explicitly approved")
    if record.get("sha256") != sha256_file(source):
        raise BlockedError(f"APPROVED CHANGE ARTIFACT DRIFT: {normalized}")
    effective = effective_change_artifact(root, normalized, require_local=True)
    if record.get("effective_sha256") != sha256_json(effective):
        raise BlockedError(f"APPROVED CHANGE EFFECTIVE ARTIFACT DRIFT: {normalized}")
    return record


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _validate_change_id(change_id: str) -> str:
    if not change_id.startswith("CHG-") or any(char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in change_id):
        raise ValueError(f"Invalid change id: {change_id}")
    return change_id


def change_root(project_root: Path | str, change_id: str) -> Path:
    root = Path(project_root).resolve()
    return resolve_within(root, Path(".sdd") / "changes" / _validate_change_id(change_id))


def _baseline_hashes(root: Path) -> dict[str, str]:
    statuses = check_all_approvals(root)
    hashes: dict[str, str] = {}
    for stage in ("model", "spec", "design"):
        status = statuses.get(stage)
        if not status or not status.get("approved"):
            raise BlockedError(f"Cannot create change: {stage} baseline is not approved")
        if status.get("drift"):
            raise BlockedError(f"Cannot create change: APPROVED ARTIFACT DRIFT ({stage})")
        hashes[stage] = str(status["actual_sha256"])
    return hashes


def create_change(project_root: Path | str, requirement: str) -> dict[str, object]:
    root = Path(project_root).resolve()
    if not requirement.strip():
        raise ValueError("Change requirement must not be empty")
    from .state import current_state, load_state, save_state

    if current_state(root).value != "CONVERGED":
        raise RuntimeError("A change can only be created from a CONVERGED baseline")
    state = load_state(root)
    if state.get("active_change"):
        raise RuntimeError(f"Change {state['active_change']} is already active")
    baseline_hashes = _baseline_hashes(root)
    change_id = f"CHG-{datetime.now(timezone.utc):%Y%m%d%H%M%S}-{uuid4().hex[:6].upper()}"
    scope = change_root(root, change_id)
    for name in (
        "artifacts",
        "features",
        "verification",
        "convergence",
        "docs",
        ".sdd/runtime",
        ".sdd/guards",
        ".sdd/evidence",
    ):
        (scope / name).mkdir(parents=True, exist_ok=False)
    change = {
        "change_id": change_id,
        "requirement": requirement.strip(),
        "status": "IMPACT_ANALYSIS",
        "created_at": _utc_now(),
        "baseline_hashes": baseline_hashes,
        "unknowns": [],
    }
    impact = {
        "change_id": change_id,
        "status": "INCOMPLETE",
        "summary": "",
        "impacts": {category: [] for category in CHANGE_CATEGORIES},
        "unknowns": [],
    }
    atomic_write_json(scope / "change.json", change)
    atomic_write_json(scope / "impact.json", impact)
    atomic_write_json(
        scope / "state.json",
        {
            "change_id": change_id,
            "state": "IMPACT_ANALYSIS",
            "updated_at": _utc_now(),
            "active_feature": None,
            "active_task": None,
            "active_execution": None,
            "execution_lock_sha256": None,
            "history": [],
        },
    )
    state["active_change"] = change_id
    save_state(root, state)
    return change


def _report(scope: Path, directory: str) -> dict[str, object] | None:
    for name in ("report.json", f"{directory}.json", "verification.json", "convergence.json"):
        path = scope / directory / name
        if path.exists():
            value = read_json(path)
            return value if isinstance(value, dict) else None
    if directory == "verification":
        reports = [read_json(path) for path in sorted((scope / directory).glob("*.json"))]
        reports = [value for value in reports if isinstance(value, dict)]
        if reports:
            statuses = [str(value.get("status", "INCOMPLETE")) for value in reports]
            if "BLOCKED" in statuses:
                status = "BLOCKED"
            elif "FAIL" in statuses:
                status = "FAIL"
            elif "INCOMPLETE" in statuses:
                status = "INCOMPLETE"
            else:
                status = "PASS"
            return {
                "status": status,
                "checks": [
                    check
                    for value in reports
                    for check in value.get("checks", [])
                    if isinstance(check, dict)
                ],
                "evidence_ids": [
                    evidence_id
                    for value in reports
                    for evidence_id in value.get("evidence_ids", [])
                    if isinstance(evidence_id, str)
                ],
            }
    return None


def _blocking_unknowns(value: object) -> list[str]:
    result: list[str] = []
    if isinstance(value, dict):
        if value.get("blocking") is True and str(value.get("status", "OPEN")).upper() != "RESOLVED":
            result.append(str(value.get("id", value.get("question", "UNKNOWN"))))
        for child in value.values():
            result.extend(_blocking_unknowns(child))
    elif isinstance(value, list):
        for child in value:
            result.extend(_blocking_unknowns(child))
    return result


def _scope_files(scope: Path) -> list[Path]:
    files: list[Path] = []
    resolved_scope = scope.resolve()
    for path in scope.rglob("*"):
        if not path.is_file() or path.name == "state.json" or "approval.json" in path.name:
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(resolved_scope):
            raise ValueError(f"Change scope file escapes its directory: {path}")
        files.append(resolved)
    return sorted(files)


def scope_digest(scope: Path) -> str:
    digest = hashlib.sha256()
    for path in _scope_files(scope):
        digest.update(path.relative_to(scope).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(bytes.fromhex(sha256_file(path)))
    return digest.hexdigest()


def build_change_trace(
    project_root: Path | str,
    *,
    persist: bool = True,
) -> dict[str, object]:
    """Build an effective trace graph without writing any baseline file."""

    root = _as_project_root(project_root)
    scope = active_change_scope(root)
    if scope is None:
        raise RuntimeError("No active change scope")
    from .planning import effective_feature_paths

    with tempfile.TemporaryDirectory(prefix="sdd-change-trace-") as directory:
        staging = Path(directory)
        for kind, filename in CHANGE_STAGE_ARTIFACTS.items():
            atomic_write_json(
                staging / ".sdd" / "artifacts" / filename,
                effective_change_artifact(root, kind),
            )
        for feature_id, source in effective_feature_paths(root).items():
            atomic_write_json(
                staging / ".sdd" / "features" / f"{feature_id}.json",
                read_json(source),
            )
        for source in sorted((scope / "verification").glob("*.json")):
            atomic_write_json(staging / ".sdd" / "verification" / source.name, read_json(source))
        evidence_dir = scope / ".sdd" / "evidence"
        if evidence_dir.exists():
            for source in sorted(evidence_dir.rglob("*.json")):
                relative = source.relative_to(evidence_dir)
                atomic_write_json(staging / ".sdd" / "evidence" / relative, read_json(source))
        atomic_write_json(
            staging / ".sdd" / "changes" / scope.name / "change.json",
            read_json(scope / "change.json"),
        )
        graph = build_trace(staging)
    # Code candidates are not JSON, so add explicit task-to-code trace edges
    # from the change-local execution contracts without touching baseline.
    nodes = {
        str(item.get("id")): item
        for item in graph.get("nodes", [])
        if isinstance(item, dict) and item.get("id")
    }
    edges = {
        (str(item.get("from")), str(item.get("to")), str(item.get("relation"))): item
        for item in graph.get("edges", [])
        if isinstance(item, dict)
    }
    task_patterns: list[tuple[str, str]] = []
    for source in effective_feature_paths(root).values():
        feature = read_json(source)
        for task in feature.get("tasks", []) if isinstance(feature, dict) else []:
            if not isinstance(task, dict):
                continue
            task_id = task.get("id", task.get("task_id"))
            allowed = task.get("allowed_paths", [])
            if isinstance(task_id, str) and isinstance(allowed, list):
                task_patterns.extend((task_id, value) for value in allowed if isinstance(value, str))
    for target, source in _implementation_candidates(root, scope).items():
        relative = target.relative_to(root).as_posix()
        code_id = f"PATH:{relative}"
        nodes[code_id] = {
            "id": code_id,
            "type": "TEST" if relative.startswith("tests/") else "CODE",
            "label": relative,
            "source": source.relative_to(scope).as_posix(),
            "sha256": sha256_file(source),
        }
        for task_id, pattern in task_patterns:
            normalized = pattern.replace("\\", "/").rstrip("/")
            matches = fnmatch(relative, normalized) or (
                normalized.endswith("/**")
                and relative.startswith(normalized[:-3].rstrip("/") + "/")
            )
            if matches:
                edges[(task_id, code_id, "implementation_path")] = {
                    "from": task_id,
                    "to": code_id,
                    "relation": "implementation_path",
                }
    graph["nodes"] = sorted(nodes.values(), key=lambda item: str(item["id"]))
    graph["edges"] = sorted(
        edges.values(),
        key=lambda item: (str(item.get("from")), str(item.get("to")), str(item.get("relation"))),
    )
    if persist:
        atomic_write_json(scope / "traceability.json", graph)
    return graph


def query_change_trace(
    project_root: Path | str,
    artifact_id: str,
    *,
    rebuild: bool = False,
) -> dict[str, object]:
    root = _as_project_root(project_root)
    scope = active_change_scope(root)
    if scope is None:
        raise RuntimeError("No active change scope")
    graph_path = scope / "traceability.json"
    graph = build_change_trace(root) if rebuild or not graph_path.exists() else read_json(graph_path)
    nodes = {
        str(item["id"]): item
        for item in graph.get("nodes", [])
        if isinstance(item, dict) and "id" in item
    }
    if artifact_id not in nodes:
        raise KeyError(f"Trace node not found: {artifact_id}")
    edges = [item for item in graph.get("edges", []) if isinstance(item, dict)]
    forward: dict[str, list[dict[str, object]]] = {}
    reverse: dict[str, list[dict[str, object]]] = {}
    for edge in edges:
        forward.setdefault(str(edge.get("from")), []).append(edge)
        reverse.setdefault(str(edge.get("to")), []).append(edge)

    def traverse(adjacency: dict[str, list[dict[str, object]]], direction: str) -> list[dict[str, object]]:
        queue: deque[tuple[str, int]] = deque([(artifact_id, 0)])
        seen = {artifact_id}
        result: list[dict[str, object]] = []
        while queue:
            current, distance = queue.popleft()
            for edge in adjacency.get(current, []):
                other = str(edge.get("to") if direction == "forward" else edge.get("from"))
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
        return sorted(result, key=lambda item: (int(item["distance"]), str(item["id"])))

    return {
        "node": nodes[artifact_id],
        "forward": traverse(forward, "forward"),
        "reverse": traverse(reverse, "reverse"),
        "graph_status": graph.get("status", "INCOMPLETE"),
    }


def render_change_artifact(
    project_root: Path | str,
    kind: str | None = None,
    identifier: str | None = None,
) -> list[Path]:
    """Render minimal deterministic views inside the active change scope."""

    root = _as_project_root(project_root)
    scope = active_change_scope(root)
    if scope is None:
        raise RuntimeError("No active change scope")
    normalized = kind.replace("_", "-").lower() if kind else None
    documents: list[tuple[str, str, dict[str, object]]] = []
    if normalized is None:
        for stage, filename in CHANGE_STAGE_ARTIFACTS.items():
            if _artifact_source(scope, stage) is not None:
                documents.append((stage, filename[:-5] + ".md", effective_change_artifact(root, stage)))
        for path in sorted((scope / "features").glob("*.json")):
            documents.append(("feature", f"features/{path.stem}.md", read_json(path)))
        for path in sorted((scope / "verification").glob("*.json")):
            documents.append(("verification", f"verification/{path.stem}.md", read_json(path)))
        convergence_path = scope / "convergence" / "report.json"
        if convergence_path.exists():
            documents.append(("convergence", "convergence/report.md", read_json(convergence_path)))
    elif normalized in CHANGE_STAGE_ARTIFACTS:
        filename = CHANGE_STAGE_ARTIFACTS[normalized]
        documents.append((normalized, filename[:-5] + ".md", effective_change_artifact(root, normalized, require_local=True)))
    elif normalized == "feature":
        if not identifier:
            raise ValueError("Feature id is required")
        from .planning import load_feature

        documents.append(("feature", f"features/{identifier}.md", load_feature(root, identifier)))
    elif normalized == "verification":
        if not identifier:
            raise ValueError("Feature id is required")
        from .planning import load_feature

        # Validate the identifier through the canonical feature resolver before
        # constructing either the source or destination path.
        load_feature(root, identifier)
        source = resolve_within(scope, Path("verification") / f"{identifier}.json")
        documents.append(
            ("verification", f"verification/{identifier}.md", read_json(source))
        )
    elif normalized == "convergence":
        documents.append(("convergence", "convergence/report.md", read_json(scope / "convergence" / "report.json")))
    elif normalized == "change":
        documents.append(("change", "change.md", read_json(scope / "change.json")))
    else:
        raise ValueError(f"Unknown render kind: {kind}")
    rendered: list[Path] = []
    for label, relative, document in documents:
        destination = resolve_within(scope, Path("docs") / relative)
        body = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True)
        atomic_write_text(destination, f"# Change {scope.name}: {label}\n\n```json\n{body}\n```\n")
        rendered.append(destination)
    return rendered


def change_status(project_root: Path | str, change_id: str) -> dict[str, object]:
    root = Path(project_root).resolve()
    scope = change_root(root, change_id)
    if not scope.is_dir():
        raise FileNotFoundError(f"Change not found: {change_id}")
    change = read_json(scope / "change.json")
    state = read_json(scope / "state.json")
    impact = read_json(scope / "impact.json")
    verification = _report(scope, "verification")
    convergence = _report(scope, "convergence")
    baseline_now = check_all_approvals(root)
    baseline_drift = {
        stage: status
        for stage, status in baseline_now.items()
        if status.get("drift")
        or str(change.get("baseline_hashes", {}).get(stage, "")) != str(status.get("actual_sha256", ""))
    }
    unknowns: list[str] = []
    for path in _scope_files(scope):
        if path.suffix == ".json":
            unknowns.extend(_blocking_unknowns(read_json(path)))
    return {
        "change_id": change_id,
        "state": state.get("state"),
        "requirement": change.get("requirement"),
        "impact_status": impact.get("status"),
        "verification_status": verification.get("status") if verification else "INCOMPLETE",
        "convergence_status": convergence.get("status") if convergence else "INCOMPLETE",
        "baseline_drift": baseline_drift,
        "blocking_unknowns": sorted(set(unknowns)),
        "approved": (scope / "approval.json").exists(),
    }


def approve_change(project_root: Path | str, change_id: str, *, approved_by: str | None = None) -> dict[str, object]:
    root = Path(project_root).resolve()
    scope = change_root(root, change_id)
    status = change_status(root, change_id)
    blockers: list[str] = []
    from .validation import validate_artifact

    manifest_validation = validate_artifact(root, "change", change_id)
    if manifest_validation.status.value != "PASS":
        details = "; ".join(
            f"{issue.code} {issue.path}: {issue.message}"
            for issue in manifest_validation.issues
        )
        blockers.append(
            "change manifest schema validation is "
            f"{manifest_validation.status.value}"
            + (f" ({details})" if details else "")
        )
    active_id = active_change_id(root)
    if active_id != change_id:
        blockers.append(f"change is not the active change (active: {active_id or 'none'})")
    if status["state"] != "CONVERGED":
        blockers.append(f"change-local state must be CONVERGED (found {status['state']})")
    if status["impact_status"] not in {"PASS", "COMPLETE"}:
        blockers.append("impact analysis is not complete")
    if status["verification_status"] != "PASS":
        blockers.append("change verification is not PASS")
    if status["convergence_status"] != "PASS":
        blockers.append("change convergence is not PASS")
    if status["baseline_drift"]:
        blockers.append("approved baseline changed since change creation")
    if status["blocking_unknowns"]:
        blockers.append("blocking UNKNOWNs remain open")
    impact = read_json(scope / "impact.json")
    impacts = impact.get("impacts") if isinstance(impact, dict) else None
    if not isinstance(impacts, dict) or any(
        category not in impacts or not isinstance(impacts.get(category), list)
        for category in CHANGE_CATEGORIES
    ):
        blockers.append("impact model is structurally incomplete")
    if not str(impact.get("summary", "")).strip():
        blockers.append("impact analysis summary is empty")
    verification = _report(scope, "verification")
    convergence = _report(scope, "convergence")
    for label, report in (("verification", verification), ("convergence", convergence)):
        checks = report.get("checks") if isinstance(report, dict) else None
        if not isinstance(checks, list) or not checks:
            blockers.append(f"change {label} has no deterministic checks")
        elif any(not isinstance(check, dict) or check.get("status") != "PASS" for check in checks):
            blockers.append(f"change {label} contains a non-PASS check")
    if isinstance(verification, dict) and not isinstance(verification.get("evidence_ids"), list):
        blockers.append("change verification has no evidence_ids list")
    if isinstance(convergence, dict) and not isinstance(
        convergence.get("issues", convergence.get("findings")), list
    ):
        blockers.append("change convergence has no issues/findings list")
    if active_id == change_id and status["state"] == "CONVERGED":
        from .convergence import generate_convergence
        from .verification import generate_verification

        def semantic_payload(report: dict[str, object]) -> dict[str, object]:
            return {
                key: value
                for key, value in report.items()
                if key not in {"metadata", "validation"}
            }

        for feature_path in sorted((scope / "features").glob("*.json")):
            report_path = scope / "verification" / f"{feature_path.stem}.json"
            if not report_path.exists():
                blockers.append(f"change verification is missing for {feature_path.stem}")
                continue
            try:
                stored_report = read_json(report_path)
                fresh_report = generate_verification(
                    root,
                    feature_path.stem,
                    persist=False,
                    advance_state=False,
                )
                if fresh_report.get("status") != "PASS":
                    blockers.append(
                        f"change verification facts for {feature_path.stem} are {fresh_report.get('status')}"
                    )
                elif semantic_payload(stored_report) != semantic_payload(fresh_report):
                    blockers.append(f"change verification report drifted for {feature_path.stem}")
            except (ValueError, RuntimeError, OSError) as exc:
                blockers.append(f"change verification revalidation failed for {feature_path.stem}: {exc}")
        try:
            stored_convergence = read_json(scope / "convergence" / "report.json")
            fresh_convergence = generate_convergence(
                root,
                persist=False,
                advance_state=False,
            )
            if fresh_convergence.get("status") != "PASS":
                blockers.append(
                    f"change convergence facts are {fresh_convergence.get('status')}"
                )
            elif semantic_payload(stored_convergence) != semantic_payload(fresh_convergence):
                blockers.append("change convergence report drifted from deterministic facts")
        except (BlockedError, FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
            blockers.append(f"change convergence revalidation failed: {exc}")
    try:
        candidates = _candidate_artifacts(root, scope)
        if not candidates:
            blockers.append("change contains no artifact or feature delta")
        else:
            _validate_candidates(root, candidates)
    except (ValueError, RuntimeError, OSError) as exc:
        blockers.append(f"change candidates are invalid: {exc}")
    if active_id == change_id:
        graph = build_change_trace(root, persist=False)
        if graph.get("status") != "PASS":
            blockers.append("traceability graph is invalid")
    if blockers:
        raise RuntimeError("Change approval blocked: " + "; ".join(blockers))
    record: dict[str, object] = {
        "change_id": change_id,
        "artifact": f".sdd/changes/{change_id}/change.json",
        "version": "1.0.0",
        "approved_at": _utc_now(),
        "sha256": sha256_file(scope / "change.json"),
        "scope_sha256": scope_digest(scope),
    }
    if approved_by:
        record["approved_by"] = approved_by
    state_path = scope / "state.json"
    manifest_path = scope / "change.json"
    local_approval_path = scope / "approval.json"
    approvals_path = resolve_within(root, ".sdd/approvals.json")
    original_state = read_json(state_path)
    original_manifest = read_json(manifest_path)
    original_approvals = read_json(approvals_path)
    original_local_approval = (
        read_json(local_approval_path) if local_approval_path.exists() else None
    )
    try:
        state = dict(original_state)
        history = list(state.get("history", []))
        approved_at = _utc_now()
        history.append({"from": state.get("state"), "to": "APPROVED", "at": approved_at})
        state["history"] = history
        state["state"] = "APPROVED"
        state["updated_at"] = approved_at
        atomic_write_json(state_path, state)
        change = dict(original_manifest)
        change["status"] = "APPROVED"
        change["updated_at"] = approved_at
        atomic_write_json(manifest_path, change)
        # The explicit human approval anchors the entire immutable scope both
        # locally and in the protected project approvals registry.
        record["approved_at"] = approved_at
        record["sha256"] = sha256_file(manifest_path)
        record["scope_sha256"] = scope_digest(scope)
        atomic_write_json(local_approval_path, record)
        approvals = dict(original_approvals)
        approvals[f"change:{change_id}"] = record
        atomic_write_json(approvals_path, approvals)
        return record
    except Exception:
        atomic_write_json(state_path, original_state)
        atomic_write_json(manifest_path, original_manifest)
        atomic_write_json(approvals_path, original_approvals)
        if original_local_approval is None:
            local_approval_path.unlink(missing_ok=True)
        else:
            atomic_write_json(local_approval_path, original_local_approval)
        raise


def _merge_patch(base: Any, patch: Any) -> Any:
    if not isinstance(patch, dict):
        return patch
    result = dict(base) if isinstance(base, dict) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = _merge_patch(result.get(key), value)
    return result


def _candidate_artifacts(root: Path, scope: Path) -> dict[Path, dict[str, object]]:
    candidates: dict[Path, dict[str, object]] = {}
    artifacts_dir = scope / "artifacts"
    for path in sorted(artifacts_dir.glob("*.json")):
        if path.name.endswith(".delta.json"):
            target_name = path.name[: -len(".delta.json")] + ".json"
            if target_name not in BASELINE_ARTIFACTS:
                raise ValueError(f"Unsupported change delta target: {target_name}")
            target = resolve_within(root, Path(".sdd") / "artifacts" / target_name)
            base = read_json(target) if target.exists() else {}
            candidate = _merge_patch(base, read_json(path))
        else:
            if path.name not in BASELINE_ARTIFACTS:
                raise ValueError(f"Unsupported change artifact: {path.name}")
            target = resolve_within(root, Path(".sdd") / "artifacts" / path.name)
            candidate = read_json(path)
        if not isinstance(candidate, dict):
            raise ValueError(f"Merged artifact must be an object: {path.name}")
        candidates[target] = candidate
    for path in sorted((scope / "features").glob("*.json")):
        candidate = read_json(path)
        if not isinstance(candidate, dict):
            raise ValueError(f"Feature artifact must be an object: {path.name}")
        feature_id = candidate.get("feature_id", candidate.get("id"))
        if not isinstance(feature_id, str) or path.stem != feature_id:
            raise ValueError(f"Feature filename/id mismatch: {path.name}")
        candidates[resolve_within(root, Path(".sdd") / "features" / path.name)] = candidate
    return candidates


def _validate_candidates(root: Path, candidates: dict[Path, dict[str, object]]) -> None:
    from sdd.validators import validate_design, validate_feature, validate_model, validate_plan, validate_spec
    from sdd.validators.schema import validate_packaged_schema

    def value(name: str) -> dict[str, object]:
        path = root / ".sdd" / "artifacts" / name
        return candidates.get(path, read_json(path) if path.exists() else {})

    model = value("business-model.json")
    spec = value("system-spec.json")
    design = value("technical-design.json")
    plan = value("system-plan.json")
    results = [
        validate_packaged_schema(model, "model", artifact_id="model"),
        validate_model(model),
        validate_packaged_schema(spec, "spec", artifact_id="spec"),
        validate_spec(spec, model),
        validate_packaged_schema(design, "design", artifact_id="design"),
        validate_design(design, spec, model),
        validate_packaged_schema(plan, "plan", artifact_id="plan"),
        validate_plan(plan, spec),
    ]
    for path, candidate in candidates.items():
        if path.parent.name == "features":
            results.append(
                validate_packaged_schema(
                    candidate,
                    "feature",
                    artifact_id=path.stem,
                )
            )
            results.append(validate_feature(candidate, spec, design))
    failures = [result for result in results if result.status.value != "PASS"]
    if failures:
        messages = [issue.message for result in failures for issue in result.issues]
        raise RuntimeError("Merged change validation failed: " + "; ".join(messages[:20]))


_CHANGE_CONTROL_NAMES = {
    ".sdd",
    "artifacts",
    "features",
    "verification",
    "convergence",
    "docs",
    "change.json",
    "impact.json",
    "state.json",
    "stage-approvals.json",
    "approval.json",
    "traceability.json",
}


def _implementation_candidates(root: Path, scope: Path) -> dict[Path, Path]:
    """Map approved change-local implementation files to baseline targets."""

    result: dict[Path, Path] = {}
    for source in sorted(scope.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(scope)
        if relative.parts[0] in _CHANGE_CONTROL_NAMES:
            continue
        resolved_source = source.resolve()
        if not resolved_source.is_relative_to(scope.resolve()):
            raise ValueError(f"Implementation source escapes change scope: {source}")
        result[resolve_within(root, relative)] = resolved_source
    return result


def _execution_evidence_candidates(root: Path, scope: Path) -> dict[Path, Path]:
    """Map approved Evidence, logs, and completion receipts into baseline.

    Merged Feature tasks retain their Evidence IDs and durable receipt paths;
    copying the corresponding immutable runtime facts keeps the rebuilt
    baseline trace and later verification deterministic.
    """

    result: dict[Path, Path] = {}
    sources = (
        (scope / ".sdd" / "evidence", Path(".sdd") / "evidence"),
        (
            scope / ".sdd" / "runtime" / "executions",
            Path(".sdd") / "runtime" / "executions",
        ),
    )
    for source_root, target_root in sources:
        if not source_root.exists():
            continue
        for source in sorted(source_root.rglob("*")):
            if not source.is_file():
                continue
            resolved_source = source.resolve()
            if not resolved_source.is_relative_to(scope.resolve()):
                raise ValueError(f"Execution Evidence source escapes change scope: {source}")
            relative = source.relative_to(source_root)
            target = resolve_within(root, target_root / relative)
            if target.exists() and target.read_bytes() != source.read_bytes():
                raise ValueError(f"Execution Evidence ID/path collides with baseline: {relative.as_posix()}")
            result[target] = resolved_source
    return result


def _atomic_write_bytes(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def merge_change(project_root: Path | str, change_id: str) -> dict[str, object]:
    root = Path(project_root).resolve()
    scope = change_root(root, change_id)
    if active_change_id(root) != change_id:
        raise RuntimeError("Change merge blocked: requested change is not active")
    approval_path = scope / "approval.json"
    if not approval_path.exists():
        raise RuntimeError("Change merge blocked: explicit change approval is missing")
    approval = read_json(approval_path)
    root_approval = load_approvals(root).get(f"change:{change_id}")
    if not isinstance(root_approval, dict) or root_approval != approval:
        raise RuntimeError("Change merge blocked: protected project approval anchor is missing or differs")
    if approval.get("sha256") != sha256_file(scope / "change.json"):
        raise RuntimeError("Change merge blocked: approved change manifest drifted")
    if scope_digest(scope) != approval.get("scope_sha256"):
        raise RuntimeError("Change merge blocked: approved change scope drifted")
    status = change_status(root, change_id)
    if status["baseline_drift"]:
        raise RuntimeError("Change merge blocked: approved baseline drifted")
    if status["verification_status"] != "PASS" or status["convergence_status"] != "PASS":
        raise RuntimeError("Change merge blocked: verification and convergence must remain PASS")
    if status["blocking_unknowns"]:
        raise RuntimeError("Change merge blocked: blocking UNKNOWNs remain")

    candidates = _candidate_artifacts(root, scope)
    if not candidates:
        raise RuntimeError("Change merge blocked: change has no artifact or feature delta")
    _validate_candidates(root, candidates)
    implementation = _implementation_candidates(root, scope)
    execution_evidence = _execution_evidence_candidates(root, scope)
    originals: dict[Path, object | None] = {path: read_json(path) if path.exists() else None for path in candidates}
    implementation_originals: dict[Path, bytes | None] = {
        path: path.read_bytes() if path.exists() else None
        for path in {**implementation, **execution_evidence}
    }
    approvals_path = root / ".sdd" / "approvals.json"
    original_approvals = read_json(approvals_path)
    trace_path = root / ".sdd" / "traceability.json"
    original_trace = read_json(trace_path) if trace_path.exists() else None
    history_path = resolve_within(root, ".sdd/changes/history.json")
    original_history = read_json(history_path) if history_path.exists() else None
    scope_state_path = scope / "state.json"
    change_manifest_path = scope / "change.json"
    original_scope_state = read_json(scope_state_path)
    original_change_manifest = read_json(change_manifest_path)
    project_state_path = resolve_within(root, ".sdd/state.json")
    original_project_state = read_json(project_state_path)
    try:
        for path, value in candidates.items():
            atomic_write_json(path, value)
        for target, source in implementation.items():
            _atomic_write_bytes(target, source.read_bytes())
        for target, source in execution_evidence.items():
            _atomic_write_bytes(target, source.read_bytes())
        approvals = load_approvals(root)
        for filename, stage in BASELINE_ARTIFACTS.items():
            target = root / ".sdd" / "artifacts" / filename
            if target in candidates and stage:
                old = approvals.get(stage, {}) if isinstance(approvals.get(stage), dict) else {}
                metadata = candidates[target].get("metadata", {})
                approvals[stage] = {
                    **old,
                    "artifact": f".sdd/artifacts/{filename}",
                    "version": str(metadata.get("version", old.get("version", "1.0.0")))
                    if isinstance(metadata, dict)
                    else str(old.get("version", "1.0.0")),
                    "approved_at": _utc_now(),
                    "sha256": sha256_file(target),
                    "change_id": change_id,
                }
        atomic_write_json(approvals_path, approvals)
        render_all(root)
        graph = build_trace(root)
        if graph.get("status") != "PASS":
            broken = graph.get("broken_references", [])
            duplicates = graph.get("duplicate_ids", [])
            raise RuntimeError(
                "Merged traceability graph is invalid: "
                f"broken={broken[:5] if isinstance(broken, list) else broken}; "
                f"duplicates={duplicates[:5] if isinstance(duplicates, list) else duplicates}"
            )

        history = original_history if isinstance(original_history, list) else []
        history = list(history)
        merged_at = _utc_now()
        merged_files = [
            path.relative_to(root).as_posix()
            for path in sorted(
                [*candidates, *implementation, *execution_evidence],
                key=lambda item: item.as_posix(),
            )
        ]
        history.append({"change_id": change_id, "merged_at": merged_at, "files": merged_files})
        atomic_write_json(history_path, history)
        state = dict(original_scope_state)
        state.setdefault("history", []).append({"from": state.get("state"), "to": "MERGED", "at": merged_at})
        state["state"] = "MERGED"
        state["updated_at"] = merged_at
        atomic_write_json(scope_state_path, state)
        change = dict(original_change_manifest)
        change["status"] = "MERGED"
        change["merged_at"] = merged_at
        atomic_write_json(change_manifest_path, change)
        project_state = dict(original_project_state)
        project_state["active_change"] = None
        atomic_write_json(project_state_path, project_state)
        return {"status": "MERGED", "change_id": change_id, "merged_at": merged_at, "files": merged_files}
    except Exception:
        for path, value in originals.items():
            if value is None:
                path.unlink(missing_ok=True)
                if path.parent.name == "features":
                    (root / "docs" / "sdd" / "features" / f"{path.stem}.md").unlink(missing_ok=True)
            else:
                atomic_write_json(path, value)
        for path, value in implementation_originals.items():
            if value is None:
                path.unlink(missing_ok=True)
            else:
                _atomic_write_bytes(path, value)
        atomic_write_json(approvals_path, original_approvals)
        if original_trace is None:
            trace_path.unlink(missing_ok=True)
        else:
            atomic_write_json(trace_path, original_trace)
        if original_history is None:
            history_path.unlink(missing_ok=True)
        else:
            atomic_write_json(history_path, original_history)
        atomic_write_json(scope_state_path, original_scope_state)
        atomic_write_json(change_manifest_path, original_change_manifest)
        atomic_write_json(project_state_path, original_project_state)
        # Restore generated views from the restored canonical baseline.
        render_all(root)
        raise
