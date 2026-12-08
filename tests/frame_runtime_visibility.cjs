// Copyright 2026 3LC Inc.
// SPDX-License-Identifier: Apache-2.0
// A kept page: the Hub hides it and shows it again, and the page sees that as page visibility.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(process.argv[2], 'utf8');

// As in a browser, `hidden` and `visibilityState` are getters on the document's prototype: the tab's own state.
let tabHidden = false;
class BrowserDocument extends EventTarget {
  get hidden() { return tabHidden; }
  get visibilityState() { return tabHidden ? 'hidden' : 'visible'; }
}

async function boot(extra) {
  const events = {}, capture = {};
  const root = {querySelector: () => null, querySelectorAll: () => [], innerHTML: ''};
  const doc = new BrowserDocument();
  Object.assign(doc, {
    documentElement: {setAttribute() {}, getAttribute: () => null, style: {}, scrollHeight: 100, classList: {add() {}, remove() {}}},
    body: {}, getElementById: () => root, head: {appendChild: el => el.onload(), insertBefore() {}}, createElement: () => ({}),
  });
  const parent = {postMessage() {}};
  const context = {console, URL, URLSearchParams, Headers, Response, FormData, AbortController, Event,
    document: doc, location: {search: '?hub=https://hub.test', href: 'https://compute.test/api/plugin-frame/', pathname: '/api/plugin-frame/'},
    history: {replaceState() {}}, parent,
    addEventListener: (name, fn, useCapture) => { (useCapture ? capture : events)[name] = fn; },
    ResizeObserver: class {observe() {} disconnect() {}},
    setTimeout: () => 0, clearTimeout() {}};
  context.window = context; vm.createContext(context); vm.runInContext(source, context);
  const port = {close() {}, postMessage() {}};
  events.message({data: {v: 1, type: 'init', pluginId: 'one', html: 'hello', config: {compute_service_url: 'https://compute.test'}, ...extra},
    source: parent, origin: 'https://hub.test', ports: [port]});
  await new Promise(setImmediate);
  assert(context.PLUGIN_API, 'the page started');
  const heard = [];
  doc.addEventListener('visibilitychange', () => heard.push(doc.visibilityState));
  const hub = value => port.onmessage({data: {v: 1, type: 'event', name: 'visibility', value}});
  // The browser's own event: through window (capture) first, then to the document unless stopped there.
  const browser = () => {
    let stopped = false;
    const event = {type: 'visibilitychange', isTrusted: true, stopImmediatePropagation() { stopped = true; }};
    if (capture.visibilitychange) capture.visibilitychange(event);
    if (!stopped) doc.dispatchEvent(new Event('visibilitychange', {bubbles: true}));
  };
  return {doc, heard, hub, browser, port};
}

async function main() {
  // A page the Hub never hides reads the browser's own values: nothing is installed.
  let page = await boot({});
  assert.equal(Object.prototype.hasOwnProperty.call(page.doc, 'hidden'), false);
  tabHidden = true; page.browser(); tabHidden = false; page.browser();
  assert.deepEqual(page.heard, ['hidden', 'visible']);

  // Hidden by the Hub, then shown: one event each way.
  page = await boot({});
  page.hub('hidden');
  assert.equal(page.doc.hidden, true);
  assert.equal(page.doc.visibilityState, 'hidden');
  page.hub('hidden');
  assert.deepEqual(page.heard, ['hidden'], 'no event when nothing changed');
  page.hub('visible');
  assert.equal(page.doc.hidden, false);
  assert.deepEqual(page.heard, ['hidden', 'visible']);

  // The tab hidden while the Hub hides the page changes nothing for the page: the browser's event is stopped.
  page.heard.length = 0;
  page.hub('hidden');
  tabHidden = true; page.browser();
  assert.deepEqual(page.heard, ['hidden']);
  // Shown by the Hub while the tab is still hidden: still hidden, no event.
  page.hub('visible');
  assert.equal(page.doc.hidden, true);
  assert.deepEqual(page.heard, ['hidden']);
  // The tab shown again: now the page is visible, and hears it once.
  tabHidden = false; page.browser();
  assert.equal(page.doc.hidden, false);
  assert.deepEqual(page.heard, ['hidden', 'visible']);
  // The tab alone still counts.
  tabHidden = true; page.browser(); tabHidden = false; page.browser();
  assert.deepEqual(page.heard, ['hidden', 'visible', 'hidden', 'visible']);

  // A page that loads again while the Hub hides it starts hidden.
  page = await boot({hidden: true});
  assert.equal(page.doc.hidden, true);
  assert.equal(page.doc.visibilityState, 'hidden');
  page.hub('visible');
  assert.deepEqual(page.heard, ['visible']);

  // An event name this runtime doesn't know is still ignored.
  page.port.onmessage({data: {v: 1, type: 'event', name: 'later', value: 1}});
  console.log('kept page visibility passed');
}
main().catch(error => {console.error(error); process.exitCode = 1;});
