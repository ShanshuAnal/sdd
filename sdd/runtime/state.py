"""Persistent deterministic workflow finite-state machine."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any

from sdd.constants import (
    APPROVAL_RESULT_STATES,
    STATE_FILE,
    WORKFLOW_STATES,
    WORKFLOW_TRANSITIONS,
)
from sdd.errors import InvalidStateError

from .io import atomic_write_json, read_json, resolve_within, utc_now


class WorkflowState(str, Enum):
    INITIALIZED = "INITIALIZED"
    MODEL_DRAFT = "MODEL_DRAFT"
    MODEL_APPROVED = "MODEL_APPROVED"
    SPEC_DRAFT = "SPEC_DRAFT"
    SPEC_APPROVED = "SPEC_APPROVED"
    DESIGN_DRAFT = "DESIGN_DRAFT"
    DESIGN_APPROVED = "DESIGN_APPROVED"
    PLANNED = "PLANNED"
    IMPLEMENTING = "IMPLEMENTING"
    VERIFIED = "VERIFIED"
    CONVERGED = "CONVERGED"


APPROVED_STATES = frozenset(APPROVAL_RESULT_STATES.values())


def initial_state_document(*, timestamp: str | None = None) -> dict[str, Any]:
    now = timestamp or utc_now()
    return {
        "state": WorkflowState.INITIALIZED.value,
        "updated_at": now,
        "active_feature": None,
        "active_task": None,
        "active_change": None,
        "active_execution": None,
        "execution_lock_sha256": None,
        "history": [],
    }


def _coerce_state(value: WorkflowState | str) -> WorkflowState:
    try:
        return value if isinstance(value, WorkflowState) else WorkflowState(value)
    except ValueError as exc:
        raise InvalidStateError(f"Unknown workflow state: {value}") from exc


def _project_root(project: str | Path | Any) -> Path:
    if not isinstance(project, (str, Path)) and hasattr(project, "root"):
        return Path(project.root).resolve()
    candidate = Path(project).expanduser().resolve()
    if (candidate / ".sdd" / "project.json").is_file():
        return candidate
    # Import lazily to keep project initialization free of module cycles.
    from .project import find_project_root

    return find_project_root(candidate)


def state_path(project: str | Path | Any) -> Path:
    root = _project_root(project)
    return resolve_within(root, Path(".sdd") / STATE_FILE)


def load_state(project: str | Path | Any) -> dict[str, Any]:
    document = read_json(state_path(project))
    if not isinstance(document, dict):
        raise InvalidStateError("state.json must contain a JSON object")
    # Read the early-development ``workflow_state`` spelling if encountered,
    # but always persist the canonical ``state`` spelling.
    raw_state = document.get("state", document.get("workflow_state"))
    state = _coerce_state(raw_state)
    document["state"] = state.value
    document.setdefault("history", [])
    document.setdefault("active_feature", None)
    document.setdefault("active_task", None)
    document.setdefault("active_change", None)
    document.setdefault("active_execution", None)
    document.setdefault("execution_lock_sha256", None)
    return document


def save_state(project: str | Path | Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and atomically persist an entire state document."""

    if not isinstance(payload, dict):
        raise InvalidStateError("State payload must be a JSON object")
    document = dict(payload)
    raw_state = document.get("state", document.get("workflow_state"))
    state = _coerce_state(raw_state)
    document.pop("workflow_state", None)
    document["state"] = state.value
    history = document.setdefault("history", [])
    if not isinstance(history, list):
        raise InvalidStateError("State history must be a list")
    document.setdefault("updated_at", utc_now())
    document.setdefault("active_feature", None)
    document.setdefault("active_task", None)
    document.setdefault("active_change", None)
    document.setdefault("active_execution", None)
    document.setdefault("execution_lock_sha256", None)
    atomic_write_json(state_path(project), document)
    return document


def current_state(project: str | Path | Any) -> WorkflowState:
    return _coerce_state(load_state(project)["state"])


def allowed_transitions(state: WorkflowState | str) -> tuple[WorkflowState, ...]:
    current = _coerce_state(state)
    return tuple(WorkflowState(item) for item in sorted(WORKFLOW_TRANSITIONS[current.value]))


def can_transition(
    source: WorkflowState | str, target: WorkflowState | str
) -> bool:
    current = _coerce_state(source)
    desired = _coerce_state(target)
    return desired.value in WORKFLOW_TRANSITIONS[current.value]


def transition_state(
    project: str | Path | Any,
    target: WorkflowState | str,
    *,
    approval: bool = False,
    reason: str | None = None,
) -> dict[str, Any]:
    """Persist a legal transition.

    Approved states are deliberately inaccessible to ordinary callers.  The
    approval runtime supplies ``approval=True`` only after hashing the artifact.
    """

    document = load_state(project)
    source = _coerce_state(document["state"])
    desired = _coerce_state(target)
    if source == desired:
        return document
    if desired.value in APPROVED_STATES and not approval:
        raise InvalidStateError(
            f"Transition to {desired.value} requires an explicit approval",
            code="SDD-EXPLICIT-APPROVAL-REQUIRED",
        )
    if not can_transition(source, desired):
        raise InvalidStateError(
            f"Illegal workflow transition: {source.value} -> {desired.value}",
            details={"from": source.value, "to": desired.value},
        )
    now = utc_now()
    entry: dict[str, Any] = {
        "from": source.value,
        "to": desired.value,
        "at": now,
    }
    if reason:
        entry["reason"] = reason
    document["state"] = desired.value
    document["updated_at"] = now
    document.setdefault("history", []).append(entry)
    return save_state(project, document)


def assert_state(
    project: str | Path | Any, expected: WorkflowState | str
) -> dict[str, Any]:
    document = load_state(project)
    actual = _coerce_state(document["state"])
    wanted = _coerce_state(expected)
    if actual != wanted:
        raise InvalidStateError(
            f"Expected workflow state {wanted.value}, found {actual.value}",
            details={"expected": wanted.value, "actual": actual.value},
        )
    return document


# Compact aliases used by adapters and tests.
get_state = current_state
transition = transition_state
