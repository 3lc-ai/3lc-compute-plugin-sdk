# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The provider contract: tolerant wire types, operations that follow the class, and typed errors."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from litestar.exceptions import HTTPException

from tlc_plugin_sdk.connections import ConnectionBinding, CredentialUnavailable
from tlc_plugin_sdk.contract import HubPlugin
from tlc_plugin_sdk.harness import PluginHarness
from tlc_plugin_sdk.infrastructure import (
    CONNECTION_OPERATIONS,
    CONTRACT_GENERATION,
    DEPLOYMENT_NODES_OPTION,
    NODE_OPERATIONS,
    OPERATIONS,
    AccessMethod,
    AccountSchema,
    Address,
    CapabilitiesResponse,
    Catalog,
    CatalogFacet,
    CatalogRequest,
    Conflict,
    ConnectionVerification,
    CreateNodeRequest,
    CreateNodeResponse,
    CredentialExpired,
    DeploymentCapabilities,
    DeploymentPrepared,
    DeploymentProvider,
    DeploymentRequest,
    DeploymentResponse,
    DnsFacet,
    DnsRecord,
    ErrorAnswer,
    FormField,
    GrantObservation,
    GrantUpdate,
    InfrastructurePlugin,
    InvalidRequest,
    NodeCapabilities,
    NodeProvider,
    NodeStateResponse,
    NotConfigured,
    NotFound,
    NotSupported,
    Offer,
    PermissionDenied,
    PermissionOption,
    PermissionSchema,
    PluginSettings,
    ProviderError,
    RateLimited,
    SettingsField,
    StorageFacet,
    StorageLocationSchema,
    VerifyRequest,
    capabilities_problems,
    provided_operations,
)
from tlc_plugin_sdk.infrastructure.errors import ERROR_CODES, scrub
from tlc_plugin_sdk.infrastructure.plugin import settle_permissions
from tlc_plugin_sdk.infrastructure.routes import OPERATION_HANDLERS, answer, error_handlers
from tlc_plugin_sdk.infrastructure.testing import FakeProvider, FakeSettings, connection_headers
from tlc_plugin_sdk.shared.settings import option
from tlc_plugin_sdk.shared.storage_transfer import TransferError

_ERROR_KEYS = {"detail", "code", "remedy", "retry_after_s"}
_AMBIENT = connection_headers(ConnectionBinding("conn-1", "nodes", "AMBIENT"))


def _paths(plugin: InfrastructurePlugin) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for handler in plugin.get_route_handlers():
        for path in handler.paths:
            for method in handler.http_methods:
                if str(method).upper() != "OPTIONS":
                    out.add((str(method).upper(), "/" + str(path).strip("/")))
    return out


# ── Wire types ───────────────────────────────────────────────────────────────


def test_agent_runtime_is_explicit_and_independent_of_hardware() -> None:
    basic = CreateNodeRequest(node_id="n", node_type="large", token="test").to_dict()
    assert "agent_runtime" not in basic
    assert not CreateNodeRequest.from_dict({**basic, "agent_runtime": "false"}).agent_runtime
    for kind in ("cpu", "gpu"):
        wire = {**basic, "kind": kind, "agent_runtime": True}
        assert CreateNodeRequest.from_dict(wire).to_dict() == wire


def test_a_peers_shape_never_raises_and_unknown_keys_are_dropped() -> None:
    caps = CapabilitiesResponse.from_dict({
        "provider": 7,
        "display_name": None,
        "contract": "2",
        "ready": "yes",
        "missing_fields": "nope",
        "account": {"noun": "A", "fields": [{"key": "k", "label": "L", "kind": "weird", "max_length": "x"}, 3]},
        "access_methods": [{"kind": "SECRET", "label": "S", "purposes": ["nodes", "moon"]}],
        "nodes": {"kinds": ["gpu", "quantum"], "pricing": "spot", "type_connections": {"a": None, "b": "c"}},
        "deployments": "no",
        "added_in_a_later_minor": {"x": 1},
    })
    assert caps.provider == "7" and caps.display_name == "" and caps.contract == 2 and caps.ready is True
    assert caps.missing_fields == [] and caps.deployments is None
    assert caps.account is not None and caps.account.fields == [FormField(key="k", label="L")]
    assert caps.access_methods == [AccessMethod(kind="SECRET", label="S", purposes=["nodes"])]
    assert caps.nodes == NodeCapabilities(kinds=["gpu"], type_connections={"b": "c"})
    assert "added_in_a_later_minor" not in caps.to_dict()
    for cls in (CreateNodeRequest, CreateNodeResponse, DeploymentRequest, ConnectionVerification, Catalog):
        assert cls.from_dict(None) == cls.from_dict({}) == cls.from_dict([1, 2])


def test_a_provider_that_says_no_contract_reads_as_generation_zero() -> None:
    assert CONTRACT_GENERATION == 2
    assert CapabilitiesResponse(provider="p", display_name="P").to_dict()["contract"] == 2
    assert CapabilitiesResponse.from_dict({"provider": "p", "node_types": ["a"], "facets": []}).contract == 0


def test_a_key_whose_presence_carries_meaning_is_omitted_when_unset() -> None:
    caps = CapabilitiesResponse(provider="p", display_name="P").to_dict()
    assert {"account", "host", "nodes", "deployments", "storage"}.isdisjoint(caps)
    assert caps["permissions"] == {"options": [], "node_storage": "never", "node_storage_option": ""}, (
        "no storage schema: storage rules are not a thing here"
    )
    offer = Offer(id="a").to_dict()
    assert "hourly" not in offer and "available" not in offer and offer["gpu_count"] == 0
    assert CreateNodeResponse(provider_id="p").to_dict() == {"provider_id": "p", "storage_access": "none"}
    assert ErrorAnswer(detail="d").to_dict() == {
        "detail": "d",
        "code": "provider_error",
        "remedy": "",
        "retry_after_s": None,
    }


def test_an_unreadable_status_reads_as_the_safe_one() -> None:
    assert GrantObservation.from_dict({"status": "COMPLETE!"}).status == "failed"
    assert GrantUpdate.from_dict({}).status == "failed"
    assert DeploymentPrepared.from_dict({"state": "done"}).state == "failed"
    assert DnsRecord.from_dict({"name": "a", "type": "MX"}).type == "TXT"
    assert Address.from_dict({"value": "x"}).type == "hostname"
    assert CatalogRequest.from_dict({}).purpose == "gpu_node"
    assert NodeStateResponse.from_dict({"state": "booting"}).state == "unknown"


def test_a_create_request_carries_kind_location_and_storage_roots() -> None:
    body = {
        "node_id": " n1 ",
        "node_type": "t",
        "token": "tok",
        "kind": "cpu",
        "location": "eu-west-1",
        "pricing": "spot",
        "host_id": "svc-1",
        "idle_ttl_s": "inf",
        "storage_roots": [{"url": "s3://b/p", "access": "read", "role": "scan"}, "junk"],
        "gpu_type": "ignored",
        "flavor": "gpu",
    }
    req = CreateNodeRequest.from_dict(body)
    assert (req.node_id, req.kind, req.location, req.pricing, req.host_id) == (
        "n1",
        "cpu",
        "eu-west-1",
        "spot",
        "svc-1",
    )
    assert req.idle_ttl_s == 1800.0
    assert [(r.url, r.access, r.role) for r in req.storage_roots] == [("s3://b/p", "read", "scan")]
    wire = req.to_dict()
    assert "flavor" not in wire and "workspace" not in wire and "gpu_type" not in wire
    assert CreateNodeRequest.from_dict(wire) == req
    assert CreateNodeRequest.from_dict({}).kind == "gpu" and CreateNodeRequest.from_dict({}).pricing == ""


@pytest.mark.parametrize(
    ("body", "named"),
    [
        ({"kind": "quantum"}, "'gpu', 'cpu'"),
        ({"pricing": "free"}, "'on_demand', 'spot'"),
        ({"storage_roots": [{"url": "s3://b", "access": "write"}]}, "'read', 'read_write'"),
        ({"storage_roots": [{"url": "s3://b", "role": "cache"}]}, "'project_root', 'scan', 'data'"),
    ],
)
def test_a_create_request_refuses_an_unknown_enum_value(body: dict[str, Any], named: str) -> None:
    with pytest.raises(InvalidRequest) as raised:
        CreateNodeRequest.from_dict(body)
    assert named in raised.value.remedy


def test_a_deployment_request_refuses_an_unknown_mode_and_a_response_stays_tolerant() -> None:
    with pytest.raises(InvalidRequest, match="mode"):
        DeploymentRequest.from_dict({"deployment_id": "d", "name": "n", "bootstrap": {}, "mode": "partial"})
    assert DeploymentRequest.from_dict({"deployment_id": "d", "name": "n", "bootstrap": {}}).mode == "full"
    assert CreateNodeResponse.from_dict({"provider_id": "p", "storage_access": "telepathy"}).storage_access == "none"
    assert CreateNodeRequest.from_dict({"idle_ttl_s": 0}).idle_ttl_s == 0.0, "zero or less means never"


def test_a_bootstrap_token_is_never_in_a_repr() -> None:
    request = DeploymentRequest.from_dict({
        "deployment_id": "d",
        "name": "D",
        "bootstrap": {"record_id": "r", "token": "tok-1"},
    })
    assert request.bootstrap.token == "tok-1" and "tok-1" not in repr(request)


def test_an_object_or_a_list_in_a_string_field_reads_as_the_default() -> None:
    request = CreateNodeRequest.from_dict({
        "node_id": {"a": 1},
        "node_type": ["t"],
        "token": "tok",
        "env": {"A": "1", "B": {"nested": True}, "C": [1], "D": 2},
        "storage_id": ["x"],
    })
    assert request.node_id == "" and request.node_type == "" and request.storage_id == ""
    assert request.env == {"A": "1", "D": "2"}
    field = FormField.from_dict({"key": {"k": 1}, "label": ["L"], "kind": "text"})
    assert field.key == "" and field.label == ""
    assert DeploymentRequest.from_dict({"deployment_id": "d", "name": "n", "compute_spec": {"x": 1}}).compute_spec == ""


def test_node_tokens_and_service_environments_are_never_in_a_repr() -> None:
    env = {"TLC_API_KEY": "env-secret-1"}
    node = CreateNodeRequest.from_dict({"node_id": "n", "node_type": "t", "token": "node-tok-1", "env": env})
    created = CreateNodeResponse.from_dict({"provider_id": "p", "token": "agent-tok-1"})
    deployment = DeploymentRequest.from_dict({"deployment_id": "d", "name": "D", "bootstrap": {}, "env": env})
    assert node.token == "node-tok-1" and node.env == env and created.token == "agent-tok-1"
    assert deployment.env == env
    for value, secret in ((node, "node-tok-1"), (node, "env-secret-1"), (created, "agent-tok-1")):
        assert secret not in repr(value)
    assert "env-secret-1" not in repr(deployment)


def test_a_settings_field_becomes_a_form_field_prompt() -> None:
    described = SettingsField(key="api_key", label="API key", secret=True, help="Where it is", placeholder="rp_…")
    field = FormField.from_settings(described)
    assert (field.kind, field.secret, field.example, field.help) == ("secret", True, "rp_…", "Where it is")
    assert FormField.from_settings(SettingsField(key="region", label="Region")).kind == "text"


# ── Operations follow the class ──────────────────────────────────────────────


class _Bare(InfrastructurePlugin):
    def get_ui_fragment(self) -> str:
        return ""

    def capabilities(self) -> CapabilitiesResponse:
        return CapabilitiesResponse(provider="bare", display_name="Bare", ready=True)


class _Nodes(InfrastructurePlugin, NodeProvider):
    """The smallest node provider: the three abstract methods and nothing else."""

    exc: BaseException | None = None

    def get_ui_fragment(self) -> str:
        return ""

    def capabilities(self) -> CapabilitiesResponse:
        return CapabilitiesResponse(
            provider="nodes", display_name="Nodes", ready=True, nodes=NodeCapabilities(types=["t"])
        )

    def create_node(self, request: CreateNodeRequest) -> CreateNodeResponse:
        if self.exc is not None:
            raise self.exc
        return CreateNodeResponse(provider_id=f"p-{request.node_id}", agent_url="http://x:8800")

    def node_state(self, provider_id: str) -> NodeStateResponse:
        if self.exc is not None:
            raise self.exc
        return NodeStateResponse(state="running" if provider_id.startswith("p-") else "gone")

    def delete_node(self, provider_id: str) -> NodeStateResponse:
        return NodeStateResponse(state="terminated")

    def secret_values(self) -> list[str]:
        return ["hunter2", ""]


def test_a_plugin_with_no_group_serves_capabilities_alone() -> None:
    assert _paths(_Bare()) == {("GET", "/infra/capabilities")}
    assert provided_operations(_Bare()) == []
    with PluginHarness(_Bare(), plugin_id="bare") as h:
        caps = h.get("/infra/capabilities").json()
        assert caps["operations"] == [] and caps["contract"] == 2
        assert h.post("/infra/nodes", json_body={}).status_code == 404, "an operation not provided has no route"
        assert h.get("/infra/storage").status_code == 404
        assert h.post("/infra/connection/verify", json_body={}).status_code == 404


def test_a_node_provider_serves_its_three_routes_and_lists_only_what_it_wrote() -> None:
    assert provided_operations(_Nodes()) == ["node.create", "node.state", "node.delete"]
    assert _paths(_Nodes()) == {
        ("GET", "/infra/capabilities"),
        ("POST", "/infra/nodes"),
        ("GET", "/infra/nodes/{provider_id:str}"),
        ("DELETE", "/infra/nodes/{provider_id:str}"),
    }

    class Checking(_Nodes):
        def check_node(self, request: Any) -> Any:
            raise NotImplementedError

        def verify_connection(self, request: VerifyRequest) -> ConnectionVerification:
            return ConnectionVerification(identity="me", account={})

    assert provided_operations(Checking()) == [
        "connection.verify",
        "node.create",
        "node.state",
        "node.delete",
        "node.check",
    ]
    assert _paths(Checking()) - _paths(_Nodes()) == {
        ("POST", "/infra/connection/verify"),
        ("POST", "/infra/nodes/check"),
    }


def test_every_operation_has_a_route_builder_and_the_fake_provides_them_all() -> None:
    assert set(OPERATION_HANDLERS) == set(OPERATIONS)
    fake = FakeProvider()
    assert provided_operations(fake) == list(OPERATIONS)
    assert fake.operations() == provided_operations(fake)
    for group in (NodeProvider, DeploymentProvider, StorageFacet, CatalogFacet, DnsFacet):
        assert isinstance(fake, group)
    paths = _paths(fake)
    assert len(paths) == len({(m, p) for m, p in paths})
    for expected in (
        ("POST", "/infra/connection/grant"),
        ("POST", "/infra/connection/grant/update"),
        ("POST", "/infra/connection/verify"),
        ("GET", "/infra/connection/node-access"),
        ("POST", "/infra/connection/node-access"),
        ("GET", "/infra/storage/candidates"),
        ("POST", "/infra/nodes/check"),
        ("POST", "/infra/catalog"),
        ("GET", "/infra/catalog/locations"),
        ("POST", "/infra/deployments/options"),
        ("POST", "/infra/deployments/check"),
        ("POST", "/infra/deployments/prepare"),
        ("POST", "/infra/deployments"),
        ("GET", "/infra/deployments"),
        ("GET", "/infra/deployments/{provider_id:str}"),
        ("DELETE", "/infra/deployments/{provider_id:str}"),
        ("POST", "/infra/deployments/{provider_id:str}/retain"),
        ("POST", "/infra/deployments/sweep"),
        ("GET", "/infra/dns/records"),
        ("POST", "/infra/dns/changes"),
        ("GET", "/settings"),
        ("POST", "/settings"),
    ):
        assert expected in paths, expected
    assert not {p for _, p in paths if "gpu-catalog" in p or "preflight" in p or "login" in p or "role-setup" in p}


def test_node_type_connections_round_trip_and_keep_only_named_string_entries() -> None:
    assert NodeCapabilities().to_dict()["type_connections"] == {}
    wire = CapabilitiesResponse(
        provider="p", display_name="P", nodes=NodeCapabilities(type_connections={"box": "conn-1"})
    ).to_dict()
    assert wire["nodes"]["type_connections"] == {"box": "conn-1"}
    read = CapabilitiesResponse.from_dict(wire).nodes
    assert read is not None and read.type_connections == {"box": "conn-1"}
    tolerant = NodeCapabilities.from_dict({"type_connections": {"a": 1, "": "x", "b": " c ", "d": None}})
    assert tolerant.type_connections == {"b": "c"}
    assert NodeCapabilities.from_dict({"type_connections": ["x"]}).type_connections == {}


def test_the_sdk_fills_operations_and_storage_over_what_the_author_set(tmp_path: Path) -> None:
    class Overwriting(_Nodes):
        def capabilities(self) -> CapabilitiesResponse:
            caps = super().capabilities()
            caps.operations = ["deployment.create", "made.up"]
            return caps

    with PluginHarness(Overwriting(), plugin_id="nodes", config_root=tmp_path) as h:
        caps = h.get("/infra/capabilities").json()
    assert caps["operations"] == ["node.create", "node.state", "node.delete"]
    assert "storage" not in caps


def test_node_diagnostics_is_listed_only_when_written_and_the_plain_state_answers_otherwise() -> None:
    with PluginHarness(_Nodes(), plugin_id="nodes") as h:
        assert "node.diagnostics" not in h.get("/infra/capabilities").json()["operations"]
        assert h.get("/infra/nodes/p-1?diagnostics=true").json() == {"state": "running"}


# ── Capabilities are validated before they are answered ──────────────────────


_STORAGE = StorageLocationSchema(scheme="s3", example="s3://b/p", pattern=r"^s3://.+$")


def _valid() -> CapabilitiesResponse:
    return CapabilitiesResponse(
        provider="nodes",
        display_name="Nodes",
        account=AccountSchema(noun="A", fields=[FormField(key="account_id", label="Id")]),
        access_methods=[AccessMethod(kind="KEYLESS", label="K", fields=[FormField(key="role_name", label="R")])],
        nodes=NodeCapabilities(),
    )


def test_a_valid_declaration_has_no_problems() -> None:
    assert capabilities_problems(_Nodes(), _valid()) == []


@pytest.mark.parametrize(
    ("spoil", "says"),
    [
        (lambda c: setattr(c, "provider", "Not A Slug"), "provider"),
        (lambda c: setattr(c, "contract", 1), "contract"),
        (lambda c: c.account.fields.append(FormField(key="account_id", label="Again")), "listed twice"),
        (lambda c: c.account.fields.append(FormField(key="Bad-Key", label="B")), "does not match"),
        (lambda c: c.account.defaults.append(FormField(key="account_id", label="D")), "both a field and a default"),
        (lambda c: c.access_methods[0].fields.append(FormField(key="account_id", label="X")), "also an account field"),
        (
            lambda c: c.access_methods[0].fields.append(FormField(key="k", label="K", secret=True)),
            "secret true exactly",
        ),
        (
            lambda c: c.access_methods[0].fields.append(FormField(key="k", label="K", kind="secret")),
            "secret true exactly",
        ),
        (lambda c: c.access_methods[0].fields.append(FormField(key="k", label="K", max_length=0)), "max_length"),
        (lambda c: c.access_methods.append(AccessMethod(kind="KEYLESS", label="Again")), "more than one access method"),
        (
            lambda c: (
                setattr(c.access_methods[0], "preferred", True),
                c.access_methods.append(AccessMethod(kind="AMBIENT", label="A", preferred=True)),
            ),
            "more than one is preferred",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[
                        PermissionOption(key="o", label="O", purpose="nodes"),
                        PermissionOption(key="o", label="O2", purpose="nodes"),
                    ]
                ),
            ),
            "listed twice",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[PermissionOption(key="o", label="O", purpose="nodes", enforcement="operations")]
                ),
            ),
            "enforced by operations and lists none",
        ),
        (
            lambda c: setattr(c, "permissions", PermissionSchema(storage=_STORAGE, node_storage="option")),
            "must name an option",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(storage=_STORAGE, node_storage="option", node_storage_option="missing"),
            ),
            "not a declared grant option",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[
                        PermissionOption(
                            key="o", label="O", purpose="nodes", operations=["node.create"], enforcement="operations"
                        )
                    ],
                    storage=_STORAGE,
                    node_storage="option",
                    node_storage_option="o",
                ),
            ),
            "not a declared grant option",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[PermissionOption(key="o", label="O", purpose="nodes")],
                    storage=_STORAGE,
                    node_storage="always",
                    node_storage_option="o",
                ),
            ),
            "must be empty unless",
        ),
        (lambda c: setattr(c, "permissions", PermissionSchema(node_storage="always")), "needs a storage schema"),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[
                        PermissionOption(key="a", label="A", purpose="nodes", operations=list(NODE_OPERATIONS)),
                        PermissionOption(key="b", label="B", purpose="nodes", operations=list(NODE_OPERATIONS)),
                    ]
                ),
            ),
            "node.create may be listed by one option only, and more than one lists it: ['a', 'b']",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[
                        PermissionOption(
                            key="o", label="O", purpose="storage", operations=["storage.lst"], enforcement="operations"
                        )
                    ]
                ),
            ),
            "the Config Service does not allow on a Connection: ['storage.lst']",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[
                        PermissionOption(
                            key="a",
                            label="A",
                            purpose="storage",
                            operations=["storage.discover"],
                            enforcement="operations",
                        ),
                        PermissionOption(key="b", label="B", purpose="storage", operations=["storage.discover"]),
                    ]
                ),
            ),
            "storage.discover may be listed by one option only, and more than one lists it: ['a', 'b']",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[
                        PermissionOption(
                            key="start", label="S", purpose="deployments", operations=list(NODE_OPERATIONS)
                        )
                    ],
                    storage=_STORAGE,
                    node_storage="option",
                    node_storage_option="start",
                ),
            ),
            "'start' must be an option of purpose 'nodes' that does not enable node.create",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[
                        PermissionOption(key="start", label="S", purpose="nodes", operations=list(NODE_OPERATIONS))
                    ],
                    storage=_STORAGE,
                    node_storage="option",
                    node_storage_option="start",
                ),
            ),
            "'start' must be an option of purpose 'nodes' that does not enable node.create",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[PermissionOption(key="ingress", label="I", purpose="deployments")],
                    storage=_STORAGE,
                    node_storage="option",
                    node_storage_option="ingress",
                ),
            ),
            "'ingress' must be an option of purpose 'nodes' that does not enable node.create",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[PermissionOption(key="a", label="A", purpose="nodes", operations=["node.create"])]
                ),
            ),
            "lets nodes be started and must list node.create, node.describe, node.terminate",
        ),
        (
            lambda c: setattr(
                c,
                "permissions",
                PermissionSchema(
                    options=[PermissionOption(key=DEPLOYMENT_NODES_OPTION, label="A", purpose="deployments")]
                ),
            ),
            "'deployments_start_nodes' lets nodes be started and must list",
        ),
        (lambda c: setattr(c, "nodes", None), "nodes must be set exactly"),
        (
            lambda c: setattr(c, "deployments", DeploymentCapabilities(certificate="machine")),
            "deployments must be set exactly",
        ),
    ],
)
def test_a_declaration_that_breaks_a_rule_is_named_and_never_answered(spoil: Any, says: str, tmp_path: Path) -> None:
    caps = _valid()
    spoil(caps)
    problems = capabilities_problems(_Nodes(), caps)
    assert any(says in p for p in problems), problems

    class Spoiled(_Nodes):
        def capabilities(self) -> CapabilitiesResponse:
            return caps

    with PluginHarness(Spoiled(), plugin_id="nodes", config_root=tmp_path) as h:
        r = h.get("/infra/capabilities")
    assert r.status_code == 502 and r.json()["code"] == "provider_error"
    assert says in r.json()["detail"] and r.json()["remedy"]


@pytest.mark.parametrize("misspelt", ["operation", "Grant", "", "grants"])
def test_a_misspelt_enforcement_is_refused_not_read_as_the_default(misspelt: str, tmp_path: Path) -> None:
    caps = _valid()
    option = PermissionOption(key="o", label="O", purpose="nodes", operations=["storage.list"])
    option.enforcement = misspelt  # type: ignore[assignment]
    caps.permissions = PermissionSchema(options=[option])
    problems = capabilities_problems(_Nodes(), caps)
    assert problems == [
        f"permissions.options: option 'o' has enforcement {misspelt!r}, not one of grant, operations"
    ], problems

    class Spoiled(_Nodes):
        def capabilities(self) -> CapabilitiesResponse:
            return caps

    with PluginHarness(Spoiled(), plugin_id="nodes", config_root=tmp_path) as h:
        r = h.get("/infra/capabilities")
    assert r.status_code == 502, r.text


@pytest.mark.parametrize("misspelt", ["allways", "Always", "", "options"])
def test_a_misspelt_node_storage_is_refused_not_read_as_the_default(misspelt: str, tmp_path: Path) -> None:
    caps = _valid()
    caps.permissions = PermissionSchema(storage=_STORAGE)
    caps.permissions.node_storage = misspelt  # type: ignore[assignment]
    problems = capabilities_problems(_Nodes(), caps)
    assert problems == [f"permissions.node_storage: {misspelt!r} is not one of never, always, option"], problems

    class Spoiled(_Nodes):
        def capabilities(self) -> CapabilitiesResponse:
            return caps

    with PluginHarness(Spoiled(), plugin_id="nodes", config_root=tmp_path) as h:
        r = h.get("/infra/capabilities")
    assert r.status_code == 502, r.text


@pytest.mark.parametrize("operation", CONNECTION_OPERATIONS)
def test_an_option_enforced_by_operations_may_list_any_connection_operation(operation: str) -> None:
    caps = _valid()
    caps.permissions = PermissionSchema(
        options=[
            PermissionOption(
                key="o",
                label="O",
                purpose="nodes",
                operations=list(NODE_OPERATIONS) if operation in NODE_OPERATIONS else [operation],
                enforcement="operations",
            )
        ]
    )
    assert capabilities_problems(_Nodes(), caps) == []


@pytest.mark.parametrize("operation", ["node.state", "node.delete", "catalog", "connection.verify", "storage"])
def test_an_option_enforced_by_operations_may_not_list_a_provider_operation(operation: str) -> None:
    caps = _valid()
    caps.permissions = PermissionSchema(
        options=[
            PermissionOption(key="o", label="O", purpose="nodes", operations=[operation], enforcement="operations")
        ]
    )
    assert capabilities_problems(_Nodes(), caps) == [
        "permissions.options: option 'o' is enforced by operations and lists operations the Config Service does "
        f"not allow on a Connection: [{operation!r}]"
    ]


def test_two_options_that_each_list_only_node_create_are_one_problem() -> None:
    caps = _valid()
    caps.permissions = PermissionSchema(
        options=[
            PermissionOption(key="a", label="A", purpose="nodes", operations=["node.create"]),
            PermissionOption(key="b", label="B", purpose="nodes", operations=["node.create"], enforcement="operations"),
        ]
    )
    assert capabilities_problems(_Nodes(), caps) == [
        "permissions.options: node.create may be listed by one option only, and more than one lists it: ['a', 'b']"
    ]


def test_grant_options_may_share_an_operation_other_than_node_create() -> None:
    caps = _valid()
    caps.permissions = PermissionSchema(
        options=[
            PermissionOption(key="a", label="A", purpose="storage", operations=["storage.discover"]),
            PermissionOption(key="b", label="B", purpose="storage", operations=["storage.discover", "storage.list"]),
        ]
    )
    assert capabilities_problems(_Nodes(), caps) == []


def test_node_storage_declared_by_an_option_or_always_is_valid() -> None:
    caps = _valid()
    caps.permissions = PermissionSchema(
        options=[PermissionOption(key="node_storage", label="Nodes reach storage", purpose="nodes", default=True)],
        storage=_STORAGE,
        node_storage="option",
        node_storage_option="node_storage",
    )
    assert capabilities_problems(_Nodes(), caps) == []
    caps.permissions = PermissionSchema(storage=_STORAGE, node_storage="always")
    assert capabilities_problems(_Nodes(), caps) == []


def test_node_storage_needs_a_node_provider() -> None:
    caps = CapabilitiesResponse(
        provider="bare", display_name="Bare", permissions=PermissionSchema(storage=_STORAGE, node_storage="always")
    )
    problems = capabilities_problems(_Bare(), caps)
    assert problems == ["permissions.node_storage: 'always' needs the class to be a NodeProvider"]


def test_permission_enforcement_and_node_storage_round_trip_and_an_unreadable_value_reads_as_the_default() -> None:
    option = PermissionOption(key="o", label="O", purpose="nodes", operations=["node.create"], enforcement="operations")
    assert PermissionOption.from_dict(option.to_dict()) == option
    assert PermissionOption.from_dict({"key": "o", "label": "O", "purpose": "nodes"}).enforcement == "grant"
    assert PermissionOption.from_dict({"key": "o", "enforcement": "someone"}).enforcement == "grant"
    schema = PermissionSchema(storage=_STORAGE, node_storage="option", node_storage_option="o")
    assert PermissionSchema.from_dict(schema.to_dict()) == schema
    assert PermissionSchema.from_dict({"node_storage": "sometimes"}).node_storage == "never"


def test_the_words_a_provider_gives_the_form_round_trip_and_default_to_empty() -> None:
    method = AccessMethod(kind="KEYLESS", label="Grant", grants=True, setup_title="Grant access in Azure")
    assert AccessMethod.from_dict(method.to_dict()) == method
    assert AccessMethod.from_dict({"kind": "KEYLESS", "label": "Grant"}).setup_title == ""
    storage = StorageLocationSchema(scheme="abfss", example="", pattern="", container_noun="containers")
    assert StorageLocationSchema.from_dict(storage.to_dict()) == storage
    assert StorageLocationSchema.from_dict({"scheme": "s3", "example": "", "pattern": ""}).container_noun == ""
    assert StorageLocationSchema.from_dict({"scheme": "s3", "container_noun": None}).container_noun == ""


# ── The SDK supplies the option that lets a deployment start its own nodes ──


class _NodesAndDeployments(_Nodes, DeploymentProvider):
    options: tuple[PermissionOption, ...] = ()

    def capabilities(self) -> CapabilitiesResponse:
        return CapabilitiesResponse(
            provider="nodes",
            display_name="Nodes",
            ready=True,
            permissions=PermissionSchema(options=list(self.options)),
            nodes=NodeCapabilities(types=["t"]),
            deployments=DeploymentCapabilities(certificate="machine"),
        )

    def create_deployment(self, request: DeploymentRequest) -> DeploymentResponse:
        raise NotImplementedError

    def deployment_state(self, provider_id: str, *, diagnostics: str = "") -> NodeStateResponse:
        raise NotImplementedError

    def delete_deployment(self, provider_id: str) -> NodeStateResponse:
        raise NotImplementedError


def _served_options(plugin: InfrastructurePlugin, tmp_path: Path) -> list[PermissionOption]:
    with PluginHarness(plugin, plugin_id="nodes", config_root=tmp_path) as h:
        r = h.get("/infra/capabilities")
    assert r.status_code == 200, r.text
    return CapabilitiesResponse.from_dict(r.json()).permissions.options


def test_a_provider_of_nodes_and_deployments_gets_the_deployment_nodes_option_enforced_by_operations(
    tmp_path: Path,
) -> None:
    plugin = _NodesAndDeployments()
    plugin.options = (PermissionOption(key="allow_diagnostics", label="Diagnostics", purpose="deployments"),)
    options = _served_options(plugin, tmp_path)
    assert [o.key for o in options] == ["allow_diagnostics", DEPLOYMENT_NODES_OPTION]
    supplied = options[-1]
    assert supplied == PermissionOption(
        key="deployments_start_nodes",
        label="Deployments start their own nodes",
        purpose="deployments",
        help=(
            "A deployment created through this Connection starts, checks and stops its nodes through it. "
            "Off, no node is started through this Connection at all, by a deployment or a host."
        ),
        default=True,
        operations=["node.create", "node.describe", "node.terminate"],
        enforcement="operations",
    )
    assert tuple(supplied.operations) == NODE_OPERATIONS


def test_a_provider_that_declares_its_own_node_option_keeps_it_and_gets_none(tmp_path: Path) -> None:
    own = PermissionOption(
        key="deployments_start_nodes",
        label="Deployments start their own GPU nodes",
        purpose="deployments",
        default=True,
        operations=list(NODE_OPERATIONS),
    )
    plugin = _NodesAndDeployments()
    plugin.options = (own,)
    assert _served_options(plugin, tmp_path) == [own]


def test_an_option_with_the_standard_key_that_starts_no_nodes_is_refused_not_doubled(tmp_path: Path) -> None:
    plugin = _NodesAndDeployments()
    plugin.options = (PermissionOption(key=DEPLOYMENT_NODES_OPTION, label="Something else", purpose="deployments"),)
    caps = plugin.capabilities()
    settle_permissions(plugin, caps)
    assert [o.key for o in caps.permissions.options] == [DEPLOYMENT_NODES_OPTION]
    with PluginHarness(plugin, plugin_id="nodes", config_root=tmp_path) as h:
        r = h.get("/infra/capabilities")
    assert r.status_code == 502
    assert "'deployments_start_nodes' lets nodes be started and must list" in r.json()["detail"]
    assert "listed twice" not in r.json()["detail"]


def test_a_provider_of_nodes_alone_gets_no_deployment_nodes_option(tmp_path: Path) -> None:
    assert _served_options(_Nodes(), tmp_path) == []


def test_the_supplied_option_is_served_once_when_the_plugin_answers_the_same_declaration(tmp_path: Path) -> None:
    caps = _NodesAndDeployments().capabilities()
    declared = caps.permissions

    class Cached(_NodesAndDeployments):
        def capabilities(self) -> CapabilitiesResponse:
            return caps

    with PluginHarness(Cached(), plugin_id="nodes", config_root=tmp_path) as h:
        first = h.get("/infra/capabilities").json()
        second = h.get("/infra/capabilities").json()
    assert first == second
    assert [o["key"] for o in second["permissions"]["options"]] == [DEPLOYMENT_NODES_OPTION]
    assert declared.options == [], "the declared schema is replaced, never changed"


def test_readiness_comes_from_the_settings_layer_as_form_fields(tmp_path: Path) -> None:
    class WithSettings(_Nodes):
        settings = PluginSettings(FakeSettings, "nodes")

        def capabilities(self) -> CapabilitiesResponse:
            return CapabilitiesResponse(
                provider="nodes", display_name="N", nodes=NodeCapabilities(), **self.readiness()
            )

    assert _Nodes().readiness() == {"ready": True, "missing_fields": []}
    with PluginHarness(WithSettings(), plugin_id="nodes", config_root=tmp_path) as h:
        caps = h.get("/infra/capabilities").json()
        assert caps["ready"] is False
        assert [(f["key"], f["kind"], f["secret"]) for f in caps["missing_fields"]] == [("api_key", "secret", True)]
        h.post("/settings", json_body={"api_key": "hunter2-key"})
        caps = h.get("/infra/capabilities").json()
        assert caps["ready"] is True and caps["missing_fields"] == []
        assert h.get("/settings", headers=_AMBIENT).status_code == 400, "settings are never sent a Connection"


@pytest.mark.parametrize(
    ("requires_connection", "account_key", "ready"),
    [
        (True, "api_key", True),
        (False, "api_key", False),
        (True, "account_id", False),
    ],
    ids=["the-connection-carries-it", "no-connection-required", "a-setting-that-matters-without-a-connection"],
)
def test_an_account_setting_the_connection_carries_does_not_keep_a_provider_not_ready(
    tmp_path: Path, requires_connection: bool, account_key: str, ready: bool
) -> None:
    class FromConnection(_Nodes):
        settings = PluginSettings(FakeSettings, "nodes")

        def capabilities(self) -> CapabilitiesResponse:
            return CapabilitiesResponse(
                provider="nodes",
                display_name="N",
                requires_connection=requires_connection,
                account=AccountSchema(noun="A", fields=[FormField(key=account_key, label="Key")]),
                access_methods=[AccessMethod(kind="SECRET", label="S")],
                nodes=NodeCapabilities(),
                **self.readiness(),
            )

    with PluginHarness(FromConnection(), plugin_id="nodes", config_root=tmp_path) as h:
        caps = CapabilitiesResponse.from_dict(h.get("/infra/capabilities").json())
    assert caps.ready is ready
    assert [(f.key, f.required) for f in caps.missing_fields] == [("api_key", not ready)], "still listed, as optional"


# ── Typed errors ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("exc", "status", "code"),
    [
        (ProviderError("upstream said no"), 502, "provider_error"),
        (InvalidRequest("bad id"), 400, "invalid_request"),
        (PermissionDenied("not allowed to run instances"), 403, "permission_denied"),
        (NotFound("no such node"), 404, "not_found"),
        (NotConfigured("no key"), 409, "not_configured"),
        (Conflict("bucket not empty"), 409, "conflict"),
        (CredentialUnavailable("the role refused"), 424, "credential_unavailable"),
        (CredentialExpired("the session ended"), 424, "credential_expired"),
        (RateLimited("slow down", retry_after_s=3), 429, "rate_limited"),
        (NotSupported("nope"), 501, "not_supported"),
        (TransferError("into itself"), 400, "invalid_request"),
        (ValueError("could not parse the cloud's answer"), 502, "provider_error"),
        (TypeError("wrong type"), 502, "provider_error"),
        (NotImplementedError("later"), 501, "not_supported"),
        (RuntimeError("the cloud exploded"), 502, "provider_error"),
        (KeyError("k"), 502, "provider_error"),
        (HTTPException(status_code=418, detail="teapot"), 418, "provider_error"),
        (HTTPException(status_code=403, detail="no"), 403, "permission_denied"),
    ],
)
def test_what_a_method_raises_answers_its_status_code_and_sentence(exc: BaseException, status: int, code: str) -> None:
    plugin = _Nodes()
    plugin.exc = exc
    with PluginHarness(plugin, plugin_id="nodes") as h:
        r = h.get("/infra/nodes/x")
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == _ERROR_KEYS and body["code"] == code and code in ERROR_CODES
    assert isinstance(body["detail"], str) and body["detail"] != "Internal Server Error"
    assert body["retry_after_s"] == (3 if code == "rate_limited" else None)


def test_detail_and_remedy_are_scrubbed_of_the_plugins_secrets_and_the_requests() -> None:
    plugin = _Nodes()
    plugin.exc = PermissionDenied(
        "key hunter2 may not start tok-123 with a2V5LTE=", remedy="Grant it to hunter2 in the console."
    )
    tls = {"mode": "agent", "certificate": "Y2VydA==", "key": "a2V5LTE="}
    with PluginHarness(plugin, plugin_id="nodes") as h:
        r = h.post("/infra/nodes", json_body={"node_id": "n", "node_type": "t", "token": "tok-123", "agent_tls": tls})
    assert r.status_code == 403
    assert r.json()["detail"] == "key *** may not start *** with ***"
    assert r.json()["remedy"] == "Grant it to *** in the console."
    assert scrub("a bbbb", ["", "bbbb"]) == "a ***"
    assert scrub("ghost t", ["t"]) == "ghost t", "a value too short to be a secret is left alone"


class _ProxiedNodes(_Nodes):
    """A provider whose platform ends TLS in front of the node agent."""

    def capabilities(self) -> CapabilitiesResponse:
        return CapabilitiesResponse(
            provider="nodes",
            display_name="Nodes",
            ready=True,
            nodes=NodeCapabilities(types=["t"], agent_tls="provider"),
        )


_AGENT_TLS = {"mode": "agent", "certificate": "Y2VydA==", "key": "a2V5LTE="}


@pytest.mark.parametrize(
    ("plugin", "tls", "says"),
    [
        (_Nodes(), None, "needs agent_tls"),
        (_Nodes(), {"mode": "provider"}, "mode 'agent', not 'provider'"),
        (_ProxiedNodes(), _AGENT_TLS, "mode 'provider', not 'agent'"),
        (_Nodes(), {"mode": "plain"}, "is not one the contract defines"),
        (_Nodes(), {"mode": "agent", "certificate": "Y2VydA==", "key": ""}, "key is not base64"),
        (_Nodes(), {"mode": "agent", "certificate": "a\nb", "key": "a2V5"}, "certificate is not base64"),
    ],
)
def test_a_node_is_created_only_with_the_agent_tls_the_provider_declares(
    plugin: _Nodes, tls: dict[str, str] | None, says: str
) -> None:
    body: dict[str, Any] = {"node_id": "n", "node_type": "t", "token": "tok-123"}
    if tls is not None:
        body["agent_tls"] = tls
    with PluginHarness(plugin, plugin_id="nodes") as h:
        r = h.post("/infra/nodes", json_body=body)
    assert r.status_code == 400 and r.json()["code"] == "invalid_request" and says in r.json()["detail"], r.text
    assert "a2V5" not in r.text


def test_a_node_is_created_with_the_declared_agent_tls() -> None:
    seen: list[CreateNodeRequest] = []

    class Seeing(_ProxiedNodes):
        def create_node(self, request: CreateNodeRequest) -> CreateNodeResponse:
            seen.append(request)
            return super().create_node(request)

    with PluginHarness(Seeing(), plugin_id="nodes") as h:
        body = {"node_id": "n", "node_type": "t", "token": "tok-123", "agent_tls": {"mode": "provider", "key": "x"}}
        assert h.post("/infra/nodes", json_body=body).status_code == 201
    assert seen[0].agent_tls is not None and seen[0].agent_tls.to_dict() == {"mode": "provider"}
    with PluginHarness(_Nodes(), plugin_id="nodes") as h:
        r = h.post("/infra/nodes", json_body={**body, "agent_tls": _AGENT_TLS})
        assert r.status_code == 201


def test_the_agent_key_is_in_no_repr() -> None:
    request = CreateNodeRequest.from_dict({"node_id": "n", "node_type": "t", "token": "tok", "agent_tls": _AGENT_TLS})
    assert "a2V5LTE=" not in repr(request) and "a2V5LTE=" not in repr(request.agent_tls)
    assert request.to_dict()["agent_tls"] == _AGENT_TLS


def test_the_requests_own_credential_is_scrubbed_from_an_error(tmp_path: Path) -> None:
    class Leaky(FakeProvider):
        def node_state(self, provider_id: str) -> NodeStateResponse:
            from tlc_plugin_sdk.connections import current_credential

            msg = f"the cloud rejected {getattr(current_credential(), 'access_token', '')}"
            raise RuntimeError(msg)

    headers = connection_headers(ConnectionBinding("conn-9", "fake", "KEYLESS", access={"role_name": "r"}))
    with PluginHarness(Leaky(), plugin_id="fake", config_root=tmp_path) as h:
        r = h.get("/infra/nodes/x", headers=headers)
    assert r.status_code == 502 and r.json()["detail"] == "the cloud rejected ***"


def test_describe_error_words_an_unexpected_exception_and_is_still_scrubbed() -> None:
    class Describing(_Nodes):
        def describe_error(self, exc: Exception) -> str:
            if "boom" in str(exc):
                msg = "hook failed"
                raise RuntimeError(msg)
            return "The cloud refused the call with key hunter2." if "arn:" in str(exc) else ""

    plugin = Describing()
    with PluginHarness(plugin, plugin_id="nodes") as h:
        plugin.exc = RuntimeError("AccessDenied for arn:x (request id 42)")
        assert h.get("/infra/nodes/x").json()["detail"] == "The cloud refused the call with key ***."
        plugin.exc = RuntimeError("hunter2 is wrong")
        assert h.get("/infra/nodes/x").json()["detail"] == "*** is wrong", "an empty answer falls back, scrubbed"
        plugin.exc = RuntimeError("boom")
        assert h.get("/infra/nodes/x").json()["detail"] == "boom", "a hook that raises falls back too"
        plugin.exc = ProviderError("worded by the provider: arn:x")
        assert "arn:x" in h.get("/infra/nodes/x").json()["detail"], "a ProviderError keeps its own sentence"
    assert _Nodes().describe_error(RuntimeError("key hunter2")) == "key ***"
    assert _Nodes().describe_error(KeyError()) == "KeyError"


def test_a_value_the_boot_script_refuses_answers_400_and_a_bare_value_error_502() -> None:
    from tlc_plugin_sdk.infrastructure import deployment_boot

    with pytest.raises(deployment_boot.InvalidBootInput) as refused:
        deployment_boot.pin_wheel("s3://b/agent.whl", "not a digest")
    plugin = _Nodes()
    with PluginHarness(plugin, plugin_id="nodes") as h:
        plugin.exc = refused.value
        r = h.get("/infra/nodes/x")
        assert r.status_code == 400 and r.json()["code"] == "invalid_request"
        assert r.json()["detail"] == str(refused.value)
        plugin.exc = ValueError("an unworded fault")
        assert h.get("/infra/nodes/x").status_code == 502


def test_a_malformed_body_is_a_contract_error_too() -> None:
    with PluginHarness(_Nodes(), plugin_id="nodes") as h:
        r = h.call("POST", "/infra/nodes", content=b"{not json", headers={"content-type": "application/json"})
        assert r.status_code == 400 and set(r.json()) == _ERROR_KEYS and r.json()["code"] == "invalid_request"
        r = h.post("/infra/nodes", json_body={"node_type": "t"})
        assert r.status_code == 400 and "node_id" in r.json()["detail"]


def test_a_private_route_answers_the_same_error_body_with_the_handlers() -> None:
    from litestar import get

    class Private(HubPlugin):
        def get_ui_fragment(self) -> str:
            return ""

        def get_route_handlers(self) -> list[Any]:
            plugin = _Nodes()

            def refuse() -> dict[str, Any]:
                msg = "no machine by that name"
                raise NotFound(msg)

            @get("/with", sync_to_thread=True, exception_handlers=error_handlers())
            def with_handlers() -> dict[str, Any]:
                return answer(plugin, refuse)

            @get("/without", sync_to_thread=True)
            def without_handlers() -> dict[str, Any]:
                return answer(plugin, refuse)

            return [with_handlers, without_handlers]

    with PluginHarness(Private(), plugin_id="private") as h:
        assert h.get("/with").json() == {
            "detail": "no machine by that name",
            "code": "not_found",
            "remedy": "",
            "retry_after_s": None,
        }
        plain = h.get("/without")
        assert plain.status_code == 404 and plain.json()["detail"] == "no machine by that name"
        assert plain.json()["extra"]["code"] == "not_found"


def test_a_storage_item_carries_typed_access_and_omits_it_when_unsaid() -> None:
    from tlc_plugin_sdk.infrastructure import StorageAccess, StorageGrant, StorageItem

    item = StorageItem(id="b", access=StorageAccess(browse=True, grants=[StorageGrant(url="s3://b/p", read=True)]))
    wire = item.to_dict()
    assert wire["access"]["grants"] == [{"url": "s3://b/p", "read": True, "write": False, "delete": False}]
    assert StorageItem.from_dict(wire) == item
    assert "access" not in StorageItem(id="b").to_dict()
    assert StorageItem.from_dict({"id": "b", "access": "all"}).access is None


_KEYLESS = connection_headers(ConnectionBinding("conn-9", "fake", "KEYLESS", access={"role_name": "r"}))
_BOGUS_ROOTS = [{"url": "fake://b/p", "role": "bogus"}]


def test_a_request_body_the_contract_refuses_answers_400_on_every_route(tmp_path: Path) -> None:
    with PluginHarness(FakeProvider(), plugin_id="fake", config_root=tmp_path) as h:
        answers = [
            h.post("/infra/connection/verify", json_body={"storage_roots": _BOGUS_ROOTS}, headers=_KEYLESS),
            h.post("/infra/connection/node-access", json_body={"storage_roots": _BOGUS_ROOTS}, headers=_KEYLESS),
            h.get(
                "/infra/connection/node-access",
                params={"storage_roots": json.dumps(_BOGUS_ROOTS)},
                headers=_KEYLESS,
            ),
        ]
    for r in answers:
        assert r.status_code == 400, r.text
        assert r.json()["code"] == "invalid_request" and "bogus" in r.json()["detail"]


_GOOD_BINDING = '{"id":"c","provider":"fake","kind":"AMBIENT"}'


@pytest.mark.parametrize(
    "headers",
    [
        {"x-3lc-connection": "not json"},
        {"x-3lc-connection": "[]"},
        {"x-3lc-connection": '{"id":"c","provider":"fake"}'},
        {"x-3lc-connection": '{"id":"c","provider":"fake","kind":"WISHFUL"}'},
        {"x-3lc-connection": '{"id":"c","provider":"fake","kind":"AMBIENT","account":[]}'},
        {"x-3lc-connection": '{"id":"c","provider":"fake","kind":"AMBIENT","permissions":[]}'},
        {"x-3lc-connection": "[" * 4000 + "]" * 4000},
        {"x-3lc-connection": _GOOD_BINDING, "x-3lc-connection-use": "[]"},
        {"x-3lc-connection": _GOOD_BINDING, "x-3lc-connection-use": '{"resource_id":1}'},
        {"x-3lc-connection": _GOOD_BINDING, "x-3lc-connection-token": "{}"},
    ],
)
def test_a_malformed_connection_header_is_the_hosts_request_error_on_an_infrastructure_route(
    headers: dict[str, str], tmp_path: Path
) -> None:
    with PluginHarness(FakeProvider(), plugin_id="fake", config_root=tmp_path) as h:
        r = h.get("/infra/storage", headers=headers)
    assert r.status_code == 400, r.text
    assert set(r.json()) == _ERROR_KEYS and r.json()["code"] == "invalid_request"


def test_a_grant_update_needs_the_installed_and_pending_objects(tmp_path: Path) -> None:
    with PluginHarness(FakeProvider(), plugin_id="fake", config_root=tmp_path) as h:
        for body in ({"installed": "x"}, {"installed": {}, "pending": []}, {}):
            r = h.post("/infra/connection/grant/update", json_body=body, headers=_KEYLESS)
            assert r.status_code == 400 and r.json()["code"] == "invalid_request", (body, r.text)


def test_a_setting_its_validator_refuses_answers_400(tmp_path: Path) -> None:
    def refuse(value: object) -> str:
        msg = f"'{value}' is not a region"
        raise ValueError(msg)

    @dataclass
    class Strict:
        id: str = "default"
        created: str = ""
        last_run: str = ""
        region: str = option("", validate=refuse)

    class WithStrictSettings(_Nodes):
        settings = PluginSettings(Strict, "nodes")

    with PluginHarness(WithStrictSettings(), plugin_id="nodes", config_root=tmp_path) as h:
        r = h.post("/settings", json_body={"region": "mars"})
    assert r.status_code == 400 and r.json()["code"] == "invalid_request"
    assert r.json()["detail"] == "'mars' is not a region"


def test_a_storage_schema_declares_every_scheme_it_serves_as_scheme_names() -> None:
    def problems(scheme: str, schemes: list[str]) -> list[str]:
        caps = _valid()
        caps.permissions = PermissionSchema(
            storage=StorageLocationSchema(scheme=scheme, example="", pattern="", schemes=schemes)
        )
        return capabilities_problems(_Nodes(), caps)

    assert problems("s3", []) == []
    assert problems("abfss", ["abfss", "abfs"]) == []
    assert problems("abfss", ["abfs"]) == ["permissions.storage: schemes does not list scheme 'abfss'"]
    assert problems("s3", ["s3", "s3"]) == ["permissions.storage: schemes lists a scheme twice"]
    assert problems("s3", ["s3", "abfs://"]) == [
        "permissions.storage: scheme 'abfs://' is not a URL scheme name (lower case, without ://)"
    ]


def test_provider_view_fields_preserve_explicit_declarations() -> None:
    from tlc_plugin_sdk.infrastructure import AccessMethod, FormField, HostIdentity, NodeCapabilities, SettingsField

    prompt = FormField.from_settings(
        SettingsField(key="credential", label="Credential", href="https://example.test/help")
    )
    assert FormField.from_dict(prompt.to_dict()).href == "https://example.test/help"
    method = AccessMethod(kind="KEYLESS", label="Grant", asks_locations=True)
    assert AccessMethod.from_dict(method.to_dict()).asks_locations is True
    assert AccessMethod.from_dict({"kind": "AMBIENT", "label": "Ambient"}).asks_locations is False
    host = HostIdentity(display="Account", principal="host-principal", matches={"scope": "other"})
    assert HostIdentity.from_dict(host.to_dict()).principal == "host-principal"
    nodes = NodeCapabilities(type_label="Machine", location_label="Datacenter")
    assert NodeCapabilities.from_dict(nodes.to_dict()).location_label == "Datacenter"


def test_node_route_rejects_deployment_body_before_provider_call(tmp_path: Path) -> None:
    with PluginHarness(FakeProvider(), plugin_id="fake", config_root=tmp_path) as fake:
        response = fake.post(
            "/infra/nodes",
            json_body={
                "node_id": "x",
                "node_type": "cpu",
                "token": "secret-node-token",
                "workspace": {"bootstrap_token": "secret-bootstrap-token"},
            },
        )
    assert response.status_code == 400
    assert "secret-bootstrap-token" not in response.text
    assert "secret-node-token" not in response.text
