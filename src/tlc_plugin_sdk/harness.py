# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Run a plugin's routes in-process, without a compute service.

The worker (:mod:`tlc_plugin_sdk.worker`) serves a plugin's Litestar app on a socket for the host
to proxy to. The harness builds the **same** app (:func:`~tlc_plugin_sdk.asgi_app.build_plugin_app`)
and calls it in-process: no host, no supervisor, no socket, no sign-in. One request is one ASGI
call, which is the whole interaction for an infrastructure plugin's request/response routes.

Uses:

- **Headless tests and smoke checks.** Drive a plugin's routes from CI or a terminal against
  recorded or real provider responses::

      with PluginHarness.from_manifest("src/tlc_plugin_aws") as h:
          print(h.get("/infra/capabilities").json())

  or ``python -m tlc_plugin_sdk.harness src/tlc_plugin_aws GET /infra/capabilities``.
- **Running a plugin somewhere a worker cannot run**, with the caller supplying everything a host
  would: the request body (including any credentials the plugin reads from it) and, through
  ``config_root``, the settings the plugin loads.

The harness adds nothing to a request: whatever a host would stamp (identity, credentials) the
caller passes explicitly. Job routes (``/jobs/*``) are not mounted; a harnessed plugin serves its
own routes plus ``/health``, ``/ui`` and ``/compute``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from litestar.testing import TestClient

    from tlc_plugin_sdk.contract import HubPlugin
    from tlc_plugin_sdk.request import RunRequest

__all__ = [
    "CredentialRequirement",
    "HarnessResponse",
    "Manifest",
    "PluginHarness",
    "forward_for",
    "parse_credential_routes",
    "parse_credentials",
    "parse_data_keys",
    "read_manifest",
]

_SERVICE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_SERVICE_MAX_LENGTH = 100
_DATA_KEY_PATTERN = re.compile(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*")


@dataclass(frozen=True)
class CredentialRequirement:
    """One service a plugin may be given a SECRET Connection's value for (``[runtime] credentials``).

    Attributes:
        service: The service slug (``huggingface``, ``kaggle``, ``wandb``, …): what a SECRET
            Connection's ``provider`` names.
        required: The plugin cannot do its work without one.
        value_hint: Plain-text help describing the value to enter; never a credential itself.
    """

    service: str
    required: bool = False
    value_hint: str = ""


def parse_credentials(raw: object) -> tuple[CredentialRequirement, ...]:
    """Validate a manifest's ``[runtime] credentials``: a list of ``{service, required?}`` tables.

    Args:
        raw: The manifest value (``None`` when absent).

    Returns:
        The requirements, in declaration order.

    Raises:
        ValueError: When the value is not a list of such tables, a ``service`` is not a lower-case
            slug (``^[a-z0-9][a-z0-9._-]*$``, at most 100 characters), ``required`` is not a
            boolean, ``value_hint`` is not a string, or a service is listed twice.
    """
    if raw is None:
        return ()
    if not isinstance(raw, list):
        msg = "[runtime] credentials is a list of { service, required } tables"
        raise ValueError(msg)
    requirements: list[CredentialRequirement] = []
    for entry in raw:
        if not isinstance(entry, dict):
            msg = f"[runtime] credentials entries are tables, got {entry!r}"
            raise ValueError(msg)
        service, required = entry.get("service"), entry.get("required", False)
        if not isinstance(service, str) or len(service) > _SERVICE_MAX_LENGTH or not _SERVICE_PATTERN.match(service):
            msg = f"[runtime] credentials: service {service!r} is not a lower-case slug"
            raise ValueError(msg)
        if not isinstance(required, bool):
            msg = f"[runtime] credentials: required for {service!r} is true or false"
            raise ValueError(msg)
        if any(r.service == service for r in requirements):
            msg = f"[runtime] credentials lists {service!r} twice"
            raise ValueError(msg)
        hint = entry.get("value_hint", "")
        if not isinstance(hint, str):
            msg = f"[runtime] credentials: value_hint for {service!r} is a string"
            raise ValueError(msg)
        requirements.append(CredentialRequirement(service=service, required=required, value_hint=hint.strip()))
    return tuple(requirements)


def parse_credential_routes(raw: object) -> tuple[str, ...]:
    """Validate and normalize a manifest's ``[runtime] credential_routes`` (as ``node_routes``).

    ``"preview"``, ``"/preview/"`` and ``"/preview"`` all mean ``/preview``; ``"/"`` alone means
    every custom route. Duplicates collapse.

    Args:
        raw: The manifest value (``None`` when absent).

    Returns:
        The normalized prefixes, in declaration order.

    Raises:
        ValueError: When the value is not a list of non-blank strings.
    """
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(item, str) and item.strip() for item in raw):
        msg = '[runtime] credential_routes is a list of route prefixes ("/preview")'
        raise ValueError(msg)
    routes: list[str] = []
    for item in raw:
        text = item.strip().strip("/")
        prefix = "/" + text if text else "/"
        if prefix not in routes:
            routes.append(prefix)
    return tuple(routes)


def parse_data_keys(raw: object, name: str) -> tuple[str, ...]:
    """Validate a manifest's ``[runtime] data_inputs`` or ``data_outputs``: dotted keys into the run body.

    Each key names a value in the JSON body of the plugin's run (or a route's body) — ``"folder"``,
    ``"source.table_url"`` — whose string (or list of strings) is data the run reads (``data_inputs``)
    or a place it writes (``data_outputs``). The host plans and checks those values for the run target.
    Duplicates collapse.

    Args:
        raw: The manifest value (``None`` when absent).
        name: ``data_inputs`` or ``data_outputs``, for the error message.

    Returns:
        The keys, in declaration order.

    Raises:
        ValueError: When the value is not a list of dotted keys (``[A-Za-z0-9_]+`` segments joined by ``.``).
    """
    if raw is None:
        return ()
    if not isinstance(raw, list):
        msg = f'[runtime] {name} is a list of dotted keys into the run body ("folder", "source.table_url")'
        raise ValueError(msg)
    keys: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not _DATA_KEY_PATTERN.fullmatch(item):
            msg = f"[runtime] {name}: {item!r} is not a dotted key (letters, digits and _, joined by '.')"
            raise ValueError(msg)
        if item not in keys:
            keys.append(item)
    return tuple(keys)


@dataclass(frozen=True)
class Manifest:
    """The fields of a plugin manifest the harness needs.

    Attributes:
        id: The plugin id (``id``).
        entrypoint: ``module:ClassName`` (``[runtime] entrypoint``).
        kind: ``compute``, ``infrastructure`` or ``service`` (``kind``; ``compute`` when absent).
        source_dir: The directory the manifest was read from. Its parent is what makes the
            plugin's package importable when the plugin is not installed.
        credentials: The services the plugin may be given a token for (``[runtime] credentials``).
        credential_routes: The custom routes that receive it (``[runtime] credential_routes``).
        data_inputs: Dotted keys into the run body naming data the run reads (``[runtime] data_inputs``).
        data_outputs: Dotted keys naming places the run writes to (``[runtime] data_outputs``).
        ui_capabilities: What the plugin's page asks the Hub for (``[ui] capabilities``), e.g. ``keep``.
    """

    id: str
    entrypoint: str
    kind: str
    source_dir: Path
    credentials: tuple[CredentialRequirement, ...] = field(default=())
    credential_routes: tuple[str, ...] = field(default=())
    data_inputs: tuple[str, ...] = field(default=())
    data_outputs: tuple[str, ...] = field(default=())
    ui_capabilities: tuple[str, ...] = field(default=())


def _toml_load(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        return tomllib.load(f)


def _manifest_table(directory: Path) -> tuple[Path, dict[str, Any]] | None:
    """The file holding a plugin's manifest and its table, as :func:`read_manifest` finds them; ``None`` when none."""
    for filename in ("plugin.toml", "pyproject.toml"):
        path = directory / filename
        if not path.is_file():
            continue
        data = _toml_load(path)
        tool = data.get("tool")
        table = tool.get("tlc-compute") if isinstance(tool, dict) else None
        if not isinstance(table, dict):
            table = data if "id" in data else None
        if table is not None:
            return path, table
    return None


def read_manifest(plugin_dir: str | Path) -> Manifest:
    """Read a plugin's manifest from ``plugin.toml`` or ``pyproject.toml`` in ``plugin_dir``.

    Accepts the two layouts a host accepts: a standalone ``plugin.toml`` with top-level keys, or a
    ``[tool.tlc-compute]`` table (in either file). ``plugin.toml`` wins when both exist.

    Args:
        plugin_dir: The directory holding the manifest (e.g. ``src/tlc_plugin_aws``).

    Returns:
        The manifest's id, entrypoint, kind, credential declarations, data keys and page capabilities.

    Raises:
        FileNotFoundError: When neither file holds a manifest.
        ValueError: When the manifest lacks ``id`` or ``[runtime] entrypoint``, or declares
            ``credentials`` / ``credential_routes`` / ``data_inputs`` / ``data_outputs`` of the wrong
            shape, or ``credential_routes`` without ``credentials``.
    """
    directory = Path(plugin_dir).resolve()
    found = _manifest_table(directory)
    if found is not None:
        path, table = found
        runtime = table.get("runtime")
        entrypoint = runtime.get("entrypoint", "") if isinstance(runtime, dict) else ""
        plugin_id = str(table.get("id", "") or "")
        if not plugin_id or not entrypoint:
            msg = f"{path}: a manifest needs 'id' and '[runtime] entrypoint'"
            raise ValueError(msg)
        runtime_table = runtime if isinstance(runtime, dict) else {}
        try:
            credentials = parse_credentials(runtime_table.get("credentials"))
            credential_routes = parse_credential_routes(runtime_table.get("credential_routes"))
            data_inputs = parse_data_keys(runtime_table.get("data_inputs"), "data_inputs")
            data_outputs = parse_data_keys(runtime_table.get("data_outputs"), "data_outputs")
        except ValueError as exc:
            msg = f"{path}: {exc}"
            raise ValueError(msg) from exc
        if credential_routes and not credentials:
            msg = f"{path}: [runtime] credential_routes needs [runtime] credentials to say which service"
            raise ValueError(msg)
        ui = table.get("ui")
        asked = ui.get("capabilities") if isinstance(ui, dict) else None
        return Manifest(
            id=plugin_id,
            entrypoint=str(entrypoint),
            kind=str(table.get("kind", "") or "compute"),
            source_dir=directory,
            credentials=credentials,
            credential_routes=credential_routes,
            data_inputs=data_inputs,
            data_outputs=data_outputs,
            ui_capabilities=tuple(c for c in asked if isinstance(c, str)) if isinstance(asked, list) else (),
        )
    msg = f"No plugin manifest (plugin.toml or [tool.tlc-compute] in pyproject.toml) in {directory}"
    raise FileNotFoundError(msg)


def _load_entrypoint(entrypoint: str) -> HubPlugin:
    module_name, _, cls_name = entrypoint.partition(":")
    if not module_name or not cls_name:
        msg = f"An entrypoint is 'module:ClassName', got {entrypoint!r}"
        raise ValueError(msg)
    import importlib

    module = importlib.import_module(module_name)
    plugin: HubPlugin = getattr(module, cls_name)()
    return plugin


@dataclass(frozen=True)
class HarnessResponse:
    """One response from a harnessed plugin.

    Attributes:
        status_code: The HTTP status.
        headers: Response headers, lower-cased names.
        content: The raw body.
    """

    status_code: int
    headers: dict[str, str]
    content: bytes

    @property
    def text(self) -> str:
        """The body decoded as UTF-8 (undecodable bytes replaced)."""
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        """The body parsed as JSON.

        Returns:
            The decoded JSON value.
        """
        return json.loads(self.content)


class PluginHarness:
    """A plugin's Litestar app, called in-process.

    Use as a context manager: entering runs the app's lifespan (and the plugin's
    ``initialise_runtime`` hook, when ``initialise`` is true), leaving shuts both down and
    restores any redirected settings root.

    Args:
        plugin: The plugin instance.
        plugin_id: The id a host would hydrate onto the instance (the manifest ``id``).
        config_root: When set, :class:`~tlc_plugin_sdk.shared.config_store.PluginConfigStore`
            reads and writes settings under this directory instead of ``~/.3lc-plugin-configs``
            for the harness's lifetime — so a run can use a prepared, secret-free settings file
            and never touch the real one. The redirect is process-wide: harnesses with different
            roots must not be open at the same time.
        initialise: Run the plugin's ``initialise_runtime`` hook on entry, as a worker does.
    """

    def __init__(
        self,
        plugin: HubPlugin,
        *,
        plugin_id: str,
        config_root: str | Path | None = None,
        initialise: bool = True,
    ) -> None:
        plugin.id = plugin_id
        self.plugin = plugin
        self.plugin_id = plugin_id
        self._config_root = Path(config_root) if config_root is not None else None
        self._initialise = initialise
        # The override in force before ``__enter__`` swapped it (``None`` is "follow the home
        # directory"), and whether a swap is outstanding.
        self._previous_root: Path | None = None
        self._swapped_root = False
        self._client: TestClient[Any] | None = None

    @classmethod
    def from_manifest(
        cls,
        plugin_dir: str | Path,
        *,
        config_root: str | Path | None = None,
        initialise: bool = True,
    ) -> PluginHarness:
        """Load the plugin a manifest names and wrap it.

        The manifest directory's parent is put on ``sys.path`` when the entrypoint's module is not
        importable already, so a source checkout (``src/<package>/plugin.toml``) works without an
        install. The plugin's own dependencies must be importable in this interpreter.

        Args:
            plugin_dir: The directory holding ``plugin.toml`` / ``pyproject.toml``.
            config_root: See :class:`PluginHarness`.
            initialise: See :class:`PluginHarness`.

        Returns:
            A harness for the plugin, not yet entered.
        """
        manifest = read_manifest(plugin_dir)
        import importlib.util

        module_name = manifest.entrypoint.partition(":")[0]
        if importlib.util.find_spec(module_name.split(".")[0]) is None:
            sys.path.insert(0, str(manifest.source_dir.parent))
        plugin = _load_entrypoint(manifest.entrypoint)
        return cls(plugin, plugin_id=manifest.id, config_root=config_root, initialise=initialise)

    def __enter__(self) -> PluginHarness:
        from litestar.testing import TestClient

        from tlc_plugin_sdk.asgi_app import build_plugin_app
        from tlc_plugin_sdk.shared import config_store

        if self._config_root is not None:
            self._config_root.mkdir(parents=True, exist_ok=True)
            self._previous_root = config_store.CONFIG_ROOT
            config_store.CONFIG_ROOT = self._config_root
            self._swapped_root = True
        if self._initialise:
            from tlc_plugin_sdk.worker import _initialise_runtime

            _initialise_runtime(self.plugin, self.plugin_id)
        client: TestClient[Any] = TestClient(app=build_plugin_app(self.plugin))
        client.__enter__()
        self._client = client
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        client, self._client = self._client, None
        try:
            if client is not None:
                client.__exit__(exc_type, exc, tb)
        finally:
            if self._swapped_root:
                from tlc_plugin_sdk.shared import config_store

                config_store.CONFIG_ROOT = self._previous_root
                self._previous_root = None
                self._swapped_root = False

    def call(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
    ) -> HarnessResponse:
        """Send one request to the plugin's app.

        Args:
            method: The HTTP method.
            path: The plugin-relative path, e.g. ``/infra/capabilities`` (a query string is kept).
            json_body: A JSON-serializable body, or ``None`` for none.
            params: Query parameters.
            headers: Request headers, sent as given (the harness adds none).
            content: A raw body, sent as given (instead of ``json_body``).

        Returns:
            The plugin's response.

        Raises:
            RuntimeError: When the harness has not been entered.
        """
        if self._client is None:
            msg = "Enter the harness (`with PluginHarness(...) as h:`) before calling it"
            raise RuntimeError(msg)
        response = self._client.request(
            method.upper(),
            "/" + path.lstrip("/"),
            json=json_body,
            content=content,
            params=params,
            headers=headers,
        )
        return HarnessResponse(
            status_code=response.status_code,
            headers={k.lower(): v for k, v in response.headers.items()},
            content=response.content,
        )

    def run_job(self, body: dict[str, Any], *, job_id: str = "job-1", timeout: float = 30.0) -> list[dict[str, Any]]:
        """Run one job of the plugin as a worker runs it, and return its events.

        The body goes through the plugin's request model and ``check()`` first, as every run body
        does, so a refused body ends in an ``error`` event with the problems' sentences.

        Args:
            body: The run body.
            job_id: The job's id, as its events carry it.
            timeout: How long to wait for the job to end, in seconds.

        Returns:
            The job's events in order (``progress``, ``output``, ``result``, …), the last one its end:
            ``done``, ``error`` or ``cancelled``.

        Raises:
            TimeoutError: When the job has not ended in time.
        """
        import tempfile

        from tlc_plugin_sdk.contract import ComputePlugin
        from tlc_plugin_sdk.worker import _Worker

        if not isinstance(self.plugin, ComputePlugin):
            msg = f"{self.plugin_id} runs no jobs"
            raise TypeError(msg)
        with tempfile.TemporaryDirectory() as state:
            job = _Worker(self.plugin, self.plugin_id, Path(state)).start_job(job_id, dict(body))
            if not job.wait(timeout):
                msg = f"Job {job_id} of {self.plugin_id} did not end in {timeout:g} s"
                raise TimeoutError(msg)
            events = []
            while not job.events.empty():
                events.append(job.events.get_nowait())
        return events

    def get(self, path: str, **kwargs: Any) -> HarnessResponse:
        """``call("GET", path, ...)``.

        Args:
            path: The plugin-relative path.
            **kwargs: As :meth:`call`.

        Returns:
            The plugin's response.
        """
        return self.call("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> HarnessResponse:
        """``call("POST", path, ...)``.

        Args:
            path: The plugin-relative path.
            **kwargs: As :meth:`call`.

        Returns:
            The plugin's response.
        """
        return self.call("POST", path, **kwargs)


_VOID_TAGS = frozenset({
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "source",
    "track",
    "wbr",
})


class _PageModes(HTMLParser):
    """Each named field of a page and the modes it is shown in, read from the ``data-modes`` around it.

    Attributes:
        modes: Per field, per mode field, the values the page shows it for: ``{name: [{"format": {"csv"}}]}``,
            one entry per element of that name.
        mode_fields: The fields named by ``data-mode-field``.

    A ``data-modes`` with no ``data-mode-field`` around it is the page's own, as it is the runtime's.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, dict[str, str]]] = []
        self.modes: dict[str, list[dict[str, set[str]]]] = {}
        self.mode_fields: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._element(tag, {key: value or "" for key, value in attrs}, closed=tag in _VOID_TAGS)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._element(tag, {key: value or "" for key, value in attrs}, closed=True)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return

    def _element(self, tag: str, attrs: dict[str, str], *, closed: bool) -> None:
        chain = [*self.stack, (tag, attrs)]
        if "data-mode-field" in attrs:
            self.mode_fields.add(attrs["data-mode-field"])
        if tag in {"input", "select", "textarea", "tlc-table-field", "tlc-table-list"} and attrs.get("name"):
            shown: dict[str, set[str]] = {}
            for index, (_, at) in enumerate(chain):
                holder = next((h for _, h in reversed(chain[: index + 1]) if "data-mode-field" in h), None)
                if "data-modes" not in at or holder is None:
                    continue
                key, values = holder["data-mode-field"], set(at["data-modes"].split())
                shown[key] = shown[key] & values if key in shown else values
            self.modes.setdefault(attrs["name"], []).append(shown)
        if not closed:
            self.stack.append((tag, attrs))


def _mode_problems(html: str, model: type[RunRequest]) -> list[str]:
    """Where the page shows a field in other modes than its model's ``when`` uses it in."""
    import typing

    from tlc_plugin_sdk.request import _or, _when

    page = _PageModes()
    page.feed(html)
    problems = [
        f"data-mode-field names {key}, which the request model doesn't have"
        for key in sorted(page.mode_fields - set(model.model_fields))
    ]

    def choices(key: str) -> set[str] | None:
        info = model.model_fields.get(key)
        annotation = info.annotation if info else None
        return (
            {str(choice) for choice in typing.get_args(annotation)}
            if typing.get_origin(annotation) is typing.Literal
            else None
        )

    for name, info in model.model_fields.items():
        used = {key: {str(value) for value in values} for key, values in _when(info).items()}
        for shown in page.modes.get(name, []):
            for key in sorted(set(shown) | set(used)):
                every = choices(key)
                on_page, in_model = shown.get(key, every), used.get(key, every)
                if on_page == in_model:
                    continue

                def where(values: set[str] | None, key: str = key, every: set[str] | None = every) -> str:
                    return (
                        f"for every {key}"
                        if values is None or values == every
                        else f"when {key} is {_or(sorted(values))}"
                    )

                problem = f"The page shows {name} {where(on_page)}; the request model uses it {where(in_model)}"
                if problem not in problems:
                    problems.append(problem)
    return problems


def _check_list_problems(html: str, named: set[str], properties: set[str], is_list: Callable[[str], bool]) -> list[str]:
    """Where a field drawn as a check list (``data-check-list``) can't be one: the runtime keeps its ticks by its
    ``id`` and ``name``, in a list field of the model, for the fields its ``data-check-list-for`` names."""
    problems: list[str] = []
    for tag in _FIELD_TAG.finditer(html):
        if not re.search(r'\sdata-check-list\s*=\s*"', tag.group()):
            continue
        name = re.search(r'\sname\s*=\s*"([^"]*)"', tag.group())
        listed = f"The check list {name.group(1)}" if name else "A check list"
        if name is None or not re.search(r'\sid\s*=\s*"[^"]+"', tag.group()):
            problems.append(f"{listed} has no name or no id: the runtime keeps its ticks by both")
        elif name.group(1) in properties and not is_list(name.group(1)):
            problems.append(f"{listed} is not a list in the request model")
        sources = re.search(r'\sdata-check-list-for\s*=\s*"([^"]*)"', tag.group())
        if sources is None or not sources.group(1).split():
            problems.append(f"{listed} names no source in data-check-list-for: the fields its ticks belong to")
            continue
        problems += [
            f"{listed} names {source} in data-check-list-for, which the page has no field for"
            for source in sources.group(1).split()
            if source not in named
        ]
    return problems


_FIELD_TAG = re.compile(r"<(input|select|textarea|tlc-table-field|tlc-table-list)\b[^>]*>", re.IGNORECASE | re.DOTALL)
_STARTS_ITSELF = re.compile(r"\s(value|min|max|minlength|maxlength|checked)(?=\s*=|\s|/?>)", re.IGNORECASE)


def request_page_problems(plugin_dir: str | Path) -> list[str]:
    """Where a plugin's page, its request model and its tool file disagree; empty when they are one.

    A plugin with a ``request_model`` keeps one test on this::

        assert request_page_problems(PLUGIN_DIR) == []

    It reads the ``ui.html`` beside the manifest and reports

    - a named field the model doesn't have, and a model field the page has no field for; a field named as a
      host key (``_config_id``) is the page's to send and the job's to read from ``ctx.params``, never the
      model's;
    - a field that sets its own start (``value``, ``min``, ``max``, ``maxlength``, ``checked``, a
      ``selected`` option; a radio's or a checkbox's ``value`` is its choice): the runtime gives it the model's;
    - a ``<select>`` whose options, or a group of radios whose values, are not the values of its
      field's ``Literal``, in order;
    - a start button whose ``data-start-each`` names no list field of the model;
    - a field drawn as a check list (``data-check-list``) that is not a list field of the model, has no ``id``, or
      names no field of the page as its source (``data-check-list-for``);
    - a field the page shows in other modes (``data-modes`` under a ``data-mode-field``) than its
      model's ``when`` uses it in, and a ``data-mode-field`` the model doesn't have;
    - a tool file (``[mcp] tools``) that is not what the model writes.

    Args:
        plugin_dir: The directory holding the plugin's manifest and ``ui.html``.

    Returns:
        One sentence per disagreement.

    Raises:
        ValueError: When the plugin has no request model.
    """
    import typing

    from tlc_plugin_sdk.request import is_host_key

    manifest = read_manifest(plugin_dir)
    model = getattr(type(PluginHarness.from_manifest(plugin_dir).plugin), "request_model", None)
    if model is None:
        msg = f"{manifest.id} has no request model"
        raise ValueError(msg)
    html = (manifest.source_dir / "ui.html").read_text(encoding="utf-8")
    problems: list[str] = []
    named: set[str] = set()
    radios: dict[str, list[str]] = {}
    for tag in _FIELD_TAG.finditer(html):
        name = re.search(r'\sname\s*=\s*"([^"]*)"', tag.group())
        if name is None:
            continue
        named.add(name.group(1))
        kind = re.search(r'\stype\s*=\s*"(radio|checkbox)"', tag.group(), re.IGNORECASE)
        starts = _STARTS_ITSELF.findall(tag.group())
        if kind:
            starts = [attribute for attribute in starts if attribute.lower() != "value"]
            choice = re.search(r'\svalue\s*=\s*"([^"]*)"', tag.group())
            if kind.group(1).lower() == "radio" and choice:
                radios.setdefault(name.group(1), []).append(choice.group(1))
        if starts:
            problems.append(
                f"The field {name.group(1)} sets its own start; the model's default and range are the page's"
            )
        if tag.group(1).lower() == "select" and name.group(1) in model.model_fields:
            end = html.find("</select>", tag.end())
            options = html[tag.end() : end]
            if re.search(r"<option\b[^>]*\sselected\b", options, re.IGNORECASE):
                problems.append(
                    f"An option of {name.group(1)} is selected in the markup; the model's default is the page's"
                )
            annotation = model.model_fields[name.group(1)].annotation
            choices = typing.get_args(annotation) if typing.get_origin(annotation) is typing.Literal else ()
            values = re.findall(r'<option\b[^>]*\svalue\s*=\s*"([^"]*)"', options, re.IGNORECASE)
            if choices and values != [str(choice) for choice in choices]:
                problems.append(f"The options of {name.group(1)} are {values}; the model's are {list(choices)}")
    for group, values in radios.items():
        annotation = model.model_fields[group].annotation if group in model.model_fields else None
        choices = typing.get_args(annotation) if typing.get_origin(annotation) is typing.Literal else ()
        if choices and values != [str(choice) for choice in choices]:
            problems.append(f"The choices of {group} are {values}; the model's are {list(choices)}")
    properties = model.model_json_schema().get("properties", {})

    def is_list(field: str) -> bool:
        schema = properties.get(field, {})
        return "array" in {schema.get("type"), *(part.get("type") for part in schema.get("anyOf", []))}

    each = re.search(r'\sdata-start-each\s*=\s*"([^"]*)"', html)
    if each:
        field = each.group(1)
        named_by = f"The start button's data-start-each names {field}"
        if field not in properties:
            problems.append(f"{named_by}, which the request model doesn't have")
        elif not is_list(field):
            problems.append(f"{named_by}, which is not a list in the request model")
    problems += _check_list_problems(html, named, set(properties), is_list)
    problems += _mode_problems(html, model)
    problems += [
        f"The page has a field {name} the request model doesn't"
        for name in sorted(named - set(model.model_fields))
        if not is_host_key(name)
    ]
    problems += [
        f"The request model's {name} has no field on the page" for name in sorted(set(model.model_fields) - named)
    ]
    if model.tool:
        from tlc_plugin_sdk.mcp import stale_tools

        stale = stale_tools(manifest.source_dir)
        if stale:
            problems.append(stale)
    return problems


Forward = Callable[..., Awaitable[tuple[int, dict[str, str], bytes]]]


def forward_for(harness: PluginHarness) -> Forward:
    """A host-shaped ``forward`` that calls the harnessed plugin instead of a worker.

    A host test plugs the result in where the host's worker transport goes: it is
    ``async def forward(spec, method, path, *, headers=None, content=None, timeout=None)`` and
    returns ``(status, headers, body)`` — the harness is called in a thread, ``spec`` is ignored
    (the harness holds one plugin), and ``path`` keeps any query string.

    Args:
        harness: An entered harness.

    Returns:
        The forwarder.
    """

    async def forward(
        spec: Any,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        content: bytes | None = None,
        timeout: float | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        del spec, timeout
        import asyncio

        response = await asyncio.to_thread(
            harness.call, method, path, headers=dict(headers) if headers else None, content=content
        )
        return response.status_code, response.headers, response.content

    return forward


def main(argv: list[str] | None = None) -> int:
    """``python -m tlc_plugin_sdk.harness <plugin_dir> <METHOD> <path> [--json BODY] [--header N=V]``.

    Prints the status line to stderr and the body to stdout (pretty-printed when it is JSON).

    Args:
        argv: Arguments (default: ``sys.argv[1:]``).

    Returns:
        0 for a 2xx response, 1 otherwise.
    """
    parser = argparse.ArgumentParser(prog="python -m tlc_plugin_sdk.harness", description=__doc__.splitlines()[0])
    parser.add_argument("plugin_dir", help="Directory holding plugin.toml or pyproject.toml")
    parser.add_argument("method", help="HTTP method")
    parser.add_argument("path", help="Plugin-relative path, e.g. /infra/capabilities")
    parser.add_argument("--json", dest="body", default=None, help="JSON request body")
    parser.add_argument(
        "--header", action="append", default=[], metavar="NAME=VALUE", help="Request header (repeatable)"
    )
    parser.add_argument("--config-root", default=None, help="Settings root instead of ~/.3lc-plugin-configs")
    parser.add_argument("--no-initialise", action="store_true", help="Skip the plugin's initialise_runtime hook")
    args = parser.parse_args(argv)

    import logging

    # The in-process client logs every request at INFO; the status line below says the same.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    body = json.loads(args.body) if args.body is not None else None
    headers = dict(item.split("=", 1) for item in args.header)
    harness = PluginHarness.from_manifest(
        args.plugin_dir, config_root=args.config_root, initialise=not args.no_initialise
    )
    with harness as h:
        response = h.call(args.method, args.path, json_body=body, headers=headers or None)
    print(f"{response.status_code} {args.method.upper()} {args.path}", file=sys.stderr)
    try:
        print(json.dumps(response.json(), indent=2))
    except ValueError:
        print(response.text)
    return 0 if 200 <= response.status_code < 300 else 1


if __name__ == "__main__":
    raise SystemExit(main())
