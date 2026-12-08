# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
# The script's lines are kept whole.
# ruff: noqa: E501
"""The pieces every boot script shares: the deployment's (:mod:`.deployment_boot`) and the node's (:mod:`.node_boot`).

A boot script runs once on a fresh machine, unattended, and reports what it does as ``3LC_BOOT <stage>`` lines on
a channel the provider reads back (the machine's console, or the output of the command that ran it). The pieces
here make every such script fail the same way: under ``set -e -o pipefail``, any failed command ends the script
with ``3LC_BOOT failed: <stage> (exit <code>)`` and the redacted tail of its log as ``3LC_BOOT_LOG`` lines.

Standard library only, and no import of the rest of the SDK at run time.
"""

from __future__ import annotations

import dataclasses
import re
import shlex
from typing import TYPE_CHECKING, Literal

from tlc_plugin_sdk.infrastructure.errors import InvalidRequest, scrub

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from tlc_plugin_sdk.infrastructure.types import NodeStateResponse

__all__ = [
    "AGENT_WHEEL_URLS_ENV",
    "CORE_SPEC_ENV",
    "INDEX_STRATEGY",
    "NODE_INDEX_PREFIX",
    "REDACT_FUNCTION",
    "SYSTEM_PACKAGES",
    "UV_VERSION",
    "VERIFY_WHEEL_FUNCTION",
    "WHEEL_DIGEST_MARK",
    "BootProgress",
    "InvalidBootInput",
    "apply_boot_progress",
    "apt_block",
    "core_spec",
    "env_key",
    "index_install_flags",
    "pin_wheel",
    "pinned_wheel",
    "preamble",
    "read_boot_lines",
    "script_size",
    "uv_install_block",
    "wheel_directives",
    "wheels_block",
]


class InvalidBootInput(InvalidRequest, ValueError):
    """A value that cannot go into a boot script; the message says what to change.

    The values come from the request, so it is an :class:`InvalidRequest`: a route answers 400
    ``invalid_request`` with the sentence.
    """


# ── environment ──────────────────────────────────────────────────────────────

_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def env_key(key: str) -> str:
    """An environment variable name: letters, digits and underscores, not starting with a digit.

    Raises:
        InvalidBootInput: When ``key`` is not such a name.
    """
    text = str(key)
    if not _ENV_KEY_RE.fullmatch(text):
        msg = f"'{text}' is not a valid environment variable name: use letters, digits and underscores"
        raise InvalidBootInput(msg)
    return text


def env_value(key: str, value: str) -> str:
    """An environment value that fits on one line of an environment file.

    Raises:
        InvalidBootInput: When the value holds a line break or a NUL character.
    """
    text = str(value)
    if any(ch in text for ch in ("\n", "\r", "\0")):
        msg = f"The value of {key} contains a line break or a NUL character, which cannot go into the instance's environment"
        raise InvalidBootInput(msg)
    return text


# ── wheels ───────────────────────────────────────────────────────────────────

#: What joins a wheel's storage URL to the SHA-256 of the file the host built: ``<url>#sha256=<hex>``.
#: A wheel address always carries one. The wheel is installed as root on the machine, and whoever
#: can write the storage it is downloaded from could otherwise replace it.
WHEEL_DIGEST_MARK = "#sha256="
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

#: ``verify_wheel <file> <sha256>``: ends the boot, with a ``3LC_BOOT`` line, when the downloaded file
#: is not the one the host built. Never a reason to install from the index instead: a file that
#: differs was replaced or corrupted, and the index would hide it. Needs the script's ``report``.
VERIFY_WHEEL_FUNCTION = """verify_wheel() {
  local got
  got=$(sha256sum "$1" | cut -d' ' -f1)
  if [ "$got" != "$2" ]; then
    echo "wheel ${1##*/} is not the file the host built: sha256 $got, expected $2"
    report "failed: wheel ${1##*/} is not the file the host built (sha256 $got, expected $2)"
    exit 1
  fi
}"""


def pin_wheel(url: str, sha256: str) -> str:
    """``url`` with the digest of the file it must hold: ``<url>#sha256=<hex>``.

    Raises:
        InvalidBootInput: When ``sha256`` is not 64 hex characters.
    """
    digest = sha256.strip().lower()
    if not _SHA256_RE.match(digest):
        msg = "A wheel's digest is the 64 hex characters of its SHA-256"
        raise InvalidBootInput(msg)
    return f"{url}{WHEEL_DIGEST_MARK}{digest}"


def pinned_wheel(address: str) -> tuple[str, str]:
    """The URL and the SHA-256 a wheel address names.

    Raises:
        InvalidBootInput: When the address carries no ``#sha256=<hex>`` or a malformed one.
    """
    url, mark, digest = address.strip().rpartition(WHEEL_DIGEST_MARK)
    digest = digest.lower()
    if not mark or not url or not _SHA256_RE.match(digest):
        name = address.strip().split("#", 1)[0].rsplit("/", 1)[-1][:120]
        msg = (
            f"The wheel {name!r} has no digest: a wheel address ends in {WHEEL_DIGEST_MARK}<the SHA-256 of the "
            "file>, so the machine can tell the file it downloads is the one that was built"
        )
        raise InvalidBootInput(msg)
    return url, digest


def wheels_block(urls: Sequence[str], download_command: str, *, label: str, fallback: Sequence[str] | None) -> str:
    """Shell that downloads ``urls`` into a temp directory and sets the array ``INSTALL`` to the wheel files.

    ``download_command`` is shell that downloads the URL ``$1`` into the directory ``$2``; it runs as the
    body of a function. Each URL gets three tries. When one still fails, ``fallback`` decides: ``None``
    ends the boot in the stage ``downloading <label>``; a list sets ``INSTALL`` to it instead (the index
    requirements to install in place of the wheels), with a ``3LC_BOOT`` line saying so. A file that
    arrives with another digest than its address names always ends the boot (:data:`VERIFY_WHEEL_FUNCTION`).

    Raises:
        InvalidBootInput: When an address carries no digest, or there is no download command.
    """
    if not re.fullmatch(r"[a-z][a-z ]*", label):
        msg = f"{label[:40]!r} is not a stage label: lowercase words"
        raise InvalidBootInput(msg)
    if not download_command.strip():
        msg = "Wheel URLs need the command that downloads them with the machine's identity"
        raise InvalidBootInput(msg)
    pins = [pinned_wheel(address) for address in urls]
    quoted = " ".join(shlex.quote(f"{digest} {url}") for url, digest in pins)
    if fallback is None:
        unavailable = f'  echo "{label}: a download failed after three tries"\n  false\n'
    else:
        instead = " ".join(shlex.quote(spec) for spec in fallback)
        unavailable = f'  report "{label} unavailable: installing from the index"\n  INSTALL=({instead})\n'
    return f"""fetch_wheel() {{ {download_command.strip()}; }}
{VERIFY_WHEEL_FUNCTION}
stage="downloading {label}"
report "$stage"
wheel_dir=$(mktemp -d)
wheels_ok=1
for pin in {quoted}; do
  url=${{pin#* }}
  fetched=0
  for attempt in 1 2 3; do
    if fetch_wheel "$url" "$wheel_dir/"; then fetched=1; break; fi
    sleep $((attempt * 2))
  done
  if [ "$fetched" != 1 ]; then wheels_ok=0; break; fi
  verify_wheel "$wheel_dir/${{url##*/}}" "${{pin%% *}}"
done
if [ "$wheels_ok" = 1 ] && compgen -G "$wheel_dir/*.whl" >/dev/null; then
  INSTALL=("$wheel_dir"/*.whl)
else
{unavailable}fi
"""


# ── requirements ─────────────────────────────────────────────────────────────

_VERSION_OP = r"(?:===|==|!=|~=|<=|>=|<|>)"
_VERSION = r"[A-Za-z0-9.*+!_-]+"
_REQUIREMENT_RE = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"  # distribution name
    r"(?:\[[A-Za-z0-9._,\s-]*\])?"  # extras
    rf"(?:\s*{_VERSION_OP}\s*{_VERSION}(?:\s*,\s*{_VERSION_OP}\s*{_VERSION})*)?"  # version specifiers
)
_HTTPS_URL_RE = re.compile(r"https://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+")


def requirement_spec(spec: str) -> str:
    """``spec`` stripped, when it is a package requirement (name, extras, version specifiers) or an https URL.

    Anything else is refused before it reaches ``uv pip install``, where a value starting with ``-`` would be
    read as an option.

    Raises:
        InvalidBootInput: When ``spec`` is empty, or neither a requirement nor an https URL.
    """
    text = str(spec or "").strip()
    if _REQUIREMENT_RE.fullmatch(text) or _HTTPS_URL_RE.fullmatch(text):
        return text
    msg = (
        f"The install spec {text[:80]!r} is not a package requirement or an https:// URL. Enter a package name "
        "with an optional version (for example 3lc-compute==1.2) or an https:// link to a wheel"
    )
    raise InvalidBootInput(msg)


# ── package indexes ──────────────────────────────────────────────────────────

# The uv release a boot script installs. Pinned: the installer is fetched over the network and runs as root.
# It must admit a pre-release that only a dependency's floor names (a staged ``3lc-compute`` requiring
# ``3lc-compute-plugin-sdk>=X.Y.0.dev0``), which uv 0.8 refuses.
UV_VERSION = "0.13.10"

#: The prefix of the create request's ``env`` entries that name an extra package index and its read credentials:
#: ``TLC_NODE_PIP_INDEX_URLS``, and ``TLC_NODE_PIP_INDEX_<NAME>_URL`` / ``_USERNAME`` / ``_PASSWORD``.
NODE_INDEX_PREFIX = "TLC_NODE_PIP_INDEX_"
_NODE_INDEX_URL_RE = re.compile(rf"^{NODE_INDEX_PREFIX}([A-Z0-9_]+)_URL$")
INDEX_STRATEGY = "unsafe-first-match"  # the host's own: every index is searched, not just the first that answers
#: The create request's ``env`` entry naming the core to install beside ``3lc-compute``: the launching host's own
#: build or line. The host sends it with the staging index, where the newest core may be another line's (a ``3.6``
#: dev wheel above the host's ``3.5`` beta) and a staged ``3lc-compute`` may floor a core that has no release yet,
#: which uv admits only when a direct requirement names it. A directive for the boot script: it never reaches the
#: machine's environment.
CORE_SPEC_ENV = "TLC_NODE_CORE_SPEC"
_CORE_SPEC_RE = re.compile(r"3lc\s*(?:==|>=|~=)\s*[0-9A-Za-z.]+(?:\s*,\s*(?:<|<=|!=)\s*[0-9A-Za-z.]+)*")


def core_spec(env: dict[str, str], *, default: str) -> str:
    """The ``3lc`` requirement to install beside ``3lc-compute``: the host's (:data:`CORE_SPEC_ENV`), else ``default``.

    Raises:
        InvalidBootInput: The host sent something that is not a requirement on ``3lc``.
    """
    spec = env.get(CORE_SPEC_ENV, "").strip()
    if not spec:
        return default
    if not _CORE_SPEC_RE.fullmatch(spec):
        msg = f"{CORE_SPEC_ENV} must be a version requirement on 3lc"
        raise InvalidBootInput(msg)
    return spec


def index_install_flags(env: dict[str, str], *, inline_credentials: bool = False) -> tuple[str, str]:
    """The uv index flags for the node's extra indexes, and the exports that authenticate them.

    Mirrors what the node agent does for its own installs: each URL in ``TLC_NODE_PIP_INDEX_URLS``
    (comma-separated) is an extra index searched before PyPI under :data:`INDEX_STRATEGY`. A URL
    the host sent credentials for (``TLC_NODE_PIP_INDEX_<NAME>_URL`` naming it, with ``_USERNAME``
    and ``_PASSWORD``) becomes uv's named ``--index <name>=<url>``, which uv authenticates from
    ``UV_INDEX_<NAME>_USERNAME`` / ``_PASSWORD``; the export lines set those from the
    ``TLC_NODE_PIP_INDEX_<NAME>_*`` variables already in the script's environment, so no credential
    value is written a second time and none ever rides a URL or a command line. A script whose shell
    does not hold those variables asks for ``inline_credentials`` and gets the values, shell-quoted,
    in the export lines instead.

    Returns:
        ``(flags, exports)``: the flags to splice into the ``uv pip install`` line (``""`` without
        indexes) and the ``export UV_INDEX_…`` lines (``""`` without credentials).
    """
    urls = [url.strip() for url in env.get("TLC_NODE_PIP_INDEX_URLS", "").split(",") if url.strip()]
    if not urls:
        return "", ""
    credentialed: dict[str, str] = {}  # url -> NAME
    for key, value in env.items():
        match = _NODE_INDEX_URL_RE.match(key)
        if not match:
            continue
        name = match.group(1)
        username = env.get(f"{NODE_INDEX_PREFIX}{name}_USERNAME", "")
        password = env.get(f"{NODE_INDEX_PREFIX}{name}_PASSWORD", "")
        if value.strip() and username and password:
            credentialed[value.strip()] = name
    flags = [f"--index-strategy {INDEX_STRATEGY}"]
    exports: list[str] = []
    for url in urls:
        name = credentialed.get(url)
        if name is None:
            flags.append(f"--extra-index-url {shlex.quote(url)}")
            continue
        flags.append(f"--index {shlex.quote(f'{name.lower()}={url}')}")
        for field in ("USERNAME", "PASSWORD"):
            source = f"{NODE_INDEX_PREFIX}{name}_{field}"
            value = shlex.quote(env[source]) if inline_credentials else f'"${source}"'
            exports.append(f"export UV_INDEX_{name}_{field}={value}")
    return " ".join(flags), "\n".join(exports)


# ── masking ──────────────────────────────────────────────────────────────────


def _any_case(word: str) -> str:
    return "".join(f"[{c.upper()}{c.lower()}]" for c in word)


# A name that says its value is a secret, in any case. Spelled out per letter: the script runs
# wherever ``sed -E`` does, with no case-insensitive flag.
_SECRET_NAME = "(" + "|".join(_any_case(w) for w in ("key", "token", "secret", "password", "credential")) + ")"
# A single quote inside the single-quoted sed programs below.
_Q = "'\"'\"'"

#: Shell function ``redact``: a filter that masks secrets in log lines before they reach the console.
#: Every boot script pipes what it prints of a log through it. In order: a service key of any length
#: (``tlc_svc_…``), a 3LC token of any other kind (``tlc_<kind>_…`` with twelve characters or more after the
#: kind: a bootstrap token, a personal key), the password in a URL's ``user:password@``, a ``Bearer`` value,
#: a quoted ``"…key…": "value"`` pair (JSON, or a Python repr), a ``NAME_WITH_KEY=value`` assignment,
#: a ``Name-With-Key: value`` header, a ``--name-with-key value`` option,
#: and a run of 24 or more base64, hex or URL-safe characters within two words after a name that says secret. The
#: names are ``key``, ``token``, ``secret``, ``password`` and ``credential``, anywhere in a name.
REDACT_FUNCTION = (
    r"""redact() {
  sed -E -e 's/tlc_svc_[A-Za-z0-9_-]+/tlc_svc_REDACTED/g' \
    -e 's/(tlc_[A-Za-z0-9]+_)[A-Za-z0-9_-]{12,}/\1REDACTED/g' \
    -e 's/(:\/\/[^\/[:space:]:@]*:)[^\/[:space:]@]+@/\1REDACTED@/g' \
    -e 's/(@BEARER@ +)[A-Za-z0-9._~+\/=-]+/\1REDACTED/g' \
    -e 's/(["@Q@][A-Za-z0-9_.-]*@NAME@[A-Za-z0-9_.-]*["@Q@] *: *["@Q@])[^"@Q@]*/\1REDACTED/g' \
    -e 's/([A-Za-z0-9_]*@NAME@[A-Za-z0-9_]*=)[^[:space:]]*/\1REDACTED/g' \
    -e 's/([A-Za-z0-9_-]*@NAME@[A-Za-z0-9_-]*: +)[^[:space:]]+/\1REDACTED/g' \
    -e 's/(--[A-Za-z0-9_-]*@NAME@[A-Za-z0-9_-]* +)[^[:space:]-][^[:space:]]*/\1REDACTED/g' \
    -e 's/(@NAME@[^[:space:]]*( +[A-Za-z]+){0,2}[ :=]+["@Q@]?)[A-Za-z0-9+\/=_-]{24,}/\1REDACTED/g'
}
"""
    .replace("@BEARER@", _any_case("bearer"))
    .replace("@NAME@", _SECRET_NAME)
    .replace("@Q@", _Q)
)


# ── the script's frame ───────────────────────────────────────────────────────

_UNSAFE_PATH = re.compile(r"[\"`\\\n\r\0]|\$\(")


def shell_path(path: str) -> str:
    """``path`` in double quotes, so the script expands ``$HOME`` in it and splits nothing.

    Raises:
        InvalidBootInput: When the path holds a quote, a backtick, a backslash, a line break or ``$(``.
    """
    if not path or _UNSAFE_PATH.search(path):
        msg = f"{path[:80]!r} cannot be a path in a boot script"
        raise InvalidBootInput(msg)
    return f'"{path}"'


def preamble(*, log_file: str, progress: Literal["console", "stdout"], home: str = "", on_failure: str = "") -> str:
    """The script's first lines: strict mode, its log, ``report``, ``redact``, and the failure report.

    ``report <text>`` writes ``3LC_BOOT <text>`` to the progress channel: the machine's console, or the
    standard output the script started with. Everything else the script prints goes to ``log_file``
    (appended to; ``""`` keeps it on standard output). The script runs under ``set -e -o pipefail``: any
    command that fails outside a condition, in a pipeline too, ends it, and on its way out it reports
    ``failed: $stage (exit <code>)`` and the redacted last lines of its log as ``3LC_BOOT_LOG`` lines;
    a script ended by ``SIGTERM`` reports the same, with exit 143. A script that sets ``stage`` before each step therefore says where it stopped; one that has already
    quoted a more telling log (the agent's) sets ``boot_log_quoted=1`` to leave its own out. ``home`` is exported
    as ``HOME`` when given (a cloud's first boot runs without one). ``on_failure`` is shell lines the script
    runs last on its way out of a failure, once it has reported it.
    """
    out = "> /dev/console" if progress == "console" else ">&3"
    lines = ["#!/bin/bash", "set -e -o pipefail"]
    if home:
        lines.append(f"export HOME={shell_path(home)}")
    if progress == "stdout":
        lines.append("exec 3>&1")
    tail = ""
    if log_file:
        log = shell_path(log_file)
        directory = log_file.rsplit("/", 1)[0] or "/"
        lines += [
            f"(umask 077 && mkdir -p {shell_path(directory)})",
            f"touch {log} && chmod 600 {log}",
            f"exec >> {log} 2>&1",
        ]
        tail = (
            '  if [ -z "$boot_log_quoted" ]; then\n'
            f"    tail -n 30 {log} | redact | cut -c1-200 | sed 's/^/3LC_BOOT_LOG /' {out} || true\n"
            "  fi\n"
        )
    lines += [
        "stage=initializing",
        "boot_log_quoted=",
        "trap 'exit 143' TERM",
        f"report() {{ printf '3LC_BOOT %s\\n' \"$1\" {out}; }}",
    ]
    return (
        "\n".join(lines)
        + "\n"
        + REDACT_FUNCTION
        + f"""boot_exit() {{
  local code=$?
  if [ "$code" = 0 ]; then return 0; fi
  report "failed: $stage (exit $code)"
{tail}{snippet(on_failure)}}}
trap boot_exit EXIT
"""
    )


def uv_install_block(uv_dir: str) -> str:
    """Shell that installs the pinned uv (:data:`UV_VERSION`) into ``uv_dir`` and puts it first on ``PATH``.

    A uv of that version already there is kept. The installer comes over HTTPS only, with bounded waits
    and retries, and a download that fails fails the boot in the stage ``installing uv`` rather than
    leaving the script without uv; so does an installer that ends without ``<uv_dir>/uv``, and a machine
    without ``curl``, which the installer needs. Whatever uv the machine has elsewhere is never used.
    """
    directory = shell_path(uv_dir)
    uv = shell_path(f"{uv_dir}/uv")
    return f"""stage="installing uv"
report "$stage"
if [ "$({uv} --version 2>/dev/null | cut -d' ' -f2)" != {UV_VERSION} ]; then
  if ! command -v curl >/dev/null 2>&1; then
    echo "curl is not on this machine, and uv's installer needs it"
    false
  fi
  curl --proto '=https' --tlsv1.2 -LsSf --connect-timeout 15 --max-time 120 --retry 3 --retry-connrefused \\
    https://astral.sh/uv/{UV_VERSION}/install.sh | env UV_UNMANAGED_INSTALL={directory} sh
fi
if [ ! -x {uv} ]; then
  echo "uv is not at {uv_dir}/uv after its installer ran"
  false
fi
export PATH={shell_path(uv_dir + ":$PATH")}
"""


#: What a Python package built from source and the common imaging wheels need on Ubuntu: compilers and
#: Python headers (a dependency that ships no Linux wheel), and ``libgl1`` + ``libglib2.0-0``, which OpenCV's
#: wheel loads even headless. ``a|b`` is one package under either name: Ubuntu 24.04 renamed
#: ``libglib2.0-0`` to ``libglib2.0-0t64`` and keeps the old name as an alias apt installs from.
SYSTEM_PACKAGES = (
    "curl",
    "ca-certificates",
    "build-essential",
    "python3-dev",
    "libgl1",
    "libglib2.0-0|libglib2.0-0t64",
)
_PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9.+-]*(\|[a-z0-9][a-z0-9.+-]*)*$")


def apt_block(packages: Sequence[str], *, update_s: int = 120, install_s: int = 900) -> str:
    """Shell that defines ``$APT`` (apt with bounded waits) and installs ``packages`` unless all are there.

    Best effort: it never fails the boot. A package is there when ``dpkg-query`` says it is installed under
    any of its names (``a|b``); one that is missing is installed under its first name. A machine whose
    image has every package skips apt altogether; otherwise one index update of at most ``update_s``
    seconds, tried twice, then one install of at most ``install_s``. What apt prints goes to the script's own
    output (its log). ``$APT`` stays defined for later lines.

    Raises:
        InvalidBootInput: When a package name is not one.
    """
    for package in packages:
        if not _PACKAGE_RE.fullmatch(package):
            msg = f"{package[:80]!r} is not a package name"
            raise InvalidBootInput(msg)
    names = " ".join(shlex.quote(name) for name in packages)
    return f"""export DEBIAN_FRONTEND=noninteractive
APT="apt-get -o Acquire::http::Timeout=10 -o Acquire::https::Timeout=10 -o Acquire::Retries=1 -o Acquire::Languages=none -o DPkg::Lock::Timeout=120"
missing=""
for package in {names}; do
  present=0
  for name in ${{package//|/ }}; do
    dpkg-query -W -f='${{Status}}' "$name" 2>/dev/null | grep -q 'ok installed' && present=1
  done
  [ "$present" = 1 ] || missing="$missing ${{package%%|*}}"
done
if [ -n "$missing" ]; then
  echo "apt: installing$missing"
  if ! timeout {int(update_s)} $APT update -y; then
    echo "apt: update did not finish in {int(update_s)}s; trying once more"
    timeout {int(update_s)} $APT update -y || true
  fi
  timeout {int(install_s)} $APT install -y $missing || echo "apt: install did not complete"
fi
"""


def snippet(text: str) -> str:
    """A provider's shell lines, ending in exactly one newline; ``""`` stays empty."""
    return text.rstrip("\n") + "\n" if text.strip() else ""


# ── reading the progress back ────────────────────────────────────────────────

_LOG_CAP = 600


@dataclasses.dataclass(frozen=True)
class BootProgress:
    """What a boot script said about itself, read from its console or output.

    Attributes:
        history: The known stages reached, in the order first reached.
        stage: The last known stage reached; ``""`` before the script reported one.
        failed: Whether the script failed.
        failed_stage: The known stage it failed in; ``""`` unless it failed in one.
        exit_code: The failed command's exit code; ``None`` unless it failed.
        gpus: What ``nvidia-smi`` named, one entry per GPU.
        log: The redacted last lines of the script's or the agent's log, printed when it failed.
        journals: Per service unit, the redacted journal lines of its newest dump
            (``3LC_JOURNAL_BEGIN`` … ``3LC_JOURNAL_END``). A failure is told with them in place of the log.
    """

    history: tuple[str, ...] = ()
    stage: str = ""
    failed: bool = False
    failed_stage: str = ""
    exit_code: int | None = None
    gpus: tuple[str, ...] = ()
    log: tuple[str, ...] = ()
    journals: tuple[tuple[str, tuple[str, ...]], ...] = ()

    @property
    def detail(self) -> str:
        """The current stage or the failure, in a sentence, with the end of the log of a failure (bounded)."""
        if self.failed:
            where = f" while {self.failed_stage}" if self.failed_stage else ""
            detail = f"The boot script failed{where} (exit {self.exit_code})."
            if self.journals:
                return f"{detail} {self.journal_detail}"
            tail = ""
            for entry in reversed(self.log):
                if len(tail) + len(entry) + 3 > _LOG_CAP:
                    break
                tail = entry if not tail else f"{entry} | {tail}"
            return f"{detail} Log: {tail}" if tail else detail
        if not self.stage:
            return "Waiting for the boot script."
        detail = self.stage[0].upper() + self.stage[1:] + "."
        return detail + (" GPU: " + ", ".join(self.gpus) + "." if self.gpus else "")

    @property
    def journal_detail(self) -> str:
        """Bounded sentences from each service's latest journal dump."""
        sentences: list[str] = []
        labels = {"3lc-object-service": "Object Service", "3lc-compute": "Compute Service"}
        remaining = _LOG_CAP
        for unit, lines in self.journals:
            label = labels.get(unit, unit)
            prefix = f"{label}'s journal: "
            if remaining <= len(prefix) + 4:
                break
            tail = " | ".join(lines)[-(remaining - len(prefix) - 2) :]
            sentence = f"{prefix}{tail}." if tail else f"{label} logged nothing."
            if len(sentence) <= remaining:
                sentences.append(sentence)
                remaining -= len(sentence) + 1
        return " ".join(sentences)


def read_boot_lines(
    text: str, stages: Sequence[str], *, secrets: Iterable[str] = (), journals_from: str = ""
) -> BootProgress:
    """A boot script's progress from the text its ``3LC_BOOT`` lines went to, recognising ``stages``.

    Only stage names from ``stages``, GPU names and the script's quoted log and journal lines are kept;
    anything else a line carries is left out. A script that starts again (``initializing`` after other
    lines, a container restarted) starts the reading afresh.

    ``journals_from`` is the stage of ``stages`` that starts the services whose journals the console
    carries. Journals are kept only when the script reached that stage or a later one, or failed in one:
    a boot that failed before it has the script's log to explain it, and a journal line on its console says
    nothing about that failure. Without it every journal is kept.
    """
    text = scrub(text, secrets)
    history: list[str] = []
    gpus: list[str] = []
    log: list[str] = []
    journals: dict[str, list[str]] = {}
    stage, failed_stage, exit_code = "", "", None
    for line in text.splitlines():
        if "3LC_BOOT_LOG " in line:
            log.append(line.split("3LC_BOOT_LOG ", 1)[1].strip()[:1000])
            log = log[-40:]
            continue
        if "3LC_JOURNAL_BEGIN " in line:
            unit = (line.split("3LC_JOURNAL_BEGIN ", 1)[1].split() or [""])[0]
            if re.fullmatch(r"[A-Za-z0-9_.@-]{1,100}", unit) and (unit in journals or len(journals) < 16):
                journals[unit] = []
            continue
        if "3LC_JOURNAL_END " in line:
            continue
        if "3LC_JOURNAL " in line:
            unit, _, entry = line.split("3LC_JOURNAL ", 1)[1].partition(" ")
            if unit in journals and entry.strip():
                journals[unit].append(entry.strip()[:1000])
                journals[unit] = journals[unit][-40:]
            continue
        if "3LC_BOOT " not in line:
            continue
        value = line.split("3LC_BOOT ", 1)[1].strip()
        if value == "initializing" and (history or exit_code is not None):
            history, gpus, log, journals = [], [], [], {}
            stage, failed_stage, exit_code = "", "", None
        if value.startswith("gpu: "):
            name = re.sub(r"[^\w .,()/+-]", "", value[5:])[:80].strip()
            if name and name not in gpus:
                gpus.append(name)
            continue
        failure = re.fullmatch(r"failed: (.+?) \(exit ([0-9]+)\)", value)
        named = failure.group(1) if failure else value
        known = next((item for item in stages if named == item or named.startswith(item + " ")), "")
        if failure:
            failed_stage, exit_code = known, int(failure.group(2))
        elif known:
            stage = known
            if known not in history:
                history.append(known)
    failed = exit_code is not None
    if journals_from in stages:
        since = stages[list(stages).index(journals_from) :]
        if not any(reached in since for reached in (*history, failed_stage)):
            journals = {}
    return BootProgress(
        history=tuple(history),
        stage=stage,
        failed=failed,
        failed_stage=failed_stage,
        exit_code=exit_code,
        gpus=tuple(gpus),
        log=tuple(log) if failed else (),
        journals=tuple((unit, tuple(lines)) for unit, lines in journals.items()),
    )


def apply_boot_progress(state: NodeStateResponse, progress: BootProgress) -> NodeStateResponse:
    """Return the provider's lifecycle answer with diagnostics from its boot console.

    Lifecycle state, detail, restartability and provider diagnostics remain the provider's decision.
    Deployments and nodes use the same state response contract.
    """
    return dataclasses.replace(
        state,
        bootstrap_history=list(progress.history),
        bootstrap_detail=progress.detail,
        bootstrap_failed=progress.failed,
        bootstrap_stage=progress.failed_stage if progress.failed else progress.stage,
    )


def script_size(script: str, max_bytes: int | None) -> str:
    """Validate a rendered script against its provider channel's UTF-8 byte limit."""
    if max_bytes is not None:
        if max_bytes <= 0:
            msg = "A script byte limit must be positive"
            raise InvalidBootInput(msg)
        size = len(script.encode("utf-8"))
        if size > max_bytes:
            msg = f"The boot script is {size} bytes, over the {max_bytes} its channel takes"
            raise InvalidBootInput(msg)
    return script


#: Digest-pinned wheels selected by the host for a node or deployment boot.
AGENT_WHEEL_URLS_ENV = "TLC_NODE_AGENT_WHEEL_URLS"


def wheel_directives(env: Mapping[str, str]) -> tuple[str, ...]:
    """Validated, deduplicated wheel addresses selected by the environment directive."""
    addresses = tuple(
        dict.fromkeys(part.strip() for part in env.get(AGENT_WHEEL_URLS_ENV, "").split(",") if part.strip())
    )
    for address in addresses:
        pinned_wheel(address)
    return addresses


_URL_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*")

#: What a script reports when the host selected wheels and none of them is installed (:func:`host_wheels`).
_HOST_WHEELS_LEFT_OUT = "host wheels left out: this machine cannot download them"


def checked_schemes(schemes: Sequence[str] | None) -> frozenset[str] | None:
    """The URL schemes a provider's download command fetches, in lower case; ``None`` stays ``None``.

    Raises:
        InvalidBootInput: ``schemes`` is a string or holds what is not a URL scheme.
    """
    if schemes is None:
        return None
    if isinstance(schemes, str) or not all(isinstance(s, str) and _URL_SCHEME.fullmatch(s) for s in schemes):
        msg = "A wheel scheme is a URL scheme such as s3, and wheel_schemes is a list of them"
        raise InvalidBootInput(msg)
    return frozenset(scheme.lower() for scheme in schemes)


def host_wheels(env: Mapping[str, str], *, schemes: Sequence[str] | None) -> tuple[tuple[str, ...], str]:
    """The wheels the host selected that a machine installs, and the script line for when it installs none.

    ``schemes`` is the URL schemes a provider's download command fetches (``["s3"]``); ``None`` takes every
    wheel. The host's wheels are one build, so when any of them is on another scheme the machine could not
    download the whole set: all of them are left out, as if the host had sent none, and the second value is
    the shell line that reports it (``""`` otherwise).

    Raises:
        InvalidBootInput: A wheel address has no digest, or ``schemes`` is a string or holds what is not a
            URL scheme.
    """
    addresses = wheel_directives(env)
    fetched = checked_schemes(schemes)
    if fetched is None or all(address.partition("://")[0].lower() in fetched for address in addresses):
        return addresses, ""
    return (), f'report "{_HOST_WHEELS_LEFT_OUT}"\n'
