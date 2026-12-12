# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The words a plugin's sentences share."""

from __future__ import annotations

from tlc_plugin_sdk.words import count


def test_a_count_says_its_noun_in_the_plural_unless_it_is_one() -> None:
    assert [count(n, "row") for n in (0, 1, 2, 1204)] == ["0 rows", "1 row", "2 rows", "1,204 rows"]
    assert count(3, "box", "boxes") == "3 boxes"
    assert count(1, "box", "boxes") == "1 box"
