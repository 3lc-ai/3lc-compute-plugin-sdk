# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Import-light declarations for exposing installed plugin operations through MCP.

A manifest names one JSON document, generated from the plugin's typed input models.
These declarations describe operations; they never grant permission to execute them.
The host owns authentication, authorization, approvals and job scheduling.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_PATH = re.compile(r"^/[a-zA-Z0-9_-]+(?:/(?:[a-zA-Z0-9_-]+|\{[a-z][a-z0-9_]*\}))*$")
_RESERVED = frozenset({
    "ui",
    "health",
    "compute",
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
            raise ValueError("Invalid MCP query fields")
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
                    raise ValueError("Invalid MCP route identifier")
                parts[index] = value
        query = {key: body.pop(key) for key in self.query if key in body}
        if self.method == "GET":
            query.update(body)
            body.clear()
        return "/".join(parts), query, body


@dataclass(frozen=True)
class Tool:
    """One MCP tool and the installed operation it describes.

    Schemas use MCP's wire names. Generate them from the plugin's typed models;
    do not maintain a second schema in its UI. The host supplies annotations.
    """

    name: str
    title: str
    description: str
    inputSchema: dict[str, Any]  # noqa: N815 - MCP protocol field
    operation: Operation
    outputSchema: dict[str, Any] | None = None  # noqa: N815 - MCP protocol field

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name) or not 1 <= len(self.title) <= 120 or not 1 <= len(self.description) <= 2000:
            msg = "MCP tools require a bounded name, title and description"
            raise ValueError(msg)
        for schema in (self.inputSchema, self.outputSchema):
            if schema is not None and (not isinstance(schema, dict) or schema.get("type") != "object"):
                msg = "MCP tool schemas must describe JSON objects"
                raise ValueError(msg)

    def to_dict(self) -> dict[str, Any]:
        """Return the declaration to write into the manifest's generated document."""
        operation: dict[str, Any] = {"kind": self.operation.kind}
        if self.operation.path:
            operation.update(method=self.operation.method, path=self.operation.path)
        if self.operation.query:
            operation["query"] = list(self.operation.query)
        result: dict[str, Any] = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.inputSchema,
            "operation": operation,
        }
        if self.outputSchema is not None:
            result["outputSchema"] = self.outputSchema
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
            "operation",
        }:
            msg = "Unknown MCP tool fields"
            raise ValueError(msg)
        raw = value.get("operation")
        if not isinstance(raw, dict) or set(raw) - {"kind", "method", "path", "query"}:
            msg = "Invalid MCP operation"
            raise ValueError(msg)
        try:
            query = raw.get("query", [])
            if not isinstance(query, list) or not all(isinstance(q, str) for q in query):
                raise ValueError("Invalid MCP operation query")
            return cls(
                name=value["name"],
                title=value["title"],
                description=value["description"],
                inputSchema=value["inputSchema"],
                outputSchema=value.get("outputSchema"),
                operation=Operation(**{**raw, "query": tuple(query)}),
            )
        except (KeyError, TypeError) as error:
            msg = "Invalid MCP tool declaration"
            raise ValueError(msg) from error


def load_tools(directory: Path, document: str) -> tuple[Tool, ...]:
    """Read a bounded document inside an installed plugin without importing its code."""
    root = directory.resolve()
    path = (root / document).resolve()
    if not document or Path(document).is_absolute() or not path.is_relative_to(root):
        msg = "MCP tool documents must be inside the plugin directory"
        raise ValueError(msg)
    with path.open("rb") as stream:
        raw = stream.read(_MAX_DOCUMENT_BYTES + 1)
    if len(raw) > _MAX_DOCUMENT_BYTES:
        msg = "MCP tool document is too large"
        raise ValueError(msg)
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {"tools"} or not isinstance(data["tools"], list):
        msg = "An MCP tool document contains one tools array"
        raise ValueError(msg)
    if len(data["tools"]) > 64:
        msg = "A plugin may declare at most 64 MCP tools"
        raise ValueError(msg)
    tools = tuple(Tool.from_dict(value) for value in data["tools"])
    if len({tool.name for tool in tools}) != len(tools):
        msg = "MCP tool names must be unique within the plugin"
        raise ValueError(msg)
    return tools
