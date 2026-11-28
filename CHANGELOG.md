# Changelog

All notable changes to `3lc-compute-plugin-sdk` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.8.0] - Unreleased

The isolated browser runtime for framed pages, the infrastructure provider contract, generation 2
(`docs/provider-contract.md`), Connections and job credentials. Needs a Compute Service 1.3 or
later.

A minor version, not a patch: framed pages get a different `PLUGIN_API`. In particular,
`PLUGIN_API.compute` (an inline host's compute service) and `objects` are gone. Plugin pages
written for inline hosts need migrating. An infrastructure plugin written against 0.5 needs
porting to the provider contract.

### Added

#### Plugin pages and the browser runtime

- Package the canonical isolated browser runtime and Python asset loader with typed
  namespaced helpers, automatic job tracking and local lifecycle cleanup.
- `http.request` is the host-mediated request (not `compute.request`, so a check for
  `PLUGIN_API.compute` cannot pass on an inline host).
- `jobs.cancel` cancels at once and resolves the compute's `{cancelled}`; `jobs.confirmCancel`
  opens the Hub's stop dialog. Legacy `PluginJobs.cancel` cancels; `CancelJob` confirms.
- `ui.confirm(title, body, {okLabel, danger})` asks the Hub's yes/no question over the whole
  window and resolves true when confirmed. The node list `nodes.mount` draws asks through it.
- `[ui] layout = "fill"`, `nav.href`, a frame address that follows the Hub's, and
  `storage.choose/remembered`.
- The Hub's stylesheets and libraries may arrive as text (`{css}`, `{js}`): the frame's `ready`
  says `inlineAssets: 1`, so a frame on a public Compute never fetches from a Hub on a private
  address, which Chrome's Local Network Access blocks.
- Forward request aborts, and dispose sockets/listeners/observers without cancelling jobs.
- A link written as a Hub path (`<a href="/projects/…">`, as "Open in Project" is) goes to the Hub
  through `nav.go`, or `nav.open` for a new tab. `/api/` paths, `download` links and absolute links
  are left alone.
- Flow frames shrink after content collapses or is removed; measure the content root independently
  of the iframe viewport, including child margins and floats. Fill pages remain host-sized.
  The root's `flow-root` is a rule without specificity, so a `display` the page sets on the root wins.
- Document frame ownership, capabilities, errors, long-session recovery, migration,
  release gates and plugin-authoring agent workflows.
- `tlc_plugin_sdk.shared.preset_ui`: the preset bar, `_tlcPluginPresets()`, one line at the top of a
  plugin's form. A select lists Default settings and the saved presets, each with a hint and its age
  (when it was last used for a run, else when it was saved); Save as… opens a themed naming dialog
  (a taken name asks before replacing), with keyboard dismissal, focus restoration and visible save
  errors; the selected entry gains "· modified" once the form differs from it. Where the Hub can
  (`TlcPicker.onRemove`), each saved preset has a trash button in the list, which deletes it at once;
  elsewhere the trash beside the select deletes the selected preset. A preset is a template of the
  whole form, inputs included: picking one fills the form, only Save writes one, a run never does.
  `update()` saves changes and `submitted()` clears an accepted job's draft without changing its
  saved preset. Drafts are scoped to their deployment, storage, project, launch inputs and source
  project; external table/folder launches start a new modified default setup instead of restoring
  stale inputs. Primary-table project transitions derive the output project, retain same-project
  settings, reset defaults across projects with Undo, and preserve explicit saved setups. The bar
  runs on the plugin's existing config routes, so saved configs appear as presets unchanged. It
  supersedes `shared.config_ui`'s config bar. Declared as `TlcPresetOptions` / `TlcPresetControl` in
  the contract; guide → "Presets". A `summary` may return a list of parts; empty ones are left out.
- `table_project_context` obtains source identity from an opened 3LC table without row reads.
- `tlc_plugin_sdk.lint` checks a plugin's UI fragment against the Hub's styling conventions: no hardcoded
  colours, no inline `background`/`box-shadow`/`color`, no `!important` or `position: fixed`, and every rule in
  the fragment's `<style>` scoped by a class or id named after the plugin. Run it as
  `python -m tlc_plugin_sdk.lint src/`, or call `lint_plugin()` from a test (plugin guide, "Check a fragment").
- The contract declares `<tlc-table-field>` (`TlcTableFieldElement`), the Hub 1.2 field for a table
  URL with its Browse… button. Browse…, or a double-click in the empty field, opens Browse Tables,
  which opens at the field's table and tags the tables the plugin's other table fields hold. The
  element is the field: plugin code reads and writes its `value` by id, and its `input` and `change`
  events bubble. Its `tagged` list names more tables as the field's selection, for a field that adds
  to a list. The guide's Forms section describes it; a plugin that uses it sets
  `min_frontend_version = "1.2.0"`.
- The contract declares `TlcPicker`, the list a dropdown opens on a Hub 1.2 or later, in place of the
  operating system's menu. A plain `<select>` gets it with no change to the plugin;
  `TlcPicker.open()` shows it for other menus, with hints and removable rows (`onRemove()`;
  `remove.confirm` is optional, and without it a row is removed at once). The guide's Forms section
  describes both, the option attributes `data-hint` and `data-removable`, and `data-native-select`,
  which keeps the system menu.
- **`PLUGIN_API.showResult(target, result, options?)` draws the Hub's result box.** It takes the
  `{success, message, details}` dict a run returns and draws the message, optional `extra` HTML and
  the details, with a close button (✕) that removes the box. Declared optional (`PluginResult`,
  `PluginResultOptions`): older frontends do not have it, so feature-detect.
- **`PLUGIN_API.mountNodes(element, options?)`** (optional bridge member). An infrastructure plugin
  page can draw the host's own node list for its provider: state, cost, startup history, auto-off,
  rename, Terminate/Dismiss and the provider's History ledger. Returns `{refresh(), destroy()}`.
  Feature-detect it; older hosts do not define it.
- **`PLUGIN_API.createNode(providerId, request?, onNote?)`** (optional bridge member). An
  infrastructure plugin page's "Spin up" runs the host's node-create flow (missing settings, the
  node check, the Connection chooser, the create and its error dialog) instead of posting to
  `/api/infra/nodes` itself. Resolves the node, or `false`. Feature-detect it.
- **`PLUGIN_API.chooseCredential(service)` / `PLUGIN_API.credential(service)`** (optional bridge
  members): the host's Connection chooser for a declared service, and the remembered choice.
- Browser contract (`plugin-api.d.ts`): `getRunTarget()` returns `PluginRunTarget`, with the Hub's
  `label` for the target and a node's `files_root`; `planRun?(body)` previews the host's data plan
  for a run body (`PluginRunPlan`, `PluginRunPlanRef`), always resolves to a plan on a Hub 1.2 host
  and rejects when the run cannot be planned; the browser never sends `_alias_overrides`.
  `getConfig("deployment_name")` returns the label the Hub shows for the deployment;
  `nodeHourlyCost?(node)` renders a node record's hourly quote as a USD/hour label, or "Cost
  unavailable". The shared-widget globals are declared as shipped: `_tlcBindAliasAutoUpdate` with
  all six parameters, and `_tlcAliasReviewCopy`, `_tlcProjectLocationHtml`,
  `_tlcBindProjectLocation`, `_tlcGetProjectRoot`, `_tlcSelectedProjectRoot`,
  `_tlcDefaultProjectRoot`, `_tlcStorageOf`, `_tlcRootLabel`, `_tlcRunTarget` and
  `_tlcComputeIsHere`.

#### Jobs and workers

- Linux/macOS workers support isolated job processes, with per-job cancellation and cleanup of
  child processes. The optional `prepare_job(ctx)` hook hands transient inputs from the serving
  worker to its job over private local IPC. Long-running services keep their shared runtime.
- Worker `job_status_recovery` capability and authenticated `GET /jobs/{id}/status` for
  recovering generic progress and outcomes after a controller disconnect. A finished outcome
  is saved without granted credentials; a worker restarted mid-job reports interruption rather
  than claiming the job is still running. Disconnecting the event stream does not cancel work.
- **`ctx.project_root_url`: the project root a job writes to.** The host resolves it at submit and
  stamps it into the run body as `project_root_url` (exported as `PROJECT_ROOT_KEY`); a plugin that
  creates tables or runs passes it as `root_url` to the core library instead of relying on its
  worker's environment. A body from an older host falls back to the worker's own `tlc` root.
- **Manifest `[runtime] data_inputs` and `data_outputs`.** Dotted keys into the run body naming the
  data a run reads and the places it writes, for the host to plan and check against the run target.
  `harness.read_manifest()` validates both (`Manifest.data_inputs`, `Manifest.data_outputs`;
  `parse_data_keys()`) and refuses a wrong shape. See the guide's "Data inputs and run targets".
- Reviewed project destinations stay consistent: run plans report their resolved root;
  preparation and submission refuse a changed destination and ask for a fresh review. Accepted
  jobs keep the stamped root through execution.
- Workers keep the output of PyTorch Inductor's compile workers (`TORCHINDUCTOR_WORKER_SUPPRESS_LOGGING=0`
  unless the environment sets it), so a compiler error under `torch.compile` reaches the worker's log
  instead of only an exit status.
- `config_store.config_root()` reads the `TLC_PLUGIN_CONFIG_DIR` environment variable, per call, after
  the in-process `CONFIG_ROOT` override and before `~/.3lc-plugin-configs`, so a host can give its
  workers their own saved-config root. A store under that root does not migrate a `legacy_dir`.
- **`tlc_plugin_sdk.harness`: run a plugin's routes in-process, without a compute service.**
  `PluginHarness` builds the same Litestar app a worker serves and calls it directly — no host,
  supervisor, socket or sign-in — for headless tests and smoke checks of a plugin's own routes
  plus `/health`, `/ui` and `/compute`. `PluginHarness.from_manifest(dir)` loads the plugin a
  `plugin.toml` / `[tool.tlc-compute]` manifest names (importing an uninstalled source checkout);
  `config_root=` points `PluginConfigStore` at a prepared settings directory for the harness's
  lifetime; `call` takes a raw `content=` body. The harness adds nothing to a request: identity and
  credentials are whatever the caller passes. Also a CLI: `python -m tlc_plugin_sdk.harness
  <plugin_dir> GET /infra/capabilities [--header NAME=VALUE]`. `forward_for(harness)` is a
  host-shaped `forward(spec, method, path, ...)` over a harnessed plugin, so a host test can run its
  manager against real SDK routes.

#### Job credentials

- **A job's granted tokens.** The host-owned run-body keys `_credentials` (service-keyed) and
  `_credential` (`connections.CREDENTIAL_KEY`, `{connection_id, provider, secret}`) are popped by the
  worker and exposed for `run_job`'s lifetime as `ctx.credentials`, `ctx.get_credential(service)`,
  `ctx.credential` and `connections.current_credential(service)` (`SecretToken`, whose repr masks
  the value), restored afterwards (`connections.bound_credential`), and isolated by job. A
  `_credentials` of `null` carries no tokens. A `_credential` that names no service is the job's
  single credential only, and sending one beside a `_credentials` map is refused. `ctx.credential`
  and no-argument `current_credential()` warn (`UserWarning`) when they are `None` because the job
  has tokens for several services. Worker health advertises the multi-token wire contract.
- **A route's granted token.** A route the manifest lists under `[runtime] credential_routes`
  receives the person's chosen SECRET Connection value from the host in the host-owned
  `x-tlc-bound-credential` header (`connections.BOUND_CREDENTIAL_HEADER`). The worker's
  `connections.credential_middleware` binds it around the handler, so `current_credential()` works
  in a route as in `run_job`, for that request only. A repeated or malformed header answers 400, a
  value its service cannot use 424. `connections.encode_credential()` builds the header value for
  hosts and tests.
- **Manifest `[runtime] credentials` and `credential_routes`.** `credentials = [{ service,
  required, value_hint }]` names the services a plugin may be given a token for, with an optional
  plain-text hint at the value the Connection form expects; `credential_routes` the custom routes
  that receive it (prefixes, `node_routes` rules). `harness.read_manifest()` validates both
  (`Manifest.credentials` as `CredentialRequirement`s, `Manifest.credential_routes`;
  `parse_credentials()` / `parse_credential_routes()`), and refuses routes without a service.
- **Services' environment variables, for a subprocess.** `connections.credential_environment()`
  returns the variables a service's tools read a token from — `huggingface` → `HF_TOKEN`, `wandb`
  → `WANDB_API_KEY` (`connections.ENV_VAR_BY_PROVIDER`), `kaggle`'s JSON value
  `{"username", "key"}` → `KAGGLE_USERNAME` + `KAGGLE_KEY`
  (`connections.ENV_VARS_FROM_JSON_BY_PROVIDER`; another shape is `CredentialUnavailable`, never
  quoting the value) — for a plugin to pass to a subprocess's `env`. The SDK sets none of them.
- **A granted token never reaches the worker's environment.** `connections.bound_credential` sets
  only the context variable behind `current_credential()` / `ctx.credential`; it writes no
  environment variable, so jobs and requests with different tokens run side by side; pass the token
  to your library explicitly, or to a subprocess via `credential_environment()`.

#### The infrastructure provider contract

- Capabilities are typed end to end: `account`, `access_methods`, `host`, `permissions`, `nodes`,
  `deployments`, `missing_fields` and `requires_connection`, with `contract: 2`. The SDK validates
  the declaration (`capabilities_problems`) and fills `operations` with the operations whose routes
  it mounted. Every wire type is a dataclass with `from_dict` and `to_dict`; optional keys are
  omitted when unset.
- A provider is `InfrastructurePlugin` plus mixins: `NodeProvider`, `DeploymentProvider`,
  `StorageFacet`, `CatalogFacet`, `DnsFacet`. A route is mounted only for an operation the class
  provides: a mixin's abstract methods, or an optional method the class overrides.
- Connect an account: `describe_grant`, `prepare_grant_update`, `verify_connection`,
  `connection_node_access` and `storage_candidates`, with `Grant`, `GrantObservation`,
  `ConnectionVerification` and `ConnectionPermissions`. Node-access setup carries the reviewed
  `storage_access` and its `expected_revision` (`NodeAccessRequest`), so a provider applies exactly
  what an administrator reviewed and refuses a stale review.
- Nodes: `CreateNodeRequest` carries `kind`, `location`, `host_id`, `storage_roots`, `storage_id`
  and `compute_spec` (the requirement for the node agent's own distribution, an exact pin or a
  range); `create_node` is idempotent on `node_id`. `CreateNodeResponse` carries `location` and
  `hourly_rate`, which the host saves on the node record and the Hub shows. A created node is reached
  by its `agent_url` alone: the host talks to the node agent, which proxies its traffic to the
  node's loopback-only workers; `CreateNodeRequest.ports` are the browser-facing app ports a
  provider exposes besides `agent_port`. `NodeStateResponse` carries bootstrap diagnostics, and the
  `pending` and `exited` states; `node_diagnostics` answers `GET /infra/nodes/{id}?diagnostics=true`.
  `check_node` (`POST /infra/nodes/check`) checks a node before it is created. One typed `catalog`
  (`Offer`) and `locations` describe what can be started where.
- Deployments: options, check, prepare, create, state, delete, retain, list and sweep, with the
  launcher's DNS zone written through `DnsFacet`. A deployment's machine boots from the SDK's
  `deployment_boot.render_deployment_script`.
- Storage (`StorageFacet`): listing, create and delete, presign, object listing and delete,
  transfers and bundles, with `StorageCapabilities`, `StorageItem` (and its `access`),
  `StorageListing`, `Region`, `CreateStorageRequest`, `StorageDeleted`, `PresignRequest`,
  `PresignResponse`, `ObjectListing`, `DeleteObjectsRequest`, `TransferRequest` and
  `BundleRequest`. Every storage route needs a Connection. Transfers and bundles are served by the
  SDK over the registries the plugin returns from `transfer_registry(url)` / `bundle_registry(url)`,
  with ids validated centrally; their background work runs in the starting request's context, so it
  acts with that request's Connection. `BundleRegistry.start` names an unnamed archive after the URL
  it is given (`shared.storage_bundle.default_bundle_name`).
- Storage transfers refresh object discovery: `TransferRegistry` tells 3LC object discovery
  (`tlc.discovery.notify_write` / `notify_delete`) about every table, run and `.3lc.yaml` object a
  transfer wrote or removed, once the transfer has finished, and only for objects whose copy or
  delete succeeded. A notification that fails adds to the status's `warnings` instead of failing
  the transfer. `notify_change=` substitutes or silences the notifier.
  `shared.storage_transfer.notify_storage_deletes(urls, removed_folders=...)` does the same for a
  plugin that deletes raw storage itself.
- `tlc_plugin_sdk.connections`: the Connection a request acts on, resolved before the handler. The
  host sends the non-secret binding in `x-3lc-connection` (`account`, `access`, `defaults`,
  `permissions`, `grant_ref`; it names no vendor) and what it is used for in `x-3lc-connection-use`
  (`current_use()`). `AMBIENT` resolves to `Ambient` and never falls back to saved keys; `KEYLESS`
  through `register_resolver(provider, resolver)`, which takes a `ResolveRequest` and returns the
  plugin's own credential class (`ProviderCredential`), read back with `credential_as(cls)`;
  `SECRET` binds the value the host sends beside the binding (`current_credential(service)`), with no
  resolver. `SecretToken.fields()` reads a value of several fields. A malformed or repeated header
  answers 400, a binding the worker cannot resolve 424.
- The Connection middleware refuses a binding over 8 KiB and a credential header over 4 KiB with
  a sentence, and refuses any Connection header on the routes that read the host's own identity
  (capabilities, the grant, DNS). The worker serves with a 64 KiB request-head limit.
- Every error answer is `{detail, code, remedy, retry_after_s}`, scrubbed of the plugin's secrets
  and the request's tokens — never an opaque 500. `tlc_plugin_sdk.infrastructure.errors`:
  `ProviderError` (502), `InvalidRequest` (400), `NotFound` (404), `NotConfigured` (409),
  `Conflict` (409), `NotSupported` (501), `PermissionDenied` (403), `CredentialExpired` (424) and
  `RateLimited` (429); `ProviderError` takes `remedy` and `retry_after_s`.
  `routes.error_handlers()` gives a plugin-private route the same body. Any other exception a
  provider raises, a bare `ValueError` or `TypeError` included, answers 502 `provider_error`:
  raise `InvalidRequest` for a request that cannot be served. A settings validator's `ValueError`,
  the transfer engine's `TransferError` and `deployment_boot.InvalidBootInput` answer 400.
- `InfrastructurePlugin.describe_error(exc)`: the sentence an exception the provider did not word
  is answered with on every SDK-mounted route, and the error a registry's background job records.
  The default is the exception's text scrubbed of `secret_values()`; the SDK scrubs the raw text and
  the hook's answer, then truncates; a hook that raises or answers `""` falls back to the scrubbed
  raw text. `scrub()` is in `tlc_plugin_sdk.infrastructure.errors`.
- **`tlc_plugin_sdk.shared.settings`: a plugin's settings from one dataclass.**
  `PluginSettings(cls, plugin_id)` gives `load`, `save` (secrets keep on `""` and clear on `"-"`,
  fields merged by annotation, `validate=`/`coerce=`/`clearable=` per field, a `normalise()` hook),
  `redacted`, `secret_values`, `missing_fields`, `readiness` and `field_view`; `secret()` and
  `option()` carry the prompt and merge metadata (an unlabelled `secret()` is never prompted for).
  Nested dataclass rows are re-hydrated on load. An infrastructure plugin that sets
  `settings = PluginSettings(...)` gets `GET/POST /settings`.
- **`tlc_plugin_sdk.infrastructure.testing`: the conformance kit.** `check_provider` /
  `assert_conformant` drive a provider through its routes in-process and report every check by
  group, with `connection_headers` to run under a chosen Connection; the default run needs no
  cloud, and options add the node, deployment, DNS and storage lifecycles. Also a CLI (`python -m
  tlc_plugin_sdk.infrastructure.testing <plugin_dir>`). `FakeProvider` implements every operation
  in memory as the reference implementation. One golden JSON fixture per wire type is in
  `tests/fixtures/contract/`.
- The plugin guide's *Infrastructure plugins* chapter and *Which methods to write*, and the
  specification in `docs/provider-contract.md`. A provider reports no project root: the host
  carries it in the job.
- Transitional, removed before 0.8.0 is released: a deployment created as a `flavor ==
  "workspace"` node, `WorkspaceFacet` and its routes, `ConnectionBinding.configuration` and the
  operation ids `workspace.create`, `workspace.name_check` and `workspace.sweep`
  (`tlc_plugin_sdk.infrastructure.transitional`).

### Changed

- The author guide, README and agent guide describe the 1.2 line: the template and example repos,
  `min_service_version` as the service implementing the pinned SDK line, catalogs as configuration
  (`compute-service.plugins.catalog-urls` / `TLC_COMPUTE_PLUGIN_CATALOG_URLS`) with the `latest` tag,
  the `auth_exempt_paths` form, an empty feature-floor table, the current plugin roster, `PluginJobs`
  in place of raw sockets, and a "Testing a plugin" section on the harness, `JobContext` and the lint.
- The author guide's `PluginJobs` example keeps the job's id from `run()`'s start answer and cancels
  with it: the first `job_update` a page sees can come minutes after the start, because `queued` is
  lost while the socket connects. `run()` and `cancel()` say the same in the contract. The example
  no longer shows a cancelled job as a result: `onDone` fires for `cancelled` as well as
  `completed`, which the guide, the `onDone` declaration and the `job_tracker` docstring say, with
  what a cancelled job's `run_url` means.
- The data-source picker (`shared.data_source_ui`) is a file chooser. A Location line names the place
  being browsed (a machine's folder, a bucket, with the Connection's name when a provider has several),
  as the Hub's dropdown when there are several; under it a path bar follows the browsing, from the
  place's root, with an arrow at its end that goes up; only the rows scroll. A click opens a folder or
  picks a file; the arrow keys highlight a row, Enter opens a highlighted folder or picks a highlighted
  file, Backspace goes up and Escape closes. A file picker has no buttons: the click is the pick. A
  folder picker's footer holds Cancel and "Select this folder"; its files are dimmed and cannot be
  picked. `mode: 'any'` is for an input that takes a file or a folder, and `mode: 'dir'` means
  `'folder'`. The rows stay while the next listing loads. A double-click in the empty field opens the
  chooser, as it does in `<tlc-table-field>`. A bucket browse forwards the `connection_id` its
  listing tagged.
- An output field (`purpose: 'output'`) is a Save dialog: the footer has a name box, prefilled from
  `suggestedName`, and the pick is `<folder shown>/<name>`. A file output's Save adds the first
  extension `accept` names when the name has none, and a click on a file puts its name in the box
  ("Replaces <name>"); a folder output's box names a new folder under the one shown, or an existing one
  ("Adds to <name>"), and empty picks the folder shown. `mode`, `accept` and `suggestedName` may be
  functions, read on every open, and `_tlcBindDataSource` returns a handle whose `refresh()` reads them
  again while the chooser is open. Declared in the contract; guide → Forms → "Path fields".
- **The data-source picker follows the run target** (`PLUGIN_API.getRunTarget` /
  `onRunTargetChange`). For a node run the first location is the node's own disk, labelled with the
  machine and offered folder, browsed through the host's `/api/infra/nodes/{id}/files`; the buckets
  follow, each saying whether that node can read it; there is no "This computer" and no Upload. A
  value the target cannot reach gets a note under the field. A Hub without `getRunTarget` gets the
  picker as before.
- **Folder browsing is explicit.** The picker labels each offered folder with its machine. Host
  `/browse` requires configured roots (`TLC_DATA_SOURCE_ROOTS`) and rejects paths outside them; unset
  or invalid roots do not expose home. When a compute host offers no folders and no bucket is
  listed, the empty panel names `TLC_DATA_SOURCE_ROOTS`.
- **A local source in a cloud project is refused with what works**: choose a local project location,
  or upload the folder to the bucket first and select the cloud source. `register_alias` and the
  shared alias card say so.
- **One alias rule for tables written from a picked folder: `register_source_alias` /
  `register_run_alias`.** With the alias card's source root on a folder above the picked one, the
  rows keep the subfolders between them (`<TOKEN>/sub/a.jpg`) and the saved alias points at the
  source root, whether the run reads the data in place or from a copy that kept the layout; a copy
  that did not is refused before any row is written. The card sends `alias_source_folder`, which the
  host never rewrites. `register_alias` is unchanged.
- **Alias settings describe the source; they do not relocate it.** The alias name and source root
  remain editable, with an always-visible mapping; suggested names follow the source root until
  edited. Permanent transfers belong in Storage; temporary staging stays in the common run planner.
  Legacy copy helpers remain inert for older fragments.
- **`shared.alias_override_ui`**, the "Read this data from somewhere else for this run" card, is
  redundant on a Hub that plans a run's data: on a Hub whose `PLUGIN_API` has `planRun`,
  `_tlcAliasOverrideHtml` returns `''` and `_tlcFetchAndPopulateOverrides` hides the card without
  fetching. It stays importable; removed at 1.0.
- **The "Create project in" select takes its choices from the deployment, not the worker**: the
  host's configured root first (`GET /api/deployment/storage`), then the deployment's other
  locations from `PLUGIN_API.data.getLocations()`, with a note on a location the deployment does not
  scan.
- Model checkpoints upload to cloud run folders through the supported URL write API.
- Python 3.15 support. The supported range is `>=3.11,<3.16`, matching the core (3lc 3.5).
- Requires the 3lc 3.5 core (`3lc[pandas]>=3.5.0.dev154037,<4.0.0`), resolved from the explicit
  `staging` index until the core is released on PyPI. A plugin locking against this SDK routes `3lc` to the
  same index (sources are not transitive).
- `build_plugin_app` is typed to take any `HubPlugin`, so infrastructure and service plugins
  type-check where they are served.
- A release is built only from a `v*` tag on `main` and only against a released 3lc; staged builds
  are numbered as pre-releases and published to the private CloudRepo `prereleases` repository.

### Removed

- Python 3.10 support, which reached end of life on 2026-10-01. Python 3.11 is the minimum.
- `CapabilitiesResponse.extra`, `flavors` and `missing`; `CreateNodeResponse.worker_url_template`;
  `InfrastructurePlugin.preflight` and `GET /infra/preflight` (use `check_node`); the `gpu_type`
  alias of `node_type`.
- The worker's `GET /project-root` route from `data_source_route_handlers()`: the root a job writes
  to is the host's to say, and is carried in the run body.

### Fixed

- `PluginConfigStore.save_config` keeps a config's stored `created` and `last_run` when a save of its id
  leaves them out. The config pages never sent them back, so every save made an old config look new
  and unused.
- `PluginJobs.run` delivers a start the compute refused (a 409 with its reason, a 403, an unreachable
  service) to the card's `onError`, and resolves `{error}`, instead of an unhandled rejection.
- Plugin workers do not resolve multidict 7.2.0, whose stricter `CIMultiDictProxy` constructor made
  Litestar answer every request with 500 (7.2.1 works again).
- `CreateNodeRequest.from_dict` keeps `idle_ttl_s: 0` (and negatives) — "never turn off on idle" —
  instead of reading it as 1800; only a missing, unreadable or non-finite value defaults.
- The worker does not log an `AttributeError` traceback at start-up for a plugin that subclasses
  `HubPlugin` or `InfrastructurePlugin` directly: `initialise_runtime` is called only when the
  plugin has it.
- A worker starts without a home directory. `config_store` does not read `Path.home()` at import,
  which on Windows raised when `USERPROFILE` was absent. `config_store.CONFIG_ROOT` is an override
  (`None` by default) and `config_store.config_root()` resolves `~/.3lc-plugin-configs` when a
  `PluginConfigStore` is built; without a home and without an override that raises
  `ConfigRootUnavailable` (a `RuntimeError`) naming `USERPROFILE` / `HOME`.
  `PluginHarness(config_root=...)` restores a `None` override on exit.

## [0.5.0] - 2026-09-11

### Added
- **Plugin hierarchy:** `HubPlugin` base class extracted from `ComputePlugin`.
  `ComputePlugin(HubPlugin)` keeps its full interface — no existing import breaks.
  A plugin that only needs a UI fragment, synchronous compute, and/or custom routes
  (e.g. a config-service sidebar tool) can now subclass `HubPlugin` directly.
- **`InfrastructurePlugin(HubPlugin)`:** typed provider contract for remote-node
  plugins (`kind = "infrastructure"`).  Four abstract methods — `capabilities()`,
  `create_node()`, `node_state()`, `delete_node()` — plus an optional `preflight()`.
  The default `get_route_handlers()` auto-mounts Litestar handlers for the five
  `/infra/*` routes, so a provider plugin gets its HTTP surface for free.
- **Typed infra dataclasses** in `tlc_plugin_sdk.infrastructure`: `CreateNodeRequest`,
  `CreateNodeResponse`, `NodeStateResponse`, `CapabilitiesResponse`,
  `PreflightCheck`, `PreflightResponse`, and `NodeProviderState`.  Each carries
  `from_dict` / `to_dict` for wire-format conversion.
- `CapabilitiesResponse.extra` — a `dict[str, Any]` for provider-specific data
  (machine details, pricing tiers, region info) that the host passes through.
- Top-level exports: `HubPlugin` and `InfrastructurePlugin` are now in
  `tlc_plugin_sdk.__all__` alongside `ComputePlugin`.

### Changed
- `gpu_type` / `gpu_types` renamed to `node_type` / `node_types` throughout the
  infra contract — a node is a node, GPU specs are an attribute.
  `CreateNodeRequest.from_dict()` still accepts the old `gpu_type` key for
  backward compatibility with hosts that have not yet updated.

## [0.4.0] - 2026-09-10

### Added
- `ctx.identity`: a `JobIdentity` (`user_id`, `org_id`, `project_id` — canonical id strings,
  `None` when the host did not know) saying who a job runs for. The host stamps it under the
  host-owned top-level run-body key `_identity`; the worker pops it before `ctx.params` is built,
  so a plugin never reads the key and never persists it with saved params. Every field is `None`
  on a host that stamps nothing (an older host, or a keyless local one). Plugins read it for
  attribution; a later credential API leases to this identity, never to a plugin.
- Remote-worker hardening for TCP workers (opt-in; a local Unix-socket worker is unchanged):
  - `python -m tlc_plugin_sdk.worker --token …` (default `$TLC_WORKER_TOKEN`) requires
    `Authorization: Bearer <token>` on every HTTP route and on every websocket a plugin
    declares (closed with 1008). `build_plugin_app(token=…)` carries the same knob. The worker
    no longer serves generated OpenAPI/Swagger routes.
  - `TLC_WORKER_STREAM_KEEPALIVE_S=<seconds>` makes the `/jobs/{id}/run` NDJSON stream emit
    `{"event": "ping"}` between job events so HTTP proxies do not kill quiet streams during
    long epochs.
- Worker control routes `GET /busy` (`{"active_jobs": n}`) and `POST /jobs/cancel-all`. Both
  are host-owned; plugins implement neither.
- The worker applies the run body's top-level `_alias_overrides` around `run_job` (register
  before, restore after), so a plugin needs no code for aliases the host re-points at staged
  data. A plugin that applies the same overrides itself keeps working.
- `PluginConfigStore.exists(config_id)` and `.directory`.
- Manifest `[runtime] node_routes` documented: the custom routes that must run where the model
  lives when a host with remote-node support runs the plugin on a remote worker; everything
  else stays with the controller's worker. A host without that support ignores the key.
- Run-body conventions for remote-ready plugins documented: inline `project_config`
  (self-contained params, since a remote worker has no controller-local store), the
  `_alias_overrides` shape, and `run_target` / `prepare_job_ids` as host-owned keys.
- `plugin-api.d.ts`: optional `PLUGIN_API` members `getRunTarget`, `onRunTargetChange`,
  `checkDataForRunTarget` and `hostChecksTableInputs` for frontends with remote-node support.
  Absent elsewhere, so fragments feature-detect them.

### Changed
- A job stays registered on the worker for as long as its **thread** runs, not its event
  stream, so a host that restarts mid-run can still cancel it. A cancel the job ignores for
  `TLC_WORKER_CANCEL_GRACE_S` seconds (default 60; `0` disables) makes the worker exit with
  status 3 when that job is the last live one; the supervisor spawns a fresh worker for the
  next job.
- Job ids must match `[A-Za-z0-9_-]{1,64}` (400 otherwise); a `/jobs/{id}/run` for an id
  still live on the worker answers 409 rather than replacing the running job.
- When the host's job stream disconnects the worker stops buffering that job's events (the
  thread keeps running, cancellable), so a lost stream no longer grows memory for the rest of
  a training run.
- A plugin route handler on a reserved path (`/health`, `/ui`, `/compute`, `/busy`,
  `/reclaim`, `/jobs/*`) is not mounted; the collision is logged as an error.
- `PluginConfigStore` writes its directory `0700` and config files `0600` (they hold keys).

## [0.3.3] - 2026-09-07

### Changed
- Requires `3lc>=3.3.0`. The SDK carries the `3lc[pandas]` data plane for every plugin venv, so
  raising the floor here moves the whole plugin fleet onto the current 3lc release.

## [0.3.2] - 2026-08-31

### Fixed
- Data-source browse fields with a comma-separated `accept` (e.g. `*.yaml,*.yml`, `*.pt,*.pth`)
  now list matching files; previously they showed none. `/browse` was matching the whole
  `accept` string as one literal glob pattern instead of any pattern in the list.
  ([#28](https://github.com/3lc-ai/3lc-compute-plugin-sdk/pull/28))

## [0.3.1] - 2026-08-27

A patch on the 0.3 line, additive and pin-compatible (`>=0.3.0,<0.4.0` resolves it). The SDK now
brings the `3lc` data plane as a base dependency, and the shared data-source browse widget gains an
input/output picker split.

### Added
- The shared data-source browse widget shows a small caption ("Showing files matching:
  `<glob>`") when a field declares an `accept` glob, so users understand why some files in a
  listed folder don't appear as selectable — folders themselves are never glob-filtered.

### Changed
- **`3lc[pandas]` is now a base dependency.** Installing `3lc-compute-plugin-sdk` brings the 3LC
  data plane, so a plugin pins the SDK alone and gets `tlc` and every `shared.*` helper with it.
  The former `[shared]` extra is kept as an empty, deprecated alias — existing
  `3lc-compute-plugin-sdk[shared]` pins keep resolving — and will be removed at 1.0. Drop the
  suffix when you raise your floor to a release carrying this change. Nothing changes at import
  time: `tlc` is still loaded lazily, only by the helpers that use it.
- **Docs:** clarified `runtime.provision_extra` in the plugin guide — it names the
  optional-dependency group the host installs into your plugin's venv (keeping the base light for
  discovery and letting one distribution carry several plugins), not an "umbrella-only, required"
  key. Restated that isolation is venv-only: every plugin runs from a host-built managed venv,
  with no in-process/host mode and no `.venv` beside the source. No contract or code change.
- **Data-source browse widget:** the widget now takes a `purpose` config axis (`'input'`, the
  default, or `'output'`), mirrored by a `purpose` query param on `/browse`. Input pickers now
  **hide** folders the compute process cannot open (rather than showing them disabled), so the
  listing only offers places you can actually descend into. Output pickers show **all** folders
  and instead flag the ones that are not writable — dimmed with a lock glyph and a tooltip, but
  still navigable so you can descend to a writable subdirectory — and disable "Select This
  Folder" when the current directory is not writable. In output mode `/browse` returns a
  `writable` flag on each directory entry and for the listed directory itself (computed only in
  output mode; an older host that omits the flag is treated as writable).

### Fixed
- **Data-source browse widget:** folders the compute process cannot actually open (e.g. macOS
  TCC-protected packages like `Photos Library.photoslibrary`) are now marked inaccessible and
  rendered disabled — dimmed, with a lock glyph and a tooltip — instead of listed as navigable
  and then failing with a red "Permission denied" panel when clicked. The `/browse` route probes
  each directory's openability with `os.scandir` (not `os.access`, which TCC packages spuriously
  pass) and tags directory entries with an `accessible` flag; an older host that omits the flag
  keeps working (entries are treated as accessible).

## [0.3.0] - 2026-08-25

A coordinated contract wave: breaking **for plugin authors** but **not on the wire** — the
worker→host NDJSON events are unchanged, so a host keeps running a plugin venv still on 0.2.x
(skew badge only). The whole first-party fleet re-pins `>=0.3.0,<0.4.0` in the same release.

### Added
- `JobContext.fail(message)` raises `JobFailed` (exported from `tlc_plugin_sdk`); the worker
  reports it as the terminal `error` event with the **bare** message, while any other exception
  keeps its `TypeName: …` prefix.
- `PluginJobs.list(pluginId?)` — `GET {compute}/api/plugins/jobs`, filtered client-side by
  `plugin_id`. Use it to **seed a fragment on mount** from the durable host job list (the
  fragment is torn down on navigation and `job_update` is live-only). Declared in the `.d.ts`.
- `PluginJobs.connect(namespace)` — warm the namespace socket on mount. `track()`/`on()`
  connect lazily and SocketIO does not replay events to a not-yet-connected client, so a
  fragment listening for custom events from the first second (or re-attaching to a job it did
  not start) calls this first; `run()` already connects for you.
- The host's `/ui` handler now **auto-injects** the `PluginJobs` client into every fragment; the
  client is idempotent, so a plugin that still injects it by hand keeps working.
- `ComputePlugin.compute()` ships a default (returns an error dict), so only `get_ui_fragment()`
  stays abstract.
- `.d.ts` truth pass: `PluginJobUpdate.error`, `PluginFetchOptions.allowErrorStatus`,
  `PluginJobsApi.list`, `TlcLocationApi.rowsSpanLocations`/`shortLabel`, and a new
  **Legacy globals** ambient block (`openTablePicker`/`closeTablePicker`/`CancelJob`/`cssVar`
  and the injected `_tlc*` helpers).

### Changed
- **One contract axis.** `PY_CONTRACT` and `JS_CONTRACT` are removed; `SDK_CONTRACT_VERSION`
  (the package version) is the whole contract, compared on `MAJOR.MINOR`. `/health` reports
  `sdk_version` only (no `py_contract`/`js_contract`).
- `JobContext.result` takes a **positional** `url` (`ctx.result(url)`); it opens the Open
  button — a run *or* a table URL. The `run_url=` keyword is gone; the emitted `result` event
  still carries `run_url` (wire unchanged).
- `JobContext.progress` documents `percent=-1` as indeterminate.

### Removed
- `shared.modality.detect_modality_from_url` (zero users). `detect_modality_from_schema`,
  `classify_metrics_columns`, `labels.candidate_label_paths`, and `labels.find_label_path`
  are now internal (underscore-prefixed). Public alternatives: `detect_modality_from_table`
  for modality; `get_label_map` / `get_label_names` / `find_label_column` for labels.
  `classify_metrics_columns` was a plugin-specific column-name heuristic with no public
  replacement — inline it (its one known user did).
- The orphan `_ICON_SVG` constant; the dead `params.setdefault("url", "")` in the `/compute`
  handler.

### Migration
- `ctx.result(run_url=x)` → `ctx.result(x)`.
- Validation failures: raise, or `ctx.fail("message")` for a clean user-facing card.
- Reading `tlc_plugin_sdk.PY_CONTRACT` / `JS_CONTRACT`, or a worker's `/health`
  `py_contract`/`js_contract`: use `SDK_CONTRACT_VERSION` / `sdk_version` and compare on
  `MAJOR.MINOR`.
- `shared.modality.detect_modality_from_url(url)` → load the table yourself and call
  `detect_modality_from_table(table)`. `classify_metrics_columns(columns)` → copy the
  heuristic into your plugin.
- A fragment that kept its own always-connected socket for custom events: switch to
  `PluginJobs.on(namespace, event, handler)` and call `PluginJobs.connect(namespace)` on mount
  so nothing emitted before the first `track()` is missed.
- Fragments may delete their manual `inject_scripts(raw, job_tracker_script())` — the host
  injects `PluginJobs` now (harmless to keep).
- The manifest never declared the SocketIO namespace or `sdk_version`; both were dead and are
  documented as such. The namespace is host-derived as `/<plugin-id>`.

## [0.2.3] - 2026-08-21

### Changed
- Docs: the plugin guide and API docstrings describe the single runtime — a plugin runs in
  its own venv behind a worker; the manifest's `isolation` key accepts only `"venv"` (the
  default when absent). The guide's isolation table, the in-tree host exception callout, and
  the `unload` endpoint reference are gone; the dev-workflow section now documents the
  folder-Source + editable-venv + `worker/stop` loop. No code or contract change.

## [0.2.2] - 2026-08-18

### Added
- Shared data-source picker (`shared.data_source_ui`) and its browse/upload route handlers
  (`shared.data_source_routes`): plugins mount one consistent widget for choosing a local
  path or uploading a file, instead of each fragment rolling its own (#11).

### Changed
- **Distribution moved to PyPI**: `3lc-compute-plugin-sdk` is now published to public
  [PyPI](https://pypi.org/project/3lc-compute-plugin-sdk/) via Trusted Publishing; the private
  CloudRepo index (pypi.3lc.ai) is no longer needed to install the SDK. Manual prerelease
  builds keep publishing to CloudRepo for a grace period (#13).
- The `[shared]` extra's `3lc` dependency resolves from public PyPI (its home since the 3.2
  rust release), so the SDK no longer pins a custom package index (#12).

### Security
- The data-source `/browse` route is confined to operator-configured roots
  (`TLC_DATA_SOURCE_ROOTS`, `os.pathsep`-separated; default: the service user's home).
  Every requested path is realpath-resolved before the containment check, so `..`
  segments and symlinks pointing outside a root are denied rather than followed, and
  the widget's breadcrumb stops at the root instead of offering the whole filesystem (#11).
- The data-source `/upload-temp` route strips directory components from the
  client-supplied filename (closing a path traversal where a `../…` name chose the
  write location), lands each upload in its own private temp directory so same-named
  uploads never clobber each other, and rejects bodies larger than
  `TLC_DATA_SOURCE_MAX_UPLOAD_MB` (default 512) (#11).

## [0.2.1] - 2026-08-13

### Added
- Tilde expansion and local-path normalization helpers in `shared.url_utils`
  (`normalize_local_path`, `normalize_url`): user-supplied paths expand `~` and resolve
  to absolute form at every ingress, so exported files and stored URLs never carry a
  user-relative path (#10).

## [0.2.0] - 2026-08-05

### Added
- JS_CONTRACT 0.2: project locations (`TlcLocation`) are available to plugin UI fragments
  through `PLUGIN_API`, so plugins can resolve and present where a project's data lives (#8).
- The plugin worker reports the SDK contract version from its `/health` endpoint, letting the
  host enforce compatibility floors precisely instead of guessing (#6).

### Changed
- The plugin worker releases cached GPU memory after every job, so a finished GPU job no longer
  pins CUDA memory that other plugins need (#7).

## [0.1.1] - 2026-07-03

### Changed
- **Distribution renamed**: `3lc-plugin-sdk` is now published as `3lc-compute-plugin-sdk`
  (the import name `tlc_plugin_sdk` is unchanged). Update your dependency declarations.

### Fixed
- Regenerated `uv.lock` for the renamed distribution; release builds append the run number as a
  build counter.

## [0.1.0] - 2026-06-30

First public release of the plugin SDK for the 3LC compute service.

### Added
- The plugin contract: `ComputePlugin`, `JobContext`, and the `PLUGIN_API` browser bridge
  (JS_CONTRACT) that plugin UI fragments use to talk to the host.
- Slim base package with a `[shared]` extra for common plugin dependencies.
- Apache-2.0 license, public CI, and a documentation site including the plugin author guide and
  a rendered browser-contract reference.
