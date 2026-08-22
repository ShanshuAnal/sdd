"""Shared constants for the SDD workflow harness.

This module intentionally contains data only.  Runtime modules may import it
without creating dependency cycles.
"""

from __future__ import annotations

from typing import Final


HARNESS_NAME: Final = "sdd-harness"
HARNESS_VERSION: Final = "1.0.0"
SCHEMA_VERSION: Final = "1.0.0"

# Public CLI exit codes.  Keeping them here makes errors and the CLI agree.
EXIT_SUCCESS: Final = 0
EXIT_VALIDATION_FAILURE: Final = 1
EXIT_BLOCKED: Final = 2
EXIT_INVALID_COMMAND: Final = 3
EXIT_RUNTIME_ERROR: Final = 4

SDD_DIRNAME: Final = ".sdd"
PROJECT_FILE: Final = "project.json"
STATE_FILE: Final = "state.json"
LOCK_FILE: Final = "lock.json"
APPROVALS_FILE: Final = "approvals.json"
TRACEABILITY_FILE: Final = "traceability.json"

WORKFLOW_STATES: Final[tuple[str, ...]] = (
    "INITIALIZED",
    "MODEL_DRAFT",
    "MODEL_APPROVED",
    "SPEC_DRAFT",
    "SPEC_APPROVED",
    "DESIGN_DRAFT",
    "DESIGN_APPROVED",
    "PLANNED",
    "IMPLEMENTING",
    "VERIFIED",
    "CONVERGED",
)

WORKFLOW_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    "INITIALIZED": frozenset({"MODEL_DRAFT"}),
    "MODEL_DRAFT": frozenset({"MODEL_APPROVED"}),
    "MODEL_APPROVED": frozenset({"SPEC_DRAFT"}),
    "SPEC_DRAFT": frozenset({"SPEC_APPROVED"}),
    "SPEC_APPROVED": frozenset({"DESIGN_DRAFT"}),
    "DESIGN_DRAFT": frozenset({"DESIGN_APPROVED"}),
    "DESIGN_APPROVED": frozenset({"PLANNED"}),
    "PLANNED": frozenset({"IMPLEMENTING"}),
    # A feature can contain several tasks, so remaining in IMPLEMENTING is a
    # legitimate persisted state even though no transition call is required.
    "IMPLEMENTING": frozenset({"IMPLEMENTING", "VERIFIED"}),
    "VERIFIED": frozenset({"CONVERGED", "IMPLEMENTING"}),
    "CONVERGED": frozenset(),
}

APPROVAL_STAGES: Final[tuple[str, ...]] = ("model", "spec", "design")
APPROVAL_ARTIFACTS: Final[dict[str, str]] = {
    "model": ".sdd/artifacts/business-model.json",
    "spec": ".sdd/artifacts/system-spec.json",
    "design": ".sdd/artifacts/technical-design.json",
}
APPROVAL_REQUIRED_STATES: Final[dict[str, str]] = {
    "model": "MODEL_DRAFT",
    "spec": "SPEC_DRAFT",
    "design": "DESIGN_DRAFT",
}
APPROVAL_RESULT_STATES: Final[dict[str, str]] = {
    "model": "MODEL_APPROVED",
    "spec": "SPEC_APPROVED",
    "design": "DESIGN_APPROVED",
}

METHODOLOGY_VERSIONS: Final[dict[str, str]] = {
    "business_modeling": "1.0.0",
    "technical_modeling": "1.0.0",
}

# The task contract mandates these lock entries.  Extra packaged schemas can
# evolve independently without weakening validation of the required baseline.
SCHEMA_VERSIONS: Final[dict[str, str]] = {
    "business_model": "1.0.0",
    "system_spec": "1.0.0",
    "technical_design": "1.0.0",
    "feature": "1.0.0",
}

REQUIRED_LOCK: Final[dict[str, object]] = {
    "harness": {"name": HARNESS_NAME, "version": HARNESS_VERSION},
    "methodology": METHODOLOGY_VERSIONS,
    "schemas": SCHEMA_VERSIONS,
}

PROJECT_DIRECTORIES: Final[tuple[str, ...]] = (
    ".sdd/artifacts",
    ".sdd/features",
    ".sdd/changes",
    ".sdd/evidence",
    ".sdd/guards",
    ".sdd/runtime",
    "docs/sdd/business",
    "docs/sdd/spec",
    "docs/sdd/design",
    "docs/sdd/features",
    "docs/sdd/verification",
    "docs/sdd/convergence",
    "docs/sdd/changes",
)

