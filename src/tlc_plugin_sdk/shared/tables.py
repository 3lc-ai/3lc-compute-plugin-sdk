# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""A request's table: opened for a check or a job, and named the way a person knows it."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Annotated

from pydantic import AfterValidator, Field

if TYPE_CHECKING:
    from tlc import Table

logger = logging.getLogger(__name__)

#: The longest name a request may give a new table.
MAX_NAME_LENGTH = 100


def _one_name(value: str) -> str:
    if value in {".", ".."} or any(character in value for character in "/\\%"):
        msg = "Give one name, not a path"
        raise ValueError(msg)
    return value


#: A request field that names something a job makes (a table, a dataset): one name, never a path.
#: Empty is a name too; give the field ``""`` as its default when the job can make one up.
TableName = Annotated[str, Field(max_length=MAX_NAME_LENGTH), AfterValidator(_one_name)]


def _every_url(value: list[str]) -> list[str]:
    if any(not url for url in value):
        msg = "Every table needs a URL: remove the empty one"
        raise ValueError(msg)
    return value


#: A request field that lists tables by URL: an empty entry (a row of the page's list left blank) is refused with a
#: sentence that says so. The plugin's own validator says what else the list needs (how many, each once).
TableUrls = Annotated[list[str], AfterValidator(_every_url)]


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


def table_name(url: str) -> str:
    """A table's own name: the last part of its URL or path.

    The name a table has in its dataset, and the one a job reads back from the URL of a table it made. It reads
    the URL only, never the table. ``PLUGIN_API.format.tableName`` is the same rule for a page.
    """
    return url.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or url


def table_label(url: str) -> str:
    """A table's name as a person knows it: its dataset and table, from the URL's layout.

    ``…/datasets/flowers/tables/initial`` is ``flowers/initial``; any other URL or path is its last part.
    Made for a request's ``title()``: it reads the URL only, never the table.
    """
    found = re.search(r"/datasets/([^/]+)/tables/([^/]+)", url)
    if found:
        return f"{found.group(1)}/{found.group(2)}"
    return table_name(url)
