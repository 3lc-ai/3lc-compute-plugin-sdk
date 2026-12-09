# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The harness for a plugin's own tests: its job's events, its page against its model, its page in a browser."""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tlc_plugin_sdk.harness import PluginHarness, request_page_problems
from tlc_plugin_sdk.mcp import main as write_tools
from tlc_plugin_sdk.page_harness import GONE_TABLE, open_page

_PLUGIN = '''
from typing import Any, Literal

from pydantic import Field
from tlc_plugin_sdk.contract import ComputePlugin
from tlc_plugin_sdk.request import RequestProblems, RunRequest


class PickRequest(RunRequest):
    """Pick rows of a table."""

    tool = "pick"
    table_url: str = Field(min_length=1, description="The table")
    mode: Literal["first", "last"] = "first"
    rows: int = Field(10, ge=1, le=50, description="How many rows")

    def title(self) -> str:
        return f"{self.mode} {self.rows}"


class PickPlugin(ComputePlugin):
    request_model = PickRequest

    def check(self, request: PickRequest) -> dict[str, Any]:
        if request.table_url.endswith("/small") and request.rows > 5:
            raise RequestProblems.one("The table has 5 rows", "rows")
        return {"rows": 5 if request.table_url.endswith("/small") else 100}

    def run_job(self, ctx: Any) -> None:
        ctx.output("picked", ctx.request.rows)
        ctx.result(ctx.request.table_url + "/picked")
'''

_MANIFEST = """id = "pick"
name = "Pick"
version = "0.1.0"

[runtime]
entrypoint = "tlc_plugin_pick_NAME:PickPlugin"

[mcp]
tools = "mcp-tools.json"
"""

_PAGE = """<label for="pick-table">Table</label><tlc-table-field id="pick-table" name="table_url"></tlc-table-field>
<select id="pick-mode" name="mode"><option value="first">First</option><option value="last">Last</option></select>
<label for="pick-rows">Rows</label><input type="number" id="pick-rows" name="rows">
<p id="pick-facts"></p>
<button type="button" data-start>Pick Rows</button><p data-start-why></p>
<script>
window.PLUGIN_API.state.check(function (verdict) {
  document.getElementById('pick-facts').textContent = verdict && verdict.ok ? verdict.facts.rows + ' rows' : '';
});
</script>"""


@pytest.fixture
def plugin_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    # A module name of its own per test: an imported module outlives the test that wrote it.
    name = f"tlc_plugin_pick_{abs(hash(request.node.name))}"
    package = tmp_path / name
    package.mkdir()
    (package / "__init__.py").write_text(_PLUGIN, encoding="utf-8")
    (package / "plugin.toml").write_text(_MANIFEST.replace("tlc_plugin_pick_NAME", name), encoding="utf-8")
    (package / "ui.html").write_text(_PAGE, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    importlib.invalidate_caches()
    assert write_tools([str(package)]) == 0
    return package


def test_a_job_runs_as_a_worker_runs_it(plugin_dir: Path) -> None:
    with PluginHarness.from_manifest(plugin_dir) as harness:
        events = harness.run_job({"table_url": "s3://b/t", "rows": 7})
        refused = harness.run_job({"table_url": "s3://b/small", "rows": 7})
    outputs = {event["name"]: event["value"] for event in events if event["event"] == "output"}
    assert outputs == {
        "title": "first 7",
        "request": {"table_url": "s3://b/t", "mode": "first", "rows": 7},
        "picked": 7,
    }
    assert [event["run_url"] for event in events if event["event"] == "result"] == ["s3://b/t/picked"]
    assert events[-1]["event"] == "done"
    assert refused[-1] == {"event": "error", "message": "rows: The table has 5 rows", "job_id": "job-1"}


def test_a_page_that_is_its_model_has_no_problems(plugin_dir: Path) -> None:
    assert request_page_problems(plugin_dir) == []


def test_a_page_that_strays_from_its_model_is_told_where(plugin_dir: Path) -> None:
    page = (
        _PAGE
        .replace('name="rows"', 'name="rows" value="3"')
        .replace('<option value="last">Last</option>', "")
        .replace('<p id="pick-facts">', '<input name="seed"><p id="pick-facts">')
        .replace('<tlc-table-field id="pick-table" name="table_url">', '<tlc-table-field id="pick-table">')
    )
    (plugin_dir / "ui.html").write_text(page, encoding="utf-8")
    (plugin_dir / "mcp-tools.json").write_text("{}", encoding="utf-8")
    problems = request_page_problems(plugin_dir)
    assert problems[:5] == [
        "The options of mode are ['first']; the model's are ['first', 'last']",
        "The field rows sets its own start; the model's default and range are the page's",
        "The page has a field seed the request model doesn't",
        "The request model's table_url has no field on the page",
        f"{plugin_dir / 'mcp-tools.json'} is stale: run python -m tlc_plugin_sdk.mcp {plugin_dir}",
    ]
    assert len(problems) == 5


@pytest.fixture
def browser() -> Iterator[Any]:
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch()
        yield browser
        browser.close()


def test_the_page_runs_on_the_runtime_and_its_plugin_answers_it(browser: Any, plugin_dir: Path) -> None:
    with PluginHarness.from_manifest(plugin_dir) as harness, open_page(browser, harness) as page:
        page.frame.wait_for_function("() => document.querySelector('[data-start]').disabled")
        assert page.start_button() == (
            True,
            "Choose a table to enable Pick Rows.",
            "Choose a table to enable Pick Rows.",
        )
        assert page.frame.evaluate("document.getElementById('pick-rows').value") == "10", "the model's default"

        page.set("#pick-table", "s3://b/small")
        page.frame.wait_for_function("() => document.querySelector('[data-start]').disabled")
        assert page.start_button()[1] == "Rows: The table has 5 rows", "the plugin's own check answered"
        page.set("#pick-rows", "4")
        page.frame.wait_for_function("() => document.getElementById('pick-facts').textContent === '5 rows'")
        assert page.checked()[-1] == {"table_url": "s3://b/small", "mode": "first", "rows": 4}

        page.frame.click("[data-start]")
        page.frame.wait_for_function("() => !document.querySelector('[data-start]').disabled")
        assert page.started() == [{"table_url": "s3://b/small", "mode": "first", "rows": 4}]
        assert page.toasts() == []

        page.set("#pick-table", GONE_TABLE)
        assert page.start_button()[1] == "This table no longer exists. Choose another."
        assert page.errors == []


def test_the_page_opens_as_a_hub_would_open_it(browser: Any, plugin_dir: Path) -> None:
    launched = {"resourceType": "table", "resourceUrls": ["s3://b/launched"]}
    with (
        PluginHarness.from_manifest(plugin_dir) as harness,
        open_page(
            browser,
            harness,
            context=launched,
            capabilities=["keep"],
            state={"rows": "33"},
            run_answer={"error": "No room"},
        ) as page,
    ):
        page.frame.wait_for_function("() => document.getElementById('pick-facts').textContent === '100 rows'")
        assert page.checked()[-1] == {"table_url": "s3://b/launched", "mode": "first", "rows": 33}, "launched, and kept"
        page.frame.click("[data-start]")
        page.frame.wait_for_function("() => !document.querySelector('[data-start]').disabled")
        assert page.toasts() == [("No room", "error")]
        page.set("#pick-rows", "12")
        page.hub.wait_for_function("() => kept && kept.rows === '12'")
        assert (page.kept() or {})["table_url"] == "s3://b/launched"
        assert page.errors == []
