"""Lookup for the built-in SDD Harness host adapters."""

from __future__ import annotations

from pathlib import Path, PureWindowsPath
from typing import Final

from sdd.adapters.base import (
    AdapterInstallResult,
    BUILTIN_ADAPTER_NAMES,
    HostAdapter,
    RunnerSpec,
    runner_spec,
)
from sdd.adapters.claude_compatible import CLAUDE_COMPATIBLE_ADAPTER
from sdd.adapters.generic import command_text
from sdd.adapters.profiles import (
    CompanyProfile,
    validate_company_profile,
)
from sdd.adapters.qoder import QODER_ADAPTER
from sdd.adapters.workflow import COMMAND_NAMES
from sdd.runtime.io import resolve_within
from sdd.runtime.project import discover_project, load_project
from sdd.errors import ProjectNotFoundError


DESIGN_ONLY_COMMAND_NAMES: Final[tuple[str, ...]] = (
    "status",
    "model",
    "spec",
    "design",
    "plan",
    "approve",
)
COMMAND_SET_NAMES: Final[tuple[str, ...]] = ("design-only", "full")


def _render_generic_files(
    target: Path,
    runner: RunnerSpec,
    command_prefix: str,
    description_prefix: str,
) -> dict[Path, str]:
    del runner, description_prefix
    rendered: dict[Path, str] = {}
    for command in COMMAND_NAMES:
        invocation = f"{command_prefix}{command}"
        text = command_text(command)
        if command_prefix:
            text = text.replace(f"# /{command}\n", f"# /{invocation}\n", 1)
        rendered[target / f"{invocation}.md"] = text
    return rendered


GENERIC_ADAPTER = HostAdapter(
    name="generic",
    default_target=None,
    default_runner="console-script",
    command_names=COMMAND_NAMES,
    render_files=_render_generic_files,
)

_ADAPTERS: Final[dict[str, HostAdapter]] = {
    GENERIC_ADAPTER.name: GENERIC_ADAPTER,
    QODER_ADAPTER.name: QODER_ADAPTER,
    CLAUDE_COMPATIBLE_ADAPTER.name: CLAUDE_COMPATIBLE_ADAPTER,
}

assert set(_ADAPTERS) == set(BUILTIN_ADAPTER_NAMES)


def list_adapters() -> tuple[str, ...]:
    return tuple(sorted(BUILTIN_ADAPTER_NAMES))


def get_adapter(name: str) -> HostAdapter:
    normalized = name.strip().lower()
    try:
        return _ADAPTERS[normalized]
    except KeyError as exc:
        raise ValueError(f"unknown adapter: {name}") from exc


def _nearest_existing_ancestor(path: Path) -> Path:
    candidate = path
    while not candidate.exists() and candidate.parent != candidate:
        candidate = candidate.parent
    return candidate.resolve()


def _select_command_set(
    adapter: HostAdapter,
    command_set: str | None,
) -> tuple[str, tuple[str, ...]]:
    selected = command_set or ("full" if adapter.name == "generic" else "design-only")
    if selected not in COMMAND_SET_NAMES:
        raise ValueError(f"unsupported command set: {selected}")
    if adapter.name == "generic" and selected != "full":
        raise ValueError("generic adapter supports only the full command set")
    names = COMMAND_NAMES if selected == "full" else DESIGN_ONLY_COMMAND_NAMES
    return selected, names


def install_adapter(
    adapter_name: str,
    *,
    project_root: str | Path | None,
    target: str | Path | None = None,
    profile: CompanyProfile | None = None,
    runner_mode: str | None = None,
    python_executable: Path | None = None,
    command_set: str | None = None,
) -> AdapterInstallResult:
    """Validate the complete request, render one host family, and install transactionally."""

    adapter = get_adapter(adapter_name)
    selected_command_set, selected_command_names = _select_command_set(
        adapter,
        command_set,
    )
    if target is not None and adapter.name != "generic":
        native_target = Path(target).expanduser()
        windows_target = PureWindowsPath(str(target))
        if ".." in native_target.parts or ".." in windows_target.parts:
            raise ValueError(f"{adapter.name} target contains traversal")
        if (
            native_target.is_absolute()
            or bool(native_target.anchor)
            or windows_target.is_absolute()
            or bool(windows_target.drive)
            or bool(windows_target.root)
        ):
            raise ValueError(f"{adapter.name} target must be project-relative")
    root = (
        Path(project_root).expanduser().resolve()
        if project_root is not None
        else None
    )
    if (adapter.name != "generic" or profile is not None) and root is None:
        raise ValueError(f"{adapter.name} adapter requires project_root")
    validated_profile = (
        validate_company_profile(profile, project_root=root)
        if profile is not None and root is not None
        else None
    )
    if validated_profile is not None and validated_profile.adapter != adapter.name:
        raise ValueError(
            f"adapter/profile mismatch: {adapter.name} != {validated_profile.adapter}"
        )
    if adapter.name != "generic":
        assert root is not None
        project = discover_project(root)
        if project.root != root:
            raise ProjectNotFoundError(
                f"Supplied project root is not initialized: {root}"
            )
        load_project(project)

    selected_target = target
    if selected_target is None and validated_profile is not None:
        selected_target = validated_profile.target
    if selected_target is None:
        selected_target = adapter.default_target
    if selected_target is None:
        raise ValueError(f"{adapter.name} adapter requires an explicit target")

    if adapter.name != "generic" or profile is not None:
        assert root is not None
        resolved_target = resolve_within(root, selected_target)
    else:
        resolved_target = Path(selected_target).expanduser().resolve()
    if resolved_target.exists() and not resolved_target.is_dir():
        raise NotADirectoryError(f"adapter target is not a directory: {resolved_target}")

    selected_runner = runner_spec(
        runner_mode if runner_mode is not None else adapter.default_runner,
        python_executable=python_executable,
    )
    if validated_profile is None:
        command_prefix = "" if adapter.name == "generic" else "sdd-"
        description_prefix = ""
    else:
        command_prefix = validated_profile.command_prefix
        description_prefix = validated_profile.description_prefix

    rendered = adapter.render_files(
        resolved_target,
        selected_runner,
        command_prefix,
        description_prefix,
    )
    if len(rendered) != len(adapter.command_names):
        raise RuntimeError(
            f"{adapter.name} rendered {len(rendered)} files for "
            f"{len(adapter.command_names)} canonical commands"
        )
    rendered_by_command = dict(
        zip(adapter.command_names, rendered.items(), strict=True)
    )
    expected = dict(
        rendered_by_command[name] for name in selected_command_names
    )
    obsolete = (
        dict(
            rendered_by_command[name]
            for name in adapter.command_names
            if name not in selected_command_names
        )
        if selected_command_set == "design-only"
        else {}
    )
    for destination in expected:
        resolve_within(resolved_target, destination)
    for destination in obsolete:
        resolve_within(resolved_target, destination)

    installed = adapter.install(
        expected,
        obsolete=obsolete,
        containment_root=(
            root if root is not None else _nearest_existing_ancestor(resolved_target)
        ),
        destination_root=resolved_target,
    )
    return AdapterInstallResult(
        adapter=adapter.name,
        target=resolved_target,
        runner=selected_runner,
        installed=tuple(path.resolve() for path in installed),
        invocations=adapter.invocation_names(command_prefix, selected_command_names),
        command_set=selected_command_set,
    )
