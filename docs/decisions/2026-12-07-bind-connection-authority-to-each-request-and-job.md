# Bind Connection authority to each request and job

## Context and Problem Statement

A worker can serve requests and jobs for different people and accounts concurrently. Provider credentials must
follow the Connection selected for that operation while provider-specific exchanges stay outside the SDK
([Connection model](../../src/tlc_plugin_sdk/connections.py#L3), [resolver contract](../provider-contract.md#L247)).

## Decision

The host authors Connection, use and credential inputs after authorization. Resolve `AMBIENT` in the SDK, delegate
`KEYLESS` to the registered provider resolver, and bind `SECRET` values supplied beside their Connection. When a
resolver declares an identity-token audience, require a matching Connection id and audience before calling it;
provider code owns the exchange. An absent resolver or a raised resolution failure refuses the request
([resolution](../../src/tlc_plugin_sdk/connections.py#L730),
[request binding](../../src/tlc_plugin_sdk/connections.py#L1063),
[token checks](../../src/tlc_plugin_sdk/connections.py#L1110)).

Expose credentials through context variables for the request/job and reset bindings afterward. Do not install
granted values into process-global environment variables; provide `credential_environment()` for explicitly
constructed child environments. A resolver may return `Ambient` when the machine already is the identity the
Connection grants. Accept explicit credential plumbing in provider clients and subprocesses
([binding lifecycle](../../src/tlc_plugin_sdk/connections.py#L1095),
[job binding](../../src/tlc_plugin_sdk/worker.py#L477),
[environment policy](../../src/tlc_plugin_sdk/connections.py#L44), [machine identity](../provider-contract.md#L273)).

## Alternatives Considered

- Bind granted values in the worker's environment: replaced by context-scoped values for concurrent requests
  and jobs (cb59c9d).

## More Information

- Origin: context-only credentials cb59c9d, 2026-10-02; binding/value and identity-token contract e638219,
  2026-12-01. The host owns grants: 3lc-compute, ADR "Act on cloud accounts only through Connections the Config
  Service grants".
