"""Closed, data-only company host-adapter profiles."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Final

from sdd.adapters.base import BUILTIN_ADAPTER_NAMES
from sdd.runtime.io import resolve_within


_PROFILE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "schema_version",
        "name",
        "adapter",
        "target",
        "command_prefix",
        "description_prefix",
    }
)
_REQUIRED_PROFILE_FIELDS: Final[frozenset[str]] = frozenset(
    {"schema_version", "name", "adapter", "target"}
)
_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
)
_COMMAND_PREFIX_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^[a-z0-9]+(?:-[a-z0-9]+)*-$"
)


@dataclass(frozen=True, slots=True)
class CompanyProfile:
    schema_version: int
    name: str
    adapter: str
    target: Path
    command_prefix: str = "sdd-"
    description_prefix: str = ""


def load_company_profile(
    path: str | Path, *, project_root: str | Path
) -> CompanyProfile:
    """Load one constrained JSON profile and validate its project target."""

    source = Path(path)
    document = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("company profile root must be an object")

    keys = set(document)
    unknown = keys - _PROFILE_FIELDS
    if unknown:
        raise KeyError(f"unknown company profile fields: {', '.join(sorted(unknown))}")
    missing = _REQUIRED_PROFILE_FIELDS - keys
    if missing:
        raise KeyError(f"missing company profile fields: {', '.join(sorted(missing))}")

    return _validated_profile(
        schema_version=document["schema_version"],
        name=document["name"],
        adapter=document["adapter"],
        target=document["target"],
        command_prefix=document.get("command_prefix", "sdd-"),
        description_prefix=document.get("description_prefix", ""),
        project_root=project_root,
    )


def validate_company_profile(
    profile: CompanyProfile, *, project_root: str | Path
) -> CompanyProfile:
    """Revalidate a loaded or programmatically constructed profile."""

    if not isinstance(profile, CompanyProfile):
        raise ValueError("profile must be a CompanyProfile")
    return _validated_profile(
        schema_version=profile.schema_version,
        name=profile.name,
        adapter=profile.adapter,
        target=profile.target,
        command_prefix=profile.command_prefix,
        description_prefix=profile.description_prefix,
        project_root=project_root,
    )


def _validated_profile(
    *,
    schema_version: object,
    name: object,
    adapter: object,
    target: object,
    command_prefix: object,
    description_prefix: object,
    project_root: str | Path,
) -> CompanyProfile:
    if type(schema_version) is not int or schema_version != 1:
        raise ValueError("company profile schema_version must equal 1")
    for field, value in (
        ("name", name),
        ("adapter", adapter),
        ("command_prefix", command_prefix),
        ("description_prefix", description_prefix),
    ):
        if not isinstance(value, str):
            raise ValueError(f"company profile {field} must be a string")
    if not isinstance(target, (str, Path)):
        raise ValueError("company profile target must be a string or Path")

    if _NAME_PATTERN.fullmatch(name) is None:
        raise ValueError("invalid company profile name")
    if adapter not in BUILTIN_ADAPTER_NAMES:
        raise ValueError(f"unknown adapter: {adapter}")
    _validate_command_prefix(command_prefix)
    _validate_description_prefix(description_prefix)

    validated_target = _validate_relative_target(str(target))
    resolve_within(project_root, validated_target)
    return CompanyProfile(
        schema_version=schema_version,
        name=name,
        adapter=adapter,
        target=validated_target,
        command_prefix=command_prefix,
        description_prefix=description_prefix,
    )


def _validate_command_prefix(command_prefix: str) -> None:
    if not isinstance(command_prefix, str):
        raise ValueError("company profile command_prefix must be a string")
    if _COMMAND_PREFIX_PATTERN.fullmatch(command_prefix) is None:
        raise ValueError("invalid company profile command_prefix")


def _validate_description_prefix(description_prefix: str) -> None:
    if not isinstance(description_prefix, str):
        raise ValueError("company profile description_prefix must be a string")
    if len(description_prefix) > 160:
        raise ValueError("company profile description_prefix exceeds 160 characters")
    if any(
        character in {"\r", "\n", "\x7f"}
        or unicodedata.category(character) == "Cc"
        for character in description_prefix
    ):
        raise ValueError("company profile description_prefix contains control characters")


def _validate_relative_target(target: str) -> Path:
    if not target:
        raise ValueError("company profile target must not be empty")

    native = Path(target)
    windows = PureWindowsPath(target)
    if (
        native.is_absolute()
        or bool(native.anchor)
        or windows.is_absolute()
        or bool(windows.drive)
        or bool(windows.root)
        or native.name == ".."
        or ".." in native.parts
        or ".." in windows.parts
    ):
        raise ValueError("company profile target must be project-relative")
    return native
