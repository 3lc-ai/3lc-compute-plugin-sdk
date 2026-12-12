# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""One model for what a job runs with: its page's fields, its run body, its MCP tool's arguments.

A plugin declares a :class:`RunRequest` subclass as ``request_model`` on its
:class:`~tlc_plugin_sdk.ComputePlugin`. From that one model the SDK

- validates every run body before ``run_job`` and hands the result to it as ``ctx.request``;
- serves the plugin's ``POST /check`` route: the same validation, then the plugin's ``check()``;
- reports the job's ``title`` and ``request`` outputs when the job starts;
- writes the plugin's MCP tool (:func:`tlc_plugin_sdk.mcp.request_tool`).

The run body also carries keys the host owns: who the job runs for, where it runs and writes,
its credentials. Those are :data:`HOST_KEYS`, plus every key that starts with an underscore; they
are never a request's fields, and :func:`plugin_fields` removes them before a model sees a body.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, ValidationError

from tlc_plugin_sdk.job_context import JobFailed

#: Run-body keys that belong to the host, never to a plugin's request: what the host stamps (the
#: project root, the project, the job's id and title) and what it routes by (the run target, the
#: Connections a run may use, the data prepares it waits for). Keys starting with ``_`` are the
#: host's and the worker's too (identity, credentials, alias overrides, values ``prepare_job``
#: hands over). A plugin reads them through ``ctx``, never as request fields.
HOST_KEYS: frozenset[str] = frozenset({
    "project_root_url",
    "expected_project_root_url",
    "project_name",
    "run_target",
    "credential_connection_id",
    "credential_connection_ids",
    "prepare_job_ids",
    "job_id",
    "title",
    "run_name",
})


def is_host_key(key: str) -> bool:
    """Whether a run-body key belongs to the host (see :data:`HOST_KEYS`)."""
    return key.startswith("_") or key in HOST_KEYS


def plugin_fields(body: Mapping[str, Any]) -> dict[str, Any]:
    """The run body without the host's keys: what a request model validates."""
    return {key: value for key, value in body.items() if not is_host_key(key)}


#: The ``json_schema_extra`` key of a field a job needs but its check doesn't (:class:`RunRequest`).
START_ONLY = "start_only"
#: What a start says of an empty field it needs, when the field names no sentence of its own.
FILL_IN = "Fill this in"


def _start_only_required(schema: dict[str, Any]) -> None:
    """List each start-only field under the schema's ``required``: a job needs it, whatever its default."""
    required = schema.setdefault("required", [])
    for name, prop in schema.get("properties", {}).items():
        if isinstance(prop, dict) and prop.get(START_ONLY) and name not in required:
            required.append(name)
    if not required:
        del schema["required"]


class RunRequest(BaseModel):
    """Base of a plugin's request model: closed, and named the way its page names its fields.

    Subclass it with the job's fields, their defaults, bounds and descriptions; the class
    docstring says what a job does (it becomes the MCP tool's description). Fields with the
    names of host keys are refused when the class is defined.

    A field the job needs but the check doesn't (where an export writes, while the check lists
    the table's columns) is *start-only*: ``Field("", json_schema_extra={"start_only": True})``,
    or the sentence an empty one is refused with instead of ``True``. The schema, and so the tool,
    lists it as required; ``check()`` runs without it (empty), and ``POST /check`` then refuses
    the form with that sentence, beside what the check found; a start refuses it empty. The page
    asks the check while only such fields are empty.

    Attributes:
        tool: The MCP tool's name (letters, digits, underscores); empty for no tool.
        tool_title: The tool's title, as a person reads it in an approval.
        outputs: The job outputs other programs read, by name: each one's type, a model or any
            type pydantic describes (``list[Split]``). They are described with the tool, and a job
            reports them with ``ctx.output(name, value)``.

    """

    # Closed, and text without the spaces around it: a page's field and a pasted URL often carry some.
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, json_schema_extra=lambda schema, _: _start_only_required(schema)
    )

    tool: ClassVar[str] = ""
    tool_title: ClassVar[str] = ""
    outputs: ClassVar[Mapping[str, Any]] = {}  # name -> a type form (a model, list[Model], ...)

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        taken = sorted(name for name in cls.model_fields if is_host_key(name))
        if taken:
            msg = f"{cls.__name__} names host keys as fields: {', '.join(taken)}"
            raise TypeError(msg)

    def title(self) -> str:
        """The job's name on its card and in the Queue; empty leaves the plugin's name.

        Override it to tell two jobs apart at a glance (Split: the table and the ratio).
        """
        return ""

    def start_problems(self) -> list[dict[str, str]]:
        """The start-only fields that are empty, as problems: what a job needs before it can start."""
        problems = []
        for name, info in type(self).model_fields.items():
            extra = info.json_schema_extra if isinstance(info.json_schema_extra, dict) else {}
            need = extra.get(START_ONLY)
            value = getattr(self, name)
            if need and (value is None or value == "" or value == []):
                problems.append({"field": name, "message": need if isinstance(need, str) else FILL_IN})
        return problems


@dataclass(frozen=True)
class Checked:
    """What ``check()`` found, said apart by who reads it.

    A ``check()`` that returns a plain dict answers facts only.

    Attributes:
        facts: Plain values a person reads: the page shows them, and the approval card of an
            Assistant's call lists them (Split: the rows each part gets).
        page: What only the page draws, never shown on the card: lists to choose from, a name to
            suggest (Export: every column with its type).
    """

    facts: Mapping[str, Any] = field(default_factory=dict)
    page: Mapping[str, Any] = field(default_factory=dict)


class RequestProblems(JobFailed, ValueError):
    """A run body the plugin cannot run, with one problem per field (or for the whole request).

    Raise it from ``check()`` with :meth:`one` to refuse a request with a sentence of your own. The
    message is the problems' text, one per line, the way a job's error and an MCP answer show it;
    raised in ``run_job`` it fails the job with that text, as ``ctx.fail`` does.

    Attributes:
        problems: One ``{"field", "message"}`` per problem.
        facts: What the check found on the way to refusing, for the page to show beside the sentence
            (Merge: the columns its tables don't share); empty when there is nothing to show.
        page: What only the page draws, as :attr:`Checked.page`.
    """

    def __init__(
        self,
        problems: list[dict[str, str]],
        facts: Mapping[str, Any] | None = None,
        page: Mapping[str, Any] | None = None,
    ) -> None:
        self.problems = problems
        self.facts: dict[str, Any] = dict(facts or {})
        self.page: dict[str, Any] = dict(page or {})
        super().__init__("\n".join(_sentence(problem) for problem in problems))

    @classmethod
    def one(
        cls,
        message: str,
        field: str = "",
        facts: Mapping[str, Any] | None = None,
        page: Mapping[str, Any] | None = None,
    ) -> RequestProblems:
        """A single problem: ``message`` about ``field``, or about the whole request when empty."""
        return cls([{"field": field, "message": message}], facts, page)


def _sentence(problem: Mapping[str, str]) -> str:
    field, message = problem.get("field", ""), problem["message"]
    return f"{field}: {message}" if field else message


def problems_of(error: ValidationError) -> list[dict[str, str]]:
    """A pydantic error as problems: the field's dotted path, and the plugin's own sentence when it raised one."""
    problems = []
    for item in error.errors(include_url=False):
        field = ".".join(str(part) for part in item.get("loc", ()))
        context = item.get("ctx") or {}
        cause = context.get("error")
        # A validator that raises ValueError("...") wrote the sentence; pydantic prefixes "Value error, ".
        message = str(cause) if item.get("type") == "value_error" and cause is not None else str(item["msg"])
        problems.append({"field": field, "message": message})
    return problems


def validate_request(model: type[RunRequest], body: Mapping[str, Any], *, to_start: bool = False) -> RunRequest:
    """Validate a run body against ``model``, host keys removed.

    Args:
        model: The plugin's request model.
        body: The run body.
        to_start: Refuse an empty start-only field too (:meth:`RunRequest.start_problems`), as a start does.

    Raises:
        RequestProblems: When the body does not satisfy the model.

    """
    try:
        request = model.model_validate(plugin_fields(body))
    except ValidationError as error:
        raise RequestProblems(problems_of(error)) from None
    missing = request.start_problems() if to_start else []
    if missing:
        raise RequestProblems(missing)
    return request
