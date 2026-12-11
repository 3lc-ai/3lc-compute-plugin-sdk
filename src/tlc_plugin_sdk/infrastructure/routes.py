# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The Litestar route handlers for an infrastructure plugin, built from its typed methods.

Imported only from :meth:`~tlc_plugin_sdk.infrastructure.InfrastructurePlugin.get_route_handlers`
so that ``import tlc_plugin_sdk.infrastructure`` never loads litestar. :func:`build_infra_handlers`
mounts ``GET /infra/capabilities``, then the routes of every operation the plugin's class provides
(:func:`~tlc_plugin_sdk.infrastructure.plugin.provided_operations`) and no other, then ``/settings``
when the plugin has a settings layer.

Every handler runs the plugin's method through :func:`answer`, which maps what it raises to an
HTTP status and the body ``{"detail", "code", "remedy", "retry_after_s"}``, scrubbed of the
plugin's secrets, of the request's credential and of the request's own secrets. Never an opaque
500: the host writes the sentence on the node record and branches on the code.

Whether a route takes a Connection is part of the contract. A route that needs one answers 400
without it; the routes that read this host's own identity are refused a Connection by
:func:`tlc_plugin_sdk.connections.connection_middleware` before a handler runs.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from collections.abc import Callable, Collection, Generator, Iterable
from contextvars import ContextVar
from typing import Any, TypeVar

from litestar import MediaType, Request, Response
from litestar import delete as http_delete
from litestar import get as http_get
from litestar import post as http_post
from litestar.exceptions import HTTPException
from litestar.types import ExceptionHandlersMap

from tlc_plugin_sdk.connections import (
    CONNECTION_HEADER,
    KIND_AMBIENT,
    LAUNCHER_ZONE_HEADER,
    CredentialUnavailable,
    current_connection,
    current_credential,
    current_identity_token,
)
from tlc_plugin_sdk.infrastructure.errors import (
    InvalidRequest,
    NotFound,
    PermissionDenied,
    ProviderError,
    code_for_status,
    error_body,
    scrub,
)
from tlc_plugin_sdk.infrastructure.facets import CatalogFacet, DeploymentProvider, DnsFacet, NodeProvider, StorageFacet
from tlc_plugin_sdk.infrastructure.plugin import (
    InfrastructurePlugin,
    capabilities_problems,
    provided_operations,
    settle_permissions,
    settle_readiness,
)
from tlc_plugin_sdk.infrastructure.types import (
    STORAGE_KINDS,
    BundleRequest,
    CatalogRequest,
    CreateNodeRequest,
    CreateNodeResponse,
    CreateStorageRequest,
    DeleteObjectsRequest,
    DeploymentCheckRequest,
    DeploymentOptionsRequest,
    DeploymentPrepareRequest,
    DeploymentRequest,
    DnsChange,
    DnsZone,
    GrantRequest,
    GrantUpdateRequest,
    NodeAccessRequest,
    NodeCheckRequest,
    NodeStateResponse,
    PresignRequest,
    StorageItem,
    StorageKind,
    StorageListing,
    SweepRequest,
    TransferRequest,
    VerifyRequest,
    _without_bad_catalog_parts,
    node_option_problems,
    without_bad_node_facts,
)
from tlc_plugin_sdk.shared.settings import SettingsUnreadable
from tlc_plugin_sdk.shared.storage_transfer import TransferError

__all__ = [
    "OPERATION_HANDLERS",
    "ProviderHTTPError",
    "answer",
    "build_infra_handlers",
    "describe_unexpected",
    "error_handlers",
    "left_out",
    "scrub",
    "settings_handlers",
    "storage_handlers",
]

T = TypeVar("T")

#: A transfer or bundle id as the SDK registries mint them (12 hex characters; the range tolerates other minters).
_JOB_ID = re.compile(r"^[0-9a-f]{6,32}$")
_DETAIL_MAX = 500
_CATALOG_PURPOSES = ("gpu_node", "cpu_node", "deployment")
_DNS_TYPES = ("A", "AAAA", "CNAME", "TXT")
_DIAGNOSTICS = ("", "baseline", "detailed")
_KINDS = ("AMBIENT", "KEYLESS", "SECRET")
_MAX_DNS_CHANGE = 100


# ── The error answer ───────────────────────────────────────────────────────────


class ProviderHTTPError(HTTPException):
    """The HTTP answer :func:`answer` raises: a status and the contract's error body.

    A route mounted with :func:`error_handlers` answers the body as it is. On any other route
    litestar renders ``detail`` at the top and the remaining keys under ``extra``.

    Attributes:
        body: ``{"detail", "code", "remedy", "retry_after_s"}``.
    """

    def __init__(
        self, status_code: int, detail: str, code: str, remedy: str = "", retry_after_s: float | None = None
    ) -> None:
        self.body = error_body(detail, code, remedy, retry_after_s)
        extra = {"code": code, "remedy": remedy, "retry_after_s": retry_after_s}
        super().__init__(status_code=status_code, detail=detail, extra=extra)


def _render(_: Request[Any, Any, Any], exc: Exception) -> Response[dict[str, Any]]:
    """Any HTTP error of an infrastructure route as the contract's error body."""
    if isinstance(exc, ProviderHTTPError):
        return Response(content=exc.body, status_code=exc.status_code, media_type=MediaType.JSON)
    status = exc.status_code if isinstance(exc, HTTPException) else 500
    detail = str(exc.detail) if isinstance(exc, HTTPException) else type(exc).__name__
    return Response(
        content=error_body(detail[:_DETAIL_MAX], code_for_status(status)),
        status_code=status,
        media_type=MediaType.JSON,
    )


_ERRORS: ExceptionHandlersMap = {HTTPException: _render}


def error_handlers() -> ExceptionHandlersMap:
    """The ``exception_handlers`` that make a route answer the contract's error body.

    Every route the SDK mounts has them. Pass them to a plugin-private route that runs its work
    through :func:`answer`, so its errors read the same::

        @get("/infra/my-check", sync_to_thread=True, exception_handlers=error_handlers())

    Returns:
        The map to pass to a litestar route decorator.
    """
    return dict(_ERRORS)


def _credential_secrets() -> list[str]:
    """What the request's own credential and identity token must never see echoed."""
    token = current_identity_token()
    hidden = [token.token] if token is not None else []
    credential = current_credential()
    values = getattr(credential, "secret_values", None)
    if not callable(values):
        return hidden
    try:
        return [*hidden, *(str(v) for v in values() if v)]
    except Exception:
        return hidden


def _secrets(plugin: InfrastructurePlugin, extra: Iterable[str]) -> list[str]:
    return [*plugin.secret_values(), *_credential_secrets(), *extra]


def _detail(plugin: InfrastructurePlugin, exc: BaseException, extra: Iterable[str]) -> str:
    text = str(exc).strip() or type(exc).__name__
    return scrub(text, _secrets(plugin, extra))[:_DETAIL_MAX]


def describe_unexpected(plugin: InfrastructurePlugin, exc: Exception, secrets: Iterable[str] = ()) -> str:
    """The sentence for an exception the provider did not word: its ``describe_error``, always scrubbed.

    The exception's own text is scrubbed first (it is the fallback); the hook's answer is coerced
    to ``str`` and scrubbed of the plugin's secrets and ``secrets`` whatever it returned; a hook
    that raises or answers nothing falls back to the scrubbed text. Truncation comes last.

    Args:
        plugin: The plugin whose hook words the error.
        exc: The exception.
        secrets: Request-scoped values to scrub as well.

    Returns:
        At most 500 characters.
    """
    values = _secrets(plugin, secrets)
    raw = scrub(str(exc).strip() or type(exc).__name__, values)
    try:
        text = scrub(str(plugin.describe_error(exc) or "").strip(), values)
    except Exception:
        text = ""
    return (text or raw)[:_DETAIL_MAX]


class _ScrubbedDescriber:
    """A registry's own ``describe_error``, its answer coerced to ``str`` and scrubbed of the plugin's secrets."""

    def __init__(self, plugin: InfrastructurePlugin, own: Callable[[Exception], Any]) -> None:
        self.plugin = plugin
        self.own = own

    def __call__(self, exc: Exception) -> str:
        values = self.plugin.secret_values()
        raw = scrub(str(exc).strip() or type(exc).__name__, values)
        try:
            text = scrub(str(self.own(exc) or "").strip(), values)
        except Exception:
            text = ""
        return text or raw


def answer(plugin: InfrastructurePlugin, fn: Callable[[], T], *, secrets: Iterable[str] = ()) -> T:
    """Run ``fn`` and turn what it raises into the HTTP answer a host can read.

    In order: a litestar ``HTTPException`` keeps its status, with the code of that status; a
    :class:`~tlc_plugin_sdk.infrastructure.ProviderError` answers its ``status``, ``code``,
    ``remedy`` and ``retry_after_s``; :class:`~tlc_plugin_sdk.shared.settings.SettingsUnreadable`
    409 ``not_configured``; the transfer engine's
    :class:`~tlc_plugin_sdk.shared.storage_transfer.TransferError` 400 ``invalid_request``;
    :class:`~tlc_plugin_sdk.connections.CredentialUnavailable` 424 ``credential_unavailable``;
    ``NotImplementedError`` 501 ``not_supported``; anything else 502 ``provider_error`` with the
    sentence the plugin's
    :meth:`~tlc_plugin_sdk.infrastructure.InfrastructurePlugin.describe_error` makes of it. Every
    other detail is the exception's own sentence. Detail and remedy are scrubbed of the plugin's
    :meth:`~tlc_plugin_sdk.infrastructure.InfrastructurePlugin.secret_values`, of the request's
    credential and of ``secrets``.

    Args:
        plugin: The plugin whose secrets are scrubbed.
        fn: The call.
        secrets: Request-scoped values to scrub as well (a node token, a bootstrap token).

    Returns:
        What ``fn`` returned.

    Raises:
        ProviderHTTPError: The mapped answer.
    """
    try:
        return fn()
    except ProviderHTTPError:
        raise
    except HTTPException as exc:
        # A plugin's own litestar answer keeps its status; its detail is scrubbed like every other.
        detail = scrub(str(exc.detail), _secrets(plugin, secrets))[:_DETAIL_MAX]
        raise ProviderHTTPError(exc.status_code, detail, code_for_status(exc.status_code)) from exc
    except ProviderError as exc:
        remedy = scrub(str(exc.remedy or ""), _secrets(plugin, secrets))[:_DETAIL_MAX]
        raise ProviderHTTPError(exc.status, _detail(plugin, exc, secrets), exc.code, remedy, exc.retry_after_s) from exc
    except SettingsUnreadable as exc:
        raise ProviderHTTPError(409, _detail(plugin, exc, secrets), "not_configured") from exc
    except TransferError as exc:
        raise ProviderHTTPError(400, _detail(plugin, exc, secrets), "invalid_request") from exc
    except CredentialUnavailable as exc:
        remedy = scrub(str(exc.remedy or ""), _secrets(plugin, secrets))[:_DETAIL_MAX]
        raise ProviderHTTPError(424, _detail(plugin, exc, secrets), exc.code, remedy) from exc
    except NotImplementedError as exc:
        raise ProviderHTTPError(501, _detail(plugin, exc, secrets), "not_supported") from exc
    except Exception as exc:
        raise ProviderHTTPError(502, describe_unexpected(plugin, exc, secrets), "provider_error") from exc


def _job_id(value: str, what: str) -> str:
    text = str(value or "").strip()
    if not _JOB_ID.match(text):
        msg = f"'{text[:40]}' is not a {what} id. Use the id the {what} answered."
        raise InvalidRequest(msg)
    return text


def _require_connection() -> None:
    """400 unless the host sent the Connection this call acts on."""
    if current_connection() is None:
        detail = f"This call acts on an account: send its Connection in {CONNECTION_HEADER}"
        raise ProviderHTTPError(400, detail, "invalid_request")


def _refuse_connection() -> None:
    """400 when the host sent a Connection to a call that is the plugin's own business."""
    if current_connection() is not None:
        raise ProviderHTTPError(400, "This route is never sent a Connection", "invalid_request")


# ── Storage listing ────────────────────────────────────────────────────────────


def _defined_kind(kind: str) -> StorageKind:
    """``kind`` when the contract defines it.

    Raises:
        ProviderError: When it is not one of :data:`~tlc_plugin_sdk.infrastructure.types.STORAGE_KINDS`.
    """
    for defined in STORAGE_KINDS:
        if kind == defined:
            return defined
    msg = f"This plugin answers storage of kind {kind!r}, which the provider contract does not define"
    raise ProviderError(msg, remedy="Update the plugin.")


def _with_kind(item: StorageItem, default: str) -> StorageItem:
    """``item`` with its kind settled: an empty one is ``default``, and an undefined one is refused."""
    item.kind = _defined_kind(item.kind or default)
    return item


def _named_storage(facet: StorageFacet, listed: Collection[str]) -> list[StorageItem]:
    """The storage of each exact location in the Connection's installed storage rules that ``listed`` lacks.

    ``listed`` holds the URLs of the provider's own listing, without a trailing slash. A location at or
    under one of them is already in the answer, so the provider is not asked for it. One item per URL.
    """
    binding = current_connection()
    rules = binding.permissions.storage if binding is not None and binding.permissions is not None else []
    named: dict[str, StorageItem] = {}
    for rule in rules:
        location = rule.location
        if "*" in location or any(location.rstrip("/") == url or location.startswith(url + "/") for url in listed):
            continue
        item = facet.named_storage(location)
        if item is not None and item.url and item.url.rstrip("/") not in listed:
            named.setdefault(item.url.rstrip("/"), item)
    return list(named.values())


def _by_name(item: StorageItem) -> tuple[str, str]:
    return item.name, item.url


def _nothing_named(refusal: PermissionDenied) -> PermissionDenied:
    """A refused listing of a Connection that names no storage, saying why nothing is offered in its place.

    The provider's own sentence and remedy are kept. What is added depends on what the binding records:
    the Compute Service's own sign-in (no Connection, or an ambient one with no permissions, which has
    no grant to verify), an installed configuration whose permissions the host left out (the binding
    is too large to state its storage rules in both shapes), no installed permissions at all (a
    granted Connection that was never verified), or permissions without an exact storage location.
    """
    binding = current_connection()
    if binding is None or (binding.permissions is None and binding.kind == KIND_AMBIENT):
        why = "The Compute Service's own sign-in names no storage, so there is none to list in its place."
        fix = "Let that sign-in list storage, or use a Connection that grants storage by name."
    # ── transitional: a verified Connection whose rules reached this process as a configuration only ──
    elif binding.permissions is None and binding.configuration is not None:
        why = (
            "This Connection's storage rules are too large for the Compute Service to send in the form "
            "a listing reads, so there is no storage to list in its place."
        )
        fix = "Shorten the Connection's storage rules, or let its sign-in list storage."
    # ── end transitional ──
    elif binding.permissions is None:
        why = "This Connection has not been verified, so the storage it grants is not known."
        fix = "Verify the Connection to list the storage it grants."
    else:
        why = "This Connection grants no storage by name, so there is none to list in its place."
        fix = "Give the Connection a storage location and verify it, or let its sign-in list storage."
    said = str(refusal).strip()
    detail = f"{said if said.endswith('.') else said + '.'} {why}" if said else why
    return PermissionDenied(detail, remedy=f"{refusal.remedy} {fix}".strip(), retry_after_s=refusal.retry_after_s)


def storage_listing(facet: StorageFacet, *, fallback_url: str = "") -> StorageListing:
    """What ``GET /infra/storage`` answers: the provider's listing and the storage the Connection names.

    The Connection's installed storage rules name locations it may reach whatever the credential may
    enumerate. Each exact one's storage is in the answer once: the provider is asked for it
    (:meth:`StorageFacet.named_storage`) only where its own listing does not already hold it.
    What the route adds is in name order: within a listing the provider gave in name order, and
    after one it ordered another way. A listing the account refuses is not an error when the
    Connection names storage: the named storage is then the whole answer. Every item leaves with a
    kind the contract defines, the listing's own when the provider set none.

    Raises:
        PermissionDenied: When the listing is refused and the Connection names no storage; the
            sentence says why nothing stands in for it and the remedy what gives the Connection storage.
        ProviderError: When the listing or an item is of a kind the contract does not define.
    """
    refusal: PermissionDenied | None = None
    try:
        listing = facet.list_storage(fallback_url=fallback_url)
    except PermissionDenied as exc:
        refusal = exc
        listing = StorageListing(capabilities=facet.storage_capabilities())
    named = _named_storage(facet, {item.url.rstrip("/") for item in listing.storage if item.url})
    if refusal is not None and not named:
        raise _nothing_named(refusal) from refusal
    in_name_order = listing.storage == sorted(listing.storage, key=_by_name)
    listing.storage.extend(sorted(named, key=_by_name))
    if in_name_order:
        listing.storage.sort(key=_by_name)
    kind = _defined_kind(listing.capabilities.kind)
    for item in listing.storage:
        _with_kind(item, kind)
    return listing


# ── Capabilities ───────────────────────────────────────────────────────────────


def _capabilities_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    @http_get("/infra/capabilities", sync_to_thread=True, exception_handlers=_ERRORS)
    def _capabilities() -> dict[str, Any]:
        def run() -> dict[str, Any]:
            caps = plugin.capabilities()
            settle_readiness(caps)
            settle_permissions(plugin, caps)
            caps.operations = provided_operations(plugin)
            caps.storage = plugin.storage_capabilities() if isinstance(plugin, StorageFacet) else None
            problems = capabilities_problems(plugin, caps)
            if problems:
                msg = "This plugin's capabilities break the provider contract: " + "; ".join(problems)
                raise ProviderError(msg, remedy="Update the plugin.")
            return caps.to_dict()

        return answer(plugin, run)

    return [_capabilities]


# ── Connect an account ─────────────────────────────────────────────────────────


def _grant_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    @http_post("/infra/connection/grant", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _describe_grant(data: dict[str, Any]) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            if str(data.get("kind") or "").upper() not in _KINDS:
                msg = f"A grant is described for a Connection kind: one of {', '.join(_KINDS)}"
                raise InvalidRequest(msg)
            request = GrantRequest.from_dict({**data, "kind": str(data.get("kind")).upper()})
            if not request.connection_id:
                msg = "A grant is described for a Connection: send its connection_id"
                raise InvalidRequest(msg)
            return plugin.describe_grant(request).to_dict()

        return answer(plugin, run)

    return [_describe_grant]


def _grant_update_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    @http_post("/infra/connection/grant/update", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _prepare_grant_update(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        for name in ("installed", "pending"):
            if not isinstance(data.get(name), dict):
                raise ProviderHTTPError(400, f"{name} must be an object", "invalid_request")
        return answer(plugin, lambda: plugin.prepare_grant_update(GrantUpdateRequest.from_dict(data)).to_dict())

    return [_prepare_grant_update]


def _verify_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    @http_post("/infra/connection/verify", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _verify_connection(data: dict[str, Any] | None = None) -> dict[str, Any]:
        _require_connection()
        return answer(plugin, lambda: plugin.verify_connection(VerifyRequest.from_dict(data)).to_dict())

    return [_verify_connection]


def _query_roots(raw: str) -> list[Any]:
    """The ``storage_roots`` query of a ``GET``: a JSON list, read as storage roots inside :func:`answer`."""
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    if not isinstance(value, list):
        raise ProviderHTTPError(400, "storage_roots is a JSON list of storage roots", "invalid_request")
    return value


def _node_access_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    @http_get("/infra/connection/node-access", sync_to_thread=True, exception_handlers=_ERRORS)
    def _node_access(storage_roots: str = "") -> dict[str, Any]:
        _require_connection()
        roots = _query_roots(storage_roots)
        return answer(
            plugin,
            lambda: plugin.connection_node_access(NodeAccessRequest.from_dict({"storage_roots": roots})).to_dict(),
        )

    @http_post("/infra/connection/node-access", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _setup_node_access(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        if not isinstance(data.get("storage_roots"), list):
            raise ProviderHTTPError(400, "The host's storage roots are required", "invalid_request")
        storage = data.get("storage_access")
        if storage is not None and not isinstance(storage, dict):
            raise ProviderHTTPError(400, "storage_access must be an object", "invalid_request")
        return answer(
            plugin, lambda: plugin.connection_node_access(NodeAccessRequest.from_dict(data), apply=True).to_dict()
        )

    return [_node_access, _setup_node_access]


def _candidates_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    @http_get("/infra/storage/candidates", sync_to_thread=True, exception_handlers=_ERRORS)
    def _storage_candidates() -> dict[str, Any]:
        _require_connection()
        return answer(plugin, lambda: plugin.storage_candidates().to_dict())

    return [_storage_candidates]


# ── Nodes ──────────────────────────────────────────────────────────────────────


_log = logging.getLogger(__name__)

_left_out_recorders: ContextVar[tuple[list[str], ...]] = ContextVar("left_out", default=())

_logged_left_out: set[tuple[str, str, tuple[str, ...]]] = set()
_MAX_LOGGED_LEFT_OUT = 1000


@contextlib.contextmanager
def left_out() -> Generator[list[str], None, None]:
    """Collect what the routes leave out of a provider's answers inside the block, one sentence each.

    The conformance kit reads it: a node answer or a catalog that breaks a bound is still served,
    without the part that breaks it, so the answer alone does not show the problem.
    """
    problems: list[str] = []
    token = _left_out_recorders.set((*_left_out_recorders.get(), problems))
    try:
        yield problems
    finally:
        _left_out_recorders.reset(token)


def _note_left_out(plugin: InfrastructurePlugin, what: str, problems: list[str]) -> None:
    """Log, as an error, the parts of an answer that were left out for breaking the contract.

    The same problems of the same plugin are logged once per process: a node's state is asked
    for on every heartbeat.
    """
    if not problems:
        return
    seen = (plugin.id, what, tuple(problems))
    if seen not in _logged_left_out and len(_logged_left_out) < _MAX_LOGGED_LEFT_OUT:
        _logged_left_out.add(seen)
        _log.error(
            "Plugin %s: left out of its %s for breaking the provider contract: %s",
            plugin.id,
            what,
            scrub("; ".join(problems[:5]), plugin.secret_values()),
        )
    for recorder in _left_out_recorders.get():
        recorder.extend(f"{what}: {problem}" for problem in problems)


def _check_options(plugin: InfrastructurePlugin, data: Any) -> None:
    """Refuse a node request whose ``options`` are not what the provider's capabilities declare."""
    nodes = plugin.capabilities().nodes
    problems = node_option_problems(
        nodes.options if nodes is not None else [], data.get("options") if isinstance(data, dict) else None
    )
    if problems:
        msg = "These options cannot be used: " + ", ".join(problems[:5])
        raise InvalidRequest(msg, remedy="Send the options this provider declares, each within its field's rules.")


def _check_agent_tls(plugin: InfrastructurePlugin, req: CreateNodeRequest) -> None:
    """Refuse a node request without ``agent_tls``, or in another mode than the provider declares.

    A node agent never serves its token unencrypted: the ``agent`` mode behind a platform that ends TLS
    would not answer, and the ``provider`` mode on a provider that does not end it would serve plain HTTP.
    """
    nodes = plugin.capabilities().nodes
    declared = nodes.agent_tls if nodes is not None else "agent"
    if req.agent_tls is None:
        msg = "The create call needs agent_tls"
        raise InvalidRequest(msg, remedy=f"Send agent_tls in the mode this provider declares ({declared!r}).")
    if req.agent_tls.mode != declared:
        msg = f"This provider's node agents take agent_tls mode {declared!r}, not {req.agent_tls.mode!r}"
        raise InvalidRequest(msg, remedy="Send agent_tls in the mode the provider's capabilities declare.")


def _node_answer(plugin: InfrastructurePlugin, said: CreateNodeResponse | NodeStateResponse) -> dict[str, Any]:
    """A node answer as sent: a fact or row list that breaks its bounds is left out, never the answer.

    A lifecycle call does not fail over what a node shows: the host needs the id of a node that
    was started and the state of one that has ended, whatever its rows say.
    """
    cleaned, problems = without_bad_node_facts(said)
    _note_left_out(plugin, "node answer", problems)
    return cleaned.to_dict()


def _node_create_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _node_provider(plugin)

    @http_post("/infra/nodes", status_code=201, sync_to_thread=True, exception_handlers=_ERRORS)
    def _create_node(data: dict[str, Any]) -> dict[str, Any]:
        if "workspace" in data or data.get("flavor"):
            raise ProviderHTTPError(400, "Use the deployment routes to create deployments", "invalid_request")
        req = answer(plugin, lambda: CreateNodeRequest.from_dict(data))
        if not req.node_id or not req.token:
            raise ProviderHTTPError(400, "The create call needs both a node_id and a token", "invalid_request")
        secrets = [req.token, req.agent_tls.key if req.agent_tls is not None else ""]
        answer(plugin, lambda: _check_agent_tls(plugin, req), secrets=secrets)
        answer(plugin, lambda: _check_options(plugin, data), secrets=secrets)
        # The provider only receives a node request; deployment tokens use the deployment route.
        return answer(plugin, lambda: _node_answer(plugin, provider.create_node(req)), secrets=secrets)

    return [_create_node]


def _node_provider(plugin: InfrastructurePlugin) -> NodeProvider:
    if not isinstance(plugin, NodeProvider):
        msg = "node routes need a NodeProvider plugin"
        raise TypeError(msg)
    return plugin


def _node_state_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _node_provider(plugin)

    @http_get("/infra/nodes/{provider_id:str}", sync_to_thread=True, exception_handlers=_ERRORS)
    def _node_state(provider_id: str, diagnostics: bool = False) -> dict[str, Any]:
        if diagnostics:
            return answer(plugin, lambda: _node_answer(plugin, provider.node_diagnostics(provider_id)))
        return answer(plugin, lambda: _node_answer(plugin, provider.node_state(provider_id)))

    return [_node_state]


def _node_delete_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _node_provider(plugin)

    @http_delete("/infra/nodes/{provider_id:str}", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _delete_node(provider_id: str) -> dict[str, Any]:
        return answer(plugin, lambda: provider.delete_node(provider_id).to_dict())

    return [_delete_node]


def _node_check_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _node_provider(plugin)

    @http_post("/infra/nodes/check", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _check_node(data: dict[str, Any] | None = None) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            _check_options(plugin, data)
            return provider.check_node(NodeCheckRequest.from_dict(data)).to_dict()

        return answer(plugin, run)

    return [_check_node]


def _no_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    """An operation served by another operation's route (``node.diagnostics`` by the node-state route)."""
    return []


# ── Catalog ────────────────────────────────────────────────────────────────────


def _catalog_facet(plugin: InfrastructurePlugin) -> CatalogFacet:
    if not isinstance(plugin, CatalogFacet):
        msg = "catalog routes need a CatalogFacet plugin"
        raise TypeError(msg)
    return plugin


def _catalog_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    facet = _catalog_facet(plugin)

    @http_post("/infra/catalog", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _catalog(data: dict[str, Any]) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            if data.get("purpose") not in _CATALOG_PURPOSES:
                msg = f"A catalog is asked for a purpose: one of {', '.join(_CATALOG_PURPOSES)}"
                raise InvalidRequest(msg)
            catalog, problems = _without_bad_catalog_parts(facet.catalog(CatalogRequest.from_dict(data)))
            _note_left_out(plugin, "catalog", problems)
            return catalog.to_dict()

        return answer(plugin, run)

    return [_catalog]


def _locations_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    facet = _catalog_facet(plugin)

    @http_get("/infra/catalog/locations", sync_to_thread=True, exception_handlers=_ERRORS)
    def _locations(node_type: str = "") -> dict[str, Any]:
        return answer(plugin, lambda: facet.locations(node_type=node_type).to_dict())

    return [_locations]


# ── Deployments ────────────────────────────────────────────────────────────────


def _deployment_provider(plugin: InfrastructurePlugin) -> DeploymentProvider:
    if not isinstance(plugin, DeploymentProvider):
        msg = "deployment routes need a DeploymentProvider plugin"
        raise TypeError(msg)
    return plugin


def _deployment_options_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _deployment_provider(plugin)

    @http_post("/infra/deployments/options", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _deployment_options(data: dict[str, Any] | None = None) -> dict[str, Any]:
        _require_connection()
        return answer(
            plugin,
            lambda: provider.deployment_options(DeploymentOptionsRequest.from_dict(data).selected).to_dict(),
        )

    return [_deployment_options]


def _deployment_check_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _deployment_provider(plugin)

    @http_post("/infra/deployments/check", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _check_deployment(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        request = answer(plugin, lambda: DeploymentCheckRequest.from_dict(data))
        if not request.label:
            raise ProviderHTTPError(400, "A deployment is checked by its label", "invalid_request")
        return answer(plugin, lambda: provider.check_deployment(request).to_dict())

    return [_check_deployment]


def _deployment_prepare_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _deployment_provider(plugin)

    @http_post("/infra/deployments/prepare", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _prepare_deployment(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        request = answer(plugin, lambda: DeploymentPrepareRequest.from_dict(data))
        if not request.deployment_id:
            raise ProviderHTTPError(400, "The prepare call needs a deployment_id", "invalid_request")
        return answer(plugin, lambda: provider.prepare_deployment(request).to_dict())

    return [_prepare_deployment]


def _deployment_create_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _deployment_provider(plugin)

    @http_post("/infra/deployments", status_code=201, sync_to_thread=True, exception_handlers=_ERRORS)
    def _create_deployment(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        request = answer(plugin, lambda: DeploymentRequest.from_dict(data))
        if not request.deployment_id:
            raise ProviderHTTPError(400, "The create call needs a deployment_id", "invalid_request")
        if request.bootstrap.token and not request.bootstrap.record_id:
            detail = "A bootstrap token needs the deployment record it redeems for"
            raise ProviderHTTPError(400, detail, "invalid_request")
        return answer(plugin, lambda: provider.create_deployment(request).to_dict(), secrets=[request.bootstrap.token])

    return [_create_deployment]


def _deployment_state_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _deployment_provider(plugin)

    @http_get("/infra/deployments/{provider_id:str}", sync_to_thread=True, exception_handlers=_ERRORS)
    def _deployment_state(provider_id: str, diagnostics: str = "") -> dict[str, Any]:
        _require_connection()
        if diagnostics not in _DIAGNOSTICS:
            raise ProviderHTTPError(400, 'diagnostics is "", "baseline" or "detailed"', "invalid_request")
        return answer(plugin, lambda: provider.deployment_state(provider_id, diagnostics=diagnostics).to_dict())

    return [_deployment_state]


def _deployment_delete_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _deployment_provider(plugin)

    @http_delete(
        "/infra/deployments/{provider_id:str}", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS
    )
    def _delete_deployment(provider_id: str) -> dict[str, Any]:
        return answer(plugin, lambda: provider.delete_deployment(provider_id).to_dict())

    return [_delete_deployment]


def _deployment_retain_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _deployment_provider(plugin)

    @http_post(
        "/infra/deployments/{provider_id:str}/retain", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS
    )
    def _retain_deployment(provider_id: str) -> dict[str, Any]:
        _require_connection()
        return answer(plugin, lambda: provider.retain_deployment(provider_id).to_dict())

    return [_retain_deployment]


def _deployment_list_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _deployment_provider(plugin)

    @http_get("/infra/deployments", sync_to_thread=True, exception_handlers=_ERRORS)
    def _list_deployments(owner: str = "") -> dict[str, Any]:
        return answer(plugin, lambda: provider.list_deployments(owner=owner).to_dict())

    return [_list_deployments]


def _deployment_sweep_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    provider = _deployment_provider(plugin)

    @http_post("/infra/deployments/sweep", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _sweep_deployments(data: dict[str, Any] | None = None) -> dict[str, Any]:
        return answer(plugin, lambda: provider.sweep_deployments(SweepRequest.from_dict(data)).to_dict())

    return [_sweep_deployments]


# ── DNS ────────────────────────────────────────────────────────────────────────


def _require_launcher_zone(request: Request[Any, Any, Any], zone_id: str) -> None:
    """Refuse a zone other than the one the host says it is configured with.

    The DNS routes act with the host's own identity, and a worker cannot tell the host's manager
    from any other caller. The host names its zone in :data:`LAUNCHER_ZONE_HEADER`, which it strips
    from every request it forwards for someone else: a call without it, or for another zone, is
    not the launcher's.
    """
    named = request.headers.get(LAUNCHER_ZONE_HEADER, "").strip()
    if not named or named != zone_id.strip():
        msg = (
            f"The zone {zone_id[:64]} is not the one this launcher is configured with: the DNS routes act "
            f"only on the zone the host names in {LAUNCHER_ZONE_HEADER}"
        )
        raise InvalidRequest(msg)


def _dns_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    if not isinstance(plugin, DnsFacet):
        msg = "DNS routes need a DnsFacet plugin"
        raise TypeError(msg)
    facet: DnsFacet = plugin

    @http_get("/infra/dns/records", sync_to_thread=True, exception_handlers=_ERRORS)
    def _list_records(
        request: Request[Any, Any, Any], zone_id: str = "", zone_name: str = "", under: str = "", cursor: str = ""
    ) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            if not zone_id:
                msg = "Name the zone to list: zone_id and zone_name"
                raise InvalidRequest(msg)
            _require_launcher_zone(request, zone_id)
            zone = DnsZone(id=zone_id, name=zone_name)
            return facet.list_records(zone, under=under, cursor=cursor).to_dict()

        return answer(plugin, run)

    @http_post("/infra/dns/changes", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _change_records(request: Request[Any, Any, Any], data: dict[str, Any]) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            raw = [r for key in ("create", "delete") for r in (data.get(key) or []) if isinstance(r, dict)]
            if any(r.get("type") not in _DNS_TYPES for r in raw):
                msg = f"A record's type is one of {', '.join(_DNS_TYPES)}"
                raise InvalidRequest(msg)
            change = DnsChange.from_dict(data)
            if not change.zone.id:
                msg = "Name the zone to change"
                raise InvalidRequest(msg)
            _require_launcher_zone(request, change.zone.id)
            if len(change.create) + len(change.delete) > _MAX_DNS_CHANGE:
                msg = f"One change holds at most {_MAX_DNS_CHANGE} records"
                raise InvalidRequest(msg)
            facet.change_records(change)
            return {}

        return answer(plugin, run)

    return [_list_records, _change_records]


# ── Storage ────────────────────────────────────────────────────────────────────


def storage_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    """The twelve storage routes, each needing a Connection; transfers and bundles run over the plugin's registries.

    Args:
        plugin: A plugin whose class implements :class:`~tlc_plugin_sdk.infrastructure.StorageFacet`.

    Returns:
        The handlers.

    Raises:
        TypeError: When the plugin has no storage facet.
    """
    if not isinstance(plugin, StorageFacet):
        msg = "storage_handlers needs a StorageFacet plugin"
        raise TypeError(msg)
    facet: StorageFacet = plugin
    transfer_registries: list[Any] = []
    bundle_registries: list[Any] = []

    def job_error(exc: Exception) -> str:
        # What a registry's background job records: a worded error keeps its sentence, like on a route.
        if isinstance(exc, (ProviderError, TransferError)):
            return _detail(plugin, exc, ())
        return describe_unexpected(plugin, exc)

    def remember(registries: list[Any], registry: Any) -> None:
        own = getattr(registry, "describe_error", False)
        if own is None:
            registry.describe_error = job_error
        elif callable(own) and own is not job_error and not isinstance(own, _ScrubbedDescriber):
            # A describer the provider built the registry with keeps its words, scrubbed like the routes'.
            registry.describe_error = _ScrubbedDescriber(plugin, own)
        if not any(r is registry for r in registries):
            registries.append(registry)

    @http_get("/infra/storage", sync_to_thread=True, exception_handlers=_ERRORS)
    def _list_storage(fallback_url: str = "") -> dict[str, Any]:
        _require_connection()
        return answer(plugin, lambda: storage_listing(facet, fallback_url=fallback_url).to_dict())

    @http_post("/infra/storage", status_code=201, sync_to_thread=True, exception_handlers=_ERRORS)
    def _create_storage(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        req = answer(plugin, lambda: CreateStorageRequest.from_dict(data))

        def run() -> dict[str, Any]:
            if not req.name:
                msg = "The storage needs a name"
                raise InvalidRequest(msg)
            return _with_kind(facet.create_storage(req), facet.storage_capabilities().kind).to_dict()

        return answer(plugin, run)

    @http_delete("/infra/storage/{storage_id:str}", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _delete_storage(storage_id: str) -> dict[str, Any]:
        _require_connection()
        return answer(plugin, lambda: facet.delete_storage(storage_id).to_dict())

    @http_post("/infra/storage/presign", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _presign(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        req = answer(plugin, lambda: PresignRequest.from_dict(data))

        def run() -> dict[str, Any]:
            if req.mode not in ("upload", "download"):
                msg = f'\'{req.mode[:40]}\' is not a presign mode; use "upload" or "download"'
                raise InvalidRequest(msg)
            if not req.url or not req.files:
                msg = f"Give the folder url and the files to {req.mode}"
                raise InvalidRequest(msg)
            return facet.presign(req).to_dict()

        return answer(plugin, run)

    @http_get("/infra/storage/list", sync_to_thread=True, exception_handlers=_ERRORS)
    def _list_objects(url: str = "", next_token: str = "") -> dict[str, Any]:
        _require_connection()

        def run() -> dict[str, Any]:
            if not url:
                msg = "Give the folder url to list"
                raise InvalidRequest(msg)
            return facet.list_objects(url, next_token=next_token).to_dict()

        return answer(plugin, run)

    @http_post("/infra/storage/delete", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _delete_objects(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        req = answer(plugin, lambda: DeleteObjectsRequest.from_dict(data))

        def run() -> dict[str, Any]:
            if not req.url or not req.paths:
                msg = "Give the folder url and the paths to delete"
                raise InvalidRequest(msg)
            return facet.delete_objects(req)

        return answer(plugin, run)

    @http_post("/infra/storage/transfer", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _transfer(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        req = answer(plugin, lambda: TransferRequest.from_dict(data))

        def run() -> dict[str, Any]:
            if not req.src_url or not req.dst_url or not req.items:
                msg = "Give src_url, dst_url and the items to transfer"
                raise InvalidRequest(msg)
            registry = facet.transfer_registry(req.src_url)
            if facet.transfer_registry(req.dst_url) is not registry:
                msg = "Copies stay within one storage. To move data between two, use a node that reaches both."
                raise InvalidRequest(msg)
            remember(transfer_registries, registry)
            if req.dry_run:
                _, summary = registry.plan(req.src_url, req.dst_url, req.items, rename_to=req.rename_to)
                return dict(summary)
            return dict(registry.start(req.src_url, req.dst_url, req.items, mode=req.mode, rename_to=req.rename_to))

        return answer(plugin, run)

    @http_get("/infra/storage/transfer/{transfer_id:str}", sync_to_thread=True, exception_handlers=_ERRORS)
    def _transfer_status(transfer_id: str) -> dict[str, Any]:
        _require_connection()

        def run() -> dict[str, Any]:
            tid = _job_id(transfer_id, "transfer")
            for registry in transfer_registries:
                status = registry.status(tid)
                if status is not None:
                    return dict(status)
            msg = f"No transfer {tid}: it finished hours ago or was started elsewhere."
            raise NotFound(msg)

        return answer(plugin, run)

    @http_delete(
        "/infra/storage/transfer/{transfer_id:str}", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS
    )
    def _cancel_transfer(transfer_id: str) -> dict[str, Any]:
        _require_connection()

        def run() -> dict[str, Any]:
            tid = _job_id(transfer_id, "transfer")
            return {"cancelled": any(registry.cancel(tid) for registry in transfer_registries)}

        return answer(plugin, run)

    @http_post("/infra/storage/bundle", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _bundle(data: dict[str, Any]) -> dict[str, Any]:
        _require_connection()
        req = answer(plugin, lambda: BundleRequest.from_dict(data))

        def run() -> dict[str, Any]:
            if not req.url:
                msg = "Give the folder url to download"
                raise InvalidRequest(msg)
            registry = facet.bundle_registry(req.url)
            remember(bundle_registries, registry)
            # No name: the registry names the archive after the URL it bundles, once it has normalised it.
            return dict(registry.start(url=req.url, name=req.name))

        return answer(plugin, run)

    @http_get("/infra/storage/bundle/{bundle_id:str}", sync_to_thread=True, exception_handlers=_ERRORS)
    def _bundle_status(bundle_id: str) -> dict[str, Any]:
        _require_connection()

        def run() -> dict[str, Any]:
            bid = _job_id(bundle_id, "bundle")
            for registry in bundle_registries:
                status = registry.status(bid)
                if status is not None:
                    return dict(status)
            msg = (
                f"Bundle '{bid}' is not known to this plugin: it finished more than 6 hours ago, or the plugin "
                "restarted. Start the folder download again."
            )
            raise NotFound(msg)

        return answer(plugin, run)

    @http_delete(
        "/infra/storage/bundle/{bundle_id:str}", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS
    )
    def _cancel_bundle(bundle_id: str) -> dict[str, Any]:
        _require_connection()

        def run() -> dict[str, Any]:
            bid = _job_id(bundle_id, "bundle")
            return {"cancelled": any(registry.cancel(bid) for registry in bundle_registries)}

        return answer(plugin, run)

    return [
        _list_storage,
        _create_storage,
        _delete_storage,
        _presign,
        _list_objects,
        _delete_objects,
        _transfer,
        _transfer_status,
        _cancel_transfer,
        _bundle,
        _bundle_status,
        _cancel_bundle,
    ]


# ── Settings ───────────────────────────────────────────────────────────────────


def settings_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    """``GET /settings`` and ``POST /settings`` over the plugin's settings layer. Never sent a Connection.

    Args:
        plugin: A plugin with ``settings`` set.

    Returns:
        The handlers.

    Raises:
        TypeError: When the plugin has no settings layer.
    """
    settings = plugin.settings
    if settings is None:
        msg = "settings_handlers needs a plugin with settings"
        raise TypeError(msg)

    @http_get("/settings", sync_to_thread=True, exception_handlers=_ERRORS)
    def _get_settings() -> dict[str, Any]:
        _refuse_connection()
        return answer(plugin, lambda: plugin.settings_view(settings.load()))

    @http_post("/settings", status_code=200, sync_to_thread=True, exception_handlers=_ERRORS)
    def _update_settings(data: dict[str, Any] | None = None) -> dict[str, Any]:
        _refuse_connection()

        def run() -> dict[str, Any]:
            # A corrupt file is a 409 before any merge: ``save`` loads first.
            try:
                saved = settings.save(data or {})
            except SettingsUnreadable:
                raise
            except ValueError as exc:
                # A field's ``validate`` refuses the value with a sentence for the person who sent it.
                raise InvalidRequest(str(exc)) from exc
            return plugin.settings_view(saved)

        return answer(plugin, run)

    return [_get_settings, _update_settings]


# ── Assembly ───────────────────────────────────────────────────────────────────

#: Operation id → what mounts its routes. Every id of ``OPERATIONS`` has an entry.
OPERATION_HANDLERS: dict[str, Callable[[InfrastructurePlugin], list[Any]]] = {
    "connection.grant": _grant_handlers,
    "connection.grant_update": _grant_update_handlers,
    "connection.verify": _verify_handlers,
    "connection.node_access": _node_access_handlers,
    "storage.candidates": _candidates_handlers,
    "node.create": _node_create_handlers,
    "node.state": _node_state_handlers,
    "node.delete": _node_delete_handlers,
    "node.check": _node_check_handlers,
    "node.diagnostics": _no_handlers,
    "catalog": _catalog_handlers,
    "catalog.locations": _locations_handlers,
    "deployment.options": _deployment_options_handlers,
    "deployment.check": _deployment_check_handlers,
    "deployment.prepare": _deployment_prepare_handlers,
    "deployment.create": _deployment_create_handlers,
    "deployment.state": _deployment_state_handlers,
    "deployment.delete": _deployment_delete_handlers,
    "deployment.retain": _deployment_retain_handlers,
    "deployment.list": _deployment_list_handlers,
    "deployment.sweep": _deployment_sweep_handlers,
    "storage": storage_handlers,
    "dns": _dns_handlers,
}


def build_infra_handlers(plugin: InfrastructurePlugin) -> list[Any]:
    """Every handler the base mounts for ``plugin``: capabilities, each provided operation, settings.

    Args:
        plugin: The plugin.

    Returns:
        The handlers, in mount order.
    """
    handlers = _capabilities_handlers(plugin)
    for operation in provided_operations(plugin):
        build = OPERATION_HANDLERS.get(operation)
        if build is not None:
            handlers += build(plugin)
    if plugin.settings is not None:
        handlers += settings_handlers(plugin)
    return handlers
