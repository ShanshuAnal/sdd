---
name: cmb-yun-design
description: Use when a greenfield or incremental software request needs disciplined business modeling, requirements specification, technical design, traceability, approval gates, or an executable design plan before implementation.
disable-model-invocation: true
allowed-tools: "Read Grep Glob Write Edit Bash(python *cmb-yun-design/scripts/validate_design_docs.py *)"
---

# CMB Yun Design

Turn requirements and repository facts into reviewed, traceable design documents. This is a manual design skill: it ends at a validated plan and never implements code.

## Invocation

Interpret `$ARGUMENTS` as:

```text
<operation> [source-or-notes] [--root <docs-root>]
```

Operations are `model`, `approve model`, `spec`, `approve spec`, `design`, `approve design`, `plan`, `change`, `status`, and `validate`. Default `<docs-root>` is `docs/cmb-yun-design/`. If the operation is absent or invalid, print this syntax and make no changes.

## Non-negotiable gates

1. Gather stated requirements and observable repository facts. Record uncertainty as `UNK-*`; never fill gaps with invented technology, business rules, prices, identities, or constraints.
2. Follow `model -> explicit approval -> spec -> explicit approval -> design -> explicit approval -> validated plan`.
3. An open blocking unknown stops promotion. A downstream document never silently changes an approved upstream fact; return to the earliest affected stage.
4. Approval exists only after the user explicitly invokes `approve <stage>`. Do not infer it from agreement, silence, earlier conversation, or a validator result. Record the invocation in frontmatter; the validator checks fields but cannot prove who approved.
5. Preserve stable IDs. References point upstream and every affected downstream artifact is updated after an upstream change.
6. Do not write application code, alter Git state, create worktrees, or begin implementation.

Read [references/workflow-and-traceability.md](references/workflow-and-traceability.md) for artifact layout, gate rules, status behavior, and trace conventions.

## Operation routing

| Operation | Required action and on-demand reference |
|---|---|
| `model` | Read repository/requirement facts, then [references/business-modeling.md](references/business-modeling.md). Create `model.md` from [templates/model.md](templates/model.md). Business only. |
| `approve model` | Validate model, reject open blocking unknowns, then mark approval only because this invocation is explicit. |
| `spec` | Require approved model. Read [references/specification.md](references/specification.md); create `spec.md` from [templates/spec.md](templates/spec.md). Describe WHAT, not HOW. |
| `approve spec` | Validate model/spec, reject blockers, then record explicit approval. |
| `design` | Require approved model/spec. Read [references/technical-design.md](references/technical-design.md); create `design.md` from [templates/design.md](templates/design.md). Cover D1 and D2 HOW. |
| `approve design` | Validate model/spec/design, reject blockers, then record explicit approval. |
| `plan` | Require all three approvals. Read [references/planning-and-superpowers-handoff.md](references/planning-and-superpowers-handoff.md); create `plan.md` from [templates/plan.md](templates/plan.md), validate it, and mark it `validated` only after a clean validation. |
| `change` | Read [references/incremental-design.md](references/incremental-design.md). This invocation only creates and presents `changes/CHG-*/impact.md` from [templates/change-impact.md](templates/change-impact.md), then stops. A later explicit `model`, `spec`, `design`, or `plan` invocation performs the first baseline edit. |
| `status` | Report artifact status, explicit approvals, open blocking unknowns, change impacts, earliest pending gate, and last validation outcome. Do not mutate files. |
| `validate` | Run the bundled validator for the requested stage or all stages; report every ERROR/WARNING and its stated limitations. |

Run validation from the project root:

```text
python <skill-directory>/scripts/validate_design_docs.py docs/cmb-yun-design --stage all
```

Fix errors at their owning stage. Warnings require review but do not by themselves prove a defect. Never describe validation as proof of semantic truth or human approval.

## Development handoff

Approved model/spec/design plus a rendered, validator-clean plan satisfy the Superpowers `brainstorming` and `writing-plans` prerequisites. Continue directly with `subagent-driven-development` **or** `executing-plans`, then `test-driven-development`, `systematic-debugging` as needed, `requesting-code-review`, `verification-before-completion`, and `finishing-a-development-branch`.

If implementation exposes a design problem, stop implementation and return to the corresponding earliest SDD stage.

## Out of scope

This skill does not provide code implementation, Git/worktree operations, Runtime approvals, hashes, locks, guards, evidence collection, runtime verification, convergence, or change merging.
