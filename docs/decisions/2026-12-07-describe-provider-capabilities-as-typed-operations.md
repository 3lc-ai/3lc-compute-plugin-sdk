# Describe provider capabilities as typed operations

## Context and Problem Statement

Storage, nodes and deployments need cloud-specific APIs, but the host and Hub must handle providers through a
common contract without interpreting vendor fields ([provider ownership](../provider-contract.md#L3)).

## Decision

Infrastructure plugins own the provider API; the host owns registries, lifecycle, heartbeats, grants, deployment
names and DNS coordination. Providers declare opaque account/access fields and implement only their offered
operation groups through `InfrastructurePlugin` and facet mixins. Derive advertised operations and mounted routes
from those implementations so hosts call listed operations instead of probing for support
([split](../provider-contract.md#L18), [groups](../provider-contract.md#L160),
[assembly](../../src/tlc_plugin_sdk/infrastructure/routes.py#L1151)).

Use standard-library dataclasses and shared wire codecs rather than adding a validation dependency. Read responses
tolerantly for peer evolution, but refuse unknown action-defining request enums rather than executing a default
the caller did not choose. Return typed errors with a code, remedy and optional retry time; keep provider display
text with provider data. Accept explicit capability/schema maintenance and consumer compatibility gates for new
semantics ([wire policy](../provider-contract.md#L68), [codec](../../src/tlc_plugin_sdk/infrastructure/_wire.py#L3),
[error body](../../src/tlc_plugin_sdk/infrastructure/routes.py#L118)).

## More Information

- Origin: typed facets 8cc7239, 2026-09-27; generation 2 e638219, 2026-12-01. The
  [provider specification](../provider-contract.md) owns detailed operations and conformance rules.
- Host side: 3lc-compute, ADR "Place jobs on disposable nodes from one controller, without an orchestrator".
