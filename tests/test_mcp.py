# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Declarations cannot escape plugin namespaces or carry authorization policy."""

import json
from pathlib import Path

import pytest

from tlc_plugin_sdk.mcp import Operation, Tool, load_tools


def declaration() -> dict:
    return Tool(
        "preview", "Preview labels", "Propose labels for review.", {"type": "object"}, Operation("job")
    ).to_dict()


def test_load_without_importing_plugin(tmp_path: Path) -> None:
    (tmp_path / "__init__.py").write_text("raise RuntimeError('must not import')")
    (tmp_path / "tools.json").write_text(json.dumps({"tools": [declaration()]}))
    tools = load_tools(tmp_path, "tools.json")
    assert tools[0].operation.kind == "job"
    assert tools[0].to_dict() == declaration()


@pytest.mark.parametrize(
    "path", ["/../other", "//evil.example", "/\\evil.example", "/%2e%2e/x", "/jobs/cancel", "/ui", "/run", "/x?y=z"]
)
def test_routes_cannot_escape_or_override_host(path: str) -> None:
    with pytest.raises(ValueError):
        Operation("route", "POST", path)


@pytest.mark.parametrize("field", ["annotations", "readOnlyHint", "input_schema", "scopes", "approved"])
def test_plugin_cannot_declare_authority(field: str) -> None:
    with pytest.raises(ValueError):
        Tool.from_dict({**declaration(), field: True})


def test_document_cannot_follow_symlink_outside_plugin(tmp_path: Path) -> None:
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    external = tmp_path / "secret.json"
    external.write_text('{"tools": []}')
    (plugin / "tools.json").symlink_to(external)
    with pytest.raises(ValueError):
        load_tools(plugin, "tools.json")


def test_duplicate_tools_are_rejected(tmp_path: Path) -> None:
    (tmp_path / "tools.json").write_text(json.dumps({"tools": [declaration(), declaration()]}))
    with pytest.raises(ValueError, match="unique"):
        load_tools(tmp_path, "tools.json")
