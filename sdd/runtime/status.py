"""Derive project status from runtime state and canonical files."""

from __future__ import annotations

from pathlib import Path

from sdd.errors import SDDError

from .approvals import check_all_approvals
from .execution import inspect_execution_lock
from .gate import (
    CHANGE_COMMAND_APPROVALS,
    CHANGE_COMMAND_STATES,
    allowed_commands_for_state,
    blocked_commands_for_state,
)
from .io import read_json
from .project import load_project
from .state import load_state
from .validation import validate_artifact


def _blocking_unknowns(value: object, source: str, result: list[dict[str, object]]) -> None:
    if isinstance(value, dict):
        if value.get("blocking") is True and str(value.get("status", "OPEN")).upper() not in {
            "RESOLVED",
            "CLOSED",
            "ANSWERED",
        }:
            result.append(
                {
                    "id": value.get("id"),
                    "question": value.get("question"),
                    "affects": value.get("affects", []),
                    "source": source,
                }
            )
        for child in value.values():
            _blocking_unknowns(child, source, result)
    elif isinstance(value, list):
        for child in value:
            _blocking_unknowns(child, source, result)


def project_status(project_root: Path | str) -> dict[str, object]:
    root = Path(project_root).resolve()
    from .changes import (
        active_change_scope,
        assert_change_stage_valid,
        change_status,
        load_change_state,
    )

    change_scope = active_change_scope(root)
    active_change_status = change_status(root, change_scope.name) if change_scope is not None else None
    change_state = load_change_state(change_scope) if change_scope is not None else None
    project = load_project(root)
    state = load_state(root)
    approvals = check_all_approvals(root)
    lock = inspect_execution_lock(root)
    unknowns: list[dict[str, object]] = []
    validation: dict[str, object] = {}
    for kind, relative in {
        "model": ".sdd/artifacts/business-model.json",
        "spec": ".sdd/artifacts/system-spec.json",
        "design": ".sdd/artifacts/technical-design.json",
        "plan": ".sdd/artifacts/system-plan.json",
    }.items():
        path = root / relative
        if path.exists():
            document = read_json(path)
            _blocking_unknowns(document, relative, unknowns)
            validation[kind] = validate_artifact(root, kind).to_dict()
        else:
            validation[kind] = {"status": "NOT_CREATED", "issues": []}
    changes: list[dict[str, object]] = []
    changes_dir = root / ".sdd" / "changes"
    if changes_dir.exists():
        for path in sorted(changes_dir.glob("CHG-*/state.json")):
            item = read_json(path)
            changes.append({"change_id": item.get("change_id", path.parent.name), "state": item.get("state")})
    workflow_state = str(state["state"])
    drifted = [stage for stage, value in approvals.items() if value.get("drift")]
    required_by_state = {
        "MODEL_APPROVED": ("model",),
        "SPEC_DRAFT": ("model",),
        "SPEC_APPROVED": ("model", "spec"),
        "DESIGN_DRAFT": ("model", "spec"),
        "DESIGN_APPROVED": ("model", "spec", "design"),
        "PLANNED": ("model", "spec", "design"),
        "IMPLEMENTING": ("model", "spec", "design"),
        "VERIFIED": ("model", "spec", "design"),
        "CONVERGED": ("model", "spec", "design"),
    }
    required_approvals = required_by_state.get(workflow_state, ())
    missing_approvals = [stage for stage in required_approvals if not approvals.get(stage, {}).get("approved")]
    base_allowed = allowed_commands_for_state(workflow_state)
    command_requirements = {
        "spec": ("model",),
        "design": ("model", "spec"),
        "plan": ("model", "spec", "design"),
        "implement": ("model", "spec", "design"),
        "verify": ("model", "spec", "design"),
        "converge": ("model", "spec", "design"),
        "change": ("model", "spec", "design"),
    }
    allowed: list[str] = []
    runtime_blocked = blocked_commands_for_state(workflow_state)
    if change_scope is not None and change_state is not None:
        local_state = str(change_state["state"])
        base_allowed = [
            command
            for command, states in CHANGE_COMMAND_STATES.items()
            if not states or local_state in states
        ]
        runtime_blocked = [
            {
                "command": command,
                "reason": f"change state {local_state} is not one of {', '.join(sorted(states))}",
            }
            for command, states in CHANGE_COMMAND_STATES.items()
            if states and local_state not in states
        ]
        runtime_blocked.append(
            {"command": "change", "reason": f"change {change_scope.name} is already active"}
        )
        if isinstance(active_change_status, dict):
            for unknown_id in active_change_status.get("blocking_unknowns", []):
                unknowns.append(
                    {
                        "id": unknown_id,
                        "question": None,
                        "affects": [],
                        "source": f".sdd/changes/{change_scope.name}",
                    }
                )

    for command in base_allowed:
        baseline_requirements = (
            ("model", "spec", "design")
            if change_scope is not None and command != "status"
            else command_requirements.get(command, ())
        )
        missing_for_command = [
            stage
            for stage in baseline_requirements
            if not approvals.get(stage, {}).get("approved") or approvals.get(stage, {}).get("drift")
        ]
        local_reason: str | None = None
        if change_scope is not None:
            for stage in CHANGE_COMMAND_APPROVALS.get(command, ()):
                try:
                    assert_change_stage_valid(root, stage)
                except (SDDError, RuntimeError, ValueError, FileNotFoundError) as exc:
                    local_reason = str(exc)
                    break
            if command == "model" and str(change_state.get("state")) == "IMPACT_ANALYSIS":
                impact_status = str((active_change_status or {}).get("impact_status", "INCOMPLETE"))
                if impact_status not in {"PASS", "COMPLETE"}:
                    local_reason = f"impact analysis is {impact_status}"
        if missing_for_command:
            runtime_blocked.append(
                {"command": command, "reason": f"missing or drifted approvals: {', '.join(missing_for_command)}"}
            )
        elif local_reason:
            runtime_blocked.append({"command": command, "reason": local_reason})
        elif lock and command in {"verify", "converge"}:
            runtime_blocked.append({"command": command, "reason": "an execution lock is active"})
        else:
            allowed.append(command)
    return {
        "status": "BLOCKED" if drifted or missing_approvals or unknowns else "PASS",
        "project": {
            "name": project.get("project_name"),
            "id": project.get("project_id"),
            "root": str(root),
        },
        "harness_version": project.get("harness_version"),
        "baseline_state": workflow_state,
        "approved_artifact_hash_status": approvals,
        "missing_required_approvals": missing_approvals,
        "active_feature": (change_state or state).get("active_feature") or (lock or {}).get("feature"),
        "active_task": (change_state or state).get("active_task") or (lock or {}).get("task"),
        "execution_lock": lock,
        "blocking_unknowns": unknowns,
        "change_sets": changes,
        "active_change": state.get("active_change"),
        "active_change_status": active_change_status,
        "validation": validation,
        "allowed_commands": allowed,
        "blocked_commands": runtime_blocked,
    }
