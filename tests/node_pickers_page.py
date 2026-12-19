# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: E501 — the embedded JS keeps its own line lengths
"""A page with the size and location pickers over a made-up provider, for the browser tests."""

from __future__ import annotations

from tlc_plugin_sdk.shared.catalog_table import CATALOG_TABLE_JS
from tlc_plugin_sdk.shared.node_pickers import NODE_PICKERS_JS

# The provider: what it answers per kind and location, and where each size is offered. `calls`
# lists every lookup that reached it; `fail` makes the next lookups reject, and a promise in `hold`
# keeps them unanswered until it resolves.
_PROVIDER = r"""
window.calls = [];
window.fail = '';
window.hold = null;
window.many = 0;            // this many CPU sizes
window.noneAt = '';         // the location where no size can be started
var PRICES = { westeurope: 1, norwayeast: 1.25 };
var SIZES = [
  { id: 'NC4as_T4_v3', label: 'NC4as T4 v3', description: 'Entry GPU', vcpus: 4, memory_gb: 28, gpu_name: 'T4', gpu_count: 1,
    gpu_memory_gb: 16, hourly: 0.53, hourly_spot: 0.21, available: true, recommended: true, cells: { disk: 180, family: 'NCas' } },
  { id: 'NC24ads_A10_v4', label: 'NC24ads A10 v4', vcpus: 24, memory_gb: 220, gpu_name: 'A10', gpu_count: 1,
    gpu_memory_gb: 24, hourly: 4.6, available: true, capacity: 'Low stock', cells: { disk: 880, family: 'NCads' } },
  { id: 'NC48ads_A100_v4', label: 'NC48ads A100 v4', vcpus: 48, memory_gb: 440, gpu_name: 'A100', gpu_count: 2,
    gpu_memory_gb: 80, hourly: 7.35, available: false, unavailable_reason: 'Quota: 0 of 48 vCPUs',
    cells: { disk: 1700, family: 'NCads' } },
  { id: 'ND96_H100', label: '<img src=x onerror="window.pwned=1">', vcpus: 96, memory_gb: 900, gpu_name: 'H100', gpu_count: 8,
    gpu_memory_gb: 80, hourly: null, available: null, cells: { family: '<b>NDs</b>' }, only: 'westeurope' },
];
var CPU = [
  { id: 'D4s_v5', label: 'D4s v5', vcpus: 4, memory_gb: 16, hourly: 0.19, currency: 'EUR', available: true },
  { id: 'D8s_v5', label: 'D8s v5', vcpus: 8, memory_gb: 32, hourly: 0.38, currency: 'NOK', available: true },
  { id: 'free', label: 'Free tier', vcpus: 1, memory_gb: 1, hourly: 0, currency: 'EUR' },
];
var PLACES = [{ id: 'westeurope', label: 'West Europe' }, { id: 'norwayeast', label: 'Norway East' }, { id: 'eastus', label: 'East US' }];
function answer(what, value) {
  return new Promise(function(resolve, reject) {
    setTimeout(function() {
      Promise.resolve(window.hold).then(function() { if (window.fail) reject(new Error(window.fail)); else resolve(value); });
    }, 5);
  });
}
window.PLUGIN_API = { nodes: {
  catalog: function(q) {
    window.calls.push(['catalog', q.connection_id, q.kind, q.location]);
    var where = q.location || 'westeurope', factor = PRICES[where] || 1.5;
    if (q.kind === 'cpu' && window.many) {
      var many = [];
      for (var i = 0; i < window.many; i++) many.push({ id: 'cpu-' + i, label: 'CPU ' + i, vcpus: i + 1, memory_gb: 4, hourly: 0.01 * (i + 1), currency: 'USD', available: true });
      return answer('catalog', { offers: many, location: where });
    }
    if (q.kind === 'cpu') return answer('catalog', { offers: CPU, location: where });
    var offers = SIZES.filter(function(s) { return !s.only || s.only === where; }).map(function(s) {
      var o = Object.assign({ currency: 'USD' }, s);
      if (o.hourly) o.hourly = Math.round(o.hourly * factor * 100) / 100;
      if (window.noneAt === where) { o.available = false; o.unavailable_reason = 'Quota: 0 vCPUs'; }
      return o;
    });
    return answer('catalog', { offers: offers, location: where, columns: [
      { key: 'disk', label: 'Disk (GB)', type: 'float' }, { key: 'family', label: 'Family', type: 'string' }] });
  },
  locations: function(q) {
    window.calls.push(['locations', q.connection_id, q.node_type]);
    if (q.connection_id === 'runpod') return answer('locations', { locations: [{ id: 'eu-ro-1', capacity: 'High' }], default: '' });
    var size = SIZES.filter(function(s) { return s.id === q.node_type; })[0];
    return answer('locations', { node_type: q.node_type, default: 'westeurope', locations: PLACES.map(function(p) {
      var offered = !size ? null : (p.id !== 'eastus' && (!size.only || size.only === p.id));
      return { id: p.id, label: p.label, available: offered, capacity: p.id === 'norwayeast' && offered ? 'Low stock' : '' };
    }) });
  },
} };
"""

_STYLE = """
body { font: 13px/1.4 system-ui, sans-serif; margin: 24px; max-width: 1040px; color: #1d2330;
  --border: #d0d4dc; --text-muted: #6b7280; --ac: #3b6fe0; --ac-soft: rgba(59,111,224,.14); }
h3 { font-size: 13px; margin: 22px 0 8px; }
"""


def pickers_page() -> str:
    """The page: a Location section and a Sizes section, each an empty container to mount on."""
    return (
        f"<!doctype html><html><meta charset='utf-8'><style>{_STYLE}</style>"
        "<body class='tlc-node-pickers'><h3>Location</h3><div id='place'></div><h3>Size</h3><div id='sizes'></div>"
        f"<script>{_PROVIDER}</script><script>{CATALOG_TABLE_JS}</script><script>{NODE_PICKERS_JS}</script></body></html>"
    )
