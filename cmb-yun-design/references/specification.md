# Specification

## Boundary: WHAT only

The specification states observable behavior and measurable qualities. It does not choose services, frameworks, storage engines, APIs, event brokers, deployment products, or internal algorithms. Technology named by an authoritative constraint may be cited as a constraint, but flag it for human review rather than designing around it silently.

Create the specification only from an approved `model.md`. If the required behavior contradicts or extends the model, stop and return to model revision.

## Required definitions

Use [../templates/spec.md](../templates/spec.md):

| Definition | Contract |
|---|---|
| `REQ-*` | One testable functional behavior; source one or more model IDs. |
| `NFR-*` | A measurable quality/constraint with measurement and threshold. |
| `AC-*` | Given/When/Then acceptance criterion referencing exactly the requirement(s) it proves. |
| `STATE-*` | A business-observable lifecycle state, not a storage flag. |
| `TRANS-*` | From/to state, trigger, guard, result, and requirement IDs. |
| `UNK-*` | An unresolved specification fact, blocking status, and affected IDs. |

Avoid compound requirements joined by unrelated “and” clauses. Separate them so acceptance criteria can prove each behavior independently.

## Coverage rules

- Every `REQ-*` cites at least one `ROLE/ACT/TASK/CMD/RULE/DOM/MOD` ID.
- Every `NFR-*` cites a model source or an explicit external constraint.
- Every `REQ-*` and `NFR-*` has at least one `AC-*` or an explicit justified coverage note.
- Every transition endpoint is a defined `STATE-*`.
- Every `TRANS-*` cites the requirement(s) that require it.
- Error, denial, cancellation, retry-visible, and boundary behaviors are specified when relevant; do not invent their policies.

## Review gate

Present scope, requirements, acceptance coverage, state model, and unresolved questions. Stop for review. `approve spec` is a separate explicit invocation.
