"""Command-line interface for the SDD workflow harness."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from . import __version__
from .adapters.profiles import load_company_profile
from .adapters.registry import install_adapter
from .constants import (
    EXIT_BLOCKED,
    EXIT_INVALID_COMMAND,
    EXIT_RUNTIME_ERROR,
    EXIT_SUCCESS,
    EXIT_VALIDATION_FAILURE,
)
from .errors import InvalidCommandError, SDDError
from .runtime.approvals import approve_artifact
from .runtime.changes import (
    active_change_scope,
    approve_change,
    approve_change_stage,
    build_change_trace,
    change_status,
    create_change,
    load_change_state,
    merge_change,
    query_change_trace,
    render_change_artifact,
    transition_change_state,
)
from .runtime.convergence import generate_convergence
from .runtime.evidence import run_evidence
from .runtime.execution import (
    abort_task,
    complete_task,
    execution_context_root,
    inspect_execution_lock,
    start_task,
)
from .runtime.gate import gate_command
from .runtime.guard import begin_guard, check_guard, end_guard
from .runtime.io import read_json
from .runtime.planning import load_feature, next_feature, next_task, task_map
from .runtime.project import doctor_project, find_project_root, init_project
from .runtime.rendering import render_all, render_artifact
from .runtime.resources import read_resource
from .runtime.state import current_state, transition_state
from .runtime.status import project_status
from .runtime.traceability import build_trace, query_trace
from .runtime.validation import validate_all, validate_artifact
from .runtime.verification import generate_verification


class SDDArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise InvalidCommandError(message)


def _emit(value: object, *, stream: Any | None = None) -> None:
    if stream is None:
        stream = sys.stdout
    if isinstance(value, str):
        print(value, file=stream)
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True), file=stream)


def _project_root(args: argparse.Namespace) -> Path:
    candidate = Path(args.project).resolve() if getattr(args, "project", None) else Path.cwd()
    return find_project_root(candidate)


def _status_exit(status: str) -> int:
    return {
        "PASS": EXIT_SUCCESS,
        "FAIL": EXIT_VALIDATION_FAILURE,
        "INCOMPLETE": EXIT_VALIDATION_FAILURE,
        "BLOCKED": EXIT_BLOCKED,
    }.get(status.upper(), EXIT_RUNTIME_ERROR)


def _cmd_init(args: argparse.Namespace) -> int:
    paths = init_project(args.path, project_name=args.name, project_id=args.project_id)
    _emit({"status": "PASS", "project_root": str(paths.root), "workspace": str(paths.sdd)})
    return EXIT_SUCCESS


def _cmd_doctor(args: argparse.Namespace) -> int:
    result = doctor_project(_project_root(args))
    _emit(result)
    return _status_exit(str(result["status"]))


def _cmd_status(args: argparse.Namespace) -> int:
    root = _project_root(args)
    result = project_status(root)
    scope = active_change_scope(root)
    if scope is not None:
        result["active_change_status"] = change_status(root, scope.name)
    _emit(result)
    return EXIT_SUCCESS


def _cmd_gate(args: argparse.Namespace) -> int:
    command = args.command.lower().lstrip("/")
    if command == "init":
        candidate = Path(args.project).resolve() if args.project else Path.cwd().resolve()
        try:
            find_project_root(candidate)
        except SDDError:
            _emit({"status": "PASS", "command": "init", "state": "UNINITIALIZED"})
            return EXIT_SUCCESS
        raise InvalidCommandError("/init is blocked because this project is already initialized")
    _emit(gate_command(_project_root(args), command))
    return EXIT_SUCCESS


def _cmd_resource(args: argparse.Namespace) -> int:
    _emit(read_resource(args.kind, args.name))
    return EXIT_SUCCESS


def _cmd_validate(args: argparse.Namespace) -> int:
    root = _project_root(args)
    if args.kind == "all":
        result = validate_all(root)
        _emit(result)
        return _status_exit(str(result["status"]))
    result = validate_artifact(root, args.kind, args.identifier)
    payload = result.to_dict()
    _emit(payload)
    if result.ok and args.kind == "plan":
        scope = active_change_scope(root)
        if scope is not None and load_change_state(scope)["state"] == "DESIGN_APPROVED":
            transition_change_state(scope, "PLANNED", reason="Change system plan validation passed")
        elif scope is None and current_state(root).value == "DESIGN_APPROVED":
            transition_state(root, "PLANNED", reason="System plan validation passed")
    return result.exit_code


def _cmd_render(args: argparse.Namespace) -> int:
    root = _project_root(args)
    if active_change_scope(root) is not None:
        paths = render_change_artifact(root, args.kind, args.identifier)
    else:
        paths = render_all(root) if args.kind is None else render_artifact(root, args.kind, args.identifier)
    _emit({"status": "PASS", "rendered": [path.relative_to(root).as_posix() for path in paths]})
    return EXIT_SUCCESS


def _cmd_approve(args: argparse.Namespace) -> int:
    root = _project_root(args)
    if args.target == "change":
        if not args.identifier:
            raise InvalidCommandError("approve change requires a CHG-* id")
        record = approve_change(root, args.identifier, approved_by=args.approved_by)
    else:
        if args.identifier:
            raise InvalidCommandError(f"approve {args.target} does not accept an id")
        validation = validate_artifact(root, args.target)
        if active_change_scope(root) is not None:
            record = approve_change_stage(
                root,
                args.target,
                validation=validation.to_dict(),
                approved_by=args.approved_by,
            )
        else:
            record = approve_artifact(root, args.target, validation=validation.to_dict(), approved_by=args.approved_by)
    _emit({"status": "PASS", "approval": record})
    return EXIT_SUCCESS


def _cmd_trace(args: argparse.Namespace) -> int:
    root = _project_root(args)
    scoped = active_change_scope(root) is not None
    if args.action == "build":
        graph = build_change_trace(root) if scoped else build_trace(root)
        _emit(graph)
        return _status_exit(str(graph["status"]))
    result = (
        query_change_trace(root, args.action, rebuild=args.rebuild)
        if scoped
        else query_trace(root, args.action, rebuild=args.rebuild)
    )
    _emit(result)
    return EXIT_SUCCESS


def _cmd_plan(args: argparse.Namespace) -> int:
    root = _project_root(args)
    if args.plan_action != "next-feature":
        raise InvalidCommandError(f"Unknown plan action: {args.plan_action}")
    feature = next_feature(root)
    result = {"status": "PASS" if feature else "INCOMPLETE", "feature": feature}
    _emit(result)
    return EXIT_SUCCESS if feature else EXIT_VALIDATION_FAILURE


def _cmd_task(args: argparse.Namespace) -> int:
    root = _project_root(args)
    if args.task_action == "next":
        task = next_task(root, args.feature)
        _emit({"status": "PASS" if task else "INCOMPLETE", "task": task})
        return EXIT_SUCCESS if task else EXIT_VALIDATION_FAILURE
    if args.task_action == "start":
        lock = start_task(root, args.feature, args.task_id)
        _emit({"status": "PASS", "execution_lock": lock})
        return EXIT_SUCCESS
    if args.task_action == "status":
        feature = load_feature(root, args.feature)
        tasks = []
        for task_id, task in task_map(feature).items():
            tasks.append({"id": task_id, "status": task.get("status", "PENDING"), "depends_on": task.get("depends_on", [])})
        _emit({"status": "PASS", "feature_id": args.feature, "tasks": tasks, "next": next_task(root, args.feature), "lock": inspect_execution_lock(root)})
        return EXIT_SUCCESS
    if args.task_action == "complete":
        result = complete_task(root, args.feature, args.task_id)
        _emit(result)
        return EXIT_SUCCESS
    if args.task_action == "abort":
        _emit(abort_task(root, args.feature, args.task_id))
        return EXIT_SUCCESS
    raise InvalidCommandError(f"Unknown task action: {args.task_action}")


def _cmd_evidence(args: argparse.Namespace) -> int:
    if args.evidence_action != "run":
        raise InvalidCommandError(f"Unknown evidence action: {args.evidence_action}")
    command = list(args.command)
    if command and command[0] == "--":
        command.pop(0)
    root = _project_root(args)
    result = run_evidence(
        execution_context_root(root),
        feature=args.feature,
        task=args.task,
        kind=args.kind,
        command=command,
        acceptance_criteria=args.acceptance_criteria,
        timeout=args.timeout,
    )
    _emit(result)
    return EXIT_SUCCESS if result["status"] == "PASS" else EXIT_VALIDATION_FAILURE


def _cmd_guard(args: argparse.Namespace) -> int:
    root = _project_root(args)
    context = execution_context_root(root)
    if args.guard_action == "begin":
        result = begin_guard(context, feature=args.feature, task=args.task, allowed_paths=args.allow)
        # Avoid dumping a potentially large repository snapshot to the terminal.
        result = {key: value for key, value in result.items() if key != "snapshot"}
        _emit({"status": "PASS", **result})
        return EXIT_SUCCESS
    if args.guard_action == "check":
        result = check_guard(context, args.guard_id)
    elif args.guard_action == "end":
        result = end_guard(context, args.guard_id, require_pass=not args.force)
    else:
        raise InvalidCommandError(f"Unknown guard action: {args.guard_action}")
    _emit(result.to_dict())
    return EXIT_SUCCESS if result.ok else EXIT_VALIDATION_FAILURE


def _cmd_change(args: argparse.Namespace) -> int:
    root = _project_root(args)
    if args.change_action == "create":
        result = create_change(root, args.requirement)
    elif args.change_action == "status":
        result = change_status(root, args.change_id)
    elif args.change_action == "merge":
        result = merge_change(root, args.change_id)
    else:
        raise InvalidCommandError(f"Unknown change action: {args.change_action}")
    _emit(result)
    return EXIT_SUCCESS


def _cmd_install_agent(args: argparse.Namespace) -> int:
    profile = None
    root = None
    if args.profile_file is not None:
        root = _project_root(args)
        profile = load_company_profile(args.profile_file, project_root=root)
        if args.adapter is not None and args.adapter != profile.adapter:
            raise InvalidCommandError(
                f"adapter/profile mismatch: {args.adapter} != {profile.adapter}"
            )
        adapter_name = args.adapter or profile.adapter
    else:
        adapter_name = args.adapter or "generic"

    if adapter_name == "generic" and args.target is None and profile is None:
        raise InvalidCommandError("generic install-agent requires --target")
    if adapter_name != "generic" and root is None:
        root = _project_root(args)

    result = install_adapter(
        adapter_name,
        project_root=root,
        target=args.target,
        profile=profile,
        runner_mode=args.runner,
        python_executable=Path(sys.executable),
        command_set=args.command_set,
    )
    _emit({"status": "PASS", **result.to_dict()})
    return EXIT_SUCCESS


def _cmd_verify(args: argparse.Namespace) -> int:
    report = generate_verification(_project_root(args), args.feature)
    _emit(report)
    return _status_exit(str(report["status"]))


def _cmd_converge(args: argparse.Namespace) -> int:
    report = generate_convergence(_project_root(args))
    _emit(report)
    return _status_exit(str(report["status"]))


def build_parser() -> argparse.ArgumentParser:
    parser = SDDArgumentParser(prog="sdd", description="Deterministic SDD workflow harness")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--project", help="project directory (defaults to current directory or nearest parent)")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    init = subparsers.add_parser("init", help="initialize an unmanaged repository")
    init.add_argument("path", nargs="?", default=".")
    init.add_argument("--name")
    init.add_argument("--id", dest="project_id")
    init.set_defaults(handler=_cmd_init)

    doctor = subparsers.add_parser("doctor", help="check harness and lock compatibility")
    doctor.set_defaults(handler=_cmd_doctor)
    status = subparsers.add_parser("status", help="derive workflow status")
    status.set_defaults(handler=_cmd_status)

    gate = subparsers.add_parser("gate", help="check a slash command precondition")
    gate.add_argument("command")
    gate.set_defaults(handler=_cmd_gate)

    resource = subparsers.add_parser("resource", help="print an installed framework resource")
    resource.add_argument("kind", choices=("command", "methodology", "policy", "schema"))
    resource.add_argument("name")
    resource.set_defaults(handler=_cmd_resource)

    validate = subparsers.add_parser("validate", help="validate canonical JSON artifacts")
    validate.add_argument("kind", choices=("model", "spec", "design", "plan", "feature", "verification", "convergence", "all"))
    validate.add_argument("identifier", nargs="?")
    validate.set_defaults(handler=_cmd_validate)

    render = subparsers.add_parser("render", help="generate Markdown views from JSON")
    render.add_argument("kind", nargs="?", choices=("model", "spec", "design", "plan", "feature", "verification", "convergence", "change"))
    render.add_argument("identifier", nargs="?")
    render.set_defaults(handler=_cmd_render)

    approve = subparsers.add_parser("approve", help="record an explicit human approval")
    approve.add_argument("target", choices=("model", "spec", "design", "change"))
    approve.add_argument("identifier", nargs="?")
    approve.add_argument("--approved-by")
    approve.set_defaults(handler=_cmd_approve)

    trace = subparsers.add_parser("trace", help="build or query traceability")
    trace.add_argument("action", help="'build' or an artifact id")
    trace.add_argument("--rebuild", action="store_true")
    trace.set_defaults(handler=_cmd_trace)

    plan = subparsers.add_parser("plan", help="system planning utilities")
    plan.add_argument("plan_action", choices=("next-feature",))
    plan.set_defaults(handler=_cmd_plan)

    task = subparsers.add_parser("task", help="single-task DAG execution")
    task_sub = task.add_subparsers(dest="task_action", required=True)
    task_next = task_sub.add_parser("next")
    task_next.add_argument("feature")
    task_next.set_defaults(handler=_cmd_task)
    task_start = task_sub.add_parser("start")
    task_start.add_argument("feature")
    task_start.add_argument("task_id", nargs="?")
    task_start.set_defaults(handler=_cmd_task)
    task_status = task_sub.add_parser("status")
    task_status.add_argument("feature")
    task_status.set_defaults(handler=_cmd_task)
    for action in ("complete", "abort"):
        child = task_sub.add_parser(action)
        child.add_argument("feature")
        child.add_argument("task_id")
        child.set_defaults(handler=_cmd_task)

    evidence = subparsers.add_parser("evidence", help="run a command and persist evidence")
    evidence_sub = evidence.add_subparsers(dest="evidence_action", required=True)
    evidence_run = evidence_sub.add_parser("run")
    evidence_run.add_argument("--feature", required=True)
    evidence_run.add_argument("--task", required=True)
    evidence_run.add_argument("--kind", required=True)
    evidence_run.add_argument("--acceptance-criteria", action="append", default=[])
    evidence_run.add_argument("--timeout", type=float)
    evidence_run.add_argument("command", nargs=argparse.REMAINDER)
    evidence_run.set_defaults(handler=_cmd_evidence)

    guard = subparsers.add_parser("guard", help="snapshot and enforce a write scope")
    guard_sub = guard.add_subparsers(dest="guard_action", required=True)
    guard_begin = guard_sub.add_parser("begin")
    guard_begin.add_argument("--feature")
    guard_begin.add_argument("--task")
    guard_begin.add_argument("--allow", action="append", default=[])
    guard_begin.set_defaults(handler=_cmd_guard)
    guard_check = guard_sub.add_parser("check")
    guard_check.add_argument("guard_id")
    guard_check.set_defaults(handler=_cmd_guard)
    guard_end = guard_sub.add_parser("end")
    guard_end.add_argument("guard_id")
    guard_end.add_argument("--force", action="store_true", help="remove snapshot even when violations exist")
    guard_end.set_defaults(handler=_cmd_guard)

    change = subparsers.add_parser("change", help="manage an isolated change scope")
    change_sub = change.add_subparsers(dest="change_action", required=True)
    change_create = change_sub.add_parser("create")
    change_create.add_argument("requirement")
    change_create.set_defaults(handler=_cmd_change)
    for action in ("status", "merge"):
        child = change_sub.add_parser(action)
        child.add_argument("change_id")
        child.set_defaults(handler=_cmd_change)

    install = subparsers.add_parser(
        "install-agent",
        help="install thin host-native SDD command entries",
    )
    install.add_argument(
        "--adapter",
        choices=("generic", "qoder", "claude-compatible"),
    )
    install.add_argument("--profile-file")
    install.add_argument("--target")
    install.add_argument(
        "--runner",
        choices=("current-python", "python-module", "console-script"),
    )
    install.add_argument(
        "--command-set",
        choices=("design-only", "full"),
    )
    install.set_defaults(handler=_cmd_install_agent)

    verify = subparsers.add_parser("verify", help="generate a feature verification report")
    verify.add_argument("feature")
    verify.set_defaults(handler=_cmd_verify)
    converge = subparsers.add_parser("converge", help="generate a system convergence report")
    converge.set_defaults(handler=_cmd_converge)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    try:
        args = build_parser().parse_args(argv)
        handler: Callable[[argparse.Namespace], int] = args.handler
        return int(handler(args))
    except SDDError as exc:
        _emit({"status": "ERROR", **exc.as_dict()}, stream=sys.stderr)
        return exc.exit_code
    except FileNotFoundError as exc:
        error = InvalidCommandError(str(exc), code="SDD-FILE-NOT-FOUND")
        _emit({"status": "ERROR", **error.as_dict()}, stream=sys.stderr)
        return error.exit_code
    except (ValueError, KeyError) as exc:
        error = InvalidCommandError(str(exc))
        _emit({"status": "ERROR", **error.as_dict()}, stream=sys.stderr)
        return error.exit_code
    except RuntimeError as exc:
        text = str(exc)
        exit_code = EXIT_BLOCKED if any(token in text.lower() for token in ("block", "drift", "lock", "no executable")) else EXIT_RUNTIME_ERROR
        _emit(
            {"status": "ERROR", "code": "SDD-BLOCKED" if exit_code == EXIT_BLOCKED else "SDD-RUNTIME-ERROR", "message": text, "exit_code": exit_code, "details": {}},
            stream=sys.stderr,
        )
        return exit_code
    except KeyboardInterrupt:
        _emit({"status": "ERROR", "code": "SDD-INTERRUPTED", "message": "Interrupted", "exit_code": EXIT_RUNTIME_ERROR}, stream=sys.stderr)
        return EXIT_RUNTIME_ERROR
    except Exception as exc:  # defensive CLI boundary; details remain concise and deterministic
        _emit(
            {"status": "ERROR", "code": "SDD-RUNTIME-ERROR", "message": f"{type(exc).__name__}: {exc}", "exit_code": EXIT_RUNTIME_ERROR, "details": {}},
            stream=sys.stderr,
        )
        return EXIT_RUNTIME_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
