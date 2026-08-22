"""Shared host-adapter primitives independent of workflow rendering."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Final, Mapping

from sdd.errors import UnsafePathError
from sdd.runtime.io import atomic_write_text


BUILTIN_ADAPTER_NAMES: Final[tuple[str, ...]] = (
    "generic",
    "qoder",
    "claude-compatible",
)

_WINDOWS_RESERVED_COMPONENTS: Final[frozenset[str]] = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
)


@dataclass(frozen=True, slots=True)
class RunnerSpec:
    mode: str
    argv: tuple[str, ...]
    display: str


@dataclass(frozen=True, slots=True)
class AdapterInstallResult:
    adapter: str
    target: Path
    runner: RunnerSpec
    installed: tuple[Path, ...]
    invocations: tuple[str, ...]
    command_set: str = "full"

    def to_dict(self) -> dict[str, object]:
        return {
            "adapter": self.adapter,
            "target": str(self.target),
            "runner": {
                "mode": self.runner.mode,
                "argv": list(self.runner.argv),
                "display": self.runner.display,
            },
            "installed": [str(path) for path in self.installed],
            "invocations": list(self.invocations),
            "command_set": self.command_set,
        }


@dataclass(frozen=True, slots=True)
class HostAdapter:
    name: str
    default_target: Path | None
    default_runner: str
    command_names: tuple[str, ...]
    render_files: Callable[[Path, RunnerSpec, str, str], dict[Path, str]]

    def invocation_names(
        self,
        command_prefix: str,
        command_names: tuple[str, ...] | None = None,
    ) -> tuple[str, ...]:
        selected = self.command_names if command_names is None else command_names
        return tuple(f"/{command_prefix}{name}" for name in selected)

    def install(
        self,
        expected: Mapping[Path, str],
        *,
        obsolete: Mapping[Path, str] | None = None,
        overwrite: bool = False,
        containment_root: Path | None = None,
        destination_root: Path | None = None,
    ) -> tuple[Path, ...]:
        return install_text_files(
            expected,
            obsolete=obsolete,
            overwrite=overwrite,
            containment_root=containment_root,
            destination_root=destination_root,
        )


def runner_spec(mode: str, *, python_executable: Path | None = None) -> RunnerSpec:
    """Return one of the deliberately constrained Harness runner forms."""

    if mode == "current-python":
        executable = (python_executable or Path(sys.executable)).resolve()
        argv = (str(executable), "-m", "sdd")
    elif mode == "python-module":
        argv = ("python", "-m", "sdd")
    elif mode == "console-script":
        argv = ("sdd",)
    else:
        raise ValueError(f"unsupported runner: {mode}")

    display = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
    return RunnerSpec(mode=mode, argv=argv, display=display)


def install_text_files(
    expected: Mapping[Path, str],
    *,
    obsolete: Mapping[Path, str] | None = None,
    overwrite: bool = False,
    containment_root: Path | None = None,
    destination_root: Path | None = None,
) -> tuple[Path, ...]:
    """Install UTF-8 files after one complete preflight, or roll them back.

    The transaction protects against ordinary I/O failures.  Containment and
    link checks describe the filesystem observed during preflight; callers do
    not receive a guarantee against another same-privilege process replacing
    paths while installation is in progress.
    """

    ordered_entries = tuple(
        (Path(path), text) for path, text in expected.items()
    )
    entries = tuple(
        sorted(
            ordered_entries,
            key=lambda item: item[0].as_posix(),
        )
    )
    obsolete_entries = tuple(
        sorted(
            (
                (Path(path), text)
                for path, text in (obsolete or {}).items()
            ),
            key=lambda item: item[0].as_posix(),
        )
    )
    originals, obsolete_originals, prunable_directories = _preflight(
        entries,
        obsolete_entries,
        overwrite=overwrite,
        containment_root=containment_root,
        destination_root=destination_root,
    )
    changed = tuple(
        (path, text, originals[path])
        for path, text in entries
        if originals[path] != text.encode("utf-8")
    )
    missing_directories = _missing_parent_directories(
        tuple(path for path, _, _ in changed)
    )
    created_directories: list[Path] = []
    attempted_writes: list[tuple[Path, bytes | None]] = []
    removed_files: list[tuple[Path, bytes]] = []
    removed_directories: list[Path] = []

    try:
        for directory in missing_directories:
            directory.mkdir()
            created_directories.append(directory)
        for path, text, original in changed:
            attempted_writes.append((path, original))
            atomic_write_text(path, text, encoding="utf-8")
        for path, _ in obsolete_entries:
            original = obsolete_originals[path]
            if original is None:
                continue
            path.unlink()
            removed_files.append((path, original))
        for directory in prunable_directories:
            directory.rmdir()
            removed_directories.append(directory)
    except BaseException as write_error:
        rollback_errors = _restore_after_failure(
            attempted_writes=tuple(attempted_writes),
            removed_files=tuple(removed_files),
            removed_directories=tuple(removed_directories),
            created_directories=tuple(reversed(created_directories)),
        )
        if rollback_errors:
            raise BaseExceptionGroup(
                "adapter installation failed and rollback was incomplete",
                [write_error, *rollback_errors],
            ) from write_error
        raise

    return tuple(path for path, _ in ordered_entries)


def _preflight(
    entries: tuple[tuple[Path, str], ...],
    obsolete_entries: tuple[tuple[Path, str], ...],
    *,
    overwrite: bool,
    containment_root: Path | None,
    destination_root: Path | None,
) -> tuple[
    dict[Path, bytes | None],
    dict[Path, bytes | None],
    tuple[Path, ...],
]:
    roots = tuple(
        Path(root).expanduser().resolve()
        for root in (containment_root, destination_root)
        if root is not None
    )
    canonical_destinations: dict[Path, Path] = {}
    original_by_identity: dict[str, Path] = {}
    for path, _ in (*entries, *obsolete_entries):
        _validate_destination_syntax(path)
        canonical = path.expanduser().resolve()
        for root in roots:
            _ensure_contained(root, canonical)
        identity = _destination_identity(canonical)
        if identity in original_by_identity:
            raise ValueError(
                "duplicate adapter destination after resolution: "
                f"{original_by_identity[identity]} and {path}"
            )
        original_by_identity[identity] = path
        canonical_destinations[path] = canonical

    canonical_identities = {
        _destination_identity(path) for path in canonical_destinations.values()
    }
    for path, canonical in canonical_destinations.items():
        if any(
            _destination_identity(parent) in canonical_identities
            for parent in canonical.parents
        ):
            raise IsADirectoryError(
                f"adapter destination collides with child path: {path}"
            )

    originals: dict[Path, bytes | None] = {}
    conflicts: list[Path] = []

    for path, text in entries:
        for parent in path.parents:
            if parent.exists() and not parent.is_dir():
                raise NotADirectoryError(
                    f"adapter destination parent is not a directory: {parent}"
                )
        if path.is_symlink():
            raise IsADirectoryError(
                f"adapter destination is not a regular file: {path}"
            )
        if path.exists() and not path.is_file():
            raise IsADirectoryError(f"adapter destination is not a file: {path}")

        original = path.read_bytes() if path.exists() else None
        originals[path] = original
        if original is not None and original != text.encode("utf-8"):
            conflicts.append(path)

    obsolete_originals: dict[Path, bytes | None] = {}
    modified_obsolete: list[Path] = []
    for path, text in obsolete_entries:
        for parent in path.parents:
            if parent.exists() and not parent.is_dir():
                raise NotADirectoryError(
                    f"obsolete adapter destination parent is not a directory: {parent}"
                )
        if path.is_symlink():
            raise IsADirectoryError(
                f"obsolete adapter destination is not a regular file: {path}"
            )
        if path.exists() and not path.is_file():
            raise IsADirectoryError(
                f"obsolete adapter destination is not a file: {path}"
            )
        original = path.read_bytes() if path.exists() else None
        obsolete_originals[path] = original
        if original is not None and original != text.encode("utf-8"):
            modified_obsolete.append(path)

    conflict_messages: list[str] = []
    if conflicts and not overwrite:
        rendered = ", ".join(str(path) for path in conflicts)
        conflict_messages.append(
            f"refusing to overwrite existing adapter files: {rendered}"
        )
    if modified_obsolete:
        rendered = ", ".join(str(path) for path in modified_obsolete)
        conflict_messages.append(
            f"refusing to remove modified obsolete adapter files: {rendered}"
        )
    if conflict_messages:
        raise FileExistsError("; ".join(conflict_messages))

    return (
        originals,
        obsolete_originals,
        _prunable_obsolete_directories(
            obsolete_entries,
            destination_root=destination_root,
        ),
    )


def _validate_destination_syntax(path: Path) -> None:
    if ".." in path.parts:
        raise UnsafePathError(
            f"adapter destination contains traversal: {path}",
            details={"path": str(path)},
        )
    if os.name != "nt":
        return

    components = path.parts[1:] if path.anchor else path.parts
    for component in components:
        if component.endswith((" ", ".")):
            raise ValueError(
                "ambiguous Windows adapter destination component: "
                f"{component!r}"
            )
        if ":" in component:
            raise ValueError(
                "Windows alternate data streams are not valid adapter "
                f"destinations: {component!r}"
            )
        device_name = component.split(".", 1)[0].upper()
        numbered_device = (
            len(device_name) == 4
            and device_name[:3] in {"COM", "LPT"}
            and device_name[3] in "123456789¹²³"
        )
        if device_name in _WINDOWS_RESERVED_COMPONENTS or numbered_device:
            raise ValueError(
                f"Windows reserved device is not a valid adapter destination: {component!r}"
            )


def _destination_identity(path: Path) -> str:
    rendered = str(path)
    return os.path.normcase(rendered) if os.name == "nt" else rendered


def _ensure_contained(root: Path, candidate: Path) -> None:
    resolved = candidate.expanduser().resolve()
    if not resolved.is_relative_to(root):
        raise UnsafePathError(
            f"Path escapes adapter containment root: {candidate}",
            details={"root": str(root), "path": str(resolved)},
        )


def _missing_parent_directories(paths: tuple[Path, ...]) -> tuple[Path, ...]:
    missing: set[Path] = set()
    for path in paths:
        parent = path.parent
        while not parent.exists():
            missing.add(parent)
            parent = parent.parent
    return tuple(
        sorted(
            missing,
            key=lambda path: (len(path.parts), path.as_posix()),
        )
    )


def _prunable_obsolete_directories(
    obsolete_entries: tuple[tuple[Path, str], ...],
    *,
    destination_root: Path | None,
) -> tuple[Path, ...]:
    if destination_root is None:
        return ()

    root = Path(destination_root).expanduser().resolve()
    obsolete_identities = {
        _destination_identity(path.expanduser().resolve())
        for path, _ in obsolete_entries
    }
    directories: set[Path] = set()
    for path, _ in obsolete_entries:
        parent = path.parent
        if not parent.exists() or not parent.is_dir():
            continue
        resolved_parent = parent.expanduser().resolve()
        if resolved_parent == root or not resolved_parent.is_relative_to(root):
            continue
        children = tuple(parent.iterdir())
        if all(
            _destination_identity(child.expanduser().resolve())
            in obsolete_identities
            for child in children
        ):
            directories.add(parent)
    return tuple(
        sorted(
            directories,
            key=lambda path: (len(path.parts), path.as_posix()),
            reverse=True,
        )
    )


def _restore_after_failure(
    *,
    attempted_writes: tuple[tuple[Path, bytes | None], ...],
    removed_files: tuple[tuple[Path, bytes], ...],
    removed_directories: tuple[Path, ...],
    created_directories: tuple[Path, ...],
) -> tuple[BaseException, ...]:
    errors: list[BaseException] = []
    for directory in reversed(removed_directories):
        try:
            directory.mkdir()
        except BaseException as error:
            errors.append(error)
    for path, original in reversed(removed_files):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(original)
        except BaseException as error:
            errors.append(error)
    for path, original in reversed(attempted_writes):
        try:
            if original is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(original)
        except BaseException as error:
            errors.append(error)
    for directory in created_directories:
        try:
            directory.rmdir()
        except BaseException as error:
            errors.append(error)
    return tuple(errors)
