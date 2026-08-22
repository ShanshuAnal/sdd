"""Coding-agent adapters for SDD Harness."""

from sdd.adapters.base import AdapterInstallResult, HostAdapter, RunnerSpec, runner_spec
from sdd.adapters.registry import get_adapter, list_adapters


__all__ = [
    "AdapterInstallResult",
    "HostAdapter",
    "RunnerSpec",
    "get_adapter",
    "list_adapters",
    "runner_spec",
]
