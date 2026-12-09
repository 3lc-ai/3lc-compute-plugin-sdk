# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""A request's table: opened for a check or a job, and named the way a person knows it."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tlc import Table

logger = logging.getLogger(__name__)


def open_table(url: str, field: str = "table_url") -> Table:
    """Open the table a request names.

    Args:
        url: The table's URL or path, as the request holds it.
        field: The request field that holds it, which the problem is about.

    Returns:
        The table.

    Raises:
        RequestProblems: When the table can't be opened; the reason goes to the log, not to the person.

    """
    import tlc

    from tlc_plugin_sdk.request import RequestProblems
    from tlc_plugin_sdk.shared.url_utils import normalize_url

    try:
        return tlc.Table.from_url(normalize_url(url))
    except Exception as error:
        logger.info("Could not open table %s: %s", url, error)
        msg = "The table can't be opened: choose a table that exists"
        raise RequestProblems.one(msg, field) from None


def table_label(url: str) -> str:
    """A table's name as a person knows it: its dataset and table, from the URL's layout.

    ``…/datasets/flowers/tables/initial`` is ``flowers/initial``; any other URL or path is its last part.
    Made for a request's ``title()``: it reads the URL only, never the table.
    """
    found = re.search(r"/datasets/([^/]+)/tables/([^/]+)", url)
    if found:
        return f"{found.group(1)}/{found.group(2)}"
    return url.rstrip("/").rsplit("/", 1)[-1] or url
