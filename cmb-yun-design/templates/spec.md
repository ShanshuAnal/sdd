---
schema-version: 1
stage: spec
project: example-project
status: draft
template: true
approved-by: ""
approved-at: ""
model-ref: model.md
---

# Product Specification

> Replace every example with behavior derived from the approved model. Keep WHAT separate from technical HOW. Set `template: false` after replacement.

## Scope

State the product behaviors covered by this specification and cite the approved model scope.

## Functional Requirements

| ID | Requirement | Source Model IDs | Priority |
|---|---|---|---|
| REQ-001 | The product shall let the requester submit a request containing every business-required fact. | ROLE-001, ACT-001, TASK-001, CMD-001, RULE-001, DOM-001, MOD-001 | Must |

## Non-Functional Requirements

| ID | Quality or Constraint | Measurement | Threshold | Source IDs |
|---|---|---|---|---|
| NFR-001 | A requester receives an observable submission outcome within the agreed response interval. | Elapsed time from accepted command to visible outcome. | Replace with an explicitly agreed measurable threshold. | CMD-001, RULE-001 |

## Acceptance Criteria

| ID | Requirement IDs | Given | When | Then |
|---|---|---|---|---|
| AC-001 | REQ-001 | A requester has supplied all required business facts. | The requester submits the request. | The request enters the submitted state and its outcome is visible. |
| AC-002 | NFR-001 | A valid submission is ready. | The requester submits it. | The visible outcome meets the agreed response threshold. |

## States

| ID | Name | Meaning | Entry Condition | Exit Condition |
|---|---|---|---|---|
| STATE-001 | Draft | The requester can still change request facts. | Request capture begins. | A valid submission command is accepted. |
| STATE-002 | Submitted | The request has been accepted for business evaluation. | TRANS-001 completes. | A later specified transition occurs. |

## Transitions

| ID | From | To | Trigger | Guard | Result | Requirement IDs |
|---|---|---|---|---|---|---|
| TRANS-001 | STATE-001 | STATE-002 | CMD-001 | RULE-001 is satisfied. | The submitted status becomes observable. | REQ-001 |

## Unknowns

| ID | Question | Blocking | Status | Resolution | Affects |
|---|---|---|---|---|---|
| UNK-101 | What measurable response threshold is explicitly required? | Yes | Open | Unresolved; obtain the threshold from an authoritative source. | NFR-001, AC-002 |

## Coverage

| Source ID | Covered By | Evidence Intent |
|---|---|---|
| ROLE-001 | REQ-001 | The actor can perform the required behavior. |
| ACT-001 | REQ-001 | The requirement realizes the activity. |
| TASK-001 | REQ-001 | The product supports the business task. |
| CMD-001 | REQ-001, TRANS-001 | The command causes observable behavior and a state transition. |
| RULE-001 | REQ-001, TRANS-001 | The behavior and guard enforce the business rule. |
| DOM-001 | REQ-001 | The requirement concerns the modeled concept. |
| MOD-001 | REQ-001 | The requirement belongs to the modeled capability. |
| REQ-001 | AC-001 | The acceptance criterion proves the functional behavior. |
| NFR-001 | AC-002 | The acceptance criterion proves the measurable quality. |
