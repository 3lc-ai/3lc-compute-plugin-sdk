# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Pipe transport to a host-provided agent Python runtime.

This module does not implement a sandbox or choose its policy. The host supplies
an executable and a workspace root; that executable enforces isolation before
running Python. It can retain a process between calls for notebook-style use.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

RUNTIME_ENV = ("TLC_AGENT_RUNNER", "TLC_AGENT_WORK_ROOT", "TLC_AGENT_CGROUP_ROOT")


class RuntimeUnavailable(RuntimeError):
    """The host has not supplied a working isolated Python runtime."""


def environment() -> dict[str, str]:
    """Return only the runner's transport configuration, never worker credentials."""
    return {"PATH": "/usr/bin:/bin", **{key: os.environ[key] for key in RUNTIME_ENV if key in os.environ}}


def _runner() -> str:
    value = os.environ.get("TLC_AGENT_RUNNER", "")
    path = Path(value)
    if not value or not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        msg = "Select a Linux Agent node with an isolated Python runtime"
        raise RuntimeUnavailable(msg)
    return str(path)


def workspace_root() -> Path:
    """The host-owned location for temporary generated-code workspaces."""
    value = os.environ.get("TLC_AGENT_WORK_ROOT", "")
    if not value or not Path(value).is_absolute():
        msg = "The Agent node has not configured a Python workspace root"
        raise RuntimeUnavailable(msg)
    root = Path(value)
    if root.is_symlink() or not root.is_dir():
        msg = "The Agent workspace root is unavailable"
        raise RuntimeUnavailable(msg)
    return root


@dataclass(frozen=True)
class Workspace:
    """Files for one execution or persistent session, never a policy override."""

    workspace: Path
    tmp: Path

    @classmethod
    def for_workspace(cls, path: Path) -> Workspace:
        return cls(path, path / ".tmp")


def wrap(argv: list[str], workspace: Workspace) -> tuple[list[str], str]:
    """Wrap a Python program while preserving its stdin/stdout streaming protocol."""
    if len(argv) not in (4, 5) or argv[1:-1] not in (["-I", "-c"], ["-I", "-u", "-c"]):
        msg = "Agent runtime accepts isolated Python programs only"
        raise ValueError(msg)
    return (
        [
            _runner(),
            "--workspace",
            str(workspace.workspace.resolve()),
            "--python",
            argv[0],
            "--code",
            argv[-1],
        ],
        "bubblewrap",
    )


def status() -> dict[str, object]:
    """Ask the host runtime for availability; never fall back to a bare process."""
    try:
        result = subprocess.run(
            [_runner(), "--status"], capture_output=True, text=True, env=environment(), timeout=10, check=True
        )
        if len(result.stdout) > 8192:
            msg = "Invalid Agent runtime response"
            raise RuntimeUnavailable(msg)
        value = json.loads(result.stdout)
        if not isinstance(value, dict) or type(value.get("available")) is not bool:
            msg = "Invalid Agent runtime response"
            raise RuntimeUnavailable(msg)
        return value
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        return {"available": False, "mechanism": "none", "reason": str(error)}


def mechanism() -> str:
    result = status()
    return "bubblewrap" if result.get("available") is True else "none"
