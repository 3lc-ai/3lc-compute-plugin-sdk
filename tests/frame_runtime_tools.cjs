// Copyright 2026 3LC Inc.
// SPDX-License-Identifier: Apache-2.0
// A page's own commands for the Assistant (PLUGIN_API.tools): said to the Hub once the page's scripts ran (none or
// some) and on every change, run when it asks, answered as JSON, and said again on a new port.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(process.argv[2], 'utf8');
// Fails unless main gets to its end.
process.exitCode = 1;

const plain = value => JSON.parse(JSON.stringify(value));

// As in a browser, `hidden` is a getter on the document's prototype.
class BrowserDocument extends EventTarget {
  get hidden() { return false; }
  get visibilityState() { return 'visible'; }
}

function makePort(answer) {
  const port = {sent: [], closed: false, close() { this.closed = true; }, postMessage(message) {
    if (this.closed) return;
    this.sent.push(message);
    if (message.type === 'call' && answer) queueMicrotask(() => port.onmessage({data: {v: 1, type: 'reply', id: message.id, ok: true, value: answer(message)}}));
  }};
  return port;
}

async function boot() {
  let nextTimer = 0, disposedCount = 0;
  const timers = new Map(), events = {}, sockets = [], posted = [], addresses = [], attrs = {};
  const root = {querySelector: () => null, querySelectorAll: () => [], innerHTML: '', style: {}};
  const parent = {postMessage: (message, origin) => posted.push([message, origin])};
  const doc = new BrowserDocument();
  Object.assign(doc, {documentElement: {setAttribute(k, v) { attrs[k] = v; }, getAttribute: k => attrs[k] ?? null, style: {}, scrollHeight: 100,
      classList: {add() {}, remove() {}}},
    body: {}, getElementById: () => root, head: {appendChild: el => el.onload(), insertBefore() {}},
    createElement: () => ({})});
  const context = {console, URL, URLSearchParams, Headers, Response, FormData, AbortController, Event,
    document: doc, location: {search: '?hub=https://hub.test', href: 'https://compute.test/api/plugin-frame/', pathname: '/api/plugin-frame/'},
    history: {replaceState(state, title, url) { addresses.push(url); }}, parent,
    addEventListener: (name, fn) => { events[name] = fn; },
    getComputedStyle: () => ({color: ''}), requestAnimationFrame() {},
    ResizeObserver: class {observe() {} disconnect() {}},
    setTimeout: (fn, ms) => { timers.set(++nextTimer, {fn, ms}); return nextTimer; }, clearTimeout: id => timers.delete(id),
    io: () => {
      const listeners = {};
      const socket = {connected: true, active: true, id: 'viewer', connects: 0, disconnects: 0,
        on(name, fn) { (listeners[name] ||= []).push(fn); },
        off() {}, onevent(packet) { (listeners[packet.data[0]] || []).slice().forEach(fn => fn(packet.data[1])); },
        disconnect() { this.disconnects++; this.connected = false; return this; },
        connect() { this.connects++; this.connected = true; return this; },
        timeout() { return this; }, emit() {}};
      sockets.push(socket);
      return socket;
    }};
  context.window = context; vm.createContext(context); vm.runInContext(source, context);
  const port = makePort(message => (message.method === 'sockets.ticket' ? {ticket: 't'} : 'first'));
  const init = {v: 1, type: 'init', pluginId: 'one', html: 'hello', theme: 'light', search: 'table=a', hash: '',
    runTarget: {target: 'local', ready: true, label: ''}, config: {compute_service_url: 'https://compute.test'}};
  events.message({data: init, source: parent, origin: 'https://hub.test', ports: [port]});
  await new Promise(setImmediate);
  const API = context.PLUGIN_API;
  assert(API, 'the page started');
  assert(port.sent.length > 0, 'the page talks on the port of its init');
  API.lifecycle.onDispose(() => disposedCount++);
  const hub = (data, from = {}) => events.message({data, source: parent, origin: 'https://hub.test', ports: [from.port], ...from.event});
  return {API, doc, events, port, posted, addresses, attrs, sockets, timers, hub, init, parent, context, disposed: () => disposedCount};
}

async function main() {
  const page = await boot();
  const {API, port} = page;
  const said = () => plain(port.sent.filter(m => m.type === 'tools').map(m => m.tools));
  const results = () => plain(port.sent.filter(m => m.type === 'tool-result').map(m => [m.id, m.value])).sort((a, b) => a[0] - b[0]);
  const ask = (id, name, args) => port.onmessage({data: {v: 1, type: 'tool', id, name, args, timeoutMs: 5000}});

  // Its scripts ran and offered nothing: the Hub hears that, so it need not wait for tools.
  assert.deepEqual(said(), [[]]);

  // Two tools offered in one script: one message, with each tool's description and schema.
  const schema = {type: 'object', properties: {color: {enum: ['red', 'blue']}}, required: ['color']};
  const boxes = [];
  API.tools.handle('make_box', {title: 'Make a box', description: 'A box of a color.', inputSchema: schema, timeoutMs: 2000},
    (args, call) => { boxes.push(args.color); return {box_id: 'box-' + boxes.length, current: call.current()}; });
  const withdraw = API.tools.handle('count', {description: 'How many boxes.'}, () => boxes.length);
  assert.throws(() => API.tools.handle('Bad Name', {description: 'x'}, () => 1));
  assert.throws(() => API.tools.handle('nodesc', {}, () => 1));
  await new Promise(setImmediate);
  assert.deepEqual(said().slice(1), [[
    {name: 'make_box', title: 'Make a box', description: 'A box of a color.', inputSchema: schema, timeoutMs: 2000},
    {name: 'count', title: 'count', description: 'How many boxes.',
      inputSchema: {type: 'object', properties: {}, additionalProperties: false}, timeoutMs: 0},
  ]]);

  // The Hub runs one: the answer is the page's, an object as it is, anything else under `result`.
  ask(1, 'make_box', {color: 'red'});
  ask(2, 'count', {});
  ask(3, 'nothing', {});
  await new Promise(setImmediate);
  assert.deepEqual(results(), [
    [1, {box_id: 'box-1', current: true}],
    [2, {result: 1}],
    [3, {status: 'unknown_tool', tools: ['make_box', 'count']}],
  ]);
  // A tool that fails answers why, and one whose answer can't cross says so; neither rejects anything.
  API.tools.handle('broken', {description: 'Fails.'}, () => { throw new Error('No room for a box.'); });
  API.tools.handle('odd', {description: 'Answers what cannot cross.'}, () => ({fn() {}}));
  const post = port.postMessage.bind(port);
  port.postMessage = message => {
    if (message.type === 'tool-result' && message.value && typeof message.value.fn === 'function') throw new Error('could not be cloned');
    post(message);
  };
  ask(4, 'broken', {});
  ask(5, 'odd', {});
  await new Promise(setImmediate);
  assert.deepEqual(results().slice(3), [
    [4, {status: 'not_applied', message: 'No room for a box.'}],
    [5, {status: 'not_applied', message: "The page's answer could not be sent: could not be cloned"}],
  ]);

  // Withdrawn: the Hub hears the tools left.
  withdraw();
  withdraw();
  await new Promise(setImmediate);
  assert.deepEqual(said().at(-1).map(tool => tool.name), ['make_box', 'broken', 'odd']);

  // Back from the back/forward cache on a new port: the tools are said again there.
  page.events.pagehide({persisted: true});
  page.events.pageshow({persisted: true});
  const fresh = makePort(() => 'again');
  page.hub({v: 1, type: 'resume'}, {port: fresh});
  await new Promise(setImmediate);
  assert.deepEqual(plain(fresh.sent.filter(m => m.type === 'tools').map(m => m.tools.map(t => t.name))),
    [['make_box', 'broken', 'odd']]);
  console.log('page tools passed');
  process.exitCode = 0;
}

main().catch(error => { console.error(error); process.exitCode = 1; });
