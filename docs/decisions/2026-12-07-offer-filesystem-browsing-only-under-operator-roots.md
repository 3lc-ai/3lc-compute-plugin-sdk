# Offer filesystem browsing only under operator roots

## Context and Problem Statement

The shared data-source widget browses the worker machine, so the operator must choose which folders are offered
rather than letting a form choose that policy
([route purpose](../../src/tlc_plugin_sdk/shared/data_source_routes.py#L22)).

## Decision

Read offered roots from `TLC_DATA_SOURCE_ROOTS`. Accept existing absolute directories or expanded tilde paths,
resolve them with `realpath`, and offer no folders when configuration is unset, empty or invalid. The host may
supply its own default; the SDK helper does not invent one
([root selection](../../src/tlc_plugin_sdk/shared/data_source_routes.py#L74)).

Resolve each requested browse path before checking root equality or a directory-boundary prefix; apply the same
check to listed entries and stop parent navigation at the containing root. This is the shared picker's browse
policy. Accept an empty picker until the host/operator supplies
roots, and per-entry resolution work ([containment](../../src/tlc_plugin_sdk/shared/data_source_routes.py#L99),
[request](../../src/tlc_plugin_sdk/shared/data_source_routes.py#L201),
[entries and navigation](../../src/tlc_plugin_sdk/shared/data_source_routes.py#L230)).

## Alternatives Considered

- Fall back to the service user's home when roots are absent or invalid: replaced by explicitly offered roots
  (53127a1).

## More Information

- Origin: 53127a1, 2026-10-09.
- Known security gaps are tracked privately.
