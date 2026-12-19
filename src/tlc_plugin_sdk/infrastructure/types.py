# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The typed wire between a host and an infrastructure plugin: contract generation 2.

Every message the host sends a provider, and every answer it reads, is a dataclass here (the
Connection binding and its permissions are in :mod:`tlc_plugin_sdk.connections`). The rules every
one of them follows:

- ``from_dict(data)`` reads only known keys; unknown keys are dropped; ``None`` or a missing key
  is the field default; scalars are coerced and lists filtered to their item type, so an older or
  newer peer never raises here.
- ``to_dict()`` emits every field. A key whose presence carries meaning (a quote the provider
  does not have, a part of capabilities the provider does not offer) is omitted when it is
  ``None``, and a few answers omit a key that is empty where their docstring says so.
- A provider value a person must see comes with its display text from the provider. Nothing above
  the plugin parses a provider identifier.
- There is no untyped ``extra``. The one free-form display a node carries is its bounded
  :class:`DetailRow` list, which is shown and never read. A value only the plugin's own page needs
  is served by the plugin's own routes.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar, Literal, Self, cast

from tlc_plugin_sdk.connections import ConnectionKind, ConnectionPermissions, StorageAccessMode, StorageRule
from tlc_plugin_sdk.infrastructure._wire import (
    Wire,
    _bool,
    _dict_list,
    _int,
    _int_list,
    _mapping,
    _opt_bool,
    _opt_float,
    _opt_int,
    _str,
    _str_dict,
    _str_list,
    _stripped,
    refuse_unknown,
)
from tlc_plugin_sdk.infrastructure.errors import InvalidRequest, error_body

__all__ = [
    "AGENT_TLS_MODES",
    "CHECK_LEVELS",
    "CONNECTION_OPERATIONS",
    "CONTRACT_GENERATION",
    "CURRENCY_PATTERN",
    "DEPLOYMENT_NODES_OPTION",
    "FIELD_KEY_PATTERN",
    "MAX_CATALOG_COLUMNS",
    "MAX_DETAIL_ROWS",
    "MAX_ROW_LABEL",
    "MAX_ROW_VALUE",
    "NODE_CREATE_INTENTS",
    "NODE_OPERATIONS",
    "OPERATIONS",
    "PROVIDER_PATTERN",
    "AccessMethod",
    "AccountSchema",
    "Address",
    "AgentTls",
    "AgentTlsMode",
    "BundleRequest",
    "CapabilitiesResponse",
    "Catalog",
    "CatalogColumn",
    "CatalogPurpose",
    "CatalogRequest",
    "CheckLevel",
    "Choice",
    "ColumnType",
    "ConnectionKind",
    "ConnectionNodeAccess",
    "ConnectionPermissions",
    "ConnectionVerification",
    "CostNote",
    "CreateNodeRequest",
    "CreateNodeResponse",
    "CreatePage",
    "CreateStorageRequest",
    "DeleteObjectsRequest",
    "DeploymentBootstrap",
    "DeploymentCapabilities",
    "DeploymentCheck",
    "DeploymentCheckRequest",
    "DeploymentHostnames",
    "DeploymentInstance",
    "DeploymentListing",
    "DeploymentOptions",
    "DeploymentOptionsRequest",
    "DeploymentPrepareRequest",
    "DeploymentPrepared",
    "DeploymentRequest",
    "DeploymentResponse",
    "DeploymentStorage",
    "DetailRow",
    "DnsChange",
    "DnsRecord",
    "DnsRecords",
    "DnsZone",
    "ErrorAnswer",
    "FieldKind",
    "FormField",
    "Grant",
    "GrantFile",
    "GrantObservation",
    "GrantRequest",
    "GrantUpdate",
    "GrantUpdateRequest",
    "GrantUpdateStatus",
    "HostIdentity",
    "IdentityTokenSpec",
    "Location",
    "Locations",
    "NodeAccessRequest",
    "NodeCapabilities",
    "NodeCheckRequest",
    "NodeCreateIntent",
    "NodeKind",
    "NodeProviderState",
    "NodeSize",
    "NodeStateResponse",
    "NodeStorageAccess",
    "NodeStorageInheritance",
    "ObjectListing",
    "Offer",
    "PermissionEnforcement",
    "PermissionOption",
    "PermissionSchema",
    "PlacementChoice",
    "PlacementField",
    "PreflightCheck",
    "PreflightResponse",
    "PresignRequest",
    "PresignResponse",
    "Pricing",
    "Purpose",
    "Region",
    "SettingsField",
    "StorageAccess",
    "StorageAccessMode",
    "StorageCandidate",
    "StorageCandidates",
    "StorageCapabilities",
    "StorageDeleted",
    "StorageGrant",
    "StorageItem",
    "StorageListing",
    "StorageLocationSchema",
    "StorageRoot",
    "StorageRule",
    "SweepItem",
    "SweepReport",
    "SweepRequest",
    "TokenIdentity",
    "TransferRequest",
    "VerifyRequest",
    "catalog_problems",
    "detail_row_problems",
    "is_node_state",
    "node_facts_problems",
    "node_option_problems",
    "without_bad_node_facts",
]

#: The generation of this contract. A host registers an infrastructure plugin only when its
#: capabilities say this number.
CONTRACT_GENERATION = 2

#: Every operation id ``capabilities.operations`` can list, in the order it lists them. The SDK
#: lists an operation exactly when it mounted the operation's route.
OPERATIONS: tuple[str, ...] = (
    "connection.grant",
    "connection.grant_update",
    "connection.verify",
    "connection.node_access",
    "storage.candidates",
    "node.create",
    "node.state",
    "node.delete",
    "node.check",
    "node.diagnostics",
    "catalog",
    "catalog.locations",
    "deployment.options",
    "deployment.check",
    "deployment.prepare",
    "deployment.create",
    "deployment.state",
    "deployment.delete",
    "deployment.retain",
    "deployment.list",
    "deployment.sweep",
    "storage",
    "dns",
)

#: What a provider slug matches.
PROVIDER_PATTERN = r"^[a-z0-9][a-z0-9._-]*$"
#: What a form field's key matches.
FIELD_KEY_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"

FieldKind = Literal["text", "secret", "select"]
Purpose = Literal["deployments", "nodes", "storage"]
NodeKind = Literal["gpu", "cpu"]
StorageKind = Literal["bucket", "volume"]
#: The kinds of storage the contract defines: ``bucket`` is addressed by URL (an S3 bucket, an Azure container),
#: ``volume`` is mounted on a node. A provider's own word for one goes in ``StorageCapabilities.label``.
STORAGE_KINDS: tuple[StorageKind, ...] = ("bucket", "volume")
Pricing = Literal["on_demand", "spot"]
#: What a check found: nothing in the way, something a person should know that stops nothing, or
#: something that stops the start until a person acts.
CheckLevel = Literal["ok", "warning", "blocked"]
CHECK_LEVELS: tuple[CheckLevel, ...] = ("ok", "warning", "blocked")
#: What a currency matches: an ISO 4217 code in upper case.
CURRENCY_PATTERN = r"^[A-Z]{3}$"
#: The bounds of a node's detail rows. A label's bound is also a catalog column label's, and a
#: value's bound that of every other text a node answer or a catalog cell carries.
MAX_DETAIL_ROWS = 12
MAX_ROW_LABEL = 40
MAX_ROW_VALUE = 120
#: How many columns of its own a catalog may declare.
MAX_CATALOG_COLUMNS = 6
#: What a provider's create page can be opened for besides a plain new node: a copy of an existing
#: node (``like_node``), and a node for a plugin that is waiting to run on it (``for_plugin``).
NodeCreateIntent = Literal["like_node", "for_plugin"]
NODE_CREATE_INTENTS: tuple[NodeCreateIntent, ...] = ("like_node", "for_plugin")
#: What a catalog's extra column holds, as ``hub.query`` types a list's columns (Hub and Compute Service 1.4): a
#: ``string`` column holds text, which a query matches by value or by word and the size picker searches; a ``float``
#: column holds a number, which a query bounds by a least and a highest value and the size picker sorts. Two of a
#: list's column types (:data:`tlc_plugin_sdk.mcp.ListColumnType`): the ones the size picker draws.
ColumnType = Literal["string", "float"]
#: Where TLS to a node agent ends. ``agent``: the agent serves TLS itself, with a certificate and key
#: the host minted for the node and pins. ``provider``: the provider's platform ends TLS in front of
#: the agent (an HTTPS proxy with a publicly trusted certificate for a DNS name), and the agent serves
#: plain HTTP behind it.
AgentTlsMode = Literal["agent", "provider"]
AGENT_TLS_MODES: tuple[AgentTlsMode, ...] = ("agent", "provider")
#: How a node reaches storage: through the identity attached to it, with what the machine already
#: has, or not at all.
NodeStorageAccess = Literal["identity", "ambient", "none"]
CatalogPurpose = Literal["gpu_node", "cpu_node", "deployment"]
GrantUpdateStatus = Literal["pending", "ready", "applied", "no_changes", "permission_required", "failed"]
#: Who enforces a permission option: the customer's grant in the account (``grant``), or the Config
#: Service alone, through the Connection's allowed operations (``operations``).
PermissionEnforcement = Literal["grant", "operations"]
#: Whether a node started through a Connection gets the Connection's storage access: ``never``,
#: ``always``, or as the grant option named by ``PermissionSchema.node_storage_option`` says.
NodeStorageInheritance = Literal["never", "always", "option"]

#: The key of the option the SDK supplies for a provider that starts both nodes and deployments
#: and declares no option enabling ``node.create`` itself.
DEPLOYMENT_NODES_OPTION = "deployments_start_nodes"
#: The Config Service operations a deployment needs to start, check and stop its own nodes.
NODE_OPERATIONS: tuple[str, ...] = ("node.create", "node.describe", "node.terminate")
#: The operations the Config Service can allow on a Connection, the ones an option enforced by
#: ``operations`` may list.
CONNECTION_OPERATIONS: tuple[str, ...] = (
    *NODE_OPERATIONS,
    "workspace.create",
    "storage.list",
    "storage.discover",
    "storage.create",
    "storage.presign",
    "storage.delete",
    "storage.transfer",
    "credential.use",
)


# ── Errors ─────────────────────────────────────────────────────────────────────


@dataclass
class ErrorAnswer(Wire):
    """The body of every non-2xx answer of an infrastructure route.

    Attributes:
        detail: The sentence a person reads.
        code: What a host branches on (:data:`~tlc_plugin_sdk.infrastructure.errors.ERROR_CODES`).
        remedy: What a person can do about it, or ``""``.
        retry_after_s: Seconds after which a repeat may succeed, or ``None``.
    """

    detail: str
    code: str = "provider_error"
    remedy: str = ""
    retry_after_s: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """All four keys, ``retry_after_s`` as ``null`` when unset."""
        return error_body(self.detail, self.code, self.remedy, self.retry_after_s)


# ── Settings ───────────────────────────────────────────────────────────────────


@dataclass
class SettingsField:
    """One field of a plugin's settings, as the settings layer describes it to the plugin's own page.

    On the wire to a host, a prompt is a :class:`FormField` (:meth:`FormField.from_settings`).

    Attributes:
        key: The settings key.
        label: What the prompt says.
        required: Whether a node cannot be created without it.
        secret: Whether the value is a secret (masked input, never echoed).
        help: Where the value is found, in a sentence.
        href: A link to where the value is found.
        placeholder: An example value.
    """

    key: str
    label: str
    required: bool = True
    secret: bool = False
    help: str = ""
    href: str = ""
    placeholder: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> SettingsField:
        """Parse one field description (anything else is an empty field)."""
        d = _mapping(data)
        return cls(
            key=_str(d.get("key")),
            label=_str(d.get("label")),
            required=_bool(d.get("required"), True),
            secret=_bool(d.get("secret")),
            help=_str(d.get("help")),
            href=_str(d.get("href")),
            placeholder=_str(d.get("placeholder")),
        )

    def to_dict(self) -> dict[str, Any]:
        """All seven keys, always."""
        return {
            "key": self.key,
            "label": self.label,
            "required": self.required,
            "secret": self.secret,
            "help": self.help,
            "href": self.href,
            "placeholder": self.placeholder,
        }


# ── Capabilities ───────────────────────────────────────────────────────────────


@dataclass
class Choice(Wire):
    """One option of a ``select`` field.

    Attributes:
        id: The value stored.
        label: What a person reads; ``""`` shows the id.
    """

    id: str
    label: str = ""


@dataclass
class FormField(Wire):
    """One value a person is asked for. The Hub renders it; nothing above the plugin reads it.

    Attributes:
        key: The key the value is stored under (:data:`FIELD_KEY_PATTERN`), unique within its list.
        label: What the prompt says.
        kind: ``text``, ``secret`` or ``select``.
        required: Whether the form cannot be submitted without it.
        secret: Masked input, never echoed, stored only in a sealed value. True exactly when
            ``kind == "secret"``.
        help: Where the value is found, in a sentence.
        href: A help link for the field.
        example: An example value, shown as the placeholder.
        pattern: A regular expression the whole value must match; ``""`` accepts anything.
        max_length: The longest value accepted, 1 to 2048.
        choices: The options of a ``select``.
        default: The value a new form starts with.
    """

    key: str
    label: str
    kind: FieldKind = "text"
    required: bool = True
    secret: bool = False
    help: str = ""
    href: str = ""
    example: str = ""
    pattern: str = ""
    max_length: int = 256
    choices: list[Choice] = field(default_factory=list)
    default: str = ""

    @classmethod
    def from_settings(cls, described: SettingsField) -> FormField:
        """The prompt for a settings field the plugin still needs (an entry of ``missing_fields``).

        Args:
            described: The field, as the settings layer describes it.

        Returns:
            The form field; a secret one has ``kind == "secret"``.
        """
        return cls(
            key=described.key,
            label=described.label,
            kind="secret" if described.secret else "text",
            required=described.required,
            secret=described.secret,
            help=described.help,
            href=described.href,
            example=described.placeholder,
        )


@dataclass
class AccountSchema(Wire):
    """How this provider names an account.

    Attributes:
        noun: What an account is called (``"AWS account"``).
        fields: The identity of the account: compared, key for key, with what the cloud says
            when the Connection is verified. Empty when the secret is the account, or when the
            account is pasted back with a grant (:attr:`AccessMethod.paste_back`).
        defaults: What is not identity: a default location.
        help: A sentence shown with the form.
    """

    noun: str
    fields: list[FormField] = field(default_factory=list)
    defaults: list[FormField] = field(default_factory=list)
    help: str = ""


@dataclass
class IdentityTokenSpec(Wire):
    """What a ``KEYLESS`` access method needs a host-minted identity token for.

    Attributes:
        audience: The ``aud`` the provider's token exchange expects (``api://AzureADTokenExchange``).
    """

    audience: str


@dataclass
class AccessMethod(Wire):
    """One way a Compute Service obtains authority in an account.

    Attributes:
        kind: The Connection kind this method creates.
        label: What a person reads (``"Uses access you grant to 3LC"``).
        summary: One sentence shown under the label.
        purposes: What a Connection of this method may be for.
        available: Whether this host can use the method at all.
        unavailable_reason: The sentence when it cannot.
        preferred: The method a new Connection gets; at most one method says so.
        fields: The method's ``access`` fields a person enters.
        grants: Whether ``describe_grant`` applies to this method.
        asks_locations: Whether this method asks the person to choose storage locations.
        identity_token: ``KEYLESS`` only: the host sends a token it obtained for the Connection
            and this audience in ``x-3lc-connection-token`` on every call; ``None`` for none.
        paste_back: Access fields a person reads off the finished grant and enters after it ran;
            only when ``grants``.
        setup_title: The title of the step a person takes in their cloud after the form
            (``"Grant access in Azure"``); ``""`` leaves the host's own title.
    """

    kind: ConnectionKind
    label: str
    summary: str = ""
    purposes: list[Purpose] = field(default_factory=lambda: ["deployments", "nodes", "storage"])
    available: bool = True
    unavailable_reason: str = ""
    preferred: bool = False
    fields: list[FormField] = field(default_factory=list)
    grants: bool = False
    asks_locations: bool = False
    identity_token: IdentityTokenSpec | None = None
    paste_back: list[FormField] = field(default_factory=list)
    setup_title: str = ""


@dataclass
class HostIdentity(Wire):
    """Who this host is to the provider, read from the machine's own credential chain only.

    Attributes:
        display: What a person recognises.
        principal: The host principal used when preparing a grant, when applicable.
        matches: The access fields a Connection must carry, with these values, to act for this
            host. ``{}`` scopes nothing.
        deployment_of: On a deployment, the access fields of the Connection it was launched
            through. A Connection carrying all of them belongs to this host whatever ``matches`` says.
    """

    display: str = ""
    principal: str = ""
    matches: dict[str, str] = field(default_factory=dict)
    deployment_of: dict[str, str] = field(default_factory=dict)


@dataclass
class PermissionOption(Wire):
    """A provider-declared switch of a Connection's permissions.

    A ``grant`` option is part of what the customer grants in the account: its value is
    ``ConnectionPermissions.options[key]``, changing it is a grant update, and its ``operations``
    are allowed while it is on. An ``operations`` option is enforced by the Config Service alone:
    it is on exactly when every one of its ``operations`` is among the Connection's allowed
    operations, whatever purpose allowed them; turning it off removes those operations for every
    use of the Connection, deployments and hosts alike. A change applies at once, and the option
    is never a key of ``ConnectionPermissions.options``.

    Attributes:
        key: The option's id, unique among the options; for a ``grant`` option, its key in
            ``ConnectionPermissions.options``.
        label: What a person reads.
        purpose: Which of the three purposes it belongs under.
        help: A sentence shown with it.
        default: Its value on a new Connection.
        operations: The Config Service operations it enables.
        enforcement: Who enforces it; an unreadable value reads as ``grant``.
    """

    key: str
    label: str
    purpose: Purpose
    help: str = ""
    default: bool = False
    operations: list[str] = field(default_factory=list)
    enforcement: PermissionEnforcement = "grant"


@dataclass
class StorageLocationSchema(Wire):
    """How a storage rule's location is written for this provider.

    Attributes:
        scheme: The URL scheme a rule's location is written in (``"s3"``, ``"abfss"``).
        example: An example location (``"s3://my-bucket/projects"``).
        pattern: A regular expression one rule's location must match, wildcards included. The
            wildcard character is ``*``: a location that holds one is a pattern, and one without
            names exact storage.
        access_modes: The modes this cloud can express.
        help: A sentence shown with the editor.
        max_rules: How many rules a Connection may carry, 1 to 20.
        schemes: Every URL scheme a deployment of this provider serves from this storage, ``scheme``
            among them (``["abfss", "abfs"]`` for a store reached over two). It is what a deployment's
            Object Service is bound to
            (:func:`~tlc_plugin_sdk.infrastructure.deployment_boot.render_deployment_script`), and how a
            host tells a location the deployment reaches from one in another store. Left empty it is
            ``[scheme]``.
        container_noun: What a top-level storage container is called, plural and lower case
            (``"buckets"``, ``"containers"``), as in "Browse containers and folders"; ``""`` leaves the
            host's own word.
    """

    scheme: str
    example: str
    pattern: str
    access_modes: list[StorageAccessMode] = field(default_factory=lambda: ["read", "read_write"])
    help: str = ""
    max_rules: int = 20
    schemes: list[str] = field(default_factory=list)
    container_noun: str = ""

    def __post_init__(self) -> None:
        if not self.schemes and self.scheme:
            self.schemes = [self.scheme]


@dataclass
class PermissionSchema(Wire):
    """What a Connection's permissions can say for this provider.

    Attributes:
        options: The provider's own switches.
        storage: How storage rules are written, or ``None`` when this provider has none.
        node_storage: Whether a node started through a Connection gets the Connection's storage
            access: ``never``, ``always``, or as the ``grant`` option ``node_storage_option`` says.
        node_storage_option: The key of that option; set exactly when ``node_storage`` is ``option``.
    """

    options: list[PermissionOption] = field(default_factory=list)
    storage: StorageLocationSchema | None = None
    node_storage: NodeStorageInheritance = "never"
    node_storage_option: str = ""


@dataclass
class CreatePage(Wire):
    """The provider's own page creates its nodes. The Hub links to the plugin's page by this declaration.

    A declared page always handles a plain new node.

    Attributes:
        intents: What else the page can be opened for (:data:`NODE_CREATE_INTENTS`): ``like_node``
            when it prefills itself from a node to copy, ``for_plugin`` when it starts a node for a
            plugin that is waiting and hands the node back.
    """

    intents: list[NodeCreateIntent] = field(default_factory=list)


@dataclass
class NodeCapabilities(Wire):
    """What nodes this provider starts.

    Attributes:
        kinds: ``gpu``, ``cpu`` or both.
        types: The configured node types, offered by the create-node dialog.
        type_label: What a node type is called (``"Machine"``).
        location_label: What a location is called in node forms.
        pricing: How a node may be paid for.
        storage_access: How a node of this provider can reach storage.
        type_connections: ``{node_type: connection_id}`` for a provider whose node types each
            have a credential of their own (a machine and its ssh key). The host creates and
            checks a node of that type on the named Connection when the request names none,
            under a grant for the person asking.
        options: The provider's own choices for one node (a subnet, an image, a volume), as form
            fields. A create or check request carries the chosen values in ``options``, which the
            SDK checks against these fields before the provider sees them. The host keeps the
            values on the node and shows them again, so a field is never a ``secret``.
        create_page: Set when the plugin's page creates this provider's nodes; ``None`` when it
            has no create page.
        agent_tls: Where TLS to the node agent ends (:data:`AgentTlsMode`). ``agent``, the default:
            the host sends each node a certificate and key of its own and the agent serves TLS with
            them. ``provider``: the platform ends TLS in front of the agent, and ``agent_url`` is an
            ``https`` URL on a DNS name whose certificate is publicly trusted. The host decides a
            node's mode from this before the node exists.
    """

    kinds: list[NodeKind] = field(default_factory=lambda: ["gpu"])
    types: list[str] = field(default_factory=list)
    type_label: str = ""
    location_label: str = "Location"
    pricing: list[Pricing] = field(default_factory=lambda: ["on_demand"])
    storage_access: list[Literal["identity", "ambient"]] = field(default_factory=list)
    type_connections: dict[str, str] = field(default_factory=dict)
    options: list[FormField] = field(default_factory=list)
    create_page: CreatePage | None = None
    agent_tls: AgentTlsMode = "agent"

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Read a provider's ``nodes``; ``type_connections`` keeps only non-blank string names and ids, stripped."""
        nodes = super().from_dict(data)
        raw = _mapping(data).get("type_connections")
        nodes.type_connections = (
            {
                k.strip(): v.strip()
                for k, v in raw.items()
                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
            }
            if isinstance(raw, Mapping)
            else {}
        )
        return nodes


@dataclass
class DeploymentCapabilities(Wire):
    """What deployments this provider hosts.

    Attributes:
        certificate: Who obtains a deployment's certificate in a launcher's zone: the ``machine``
            itself once its names resolve to it, or the ``provider`` (a managed certificate).
        shared_ingress: ``check_deployment`` answers an ``ingress_key``.
        sslip: The provider can name a deployment by its own address.
    """

    certificate: Literal["machine", "provider"]
    shared_ingress: bool = False
    sslip: bool = False


@dataclass
class StorageCapabilities:
    """What the storage a provider offers can do: the ``storage`` object of capabilities, and the header of a listing.

    Attributes:
        kind: ``"bucket"`` (storage addressed by URL) or ``"volume"`` (storage mounted on a node); a
            declaration with any other kind is refused. Readers offer storage by kind, so the
            provider's own word ("container") goes in ``label``.
        label: What the Hub calls one (``"S3 bucket"``, ``"Azure storage container"``,
            ``"RunPod network volume"``).
        creatable: ``POST /infra/storage`` works.
        upload: ``POST /infra/storage/presign`` (mode ``upload``) works.
        browse: ``GET /infra/storage/list`` works.
        download: ``POST /infra/storage/presign`` (mode ``download``) works.
        bundle: ``POST /infra/storage/bundle`` works.
        delete: ``POST /infra/storage/delete`` works.
        transfer: ``POST /infra/storage/transfer`` works.
        rename: A transfer of one item with ``rename_to`` works.
        default_id: The storage a node gets when the request names none (``""`` for none).
        upload_hint: Why the browser cannot fill this storage right now, in a sentence.
    """

    kind: StorageKind
    label: str
    creatable: bool = True
    upload: bool = True
    browse: bool = True
    download: bool = True
    bundle: bool = True
    delete: bool = True
    transfer: bool = True
    rename: bool = True
    default_id: str = ""
    upload_hint: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> StorageCapabilities:
        """Parse the ``storage`` object of capabilities or the header of a listing."""
        d = _mapping(data)
        return cls(
            kind=cast("StorageKind", _str(d.get("kind"))),
            label=_str(d.get("label")),
            creatable=_bool(d.get("creatable"), True),
            upload=_bool(d.get("upload"), True),
            browse=_bool(d.get("browse"), True),
            download=_bool(d.get("download"), True),
            bundle=_bool(d.get("bundle"), True),
            delete=_bool(d.get("delete"), True),
            transfer=_bool(d.get("transfer"), True),
            rename=_bool(d.get("rename"), True),
            default_id=_str(d.get("default_id")),
            upload_hint=_str(d.get("upload_hint")),
        )

    def to_dict(self) -> dict[str, Any]:
        """Every flag; ``default_id`` and ``upload_hint`` only when non-empty."""
        d: dict[str, Any] = {
            "kind": self.kind,
            "label": self.label,
            "creatable": self.creatable,
            "upload": self.upload,
            "browse": self.browse,
            "download": self.download,
            "bundle": self.bundle,
            "delete": self.delete,
            "transfer": self.transfer,
            "rename": self.rename,
        }
        if self.default_id:
            d["default_id"] = self.default_id
        if self.upload_hint:
            d["upload_hint"] = self.upload_hint
        return d


@dataclass
class CapabilitiesResponse(Wire):
    """What a provider answers for ``GET /infra/capabilities``.

    The SDK fills ``storage`` (from the storage facet) and ``operations`` (from the routes it
    mounted) before answering, overwriting an author-set value of either, and refuses to answer a
    declaration that breaks the contract's rules.

    Attributes:
        provider: The Connection provider slug (:data:`PROVIDER_PATTERN`); equals the plugin id.
        display_name: What a person calls the provider (``"AWS"``).
        contract: The contract generation; a peer that says none reads as ``0``.
        ready: Whether the plugin's own settings are complete.
        not_ready_reason: The sentence when they are not.
        missing_fields: The plugin settings still needed, as prompts.
        requires_connection: A call to this provider acts on an account the request must name.
        account: How an account is named, or ``None`` when this provider takes no Connection.
        access_methods: The ways into an account, at most one per kind.
        host: Who this host is to the provider, or ``None``.
        permissions: What a Connection's permissions can say.
        nodes: Set exactly when the class is a ``NodeProvider``.
        deployments: Set exactly when the class is a ``DeploymentProvider``.
        storage: What the provider's storage can do, when it has a storage facet.
        operations: The ids of the operations whose routes are mounted.
    """

    provider: str
    display_name: str
    contract: int = CONTRACT_GENERATION
    ready: bool = False
    not_ready_reason: str = ""
    missing_fields: list[FormField] = field(default_factory=list)
    requires_connection: bool = False
    account: AccountSchema | None = None
    access_methods: list[AccessMethod] = field(default_factory=list)
    host: HostIdentity | None = None
    permissions: PermissionSchema = field(default_factory=PermissionSchema)
    nodes: NodeCapabilities | None = None
    deployments: DeploymentCapabilities | None = None
    storage: StorageCapabilities | None = None
    operations: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Read a provider's answer; one without ``contract`` reads as generation ``0``."""
        caps = super().from_dict(data)
        caps.contract = _int(_mapping(data).get("contract"), 0)
        return caps


# ── Connect an account ─────────────────────────────────────────────────────────


@dataclass
class TokenIdentity(Wire):
    """Who a Connection's identity tokens come from: what the grant must trust.

    Attributes:
        issuer: The https URL of the identity-token issuer, compared as an exact string.
        subject: The one subject minted for this Connection.
        audience: The tokens' ``aud``.
    """

    issuer: str
    subject: str
    audience: str


@dataclass
class GrantRequest(Wire):
    """What ``describe_grant`` is asked: the grant for one Connection, to create or to update.

    Attributes:
        connection_id: The Connection.
        kind: Its access method.
        account: Its account fields.
        access: Its access fields as stored, server-generated ones included.
        permissions: What the grant should allow.
        action: ``create``, or ``update`` to change the installed grant in place.
        installed_ref: ``GrantObservation.resource_ref`` of the installed grant, for an update.
        default_storage_root: The host's project root, when the caller may be offered it.
        identity: For a method that declares ``identity_token``: the issuer and subject the grant
            trusts; ``None`` otherwise.
    """

    connection_id: str
    kind: ConnectionKind
    account: dict[str, str]
    access: dict[str, str]
    permissions: ConnectionPermissions
    action: Literal["create", "update"] = "create"
    installed_ref: str = ""
    default_storage_root: str = ""
    identity: TokenIdentity | None = None


@dataclass
class GrantFile(Wire):
    """A file a person uses to create the grant by hand.

    Attributes:
        name: The file name (``"3lc-connection.json"``).
        content: Its text.
        media_type: Its media type.
    """

    name: str
    content: str
    media_type: str = "application/json"


@dataclass
class Grant(Wire):
    """What a person runs in their own account, and what it creates. Never applied by 3LC.

    Attributes:
        summary: What the grant is, in a sentence.
        action: ``create`` or ``update``; an update never answers a create link.
        link: An https link that opens the provider's console with everything filled in.
        link_label: What the link says (``"Open AWS CloudFormation"``).
        steps: What to do, in order, waiting included.
        creates: Per purpose, plain sentences for what is created.
        trusts: What the grant trusts, for display.
        files: For creating it by hand.
        command: A ready-to-paste command using ``files``.
        permissions: The request's permissions in canonical form: what is stored and later
            compared with an observation.
        access: The access fields to store on the Connection before the person follows the link.
        version: The grant template's version.
        console_url: Where the installed grant can be inspected.
        notes: Everything else: revoking, verifying.
    """

    summary: str
    action: Literal["create", "update"] = "create"
    link: str = ""
    link_label: str = ""
    steps: list[str] = field(default_factory=list)
    creates: dict[str, list[str]] = field(default_factory=dict)
    trusts: str = ""
    files: list[GrantFile] = field(default_factory=list)
    command: str = ""
    permissions: ConnectionPermissions = field(default_factory=ConnectionPermissions)
    access: dict[str, str] = field(default_factory=dict)
    version: str = ""
    console_url: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass
class GrantObservation(Wire):
    """The installed grant as read back from the account. Evidence, not a copy of what was asked.

    Attributes:
        permissions: What the installed grant allows.
        account: The account the grant was found in.
        resource_ref: The provider's opaque reference to it (a stack ARN, an ARM deployment id).
        status: ``complete``, ``in_progress`` or ``failed``; an unreadable one reads as ``failed``.
        version: The grant template's version.
    """

    permissions: ConnectionPermissions
    account: dict[str, str]
    resource_ref: str
    status: Literal["complete", "in_progress", "failed"]
    version: str = ""
    _unreadable: ClassVar[dict[str, str]] = {"status": "failed"}


@dataclass
class GrantUpdateRequest(Wire):
    """What ``prepare_grant_update`` is asked: the change from what is installed to what is pending.

    Attributes:
        installed: The grant as last observed.
        pending: The permissions the person asked for.
        revision: The revision of the installed permissions.
        pending_revision: The revision of the pending ones.
    """

    installed: GrantObservation
    pending: ConnectionPermissions
    revision: int
    pending_revision: int


@dataclass
class GrantUpdate(Wire):
    """Where a reviewed change to the grant stands. Prepared by 3LC, applied by the customer.

    Attributes:
        status: ``pending``, ``ready``, ``applied``, ``no_changes``, ``permission_required`` (an
            administrator must allow the Connection to prepare updates before one can be prepared;
            ``detail`` says what to do) or ``failed``; an unreadable one reads as ``failed``.
        detail: The provider's own sentence for the state.
        review_url: Where the customer reviews and applies the change when ``ready``; in another
            state, where the grant itself can be inspected, when the provider has such a page.
        revision: The revision of the installed permissions.
        pending_revision: The revision the change brings.
    """

    status: GrantUpdateStatus
    detail: str = ""
    review_url: str = ""
    revision: int = 0
    pending_revision: int = 0
    _unreadable: ClassVar[dict[str, str]] = {"status": "failed"}


@dataclass
class StorageRoot(Wire):
    """A storage location the host points a provider at: a hint for what to reach, never a boundary.

    Attributes:
        url: The location.
        access: ``read`` or ``read_write``.
        role: ``project_root``, a ``scan`` folder or a ``data`` location.
    """

    _refuses_unknown: ClassVar[bool] = True

    url: str
    access: Literal["read", "read_write"] = "read_write"
    role: Literal["project_root", "scan", "data"] = "project_root"


@dataclass
class VerifyRequest(Wire):
    """What ``verify_connection`` is asked.

    Attributes:
        storage_roots: Sample targets; ``[]`` samples none. Probe targets, not an authorization.
    """

    storage_roots: list[StorageRoot] = field(default_factory=list)


@dataclass
class ConnectionVerification(Wire):
    """What verifying the request's Connection found.

    Reaching the handler already means the binding resolved; a provider adds what it asked its
    own API. A step that fails raises; a sample that could not be confirmed is a ``warn`` check;
    a refused operation is an ``error`` check, which the host records as a failed verification.

    Attributes:
        identity: Who the Connection acts as, in the provider's words.
        account: The account the provider's API says the credential is in, keyed as the declared
            account fields, or as the ``paste_back`` fields that carry the account.
        account_label: What a person calls that account.
        checked: The verification steps that succeeded, in order.
        checks: Diagnostic samples.
        observation: The installed grant as read back, or ``None`` when there is none to read.
        facts: Labelled rows the Hub shows under the check.
    """

    identity: str
    account: dict[str, str]
    account_label: str = ""
    checked: list[str] = field(default_factory=lambda: ["resolve"])
    checks: list[PreflightCheck] = field(default_factory=list)
    observation: GrantObservation | None = None
    facts: dict[str, str] = field(default_factory=dict)


@dataclass
class StorageCandidate(Wire):
    """A storage location the rule editor can offer.

    Attributes:
        location: A rule location.
        label: What a person reads; ``""`` shows the location.
    """

    location: str
    label: str = ""


@dataclass
class StorageCandidates(Wire):
    """The answer of ``GET /infra/storage/candidates``: names, never contents.

    Attributes:
        items: At most 2000.
        truncated: Whether the account holds more.
    """

    items: list[StorageCandidate] = field(default_factory=list)
    truncated: bool = False


@dataclass
class NodeAccessRequest(Wire):
    """What ``connection_node_access`` is asked.

    Attributes:
        storage_roots: The host's storage roots when the request is made. A provider must not
            substitute its own configuration for them.
        storage_access: Setup only: the rules an administrator reviewed, for the setup to apply
            exactly. ``None`` applies the active setup unchanged.
        expected_revision: Setup only: the ``revision`` the review was based on. A provider
            applying ``storage_access`` raises ``Conflict`` when its active setup has moved on.
    """

    storage_roots: list[StorageRoot] = field(default_factory=list)
    storage_access: dict[str, Any] | None = None
    expected_revision: str = ""


# ── Nodes ──────────────────────────────────────────────────────────────────────


def _idle_ttl(value: Any) -> float:
    """An idle TTL in seconds: ``0`` and negatives kept (never auto-off).

    Only a finite number is read: a missing or unreadable value, ``nan`` and ``inf`` (``"inf"``
    included) are the 1800 s default — never mapped to "never".
    """
    parsed = _opt_float(value)
    return parsed if parsed is not None and math.isfinite(parsed) else 1800.0


def _node_kind(value: Any) -> NodeKind:
    """A request's node kind; unset is ``gpu``, anything else unknown is refused."""
    refuse_unknown("kind", _stripped(value).lower(), ("gpu", "cpu"))
    return "cpu" if _stripped(value).lower() == "cpu" else "gpu"


def _pricing(value: Any) -> Literal["", "on_demand", "spot"]:
    """A request's pricing; unset is ``""`` (the provider's choice), anything else unknown is refused."""
    refuse_unknown("pricing", _stripped(value).lower(), ("", "on_demand", "spot"))
    text = _stripped(value).lower()
    if text == "on_demand":
        return "on_demand"
    if text == "spot":
        return "spot"
    return ""


def _storage_access(value: Any) -> NodeStorageAccess:
    text = _stripped(value).lower()
    if text == "identity":
        return "identity"
    if text == "ambient":
        return "ambient"
    return "none"


def _roots(value: Any) -> list[StorageRoot]:
    return [StorageRoot.from_dict(v) for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


_BASE64_LINE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")


@dataclass
class AgentTls:
    """How a node's agent serves TLS, as the host decided before the node exists.

    Attributes:
        mode: ``agent`` or ``provider`` (:data:`AgentTlsMode`), as the provider's
            ``capabilities.nodes.agent_tls`` declares.
        certificate: ``agent`` only: the agent's certificate, DER in base64 on one line. The host pins
            exactly this certificate.
        key: ``agent`` only: the certificate's private key, PKCS #8 DER in base64 on one line. Scrubbed
            from error answers and never in a repr. It reaches the node only through the agent's
            environment, as the token does.
    """

    mode: AgentTlsMode
    certificate: str = ""
    key: str = field(default="", repr=False)

    @classmethod
    def from_dict(cls, data: Any) -> AgentTls:
        """Parse the request's ``agent_tls``.

        Raises:
            InvalidRequest: The mode is not one the contract defines, or an ``agent`` mode lacks a certificate
                or key in base64 on one line.
        """
        d = _mapping(data)
        mode = _stripped(d.get("mode"))
        if mode not in AGENT_TLS_MODES:
            msg = f"agent_tls.mode {mode[:20]!r} is not one the contract defines"
            raise InvalidRequest(msg, remedy="Use 'agent' or 'provider'.")
        tls = cls(mode=mode, certificate=_stripped(d.get("certificate")), key=_stripped(d.get("key")))
        if tls.mode == "agent":
            for name, value in (("certificate", tls.certificate), ("key", tls.key)):
                if not _BASE64_LINE.fullmatch(value):
                    msg = f"agent_tls.{name} is not base64 on one line"
                    raise InvalidRequest(msg, remedy="Send the agent's certificate and key as base64 DER.")
        else:
            tls.certificate, tls.key = "", ""
        return tls

    def to_dict(self) -> dict[str, Any]:
        """``mode`` always; ``certificate`` and ``key`` for the ``agent`` mode."""
        if self.mode != "agent":
            return {"mode": self.mode}
        return {"mode": self.mode, "certificate": self.certificate, "key": self.key}


@dataclass
class CreateNodeRequest:
    """What the host sends when it asks a provider to create a node.

    ``create_node`` is idempotent on ``node_id``: a repeat returns the resource the first call
    created. Every resource a provider creates for the node carries the tags ``3lc`` = ``node``,
    ``3lc-id`` = ``node_id``, ``3lc-owner`` = ``owner`` and ``3lc-host`` = ``host_id``.

    Attributes:
        node_id: The host's id for the node.
        node_type: One of ``capabilities.nodes.types``.
        token: The node agent's token; scrubbed from error answers.
        kind: ``gpu`` or ``cpu``.
        location: Where the node goes, an id from ``CatalogFacet.locations``; ``""`` is the
            Connection's default, else the plugin's.
        env: Environment for the node agent. A credential variable in it is dropped by the provider.
        agent_port: Where the node agent listens.
        ports: The browser-facing app ports the provider exposes besides ``agent_port``. Workers
            are loopback-only and never listed.
        idle_ttl_s: How long the node may sit idle before its agent turns it off; ``0`` or less
            means never. Only a finite number is read: anything else is the 1800 s default.
        owner: Who the node is for.
        host_id: The creating host's service id.
        pricing: ``on_demand``, ``spot``, or ``""`` to leave the choice to the provider.
        compute_spec: The pip requirement for the node agent's own distribution, as one
            requirement (``3lc-compute==1.3.0``), or ``""``.
        storage_roots: What the node's identity should at least reach. A hint, never a boundary.
        storage_id: Provider storage to attach (a network volume), or ``""``.
        options: The values chosen for the provider's ``capabilities.nodes.options``, by field
            key. The SDK has checked them against the declaration.
        agent_runtime: Install the sandboxed agent runtime on the selected hardware.
        agent_tls: How the node agent serves TLS, in the mode ``capabilities.nodes.agent_tls``
            declares. Required: the SDK refuses a create without it, or in another mode.
            :func:`~tlc_plugin_sdk.infrastructure.node_boot.node_environment` puts it in the agent's
            environment, beside the token.
    """

    node_id: str
    node_type: str
    token: str = field(repr=False)
    kind: NodeKind = "gpu"
    location: str = ""
    env: dict[str, str] = field(default_factory=dict, repr=False)
    agent_port: int = 8800
    ports: list[int] = field(default_factory=list)
    idle_ttl_s: float = 1800.0
    owner: str = ""
    host_id: str = ""
    pricing: Literal["", "on_demand", "spot"] = ""
    compute_spec: str = ""
    storage_roots: list[StorageRoot] = field(default_factory=list)
    storage_id: str = ""
    options: dict[str, str] = field(default_factory=dict)
    agent_tls: AgentTls | None = None
    agent_runtime: bool = False

    @classmethod
    def from_dict(cls, data: Any) -> CreateNodeRequest:
        """Parse from the JSON body the host sends; keys it does not know are ignored.

        Raises:
            InvalidRequest: ``kind``, ``pricing``, a storage root or ``agent_tls`` holds a value the contract
                does not define.
        """
        d = _mapping(data)
        tls = d.get("agent_tls")
        return cls(
            agent_runtime=d.get("agent_runtime") is True,
            node_id=_stripped(d.get("node_id")),
            node_type=_str(d.get("node_type")),
            token=_str(d.get("token")),
            kind=_node_kind(d.get("kind")),
            location=_stripped(d.get("location")),
            env=_str_dict(d.get("env")),
            agent_port=_int(d.get("agent_port"), 8800) or 8800,
            ports=_int_list(d.get("ports")),
            idle_ttl_s=_idle_ttl(d.get("idle_ttl_s")),
            owner=_str(d.get("owner")),
            host_id=_str(d.get("host_id")),
            pricing=_pricing(d.get("pricing")),
            compute_spec=_stripped(d.get("compute_spec")),
            storage_roots=_roots(d.get("storage_roots")),
            storage_id=_str(d.get("storage_id")),
            options=_str_dict(d.get("options")),
            agent_tls=AgentTls.from_dict(tls) if tls is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to the body the host sends; ``agent_tls`` when set."""
        d: dict[str, Any] = {
            "node_id": self.node_id,
            "node_type": self.node_type,
            "token": self.token,
            "kind": self.kind,
            "location": self.location,
            "env": dict(self.env),
            "agent_port": self.agent_port,
            "ports": list(self.ports),
            "idle_ttl_s": self.idle_ttl_s,
            "owner": self.owner,
            "host_id": self.host_id,
            "pricing": self.pricing,
            "compute_spec": self.compute_spec,
            "storage_roots": [root.to_dict() for root in self.storage_roots],
            "storage_id": self.storage_id,
            "options": dict(self.options),
        }
        if self.agent_runtime:
            d["agent_runtime"] = True
        if self.agent_tls is not None:
            d["agent_tls"] = self.agent_tls.to_dict()
        return d


@dataclass
class DetailRow(Wire):
    """One labelled row of a node's details, in the provider's words (an image, a billed extra, an address).

    Rows are shown as plain text and nothing above the plugin reads them. A node has at most
    :data:`MAX_DETAIL_ROWS`; a label is 1 to :data:`MAX_ROW_LABEL` characters and a value at most
    :data:`MAX_ROW_VALUE`, all printable, on one line. Rows over a bound are left out of the answer as
    a list, never cut (:func:`detail_row_problems`).

    Attributes:
        label: What the row is.
        value: What it says.
    """

    label: str
    value: str = ""


@dataclass
class NodeSize(Wire):
    """What a node is made of: the typed fields of the catalog :class:`Offer` it was created from.

    Every field may be unknown, for a machine the provider cannot describe before its agent reports.

    Attributes:
        gpu_name: The GPU model; ``""`` when unknown or when there is none.
        gpu_count: How many GPUs; ``0`` is a node without one, ``None`` unknown.
        gpu_memory_gb: Memory per GPU, or ``None``.
        vcpus: Virtual CPUs, or ``None``.
        memory_gb: Memory, or ``None``.
    """

    gpu_name: str = ""
    gpu_count: int | None = None
    gpu_memory_gb: float | None = None
    vcpus: int | None = None
    memory_gb: float | None = None

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Read a size; a count that is not a whole number reads as unknown."""
        size = super().from_dict(data)
        size.gpu_count = _whole(_mapping(data).get("gpu_count"))
        size.vcpus = _whole(_mapping(data).get("vcpus"))
        return size

    @classmethod
    def from_offer(cls, offer: Offer) -> NodeSize:
        """The size of a node created from ``offer``.

        Args:
            offer: The catalog offer the node type was chosen from.

        Returns:
            The offer's size fields.
        """
        return cls(
            gpu_name=offer.gpu_name,
            gpu_count=offer.gpu_count,
            gpu_memory_gb=offer.gpu_memory_gb,
            vcpus=offer.vcpus,
            memory_gb=offer.memory_gb,
        )


def _whole(value: Any) -> int | None:
    """A count: an integer, or a number without a fraction; anything else is unknown."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, float) and value.is_integer() else None


def _currency(value: Any) -> str:
    return _stripped(value) or "USD"


def _answer_pricing(value: Any) -> Literal["", "on_demand", "spot"]:
    """An answer's pricing; anything the contract does not define reads as unknown."""
    text = _stripped(value).lower()
    if text == "on_demand":
        return "on_demand"
    return "spot" if text == "spot" else ""


def _size(value: Any) -> NodeSize | None:
    return NodeSize.from_dict(value) if isinstance(value, Mapping) else None


def _rows(value: Any) -> list[DetailRow]:
    return [DetailRow.from_dict(v) for v in value if isinstance(v, Mapping)] if isinstance(value, (list, tuple)) else []


@dataclass
class CreateNodeResponse:
    """What a provider returns after creating a node.

    Attributes:
        provider_id: The provider's id for the node, used for every later call.
        agent_url: The one address the host needs: it talks to the node agent there and reaches
            the node's workers through the agent's proxy.
        token: The agent token in force, when the provider changed it.
        pricing: How the node is paid for: ``on_demand``, ``spot``, or ``""`` when the provider
            does not say.
        detail: A sentence about the create.
        hourly_rate: The provider's price per hour for the node's compute, in ``currency``, or
            ``None`` when it has none. Never an estimate; what is billed on top is a row.
        currency: The ISO 4217 code of ``hourly_rate`` (:data:`CURRENCY_PATTERN`), written with it.
        location: Where the node lives, in the provider's words: one printable line of at most
            :data:`MAX_ROW_VALUE` characters.
        location_id: The ``Location.id`` the node went to: the one the request named, or the
            default the provider chose; ``""`` for a provider without locations. Bounded as
            ``location``.
        identity: The node identity attached, for display.
        storage_access: How the node reaches the request's storage roots.
        size: What the node is made of, or ``None`` when the provider cannot say.
        rows: The provider's own words about the node, shown as labelled rows.

    A fact or a row list that breaks its bounds (:func:`node_facts_problems`) is left out of the
    answer whole and logged: the node is created either way.
    """

    provider_id: str
    agent_url: str = ""
    token: str = field(default="", repr=False)
    pricing: Literal["", "on_demand", "spot"] = ""
    detail: str = ""
    hourly_rate: float | None = None
    location: str = ""
    identity: str = ""
    storage_access: NodeStorageAccess = "none"
    currency: str = "USD"
    location_id: str = ""
    size: NodeSize | None = None
    rows: list[DetailRow] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Any) -> CreateNodeResponse:
        """Parse a provider's answer (for the host)."""
        d = _mapping(data)
        return cls(
            provider_id=_str(d.get("provider_id")),
            agent_url=_str(d.get("agent_url")),
            token=_str(d.get("token")),
            pricing=_answer_pricing(d.get("pricing")),
            detail=_str(d.get("detail")),
            hourly_rate=_opt_float(d.get("hourly_rate")),
            location=_str(d.get("location")),
            identity=_str(d.get("identity")),
            storage_access=_storage_access(d.get("storage_access")),
            currency=_currency(d.get("currency")),
            location_id=_str(d.get("location_id")),
            size=_size(d.get("size")),
            rows=_rows(d.get("rows")),
        )

    def to_dict(self) -> dict[str, Any]:
        """``provider_id`` and ``storage_access`` always; every other key only when set."""
        d: dict[str, Any] = {"provider_id": self.provider_id, "storage_access": self.storage_access}
        if self.agent_url:
            d["agent_url"] = self.agent_url
        if self.token:
            d["token"] = self.token
        if self.pricing:
            d["pricing"] = self.pricing
        if self.detail:
            d["detail"] = self.detail
        if self.hourly_rate is not None:
            d["hourly_rate"] = float(self.hourly_rate)
            d["currency"] = self.currency
        if self.location:
            d["location"] = self.location
        if self.location_id:
            d["location_id"] = self.location_id
        if self.identity:
            d["identity"] = self.identity
        if self.size is not None:
            d["size"] = self.size.to_dict()
        if self.rows:
            d["rows"] = [row.to_dict() for row in self.rows]
        return d


#: The states a provider can report for a node it manages. ``pending`` is a node the provider is
#: still starting; ``exited`` one that stopped on its own (the host reads it during boot).
NodeProviderState = Literal["pending", "running", "exited", "terminated", "gone", "unknown"]
_NODE_STATES: frozenset[str] = frozenset(("pending", "running", "exited", "terminated", "gone", "unknown"))


def _node_state(value: Any) -> NodeProviderState:
    text = _str(value).strip().lower()
    if text == "pending":
        return "pending"
    if text == "running":
        return "running"
    if text == "exited":
        return "exited"
    if text == "terminated":
        return "terminated"
    if text == "gone":
        return "gone"
    return "unknown"


@dataclass
class NodeStateResponse:
    """What a provider returns for a node-state query.

    The ``bootstrap_*`` trio is diagnostics a provider adds on ``GET /infra/nodes/{id}?diagnostics=true``
    (:meth:`~tlc_plugin_sdk.infrastructure.InfrastructurePlugin.node_diagnostics`): the startup
    milestones seen so far, the current one in a sentence, and whether startup failed —
    ``None`` when the provider cannot tell (a console it could not read).

    ``restartable`` says, for a node that reads ``exited``, whether it will come back as a node: ``True`` where
    something starts what is left of it again and that brings its agent back (a platform that restarts a
    stopped container by itself), ``False`` where nothing will. No host starts an exited node, so one that
    could be started but that nothing starts is ``False``. A host deletes an ``exited`` node it
    cannot reach at once only on ``False``; ``None``, a provider that does not say, is kept as a node that
    may come back.

    A node's state may also say what the provider has learned about the node since it was created:
    ``pricing``, ``hourly_rate`` with its ``currency``, ``location``, ``location_id``, ``size`` and
    ``rows``, each as in :class:`CreateNodeResponse`. A fact left unset says nothing and the host
    keeps what it has; one that is set replaces it. ``rows`` replaces the whole list, and ``None``
    keeps it.
    """

    state: NodeProviderState
    detail: str = ""
    restartable: bool | None = None
    bootstrap_history: list[str] = field(default_factory=list)
    bootstrap_detail: str = ""
    bootstrap_failed: bool | None = None
    bootstrap_stage: str = ""
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    pricing: Literal["", "on_demand", "spot"] = ""
    hourly_rate: float | None = None
    currency: str = "USD"
    location: str = ""
    location_id: str = ""
    size: NodeSize | None = None
    rows: list[DetailRow] | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> NodeStateResponse:
        """Parse a provider's answer; an unknown state reads as ``unknown``."""
        return cls(
            state=_node_state(data.get("state")),
            detail=_str(data.get("detail")),
            restartable=_opt_bool(data.get("restartable")),
            bootstrap_history=_str_list(data.get("bootstrap_history")),
            bootstrap_detail=_str(data.get("bootstrap_detail")),
            bootstrap_failed=_opt_bool(data.get("bootstrap_failed")),
            bootstrap_stage=_str(data.get("bootstrap_stage")),
            diagnostics=_dict_list(data.get("diagnostics")),
            pricing=_answer_pricing(data.get("pricing")),
            hourly_rate=_opt_float(data.get("hourly_rate")),
            currency=_currency(data.get("currency")),
            location=_str(data.get("location")),
            location_id=_str(data.get("location_id")),
            size=_size(data.get("size")),
            rows=_rows(data["rows"]) if isinstance(data.get("rows"), (list, tuple)) else None,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to the JSON body the host expects; every key but ``state`` only when set."""
        d: dict[str, Any] = {"state": self.state}
        if self.detail:
            d["detail"] = self.detail
        if self.bootstrap_history:
            d["bootstrap_history"] = list(self.bootstrap_history)
        if self.bootstrap_detail:
            d["bootstrap_detail"] = self.bootstrap_detail
        if self.bootstrap_stage:
            d["bootstrap_stage"] = self.bootstrap_stage
        if self.diagnostics:
            d["diagnostics"] = [dict(item) for item in self.diagnostics]
        if self.bootstrap_failed is not None:
            d["bootstrap_failed"] = self.bootstrap_failed
        if self.restartable is not None:
            d["restartable"] = self.restartable
        if self.pricing:
            d["pricing"] = self.pricing
        if self.hourly_rate is not None:
            d["hourly_rate"] = float(self.hourly_rate)
            d["currency"] = self.currency
        if self.location:
            d["location"] = self.location
        if self.location_id:
            d["location_id"] = self.location_id
        if self.size is not None:
            d["size"] = self.size.to_dict()
        if self.rows is not None:
            d["rows"] = [row.to_dict() for row in self.rows]
        return d


def _printable(text: str) -> bool:
    """Whether ``text`` is plain text on one line: no line break, tab, control or formatting character."""
    return text.isprintable()


def detail_row_problems(rows: list[DetailRow]) -> list[str]:
    """What is wrong with a node's detail rows, one sentence each; ``[]`` when they keep the bounds.

    Args:
        rows: The rows of a create or state answer.

    Returns:
        The problems: more than :data:`MAX_DETAIL_ROWS` rows, a blank label, a label over
        :data:`MAX_ROW_LABEL` or a value over :data:`MAX_ROW_VALUE` characters, or text that is
        not printable on one line.
    """
    problems: list[str] = []
    if len(rows) > MAX_DETAIL_ROWS:
        problems.append(f"{len(rows)} rows is over the {MAX_DETAIL_ROWS} a node may have")
    for index, row in enumerate(rows[:MAX_DETAIL_ROWS]):
        where = f"rows[{index}]"
        if not row.label.strip():
            problems.append(f"{where} has no label")
        if len(row.label) > MAX_ROW_LABEL:
            problems.append(f"{where}: the label is over {MAX_ROW_LABEL} characters")
        if len(row.value) > MAX_ROW_VALUE:
            problems.append(f"{where}: the value is over {MAX_ROW_VALUE} characters")
        if not (_printable(row.label) and _printable(row.value)):
            problems.append(f"{where} is not plain text on one line")
    return problems


def _amount_problem(name: str, value: float | None) -> list[str]:
    if value is None:
        return []
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return [] if number and math.isfinite(value) and value >= 0 else [f"{name} is not a finite number of zero or more"]


def _count_problem(name: str, value: int | None) -> list[str]:
    if value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0):
        return []
    return [f"{name} is not a whole number of zero or more"]


def _text_problem(name: str, value: str) -> list[str]:
    if len(value) > MAX_ROW_VALUE:
        return [f"{name} is over {MAX_ROW_VALUE} characters"]
    return [] if _printable(value) else [f"{name} is not plain text on one line"]


def _node_fact_problems(answer: CreateNodeResponse | NodeStateResponse) -> dict[str, list[str]]:
    """The problems of a node answer by the field they are in; a field without one is left out."""
    rate = _amount_problem("hourly_rate", answer.hourly_rate)
    if answer.hourly_rate is not None and not re.fullmatch(CURRENCY_PATTERN, answer.currency):
        rate.append(f"currency {answer.currency[:8]!r} does not match {CURRENCY_PATTERN}")
    size = answer.size
    parts = {
        "pricing": [] if answer.pricing in ("", "on_demand", "spot") else ["pricing is not on_demand or spot"],
        "hourly_rate": rate,
        "location": _text_problem("location", answer.location),
        "location_id": _text_problem("location_id", answer.location_id),
        "size": []
        if size is None
        else [
            *_text_problem("size.gpu_name", size.gpu_name),
            *_count_problem("size.gpu_count", size.gpu_count),
            *_amount_problem("size.gpu_memory_gb", size.gpu_memory_gb),
            *_count_problem("size.vcpus", size.vcpus),
            *_amount_problem("size.memory_gb", size.memory_gb),
        ],
        "rows": detail_row_problems(answer.rows or []),
    }
    return {name: problems for name, problems in parts.items() if problems}


def node_facts_problems(answer: CreateNodeResponse | NodeStateResponse) -> list[str]:
    """What is wrong with the facts and rows of a node answer, one sentence each; ``[]`` when valid.

    Args:
        answer: What ``create_node``, ``node_state`` or ``node_diagnostics`` returned.

    Returns:
        The problems: a ``pricing`` that is not ``on_demand`` or ``spot``; an ``hourly_rate`` or a
        size amount that is negative or not finite; a size count that is not a whole number of
        zero or more; an ``hourly_rate`` whose ``currency`` does not match
        :data:`CURRENCY_PATTERN`; a ``location``, ``location_id`` or ``size.gpu_name`` over
        :data:`MAX_ROW_VALUE` characters or not printable on one line; rows that break their
        bounds (:func:`detail_row_problems`).
    """
    return [problem for problems in _node_fact_problems(answer).values() for problem in problems]


def without_bad_node_facts(
    answer: CreateNodeResponse | NodeStateResponse,
) -> tuple[CreateNodeResponse | NodeStateResponse, list[str]]:
    """A node answer without the facts that break their bounds, and what was wrong with them.

    Nothing is cut to fit: a fact with a problem reads as unknown (``size`` whole, ``hourly_rate``
    with its ``currency``), and rows with a problem are left out as a list, which in a state
    answer means the host keeps the rows it has. What a host needs to run the node (its id, its
    address, its state) is never touched.

    This is the rule a host applies to an answer before it stores it, and the one the SDK's
    routes apply before they send it. A provider checks its own answers with
    :func:`node_facts_problems`.

    Args:
        answer: What the provider returned.

    Returns:
        The answer to send or store, which is ``answer`` itself when nothing is wrong, and the problems
        (:func:`node_facts_problems`).
    """
    parts = _node_fact_problems(answer)
    if not parts:
        return answer, []
    unknown: dict[str, Any] = {
        "pricing": "",
        "hourly_rate": None,
        "location": "",
        "location_id": "",
        "size": None,
        "rows": [] if isinstance(answer, CreateNodeResponse) else None,
    }
    cleaned = replace(answer, **{name: unknown[name] for name in parts})
    return cleaned, [problem for problems in parts.values() for problem in problems]


def node_option_problems(declared: list[FormField], options: Any) -> list[str]:
    """What is wrong with a request's ``options``, one sentence each; ``[]`` when they can be used.

    Args:
        declared: The provider's ``capabilities.nodes.options``.
        options: The request's ``options`` as parsed from JSON; ``None`` is none.

    Returns:
        The problems: ``options`` is not an object; a key the provider does not declare; a value
        that is not a string, is longer than its field's ``max_length``, is not printable on one
        line, is not one of a select's choices or does not match its field's ``pattern``; a
        required field without a value. An empty value is an option left unset.
    """
    if options is None:
        options = {}
    if not isinstance(options, Mapping):
        return ["options must be an object"]
    fields = {f.key: f for f in declared}
    problems: list[str] = []
    for key, value in options.items():
        name = repr(str(key)[:40])
        declared_field = fields.get(key) if isinstance(key, str) else None
        if declared_field is None:
            problems.append(f"{name} is not an option of this provider")
        elif not isinstance(value, str):
            problems.append(f"{name} must be a string")
        elif not value:
            continue
        elif len(value) > declared_field.max_length:
            problems.append(f"{name} is longer than {declared_field.max_length} characters")
        elif not _printable(value):
            problems.append(f"{name} is not plain text on one line")
        elif declared_field.kind == "select" and value not in {choice.id for choice in declared_field.choices}:
            problems.append(f"{name} is not one of its choices")
        elif declared_field.pattern and not re.fullmatch(declared_field.pattern, value):
            problems.append(f"{name} does not match {declared_field.pattern[:80]}")
    problems += [f"{f.key!r} is required" for f in declared if f.required and not options.get(f.key)]
    return problems


def _check_level(value: Any) -> CheckLevel:
    """A check's level; unset is ``ok``, and one the contract does not define reads as ``blocked``."""
    text = _stripped(value).lower()
    if not text or text == "ok":
        return "ok"
    return "warning" if text == "warning" else "blocked"


@dataclass
class PreflightCheck:
    """One thing a provider checked.

    Attributes:
        name: What was checked.
        level: ``ok``; ``warning`` for something a person should know that stops nothing; or
            ``blocked`` for something that stops the start until a person acts.
        detail: What was found, in a sentence.
        remedy: What to do about it, in a sentence. Set on every ``blocked`` check.
    """

    name: str
    level: CheckLevel = "ok"
    detail: str = ""
    remedy: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> PreflightCheck:
        """Parse one check; a level the contract does not define reads as ``blocked``."""
        d = _mapping(data)
        return cls(
            name=_str(d.get("name")),
            level=_check_level(d.get("level")),
            detail=_str(d.get("detail")),
            remedy=_str(d.get("remedy")),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON; ``remedy`` only when set."""
        d: dict[str, Any] = {"name": self.name, "level": self.level, "detail": self.detail}
        if self.remedy:
            d["remedy"] = self.remedy
        return d


@dataclass
class PreflightResponse:
    """What a provider's checks found.

    Attributes:
        ok: Whether nothing is in the way: false exactly when a check is ``blocked``.
        checks: The checks.
        summary: The outcome in a sentence.
    """

    ok: bool
    checks: list[PreflightCheck] = field(default_factory=list)
    summary: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PreflightResponse:
        """Parse a provider's answer."""
        checks = data.get("checks")
        return cls(
            ok=_bool(data.get("ok")),
            checks=[PreflightCheck.from_dict(c) for c in checks] if isinstance(checks, (list, tuple)) else [],
            summary=_str(data.get("summary")),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to the JSON body the host passes through."""
        return {"ok": self.ok, "checks": [c.to_dict() for c in self.checks], "summary": self.summary}


@dataclass
class ConnectionNodeAccess:
    """Provider-owned node-access setup, rendered generically by the Hub.

    ``ready`` confirms configuration only, not live storage access. ``action_label`` is empty
    when no setup action is available. GET inspects; POST explicitly applies the displayed setup.

    A provider whose node access an administrator may widen beyond the project location answers
    ``storage_access`` (the active rules, in the Connection ``storage_access`` shape) and its
    ``revision``. ``None`` means the provider offers no such choice; the Hub then shows no editor.
    """

    supported: bool = False
    ready: bool = False
    title: str = "Node storage access"
    detail: str = ""
    action_label: str = ""
    checks: list[PreflightCheck] = field(default_factory=list)
    storage_access: dict[str, Any] | None = None
    revision: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ConnectionNodeAccess:
        """Parse a provider's answer."""
        checks = data.get("checks")
        return cls(
            supported=_bool(data.get("supported")),
            ready=_bool(data.get("ready")),
            title=_str(data.get("title")) or "Node storage access",
            detail=_str(data.get("detail")),
            action_label=_str(data.get("action_label")),
            checks=[PreflightCheck.from_dict(c) for c in checks] if isinstance(checks, list) else [],
            storage_access=dict(data["storage_access"]) if isinstance(data.get("storage_access"), Mapping) else None,
            revision=_str(data.get("revision")),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the generic setup result; ``storage_access`` and ``revision`` only when offered."""
        out: dict[str, Any] = {
            "supported": self.supported,
            "ready": self.ready,
            "title": self.title,
            "detail": self.detail,
            "action_label": self.action_label,
            "checks": [c.to_dict() for c in self.checks],
        }
        if self.storage_access is not None:
            out["storage_access"] = self.storage_access
            out["revision"] = self.revision
        return out


@dataclass
class NodeCheckRequest(Wire):
    """What ``check_node`` is asked: whether a node of this shape could start now.

    Like :class:`CreateNodeRequest`, it refuses a ``kind`` or ``pricing`` the contract does not
    define, whatever its case.

    Attributes:
        node_type: The node type to check, or ``""`` for the provider's default.
        pricing: ``on_demand``, ``spot`` or ``""``.
        location: A location to check stock in, or ``""``.
        storage_roots: The host's storage roots, for a check of what the node would reach.
        kind: ``gpu``, ``cpu``, or ``""`` when none is chosen.
        storage_id: Provider storage the node would attach, or ``""``.
        options: The values chosen for the provider's ``capabilities.nodes.options``, by field
            key. The SDK has checked them against the declaration.
    """

    node_type: str = ""
    pricing: Literal["", "on_demand", "spot"] = ""
    location: str = ""
    storage_roots: list[StorageRoot] = field(default_factory=list)
    kind: Literal["", "gpu", "cpu"] = ""
    storage_id: str = ""
    options: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Read the body the host sends.

        Raises:
            InvalidRequest: ``kind`` or ``pricing`` holds a value the contract does not define.
        """
        d = _mapping(data)
        kind = _stripped(d.get("kind")).lower()
        refuse_unknown("kind", kind, ("gpu", "cpu"))
        return super().from_dict({**d, "kind": kind, "pricing": _pricing(d.get("pricing"))})


# ── Catalog ────────────────────────────────────────────────────────────────────


@dataclass
class Offer(Wire):
    """One node type or deployment size on offer.

    Attributes:
        id: The node type or deployment size to send back.
        label: What a person reads; ``""`` shows the id.
        description: A sentence about it.
        vcpus: Virtual CPUs.
        memory_gb: Memory.
        gpu_name: The GPU model, or ``""``.
        gpu_count: How many.
        gpu_memory_gb: Memory per GPU.
        hourly: The on-demand price, in ``currency``.
        hourly_spot: The spot price, in ``currency``.
        currency: The ISO 4217 code of both prices.
        available: Whether it can be started now; ``None`` when the provider cannot tell.
        unavailable_reason: Why not (quota, not offered here).
        capacity: The provider's words for stock, ``""`` when unknown.
        recommended: Whether the provider suggests it.
        cells: The offer's values for the catalog's extra ``columns``, by column key: a string
            for a ``string`` column, a number for a ``float`` one. A column left out shows blank.
    """

    id: str
    label: str = ""
    description: str = ""
    vcpus: int | None = None
    memory_gb: float | None = None
    gpu_name: str = ""
    gpu_count: int = 0
    gpu_memory_gb: float | None = None
    hourly: float | None = None
    hourly_spot: float | None = None
    currency: str = "USD"
    available: bool | None = None
    unavailable_reason: str = ""
    capacity: str = ""
    recommended: bool = False
    cells: dict[str, str | float] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Read an offer; ``cells`` keeps only strings and finite numbers."""
        offer = super().from_dict(data)
        raw = _mapping(data).get("cells")
        offer.cells = (
            {
                str(key): value
                for key, value in raw.items()
                if isinstance(value, str)
                or (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value))
            }
            if isinstance(raw, Mapping)
            else {}
        )
        return offer


@dataclass
class CatalogColumn(Wire):
    """A column of the provider's own beside the typed ones every offer has.

    Attributes:
        key: The key offers fill in ``cells`` (:data:`FIELD_KEY_PATTERN`), unique in the catalog.
        label: The column's heading, 1 to :data:`MAX_ROW_LABEL` printable characters.
        type: ``string`` (text, searched; a cell is at most :data:`MAX_ROW_VALUE` printable
            characters) or ``float`` (a number, sorted as one). See :data:`ColumnType`.
    """

    key: str
    label: str
    type: ColumnType = "string"


@dataclass
class CatalogRequest(Wire):
    """What ``catalog`` is asked.

    Attributes:
        purpose: ``gpu_node``, ``cpu_node`` or ``deployment``.
        location: Where to price; ``""`` prices in the Connection's default location.
    """

    purpose: CatalogPurpose
    location: str = ""


@dataclass
class Catalog(Wire):
    """The answer of ``POST /infra/catalog``.

    Attributes:
        offers: At most 500.
        location: Where the offers were priced.
        error: Why the list is short: a failed lookup is an empty list with the reason.
        columns: The provider's own columns, at most :data:`MAX_CATALOG_COLUMNS`, which the
            offers fill in ``cells``.
    """

    offers: list[Offer] = field(default_factory=list)
    location: str = ""
    error: str = ""
    columns: list[CatalogColumn] = field(default_factory=list)


def _cell_problem(column: CatalogColumn, value: str | float) -> str:
    if column.type == "float":
        number = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        return "" if number else "is not a finite number"
    if not isinstance(value, str):
        return "is not a string"
    if len(value) > MAX_ROW_VALUE:
        return f"is over {MAX_ROW_VALUE} characters"
    return "" if _printable(value) else "is not plain text on one line"


def _column_problems(catalog: Catalog) -> list[str]:
    problems: list[str] = []
    if len(catalog.columns) > MAX_CATALOG_COLUMNS:
        problems.append(f"{len(catalog.columns)} columns is over the {MAX_CATALOG_COLUMNS} a catalog may have")
    columns: dict[str, CatalogColumn] = {}
    for column in catalog.columns:
        where = f"column {column.key[:40]!r}"
        if not re.fullmatch(FIELD_KEY_PATTERN, column.key):
            problems.append(f"{where}: the key does not match {FIELD_KEY_PATTERN}")
        if column.key in columns:
            problems.append(f"{where} is listed twice")
        columns[column.key] = column
        if not column.label.strip() or len(column.label) > MAX_ROW_LABEL or not _printable(column.label):
            problems.append(f"{where}: the label is not 1 to {MAX_ROW_LABEL} printable characters")
        if column.type not in ("string", "float"):
            problems.append(f"{where}: the type is not string or float")
    for offer in catalog.offers:
        for key, value in offer.cells.items():
            declared = columns.get(key)
            problem = "has no column" if declared is None else _cell_problem(declared, value)
            if problem:
                problems.append(f"offer {offer.id[:40]!r}: cell {key[:40]!r} {problem}")
    return problems


def _price_problems(offer: Offer) -> list[str]:
    priced = offer.hourly is not None or offer.hourly_spot is not None
    if not priced or re.fullmatch(CURRENCY_PATTERN, offer.currency):
        return []
    return [f"offer {offer.id[:40]!r}: currency {offer.currency[:8]!r} does not match {CURRENCY_PATTERN}"]


def catalog_problems(catalog: Catalog) -> list[str]:
    """What is wrong with a catalog's prices and extra columns, one sentence each; ``[]`` when valid.

    Args:
        catalog: What ``catalog`` returned.

    Returns:
        The problems: more than :data:`MAX_CATALOG_COLUMNS` columns; a column key that does not
        match :data:`FIELD_KEY_PATTERN` or is listed twice; a label that is blank, over
        :data:`MAX_ROW_LABEL` characters or not printable; a type that is not ``string`` or
        ``float``; a cell under a key no column declares, or of the wrong type for its column, or a
        ``string`` column's cell over :data:`MAX_ROW_VALUE` characters or not printable; a priced
        offer whose ``currency`` does not match :data:`CURRENCY_PATTERN`.
    """
    return [*_column_problems(catalog), *(problem for offer in catalog.offers for problem in _price_problems(offer))]


def _without_bad_catalog_parts(catalog: Catalog) -> tuple[Catalog, list[str]]:
    """A catalog without the parts that break their bounds, and what was wrong with them.

    Nothing is cut to fit. A problem with a column or a cell leaves out the provider's own
    columns altogether, with every offer's cells; an offer priced in something that is not a
    currency loses its prices, and its currency reads as the default. The offers themselves stay.

    Args:
        catalog: What the provider returned.

    Returns:
        The catalog to send, which is ``catalog`` itself when nothing is wrong, and the problems
        (:func:`catalog_problems`).
    """
    problems = catalog_problems(catalog)
    if not problems:
        return catalog, []
    no_columns = bool(_column_problems(catalog))
    offers = []
    for offer in catalog.offers:
        unpriced = bool(_price_problems(offer))
        offers.append(
            replace(
                offer,
                cells={} if no_columns else offer.cells,
                hourly=None if unpriced else offer.hourly,
                hourly_spot=None if unpriced else offer.hourly_spot,
                currency="USD" if unpriced else offer.currency,
            )
        )
    return replace(catalog, offers=offers, columns=[] if no_columns else catalog.columns), problems


@dataclass
class Location(Wire):
    """A place a node or a deployment can go.

    Attributes:
        id: The value sent back as ``location``.
        label: What a person reads; ``""`` shows the id.
        available: Whether the node type asked about can start there; ``None`` when the
            provider cannot tell.
        capacity: The provider's words for stock there, ``""`` when unknown.
    """

    id: str
    label: str = ""
    available: bool | None = None
    capacity: str = ""


@dataclass
class Locations(Wire):
    """The answer of ``GET /infra/catalog/locations``.

    Attributes:
        locations: The places, in the order to offer them.
        node_type: The node type stock was checked for, or ``""``.
        default: The location a request that names none goes to, or ``""`` when the provider
            chooses per request.
        error: Why the list is short.
    """

    locations: list[Location] = field(default_factory=list)
    node_type: str = ""
    default: str = ""
    error: str = ""


# ── Deployments ────────────────────────────────────────────────────────────────


@dataclass
class PlacementChoice(Wire):
    """One value of a placement field.

    Attributes:
        id: The value sent back.
        label: What a person reads; ``""`` shows the id.
    """

    id: str
    label: str = ""


@dataclass
class PlacementField(Wire):
    """One thing a person chooses about where a deployment goes.

    Attributes:
        key: The key sent back in ``placement``.
        label: What a person reads (``"Region"``, ``"Virtual network"``).
        choices: The values valid for what is selected so far.
        default: The value a new form starts with.
        required: Whether a launch needs it.
    """

    key: str
    label: str
    choices: list[PlacementChoice] = field(default_factory=list)
    default: str = ""
    required: bool = True


@dataclass
class CostNote(Wire):
    """One line of what a deployment costs.

    Attributes:
        label: What is paid for.
        description: A sentence about it.
        hourly: The hourly price, or ``None`` when unknown.
        currency: The price's currency.
        reused: Whether an existing shared resource would be used; ``None`` when not applicable.
    """

    label: str
    description: str = ""
    hourly: float | None = None
    currency: str = "USD"
    reused: bool | None = None


@dataclass
class DeploymentOptionsRequest(Wire):
    """What ``deployment_options`` is asked.

    Attributes:
        selected: The placement chosen so far, by field key.
    """

    selected: dict[str, str] = field(default_factory=dict)


@dataclass
class DeploymentOptions(Wire):
    """Where a deployment can go under the request's Connection, given what is selected so far.

    Attributes:
        placement: The fields, in the order they are chosen.
        costs: What a deployment there costs.
        warnings: Sentences a person should read before launching.
        blockers: Sentences for why a launch there cannot work.
    """

    placement: list[PlacementField] = field(default_factory=list)
    costs: list[CostNote] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)


@dataclass
class DeploymentStorage(Wire):
    """Where a deployment keeps and finds its data.

    Attributes:
        root: The project root; ``""`` keeps projects on the machine's disk.
        scan: Read-only folders to index.
        data: Read-only dataset locations.
        create_root: Create the root's container when it does not exist.
        central: The Config Service holds ``root`` and ``scan`` as the deployment's own settings. The
            machine's environment names neither, so its services follow those settings and a later
            change to them. The provider still grants reach to both, and the Object Service's bound still
            admits both. With a root in an object store the bound leaves out the core's default local
            root, so a project written before the services have read their root fails instead of staying
            on the machine's disk. A deployment that sets ``central`` carries a Config Service bootstrap.
    """

    root: str = ""
    scan: list[str] = field(default_factory=list)
    data: list[str] = field(default_factory=list)
    create_root: bool = False
    central: bool = False


@dataclass
class DnsZone(Wire):
    """A launcher's DNS zone.

    Attributes:
        id: The zone's id, opaque to the host and to every provider but the DNS plugin.
        name: The zone's name (``"deploy.example.com"``).
    """

    id: str
    name: str


@dataclass
class DeploymentHostnames(Wire):
    """The names a launcher allocated for a deployment in its zone. The provider derives no name.

    Attributes:
        hostname: The deployment's own name; ``""`` in the shared shape.
        object_service: The Object Service's fully qualified name.
        compute_service: The Compute Service's fully qualified name.
        namespace: The shared shape's parent name; ``""`` otherwise.
    """

    hostname: str
    object_service: str
    compute_service: str
    namespace: str = ""


@dataclass
class DeploymentBootstrap(Wire):
    """How the machine becomes its deployment record at the Config Service.

    Attributes:
        record_id: The deployment record the machine becomes; ``""`` when the launcher has no
            Config Service, and then ``token`` is ``""`` too and the machine redeems nothing.
        config_service_url: Where it redeems its token.
        token: The single-use bootstrap token; scrubbed from error answers and never in a repr.
        launcher_service_id: The launcher's service id.
    """

    record_id: str
    config_service_url: str
    token: str = field(default="", repr=False)
    launcher_service_id: str = ""


@dataclass
class DeploymentCheckRequest(Wire):
    """What ``check_deployment`` is asked before a launch.

    Attributes:
        label: The DNS label the launcher derived from the deployment's name.
        size: The size asked for, or ``""`` for the default.
        placement: The placement chosen, by field key.
        storage: Where the deployment would keep and find its data.
        zone: The launcher's zone, or ``None`` when it names deployments by address.
    """

    label: str
    size: str = ""
    placement: dict[str, str] = field(default_factory=dict)
    storage: DeploymentStorage = field(default_factory=DeploymentStorage)
    zone: DnsZone | None = None


@dataclass
class DeploymentCheck(Wire):
    """Whether a deployment of this shape can be launched.

    Attributes:
        ok: Whether it can.
        reason: The sentence when it cannot.
        ingress_key: Opaque to the launcher: the same key means the same shared ingress, ``""``
            means the deployment gets its own address.
        checks: What was checked.
    """

    ok: bool
    reason: str = ""
    ingress_key: str = ""
    checks: list[PreflightCheck] = field(default_factory=list)


@dataclass
class DeploymentPrepareRequest(Wire):
    """What ``prepare_deployment`` is asked, repeatedly, until it is ready. Carries no token.

    Attributes:
        deployment_id: The launcher's durable id.
        placement: The placement chosen.
        namespace: The parent name every answered DNS record must be under.
        size: The size asked for.
        ingress_key: As ``check_deployment`` answered it.
    """

    deployment_id: str
    placement: dict[str, str] = field(default_factory=dict)
    namespace: str = ""
    size: str = ""
    ingress_key: str = ""


@dataclass
class DnsRecord(Wire):
    """One DNS record set.

    Attributes:
        name: The fully qualified name, lower case, no trailing dot.
        type: ``A``, ``AAAA``, ``CNAME`` or ``TXT``; an unreadable one reads as ``TXT``.
        values: The record's values.
        ttl: Its time to live in seconds.
    """

    name: str
    type: Literal["A", "AAAA", "CNAME", "TXT"]
    values: list[str]
    ttl: int = 60
    _unreadable: ClassVar[dict[str, str]] = {"type": "TXT"}


@dataclass
class DeploymentPrepared(Wire):
    """Where what deployments share stands.

    Attributes:
        state: ``ready``, ``pending`` or ``failed``; an unreadable one reads as ``failed``.
        detail: The provider's sentence for the state.
        dns_records: The records that must exist for ``ready`` to be reached; the launcher
            writes them.
        retry_after_s: When to ask again.
    """

    state: Literal["ready", "pending", "failed"]
    detail: str = ""
    dns_records: list[DnsRecord] = field(default_factory=list)
    retry_after_s: float = 5.0
    _unreadable: ClassVar[dict[str, str]] = {"state": "failed"}


@dataclass
class DeploymentRequest(Wire):
    """What ``create_deployment`` is asked. Idempotent on ``deployment_id``.

    Every resource the provider creates carries the tags ``3lc`` = ``deployment`` and ``3lc-id`` =
    ``deployment_id``.

    Attributes:
        deployment_id: The launcher's durable id.
        name: The name as the person typed it, for display and tags.
        bootstrap: How the machine becomes its record.
        hostnames: The names the launcher allocated, or ``None`` to name the deployment by its
            address.
        ingress_key: As ``check_deployment`` answered it.
        size: An ``Offer.id`` of ``catalog(purpose="deployment")``; ``""`` is the default.
        placement: The placement chosen.
        storage: Where the deployment keeps and finds its data.
        compute_spec: The pip requirement for the Compute Service to install.
        env: Environment for the deployment's services.
        plugins: Install sources; ``[]`` installs the default roster.
        owner: Who the deployment is for.
        mode: ``full`` or ``demo``.
        detailed_diagnostics: Whether the detailed diagnostics collector is granted.
        public: Whether the deployment admits visitors.
        seed_provider_configs: Provider settings the new deployment starts with, by plugin id,
            each ``{setting key: value}``.
    """

    _refuses_unknown: ClassVar[bool] = True

    deployment_id: str
    name: str
    bootstrap: DeploymentBootstrap
    hostnames: DeploymentHostnames | None = None
    ingress_key: str = ""
    size: str = ""
    placement: dict[str, str] = field(default_factory=dict)
    storage: DeploymentStorage = field(default_factory=DeploymentStorage)
    compute_spec: str = ""
    env: dict[str, str] = field(default_factory=dict, repr=False)
    plugins: list[str] = field(default_factory=list)
    owner: str = ""
    mode: Literal["full", "demo"] = "full"
    detailed_diagnostics: bool = False
    public: bool = False
    seed_provider_configs: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass
class Address(Wire):
    """Where a deployment answers.

    Attributes:
        type: ``ipv4``, ``ipv6`` or ``hostname``; an unreadable one reads as ``hostname``.
        value: The address.
    """

    type: Literal["ipv4", "ipv6", "hostname"]
    value: str
    _unreadable: ClassVar[dict[str, str]] = {"type": "hostname"}


@dataclass
class DeploymentResponse(Wire):
    """What a provider returns once a deployment's machine exists.

    Attributes:
        provider_id: The provider's id for the deployment.
        addresses: What the launcher points the hostnames at.
        endpoints: ``object_service_url`` and ``compute_service_url``, https.
        location: Where it lives, in the provider's words.
        placement: Where it actually went.
        hourly_rate: The provider's hourly quote in USD, or ``None``.
        resource_ref: The provider's opaque reference to what it created.
        failure: Set when resources exist but the launch failed; the launcher records it, then
            deletes.
    """

    provider_id: str
    addresses: list[Address]
    endpoints: dict[str, str]
    location: str = ""
    placement: dict[str, str] = field(default_factory=dict)
    hourly_rate: float | None = None
    resource_ref: str = ""
    failure: str = ""


@dataclass
class DeploymentInstance(Wire):
    """One deployment the account runs, tracked by the launcher or not.

    Attributes:
        provider_id: The provider's id, what ``delete_deployment`` takes.
        deployment_id: The launcher's id from the ``3lc-id`` tag, or ``""`` when it carries none.
        name: The name it was given.
        owner: Who it is for.
        size: Its size, an ``Offer.id``.
        state: Its state.
        location: Where it lives.
        addresses: Where it answers.
    """

    provider_id: str
    deployment_id: str = ""
    name: str = ""
    owner: str = ""
    size: str = ""
    state: NodeProviderState = "unknown"
    location: str = ""
    addresses: list[Address] = field(default_factory=list)


@dataclass
class DeploymentListing(Wire):
    """The answer of ``GET /infra/deployments``.

    Attributes:
        deployments: At most 500.
    """

    deployments: list[DeploymentInstance] = field(default_factory=list)


@dataclass
class SweepItem(Wire):
    """A deployment the launcher knows.

    Attributes:
        deployment_id: The launcher's id.
        provider_id: The provider's id, when the launcher learned it.
        name: The deployment's name as the person gave it; a provider matches records an older
            release of it wrote by name.
    """

    deployment_id: str
    provider_id: str = ""
    name: str = ""


@dataclass
class SweepRequest(Wire):
    """What ``sweep_deployments`` is asked: release what no live deployment owns.

    Attributes:
        keep: Alive or mid-launch: never touched.
        gone: Dead: what they left may be removed.
        locations: Where to look; the provider adds the Connection's default location.
        grace_s: How old an unowned resource must be before it is released.
        zone: The launcher's zone, when it has one. The provider reads it only for records an
            older release of the provider wrote there itself, in the shape and with the owner
            values that release used; records the launcher wrote are never the provider's.
    """

    keep: list[SweepItem] = field(default_factory=list)
    gone: list[SweepItem] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    grace_s: float = 600.0
    zone: DnsZone | None = None


@dataclass
class SweepReport(Wire):
    """What a sweep did. It touches no DNS record the launcher wrote.

    Attributes:
        complete: Whether every location was swept.
        released: What was removed, for the log.
        held_addresses: The addresses live deployments hold, so the launcher can tell which
            names in its zone point at nothing.
        pending: Candidates still inside the grace period.
        problems: What could not be done.
    """

    complete: bool
    released: list[str] = field(default_factory=list)
    held_addresses: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


# ── DNS ────────────────────────────────────────────────────────────────────────


@dataclass
class DnsChange(Wire):
    """One atomic change of at most 100 records in a launcher's zone.

    Attributes:
        zone: The zone.
        create: Records to create. One that exists with the same values succeeds; with other
            values the whole change is refused with ``Conflict``.
        delete: Records to delete, each only when it matches exactly; a missing one is success.
    """

    zone: DnsZone
    create: list[DnsRecord] = field(default_factory=list)
    delete: list[DnsRecord] = field(default_factory=list)


@dataclass
class DnsRecords(Wire):
    """One page of a zone's records.

    Attributes:
        records: At most 300.
        next_cursor: Continues the listing; ``""`` on the last page.
    """

    records: list[DnsRecord] = field(default_factory=list)
    next_cursor: str = ""


# ── Storage ────────────────────────────────────────────────────────────────────


@dataclass
class StorageGrant(Wire):
    """What the request's Connection may do under one location of a storage.

    Attributes:
        url: The location the grant covers: it and everything under it.
        read: Objects may be read.
        write: Objects may be written.
        delete: Objects may be deleted.
    """

    url: str
    read: bool = False
    write: bool = False
    delete: bool = False


@dataclass
class StorageAccess(Wire):
    """What the request's Connection may do in one storage, as the Data page offers it.

    The provider projects its own policies into these, so the Hub never reads a cloud policy.

    Attributes:
        browse: Names may be listed.
        delete_location: The storage itself may be deleted.
        bundle: A bundle may be built from it.
        grants: The locations where objects may be read, written or deleted. A location no grant
            covers allows nothing beyond ``browse``.
    """

    browse: bool = False
    delete_location: bool = False
    bundle: bool = False
    grants: list[StorageGrant] = field(default_factory=list)


@dataclass
class StorageItem:
    """One bucket, container or volume as the Data page lists it.

    ``url`` is what the Data page browses and uploads to (``s3://…``, ``abfs://…``,
    ``volume://<id>``); ``default`` is whether a node gets this storage when the request names
    none (``None`` when the provider has no such notion). ``access`` is what the request's
    Connection may do in it, or ``None`` when the provider does not say: the provider's storage
    capabilities then say what works, and the storage routes still authorize each call. ``kind``
    is one of :data:`STORAGE_KINDS`; a provider may leave it empty, and the listing route then
    fills it from the listing's capabilities, so every item a reader gets carries its kind.
    """

    id: str
    name: str = ""
    url: str = ""
    kind: StorageKind | Literal[""] = ""
    region: str = ""
    size_gb: int | None = None
    default: bool | None = None
    managed_by: str = ""
    access: StorageAccess | None = None

    @classmethod
    def from_dict(cls, data: Any) -> StorageItem:
        """Parse one listed item."""
        d = _mapping(data)
        return cls(
            id=_str(d.get("id")),
            name=_str(d.get("name")),
            url=_str(d.get("url")),
            kind=cast("StorageKind", _str(d.get("kind"))),
            region=_str(d.get("region")),
            size_gb=_opt_int(d.get("size_gb")),
            default=_opt_bool(d.get("default")),
            managed_by=_str(d.get("managed_by")),
            access=StorageAccess.from_dict(d["access"]) if isinstance(d.get("access"), Mapping) else None,
        )

    def to_dict(self) -> dict[str, Any]:
        """``id``, ``name``, ``url``, ``region``, ``size_gb`` always; the rest when set."""
        d: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "url": self.url,
            "region": self.region,
            "size_gb": self.size_gb,
        }
        if self.kind:
            d["kind"] = self.kind
        if self.default is not None:
            d["default"] = self.default
        if self.managed_by:
            d["managed_by"] = self.managed_by
        if self.access is not None:
            d["access"] = self.access.to_dict()
        return d


@dataclass
class Region:
    """A place storage can be created in."""

    id: str
    name: str = ""
    location: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> Region:
        """Parse one region."""
        d = _mapping(data)
        return cls(id=_str(d.get("id")), name=_str(d.get("name")), location=_str(d.get("location")))

    def to_dict(self) -> dict[str, Any]:
        """``id`` and ``name`` always; ``location`` when set."""
        d: dict[str, Any] = {"id": self.id, "name": self.name}
        if self.location:
            d["location"] = self.location
        return d


@dataclass
class StorageListing:
    """The answer of ``GET /infra/storage``: the header flags plus the items.

    ``to_dict`` flattens: the :class:`StorageCapabilities` keys at the top level, then
    ``storage`` and ``regions``, then ``account`` and ``region`` when set, the shape the host
    splits into per-provider meta and items.
    """

    capabilities: StorageCapabilities
    storage: list[StorageItem] = field(default_factory=list)
    regions: list[Region] = field(default_factory=list)
    account: str = ""
    region: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StorageListing:
        """Parse a provider's flattened answer."""
        items = data.get("storage")
        regions = data.get("regions")
        return cls(
            capabilities=StorageCapabilities.from_dict(data),
            storage=[StorageItem.from_dict(i) for i in items] if isinstance(items, (list, tuple)) else [],
            regions=[Region.from_dict(r) for r in regions] if isinstance(regions, (list, tuple)) else [],
            account=_str(data.get("account")),
            region=_str(data.get("region")),
        )

    def to_dict(self) -> dict[str, Any]:
        """The flattened answer."""
        d: dict[str, Any] = self.capabilities.to_dict()
        d["storage"] = [i.to_dict() for i in self.storage]
        d["regions"] = [r.to_dict() for r in self.regions]
        if self.account:
            d["account"] = self.account
        if self.region:
            d["region"] = self.region
        return d


@dataclass
class CreateStorageRequest:
    """The body of ``POST /infra/storage``: ``{name, region?, size_gb?, make_default?, owner?}``.

    ``owner`` is the caller the host acts for (an identity, not a credential).
    """

    name: str
    region: str = ""
    size_gb: int | None = None
    make_default: bool = False
    owner: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CreateStorageRequest:
        """Parse the body."""
        return cls(
            name=_stripped(data.get("name")),
            region=_stripped(data.get("region")),
            size_gb=_opt_int(data.get("size_gb")),
            make_default=_bool(data.get("make_default")),
            owner=_str(data.get("owner")),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to the body."""
        d: dict[str, Any] = {
            "name": self.name,
            "region": self.region,
            "make_default": self.make_default,
            "owner": self.owner,
        }
        if self.size_gb is not None:
            d["size_gb"] = self.size_gb
        return d


@dataclass
class StorageDeleted:
    """The answer of ``DELETE /infra/storage/{id}``."""

    deleted: bool
    id: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StorageDeleted:
        """Parse the answer."""
        return cls(deleted=_bool(data.get("deleted")), id=_str(data.get("id")))

    def to_dict(self) -> dict[str, Any]:
        """Serialize the answer."""
        return {"deleted": self.deleted, "id": self.id}


@dataclass
class PresignRequest:
    """The body of ``POST /infra/storage/presign``: ``{url, files: [{path, size?, content_type?}], mode?}``."""

    url: str
    files: list[dict[str, Any]] = field(default_factory=list)
    mode: str = "upload"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PresignRequest:
        """Parse the body."""
        return cls(
            url=_str(data.get("url")), files=_dict_list(data.get("files")), mode=_str(data.get("mode")) or "upload"
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the body."""
        return {"url": self.url, "files": [dict(f) for f in self.files], "mode": self.mode}


@dataclass
class PresignResponse:
    """Presigned URLs for the browser.

    The item dicts are browser-facing and provider-shaped; only the envelope is typed. ``cors`` is
    whether the storage accepts the browser's cross-origin upload: ``False`` when the provider
    could not arrange it, ``None`` (the key left out) when it has nothing to say.
    """

    expires_s: int = 0
    uploads: list[dict[str, Any]] = field(default_factory=list)
    downloads: list[dict[str, Any]] = field(default_factory=list)
    refused: list[dict[str, Any]] = field(default_factory=list)
    region: str = ""
    cors: bool | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PresignResponse:
        """Parse the answer."""
        return cls(
            expires_s=_int(data.get("expires_s"), 0),
            uploads=_dict_list(data.get("uploads")),
            downloads=_dict_list(data.get("downloads")),
            refused=_dict_list(data.get("refused")),
            region=_str(data.get("region")),
            cors=_opt_bool(data.get("cors")),
        )

    def to_dict(self) -> dict[str, Any]:
        """``expires_s``, ``uploads``, ``downloads`` and ``refused`` always; ``region`` and ``cors`` when set."""
        d: dict[str, Any] = {
            "expires_s": self.expires_s,
            "uploads": [dict(u) for u in self.uploads],
            "downloads": [dict(u) for u in self.downloads],
            "refused": [dict(r) for r in self.refused],
        }
        if self.region:
            d["region"] = self.region
        if self.cors is not None:
            d["cors"] = self.cors
        return d


@dataclass
class ObjectListing:
    """One level of a storage prefix: the answer of ``GET /infra/storage/list``.

    ``prefixes`` are ``{name, url}``; ``objects`` are ``{key, size, name, url, …}``. ``next_token``
    continues a ``truncated`` listing (emitted only when there is one).
    """

    url: str
    prefixes: list[dict[str, Any]] = field(default_factory=list)
    objects: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    next_token: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ObjectListing:
        """Parse the answer."""
        return cls(
            url=_str(data.get("url")),
            prefixes=_dict_list(data.get("prefixes")),
            objects=_dict_list(data.get("objects")),
            truncated=_bool(data.get("truncated")),
            next_token=_str(data.get("next_token")),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the answer."""
        d: dict[str, Any] = {
            "url": self.url,
            "prefixes": [dict(p) for p in self.prefixes],
            "objects": [dict(o) for o in self.objects],
            "truncated": self.truncated,
        }
        if self.next_token:
            d["next_token"] = self.next_token
        return d


@dataclass
class DeleteObjectsRequest:
    """The body of ``POST /infra/storage/delete``: paths relative to ``url``; a trailing ``/`` names a folder."""

    url: str
    paths: list[str] = field(default_factory=list)
    dry_run: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DeleteObjectsRequest:
        """Parse the body."""
        return cls(url=_str(data.get("url")), paths=_str_list(data.get("paths")), dry_run=_bool(data.get("dry_run")))

    def to_dict(self) -> dict[str, Any]:
        """Serialize the body."""
        return {"url": self.url, "paths": list(self.paths), "dry_run": self.dry_run}


@dataclass
class TransferRequest:
    """The body of ``POST /infra/storage/transfer``: copy or move ``items`` from ``src_url`` under ``dst_url``."""

    src_url: str
    dst_url: str
    items: list[str] = field(default_factory=list)
    mode: str = "copy"
    rename_to: str = ""
    dry_run: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TransferRequest:
        """Parse the body."""
        return cls(
            src_url=_str(data.get("src_url")),
            dst_url=_str(data.get("dst_url")),
            items=_str_list(data.get("items")),
            mode=_str(data.get("mode")) or "copy",
            rename_to=_str(data.get("rename_to")),
            dry_run=_bool(data.get("dry_run")),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the body."""
        return {
            "src_url": self.src_url,
            "dst_url": self.dst_url,
            "items": list(self.items),
            "mode": self.mode,
            "rename_to": self.rename_to,
            "dry_run": self.dry_run,
        }


@dataclass
class BundleRequest:
    """The body of ``POST /infra/storage/bundle``: the folder to zip and the archive's name."""

    url: str
    name: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BundleRequest:
        """Parse the body."""
        return cls(url=_str(data.get("url")), name=_stripped(data.get("name")))

    def to_dict(self) -> dict[str, Any]:
        """Serialize the body."""
        return {"url": self.url, "name": self.name}


def is_node_state(value: Any) -> bool:
    """Whether ``value`` is one of :data:`NodeProviderState` (for tests and the conformance kit)."""
    return isinstance(value, str) and value in _NODE_STATES
