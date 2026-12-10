// Copyright 2026 3LC Inc.
// SPDX-License-Identifier: Apache-2.0
// A page's form: its values as a run body, and on a kept page, kept by the Hub, given back, and Reset.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(process.argv[2], 'utf8');
// Fails unless main gets to its end.
process.exitCode = 1;

const plain = value => JSON.parse(JSON.stringify(value));

// Just enough of the DOM, behaving as a browser does where the runtime depends on it: a range clamps its value, a
// select takes only one of its options, a number takes only a number, and checking a radio unchecks its group.
function makeDom() {
  const rootListeners = {input: [], change: []};
  class El extends EventTarget {
    constructor(tag, attrs = {}) {
      super();
      this.tagName = tag.toUpperCase();
      this.attrs = {...attrs};
      this.id = attrs.id || '';
      this.style = {};
      this.children = [];
    }
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
    appendChild(child) { this.children.push(child); return child; }
    dispatchEvent(event) {
      (rootListeners[event.type] || []).forEach(fn => fn(event));
      return super.dispatchEvent(event);
    }
  }
  const radios = [];
  class Input extends El {
    constructor(attrs) {
      super('input', attrs);
      this.type = attrs.type || 'text';
      this._value = attrs.value ?? (this.type === 'checkbox' || this.type === 'radio' ? 'on' : '');
      this._checked = !!attrs.checked;
      if (this.type === 'radio') radios.push(this);
    }
    get value() { return this._value; }
    set value(text) {
      text = String(text);
      if (this.type === 'range') {
        const n = Number(text), min = Number(this.attrs.min ?? 0), max = Number(this.attrs.max ?? 100);
        text = String(Number.isNaN(n) ? (min + max) / 2 : Math.min(max, Math.max(min, n)));
      } else if (this.type === 'number' && text !== '' && Number.isNaN(Number(text))) {
        text = '';
      }
      this._value = text;
    }
    get checked() { return this._checked; }
    set checked(on) {
      if (on && this.type === 'radio') radios.filter(r => r !== this && r.attrs.name === this.attrs.name).forEach(r => { r._checked = false; });
      this._checked = !!on;
    }
  }
  class Select extends El {
    constructor(attrs, values, selected) {
      super('select', attrs);
      this.multiple = !!attrs.multiple;
      this.options = values.map(value => ({value, selected: selected.includes(value)}));
    }
    get value() { const option = this.options.find(o => o.selected); return option ? option.value : ''; }
    set value(text) {
      this.options.forEach(o => { o.selected = o.value === String(text); });
    }
  }
  // A text area, or a custom element: takes any text. Counts writes, which a custom element may act on.
  class Valued extends El {
    constructor(tag, attrs) { super(tag, attrs); this._value = attrs.value || ''; this.writes = 0; }
    get value() { return this._value; }
    set value(text) { this.writes++; this._value = String(text); }
  }
  // A list of tables (<tlc-table-list>), holding the tables the page gave it: its value is a list of strings, a
  // copy; it takes only a list, trimmed, without blanks or repeats. Counts writes.
  class Listed extends El {
    constructor(tag, attrs, urls) { super(tag, attrs); this._urls = urls.slice(); this.writes = 0; }
    get value() { return this._urls.slice(); }
    set value(list) {
      this.writes++;
      this._urls = Array.isArray(list) ? [...new Set(list.map(url => String(url).trim()).filter(Boolean))] : [];
    }
  }
  return {El, Input, Select, Valued, Listed, rootListeners};
}

async function boot({capabilities = ['keep'], state, heading = true, resetAnswer = 'ok', tables = []} = {}) {
  const dom = makeDom();
  const {El, Input, Select, Valued, Listed, rootListeners} = dom;
  const head = new El('header', {class: 'plugin-page-heading'});
  const fields = {
    table: new Valued('tlc-table-field', {name: 'table_url'}),
    tables: new Listed('tlc-table-list', {name: 'table_urls'}, tables),
    strategy: new Select({name: 'strategy'}, ['random', 'stratified'], ['random']),
    model: new Select({name: 'model'}, ['m1', 'm2'], ['m1']),
    train: new Input({type: 'range', name: 'train_pct', min: '0', max: '100', value: '70'}),
    seed: new Input({type: 'number', name: 'seed', value: '42'}),
    limit: new Input({type: 'number', id: 'limit'}),
    shuffle: new Input({type: 'checkbox', name: 'shuffle', checked: true}),
    modeA: new Input({type: 'radio', name: 'mode', value: 'a', checked: true}),
    modeB: new Input({type: 'radio', name: 'mode', value: 'b'}),
    tagX: new Input({type: 'checkbox', name: 'tags', value: 'x'}),
    tagY: new Input({type: 'checkbox', name: 'tags', value: 'y', checked: true}),
    cols: new Select({name: 'cols', multiple: true}, ['c1', 'c2', 'c3'], ['c1']),
    note: new Valued('textarea', {name: 'note'}),
    secret: new Input({type: 'password', name: 'secret'}),
    token: new Input({type: 'hidden', name: 'token', value: 'abc'}),
    otp: new Input({type: 'text', name: 'otp', autocomplete: 'off'}),
    go: new Input({type: 'submit', name: 'go', value: 'Go'}),
    chart: new Valued('x-chart', {name: 'chart'}),
    loose: new Input({type: 'text'}),
  };
  const all = (heading ? [head] : []).concat(Object.values(fields));
  const root = {
    innerHTML: '', style: {},
    querySelector: selector => (selector === '.plugin-page-heading' && heading ? head : null),
    querySelectorAll: selector => (selector === '*' ? all : []),
    addEventListener: (type, fn) => rootListeners[type].push(fn),
    removeEventListener: (type, fn) => { rootListeners[type] = rootListeners[type].filter(f => f !== fn); },
  };
  // What the page's own script hears, in order.
  const heard = [];
  Object.entries(fields).forEach(([key, el]) => ['input', 'change'].forEach(type => el.addEventListener(type, () => heard.push(type + ':' + key))));

  let nextTimer = 0;
  const timers = new Map(), events = {};
  const doc = new EventTarget();
  Object.assign(doc, {
    documentElement: {setAttribute() {}, getAttribute: () => null, style: {}, scrollHeight: 100, classList: {add() {}, remove() {}}},
    body: {}, getElementById: () => root, head: {appendChild: el => el.onload(), insertBefore() {}},
    createElement: tag => new El(tag),
  });
  const parent = {postMessage() {}};
  const context = {console: {...console, error() {}}, URL, URLSearchParams, Headers, Response, FormData, AbortController, Event,
    document: doc, location: {search: '?hub=https://hub.test', href: 'https://compute.test/api/plugin-frame/', pathname: '/api/plugin-frame/'},
    history: {replaceState() {}}, parent, addEventListener: (name, fn) => { events[name] = fn; },
    customElements: {get: tag => (/^tlc-table-(field|list)$/.test(tag) ? {formAssociated: true} : tag === 'x-chart' ? {} : undefined)},
    ResizeObserver: class {observe() {} disconnect() {}},
    setTimeout: (fn, ms) => { timers.set(++nextTimer, {fn, ms}); return nextTimer; }, clearTimeout: id => timers.delete(id)};
  context.window = context; vm.createContext(context); vm.runInContext(source, context);
  const port = {sent: [], closed: false, close() { this.closed = true; }, postMessage(message) {
    this.sent.push(plain(message));
    if (message.type === 'call' && message.method === 'state.reset') {
      const reply = resetAnswer === 'ok' ? {ok: true, value: null} : {ok: false, error: {code: 'refused', message: 'no'}};
      queueMicrotask(() => port.onmessage({data: {v: 1, type: 'reply', id: message.id, ...reply}}));
    }
  }};
  events.message({data: {v: 1, type: 'init', pluginId: 'one', html: 'form', search: 'table=a', capabilities, state,
    config: {compute_service_url: 'https://compute.test'}}, source: parent, origin: 'https://hub.test', ports: [port]});
  await new Promise(setImmediate);
  assert(context.PLUGIN_API, 'the page started');
  const saved = () => port.sent.filter(m => m.type === 'state');
  const edit = (el, value) => { el.value = value; el.dispatchEvent(new Event('input', {bubbles: true})); };
  // The save waits for the edits to stop: run the timers that wait that long, not the calls' deadlines.
  const settle = () => [...timers].forEach(([id, t]) => { if (t.ms < 1000) { timers.delete(id); t.fn(); } });
  return {API: context.PLUGIN_API, fields, head, heard, port, events, saved, edit, settle,
    reset: () => head.children[0]};
}

async function main() {
  // Any page: the named fields as a run body, typed; what is never a value a person chose is left out.
  let page = await boot({capabilities: []});
  assert.deepEqual(plain(page.API.state.values()), {
    table_url: '', table_urls: [], strategy: 'random', model: 'm1', train_pct: 70, seed: 42, shuffle: true, mode: 'a', tags: ['y'],
    cols: ['c1'], note: '',
  });
  page.fields.tables.value = ['s3://a', 's3://b'];
  assert.deepEqual(plain(page.API.state.values().table_urls), ['s3://a', 's3://b'], 'a list of tables is one list');
  page.fields.seed.value = '';
  page.fields.modeA.checked = false;
  assert.equal('seed' in page.API.state.values(), false, "an empty number is left out: the model's default applies");
  assert.equal(page.API.state.values().mode, null, 'a radio group with none chosen is null');
  // A page that is not kept: no Reset, and the Hub keeps nothing.
  assert.equal(page.head.children.length, 0);
  page.edit(page.fields.note, 'hello');
  page.settle();
  page.events.pagehide({persisted: false});
  assert.equal(page.saved().length, 0);

  // A kept page, fresh: Reset is there but hidden, so the heading never moves.
  page = await boot();
  const button = page.reset();
  assert.equal(button.tagName, 'BUTTON');
  assert.equal(button.type, 'button');
  assert.equal(button.className, 'btn btn-ghost btn-sm plugin-page-reset');
  assert.equal(button.textContent, 'Reset');
  assert.equal(button.title, 'Clear this form and start again');
  assert.equal(button.style.visibility, 'hidden');
  assert.equal(page.saved().length, 0, 'a fresh page sends nothing');
  // An edit shows Reset at once, and goes to the Hub once the edits stop.
  page.edit(page.fields.seed, '7');
  assert.equal(button.style.visibility, '');
  assert.equal(page.saved().length, 0);
  page.edit(page.fields.seed, '8');
  page.settle();
  assert.deepEqual(page.saved(), [{v: 1, type: 'state', search: 'table=a', fields: {
    table_url: '', table_urls: [], strategy: 'random', model: 'm1', train_pct: '70', seed: '8', limit: '', shuffle: true, mode: 'a',
    tags: ['y'], cols: ['c1'], note: '',
  }}], 'one message, kept by name or id, without secrets, hidden inputs, buttons or autocomplete="off"');
  // Back as it started: Reset hides again.
  page.edit(page.fields.seed, '42');
  assert.equal(button.style.visibility, 'hidden');
  // Hidden by the Hub: the form goes at once.
  page.port.onmessage({data: {v: 1, type: 'event', name: 'visibility', value: 'hidden'}});
  assert.equal(page.saved().length, 2);
  assert.equal(page.saved()[1].fields.seed, '42');
  // Shown again: nothing new to keep.
  page.port.onmessage({data: {v: 1, type: 'event', name: 'visibility', value: 'visible'}});
  assert.equal(page.saved().length, 2);
  // Left: the form goes first, then the page ends.
  page.edit(page.fields.note, 'last words');
  page.events.pagehide({persisted: false});
  assert.equal(page.saved().at(-1).fields.note, 'last words');
  assert.equal(page.port.closed, true);

  // A kept page that loads again: the fields that still take their value get it, and each one that changed fires
  // input and change, in the form's order.
  page = await boot({state: {fields: {
    table_url: 'tlc://t', table_urls: ['s3://a', 's3://b'], strategy: 'stratified', model: 'm9', train_pct: '150', seed: '42', limit: '5', shuffle: false,
    mode: 'b', tags: ['x'], cols: ['c2', 'c3'], note: 'hi', secret: 'pw', token: 'zzz', otp: '123', gone: 'x',
  }}});
  const f = page.fields;
  assert.equal(f.table.value, 'tlc://t');
  assert.deepEqual(f.tables.value, ['s3://a', 's3://b'], 'a list of tables comes back as a list');
  assert.equal(f.strategy.value, 'stratified');
  assert.equal(f.model.value, 'm1', 'an option that is gone leaves the page\'s own');
  assert.equal(f.train.value, '70', 'a number past its range leaves the page\'s own');
  assert.equal(f.limit.value, '5', 'a field with only an id comes back');
  assert.equal(f.shuffle.checked, false);
  assert.equal(f.modeB.checked, true);
  assert.equal(f.modeA.checked, false);
  assert.deepEqual([f.tagX.checked, f.tagY.checked], [true, false]);
  assert.deepEqual(f.cols.options.filter(o => o.selected).map(o => o.value), ['c2', 'c3']);
  assert.equal(f.note.value, 'hi');
  assert.deepEqual([f.secret.value, f.token.value, f.otp.value], ['', 'abc', ''], 'what is never kept is never written');
  assert.deepEqual(page.heard, ['table', 'tables', 'strategy', 'limit', 'shuffle', 'modeB', 'tagX', 'tagY', 'cols', 'note']
    .flatMap(key => ['input:' + key, 'change:' + key]));
  assert.equal(page.saved().length, 0, 'giving the form back sends nothing');
  assert.equal(page.reset().style.visibility, '', 'Reset shows: the form differs from how the page started');

  // Reset: the Hub forgets the form and starts the page again; until then, nothing more is kept.
  page.reset().dispatchEvent(new Event('click'));
  assert.deepEqual(page.port.sent.filter(m => m.method === 'state.reset').map(m => m.args), [[]]);
  await new Promise(setImmediate);
  page.edit(f.note, 'after');
  page.settle();
  page.port.onmessage({data: {v: 1, type: 'event', name: 'visibility', value: 'hidden'}});
  page.events.pagehide({persisted: true});
  assert.equal(page.saved().length, 0, 'the page being started over keeps nothing');

  // Given back as it already is: nothing is written, nothing fires, and Reset stays hidden. A null for a text area
  // is left alone.
  page = await boot({state: {fields: {
    table_url: '', table_urls: [], strategy: 'random', model: 'm1', train_pct: '70', seed: '42', limit: '', shuffle: true,
    mode: 'a', tags: ['y'], cols: ['c1'], note: null,
  }}});
  assert.deepEqual(page.heard, []);
  assert.deepEqual([page.fields.table.writes, page.fields.tables.writes, page.fields.note.writes], [0, 0, 0]);
  assert.equal(page.reset().style.visibility, 'hidden');
  // A multiple select or a list of tables given anything but a list keeps its own; a list it cleans to what it
  // holds changes nothing.
  page = await boot({state: {fields: {cols: null, table_urls: 's3://a'}}, tables: ['s3://p']});
  assert.deepEqual(page.fields.cols.options.filter(o => o.selected).map(o => o.value), ['c1']);
  assert.deepEqual([page.fields.tables.value, page.fields.tables.writes], [['s3://p'], 0]);
  assert.deepEqual(page.heard, []);
  const cleaned = await boot({state: {fields: {table_urls: ['s3://p', ' s3://p ', '']}}, tables: ['s3://p']});
  assert.deepEqual([cleaned.fields.tables.value, cleaned.heard], [['s3://p'], []]);
  const repeats = await boot({state: {fields: {table_urls: ['s3://a', 's3://a']}}});
  assert.deepEqual(repeats.fields.tables.value, ['s3://a']);
  assert.deepEqual(repeats.heard, ['input:tables', 'change:tables']);
  // An edit to the list shows Reset; the same list again hides it.
  repeats.edit(repeats.fields.tables, []);
  assert.equal(repeats.reset().style.visibility, 'hidden');
  repeats.edit(repeats.fields.tables, ['s3://c']);
  assert.equal(repeats.reset().style.visibility, '');
  assert(page.reset(), 'and the page is kept all the same');

  // Left for the back/forward cache: the form goes first. An edit while the page is away waits for its return.
  page.edit(page.fields.note, 'before');
  page.events.pagehide({persisted: true});
  assert.equal(page.saved().at(-1).fields.note, 'before');
  page.edit(page.fields.note, 'away');
  page.settle();
  assert.equal(page.saved().at(-1).fields.note, 'before');

  // A Reset the Hub refuses leaves the page kept as before.
  page = await boot({resetAnswer: 'refused'});
  page.edit(page.fields.note, 'x');
  page.reset().dispatchEvent(new Event('click'));
  await new Promise(setImmediate);
  page.edit(page.fields.note, 'y');
  page.settle();
  assert.equal(page.saved().at(-1).fields.note, 'y');

  // A kept page without the shared heading has no Reset, and is kept all the same.
  page = await boot({heading: false});
  page.edit(page.fields.note, 'z');
  page.settle();
  assert.equal(page.saved().at(-1).fields.note, 'z');
  console.log('page state passed');
  process.exitCode = 0;
}
main().catch(error => { console.error(error); process.exitCode = 1; });
