"""Single-task execution lock and completion gates."""

from __future__ import annotations

import copy
import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from .approvals import assert_approval_valid, check_approved_drift
from .evidence import load_evidence
from .guard import begin_guard, check_guard, end_guard
from .hashing import sha256_file
from .io import atomic_write_json, canonical_json_bytes, read_json, resolve_within
from .planning import load_feature, next_task, save_feature, task_dependencies, task_map


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _project_root(project_root: Path | str) -> Path:
    candidate = Path(project_root).resolve()
    from .changes import is_change_scope

    return candidate.parents[2] if is_change_scope(candidate) else candidate


def execution_context_root(project_root: Path | str) -> Path:
    """Return the task/evidence/guard root for the active workflow scope."""

    candidate = Path(project_root).resolve()
    from .changes import active_change_scope, is_change_scope

    if is_change_scope(candidate):
        return candidate
    return active_change_scope(candidate) or candidate


def execution_lock_path(project_root: Path | str) -> Path:
    context = execution_context_root(project_root)
    return resolve_within(context, ".sdd/runtime/execution-lock.json")


def inspect_execution_lock(project_root: Path | str) -> dict[str, object] | None:
    path = execution_lock_path(project_root)
    return read_json(path) if path.exists() else None


def assert_execution_lock_integrity(project_root: Path | str) -> dict[str, object]:
    """Return the active lock only when every independent runtime anchor agrees."""

    root = _project_root(project_root)
    context = execution_context_root(project_root)
    lock_path = execution_lock_path(root)
    if not lock_path.exists():
        raise RuntimeError("Execution is blocked: no active execution lock")
    lock = read_json(lock_path)

    from .changes import active_change_scope, load_change_state
    from .state import load_state

    scope = active_change_scope(root)
    runtime_state = load_change_state(scope) if scope is not None else load_state(root)
    if runtime_state.get("execution_lock_sha256") != sha256_file(lock_path):
        raise RuntimeError("Execution is blocked: execution lock changed after task start")
    if lock.get("state_contract_sha256") != _state_contract_digest(runtime_state):
        raise RuntimeError("Execution is blocked: runtime state anchor changed")
    if (
        runtime_state.get("active_execution") != lock.get("execution_id")
        or runtime_state.get("active_feature") != lock.get("feature")
        or runtime_state.get("active_task") != lock.get("task")
    ):
        raise RuntimeError("Execution is blocked: lock ownership does not match runtime state")

    feature_id = str(lock.get("feature", ""))
    task_id = str(lock.get("task", ""))
    feature = load_feature(root, feature_id)
    tasks = task_map(feature)
    task = tasks.get(task_id)
    locked_task = lock.get("task_contract")
    if (
        task is None
        or not isinstance(locked_task, dict)
        or lock.get("feature_contract_sha256") != _feature_execution_digest(feature)
        or lock.get("task_contract_sha256") != _contract_digest(locked_task)
        or _contract_digest(task) != _contract_digest(locked_task)
        or lock.get("allowed_paths") != locked_task.get("allowed_paths", [])
    ):
        raise RuntimeError("Execution is blocked: feature/task contract changed after task start")

    guard_id = str(lock.get("guard_id", ""))
    guard_path = resolve_within(context, Path(".sdd") / "guards" / f"{guard_id}.json")
    if not guard_path.exists() or lock.get("guard_sha256") != sha256_file(guard_path):
        raise RuntimeError("Execution is blocked: guard snapshot changed after task start")
    guard = read_json(guard_path)
    if (
        guard.get("project_root") != str(context)
        or guard.get("feature") != feature_id
        or guard.get("task") != task_id
        or guard.get("allowed_paths") != lock.get("guard_allowed_paths")
    ):
        raise RuntimeError("Execution is blocked: guard contract does not match execution lock")
    return lock


def record_evidence_anchor(
    project_root: Path | str,
    evidence_path: Path,
    stdout_path: Path,
    stderr_path: Path,
    payload: dict[str, object],
) -> dict[str, object]:
    """Bind evidence and its complete logs to the active execution lock."""

    root = _project_root(project_root)
    context = execution_context_root(project_root)
    lock_path = execution_lock_path(root)
    if not lock_path.exists():
        raise RuntimeError("Evidence is blocked: execution lock disappeared")
    lock = assert_execution_lock_integrity(project_root)
    if (
        payload.get("execution_id") != lock.get("execution_id")
        or payload.get("feature_id") != lock.get("feature")
        or payload.get("task_id") != lock.get("task")
    ):
        raise RuntimeError("Evidence is blocked: execution lock changed while command was running")
    original_lock = copy.deepcopy(lock)

    evidence_id = str(payload.get("evidence_id", ""))
    if not evidence_id:
        raise ValueError("Evidence record has no stable id")
    record = {
        "evidence_id": evidence_id,
        "record": evidence_path.resolve().relative_to(context).as_posix(),
        "record_sha256": sha256_file(evidence_path),
        "stdout_log": stdout_path.resolve().relative_to(context).as_posix(),
        "stdout_sha256": sha256_file(stdout_path),
        "stderr_log": stderr_path.resolve().relative_to(context).as_posix(),
        "stderr_sha256": sha256_file(stderr_path),
    }
    raw_records = lock.get("evidence_records", [])
    records = list(raw_records) if isinstance(raw_records, list) else []
    records = [item for item in records if not isinstance(item, dict) or item.get("evidence_id") != evidence_id]
    records.append(record)
    lock["evidence_records"] = records

    from .changes import active_change_scope, load_change_state, save_change_state
    from .state import load_state, save_state

    scope = active_change_scope(root)
    runtime_state = load_change_state(scope) if scope is not None else load_state(root)
    if runtime_state.get("execution_lock_sha256") != sha256_file(lock_path):
        raise RuntimeError("Evidence is blocked: execution lock changed while command was running")
    if lock.get("state_contract_sha256") != _state_contract_digest(runtime_state):
        raise RuntimeError("Evidence is blocked: runtime state anchor changed")
    atomic_write_json(lock_path, lock)
    try:
        runtime_state["execution_lock_sha256"] = sha256_file(lock_path)
        if scope is not None:
            save_change_state(scope, runtime_state)
        else:
            save_state(root, runtime_state)
    except Exception:
        atomic_write_json(lock_path, original_lock)
        raise
    return record


_MUTABLE_TASK_FIELDS = {
    "status",
    "started_at",
    "completed_at",
    "aborted_at",
    "evidence_ids",
    "effective_status",
}


def _contract_value(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _contract_value(child)
            for key, child in value.items()
            if key not in _MUTABLE_TASK_FIELDS
        }
    if isinstance(value, list):
        return [_contract_value(child) for child in value]
    return copy.deepcopy(value)


def _contract_digest(value: object) -> str:
    return hashlib.sha256(canonical_json_bytes(_contract_value(value))).hexdigest()


def _feature_execution_digest(feature: object) -> str:
    """Anchor the complete post-start feature, including every task state.

    ``_contract_digest`` deliberately ignores lifecycle fields for the active
    task contract.  It must not be used for the containing Feature: doing so
    would also ignore the status of every *other* task and let a running task
    mark siblings DONE without invalidating the execution lock.
    """

    return hashlib.sha256(canonical_json_bytes(feature)).hexdigest()


def _state_contract_digest(value: dict[str, object]) -> str:
    contract = copy.deepcopy(value)
    # This field points back to the execution lock, whose own payload contains
    # this digest.  Excluding only that circular anchor keeps every other state
    # field immutable for the duration of the task.
    contract.pop("execution_lock_sha256", None)
    # Change-scope persistence refreshes this timestamp on every controlled
    # save, including evidence anchoring.
    contract.pop("updated_at", None)
    return hashlib.sha256(canonical_json_bytes(contract)).hexdigest()


def _update_runtime_state(
    root: Path,
    target: str,
    feature: str | None,
    task: str | None,
    *,
    execution_id: str | None = None,
    execution_lock_sha256: str | None = None,
) -> None:
    from .changes import active_change_scope, load_change_state, save_change_state, transition_change_state
    from .state import load_state, save_state, transition_state

    scope = active_change_scope(root)
    state = load_change_state(scope) if scope is not None else load_state(root)
    current = str(state.get("state", ""))
    if current != target:
        if scope is not None:
            state = transition_change_state(
                scope,
                target,
                reason=f"task execution {feature or ''} {task or ''}".strip(),
            )
        else:
            state = transition_state(root, target, reason=f"task execution {feature or ''} {task or ''}".strip())
    state["active_feature"] = feature
    state["active_task"] = task
    state["active_execution"] = execution_id
    state["execution_lock_sha256"] = execution_lock_sha256
    if scope is not None:
        save_change_state(scope, state)
    else:
        save_state(root, state)


def start_task(project_root: Path | str, feature_id: str, task_id: str | None = None) -> dict[str, object]:
    root = _project_root(project_root)
    from .changes import active_change_scope, assert_change_stage_valid, load_change_state
    from .state import current_state

    scope = active_change_scope(root)
    state = str(load_change_state(scope)["state"]) if scope is not None else current_state(root).value
    allowed_states = {"PLANNED", "IMPLEMENTING"} if scope is not None else {"PLANNED", "IMPLEMENTING", "VERIFIED"}
    if state not in allowed_states:
        raise RuntimeError(f"Task execution is blocked in workflow state {state}")
    for stage in ("model", "spec", "design"):
        assert_approval_valid(root, stage)
        if scope is not None:
            assert_change_stage_valid(root, stage)
    context = execution_context_root(root)
    lock_path = execution_lock_path(root)
    if lock_path.exists():
        lock = read_json(lock_path)
        raise RuntimeError(
            f"Execution lock is active for {lock.get('feature')} / {lock.get('task')}; abort or complete it first"
        )
    drift = check_approved_drift(root)
    if drift:
        names = ", ".join(sorted(drift)) if isinstance(drift, dict) else str(drift)
        raise RuntimeError(f"APPROVED ARTIFACT DRIFT: {names}")
    from .validation import validate_artifact

    for artifact_kind, artifact_id in (("plan", None), ("feature", feature_id)):
        validation = validate_artifact(root, artifact_kind, artifact_id)
        if not validation.ok:
            details = "; ".join(issue.message for issue in validation.issues[:5])
            suffix = f": {details}" if details else ""
            raise RuntimeError(
                f"Task execution is blocked: current {artifact_kind} validation is "
                f"{validation.status.value}{suffix}"
            )
    selected = next_task(root, feature_id)
    if selected is None:
        raise RuntimeError(f"No executable task for {feature_id}")
    selected_id = str(selected["id"])
    if task_id is not None and task_id != selected_id:
        raise RuntimeError(f"Exactly the next executable task must be started: {selected_id}")

    feature = load_feature(root, feature_id)
    task = task_map(feature)[selected_id]
    started_at = _utc_now()
    # The lock anchors the exact controlled RUNNING state.  From this point
    # until completion/abort, no field in this Feature—including sibling task
    # status—may change outside Harness state transitions.
    task["status"] = "RUNNING"
    task["started_at"] = started_at
    feature_contract_sha256 = _feature_execution_digest(feature)
    task_contract = _contract_value(task)
    allowed_paths = task.get("allowed_paths", [])
    if not isinstance(allowed_paths, list) or not all(isinstance(item, str) for item in allowed_paths):
        raise ValueError(f"Task {selected_id} has invalid allowed_paths")
    if any(
        not item.strip()
        or ".." in PurePosixPath(item.replace("\\", "/")).parts
        or item.startswith(("/", "\\"))
        or re.match(r"^[A-Za-z]:", item) is not None
        for item in allowed_paths
    ):
        raise ValueError(f"Task {selected_id} allowed_paths must be project-relative and cannot contain '..'")
    guard_allowed_paths = list(
        dict.fromkeys([*allowed_paths, "features/**", "state.json", "change.json"])
    )
    guard = begin_guard(context, feature=feature_id, task=selected_id, allowed_paths=guard_allowed_paths)
    project_file = root / ".sdd" / "project.json"
    lock: dict[str, object] = {
        "execution_id": f"EXEC-{uuid4().hex.upper()}",
        "project_root": str(root),
        "context_root": str(context),
        "change_id": scope.name if scope is not None else None,
        "project_fingerprint": sha256_file(project_file),
        "feature": feature_id,
        "task": selected_id,
        "started_at": started_at,
        "baseline_snapshot": guard["snapshot_file"],
        "guard_id": guard["guard_id"],
        "guard_sha256": sha256_file(Path(str(guard["snapshot_file"]))),
        "allowed_paths": allowed_paths,
        "guard_allowed_paths": guard_allowed_paths,
        "feature_contract_sha256": feature_contract_sha256,
        "task_contract": task_contract,
        "task_contract_sha256": _contract_digest(task_contract),
    }
    atomic_write_json(lock_path, lock)
    lock_sha256 = sha256_file(lock_path)
    save_feature(root, feature)
    _update_runtime_state(
        root,
        "IMPLEMENTING",
        feature_id,
        selected_id,
        execution_id=str(lock["execution_id"]),
        execution_lock_sha256=lock_sha256,
    )
    from .changes import load_change_state, save_change_state
    from .state import load_state, save_state

    runtime_state = load_change_state(scope) if scope is not None else load_state(root)
    lock["state_contract_sha256"] = _state_contract_digest(runtime_state)
    atomic_write_json(lock_path, lock)
    final_lock_sha256 = sha256_file(lock_path)
    runtime_state["execution_lock_sha256"] = final_lock_sha256
    if scope is not None:
        save_change_state(scope, runtime_state)
    else:
        save_state(root, runtime_state)
    return lock


def _required_evidence(task: dict[str, object]) -> tuple[list[str], list[str]]:
    verification = task.get("verification", {})
    task_acceptance = task.get("acceptance_criteria_ids", [])
    acceptance = list(task_acceptance) if isinstance(task_acceptance, list) else []
    # Build and test evidence are invariant completion gates.  A feature may
    # add stricter checks, but it cannot weaken the Harness contract.
    required = ["build", "test"]
    if isinstance(verification, dict):
        raw_required = verification.get("required_kinds", verification.get("required_evidence"))
        if raw_required is not None:
            if not isinstance(raw_required, list) or not all(isinstance(item, str) for item in raw_required):
                raise ValueError("verification.required_kinds must be a list")
            required = list(dict.fromkeys([*required, *raw_required]))
        raw_acceptance = verification.get("acceptance_criteria_ids")
        if raw_acceptance is not None:
            if not isinstance(raw_acceptance, list) or not all(isinstance(item, str) for item in raw_acceptance):
                raise ValueError("verification.acceptance_criteria_ids must be a list")
            acceptance = list(dict.fromkeys([*acceptance, *raw_acceptance]))
    return list(dict.fromkeys(required)), list(dict.fromkeys(acceptance))


def completion_check(project_root: Path | str, feature_id: str, task_id: str) -> dict[str, object]:
    root = _project_root(project_root)
    context = execution_context_root(root)
    lock = inspect_execution_lock(root)
    violations: list[dict[str, str]] = []
    if lock is None:
        violations.append({"code": "SDD-TASK-NO-LOCK", "message": "No execution lock is active"})
        return {"status": "BLOCKED", "violations": violations}
    if Path(str(lock.get("project_root", ""))).resolve() != root:
        violations.append({"code": "SDD-TASK-CROSS-PROJECT", "message": "Execution lock belongs to another project"})
    if lock.get("feature") != feature_id or lock.get("task") != task_id:
        violations.append({"code": "SDD-TASK-WRONG-LOCK", "message": "Execution lock belongs to another task"})
    project_file = root / ".sdd" / "project.json"
    if lock.get("project_fingerprint") != sha256_file(project_file):
        violations.append({"code": "SDD-TASK-PROJECT-MISMATCH", "message": "Project fingerprint changed or lock is foreign"})

    from .changes import active_change_scope, load_change_state
    from .state import load_state

    scope = active_change_scope(root)
    runtime_state = load_change_state(scope) if scope is not None else load_state(root)
    if runtime_state.get("active_execution") != lock.get("execution_id"):
        violations.append({"code": "SDD-TASK-ANCHOR-MISMATCH", "message": "Execution id does not match runtime state anchor"})
    if lock.get("state_contract_sha256") != _state_contract_digest(runtime_state):
        violations.append({"code": "SDD-TASK-STATE-TAMPERED", "message": "Runtime state changed outside Harness task controls"})
    expected_lock_sha = runtime_state.get("execution_lock_sha256")
    actual_lock_sha = sha256_file(execution_lock_path(root))
    if expected_lock_sha != actual_lock_sha:
        violations.append({"code": "SDD-TASK-LOCK-TAMPERED", "message": "Execution lock changed after task start"})

    feature = load_feature(root, feature_id)
    tasks = task_map(feature)
    if task_id not in tasks:
        violations.append({"code": "SDD-TASK-MISSING", "message": "Task does not exist in feature"})
        return {"status": "BLOCKED", "violations": violations}
    task = tasks[task_id]
    if lock.get("feature_contract_sha256") != _feature_execution_digest(feature):
        violations.append({"code": "SDD-TASK-CONTRACT-DRIFT", "message": "Feature/task execution contract changed after task start"})
    task_contract = lock.get("task_contract")
    if not isinstance(task_contract, dict) or lock.get("task_contract_sha256") != _contract_digest(task_contract):
        violations.append({"code": "SDD-TASK-CONTRACT-ANCHOR", "message": "Execution task contract anchor is invalid"})
    if str(task.get("status", "")).upper() != "RUNNING":
        violations.append({"code": "SDD-TASK-NOT-RUNNING", "message": "Task status must be RUNNING"})
    for dependency in task_dependencies(task):
        if str(tasks[dependency].get("status", "PENDING")).upper() != "DONE":
            violations.append({"code": "SDD-TASK-DEPENDENCY", "message": f"Dependency {dependency} is not DONE"})

    guard_id = str(lock.get("guard_id", ""))
    guard_path = resolve_within(context, Path(".sdd") / "guards" / f"{guard_id}.json")
    if not guard_path.exists() or lock.get("guard_sha256") != sha256_file(guard_path):
        violations.append({"code": "SDD-GUARD-TAMPERED", "message": "Guard snapshot changed after task start"})
    guard_payload = read_json(guard_path) if guard_path.exists() else {}
    if (
        guard_payload.get("feature") != feature_id
        or guard_payload.get("task") != task_id
        or guard_payload.get("allowed_paths") != lock.get("guard_allowed_paths", lock.get("allowed_paths"))
        or (
            isinstance(task_contract, dict)
            and lock.get("allowed_paths") != task_contract.get("allowed_paths", [])
        )
    ):
        violations.append({"code": "SDD-GUARD-CONTRACT", "message": "Guard scope does not match execution lock"})
    guard_result = check_guard(context, guard_id)
    for item in guard_result.violations:
        violations.append({"code": item["code"], "message": f"{item['path']}: {item['message']}"})
    drift = check_approved_drift(root)
    if drift:
        violations.append({"code": "SDD-APPROVAL-DRIFT", "message": f"Approved artifacts drifted: {drift}"})

    evidence = [
        item
        for item in load_evidence(context, feature=feature_id, task=task_id)
        if item.get("execution_id") == lock.get("execution_id")
        and item.get("guard_id") == guard_id
    ]
    anchored_records = {
        str(item.get("evidence_id")): item
        for item in lock.get("evidence_records", [])
        if isinstance(item, dict) and item.get("evidence_id")
    } if isinstance(lock.get("evidence_records", []), list) else {}
    verified_evidence: list[dict[str, object]] = []
    for item in evidence:
        evidence_id = str(item.get("evidence_id", ""))
        anchor = anchored_records.get(evidence_id)
        if anchor is None:
            violations.append({"code": "SDD-EVIDENCE-UNANCHORED", "message": f"Evidence {evidence_id} was not produced by the active runner"})
            continue
        try:
            record_path = resolve_within(context, str(anchor.get("record", "")))
            stdout_path = resolve_within(context, str(anchor.get("stdout_log", "")))
            stderr_path = resolve_within(context, str(anchor.get("stderr_log", "")))
            hashes_match = (
                record_path.exists()
                and stdout_path.exists()
                and stderr_path.exists()
                and sha256_file(record_path) == anchor.get("record_sha256")
                and sha256_file(stdout_path) == anchor.get("stdout_sha256")
                and sha256_file(stderr_path) == anchor.get("stderr_sha256")
            )
        except (OSError, ValueError):
            hashes_match = False
        if not hashes_match:
            violations.append({"code": "SDD-EVIDENCE-TAMPERED", "message": f"Evidence {evidence_id} or its logs changed after execution"})
            continue
        verified_evidence.append(item)
    evidence = verified_evidence
    required_kinds, required_acceptance = _required_evidence(task_contract if isinstance(task_contract, dict) else task)
    for kind in required_kinds:
        matches = [item for item in evidence if item.get("kind") == kind]
        if not matches:
            violations.append({"code": "SDD-EVIDENCE-MISSING", "message": f"Missing required {kind} evidence"})
        elif not any(item.get("exit_code") == 0 and item.get("status") == "PASS" for item in matches):
            violations.append({"code": "SDD-EVIDENCE-FAILED", "message": f"Required {kind} evidence did not pass"})
    passed_acceptance: set[str] = set()
    for item in evidence:
        if item.get("kind") == "acceptance" and item.get("exit_code") == 0:
            raw = item.get("acceptance_criteria_ids", [])
            if isinstance(raw, list):
                passed_acceptance.update(value for value in raw if isinstance(value, str))
    for acceptance_id in required_acceptance:
        if acceptance_id not in passed_acceptance:
            violations.append(
                {"code": "SDD-AC-EVIDENCE-MISSING", "message": f"Missing passing evidence for {acceptance_id}"}
            )
    return {
        "status": "PASS" if not violations else "BLOCKED",
        "violations": violations,
        "guard": guard_result.to_dict(),
        "evidence_ids": [item.get("evidence_id") for item in evidence],
    }


def complete_task(project_root: Path | str, feature_id: str, task_id: str) -> dict[str, object]:
    root = _project_root(project_root)
    context = execution_context_root(root)
    result = completion_check(root, feature_id, task_id)
    if result["status"] != "PASS":
        reasons = "; ".join(item["message"] for item in result["violations"])
        raise RuntimeError(f"Task completion blocked: {reasons}")
    lock = assert_execution_lock_integrity(root)
    feature = load_feature(root, feature_id)
    task = task_map(feature)[task_id]
    completed_at = _utc_now()
    evidence_ids = [
        item for item in result["evidence_ids"] if isinstance(item, str)
    ]
    anchors_by_id = {
        str(item.get("evidence_id")): item
        for item in lock.get("evidence_records", [])
        if isinstance(item, dict) and isinstance(item.get("evidence_id"), str)
    } if isinstance(lock.get("evidence_records", []), list) else {}
    evidence_records = [anchors_by_id[item] for item in evidence_ids if item in anchors_by_id]
    if len(evidence_records) != len(evidence_ids):
        raise RuntimeError("Task completion blocked: accepted Evidence has no durable lock anchor")
    execution_id = str(lock.get("execution_id", ""))
    receipt_relative = Path(".sdd") / "runtime" / "executions" / f"{execution_id}.json"
    receipt_path = resolve_within(context, receipt_relative)
    receipt: dict[str, object] = {
        "receipt_id": f"RECEIPT-{execution_id}",
        "execution_id": execution_id,
        "feature_id": feature_id,
        "task_id": task_id,
        "guard_id": lock.get("guard_id"),
        "task_contract_sha256": lock.get("task_contract_sha256"),
        "feature_contract_sha256": lock.get("feature_contract_sha256"),
        "started_at": lock.get("started_at"),
        "completed_at": completed_at,
        "status": "PASS",
        "evidence_ids": evidence_ids,
        "evidence_records": evidence_records,
        "guard": result.get("guard"),
    }
    atomic_write_json(receipt_path, receipt)
    task["status"] = "DONE"
    task["completed_at"] = completed_at
    task["evidence_ids"] = evidence_ids
    task["execution_id"] = execution_id
    task["task_contract_sha256"] = lock.get("task_contract_sha256")
    task["execution_receipt"] = receipt_relative.as_posix()
    task["execution_receipt_sha256"] = sha256_file(receipt_path)
    try:
        save_feature(root, feature)
    except Exception:
        receipt_path.unlink(missing_ok=True)
        raise
    guard_id = str(lock.get("guard_id", ""))
    if guard_id:
        end_guard(context, guard_id)
    execution_lock_path(root).unlink(missing_ok=True)
    _update_runtime_state(root, "IMPLEMENTING", feature_id, None)
    return result


def abort_task(project_root: Path | str, feature_id: str, task_id: str) -> dict[str, object]:
    root = _project_root(project_root)
    context = execution_context_root(root)
    lock = assert_execution_lock_integrity(root)
    if lock.get("feature") != feature_id or lock.get("task") != task_id:
        raise RuntimeError("Cannot abort: execution lock does not belong to requested task")
    feature = load_feature(root, feature_id)
    task = task_map(feature).get(task_id)
    if task is None or str(task.get("status", "")).upper() != "RUNNING":
        raise RuntimeError("Cannot abort: task is not RUNNING")
    task["status"] = "FAILED"
    task["aborted_at"] = _utc_now()
    save_feature(root, feature)
    guard_id = str(lock.get("guard_id", ""))
    guard_result = end_guard(context, guard_id, require_pass=False) if guard_id else None
    atomic_write_json(
        context / ".sdd" / "runtime" / "last-abort.json",
        {"feature": feature_id, "task": task_id, "aborted_at": _utc_now(), "guard": guard_result.to_dict() if guard_result else None},
    )
    execution_lock_path(root).unlink(missing_ok=True)
    _update_runtime_state(root, "IMPLEMENTING", feature_id, None)
    return {"status": "ABORTED", "feature": feature_id, "task": task_id}
