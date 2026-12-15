# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Tests for the InfrastructurePlugin contract and typed dataclasses."""

from __future__ import annotations

from typing import Any

import pytest
from litestar import Litestar
from litestar.testing import TestClient

from tlc_plugin_sdk.contract import HubPlugin
from tlc_plugin_sdk.infrastructure import (
    CapabilitiesResponse,
    CreateNodeRequest,
    CreateNodeResponse,
    InfrastructurePlugin,
    NodeStateResponse,
    PreflightCheck,
    PreflightResponse,
    ProjectStorage,
)

# ── Dataclass unit tests ─────────────────────────────────────────────────────


class TestCreateNodeRequest:
    def test_from_dict_full(self) -> None:
        req = CreateNodeRequest.from_dict({
            "node_id": " n1 ",
            "node_type": "A100",
            "token": "tok",
            "env": {"K": "V"},
            "agent_port": 9900,
            "ports": [8888],
            "idle_ttl_s": 600,
            "flavor": "gpu",
            "owner": "user@x",
            "pricing": "spot",
            "compute_spec": " 3lc-compute==1.2 ",
            "project_storage": {"project_root_url": " s3://team/projects ", "project_scan_urls": ["s3://ex", ""]},
        })
        assert req.node_id == "n1"
        assert req.node_type == "A100"
        assert req.token == "tok"
        assert req.env == {"K": "V"}
        assert req.agent_port == 9900
        assert req.ports == [8888]
        assert req.idle_ttl_s == 600.0
        assert req.owner == "user@x"
        assert req.pricing == "spot"
        assert req.compute_spec == "3lc-compute==1.2"
        assert req.project_storage == ProjectStorage("s3://team/projects", ["s3://ex"])

    def test_from_dict_minimal(self) -> None:
        req = CreateNodeRequest.from_dict({"node_id": "n1", "token": "tok", "node_type": "H100"})
        assert req.node_id == "n1"
        assert req.node_type == "H100"
        assert req.env == {}
        assert req.agent_port == 8800
        assert req.ports == []
        assert req.idle_ttl_s == 1800.0
        assert req.flavor == "gpu"
        assert req.owner == ""
        assert req.compute_spec == ""
        assert req.pricing == ""
        assert req.project_storage == ProjectStorage()  # an older host sends none

    @pytest.mark.parametrize("spec", ["3lc-compute==1.2.0", "3lc-compute>=1.2,<1.3"])
    def test_compute_spec_is_one_requirement_pin_or_range(self, spec: str) -> None:
        req = CreateNodeRequest.from_dict({"node_id": "n1", "token": "tok", "compute_spec": f" {spec} "})
        assert req.compute_spec == spec
        assert CreateNodeRequest.from_dict(req.to_dict()).compute_spec == spec

    def test_from_dict_ignores_keys_it_does_not_know(self) -> None:
        """An older host's ``wheelhouse`` (or any other unknown key) is ignored, not an error."""
        req = CreateNodeRequest.from_dict({
            "node_id": "n1",
            "token": "tok",
            "node_type": "H100",
            "compute_spec": "3lc-compute==1.2.0",
            "wheelhouse": "/srv/wheels",
            "something_new": {"x": 1},
        })
        assert req.compute_spec == "3lc-compute==1.2.0"
        assert not hasattr(req, "wheelhouse")
        assert "wheelhouse" not in req.to_dict()
        assert "something_new" not in req.to_dict()

    def test_from_dict_gpu_type_compat(self) -> None:
        """The host may still send ``gpu_type`` — from_dict accepts both names."""
        req = CreateNodeRequest.from_dict({"node_id": "n1", "token": "tok", "gpu_type": "H100"})
        assert req.node_type == "H100"

    def test_from_dict_node_type_wins(self) -> None:
        """When both keys are present, ``node_type`` wins."""
        req = CreateNodeRequest.from_dict({
            "node_id": "n1",
            "token": "tok",
            "node_type": "new",
            "gpu_type": "old",
        })
        assert req.node_type == "new"

    def test_from_dict_none_coercion(self) -> None:
        req = CreateNodeRequest.from_dict({
            "node_id": "n1",
            "token": "tok",
            "node_type": "H100",
            "env": None,
            "agent_port": None,
            "idle_ttl_s": None,
        })
        assert req.env == {}
        assert req.agent_port == 8800
        assert req.idle_ttl_s == 1800.0

    @pytest.mark.parametrize(("sent", "read"), [(0, 0.0), ("0", 0.0), (-1, -1.0), (0.0, 0.0)])
    def test_an_idle_ttl_of_zero_or_less_is_kept_as_never(self, sent: object, read: float) -> None:
        req = CreateNodeRequest.from_dict({"node_id": "n1", "token": "tok", "idle_ttl_s": sent})
        assert req.idle_ttl_s == read
        assert CreateNodeRequest.from_dict(req.to_dict()).idle_ttl_s == read
        assert req.to_dict()["idle_ttl_s"] == read

    @pytest.mark.parametrize("sent", ["soon", True, float("nan"), float("inf"), [], {}])
    def test_an_unreadable_idle_ttl_is_the_default(self, sent: object) -> None:
        req = CreateNodeRequest.from_dict({"node_id": "n1", "token": "tok", "idle_ttl_s": sent})
        assert req.idle_ttl_s == 1800.0


class TestCreateNodeResponse:
    def test_to_dict_minimal(self) -> None:
        resp = CreateNodeResponse(provider_id="p1", agent_url="http://x:8800")
        d = resp.to_dict()
        assert d == {"provider_id": "p1", "agent_url": "http://x:8800"}
        assert "token" not in d
        assert "pricing" not in d
        assert "hourly_rate" not in d

    def test_to_dict_hourly_rate(self) -> None:
        """A quote is emitted as a number; zero is a real quote, ``None`` is no quote."""
        base = {"provider_id": "p1", "agent_url": "http://x:8800"}
        assert CreateNodeResponse(**base, hourly_rate=1.21).to_dict()["hourly_rate"] == 1.21
        assert CreateNodeResponse(**base, hourly_rate=0).to_dict()["hourly_rate"] == 0.0
        assert "hourly_rate" not in CreateNodeResponse(**base, hourly_rate=None).to_dict()

    def test_to_dict_with_optionals(self) -> None:
        resp = CreateNodeResponse(
            provider_id="p1",
            agent_url="http://x:8800",
            token="tok",
            pricing="spot",
            detail="ok",
        )
        d = resp.to_dict()
        assert d["token"] == "tok"
        assert d["pricing"] == "spot"
        assert d["detail"] == "ok"


class TestNodeStateResponse:
    def test_to_dict(self) -> None:
        resp = NodeStateResponse(state="running", detail="pid 1234")
        assert resp.to_dict() == {"state": "running", "detail": "pid 1234"}

    def test_to_dict_no_detail(self) -> None:
        resp = NodeStateResponse(state="terminated")
        assert resp.to_dict() == {"state": "terminated"}


class TestPreflightResponse:
    def test_to_dict(self) -> None:
        resp = PreflightResponse(
            ok=True,
            checks=[PreflightCheck(name="reachable", ok=True, detail="ssh ok")],
            summary="all good",
        )
        d = resp.to_dict()
        assert d["ok"] is True
        assert len(d["checks"]) == 1
        assert d["checks"][0]["name"] == "reachable"
        assert d["summary"] == "all good"


class TestCapabilitiesResponse:
    def test_to_dict(self) -> None:
        resp = CapabilitiesResponse(provider="test", node_types=["A100"], ready=True)
        d = resp.to_dict()
        assert d["provider"] == "test"
        assert d["node_types"] == ["A100"]
        assert d["flavors"] == ["gpu"]
        assert d["ready"] is True
        assert d["missing"] == []

    def test_extra_merged(self) -> None:
        resp = CapabilitiesResponse(
            provider="machines",
            node_types=["devbox"],
            ready=True,
            extra={"machines": [{"name": "devbox", "gpu": "RTX 4090"}]},
        )
        d = resp.to_dict()
        assert d["machines"] == [{"name": "devbox", "gpu": "RTX 4090"}]
        assert d["node_types"] == ["devbox"]

    def test_extra_empty_not_in_dict(self) -> None:
        resp = CapabilitiesResponse(provider="test", node_types=[], ready=False)
        d = resp.to_dict()
        assert "machines" not in d


# ── InfrastructurePlugin hierarchy tests ─────────────────────────────────────


class TestPluginHierarchy:
    def test_is_hub_plugin_subclass(self) -> None:
        assert issubclass(InfrastructurePlugin, HubPlugin)

    def test_cannot_instantiate_without_abstracts(self) -> None:
        with pytest.raises(TypeError):
            InfrastructurePlugin()  # type: ignore[abstract]


# ── Integration: default route handlers via TestClient ────────────────────────


class _StubProvider(InfrastructurePlugin):
    """Concrete implementation for testing the default route handlers."""

    def get_ui_fragment(self) -> str:
        return "<div>stub</div>"

    def capabilities(self) -> CapabilitiesResponse:
        return CapabilitiesResponse(
            provider="stub",
            node_types=["T4", "A100"],
            ready=True,
            extra={"region": "us-east-1"},
        )

    def create_node(self, request: CreateNodeRequest) -> CreateNodeResponse:
        return CreateNodeResponse(
            provider_id=f"stub-{request.node_type}",
            agent_url=f"http://stub:{request.agent_port}",
        )

    def node_state(self, provider_id: str) -> NodeStateResponse:
        if provider_id == "missing":
            return NodeStateResponse(state="gone", detail="no such node")
        return NodeStateResponse(state="running")

    def delete_node(self, provider_id: str) -> NodeStateResponse:
        return NodeStateResponse(state="terminated", detail=f"stopped {provider_id}")


@pytest.fixture()
def stub_client() -> TestClient[Litestar]:
    plugin = _StubProvider()
    plugin.id = "stub"
    handlers = plugin.get_route_handlers()
    app = Litestar(route_handlers=handlers)
    return TestClient(app)


def _checking_client(plugin: InfrastructurePlugin) -> TestClient[Litestar]:
    from tlc_plugin_sdk.connections import connection_middleware

    return TestClient(Litestar(route_handlers=plugin.get_route_handlers(), middleware=[connection_middleware]))


class TestRequiresConnection:
    def test_round_trips_and_is_omitted_when_false(self) -> None:
        from tlc_plugin_sdk.infrastructure import CapabilitiesResponse

        assert "requires_connection" not in CapabilitiesResponse(provider="p").to_dict()
        wire = CapabilitiesResponse(provider="p", requires_connection=True).to_dict()
        assert wire["requires_connection"] is True
        assert CapabilitiesResponse.from_dict(wire).requires_connection is True
        assert CapabilitiesResponse.from_dict({"provider": "p"}).requires_connection is False

    def test_node_type_connections_round_trips_and_is_omitted_when_empty(self) -> None:
        assert "node_type_connections" not in CapabilitiesResponse(provider="p").to_dict()
        wire = CapabilitiesResponse(provider="p", node_type_connections={"box": "conn-1"}).to_dict()
        assert wire["node_type_connections"] == {"box": "conn-1"}
        assert CapabilitiesResponse.from_dict(wire).node_type_connections == {"box": "conn-1"}
        tolerant = CapabilitiesResponse.from_dict({
            "provider": "p",
            "node_type_connections": {"a": 1, "": "x", "b": " c "},
        })
        assert tolerant.node_type_connections == {"b": "c"}
        assert (
            CapabilitiesResponse.from_dict({"provider": "p", "node_type_connections": ["x"]}).node_type_connections
            == {}
        )


class TestConnectionCheck:
    def test_default_reports_that_the_binding_resolved(self) -> None:
        from tlc_plugin_sdk.connections import CONNECTION_HEADER, ConnectionBinding, encode_binding

        header = {CONNECTION_HEADER: encode_binding(ConnectionBinding("c1", "stub", "AMBIENT"))}
        with _checking_client(_StubProvider()) as client:
            resp = client.get("/infra/connection/check", headers=header)
        assert (resp.status_code, resp.json()) == (200, {"identity": "", "checked": ["resolve"]})

    def test_without_a_connection_there_is_nothing_to_check(self) -> None:
        with _checking_client(_StubProvider()) as client:
            resp = client.get("/infra/connection/check")
        assert resp.status_code == 400
        assert "x-3lc-connection" in resp.json()["detail"]

    def test_a_provider_reports_who_the_connection_is(self) -> None:
        from tlc_plugin_sdk.connections import CONNECTION_HEADER, ConnectionBinding, encode_binding
        from tlc_plugin_sdk.infrastructure import ConnectionCheckResponse

        class Checking(_StubProvider):
            def connection_check(self) -> ConnectionCheckResponse:
                return ConnectionCheckResponse(
                    identity="arn:aws:sts::1:assumed-role/r/s", checked=["resolve", "whoami"]
                )

        header = {CONNECTION_HEADER: encode_binding(ConnectionBinding("c1", "stub", "AMBIENT"))}
        with _checking_client(Checking()) as client:
            body = client.get("/infra/connection/check", headers=header).json()
        assert ConnectionCheckResponse.from_dict(body) == ConnectionCheckResponse(
            identity="arn:aws:sts::1:assumed-role/r/s", checked=["resolve", "whoami"]
        )

    def test_check_metadata_round_trips_and_is_left_out_when_empty(self) -> None:
        from tlc_plugin_sdk.infrastructure import ConnectionCheckResponse

        resp = ConnectionCheckResponse(metadata={"write_locations": ["s3://a"], "read_locations": []})
        body = resp.to_dict()
        assert body["metadata"] == {"write_locations": ["s3://a"], "read_locations": []}
        assert ConnectionCheckResponse.from_dict(body) == resp
        assert "metadata" not in ConnectionCheckResponse().to_dict()
        assert ConnectionCheckResponse.from_dict({"metadata": "nope"}).metadata == {}

    def test_host_root_context_preserves_missing_empty_and_changed_values(self) -> None:
        from tlc_plugin_sdk.connections import CONNECTION_HEADER, ConnectionBinding, encode_binding
        from tlc_plugin_sdk.infrastructure import ConnectionCheckRequest, ConnectionCheckResponse

        seen: list[str | None] = []

        class Checking(_StubProvider):
            def connection_check_with_context(self, request: ConnectionCheckRequest) -> ConnectionCheckResponse:
                seen.append(request.project_root_url)
                return ConnectionCheckResponse()

        header = {CONNECTION_HEADER: encode_binding(ConnectionBinding("c1", "stub", "AMBIENT"))}
        with _checking_client(Checking()) as client:
            for params in (
                {},
                {"project_root_url": ""},
                {"project_root_url": "s3://bucket/a b"},
                {"project_root_url": "s3://bucket/new"},
            ):
                assert client.get("/infra/connection/check", params=params, headers=header).status_code == 200
        assert seen == [None, "", "s3://bucket/a b", "s3://bucket/new"]

    def test_old_hook_still_runs_with_host_context(self) -> None:
        from tlc_plugin_sdk.connections import CONNECTION_HEADER, ConnectionBinding, encode_binding
        from tlc_plugin_sdk.infrastructure import ConnectionCheckResponse

        class OlderProvider(_StubProvider):
            def connection_check(self) -> ConnectionCheckResponse:
                return ConnectionCheckResponse(identity="old-hook")

        header = {CONNECTION_HEADER: encode_binding(ConnectionBinding("c1", "stub", "AMBIENT"))}
        with _checking_client(OlderProvider()) as client:
            response = client.get("/infra/connection/check", params={"project_root_url": "s3://b/p"}, headers=header)
        assert response.status_code == 200 and response.json()["identity"] == "old-hook"


class TestDefaultRouteHandlers:
    def test_capabilities(self, stub_client: TestClient[Litestar]) -> None:
        resp = stub_client.get("/infra/capabilities")
        assert resp.status_code == 200
        data = resp.json()
        assert data["provider"] == "stub"
        assert data["node_types"] == ["T4", "A100"]
        assert data["ready"] is True
        assert data["region"] == "us-east-1"

    def test_preflight_default(self, stub_client: TestClient[Litestar]) -> None:
        resp = stub_client.get("/infra/preflight")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True

    def test_create_node(self, stub_client: TestClient[Litestar]) -> None:
        resp = stub_client.post(
            "/infra/nodes",
            json={
                "node_id": "n1",
                "node_type": "A100",
                "token": "tok",
                "agent_tls": {"mode": "agent", "certificate": "Y2VydA==", "key": "a2V5LXZhbHVl"},
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["provider_id"] == "stub-A100"
        assert "agent_url" in data

    def test_create_node_gpu_type_compat(self, stub_client: TestClient[Litestar]) -> None:
        """The host may still send ``gpu_type`` — accepted for backward compat."""
        resp = stub_client.post(
            "/infra/nodes",
            json={
                "node_id": "n1",
                "gpu_type": "A100",
                "token": "tok",
                "agent_tls": {"mode": "agent", "certificate": "Y2VydA==", "key": "a2V5LXZhbHVl"},
            },
        )
        assert resp.status_code == 201
        assert resp.json()["provider_id"] == "stub-A100"

    def test_create_node_missing_fields(self, stub_client: TestClient[Litestar]) -> None:
        resp = stub_client.post("/infra/nodes", json={"node_type": "A100"})
        assert resp.status_code == 400

    def test_node_state(self, stub_client: TestClient[Litestar]) -> None:
        resp = stub_client.get("/infra/nodes/some-id")
        assert resp.status_code == 200
        assert resp.json()["state"] == "running"

    def test_node_state_gone(self, stub_client: TestClient[Litestar]) -> None:
        resp = stub_client.get("/infra/nodes/missing")
        assert resp.status_code == 200
        assert resp.json()["state"] == "gone"

    def test_delete_node(self, stub_client: TestClient[Litestar]) -> None:
        resp = stub_client.delete("/infra/nodes/some-id")
        assert resp.status_code == 200
        data = resp.json()
        assert data["state"] == "terminated"
        assert "stopped some-id" in data["detail"]

    def test_extend_route_handlers(self) -> None:
        """A subclass can extend the default handlers with custom routes."""
        from litestar import get as http_get

        @http_get("/custom")
        def custom_route() -> dict[str, str]:
            return {"custom": "yes"}

        class ExtendedProvider(_StubProvider):
            def get_route_handlers(self) -> list[Any]:
                return [*super().get_route_handlers(), custom_route]

        plugin = ExtendedProvider()
        plugin.id = "extended"
        handlers = plugin.get_route_handlers()
        assert len(handlers) == 9  # 8 infra + 1 custom
        app = Litestar(route_handlers=handlers)
        with TestClient(app) as client:
            resp = client.get("/custom")
            assert resp.status_code == 200
            assert resp.json() == {"custom": "yes"}


def test_node_access_requires_binding_and_only_post_applies():
    from tlc_plugin_sdk.connections import CONNECTION_HEADER, ConnectionBinding, encode_binding
    from tlc_plugin_sdk.infrastructure import ConnectionNodeAccess

    seen = []

    class Setup(_StubProvider):
        def connection_node_access(self, request, *, apply=False):
            seen.append((request.project_root_url, apply))
            return ConnectionNodeAccess(supported=True, ready=apply, action_label="Set up" if not apply else "")

    header = {CONNECTION_HEADER: encode_binding(ConnectionBinding("c1", "stub", "AMBIENT"))}
    with _checking_client(Setup()) as client:
        assert client.post("/infra/connection/node-access", json={"project_root_url": "s3://b"}).status_code == 400
        assert client.get("/infra/connection/node-access").status_code == 400
        assert not seen
        assert not client.get(
            "/infra/connection/node-access", params={"project_root_url": "s3://b/a b"}, headers=header
        ).json()["ready"]
        assert client.post(
            "/infra/connection/node-access", json={"project_root_url": "s3://b/a b"}, headers=header
        ).json()["ready"]
        assert client.post("/infra/connection/node-access", json={}, headers=header).status_code == 400
    assert seen == [("s3://b/a b", False), ("s3://b/a b", True)]


def test_node_access_carries_reviewed_storage_access_and_revision():
    from tlc_plugin_sdk.connections import CONNECTION_HEADER, ConnectionBinding, encode_binding
    from tlc_plugin_sdk.infrastructure import ConnectionNodeAccess

    seen = []
    rules = {"rules": [{"scope": {"kind": "bucket", "bucket": "data"}, "prefix": "", "access": "read"}]}

    class Setup(_StubProvider):
        def connection_node_access(self, request, *, apply=False):
            seen.append((request.storage_access, request.expected_revision, apply))
            return ConnectionNodeAccess(supported=True, ready=apply, storage_access=rules, revision="r2")

    header = {CONNECTION_HEADER: encode_binding(ConnectionBinding("c1", "stub", "AMBIENT"))}
    with _checking_client(Setup()) as client:
        got = client.get("/infra/connection/node-access", params={"project_root_url": "s3://b"}, headers=header).json()
        assert got["storage_access"] == rules and got["revision"] == "r2"
        body = {"project_root_url": "s3://b", "storage_access": rules, "expected_revision": "r1"}
        assert client.post("/infra/connection/node-access", json=body, headers=header).json()["ready"]
        bad = {"project_root_url": "s3://b", "storage_access": ["not", "an", "object"]}
        assert client.post("/infra/connection/node-access", json=bad, headers=header).status_code == 400
    assert seen == [(None, "", False), (rules, "r1", True)]
    assert "storage_access" not in ConnectionNodeAccess(supported=True).to_dict(), "no choice offered, none sent"
    assert ConnectionNodeAccess.from_dict({"storage_access": rules, "revision": "r2"}).revision == "r2"
