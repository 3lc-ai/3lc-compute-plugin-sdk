// Copyright 2026 3LC Inc.
// SPDX-License-Identifier: Apache-2.0
// PLUGIN_API.markdown is the Hub's renderer (window.TlcMarkdown, sent with its libraries) with this frame's Hub, Lab
// and Dashboard; without the renderer there is none. PLUGIN_API.labUrl is the Lab's address when the Hub sends a Lab
// path, and '' otherwise.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(process.argv[2], 'utf8');

// The Hub's renderer as the frame receives it, recording what it was asked.
const RENDERER = 'window.TlcMarkdown = {render(text, options) { window.rendered = {text, options}; return {tag: "div"}; }};';

async function start(init) {
  const events = {};
  const root = {querySelector: () => null, querySelectorAll: () => [], innerHTML: '', style: {}};
  const parent = {postMessage() {}};
  let context;
  const doc = {documentElement: {setAttribute() {}, style: {}, scrollHeight: 100},
    body: {}, getElementById: () => root,
    head: {appendChild(el) { if (el.tag === 'script' && el.text) vm.runInContext(el.text, context); else if (el.onload) el.onload(); },
      insertBefore() {}},
    createElement: tag => ({tag}), addEventListener() {}, removeEventListener() {}};
  context = {console, URL, URLSearchParams, Headers, Response, FormData, AbortController, document: doc,
    location: {search: '?hub=https://hub.test', href: 'https://compute.test/api/plugin-frame/', pathname: '/api/plugin-frame/'},
    history: {replaceState() {}}, parent, addEventListener: (name, fn) => events[name] = fn,
    ResizeObserver: class {observe() {} disconnect() {}}, setTimeout: () => 0, clearTimeout() {}};
  context.window = context; vm.createContext(context); vm.runInContext(source, context);
  const port = {close() {}, postMessage() {}};
  events.message({data: {v: 1, type: 'init', pluginId: 'one', html: '', config: {compute_service_url: 'https://compute.test'},
    ...init}, source: parent, origin: 'https://hub.test', ports: [port]});
  await new Promise(setImmediate);
  assert.ok(context.PLUGIN_API, 'the page starts');
  return context;
}

async function main() {
  // With the renderer, a Lab and a Dashboard: the Hub's origin, the frame's Lab and Dashboard links and copyAll pass
  // through. The Lab's link is a Hub path.
  let frame = await start({scripts: [{js: RENDERER}], dashboardBase: 'https://dash.test/?object_service=os',
    labBase: '/lab'});
  const element = frame.PLUGIN_API.markdown.render('**hi**', {copyAll: true});
  assert.equal(element.tag, 'div');
  const {text, options} = frame.rendered;
  assert.equal(text, '**hi**');
  assert.equal(options.copyAll, true);
  assert.equal(options.hubOrigin, 'https://hub.test');
  assert.equal(options.dashboardUrl({project: 'p', table: 's3://b/t'}),
    'https://dash.test/?project=p&table=s3%3A%2F%2Fb%2Ft&object_service=os');
  assert.equal(frame.PLUGIN_API.labUrl({project: 'p', table: 's3://b/t'}), '/lab?project=p&table=s3%3A%2F%2Fb%2Ft');
  assert.equal(options.labUrl, frame.PLUGIN_API.labUrl);
  frame.PLUGIN_API.markdown.render('plain');
  assert.equal(frame.rendered.options.copyAll, false);

  // A Hub without a Lab, one that sends none, or a Lab base that is not a Hub path: no Lab links, the Dashboard's stay.
  for (const labBase of [undefined, '', 'https://x/lab', '//x/lab']) {
    frame = await start({scripts: [{js: RENDERER}], dashboardBase: 'https://dash.test/', labBase});
    assert.equal(frame.PLUGIN_API.labUrl({project: 'p', table: 's3://b/t'}), '', String(labBase));
    frame.PLUGIN_API.markdown.render('x');
    assert.equal(frame.rendered.options.labUrl, null, String(labBase));
    assert.equal(frame.rendered.options.dashboardUrl({table: 't'}), 'https://dash.test/?table=t', String(labBase));
  }

  // A Hub with no Dashboard gives a relative base, which in the frame would mean the compute service: no table links.
  frame = await start({scripts: [{js: RENDERER}], dashboardBase: '/?object_service=os'});
  frame.PLUGIN_API.markdown.render('x');
  assert.equal(frame.rendered.options.dashboardUrl, null);

  // A Hub that sends no renderer: no PLUGIN_API.markdown, so a page can tell.
  frame = await start({scripts: [], dashboardBase: 'https://dash.test/'});
  assert.equal(frame.PLUGIN_API.markdown, undefined);
  console.log('markdown passed');
}
main().catch(error => {console.error(error); process.exitCode = 1;});
