# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The harness for a plugin's own tests: its job's events, its page against its model, its page in a browser."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from tlc_plugin_sdk.harness import PluginHarness, request_page_problems
from tlc_plugin_sdk.mcp import main as write_tools
from tlc_plugin_sdk.page_harness import GONE_TABLE, PluginPage, open_page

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


# A plugin that joins tables onto a reference table: a table field and a table list.
_JOIN_PLUGIN = '''
from typing import Any

from pydantic import Field
from tlc_plugin_sdk.contract import ComputePlugin
from tlc_plugin_sdk.request import RunRequest


class JoinRequest(RunRequest):
    """Join tables onto a reference table."""

    tool = "join"
    reference_url: str = Field(min_length=1, description="The reference table")
    table_urls: list[str] = Field(min_length=2, description="The tables to join")


class JoinPlugin(ComputePlugin):
    request_model = JoinRequest

    def check(self, request: JoinRequest) -> dict[str, Any]:
        return {"tables": len(request.table_urls)}
'''

_JOIN_PAGE = """<label for="join-ref">Reference</label>
<tlc-table-field id="join-ref" name="reference_url"></tlc-table-field>
<label for="join-tables">Tables</label><tlc-table-list id="join-tables" name="table_urls"></tlc-table-list>
<p id="join-facts"></p><button type="button" data-start>Join Tables</button><p data-start-why></p>
<script>
document.getElementById('join-tables').rowDetail = function (url, cell) { cell.textContent = 'detail of ' + url; };
window.PLUGIN_API.state.check(function (verdict) {
  document.getElementById('join-facts').textContent = verdict && verdict.ok ? verdict.facts.tables + ' tables' : '';
});
</script>"""


# A plugin that imports splits of a dataset, one job per chosen split: a list field and a start marked each. The page
# keeps the splits one per line in a text field, as a widget that draws them would.
_EACH_PLUGIN = '''
from typing import Any

from pydantic import Field, field_validator
from tlc_plugin_sdk.contract import ComputePlugin
from tlc_plugin_sdk.request import RunRequest


class ImportRequest(RunRequest):
    """Import splits of a dataset."""

    tool = "import_splits"
    dataset: str = Field(min_length=1, description="The dataset")
    splits: list[str] = Field(default_factory=list, description="The splits to import; empty: every split")

    @field_validator("splits", mode="before")
    @classmethod
    def _lines(cls, value: Any) -> Any:
        return [line.strip() for line in value.splitlines() if line.strip()] if isinstance(value, str) else value


class ImportPlugin(ComputePlugin):
    request_model = ImportRequest

    def check(self, request: ImportRequest) -> dict[str, Any]:
        return {"splits": len(request.splits)}
'''

_EACH_PAGE = """<label for="imp-dataset">Dataset</label><input type="text" id="imp-dataset" name="dataset">
<label for="imp-splits">Splits</label><textarea id="imp-splits" name="splits"></textarea>
<button type="button" data-start data-start-each="splits">Import</button><p data-start-why></p>"""


# A plugin that ships a table in a format, with fields only some formats use.
_SHIP_PLUGIN = '''
from typing import Any, Literal

from pydantic import Field
from tlc_plugin_sdk.contract import ComputePlugin
from tlc_plugin_sdk.request import RunRequest


class ShipRequest(RunRequest):
    """Ship a table in a format."""

    tool = "ship"
    table_url: str = Field(min_length=1, description="The table")
    format: Literal["csv", "xlsx", "coco"] = "csv"
    columns: str = Field("", json_schema_extra={"when": {"format": ["csv", "xlsx"]}, "required_in_mode": True})
    separator: str = Field(",", json_schema_extra={"when": {"format": ["csv"]}})


class ShipPlugin(ComputePlugin):
    request_model = ShipRequest

    def check(self, request: ShipRequest) -> dict[str, Any]:
        return {}
'''

_SHIP_PAGE = """<form data-mode-field="format">
<label for="ship-table">Table</label><tlc-table-field id="ship-table" name="table_url"></tlc-table-field>
<select id="ship-format" name="format"><option value="csv">CSV</option><option value="xlsx">Excel</option>
<option value="coco">COCO</option></select>
<div data-modes="csv xlsx coco"><div data-modes="csv xlsx"><input id="ship-columns" name="columns"></div>
<p data-modes="csv"><input id="ship-separator" name="separator"/></p></div>
<button type="button" data-start>Ship</button><p data-start-why></p>
</form>"""


# A plugin that saves a table to a place a person chooses: an input marked data-source, the SDK's chooser around it.
_SAVE_PLUGIN = '''
from typing import Any

from pydantic import Field
from tlc_plugin_sdk.contract import ComputePlugin
from tlc_plugin_sdk.request import Place, RunRequest


class SaveRequest(RunRequest):
    """Save a table."""

    tool = "save"
    table_url: str = Field(min_length=1, description="The table")
    output_path: Place = Field("", json_schema_extra={"start_only": True}, description="Where")


class SavePlugin(ComputePlugin):
    request_model = SaveRequest

    def check(self, request: SaveRequest) -> dict[str, Any]:
        return {}
'''

_SAVE_PAGE = """<label for="save-table">Table</label>
<tlc-table-field id="save-table" name="table_url"></tlc-table-field>
<label for="save-output">Output</label>
<input type="text" id="save-output" name="output_path" data-source="file" data-source-output data-accept="*.csv">
<button type="button" data-start>Save</button><p data-start-why></p>
<script>document.getElementById('save-output').dataSource = {suggestedName: function () { return 'saved.csv'; }};
</script>"""

# The chooser as a person sees it: how many there are, and whether the field is in the one there is.
CHOOSERS = """() => [document.querySelectorAll('.tlc-ds-wrapper').length,
  !!document.getElementById('save-output').closest('.tlc-ds-wrapper'),
  !!document.getElementById('save-output-ds-browse-btn')]"""


def _write_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, plugin: tuple[str, str], page: str
) -> Path:
    """The plugin (its class's name and its source) and its page, importable as ``name``."""
    class_name, source = plugin
    package = tmp_path / name
    package.mkdir()
    (package / "__init__.py").write_text(source, encoding="utf-8")
    manifest = _MANIFEST.replace("tlc_plugin_pick_NAME:PickPlugin", f"{name}:{class_name}")
    (package / "plugin.toml").write_text(manifest, encoding="utf-8")
    (package / "ui.html").write_text(page, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    importlib.invalidate_caches()
    assert write_tools([str(package)]) == 0
    return package


@pytest.fixture
def plugin_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    # A module name of its own per test: an imported module outlives the test that wrote it.
    name = f"tlc_plugin_pick_{abs(hash(request.node.name))}"
    return _write_plugin(tmp_path, monkeypatch, name, ("PickPlugin", _PLUGIN), _PAGE)


@pytest.fixture
def each_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    name = f"tlc_plugin_each_{abs(hash(request.node.name))}"
    return _write_plugin(tmp_path, monkeypatch, name, ("ImportPlugin", _EACH_PLUGIN), _EACH_PAGE)


@pytest.fixture
def join_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    name = f"tlc_plugin_join_{abs(hash(request.node.name))}"
    return _write_plugin(tmp_path, monkeypatch, name, ("JoinPlugin", _JOIN_PLUGIN), _JOIN_PAGE)


@pytest.fixture
def ship_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    name = f"tlc_plugin_ship_{abs(hash(request.node.name))}"
    return _write_plugin(tmp_path, monkeypatch, name, ("ShipPlugin", _SHIP_PLUGIN), _SHIP_PAGE)


@pytest.fixture
def save_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    name = f"tlc_plugin_save_{abs(hash(request.node.name))}"
    return _write_plugin(tmp_path, monkeypatch, name, ("SavePlugin", _SAVE_PLUGIN), _SAVE_PAGE)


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


def test_a_field_named_as_a_host_key_is_the_pages_to_send_not_the_models(plugin_dir: Path) -> None:
    # A preset's id: the page sends it, the job reads it from ctx.params, the model and the tool never have it.
    page = _PAGE.replace('<p id="pick-facts">', '<input name="_config_id" hidden><p id="pick-facts">')
    (plugin_dir / "ui.html").write_text(page, encoding="utf-8")
    assert request_page_problems(plugin_dir) == []


def test_a_field_kept_out_of_the_schema_needs_no_field_on_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What a caller's body may carry and no page or tool shows: not in the schema, the job's request output or repr.
    source = _PLUGIN.replace(
        "from pydantic import Field", "from pydantic import Field\nfrom pydantic.json_schema import SkipJsonSchema"
    ).replace(
        '    rows: int = Field(10, ge=1, le=50, description="How many rows")',
        '    rows: int = Field(10, ge=1, le=50, description="How many rows")\n'
        '    token: SkipJsonSchema[str] = Field("", exclude=True, repr=False)',
    )
    plugin_dir = _write_plugin(tmp_path, monkeypatch, "tlc_plugin_pick_kept_out", ("PickPlugin", source), _PAGE)
    assert request_page_problems(plugin_dir) == []
    assert "token" not in (plugin_dir / "mcp-tools.json").read_text(encoding="utf-8")
    with PluginHarness.from_manifest(plugin_dir) as harness:
        events = harness.run_job({"table_url": "s3://b/t", "token": "secret"})
    outputs = {event["name"]: event["value"] for event in events if event["event"] == "output"}
    assert outputs["request"] == {"table_url": "s3://b/t", "mode": "first", "rows": 10}
    assert "secret" not in repr(events)


def test_the_page_runs_on_the_runtime_and_its_plugin_answers_it(plugin_dir: Path) -> None:
    with PluginHarness.from_manifest(plugin_dir) as harness, open_page(harness) as page:
        page.frame.wait_for_function("() => document.querySelector('[data-start]').disabled")
        assert page.start_button() == (
            True,
            "Choose a table to enable Pick Rows.",
            "Choose a table to enable Pick Rows.",
        )
        assert page.frame.evaluate("document.getElementById('pick-rows').value") == "10", "the model's default"

        page.set("#pick-table", "s3://b/small", answered=True)
        assert page.start_button()[1] == "Rows: The table has 5 rows", "the plugin's own check answered"
        page.set("#pick-rows", "4")
        page.frame.wait_for_function("() => document.getElementById('pick-facts').textContent === '5 rows'")
        assert page.checked()[-1] == {"table_url": "s3://b/small", "mode": "first", "rows": 4}

        page.frame.click("[data-start]")
        page.frame.wait_for_function("() => !document.querySelector('[data-start]').disabled")
        assert page.started() == [{"table_url": "s3://b/small", "mode": "first", "rows": 4, "title": "first 4"}], (
            "named by the check's title"
        )
        assert page.toasts() == []

        page.set("#pick-table", GONE_TABLE)
        assert page.start_button()[1] == "This table no longer exists. Choose another."
        assert page.errors == []


def test_the_page_opens_as_a_hub_would_open_it(plugin_dir: Path) -> None:
    launched = {"resourceType": "table", "resourceUrls": ["s3://b/launched"]}
    with (
        PluginHarness.from_manifest(plugin_dir) as harness,
        open_page(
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


def test_a_test_hides_and_shows_the_page_as_the_hub_does(plugin_dir: Path) -> None:
    with PluginHarness.from_manifest(plugin_dir) as harness, open_page(harness, capabilities=["keep"]) as page:
        page.frame.evaluate(
            "window.heard = []; "
            "document.addEventListener('visibilitychange', () => heard.push(document.visibilityState))"
        )
        page.hide()
        assert page.frame.evaluate("heard") == ["hidden"]
        page.show()
        assert page.frame.evaluate("heard") == ["hidden", "visible"]
        assert page.errors == []


def test_a_table_list_is_a_field_of_the_page_and_sets_no_start_of_its_own(join_dir: Path) -> None:
    assert request_page_problems(join_dir) == []
    page = (join_dir / "ui.html").read_text(encoding="utf-8")
    (join_dir / "ui.html").write_text(page.replace('name="table_urls"', 'name="table_urls" min="2"'), encoding="utf-8")
    assert request_page_problems(join_dir) == [
        "The field table_urls sets its own start; the model's default and range are the page's"
    ]


def test_a_table_list_on_the_runtime_takes_a_list_and_its_rows_get_the_pages_detail(join_dir: Path) -> None:
    with PluginHarness.from_manifest(join_dir) as harness, open_page(harness) as page:
        page.set("#join-ref", "s3://b/ref")
        assert page.start_button()[1] == "Add two or more tables to enable Join Tables."
        page.set("#join-tables", ["s3://b/a"])
        assert page.start_button()[1] == "Add at least two tables."
        page.set("#join-tables", ["s3://b/a", "s3://b/b"])
        page.frame.wait_for_function("() => document.getElementById('join-facts').textContent === '2 tables'")
        assert page.checked()[-1] == {"reference_url": "s3://b/ref", "table_urls": ["s3://b/a", "s3://b/b"]}
        details = "() => [...document.querySelectorAll('.tlc-table-list-detail')].map(cell => cell.textContent)"
        assert page.frame.evaluate(details) == ["detail of s3://b/a", "detail of s3://b/b"]
        page.set("#join-tables", ["s3://b/a", GONE_TABLE])
        assert page.start_button()[1] == "table was not found. Remove it from the list."
        assert page.frame.evaluate("() => document.getElementById('join-tables').missing") == [GONE_TABLE]
        assert page.errors == []


def test_a_page_opened_for_several_tables_lists_those_its_table_fields_left(join_dir: Path) -> None:
    launched = {"resourceType": "table", "resourceUrls": ["s3://b/ref", "s3://b/a", "s3://b/b"]}
    with PluginHarness.from_manifest(join_dir) as harness, open_page(harness, context=launched) as page:
        page.frame.wait_for_function("() => document.getElementById('join-facts').textContent === '2 tables'")
        assert page.checked()[-1] == {"reference_url": "s3://b/ref", "table_urls": ["s3://b/a", "s3://b/b"]}
        assert page.errors == []


def test_a_start_marked_each_names_a_list_of_the_model(each_dir: Path) -> None:
    assert request_page_problems(each_dir) == []
    page = each_dir / "ui.html"
    page.write_text(_EACH_PAGE.replace('data-start-each="splits"', 'data-start-each="dataset"'), encoding="utf-8")
    assert request_page_problems(each_dir) == [
        "The start button's data-start-each names dataset, which is not a list in the request model"
    ]
    page.write_text(_EACH_PAGE.replace('data-start-each="splits"', 'data-start-each="parts"'), encoding="utf-8")
    assert request_page_problems(each_dir) == [
        "The start button's data-start-each names parts, which the request model doesn't have"
    ]


def test_a_check_list_is_a_list_of_the_model_for_fields_of_the_page(each_dir: Path) -> None:
    page = each_dir / "ui.html"
    listed = 'id="imp-splits" name="splits" data-check-list="splits" data-check-list-for="dataset"'
    page.write_text(_EACH_PAGE.replace('id="imp-splits" name="splits"', listed), encoding="utf-8")
    assert request_page_problems(each_dir) == []
    for marked, problem in [
        (
            listed.replace('data-check-list-for="dataset"', ""),
            "The check list splits names no source in data-check-list-for: the fields its ticks belong to",
        ),
        (
            listed.replace('"dataset"', '"dataset project"'),
            "The check list splits names project in data-check-list-for, which the page has no field for",
        ),
        (
            listed.replace('id="imp-splits" ', ""),
            "The check list splits has no name or no id: the runtime keeps its ticks by both",
        ),
    ]:
        page.write_text(_EACH_PAGE.replace('id="imp-splits" name="splits"', marked), encoding="utf-8")
        assert request_page_problems(each_dir) == [problem]
    on_dataset = 'id="imp-dataset" name="dataset" data-check-list="splits" data-check-list-for="splits"'
    page.write_text(_EACH_PAGE.replace('id="imp-dataset" name="dataset"', on_dataset), encoding="utf-8")
    assert request_page_problems(each_dir) == ["The check list dataset is not a list in the request model"]


def _start(page: PluginPage) -> None:
    page.frame.wait_for_function("() => !document.querySelector('[data-start]').disabled")
    page.frame.click("[data-start]")
    page.frame.wait_for_function("() => !document.querySelector('[data-start]').disabled")


def test_a_start_marked_each_starts_one_job_per_item_of_its_list(each_dir: Path) -> None:
    with PluginHarness.from_manifest(each_dir) as harness, open_page(harness) as page:
        page.set("#imp-dataset", "squad")
        page.set("#imp-splits", "train\n\ntest\n")
        _start(page)
        assert page.started() == [
            {"dataset": "squad", "splits": "train"},
            {"dataset": "squad", "splits": "test"},
        ], "one job per line, in the field's order, each body a line as the field holds it"

        page.set("#imp-splits", "train")
        _start(page)
        page.set("#imp-splits", "")
        _start(page)
        assert page.started()[2:] == [
            {"dataset": "squad", "splits": "train"},
            {"dataset": "squad", "splits": ""},
        ], "one item or none: one job with the form as it is"
        assert page.toasts() == []
        assert page.errors == []


def test_a_start_marked_each_on_a_list_gives_each_job_a_list_of_one(each_dir: Path) -> None:
    (each_dir / "ui.html").write_text(
        _EACH_PAGE.replace(
            '<textarea id="imp-splits" name="splits"></textarea>',
            '<select multiple id="imp-splits" name="splits"><option>train</option><option>val</option>'
            "<option>test</option></select>",
        ),
        encoding="utf-8",
    )
    assert request_page_problems(each_dir) == []
    with PluginHarness.from_manifest(each_dir) as harness, open_page(harness) as page:
        page.set("#imp-dataset", "squad")
        page.frame.select_option("#imp-splits", ["val", "test"])
        _start(page)
        assert page.started() == [{"dataset": "squad", "splits": ["val"]}, {"dataset": "squad", "splits": ["test"]}]
        assert page.errors == []


def test_a_refused_start_marked_each_starts_no_more(each_dir: Path) -> None:
    with PluginHarness.from_manifest(each_dir) as harness, open_page(harness, run_answer={"error": "No room"}) as page:
        page.set("#imp-dataset", "squad")
        page.set("#imp-splits", "train\nval")
        _start(page)
        assert page.started() == [{"dataset": "squad", "splits": "train"}], "the refusal stopped the rest"
        assert page.toasts() == [("No room", "error")]


def test_a_start_marked_each_refused_part_way_says_how_many_started(each_dir: Path) -> None:
    answers = [{"job_id": "job-1", "status": "queued"}, {"error": "No room"}]
    with PluginHarness.from_manifest(each_dir) as harness, open_page(harness, run_answer=answers) as page:
        page.set("#imp-dataset", "squad")
        page.set("#imp-splits", "train\nval\ntest")
        _start(page)
        assert [body["splits"] for body in page.started()] == ["train", "val"], "the refusal stopped the rest"
        assert page.toasts() == [("Started 1 of 3 jobs. No room", "error")]


def test_the_modes_a_page_shows_a_field_in_are_the_modes_its_model_uses_it_in(ship_dir: Path) -> None:
    assert request_page_problems(ship_dir) == []
    page = (ship_dir / "ui.html").read_text(encoding="utf-8")
    strayed = (
        page
        .replace('<div data-modes="csv xlsx">', '<div data-modes="csv">')
        .replace('<p data-modes="csv">', '<p data-modes="csv xlsx">')
        .replace("</form>", '</form><p data-modes="coco">A file.</p>')
    )
    # The <p> outside the form is the page's own: no data-mode-field is around it.
    (ship_dir / "ui.html").write_text(strayed, encoding="utf-8")
    assert request_page_problems(ship_dir) == [
        "The page shows columns when format is csv; the request model uses it when format is csv or xlsx",
        "The page shows separator when format is csv or xlsx; the request model uses it when format is csv",
    ]
    (ship_dir / "ui.html").write_text(page.replace('data-mode-field="format"', 'data-mode-field="kind"'), "utf-8")
    assert request_page_problems(ship_dir)[0] == "data-mode-field names kind, which the request model doesn't have"


def test_an_input_marked_data_source_gets_the_chooser_around_it_and_keeps_its_value(save_dir: Path) -> None:
    kept = {"table_url": "s3://b/t", "output_path": "/data/out.csv"}
    with (
        PluginHarness.from_manifest(save_dir) as harness,
        open_page(harness, capabilities=["keep"], state=kept) as page,
    ):
        page.frame.wait_for_function("() => document.getElementById('save-output').value === '/data/out.csv'")
        assert page.frame.evaluate(CHOOSERS) == [1, True, True], "one chooser, built around the form's own field"
        page.set("#save-output", "s3://b/exports/x.csv", answered=True)
        page.frame.click("[data-start]")
        page.frame.wait_for_function("() => !document.querySelector('[data-start]').disabled")
        assert page.started()[-1]["output_path"] == "s3://b/exports/x.csv"
        assert page.errors == []


# A page that builds the chooser around its field itself, as the SDK's script lets it.
_OWN_CHOOSER = """<script>(function () {
  var field = document.getElementById('save-output'), holder = document.createElement('div');
  holder.innerHTML = _tlcDataSourceHtml(field.id, {});
  var widget = holder.firstChild, made = widget.querySelector('input[type="text"]');
  field.parentNode.insertBefore(widget, field);
  made.parentNode.replaceChild(field, made);
})();"""


def test_a_page_that_builds_its_own_chooser_gets_no_second_one(save_dir: Path) -> None:
    (save_dir / "ui.html").write_text(_SAVE_PAGE.replace("<script>", _OWN_CHOOSER, 1), encoding="utf-8")
    with PluginHarness.from_manifest(save_dir) as harness, open_page(harness) as page:
        page.frame.wait_for_function("() => document.querySelector('[data-start]').disabled")
        assert page.frame.evaluate(CHOOSERS) == [1, True, True]
        assert page.errors == []


def test_a_group_of_radios_is_a_choice_of_the_model(ship_dir: Path) -> None:
    page = (ship_dir / "ui.html").read_text(encoding="utf-8")
    select = page[page.index('<select id="ship-format"') : page.index("</select>") + len("</select>")]
    radios = (
        '<fieldset><legend>Format</legend><input type="radio" id="ship-csv" name="format" value="csv">'
        '<input type="radio" id="ship-xlsx" name="format" value="xlsx">'
        '<input type="radio" id="ship-coco" name="format" value="coco"></fieldset>'
    )
    (ship_dir / "ui.html").write_text(page.replace(select, radios), encoding="utf-8")
    assert request_page_problems(ship_dir) == [], "a radio's value is its choice, not a start of its own"
    strayed = radios.replace('<input type="radio" id="ship-xlsx" name="format" value="xlsx">', "").replace(
        'value="csv">', 'value="csv" checked>'
    )
    (ship_dir / "ui.html").write_text(page.replace(select, strayed), encoding="utf-8")
    assert request_page_problems(ship_dir) == [
        "The field format sets its own start; the model's default and range are the page's",
        "The choices of format are ['csv', 'coco']; the model's are ['csv', 'xlsx', 'coco']",
    ]
