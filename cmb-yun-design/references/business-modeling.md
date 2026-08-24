# Business Modeling

## Boundary

The model is the business truth the product must support. It contains actors, goals, activities, tasks, commands, policies, domain language, module boundaries, scope, and unknowns. It contains no implementation choices. A `ROLE-*` is any business actor: a human, an external organization/system, or an automated actor acting on behalf of the business.

Do not introduce programming languages, frameworks, databases, protocols, cloud products, tokens, deployment topology, class names, table schemas, or technical architecture. If a requirement source explicitly imposes a technology, record it as an input constraint/unknown for later design review rather than translating it into the business model.

## Fact gathering

Classify each input before modeling:

| Class | Treatment |
|---|---|
| Stated requirement | Preserve meaning and cite its source location or user statement. |
| Observable repository fact | Record only what files/configuration demonstrate. |
| Business decision | Include only when explicitly supplied or explicitly resolved by the user. |
| Missing or ambiguous fact | Create `UNK-*`; never guess. |

Common inventions to avoid include pricing, refund windows, roles, approval authority, authentication policy, currencies, tax rules, inventory rules, and non-stated quality targets.

## Model construction

Use [../templates/model.md](../templates/model.md) and fill it in this order:

1. Purpose, in-scope outcomes, out-of-scope outcomes, and source facts.
2. `ROLE-*` actors and their business goals.
3. `ACT-*` end-to-end business activities, each linked to its participating `ROLE-*` and constituent `TASK-*` entries.
4. `TASK-*` business work within activities. Include background, scheduled, externally initiated, exception-handling, and UI-hidden work when the facts require it; a task is not limited to a visible user interaction.
5. `CMD-*` business intents that change the domain.
6. `RULE-*` policies and invariants, with sources.
7. `DOM-*` ubiquitous-language concepts.
8. `MOD-*` cohesive business capabilities and ownership.
9. `UNK-*` gaps, including whether each blocks promotion.
10. Explicit model-to-model trace coverage.

The business relationship chain is structural, not implied by prose:

| Definition | Required links |
|---|---|
| `ACT-*` | At least one `TASK-*` and one `ROLE-*` |
| `TASK-*` | Its owning `ACT-*` and performing/responsible `ROLE-*` |
| `CMD-*` | The `TASK-*` that issues or requires the intent |
| `RULE-*` | At least one affected `CMD-*` or `TASK-*` |
| `DOM-*` | At least one business-evidence `TASK-*`, `CMD-*`, or `RULE-*` |
| `MOD-*` | The owned `DOM-*` concepts |

## Review gate

Before presenting the model:

- Every statement is traceable to a source fact or labeled unknown.
- Activities and every downstream business definition contain the required explicit relationship IDs above.
- Business language does not embed a technical solution.
- Scope exclusions are explicit.
- Open blocking unknowns are highlighted first.

End with a model review request. Do not proceed to specification in the same invocation.
