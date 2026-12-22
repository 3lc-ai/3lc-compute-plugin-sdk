# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""A page's fields start from the run's request model, in a real browser on the packaged runtime.

Run with ``uv run --with playwright pytest tests/test_frame_request_model_browser.py``.
"""

import json
from collections.abc import Iterator
from typing import Any, ClassVar, Literal

import pytest
from pydantic import Field

from tlc_plugin_sdk.asgi_app import request_schema_block
from tlc_plugin_sdk.request import RunRequest
from tlc_plugin_sdk.shared.frame_runtime import frame_runtime_script

playwright = pytest.importorskip("playwright.sync_api")


class SizeRequest(RunRequest):
    """Make parts."""

    tool: ClassVar[str] = "size"
    mode: Literal["even", "first", "last"] = "first"
    share: int = Field(70, ge=1, le=98)
    seed: int = Field(42, ge=0)
    keep: int | None = Field(None, ge=1)
    shuffle: bool = True
    name: str = Field("parts", max_length=40)
    note: str = Field("", max_length=200)


# The page as a plugin writes it: no defaults nor ranges of its own, but one field that sets its own (seed's value),
# and a script that reads the fields as it runs.
PAGE = """<select name="mode"><option value="even">Even</option><option value="first">First</option>
<option value="last">Last</option></select><input type="range" name="share">
<input type="number" name="seed" value="7"><input type="number" name="keep"><input type="checkbox" name="shuffle">
<input name="name"><textarea name="note"></textarea>
<button name="mode" type="button">Not a field</button>
<script>window.seen = [...document.querySelectorAll('select, input, textarea')].map(el =>
  [el.name, el.type === 'checkbox' ? el.checked : el.value, el.getAttribute('min'), el.getAttribute('max'),
   el.getAttribute('maxlength')]);
window.blocks = document.querySelectorAll('script[type="application/json"]').length;</script>"""

HOST = """<!doctype html><iframe src="https://compute.test/frame?hub=https://hub.test"></iframe><script>
addEventListener('message', event => {
  if (event.origin !== 'https://compute.test' || event.data.type !== 'ready') return;
  const channel = new MessageChannel();
  event.source.postMessage({v: 1, type: 'init', pluginId: 'test', html: HTML, config: {}}, event.origin,
    [channel.port2]);
});
</script>"""

FRAME = """<!doctype html><script src="/frame.js"></script><div id="tlc-plugin-root"></div>"""


@pytest.fixture
def browser() -> Iterator[Any]:
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch()
        yield browser
        browser.close()


def test_a_pages_fields_get_the_models_defaults_and_ranges_where_the_markup_sets_none(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    # The page in the host's own script, which a "</script>" in it would end.
    html = json.dumps(request_schema_block(SizeRequest) + PAGE).replace("</", "<\\/")
    host = HOST.replace("HTML", html)
    page.route("https://hub.test/**", lambda route: route.fulfill(content_type="text/html", body=host))
    page.route(
        "https://compute.test/**",
        lambda route: route.fulfill(
            content_type="text/javascript" if route.request.url.endswith("frame.js") else "text/html",
            body=frame_runtime_script() if route.request.url.endswith("frame.js") else FRAME,
        ),
    )
    page.goto("https://hub.test/")
    frame = next(frame for frame in page.frames if frame.url.startswith("https://compute.test/"))
    frame.wait_for_function("() => !!window.seen")
    assert frame.evaluate("seen") == [
        ["mode", "first", None, None, None],
        ["share", "70", "1", "98", None],
        ["seed", "7", "0", None, None],
        ["keep", "", "1", None, None],
        ["shuffle", True, None, None, None],
        ["name", "parts", None, None, "40"],
        ["note", "", None, None, "200"],
    ]
    assert frame.evaluate("blocks") == 0, "the model is read, not left in the page nor run"
    assert errors == []
    page.close()


class CutRequest(RunRequest):
    """Cut a table."""

    tool: ClassVar[str] = "cut"
    table_url: str = Field(min_length=1)
    share: int = Field(70, ge=1, le=98)
    seed: int = Field(42, ge=0)


CUT_PAGE = """<input id="cut-table" name="table_url"><label for="cut-share">Share</label>
<input type="range" id="cut-share" name="share"><script>window.verdicts = []; window.askings = [];
PLUGIN_API.state.check((verdict, asking) => { verdicts.push(verdict); askings.push(asking); });</script>"""

# A Hub that answers the frame's requests as Compute: the plugin's check (a share over 90 is too much; 93 is refused on
# an item of a list, as pydantic names one; the table no-coco refuses the format coco) and its run.
CUT_HOST = """<!doctype html><iframe src="https://compute.test/frame?hub=https://hub.test"></iframe><script>
window.requests = [];
window.toasts = [];
window.starts = [];
window.runAnswer = {job_id: 'j1', status: 'queued'};
window.checkDelay = 0;
window.checkFails = false;
window.answerCheck = null;
window.kept = null;
addEventListener('message', event => {
  if (event.origin !== 'https://compute.test' || event.data.type !== 'ready') return;
  const channel = new MessageChannel();
  channel.port1.onmessage = message => {
    const data = message.data;
    if (data.type === 'call' && data.method === 'ui.toast') toasts.push(data.args);
    if (data.type === 'start') starts.push([data.action, data.ready, data.reason]);
    if (data.type === 'state') kept = data.fields;
    if (data.type !== 'call' || data.method !== 'compute.request') return;
    const [url, options] = data.args, body = options.body ? JSON.parse(options.body) : null;
    requests.push([url.replace(/^https:\\/\\/compute\\.test/, ''), body]);
    const checking = url.endsWith('/check');
    const answer = !checking ? runAnswer
      : answerCheck ? answerCheck(body)
      : body.table_url === 's3://b/no-coco' && body.format === 'coco'
        ? {ok: false, problems: [{field: 'format', message: 'Not this one'}]}
      : body.share === 93 ? {ok: false, problems: [{field: 'share.1', message: 'Not a number'}]}
      : body.share > 90 ? {ok: false, problems: [{field: 'share', message: 'Too much'}], facts: {why: 'over 90'}}
      : {ok: true, title: 'Cut', facts: {share: body.share}};
    const status = checking && checkFails ? 500 : 200;
    setTimeout(() => channel.port1.postMessage({v: 1, type: 'reply', id: data.id, ok: true, value: {status,
      statusText: 'OK', headers: {'content-type': 'application/json'}, body: JSON.stringify(answer)}}),
      checking ? checkDelay : 0);
  };
  event.source.postMessage({v: 1, type: 'init', pluginId: 'cut', html: HTML, context: CONTEXT,
    components: {tableField: TABLE_FIELD, tableList: TABLE_LIST}, ...KEPT_FORM,
    config: {compute_service_url: 'https://compute.test'}}, event.origin, [channel.port2]);
});
</script>"""


# The Hub's table field, as far as a page's start depends on it: a value, and not valid once its table is gone.
TABLE_FIELD = """customElements.define('tlc-table-field', class extends HTMLElement {
  static formAssociated = true;
  constructor() { super(); this.text = ''; }
  get value() { return this.text; }
  set value(text) { this.text = String(text); }
  checkValidity() { return this.text !== 's3://b/gone'; }
  get validationMessage() { return this.checkValidity() ? '' : 'This table no longer exists. Choose another.'; }
});"""

# The Hub's table list, as far as a page's start depends on it: a list of URLs, too short while under its `min`.
TABLE_LIST = """customElements.define('tlc-table-list', class extends HTMLElement {
  static formAssociated = true;
  constructor() { super(); this.urls = []; }
  get value() { return this.urls.slice(); }
  set value(list) { this.urls = Array.isArray(list) ? list.map(String) : []; }
  checkValidity() { return !this.urls.length || this.urls.length >= Number(this.getAttribute('min') || 0); }
  get validationMessage() { return this.checkValidity() ? '' : 'Add at least two tables.'; }
});"""


def _cut_frame(
    page: Any,
    fragment: str,
    context: dict[str, Any] | None = None,
    model: type[RunRequest] = CutRequest,
    kept: dict[str, Any] | None = None,
) -> Any:
    """A plugin's page (Cut's, by default) in the packaged runtime, under a Hub that answers as Compute; a kept page,
    given its form back, with ``kept``."""
    html = json.dumps(request_schema_block(model) + fragment).replace("</", "<\\/")
    form = {"capabilities": ["keep"], "state": {"fields": kept}} if kept is not None else {}
    host = (
        CUT_HOST
        .replace("KEPT_FORM", json.dumps(form))
        .replace("HTML", html)
        .replace("CONTEXT", json.dumps(context or {}))
        .replace("TABLE_FIELD", json.dumps(TABLE_FIELD))
        .replace("TABLE_LIST", json.dumps(TABLE_LIST))
    )
    page.route("https://hub.test/**", lambda route: route.fulfill(content_type="text/html", body=host))
    page.route(
        "https://compute.test/**",
        lambda route: route.fulfill(
            content_type="text/javascript; charset=utf-8" if route.request.url.endswith("frame.js") else "text/html",
            body=frame_runtime_script() if route.request.url.endswith("frame.js") else FRAME,
        ),
    )
    page.goto("https://hub.test/")
    return next(frame for frame in page.frames if frame.url.startswith("https://compute.test/"))


START_PAGE = """<label for="cut-table">Source</label><tlc-table-field id="cut-table" name="table_url"></tlc-table-field>
<label for="cut-share">Share</label><input type="range" id="cut-share" name="share">
<input type="number" id="cut-seed" name="seed">
<button type="button" id="cut-go" data-start>✂ Cut Table</button><div id="cut-why" data-start-why></div>
<script>window.loaded = true;</script>"""

# The start button as a person sees it: whether it waits, its title and the line under it.
BUTTON = """() => { const b = document.getElementById('cut-go');
  return [b.disabled, b.title, document.getElementById('cut-why').textContent]; }"""
SET = """([id, value]) => { const el = document.getElementById(id); el.value = value;
  el.dispatchEvent(new Event('input', {bubbles: true})); }"""


def _hub_heard(page: Any, frame: Any) -> None:
    """The Hub has heard what the start button shows: its text, whether it can be pressed and the line under it."""
    disabled, _, why = frame.evaluate(BUTTON)
    shown = ["Cut Table", not disabled, why]
    page.wait_for_function("shown => JSON.stringify(starts.at(-1)) === JSON.stringify(shown)", arg=shown)


def test_the_start_button_waits_for_the_form_and_starts_the_job(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, START_PAGE)
    frame.wait_for_function("() => window.loaded && document.getElementById('cut-go').disabled")
    needs = "Choose a table to enable Cut Table."
    assert frame.evaluate(BUTTON) == [True, needs, needs]
    _hub_heard(page, frame)
    assert page.evaluate("requests") == [], "nothing asked while the table is missing"

    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    assert frame.evaluate(BUTTON) == [True, "", ""], "it waits while the check is asked, without a word at first"
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    page.wait_for_function("() => requests.length === 1")
    assert page.evaluate("requests") == [["/api/plugins/cut/check", {"table_url": "s3://b/t", "share": 70, "seed": 42}]]

    frame.evaluate(SET, ["cut-share", "95"])
    frame.wait_for_function("() => document.getElementById('cut-go').title === 'Share: Too much'")
    assert frame.evaluate(BUTTON) == [True, "Share: Too much", "Share: Too much"]
    _hub_heard(page, frame)

    frame.evaluate(SET, ["cut-table", "s3://b/gone"])
    gone = "This table no longer exists. Choose another."
    assert frame.evaluate(BUTTON) == [True, gone, gone], "the field's own sentence"
    _hub_heard(page, frame)

    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.evaluate(SET, ["cut-share", "80"])
    frame.evaluate(SET, ["cut-seed", ""])
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    _hub_heard(page, frame)
    said = page.evaluate("starts.length")
    frame.evaluate(SET, ["cut-seed", ""])
    page.wait_for_timeout(100)
    assert page.evaluate("starts.length") == said, "an event that leaves the form as it was asked asks nothing"
    frame.evaluate(SET, ["cut-share", "81"])
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    page.wait_for_timeout(100)
    assert page.evaluate("starts.slice(-2)") == [["Cut Table", False, ""], ["Cut Table", True, ""]]
    assert page.evaluate("starts.length") == said + 2, "waiting while asked, then ready: said only when it changes"
    frame.click("#cut-go")
    page.wait_for_function("() => requests.at(-1)[0].endsWith('/run')")
    assert page.evaluate("requests.at(-1)") == [
        "/api/plugins/cut/run",
        {"table_url": "s3://b/t", "share": 81, "title": "Cut"},
    ], "the form is the body, named by the check's title; an empty number is left to the model's default"
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    assert page.evaluate("toasts") == []

    page.evaluate("runAnswer = {error: 'No room'}")
    frame.click("#cut-go")
    page.wait_for_function("() => toasts.length === 1")
    assert page.evaluate("toasts") == [["No room", "error"]]
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    assert errors == []
    page.close()


def test_a_click_on_the_start_straight_after_an_edit_starts_the_job(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, START_PAGE)
    frame.wait_for_function("() => window.loaded")
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.fill("#cut-seed", "5")
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    asked = page.evaluate("requests.length")
    frame.click("#cut-go")
    page.wait_for_function("() => requests.at(-1)[0].endsWith('/run')")
    assert page.evaluate("asked => requests.slice(asked)", asked) == [
        ["/api/plugins/cut/run", {"table_url": "s3://b/t", "share": 70, "seed": 5, "title": "Cut"}]
    ], "the change the seed fires as the click takes its focus asks nothing and holds no start"
    assert errors == []
    page.close()


def test_a_job_the_form_names_keeps_its_name(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    named = START_PAGE.replace('<input type="number"', '<input name="title" value="Mine" hidden><input type="number"')
    frame = _cut_frame(page, named)
    frame.wait_for_function("() => window.loaded")
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    frame.click("#cut-go")
    page.wait_for_function("() => requests.at(-1)[0].endsWith('/run')")
    assert page.evaluate("requests.at(-1)[1]")["title"] == "Mine", "the form's own title, not the check's"
    assert errors == []
    page.close()


def test_the_start_line_leads_the_browsers_own_sentence_and_a_list_items_problem_with_the_fields_label(
    browser: Any,
) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    labelled = START_PAGE.replace('<input type="number"', '<label for="cut-seed">Seed</label><input type="number"')
    frame = _cut_frame(page, labelled)
    frame.wait_for_function("() => window.loaded")
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.evaluate(SET, ["cut-seed", "-1"])
    own = frame.evaluate("() => document.getElementById('cut-seed').validationMessage")
    assert own, "the model's ge=0 is the field's min"
    assert frame.evaluate(BUTTON) == [True, "Seed: " + own, "Seed: " + own]

    frame.evaluate("() => document.getElementById('cut-seed').setCustomValidity('Give a seed of 0 or more.')")
    frame.evaluate(SET, ["cut-seed", "-1"])
    said = "Give a seed of 0 or more."
    assert frame.evaluate(BUTTON) == [True, said, said], "a sentence the page set itself is said as it is"

    frame.evaluate("() => document.getElementById('cut-seed').setCustomValidity('')")
    frame.evaluate(SET, ["cut-seed", "1"])
    frame.evaluate(SET, ["cut-share", "93"])
    frame.wait_for_function("() => document.getElementById('cut-go').title.startsWith('Share')")
    assert frame.evaluate(BUTTON)[1] == "Share: Not a number", "a problem on one item of a list field"
    assert errors == []
    page.close()


# A page that draws what the check found, in lines that keep their room: one held until the check accepts, one until
# any answer (as a page that draws a refusal's facts too).
ROOM_PAGE = START_PAGE.replace(
    "<script>window.loaded = true;</script>",
    """<div id="cut-found" data-check-room></div><div id="cut-refused" data-check-room="answer"></div>
<script>window.loaded = true;
PLUGIN_API.state.check(verdict => {
  const found = verdict && verdict.ok ? verdict.facts : {};
  document.getElementById('cut-found').innerHTML = found.share ? '<p>Share ' + found.share + '</p><p>of 100</p>' : '';
  const why = verdict && verdict.ok === false ? verdict.facts.why : '';
  document.getElementById('cut-refused').innerHTML = why ? '<p>' + why + '</p><p>by the check</p>' : '';
});</script>""",
)
HEIGHTS = "() => ['cut-found', 'cut-refused'].map(id => document.getElementById(id).getBoundingClientRect().height)"


def test_the_start_waits_while_the_check_is_asked_and_the_page_holds_still(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, ROOM_PAGE)
    frame.wait_for_function("() => window.loaded")
    line = frame.evaluate(HEIGHTS)[0]
    assert line > 0, "an empty line keeps one line's room"
    assert frame.evaluate("() => document.getElementById('cut-why').getBoundingClientRect().height") == line

    page.evaluate("checkDelay = 800")
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    assert frame.evaluate(BUTTON) == [True, "", ""], "a quick answer never says it is checking"
    frame.wait_for_function("() => document.getElementById('cut-why').textContent === 'Checking…'")
    assert frame.evaluate(BUTTON) == [True, "Checking…", "Checking…"]
    _hub_heard(page, frame)
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    assert frame.evaluate(BUTTON) == [False, "", ""]
    found = frame.evaluate(HEIGHTS)[0]
    assert found > line, "the check's facts are drawn"

    frame.evaluate(SET, ["cut-share", "95"])
    assert frame.evaluate("() => document.getElementById('cut-found').textContent") == "", "nothing stale is drawn"
    assert frame.evaluate(HEIGHTS)[0] == found, "the drawing keeps its height while the check is asked"
    frame.wait_for_function("() => document.getElementById('cut-go').title === 'Share: Too much'")
    assert frame.evaluate(HEIGHTS)[0] == found, "and while it refuses"
    refused = frame.evaluate(HEIGHTS)[1]
    assert refused > line, "the refusal's facts are drawn"

    frame.evaluate(SET, ["cut-share", "96"])
    assert frame.evaluate(HEIGHTS)[1] == refused, "a drawing of a refusal holds while it is asked again"
    frame.evaluate(SET, ["cut-share", "80"])
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    assert frame.evaluate(HEIGHTS) == [found, line], "released on the answer: what was drawn shows"

    frame.evaluate(SET, ["cut-table", ""])
    assert frame.evaluate(HEIGHTS) == [line, line], "nothing is asked: released"

    page.evaluate("checkDelay = 0; checkFails = true")
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    page.wait_for_function("() => requests.filter(r => r[0].endsWith('/check')).length >= 4")
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    assert frame.evaluate(BUTTON) == [False, "", ""], "a check that fails to answer never holds the start"
    assert frame.evaluate(HEIGHTS) == [line, line]
    assert errors == []
    page.close()


class SaveRequest(RunRequest):
    """Save a table."""

    tool: ClassVar[str] = "save"
    table_url: str = Field(min_length=1)
    output_path: str = Field("", json_schema_extra={"start_only": True})


SAVE_PAGE = """<label for="cut-table">Source</label><tlc-table-field id="cut-table" name="table_url"></tlc-table-field>
<label for="save-output">Output</label><input id="save-output" name="output_path" required>
<button type="button" id="cut-go" data-start>Save</button><div id="cut-why" data-start-why></div>
<script>window.loaded = true;</script>"""


def test_the_check_is_asked_while_only_a_field_it_doesnt_need_is_empty(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, SAVE_PAGE, model=SaveRequest)
    frame.wait_for_function("() => window.loaded")
    assert page.evaluate("requests") == [], "the table the check needs is empty: nothing asked"

    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    page.wait_for_function("() => requests.length === 1")
    assert page.evaluate("requests") == [["/api/plugins/cut/check", {"table_url": "s3://b/t", "output_path": ""}]]
    frame.wait_for_function("() => !PLUGIN_API.state.checking()")
    needs = "Fill in Output to enable Save."
    assert frame.evaluate(BUTTON) == [True, needs, needs], "the start still waits for it, in the runtime's words"
    assert errors == []
    page.close()


class ShipRequest(RunRequest):
    """Ship a table in a format."""

    tool: ClassVar[str] = "ship"
    table_url: str = Field(min_length=1)
    format: Literal["csv", "coco"] = "csv"
    columns: str = Field("", json_schema_extra={"when": {"format": ["csv"]}, "required_in_mode": True})
    limit: int | None = Field(None, ge=5, json_schema_extra={"when": {"format": ["csv"]}})


SHIP_PAGE = """<form data-mode-field="format">
<label for="cut-table">Source</label><tlc-table-field id="cut-table" name="table_url"></tlc-table-field>
<label for="ship-format">Format</label>
<select id="ship-format" name="format"><option value="csv">CSV</option><option value="coco">COCO</option></select>
<div id="ship-csv" class="form-group" style="display: flex" data-modes="csv">
  <label for="ship-columns">Columns</label><input id="ship-columns" name="columns">
  <label for="ship-limit">Limit</label><input type="number" id="ship-limit" name="limit">
</div>
<p id="ship-coco" data-modes="coco">COCO writes one file.</p>
<button type="button" id="cut-go" data-start>Ship</button><div id="cut-why" data-start-why></div>
</form><script>window.loaded = true;</script>"""

SHOWN = "() => ['ship-csv', 'ship-coco'].filter(id => document.getElementById(id).offsetParent !== null)"


def test_a_field_of_another_mode_is_hidden_and_neither_sent_nor_waited_for(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, SHIP_PAGE, model=ShipRequest)
    frame.wait_for_function("() => window.loaded")
    assert frame.evaluate(SHOWN) == ["ship-csv"], "the model's default mode, whatever display the page gives it"

    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    needs = "Fill in Columns to enable Ship."
    frame.wait_for_function("needs => document.getElementById('cut-why').textContent === needs", arg=needs)
    assert page.evaluate("requests") == [], "required in its mode: the check waits for it as for any required field"

    frame.evaluate(SET, ["ship-limit", "2"])
    frame.evaluate(SET, ["ship-columns", "a"])
    page.wait_for_function("() => requests.length === 1")
    assert page.evaluate("requests[0][1]") == {"table_url": "s3://b/t", "format": "csv", "columns": "a", "limit": 2}
    frame.wait_for_function("() => !PLUGIN_API.state.checking()")
    assert frame.evaluate(BUTTON)[0] is True, "a field of the mode in use is not valid"

    frame.select_option("#ship-format", "coco")
    assert frame.evaluate(SHOWN) == ["ship-coco"]
    page.wait_for_function("() => requests.length === 2")
    assert page.evaluate("requests[1][1]") == {"table_url": "s3://b/t", "format": "coco"}
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    assert frame.evaluate(BUTTON) == [False, "", ""], "a hidden field neither waits nor blocks"
    frame.click("#cut-go")
    page.wait_for_function("() => requests.at(-1)[0].endsWith('/run')")
    assert page.evaluate("requests.at(-1)[1]") == {"table_url": "s3://b/t", "format": "coco", "title": "Cut"}

    frame.select_option("#ship-format", "csv")
    assert frame.evaluate(SHOWN) == ["ship-csv"]
    assert frame.evaluate("document.getElementById('ship-columns').value") == "a", "what was typed is still there"
    assert errors == []
    page.close()


class FormatRequest(RunRequest):
    """Ship a table in a format."""

    tool: ClassVar[str] = "ship"
    table_url: str = Field(min_length=1)
    format: Literal["csv", "coco"]


RADIO_PAGE = """<label for="cut-table">Source</label><tlc-table-field id="cut-table" name="table_url"></tlc-table-field>
<fieldset id="ship-formats"><legend>Format</legend>
<label><input type="radio" name="format" value="csv"> CSV</label>
<label><input type="radio" name="format" value="coco"> COCO</label></fieldset>
<button type="button" id="cut-go" data-start>Ship</button><div id="cut-why" data-start-why></div>
<script>window.loaded = true;</script>"""


def test_a_group_of_choices_is_asked_for_and_named_by_its_legend(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, RADIO_PAGE, model=FormatRequest)
    frame.wait_for_function("() => window.loaded")
    frame.evaluate(SET, ["cut-table", "s3://b/no-coco"])
    why = "why => document.getElementById('cut-why').textContent === why"
    frame.wait_for_function(why, arg="Choose Format to enable Ship.")
    frame.evaluate(
        "() => { document.getElementById('ship-formats').setAttribute('data-needs', 'Choose a format');"
        " document.getElementById('cut-table').dispatchEvent(new Event('input', {bubbles: true})); }"
    )
    frame.wait_for_function(why, arg="Choose a format to enable Ship.")
    frame.check('input[value="coco"]')
    frame.wait_for_function(why, arg="Format: Not this one")
    frame.check('input[value="csv"]')
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    assert page.evaluate("requests.at(-1)[1]") == {"table_url": "s3://b/no-coco", "format": "csv"}
    assert errors == []
    page.close()


class AgreeRequest(RunRequest):
    """Use a table under its terms."""

    tool: ClassVar[str] = "agree"
    table_url: str = Field(min_length=1)
    kinds: list[str]
    agree: bool = False


# A box the person must tick, in the <label> around it, after a list drawn as boxes of one name.
AGREE_PAGE = """<label for="cut-table">Source</label><tlc-table-field id="cut-table" name="table_url"></tlc-table-field>
<label><input type="checkbox" name="kinds" value="a"> Kind A</label>
<label><input type="checkbox" name="kinds" value="b"> Kind B</label>
<label><input type="checkbox" id="agree" name="agree" required> I agree to the
  terms</label>
<button type="button" id="cut-go" data-start>Agree</button><div id="cut-why" data-start-why></div>
<script>window.loaded = true;</script>"""


def test_an_unticked_required_box_is_asked_for_to_start_and_the_check_runs_without_it(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, AGREE_PAGE, model=AgreeRequest)
    frame.wait_for_function("() => window.loaded")
    why = "why => document.getElementById('cut-why').textContent === why"
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.wait_for_function(why, arg="Fill in kinds to enable Agree.")
    assert page.evaluate("requests") == [], "a list of boxes is still a field to fill in, not a box to tick"

    frame.check('input[value="a"]')
    needs = "Tick I agree to the terms to enable Agree."
    frame.wait_for_function(why, arg=needs)
    page.wait_for_function("() => requests.length === 1")
    asked = {"table_url": "s3://b/t", "kinds": ["a"], "agree": False}
    assert page.evaluate("requests") == [["/api/plugins/cut/check", asked]], "the check runs with the box unticked"
    frame.wait_for_function("() => !PLUGIN_API.state.checking()")
    assert frame.evaluate(BUTTON) == [True, needs, needs], "the box's label, never the browser's sentence"

    frame.evaluate(
        "() => { document.getElementById('agree').setAttribute('data-needs', 'Confirm the terms');"
        " document.getElementById('cut-table').dispatchEvent(new Event('input', {bubbles: true})); }"
    )
    frame.wait_for_function(why, arg="Confirm the terms to enable Agree.")
    frame.check("#agree")
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    frame.click("#cut-go")
    page.wait_for_function("() => requests.at(-1)[0].endsWith('/run')")
    assert page.evaluate("requests.at(-1)[1]") == {**asked, "agree": True, "title": "Cut"}
    assert errors == []
    page.close()


def test_a_page_opened_for_a_table_starts_with_it(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    seen = START_PAGE.replace("window.loaded = true;", "window.first = document.getElementById('cut-table').value;")
    frame = _cut_frame(page, seen, {"resourceType": "table", "resourceUrls": ["s3://b/launched"]})
    frame.wait_for_function("() => window.first !== undefined")
    assert frame.evaluate("first") == "s3://b/launched", "there before the page's scripts run"
    page.wait_for_function("() => requests.length === 1")
    assert page.evaluate("requests[0][1].table_url") == "s3://b/launched"
    assert frame.evaluate(BUTTON) == [False, "", ""]
    assert errors == []
    page.close()


def test_a_page_sets_a_field_as_a_person_does_and_counts_in_words(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    notes = START_PAGE.replace("<script>", '<textarea id="cut-notes" name="notes"></textarea><script>')
    frame = _cut_frame(page, notes)
    frame.wait_for_function("() => window.loaded")
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    page.wait_for_function("() => requests.length === 1")

    assert frame.evaluate("PLUGIN_API.state.set('share', 80)") is True
    assert frame.evaluate("PLUGIN_API.state.set('share', 80)") is False, "the same value: unchanged"
    assert frame.evaluate("PLUGIN_API.state.set('notes', ['a', 'b'])") is True
    assert frame.evaluate("PLUGIN_API.state.set('nope', 1)") is False
    page.wait_for_function("() => requests.length === 2")
    assert page.evaluate("requests[1][1]") == {"table_url": "s3://b/t", "share": 80, "seed": 42, "notes": "a\nb"}

    counted = "[0, 1, 1204].map(n => PLUGIN_API.words.count(n, 'row'))"
    counted += ".concat(PLUGIN_API.words.count(2, 'box', 'boxes'))"
    assert frame.evaluate(counted) == ["0 rows", "1 row", "1,204 rows", "2 boxes"]
    assert errors == []
    page.close()


def test_the_page_asks_the_plugins_check_as_it_is_edited_and_starts_its_job(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, CUT_PAGE)
    frame.wait_for_function("() => verdicts.length === 1")
    assert frame.evaluate("verdicts") == [None]
    assert page.evaluate("requests") == [], "the table the model requires is empty: nothing asked"

    frame.fill("#cut-table", "s3://b/t")
    frame.wait_for_function("() => verdicts.at(-1) !== null")
    assert page.evaluate("requests") == [["/api/plugins/cut/check", {"table_url": "s3://b/t", "share": 70}]]
    assert frame.evaluate("verdicts.at(-1)") == {"ok": True, "title": "Cut", "facts": {"share": 70}}
    assert frame.evaluate("askings.at(-2)") is True, "the listener heard that the check was asked"
    assert frame.evaluate("askings.at(-1)") is False

    frame.evaluate(
        "() => { const share = document.getElementById('cut-share'); share.value = 95;"
        " share.dispatchEvent(new Event('input', {bubbles: true})); }"
    )
    frame.wait_for_function("() => verdicts.at(-1) !== null && verdicts.at(-1).ok === false")
    assert frame.evaluate("verdicts.at(-1).text") == "Share: Too much"

    started = "() => PLUGIN_API.state.start().then(answer => answer.job_id, error => 'refused: ' + error.message)"
    assert frame.evaluate(started) == "j1"
    assert page.evaluate("requests.at(-1)") == ["/api/plugins/cut/run", {"table_url": "s3://b/t", "share": 95}]
    page.evaluate("runAnswer = {error: 'No room'}")
    assert frame.evaluate(started) == "refused: No room"
    assert errors == []
    page.close()


class JoinRequest(RunRequest):
    """Join tables onto a reference table."""

    tool: ClassVar[str] = "join"
    reference_url: str = Field(min_length=1)
    table_urls: list[str] = Field(min_length=2)


JOIN_PAGE = """<label for="join-ref">Reference</label>
<tlc-table-field id="join-ref" name="reference_url"></tlc-table-field>
<label for="join-tables">Tables</label><tlc-table-list id="join-tables" name="table_urls"></tlc-table-list>
<button type="button" id="cut-go" data-start>⊕ Join</button><div id="cut-why" data-start-why></div>
<script>const list = document.getElementById('join-tables');
window.first = [document.getElementById('join-ref').value, list.value, list.getAttribute('min')];</script>"""


def test_a_table_list_is_one_list_with_its_min_from_the_model_and_asks_for_tables(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, JOIN_PAGE, model=JoinRequest)
    frame.wait_for_function("() => window.first !== undefined")
    assert frame.evaluate("first") == ["", [], "2"], "the model's minItems is the list's min"
    frame.evaluate(SET, ["join-ref", "s3://b/ref"])
    needs = "Add two or more tables to enable Join."
    assert frame.evaluate(BUTTON) == [True, needs, needs]

    frame.evaluate(SET, ["join-tables", ["s3://b/a"]])
    assert frame.evaluate(BUTTON) == [True, "Add at least two tables.", "Add at least two tables."], "the list's own"

    frame.evaluate(SET, ["join-tables", ["s3://b/a", "s3://b/b"]])
    page.wait_for_function("() => requests.length === 1")
    assert page.evaluate("requests[0]") == [
        "/api/plugins/cut/check",
        {"reference_url": "s3://b/ref", "table_urls": ["s3://b/a", "s3://b/b"]},
    ]
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    frame.click("#cut-go")
    page.wait_for_function("() => requests.at(-1)[0].endsWith('/run')")
    assert page.evaluate("requests.at(-1)[1]") == {
        "reference_url": "s3://b/ref",
        "table_urls": ["s3://b/a", "s3://b/b"],
        "title": "Cut",
    }
    assert errors == []
    page.close()


def test_launched_tables_fill_the_table_fields_then_the_first_table_list(browser: Any) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    launched = {"resourceType": "table", "resourceUrls": ["s3://b/ref", "s3://b/a", "s3://b/b"]}
    frame = _cut_frame(page, JOIN_PAGE, launched, model=JoinRequest)
    frame.wait_for_function("() => window.first !== undefined")
    assert frame.evaluate("first") == ["s3://b/ref", ["s3://b/a", "s3://b/b"], "2"], (
        "there before the page's scripts run"
    )
    page.wait_for_function("() => requests.length === 1")
    assert page.evaluate("requests[0][1]") == {"reference_url": "s3://b/ref", "table_urls": ["s3://b/a", "s3://b/b"]}
    assert errors == []
    page.close()


class PickRequest(RunRequest):
    """Write some columns of a table."""

    tool: ClassVar[str] = "pick"
    table_url: str = Field(min_length=1)
    columns: list[str] = Field(default_factory=list)
    note: str = ""


PICK_PAGE = """<label for="cut-table">Table</label><tlc-table-field id="cut-table" name="table_url"></tlc-table-field>
<label for="pick-columns">Columns</label>
<textarea hidden id="pick-columns" name="columns" data-check-list="table columns" data-check-list-for="table_url"
  data-check-list-item="column" placeholder="Choose a table to list its columns."></textarea>
<label for="pick-note">Note</label><input id="pick-note" name="note">
<button type="button" id="cut-go" data-start>Pick</button><div id="cut-why" data-start-why></div>
<script>window.loaded = true;</script>"""

# The plugin's check: the columns of the table asked about, in its page data; a table it lists none for answers
# without them.
PICK_CHECK = """window.columnsOf = {
  's3://b/t': [{name: 'image', kind: 'image'}, {name: 'label', kind: 'number'},
               {name: 'emb', kind: 'embedding', ticked: false}],
  's3://b/u': ['a', 'b'],
  's3://b/empty': [],
};
window.answerCheck = body => ({ok: true, title: 'Pick', facts: {},
  page: columnsOf[body.table_url] ? {'table columns': columnsOf[body.table_url]} : {}});
void 0;"""

# The list as a person sees it: its rows (name, kind, ticked), the count, the note, the two buttons' reasons, the field.
LIST = """() => {
  const drawing = document.querySelector('.tlc-check-list');
  const rows = [...drawing.querySelectorAll('.tlc-check-list-item')].filter(row => row.offsetParent);
  return {
    rows: rows.map(row => [row.querySelector('.tlc-check-list-name').textContent,
      (row.querySelector('.tlc-check-list-kind') || {}).textContent || '', row.querySelector('input').checked]),
    count: drawing.querySelector('.tlc-check-list-count').textContent,
    note: drawing.querySelector('.tlc-check-list-note').offsetParent
      ? drawing.querySelector('.tlc-check-list-note').textContent : '',
    buttons: [...drawing.querySelectorAll('button')].map(button => [button.textContent, button.title]),
    shown: !!drawing.offsetParent,
    value: document.getElementById('pick-columns').value,
  };
}"""
LISTED = "n => document.querySelectorAll('.tlc-check-list-item').length === n && !PLUGIN_API.state.checking()"
TICK = "name => document.querySelector(`.tlc-check-list-item input[value='${name}']`).click()"
CLICK = "text => [...document.querySelectorAll('.tlc-check-list button')].find(b => b.textContent === text).click()"


def _pick(browser: Any, kept: dict[str, Any] | None = None) -> tuple[Any, Any, list[str]]:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, PICK_PAGE, model=PickRequest, kept=kept)
    page.evaluate(PICK_CHECK)
    frame.wait_for_function("() => window.loaded")
    return page, frame, errors


def _checked(page: Any) -> list[Any]:
    return [body for url, body in page.evaluate("requests") if url.endswith("/check")]


def test_a_list_the_check_finds_is_ticked_on_the_page(browser: Any) -> None:
    page, frame, errors = _pick(browser)
    assert frame.evaluate(LIST)["note"] == "Choose a table to list its columns.", "the placeholder, before a table"
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.wait_for_function(LISTED, arg=3)
    shown = frame.evaluate(LIST)
    assert shown["rows"] == [["image", "image", True], ["label", "number", True], ["emb", "embedding", False]], (
        "each item's kind beside it, and those the check says start unticked unticked"
    )
    assert (shown["count"], shown["value"]) == ("2 / 3 columns selected", "image\nlabel")
    assert shown["buttons"] == [["Select all", ""], ["Deselect all", ""]]
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    assert _checked(page)[-1] == {"table_url": "s3://b/t", "columns": "image\nlabel", "note": ""}, (
        "the defaults are asked about"
    )

    frame.evaluate(CLICK, "Deselect all")
    needs = "Tick at least one column to enable Pick."
    frame.wait_for_function("why => document.getElementById('cut-go').title === why", arg=needs)
    assert frame.evaluate(BUTTON) == [True, needs, needs]
    assert frame.evaluate(LIST)["buttons"] == [
        ["Select all", ""],
        ["Deselect all", "Nothing to deselect: no column is ticked."],
    ]
    frame.evaluate(CLICK, "Select all")
    assert frame.evaluate(LIST)["buttons"] == [
        ["Select all", "Nothing to select: every column is already ticked."],
        ["Deselect all", ""],
    ]
    frame.evaluate(TICK, "image")
    shown = frame.evaluate(LIST)
    assert (shown["count"], shown["value"]) == ("2 / 3 columns selected", "label\nemb")
    frame.wait_for_function("() => !document.getElementById('cut-go').disabled")
    frame.click("#cut-go")
    page.wait_for_function("() => requests.at(-1)[0].endsWith('/run')")
    assert page.evaluate("requests.at(-1)[1]") == {
        "table_url": "s3://b/t",
        "columns": "label\nemb",
        "note": "",
        "title": "Pick",
    }
    assert errors == []
    page.close()


def test_the_ticks_belong_to_the_lists_source(browser: Any) -> None:
    page, frame, errors = _pick(browser)
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.wait_for_function(LISTED, arg=3)
    frame.evaluate(TICK, "label")
    frame.evaluate(TICK, "emb")
    frame.evaluate(SET, ["pick-note", "kept"])
    frame.wait_for_function("() => !PLUGIN_API.state.checking()")
    assert frame.evaluate(LIST)["value"] == "image\nemb", "an edit elsewhere keeps the ticks"

    page.evaluate("columnsOf['s3://b/t'] = columnsOf['s3://b/t'].slice(0, 2)")
    frame.evaluate(SET, ["pick-note", "again"])
    frame.wait_for_function(LISTED, arg=2)
    assert frame.evaluate(LIST)["value"] == "image", "a tick the list no longer has goes"

    frame.evaluate(SET, ["cut-table", "s3://b/u"])
    assert frame.evaluate(LIST)["value"] == "", "another source's ticks go at once"
    frame.wait_for_function(LISTED, arg=2)
    assert frame.evaluate(LIST)["rows"] == [["a", "", True], ["b", "", True]]
    assert [body["columns"] for body in _checked(page)][-2:] == ["", "a\nb"], "never asked with the other's ticks"
    frame.evaluate(TICK, "a")
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.wait_for_function(LISTED, arg=2)
    frame.evaluate(SET, ["cut-table", "s3://b/u"])
    frame.wait_for_function(LISTED, arg=2)
    assert frame.evaluate(LIST)["value"] == "a\nb", "a source chosen again starts over"
    assert errors == []
    page.close()


def test_a_kept_page_comes_back_with_its_ticks(browser: Any) -> None:
    page, frame, errors = _pick(browser)
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.wait_for_function(LISTED, arg=3)
    page.close()

    kept = {"table_url": "s3://b/t", "columns": "emb", "note": "", "pick-columns-for": json.dumps(["s3://b/t"])}
    page, frame, errors = _pick(browser, kept=kept)
    frame.wait_for_function(LISTED, arg=3)
    assert frame.evaluate(LIST)["rows"] == [
        ["image", "image", False],
        ["label", "number", False],
        ["emb", "embedding", True],
    ]
    frame.evaluate(SET, ["pick-note", "kept"])
    page.wait_for_function("() => kept && kept.note === 'kept'")
    assert page.evaluate("kept")["pick-columns-for"] == json.dumps(["s3://b/t"]), "the source is kept with the ticks"
    assert "pick-columns-for" not in _checked(page)[-1], "and never sent"
    assert errors == []
    page.close()


def test_the_list_says_what_it_waits_for_and_holds_still(browser: Any) -> None:
    page, frame, errors = _pick(browser)
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.wait_for_function(LISTED, arg=3)
    height = frame.evaluate("() => document.querySelector('.tlc-check-list').offsetHeight")
    page.evaluate("checkDelay = 400")
    frame.evaluate(SET, ["cut-table", "s3://b/u"])
    shown = frame.evaluate(LIST)
    assert (shown["rows"], shown["note"]) == ([], "Loading columns…")
    assert frame.evaluate("() => document.querySelector('.tlc-check-list').offsetHeight") == height, (
        "the list's room, while the other's is listed"
    )
    frame.wait_for_function(LISTED, arg=2)
    page.evaluate("checkDelay = 0")

    frame.evaluate(SET, ["cut-table", "s3://b/none"])
    frame.wait_for_function("() => !PLUGIN_API.state.checking()")
    assert not frame.evaluate(LIST)["shown"], "nothing listed takes no room"
    page.evaluate("checkDelay = 400")
    frame.evaluate(SET, ["pick-note", "elsewhere"])
    assert frame.evaluate(LIST)["note"] == "", "an edit elsewhere of a source that listed nothing says nothing"
    assert frame.evaluate("() => PLUGIN_API.state.checking()")
    page.evaluate("checkDelay = 0")

    frame.evaluate(SET, ["cut-table", "s3://b/empty"])
    frame.wait_for_function("() => document.querySelector('.tlc-check-list-note').textContent === 'No columns found.'")
    frame.evaluate(SET, ["cut-table", ""])
    frame.wait_for_function(
        "() => document.querySelector('.tlc-check-list-note').textContent === 'Choose a table to list its columns.'"
    )
    assert errors == []
    page.close()


class PickInRequest(RunRequest):
    """Write a table in a format: some of its columns for csv."""

    tool: ClassVar[str] = "pick_in"
    table_url: str = Field(min_length=1)
    format: Literal["csv", "yolo"] = "yolo"
    columns: list[str] = Field(default_factory=list, json_schema_extra={"when": {"format": ["csv"]}})


PICK_IN_PAGE = """<div data-mode-field="format">
<label for="cut-table">Table</label><tlc-table-field id="cut-table" name="table_url"></tlc-table-field>
<select id="pick-format" name="format"><option value="csv">CSV</option><option value="yolo">YOLO</option></select>
<div data-modes="csv"><label for="pick-columns">Columns</label>
<textarea hidden id="pick-columns" name="columns" data-check-list="table columns" data-check-list-for="table_url"
  data-check-list-item="column"></textarea></div></div>
<button type="button" id="cut-go" data-start>Pick</button><div id="cut-why" data-start-why></div>
<script>window.loaded = true;</script>"""


def test_a_list_says_it_is_listed_in_its_mode(browser: Any) -> None:
    """An answer for another mode, which lists nothing, is no answer about the list: in its mode it is listed."""
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    frame = _cut_frame(page, PICK_IN_PAGE, model=PickInRequest)
    page.evaluate(
        PICK_CHECK.replace("columnsOf[body.table_url] ?", "body.format === 'csv' && columnsOf[body.table_url] ?")
    )
    frame.wait_for_function("() => window.loaded")
    frame.evaluate(SET, ["cut-table", "s3://b/t"])
    frame.wait_for_function("() => !PLUGIN_API.state.checking() && !document.getElementById('cut-go').disabled")
    page.evaluate("checkDelay = 400")
    frame.select_option("#pick-format", "csv")
    assert frame.evaluate(LIST)["note"] == "Loading columns…"
    frame.wait_for_function(LISTED, arg=3)
    assert frame.evaluate(LIST)["value"] == "image\nlabel"
    assert errors == []
    page.close()
