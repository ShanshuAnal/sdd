# Technical Design

## Boundary: HOW

Design starts only from approved model and specification. It explains how the system will satisfy them without changing their business meaning. Any newly discovered business decision is an upstream issue, not a design convenience.

## D1: system architecture

Use [../templates/design.md](../templates/design.md) to define:

- `ARCH-*`: system context, boundaries, deployment/runtime shape, and cross-cutting architecture.
- `SVC-*`: service/component responsibility, owned domain modules, dependencies, and traced requirements.
- `ADR-*`: consequential decision, options, choice, rationale, consequences, and upstream trace.

The service dependency graph must be acyclic unless an explicitly reviewed architecture decision explains a controlled runtime cycle. The validator treats cycles as errors; represent bidirectional collaboration through a clearer boundary.

## D2: detailed design

Define only the elements required by traced behavior:

| Prefix | Meaning |
|---|---|
| `ENT-*` | Identity-bearing domain entity and lifecycle. |
| `VO-*` | Immutable value concept and invariants. |
| `REL-*` | Cardinality/ownership relationship. |
| `RESP-*` | Component or domain responsibility. |
| `ORM-*` | Persistence mapping and constraints. |
| `API-*` | Operation/contract, authorization boundary, input/output and failures. |
| `EVT-*` | Event producer/consumer, payload intent, delivery/idempotency expectations. |
| `DATA-*` | Data store/schema/retention/migration design. |

Each definition cites `REQ/NFR/AC` and, where relevant, another design ID. Do not create infrastructure merely because it is customary.

## Design decisions and unknowns

For alternatives with meaningful tradeoffs, create an `ADR-*`. If information is missing, create `UNK-*`; do not select a stack to make the document look complete. Identify security, privacy, failure, observability, migration, compatibility, and operational consequences where traced requirements make them relevant.

## Review gate

Check D1/D2 completeness, all trace links, dependency direction, interface/state consistency, and ADR consequences. Stop for review. `approve design` is a separate explicit invocation.
