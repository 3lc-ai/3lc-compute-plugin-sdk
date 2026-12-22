// Copyright 2026 3LC Inc.
// SPDX-License-Identifier: Apache-2.0
//
// The browser-side plugin contract. The framed runtime's namespaces (http, jobs, ...) ship in
// 3lc-compute-plugin-sdk 0.7.0; a page checks `PLUGIN_API.protocol` before using them.
//
// This file DECLARES the JavaScript surface a plugin's `ui.html` programs against.
// It does not implement it:
//
//   * `PLUGIN_API`, `TlcApi`, `TlcData` are IMPLEMENTED by the 3LC Hub frontend,
//     which builds `window.PLUGIN_API` when it mounts a plugin fragment.
//
//   * `window.PluginJobs` SHIPS FROM THIS PACKAGE: it is the
//     injectable client in `tlc_plugin_sdk.shared.job_tracker`
//     (`JOB_TRACKER_JS`), auto-injected by the host's `/ui` handler (and idempotent
//     if a plugin also injects it by hand). It is NOT part of the host bridge — it
//     is layered on top of `PLUGIN_API`.
//
// One contract axis: this browser surface and the Python surface share the single
// `SDK_CONTRACT_VERSION` (the package version); the host compares compatibility on
// MAJOR.MINOR. Bump the package version when this surface changes.
//
// USAGE from a plain-JS `ui.html` (no build step):
//
//   /// <reference types="3lc-compute-plugin-sdk/contract/plugin-api" />
//   // (the on-disk dir is the IMPORT name `tlc_plugin_sdk`; a `/// <reference
//   //  types>` resolves via typeRoots, not jsconfig `paths`.)
//   // or by relative path to this file:
//   /// <reference path="../contract/plugin-api.d.ts" />
//
//   var API = window.PLUGIN_API;          // typed
//   if (!API.protocol) { /* an inline Hub: say it needs updating */ }
//   API.http.request('/api/plugins/x/compute');
//   API.jobs.run('my-plugin', { table_url: url }, { onDone: function (job) {} });

// ── Object / Compute service method bags (TlcApi) ──────────────────────────────

/**
 * An inline host's `PLUGIN_API.compute` (before SDK 0.7): only `getHealth()` (GET /health).
 * A framed page has none; it uses `http.request`.
 */
export interface TlcComputeService {
  getHealth(): Promise<object>;
}

/**
 * An inline host's `PLUGIN_API.objects` (before SDK 0.7). A framed page has none.
 * All methods go through `authFetch` against the object-service URL; object URLs
 * are encoded via `TlcApi.encodeObjectUrl`.
 */
export interface TlcObjectService {
  getStatus(): Promise<object>;
  getTableIndex(): Promise<object>;
  getRunIndex(): Promise<object>;
  getConfiguration(): Promise<object>;
  getObject(objectUrl: string): Promise<object>;
  deleteObject(objectUrl: string): Promise<Response>;
  patchObject(objectUrl: string, patchData: object): Promise<object>;
  reindex(force?: boolean): Promise<object>;
}

/** Custom non-standard fetch options layered on top of the standard `RequestInit`. */
export interface PluginFetchOptions extends RequestInit {
  /**
   * Abort the request after this many milliseconds (default 10000, or 120000 for
   * a `/api/plugins/` or `/api/infra/` route). Custom,
   * non-standard option — deleted before the underlying `fetch()` call. Ignored
   * when the caller supplies its own `signal`.
   */
  timeout?: number;
  /**
   * When true, resolve with the `Response` on a non-ok HTTP status instead of
   * rejecting — the caller inspects `response.ok` / `response.status` itself.
   * Custom, non-standard option — deleted before the underlying `fetch()` call.
   */
  allowErrorStatus?: boolean;
}

// ── TlcData (cached project/table/run indexing tables) ─────────────────────────

/**
 * The root a project lives under (the Object Service's project root or one of
 * its scan URLs). Resolved by the frontend from `api://Configuration` plus the
 * object URLs themselves; hosts predating SDK 0.2 never set it, so
 * treat every location member as optional.
 */
export interface TlcDataLocation {
  /** The root URL as configured or inferred (e.g. "s3://bucket/projects"). */
  root: string;
  /** Canonical prefix (file:// stripped, one trailing slash) — use for equality tests. */
  key: string;
  /** URL scheme: 'file', 's3', 'gs', ... */
  scheme: string;
  /** Short display name: alias name > bucket/last path segment > 'Local'. */
  label: string;
  /** True for the Object Service's primary project root. */
  is_default: boolean;
  /** True when `label` came from a configured alias. */
  is_alias: boolean;
}

/** Per-location slice of a project's contents (a project can span several roots). */
export interface TlcDataProjectLocation {
  location: TlcDataLocation;
  table_count: number;
  run_count: number;
}

export interface TlcDataProject {
  project_name: string;
  table_count: number;
  run_count: number;
  dataset_count: number;
  last_modified: number;
  /** Locations this project's contents resolve to. Absent on hosts predating SDK 0.2. */
  locations?: TlcDataProjectLocation[];
}

export interface TlcDataTable {
  url: string;
  project_name: string;
  dataset_name: string;
  table_name: string;
  row_count: number;
  created: string;
  description: string;
  type: string;
  is_url_writable: boolean;
  input_table_urls: string[];
  /** Root this table lives under; null if unresolvable. Absent on hosts predating SDK 0.2. */
  location?: TlcDataLocation | null;
}

export interface TlcDataRun {
  url: string;
  project_name: string;
  run_name: string;
  status: string;
  status_code: number;
  created: string;
  last_modified: string;
  description: string;
  constants: object;
  metrics: any[];
  is_url_writable: boolean;
  /** Root this run lives under; null if unresolvable. Absent on hosts predating SDK 0.2. */
  location?: TlcDataLocation | null;
}

export interface TlcDataSummary {
  project_count: number;
  table_count: number;
  run_count: number;
}

/**
 * The global `TlcData` helper (cached indexing tables). Referenced from
 * `PLUGIN_API.data`. Implemented by the frontend (data-helpers.js).
 */
export interface TlcData {
  /** Fetch and cache both indexing tables; dedupes concurrent callers; refetches when stale. */
  load(): Promise<void>;
  /** Mark the cache stale so the next `load()` refetches; old data stays readable until replaced. */
  invalidate(): void;
  /** Raw rows from the cached TableIndexingTable response. */
  allTableRows(): object[];
  /** Raw rows from the cached RunIndexingTable response. */
  allRunRows(): object[];
  /**
   * Map a run status code to a name ('completed','empty','running','collecting',
   * 'post_processing','paused','cancelled', else 'unknown').
   */
  runStatusName(statusCode: number | null | undefined): string;
  /** Per-project rollup from both indexing tables, sorted by last_modified descending. */
  getProjects(): TlcDataProject[];
  /** Tables (optionally filtered by project), with table_name derived from the URL. */
  getTables(projectName?: string): TlcDataTable[];
  /** `getTables()` grouped by dataset_name ('(ungrouped)' when none). */
  getTablesByDataset(projectName?: string): { [datasetName: string]: TlcDataTable[] };
  /** Runs (optionally filtered by project), with run_name derived from the URL and status mapped. */
  getRuns(projectName?: string): TlcDataRun[];
  /** Dashboard summary counts. */
  getSummary(): TlcDataSummary;
  /**
   * Resolve which root an object URL lives under (longest-prefix match against
   * configured roots, falling back to inference from the URL structure).
   * Absent on hosts predating SDK 0.2 — feature-detect before calling.
   */
  resolveLocation?(url: string, projectName?: string): TlcDataLocation | null;
  /**
   * All locations relevant to this install: configured roots plus roots inferred
   * from the loaded data. Absent on hosts predating SDK 0.2.
   */
  getLocations?(): TlcDataLocation[];
}

// ── Optional vendored third-party libs ─────────────────────────────────────────

/**
 * Third-party libraries pulled from `window` if the host loaded them, else `null`
 * per key.
 *
 * Stability tiers (frozen contract):
 *   * `io` (socket.io client) — STABLE: the job-tracker channel rides it; the only
 *     `libs` member a plugin may depend on.
 *   * `Chart`, `cytoscape`, `html2canvas`, `PptxGenJS` — BEST-EFFORT: exposed for
 *     convenience, may be swapped/removed without a contract bump. A plugin that
 *     needs one should be prepared to vendor its own.
 */
export interface PluginLibs {
  /** socket.io client (STABLE). */
  io: any | null;
  Chart: any | null;
  html2canvas: any | null;
  PptxGenJS: any | null;
  /** Best-effort — and always `null` on the plugin page: the host does not load
   *  cytoscape into a plugin fragment, so a plugin that needs it must vendor its own. */
  cytoscape: any | null;
}

// ── TlcLocation (shared location renderers) ─────────────────────────────────────

/**
 * The global `TlcLocation` helper: shared renderers for project locations.
 * Referenced from `PLUGIN_API.location`. Implemented by the frontend
 * (location.js). Every renderer returns '' when the install has a single root
 * (`isMultiRoot() === false`), so output can be concatenated unconditionally.
 */
export interface TlcLocationApi {
  /** True when the install has more than one known root. */
  isMultiRoot(): boolean;
  /**
   * True when the given rows (each optionally carrying `.location`) span more than
   * one root — the per-row chip rule (spread *within the shown list*, so a chip is
   * hidden when every visible row lives under the same root).
   */
  rowsSpanLocations(rows: Array<{ location?: TlcDataLocation | null }>): boolean;
  /** Inline SVG string: folder glyph for 'file', cylinder for bucket schemes. */
  iconSvg(scheme: string): string;
  /** Display form of a location label: left-ellipsized past 20 chars so the distinctive tail survives. */
  shortLabel(label: string): string;
  /** Small chip (icon + label, root in tooltip) for one location; '' when hidden. */
  chipHtml(loc: TlcDataLocation | null): string;
  /** Chip for a project rollup: its location, or "N locations"; '' when hidden. */
  projectChipHtml(project: TlcDataProject | null): string;
  /** Muted mono path line for project cards; '' when hidden. */
  pathLineHtml(project: TlcDataProject | null): string;
}

// ── PLUGIN_API — the single host -> fragment bridge ────────────────────────────

/** Launch context: what the user launched the plugin against. */
export interface PluginContext {
  /** Selected resource kind ('run','table',...) or `null` when launched bare. */
  resourceType: string | null;
  /** Selected 3LC object URLs (default `[]`). */
  resourceUrls: string[];
  /** Launch project name ('' when none). */
  projectName: string;
}

export interface PluginGuideTip {
  id: string;
  target: string;
  title: string;
  body: string;
  task?: string;
  experience?: string;
}

export interface PluginGuide {
  readonly version: 1;
  register(tips: readonly PluginGuideTip[]): void;
  complete(tipId: string): void;
  dispose(): void;
}

/** Where jobs from this page run: the host-owned "Run on:" choice (`PluginApi.getRunTarget`). */
export interface PluginRunTarget {
  /** `'local'`: the compute host's own workers. `'node'`: a remote node. */
  target: 'local' | 'node';
  /** The node's id, for a node target. */
  node_id?: string;
  /** False while a chosen node's worker is still being prepared. */
  ready: boolean;
  /**
   * The Hub's name for the target: the node's label, or its name for the compute host
   * ("This machine", "Your deployment (…)"). Absent on older frontends.
   */
  label?: string;
  /** The node's stage/write folder, when the host knows it. */
  files_root?: string;
  /** Explicit folders offered by this machine; [] means none, absent means older host/agent. */
  browse_roots?: string[];
}

/** One piece of data a planned run reads or writes (`PluginRunPlan.refs`). */
export interface PluginRunPlanRef {
  /** `"alias:<TOKEN>@<source>"` or `"field:<dotted key>"`. */
  id: string;
  kind: 'alias' | 'field';
  /** The alias token, for an alias ref. */
  token?: string;
  /** The dotted run-body key, for a field ref. */
  field?: string;
  /** Every table that uses this ref, for an alias ref. */
  tables?: string[];
  /** Where the data resolves today: a bucket URL, a path on the host or the node, or ''. */
  source: string;
  where: 'bucket' | 'host' | 'node' | 'web' | 'missing';
  /** How the run gets it: as it is, a choice to make, a sync to the node, a path to ask for, or not at all. */
  reach: 'in_place' | 'choose' | 'sync' | 'ask_path' | 'refused';
  /** The answers the Hub may offer: a subset of `stream`, `copy`, `on_node`, `path`. */
  options: Array<'stream' | 'copy' | 'on_node' | 'path'>;
  bytes?: number;
  digest?: string;
  already_staged?: boolean;
  node_path?: string;
  /** A sentence for people. */
  detail: string;
}

/** What the host says a run's data needs before it can run on the current target (`PluginApi.planRun`). */
export interface PluginRunPlan {
  /** Resolved destination at review time; optional on older hosts. */
  project_root_url?: string;
  target: { kind: 'host' | 'node'; node_id: string; label: string };
  refs: PluginRunPlanRef[];
  /** Sentences for what cannot be crossed (e.g. a host folder on a node run). */
  boundaries: string[];
  warnings: string[];
  /** No boundary, and no ref that needs an answer. */
  ready: boolean;
  legacy: boolean;
}

/**
 * A finished action's result as `PluginApi.showResult` draws it: the dict a plugin's run or
 * route already returns. Other fields (`table_url`, `project_name`, ...) are allowed and ignored.
 */
export interface PluginResult {
  /** True draws the success style; false or absent draws the error style. */
  success?: boolean;
  /** The one-line outcome, shown in bold. */
  message?: string;
  /** Drawn under the message as `key: value` pairs (objects as JSON); null/undefined values are skipped. */
  details?: Record<string, unknown> | null;
  [key: string]: unknown;
}

/** The plugin's check of its page's form (`PluginApi.state.check`). */
export type PluginCheckVerdict =
  | { ok: true; title?: string; facts?: Record<string, unknown>; page?: Record<string, unknown> }
  | {
      ok: false;
      problems: { field?: string; message: string }[];
      text: string;
      facts?: Record<string, unknown>;
      page?: Record<string, unknown>;
    };

/** One field's value in `PluginApi.state.values()`. */
export type PluginFieldValue = string | number | boolean | null | Array<string | number | null>;

/** Options for `PluginApi.showResult`. */
export interface PluginResultOptions {
  /**
   * HTML drawn between the message and the details: "View in Project" links, follow-up buttons,
   * guidance. Inserted as HTML, so escape every value you interpolate.
   */
  extra?: string;
  /** False leaves out the close button. Default true. */
  dismissible?: boolean;
}

/**
 * The single host -> fragment JS contract. The frontend injects this as
 * `window.PLUGIN_API` when it mounts a plugin fragment; a fragment should reach
 * for nothing else. Many plugins alias it: `var API = window.PLUGIN_API`.
 */
export interface PluginApi {
  /**
   * Frame protocol (independent of SDK package version). Set in framed hosts only; the namespaces
   * below that say "framed hosts" exist exactly when it is, so check it once before using them.
   */
  protocol?: number;
  frameVersion?: string;
  /** This page's plugin id, as `PluginJobs` and the run route take it. Framed hosts (SDK 0.8). */
  pluginId?: string;
  /**
   * Whether the Hub granted a capability: the default calls, and those the manifest's `[ui] capabilities`
   * asked for (`history`, `identity:name`, `calls:<id>`, `keep`). `keep`: the Hub may hide this page while the
   * person is elsewhere and show it again; the page sees that as `document.hidden` and `visibilitychange`.
   */
  has?(capability: string): boolean;
  /**
   * `onDispose(callback)`: runs when the page goes; returns a function that takes it back. `onReady(callback)`: runs
   * once the page's own scripts have run, before a kept form comes back (at once when added after), for what builds
   * on the page's markup: the SDK's chooser around an input marked `data-source`.
   */
  lifecycle?: { onDispose(callback: () => void): () => void; onReady?(callback: () => void): void };
  /**
   * Words a page's lines share. `count(n, word, plural?)`: n and the word, in the plural unless n is 1 ("1 row",
   * "1,204 rows"; `plural` when it isn't the word and an "s"), as `tlc_plugin_sdk.words.count` says it in Python.
   */
  words?: { count(n: number, word: string, plural?: string): string };
  /**
   * The page's form. `values()`: its fields that have a `name`, by name, as a run body: a number for a number or
   * range input (null when empty), a boolean for a single checkbox, the checked values for several checkboxes of
   * one name, the chosen value of a radio group (null when none), the selected values of a multiple select, and
   * the text of anything else. On a kept page the runtime also keeps the form and gives it back when the page
   * loads again, and adds the Reset button to its `.plugin-page-heading`. Framed hosts only.
   * `check(onVerdict)`: the plugin's `POST /check` (its request model, then its `check()`) of the form as it is, and
   * again 300 ms after each edit; `onVerdict` hears null while no answer holds for the form as it is (`asking` true
   * while one is on its way), then the answer, `{ok: true, title, facts, page}` or `{ok: false, problems, facts, page,
   * text}`, `text` being the problems as one sentence, each field named by its `<label>`; `facts` are what a person
   * reads, `page` what only the page draws. Nothing is asked while a field the request model requires is empty,
   * unless only fields it marks start-only are.
   * While it is asked, an element marked `data-check-room` keeps its height until the check accepts the form or
   * nothing is asked (`data-check-room="answer"`: until any answer). A field marked `data-check-list="<key>"` is drawn
   * by the runtime as the list of `page[<key>]` to tick, its value the ticked names (see the browser runtime guide).
   * Returns a function that stops it.
   * `checking()`: whether an answer is on its way. `start()`: the plugin's job with the form as its body; resolves the
   * service's answer (`{job_id, ...}`) or rejects with its reason as the error's message (`''` when it gave none).
   * `set(name, value)`: the named field set as a person sets it, then `input` and `change`, so the page's drawing, the
   * check and the start follow; a field that holds text takes a number as its text and a list as its lines. Returns
   * whether it changed.
   */
  state?: {
    values(): Record<string, PluginFieldValue>;
    set?(name: string, value: PluginFieldValue): boolean;
    check?(onVerdict: (verdict: PluginCheckVerdict | null, asking: boolean) => void): () => void;
    checking?(): boolean;
    start?(): Promise<{ job_id: string; [key: string]: unknown }>;
  };
  /**
   * The page's own commands, for the Assistant: `handle(name, spec, fn)` offers one, under a lowercase name, with a
   * description and the JSON Schema of its arguments; the Hub lists it with the page and checks a call's arguments
   * against `inputSchema` before `fn(args, call)` runs. `fn` answers a JSON object (or a promise of one); a thrown
   * error answers `{status: 'not_applied', message}`. `call.current()` is false once the answer is no longer wanted
   * (the Hub's deadline, `timeoutMs`, at most 60 s, has passed): a command that takes longer is a job. Returns a
   * function that withdraws the tool. A tool is what a person could do on the page, never a way into its widgets.
   * Framed hosts (SDK 0.9).
   */
  tools?: {
    handle(
      name: string,
      spec: { title?: string; description: string; inputSchema?: Record<string, unknown>; timeoutMs?: number },
      fn: (args: Record<string, unknown>, call: { current(): boolean }) => unknown,
    ): () => void;
  };
  /** Authenticated, host-mediated request to an allowed compute route. Framed hosts (SDK 0.7). */
  http?: { request(url: string, options?: PluginFetchOptions): Promise<Response> };
  /**
   * `cancel` cancels at once and resolves the compute's answer (`{cancelled}`): for a page's own Stop
   * button. `confirmCancel` opens the Hub's stop dialog (which can also delete the run) and resolves what
   * the person chose, `{status: 'dismissed'}` when they keep the job.
   */
  jobs?: Omit<PluginJobsApi, "cancel"> & {
    cancel(jobId: string): Promise<{ cancelled: boolean; [key: string]: unknown }>;
    confirmCancel(jobId: string): Promise<{ status?: string; deleted?: boolean; [key: string]: unknown }>;
    /**
     * The `owner` labels the signed-in person's jobs carry (their e-mail, their account id), to show a
     * job as theirs; `[]` when the Hub knows neither. Framed hosts (SDK 0.8).
     */
    mine?(): Promise<string[]>;
    /**
     * The ids of this plugin's jobs that the person hid from the job lists (a job card's Hide); the Hub keeps them,
     * in this browser. Framed hosts (SDK 0.8).
     */
    hidden?(): Promise<string[]>;
    /**
     * Hide this plugin's jobs from the job lists (`hidden` false: show them again); resolves the plugin's hidden
     * job ids after. Ids of other plugins' jobs are ignored. Framed hosts (SDK 0.8).
     */
    hide?(jobIds: string[], hidden?: boolean): Promise<string[]>;
  };
  /**
   * Browse Tables: resolves the chosen table's URL, or null when the person closes it. `tagged` marks tables in it,
   * e.g. a list's own as `{url, label: 'Added'}` (Hub 1.3 and later). A `<tlc-table-field>`'s Browse… sends the
   * field's own `tagged`.
   */
  pickers?: { table(options?: { tagged?: Array<{ url: string; label?: string }> }): Promise<string | null> };
  credentials?: { choose(service: string): Promise<string | null>; remembered(service: string): string | null };
  /**
   * The keyless Connection this plugin's jobs reach project storage through, for a provider the
   * manifest lists under `[runtime] storage_connections` (e.g. `"aws"`). Resolves its id, or null when
   * there is none or the person cancels; send it as the run's `storage_connection_id`, and the compute
   * service obtains the grant. `ask: 'if-needed'` (default) opens the Hub's chooser only when there is
   * a choice to make; `'always'` opens it to change the choice. Framed hosts only: feature-detect.
   */
  storage?: {
    choose(provider: string, options?: { ask?: 'if-needed' | 'always' }): Promise<string | null>;
    remembered(provider: string): string | null;
  };
  /**
   * `catalog`, `locations` and `check` are an infrastructure plugin's create page asking its own provider,
   * as the Connection the page names (`connection_id`; the deployment itself without one): the sizes of a
   * `kind` priced in a `location`, the places a `node_type` can start, and the check before a start, which
   * takes what a create request carries. They answer as the provider contract's `Catalog`, `Locations` and
   * check list do, and reject with code `http`, the refusal's sentence and its `status`. The Hub names the
   * plugin, so a page reaches no other provider. They are requests to the compute's own routes
   * (`/api/infra/nodes/catalog`, `.../catalog/locations`, `.../preflight`) sent through `http.request`, not
   * bridge calls of their own. Each is there only where the Hub offers it
   * (`has('nodes.catalog')`, `has('nodes.locations')`, `has('nodes.check')`): feature-detect.
   * `TlcNodePickers` draws the first two.
   */
  nodes?: {
    create(providerId: string, request?: Record<string, unknown>): Promise<object | false>;
    mount(element: HTMLElement, options?: { openNodes?: boolean; openHistory?: boolean }): { refresh(): void; destroy(): void };
    catalog?(query?: { connection_id?: string; kind?: 'gpu' | 'cpu'; location?: string }, options?: { signal?: AbortSignal }): Promise<PluginNodeCatalog>;
    locations?(query?: { connection_id?: string; node_type?: string }, options?: { signal?: AbortSignal }): Promise<PluginNodeLocations>;
    check?(request: Record<string, unknown>, options?: { signal?: AbortSignal }): Promise<{ ok?: boolean; checks?: PluginNodeCheck[]; [key: string]: unknown }>;
  };
  /**
   * The Hub's chooser of the node Connection a create page's lookups and its create act as, with the Hub's
   * own Connection form behind it. Resolves the Connection's id and name, never a secret, or null when the
   * person closes it. Rejects with code `unavailable` when no Connection can be used or made here, and
   * `busy` while another of the Hub's dialogs is open. Infrastructure pages only: feature-detect
   * (`has('connections.choose')`).
   */
  connections?: { choose(): Promise<{ id: string; name: string } | null> };
  /**
   * What the Hub opened this create page for. `get()` resolves null for a plain new node, else another node
   * like `node_id` (`like_node`) or a node for the plugin that waits (`for_plugin`). For `like_node`,
   * `connection` is a Connection of that provider the person can use, to start the page with; null when they
   * have no usable grant on the node's Connection, so the page asks with `connections.choose()`; and absent
   * on a Hub that does not resolve it, where the page asks too. `done(node)` hands the
   * node the page started (the record, or its id) back to the Hub, once, which then returns to where the
   * intent came from; it rejects with `busy` while the page is not shown. Infrastructure pages only:
   * feature-detect each (`has('intent.get')`, `has('intent.done')`).
   */
  intent?: {
    get?(): Promise<{
      kind: 'like_node' | 'for_plugin';
      node_id: string;
      for_plugin: string;
      connection?: { id: string; name: string } | null;
    } | null>;
    done?(node: string | { id: string }): Promise<unknown>;
  };
  run?: { plan(body: Record<string, unknown>): Promise<PluginRunPlan>; checkTable(url: string): Promise<{ ok: boolean; notes: string[] }> };
  nav?: {
    go(path: string): Promise<unknown>;
    open(url: string): Promise<unknown>;
    onChange(callback: (state: unknown) => void): () => void;
    state?(state: { search?: string; hash?: string }, options?: { push?: boolean }): Promise<unknown>;
    /**
     * The Hub address of this plugin page with `state` as its query and hash: the link to give people
     * (a review, a preview). The frame's own address is the compute service's, never one to share.
     * The Hub's own keys (the deployment's services) are kept. Framed hosts only.
     */
    href?(state?: { search?: string; hash?: string }): string;
  };
  /**
   * How the Hub sizes the frame. `flow` (default): the frame grows with the page. `fill`
   * (`[ui] layout = "fill"`): the frame takes the space the Hub has below its header and the page
   * scrolls inside itself, so `100dvh` and `innerHeight` are that space. Framed hosts only.
   */
  layout?: { mode: 'flow' | 'fill' };
  /**
   * `date` writes a time in the person's local time. `tableName` is a table's own name, the last part of its
   * URL or path: the rule of `tlc_plugin_sdk.shared.tables.table_name`.
   */
  format?: { date(value: string | number, mode?: string): string; tableName(url: string): string };
  /**
   * Markdown as page elements, as the Hub shows the Assistant's replies. `render(text)` returns a `div.tlc-md` to
   * put in the page (its styles come with the Hub's); `copyAll` adds a copy button for the whole text. No text is
   * ever read as HTML and nothing is fetched. A link to a run or a Hub page goes to the Hub like any Hub path on the
   * page; a table, to the Hub's Lab, or to the Dashboard when the Hub has no Lab.
   * <summary>
   * Paragraphs, headings, lists, code blocks, quotes, tables and rules; bold, italic, struck and code. HTML and images
   * are shown as written, never loaded. A table opens in the Lab, or in the Dashboard where the Hub has no Lab; a run
   * or a Hub page in the Hub; a web page in a new tab; and every address has a copy button.
   * </summary>
   * Absent when the Hub sent no Markdown renderer: feature-detect. Framed hosts (SDK 0.9).
   */
  markdown?: { render(text: string, options?: { copyAll?: boolean }): HTMLElement };
  /**
   * `toast` shows a Hub notification. `confirm` asks the Hub's yes/no question over the whole window,
   * headed with the plugin's name, and resolves true when the person confirms; Cancel, Escape and a
   * click beside it resolve false. `danger` styles the answer button as destructive. It rejects with
   * code `busy` while another of the Hub's dialogs is open (a question, a picker, a chooser), `invalid`
   * without a title, and `timeout` when nobody answers within 10 minutes (the dialog closes; treat it as
   * Cancel). Framed hosts only.
   */
  ui?: {
    toast(message: string, kind?: string): void;
    confirm(title: string, body?: string, options?: { okLabel?: string; danger?: boolean }): Promise<boolean>;
  };
  identity?: { name(): Promise<string> };

  /** Launch context (resource type/urls + project). */
  context: PluginContext;

  /**
   * The SDK contract version this host implements, as "MAJOR.MINOR" (e.g. "0.3"),
   * so a fragment can feature-detect the bridge. The frontend declares which
   * contract it implements (its `IMPLEMENTED_SDK_CONTRACT`) and surfaces it via
   * `<body data-contract-version>`. '' if the host predates it.
   */
  contractVersion: string;
  guide?: PluginGuide | null;

  /**
   * Return a configured value by key. `dashboard_url` has its trailing slash
   * stripped; `compute_service_url` is the GPU/CPU-routed service for THIS plugin;
   * `object_service_url` comes from `TlcApi`. `deployment_name` is the label the Hub
   * shows for the deployment this fragment's compute service belongs to (a managed
   * deployment's label, the demo deployment, or "Custom Deployment · host") — '' on a
   * host that predates it. These four keys are the only ones recognized — any other
   * key returns ''.
   */
  getConfig(key: "dashboard_url" | "compute_service_url" | "object_service_url" | "deployment_name"): string;

  /**
   * A cost label for a node, from the hourly quote the host saved when the node was
   * created (`hourly_rate`, a provider's `CreateNodeResponse.hourly_rate`) or from this
   * browser's cached quote for the same node. No pricing request is made. Returns a
   * per-hour label in the record's own `currency`, US dollars when it names none ("≈ $1.21/h",
   * "Spot estimate €0.30/h"), never converted, or "-" when the rate is unknown.
   * `node` is a record as `GET /api/infra/nodes` returns it; `node_type` is the node
   * kind the provider was asked for. Optional — older hosts do not define it.
   */
  nodeHourlyCost?(node: {
    id?: string;
    node_id?: string;
    plugin_id?: string;
    node_type?: string;
    pricing?: string;
    created_at?: number;
    hourly_rate?: number | null;
    currency?: string;
  }): string;

  /**
   * Create a node through the host's own flow, for an infrastructure plugin page's "Spin up": the
   * host asks for any settings the provider reports missing, runs its preflight, picks the Connection
   * (the only one offered, or the person chooses), creates the node, and shows a refusal in its own
   * dialog. `request` carries the page's create fields (e.g. `gpu_type`, `pricing`); the host sets
   * `plugin_id` to `providerId` and owns `connection_id`. `onNote` receives progress lines.
   *
   * Resolves the created node record, or `false` when the person cancels or compute refuses.
   * Optional: older hosts do not define it; a page that finds it absent posts to
   * `POST /api/infra/nodes` itself.
   */
  createNode?(providerId: string, request?: { [field: string]: unknown }, onNote?: (text: string) => void): Promise<object | false>;

  /**
   * Draw the host's own node list in `element`, for an infrastructure plugin page: this compute's
   * nodes of `pluginId` (this plugin when omitted), each with its state, hardware and cost, startup
   * history, per-node auto-off, rename and Terminate/Dismiss, and below them the provider's History
   * ledger, which includes nodes that are long gone. It is the same component the Hub's Deployments page
   * draws, refreshed every few seconds while the tab is visible, and it stops once `element` leaves
   * the page. `openNodes` (default true) and `openHistory` (default false) set which of its two
   * collapsible cards start open. Returns a handle whose `refresh()` repaints now (after the page's
   * own Spin up, say) and whose `destroy()` stops it.
   *
   * Optional: older hosts do not define it; a page that finds it absent can point to the Hub's
   * Deployments page, where the same nodes are listed.
   */
  mountNodes?(element: HTMLElement, options?: { pluginId?: string; openNodes?: boolean; openHistory?: boolean }): { refresh(): void; destroy(): void };

  /**
   * Let the person choose which of their SECRET Connections for `service` (a service slug the
   * plugin's manifest lists under `[runtime] credentials`, e.g. `"huggingface"`) this plugin uses —
   * allowing an existing Connection for this plugin, or adding a token, in the host's own dialog.
   * Resolves the chosen Connection id, or `null` when the person cancels. The choice is remembered
   * per plugin and service; the host then sends it with this plugin's runs and with its calls to the
   * routes the manifest lists under `[runtime] credential_routes`, and the worker sees the value as
   * `connections.current_credential()`. The fragment never sees the value.
   *
   * Optional: older hosts do not define it. Feature-detect.
   */
  chooseCredential?(service: string): Promise<string | null>;

  /**
   * The Connection id remembered for `service` (see `chooseCredential`), or `null` when none was
   * chosen. Optional: older hosts do not define it.
   */
  credential?(service: string): string | null;

  /**
   * The Dashboard link for a table or a run, built the way every Hub page builds it — the base this
   * browser is on, plus `object_service`, so the Dashboard opens against this deployment's data rather
   * than its own default. Prefer it over concatenating `getConfig('dashboard_url')`, which produces a
   * link that works on a laptop and points at the wrong endpoint anywhere else.
   *
   * Returns '' when the deployment has no Dashboard configured. Older hosts do not define this — a
   * plugin that wants to run on them should feature-detect.
   */
  dashboardUrl(params: { table?: string; project?: string; run?: string }): string;

  /**
   * The Hub's Lab for a table or a run: a path of the Hub (`/lab?…`), for a link's `href` (the runtime takes the
   * click to the Hub, as for any Hub path) or `nav.go`. '' when the Hub has no Lab, or is one that sends none.
   *
   * Optional: a runtime before SDK 0.9 does not define it; fall back to `dashboardUrl`.
   */
  labUrl?(params: { table?: string; project?: string; run?: string }): string;

  /**
   * Host-mediated `fetch`; credentials stay in the Hub. Adds a default
   * `Accept: application/json`; sets `Content-Type: application/json` when the body
   * is a string. Aborts after `options.timeout` ms (default 10000, or 120000 for a
   * `/api/plugins/` or `/api/infra/` route) and supports
   * caller abort through `signal`. Rejects non-ok responses with the parsed
   * detail/message. The most-used bridge member.
   */
  authFetch(url: string, options?: PluginFetchOptions): Promise<Response>;

  /**
   * `authFetch` against the compute-service base URL. `path` is joined to the
   * compute-service root; when `requiresGpu` is given and a CPU/GPU counterpart
   * service is configured, routes to the matching service. Most plugins instead
   * build URLs from `getConfig('compute_service_url')` and call `authFetch`.
   */
  computeFetch(path: string, options?: PluginFetchOptions, requiresGpu?: boolean): Promise<Response>;

  /**
   * Where jobs from this page currently execute: the host-owned "Run on:" choice.
   * `{target: 'local', ready: true}` on hosts without remote GPU nodes, when
   * "This machine" is selected, or on older frontends (feature-detect the member).
   * `ready` is false while a chosen node's worker is still being prepared. `label`
   * is the Hub's name for the target and `files_root` the folder a node's disk is
   * browsed under; both are absent on older frontends. The shared data-source picker
   * and alias card follow this (see the plugin guide's "Data inputs and run targets").
   */
  getRunTarget?(): PluginRunTarget;

  /**
   * Register a callback fired whenever the "Run on:" choice or its readiness
   * changes — re-validate any selected data via `checkDataForRunTarget`.
   * Listeners are cleared when the fragment unmounts.
   */
  onRunTargetChange?(callback: () => void): () => void;

  /**
   * Selection-time data verdict for the current run target: can this table work
   * there, and what will happen to its data? `ok: false` means a node run WILL
   * fail (e.g. rows carry local paths with no alias); `notes` are user-facing
   * strings (upcoming copies, copy-vs-stream choices) to render next to the
   * picker. Always `{ok: true, notes: []}` for the local target and on older
   * hosts. Call it from the data picker's change handler — before Train.
   * In a frame, allows the Hub's 120 s infrastructure request window plus 5 s for its reply.
   */
  checkDataForRunTarget?(tableUrl: string): Promise<{ ok: boolean; notes: string[] }>;

  /**
   * `true` when the host itself annotates every table input in the fragment with
   * the `checkDataForRunTarget` verdict (fields whose value has a `/tables/` segment
   * or whose id/name says "table"; `data-run-target-check="table"|"off"` opts a field
   * in or out). A fragment that wires `checkDataForRunTarget` to its own inputs can
   * skip that when this is set, so the note is not shown twice. Absent on older hosts.
   */
  hostChecksTableInputs?: boolean;

  /**
   * Plan a run body against the current run target, side-effect free: which data the run
   * reads and writes (the manifest's `data_inputs` / `data_outputs` and the aliases of the
   * tables it names), where each piece is, and what the run would need answered. The Hub
   * does this itself before every run and asks the person; a fragment calls it only to
   * preview. Its presence also means the Hub asks where a run's data is, so the deprecated
   * override card draws nothing. On a Hub 1.2 host it always resolves to a plan; it rejects
   * when the Compute Service refuses or cannot plan the run (a missing plan route is an
   * error, never a null). What a run reads where is the host's to stamp at dispatch: the
   * browser never sends `_alias_overrides`. Absent on older frontends.
   * In a frame, allows the Hub's 120 s infrastructure request window plus 5 s for its reply.
   */
  planRun?(body: Record<string, unknown>): Promise<PluginRunPlan>;

  /** Reference to the global `TlcData` helper (`null` if `TlcData` is undefined at mount). */
  data: TlcData | null;

  /** Reference to the global `TlcLocation` helper (`null` if undefined at mount). */
  location: TlcLocationApi | null;

  /** Optional vendored third-party libraries (each `null` if the host didn't load it). */
  libs: PluginLibs;

  /** The DOM element the fragment was mounted into. Plugins scope their queries to it. */
  container: HTMLElement;

  /** Navigate the host to a path (sets `window.location.href = path`). */
  navigate(path: string): void;

  /** Show a host toast notification; no-op fallback if the host's `showToast` is unavailable. */
  showToast(message: string, type?: string): void;

  /**
   * Draw a finished action's result into `target`, replacing its content: the Hub's result box,
   * in the success or error style, with the message, `options.extra`, the `details` pairs and a
   * close button (✕) that removes the box. Scrolls the box into view and returns it. Use it for
   * every "done" or "failed" message a fragment shows after a run, so results look and close the
   * same in every plugin. Absent on older frontends — feature-detect.
   */
  showResult?(target: HTMLElement, result: PluginResult, options?: PluginResultOptions): HTMLElement | null;

  /**
   * Return an SVG icon string. With no id (or the current plugin's id) returns the
   * plugin manifest's `icon_svg` when present; otherwise delegates to
   * `TlcIcons.get(id || pluginId)`, or '' if `TlcIcons` is undefined.
   */
  getIcon(id?: string): string;
}

// ── window.PluginJobs — SDK-injected job-tracker client ────────────────────────

/** The opaque generic job object delivered to `PluginJobs` handlers. */
export interface PluginJobUpdate {
  /** 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'. */
  status?: string;
  /** Job id. */
  id?: string;
  title?: string;
  /** Secondary status line (the current progress label); NOT the failure message. */
  subtitle?: string;
  /** Scheduling metadata, absent on older hosts. Slots identify concurrency, not OS CPU affinity. */
  queue_kind?: 'cpu' | 'gpu';
  execution_slot?: number | null;
  waiting_reason?: string;
  /** Failure message on a failed job (host >= 0.6); empty/absent otherwise. */
  error?: string;
  progress?: { percent?: number; label?: string; timing?: any };
  metrics?: Array<{ label?: string; value?: any }>;
  /**
   * The job's named results (`ctx.output(name, value)`), on a host that keeps them. `summary`,
   * `{message, details}`, is what the card shows when the job has ended; the tables among them are what its Open
   * offers (`TlcJobListElement`).
   */
  outputs?: Record<string, unknown>;
  run_url?: string;
  [key: string]: any;
}

export interface PluginJobHandlers {
  /** Fires on every `job_update`. */
  onUpdate?: (job: PluginJobUpdate) => void;
  /**
   * Fires on terminal `completed` / `cancelled`: read `job.status` before saying the job finished.
   * A `cancelled` job may still carry the `run_url` of output it wrote before the stop reached it.
   */
  onDone?: (job: PluginJobUpdate) => void;
  /** Fires on terminal `failed`. */
  onError?: (job: PluginJobUpdate) => void;
}

/** The parsed response of the generic `POST /api/plugins/{id}/run` route. */
export interface PluginRunResponse {
  job_id?: string;
  status?: string;
  namespace?: string;
  error?: string;
}

/**
 * The job-tracker client. SHIPS FROM `3lc-compute-plugin-sdk`
 * (`tlc_plugin_sdk.shared.job_tracker`, `JOB_TRACKER_JS`) — auto-injected into
 * every fragment by the SDK's `/ui` handler (`build_plugin_app`); a manual
 * `inject_scripts(raw, job_tracker_script())` is harmless but no longer needed.
 * NOT part of the host `PLUGIN_API` bridge; it is layered on top of it.
 */
export interface PluginJobsApi {
  /**
   * Start a job and track it on the generic `job_update` channel. Pre-subscribes
   * on the default namespace `'/' + pluginId` (corrected to `resp.namespace` if it
   * differs) and buffers events so a job completing before its id is known still
   * delivers a terminal callback. Defaults `params.project_name` from
   * `PLUGIN_API.context.projectName`. `onDone` fires on completed/cancelled,
   * `onError` on failed. Most-used member.
   *
   * Resolves with the `/run` answer and never rejects: a refused start resolves with
   * `{error}` and calls `onError`. Keep the answer's `job_id` for `cancel()`. It is known
   * long before a page's first `job_update`, whose `queued` may be lost while the socket
   * connects, so a Cancel that waits for an update can have nothing to cancel.
   */
  run(pluginId: string, params?: object, handlers?: PluginJobHandlers): Promise<PluginRunResponse>;

  /**
   * `POST {compute}/api/plugins/{pluginId}/run` with `params` as JSON. Defaults
   * `params.project_name` from the launch context. Lower-level building block under
   * `run()`.
   */
  start(pluginId: string, params?: object): Promise<PluginRunResponse>;

  /**
   * Subscribe to `job_update` for a single `jobId` on a known namespace; returns an
   * unsubscribe function. Filters by `job.id`, fires `onDone` on completed/cancelled
   * and `onError` on failed, then auto-unsubscribes.
   */
  track(namespace: string, jobId: string, handlers?: PluginJobHandlers): () => void;

  /**
   * Open (or reuse) the namespace socket now. `track()`/`on()` connect lazily on first
   * use and SocketIO does not replay server→client events to a client that was not yet
   * connected — call this on mount when the fragment wants custom events from the first
   * second, or starts jobs by other means than `run()` (which connects for you).
   * Returns false when `PLUGIN_API.libs.io` is unavailable.
   */
  connect(namespace: string): boolean;

  /**
   * `POST {compute}/api/plugins/jobs/{jobId}/cancel` with body '{}'. `jobId` is the
   * `job_id` of `run()`'s or `start()`'s answer.
   */
  cancel(jobId: string): Promise<{ cancelled?: boolean }>;

  /**
   * `GET {compute}/api/plugins/jobs` → the host's generic job records, resolved to
   * `PluginJobUpdate[]` and optionally filtered (client-side) to one plugin by id.
   * Use it to seed a freshly-mounted fragment from the durable job list — the
   * fragment is torn down on navigation and `job_update` is live-only. A page that
   * lists its plugin's jobs writes `<tlc-job-list>` instead, never a list of its own;
   * see the guide's "The page lists its plugin's jobs" section.
   */
  list(pluginId?: string): Promise<PluginJobUpdate[]>;

  /**
   * Every job of `pluginId`, kept current: what the Hub's `<tlc-job-list>` is built on. A page calls
   * it only to act on its jobs (draw again what a job changed once it has ended), never to list
   * them: that is `<tlc-job-list>`. `onJobs` gets the whole list, the records `list()` gives, once
   * it is read, on each `job_update` of the plugin, and after a reconnect, when it is read again; a
   * job `start()` or `run()` starts for the plugin is read in at once. A job that ended stays ended:
   * an update that arrives late never puts it back under way. The order is not meaningful; sort for
   * display.
   * Returns the function that stops it.
   */
  watch(pluginId: string, onJobs: (jobs: PluginJobUpdate[]) => void): () => void;

  /**
   * Subscribe to a CUSTOM `ctx.emit()` event (not the generic `job_update`) on the
   * plugin's namespace; returns an unsubscribe function. For rich per-job detail the
   * flat generic schema can't carry (result payloads, loss curves). Subscribe before
   * `run()` so the socket is connected when the event fires.
   */
  on(namespace: string, event: string, handler: (payload: any) => void): () => void;
}

// ── Ambient globals ────────────────────────────────────────────────────────────

/**
 * `TlcApi` — the frontend API client (api-client.js). Plugins normally reach it
 * through `PLUGIN_API` rather than directly, but it is an ambient global.
 */
export interface TlcApi {
  computeService: TlcComputeService;
  objectService: TlcObjectService;
  authFetch(url: string, options?: PluginFetchOptions): Promise<Response>;
  computeFetch(path: string, options?: PluginFetchOptions, requiresGpu?: boolean): Promise<Response>;
  /** Resolved Object Service base URL (trailing slash stripped). */
  readonly objectServiceUrl: string;
  /** Resolves once compute-mode detection (GET /health -> mode/version) completes. */
  waitForMode(): Promise<void>;
}

// ── The value picker (Hub 1.2 and later) ────────────────────────────────────────

/**
 * A row of a `TlcPicker.open()` list: an option (`value`, `label`), a header (`{group}`) or a
 * rule (`{separator: true}`). `onPick` and `remove.run` get a copy of the item with all of its
 * fields, so it may carry fields of the caller's own.
 */
export interface TlcPickerItem {
  value?: string;
  label?: string;
  /** Muted text at the row's end, such as "2 days ago". */
  hint?: string;
  disabled?: boolean;
  /** A header row with this text. */
  group?: string;
  /** A rule between rows. */
  separator?: boolean;
  /**
   * Makes the row removable: a trash button on hover, in the column under the chevron, or Delete
   * on the active row (Shift+Delete when the anchor is a text field). Without `confirm` it runs
   * `run` at once, and the row dims meanwhile; with it, the row asks first. When `run` resolves
   * the row goes away and the list stays open; when it rejects the row comes back with the error
   * as its hint.
   */
  remove?: {
    /** The trash button's title and the confirming button's text; "Delete" by default. */
    label?: string;
    /** A question to ask in the row first, such as "Delete this preset?"; none by default. */
    confirm?: string;
    run(item: TlcPickerItem): unknown;
  };
  [key: string]: unknown;
}

export interface TlcPickerOptions {
  items: TlcPickerItem[];
  /** The value of the row that gets the ✓ and is active first. */
  value?: string;
  /** Called with the picked item, after the list closed. */
  onPick?(item: TlcPickerItem): void;
  /** Called once when the list closes, picked or not. */
  onClose?(): void;
}

/**
 * `TlcPicker` — the list a dropdown opens in the Hub (value-picker.js), in a plugin page's frame as
 * in the Hub's own pages. Every single-choice `<select>` in a fragment opens it by itself; `open()`
 * shows it for a menu that is not a select. Focus stays on the anchor, which carries
 * `aria-expanded`, `aria-controls` and `aria-activedescendant` while the list is open; in a list of
 * more than 15 options, a filter box at the top takes the focus and the typing instead, and gives
 * the focus back when the list closes. The list draws at most 200 rows, the selected one always
 * among them, and says how many more there are. A Hub before 1.2 has no `TlcPicker`, and a plugin
 * page's frame has it from Hub 1.4.
 *
 * A text field with suggestions (`<input list="models">` and `<datalist id="models">`) opens the
 * same list on a click, ArrowDown or typing; what is typed narrows it, and the field takes any text.
 * An option's `value` is the row and what a pick writes, its `label` the muted hint, and
 * `data-group` its header, drawn where the group changes. `aria-busy="true"` on the datalist shows
 * "Loading…" until the page removes it. The Hub moves the field's `list` to `data-tlc-list`, so the
 * browser's own list never opens; a Hub before 1.4 leaves the field to the browser.
 *
 * A row has the ✓ on the left, then the label and the hint; in a list with removable rows, the
 * trash is in a column on the right, under the chevron. A select's own options can be such rows:
 * `<option data-hint="2 days ago">` shows a muted hint, and `<option data-removable>` gets the
 * trash once the page has said how to remove an option with `onRemove()`.
 */
/** One size on offer, as the provider contract's `Offer`. A fact the provider does not know is null or ''. */
export interface PluginNodeOffer {
  id: string;
  label?: string;
  description?: string;
  vcpus?: number | null;
  memory_gb?: number | null;
  gpu_name?: string;
  gpu_count?: number;
  gpu_memory_gb?: number | null;
  /** The on-demand and spot prices per hour, in `currency` (ISO 4217). Never converted. */
  hourly?: number | null;
  hourly_spot?: number | null;
  currency?: string;
  available?: boolean | null;
  unavailable_reason?: string;
  capacity?: string;
  recommended?: boolean;
  /** The values for the catalog's own `columns`, by column key. */
  cells?: { [key: string]: string | number };
}

export interface PluginNodeCatalog {
  offers?: PluginNodeOffer[];
  /** Where the offers were priced. */
  location?: string;
  /** Why the list is short. */
  error?: string;
  /** The provider's own columns: a `string` one holds text, a `float` one a number. */
  columns?: { key: string; label: string; type?: 'string' | 'float' }[];
}

export interface PluginNodeLocation {
  id: string;
  label?: string;
  /** Whether the size asked about can start there; null when the provider cannot tell. */
  available?: boolean | null;
  capacity?: string;
}

export interface PluginNodeLocations {
  locations?: PluginNodeLocation[];
  node_type?: string;
  /** Where a request that names no location goes; '' when the provider chooses per request. */
  default?: string;
  error?: string;
}

export interface PluginNodeCheck {
  name: string;
  level: 'ok' | 'warning' | 'blocked';
  detail?: string;
  /** What to do about it; set on every `blocked` check. */
  remedy?: string;
}

/** What a page can use of the size picker. */
export interface TlcSizePickerState {
  /** `getSelected()`. */
  selected: PluginNodeOffer | null;
  /** A catalog is being asked for. */
  loading: boolean;
  /**
   * The last lookup failed or answered with an error; false again when the next one starts. A catalog that
   * answers with an `error` may still list offers, so a size can be chosen while this is true: nothing can be
   * started only when `failed` and `selected` is null.
   */
  failed: boolean;
}

/** What a page can use of the location picker. */
export interface TlcLocationPickerState {
  /** `getValue()`. */
  value: string;
  /** The places are being asked for. */
  loading: boolean;
  /**
   * The last lookup failed or answered with an error; false again when the next one starts. An answer with an
   * `error` may still list places (the Connection's default, say), so a place can be chosen while this is true:
   * only `failed` with no `value` stops a start.
   */
  failed: boolean;
}

/** The size picker of a provider's create page (`TlcNodePickers.sizes`). */
export interface TlcSizePicker {
  /**
   * The size a node can be started with now: the chosen offer as the current catalog answers it. Null with
   * none chosen, and while a catalog is being asked for (another location or kind, a reload).
   */
  getSelected(): PluginNodeOffer | null;
  /** Whether a catalog is being asked for. */
  isLoading(): boolean;
  /** What the page can use now: the size, whether a catalog is being asked for, whether the last lookup failed. */
  getState(): TlcSizePickerState;
  /** null (or '') waits for a Connection: nothing is looked up without one. */
  setConnection(connectionId: string | null): void;
  /** Prices follow the location: the catalog is fetched again, and the choice kept when still offered. */
  /** `label` is the place's name, for what the picker says about it (no size there can be started). */
  setLocation(location: string, label?: string): void;
  setKind(kind: string): void;
  setPricing(pricing: 'on_demand' | 'spot'): void;
  /** Ask the provider again, forgetting everything kept for the Connection, the location picker's answers included. */
  reload(): void;
  destroy(): void;
}

/** The location picker of a provider's create page (`TlcNodePickers.locations`). */
export interface TlcLocationPicker {
  /** The chosen place, as the current answer lists it; '' with none, and until an answer lists the places. */
  getValue(): string;
  /** Whether the places are being asked for, so the value may still move. False once the lookup has ended, failed or not. */
  isLoading(): boolean;
  /** What the page can use now: the place, whether the places are being asked for, whether the last lookup failed. */
  getState(): TlcLocationPickerState;
  /**
   * False for a place that cannot be chosen. While no answer lists the places (one is on its way, or the last
   * lookup failed) the place is kept as wanted and becomes the value when an answer offers it.
   */
  setValue(location: string): boolean;
  setConnection(connectionId: string | null): void;
  /** Limit the places to where this size is offered. */
  setNodeType(nodeType: string): void;
  reload(): void;
  destroy(): void;
}

/**
 * The shared size and location pickers, injected for a fragment with the class `tlc-node-pickers`. They
 * read `PLUGIN_API.nodes.catalog` and `.locations`, and keep each answer per Connection for the page's life;
 * a picker's `reload()` asks again.
 */
export interface TlcNodePickersApi {
  sizes(container: HTMLElement, options?: {
    connectionId?: string | null;
    /** More than one shows the GPU / CPU switch. */
    kinds?: string[];
    /** The kind to start with; the first of `kinds` when left out. */
    kind?: string;
    location?: string;
    /** The location's name, for what the picker says about it. */
    locationLabel?: string;
    pricing?: 'on_demand' | 'spot';
    /** The size to start with, by id; one that cannot start now stays unchosen. */
    value?: string;
    /**
     * Called whenever `getSelected()` changes: the size on a choice and when a new catalog reprices it; null
     * when a lookup starts with a size chosen (`loading` true) and when the size is no longer listed or the
     * lookup failed.
     */
    onSelect?(offer: PluginNodeOffer | null, state: { loading: boolean }): void;
    /**
     * Called on every change of `getState()` after the picker is mounted: a lookup starts, ends or fails, or
     * the choice changes. Called after `onSelect`.
     */
    onState?(state: TlcSizePickerState): void;
  }): TlcSizePicker;
  locations(container: HTMLElement, options?: {
    connectionId?: string | null;
    nodeType?: string;
    value?: string;
    /** The field's label: the provider's word for a location. Default "Location". */
    label?: string;
    /** The entry that leaves the choice to a provider without a default location. */
    anyLabel?: string;
    onChange?(location: string, place: PluginNodeLocation | null): void;
    /**
     * Called on every change of `getState()` after the picker is mounted: a lookup starts, ends (also on the
     * place already chosen) or fails, or the place changes. Called after `onChange`.
     */
    onState?(state: TlcLocationPickerState): void;
  }): TlcLocationPicker;
}

export interface TlcPickerApi {
  /** Show the list under `anchor`, closing any other list first. */
  open(anchor: HTMLElement, opts: TlcPickerOptions): { close(): void };
  /** Close the open list, if there is one. */
  close(): void;
  /** Whether the list is open under `anchor`, or open at all without one. */
  isOpen(anchor?: HTMLElement): boolean;
  /**
   * How to remove an option of `select` with `data-removable`: the list's trash calls `run(option)`
   * at once. The list stays open; the page removes the option itself, and the list follows the
   * options as they are. A rejection shows its message in the row. `null` takes it back. Not on a
   * Hub 1.2 build from before it; feature-detect it.
   */
  onRemove?(select: HTMLSelectElement, run: ((option: HTMLOptionElement) => Promise<unknown>) | null): void;
}

// ── The table field (Hub 1.2 and later) ─────────────────────────────────────────

/**
 * `<tlc-table-field>` — a table URL field with its Browse… button (table-field.js in the Hub).
 * Browse…, or a double-click in the empty field, opens the Hub's table picker for it; a pick fills
 * the field and fires `input` and `change`, which bubble from the inner input through the element.
 * The element is the field: read and write `value` by its id.
 *
 * It is form-associated, so a `<label for>` labels it. The picker tags the table it holds with that
 * label (or the `label` attribute), without a trailing "URL", in the lists the plugin's other table
 * fields open. Attributes: `placeholder`, `value` (the first value), `required`, `disabled`, `label`.
 *
 * From Hub 1.3 it checks that its table still exists when a script sets its value (a kept page's form coming back, a
 * table from the address) and when a kept page is shown again: when the Hub's table index covers the table's location
 * and does not list it, a line under the field says the table is gone, the field is invalid and it fires `change`, so
 * a gate that reads `checkValidity()` runs again. Typing or a pick clears it.
 *
 * A Hub before 1.2 does not define it: a plugin that uses it sets `min_frontend_version = "1.2.0"`.
 */
export interface TlcTableFieldElement extends HTMLElement {
  /** The table URL. Setting it fires no event, as on an `<input>`. */
  value: string;
  disabled: boolean;
  required: boolean;
  /** What the table picker tags this field's table with; '' when the field has no label. */
  readonly labelText: string;
  /**
   * This field's selection besides its value: the picker, opened from this field, marks these tables
   * as its own, like its current table. A field that adds to a list sets it to the list's tables, e.g.
   * `{url, label: 'Added'}`, so the picker shows what is in the list. Reading it gives a copy; assign
   * a new list to change it.
   */
  tagged: Array<{ url: string; label?: string }>;
  /** False while its table is gone, firing `invalid` as an `<input>` does (Hub 1.3 and later). */
  checkValidity?(): boolean;
  /** Why it is invalid; '' unless its table is gone (Hub 1.3 and later). */
  readonly validationMessage?: string;
}

// ── The table list (Hub 1.3 and later) ──────────────────────────────────────────

/**
 * `<tlc-table-list>` — the tables a page takes when it takes several (table-list.js in the Hub): one row per table
 * with its name, URL and row count from the Hub's index ("0 rows", or "-" while the count is not known), the page's
 * own detail and ×, and a table field under the rows that adds one, by URL or from Browse Tables, which marks the
 * listed tables "Added". A table already listed is not added again. With `ordered` the rows are numbered and dragged
 * by a handle to reorder them, or moved with the arrow keys on it. Each add, remove and move fires one `input`, then
 * one `change`, from the element; `focus()` focuses the add field.
 *
 * It is a field of the page's form: its `name` is the run body's key, and its value goes there as a list of URLs, and
 * into a kept page's form. A request model's `minItems` (`Field(min_length=2)` on a `list[str]`) becomes its `min`.
 * It is not valid while it names a table the Hub's index covers but does not list ("… was not found. Remove it from
 * the list.") or holds fewer tables than `min`. An empty list is `required`'s case: the start button asks to "Add a
 * table", or with `min` "Add two or more tables". A page opened for several tables gets those its table fields did
 * not take. Attributes: `name`, `ordered`, `required`, `min`, `disabled`, `placeholder` (the add field's),
 * `empty-text` (the line while nothing is listed).
 *
 * A Hub before 1.3 does not define it: a plugin that uses it sets `min_frontend_version = "1.3.0"`.
 */
export interface TlcTableListElement extends HTMLElement {
  /** The listed tables' URLs, in order; a copy. Setting it takes a list, drops blanks and repeats, and fires no event. */
  value: string[];
  disabled: boolean;
  required: boolean;
  ordered: boolean;
  /**
   * Fills a row's detail cell: called for every listed row when it is set, then once for each row added. The cell is
   * an empty element the page fills, and it moves with its row. A form control in it needs `autocomplete="off"`, or
   * the runtime keeps it as a field of the page's form.
   */
  rowDetail: ((url: string, cell: HTMLElement) => void) | null;
  /**
   * The listed tables its rows mark "Not found", in order; a copy. A page's own detail need not say so again. The list
   * fires `change` when it changes.
   */
  readonly missing: string[];
  checkValidity(): boolean;
  /** Why it is not valid; '' while it is. */
  readonly validationMessage: string;
}

// ── The job list (Hub 1.3 and later) ────────────────────────────────────────────

/**
 * `<tlc-job-list>` — this page's plugin's jobs, as the Hub's Queue shows them (job-list.js in the Hub):
 * the ones under way first, then the most recent that ended, each a Queue card (title, who started it,
 * progress, metrics, Details for the summary's details, Open, Stop; once it has ended, its summary's message
 * with Details for the rest, and Hide), and a link to the Queue for the rest. It keeps itself current
 * (`PluginJobs.watch`): a job the page starts shows at once, and so do the plugin's jobs started elsewhere and
 * those that ended while the page was away. Write it where the page lists its jobs; its one attribute,
 * `heading`, is the card's title in place of "Jobs":
 * `<tlc-job-list heading="Split table jobs"></tlc-job-list>`.
 *
 * Open opens the job's result (`ctx.result`); a job that failed or was cancelled has Open only when it
 * reported one, so report the result as soon as it exists. From Hub 1.4, when the result is a table, Open also
 * offers each table the job reported as an output (`ctx.output`), whatever the output's name except `request`: an
 * object whose `url` is a table's URL, or a list of them. They follow the result in the order reported, each once;
 * one table Open opens, several it lists, each opening its project with that table selected. A job whose result is
 * a run, or that reported none, offers no tables. A table the job only read is reported as its URL alone (a string),
 * never as such an object, or Open offers it as a table the job made. An older Hub opens the result alone.
 *
 * A Hub before 1.3 does not define it: a plugin that uses it sets `min_frontend_version = "1.3.0"`.
 */
export type TlcJobListElement = HTMLElement;

// ── The preset bar (`shared.preset_ui`) ─────────────────────────────────────────

/**
 * What `_tlcPluginPresets(opts)` needs from a plugin. The bar renders into `mount`; the plugin's
 * config CRUD routes under `apiPath` (`GET`, `POST`, `GET /{id}`, `POST /{id}/delete`) store the
 * presets. `collect` and `apply` save and restore the whole form, including inputs and project.
 * External input launches start a fresh modified default setup. Bare/project launches can resume
 * their scoped draft. `contextInputs()` seeds a new setup only. See the plugin guide, "Presets".
 */
export interface TlcPresetOptions {
  pluginId: string;
  apiPath: string;
  mount: string;
  /** Id of the form's root: `input` and `change` events under it mark the form as changed. */
  formRoot?: string;
  /** The form's values, without `id` and `name`. */
  collect(): Record<string, any>;
  /** Fill the form; return a promise when that takes a round trip. */
  apply(values: Record<string, any>): void | Promise<unknown>;
  defaults(): Record<string, any>;
  /** Table/folder fields: a nonempty launch value starts a new setup instead of restoring a draft. */
  inputs?: string[];
  /** The launch context's inputs, or null when the page was opened bare. */
  contextInputs?(): Record<string, any> | null;
  /** The suggested name for a new preset. */
  autoName?(values: Record<string, any>): string;
  /** A short hint shown after the name in the list, e.g. "yolo11n · detect". */
  /** Shown after the name; a list of parts is joined with " · ", leaving out the empty ones. */
  summary?(values: Record<string, any>): string | Array<string | null | undefined>;
  /** @deprecated Ignored. Old unscoped selections are not restored. */
  legacyKey?: string;
  /** Milliseconds before a change is written as the draft (default 300). */
  draftDelay?: number;
}

/** The bar `_tlcPluginPresets()` returns. */
export interface TlcPresetControl {
  /** Render, load the list, restore this context's draft or seed defaults with the launch inputs. */
  init(): Promise<void>;
  /** The form changed in a way no DOM event reports (JS state): recompute and keep the draft. */
  changed(): void;
  refresh(): Promise<void>;
  /** Apply a preset by id, or Default settings with ''. */
  pick(id: string): Promise<void>;
  /** Open the naming dialog without replacing the preset bar. */
  openSave(): void;
  /** Dismiss the naming dialog and return focus to Save as. */
  closeSave(): void;
  /** Save under the name in the field; false when a taken name is still to be confirmed, or on an error. */
  save(): Promise<boolean>;
  /** Save the complete setup into the selected preset; false if unchanged or on an error. */
  update(): Promise<boolean>;
  /** Clear this context's draft after submission is accepted; never call on failed submission. */
  submitted(): void;
  /** Delete a preset, the selected one without an id. Asks nothing; false when it failed. */
  remove(id?: string): Promise<boolean>;
  origin(): { kind: 'defaults' | 'preset'; id: string; name: string };
  modified(): boolean;
  /** The selected preset's id while the form is unchanged from it, else ''. */
  presetId(): string;
  /** Its name likewise: send it as `project_config.name` so the job card can show it. */
  presetName(): string;
  contextInputs(): Record<string, any> | null;
}

declare global {
  interface HTMLElementTagNameMap {
    'tlc-table-field': TlcTableFieldElement;
    'tlc-table-list': TlcTableListElement;
    'tlc-job-list': TlcJobListElement;
  }

  /** Injected by the frontend when a plugin fragment is mounted. */
  const PLUGIN_API: PluginApi;

  /** The Hub's list for dropdowns; feature-detect it (`typeof TlcPicker !== 'undefined'`). */
  const TlcPicker: TlcPickerApi | undefined;
  /** Present in a fragment with the class `tlc-node-pickers`. */
  const TlcNodePickers: TlcNodePickersApi | undefined;

  /** Injected by `3lc-compute-plugin-sdk` (`shared.job_tracker`) into the plugin fragment. */
  const PluginJobs: PluginJobsApi;

  /** Ambient frontend API client. */
  const TlcApi: TlcApi;

  // ── Legacy globals (stable through 0.x, namespaced rename planned) ────────────
  //
  // Globals a plugin's `ui.html` may already call bare. They are part of the shipped
  // surface and stay working through the 0.x line, but a namespaced rename is planned
  // (e.g. under `PLUGIN_API`), so treat them as legacy: prefer the documented bridge
  // where one exists. The `_tlc*` helpers are injected by the shared UI scripts
  // (`shared.alias_ui` / `shared.alias_override_ui` / `shared.data_source_ui` /
  // `shared.config_ui` / `shared.preset_ui`); the picker/cancel/cssVar globals come from the frontend.
  // NOTE: there is no bare `showToast` — use `PLUGIN_API.showToast`.

  /**
   * Open the shared table-picker overlay, writing the choice back into `targetInputId`. On a Hub 1.2
   * or later, prefer `<tlc-table-field>`, which opens it itself (see `TlcTableFieldElement`).
   */
  function openTablePicker(targetInputId: string): void;
  /** Close the shared table-picker overlay. */
  function closeTablePicker(): void;
  /** Read a CSS custom property (`--name`) resolved on the document root. */
  function cssVar(name: string): string;

  /** Shared cancel-confirmation dialog for a running job. */
  const CancelJob: {
    show(jobId: string, opts?: { onCancelled?: (result: any) => void; [key: string]: any }): void;
  };

  // Injected by the shared alias / data-source / config UI scripts (idPrefix scopes
  // each widget instance to its own DOM). Legacy — see the note above.
  /** Deprecated (`shared.alias_override_ui`): '' on a Hub with `PLUGIN_API.planRun`. */
  function _tlcAliasOverrideHtml(idPrefix: string): string;
  /**
   * Deprecated compatibility no-op. Permanent transfers belong in Storage, not alias settings.
   */
  function _tlcAliasReviewCopy(
    idPrefix: string,
    projectName: string,
    folderValue: string,
    pluginId?: string,
    rootOverride?: string,
    opts?: { copyOffer?: boolean },
  ): void;
  /** Empty when valid; otherwise explains why the durable alias cannot use this project location. */
  function _tlcAliasLocationError(idPrefix: string): string;
  function _tlcAliasSettingsHtml(idPrefix: string, projectValue: string, folderValue: string): string;
  /**
   * Keep the alias token, source root and mapping in step with input/change events.
   * Suggest the source folder name; preserve manual edits. rootInputId optionally binds placement updates.
   * Legacy pluginId/opts arguments are ignored.
   */
  function _tlcBindAliasAutoUpdate(
    idPrefix: string,
    projectInputId: string,
    folderInputId?: string | null,
    pluginId?: string,
    rootInputId?: string | null,
    opts?: { copyOffer?: boolean },
  ): void;
  /** Deprecated (`shared.alias_override_ui`). */
  function _tlcBindAliasOverrideToggle(idPrefix: string): void;
  function _tlcBindAliasToggle(idPrefix: string): void;
  /** Bind the "Create project in" select; resolves the selected root once the roots are known. */
  function _tlcBindProjectLocation(idPrefix: string, pluginId?: string): Promise<string>;
  /**
   * Bind a data-source field: a file chooser under it. `config.mode`: `'file'` (default),
   * `'folder'` (`'dir'` reads as `'folder'`), or `'any'` for an input that takes either (a click on
   * a file picks it, and "Select this folder" picks the folder shown; an output reads it as
   * `'file'`); `config.accept`: a glob list (`'*.csv,*.tsv'`);
   * `config.purpose`: `'input'` (default), or `'output'` for a Save dialog, whose name box starts
   * with `config.suggestedName` and whose pick is `<folder shown>/<name>` (a file output adds the
   * first extension `accept` names when the name has none; a folder output with an empty box picks
   * the folder shown). `mode`, `accept` and `suggestedName` may be functions, read on every open,
   * for a form whose choice changes them; call `refresh()` on the returned handle when that choice
   * changes while the chooser may be open. The places follow `PLUGIN_API.getRunTarget()`.
   */
  function _tlcBindDataSource(
    idPrefix: string,
    computeUrl: string,
    pluginId: string,
    config?: {
      accept?: string | (() => string);
      mode?: 'file' | 'folder' | 'dir' | 'any' | (() => 'file' | 'folder' | 'dir' | 'any');
      purpose?: 'input' | 'output';
      suggestedName?: string | (() => string);
    },
  ): { refresh(): void };
  /** True when the compute URL is a loopback address: the compute host is this browser's machine. */
  function _tlcComputeIsHere(computeUrl: string): boolean;
  /** The field's markup: the text input (id `idPrefix`), Browse…, and the panel. Bind it once it is in the DOM. */
  function _tlcDataSourceHtml(
    idPrefix: string,
    config?: { placeholder?: string; accept?: string; allowUpload?: boolean; mode?: 'file' | 'folder' | 'dir' | 'any' },
  ): string;
  function _tlcDefaultAliasToken(projectName: string): string;
  /**
   * Build the chooser around an input marked `data-source` (`'file'`, `'folder'` or `'any'`; `data-accept`, a glob;
   * `data-upload`, the upload toggle; `data-source-output`, a Save dialog), reading `field.dataSource`'s `mode`,
   * `accept` and `suggestedName` on every open. The SDK does this for each such input once the page's scripts have
   * run, unless the page built a chooser around it; a page calls it for an input it adds later.
   */
  function _tlcMountDataSource(field: HTMLInputElement, api: PluginApi): { refresh(): void };
  /** The compute host's default project root (`GET /api/deployment/storage`), '' when it cannot say. */
  function _tlcDefaultProjectRoot(): Promise<string>;
  /** Deprecated (`shared.alias_override_ui`): hides the card on a Hub with `PLUGIN_API.planRun`. */
  function _tlcFetchAndPopulateOverrides(idPrefix: string, tableUrl: string, savedOverrides?: any): void;
  /** Deprecated (`shared.alias_override_ui`). */
  function _tlcGetAliasOverrides(idPrefix: string): any;
  function _tlcGetAliasValues(idPrefix: string): any;
  function _tlcGetDataSourceValue(idPrefix: string): string;
  /** The root to send as an override: '' when the selection is the host's default. */
  function _tlcGetProjectRoot(idPrefix: string): string;
  function _tlcPluginConfig(opts?: any): any;
  /** The preset bar (`shared.preset_ui`); supersedes `_tlcPluginConfig`. */
  function _tlcPluginPresets(opts: TlcPresetOptions): TlcPresetControl;
  /** The "Create project in" field's HTML; bind it with `_tlcBindProjectLocation`. */
  function _tlcProjectLocationHtml(idPrefix: string): string;
  /** Deprecated (`shared.alias_override_ui`). */
  function _tlcRestoreAliasOverrides(idPrefix: string, saved?: any): void;
  /** What a project root is, for a label: "S3 bucket — s3://…", or the compute host's name for a path. */
  function _tlcRootLabel(url: string): string;
  /** `PLUGIN_API.getRunTarget()` normalized (a node choice without an id is local), or null without one. */
  function _tlcRunTarget(): {
    target: 'local' | 'node';
    node_id: string;
    ready: boolean;
    label: string;
    files_root: string;
    browse_roots?: string[];
  } | null;
  /** Where the table will be written, whichever option is selected ('' before the roots are known). */
  function _tlcSelectedProjectRoot(idPrefix: string): string;
  function _tlcSetAliasRoot(idPrefix: string, rootPath: string): void;
  function _tlcSetDataSourceValue(idPrefix: string, value: string): void;
  /** `'local'`, or `'scheme://bucket'`: what decides whether two places share storage. */
  function _tlcStorageOf(pathOrUrl: string): string;
  function _tlcSyncAliasFromForm(idPrefix: string, projectId: string, folderId: string): void;

  interface Window {
    PLUGIN_API: PluginApi;
    PluginJobs: PluginJobsApi;
    TlcApi: TlcApi;
    TlcPicker?: TlcPickerApi;
    TlcNodePickers?: TlcNodePickersApi;
  }
}

export {};
