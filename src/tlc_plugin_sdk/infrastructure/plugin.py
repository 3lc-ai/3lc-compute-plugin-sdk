# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The infrastructure-plugin base: the typed provider contract.

An infrastructure plugin (``kind = "infrastructure"`` in its manifest) owns exactly the provider's
API. The host calls it through the worker proxy; everything else (the node registry, the
lifecycle state machine, heartbeats, idle teardown, DNS names, grants) lives in the host.

Subclass :class:`InfrastructurePlugin`, implement :meth:`~InfrastructurePlugin.capabilities`, and
add the groups the provider offers as mixins
(:class:`~tlc_plugin_sdk.infrastructure.NodeProvider`,
:class:`~tlc_plugin_sdk.infrastructure.DeploymentProvider`,
:class:`~tlc_plugin_sdk.infrastructure.StorageFacet`,
:class:`~tlc_plugin_sdk.infrastructure.CatalogFacet`,
:class:`~tlc_plugin_sdk.infrastructure.DnsFacet`). The base mounts one ``/infra/*`` route per
operation the class provides and lists exactly those in ``capabilities.operations``: a mixin's
abstract methods always, an optional method when the class overrides it. Set ``settings`` to a
:class:`~tlc_plugin_sdk.shared.settings.PluginSettings` and ``GET/POST /settings`` are mounted.
"""

from __future__ import annotations

import dataclasses
import re
from abc import abstractmethod
from typing import TYPE_CHECKING, Any, get_args

from tlc_plugin_sdk.contract import HubPlugin
from tlc_plugin_sdk.infrastructure.errors import NotSupported, scrub
from tlc_plugin_sdk.infrastructure.facets import CatalogFacet, DeploymentProvider, DnsFacet, NodeProvider, StorageFacet
from tlc_plugin_sdk.infrastructure.types import (
    CONNECTION_OPERATIONS,
    CONTRACT_GENERATION,
    DEPLOYMENT_NODES_OPTION,
    FIELD_KEY_PATTERN,
    NODE_CREATE_INTENTS,
    NODE_OPERATIONS,
    OPERATIONS,
    PROVIDER_PATTERN,
    STORAGE_KINDS,
    CapabilitiesResponse,
    ConnectionNodeAccess,
    ConnectionVerification,
    FormField,
    Grant,
    GrantRequest,
    GrantUpdate,
    GrantUpdateRequest,
    NodeAccessRequest,
    NodeCapabilities,
    NodeStorageInheritance,
    PermissionEnforcement,
    PermissionOption,
    PermissionSchema,
    StorageCandidates,
    StorageLocationSchema,
    VerifyRequest,
    node_option_problems,
)

if TYPE_CHECKING:
    from tlc_plugin_sdk.shared.settings import PluginSettings

__all__ = ["InfrastructurePlugin", "capabilities_problems", "provided_operations"]

_PROVIDER = re.compile(PROVIDER_PATTERN)
_FIELD_KEY = re.compile(FIELD_KEY_PATTERN)
_MAX_FIELD_LENGTH = 2048
_MAX_RULES = 20


class InfrastructurePlugin(HubPlugin):
    """Base class for infrastructure-provider plugins (``kind = "infrastructure"``).

    A provider implements :meth:`capabilities` and adds the mixins of the groups it offers. The
    methods below the capabilities are the *connect an account* group: each is optional, and
    overriding one mounts its route and lists its operation. A plugin may be any combination of
    groups, including none besides capabilities.

    To add plugin-private routes (an auth flow, a machine check, the data behind the plugin's own
    page), override ``get_route_handlers`` and append to the default list::

        def get_route_handlers(self):
            return [*super().get_route_handlers(), my_private_route]

    Attributes:
        settings: The plugin's settings layer, or ``None`` for a plugin that keeps its own
            ``/settings`` routes (the base then mounts none).
    """

    settings: PluginSettings[Any] | None = None

    # ── capabilities ──

    @abstractmethod
    def capabilities(self) -> CapabilitiesResponse:
        """``GET /infra/capabilities``: what this provider offers and how an account is connected to it.

        Never sent a Connection: anything it says about this host (``host``, whether a method is
        ``available``) is read from the machine's own credential chain. The SDK fills ``storage``
        and ``operations`` before answering, overwriting an author-set value of either, adds the
        option that lets a deployment start its own nodes when a provider of nodes and
        deployments declares none (:func:`settle_permissions`), and answers 502 for a
        declaration :func:`capabilities_problems` finds fault with.
        """

    def readiness(self) -> dict[str, Any]:
        """``{"ready", "missing_fields"}`` for :meth:`capabilities`, from the settings layer.

        A provider that requires a Connection takes its account from the Connection, so before
        answering the SDK settles the declaration with :func:`settle_readiness`: a missing setting
        keyed like an account field stays listed but no longer keeps the provider not ready.

        Returns:
            Keyword arguments for :class:`~tlc_plugin_sdk.infrastructure.CapabilitiesResponse`:
            the settings still needed as prompts, and ``ready`` when no required one is missing.
            A plugin without a settings layer is ready.
        """
        if self.settings is None:
            return {"ready": True, "missing_fields": []}
        missing = self.settings.missing_fields(self.settings.load())
        return {
            "ready": not any(f.required for f in missing),
            "missing_fields": [FormField.from_settings(f) for f in missing],
        }

    # ── connect an account (each optional) ──

    def describe_grant(self, request: GrantRequest) -> Grant:
        """``POST /infra/connection/grant``: what a person runs in their own account (``connection.grant``).

        Called with no Connection: it changes nothing and needs nothing of the account. It may
        read this host's own identity to name what the grant trusts. ``action="update"`` answers
        a link or files that change the existing grant in place, never a create link. The answer
        carries the request's permissions in canonical form and the access fields to store on
        the Connection.

        Args:
            request: The Connection the grant is for and what it should allow.

        Returns:
            The grant, for the person to apply. 3LC never applies it.

        Raises:
            NotSupported: By default (the route is then not mounted).
        """
        msg = "This provider has no grant to describe."
        raise NotSupported(msg)

    def prepare_grant_update(self, request: GrantUpdateRequest) -> GrantUpdate:
        """``POST /infra/connection/grant/update``: prepare a reviewed change (``connection.grant_update``).

        For a provider whose cloud has a reviewed change (a change set). Runs under the
        Connection and prepares, never executes. A provider without one does not implement this:
        its update is ``describe_grant(action="update")``.

        Args:
            request: The installed grant and the permissions asked for.

        Returns:
            Where the change stands.

        Raises:
            NotSupported: By default (the route is then not mounted).
        """
        msg = "This provider prepares no grant updates."
        raise NotSupported(msg)

    def verify_connection(self, request: VerifyRequest) -> ConnectionVerification:
        """``POST /infra/connection/verify``: who the request's Connection is (``connection.verify``).

        Runs under the Connection, after the SDK resolved it. Ask the provider's API who the
        credential is and which account it is in; read back the installed grant when there is
        one. A step that fails raises; a sample that could not be confirmed is a ``warning`` check; a
        refused operation is an ``error`` check.

        Args:
            request: The storage roots to sample.

        Returns:
            The identity, the account as the cloud says it, and what was observed.

        Raises:
            NotSupported: By default (the route is then not mounted).
        """
        msg = "This provider verifies no Connections."
        raise NotSupported(msg)

    def connection_node_access(self, request: NodeAccessRequest, *, apply: bool = False) -> ConnectionNodeAccess:
        """``GET``/``POST /infra/connection/node-access``: inspect or set up node access (``connection.node_access``).

        How a machine on its own sign-in sets up a scoped node identity directly, when it has
        the rights to. The host authorizes Connection administration before applying a setup and
        supplies its own storage roots. Inspection must not change anything in the account.

        Args:
            request: The host's storage roots, and for a setup the reviewed rules.
            apply: ``False`` inspects (``GET``); ``True`` applies the displayed setup (``POST``).

        Returns:
            The setup and whether it is in place.

        Raises:
            NotSupported: By default (the routes are then not mounted).
        """
        msg = "This provider sets up no node access."
        raise NotSupported(msg)

    def storage_candidates(self) -> StorageCandidates:
        """``GET /infra/storage/candidates``: the locations a rule editor can offer (``storage.candidates``).

        Runs under the Connection with a discovery-only grant and returns names, never contents.

        Returns:
            At most 2000 candidates, with ``truncated`` set when the account holds more.

        Raises:
            NotSupported: By default (the route is then not mounted).
        """
        msg = "This provider lists no storage candidates."
        raise NotSupported(msg)

    # ── errors and settings ──

    def secret_values(self) -> list[str]:
        """Every value an error message must never echo.

        The route layer scrubs these from every ``detail`` and ``remedy`` it answers, with the
        request's credential and the request's own secrets. The default is the settings layer's
        secrets when :attr:`settings` is set, else nothing.

        Returns:
            The values (empty ones excluded).
        """
        if self.settings is None:
            return []
        try:
            return self.settings.secret_values(self.settings.load())
        except Exception:
            return []

    def describe_error(self, exc: Exception) -> str:
        """The sentence a person reads for an exception the provider did not word (the 502 detail).

        Every route the SDK mounts, and the errors a transfer or bundle registry's background job
        records, answers an unexpected exception with this. The default is the exception's own
        text scrubbed of :meth:`secret_values`; override to strip what a cloud SDK's message
        carries (resource names, request ids, endpoints). The route layer scrubs the result again,
        so an override need not, and must not truncate or re-encode the text (quote, escape,
        base64): the SDK scrubs whole secret values first and truncates after, and a cut or
        re-encoded secret is no longer recognised.

        Args:
            exc: The exception.

        Returns:
            One or two sentences, untruncated; ``""`` falls back to the default.
        """
        return scrub(str(exc).strip() or type(exc).__name__, self.secret_values())

    def settings_view(self, settings: Any) -> dict[str, Any]:
        """What ``GET /settings`` and ``POST /settings`` answer: the redacted record.

        Override to add computed keys (an effective placement, a derived URL, per-row problems).

        Args:
            settings: The record, as :attr:`settings` loaded or saved it.

        Returns:
            A JSON-serializable dict with no secret value in it.
        """
        if self.settings is None:
            return {}
        return self.settings.redacted(settings)

    # ── operations and routes ──

    def operations(self) -> list[str]:
        """The ids of the operations this class provides (what ``capabilities.operations`` lists)."""
        return provided_operations(self)

    def get_route_handlers(self) -> list[Any]:
        """Litestar handlers for capabilities, every operation the class provides, and ``/settings``.

        Override and extend (``[*super().get_route_handlers(), ...]``) to add plugin-private routes.
        """
        # Litestar lives behind this import: ``import tlc_plugin_sdk`` stays light.
        from tlc_plugin_sdk.infrastructure.routes import build_infra_handlers

        return build_infra_handlers(self)


def _overrides(plugin: object, base: type[Any], method: str) -> bool:
    """Whether ``plugin``'s class provides ``method`` itself rather than inheriting ``base``'s default."""
    return getattr(type(plugin), method, None) is not getattr(base, method)


#: ``(operation, the group it belongs to, the optional method that provides it or "" for always)``.
_PROVIDERS: tuple[tuple[str, type[Any], str], ...] = (
    ("connection.grant", InfrastructurePlugin, "describe_grant"),
    ("connection.grant_update", InfrastructurePlugin, "prepare_grant_update"),
    ("connection.verify", InfrastructurePlugin, "verify_connection"),
    ("connection.node_access", InfrastructurePlugin, "connection_node_access"),
    ("storage.candidates", InfrastructurePlugin, "storage_candidates"),
    ("node.create", NodeProvider, ""),
    ("node.state", NodeProvider, ""),
    ("node.delete", NodeProvider, ""),
    ("node.check", NodeProvider, "check_node"),
    ("node.diagnostics", NodeProvider, "node_diagnostics"),
    ("catalog", CatalogFacet, ""),
    ("catalog.locations", CatalogFacet, "locations"),
    ("deployment.options", DeploymentProvider, "deployment_options"),
    ("deployment.check", DeploymentProvider, "check_deployment"),
    ("deployment.prepare", DeploymentProvider, "prepare_deployment"),
    ("deployment.create", DeploymentProvider, ""),
    ("deployment.state", DeploymentProvider, ""),
    ("deployment.delete", DeploymentProvider, ""),
    ("deployment.retain", DeploymentProvider, "retain_deployment"),
    ("deployment.list", DeploymentProvider, "list_deployments"),
    ("deployment.sweep", DeploymentProvider, "sweep_deployments"),
    ("storage", StorageFacet, ""),
    ("dns", DnsFacet, ""),
)


def provided_operations(plugin: InfrastructurePlugin) -> list[str]:
    """The operations ``plugin``'s class provides, in the order of :data:`OPERATIONS`.

    An operation is provided when the class has its group's mixin and, for an optional one,
    overrides the method. The route layer mounts exactly these.

    Args:
        plugin: The plugin.

    Returns:
        The operation ids implemented by the provider.
    """
    provided = {
        operation
        for operation, group, method in _PROVIDERS
        if isinstance(plugin, group) and (not method or _overrides(plugin, group, method))
    }
    listed = [operation for operation in OPERATIONS if operation in provided]
    return listed


def _field_problems(where: str, fields: list[FormField]) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for f in fields:
        if not _FIELD_KEY.match(f.key):
            problems.append(f"{where}: field key {f.key!r} does not match {FIELD_KEY_PATTERN}")
        if f.key in seen:
            problems.append(f"{where}: field key {f.key!r} is listed twice")
        seen.add(f.key)
        if f.secret != (f.kind == "secret"):
            problems.append(f"{where}: field {f.key!r} must have secret true exactly when its kind is 'secret'")
        if not 1 <= f.max_length <= _MAX_FIELD_LENGTH:
            problems.append(f"{where}: field {f.key!r} has max_length outside 1..{_MAX_FIELD_LENGTH}")
        if f.choices and f.kind != "select":
            problems.append(f"{where}: field {f.key!r} lists choices and is not a select")
    return problems


def _nodes_problems(nodes: NodeCapabilities) -> list[str]:
    """What is wrong with a provider's per-create options and its create page."""
    problems = _field_problems("nodes.options", nodes.options)
    for f in nodes.options:
        where = f"nodes.options: field {f.key!r}"
        if f.kind == "secret":
            problems.append(f"{where} is a secret, and an option is kept on the node and shown")
        if f.kind == "select" and not f.choices:
            problems.append(f"{where} is a select without choices")
        try:
            re.compile(f.pattern)
        except re.error:
            problems.append(f"{where} has a pattern that is not a regular expression")
        else:
            unusable = node_option_problems([dataclasses.replace(f, required=False)], {f.key: f.default})
            problems += [f"{where} has a default the option does not accept: {problem}" for problem in unusable]
    intents = nodes.create_page.intents if nodes.create_page is not None else []
    problems += [
        f"nodes.create_page: intent {str(intent)[:40]!r} is not one of {', '.join(NODE_CREATE_INTENTS)}"
        for intent in intents
        if intent not in NODE_CREATE_INTENTS
    ]
    problems += [
        f"nodes.create_page: intent {intent!r} is listed twice"
        for intent in NODE_CREATE_INTENTS
        if intents.count(intent) > 1
    ]
    return problems


def _option_problems(permissions: PermissionSchema) -> list[str]:
    problems: list[str] = []
    enforcements = get_args(PermissionEnforcement)
    known = set(CONNECTION_OPERATIONS)
    for option in permissions.options:
        where = f"permissions.options: option {option.key!r}"
        if option.enforcement not in enforcements:
            problems.append(f"{where} has enforcement {option.enforcement!r}, not one of {', '.join(enforcements)}")
        elif option.enforcement == "operations":
            unknown = [op for op in dict.fromkeys(option.operations) if op not in known]
            if not option.operations:
                problems.append(f"{where} is enforced by operations and lists none")
            elif unknown:
                problems.append(
                    f"{where} is enforced by operations and lists operations the Config Service does not allow on "
                    f"a Connection: {unknown!r}"
                )
    listed_by: dict[str, list[str]] = {}
    for option in permissions.options:
        for op in dict.fromkeys(option.operations):
            listed_by.setdefault(op, []).append(option.key)
    by_operations = {option.key for option in permissions.options if option.enforcement == "operations"}
    shared: dict[tuple[str, ...], list[str]] = {}
    for op, keys in listed_by.items():
        if len(keys) > 1 and (op == "node.create" or by_operations & set(keys)):
            shared.setdefault(tuple(keys), []).append(op)
    problems += [
        f"permissions.options: {', '.join(ops)} may be listed by one option only, and more than one lists "
        f"{'it' if len(ops) == 1 else 'them'}: {list(keys)!r}"
        for keys, ops in shared.items()
    ]
    enabling = listed_by.get("node.create", [])
    complete = {DEPLOYMENT_NODES_OPTION, *(enabling if len(enabling) == 1 else [])}
    required = ", ".join(NODE_OPERATIONS)
    problems += [
        f"permissions.options: option {option.key!r} lets nodes be started and must list {required}"
        for option in permissions.options
        if option.key in complete and not set(NODE_OPERATIONS) <= set(option.operations)
    ]
    return problems


def _node_storage_problems(plugin: InfrastructurePlugin, permissions: PermissionSchema) -> list[str]:
    problems: list[str] = []
    inheritances = get_args(NodeStorageInheritance)
    if permissions.node_storage not in inheritances:
        problems.append(
            f"permissions.node_storage: {permissions.node_storage!r} is not one of {', '.join(inheritances)}"
        )
        return problems
    key = permissions.node_storage_option
    if permissions.node_storage == "option":
        named = next((option for option in permissions.options if option.key == key), None)
        if not key:
            problems.append("permissions.node_storage_option: must name an option when node_storage is 'option'")
        elif named is None or named.enforcement != "grant":
            problems.append(f"permissions.node_storage_option: {key!r} is not a declared grant option")
        elif named.purpose != "nodes" or "node.create" in named.operations:
            problems.append(
                f"permissions.node_storage_option: {key!r} must be an option of purpose 'nodes' that does not "
                "enable node.create"
            )
    elif key:
        problems.append("permissions.node_storage_option: must be empty unless node_storage is 'option'")
    if permissions.node_storage != "never" and permissions.storage is None:
        problems.append(f"permissions.node_storage: {permissions.node_storage!r} needs a storage schema")
    if permissions.node_storage != "never" and not isinstance(plugin, NodeProvider):
        problems.append(f"permissions.node_storage: {permissions.node_storage!r} needs the class to be a NodeProvider")
    return problems


def settle_readiness(caps: CapabilitiesResponse) -> None:
    """Count the account's settings as satisfied when the Connection carries the account.

    When ``caps.requires_connection`` is set, every call names a Connection, and that Connection
    carries the account (its ``account.fields`` and ``account.defaults``). A missing setting with
    the key of one of those fields is then listed as optional (``required=False``): a plugin's own
    settings page may still offer it, for a Connection that leaves the account empty, but it no
    longer keeps the provider not ready. ``ready`` turns true when that was all that kept it false:
    no other required field is missing and ``not_ready_reason`` is empty. Without
    ``requires_connection`` the declaration is left as it is.

    Args:
        caps: The declaration, changed in place.
    """
    if not caps.requires_connection or caps.account is None:
        return
    from_connection = {f.key for f in caps.account.fields} | {f.key for f in caps.account.defaults}
    settled = False
    for missing in caps.missing_fields:
        if missing.key in from_connection and missing.required:
            missing.required = False
            settled = True
    if settled and not caps.ready and not caps.not_ready_reason:
        caps.ready = not any(f.required for f in caps.missing_fields)


def settle_permissions(plugin: InfrastructurePlugin, caps: CapabilitiesResponse) -> None:
    """Supply the option that lets a deployment start its own nodes, when the provider declares none.

    A provider that is both a ``NodeProvider`` and a ``DeploymentProvider`` and declares no option
    whose ``operations`` include ``node.create`` gets
    :data:`~tlc_plugin_sdk.infrastructure.types.DEPLOYMENT_NODES_OPTION`, on by default and
    enforced by the Config Service (``enforcement="operations"``): it enables
    :data:`~tlc_plugin_sdk.infrastructure.types.NODE_OPERATIONS` and is never part of the grant.
    It is on whenever those operations are allowed on the Connection, whatever allowed them, and
    off stops every node start through the Connection, a host's as well as a deployment's;
    ``ConnectionPermissions.nodes`` does not change that.
    A provider that declares such an option, or one with that key, keeps its own; the
    declaration's ``PermissionSchema`` is replaced, never changed.

    Args:
        plugin: The plugin whose class says which groups it provides.
        caps: The declaration, changed in place.
    """
    if not (isinstance(plugin, NodeProvider) and isinstance(plugin, DeploymentProvider)):
        return
    if any(
        "node.create" in option.operations or option.key == DEPLOYMENT_NODES_OPTION
        for option in caps.permissions.options
    ):
        return
    supplied = PermissionOption(
        key=DEPLOYMENT_NODES_OPTION,
        label="Deployments start their own nodes",
        purpose="deployments",
        help=(
            "A deployment created through this Connection starts, checks and stops its nodes through it. "
            "Off, no node is started through this Connection at all, by a deployment or a host."
        ),
        default=True,
        operations=list(NODE_OPERATIONS),
        enforcement="operations",
    )
    caps.permissions = dataclasses.replace(caps.permissions, options=[*caps.permissions.options, supplied])


#: A URL scheme as a storage schema declares it: the name alone, lower case, without ``://``.
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*$")


def _scheme_problems(storage: StorageLocationSchema) -> list[str]:
    """What is wrong with the schemes a storage schema declares."""
    problems = [
        f"permissions.storage: scheme {scheme!r} is not a URL scheme name (lower case, without ://)"
        for scheme in dict.fromkeys([storage.scheme, *storage.schemes])
        if not _SCHEME_RE.fullmatch(scheme)
    ]
    if storage.scheme not in storage.schemes:
        problems.append(f"permissions.storage: schemes does not list scheme {storage.scheme!r}")
    if len(set(storage.schemes)) != len(storage.schemes):
        problems.append("permissions.storage: schemes lists a scheme twice")
    return problems


def capabilities_problems(plugin: InfrastructurePlugin, caps: CapabilitiesResponse) -> list[str]:
    """What is wrong with a capabilities declaration, one sentence each; ``[]`` when it is valid.

    The rules: ``provider`` matches :data:`~tlc_plugin_sdk.infrastructure.types.PROVIDER_PATTERN`;
    ``contract`` is this generation; field keys are well formed and unique per list, and across
    the account's fields, its defaults and each method's fields; a field is ``secret`` exactly when
    its kind is; there is at most one access method per kind and at most one ``preferred``; every
    permission option's key is unique and its ``enforcement`` is ``grant`` or ``operations``; an
    option enforced by ``operations`` lists some operations, all of
    :data:`~tlc_plugin_sdk.infrastructure.types.CONNECTION_OPERATIONS`, and none another option
    lists; at most one option enables ``node.create``, and that option, like any keyed
    :data:`~tlc_plugin_sdk.infrastructure.types.DEPLOYMENT_NODES_OPTION`, lists every one of
    :data:`~tlc_plugin_sdk.infrastructure.types.NODE_OPERATIONS`; a storage schema's ``schemes`` are
    URL scheme names, each once, with its ``scheme`` among them; ``node_storage`` is ``never``,
    ``always`` or ``option``; ``node_storage_option`` is set exactly when ``node_storage`` is
    ``option`` and names a declared ``grant`` option of purpose ``nodes`` that does not enable
    ``node.create``; a ``node_storage`` other than ``never`` needs a storage schema and a
    ``NodeProvider``; a storage schema allows 1 to 20 rules; the storage a ``StorageFacet``
    declares is of a kind in :data:`~tlc_plugin_sdk.infrastructure.types.STORAGE_KINDS`; a node's
    ``options`` follow the field rules, none is a ``secret``, a select lists choices, a
    ``pattern`` compiles and a ``default`` is a value the field itself accepts; a ``create_page``
    lists each of its intents once, all of
    :data:`~tlc_plugin_sdk.infrastructure.types.NODE_CREATE_INTENTS`; ``nodes``
    is set exactly when the class is a ``NodeProvider`` and ``deployments`` exactly when it is a
    ``DeploymentProvider``.

    Args:
        plugin: The plugin whose class the declaration must agree with.
        caps: The declaration.

    Returns:
        The problems.
    """
    problems: list[str] = []
    if not _PROVIDER.match(caps.provider):
        problems.append(f"provider {caps.provider!r} does not match {PROVIDER_PATTERN}")
    if caps.contract != CONTRACT_GENERATION:
        problems.append(f"contract is {caps.contract!r}, not {CONTRACT_GENERATION}")
    problems += _field_problems("missing_fields", caps.missing_fields)
    account_fields: list[FormField] = []
    if caps.account is not None:
        problems += _field_problems("account.fields", caps.account.fields)
        problems += _field_problems("account.defaults", caps.account.defaults)
        account_fields = [*caps.account.fields, *caps.account.defaults]
        shared = {f.key for f in caps.account.fields} & {f.key for f in caps.account.defaults}
        problems += [f"account: field key {key!r} is both a field and a default" for key in sorted(shared)]
    kinds: set[str] = set()
    for method in caps.access_methods:
        where = f"access_methods[{method.kind}]"
        if method.kind in kinds:
            problems.append(f"{where}: more than one access method of this kind")
        kinds.add(method.kind)
        problems += _field_problems(f"{where}.fields", method.fields)
        clash = {f.key for f in method.fields} & {f.key for f in account_fields}
        problems += [f"{where}: field key {key!r} is also an account field" for key in sorted(clash)]
    if sum(1 for method in caps.access_methods if method.preferred) > 1:
        problems.append("access_methods: more than one is preferred")
    option_keys = [option.key for option in caps.permissions.options]
    problems += [
        f"permissions.options: key {key!r} is listed twice"
        for key in sorted(set(option_keys))
        if option_keys.count(key) > 1
    ]
    problems += _option_problems(caps.permissions)
    problems += _node_storage_problems(plugin, caps.permissions)
    storage = caps.permissions.storage
    if storage is not None and not 1 <= storage.max_rules <= _MAX_RULES:
        problems.append(f"permissions.storage: max_rules is outside 1..{_MAX_RULES}")
    if caps.storage is not None and caps.storage.kind not in STORAGE_KINDS:
        problems.append(f"storage.kind: {caps.storage.kind!r} is not one of {', '.join(STORAGE_KINDS)}")
    if storage is not None:
        problems += _scheme_problems(storage)
    if caps.nodes is not None:
        problems += _nodes_problems(caps.nodes)
    if (caps.nodes is not None) != isinstance(plugin, NodeProvider):
        problems.append("nodes must be set exactly when the class is a NodeProvider")
    if (caps.deployments is not None) != isinstance(plugin, DeploymentProvider):
        problems.append("deployments must be set exactly when the class is a DeploymentProvider")
    return problems
