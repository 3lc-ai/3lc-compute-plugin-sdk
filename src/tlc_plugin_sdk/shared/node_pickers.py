# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: E501 — the embedded CSS/JS keeps its own line lengths
"""Shared client widgets: the size and location pickers of a provider's create page.

A provider's page that creates nodes is composed from shared parts over the provider contract:
the Hub's Connection chooser (``PLUGIN_API.connections.choose()``), and these two pickers, which
read the provider's own ``catalog`` and ``locations`` answers as the chosen Connection through
``PLUGIN_API.nodes.catalog`` and ``PLUGIN_API.nodes.locations``. The page keeps its layout and
decides which of the two comes first.

Ask for them by giving any element of the fragment the class ``tlc-node-pickers``
(:data:`NODE_PICKERS_MARKER`); the worker's ``/ui`` handler then injects the catalogue table and
:data:`NODE_PICKERS_JS` ahead of the fragment's own script and ``window.TlcNodePickers`` is
available::

    var connection = await PLUGIN_API.connections.choose();     // {id, name}, or null when closed
    var connectionId = connection ? connection.id : null;
    var sizes = TlcNodePickers.sizes(document.getElementById('sizes'), {
      connectionId: connectionId,
      kinds: ['gpu', 'cpu'],                 // more than one shows the GPU / CPU switch
      kind: 'gpu',                           // the kind to start with; the first of `kinds` when left out
      pricing: 'on_demand',                  // or 'spot': which of a size's two prices the table shows
      value: 'Standard_NC4as_T4_v3',         // a size to start with (a node being copied)
      onSelect: function(offer, state) {
        if (!state.loading) places.setNodeType(offer ? offer.id : '');
      },
      onState: ready,
    });
    var places = TlcNodePickers.locations(document.getElementById('location'), {
      connectionId: connectionId,
      label: 'Region',
      onChange: function(id, location) { sizes.setLocation(id, location && location.label); },
      onState: ready,
    });
    // A node starts with a size the current catalog offers, once the places have answered.
    function ready() {
      var place = places.getState();
      start.disabled = !sizes.getSelected() || place.loading || (place.failed && !place.value);
    }
    ready();

**The size picker** lists the catalog's offers in a table: name, GPU model, count and memory (for
GPU sizes), vCPUs, RAM, the provider's own declared columns, the price per hour and whether the
size can start now. A click on a row, or its radio button, chooses it; a size that cannot start
now (``available`` false) is listed with the provider's reason and cannot be chosen. A
``value`` that names one stays wanted, unchosen, and is chosen when a later catalog (another
location, a reload) offers it. Every column sorts except a
provider's ``string`` column, which the search box reads instead; a ``float`` column sorts as a
number. Above the table are the search box and the filters, each shown when the offers carry that
fact, and the chosen size stays listed whatever they say.

The filters "Min GPUs", "Min GPU memory", "Min vCPUs", "Min RAM" and "Max price per hour" are the
conditions ``hub.query`` (Hub and Compute Service 1.4) puts on a list's columns, on these
``Offer`` fields: ``gpu_count``, ``gpu_memory_gb``, ``vcpus`` and ``memory_gb`` at least the
number given, and ``hourly`` at most (``hourly_spot`` while the picker shows spot prices), each
bound included. A size without the fact does not pass a filter on it: for the picker a size
without GPUs has no GPU count, and a price it shows as unknown (also one that rounds to zero) is
no price. Two controls are the picker's own, never sent as a query, and mean something else:
"Available only" hides only the sizes known not to start, while a query for ``available`` true
also leaves out those the provider cannot tell; and the search box keeps a size when every word
typed is somewhere in its text, while a query's ``text`` keeps a value holding any of its words,
in one column.

Prices print in the size's own currency and are never converted: an unknown price is "—", a
catalog in several currencies sorts each currency apart, and the price filter is offered only
when every price is in one currency. A price is quoted for one location, so ``setLocation(id,
label)`` fetches the catalog again; the choice is kept when the size is still offered. When no
size listed can start (quota, or not offered there) the picker says so and names the place, by
``label`` when the page passes it. A long catalog scrolls inside the picker under its header, and
the chosen size is kept in view when a catalog arrives. While a new answer
is on its way the list can be read but not used; another Connection, or a lookup that fails, takes
the list away, and Retry chooses the same size again when it is back.

``getSelected()`` is the size a node can be started with now: the chosen ``Offer`` as the
current catalog answers it, or ``null``. A page starts a node only with it. While a catalog is
being asked for (another location or kind, a reload) it is ``null``, since the chosen size's
price and availability were answered for something else; the size stays marked in the list and is
chosen again if the new catalog offers it. ``onSelect(offer, {loading})`` is called every time
``getSelected()`` changes: with the size when the person chooses one and when a new catalog
reprices it, and with ``null`` when a lookup starts with a size chosen (``loading`` true: the
answer is on its way) and when that lookup ends without the size, which is no longer listed or
cannot start, or fails (``loading`` false). A lookup that starts and ends with no size chosen is
not told here. ``isLoading()`` says whether a catalog is being asked for. The rest of the handle:
``getState()``, ``setConnection(id)``, ``setLocation(id, label)``, ``setKind(kind)``,
``setPricing(pricing)``, ``reload()`` and ``destroy()``.

**The location picker** is a labelled list of the places the provider answers for the chosen size
(``setNodeType(id)``; every place before a size is chosen). A place where the size is not offered
cannot be chosen. The Connection's default location starts selected, and stays the fallback when
a new size is not offered where the person had chosen, which the picker then says. A failed
lookup, or another Connection, empties the list and reports ``''``. A provider that places each node itself
(no default) gets a first entry that leaves the choice to it. ``onChange(id, location)`` is
called whenever the chosen place changes, the first answer included. The handle: ``getValue()``,
``isLoading()`` (the places are being asked for, so the value may still move; false once the
lookup has ended, failed or not), ``getState()``, ``setValue(id)`` (false for a place that cannot
be chosen), ``setConnection(id)``, ``setNodeType(id)``, ``reload()`` and ``destroy()``.
``getValue()`` is a place the current answer lists, or ``''``. A ``value`` to start with, and a
``setValue(id)`` while no answer lists the places (one is on its way, or the last lookup failed),
is the place wanted: it becomes the value when an answer offers it, a Retry or ``reload()``
included, and the chosen place is wanted again in the same way after a lookup that failed.

**What the page can use** is each picker's state: ``sizes.getState()`` is ``{selected, loading,
failed}`` and ``places.getState()`` is ``{value, loading, failed}``. ``selected`` and ``value``
are ``getSelected()`` and ``getValue()``; ``loading`` is true from the start of a lookup to its
end; ``failed`` is true when the last lookup failed or answered with an error, until the next one
starts. What a failure means is the page's call. ``failed`` is also true when an answer carries
an ``error`` and still lists what it could: a catalog whose stock could not be read, or the
Connection's default place when it may not list the others. So on its own it does not mean that
nothing can be started. Only a failure that leaves no size or no place chosen stops a start: a
lookup of locations that fails empties the list, and the person's place is lost with it. A page
says that the sizes could not be read only when ``failed`` and no size is chosen, and the same
for the places.
``onState(state)`` is called on every change of
it: when a lookup starts, when it ends (also on the choice already made) or fails, and when the
choice changes. It is not called for the state a picker is mounted in, which the page reads from
the handle, as ``ready()`` does above. ``onSelect`` and ``onChange`` are called before it.

Both pickers wait, and look nothing up, while ``connectionId`` is ``null``, ``undefined`` or
``''`` (no Connection chosen yet); they say that they are loading, and show a failed lookup with a
Retry button. Each lookup takes out a grant for the Connection, so answers are kept per Connection
for the page's life and shared by the pickers on it; a failed lookup is not kept. ``reload()`` on
either picker forgets everything kept for its Connection, the other picker's answers included, and
asks again: stock and quota words age, so give the page a refresh control that calls it on both.
Everything a provider answers is written as text.
"""

from __future__ import annotations

NODE_PICKERS_MARKER = "tlc-node-pickers"

#: The columns of a provider's own the size picker shows: the contract's ``MAX_CATALOG_COLUMNS``,
#: repeated here so a worker that serves a page does not import the provider contract.
MAX_EXTRA_COLUMNS = 6

NODE_PICKERS_CSS = r"""
.tnp-status { font-size: 12.5px; color: var(--text-muted, #7a8290); display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.tnp-status.tnp-on { margin: 0 0 8px; }
.tnp-place .tnp-status.tnp-on { margin: 4px 0 0; }
.tnp-retry[hidden] { display: none; }
.tnp-status.tnp-bad { color: var(--bad, #d05353); }
.tnp-status.tnp-notice {
  font-size: 13px; color: var(--text, inherit); padding: 8px 12px; border-radius: 8px;
  border-left: 3px solid var(--badge-yellow-text, #b7791f); background: var(--bg-subtle, rgba(183, 121, 31, 0.08));
}
.tnp-retry, .tnp-kinds label {
  font: inherit; font-size: 11.5px; font-weight: 600; padding: 4px 10px; border-radius: 8px; cursor: pointer;
  color: inherit; background: var(--bg-card, transparent); border: 1px solid var(--border, #d0d4dc);
}
.tnp-retry:focus-visible, .tnp-kinds input:focus-visible + span { outline: 2px solid var(--ac, var(--accent, #4f7be8)); outline-offset: 2px; }
.tnp-kinds { border: 0; padding: 0; margin: 0 0 8px; display: flex; gap: 6px; align-items: center; }
.tnp-kinds legend { float: left; padding: 0; margin-right: 4px; font-size: 11.5px; color: var(--text-muted, #7a8290); }
.tnp-kinds label { position: relative; display: inline-flex; }
.tnp-kinds input { position: absolute; opacity: 0; inset: 0; margin: 0; cursor: pointer; }
.tnp-kinds label:has(input:checked) { border-color: var(--ac, var(--accent, #4f7be8)); background: var(--ac-soft, rgba(79,123,232,.14)); }
.tnp-filters { display: flex; flex-wrap: wrap; gap: 8px 14px; align-items: center; margin: 0 0 8px; font-size: 11.5px; color: var(--text-muted, #7a8290); }
.tnp-filters:empty { display: none; }
.tnp-filters label { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.tnp-filters input[type="number"], .tnp-place select {
  font: inherit; font-size: 12.5px; padding: 5px 8px; border: 1px solid var(--border, #d0d4dc); border-radius: 8px;
  background: var(--bg-card, transparent); color: var(--text, inherit);
}
.tnp-filters input[type="number"] { width: 74px; }
.tnp-filters input[type="checkbox"] { margin: 0; accent-color: var(--ac, var(--accent, #4f7be8)); }
.tnp-filters input:focus-visible, .tnp-place select:focus-visible { outline: none; border-color: var(--ac, var(--accent, #4f7be8)); box-shadow: 0 0 0 2px var(--ac-soft, rgba(79,123,232,.18)); }
.tnp-sizes[aria-busy="true"] .tcl-wrap { opacity: .55; }
/* A long catalog scrolls inside the picker, under its header, so the page keeps a normal height. In px: inside a
   frame as tall as its content, a viewport unit is the content's own height. */
.tnp-sizes .tcl-wrap { max-height: 440px; overflow-y: auto; scroll-padding-top: 38px; }
.tnp-sizes .tcl thead th { background: var(--bg-card, var(--bg, Canvas)); }
.tnp-sizes .tcl .tcl-st { white-space: normal; }
.tnp-sizes .tcl th, .tnp-sizes .tcl td { padding-left: 9px; padding-right: 9px; }
.tnp-sizes .tcl th.tcl-num, .tnp-sizes .tcl td.tcl-num, .tnp-sizes .tcl th.tcl-price, .tnp-sizes .tcl td.tcl-price { min-width: 0; }
.tnp-filters[hidden] { display: none; }
.tnp-place { display: flex; flex-direction: column; gap: 4px; align-items: flex-start; }
.tnp-place label { font-size: 11.5px; font-weight: 600; color: var(--text-muted, #7a8290); }
.tnp-place select { min-width: 240px; max-width: 100%; }
@media (prefers-reduced-motion: no-preference) { .tnp-sizes .tcl-wrap { transition: opacity .12s ease; } }
"""

NODE_PICKERS_JS = (
    r"""
// ── Shared size and location pickers of a provider's create page ──
(function(){
  if (window.TlcNodePickers) { return; }
  var CSS = """
    + repr(NODE_PICKERS_CSS)
    + r""";
  var MAX_COLUMNS = """
    + str(MAX_EXTRA_COLUMNS)
    + r""";
  var seq = 0;
  function ensureCss() {
    if (document.getElementById('tnp-css')) return;
    var s = document.createElement('style'); s.id = 'tnp-css'; s.textContent = CSS; document.head.appendChild(s);
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }
  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function text(v) { return typeof v === 'string' ? v : ''; }
  function reason(error) { return (error && error.message) || 'The lookup failed.'; }

  // ── What a provider answered, kept per Connection for the page's life ──

  // The Connection a picker asks as, or null while there is none: nothing is looked up without one.
  function connection(id) { return id === undefined || id === null || id === '' ? null : String(id); }

  var kept = {};
  function lookups(connectionId) {
    var id = connection(connectionId);
    if (id === null) throw new Error('A lookup names the Connection it acts as.');
    if (kept[id]) return kept[id];
    var answers = {};
    // One request per question. A failed lookup, or an answer that says why it is short, is asked again next time.
    function once(key, ask) {
      if (!answers[key]) {
        var asked = answers[key] = new Promise(function(resolve) { resolve(ask()); }).then(function(answer) {
          answer = answer && typeof answer === 'object' ? answer : {};
          if (answer.error && answers[key] === asked) delete answers[key];
          return answer;
        }, function(error) {
          if (answers[key] === asked) delete answers[key];
          throw error;
        });
      }
      return answers[key];
    }
    function nodes() {
      var api = window.PLUGIN_API;
      if (!api || !api.nodes || typeof api.nodes.catalog !== 'function') throw new Error('This Hub does not offer node sizes to a plugin page. Update the Hub.');
      return api.nodes;
    }
    function catalog(kind, location) {
      kind = String(kind || 'gpu'); location = String(location || '');
      var key = 'catalog ' + kind + ' ' + location, unplaced = answers['catalog ' + kind + ' '];
      function ask() { return once(key, function() { return nodes().catalog({ connection_id: id, kind: kind, location: location }); }); }
      if (answers[key] || !location || !unplaced) return ask();
      // A catalog asked without a location is priced in the Connection's default one: it answers for that location too.
      return unplaced.then(function(answer) { return !answer.error && answer.location === location ? answer : ask(); }, ask);
    }
    function locations(nodeType) {
      nodeType = String(nodeType || '');
      return once('locations ' + nodeType, function() { return nodes().locations({ connection_id: id, node_type: nodeType }); });
    }
    kept[id] = { connectionId: id, catalog: catalog, locations: locations, forget: function() { answers = {}; } };
    return kept[id];
  }

  // The line beside a picker that says it is waiting, loading or failed: one live region that is always there,
  // which announces a failure at once, and a Retry button beside it.
  function statusLine(retry) {
    var line = el('div', 'tnp-status');
    var words = el('span'); words.setAttribute('role', 'status');
    var again = el('button', 'tnp-retry', 'Retry'); again.type = 'button'; again.hidden = true;
    words.tabIndex = -1;
    // The button goes as the lookup starts again: the focus moves to the line that says how it goes.
    again.addEventListener('click', function() { words.focus({ preventScroll: true }); retry(); });
    line.appendChild(words); line.appendChild(again);
    // A notice is not a failure: nothing to retry, but a person must not miss it.
    function set(message, failed, notice) {
      line.className = 'tnp-status' + (message ? ' tnp-on' : '') + (failed ? ' tnp-bad' : '') + (notice && message ? ' tnp-notice' : '');
      words.setAttribute('aria-live', failed ? 'assertive' : 'polite');
      words.textContent = message || '';
      again.hidden = !failed;
    }
    return { el: line, words: words, say: function(message) { set(message, false); }, fail: function(message) { set(message, true); },
      notice: function(message) { set(message, false, true); } };
  }

  // ── Sizes ──

  var FILTERS = [
    { key: 'gpu_count', label: 'Min GPUs', gpu: true, value: function(o) { return o.gpu_count > 0 ? o.gpu_count : null; }, pass: function(v, n) { return v >= n; } },
    { key: 'gpu_memory_gb', label: 'Min GPU memory (GB)', gpu: true, value: function(o) { return o.gpu_memory_gb; }, pass: function(v, n) { return v >= n; } },
    { key: 'vcpus', label: 'Min vCPUs', value: function(o) { return o.vcpus; }, pass: function(v, n) { return v >= n; } },
    { key: 'memory_gb', label: 'Min RAM (GB)', value: function(o) { return o.memory_gb; }, pass: function(v, n) { return v >= n; } },
  ];

  function sizes(container, opts) {
    if (!container) throw new Error('TlcNodePickers.sizes: container is required');
    if (!window.TlcCatalog) throw new Error('TlcNodePickers.sizes: the catalogue table is not loaded');
    ensureCss();
    opts = opts || {};
    var kinds = (opts.kinds && opts.kinds.length ? opts.kinds : [opts.kind || 'gpu']).map(String);
    var state = {
      connectionId: connection(opts.connectionId),
      kind: String(opts.kind || kinds[0]),
      location: String(opts.location || ''),
      locationLabel: String(opts.locationLabel || ''),   // the place's name, for what the picker says about it
      pricing: opts.pricing === 'spot' ? 'spot' : 'on_demand',
      wanted: String(opts.value || ''),   // the size to choose, by id, once a catalog lists it
      selected: null,                     // the chosen offer, as the current catalog answers it
      loading: false,
      failed: false,                      // the last lookup failed, or answered with an error
      noneIn: null,                       // the catalog the picker says no size of can be started
      offers: [],
      limits: {},                         // filter key -> number
      availableOnly: false,
      request: 0,
      alive: true,
    };
    var table = null, shape = '';

    container.classList.add('tnp-sizes');
    container.textContent = '';
    var kindBox = el('fieldset', 'tnp-kinds');
    if (kinds.length > 1) {
      kindBox.appendChild(el('legend', null, 'Kind'));
      var kindName = 'tnp-kind-' + (++seq);
      kinds.forEach(function(kind) {
        var label = el('label'), radio = el('input');
        radio.type = 'radio'; radio.name = kindName; radio.value = kind; radio.checked = kind === state.kind;
        radio.addEventListener('change', function() { if (radio.checked) handle.setKind(kind); });
        label.appendChild(radio); label.appendChild(el('span', null, kind === 'gpu' ? 'GPU' : kind === 'cpu' ? 'CPU' : kind));
        kindBox.appendChild(label);
      });
      container.appendChild(kindBox);
    }
    var status = statusLine(function() { handle.reload(); });
    var filterBox = el('div', 'tnp-filters'); filterBox.setAttribute('role', 'group'); filterBox.setAttribute('aria-label', 'Filter sizes');
    var body = el('div');
    container.appendChild(status.el); container.appendChild(filterBox); container.appendChild(body);

    function price(offer) { var v = state.pricing === 'spot' ? offer.hourly_spot : offer.hourly; return window.TlcCatalog.priced(v) ? v : null; }
    // The one currency every priced offer is in, or '' when there are none or several.
    function oneCurrency() {
      var found = {};
      state.offers.forEach(function(o) { if (price(o) !== null) found[text(o.currency) || 'USD'] = true; });
      var codes = Object.keys(found);
      return codes.length === 1 ? codes[0] : '';
    }
    function known(get) { return state.offers.some(function(o) { var v = get(o); return isNum(v); }); }
    // The filters these offers can answer; one that is not shown never hides a size.
    function activeFilters() {
      var list = FILTERS.filter(function(f) { return (!f.gpu || state.kind === 'gpu') && known(f.value); });
      var currency = oneCurrency();
      if (currency) list.push({ key: 'price', label: 'Max price per hour (' + currency + ')', step: 'any', value: price, pass: function(v, n) { return v <= n; } });
      return list;
    }
    function canHideUnavailable() { return state.offers.some(function(o) { return o.available === false; }); }
    function passes(offer) {
      if (state.selected && offer.id === state.selected.id) return true;   // the chosen size stays in view
      if (state.availableOnly && canHideUnavailable() && offer.available === false) return false;
      return activeFilters().every(function(f) {
        var limit = state.limits[f.key];
        if (!isNum(limit)) return true;
        var v = f.value(offer);
        return isNum(v) && f.pass(v, limit);
      });
    }
    function drawFilters() {
      filterBox.textContent = '';
      activeFilters().forEach(function(f) {
        var label = el('label', null, f.label + ' '), input = el('input');
        input.type = 'number'; input.min = '0'; input.step = f.step || '1'; input.inputMode = f.step ? 'decimal' : 'numeric';
        if (isNum(state.limits[f.key])) input.value = String(state.limits[f.key]);
        input.addEventListener('input', function() {
          var n = input.value === '' ? NaN : Number(input.value);
          if (isNum(n) && n >= 0) state.limits[f.key] = n; else delete state.limits[f.key];
          if (table) table.refresh();
        });
        label.appendChild(input); filterBox.appendChild(label);
      });
      if (canHideUnavailable()) {
        var only = el('label'), box = el('input');
        box.type = 'checkbox'; box.checked = state.availableOnly;
        box.addEventListener('change', function() { state.availableOnly = box.checked; if (table) table.refresh(); });
        only.appendChild(box); only.appendChild(document.createTextNode(' Available only'));
        filterBox.appendChild(only);
      }
    }

    function name(offer) { return text(offer.label) || text(offer.id); }
    function columnsFor(catalog) {
      var columns = [{ key: 'label', label: 'Size', type: 'text', value: name,
        sub: function(o) { return [o.label && o.label !== o.id ? o.id : '', text(o.description)].filter(Boolean).join(' · '); },
        tag: function(o) { return o.recommended === true ? 'recommended' : ''; } }];
      if (state.kind === 'gpu') {
        columns.push({ key: 'gpu_name', label: 'GPU' });
        columns.push({ key: 'gpu_count', label: 'GPUs', type: 'num', value: function(o) { return o.gpu_count > 0 ? o.gpu_count : null; } });
        columns.push({ key: 'gpu_memory_gb', label: 'GPU memory', type: 'num', unit: 'GB', priority: 3 });
      }
      columns.push({ key: 'vcpus', label: 'vCPUs', type: 'num' });
      columns.push({ key: 'memory_gb', label: 'RAM', type: 'num', unit: 'GB' });
      // The provider's own columns: a `float` one sorts, a `string` one is searched.
      (Array.isArray(catalog.columns) ? catalog.columns : []).slice(0, MAX_COLUMNS).forEach(function(c) {
        if (!c || typeof c.key !== 'string' || !c.key) return;
        var num = c.type === 'float';
        columns.push({ key: 'cell ' + c.key, label: text(c.label) || c.key, type: num ? 'num' : undefined, sortable: num, priority: 3,
          value: function(o) { var v = o.cells && typeof o.cells === 'object' ? o.cells[c.key] : undefined; return num ? (isNum(v) ? v : null) : text(v); } });
      });
      columns.push({ key: 'price', label: 'Price', type: 'price', value: price, currency: function(o) { return text(o.currency) || 'USD'; } });
      if (state.offers.some(function(o) { return typeof o.available === 'boolean' || text(o.capacity); })) {
        var availability = function(o) {
          if (o.available === false) return { level: 'bad', text: text(o.unavailable_reason) || 'Not available' };
          if (o.available === true) return { level: 'ok', text: text(o.capacity) || 'Available' };
          return { level: 'muted', text: text(o.capacity) || 'Not known' };
        };
        // `value` is what the search box reads.
        columns.push({ key: 'available', label: 'Availability', type: 'status', status: availability, value: function(o) { return availability(o).text; } });
      }
      return columns;
    }

    // The page hears every change of what it can use: the size, whether an answer is on its way, whether the last
    // lookup failed. The state the picker is mounted in is read from the handle.
    var heard = null;
    function usable() { return { selected: state.selected, loading: state.loading, failed: state.failed }; }
    function announce() {
      var now = usable(), first = !heard;
      var same = heard && heard.selected === now.selected && heard.loading === now.loading && heard.failed === now.failed;
      heard = now;
      if (!first && !same && typeof opts.onState === 'function') opts.onState(now);
    }
    // onSelect hears each change of the size, or of whether its answer is on its way, once.
    var toldOffer = null, toldLoading = false;
    function told() {
      if (state.selected === toldOffer && state.loading === toldLoading) return;
      toldOffer = state.selected; toldLoading = state.loading;
      if (typeof opts.onSelect === 'function') opts.onSelect(toldOffer, { loading: toldLoading });
    }
    function select(offer, tell) {
      state.selected = offer || null;
      if (offer) state.wanted = String(offer.id);
      if (table) table.setSelected(offer ? offer.id : '');
      if (tell) told();
    }
    // The chosen size was answered for what was asked before: until the new answer it is no size to start a node
    // with. It stays marked in the list, and is chosen again when the new catalog offers it.
    function withhold() {
      if (!state.selected) return;
      state.selected = null;
      told();
    }

    // The chosen size is in view in a list that scrolls. Only the list moves, never the page.
    function reveal() {
      var wrap = body.querySelector('.tcl-wrap'), row = body.querySelector('tr.tcl-row.sel'), head = body.querySelector('thead');
      if (!wrap || !row) return;
      var top = wrap.getBoundingClientRect().top + (head ? head.getBoundingClientRect().height : 0);
      var bottom = wrap.getBoundingClientRect().top + wrap.clientHeight, at = row.getBoundingClientRect();
      if (at.top < top) wrap.scrollTop -= top - at.top;
      else if (at.bottom > bottom) wrap.scrollTop += at.bottom - bottom;
    }
    function noneCanStart(catalog) {
      var place = state.locationLabel || text(catalog.location) || state.location;
      return place ? 'No size in ' + place + ' can be started. Choose another location.' : 'None of these sizes can be started.';
    }

    function show(catalog) {
      state.offers = (Array.isArray(catalog.offers) ? catalog.offers : []).filter(function(o) { return o && typeof o.id === 'string' && o.id; });
      var columns = columnsFor(catalog);
      var nextShape = columns.map(function(c) { return c.key + ':' + c.label; }).join('|');
      if (!table || nextShape !== shape) {
        // The columns changed (another kind, or other columns of the provider's own): a new table. Otherwise the
        // table keeps its sort and search over a new catalog.
        shape = nextShape;
        table = window.TlcCatalog.mount(body, {
          columns: columns, rows: [], rowId: function(o) { return o.id; }, details: false, noun: 'sizes',
          search: { placeholder: 'Search sizes' }, searchText: function(o) { return o.id + ' ' + text(o.description); },
          empty: 'The provider lists no sizes here.', filter: passes,
          unavailable: function(o) { return o.available === false; },
          disabled: function(o) { return o.available === false ? (text(o.unavailable_reason) || 'Not available') : false; },
          selectHeader: 'Use', selectTitle: 'The size of the new node',
          selectLabel: function(o) { return 'Choose ' + name(o); },
          onSelect: function(o) { select(o, true); announce(); },
        });
        // The list scrolls, so it is a region with a name.
        var wrap = body.querySelector('.tcl-wrap');
        if (wrap) { wrap.setAttribute('role', 'region'); wrap.setAttribute('aria-label', 'Sizes'); }
      }
      filterBox.hidden = body.hidden = false;
      drawFilters();
      table.update(state.offers);
      // A size that cannot start here is listed but not chosen.
      var again = state.wanted ? state.offers.filter(function(o) { return o.id === state.wanted && o.available !== false; })[0] : null;
      select(again || null, true);
      reveal();
      state.failed = !!text(catalog.error);
      var none = state.offers.length > 0 && state.offers.every(function(o) { return o.available === false; });
      state.noneIn = none && !state.failed ? catalog : null;
      if (state.failed) status.fail(text(catalog.error)); else if (none) status.notice(noneCanStart(catalog)); else status.say('');
    }

    // Nothing is listed and nothing is chosen: what was listed was answered for another Connection, kind or location.
    function clear() {
      state.offers = [];
      state.noneIn = null;
      if (table) table.update([]);
      filterBox.hidden = body.hidden = true;
      select(null, true);
    }
    function busy(on) {
      if (on) container.setAttribute('aria-busy', 'true'); else container.removeAttribute('aria-busy');
      // While a new answer is on its way, what is still listed can be read but not chosen or filtered.
      filterBox.inert = body.inert = on;
    }
    function load() {
      var request = ++state.request;
      if (state.connectionId === null) {
        busy(false);
        state.loading = state.failed = false;
        clear();
        status.say('Choose a Connection to see its sizes.');
        announce();
        return;
      }
      status.say('Loading sizes…');
      state.loading = true;
      state.failed = false;
      withhold();
      // A list that cannot be used drops the focus: one on a size's radio button returns to the chosen size after.
      var focused = document.activeElement, onRadio = !!(focused && body.contains(focused) && focused.type === 'radio');
      busy(true);
      announce();
      var cache = lookups(state.connectionId);
      new Promise(function(resolve) { resolve(cache.catalog(state.kind, state.location)); }).then(function(catalog) {
        if (!state.alive || request !== state.request) return;
        busy(false);
        state.loading = false;
        show(catalog);
        var chosen = onRadio ? body.querySelector('td.tcl-pick input:checked') : null;
        if (chosen) chosen.focus({ preventScroll: true });
        announce();
      }, function(error) {
        if (!state.alive || request !== state.request) return;
        busy(false);
        state.loading = false;
        state.failed = true;
        clear();
        status.fail(reason(error));
        announce();
      });
    }

    var handle = {
      getSelected: function() { return state.selected; },
      isLoading: function() { return state.loading; },
      getState: usable,
      setConnection: function(id) {
        id = connection(id);
        if (id === state.connectionId) return;
        // Another Connection's sizes are not this one's: they go before the new ones are asked for.
        state.connectionId = id; state.loading = id !== null; state.failed = false; clear(); load();
      },
      setLocation: function(id, label) {
        id = String(id || '');
        state.locationLabel = String(label || '');
        if (id === state.location) {
          if (state.noneIn && !state.loading) status.notice(noneCanStart(state.noneIn));   // the same place, by its name
          return;
        }
        state.location = id; load();
      },
      setKind: function(kind) {
        kind = String(kind || '');
        if (!kind || kind === state.kind) return;
        state.kind = kind;
        Array.prototype.forEach.call(kindBox.querySelectorAll('input'), function(radio) { radio.checked = radio.value === kind; });
        load();
      },
      setPricing: function(pricing) {
        pricing = pricing === 'spot' ? 'spot' : 'on_demand';
        if (pricing === state.pricing) return;
        state.pricing = pricing;
        if (table) { drawFilters(); table.refresh(); }
      },
      reload: function() { if (state.connectionId !== null) lookups(state.connectionId).forget(); load(); },
      destroy: function() { state.alive = false; if (table) table.destroy(); container.textContent = ''; container.classList.remove('tnp-sizes'); container.removeAttribute('aria-busy'); },
    };
    load();
    return handle;
  }

  // ── Locations ──

  function locations(container, opts) {
    if (!container) throw new Error('TlcNodePickers.locations: container is required');
    ensureCss();
    opts = opts || {};
    var state = {
      connectionId: connection(opts.connectionId),
      nodeType: String(opts.nodeType || ''),
      wanted: String(opts.value || ''),   // the place to choose, by id, once an answer offers it
      value: '',                          // the chosen place, as the current answer lists it
      told: undefined,                    // the value onChange last heard
      places: [],
      loaded: false,                      // the places are listed
      loading: false,
      failed: false,                      // the last lookup failed, or answered with an error
      request: 0,
      alive: true,
    };
    container.classList.add('tnp-place');
    container.textContent = '';
    var selectId = 'tnp-place-' + (++seq);
    var label = el('label', null, opts.label || 'Location'); label.htmlFor = selectId;
    var select = el('select'); select.id = selectId; select.disabled = true;
    var status = statusLine(function() { handle.reload(); });
    select.setAttribute('aria-describedby', selectId + '-status'); status.words.id = selectId + '-status';
    container.appendChild(label); container.appendChild(select); container.appendChild(status.el);

    function tell() {
      if (state.value === state.told) return;
      state.told = state.value;
      if (typeof opts.onChange !== 'function') return;
      opts.onChange(state.value, state.places.filter(function(p) { return p.id === state.value; })[0] || null);
    }
    // As the size picker's: every change of what the page can use, after the state the picker is mounted in.
    var heard = null;
    function usable() { return { value: state.value, loading: state.loading, failed: state.failed }; }
    function announce() {
      var now = usable(), first = !heard;
      var same = heard && heard.value === now.value && heard.loading === now.loading && heard.failed === now.failed;
      heard = now;
      if (!first && !same && typeof opts.onState === 'function') opts.onState(now);
    }
    select.addEventListener('change', function() { state.value = state.wanted = select.value; tell(); announce(); });

    function show(answer) {
      state.places = (Array.isArray(answer.locations) ? answer.locations : []).filter(function(p) { return p && typeof p.id === 'string' && p.id; });
      var fallback = text(answer.default);
      select.textContent = '';
      // A provider without a default places each node itself: the first entry leaves the choice to it.
      if (!fallback) { var any = el('option', null, opts.anyLabel || 'Chosen by the provider'); any.value = ''; select.appendChild(any); }
      var open = {};
      state.places.forEach(function(p) {
        var words = text(p.label) || p.id;
        if (p.id === fallback) words += ' (default)';
        if (p.available === false) words += state.nodeType ? ' · not offered for this size' : ' · not offered';
        else if (text(p.capacity)) words += ' · ' + text(p.capacity);
        var option = el('option', null, words); option.value = p.id; option.disabled = p.available === false;
        if (!option.disabled) open[p.id] = true;
        select.appendChild(option);
      });
      var first = state.places.filter(function(p) { return open[p.id]; })[0];
      function named(id) { var p = state.places.filter(function(q) { return q.id === id; })[0]; return p ? (text(p.label) || p.id) : id; }
      // The person's choice while the size is offered there, else the Connection's default, else the first place it is.
      var before = state.wanted, moved = '';
      state.value = open[before] ? before : (open[fallback] || !fallback ? fallback : (first ? first.id : ''));
      state.wanted = state.value;
      if (before && before !== state.value) {
        moved = named(before) + (state.nodeType ? ' does not offer this size. ' : ' is not offered. ') + (state.value ? 'Moved to ' + named(state.value) + '.' : 'The provider chooses the place.');
      }
      select.value = state.value;
      select.disabled = !select.options.length;
      state.loaded = true;
      state.failed = !!text(answer.error);
      if (state.failed) status.fail(text(answer.error));
      else if (state.places.length && !first) status.say('This size is not offered in any location.');
      else status.say(moved);
      tell();
    }

    // No place is listed and none is chosen: what was listed was answered for another Connection or size. The
    // place stays wanted, and is chosen again when an answer offers it.
    function clear() {
      state.places = [];
      select.textContent = ''; select.disabled = true;
      state.value = '';
      if (state.told) tell();   // a page that was told of a place hears that there is none now
    }
    function load() {
      var request = ++state.request;
      state.loaded = state.loading = state.failed = false;
      if (state.connectionId === null) {
        container.removeAttribute('aria-busy');
        clear();
        status.say('Choose a Connection to see its locations.');
        announce();
        return;
      }
      status.say('Loading locations…');
      state.loading = true;
      container.setAttribute('aria-busy', 'true');
      select.disabled = true;   // the places still listed can be read, not chosen, until the new answer
      announce();
      var cache = lookups(state.connectionId);
      new Promise(function(resolve) { resolve(cache.locations(state.nodeType)); }).then(function(answer) {
        if (!state.alive || request !== state.request) return;
        container.removeAttribute('aria-busy');
        state.loading = false;
        show(answer);
        announce();
      }, function(error) {
        if (!state.alive || request !== state.request) return;
        container.removeAttribute('aria-busy');
        state.loading = false;
        state.failed = true;
        clear();
        status.fail(reason(error));
        announce();
      });
    }

    var handle = {
      getValue: function() { return state.value; },
      isLoading: function() { return state.loading; },
      getState: usable,
      setValue: function(id) {
        id = String(id || '');
        // Without an answer that lists the places this is the place wanted: it is the value once one offers it.
        if (!state.loaded) { state.wanted = id; return true; }
        var option = Array.prototype.filter.call(select.options, function(o) { return o.value === id && !o.disabled; })[0];
        if (!option) return false;
        state.value = state.wanted = id; select.value = id; tell(); announce();
        return true;
      },
      setConnection: function(id) {
        id = connection(id);
        if (id === state.connectionId) return;
        // Another Connection has its own places and its own default.
        state.connectionId = id; state.wanted = ''; state.loading = id !== null; state.failed = false; clear(); load();
      },
      setNodeType: function(id) { id = String(id || ''); if (id === state.nodeType) return; state.nodeType = id; load(); },
      reload: function() { if (state.connectionId !== null) lookups(state.connectionId).forget(); load(); },
      destroy: function() { state.alive = false; container.textContent = ''; container.classList.remove('tnp-place'); container.removeAttribute('aria-busy'); },
    };
    load();
    return handle;
  }

  window.TlcNodePickers = { sizes: sizes, locations: locations };
})();
"""
)


def node_pickers_script() -> str:
    """The injectable client (see the module docstring)."""
    return NODE_PICKERS_JS
