# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""One request model: the run body, the job's ``ctx.request``, ``POST /check`` and the MCP tool."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, ClassVar, Literal

import pytest
from pydantic import BaseModel, Field, model_validator

from tlc_plugin_sdk.contract import ComputePlugin
from tlc_plugin_sdk.harness import PluginHarness
from tlc_plugin_sdk.mcp import Tool, request_tool, stale_tools
from tlc_plugin_sdk.request import (
    HOST_KEYS,
    Checked,
    Place,
    RequestProblems,
    RunRequest,
    plugin_fields,
    validate_request,
)
from tlc_plugin_sdk.worker import _Worker

if TYPE_CHECKING:
    from pathlib import Path

    from tlc_plugin_sdk.job_context import JobContext


class Part(BaseModel):
    name: str
    rows: int


class CutRequest(RunRequest):
    """Cut a table into two parts.

    The first part takes first_pct of the rows,
    the second the rest.
    """

    tool = "cut"
    tool_title = "Cut a table"
    outputs: ClassVar[Mapping[str, Any]] = {"parts": list[Part]}

    table_url: str = Field(description="The table to cut")
    mode: Literal["even", "first"] = "even"
    first_pct: int = Field(50, ge=1, le=99, description="The first part's share")

    @model_validator(mode="after")
    def _even_is_half(self) -> CutRequest:
        if self.mode == "even" and self.first_pct != 50:
            msg = "An even cut is 50 percent"
            raise ValueError(msg)
        return self

    def title(self) -> str:
        return f"{self.table_url.rsplit('/', 1)[-1]} · {self.first_pct}"


class CutPlugin(ComputePlugin):
    request_model = CutRequest

    def __init__(self) -> None:
        self.seen: list[Any] = []

    def get_ui_fragment(self) -> str:
        return "<div></div>"

    def check(self, request: CutRequest) -> dict[str, Any]:
        if request.table_url.endswith("/empty"):
            msg = "The table has no rows"
            raise RequestProblems.one(msg, "table_url")
        return {"rows": 10, "first": request.first_pct // 10}

    def run_job(self, ctx: JobContext) -> None:
        self.seen.append(ctx.request)
        ctx.output("parts", [Part(name="first", rows=5)])


def _run(tmp_path: Path, plugin: ComputePlugin, params: dict[str, Any]) -> list[dict[str, Any]]:
    worker = _Worker(plugin, "cut", tmp_path / "state")
    job = worker.start_job("j1", params)
    assert job.wait(5)
    events = []
    while not job.events.empty():
        events.append(job.events.get_nowait())
    return events


def test_a_request_field_cannot_take_a_host_key() -> None:
    with pytest.raises(TypeError, match="project_name"):

        class Bad(RunRequest):
            project_name: str = ""


def test_host_keys_and_underscored_keys_never_reach_the_model() -> None:
    body = {"table_url": "s3://t", "project_name": "p", "title": "x", "_identity": {}, "run_target": {}}
    assert plugin_fields(body) == {"table_url": "s3://t"}
    assert {"project_root_url", "credential_connection_ids", "job_id"} <= HOST_KEYS
    assert validate_request(CutRequest, body) == CutRequest(table_url="s3://t")


def test_a_refused_body_names_its_fields_and_keeps_the_plugins_sentence() -> None:
    with pytest.raises(RequestProblems) as caught:
        validate_request(CutRequest, {"table_url": "s3://t", "first_pct": 0, "colour": "red"})
    fields = {p["field"] for p in caught.value.problems}
    assert fields == {"first_pct", "colour"}
    with pytest.raises(RequestProblems, match=r"^An even cut is 50 percent$"):
        validate_request(CutRequest, {"table_url": "s3://t", "first_pct": 40})


def test_the_job_runs_with_the_validated_request_and_reports_title_and_request(tmp_path: Path) -> None:
    plugin = CutPlugin()
    events = _run(tmp_path, plugin, {"table_url": "s3://p/t", "mode": "first", "first_pct": 30, "title": "x"})
    assert events[-1]["event"] == "done"
    assert plugin.seen == [CutRequest(table_url="s3://p/t", mode="first", first_pct=30)]
    outputs = {e["name"]: e["value"] for e in events if e["event"] == "output"}
    assert outputs["title"] == "t · 30"
    assert outputs["request"] == {"table_url": "s3://p/t", "mode": "first", "first_pct": 30}
    assert outputs["parts"] == [{"name": "first", "rows": 5}]


def test_a_body_the_model_or_the_check_refuses_is_the_jobs_error(tmp_path: Path) -> None:
    plugin = CutPlugin()
    terminal = _run(tmp_path, plugin, {"table_url": "s3://p/t", "first_pct": 101})[-1]
    assert terminal["event"] == "error"
    assert terminal["message"].startswith("first_pct: ")
    terminal = _run(tmp_path, plugin, {"table_url": "s3://p/empty"})[-1]
    assert terminal == {"event": "error", "message": "table_url: The table has no rows", "job_id": "j1"}
    assert plugin.seen == []


def test_check_answers_with_the_title_and_facts_or_problems(tmp_path: Path) -> None:
    with PluginHarness(CutPlugin(), plugin_id="cut", config_root=tmp_path) as harness:
        good = harness.post("/check", json_body={"table_url": "s3://p/t", "mode": "first", "first_pct": 30})
        assert good.status_code == 200
        assert good.json() == {"ok": True, "title": "t · 30", "facts": {"rows": 10, "first": 3}, "page": {}}
        assert "request_check" in harness.get("/health").json()["capabilities"]
        bad = harness.post("/check", json_body={"table_url": "s3://p/empty", "project_name": "p"}).json()
        assert bad == {
            "ok": False,
            "problems": [{"field": "table_url", "message": "The table has no rows"}],
            "facts": {},
            "page": {},
        }


def test_a_refusal_carries_what_the_check_found(tmp_path: Path) -> None:
    class Found(CutPlugin):
        def check(self, request: CutRequest) -> dict[str, Any]:
            msg = "The tables differ"
            raise RequestProblems.one(msg, "table_url", facts={"differing": ["label"]})

    with PluginHarness(Found(), plugin_id="cut") as harness:
        answer = harness.post("/check", json_body={"table_url": "s3://b/t"}).json()
    assert answer == {
        "ok": False,
        "problems": [{"field": "table_url", "message": "The tables differ"}],
        "facts": {"differing": ["label"]},
        "page": {},
    }


def test_a_check_says_apart_what_people_read_and_what_only_the_page_draws(tmp_path: Path) -> None:
    class Drawn(CutPlugin):
        def check(self, request: CutRequest) -> Checked:
            if request.table_url.endswith("/empty"):
                msg = "The table has no rows"
                raise RequestProblems.one(msg, "table_url", facts={"rows": 0}, page={"columns": ["a"]})
            return Checked(facts={"rows": 10}, page={"columns": [["a", "int"], ["b", "str"]]})

    with PluginHarness(Drawn(), plugin_id="cut", config_root=tmp_path) as harness:
        good = harness.post("/check", json_body={"table_url": "s3://p/t"}).json()
        bad = harness.post("/check", json_body={"table_url": "s3://p/empty"}).json()
    assert good == {
        "ok": True,
        "title": "t · 50",
        "facts": {"rows": 10},
        "page": {"columns": [["a", "int"], ["b", "str"]]},
    }
    assert bad["facts"] == {"rows": 0}
    assert bad["page"] == {"columns": ["a"]}


def test_a_plugin_without_a_request_model_has_no_check_route(tmp_path: Path) -> None:
    from litestar import post

    class Plain(ComputePlugin):
        def get_ui_fragment(self) -> str:
            return "<div></div>"

    with PluginHarness(Plain(), plugin_id="plain", config_root=tmp_path) as harness:
        assert harness.post("/check", json_body={}).status_code in (404, 405)
        assert "request_check" not in harness.get("/health").json()["capabilities"]

    @post("/check", sync_to_thread=False)
    def own_check(data: dict[str, Any]) -> dict[str, Any]:
        return {"mine": True}

    class Own(Plain):
        def get_route_handlers(self) -> list[Any]:
            return [own_check]

    with PluginHarness(Own(), plugin_id="own", config_root=tmp_path) as harness:
        assert harness.post("/check", json_body={}).json() == {"mine": True}, "a route of its own stays its own"

    class Shadow(CutPlugin):
        def get_route_handlers(self) -> list[Any]:
            return [own_check]

    with PluginHarness(Shadow(), plugin_id="shadow", config_root=tmp_path) as harness:
        answer = harness.post("/check", json_body={"table_url": "s3://p/t"}).json()
        assert "mine" not in answer, "a plugin with a request model has the worker's check"


def test_the_page_carries_the_model_its_fields_start_from(tmp_path: Path) -> None:
    import json

    from tlc_plugin_sdk.asgi_app import request_schema_block

    with PluginHarness(CutPlugin(), plugin_id="cut", config_root=tmp_path) as harness:
        page = harness.get("/ui").text
    block = request_schema_block(CutRequest)
    assert page.startswith(block)
    schema = json.loads(block.split(">", 1)[1].rsplit("</script>", 1)[0])
    assert schema == CutRequest.model_json_schema()

    class Sly(RunRequest):
        """Never ends a page's script: </script><script>alert(1)</script>, nor opens a comment: <!--<script>"""

        tool = "sly"

    assert block.count("</script>") == 1
    sly = request_schema_block(Sly)
    assert sly.count("<") == 2, "only its own tags"
    assert json.loads(sly.split(">", 1)[1].rsplit("</script>", 1)[0])["description"] == Sly.__doc__


def test_the_tool_is_the_model() -> None:
    tool = request_tool(CutRequest)
    assert (tool.name, tool.title, tool.description, tool.operation.kind) == (
        "cut",
        "Cut a table",
        "Cut a table into two parts.\n\nThe first part takes first_pct of the rows, the second the rest.",
        "job",
    )
    schema = tool.inputSchema
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["table_url"]
    assert schema["properties"]["first_pct"] == {
        "default": 50,
        "description": "The first part's share",
        "maximum": 99,
        "minimum": 1,
        "type": "integer",
    }
    assert "title" not in schema
    assert tool.outputSchema is None
    assert tool.jobOutputs is not None
    assert tool.jobOutputs["parts"] == {
        "$defs": {
            "Part": {
                "properties": {"name": {"type": "string"}, "rows": {"type": "integer"}},
                "required": ["name", "rows"],
                "type": "object",
            }
        },
        "items": {"$ref": "#/$defs/Part"},
        "type": "array",
    }, "no titles made up from names, as in the input schema"
    assert Tool.from_dict(json.loads(json.dumps(tool.to_dict()))) == tool


def test_an_output_field_named_title_is_described() -> None:
    class Book(BaseModel):
        title: str

    class ShelveRequest(RunRequest):
        """Shelve books."""

        tool = "shelve"
        outputs: ClassVar[Mapping[str, Any]] = {"books": list[Book]}

    books = request_tool(ShelveRequest).jobOutputs
    assert books is not None
    assert books["books"]["$defs"]["Book"]["properties"] == {"title": {"type": "string"}}


def test_text_is_taken_without_the_spaces_around_it() -> None:
    assert validate_request(CutRequest, {"table_url": "  s3://b/t \n"}).table_url == "s3://b/t"


def test_a_plugins_page_is_the_ui_html_beside_its_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = tmp_path / "tlc_plugin_beside"
    package.mkdir()
    (package / "__init__.py").write_text(
        "from tlc_plugin_sdk.contract import ComputePlugin\n\nclass Beside(ComputePlugin):\n    pass\n",
        encoding="utf-8",
    )
    (package / "ui.html").write_text("<p>Beside</p>", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    import importlib

    plugin = importlib.import_module("tlc_plugin_beside").Beside()
    assert plugin.get_ui_fragment() == "<p>Beside</p>"
    (package / "ui.html").write_text("<p>Edited</p>", encoding="utf-8")
    assert plugin.get_ui_fragment() == "<p>Edited</p>", "an edit shows without a restart"


def test_job_outputs_belong_to_job_tools() -> None:
    from tlc_plugin_sdk.mcp import Operation

    with pytest.raises(ValueError, match="jobOutputs"):
        Tool("t", "T", "d", {"type": "object"}, Operation("route", "GET", "/r"), jobOutputs={"x": {}})


_PROBE = """
from pydantic import Field
from tlc_plugin_sdk.contract import ComputePlugin
from tlc_plugin_sdk.request import RunRequest

class ProbeRequest(RunRequest):
    \"\"\"Probe a table.\"\"\"

    tool = "probe"
    table_url: str = Field(description="The table")

class ProbePlugin(ComputePlugin):
    request_model = ProbeRequest

    def get_ui_fragment(self):
        return ""
"""


def test_stale_tools_reads_the_manifest_and_compares(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = tmp_path / "tlc_plugin_probe_tools"
    package.mkdir()
    (package / "__init__.py").write_text(_PROBE, encoding="utf-8")
    (package / "plugin.toml").write_text(
        'id = "probe"\n[runtime]\nentrypoint = "tlc_plugin_probe_tools:ProbePlugin"\n[mcp]\ntools = "mcp-tools.json"\n',
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    assert "missing" in (stale_tools(package) or "")
    (package / "mcp-tools.json").write_text("{}", encoding="utf-8")
    assert "stale" in (stale_tools(package) or "")
    from tlc_plugin_sdk.mcp import main

    assert main([str(package)]) == 0
    assert stale_tools(package) is None
    assert main([str(package), "--check"]) == 0
    tools = json.loads((package / "mcp-tools.json").read_text(encoding="utf-8"))["tools"]
    assert [tool["name"] for tool in tools] == ["probe"]


_LISTED = """
from tlc_plugin_sdk.contract import {base}
from tlc_plugin_sdk.mcp import ListColumn, Operation, PluginList
{request}

class ListedPlugin({base}):
    {body}

    def get_ui_fragment(self):
        return ""
"""
_ZOO = """PluginList(
        "models", "Models", "The models it trains.", "name", ("name",),
        (ListColumn("name", "Name", "string"),), Operation("route", "GET", "/models"),
    )"""
_PROBE_REQUEST = """
from tlc_plugin_sdk.request import RunRequest

class ProbeRequest(RunRequest):
    \"\"\"Probe a table.\"\"\"

    tool = "probe"
    table_url: str
"""


def _listed_plugin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    *,
    mcp: str,
    lists: bool = True,
    request_model: bool = False,
    service: bool = False,
    pyproject: bool = False,
) -> Path:
    """A plugin package declaring lists or not, with a request model or not, and the [mcp] table given."""
    package = tmp_path / name
    package.mkdir()
    body = "\n    ".join([
        *(["request_model = ProbeRequest"] if request_model else []),
        *([f"lists = ({_ZOO},)"] if lists else []),
    ])
    (package / "__init__.py").write_text(
        _LISTED.format(
            base="HubPlugin" if service else "ComputePlugin",
            request=_PROBE_REQUEST if request_model else "",
            body=body or "pass",
        ),
        encoding="utf-8",
    )
    kind = 'kind = "service"' if service else ""
    table = f'id = "{name}"\n{kind}\n[runtime]\nentrypoint = "{name}:ListedPlugin"\n'
    if pyproject:
        (package / "pyproject.toml").write_text(
            '[project]\nname = "x"\n[tool.tlc-compute]\n'
            + table.replace("[runtime]", "[tool.tlc-compute.runtime]")
            + mcp.replace("[mcp]", "[tool.tlc-compute.mcp]"),
            encoding="utf-8",
        )
    else:
        (package / "plugin.toml").write_text(table + mcp, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    return package


def test_stale_lists_reads_the_manifest_and_compares(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tlc_plugin_sdk.mcp import main, stale_lists

    package = _listed_plugin(
        tmp_path, monkeypatch, "tlc_plugin_zoo_lists", mcp='[mcp]\nlists = "mcp-lists.json"\n', service=True
    )
    assert "missing" in (stale_lists(package) or "")
    (package / "mcp-lists.json").write_text("{}", encoding="utf-8")
    assert "stale" in (stale_lists(package) or "")
    assert main([str(package), "--check"]) == 1
    assert main([str(package)]) == 0
    assert stale_lists(package) is None
    assert main([str(package), "--check"]) == 0
    lists = json.loads((package / "mcp-lists.json").read_text(encoding="utf-8"))["lists"]
    assert [declared["name"] for declared in lists] == ["models"]
    assert not (package / "mcp-tools.json").exists()


def test_the_generator_writes_tools_and_lists_and_leaves_hand_written_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tlc_plugin_sdk.mcp import main, stale_lists

    both = '[mcp]\ntools = "mcp-tools.json"\nlists = "mcp-lists.json"\n'
    package = _listed_plugin(tmp_path, monkeypatch, "tlc_plugin_zoo_both", mcp=both, request_model=True)
    assert main([str(package)]) == 0
    assert stale_tools(package) is None
    assert stale_lists(package) is None
    by_hand = _listed_plugin(tmp_path, monkeypatch, "tlc_plugin_zoo_by_hand", mcp=both, pyproject=True)
    (by_hand / "mcp-tools.json").write_text('{"tools": []}\n', encoding="utf-8")
    assert main([str(by_hand)]) == 0
    assert (by_hand / "mcp-tools.json").read_text(encoding="utf-8") == '{"tools": []}\n', "a plugin's own tools stay"
    assert stale_lists(by_hand) is None
    assert main([str(by_hand), "--check"]) == 0


def test_lists_and_the_manifest_must_go_together(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tlc_plugin_sdk.mcp import main, request_tool, stale_lists, tools_document

    unnamed = _listed_plugin(
        tmp_path, monkeypatch, "tlc_plugin_zoo_unnamed", mcp='[mcp]\ntools = "mcp-tools.json"\n', request_model=True
    )
    import importlib

    model = importlib.import_module("tlc_plugin_zoo_unnamed").ListedPlugin.request_model
    (unnamed / "mcp-tools.json").write_text(tools_document([request_tool(model)]), encoding="utf-8")
    assert "names no [mcp] lists file" in (stale_lists(unnamed) or "")
    assert stale_tools(unnamed) is None, "the tool file's check is about the tools alone"
    assert main([str(unnamed)]) == 1
    unlisted = _listed_plugin(
        tmp_path, monkeypatch, "tlc_plugin_zoo_unlisted", mcp='[mcp]\nlists = "mcp-lists.json"\n', lists=False
    )
    assert "declares no lists" in (stale_lists(unlisted) or "")
    assert main([str(unlisted)]) == 1
    assert not (unlisted / "mcp-lists.json").exists()
    neither = _listed_plugin(tmp_path, monkeypatch, "tlc_plugin_zoo_neither", mcp="", lists=False)
    assert stale_lists(neither) is None
    assert main([str(neither)]) == 1


class SaveRequest(RunRequest):
    """Save a table somewhere."""

    tool: ClassVar[str] = "save"
    table_url: str = Field(min_length=1)
    output_path: str = Field("", json_schema_extra={"start_only": "Choose where to save it"})
    note: str = Field("", json_schema_extra={"start_only": True})


class SavePlugin(ComputePlugin):
    request_model = SaveRequest

    def get_ui_fragment(self) -> str:
        return "<div></div>"

    def check(self, request: SaveRequest) -> Checked:
        if request.table_url.endswith("/gone"):
            msg = "The table can't be opened"
            raise RequestProblems.one(msg, "table_url", page={"name": "t"})
        return Checked(facts={"rows": 3}, page={"name": "t.csv"})

    def run_job(self, ctx: JobContext) -> None:
        ctx.output("saved", ctx.request.output_path)


def test_a_start_only_field_is_required_by_the_schema_and_the_tool() -> None:
    assert SaveRequest.model_json_schema()["required"] == ["table_url", "output_path", "note"]
    assert request_tool(SaveRequest).inputSchema["required"] == ["table_url", "output_path", "note"]
    assert CutRequest.model_json_schema().get("required") == ["table_url"], "other models as they were"


def test_the_check_runs_without_a_start_only_field_and_refuses_it_beside_what_it_found(tmp_path: Path) -> None:
    with PluginHarness(SavePlugin(), plugin_id="save", config_root=tmp_path) as harness:
        empty = harness.post("/check", json_body={"table_url": "s3://p/t", "note": "n"}).json()
        whole = harness.post("/check", json_body={"table_url": "s3://p/t", "output_path": "/x", "note": "n"}).json()
        gone = harness.post("/check", json_body={"table_url": "s3://p/gone"}).json()
    assert empty == {
        "ok": False,
        "problems": [{"field": "output_path", "message": "Choose where to save it"}],
        "facts": {"rows": 3},
        "page": {"name": "t.csv"},
    }
    assert whole["ok"] is True
    assert gone["problems"] == [
        {"field": "table_url", "message": "The table can't be opened"},
        {"field": "output_path", "message": "Choose where to save it"},
        {"field": "note", "message": "Fill this in"},
    ]
    assert gone["page"] == {"name": "t"}


def test_a_start_refuses_an_empty_start_only_field(tmp_path: Path) -> None:
    terminal = _run(tmp_path, SavePlugin(), {"table_url": "s3://p/t", "note": "n"})[-1]
    assert terminal == {"event": "error", "message": "output_path: Choose where to save it", "job_id": "j1"}
    events = _run(tmp_path, SavePlugin(), {"table_url": "s3://p/t", "output_path": "/x", "note": "n"})
    assert {e["name"]: e["value"] for e in events if e["event"] == "output"}["saved"] == "/x"


class ShipRequest(RunRequest):
    """Ship a table in a format."""

    tool: ClassVar[str] = "ship"
    format: Literal["csv", "xlsx", "coco"]
    columns: list[str] = Field(
        default_factory=list,
        json_schema_extra={"when": {"format": ["csv", "xlsx"]}, "required_in_mode": "Tick at least one column"},
        description="The columns to write",
    )
    separator: Literal[",", ";"] = Field(",", json_schema_extra={"when": {"format": "csv"}})
    name: str = Field("", json_schema_extra={"when": {"format": ["coco"]}, "required_in_mode": True})
    output_path: str = Field("", json_schema_extra={"when": {"format": ["coco"]}, "start_only": True})


def test_a_field_outside_its_modes_is_dropped_before_it_is_validated() -> None:
    request = ShipRequest.model_validate({"format": "coco", "columns": ["a"], "separator": "|", "name": "n"})
    assert (request.columns, request.separator) == ([], ","), "another mode's value neither refuses nor arrives"
    request = ShipRequest.model_validate({"format": "csv", "columns": ["a"], "separator": ";", "name": "n"})
    assert (request.columns, request.separator, request.name) == (["a"], ";", "")
    with pytest.raises(RequestProblems) as caught:
        validate_request(ShipRequest, {"format": "csv", "columns": ["a"], "separator": "|"})
    assert [problem["field"] for problem in caught.value.problems] == ["separator"], "in its mode, it is validated"


def test_a_field_its_modes_require_is_refused_empty_only_there() -> None:
    with pytest.raises(RequestProblems) as caught:
        validate_request(ShipRequest, {"format": "xlsx"})
    assert caught.value.problems == [{"field": "columns", "message": "Tick at least one column"}]
    with pytest.raises(RequestProblems) as caught:
        validate_request(ShipRequest, {"format": "coco"})
    assert caught.value.problems == [{"field": "name", "message": "Fill this in"}]
    assert validate_request(ShipRequest, {"format": "coco", "name": "n"}).columns == []


def test_a_start_only_field_outside_its_modes_is_not_asked_for() -> None:
    request = validate_request(ShipRequest, {"format": "csv", "columns": ["a"]}, to_start=True)
    assert request.output_path == ""
    with pytest.raises(RequestProblems) as caught:
        validate_request(ShipRequest, {"format": "coco", "name": "n"}, to_start=True)
    assert caught.value.problems == [{"field": "output_path", "message": "Fill this in"}]


def test_the_tool_says_each_fields_modes() -> None:
    properties = request_tool(ShipRequest).inputSchema["properties"]
    assert properties["columns"]["description"] == (
        "The columns to write. Only when format is csv or xlsx, and required then."
    )
    assert properties["separator"]["description"] == "Only when format is csv."
    assert properties["name"]["description"] == "Only when format is coco, and required then."
    assert "description" not in properties["format"]


def test_a_mode_naming_no_field_of_the_model_is_refused_when_the_class_is_defined() -> None:
    with pytest.raises(TypeError, match="names no field"):

        class Wrong(RunRequest):
            columns: list[str] = Field(default_factory=list, json_schema_extra={"when": {"fromat": ["csv"]}})


class WriteRequest(RunRequest):
    output_path: Place = ""


def test_a_place_is_an_absolute_path_or_a_bucket_url() -> None:
    assert validate_request(WriteRequest, {"output_path": "s3://b/out/"}).output_path == "s3://b/out"
    assert validate_request(WriteRequest, {"output_path": " ~/out"}).output_path == os.path.expanduser("~/out")
    assert validate_request(WriteRequest, {}).output_path == "", "empty is the field's to say"
    with pytest.raises(RequestProblems) as caught:
        validate_request(WriteRequest, {"output_path": "relative/out"})
    assert caught.value.problems == [
        {"field": "output_path", "message": "Give an absolute path or a bucket URL, not 'relative/out'"}
    ]
