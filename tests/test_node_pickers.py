# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The size and location pickers ride along only for fragments that ask for them, with the table they draw with."""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING, Any

import pytest
from litestar.testing import TestClient

from tlc_plugin_sdk.asgi_app import build_plugin_app
from tlc_plugin_sdk.contract import ComputePlugin
from tlc_plugin_sdk.infrastructure import MAX_CATALOG_COLUMNS
from tlc_plugin_sdk.shared.node_pickers import (
    MAX_EXTRA_COLUMNS,
    NODE_PICKERS_JS,
    NODE_PICKERS_MARKER,
    node_pickers_script,
)

if TYPE_CHECKING:
    from pathlib import Path


class _Frag(ComputePlugin):
    def __init__(self, html: str) -> None:
        self._html = html

    def get_ui_fragment(self) -> str:
        return self._html


def _ui(html: str) -> str:
    plugin: Any = _Frag(html)
    plugin.id = "p"
    with TestClient(app=build_plugin_app(plugin)) as client:
        resp = client.get("/ui")
        assert resp.status_code == 200
        return resp.text


def test_pickers_are_injected_after_the_table_only_for_fragments_that_use_them() -> None:
    assert NODE_PICKERS_MARKER == "tlc-node-pickers"
    page = _ui('<div class="tlc-node-pickers" id="sizes"></div><script>var x = 1;</script>')
    assert page.index("window.PluginJobs") < page.index("window.TlcCatalog = ") < page.index("window.TlcNodePickers = ")
    assert page.index("window.TlcNodePickers = ") < page.index("var x = 1;")
    assert page.count("window.TlcCatalog = ") == 1
    both = _ui('<div class="tlc-catalog tlc-node-pickers"></div><script>var x = 1;</script>')
    assert both.count("window.TlcCatalog = ") == 1
    table_only = _ui('<div class="tlc-catalog" id="t"></div><script>var x = 1;</script>')
    assert "window.TlcNodePickers" not in table_only
    assert "window.TlcNodePickers" not in _ui("<div></div><script>var x = 1;</script>")


def test_pickers_script_exports_the_documented_surface() -> None:
    assert node_pickers_script() is NODE_PICKERS_JS
    assert "window.TlcNodePickers = { sizes: sizes, locations: locations, lookups: lookups };" in NODE_PICKERS_JS
    assert "if (window.TlcNodePickers) { return; }" in NODE_PICKERS_JS  # idempotent across fragments
    for name in ("getSelected:", "setConnection:", "setLocation:", "setKind:", "setPricing:", "reload:", "destroy:"):
        assert name in NODE_PICKERS_JS, name
    for name in ("getValue:", "setValue:", "setNodeType:", "catalog:", "locations:", "forget:"):
        assert name in NODE_PICKERS_JS, name


def test_pickers_write_provider_text_as_text() -> None:
    assert "innerHTML" not in NODE_PICKERS_JS
    assert "insertAdjacentHTML" not in NODE_PICKERS_JS


def test_the_picker_shows_as_many_provider_columns_as_a_catalog_may_declare() -> None:
    assert MAX_EXTRA_COLUMNS == MAX_CATALOG_COLUMNS
    assert f"var MAX_COLUMNS = {MAX_CATALOG_COLUMNS};" in NODE_PICKERS_JS


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_pickers_script_parses(tmp_path: Path) -> None:
    js = tmp_path / "tnp.js"
    js.write_text(NODE_PICKERS_JS)
    subprocess.run(["node", "--check", str(js)], check=True, capture_output=True)
