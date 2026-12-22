# Changelog

All notable changes to `3lc-compute-plugin-sdk` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.9.0] - Unreleased

One request model for a plugin's page, its job and its MCP tool (`tlc_plugin_sdk.request`,
`docs/mcp.md`): a plugin declares its job's fields once, and its page, its check, its job and the
Assistant's tool read them. Needs a Compute Service 1.4 or later; a page's newer parts name the Hub
version they need.

### Added

- **One model for what a job runs with.** A plugin declares a `RunRequest` subclass
  (`tlc_plugin_sdk.request`) as `ComputePlugin.request_model`: the job's fields, defaults, bounds and
  descriptions, closed to anything else. The SDK validates every run body with it before `run_job`
  and hands the result over as `ctx.request`; a body it refuses is the job's error, one line per
  field. The host's keys (`HOST_KEYS`, and every key starting with `_`) are removed first and can't
  be a request's fields. `POST /check` answers a body with `{"ok": true, "title": …, "facts": …, "page": …}`,
  the job's title-to-be and the plugin's `check(request)`, or with `{"ok": false, "problems": [{"field", "message"}], "facts": …, "page": …}`, so a page
  and the host can ask before a job runs. `facts` are what a person reads, on the page and on an
  approval's card; `page` is what only the page draws (`Checked(facts=…, page=…)`, a list to choose
  from, a name to suggest). `/check` is the worker's own only for a plugin with a request model. When a job starts, its `title` output is
  `request.title()` and its `request` output is the validated request. The plugin's page starts from
  it too: a field named as one of the model's properties gets its default and range (`minimum`,
  `maximum`, `maxLength`) where the markup sets none, before the page's scripts run.
  `PLUGIN_API.state.check(onVerdict)` gives the page that check of its form as it is edited (the
  problems as one sentence, each field named by its label, and a problem on one item of a list field
  by the list's), and `PLUGIN_API.state.start()` starts
  the job with the form. A request's text fields are taken without the spaces around them.
- **A page's start button needs no script.** The button marked `data-start` starts the plugin's
  job with the form, and stays disabled, with the reason as its title and in the element marked
  `data-start-why`, while a required field is empty, a field is not valid (the browser's own sentence
  led by the field's label: "Seed: Value must be greater than or equal to 0."), the plugin's check
  refuses the form, the check is being asked ("Checking…" when its answer takes more than a moment),
  or a start is under way; a refused start is a toast. An empty number field is
  left out of the body, so the model's default applies. The body carries the check's title, which
  names the job in the Queue from the moment it is queued. The Assistant reads what the button shows:
  its text, whether it can be pressed, and the reason it cannot.
- **A job says where it wrote.** `ctx.output("path", where)` reports the file or folder a job wrote
  (a path or a bucket URL): its card shows it with Copy, in place of an Open to the project, which
  doesn't hold the files. An older Hub draws the card without it, with Open to the project.
- **A field the job needs but the check doesn't.** `Field("", json_schema_extra={"start_only": True})`
  (or the sentence an empty one is refused with) is required by the schema and the tool, and the
  page's start waits for it; the check runs without it, so a page can show what it found before the
  field is filled, and `POST /check` refuses the form with the field's sentence beside the facts. A
  start refuses it empty (`validate_request(..., to_start=True)`).
- **A group of radios is a choice.** The start asks for an empty one by its fieldset's `data-needs`
  or "Choose <legend>", and a refusal names it by its legend, not by its first choice's label.
  `request_page_problems` checks a group's values against its field's `Literal`, as a select's
  options, takes a radio's or a checkbox's `value` as its choice, and reports a bare `checked`.
- **A path field from its markup.** An input marked `data-source="file"` (or `folder`, `any`; with
  `data-accept`, `data-upload`, and `data-source-output` for a Save dialog) gets the SDK's chooser
  around it once the page's scripts have run, with no script of the page's own: `/ui` adds the
  chooser's script to such a page, and a page that builds its chooser itself keeps its own. Options
  the page works out go in the input's `dataSource`. `Place` (`tlc_plugin_sdk.request`) types such a
  field: an absolute path or a bucket URL. `data_source_route_handlers(upload=False)` serves
  `/browse` only. `PLUGIN_API.lifecycle.onReady` runs what builds on the page's markup once its
  scripts have run.
- **Shared words and lists.** `tlc_plugin_sdk.request.TRY_AGAIN` ends a failure that is not the
  person's to fix; `tlc_plugin_sdk.words.count(n, "row")` and the page's `PLUGIN_API.words.count` say
  "1 row" and "1,204 rows"; `TableUrls` (`tlc_plugin_sdk.shared.tables`) is a list of table URLs that
  refuses a blank one with a sentence. `PLUGIN_API.state.set(name, value)` sets a field as a person
  would, so the page's drawing, the check and the start follow.
- **Fields per mode.** `json_schema_extra={"when": {"format": ["csv", "xlsx"]}}` on a request field
  names the modes that use it: a request drops it in other modes before it is validated, and the
  tool's description says when it applies. `"required_in_mode"` beside it requires it there. On the
  page, an element marked `data-modes="csv xlsx"` under one marked `data-mode-field="format"` shows
  only in those modes, and its fields are then neither sent nor waited for; what was typed in them
  stays. `request_page_problems` reports where the page's modes and the model's disagree.
- **A page's drawing from the check holds still.** An element marked `data-check-room` keeps its
  height while the check is asked, until the check accepts the form or nothing is asked
  (`data-check-room="answer"`: until any answer), and keeps one line's room while empty, as the
  `data-start-why` line does. `PLUGIN_API.state.check` hears `asking` beside a `null` verdict while
  an answer is on its way, and `state.checking()` says so; the page harness's `page.set(..., answered=True)`
  waits for the check's answer.
- **A list the check finds, ticked on the page.** A field marked `data-check-list="<key>"` (one name
  per line, a hidden `<textarea>`) is drawn by the runtime as the list in the check's `page[<key>]`:
  each item a name or `{"name", "kind", "ticked"}`, with Select all, Deselect all, the count, and its
  `placeholder` or "Loading…" while nothing is listed. Its value is the ticked names. The ticks
  belong to the fields `data-check-list-for` names: a new source starts from the items' defaults,
  the same source keeps its ticks, another source clears them at once, and a kept page gets them
  back. The start waits until one is ticked. `request_page_problems` reports a check list that is
  not a list field of the model, has no `id`, or names no field of the page as its source.
- **One job per item of a list: `data-start-each`.** A start button marked
  `data-start-each="<field>"` starts one job per item of that list field, in its order, each body
  holding that one item in the field's own shape (a list of one, or one line of a field that holds
  one item per line); one item or none is one job. A refusal stops the rest, and its toast says how
  many had started. The check and the tool take the whole list. `request_page_problems` reports a
  `data-start-each` that names no list field of the model, and `open_page(run_answer=[...])`
  answers the starts in turn.
- **A page opened for a table starts with it.** The tables a page is launched with, from the Hub
  or by a link that names them, go into its `<tlc-table-field>`s, in order, and those left over into
  its `<tlc-table-list>`, before its scripts run.
- **A page that takes several tables lists them.** The runtime defines the Hub's `<tlc-table-list>`
  (Hub 1.3, `TlcTableListElement`) in the frame: a row per table with its name, URL and row count,
  and a table field under the rows that adds one. It is a field of the page's form:
  `PLUGIN_API.state.values()` gives its URLs as a list, a kept page gets them back, a request
  model's `minItems` (`Field(min_length=2)`) becomes its `min`, and the start button asks to "Add a
  table" while a required list is empty and stays disabled while the list is shorter than `min` or
  names a table that no longer exists. `rowDetail` fills each row's own cell, and `missing` lists the
  tables the list marks "Not found", which the cell need not say again. In `open_page`,
  `page.set(selector, [url, ...])` sets a list.
- **Browse Tables marks tables.** `PLUGIN_API.pickers.table({tagged: [{url, label}]})` marks them
  in the picker, and a `<tlc-table-field>`'s Browse… sends the field's own `tagged`.
- **A plugin's page is the `ui.html` beside its module.** `get_ui_fragment()` reads it by default;
  it is no longer abstract.
- **A plugin tests its page, its job and its model with the harness.**
  `tlc_plugin_sdk.page_harness.open_page(harness)` opens the plugin's page in a browser
  (Playwright) on the packaged runtime, with the plugin itself answering its check and routes, and
  `page.hide()` / `page.show()` hide and show it as the Hub does a kept page;
  `PluginHarness.run_job(body)` runs a job as a worker does and returns its events;
  `harness.request_page_problems(plugin_dir)` says where a page, its request model and its tool file
  disagree; a page field named as a host key (`_config_id`) is the page's to send and the job's to
  read from `ctx.params`, never the model's.
- **`tlc_plugin_sdk.shared.tables`**: `open_table(url, field)` opens the table a request names or
  raises `RequestProblems` about that field; `table_label(url)` names a table for a job's title;
  `table_name(url)` is a table's own name, the last part of its URL, and `PLUGIN_API.format.tableName(url)`
  the same on a page; `TableName` is the type of a request field that names a new table (one name, never a path).
- **`PLUGIN_API.markdown.render(text, {copyAll})`**: Markdown as page elements, rendered by the Hub's
  own renderer, which comes with its libraries; what it supports is in `plugin-api.d.ts`. Optional:
  absent with a Hub that sends none.
- **A table a person follows as a link opens in the Hub's Lab.** `PLUGIN_API.labUrl(params)` is a
  table's or a run's address in the Lab, a Hub path (`/lab?…`) the runtime takes to the Hub like any
  other; '' from a Hub without a Lab or one that sends none, where a page falls back to
  `dashboardUrl`. `PLUGIN_API.markdown.render` links a table there, and to the Dashboard where the
  Hub has no Lab. Optional: feature-detect.
- **A refusal can carry what the check found.** `RequestProblems.one(message, field, facts={...})`;
  `/check` answers them as `facts` beside the problems, for the page to show.
- **A plugin can offer its operations as MCP tools.** `[mcp] tools` names a generated JSON document
  of `tlc_plugin_sdk.mcp.Tool`s; an `Operation` is the host's job or a plugin route. A request model
  with `tool` set is its plugin's job tool: `python -m tlc_plugin_sdk.mcp <plugin dir>` writes it
  (fields, the docstring as the description, and `jobOutputs`, the schemas of the outputs it names
  in `outputs`), and `stale_tools(plugin_dir)` keeps a test watching it; a plugin without a request
  model writes its tools document itself, and the generator leaves it as it is. Needs a Compute
  Service with MCP.
- **A plugin's lists, for the Assistant to query.** A plugin declares the lists its routes answer
  (`HubPlugin.lists`, of `tlc_plugin_sdk.mcp.PluginList`s and `ListColumn`s): each with its identity,
  its default columns, typed columns (`string`, `category`, `int`, `float`, `money` with its currency
  column, `bool`, `date`, as `hub.query` types a list's), the plugin's own `GET` route that answers
  its records, and scope columns, which the route takes as query fields. `python -m tlc_plugin_sdk.mcp`
  writes them to the document the manifest names as `[mcp] lists`, beside the tools document;
  `stale_lists(plugin_dir)` keeps a test watching it, and `load_lists` reads it without importing the
  plugin. A declaration that breaks a rule is refused with the rule. The route answers the records,
  a window of them with why (`partial`), or that it isn't ready or refuses the scope it was asked for
  (`docs/mcp.md`, "Lists"). A Compute Service that reads lists queries them; one that doesn't ignores
  the key and keeps the plugin's tools.
- **A page can offer its own commands to the Assistant.** `PLUGIN_API.tools.handle(name, spec, fn)`
  offers one, with a description and the JSON Schema of its arguments; the Hub lists it with the
  page and runs it in the person's tab when the Assistant asks, its arguments checked first. The
  answer is a JSON object, `{status: 'not_applied', message}` when it throws, and `call.current()`
  says whether the answer is still wanted (`timeoutMs`, at most 60 s). An answer may carry pictures
  for the Assistant to look at (`images`, PNG, JPEG or WebP). A page the Assistant opens is reported
  with the tools its scripts offered. Framed hosts.
- `ctx.request_host(operation, payload)` asks the host for a service through the job's own channel,
  for plugins the host grants `host_services`.
- **A plugin page's dropdowns filter, and a text field can suggest.** In a plugin page's frame, a
  `<select>` opens the Hub's list (`TlcPicker`, Hub 1.4), which has a filter box from 16 options and
  draws at most 200 rows. A text input with a `<datalist>` opens the same list as suggestions: an
  option's `label` is its hint and `data-group` its header, and `aria-busy` on the datalist says
  "Loading…". The guide also documents a radio group in a `.segmented-control`, drawn as its buttons,
  and `.plugin-license-note`, the card for a model's license.

### Changed

- The guide: a page lists its plugin's jobs with `<tlc-job-list>`, never a list of its own;
  `PluginJobs.watch(pluginId, onJobs)`, which the element is built on, is for a page that acts on
  its jobs.
- The guide: a hidden kept page lets go of heavy data and stops heavy work, and loads and draws
  them again when shown; a light heartbeat may go on (`docs/browser-runtime.md`, "Kept pages").
- A job that fails with a sentence worded from an exception (`ctx.fail` while it handles one) keeps the
  exception's type and the start of its message, on one line, among its log lines, which Details lists: a
  sentence that says only to try again no longer hides a cause the person can act on. The service's log has
  the traceback.

### Fixed

- A job a page starts no longer carries the project the page was opened in: the job starter
  (`PluginJobs.start`, `PLUGIN_API.state.start`) leaves the project to the Hub, which takes it from
  the job's tables first. A Split of a table of project B, started from a page opened in project A,
  listed under A.
- A stopped job is reported stopped, not failed, when it ends by raising: its host requests are refused
  once it is stopped, so a job waiting on the host when the stop came ended as a `RuntimeError`.
- A plugin page that grows no longer jumps sideways: its frame showed a scrollbar of its own until the
  Hub had sized it to the new height, which narrowed the whole page for a moment.
- `PluginConfigStore` takes a config's id only as a plain name: letters, digits, `_` and `-`. An id
  holding `../` read, wrote or deleted a `.json` file outside the plugin's folder, and a plugin's save,
  open and delete routes take the id from the request. `get_config` and `exists` now find nothing for
  such an id, `delete_config` and `update_last_run` change no file, and `save_config` refuses it with a
  `ValueError`. The ids the store assigns are plain names; a plugin's own fixed ids, such as a
  `PluginSettings` `record_id`, must be too.

## [0.8.0] - Unreleased

The infrastructure provider contract, generation 2 (`docs/provider-contract.md`): a typed,
vendor-neutral contract for nodes, deployments, storage and DNS. Needs a Compute Service 1.3 or
later.

A minor version, not a patch: an infrastructure plugin written against 0.7 needs porting to the
provider contract. Jobs and service plugins are unchanged; plugin pages gain kept pages.

### Added

- Shared boot helpers provide scrubbed progress and journal summaries, wheel selection, settings
  environment precedence, Retry-After parsing, script limits, and agent startup for existing machines.
- Provider conformance checks shared node scripts, exited-state restartability, and explicit storage
  probes. A missing access probe is reported as unverified.
- Providers declare separate exact environment names for node workers and storage-copy tools. Typed
  fields carry help links, host principals, per-method storage-location prompts, and location labels.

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
  (`Offer`) and `locations` describe what can be started where. A catalog may add up to six columns
  of its own (`Catalog.columns`), each `string` or `float` as `hub.query` types a list's columns,
  which its offers fill in `Offer.cells`; `TlcNodePickers.sizes` searches a `string` one and sorts a
  `float` one.
- A node nobody attends to ends itself. The `MACHINE` node layout always writes a terminate script:
  the provider's `terminate_command`, tried three times, then a power-off, so set your cloud's
  shutdown behaviour to remove a machine that powers off. A `CONTAINER` node's script runs your
  command alone: give one unless your platform removes a container whose process has ended. The
  script runs when the node is idle, when its boot fails, and when no agent answers 30 minutes
  (`node_boot.BOOT_DEADLINE_S`) after boot. The script sets `TLC_NODE_TERMINATE_CMD` itself and
  leaves out an `env` entry of that name. An agent that dies later, or a rebooted machine, has
  nothing that ends it.
- `NodeStateResponse.restartable`: for a node that reads `exited`, whether something will start it
  again and bring its agent back (no host starts an exited node, so a node only a person could start
  is `False`). A host deletes an unreachable `exited` node only on `False`, and keeps one on
  `None`. Conformance refuses `restartable` on a node that is not `exited`.
- `testing.assert_node_script(script, ends_itself=True)` checks a node script ends its node, and
  `check_provider(create_nodes=True, unattended_s=N)` waits up to `N` seconds for a node nothing
  talks to to end itself (run it against a real account before a release).
- Deployments: options, check, prepare, create, state, delete, retain, list and sweep, with the
  launcher's DNS zone written through `DnsFacet`. A deployment's machine boots from the SDK's
  `deployment_boot.render_deployment_script`. With `DeploymentStorage.central` the boot script
  writes neither the root nor the scan folders into the machine's environment, so the deployment's
  services read both from the Config Service as the deployment's own settings. With a root in an
  object store, the Object Service's bound then leaves out the core's default local root
  (`object_service_allowed_urls(default_root=False)`), and `central` without a Config Service
  bootstrap is refused (`InvalidBootInput`).
- `StorageLocationSchema.schemes`: every URL scheme a provider's deployments serve from its storage,
  `scheme` among them (`["abfss", "abfs"]`; default `[scheme]`). A host uses it to tell a location
  a deployment reaches from one in another store. Capabilities whose `schemes` name a scheme that is
  not a lower-case scheme name, name one twice, or leave out `scheme` are refused.
- `render_deployment_script(storage=...)` takes the storage schema your capabilities declare
  (`permissions.storage`, or `None` without an object store) and binds a full deployment's Object
  Service to its `schemes`, so what a deployment serves and what the provider declares cannot
  differ. `check_provider(create_deployments=True)` checks every deployment script rendered during
  the run against the declared schemes (`deployment_boot.rendered_scripts()` collects them), and
  `testing.assert_deployment_script(script, storage=...)` checks one script.
- Storage (`StorageFacet`): listing, create and delete, presign, object listing and delete,
  transfers and bundles, with `StorageCapabilities`, `StorageItem` (and its `access`),
  `StorageListing`, `Region`, `CreateStorageRequest`, `StorageDeleted`, `PresignRequest`,
  `PresignResponse`, `ObjectListing`, `DeleteObjectsRequest`, `TransferRequest` and
  `BundleRequest`. Every storage route needs a Connection. Transfers and bundles are served by the
  SDK over the registries the plugin returns from `transfer_registry(url)` / `bundle_registry(url)`,
  with ids validated centrally; their background work runs in the starting request's context, so it
  acts with that request's Connection. `BundleRegistry.start` names an unnamed archive after the URL
  it is given (`shared.storage_bundle.default_bundle_name`).
- Storage is of a kind the contract defines, `bucket` (addressed by URL) or `volume` (mounted on a
  node): `StorageKind` and `STORAGE_KINDS`. Capabilities that declare any other `storage.kind` are
  refused, so put your own word for it ("Azure storage container") in `label`. An item may leave
  `kind` empty, and the listing fills it from the listing's capabilities.
- `StorageFacet.named_storage(location)`: the storage listing adds the storage a Connection's
  installed storage rules name (every exact location, one without `*`) that the provider's own
  listing lacks, so a Connection whose credential may not enumerate storage still offers its own.
  `list_storage` lists and nothing more; it raises `PermissionDenied` when the account refuses the
  listing, and the route then answers the named storage alone, or says why there is none. The item
  is built from the location, with at most one best-effort read for a detail such as its region. A
  provider that declares `permissions.storage` must implement `named_storage` to pass conformance,
  which checks it answers the storage holding the schema's `example`, and that the listing and its
  items are of a kind the contract defines.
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
- **Kept pages.** A page asks the Hub to keep it with `[ui] capabilities = ["keep"]`: a Hub that
  keeps pages hides it while the person is elsewhere and shows it again as it was left, without
  loading it again. The frame runtime makes that page visibility: `document.hidden` and
  `visibilityState` say hidden while the Hub hides the page or the tab is hidden, and
  `visibilitychange` fires exactly when that changes (`docs/browser-runtime.md`, "Kept pages").
  Needs a Compute Service 1.3 or later, which passes the request on, and a Hub that keeps pages.
- **A kept page's form comes back.** When a kept page loads again all the same (a reload, the Hub
  ending it while hidden), the runtime fills its form in as the person left it, from what the Hub
  keeps for the browser tab: every field with a `name` or an `id`, except passwords, files, hidden
  inputs, buttons and fields marked `autocomplete="off"`. Each field it changes fires `input` and
  `change`, so the page's own logic follows. A Reset button in the page's shared heading
  (`.plugin-page-heading`), the same on every kept page, shows while the form differs from how the
  page started and starts it over. `PLUGIN_API.state.values()` gives any page's named fields as a
  run body, typed. The lint reports a kept page without the shared heading (`keep-without-heading`).
- **Back from another site, a plugin page is connected again.** A page the browser shows from its
  back/forward cache asks the Hub for a new port; its sockets close while it is away and connect when
  it is back, refreshing its jobs.
- **A page can list its plugin's jobs.** The Hub's `<tlc-job-list>` (Hub 1.3) runs in the frame
  and shows the plugin's jobs as the Queue does, kept current, under the title "Jobs" or the one its
  `heading` attribute gives. A job that failed or was cancelled has Open only when it reported a
  result (`ctx.result`), so a job reports its result as soon as it exists. For a list of a page's own,
  `PluginJobs.watch(pluginId, onJobs)` gives all the plugin's jobs once they are read, on each
  update and after a reconnect; a job `start()` starts is read in at once, and a job that ended
  stays ended. `PLUGIN_API.pluginId` names the page's plugin, `PLUGIN_API.jobs.mine()` gives the
  `owner` labels of the signed-in person's jobs, and `jobs.hidden()` and `jobs.hide(jobIds, hidden)` read
  and change which of the plugin's jobs the person hid from the job lists (a card's Hide), which the Hub
  keeps in the browser. The guide's "The page lists its plugin's jobs" replaces "The job page is a
  launcher".
- **A job says what it did.** `ctx.output(name, value)` reports a small, named JSON result (at most
  64 KiB) that the host keeps on the job record as `outputs`. `ctx.output("summary", {"message": …,
  "details": {…}})` is what the job's card shows once it has ended, on the page's job list and in the
  Queue: the message, with Details opening the details, the timing and the metrics. Details reported
  while the job runs open from Details after its progress label. A worker keeps each output's last value
  for a host that reconnects, as it does metrics.
  Needs a Compute Service 1.3 or later, which keeps the outputs.
- **A table field says when its table is gone.** The Hub's `<tlc-table-field>` (Hub 1.3) checks its
  table when a script sets its value (a kept page's form coming back, a table from the address) and
  when a kept page is shown again; when the table no longer exists it says so under the field, is
  invalid (`checkValidity()`, `validationMessage`) and fires `change`, so a gate reading it runs
  again. The frame's `TlcData` keeps its data readable while `invalidate()` and `load()` read it
  again, as the Hub's own does.

### Removed

- The unreleased transitional workspace interface, node workspace payloads, and their routes;
  deployments use the typed deployment contract.
- Unused `UV_INSTALL`, `CORE_PRERELEASES`, and node-renderer `extra_specs` exports. Deployment boot
  helpers still used by provider integrations remain available.

- `CapabilitiesResponse.extra`, `flavors` and `missing`; `CreateNodeResponse.worker_url_template`;
  `InfrastructurePlugin.preflight` and `GET /infra/preflight` (use `check_node`); the `gpu_type`
  alias of `node_type`.

### Fixed

- Explicit host wheel failures stop boot instead of selecting another build. Host secrets and
  undeclared inherited node controls are removed at launch boundaries.

- The data-source picker says why a provider's storage is missing: under the list it shows "Storage
  of <Connection> could not be listed." with the provider's reason.

## [0.7.0] - Unreleased

- An infrastructure plugin can act with a stored credential. A node can act on a `SECRET`
  Connection for a service the manifest declares: on the calls about that node the worker binds the
  Connection's binding (`current_connection()`), its use (`current_use()`) and its value
  (`current_credential(service)`), with no resolver to register. A `SECRET` binding without its
  value, or with a value granted for another Connection or service, answers 424.
  `CapabilitiesResponse.node_type_connections` names the Connection each node type acts on. Needs a
  Compute Service 1.3 or later.
- Add primary-table project transitions to the shared preset controller: derive the output
  project, retain same-project settings, reset defaults across projects with Undo, and preserve
  explicit saved setups. Scope drafts to the current source project and ignore stale/failed reads.
- Add `table_project_context` to obtain source identity from an opened 3LC table without row reads.
- Workers keep the output of PyTorch Inductor's compile workers (`TORCHINDUCTOR_WORKER_SUPPRESS_LOGGING=0`
  unless the environment sets it), so a compiler error under `torch.compile` reaches the worker's log
  instead of only an exit status.

- Linux/macOS workers support isolated job processes, with per-job cancellation and cleanup of
  child processes. The optional `prepare_job(ctx)` hook hands transient inputs from the serving
  worker to its job over private local IPC. Long-running services keep their shared runtime.

A minor version, not a patch: framed pages get a different `PLUGIN_API`. In particular,
`PLUGIN_API.compute` (an inline host's compute service) and `objects` are gone. Plugin pages
written for inline hosts need migrating.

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
  through `nav.go`, or `nav.open` for a new tab. In a frame it resolved against the compute service,
  which answered 404. `/api/` paths, `download` links and absolute links are left alone.
- Flow frames shrink after content collapses or is removed; measure the content root independently
  of the iframe viewport, including child margins and floats. Fill pages remain host-sized.
  The root's `flow-root` is a rule without specificity, so a `display` the page sets on the root wins.
- Node-access setup can carry a choice of node buckets: `ConnectionNodeAccess` answers the active
  `storage_access` rules and their `revision`, and `ConnectionCheckRequest` carries the reviewed
  `storage_access` and `expected_revision` on `POST /infra/connection/node-access`, so a provider
  applies exactly what an administrator reviewed and refuses a stale review.
- Document frame ownership, capabilities, errors, long-session recovery, migration,
  release gates and plugin-authoring agent workflows. Preserve worker recovery from 0.6.1.
- The data-source picker takes `mode: 'any'`, for an input that takes a file or a folder: a click
  on a file picks it, and "Select this folder" picks the folder shown. Since 0.6.0 a folder picker
  dims its files, so a field like COCO's annotations path (a JSON file, or a folder of them) could
  only pick a folder. An older SDK reads `'any'` as `'file'`.
- The guide's `PluginJobs.run` example no longer shows a cancelled job as a result: `onDone` fires
  for `cancelled` as well as `completed`, which the guide, the `onDone` declaration and the
  `job_tracker` docstring now say, with what a cancelled job's `run_url` means.
- Keep preset drafts scoped to their deployment, storage, project and launch inputs. External
  table/folder launches start a new modified default setup instead of restoring stale inputs.
- Save and explicitly restore complete setups. Add `update()` for Save changes and `submitted()`
  to clear an accepted job's draft without changing its saved preset.
- Open Save as in a themed naming dialog while keeping the preset bar stable, with keyboard
  dismissal, focus restoration and visible save errors.
- `config_store.config_root()` reads the `TLC_PLUGIN_CONFIG_DIR` environment variable, per call, after
  the in-process `CONFIG_ROOT` override and before `~/.3lc-plugin-configs`, so a host can give its
  workers their own saved-config root. A store under that root does not migrate a `legacy_dir`.

## [Unreleased]


### Added

- Worker `job_status_recovery` capability and authenticated `GET /jobs/{id}/status` for
  recovering generic progress and outcomes after a controller disconnect. A finished outcome
  is saved without granted credentials; a worker restarted mid-job reports interruption rather
  than claiming the job is still running. Disconnecting the event stream does not cancel work.

- Deployment placement discovery, actual placement and ingress metadata, launcher identity,
  optional detailed diagnostics, and structured bootstrap stages in the infrastructure contract.

- `tlc_plugin_sdk.shared.preset_ui`: the preset bar, `_tlcPluginPresets()`, one line at the top of a
  plugin's form. A select lists Default settings and the saved presets, each with a hint and its age;
  Save as… opens a prefilled name field in the bar (Enter saves, a taken name asks before replacing);
  the trash icon asks in the bar too; the selected entry gains "· modified" once the form differs
  from it. A preset is a template of the whole form, inputs included: picking one fills the form, only
  Save writes one, a run never does. A table the plugin was opened from replaces the inputs and stays
  while the page is open. The page opens as it was last left in this browser. The bar runs on the
  plugin's existing config routes, so saved configs appear as presets unchanged. It supersedes
  `shared.config_ui`'s config bar, whose Train saved into the selected config. Declared as
  `TlcPresetOptions` / `TlcPresetControl` in the contract; guide → "Presets".
- The preset bar deletes in the Hub's list where the Hub can (`TlcPicker.onRemove`): each saved preset
  has a trash button in the list, which deletes it at once and keeps the list open, and the bar is
  just `Preset [select] Save as…`. Elsewhere the trash beside the select deletes the selected preset,
  also at once. Each preset shows, as a muted hint, when it was last used for a run, else when it was
  saved. A `summary` may return a list of parts; empty ones are left out.
- The contract declares `TlcPicker.onRemove()`, and the guide's Dropdowns section the option
  attributes `data-hint` and `data-removable`. `remove.confirm` in `TlcPicker.open()` items is now
  optional: without it a row is removed at once.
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
  `TlcPicker.open()` shows it for other menus, with hints and removable rows. The guide's Forms
  section describes both, and `data-native-select`, which keeps the system menu.

### Fixed

- `PluginConfigStore.save_config` keeps a config's stored `created` and `last_run` when a save of its id
  leaves them out. The config pages never sent them back, so every save made an old config look new
  and unused.
- `PluginJobs.run` delivers a start the compute refused (a 409 with its reason, a 403, an unreachable
  service) to the card's `onError`, and resolves `{error}`. The Hub's `authFetch` rejects on an error
  status, and `run` had no handler for it: the refusal escaped as an unhandled rejection and the card
  showed nothing.
- Plugin workers no longer resolve multidict 7.2.0, whose stricter `CIMultiDictProxy` constructor made
  Litestar answer every request with 500; the release is excluded from the SDK's dependencies (7.2.1
  works again).

### Changed

- The author guide, README and agent guide describe the 1.2 line: the template and example repos,
  `min_service_version` as the service implementing the pinned SDK line, catalogs as configuration
  (`compute-service.plugins.catalog-urls` / `TLC_COMPUTE_PLUGIN_CATALOG_URLS`) with the `latest` tag,
  the `auth_exempt_paths` form, an empty feature-floor table, the current plugin roster, `PluginJobs`
  in place of raw sockets, and a "Testing a plugin" section on the harness, `JobContext` and the lint.
- The author guide's `PluginJobs` example keeps the job's id from `run()`'s start answer and cancels
  with it, and says why: the first `job_update` a page sees can come minutes after the start, because
  `queued` is lost while the socket connects. A Cancel that waited for an update had nothing to cancel
  (Bug 19085, in the Hugging Face and Example plugins). `run()` and `cancel()` say the same in the
  contract.
- The data-source picker (`shared.data_source_ui`) is a file chooser. A Location line names the place
  being browsed (a machine's folder, a bucket), as the Hub's dropdown when there are several; under it a
  path bar follows the browsing, from the place's root, with an arrow at its end that goes up (the `..`
  row is gone); only the rows scroll. A click opens a folder or picks a file; the arrow keys highlight a
  row, Enter opens a highlighted folder or picks a highlighted file, Backspace goes up and Escape closes.
  A file picker has no buttons: the click is the pick. A folder picker's footer holds Cancel and "Select
  this folder", in place of the per-row Select buttons and the breadcrumb's "Select This Folder"; its
  files are dimmed and cannot be picked, so a folder field no longer accepts a file. The rows stay while
  the next listing loads (fading when it takes a while), so opening a folder no longer flashes. A
  double-click in the empty field opens the chooser, as it does in `<tlc-table-field>`.
- An output field (`purpose: 'output'`) is a Save dialog: the footer has a name box, prefilled from the
  new `suggestedName`, and the pick is `<folder shown>/<name>`. A file output's Save adds the first
  extension `accept` names when the name has none, and a click on a file puts its name in the box
  ("Replaces <name>"); a folder output's box names a new folder under the one shown, or an existing one
  ("Adds to <name>"), and empty picks the folder shown. `mode`, `accept` and `suggestedName` may be
  functions, read on every open, and `_tlcBindDataSource` returns a handle whose `refresh()` reads them
  again while the chooser is open. Declared in the contract; guide → Forms → "Path fields".
- The contract documents that `PLUGIN_API.planRun` always resolves to a plan on a Hub 1.2 host and
  rejects when the run cannot be planned; the browser never sends `_alias_overrides`.
- Python 3.15 support. The supported range is `>=3.11,<3.16`, matching the core (3lc 3.5); the
  floor `3lc` build is the first with cp315 wheels.

### Changed

- `ConnectionBinding.configuration` transports installed configuration separately from identity
  metadata. Pending edits never ride this field. The verification contract uses an issued grant id.

### Added

- Documented capability negotiation for Connection configuration updates and prefix-preserving
  dataset locations, including the distinction between requested settings and trusted observations.

- `ConnectionCheckResponse` carries an optional `metadata` mapping: non-secret binding facts the provider
  read back from the account. The host forwards configuration observations for grant-bound
  validation by Config; it never patches them into writable metadata. A provider that reads none sends none; a host
  that predates the field ignores it.
- `WorkspaceRequest` carries the host's deployment DNS zone, `dns_zone_id` and `dns_zone_name`
  (a Route 53 hosted zone and its name), for a provider that gives a workspace a stable address and
  public names under that zone (`<deployment>.<zone>`, derived from the request's `name`) and removes
  them when the workspace goes. Both empty, the default, leaves the provider's own naming; a host
  that predates the fields sends none and a provider that predates them ignores them.
- `WorkspaceRequest` carries a workspace's Config Service identity for a provider that launches it
  through a Connection: `workspace_id`, `config_service_url` and the single-use `bootstrap_token`
  the machine redeems for its two service keys, plus `region` and `vpc_id` for where the stack goes.
  The token is scrubbed from the SDK's error answers like the node token. A host that predates the
  fields sends none; a provider that predates them ignores them.

### Added

#### Connections

- Providers can expose read-only node-access inspection and explicit setup through `ConnectionNodeAccess` and `connection_node_access`. Host-context preflight preserves older provider overrides.
- Connection diagnostics accept host project-root context through `ConnectionCheckRequest` and
  `connection_check_with_context`; existing `connection_check()` overrides remain supported.
- Connection verification may return per-operation diagnostic checks using the preflight check shape.
- Credential declarations accept an optional plain-text `value_hint`; the author guide describes
  how to explain the value the Connection form expects. The harness validates and preserves it.
- Jobs expose service-keyed tokens through `ctx.credentials`, `ctx.get_credential(service)` and
  `connections.current_credential(service)`, preserving the legacy singleton API and isolating
  credentials by job. Worker health advertises support for the multi-token wire contract.

#### Plugin pages

- **`PLUGIN_API.showResult(target, result, options?)` draws the Hub's result box.** It takes the
  `{success, message, details}` dict a run returns and draws the message, optional `extra` HTML and
  the details, with a close button (✕) that removes the box. Declared optional (`PluginResult`,
  `PluginResultOptions`): older frontends do not have it, so feature-detect.

### Changed

#### Data movement

- **The data-source picker says how a compute host offers folders.** When the run target is a
  compute host that reports no browse folders (`browse_roots: []`) and no bucket is listed, the
  empty panel names `TLC_DATA_SOURCE_ROOTS`, set on the compute host (for example `~`, or absolute
  folders separated by `os.pathsep`). An older host, which does not report `browse_roots`, and a
  node target keep the general wording.
- **A local source in a cloud project is refused with what works.** `register_alias` and the shared
  alias card no longer send the person to Storage, which cannot upload a machine's folder to a
  bucket: choose a local project location, or upload the folder to the bucket first (for example
  with `aws s3 sync`) and select the cloud source. The card's help line says the same.
- **One alias rule for tables written from a picked folder: `register_source_alias` /
  `register_run_alias`.** With the alias card's source root on a folder above the picked one, the
  rows keep the subfolders between them (`<TOKEN>/sub/a.jpg`) and the saved alias points at the
  source root, whether the run reads the data in place or from a copy that kept the layout; a copy
  that did not is refused before any row is written. The card now sends `alias_source_folder`
  (the folder its source field held), which the host never rewrites. `register_alias` is unchanged.

- Model checkpoints upload to cloud run folders through the supported URL write API, avoiding a failed upload and node-local fallback.

- **Reviewed project destinations stay consistent.** Run plans report their resolved root; preparation and submission refuse a changed destination and ask for a fresh review. Accepted jobs keep the stamped root through execution.

- **`shared.alias_override_ui`, the "Read this data from somewhere else for this run" card.** The Hub
  now plans a run's data and asks where anything the run target cannot reach is, on the compute host
  as on a node, so the card is redundant: drop it from your fragment. It stays importable and
  unchanged on older Hubs; on a Hub whose `PLUGIN_API` has `planRun`, `_tlcAliasOverrideHtml` returns
  `''` and `_tlcFetchAndPopulateOverrides` hides the card without fetching. Removed at 1.0.
- **The data-source picker's `mode: 'dir'` is a folder picker.** "Select This Folder" was drawn only
  for `mode: 'folder'`, so a plugin passing `'dir'` could not pick a folder; `'dir'` now means
  `'folder'`.
- **Manifest `[runtime] data_inputs` and `data_outputs`.** Dotted keys into the run body naming the
  data a run reads and the places it writes, for the host to plan and check against the run target.
  `harness.read_manifest()` validates both (`Manifest.data_inputs`, `Manifest.data_outputs`;
  `parse_data_keys()`) and refuses a wrong shape. See the guide's "Data inputs and run targets".
- **The data-source picker follows the run target** (`PLUGIN_API.getRunTarget` /
  `onRunTargetChange`). For a node run the first location is the node's own disk,
  labelled with the machine and offered folder, browsed through the host's `/api/infra/nodes/{id}/files`; the buckets follow,
  each saying whether that node can read it when its storage probe covers the bucket; there is no
  "This computer" and no Upload. Host and node folders follow the explicit operator browse policy;
  the compute URL affects the legacy display label, not permission to browse.
  A value the target cannot reach gets a note under the field (a folder picked on this computer and
  then a node chosen; a typed path the node's path check says is missing; a bucket the node cannot
  read). A Hub without `getRunTarget` gets the picker as before.
- Browser contract (`plugin-api.d.ts`): `getRunTarget()` returns `PluginRunTarget`, gaining the Hub's
  `label` for the target and a node's `files_root`; the optional `planRun?(body)` previews the host's
  data plan for a run body (`PluginRunPlan`, `PluginRunPlanRef`). The shared-widget globals are
  declared as shipped: `_tlcBindAliasAutoUpdate` with all six parameters, and
  `_tlcAliasReviewCopy`, `_tlcProjectLocationHtml`, `_tlcBindProjectLocation`, `_tlcGetProjectRoot`,
  `_tlcSelectedProjectRoot`, `_tlcDefaultProjectRoot`, `_tlcStorageOf`, `_tlcRootLabel`,
  `_tlcRunTarget` and `_tlcComputeIsHere`.
- **Alias portability and suggestions.** Suggested names follow the source root until edited (clear to reset). The shared card and registration reject local disk defaults for cloud projects before writes; a temporary local execution path with a durable cloud alias remains valid.
- **Alias settings describe the source; they do not relocate it.** The alias name and source root remain editable, with an always-visible mapping. Folder selections refresh the source immediately; manual edits and detected parent roots are preserved appropriately. Permanent transfers belong in Storage; temporary staging stays in the common run planner. Legacy copy helpers remain inert for older fragments.
- **Folder browsing is explicit.** The picker labels each offered folder with its machine. Host `/browse` requires configured roots and rejects paths outside them; unset or invalid roots no longer expose home. Update plugin workers and configure `TLC_DATA_SOURCE_ROOTS` when adopting this policy.


### Fixed

- **The data-source widget's bucket browse names its Connection.** The ``/api/infra/storage``
  listing tags each bucket with the Connection it was listed through; the shared widget now keeps
  that tag and forwards ``connection_id`` to the provider's ``/list`` route, so Browse… works on a
  host whose storage is reached through Connections (it used to be refused with "choose the
  Connection this location belongs to"). When a provider has several Connections, the Location
  dropdown shows the Connection name to tell twin buckets apart, and a provider stays listed even
  when one of its Connections' listings errored.

#### Connections
- A run body whose `_credentials` is `null` carries no service tokens, as when the key is absent,
  instead of being refused with 400.
- A legacy `_credential` that names no service is the job's single credential only
  (`ctx.credential`, no-argument `connections.current_credential()`), as on a credential route. It
  is no longer keyed under `""` in `ctx.credentials`, and no service lookup finds it; sending one
  beside a `_credentials` map is refused.
- `ctx.credential` and no-argument `connections.current_credential()` warn (`UserWarning`) when
  they are `None` because the job has tokens for several services, naming
  `ctx.get_credential(service)` / `current_credential(service)` instead. The author guide's token
  examples name the service, so a plugin with two declared services no longer fails on
  `current_credential().secret`.
- `ConnectionCheckResponse.checked` is documented consistently in the code and the guide: the
  verification steps that succeeded, in order.

### Added

- **`CreateNodeResponse.location`**: where a node lives, in the provider's words (a cloud region, a
  zone, a site). The host saves it on the node record and in its history, and the Hub shows it beside
  the node's type. Optional; `""` shows nothing.
- **`PLUGIN_API.mountNodes(element, options?)`** (optional bridge member). An infrastructure plugin
  page can draw the host's own node list for its provider: state, cost, startup history, auto-off,
  rename, Terminate/Dismiss and the provider's History ledger. It is the component the Hub's
  Deployments page draws, so provider pages stop carrying copies of it. Returns
  `{refresh(), destroy()}`. Feature-detect it; older hosts do not define it.
- **A route's granted token.** A route the manifest lists under `[runtime] credential_routes`
  receives the person's chosen SECRET Connection value from the host in the host-owned
  `x-tlc-bound-credential` header (`connections.BOUND_CREDENTIAL_HEADER`; the run body's
  `{connection_id, provider, secret}` shape). The worker's new `connections.credential_middleware`
  binds it around the handler with `bound_credential`, so `current_credential()` works in a route
  as in `run_job`, for that request only. A repeated or malformed header answers 400, a value its
  service cannot use 424.
  `connections.encode_credential()` builds the header value for hosts and tests.
- **Manifest `[runtime] credentials` and `credential_routes`.** `credentials = [{ service,
  required }]` names the services a plugin may be given a token for; `credential_routes` the
  custom routes that receive it (prefixes, `node_routes` rules). `harness.read_manifest()` validates
  both (`Manifest.credentials` as `CredentialRequirement`s, `Manifest.credential_routes`;
  `parse_credentials()` / `parse_credential_routes()`), and refuses routes without a service.
- **Services' environment variables, for a subprocess.** `connections.credential_environment()`
  returns the variables a service's tools read a token from — `huggingface` → `HF_TOKEN`, `wandb`
  → `WANDB_API_KEY` (`connections.ENV_VAR_BY_PROVIDER`), `kaggle`'s JSON value
  `{"username", "key"}` → `KAGGLE_USERNAME` + `KAGGLE_KEY`
  (`connections.ENV_VARS_FROM_JSON_BY_PROVIDER`; another shape is `CredentialUnavailable`, never
  quoting the value) — for a plugin to pass to a subprocess's `env`. The SDK sets none of them.
- **`PLUGIN_API.chooseCredential(service)` / `PLUGIN_API.credential(service)`** (optional bridge
  members): the host's Connection chooser for a declared service, and the remembered choice.
- **A job's granted token.** The host-owned run-body key `_credential`
  (`connections.CREDENTIAL_KEY`, `{connection_id, provider, secret}`) is popped by the worker and
  exposed for `run_job`'s lifetime as `ctx.credential` / `connections.current_credential()`
  (`SecretToken`, whose repr masks the value), restored afterwards
  (`connections.bound_credential`). `JobContext` gains the keyword `credential`.
- **A granted token never reaches the worker's environment.** `connections.bound_credential` (around
  `run_job` and a `credential_routes` handler) sets only the context variable behind
  `current_credential()` / `ctx.credential`; it writes no environment variable. `os.environ` is
  shared by every job and request in a worker, so a token there would be visible to a concurrent
  request with no Connection — another person's on a shared host — and used by any provider
  library reading its default environment. With nothing process-wide bound, jobs and requests with
  different tokens run side by side; pass the token to your library explicitly, or to a subprocess
  via `credential_environment()`.
- **`PLUGIN_API.createNode(providerId, request?, onNote?)`** (optional bridge member). An
  infrastructure plugin page's "Spin up" can run the host's node-create flow (missing settings,
  preflight, the Connection chooser, the create and its error dialog) instead of posting to
  `/api/infra/nodes` itself, so nodes created from a provider page act on a Connection like any
  other. Resolves the node, or `false`. Feature-detect it; older hosts do not define it.
- **What a Connection is used for, and a check of it.** The host-owned `x-3lc-connection-use`
  header (`CONNECTION_USE_HEADER`, `{resource_id, source_identity}`) reaches a resolver and the
  handler as `connections.current_use()` (`ConnectionUse`, or `None`); malformed answers 400. A new
  core route `GET /infra/connection/check` runs the plugin's `connection_check()` under the
  request's Connection (400 without one) and answers `ConnectionCheckResponse`
  (`identity`, `checked[]`); the default reports that the binding resolved.
- **`CapabilitiesResponse.requires_connection`.** A provider whose nodes act on an external account
  the request must name sets it; a host that takes its Connections from the Config Service refuses
  to create such a node without a Connection. Emitted only when true.
- **Facets: an infrastructure plugin opts into a surface by subclassing.** `StorageFacet`,
  `CatalogFacet`, `WorkspaceFacet` and the legacy `LegacyOwnerCredentialsFacet` are mixins next
  to `InfrastructurePlugin`; the base mounts each facet's routes and lists its id in the new
  `capabilities.facets` key (always emitted; `lists_workspaces` reads true for a provider with the
  workspaces facet). Storage transfers and bundles are served by the SDK over the registries the
  plugin returns from `transfer_registry(url)` / `bundle_registry(url)`, with transfer and bundle
  ids validated centrally; the legacy facet's sign-in and role-setup routes are mounted only when
  the plugin overrides the method. Request-carried legacy `credentials` / `provider_configs` reach
  a legacy-facet plugin through `tlc_plugin_sdk.infrastructure.legacy` (a request context, never a
  request field) together with the request's `owner` (`current_request_owner()`; also
  `CreateNodeRequest.owner` / `CreateStorageRequest.owner`); a plugin without that facet answers
  such a request 400, and a `credentials` that is not an object is 400 for every plugin.
- **The whole infrastructure wire is typed.** `tlc_plugin_sdk.infrastructure` is a package (same
  import path) whose dataclasses all carry `from_dict`/`to_dict`: `CreateNodeRequest` gains
  `storage_id` and a typed `workspace` (`WorkspaceRequest`) and a `to_dict`; `CreateNodeResponse`
  gains `services` and `managed_by` (and `agent_url` is optional: a workspace answers services);
  `NodeStateResponse` gains the `bootstrap_history` / `bootstrap_detail` / `bootstrap_failed`
  diagnostics and `NodeProviderState` the `pending` and `exited` states; `CapabilitiesResponse`
  gains `missing_fields`, `pricing`, `node_type_label`, `region`, `workspace_fields`, `storage`,
  `facets`, `lists_workspaces` and a `facets_reported` flag for hosts. New: `SettingsField`,
  `StorageCapabilities`, `StorageItem`, `Region`, `StorageListing`, `CreateStorageRequest`,
  `StorageDeleted`, `PresignRequest`, `PresignResponse`, `ObjectListing`, `DeleteObjectsRequest`,
  `TransferRequest`, `BundleRequest`, `GpuCatalog`, `CpuCatalog`, `Datacenters`,
  `WorkspaceInstance`, `WorkspaceListing`, `LoginDescriptor`, `RoleDescriptor`,
  `OwnerCredentialsDescriptor`, and `preflight_query()` for hosts. Optional keys are omitted when
  unset and the `gpu_type` / `gpu_types` aliases are kept on both sides. `InfrastructurePlugin`
  gains `node_diagnostics` (`GET /infra/nodes/{id}?diagnostics=true`), `secret_values`,
  `settings_view` and `implemented_facets`.
- **Errors people can read.** `tlc_plugin_sdk.infrastructure.errors`: `ProviderError` (502) and
  `InvalidRequest` (400), `NotFound` (404), `NotConfigured` (409), `NotSupported` (501). The route
  layer maps these, a validator's `ValueError`, `SettingsUnreadable` (409),
  `CredentialUnavailable` (424) and any other exception (502) to `{"detail": "<sentence>"}`,
  scrubbed of the plugin's secrets and the request's token and credentials — never an opaque 500.
- **`tlc_plugin_sdk.shared.settings`: a plugin's settings from one dataclass.**
  `PluginSettings(cls, plugin_id)` gives `load`, `save` (the merge rules every provider hand-rolled:
  secrets keep on `""` and clear on `"-"`, fields merged by annotation, `validate=`/`coerce=`/
  `clearable=` per field, a `normalise()` hook), `redacted`, `secret_values`, `missing_fields`,
  `readiness` and `field_view`; `secret()` and `option()` carry the prompt and merge metadata.
  Nested dataclass rows are re-hydrated on load, tolerating rows that predate a field. An
  infrastructure plugin that sets `settings = PluginSettings(...)` gets `GET/POST /settings`.
- **`tlc_plugin_sdk.infrastructure.testing`: the conformance kit.** `check_provider` /
  `assert_conformant` drive a provider through its routes in-process and report every check by
  group; the default run needs no cloud and no patched seam, `create_nodes=True` adds the node
  lifecycle and `live_storage=True` the object listing and a transfer dry-run. Also a CLI
  (`python -m tlc_plugin_sdk.infrastructure.testing <plugin_dir>`). `FakeProvider` implements every
  facet in memory as the reference implementation.
- **`InfrastructurePlugin.describe_error(exc)`**: the sentence an exception the provider did not
  word is answered with (502) on every SDK-mounted route — core, facet calls, catalogs, and the
  transfer and bundle registries' plan, start and status — and the error a registry's background
  job records (`TransferRegistry` / `BundleRegistry` take `describe_error=`; the routes supply the
  plugin's to a registry built without one, and coerce to text and scrub the answer of one built
  with its own; a registry never lets a describer's failure or non-text answer strand a job). The
  default is the exception's text scrubbed of `secret_values()`; the SDK scrubs the raw text and
  the hook's answer, then truncates, so an override must not truncate or re-encode; a hook that
  raises or answers `""` falls back to the scrubbed raw text. `scrub()` moves to `tlc_plugin_sdk.infrastructure.errors`
  (`routes.scrub` still imports).
- **`Conflict` (409)** in the provider error family: a request that clashes with the provider's
  state (a bucket that still holds data, credentials that did not work).
- **Emit-only `extra` on `PresignResponse`, `Region` and `StorageListing`**, as on `StorageItem`
  and `CapabilitiesResponse`: merged into `to_dict` first, a typed key that is set wins, `from_dict` leaves it
  empty; an explicit `None` in it is emitted as `null` (a presign's `cors`).
- `shared.storage_bundle.default_bundle_name(url)`: the archive name for a folder when none is
  given (the URL's last segment).
- `legacy.secret_credential_values(credentials, descriptor)` and `legacy.has_values(credentials)`.
- `tlc_plugin_sdk.harness.forward_for(harness)`: a host-shaped `forward(spec, method, path, ...)`
  over a harnessed plugin, so a host test can run its manager against real SDK routes;
  `PluginHarness.call` takes a raw `content=` body.
- Golden wire fixtures under `tests/fixtures/wire/`, recorded from the runpod, aws and azure route
  code: each parses with `from_dict` and re-emits with the recorded key set.
- The plugin guide's *Infrastructure plugins* chapter: the five-method minimum, the typed wire,
  the facets, identity (Connections first, the legacy context), settings from a dataclass,
  errors, testing, private routes and a checklist.
- **`CreateNodeRequest.project_storage`** (`ProjectStorage`: `project_root_url`, `project_scan_urls`): the
  deployment's node-reachable project storage the host sends on create, for a provider that scopes a
  node's storage credential. Empty from an older host.

### Changed

- **Requires the staged 3lc core.** The base requirement is `3lc[pandas]>=3.5.0.dev149866,<4.0.0`, locked to
  that build and resolved from the explicit `staging` index until the core is released on PyPI. A plugin locking
  against this SDK routes `3lc` to the same index (sources are not transitive). CI and the docs build read the
  index with the staging credentials, and CI also runs on `config-service-poc`.
- **`secret()` takes `label=""` by default.** An unlabelled secret is masked, redacted and
  scrubbed but never prompted for (not in `missing_fields` or `missing`), so it needs no
  `required=False`. Prompts follow the settings dataclass's field order.
- **An empty placement is emitted.** `GpuCatalog.placement` and `Datacenters.placement_effective`
  are `dict | None = None`: `{}` means anywhere and is on the wire; only `None` leaves the key out.
- **The bundle route leaves an unnamed archive to the registry.** It calls
  `registry.start(url=..., name=<the request's name or "">)` and `BundleRegistry.start` (whose
  `name` now defaults to `""`) names an empty one after the URL it is given, so a registry that
  normalises the URL first gets a default taken from the normalised URL.
- **Readable request credentials are no longer scrubbed from errors.** Scrubbing is fail-closed:
  every string value of a request's credentials is scrubbed except a key `credential_descriptor()`
  marks `secret: False` or one on the readable allowlist (`region`, `location`, `role_arn`,
  `start_url`, `tenant_id`, `client_id`, `subscription_id`, `account`, `resource_group`); a key
  the descriptor marks `secret: True` is always scrubbed. The descriptor is read only when an
  error is scrubbed. Settings secrets are scrubbed as before.
- **An empty request `credentials` object no longer hides a filled one.** The object with a
  non-empty value wins, top-level or under `workspace`; two filled objects that differ answer 400.
  An all-blank object alone is still passed on as given, so a provider can refuse a "use my account"
  request that carries no key instead of falling back to its own.
- **The conformance kit's legacy group reads `credential_descriptor()`** instead of demanding a
  top-level `credential_keys` in capabilities: the descriptor must name a key (top-level, an
  entered field, the sign-in's or the role's) and every key it emits must be on the capabilities
  answer.
- **`CreateNodeResponse` no longer carries `worker_url_template`.** A created node is reached by its
  `agent_url` alone: the host talks to the node agent, which proxies its traffic to the node's
  loopback-only workers. `CreateNodeRequest.ports` are the browser-facing app ports a provider
  exposes besides `agent_port`; worker ports are never exposed or listed.
- **Plugin guide: infrastructure plugins keep no project root, and a Connections section.** The
  guide says a provider reports no root (the host carries it in the job), and documents the
  `x-3lc-connection` seam for infrastructure plugins: `AMBIENT` never falls back to saved keys,
  other kinds resolve through `register_resolver`, 400/424 answers, and credential precedence.
- **The "Create project in" select takes its choices from the deployment, not the worker.** The
  host's configured root comes first (`GET /api/deployment/storage`, the root a run gets when
  nothing is chosen), then the deployment's other locations from `PLUGIN_API.data.getLocations()`;
  a location the deployment does not scan is offered with a note that the Dashboard will not list
  the project. The infrastructure plugin's bucket root is no longer asked for.
- `build_plugin_app` is typed to take any `HubPlugin` (it only ever used the `HubPlugin` surface),
  so infrastructure and service plugins type-check where they are served.
- Manual release workflows build POC artifacts by default and publish to the private
  CloudRepo `prereleases` repository only when requested. Build versions include the workflow
  attempt, so reruns do not try to overwrite an existing artifact.
- The staging publish reads the `CLOUDREPO_USERNAME` / `CLOUDREPO_PASSWORD`
  secrets in place of the `CLOUDREPO_*` names.

### Added
- **`ctx.project_root_url`: the project root a job writes to.** The host resolves it at submit and
  stamps it into the run body as `project_root_url` (exported as `PROJECT_ROOT_KEY`); a plugin that
  creates tables or runs passes it as `root_url` to the core library instead of relying on its
  worker's environment. A body from an older host falls back to the worker's own `tlc` root.

- **`tlc_plugin_sdk.connections`: the Connection a request acts on, resolved before the handler.**
  A host that authorized a plugin operation on a Connection sends its non-secret binding in the
  host-owned `x-3lc-connection` header (`{id, provider, kind, metadata}`); middleware every worker
  app now installs resolves it and exposes `current_connection()` / `current_credential()` for that
  one request (sync handlers in a thread included), then resets them. `AMBIENT` — use the
  deployment's own identity, never credentials saved in plugin settings — is resolved by the SDK
  to `Ambient`; other kinds by provider resolvers a plugin registers with `register_resolver`
  (e.g. `KEYLESS` → `AwsSession`). A malformed or repeated header answers 400, a binding the
  worker cannot resolve 424; a request without the header is untouched.
- **`tlc_plugin_sdk.harness`: run a plugin's routes in-process, without a compute service.**
  `PluginHarness` builds the same Litestar app a worker serves and calls it directly — no host,
  supervisor, socket or sign-in — for headless tests and smoke checks of a plugin's own routes
  plus `/health`, `/ui` and `/compute`. `PluginHarness.from_manifest(dir)` loads the plugin a
  `plugin.toml` / `[tool.tlc-compute]` manifest names (importing an uninstalled source checkout);
  `config_root=` points `PluginConfigStore` at a prepared settings directory for the harness's
  lifetime. The harness adds nothing to a request: identity and credentials are whatever the
  caller passes. Also a CLI: `python -m tlc_plugin_sdk.harness <plugin_dir> GET /infra/capabilities
  [--header NAME=VALUE]`.
- **Storage transfers refresh object discovery.** `TransferRegistry` now tells 3LC object
  discovery (`tlc.discovery.notify_write` / `notify_delete`) about every table, run and
  `.3lc.yaml` object a transfer wrote or removed, once the transfer has finished — done, failed
  or cancelled alike, and only for objects whose copy or delete actually succeeded — so the
  Object Service lists a moved project without a rescan. A notification that fails does not fail
  the transfer: the status payload gains a `warnings` list that says discovery could not be
  refreshed. Pass `notify_change=` to `TransferRegistry` to substitute or silence the
  notifier (tests do).
- `tlc_plugin_sdk.shared.storage_transfer.notify_storage_deletes(urls, removed_folders=...)`
  for a plugin that deletes raw storage itself: announces the deleted objects to discovery,
  collapsing everything under a fully removed folder into that one folder so no marker is
  written back inside a project that no longer exists. Returns the same warning strings.
- `CreateNodeResponse.hourly_rate` (`float | None`): a provider that knows the hourly price of
  the node it just created returns it here; the host saves it on the node record and the Hub
  shows it as the node's cost. Omitted from the wire body when `None`.
- Browser contract (`plugin-api.d.ts`): `getConfig("deployment_name")` returns the label the
  Hub shows for the deployment this fragment's compute service belongs to; the optional
  `nodeHourlyCost?(node)` renders a node record's saved (or browser-cached) hourly quote as a
  USD/hour label, or "Cost unavailable". Both are `''`/undefined on hosts that predate them.
- `CreateNodeRequest.compute_spec`: the host's requirement for the node agent's own
  distribution, an exact pin (`3lc-compute==1.2.0`) or a range (`3lc-compute>=1.2,<1.3`). A
  provider that installs the agent while creating a node installs it as one requirement; it is
  `""` when the host has nothing to say.

### Removed
- Python 3.10 support, which reached end of life on 2026-10-01. Python 3.11 is the minimum.
- `CreateNodeRequest.wheelhouse`, added earlier in this cycle and never in a release: a provider
  no longer ships a directory of wheels to a node or points the node's installs at one. Wheels
  for an unpublished build reach a node by the host's own channel to the node agent.
  `CreateNodeRequest.from_dict()` ignores a `wheelhouse` key from a host that still sends it.
- The worker's `GET /project-root` route from `data_source_route_handlers()`: the root a job writes
  to is the host's to say, and is carried in the run body.

### Fixed
- **Storage jobs keep the request's Connection.** `BundleRegistry.start` and
  `TransferRegistry.start` run their background work — the bundle's thread, a transfer's planning
  thread and each of its parallel copies — in a copy of the caller's context, so
  `connections.current_connection()` / `current_credential()` inside the provider calls are the
  starting request's. Before, those threads started with none, and a bundle or transfer started
  through a `KEYLESS` Connection fell back to the deployment's own identity or failed for want of
  a credential. `shared.aliases.copy_folder_to_url` likewise runs each parallel upload in the
  caller's context.
- `CreateNodeRequest.from_dict` keeps `idle_ttl_s: 0` (and negatives) — "never turn off on idle" —
  instead of reading it as 1800; only a missing, unreadable or non-finite value defaults.
- The worker no longer logs an `AttributeError` traceback at start-up for a plugin that
  subclasses `HubPlugin` or `InfrastructurePlugin` directly: `initialise_runtime` is a
  `ComputePlugin` hook, and is now only called when the plugin has it.
- A worker starts without a home directory. `config_store` no longer reads `Path.home()` at
  import, which on Windows raised when `USERPROFILE` was absent and killed every SDK-based worker
  at start-up. `config_store.CONFIG_ROOT` is now an override (`None` by default) and
  `config_store.config_root()` resolves `~/.3lc-plugin-configs` when a `PluginConfigStore` is
  built; without a home and without an override that raises `ConfigRootUnavailable` (a
  `RuntimeError`) naming `USERPROFILE` / `HOME`. `PluginHarness(config_root=...)` restores a
  `None` override on exit.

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
