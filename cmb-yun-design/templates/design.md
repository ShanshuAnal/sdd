---
schema-version: 1
stage: design
project: example-project
status: draft
template: true
approved-by: ""
approved-at: ""
model-ref: model.md
spec-ref: spec.md
---

# Technical Design

> Replace all example choices with justified decisions traced to approved model/spec facts. Keep D1 and D2 sections distinct. Set `template: false` after replacement.

## Design Inputs

List approved artifact versions, repository constraints, authoritative technical constraints, and unresolved inputs.

## D1 System Architecture

| ID | Concern | Decision | Trace IDs |
|---|---|---|---|
| ARCH-001 | Request processing boundary | Place submission orchestration behind one explicit application boundary. | REQ-001, NFR-001, AC-001, AC-002 |

## D1 Services

| ID | Service or Component | Responsibility | Owns Modules | Depends On | Trace IDs |
|---|---|---|---|---|---|
| SVC-001 | Request Application Component | Coordinate validation, state transition, and outcome reporting. | MOD-001 | - | ARCH-001, REQ-001, NFR-001, AC-001, AC-002 |

## D2 Data Design

| ID | Kind | Name | Definition or Mapping | Trace IDs |
|---|---|---|---|---|
| ENT-001 | Entity | Business Request | Identity-bearing request with an explicit lifecycle. | DOM-001, REQ-001, STATE-001, STATE-002 |
| VO-001 | Value Object | Request Facts | Validated immutable facts required by the business rule. | RULE-001, REQ-001 |
| REL-001 | Relationship | Request contains facts | ENT-001 owns one VO-001 value set. | REQ-001 |
| DATA-001 | Data Design | Request persistence | Persist identity, validated facts, lifecycle state, and migration constraints. | ENT-001, VO-001, REQ-001, NFR-001 |

## D2 Responsibilities and Mapping

| ID | Owner | Responsibility or Mapping | Trace IDs |
|---|---|---|---|
| RESP-001 | SVC-001 | Validate command facts, apply the transition, and return the observable outcome. | REQ-001, AC-001, TRANS-001 |
| ORM-001 | ENT-001 | Map request identity, facts, and state while preserving domain invariants. | DATA-001, REQ-001, TRANS-001 |

## D2 Interfaces and Events

| ID | Kind | Producer or Endpoint | Consumer | Contract or Payload Intent | Trace IDs |
|---|---|---|---|---|---|
| API-001 | Operation | Submission boundary | SVC-001 | Accept request facts and return the specified observable outcome/failure. | REQ-001, NFR-001, AC-001, AC-002 |
| EVT-001 | Domain Event | ENT-001 | SVC-001 | Announce that the specified submission transition completed, with stable request identity. | TRANS-001, REQ-001 |

## Architecture Decisions

| ID | Decision | Alternatives | Rationale | Consequences | Trace IDs |
|---|---|---|---|---|---|
| ADR-001 | Keep submission state changes behind SVC-001. | Allow callers to change persistence state directly. | Centralized responsibility preserves RULE-001 and TRANS-001. | Callers depend on the explicit application contract. | ARCH-001, REQ-001, TRANS-001 |

## Unknowns

| ID | Question | Blocking | Status | Resolution | Affects |
|---|---|---|---|---|---|
| UNK-201 | Which repository-supported implementation constraints govern ARCH-001? | Yes | Open | Unresolved; inspect authoritative project configuration or ask the user. | ARCH-001, SVC-001, DATA-001 |

## Traceability

| Source ID | Covered By | Design Evidence |
|---|---|---|
| REQ-001 | ARCH-001, SVC-001, ENT-001, RESP-001, API-001 | Architecture, domain, responsibility, and interface realize the behavior. |
| NFR-001 | ARCH-001, SVC-001, DATA-001, API-001 | The design exposes places to meet and measure the quality. |
| AC-001 | SVC-001, RESP-001, API-001 | The design provides an observable acceptance path. |
| AC-002 | SVC-001, API-001 | The operation boundary exposes the measurable outcome. |
