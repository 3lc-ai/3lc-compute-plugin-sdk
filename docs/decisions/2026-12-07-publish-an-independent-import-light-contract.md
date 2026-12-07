# Publish an independent import-light contract

## Context and Problem Statement

Plugins install into their own environments and release independently of Compute. Their contract must be usable
without installing the host, while its Python and browser surfaces need one compatibility identity
([dependency direction](../../pyproject.toml#L36), [version](../../src/tlc_plugin_sdk/__init__.py#L37)).

## Decision

Publish `3lc-compute-plugin-sdk` as the root of the dependency graph, with import name `tlc_plugin_sdk` and no
dependency on Compute or a plugin. Keep the server stack and data plane lazy at import time; install the data
plane as a base dependency so shared helpers work when first used. Accept that consumers needing only the contract
still pay its installation weight ([package policy](../../pyproject.toml#L36)).

Use the package version as `SDK_CONTRACT_VERSION` for both Python and browser contracts, rather than separately
maintained constants. Plugins pin a range; workers report their installed version and additive capabilities, and
hosts own compatibility gates. Preserve the worker event wire across author-facing changes. The 0.x policy permits
coordinated minor breaks with fleet re-pinning; it is not an unconditional additive-only promise
([version policy](../../README.md#L65), [0.x policy](../../README.md#L89),
[worker handshake](../../src/tlc_plugin_sdk/asgi_app.py#L46), commit 0b93f8e).

## Alternatives Considered

- Optional data-plane extra: replaced so installing the SDK also installs what real plugins use (8edcead).
- Separate Python and JavaScript version axes: collapsed into the package contract version (0b93f8e).

## More Information

- Origin: standalone SDK 87652cd, 2026-06-19; one version 0b93f8e, 2026-08-25; base data plane 8edcead, 2026-08-27.
- Consumer authoring: [plugin guide](../plugin-guide.md); host side: 3lc-compute, ADR "Run plugins in separate
  processes, each in its own venv".
