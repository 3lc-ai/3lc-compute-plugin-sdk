# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Build a plugin's HTTP surface as a Litestar ASGI app.

This is the single route-authoring pattern: a plugin exposes its custom routes as
relative Litestar route handlers via :meth:`HubPlugin.get_route_handlers`, and
the worker (``tlc_plugin_sdk.worker``) serves the app with uvicorn on a Unix socket
(or TCP, for a remote worker); the host reverse-proxies to it.

Because the worker runs a real Litestar app, a plugin's routes get a real router,
request validation, multipart, and binary/streaming responses. Litestar runs
``def`` handlers in a threadpool, so a synchronous, CPU-bound custom route (e.g.
preview inference) does not block the event loop.

The app also mounts the host-reserved generic routes (``/health``, ``/ui``,
``/compute``) so the worker can answer them over the socket.

Litestar is a base dependency of this SDK, but it is imported **here**, not in
the import-light :mod:`tlc_plugin_sdk` package surface — so
``import tlc_plugin_sdk`` stays cheap.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, cast

from litestar import Litestar, Request, get, post

from tlc_plugin_sdk.shared.catalog_table import CATALOG_MARKER, CATALOG_TABLE_JS
from tlc_plugin_sdk.shared.data_source_ui import DATA_SOURCE_MARKER, data_source_ui_script
from tlc_plugin_sdk.shared.job_tracker import JOB_TRACKER_JS
from tlc_plugin_sdk.shared.node_pickers import NODE_PICKERS_JS, NODE_PICKERS_MARKER
from tlc_plugin_sdk.shared.ui_inject import inject_scripts

if TYPE_CHECKING:
    from litestar.handlers import BaseRouteHandler

    from tlc_plugin_sdk.contract import ComputePlugin, HubPlugin
    from tlc_plugin_sdk.request import RunRequest


logger = logging.getLogger(__name__)


def _generic_handlers(plugin: HubPlugin, *, isolated_jobs: bool = False) -> list[BaseRouteHandler]:
    """The host-reserved generic routes, bound to ``plugin`` (served by the worker)."""
    request_model = _request_model(plugin)
    checks = request_model is not None
    # The run's model, for the page: the runtime gives its fields their defaults and ranges from it.
    model = request_schema_block(request_model) if request_model is not None else ""

    @get("/health", sync_to_thread=False)
    def health() -> dict[str, Any]:
        # ``sdk_version`` is the worker half of a handshake: a venv worker imports its
        # *own* install of this SDK, so the host cannot know which contract is live inside
        # the venv unless the worker says so. The host compares it against its own on
        # MAJOR.MINOR and flags skew on the plugin card. Additive wire capabilities are
        # advertised separately so a staged rollout never sends secrets to an older worker.
        from tlc_plugin_sdk import SDK_CONTRACT_VERSION

        return {
            "ok": True,
            "plugin": getattr(plugin, "id", "?"),
            "sdk_version": SDK_CONTRACT_VERSION,
            "capabilities": ["job_credentials_by_service", "job_status_recovery"]
            + (["isolated_job_processes"] if isolated_jobs else [])
            # The host asks POST /check before it queues a run.
            + (["request_check"] if checks else []),
        }

    # def + sync_to_thread: get_ui_fragment()/compute() are synchronous and may do
    # blocking work, so Litestar runs them in a threadpool, off the event loop.
    @get("/ui", media_type="text/html", sync_to_thread=True)
    def ui() -> str:
        # Auto-inject the PluginJobs client so every fragment can drive the generic job
        # channel without a manual inject_scripts() call. The client is idempotent
        # (``if (window.PluginJobs) return;``), so a plugin that still injects it by hand
        # is harmless. A fragment with no inline <script> has nothing to drive PluginJobs
        # from — inject_scripts() raises there, so serve it unchanged.
        raw = plugin.get_ui_fragment()
        # The catalogue table rides along only for fragments that use it (a container with the
        # ``tlc-catalog`` class): most plugins never list provider offerings.
        # The size and location pickers of a provider's create page (``tlc-node-pickers``) draw
        # their sizes with that table.
        scripts = [JOB_TRACKER_JS]
        if CATALOG_MARKER in raw or NODE_PICKERS_MARKER in raw:
            scripts.append(CATALOG_TABLE_JS)
        if NODE_PICKERS_MARKER in raw:
            scripts.append(NODE_PICKERS_JS)
        # The chooser around an input marked ``data-source``, unless the plugin added its script itself.
        if DATA_SOURCE_MARKER in raw and "function _tlcDataSourceHtml" not in raw:
            scripts.append(data_source_ui_script())
        try:
            return model + inject_scripts(raw, *scripts)
        except ValueError:
            return model + raw

    @get("/compute", sync_to_thread=True)
    def compute(request: Request[Any, Any, Any]) -> dict[str, Any]:
        params: dict[str, Any] = dict(request.query_params)
        return plugin.compute(params)

    handlers: list[BaseRouteHandler] = [health, ui, compute]
    if request_model is not None:
        handlers.append(_check_handler(cast("ComputePlugin", plugin), request_model))
    return handlers


def _request_model(plugin: HubPlugin) -> type[RunRequest] | None:
    """The plugin's request model; None for a plugin without one (and for one that runs no jobs)."""
    from tlc_plugin_sdk.contract import ComputePlugin

    return plugin.request_model if isinstance(plugin, ComputePlugin) else None


def request_schema_block(model: type[RunRequest]) -> str:
    """The request model's JSON Schema as a page carries it: a data block the browser runtime reads and removes.

    The runtime gives each of the page's fields named as a property its ``default``, ``minimum``/``maximum`` and
    ``minLength``/``maxLength``, where the markup sets none, before the page's scripts run.

    Args:
        model: The plugin's ``request_model``.

    Returns:
        A ``<script type="application/json">`` element.

    """
    # No "<" in the block, so no text of the model's (a description) can end it or open a comment in it.
    text = json.dumps(model.model_json_schema(), ensure_ascii=False).replace("<", "\\u003c")
    return f'<script type="application/json" data-tlc-request-schema>{text}</script>'


def _check_handler(plugin: ComputePlugin, model: type[RunRequest]) -> BaseRouteHandler:
    """``POST /check``: the run body through the plugin's request model, then its ``check()``.

    Answers 200 either way, ``{"ok": true, "title": "...", "facts": {...}, "page": {...}}`` (the
    title the job will have) or ``{"ok": false, "problems": [{"field", "message"}], "facts": {...},
    "page": {...}}`` (what the check found on the way to refusing, often nothing): a refused request
    is an answer, not a failure of the route. ``facts`` are for people, ``page`` for the page only
    (:class:`~tlc_plugin_sdk.request.Checked`). The page calls it as the person types, the host before
    an approval (whose card shows the title and the facts) and before it queues a run.
    """
    from tlc_plugin_sdk.job_context import _TITLE_CHARS
    from tlc_plugin_sdk.request import Checked, RequestProblems, validate_request

    @post("/check", status_code=200, sync_to_thread=True)
    def check(data: dict[str, Any]) -> dict[str, Any]:
        try:
            request = validate_request(model, data)
        except RequestProblems as problems:
            return {"ok": False, "problems": problems.problems, "facts": problems.facts, "page": problems.page}
        # The check runs without a start-only field; an empty one refuses the form beside what the check found.
        missing = request.start_problems()
        try:
            found = plugin.check(request)
        except RequestProblems as problems:
            named = {problem["field"] for problem in problems.problems}
            more = [problem for problem in missing if problem["field"] not in named]
            return {"ok": False, "problems": problems.problems + more, "facts": problems.facts, "page": problems.page}
        if not isinstance(found, Checked):
            found = Checked(facts=found or {})
        if missing:
            return {"ok": False, "problems": missing, "facts": dict(found.facts), "page": dict(found.page)}
        title = request.title()[:_TITLE_CHARS]
        return {"ok": True, "title": title, "facts": dict(found.facts), "page": dict(found.page)}

    return check


def _bearer_guard(token: str) -> Any:
    """An ASGI middleware factory rejecting requests without ``Authorization: Bearer <token>``.

    Installed only when a token is configured — a worker on a Unix socket runs with no
    token and never pays for this. Guards every HTTP route, ``/health`` included, and every
    websocket a plugin declares (closed with code 1008 before accept). Callers that own the
    token (the controller's supervisor, the node-agent) send it on probes too.

    Litestar applies app middleware per matched route, so an unknown path still answers 404
    and a wrong method 405 without the token: the guard protects content, not the route
    table. ``lifespan`` scopes pass through.
    """
    import hmac

    expected = f"Bearer {token}".encode()

    def factory(app: Any) -> Any:
        async def guard(scope: Any, receive: Any, send: Any) -> None:
            kind = scope["type"]
            if kind not in ("http", "websocket"):
                await app(scope, receive, send)
                return
            auth = b""
            for name, value in scope.get("headers", []):
                if name == b"authorization":
                    auth = value
                    break
            # Constant-time compare: a timing oracle on the token would defeat it.
            if hmac.compare_digest(auth, expected):
                await app(scope, receive, send)
                return
            if kind == "websocket":
                # 1008 = policy violation; closing before accept makes the handshake fail.
                await send({"type": "websocket.close", "code": 1008})
                return
            body = b'{"detail":"unauthorized"}'
            await send({
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            })
            await send({"type": "http.response.body", "body": body})

        return guard

    return factory


def build_plugin_app(
    plugin: HubPlugin,
    *,
    extra_handlers: list[BaseRouteHandler] | None = None,
    debug: bool = False,
    token: str | None = None,
    isolated_jobs: bool = False,
) -> Litestar:
    """Build the Litestar app serving ``plugin``'s HTTP surface.

    Args:
        plugin: The plugin instance whose behavior the routes invoke.
        extra_handlers: The worker's job-channel handlers (the ``/jobs/{id}/run``
            stream, ``/jobs/{id}/cancel``, and ``/reclaim``).
        debug: Litestar debug flag.
        token: When set, every request must carry ``Authorization: Bearer <token>``
            (401 otherwise). Set for TCP workers on remote nodes; ``None`` (the
            default) leaves local/UDS behavior untouched — no middleware installed.

    Returns:
        A Litestar app mounting, in trie-priority order: the plugin's own relative
        route handlers (most specific), the generic reserved routes, and any
        ``extra_handlers``.

    """
    handlers: list[Any] = [
        *_without_reserved(plugin.get_route_handlers(), plugin),
        *_generic_handlers(plugin, isolated_jobs=isolated_jobs),
        *(extra_handlers or []),
    ]
    from tlc_plugin_sdk.caller import caller_middleware
    from tlc_plugin_sdk.connections import connection_middleware, credential_middleware

    # Outermost first: an unauthenticated request is refused before any Connection is resolved
    # or any granted credential is bound.
    middleware: list[Any] = [
        *([_bearer_guard(token)] if token else []),
        connection_middleware,
        credential_middleware,
        caller_middleware,
    ]
    # No generated OpenAPI/Swagger routes: a worker is an internal endpoint, and on a node the
    # schema would describe the job channel to anyone who reached the port.
    return Litestar(route_handlers=handlers, debug=debug, middleware=middleware, openapi_config=None)


# Paths the host and the worker own. A plugin handler on one of them would shadow the
# worker's (``/busy`` shadowed = a node-agent's self-destruct guard answers whatever the
# plugin says). Plugins mount first for trie priority, so collisions are removed here.
RESERVED_WORKER_PATHS: frozenset[str] = frozenset({"/health", "/ui", "/compute", "/busy", "/reclaim"})
RESERVED_WORKER_PREFIXES: tuple[str, ...] = ("/jobs",)
# The worker's own for a plugin with a request model, which the host asks before a run; any other plugin's to have.
CHECK_PATH = "/check"


def _without_reserved(handlers: list[Any], plugin: HubPlugin) -> list[Any]:
    reserved = RESERVED_WORKER_PATHS | ({CHECK_PATH} if _request_model(plugin) is not None else set())
    kept: list[Any] = []
    for handler in handlers:
        paths = {"/" + str(p).strip("/") for p in (getattr(handler, "paths", None) or ())}
        clash = [
            p for p in paths if p in reserved or any(p == r or p.startswith(r + "/") for r in RESERVED_WORKER_PREFIXES)
        ]
        if clash:
            logger.error(
                "Plugin %s declares reserved route(s) %s; the handler is not mounted (host-owned paths: %s, %s/*)",
                getattr(plugin, "id", "?"),
                ", ".join(sorted(clash)),
                ", ".join(sorted(reserved)),
                ", ".join(RESERVED_WORKER_PREFIXES),
            )
            continue
        kept.append(handler)
    return kept
