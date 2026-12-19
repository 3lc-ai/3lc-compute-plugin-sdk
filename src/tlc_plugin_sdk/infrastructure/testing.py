# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The conformance kit: drive a provider through its routes and say what disagrees with the contract.

:func:`check_provider` opens a :class:`~tlc_plugin_sdk.harness.PluginHarness` around the plugin
and runs one group of checks per group of operations the plugin lists; :func:`assert_conformant`
raises ``AssertionError`` with the report when any check fails. In a provider repo's CI::

    def test_conformance(tmp_path):
        with patch_provider_seams():  # the repo's own fake for its cloud's client
            assert_conformant(MyPlugin(), plugin_id="mycloud", config_root=tmp_path)

By default the kit runs the checks that create nothing: capabilities, the connect group, node
checks, catalogs, deployment options and checks, errors, settings and routes. ``create_nodes=True``
adds the node lifecycle (create twice for idempotency, state, diagnostics, delete twice);
``unattended_s=N`` with it creates a node with a short idle TTL, never talks to it and waits up to ``N``
seconds for it to end itself, which only a real account can show;
``create_deployments=True`` the deployment lifecycle (prepare, create twice, state, list, retain is
not called, delete twice, sweep); ``dns_zone=DnsZone(...)`` the DNS checks, which write and remove
records under ``_3lc-conformance.<zone>``; ``live_storage=True`` adds ``list_objects`` and a
transfer dry-run against the first listed storage. Settings are read and written under
``config_root``, a temporary directory when none is given, so a run never touches
``~/.3lc-plugin-configs``.

Every call that acts on an account carries a Connection. Pass ``headers`` (built with
:func:`connection_headers`) to choose it; without them the kit sends an ``AMBIENT`` binding for
the plugin's provider, and none at all to a provider that takes no Connection.

Also a CLI: ``python -m tlc_plugin_sdk.infrastructure.testing <plugin_dir> [--config-root DIR]
[--create-nodes] [--unattended-s N] [--create-deployments] [--dns-zone ID=NAME] [--live-storage] [--node-type T]
[--skip GROUP]... [--header N=V]...``.

:class:`FakeProvider` is the SDK's reference implementation of every operation, in memory: nodes,
deployments, a DNS zone, buckets and catalogs. It is what a host is tested against in process, and
what emits the golden fixtures of the wire types.
"""

from __future__ import annotations

import argparse
import io
import itertools
import json
import re
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tlc_plugin_sdk import connections as _connections
from tlc_plugin_sdk.connections import (
    AMBIENT_ONLY_PATHS,
    AMBIENT_ONLY_PREFIXES,
    BOUND_CREDENTIAL_HEADER,
    CONNECTION_HEADER,
    CONNECTION_TOKEN_HEADER,
    CONNECTION_USE_HEADER,
    LAUNCHER_ZONE_HEADER,
    Ambient,
    ConnectionBinding,
    ConnectionUse,
    CredentialUnavailable,
    IdentityToken,
    ResolvedCredential,
    ResolveRequest,
    SecretToken,
    current_connection,
    current_credential,
    current_use,
    encode_binding,
    encode_credential,
    encode_identity_token,
    encode_use,
    register_resolver,
    token_audience,
)
from tlc_plugin_sdk.infrastructure.errors import ERROR_CODES, Conflict, InvalidRequest, NotFound, PermissionDenied
from tlc_plugin_sdk.infrastructure.facets import CatalogFacet, DeploymentProvider, DnsFacet, NodeProvider, StorageFacet
from tlc_plugin_sdk.infrastructure.plugin import InfrastructurePlugin, capabilities_problems, provided_operations
from tlc_plugin_sdk.infrastructure.types import (
    CHECK_LEVELS,
    CONTRACT_GENERATION,
    STORAGE_KINDS,
    AccessMethod,
    AccountSchema,
    Address,
    AgentTls,
    CapabilitiesResponse,
    Catalog,
    CatalogColumn,
    CatalogRequest,
    Choice,
    ConnectionNodeAccess,
    ConnectionPermissions,
    ConnectionVerification,
    CostNote,
    CreateNodeRequest,
    CreateNodeResponse,
    CreatePage,
    CreateStorageRequest,
    DeleteObjectsRequest,
    DeploymentBootstrap,
    DeploymentCapabilities,
    DeploymentCheck,
    DeploymentCheckRequest,
    DeploymentInstance,
    DeploymentListing,
    DeploymentOptions,
    DeploymentPrepared,
    DeploymentPrepareRequest,
    DeploymentRequest,
    DeploymentResponse,
    DetailRow,
    DnsChange,
    DnsRecord,
    DnsRecords,
    DnsZone,
    FormField,
    Grant,
    GrantFile,
    GrantObservation,
    GrantRequest,
    GrantUpdate,
    GrantUpdateRequest,
    HostIdentity,
    IdentityTokenSpec,
    Location,
    Locations,
    NodeAccessRequest,
    NodeCapabilities,
    NodeCheckRequest,
    NodeSize,
    NodeStateResponse,
    ObjectListing,
    Offer,
    PermissionOption,
    PermissionSchema,
    PlacementChoice,
    PlacementField,
    PreflightCheck,
    PreflightResponse,
    PresignRequest,
    PresignResponse,
    Region,
    StorageAccess,
    StorageCandidate,
    StorageCandidates,
    StorageCapabilities,
    StorageDeleted,
    StorageGrant,
    StorageItem,
    StorageListing,
    StorageLocationSchema,
    StorageRule,
    SweepReport,
    SweepRequest,
    TokenIdentity,
    VerifyRequest,
    is_node_state,
)
from tlc_plugin_sdk.shared.settings import PluginSettings, option, secret

if TYPE_CHECKING:
    from tlc_plugin_sdk.harness import HarnessResponse, PluginHarness
    from tlc_plugin_sdk.shared.storage_bundle import BundleRegistry
    from tlc_plugin_sdk.shared.storage_transfer import TransferRegistry

__all__ = [
    "GROUPS",
    "UNATTENDED_IDLE_TTL_S",
    "Check",
    "ConformanceReport",
    "FakeCredential",
    "FakeProvider",
    "FakeSettings",
    "acting_as",
    "assert_conformant",
    "assert_deployment_script",
    "assert_node_script",
    "check_provider",
    "connection_headers",
    "main",
]

#: The idle TTL of the node the kit leaves unattended (``unattended_s``).
UNATTENDED_IDLE_TTL_S = 60.0
#: The check groups, each skippable by name.
GROUPS: tuple[str, ...] = (
    "shape",
    "connect",
    "lifecycle",
    "check",
    "errors",
    "settings",
    "storage",
    "catalog",
    "deployments",
    "dns",
    "routes",
)

_MADE_UP_ID = "deadbeef0000"
_ERROR_KEYS = {"detail", "code", "remedy", "retry_after_s"}
_DNS_PAGE = 300


@contextmanager
def acting_as(
    binding: ConnectionBinding | None,
    credential: ResolvedCredential | None = None,
    use: ConnectionUse | None = None,
    token: IdentityToken | None = None,
) -> Generator[None, None, None]:
    """Act on ``binding`` in code a unit test calls directly, as a request through the routes would.

    Inside the block :func:`~tlc_plugin_sdk.connections.current_connection`,
    :func:`~tlc_plugin_sdk.connections.current_credential` and
    :func:`~tlc_plugin_sdk.connections.current_use` answer what is given here; on exit they
    answer what they did before, also when the block raises. Nothing is resolved: pass the
    credential the handler should see (an ``Ambient``, the plugin's own session, a
    ``SecretToken``), or leave it ``None`` for a call made without one. To go through the
    routes instead, send :func:`connection_headers`.

    Args:
        binding: The Connection the call acts on, or ``None`` for a call that names none.
        credential: The credential bound for the call.
        use: What the call uses the Connection for.
        token: The identity token the host sent for the call, scrubbed from route errors.

    Yields:
        Nothing; the context is set for the block.
    """
    connection_token = _connections._CONNECTION.set(binding)
    credential_token = _connections._CREDENTIAL.set(credential)
    use_token = _connections._USE.set(use)
    identity_token = _connections._IDENTITY_TOKEN.set(token)
    try:
        yield
    finally:
        _connections._IDENTITY_TOKEN.reset(identity_token)
        _connections._USE.reset(use_token)
        _connections._CREDENTIAL.reset(credential_token)
        _connections._CONNECTION.reset(connection_token)


def connection_headers(
    binding: ConnectionBinding,
    *,
    use: ConnectionUse | None = None,
    credential: SecretToken | None = None,
    token: IdentityToken | None = None,
) -> dict[str, str]:
    """The host-owned headers a host sends for a call that acts on ``binding``.

    Args:
        binding: The Connection's binding.
        use: What the Connection is used for, when the host says.
        credential: The value of a ``SECRET`` Connection.
        token: The identity token of a ``KEYLESS`` Connection whose method declares one.

    Returns:
        The headers, for :meth:`~tlc_plugin_sdk.harness.PluginHarness.call` or :func:`check_provider`.
    """
    headers = {CONNECTION_HEADER: encode_binding(binding)}
    if use is not None:
        headers[CONNECTION_USE_HEADER] = encode_use(use)
    if credential is not None:
        headers[BOUND_CREDENTIAL_HEADER] = encode_credential(credential)
    if token is not None:
        headers[CONNECTION_TOKEN_HEADER] = encode_identity_token(token)
    return headers


def _ambient_only(path: str) -> bool:
    bare = path.split("?", 1)[0]
    return (
        bare.rstrip("/") in AMBIENT_ONLY_PATHS
        or any(bare.startswith(prefix) for prefix in AMBIENT_ONLY_PREFIXES)
        or bare.rstrip("/") == "/settings"
    )


# ── The report ─────────────────────────────────────────────────────────────────


#: The bootstrap token the deployment checks send: shaped like one the Config Service mints, so a provider
#: that refuses anything else as a token still launches.
_CONFORMANCE_BOOT_TOKEN = "tlc_boot_conformance_bootstrap_token"
#: The agent certificate and key the node checks send, base64 on one line as a host sends them. Not a real key:
#: the SDK and a provider only carry it.
_CONFORMANCE_TLS_CERT = "Y29uZm9ybWFuY2UtYWdlbnQtY2VydGlmaWNhdGU="
_CONFORMANCE_TLS_KEY = "Y29uZm9ybWFuY2UtYWdlbnQtcHJpdmF0ZS1rZXk="


@dataclass
class Check:
    """One conformance check."""

    name: str
    ok: bool
    detail: str = ""
    skipped: bool = False


@dataclass
class ConformanceReport:
    """What :func:`check_provider` found."""

    checks: list[Check]
    operations: list[str]

    @property
    def ok(self) -> bool:
        """Whether every check passed."""
        return all(c.ok for c in self.checks)

    def failures(self) -> list[Check]:
        """The checks that failed."""
        return [c for c in self.checks if not c.ok]

    def text(self) -> str:
        """One line per check, for the CLI and assertion messages."""
        lines = [f"operations: {', '.join(self.operations) or 'none'}"]
        for c in self.checks:
            mark = "skip" if c.skipped else "ok  " if c.ok else "FAIL"
            lines.append(f"{mark} {c.name}" + (f" — {c.detail}" if c.detail else ""))
        failed = len(self.failures())
        skipped = sum(c.skipped for c in self.checks)
        lines.append(f"{len(self.checks) - failed - skipped} passed, {failed} failed, {skipped} skipped")
        return "\n".join(lines)


# ── The run ────────────────────────────────────────────────────────────────────


class _Run:
    """One conformance run: the harness, the checks so far, and every body seen (for the secret scan)."""

    def __init__(
        self,
        plugin: InfrastructurePlugin,
        harness: PluginHarness,
        *,
        plugin_id: str,
        headers: dict[str, str] | None,
        config_root: Path,
        node_type: str,
        create_nodes: bool,
        create_deployments: bool,
        dns_zone: DnsZone | None,
        live_storage: bool,
        unattended_s: float = 0.0,
        node_storage_probe: Callable[[CreateNodeResponse], bool] | None = None,
        node_options: Mapping[str, str] | None = None,
    ) -> None:
        self.plugin = plugin
        self.h = harness
        self.plugin_id = plugin_id
        self.given_headers = headers
        self.headers: dict[str, str] | None = headers
        self.config_root = config_root
        self.node_type = node_type
        self.create_nodes = create_nodes
        self.unattended_s = unattended_s
        self.node_storage_probe = node_storage_probe
        self.given_options = node_options
        self.create_deployments = create_deployments
        self.dns_zone = dns_zone
        self.live_storage = live_storage
        self.checks: list[Check] = []
        self.responses: list[tuple[str, str, int, str]] = []
        self.caps = CapabilitiesResponse(provider="", display_name="")
        self.operations: list[str] = []

    # ── plumbing ──

    def call(self, method: str, path: str, *, json_body: Any = None, bare: bool = False) -> HarnessResponse:
        """One request. The Connection headers go on every route that may carry them, and on no other."""
        headers = None if bare or _ambient_only(path) else self.headers
        response = self.h.call(method, path, json_body=json_body, headers=headers)
        self.responses.append((method, path, response.status_code, response.text))
        return response

    def launcher_call(self, method: str, path: str, zone: DnsZone, *, json_body: Any = None) -> HarnessResponse:
        """One DNS request as the host sends it: no Connection, and the zone it is configured with."""
        response = self.h.call(method, path, json_body=json_body, headers={LAUNCHER_ZONE_HEADER: zone.id})
        self.responses.append((method, path, response.status_code, response.text))
        return response

    def check(self, name: str, ok: bool, detail: str = "", *, note: str = "") -> bool:
        """Record a check; ``detail`` is kept for a failure, ``note`` for a pass (a skip's reason)."""
        self.checks.append(Check(name=name, ok=bool(ok), detail=detail if not ok else note))
        return bool(ok)

    @staticmethod
    def body(response: HarnessResponse) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def status_detail(self, response: HarnessResponse) -> str:
        return f"HTTP {response.status_code}: {response.text[:200]}"

    def listed(self, operation: str) -> bool:
        return operation in self.operations

    def round_trips(self, name: str, response: HarnessResponse, cls: Any, *, status: int = 200) -> Any:
        """Check ``response`` answers ``status`` with a body that reads as ``cls`` and writes back the same."""
        if response.status_code != status:
            self.check(name, False, self.status_detail(response))
            return None
        message = cls.from_dict(self.body(response))
        again = cls.from_dict(message.to_dict())
        self.check(name, again == message, f"{cls.__name__} does not round-trip: {response.text[:200]}")
        return message

    def load_capabilities(self) -> bool:
        r = self.call("GET", "/infra/capabilities")
        if r.status_code != 200:
            return False
        self.caps = CapabilitiesResponse.from_dict(self.body(r))
        self.operations = list(self.caps.operations)
        if self.given_headers is None and self.caps.account is not None:
            self.headers = connection_headers(
                ConnectionBinding(id="conformance", provider=self.caps.provider or self.plugin_id, kind="AMBIENT")
            )
        return True

    def default_node_type(self) -> str:
        types_ = self.caps.nodes.types if self.caps.nodes is not None else []
        return self.node_type or (types_[0] if types_ else "")

    def agent_tls(self) -> AgentTls:
        """What a node is created with: the TLS mode the provider declares, with a certificate and key for ``agent``."""
        mode = self.caps.nodes.agent_tls if self.caps.nodes is not None else "agent"
        if mode == "provider":
            return AgentTls(mode="provider")
        return AgentTls(mode="agent", certificate=_CONFORMANCE_TLS_CERT, key=_CONFORMANCE_TLS_KEY)

    def node_options(self) -> dict[str, str]:
        """The options a node is created and checked with: the ones given, else each declared default."""
        if self.given_options is not None:
            return dict(self.given_options)
        declared = self.caps.nodes.options if self.caps.nodes is not None else []
        return {f.key: f.default for f in declared if f.default}

    def check_levels(self, group: str, checks: Any) -> None:
        """Every check of an answer has one of the three levels, and a blocked one says what to do."""
        found = [c for c in checks if isinstance(c, dict)] if isinstance(checks, list) else []
        levels = [c.get("level") for c in found]
        self.check(
            f"{group}: every check is ok, warning or blocked",
            all(level in CHECK_LEVELS for level in levels),
            f"levels {levels!r}",
        )
        unexplained = [str(c.get("name")) for c in found if c.get("level") == "blocked" and not c.get("remedy")]
        self.check(
            f"{group}: every blocked check says what to do (remedy)", not unexplained, ", ".join(unexplained[:5])
        )

    def nothing_left_out(self, problems: list[str]) -> None:
        """The routes served every node answer and catalog whole: none had a part that breaks its bounds."""
        self.check(
            "facts: no node answer or catalog had a part left out for breaking its bounds",
            not problems,
            "; ".join(problems[:5]),
        )

    # ── groups ──

    def shape(self) -> None:
        plugin = self.plugin
        r = self.call("GET", "/infra/capabilities")
        if not self.check("shape: GET /infra/capabilities answers 200", r.status_code == 200, self.status_detail(r)):
            return
        d = self.body(r)
        caps = CapabilitiesResponse.from_dict(d)
        self.check(
            "shape: capabilities round-trip through CapabilitiesResponse",
            CapabilitiesResponse.from_dict(caps.to_dict()) == caps,
        )
        self.check(
            f"shape: contract is {CONTRACT_GENERATION}", caps.contract == CONTRACT_GENERATION, f"{d.get('contract')!r}"
        )
        self.check(
            "shape: provider equals the plugin id",
            caps.provider == self.plugin_id,
            f"{caps.provider!r} != {self.plugin_id!r}",
        )
        problems = capabilities_problems(plugin, caps)
        self.check("shape: the declaration follows the contract's rules", not problems, "; ".join(problems))
        self.check(
            "shape: operations lists exactly what the class provides",
            caps.operations == provided_operations(plugin),
            f"{caps.operations!r} != {provided_operations(plugin)!r}",
        )
        self.check(
            "shape: storage present exactly when the class has a StorageFacet",
            ("storage" in d) == isinstance(plugin, StorageFacet),
        )
        self.check(
            "shape: requires_connection needs an account and an access method",
            not caps.requires_connection or (caps.account is not None and bool(caps.access_methods)),
        )
        grants = [m.kind for m in caps.access_methods if m.grants]
        self.check(
            "shape: a method that grants has connection.grant listed",
            not grants or self.listed("connection.grant"),
            f"methods {grants} say grants and connection.grant is not listed",
        )
        binding = ConnectionBinding(id="conformance", provider=caps.provider or self.plugin_id, kind="AMBIENT")
        r = self.h.call("GET", "/infra/capabilities", headers=connection_headers(binding))
        self.responses.append(("GET", "/infra/capabilities", r.status_code, r.text))
        self.check(
            "shape: GET /infra/capabilities refuses a Connection header with 400",
            r.status_code == 400,
            self.status_detail(r),
        )

    def identity_tokens(self) -> None:
        """A method that declares ``identity_token``: its resolver needs the token, and a call without one is 424."""
        caps = self.caps
        for method in caps.access_methods:
            if method.paste_back:
                self.check("connect: only a method that grants asks for paste_back fields", method.grants, method.kind)
            spec = method.identity_token
            if spec is None:
                continue
            if not self.check("connect: only a KEYLESS method declares identity_token", method.kind == "KEYLESS"):
                continue
            self.check("connect: identity_token names an audience", bool(spec.audience))
            registered = token_audience(caps.provider)
            self.check(
                "connect: the KEYLESS resolver is registered with the declared token audience",
                registered == spec.audience,
                f"registered {registered!r}, declared {spec.audience!r}",
            )
            if not self.listed("connection.verify"):
                continue
            binding = ConnectionBinding(id="conformance-token", provider=caps.provider, kind="KEYLESS")
            stranger = IdentityToken(
                connection_id="another-connection",
                audience=spec.audience,
                token="conformance.token.value",
                expires_at="2099-01-01T00:00:00Z",
            )
            for label, headers in (
                ("without a token", connection_headers(binding)),
                ("with another Connection's token", connection_headers(binding, token=stranger)),
            ):
                r = self.h.call(
                    "POST", "/infra/connection/verify", json_body=VerifyRequest().to_dict(), headers=headers
                )
                self.responses.append(("POST", "/infra/connection/verify", r.status_code, r.text))
                self.check(f"connect: a KEYLESS call {label} answers 424", r.status_code == 424, self.status_detail(r))
                self.check(
                    f"connect: a KEYLESS refusal {label} never echoes the token",
                    stranger.token not in r.text,
                    r.text[:200],
                )

    def connect(self) -> None:
        caps = self.caps
        if self.listed("connection.grant"):
            method = next((m for m in caps.access_methods if m.grants), None)
            if self.check("connect: a listed connection.grant has a method that grants", method is not None):
                assert method is not None
                account = {
                    f.key: f.example or f.default or "conformance"
                    for f in (caps.account.fields if caps.account else [])
                }
                access = {f.key: f.example or f.default or "conformance" for f in method.fields if not f.secret}
                identity = (
                    TokenIdentity(
                        issuer="https://issuer.conformance.invalid",
                        subject="conformance",
                        audience=method.identity_token.audience,
                    )
                    if method.identity_token is not None
                    else None
                )
                request = GrantRequest(
                    connection_id="conformance",
                    kind=method.kind,
                    account=account,
                    access=access,
                    permissions=ConnectionPermissions(nodes=True),
                    identity=identity,
                )
                r = self.call("POST", "/infra/connection/grant", json_body=request.to_dict())
                grant = self.round_trips("connect: POST /infra/connection/grant answers a Grant", r, Grant)
                if grant is not None:
                    self.check("connect: a grant says what it is", bool(grant.summary), r.text[:200])
                    self.check(
                        "connect: a grant's link is https",
                        not grant.link or grant.link.startswith("https://"),
                        grant.link[:120],
                    )
                    self.check("connect: a create grant answers action create", grant.action == "create", grant.action)
                r = self.h.call(
                    "POST",
                    "/infra/connection/grant",
                    json_body=request.to_dict(),
                    headers=connection_headers(
                        ConnectionBinding(id="conformance", provider=caps.provider, kind="AMBIENT")
                    ),
                )
                self.responses.append(("POST", "/infra/connection/grant", r.status_code, r.text))
                self.check(
                    "connect: POST /infra/connection/grant refuses a Connection header with 400",
                    r.status_code == 400,
                    self.status_detail(r),
                )
        self.identity_tokens()
        for operation, method_, path in (
            ("connection.grant_update", "POST", "/infra/connection/grant/update"),
            ("connection.verify", "POST", "/infra/connection/verify"),
            ("connection.node_access", "GET", "/infra/connection/node-access"),
            ("storage.candidates", "GET", "/infra/storage/candidates"),
        ):
            if not self.listed(operation):
                continue
            r = self.call(method_, path, json_body={} if method_ == "POST" else None, bare=True)
            self.check(
                f"connect: {method_} {path} without a Connection answers 400",
                r.status_code == 400,
                self.status_detail(r),
            )
        if self.headers is None:
            return
        if self.listed("connection.verify"):
            r = self.call("POST", "/infra/connection/verify", json_body=VerifyRequest().to_dict())
            if r.status_code == 200:
                found = self.round_trips(
                    "connect: POST /infra/connection/verify answers a ConnectionVerification", r, ConnectionVerification
                )
                if found is not None:
                    self.check("connect: a verification says who the Connection is", bool(found.identity), r.text[:200])
                    declared = {f.key for f in (caps.account.fields if caps.account else [])}
                    # A form that asks for no account gets it from the finished grant, pasted back.
                    declared |= {f.key for method in caps.access_methods for f in method.paste_back}
                    self.check(
                        "connect: the verified account uses the declared account fields",
                        set(found.account) <= declared,
                        f"{sorted(found.account)} not within {sorted(declared)}",
                    )
            else:
                self.check(
                    "connect: a verification that cannot pass answers a worded 4xx",
                    400 <= r.status_code < 500,
                    self.status_detail(r),
                )
        if self.listed("connection.node_access"):
            r = self.call("GET", "/infra/connection/node-access")
            if r.status_code == 200:
                self.round_trips(
                    "connect: GET /infra/connection/node-access answers ConnectionNodeAccess", r, ConnectionNodeAccess
                )
            else:
                self.check(
                    "connect: node access that cannot be read answers a worded 4xx",
                    400 <= r.status_code < 500,
                    self.status_detail(r),
                )
        if self.listed("storage.candidates"):
            r = self.call("GET", "/infra/storage/candidates")
            if r.status_code == 200:
                found = self.round_trips(
                    "connect: GET /infra/storage/candidates answers StorageCandidates", r, StorageCandidates
                )
                if found is not None:
                    self.check(
                        "connect: at most 2000 storage candidates", len(found.items) <= 2000, str(len(found.items))
                    )
            else:
                self.check(
                    "connect: candidates that cannot be listed answer a worded 4xx",
                    400 <= r.status_code < 500,
                    self.status_detail(r),
                )

    def lifecycle(self) -> None:
        if not self.listed("node.create"):
            return
        node_type = self.default_node_type()
        r = self.call("POST", "/infra/nodes", json_body={"node_type": node_type})
        self.check(
            "lifecycle: POST /infra/nodes without node_id/token answers 400",
            r.status_code == 400,
            self.status_detail(r),
        )
        tls = self.agent_tls()
        body = CreateNodeRequest(
            node_id="conformance-1",
            node_type=node_type,
            token="conformance-token",
            owner="conformance",
            host_id="conformance",
            options=self.node_options(),
            agent_tls=tls,
        ).to_dict()
        r = self.call("POST", "/infra/nodes", json_body={k: v for k, v in body.items() if k != "agent_tls"})
        self.check(
            "lifecycle: POST /infra/nodes without agent_tls answers 400",
            r.status_code == 400,
            self.status_detail(r),
        )
        from tlc_plugin_sdk.infrastructure.node_boot import TLS_CERT_ENV, TLS_KEY_ENV, TLS_MODE_ENV, rendered_boots

        with rendered_boots() as boots:
            r = self.call("POST", "/infra/nodes", json_body=body)
        self.check("lifecycle: node creation renders the shared boot script", bool(boots))
        for boot in boots:
            try:
                assert_node_script(boot.script, ends_itself=boot.ends_itself)
            except AssertionError as exc:
                self.check("lifecycle: node boot script conforms", False, str(exc))
            else:
                self.check("lifecycle: node boot script conforms", True)
            expected: dict[str, str] = {TLS_MODE_ENV: tls.mode}
            if tls.mode == "agent":
                expected |= {TLS_CERT_ENV: tls.certificate, TLS_KEY_ENV: tls.key}
            self.check(
                "lifecycle: the node agent's environment carries the request's agent_tls",
                all(boot.environment.get(name) == value for name, value in expected.items()),
                ", ".join(sorted(name for name in expected if boot.environment.get(name) != expected[name])),
            )
            if boot.layout.inherit_env or boot.layout.start == "none":
                self.check(
                    "lifecycle: a script that does not carry the agent's environment holds no agent key",
                    tls.key not in boot.script or not tls.key,
                )
                if boot.layout.inherit_env and TLS_KEY_ENV in boot.environment:
                    problem = _inherited_key_problem(boot.script, boot.environment)
                    self.check(
                        "lifecycle: an inherited agent key is unset first and set on the agent's start alone",
                        not problem,
                        problem,
                    )
            elif tls.key:
                outside = [
                    line[:80]
                    for line in boot.script.splitlines()
                    if tls.key in line and (line.lstrip().startswith("export ") or "tlc_compute.node_agent" not in line)
                ]
                self.check(
                    "lifecycle: the agent key is set on the agent's start command alone, never exported",
                    not outside,
                    f"{len(outside)} other line(s) hold it",
                )
        created = CreateNodeResponse.from_dict(self.body(r))
        if not self.check("lifecycle: POST /infra/nodes answers 201", r.status_code == 201, self.status_detail(r)):
            return
        self.check("lifecycle: create answers provider_id", bool(created.provider_id), r.text[:200])
        self.check("lifecycle: create answers agent_url", bool(created.agent_url), r.text[:200])
        self.check(
            "lifecycle: the agent_url is https",
            created.agent_url.startswith("https://"),
            created.agent_url[:120],
        )
        self.check(
            "lifecycle: the create answer round-trips through CreateNodeResponse",
            CreateNodeResponse.from_dict(created.to_dict()) == created,
            r.text[:200],
        )
        self.check(
            "lifecycle: create answers a storage_access the capabilities declare",
            created.storage_access == "none"
            or (self.caps.nodes is not None and created.storage_access in self.caps.nodes.storage_access),
            created.storage_access,
        )
        pid = created.provider_id
        if self.node_storage_probe is None:
            self.checks.append(
                Check(
                    name="lifecycle: node storage access behavior",
                    ok=True,
                    skipped=True,
                    detail=(
                        "Unverified: supply node_storage_probe under each Connection mode; "
                        "declarations alone prove no access."
                    ),
                )
            )
        else:
            try:
                accessible = self.node_storage_probe(created)
            except Exception:
                # Probe errors must not bypass the node's deletion or disclose cloud credentials.
                accessible = False
            self.check(
                "lifecycle: node storage access behavior matches its answer",
                accessible is True,
                "The provider's storage probe failed; validate allowed and denied locations under the node identity.",
            )
        r = self.call("POST", "/infra/nodes", json_body=body)
        again = CreateNodeResponse.from_dict(self.body(r))
        self.check(
            "lifecycle: a repeated create with the same node_id returns the same node (idempotent)",
            200 <= r.status_code < 300 and again.provider_id == pid,
            self.status_detail(r),
        )
        r = self.call("GET", f"/infra/nodes/{pid}")
        self.check(
            "lifecycle: GET /infra/nodes/{id} answers 200 with a valid state",
            r.status_code == 200 and is_node_state(self.body(r).get("state")),
            self.status_detail(r),
        )
        if r.status_code == 200:
            state = NodeStateResponse.from_dict(self.body(r))
            self.check(
                "lifecycle: the state answer round-trips through NodeStateResponse",
                NodeStateResponse.from_dict(state.to_dict()) == state,
                r.text[:200],
            )
        said = self.body(r).get("restartable")
        self.check(
            "lifecycle: a node's state says restartable only as true or false, and only when it reads exited",
            (isinstance(said, bool) if self.body(r).get("state") == "exited" else said is None),
            f"state {self.body(r).get('state')!r}, restartable {said!r}",
        )
        r = self.call("GET", f"/infra/nodes/{pid}?diagnostics=true")
        self.check(
            "lifecycle: GET /infra/nodes/{id}?diagnostics=true answers 200", r.status_code == 200, self.status_detail(r)
        )
        r1 = self.call("DELETE", f"/infra/nodes/{pid}")
        r2 = self.call("DELETE", f"/infra/nodes/{pid}")
        self.check(
            "lifecycle: DELETE /infra/nodes/{id} answers 200 twice (idempotent)",
            r1.status_code == 200 and r2.status_code == 200,
            f"first {self.status_detail(r1)}; second {self.status_detail(r2)}",
        )
        r = self.call("GET", f"/infra/nodes/{pid}")
        after = self.body(r).get("state")
        self.check(
            "lifecycle: a deleted node reads terminated or gone (or 404)",
            r.status_code == 404 or (r.status_code == 200 and after in ("terminated", "gone")),
            self.status_detail(r),
        )
        if self.unattended_s > 0:
            self.unattended()

    def unattended(self) -> None:
        """A node with an idle TTL that nothing talks to ends itself. Deleted afterwards, whatever it did."""
        if not self.listed("node.create"):
            return
        body = CreateNodeRequest(
            node_id="conformance-unattended",
            node_type=self.default_node_type(),
            token="conformance-token",
            owner="conformance",
            host_id="conformance",
            idle_ttl_s=UNATTENDED_IDLE_TTL_S,
            options=self.node_options(),
            agent_tls=self.agent_tls(),
        ).to_dict()
        r = self.call("POST", "/infra/nodes", json_body=body)
        if not self.check(
            "lifecycle: POST /infra/nodes for an unattended node answers 201",
            r.status_code == 201,
            self.status_detail(r),
        ):
            return
        pid = CreateNodeResponse.from_dict(self.body(r)).provider_id
        ended = ("exited", "terminated", "gone")
        deadline = time.monotonic() + self.unattended_s
        state: Any = ""
        restartable: Any = None
        try:
            while True:
                r = self.call("GET", f"/infra/nodes/{pid}")
                state = "gone" if r.status_code == 404 else self.body(r).get("state")
                restartable = None if r.status_code == 404 else self.body(r).get("restartable")
                if state in ended or time.monotonic() >= deadline:
                    break
                time.sleep(min(15.0, max(0.05, self.unattended_s / 20)))
        finally:
            self.call("DELETE", f"/infra/nodes/{pid}")
        self.check(
            f"lifecycle: a node with an idle TTL of {UNATTENDED_IDLE_TTL_S:g} s that nothing talks to reads "
            f"exited, terminated or gone within {self.unattended_s:g} s",
            state in ended,
            f"last state {state!r}",
        )
        if state == "exited":
            self.check(
                "lifecycle: a node that ended itself as exited says whether it can come back (restartable)",
                isinstance(restartable, bool),
                f"restartable {restartable!r}",
            )

    def node_check(self) -> None:
        if not self.listed("node.check"):
            return
        request = NodeCheckRequest(node_type=self.default_node_type(), options=self.node_options())
        r = self.call(
            "POST", "/infra/nodes/check", json_body={**request.to_dict(), "options": {"conformance_undeclared": "1"}}
        )
        self.check(
            "check: an option the provider does not declare answers 400", r.status_code == 400, self.status_detail(r)
        )
        r = self.call("POST", "/infra/nodes/check", json_body=request.to_dict())
        if not self.check("check: POST /infra/nodes/check answers 200", r.status_code == 200, self.status_detail(r)):
            return
        resp = PreflightResponse.from_dict(self.body(r))
        self.check("check: round-trip through PreflightResponse", PreflightResponse.from_dict(resp.to_dict()) == resp)
        self.check_levels("check", self.body(r).get("checks"))
        self.check(
            "check: ok is false exactly when a check is blocked",
            resp.ok == all(c.level != "blocked" for c in resp.checks),
            f"ok={resp.ok} checks={[c.to_dict() for c in resp.checks]}",
        )

    def errors(self) -> None:
        if self.listed("node.state"):
            r = self.call("GET", "/infra/nodes/conformance-missing")
            self.check(
                "errors: an unknown node id answers 200 (gone/unknown) or 404, never 5xx",
                (r.status_code == 200 and self.body(r).get("state") in ("gone", "unknown", "terminated"))
                or r.status_code == 404,
                self.status_detail(r),
            )
        bad = [
            f"{m} {p} → {s}: {t[:80]}"
            for m, p, s, t in self.responses
            if not (200 <= s < 300) and not _is_error_body(t)
        ]
        self.check(
            "errors: every non-2xx body is {detail, code, remedy, retry_after_s} with a known code",
            not bad,
            "; ".join(bad[:5]),
        )
        secrets = [v for v in self.plugin.secret_values() if v]
        leaked = [f"{m} {p}" for m, p, _s, t in self.responses if any(v in t for v in secrets)]
        self.check("errors: no secret value appears in any body", not leaked, ", ".join(leaked[:5]))

    def settings(self) -> None:
        settings = self.plugin.settings
        if settings is None:
            return
        r = self.call("GET", "/settings")
        if not self.check("settings: GET /settings answers 200", r.status_code == 200, self.status_detail(r)):
            return
        view = self.body(r)
        names = settings.secret_fields()
        self.check(
            "settings: GET /settings carries <secret>_set for every secret field",
            all(f"{n}_set" in view for n in names),
            f"missing: {[n for n in names if f'{n}_set' not in view]}",
        )
        self.check(
            "settings: GET /settings carries no secret field by name",
            not any(n in view for n in names),
            f"present: {[n for n in names if n in view]}",
        )
        if not names:
            return
        name = names[0]
        r = self.call("POST", "/settings", json_body={name: "conformance-secret-value"})
        set_ok = _ok(r) and self.body(r).get(f"{name}_set") is True
        self.check(f"settings: POST {{{name}: value}} sets it", set_ok, self.status_detail(r))
        r = self.call("POST", "/settings", json_body={name: ""})
        self.check(
            f"settings: POST {{{name}: ''}} keeps it",
            _ok(r) and self.body(r).get(f"{name}_set") is True,
            self.status_detail(r),
        )
        r = self.call("POST", "/settings", json_body={name: "-"})
        self.check(
            f"settings: POST {{{name}: '-'}} clears it",
            _ok(r) and self.body(r).get(f"{name}_set") is False,
            self.status_detail(r),
        )
        r = self.call("POST", "/settings", json_body={"conformance_unknown_key": 1})
        self.check("settings: unknown keys are ignored", _ok(r), self.status_detail(r))
        path = self.config_root / settings.plugin_id / f"{settings.record_id}.json"
        previous = path.read_bytes() if path.exists() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json")
        try:
            r = self.call("GET", "/settings")
            self.check("settings: an unreadable settings file answers 409", r.status_code == 409, self.status_detail(r))
        finally:
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(previous)

    def storage(self) -> None:
        plugin = self.plugin
        if not isinstance(plugin, StorageFacet):
            return
        r = self.call("GET", "/infra/storage")
        listing: StorageListing | None = None
        if self.check("storage: GET /infra/storage answers 200", r.status_code == 200, self.status_detail(r)):
            d = self.body(r)
            listing = StorageListing.from_dict(d)
            header = {
                "kind",
                "label",
                "creatable",
                "upload",
                "browse",
                "download",
                "bundle",
                "delete",
                "transfer",
                "rename",
            }
            self.check(
                "storage: the listing flattens to the StorageListing shape",
                header <= set(d) and isinstance(d.get("storage"), list) and isinstance(d.get("regions"), list),
                f"keys={sorted(d)}",
            )
            kinds = [d.get("kind"), *(i.get("kind") for i in d.get("storage") or [] if isinstance(i, dict))]
            self.check(
                "storage: the listing and every item are of a kind the contract defines",
                all(kind in STORAGE_KINDS for kind in kinds),
                f"kinds={sorted({str(kind) for kind in kinds})}, defined={list(STORAGE_KINDS)}",
            )
        flags = plugin.storage_capabilities()
        schema = self.caps.permissions.storage
        if schema is not None:
            named = plugin.named_storage(schema.example)
            held = (
                named is not None and bool(named.url) and (schema.example + "/").startswith(named.url.rstrip("/") + "/")
            )
            self.check(
                "storage: named_storage() answers the storage that holds the storage schema's example",
                held and (named is None or named.kind in ("", *STORAGE_KINDS)),
                f"example={schema.example!r}, answered={named.to_dict() if named is not None else None}",
            )
        cls = type(plugin)
        overridden = {
            "creatable": cls.create_storage is not StorageFacet.create_storage,
            "upload": cls.presign is not StorageFacet.presign,
            "download": cls.presign is not StorageFacet.presign,
            "browse": cls.list_objects is not StorageFacet.list_objects,
            "delete": cls.delete_objects is not StorageFacet.delete_objects,
            "transfer": cls.transfer_registry is not StorageFacet.transfer_registry,
            "rename": cls.transfer_registry is not StorageFacet.transfer_registry,
            "bundle": cls.bundle_registry is not StorageFacet.bundle_registry,
        }
        unbacked = [flag for flag, done in overridden.items() if getattr(flags, flag) and not done]
        self.check(
            "storage: every True flag in storage_capabilities() has its method overridden",
            not unbacked,
            f"flags without a method: {unbacked}",
        )
        probes = {
            "creatable": ("POST", "/infra/storage", {"name": "conformance-probe"}),
            "upload": (
                "POST",
                "/infra/storage/presign",
                {"url": "x://probe", "files": [{"path": "a"}], "mode": "upload"},
            ),
            "download": (
                "POST",
                "/infra/storage/presign",
                {"url": "x://probe", "files": [{"path": "a"}], "mode": "download"},
            ),
            "browse": ("GET", "/infra/storage/list?url=x://probe", None),
            "delete": ("POST", "/infra/storage/delete", {"url": "x://probe", "paths": ["a"], "dry_run": True}),
            "transfer": (
                "POST",
                "/infra/storage/transfer",
                {"src_url": "x://probe", "dst_url": "x://probe", "items": ["a"], "dry_run": True},
            ),
            "bundle": ("POST", "/infra/storage/bundle", {"url": "x://probe"}),
        }
        for flag, (method, path, body) in probes.items():
            if getattr(flags, flag) or overridden[flag]:
                continue
            r = self.call(method, path, json_body=body)
            self.check(
                f"storage: the {flag} route answers 501 while the flag is False",
                r.status_code == 501,
                self.status_detail(r),
            )
        r = self.call("GET", f"/infra/storage/transfer/{_MADE_UP_ID}")
        self.check("storage: a made-up transfer id answers 404", r.status_code == 404, self.status_detail(r))
        r = self.call("GET", f"/infra/storage/bundle/{_MADE_UP_ID}")
        self.check("storage: a made-up bundle id answers 404", r.status_code == 404, self.status_detail(r))
        r = self.call("GET", "/infra/storage/transfer/not-an-id")
        self.check("storage: a malformed transfer id answers 400", r.status_code == 400, self.status_detail(r))
        if not self.live_storage or listing is None or not listing.storage:
            return
        first = listing.storage[0].url
        if flags.browse:
            r = self.call("GET", f"/infra/storage/list?url={first}")
            ok = r.status_code == 200
            if ok:
                objects = ObjectListing.from_dict(self.body(r))
                ok = ObjectListing.from_dict(objects.to_dict()) == objects
            self.check("storage: list_objects on the first item round-trips ObjectListing", ok, self.status_detail(r))
        if flags.transfer:
            body = {"src_url": first, "dst_url": first, "items": ["conformance-missing"], "dry_run": True}
            r = self.call("POST", "/infra/storage/transfer", json_body=body)
            self.check(
                "storage: a transfer dry-run answers counts (2xx) or a sentence (400)",
                _ok(r) or r.status_code == 400,
                self.status_detail(r),
            )

    def catalog(self) -> None:
        if not self.listed("catalog"):
            return
        r = self.call("POST", "/infra/catalog", json_body={"purpose": "conformance"})
        self.check("catalog: an unknown purpose answers 400", r.status_code == 400, self.status_detail(r))
        purposes = ["gpu_node", "cpu_node"] if self.caps.nodes is not None else []
        if self.caps.deployments is not None:
            purposes.append("deployment")
        for purpose in purposes:
            r = self.call("POST", "/infra/catalog", json_body={"purpose": purpose})
            found = self.round_trips(f"catalog: POST /infra/catalog ({purpose}) answers a Catalog", r, Catalog)
            if found is not None:
                self.check(f"catalog: at most 500 offers ({purpose})", len(found.offers) <= 500, str(len(found.offers)))
                self.check(f"catalog: every offer has an id ({purpose})", all(o.id for o in found.offers))
        if self.listed("catalog.locations"):
            r = self.call("GET", "/infra/catalog/locations")
            found = self.round_trips("catalog: GET /infra/catalog/locations answers Locations", r, Locations)
            if found is not None:
                self.check("catalog: every location has an id", all(x.id for x in found.locations))

    def script_schemes(self, scripts: Iterable[str]) -> None:
        """Every deployment script rendered during the run binds its Object Service to the declared schemes.

        Only scripts ``render_deployment_script`` returned with the Object Service confined are seen, and a
        provider renders one only while its deployment lifecycle is checked (``create_deployments=True``).
        """
        storage = self.caps.permissions.storage
        declared = sorted(storage.schemes) if storage is not None else []
        for served in {tuple(found) for found in map(_script_schemes, scripts) if found is not None}:
            self.check(
                "deployments: the script's Object Service serves the schemes permissions.storage declares",
                list(served) == declared,
                f"serves {list(served)}, declares {declared}: pass the declared schema to "
                "render_deployment_script(storage=...)",
            )

    def deployments(self) -> None:
        if not self.listed("deployment.create"):
            return
        r = self.call("POST", "/infra/deployments", json_body={"deployment_id": "conformance"}, bare=True)
        self.check(
            "deployments: POST /infra/deployments without a Connection answers 400",
            r.status_code == 400,
            self.status_detail(r),
        )
        if self.headers is None:
            return
        placement: dict[str, str] = {}
        if self.listed("deployment.options"):
            for _ in range(8):
                r = self.call("POST", "/infra/deployments/options", json_body={"selected": placement})
                options = self.round_trips(
                    "deployments: POST /infra/deployments/options answers DeploymentOptions", r, DeploymentOptions
                )
                if options is None:
                    break
                if not placement:
                    self.first_placement_field(options)
                chosen = dict(placement)
                for f in options.placement:
                    value = f.default or (f.choices[0].id if f.choices else "")
                    if value and f.key not in chosen:
                        chosen[f.key] = value
                        break
                if chosen == placement:
                    break
                placement = chosen
        ingress_key = ""
        if self.listed("deployment.check"):
            request = DeploymentCheckRequest(label="conformance", placement=placement, zone=self.dns_zone)
            r = self.call("POST", "/infra/deployments/check", json_body=request.to_dict())
            checked = self.round_trips(
                "deployments: POST /infra/deployments/check answers a DeploymentCheck", r, DeploymentCheck
            )
            if checked is not None:
                ingress_key = checked.ingress_key
                shared = self.caps.deployments is not None and self.caps.deployments.shared_ingress
                self.check(
                    "deployments: an ingress_key only with shared_ingress", shared or not ingress_key, ingress_key
                )
                self.check("deployments: a refused check says why", checked.ok or bool(checked.reason), r.text[:200])
        if not self.create_deployments:
            return
        if self.listed("deployment.prepare"):
            request_p = DeploymentPrepareRequest(
                deployment_id="conformance-1", placement=placement, ingress_key=ingress_key
            )
            r = self.call("POST", "/infra/deployments/prepare", json_body=request_p.to_dict())
            prepared = self.round_trips(
                "deployments: POST /infra/deployments/prepare answers DeploymentPrepared", r, DeploymentPrepared
            )
            if prepared is not None:
                self.check(
                    "deployments: prepare answers records only under the namespace it was given",
                    not prepared.dns_records or bool(request_p.namespace),
                    f"{[x.name for x in prepared.dns_records]} with no namespace",
                )
        request_c = DeploymentRequest(
            deployment_id="conformance-1",
            name="Conformance",
            bootstrap=DeploymentBootstrap(
                record_id="conformance-record",
                config_service_url="https://config.invalid",
                token=_CONFORMANCE_BOOT_TOKEN,
            ),
            ingress_key="",
            placement=placement,
            owner="conformance",
        )
        r = self.call("POST", "/infra/deployments", json_body=request_c.to_dict())
        created = self.round_trips(
            "deployments: POST /infra/deployments answers a DeploymentResponse (201)", r, DeploymentResponse, status=201
        )
        if created is None:
            return
        pid = created.provider_id
        self.check("deployments: create answers provider_id", bool(pid), r.text[:200])
        self.check(
            "deployments: create answers addresses or a failure",
            bool(created.addresses) or bool(created.failure),
            r.text[:200],
        )
        endpoints_ok = bool(created.failure) or (
            {"object_service_url", "compute_service_url"} <= set(created.endpoints)
            and all(v.startswith("https://") for v in created.endpoints.values())
        )
        self.check("deployments: endpoints are the two https service urls", endpoints_ok, f"{created.endpoints!r}")
        self.check(
            "deployments: a deployment named by address needs deployments.sslip",
            self.caps.deployments is not None and self.caps.deployments.sslip,
        )
        self.check("deployments: the bootstrap token is in no answer", _CONFORMANCE_BOOT_TOKEN not in r.text)
        r = self.call("POST", "/infra/deployments", json_body=request_c.to_dict())
        again = DeploymentResponse.from_dict(self.body(r))
        self.check(
            "deployments: a repeated create with the same deployment_id returns the same deployment (idempotent)",
            200 <= r.status_code < 300 and again.provider_id == pid,
            self.status_detail(r),
        )
        for diagnostics in ("", "baseline"):
            r = self.call("GET", f"/infra/deployments/{pid}?diagnostics={diagnostics}")
            self.check(
                f"deployments: GET /infra/deployments/{{id}}?diagnostics={diagnostics} answers a valid state",
                r.status_code == 200 and is_node_state(self.body(r).get("state")),
                self.status_detail(r),
            )
        r = self.call("GET", f"/infra/deployments/{pid}?diagnostics=conformance")
        self.check("deployments: an unknown diagnostics level answers 400", r.status_code == 400, self.status_detail(r))
        if self.listed("deployment.list"):
            r = self.call("GET", "/infra/deployments")
            listing = self.round_trips(
                "deployments: GET /infra/deployments answers a DeploymentListing", r, DeploymentListing
            )
            if listing is not None:
                self.check(
                    "deployments: the listing holds the created deployment",
                    any(x.provider_id == pid for x in listing.deployments),
                )
                self.check("deployments: at most 500 listed", len(listing.deployments) <= 500)
        r1 = self.call("DELETE", f"/infra/deployments/{pid}")
        r2 = self.call("DELETE", f"/infra/deployments/{pid}", bare=True)
        self.check(
            "deployments: DELETE /infra/deployments/{id} answers 200 twice, the second without a Connection",
            r1.status_code == 200 and r2.status_code == 200,
            f"first {self.status_detail(r1)}; second {self.status_detail(r2)}",
        )
        if self.listed("deployment.sweep"):
            r = self.call("POST", "/infra/deployments/sweep", json_body=SweepRequest(grace_s=3600.0).to_dict())
            self.round_trips("deployments: POST /infra/deployments/sweep answers a SweepReport", r, SweepReport)

    def first_placement_field(self, options: DeploymentOptions) -> None:
        """The first placement field is the location a deployment catalog is priced at."""
        if not self.check("deployments: the options answer at least one placement field", bool(options.placement)):
            return
        first = options.placement[0]
        value = first.default or (first.choices[0].id if first.choices else "")
        if not value or not self.listed("catalog"):
            return
        request = CatalogRequest(purpose="deployment", location=value)
        r = self.call("POST", "/infra/catalog", json_body=request.to_dict())
        found = self.round_trips(
            "deployments: the deployment catalog answers at the first placement field's value", r, Catalog
        )
        if found is not None:
            self.check(
                "deployments: the deployment catalog accepts the first placement field's value",
                not found.error,
                f"{first.key}={value}: {found.error[:200]}" if found.error else f"{first.key}={value}",
            )

    def dns(self) -> None:
        if not self.listed("dns"):
            return
        r = self.h.call(
            "GET",
            "/infra/dns/records?zone_id=conformance&zone_name=conformance.invalid",
            headers=connection_headers(ConnectionBinding(id="conformance", provider=self.plugin_id, kind="AMBIENT")),
        )
        self.responses.append(("GET", "/infra/dns/records", r.status_code, r.text))
        self.check(
            "dns: the DNS routes refuse a Connection header with 400", r.status_code == 400, self.status_detail(r)
        )
        r = self.launcher_call(
            "POST",
            "/infra/dns/changes",
            DnsZone(id="z", name="z.invalid"),
            json_body={
                "zone": {"id": "z", "name": "z.invalid"},
                "create": [{"name": "a.z.invalid", "type": "MX", "values": ["x"]}],
            },
        )
        self.check(
            "dns: a record type other than A, AAAA, CNAME, TXT answers 400", r.status_code == 400, self.status_detail(r)
        )
        for named in ("", "another-zone"):
            r = self.h.call(
                "GET",
                "/infra/dns/records?zone_id=conformance&zone_name=conformance.invalid",
                headers={LAUNCHER_ZONE_HEADER: named} if named else None,
            )
            self.responses.append(("GET", "/infra/dns/records", r.status_code, r.text))
            self.check(
                f"dns: a request naming {'another zone' if named else 'no zone'} as the launcher's answers 400",
                r.status_code == 400,
                self.status_detail(r),
            )
        zone = self.dns_zone
        if zone is None:
            return
        base = f"_3lc-conformance.{zone.name}"
        one = DnsRecord(name=f"a.{base}", type="TXT", values=["one"])
        other = DnsRecord(name=f"b.{base}", type="TXT", values=["other"])
        clash = DnsRecord(name=one.name, type="TXT", values=["two"])

        def change(create: list[DnsRecord], delete: list[DnsRecord]) -> HarnessResponse:
            body = DnsChange(zone=zone, create=create, delete=delete).to_dict()
            return self.launcher_call("POST", "/infra/dns/changes", zone, json_body=body)

        def names() -> set[tuple[str, tuple[str, ...]]]:
            found: set[tuple[str, tuple[str, ...]]] = set()
            cursor = ""
            for _ in range(50):
                r = self.launcher_call(
                    "GET",
                    f"/infra/dns/records?zone_id={zone.id}&zone_name={zone.name}&under={base}&cursor={cursor}",
                    zone,
                )
                page = DnsRecords.from_dict(self.body(r))
                found |= {(x.name, tuple(x.values)) for x in page.records}
                cursor = page.next_cursor
                if not cursor:
                    break
            return found

        change([], [one, other, clash])
        r = change([one], [])
        self.check("dns: a create answers 200", r.status_code == 200, self.status_detail(r))
        r = change([one], [])
        self.check(
            "dns: a create of the same record with the same values succeeds",
            r.status_code == 200,
            self.status_detail(r),
        )
        r = change([other, clash], [])
        self.check(
            "dns: a create of an existing name with other values answers 409 conflict",
            r.status_code == 409 and self.body(r).get("code") == "conflict",
            self.status_detail(r),
        )
        listed = names()
        self.check("dns: a refused change applied nothing", (other.name, ("other",)) not in listed, f"{sorted(listed)}")
        self.check(
            "dns: the listing under a name holds what was created", (one.name, ("one",)) in listed, f"{sorted(listed)}"
        )
        r = change([], [clash])
        self.check(
            "dns: a delete that does not match the record exactly removes nothing",
            r.status_code == 200 and (one.name, ("one",)) in names(),
            self.status_detail(r),
        )
        r1 = change([], [one])
        r2 = change([], [one])
        self.check(
            "dns: a delete answers 200, and again when the record is gone",
            r1.status_code == 200 and r2.status_code == 200 and (one.name, ("one",)) not in names(),
            f"first {self.status_detail(r1)}; second {self.status_detail(r2)}",
        )


def _route_checks(plugin: InfrastructurePlugin) -> tuple[list[Check], bool]:
    """The routes group, from the handler list alone; also whether a duplicate would stop the app from building."""
    from tlc_plugin_sdk.asgi_app import RESERVED_WORKER_PATHS, RESERVED_WORKER_PREFIXES

    seen: dict[tuple[str, str], int] = {}
    reserved: list[str] = []
    for handler in plugin.get_route_handlers():
        paths = {"/" + str(p).strip("/") for p in (getattr(handler, "paths", None) or ())}
        methods = {str(m).upper() for m in (getattr(handler, "http_methods", None) or ())}
        for p in paths:
            if p in RESERVED_WORKER_PATHS or any(p == r or p.startswith(r + "/") for r in RESERVED_WORKER_PREFIXES):
                reserved.append(p)
            for m in methods:
                seen[(m, p)] = seen.get((m, p), 0) + 1
    duplicates = sorted(f"{m} {p}" for (m, p), n in seen.items() if n > 1)
    checks = [
        Check("routes: no handler on a reserved worker path", not reserved, ", ".join(sorted(reserved))),
        Check(
            "routes: no duplicate method+path (a settings layer next to hand-rolled /settings)",
            not duplicates,
            ", ".join(duplicates),
        ),
    ]
    return checks, bool(duplicates)


def _ok(response: HarnessResponse) -> bool:
    return 200 <= response.status_code < 300


def _is_error_body(text: str) -> bool:
    try:
        data = json.loads(text)
    except ValueError:
        return False
    return (
        isinstance(data, dict)
        and set(data) == _ERROR_KEYS
        and isinstance(data["detail"], str)
        and data["code"] in ERROR_CODES
        and isinstance(data["remedy"], str)
        and (data["retry_after_s"] is None or isinstance(data["retry_after_s"], (int, float)))
    )


def check_provider(
    plugin: InfrastructurePlugin,
    *,
    plugin_id: str,
    config_root: str | Path | None = None,
    node_type: str = "",
    create_nodes: bool = False,
    create_deployments: bool = False,
    dns_zone: DnsZone | None = None,
    live_storage: bool = False,
    skip: Iterable[str] = (),
    headers: dict[str, str] | None = None,
    unattended_s: float = 0.0,
    node_storage_probe: Callable[[CreateNodeResponse], bool] | None = None,
    node_options: Mapping[str, str] | None = None,
) -> ConformanceReport:
    """Drive ``plugin`` through its routes and report every check.

    Args:
        plugin: The provider.
        plugin_id: The manifest id a host would hydrate onto it.
        config_root: A scratch settings root (see :class:`~tlc_plugin_sdk.harness.PluginHarness`);
            a temporary directory when ``None``. The real ``~/.3lc-plugin-configs`` is never used.
        node_type: The node type to create and check (default: the first in ``nodes.types``).
        node_options: The ``options`` to create and check a node with, by field key (default:
            every declared option that has a ``default``). Give them for a provider with a
            required option that has none.
        create_nodes: Run the node lifecycle checks (create, state, diagnostics, delete).
        create_deployments: Run the deployment lifecycle checks (prepare, create, state, list,
            delete, sweep), naming the deployment by its address.
        dns_zone: A zone the DNS checks may write under ``_3lc-conformance.<name>``; ``None``
            runs only the DNS checks that write nothing.
        live_storage: Run ``list_objects`` and a transfer dry-run against the first listed storage.
        skip: Group names (:data:`GROUPS`) not to run.
        headers: The Connection headers to send on every call that acts on an account
            (:func:`connection_headers`). Default: an ``AMBIENT`` binding for the provider, and
            none for a provider whose capabilities declare no account.
        node_storage_probe: Provider test adapter that verifies a created node's declared storage access,
            including denied locations. Run with each supported Connection mode via ``headers``. A fake
            adapter proves configuration only; real authorization needs a probe executed as the node.
            Omitted, the report marks storage behavior unverified. Exceptions fail the check and cleanup continues.
        unattended_s: With ``create_nodes``, above zero: create a node with an idle TTL of
            :data:`UNATTENDED_IDLE_TTL_S`, never talk to its agent, and wait this long for it to read
            ``exited``, ``terminated`` or ``gone``. Leave room for the boot before the TTL starts to count.
            For a real account: a faked cloud has no machine to end itself.

    Returns:
        The report.
    """
    skipped = set(skip)
    route_checks, duplicates = _route_checks(plugin) if "routes" not in skipped else ([], False)
    if duplicates:
        # Litestar refuses to build an app with two handlers on one method and path: nothing else can run.
        return ConformanceReport(checks=route_checks, operations=provided_operations(plugin))
    with tempfile.TemporaryDirectory(prefix="tlc-conformance-") as scratch:
        root = Path(config_root) if config_root is not None else Path(scratch)
        from tlc_plugin_sdk.harness import PluginHarness

        with PluginHarness(plugin, plugin_id=plugin_id, config_root=root) as h:
            run = _Run(
                plugin,
                h,
                plugin_id=plugin_id,
                headers=headers,
                config_root=root,
                node_type=node_type,
                create_nodes=create_nodes,
                create_deployments=create_deployments,
                dns_zone=dns_zone,
                live_storage=live_storage,
                unattended_s=unattended_s,
                node_storage_probe=node_storage_probe,
                node_options=node_options,
            )
            loaded = run.load_capabilities()
            if "shape" not in skipped:
                run.shape()
            if loaded:
                groups: tuple[tuple[str, Any], ...] = (
                    ("connect", run.connect),
                    ("lifecycle", run.lifecycle if create_nodes else None),
                    ("check", run.node_check),
                    ("settings", run.settings),
                    ("storage", run.storage),
                    ("catalog", run.catalog),
                    ("deployments", run.deployments),
                    ("dns", run.dns),
                    ("errors", run.errors),
                )
                from tlc_plugin_sdk.infrastructure.deployment_boot import rendered_scripts
                from tlc_plugin_sdk.infrastructure.routes import left_out

                with rendered_scripts() as scripts, left_out() as dropped:
                    for group, fn in groups:
                        if group not in skipped and fn is not None:
                            fn()
                run.script_schemes(scripts)
                run.nothing_left_out(dropped)
    return ConformanceReport(checks=[*run.checks, *route_checks], operations=provided_operations(plugin))


def assert_conformant(plugin: InfrastructurePlugin, *, plugin_id: str, **options: Any) -> None:
    """Run :func:`check_provider` and raise ``AssertionError`` with the report when a check fails.

    Args:
        plugin: The provider.
        plugin_id: The manifest id.
        **options: As :func:`check_provider`.

    Raises:
        AssertionError: With ``report.text()``.
    """
    report = check_provider(plugin, plugin_id=plugin_id, **options)
    if not report.ok:
        raise AssertionError(report.text())


def _inherited_key_problem(script: str, environment: Mapping[str, str]) -> str:
    """What is wrong with how a script whose environment is inherited holds the agent key back; ``""`` if nothing.

    Inherited, the TLS names are exported: the script's first step after its preamble must move each one the
    agent gets into an unexported shell variable and unset it, and no line after it but the agent's start may
    name them or those variables.
    """
    from tlc_plugin_sdk.infrastructure.node_boot import TLS_CERT_ENV, TLS_KEY_ENV, TLS_MODE_ENV

    every = (TLS_CERT_ENV, TLS_KEY_ENV, TLS_MODE_ENV)
    names = [name for name in every if name in environment]
    lines = script.splitlines()
    first = lines.index("trap boot_exit EXIT") + 1 if "trap boot_exit EXIT" in lines else 0
    if first < len(lines) and lines[first].startswith("{ _tlc_xtrace="):
        first += 1
    held = list(itertools.takewhile(lambda line: line.startswith("declare +x "), lines[first:]))
    unheld = [name for name in names if f'declare +x _{name.lower()}="${name}"' not in held]
    if unheld:
        return f"{', '.join(unheld)} not held as the script's first step"
    step = lines[first + len(held)] if first + len(held) < len(lines) else ""
    if not step.startswith("unset ") or not set(names) <= set(step.split()[1:]):
        return f"{', '.join(names)} not unset as the script's first step"
    words = (*every, *(f"_{name.lower()}" for name in every))
    mentions = [line for line in lines[first + len(held) + 1 :] if any(word in line for word in words)]
    starts = [
        line
        for line in mentions
        if "tlc_compute.node_agent" in line
        and " exec " in f" {line}"
        and all(f'{name}="$_{name.lower()}" ' in line for name in names)
    ]
    if len(mentions) != 1 or len(starts) != 1:
        return f"{len(mentions)} line(s) after the hold name the TLS values; only the agent's start may"
    return ""


def assert_node_script(
    script: str, *, secrets: Iterable[str] = (), max_bytes: int | None = None, ends_itself: bool = False
) -> None:
    """Check a rendered node boot script the way a provider's tests should: valid bash, no secret, fits.

    The script must start with ``#!/bin/bash``, pass ``bash -n`` (skipped where there is no bash), hold
    none of ``secrets`` (the values a provider's channel must not carry, such as a token the container's
    environment carries instead), and be at most ``max_bytes`` long in UTF-8 (the channel's cap: EC2's
    16 KB of user data, Azure's 64 KB of custom data).

    ``ends_itself`` is for the script of a node with an idle TTL that nothing but the node itself may be left
    to end (a cloud VM, a container the platform keeps once its process has ended): the script must give the
    agent a terminate command of its own, and run it when the boot fails or never brings the agent up, as
    :func:`~tlc_plugin_sdk.infrastructure.node_boot.render_node_script` does whenever it writes a terminate
    script. A script that starts the agent beside itself runs on a machine of the node's own, and must also
    end in a power-off whatever the provider's removal did; one that becomes the agent (a container's) cannot.

    Raises:
        AssertionError: Naming what is wrong, never a secret's value.
    """
    import shutil
    import subprocess

    if not script.startswith("#!/bin/bash\n"):
        msg = "The node script does not start with #!/bin/bash"
        raise AssertionError(msg)
    bash = shutil.which("bash")
    if bash is not None:
        done = subprocess.run([bash, "-n"], input=script, text=True, capture_output=True, check=False)
        if done.returncode != 0:
            msg = f"The node script is not valid bash: {done.stderr.strip()[:400]}"
            raise AssertionError(msg)
    leaked = [index for index, secret in enumerate(secrets) if secret and secret in script]
    if leaked:
        msg = f"The node script holds secret number(s) {', '.join(str(i) for i in leaked)} of those given"
        raise AssertionError(msg)
    size = len(script.encode("utf-8"))
    if max_bytes is not None and size > max_bytes:
        msg = f"The node script is {size} bytes, over the {max_bytes} its channel takes"
        raise AssertionError(msg)
    if ends_itself:
        from tlc_plugin_sdk.infrastructure.node_boot import BOOT_DEADLINE_S, BOOT_FAILURE_GRACE_S

        needed = {
            "a terminate command for the agent": "\nexport TLC_NODE_TERMINATE_CMD=",
            "an end to a boot that never brings the agent up": f"sleep {BOOT_DEADLINE_S}; for look in 1 2 3 4 5 6; do ",
            "an end to a boot that failed": f"sleep {BOOT_FAILURE_GRACE_S}; for attempt in 1 2 3; do /bin/bash ",
        }
        if not re.search(r"^(?:[A-Z_]+=\S+ )*exec .* -m tlc_compute\.node_agent ", script, re.MULTILINE):
            needed["a power-off after the provider's removal"] = "\nshutdown -P now || poweroff -f\n"
        missing = [what for what, text in needed.items() if text not in script]
        if script.count("\nexport TLC_NODE_TERMINATE_CMD=") > 1:
            missing.append("a single terminate command (the script sets the agent's twice)")
        if missing:
            msg = f"The node script does not end an unattended node. It lacks {', '.join(missing)}"
            raise AssertionError(msg)


def _script_schemes(script: str) -> list[str] | None:
    """The object-store schemes a deployment script binds its Object Service to; ``None`` when it binds none."""
    from tlc_plugin_sdk.infrastructure.deployment_boot import ALLOWED_URLS_ENV

    found = re.search(rf"^{ALLOWED_URLS_ENV}=\"?([^\"\n]*)\"?$", script, flags=re.MULTILINE)
    if found is None:
        return None
    return sorted(entry[: -len("://")] for entry in found.group(1).split(",") if entry.endswith("://"))


def assert_deployment_script(script: str, *, storage: StorageLocationSchema | None) -> None:
    """Check a rendered deployment boot script against the storage the provider declares.

    The Object Service of a full deployment is bound to URL schemes (``TLC_SERVICE_ALLOWED_URLS``), and a
    host decides from the declared ``schemes`` whether a deployment reaches a location. The two must be
    the same set: a scheme served and not declared is a location the host wrongly sets aside, one
    declared and not served a location the deployment is given and refuses.

    :func:`check_provider` runs the same check on every script the provider renders while its deployment
    lifecycle is checked (``create_deployments=True``). Call this from a test of the script alone, with the
    script your provider renders for a full deployment and your capabilities' ``permissions.storage``.

    Args:
        script: The script, as :func:`~tlc_plugin_sdk.infrastructure.deployment_boot.render_deployment_script`
            returned it for a deployment whose Object Service is bound.
        storage: The declared storage schema; ``None`` for a provider without an object store.

    Raises:
        AssertionError: The script binds no Object Service, or the bound and the declared schemes differ.
    """
    from tlc_plugin_sdk.infrastructure.deployment_boot import ALLOWED_URLS_ENV

    served = _script_schemes(script)
    if served is None:
        msg = (
            f"The deployment script sets no {ALLOWED_URLS_ENV}: render a full deployment with the Object Service bound"
        )
        raise AssertionError(msg)
    declared = sorted(storage.schemes) if storage is not None else []
    if served != declared:
        msg = (
            f"The deployment's Object Service serves the schemes {served} and permissions.storage declares "
            f"{declared}: pass the declared schema to render_deployment_script(storage=...)"
        )
        raise AssertionError(msg)


# ── The reference provider ─────────────────────────────────────────────────────


@dataclass
class FakeSettings:
    """The settings of :class:`FakeProvider`: a secret, a node-type list and an env dict."""

    id: str = "default"
    created: str = ""
    last_run: str | None = None
    api_key: str = secret(
        label="Fake API key", help="Any value works; the provider is in memory.", placeholder="fake-…"
    )
    node_types: list[str] = option(default_factory=lambda: ["fake-gpu", "fake-cpu"], label="Node types")
    default_storage: str = "fake-data"
    extra_env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, repr=False)
class FakeCredential:
    """What :class:`FakeProvider`'s resolver returns for a ``KEYLESS`` Connection: its own credential class.

    Attributes:
        connection_id: The Connection it was exchanged for.
        access_token: The short-lived value. Never in a repr; scrubbed from error answers.
        account: The account it is in.
        expires_at: ISO-8601 expiry.
    """

    connection_id: str
    access_token: str
    account: dict[str, str] = field(default_factory=dict)
    expires_at: str = "2099-01-01T00:00:00+00:00"

    def __repr__(self) -> str:
        return f"FakeCredential(connection_id={self.connection_id!r}, access_token='***')"

    def secret_values(self) -> list[str]:
        """The token."""
        return [self.access_token]


_FAKE_URL = re.compile(r"^fake://([^/]+)/?(.*)$")
_FAKE_ACCOUNT = {"account_id": "000000000000"}
_FAKE_LOCATIONS = ("fake-1", "fake-2")
_FAKE_IMAGES = {"fake-os-1": "Fake OS 1", "fake-os-2": "Fake OS 2"}
_FAKE_HOST = "fake-host-principal"


def _fake_offers() -> dict[str, list[Offer]]:
    """What the fake offers, by catalog purpose."""
    return {
        "gpu_node": [
            Offer(
                id="fake-gpu",
                label="Fake GPU",
                description="One fake GPU.",
                vcpus=8,
                memory_gb=32.0,
                gpu_name="Fake T1000",
                gpu_count=1,
                gpu_memory_gb=24.0,
                hourly=1.5,
                hourly_spot=0.5,
                available=True,
                capacity="High",
                recommended=True,
                cells={"family": "Fake T", "disk_gb": 100},
            ),
            Offer(
                id="fake-gpu-xl",
                label="Fake GPU XL",
                vcpus=32,
                memory_gb=128.0,
                gpu_name="Fake T1000",
                gpu_count=4,
                gpu_memory_gb=24.0,
                hourly=6.0,
                available=False,
                unavailable_reason="Your fake quota for this family is zero.",
            ),
        ],
        "cpu_node": [Offer(id="fake-cpu", label="Fake CPU", vcpus=4, memory_gb=16.0, hourly=0.2, available=True)],
        "deployment": [
            Offer(id="fake-small", label="Small", vcpus=2, memory_gb=8.0, hourly=0.1, available=True, recommended=True),
            Offer(id="fake-large", label="Large", vcpus=8, memory_gb=32.0, hourly=0.4, available=True),
        ],
    }


def _fake_columns() -> list[CatalogColumn]:
    return [
        CatalogColumn(key="family", label="Family"),
        CatalogColumn(key="disk_gb", label="Disk (GB)", type="float"),
    ]


def _split(url: str) -> tuple[str, str]:
    """``("bucket", "prefix")`` of a ``fake://bucket/prefix`` URL."""
    m = _FAKE_URL.match(str(url or ""))
    if not m:
        msg = f"'{str(url)[:60]}' is not a fake:// URL"
        raise InvalidRequest(msg)
    return m.group(1), m.group(2).strip("/")


def _canonical(permissions: ConnectionPermissions) -> ConnectionPermissions:
    """The permissions as the fake stores them: locations without a trailing slash, sorted, no duplicates."""
    rules = sorted({(rule.location.rstrip("/"), rule.access) for rule in permissions.storage})
    return ConnectionPermissions(
        deployments=permissions.deployments,
        nodes=permissions.nodes,
        storage=[StorageRule(location=location, access=access) for location, access in rules],
        options={key: permissions.options[key] for key in sorted(permissions.options)},
    )


class FakeProvider(InfrastructurePlugin, NodeProvider, DeploymentProvider, StorageFacet, CatalogFacet, DnsFacet):
    """Every operation of the contract, in memory: the SDK's reference provider.

    Nodes and deployments live in dicts keyed by provider id and are idempotent on the host's id;
    storage is one ``{key: bytes}`` per bucket under ``fake://<bucket>/``; transfers and bundles
    run the SDK engines over that dict; the DNS zone is a dict per zone id with the atomic-change
    semantics of the contract; catalogs answer static offers. It declares all three access
    methods and resolves ``KEYLESS`` itself, to a :class:`FakeCredential`: a binding whose
    ``access`` says ``role_name = "refused"`` is refused.

    Attributes:
        nodes: ``{provider_id: record}``; a record says what the create call carried, including
            the ``connection`` id and the ``credential`` class the call acted with.
        deployments: ``{provider_id: record}``, likewise.
        zones: ``{zone_id: {(name, type): DnsRecord}}``.
        buckets: ``{bucket: {key: bytes}}``.
        leftovers: Resource names a sweep finds unowned and releases.
        shared_ingress: Whether ``check_deployment`` answers an ``ingress_key`` in a zone, so
            that ``prepare_deployment`` has a validation record to ask for.
        requires_connection: What capabilities say.
        identity_token_audience: Set by :meth:`require_identity_token`: the ``KEYLESS`` method then
            declares ``identity_token`` and ``paste_back``, and its resolver needs the token.
        identity_tokens: The Connection id of every identity token the resolver was handed.
    """

    settings = PluginSettings(FakeSettings, "fake")

    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.deployments: dict[str, dict[str, Any]] = {}
        self.zones: dict[str, dict[tuple[str, str], DnsRecord]] = {}
        self.buckets: dict[str, dict[str, bytes]] = {
            "fake-data": {"train/a.jpg": b"a" * 10, "train/b.jpg": b"b" * 20, "readme.txt": b"hello"}
        }
        self.leftovers: list[str] = []
        #: The account refuses to enumerate storage, as a credential scoped to named storage is refused.
        self.refuse_storage_listing = False
        self.shared_ingress = True
        self.requires_connection = False
        self.node_access: dict[str, dict[str, Any]] = {}
        self._transfers: dict[str, TransferRegistry] = {}
        self._bundles: dict[str, BundleRegistry] = {}
        self.identity_token_audience = ""
        self.identity_tokens: list[str] = []
        register_resolver("fake", self.resolve_keyless)

    def require_identity_token(self, audience: str = "api://fake-token-exchange") -> None:
        """Make the ``KEYLESS`` method one that needs a host-minted identity token for ``audience``."""
        self.identity_token_audience = audience
        register_resolver("fake", self.resolve_keyless, token_audience=audience)

    def get_ui_fragment(self) -> str:
        return "<div>fake provider</div>"

    # ── the credential seam ──

    def resolve_keyless(self, request: ResolveRequest) -> Ambient | FakeCredential:
        """The fake's ``KEYLESS`` resolver, registered for provider ``fake`` when a fake is built."""
        binding = request.binding
        if request.identity_token is not None:
            self.identity_tokens.append(request.identity_token.connection_id)
        if binding.access.get("role_name") == "refused":
            msg = "The fake account refused to let this host in"
            raise CredentialUnavailable(msg, remedy="Use a role_name other than 'refused'.")
        if binding.access.get("deployment_of") == _FAKE_HOST:
            return Ambient(provider=binding.provider, account=dict(binding.account), defaults=dict(binding.defaults))
        return FakeCredential(
            connection_id=binding.id,
            access_token=f"fake-session-{binding.id}",
            account=dict(binding.account) or dict(_FAKE_ACCOUNT),
        )

    @staticmethod
    def _acting() -> dict[str, Any]:
        """Which Connection, credential and use the current call acts with, for a record."""
        binding = current_connection()
        credential = current_credential()
        use = current_use()
        return {
            "connection": binding.id if binding is not None else "",
            "connection_kind": binding.kind if binding is not None else "",
            "credential": type(credential).__name__ if credential is not None else "",
            "resource_id": use.resource_id if use is not None else "",
            "source_identity": use.source_identity if use is not None else "",
        }

    @staticmethod
    def _account() -> dict[str, str]:
        binding = current_connection()
        return dict(binding.account) if binding is not None and binding.account else dict(_FAKE_ACCOUNT)

    @staticmethod
    def _default_location() -> str:
        binding = current_connection()
        return (binding.defaults.get("location") if binding is not None else "") or _FAKE_LOCATIONS[0]

    # ── capabilities ──

    def capabilities(self) -> CapabilitiesResponse:
        s = self.settings.load()  # ty: ignore[missing-union-attribute]
        return CapabilitiesResponse(
            provider="fake",
            display_name="Fake cloud",
            requires_connection=self.requires_connection,
            account=AccountSchema(
                noun="Fake account",
                fields=[
                    FormField(
                        key="account_id",
                        label="Account id",
                        help="The twelve digits of the fake account.",
                        example="000000000000",
                        pattern=r"^\d{12}$",
                        max_length=12,
                    )
                ],
                defaults=[
                    FormField(
                        key="location",
                        label="Default location",
                        kind="select",
                        required=False,
                        choices=[Choice(id=loc, label=f"Fake region {loc[-1]}") for loc in _FAKE_LOCATIONS],
                        default=_FAKE_LOCATIONS[0],
                    )
                ],
                help="Any twelve digits work; the provider is in memory.",
            ),
            access_methods=[
                AccessMethod(
                    kind="KEYLESS",
                    label="Uses access you grant to 3LC",
                    summary="You create a role in the fake account that trusts this host.",
                    preferred=True,
                    grants=True,
                    fields=[
                        FormField(
                            key="role_name", label="Role name", example="3lc-fake", default="3lc-fake", max_length=64
                        )
                    ],
                    identity_token=(
                        IdentityTokenSpec(audience=self.identity_token_audience)
                        if self.identity_token_audience
                        else None
                    ),
                    paste_back=(
                        [FormField(key="client_id", label="Client id", example="00000000-0000", max_length=64)]
                        if self.identity_token_audience
                        else []
                    ),
                ),
                AccessMethod(
                    kind="AMBIENT",
                    label="Uses this machine's own sign-in",
                    summary="The Compute Service acts as itself.",
                    purposes=["nodes", "storage"],
                ),
                AccessMethod(
                    kind="SECRET",
                    label="Uses an API key you store",
                    purposes=["nodes", "storage"],
                    fields=[FormField(key="api_key", label="API key", kind="secret", secret=True, example="fake-…")],
                ),
            ],
            host=HostIdentity(display="Fake host", matches={"setup_identity": _FAKE_HOST}),
            permissions=PermissionSchema(
                options=[
                    PermissionOption(
                        key="deployment_nodes",
                        label="Deployments may start their own nodes",
                        purpose="deployments",
                        default=True,
                        operations=["node.create", "node.describe", "node.terminate"],
                    )
                ],
                storage=StorageLocationSchema(
                    scheme="fake",
                    example="fake://fake-data/projects",
                    pattern=r"^fake://[a-z0-9*-]+(/.*)?$",
                    access_modes=["read", "read_write_no_delete", "read_write"],
                    help="A bucket, or a folder in one. * matches any run of characters.",
                ),
                node_storage="always",
            ),
            nodes=NodeCapabilities(
                kinds=["gpu", "cpu"],
                types=list(s.node_types),
                type_label="Fake machine",
                pricing=["on_demand", "spot"],
                storage_access=["identity", "ambient"],
                options=[
                    FormField(
                        key="image",
                        label="Image",
                        kind="select",
                        required=False,
                        help="What the node boots from.",
                        choices=[Choice(id=image, label=label) for image, label in _FAKE_IMAGES.items()],
                        default="fake-os-1",
                    ),
                    FormField(
                        key="disk_gb",
                        label="Disk size (GB)",
                        required=False,
                        help="A disk of the node's own, billed while the node exists.",
                        example="100",
                        pattern=r"[1-9][0-9]{0,3}",
                        max_length=4,
                    ),
                ],
                create_page=CreatePage(intents=["like_node", "for_plugin"]),
            ),
            deployments=DeploymentCapabilities(certificate="provider", shared_ingress=True, sslip=True),
            **self.readiness(),
        )

    # ── connect an account ──

    def describe_grant(self, request: GrantRequest) -> Grant:
        if request.kind != "KEYLESS":
            msg = "Only the granted access method has a grant to describe"
            raise InvalidRequest(msg, remedy="Ask for the grant of a KEYLESS Connection.")
        role = request.access.get("role_name") or "3lc-fake"
        account = request.account.get("account_id") or _FAKE_ACCOUNT["account_id"]
        permissions = _canonical(request.permissions)
        update = request.action == "update"
        creates: dict[str, list[str]] = {}
        if permissions.deployments:
            creates["deployments"] = [f"A role {role}-deployment that a managed deployment runs as."]
        if permissions.nodes:
            creates["nodes"] = [f"A role {role}-node that a node runs as."]
        if permissions.storage:
            creates["storage"] = [f"{rule.access} access to {rule.location}" for rule in permissions.storage]
        trusts = _FAKE_HOST
        if request.identity is not None:
            trusts = f"{request.identity.issuer} as {request.identity.subject}"
        document = {"role": role, "trusts": trusts, "permissions": permissions.to_dict()}
        return Grant(
            summary=f"{'Updates' if update else 'Creates'} the role {role} in fake account {account}.",
            action=request.action,
            link=f"https://console.fake.invalid/grants/{request.action}?connection={request.connection_id}",
            link_label="Open the fake console",
            steps=["Open the link.", "Review what is created.", "Choose Apply and wait for it to complete."],
            creates=creates,
            trusts=f"The fake principal {trusts}",
            files=[GrantFile(name="3lc-connection.json", content=json.dumps(document, sort_keys=True))],
            command="fake grants apply --file 3lc-connection.json",
            permissions=permissions,
            access={"role_name": role, "node_identity": f"{role}-node", "setup_identity": _FAKE_HOST},
            version="1",
            console_url=f"https://console.fake.invalid/grants/{request.connection_id}",
            notes=["Delete the role to revoke the access."],
        )

    def prepare_grant_update(self, request: GrantUpdateRequest) -> GrantUpdate:
        if _canonical(request.installed.permissions) == _canonical(request.pending):
            return GrantUpdate(
                status="no_changes",
                detail="The installed grant already allows this.",
                revision=request.revision,
                pending_revision=request.pending_revision,
            )
        binding = current_connection()
        name = binding.id if binding is not None else ""
        return GrantUpdate(
            status="ready",
            detail="A change is ready for review.",
            review_url=f"https://console.fake.invalid/grants/{name}/changes/{request.pending_revision}",
            revision=request.revision,
            pending_revision=request.pending_revision,
        )

    def verify_connection(self, request: VerifyRequest) -> ConnectionVerification:
        binding = current_connection()
        kind = binding.kind if binding is not None else "AMBIENT"
        account = self._account()
        observation = None
        if binding is not None and kind == "KEYLESS":
            observation = GrantObservation(
                permissions=binding.permissions or ConnectionPermissions(nodes=True),
                account=account,
                resource_ref=binding.grant_ref or f"fake:grant/{binding.id}",
                status="complete",
                version="1",
            )
        checks = []
        for root in request.storage_roots:
            try:
                reachable = _split(root.url)[0] in self.buckets
            except InvalidRequest:
                reachable = False
            checks.append(
                PreflightCheck(
                    name=root.url,
                    level="ok" if reachable else "warning",
                    detail="" if reachable else "Not found.",
                )
            )
        return ConnectionVerification(
            identity=f"fake:{kind.lower()}:{account.get('account_id', '')}",
            account=account,
            account_label=f"Fake account {account.get('account_id', '')}",
            checked=["resolve", "whoami"],
            checks=checks,
            observation=observation,
            facts={"Grant version": "1"} if observation is not None else {},
        )

    def connection_node_access(self, request: NodeAccessRequest, *, apply: bool = False) -> ConnectionNodeAccess:
        binding = current_connection()
        key = binding.id if binding is not None else ""
        state = self.node_access.setdefault(key, {"ready": False, "rules": [], "revision": "0"})
        if apply:
            if request.storage_access is not None:
                if request.expected_revision and request.expected_revision != state["revision"]:
                    msg = "The node access setup changed since it was reviewed"
                    raise Conflict(msg, remedy="Review the current setup and apply again.")
                state["rules"] = list(request.storage_access.get("rules") or [])
            state["ready"] = True
            state["revision"] = str(int(state["revision"]) + 1)
        return ConnectionNodeAccess(
            supported=True,
            ready=bool(state["ready"]),
            detail="Nodes reach storage as the fake node identity."
            if state["ready"]
            else "The fake node identity is not set up.",
            action_label="" if state["ready"] else "Set up node access",
            checks=[PreflightCheck(name=root.url, detail=root.access) for root in request.storage_roots],
            storage_access={"rules": list(state["rules"])},
            revision=str(state["revision"]),
        )

    def storage_candidates(self) -> StorageCandidates:
        return StorageCandidates(
            items=[StorageCandidate(location=f"fake://{b}", label=b) for b in sorted(self.buckets)][:2000]
        )

    # ── nodes ──

    def create_node(self, request: CreateNodeRequest) -> CreateNodeResponse:
        s = self.settings.load()  # ty: ignore[missing-union-attribute]
        if request.node_type not in s.node_types:
            msg = f"'{request.node_type[:40]}' is not a configured node type"
            raise InvalidRequest(msg, remedy="Choose one of the configured node types.")
        location = request.location or self._default_location()
        if location not in _FAKE_LOCATIONS:
            msg = f"'{location[:40]}' is not a fake location"
            raise InvalidRequest(msg, remedy=f"Choose one of {', '.join(_FAKE_LOCATIONS)}.")
        provider_id = f"fake-{request.node_id}"
        existing = self.nodes.get(provider_id)
        if existing is not None and existing["state"] != "terminated":
            response: CreateNodeResponse = existing["response"]
            return response
        from tlc_plugin_sdk.infrastructure.node_boot import MACHINE, render_node_script

        render_node_script(request, layout=MACHINE, default_compute_spec="3lc-compute")
        acting = self._acting()
        access = {"KEYLESS": "identity", "AMBIENT": "ambient"}.get(acting["connection_kind"], "none")
        node: dict[str, Any] = {
            "state": "running",
            "kind": request.kind,
            "owner": request.owner,
            "host_id": request.host_id,
            "type": request.node_type,
            "location": location,
            "pricing": request.pricing or "on_demand",
            "storage_roots": [root.to_dict() for root in request.storage_roots],
            "tags": {"3lc": "node", "3lc-id": request.node_id, "3lc-owner": request.owner, "3lc-host": request.host_id},
            # Nothing talks to a fake node's agent, so its idle TTL counts from its creation.
            "ends_at": time.monotonic() + request.idle_ttl_s if request.idle_ttl_s > 0 else None,
            **acting,
        }
        binding = current_connection()
        identity = (
            (binding.access.get("node_identity", "") if binding is not None else "") if access == "identity" else ""
        )
        offer = next((o for offers in _fake_offers().values() for o in offers if o.id == request.node_type), None)
        rows = [DetailRow(label="Image", value=_FAKE_IMAGES[request.options.get("image") or "fake-os-1"])]
        if request.options.get("disk_gb"):
            rows.append(DetailRow(label="Disk", value=f"{request.options['disk_gb']} GB, billed by Fake"))
        node["response"] = CreateNodeResponse(
            provider_id=provider_id,
            agent_url=f"https://fake:{request.agent_port}",
            pricing=node["pricing"],
            hourly_rate=0.5 if node["pricing"] == "spot" else 1.5,
            currency="USD",
            location=f"Fake region {location[-1]}",
            location_id=location,
            identity=identity or ("fake-node" if access == "identity" else ""),
            storage_access="identity" if access == "identity" else "ambient" if access == "ambient" else "none",
            size=NodeSize.from_offer(offer) if offer is not None else None,
            rows=rows,
        )
        self.nodes[provider_id] = node
        created: CreateNodeResponse = node["response"]
        return created

    def node_state(self, provider_id: str) -> NodeStateResponse:
        node = self.nodes.get(provider_id)
        if node is None:
            return NodeStateResponse(state="gone", detail="no such node")
        ends_at = node.get("ends_at")
        if node["state"] == "running" and ends_at is not None and time.monotonic() >= ends_at:
            node["state"] = "terminated"
        created: CreateNodeResponse = node["response"]
        return NodeStateResponse(
            state=node["state"],
            pricing=created.pricing,
            hourly_rate=created.hourly_rate,
            currency=created.currency,
            location=created.location,
            location_id=created.location_id,
            size=created.size,
            rows=list(created.rows),
        )

    def node_diagnostics(self, provider_id: str) -> NodeStateResponse:
        state = self.node_state(provider_id)
        if state.state == "gone":
            return state
        state.bootstrap_history = ["Starting node agent"]
        state.bootstrap_detail = "Starting node agent"
        state.bootstrap_failed = False
        return state

    def delete_node(self, provider_id: str) -> NodeStateResponse:
        node = self.nodes.get(provider_id)
        if node is None:
            return NodeStateResponse(state="gone", detail="no such node")
        node["state"] = "terminated"
        return NodeStateResponse(state="terminated")

    def check_node(self, request: NodeCheckRequest) -> PreflightResponse:
        s = self.settings.load()  # ty: ignore[missing-union-attribute]
        node_type = request.node_type or (s.node_types[0] if s.node_types else "")
        location = request.location or self._default_location()
        checks = [
            PreflightCheck(name="node type", detail=node_type)
            if node_type in s.node_types
            else PreflightCheck(
                name="node type",
                level="blocked",
                detail=f"'{node_type[:40]}' is not a configured node type.",
                remedy="Choose one of the configured node types.",
            ),
            PreflightCheck(name="location", detail=location)
            if location in _FAKE_LOCATIONS
            else PreflightCheck(
                name="location",
                level="blocked",
                detail=f"'{location[:40]}' is not a fake location.",
                remedy=f"Choose one of {', '.join(_FAKE_LOCATIONS)}.",
            ),
        ]
        ok = all(c.level != "blocked" for c in checks)
        return PreflightResponse(ok=ok, checks=checks, summary="ready" if ok else "not ready")

    # ── storage ──

    def storage_capabilities(self) -> StorageCapabilities:
        return StorageCapabilities(kind="bucket", label="Fake bucket", default_id=self.settings.load().default_storage)  # ty: ignore[missing-union-attribute]

    def list_storage(self, *, fallback_url: str = "") -> StorageListing:
        if self.refuse_storage_listing:
            msg = "The fake account does not let these credentials list its buckets"
            raise PermissionDenied(msg)
        default = self.settings.load().default_storage  # ty: ignore[missing-union-attribute]
        return StorageListing(
            capabilities=self.storage_capabilities(),
            storage=[
                StorageItem(
                    id=b,
                    name=b,
                    url=f"fake://{b}",
                    kind="bucket",
                    region="fake-1",
                    default=b == default,
                    access=self._storage_access(f"fake://{b}"),
                )
                for b in sorted(self.buckets)
            ],
            regions=[Region(id="fake-1", name="Fake region 1")],
        )

    def named_storage(self, location: str) -> StorageItem | None:
        try:
            bucket = _split(location)[0]
        except InvalidRequest:
            return None
        url = f"fake://{bucket}"
        return StorageItem(id=bucket, name=bucket, url=url, region="fake-1", access=self._storage_access(url))

    @staticmethod
    def _storage_access(url: str) -> StorageAccess | None:
        """What the Connection's installed storage rules allow in ``url``; ``None`` without rules."""
        binding = current_connection()
        if binding is None or binding.permissions is None or not binding.permissions.storage:
            return None
        grants = [
            StorageGrant(
                url=rule.location,
                read=True,
                write=rule.access != "read",
                delete=rule.access == "read_write",
            )
            for rule in binding.permissions.storage
            if rule.location == url or rule.location.startswith(url + "/")
        ]
        return StorageAccess(browse=bool(grants), delete_location=False, bundle=bool(grants), grants=grants)

    def create_storage(self, request: CreateStorageRequest) -> StorageItem:
        if request.name in self.buckets:
            msg = f"A bucket called '{request.name}' exists already"
            raise InvalidRequest(msg)
        self.buckets[request.name] = {}
        return StorageItem(
            id=request.name, name=request.name, url=f"fake://{request.name}", kind="bucket", region="fake-1"
        )

    def delete_storage(self, storage_id: str) -> StorageDeleted:
        if storage_id not in self.buckets:
            msg = f"No bucket called '{storage_id}'"
            raise NotFound(msg)
        del self.buckets[storage_id]
        return StorageDeleted(deleted=True, id=storage_id)

    def _bucket(self, url: str) -> tuple[str, str, dict[str, bytes]]:
        bucket, prefix = _split(url)
        objects = self.buckets.get(bucket)
        if objects is None:
            msg = f"No bucket called '{bucket}'"
            raise NotFound(msg)
        return bucket, prefix, objects

    def presign(self, request: PresignRequest) -> PresignResponse:
        bucket, prefix, _ = self._bucket(request.url)
        items = [
            {
                "path": str(f.get("path", "")),
                "key": f"{prefix}/{f.get('path', '')}".strip("/"),
                "url": f"fake://{bucket}/{prefix}/{f.get('path', '')}".replace("//", "/").replace("fake:/", "fake://"),
                "method": "PUT" if request.mode == "upload" else "GET",
            }
            for f in request.files
        ]
        if request.mode == "download":
            return PresignResponse(expires_s=3600, downloads=items, region="fake-1")
        return PresignResponse(expires_s=3600, uploads=items, region="fake-1")

    def list_objects(self, url: str, *, next_token: str = "") -> ObjectListing:
        bucket, prefix, objects = self._bucket(url)
        base = f"{prefix}/" if prefix else ""
        prefixes: dict[str, str] = {}
        files: list[dict[str, Any]] = []
        for key in sorted(objects):
            if not key.startswith(base):
                continue
            rest = key[len(base) :]
            if "/" in rest:
                folder = rest.split("/", 1)[0]
                prefixes.setdefault(folder, f"fake://{bucket}/{base}{folder}/")
            else:
                files.append({"key": key, "name": rest, "size": len(objects[key]), "url": f"fake://{bucket}/{key}"})
        return ObjectListing(
            url=f"fake://{bucket}/{base}",
            prefixes=[{"name": n, "url": u} for n, u in prefixes.items()],
            objects=files,
        )

    def delete_objects(self, request: DeleteObjectsRequest) -> dict[str, Any]:
        _, prefix, objects = self._bucket(request.url)
        base = f"{prefix}/" if prefix else ""
        doomed: list[str] = []
        for raw in request.paths:
            rel = f"{base}{raw.strip('/')}"
            if raw.endswith("/"):
                doomed.extend(k for k in objects if k.startswith(rel + "/"))
            elif rel in objects:
                doomed.append(rel)
        size = sum(len(objects[k]) for k in doomed)
        if not request.dry_run:
            for k in doomed:
                del objects[k]
        return {
            "deleted": 0 if request.dry_run else len(doomed),
            "count": len(doomed),
            "bytes": size,
            "dry_run": request.dry_run,
        }

    def _walk(self, url: str) -> Iterator[tuple[str, int]]:
        bucket, prefix, objects = self._bucket(url)
        base = f"{prefix}/" if prefix else ""
        for key in sorted(objects):
            if key.startswith(base):
                yield f"fake://{bucket}/{key}", len(objects[key])

    def transfer_registry(self, url: str) -> TransferRegistry:
        from tlc_plugin_sdk.shared.storage_transfer import TransferRegistry

        bucket, _, objects = self._bucket(url)
        registry = self._transfers.get(bucket)
        if registry is None:

            def head(u: str) -> int | None:
                _, key, _ = self._bucket(u)
                data = objects.get(key)
                return None if data is None else len(data)

            def copy(src: str, dst: str) -> None:
                _, src_key, _ = self._bucket(src)
                _, dst_key, dst_objects = self._bucket(dst)
                dst_objects[dst_key] = objects[src_key]

            def remove(u: str) -> None:
                _, key, _ = self._bucket(u)
                objects.pop(key, None)

            registry = TransferRegistry(
                list_objects=self._walk,
                head_object=head,
                copy_object=copy,
                delete_object=remove,
                notify_change=lambda _url, _op: None,
            )
            self._transfers[bucket] = registry
        return registry

    def bundle_registry(self, url: str) -> BundleRegistry:
        from tlc_plugin_sdk.shared.storage_bundle import BundleRegistry

        bucket, _, objects = self._bucket(url)
        registry = self._bundles.get(bucket)
        if registry is None:

            def listing(u: str) -> Iterator[tuple[str, int]]:
                for full, size in self._walk(u):
                    yield _split(full)[1], size

            registry = BundleRegistry(
                list_objects=listing,
                open_object=lambda key: io.BytesIO(objects[key]),
                store_bundle=lambda _path, name: f"fake://{bucket}/.downloads/{name}.zip",
            )
            self._bundles[bucket] = registry
        return registry

    # ── catalog ──

    def catalog(self, request: CatalogRequest) -> Catalog:
        location = request.location or self._default_location()
        if location not in _FAKE_LOCATIONS:
            return Catalog(location=location, error=f"'{location[:40]}' is not a fake location")
        return Catalog(offers=_fake_offers()[request.purpose], location=location, columns=_fake_columns())

    def locations(self, *, node_type: str = "") -> Locations:
        return Locations(
            locations=[
                Location(id="fake-1", label="Fake region 1", available=True, capacity="High"),
                Location(id="fake-2", label="Fake region 2", available=True, capacity="Low"),
            ],
            node_type=node_type,
            default=self._default_location(),
        )

    # ── deployments ──

    @staticmethod
    def _address(deployment_id: str) -> str:
        return f"203.0.113.{sum(deployment_id.encode()) % 250 + 1}"

    def deployment_options(self, selected: dict[str, str]) -> DeploymentOptions:
        location = selected.get("location") or self._default_location()
        fields = [
            PlacementField(
                key="location",
                label="Location",
                choices=[PlacementChoice(id=loc, label=f"Fake region {loc[-1]}") for loc in _FAKE_LOCATIONS],
                default=self._default_location(),
            )
        ]
        blockers: list[str] = []
        if location not in _FAKE_LOCATIONS:
            blockers.append(f"'{location[:40]}' is not a fake location.")
        elif "location" in selected:
            fields.append(
                PlacementField(
                    key="network",
                    label="Network",
                    choices=[
                        PlacementChoice(id=f"net-{location}-a", label=f"Default network of {location}"),
                        PlacementChoice(id=f"net-{location}-b", label=f"Second network of {location}"),
                    ],
                    default=f"net-{location}-a",
                )
            )
        return DeploymentOptions(
            placement=fields,
            costs=[
                CostNote(label="Machine", description="Billed while the deployment runs.", hourly=0.1),
                CostNote(label="Shared ingress", description="One per network.", hourly=0.03, reused=False),
            ],
            warnings=[] if location != "fake-2" else ["Fake region 2 has low stock."],
            blockers=blockers,
        )

    def check_deployment(self, request: DeploymentCheckRequest) -> DeploymentCheck:
        location = request.placement.get("location") or self._default_location()
        checks = [PreflightCheck(name="quota", detail="1 of 10 fake machines in use")]
        if len(request.label) > 40:
            return DeploymentCheck(
                ok=False, reason="The name is too long for the fake ingress (40 characters).", checks=checks
            )
        binding = current_connection()
        allowed = binding.permissions.storage if binding is not None and binding.permissions is not None else None
        root = request.storage.root.rstrip("/")
        if allowed is not None and root and not any(root.startswith(rule.location.rstrip("*")) for rule in allowed):
            checks.append(
                PreflightCheck(
                    name="storage",
                    level="blocked",
                    detail=root,
                    remedy="Choose a project root the Connection's storage rules allow.",
                )
            )
            return DeploymentCheck(ok=False, reason="The Connection may not reach the project root.", checks=checks)
        key = f"{location}-{request.zone.id}".lower() if self.shared_ingress and request.zone is not None else ""
        return DeploymentCheck(ok=True, ingress_key=key, checks=checks)

    def prepare_deployment(self, request: DeploymentPrepareRequest) -> DeploymentPrepared:
        if not request.namespace:
            return DeploymentPrepared(state="ready", detail="Nothing is shared outside a zone.")
        record = DnsRecord(name=f"_validate.{request.namespace}", type="TXT", values=[f"fake-{request.ingress_key}"])
        present = any(
            zone.get((record.name, record.type)) is not None
            and zone[(record.name, record.type)].values == record.values
            for zone in self.zones.values()
        )
        if present:
            return DeploymentPrepared(state="ready", detail="The shared certificate is issued.", dns_records=[record])
        return DeploymentPrepared(
            state="pending",
            detail="Waiting for the certificate's validation record.",
            dns_records=[record],
            retry_after_s=0.0,
        )

    def create_deployment(self, request: DeploymentRequest) -> DeploymentResponse:
        provider_id = f"fake-dep-{request.deployment_id}"
        existing = self.deployments.get(provider_id)
        if existing is not None and existing["state"] != "terminated":
            response: DeploymentResponse = existing["response"]
            return response
        location = request.placement.get("location") or self._default_location()
        if location not in _FAKE_LOCATIONS:
            msg = f"'{location[:40]}' is not a fake location"
            raise InvalidRequest(msg, remedy=f"Choose one of {', '.join(_FAKE_LOCATIONS)}.")
        address = self._address(request.deployment_id)
        if request.hostnames is not None:
            endpoints = {
                "object_service_url": f"https://{request.hostnames.object_service}",
                "compute_service_url": f"https://{request.hostnames.compute_service}",
            }
        else:
            endpoints = {
                "object_service_url": f"https://os.{address}.sslip.io",
                "compute_service_url": f"https://compute.{address}.sslip.io",
            }
        failure = "The fake machine did not start." if request.env.get("FAKE_FAIL") else ""
        response = DeploymentResponse(
            provider_id=provider_id,
            addresses=[Address(type="ipv4", value=address)],
            endpoints=endpoints,
            location=location,
            placement={**request.placement, "location": location},
            hourly_rate=0.4 if request.size == "fake-large" else 0.1,
            resource_ref=f"fake:deployment/{request.deployment_id}",
            failure=failure,
        )
        self.deployments[provider_id] = {
            "state": "exited" if failure else "running",
            "deployment_id": request.deployment_id,
            "name": request.name,
            "owner": request.owner,
            "size": request.size or "fake-small",
            "location": location,
            "address": address,
            "routed": True,
            "record_id": request.bootstrap.record_id,
            "hostnames": request.hostnames.to_dict() if request.hostnames is not None else None,
            "ingress_key": request.ingress_key,
            "storage": request.storage.to_dict(),
            "mode": request.mode,
            "public": request.public,
            "seed_provider_configs": {k: dict(v) for k, v in request.seed_provider_configs.items()},
            "tags": {"3lc": "deployment", "3lc-id": request.deployment_id, "3lc-owner": request.owner},
            "response": response,
            **self._acting(),
        }
        return response

    def deployment_state(self, provider_id: str, *, diagnostics: str = "") -> NodeStateResponse:
        record = self.deployments.get(provider_id)
        if record is None:
            return NodeStateResponse(state="gone", detail="no such deployment")
        state = NodeStateResponse(state=record["state"])
        if diagnostics:
            state.bootstrap_history = ["Machine started", "Services installed"]
            state.bootstrap_detail = "Services installed"
            state.bootstrap_stage = "services"
            state.bootstrap_failed = record["state"] == "exited"
        if diagnostics == "detailed":
            state.diagnostics = [{"source": "boot-log", "available": True, "lines": ["fake boot line"]}]
        return state

    def delete_deployment(self, provider_id: str) -> NodeStateResponse:
        record = self.deployments.get(provider_id)
        if record is None:
            return NodeStateResponse(state="gone", detail="no such deployment")
        record["state"] = "terminated"
        record["routed"] = False
        record["deleted_by"] = self._acting()
        return NodeStateResponse(state="terminated")

    def retain_deployment(self, provider_id: str) -> NodeStateResponse:
        record = self.deployments.get(provider_id)
        if record is None:
            msg = f"No deployment {provider_id[:60]}"
            raise NotFound(msg)
        record["routed"] = False
        return NodeStateResponse(state=record["state"], detail="Traffic is no longer routed to the machine.")

    def list_deployments(self, *, owner: str = "") -> DeploymentListing:
        return DeploymentListing(
            deployments=[
                DeploymentInstance(
                    provider_id=pid,
                    deployment_id=d["deployment_id"],
                    name=d["name"],
                    owner=d["owner"],
                    size=d["size"],
                    state=d["state"],
                    location=d["location"],
                    addresses=[Address(type="ipv4", value=d["address"])],
                )
                for pid, d in self.deployments.items()
                if d["state"] != "terminated" and (not owner or d["owner"] == owner)
            ][:500]
        )

    def sweep_deployments(self, request: SweepRequest) -> SweepReport:
        keep = {item.deployment_id for item in request.keep}
        gone = {item.deployment_id for item in request.gone}
        released: list[str] = []
        held: list[str] = []
        pending: list[str] = []
        for pid, d in self.deployments.items():
            if d["state"] == "terminated":
                continue
            if d["deployment_id"] in keep:
                held.append(d["address"])
            elif d["deployment_id"] in gone or request.grace_s <= 0:
                d["state"] = "terminated"
                d["routed"] = False
                released.append(pid)
            else:
                pending.append(pid)
        if request.grace_s <= 0:
            released += self.leftovers
            self.leftovers = []
        else:
            pending += self.leftovers
        return SweepReport(complete=True, released=released, held_addresses=sorted(held), pending=pending)

    # ── DNS ──

    def list_records(self, zone: DnsZone, *, under: str = "", cursor: str = "") -> DnsRecords:
        suffix = under.lower().rstrip(".")
        records = [
            record
            for (name, _type), record in sorted(self.zones.get(zone.id, {}).items())
            if not suffix or name == suffix or name.endswith("." + suffix)
        ]
        try:
            start = int(cursor) if cursor else 0
        except ValueError:
            msg = "That cursor did not come from this listing"
            raise InvalidRequest(msg) from None
        page = records[start : start + _DNS_PAGE]
        more = start + _DNS_PAGE < len(records)
        return DnsRecords(records=page, next_cursor=str(start + _DNS_PAGE) if more else "")

    def change_records(self, change: DnsChange) -> None:
        zone = self.zones.setdefault(change.zone.id, {})
        suffix = change.zone.name.lower().rstrip(".")
        for record in [*change.create, *change.delete]:
            name = record.name.lower().rstrip(".")
            if suffix and name != suffix and not name.endswith("." + suffix):
                msg = f"{record.name[:80]} is not in the zone {change.zone.name[:80]}"
                raise InvalidRequest(msg)
        for record in change.create:
            existing = zone.get((record.name.lower().rstrip("."), record.type))
            if existing is not None and (existing.values != record.values or existing.ttl != record.ttl):
                msg = f"{record.type} {record.name[:80]} exists with other values"
                raise Conflict(msg, remedy="Choose another name, or remove the record that holds it.")
        for record in change.delete:
            key = (record.name.lower().rstrip("."), record.type)
            existing = zone.get(key)
            if existing is not None and existing.values == record.values and existing.ttl == record.ttl:
                del zone[key]
        for record in change.create:
            name = record.name.lower().rstrip(".")
            zone[(name, record.type)] = DnsRecord(
                name=name, type=record.type, values=list(record.values), ttl=record.ttl
            )


# ── CLI ────────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    """``python -m tlc_plugin_sdk.infrastructure.testing <plugin_dir> [options]``: print the report; exit 1 on failure.

    Args:
        argv: Arguments (default: ``sys.argv[1:]``).

    Returns:
        0 when every check passed, 1 otherwise.
    """
    parser = argparse.ArgumentParser(
        prog="python -m tlc_plugin_sdk.infrastructure.testing", description="Check a provider against the contract"
    )
    parser.add_argument("plugin_dir", help="Directory holding plugin.toml or pyproject.toml")
    parser.add_argument("--config-root", default=None, help="Settings root (default: a temporary directory)")
    parser.add_argument("--create-nodes", action="store_true", help="Run the node lifecycle checks")
    parser.add_argument(
        "--unattended-s",
        type=float,
        default=0.0,
        metavar="N",
        help="With --create-nodes: wait N seconds for a node nothing talks to to end itself (a real account)",
    )
    parser.add_argument("--create-deployments", action="store_true", help="Run the deployment lifecycle checks")
    parser.add_argument("--dns-zone", default="", metavar="ID=NAME", help="A zone the DNS checks may write under")
    parser.add_argument(
        "--live-storage", action="store_true", help="List objects and dry-run a transfer on real storage"
    )
    parser.add_argument("--node-type", default="", help="The node type to create and check")
    parser.add_argument(
        "--skip", action="append", default=[], metavar="GROUP", help=f"Skip a group: {', '.join(GROUPS)}"
    )
    parser.add_argument(
        "--header", action="append", default=[], metavar="NAME=VALUE", help="Request header (repeatable)"
    )
    args = parser.parse_args(argv)

    import logging

    logging.getLogger("httpx").setLevel(logging.WARNING)
    from tlc_plugin_sdk.harness import PluginHarness

    loaded = PluginHarness.from_manifest(args.plugin_dir)
    plugin = loaded.plugin
    if not isinstance(plugin, InfrastructurePlugin):
        print(f"{loaded.plugin_id} is not an InfrastructurePlugin", file=sys.stderr)
        return 1
    headers = dict(item.split("=", 1) for item in args.header)
    zone_id, _, zone_name = args.dns_zone.partition("=")
    report = check_provider(
        plugin,
        plugin_id=loaded.plugin_id,
        config_root=args.config_root,
        node_type=args.node_type,
        create_nodes=args.create_nodes,
        unattended_s=args.unattended_s,
        create_deployments=args.create_deployments,
        dns_zone=DnsZone(id=zone_id, name=zone_name) if zone_id and zone_name else None,
        live_storage=args.live_storage,
        skip=args.skip,
        headers=headers or None,
    )
    print(report.text())
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
