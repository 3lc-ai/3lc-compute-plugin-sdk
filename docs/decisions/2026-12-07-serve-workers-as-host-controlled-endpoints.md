# Serve workers as host-controlled endpoints

## Context and Problem Statement

The same plugin routes must work in a local environment and behind a node agent. Workers need a real router and
streaming responses, while job control belongs to their supervisor rather than plugin custom routes
([worker app](../../src/tlc_plugin_sdk/asgi_app.py#L3), [route contract](../../src/tlc_plugin_sdk/contract.py#L88)).

## Decision

Serve each plugin through its SDK-owned Litestar application and uvicorn worker, using relative custom handlers and
the generic SDK surface. The host chooses Unix-socket or TCP transport and how the worker is admitted; a
host-supplied bearer is compared with `hmac.compare_digest` before Connection resolution, on matched HTTP and
WebSocket routes including health. Keep generated schema routes disabled
([transport](../../src/tlc_plugin_sdk/worker.py#L812), [guard](../../src/tlc_plugin_sdk/asgi_app.py#L89),
[middleware order](../../src/tlc_plugin_sdk/asgi_app.py#L170)).

Reserve the worker's job channel, health, UI, compute, busy and reclaim handlers for the SDK; a plugin handler that
collides with one is logged and left out. Transport admission, public routing and authority-bearing inputs belong
to the host; plugin-specific route behavior stays in the worker. Accept coupling to Litestar's handler API and
maintaining a reserved route contract ([reserved paths](../../src/tlc_plugin_sdk/asgi_app.py#L184), [host-owned
inputs](../../src/tlc_plugin_sdk/connections.py#L51)).

## More Information

- Origin: remote-worker bearer 885e976, 2026-09-08; control route reservation and WebSocket coverage 4456724,
  2026-09-08. Host side: 3lc-compute, ADR "Give plugins no authority the host did not grant".
- Known security gaps are tracked privately.
