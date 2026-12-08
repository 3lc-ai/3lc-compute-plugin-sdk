# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""A node's typed facts, detail rows, per-create options, check levels, create page and catalog columns."""

from __future__ import annotations

from typing import Any, cast

import pytest

from tlc_plugin_sdk.harness import PluginHarness
from tlc_plugin_sdk.infrastructure import (
    MAX_DETAIL_ROWS,
    MAX_ROW_LABEL,
    MAX_ROW_VALUE,
    CapabilitiesResponse,
    Catalog,
    CatalogColumn,
    CatalogFacet,
    CatalogRequest,
    Choice,
    CreateNodeRequest,
    CreateNodeResponse,
    CreatePage,
    DetailRow,
    FormField,
    InfrastructurePlugin,
    NodeCapabilities,
    NodeCheckRequest,
    NodeProvider,
    NodeSize,
    NodeStateResponse,
    Offer,
    PreflightCheck,
    PreflightResponse,
    capabilities_problems,
    catalog_problems,
    detail_row_problems,
    node_facts_problems,
    node_option_problems,
)
from tlc_plugin_sdk.infrastructure.testing import check_provider

_OPTIONS = [
    FormField(key="subnet", label="Subnet", pattern=r"subnet-[0-9a-f]{4}", max_length=16),
    FormField(
        key="image",
        label="Image",
        kind="select",
        required=False,
        choices=[Choice(id="a", label="A"), Choice(id="b", label="B")],
        default="a",
    ),
]


class _Provider(InfrastructurePlugin, NodeProvider, CatalogFacet):
    """A node provider whose answers a test sets."""

    def __init__(self) -> None:
        self.nodes = NodeCapabilities(types=["t"], options=list(_OPTIONS))
        self.created = CreateNodeResponse(provider_id="p-1", agent_url="http://x:8800")
        self.state = NodeStateResponse(state="running")
        self.checks: list[PreflightCheck] = []
        self.offers = Catalog()
        self.requests: list[CreateNodeRequest | NodeCheckRequest] = []
        self.deleted: list[str] = []

    def get_ui_fragment(self) -> str:
        return ""

    def capabilities(self) -> CapabilitiesResponse:
        return CapabilitiesResponse(provider="facts", display_name="Facts", ready=True, nodes=self.nodes)

    def create_node(self, request: CreateNodeRequest) -> CreateNodeResponse:
        self.requests.append(request)
        return self.created

    def node_state(self, provider_id: str) -> NodeStateResponse:
        return self.state

    def delete_node(self, provider_id: str) -> NodeStateResponse:
        self.deleted.append(provider_id)
        return NodeStateResponse(state="terminated")

    def check_node(self, request: NodeCheckRequest) -> PreflightResponse:
        self.requests.append(request)
        return PreflightResponse(ok=all(c.level != "blocked" for c in self.checks), checks=self.checks)

    def catalog(self, request: CatalogRequest) -> Catalog:
        return self.offers


def _create(**more: Any) -> dict[str, Any]:
    return {"node_id": "n1", "node_type": "t", "token": "tok", "options": {"subnet": "subnet-00ff"}, **more}


# ── Facts and rows ───────────────────────────────────────────────────────────


def test_a_create_answer_carries_the_typed_facts_and_rows() -> None:
    offer = Offer(id="t", vcpus=8, memory_gb=32.0, gpu_name="T1000", gpu_count=2, gpu_memory_gb=24.0)
    created = CreateNodeResponse(
        provider_id="p",
        pricing="spot",
        hourly_rate=0.5,
        currency="EUR",
        location="West Europe",
        location_id="westeurope",
        size=NodeSize.from_offer(offer),
        rows=[DetailRow(label="Public IP", value="Billed by the cloud")],
    )
    wire = created.to_dict()
    assert wire["currency"] == "EUR" and wire["location_id"] == "westeurope"
    assert wire["size"] == {"gpu_name": "T1000", "gpu_count": 2, "gpu_memory_gb": 24.0, "vcpus": 8, "memory_gb": 32.0}
    assert wire["rows"] == [{"label": "Public IP", "value": "Billed by the cloud"}]
    assert CreateNodeResponse.from_dict(wire) == created
    assert node_facts_problems(created) == []


def test_a_fact_nobody_knows_is_left_out_and_reads_as_unknown() -> None:
    wire = CreateNodeResponse(provider_id="p", size=NodeSize()).to_dict()
    assert wire == {"provider_id": "p", "storage_access": "none", "size": {"gpu_name": ""}}
    assert "currency" not in wire, "a currency is written with a price, never alone"
    read = CreateNodeResponse.from_dict({"provider_id": "p"})
    assert read.hourly_rate is None and read.size is None and read.rows == [] and read.location_id == ""
    size = NodeSize.from_dict({"gpu_count": 0, "vcpus": "x"})
    assert size.gpu_count == 0 and size.vcpus is None, "no GPU is not the same as unknown"


def test_a_state_answer_says_only_the_facts_it_has_learned() -> None:
    assert NodeStateResponse(state="running").to_dict() == {"state": "running"}
    learned = NodeStateResponse(state="running", location="Datacenter EU-2", location_id="eu-2", rows=[])
    wire = learned.to_dict()
    assert wire == {"state": "running", "location": "Datacenter EU-2", "location_id": "eu-2", "rows": []}
    assert NodeStateResponse.from_dict(wire) == learned
    assert NodeStateResponse.from_dict({"state": "running"}).rows is None, "no rows key keeps the rows the host has"
    priced = NodeStateResponse.from_dict({"state": "running", "hourly_rate": 1, "currency": "NOK", "size": {}})
    assert (priced.hourly_rate, priced.currency, priced.size) == (1.0, "NOK", NodeSize())


def test_rows_over_a_bound_are_named_not_cut() -> None:
    assert detail_row_problems([DetailRow(label="L" * MAX_ROW_LABEL, value="v" * MAX_ROW_VALUE)]) == []
    assert detail_row_problems([DetailRow(label="Image", value="")]) == []
    assert len(detail_row_problems([DetailRow(label="L", value="v")] * (MAX_DETAIL_ROWS + 1))) == 1
    for row in (
        DetailRow(label="L" * (MAX_ROW_LABEL + 1), value="v"),
        DetailRow(label="L", value="v" * (MAX_ROW_VALUE + 1)),
        DetailRow(label="  ", value="v"),
        DetailRow(label="L", value="two\nlines"),
        DetailRow(label="L‮", value="v"),
    ):
        assert len(detail_row_problems([row])) == 1, row


@pytest.mark.parametrize(
    "created",
    [
        CreateNodeResponse(provider_id="p-1", rows=[DetailRow(label="Image", value="x" * 121)]),
        CreateNodeResponse(provider_id="p-1", hourly_rate=1.0, currency="dollars"),
        CreateNodeResponse(provider_id="p-1", hourly_rate=1.0, currency="usd"),
        CreateNodeResponse(provider_id="p-1", hourly_rate=-1.0),
        CreateNodeResponse(provider_id="p-1", hourly_rate=float("nan")),
        CreateNodeResponse(provider_id="p-1", size=NodeSize(gpu_count=-1)),
    ],
)
def test_a_create_answer_that_breaks_a_bound_is_refused(created: CreateNodeResponse) -> None:
    plugin = _Provider()
    plugin.created = created
    with PluginHarness(plugin, plugin_id="facts") as h:
        r = h.post("/infra/nodes", json_body=_create())
    assert r.status_code == 502 and r.json()["code"] == "provider_error", r.text
    assert "breaks the provider contract" in r.json()["detail"] and r.json()["remedy"] == "Update the plugin."


def test_a_state_answer_that_breaks_a_bound_is_refused_and_a_delete_answer_is_not_read_for_facts() -> None:
    plugin = _Provider()
    plugin.state = NodeStateResponse(state="running", rows=[DetailRow(label="", value="v")])
    with PluginHarness(plugin, plugin_id="facts") as h:
        assert h.get("/infra/nodes/p-1").status_code == 502
        assert h.get("/infra/nodes/p-1?diagnostics=true").status_code == 502
        assert h.call("DELETE", "/infra/nodes/p-1").json() == {"state": "terminated"}
        plugin.state = NodeStateResponse(state="running", rows=[DetailRow(label="Address", value="10.0.0.4")])
        assert h.get("/infra/nodes/p-1").json()["rows"] == [{"label": "Address", "value": "10.0.0.4"}]


# ── Per-create options ───────────────────────────────────────────────────────


def test_options_are_checked_against_the_declaration() -> None:
    assert node_option_problems(_OPTIONS, {"subnet": "subnet-00ff"}) == []
    assert node_option_problems(_OPTIONS, {"subnet": "subnet-00ff", "image": "b"}) == []
    assert node_option_problems(_OPTIONS, {"subnet": "subnet-00ff", "image": ""}) == [], "an empty value is unset"
    assert node_option_problems([], None) == [] and node_option_problems([], {}) == []
    for options in (
        None,
        {},
        {"subnet": ""},
        ["subnet-00ff"],
        {"subnet": "subnet-00ff", "volume": "v"},
        {"subnet": 7},
        {"subnet": "subnet-00ff\n"},
        {"subnet": "net-1"},
        {"subnet": "subnet-00ff-and-more"},
        {"subnet": "subnet-00ff", "image": "c"},
        {"subnet": "subnet-00ff", 3: "x"},
    ):
        assert len(node_option_problems(_OPTIONS, options)) == 1, options


def test_a_create_and_a_check_reach_the_provider_only_with_declared_options() -> None:
    plugin = _Provider()
    with PluginHarness(plugin, plugin_id="facts") as h:
        for path, body in (("/infra/nodes", _create), ("/infra/nodes/check", dict)):
            r = h.post(path, json_body=body(options={"subnet": "subnet-00ff", "volume": "v"}))
            assert r.status_code == 400 and r.json()["code"] == "invalid_request", r.text
            assert "'volume'" in r.json()["detail"]
            assert h.post(path, json_body=body(options={})).status_code == 400, "a required option is missing"
            assert h.post(path, json_body=body(options="subnet-00ff")).status_code == 400
        assert plugin.requests == [], "a refused request never reaches the provider"
        assert h.post("/infra/nodes", json_body=_create()).status_code == 201
        check = {"kind": "cpu", "storage_id": "vol-1", "options": {"subnet": "subnet-00ff", "image": "b"}}
        assert h.post("/infra/nodes/check", json_body=check).status_code == 200
    created, checked = plugin.requests
    assert created.options == {"subnet": "subnet-00ff"}
    assert isinstance(checked, NodeCheckRequest)
    assert (checked.kind, checked.storage_id, checked.options["image"]) == ("cpu", "vol-1", "b")


def test_a_provider_without_options_refuses_any() -> None:
    plugin = _Provider()
    plugin.nodes = NodeCapabilities(types=["t"])
    with PluginHarness(plugin, plugin_id="facts") as h:
        assert h.post("/infra/nodes", json_body=_create(options={})).status_code == 201
        assert h.post("/infra/nodes", json_body=_create()).status_code == 400
        assert h.post("/infra/nodes/check", json_body=None).status_code == 200


def test_the_declaration_refuses_options_and_intents_the_contract_does_not_define() -> None:
    plugin = _Provider()

    def problems(nodes: NodeCapabilities) -> list[str]:
        return capabilities_problems(plugin, CapabilitiesResponse(provider="facts", display_name="F", nodes=nodes))

    page = CreatePage(intents=["like_node", "for_plugin"])
    assert problems(NodeCapabilities(options=list(_OPTIONS), create_page=page)) == []
    assert problems(NodeCapabilities(create_page=CreatePage())) == []
    secret = FormField(key="key", label="Key", kind="secret", secret=True)
    assert len(problems(NodeCapabilities(options=[secret]))) == 1, "an option is stored on the node and shown"
    assert len(problems(NodeCapabilities(options=[FormField(key="image", label="Image", kind="select")]))) == 1
    assert len(problems(NodeCapabilities(options=[FormField(key="a", label="A", pattern="(")]))) == 1
    assert len(problems(NodeCapabilities(options=[_OPTIONS[0], _OPTIONS[0]]))) == 1
    twice = CreatePage(intents=["like_node", "like_node"])
    assert len(problems(NodeCapabilities(create_page=twice))) == 1
    assert len(problems(NodeCapabilities(create_page=CreatePage.from_dict({"intents": ["like_node"]})))) == 0
    unknown = CreatePage(intents=cast(Any, ["teleport"]))
    assert len(problems(NodeCapabilities(create_page=unknown))) == 1


def test_the_create_page_and_options_travel_in_the_node_capabilities() -> None:
    nodes = NodeCapabilities(options=list(_OPTIONS), create_page=CreatePage(intents=["like_node"]))
    assert NodeCapabilities.from_dict(nodes.to_dict()) == nodes
    assert "create_page" not in NodeCapabilities().to_dict(), "no key: the provider has no create page"
    read = NodeCapabilities.from_dict({"create_page": {"intents": ["like_node", "teleport"]}})
    assert read.create_page == CreatePage(intents=["like_node"])


# ── Check levels ─────────────────────────────────────────────────────────────


def test_a_check_has_one_of_three_levels_and_a_remedy_when_blocked() -> None:
    blocked = PreflightCheck(name="quota", level="blocked", detail="No GPU quota.", remedy="Ask for quota.")
    assert blocked.to_dict() == {
        "name": "quota",
        "level": "blocked",
        "detail": "No GPU quota.",
        "remedy": "Ask for quota.",
    }
    assert PreflightCheck.from_dict(blocked.to_dict()) == blocked
    assert PreflightCheck(name="stock").to_dict() == {"name": "stock", "level": "ok", "detail": ""}
    assert PreflightCheck.from_dict({"name": "n"}).level == "ok"
    assert PreflightCheck.from_dict({"name": "n", "level": "Warning"}).level == "warning"
    assert PreflightCheck.from_dict({"name": "n", "level": "severe"}).level == "blocked", "the safe reading"


def test_conformance_holds_a_provider_to_the_three_levels() -> None:
    plugin = _Provider()

    def failures() -> list[str]:
        report = check_provider(plugin, plugin_id="facts", node_options={"subnet": "subnet-00ff"})
        return [c.name for c in report.failures() if c.name.startswith("check:")]

    plugin.checks = [
        PreflightCheck(name="stock"),
        PreflightCheck(name="price", level="warning", detail="Spot is scarce here."),
        PreflightCheck(name="quota", level="blocked", detail="No GPU quota.", remedy="Ask for quota."),
    ]
    assert failures() == []
    plugin.checks = [PreflightCheck(name="quota", level="blocked", detail="No GPU quota.")]
    assert failures() == ["check: every blocked check says what to do (remedy)"]
    plugin.checks = [PreflightCheck(name="quota", level=cast(Any, "error"))]
    assert "check: every check is ok, warning or blocked" in failures()


def test_conformance_creates_a_node_with_the_declared_defaults_or_the_options_given() -> None:
    plugin = _Provider()
    report = check_provider(plugin, plugin_id="facts", create_nodes=True, skip=["routes"])
    assert any(c.name == "lifecycle: POST /infra/nodes answers 201" for c in report.failures()), (
        "the required option has no default"
    )
    plugin = _Provider()
    plugin.created = CreateNodeResponse(
        provider_id="p-1",
        agent_url="http://x:8800",
        hourly_rate=2.0,
        size=NodeSize(vcpus=4),
        rows=[DetailRow(label="Subnet", value="subnet-00ff")],
    )
    report = check_provider(
        plugin, plugin_id="facts", create_nodes=True, node_options={"subnet": "subnet-00ff"}, skip=["routes"]
    )
    names = {c.name for c in report.checks if c.name.startswith("lifecycle")} - {c.name for c in report.failures()}
    assert "lifecycle: the create answer keeps the bounds of its facts and rows" in names
    assert "lifecycle: POST /infra/nodes with an option the provider does not declare answers 400" in names
    created = next(r for r in plugin.requests if isinstance(r, CreateNodeRequest))
    assert created.options == {"subnet": "subnet-00ff"}


# ── Catalog columns ──────────────────────────────────────────────────────────


def test_a_catalog_declares_its_own_columns_and_each_offer_fills_them() -> None:
    catalog = Catalog(
        columns=[CatalogColumn(key="family", label="Family"), CatalogColumn(key="disk_gb", label="Disk", type="num")],
        offers=[Offer(id="a", hourly=1.0, cells={"family": "NC", "disk_gb": 128}), Offer(id="b", cells={})],
    )
    assert catalog_problems(catalog) == []
    assert Catalog.from_dict(catalog.to_dict()) == catalog
    read = Offer.from_dict({"id": "a", "cells": {"family": "NC", "disk_gb": 1.5, "x": None, "y": [1], "z": True}})
    assert read.cells == {"family": "NC", "disk_gb": 1.5}
    assert CatalogColumn.from_dict({"key": "k", "label": "K", "type": "date"}).type == "text"


@pytest.mark.parametrize(
    "catalog",
    [
        Catalog(columns=[CatalogColumn(key=f"c{i}", label="C") for i in range(MAX_DETAIL_ROWS + 1)]),
        Catalog(columns=[CatalogColumn(key="Family", label="Family")]),
        Catalog(columns=[CatalogColumn(key="a", label="A"), CatalogColumn(key="a", label="A")]),
        Catalog(columns=[CatalogColumn(key="a", label="L" * (MAX_ROW_LABEL + 1))]),
        Catalog(columns=[CatalogColumn(key="a", label="")]),
        Catalog(offers=[Offer(id="o", cells={"a": "x"})]),
        Catalog(columns=[CatalogColumn(key="a", label="A", type="num")], offers=[Offer(id="o", cells={"a": "1"})]),
        Catalog(columns=[CatalogColumn(key="a", label="A")], offers=[Offer(id="o", cells={"a": 1})]),
        Catalog(columns=[CatalogColumn(key="a", label="A")], offers=[Offer(id="o", cells={"a": "x" * 121})]),
        Catalog(columns=[CatalogColumn(key="a", label="A")], offers=[Offer(id="o", cells={"a": "x\ty"})]),
        Catalog(offers=[Offer(id="o", hourly=1.0, currency="$")]),
        Catalog(offers=[Offer(id="o", hourly_spot=1.0, currency="")]),
    ],
)
def test_a_catalog_that_breaks_a_bound_is_refused(catalog: Catalog) -> None:
    assert len(catalog_problems(catalog)) == 1
    plugin = _Provider()
    plugin.offers = catalog
    with PluginHarness(plugin, plugin_id="facts") as h:
        r = h.post("/infra/catalog", json_body={"purpose": "gpu_node"})
    assert r.status_code == 502 and "breaks the provider contract" in r.json()["detail"], r.text


def test_an_unpriced_offer_needs_no_currency() -> None:
    assert catalog_problems(Catalog(offers=[Offer(id="o", currency="")])) == []
