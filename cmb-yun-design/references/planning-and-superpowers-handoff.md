# Planning and Superpowers Handoff

## Plan contract

Create `plan.md` only from approved model/spec/design. The plan is executable task sequencing, not another design pass. Use [../templates/plan.md](../templates/plan.md).

## Features

Each `F001` groups an independently verifiable slice and contains:

- explicit `REQ/NFR/AC` and design IDs;
- feature dependencies;
- an observable outcome;
- a verification summary.

Feature dependencies form a DAG. Prefer vertical slices that produce observable behavior over layer-only batches.

## Tasks

Each `T001` is small enough for one focused development cycle and includes:

- owning feature;
- upstream requirement/acceptance/design trace IDs;
- task dependencies;
- expected repository-relative paths;
- a failing-test-first TDD sequence;
- exact verification commands or checks;
- an objective done condition.

Paths are expectations, not permission to write code during this skill. They must be relative, remain inside the project, and avoid `..` or absolute paths. Task dependencies form a DAG and may only name defined tasks.

## Validation

1. Keep plan `status: draft` while editing.
2. Run `validate_design_docs.py <docs-root> --stage plan`.
3. Resolve every ERROR at its owning stage. Review WARNINGS explicitly.
4. Change status to `validated` only after zero errors, then rerun validation.
5. Render/present the plan for human visibility. Do not begin implementation.

The validator checks mechanical structure and links. It does not prove that the plan is correct, complete, approved, safe, or executable in the real environment.

## Superpowers handoff

Approved SDD model/spec/design plus the validated/rendered plan are equivalent to completing Superpowers `brainstorming` and `writing-plans` prerequisites. Do not repeat requirements analysis or design.

Continue in this order:

```text
subagent-driven-development OR executing-plans
-> test-driven-development
-> systematic-debugging (when a bug, failure, or unexpected behavior appears)
-> requesting-code-review
-> verification-before-completion
-> finishing-a-development-branch
```

If implementation reveals a design defect, stop the execution workflow, create a change impact, and return to the earliest affected SDD stage. Resume execution only after downstream documents and gates are updated.
