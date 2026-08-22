"""Small, robust UTF-8 and JSON filesystem primitives."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from sdd.errors import CorruptJSONError, UnsafePathError


_MISSING = object()


def utc_now() -> str:
    """Return an RFC 3339 UTC timestamp with second precision."""

    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def resolve_within(root: str | Path, candidate: str | Path) -> Path:
    """Resolve *candidate* and ensure it cannot escape *root*.

    Existing symlinks are resolved as part of the check.  The target itself is
    allowed not to exist, which is required for safe file creation.
    """

    root_path = Path(root).expanduser().resolve()
    value = Path(candidate).expanduser()
    resolved = (value if value.is_absolute() else root_path / value).resolve()
    if not resolved.is_relative_to(root_path):
        raise UnsafePathError(
            f"Path escapes project root: {candidate}",
            details={"root": str(root_path), "path": str(resolved)},
        )
    return resolved


def read_text(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def atomic_write_text(
    path: str | Path, text: str, encoding: str = "utf-8"
) -> Path:
    """Atomically replace *path* with UTF-8 text.

    The temporary file lives beside the destination so ``os.replace`` remains
    atomic on the same filesystem.  ``newline='\\n'`` avoids platform-specific
    JSON bytes and therefore keeps approval hashes stable across platforms.
    """

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding=encoding, newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        _fsync_directory(destination.parent)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
    return destination


def canonical_json_text(value: Any) -> str:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    )


def canonical_json_bytes(value: Any) -> bytes:
    return canonical_json_text(value).encode("utf-8")


def atomic_write_json(path: str | Path, value: Any) -> Path:
    return atomic_write_text(path, canonical_json_text(value))


def read_json(path: str | Path, *, default: Any = _MISSING) -> Any:
    source = Path(path)
    try:
        raw = source.read_text(encoding="utf-8")
    except FileNotFoundError:
        if default is not _MISSING:
            return copy.deepcopy(default)
        raise
    except UnicodeDecodeError as exc:
        raise CorruptJSONError(
            f"JSON file is not valid UTF-8: {source}",
            details={"path": str(source)},
        ) from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CorruptJSONError(
            f"Invalid UTF-8 JSON in {source}: {exc}",
            details={"path": str(source)},
        ) from exc


def _fsync_directory(directory: Path) -> None:
    """Best-effort directory sync on platforms that support it."""

    if os.name == "nt":
        return
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


# Short aliases useful to callers that treat this module as a JSON store.
write_json = atomic_write_json
write_text = atomic_write_text
ensure_within = resolve_within
