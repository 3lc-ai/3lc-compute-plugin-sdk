# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Words a plugin's sentences share: a count and its noun, as the page's ``PLUGIN_API.words.count`` says it."""

from __future__ import annotations


def count(n: int, word: str, plural: str | None = None) -> str:
    """``n`` and ``word``, in the plural unless ``n`` is 1: "1 row", "1,204 rows", ``count(2, "box", "boxes")``.

    Args:
        n: How many.
        word: The noun, in the singular.
        plural: The plural, when it isn't ``word`` and an "s".

    Returns:
        The count with thousands separators, and the noun.
    """
    return f"{n:,} {word if n == 1 else plural or word + 's'}"
