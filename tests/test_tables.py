# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""A request's table: opened with a sentence when it can't be, and named as a person knows it."""

from __future__ import annotations

import sys
import types

import pytest

from tlc_plugin_sdk.request import RequestProblems, RunRequest, validate_request
from tlc_plugin_sdk.shared.tables import TableName, TableUrls, open_table, table_label, table_name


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


def test_a_table_name_is_one_name() -> None:
    class NameRequest(RunRequest):
        """Name a table."""

        table_name: TableName = ""

    assert validate_request(NameRequest, {}).table_name == ""
    assert validate_request(NameRequest, {"table_name": " parts "}).table_name == "parts"
    for path in ("a/b", "..", "a%b", "a\\b"):
        with pytest.raises(RequestProblems) as caught:
            validate_request(NameRequest, {"table_name": path})
        assert caught.value.problems == [{"field": "table_name", "message": "Give one name, not a path"}]
    with pytest.raises(RequestProblems, match="at most 100 characters"):
        validate_request(NameRequest, {"table_name": "n" * 101})


class _Listed(RunRequest):
    table_urls: TableUrls


def test_a_list_of_table_urls_refuses_an_empty_entry_with_a_sentence() -> None:
    assert validate_request(_Listed, {"table_urls": ["s3://b/a", "s3://b/b"]}).table_urls == ["s3://b/a", "s3://b/b"]
    with pytest.raises(RequestProblems) as caught:
        validate_request(_Listed, {"table_urls": ["s3://b/a", "  "]})
    blank = "Every table needs a URL: remove the empty one"
    assert caught.value.problems == [{"field": "table_urls", "message": blank}]
