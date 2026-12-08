// Copyright 2026 3LC Inc.
// SPDX-License-Identifier: Apache-2.0
// What a provider's create page gets from the Hub: the node lookups, the Connection chooser and the create
// intent, each only where the Hub's init names it.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(process.argv[2], 'utf8');

async function start(capabilities) {
  const events = {}, timers = [], sent = [];
  const root = {querySelector: () => null, querySelectorAll: () => [], innerHTML: ''};
  const parent = {postMessage() {}};
  const doc = {documentElement: {setAttribute() {}, style: {}, scrollHeight: 100},
    body: {}, getElementById: () => root, head: {appendChild: el => el.onload(), insertBefore() {}},
    createElement: () => ({}), addEventListener() {}, removeEventListener() {}};
  const context = {console, URL, URLSearchParams, Headers, Response, FormData, AbortController, document: doc,
    location: {search: '?hub=https://hub.test', href: 'https://compute.test/api/plugin-frame/', pathname: '/api/plugin-frame/'},
    history: {replaceState() {}}, parent, addEventListener: (name, fn) => events[name] = fn,
    ResizeObserver: class {observe() {} disconnect() {}},
    setTimeout: (fn, ms) => { timers.push({fn, ms}); return timers.length; }, clearTimeout() {}};
  context.window = context; vm.createContext(context); vm.runInContext(source, context);
  const answers = {};
  const port = {close() {}, postMessage(message) {
    if (message.type !== 'call') return;
    sent.push(message);
    const reply = message.method in answers ? answers[message.method](message) : {ok: true, value: {}};
    queueMicrotask(() => port.onmessage({data: Object.assign({v: 1, type: 'reply', id: message.id}, reply)}));
  }};
  events.message({data: {v: 1, type: 'init', pluginId: 'azure', html: '', capabilities, config: {compute_service_url: 'https://compute.test'}},
    source: parent, origin: 'https://hub.test', ports: [port]});
  await new Promise(setImmediate);
  assert.ok(context.PLUGIN_API, 'the page started');
  return {API: context.PLUGIN_API, sent, timers, answers};
}

function json(value, status) {
  return {ok: true, value: {status: status || 200, statusText: 'OK', headers: [['content-type', 'application/json']],
    body: new TextEncoder().encode(JSON.stringify(value)).buffer}};
}

async function main() {
  // A page of a plugin that is not a provider, or on a Hub without these calls, has none of them.
  const plain = await start([]);
  assert.equal(plain.API.nodes.catalog, undefined);
  assert.equal(plain.API.nodes.locations, undefined);
  assert.equal(plain.API.nodes.check, undefined);
  assert.equal(plain.API.connections, undefined);
  assert.equal(plain.API.intent, undefined);
  assert.equal(plain.API.has('nodes.catalog'), false);

  const {API, sent, timers, answers} = await start(['nodes.catalog', 'nodes.locations', 'nodes.check', 'connections.choose', 'intent.get', 'intent.done']);
  assert.ok(API.has('nodes.catalog') && API.has('connections.choose') && API.has('intent.done'));

  // The lookups are requests to the page's own compute, which wait as long as any infrastructure route.
  answers['compute.request'] = () => json({offers: [{id: 'T4', currency: 'EUR'}], location: 'westeurope'});
  const catalog = await API.nodes.catalog({connection_id: 'c 1', kind: 'gpu', location: 'west europe', plugin_id: 'other'});
  assert.deepEqual(JSON.parse(JSON.stringify(catalog)), {offers: [{id: 'T4', currency: 'EUR'}], location: 'westeurope'});
  assert.equal(sent.at(-1).method, 'compute.request');
  assert.equal(sent.at(-1).args[0], '/api/infra/nodes/catalog?connection_id=c+1&kind=gpu&location=west+europe');
  assert.equal(sent.at(-1).args[1].method, 'GET');
  assert.equal(timers.at(-1).ms, 125000);
  // What is not named is left out, so the compute's own defaults apply.
  await API.nodes.catalog({kind: 'cpu'});
  assert.equal(sent.at(-1).args[0], '/api/infra/nodes/catalog?kind=cpu');
  await API.nodes.locations({connection_id: 'c1', node_type: 'Standard_NC4as_T4_v3'});
  assert.equal(sent.at(-1).args[0], '/api/infra/nodes/catalog/locations?connection_id=c1&node_type=Standard_NC4as_T4_v3');
  await API.nodes.locations();
  assert.equal(sent.at(-1).args[0], '/api/infra/nodes/catalog/locations');

  answers['compute.request'] = () => json({ok: false, checks: [{level: 'blocked', detail: 'No quota.'}]});
  const asked = {connection_id: 'c1', node_type: 'T4', kind: 'gpu', location: 'westeurope', options: {disk_gb: '200'}};
  const checked = await API.nodes.check(asked);
  assert.equal(checked.checks[0].level, 'blocked');
  assert.equal(sent.at(-1).args[0], '/api/infra/nodes/preflight');
  assert.equal(sent.at(-1).args[1].method, 'POST');
  assert.equal(sent.at(-1).args[1].headers['Content-Type'], 'application/json');
  assert.deepEqual(JSON.parse(sent.at(-1).args[1].body), asked);
  assert.equal(timers.at(-1).ms, 125000);

  // A refused lookup rejects with the Hub's failure, its sentence and status kept.
  answers['compute.request'] = () => ({ok: false, error: {code: 'http', message: 'The Connection may not list sizes.', status: 403}});
  await assert.rejects(API.nodes.catalog({connection_id: 'c1'}), error => error.code === 'http' && error.status === 403 && /may not list sizes/.test(error.message));

  // The chooser waits on a person, and is always asked for a node Connection.
  answers['connections.choose'] = () => ({ok: true, value: {id: 'c1', name: 'Research subscription'}});
  assert.deepEqual(JSON.parse(JSON.stringify(await API.connections.choose('storage'))), {id: 'c1', name: 'Research subscription'});
  assert.equal(JSON.stringify(sent.at(-1).args), JSON.stringify(['nodes']));
  assert.equal(timers.at(-1).ms, 600000);
  answers['connections.choose'] = () => ({ok: true, value: null});
  assert.equal(await API.connections.choose(), null);
  answers['connections.choose'] = () => ({ok: false, error: {code: 'unavailable', message: 'No Connection can be used here.'}});
  await assert.rejects(API.connections.choose(), error => error.code === 'unavailable');

  // The intent reaches the page as the Hub answers it, the Connection to start with included.
  answers['intent.get'] = () => ({ok: true, value: {kind: 'like_node', node_id: 'n1', for_plugin: '', connection: {id: 'c1', name: 'Research subscription'}}});
  const intent = await API.intent.get();
  assert.equal(intent.node_id, 'n1');
  assert.equal(JSON.stringify(intent.connection), JSON.stringify({id: 'c1', name: 'Research subscription'}));
  answers['intent.get'] = () => ({ok: true, value: {kind: 'like_node', node_id: 'n1', for_plugin: '', connection: null}});
  assert.equal((await API.intent.get()).connection, null);
  answers['intent.get'] = () => ({ok: true, value: null});
  assert.equal(await API.intent.get(), null);
  // The Hub is handed the node's id, whether the page gives the record or the id.
  answers['intent.done'] = () => ({ok: true, value: null});
  await API.intent.done({id: 'n2', token: 'never sent'});
  assert.equal(JSON.stringify(sent.at(-1).args), JSON.stringify(['n2']));
  await API.intent.done('n3');
  assert.equal(JSON.stringify(sent.at(-1).args), JSON.stringify(['n3']));
  answers['intent.done'] = () => ({ok: false, error: {code: 'busy', message: 'The page is not shown.'}});
  await assert.rejects(API.intent.done('n3'), error => error.code === 'busy');
  // A node's cost label reads the record's rate in the record's own currency; an unknown rate is "-".
  const cost = node => API.nodeHourlyCost(node);
  assert.equal(cost({hourly_rate: 1.21}), '≈ $1.21/h');
  assert.equal(cost({hourly_rate: 0.3, currency: 'EUR', pricing: 'spot'}), 'Spot estimate €0.30/h');
  assert.equal(cost({hourly_rate: 12.5, currency: 'NOK'}).replace(/\s/g, ' '), '≈ NOK 12.50/h');
  assert.equal(cost({hourly_rate: 0.085, currency: 'USD'}), '≈ $0.085/h');
  assert.equal(cost({hourly_rate: 0.05, currency: ''}), '≈ $0.05/h');
  assert.equal(cost({hourly_rate: 3, currency: 'not a code'}), '≈ 3.00 not a code/h');
  for (const unknown of [{}, {hourly_rate: null}, {hourly_rate: 0}, {hourly_rate: 0.0004}, {hourly_rate: -1}, {hourly_rate: '1.2'}, {hourly_rate: NaN}]) {
    assert.equal(cost(unknown), '-');
  }
  assert.equal(API.nodeHourlyCost(), '-');
  console.log('node create calls passed');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
