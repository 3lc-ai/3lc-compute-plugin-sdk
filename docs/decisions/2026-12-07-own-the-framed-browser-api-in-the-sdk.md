# Own the framed browser API in the SDK

## Context and Problem Statement

Plugin authors need a stable browser contract while the Hub and Compute release independently. The browser
runtime is served by Compute, so upgrading a plugin environment alone cannot upgrade that runtime
([runtime ownership](../browser-runtime.md#L3)).

## Decision

Package the canonical frame runtime and typed `PLUGIN_API` surface in the SDK. Compute serves the asset; the Hub
supplies fragment, theme, context and a MessagePort. Accept initialization only from the expected parent window
and origin with the supported protocol, install `PLUGIN_API` before fragment scripts, and route mediated calls
through the port ([initialization](../../src/tlc_plugin_sdk/contract/frame-runtime.js#L818),
[handshake](../../src/tlc_plugin_sdk/contract/frame-runtime.js#L842)).

The Hub owns sign-in and bridge authorization, Compute owns server authorization, and the SDK owns serialization
and browser lifecycle. Credential selection returns identifiers. Feature-detect optional API members and report
unsupported operations visibly. Teardown cleans local listeners and resources without cancelling remote jobs.
Accept coordinated host/Hub upgrades for new protocol semantics and compatibility aliases during migration
([ownership](../browser-runtime.md#L24), [versions](../browser-runtime.md#L81),
[teardown](../browser-runtime.md#L174)).

## Alternatives Considered

- Use inline/global browser examples as the current contract: superseded by the framed runtime (103f234).
- Always load Hub assets by URL: supplement with inline text delivery for public-Compute/private-Hub browser
  address-space restrictions (5063ca5; [asset delivery](../browser-runtime.md#L16)).

## More Information

- Origin: runtime ownership 103f234, 2026-11-03 (authored 2026-10-30); protocol released as SDK 0.7.0 in 8950e8d,
  2026-11-03. See 3lc-hub-frontend, ADR "Run plugin pages on the Compute origin through a bounded bridge".
- Known security gaps are tracked privately.
