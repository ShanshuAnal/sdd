"""Project discovery, initialization, build detection, and lock diagnostics."""

from __future__ import annotations

import copy
import json
import os
import re
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sdd.constants import (
    APPROVALS_FILE,
    HARNESS_VERSION,
    LOCK_FILE,
    PROJECT_DIRECTORIES,
    PROJECT_FILE,
    REQUIRED_LOCK,
    SDD_DIRNAME,
    STATE_FILE,
    TRACEABILITY_FILE,
)
from sdd.errors import (
    CorruptJSONError,
    ProjectAlreadyInitializedError,
    ProjectNotFoundError,
    UnsafePathError,
)

from .io import atomic_write_json, read_json, resolve_within, utc_now
from .hashing import sha256_file
from .state import initial_state_document


@dataclass(frozen=True, slots=True)
class ProjectPaths:
    root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", self.root.expanduser().resolve())

    @property
    def sdd(self) -> Path:
        return resolve_within(self.root, SDD_DIRNAME)

    @property
    def project_file(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / PROJECT_FILE)

    @property
    def state_file(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / STATE_FILE)

    @property
    def lock_file(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / LOCK_FILE)

    @property
    def approvals_file(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / APPROVALS_FILE)

    @property
    def traceability_file(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / TRACEABILITY_FILE)

    @property
    def artifacts(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / "artifacts")

    @property
    def features(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / "features")

    @property
    def changes(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / "changes")

    @property
    def evidence(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / "evidence")

    @property
    def runtime(self) -> Path:
        return resolve_within(self.root, Path(SDD_DIRNAME) / "runtime")


def find_project_root(start: str | Path | None = None) -> Path:
    candidate = Path.cwd() if start is None else Path(start).expanduser()
    candidate = candidate.resolve()
    if candidate.is_file():
        candidate = candidate.parent
    for directory in (candidate, *candidate.parents):
        if (directory / SDD_DIRNAME / PROJECT_FILE).is_file():
            workspace = (directory / SDD_DIRNAME).resolve()
            if not workspace.is_relative_to(directory.resolve()):
                raise UnsafePathError(f"SDD workspace escapes project root: {workspace}")
            return directory
    raise ProjectNotFoundError(
        f"No SDD project found from {candidate}",
        details={"start": str(candidate)},
    )


def discover_project(start: str | Path | None = None) -> ProjectPaths:
    return ProjectPaths(find_project_root(start))


def normalize_project_id(name: str) -> str:
    normalized = re.sub(r"[^\w.-]+", "-", name.strip().lower(), flags=re.UNICODE)
    normalized = normalized.strip("-._")
    return normalized or "project"


def _platform_wrapper(unix_name: str, windows_name: str, root: Path) -> str | None:
    if os.name == "nt" and (root / windows_name).is_file():
        return f".\\{windows_name}"
    if (root / unix_name).is_file():
        return f"./{unix_name}"
    if (root / windows_name).is_file():
        return windows_name
    return None


def detect_build_commands(root: str | Path) -> dict[str, list[str]]:
    """Detect conventional build/test entry points without executing them."""

    project_root = Path(root).expanduser().resolve()
    build: list[str] = []
    tests: list[str] = []

    maven_wrapper = _platform_wrapper("mvnw", "mvnw.cmd", project_root)
    if (project_root / "pom.xml").is_file() or maven_wrapper:
        tool = maven_wrapper or "mvn"
        build.append(f"{tool} package")
        tests.append(f"{tool} test")

    gradle_wrapper = _platform_wrapper("gradlew", "gradlew.bat", project_root)
    if gradle_wrapper or any(
        (project_root / name).is_file() for name in ("build.gradle", "build.gradle.kts")
    ):
        tool = gradle_wrapper or "gradle"
        build.append(f"{tool} build")
        tests.append(f"{tool} test")

    python_markers = (
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "pytest.ini",
        "tox.ini",
    )
    if any((project_root / marker).is_file() for marker in python_markers) or any(
        project_root.glob("requirements*.txt")
    ):
        # ``compileall`` is part of Python itself and thus remains runnable in
        # the explicitly offline harness environment.
        build.append("python -m compileall -q .")
        tests.append("python -m unittest discover -s tests")

    package_json = project_root / "package.json"
    if package_json.is_file():
        try:
            package = json.loads(package_json.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            package = {}
        scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
        if isinstance(scripts, dict) and scripts.get("build"):
            build.append("npm run build")
        if isinstance(scripts, dict) and scripts.get("test"):
            tests.append("npm test")

    return {"commands": build, "test_commands": tests}


def expected_lock_document() -> dict[str, Any]:
    return copy.deepcopy(REQUIRED_LOCK)


def init_project(
    root: str | Path = ".",
    *,
    project_name: str | None = None,
    project_id: str | None = None,
) -> ProjectPaths:
    project_root = Path(root).expanduser().resolve()
    project_root.mkdir(parents=True, exist_ok=True)
    paths = ProjectPaths(project_root)
    if paths.sdd.exists():
        raise ProjectAlreadyInitializedError(
            f"Project is already initialized: {paths.sdd}",
            details={"path": str(paths.sdd)},
        )

    # Claim ``.sdd`` first so concurrent initializers cannot both proceed.
    # Every subsequently created path is tracked and removed only when empty,
    # so failures never erase pre-existing project content.
    created_directories: list[Path] = []
    created_files: list[Path] = []

    def create_directory(directory: Path) -> None:
        missing: list[Path] = []
        cursor = directory
        while cursor != project_root and not cursor.exists():
            missing.append(cursor)
            cursor = cursor.parent
        directory.mkdir(parents=True, exist_ok=True)
        created_directories.extend(reversed(missing))

    try:
        paths.sdd.mkdir(parents=False, exist_ok=False)
        created_directories.append(paths.sdd)
        for relative in PROJECT_DIRECTORIES:
            create_directory(resolve_within(project_root, relative))

        now = utc_now()
        name = project_name.strip() if project_name and project_name.strip() else project_root.name
        identifier = project_id.strip() if project_id and project_id.strip() else normalize_project_id(name)
        project_document = {
            "project_name": name,
            "project_id": identifier,
            "created_at": now,
            "harness_version": HARNESS_VERSION,
            "build": detect_build_commands(project_root),
        }
        for destination, value in (
            (paths.project_file, project_document),
            (paths.state_file, initial_state_document(timestamp=now)),
            (paths.lock_file, expected_lock_document()),
            (paths.approvals_file, {}),
            (paths.traceability_file, {"generated_at": None, "nodes": [], "edges": []}),
        ):
            atomic_write_json(destination, value)
            created_files.append(destination)
        return paths
    except Exception:
        for created_file in reversed(created_files):
            created_file.unlink(missing_ok=True)
        for directory in reversed(created_directories):
            try:
                directory.rmdir()
            except OSError:
                # Preserve directories that gained content concurrently.
                continue
        raise


def load_project(project: str | Path | ProjectPaths) -> dict[str, Any]:
    paths = project if isinstance(project, ProjectPaths) else discover_project(project)
    document = read_json(paths.project_file)
    if not isinstance(document, dict):
        raise ProjectNotFoundError(f"Invalid project metadata: {paths.project_file}")
    return document


def _compare_lock(actual: Any, expected: Any, prefix: str = "") -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [{
                "code": "SDD-LOCK-TYPE-MISMATCH",
                "severity": "ERROR",
                "path": prefix or "$",
                "message": "Lock entry must be an object",
                "expected": expected,
                "actual": actual,
            }]
        for key, expected_value in expected.items():
            path = f"{prefix}.{key}" if prefix else key
            if key not in actual:
                issues.append({
                    "code": "SDD-LOCK-MISSING",
                    "severity": "ERROR",
                    "path": path,
                    "message": f"Required lock entry is missing: {path}",
                })
            else:
                issues.extend(_compare_lock(actual[key], expected_value, path))
        return issues
    if actual != expected:
        issues.append({
            "code": "SDD-LOCK-VERSION-MISMATCH",
            "severity": "ERROR",
            "path": prefix,
            "message": f"Lock mismatch at {prefix}: expected {expected!r}, found {actual!r}",
            "expected": expected,
            "actual": actual,
        })
    return issues


def doctor_project(project: str | Path | ProjectPaths = ".") -> dict[str, Any]:
    """Return deterministic lock/version diagnostics for ``sdd doctor``."""

    paths = project if isinstance(project, ProjectPaths) else discover_project(project)
    issues: list[dict[str, Any]] = []
    try:
        metadata = read_json(paths.project_file)
        if not isinstance(metadata, dict):
            raise TypeError("project.json must contain an object")
        if metadata.get("harness_version") != HARNESS_VERSION:
            issues.append({
                "code": "SDD-PROJECT-VERSION-MISMATCH",
                "severity": "ERROR",
                "path": "project.harness_version",
                "message": "Project harness version does not match installed harness",
                "expected": HARNESS_VERSION,
                "actual": metadata.get("harness_version"),
            })
    except (OSError, TypeError, ValueError, CorruptJSONError) as exc:
        issues.append({
            "code": "SDD-PROJECT-METADATA-INVALID",
            "severity": "ERROR",
            "path": str(paths.project_file),
            "message": str(exc),
        })

    try:
        lock = read_json(paths.lock_file)
        issues.extend(_compare_lock(lock, expected_lock_document()))
    except (OSError, CorruptJSONError) as exc:
        issues.append({
            "code": "SDD-LOCK-UNREADABLE",
            "severity": "ERROR",
            "path": str(paths.lock_file),
            "message": str(exc),
        })

    # Task execution may be routed into an active Change Scope.  Doctor must
    # inspect the effective context rather than only the baseline runtime dir.
    from .execution import execution_context_root, execution_lock_path

    execution_context = execution_context_root(paths.root)
    execution_lock = execution_lock_path(paths.root)
    execution_lock_display = execution_lock.relative_to(paths.root).as_posix()
    if execution_lock.exists():
        try:
            active = read_json(execution_lock)
            if not isinstance(active, dict):
                raise TypeError("execution lock must contain an object")
            required = ("project_root", "feature", "task", "started_at", "guard_id")
            for key in required:
                if not active.get(key):
                    issues.append({
                        "code": "SDD-EXECUTION-LOCK-INVALID",
                        "severity": "ERROR",
                        "path": f"{execution_lock_display}#{key}",
                        "message": f"Execution lock is missing {key}",
                    })
            recorded_root = Path(str(active.get("project_root", ""))).resolve()
            if recorded_root != paths.root:
                issues.append({
                    "code": "SDD-EXECUTION-LOCK-CROSS-PROJECT",
                    "severity": "ERROR",
                    "path": f"{execution_lock_display}#project_root",
                    "message": "Execution lock belongs to another project",
                    "actual": str(recorded_root),
                    "expected": str(paths.root),
                })
            started_raw = str(active.get("started_at", ""))
            try:
                started = datetime.fromisoformat(started_raw.replace("Z", "+00:00"))
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                age_hours = (datetime.now(timezone.utc) - started.astimezone(timezone.utc)).total_seconds() / 3600
                if age_hours > 24:
                    issues.append({
                        "code": "SDD-EXECUTION-LOCK-STALE",
                        "severity": "WARNING",
                        "path": f"{execution_lock_display}#started_at",
                        "message": f"Execution lock is stale ({age_hours:.1f} hours old); inspect before aborting",
                    })
            except ValueError:
                issues.append({
                    "code": "SDD-EXECUTION-LOCK-TIMESTAMP",
                    "severity": "ERROR",
                    "path": f"{execution_lock_display}#started_at",
                    "message": "Execution lock has an invalid started_at timestamp",
                })
        except (OSError, TypeError, ValueError, CorruptJSONError) as exc:
            issues.append({
                "code": "SDD-EXECUTION-LOCK-UNREADABLE",
                "severity": "ERROR",
                "path": str(execution_lock),
                "message": str(exc),
            })

    try:
        from .changes import active_change_scope, load_change_state
        from .state import load_state

        change_scope = active_change_scope(paths.root)
        runtime_state = load_change_state(change_scope) if change_scope is not None else load_state(paths.root)
        if execution_lock.exists():
            active = read_json(execution_lock)
            if isinstance(active, dict):
                if runtime_state.get("execution_lock_sha256") != sha256_file(execution_lock):
                    issues.append({
                        "code": "SDD-EXECUTION-LOCK-ANCHOR-MISMATCH",
                        "severity": "ERROR",
                        "path": execution_lock_display,
                        "message": "Execution lock hash does not match the workflow state anchor",
                    })
                if (
                    runtime_state.get("active_feature") != active.get("feature")
                    or runtime_state.get("active_task") != active.get("task")
                    or runtime_state.get("active_execution") != active.get("execution_id")
                ):
                    issues.append({
                        "code": "SDD-EXECUTION-STATE-MISMATCH",
                        "severity": "ERROR",
                        "path": execution_lock_display,
                        "message": "Execution lock ownership does not match active workflow state",
                    })
                guard_id = active.get("guard_id")
                guard_path = resolve_within(
                    execution_context,
                    Path(".sdd") / "guards" / f"{guard_id}.json",
                )
                if (
                    not isinstance(guard_id, str)
                    or not guard_path.is_file()
                    or active.get("guard_sha256") != sha256_file(guard_path)
                ):
                    issues.append({
                        "code": "SDD-EXECUTION-GUARD-MISMATCH",
                        "severity": "ERROR",
                        "path": execution_lock_display,
                        "message": "Execution lock guard anchor is missing or invalid",
                    })
        elif any(
            runtime_state.get(key) is not None
            for key in ("active_execution", "execution_lock_sha256")
        ):
            issues.append({
                "code": "SDD-EXECUTION-ANCHOR-ORPHAN",
                "severity": "ERROR",
                "path": "state.json",
                "message": "Workflow state references an execution lock that does not exist",
            })
    except (OSError, TypeError, ValueError, CorruptJSONError, UnsafePathError) as exc:
        issues.append({
            "code": "SDD-EXECUTION-STATE-UNREADABLE",
            "severity": "ERROR",
            "path": execution_lock_display,
            "message": str(exc),
        })

    return {
        "status": "PASS" if not issues else "FAIL",
        "project_root": str(paths.root),
        "harness_version": HARNESS_VERSION,
        "execution_context": execution_context.relative_to(paths.root).as_posix() or ".",
        "execution_lock": execution_lock_display if execution_lock.exists() else None,
        "issues": issues,
    }


# CLI-friendly aliases.
initialize_project = init_project
doctor = doctor_project
