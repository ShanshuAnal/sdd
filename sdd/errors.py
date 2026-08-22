"""Domain-specific exceptions and stable process exit semantics."""

from __future__ import annotations

from typing import Any

from .constants import (
    EXIT_BLOCKED,
    EXIT_INVALID_COMMAND,
    EXIT_RUNTIME_ERROR,
    EXIT_VALIDATION_FAILURE,
)


class SDDError(Exception):
    """Base class for expected harness failures.

    ``code`` is a stable machine-readable identifier, while the exception text
    remains suitable for a human-facing CLI message.
    """

    exit_code = EXIT_RUNTIME_ERROR
    default_code = "SDD-RUNTIME-ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code or self.default_code
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": str(self),
            "exit_code": self.exit_code,
            "details": self.details,
        }


class ValidationError(SDDError):
    exit_code = EXIT_VALIDATION_FAILURE
    default_code = "SDD-VALIDATION-FAILED"


class BlockedError(SDDError):
    exit_code = EXIT_BLOCKED
    default_code = "SDD-BLOCKED"


class InvalidCommandError(SDDError):
    exit_code = EXIT_INVALID_COMMAND
    default_code = "SDD-INVALID-COMMAND"


class InvalidStateError(InvalidCommandError):
    default_code = "SDD-INVALID-STATE"


class ProjectNotFoundError(InvalidCommandError):
    default_code = "SDD-PROJECT-NOT-FOUND"


class ProjectAlreadyInitializedError(InvalidCommandError):
    default_code = "SDD-PROJECT-ALREADY-INITIALIZED"


class ArtifactNotFoundError(InvalidCommandError):
    default_code = "SDD-ARTIFACT-NOT-FOUND"


class ApprovalError(InvalidCommandError):
    default_code = "SDD-APPROVAL-ERROR"


class ApprovedArtifactDriftError(BlockedError):
    default_code = "SDD-APPROVED-ARTIFACT-DRIFT"


class CorruptJSONError(SDDError):
    default_code = "SDD-CORRUPT-JSON"


class UnsafePathError(SDDError):
    default_code = "SDD-UNSAFE-PATH"


class ResourceNotFoundError(InvalidCommandError):
    default_code = "SDD-RESOURCE-NOT-FOUND"


# Compatibility with the spelling often used by callers.
SddError = SDDError

