# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Import-light declarations for exposing installed plugin operations and lists through MCP.

A manifest's ``[mcp]`` table names up to two JSON documents: ``tools``, the plugin's tools, and ``lists``, the lists
its routes answer. The host reads them without importing the plugin. These declarations describe operations and
lists; they never grant permission to run or read them. The host owns authentication, authorization, approvals, job
scheduling and the queries over a list.

A plugin with a ``request_model`` gets its job tool written for it, and a plugin with ``lists`` its lists::

    python -m tlc_plugin_sdk.mcp src/tlc_plugin_<name>           # write the manifest's [mcp] documents
    python -m tlc_plugin_sdk.mcp src/tlc_plugin_<name> --check   # exit 1 when one is stale

and a test keeps each current: ``assert stale_tools(PLUGIN_DIR) is None``, ``assert stale_lists(PLUGIN_DIR) is None``.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, get_args

if TYPE_CHECKING:
    from tlc_plugin_sdk.harness import Manifest
    from tlc_plugin_sdk.request import RunRequest

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_OUTPUT = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,63}$")
_PATH = re.compile(r"^/[a-zA-Z0-9_-]+(?:/(?:[a-zA-Z0-9_-]+|\{[a-z][a-z0-9_]*\}))*$")
_RESERVED = frozenset({
    "ui",
    "health",
    "compute",
    "check",
    "run",
    "jobs",
    "provision",
    "reload",
    "worker",
    "venv",
    "_host",
    "bridge",
    "link",
    "infra",
})
_MAX_DOCUMENT_BYTES = 262_144

#: What a list's column holds, as ``hub.query`` and ``hub.describe`` type a list's columns: ``string`` (text, matched
#: by value or by word), ``category`` (one of a few values), ``int`` and ``float`` (numbers), ``money`` (an amount in
#: the currency another column names), ``bool`` and ``date`` (seconds or milliseconds since the epoch, or ISO text).
#: A catalog's own columns (:data:`tlc_plugin_sdk.infrastructure.types.ColumnType`) take two of these.
ListColumnType = Literal["string", "category", "int", "float", "money", "bool", "date"]
LIST_COLUMN_TYPES: tuple[ListColumnType, ...] = get_args(ListColumnType)
#: The most lists one plugin declares.
MAX_LISTS = 16
#: The most columns one list declares.
MAX_LIST_COLUMNS = 32
#: The characters of a list's title and description, at most.
MAX_LIST_TITLE = 120
MAX_LIST_DESCRIPTION = 1000
#: The characters of a column's display name and description, at most.
MAX_COLUMN_DISPLAY_NAME = 60
MAX_COLUMN_DESCRIPTION = 200
#: The values a category column declares, at most, and the characters of each.
MAX_CATEGORY_VALUES = 32
MAX_CATEGORY_VALUE = 64
#: The characters of a scope column's default, at most: the longest value a scope takes.
MAX_SCOPE_VALUE = 200
#: The key under which an answer's items hold their columns beside the identity, which can't be named so.
_ITEM_KEY = "values"


def _quoted(value: object) -> str:
    """A declared name as a refusal quotes it: a name, or what stood where one should."""
    return repr(value)[:80]


def _text(value: object, longest: int, *, empty: bool = False) -> bool:
    """Whether ``value`` is text of at most ``longest`` characters, not blank unless ``empty``."""
    return isinstance(value, str) and len(value) <= longest and (empty or bool(value.strip()))


def _names(value: object) -> bool:
    """Whether ``value`` is a tuple of names."""
    return isinstance(value, tuple) and all(isinstance(name, str) and _NAME.fullmatch(name) for name in value)


@dataclass(frozen=True)
class Operation:
    """A plugin-private HTTP operation, or the host's ordinary job submission.

    ``job`` uses the host's existing run target, progress and cancellation contract.
    ``route`` resolves only below this plugin's namespace, never an arbitrary URL.
    """

    kind: Literal["route", "job"]
    method: Literal["GET", "POST"] = "POST"
    path: str = ""
    query: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            len(self.query) > 32
            or len(set(self.query)) != len(self.query)
            or any(not _NAME.fullmatch(q) for q in self.query)
        ):
            msg = "Invalid MCP query fields"
            raise ValueError(msg)
        if self.kind == "job" and self.method == "POST" and not self.path and not self.query:
            return
        if (
            self.kind not in {"route", "job"}
            or (self.kind == "job" and self.method != "POST")
            or self.method not in {"GET", "POST"}
            or not _PATH.fullmatch(self.path)
            or self.path.split("/")[1] in _RESERVED
        ):
            msg = "MCP operations must name a plugin-private route or a job"
            raise ValueError(msg)

    def bind(self, arguments: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
        """Bind identifiers as whole path segments and split the authorized query from the body."""
        body = dict(arguments)
        parts = self.path.split("/")
        for index, segment in enumerate(parts):
            if segment.startswith("{"):
                value = body.pop(segment[1:-1], None)
                if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,159}", value):
                    msg = "Invalid MCP route identifier"
                    raise ValueError(msg)
                parts[index] = value
        query = {key: body.pop(key) for key in self.query if key in body}
        if self.method == "GET":
            query.update(body)
            body.clear()
        return "/".join(parts), query, body

    def to_dict(self) -> dict[str, Any]:
        """The operation as a declaration document writes it."""
        result: dict[str, Any] = {"kind": self.kind}
        if self.path:
            result.update(method=self.method, path=self.path)
        if self.query:
            result["query"] = list(self.query)
        return result

    @classmethod
    def from_dict(cls, value: object) -> Operation:
        """Parse a closed operation, refusing any field but ``kind``, ``method``, ``path`` and ``query``."""
        if not isinstance(value, dict) or set(value) - {"kind", "method", "path", "query"}:
            msg = "Invalid MCP operation"
            raise ValueError(msg)
        query = value.get("query", [])
        if not isinstance(query, list) or not all(isinstance(q, str) for q in query):
            msg = "Invalid MCP operation query"
            raise ValueError(msg)
        try:
            return cls(**{key: item for key, item in value.items() if key != "query"}, query=tuple(query))
        except TypeError as error:
            msg = "Invalid MCP operation"
            raise ValueError(msg) from error


@dataclass(frozen=True)
class Tool:
    """One MCP tool and the installed operation it describes.

    Schemas use MCP's wire names. Generate them from the plugin's typed models;
    do not maintain a second schema in its UI. The host supplies annotations.

    ``outputSchema`` describes a tool's immediate answer. A job tool answers with a receipt and
    its results come later as the job's outputs: those are ``jobOutputs``, each output's schema by
    name, which the host describes with the tool and returns with the job.
    """

    name: str
    title: str
    description: str
    inputSchema: dict[str, Any]  # noqa: N815 - MCP protocol field
    operation: Operation
    outputSchema: dict[str, Any] | None = None  # noqa: N815 - MCP protocol field
    jobOutputs: dict[str, dict[str, Any]] | None = None  # noqa: N815 - beside the MCP fields

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name) or not 1 <= len(self.title) <= 120 or not 1 <= len(self.description) <= 2000:
            msg = "MCP tools require a bounded name, title and description"
            raise ValueError(msg)
        for schema in (self.inputSchema, self.outputSchema):
            if schema is not None and (not isinstance(schema, dict) or schema.get("type") != "object"):
                msg = "MCP tool schemas must describe JSON objects"
                raise ValueError(msg)
        if self.jobOutputs is not None and (
            self.operation.kind != "job"
            or not isinstance(self.jobOutputs, dict)
            or len(self.jobOutputs) > 32
            or any(
                not isinstance(name, str) or not _OUTPUT.fullmatch(name) or not isinstance(schema, dict)
                for name, schema in self.jobOutputs.items()
            )
        ):
            msg = "jobOutputs name a job's outputs, each with a schema"
            raise ValueError(msg)

    def to_dict(self) -> dict[str, Any]:
        """Return the declaration to write into the manifest's generated document."""
        result: dict[str, Any] = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.inputSchema,
            "operation": self.operation.to_dict(),
        }
        if self.outputSchema is not None:
            result["outputSchema"] = self.outputSchema
        if self.jobOutputs is not None:
            result["jobOutputs"] = self.jobOutputs
        return result

    @classmethod
    def from_dict(cls, value: object) -> Tool:
        """Parse a closed declaration, refusing misspelled fields and policy overrides."""
        if not isinstance(value, dict) or set(value) - {
            "name",
            "title",
            "description",
            "inputSchema",
            "outputSchema",
            "jobOutputs",
            "operation",
        }:
            msg = "Unknown MCP tool fields"
            raise ValueError(msg)
        operation = Operation.from_dict(value.get("operation"))
        try:
            return cls(
                name=value["name"],
                title=value["title"],
                description=value["description"],
                inputSchema=value["inputSchema"],
                outputSchema=value.get("outputSchema"),
                jobOutputs=value.get("jobOutputs"),
                operation=operation,
            )
        except (KeyError, TypeError) as error:
            msg = "Invalid MCP tool declaration"
            raise ValueError(msg) from error


_COLUMN_FIELDS = ("name", "display_name", "type", "description", "several", "values", "currency", "scope", "default")
_LIST_FIELDS = ("name", "title", "description", "identity", "default_columns", "columns", "route")


@dataclass(frozen=True)
class ListColumn:
    """One column of a plugin's list, as ``hub.describe`` gives it and a query reads it.

    Attributes:
        name: The key of the column's value in each record the list's route answers; lowercase letters, digits and
            ``_``, starting with a letter, at most 64.
        display_name: The column's name for a person, 1 to :data:`MAX_COLUMN_DISPLAY_NAME` characters.
        type: What the column holds (:data:`ListColumnType`).
        description: What the column holds and in what unit, at most :data:`MAX_COLUMN_DESCRIPTION` characters.
        several: The column holds a list of values (a ``string`` or ``category`` column only), and a condition holds
            when any of them passes.
        values: A ``category`` column's values, when they are known in advance: a condition takes only these. At most
            :data:`MAX_CATEGORY_VALUES`, each 1 to :data:`MAX_CATEGORY_VALUE` characters, unique ignoring case.
        currency: A ``money`` column's currency column: the declared ``string`` or ``category`` column naming the
            currency of each record's amount. Only a ``money`` column names one, and it must.
        scope: The column is the list's scope: what its route is asked for (a folder, a run), as the query field of
            the column's name. A query names one value of it; a scope column is a single ``string``, or a
            ``category`` that declares its ``values``.
        default: A scope column's value when a query names none, which the host asks the route for; at most
            :data:`MAX_SCOPE_VALUE` characters, one of ``values`` when they are declared. Empty: the query field is
            left out and the route takes its own, which the description says.
    """

    name: str
    display_name: str
    type: ListColumnType
    description: str = ""
    several: bool = False
    values: tuple[str, ...] | None = None
    currency: str = ""
    scope: bool = False
    default: str = ""

    def __post_init__(self) -> None:
        problem = self._problem()
        if problem:
            msg = f"The list column {_quoted(self.name)} {problem}"
            raise ValueError(msg)

    def _problem(self) -> str:
        """What is wrong with the column, as the end of a sentence naming it; empty when nothing is."""
        if not isinstance(self.name, str) or not _NAME.fullmatch(self.name):
            return "is not a name: lowercase letters, digits and _, starting with a letter, at most 64 characters."
        if not _text(self.display_name, MAX_COLUMN_DISPLAY_NAME):
            return f"needs a display name of 1 to {MAX_COLUMN_DISPLAY_NAME} characters."
        if self.type not in LIST_COLUMN_TYPES:
            return f"has the type {_quoted(self.type)}, which is none of {', '.join(LIST_COLUMN_TYPES)}."
        if not _text(self.description, MAX_COLUMN_DESCRIPTION, empty=True):
            return f"needs a description of at most {MAX_COLUMN_DESCRIPTION} characters."
        if not isinstance(self.several, bool) or not isinstance(self.scope, bool):
            return "takes true or false for several and scope."
        if self.several and self.type not in ("string", "category"):
            return "holds several values, which only a string or category column does."
        values_problem = self._values_problem()
        if values_problem:
            return values_problem
        if not isinstance(self.currency, str) or bool(self.currency) != (self.type == "money"):
            return (
                "is a money column without its currency column."
                if self.type == "money"
                else ("names a currency column, which only a money column does.")
            )
        return self._scope_problem()

    def _values_problem(self) -> str:
        if self.values is None:
            return ""
        if self.type != "category":
            return "declares values, which only a category column does."
        if (
            not isinstance(self.values, tuple)
            or not 1 <= len(self.values) <= MAX_CATEGORY_VALUES
            or not all(_text(value, MAX_CATEGORY_VALUE) for value in self.values)
        ):
            return (
                f"declares values other than 1 to {MAX_CATEGORY_VALUES} texts of 1 to {MAX_CATEGORY_VALUE} characters."
            )
        if len({value.upper() for value in self.values}) != len(self.values):
            return "declares a value twice (values are told apart ignoring case)."
        return ""

    def _scope_problem(self) -> str:
        if not isinstance(self.default, str):
            return "takes text as its default."
        if not self.scope:
            return "is no scope column, and only a scope column takes a default." if self.default else ""
        if self.several or self.type not in ("string", "category"):
            return "is a scope column, which holds one string or category value."
        if self.type == "category" and self.values is None:
            return "is a category scope column, which declares its values."
        if len(self.default) > MAX_SCOPE_VALUE:
            return f"has a default of more than {MAX_SCOPE_VALUE} characters."
        if self.default and self.values is not None and self.default not in self.values:
            return f"has the default {_quoted(self.default)}, which is none of its values."
        return ""

    def to_dict(self) -> dict[str, Any]:
        """The column as the lists document writes it: what it sets beyond its name, display name and type."""
        result: dict[str, Any] = {"name": self.name, "display_name": self.display_name, "type": self.type}
        if self.description:
            result["description"] = self.description
        if self.several:
            result["several"] = True
        if self.values is not None:
            result["values"] = list(self.values)
        if self.currency:
            result["currency"] = self.currency
        if self.scope:
            result["scope"] = True
        if self.default:
            result["default"] = self.default
        return result

    @classmethod
    def from_dict(cls, value: object) -> ListColumn:
        """Parse a closed column declaration.

        Raises:
            ValueError: For a field it doesn't know, a field missing or of the wrong JSON type, or a rule broken.
        """
        if not isinstance(value, dict) or set(value) - set(_COLUMN_FIELDS):
            msg = "A list column has only the fields " + ", ".join(_COLUMN_FIELDS)
            raise ValueError(msg)
        fields: dict[str, Any] = dict(value)
        if isinstance(fields.get("values"), list):
            fields["values"] = tuple(fields["values"])
        try:
            return cls(**fields)
        except TypeError as error:
            msg = f"The list column {_quoted(value.get('name'))} needs a name, a display_name and a type"
            raise ValueError(msg) from error


@dataclass(frozen=True)
class PluginList:
    """One list a plugin's route answers, which the host queries for the Assistant (``hub.query``, ``hub.describe``).

    The route answers the records of the list's scope; the host filters, sorts, pages and describes them, with the
    meaning every list has.

    Attributes:
        name: The list's name within the plugin (the host names it ``<plugin id>.<name>``); lowercase letters,
            digits and ``_``, starting with a letter, at most 64.
        title: The list's name for a person, 1 to :data:`MAX_LIST_TITLE` characters.
        description: What the list holds, 1 to :data:`MAX_LIST_DESCRIPTION` characters.
        identity: The column that tells records apart within one scope: declared, not a scope column, holding one
            value, and not named ``values`` (an answer's items keep their columns under that key).
        default_columns: The columns an answer gives when a query names none, each declared once.
        columns: The list's columns, 1 to :data:`MAX_LIST_COLUMNS`, names unique.
        route: The plugin's own ``GET`` route that answers the records: ``Operation("route", "GET", "/models")``,
            with its ``query`` fields exactly the scope columns. It takes no ``{identifier}`` in its path: a query
            may leave a scope out, and a path can't. ``Operation`` takes at most 32 query fields, so a list has at
            most 32 scope columns.
    """

    name: str
    title: str
    description: str
    identity: str
    default_columns: tuple[str, ...]
    columns: tuple[ListColumn, ...]
    route: Operation

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _NAME.fullmatch(self.name):
            msg = (
                f"The list {_quoted(self.name)} is not a name: lowercase letters, digits and _, at most 64 characters."
            )
            raise ValueError(msg)
        problem = self._problem()
        if problem:
            msg = f"The list {self.name} {problem}"
            raise ValueError(msg)

    def _problem(self) -> str:
        """What is wrong with the list, as the end of a sentence naming it; empty when nothing is."""
        if not _text(self.title, MAX_LIST_TITLE) or not _text(self.description, MAX_LIST_DESCRIPTION):
            return (
                f"needs a title of 1 to {MAX_LIST_TITLE} characters and a description of 1 to {MAX_LIST_DESCRIPTION}."
            )
        if (
            not isinstance(self.columns, tuple)
            or not 1 <= len(self.columns) <= MAX_LIST_COLUMNS
            or not all(isinstance(column, ListColumn) for column in self.columns)
        ):
            return f"declares 1 to {MAX_LIST_COLUMNS} columns."
        columns = {column.name: column for column in self.columns}
        if len(columns) != len(self.columns):
            return "declares a column twice."
        identity = columns.get(self.identity) if isinstance(self.identity, str) else None
        if identity is None or identity.scope or identity.several or self.identity == _ITEM_KEY:
            return (
                f"has the identity {_quoted(self.identity)}, which is no declared column holding one value, not "
                f"a scope column and not named {_ITEM_KEY}."
            )
        if (
            not _names(self.default_columns)
            or not 1 <= len(self.default_columns) <= MAX_LIST_COLUMNS
            or len(set(self.default_columns)) != len(self.default_columns)
        ):
            return "needs default columns, each once."
        undeclared = [name for name in self.default_columns if name not in columns]
        if undeclared:
            return f"has default columns it doesn't declare: {', '.join(undeclared)}."
        for column in self.columns:
            currency = columns.get(column.currency)
            if column.currency and (
                currency is None or currency.type not in ("string", "category") or currency.several
            ):
                return (
                    f"has the money column {column.name} naming the currency column {_quoted(column.currency)}, "
                    "which is no declared string or category column holding one value."
                )
        return self._route_problem(columns)

    def _route_problem(self, columns: dict[str, ListColumn]) -> str:
        route = self.route
        if not isinstance(route, Operation) or route.kind != "route" or route.method != "GET":
            return "needs a GET route of the plugin's own: a list only reads."
        if "{" in route.path:
            return "has an {identifier} in its route's path: a list's route takes its scope as query fields."
        scope = [name for name, column in columns.items() if column.scope]
        missing = [name for name in scope if name not in route.query]
        if missing:
            return f"has scope columns its route takes no query field for: {', '.join(missing)}."
        extra = [name for name in route.query if name not in scope]
        if extra:
            return f"has route query fields that are no scope column: {', '.join(extra)}."
        return ""

    def to_dict(self) -> dict[str, Any]:
        """The list as the manifest's ``[mcp] lists`` document writes it."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "identity": self.identity,
            "default_columns": list(self.default_columns),
            "columns": [column.to_dict() for column in self.columns],
            "route": self.route.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> PluginList:
        """Parse a closed list declaration.

        Raises:
            ValueError: For a field it doesn't know, a field missing or of the wrong JSON type, or a rule broken.
        """
        if not isinstance(value, dict) or set(value) - set(_LIST_FIELDS):
            msg = "A list has only the fields " + ", ".join(_LIST_FIELDS)
            raise ValueError(msg)
        columns = value.get("columns")
        defaults = value.get("default_columns")
        if not isinstance(columns, list) or not isinstance(defaults, list):
            msg = f"The list {_quoted(value.get('name'))} needs its columns and default_columns as lists"
            raise ValueError(msg)
        try:
            route = Operation.from_dict(value.get("route"))
        except ValueError as error:
            msg = f"The list {_quoted(value.get('name'))} has a route that is no operation: {error}"
            raise ValueError(msg) from error
        try:
            return cls(
                name=value["name"],
                title=value["title"],
                description=value["description"],
                identity=value["identity"],
                default_columns=tuple(defaults),
                columns=tuple(ListColumn.from_dict(column) for column in columns),
                route=route,
            )
        except KeyError as error:
            msg = f"The list {_quoted(value.get('name'))} has no {error.args[0]}"
            raise ValueError(msg) from error


def _read_document(directory: Path, document: str, key: str, noun: str) -> list[Any]:
    """The array a bounded declaration document inside an installed plugin holds under ``key``, read as text."""
    root = directory.resolve()
    path = (root / document).resolve()
    if not document or Path(document).is_absolute() or not path.is_relative_to(root):
        msg = f"MCP {noun} documents must be inside the plugin directory"
        raise ValueError(msg)
    with path.open("rb") as stream:
        raw = stream.read(_MAX_DOCUMENT_BYTES + 1)
    if len(raw) > _MAX_DOCUMENT_BYTES:
        msg = f"MCP {noun} document is too large"
        raise ValueError(msg)
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {key} or not isinstance(data[key], list):
        msg = f"An MCP {noun} document contains one {key} array"
        raise ValueError(msg)
    declared: list[Any] = data[key]
    return declared


def load_tools(directory: Path, document: str) -> tuple[Tool, ...]:
    """Read a bounded document inside an installed plugin without importing its code."""
    declared = _read_document(directory, document, "tools", "tool")
    if len(declared) > 64:
        msg = "A plugin may declare at most 64 MCP tools"
        raise ValueError(msg)
    tools = tuple(Tool.from_dict(value) for value in declared)
    if len({tool.name for tool in tools}) != len(tools):
        msg = "MCP tool names must be unique within the plugin"
        raise ValueError(msg)
    return tools


def _checked_lists(lists: Sequence[PluginList]) -> tuple[PluginList, ...]:
    """A plugin's lists, as a document holds them: at most :data:`MAX_LISTS`, names unique."""
    if not all(isinstance(declared, PluginList) for declared in lists):
        msg = "A plugin's lists are PluginList declarations"
        raise ValueError(msg)
    if len(lists) > MAX_LISTS:
        msg = f"A plugin may declare at most {MAX_LISTS} lists"
        raise ValueError(msg)
    if len({declared.name for declared in lists}) != len(lists):
        msg = "List names must be unique within the plugin"
        raise ValueError(msg)
    return tuple(lists)


def load_lists(directory: Path, document: str) -> tuple[PluginList, ...]:
    """Read the lists document inside an installed plugin (``[mcp] lists``) without importing its code.

    Bounded as :func:`load_tools` reads tools: inside the plugin directory, at most 256 KiB, one ``lists`` array.

    Raises:
        ValueError: For a document outside the plugin or too large, another shape, more than :data:`MAX_LISTS`
            lists, a name twice, or a declaration :class:`PluginList` refuses.
        OSError: When the document can't be read.
    """
    return _checked_lists([
        PluginList.from_dict(value) for value in _read_document(directory, document, "lists", "list")
    ])


def _untitled(schema: Any) -> Any:
    """An output's schema without pydantic's titles, which repeat the names; a property named ``title`` stays."""
    if isinstance(schema, list):
        return [_untitled(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for key, value in schema.items():
        if key == "title" and isinstance(value, str):
            continue
        # The names under these are the model's own (a field may be called "title"), not schema keywords.
        named = key in {"properties", "$defs"} and isinstance(value, dict)
        out[key] = {name: _untitled(sub) for name, sub in value.items()} if named else _untitled(value)
    return out


def _without_generated_titles(schema: dict[str, Any], model: type[RunRequest]) -> dict[str, Any]:
    """The model's schema without the titles pydantic makes up from names: noise to a reader."""
    schema = dict(schema)
    schema.pop("title", None)
    schema.pop("description", None)
    properties = {}
    for name, prop in schema.get("properties", {}).items():
        field = model.model_fields.get(name)
        if isinstance(prop, dict) and (field is None or field.title is None):
            prop = {key: value for key, value in prop.items() if key != "title"}
        properties[name] = prop
    if properties:
        schema["properties"] = properties
    return schema


def request_tool(model: type[RunRequest]) -> Tool:
    """The job tool a request model describes: its fields, its docstring, its outputs.

    Args:
        model: A :class:`~tlc_plugin_sdk.request.RunRequest` subclass with ``tool`` set.

    Returns:
        The tool, submitting the host's ordinary job.

    Raises:
        ValueError: When the model names no tool.

    """
    import inspect

    from pydantic import TypeAdapter

    if not model.tool:
        msg = f"{model.__name__} names no tool"
        raise ValueError(msg)
    outputs = {name: _untitled(TypeAdapter(kind).json_schema()) for name, kind in model.outputs.items()}
    return Tool(
        name=model.tool,
        title=model.tool_title or model.tool.replace("_", " ").capitalize(),
        # A docstring's paragraphs, each on one line: the line breaks are the source's, not the reader's.
        description=re.sub(r"(?<!\n)\n(?!\n)", " ", inspect.cleandoc(model.__doc__ or model.tool)),
        inputSchema=_without_generated_titles(model.model_json_schema(), model),
        operation=Operation("job"),
        jobOutputs=outputs or None,
    )


def tools_document(tools: list[Tool]) -> str:
    """The text of a tool document, as the manifest's ``[mcp] tools`` file holds it."""
    return json.dumps({"tools": [tool.to_dict() for tool in tools]}, indent=2, ensure_ascii=False) + "\n"


def lists_document(lists: Sequence[PluginList]) -> str:
    """The text of a lists document, as the manifest's ``[mcp] lists`` file holds it.

    Raises:
        ValueError: For more than :data:`MAX_LISTS` lists, or a name twice.
    """
    declared = [declared.to_dict() for declared in _checked_lists(lists)]
    return json.dumps({"lists": declared}, indent=2, ensure_ascii=False) + "\n"


@dataclass(frozen=True)
class _Plugin:
    """What the generator reads of a plugin: its manifest, its ``[mcp]`` table and its class."""

    manifest: Manifest
    mcp: dict[str, Any]
    plugin_class: type[Any]

    @classmethod
    def read(cls, plugin_dir: Path) -> _Plugin:
        import importlib
        import importlib.util

        from tlc_plugin_sdk.harness import _manifest_table, read_manifest

        manifest = read_manifest(plugin_dir)
        found = _manifest_table(manifest.source_dir)
        mcp = found[1].get("mcp") if found is not None else None
        module_name, _, class_name = manifest.entrypoint.partition(":")
        if importlib.util.find_spec(module_name.split(".")[0]) is None:
            sys.path.insert(0, str(manifest.source_dir.parent))
        plugin_class = getattr(importlib.import_module(module_name), class_name)
        return cls(manifest, mcp if isinstance(mcp, dict) else {}, plugin_class)

    def document(self, key: str) -> Path | None:
        """The file the manifest's ``[mcp]`` table names under ``key``, or ``None``."""
        name = self.mcp.get(key, "")
        return self.manifest.source_dir / name if isinstance(name, str) and name else None

    def tools(self) -> tuple[Path, str] | None:
        """The tool file and the text the request model makes; ``None`` when the plugin has no request model or
        names no tool file (its tools, if any, are written by hand)."""
        model = getattr(self.plugin_class, "request_model", None)
        path = self.document("tools")
        return (path, tools_document([request_tool(model)])) if model is not None and path is not None else None

    def lists_problem(self) -> str:
        """Why the manifest's ``[mcp] lists`` and the class's ``lists`` don't go together; empty when they do."""
        declared = getattr(self.plugin_class, "lists", ())
        path = self.document("lists")
        if declared and path is None:
            return (
                f"{self.manifest.entrypoint} declares lists, and the manifest names no [mcp] lists file: "
                'name one, such as lists = "mcp-lists.json"'
            )
        if path is not None and not declared:
            return f"The manifest's [mcp] lists names {path.name}, and {self.manifest.entrypoint} declares no lists"
        return ""

    def lists(self) -> tuple[Path, str] | None:
        """The lists file and the text the class's ``lists`` make; ``None`` when it declares none."""
        path = self.document("lists")
        if path is None or self.lists_problem():
            return None
        return path, lists_document(getattr(self.plugin_class, "lists", ()))


def _plugin_tools(plugin_dir: Path) -> tuple[Path, str]:
    """The tool file a plugin's manifest names, and the text its request model makes."""
    plugin = _Plugin.read(plugin_dir)
    if plugin.document("tools") is None:
        msg = f"{plugin.manifest.source_dir}: the manifest names no [mcp] tools file"
        raise ValueError(msg)
    tools = plugin.tools()
    if tools is None:
        msg = f"{plugin.manifest.entrypoint} declares no request_model"
        raise ValueError(msg)
    return tools


def _stale(path: Path, text: str, plugin_dir: str | Path) -> str | None:
    if not path.is_file():
        return f"{path} is missing: run python -m tlc_plugin_sdk.mcp {plugin_dir}"
    if path.read_text(encoding="utf-8") != text:
        return f"{path} is stale: run python -m tlc_plugin_sdk.mcp {plugin_dir}"
    return None


def stale_tools(plugin_dir: str | Path) -> str | None:
    """Why a plugin's checked-in tool file differs from what its request model makes; ``None`` when current."""
    path, text = _plugin_tools(Path(plugin_dir))
    return _stale(path, text, plugin_dir)


def stale_lists(plugin_dir: str | Path) -> str | None:
    """Why a plugin's checked-in lists file differs from what its class's ``lists`` make; ``None`` when current.

    A plugin keeps one test on it: ``assert stale_lists(PLUGIN_DIR) is None``. It also says when the class declares
    lists and the manifest names no ``[mcp] lists`` file (the host would never see them), and when the manifest names
    one and the class declares none. ``None`` for a plugin with neither.
    """
    plugin = _Plugin.read(Path(plugin_dir))
    lists = plugin.lists()
    if lists is None:
        return plugin.lists_problem() or None
    return _stale(*lists, plugin_dir)


def main(argv: list[str] | None = None) -> int:
    """Write (or with ``--check``, check) the MCP documents a plugin's manifest names: its job tool from its request
    model (``[mcp] tools``) and its lists from its class's ``lists`` (``[mcp] lists``)."""
    import argparse

    parser = argparse.ArgumentParser(prog="python -m tlc_plugin_sdk.mcp", description=main.__doc__)
    parser.add_argument("plugin_dir", help="the directory holding the plugin's manifest")
    parser.add_argument("--check", action="store_true", help="exit 1 when a document is stale")
    args = parser.parse_args(argv)
    plugin = _Plugin.read(Path(args.plugin_dir))
    problem = plugin.lists_problem()
    documents = [document for document in (plugin.tools(), plugin.lists()) if document is not None]
    if not problem and not documents:
        problem = (
            f"{plugin.manifest.source_dir}: nothing to write: the manifest's [mcp] table names a tools file for a "
            "request_model, or a lists file for the class's lists"
        )
    if problem:
        print(problem, file=sys.stderr)
        return 1
    if args.check:
        stale = [found for found in (_stale(path, text, args.plugin_dir) for path, text in documents) if found]
        for found in stale:
            print(found, file=sys.stderr)
        return 1 if stale else 0
    for path, text in documents:
        path.write_text(text, encoding="utf-8")
        print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
