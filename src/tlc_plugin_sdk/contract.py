# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The plugin contract — behavior-only base classes for compute-service plugins.

The hierarchy has three tiers:

:class:`HubPlugin`
    The root base. Every plugin that contributes a UI fragment and optional routes
    or a synchronous ``compute()`` endpoint descends from this. A plugin that is
    *only* a sidebar tool (e.g. the config service) subclasses ``HubPlugin``
    directly and declares ``kind = "service"`` in its manifest.

:class:`ComputePlugin` (:class:`HubPlugin`)
    Adds the long-running-job surface: ``run_job`` + ``initialise_runtime``.
    The default for data-curation, training, and inference plugins
    (``kind = "compute"``, or omitted).

:class:`InfrastructurePlugin` (:class:`HubPlugin`)
    The provider contract for remote-node plugins — typed abstract methods for
    ``capabilities`` / ``create_node`` / ``node_state`` / ``delete_node`` and an
    optional ``preflight``, plus opt-in facets.  Lives in :mod:`tlc_plugin_sdk.infrastructure`
    (``kind = "infrastructure"``).

All *metadata* lives in the plugin manifest — a standalone ``plugin.toml`` or a
``[tool.tlc-compute]`` table in ``pyproject.toml`` — the single source of truth.
That includes ``kind``, the plugin's taxonomy: one of ``compute`` (the default),
``infrastructure``, or ``service``. ``kind`` is orthogonal to *placement*
(``[ui] section`` / ``display_mode``, e.g. where a sidebar tool appears) and to the
job-queue *lane* (``[runtime] long_running``); each is set independently. There is
**no metadata on the class** and **no** ``register()`` call at import.
"""

from __future__ import annotations

import inspect
from abc import ABC
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

if TYPE_CHECKING:
    from tlc_plugin_sdk.job_context import JobContext
    from tlc_plugin_sdk.mcp import PluginList
    from tlc_plugin_sdk.request import Checked, RunRequest


class HubPlugin(ABC):
    """Root base class for every compute-service plugin.

    Subclass this directly for a plugin that only needs a UI fragment, optional
    synchronous compute, and/or custom routes — no long-running jobs and no
    infrastructure provider contract.  Examples: a config-service sidebar tool, a
    dashboard widget.  A plugin subclassing ``HubPlugin`` directly declares
    ``kind = "service"`` in its manifest (see the module docstring's taxonomy).

    Attributes:
        id: Unique slug (e.g. ``config-service``).  Hydrated onto the instance
            from the manifest by the host.
        lists: The lists the plugin's routes answer, for the Assistant to query
            (:class:`~tlc_plugin_sdk.mcp.PluginList`).  ``python -m tlc_plugin_sdk.mcp``
            writes them to the document the manifest names as ``[mcp] lists``, which
            the host reads without importing the plugin.  Empty by default.

    """

    id: str
    lists: ClassVar[tuple[PluginList, ...]] = ()

    def get_ui_fragment(self) -> str:
        """Return a self-contained HTML+JS+CSS fragment for the plugin UI.

        The default is the ``ui.html`` beside the module that defines the plugin class, read each time
        it is asked for. Override it to serve a fragment made another way (shared scripts injected,
        a page per configuration).
        """
        return (Path(inspect.getfile(type(self))).parent / "ui.html").read_text(encoding="utf-8")

    # ── Optional behavior (safe defaults) ─────────────────────────────────────

    def compute(self, params: dict[str, Any]) -> dict[str, Any]:
        """Execute the plugin's synchronous ``GET /compute`` computation.

        Override to expose a synchronous compute endpoint; the default returns an
        error dict so a plugin that only serves a UI and/or jobs need not implement
        it.  Long-running work belongs in :meth:`ComputePlugin.run_job`, not here.

        Returns:
            A JSON-serializable dict.  The default is
            ``{"error": f"{id} does not implement compute()"}``.

        """
        plugin_id = getattr(self, "id", "?")
        return {"error": f"{plugin_id} does not implement compute()"}

    def shutdown_runtime(self) -> None:
        """Tear down the plugin's runtime resources.

        Must be safe to call on a plugin that was never initialised.  Default is a
        no-op.
        """

    def get_route_handlers(self) -> list[Any]:
        """Return the plugin's custom routes as relative Litestar route handlers.

        Each handler's path is **relative** to the plugin's mount point
        ``/api/plugins/{plugin_id}/`` (e.g. a ``@get("/models")`` handler serves
        ``GET /api/plugins/{plugin_id}/models``).  The handlers are served by the
        plugin's own Litestar app in its worker, reverse-proxied by the host (see
        ``tlc_plugin_sdk/asgi_app.py``); Litestar runs ``def`` handlers in a threadpool,
        so a synchronous, blocking custom route does not block the event loop.  The
        reserved routes (``/run``, ``/health``, ``/ui``, ``/compute``, ``/busy``,
        ``/reclaim``, ``/jobs/*`` including ``/jobs/cancel-all``, and the host admin routes
        ``/provision`` ``/reload`` ``/venv`` ``/worker/stop``) are host-owned — a plugin must
        not define them; a handler on one of them is not mounted (logged as an error).
        Empty by default.
        """
        return []


class ComputePlugin(HubPlugin):
    """Base class for plugins that run long-running jobs (training, inference, import/export).

    Adds ``run_job`` and ``initialise_runtime`` to the :class:`HubPlugin` surface.
    This is the default plugin kind (``kind = "compute"`` or omitted in the manifest).

    Job listing, busy checks, and cancellation deliberately do NOT live on the
    plugin: the host owns every job's lifecycle (it started the job via run_job),
    so it lists, gates, and cancels.  A plugin only implements run_job.

    Attributes:
        request_model: What a job runs with, as one :class:`~tlc_plugin_sdk.request.RunRequest`
            model, or ``None``. With one, the SDK validates every run body before ``run_job``
            (``ctx.request`` is the result; a body it refuses is the job's error, word for word),
            serves ``POST /check``, reports the job's ``title`` and ``request`` outputs, and
            writes the plugin's MCP tool from it (``python -m tlc_plugin_sdk.mcp``).
    """

    request_model: ClassVar[type[RunRequest] | None] = None

    def check(self, request: Any) -> dict[str, Any] | Checked:
        """Check a valid request against the data before anything runs; return what the page shows.

        Called with an instance of :attr:`request_model` by ``POST /check`` (the page, as the person
        types; the host, before an approval and before a run is queued) and again by the worker
        before ``run_job``. Keep it quick: it reads what the decision needs (a table's row count, a
        column), not the data. Refuse with ``raise RequestProblems.one("sentence", field)``. The
        default finds nothing to say.

        Returns:
            JSON facts a person reads, on the page and on an approval's card (Split: the rows each
            part gets); or a :class:`~tlc_plugin_sdk.request.Checked` that adds what only the page
            draws (Export: every column with its type).

        """
        return {}

    def initialise_runtime(self) -> None:
        """Initialise the plugin's runtime resources (runners, stores, models).

        Called in the serving worker and in each isolated job process. Default is a no-op.
        """

    def prepare_job(self, ctx: JobContext) -> None:
        """Hand off transient worker-local inputs before an isolated job starts.

        Optional, fast, in-memory preparation on the serving worker. Add picklable
        input values to ``ctx.params``; they travel over private local IPC, never
        back through the host or a durable queue. The fresh job process calls
        ``run_job`` as usual. Do not perform the workload or change global aliases
        here. The default is a no-op; most plugins need no override.
        """

    def run_job(self, ctx: JobContext) -> None:
        """Run a long-running job against a host-provided context.

        The plugin reports progress/metrics and polls cancellation via ``ctx``;
        the code runs in the plugin's worker and only ever touches ``ctx``.

        Raises:
            NotImplementedError: The default — a plugin that streams jobs must
                override this.

        """
        plugin_id = getattr(self, "id", "?")
        msg = f"Plugin '{plugin_id}' does not implement run_job()"
        raise NotImplementedError(msg)
