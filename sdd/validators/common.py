"""Shared, deterministic validation primitives.

Validators in this package intentionally operate on plain dictionaries.  They
do not read the filesystem and they do not depend on a JSON-schema package, so
the same checks can be used by the CLI, tests, and change-set workspaces.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Any, Iterable, Iterator, Mapping, Sequence


class ValidationStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    INCOMPLETE = "INCOMPLETE"


class Severity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


@dataclass(frozen=True)
class Issue:
    code: str
    severity: Severity | str
    message: str
    artifact_id: str | None = None
    path: str = ""
    related_ids: tuple[str, ...] | list[str] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "severity", Severity(self.severity))
        object.__setattr__(self, "related_ids", tuple(self.related_ids))

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "artifact_id": self.artifact_id,
            "message": self.message,
            "path": self.path,
            "related_ids": list(self.related_ids),
        }


@dataclass(frozen=True)
class ValidationResult:
    status: ValidationStatus | str
    issues: tuple[Issue, ...] | list[Issue] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", ValidationStatus(self.status))
        object.__setattr__(self, "issues", tuple(self.issues))

    @property
    def ok(self) -> bool:
        return self.status is ValidationStatus.PASS

    @property
    def exit_code(self) -> int:
        if self.status is ValidationStatus.PASS:
            return 0
        if self.status is ValidationStatus.BLOCKED:
            return 2
        return 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "issues": [issue.to_dict() for issue in self.issues],
        }

    @classmethod
    def combine(cls, *results: "ValidationResult") -> "ValidationResult":
        builder = ValidationBuilder()
        for result in results:
            builder.extend(result)
        return builder.result()


class ValidationBuilder:
    """Collect issues while retaining the reason for a non-PASS outcome."""

    def __init__(self) -> None:
        self.issues: list[Issue] = []
        self._blocked = False
        self._incomplete = False

    def add(
        self,
        code: str,
        message: str,
        *,
        severity: Severity | str = Severity.ERROR,
        artifact_id: str | None = None,
        path: str = "",
        related_ids: Iterable[str] = (),
    ) -> None:
        self.issues.append(
            Issue(
                code=code,
                severity=severity,
                artifact_id=artifact_id,
                message=message,
                path=path,
                related_ids=tuple(related_ids),
            )
        )

    def error(self, code: str, message: str, **kwargs: Any) -> None:
        self.add(code, message, severity=Severity.ERROR, **kwargs)

    def warning(self, code: str, message: str, **kwargs: Any) -> None:
        self.add(code, message, severity=Severity.WARNING, **kwargs)

    def blocked(self, code: str, message: str, **kwargs: Any) -> None:
        self._blocked = True
        self.add(code, message, severity=Severity.ERROR, **kwargs)

    def incomplete(self, code: str, message: str, **kwargs: Any) -> None:
        self._incomplete = True
        self.add(code, message, severity=Severity.WARNING, **kwargs)

    def extend(self, result: ValidationResult) -> None:
        self.issues.extend(result.issues)
        self._blocked = self._blocked or result.status is ValidationStatus.BLOCKED
        self._incomplete = self._incomplete or result.status is ValidationStatus.INCOMPLETE

    def result(self) -> ValidationResult:
        # A gate that cannot proceed is more useful than a structural FAIL when
        # both are present; callers still receive every structural issue.
        if self._blocked:
            status = ValidationStatus.BLOCKED
        elif any(issue.severity is Severity.ERROR for issue in self.issues):
            status = ValidationStatus.FAIL
        elif self._incomplete:
            status = ValidationStatus.INCOMPLETE
        else:
            status = ValidationStatus.PASS
        return ValidationResult(status, self.issues)


def is_mapping(value: Any) -> bool:
    return isinstance(value, Mapping)


def items(value: Any) -> list[Any]:
    """Normalize a JSON array or id-keyed JSON object to an item list."""

    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, Mapping):
        normalized: list[Any] = []
        for key, entry in value.items():
            if isinstance(entry, Mapping) and "id" not in entry:
                normalized.append({"id": str(key), **entry})
            else:
                normalized.append(entry)
        return normalized
    return []


def item_id(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        candidate = value.get("id")
        return candidate if isinstance(candidate, str) and candidate else None
    return None


def flatten_refs(value: Any) -> list[str]:
    """Extract IDs from strings, lists, or small reference objects."""

    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, Mapping):
        direct = value.get("id") or value.get("ref") or value.get("artifact_id")
        if isinstance(direct, str):
            return [direct]
        result: list[str] = []
        for nested in value.values():
            result.extend(flatten_refs(nested))
        return result
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        result = []
        for nested in value:
            result.extend(flatten_refs(nested))
        return result
    return []


def get_refs(entry: Mapping[str, Any], *keys: str) -> list[str]:
    result: list[str] = []
    for key in keys:
        if key in entry:
            result.extend(flatten_refs(entry[key]))
    # Preserve input order while eliminating duplicate diagnostics.
    return list(dict.fromkeys(result))


def context_documents(context: Mapping[str, Any] | None) -> Iterator[Mapping[str, Any]]:
    if not context:
        return
    for value in context.values():
        if isinstance(value, Mapping):
            yield value


def all_defined_ids(*documents: Mapping[str, Any] | None) -> set[str]:
    """Collect object IDs from artifacts, without treating plain refs as defs."""

    result: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, Mapping):
            identifier = value.get("id")
            if isinstance(identifier, str) and identifier:
                result.add(identifier)
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    for document in documents:
        if document:
            visit(document)
    return result


def validate_sections(
    builder: ValidationBuilder,
    artifact: Mapping[str, Any],
    specifications: Mapping[str, str | tuple[str, ...]],
    *,
    code_prefix: str,
    required: Iterable[str] = (),
) -> dict[str, Mapping[str, Any]]:
    """Validate section shape, ID prefix, and artifact-wide uniqueness."""

    index: dict[str, Mapping[str, Any]] = {}
    required_set = set(required)
    for section, prefixes in specifications.items():
        if section not in artifact:
            if section in required_set:
                builder.incomplete(
                    f"{code_prefix}-SECTION-MISSING",
                    f"Required section '{section}' is missing.",
                    path=f"/{section}",
                )
            continue
        raw = artifact.get(section)
        if not isinstance(raw, (list, tuple, Mapping)):
            builder.error(
                f"{code_prefix}-SECTION-TYPE",
                f"Section '{section}' must be an array or id-keyed object.",
                path=f"/{section}",
            )
            continue
        accepted = (prefixes,) if isinstance(prefixes, str) else prefixes
        for offset, entry in enumerate(items(raw)):
            path = f"/{section}/{offset}"
            if not isinstance(entry, Mapping):
                builder.error(
                    f"{code_prefix}-ITEM-TYPE",
                    f"Items in '{section}' must be objects.",
                    path=path,
                )
                continue
            identifier = item_id(entry)
            if not identifier:
                builder.error(
                    f"{code_prefix}-ID-MISSING",
                    f"Item in '{section}' has no stable id.",
                    path=f"{path}/id",
                )
                continue
            if accepted and not identifier.startswith(accepted):
                builder.error(
                    f"{code_prefix}-ID-PREFIX",
                    f"ID '{identifier}' must start with {', '.join(accepted)}.",
                    artifact_id=identifier,
                    path=f"{path}/id",
                )
            if identifier in index:
                builder.error(
                    f"{code_prefix}-ID-DUPLICATE",
                    f"Duplicate ID '{identifier}'.",
                    artifact_id=identifier,
                    path=f"{path}/id",
                )
            else:
                index[identifier] = entry
    return index


def validate_references(
    builder: ValidationBuilder,
    owner: Mapping[str, Any],
    refs: Iterable[str],
    available: set[str] | Mapping[str, Any],
    *,
    code: str,
    path: str,
    allowed_prefixes: tuple[str, ...] = (),
    message: str = "Reference does not exist",
) -> None:
    known = set(available)
    owner_id = item_id(owner)
    for ref in refs:
        if allowed_prefixes and not ref.startswith(allowed_prefixes):
            builder.error(
                f"{code}-PREFIX",
                f"Reference '{ref}' has an invalid ID prefix.",
                artifact_id=owner_id,
                path=path,
                related_ids=(ref,),
            )
        if ref not in known:
            builder.error(
                code,
                f"{message}: '{ref}'.",
                artifact_id=owner_id,
                path=path,
                related_ids=(ref,),
            )


def validate_unknowns(
    builder: ValidationBuilder,
    artifact: Mapping[str, Any],
    *,
    code_prefix: str,
) -> None:
    for offset, unknown in enumerate(items(artifact.get("unknowns"))):
        if not isinstance(unknown, Mapping):
            continue
        status = str(unknown.get("status", "OPEN")).upper()
        blocking = unknown.get("blocking") is True
        if blocking and status not in {"RESOLVED", "CLOSED", "ANSWERED"}:
            identifier = item_id(unknown)
            builder.blocked(
                f"{code_prefix}-UNKNOWN-BLOCKING",
                f"Blocking unknown '{identifier or offset}' is still open.",
                artifact_id=identifier,
                path=f"/unknowns/{offset}",
                related_ids=get_refs(unknown, "affects"),
            )


DEFAULT_TECHNICAL_TERMS = (
    "Spring",
    "Controller",
    "Java Class",
    "MyBatis",
    "Mapper",
    "MySQL",
    "Redis",
    "RocketMQ",
    "Kafka",
    "HTTP",
    "REST",
    "RPC",
    "SQL",
    "Microservice",
    "Database Table",
    "Column",
    "Index",
    "Deployment",
)


def validate_technical_leakage(
    builder: ValidationBuilder,
    artifact: Mapping[str, Any],
    *,
    code_prefix: str,
    terms: Iterable[str] = DEFAULT_TECHNICAL_TERMS,
    ignored_fields: Iterable[str] = ("source_notes", "source_note", "raw_requirement"),
) -> None:
    ignored = set(ignored_fields)
    patterns = {
        term: re.compile(rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])", re.IGNORECASE)
        for term in terms
    }

    def visit(value: Any, path: str, owner_id: str | None = None) -> None:
        if isinstance(value, Mapping):
            current_owner = item_id(value) or owner_id
            for key, nested in value.items():
                if key in ignored:
                    continue
                visit(nested, f"{path}/{key}", current_owner)
        elif isinstance(value, list):
            for offset, nested in enumerate(value):
                visit(nested, f"{path}/{offset}", owner_id)
        elif isinstance(value, str):
            found = [term for term, pattern in patterns.items() if pattern.search(value)]
            if found:
                builder.error(
                    f"{code_prefix}-TECHNICAL-LEAKAGE",
                    f"Normative business text contains implementation terminology: {', '.join(found)}.",
                    artifact_id=owner_id,
                    path=path or "/",
                )

    visit(artifact, "")


def find_cycle(graph: Mapping[str, Iterable[str]]) -> list[str] | None:
    """Return one deterministic cycle path, or ``None`` for an acyclic graph."""

    visiting: set[str] = set()
    visited: set[str] = set()
    stack: list[str] = []

    def walk(node: str) -> list[str] | None:
        if node in visiting:
            start = stack.index(node)
            return stack[start:] + [node]
        if node in visited:
            return None
        visiting.add(node)
        stack.append(node)
        for dependency in sorted(set(graph.get(node, ()))):
            cycle = walk(dependency)
            if cycle:
                return cycle
        stack.pop()
        visiting.remove(node)
        visited.add(node)
        return None

    for node in sorted(graph):
        cycle = walk(node)
        if cycle:
            return cycle
    return None


def merge_context(
    context: Mapping[str, Any] | None = None, **documents: Mapping[str, Any] | None
) -> dict[str, Any]:
    merged = dict(context or {})
    for name, document in documents.items():
        if document is not None:
            merged[name] = document
    return merged
