"""Read versioned framework resources from the installed Python package."""

from __future__ import annotations

from contextlib import contextmanager
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Iterator

from sdd.errors import ResourceNotFoundError, UnsafePathError


RESOURCE_PACKAGE = "sdd.resources"
_RESOURCE_KINDS = {
    "command": ("commands", ".md"),
    "commands": ("commands", ".md"),
    "methodology": ("methodology", ".md"),
    "methodologies": ("methodology", ".md"),
    "policy": ("policies", ".md"),
    "policies": ("policies", ".md"),
    "schema": ("schemas", ".json"),
    "schemas": ("schemas", ".json"),
}


def _resource_parts(kind: str, name: str) -> tuple[str, str]:
    key = kind.strip().lower()
    if key not in _RESOURCE_KINDS:
        raise ResourceNotFoundError(
            f"Unknown resource kind: {kind}",
            details={"allowed": sorted(set(_RESOURCE_KINDS))},
        )
    clean_name = name.strip()
    if (
        not clean_name
        or clean_name in {".", ".."}
        or Path(clean_name).name != clean_name
        or "/" in clean_name
        or "\\" in clean_name
    ):
        raise UnsafePathError(f"Unsafe resource name: {name}")
    directory, suffix = _RESOURCE_KINDS[key]
    if not clean_name.endswith(suffix):
        clean_name += suffix
    return directory, clean_name


def resource_file(kind: str, name: str) -> Traversable:
    directory, filename = _resource_parts(kind, name)
    try:
        item = resources.files(RESOURCE_PACKAGE).joinpath(directory, filename)
    except (ModuleNotFoundError, TypeError) as exc:
        raise ResourceNotFoundError(
            "Packaged SDD resources are unavailable",
            details={"package": RESOURCE_PACKAGE},
        ) from exc
    if not item.is_file():
        raise ResourceNotFoundError(
            f"Resource not found: {kind}/{name}",
            details={"kind": kind, "name": name},
        )
    return item


def read_resource(kind: str, name: str) -> str:
    return resource_file(kind, name).read_text(encoding="utf-8")


def list_resources(kind: str) -> list[str]:
    key = kind.strip().lower()
    if key not in _RESOURCE_KINDS:
        raise ResourceNotFoundError(
            f"Unknown resource kind: {kind}",
            details={"allowed": sorted(set(_RESOURCE_KINDS))},
        )
    directory, suffix = _RESOURCE_KINDS[key]
    try:
        folder = resources.files(RESOURCE_PACKAGE).joinpath(directory)
    except (ModuleNotFoundError, TypeError) as exc:
        raise ResourceNotFoundError("Packaged SDD resources are unavailable") from exc
    if not folder.is_dir():
        return []
    return sorted(
        item.name[: -len(suffix)]
        for item in folder.iterdir()
        if item.is_file() and item.name.endswith(suffix)
    )


@contextmanager
def resource_path(kind: str, name: str) -> Iterator[Path]:
    """Materialize a packaged resource as a filesystem path when necessary."""

    with resources.as_file(resource_file(kind, name)) as path:
        yield path


# Naming used by thin agent adapters.
get_resource = read_resource
get_resource_text = read_resource
