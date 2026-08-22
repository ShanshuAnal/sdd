"""Explicit human approval records and immutable SHA-256 baselines."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Mapping

from sdd.constants import (
    APPROVAL_ARTIFACTS,
    APPROVAL_REQUIRED_STATES,
    APPROVAL_RESULT_STATES,
    APPROVALS_FILE,
    SCHEMA_VERSIONS,
)
from sdd.errors import (
    ApprovalError,
    ApprovedArtifactDriftError,
    ArtifactNotFoundError,
    BlockedError,
    ValidationError,
)

from .hashing import sha256_file
from .io import atomic_write_json, read_json, resolve_within, utc_now
from .state import assert_state, transition_state


_STAGE_ALIASES = {
    "business-model": "model",
    "business_model": "model",
    "system-spec": "spec",
    "system_spec": "spec",
    "technical-design": "design",
    "technical_design": "design",
}


def _normalize_stage(stage: str) -> str:
    normalized = stage.strip().lower()
    normalized = _STAGE_ALIASES.get(normalized, normalized)
    if normalized not in APPROVAL_ARTIFACTS:
        raise ApprovalError(
            f"Unknown approval stage: {stage}",
            details={"allowed": list(APPROVAL_ARTIFACTS)},
        )
    return normalized


def _project_root(project: str | Path | Any) -> Path:
    if not isinstance(project, (str, Path)) and hasattr(project, "root"):
        return Path(project.root).resolve()
    candidate = Path(project).expanduser().resolve()
    if (candidate / ".sdd" / "project.json").is_file():
        return candidate
    from .project import find_project_root

    return find_project_root(candidate)


def approvals_path(project: str | Path | Any) -> Path:
    root = _project_root(project)
    return resolve_within(root, Path(".sdd") / APPROVALS_FILE)


def load_approvals(project: str | Path | Any) -> dict[str, Any]:
    document = read_json(approvals_path(project), default={})
    if not isinstance(document, dict):
        raise ApprovalError("approvals.json must contain a JSON object")
    return document


def artifact_path(project: str | Path | Any, stage: str) -> Path:
    root = _project_root(project)
    normalized = _normalize_stage(stage)
    return resolve_within(root, APPROVAL_ARTIFACTS[normalized])


def _assert_no_blocking_unknowns(artifact: Mapping[str, Any]) -> None:
    unknowns = artifact.get("unknowns", [])
    if not isinstance(unknowns, list):
        raise ValidationError("Artifact unknowns must be a list")
    blocking = [
        item
        for item in unknowns
        if isinstance(item, Mapping)
        and item.get("blocking") is True
        and str(item.get("status", "OPEN")).upper()
        not in {"RESOLVED", "CLOSED", "ANSWERED"}
    ]
    if blocking:
        raise BlockedError(
            "Approval blocked by unresolved blocking UNKNOWNs",
            code="SDD-BLOCKING-UNKNOWN",
            details={"unknown_ids": [item.get("id") for item in blocking]},
        )


def _assert_validation_pass(validation: Mapping[str, Any] | Any | None) -> None:
    if validation is None:
        return
    raw_status = (
        validation.get("status", "INCOMPLETE")
        if isinstance(validation, Mapping)
        else getattr(validation, "status", "INCOMPLETE")
    )
    status = str(getattr(raw_status, "value", raw_status)).upper()
    if status == "PASS":
        return
    if status == "BLOCKED":
        raise BlockedError("Artifact validation is BLOCKED")
    raise ValidationError(f"Artifact validation must PASS before approval; found {status}")


def approve_artifact(
    project: str | Path | Any,
    stage: str,
    *,
    validation: Mapping[str, Any] | Any | None = None,
    approved_by: str | None = None,
) -> dict[str, Any]:
    """Record an explicit approval and transition the workflow state."""

    root = _project_root(project)
    normalized = _normalize_stage(stage)
    assert_state(root, APPROVAL_REQUIRED_STATES[normalized])
    path = artifact_path(root, normalized)
    if not path.is_file():
        raise ArtifactNotFoundError(
            f"Cannot approve missing artifact: {path}",
            details={"stage": normalized, "path": str(path)},
        )
    artifact = read_json(path)
    if not isinstance(artifact, dict):
        raise ValidationError("Approved artifact must contain a JSON object")
    _assert_no_blocking_unknowns(artifact)
    # Approval is a runtime security boundary: never trust a caller-supplied
    # status as proof that the current on-disk artifact was validated.
    from .validation import validate_artifact

    _assert_validation_pass(validate_artifact(root, normalized))
    _assert_validation_pass(validation)

    metadata = artifact.get("metadata", {})
    version = metadata.get("version") if isinstance(metadata, dict) else None
    if not version:
        version = SCHEMA_VERSIONS[
            {"model": "business_model", "spec": "system_spec", "design": "technical_design"}[
                normalized
            ]
        ]
    record: dict[str, Any] = {
        "artifact": APPROVAL_ARTIFACTS[normalized],
        "version": str(version),
        "approved_at": utc_now(),
        "sha256": sha256_file(path),
    }
    if approved_by:
        record["approved_by"] = approved_by

    approvals = load_approvals(root)
    original_approvals = copy.deepcopy(approvals)
    approvals[normalized] = record
    atomic_write_json(approvals_path(root), approvals)
    try:
        transition_state(
            root,
            APPROVAL_RESULT_STATES[normalized],
            approval=True,
            reason=f"Explicit approval: {normalized}",
        )
    except Exception:
        # Avoid leaving a false approval if the state write fails.
        atomic_write_json(approvals_path(root), original_approvals)
        raise
    return record


def get_approval(project: str | Path | Any, stage: str) -> dict[str, Any] | None:
    normalized = _normalize_stage(stage)
    record = load_approvals(project).get(normalized)
    return copy.deepcopy(record) if isinstance(record, dict) else None


def approval_status(project: str | Path | Any, stage: str) -> dict[str, Any]:
    normalized = _normalize_stage(stage)
    record = get_approval(project, normalized)
    if record is None:
        return {
            "stage": normalized,
            "approved": False,
            "drift": False,
            "status": "UNAPPROVED",
        }
    expected_artifact = APPROVAL_ARTIFACTS[normalized]
    recorded_artifact = str(record.get("artifact", "")).replace("\\", "/")
    version = record.get("version")
    expected_hash = record.get("sha256")
    malformed_reasons: list[str] = []
    if recorded_artifact != expected_artifact:
        malformed_reasons.append(
            f"approval artifact must be {expected_artifact}, found {recorded_artifact or '<missing>'}"
        )
    if not isinstance(version, str) or not version.strip():
        malformed_reasons.append("approval version is missing")
    if not isinstance(expected_hash, str) or len(expected_hash) != 64 or any(
        character not in "0123456789abcdefABCDEF" for character in expected_hash
    ):
        malformed_reasons.append("approval SHA-256 is invalid")
    if malformed_reasons:
        return {
            "stage": normalized,
            "approved": True,
            "drift": True,
            "status": "DRIFT",
            "reason": "; ".join(malformed_reasons),
            "expected_sha256": expected_hash,
            "actual_sha256": None,
        }
    path = artifact_path(project, normalized)
    if not path.is_file():
        return {
            "stage": normalized,
            "approved": True,
            "drift": True,
            "status": "DRIFT",
            "reason": "approved artifact is missing",
            "expected_sha256": record.get("sha256"),
            "actual_sha256": None,
        }
    actual = sha256_file(path)
    expected = expected_hash
    drift = actual != expected
    return {
        "stage": normalized,
        "approved": True,
        "drift": drift,
        "status": "DRIFT" if drift else "PASS",
        "expected_sha256": expected,
        "actual_sha256": actual,
    }


def has_approval_drift(project: str | Path | Any, stage: str) -> bool:
    return bool(approval_status(project, stage)["drift"])


def check_approved_drift(
    project: str | Path | Any, stage: str | None = None
) -> bool | dict[str, dict[str, Any]]:
    """Check one stage, or return all drifted approved stages.

    The no-stage form is intentionally falsey when the baseline is intact, so
    execution gates can use it directly in a condition while retaining detailed
    diagnostics when drift exists.
    """

    if stage is not None:
        return has_approval_drift(project, stage)
    result: dict[str, dict[str, Any]] = {}
    for approved_stage in load_approvals(project):
        if approved_stage not in APPROVAL_ARTIFACTS:
            continue
        status = approval_status(project, approved_stage)
        if status["drift"]:
            result[approved_stage] = status
    return result


def assert_approval_valid(project: str | Path | Any, stage: str) -> dict[str, Any]:
    status = approval_status(project, stage)
    if not status["approved"]:
        raise BlockedError(
            f"Artifact has not been approved: {_normalize_stage(stage)}",
            code="SDD-APPROVAL-MISSING",
        )
    if status["drift"]:
        raise ApprovedArtifactDriftError(
            f"APPROVED ARTIFACT DRIFT: {_normalize_stage(stage)}",
            details=status,
        )
    approval = get_approval(project, stage)
    assert approval is not None
    return approval


def check_all_approvals(project: str | Path | Any) -> dict[str, dict[str, Any]]:
    approvals = load_approvals(project)
    return {stage: approval_status(project, stage) for stage in approvals if stage in APPROVAL_ARTIFACTS}


# Concise aliases for CLI callers.
approve = approve_artifact
verify_approval = assert_approval_valid
