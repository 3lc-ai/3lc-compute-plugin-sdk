// Copyright 2026 3LC Inc.
// SPDX-License-Identifier: Apache-2.0
//
// Runs a plugin page inside the frame the Hub opens on this service's origin. Nothing here holds a
// credential. Protocol 1: the frame says `ready` to the Hub named by ?hub=, the Hub answers `init`
// with a private MessagePort, and every call after that runs on the port:
//   frame -> Hub  {v, type: 'call', id, method, args} | {v, type: 'cancel', id} | {v, type: 'height', value}
//   Hub -> frame  {v, type: 'reply', id, ok, value | error: {code, message, status?}} | {v, type: 'event', name, value}
// `ready` says `inlineAssets: 1`: `init.styles` and `init.scripts` may then carry the Hub's own files as text
// ({css} / {js}) instead of URLs, so the frame never fetches from the Hub's address (Chrome blocks a public
// frame from loading a private-network Hub's files).
// Back from another site, the browser may bring the tab back from its back/forward cache, this frame with it. The
// frame let its port go when the tab was left (`pagehide`), so when it is shown again (`pageshow`) it asks the Hub's
// window for another: {tlc: 'plugin-frame', v, type: 'resume'}, answered with {v, type: 'resume', theme, runTarget,
// search, hash, hidden?} and the new port. The page itself, its listeners and its timers were kept by the browser.
// A kept page (the `keep` capability) also tells the Hub its form, {v, type: 'state', fields, search}, which the Hub
// keeps for this tab and hands back in `init.state` when the page loads again; the call `state.reset` drops it.
// A page's own commands, for the Assistant (`PLUGIN_API.tools.handle`): {v, type: 'tools', tools: [{name, title,
// description, inputSchema, timeoutMs}]} says them, again whenever they change and on a new port; the Hub, having
// checked a call's arguments against its inputSchema, runs one with {v, type: 'tool', id, name, args, timeoutMs},
// answered {v, type: 'tool-result', id, value}.
// A page's start button (`data-start`) tells the Hub what it shows, for the Assistant: {v, type: 'start', action,
// ready, reason}, the button's text, whether it can be pressed and the line under it, again whenever that changes
// and on a new port.
// Canonical SDK-owned runtime. Compute serves the assembled package asset.
(function () {
  'use strict';

  var PROTOCOL = 1;
  var FRAME_VERSION = '__SDK_FRAME_VERSION__';
  var CALL_TIMEOUT_MS = 30000;
  // The calls every page may make, by their PLUGIN_API names (`has('http.request')`) and by the names
  // they travel under ('compute.request').
  var DEFAULT_CAPABILITIES = ['http.request', 'compute.request', 'jobs.cancel', 'jobs.confirmCancel', 'jobs.mine',
    'jobs.hidden', 'jobs.hide', 'ui.toast', 'ui.confirm', 'pickers.table', 'credentials.choose', 'storage.choose', 'nodes.create', 'run.plan',
    'run.checkTable', 'data.snapshot', 'nav.go', 'nav.open', 'sockets.ticket'];
  var TERMINAL = ['completed', 'failed', 'cancelled'];
  // How long a kept page's form waits after the last edit before it is sent to the Hub to keep.
  var STATE_SAVE_DELAY_MS = 300;
  // How long after an edit the plugin's check is asked about the form (`state.check`).
  var CHECK_DELAY_MS = 300;
  // How long the check may take before the start line says it is checking: a quick answer never flashes it.
  var CHECK_SLOW_MS = 400;
  var CHECKING = 'Checking…';
  // Inputs whose value is never kept: secrets, files, and the ones that are not values a person chose.
  var UNKEPT_INPUT_TYPES = ['password', 'file', 'hidden', 'submit', 'button', 'reset', 'image'];
  var RESET_LABEL = 'Reset';
  var RESET_TITLE = 'Clear this form and start again';
  // The toast when a start is refused without a reason.
  var START_FAILED = 'The job could not start. Try again in a moment.';
  // A count in a sentence: a word up to ten, then digits (the Hub's <tlc-table-list> writes its counts the same way).
  var NUMBER_WORDS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'];
  // A list the check finds, ticked on the page (`data-check-list`): its words, `{item}` being the field's word for one
  // item (`data-check-list-item`) and `{items}` that word and an "s".
  var CHECK_LIST_ITEM = 'item';
  var CHECK_LIST_ALL = 'Select all';
  var CHECK_LIST_NONE = 'Deselect all';
  var CHECK_LIST_COUNT = '{ticked} / {all} {items} selected';
  var CHECK_LIST_LOADING = 'Loading {items}…';
  var CHECK_LIST_EMPTY = 'No {items} found.';
  var CHECK_LIST_ALL_TICKED = 'Nothing to select: every {item} is already ticked.';
  var CHECK_LIST_NONE_TICKED = 'Nothing to deselect: no {item} is ticked.';
  var CHECK_LIST_TICK_ONE = 'Tick at least one {item}';
  // Its look, in the Hub's tokens. One class each, so they win over the Hub's resets of every element and lose to a
  // page's rule scoped to its own id; an item's kind is drawn as a badge (`[data-kind]`) whose colours are the page's.
  var CHECK_LIST_STYLE = '.tlc-check-list-actions{display:flex;align-items:center;gap:8px;margin-top:6px}'
    + '.tlc-check-list-count{font-size:11px;color:var(--text-muted);margin-left:auto}'
    + '.tlc-check-list-items{box-sizing:border-box;max-height:300px;overflow-y:auto;margin-top:6px;'
    + 'padding:8px 12px;border:1px solid var(--border);border-radius:var(--radius-sm)}'
    + '.tlc-check-list-item{display:flex;align-items:center;gap:8px;padding:4px 0;font-size:12px;cursor:pointer;'
    + 'border-bottom:1px solid var(--border-light,rgba(0,0,0,.05))}'
    + '.tlc-check-list-item:last-child{border-bottom:none}'
    + '.tlc-check-list-name{flex:1;min-width:0;overflow-wrap:anywhere}'
    + '.tlc-check-list-kind{font-size:9px;font-weight:600;padding:1px 6px;border-radius:3px;'
    + 'text-transform:uppercase;letter-spacing:.3px;white-space:nowrap;background:var(--bg-secondary,#f3f4f6);'
    + 'color:var(--text-muted)}'
    + '.tlc-check-list-note{margin-top:6px;font-size:12px;color:var(--text-muted)}'
    + '.tlc-check-list [hidden]{display:none}';

  var hubOrigin = new URLSearchParams(location.search).get('hub') || '';
  var port = null;
  var nextId = 1;
  var pending = {};
  var listeners = { runTarget: [], nav: [] };
  var runTarget = null;
  var warned = {};
  var disposed = false;
  var disposers = [];
  var pageTools = {};
  var toolsQueued = false, toolsSaid = false;
  // What the page's start button shows ({action, ready, reason}) and the message last said with it.
  var startShown = null, startSaid = '';
  // The run's request model, as the page carries it (applyRequestModel); null when the plugin has none.
  var requestSchema = null;
  // Wires the page's start button and its check lists (buildApi sets them; start() calls them once the page's scripts
  // ran).
  var wireStart = function () {};
  var wireCheckLists = function () {};
  function onDispose(callback) {
    if (disposed) { callback(); return function () {}; }
    disposers.push(callback);
    return function () { disposers = disposers.filter(function (fn) { return fn !== callback; }); };
  }
  // What builds on the page's markup once the page's own scripts have run (the SDK's chooser around a `data-source`
  // input), before a kept form comes back. Added later, it runs at once.
  var ready = [], scriptsRan = false;
  function onReady(callback) {
    if (scriptsRan) callback();
    else ready.push(callback);
  }
  // Left for the back/forward cache: no port until the Hub answers `resume`. What has to let go of the network while
  // the page waits there (its sockets) says how to stop and how to start again.
  var started = false;
  var suspended = false;
  var suspenders = [];
  function onSuspend(handlers) {
    suspenders.push(handlers);
    return function () { suspenders = suspenders.filter(function (h) { return h !== handlers; }); };
  }
  // A kept page. A Hub that keeps this page (the `keep` capability) hides it, instead of unloading it, while the
  // person is elsewhere in the Hub, and shows it again later. The page sees that as page visibility, the web's own
  // signal: `document.hidden` and `visibilityState` say hidden while the Hub hides the page or the tab is hidden,
  // and `visibilitychange` fires exactly when that changes. Installed on the Hub's first word about it, so a page
  // that is never hidden reads the browser's own values.
  var hiddenByHub = false;
  var announcedHidden = false;  // what the page's listeners last heard
  var browserHidden = null;
  function installVisibility() {
    if (browserHidden) return;
    var getter = null;
    for (var proto = Object.getPrototypeOf(document); proto && !getter; proto = Object.getPrototypeOf(proto)) {
      var descriptor = Object.getOwnPropertyDescriptor(proto, 'hidden');
      if (descriptor && descriptor.get) getter = descriptor.get;
    }
    browserHidden = function () { return getter ? getter.call(document) === true : false; };
    Object.defineProperty(document, 'hidden', { configurable: true, get: function () { return hiddenByHub || browserHidden(); } });
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: function () { return document.hidden ? 'hidden' : 'visible'; } });
    announcedHidden = document.hidden;
    // The browser's own event reaches the page only when it changes what the page is told: hiding the tab of a
    // page the Hub already hides changes nothing. Capture on window runs before any listener on the document.
    window.addEventListener('visibilitychange', function (event) {
      if (!event.isTrusted) return;
      if (document.hidden === announcedHidden) { event.stopImmediatePropagation(); return; }
      announcedHidden = document.hidden;
    }, true);
  }
  function hideByHub(hidden) {
    installVisibility();
    hiddenByHub = hidden;
    if (hidden) saveState();
    if (document.hidden === announcedHidden) return;
    announcedHidden = document.hidden;
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }));
  }

  function subscribe(name, callback) {
    if (disposed || typeof callback !== 'function') return function () {};
    listeners[name].push(callback);
    return function () { listeners[name] = listeners[name].filter(function (fn) { return fn !== callback; }); };
  }

  function failure(code, message, detail) {
    var error = new Error(message);
    error.code = code;
    if (detail && detail.status) { error.status = detail.status; error.statusText = detail.statusText; }
    return error;
  }

  // A call made while the page waits for the Hub after a back/forward restore waits too, under its own deadline, and
  // goes out on the new port.
  function call(method, args, timeoutMs, signal) {
    if (signal && signal.aborted) return Promise.reject(failure('aborted', 'The request was aborted.'));
    if (!port && !suspended) return Promise.reject(failure('closed', 'The Hub is not connected to this page.'));
    return new Promise(function (resolve, reject) {
      var id = nextId++;
      var message = { v: PROTOCOL, type: 'call', id: id, method: method, args: args || [] };
      var timer = setTimeout(function () {
        if (!pending[id]) return;
        pending[id].cleanup();
        delete pending[id];
        if (port) port.postMessage({ v: PROTOCOL, type: 'cancel', id: id });
        reject(failure('timeout', 'The Hub did not answer ' + method + ' in time.'));
      }, timeoutMs || CALL_TIMEOUT_MS);
      function cleanup() { if (signal) signal.removeEventListener('abort', abort); }
      function abort() {
        if (!pending[id]) return;
        clearTimeout(timer);
        cleanup();
        delete pending[id];
        if (port) port.postMessage({ v: PROTOCOL, type: 'cancel', id: id });
        reject(failure('aborted', 'The request was aborted.'));
      }
      pending[id] = { resolve: resolve, reject: reject, timer: timer, cleanup: cleanup, unsent: port ? null : message };
      if (signal) signal.addEventListener('abort', abort, { once: true });
      if (port) send(id, message);
    });
  }

  // A call's answer as a list of strings: [] for anything that is not a list.
  function strings(value) { return Array.isArray(value) ? value.map(String) : []; }

  function send(id, message) {
    var request = pending[id];
    try {
      port.postMessage(message);
    } catch (error) {
      clearTimeout(request.timer);
      request.cleanup();
      delete pending[id];
      request.reject(error);
    }
  }

  function rejectPending(reason) {
    Object.keys(pending).forEach(function (id) {
      clearTimeout(pending[id].timer);
      pending[id].cleanup();
      pending[id].reject(failure('closed', reason));
    });
    pending = {};
  }

  function closePort(reason) {
    if (disposed) return;
    disposed = true;
    suspended = false;
    disposers.splice(0).forEach(function (fn) { try { fn(); } catch (error) { console.error(error); } });
    listeners = { runTarget: [], nav: [] };
    rejectPending(reason);
    if (port) port.close();
    port = null;
  }

  // The tab went into the back/forward cache: its port goes, as on any unload, but the page stays as it is. Calls the
  // Hub had not answered fail, as their answers would go to the old port.
  function suspend() {
    if (!port) return;
    suspended = true;
    rejectPending('The page was left before the Hub answered.');
    port.close();
    port = null;
    suspenders.slice().forEach(function (h) { try { h.suspend(); } catch (error) { console.error(error); } });
  }

  // The Hub's answer to `resume`: the new port, and what may have changed while the page was away.
  function resume(data, newPort) {
    port = newPort;
    port.onmessage = onPortMessage;
    suspended = false;
    if (typeof data.theme === 'string') switchTheme(data.theme);
    if (typeof data.hidden === 'boolean') hideByHub(data.hidden);
    if (data.runTarget && JSON.stringify(data.runTarget) !== JSON.stringify(runTarget)) {
      runTarget = data.runTarget;
      notify('runTarget', runTarget);
    }
    var now = { search: data.search, hash: data.hash };
    if (!sameAddress(now)) {
      mirrorAddress(now);
      notify('nav', now);
    }
    if (Object.keys(pageTools).length) sayTools();
    sayStart();
    Object.keys(pending).forEach(function (id) {
      var message = pending[id].unsent;
      if (!message) return;
      pending[id].unsent = null;
      send(id, message);
    });
    suspenders.slice().forEach(function (h) { try { h.resume(); } catch (error) { console.error(error); } });
  }

  // What the start button shows, said to the Hub when it changes (`shown`), and again as it is on a new port.
  function sayStart(shown) {
    if (shown) startShown = shown;
    if (!startShown || !port) return;
    var message = { v: PROTOCOL, type: 'start', action: startShown.action, ready: startShown.ready,
      reason: startShown.reason };
    var text = JSON.stringify(message);
    if (shown && text === startSaid) return;
    startSaid = text;
    port.postMessage(message);
  }

  // The page's commands, said to the Hub once per change (several handle() calls in one script are one message), and
  // once when the page's scripts have run, none or some: the Hub waits for that before it reports a page just opened.
  function sayTools() {
    if (toolsQueued) return;
    toolsQueued = true;
    Promise.resolve().then(function () {
      toolsQueued = false;
      if (!port) return;
      toolsSaid = true;
      port.postMessage({ v: PROTOCOL, type: 'tools', tools: Object.keys(pageTools).map(function (name) {
        var tool = pageTools[name];
        return { name: name, title: tool.title, description: tool.description, inputSchema: tool.inputSchema,
          timeoutMs: tool.timeoutMs };
      }) });
    });
  }

  function handleTool(name, spec, fn) {
    if (!/^[a-z][a-z0-9_]{0,63}$/.test(String(name)) || !spec || typeof spec.description !== 'string' ||
        typeof fn !== 'function') {
      throw new Error('A page tool needs a lowercase name, a description and a function.');
    }
    var tool = { title: String(spec.title || name), description: spec.description, fn: fn,
      inputSchema: spec.inputSchema || { type: 'object', properties: {}, additionalProperties: false },
      timeoutMs: Number(spec.timeoutMs) || 0 };
    pageTools[name] = tool;
    sayTools();
    return function () {
      if (pageTools[name] !== tool) return;
      delete pageTools[name];
      sayTools();
    };
  }

  // A tool the Hub runs: its answer is a JSON object, never a rejection. `call.current()` says whether the answer is
  // still wanted (the page is still here and the Hub's deadline has not passed).
  function runTool(data) {
    var tool = pageTools[data.name];
    var deadline = Date.now() + (Number(data.timeoutMs) || 15000);
    function answer(value) {
      if (!port) return;
      try {
        port.postMessage({ v: PROTOCOL, type: 'tool-result', id: data.id, value: value });
      } catch (error) {
        port.postMessage({ v: PROTOCOL, type: 'tool-result', id: data.id,
          value: { status: 'not_applied', message: 'The page\'s answer could not be sent: ' + error.message } });
      }
    }
    if (!tool) { answer({ status: 'unknown_tool', tools: Object.keys(pageTools) }); return; }
    var call = { current: function () { return !disposed && Date.now() < deadline; } };
    Promise.resolve().then(function () { return tool.fn(data.args || {}, call); }).then(function (value) {
      answer(value && typeof value === 'object' && !Array.isArray(value) ? value : { result: value === undefined ? null : value });
    }, function (error) {
      answer({ status: 'not_applied', message: String((error && error.message) || error).slice(0, 500) });
    });
  }

  function notify(name, value) {
    listeners[name].forEach(function (listener) { try { listener(value); } catch (e) { console.error(e); } });
  }

  function deprecated(name, replacement) {
    if (warned[name]) return;
    warned[name] = true;
    console.warn('[3LC] ' + name + ' in plugin pages is deprecated; use ' + replacement + '.');
  }

  // ── Requests: the Hub fetches on the page's own compute and returns the response ──

  function sendableOptions(options) {
    var out = {};
    ['method', 'body', 'timeout', 'allowErrorStatus', 'cache'].forEach(function (key) {
      if (options && options[key] !== undefined) out[key] = options[key];
    });
    var headers = options && options.headers;
    if (headers) {
      out.headers = {};
      if (headers instanceof Headers) headers.forEach(function (value, name) { out.headers[name] = value; });
      else Object.keys(headers).forEach(function (name) { out.headers[name] = String(headers[name]); });
    }
    var body = out.body;
    if (body instanceof FormData) {
      var entries = [];
      body.forEach(function (value, name) { entries.push([name, value]); });
      out.body = { tlcFormData: entries };
    } else if (body instanceof URLSearchParams) {
      out.headers = Object.assign({ 'Content-Type': 'application/x-www-form-urlencoded' }, out.headers || {});
      out.body = body.toString();
    }
    return out;
  }

  // The Hub's own defaults when a page names no timeout: a plugin route (/api/plugins/...) may wait on a cold
  // worker, a first import or a run's planning, and an infrastructure route (/api/infra/...) on the cloud.
  var SLOW_ROUTE = /\/api\/(plugins|infra)\//;
  var SLOW_ROUTE_TIMEOUT_MS = 120000;
  var REQUEST_TIMEOUT_MS = 10000;

  function computeRequest(url, options) {
    var sendable = sendableOptions(options);
    var timeout = typeof sendable.timeout === 'number' ? sendable.timeout
      : (SLOW_ROUTE.test(String(url)) ? SLOW_ROUTE_TIMEOUT_MS : REQUEST_TIMEOUT_MS);
    var wait = Math.min(timeout + 5000, 125000);
    return call('compute.request', [String(url), sendable], wait, options && options.signal).then(function (reply) {
      var noBody = reply.status === 204 || reply.status === 205 || reply.status === 304;
      return new Response(noBody ? null : reply.body, { status: reply.status, statusText: reply.statusText, headers: reply.headers });
    });
  }

  // ── Helpers that run here, so they stay synchronous ──

  // A link on a base the Hub sends, its Dashboard's (init.dashboardBase) or its Lab's (init.labBase): the given
  // parameters, then the base's own query (the Dashboard's object_service).
  function linkOn(base, params) {
    var cut = base.indexOf('?');
    var pairs = [];
    function add(key, value) {
      if (value === null || value === undefined || value === '') return;
      pairs.push(encodeURIComponent(key) + '=' + encodeURIComponent(value));
    }
    Object.keys(params || {}).forEach(function (key) {
      var value = params[key];
      if (Array.isArray(value)) value.forEach(function (item) { add(key, item); }); else add(key, value);
    });
    if (cut >= 0 && base.length > cut + 1) pairs.push(base.slice(cut + 1));
    return (cut >= 0 ? base.slice(0, cut) : base) + (pairs.length ? '?' + pairs.join('&') : '');
  }

  // A table's own name: the last part of its URL or path. The same rule as the SDK's `table_name`.
  function tableName(url) {
    var text = String(url == null ? '' : url);
    return text.replace(/\\/g, '/').replace(/\/+$/, '').split('/').pop() || text;
  }

  // Same output as the Hub's formatLocalDate (main.js).
  function formatLocalDate(utc, mode) {
    if (!utc) return '-';
    var d;
    if (typeof utc === 'number') {
      d = new Date(utc < 1e12 ? utc * 1000 : utc);
    } else {
      var s = String(utc).trim();
      d = new Date(s);
      if (isNaN(d.getTime())) d = new Date(s.replace(' ', 'T'));
    }
    if (isNaN(d.getTime())) return String(utc);
    if (mode === 'relative') {
      var secs = Math.floor((Date.now() - d.getTime()) / 1000);
      if (secs < 60) return 'just now';
      var mins = Math.floor(secs / 60);
      if (mins < 60) return mins + 'm ago';
      var hrs = Math.floor(mins / 60);
      if (hrs < 24) return hrs + 'h ago';
      var days = Math.floor(hrs / 24);
      if (days < 30) return days + 'd ago';
      var months = Math.floor(days / 30);
      if (months < 12) return months + 'mo ago';
      return Math.floor(months / 12) + 'y ago';
    }
    var pad = function (n) { return n < 10 ? '0' + n : '' + n; };
    var day = d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
    if (mode === 'date') return day;
    var time = pad(d.getHours()) + ':' + pad(d.getMinutes());
    if (mode === 'long') return day + ' ' + time + ':' + pad(d.getSeconds());
    if (mode === 'full') {
      var names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
      return pad(d.getDate()) + ' ' + names[d.getMonth()] + ' ' + d.getFullYear() + ' at ' + time;
    }
    return day + ' ' + time;
  }

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  // A read-only copy of the Hub's TlcData with the same synchronous getters; the Hub serves its cache.
  function dataCopy() {
    var snapshot = null;
    var stale = false;
    var loading = null;
    function rows(list, project) {
      return (list || []).filter(function (row) { return !project || row.project_name === project; });
    }
    var data = {
      load: function () {
        if (snapshot && !stale) return Promise.resolve();
        if (!loading) {
          loading = call('data.snapshot', []).then(function (value) { snapshot = value || {}; stale = false; })
            .finally(function () { loading = null; });
        }
        return loading;
      },
      // As the Hub's own: the next load() asks again, and until it has the answer the getters read the data they had.
      invalidate: function () { stale = true; },
      getProjects: function () { return (snapshot && snapshot.projects) || []; },
      getTables: function (project) { return rows(snapshot && snapshot.tables, project); },
      getTablesByDataset: function (project) {
        var grouped = {};
        data.getTables(project).forEach(function (table) {
          var name = table.dataset_name || '(ungrouped)';
          (grouped[name] = grouped[name] || []).push(table);
        });
        return grouped;
      },
      getRuns: function (project) { return rows(snapshot && snapshot.runs, project); },
      getSummary: function () {
        return (snapshot && snapshot.summary) || { project_count: 0, table_count: 0, run_count: 0 };
      },
      getLocations: function () { return (snapshot && snapshot.locations) || []; },
      resolveLocation: function (url) {
        var found = data.getTables().concat(data.getRuns()).filter(function (row) { return row.url === url; })[0];
        return found ? found.location : null;
      },
    };
    data.load().catch(function () {});
    return data;
  }

  // ── Hub components run here: the result box and the node list ──

  // What the Hub's node list reads from TlcApi, for this frame only. Same output as api-client.js.
  function nodeListApi(init) {
    var labels = {
      ready: 'Ready', provisioning: 'Starting', bootstrapping: 'Starting', degraded: 'Degraded', dead: 'Failed',
      terminating: 'Deleting', gone: 'Deleted', checking: 'Checking', busy: 'Running a job', untracked: 'Untracked',
      offline: 'Not answering', dismissed: 'Removed from list',
    };
    return {
      computeServiceUrl: init.config.compute_service_url,
      authFetch: computeRequest,
      whenVisible: function (fn, ms) {
        var lastRun = Date.now();
        function run() { lastRun = Date.now(); fn(); }
        var timer = setInterval(function () { if (!document.hidden) run(); }, ms);
        function onVisible() { if (!document.hidden && Date.now() - lastRun >= ms) run(); }
        document.addEventListener('visibilitychange', onVisible);
        function stop() { clearInterval(timer); document.removeEventListener('visibilitychange', onVisible); }
        onDispose(stop);
        return { stop: stop };
      },
      stateLabel: function (word) {
        word = String(word || '');
        if (Object.prototype.hasOwnProperty.call(labels, word)) return labels[word];
        word = word.replace(/_/g, ' ');
        return word ? word.charAt(0).toUpperCase() + word.slice(1) : '';
      },
      // The rate the node's record carries, in the record's own currency (US dollars when it names none), never
      // converted. A rate that is unknown, or rounds to zero at the three decimals shown, is "-". The rule and the
      // print are the catalogue table's (shared/catalog_table.py: priced, money).
      nodeHourlyCost: function (node) {
        var rate = node.hourly_rate;
        if (typeof rate !== 'number' || !isFinite(rate) || rate < 0.0005) return '-';
        var least = rate < 100 ? 2 : 0, most = rate < 0.1 ? 3 : least;
        var code = typeof node.currency === 'string' && node.currency ? node.currency : 'USD';
        var amount;
        try {
          amount = new Intl.NumberFormat('en-US', { style: 'currency', currency: code, minimumFractionDigits: least, maximumFractionDigits: most, useGrouping: false }).format(rate);
        } catch (error) {
          amount = (most > least ? rate.toFixed(most).replace(/0$/, '') : rate.toFixed(least)) + ' ' + code;
        }
        return (node.pricing === 'spot' ? 'Spot estimate ' : '≈ ') + amount + '/h';
      },
      failureSummary: function (detail, max) {
        var text = String(detail || '').replace(/\s+/g, ' ').trim();
        max = max || 160;
        if (text.length <= max) return text;
        var parts = [], start = 0, re = /[.!?]["')\]]*\s+(?=\S)/g, m;
        while ((m = re.exec(text))) {
          var end = m.index + m[0].length, piece = text.slice(start, end).trim();
          if (/\b(?:e\.g|i\.e|etc|vs|approx)\.$/i.test(piece.slice(-8))) continue;
          parts.push(piece); start = end;
        }
        parts.push(text.slice(start).trim());
        parts = parts.filter(Boolean);
        if (parts.length < 2) return text.slice(0, max - 1).trim() + '…';
        var head = parts[0].length <= max / 2 ? parts[0] + ' ' : '', tail = [parts[parts.length - 1]];
        for (var i = parts.length - 2; i >= 1; i--) {
          if ((head + '… ' + parts[i] + ' ' + tail.join(' ')).length > max) break;
          tail.unshift(parts[i]);
        }
        return head + '… ' + tail.join(' ');
      },
      infraNodeDescription: function (node) {
        var isHost = node.flavor === 'workspace';
        return {
          type: isHost ? 'Deployment server' : 'GPU node',
          deployment: isHost ? ((node.label && node.label !== 'workspace' ? node.label : node.id || node.node_id) || 'Managed deployment')
            : (init.config.deployment_name || ''),
        };
      },
    };
  }

  function component(source, name, scope) {
    if (!source) return null;
    try {
      return new Function(scope ? 'TlcApi' : '_', source + '\n;return ' + name + ';')(scope);  // eslint-disable-line no-new-func
    } catch (error) {
      console.error('[3LC] Could not start ' + name + ' in the plugin frame:', error);
      return null;
    }
  }

  // ── Sockets: the frame connects to its own compute with a one-use ticket from the Hub ──

  function sessionFilter(socket, session) {
    if (!session) return socket;
    var receive = socket.onevent;
    socket.onevent = function (packet) {
      var args = packet.data || [];
      var payload = args[1];
      if (args[0] !== 'job_update' && payload && payload._tlc_run_target && payload._tlc_run_target !== session.target) return;
      return receive.call(socket, packet);
    };
    return socket;
  }

  function ticketedIo(io, init) {
    if (!io) return null;
    var computeOrigin = new URL(init.config.compute_service_url).origin;
    function connect(url, options) {
      if (disposed) throw failure('closed', 'The plugin page was unloaded.');
      var target = new URL(typeof url === 'string' ? url : '/', location.href);
      if (target.origin !== computeOrigin) throw failure('refused', 'A plugin page may only open sockets to its own compute service.');
      var namespace = target.pathname.replace(/\/$/, '') || '/';
      var opts = Object.assign({}, options || {}, {
        auth: function (done) {
          call('sockets.ticket', [namespace]).then(function (t) { done({ ticket: t.ticket }); }, function () { done({}); });
        },
      });
      var socket = sessionFilter(io(target.href, opts), init.session);
      // Renew in place well before the server lease expires. A transient failure
      // leaves live updates flowing and retries; it never stops or restarts a job.
      var timer = null, snapshotTimer = null, generation = 0, closed = false, snapshotSeen = null;
      // Jobs this page last saw under way: after a reconnect, one of them that finished meanwhile is replayed,
      // so the page learns how it ended.
      var underWay = {};
      var receive = socket.onevent;
      socket.onevent = function (packet) {
        var args = packet.data || [], job = args[1];
        if (snapshotSeen && args[0] === 'job_update' && job && job.id) snapshotSeen[job.id] = true;
        if (args[0] === 'job_update' && job && job.id) {
          if (TERMINAL.indexOf(job.status) < 0) underWay[job.id] = true;
          else delete underWay[job.id];
        }
        return receive.call(socket, packet);
      };
      function clearSnapshot() {
        if (snapshotTimer !== null) clearTimeout(snapshotTimer);
        snapshotTimer = null;
      }
      function refreshJobs(current) {
        computeRequest('/api/plugins/jobs', { method: 'GET' }).then(function (r) {
          if (!r.ok) throw failure('unavailable', 'Could not refresh job status.');
          return r.json();
        }).then(function (jobs) {
          if (closed || current !== generation || !socket.connected) return;
          jobs = Array.isArray(jobs) ? jobs : ((jobs && jobs.jobs) || []);
          var seen = snapshotSeen || {};
          jobs.forEach(function (job) {
            // Jobs still under way, and those this page saw under way that ended while it was away. Not a job that
            // ended before: it is in the page's list, and replaying it would make a page that counts or toasts
            // updates react to an old job again.
            var ended = TERMINAL.indexOf(job && job.status) >= 0;
            if (job && job.id && job.plugin_id === init.pluginId && !seen[job.id] && (!ended || underWay[job.id])) {
              socket.onevent({ data: ['job_update', job] });
            }
          });
          snapshotSeen = null;
        }).catch(function () {
          if (!closed && current === generation && socket.connected) {
            snapshotTimer = setTimeout(function () { refreshJobs(current); }, 15000);
          }
        });
      }
      function clearTimer() { if (timer !== null) clearTimeout(timer); timer = null; }
      function schedule(fn, delay) { clearTimer(); if (!closed) timer = setTimeout(fn, delay); }
      function renew() {
        var current = generation;
        call('sockets.ticket', [namespace, socket.id]).then(function (t) {
          if (closed || current !== generation || !socket.connected) return;
          socket.timeout(10000).emit('tlc:renew', { ticket: t.ticket }, function (err, reply) {
            if (closed || current !== generation) return;
            schedule(renew, !err && reply && reply.ok ? 150000 + Math.random() * 30000 : 15000);
          });
        }, function () {
          if (!closed && current === generation && socket.connected) schedule(renew, 15000);
        });
      }
      socket.on('connect', function () {
        generation++;
        clearSnapshot();
        snapshotSeen = {};
        refreshJobs(generation);
        schedule(renew, 150000 + Math.random() * 30000);
      });
      socket.on('disconnect', function (reason) {
        generation++;
        clearSnapshot();
        clearTimer();
        if (!closed && reason === 'io server disconnect') schedule(function () { socket.connect(); }, 1000);
      });
      socket.on('connect_error', function () {
        if (!closed && !socket.active) schedule(function () { socket.connect(); }, 15000 + Math.random() * 15000);
      });
      var disconnect = socket.disconnect;
      var unregister = function () {}, unsuspend = function () {};
      socket.disconnect = socket.close = function () {
        closed = true;
        unregister();
        unsuspend();
        generation++;
        clearSnapshot();
        clearTimer();
        return disconnect.call(socket);
      };
      unregister = onDispose(function () { socket.disconnect(); });
      // Left for the back/forward cache: an open socket can keep the tab out of it, so it closes, and connects again
      // when the page is back (its `connect` refreshes the jobs, and replays one that ended meanwhile).
      var paused = false;
      unsuspend = onSuspend({
        suspend: function () { paused = true; disconnect.call(socket); },
        resume: function () { if (paused) { paused = false; socket.connect(); } },
      });
      return socket;
    }
    Object.keys(io).forEach(function (key) { connect[key] = io[key]; });
    connect.connect = connect;
    return connect;
  }

  // ── PLUGIN_API ──

  function buildApi(init) {
    runTarget = init.runTarget || { target: 'local', ready: true, label: '' };
    var credentials = init.credentials || {};
    var storage = init.storage || {};
    var capabilities = DEFAULT_CAPABILITIES.concat(init.capabilities || []);
    var alert = component(init.components && init.components.alert, 'TlcAlert');
    var nodeList = component(init.components && init.components.nodeList, 'TlcNodeList', nodeListApi(init));
    var root = document.getElementById('tlc-plugin-root');
    var data = dataCopy();

    function has(name) { return capabilities.indexOf(name) >= 0; }
    function navGo(path) { return call('nav.go', [String(path)]); }
    // The Hub address of this plugin page with `state` as its query, for links people share: the
    // Hub's own keys (its deployment's services) stay as the Hub has them.
    function navHref(state) {
      var page = init.page || (hubOrigin + '/plugin/' + encodeURIComponent(init.pluginId || ''));
      var query = new URLSearchParams(String((state && state.search) || '').replace(/^\?/, ''));
      var hubQuery = init.hubQuery || {};
      Object.keys(hubQuery).forEach(function (key) { query.set(key, String(hubQuery[key])); });
      var hash = String((state && state.hash) || '').replace(/^#/, '');
      return page + (query.toString() ? '?' + query.toString() : '') + (hash ? '#' + hash : '');
    }
    function toast(message, kind) { call('ui.toast', [String(message), kind || 'info']).catch(function () {}); }
    // The Hub's yes/no, over the whole window: true when confirmed. It waits on a person, so its deadline is
    // long (10 minutes); past it the call rejects with `timeout` and the Hub closes the dialog.
    function confirm(title, body, options) {
      var opts = options || {};
      return call('ui.confirm', [String(title || ''), String(body || ''), { okLabel: String(opts.okLabel || ''), danger: opts.danger === true }], 600000)
        .then(function (answer) { return answer === true; });
    }

    // The plugin's check (POST /check: its request model, then its check()) of the form as it is, and again a moment
    // after each edit: onVerdict(null, asking) while none holds for the form as it is, `asking` true while an answer
    // is on its way (from the edit on), then the check's answer, with its problems as one sentence (`text`), each
    // field named by its label. Nothing is asked while a required field is empty, and a check that fails to answer
    // is null too. An event that leaves the form's values as they were asked keeps the verdict: the change a field
    // fires as it loses focus, after its input events asked already, so a click on the start straight after an edit
    // finds the start as the person saw it. The page has one check, whoever listens: a later listener hears the
    // verdict that holds. Returns a function that stops the listener hearing.
    //
    // While the check is asked, every element marked `data-check-room` keeps the height it had, so the page holds
    // still while a person edits it: until the check accepts the form, or nothing is asked; one marked
    // `data-check-room="answer"` until any answer, for a page that draws a refusal's facts too.
    //
    // The page's check lists (`wireCheckLists`) take each answer before anyone hears it: one that changes the form (its
    // ticks) asks again, and the answer, no longer the form's, goes no further.
    var check = { asked: 0, timer: null, verdict: null, asking: false, hearers: [], lists: [], on: false, held: [], values: null };
    function say(mine, verdict, asking) {
      if (mine !== check.asked) return;
      check.verdict = verdict;
      check.asking = !!asking;
      keepRooms(verdict, check.asking);
      for (var i = 0; i < check.lists.length; i++) {
        check.lists[i].hear(verdict, check.asking);
        if (mine !== check.asked) return;
      }
      check.hearers.slice().forEach(function (hear) { hear(verdict, check.asking); });
    }
    function keepRooms(verdict, asking) {
      if (asking) {
        Array.prototype.forEach.call(root.querySelectorAll('[data-check-room]'), function (el) {
          if (check.held.indexOf(el) >= 0) return;
          check.held.push(el);
          el.style.minHeight = el.offsetHeight + 'px';
        });
        return;
      }
      check.held = check.held.filter(function (el) {
        var release = !verdict || verdict.ok || el.getAttribute('data-check-room') === 'answer';
        if (release) el.style.minHeight = '';
        return !release;
      });
    }
    // The check is asked while only fields it doesn't need (the model's start-only fields) are empty.
    function canAsk() { return !!requestSchema && !emptyRequired(formValues(root), true); }
    function ask() {
      var mine = ++check.asked, values = formValues(root);
      check.values = JSON.stringify(values);
      if (!canAsk()) { say(mine, null); return; }
      if (!check.asking) say(mine, null, true);
      computeRequest('/api/plugins/' + encodeURIComponent(api.pluginId) + '/check', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values),
      }).then(function (response) { return response.ok ? response.json() : null; }).then(function (answer) {
        say(mine, verdictOf(answer));
      }, function () { say(mine, null); });
    }
    function soon() {
      var values = JSON.stringify(formValues(root));
      if (values === check.values) return;
      check.values = values;
      clearTimeout(check.timer);
      say(++check.asked, null, canAsk());
      check.timer = setTimeout(ask, CHECK_DELAY_MS);
    }
    function checkForm(onVerdict) {
      check.hearers.push(onVerdict);
      if (check.on) onVerdict(check.verdict, check.asking);
      else checkOn();
      return function () { check.hearers = check.hearers.filter(function (hear) { return hear !== onVerdict; }); };
    }
    function checkOn() {
      check.on = true;
      root.addEventListener('input', soon, true);
      root.addEventListener('change', soon, true);
      onDispose(function () {
        clearTimeout(check.timer);
        check.asked++;
        check.hearers = [];
        check.lists = [];
        check.held = [];
        root.removeEventListener('input', soon, true);
        root.removeEventListener('change', soon, true);
      });
      ask();
    }
    // The elements of the first field a start waits for that is empty: one the model requires (in its modes, for a
    // field of some modes) or the markup marks `required`; for the check (`forCheck`), not one the model marks
    // start-only. A field outside the form's modes waits for nothing. A box the markup marks `required` is empty to
    // the start while it is unticked; the check is asked with it unticked, as it is a condition of the start, not
    // something the check reads. A box the model requires is answered by either state.
    function emptyRequired(values, forCheck) {
      var required = (requestSchema && requestSchema.required) || [];
      var props = (requestSchema && requestSchema.properties) || {};
      var waiting = formGroups(root, true).filter(function (group) {
        var prop = props[group.key] || {};
        if (forCheck && prop.start_only) return false;
        var marked = group.els.some(function (el) { return el.hasAttribute('required'); });
        var unticked = !forCheck && marked && oneBox(group.els) && values[group.key] === false;
        return (marked || prop.required_in_mode || required.indexOf(group.key) >= 0)
          && (empty(values[group.key]) || unticked);
      })[0];
      return waiting ? waiting.els : null;
    }
    function empty(value) {
      return value === null || value === undefined || (typeof value === 'string' && !value.trim())
        || (Array.isArray(value) && !value.length);
    }
    function verdictOf(answer) {
      if (!answer || typeof answer.ok !== 'boolean') return null;
      if (answer.ok) return answer;
      // A problem names its field, or for one item of a list field its path ('counts.1'): the list's label leads it.
      var text = (answer.problems || []).map(function (problem) {
        var label = problem.field ? labelOf(named(String(problem.field).split('.')[0])) : '';
        return (label ? label + ': ' : '') + problem.message;
      }).join(' ');
      return Object.assign({}, answer, { text: text });
    }
    function named(name) {
      return Array.prototype.filter.call(root.querySelectorAll('[name]'), function (el) {
        return el.getAttribute('name') === name;
      })[0];
    }
    // Why a field is not valid. The browser's own sentence ("Value must be greater than or equal to 1.") is led by the
    // field's label, as a refusal of the check is; a sentence the page or a component set itself is said as it is.
    function invalidity(field) {
      var label = labelOf(field), message = field.validationMessage;
      if (!message) return (label || field.getAttribute('name')) + ' is not valid.';
      return label && field.validity && !field.validity.customError ? label + ': ' + message : message;
    }
    // A field's label; a radio's, its group's: the legend of the fieldset around it.
    function labelOf(field) {
      var set = choiceSet(field), legend = set && set.querySelector('legend');
      if (legend) return legend.textContent.trim();
      var label = field && field.id ? root.querySelector('label[for="' + CSS.escape(field.id) + '"]') : null;
      return label ? label.textContent.trim() : '';
    }
    function choiceSet(field) {
      return field && fieldKind(field) === 'radio' && field.closest ? field.closest('fieldset') : null;
    }
    // The plugin's job, with the form as its body: resolves the service's answer ({job_id, ...}), or rejects with
    // its reason as the error's message ('' when it gave none). Unless the form names the job, the body carries the
    // title of the check's verdict that holds (`title`, a host key): the Queue names the job by it from the moment it
    // is queued, as it does a job a tool call starts.
    function startJob() { return startBody(titled(formValues(root))); }
    function titled(body) {
      var verdict = check.verdict;
      if (body.title || !verdict || !verdict.ok || !verdict.title) return body;
      return Object.assign({}, body, { title: String(verdict.title) });
    }
    function startBody(body) {
      return api.jobs.start(api.pluginId, body).then(function (answer) {
        if (answer && answer.job_id) return answer;
        throw new Error(String((answer && (answer.error || answer.detail)) || ''));
      });
    }
    // The start of a button marked `data-start-each="<list field>"`: one job per item of that field, each body
    // holding that one item in the field's own shape, started in the field's order; with one item or none, one job
    // with the form as it is. The field's value is a list (a `<select multiple>`, a list component), or lines of
    // text, one item per line (a `<textarea>` a widget writes). A refusal stops the rest, and its message says how
    // many had started.
    function startEach(field) {
      var body = formValues(root), value = body[field], lines = typeof value === 'string';
      var items = lines ? value.split('\n').map(function (line) { return line.trim(); }).filter(Boolean) : value;
      if (!Array.isArray(items) || items.length < 2) return startBody(body);
      var started = 0;
      return items.reduce(function (previous, item) {
        return previous.then(function () {
          var one = Object.assign({}, body);
          one[field] = lines ? item : [item];
          return startBody(one).then(function () { started += 1; });
        });
      }, Promise.resolve()).catch(function (error) {
        if (started) error.message = 'Started ' + started + ' of ' + items.length + ' jobs. ' + (error.message || START_FAILED);
        throw error;
      });
    }

    // A list the check finds, ticked on the page: a field marked `data-check-list="<key>"` holds the ticked names, one
    // per line, and the runtime draws after it the list of the check's `page[<key>]` (`checkList`). The ticks belong to
    // the list's source, the fields its `data-check-list-for` names.
    wireCheckLists = function () {
      var fields = Array.prototype.filter.call(root.querySelectorAll('[data-check-list]'), function (el) {
        return isField(el) && el.id && el.getAttribute('name');
      });
      if (!fields.length) return;
      var style = document.createElement('style');
      style.textContent = CHECK_LIST_STYLE;
      document.head.insertBefore(style, document.head.firstChild);
      var button = root.querySelector('[data-start]');
      var action = button ? startAction(button) : '';
      fields.forEach(function (field) {
        var list = checkList(field, action);
        check.lists.push(list);
        if (check.on) list.hear(check.verdict, check.asking);
      });
      if (!check.on) checkOn();
    };

    // One check list. In memory: the list drawn and the source it was listed for, and the source the check last
    // answered. Kept with the form, in a field of its own (`<id>-for`, no name, so never sent): the source the ticks
    // were made for, set when a list is taken for it.
    //
    // An edit that changes the source clears the ticks and their source at once, before the runtime's own listeners
    // and the check read the form: what was ticked for another source is not sent with this one, and a source chosen
    // again starts over. An answer that lists the items (accept or refusal) is the list for the form's source: a new
    // source takes the items' defaults, the same source keeps its ticks the list still has. An answer that lists
    // nothing keeps the list while the source is the same. The field is not valid while a list is drawn and nothing
    // in it is ticked. A kept form gets its ticks and their source back together, so it keeps its ticks.
    function checkList(field, action) {
      var key = field.getAttribute('data-check-list');
      var name = field.getAttribute('name');
      var sources = String(field.getAttribute('data-check-list-for') || '').split(/\s+/).filter(Boolean);
      var word = field.getAttribute('data-check-list-item') || CHECK_LIST_ITEM;
      var listed = null, answered = null, drawnItems = '';

      var kept = document.createElement('input');
      kept.type = 'text';
      kept.hidden = true;
      kept.id = field.id + '-for';
      field.parentNode.insertBefore(kept, field.nextSibling);
      var drawing = document.createElement('div');
      drawing.className = 'tlc-check-list';
      drawing.hidden = true;
      var actions = drawing.appendChild(document.createElement('div'));
      actions.className = 'tlc-check-list-actions';
      var all = actions.appendChild(document.createElement('button'));
      var none = actions.appendChild(document.createElement('button'));
      [[all, CHECK_LIST_ALL], [none, CHECK_LIST_NONE]].forEach(function (pair) {
        pair[0].type = 'button';
        pair[0].className = 'btn btn-secondary btn-sm';
        pair[0].textContent = pair[1];
      });
      var count = actions.appendChild(document.createElement('span'));
      count.className = 'tlc-check-list-count';
      var items = drawing.appendChild(document.createElement('div'));
      items.className = 'tlc-check-list-items';
      items.setAttribute('role', 'group');
      items.setAttribute('aria-label', labelOf(field) || name);
      var note = drawing.appendChild(document.createElement('div'));
      note.className = 'tlc-check-list-note';
      kept.parentNode.insertBefore(drawing, kept.nextSibling);

      function words(text) { return text.split('{items}').join(word + 's').split('{item}').join(word); }
      function sourceNow() {
        return JSON.stringify(sources.map(function (source) {
          var els = Array.prototype.filter.call(root.querySelectorAll('[name="' + CSS.escape(source) + '"]'), isField);
          var value = els.length ? readGroup(els) : '';
          return typeof value === 'string' ? value.trim() : value;
        }));
      }
      function ticks() { return String(field.value || '').split('\n').map(function (line) { return line.trim(); }).filter(Boolean); }
      function itemOf(raw) {
        if (typeof raw === 'string') return { name: raw, kind: '', ticked: true };
        if (!raw || typeof raw !== 'object' || raw.name === undefined || raw.name === null) return null;
        return { name: String(raw.name), kind: raw.kind ? String(raw.kind) : '', ticked: raw.ticked !== false };
      }
      function shown() { return listed && listed.source === sourceNow() ? listed.items : null; }
      function tick(names) {
        if (names.join('\n') !== ticks().join('\n')) setField(root, name, names);
        draw(check.asking);
      }

      function draw(asking, ticked) {
        var source = sourceNow(), found = shown();
        var text = '';
        if (!found) {
          if (asking && answered !== source) text = words(CHECK_LIST_LOADING);
          else if (!asking && answered !== source) text = field.getAttribute('placeholder') || '';
        } else if (!found.length) {
          text = words(CHECK_LIST_EMPTY);
        }
        var listing = !!(found && found.length);
        drawing.hidden = !listing && !text;
        // Held by the runtime while the check is asked, until its answer (`keepRooms`); nothing drawn takes no room.
        if (drawing.hidden) drawing.removeAttribute('data-check-room');
        else drawing.setAttribute('data-check-room', 'answer');
        actions.hidden = items.hidden = !listing;
        note.hidden = !text;
        note.textContent = text;
        var names = listing ? found.map(function (item) { return item.name; }) : [];
        var on = (ticked || ticks()).filter(function (one) { return names.indexOf(one) >= 0; });
        // Rebuilt only when the list changes, so a tick keeps the list's scroll and focus.
        var itemsKey = listing ? JSON.stringify(found) : '';
        if (itemsKey !== drawnItems) {
          items.textContent = '';
          (listing ? found : []).forEach(function (item) {
            var row = items.appendChild(document.createElement('label'));
            row.className = 'tlc-check-list-item';
            var box = row.appendChild(document.createElement('input'));
            box.type = 'checkbox';
            box.value = item.name;
            box.setAttribute('autocomplete', 'off');
            var label = row.appendChild(document.createElement('span'));
            label.className = 'tlc-check-list-name';
            label.textContent = item.name;
            if (item.kind) {
              var kind = row.appendChild(document.createElement('span'));
              kind.className = 'tlc-check-list-kind';
              kind.setAttribute('data-kind', item.kind);
              kind.textContent = item.kind;
            }
          });
          drawnItems = itemsKey;
        }
        Array.prototype.forEach.call(items.querySelectorAll('input'), function (box) { box.checked = on.indexOf(box.value) >= 0; });
        count.textContent = listing
          ? words(CHECK_LIST_COUNT.split('{ticked}').join(String(on.length)).split('{all}').join(String(names.length))) : '';
        gate(all, on.length === names.length ? words(CHECK_LIST_ALL_TICKED) : '');
        gate(none, !on.length ? words(CHECK_LIST_NONE_TICKED) : '');
        field.setCustomValidity(listing && !on.length
          ? words(CHECK_LIST_TICK_ONE) + (action ? ' to enable ' + action : '') + '.' : '');
      }
      function gate(button, reason) {
        button.disabled = !!reason;
        button.title = reason;
      }

      function hear(verdict, asking) {
        var source = sourceNow();
        var page = verdict && verdict.page;
        var found = page && Array.isArray(page[key]) ? page[key].map(itemOf).filter(Boolean) : null;
        // An answer for a form that doesn't use the field (another mode's) says nothing of its list. What was answered,
        // and listed, for another source no longer holds: a source chosen again is listed anew.
        if (verdict) { if (inModes(root)(field)) answered = source; } else if (answered !== source) answered = null;
        if (found) listed = { source: source, items: found };
        else if (listed && listed.source !== source) listed = null;
        if (!found) { draw(asking); return; }
        var names = found.map(function (item) { return item.name; });
        var want;
        if (kept.value !== source) {
          kept.value = source;
          want = found.filter(function (item) { return item.ticked; }).map(function (item) { return item.name; });
        } else {
          want = ticks().filter(function (one) { return names.indexOf(one) >= 0; });
        }
        draw(asking, want);
        if (want.join('\n') !== ticks().join('\n')) setField(root, name, want);
      }

      function onEdit(event) {
        var target = event.target;
        if (target === field || drawing.contains(target)) return;
        if ((kept.value || field.value) && kept.value !== sourceNow()) {
          field.value = '';
          kept.value = '';
        }
      }
      document.addEventListener('input', onEdit, true);
      document.addEventListener('change', onEdit, true);
      onDispose(function () {
        document.removeEventListener('input', onEdit, true);
        document.removeEventListener('change', onEdit, true);
      });
      items.addEventListener('change', function () {
        var on = [];
        Array.prototype.forEach.call(items.querySelectorAll('input'), function (box) { if (box.checked) on.push(box.value); });
        tick(on);
      });
      all.addEventListener('click', function () { tick((shown() || []).map(function (item) { return item.name; })); });
      none.addEventListener('click', function () { tick([]); });
      draw(false);
      return { hear: hear };
    }

    // The page's start button: the button marked `data-start` starts the plugin's job with the form. It waits,
    // disabled, with the reason as its title and in the element marked `data-start-why`, while a required field is
    // empty, a field is not valid, the plugin's check refuses the form, or a start is under way. A start the
    // service refuses is a toast. A page with such a button writes no gate and no start of its own. Marked
    // `data-start-each`, it starts one job per item of the list field it names (`startEach`).
    wireStart = function () {
      var button = root.querySelector('[data-start]');
      if (!button) return;
      var why = root.querySelector('[data-start-why]');
      var each = button.getAttribute('data-start-each');
      var action = startAction(button);
      var starting = false, verdict = null, asking = false, slow = false, slowTimer = null;
      // What an empty field (its elements) asks for: its own `data-needs`, a table for a table field, tables for a
      // table list (as many as its `min`), for a group of choices its fieldset's `data-needs` or a choice of its
      // legend, a box to be ticked, else its label filled in.
      function needOf(els) {
        var field = els[0], min = Number(field.getAttribute('min')), set = choiceSet(field);
        if (set) return set.getAttribute('data-needs') || 'Choose ' + labelOf(field);
        return field.getAttribute('data-needs')
          || (field.tagName === 'TLC-TABLE-FIELD' ? 'Choose a table'
            : field.tagName === 'TLC-TABLE-LIST' ? (min > 1 ? 'Add ' + countWord(min) + ' or more tables' : 'Add a table')
              : oneBox(els) ? 'Tick ' + (labelOf(field) || labelAround(field) || field.getAttribute('name'))
                : 'Fill in ' + (labelOf(field) || field.getAttribute('name')));
      }
      // The text of the <label> a box sits in, its usual label.
      function labelAround(field) {
        var label = field.closest ? field.closest('label') : null;
        return label && root.contains(label) ? label.textContent.replace(/\s+/g, ' ').trim() : '';
      }
      // Why the job cannot start yet, as what to do; '' when it can.
      function blocker() {
        var waiting = emptyRequired(formValues(root));
        if (waiting) return needOf(waiting) + ' to enable ' + action + '.';
        var inMode = inModes(root);
        var invalid = fieldsIn(root).filter(function (el) {
          return inMode(el) && typeof el.checkValidity === 'function' && !el.checkValidity();
        })[0];
        if (invalid) return invalidity(invalid);
        return verdict && verdict.ok === false ? verdict.text : '';
      }
      // While the check is asked the start waits too, and after CHECK_SLOW_MS its line says so.
      function draw() {
        var reason = blocker() || (asking && slow ? CHECKING : '');
        button.disabled = starting || !!reason || asking;
        button.title = reason;
        if (why) why.textContent = reason;
        sayStart({ action: action, ready: !button.disabled, reason: reason });
      }
      button.addEventListener('click', function () {
        starting = true;
        draw();
        (each ? startEach(each) : startJob()).catch(function (error) {
          toast(error.message || START_FAILED, 'error');
        }).then(function () {
          starting = false;
          draw();
        });
      });
      root.addEventListener('input', draw, true);
      root.addEventListener('change', draw, true);
      onDispose(function () {
        root.removeEventListener('input', draw, true);
        root.removeEventListener('change', draw, true);
      });
      checkForm(function (heard, isAsking) {
        verdict = heard;
        if (isAsking && !asking) slowTimer = setTimeout(function () { slow = true; draw(); }, CHECK_SLOW_MS);
        if (!isAsking) { clearTimeout(slowTimer); slow = false; }
        asking = !!isAsking;
        draw();
      });
      onDispose(function () { clearTimeout(slowTimer); });
      draw();
    };

    var api = {
      lifecycle: { onDispose: onDispose, onReady: onReady },
      protocol: PROTOCOL,
      frameVersion: FRAME_VERSION,
      pluginId: String(init.pluginId || ''),
      context: init.context,
      contractVersion: init.contractVersion || '',
      has: has,
      getConfig: function (key) { return (init.config || {})[key] || ''; },
      // Namespaced calls (protocol 1).
      // `http`, not `compute`: an inline host's PLUGIN_API.compute was another object, so a check for it
      // would pass on hosts without this call.
      http: { request: computeRequest },
      // cancel: at once, answering as the Compute does ({cancelled}). confirmCancel: the Hub's stop dialog,
      // resolving what the person chose ({status: 'dismissed'} when they keep the job).
      jobs: {
        cancel: function (jobId) { return call('jobs.cancel', [String(jobId)]); },
        confirmCancel: function (jobId) { return call('jobs.confirmCancel', [String(jobId)], 600000); },
        // The `owner` labels the signed-in person's jobs carry, to show "you" by.
        mine: function () { return call('jobs.mine', []).then(strings); },
        // The page's jobs the person hid from the job lists (the Hub keeps them, in this browser), and hiding them
        // or showing them again; both resolve the hidden ones after.
        hidden: function () { return call('jobs.hidden', []).then(strings); },
        hide: function (jobIds, hidden) { return call('jobs.hide', [jobIds.map(String), hidden !== false]).then(strings); },
      },
      // `options.tagged`: tables to mark in Browse Tables ([{url, label}]), as a list marks its own "Added".
      pickers: { table: function (options) { return call('pickers.table', [{ tagged: marksOf(options) }], 600000); } },
      credentials: {
        choose: function (service) {
          return call('credentials.choose', [String(service)], 600000).then(function (id) { if (id) credentials[service] = id; return id; });
        },
        remembered: function (service) { return credentials[service] || null; },
      },
      storage: {
        choose: function (provider, options) {
          var ask = options && options.ask === 'always' ? 'always' : 'if-needed';
          return call('storage.choose', [String(provider), { ask: ask }], 600000).then(function (id) {
            if (id) storage[provider] = id;
            return id;
          });
        },
        remembered: function (provider) { return storage[provider] || null; },
      },
      nodes: {
        create: function (providerId, request) { return call('nodes.create', [String(providerId), request || {}], 600000); },
        mount: function (element, options) {
          if (!nodeList) throw failure('unavailable', 'The node list is not available in this Hub.');
          // The node list's Terminate asks through the Hub: the frame has no dialog of the Hub's own.
          var widget = nodeList.mount(element, { pluginId: init.pluginId, openNodes: !(options && options.openNodes === false),
            openHistory: !!(options && options.openHistory),
            confirm: function (title, body, okLabel, danger) { return confirm(title, body, { okLabel: okLabel, danger: danger }); } });
          var unregister = onDispose(function () { widget.destroy(); });
          return { refresh: function () { return widget.refresh(); }, destroy: function () { unregister(); widget.destroy(); } };
        },
      },
      run: {
        // These helpers also make /api/infra/ requests. Let the Hub's 120 s request finish,
        // with the same reply margin as computeRequest, rather than the generic 30 s call limit.
        plan: function (body) { return call('run.plan', [body], SLOW_ROUTE_TIMEOUT_MS + 5000); },
        checkTable: function (url) { return call('run.checkTable', [String(url)], SLOW_ROUTE_TIMEOUT_MS + 5000); },
      },
      nav: {
        go: navGo,
        open: function (url) { return call('nav.open', [String(url)]); },
        onChange: function (callback) { return subscribe('nav', callback); },
        href: navHref,
      },
      layout: { mode: init.layout === 'fill' ? 'fill' : 'flow' },
      format: { date: formatLocalDate, tableName: tableName },
      ui: { toast: toast, confirm: confirm },
      // The page's named fields as a run body (their names are the body's keys), a field set as a person sets it, the
      // plugin's check of them, and the job they start.
      state: {
        values: function () { return formValues(root); }, check: checkForm, start: startJob,
        set: function (name, value) { return setField(root, name, value); },
        checking: function () { return check.asking; },
      },
      words: { count: countOf },
      // The page's own commands, for the Assistant: what a person could do on the page, as a call with typed inputs.
      tools: { handle: handleTool },
      data: data,
      location: null,
      guide: null,
      hostChecksTableInputs: false,
      container: root,
      libs: {
        Chart: window.Chart || null,
        html2canvas: window.html2canvas || null,
        PptxGenJS: window.PptxGenJS || null,
        cytoscape: window.cytoscape || null,
        io: ticketedIo(window.io, init),
      },
      getRunTarget: function () { return runTarget; },
      onRunTargetChange: function (callback) { return subscribe('runTarget', callback); },
      getIcon: function (id) { return (!id || id === init.pluginId) ? (init.icon || '') : ''; },
      dashboardUrl: function (params) { return linkOn(init.dashboardBase || '', params); },
      // The Hub's Lab for a table or a run, a Hub path; '' from a Hub without a Lab or one that sends none.
      labUrl: function (params) { return isHubPath(init.labBase || '') ? linkOn(init.labBase, params) : ''; },
      nodeHourlyCost: function (node) { return nodeListApi(init).nodeHourlyCost(node || {}); },
    };
    if (has('history')) {
      api.nav.state = function (state, options) {
        return call('nav.state', [{ search: String((state && state.search) || ''), hash: String((state && state.hash) || '') }, { push: !!(options && options.push) }])
          .then(function (now) { mirrorAddress(now); return now; });
      };
    }
    if (has('identity:name')) api.identity = { name: function () { return call('identity.name', []); } };
    // The Hub's Markdown (its markdown.js, sent with its libraries), with this frame's Hub, Lab and Dashboard: a Hub
    // link in it goes through this runtime's link handling, and a table to the Hub's Lab (a Hub link too), or where
    // the Hub has no Lab, to its Dashboard when it has one.
    if (window.TlcMarkdown && typeof window.TlcMarkdown.render === 'function') {
      var dashboard = /^https?:\/\//i.test(init.dashboardBase || '');
      var lab = isHubPath(init.labBase || '');
      api.markdown = {
        render: function (text, options) {
          return window.TlcMarkdown.render(text, { copyAll: !!(options && options.copyAll), hubOrigin: hubOrigin,
            labUrl: lab ? api.labUrl : null, dashboardUrl: dashboard ? api.dashboardUrl : null });
        },
      };
    }
    // An infrastructure plugin's create page: what its provider offers, asked as the Connection the page names,
    // the Hub's Connection chooser, and the intent the Hub opened the page with. The Hub names the plugin itself.
    function lookup(path, query, options) {
      var asked = new URLSearchParams();
      Object.keys(query).forEach(function (key) { if (query[key]) asked.set(key, String(query[key])); });
      var search = asked.toString();
      return computeRequest('/api/infra/nodes/' + path + (search ? '?' + search : ''), { method: 'GET', signal: options && options.signal })
        .then(function (response) { return response.json(); });
    }
    if (has('nodes.catalog')) {
      api.nodes.catalog = function (query, options) {
        var q = query || {};
        return lookup('catalog', { connection_id: q.connection_id, kind: q.kind, location: q.location }, options);
      };
    }
    if (has('nodes.locations')) {
      api.nodes.locations = function (query, options) {
        var q = query || {};
        return lookup('catalog/locations', { connection_id: q.connection_id, node_type: q.node_type }, options);
      };
    }
    if (has('nodes.check')) {
      api.nodes.check = function (request, options) {
        return computeRequest('/api/infra/nodes/preflight', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(request || {}), signal: options && options.signal }).then(function (response) { return response.json(); });
      };
    }
    // The Hub's chooser waits on a person: {id, name} of the Connection, or null when they close it.
    if (has('connections.choose')) {
      api.connections = { choose: function () { return call('connections.choose', ['nodes'], 600000); } };
    }
    if (has('intent.get') || has('intent.done')) api.intent = {};
    if (has('intent.get')) api.intent.get = function () { return call('intent.get', []); };
    if (has('intent.done')) {
      api.intent.done = function (node) { return call('intent.done', [String((node && typeof node === 'object' ? node.id : node) || '')]); };
    }

    // The names pages already use, kept as aliases of the namespaced calls.
    api.authFetch = computeRequest;
    api.computeFetch = computeRequest;
    api.createNode = api.nodes.create;
    api.mountNodes = api.nodes.mount;
    api.chooseCredential = api.credentials.choose;
    api.credential = api.credentials.remembered;
    api.planRun = api.run.plan;
    api.checkDataForRunTarget = api.run.checkTable;
    api.navigate = navGo;
    api.showToast = toast;
    // The result box renders here, in the page, as TlcAlert.showResult(target, result, options) does inline.
    api.showResult = function (target, result, options) {
      if (!alert) return null;
      if (!(target instanceof Element)) { options = result; result = target; target = root; }
      return alert.showResult(target, result, options);
    };
    return api;
  }

  // Globals pages use without PLUGIN_API, for one release, each warning once.
  function installGlobals(api) {
    window.openTablePicker = function (inputId) {
      deprecated('openTablePicker', 'PLUGIN_API.pickers.table()');
      api.pickers.table().then(function (url) {
        var input = url && document.getElementById(inputId);
        if (!input) return;
        input.value = url;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
      }, function () {});
    };
    window.closeTablePicker = function () {};
    window.showToast = function (message, kind) { deprecated('showToast', 'PLUGIN_API.showToast'); api.showToast(message, kind); };
    window.TlcData = api.data;
    window.CancelJob = {
      show: function (jobId, opts) {
        deprecated('CancelJob', 'PLUGIN_API.jobs.confirmCancel()');
        if (!jobId) return;
        api.jobs.confirmCancel(jobId).then(function (result) {
          if (result && opts && typeof opts.onDone === 'function') opts.onDone(result);
        }, function (error) { api.showToast(error.message, 'error'); });
      },
    };
    window.cssVar = cssVar;
    window.formatLocalDate = formatLocalDate;
    if (api.libs.io) window.io = api.libs.io;
    // <tlc-table-field>'s Browse… opens the Hub's picker through the bridge, with the tables the field marks (its
    // `tagged`: a <tlc-table-list>'s tables, "Added"). The picker cannot see the page's other table fields from
    // here, so it does not mark their tables.
    window.TlcTableBrowser = {
      open: function (options) {
        var target = options && options.target;
        var field = target && typeof target.closest === 'function' ? target.closest('tlc-table-field') : null;
        var tagged = [].concat((field && field.tagged) || [], (options && options.tagged) || []);
        api.pickers.table({ tagged: tagged }).then(function (url) {
          if (!url || !target) return;
          target.value = url;
          target.dispatchEvent(new Event('input', { bubbles: true }));
          target.dispatchEvent(new Event('change', { bubbles: true }));
        }, function () {});
      },
    };
  }

  // The tables a picker request marks, as they travel to the Hub: [{url, label}], strings only.
  function marksOf(options) {
    var tagged = options && Array.isArray(options.tagged) ? options.tagged : [];
    return tagged.filter(function (mark) { return mark && typeof mark.url === 'string' && mark.url.trim(); })
      .map(function (mark) { return { url: mark.url, label: typeof mark.label === 'string' ? mark.label : '' }; });
  }

  // Runs a Hub component that registers itself (a custom element), in this frame.
  function register(source, name) {
    if (!source) return;
    try {
      new Function(source)();  // eslint-disable-line no-new-func
    } catch (error) {
      console.error('[3LC] Could not start ' + name + ' in the plugin frame:', error);
    }
  }

  // ── Loading the page ──

  // A Hub stylesheet: a URL to link, or `{css}`, its text.
  function addStyle(entry) {
    if (entry && typeof entry === 'object') {
      var style = document.createElement('style');
      style.textContent = String(entry.css || '');
      document.head.appendChild(style);
      return Promise.resolve();
    }
    return load('link', { rel: 'stylesheet', href: entry });
  }

  // A Hub library: a URL to load, or `{js}`, its text.
  function addScript(entry) {
    if (entry && typeof entry === 'object') {
      var script = document.createElement('script');
      script.text = String(entry.js || '');
      document.head.appendChild(script);
      return Promise.resolve();
    }
    return load('script', { src: entry });
  }

  function load(tag, attributes) {
    return new Promise(function (resolve) {
      var el = document.createElement(tag);
      Object.keys(attributes).forEach(function (name) { el[name] = attributes[name]; });
      el.onload = el.onerror = function () { resolve(); };
      document.head.appendChild(el);
    });
  }

  function runScripts(root) {
    // In document order, each external script loaded before the next one runs.
    return Array.prototype.reduce.call(root.querySelectorAll('script'), function (previous, old) {
      return previous.then(function () {
        var el = document.createElement('script');
        var loaded = Promise.resolve();
        if (old.src) {
          loaded = new Promise(function (resolve) { el.onload = el.onerror = function () { resolve(); }; });
          el.src = old.src;
        } else {
          el.textContent = old.textContent;
        }
        if (disposed) return;
        old.parentNode.replaceChild(el, old);
        return loaded;
      });
    }, Promise.resolve());
  }

  // The run's model (the plugin's request_model, whose JSON Schema the SDK serves in the page): a field named as one of
  // its properties gets the property's default and range where the markup sets none, before the page's scripts run.
  // One model for the page, the job and the tool.
  function applyRequestModel(root) {
    var block = root.querySelector('script[data-tlc-request-schema]');
    if (!block) return;
    block.parentNode.removeChild(block);
    var schema;
    try { schema = JSON.parse(block.textContent); } catch (error) { return; }
    requestSchema = schema;
    var properties = (schema && schema.properties) || {};
    Object.keys(properties).forEach(function (name) {
      var property = properties[name];
      // An optional value (`int | None`) is a choice of its type and null: the type holds the range.
      var shape = (property.anyOf || []).filter(function (form) { return form.type !== 'null'; })[0] || property;
      var fields = Array.prototype.filter.call(root.querySelectorAll('[name]'), function (el) {
        return el.getAttribute('name') === name && /^(INPUT|SELECT|TEXTAREA)$|-/.test(el.tagName) &&
          UNKEPT_INPUT_TYPES.indexOf(el.type) < 0;
      });
      fields.forEach(function (el) {
        var numeric = el.type === 'number' || el.type === 'range';
        var text = el.tagName === 'TEXTAREA' || /^(text|search|url|email|tel)$/.test(el.type);
        if (numeric) { bound(el, 'min', shape.minimum); bound(el, 'max', shape.maximum); }
        if (text) { bound(el, 'minlength', shape.minLength); bound(el, 'maxlength', shape.maxLength); }
        // A field whose value is a list (a <tlc-table-list>) takes the list's shortest length as its `min`.
        if (Array.isArray(el.value)) bound(el, 'min', shape.minItems);
        startAt(el, fields, property['default']);
      });
    });
  }
  function countWord(n) { return NUMBER_WORDS[n] || String(n); }
  // What a start button does, as its sentences name it: its text without a leading symbol ("↓ Export": "Export").
  function startAction(button) { return button.textContent.replace(/^[^\w\s]\s*/, '').trim(); }
  // `n` and `word`, in the plural unless n is 1: "1 row", "1,204 rows"; `plural` when it isn't the word and an "s".
  function countOf(n, word, plural) {
    return Number(n).toLocaleString() + ' ' + (n === 1 ? word : plural || word + 's');
  }
  function bound(el, attr, value) {
    if (typeof value === 'number' && !el.hasAttribute(attr)) el.setAttribute(attr, String(value));
  }
  function startAt(el, group, value) {
    if (value === undefined || value === null || typeof value === 'object') return;
    if (el.tagName === 'SELECT') {
      var options = Array.prototype.slice.call(el.options);
      if (options.some(function (option) { return option.hasAttribute('selected'); })) return;
      options.forEach(function (option) { if (option.value === String(value)) option.defaultSelected = option.selected = true; });
    } else if (el.type === 'checkbox') {
      if (typeof value === 'boolean' && !el.hasAttribute('checked')) el.defaultChecked = el.checked = value;
    } else if (el.type === 'radio') {
      if (group.some(function (other) { return other.hasAttribute('checked'); })) return;
      if (el.value === String(value)) el.defaultChecked = el.checked = true;
    } else if (el.tagName === 'TEXTAREA') {
      if (!el.defaultValue) el.defaultValue = String(value);
    } else if (!el.hasAttribute('value')) {
      el.setAttribute('value', String(value));
    }
  }

  // A page opened for tables (a table's action in the Hub, a link that names one): they go into the page's table
  // fields, in order, and those left over into its first table list, before the page's scripts run. The Hub reads
  // them from the launch or the address.
  function placeLaunched(root, context) {
    if (!context || context.resourceType !== 'table') return;
    var urls = (context.resourceUrls || []).map(String);
    var fields = root.querySelectorAll('tlc-table-field[name]');
    Array.prototype.forEach.call(fields, function (field, index) {
      if (urls[index] && !field.value) field.value = urls[index];
    });
    var list = root.querySelector('tlc-table-list[name]'), rest = urls.slice(fields.length);
    if (list && rest.length) list.value = rest;
  }

  function placeIcon(root, svg) {
    var heading = svg && root.querySelector('.plugin-hero h2');
    if (!heading) return;
    var text = heading.textContent.replace(/^[^\w\s]\s*/, '');
    heading.innerHTML = '<span class="plugin-hero-icon" style="display:inline-flex;align-items:center;'
      + 'justify-content:center;vertical-align:middle;width:1.1em;height:1.1em;flex:none;margin-right:6px">'
      + svg + '</span>';
    heading.appendChild(document.createTextNode(text));
  }

  // The page reads its address as it did inside the Hub: the frame's own address carries the Hub
  // page's query and hash, kept in step as the page or Back/Forward change them.
  var address = { search: '', hash: '' };
  function addressOf(state) {
    return { search: String((state && state.search) || '').replace(/^\?/, ''), hash: String((state && state.hash) || '').replace(/^#/, '') };
  }
  function sameAddress(state) {
    var other = addressOf(state);
    return other.search === address.search && other.hash === address.hash;
  }
  function mirrorAddress(state) {
    address = addressOf(state);
    history.replaceState(null, '', location.pathname + '?hub=' + encodeURIComponent(hubOrigin)
      + (address.search ? '&' + address.search : '') + (address.hash ? '#' + address.hash : ''));
  }

  // A path of the Hub's: one '/', not '//' or '/\', which a browser reads as another host.
  function isHubPath(text) {
    return text.charAt(0) === '/' && text.charAt(1) !== '/' && text.charAt(1) !== '\\';
  }

  // A link written as a Hub path ("/projects/p?…#datasets") resolves against the frame's own address,
  // the compute service, which has no such page: it answered 404 where the page had meant the Hub. Such
  // a click goes to the Hub instead, with nav.go, or nav.open where the person asked for a new tab. A
  // page's own handler that cancels the click still wins. Left alone: absolute and protocol-relative
  // links, `/api/` paths and `download` links, which mean the compute service, and fragments.
  function hubLinkPath(link) {
    var href = link.getAttribute('href') || '';
    if (!isHubPath(href)) return '';
    if (/^\/api(\/|$|\?|#)/.test(href) || link.hasAttribute('download')) return '';
    return href;
  }
  function routeHubLinks(api) {
    function onClick(event) {
      if (event.defaultPrevented || (event.type === 'click' && event.button !== 0) || (event.type === 'auxclick' && event.button !== 1)) return;
      var link = event.target && typeof event.target.closest === 'function' ? event.target.closest('a[href]') : null;
      var path = link ? hubLinkPath(link) : '';
      if (!path) return;
      event.preventDefault();
      var newTab = event.type === 'auxclick' || event.ctrlKey || event.metaKey || event.shiftKey
        || String(link.getAttribute('target') || '').toLowerCase() === '_blank';
      (newTab ? api.nav.open(hubOrigin + path) : api.nav.go(path)).catch(function (error) {
        console.error('[3LC] The Hub did not open ' + path + ':', error);
      });
    }
    document.addEventListener('click', onClick);
    document.addEventListener('auxclick', onClick);
    onDispose(function () {
      document.removeEventListener('click', onClick);
      document.removeEventListener('auxclick', onClick);
    });
  }

  // A `flow` page tells the Hub its height, and the Hub sizes the frame to it. A `fill` page is
  // sized by the Hub to the space it has and scrolls inside itself, so it reports nothing.
  function reportHeight(root) {
    // A formatting context contains child margins and floats in the measured box. The document's
    // scrollHeight is floored by the current iframe viewport, so measuring it can grow but never shrink.
    // The frame shows no scrollbar of its own: the Hub sizes it a moment after the page grows, and a scrollbar in
    // that moment narrows the whole page and widens it back.
    // `:where()` has no specificity and the rule comes first, so anything the page sets on these elements wins.
    var style = document.createElement('style');
    // A line the check or the start draws keeps one line's room while it is empty (`data-check-room`, `data-start-why`),
    // and a drawing's held height is measured on a box that holds its children's margins.
    style.textContent = ':where(html){overflow-y:hidden}:where(#tlc-plugin-root){display:flow-root}'
      + ':where([data-check-room]){display:flow-root;min-height:1lh}:where([data-start-why]){min-height:1lh}';
    document.head.insertBefore(style, document.head.firstChild);
    var last = 0;
    var observer = new ResizeObserver(function () {
      var box = root.getBoundingClientRect();
      var height = Math.ceil(box.top + window.scrollY + Math.max(box.height, root.scrollHeight));
      if (height !== last && port) { last = height; port.postMessage({ v: PROTOCOL, type: 'height', value: height }); }
    });
    observer.observe(root);
    onDispose(function () { observer.disconnect(); });
  }

  // ── A kept page's form ──
  // A page the Hub keeps (the `keep` capability) is hidden instead of closed while the person is elsewhere. Where it
  // has to load again all the same (a reload, the Hub ending a hidden page, Back to it), its form comes back as the
  // person left it: the Hub keeps it for this tab. A field is kept by its `name`, else its `id`. After the page's
  // scripts ran, the saved values go back into the fields that still take them, and then each field they changed
  // fires `input` and `change`, in the form's order, so what the page works out from its fields follows. The page's Reset, in
  // its shared heading, shows while the form differs from how the page started, and asks the Hub to start it over.
  var form = null;

  function fieldKind(el) {
    var tag = String(el.tagName || '').toLowerCase();
    if (tag === 'select') return el.multiple ? 'select-multiple' : 'select';
    if (tag === 'input') return String(el.type || 'text').toLowerCase();
    return tag;
  }

  function isField(el) {
    var tag = String(el.tagName || '').toLowerCase();
    if (tag === 'input') return UNKEPT_INPUT_TYPES.indexOf(fieldKind(el)) < 0;
    if (tag === 'select' || tag === 'textarea') return true;
    var registry = window.customElements, defined = tag.indexOf('-') > 0 && registry ? registry.get(tag) : null;
    return !!(defined && defined.formAssociated);
  }

  function fieldsIn(root) {
    return Array.prototype.filter.call(root.querySelectorAll('*'), function (el) {
      return isField(el) && String(el.getAttribute('autocomplete') || '').toLowerCase() !== 'off';
    });
  }

  // The page's fields by key, in document order: [{key, els}]. `named`: only those with a `name` and in the form's
  // modes (`inModes`), the run body's keys. Otherwise every field, so the kept form keeps what a person typed in a
  // field of another mode.
  function formGroups(root, named) {
    var groups = [], byKey = {}, inMode = named ? inModes(root) : null;
    fieldsIn(root).forEach(function (el) {
      var key = el.getAttribute('name') || (named ? '' : el.id);
      if (!key || (inMode && !inMode(el))) return;
      if (!byKey[key]) { byKey[key] = { key: key, els: [] }; groups.push(byKey[key]); }
      byKey[key].els.push(el);
    });
    return groups;
  }

  // Fields per mode: an element marked `data-modes="csv xlsx"` is used only while the field named by the
  // `data-mode-field` of the element around it ("format") has one of those values. Outside its modes it is hidden,
  // and the fields in it are left out of the run body, the fields a start waits for, and the validity it checks; what
  // a person typed in them stays, for when the mode comes back. The request model drops such fields the same way. A
  // `data-modes` with no `data-mode-field` around it is the page's own.
  var MODED = '[data-mode-field] [data-modes], [data-mode-field][data-modes]';
  function inModes(root) {
    if (!root.querySelector(MODED)) return function () { return true; };
    var values = {};
    function valueOf(name) {
      if (!Object.prototype.hasOwnProperty.call(values, name)) {
        var els = Array.prototype.filter.call(root.querySelectorAll('[name="' + CSS.escape(name) + '"]'), isField);
        var value = els.length ? readGroup(els) : null;
        values[name] = value === null || Array.isArray(value) ? '' : String(value);
      }
      return values[name];
    }
    return function (el) {
      for (var at = el.closest('[data-modes]'); at && root.contains(at); at = at.parentElement && at.parentElement.closest('[data-modes]')) {
        var holder = at.closest('[data-mode-field]');
        var modes = String(at.getAttribute('data-modes')).split(/\s+/);
        if (holder && modes.indexOf(valueOf(holder.getAttribute('data-mode-field'))) < 0) return false;
      }
      return true;
    };
  }

  function showModes(root) {
    var inMode = inModes(root);
    Array.prototype.forEach.call(root.querySelectorAll(MODED), function (el) {
      var shown = inMode(el);
      if (el.hidden === shown) el.hidden = !shown;
    });
  }

  function wireModes(root) {
    if (!root.querySelector(MODED)) return;
    // Hidden whatever display the page gives the element.
    var style = document.createElement('style');
    style.textContent = MODED.split(', ').map(function (rule) { return rule + '[hidden]'; }).join(', ') + '{display:none!important}';
    document.head.appendChild(style);
    function onEdit() { showModes(root); }
    root.addEventListener('input', onEdit, true);
    root.addEventListener('change', onEdit, true);
    onDispose(function () {
      root.removeEventListener('input', onEdit, true);
      root.removeEventListener('change', onEdit, true);
    });
    showModes(root);
  }

  function selectedValues(el) {
    return Array.prototype.filter.call(el.options || [], function (o) { return o.selected; }).map(function (o) { return String(o.value); });
  }

  // A field that is one checkbox: its value is whether it is ticked.
  function oneBox(els) { return els.length === 1 && fieldKind(els[0]) === 'checkbox'; }

  // A radio group: the checked one's value, or null. A checkbox: whether it is checked; several of one name: the
  // checked ones' values. A multiple select: its selected values. A field whose value is a list (a
  // <tlc-table-list>): the list. Anything else: its value; several of one name: a list.
  function readGroup(els) {
    var kind = fieldKind(els[0]);
    var checked = els.filter(function (el) { return el.checked === true; });
    if (kind === 'radio') return checked.length ? String(checked[0].value) : null;
    if (kind === 'checkbox') return els.length === 1 ? checked.length === 1 : checked.map(function (el) { return String(el.value); });
    var values = els.map(function (el) {
      if (fieldKind(el) === 'select-multiple') return selectedValues(el);
      if (Array.isArray(el.value)) return el.value.map(String);
      return String(el.value == null ? '' : el.value);
    });
    return values.length === 1 ? values[0] : values;
  }

  // Puts a saved value back; the fields it changed. A value a field no longer takes (an option gone, a number past
  // its range) leaves the page's own.
  function writeGroup(els, saved) {
    var kind = fieldKind(els[0]), changed = [];
    if (kind === 'radio') {
      var match = els.filter(function (el) { return String(el.value) === saved; })[0];
      if (match && !match.checked) { match.checked = true; changed.push(match); }
      return changed;
    }
    if (kind === 'checkbox') {
      els.forEach(function (el) {
        var on = els.length === 1 ? saved === true : Array.isArray(saved) && saved.indexOf(String(el.value)) >= 0;
        if (el.checked !== on) { el.checked = on; changed.push(el); }
      });
      return changed;
    }
    var values = els.length === 1 ? [saved] : (Array.isArray(saved) ? saved : []);
    els.forEach(function (el, i) {
      var value = values[i];
      if (fieldKind(el) === 'select-multiple') {
        if (!Array.isArray(value)) return;
        var before = selectedValues(el).join('\n');
        Array.prototype.forEach.call(el.options || [], function (o) { o.selected = value.indexOf(String(o.value)) >= 0; });
        if (selectedValues(el).join('\n') !== before) changed.push(el);
        return;
      }
      if (Array.isArray(el.value)) {
        if (!Array.isArray(value)) return;
        var had = JSON.stringify(el.value);
        if (JSON.stringify(value.map(String)) === had) return;
        el.value = value.map(String);
        if (JSON.stringify(el.value) !== had) changed.push(el);
        return;
      }
      var was = String(el.value == null ? '' : el.value);
      if (typeof value !== 'string' || value === was) return;
      el.value = value;
      if (String(el.value) !== value) el.value = was;
      else changed.push(el);
    });
    return changed;
  }

  // A named field set as a person sets it: its value, then `input` and `change`, so the page's drawing, the check and
  // the start follow, as they would after a person's edit. A field that holds text takes a number as its text and a
  // list as its lines. Whether the field changed.
  function setField(root, name, value) {
    var els = Array.prototype.filter.call(root.querySelectorAll('[name="' + CSS.escape(String(name)) + '"]'), isField);
    if (!els.length) return false;
    var kind = fieldKind(els[0]);
    var text = els.length === 1 && !Array.isArray(els[0].value) && kind !== 'select-multiple' && kind !== 'checkbox';
    var given = kind === 'radio' ? String(value) : !text ? value
      : Array.isArray(value) ? value.join('\n') : value == null ? '' : String(value);
    var changed = writeGroup(els, given);
    (changed.length ? changed : els.slice(0, 1)).forEach(function (el) {
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    });
    return changed.length > 0;
  }

  function formSnapshot(root) {
    var out = {};
    formGroups(root, false).forEach(function (group) { out[group.key] = readGroup(group.els); });
    return out;
  }

  // The named fields as a run body: numbers for number and range inputs, the rest as kept. An empty number field
  // is left out, so the request model's default applies.
  function formValues(root) {
    var out = {};
    formGroups(root, true).forEach(function (group) {
      var value = readGroup(group.els), kind = fieldKind(group.els[0]);
      if (kind === 'number' || kind === 'range') {
        value = Array.isArray(value) ? value.map(toNumber) : toNumber(value);
        if (value === null) return;
      }
      out[group.key] = value;
    });
    return out;
  }

  function toNumber(text) { return text === '' || text === null ? null : Number(text); }

  function keepForm(root, init) {
    if ((init.capabilities || []).indexOf('keep') < 0) return;
    form = { root: root, defaults: JSON.stringify(formSnapshot(root)), timer: null, button: null, resetting: false };
    var saved = init.state && init.state.fields;
    if (saved) {
      var changed = [];
      formGroups(root, false).forEach(function (group) {
        if (Object.prototype.hasOwnProperty.call(saved, group.key)) changed = changed.concat(writeGroup(group.els, saved[group.key]));
      });
      changed.forEach(function (el) {
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
      });
    }
    form.button = resetButton(root);
    function onEdit() {
      refreshReset();
      clearTimeout(form.timer);
      form.timer = setTimeout(saveState, STATE_SAVE_DELAY_MS);
    }
    root.addEventListener('input', onEdit, true);
    root.addEventListener('change', onEdit, true);
    refreshReset();
    onDispose(function () {
      clearTimeout(form.timer);
      root.removeEventListener('input', onEdit, true);
      root.removeEventListener('change', onEdit, true);
    });
  }

  // The form to the Hub, now: after the last edit, and when the page is hidden or left.
  function saveState() {
    if (!form || form.resetting || !port) return;
    clearTimeout(form.timer);
    form.timer = null;
    port.postMessage({ v: PROTOCOL, type: 'state', fields: formSnapshot(form.root), search: address.search });
  }

  // The same Reset on every kept page, in its shared heading (its look is the Hub's: plugin-common.css).
  function resetButton(root) {
    var heading = root.querySelector('.plugin-page-heading');
    if (!heading) return null;
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-ghost btn-sm plugin-page-reset';
    button.textContent = RESET_LABEL;
    button.title = RESET_TITLE;
    button.addEventListener('click', function () {
      form.resetting = true;
      clearTimeout(form.timer);
      call('state.reset', []).catch(function (error) {
        form.resetting = false;
        console.error('[3LC] The Hub could not start this page over:', error);
      });
    });
    heading.appendChild(button);
    return button;
  }

  // Shown while the form differs from how the page started; kept in its place otherwise, so the heading never moves.
  function refreshReset() {
    if (!form || !form.button) return;
    form.button.style.visibility = JSON.stringify(formSnapshot(form.root)) === form.defaults ? 'hidden' : '';
  }

  function onPortMessage(event) {
    var data = event.data;
    if (!data || data.v !== PROTOCOL) return;
    if (data.type === 'reply' && pending[data.id]) {
      var request = pending[data.id];
      delete pending[data.id];
      clearTimeout(request.timer);
      request.cleanup();
      if (data.ok) request.resolve(data.value);
      else request.reject(failure((data.error && data.error.code) || 'error', (data.error && data.error.message) || 'The Hub refused the request.', data.error));
    } else if (data.type === 'event') {
      if (data.name === 'runTarget') {
        runTarget = data.value;
        notify('runTarget', runTarget);
      } else if (data.name === 'nav') {
        mirrorAddress(data.value);
        notify('nav', data.value);
      } else if (data.name === 'theme') {
        switchTheme(String(data.value || ''));
      } else if (data.name === 'visibility') {
        hideByHub(data.value === 'hidden');
      } else if (data.name === 'closed') {
        closePort('The Hub closed this page.');
      }
    } else if (data.type === 'tool' && typeof data.id === 'number' && typeof data.name === 'string') {
      runTool(data);
    }
  }

  // A page that cannot start says why instead of staying blank.
  function showFailure(error) {
    console.error('[3LC] The plugin page could not start:', error);
    var root = document.getElementById('tlc-plugin-root');
    if (root) root.textContent = 'This plugin page could not start: ' + ((error && error.message) || String(error));
  }

  // The Hub's contract (MAJOR.MINOR) must be this runtime's: the calls behave differently across them (from 0.7
  // jobs.cancel cancels at once; before, it asked). An unknown one (an older Hub says none) is let through.
  function contractMismatch(hubContract) {
    var hub = /^(\d+)\.(\d+)/.exec(String(hubContract || '')), own = /^(\d+)\.(\d+)/.exec(FRAME_VERSION);
    if (!hub || !own || (hub[1] === own[1] && hub[2] === own[2])) return '';
    var hubOlder = Number(hub[1]) < Number(own[1]) || (hub[1] === own[1] && Number(hub[2]) < Number(own[2]));
    return 'This Hub runs plugin contract ' + hub[0] + ' and this compute service ' + own[0] + '. Update the '
      + (hubOlder ? 'Hub' : 'compute service') + ' to open this plugin page.';
  }

  // A new theme reaches every surface of the page at once. The Hub's styles turn transitions off under
  // .theme-switching, so no surface eases into the theme at its own pace; they are back on the frame after.
  function switchTheme(name) {
    var html = document.documentElement;
    if (html.getAttribute('data-theme') === name) return;
    html.classList.add('theme-switching');
    html.setAttribute('data-theme', name);
    void getComputedStyle(document.body || html).color;
    requestAnimationFrame(function () { html.classList.remove('theme-switching'); });
  }

  function start(init) {
    var mismatch = contractMismatch(init.contractVersion);
    if (mismatch) return Promise.reject(failure('unsupported', mismatch));
    // A kept page that loads again while hidden (a reload of its frame) starts hidden.
    if (init.hidden === true) hideByHub(true);
    var html = document.documentElement;
    if (init.theme) html.setAttribute('data-theme', init.theme);
    if (init.rootStyle) html.style.cssText = init.rootStyle;
    if (init.bodyClass) document.body.className = init.bodyClass;
    if (init.layout === 'fill') html.setAttribute('data-tlc-layout', 'fill');
    mirrorAddress({ search: init.search, hash: init.hash });
    var styles = (init.styles || []).map(addStyle);
    var libraries = (init.scripts || []).reduce(function (previous, entry) {
      return previous.then(function () { return addScript(entry); });
    }, Promise.resolve());
    return Promise.all(styles.concat([libraries])).then(function () {
      if (disposed) return;
      var api = buildApi(init);
      window.PLUGIN_API = api;
      /* SDK_JOB_TRACKER */
      ['start', 'track', 'run', 'on', 'list', 'connect', 'watch'].forEach(function (name) { api.jobs[name] = window.PluginJobs[name]; });
      installGlobals(api);
      routeHubLinks(api);
      register(init.components && init.components.tableField, '<tlc-table-field>');
      register(init.components && init.components.tableList, '<tlc-table-list>');
      register(init.components && init.components.jobList, '<tlc-job-list>');
      var root = document.getElementById('tlc-plugin-root');
      root.innerHTML = init.html;
      applyRequestModel(root);
      placeLaunched(root, init.context);
      placeIcon(root, init.icon);
      wireModes(root);
      if (init.layout !== 'fill') reportHeight(root);
      return runScripts(root).then(function () {
        if (disposed) return;
        scriptsRan = true;
        ready.splice(0).forEach(function (callback) {
          try { callback(); } catch (error) { console.error('[3LC] A page component failed to start:', error); }
        });
        showModes(root);
        wireCheckLists();
        wireStart();
        keepForm(root, init);
        if (!toolsSaid) sayTools();
      });
    });
  }

  window.addEventListener('message', function (event) {
    var data = event.data;
    if (disposed || port || !hubOrigin || event.source !== window.parent || event.origin !== hubOrigin) return;
    if (!data || data.v !== PROTOCOL || !event.ports || !event.ports[0]) return;
    if (data.type === 'resume' && suspended) { resume(data, event.ports[0]); return; }
    if (data.type !== 'init' || started) return;
    started = true;
    port = event.ports[0];
    port.onmessage = onPortMessage;
    start(data).catch(showFailure);
  });

  // Left: the form goes to the Hub first. Into the back/forward cache (`persisted`), the page waits for the Hub
  // again; otherwise it is gone.
  window.addEventListener('pagehide', function (event) {
    saveState();
    if (event && event.persisted) suspend();
    else closePort('The plugin page was unloaded.');
  });
  // Back from the cache: a page that was talking to the Hub asks for a new port; one the Hub had not started yet
  // says it is ready again.
  window.addEventListener('pageshow', function (event) {
    if (!event || !event.persisted || !hubOrigin) return;
    if (suspended) window.parent.postMessage({ tlc: 'plugin-frame', v: PROTOCOL, type: 'resume' }, hubOrigin);
    else if (!started) postReady();
  });

  function postReady() {
    window.parent.postMessage({ tlc: 'plugin-frame', v: PROTOCOL, type: 'ready', frameVersion: FRAME_VERSION, inlineAssets: 1 }, hubOrigin);
  }
  if (hubOrigin) postReady();
})();
