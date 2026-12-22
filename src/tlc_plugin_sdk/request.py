# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""One model for what a job runs with: its page's fields, its run body, its MCP tool's arguments.

A plugin declares a :class:`RunRequest` subclass as ``request_model`` on its
:class:`~tlc_plugin_sdk.ComputePlugin`. From that one model the SDK

- validates every run body before ``run_job`` and hands the result to it as ``ctx.request``;
- serves the plugin's ``POST /check`` route: the same validation, then the plugin's ``check()``;
- reports the job's ``title`` and ``request`` outputs when the job starts, and its title again once
  its run is known (``RunRequest.run_field``);
- writes the plugin's MCP tool (:func:`tlc_plugin_sdk.mcp.request_tool`).

The run body also carries keys the host owns: who the job runs for, where it runs and writes,
its credentials. Those are :data:`HOST_KEYS`, plus every key that starts with an underscore; they
are never a request's fields, and :func:`plugin_fields` removes them before a model sees a body.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Annotated, Any, ClassVar, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    ModelWrapValidatorHandler,
    ValidationError,
    model_validator,
)
from pydantic.fields import FieldInfo
from pydantic_core import InitErrorDetails, PydanticCustomError, PydanticUndefined

from tlc_plugin_sdk.job_context import JobFailed
from tlc_plugin_sdk.shared.url_utils import normalize_path_or_url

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
#: The ``json_schema_extra`` key of a field only some modes use: the mode field's name and the values it is used
#: for, ``{"when": {"format": ["csv", "xlsx"]}}`` (:class:`RunRequest`).
WHEN = "when"
#: Beside :data:`WHEN`, a field its modes require: ``True``, or the sentence an empty one is refused with.
REQUIRED_IN_MODE = "required_in_mode"
#: What a start says of an empty field it needs, when the field names no sentence of its own.
FILL_IN = "Fill this in"
#: What a job that failed for no reason of the person's says after its sentence: "The export could not be written
#: to s3://…: " + TRY_AGAIN.
TRY_AGAIN = "try again, and see the Compute Service's log if it fails again"


def _a_place(value: str) -> str:
    if not value:
        return value
    try:
        return normalize_path_or_url(value)
    except ValueError:
        msg = f"Give an absolute path or a bucket URL, not '{value}'"
        raise ValueError(msg) from None


#: A request field that names a place a job reads or writes, as the page's chooser picks it: an absolute path on the
#: machine the job runs on, or a bucket URL, normalized. Empty stays empty: the field's default or a start-only field
#: says what an empty one means.
Place = Annotated[str, AfterValidator(_a_place)]


def _extra(info: FieldInfo) -> Mapping[str, Any]:
    return info.json_schema_extra if isinstance(info.json_schema_extra, dict) else {}


def _modes(when: Mapping[str, Any]) -> dict[str, list[Any]]:
    """A ``when``: each mode field's name and the values the field is used for, one value as a list of one."""
    return {key: list(values) if isinstance(values, list | tuple) else [values] for key, values in when.items()}


def _when(info: FieldInfo) -> dict[str, list[Any]]:
    """A field's modes; empty for a field every mode uses."""
    return _modes(_extra(info).get(WHEN) or {})


def _empty(value: object) -> bool:
    return value is None or value == "" or value == []


def _or(values: list[Any]) -> str:
    words = [str(value) for value in values]
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} or {words[-1]}"


def _finish_schema(schema: dict[str, Any]) -> None:
    """List each start-only field under the schema's ``required``, and say a mode's field's modes in its description."""
    required = schema.setdefault("required", [])
    for name, prop in schema.get("properties", {}).items():
        if not isinstance(prop, dict):
            continue
        if prop.get(START_ONLY) and name not in required:
            required.append(name)
        when = prop.get(WHEN)
        if isinstance(when, dict) and when:
            modes = " and ".join(f"{key} is {_or(values)}" for key, values in _modes(when).items())
            then = ", and required then" if prop.get(REQUIRED_IN_MODE) else ""
            said = str(prop.get("description", "")).rstrip()
            stop = "" if not said or said.endswith((".", "!", "?")) else "."
            prop["description"] = f"{said}{stop} Only when {modes}{then}.".lstrip()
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

    A field only some modes use names them: ``Field("", json_schema_extra={"when": {"format":
    ["csv", "xlsx"]}})``, the mode field and its values. A request drops such a field outside its
    modes before it is validated, so a value left in it neither refuses nor reaches the job; the
    tool's description says the modes. ``"required_in_mode": True`` beside it (or the sentence an
    empty one is refused with) requires it in its modes. The page shows the field's container only
    in those modes (``data-modes``) and sends it only then.

    Attributes:
        tool: The MCP tool's name (letters, digits, underscores); empty for no tool.
        tool_title: The tool's title, as a person reads it in an approval.
        outputs: The job outputs other programs read, by name: each one's type, a model or any
            type pydantic describes (``list[Split]``). They are described with the tool, and a job
            reports them with ``ctx.output(name, value)``.
        run_field: For a job whose result is the run it makes (a trainer's), the text field that
            names that run, empty when the request leaves the name to the trainer. Once the job
            reports its run (``ctx.result``), its title is ``title()`` again with the run's name
            in that field, so the job is named after the run it made. Empty for none.

    """

    # Closed, and text without the spaces around it: a page's field and a pasted URL often carry some.
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, json_schema_extra=lambda schema, _: _finish_schema(schema)
    )

    tool: ClassVar[str] = ""
    tool_title: ClassVar[str] = ""
    outputs: ClassVar[Mapping[str, Any]] = {}  # name -> a type form (a model, list[Model], ...)
    run_field: ClassVar[str] = ""

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        taken = sorted(name for name in cls.model_fields if is_host_key(name))
        if taken:
            msg = f"{cls.__name__} names host keys as fields: {', '.join(taken)}"
            raise TypeError(msg)
        for name, info in cls.model_fields.items():
            when = _extra(info).get(WHEN)
            if when is None:
                continue
            if not isinstance(when, dict) or not when or set(when) - set(cls.model_fields):
                msg = f"{cls.__name__}.{name}'s {WHEN} names no field of the model: {when!r}"
                raise TypeError(msg)
        run = cls.model_fields.get(cls.run_field) if cls.run_field else None
        if cls.run_field and (run is None or run.annotation is not str):
            msg = f"{cls.__name__}.run_field names no text field of the model: {cls.run_field!r}"
            raise TypeError(msg)

    @classmethod
    def _used(cls, name: str, value_of: Callable[[str], Any]) -> bool:
        """Whether the field ``name`` is used in the modes ``value_of`` reads; an unknown name is left to the model."""
        info = cls.model_fields.get(name)
        return info is None or all(value_of(key) in values for key, values in _when(info).items())

    @model_validator(mode="wrap")
    @classmethod
    def _fields_per_mode(cls, data: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        """Drop the fields the request's modes don't use, validate, then refuse an empty field its modes require."""
        if isinstance(data, Mapping):
            given = data

            def value_of(key: str) -> Any:
                if key in given:
                    return given[key]
                default = cls.model_fields[key].get_default(call_default_factory=True)
                return None if default is PydanticUndefined else default

            data = {key: value for key, value in given.items() if cls._used(key, value_of)}
        request = handler(data)
        empty = []
        for name, info in cls.model_fields.items():
            need = _extra(info).get(REQUIRED_IN_MODE)
            value = getattr(request, name)
            if need and _empty(value) and cls._used(name, lambda key: getattr(request, key)):
                sentence = need if isinstance(need, str) else FILL_IN
                kind = PydanticCustomError("required_in_mode", "{sentence}", {"sentence": sentence})
                empty.append(InitErrorDetails(type=kind, loc=(name,), input=value))
        if empty:
            raise ValidationError.from_exception_data(cls.__name__, empty)
        return request

    def title(self) -> str:
        """The job's name on its card and in the Queue; empty leaves the plugin's name.

        Override it to tell two jobs apart at a glance (Split: the table and the ratio).
        """
        return ""

    def start_problems(self) -> list[dict[str, str]]:
        """The start-only fields that are empty, as problems: what a job needs before it can start."""
        problems = []
        for name, info in type(self).model_fields.items():
            need = _extra(info).get(START_ONLY)
            if need and _empty(getattr(self, name)) and self._used(name, lambda key: getattr(self, key)):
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
