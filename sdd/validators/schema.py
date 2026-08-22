"""Dependency-free validation for the JSON Schema subset packaged by SDD.

The Harness intentionally has no third-party runtime dependencies.  This
module implements the Draft 2020-12 keywords used by the seven bundled
schemas and turns every violation into the same :class:`Issue` model used by
the semantic validators.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
import json
import math
import re
from typing import Any

from .common import Issue, ValidationResult, ValidationStatus


DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"

SCHEMA_FILENAMES = {
    "model": "business-model.schema.json",
    "spec": "system-spec.schema.json",
    "design": "technical-design.schema.json",
    "plan": "system-plan.schema.json",
    "feature": "feature.schema.json",
    "verification": "verification.schema.json",
    "change": "change.schema.json",
}


@dataclass(frozen=True)
class SchemaViolation:
    path: str
    keyword: str
    message: str

    def render(self) -> str:
        return f"{self.path}: {self.message}"


def _json_equal(left: object, right: object) -> bool:
    """JSON-value equality, keeping booleans distinct from JSON numbers."""

    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if isinstance(left, float) and math.isnan(left):
            return isinstance(right, float) and math.isnan(right)
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _json_equal(left_item, right_item)
            for left_item, right_item in zip(left, right, strict=True)
        )
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _json_equal(left[key], right[key]) for key in left
        )
    return left == right


class Draft202012SubsetValidator:
    """Validate exactly the Draft 2020-12 keyword subset used by SDD."""

    def __init__(self, schema: dict[str, Any]) -> None:
        self.schema = schema

    def errors(self, instance: object) -> list[str]:
        """Compatibility-friendly rendered error messages."""

        return [item.render() for item in self.violations(instance)]

    def violations(self, instance: object) -> list[SchemaViolation]:
        return self._violations(instance, self.schema, "$", set())

    def _resolve_reference(self, reference: str) -> object:
        if reference == "#":
            return self.schema
        if not reference.startswith("#/"):
            raise ValueError(
                f"Only local JSON Pointer references are supported: {reference}"
            )
        current: object = self.schema
        for raw_token in reference[2:].split("/"):
            token = raw_token.replace("~1", "/").replace("~0", "~")
            if not isinstance(current, dict) or token not in current:
                raise ValueError(f"Unresolvable schema reference: {reference}")
            current = current[token]
        return current

    @staticmethod
    def _child_path(path: str, key: object) -> str:
        token = str(key).replace("~", "~0").replace("/", "~1")
        return f"{path}/{token}"

    @staticmethod
    def _matches_type(instance: object, expected: str) -> bool:
        if expected == "null":
            return instance is None
        if expected == "boolean":
            return isinstance(instance, bool)
        if expected == "object":
            return isinstance(instance, dict)
        if expected == "array":
            return isinstance(instance, list)
        if expected == "string":
            return isinstance(instance, str)
        if expected == "integer":
            return isinstance(instance, int) and not isinstance(instance, bool)
        if expected == "number":
            return isinstance(instance, (int, float)) and not isinstance(instance, bool)
        raise ValueError(f"Unsupported JSON Schema type: {expected}")

    @staticmethod
    def _failure(path: str, keyword: str, message: str) -> SchemaViolation:
        return SchemaViolation(path=path, keyword=keyword, message=message)

    def _violations(
        self,
        instance: object,
        schema: object,
        path: str,
        reference_stack: set[int],
    ) -> list[SchemaViolation]:
        if schema is True:
            return []
        if schema is False:
            return [self._failure(path, "falseSchema", "rejected by false schema")]
        if not isinstance(schema, dict):
            raise TypeError(f"Schema at {path} must be an object or boolean")

        result: list[SchemaViolation] = []
        reference = schema.get("$ref")
        if reference is not None:
            if not isinstance(reference, str):
                raise TypeError(f"$ref at {path} must be a string")
            resolved = self._resolve_reference(reference)
            marker = id(resolved)
            if marker in reference_stack:
                raise ValueError(f"Recursive schema reference is unsupported: {reference}")
            result.extend(
                self._violations(
                    instance,
                    resolved,
                    path,
                    reference_stack | {marker},
                )
            )

        any_of = schema.get("anyOf")
        if any_of is not None:
            if not isinstance(any_of, list):
                raise TypeError(f"anyOf at {path} must be an array")
            matches = sum(
                not self._violations(instance, branch, path, reference_stack)
                for branch in any_of
            )
            if matches == 0:
                result.append(
                    self._failure(path, "anyOf", "does not match any anyOf branch")
                )

        one_of = schema.get("oneOf")
        if one_of is not None:
            if not isinstance(one_of, list):
                raise TypeError(f"oneOf at {path} must be an array")
            matches = sum(
                not self._violations(instance, branch, path, reference_stack)
                for branch in one_of
            )
            if matches != 1:
                result.append(
                    self._failure(
                        path,
                        "oneOf",
                        f"matches {matches} oneOf branches; expected exactly 1",
                    )
                )

        expected_type = schema.get("type")
        if expected_type is not None:
            expected_types = (
                [expected_type] if isinstance(expected_type, str) else expected_type
            )
            if not isinstance(expected_types, list) or not all(
                isinstance(item, str) for item in expected_types
            ):
                raise TypeError(f"type at {path} must be a string or string array")
            if not any(
                self._matches_type(instance, item) for item in expected_types
            ):
                result.append(
                    self._failure(
                        path,
                        "type",
                        f"expected type {' or '.join(expected_types)}, "
                        f"found {type(instance).__name__}",
                    )
                )
                return result

        if "enum" in schema:
            choices = schema["enum"]
            if not isinstance(choices, list):
                raise TypeError(f"enum at {path} must be an array")
            if not any(_json_equal(instance, choice) for choice in choices):
                result.append(
                    self._failure(
                        path,
                        "enum",
                        f"value {instance!r} is not in enum {choices!r}",
                    )
                )

        if isinstance(instance, str):
            minimum_length = schema.get("minLength")
            if minimum_length is not None and len(instance) < minimum_length:
                result.append(
                    self._failure(
                        path,
                        "minLength",
                        f"string length {len(instance)} is below minLength {minimum_length}",
                    )
                )
            pattern = schema.get("pattern")
            if pattern is not None and re.search(pattern, instance) is None:
                result.append(
                    self._failure(
                        path,
                        "pattern",
                        f"{instance!r} does not match pattern {pattern!r}",
                    )
                )

        if isinstance(instance, list):
            minimum_items = schema.get("minItems")
            if minimum_items is not None and len(instance) < minimum_items:
                result.append(
                    self._failure(
                        path,
                        "minItems",
                        f"array length {len(instance)} is below minItems {minimum_items}",
                    )
                )
            if schema.get("uniqueItems") is True:
                for index, item in enumerate(instance):
                    if any(
                        _json_equal(item, previous) for previous in instance[:index]
                    ):
                        result.append(
                            self._failure(
                                self._child_path(path, index),
                                "uniqueItems",
                                "duplicate array item",
                            )
                        )
            if "items" in schema:
                item_schema = schema["items"]
                for index, item in enumerate(instance):
                    result.extend(
                        self._violations(
                            item,
                            item_schema,
                            self._child_path(path, index),
                            reference_stack,
                        )
                    )

        if isinstance(instance, dict):
            minimum_properties = schema.get("minProperties")
            if minimum_properties is not None and len(instance) < minimum_properties:
                result.append(
                    self._failure(
                        path,
                        "minProperties",
                        f"object has {len(instance)} properties; "
                        f"minProperties is {minimum_properties}",
                    )
                )

            required = schema.get("required", [])
            if not isinstance(required, list):
                raise TypeError(f"required at {path} must be an array")
            for key in required:
                if key not in instance:
                    result.append(
                        self._failure(
                            self._child_path(path, key),
                            "required",
                            "required property is missing",
                        )
                    )

            properties = schema.get("properties", {})
            if not isinstance(properties, dict):
                raise TypeError(f"properties at {path} must be an object")
            for key, child_schema in properties.items():
                if key in instance:
                    result.extend(
                        self._violations(
                            instance[key],
                            child_schema,
                            self._child_path(path, key),
                            reference_stack,
                        )
                    )

            additional = schema.get("additionalProperties", True)
            for key in instance.keys() - properties.keys():
                child_path = self._child_path(path, key)
                if additional is False:
                    result.append(
                        self._failure(
                            child_path,
                            "additionalProperties",
                            "additional property is not allowed",
                        )
                    )
                elif isinstance(additional, dict):
                    result.extend(
                        self._violations(
                            instance[key],
                            additional,
                            child_path,
                            reference_stack,
                        )
                    )
                elif additional is not True:
                    raise TypeError(
                        f"additionalProperties at {path} must be boolean or an object"
                    )
        return result


# Compatibility name retained for the existing schema contract tests.
MiniDraft202012Validator = Draft202012SubsetValidator


@lru_cache(maxsize=None)
def load_packaged_schema(filename: str) -> dict[str, Any]:
    if filename not in SCHEMA_FILENAMES.values():
        raise ValueError(f"Unknown packaged schema: {filename}")
    resource = files("sdd.resources.schemas").joinpath(filename)
    value = json.loads(resource.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(f"Schema {filename} must contain an object")
    if value.get("$schema") != DRAFT_2020_12:
        raise ValueError(f"Schema {filename} is not Draft 2020-12")
    return value


def validate_packaged_schema(
    instance: object,
    kind: str,
    *,
    artifact_id: str | None = None,
) -> ValidationResult:
    normalized = kind.strip().lower().replace("_", "-")
    aliases = {
        "business-model": "model",
        "system-spec": "spec",
        "technical-design": "design",
        "system-plan": "plan",
    }
    normalized = aliases.get(normalized, normalized)
    filename = SCHEMA_FILENAMES.get(normalized)
    if filename is None:
        raise ValueError(f"No packaged schema for artifact kind: {kind}")
    violations = Draft202012SubsetValidator(
        load_packaged_schema(filename)
    ).violations(instance)
    issues = [
        Issue(
            code="SDD-SCHEMA-"
            + re.sub(r"(?<!^)(?=[A-Z])", "-", item.keyword).upper(),
            severity="ERROR",
            artifact_id=artifact_id,
            message=f"{filename}: {item.message}",
            path="/" if item.path == "$" else item.path[1:],
            related_ids=(),
        )
        for item in violations
    ]
    return ValidationResult(
        ValidationStatus.FAIL if issues else ValidationStatus.PASS,
        issues,
    )


__all__ = [
    "DRAFT_2020_12",
    "Draft202012SubsetValidator",
    "MiniDraft202012Validator",
    "SCHEMA_FILENAMES",
    "SchemaViolation",
    "load_packaged_schema",
    "validate_packaged_schema",
]
