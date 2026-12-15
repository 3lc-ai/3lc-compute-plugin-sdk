# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""``PluginJobs.run``: a start the compute refuses reaches the card's ``onError`` instead of escaping."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tlc_plugin_sdk.shared.job_tracker import job_tracker_script

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _run(tmp_path: Path, *, start: str) -> Any:
    """Mount the tracker on a bare window whose authFetch answers ``start`` (a JS expression) and run one job."""
    harness = tmp_path / "tracker.js"
    harness.write_text(
        "var window = globalThis; var unhandled = [];\n"
        "process.on('unhandledRejection', function (e) { unhandled.push(String(e && e.message || e)); });\n"
        "window.PLUGIN_API = { getConfig: function () { return 'http://compute.test'; }, libs: {},\n"
        "  authFetch: function () { return "
        + start
        + "; } };\n"
        + job_tracker_script()
        + "\nvar seen = { errors: [], done: [], updates: [] };\n"
        "var result = PluginJobs.run('jupyter', { idle_minutes: 60 }, {\n"
        "  onUpdate: function (j) { seen.updates.push(j); }, onDone: function (j) { seen.done.push(j); },\n"
        "  onError: function (j) { seen.errors.push(j); } });\n"
        "result.then(function (r) { seen.result = r; })\n"
        "  .then(function () { return new Promise(function (res) { setTimeout(res, 20); }); })\n"
        "  .then(function () { seen.unhandled = unhandled; process.stdout.write(JSON.stringify(seen)); });\n",
        encoding="utf-8",
    )
    done = subprocess.run(["node", str(harness)], check=True, capture_output=True, text=True)
    return json.loads(done.stdout)


@needs_node
def test_a_refused_start_reaches_on_error_and_escapes_nowhere(tmp_path: Path) -> None:
    refusal = "This run would write its project to this machine's disk, which the node cannot reach."
    out = _run(tmp_path, start=f"Promise.reject(new Error({json.dumps(refusal)}))")
    assert out["errors"] == [{"status": "failed", "error": refusal, "subtitle": refusal}]
    assert out["result"] == {"error": refusal}
    assert out["done"] == [] and out["unhandled"] == []


@needs_node
def test_a_start_answered_with_an_error_body_reaches_on_error(tmp_path: Path) -> None:
    out = _run(
        tmp_path,
        start="Promise.resolve({ json: function () { return Promise.resolve({ error: 'no such plugin' }); } })",
    )
    assert [e["error"] for e in out["errors"]] == ["no such plugin"]
    assert out["unhandled"] == []


@needs_node
@pytest.mark.parametrize(
    "scenario",
    [
        "already_done",
        "missed_event",
        "reconnect",
        "no_socket",
        "cancelled",
        "failed",
        "unsubscribe",
        "coalesced",
        "start_race",
        "retry",
    ],
)
def test_terminal_reconciliation(tmp_path: Path, scenario: str) -> None:
    """A missed live event is recovered once, without leaks or parallel polling."""
    harness = tmp_path / "reconcile.js"
    harness.write_text(
        r"""
const assert = require('node:assert/strict');
var window = globalThis;
var timers = new Map(), timerId = 0, requests = 0, fail = false;
var jobs = [], sockets = {}, updates = [], done = [], errors = [];
var setTimeout = (fn) => { timers.set(++timerId, fn); return timerId; };
var clearTimeout = (id) => timers.delete(id);
function socket(namespace) {
  if (!sockets[namespace]) {
    var listeners = {};
    sockets[namespace] = {
      on: (event, fn) => { (listeners[event] ||= []).push(fn); },
      off: (event, fn) => { var a = listeners[event] || []; var i=a.indexOf(fn); if(i>=0) a.splice(i,1); },
      emit: (event, payload) => (listeners[event] || []).slice().forEach(fn => fn(payload))
    };
  }
  return sockets[namespace];
}
window.PLUGIN_API = {getConfig: () => 'http://compute.test', libs:{io:socket}, authFetch: (url) => {
  if (url.endsWith('/run')) return Promise.resolve({json:async () => ({job_id:'a'})});
  requests++;
  return fail ? Promise.reject(new Error('offline')) : Promise.resolve({json:async () => jobs.slice()});
}};
var handlers = {onUpdate:j=>updates.push(j), onDone:j=>done.push(j), onError:j=>errors.push(j)};
async function flush() { for(var i=0;i<15;i++) await Promise.resolve(); }
async function tick() { var copy=[...timers.values()]; timers.clear(); copy.forEach(fn=>fn()); await flush(); }
"""
        + job_tracker_script()
        + "\nvar scenario = "
        + json.dumps(scenario)
        + ";\n"
        + r"""
(async () => {
  if (scenario === 'no_socket') window.PLUGIN_API.libs.io = null;
  if (['already_done','no_socket','start_race','unsubscribe'].includes(scenario)) {
    jobs=[{id:'a',status:'completed'}];
  }
  if (scenario === 'retry') fail=true;
  var off;
  if (scenario === 'start_race') await PluginJobs.run('trainer',{},handlers);
  else off=PluginJobs.track('/trainer','a',handlers);
  if (scenario === 'coalesced') PluginJobs.track('/trainer','b',handlers);
  if (scenario === 'unsubscribe') off();
  await flush();
  if (scenario === 'coalesced') assert.equal(requests,1, 'tracks share an in-flight read');
  if (scenario === 'already_done' || scenario === 'no_socket' || scenario === 'start_race') {
    assert.equal(done.length,1); assert.equal(timers.size,0);
  } else if (scenario === 'unsubscribe') {
    jobs=[{id:'a',status:'completed'}]; await tick();
    socket('http://compute.test/trainer').emit('job_update',jobs[0]);
    assert.equal(done.length,0); assert.equal(timers.size,0);
  } else {
    assert.equal(done.length,0); assert.equal(timers.size,1);
    fail=false;
    var status=scenario === 'cancelled' ? 'cancelled' : scenario === 'failed' ? 'failed' : 'completed';
    jobs=[{id:'a',status}];
    if (scenario === 'coalesced') jobs.push({id:'b',status:'completed'});
    if (scenario === 'reconnect') { socket('http://compute.test/trainer').emit('connect'); await flush(); }
    else await tick();
    assert.equal(done.length,scenario === 'failed' ? 0 : scenario === 'coalesced' ? 2 : 1);
    assert.equal(errors.length,scenario === 'failed' ? 1 : 0);
    assert.equal(timers.size,0);
  }
  var count=updates.length;
  socket('http://compute.test/trainer').emit('job_update',{id:'a',status:'running'});
  socket('http://compute.test/trainer').emit('job_update',{id:'a',status:'completed'});
  assert.equal(updates.length,count,'late events cannot reopen a terminal/unsubscribed tracker');
})().catch(e=>{ console.error(e); process.exitCode=1; });
""",
        encoding="utf-8",
    )
    result = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr


@needs_node
@pytest.mark.parametrize(
    "scenario",
    [
        "list",
        "ended_stays_ended",
        "heard_while_reading",
        "reconnect",
        "stale_read",
        "stale_failure",
        "start",
        "retry",
        "connect_while_retrying",
        "unwatch",
        "unwatch_while_retrying",
        "unwatch_while_reading",
        "no_socket",
    ],
)
def test_watch(tmp_path: Path, scenario: str) -> None:
    """``watch`` keeps one plugin's jobs current: read, followed live, read again on a reconnect or a start."""
    harness = tmp_path / "watch.js"
    harness.write_text(
        r"""
const assert = require('node:assert/strict');
process.exitCode = 1;
var window = globalThis;
var timers = new Map(), timerId = 0, sockets = {}, reads = [], seen = [];
var setTimeout = (fn, ms) => { timers.set(++timerId, {fn, ms}); return timerId; };
var clearTimeout = (id) => timers.delete(id);
function socket(url) {
  if (!sockets[url]) {
    var listeners = {};
    sockets[url] = {listeners,
      on: (event, fn) => { (listeners[event] ||= []).push(fn); },
      off: (event, fn) => { listeners[event] = (listeners[event] || []).filter(x => x !== fn); },
      emit: (event, payload) => (listeners[event] || []).slice().forEach(fn => fn(payload))};
  }
  return sockets[url];
}
var runAnswer = {job_id: 'new'};
window.PLUGIN_API = {getConfig: () => 'http://compute.test', libs: {io: socket}, authFetch: (url) => {
  if (url.endsWith('/run')) return Promise.resolve({json: async () => runAnswer});
  return new Promise((resolve, reject) => reads.push({
    ok: (jobs) => resolve({json: async () => jobs}), fail: () => reject(new Error('offline'))}));
}};
async function flush() { for (var i = 0; i < 15; i++) await Promise.resolve(); }
function job(id, status, plugin) { return {id, status, plugin_id: plugin || 'split'}; }
var shown = () => seen.at(-1).map(j => j.id + ':' + j.status).sort().join(',');
var s = () => socket('http://compute.test/split');
"""
        + job_tracker_script()
        + "\nvar scenario = "
        + json.dumps(scenario)
        + ";\n"
        + r"""
(async () => {
  if (scenario === 'no_socket') window.PLUGIN_API.libs.io = null;
  var off = PluginJobs.watch('split', jobs => seen.push(jobs));
  assert.equal(reads.length, 1, 'the list is read at once');
  if (scenario === 'list') {
    reads[0].ok([job('a', 'running'), job('x', 'running', 'other'), job('b', 'completed')]); await flush();
    assert.equal(shown(), 'a:running,b:completed');
    s().emit('job_update', job('a', 'completed'));
    assert.equal(shown(), 'a:completed,b:completed');
    s().emit('job_update', job('c', 'queued'));
    assert.equal(shown(), 'a:completed,b:completed,c:queued');
    var count = seen.length;
    s().emit('job_update', job('y', 'queued', 'other'));
    s().emit('job_update', null);
    assert.equal(seen.length, count, "another plugin's job is not in the list");
    seen.at(-1).push(job('z', 'running'));
    s().emit('job_update', job('c', 'running'));
    assert.equal(shown(), 'a:completed,b:completed,c:running', 'each list is a copy');
  } else if (scenario === 'ended_stays_ended') {
    reads[0].ok([job('a', 'completed')]); await flush();
    s().emit('job_update', job('a', 'running'));
    assert.equal(shown(), 'a:completed');
  } else if (scenario === 'heard_while_reading') {
    // The list was read before the job ended, and its end was heard while the list was on its way.
    s().emit('job_update', job('a', 'completed'));
    reads[0].ok([job('a', 'running')]); await flush();
    assert.equal(shown(), 'a:completed');
    // An update heard while reading never puts back under way a job the list says ended.
    s().emit('connect');
    s().emit('job_update', job('b', 'running'));
    reads[1].ok([job('a', 'completed'), job('b', 'completed')]); await flush();
    assert.equal(shown(), 'a:completed,b:completed');
  } else if (scenario === 'reconnect') {
    reads[0].ok([job('a', 'running')]); await flush();
    s().emit('connect');
    assert.equal(reads.length, 2, 'a reconnect reads the list again');
    reads[1].ok([job('b', 'running')]); await flush();
    assert.equal(shown(), 'b:running', 'the list read again replaces the one before');
  } else if (scenario === 'stale_read') {
    s().emit('connect');
    reads[1].ok([job('b', 'running')]); await flush();
    reads[0].ok([job('a', 'running')]); await flush();
    assert.equal(shown(), 'b:running', 'an older read that answers last is dropped');
  } else if (scenario === 'stale_failure') {
    s().emit('connect');
    reads[0].fail(); await flush();
    assert.equal(timers.size, 0, 'an older read that fails retries nothing');
    reads[1].ok([job('b', 'running')]); await flush();
    assert.equal(shown(), 'b:running');
  } else if (scenario === 'start') {
    reads[0].ok([]); await flush();
    await PluginJobs.start('split', {});
    assert.equal(reads.length, 2, 'a job the page starts is read in at once');
    await PluginJobs.start('other', {});
    assert.equal(reads.length, 2, "another plugin's start reads nothing");
    runAnswer = {error: 'busy'};
    await PluginJobs.start('split', {});
    assert.equal(reads.length, 2, 'a refused start reads nothing');
  } else if (scenario === 'retry') {
    reads[0].fail(); await flush();
    assert.equal(seen.length, 0);
    assert.deepEqual([...timers.values()].map(t => t.ms), [15000]);
    var retry = [...timers.values()][0].fn; retry();
    assert.equal(reads.length, 2);
    reads[1].ok([job('a', 'running')]); await flush();
    assert.equal(shown(), 'a:running'); assert.equal(timers.size, 0);
  } else if (scenario === 'connect_while_retrying') {
    reads[0].fail(); await flush();
    s().emit('connect');
    assert.equal(timers.size, 0, 'the read the connect starts replaces the retry');
    assert.equal(reads.length, 2);
  } else if (scenario === 'unwatch') {
    reads[0].ok([job('a', 'running')]); await flush();
    s().emit('connect'); off();
    var count = seen.length;
    reads[1].ok([]); await flush();
    s().emit('job_update', job('a', 'completed'));
    s().emit('connect');
    await PluginJobs.start('split', {});
    assert.equal(seen.length, count); assert.equal(reads.length, 2);
    assert.deepEqual(s().listeners.job_update, []); assert.deepEqual(s().listeners.connect, []);
  } else if (scenario === 'unwatch_while_reading') {
    off();
    reads[0].fail(); await flush();
    assert.equal(timers.size, 0);
  } else if (scenario === 'unwatch_while_retrying') {
    reads[0].fail(); await flush();
    off();
    assert.equal(timers.size, 0);
  } else if (scenario === 'no_socket') {
    reads[0].ok([job('a', 'running')]); await flush();
    assert.equal(shown(), 'a:running');
  }
  process.exitCode = 0;
})().catch(e => { console.error(e); process.exitCode = 1; });
""",
        encoding="utf-8",
    )
    result = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr


@needs_node
def test_a_start_leaves_the_jobs_project_to_the_hub(tmp_path: Path) -> None:
    """The page's launch project is not stamped: the Hub defaults it from the job's tables first."""
    harness = tmp_path / "start.js"
    harness.write_text(
        "var window = globalThis; var sent = [];\n"
        "window.PLUGIN_API = { getConfig: function () { return 'http://compute.test'; }, libs: {},\n"
        "  context: { projectName: 'A' },\n"
        "  authFetch: function (url, options) { sent.push(JSON.parse(options.body));\n"
        "    return Promise.resolve({ json: function () { return Promise.resolve({}); } }); } };\n"
        + job_tracker_script()
        + "\nPluginJobs.start('split', { table_url: 's3://b/projects/B/datasets/d/tables/t' })\n"
        "  .then(function () { return PluginJobs.start('yolo', { project_name: 'C' }); })\n"
        "  .then(function () { process.stdout.write(JSON.stringify(sent)); });\n",
        encoding="utf-8",
    )
    done = subprocess.run(["node", str(harness)], check=True, capture_output=True, text=True)
    sent = json.loads(done.stdout)
    assert sent == [{"table_url": "s3://b/projects/B/datasets/d/tables/t"}, {"project_name": "C"}]
