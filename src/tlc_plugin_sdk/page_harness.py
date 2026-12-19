# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""A plugin's page in a real browser, on the packaged runtime, for the plugin's own tests.

The page is the fragment the plugin serves, started by the runtime as a Hub would start it: its fields
from the request model, its launched table, its start button. What the page asks its plugin (the check,
the plugin's own routes) is answered by the plugin itself, through a :class:`PluginHarness`; a start is
recorded and answered as the service would. No Compute Service and no Hub are involved::

    playwright = pytest.importorskip("playwright.sync_api")

    def test_the_page_shows_what_the_check_found():
        with PluginHarness.from_manifest(PLUGIN_DIR) as harness, open_page(harness) as page:
            page.set("#splitter-table-url", TABLE)
            page.frame.wait_for_function("() => document.getElementById('splitter-facts').textContent")
            page.frame.click("[data-start]")
            assert page.started() == [{"table_url": TABLE, "mode": "random", ...}]

Needs Playwright and a Chromium (``uv run --with playwright pytest``); the SDK does not depend on it,
and a test that opens a page is skipped where Playwright is missing.
"""

from __future__ import annotations

import json
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from tlc_plugin_sdk.shared.frame_runtime import frame_runtime_script

if TYPE_CHECKING:
    from collections.abc import Generator

    from tlc_plugin_sdk.harness import PluginHarness

_HUB = "https://hub.test"
_COMPUTE = "https://compute.test"

#: The Hub's ``<tlc-table-field>``, as far as a page depends on it: a value a person types or a test sets,
#: and not valid once its table is gone (``page.set(selector, GONE_TABLE)``).
GONE_TABLE = "gone://table"
_TABLE_FIELD = f"""customElements.define('tlc-table-field', class extends HTMLElement {{
  static formAssociated = true;
  constructor() {{ super(); this.text = ''; }}
  get value() {{ return this.text; }}
  set value(text) {{ this.text = String(text); }}
  checkValidity() {{ return this.text !== {json.dumps(GONE_TABLE)}; }}
  get validationMessage() {{ return this.checkValidity() ? '' : 'This table no longer exists. Choose another.'; }}
}});"""

#: The Hub's ``<tlc-table-list>``, as far as a page depends on it: its value is a list of URLs (``page.set(selector,
#: [url, ...])``), not valid while shorter than its ``min`` or naming ``GONE_TABLE``, which is then its ``missing``,
#: and one row per table whose ``.tlc-table-list-detail`` cell the page fills through ``rowDetail``.
_TABLE_LIST = f"""(() => {{
const WORDS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'];
customElements.define('tlc-table-list', class extends HTMLElement {{
  static formAssociated = true;
  constructor() {{ super(); this.urls = []; this.detail = null; }}
  get value() {{ return this.urls.slice(); }}
  set value(list) {{
    this.urls = Array.isArray(list) ? [...new Set(list.map(String).map(url => url.trim()).filter(Boolean))] : [];
    this.draw();
  }}
  get missing() {{ return this.urls.filter(url => url === {json.dumps(GONE_TABLE)}); }}
  get rowDetail() {{ return this.detail; }}
  set rowDetail(fill) {{ this.detail = typeof fill === 'function' ? fill : null; this.draw(); }}
  draw() {{
    this.replaceChildren(...this.urls.map(url => {{
      const row = document.createElement('div'), cell = document.createElement('div');
      row.className = 'tlc-table-list-row';
      cell.className = 'tlc-table-list-detail';
      row.appendChild(cell);
      if (this.detail) this.detail(url, cell);
      return row;
    }}));
  }}
  get validationMessage() {{
    const min = Number(this.getAttribute('min') || 0);
    if (this.urls.includes({json.dumps(GONE_TABLE)})) return 'table was not found. Remove it from the list.';
    if (this.urls.length && this.urls.length < min) return 'Add at least ' + (WORDS[min] || min) + ' tables.';
    return '';
  }}
  checkValidity() {{ return !this.validationMessage; }}
}});
}})();"""

# The Hub's side of the frame: it starts the page, hands what the page asks of Compute to the test (POST /compute),
# keeps the toasts and the kept form the page sends, and holds its end of the port to hide and show the page.
_HOST = """<!doctype html><iframe src="COMPUTE/frame?hub=HUB"></iframe><script>
window.toasts = [];
window.kept = null;
window.hubPort = null;
addEventListener('message', event => {
  if (event.origin !== 'COMPUTE' || event.data.type !== 'ready') return;
  const channel = new MessageChannel();
  hubPort = channel.port1;
  channel.port1.onmessage = async message => {
    const data = message.data;
    if (data.type === 'state') { kept = data.fields; return; }
    if (data.type !== 'call') return;
    let value = null;
    if (data.method === 'ui.toast') toasts.push(data.args);
    if (data.method === 'compute.request') {
      const [url, options] = data.args;
      const asked = {url, method: (options && options.method) || 'GET', body: (options && options.body) || null};
      const answer = await fetch('/compute', {method: 'POST', body: JSON.stringify(asked)});
      value = {status: answer.status, statusText: answer.statusText,
        headers: {'content-type': answer.headers.get('content-type') || ''}, body: await answer.text()};
    }
    channel.port1.postMessage({v: 1, type: 'reply', id: data.id, ok: true, value});
  };
  event.source.postMessage(INIT, event.origin, [channel.port2]);
});
</script>"""

_FRAME = """<!doctype html><script src="/frame.js"></script><div id="tlc-plugin-root"></div>"""

_SET = """([selector, value]) => {
  const el = document.querySelector(selector);
  if (!el) throw new Error('No element matches ' + selector);
  el.value = value;
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
}"""

# No answer of the plugin's check is on its way (a page without a check has none).
_ANSWERED = "() => !(window.PLUGIN_API && PLUGIN_API.state && PLUGIN_API.state.checking && PLUGIN_API.state.checking())"

_START_BUTTON = """() => {
  const button = document.querySelector('[data-start]'), why = document.querySelector('[data-start-why]');
  return [button.disabled, button.title, why ? why.textContent : ''];
}"""


@dataclass
class PluginPage:
    """A plugin's page, started.

    Attributes:
        frame: The page's frame (a Playwright ``Frame``): query, click and wait in it.
        requests: What the page asked of its Compute Service, in order: ``(method, path, body)``, the path
            relative to the plugin (``/check``, ``/run``, the plugin's own routes) and the body as JSON.
        errors: The uncaught errors of the page's scripts.
        hub: The Hub's side (a Playwright ``Page``), which holds the frame.
    """

    frame: Any
    requests: list[tuple[str, str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    hub: Any = None

    def set(self, selector: str, value: str | list[str], *, answered: bool = False) -> None:
        """Give a field a value as a person would: its ``input`` and ``change`` fire. A table list takes a list.

        Returns at once, to see the page while the plugin's check is asked; with ``answered=True``, once the
        check has answered the form as it now is (when one is asked): the start button waits while it is asked.
        """
        self.frame.evaluate(_SET, [selector, value])
        if answered:
            self.frame.wait_for_function(_ANSWERED)

    def start_button(self) -> tuple[bool, str, str]:
        """The start button as a person sees it: whether it waits, its title, and the line beside it."""
        disabled, title, why = self.frame.evaluate(_START_BUTTON)
        return disabled, title, why

    def checked(self) -> list[Any]:
        """The bodies the page asked the plugin's check about."""
        return [body for _, path, body in self.requests if path == "/check"]

    def started(self) -> list[Any]:
        """The bodies of the jobs the page started."""
        return [body for _, path, body in self.requests if path == "/run"]

    def toasts(self) -> list[tuple[str, str]]:
        """The toasts the page showed: ``(message, kind)``."""
        return [(message, kind) for message, kind in self.hub.evaluate("toasts")]

    def kept(self) -> dict[str, Any] | None:
        """The form a kept page last told the Hub to keep; ``None`` when it told none."""
        fields: dict[str, Any] | None = self.hub.evaluate("kept")
        return fields

    def hide(self) -> None:
        """Hide the page as the Hub hides a kept page while the person is elsewhere.

        Returns once ``document.hidden`` is true in the page and its ``visibilitychange`` listeners ran.
        """
        self._visibility(hidden=True)

    def show(self) -> None:
        """Show the page again after :meth:`hide`, as the Hub does when the person comes back."""
        self._visibility(hidden=False)

    def _visibility(self, *, hidden: bool) -> None:
        self.hub.evaluate(
            "value => hubPort.postMessage({v: 1, type: 'event', name: 'visibility', value})",
            "hidden" if hidden else "visible",
        )
        self.frame.wait_for_function("hidden => document.hidden === hidden", arg=hidden)


@contextmanager
def _browser() -> Generator[Any, None, None]:
    """A Chromium of this call's own; the test is skipped where Playwright is not installed."""
    import pytest

    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch()
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def open_page(
    harness: PluginHarness,
    *,
    browser: Any = None,
    context: dict[str, Any] | None = None,
    capabilities: list[str] | None = None,
    state: dict[str, Any] | None = None,
    run_answer: dict[str, Any] | list[dict[str, Any]] | None = None,
) -> Generator[PluginPage, None, None]:
    """Open the harnessed plugin's page in ``browser``.

    Args:
        harness: The plugin, entered; it serves the fragment and answers the page's requests.
        browser: A Playwright browser to open the page in (``sync_playwright().chromium.launch()``), for
            a suite that shares one; by default the page gets a Chromium of its own.
        context: The launch context a Hub would give, e.g.
            ``{"resourceType": "table", "resourceUrls": [url]}`` for a page opened for a table.
        capabilities: The manifest capabilities the Hub honours, e.g. ``["keep"]``.
        state: A kept page's form as the Hub hands it back (``{field: value}``).
        run_answer: What the service answers a start; by default a queued job. ``{"error": "…"}`` refuses it.
            A list answers the starts in turn, its last answer every start after it.

    Yields:
        The page, once its scripts ran.
    """
    with ExitStack() as stack:
        if browser is None:
            browser = stack.enter_context(_browser())
        queued = {"job_id": "job-1", "status": "queued"}
        answers = run_answer if isinstance(run_answer, list) else [run_answer or queued]
        prefix = f"/api/plugins/{harness.plugin_id}"
        page = browser.new_page()
        opened = PluginPage(frame=None, hub=page)
        page.on("pageerror", lambda error: opened.errors.append(str(error)))

        def compute(route: Any) -> None:
            asked = json.loads(route.request.post_data or "{}")
            target = urlsplit(asked["url"])
            body = json.loads(asked["body"]) if asked["body"] else None
            if not target.path.startswith(prefix + "/"):
                opened.requests.append((asked["method"], target.path, body))
                route.fulfill(status=404, content_type="application/json", body="{}")
                return
            path = target.path[len(prefix) :]
            opened.requests.append((asked["method"], path, body))
            if path == "/run":
                answer = answers[min(len(opened.started()), len(answers)) - 1]
                route.fulfill(status=200, content_type="application/json", body=json.dumps(answer))
                return
            response = harness.call(
                asked["method"],
                path + (f"?{target.query}" if target.query else ""),
                content=asked["body"].encode() if asked["body"] else None,
                headers={"content-type": "application/json"} if asked["body"] else None,
            )
            route.fulfill(
                status=response.status_code,
                content_type=response.headers.get("content-type", "application/json"),
                body=response.content,
            )

        init = {
            "v": 1,
            "type": "init",
            "pluginId": harness.plugin_id,
            "html": harness.get("/ui").text,
            "context": context or {},
            "capabilities": capabilities or [],
            "components": {"tableField": _TABLE_FIELD, "tableList": _TABLE_LIST},
            "config": {"compute_service_url": _COMPUTE},
            **({"state": {"fields": state}} if state is not None else {}),
        }
        # In the host's own script, which a "</script>" in the page would end.
        host = (
            _HOST
            .replace("COMPUTE", _COMPUTE)
            .replace("HUB", _HUB)
            .replace("INIT", json.dumps(init).replace("</", "<\\/"))
        )
        page.route(f"{_HUB}/compute", compute)
        page.route(f"{_HUB}/", lambda route: route.fulfill(content_type="text/html", body=host))
        page.route(
            f"{_COMPUTE}/**",
            lambda route: route.fulfill(
                content_type=(
                    "text/javascript; charset=utf-8"
                    if route.request.url.endswith("frame.js")
                    else "text/html; charset=utf-8"
                ),
                body=frame_runtime_script() if route.request.url.endswith("frame.js") else _FRAME,
            ),
        )
        try:
            page.goto(f"{_HUB}/")
            opened.frame = next(frame for frame in page.frames if frame.url.startswith(_COMPUTE))
            opened.frame.wait_for_function(
                "() => !!window.PLUGIN_API && document.getElementById('tlc-plugin-root').childNodes.length > 0"
            )
            yield opened
        finally:
            page.close()
