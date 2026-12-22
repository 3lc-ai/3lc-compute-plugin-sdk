# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""``JobContext`` — the surface a plugin's ``run_job`` programs against.

A plugin implements ``run_job(ctx)`` and only ever touches ``ctx`` — it never
grabs a host queue or polls a shared ``cancel_flag``. The **sink** (where emitted
events go) and the **cancel signal** are injected: the worker harness gives a sink
that enqueues events for the streamed control-channel response, and a
``threading.Event`` set by the worker's ``/cancel`` endpoint. Tests inject their
own sink and event and drive ``run_job`` directly.

Import-light: stdlib only. Must not pull in the server stack.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
import warnings
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NoReturn

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from tlc_plugin_sdk.connections import SecretToken

#: The host-owned top-level run-body key that carries :class:`JobIdentity` to the worker.
#: The worker pops it before ``ctx.params`` is built; a plugin never reads or sets it.
IDENTITY_KEY = "_identity"
#: The run-body key carrying the project root the job writes to; the host stamps it at submit.
PROJECT_ROOT_KEY = "project_root_url"
#: The most of a request's title a job reports as its ``title`` output; the host keeps no more.
_TITLE_CHARS = 200


@dataclass(frozen=True)
class JobIdentity:
    """Who a job runs for: the tenant identity the host stamped when it started the job.

    Every field is the canonical string form of the id the host's identity provider uses
    (UUIDs in the hosted service) or ``None`` when the host did not know it — a keyless local
    dev host knows no user, and no host knows a project id yet. Plugins read this for
    attribution and for authorization decisions made on their behalf later (a credential
    lease is issued to a *job's* identity, never to a plugin); they never set it.

    Attributes:
        user_id: The user who started the job.
        org_id: The organization (tenant) the job belongs to.
        project_id: The project the job belongs to, when the host resolved one.

    """

    user_id: str | None = None
    org_id: str | None = None
    project_id: str | None = None

    @classmethod
    def from_wire(cls, raw: object) -> JobIdentity:
        """Build an identity from the run body's ``_identity`` value, tolerating anything.

        Unknown keys are ignored and non-string values read as unknown, so a host of any
        version can stamp whatever it knows and an old worker never fails a job over it.

        Args:
            raw: The value found under :data:`IDENTITY_KEY`, or ``None``.

        Returns:
            The identity; empty when ``raw`` is not a mapping.

        """
        if not isinstance(raw, dict):
            return cls()
        mapping: Mapping[str, object] = raw
        return cls(
            user_id=_str_or_none(mapping.get("user_id")),
            org_id=_str_or_none(mapping.get("org_id")),
            project_id=_str_or_none(mapping.get("project_id")),
        )

    @property
    def known(self) -> bool:
        """Whether the host stamped any identity at all."""
        return any((self.user_id, self.org_id, self.project_id))


def _is_run_url(url: str) -> bool:
    """Whether a result is a run: its URL ends ``<project>/runs/<run>``, as 3LC lays runs out.

    A request's ``run_field`` says its job makes a run, not that every result it reports is one: a
    job may report a table in one mode and its run in another, and a table's name must not take the
    run's place in the title. Read from the text, so this module stays import-light.
    """
    from tlc_plugin_sdk.shared.url_utils import name_of, parent_of

    text = url.strip().rstrip("/")
    return bool(name_of(text)) and name_of(parent_of(text)) == "runs"


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


class JobFailed(Exception):
    """Fail the current job with a clean, user-facing message.

    Raised by :meth:`JobContext.fail`. The worker turns a ``JobFailed`` into the
    terminal ``error`` event carrying the message **verbatim** (no ``TypeName:``
    prefix); any *other* exception is reported as ``f"{type}: {exc}"``. So a plugin
    reaches for this (or ``ctx.fail``) when it has a message worth showing the user,
    and lets ordinary exceptions propagate for genuine faults.
    """


class JobContext:
    """Host-provided context a plugin uses to drive one job.

    Args:
        job_id: Unique id for this job.
        params: Job parameters (parsed request body / query).
        state_dir: Writable per-plugin scratch dir that survives a venv
            reinstall/reload (plugins must not write inside their package dir).
        sink: Callable invoked with each emitted event dict.
        cancel_event: Set by the host/worker to request cooperative cancellation.
        identity: Who the job runs for (see :class:`JobIdentity`); empty when omitted.
        credential: The legacy single token the host granted this job, or ``None``. One that
            names a service is keyed under it in ``credentials``; one that names none is only
            ``ctx.credential`` (and no-argument ``connections.current_credential()``).
        credentials: Tokens keyed by service; copied into a read-only map. Read one with
            ``get_credential(service)``. ``ctx.credential`` is the only token of a single-token
            job, and ``None`` (with a warning) for several. Token values never belong in saved
            parameters or output.

    ``project_root_url`` (a property) is the root the job writes to — see there.

    ``request`` is the run body validated by the plugin's ``request_model`` (an instance of it),
    set by the worker before ``run_job``; ``None`` for a plugin without one.

    """

    def __init__(
        self,
        job_id: str,
        params: dict[str, Any],
        state_dir: Path,
        *,
        sink: Callable[[dict[str, Any]], None],
        cancel_event: threading.Event,
        identity: JobIdentity | None = None,
        credential: SecretToken | None = None,
        credentials: Mapping[str, SecretToken] | None = None,
        async_host_request: Callable[[str, dict[str, Any], float], Awaitable[Any]] | None = None,
        host_request: Callable[[str, dict[str, Any], float], Any] | None = None,
    ) -> None:
        self.job_id = job_id
        self.params = params or {}
        self.state_dir = state_dir
        self.identity = identity if identity is not None else JobIdentity()
        tokens = dict(credentials or {})
        single: SecretToken | None = None
        if credential is not None and not credential.provider:
            # A legacy token that names no service is the job's single credential, never keyed
            # under ``""``: ``credentials`` only ever maps service names, as the service wire does.
            if tokens:
                msg = "A credential without a service cannot accompany service tokens"
                raise ValueError(msg)
            single = credential
        elif credential is not None:
            if credential.provider in tokens and tokens[credential.provider] != credential:
                msg = "Conflicting credentials for one service"
                raise ValueError(msg)
            tokens[credential.provider] = credential
        if any(not service or service != token.provider for service, token in tokens.items()):
            msg = "A job credential does not match its service"
            raise ValueError(msg)
        self.credentials: Mapping[str, SecretToken] = MappingProxyType(tokens)
        if single is None and len(tokens) == 1:
            single = next(iter(tokens.values()))
        self._credential = single
        self._async_host_request = async_host_request
        self._host_request = host_request
        self._sink = sink
        self._cancel = cancel_event
        self._project_root: str | None = None
        # The plugin's own request model instance; its type is the plugin's.
        self.request: Any = None

    @property
    def credential(self) -> SecretToken | None:
        """The job's only token, or ``None`` when it has none or tokens for several services.

        Kept for single-token plugins. A job with tokens for several services has no default, so
        this is ``None`` there and warns (a ``UserWarning``) to use :meth:`get_credential` instead.
        """
        if len(self.credentials) > 1:
            warnings.warn(
                f"ctx.credential is None: this job has tokens for {len(self.credentials)} services "
                f"({', '.join(sorted(self.credentials))}). Use ctx.get_credential(service).",
                stacklevel=2,
            )
        return self._credential

    def get_credential(self, service: str) -> SecretToken | None:
        """Return the job's token for ``service``, or None when none was supplied.

        Args:
            service: The service slug the plugin declares (``huggingface``).

        Returns:
            The token, or ``None`` when the job was not given one for ``service``.
        """
        return self.credentials.get(service)

    # ── plugin-facing API ────────────────────────────────────────────────
    @property
    def project_root_url(self) -> str:
        """The project root this job writes to, without a trailing slash.

        The host resolves it at submit (the person's choice, else the host's configured root) and
        stamps it into the run body as ``project_root_url``; a plugin that creates tables or runs
        passes it as ``root_url`` to the core library. A body from a host that predates the key
        falls back to this worker's own ``tlc`` root, and to ``""`` only when ``tlc`` cannot say.
        """
        raw = self.params.get(PROJECT_ROOT_KEY)
        if isinstance(raw, str) and raw.strip():
            return raw.strip().rstrip("/")
        if self._project_root is None:
            try:
                import tlc

                self._project_root = str(tlc.config.project_root_url).rstrip("/")
            except Exception:
                self._project_root = ""
        return self._project_root

    @property
    def cancelled(self) -> bool:
        """Whether cancellation has been requested (poll this at checkpoints)."""
        return self._cancel.is_set()

    def progress(self, *, percent: float, label: str = "", timing: dict[str, Any] | None = None) -> None:
        """Report progress with an optional label and timing dict.

        Args:
            percent: Completion 0-100. Pass ``-1`` for **indeterminate** — the
                generic panel then shows an activity indicator rather than a filled
                bar (use it when total work is unknown).
            label: Short status line for the generic progress view.
            timing: Optional ``{elapsed_s, eta_s, avg_step_s, step_label}`` dict.

        """
        self._emit({"event": "progress", "percent": percent, "label": label, "timing": timing})

    def metric(self, label: str, value: str | float) -> None:
        """Report a scalar metric as a key/value card."""
        self._emit({"event": "metric", "label": label, "value": value})

    def log(self, message: str) -> None:
        """Emit a log line for the job: its card's latest line; the host keeps the newest, which Details lists."""
        self._emit({"event": "log", "message": message})

    def request_host(self, operation: str, payload: dict[str, Any], timeout: float = 120) -> Any:
        """Request an experimental host service through this job's authenticated channel."""
        if self._host_request is None:
            msg = "This job has no host service channel"
            raise RuntimeError(msg)
        return self._host_request(operation, payload, timeout)

    async def request_host_async(self, operation: str, payload: dict[str, Any], timeout: float = 120) -> Any:
        """Await the same authorized channel without blocking a worker thread."""
        if self._async_host_request is None:
            return await asyncio.to_thread(self.request_host, operation, payload, timeout)
        return await self._async_host_request(operation, payload, timeout)

    def output(self, name: str, value: Any) -> None:
        """Report a small, named JSON result to the job owner.

        The host keeps it on the job record (``outputs``), where pages, the Queue and other
        callers read it; the last value of a name wins. Two names have a meaning every card
        knows: ``summary``, ``{"message": str, "details": {name: value}}``, which the job's
        card shows when it has ended (the guide's "The page lists its plugin's jobs"), and
        ``path``, the file or folder the job wrote (a path or a bucket URL), which the card
        shows with Copy in place of an Open to the project.

        Args:
            name: A letter, then letters, digits or underscores; at most 64 characters.
            value: Any JSON value, at most 64 KiB encoded; a pydantic model (or a list of them) is
                reported as its JSON.

        Raises:
            ValueError: When the name is not such a name, or the value is larger.

        """
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", name):
            msg = "Invalid job output name"
            raise ValueError(msg)
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        elif isinstance(value, list) and value and all(hasattr(item, "model_dump") for item in value):
            value = [item.model_dump(mode="json") for item in value]
        if len(json.dumps(value, allow_nan=False).encode()) > 65536:
            msg = "Job output exceeds 64 KiB"
            raise ValueError(msg)
        self._emit({"event": "output", "name": name, "value": value})

    def result(self, url: str) -> None:
        """Record the job's result link — the thing the Open button opens.

        The host stores it on the generic job record so the Queue & Progress panel
        can render it as an "open result" link; safe to call multiple times (last
        write wins). Pass the one canonical artifact the job produced — a run *or* a
        table URL. Richer per-plugin output still goes through :meth:`emit`.

        A request whose model names its run's field (``RunRequest.run_field``) gives the job its
        title again once the result is a run: ``title()`` with the run's name in that field, also
        when that is the title it started with. The job is then named after the run it made, also
        when the request left the run's name to the trainer.

        Args:
            url: The URL the Open button opens (a run or a table URL).

        """
        self._emit({"event": "result", "run_url": url})
        field = getattr(type(self.request), "run_field", "")
        if not field:
            return
        text = str(url).strip().rstrip("/")
        if not _is_run_url(text):
            return
        from tlc_plugin_sdk.shared.url_utils import name_of

        title = self.request.model_copy(update={field: name_of(text)}).title()
        if title:
            self.output("title", title[:_TITLE_CHARS])

    def fail(self, message: str) -> NoReturn:
        """Fail the job with a clean, user-facing message.

        Raises :class:`JobFailed`, which the worker reports as the terminal
        ``error`` event carrying ``message`` **verbatim** — no exception-type
        prefix, unlike an ordinary exception (reported as ``f"{type}: {exc}"``).
        Use it for validation / precondition failures where the message is meant
        for the user; let ordinary exceptions propagate for genuine faults.

        Args:
            message: The failure message shown on the job's generic error card.

        Raises:
            JobFailed: Always.

        """
        raise JobFailed(message)

    def emit(self, name: str, payload: dict[str, Any] | None = None) -> None:
        """Emit a custom, plugin-defined event for the plugin's OWN rich UI.

        The host relays it verbatim on the plugin's SocketIO namespace; the
        generic Queue & Progress panel ignores it. Use :meth:`progress` /
        :meth:`metric` / :meth:`log` for the generic panel, and this for
        plugin-specific UI (e.g. a training plugin's per-epoch loss curve) — so a
        plugin never opens its own SocketIO connection; the host owns the transport.

        Args:
            name: Event name the plugin's UI listens for.
            payload: JSON-serializable event body.

        Raises:
            ValueError: If ``name`` collides with a host-reserved event
                (``job_update``) used for the generic Queue & Progress channel.

        """
        if name == "job_update":
            msg = "'job_update' is reserved for the generic job channel; choose a different event name"
            raise ValueError(msg)
        self._emit({"event": "custom", "name": name, "payload": payload or {}})

    # ── host/worker-facing internals ─────────────────────────────────────
    def _emit(self, event: dict[str, Any]) -> None:
        event.setdefault("job_id", self.job_id)
        self._sink(event)

    def request_cancel(self) -> None:
        """Request cooperative cancellation (host/worker side)."""
        self._cancel.set()
