from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from sdd.runtime.hashing import sha256_file
from sdd.runtime.io import atomic_write_json, read_json
from sdd.runtime.project import init_project
from sdd.runtime.traceability import build_trace
from sdd.runtime.verification import generate_verification


FEATURE_VARIANTS = {
    "F001": ("API", "API-CREATE-ORDER", "READY", "required-kinds"),
    "F002": ("EVENT", "EVT-ORDER-CREATED", "READY", "flags"),
    "F003": ("DATA", "DATA-ORDER", "DONE", "required-kinds"),
    "F004": ("API", "API-CREATE-ORDER", "DONE", "both"),
}


def canonical_business_model() -> dict[str, object]:
    return {
        "metadata": {"artifact_id": "BUSINESS-MODEL", "version": "1.0.0"},
        "roles": [{"id": "ROLE-CUSTOMER", "name": "Customer"}],
        "activities": [
            {
                "id": "ACT-ORDER",
                "name": "Place order",
                "role_ids": ["ROLE-CUSTOMER"],
                "task_ids": ["TASK-CREATE-ORDER"],
            }
        ],
        "tasks": [
            {
                "id": "TASK-CREATE-ORDER",
                "name": "Create order",
                "activity_id": "ACT-ORDER",
                "activity_ids": ["ACT-ORDER"],
                "role_ids": ["ROLE-CUSTOMER"],
            }
        ],
        "commands": [
            {
                "id": "CMD-CREATE-ORDER",
                "name": "Create order",
                "task_id": "TASK-CREATE-ORDER",
            }
        ],
        "rules": [
            {
                "id": "RULE-STOCK",
                "name": "Stock must be available",
                "description": "Stock must be available",
                "source_ids": ["CMD-CREATE-ORDER"],
                "command_id": "CMD-CREATE-ORDER",
            }
        ],
        "domain_objects": [
            {
                "id": "DOM-ORDER",
                "name": "Order",
                "source_ids": ["CMD-CREATE-ORDER", "RULE-STOCK"],
            }
        ],
        "business_modules": [
            {
                "id": "MOD-ORDER",
                "name": "Order",
                "domain_object_ids": ["DOM-ORDER"],
            }
        ],
        "unknowns": [],
    }


def canonical_system_spec() -> dict[str, object]:
    return {
        "metadata": {"artifact_id": "SYSTEM-SPEC", "version": "1.0.0"},
        "scope": {"in": ["Create order"], "out": []},
        "actors": [{"id": "ROLE-CUSTOMER", "name": "Customer"}],
        "requirements": [
            {
                "id": "REQ-ORDER-001",
                "statement": "The system shall create an order when stock is available.",
                "source_ids": [
                    "TASK-CREATE-ORDER",
                    "CMD-CREATE-ORDER",
                    "RULE-STOCK",
                ],
            }
        ],
        "business_rules": [
            {
                "id": "RULE-STOCK",
                "description": "Stock must be available.",
                "statement": "Stock must be available.",
            }
        ],
        "state_machines": [
            {
                "id": "STATE-ORDER",
                "name": "Order lifecycle",
                "states": [
                    {"id": "STATE-DRAFT", "name": "Draft"},
                    {"id": "STATE-CREATED", "name": "Created"},
                ],
                "transitions": [
                    {
                        "id": "TRANS-CREATE",
                        "from": "STATE-DRAFT",
                        "to": "STATE-CREATED",
                        "trigger": "CMD-CREATE-ORDER",
                        "from_state_id": "STATE-DRAFT",
                        "to_state_id": "STATE-CREATED",
                    }
                ],
            }
        ],
        "nfrs": [{"id": "NFR-AVAILABILITY", "statement": "Remain available."}],
        "acceptance_criteria": [
            {
                "id": "AC-ORDER-001",
                "requirement_id": "REQ-ORDER-001",
                "requirement_ids": ["REQ-ORDER-001"],
                "rule_ids": ["RULE-STOCK"],
                "given": "Stock is available",
                "when": "Customer creates an order",
                "then": "The order is created",
            }
        ],
        "unknowns": [],
    }


def canonical_technical_design() -> dict[str, object]:
    return {
        "metadata": {"artifact_id": "TECHNICAL-DESIGN", "version": "1.0.0"},
        "services": [
            {
                "id": "SVC-ORDER",
                "name": "Order service",
                "source_refs": ["REQ-ORDER-001"],
                "source_ids": ["REQ-ORDER-001"],
                "dependencies": [],
                "depends_on": [],
                "why_split": "Single bounded service for the order capability.",
                "why_not_merge": "There is no other service in this fixture.",
                "consistency_cost": "Local transaction.",
                "network_cost": "None.",
                "alternatives": [],
            }
        ],
        "entities": [
            {
                "id": "ENT-ORDER",
                "name": "Order",
                "domain_object_ids": ["DOM-ORDER"],
                "service_id": "SVC-ORDER",
                "source_refs": ["DOM-ORDER"],
                "module_id": "MOD-ORDER",
                "source_ids": ["DOM-ORDER"],
                "value_object_ids": ["VO-ORDER-NUMBER"],
            }
        ],
        "value_objects": [
            {
                "id": "VO-ORDER-NUMBER",
                "name": "Order number",
                "source_refs": ["DOM-ORDER"],
            }
        ],
        "entity_relations": [],
        "responsibility_allocations": [
            {
                "id": "RESP-CREATE-ORDER",
                "name": "Create order",
                "allocation": "ENTITY_METHOD",
                "source_refs": ["CMD-CREATE-ORDER", "REQ-ORDER-001"],
                "source_ids": ["CMD-CREATE-ORDER", "REQ-ORDER-001"],
                "target_id": "ENT-ORDER",
                "kind": "ENTITY_METHOD",
            }
        ],
        "orm": [],
        "system_architecture": {"decisions": []},
        "application_architecture": {"decisions": []},
        "api_contracts": [
            {
                "id": "API-CREATE-ORDER",
                "name": "Create order",
                "source_refs": ["REQ-ORDER-001"],
                "source_ids": ["REQ-ORDER-001"],
            }
        ],
        "event_contracts": [
            {
                "id": "EVT-ORDER-CREATED",
                "name": "Order created",
                "source_refs": ["REQ-ORDER-001"],
                "source_ids": ["REQ-ORDER-001"],
            }
        ],
        "data_contracts": [
            {
                "id": "DATA-ORDER",
                "name": "Order data",
                "source_refs": ["REQ-ORDER-001"],
                "source_ids": ["REQ-ORDER-001"],
            }
        ],
        "adrs": [],
        "unknowns": [],
    }


def canonical_feature(feature_id: str = "F001") -> dict[str, object]:
    contract_kind, contract_id, task_status, verification_form = FEATURE_VARIANTS[
        feature_id
    ]
    task_id = f"T{feature_id[1:]}"
    verification: dict[str, object] = {
        "acceptance_criteria_ids": ["AC-ORDER-001"]
    }
    if verification_form in {"required-kinds", "both"}:
        verification["required_kinds"] = ["build", "test"]
    if verification_form in {"flags", "both"}:
        verification["build_required"] = True
        verification["test_required"] = True
    return {
        "feature_id": feature_id,
        "name": "Create order",
        "requirement_ids": ["REQ-ORDER-001"],
        "acceptance_criteria_ids": ["AC-ORDER-001"],
        "business_rule_ids": ["RULE-STOCK"],
        "design_refs": [contract_id],
        "scope": ["Create order"],
        "out_of_scope": [],
        "contracts": [
            {
                "id": contract_id,
                "kind": contract_kind,
                "design_ref": contract_id,
            }
        ],
        "tasks": [
            {
                "id": task_id,
                "title": "Implement order entity",
                "description": "Implement the order entity behavior.",
                "depends_on": [],
                "requirement_ids": ["REQ-ORDER-001"],
                "acceptance_criteria_ids": ["AC-ORDER-001"],
                "design_refs": [contract_id],
                "allowed_paths": ["src/order/**", "tests/order/**"],
                "verification": verification,
                "status": task_status,
            }
        ],
    }


def canonical_system_plan() -> dict[str, object]:
    features: list[dict[str, object]] = []
    for feature_id in FEATURE_VARIANTS:
        feature = deepcopy(canonical_feature(feature_id))
        feature.pop("tasks")
        feature["status"] = "PLANNED"
        features.append(feature)
    return {
        "metadata": {"artifact_id": "SYSTEM-PLAN", "version": "1.0.0"},
        "features": features,
    }


def canonical_verification(feature_id: str = "F001") -> dict[str, object]:
    task_id = f"T{feature_id[1:]}"
    test_evidence_id = f"EVID-{feature_id}-TEST"
    acceptance_evidence_id = f"EVID-{feature_id}-ACCEPTANCE"
    return {
        "metadata": {
            "artifact_id": f"VERIFICATION-{feature_id}",
            "version": "1.0.0",
        },
        "feature_id": feature_id,
        "status": "PASS",
        "requirements": [
            {
                "id": "REQ-ORDER-001",
                "covered_by": [task_id],
                "tests": [f"TEST-{feature_id}-ORDER"],
                "evidence": [test_evidence_id],
                "status": "PASS",
            }
        ],
        "acceptance_criteria": [
            {
                "id": "AC-ORDER-001",
                "covered_by": [task_id],
                "tests": [f"TEST-{feature_id}-ORDER"],
                "evidence": [acceptance_evidence_id],
                "status": "PASS",
            }
        ],
        "evidence": [
            {
                "id": test_evidence_id,
                "kind": "TEST",
                "command": ["python", "-m", "pytest"],
                "started_at": "2026-01-01T00:00:00Z",
                "ended_at": "2026-01-01T00:00:01Z",
                "exit_code": 0,
            },
            {
                "id": acceptance_evidence_id,
                "kind": "ACCEPTANCE",
                "command": ["python", "-m", "pytest", "tests/order"],
                "started_at": "2026-01-01T00:00:00Z",
                "ended_at": "2026-01-01T00:00:01Z",
                "exit_code": 0,
            },
        ],
        "issues": [],
    }


ARTIFACT_FACTORIES = {
    "business-model.json": canonical_business_model,
    "system-spec.json": canonical_system_spec,
    "technical-design.json": canonical_technical_design,
    "system-plan.json": canonical_system_plan,
}


def write_canonical_documents(root: Path) -> None:
    for filename, factory in ARTIFACT_FACTORIES.items():
        atomic_write_json(root / ".sdd" / "artifacts" / filename, factory())
    for feature_id in FEATURE_VARIANTS:
        atomic_write_json(
            root / ".sdd" / "features" / f"{feature_id}.json",
            canonical_feature(feature_id),
        )
        if feature_id != "F004":
            atomic_write_json(
                root / ".sdd" / "verification" / f"{feature_id}.json",
                canonical_verification(feature_id),
            )


def _seed_approvals(root: Path) -> None:
    approvals: dict[str, object] = {}
    for stage, filename in (
        ("model", "business-model.json"),
        ("spec", "system-spec.json"),
        ("design", "technical-design.json"),
    ):
        artifact = root / ".sdd" / "artifacts" / filename
        approvals[stage] = {
            "artifact": f".sdd/artifacts/{filename}",
            "version": "1.0.0",
            "approved_at": "2026-01-01T00:00:00Z",
            "sha256": sha256_file(artifact),
        }
    atomic_write_json(root / ".sdd" / "approvals.json", approvals)


def _set_state(root: Path, state_name: str) -> None:
    state_path = root / ".sdd" / "state.json"
    state = read_json(state_path)
    state["state"] = state_name
    state["active_feature"] = None
    state["active_task"] = None
    state["active_execution"] = None
    state["execution_lock_sha256"] = None
    atomic_write_json(state_path, state)


def _seed_completed_evidence(root: Path, feature_id: str) -> None:
    feature_path = root / ".sdd" / "features" / f"{feature_id}.json"
    feature = read_json(feature_path)
    task = feature["tasks"][0]
    task_id = str(task["id"])
    execution_id = f"EXEC-SCHEMA-{feature_id}"
    guard_id = f"GUARD-SCHEMA-{feature_id}"
    task_contract_sha256 = f"schema-fixture-contract-{feature_id}"
    evidence_ids: list[str] = []
    anchors: list[dict[str, object]] = []
    logs = root / ".sdd" / "evidence" / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    for kind, acceptance_ids in (
        ("build", []),
        ("test", []),
        ("acceptance", ["AC-ORDER-001"]),
    ):
        evidence_id = f"EVID-{feature_id}-{kind.upper()}"
        evidence_ids.append(evidence_id)
        stdout_path = logs / f"{evidence_id}.stdout.log"
        stderr_path = logs / f"{evidence_id}.stderr.log"
        stdout_path.write_text(f"{kind} passed\n", encoding="utf-8")
        stderr_path.write_text("", encoding="utf-8")
        record = {
            "id": evidence_id,
            "evidence_id": evidence_id,
            "execution_id": execution_id,
            "guard_id": guard_id,
            "task_contract_sha256": task_contract_sha256,
            "feature_id": feature_id,
            "task_id": task_id,
            "kind": kind,
            "acceptance_criteria_ids": acceptance_ids,
            "command": ["schema-fixture", kind],
            "command_display": f"schema-fixture {kind}",
            "working_directory": ".",
            "started_at": "2026-01-01T00:00:00Z",
            "ended_at": "2026-01-01T00:00:01Z",
            "exit_code": 0,
            "status": "PASS",
            "stdout_summary": "",
            "stderr_summary": "",
            "stdout_log": stdout_path.relative_to(root).as_posix(),
            "stderr_log": stderr_path.relative_to(root).as_posix(),
        }
        record_path = root / ".sdd" / "evidence" / f"{evidence_id}.json"
        atomic_write_json(record_path, record)
        anchors.append(
            {
                "evidence_id": evidence_id,
                "record": record_path.relative_to(root).as_posix(),
                "record_sha256": sha256_file(record_path),
                "stdout_log": stdout_path.relative_to(root).as_posix(),
                "stdout_sha256": sha256_file(stdout_path),
                "stderr_log": stderr_path.relative_to(root).as_posix(),
                "stderr_sha256": sha256_file(stderr_path),
            }
        )

    receipt_relative = Path(".sdd") / "runtime" / "executions" / f"{execution_id}.json"
    receipt_path = root / receipt_relative
    receipt = {
        "receipt_id": f"RECEIPT-{execution_id}",
        "execution_id": execution_id,
        "feature_id": feature_id,
        "task_id": task_id,
        "guard_id": guard_id,
        "task_contract_sha256": task_contract_sha256,
        "status": "PASS",
        "evidence_ids": evidence_ids,
        "evidence_records": anchors,
    }
    atomic_write_json(receipt_path, receipt)
    task["evidence_ids"] = evidence_ids
    task["execution_id"] = execution_id
    task["task_contract_sha256"] = task_contract_sha256
    task["execution_receipt"] = receipt_relative.as_posix()
    task["execution_receipt_sha256"] = sha256_file(receipt_path)
    atomic_write_json(feature_path, feature)


def initialize_canonical_project(root: Path, *, converged: bool = False) -> Path:
    project_root = root.resolve()
    init_project(
        project_root,
        project_name="schema-fixture",
        project_id="schema-fixture",
    )
    write_canonical_documents(project_root)
    _seed_approvals(project_root)
    _set_state(project_root, "IMPLEMENTING")
    _seed_completed_evidence(project_root, "F004")
    report = generate_verification(
        project_root,
        "F004",
        advance_state=False,
    )
    if report.get("status") != "PASS":
        raise AssertionError(f"Canonical verification fixture is not PASS: {report}")
    build_trace(project_root)
    if converged:
        _set_state(project_root, "CONVERGED")
    return project_root
