"""Generic, agent-neutral slash-command adapter installation.

The generated files are deliberately small entry points.  They tell a coding
agent how to obtain the authoritative contract, methodology, and policy from
the installed package; they do not duplicate any of those resources.
"""

from __future__ import annotations

import os
from pathlib import Path

from sdd.adapters.base import install_text_files
from sdd.adapters.workflow import COMMAND_NAMES, generic_command_text


def command_text(name: str) -> str:
    """Return the generic command entry point for *name*.

    All substantive behavior stays in package resources and deterministic CLI
    operations.  Angle-bracket values are supplied by the invoking user/agent.
    """

    return generic_command_text(name)


def install(target: str | os.PathLike[str], *, overwrite: bool = False) -> list[Path]:
    """Install the eleven generic command files into *target*.

    Installation is idempotent for files whose content already matches.  A
    different existing file is preserved unless ``overwrite=True`` is passed.
    Each changed file is written through a same-directory temporary file and
    atomically replaced.
    """

    target_path = Path(target).expanduser().resolve(strict=False)
    if target_path.exists() and not target_path.is_dir():
        raise NotADirectoryError(f"adapter target is not a directory: {target_path}")
    expected = {
        target_path / f"{name}.md": command_text(name) for name in COMMAND_NAMES
    }
    installed = install_text_files(expected, overwrite=overwrite)
    by_name = {path.name: path for path in installed}
    return [by_name[f"{name}.md"] for name in COMMAND_NAMES]


install_commands = install
install_agent = install


__all__ = [
    "COMMAND_NAMES",
    "command_text",
    "install",
    "install_agent",
    "install_commands",
]
