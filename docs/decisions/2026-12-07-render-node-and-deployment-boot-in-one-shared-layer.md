# Render node and deployment boot in one shared layer

## Context and Problem Statement

Providers launch different machines but repeat installation, progress reporting and service startup. Common boot
behavior needs to follow the SDK contract while cloud identity, downloads and machine removal stay with providers
([node extension points](../../src/tlc_plugin_sdk/infrastructure/node_boot.py#L3),
[deployment renderer](../../src/tlc_plugin_sdk/infrastructure/deployment_boot.py#L435)).

## Decision

Render boot centrally as bash, with shared installation and failure-reporting pieces. Parameterize node layouts
for machine, container and user installs, plus provider environment exclusions, wheel download commands, files,
hooks and termination. A disposable machine boot supplies a terminate command; with idle expiry enabled it also
supplies boot-failure cleanup and a startup deadline. A user's own machine is never ended. Accept Linux/bash
tooling and provider responsibility for cloud deletion semantics
([layouts](../../src/tlc_plugin_sdk/infrastructure/node_boot.py#L11),
[expiry condition](../../src/tlc_plugin_sdk/infrastructure/node_boot.py#L542),
commit 4b2f46c, commit e85089b).

For deployments render both services together, set up their service identities through Config, and parameterize TLS
placement on the machine or a load balancer. Leave cloud networking to the provider. Central storage is read
through Config rather than pinned by copied launcher roots. Accept a shared renderer release affecting every
adopting provider ([service bootstrap](../../src/tlc_plugin_sdk/infrastructure/deployment_boot.py#L254), [TLS
modes](../../src/tlc_plugin_sdk/infrastructure/deployment_boot.py#L480), [storage
ownership](../../src/tlc_plugin_sdk/infrastructure/deployment_boot.py#L531)).

## Alternatives Considered

- Separate provider node scripts: consolidate their differences into renderer parameters, sharing pieces with
  deployment boot (4b2f46c).

## More Information

- Origin: shared deployment renderer e638219, 2026-12-01; shared node renderer 4b2f46c and unattended-node
  termination e85089b, 2026-12-03. Providers own placement and machine identity; the SDK owns boot rendering.
- Known security gaps are tracked privately.
