---
schema-version: 1
stage: change
project: example-project
status: draft
template: true
change-id: CHG-001
earliest-stage: spec
created-at: ""
---

# Change Impact: CHG-001

> Copy to `changes/CHG-NNN/impact.md`, allocate the next unused change ID, and replace every example before editing baseline artifacts. Set `template: false` after replacement.

## Change Request

State the requested change verbatim or link to its authoritative source. Separate supplied facts from interpretations.

## Impact Analysis

| Area | Current Fact or ID | Requested Effect | Risk or Compatibility Impact | Evidence |
|---|---|---|---|---|
| Observable behavior | REQ-001 | Change one specified outcome without altering unrelated business meaning. | Existing acceptance behavior may require compatibility handling. | Replace with request/repository evidence. |

## Earliest Affected Stage

**Stage:** `spec`

**Rationale:** The example changes observable WHAT while preserving the approved business model. Replace this conclusion with evidence for the actual change.

## Stable ID Decisions

| ID | Decision | Reason | Replacement ID |
|---|---|---|---|
| REQ-001 | Preserve and modify | The requirement retains its identity but its stated behavior changes. | - |

## Affected Artifacts

| Artifact | Affected IDs | Required Update | Checkpoint Status |
|---|---|---|---|
| spec.md | REQ-001, AC-001 | Revise behavior and acceptance evidence. | Not Started |
| design.md | API-001, RESP-001 | Reconcile HOW after specification approval. | Blocked by spec approval |
| plan.md | F001, T002 | Update tasks, verification, and done conditions after design approval. | Blocked by design approval |

## Review Checkpoints

| Stage | Review Condition | Approval or Validation State |
|---|---|---|
| spec | Revised specification has no blocking unknowns and receives explicit approval. | Pending |
| design | Downstream design trace is updated and receives explicit approval. | Pending |
| plan | Downstream plan is validator-clean and marked validated. | Pending |

## Unknowns

| ID | Question | Blocking | Status | Resolution | Affects |
|---|---|---|---|---|---|
| UNK-401 | Which consumers rely on the current observable behavior? | Yes | Open | Unresolved; inspect repository usage and obtain stakeholder facts. | REQ-001, AC-001, API-001 |
