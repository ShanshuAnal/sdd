"""Filesystem orchestration around pure deterministic artifact validators."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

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
from sdd.validators.schema import validate_packaged_schema

from .approvals import check_approved_drift
from .evidence import load_provenanced_evidence
from .io import read_json, resolve_within
from .planning import effective_feature_paths, feature_path


ARTIFACT_PATHS = {
    "model": ".sdd/artifacts/business-model.json",
    "spec": ".sdd/artifacts/system-spec.json",
    "design": ".sdd/artifacts/technical-design.json",
    "plan": ".sdd/artifacts/system-plan.json",
}


def _missing(kind: str, path: Path) -> ValidationResult:
    return ValidationResult(
        ValidationStatus.INCOMPLETE,
        [
            Issue(
                code="SDD-ARTIFACT-MISSING",
                severity="WARNING",
                artifact_id=None,
                message=f"Canonical {kind} artifact is missing",
                path=str(path),
            )
        ],
    )


def _load_if_present(root: Path, kind: str) -> object | None:
    path = resolve_within(root, ARTIFACT_PATHS[kind])
    if not path.exists():
        return None
    return read_json(path)


def _with_drift(root: Path, result: ValidationResult) -> ValidationResult:
    drift = check_approved_drift(root)
    if not drift:
        return result
    issue = Issue(
        code="SDD-APPROVED-ARTIFACT-DRIFT",
        severity="ERROR",
        artifact_id=None,
        message=f"APPROVED ARTIFACT DRIFT: {', '.join(sorted(drift))}",
        path=".sdd/approvals.json",
        related_ids=tuple(sorted(drift)),
    )
    return ValidationResult(ValidationStatus.BLOCKED, [*result.issues, issue])


def _with_schema(
    kind: str,
    document: object,
    semantic: Callable[[], ValidationResult],
    *,
    artifact_id: str | None = None,
) -> ValidationResult:
    """Combine the packaged canonical schema with semantic validation."""

    # Keep schema evaluation first: malformed structures still yield canonical
    # SDD-SCHEMA-* issues even if the semantic validator also rejects them.
    schema = validate_packaged_schema(document, kind, artifact_id=artifact_id)
    return ValidationResult.combine(schema, semantic())


def _load_feature_document(root: Path, feature_id: str) -> tuple[Path, object | None]:
    path = feature_path(root, feature_id)
    return path, read_json(path) if path.exists() else None


def validate_artifact(
    project_root: Path | str,
    kind: str,
    identifier: str | None = None,
) -> ValidationResult:
    root = Path(project_root).resolve()
    from .changes import active_change_scope, effective_change_artifact, is_change_scope

    if is_change_scope(root):
        root = root.parents[2]
    change_scope = active_change_scope(root)
    normalized = kind.replace("_", "-").lower()
    aliases = {
        "business-model": "model",
        "system-spec": "spec",
        "technical-design": "design",
        "system-plan": "plan",
    }
    normalized = aliases.get(normalized, normalized)

    if normalized == "change":
        from .changes import change_root

        scope = change_root(root, identifier) if identifier else change_scope
        if scope is None:
            raise ValueError("Change id is required when no change is active")
        manifest_path = scope / "change.json"
        if not manifest_path.exists():
            return _missing("change", manifest_path)
        manifest = read_json(manifest_path)
        change_id = identifier or scope.name
        return _with_drift(
            root,
            validate_packaged_schema(
                manifest,
                "change",
                artifact_id=change_id,
            ),
        )

    def context_document(stage: str) -> object | None:
        if change_scope is None:
            return _load_if_present(root, stage)
        try:
            return effective_change_artifact(root, stage)
        except (FileNotFoundError, ValueError):
            # The target artifact receives its own schema diagnostics.  A
            # malformed prerequisite is treated as unavailable context here.
            return None

    model = (
        context_document("model")
        if normalized in {"spec", "design", "convergence"}
        else None
    )
    spec = (
        context_document("spec")
        if normalized in {"design", "plan", "feature", "convergence"}
        else None
    )
    design = (
        context_document("design")
        if normalized in {"feature", "convergence"}
        else None
    )

    if normalized in ARTIFACT_PATHS:
        path = (
            change_scope / "artifacts" / Path(ARTIFACT_PATHS[normalized]).name
            if change_scope is not None
            else root / ARTIFACT_PATHS[normalized]
        )
        present = path.exists()
        if change_scope is None:
            document = _load_if_present(root, normalized)
        else:
            delta_path = path.with_name(f"{path.stem}.delta.json")
            if path.exists() and delta_path.exists():
                # Preserve the change-scope invariant and its explicit error.
                document = effective_change_artifact(
                    root, normalized, require_local=True
                )
            elif path.exists():
                document = read_json(path)
            elif delta_path.exists():
                present = True
                try:
                    document = effective_change_artifact(
                        root, normalized, require_local=True
                    )
                except ValueError:
                    # A non-object merge patch replaces the whole document;
                    # feed that value to the canonical schema type gate.
                    document = read_json(delta_path)
            else:
                document = None
        if not present:
            return _missing(normalized, path)
        if normalized == "model":
            semantic = lambda: validate_model(document)  # type: ignore[arg-type]
        elif normalized == "spec":
            semantic = lambda: validate_spec(document, model)  # type: ignore[arg-type]
        elif normalized == "design":
            semantic = lambda: validate_design(document, spec, model)  # type: ignore[arg-type]
        else:
            semantic = lambda: validate_plan(document, spec)  # type: ignore[arg-type]
        return _with_drift(
            root,
            _with_schema(normalized, document, semantic, artifact_id=normalized),
        )

    if normalized == "feature":
        if not identifier:
            raise ValueError("Feature id is required")
        path, feature = _load_feature_document(root, identifier)
        if not path.exists():
            return _missing("feature", path)
        return _with_drift(
            root,
            _with_schema(
                "feature",
                feature,
                lambda: validate_feature(feature, spec, design),  # type: ignore[arg-type]
                artifact_id=identifier,
            ),
        )

    if normalized == "verification":
        if not identifier:
            raise ValueError("Feature id is required")
        report_path = (
            change_scope / "verification" / f"{identifier}.json"
            if change_scope is not None
            else root / ".sdd" / "verification" / f"{identifier}.json"
        )
        if not report_path.exists():
            return _missing("verification", report_path)
        report = read_json(report_path)
        _, feature = _load_feature_document(root, identifier)
        trace_path = (
            change_scope / "traceability.json"
            if change_scope is not None
            else root / ".sdd" / "traceability.json"
        )
        trace = read_json(trace_path) if trace_path.exists() else None
        evidence_root = change_scope if change_scope is not None else root
        return _with_drift(
            root,
            _with_schema(
                "verification",
                report,
                lambda: validate_verification(
                    report,  # type: ignore[arg-type]
                    feature,  # type: ignore[arg-type]
                    load_provenanced_evidence(
                        evidence_root,
                        feature,  # type: ignore[arg-type]
                        feature_id=identifier,
                    )[0],
                    trace,
                ),
                artifact_id=f"VERIFICATION-{identifier}",
            ),
        )

    if normalized == "convergence":
        report_path = (
            change_scope / "convergence" / "report.json"
            if change_scope is not None
            else root / ".sdd" / "convergence" / "report.json"
        )
        if not report_path.exists():
            return _missing("convergence", report_path)
        plan = context_document("plan")
        trace_path = (
            change_scope / "traceability.json"
            if change_scope is not None
            else root / ".sdd" / "traceability.json"
        )
        trace = read_json(trace_path) if trace_path.exists() else None
        from .approvals import check_all_approvals

        approval_statuses = check_all_approvals(root)
        context = {
            "model": model,
            "spec": spec,
            "design": design,
            "plan": plan,
            "trace": trace,
            "approved_hash_status": {
                stage: not bool(value.get("drift"))
                for stage, value in approval_statuses.items()
            },
        }
        return _with_drift(root, validate_convergence(read_json(report_path), context))
    raise ValueError(f"Unknown validation kind: {kind}")


def validate_all(project_root: Path | str) -> dict[str, object]:
    root = Path(project_root).resolve()
    from .changes import active_change_scope, is_change_scope

    if is_change_scope(root):
        root = root.parents[2]
    change_scope = active_change_scope(root)
    results: dict[str, ValidationResult] = {}
    for kind in ("model", "spec", "design", "plan"):
        results[kind] = validate_artifact(root, kind)
    identifiers = set(effective_feature_paths(root))
    for identifier in sorted(identifiers):
        results[f"feature:{identifier}"] = validate_artifact(root, "feature", identifier)
        verification_path = (
            change_scope / "verification" / f"{identifier}.json"
            if change_scope is not None
            else root / ".sdd" / "verification" / f"{identifier}.json"
        )
        if verification_path.exists():
            results[f"verification:{identifier}"] = validate_artifact(root, "verification", identifier)
    convergence_path = (
        change_scope / "convergence" / "report.json"
        if change_scope is not None
        else root / ".sdd" / "convergence" / "report.json"
    )
    if convergence_path.exists():
        results["convergence"] = validate_artifact(root, "convergence")
    if change_scope is not None:
        results[f"change:{change_scope.name}"] = validate_artifact(
            root, "change", change_scope.name
        )

    statuses = [result.status for result in results.values()]
    if ValidationStatus.BLOCKED in statuses:
        status = ValidationStatus.BLOCKED
    elif ValidationStatus.FAIL in statuses:
        status = ValidationStatus.FAIL
    elif ValidationStatus.INCOMPLETE in statuses:
        status = ValidationStatus.INCOMPLETE
    else:
        status = ValidationStatus.PASS
    return {
        "status": status.value,
        "results": {name: result.to_dict() for name, result in results.items()},
        "issues": [issue.to_dict() for result in results.values() for issue in result.issues],
    }
