# Shared provider boot policy

Providers render nodes with `infrastructure.node_boot.render_node_script` and deployments with
`infrastructure.deployment_boot.render_deployment_script`. Each accepts `max_bytes` for the provider's
UTF-8 channel limit; oversize scripts fail before cloud submission. Environment names use the shared
`boot.env_key` validator, including mixed-case POSIX names.

`node_environment` combines `settings_env`, the request environment, the request's token and idle TTL,
and the provider's `env`, in that order. Boot directives and host credential names are removed. A provider
supplies `drop_env` for its own credentials that must never be copied. Do not add cloud names to the SDK.
The node's own `TLC_NODE_CREDENTIAL` remains available for the agent's deliberate worker identity handoff.
The request's `agent_tls` becomes `TLS_MODE_ENV` (`TLC_NODE_TLS_MODE`) and, in the `agent` mode, `TLS_CERT_ENV`
and `TLS_KEY_ENV`, from `agent_tls` alone; a provider cannot set, drop or forward them. The key travels where the
token does, and no further. A `MACHINE` script sets the three names on the agent's start command alone, not
exported, so the install, the `before_agent` lines and the deadline watcher do not inherit the key. `CONTAINER` and
`USER` scripts never hold its value. A container's platform environment carries it, so a `CONTAINER` script's first step
moves the names it inherits into unexported shell variables and unsets them, and its `exec` line sets them for the
agent: nothing the script runs inherits the key. The script's own starting environment still holds it until the
agent replaces the script, where a process of the same user can read it, and a `bash -lc` profile runs before the
script's first line with it exported. `render_node_agent_start` sets the three names on its `exec` line in the
provider's ssh session. In a boot script the lines that hold or set the names run with `xtrace` off, so a
provider's `set -x` never prints the key. See `provider-contract.md`, section 8.6.
`TERMINATE_ENV` names the terminate command; the renderer owns it when it writes a terminate script.

Pass `worker_env` and `copy_env` as separate lists of exact environment names. The SDK emits JSON arrays
in `WORKER_ENV_NAMES_ENV` and `COPY_ENV_NAMES_ENV`; request values cannot override those declarations.
An empty declaration forwards no extra variables. `parse_forwarded_env_names` fails closed on malformed
or reserved names. Consumers additionally apply their process-specific secret and control exclusions.
Container scripts export the declarations while their platform supplies values through `node_environment`.
Never use broad provider prefixes or forward the whole process environment.

`TLC_NODE_AGENT_WHEEL_URLS` in the request selects digest-pinned host wheels. A download failure stops boot;
it cannot fall back to an index. Provider/configured wheels may explicitly choose `wheel_fallback`; a digest
mismatch always stops boot. `settings_env` may supply default wheel addresses, overridden by the host.
The renderers download the host's wheels as written when the provider passes no `wheel_urls`. A provider whose
download command takes another address than the host writes (the Blob `https://` endpoint for an `abfss://`
URL) passes the host's wheels as `wheel_urls` in that form, and they are what the machine downloads.
Package requirements, authenticated index flags and wheel digests use the existing shared boot helpers.

For a user's own machine, render the installation with `USER`, then use `render_node_agent_start` for the
shared environment and agent command. The provider owns SSH, detachment, redirection and PID tracking;
the fragment does not power off the machine. `node_agent_command` exposes just the validated command.
For a machine whose owner installed the agent themselves, pass `python=` to either (`"python3"`,
`"/opt/env/bin/python3.12"`, `"~/env/bin/python"`): that interpreter runs the agent as written, in place of
the layout's, and the fragment exports no `TLC_COMPUTE_UV`, so the agent uses the uv beside that interpreter
or on the machine's `PATH`.

Use `apply_node_boot(state, console, secrets=...)` or `apply_deployment_boot(state, console, secrets=...)`
to return the provider's lifecycle answer with boot diagnostics. They leave state, detail, restartability
and provider diagnostics intact. Console parsing scrubs supplied secret values before keeping bounded
log/journal tails; supply all known request and provider secrets. `BootProgress.journal_detail` provides
bounded service journal sentences. A deployment's journals are read once its script is starting the services:
a failure before that is told with the script's log. A restarted script resets the preceding boot's diagnostics.

`check_provider(create_nodes=True)` requires an actual shared render, checks its script and self-end policy,
and requires a boolean `restartable` on an `exited` state. Context-local `rendered_boots` exposes the script,
layout and environment to tests. Supply `node_storage_probe` to verify allowed and denied storage locations
under the created node's identity. Run each Connection mode with the matching `headers`. Probe exceptions
fail the check without skipping node cleanup. Without a probe the report explicitly marks behavior unverified.
Faked provider tests prove configuration; live authorization needs a probe that executes as the node.

Provider HTTP adapters can use `shared.http.retry_after_seconds` for delay-seconds or an HTTP date. Selecting
headers (including vendor millisecond headers) and scheduling retries remain the adapter's responsibility.
