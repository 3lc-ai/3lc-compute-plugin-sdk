# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Import-light declarations for exposing installed plugin operations through MCP.

A manifest names one JSON document, generated from the plugin's typed input models.
These declarations describe operations; they never grant permission to execute them.
The host owns authentication, authorization, approvals and job scheduling.

A plugin with a ``request_model`` gets its job tool written for it::

    python -m tlc_plugin_sdk.mcp src/tlc_plugin_<name>           # write the manifest's [mcp] tools file
    python -m tlc_plugin_sdk.mcp src/tlc_plugin_<name> --check   # exit 1 when the file is stale

and a test keeps it current: ``assert stale_tools(PLUGIN_DIR) is None``.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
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
        raw = value.get("operation")
        if not isinstance(raw, dict) or set(raw) - {"kind", "method", "path", "query"}:
            msg = "Invalid MCP operation"
            raise ValueError(msg)
        try:
            query = raw.get("query", [])
            if not isinstance(query, list) or not all(isinstance(q, str) for q in query):
                msg_0 = "Invalid MCP operation query"
                raise ValueError(msg_0)
            return cls(
                name=value["name"],
                title=value["title"],
                description=value["description"],
                inputSchema=value["inputSchema"],
                outputSchema=value.get("outputSchema"),
                jobOutputs=value.get("jobOutputs"),
                operation=Operation(**{key: item for key, item in raw.items() if key != "query"}, query=tuple(query)),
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


def _plugin_tools(plugin_dir: Path) -> tuple[Path, str]:
    """The tool file a plugin's manifest names, and the text its request model makes."""
    import importlib
    import importlib.util
    import tomllib

    from tlc_plugin_sdk.harness import read_manifest

    manifest = read_manifest(plugin_dir)
    standalone = manifest.source_dir / "plugin.toml"
    if standalone.is_file():
        table = tomllib.loads(standalone.read_text(encoding="utf-8"))
    else:
        project = tomllib.loads((manifest.source_dir / "pyproject.toml").read_text(encoding="utf-8"))
        table = project.get("tool", {}).get("tlc-compute", {})
    document = (table.get("mcp") or {}).get("tools", "")
    if not isinstance(document, str) or not document:
        msg = f"{manifest.source_dir}: the manifest names no [mcp] tools file"
        raise ValueError(msg)
    module_name, _, class_name = manifest.entrypoint.partition(":")
    if importlib.util.find_spec(module_name.split(".")[0]) is None:
        sys.path.insert(0, str(manifest.source_dir.parent))
    plugin_class = getattr(importlib.import_module(module_name), class_name)
    model = getattr(plugin_class, "request_model", None)
    if model is None:
        msg = f"{manifest.entrypoint} declares no request_model"
        raise ValueError(msg)
    return manifest.source_dir / document, tools_document([request_tool(model)])


def stale_tools(plugin_dir: str | Path) -> str | None:
    """Why a plugin's checked-in tool file differs from what its request model makes; ``None`` when current."""
    path, text = _plugin_tools(Path(plugin_dir))
    if not path.is_file():
        return f"{path} is missing: run python -m tlc_plugin_sdk.mcp {plugin_dir}"
    if path.read_text(encoding="utf-8") != text:
        return f"{path} is stale: run python -m tlc_plugin_sdk.mcp {plugin_dir}"
    return None


def main(argv: list[str] | None = None) -> int:
    """Write (or with ``--check``, check) a plugin's tool file from its request model."""
    import argparse

    parser = argparse.ArgumentParser(prog="python -m tlc_plugin_sdk.mcp", description=main.__doc__)
    parser.add_argument("plugin_dir", help="the directory holding the plugin's manifest")
    parser.add_argument("--check", action="store_true", help="exit 1 when the file is stale")
    args = parser.parse_args(argv)
    if args.check:
        problem = stale_tools(args.plugin_dir)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        return 0
    path, text = _plugin_tools(Path(args.plugin_dir))
    path.write_text(text, encoding="utf-8")
    print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
