# 3lc-compute-plugin-sdk

[![PyPI](https://img.shields.io/pypi/v/3lc-compute-plugin-sdk)](https://pypi.org/project/3lc-compute-plugin-sdk/)
[![Docs](https://img.shields.io/badge/docs-3lc--ai.github.io-blue)](https://3lc-ai.github.io/3lc-compute-plugin-sdk/)
[![Try it](https://img.shields.io/badge/try%20it-use%20the%20plugin%20template-brightgreen)](https://github.com/3lc-ai/3lc-compute-plugin-template/generate)

Plugins are how you extend the [3LC Hub](https://docs.3lc.ai/3lc/latest/hub/index.html) —
your own importers, exporters, training jobs, and data tools, appearing in the Hub right
next to the built-ins. This SDK is everything a plugin needs: one small Python package to
program against, while the Hub takes care of discovery, isolation, serving, and job
orchestration.

```bash
pip install 3lc-compute-plugin-sdk          # import name: tlc_plugin_sdk
```

> **Distribution `3lc-compute-plugin-sdk` · import `tlc_plugin_sdk`.**

**PyPI carries the 0.4 contract line until Hub 1.2 ships.** The 0.9 line this README and the
guide describe (the plugin hierarchy, infrastructure plugins on generation 2 of the provider
contract, Connections, the harness and the lint) is the contract the Hub and Compute Service 1.4
implement. The 0.8 line, on the `0.8` branch, is the one the Hub and Compute Service 1.3 implement,
and the 0.7 line, on the `0.7` branch, the one 1.2 implements; each is released to PyPI with them. Until its release each line is published only to the 3LC
staging index, so a plain `pip install` gets a 0.4 SDK without it — see
[Snapshot builds](#snapshot-builds) for installing a snapshot.

## What it gives you

- **The plugin hierarchy** — `HubPlugin` is the root base class (UI fragment, optional
  `compute`, custom routes, shutdown). You subclass one of its two children:
  - **`ComputePlugin`** for importers, exporters, training and data tools: put the page in
    `ui.html` beside the class, and implement `run_job` for long-running work (and `compute` if
    you expose a synchronous endpoint); lifecycle hooks ship as safe defaults.
  - **`InfrastructurePlugin`** (`tlc_plugin_sdk.infrastructure`, manifest `kind =
    "infrastructure"`) for providers that let 3LC into a cloud account: typed capabilities plus
    opt-in groups for nodes, deployments, storage, catalogs and DNS, specified in
    `docs/provider-contract.md`.

  There is no `register()` to call — a plugin's metadata lives in its `plugin.toml` manifest (or
  a `[tool.tlc-compute]` table in `pyproject.toml`), and the Hub discovers it from there.
- **`JobContext`** — the surface a long-running job programs against: `progress` / `metric` /
  `log` / `result` for the generic job panel, `emit` for your plugin's own rich UI, and
  cooperative `cancelled`.
- **The worker** (`python -m tlc_plugin_sdk.worker`) — serves your plugin's Litestar route
  handlers + the generic reserved routes as an ASGI app, out-of-process in the plugin's
  own venv.
- **`tlc_plugin_sdk.shared.*`** — batteries the heavy plugins share: URL-alias registration,
  config storage and the preset bar, the data-source picker, the generic-job helpers,
  image/label/modality utilities, script injection.
- **`tlc_plugin_sdk.harness`** — a plugin's routes, `/compute` and `/ui` called in-process,
  without a compute service: the way a plugin's tests run.
- **`tlc_plugin_sdk.lint`** — a UI fragment checked against the Hub's styling conventions
  (`python -m tlc_plugin_sdk.lint src/`).

Start from the [plugin template](https://github.com/3lc-ai/3lc-compute-plugin-template) (a
GitHub template repository) and read the
[example plugin](https://github.com/3lc-ai/3lc-compute-plugin-example), a runnable tour of
the whole contract with tests.

## Quickstart

See **[`docs/plugin-guide.md`](docs/plugin-guide.md)** for the full author guide (manifest
format, custom routes, the job model, UI fragment, checklist).

## The contract version

`tlc_plugin_sdk.SDK_CONTRACT_VERSION` is this package's own version — one source of truth, one
contract axis (both the Python and the browser surface). A plugin pins the SDK
(`3lc-compute-plugin-sdk>=X,<Y`); the compute service and frontend implement a range and compare
compatibility on `MAJOR.MINOR`. Versions are SemVer; see **Status** below for the 0.x stability
stance.

`MAJOR.MINOR` is not the whole check. Request models drop keys they do not know, so a plugin
whose SDK predates a field the host sends would answer as if it was never sent. The host
therefore keeps a per-feature SDK floor, compares it against the SDK version the plugin's worker
reports, and refuses a request that needs a newer SDK with a sentence naming the plugin, its SDK
version and the floor (the plugin card shows the same sentence). At Compute 1.2 that table is empty — every
field the host sends exists on the whole 0.7 line — so the mechanism waits for a later release.

## How it fits

This SDK sits at the root of the plugin dependency graph. Its dependencies are `uvicorn`,
`litestar`, and the `3lc` data plane (`3lc[pandas]`) — so installing the SDK is all a plugin needs
to use `tlc` and the `shared.*` helpers built on it. All three are imported lazily; `import
tlc_plugin_sdk` stays cheap. It **never** depends on the compute service itself or on any plugin.
A plugin built against `tlc_plugin_sdk` alone is therefore portable across service versions and
runs in its own isolated environment.

## Status

**0.9 is the current contract line — the one the Hub and Compute Service 1.4 implement. 0.8 is the line the Hub and Compute Service 1.3 implement, with generation 2 of the infrastructure provider contract, and 0.7 the line 1.2 implements.** Within 0.x the contract still evolves — mostly additively,
but a coordinated breaking change may land on a MINOR bump while the fleet re-pins in lockstep (0.3
did: `JobContext.result` took a positional `url`, and the `PY_CONTRACT`/`JS_CONTRACT` axes
collapsed into `SDK_CONTRACT_VERSION`). Anything reshaping the core still waits for a major bump. In
the browser bridge, `PLUGIN_API.libs.io` is a stable part of the contract; the other bundled
libs are best-effort (see the guide).

## Snapshot builds

The manual `Release` workflow tests and builds an SDK snapshot. Its default is build-only;
download the wheel and source archive from the workflow artifacts. Select `publish` to upload
them to the private staging index (CloudRepo `prereleases`). The `release` environment needs
the `CLOUDREPO_USERNAME` / `CLOUDREPO_PASSWORD` secrets for publishing.

Snapshots are pre-releases numbered `X.Y.Z.devN`, where `X.Y.Z` is the version in
`pyproject.toml` and `N` is the workflow's run number times 100 plus the run attempt, for example
`0.7.0.dev6601`. They sort below the `X.Y.Z` release and above earlier `X.Y.Z.devN` snapshots, and
a re-run gets a version of its own. Being pre-releases, they satisfy a requirement only when it
names a pre-release (`>=0.7.0.dev0`) or the resolver allows pre-releases (uv's `--prerelease allow`),
so a consumer usually pins the exact snapshot (`==0.7.0.dev6601`).
Consumers need authenticated access to that index; a public PyPI release is not required to
test them. A consumer declares it as an explicit uv index named `staging`
(`https://pypi.3lc.ai/repositories/prereleases/`), routes the SDK to it with
`3lc-compute-plugin-sdk = { index = "staging" }` in `[tool.uv.sources]`, and sets only
`UV_INDEX_STAGING_USERNAME` / `UV_INDEX_STAGING_PASSWORD`. Record the exact tested snapshot when validating a group of consumers. A Git source
override in a development checkout does not provide that SDK to users installing a built wheel.

Public releases still use a `vX.Y.Z` tag whose version matches `pyproject.toml`. Snapshots
are never published to PyPI. In source the SDK requires the 3lc line it builds against
(`3lc[pandas]>=3.5.0.dev0`); the release job writes the release floor (`>=3.5.0`) and refuses to
publish until that 3lc version is released on PyPI, so release 3lc first and push the SDK tag only
once its PyPI upload has finished. Right after that upload PyPI can still answer 404 from its cache;
rerun the job then. Before tagging, drop the staging source for 3lc from `[tool.uv.sources]` and
relock, so the release is tested with the released 3lc; the release job refuses a `uv.lock` that
takes 3lc from another index. After the tag, raise `version` in `pyproject.toml` on `main`: a
snapshot run refuses a version that is already tagged, since its `X.Y.Z.devN` would sort below the
release. The steps are listed at the top of `.github/workflows/release.yml`.

## Isolated browser runtime

For framed hosts (SDK 0.7.0 and later), follow the [browser runtime guide](docs/browser-runtime.md) and [agent instructions](docs/agent-guide.md).
The framed runtime supersedes legacy inline/global browser examples in this document.
