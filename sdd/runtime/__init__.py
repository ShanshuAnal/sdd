"""Deterministic runtime primitives for the SDD harness."""

from .approvals import (
    approval_status,
    approve_artifact,
    assert_approval_valid,
    check_all_approvals,
    check_approved_drift,
    has_approval_drift,
)
from .hashing import sha256_file, sha256_json
from .project import (
    ProjectPaths,
    detect_build_commands,
    discover_project,
    doctor_project,
    find_project_root,
    init_project,
)
from .state import (
    WorkflowState,
    allowed_transitions,
    can_transition,
    current_state,
    load_state,
    save_state,
    transition_state,
)

__all__ = [
    "ProjectPaths",
    "WorkflowState",
    "allowed_transitions",
    "approval_status",
    "approve_artifact",
    "assert_approval_valid",
    "can_transition",
    "check_all_approvals",
    "check_approved_drift",
    "current_state",
    "detect_build_commands",
    "discover_project",
    "doctor_project",
    "find_project_root",
    "has_approval_drift",
    "init_project",
    "load_state",
    "save_state",
    "sha256_file",
    "sha256_json",
    "transition_state",
]
