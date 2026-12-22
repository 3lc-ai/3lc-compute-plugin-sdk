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

#: The characters 3LC refuses in the name of a project, a dataset, a table or a run.
NOT_IN_NAMES = "<>/\\|,.:\"'?*"
#: The longest name, in bytes of UTF-8: a name is a folder's, and a file system takes no longer one.
LONGEST_NAME = 255


def name_problem(name: str, what: str = "") -> str:
    """Why 3LC would refuse ``name`` for a project, a dataset, a table or a run; ``""`` when it takes it.

    For a name that is not a request field (a split's, which becomes a dataset's); a field types itself
    :data:`TableName`. An empty name is the caller's to judge: a field's default may stand for one the job makes up.

    Args:
        name: The name.
        what: What the name is for ("dataset"), so the sentence can say "give the dataset a shorter name"; empty,
            "give a shorter name".

    Returns:
        In lower case, to go inside a sentence: why, a semicolon, then what to do: "a 3LC name cannot hold “.”; give
        the dataset a name without it". A caller may take the part before the semicolon as the reason alone.
    """
    the = f"the {what} " if what else ""
    if len(name) > LONGEST_NAME:
        return f"a 3LC name is at most {LONGEST_NAME} characters long; give {the}a shorter name"
    if len(name.encode()) > LONGEST_NAME:
        return (
            f"a 3LC name is at most {LONGEST_NAME} bytes long, and a letter outside A to Z takes two or more; "
            f"give {the}a shorter name"
        )
    refused = [character for character in NOT_IN_NAMES if character in name]
    if refused:
        quoted = [f"“{character}”" for character in refused]
        listed = quoted[0] if len(quoted) == 1 else f"{', '.join(quoted[:-1])} or {quoted[-1]}"
        return f"a 3LC name cannot hold {listed}; give {the}a name without {'it' if len(refused) == 1 else 'them'}"
    return ""


def _a_3lc_name(value: str) -> str:
    problem = name_problem(value)
    if problem:
        raise ValueError(problem[:1].upper() + problem[1:])
    return value


#: A request field that names something a job makes (a table, a dataset): a name 3LC takes, none of the characters
#: of :data:`NOT_IN_NAMES` and at most :data:`LONGEST_NAME` bytes. Empty is a name too; give the field ``""`` as its
#: default when the job can make one up.
TableName = Annotated[str, Field(max_length=LONGEST_NAME), AfterValidator(_a_3lc_name)]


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
