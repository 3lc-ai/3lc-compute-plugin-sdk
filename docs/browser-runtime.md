# Plugin browser runtime

This guide describes the SDK 0.9.0 frame runtime and protocol 1. It supplements
[the Python author guide](plugin-guide.md) and the [typed API](api.md).
It requires a Compute host serving this SDK runtime and a Hub implementing the
frame bridge. Installing a newer SDK in a plugin alone does not upgrade the host.

## Ownership and trust

Compute serves the SDK's `shared.frame_runtime.frame_runtime_script()` asset.
The Hub embeds a sandboxed page on the Compute origin and supplies the plugin
fragment, theme, launch context and a private MessagePort. The runtime accepts
initialization only from the expected parent origin. It installs `window.PLUGIN_API`
before evaluating the fragment's scripts, in document order.

For inline assets, the frame normally does not fetch from the Hub's address.
Its `ready` message says `inlineAssets: 1`, and the Hub sends its own stylesheets and libraries as
text (`{css}`, `{js}`) instead of URLs. Chrome's Local Network Access blocks a
frame on a public Compute from loading files from a Hub on a private address,
such as an internal or on-prem Hub. Files from another origin (a font service)
still arrive as URLs. If an asset cannot be inlined, the Hub retains its URL as a
fallback; browser network policy may still block that fallback.

The Hub owns sign-in and all authorization decisions. The SDK provides convenience,
serialization and lifecycle handling; it is not an authorization boundary. Every
bridge operation must be validated by the Hub, and Compute must independently
validate the caller, plugin and resource ownership. Plugins never receive the Hub's
bearer token, password, signing keys or credential values. Credential selection
returns an identifier that a server-side operation can resolve with authorization.

This isolates plugin pages from the Hub origin. Plugins on one Compute origin still
share that origin and its browser storage; this is not mutual plugin isolation or
a sandbox for hostile Python. Python dependencies execute with worker permissions.
Do not store secrets in browser storage or treat manifest capabilities as proof of
server-side permission. Third-party scripts execute with the plugin's authority;
pin and review dependencies, avoid rendering untrusted HTML, and use `textContent`.
External network access remains subject to browser policy and deployment CSP.

## Shared styling

The Hub owns an ordered shared stylesheet manifest, used by both its template
links and frame initialization. It includes fonts, base and Neo design tokens,
plugin scaffolding, controls, connection indicators and node components; see the
[styling catalog](plugin-guide.md#why-the-shared-classes-are-available-no-import-no-build-step).
Protocol 1 delivers the same sequence as URL strings or inline `{css}` entries.
The runtime preserves that order and applies the initial theme and theme updates.
Plugins need no stylesheet imports and should not depend on asset URL paths.

Shared design CSS does not include Hub shell or page layout. The document canvas
stays transparent, while component surfaces remain themed. Hub body classes and
root inline styles are not forwarded. Use tokens and documented shared classes;
use `flow` or `fill` for sizing rather than assuming the Hub's viewport layout.

## Public API

Capture `const API = window.PLUGIN_API` inside your fragment. Prefer these names:

| Surface | Purpose |
| --- | --- |
| `http.request(url, options)` | Authenticated, host-mediated request to an allowed Compute route; returns a Response |
| `jobs.start/run/track/list/watch/on/connect` | Shared job lifecycle and subscriptions; automatically installed |
| `jobs.cancel(jobId)` | Cancel at once; resolves the compute's `{cancelled}` |
| `jobs.confirmCancel(jobId)` | The Hub's stop dialog; resolves what the person chose (`{status: 'dismissed'}` when they keep the job) |
| `jobs.mine()` | The `owner` labels the signed-in person's jobs carry, to show a job as theirs |
| `jobs.hidden()` | The ids of the plugin's jobs the person hid from the job lists, in this browser |
| `jobs.hide(jobIds, hidden)` | Hides the plugin's jobs from the job lists (`hidden` false: shows them again); resolves the hidden ids after |
| `pluginId` | This page's plugin id |
| `pickers.table(options)` | Browse Tables; URL or null on dismissal. `{tagged: [{url, label}]}` marks tables in it |
| `credentials.choose/remembered` | Select or recall a credential identifier, never a secret |
| `storage.choose/remembered` | Select or recall the keyless Connection jobs reach project storage through (`[runtime] storage_connections`) |
| `nodes.create/mount` | Host provisioning flow and frame-local node list |
| `nodes.catalog/locations/check` | A provider's create page asks its own provider, as a Connection: sizes, places and the check before a start. Infrastructure pages; feature-detect each |
| `connections.choose()` | The Hub's node Connection chooser: `{id, name}`, or null when closed; rejects `unavailable` or `busy`. Infrastructure pages; feature-detect |
| `intent.get/done` | What the Hub opened a create page for, and handing back the node it started. For a node to copy, `get()` carries `connection`: `{id, name}` to start with, or null or absent, where the page asks with `connections.choose()`. Infrastructure pages; feature-detect each |
| `run.plan/checkTable` | Host planning and table accessibility checks |
| `nav.go/open/onChange` | Host navigation, external link and unsubscribe-able navigation events |
| `nav.state` | Optional history updates; requires `history` capability |
| `nav.href` | The Hub address of this page with a given query: the link to share |
| `layout.mode` | `flow` (the frame grows with the page) or `fill` (`[ui] layout = "fill"`: the Hub sizes the frame, the page scrolls inside it) |
| `identity.name` | Optional display name; requires `identity:name` capability |
| `data` | Frame-local snapshot of the host's data catalog; load before synchronous getters |
| `ui.toast`, `format.date`, `format.tableName` | Presentation helpers; `format.tableName(url)` is a table's own name, the last part of its URL (Python: `shared.tables.table_name`) |
| `labUrl(params)`, `dashboardUrl(params)` | A table's or a run's address. `labUrl`: the Hub's Lab, a Hub path (`/lab?…`), for a link a person follows in the Hub; '' when the Hub has no Lab. Optional (SDK 0.9): feature-detect and fall back to `dashboardUrl`. `dashboardUrl`: the Dashboard, for an "Open in Dashboard" button |
| `ui.confirm` | The Hub's yes/no question, over the whole window; `busy` while another Hub dialog is open, `timeout` after 10 minutes (treat as Cancel) |
| `markdown.render(text, {copyAll})` | Markdown as a `div.tlc-md` to put in the page, as the Hub shows the Assistant's replies: never read as HTML; runs and Hub pages open in the Hub, tables in the Lab (in the Dashboard where the Hub has no Lab), and each address has a copy button. Optional: feature-detect |
| `libs` | Available shared libraries; check for null before using |
| `getRunTarget/onRunTargetChange` | Selected execution target and changes |
| `lifecycle.onDispose(fn)` | Register cleanup; returns unregister function |
| `lifecycle.onReady(fn)` | Once the page's scripts have run, before a kept form comes back (at once when added after): for what builds on the page's markup |
| `tools.handle(name, spec, fn)` | A command of this page for the Assistant, its arguments described by a JSON Schema; returns a function that withdraws it ([page tools](mcp.md#page-tools)) |

The `.d.ts` shipped in `tlc_plugin_sdk/contract/plugin-api.d.ts` is the precise
signature reference. `protocol` identifies the wire format; `frameVersion` identifies
the SDK runtime; `contractVersion` identifies the host-advertised contract. Feature
detect optional members. An unsupported operation must fail visibly, not fall back
to direct credential handling. `guide` and `location` are unavailable in this runtime.

Flat aliases such as `authFetch`, `navigate`, `showToast` and the injected
`window.PluginJobs` remain for existing plugins. New code should use the namespaces.
Temporary globals including `TlcData`, `CancelJob` and `openTablePicker` are migration
compatibility only. Never access `TlcApi`, `TlcAuth`, the parent DOM or Hub cookies.

## Requests, errors and capabilities

```javascript
const API = window.PLUGIN_API;
const controller = new AbortController();
API.lifecycle.onDispose(() => controller.abort());
try {
  const response = await API.http.request('/api/plugins/my-plugin/compute', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ greeting: 'hello' }), signal: controller.signal
  });
  const result = await response.json();
  output.textContent = JSON.stringify(result);
} catch (error) {
  if (error.code !== 'aborted' && error.code !== 'closed') {
    output.textContent = error.message;
  }
}
```

`timeout` is milliseconds. Without one, a request waits 10 s, and a request to a
`/api/plugins/` or `/api/infra/` route waits 120 s, as it does in the Hub: such a
route may wait on a cold worker, a first import, a run's planning or the cloud. Do not run
training inside a long HTTP request. Use background jobs. Errors have `code` and
`message`, and HTTP failures may include `status`. Handle rejection and restore
busy controls. `allowErrorStatus` lets callers inspect an HTTP error Response.
The `run.plan` and `run.checkTable` helpers (also named `planRun` and
`checkDataForRunTarget`) use the same 120 s infrastructure request window, plus
5 s for the bridge reply. They can inspect cloud tables before answering.

An abort or timeout ends the request/bridge wait; it does not promise to roll back
server work already accepted. Never automatically retry non-idempotent job starts
or provisioning after an ambiguous response; reconcile status first.

Own plugin routes are the default. Declare additional needs in the manifest:

```toml
[ui]
capabilities = ["calls:other-plugin", "history", "identity:name"]
```

A page laid out for a whole window, sized from `100dvh` or `innerHeight`, declares
`[ui] layout = "fill"`. The Hub then gives the frame the space below its header and the page scrolls
inside it; in the default `flow` layout the frame grows with the page, and those sizes would be the
frame's own height. The frame's address carries the Hub page's query and hash and follows them as
`nav.state` and Back/Forward change them, so `location.search` reads the current state. Build links
people open with `nav.href`, never from `location`.

Declare only necessary capabilities. They enable specific bridge operations, or (`keep`,
below) a way of being shown, never arbitrary proxying, credentials, socket emission or
authorization bypass. The host may still refuse the request based on identity, ownership
or deployment policy.

## Long-running jobs and reconnects

```javascript
const API = window.PLUGIN_API;
const namespace = '/my-plugin';
API.jobs.connect(namespace);
const existing = await API.jobs.list('my-plugin');
for (const job of existing) render(job);
const off = API.jobs.on(namespace, 'job_update', render);
API.lifecycle.onDispose(off);
// In an explicit Run button handler:
await API.jobs.run('my-plugin', parameters, {
  onUpdate: render, onDone: render, onError: render
});
// In an explicit Cancel button handler only:
await API.jobs.cancel(jobId);
```

A page that lists its plugin's jobs writes the Hub's `<tlc-job-list>`, never a list of its own
(the author guide, "The page lists its plugin's jobs"). The element is built on
`watch(pluginId, onJobs)`, which reads the jobs, follows their updates and reads them again after a
reconnect; a page calls it only to act on its jobs, such as drawing again what a job changed once it
has ended, not to list them.

`run` subscribes before starting and buffers events that arrive before the start
response. `track` and `on` return unsubscribe functions. Render by job ID and make
terminal rendering idempotent: list snapshots and live events can overlap. A
missing network update does not mean a job failed. Recover state with `list`.

The runtime obtains one-use, namespace-bound socket tickets through the Hub and
renews established connections in place, with jitter and transient retries. It
refreshes job snapshots after reconnect and gives concurrent live updates precedence.
Plugins use `API.libs.io` or the job helpers; never create their own ticket renewal
loop or put a bearer token in Socket.IO auth. An expired viewer lease may disconnect
the viewer, but must not cancel a running job. The worker owns job execution.

Back to the Hub from another site, the browser may show the page from its back/forward
cache instead of loading it again. The runtime connects it to the Hub again by itself: its
sockets close while the page is away and connect when it is back, which refreshes its jobs as
any reconnect does, and a theme or run-target change made meanwhile arrives as usual. A call
made in that moment waits for the Hub; one the Hub had not answered when the person left is
refused with `closed`.

Navigation, page disposal, browser sleep, socket disconnect, renewal failure and
closing the Hub are **not cancellation requests**. Dispose listeners, local timers,
observers and mounted widgets. Do not call `jobs.cancel` from cleanup, unload,
visibilitychange or error handlers. Register widget `destroy()` with `onDispose`.
A Python job must cooperate with explicit cancellation through `JobContext`, report
progress/results through the durable job lifecycle, and avoid tying task lifetime
to the HTTP request or socket lifetime. See the author guide for Python examples.

## Kept pages

A page may ask the Hub to keep it. When the person goes elsewhere in the Hub, a kept page
is hidden instead of unloaded; when they come back, it is shown again as they left it, with
its inputs, scroll position and running jobs, and without loading again.

```toml
[ui]
capabilities = ["keep"]
```

The Hub decides. `API.has('keep')` is true when this page may be kept. A Hub that keeps no
pages, and a Compute Service that does not pass the request on, leave the page loading
afresh every time, as before; nothing below happens then.

A kept page learns that it was hidden and shown again through page visibility, the web's own
signal: `document.hidden` and `document.visibilityState` say `hidden` while the Hub hides the
page or the browser hides the tab, and `visibilitychange` fires exactly when that changes.
The runtime's `whenVisible` polls pause on it. Refresh what may have changed meanwhile when
the page is visible again:

```javascript
const API = window.PLUGIN_API;
function onVisibility() {
  if (!document.hidden) refreshTables();
}
document.addEventListener('visibilitychange', onVisibility);
API.lifecycle.onDispose(() => document.removeEventListener('visibilitychange', onVisibility));
```

While hidden, the page keeps running: its jobs, sockets and timers go on, and it still hears
run-target and theme changes. What would reach the person waits: a question, a picker or a
chooser is refused with `busy`, as when another of the Hub's dialogs is open, and `nav.go`
is refused. Hidden is not a cancellation request: never cancel a job on `visibilitychange`.
The Hub may still end a hidden page (too many kept, the plugin updated, a sign-out); that is
an ordinary unload, and the page recovers its jobs with `jobs.list` when it loads again.

Because a hidden page keeps running, it should cost the person's machine next to nothing.
When it is hidden, let go of heavy data and stop heavy work; when it is shown, load and draw
them again, from the page's fields as after a reload. The same `visibilitychange` listener
does both. This is about heavy data only: thousands of a table's rows, embeddings, a large
point cloud, WebGL buffers and textures, a model loaded in the browser. A few images, a chart
or what the form shows are not heavy; keep them. Heavy work is an animation or
`requestAnimationFrame` loop, a worker computing, a timer that redraws. A light heartbeat may
go on while hidden: a small request now and then that keeps a session alive. A poll that only
refreshes what the page draws pauses while hidden, and the page refreshes when it is shown.

### The form comes back

When a kept page loads again all the same (a reload, the Hub ending it while hidden), its form
is filled in as the person left it. The Hub keeps the form for the browser tab, until sign-out.
The runtime does this for every field in the page with a `name`, or else an `id`, inside a
`<form>` element or not: inputs, selects, text areas and form-associated elements such as
`<tlc-table-field>` and `<tlc-table-list>`. What the page draws from its fields (a percentage
beside a slider, a bar) is not a field; it follows from them. It leaves out passwords, files,
hidden inputs, buttons, and any field marked `autocomplete="off"`; mark a field that way when its
value should not outlive the page.

After the page's scripts have run, each value goes back into its field, if the field still takes
it (an option that is gone, or a number out of range, leaves the field as the page set it; a table
list gets its list of tables back). Then each field that changed fires `input` and `change`, in the
form's order, so what the page works out from its fields (a total, a preview, a button's state)
follows without code of its own. A page that opens with a query (`?table=…`) starts from the
query, not from a form kept under another.

Name the fields after the run body's keys, and send the form as it is:

```html
<input type="number" name="seed" value="42">
```

```javascript
await API.jobs.run('my-plugin', API.state.values(), {onUpdate: render});
```

A page that sets a field from its own widget (a card that chooses a format, a chooser of its own)
calls `API.state.set(name, value)`: the field takes the value as a person's edit would
(a list, in a field that holds text, as its lines), then fires `input` and `change`, so the page's
drawing, the check and the start follow; it returns whether the value changed. `API.words.count(n, 'row')` says "1 row" and
"1,204 rows" for the page's lines.

`API.state.values()` gives the named fields (not the ones with only an `id`): a number for a
number or range input (an empty one is left out, so the request model's default applies), `true`/`false` for a single checkbox, the checked
values for several checkboxes of one name, the chosen value of a radio group (`null` when none),
the selected values of a multiple select, the URLs of a `<tlc-table-list>`, and the text of
anything else.

A plugin with a request model (see the plugin guide) checks the form before its job runs, and the
page's start button follows that check by itself:

```html
<button type="button" class="btn btn-primary" data-start disabled>Split Table</button>
<div class="text-sm text-muted" data-start-why></div>
```

The button marked `data-start` starts the plugin's job with the form. It stays disabled, with the
reason as its title and in the element marked `data-start-why`, while a required field is empty
(one the model requires, or marked `required`), a field is not valid (`checkValidity()`, with the
field's `validationMessage`: the browser's own sentence led by the field's label, one the page or a
component set itself as it is), the check refuses the form, or a start is under way. A start the
service refuses is a toast. The body carries the title of the check's verdict as `title`, unless the
form has a field of that name, so the Queue names the job from the moment it is queued. An empty table field asks for "a table", an empty table list to "Add a
table" ("Add two or more tables" when its `min` is 2), a group of radios in a `<fieldset>` for a
choice of its `<legend>` ("Choose Format", or the fieldset's `data-needs`), a box marked `required` to
be ticked ("Tick" and its label, the `<label>` around it, while it is unticked: the check is still
asked with it unticked), any other field for its label to be filled in; `data-needs` on the field
words it otherwise. A refusal names a radio group
by its legend too. A table list shorter than its `min`, or naming a
table that no longer exists, is not valid.

Marked `data-start-each="<field>"`, the button starts one job per item of that list field, each
with the rest of the form and that one item in the field's own shape: a list of one for a list (a
`<select multiple>`, a list component), one line for a field that holds one item per line (a
`<textarea>` a widget writes, which the model turns into a list). The jobs start in the field's
order; one item or none is one job with the form as it is. A refusal stops the rest, and its toast
says how many had started. The check and the tool still take the whole list, so a job imports
every item its body names and only the page splits a start. `request_page_problems` reports a
`data-start-each` that names no list field of the model.

Fields that only some modes use sit in an element marked with those modes, under an element that
names the mode field:

```html
<form data-mode-field="format">
  <select name="format">…</select>
  <div class="form-group" data-modes="csv xlsx">…the columns…</div>
  <p class="form-help" data-modes="yolo">A folder: the dataset's YAML, images and labels go in it.</p>
</form>
```

An element marked `data-modes` shows only while the mode field has one of its values, whatever
display the page gives it, and the fields in it are left out of `API.state.values()`, of the fields
the start waits for, and of the validity it checks. What a person typed in them stays, and is kept,
for when the mode comes back. Marks inside marks narrow: a field shows when every mark around it
holds. A `data-modes` with no `data-mode-field` around it is left to the page. The request model
names the same modes (`when`, in the plugin guide), and `request_page_problems` reports where the
page and the model disagree.

A page that shows what the check found listens to it, and one that starts its job another way
calls `start` itself:

```javascript
API.state.check(verdict => showFacts(verdict && verdict.ok ? verdict.facts : {}));
API.state.start().then(job => follow(job.job_id), error => showToast(error.message));
```

`check` posts the form to the plugin's `/check` when the page starts and again 300 ms after each
edit. The callback hears `null` while no answer holds for the form as it is (a field the model
requires is empty, other than one it marks start-only, an answer is on its way, the request failed), with a second argument, `asking`,
true while an answer is on its way, then the plugin's answer:
`{ok: true, title, facts, page}`, or `{ok: false, problems, facts, page, text}` where `text` is the
problems as one sentence, each field named by the `<label>` of its input, and `facts` is what the
check found on the way to refusing (often nothing). `facts` are what a person reads (the approval
card of an Assistant's call lists them too), `page` what only the page draws (a list to choose
from, a name to suggest). The page has one check, whoever listens:
a later listener hears the verdict that holds. `check` returns a function that stops its listener
hearing; the page's disposal stops the check. `checking()` says whether an answer is on its way.

While the check is asked, the start button waits, and after a moment its `data-start-why` line
says "Checking…". An element marked `data-check-room` keeps the height it had while the check is
asked, until the check accepts the form or nothing is asked; marked `data-check-room="answer"`, until
any answer. Empty, it and the `data-start-why` line keep one line's room. A page's drawing from the
check holds still with no script of its own. `start` runs the plugin's job with `API.state.values()` as its
body and resolves the service's answer (`{job_id, ...}`), or rejects with the reason the service
gave as the error's message.

A list the check finds, for a person to tick (a table's columns, a dataset's splits), is a field the
runtime draws. The check puts the list in its `page` data; the field that holds the ticked names,
one per line, names it:

```html
<label class="form-label" for="export-columns">Columns</label>
<textarea hidden id="export-columns" name="columns" data-check-list="table columns"
          data-check-list-for="table_url" data-check-list-item="column"
          placeholder="Choose a table to list its columns."></textarea>
```

`data-check-list` is the key of the list in the check's `page` (accepting or refusing): an array of
items, each a name or `{"name", "kind", "ticked"}`, `kind` a short word shown beside the name (a
badge marked `data-kind`, whose colours are the page's) and `ticked: false` for an item that starts
unticked. `data-check-list-for` names the fields the list is of, its source, and
`data-check-list-item` the word for one item ("column": "4 / 5 columns selected"). After the field
the runtime draws the items with their ticks, Select all, Deselect all and the count; the
`placeholder` while the check has not answered for the source and is not asked, "Loading columns…"
while it is asked, and "No columns found." for an empty list. The field's value is the ticked names.

The ticks belong to the source. A list for a new source starts with its items' defaults; while the
source stays the same, the ticks stay, less those the list no longer has, and an answer that lists
nothing leaves the list drawn. Another source clears them at once, so they are never sent with it,
and a source chosen again starts over. A kept page gets its ticks back with their source (kept in a
field of their own, `<id>-for`, never sent). While a list is drawn and nothing in it is ticked, the
field is not valid: "Tick at least one column to enable Export." Its drawing holds its height while
the check is asked, as `data-check-room="answer"` does. `request_page_problems` reports a check list
that is not a list field of the model, has no `id`, or names no field of the page as its source.

### Reset

A kept page gets a Reset button in its heading, the same on every page: put the page's title in
the shared heading, as every page should.

```html
<header class="plugin-page-heading">
  <h1>Split table</h1>
  <p>Divide a table into train, validation and test sets.</p>
</header>
```

The button shows while the form differs from how the page started. It clears the kept form and
loads the page again, as it was when the person first opened it; running jobs are left alone.
The page writes no code for it. `python -m tlc_plugin_sdk.lint` reports a page that asks for
`keep` and has no shared heading (`keep-without-heading`).

## Migration and release checklist

1. Upgrade and test the Compute runtime and compatible Hub bridge together. Upgrade
   the plugin's SDK dependency and regenerate its lockfile with the approved index.
2. Replace host globals and flat aliases with the namespaced API. Remove manual
   `job_tracker_script()` injection when requiring the new runtime; legacy injection
   is idempotent while migrating. Do not bundle a second frame runtime in a plugin.
3. Declare cross-plugin/history/identity capabilities, handle refusals, and use
   supported navigation. Verify frame styles in both themes and external links.
4. Register all local cleanup; preserve jobs on teardown. Test returned-to-page
   recovery, reconnect, renewal failure and expiry, and explicit cancellation separately.
5. Build the SDK wheel and assert it contains the runtime and type assets. Run
   Python tests, type checking, browser contract tests and host integration tests.
   Exercise concurrent renewal while jobs remain running, and an actual long soak
   before production rollout. A simulated clock test is not an overnight soak.
6. Publish the SDK artifact before releasing consumers that require it. Temporary
   Git revision pins in development must be replaced with a published compatible
   dependency before packaging/releasing consumers.

## Troubleshooting

- No API or blank page: inspect frame initialization, parent origin allowlist,
  protocol compatibility and script loading. Do not weaken origin validation.
- Refused route: check own-plugin path, manifest capability and server permission.
- No live updates: verify the namespace, compatible Socket.IO library and ticket
  renewal; recover the durable list. Do not restart the job as a reconnect strategy.
- Missing helper: check the **host's** runtime version, not only the plugin venv.
- Lost connection during start: inspect the job list before offering a retry.
