---
schema-version: 1
stage: model
project: example-project
status: draft
template: true
approved-by: ""
approved-at: ""
---

# Business Model

> Replace the example project, prose, and every example row with sourced project facts. Keep the table shapes and stable-ID formats. Set `template: false` after replacement.

## Purpose and Scope

**Purpose:** Enable an identified actor to submit and track a business request.

**In scope:** Request capture, policy evaluation, and business-visible status.

**Out of scope:** Outcomes that the supplied requirements explicitly exclude.

**Sources:** List requirement files, user statements, and observable repository facts with precise locations.

## Actors and Goals

| ID | Actor | Goal | Source |
|---|---|---|---|
| ROLE-001 | Requester | Submit a valid business request and observe its outcome. | Replace with an authoritative source location. |

## Business Activities

| ID | Activity | Trigger | Outcome | Roles | Tasks | Source |
|---|---|---|---|---|---|---|
| ACT-001 | Submit request | Requester decides to request the business outcome. | A request is accepted for evaluation or rejected with a business reason. | ROLE-001 | TASK-001 | Replace with an authoritative source location. |

## Business Tasks

| ID | Task | Activity | Role | Description | Source |
|---|---|---|---|---|---|
| TASK-001 | Provide request details | ACT-001 | ROLE-001 | Supply the business information required by the stated policy. | Replace with an authoritative source location. |

## Business Commands

| ID | Command | Initiator | Task | Intended Result | Source |
|---|---|---|---|---|---|
| CMD-001 | Submit request | ROLE-001 | TASK-001 | Ask the business to evaluate a request. | Replace with an authoritative source location. |

## Business Rules

| ID | Rule | Applies To | Source |
|---|---|---|---|
| RULE-001 | A submitted request contains every business-required fact. | CMD-001, TASK-001 | Replace with an authoritative source location. |

## Domain Concepts

| ID | Term | Meaning | Business Evidence IDs | Source |
|---|---|---|---|---|
| DOM-001 | Business Request | A request by an authorized actor for the modeled outcome. | TASK-001, CMD-001, RULE-001 | Replace with an authoritative source location. |

## Business Modules

| ID | Module | Responsibility | Owns Concepts | Source |
|---|---|---|---|---|
| MOD-001 | Request Management | Own the business lifecycle of a request. | DOM-001 | Replace with an authoritative source location. |

## Unknowns

| ID | Question | Blocking | Status | Resolution | Affects |
|---|---|---|---|---|---|
| UNK-001 | Which stated business authority resolves exceptional requests? | Yes | Open | Unresolved; obtain an explicit answer. | RULE-001, MOD-001 |

## Traceability

| Source ID | Covered By | Rationale |
|---|---|---|
| ROLE-001 | ACT-001, TASK-001, CMD-001 | The actor initiates and performs the activity. |
| ACT-001 | TASK-001, CMD-001 | The task and command realize the activity. |
| RULE-001 | DOM-001, MOD-001 | The rule constrains the concept owned by the module. |
