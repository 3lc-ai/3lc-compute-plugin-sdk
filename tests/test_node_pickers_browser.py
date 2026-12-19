# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: E501 — the embedded JS keeps its own line lengths
"""The size and location pickers in a real browser, over a made-up provider.

Run with ``uv run --with playwright pytest tests/test_node_pickers_browser.py``.
The browser CI job installs Chromium explicitly; a missing browser is a failure.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from node_pickers_page import pickers_page

playwright = pytest.importorskip("playwright.sync_api")

_MOUNT_BOTH = """() => {
  window.told = [];
  window.sizes = TlcNodePickers.sizes(document.getElementById('sizes'), { connectionId: 'c1', kinds: ['gpu', 'cpu'],
    onSelect: (offer, state) => {
      told.push(['size', offer && offer.id, offer && offer.hourly].concat(state.loading ? ['loading'] : []));
      if (!state.loading) places.setNodeType(offer ? offer.id : '');
    } });
  window.places = TlcNodePickers.locations(document.getElementById('place'), { connectionId: 'c1', label: 'Region',
    onChange: (id, place) => { told.push(['place', id, place && place.label]); sizes.setLocation(id); } });
}"""


@pytest.fixture
def page() -> Iterator[Any]:
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch()
        page = browser.new_page(viewport={"width": 1100, "height": 800})
        page.set_content(pickers_page())
        yield page
        browser.close()


def _settled(page: Any) -> None:
    page.wait_for_function(
        "!document.querySelector('[aria-busy]') && document.querySelectorAll('#sizes tr.tcl-row').length > 0"
    )


def _cells(page: Any, size: str) -> list[str]:
    cells: list[str] = page.locator(f'#sizes tr.tcl-row[data-id="{size}"] td').all_inner_texts()
    return [" ".join(cell.split()) for cell in cells]


def _shown(page: Any) -> list[str]:
    return [row.get_attribute("data-id") or "" for row in page.locator("#sizes tr.tcl-row").all()]


def _calls(page: Any, what: str) -> list[list[str]]:
    calls: list[list[str]] = page.evaluate("window.calls")
    return [call for call in calls if call[0] == what]


def test_sizes_show_typed_facts_prices_in_their_currency_and_provider_text_as_text(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    assert _cells(page, "NC4as_T4_v3") == [
        "",
        "NC4as T4 v3 RECOMMENDED NC4as_T4_v3 · Entry GPU",
        "T4",
        "1",
        "16GB",
        "4",
        "28GB",
        "180",
        "NCas",
        "$0.53/h",
        "Available",
    ]
    # A size without a price shows a dash, never a zero; what the provider cannot tell is said so.
    unknown = _cells(page, "ND96_H100")
    assert unknown[-2:] == ["—", "Not known"]
    assert unknown[1].startswith('<img src=x onerror="window.pwned=1">')
    assert unknown[8] == "<b>NDs</b>"
    assert page.locator("#sizes img, #sizes b").count() == 0
    assert page.evaluate("window.pwned") is None
    assert _cells(page, "NC48ads_A100_v4")[-1] == "Quota: 0 of 48 vCPUs"
    assert _cells(page, "NC24ads_A10_v4")[-1] == "Low stock"


def test_a_float_column_sorts_and_a_string_column_is_searched(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    disk = page.locator("#sizes th", has_text="Disk (GB)")
    family = page.locator("#sizes th", has_text="Family")
    assert disk.get_attribute("aria-sort") == "none"
    assert family.get_attribute("aria-sort") is None
    assert family.get_attribute("tabindex") is None
    disk.click()
    assert _shown(page) == ["NC48ads_A100_v4", "NC24ads_A10_v4", "NC4as_T4_v3", "ND96_H100"]
    family.click()
    assert disk.get_attribute("aria-sort") == "descending"
    page.fill("#sizes input[type=search]", "ncads")
    assert _shown(page) == ["NC48ads_A100_v4", "NC24ads_A10_v4"]
    # The search reads what the Availability column says.
    page.fill("#sizes input[type=search]", "quota")
    assert _shown(page) == ["NC48ads_A100_v4"]
    # Prices sort cheapest first, with the unknown price last.
    page.fill("#sizes input[type=search]", "")
    page.locator("#sizes th", has_text="Price").click()
    assert _shown(page) == ["NC4as_T4_v3", "NC24ads_A10_v4", "NC48ads_A100_v4", "ND96_H100"]


def test_filters_on_the_typed_facts(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    labels = [" ".join(text.split()) for text in page.locator("#sizes .tnp-filters label").all_inner_texts()]
    assert labels == [
        "Min GPUs",
        "Min GPU memory (GB)",
        "Min vCPUs",
        "Min RAM (GB)",
        "Max price per hour (USD)",
        "Available only",
    ]
    page.get_by_label("Min GPUs").fill("2")
    assert _shown(page) == ["NC48ads_A100_v4", "ND96_H100"]
    page.get_by_label("Min GPUs").fill("")
    page.get_by_label("Min GPU memory (GB)").fill("24")
    page.get_by_label("Min vCPUs").fill("24")
    page.get_by_label("Min RAM (GB)").fill("200")
    assert _shown(page) == ["NC24ads_A10_v4", "NC48ads_A100_v4", "ND96_H100"]
    # A size whose price is unknown does not pass a price filter.
    page.get_by_label("Max price per hour (USD)").fill("7.5")
    assert _shown(page) == ["NC24ads_A10_v4", "NC48ads_A100_v4"]
    page.get_by_label("Available only").check()
    assert _shown(page) == ["NC24ads_A10_v4"]
    assert page.locator("#sizes .tcl-count").inner_text() == "1 of 4 sizes"
    page.get_by_label("Min vCPUs").fill("500")
    assert page.locator("#sizes .tcl-empty").inner_text() == "Nothing matches the filters."
    # The chosen size stays listed whatever the filters say.
    page.get_by_label("Min vCPUs").fill("")
    page.get_by_label("Choose NC24ads A10 v4").check()
    page.wait_for_function("!document.querySelector('[aria-busy]')")
    page.get_by_label("Min vCPUs").fill("500")
    assert _shown(page) == ["NC24ads_A10_v4"]


def test_the_kind_switch_asks_for_the_other_kind_and_currencies_are_never_mixed(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    page.get_by_label("CPU", exact=True).check()
    page.wait_for_selector('#sizes tr.tcl-row[data-id="D4s_v5"]')
    assert _calls(page, "catalog")[-1] == ["catalog", "c1", "cpu", "westeurope"]
    assert page.locator("#sizes thead th").all_text_contents()[:3] == ["Use", "Size▲", "vCPUs▲"]
    assert _cells(page, "D4s_v5")[-2] == "€0.19/h"
    assert _cells(page, "D8s_v5")[-2] == "NOK 0.38/h"
    # A price of zero is an unknown price.
    assert _cells(page, "free")[-2:] == ["—", "Not known"]
    # Two currencies: no price filter, and a sort by price keeps each currency apart.
    assert "Max price" not in page.locator("#sizes .tnp-filters").inner_text()
    page.locator("#sizes th", has_text="Price").click()
    page.locator("#sizes th", has_text="Price").click()
    assert _shown(page) == ["D4s_v5", "D8s_v5", "free"]


def test_the_location_follows_the_size_and_the_price_follows_the_location(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    # The Connection's default is selected, and the catalog asked without a location answers for it.
    region = page.get_by_label("Region")
    assert region.input_value() == "westeurope"
    assert region.locator("option:checked").inner_text() == "West Europe (default)"
    assert _calls(page, "catalog") == [["catalog", "c1", "gpu", ""]]
    assert page.evaluate("told") == [["place", "westeurope", "West Europe"]]

    page.locator('#sizes tr.tcl-row[data-id="NC4as_T4_v3"]').click()
    page.wait_for_function("calls.length === 3")
    assert page.locator('#sizes tr.tcl-row[data-id="NC4as_T4_v3"] input').is_checked()
    assert page.evaluate("sizes.getSelected().id") == "NC4as_T4_v3"
    assert _calls(page, "locations")[-1] == ["locations", "c1", "NC4as_T4_v3"]
    page.wait_for_function("!document.querySelector('[aria-busy]')")
    options = region.locator("option")
    assert options.all_inner_texts() == [
        "West Europe (default)",
        "Norway East · Low stock",
        "East US · not offered for this size",
    ]
    assert [option.is_disabled() for option in options.all()] == [False, False, True]

    # Another place: the catalog is asked again, the choice stays and the page hears its new price.
    region.select_option("norwayeast")
    page.wait_for_function("told.length === 5")
    assert _calls(page, "catalog")[-1] == ["catalog", "c1", "gpu", "norwayeast"]
    assert page.evaluate("told.slice(1)") == [
        ["size", "NC4as_T4_v3", 0.53],
        ["place", "norwayeast", "Norway East"],
        ["size", None, None, "loading"],
        ["size", "NC4as_T4_v3", 0.66],
    ]
    assert _cells(page, "NC4as_T4_v3")[-2] == "$0.66/h"
    # Back again: what was answered is kept for the page's life.
    before = page.evaluate("calls.length")
    region.select_option("westeurope")
    page.wait_for_function("told.length === 8")
    assert page.evaluate("calls.length") == before
    assert _cells(page, "NC4as_T4_v3")[-2] == "$0.53/h"


def test_a_size_not_offered_where_chosen_falls_back_to_the_default_location(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    page.get_by_label("Region").select_option("norwayeast")
    page.wait_for_function("sizes.getSelected() === null && calls.length === 3")
    _settled(page)
    assert "ND96_H100" not in _shown(page)
    page.get_by_label("Region").select_option("westeurope")
    page.wait_for_selector('#sizes tr.tcl-row[data-id="ND96_H100"]')
    page.locator('#sizes tr.tcl-row[data-id="ND96_H100"] input').check()
    page.wait_for_function("!document.querySelector('[aria-busy]')")
    assert page.get_by_label("Region").input_value() == "westeurope"
    assert page.get_by_label("Region").locator("option:disabled").count() == 2
    assert page.locator("#place [role=status]").inner_text() == ""
    # The page may not choose a place the size is not offered in.
    assert page.evaluate("places.setValue('norwayeast')") is False
    # The chosen size is gone from another place's catalog: the page hears that nothing is chosen.
    page.evaluate("sizes.setLocation('norwayeast')")
    page.wait_for_function("sizes.getSelected() === null")
    assert page.evaluate("told[told.length - 1]") == ["size", None, None]


def test_lookups_are_kept_per_connection_and_a_failed_one_is_asked_again(page: Any) -> None:
    page.evaluate("window.fail = 'The Connection may not list sizes.'")
    page.evaluate(
        "() => { window.sizes = TlcNodePickers.sizes(document.getElementById('sizes'), { connectionId: null }); }"
    )
    assert page.locator("#sizes .tnp-status").inner_text() == "Choose a Connection to see its sizes."
    assert page.evaluate("calls.length") == 0
    page.evaluate("sizes.setConnection('c1')")
    alert = page.locator("#sizes .tnp-bad")
    alert.wait_for()
    assert alert.locator("[role=status]").inner_text() == "The Connection may not list sizes."
    assert alert.locator("[role=status]").get_attribute("aria-live") == "assertive"
    page.evaluate("window.fail = ''")
    alert.get_by_role("button", name="Retry").click()
    assert page.evaluate("document.activeElement.getAttribute('role')") == "status"
    _settled(page)
    assert _calls(page, "catalog") == [["catalog", "c1", "gpu", ""], ["catalog", "c1", "gpu", ""]]
    # A second picker on the same Connection reads what the first was answered; another Connection asks.
    page.evaluate(
        "() => { sizes.destroy(); window.sizes = TlcNodePickers.sizes(document.getElementById('sizes'), { connectionId: 'c1', value: 'NC24ads_A10_v4' }); }"
    )
    _settled(page)
    assert len(_calls(page, "catalog")) == 2
    assert page.evaluate("sizes.getSelected().id") == "NC24ads_A10_v4"
    # Another Connection: the first one's sizes go at once, before the new ones are asked for.
    assert page.evaluate(
        "() => { sizes.setConnection('c2'); return [document.querySelectorAll('#sizes tr.tcl-row').length, sizes.getSelected()]; }"
    ) == [0, None]
    page.wait_for_function("calls.length === 3")
    assert _calls(page, "catalog")[-1] == ["catalog", "c2", "gpu", ""]
    # reload() asks the provider again.
    _settled(page)
    page.evaluate("sizes.reload()")
    page.wait_for_function("calls.length === 4")
    # A lookup that fails takes the list away; Retry brings it back with the same size chosen.
    _settled(page)
    page.evaluate("window.fail = 'The cloud did not answer.'")
    page.evaluate("sizes.reload()")
    alert.wait_for()
    assert page.locator("#sizes tr.tcl-row").first.is_hidden()
    assert page.evaluate("sizes.getSelected()") is None
    page.evaluate("window.fail = ''")
    alert.get_by_role("button", name="Retry").click()
    page.wait_for_function("sizes.getSelected() && sizes.getSelected().id === 'NC24ads_A10_v4'")
    assert page.locator("#sizes tr.tcl-row").first.is_visible()


def test_a_provider_without_a_default_location_is_left_the_choice(page: Any) -> None:
    page.evaluate(
        "() => { window.places = TlcNodePickers.locations(document.getElementById('place'), { connectionId: 'runpod' }); }"
    )
    page.wait_for_function("!document.querySelector('[aria-busy]')")
    location = page.get_by_label("Location")
    assert location.locator("option").all_inner_texts() == ["Chosen by the provider", "eu-ro-1 · High"]
    assert location.input_value() == ""
    assert page.evaluate("places.setValue('eu-ro-1')") is True
    assert page.evaluate("places.getValue()") == "eu-ro-1"


def test_the_keyboard_chooses_a_size(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    page.get_by_label("Choose NC4as T4 v3").focus()
    page.keyboard.press("Space")
    page.wait_for_function("sizes.getSelected() && sizes.getSelected().id === 'NC4as_T4_v3'")
    page.keyboard.press("ArrowDown")
    page.wait_for_function("sizes.getSelected().id === 'NC24ads_A10_v4'")
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Choose NC24ads A10 v4"
    # A new catalog reprices the size: the focus is back on its radio button once the list can be used again.
    page.evaluate("sizes.setLocation('norwayeast')")
    _settled(page)
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Choose NC24ads A10 v4"


def test_the_catalog_table_prices_in_a_currency_and_keeps_its_details_and_default(page: Any) -> None:
    money = "(v, c) => TlcCatalog.money(v, c)"
    assert page.evaluate(f"({money})(1.2)") == "$1.20/h"
    assert page.evaluate(f"({money})(0.085, 'EUR')") == "€0.085/h"
    assert page.evaluate(f"({money})(0.05)") == "$0.05/h"
    assert page.evaluate(f"({money})(0.0004)") == ""
    assert page.evaluate("[0.0004, 0, null, 'x'].map(TlcCatalog.priced).concat(TlcCatalog.priced(0.0006))") == [
        False
    ] * 4 + [True]
    assert page.evaluate(f"({money})(0.0006)") == "$0.001/h"
    assert page.evaluate(f"({money})(1250, 'NOK')") == "NOK\xa01250/h"
    assert page.evaluate(f"({money})(3, 'CAD')") == "CA$3.00/h"
    assert page.evaluate(f"({money})(3, 'not a code')") == "3.00 not a code/h"
    assert [page.evaluate(f"({money})({value})") for value in ("0", "-1", "null", "undefined", "NaN")] == [""] * 5
    # A table that lists a provider's types with a saved default: a row click opens its details, the radio chooses.
    page.evaluate("""() => {
      window.chosen = [];
      TlcCatalog.mount(document.getElementById('sizes'), {
        columns: [{ key: 'name', label: 'GPU', type: 'text' }, { key: 'price', label: 'Price', type: 'price' }],
        rows: [{ id: 'a', name: 'A40', price: 0.4 }, { id: 'b', name: 'A100', price: 0 }],
        details: r => [['Id', r.id]], onSelect: r => chosen.push(r.id) });
    }""")
    assert _cells(page, "a")[-1] == "$0.40/h"
    assert _cells(page, "b")[-1] == "—"
    page.locator('#sizes tr.tcl-row[data-id="a"]').click()
    assert page.locator("#sizes tr.tcl-details").inner_text().split() == ["ID", "a"]
    assert page.evaluate("chosen") == []
    page.get_by_label("Use A100 as the default for new nodes").check()
    assert page.evaluate("chosen") == ["b"]


def test_no_connection_means_no_lookup(page: Any) -> None:
    for none in ("''", "null", "undefined"):
        page.evaluate(f"""() => {{
          window.told = [];
          window.sizes = TlcNodePickers.sizes(document.getElementById('sizes'), {{ connectionId: {none}, onSelect: o => told.push(o) }});
          window.places = TlcNodePickers.locations(document.getElementById('place'), {{ connectionId: {none}, onChange: id => told.push(id) }});
        }}""")
        assert page.locator("#sizes [role=status]").inner_text() == "Choose a Connection to see its sizes."
        assert page.locator("#place [role=status]").inner_text() == "Choose a Connection to see its locations."
        assert page.get_by_label("Location").is_disabled()
        page.evaluate(
            "() => { sizes.reload(); places.reload(); sizes.setLocation('westeurope'); places.setNodeType('NC4as_T4_v3'); }"
        )
    page.wait_for_timeout(50)
    assert page.evaluate("[calls.length, told.length]") == [0, 0]
    # A Connection, then none again: both pickers empty and say so to the page.
    page.evaluate("() => { sizes.setConnection('c1'); places.setConnection('c1'); }")
    _settled(page)
    page.get_by_label("Choose NC4as T4 v3").check()
    page.evaluate("() => { told.length = 0; sizes.setConnection(''); places.setConnection(''); }")
    assert page.evaluate("told") == [None, ""]
    assert page.locator("#sizes tr.tcl-row").count() == 0
    assert page.get_by_label("Location").locator("option").count() == 0


def test_a_size_that_cannot_start_is_listed_but_not_chosen(page: Any) -> None:
    page.evaluate("""() => {
      window.sizes = TlcNodePickers.sizes(document.getElementById('sizes'), { connectionId: 'c1', value: 'NC48ads_A100_v4' });
    }""")
    _settled(page)
    radio = page.get_by_label("Choose NC48ads A100 v4")
    assert radio.is_disabled()
    assert radio.get_attribute("title") == "Quota: 0 of 48 vCPUs"
    page.locator('#sizes tr.tcl-row[data-id="NC48ads_A100_v4"] td').nth(2).click()
    assert page.evaluate("sizes.getSelected()") is None
    assert page.locator("#sizes input[type=radio]:checked").count() == 0


def test_what_is_listed_cannot_be_used_while_a_new_answer_is_on_its_way(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    inert = "() => [...document.querySelectorAll('#sizes > div')].filter(el => el.inert).length"
    assert page.evaluate(inert) == 0
    assert page.evaluate(
        f"() => {{ sizes.setLocation('norwayeast'); return [({inert})(), document.querySelector('#place select').disabled]; }}"
    ) == [2, False]
    _settled(page)
    assert page.evaluate(inert) == 0
    assert (
        page.evaluate(
            "() => { places.setNodeType('NC4as_T4_v3'); return document.querySelector('#place select').disabled; }"
        )
        is True
    )
    page.wait_for_function("!document.querySelector('[aria-busy]')")
    assert page.get_by_label("Region").is_enabled()
    # A failed lookup of places empties the list and tells the page there is no place.
    page.evaluate("() => { window.fail = 'The cloud did not answer.'; told.length = 0; places.reload(); }")
    page.locator("#place .tnp-bad").wait_for()
    assert page.get_by_label("Region").is_disabled()
    assert page.get_by_label("Region").locator("option").count() == 0
    assert page.evaluate("told[0]") == ["place", "", None]


def test_a_move_to_another_location_is_said(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    page.get_by_label("Region").select_option("eastus")
    _settled(page)
    page.get_by_label("Choose NC4as T4 v3").check()
    page.wait_for_function("places.getValue() === 'westeurope'")
    assert (
        page.locator("#place [role=status]").inner_text() == "East US does not offer this size. Moved to West Europe."
    )


def test_the_chosen_size_starts_no_node_while_a_new_catalog_is_on_its_way(page: Any) -> None:
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    page.get_by_label("Choose NC4as T4 v3").check()
    page.wait_for_function("!document.querySelector('[aria-busy]') && !sizes.isLoading() && !places.isLoading()")
    assert page.evaluate("[sizes.getSelected().hourly, sizes.isLoading()]") == [0.53, False]
    # Another location, and the provider takes its time: the size priced for the first one is not usable.
    page.evaluate(
        "() => { window.hold = new Promise(done => { window.release = done; }); told.length = 0; sizes.setLocation('norwayeast'); }"
    )
    page.wait_for_function("calls.length === 4")
    assert page.evaluate("[sizes.getSelected(), sizes.isLoading(), told]") == [
        None,
        True,
        [["size", None, None, "loading"]],
    ]
    # It stays marked in the list, which cannot be used meanwhile.
    assert page.get_by_label("Choose NC4as T4 v3").is_checked()
    assert page.evaluate("document.querySelector('#sizes .tcl-wrap').closest('[inert]') !== null") is True
    page.evaluate("() => { window.hold = null; release(); }")
    page.wait_for_function("!sizes.isLoading()")
    assert page.evaluate("[sizes.getSelected().id, sizes.getSelected().hourly]") == ["NC4as_T4_v3", 0.66]
    assert page.evaluate("told[told.length - 1]") == ["size", "NC4as_T4_v3", 0.66]

    # Another kind does not list it: the page hears that the lookup is over and nothing is chosen.
    page.evaluate("() => { told.length = 0; sizes.setKind('cpu'); }")
    assert page.evaluate("[sizes.getSelected(), sizes.isLoading()]") == [None, True]
    page.wait_for_function("!sizes.isLoading()")
    assert page.evaluate("[sizes.getSelected(), told.filter(t => t[0] === 'size')]") == [
        None,
        [["size", None, None, "loading"], ["size", None, None]],
    ]

    # A reload that fails: the same.
    page.evaluate("() => { sizes.setKind('gpu'); }")
    page.wait_for_function("sizes.getSelected() && !sizes.isLoading()")
    page.evaluate("() => { window.fail = 'The cloud did not answer.'; told.length = 0; sizes.reload(); }")
    assert page.evaluate("sizes.getSelected()") is None
    page.locator("#sizes .tnp-bad").wait_for()
    assert page.evaluate("[sizes.getSelected(), sizes.isLoading(), told.filter(t => t[0] === 'size')]") == [
        None,
        False,
        [["size", None, None, "loading"], ["size", None, None]],
    ]


_MOUNT_STATES = """() => {
  window.told = [];
  window.states = [];
  window.sizes = TlcNodePickers.sizes(document.getElementById('sizes'), { connectionId: 'c1', kinds: ['gpu', 'cpu'],
    onSelect: (offer, state) => {
      told.push(['size', offer && offer.id, offer && offer.hourly].concat(state.loading ? ['loading'] : []));
      if (!state.loading) places.setNodeType(offer ? offer.id : '');
    },
    onState: s => states.push(['sizes', s.selected && s.selected.id, s.loading, s.failed]) });
  window.places = TlcNodePickers.locations(document.getElementById('place'), { connectionId: 'c1', label: 'Region',
    onChange: (id, place) => { told.push(['place', id, place && place.label]); sizes.setLocation(id); },
    onState: s => states.push(['places', s.value, s.loading, s.failed]) });
}"""

_QUIET = "!sizes.isLoading() && !places.isLoading()"
_OF_SIZES = "states.filter(s => s[0] === 'sizes')"
_OF_PLACES = "states.filter(s => s[0] === 'places')"


def _chosen_and_quiet(page: Any) -> None:
    page.evaluate(_MOUNT_STATES)
    _settled(page)
    page.get_by_label("Choose NC4as T4 v3").check()
    page.wait_for_function(_QUIET)
    page.evaluate("() => { told.length = 0; states.length = 0; }")


def test_the_page_hears_a_lookup_that_ends_on_the_choice_already_made(page: Any) -> None:
    page.evaluate(_MOUNT_STATES)
    # The state a picker is mounted in is read, not told.
    assert page.evaluate("[states, sizes.getState(), places.getState()]") == [
        [],
        {"selected": None, "loading": True, "failed": False},
        {"value": "", "loading": True, "failed": False},
    ]
    _settled(page)
    page.wait_for_function(_QUIET)
    page.evaluate("() => { told.length = 0; states.length = 0; }")
    # A size: its places are asked for and answer the place already chosen. onChange has nothing to say.
    page.get_by_label("Choose NC4as T4 v3").check()
    page.wait_for_function(_QUIET)
    assert page.evaluate("[told, states]") == [
        [["size", "NC4as_T4_v3", 0.53]],
        [
            ["places", "westeurope", True, False],
            ["sizes", "NC4as_T4_v3", False, False],
            ["places", "westeurope", False, False],
        ],
    ]
    assert page.evaluate("sizes.getState().selected === sizes.getSelected()") is True


def test_a_failed_lookup_of_places_is_over_and_says_that_it_failed(page: Any) -> None:
    _chosen_and_quiet(page)
    page.evaluate("() => { window.fail = 'The cloud did not answer.'; places.reload(); }")
    page.locator("#place .tnp-bad").wait_for()
    assert page.evaluate(f"[places.isLoading(), places.getState(), {_OF_PLACES}.slice(0, 2)]") == [
        False,
        {"value": "", "loading": False, "failed": True},
        [["places", "westeurope", True, False], ["places", "", False, True]],
    ]
    # The size picker's own lookup failed with it, and says the same; the places asked for again fail again.
    page.locator("#sizes .tnp-bad").wait_for()
    page.wait_for_function(_QUIET)
    assert page.evaluate("[sizes.getState(), places.getState()]") == [
        {"selected": None, "loading": False, "failed": True},
        {"value": "", "loading": False, "failed": True},
    ]
    # Retry: the failure is over when the next lookup starts.
    page.evaluate("() => { window.fail = ''; states.length = 0; }")
    page.locator("#place .tnp-retry").click()
    assert page.evaluate("places.getState()") == {"value": "", "loading": True, "failed": False}
    page.wait_for_function(_QUIET)
    # The place is back, then the size with it, whose places are asked for and leave the place as it is.
    assert page.evaluate(_OF_PLACES) == [
        ["places", "", True, False],
        ["places", "westeurope", False, False],
        ["places", "westeurope", True, False],
        ["places", "westeurope", False, False],
    ]
    assert page.evaluate("sizes.getState().selected.id") == "NC4as_T4_v3"


def test_no_connection_while_a_catalog_is_on_its_way_is_told_once_as_it_is(page: Any) -> None:
    _chosen_and_quiet(page)
    page.evaluate(
        "() => { window.hold = new Promise(done => { window.release = done; }); sizes.setLocation('norwayeast'); }"
    )
    assert page.evaluate("[told, sizes.isLoading()]") == [[["size", None, None, "loading"]], True]
    page.evaluate("() => { sizes.setConnection(null); }")
    assert page.evaluate(f"[told.filter(t => t[0] === 'size'), sizes.isLoading(), {_OF_SIZES}]") == [
        [["size", None, None, "loading"], ["size", None, None]],
        False,
        [["sizes", None, True, False], ["sizes", None, False, False]],
    ]
    # The answer that was on its way is for no one.
    page.evaluate("() => { window.hold = null; release(); }")
    page.wait_for_timeout(50)
    assert page.evaluate(f"[sizes.getSelected(), told.filter(t => t[0] === 'size').length, {_OF_SIZES}.length]") == [
        None,
        2,
        2,
    ]
    assert page.locator("#sizes tr.tcl-row").count() == 0


def test_another_connection_is_told_once_as_loading(page: Any) -> None:
    _chosen_and_quiet(page)
    page.evaluate("() => { sizes.setConnection('c2'); }")
    assert page.evaluate(f"[told, sizes.isLoading(), {_OF_SIZES}]") == [
        [["size", None, None, "loading"]],
        True,
        [["sizes", None, True, False]],
    ]
    page.wait_for_function("!sizes.isLoading()")
    assert page.evaluate(f"[told.filter(t => t[0] === 'size'), {_OF_SIZES}]") == [
        [["size", None, None, "loading"], ["size", "NC4as_T4_v3", 0.53]],
        [["sizes", None, True, False], ["sizes", "NC4as_T4_v3", False, False]],
    ]
    # The places follow: asked for as the other Connection, told as loading at once. The answer is held so a
    # slow browser cannot see it land before the loading state is read.
    page.evaluate(
        "() => { states.length = 0; window.hold = new Promise(done => { window.release = done; }); places.setConnection('c2'); }"
    )
    assert page.evaluate(f"[places.isLoading(), {_OF_PLACES}]") == [True, [["places", "", True, False]]]
    page.evaluate("() => { window.hold = null; release(); }")
    page.wait_for_function(_QUIET)
    assert page.evaluate(f"{_OF_PLACES}.pop()") == ["places", "westeurope", False, False]


def test_an_answer_overtaken_by_a_later_lookup_is_dropped(page: Any) -> None:
    _chosen_and_quiet(page)
    # Norway East is slow; West Europe, asked for after it, is answered from what is kept.
    page.evaluate(
        "() => { window.hold = new Promise(done => { window.release = done; }); sizes.setLocation('norwayeast'); sizes.setLocation('westeurope'); }"
    )
    page.wait_for_function("!sizes.isLoading()")
    page.evaluate("() => { window.hold = null; release(); }")
    page.wait_for_timeout(50)
    assert page.evaluate(f"[sizes.getSelected().hourly, told, {_OF_SIZES}]") == [
        0.53,
        [["size", None, None, "loading"], ["size", "NC4as_T4_v3", 0.53]],
        [["sizes", None, True, False], ["sizes", "NC4as_T4_v3", False, False]],
    ]


def test_a_place_set_after_a_failed_lookup_is_wanted_not_chosen(page: Any) -> None:
    page.evaluate(_MOUNT_STATES)
    _settled(page)
    page.wait_for_function(_QUIET)
    page.evaluate("() => { window.fail = 'The cloud did not answer.'; places.reload(); }")
    page.locator("#place .tnp-bad").wait_for()
    page.wait_for_function(_QUIET)
    # The page sets the place of a node being copied: no answer lists it, so it is no value to start with.
    page.evaluate("() => { told.length = 0; states.length = 0; }")
    assert page.evaluate("[places.setValue('norwayeast'), places.getValue(), places.getState(), told, states]") == [
        True,
        "",
        {"value": "", "loading": False, "failed": True},
        [],
        [],
    ]
    # The same Connection again changes nothing; Retry answers, and the wanted place is chosen.
    page.evaluate("() => { window.fail = ''; places.setConnection('c1'); }")
    assert page.evaluate("places.getValue()") == ""
    page.locator("#place .tnp-retry").click()
    page.wait_for_function(_QUIET)
    assert page.evaluate("[places.getValue(), places.getState(), told[0]]") == [
        "norwayeast",
        {"value": "norwayeast", "loading": False, "failed": False},
        ["place", "norwayeast", "Norway East"],
    ]
    assert page.get_by_label("Region").input_value() == "norwayeast"


def test_the_chosen_place_is_chosen_again_after_a_lookup_that_failed(page: Any) -> None:
    page.evaluate(_MOUNT_STATES)
    _settled(page)
    page.get_by_label("Region").select_option("norwayeast")
    page.wait_for_function(_QUIET)
    page.evaluate("() => { window.fail = 'The cloud did not answer.'; places.reload(); }")
    page.locator("#place .tnp-bad").wait_for()
    assert page.evaluate("places.getValue()") == ""
    page.evaluate("() => { window.fail = ''; }")
    page.locator("#place .tnp-retry").click()
    page.wait_for_function(f"{_QUIET} && places.getValue() !== ''")
    assert page.evaluate("places.getValue()") == "norwayeast"
    # Another Connection has its own places: nothing is wanted there.
    page.evaluate("() => { places.setConnection('c2'); }")
    page.wait_for_function(_QUIET)
    assert page.evaluate("places.getValue()") == "westeurope"
    assert page.locator("#place [role=status]").inner_text() == ""


def test_a_place_to_start_with_is_the_value_once_the_places_answer(page: Any) -> None:
    page.evaluate(
        "() => { window.places = TlcNodePickers.locations(document.getElementById('place'), { connectionId: 'c1', value: 'norwayeast' }); }"
    )
    assert page.evaluate("places.getValue()") == ""
    page.wait_for_function("!places.isLoading()")
    assert page.evaluate("places.getValue()") == "norwayeast"


def test_a_long_catalog_scrolls_inside_the_picker_and_the_chosen_size_is_in_view(page: Any) -> None:
    page.evaluate("""() => {
      window.many = 206;
      window.sizes = TlcNodePickers.sizes(document.getElementById('sizes'), { connectionId: 'c1', kinds: ['cpu'], value: 'cpu-180' });
    }""")
    page.wait_for_function("sizes.getSelected() && !sizes.isLoading()")
    assert page.locator("#sizes tr.tcl-row").count() == 206
    box = page.evaluate("""() => {
      const wrap = document.querySelector('#sizes .tcl-wrap').getBoundingClientRect();
      const head = document.querySelector('#sizes thead th').getBoundingClientRect();
      const row = document.querySelector('#sizes tr.tcl-row.sel').getBoundingClientRect();
      return { picker: document.getElementById('sizes').getBoundingClientRect().height, wrap: wrap.height,
        headAtTop: Math.abs(head.top - wrap.top) < 2, rowInView: row.top >= head.bottom - 1 && row.bottom <= wrap.bottom + 1 };
    }""")
    assert box["wrap"] <= 442 and box["picker"] < 600
    assert page.get_by_role("region", name="Sizes").evaluate("el => el.classList.contains('tcl-wrap')") is True
    assert box["headAtTop"] and box["rowInView"]
    # The keyboard still moves the choice, and the list follows it under the header.
    page.get_by_label("Choose CPU 180").focus()
    for _ in range(12):
        page.keyboard.press("ArrowUp")
    chosen = page.evaluate("sizes.getSelected().id")
    assert chosen != "cpu-180"
    assert page.evaluate("""() => {
      const head = document.querySelector('#sizes thead th').getBoundingClientRect();
      const wrap = document.querySelector('#sizes .tcl-wrap').getBoundingClientRect();
      const row = document.querySelector('#sizes tr.tcl-row.sel').getBoundingClientRect();
      return row.top >= head.bottom - 1 && row.bottom <= wrap.bottom + 1;
    }""")
    # A click chooses a row as before.
    page.locator('#sizes tr.tcl-row[data-id="cpu-3"]').scroll_into_view_if_needed()
    page.locator('#sizes tr.tcl-row[data-id="cpu-3"] td').nth(1).click()
    assert page.evaluate("sizes.getSelected().id") == "cpu-3"


def test_a_location_where_no_size_can_start_is_said(page: Any) -> None:
    page.evaluate("() => { window.noneAt = 'norwayeast'; }")
    page.evaluate(_MOUNT_BOTH)
    _settled(page)
    assert page.locator("#sizes [role=status]").inner_text() == ""
    page.evaluate("() => { sizes.setLocation('norwayeast', 'Norway East'); }")
    page.wait_for_function("!sizes.isLoading()")
    status = page.locator("#sizes [role=status]")
    assert status.inner_text() == "No size in Norway East can be started. Choose another location."
    assert page.evaluate("[sizes.getSelected(), sizes.getState().failed]") == [None, False]
    assert page.locator("#sizes .tnp-retry").is_hidden()
    assert page.locator("#sizes .tnp-status.tnp-notice").count() == 1, "said as a notice, not as muted text"
    assert page.locator("#sizes tr.tcl-row").count() == 3
    # Without a name the location's id is used; a place where sizes can start says nothing.
    page.evaluate("() => { sizes.setLocation('westeurope'); }")
    page.wait_for_function("!sizes.isLoading()")
    assert status.inner_text() == ""
    assert page.locator("#sizes .tnp-status.tnp-notice").count() == 0
    page.evaluate("() => { window.noneAt = 'westeurope'; sizes.reload(); }")
    page.wait_for_function("!sizes.isLoading()")
    assert status.inner_text() == "No size in westeurope can be started. Choose another location."
    # The same place, now with its name: what is said names it.
    asked = page.evaluate("calls.length")
    page.evaluate("() => { sizes.setLocation('westeurope', 'West Europe'); }")
    assert status.inner_text() == "No size in West Europe can be started. Choose another location."
    assert page.evaluate("[calls.length, sizes.isLoading()]") == [asked, False]
