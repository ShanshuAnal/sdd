"""Repository snapshots and write-scope enforcement without a Git dependency."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Iterable
from uuid import uuid4

from .hashing import sha256_file
from .io import atomic_write_json, read_json, resolve_within


EXCLUDED_DIRECTORY_NAMES = {
    ".git",
    "target",
    "build",
    "dist",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".tox",
    ".venv",
    "venv",
}

CONTROL_WRITE_PATTERNS = (
    ".sdd/evidence/**",
    ".sdd/guards/**",
    ".sdd/runtime/**",
    ".sdd/state.json",
    ".sdd/features/*.json",
)

PROTECTED_PATTERNS = (
    ".sdd/artifacts/**",
    ".sdd/approvals.json",
    ".sdd/project.json",
    ".sdd/lock.json",
)


@dataclass(frozen=True)
class GuardDiff:
    created: list[str]
    modified: list[str]
    deleted: list[str]

    @property
    def changed(self) -> list[str]:
        return sorted(set(self.created + self.modified + self.deleted))

    def to_dict(self) -> dict[str, list[str]]:
        return asdict(self)


@dataclass(frozen=True)
class GuardResult:
    status: str
    diff: GuardDiff
    violations: list[dict[str, str]]

    @property
    def ok(self) -> bool:
        return self.status == "PASS"

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "diff": self.diff.to_dict(),
            "violations": self.violations,
        }


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _is_excluded(relative: str) -> bool:
    parts = Path(relative).parts
    if any(part in EXCLUDED_DIRECTORY_NAMES for part in parts[:-1]):
        return True
    return len(parts) >= 2 and parts[0] == ".sdd" and parts[1] == "runtime"


def snapshot_project(project_root: Path | str) -> dict[str, str]:
    """Return stable SHA-256 digests for relevant files below *project_root*."""

    root = Path(project_root).resolve()
    snapshot: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = _relative(path, root)
        if _is_excluded(relative):
            continue
        if not path.resolve().is_relative_to(root):
            snapshot[relative] = "UNSAFE-LINK-OUTSIDE-PROJECT"
            continue
        try:
            snapshot[relative] = sha256_file(path)
        except (FileNotFoundError, PermissionError, OSError):
            # A concurrently replaced build output should not make a snapshot unsafe.
            continue
    return snapshot


def diff_snapshots(before: dict[str, str], after: dict[str, str]) -> GuardDiff:
    before_keys = set(before)
    after_keys = set(after)
    return GuardDiff(
        created=sorted(after_keys - before_keys),
        modified=sorted(path for path in before_keys & after_keys if before[path] != after[path]),
        deleted=sorted(before_keys - after_keys),
    )


def _matches(path: str, patterns: Iterable[str]) -> bool:
    for raw_pattern in patterns:
        pattern = str(raw_pattern).replace("\\", "/").strip()
        if not pattern:
            continue
        if pattern.endswith("/"):
            pattern += "**"
        if pattern.endswith("/**"):
            prefix = pattern[:-3].rstrip("/")
            if path == prefix or path.startswith(prefix + "/"):
                return True
        if fnmatch(path, pattern):
            return True
        # A plain directory path is treated as a subtree, while a plain file is exact.
        if not any(char in pattern for char in "*?[") and path.startswith(pattern.rstrip("/") + "/"):
            return True
    return False


def begin_guard(
    project_root: Path | str,
    *,
    feature: str | None = None,
    task: str | None = None,
    allowed_paths: Iterable[str] = (),
) -> dict[str, object]:
    root = Path(project_root).resolve()
    guard_id = f"GUARD-{uuid4().hex[:12].upper()}"
    payload: dict[str, object] = {
        "guard_id": guard_id,
        "project_root": str(root),
        "feature": feature,
        "task": task,
        "allowed_paths": list(allowed_paths),
        "snapshot": snapshot_project(root),
    }
    unsafe = [path for path, digest in payload["snapshot"].items() if digest == "UNSAFE-LINK-OUTSIDE-PROJECT"]
    if unsafe:
        raise ValueError(f"Project contains links outside its root: {', '.join(unsafe[:10])}")
    target = resolve_within(root, Path(".sdd") / "guards" / f"{guard_id}.json")
    atomic_write_json(target, payload)
    payload["snapshot_file"] = str(target)
    return payload


def _load_guard(project_root: Path, guard: str | Path | dict[str, object]) -> tuple[dict[str, object], Path | None]:
    if isinstance(guard, dict):
        return guard, None
    candidate = Path(guard)
    if not candidate.suffix:
        candidate = project_root / ".sdd" / "guards" / f"{candidate.name}.json"
    elif not candidate.is_absolute():
        candidate = project_root / candidate
    resolved = candidate.resolve()
    guards_root = resolve_within(project_root, ".sdd/guards")
    if resolved != guards_root and guards_root not in resolved.parents:
        raise ValueError("Guard path escapes .sdd/guards")
    return read_json(resolved), resolved


def check_guard(
    project_root: Path | str,
    guard: str | Path | dict[str, object],
    *,
    allowed_paths: Iterable[str] | None = None,
) -> GuardResult:
    root = Path(project_root).resolve()
    payload, _ = _load_guard(root, guard)
    recorded_root = Path(str(payload.get("project_root", ""))).resolve()
    if recorded_root != root:
        raise ValueError("Guard belongs to another project")
    before = payload.get("snapshot")
    if not isinstance(before, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in before.items()):
        raise ValueError("Invalid guard snapshot")
    diff = diff_snapshots(before, snapshot_project(root))
    effective_allowed = list(allowed_paths if allowed_paths is not None else payload.get("allowed_paths", []))
    violations: list[dict[str, str]] = []
    for changed in diff.changed:
        if _matches(changed, PROTECTED_PATTERNS):
            violations.append(
                {"code": "SDD-GUARD-PROTECTED", "path": changed, "message": "protected SDD baseline changed"}
            )
        elif _matches(changed, CONTROL_WRITE_PATTERNS):
            continue
        elif not _matches(changed, effective_allowed):
            violations.append(
                {"code": "SDD-GUARD-SCOPE", "path": changed, "message": "path is outside task allowed_paths"}
            )
    return GuardResult(status="PASS" if not violations else "FAIL", diff=diff, violations=violations)


def end_guard(project_root: Path | str, guard: str | Path, *, require_pass: bool = True) -> GuardResult:
    root = Path(project_root).resolve()
    payload, path = _load_guard(root, guard)
    result = check_guard(root, payload)
    if require_pass and not result.ok:
        return result
    if path is not None and path.exists():
        path.unlink()
    return result
