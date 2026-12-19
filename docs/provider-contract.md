# Infrastructure provider contract

For node and deployment boot integration, see [Shared provider boot policy](provider-boot.md).

This is the specification of contract generation 2 of the infrastructure plugin surface: the
Python packages `tlc_plugin_sdk.infrastructure` and `tlc_plugin_sdk.connections`, and the HTTP
routes the SDK mounts from them. A provider plugin implements it; a host (a 3LC Compute Service)
calls it.

The contract serves three things a person wants to do in a cloud account: reach cloud storage,
start a GPU or CPU node, and start a managed deployment. A fourth group, connecting an account, is
what the other three stand on. Everything above the plugin (the host, the Hub, the Config Service)
handles a provider's values as data it stores and shows, and never interprets them.

To build a provider, start from the plugin guide's
[Which methods to write](plugin-guide.md#which-methods-to-write): it lists the methods for a
provider of nodes only, of nodes and Connections, and of deployments, and the conformance test to
run. This document is the reference that guide points to.

## 1. Vocabulary

**Provider.** An infrastructure plugin (`kind = "infrastructure"` in its manifest): a subclass of
`InfrastructurePlugin` that owns one cloud's API. Its slug (`CapabilitiesResponse.provider`) is
its plugin id.

**Host.** The Compute Service that runs the provider in a worker and calls its `/infra/*` routes.
The host owns everything that is not the cloud's API: the node registry and lifecycle,
heartbeats, idle teardown, job dispatch, grants from the Config Service, deployment names and DNS
records.

**Account.** The unit of a cloud that a customer owns and lets 3LC into. It has no common form:
it is identified by fields the provider declares, and those fields are opaque to everything above
the plugin. Every account field is identity: it is compared, key for key, with what the cloud says
when the Connection is verified.

**Access method.** How a host obtains authority in an account. There are three. On the wire they
are the Connection kinds; the words in the second column are what a person reads.

| Kind | Read as | Meaning |
|---|---|---|
| `AMBIENT` | Own sign-in | The machine the host runs on is already signed in to the cloud and acts as itself. |
| `KEYLESS` | Granted | The customer creates a grant in their account that trusts 3LC, and the host exchanges proof of its own identity for short-lived credentials. No secret is stored. |
| `SECRET` | Secret | The customer hands over a stored value (an API key), which the Config Service seals and releases per use. |

**Grant.** What a person creates in their own account so that a `KEYLESS` Connection works: a
template deployment, a stack, a set of role assignments. 3LC describes it; the person applies it.
3LC never applies a grant.

**Connection.** An account, the access method into it, and what 3LC may do there (start
deployments, start nodes, reach these storage locations). The Config Service holds it as
non-secret data, plus one sealed value for the `SECRET` method. A provider sees a Connection as
its **binding** (section 4.1), on the request that uses it.

**Node.** A machine that runs a node agent the host reaches at one address, for running jobs.

**Node identity.** The cloud identity a node's own processes run as, which decides what storage the
node reaches. The grant creates it; the provider attaches it when it creates the node. It is never
a credential copied onto the node.

**Deployment.** One machine in the customer's account running an Object Service and a Compute
Service, reachable under public hostnames with valid certificates. It acts day to day as its own
deployment identity.

**Launcher.** A host that creates deployments. It owns each deployment's public names for the
deployment's whole life and writes them in its own DNS zone.

**Operation.** One thing a provider can be asked to do, named by an id such as `node.create`. Each
operation has one or two routes (section 3).

## 2. Wire rules

Every request and answer is JSON. The SDK's wire types are plain dataclasses with a tolerant
`from_dict` and a `to_dict`; the SDK adds no validation library.

- `from_dict` reads known keys only, drops unknown ones, coerces scalars, and never raises on a
  peer's shape. A required field a peer left out reads as the empty value of its type; an
  unreadable status reads as the safe one (`failed`, or `unknown` for a node state). A string
  field sent an object or a list reads as the field's default.
- `to_dict` emits every field. It omits a key whose presence carries meaning when it is unset: a
  field that is `None`, and the optional keys of `CreateNodeResponse`, `NodeStateResponse` and the
  storage types.
- One exception to "never raises": a request a provider acts on refuses an enum value it does not
  know. In `CreateNodeRequest` and `NodeCheckRequest` (`kind`, `pricing`), `DeploymentRequest` (`mode`) and every
  `StorageRoot` (`access`, `role`), a value that is set and is not one of the field's values is an
  `InvalidRequest` (400) whose remedy names the allowed values, so nothing launches on a default
  nobody chose. An unset or empty value is the field's default; case does not matter for `kind`
  and `pricing`. An answer stays tolerant: an unknown value in a response reads as the field's
  default or its safe value.
- A body the framework cannot parse as JSON answers 400 `invalid_request`.
- A value a person must see comes with its display text from the provider. Nothing above the
  plugin parses a provider identifier.
- There is no untyped `extra`. Free-form text is for display only, in two places: the labelled
  rows of `ConnectionVerification.facts`, and a node's bounded detail rows (section 8.2). Nothing
  above the plugin reads either. A value the host or the Hub acts on is a typed field, and a value
  only the plugin's own page needs is served by the plugin's own routes, which the host proxies
  and never calls.
- Secret-bearing fields (`CreateNodeRequest.token`, `AgentTls.key`, `DeploymentBootstrap.token`,
  `IdentityToken.token`, `SecretToken.secret`) never appear in a type's `repr`.
- New optional fields and new operations may be added in a later minor version without a change
  from a provider that does not use them. Nothing in a request is ever required of a provider that
  did not declare the operation it belongs to.

## 3. Operations and routes

Every route is served by the plugin's worker. The SDK mounts `GET /infra/capabilities` for every
provider, then the routes of each operation the plugin's class provides, and no others (section
3.2), then `GET` and `POST /settings` when the plugin has a settings layer.

### 3.1 Route table

"Connection" says whether the request carries a Connection binding: *never* answers 400 when one is
present; *required* answers 400 when it is absent; *optional* acts with the host's own identity
when it is absent. "Status" is the success status.

| Operation | Method and path | Request | Response | Status | Connection |
|---|---|---|---|---|---|
| (always) | `GET /infra/capabilities` | | `CapabilitiesResponse` | 200 | never |
| `connection.grant` | `POST /infra/connection/grant` | `GrantRequest` | `Grant` | 200 | never |
| `connection.grant_update` | `POST /infra/connection/grant/update` | `GrantUpdateRequest` | `GrantUpdate` | 200 | required |
| `connection.verify` | `POST /infra/connection/verify` | `VerifyRequest` | `ConnectionVerification` | 200 | required |
| `connection.node_access` | `GET /infra/connection/node-access?storage_roots=` | (query: a JSON list of `StorageRoot`) | `ConnectionNodeAccess` | 200 | required |
| `connection.node_access` | `POST /infra/connection/node-access` | `NodeAccessRequest` | `ConnectionNodeAccess` | 200 | required |
| `storage.candidates` | `GET /infra/storage/candidates` | | `StorageCandidates` | 200 | required |
| `node.create` | `POST /infra/nodes` | `CreateNodeRequest` | `CreateNodeResponse` | 201 | optional |
| `node.state` | `GET /infra/nodes/{provider_id}` | | `NodeStateResponse` | 200 | optional |
| `node.diagnostics` | `GET /infra/nodes/{provider_id}?diagnostics=true` (the `node.state` route) | | `NodeStateResponse` | 200 | optional |
| `node.delete` | `DELETE /infra/nodes/{provider_id}` | | `NodeStateResponse` | 200 | optional |
| `node.check` | `POST /infra/nodes/check` | `NodeCheckRequest` | `PreflightResponse` | 200 | optional |
| `catalog` | `POST /infra/catalog` | `CatalogRequest` | `Catalog` | 200 | optional |
| `catalog.locations` | `GET /infra/catalog/locations?node_type=` | | `Locations` | 200 | optional |
| `deployment.options` | `POST /infra/deployments/options` | `DeploymentOptionsRequest` | `DeploymentOptions` | 200 | required |
| `deployment.check` | `POST /infra/deployments/check` | `DeploymentCheckRequest` | `DeploymentCheck` | 200 | required |
| `deployment.prepare` | `POST /infra/deployments/prepare` | `DeploymentPrepareRequest` | `DeploymentPrepared` | 200 | required |
| `deployment.create` | `POST /infra/deployments` | `DeploymentRequest` | `DeploymentResponse` | 201 | required |
| `deployment.state` | `GET /infra/deployments/{provider_id}?diagnostics=` | | `NodeStateResponse` | 200 | required |
| `deployment.delete` | `DELETE /infra/deployments/{provider_id}` | | `NodeStateResponse` | 200 | optional |
| `deployment.retain` | `POST /infra/deployments/{provider_id}/retain` | | `NodeStateResponse` | 200 | required |
| `deployment.list` | `GET /infra/deployments?owner=` | | `DeploymentListing` | 200 | optional |
| `deployment.sweep` | `POST /infra/deployments/sweep` | `SweepRequest` | `SweepReport` | 200 | optional |
| `storage` | the twelve storage routes (section 11) | | | | required |
| `dns` | `GET /infra/dns/records?zone_id=&zone_name=&under=&cursor=` | | `DnsRecords` | 200 | never |
| `dns` | `POST /infra/dns/changes` | `DnsChange` | `{}` | 200 | never |
| (settings) | `GET /settings`, `POST /settings` | the settings record | the redacted settings record | 200 | never |

Request checks the SDK makes before a provider's method runs, each answered 400
`invalid_request`:

- `POST /infra/connection/grant`: `kind` is one of the three kinds (any case) and `connection_id`
  is set.
- `POST /infra/connection/grant/update`: `installed` and `pending` are objects.
- `GET /infra/connection/node-access`: `storage_roots`, when given, is a JSON list.
  `POST /infra/connection/node-access`: `storage_roots` is a list and `storage_access`, when given,
  an object.
- `POST /infra/nodes`: `node_id` and `token` are both set, and `agent_tls` is set in the mode
  `nodes.agent_tls` declares, with a certificate and key in base64 on one line for `agent`.
- `POST /infra/catalog`: `purpose` is `gpu_node`, `cpu_node` or `deployment`.
- `POST /infra/deployments/check`: `label` is set. `POST /infra/deployments/prepare` and
  `POST /infra/deployments`: `deployment_id` is set. `POST /infra/deployments`: a
  `bootstrap.token` comes with a `bootstrap.record_id`.
- `GET /infra/deployments/{provider_id}`: `diagnostics` is `""`, `baseline` or `detailed`.
- The DNS routes: the zone is named and is the host's zone (section 10); a change holds at most 100
  records, each of type `A`, `AAAA`, `CNAME` or `TXT`.

### 3.2 Which operations a provider serves

A provider subclasses `InfrastructurePlugin`, implements `capabilities()`, and adds one mixin per
group of operations it offers:

| Group | Mixin | Must implement (always listed) | May implement (listed when overridden) |
|---|---|---|---|
| Connect an account | `InfrastructurePlugin` itself | | `describe_grant`, `prepare_grant_update`, `verify_connection`, `connection_node_access`, `storage_candidates` |
| Nodes | `NodeProvider` | `create_node`, `node_state`, `delete_node` | `check_node`, `node_diagnostics` |
| Catalog | `CatalogFacet` | `catalog` | `locations` |
| Deployments | `DeploymentProvider` | `create_deployment`, `deployment_state`, `delete_deployment` | `deployment_options`, `check_deployment`, `prepare_deployment`, `retain_deployment`, `list_deployments`, `sweep_deployments` |
| Storage | `StorageFacet` | `storage_capabilities`, `list_storage` | `create_storage`, `delete_storage`, `presign`, `list_objects`, `delete_objects`, `transfer_registry`, `bundle_registry` |
| DNS | `DnsFacet` | `list_records`, `change_records` | |

A plugin may be any combination of groups, including none besides capabilities (a DNS-only plugin
is `InfrastructurePlugin` plus `DnsFacet`).

The SDK fills `capabilities.operations` with the id of every operation the class provides, in the
order of `OPERATIONS`, and mounts a route only for those (`provided_operations`). An operation is
provided when the class has its group's mixin and, for an optional method, overrides it. The
storage group is one operation, `storage`: its optional methods answer 501 `not_supported` when not
overridden. A host calls an operation only when it is listed and never probes an unlisted one; a
route that is not mounted answers 404. An operation with nothing to say (a provider with no checks)
is simply not implemented.

Every method is a plain `def`: the routes run it in a worker thread, and
`connections.current_credential()` works inside every one except the DNS methods, which act as the
host itself.

To add plugin-private routes (an auth flow, the data behind the plugin's own page), override
`get_route_handlers` and extend the default list:
`return [*super().get_route_handlers(), my_route]`. A private route answers the contract's error
body when it is mounted with `exception_handlers=routes.error_handlers()` and runs its work through
`routes.answer` (section 5).

## 4. Connections and credentials

### 4.1 What a request carries

A request names the Connection it acts on in host-owned headers. The host sets them and strips any
copy a caller sent.

| Header | Carries | Sent |
|---|---|---|
| `x-3lc-connection` | `ConnectionBinding` as JSON | On every call that acts on an account |
| `x-3lc-connection-use` | `ConnectionUse` as JSON | Optionally, with a binding: the resource and the person the call is for |
| `x-tlc-bound-credential` | `SecretToken` as JSON, `{connection_id, provider, secret}` | With a `SECRET` binding |
| `x-3lc-connection-token` | `IdentityToken` as JSON, `{connection_id, audience, token, expires_at}` | With a `KEYLESS` binding whose access method declares `identity_token` |
| `x-3lc-launcher-zone` | The id of the DNS zone the host is configured with | On the DNS routes only (section 10) |

`ConnectionBinding`, the non-secret description of a Connection:

| Field | Type | Meaning |
|---|---|---|
| `id` | `str` | The Connection id. |
| `provider` | `str` | The provider slug. |
| `kind` | `"AMBIENT"`, `"KEYLESS"` or `"SECRET"` | The access method. |
| `account` | `dict[str, str]` | The account, keyed as the provider's `AccountSchema.fields`. |
| `access` | `dict[str, str]` | The method's non-secret fields, server-generated ones included. Never the value of a `SECRET` Connection. |
| `defaults` | `dict[str, str]` | The provider's `AccountSchema.defaults` (a default location). Not identity. |
| `permissions` | `ConnectionPermissions` or `null` | What is installed in the account; `null` before a first verification. |
| `grant_ref` | `str` | The provider's reference to the installed grant (`GrantObservation.resource_ref`), or `""`. |

`ConnectionPermissions`, what 3LC may do in the account:

| Field | Type | Meaning |
|---|---|---|
| `deployments` | `bool` | 3LC may start managed deployments. |
| `nodes` | `bool` | 3LC may start nodes: what is installed in the account lets it. Whether node operations are allowed on the Connection is the Config Service's to say (section 6). |
| `storage` | list of `StorageRule` | The locations 3LC may reach, at most 20. The upper bound on what a project root or a data location may be. |
| `options` | `dict[str, bool]` | Provider-declared switches enforced by the grant, keyed as `PermissionSchema.options`. An option enforced by operations is never a key here. |

A `StorageRule` is `{location, access}`: `location` is a URL or URL pattern in the provider's own
grammar (`s3://bucket/prefix`, `abfss://container@account.dfs.core.windows.net/path`), at most 256
characters; `access` is `read`, `read_write_no_delete` or `read_write`.

`ConnectionUse` is `{resource_id, source_identity}`: the host's id for the resource the call is
about (a node id) and who the call acts for. Both may be empty. A resolver receives it, and a
handler reads it with `connections.current_use()`, so a customer's audit trail can say which node
and whose.

The binding names no vendor concept. What a provider needs beyond the account is in `access`,
under keys the provider declares in its access method's `fields` and reads back here. Some access
fields are not entered by a person: a provider may return them from `describe_grant` (`Grant.access`)
to be stored on the Connection, and the Config Service may generate a nonce (such as an external id)
for every `KEYLESS` Connection, which a provider that needs no nonce ignores.

### 4.2 How each kind resolves

The SDK's Connection middleware resolves the binding in the worker, before the handler runs, and
exposes it for that one request:

```python
from tlc_plugin_sdk import connections

binding = connections.current_connection()   # ConnectionBinding | None
use = connections.current_use()              # ConnectionUse | None
credential = connections.current_credential()  # Ambient | SecretToken | the plugin's own class | None
session = connections.credential_as(MySession)  # the resolver's class, else CredentialUnavailable
```

- **`AMBIENT`** resolves in the SDK to `Ambient(provider, account, defaults)` and cannot be
  replaced. The plugin turns it into its cloud library's default credential chain. A plugin that
  sees it must not fall back to anything saved in its settings: the Connection says which identity
  to use. A host's built-in own-identity Connection carries an empty `account`; the plugin then
  takes the account from its own settings and asks for them in `missing_fields`.
- **`KEYLESS`** calls the resolver the plugin registered at import, in a worker thread:

  ```python
  connections.register_resolver(provider, resolver, token_audience="")
  # resolver(request: ResolveRequest) -> Ambient | ProviderCredential
  ```

  `ResolveRequest` is `{binding, use, identity_token}`. The resolver returns the plugin's own
  credential class, which conforms to the `ProviderCredential` protocol: a read-only `expires_at`
  (ISO-8601, or `""` when it does not expire) and `secret_values()`, every value an error message
  must never echo. It returns `Ambient` when this machine already is the identity the Connection
  grants (section 9.4). A binding whose `access` carries the keys of `host.matches` with other
  values than this host's is refused before the cloud is asked.
- **`SECRET`** is not resolved: the value arrives beside the binding in `x-tlc-bound-credential`
  and is bound as a `SecretToken`. The binding and the value must name the same Connection and
  provider. A value of several fields (an API key and a storage key pair) is a JSON object whose
  keys are the access method's secret fields; `SecretToken.fields()` returns it as a
  `dict[str, str]` and raises `CredentialUnavailable` for any other shape.

What the middleware answers before any handler runs:

| Condition | Status | `code` |
|---|---|---|
| Any of the four Connection headers on `GET /infra/capabilities`, `POST /infra/connection/grant` or a `/infra/dns/` route | 400 | `invalid_request` |
| A binding, use or identity token that is not the JSON object described, or is repeated | 400 | `invalid_request` |
| A binding over 8 KiB, an identity token over 8 KiB, a secret value over 4 KiB | 400 | `invalid_request` |
| An identity token without a binding | 400 | `invalid_request` |
| A `SECRET` binding without its value, or with a value for another Connection or provider | 424 | `credential_unavailable` |
| A `KEYLESS` binding without a resolver for its provider | 424 | `credential_unavailable` |
| A `KEYLESS` binding of a provider registered with a `token_audience`, without an identity token, or with one for another Connection or audience | 424 | `credential_unavailable` |
| The resolver raised `CredentialUnavailable` | 424 | `credential_unavailable` |
| The resolver raised a typed error of section 5 (`RateLimited`, `PermissionDenied`, …) | its status | its code |
| The resolver raised anything else | 424 | `credential_unavailable`, with a sentence naming the Connection and the exception's class, never its text |
| A secret value its provider's tools cannot use | 424 | `credential_unavailable` |

`/settings` is not refused by path: its handler answers 400 when a binding is present.

**Size limits.** The worker's HTTP parser refuses a request head over 64 KiB with no sentence, so
the SDK bounds what the headers carry and refuses an oversized one itself, with a sentence: a
binding is at most 8 KiB (a host measures it before sending and refuses a larger one itself), an
identity token at most 8 KiB, a secret value at most 4 KiB. That is why a storage rule is at most
256 characters and a Connection carries at most 20: twenty rules of that length stay under 6 KiB.

### 4.3 Identity tokens

A `KEYLESS` access method whose cloud trusts a 3LC token issuer, rather than the host's own cloud
identity, declares `identity_token = IdentityTokenSpec(audience=...)`. The host then obtains, for
each call, a short-lived token for that Connection and audience and sends it in
`x-3lc-connection-token`. A plugin never asks for one: it declares the need, and the host sends it.

- The plugin declares the audience twice: in the access method's `identity_token` and in
  `register_resolver(provider, resolver, token_audience=...)`, which is what the middleware
  enforces. The conformance kit checks that the two agree.
- The token is a JWT signed by `GrantRequest.identity.issuer`, with `sub` equal to
  `GrantRequest.identity.subject`, `aud` equal to the declared audience, and at least 60 seconds of
  life left when the request arrives. It lives at most 10 minutes.
- It reaches the resolver as `ResolveRequest.identity_token`. A plugin exchanges it with its cloud
  and never caches it, logs it or returns it. The SDK scrubs it from every error answer and no
  refusal quotes it.
- `GrantRequest.identity` (`TokenIdentity`: `issuer`, `subject`, `audience`) tells
  `describe_grant` what the grant must trust: the issuer URL and the one subject minted for this
  Connection.
- A credential obtained from the exchange cannot be renewed inside the request, since renewing
  needs a new identity token. No call outlives it: work that would stops and records
  `credential_expired` (rule 6 below).

### 4.4 Caching and lifetime rules

1. **Host identity is ambient only.** `HostIdentity`, and anything else a grant will trust, is read
   from the machine's own credential chain and never from a request's headers, its Connection or a
   resolved credential. A cache of it is keyed by the ambient credential itself, never by region or
   by request. The SDK enforces the precondition: the routes that read the host's identity
   (capabilities, the grant description, DNS) are refused every Connection header.
2. **A resolved credential belongs to one request.** The SDK holds it in a context variable for the
   handler, also in a `def` handler run in a thread, and resets it afterwards. It never writes a
   credential to `os.environ`, a file or the plugin's settings. To give a secret to a tool that
   reads environment variables, pass `connections.credential_environment(token)` to that one
   subprocess's `env`.
3. A plugin may keep an exchanged credential until 60 seconds before its `expires_at`, in memory,
   keyed by a digest of the whole binding plus `ConnectionUse.source_identity`. A changed binding is
   a different key. It drops the entry on any authentication failure.
4. A secret value is never cached by a plugin.
5. Clients built from a credential are cached per credential digest, never per region alone.
   Anything cached per account (quotas, offerings, prices that differ per account) is keyed by the
   account the credential belongs to, and not cached when the account cannot be named.
6. Background work a request starts (a transfer, a bundle) keeps that request's credential and
   cannot outlive it. When the credential expires the work stops and records
   `code = "credential_expired"` with what was done so far; it is never continued on the host's own
   identity. Starting it again resumes, since a copy skips what is already there.
7. A deployment acting on the Connection it was launched through acts directly, as itself: its
   resolver returns `Ambient` and assumes nothing (section 9.4).

## 5. Errors

A provider method raises one of these with the provider's own sentence. The route layer
(`routes.answer`) answers its status with the body
`{"detail": str, "code": str, "remedy": str, "retry_after_s": float | null}`, all four keys always.
`detail` is the sentence a person reads, at most 500 characters. `code` is what a host branches on,
never the words of a sentence. `remedy` says what a person can do about it, or is empty.

| Raised | Status | `code` | What the host does | The remedy says |
|---|---|---|---|---|
| `InvalidRequest` | 400 | `invalid_request` | reports | What to change in the request |
| `PermissionDenied` | 403 | `permission_denied` | reports; permanent until granted | Which permission is missing and where it is granted |
| `NotFound` | 404 | `not_found` | reports | Nothing; the detail names what is gone |
| `NotConfigured` | 409 | `not_configured` | reports | Which setting or setup step is missing |
| `Conflict` | 409 | `conflict` | reports | What is in the way |
| `CredentialUnavailable` (from `tlc_plugin_sdk.connections`) | 424 | `credential_unavailable` | reports | Why the Connection could not be used from this host |
| `CredentialExpired` | 424 | `credential_expired` | asks for a fresh grant and repeats the call once | Nothing |
| `RateLimited` | 429 | `rate_limited` | repeats after `retry_after_s`, at most three times | Nothing |
| `NotSupported` | 501 | `not_supported` | reports | Nothing |
| `ProviderError` | 502 | `provider_error` | reports | Whatever the provider can say; may be empty |

Every class above except `CredentialUnavailable` subclasses `ProviderError`, which takes
`remedy: str = ""` and `retry_after_s: float | None = None` as keyword arguments. Three other
exceptions also map to a status:

| Raised | Status | `code` |
|---|---|---|
| `SettingsUnreadable` (a corrupt settings file) | 409 | `not_configured` |
| `TransferError` (the SDK's transfer engine refused the request) | 400 | `invalid_request` |
| A Litestar `HTTPException` the plugin raised | its own status | the code of that status (`provider_error` for a status no class answers) |

A `ValueError` that a `POST /settings` field validator raises answers 400 `invalid_request`.
`deployment_boot.InvalidBootInput` is an `InvalidRequest` and answers 400. Any other exception,
`ValueError` included, answers 502 `provider_error` with the sentence the plugin's
`describe_error(exc)` makes of it, never an opaque 500: the host writes the sentence on the node
record. Override `describe_error` to strip what a cloud library's message carries (resource names,
request ids, endpoints); do not truncate or re-encode the text, since the SDK scrubs whole secret
values before it truncates.

`detail` and `remedy` are scrubbed of the plugin's `secret_values()` (by default, the settings
layer's secrets), of the request's credential (`secret_values()` of the resolved credential, the
identity token) and of the request's own secrets (a node token, a node agent's key, a bootstrap
token). Values shorter
than four characters are not scrubbed.

`CredentialExpired` is for a credential that was valid when the call started and stopped being so
during it; a repeat is safe because every create is idempotent.

## 6. The capabilities declaration

`GET /infra/capabilities` is never sent a Connection. Anything it says about this host (`host`,
whether a method is `available`) is read from the machine's own credential chain.

`CapabilitiesResponse`:

| Field | Type | Meaning |
|---|---|---|
| `provider` | `str` | The provider slug; matches `^[a-z0-9][a-z0-9._-]*$` and equals the plugin id. |
| `display_name` | `str` | The provider's name for people ("AWS"). |
| `contract` | `int` | The contract generation: `2`. An answer without the key reads as generation 0. |
| `ready` | `bool` | Whether the provider can act now. |
| `not_ready_reason` | `str` | The sentence when it cannot. |
| `missing_fields` | list of `FormField` | The plugin settings still needed. |
| `requires_connection` | `bool` | Every call names a Connection, which carries the account. |
| `account` | `AccountSchema` or `null` | How an account is named; `null` when this provider takes no Connection. |
| `access_methods` | list of `AccessMethod` | The access methods the provider supports. |
| `host` | `HostIdentity` or `null` | Who this host is to the provider. |
| `permissions` | `PermissionSchema` | What a Connection may allow, beyond deployments and nodes. |
| `nodes` | `NodeCapabilities` or `null` | Set exactly when the class is a `NodeProvider`. |
| `deployments` | `DeploymentCapabilities` or `null` | Set exactly when the class is a `DeploymentProvider`. |
| `storage` | `StorageCapabilities` or `null` | Filled by the SDK from `StorageFacet.storage_capabilities()`. |
| `operations` | list of `str` | Filled by the SDK (section 3.2). |

The SDK overwrites `storage` and `operations` with its own values before answering, and may add the
standard permission option of section 9.4.

`FormField`, one value a person is asked for. The Hub renders it; nothing above the plugin reads
it.

| Field | Type | Meaning |
|---|---|---|
| `key` | `str` | Matches `^[a-z][a-z0-9_]{0,39}$`; unique within its list. |
| `label` | `str` | |
| `kind` | `"text"`, `"secret"` or `"select"` | |
| `required` | `bool` | Default `true`. |
| `secret` | `bool` | Masked input, never echoed. True exactly when `kind` is `secret`. |
| `help` | `str` | Where the value is found, in a sentence. |
| `href` | `str` | A link to the page where the value is found, which the host shows beside the field. `""` shows none. |
| `example` | `str` | Shown as the placeholder. |
| `pattern` | `str` | A regex the whole value must match; `""` accepts anything. |
| `max_length` | `int` | 1 to 2048; default 256. |
| `choices` | list of `Choice` (`{id, label}`) | Only for `kind = "select"`. A choice's empty `label` shows its `id`. |
| `default` | `str` | |

`AccountSchema`: `noun` ("AWS account"), `fields` (the identity fields; empty when the secret is
the account, or when a person pastes the account back with the finished grant), `defaults` (fields
that are not identity, such as a default location) and `help`.

`AccessMethod`:

| Field | Type | Meaning |
|---|---|---|
| `kind` | Connection kind | At most one method per kind. |
| `label` | `str` | "Uses access you grant to 3LC". |
| `summary` | `str` | One sentence shown under the label. |
| `purposes` | list of `"deployments"`, `"nodes"`, `"storage"` | What a Connection of this method may be used for. Default all three. |
| `available` | `bool` | Whether this host can use the method at all. |
| `unavailable_reason` | `str` | The sentence when it cannot. |
| `preferred` | `bool` | The method a new Connection gets. At most one method is preferred. |
| `fields` | list of `FormField` | The method's `access` fields a person enters. |
| `grants` | `bool` | `describe_grant` applies to this method. |
| `identity_token` | `IdentityTokenSpec` or `null` | `{audience}`: the method needs an identity token (section 4.3). `KEYLESS` only. |
| `paste_back` | list of `FormField` | Access fields a person reads off the finished grant (a client id). Only with `grants`. |
| `setup_title` | `str` | The title of the step a person takes in their cloud after the form ("Grant access in Azure"). `""` leaves the host's own title. |

`HostIdentity`: `display` (what a person recognises), `matches` (access fields a Connection must
carry, with these values, to act for this host; `{}` scopes nothing) and `deployment_of` (on a
deployment: access fields of the Connection it was launched through). A host offers a Connection
for its own use when the Connection's `access` carries every key of `matches` with the same value,
or every key of `deployment_of`; any other Connection is counted as acting elsewhere. A provider
with no host principal to name answers `matches = {}`: which hosts may use a Connection is then
decided by the Config Service alone.

`PermissionSchema`: `options`, a list of `PermissionOption`; `storage`, a
`StorageLocationSchema` or `null` when storage rules do not apply to this provider; and
`node_storage` with `node_storage_option`, whether a node started through a Connection gets the
Connection's storage access: `never` (the default), `always`, or `option`, as the `grant` option
of purpose `nodes` whose key `node_storage_option` holds says. `node_storage_option` is set
exactly when `node_storage` is `option`.

- `PermissionOption`: `key` (unique), `label`, `purpose`, `help`, `default`, `operations` (the
  Config Service operations the option enables) and `enforcement`, who enforces it:
  - `grant` (the default; an unreadable value reads as `grant`): the option is part of what the
    customer grants in the account. Its value is `ConnectionPermissions.options[key]`, changing it
    is a grant update, and its `operations` are allowed while it is on.
  - `operations`: the Config Service alone enforces it, through the Connection's allowed
    operations. The option is on exactly when every one of its `operations` is allowed, whatever
    purpose allowed them, and turning it off removes those operations for every use of the
    Connection, deployments and hosts alike. A change applies at once and nothing changes in the
    account. Its key is never in `ConnectionPermissions.options`. Its `operations` are ones the
    Config Service can allow on a Connection (`CONNECTION_OPERATIONS`), and no other option, of
    either enforcement, lists any of them.

  `ConnectionPermissions.nodes` and an option that enables `node.create` answer different
  questions. `nodes` says what the grant installed in the account lets 3LC do; the Config Service
  stores it and allows no operation because of it. The node operations on a Connection are
  allowed by its allowed operations alone, so with an option enforced by `operations` that
  enables `node.create` off, no node is started through the Connection, by a deployment or a
  host, whatever `nodes` says. With it on, a node still starts only where what the account grants
  lets it.
- `StorageLocationSchema`: `scheme` (`s3`, `abfss`), `example`, `pattern` (a regex one rule's
  location must match, wildcards included; the wildcard character is `*`, so a location without one
  names exact storage), `access_modes` (default `read` and `read_write`; a
  cloud that cannot express write-without-delete leaves `read_write_no_delete` out), `help`,
  `max_rules` (1 to 20; default 20) and `schemes`: every URL scheme a deployment of the provider
  serves from this storage, `scheme` among them (`["abfss", "abfs"]`; default `[scheme]`). A
  deployment's Object Service is bound to exactly these, and a host uses them to tell a location
  the deployment reaches from one in another store. `container_noun` is what a top-level storage
  container is called, plural and lower case (`buckets`, `containers`), as in "Browse containers and
  folders"; `""` leaves the host's own word.

`NodeCapabilities`: `kinds` (`gpu`, `cpu`; default `["gpu"]`), `types` (the configured node
types), `type_label` ("Machine"), `pricing` (`on_demand`, `spot`; default `["on_demand"]`),
`storage_access` (how nodes reach storage: `identity`, `ambient`), `type_connections` (node
type to Connection id, for a provider whose node types each have a credential of their own),
`options` (a list of `FormField`: the provider's own choices for one node, section 8.3),
`create_page` (`CreatePage` or `null`, section 8.5) and `agent_tls` (where TLS to the node agent
ends: `agent`, the default, or `provider`; section 8.6).

`DeploymentCapabilities`: `certificate` (`machine`: the machine obtains its certificates;
`provider`: the provider issues them, in a launcher's zone), `shared_ingress` (`check` answers an
`ingress_key`) and `sslip` (the provider can name a deployment by its own address).

**Validation.** The SDK checks the declaration before answering and answers 502 with the rules it
breaks (`capabilities_problems`) rather than serve it: `provider` matches its pattern; `contract`
is 2; field keys match their pattern and are unique in their list, a key is not both an account
field and an account default, and no access method's field shares a key with the account's (two
methods may share keys, since a Connection has one method); `secret` is true exactly when `kind` is
`secret`; `max_length` is 1 to 2048; `choices` only on a select; at most one access method per kind
and at most one preferred; permission option keys are unique and `enforcement` is `grant` or
`operations`; an option enforced by `operations` lists some operations, all of
`CONNECTION_OPERATIONS`, and none another option lists; at most one option enables `node.create`,
and that option, like any option keyed `deployments_start_nodes`, lists all of `node.create`,
`node.describe` and `node.terminate`; `node_storage` is `never`, `always` or `option`;
`node_storage_option` is set exactly when `node_storage` is `option` and names a declared `grant`
option of purpose `nodes` that does not enable `node.create`; a `node_storage` other than `never`
needs a `storage` schema and a `NodeProvider`; `max_rules` is 1 to 20; a node's `options` follow
the field rules, none is a `secret`, a select lists choices and a `pattern` compiles; a
`create_page` lists each intent once and only intents the contract defines; `nodes` and
`deployments` are set exactly as the class's mixins say. The conformance kit also checks that `provider` equals
the plugin id.

**Readiness.** `InfrastructurePlugin.readiness()` answers `{ready, missing_fields}` from the
plugin's settings layer, each missing setting as a `FormField`, for
`CapabilitiesResponse(..., **self.readiness())`. For a provider with `requires_connection`, the SDK
then settles the declaration: a missing setting whose key is one of `account.fields` or
`account.defaults` stays in `missing_fields` with `required` false, since the Connection carries
it, and no longer keeps the provider not ready. `ready` then turns true unless another required
setting is missing or `not_ready_reason` is set.

**The method a person gets.** A host offers a method when the provider says `available` and the
host's own rules allow it; whether a method can carry deployments is the provider's `purposes`.
Among what remains, a new Connection gets the `preferred` method, else the first listed.

## 7. Connect an account

Five optional methods on `InfrastructurePlugin`, each its own operation.

### 7.1 `describe_grant` (`connection.grant`)

`POST /infra/connection/grant`, never sent a Connection: it changes nothing and needs nothing of
the account. It may read this host's own identity to name what the grant trusts.

`GrantRequest`: `connection_id`, `kind`, `account`, `access` (as stored, server-generated fields
included), `permissions` (`ConnectionPermissions`), `action` (`create` or `update`),
`installed_ref` (the `resource_ref` of the installed grant), `default_storage_root` (the host's
project root, when the caller may be offered it) and `identity` (`TokenIdentity` or `null`,
section 4.3).

`Grant`, what a person runs in their own account:

| Field | Type | Meaning |
|---|---|---|
| `summary` | `str` | |
| `action` | `create` or `update` | An update answers a link or files that change the existing grant in place, never a create link. |
| `link`, `link_label` | `str` | An https link that opens the provider's console with everything filled in, and its label. |
| `steps` | list of `str` | What to do, in order, waiting included. |
| `creates` | `dict[str, list[str]]` | Purpose to plain sentences: what the grant creates. |
| `trusts` | `str` | What the grant trusts, for display. |
| `files` | list of `GrantFile` (`{name, content, media_type}`) | For creating it by hand. |
| `command` | `str` | A ready-to-paste command using `files`. |
| `permissions` | `ConnectionPermissions` | The request's permissions in canonical form: each rule's location normalised. What is returned is what is stored and later compared with an observation. |
| `access` | `dict[str, str]` | Access fields to store on the Connection before the person follows the link. |
| `version` | `str` | The grant template's version. |
| `console_url` | `str` | Where the installed grant can be inspected. |
| `notes` | list of `str` | Everything else: revoking, verifying. |

### 7.2 `prepare_grant_update` (`connection.grant_update`)

`POST /infra/connection/grant/update`, under the Connection. For a provider whose cloud reviews a
change before it is applied (a change set). It prepares and never executes. A provider without a
reviewed change does not implement it; its update is `describe_grant` with `action = "update"`.

`GrantUpdateRequest`: `installed` (`GrantObservation`), `pending` (`ConnectionPermissions`),
`revision` and `pending_revision`. `GrantUpdate`: `status`, `detail` (the provider's own sentence),
`review_url`, `revision` and `pending_revision`. The six states are `pending`, `ready`, `applied`,
`no_changes`, `permission_required` and `failed`; a provider says more in `detail`. In `ready`,
`review_url` is where the change is reviewed and applied; in any other state it is where the grant
itself can be inspected. `permission_required` is a person's to act on: an administrator must first
allow the Connection to prepare updates, and `detail` says so.

### 7.3 `verify_connection` (`connection.verify`)

`POST /infra/connection/verify`, under the Connection, after the SDK resolved it. Ask the cloud who
the credential is and which account it is in, and read back the installed grant when there is one.

`VerifyRequest`: `storage_roots`, a list of `StorageRoot` to sample (empty samples none).

`ConnectionVerification`:

| Field | Type | Meaning |
|---|---|---|
| `identity` | `str` | Who the Connection acts as, in the provider's words. |
| `account` | `dict[str, str]` | The account the cloud says the credential is in, keyed as `AccountSchema.fields`, or as the `paste_back` fields that carry the account when the form asks for none, so it can be compared with what was stored without knowing the provider's grammar. |
| `account_label` | `str` | |
| `checked` | list of `str` | The steps that ran; default `["resolve"]`. |
| `checks` | list of `PreflightCheck` | |
| `observation` | `GrantObservation` or `null` | The installed grant as read back. |
| `facts` | `dict[str, str]` | Labelled rows shown under the check. |

A step that fails raises. A sample that could not be confirmed is a check at level `warning`; a
refused operation is a check at level `blocked`, which the host records as a failed verification.

`GrantObservation`, evidence of what is installed rather than a copy of what was asked:
`permissions`, `account` (the account the grant was found in), `resource_ref` (opaque: a stack id,
a template deployment id), `status` (`complete`, `in_progress` or `failed`) and `version`.

`PreflightCheck` is `{name, level, detail, remedy}`. `level` is `ok` (the default), `warning`
(something a person should know that stops nothing) or `blocked` (something that stops what was
asked until a person acts). `detail` is what was found, in a sentence, and `remedy` what to do
about it: every `blocked` check has one, and the key is omitted when empty. A level the contract
does not define reads as `blocked`. `PreflightResponse` is `{ok, checks, summary}`, with `ok` false
exactly when a check is `blocked`.

### 7.4 `connection_node_access` (`connection.node_access`)

How a machine on its own sign-in sets up a scoped node identity directly, when it has the rights to.
`GET /infra/connection/node-access` inspects and must not change anything in the account;
`POST` applies the displayed setup (`apply=True`). The host authorizes Connection administration
before a setup and supplies its own storage roots.

`NodeAccessRequest`: `storage_roots`, `storage_access` (the reviewed rules, `POST` only; `null`
keeps the active ones) and `expected_revision` (the revision the review was based on, `POST` only).
The `GET` carries only the roots, as the query `storage_roots`.

`ConnectionNodeAccess`: `supported`, `ready` (configuration only, not live storage access),
`title`, `detail`, `action_label` (empty when no setup action is available), `checks`,
`storage_access` (the active rules, for a provider whose node access an administrator may widen;
`null` when it offers no such choice) and `revision`.

### 7.5 `storage_candidates` (`storage.candidates`)

`GET /infra/storage/candidates`, under the Connection, with a discovery-only grant. Returns names,
never contents: `StorageCandidates` is `{items, truncated}`, at most 2000 `StorageCandidate`
(`{location, label}`), with `truncated` set when the account holds more.

## 8. Nodes

A provider that starts nodes adds `NodeProvider` and declares `nodes`.

`CreateNodeRequest`:

| Field | Type | Meaning |
|---|---|---|
| `node_id` | `str` | The host's id for the node. Required. |
| `node_type` | `str` | One of `nodes.types`. |
| `token` | `str` | The node agent's token. Required; scrubbed from error answers. |
| `kind` | `gpu` or `cpu` | Default `gpu`. |
| `location` | `str` | A `Location.id`; `""` is the Connection's default location, else the plugin's. |
| `env` | `dict[str, str]` | Environment for the node agent. |
| `agent_port` | `int` | Default 8800. |
| `ports` | list of `int` | Further ports to open. |
| `idle_ttl_s` | `float` | Default 1800. |
| `owner` | `str` | Who the node is for. |
| `host_id` | `str` | The creating host's service id. |
| `pricing` | `""`, `on_demand` or `spot` | |
| `compute_spec` | `str` | The requirement for the node's `3lc-compute`. |
| `storage_roots` | list of `StorageRoot` | What the node's identity should at least reach. |
| `storage_id` | `str` | Provider storage to attach (a network volume). |
| `options` | `dict[str, str]` | The values chosen for `nodes.options`, by field key (section 8.3). |
| `agent_tls` | `AgentTls` | How the node agent serves TLS (section 8.6). Required; its `key` is scrubbed from error answers. |

`StorageRoot` is `{url, access, role}` with `access` `read` or `read_write` (default) and `role`
`project_root` (default), `scan` or `data`.

`CreateNodeResponse`: `provider_id` (required), `agent_url` (`https`, section 8.6), `token`, `detail`, `identity` (the
node identity attached, for display), `storage_access` (`identity`, `ambient` or `none`), and the
node's facts and rows (section 8.2).

`NodeStateResponse`: `state` (`pending`, `running`, `exited`, `terminated`, `gone` or `unknown`),
`detail`, `restartable` (for an `exited` node, whether it will come back as a node), the startup fields `bootstrap_history`, `bootstrap_detail`, `bootstrap_failed`,
`bootstrap_stage` and `diagnostics`, and any facts and rows the provider has learned since the
create (section 8.2).

`NodeCheckRequest`: `node_type`, `pricing`, `location`, `storage_roots`, `kind` (`gpu`, `cpu` or
`""` when none is chosen), `storage_id` and `options`: the node a create would ask for. Like a
create, it refuses a `kind` or `pricing` the contract does not define.

What a provider guarantees:

- **Idempotency.** `create_node` is idempotent on `node_id`: a repeat, after a timeout or a host
  restart, returns the resource the first call created and creates nothing. The provider finds it
  by tag.
- **Tags.** Every resource a provider creates for a node carries four tags (or labels, or the
  nearest thing the cloud has): `3lc` = `node`, `3lc-id` = `node_id`, `3lc-owner` = `owner`,
  `3lc-host` = `host_id`. A deployment's resources carry `3lc` = `deployment` and `3lc-id` =
  `deployment_id`. These are what a sweep and a restart-time reap search by.
- **Deletion.** `delete_node` removes the node and what was created for it, and is idempotent: a
  repeat on a node that is gone answers `terminated` or `gone`.
- **Identity.** The request carries no identity. The provider attaches the node identity the
  Connection's grant created, which it reads from the binding's `access`, and says which in
  `identity`. It never copies a credential onto the node: credential variables in `env` are
  dropped.
- **Storage roots** are a hint of what the node's identity should at least reach, never a boundary
  the provider restricts by. `storage_access` says how the node reaches them: through its attached
  identity, with what the machine already has (`ambient`), or not at all.
- **An unattended node ends itself.** A node whose `idle_ttl_s` is above zero, and whose agent nothing
  has talked to for that long while no worker on it has a job, ends itself without a host: it then reads
  `terminated` or `gone` where the provider can remove it from the node, and `exited` where it can only
  stop it. The provider says which in its documentation, and what a stopped node still costs. A node whose
  boot fails, or never brings the agent up, ends the same way. That holds for a container as for a
  machine: a provider whose platform keeps a container once its process has ended gives the node a way to
  remove itself. The removal runs with the agent's environment, and the agent's terminate command is the
  boot script's own, whatever the request's `env` names. `idle_ttl_s` of zero or less is a node its host
  keeps (a machine of the user's own): it is never ended. A host deletes the nodes it knows, but nothing
  sweeps the nodes of a host that is gone, so this is what bounds their cost.
  The guarantee has a limit. The boot script starts the agent once and looks for it once, at 30 minutes.
  An agent that dies after that, and a machine that is rebooted or started again after a stop, runs no
  agent and has nothing on it that ends it: it stays until a host or a person deletes it.
- **Whether an exited node will come back.** A node that reads `exited` says so in `restartable`: `true`
  where something starts what is left of it again and that brings the agent back (a platform that
  restarts a stopped container by itself), `false` where nothing will. No host starts an exited node, so
  a node that could be started but that nothing starts is `false`: a stopped container or machine that
  waits for someone to start it only costs while it waits.
  A host that can no longer reach a node deletes it at once when it reads `exited` with `restartable`
  `false`, since what is left only costs. With `true`, or from a provider that does not say, it keeps the
  node as unreachable and deletes it after six hours without contact.
- **State.** `running` when the agent is alive, `pending` while it starts, `exited`,
  `terminated` or `gone` when it is not, `unknown` when the provider cannot tell.
- **Diagnostics.** `node_diagnostics` fills the `bootstrap_*` fields from the provider's console or
  boot log. It is served by the `node.state` route with `diagnostics=true`; a provider that does not
  implement it answers the plain state there.
- **Location.** A node request names where it goes with one string, `location`, chosen from
  `locations()`. Everything finer that a person chooses per node (a subnet, a machine image, a
  volume) is a declared option (section 8.3).
- **Checks.** `check_node` answers whether a node of this shape could start now (funds, stock,
  quota), with the host's storage roots in the body (section 8.4).

**The node's bootstrap.** The host, not the provider, gives a worker node its credential for 3LC
services, in the create request's `env`; the provider passes `env` to the node agent and adds no
credential of its own. A machine with more than one identity attached must tell its workers which
to use: the provider sets that in the machine's environment at bootstrap, under names the node
agent passes to workers; no response field carries it. Which machine image, GPU driver and boot
script a node gets is the plugin's own and not part of this contract; the SDK renders a boot script
for the common layouts (`tlc_plugin_sdk.infrastructure.node_boot.render_node_script`). That script is what ends an unattended node: the agent runs the provider's removal when the idle TTL
passes, and so does the script when the boot fails or has not brought the agent up after 30 minutes.
On a cloud machine it then powers the machine off whatever came of the removal. A container has
nothing to power off, so its removal is all there is.

### 8.1 Catalog

A provider adds `CatalogFacet` to offer node types, deployment sizes and locations.

`CatalogRequest`: `purpose` (`gpu_node`, `cpu_node` or `deployment`) and `location` (`""` prices in
the Connection's default location). `Catalog`: `offers` (at most 500), `location`, `error` and
`columns`. A failed lookup is an empty list with `error` set, never an exception.

**A provider's own columns.** Every offer has the typed fields below, which a size picker sorts
and filters on. A provider may add at most 6 columns of its own: `Catalog.columns` is a list of
`CatalogColumn`, `{key, label, type}`, with `key` matching the field-key pattern and unique,
`label` of 1 to 40 printable characters, and `type` `string` (the default: text, which a size
picker searches) or `float` (a number, which it sorts), the column types of `hub.query` (Hub and
Compute Service 1.4). Each offer fills them in `cells`, by column key: a string of at most 120
printable characters for a `string` column, a finite number for a `float` one. A column an offer
leaves out shows blank. A catalog that breaks these bounds, or has a cell no column declares, is
served without the provider's own columns and cells; an offer priced without an ISO 4217
`currency` is served without its prices. The offers and their typed fields stay, the SDK logs what
it left out as an error, and the conformance kit fails the provider (`catalog_problems`).

`Offer`:

| Field | Type | Meaning |
|---|---|---|
| `id` | `str` | The node type or deployment size to send back. |
| `label`, `description` | `str` | |
| `vcpus` | `int` or `null` | |
| `memory_gb` | `float` or `null` | |
| `gpu_name` | `str` | |
| `gpu_count` | `int` | |
| `gpu_memory_gb` | `float` or `null` | |
| `hourly`, `hourly_spot` | `float` or `null` | On-demand and spot prices, in `currency`. |
| `currency` | `str` | ISO 4217 code of both prices; default `USD`. |
| `available` | `bool` or `null` | `null` when the provider cannot tell. |
| `unavailable_reason` | `str` | Quota, not offered here. |
| `capacity` | `str` | The provider's words for stock; `""` when unknown. |
| `recommended` | `bool` | |
| `cells` | `dict[str, str or number]` | The offer's values for the catalog's `columns`. |

`locations(node_type=...)` answers `Locations`: `locations` (a list of `Location`: `id`, the value
sent back as `location`; `label`; `available` for the node type asked about, `null` when unknown;
`capacity`), `node_type`, `default` (where a request that names none goes; `""` when chosen per
request) and `error`. A provider's saved placement setting is its own setting, served by its own
routes.

### 8.2 A node's facts and rows

A node is described in one language whoever started it. A fact is typed when the host or the Hub
acts on it, or when someone would otherwise parse it out of text. A typed value is still the
provider's own: nothing above the plugin interprets it. Every fact may be unknown, and unknown is
never zero.

| Field | Type | Meaning | Unknown |
|---|---|---|---|
| `pricing` | `on_demand`, `spot` or `""` | How the node is paid for. | `""`, read as on-demand |
| `hourly_rate` | `float` or `null` | The price per hour of the node's compute, in `currency`. Never an estimate. What is billed on top (an address, a disk) is a row. | `null` |
| `currency` | `str` | The ISO 4217 code of `hourly_rate`, in upper case; default `USD`. Written exactly when `hourly_rate` is. Prices are added up per currency and never converted. | |
| `location` | `str` | Where the node lives, in the provider's words: one printable line of at most 120 characters. | `""` |
| `location_id` | `str` | The `Location.id` the node went to: the one the request named, or the default the provider chose. It is what a later create like this node sends as `location`. Bounded as `location`. | `""` |
| `size` | `NodeSize` or `null` | What the node is made of. | `null` |
| `rows` | list of `DetailRow` | The provider's own words about the node. | `[]` |

`NodeSize` carries the catalog offer's own size fields, copied when the node is created
(`NodeSize.from_offer(offer)`): `gpu_name` (`""` when unknown or when there is none; bounded as
`location`), `gpu_count` (`0` is a node without a GPU, `null` unknown), `gpu_memory_gb` (per GPU),
`vcpus` and `memory_gb`, each `null` when unknown. The two counts are whole numbers. A machine the provider cannot describe before its agent reports answers
no `size`, and the host shows what the agent's heartbeat says.

`CreateNodeResponse` carries all of them. `NodeStateResponse` carries the same fields for a
provider that learns one only after the create (the datacenter a container was placed in): a fact
it leaves unset says nothing and the host keeps what it has, and one it sets replaces it. `rows`
in a state answer replaces the whole list; the key is omitted to keep it. The host reads facts from
the create answer and from state answers, not from the answer of a delete.

**Rows.** A `DetailRow` is `{label, value}`: the image a node booted from, an extra the cloud bills
on top ("Public IP", "Billed by the cloud"), a machine's address. Rows are for display only. The
Hub writes them as text, never as markup, and nothing above the plugin reads one, so a value
anything acts on is a typed field or a declared option and never a row. Rows are bounded: at most
12 on a node, a label of 1 to 40 characters and a value of at most 120, all printable and on one
line (Python's `str.isprintable`: no line break, tab, control or formatting character).

**What breaks a bound is left out whole, never cut, and never fails the call.** A lifecycle call
does not fail over what a node shows: the host needs the id of a node that was started and the
state of one that has ended. So the SDK serves a create or state answer without the part that
breaks its bounds, and logs what it left out as an error, once. A host applies the same rule to
an answer before it stores it (`without_bad_node_facts`); a provider checks its own answers with
`node_facts_problems`:

- Rows over a bound, without a label or not printable: the whole `rows` list is left out. In a
  state answer that keeps the rows the host has.
- An `hourly_rate` that is negative or not finite, or whose `currency` is not an ISO 4217 code: no
  price.
- A `size` with a negative or non-finite amount, a count that is not a whole number, or a
  `gpu_name` over its bound: no size.
- A `location`, a `location_id` or a `pricing` outside its bound or values: that field alone.

The conformance kit fails a provider whose answer had a part left out. A provider that passes a
cloud's own text on (an image name, a zone's display name) shortens it itself before it goes in a
row or a fact.

### 8.3 Options: a provider's own choices for one node

What a person chooses for one node beyond its type, kind, location and pricing (a subnet, a
machine image, a volume) is a declared option. `nodes.options` is a list of `FormField`, the same
type the Connection form is drawn from. A create request and a check request carry the chosen
values in `options`, by field key, all strings.

The SDK checks `options` against the declaration before the provider sees the request, on
`POST /infra/nodes` and `POST /infra/nodes/check` alike, and answers 400 `invalid_request` naming
what is wrong (`node_option_problems`): `options` that is not an object; a key the provider does
not declare; a value that is not a string, is longer than its field's `max_length`, is not
printable on one line, is not one of a select's choices or does not match its field's `pattern` as
a whole; a `required` field without a value. An empty value is an option left unset. A field's `default` is what a form starts with:
the SDK does not fill it into a request, so a provider reads `request.options.get(key)` and applies
its own default.

The host keeps a node's options on the node and gives them back, so the provider's page can start
another node like it, and it never reads them. That is why an option is never a secret: the SDK
refuses a declaration with an option of kind `secret`, a select without choices, a `pattern`
that is not a regular expression, or a `default` the field itself would not accept.

A `FormField` is `required` unless it says otherwise, and a required option makes every create
and check without it a 400. A released plugin page starts nodes through the Hub without naming a
Connection, and the Hub sends no `options` for it, so a required option breaks node creation from
such a page. Declare an option `required=False` and apply your own default until your page sends
`options` itself. Options are per node. A value that holds for every node of an
account belongs in the Connection's `defaults`, and one for the whole plugin in its settings.

### 8.4 Checks before a node starts

`check_node` is asked with the node a create would ask for and answers a `PreflightResponse`. Each
`PreflightCheck` has one of three levels:

| Level | Meaning | What a page does |
|---|---|---|
| `ok` | Nothing in the way. | Shows it, or nothing. |
| `warning` | Something the person should know that stops nothing (spot stock is low, the node will not reach a storage root). | Shows `detail`; the person may start the node anyway. |
| `blocked` | The node cannot start until the person acts (no quota, no funds, the size is not offered here). | Shows `detail` and `remedy`, and does not offer to start. |

`detail` says what was found and `remedy` what to do about it, each in a sentence a person can act
on. Every `blocked` check has a `remedy`. `ok` in the answer is false exactly when a check is
`blocked`. A provider that wants to warn that a location is far from the project's data does so
with a check of its own; nothing in the contract asks for it.

### 8.5 The create page

Each provider's own page creates its nodes: the plugin's page lays out the form, from the SDK's
shared size and location pickers over `catalog` and `locations`, its declared options and the
checks. A provider says so with `nodes.create_page`, a `CreatePage`, and the Hub links to the
plugin's page by that declaration. `null`, the default, is a provider without a create page.

A declared page always handles a plain new node. `CreatePage.intents` lists what else it can be
opened for:

| Intent | The page is opened with | The page |
|---|---|---|
| `like_node` | A node to copy. | Prefills itself from the node's facts and options, decides which carry over, checks again and shows the current price. |
| `for_plugin` | A plugin that is waiting to run on the new node. | Starts the node for that plugin and hands it back when it has started. |

The SDK refuses a declaration that lists an intent twice or one the contract does not define. A
host reading capabilities drops an intent it does not know.

### 8.6 The node agent's TLS

A host talks to a node agent over verified HTTPS only: the agent's token, the owner's 3LC credential
the agent hands to its workers and every job's traffic cross that connection. A provider declares
where TLS ends in `nodes.agent_tls`, and the host decides each node's mode from it before the node
exists and sends it as `CreateNodeRequest.agent_tls`:

| Field | Type | Meaning |
|---|---|---|
| `mode` | `agent` or `provider` | As `nodes.agent_tls` declares. |
| `certificate` | `str` | `agent` only: the agent's certificate, DER in base64 on one line. |
| `key` | `str` | `agent` only: its private key, PKCS #8 DER in base64 on one line. A secret of the token's class. |

- **`agent`** (the default). The host mints a certificate and key for each node and pins exactly that
  certificate: it trusts no other, whatever the address. The agent serves TLS with them on its port.
  The provider answers an `https://` `agent_url`; an address or port of its own is fine, since the
  certificate, not the name, is what the host checks.
- **`provider`**. The provider's platform ends TLS in front of the agent (an HTTPS proxy) and forwards
  plain HTTP to it inside the platform. `agent_url` is an `https://` URL on a DNS name whose
  certificate is publicly trusted; the host checks it as a browser would.

`node_environment` puts the mode in `TLC_NODE_TLS_MODE`, and in the `agent` mode the certificate and
key in `TLC_NODE_TLS_CERT` and `TLC_NODE_TLS_KEY`, beside `TLC_NODE_TOKEN`. Those names come from
`agent_tls` alone: an entry of the same name in `env`, `settings_env` or the provider's additions is
left out, and an agent without a mode does not start. The key travels only where the token does: in a
cloud machine's first-boot data, a container's environment, or the ssh session that starts the agent
on a machine of the user's own. A script that starts the agent sets the TLS names on the agent's start
command alone, so nothing else the script runs sees them. It is not in the script of a layout that
inherits its environment or starts no agent, never reaches a worker or a copy tool, and is scrubbed from error answers. There is
no switch that turns verification off, and no plain HTTP mode.

## 9. Deployments

A provider that hosts deployments adds `DeploymentProvider` and declares `deployments`. A
deployment is created only by a launcher. The provider derives no hostname and writes no DNS
record: the launcher allocates the names and writes its zone (section 10).

### 9.1 Types

`DeploymentOptionsRequest` is `{selected}`, the placement chosen so far by field key.
`DeploymentOptions`: `placement` (a list of `PlacementField`, in the order they are chosen),
`costs` (a list of `CostNote`), `warnings` and `blockers`. A `PlacementField` is `{key, label,
choices, default, required}`, where `choices` (`PlacementChoice`, `{id, label}`) are those valid for
what is selected so far. A provider answers at least one field, and the first is the location: a
launcher asks `catalog(purpose="deployment")` for sizes at that field's value and shows their prices
there. A `CostNote` is `{label, description, hourly, currency, reused}`, where `reused` says an
existing shared resource would be used.

`DeploymentStorage`: `root` (the project root; `""` keeps projects on the machine's disk), `scan`
(read-only folders to index), `data` (read-only dataset locations), `create_root` (create the
root's container when it does not exist) and `central` (the Config Service holds `root` and `scan`
as the deployment's own settings: the machine's environment names neither, the Object Service's bound
leaves out the core's default local root when the root is in an object store, and the request carries a
Config Service bootstrap).

`DnsZone` is `{id, name}`: `id` is opaque to the host and to every provider but the DNS plugin.

`DeploymentHostnames`, allocated by the launcher: `hostname` (the deployment's own name; `""` in the
shared shape), `object_service` and `compute_service` (fully qualified names) and `namespace` (the
shared shape's parent name; `""` otherwise).

`DeploymentBootstrap`: `record_id` (the Config Service deployment record the machine becomes; `""`
when the launcher has no Config Service), `config_service_url`, `token` (single use, scrubbed from
error answers; `""` together with `record_id`) and `launcher_service_id`.

`DeploymentCheckRequest`: `label` (the DNS label the launcher derived from the name; required),
`size`, `placement`, `storage` and `zone` (the launcher's zone; `null` when it names deployments by
address). `DeploymentCheck`: `ok`, `reason`, `ingress_key` (opaque; the same key means the same
shared ingress; `""` means the deployment gets its own address) and `checks`.

`DeploymentPrepareRequest`: `deployment_id` (required), `placement`, `namespace`, `size` and
`ingress_key` (as `check` answered it). `DeploymentPrepared`: `state` (`ready`, `pending` or
`failed`), `detail`, `dns_records` (the records that must exist for `ready` to be reached) and
`retry_after_s` (default 5).

`DnsRecord`: `name` (fully qualified, lower case, no trailing dot), `type` (`A`, `AAAA`, `CNAME` or
`TXT`), `values` and `ttl` (default 60).

`DeploymentRequest`:

| Field | Type | Meaning |
|---|---|---|
| `deployment_id` | `str` | The launcher's durable id; tagged on every resource. Required. |
| `name` | `str` | As the person typed it, for display and tags. |
| `bootstrap` | `DeploymentBootstrap` | |
| `hostnames` | `DeploymentHostnames` or `null` | `null`: name the deployment by its own address. |
| `ingress_key` | `str` | As `check` answered it. |
| `size` | `str` | An `Offer.id` of `catalog(purpose="deployment")`; `""` is the default. |
| `placement` | `dict[str, str]` | By `PlacementField.key`. |
| `storage` | `DeploymentStorage` | |
| `compute_spec` | `str` | The requirement for `3lc-compute`. |
| `env` | `dict[str, str]` | Environment for the services, and the launcher's install directives (section 9.3). |
| `plugins` | list of `str` | Install sources; empty installs the default roster. |
| `owner` | `str` | |
| `mode` | `full` or `demo` | |
| `detailed_diagnostics` | `bool` | |
| `public` | `bool` | The deployment admits visitors. |
| `seed_provider_configs` | `dict[str, dict[str, str]]` | Provider settings the deployment starts with, by plugin id. |

`DeploymentResponse`: `provider_id`, `addresses` (a list of `Address`, `{type, value}` with type
`ipv4`, `ipv6` or `hostname`: what the launcher points the hostnames at), `endpoints`
(`object_service_url` and `compute_service_url`, https), `location`, `placement` (where it actually
went), `hourly_rate`, `resource_ref` (opaque: the provider's reference to what it created) and
`failure` (resources exist but the launch failed).

`DeploymentListing` is `{deployments}`, at most 500 `DeploymentInstance`: `provider_id` (what
`delete_deployment` takes), `deployment_id` (the `3lc-id` tag; `""` when the resource carries
none), `name`, `owner`, `size`, `state`, `location` and `addresses`.

`SweepRequest`: `keep` (alive or mid-launch; never touched), `gone` (dead; what they left may be
removed), both lists of `SweepItem` (`{deployment_id, provider_id, name}`), `locations`, `grace_s`
(default 600) and `zone`. `SweepReport`: `complete`, `released` (what was removed, for the log),
`held_addresses` (addresses live deployments hold), `pending` (candidates still inside the grace
period) and `problems`.

### 9.2 The launch

The calls of a launch, in the order a launcher makes them:

1. **Options and size.** `deployment_options(selected)` answers the placement fields with the
   choices valid for what is selected so far; `catalog(purpose="deployment")` answers sizes.
2. **Check.** `check_deployment` is handed a label already in the shape of section 10. It answers
   what only the provider can know (a label too long for its ingress, a placement that cannot host
   a deployment, quota), checks the storage asked for against the Connection's
   `permissions.storage`, and answers the `ingress_key`.
3. **Prepare**, only when the provider lists `deployment.prepare`, and only once the hostnames are
   allocated and claimed. Called repeatedly until `ready` or `failed`, once per `retry_after_s`.
   It is idempotent, may create what deployments share (a load balancer, a certificate), and
   answers the DNS records that must exist for it to finish; the launcher writes them and calls
   again. Every record name must be under `namespace`; a record anywhere else is refused. These
   records are shared and stay when a deployment goes. Prepare exists because a provider-managed
   certificate is validated through the launcher's zone while it is created, which can take longer
   than one call may last. The request carries no bootstrap token: the token is sent once, on
   create.
4. **Create.** One call that returns when the machine exists, idempotent on `deployment_id`: a
   repeat returns the existing machine. It answers `addresses`, at which the launcher points the
   hostnames. With `hostnames` unset, the provider names the deployment by its own address under
   `sslip.io` (`os.<ip>.sslip.io` and `compute.<ip>.sslip.io`), reports the names in `endpoints`,
   and must declare `deployments.sslip`. With `certificate = "machine"` the machine requests its
   certificates itself once its names resolve to it, so its startup waits for that rather than
   failing on the first attempt. `failure` set means resources exist and the launch did not
   complete; such a deployment is deleted or retained afterwards. A launcher without a Config
   Service sends `bootstrap.record_id` and `bootstrap.token` both empty, and the machine redeems
   nothing.
5. **Readiness.** The deployment is ready when both `endpoints` answer; `deployment_state` with
   `diagnostics="baseline"` is followed meanwhile for the reason a boot fails. In a zone, each
   endpoint's host must be one of the allocated hostnames; any other is refused.

Afterwards:

- **Delete** is called only once the deployment's records are removed, so a name never points at
  an address about to be freed. It is idempotent; a refused step raises and the call is repeated.
  The Connection is optional: without one the provider acts with the host's own identity, which is
  how a deployment no registry tracks, found through `list_deployments`, is deleted.
- **Retain** removes whatever routes traffic to a failed machine and keeps the machine; it too is
  called only once the records are removed.
- **State.** `diagnostics` is `""` for the state alone, `baseline` to follow a boot, or `detailed`
  for the separately granted, more intrusive collector.
- **List** answers every deployment the account runs, tracked by the launcher or not.
- **Sweep** releases what a launch or teardown that never finished left in the account: what no
  `keep` item owns, once older than `grace_s`. It reports `held_addresses`: the addresses live
  deployments hold. It never touches DNS, with one exception: when the request carries the
  launcher's `zone` and the items' `name`, a provider that has written records in that zone
  itself removes those records, matching only the name shapes and owner values it writes, and never
  a record whose owner value is the launcher's. `locations` are those of the deployments tracked on
  the Connection; the provider adds the Connection's default location. A location in neither is
  not swept.

### 9.3 The deployment boot contract

What a deployment's machine runs at first boot is the SDK's
`tlc_plugin_sdk.infrastructure.deployment_boot.render_deployment_script(request, ...)`, one script
for every provider. It belongs only in the channel a cloud gives a machine's first boot (user data,
custom data): it carries the services' environment and the boot token, and is the same trust class
as the machine itself.

The script, run once as root on Ubuntu:

- reports progress on the machine's console as `3LC_BOOT <stage>` lines, and a failed stage as
  `3LC_BOOT failed: <stage> (exit N)` with the redacted end of its log as `3LC_BOOT_LOG` lines,
  which a provider's `deployment_state` reads back; everything it prints
  goes to `/var/log/3lc-workspace-boot.log`, and `/etc/3lc/boot-status` records one line per stage;
- installs the system packages a source build needs when the image lacks them, a pinned `uv` at
  `/opt/3lc-uv` (the Compute Service's `TLC_COMPUTE_UV`) and a virtualenv at `/opt/3lc`, then `3lc`
  (the launcher's `TLC_NODE_CORE_SPEC` when it sent one) and `3lc-compute` (from `compute_spec`,
  else the provider's default) from the indexes the launcher's `env` names;
- when given wheel addresses, downloads each with the machine's identity, verifies its SHA-256
  before installing it, and fails the boot with a `3LC_BOOT` line when a file differs, never
  installing from the index instead. Each address is `<url>#sha256=<hex>` (`pin_wheel`); an address
  without a digest is refused when the script is rendered. A download that fails after three tries
  falls back to the index requirement, with a `3LC_BOOT` line saying so;
- writes the services' environment to `/etc/3lc/env` (mode 600) and their two systemd units;
- with `bootstrap.record_id` and `bootstrap.token`, redeems the token at
  `{config_service_url}/v1/workspaces/{record_id}/bootstrap` before the services start, retrying
  transient failures and stopping on a refusal, and writes each service's key to its own file
  (`/etc/3lc/env.object-service`, `/etc/3lc/env.compute`), never to the shared one;
- starts the Object Service (port 5015) and the Compute Service (port 5020), and a watcher that
  writes the redacted journal tail of a failing service to the console between
  `3LC_JOURNAL_BEGIN` and `3LC_JOURNAL_END` lines;
- puts Caddy in front of the services for TLS on the hostnames, or on the `sslip.io` names when
  there are none.

**What reaches the services' environment.** `request.env` with the provider's `identity_env` laid
over it, plus the Compute Service's own settings (its mode, port, the plugins to install). From the
request: `storage.root` as `TLC_PROJECT_ROOT_URL` (a `demo` deployment without one gets a local,
empty root), `storage.scan` as `TLC_SCAN_URLS`, and the Config Service URL when a token is
redeemed. A full deployment's Object Service is bounded (`TLC_SERVICE_ALLOWED_URLS`) to the
provider's object store schemes and its local project roots.

**What never reaches it.** Anything of the launching host's own that the launcher's `env` carries:
its project root, scan folders, allowed URLs and API key, the package index settings and
credentials that direct the install (`TLC_NODE_PIP_INDEX_URLS`, `TLC_NODE_PIP_INDEX_<NAME>_URL`,
`_USERNAME`, `_PASSWORD`, `TLC_NODE_CORE_SPEC`, `TLC_NODE_STAGING_CATALOG`), and the node-agent
settings (`TLC_NODE_TOKEN`, `TLC_NODE_IDLE_TTL_S`, `TLC_NODE_TERMINATE_CMD`, `TLC_NODE_STAGE`). The
services' keys come from the redeemed token, or from nowhere.

**What a provider supplies,** as parameters: the environment that names the machine's identity and
location (`identity_env`), its declared storage schema (`storage`, whose `schemes` bound the Object
Service), the command that prints the
machine's public address, the command that downloads a storage URL with the machine's identity (for
wheels), shell lines of its own before the install and after the services start, and where TLS ends
(`tls`: `machine`, `load_balancer` or `none`; with `load_balancer` the request must carry
hostnames). A value that cannot go into the script safely (an environment key that is not a
variable name, a value with a line break, a malformed hostname, a wheel address without a digest,
a missing parameter the chosen variant needs) raises `InvalidBootInput`, which answers 400.

### 9.4 How a deployment starts its own nodes

A deployment's own Compute Service calls its provider on the Connection it was launched through,
with that Connection's `KEYLESS` binding, for the node operations the permission option lists in
`PermissionOption.operations`: `node.create`, `node.describe` and `node.terminate`
(`NODE_OPERATIONS`). The plugin's resolver recognises that the machine's own identity is that
Connection's deployment identity and returns `Ambient`, so the node is created with the
deployment's attached identity and nothing is assumed. How a plugin recognises it is its own; it
says so in `host.deployment_of`.

The standard option is `deployments_start_nodes` (`DEPLOYMENT_NODES_OPTION`), "Deployments start
their own nodes", on by default. The SDK supplies it, enforced by `operations`, to a provider that
is both a `NodeProvider` and a `DeploymentProvider` and declares no option whose `operations`
include `node.create` (`settle_permissions`). A provider whose grant has to install something for
its deployments to start nodes declares the option itself, enforced by `grant`, and the SDK leaves
it alone. Either way, a provider of nodes and deployments serves exactly one option enabling
`node.create`.

The label names the use the option is for, not the extent of its effect. Enforced by
`operations`, the option is on whenever `node.create`, `node.describe` and `node.terminate` are
among the Connection's allowed operations, whatever allowed them, and turning it off removes them
for every use of the Connection: no node is started, checked or stopped through it, by a
deployment or by a host. It is independent of `ConnectionPermissions.nodes` (section 6), which the
Config Service does not consult for node operations.

## 10. Names and DNS

**The names a provider is handed.** `DeploymentRequest.hostnames` is set when the launcher names
deployments in its DNS zone, and `null` when the deployment is named by its own address (section
9.2). A label, as `DeploymentCheckRequest.label` carries it, is lower case letters, digits and
single hyphens, with no hyphen at either end, at most 63 characters; it is never a punycode label, a
reserved label, or a shared ingress's namespace label (`i-` followed by 20 lowercase hexadecimal
characters, or `i-` and the launch's own ingress key). Any other label starting with `i-` is an
ordinary name. The names have two shapes:

| `ingress_key` | `hostname` | `object_service` | `compute_service` | `namespace` |
|---|---|---|---|---|
| `""` | `<label>.<zone>` | `os.<label>.<zone>` | `compute.<label>.<zone>` | `""` |
| set | `""` | `os-<label>.i-<key>.<zone>` | `compute-<label>.i-<key>.<zone>` | `i-<key>.<zone>` |

The `ingress_key` is whatever opaque string the provider returns from `check`; the host neither
derives nor interprets it. That is why `DeploymentCheckRequest` carries the zone: a provider may
compute the key from it, so an existing shared ingress, its certificate and the names under it stay
as they are. One namespace never holds the deployments of two Connection accounts.

**The DNS facet.** A launcher writes its zone through one plugin that implements `DnsFacet`, called
with the launcher's own identity and never a Connection:

- `list_records(zone, under="", cursor="")` (`GET /infra/dns/records`): one page of at most 300
  records (`DnsRecords`: `records`, `next_cursor`, `""` on the last page), only names equal to or
  under `under` when it is set.
- `change_records(change)` (`POST /infra/dns/changes`): one atomic change (`DnsChange`: `zone`,
  `create`, `delete`) of at most 100 records. A create of a name and type that already exists with
  the same values succeeds; with other values it raises `Conflict` and nothing in the change is
  applied, so two launches racing for a name cannot both win. A delete removes a record only when
  it matches exactly as listed, and a missing one is success. Only `A`, `AAAA`, `CNAME` and `TXT`
  are ever written.

**Whose zone, and who may call.** Both DNS routes act only on the zone the host names at call time,
in the host-owned `x-3lc-launcher-zone` header: the routes answer 400 for a request without the
header or for any other zone, before the facet runs, and answer 400 for any Connection header. A
worker cannot tell the host from another caller, so the host guarantees it: every route that can
act with the host's own identity (the DNS routes, and the node and deployment routes sent no
Connection) is called only by the host, never on behalf of a plugin's own page.

The DNS plugin and the deployment provider are independent: a deployment in one cloud can be named
in a zone another cloud's plugin writes.

## 11. Storage

A provider adds `StorageFacet`. Every storage route acts through a Connection and answers 400
without one. How a location is written is `PermissionSchema.storage`; the upper bound on what a
Connection may reach is `ConnectionPermissions.storage`, which the provider checks a project root
and data locations against before it creates anything.

| Method and path | Request | Response | Status | Method |
|---|---|---|---|---|
| `GET /infra/storage?fallback_url=` | | `StorageListing` | 200 | `list_storage` |
| `POST /infra/storage` | `CreateStorageRequest` (`name` required) | `StorageItem` | 201 | `create_storage` |
| `DELETE /infra/storage/{storage_id}` | | `StorageDeleted` | 200 | `delete_storage` |
| `POST /infra/storage/presign` | `PresignRequest` (`mode` `upload` or `download`; `url` and `files` required) | `PresignResponse` | 200 | `presign` |
| `GET /infra/storage/list?url=&next_token=` | | `ObjectListing` | 200 | `list_objects` |
| `POST /infra/storage/delete` | `DeleteObjectsRequest` (`url` and `paths` required) | the provider's counts | 200 | `delete_objects` |
| `POST /infra/storage/transfer` | `TransferRequest` (`src_url`, `dst_url`, `items` required) | the transfer, or with `dry_run` its plan | 200 | `transfer_registry` |
| `GET /infra/storage/transfer/{transfer_id}` | | the transfer's status | 200 | |
| `DELETE /infra/storage/transfer/{transfer_id}` | | `{cancelled}` | 200 | |
| `POST /infra/storage/bundle` | `BundleRequest` (`url` required) | the bundle | 200 | `bundle_registry` |
| `GET /infra/storage/bundle/{bundle_id}` | | the bundle's status | 200 | |
| `DELETE /infra/storage/bundle/{bundle_id}` | | `{cancelled}` | 200 | |

The transfer and bundle routes are the SDK's: a provider hands back a `TransferRegistry` or
`BundleRegistry` for a URL, cached per storage, and status and cancel search every registry the
facet handed out. A copy stays within one storage: a transfer whose source and destination are on
different registries answers 400. A transfer or bundle id the SDK does not know answers 404.

`StorageListing`: `capabilities`, `storage` (a list of `StorageItem`), `regions`, `account` and
`region`. `StorageCapabilities`: `kind`, `label`, `creatable`, `upload`, `browse`, `download`,
`bundle`, `delete`, `transfer`, `rename`, `default_id` and `upload_hint`.

A storage `kind` is `bucket` (storage addressed by URL: an S3 bucket, an Azure container) or
`volume` (storage mounted on a node). Readers decide by kind what they offer: a file picker offers
buckets. A provider's own word for its storage goes in `label`. Capabilities that declare another
kind are refused, and so is a listing with an item of another kind. An item may leave `kind`
empty: the route fills in the listing's.

The listing includes the storage a Connection names. For every exact location (one without a `*`)
in the Connection's installed `permissions.storage` that `list_storage` did not already answer,
the route asks `named_storage(location)` for the storage that holds it and adds the items, each
once. The provider builds that item from the location. It may make one best-effort read per item
for a detail the location does not carry, such as the region, and never fails for it: a refused
read leaves the detail empty. When
`list_storage` raises `PermissionDenied` and the Connection names storage, the answer is the named
storage alone and not an error: a credential scoped to its own storage usually may not enumerate
the account. A provider that declares `PermissionSchema.storage` implements `named_storage`.

`list_storage` takes `fallback_url`, the deployment's project root. It serves a call whose
Connection carries no storage rules, a host's own identity, when its credential may not list
storage: the root's bucket stands in for the listing.

`StorageItem`: `id`, `name`, `url`, `kind`, `region`, `size_gb`, `default`, `managed_by` and
`access`. `access` (`StorageAccess`) says what the request's Connection may do in that storage, so
the Data page offers only what works without reading a cloud policy: `browse` (names may be
listed), `delete_location` (the storage itself may be deleted), `bundle` (a bundle may be built
from it) and `grants`, a list of `StorageGrant` (`{url, read, write, delete}`, covering the
location and everything under it). `access` is `null`, and omitted, when the provider does not
project its policies; `StorageCapabilities` then say what works, and the storage routes still
authorize every call.

`PresignResponse`: `expires_s`, `uploads`, `downloads`, `refused`, `region` and `cors` (whether the
storage accepts the browser's cross-origin upload; `null` when unknown).

## 12. Bounds and timeouts

Bounds: a binding 8 KiB; an identity token 8 KiB; a secret value 4 KiB; a storage rule 256
characters, 20 per Connection; `list_deployments` 500 items, `storage_candidates` 2000 with
`truncated`, `catalog` 500 offers, all unpaged; a DNS listing paged at 300; a DNS change 100
records; an error `detail` 500 characters; a node's detail rows 12, a row's label 40 characters and
its value 120, which also bounds a node's `location`, `location_id` and `size.gpu_name`; a
catalog's own columns 6, a column's label 40 characters and a `string` column's cell 120.

The time a host allows each call, which a provider's method finishes within:

| Operation | Seconds |
|---|---|
| `capabilities` | 180 |
| `connection.grant`, `connection.grant_update`, `connection.verify`, `connection.node_access` | 60 |
| `storage.candidates` | 30 |
| `node.check` | 60 |
| `node.create` | 900 |
| `node.state` | 180 |
| `node.diagnostics` | 10 |
| `node.delete` | 60 |
| `catalog`, `catalog.locations` | 60 |
| `deployment.options`, `deployment.check` | 60 |
| `deployment.prepare`, each call | 60 |
| `deployment.create` | 600 |
| `deployment.state` | 30 |
| `deployment.delete`, `deployment.retain` | 120 |
| `deployment.list` | 60 |
| `deployment.sweep` | 300 |
| `dns`, list and change | 30 |

Deadlines a launcher keeps across calls: all of prepare 25 minutes, readiness after create 15
minutes, the whole launch 40 minutes.

## 13. Installed Connection configuration

`ConnectionBinding.configuration` carries the installed configuration in the Config Service's own
shape, when the host sends it. A host states the same rules as `permissions` beside it. Where the
two together exceed the binding's size limit it sends the configuration alone: the listing route
then has no named storage to add, and a refused listing says the storage rules are too large,
rather than treating the Connection as unverified.

## 14. Testing a provider

`tlc_plugin_sdk.infrastructure.testing` is the conformance kit. `check_provider(plugin,
plugin_id=...)` drives a provider through its routes in process and reports each check;
`assert_conformant` raises with the report when one fails. By default it runs only checks that
create nothing; `create_nodes`, `create_deployments`, `dns_zone` and `live_storage` add the
lifecycles. A node is created and checked with `node_options`, by default every declared option
that has a `default`: give them for a provider with a required option that has none. The kit
fails a provider when the SDK had to leave a part out of a node answer or a catalog for breaking
its bounds. `unattended_s` with `create_nodes` leaves a node with a short idle TTL alone and waits
for it to end itself, which takes a real account; `assert_node_script(script, ends_itself=True)`
checks in a provider's own tests that a boot script can, a cloud machine's or a container's. The groups are `shape`, `connect`, `lifecycle`, `check`, `errors`, `settings`,
`storage`, `catalog`, `deployments`, `dns` and `routes`; `skip` leaves any out. It is
also a command: `python -m tlc_plugin_sdk.infrastructure.testing <plugin_dir> [options]`.

`connection_headers(binding, ...)` builds the Connection headers of a request and
`acting_as(binding, ...)` sets the request context for a direct method call; both take `token=` for
an identity token. `FakeProvider` is the SDK's in-memory reference implementation of every
operation (`FakeProvider.require_identity_token()` makes its `KEYLESS` method need a token). The
golden fixtures under `tests/fixtures/contract/` in this repository are the wire form of every type,
each `{type, route, example}`, emitted by `FakeProvider`.

### Provider view declarations

`FormField.href` carries a help link, including one converted from a settings field.
`HostIdentity.principal` identifies the host for grant setup; `matches` only scopes Connections.
Each `AccessMethod.asks_locations` explicitly chooses whether its form asks for storage locations.
`NodeCapabilities.type_label` and `location_label` supply the words used by node forms.
