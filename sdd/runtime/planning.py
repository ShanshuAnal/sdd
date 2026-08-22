"""System feature selection and deterministic task-DAG scheduling."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from .io import atomic_write_json, read_json, resolve_within


TASK_STATES = {"PENDING", "READY", "RUNNING", "DONE", "FAILED", "BLOCKED"}


def _change_context(project_root: Path | str) -> tuple[Path, Path | None]:
    """Return the immutable baseline root and optional active change scope."""

    candidate = Path(project_root).resolve()
    from .changes import active_change_scope, is_change_scope

    if is_change_scope(candidate):
        return candidate.parents[2], candidate
    return candidate, active_change_scope(candidate)


def _feature_candidates(root: Path, feature_id: str) -> tuple[Path, Path]:
    direct = resolve_within(root, Path(".sdd") / "features" / f"{feature_id}.json")
    nested = resolve_within(root, Path(".sdd") / "features" / feature_id / "feature.json")
    return direct, nested


def _change_feature_candidates(scope: Path, feature_id: str) -> tuple[Path, Path]:
    direct = resolve_within(scope, Path("features") / f"{feature_id}.json")
    nested = resolve_within(scope, Path("features") / feature_id / "feature.json")
    return direct, nested


def feature_path(project_root: Path | str, feature_id: str) -> Path:
    root, scope = _change_context(project_root)
    if not feature_id or any(char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in feature_id.upper()):
        raise ValueError("Invalid feature id")
    if scope is not None:
        direct, nested = _change_feature_candidates(scope, feature_id)
        if direct.exists() or nested.exists():
            return direct if direct.exists() or not nested.exists() else nested
    direct, nested = _feature_candidates(root, feature_id)
    if direct.exists() or not nested.exists():
        return direct
    return nested


def load_feature(project_root: Path | str, feature_id: str) -> dict[str, object]:
    path = feature_path(project_root, feature_id)
    if not path.exists():
        raise FileNotFoundError(f"Feature artifact not found: {feature_id}")
    feature = read_json(path)
    actual_id = feature.get("feature_id", feature.get("id"))
    if actual_id != feature_id:
        raise ValueError(f"Feature id mismatch: requested {feature_id}, artifact contains {actual_id!r}")
    return feature


def save_feature(project_root: Path | str, feature: dict[str, object]) -> Path:
    feature_id = str(feature.get("feature_id", feature.get("id", "")))
    if not feature_id:
        raise ValueError("Feature artifact has no feature_id")
    root, scope = _change_context(project_root)
    if scope is not None:
        direct, nested = _change_feature_candidates(scope, feature_id)
        path = nested if nested.exists() and not direct.exists() else direct
    else:
        path = feature_path(root, feature_id)
    atomic_write_json(path, feature)
    return path


def effective_feature_paths(project_root: Path | str) -> dict[str, Path]:
    """Return baseline features overlaid by change-local feature artifacts."""

    root, scope = _change_context(project_root)
    result: dict[str, Path] = {}
    baseline_dir = root / ".sdd" / "features"
    if baseline_dir.exists():
        for path in sorted(baseline_dir.glob("*.json")):
            result[path.stem] = path
        for path in sorted(baseline_dir.glob("*/feature.json")):
            result[path.parent.name] = path
    if scope is not None:
        local_dir = scope / "features"
        for path in sorted(local_dir.glob("*.json")):
            result[path.stem] = path
        for path in sorted(local_dir.glob("*/feature.json")):
            result[path.parent.name] = path
    return result


def _tasks(feature: dict[str, object]) -> list[dict[str, object]]:
    tasks = feature.get("tasks", [])
    if not isinstance(tasks, list) or not all(isinstance(task, dict) for task in tasks):
        raise ValueError("Feature tasks must be a list of objects")
    return tasks


def task_map(feature: dict[str, object]) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for task in _tasks(feature):
        task_id = str(task.get("id", task.get("task_id", "")))
        if not task_id:
            raise ValueError("Task has no id")
        if task_id in result:
            raise ValueError(f"Duplicate task id: {task_id}")
        result[task_id] = task
    return result


def task_dependencies(task: dict[str, object]) -> list[str]:
    raw = task.get("depends_on", [])
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError("depends_on must be a list of task ids")
    return list(dict.fromkeys(raw))


def assert_valid_dag(feature: dict[str, object]) -> None:
    tasks = task_map(feature)
    for task_id, task in tasks.items():
        for dependency in task_dependencies(task):
            if dependency not in tasks:
                raise ValueError(f"Task {task_id} depends on missing task {dependency}")
            if dependency == task_id:
                raise ValueError(f"Task {task_id} depends on itself")

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(task_id: str) -> None:
        if task_id in visiting:
            raise ValueError(f"Task DAG contains a cycle at {task_id}")
        if task_id in visited:
            return
        visiting.add(task_id)
        for dependency in task_dependencies(tasks[task_id]):
            visit(dependency)
        visiting.remove(task_id)
        visited.add(task_id)

    for task_id in tasks:
        visit(task_id)


def executable_task_ids(feature: dict[str, object]) -> list[str]:
    assert_valid_dag(feature)
    tasks = task_map(feature)
    executable: list[str] = []
    for task_id, task in tasks.items():
        status = str(task.get("status", "PENDING")).upper()
        if status not in TASK_STATES:
            raise ValueError(f"Task {task_id} has invalid status {status}")
        if status not in {"PENDING", "READY"}:
            continue
        dependency_states = [str(tasks[dep].get("status", "PENDING")).upper() for dep in task_dependencies(task)]
        if all(state == "DONE" for state in dependency_states):
            executable.append(task_id)
    return executable


def next_task(project_root: Path | str, feature_id: str) -> dict[str, object] | None:
    feature = load_feature(project_root, feature_id)
    ids = executable_task_ids(feature)
    if not ids:
        return None
    task = task_map(feature)[ids[0]]
    result = dict(task)
    result["id"] = ids[0]
    result["effective_status"] = "READY"
    return result


def synchronize_ready_tasks(project_root: Path | str, feature_id: str) -> dict[str, object]:
    feature = load_feature(project_root, feature_id)
    executable = set(executable_task_ids(feature))
    changed = False
    for task_id, task in task_map(feature).items():
        if task_id in executable and str(task.get("status", "PENDING")).upper() == "PENDING":
            task["status"] = "READY"
            changed = True
    if changed:
        save_feature(project_root, feature)
    return feature


def next_feature(project_root: Path | str) -> dict[str, object] | None:
    root, scope = _change_context(project_root)
    if scope is not None:
        from .changes import effective_change_artifact

        plan = effective_change_artifact(root, "plan", require_local=True)
    else:
        plan_path = root / ".sdd" / "artifacts" / "system-plan.json"
        if not plan_path.exists():
            raise FileNotFoundError("System plan artifact not found")
        plan = read_json(plan_path)
    raw_features = plan.get("features", [])
    if not isinstance(raw_features, list):
        raise ValueError("System plan features must be a list")
    by_id: dict[str, dict[str, object]] = {}
    for raw in raw_features:
        if not isinstance(raw, dict):
            raise ValueError("System plan feature entry must be an object")
        feature_id = str(raw.get("feature_id", raw.get("id", "")))
        if not feature_id or feature_id in by_id:
            raise ValueError("System plan contains missing or duplicate feature id")
        by_id[feature_id] = raw
    for feature_id, feature in by_id.items():
        status = str(feature.get("status", "PENDING")).upper()
        dependencies = feature.get("depends_on", []) or []
        if not isinstance(dependencies, list) or not all(isinstance(item, str) for item in dependencies):
            raise ValueError(f"Feature {feature_id} has invalid depends_on")
        missing = [item for item in dependencies if item not in by_id]
        if missing:
            raise ValueError(f"Feature {feature_id} depends on missing features: {', '.join(missing)}")
        # PLANNED is the canonical system-plan status.  PENDING/READY remain
        # readable for pre-1.0 workspaces, but new artifacts need not use them.
        if status in {"PLANNED", "PENDING", "READY"} and all(
            str(by_id[item].get("status", "PENDING")).upper()
            in {"DONE", "VERIFIED", "CONVERGED"}
            for item in dependencies
        ):
            result = dict(feature)
            result["feature_id"] = feature_id
            result["effective_status"] = "READY"
            return result
    return None


def all_tasks_done(feature: dict[str, object]) -> bool:
    tasks = _tasks(feature)
    return bool(tasks) and all(str(task.get("status", "PENDING")).upper() == "DONE" for task in tasks)


def referenced_ids(items: Iterable[dict[str, object]], key: str) -> set[str]:
    result: set[str] = set()
    for item in items:
        raw = item.get(key, [])
        if isinstance(raw, list):
            result.update(value for value in raw if isinstance(value, str))
    return result
