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
