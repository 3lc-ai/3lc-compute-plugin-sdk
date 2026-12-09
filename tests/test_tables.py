# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""A request's table: opened with a sentence when it can't be, and named as a person knows it."""

from __future__ import annotations

import sys
import types

import pytest

from tlc_plugin_sdk.request import RequestProblems
from tlc_plugin_sdk.shared.tables import open_table, table_label


def test_a_table_is_named_by_its_dataset_and_table() -> None:
    assert table_label("s3://b/projects/p/datasets/flowers/tables/initial") == "flowers/initial"
    assert table_label("s3://b/projects/p/datasets/flowers/tables/initial/") == "flowers/initial"
    assert table_label("/data/flowers/") == "flowers"
    assert table_label("flowers") == "flowers"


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
