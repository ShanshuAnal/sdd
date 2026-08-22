"""Qoder command-file host adapter."""

from __future__ import annotations

import json
from pathlib import Path

from sdd.adapters.base import HostAdapter, RunnerSpec
from sdd.adapters.workflow import COMMAND_NAMES, command_description, hardened_command_body


def render_files(
    target: Path,
    runner: RunnerSpec,
    command_prefix: str,
    description_prefix: str,
) -> dict[Path, str]:
    """Render Qoder's flat Markdown command files."""

    rendered: dict[Path, str] = {}
    for command in COMMAND_NAMES:
        invocation = f"{command_prefix}{command}"
        frontmatter = (
            "---\n"
            f"name: {invocation}\n"
            f"description: {json.dumps(description_prefix + command_description(command), ensure_ascii=False)}\n"
            "---\n\n"
        )
        rendered[target / f"{invocation}.md"] = frontmatter + hardened_command_body(
            command,
            runner=runner,
            invocation=f"/{invocation}",
            arguments="the trailing text supplied with this Qoder command",
        )
    return rendered


QODER_ADAPTER = HostAdapter(
    name="qoder",
    default_target=Path(".qoder") / "commands",
    default_runner="current-python",
    command_names=COMMAND_NAMES,
    render_files=render_files,
)
