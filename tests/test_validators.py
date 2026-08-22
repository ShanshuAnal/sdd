from __future__ import annotations

from copy import deepcopy
import unittest

from sdd.validators import (
    Issue,
    ValidationResult,
    ValidationStatus,
    validate_convergence,
    validate_design,
    validate_feature,
    validate_model,
    validate_plan,
    validate_spec,
    validate_verification,
)
from sdd.validators.feature import next_executable_task, validate_task_dag


def business_model():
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
            {"id": "MOD-ORDER", "name": "Order", "domain_object_ids": ["DOM-ORDER"]}
        ],
        "unknowns": [],
    }


def system_spec():
    return {
        "metadata": {"artifact_id": "SYSTEM-SPEC", "version": "1.0.0"},
        "scope": {"in": ["Create order"], "out": []},
        "actors": [{"id": "ROLE-CUSTOMER", "name": "Customer"}],
        "requirements": [
            {
                "id": "REQ-ORDER-001",
                "statement": "The system shall create an order when stock is available.",
                "source_ids": ["TASK-CREATE-ORDER", "CMD-CREATE-ORDER", "RULE-STOCK"],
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


def technical_design():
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
        "event_contracts": [],
        "data_contracts": [],
        "adrs": [],
        "unknowns": [],
    }


def feature():
    return {
        "feature_id": "F001",
        "name": "Create order",
        "requirement_ids": ["REQ-ORDER-001"],
        "acceptance_criteria_ids": ["AC-ORDER-001"],
        "business_rule_ids": ["RULE-STOCK"],
        "design_refs": ["API-CREATE-ORDER"],
        "scope": ["Create order"],
        "out_of_scope": [],
        "contracts": [
            {
                "id": "API-CREATE-ORDER",
                "kind": "API",
                "design_ref": "API-CREATE-ORDER",
            }
        ],
        "tasks": [
            {
                "id": "T001",
                "title": "Implement order entity",
                "description": "Implement the order entity behavior.",
                "depends_on": [],
                "requirement_ids": ["REQ-ORDER-001"],
                "acceptance_criteria_ids": ["AC-ORDER-001"],
                "design_refs": ["ENT-ORDER"],
                "allowed_paths": ["src/order/**", "tests/order/**"],
                "verification": {"required_kinds": ["test"]},
                "status": "READY",
            }
        ],
    }


def traceability():
    return {
        "nodes": [
            {"id": "REQ-ORDER-001"},
            {"id": "AC-ORDER-001"},
            {"id": "F001"},
            {"id": "T001"},
            {"id": "TEST-ORDER-001"},
            {"id": "EVID-001"},
        ],
        "edges": [
            {"from": "REQ-ORDER-001", "to": "AC-ORDER-001"},
            {"from": "AC-ORDER-001", "to": "TEST-ORDER-001"},
            {"from": "TEST-ORDER-001", "to": "EVID-001"},
        ],
    }


class ValidationValueTests(unittest.TestCase):
    def test_result_has_stable_wire_format_and_exit_codes(self):
        result = ValidationResult("FAIL", [Issue("SDD-X", "ERROR", "bad")])
        self.assertEqual(result.status, "FAIL")
        self.assertEqual(result.exit_code, 1)
        self.assertFalse(result.ok)
        self.assertEqual(result.to_dict()["issues"][0]["severity"], "ERROR")
        self.assertEqual(ValidationResult("BLOCKED").exit_code, 2)


class BusinessModelValidatorTests(unittest.TestCase):
    def test_valid_model_passes(self):
        self.assertEqual(validate_model(business_model()).status, ValidationStatus.PASS)

    def test_duplicate_and_missing_reference_fail(self):
        model = business_model()
        model["roles"].append(deepcopy(model["roles"][0]))
        model["tasks"][0]["role_ids"] = ["ROLE-MISSING"]
        result = validate_model(model)
        self.assertEqual(result.status, "FAIL")
        codes = {issue.code for issue in result.issues}
        self.assertIn("SDD-MODEL-ID-DUPLICATE", codes)
        self.assertIn("SDD-MODEL-TASK-ROLE-REF", codes)

    def test_blocking_unknown_blocks_approval(self):
        model = business_model()
        model["unknowns"] = [
            {
                "id": "UNK-STOCK",
                "question": "How is stock reserved?",
                "blocking": True,
                "status": "OPEN",
                "affects": ["RULE-STOCK"],
            }
        ]
        self.assertEqual(validate_model(model).status, "BLOCKED")

    def test_technical_leakage_is_error_but_source_notes_are_data(self):
        model = business_model()
        model["commands"][0]["description"] = "Call Redis before creating the order"
        self.assertEqual(validate_model(model).status, "FAIL")
        model["commands"][0].pop("description")
        model["commands"][0]["source_notes"] = "Legacy notes mention Redis"
        self.assertEqual(validate_model(model).status, "PASS")


class SpecValidatorTests(unittest.TestCase):
    def test_valid_spec_passes(self):
        self.assertEqual(validate_spec(system_spec(), business_model()).status, "PASS")

    def test_missing_requirement_source_and_ac_reference_fail(self):
        spec = system_spec()
        spec["requirements"][0]["source_ids"] = ["CMD-MISSING"]
        spec["acceptance_criteria"][0]["requirement_id"] = "REQ-MISSING"
        result = validate_spec(spec, business_model())
        self.assertEqual(result.status, "FAIL")
        codes = {issue.code for issue in result.issues}
        self.assertIn("SDD-SPEC-REQ-SOURCE-REF", codes)
        self.assertIn("SDD-SPEC-AC-REQ-REF", codes)

    def test_uncovered_rule_and_invalid_transition_fail(self):
        spec = system_spec()
        spec["requirements"][0]["source_ids"].remove("RULE-STOCK")
        spec["acceptance_criteria"][0]["rule_ids"] = []
        spec["business_rules"] = []
        spec["state_machines"][0]["transitions"][0]["to_state_id"] = "STATE-MISSING"
        result = validate_spec(spec, business_model())
        codes = {issue.code for issue in result.issues}
        self.assertIn("SDD-SPEC-RULE-UNCOVERED", codes)
        self.assertIn("SDD-SPEC-TRANSITION-STATE-REF", codes)


class DesignValidatorTests(unittest.TestCase):
    def test_valid_design_passes(self):
        result = validate_design(technical_design(), system_spec(), business_model())
        self.assertEqual(result.status, "PASS", result.to_dict())

    def test_cycle_invalid_entity_and_missing_source_fail(self):
        design = technical_design()
        design["services"] = [
            {"id": "SVC-A", "source_ids": ["REQ-ORDER-001"], "depends_on": ["SVC-B"]},
            {"id": "SVC-B", "source_ids": ["REQ-ORDER-001"], "depends_on": ["SVC-A"]},
        ]
        design["entities"][0]["source_ids"] = []
        design["entity_relations"] = [
            {
                "id": "REL-BROKEN",
                "source_entity_id": "ENT-ORDER",
                "target_entity_id": "ENT-MISSING",
            }
        ]
        result = validate_design(design, system_spec(), business_model())
        codes = {issue.code for issue in result.issues}
        self.assertIn("SDD-DESIGN-SERVICE-CYCLE", codes)
        self.assertIn("SDD-DESIGN-RELATION-ENTITY-REF", codes)
        self.assertIn("SDD-DESIGN-SOURCE-MISSING", codes)

    def test_cross_module_object_reference_fails(self):
        design = technical_design()
        design["entities"].append(
            {
                "id": "ENT-PAYMENT",
                "module_id": "MOD-PAYMENT",
                "source_ids": ["REQ-ORDER-001"],
                "value_object_ids": [],
            }
        )
        design["entity_relations"] = [
            {
                "id": "REL-ORDER-PAYMENT",
                "source_entity_id": "ENT-ORDER",
                "target_entity_id": "ENT-PAYMENT",
                "reference_type": "OBJECT_REFERENCE",
            }
        ]
        result = validate_design(design, system_spec(), business_model())
        self.assertIn(
            "SDD-DESIGN-CROSS-MODULE-RELATION", {issue.code for issue in result.issues}
        )


class PlanningValidatorTests(unittest.TestCase):
    def test_valid_plan_and_feature_pass(self):
        plan = {"features": [{key: value for key, value in feature().items() if key != "tasks"}]}
        self.assertEqual(validate_plan(plan, system_spec()).status, "PASS")
        self.assertEqual(
            validate_feature(feature(), system_spec(), technical_design()).status, "PASS"
        )
        self.assertEqual(next_executable_task(feature()), "T001")

    def test_missing_dependency_and_cycle_fail(self):
        value = feature()
        value["tasks"].append(
            {
                "id": "T002",
                "depends_on": ["T001"],
                "requirement_ids": [],
                "acceptance_criteria_ids": [],
                "design_refs": [],
                "allowed_paths": ["src/**"],
                "status": "PENDING",
            }
        )
        value["tasks"][0]["depends_on"] = ["T002"]
        result = validate_task_dag(value)
        self.assertIn("SDD-FEATURE-TASK-CYCLE", {issue.code for issue in result.issues})
        value["tasks"][0]["depends_on"] = ["T404"]
        result = validate_task_dag(value)
        self.assertIn(
            "SDD-FEATURE-TASK-DEPENDENCY-REF", {issue.code for issue in result.issues}
        )

    def test_plan_reports_uncovered_requirement(self):
        spec = system_spec()
        spec["requirements"].append(
            {
                "id": "REQ-ORDER-002",
                "source_ids": ["CMD-CREATE-ORDER"],
                "statement": "Allow cancellation.",
            }
        )
        plan = {"features": [{key: value for key, value in feature().items() if key != "tasks"}]}
        result = validate_plan(plan, spec)
        self.assertIn("SDD-PLAN-REQ-UNCOVERED", {issue.code for issue in result.issues})


class VerificationValidatorTests(unittest.TestCase):
    def report(self):
        return {
            "feature_id": "F001",
            "status": "PASS",
            "requirement_coverage": [
                {
                    "requirement_id": "REQ-ORDER-001",
                    "covered_by": ["T001"],
                    "tests": ["TEST-ORDER-001"],
                    "evidence_ids": ["EVID-001"],
                    "status": "PASS",
                }
            ],
            "acceptance_coverage": [
                {
                    "acceptance_criteria_id": "AC-ORDER-001",
                    "covered_by": ["T001"],
                    "tests": ["TEST-ORDER-001"],
                    "evidence_ids": ["EVID-001"],
                    "status": "PASS",
                }
            ],
            "evidence_ids": ["EVID-001"],
        }

    def evidence(self, exit_code=0):
        return [
            {
                "id": "EVID-BUILD-001",
                "feature_id": "F001",
                "task_id": "T001",
                "kind": "build",
                "command": "python -m compileall",
                "exit_code": exit_code,
                "acceptance_criteria_ids": [],
            },
            {
                "id": "EVID-001",
                "feature_id": "F001",
                "task_id": "T001",
                "kind": "test",
                "command": "python -m unittest",
                "exit_code": exit_code,
                "acceptance_criteria_ids": [],
            },
            {
                "id": "EVID-AC-001",
                "feature_id": "F001",
                "task_id": "T001",
                "kind": "acceptance",
                "command": "python -m unittest acceptance",
                "exit_code": exit_code,
                "acceptance_criteria_ids": ["AC-ORDER-001"],
            }
        ]

    def test_valid_verification_passes(self):
        report = self.report()
        report["acceptance_coverage"][0]["evidence_ids"] = ["EVID-AC-001"]
        report["evidence_ids"].append("EVID-AC-001")
        verified_feature = feature()
        verified_feature["tasks"][0]["status"] = "DONE"
        result = validate_verification(
            report, verified_feature, self.evidence(), traceability()
        )
        self.assertEqual(result.status, "PASS", result.to_dict())

    def test_failing_evidence_fails(self):
        report = self.report()
        report["acceptance_coverage"][0]["evidence_ids"] = ["EVID-AC-001"]
        report["evidence_ids"].append("EVID-AC-001")
        verified_feature = feature()
        verified_feature["tasks"][0]["status"] = "DONE"
        result = validate_verification(
            report, verified_feature, self.evidence(1), traceability()
        )
        self.assertEqual(result.status, "FAIL")
        self.assertIn("SDD-VERIFY-EVIDENCE-FAILED", {issue.code for issue in result.issues})

    def test_missing_coverage_is_incomplete(self):
        report = self.report()
        report["status"] = "INCOMPLETE"
        report["acceptance_coverage"] = []
        verified_feature = feature()
        verified_feature["tasks"][0]["status"] = "DONE"
        result = validate_verification(report, verified_feature, self.evidence(), traceability())
        self.assertEqual(result.status, "INCOMPLETE")

    def test_broken_trace_fails(self):
        trace = traceability()
        trace["edges"].append({"from": "REQ-ORDER-001", "to": "MISSING"})
        report = self.report()
        report["acceptance_coverage"][0]["evidence_ids"] = ["EVID-AC-001"]
        report["evidence_ids"].append("EVID-AC-001")
        verified_feature = feature()
        verified_feature["tasks"][0]["status"] = "DONE"
        result = validate_verification(report, verified_feature, self.evidence(), trace)
        self.assertEqual(result.status, "FAIL")
        self.assertIn("SDD-VERIFY-TRACE-BROKEN", {issue.code for issue in result.issues})


class ConvergenceValidatorTests(unittest.TestCase):
    def test_consistent_report_passes(self):
        report = {"status": "PASS", "findings": []}
        plan = {"features": [{key: value for key, value in feature().items() if key != "tasks"}]}
        context = {
            "spec": system_spec(),
            "design": technical_design(),
            "plan": plan,
            "trace": traceability(),
            "approved_hash_status": {"model": True, "spec": True, "design": True},
        }
        result = validate_convergence(report, context)
        self.assertEqual(result.status, "PASS", result.to_dict())

    def test_drift_and_open_finding_block(self):
        report = {
            "status": "BLOCKED",
            "findings": [
                {
                    "id": "CONV-001",
                    "severity": "ERROR",
                    "status": "OPEN",
                    "blocking": True,
                    "message": "Architecture drift",
                }
            ],
        }
        result = validate_convergence(
            report,
            {
                "trace": traceability(),
                "approved_hash_status": {"design": False},
            },
        )
        self.assertEqual(result.status, "BLOCKED")
        self.assertIn(
            "SDD-CONVERGENCE-APPROVED-DRIFT", {issue.code for issue in result.issues}
        )


if __name__ == "__main__":
    unittest.main()
