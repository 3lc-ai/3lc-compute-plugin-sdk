# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Bounded request/reply channel over a job's existing authenticated control transport."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from collections.abc import Callable, Generator
from concurrent.futures import Future
from contextlib import contextmanager
from typing import Any

MAX_BYTES = 8 * 1024 * 1024
MAX_PENDING = 16


def model_concurrency(params: dict[str, Any]) -> int | None:
    """A plugin can request up to 1,000 concurrent model calls per job."""
    value = params.get("model_concurrency")
    if value is not None and (type(value) is not int or not 1 <= value <= 1000):
        msg = "Model concurrency must be an integer between 1 and 1000"
        raise ValueError(msg)
    return value


class HostRequests:
    def __init__(
        self, emit: Callable[[dict[str, Any]], None], cancelled: threading.Event, limit: int = MAX_PENDING
    ) -> None:
        self.emit, self.cancelled = emit, cancelled
        self._lock = threading.Lock()
        self._capacity = threading.BoundedSemaphore(limit)
        self._pending: dict[str, Future[dict[str, Any]]] = {}

    def _check(self, deadline: float) -> None:
        if self.cancelled.is_set():
            msg = "Job cancelled during host request"
            raise RuntimeError(msg)
        if time.monotonic() >= deadline:
            msg = "Host request deadline exceeded"
            raise TimeoutError(msg)

    @contextmanager
    def _request(
        self, operation: str, payload: dict[str, Any], timeout: float
    ) -> Generator[Future[dict[str, Any]], None, None]:
        try:
            if not isinstance(operation, str) or not 0 < len(operation) <= 64 or not isinstance(payload, dict):
                msg = "Invalid host operation"
                raise ValueError(msg)
            if not 0 < timeout <= 3600 or len(json.dumps(payload).encode()) > MAX_BYTES:
                msg = "Invalid host request size or deadline"
                raise ValueError(msg)
            request_id = uuid.uuid4().hex
            future: Future[dict[str, Any]] = Future()
            with self._lock:
                self._pending[request_id] = future
            try:
                self.emit({
                    "event": "host_request",
                    "request_id": request_id,
                    "operation": operation,
                    "payload": payload,
                    "timeout": timeout,
                })
                yield future
            finally:
                with self._lock:
                    self._pending.pop(request_id, None)
        finally:
            self._capacity.release()

    @staticmethod
    def _result(data: dict[str, Any]) -> Any:
        if "error" in data:
            raise RuntimeError(str(data["error"]))
        return data.get("result")

    def call(self, operation: str, payload: dict[str, Any], timeout: float = 120) -> Any:
        deadline = time.monotonic() + timeout
        self._check(deadline)
        while not self._capacity.acquire(timeout=0.1):
            self._check(deadline)
        with self._request(operation, payload, timeout) as future:
            while True:
                try:
                    return self._result(future.result(timeout=0.1))
                except TimeoutError:
                    self._check(deadline)

    async def call_async(self, operation: str, payload: dict[str, Any], timeout: float = 120) -> Any:
        deadline = time.monotonic() + timeout
        self._check(deadline)
        while not self._capacity.acquire(blocking=False):
            await asyncio.sleep(0.05)
            self._check(deadline)
        with self._request(operation, payload, timeout) as pending:
            future = asyncio.wrap_future(pending)
            while not future.done():
                self._check(deadline)
                await asyncio.wait((future,), timeout=min(1, deadline - time.monotonic()))
            return self._result(future.result())

    def answer(self, request_id: str, data: dict[str, Any]) -> bool:
        if len(json.dumps(data).encode()) > MAX_BYTES:
            msg = "Host response too large"
            raise ValueError(msg)
        with self._lock:
            future = self._pending.get(request_id)
            if future is None or future.done():
                return False
            future.set_result(data)
            return True
