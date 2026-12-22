# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""A request's table: opened with a sentence when it can't be, and named as a person knows it."""

from __future__ import annotations

import sys
import types

import pytest

from tlc_plugin_sdk.request import RequestProblems, RunRequest, validate_request
from tlc_plugin_sdk.shared.tables import TableName, TableUrls, name_problem, open_table, table_label, table_name


def test_a_table_is_named_by_its_dataset_and_table() -> None:
    assert table_label("s3://b/projects/p/datasets/flowers/tables/initial") == "flowers/initial"
    assert table_label("s3://b/projects/p/datasets/flowers/tables/initial/") == "flowers/initial"
    assert table_label("/data/flowers/") == "flowers"
    assert table_label("flowers") == "flowers"


def test_a_tables_own_name_is_the_last_part_of_its_url() -> None:
    assert table_name("s3://b/projects/p/datasets/flowers/tables/initial/") == "initial"
    assert table_name("C:\\data\\t1") == "t1"
    assert table_name("flowers") == "flowers"
    assert table_label("C:\\data\\t1") == "t1"


def _tlc(monkeypatch: pytest.MonkeyPatch, from_url: object) -> None:
    fake = types.ModuleType("tlc")
    fake.Table = types.SimpleNamespace(from_url=from_url)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "tlc", fake)


def test_a_table_opens_from_its_normalized_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _tlc(monkeypatch, lambda url: ("table", url))
    assert open_table("s3://b/t") == ("table", "s3://b/t")


def test_a_table_that_cant_be_opened_is_the_fields_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(url: str) -> object:
        raise FileNotFoundError(url)

    _tlc(monkeypatch, missing)
    with pytest.raises(RequestProblems) as caught:
        open_table("s3://b/gone", "source_url")
    assert caught.value.problems == [
        {"field": "source_url", "message": "The table can't be opened: choose a table that exists"}
    ]


class _Named(RunRequest):
    """Name a table."""

    table_name: TableName = ""


def test_a_table_name_is_one_3lc_takes() -> None:
    assert validate_request(_Named, {}).table_name == ""
    assert validate_request(_Named, {"table_name": " parts "}).table_name == "parts"
    for name in ("50%", "50%41", "a#b", "a b", "n" * 255, "é" * 127):
        assert validate_request(_Named, {"table_name": name}).table_name == name


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("a/b", "A 3LC name cannot hold “/”; give a name without it"),
        ("..", "A 3LC name cannot hold “.”; give a name without it"),
        ("a\\b", "A 3LC name cannot hold “\\”; give a name without it"),
        ('a:b,"c"', 'A 3LC name cannot hold “,”, “:” or “"”; give a name without them'),
        (
            "é" * 128,
            "A 3LC name is at most 255 bytes long, and a letter outside A to Z takes two or more; give a shorter name",
        ),
    ],
)
def test_a_table_name_3lc_refuses_says_why(name: str, message: str) -> None:
    with pytest.raises(RequestProblems) as caught:
        validate_request(_Named, {"table_name": name})
    assert caught.value.problems == [{"field": "table_name", "message": message}]


def test_a_table_name_says_its_longest_in_the_schema() -> None:
    assert _Named.model_json_schema()["properties"]["table_name"]["maxLength"] == 255
    with pytest.raises(RequestProblems, match="at most 255 characters"):
        validate_request(_Named, {"table_name": "n" * 256})


def test_a_name_problem_is_a_reason_then_what_to_do_in_lower_case() -> None:
    # The shape is the function's contract: a caller builds its own sentence around it, or around its reason.
    assert name_problem("train") == ""
    assert name_problem("") == ""
    assert name_problem("50%") == ""
    assert name_problem("train.clean", "dataset") == "a 3LC name cannot hold “.”; give the dataset a name without it"
    assert name_problem("a<b>", "project") == "a 3LC name cannot hold “<” or “>”; give the project a name without them"
    assert (
        name_problem("x" * 256, "table") == "a 3LC name is at most 255 characters long; give the table a shorter name"
    )
    reason, then = name_problem("a.b").split("; ")
    assert (reason, then) == ("a 3LC name cannot hold “.”", "give a name without it")


class _Listed(RunRequest):
    table_urls: TableUrls


def test_a_list_of_table_urls_refuses_an_empty_entry_with_a_sentence() -> None:
    assert validate_request(_Listed, {"table_urls": ["s3://b/a", "s3://b/b"]}).table_urls == ["s3://b/a", "s3://b/b"]
    with pytest.raises(RequestProblems) as caught:
        validate_request(_Listed, {"table_urls": ["s3://b/a", "  "]})
    blank = "Every table needs a URL: remove the empty one"
    assert caught.value.problems == [{"field": "table_urls", "message": blank}]
