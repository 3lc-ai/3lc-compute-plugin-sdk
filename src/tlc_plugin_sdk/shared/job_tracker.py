# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Shared client helper: subscribe a plugin's own UI to the generic job channel.

Every host/venv job already broadcasts a generic ``job_update`` SocketIO event on
its namespace, carrying the schema the frontend renders without plugin knowledge
(``status``, ``progress.{percent,label,timing}``, ``run_url``, ``metrics[]``). A
plugin's *own* ``ui.html`` can be a **second consumer** of that same channel to
drive a richer, plugin-tailored view — no bespoke events needed for the generic
lifecycle (a plugin reaches for ``ctx.emit`` only for telemetry the generic
schema can't express, e.g. a loss curve).

This module returns that subscription client as an injectable ``<script>`` block,
mirroring :func:`tlc_plugin_sdk.shared.alias_ui.alias_ui_script`. After injecting it
a plugin UI gets a ``window.PluginJobs`` object::

    PluginJobs.run(pluginId, params, {onUpdate, onDone, onError})  // start + track
    PluginJobs.start(pluginId, params)                              // -> Promise<{job_id,status,namespace}>
    PluginJobs.track(namespace, jobId, {onUpdate, onDone, onError}) // -> unsubscribe()
    PluginJobs.cancel(jobId)                                        // -> Promise<{cancelled}>
    PluginJobs.on(namespace, event, handler)                        // -> unsubscribe(); custom ctx.emit() events
    PluginJobs.list(pluginId?)                                      // -> Promise<PluginJobUpdate[]>; seed-on-mount
    PluginJobs.watch(pluginId, onJobs)                              // -> unwatch(); all the plugin's jobs, kept current

``onDone`` fires for ``completed`` and for ``cancelled`` (read ``job.status`` before saying the
job finished), ``onError`` for ``failed``.

``run`` pre-subscribes and buffers so a job that finishes between the ``/run``
response and the client subscribing still delivers its terminal event. Active trackers
also reconcile terminal state from the host job list, including after reconnects.
"""

from __future__ import annotations

# fmt: off
JOB_TRACKER_JS = r"""
// ── Shared plugin job tracker (generic job_update channel) ──────────────
(function(){
  if (window.PluginJobs) { return; }
  var API = window.PLUGIN_API;
  function _computeUrl(){ return (API && API.getConfig && API.getConfig('compute_service_url')) || ''; }

  // One socket per namespace, reused across jobs.
  var _sockets = {};
  function _socket(namespace){
    if (_sockets[namespace]) { return _sockets[namespace]; }
    var io = API && API.libs && API.libs.io;
    if (!io) { return null; }
    var s = io(_computeUrl() + namespace, {
      path: '/socket.io/', transports: ['websocket', 'polling'], reconnection: true
    });
    _sockets[namespace] = s;
    return s;
  }

  // Warm a namespace socket on mount. track()/on() connect lazily, and SocketIO never
  // replays server->client events to a client that was not yet connected.
  function connect(namespace){ return !!_socket(namespace); }

  function start(pluginId, params){
    params = params || {};
    // Attribute the job to the launch project so it shows in that project's generic
    // Queue & Progress pane — the panel polls /api/plugins/jobs?project=<name> and the
    // host filters by the record's project_name. Default it from the plugin's launch
    // context (empty when launched bare from the sidebar — such jobs only appear on the
    // global Queue page). An explicit params.project_name always wins.
    var ctxProject = (API && API.context && API.context.projectName) || '';
    if (ctxProject && !params.project_name){
      var merged = {}; for (var k in params){ if (params.hasOwnProperty(k)) { merged[k] = params[k]; } }
      merged.project_name = ctxProject;
      params = merged;
    }
    return API.authFetch(_computeUrl() + '/api/plugins/' + pluginId + '/run', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params)
    }).then(function(r){ return r.json(); }).then(function(resp){
      // The plugin's watched lists read it in now: its first job_update may come before they hear it.
      if (resp && resp.job_id){
        _watchers.forEach(function(w){ if (w.pluginId === pluginId) { w.read(); } });
      }
      return resp;
    });
  }

  function cancel(jobId){
    if (API.jobs && API.jobs.cancel) { return API.jobs.cancel(jobId); }
    return API.authFetch(_computeUrl() + '/api/plugins/jobs/' + jobId + '/cancel', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
    }).then(function(r){ return r.json(); });
  }

  // List the host's generic job records, resolving to the same PluginJobUpdate[]
  // shape the job_update channel delivers. Optionally filtered (client-side) to one
  // plugin by its id. Use it to seed a freshly-mounted fragment from the durable job
  // list — the fragment is torn down on navigation and job_update is live-only, so a
  // long job already running has no live event to catch until it next progresses.
  function list(pluginId){
    return API.authFetch(_computeUrl() + '/api/plugins/jobs', { method: 'GET' })
      .then(function(r){ return r.json(); })
      .then(function(jobs){
        if (!Array.isArray(jobs)) { jobs = (jobs && jobs.jobs) || []; }
        if (pluginId){ jobs = jobs.filter(function(j){ return j && j.plugin_id === pluginId; }); }
        return jobs;
      });
  }

  // Socket.IO is live-only: a terminal event can be lost during a disconnect or
  // before track() subscribes. Reconcile terminal states from the authoritative job
  // list on subscription/reconnect and every five seconds while anything is tracked.
  // All jobs share one request/timer. Polling never rolls back newer live progress.
  var _tracked = [];
  var _pollTimer = null;
  var _polling = false;
  function _terminal(job){
    return job && (job.status === 'completed' || job.status === 'cancelled' || job.status === 'failed');
  }
  function _reconcile(){
    if (!_tracked.length || _polling) { return; }
    _polling = true;
    list().then(function(jobs){
      _tracked.slice().forEach(function(entry){
        var job = jobs.find(function(j){ return j && j.id === entry.id; });
        if (_terminal(job)) { entry.receive(job); }
      });
    }).catch(function(){
      // A temporary network/auth failure is not a failed training job. Retry while
      // tracking, and let the existing socket keep delivering live updates.
    }).then(function(){
      _polling = false;
      if (_tracked.length && _pollTimer === null){
        _pollTimer = setTimeout(function(){ _pollTimer = null; _reconcile(); }, 5000);
      }
    });
  }
  function _watchTerminal(jobId, receive){
    var entry = {id: jobId, receive: receive};
    _tracked.push(entry);
    _reconcile();
    return function(){
      _tracked = _tracked.filter(function(item){ return item !== entry; });
      if (!_tracked.length && _pollTimer !== null){ clearTimeout(_pollTimer); _pollTimer = null; }
    };
  }

  // Every job of one plugin, kept current, for a page that lists them: onJobs(jobs) gets the whole list (the
  // records list() gives) once it is read, on each job_update of the plugin, and when the socket connects
  // again (it is read again then). A job start() starts for the plugin is read in at once. A job that ended
  // stays ended: an update that arrives late never puts it back under way. Returns unwatch().
  var WATCH_RETRY_MS = 15000;
  var _watchers = [];
  function watch(pluginId, onJobs){
    var s = _socket('/' + pluginId);
    var jobs = [];
    var live = null;     // the job_updates heard while the list is being read: newer than it, or as new
    var stopped = false, retry = null, reading = 0;
    function put(job){
      for (var i = 0; i < jobs.length; i++){
        if (jobs[i].id === job.id){
          if (!_terminal(jobs[i]) || _terminal(job)) { jobs[i] = job; }
          return;
        }
      }
      jobs.push(job);
    }
    function deliver(){ onJobs(jobs.slice()); }
    function onUpd(job){
      if (!job || job.plugin_id !== pluginId) { return; }
      if (live) { live.push(job); }
      put(job); deliver();
    }
    function read(){
      if (retry !== null) { clearTimeout(retry); retry = null; }
      var current = ++reading;
      live = [];
      list(pluginId).then(function(fresh){
        if (stopped || current !== reading) { return; }
        var heard = live; live = null;
        jobs = [];
        fresh.forEach(put);
        heard.forEach(put);
        deliver();
      }, function(){
        if (stopped || current !== reading) { return; }
        live = null;
        retry = setTimeout(read, WATCH_RETRY_MS);
      });
    }
    var entry = {pluginId: pluginId, read: read};
    _watchers.push(entry);
    if (s) { s.on('job_update', onUpd); s.on('connect', read); }
    read();
    return function(){
      stopped = true;
      if (retry !== null) { clearTimeout(retry); retry = null; }
      if (s) { s.off('job_update', onUpd); s.off('connect', read); }
      _watchers = _watchers.filter(function(w){ return w !== entry; });
    };
  }

  // Subscribe to a plugin's own custom ctx.emit() event on its namespace.
  // Returns an unsubscribe function. Use for rich per-job detail the flat generic
  // job_update schema can't carry (a result payload, a loss curve, per-item rows).
  // Subscribe BEFORE calling run() so the socket is connected when the event fires.
  function on(namespace, event, handler){
    var s = _socket(namespace);
    if (!s) { return function(){}; }
    s.on(event, handler);
    return function(){ s.off(event, handler); };
  }

  // Subscribe to job_update for one job on a known namespace. Returns unsubscribe().
  function track(namespace, jobId, handlers){
    handlers = handlers || {};
    var s = _socket(namespace);
    var done = false;
    var unwatch = null;
    function off(){
      done = true;
      if (s) { s.off('job_update', onUpd); s.off('connect', _reconcile); }
      if (unwatch) { unwatch(); unwatch = null; }
    }
    function onUpd(job){
      if (done || !job || job.id !== jobId) { return; }
      if (handlers.onUpdate) { handlers.onUpdate(job); }
      if (job.status === 'completed' || job.status === 'cancelled'){
        off(); if (handlers.onDone) { handlers.onDone(job); }
      } else if (job.status === 'failed'){
        off(); if (handlers.onError) { handlers.onError(job); }
      }
    }
    if (s) { s.on('job_update', onUpd); s.on('connect', _reconcile); }
    unwatch = _watchTerminal(jobId, onUpd);
    return off;
  }

  // Start a job and track it. Pre-subscribes on the default namespace and buffers
  // events so a job that completes before we learn its id still delivers onDone.
  function run(pluginId, params, handlers){
    handlers = handlers || {};
    var ns = '/' + pluginId;          // default channel; corrected from resp.namespace
    var s = _socket(ns);
    var jobId = null;
    var done = false;
    var buffer = [];
    var unwatch = null;

    function cleanup(){
      if (s) { s.off('job_update', onUpd); s.off('connect', _reconcile); }
      if (unwatch) { unwatch(); unwatch = null; }
    }
    function dispatch(job){
      if (done) { return; }
      if (handlers.onUpdate) { handlers.onUpdate(job); }
      if (job.status === 'completed' || job.status === 'cancelled'){
        done = true; cleanup(); if (handlers.onDone) { handlers.onDone(job); }
      } else if (job.status === 'failed'){
        done = true; cleanup(); if (handlers.onError) { handlers.onError(job); }
      }
    }
    function onUpd(job){
      if (!job) { return; }
      if (jobId === null) { buffer.push(job); return; }   // id unknown yet -> buffer
      if (job.id !== jobId) { return; }
      dispatch(job);
    }
    if (s) { s.on('job_update', onUpd); s.on('connect', _reconcile); }

    return start(pluginId, params).then(function(resp){
      if (!resp || resp.error || !resp.job_id){
        cleanup();
        var emsg = (resp && resp.error) || 'Failed to start job';
        if (handlers.onError) { handlers.onError({ status: 'failed', error: emsg, subtitle: emsg }); }
        return resp;
      }
      jobId = resp.job_id;
      // If the job actually runs on a custom namespace, move the listener there.
      if (resp.namespace && resp.namespace !== ns){
        cleanup();
        s = _socket(resp.namespace);
        if (s) { s.on('job_update', onUpd); s.on('connect', _reconcile); }
      }
      // Replay anything buffered for this job (may include the terminal event).
      var pending = buffer.filter(function(j){ return j.id === jobId; });
      buffer = [];
      pending.forEach(dispatch);
      if (!done) { unwatch = _watchTerminal(jobId, dispatch); }
      return resp;
    }, function(err){
      // A start the compute refused (a 409 with its reason, a 403, an unreachable service): the Hub's
      // authFetch rejects with the reason, and the card's onError is where the person reads it. Without
      // this the rejection escaped run() unhandled and the card showed nothing.
      cleanup();
      var emsg = (err && err.message) || (err ? String(err) : '') || 'Failed to start job';
      if (handlers.onError) { handlers.onError({ status: 'failed', error: emsg, subtitle: emsg }); }
      return { error: emsg };
    });
  }

  window.PluginJobs = { start: start, track: track, run: run, cancel: cancel, on: on, list: list, connect: connect,
                        watch: watch };
})();
"""
# fmt: on


def job_tracker_script() -> str:
    """Return the shared plugin-job tracker JavaScript block.

    Inject once into a plugin's ``ui.html`` (inside the opening ``<script>``),
    then drive the generic lifecycle via ``window.PluginJobs`` — see the module
    docstring for the API.

    Returns:
        The ``PluginJobs`` client as a self-installing JS string.

    """
    return JOB_TRACKER_JS
