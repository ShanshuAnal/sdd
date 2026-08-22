# Technical Modeling Methodology 1.0.0

## Purpose and precondition

Transform an approved system specification into traceable technical decisions. The approved model and specification are immutable inputs. A conflict blocks design and must not be “fixed” by silently editing an upstream artifact.

## D1 — Technical modeling

Perform these activities in order.

### 1. Microservice partition

Use business modules, requirements, and NFRs. Prefer the fewest services that achieve cohesive business responsibility and required availability, scalability, extensibility, and security. Account explicitly for consistency cost, network cost, operational complexity, and dependency direction. Do not map business modules one-to-one to services.

For each split record `why_split`, `why_not_merge`, `consistency_cost`, `network_cost`, applicable `scaling_reason` and `security_reason`, and alternatives. Reject cyclic service dependencies and favor gradual evolution.

### 2. Entity identification and relations

Map domain objects to entities only where business identity and lifecycle justify it.

- Same-lifecycle composition may use an owned collection or unique reference.
- Independent-lifecycle aggregation or association uses an ID reference, even inside one module.
- Many-to-many concepts become explicit relation entities.
- Cross-module relations always use IDs; direct object references and cross-service database foreign keys are forbidden.

Avoid aggregates that absorb independent lifecycles merely for convenience.

### 3. Responsibility allocation

Use business commands as the primary input. A behavior concerning one entity's own business state is an entity-method candidate. Same-module multi-entity behavior is a service-method candidate. Cross-module or cross-service coordination belongs to an application service. Do not mechanically map every command to an entity and do not label CRUD as domain behavior.

A domain service is discouraged. It is justified only when the behavior spans multiple entities, requires transactional consistency, and is itself an important business concept. Record `why_not_entity`, `why_not_application_service`, and `business_concept_evidence`.

### 4. ORM design

ORM decisions are permitted only during design. Persist a value object in one serialized column when its internals are not queried; flatten queried internals into the host table; use a separate table when the value is especially large. Physical tables do not redefine the domain model, and one entity may span multiple tables.

## D2 — Technical design

Describe system architecture, the Interfaces/Application/Domain/Infrastructure application layers, API contracts, event contracts, data contracts, and ADRs. Each decision must cite applicable `REQ-`, `AC-`, `CMD-`, or `DOM-` sources. Contracts identify behavior, compatibility, error semantics, and ownership without inventing business facts.

## Knowledge-rich, incremental design

Add only behavior with clear business semantics that is reusable and cohesively owned. Grow attributes when needed; do not manufacture “complete” entities with speculative fields and methods. Capture consequential alternatives in ADRs.

## Completion review

Check source references, service dependency acyclicity, entity and relation validity, cross-module boundaries, responsibility evidence, contract sources, ADR references, NFR coverage, and open unknowns. When a design choice contradicts approved WHAT, report `DESIGN BLOCKED`.

