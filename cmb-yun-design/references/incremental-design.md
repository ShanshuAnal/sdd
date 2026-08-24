# Incremental Design

## First artifact: change impact

For any change to an existing product, create `changes/CHG-NNN/impact.md` from [../templates/change-impact.md](../templates/change-impact.md) before editing model/spec/design/plan. Choose the next unused CHG ID; never reuse or renumber one.

Record the request as stated, repository facts, affected stable IDs, unknowns, compatibility/data/operational effects, and the earliest affected stage.

The `change` invocation ends here: present the completed impact document and **STOP without editing `model.md`, `spec.md`, `design.md`, or `plan.md`**. Baseline work begins only on a later explicit invocation of the identified earliest stage (`model`, `spec`, `design`, or `plan`). User approval of the impact document does not implicitly invoke that stage.

## Earliest affected stage

Use the earliest true ownership boundary:

| Change changes… | Earliest stage |
|---|---|
| Business actor, goal, activity, task, command, rule, domain meaning, module, or scope | `model` |
| Observable behavior, requirement, quality threshold, acceptance criterion, state, or transition | `spec` |
| Architecture, service responsibility, data/API/event design, mapping, or technical decision without changing WHAT | `design` |
| Sequencing, dependencies, expected paths, TDD steps, verification, or done condition only | `plan` |

When uncertain between two stages, use the earlier stage and record an `UNK-*`.

## Stable-ID policy

- Preserve IDs whose meaning is unchanged, even if wording improves.
- Modify the existing definition when its meaning evolves and record the change in the impact document.
- Retire rather than reuse an ID whose meaning is removed; note replacements explicitly.
- Allocate a new ID for genuinely new meaning.
- Never renumber unaffected rows to close gaps.

## Downstream update sequence

On a later explicit stage invocation, start at the earliest affected stage:

1. Update that artifact while preserving unaffected IDs.
2. Stop at its human review/approval gate when it is model, spec, or design.
3. Update every downstream trace, coverage row, state/transition, design element, feature, and task affected by the changed IDs.
4. Re-run validation at each checkpoint.
5. Record each reviewed artifact and remaining downstream work in `impact.md`.
6. Complete with a newly validated plan and Superpowers handoff; do not implement code.

An existing approval is invalidated for a materially changed approved artifact: set it to `draft`, clear prior approval fields, and require a new explicit approval invocation. Unaffected upstream approvals remain recorded.

## Incremental review output

Present impact before proposing a solution:

- change ID and request;
- earliest affected stage and rationale;
- preserved, modified, retired, and added IDs;
- affected requirements and acceptance criteria;
- affected downstream artifacts and checkpoints;
- blocking unknowns and risks;
- next legal operation.

Do not compress this into a free-form mini design. Do not edit downstream artifacts before the impact and earliest-stage decision are visible.
