# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Declarations cannot escape plugin namespaces or carry authorization policy, and a list is declared whole."""

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tlc_plugin_sdk.mcp import (
    LIST_COLUMN_TYPES,
    ListColumn,
    Operation,
    PluginList,
    Tool,
    lists_document,
    load_lists,
    load_tools,
)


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


# ---------------------------------------------------------------------------------------------------------------------
# Lists
# ---------------------------------------------------------------------------------------------------------------------


_MODELS = PluginList(
    name="models",
    title="Models",
    description="The models this plugin can train.",
    identity="name",
    default_columns=("name", "family"),
    columns=(
        ListColumn("name", "Name", "string", "The model's name, as model_name takes it."),
        ListColumn("family", "Family", "category", values=("ResNet", "ViT")),
        ListColumn("tags", "Tags", "string", several=True),
        ListColumn("image_size", "Image size", "int", "Pixels on a side."),
        ListColumn("price", "Price", "money", currency="currency"),
        ListColumn("currency", "Currency", "category", values=("USD", "EUR")),
        ListColumn("pretrained", "Pretrained", "bool"),
        ListColumn("released", "Released", "date"),
        ListColumn("source", "Source", "category", values=("hub", "local"), scope=True, default="hub"),
    ),
    route=Operation("route", "GET", "/models", query=("source",)),
)


def models_list(**changes: Any) -> PluginList:
    """A model zoo (a name, a family to choose from, a size, a price, the source it is scoped to), changed."""
    return replace(_MODELS, **changes)


def test_a_list_round_trips_through_its_document_without_importing_the_plugin(tmp_path: Path) -> None:
    (tmp_path / "__init__.py").write_text("raise RuntimeError('must not import')")
    (tmp_path / "lists.json").write_text(lists_document([models_list()]))
    (declared,) = load_lists(tmp_path, "lists.json")
    assert declared == _MODELS
    written = json.loads(lists_document([models_list()]))["lists"][0]
    assert written["route"] == {"kind": "route", "method": "GET", "path": "/models", "query": ["source"]}
    assert written["columns"][0] == {
        "name": "name",
        "display_name": "Name",
        "type": "string",
        "description": "The model's name, as model_name takes it.",
    }, "a column writes only what it sets beyond its name, display name and type"
    assert written["columns"][-1] == {
        "name": "source",
        "display_name": "Source",
        "type": "category",
        "values": ["hub", "local"],
        "scope": True,
        "default": "hub",
    }


def test_the_list_vocabulary_is_the_query_engines_and_holds_the_catalogs() -> None:
    from typing import get_args

    from tlc_plugin_sdk.infrastructure.types import ColumnType

    assert LIST_COLUMN_TYPES == ("string", "category", "int", "float", "money", "bool", "date")
    assert set(get_args(ColumnType)) <= set(LIST_COLUMN_TYPES)


def _column(name: str, /, **changes: Any) -> ListColumn:
    return replace(ListColumn(name, name.title(), "string"), **changes)


_NAME = "name"


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"route": Operation("route", "POST", "/models", query=("source",))}, "GET route"),
        ({"route": Operation("job")}, "GET route"),
        ({"route": Operation("route", "GET", "/models/{family}", query=("source",))}, "identifier"),
        ({"route": Operation("route", "GET", "/models")}, "no query field for: source"),
        ({"route": Operation("route", "GET", "/models", query=("source", "page"))}, "no scope column: page"),
        ({"identity": "nothing"}, "identity"),
        ({"identity": "tags"}, "identity"),
        ({"identity": "source"}, "identity"),
        ({"default_columns": ("name", "nothing")}, "doesn't declare: nothing"),
        ({"default_columns": ("name", "name")}, "default columns, each once"),
        ({"default_columns": ()}, "default columns, each once"),
        ({"columns": (_column(_NAME), _column(_NAME))}, "a column twice"),
        ({"columns": ()}, "1 to 32 columns"),
        ({"columns": tuple(_column(f"c{index}") for index in range(33))}, "1 to 32 columns"),
        ({"name": "Models"}, "not a name"),
        ({"name": "m" * 65}, "not a name"),
        ({"title": ""}, "title"),
        ({"title": "t" * 121}, "title"),
        ({"description": "d" * 1001}, "description"),
    ],
)
def test_a_list_is_refused_with_the_rule_it_breaks(changes: dict[str, object], says: str) -> None:
    with pytest.raises(ValueError, match=re.escape(says)):
        models_list(**changes)


def test_a_money_column_names_a_declared_currency_column_of_text() -> None:
    price = ListColumn("price", "Price", "money", currency="size")
    columns = (_column(_NAME), price, ListColumn("size", "Size", "int"))
    with pytest.raises(ValueError, match="currency column 'size'"):
        models_list(columns=columns, default_columns=(_NAME,), route=Operation("route", "GET", "/models"))
    with pytest.raises(ValueError, match="currency column 'cash'"):
        models_list(
            columns=(_column(_NAME), ListColumn("price", "Price", "money", currency="cash")),
            default_columns=(_NAME,),
            route=Operation("route", "GET", "/models"),
        )


def test_an_identity_is_never_named_as_an_answers_values() -> None:
    with pytest.raises(ValueError, match="not named values"):
        models_list(columns=(_column("values"),), identity="values", default_columns=("values",))


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"type": "text"}, "none of string, category"),
        ({"type": "money"}, "without its currency column"),
        ({"currency": "currency"}, "only a money column"),
        ({"type": "int", "several": True}, "only a string or category column"),
        ({"values": ("a",)}, "only a category column"),
        ({"type": "category", "values": ()}, "1 to 32 texts"),
        ({"type": "category", "values": tuple(f"v{index}" for index in range(33))}, "1 to 32 texts"),
        ({"type": "category", "values": ("v" * 65,)}, "1 to 32 texts"),
        ({"type": "category", "values": ("Hub", "hub")}, "twice"),
        ({"default": "x"}, "only a scope column takes a default"),
        ({"scope": True, "several": True}, "one string or category value"),
        ({"scope": True, "type": "int"}, "one string or category value"),
        ({"scope": True, "type": "category"}, "declares its values"),
        ({"scope": True, "type": "category", "values": ("a",), "default": "b"}, "none of its values"),
        ({"scope": True, "default": "d" * 201}, "more than 200"),
        ({"display_name": ""}, "display name"),
        ({"display_name": "d" * 61}, "display name"),
        ({"description": "d" * 201}, "description"),
        ({"name": "Name"}, "not a name"),
    ],
)
def test_a_column_is_refused_with_the_rule_it_breaks(changes: dict[str, object], says: str) -> None:
    with pytest.raises(ValueError, match=re.escape(says)):
        _column("source", **changes)


@pytest.mark.parametrize(
    "broken",
    [
        {"title": ["Models"]},
        {"description": 3},
        {"identity": ["name"]},
        {"default_columns": "name"},
        {"default_columns": [1]},
        {"columns": {"name": "name"}},
        {"route": "/models"},
        {"route": {"kind": "route", "method": ["GET"], "path": "/models", "query": ["source"]}},
        {"scopes": ["mcp:read"]},
        {"route": {"kind": "route", "method": "GET", "path": "/models", "query": ["source"], "approved": True}},
    ],
)
def test_a_list_document_of_the_wrong_json_is_refused_with_a_value_error(broken: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        PluginList.from_dict({**models_list().to_dict(), **broken})


@pytest.mark.parametrize(
    "broken",
    [
        {"display_name": ["Name"]},
        {"type": ["string"]},
        {"several": "yes"},
        {"scope": 1},
        {"values": "ab"},
        {"values": [1, 2]},
        {"currency": 1},
        {"default": ["hub"]},
        {"filter": "text"},
    ],
)
def test_a_column_of_the_wrong_json_is_refused_with_a_value_error(broken: dict[str, object]) -> None:
    declared = models_list().to_dict()
    declared["columns"] = [{**declared["columns"][0], **broken}, *declared["columns"][1:]]
    with pytest.raises(ValueError):
        PluginList.from_dict(declared)
    missing = models_list().to_dict()
    missing["columns"] = [{"name": "name"}, *missing["columns"][1:]]
    with pytest.raises(ValueError, match="needs a name, a display_name and a type"):
        PluginList.from_dict(missing)


def test_a_lists_document_is_bounded_as_a_tools_document(tmp_path: Path) -> None:
    one = models_list().to_dict()

    def refused(document: object, says: str) -> None:
        (tmp_path / "lists.json").write_text(json.dumps(document))
        with pytest.raises(ValueError, match=says):
            load_lists(tmp_path, "lists.json")

    refused({"lists": [one, one]}, "unique")
    refused({"lists": [{**one, "name": f"l{index}"} for index in range(17)]}, "at most 16 lists")
    refused({"lists": [one], "tools": []}, "one lists array")
    refused({"lists": one}, "one lists array")
    (tmp_path / "lists.json").write_text(json.dumps({"lists": [one], "pad": "x" * 262_144}))
    with pytest.raises(ValueError, match="too large"):
        load_lists(tmp_path, "lists.json")
    with pytest.raises(ValueError, match="inside the plugin"):
        load_lists(tmp_path, "../lists.json")
    with pytest.raises(ValueError, match="at most 16 lists"):
        lists_document([models_list(name=f"l{index}") for index in range(17)])
    with pytest.raises(ValueError, match="unique"):
        lists_document([models_list(), models_list()])


def test_a_lists_document_cannot_follow_a_symlink_outside_the_plugin(tmp_path: Path) -> None:
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    external = tmp_path / "secret.json"
    external.write_text('{"lists": []}')
    (plugin / "lists.json").symlink_to(external)
    with pytest.raises(ValueError, match="inside the plugin"):
        load_lists(plugin, "lists.json")


def test_a_tools_document_still_holds_tools_only(tmp_path: Path) -> None:
    """Lists have a document of their own: a host reading tools refuses any other key, and would drop the tools."""
    (tmp_path / "tools.json").write_text(json.dumps({"tools": [declaration()], "lists": []}))
    with pytest.raises(ValueError, match="one tools array"):
        load_tools(tmp_path, "tools.json")
