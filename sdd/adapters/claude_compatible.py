"""Claude-compatible Agent Skills host adapter."""

from __future__ import annotations

import json
from pathlib import Path

from sdd.adapters.base import HostAdapter, RunnerSpec
from sdd.adapters.workflow import (
    COMMAND_NAMES,
    argument_hint,
    command_description,
    hardened_command_body,
)


def render_files(
    target: Path,
    runner: RunnerSpec,
    command_prefix: str,
    description_prefix: str,
) -> dict[Path, str]:
    """Render Claude-compatible project skills."""

    rendered: dict[Path, str] = {}
    for command in COMMAND_NAMES:
        invocation = f"{command_prefix}{command}"
        frontmatter_lines = [
            "---",
            f"name: {invocation}",
            f"description: {json.dumps(description_prefix + command_description(command), ensure_ascii=False)}",
        ]
        hint = argument_hint(command)
        if hint is not None:
            frontmatter_lines.append(
                f"argument-hint: {json.dumps(hint, ensure_ascii=False)}"
            )
        frontmatter_lines.extend(("disable-model-invocation: true", "---", ""))
        rendered[target / invocation / "SKILL.md"] = "\n".join(
            frontmatter_lines
        ) + hardened_command_body(
            command,
            runner=runner,
            invocation=f"/{invocation}",
            arguments="$ARGUMENTS",
        )
    return rendered


CLAUDE_COMPATIBLE_ADAPTER = HostAdapter(
    name="claude-compatible",
    default_target=Path(".claude") / "skills",
    default_runner="current-python",
    command_names=COMMAND_NAMES,
    render_files=render_files,
)
