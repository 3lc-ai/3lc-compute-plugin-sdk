# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Out-of-process plugin worker — the plugin's Litestar app served on a Unix socket.

Run by the host's worker supervisor inside the plugin's own venv::

    python -m tlc_plugin_sdk.worker --entry pkg:PluginClass --socket /run/.../id.sock

The bind transport is selectable: ``--socket`` (Unix domain socket, the default the
supervisor uses) or ``--host``/``--port`` (TCP, e.g. ``--host 127.0.0.1 --port 9100``)
for a worker reachable over the network. Exactly one of the two must be given.

The worker serves the plugin's Litestar app
(``tlc_plugin_sdk.asgi_app.build_plugin_app``): the plugin's own route handlers
plus the generic reserved routes (``/health``, ``/ui``, ``/compute``). On top of that
it adds the job channel the host supervisor drives:

- ``POST /jobs/{job_id}/run``      → runs ``run_job(ctx)`` in an isolated process when requested; the response
                                     **streams NDJSON events** (progress/metric/log)
                                     ending in a terminal ``done``/``error`` event.
- ``POST /jobs/{job_id}/cancel``   → cooperative cancel (sets ``ctx.cancelled``), escalated
                                     after a grace period (see :func:`_escalate_cancel`).
- ``POST /jobs/cancel-all``        → cancel every job still running here (the host asks
                                     after a restart it could not re-attach to).
- ``GET /busy``                    → ``{"active_jobs": n}`` for a node-agent's self-destruct guard.
- ``POST /reclaim``                → release cached GPU memory now (see
                                     :func:`release_gpu_memory`).

Job ids come from the host and are used as a directory name under the state root, so
they must match ``[A-Za-z0-9_-]{1,64}``; a run for an id that is still live answers 409.

GPU memory is reclaimed automatically after every job, before the terminal event is
emitted. ``/reclaim`` exists because only the host can see *across* workers: this
process cannot know that another plugin's worker needs the card. The host decides
when; the worker is the only side that can act, because a CUDA allocator is
per-process and the supervisor's only in-process lever is killing the worker.

Because the worker runs a real Litestar app, a plugin's custom routes get a real
router, validation, multipart, and binary/streaming behavior —
and Litestar runs synchronous ``def`` handlers in a threadpool, so CPU-bound routes
don't block the worker's event loop. Litestar + uvicorn are base dependencies of
this SDK; they are imported here, not by the import-light :mod:`tlc_plugin_sdk`
package surface.
"""

from __future__ import annotations

import argparse
import contextlib
import gc
import json
import logging
import multiprocessing
import os
import queue
import re
import signal
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable, Generator
from multiprocessing.connection import wait as wait_connections
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import anyio
from litestar import Request, Response, get, post
from litestar.exceptions import HTTPException
from litestar.response import Stream

from tlc_plugin_sdk.connections import (
    CREDENTIAL_KEY,
    CREDENTIALS_KEY,
    SecretToken,
    bound_credential,
    bound_credentials,
)
from tlc_plugin_sdk.job_context import _TITLE_CHARS, IDENTITY_KEY, JobContext, JobFailed, JobIdentity

if TYPE_CHECKING:
    from multiprocessing.connection import Connection
    from multiprocessing.process import BaseProcess

    from litestar.handlers import BaseRouteHandler

    from tlc_plugin_sdk.contract import ComputePlugin

logger = logging.getLogger(__name__)

# Terminal event names that end a streamed /run response.
_TERMINAL = ("done", "error")


def release_gpu_memory() -> bool:
    """Return this process's cached-but-unused GPU memory to the driver.

    PyTorch's caching allocator keeps freed blocks for reuse instead of handing them
    back, so a finished job's peak allocation stays charged to this process until it
    exits. A worker is long-lived and serves many jobs, so without this a completed
    job keeps pinning VRAM that nothing is using, and the next GPU job — here or in
    another plugin's worker — can fail to allocate against it. A job that died of
    ``OutOfMemoryError`` is the worst case: it has the largest cache to release, and
    the natural response to that error is an immediate retry.

    ``torch`` is deliberately **not** imported. It is not an SDK dependency (only an ML
    plugin's own venv brings it), and a worker whose plugin never loaded it has nothing
    to reclaim; the module is used only if the plugin already put it in
    :data:`sys.modules`. This keeps the SDK's import-light invariant intact.

    Safe to call at any time, including while a job runs: releasing cached blocks never
    touches memory that is still referenced.

    Returns:
        True if a CUDA cache was released; False if this worker has no loaded ``torch``,
        no usable CUDA device, or the release failed.

    """
    torch = sys.modules.get("torch")
    if torch is None:
        return False
    try:
        if not torch.cuda.is_available():
            return False
        # Collect first: tensors trapped in reference cycles are not freed until the
        # collector runs, and empty_cache() cannot reclaim a block still referenced.
        gc.collect()
        torch.cuda.empty_cache()
    except Exception:
        # Reclaim is an optimisation, and this runs on the path that reports a job's
        # outcome — a failure here must never turn a completed job into a failed one.
        logger.debug("GPU memory release failed", exc_info=True)
        return False
    return True


_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# The most of an exception's message a failed job's log line carries; the Compute Service cuts a log line at 500.
CAUSE_LINE_CHARS = 300


class JobAlreadyRunning(RuntimeError):
    """A ``/jobs/{id}/run`` arrived for an id whose job is still live here."""


class _Worker:
    """Holds the single plugin instance and its in-flight jobs."""

    def __init__(self, plugin: ComputePlugin, plugin_id: str, state_root: Path, *, entry: str | None = None) -> None:
        self.plugin = plugin
        self.entry = entry
        self.plugin_id = plugin_id
        self.state_root = state_root
        self._jobs: dict[str, _Job] = {}
        self._completed: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def start_job(self, job_id: str, params: dict[str, Any]) -> _Job:
        if not _JOB_ID_RE.match(job_id):
            # The id names a directory under the state root; anything else (``..``, a slash, a
            # 4 KB string) must not reach the filesystem.
            msg = f"job id must match {_JOB_ID_RE.pattern}, got {job_id!r}"
            raise ValueError(msg)
        require_isolation = params.pop("_require_job_isolation", False)
        if require_isolation and self.entry is None:
            msg = "This worker cannot isolate concurrent jobs; update its SDK."
            raise ValueError(msg)
        state_dir = self.state_root / job_id
        job = (
            _ProcessJob(job_id, params, state_dir, self.plugin, self.entry, self.plugin_id, on_end=self.finish_job)
            if require_isolation and self.entry is not None
            else _Job(job_id, params, state_dir, self.plugin, on_end=self.finish_job)
        )
        with self._lock:
            live = self._jobs.get(job_id)
            if live is not None and live.is_alive():
                # Overwriting would leave the earlier thread running but uncancellable and
                # uncounted by /busy (the node could be terminated under it).
                msg = f"job {job_id!r} is still running on this worker"
                raise JobAlreadyRunning(msg)
            self._jobs[job_id] = job
        try:
            state_dir.mkdir(parents=True, exist_ok=True)
            job.start()
        except BaseException:
            with self._lock:
                self._jobs.pop(job_id, None)
            raise
        return job

    def live_jobs(self) -> list[_Job]:
        """The jobs whose threads are still running."""
        with self._lock:
            return [j for j in self._jobs.values() if j.is_alive()]

    def active_jobs(self) -> int:
        """How many jobs are currently in flight (running threads)."""
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.is_alive())

    def finish_job(self, job_id: str) -> None:
        """Drop a job whose thread has ended. A job whose host stream went away but whose thread still
        runs STAYS registered — otherwise a later cancel answers 404 while the GPU keeps working
        (found live 2026-09-04: a training kept going for 40 minutes after every cancel said "unknown")."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None and not job.is_alive():
                self._completed[job_id] = job.snapshot()
                while len(self._completed) > 64:
                    self._completed.pop(next(iter(self._completed)))
                self._jobs.pop(job_id, None)

    def cancel_job(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            return False
        job.ctx.request_cancel()
        _escalate_cancel(job, self)
        return True

    def job_status(self, job_id: str) -> dict[str, Any] | None:
        """Read a live job or its saved outcome without starting or cancelling work."""
        if not _JOB_ID_RE.fullmatch(job_id):
            return None
        with self._lock:
            job = self._jobs.get(job_id)
            completed = self._completed.get(job_id)
        if job is not None:
            return job.snapshot()
        if completed is not None:
            return completed
        path = self.state_root / job_id / "worker-status.json"
        try:
            saved: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(saved, dict) or saved.get("job_id") != job_id:
            return None
        if saved.get("state") == "running":
            # A different worker process cannot resume a training thread. In particular,
            # an OOM must never turn into a permanently running record after respawn.
            saved["state"] = "failed"
            saved["events"] = [
                {
                    "event": "error",
                    "job_id": job_id,
                    "message": "The worker exited before saving this job's outcome (possible crash or out of memory).",
                }
            ]
        return saved

    def cancel_all(self) -> list[str]:
        """Cancel every job still running here (for an explicit stop or node teardown)."""
        jobs = self.live_jobs()
        for job in jobs:
            job.ctx.request_cancel()
            _escalate_cancel(job, self)
        return [j.job_id for j in jobs]


def _cause(failure: JobFailed) -> BaseException | None:
    """The exception a plugin worded its failure from: the one it was handling when it failed the job, if any."""
    if failure.__cause__ is not None:
        cause: BaseException | None = failure.__cause__
    elif failure.__suppress_context__:
        return None
    else:
        cause = failure.__context__
    return None if isinstance(cause, JobFailed) else cause


def _cause_line(exc: BaseException) -> str:
    """``Type: its message`` on one line and cut to ``CAUSE_LINE_CHARS``, or the type alone.

    The whole start of the message, not its first line: torch's ``load_state_dict`` and pydantic put a heading
    ending in a colon on the first line and the cause on the next.
    """
    message = " ".join(str(exc).split())
    if len(message) > CAUSE_LINE_CHARS:
        message = message[: CAUSE_LINE_CHARS - 1].rstrip() + "…"
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def _cancel_grace_seconds() -> float:
    """How long a cooperative cancel may take before the worker ends itself: ``TLC_WORKER_CANCEL_GRACE_S``.

    A training loop that never looks at ``ctx.cancelled`` would otherwise run to the end on a GPU nobody
    is watching. After the grace the worker exits hard (status 3); the supervisor or node-agent spawns
    a fresh one on the next job. Non-positive disables the escalation.
    """
    raw = os.environ.get("TLC_WORKER_CANCEL_GRACE_S", "").strip()
    try:
        value = float(raw) if raw else 60.0
    except ValueError:
        logger.warning("Ignoring invalid TLC_WORKER_CANCEL_GRACE_S=%r", raw)
        value = 60.0
    return value


def _escalate_cancel(job: _Job, worker: _Worker) -> None:
    """Give the job's own code a grace period to honour the cancel; then end the process.

    The process exits (status 3) only when the stubborn job is the last live one: a worker may
    host another job or an in-flight custom route, and ending those without a terminal event
    would trade one orphan for several. When other jobs are live the stubborn thread is left
    running and reported; it is still counted by ``/busy`` and ends with the process.
    One watchdog per job: repeated cancels do not stack clocks.
    """
    if isinstance(job, _ProcessJob):
        return  # its monitor owns cancellation and kills only this job's process group
    grace = _cancel_grace_seconds()
    if grace <= 0 or not job.mark_escalated():
        return

    def watch() -> None:
        if job.wait(grace):
            return
        others = [j.job_id for j in worker.live_jobs() if j.job_id != job.job_id]
        if others:
            logger.error(
                "Job %s ignored its cancel for %.0fs; the worker keeps running because jobs %s are live "
                "here. The thread ends with the process.",
                job.job_id,
                grace,
                ", ".join(others),
            )
            return
        logger.error(
            "Job %s ignored its cancel for %.0fs; the worker exits so the GPU is released (a new worker is "
            "spawned for the next job)",
            job.job_id,
            grace,
        )
        logging.shutdown()
        os._exit(3)

    threading.Thread(target=watch, name=f"cancel-watch-{job.job_id}", daemon=True).start()


class _Job:
    """A single ``run_job`` invocation on a background thread, with an event queue."""

    def __init__(
        self,
        job_id: str,
        params: dict[str, Any],
        state_dir: Path,
        plugin: ComputePlugin,
        on_end: Callable[[str], None] | None = None,
        event_sink: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.job_id = job_id
        self._on_end = on_end
        self._event_sink = event_sink
        self._sink_lock = threading.Lock()
        self._ended = threading.Event()
        self._escalate_lock = threading.Lock()
        self._escalated = False
        self._abandoned = threading.Event()
        self._snapshot_lock = threading.Lock()
        self._latest: dict[str, dict[str, Any]] = {}
        self._revision = 0
        self._status_path = state_dir / "worker-status.json"
        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        from tlc_plugin_sdk.host_requests import MAX_PENDING, HostRequests, model_concurrency

        self._cancel = cancel_event if cancel_event is not None else threading.Event()
        self.host_requests = HostRequests(self._put_event, self._cancel, model_concurrency(params) or MAX_PENDING)
        # Host-owned keys: popped here so a plugin's ``ctx.params`` never carries them (a plugin
        # that persists its params must not persist who ran them, nor the token it was granted).
        identity = JobIdentity.from_wire(params.pop(IDENTITY_KEY, None))
        credential = SecretToken.from_wire(params.pop(CREDENTIAL_KEY, None))
        # ``null`` is the same as an absent key (no service tokens); anything else must be a map.
        raw_credentials = params.pop(CREDENTIALS_KEY, None)
        credentials: dict[str, SecretToken] = {}
        if raw_credentials is not None:
            if not isinstance(raw_credentials, dict):
                msg = "Job credentials must be a service map"
                raise ValueError(msg)
            for service, raw_token in raw_credentials.items():
                token = SecretToken.from_wire(raw_token)
                if (
                    not isinstance(service, str)
                    or not service
                    or token is None
                    or token.provider != service
                    or not token.connection_id
                ):
                    msg = "Invalid job credential for a service"
                    raise ValueError(msg)
                credentials[service] = token
        self.ctx = JobContext(
            job_id,
            params,
            state_dir,
            sink=self._put_event,
            cancel_event=self._cancel,
            identity=identity,
            credential=credential,
            credentials=credentials,
            host_request=self.host_requests.call,
            async_host_request=self.host_requests.call_async,
        )
        self._plugin = plugin
        self._thread = threading.Thread(target=self._run, name=f"job-{job_id}", daemon=True)

    def start(self) -> None:
        try:
            self._save_snapshot()
        except OSError:
            # Without the running marker only crash detection after a restart is lost; the job must still run.
            logger.exception("Could not save the initial status of job %s", self.job_id)
        self._thread.start()

    def snapshot(self) -> dict[str, Any]:
        """Bounded current progress and final outcome; never includes input credentials."""
        with self._snapshot_lock:
            events = list(self._latest.values())
            terminal = next((e for e in events if e.get("event") in _TERMINAL), None)
            state = (
                "running"
                if terminal is None
                else ("failed" if terminal["event"] == "error" else terminal.get("status", "completed"))
            )
            snapshot = {"job_id": self.job_id, "state": state, "revision": self._revision, "events": events}
        # Mask before serializing so quoted/backslash-containing secrets are covered too.
        tokens = list(self.ctx.credentials.values())
        if not tokens and self.ctx.credential is not None:
            tokens.append(self.ctx.credential)
        secrets = sorted((token.secret for token in tokens if token.secret), key=len, reverse=True)

        def mask(value: Any) -> Any:
            if isinstance(value, str):
                for secret in secrets:
                    value = value.replace(secret, "***")
            elif isinstance(value, dict):
                return {mask(k): mask(v) for k, v in value.items()}
            elif isinstance(value, list):
                return [mask(v) for v in value]
            return value

        return cast("dict[str, Any]", mask(snapshot))

    def _save_snapshot(self) -> None:
        payload = json.dumps(self.snapshot())
        temporary = self._status_path.with_suffix(".tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.chmod(0o600)
        temporary.replace(self._status_path)

    def is_alive(self) -> bool:
        # An Event rather than Thread.is_alive(): the registry callback runs on the job's own
        # thread, right after the terminal event, when the thread is still technically alive.
        return not self._ended.is_set()

    def wait(self, timeout: float) -> bool:
        """True when the job ended within ``timeout`` seconds."""
        return self._ended.wait(timeout)

    def mark_escalated(self) -> bool:
        """Claim the single cancel watchdog for this job; False when one already runs."""
        with self._escalate_lock:
            if self._escalated:
                return False
            self._escalated = True
            return True

    def abandon(self) -> None:
        """The host's stream is gone: stop buffering events nobody will read.

        Without this a lost-stream training emitting per-step progress accumulates every event
        in memory for the rest of the run. The thread keeps running and stays registered.
        """
        self._abandoned.set()
        # Drain what was queued for the consumer that left.
        try:
            while True:
                self.events.get_nowait()
        except queue.Empty:
            pass

    def answer_host(self, request_id: str, data: dict[str, Any]) -> bool:
        return self.host_requests.answer(request_id, data)

    def _put_event(self, event: dict[str, Any]) -> None:
        if self._event_sink is not None:
            with self._sink_lock:
                self._event_sink(event)
            return
        kind = event.get("event")
        if kind in {"progress", "log", "metric", "output", "result", "done", "error"}:
            suffix = {"metric": "label", "output": "name"}.get(str(kind))
            key = str(kind) + (":" + str(event.get(suffix, "")) if suffix else "")
            with self._snapshot_lock:
                # Keep the last value of each metric, not an unbounded stream of batches.
                if kind not in {"metric", "output"} or key in self._latest or len(self._latest) < 250:
                    self._latest.pop(key, None)
                    self._latest[key] = dict(event)
                self._revision += 1
            if kind in _TERMINAL:
                try:
                    self._save_snapshot()
                except (OSError, ValueError, TypeError):
                    # A full disk must not hide the terminal event or leave /busy stuck.
                    # The worker also retains a bounded set of completed snapshots in memory.
                    logger.exception("Could not save the outcome of job %s", self.job_id)
        if self._abandoned.is_set():
            return
        self.events.put(event)

    def _run(self) -> None:
        try:
            # The job's own thread, so current_credential() is this job's alone (the SDK sets no
            # environment variable: other jobs and requests in this worker must not see it).
            # A legacy token that names no service is the job's single credential only: it is
            # bound for no-argument ``current_credential()`` and never keyed in the service map.
            unkeyed = None if self.ctx.credentials else self.ctx.credential
            with _alias_overrides(self.ctx), bound_credentials(self.ctx.credentials), bound_credential(unkeyed):
                _take_request(self._plugin, self.ctx)
                self._plugin.run_job(self.ctx)
            status = "cancelled" if self.ctx.cancelled else "completed"
            terminal: dict[str, Any] = {"event": "done", "status": status, "job_id": self.job_id}
        except Exception as exc:
            if self.ctx.cancelled:
                # A stopped job was stopped, however it ended: its host requests are refused once it is cancelled,
                # so one waiting on the host when the stop came ends by raising.
                logger.info("run_job for job %s ended after it was stopped: %s", self.job_id, exc, exc_info=True)
                terminal = {"event": "done", "status": "cancelled", "job_id": self.job_id}
            elif isinstance(exc, JobFailed):  # a clean, user-facing failure (ctx.fail / raise JobFailed)
                cause = _cause(exc)
                logger.info("run_job for job %s failed: %s", self.job_id, exc, exc_info=cause is not None)
                if cause is not None:
                    # A sentence worded from an exception may only say to try again; the exception's message,
                    # among the job's log lines, is what the person can act on, also when the log is not theirs.
                    self.ctx.log(_cause_line(cause))
                terminal = {"event": "error", "message": str(exc), "job_id": self.job_id}
            else:  # any other exception: surfaced with its type prefix
                logger.exception("run_job failed for job %s", self.job_id)
                terminal = {"event": "error", "message": f"{type(exc).__name__}: {exc}", "job_id": self.job_id}
        # Reclaim *before* announcing the terminal state, not after: the host may dispatch
        # the next GPU job the moment it sees this event, and it would then be racing this
        # job's still-cached allocation. Runs for the error path too — see
        # release_gpu_memory() on why a failed job is the case that matters most.
        release_gpu_memory()
        self._put_event(terminal)
        self._ended.set()
        if self._on_end is not None:
            self._on_end(self.job_id)


def _take_request(plugin: ComputePlugin, ctx: JobContext) -> None:
    """Validate and check the run body with the plugin's request model, and report what the job runs with.

    A body the model or the plugin's check refuses fails the job with the problems' sentences. The
    ``title`` output names the job; the ``request`` output is what it runs with, the model's JSON
    (never the raw body, which may carry signed URLs).
    """
    model = getattr(type(plugin), "request_model", None)
    if model is None:
        return
    from tlc_plugin_sdk.request import validate_request

    request = validate_request(model, ctx.params, to_start=True)
    plugin.check(request)
    ctx.request = request
    title = request.title()
    if title:
        ctx.output("title", title[:_TITLE_CHARS])
    try:
        ctx.output("request", request)
    except ValueError:
        logger.info("The request of job %s is too large to report", ctx.job_id)


def _kill_job_process(process: BaseProcess) -> None:
    """End one job and its data-loader children, leaving sibling jobs alive."""
    if process.pid is None:
        return
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
            return
        except ProcessLookupError:
            pass  # it may not have established its session yet
        except PermissionError:
            # Darwin reports EPERM for a group containing only the unreaped zombie.
            # A live child must never be mistaken for this case or lose its lease.
            if sys.platform != "darwin" or not wait_connections([process.sentinel], timeout=0):
                raise
    if process.is_alive():
        process.kill()


def _run_job_process(entry: str, plugin_id: str, job_id: str, state_dir: str, channel: Connection) -> None:
    """Spawn entry point: credentials arrive over private IPC, never argv or files."""
    if os.name == "posix":
        os.setsid()
    os.environ.pop("TLC_WORKER_TOKEN", None)
    sys.argv = ["plugin-job"]  # the worker's command line may contain its control token
    params = channel.recv()
    cancel = threading.Event()
    job: _Job | None = None

    def control() -> None:
        try:
            while True:
                message = channel.recv()
                if message == "cancel":
                    cancel.set()
                elif isinstance(message, dict) and job is not None:
                    job.answer_host(message["request_id"], message["answer"])
        except (EOFError, OSError):
            # A dead worker must not leave untracked training consuming its GPU.
            if os.name == "posix":
                os.killpg(os.getpgrp(), signal.SIGKILL)
            os._exit(3)

    threading.Thread(target=control, name="job-control", daemon=True).start()
    try:
        plugin = _load_plugin(entry)
        plugin.id = plugin_id
        _initialise_runtime(plugin, plugin_id)
        job = _Job(job_id, params, Path(state_dir), plugin, event_sink=channel.send, cancel_event=cancel)
        job._run()
    except BaseException as exc:
        channel.send({"event": "error", "job_id": job_id, "message": f"{type(exc).__name__}: {exc}"})
    finally:
        channel.close()


class _ProcessJob(_Job):
    """One fresh process per invocation: aliases, native runtimes and cancellation are isolated.

    Reuses the installed plugin environment and the existing event/status protocol;
    plugins keep their synchronous run_job(ctx) implementation unchanged.
    """

    def __init__(
        self,
        job_id: str,
        params: dict[str, Any],
        state_dir: Path,
        plugin: ComputePlugin,
        entry: str,
        plugin_id: str,
        *,
        on_end: Callable[[str], None] | None = None,
    ) -> None:
        self._wire = dict(params)
        self._ipc_lock = threading.Lock()
        self._channel: Connection | None = None
        self._entry = entry
        self._plugin_id = plugin_id
        super().__init__(job_id, params, state_dir, plugin, on_end=on_end)

    def answer_host(self, request_id: str, data: dict[str, Any]) -> bool:
        from tlc_plugin_sdk.host_requests import MAX_BYTES

        if super().answer_host(request_id, data):
            return True
        if len(request_id) != 32 or len(json.dumps(data).encode()) > MAX_BYTES:
            return False
        with self._ipc_lock:
            if self._channel is None or self.ctx.cancelled:
                return False
            try:
                self._channel.send({"request_id": request_id, "answer": data})
            except (EOFError, OSError):
                return False
            return True

    def _run(self) -> None:
        parent: Connection | None = None
        child: Connection | None = None
        process: BaseProcess | None = None
        terminal: dict[str, Any] | None = None
        cancel_at: float | None = None
        try:
            context = multiprocessing.get_context("spawn")  # never fork an initialized CUDA/threaded runtime
            parent, child = context.Pipe()
            process = context.Process(
                target=_run_job_process,
                args=(self._entry, self._plugin_id, self.job_id, str(self.ctx.state_dir), child),
                name=f"plugin-job-{self.job_id}",
            )
            self._plugin.prepare_job(self.ctx)
            prepared = dict(self.ctx.params)
            for key in (IDENTITY_KEY, CREDENTIAL_KEY, CREDENTIALS_KEY):
                if key in self._wire:
                    prepared[key] = self._wire[key]
            self._wire = prepared
            process.start()
            child.close()
            with self._ipc_lock:
                parent.send(self._wire)
                self._channel = parent
            self._wire.clear()
            while True:
                if self.ctx.cancelled and cancel_at is None:
                    cancel_at = time.monotonic()
                    with contextlib.suppress(BrokenPipeError, EOFError, OSError), self._ipc_lock:
                        parent.send("cancel")
                grace = _cancel_grace_seconds()
                if cancel_at is not None and grace > 0 and time.monotonic() - cancel_at >= grace:
                    break  # cleanup below kills this job's process group, never siblings
                if parent.poll(0.1):
                    try:
                        event = parent.recv()
                    except (EOFError, OSError):
                        break
                    if event.get("event") in _TERMINAL:
                        terminal = event
                        break
                    else:
                        self._put_event(event)
                elif wait_connections([process.sentinel], timeout=0):
                    break
        except Exception as exc:
            terminal = {"event": "error", "job_id": self.job_id, "message": f"{type(exc).__name__}: {exc}"}
        finally:
            self._wire.clear()
            if process is not None and process.pid is not None:
                # Do not reap yet: retaining the child PID prevents reuse before group
                # cleanup. Descendants (e.g. data loaders) share this private group.
                wait_connections([process.sentinel], timeout=2 if terminal is not None else 0)
                _kill_job_process(process)
                process.join()  # retain the resource lease until exit is confirmed
            with self._ipc_lock:
                self._channel = None
                if parent is not None:
                    parent.close()
            if child is not None:
                child.close()
            if terminal is None:
                exit_code = process.exitcode if process is not None else None
                terminal = (
                    {"event": "done", "job_id": self.job_id, "status": "cancelled"}
                    if self.ctx.cancelled
                    else {
                        "event": "error",
                        "job_id": self.job_id,
                        "message": f"Job process exited without an outcome (exit code {exit_code}).",
                    }
                )
            self._put_event(terminal)
            self._ended.set()
            if self._on_end is not None:
                self._on_end(self.job_id)


@contextlib.contextmanager
def _alias_overrides(ctx: JobContext) -> Generator[None, None, None]:
    """Apply the run body's ``_alias_overrides`` around ``run_job``; restore afterwards.

    The host places ``{"enabled": true, "overrides": [{"token": …, "path": …}]}`` at the top
    level of the run body when a table's data has been staged somewhere else for this worker
    (a copy on a GPU node). Applying it here, once, means no plugin reads the key: the alias
    already resolves to the staged copy by the time ``run_job`` opens the table. A plugin that
    still applies the same overrides itself keeps working — re-registering an alias to the path
    it already has is a no-op. Overrides that are absent, disabled or malformed apply nothing.
    """
    raw = ctx.params.get("_alias_overrides")
    entries = raw.get("overrides") if isinstance(raw, dict) and raw.get("enabled") else None
    overrides = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    if not overrides:
        yield
        return
    from tlc_plugin_sdk.shared.aliases import apply_alias_overrides, restore_aliases

    originals = apply_alias_overrides(cast("list[dict[str, str]]", overrides))
    if originals:
        ctx.log(f"Applied {len(originals)} alias override(s)")
    try:
        yield
    finally:
        if originals:
            restore_aliases(originals)


def _stream_keepalive_seconds() -> float | None:
    """Keepalive cadence for the job stream, from ``TLC_WORKER_STREAM_KEEPALIVE_S``.

    ``None`` (unset/invalid/non-positive) disables keepalives — the default, and the
    unchanged local behavior. A remote worker behind a provider's HTTP proxy sets it
    (the node-agent injects ~30) because such proxies kill streams that stay silent
    longer than their idle window (~100 s on Cloudflare-fronted proxies), and a
    training epoch is routinely longer than that.
    """
    raw = os.environ.get("TLC_WORKER_STREAM_KEEPALIVE_S", "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Ignoring invalid TLC_WORKER_STREAM_KEEPALIVE_S=%r", raw)
        return None
    return value if value > 0 else None


def _control_handlers(worker: _Worker) -> list[BaseRouteHandler]:
    """The venv control channel the host supervisor drives (job lifecycle + reclaim)."""

    @post("/jobs/{job_id:str}/run")
    async def run_job(job_id: str, request: Request[Any, Any, Any]) -> Stream:
        raw = await request.body()
        params: dict[str, Any] = json.loads(raw) if raw else {}
        try:
            job = worker.start_job(job_id, params)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except JobAlreadyRunning as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        keepalive = _stream_keepalive_seconds()

        def _next_event() -> dict[str, Any] | None:
            """Block for the next job event; ``None`` = keepalive interval elapsed."""
            try:
                return job.events.get(timeout=keepalive)  # timeout=None blocks forever
            except queue.Empty:
                return None

        async def stream() -> AsyncIterator[bytes]:
            try:
                while True:
                    # abandon_on_cancel: when the host disconnects, do not wait for the next job
                    # event before the ``finally`` runs (it could be an epoch away).
                    event = await anyio.to_thread.run_sync(_next_event, abandon_on_cancel=True)
                    if event is None:
                        # Not a job event — hosts (>= the ping-aware supervisor) drop it;
                        # its only purpose is bytes on the wire inside proxy idle windows.
                        yield (json.dumps({"event": "ping", "job_id": job_id}) + "\n").encode()
                        continue
                    yield (json.dumps(event) + "\n").encode()
                    if event.get("event") in _TERMINAL:
                        break
            finally:
                if job.is_alive():
                    job.abandon()  # the thread runs on, registered and cancellable; events are dropped
                worker.finish_job(job_id)  # a no-op while the thread still runs (see finish_job)

        return Stream(stream(), media_type="application/x-ndjson")

    @get("/jobs/{job_id:str}/status", sync_to_thread=True)
    def job_status(job_id: str) -> dict[str, Any]:
        status = worker.job_status(job_id)
        if status is None:
            raise HTTPException(status_code=404, detail="This worker has no record of that job.")
        return status

    @post("/_host/jobs/{job_id:str}/responses/{request_id:str}", status_code=200)
    async def host_response(job_id: str, request_id: str, data: dict[str, Any]) -> dict[str, bool]:
        with worker._lock:
            job = worker._jobs.get(job_id)
        accepted = job is not None and await anyio.to_thread.run_sync(job.answer_host, request_id, data)
        return {"accepted": accepted}

    @post("/jobs/{job_id:str}/cancel")
    async def cancel_job(job_id: str) -> Response[dict[str, Any]]:
        ok = worker.cancel_job(job_id)
        return Response(content={"cancelling": ok, "job_id": job_id}, status_code=200 if ok else 404)

    @post("/jobs/cancel-all", status_code=200)
    async def cancel_all() -> dict[str, Any]:
        # The host asks this after a restart it could not re-attach to: whatever still runs here is
        # work nobody can see, so it is stopped (with the same escalation as a single cancel).
        return {"cancelling": worker.cancel_all()}

    @get("/busy", sync_to_thread=False)
    def busy() -> dict[str, Any]:
        # Read by a node-agent deciding whether self-destruct is safe: a worker with
        # in-flight jobs must not have its node terminated under it just because the
        # controller went quiet (a sleeping laptop mid-training).
        return {"active_jobs": worker.active_jobs()}

    @post("/reclaim")
    async def reclaim() -> Response[dict[str, Any]]:
        # Off the event loop: a collect + empty_cache pass on a large heap is not
        # instant, and this worker still has to answer /health while it runs.
        released = await anyio.to_thread.run_sync(release_gpu_memory)
        return Response(content={"released": released, "plugin_id": worker.plugin_id}, status_code=200)

    return [run_job, job_status, host_response, cancel_job, cancel_all, busy, reclaim]


def _initialise_runtime(plugin: object, plugin_id: str) -> None:
    """Run the plugin's ``initialise_runtime`` hook, when it has one.

    Only :class:`~tlc_plugin_sdk.contract.ComputePlugin` declares the hook; a plugin that
    subclasses :class:`~tlc_plugin_sdk.contract.HubPlugin` or
    :class:`~tlc_plugin_sdk.infrastructure.InfrastructurePlugin` directly has no runtime to
    initialise, and the worker must come up clean for it rather than log a traceback. A hook
    that raises is logged, not fatal: the worker still serves its routes.
    """
    hook = getattr(plugin, "initialise_runtime", None)
    if not callable(hook):
        return
    try:
        hook()
    except Exception:
        logger.exception("initialise_runtime failed for plugin %s", plugin_id)


def _load_plugin(entry: str) -> ComputePlugin:
    module_name, _, cls_name = entry.partition(":")
    if not cls_name:
        msg = f"--entry must be 'module:ClassName', got {entry!r}"
        raise ValueError(msg)
    module = __import__(module_name, fromlist=[cls_name])
    plugin: ComputePlugin = getattr(module, cls_name)()
    return plugin


def serve(
    entry: str,
    plugin_id: str,
    *,
    socket_path: str | None = None,
    host: str | None = None,
    port: int | None = None,
    state_root: str | None = None,
    token: str | None = None,
) -> None:
    """Load the plugin and serve its Litestar app (blocking).

    Bind to exactly one transport: ``socket_path`` (Unix domain socket, the
    supervisor's default) or ``host`` + ``port`` (TCP). The plugin's identity comes
    from ``plugin_id`` (passed by the supervisor from the manifest), not from a class
    attribute — venv plugins carry no metadata on the instance.

    Args:
        entry: Plugin entry point as ``module:ClassName``.
        plugin_id: The plugin's identity from the manifest.
        socket_path: Unix-socket path to bind (the local default).
        host: TCP host to bind (mutually exclusive with ``socket_path``).
        port: TCP port (required with ``host``).
        state_root: Writable per-plugin state root.
        token: When set, every request must carry ``Authorization: Bearer <token>``.
            Meant for TCP workers reachable over a network (a GPU node); pointless —
            and left unset — on a Unix socket, which file permissions already guard.

    Raises:
        ValueError: If not exactly one of ``socket_path`` or ``host``/``port`` is given.

    """
    if (socket_path is None) == (host is None):
        msg = "serve() requires exactly one of socket_path or (host & port)"
        raise ValueError(msg)
    if host is not None and port is None:
        msg = "serve() requires port when host is set"
        raise ValueError(msg)

    import uvicorn

    from tlc_plugin_sdk.asgi_app import build_plugin_app

    # PyTorch Inductor sends its compile workers' stdout and stderr to /dev/null unless this is "0".
    # A C compiler failing in one (Triton building its launcher for torch.compile) then surfaces only
    # as "CalledProcessError: ... returned non-zero exit status 1", without the compiler's message.
    # With "0" they write to this worker's output, which the host logs. Set before the plugin, or a job
    # process spawned from this one, imports torch; a value already in the environment is kept.
    os.environ.setdefault("TORCHINDUCTOR_WORKER_SUPPRESS_LOGGING", "0")
    # Ensure the cwd is importable so a plugin laid out as a local package resolves.
    sys.path.insert(0, os.getcwd())
    plugin = _load_plugin(entry)
    plugin.id = plugin_id
    root = Path(state_root) if state_root else Path(os.getcwd()) / ".plugin-state" / plugin_id
    root.mkdir(parents=True, exist_ok=True)
    # Process-group cleanup is available on Linux/macOS. Other platforms retain
    # the existing worker and advertise no isolation, so hosts keep it serialized.
    isolated = os.name == "posix"
    worker = _Worker(plugin, plugin_id, root, entry=entry if isolated else None)

    _initialise_runtime(plugin, plugin_id)

    if socket_path is not None and os.path.exists(socket_path):
        os.unlink(socket_path)

    app = build_plugin_app(plugin, extra_handlers=_control_handlers(worker), token=token, isolated_jobs=isolated)

    bind: dict[str, Any] = {"uds": socket_path} if socket_path is not None else {"host": host, "port": port}
    target = f"uds={socket_path}" if socket_path is not None else f"{host}:{port}"
    logger.info("Plugin worker '%s' serving on %s", plugin_id, target)
    config = uvicorn.Config(app, log_level="warning", lifespan="on", h11_max_incomplete_event_size=64 * 1024, **bind)
    uvicorn.Server(config).run()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tlc_plugin_sdk.worker")
    parser.add_argument("--entry", required=True, help="Plugin entry point as 'module:ClassName'")
    parser.add_argument("--socket", required=False, default=None, help="Unix socket path to serve on")
    parser.add_argument("--host", default=None, help="TCP host to bind (mutually exclusive with --socket)")
    parser.add_argument("--port", type=int, default=None, help="TCP port to bind (with --host)")
    parser.add_argument("--id", required=True, help="Plugin id (identity; from the manifest)")
    parser.add_argument("--state-root", default=None, help="Writable per-plugin state root")
    parser.add_argument(
        "--token",
        default=None,
        help="Require 'Authorization: Bearer <token>' on every request (defaults to $TLC_WORKER_TOKEN)",
    )
    args = parser.parse_args(argv)
    serve(
        args.entry,
        args.id,
        socket_path=args.socket,
        host=args.host,
        port=args.port,
        state_root=args.state_root,
        token=args.token or os.environ.get("TLC_WORKER_TOKEN") or None,
    )


if __name__ == "__main__":
    main()
