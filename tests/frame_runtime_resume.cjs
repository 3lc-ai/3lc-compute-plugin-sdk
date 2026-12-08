// Copyright 2026 3LC Inc.
// SPDX-License-Identifier: Apache-2.0
// Back from another site: the browser shows the page from its back/forward cache, and the page asks the Hub for a
// new port instead of staying disconnected.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(process.argv[2], 'utf8');
// Fails unless main gets to its end: a call that never settles must not pass by leaving nothing to run.
process.exitCode = 1;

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

async function boot({resumeFirst = false} = {}) {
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
  // A `resume` before the page started is not an answer to anything.
  const early = makePort(() => 'early');
  if (resumeFirst) {
    // Left and back before the Hub started the page: nothing to let go of, and the page says it is ready again.
    events.pagehide({persisted: true});
    events.pageshow({persisted: true});
    assert.deepEqual(posted.map(([message]) => message.type), ['ready', 'ready']);
    events.message({data: {v: 1, type: 'resume'}, source: parent, origin: 'https://hub.test', ports: [early]});
  }
  const init = {v: 1, type: 'init', pluginId: 'one', html: 'hello', theme: 'light', search: 'table=a', hash: '',
    runTarget: {target: 'local', ready: true, label: ''}, config: {compute_service_url: 'https://compute.test'}};
  events.message({data: init, source: parent, origin: 'https://hub.test', ports: [port]});
  await new Promise(setImmediate);
  const API = context.PLUGIN_API;
  assert(API, 'the page started');
  assert.equal(early.sent.length, 0);
  assert(port.sent.length > 0, 'the page talks on the port of its init');
  API.lifecycle.onDispose(() => disposedCount++);
  const hub = (data, from = {}) => events.message({data, source: parent, origin: 'https://hub.test', ports: [from.port], ...from.event});
  return {API, doc, events, port, posted, addresses, attrs, sockets, timers, hub, init, parent, context, disposed: () => disposedCount};
}

async function main() {
  const page = await boot();
  const {API, events} = page;
  const socket = API.libs.io('https://compute.test/one');
  const heardTargets = [], heardNav = [];
  API.onRunTargetChange(value => heardTargets.push(value));
  API.nav.onChange(value => heardNav.push(value));

  // A call the Hub has not answered when the person leaves fails: its answer would go to the old port.
  page.port.postMessage = function (message) { this.sent.push(message); };
  const unanswered = API.pickers.table().then(() => 'answered', error => error.code);
  // Into the back/forward cache: the port goes, the page stays.
  events.pagehide({persisted: true});
  assert.equal(page.port.closed, true);
  assert.equal(await unanswered, 'closed');
  assert.equal(page.disposed(), 0, 'nothing is disposed');
  assert.equal(socket.disconnects, 1, 'the socket lets go of the network');

  // A call made while the page is away waits, and does not go out on the closed port.
  const sentBefore = page.port.sent.length;
  const waiting = API.pickers.table();
  assert.equal(page.port.sent.length, sentBefore);
  // So does one the page gives up on meanwhile: it ends, and the Hub never hears of it.
  const abort = new AbortController();
  const given = API.http.request('/api/plugins/one/z', {signal: abort.signal}).then(() => 'answered', error => error.code);
  abort.abort();
  assert.equal(await given, 'aborted');

  // A second `init` is ignored while it is away: the page started once.
  const second = makePort(() => 'again');
  page.hub({...page.init, html: 'again'}, {port: second});
  await new Promise(setImmediate);
  assert.equal(second.sent.length, 0);
  assert.equal(page.context.PLUGIN_API, API);

  // Shown again: the page asks the Hub's window for a new port.
  page.posted.length = 0;
  events.pageshow({persisted: true});
  assert.deepEqual(JSON.parse(JSON.stringify(page.posted)), [[{tlc: 'plugin-frame', v: 1, type: 'resume'}, 'https://hub.test']]);
  // A page shown the ordinary way (not from the cache) asks nothing.
  page.posted.length = 0;
  events.pageshow({persisted: false});
  assert.equal(page.posted.length, 0);

  // Only the Hub's window may answer.
  const fresh = makePort(message => (message.method === 'sockets.ticket' ? {ticket: 't2'} : 'second'));
  page.hub({v: 1, type: 'resume'}, {port: fresh, event: {origin: 'https://evil.test'}});
  assert.equal(fresh.sent.length, 0);

  // The Hub answers with the new port and what changed meanwhile.
  page.hub({v: 1, type: 'resume', theme: 'dark', runTarget: {target: 'node', ready: true, label: 'gpu'}, search: 'table=b', hash: 'top', hidden: false},
    {port: fresh});
  assert.equal(await waiting, 'second', 'the waiting call went out on the new port');
  assert.deepEqual(fresh.sent.filter(m => m.type === 'call').map(m => m.method), ['pickers.table']);
  assert.equal(fresh.sent.some(m => m.type === 'cancel'), false, 'nothing is cancelled for a call that never went out');
  assert.equal(page.attrs['data-theme'], 'dark');
  assert.deepEqual(JSON.parse(JSON.stringify(heardTargets)), [{target: 'node', ready: true, label: 'gpu'}]);
  assert.deepEqual(JSON.parse(JSON.stringify(heardNav)), [{search: 'table=b', hash: 'top'}]);
  assert.equal(page.addresses.at(-1), '/api/plugin-frame/?hub=https%3A%2F%2Fhub.test&table=b#top');
  assert.equal(socket.connects, 1, 'the socket connects again');
  assert.equal(await API.pickers.table(), 'second');

  // Nothing changed meanwhile: the page hears nothing. The Hub hid it meanwhile: it is hidden.
  events.pagehide({persisted: true});
  // A socket opened while the page is away connects the ordinary way, and is not connected again on return.
  const late = API.libs.io('https://compute.test/one');
  events.pageshow({persisted: true});
  const third = makePort(() => 'third');
  page.hub({v: 1, type: 'resume', theme: 'dark', runTarget: {target: 'node', ready: true, label: 'gpu'}, search: 'table=b', hash: 'top',
    hidden: true}, {port: third});
  assert.equal(heardTargets.length, 1);
  assert.equal(heardNav.length, 1);
  assert.equal(socket.connects, 2);
  assert.equal(late.connects, 0);
  assert.equal(page.doc.hidden, true);
  // A `resume` that says nothing of it leaves the page as hidden as it was.
  events.pagehide({persisted: true});
  events.pageshow({persisted: true});
  page.hub({v: 1, type: 'resume'}, {port: makePort(() => 'fourth')});
  assert.equal(page.doc.hidden, true);
  assert.equal(page.attrs['data-theme'], 'dark', 'a resume without a theme keeps the one the page has');
  assert.equal(heardTargets.length, 1, 'nor does it change the run target');
  assert.equal(API.getRunTarget().label, 'gpu');
  assert.equal(socket.connects, 3);
  // A socket the page closed stays closed.
  socket.disconnect();
  events.pagehide({persisted: true});
  events.pageshow({persisted: true});
  page.hub({v: 1, type: 'resume', hidden: false}, {port: makePort(() => 'fifth')});
  assert.equal(socket.connects, 3);
  assert.equal(page.doc.hidden, false);

  // An unload while the page is away ends it: what it asks for then fails at once.
  events.pagehide({persisted: true});
  events.pagehide({persisted: false});
  assert.equal(page.disposed(), 1);
  assert.equal(await API.pickers.table().then(() => 'answered', error => error.code), 'closed');
  page.posted.length = 0;
  events.pageshow({persisted: true});
  assert.equal(page.posted.length, 0, 'an ended page asks for nothing');

  // A `resume` that comes before the page started is ignored, and the page starts on its `init`.
  await boot({resumeFirst: true});
  console.log('back/forward resume passed');
  process.exitCode = 0;
}

main().catch(error => { console.error(error); process.exitCode = 1; });
