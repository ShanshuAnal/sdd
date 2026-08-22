# Design Policy 1.0.0

- Design begins only from an approved specification. HOW is allowed, but approved business and specification facts cannot be changed.
- Minimize service count, reject cyclic service dependencies, and record the costs and alternatives of every material split.
- Independent or cross-module lifecycles use ID references. Direct cross-module object references and cross-service database foreign keys are forbidden.
- Allocate behavior by business responsibility; domain services require explicit multi-entity, consistency, and business-concept evidence.
- Every service, responsibility, contract, persistence decision, and ADR cites applicable approved sources.
- A disagreement with approved WHAT blocks design and is reported to a human.

