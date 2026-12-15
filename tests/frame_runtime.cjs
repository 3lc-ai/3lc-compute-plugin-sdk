// Copyright 2026 3LC Inc.
// SPDX-License-Identifier: Apache-2.0
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(process.argv[2], 'utf8');
async function main() {
  let nextTimer = 0, disconnected = 0, observerClosed = 0, apiCalls = [], ready = [], addresses = [], mine = ['me@x.test', 7], hiddenAnswer = [];
  let snapshot = {}, snapshotGate = null;
  const timers = new Map(), events = {}, sockets = [], root = {
    querySelector: () => null, querySelectorAll: () => [], innerHTML: '', style: {}
  };
  const parent = {postMessage: (...args) => ready.push(args)};
  const styleReads = [], frames = [], classes = new Set(), attrs = {};
  const doc = {documentElement: {setAttribute(k, v) {attrs[k] = v;}, getAttribute: k => attrs[k] ?? null, style: {}, scrollHeight: 100,
      classList: {add: c => classes.add(c), remove: c => classes.delete(c), contains: c => classes.has(c)}},
    body: {}, getElementById: () => root, head: {appendChild: el => el.onload(), insertBefore() {}},
    createElement: () => ({}), addEventListener() {}, removeEventListener() {}};
  const context = {console, URL, URLSearchParams, Headers, Response, FormData, AbortController, Event,
    document: doc, location: {search: '?hub=https://hub.test', href: 'https://compute.test/api/plugin-frame/', pathname: '/api/plugin-frame/'},
    history: {replaceState(state, title, url) {addresses.push(url);}}, parent, addEventListener: (name, fn) => events[name] = fn,
    getComputedStyle: () => {styleReads.push([attrs['data-theme'], classes.has('theme-switching')]); return {color: ''};},
    requestAnimationFrame: fn => frames.push(fn),
    ResizeObserver: class {observe() {} disconnect() {observerClosed++;}},
    setTimeout: (fn, ms) => {timers.set(++nextTimer, {fn,ms}); return nextTimer;}, clearTimeout: id => timers.delete(id),
    io: () => {const listeners = {}; const socket = {
      connected: true, active: true, id: 'viewer',
      on(name, fn) {(listeners[name] ||= []).push(fn);},
      off(name, fn) {listeners[name] = (listeners[name] || []).filter(x => x !== fn);},
      onevent(packet) {(listeners[packet.data[0]] || []).slice().forEach(fn => fn(packet.data[1]));},
      disconnect() {disconnected++; this.connected = false; return this;},
      timeout() {return this;}, emit() {}, connect() {}, listeners
    }; sockets.push(socket); return socket;}
  };
  context.window = context; vm.createContext(context); vm.runInContext(source, context);
  assert.equal(ready.length, 1); assert.equal(ready[0][1], 'https://hub.test');
  const port = {closed: false, close() {this.closed = true;}, postMessage(message) {
    apiCalls.push(message);
    if (message.type !== 'call') return;
    let value;
    if (message.method === 'data.snapshot') value = snapshot;
    else if (message.method === 'jobs.cancel') value = {cancelled: true};
    else if (message.method === 'ui.confirm') value = true;
    else if (message.method === 'jobs.mine') value = mine;
    else if (message.method === 'jobs.hidden' || message.method === 'jobs.hide') value = hiddenAnswer;
    else if (message.method === 'pickers.table') value = 's3://b/picked';
    else if (message.method === 'compute.request' && message.args[0].endsWith('/run')) {
      sockets[0].onevent({data: ['job_update', {id:'early', status:'completed'}]});
      value = {status:200, body:JSON.stringify({job_id:'early', namespace:'/one'}), headers:{}};
    } else return;
    const gate = message.method === 'data.snapshot' && snapshotGate; if (gate) snapshotGate = null;
    (gate || Promise.resolve()).then(() => this.onmessage({data:{v:1,type:'reply',id:message.id,ok:true,value}}));
  }};
  const init = {data: {v:1,type:'init',pluginId:'one',config:{compute_service_url:'https://compute.test'},html:'hello',
    components:{nodeList:'var TlcNodeList = {mount: function (el, opts) { globalThis.nodeListOptions = opts; return {refresh: function () {}, destroy: function () {}}; }};',
      jobList:'globalThis.jobListRuns = (globalThis.jobListRuns || 0) + 1;',
      tableField:'globalThis.registered = (globalThis.registered || []).concat("field");',
      tableList:'globalThis.registered = (globalThis.registered || []).concat("list");'}},
    source:parent,origin:'https://hub.test',ports:[port]};
  events.message({...init, origin:'https://evil.test'}); assert(!context.PLUGIN_API);
  events.message({...init, source:{}}); assert(!context.PLUGIN_API);
  events.message({...init, data:{...init.data,v:2}}); assert(!context.PLUGIN_API);
  events.message(init); await new Promise(setImmediate);
  const API = context.PLUGIN_API;
  assert.deepEqual(['s3://b/projects/p/datasets/d/tables/initial/', 'C:\\data\\t1', 'flowers'].map(API.format.tableName),
    ['initial', 't1', 'flowers'], "a table's own name is the last part of its URL");
  assert.equal(API.protocol, 1); assert(!API.frameVersion.includes('__'));
  assert.equal(typeof API.jobs.run, 'function');
  // The job list's needs: the page's plugin, its jobs kept current, and who "you" is.
  assert.equal(context.jobListRuns, 1, 'the Hub job list runs in the frame');
  assert.deepEqual([...context.registered], ['field', 'list'], 'the table list is defined after the field it is built on');
  // Browse Tables marks the tables a request names ([{url, label}], strings only); a field's Browse… sends its own.
  const picks = () => JSON.parse(JSON.stringify(apiCalls.filter(x => x.method === 'pickers.table').map(x => x.args)));
  assert.equal(await API.pickers.table({tagged: [{url: 'a', label: 'Added'}, {url: 7}, null, {url: ' '}, {url: 'b', label: 3}]}),
    's3://b/picked');
  await API.pickers.table();
  const field = {tagged: [{url: 'x', label: 'Added'}]}, heardOnTarget = [];
  const target = {value: '', closest: selector => (selector === 'tlc-table-field' ? field : null),
    dispatchEvent: event => heardOnTarget.push(event.type)};
  context.TlcTableBrowser.open({target});
  await new Promise(setImmediate);
  assert.deepEqual(picks(), [[{tagged: [{url: 'a', label: 'Added'}, {url: 'b', label: ''}]}], [{tagged: []}],
    [{tagged: [{url: 'x', label: 'Added'}]}]]);
  assert.equal(target.value, 's3://b/picked');
  assert.deepEqual(heardOnTarget, ['input', 'change']);
  assert.equal(API.pluginId, 'one');
  assert.equal(API.jobs.watch, context.PluginJobs.watch);
  assert(API.has('jobs.mine'));
  assert.deepEqual([...await API.jobs.mine()], ['me@x.test', '7']);
  mine = null; assert.deepEqual([...await API.jobs.mine()], []);
  // The jobs the person hid, which the Hub keeps: read, hidden, shown again; ids travel as strings.
  assert(API.has('jobs.hidden') && API.has('jobs.hide'));
  const hideCalls = () => apiCalls.filter(x => x.method === 'jobs.hide').map(x => x.args);
  hiddenAnswer = ['a', 7]; assert.deepEqual([...await API.jobs.hidden()], ['a', '7']);
  await API.jobs.hide(['a', 7]); await API.jobs.hide(['a'], false); await API.jobs.hide(['b'], true);
  assert.deepEqual(JSON.parse(JSON.stringify(hideCalls())), [[['a', '7'], true], [['a'], false], [['b'], true]]);
  hiddenAnswer = null; assert.deepEqual([...await API.jobs.hide(['a'])], []);
  // The TlcData copy: read again after invalidate(), and the data it had stays readable until the answer comes.
  const snapshots = () => apiCalls.filter(x => x.method === 'data.snapshot').length;
  const urls = () => context.TlcData.getTables().map(t => t.url);
  snapshot = {tables: [{url: 'a'}]}; context.TlcData.invalidate(); await context.TlcData.load();
  assert.deepEqual(urls(), ['a']);
  const asked = snapshots(); await context.TlcData.load();
  assert.equal(snapshots(), asked, 'not asked again until invalidated');
  let release; snapshotGate = new Promise(resolve => { release = resolve; }); snapshot = {tables: [{url: 'b'}]};
  context.TlcData.invalidate(); const reading = context.TlcData.load();
  assert.deepEqual(urls(), ['a'], 'the data it had, while the new is read');
  release(); await reading;
  assert.deepEqual(urls(), ['b']);
  assert.throws(() => API.libs.io('https://evil.test/one'));
  let updates = 0, done = 0;
  await API.jobs.run('one', {}, {onUpdate: () => updates++, onDone: () => done++});
  assert.equal(updates, 1); assert.equal(done, 1);
  // Legacy helper cancellation cancels at once, exactly once (the dialog is jobs.confirmCancel).
  await context.PluginJobs.cancel('early');
  assert.equal(apiCalls.filter(x => x.method === 'jobs.cancel').length, 1);
  // ui.confirm is the Hub's question; the node list a page mounts asks through it (the frame has no dialog).
  const lastConfirm = () => JSON.stringify(apiCalls.filter(x => x.method === 'ui.confirm').at(-1).args);
  assert.equal(await API.ui.confirm('Remove it?', 'Gone for good.', {okLabel: 'Remove', danger: true}), true);
  assert.equal(lastConfirm(), JSON.stringify(['Remove it?', 'Gone for good.', {okLabel: 'Remove', danger: true}]));
  API.nodes.mount({});
  assert.equal(await context.nodeListOptions.confirm('Terminate gpu-1?', 'A running job fails.', 'Terminate', true), true);
  assert.equal(lastConfirm(), JSON.stringify(['Terminate gpu-1?', 'A running job fails.', {okLabel: 'Terminate', danger: true}]));
  let nav = 0; const off = API.nav.onChange(() => nav++);
  port.onmessage({data:{v:1,type:'event',name:'nav',value:{}}}); off();
  port.onmessage({data:{v:1,type:'event',name:'nav',value:{}}}); assert.equal(nav, 1);
  // Back/Forward in the Hub keeps the frame's own address in step, so the page reads the current query.
  port.onmessage({data:{v:1,type:'event',name:'nav',value:{search:'view=reviews',hash:'top'}}});
  assert.equal(addresses.at(-1), '/api/plugin-frame/?hub=https%3A%2F%2Fhub.test&view=reviews#top');
  // A shareable link is the Hub's page of this plugin, not the frame's address.
  assert.equal(API.nav.href({search:'?review=r1'}), 'https://hub.test/plugin/one?review=r1');
  assert.equal(API.nav.href(), 'https://hub.test/plugin/one');
  assert.equal(API.layout.mode, 'flow');
  // A new theme resolves with transitions off, and they are back on the next frame.
  port.onmessage({data:{v:1,type:'event',name:'theme',value:'3lc-neo-dark'}});
  assert.equal(attrs['data-theme'], '3lc-neo-dark'); assert.deepEqual(styleReads.at(-1), ['3lc-neo-dark', true]);
  frames.splice(0).forEach(fn => fn()); assert.equal(classes.has('theme-switching'), false);
  port.onmessage({data:{v:1,type:'event',name:'theme',value:'3lc-neo-dark'}}); assert.equal(frames.length, 0, 'the same theme again changes nothing');
  const abort = new AbortController();
  const request = API.http.request('/api/plugins/one/slow', {signal:abort.signal});
  abort.abort(); await assert.rejects(request, error => error.code === 'aborted');
  const before = apiCalls.length;
  await assert.rejects(API.http.request('/never', {signal:abort.signal}), error => error.code === 'aborted');
  assert.equal(apiCalls.length, before);
  const pending = API.http.request('/api/plugins/one/still-running');
  const rejected = assert.rejects(pending, error => error.code === 'closed');
  let disposed = 0; API.lifecycle.onDispose(() => disposed++);
  if (process.argv[3] === 'host-close') port.onmessage({data:{v:1,type:'event',name:'closed'}});
  else events.pagehide();
  await rejected;
  assert.equal(disposed, 1); assert.equal(disconnected, 1); assert.equal(observerClosed, 1);
  assert.equal(port.closed, true); assert.equal(timers.size, 0);
  assert.equal(apiCalls.filter(x => x.method === 'jobs.cancel').length, 1, 'teardown never cancels jobs');
  events.pagehide(); events.message(init); await new Promise(setImmediate);
  assert.equal(disposed, 1); assert.equal(disconnected, 1);
  assert.throws(() => API.libs.io('https://compute.test/one'), error => error.code === 'closed');
  await assert.rejects(API.http.request('/closed'), error => error.code === 'closed');
  console.log('handshake, theme switch, early completion, trusted cancellation, abort, unsubscribe, disposal and job preservation passed');
}
main().catch(error => {console.error(error); process.exitCode = 1;});
