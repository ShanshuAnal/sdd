"""Execute commands and persist bounded, reproducible build/test evidence."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence
from uuid import uuid4

from .hashing import sha256_file
from .io import atomic_write_json, read_json, resolve_within


SUMMARY_LIMIT = 8_000


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_summary(path: Path, limit: int = SUMMARY_LIMIT) -> tuple[str, bool]:
    size = path.stat().st_size if path.exists() else 0
    if not size:
        return "", False
    with path.open("rb") as handle:
        if size <= limit:
            data = handle.read()
            truncated = False
        else:
            head_size = limit // 2
            tail_size = limit - head_size
            head = handle.read(head_size)
            handle.seek(-tail_size, os.SEEK_END)
            tail = handle.read(tail_size)
            data = head + b"\n... [output truncated; see log] ...\n" + tail
            truncated = True
    return data.decode("utf-8", errors="replace"), truncated


def run_evidence(
    project_root: Path | str,
    *,
    feature: str,
    task: str,
    kind: str,
    command: Sequence[str],
    acceptance_criteria: Sequence[str] = (),
    timeout: float | None = None,
    environment: dict[str, str] | None = None,
    require_active_lock: bool = True,
) -> dict[str, object]:
    """Run *command* without a shell and persist metadata plus complete log files."""

    if not command or any(not isinstance(part, str) or not part for part in command):
        raise ValueError("Evidence command must contain at least one non-empty argument")
    if kind not in {"build", "test", "acceptance", "lint", "static-analysis", "security", "other"}:
        raise ValueError(f"Unsupported evidence kind: {kind}")

    root = Path(project_root).resolve()
    execution_lock: dict[str, object] | None = None
    if require_active_lock:
        from .execution import assert_execution_lock_integrity

        execution_lock = assert_execution_lock_integrity(root)
        if execution_lock.get("feature") != feature or execution_lock.get("task") != task:
            raise RuntimeError("Evidence is blocked: execution lock belongs to another feature/task")
        task_contract = execution_lock.get("task_contract", {})
        if kind == "acceptance" and isinstance(task_contract, dict):
            raw_declared = task_contract.get("acceptance_criteria_ids", [])
            declared = list(raw_declared) if isinstance(raw_declared, list) else []
            verification = task_contract.get("verification", {})
            if isinstance(verification, dict) and isinstance(verification.get("acceptance_criteria_ids"), list):
                declared.extend(verification["acceptance_criteria_ids"])
            undeclared = sorted(set(acceptance_criteria) - set(declared))
            if undeclared:
                raise RuntimeError(f"Evidence is blocked: undeclared acceptance criteria {', '.join(undeclared)}")
    evidence_dir = resolve_within(root, ".sdd/evidence")
    logs_dir = resolve_within(root, ".sdd/evidence/logs")
    logs_dir.mkdir(parents=True, exist_ok=True)
    evidence_id = f"EVID-{datetime.now(timezone.utc):%Y%m%d%H%M%S}-{uuid4().hex[:8].upper()}"
    stdout_path = logs_dir / f"{evidence_id}.stdout.log"
    stderr_path = logs_dir / f"{evidence_id}.stderr.log"
    started_at = _utc_now()
    timed_out = False
    exit_code: int
    runtime_error: str | None = None

    child_env = os.environ.copy()
    if environment:
        child_env.update(environment)
    try:
        with stdout_path.open("wb") as stdout_handle, stderr_path.open("wb") as stderr_handle:
            process = subprocess.Popen(
                list(command),
                cwd=root,
                stdout=stdout_handle,
                stderr=stderr_handle,
                stdin=subprocess.DEVNULL,
                shell=False,
                env=child_env,
            )
            try:
                exit_code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                process.kill()
                exit_code = process.wait()
    except OSError as exc:
        exit_code = 127
        runtime_error = f"{type(exc).__name__}: {exc}"
        stderr_path.write_text(runtime_error, encoding="utf-8")
        stdout_path.touch()

    ended_at = _utc_now()
    stdout_summary, stdout_truncated = _read_summary(stdout_path)
    stderr_summary, stderr_truncated = _read_summary(stderr_path)
    payload: dict[str, object] = {
        "id": evidence_id,
        "evidence_id": evidence_id,
        "execution_id": execution_lock.get("execution_id") if execution_lock else None,
        "guard_id": execution_lock.get("guard_id") if execution_lock else None,
        "task_contract_sha256": execution_lock.get("task_contract_sha256") if execution_lock else None,
        "feature_id": feature,
        "task_id": task,
        "kind": kind,
        "acceptance_criteria_ids": list(dict.fromkeys(acceptance_criteria)),
        "command": list(command),
        "command_display": subprocess.list2cmdline(list(command)) if os.name == "nt" else " ".join(command),
        "working_directory": ".",
        "started_at": started_at,
        "ended_at": ended_at,
        "exit_code": exit_code,
        "status": "PASS" if exit_code == 0 and not timed_out else "FAIL",
        "timed_out": timed_out,
        "runtime_error": runtime_error,
        "stdout_summary": stdout_summary,
        "stderr_summary": stderr_summary,
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
        "stdout_log": stdout_path.relative_to(root).as_posix(),
        "stderr_log": stderr_path.relative_to(root).as_posix(),
    }
    evidence_path = evidence_dir / f"{evidence_id}.json"
    atomic_write_json(evidence_path, payload)
    if execution_lock is not None:
        from .execution import record_evidence_anchor

        try:
            record_evidence_anchor(root, evidence_path, stdout_path, stderr_path, payload)
        except Exception:
            evidence_path.unlink(missing_ok=True)
            stdout_path.unlink(missing_ok=True)
            stderr_path.unlink(missing_ok=True)
            raise
    return payload


def load_evidence(
    project_root: Path | str,
    *,
    feature: str | None = None,
    task: str | None = None,
) -> list[dict[str, object]]:
    from .io import read_json

    root = Path(project_root).resolve()
    evidence_dir = resolve_within(root, ".sdd/evidence")
    results: list[dict[str, object]] = []
    if not evidence_dir.exists():
        return results
    for path in sorted(evidence_dir.glob("EVID-*.json")):
        value = read_json(path)
        if feature is not None and value.get("feature_id") != feature:
            continue
        if task is not None and value.get("task_id") != task:
            continue
        results.append(value)
    return results


def load_provenanced_evidence(
    project_root: Path | str,
    feature: Mapping[str, object],
    *,
    feature_id: str | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, str]]]:
    """Load only Evidence bound to a completed Harness execution receipt.

    Evidence JSON is project data and can be edited independently.  A DONE
    task therefore names the Evidence it accepted and anchors a durable
    completion receipt under ``.sdd/runtime/executions``.  The receipt, each
    record, and both complete logs must still match their SHA-256 values before
    verification or convergence may treat the record as an executed fact.
    """

    root = Path(project_root).resolve()
    resolved_feature_id = feature_id or str(feature.get("feature_id", feature.get("id", "")))
    raw_records = load_evidence(root, feature=resolved_feature_id or None)
    raw_by_id: dict[str, dict[str, object]] = {}
    duplicate_ids: set[str] = set()
    for record in raw_records:
        evidence_id = str(record.get("evidence_id", record.get("id", "")))
        if not evidence_id:
            continue
        if evidence_id in raw_by_id:
            duplicate_ids.add(evidence_id)
        raw_by_id[evidence_id] = record

    verified: list[dict[str, object]] = []
    issues: list[dict[str, str]] = []
    raw_tasks = feature.get("tasks", [])
    tasks = raw_tasks if isinstance(raw_tasks, list) else []
    known_task_ids = {
        str(task.get("id", task.get("task_id", "")))
        for task in tasks
        if isinstance(task, Mapping)
    }
    for record in raw_records:
        evidence_id = str(record.get("evidence_id", record.get("id", "")))
        task_id = record.get("task_id")
        if not isinstance(task_id, str) or task_id not in known_task_ids:
            issues.append({
                "code": "SDD-VERIFY-EVIDENCE-TASK-MISSING",
                "message": f"Evidence {evidence_id or 'UNKNOWN'} does not identify a task in this feature",
                "task_id": str(task_id or ""),
                "evidence_id": evidence_id,
            })
    for task in tasks:
        if not isinstance(task, Mapping):
            continue
        task_id = str(task.get("id", task.get("task_id", "")))
        declared_raw = task.get("evidence_ids", [])
        declared = (
            list(dict.fromkeys(item for item in declared_raw if isinstance(item, str)))
            if isinstance(declared_raw, list)
            else []
        )
        if not declared:
            continue
        execution_id = task.get("execution_id")
        contract_sha256 = task.get("task_contract_sha256")
        receipt_relative = task.get("execution_receipt")
        receipt_sha256 = task.get("execution_receipt_sha256")
        if not all(
            isinstance(value, str) and value
            for value in (execution_id, contract_sha256, receipt_relative, receipt_sha256)
        ):
            issues.append({
                "code": "SDD-EVIDENCE-RECEIPT-MISSING",
                "message": f"Task {task_id} has Evidence IDs but no complete execution receipt anchor",
                "task_id": task_id,
            })
            continue
        expected_receipt = Path(".sdd") / "runtime" / "executions" / f"{execution_id}.json"
        if Path(str(receipt_relative)).as_posix() != expected_receipt.as_posix():
            issues.append({
                "code": "SDD-EVIDENCE-RECEIPT-PATH",
                "message": f"Task {task_id} execution receipt path is not canonical",
                "task_id": task_id,
            })
            continue
        try:
            receipt_path = resolve_within(root, expected_receipt)
            if not receipt_path.is_file() or sha256_file(receipt_path) != receipt_sha256:
                raise ValueError("receipt hash does not match")
            receipt = read_json(receipt_path)
        except (OSError, TypeError, ValueError) as exc:
            issues.append({
                "code": "SDD-EVIDENCE-RECEIPT-INVALID",
                "message": f"Task {task_id} execution receipt is invalid: {exc}",
                "task_id": task_id,
            })
            continue
        if (
            receipt.get("status") != "PASS"
            or receipt.get("execution_id") != execution_id
            or receipt.get("feature_id") != resolved_feature_id
            or receipt.get("task_id") != task_id
            or receipt.get("task_contract_sha256") != contract_sha256
            or receipt.get("evidence_ids") != declared
        ):
            issues.append({
                "code": "SDD-EVIDENCE-RECEIPT-MISMATCH",
                "message": f"Task {task_id} execution receipt does not match the completed task",
                "task_id": task_id,
            })
            continue
        anchors_raw = receipt.get("evidence_records", [])
        anchors = {
            str(item.get("evidence_id")): item
            for item in anchors_raw
            if isinstance(item, dict) and isinstance(item.get("evidence_id"), str)
        } if isinstance(anchors_raw, list) else {}
        guard_id = receipt.get("guard_id")
        for evidence_id in declared:
            if evidence_id in duplicate_ids:
                issues.append({
                    "code": "SDD-EVIDENCE-DUPLICATE",
                    "message": f"Evidence {evidence_id} is duplicated",
                    "task_id": task_id,
                    "evidence_id": evidence_id,
                })
                continue
            record = raw_by_id.get(evidence_id)
            anchor = anchors.get(evidence_id)
            if record is None or not isinstance(anchor, dict):
                issues.append({
                    "code": "SDD-EVIDENCE-ANCHOR-MISSING",
                    "message": f"Evidence {evidence_id} is missing its record or receipt anchor",
                    "task_id": task_id,
                    "evidence_id": evidence_id,
                })
                continue
            try:
                record_path = resolve_within(root, str(anchor.get("record", "")))
                stdout_path = resolve_within(root, str(anchor.get("stdout_log", "")))
                stderr_path = resolve_within(root, str(anchor.get("stderr_log", "")))
                canonical_record = resolve_within(root, Path(".sdd") / "evidence" / f"{evidence_id}.json")
                hashes_match = (
                    record_path == canonical_record
                    and record_path.is_file()
                    and stdout_path.is_file()
                    and stderr_path.is_file()
                    and sha256_file(record_path) == anchor.get("record_sha256")
                    and sha256_file(stdout_path) == anchor.get("stdout_sha256")
                    and sha256_file(stderr_path) == anchor.get("stderr_sha256")
                )
            except (OSError, TypeError, ValueError):
                hashes_match = False
            if not hashes_match or (
                record.get("feature_id") != resolved_feature_id
                or record.get("task_id") != task_id
                or record.get("execution_id") != execution_id
                or record.get("guard_id") != guard_id
                or record.get("task_contract_sha256") != contract_sha256
            ):
                issues.append({
                    "code": "SDD-EVIDENCE-PROVENANCE-MISMATCH",
                    "message": f"Evidence {evidence_id} or its logs do not match the execution receipt",
                    "task_id": task_id,
                    "evidence_id": evidence_id,
                })
                continue
            verified.append(record)
    return verified, issues
