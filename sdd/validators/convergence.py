"""Cross-artifact and convergence-report validation."""

from __future__ import annotations

from typing import Any, Mapping

from .common import (
    Severity,
    ValidationBuilder,
    ValidationResult,
    all_defined_ids,
    get_refs,
    item_id,
    items,
)
from .verification import VERIFICATION_STATUSES, _validate_trace


def validate_convergence(
    report: Mapping[str, Any], context: Mapping[str, Any] | None = None
) -> ValidationResult:
    builder = ValidationBuilder()
    if not isinstance(report, Mapping):
        builder.error(
            "SDD-CONVERGENCE-TYPE", "Convergence report must be a JSON object.", path="/"
        )
        return builder.result()
    ctx = dict(context or {})

    status = str(report.get("status", "INCOMPLETE")).upper()
    if status not in VERIFICATION_STATUSES:
        builder.error(
            "SDD-CONVERGENCE-STATUS",
            f"Invalid convergence status '{status}'.",
            path="/status",
        )
    elif status == "BLOCKED":
        builder.blocked(
            "SDD-CONVERGENCE-REPORTED-BLOCKED",
            "Convergence report declares a blocked result requiring human decision.",
            path="/status",
        )
    elif status == "INCOMPLETE":
        builder.incomplete(
            "SDD-CONVERGENCE-REPORTED-INCOMPLETE",
            "Convergence report declares an incomplete result.",
            path="/status",
        )
    elif status == "FAIL":
        builder.error(
            "SDD-CONVERGENCE-REPORTED-FAIL",
            "Convergence report declares unresolved drift.",
            path="/status",
        )

    finding_key = "findings" if "findings" in report else "issues" if "issues" in report else None
    if finding_key is None:
        builder.incomplete(
            "SDD-CONVERGENCE-FINDINGS-MISSING",
            "Convergence report has no findings/issues section.",
            path="/findings",
        )
    unresolved = False
    for offset, finding in enumerate(items(report.get(finding_key)) if finding_key else []):
        if not isinstance(finding, Mapping):
            builder.error(
                "SDD-CONVERGENCE-FINDING-TYPE",
                "Convergence findings must be objects.",
                path=f"/findings/{offset}",
            )
            continue
        finding_status = str(finding.get("status", "OPEN")).upper()
        severity = str(finding.get("severity", "ERROR")).upper()
        is_open = finding_status not in {"RESOLVED", "CLOSED", "ACCEPTED"}
        if is_open and severity in {"ERROR", "CRITICAL"}:
            unresolved = True
            if finding.get("blocking", True) is True:
                builder.blocked(
                    "SDD-CONVERGENCE-FINDING-BLOCKING",
                    str(finding.get("message") or "Unresolved convergence drift."),
                    artifact_id=item_id(finding),
                    path=f"/findings/{offset}",
                    related_ids=get_refs(finding, "related_ids", "artifacts"),
                )
            else:
                builder.error(
                    "SDD-CONVERGENCE-FINDING-OPEN",
                    str(finding.get("message") or "Unresolved convergence drift."),
                    artifact_id=item_id(finding),
                    path=f"/findings/{offset}",
                    related_ids=get_refs(finding, "related_ids", "artifacts"),
                )
        elif is_open and severity == "WARNING":
            builder.warning(
                "SDD-CONVERGENCE-FINDING-WARNING",
                str(finding.get("message") or "Open convergence warning."),
                artifact_id=item_id(finding),
                path=f"/findings/{offset}",
            )

    _validate_approved_hashes(builder, ctx)
    _validate_cross_artifact_coverage(builder, ctx)
    _validate_report_checks(builder, report)
    trace = ctx.get("trace") or ctx.get("traceability") or report.get("trace")
    if isinstance(trace, Mapping):
        _validate_trace(builder, trace, ctx)
    elif not _has_check(report, "trace_integrity"):
        builder.incomplete(
            "SDD-CONVERGENCE-TRACE-MISSING",
            "Convergence requires a traceability graph.",
            path="/trace",
        )

    if status == "PASS" and (unresolved or builder.issues):
        # Warnings alone do not invalidate PASS, but anything marked ERROR or
        # any incomplete prerequisite does.
        if any(issue.severity is Severity.ERROR for issue in builder.issues) or any(
            issue.code.endswith("MISSING") or "UNCOVERED" in issue.code
            for issue in builder.issues
        ):
            builder.error(
                "SDD-CONVERGENCE-PASS-INCONSISTENT",
                "A PASS convergence report cannot contain blocking drift or missing checks.",
                path="/status",
            )
    return builder.result()


def _has_check(report: Mapping[str, Any], name: str) -> bool:
    return any(
        isinstance(check, Mapping) and check.get("name") == name
        for check in items(report.get("checks"))
    )


def _validate_report_checks(
    builder: ValidationBuilder, report: Mapping[str, Any]
) -> None:
    for offset, check in enumerate(items(report.get("checks"))):
        if not isinstance(check, Mapping):
            builder.error(
                "SDD-CONVERGENCE-CHECK-TYPE",
                "Convergence checks must be objects.",
                path=f"/checks/{offset}",
            )
            continue
        name = str(check.get("name") or f"check-{offset}")
        status = str(check.get("status", "INCOMPLETE")).upper()
        if status == "BLOCKED":
            builder.blocked(
                "SDD-CONVERGENCE-CHECK-BLOCKED",
                f"Convergence check '{name}' is blocked.",
                path=f"/checks/{offset}",
            )
        elif status == "FAIL":
            builder.error(
                "SDD-CONVERGENCE-CHECK-FAIL",
                f"Convergence check '{name}' failed.",
                path=f"/checks/{offset}",
            )
        elif status == "INCOMPLETE":
            builder.incomplete(
                "SDD-CONVERGENCE-CHECK-INCOMPLETE",
                f"Convergence check '{name}' is incomplete.",
                path=f"/checks/{offset}",
            )
        elif status != "PASS":
            builder.error(
                "SDD-CONVERGENCE-CHECK-STATUS",
                f"Convergence check '{name}' has invalid status '{status}'.",
                path=f"/checks/{offset}/status",
            )


def _validate_approved_hashes(
    builder: ValidationBuilder, context: Mapping[str, Any]
) -> None:
    hashes = (
        context.get("approved_hash_status")
        or context.get("approval_hashes")
        or context.get("approvals_status")
    )
    if hashes is None:
        return
    if not isinstance(hashes, Mapping):
        builder.error(
            "SDD-CONVERGENCE-APPROVAL-STATUS-TYPE",
            "Approved hash status must be an object.",
            path="/approved_hash_status",
        )
        return
    for artifact, value in hashes.items():
        matches = value
        if isinstance(value, Mapping):
            matches = value.get("matches")
            if matches is None and value.get("approved_sha256") and value.get("current_sha256"):
                matches = value.get("approved_sha256") == value.get("current_sha256")
        if matches is False:
            builder.blocked(
                "SDD-CONVERGENCE-APPROVED-DRIFT",
                f"Approved artifact '{artifact}' has drifted.",
                artifact_id=str(artifact),
                path="/approved_hash_status",
            )


def _validate_cross_artifact_coverage(
    builder: ValidationBuilder, context: Mapping[str, Any]
) -> None:
    spec = context.get("spec") or context.get("system_spec")
    plan = context.get("plan") or context.get("system_plan")
    design = context.get("design") or context.get("technical_design")
    if isinstance(spec, Mapping) and isinstance(plan, Mapping):
        requirements = {
            item_id(entry) for entry in items(spec.get("requirements")) if item_id(entry)
        }
        feature_requirements: set[str] = set()
        for feature in items(plan.get("features")):
            if isinstance(feature, Mapping):
                feature_requirements.update(
                    get_refs(feature, "requirement_ids", "requirements")
                )
        for requirement in sorted(requirements - feature_requirements):
            builder.error(
                "SDD-CONVERGENCE-REQ-NO-FEATURE",
                f"Requirement '{requirement}' has no feature.",
                artifact_id=requirement,
                path="/system_plan/features",
            )

    if isinstance(spec, Mapping) and isinstance(design, Mapping):
        requirement_ids = {
            item_id(entry) for entry in items(spec.get("requirements")) if item_id(entry)
        }
        source_refs: set[str] = set()
        for section in (
            "services",
            "entities",
            "responsibility_allocations",
            "api_contracts",
            "event_contracts",
            "data_contracts",
        ):
            for entry in items(design.get(section)):
                if isinstance(entry, Mapping):
                    source_refs.update(
                        get_refs(entry, "source_ids", "requirement_ids", "sources")
                    )
        for requirement in sorted(requirement_ids - source_refs):
            builder.error(
                "SDD-CONVERGENCE-REQ-NO-DESIGN",
                f"Requirement '{requirement}' has no technical-design trace.",
                artifact_id=requirement,
                path="/technical_design",
            )


validate_convergence_report = validate_convergence
