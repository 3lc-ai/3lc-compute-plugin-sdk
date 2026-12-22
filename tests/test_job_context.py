# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Golden wire-shape tests for ``JobContext`` and the worker's terminal events.

These pin the exact event dicts a plugin's ``run_job`` emits — the contract the
host's ``JobManager._apply`` folds into the generic job record. If a shape changes
here, the host relay changes with it.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from tlc_plugin_sdk import JobContext, JobFailed, JobIdentity
from tlc_plugin_sdk.connections import SecretToken


def test_identity_defaults_to_unknown() -> None:
    ctx = _ctx([])
    assert ctx.identity == JobIdentity()
    assert not ctx.identity.known
    assert ctx.identity.user_id is None and ctx.identity.org_id is None and ctx.identity.project_id is None


def test_identity_is_carried_when_given() -> None:
    identity = JobIdentity(user_id="u-1", org_id="o-1")
    ctx = JobContext("job-1", {}, Path("/tmp"), sink=lambda _e: None, cancel_event=threading.Event(), identity=identity)
    assert ctx.identity is identity
    assert ctx.identity.known


def test_a_context_carries_its_credential_or_none() -> None:
    assert _ctx([]).credential is None
    token = SecretToken(provider="huggingface", secret="hf_value", connection_id="c-1")
    ctx = JobContext("job-1", {}, Path("/tmp"), sink=lambda _e: None, cancel_event=threading.Event(), credential=token)
    assert ctx.credential is token


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, JobIdentity()),
        ("garbage", JobIdentity()),
        ({}, JobIdentity()),
        ({"user_id": "u-1", "org_id": "o-1", "project_id": "p-1"}, JobIdentity("u-1", "o-1", "p-1")),
        ({"user_id": "u-1", "unknown_key": 1}, JobIdentity(user_id="u-1")),  # a newer host may add keys
        ({"user_id": 42, "org_id": "", "project_id": None}, JobIdentity()),  # non-strings and empties read unknown
    ],
)
def test_identity_from_wire_tolerates_anything(raw: object, expected: JobIdentity) -> None:
    assert JobIdentity.from_wire(raw) == expected


def _ctx(events: list[dict]) -> JobContext:
    return JobContext(
        "job-1",
        {"a": 1},
        Path("/tmp"),
        sink=events.append,
        cancel_event=threading.Event(),
    )


def test_progress_wire_shape() -> None:
    events: list[dict] = []
    _ctx(events).progress(percent=42.0, label="half", timing={"eta_s": 3})
    assert events == [
        {"event": "progress", "percent": 42.0, "label": "half", "timing": {"eta_s": 3}, "job_id": "job-1"}
    ]


def test_progress_indeterminate_passes_minus_one() -> None:
    events: list[dict] = []
    _ctx(events).progress(percent=-1)
    assert events == [{"event": "progress", "percent": -1, "label": "", "timing": None, "job_id": "job-1"}]


def test_metric_wire_shape() -> None:
    events: list[dict] = []
    _ctx(events).metric("loss", 0.04)
    assert events == [{"event": "metric", "label": "loss", "value": 0.04, "job_id": "job-1"}]


def test_output_wire_shape() -> None:
    events: list[dict] = []
    summary = {"message": "Split 10 rows.", "details": {"seed": 0}}
    _ctx(events).output("summary", summary)
    assert events == [{"event": "output", "name": "summary", "value": summary, "job_id": "job-1"}]


@pytest.mark.parametrize("name", ["", "1st", "_x", "has space", "dash-ed", "x" * 65])
def test_output_refuses_a_name_that_is_not_one(name: str) -> None:
    events: list[dict] = []
    with pytest.raises(ValueError, match="Invalid job output name"):
        _ctx(events).output(name, 1)
    assert events == []


def test_output_takes_64_kib_and_no_more() -> None:
    events: list[dict] = []
    ctx = _ctx(events)
    ctx.output("x" * 64, "a" * (65536 - 2))  # its JSON, quotes included, is 64 KiB
    with pytest.raises(ValueError, match="exceeds 64 KiB"):
        ctx.output("big", "a" * (65536 - 1))
    with pytest.raises(ValueError):
        ctx.output("nan", float("nan"))
    assert [e["name"] for e in events] == ["x" * 64]


def test_log_wire_shape() -> None:
    events: list[dict] = []
    _ctx(events).log("hello")
    assert events == [{"event": "log", "message": "hello", "job_id": "job-1"}]


def test_result_is_positional_and_emits_run_url() -> None:
    events: list[dict] = []
    _ctx(events).result("s3://bucket/run")  # positional url; the run_url= keyword is gone
    assert events == [{"event": "result", "run_url": "s3://bucket/run", "job_id": "job-1"}]


def test_result_without_a_request_reports_only_the_result() -> None:
    """A plugin without a request model has no ``ctx.request``: a run result is the result event alone."""

    class Url:  # 3LC's Url, which plugins pass as they have it
        def __str__(self) -> str:
            return "s3://bucket/projects/p/runs/r1"

    events: list[dict] = []
    url = Url()
    _ctx(events).result(url)  # type: ignore[arg-type]
    assert events == [{"event": "result", "run_url": url, "job_id": "job-1"}]


@pytest.mark.parametrize(
    ("url", "is_run"),
    [
        ("s3://b/p/projects/FireAWS/runs/quantized-convolution-13", True),
        ("/data/runs/3LC/projects/Fire/runs/train_0003/", True),
        ("/data/runs/3LC/projects/Fire/datasets/fire/tables/split-train", False),  # a table under a folder named runs
        ("s3://b/runs/projects/Fire/datasets/fire/tables/split-train", False),
        ("s3://b/p/projects/Fire/runs/train_0003/metrics_0", False),  # a table in a run's folder
        ("s3://b/p/projects/Fire/runs/", False),
        ("train_0003", False),
        ("", False),
    ],
)
def test_a_run_url_ends_project_runs_run(url: str, is_run: bool) -> None:
    from tlc_plugin_sdk.job_context import _is_run_url

    assert _is_run_url(url) is is_run


def test_result_rejects_run_url_keyword() -> None:
    with pytest.raises(TypeError):
        _ctx([]).result(run_url="s3://bucket/run")  # type: ignore[call-arg]


def test_emit_custom_wire_shape() -> None:
    events: list[dict] = []
    _ctx(events).emit("epoch_metrics", {"epoch": 3, "loss": 0.04})
    assert events == [
        {"event": "custom", "name": "epoch_metrics", "payload": {"epoch": 3, "loss": 0.04}, "job_id": "job-1"}
    ]


def test_emit_reserved_name_rejected() -> None:
    with pytest.raises(ValueError, match="reserved"):
        _ctx([]).emit("job_update", {})


def test_fail_raises_jobfailed_with_bare_message() -> None:
    with pytest.raises(JobFailed) as excinfo:
        _ctx([]).fail("bad input")
    assert str(excinfo.value) == "bad input"


def test_job_id_stamped_on_every_event() -> None:
    events: list[dict] = []
    ctx = _ctx(events)
    ctx.progress(percent=1)
    ctx.metric("m", 1)
    ctx.log("l")
    ctx.result("u")
    ctx.emit("e", {})
    assert [e["job_id"] for e in events] == ["job-1"] * 5


# ── worker terminal-event formatting (A2) ─────────────────────────────────────


class _FakePlugin:
    def __init__(self, run_job):  # type: ignore[no-untyped-def]
        self._run_job = run_job

    def run_job(self, ctx: JobContext) -> None:
        self._run_job(ctx)


def _terminal_event(run_job) -> dict:  # type: ignore[no-untyped-def]
    from tlc_plugin_sdk.worker import _Job

    job = _Job("j", {}, Path("/tmp"), _FakePlugin(run_job))
    job._run()  # run synchronously on this thread
    events: list[dict] = []
    while not job.events.empty():
        events.append(job.events.get())
    return events[-1]


def test_worker_jobfailed_is_reported_as_bare_message() -> None:
    def run_job(ctx: JobContext) -> None:
        ctx.fail("nothing selected")

    assert _terminal_event(run_job) == {"event": "error", "message": "nothing selected", "job_id": "j"}


def test_worker_other_exception_keeps_type_prefix() -> None:
    def run_job(ctx: JobContext) -> None:
        msg = "boom"
        raise ValueError(msg)

    term = _terminal_event(run_job)
    assert term == {"event": "error", "message": "ValueError: boom", "job_id": "j"}


def test_worker_success_is_done_completed() -> None:
    def run_job(ctx: JobContext) -> None:
        ctx.progress(percent=100)

    assert _terminal_event(run_job) == {"event": "done", "status": "completed", "job_id": "j"}


def _ctx_with(params: dict[str, Any]) -> JobContext:
    return JobContext("job-1", params, Path("/tmp"), sink=lambda _e: None, cancel_event=threading.Event())


def test_project_root_is_the_stamped_key_cleaned() -> None:
    ctx = _ctx_with({"project_root_url": "s3://team/projects/"})
    assert ctx.project_root_url == "s3://team/projects"
    assert ctx.params["project_root_url"] == "s3://team/projects/"  # left in params for plugins reading it there


def test_project_root_falls_back_to_the_workers_own_tlc_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """A body from a host that predates the key: the worker's ``tlc`` says, once."""
    import sys
    import types

    fake = types.ModuleType("tlc")
    fake.config = types.SimpleNamespace(project_root_url="/Users/me/3LC/projects/")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "tlc", fake)
    ctx = _ctx_with({"project_root_url": ""})
    assert ctx.project_root_url == "/Users/me/3LC/projects"
    fake.config.project_root_url = "changed"  # cached: read once per job
    assert ctx.project_root_url == "/Users/me/3LC/projects"


def test_project_root_is_empty_only_when_nobody_can_say(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def no_tlc(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "tlc":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_tlc)
    assert _ctx_with({}).project_root_url == ""
