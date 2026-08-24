# Workflow and Traceability

## Artifact layout

Use this fixed layout under the selected docs root:

```text
model.md
spec.md
design.md
plan.md
changes/
  CHG-001/
    impact.md
```

Copy the matching template, replace every example value/row with project facts, and set `template: false`. Do not retain example statements as project decisions.

## Greenfield workflow

1. Read user-provided sources and inspect only relevant repository facts.
2. Create `model.md`; expose unknowns and stop at the model review gate.
3. On explicit `approve model`, validate and record approval metadata.
4. Create `spec.md`; stop at the specification review gate.
5. On explicit `approve spec`, validate and record approval metadata.
6. Create `design.md`; stop at the design review gate.
7. On explicit `approve design`, validate and record approval metadata.
8. Create `plan.md`, run validation, resolve errors, then set plan status to `validated` and rerun validation.
9. Present the Superpowers handoff; do not implement.

Never combine unreviewed model, spec, design, and plan into one answer.

## Approval contract

For `model`, `spec`, and `design`:

- Initial `status` is `draft`.
- Only explicit `approve <stage>` changes it to `approved`.
- Record `approved-by: explicit-user-invocation` and an ISO-8601 `approved-at` timestamp.
- Run validation before approval. Any open blocking `UNK-*` or validation error prevents approval.
- A machine can verify that approval fields exist; it cannot verify identity, intent, or authority. Say this plainly.

Plan has no human approval operation. Its state changes from `draft` to `validated` only after the validator reports zero errors and required upstream approvals are present.

## Stable IDs and definitions

Define an ID once in the first `ID` column of its owning table. Refer to it without redefining it. IDs are permanent within the project:

| Stage | Definition prefixes |
|---|---|
| Model | `ROLE-*`, `ACT-*`, `TASK-*`, `CMD-*`, `RULE-*`, `DOM-*`, `MOD-*`, `UNK-*` |
| Spec | `REQ-*`, `NFR-*`, `AC-*`, `STATE-*`, `TRANS-*`, additional `UNK-*` |
| Design | `ARCH-*`, `SVC-*`, `ENT-*`, `VO-*`, `REL-*`, `RESP-*`, `ORM-*`, `API-*`, `EVT-*`, `DATA-*`, `ADR-*`, additional `UNK-*` |
| Plan | `F001`, `T001`, additional `UNK-*` |
| Change | `CHG-001`; affected IDs remain unchanged unless their meaning is intentionally replaced |

Use three decimal digits. Plan IDs omit the hyphen. Never renumber unchanged entries for presentation.

## Trace direction

The minimum trace chain is:

```text
ROLE/ACT/TASK/CMD/RULE/DOM/MOD
  -> REQ/NFR -> AC and STATE/TRANS
  -> ARCH/SVC/ENT/VO/REL/RESP/ORM/API/EVT/DATA/ADR
  -> F001 -> T001 -> expected paths, TDD steps, verification, done condition
```

Every non-model definition carries upstream IDs in its trace/source column. A trace is not prose resemblance; it is an explicit ID list.

## Unknowns and conflicts

Each unknown defines question, blocking flag, status, resolution, and affected IDs/stage. `Blocking=Yes` with `Status=Open` stops the current promotion. If facts conflict, record the conflict and return to the earliest artifact that owns the disputed statement. Never patch a downstream artifact to conceal an upstream conflict.

## Status output

For `status`, report:

| Item | Report |
|---|---|
| Baseline artifacts | missing/draft/approved/validated |
| Approval evidence | recorded frontmatter only; include identity limitation |
| Blocking unknowns | ID, owning file, question, affected stage |
| Changes | CHG ID, earliest stage, affected files, checkpoint state |
| Next action | exactly one earliest legal operation |
| Validation | last command run in this session and error/warning counts; otherwise `not run` |
