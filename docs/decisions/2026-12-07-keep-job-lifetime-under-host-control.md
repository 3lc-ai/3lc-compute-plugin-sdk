# Keep job lifetime under host control

## Context and Problem Statement

A plugin's page can disappear while its training or import keeps running. The same synchronous plugin job must
work locally and on a node, without each plugin owning a queue or cancellation implementation
([contract ownership](../../src/tlc_plugin_sdk/contract.py#L106), [browser lifecycle](../browser-runtime.md#L144)).

## Decision

Plugins implement `run_job(ctx)` and report through `JobContext`; the host owns admission, listing and cancellation.
The worker streams generic events as NDJSON and saves best-effort status snapshots for reconnection. A disconnected
stream stops buffering for that viewer while execution remains registered and cancellable; reading status never starts
work. A saved running record from a previous worker becomes a failed outcome rather than a resumed workload
([stream](../../src/tlc_plugin_sdk/worker.py#L728), [status](../../src/tlc_plugin_sdk/worker.py#L219)).

When the host requires job isolation, use a spawned process per job with the same event/status protocol and
plugin environment. Spawn avoids forking an initialized CUDA/threaded runtime, and cancellation targets that job's
process group. Advertise this capability only on POSIX; retain the thread path otherwise. Accept fresh plugin
initialization and IPC costs, plus a fast `prepare_job` handoff for transient worker-local inputs
([selection](../../src/tlc_plugin_sdk/worker.py#L155), [spawn](../../src/tlc_plugin_sdk/worker.py#L582),
[termination](../../src/tlc_plugin_sdk/worker.py#L505), [platform](../../src/tlc_plugin_sdk/worker.py#L867),
[handoff](../../src/tlc_plugin_sdk/contract.py#L123)).

## Alternatives Considered

- Run concurrent jobs only as worker threads: replace with requested process isolation for scoped cancellation
  (97a6bc4); retain the serialized compatibility path where process-group cleanup is unavailable.

## More Information

- Origin: disconnect lifecycle 4456724, 2026-09-08; persisted recovery 8cfa2f0, 2026-10-29; scoped process jobs
  a717c6c, 2026-11-09. Browser teardown must dispose local resources without cancelling jobs
  ([author contract](../browser-runtime.md#L174)).
- Recovery is outcome reconciliation, not automatic retry or checkpoint resumption
  ([status handling](../../src/tlc_plugin_sdk/worker.py#L237)).
