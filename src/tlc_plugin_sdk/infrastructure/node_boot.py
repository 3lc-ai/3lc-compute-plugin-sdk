# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The script that turns a fresh machine into a node: install the node agent and start it.

:func:`render_node_script` turns a :class:`~tlc_plugin_sdk.infrastructure.CreateNodeRequest` into bash that
installs ``uv``, a virtualenv and ``3lc-compute`` (the requirement the host sent, else the provider's default),
then starts ``python -m tlc_compute.node_agent``. It reports each stage as a ``3LC_BOOT <stage>`` line
(:data:`NODE_STAGES`) and, when a step fails, ``3LC_BOOT failed: <stage> (exit <code>)`` with the redacted tail
of its log; :func:`read_boot_console` reads that back into a provider's node diagnostics.

Where things go on the machine is a :class:`NodeLayout`: a cloud VM's first boot as root
(:data:`MACHINE`), a container's start command (:data:`CONTAINER`), or an install into a user's own
account that the provider then starts itself (:data:`USER`). What else differs per provider is a
parameter: its additions to the agent's environment, variables it never copies onto a node, the command
that downloads a wheel from its storage with the machine's identity, the command that ends the machine,
files to write, and shell lines of its own before the install and before the agent starts.

The script carries the agent's environment (its token included) unless the layout inherits it: it is the
same trust class as the machine itself, and belongs only in the channel a cloud gives a machine's first boot.

Standard library only, and no import of the rest of the SDK at run time.
"""

from __future__ import annotations

import dataclasses
import math
import re
import shlex
from typing import TYPE_CHECKING, Literal

from tlc_plugin_sdk.infrastructure.boot import (
    CORE_SPEC_ENV,
    SYSTEM_PACKAGES,
    InvalidBootInput,
    apt_block,
    core_spec,
    index_install_flags,
    preamble,
    shell_path,
    snippet,
    uv_install_block,
    wheels_block,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from tlc_plugin_sdk.infrastructure.types import CreateNodeRequest

__all__ = [
    "AGENT_DISTRIBUTION",
    "AGENT_WHEEL_URLS_ENV",
    "CONTAINER",
    "CORE_SPEC_ENV",
    "DIRECTIVES",
    "MACHINE",
    "NODE_PYTHON",
    "NODE_STAGES",
    "USER",
    "BootProgress",
    "NodeLayout",
    "node_environment",
    "read_boot_console",
    "render_node_script",
]

#: The node agent's distribution.
AGENT_DISTRIBUTION = "3lc-compute"
#: The Python the agent's virtualenv is built with.
NODE_PYTHON = "3.12"
#: The create request's ``env`` entry naming agent wheels the host uploaded to project storage, comma-separated,
#: each ``<url>#sha256=<hex>``. The provider passes the ones its download command reaches as ``wheel_urls``.
AGENT_WHEEL_URLS_ENV = "TLC_NODE_AGENT_WHEEL_URLS"
#: Entries of the create request's ``env`` that direct the boot script and never reach the agent's environment.
DIRECTIVES = frozenset({CORE_SPEC_ENV, AGENT_WHEEL_URLS_ENV})

#: Every stage the script reports, in order; ``installing system packages`` only with :attr:`NodeLayout.apt`,
#: ``downloading agent wheels`` only with wheels, ``checking the GPU`` only for a GPU node, and
#: ``node agent started`` only when the script starts the agent in the background and it answers.
NODE_STAGES = (
    "initializing",
    "installing system packages",
    "installing uv",
    "creating Python environment",
    "downloading agent wheels",
    "installing Compute Service",
    "checking the GPU",
    "starting node agent",
    "node agent started",
)

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FILE_EOF = "__3LC_FILE__"
_WHEEL_NAME_RE = re.compile(r"^([A-Za-z0-9_.]+)-[^/]*\.whl$")


@dataclasses.dataclass(frozen=True)
class NodeLayout:
    """Where a node's pieces go on the machine, and how the script runs there.

    Paths may use ``$HOME``; the script expands it.

    Attributes:
        root: The node's own directory: uv in ``<root>/bin``, the terminate script.
        venv: The agent's virtualenv.
        log_file: Where everything the script prints goes; ``""`` leaves it on standard output.
        agent_log: Where the agent's output goes when the script starts it in the background.
        progress: Where ``3LC_BOOT`` lines go: the machine's ``console``, or the script's ``stdout``.
        home: Exported as ``HOME`` when set (a cloud's first boot runs without one).
        start: ``background``: start the agent and wait for it to answer. ``exec``: become the agent (a
            container's main process). ``none``: stop once it is installed; the provider starts it.
        inherit_env: The agent's environment is already in the script's (a container's), so the script
            carries none of its values. Without it, a script that starts the agent exports the environment,
            and one that does not (``start="none"``) carries only the index credentials, for its install.
        keep_venv: Keep an existing virtualenv and upgrade ``3lc-compute`` and ``3lc`` in it, instead of
            building it afresh.
        apt: Install :data:`~tlc_plugin_sdk.infrastructure.boot.SYSTEM_PACKAGES` that are missing.
    """

    root: str
    venv: str
    log_file: str
    agent_log: str
    progress: Literal["console", "stdout"]
    home: str
    start: Literal["background", "exec", "none"]
    inherit_env: bool
    keep_venv: bool
    apt: bool

    def __post_init__(self) -> None:
        for path in (self.root, self.venv, self.log_file, self.agent_log, self.home):
            if path:
                shell_path(path)
        if self.start == "background" and not self.agent_log:
            msg = "A layout that starts the agent in the background needs an agent log"
            raise InvalidBootInput(msg)

    @property
    def uv_dir(self) -> str:
        """Where the script installs uv."""
        return f"{self.root}/bin"

    @property
    def uv(self) -> str:
        """The uv the node agent uses (its ``TLC_COMPUTE_UV``)."""
        return f"{self.uv_dir}/uv"

    @property
    def python(self) -> str:
        """The agent's interpreter."""
        return f"{self.venv}/bin/python"


#: A cloud VM's first boot (user data, custom data), as root: progress on the serial console, the agent started
#: in the background.
MACHINE = NodeLayout(
    root="/opt/3lc-node",
    venv="/opt/3lc-agent",
    log_file="/var/log/3lc-node-agent-boot.log",
    agent_log="/var/log/3lc-node-agent.log",
    progress="console",
    home="/root",
    start="background",
    inherit_env=False,
    keep_venv=False,
    apt=True,
)
#: A container's start command (``bash -lc <script>``): the environment comes with the container, everything
#: goes to its output, and the script becomes the agent.
CONTAINER = NodeLayout(
    root="/opt/3lc-node",
    venv="/opt/3lc-agent",
    log_file="",
    agent_log="",
    progress="stdout",
    home="",
    start="exec",
    inherit_env=True,
    keep_venv=False,
    apt=False,
)
#: An install into a user's own account on a machine of theirs, run again for every node: no root, the
#: virtualenv kept and upgraded, progress on standard output, the agent started by the provider.
USER = NodeLayout(
    root="$HOME/.3lc-node-agent",
    venv="$HOME/.3lc-node-agent/venv",
    log_file="$HOME/.3lc-node-agent/bootstrap.log",
    agent_log="",
    progress="stdout",
    home="",
    start="none",
    inherit_env=False,
    keep_venv=True,
    apt=False,
)


def node_environment(
    request: CreateNodeRequest, *, env: Mapping[str, str] | None = None, drop_env: Sequence[str] = ()
) -> dict[str, str]:
    """The node agent's environment: ``request.env``, its token and idle TTL, then ``env``, less directives.

    ``TLC_NODE_TOKEN`` is ``request.token`` and ``TLC_NODE_IDLE_TTL_S`` is ``request.idle_ttl_s`` in whole
    seconds (1800 when not finite); ``env`` is laid over all of it. :data:`DIRECTIVES` and the names in
    ``drop_env`` are left out. A provider whose platform carries the environment (a container's) passes this
    to it; the script reads the same through :func:`render_node_script`.

    Raises:
        InvalidBootInput: For a name that is not an environment variable's, or a value with a NUL character.
    """
    try:
        ttl = float(request.idle_ttl_s)
    except (TypeError, ValueError):
        ttl = math.nan
    merged = {
        **request.env,
        "TLC_NODE_TOKEN": request.token,
        "TLC_NODE_IDLE_TTL_S": str(int(ttl)) if math.isfinite(ttl) else "1800",
        **(env or {}),
    }
    dropped = DIRECTIVES | set(drop_env)
    kept: dict[str, str] = {}
    for key, value in merged.items():
        if not _ENV_NAME_RE.fullmatch(str(key)):
            msg = f"{str(key)[:80]!r} is not an environment variable name"
            raise InvalidBootInput(msg)
        if "\0" in str(value):
            msg = f"The value of {key} holds a NUL character"
            raise InvalidBootInput(msg)
        if key not in dropped:
            kept[key] = str(value)
    return kept


def _is_agent_wheel(address: str) -> bool:
    """Whether the wheel at ``address`` holds :data:`AGENT_DISTRIBUTION`, by its file name."""
    name = address.split("#", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    match = _WHEEL_NAME_RE.match(name)
    return match is not None and re.sub(r"[-_.]+", "-", match.group(1)).lower() == AGENT_DISTRIBUTION


def _files_block(files: Mapping[str, str]) -> str:
    """Shell that writes each file, readable and executable by its owner only."""
    lines: list[str] = []
    for path, content in files.items():
        if not path.startswith(("/", "$HOME/")):
            msg = f"{path[:80]!r} is not an absolute path"
            raise InvalidBootInput(msg)
        if _FILE_EOF in content.splitlines():
            msg = f"The content of {path[:80]!r} holds the line {_FILE_EOF}"
            raise InvalidBootInput(msg)
        quoted = shell_path(path)
        directory = path.rsplit("/", 1)[0] or "/"
        lines += [
            f"mkdir -p {shell_path(directory)}",
            f"install -m 700 /dev/null {quoted}",
            f"cat > {quoted} <<'{_FILE_EOF}'",
            content.rstrip("\n"),
            _FILE_EOF,
        ]
    return "\n".join(lines) + "\n" if lines else ""


def _gpu_block() -> str:
    return """stage="checking the GPU"
report "$stage"
if gpus=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null) && [ -n "$gpus" ]; then
  while IFS= read -r gpu; do report "gpu: $gpu"; done <<< "$(printf '%s\\n' "$gpus" | head -n 8)"
else
  report "gpu: nvidia-smi sees no GPU"
fi
"""


def _start_block(layout: NodeLayout, host: str, port: int) -> str:
    command = f"{shell_path(layout.python)} -m tlc_compute.node_agent --host {shlex.quote(host)} --port {port}"
    if layout.start == "none":
        return ""
    if layout.start == "exec":
        return f'stage="starting node agent"\nreport "$stage"\nexec {command}\n'
    log = shell_path(layout.agent_log)
    out = "> /dev/console" if layout.progress == "console" else ">&3"
    return f"""stage="starting node agent"
report "$stage"
nohup {command} >> {log} 2>&1 < /dev/null &
agent_pid=$!
# An agent that exits at once (a wrong build, a missing module) is otherwise invisible until the host's boot timeout.
for _ in $(seq 1 30); do
  sleep 2
  if ! kill -0 "$agent_pid" 2>/dev/null; then
    agent_status=0
    wait "$agent_pid" || agent_status=$?
    tail -n 40 {log} | redact | cut -c1-200 | sed 's/^/3LC_BOOT_LOG /' {out} || true
    exit $((agent_status == 0 ? 1 : agent_status))
  fi
  if (exec 9<>/dev/tcp/127.0.0.1/{port}) 2>/dev/null; then
    report "node agent started"
    break
  fi
done
"""


def render_node_script(
    request: CreateNodeRequest,
    *,
    layout: NodeLayout,
    default_compute_spec: str,
    env: Mapping[str, str] | None = None,
    drop_env: Sequence[str] = (),
    wheel_urls: Sequence[str] = (),
    download_command: str = "",
    wheel_fallback: bool = True,
    terminate_command: str = "",
    files: Mapping[str, str] | None = None,
    before_install: str = "",
    before_agent: str = "",
    agent_host: str = "0.0.0.0",
) -> str:
    """The bash that installs the node agent on a machine and, by ``layout``, starts it.

    From ``request``: ``env`` is the agent's environment (see :func:`node_environment`) and carries the
    install directives of the host: ``TLC_NODE_PIP_INDEX_URLS`` and the ``TLC_NODE_PIP_INDEX_<NAME>_URL`` /
    ``_USERNAME`` / ``_PASSWORD`` of an index that needs credentials (they stay in the agent's environment,
    which installs from the same indexes), and :data:`CORE_SPEC_ENV`, the ``3lc`` installed beside the agent
    (nothing extra without one). ``compute_spec`` is the agent's requirement; ``kind == "gpu"`` adds a GPU
    check; ``agent_port`` is where the agent listens.

    Args:
        request: The node asked for.
        layout: Where things go and how the script runs (:data:`MACHINE`, :data:`CONTAINER`, :data:`USER`).
        default_compute_spec: The requirement for ``3lc-compute`` when the request names none.
        env: The provider's additions to the agent's environment (its identity's client id, a TTL of its own).
        drop_env: Names never copied onto the node, whoever put them in the environment (credential variables).
        wheel_urls: Wheels to download with ``download_command`` and install as files, each
            ``<url>#sha256=<hex>``; the ``3lc-compute`` requirement is left out when one of them holds it.
        download_command: Shell that downloads the URL ``$1`` into the directory ``$2`` with the machine's
            identity. Needed with ``wheel_urls``.
        wheel_fallback: When a download fails after three tries, install from the index instead of failing.
            A file with another digest than its address names always fails the boot.
        terminate_command: Shell that ends this machine. Written to ``<root>/terminate-self.sh``, which
            becomes the agent's ``TLC_NODE_TERMINATE_CMD``.
        files: Files to write before the install, ``{path: content}``, readable by their owner only.
        before_install: Shell lines run before anything is installed (a mirror choice, say).
        before_agent: Shell lines run once the agent is installed, before it starts; with ``start="none"``
            the script's last lines.
        agent_host: The address the agent binds.

    Returns:
        The script, starting with ``#!/bin/bash``.

    Raises:
        InvalidBootInput: An environment name or value, a directive, a wheel address or a file cannot go
            into the script, or a parameter a chosen option needs is missing.
    """
    agent_env = node_environment(request, env=env, drop_env=drop_env)
    install_env = {**request.env, **(env or {})}
    exports = ""
    if layout.start != "none" and not layout.inherit_env:
        exports = "".join(f"export {key}={shlex.quote(value)}\n" for key, value in sorted(agent_env.items()))
    index_flags, index_exports = index_install_flags(
        agent_env if layout.start != "none" else install_env, inline_credentials=layout.start == "none"
    )
    terminate = ""
    if terminate_command.strip():
        if layout.start == "none":
            msg = "A node whose agent the provider starts gets its terminate command from the provider"
            raise InvalidBootInput(msg)
        path = f"{layout.root}/terminate-self.sh"
        terminate = (
            f"mkdir -p {shell_path(layout.root)}\n"
            f"install -m 700 /dev/null {shell_path(path)}\n"
            f"printf '#!/bin/bash\\n%s\\n' {shlex.quote(terminate_command.strip())} > {shell_path(path)}\n"
            f"export TLC_NODE_TERMINATE_CMD={shell_path('/bin/bash ' + path)}\n"
        )
    spec = request.compute_spec.strip() or default_compute_spec.strip() or AGENT_DISTRIBUTION
    core = core_spec(install_env, default="")
    venv = shell_path(layout.venv)
    targets: list[str] = []
    wheels = ""
    if wheel_urls:
        holds_agent = any(_is_agent_wheel(address) for address in wheel_urls)
        fallback = None if not wheel_fallback else [spec] if holds_agent else []
        wheels = wheels_block(wheel_urls, download_command, label="agent wheels", fallback=fallback)
        targets.append('"${INSTALL[@]}"')
        if not holds_agent:
            targets.append(shlex.quote(spec))
    else:
        targets.append(shlex.quote(spec))
    if core:
        targets.append(shlex.quote(core))
    upgrade = " --upgrade-package 3lc-compute --upgrade-package 3lc" if layout.keep_venv else ""
    flags = f" {index_flags}" if index_flags else ""
    create = (
        f"[ -x {shell_path(layout.python)} ] || uv venv {venv} --python {NODE_PYTHON}"
        if layout.keep_venv
        else f"uv venv --clear {venv} --python {NODE_PYTHON}"
    )
    authenticate = index_exports + "\n" if index_exports else ""
    system = f'stage="installing system packages"\nreport "$stage"\n{apt_block(SYSTEM_PACKAGES)}' if layout.apt else ""
    gpu = _gpu_block() if request.kind == "gpu" else ""
    return (
        preamble(log_file=layout.log_file, progress=layout.progress, home=layout.home)
        + 'report "$stage"\n'
        + exports
        + _files_block(files or {})
        + terminate
        + snippet(before_install)
        + system
        + uv_install_block(layout.uv_dir)
        + f"export TLC_COMPUTE_UV={shell_path(layout.uv)}\n"
        + 'stage="creating Python environment"\nreport "$stage"\n'
        + f"{create}\n"
        + wheels
        + 'stage="installing Compute Service"\nreport "$stage"\n'
        + f"echo {shlex.quote(f'installing {spec}')}\n"
        + authenticate
        + f"uv pip install --python {shell_path(layout.python)}{flags}{upgrade} {' '.join(targets)}\n"
        + gpu
        + snippet(before_agent)
        + _start_block(layout, agent_host, int(request.agent_port))
    )


# ── reading the progress back ────────────────────────────────────────────────

_BOOT_LOG_CAP = 600


@dataclasses.dataclass(frozen=True)
class BootProgress:
    """What a node's boot script said about itself, read from its console or output.

    Attributes:
        history: The :data:`NODE_STAGES` reached, in the order first reached.
        stage: The last stage reached; ``""`` before the script reported anything.
        failed: Whether the script failed.
        failed_stage: The stage it failed in; ``""`` unless it failed.
        exit_code: The failed command's exit code; ``None`` unless it failed.
        gpus: What ``nvidia-smi`` named, one entry per GPU.
        log: The redacted last lines of the script's or the agent's log, printed when it failed.
    """

    history: tuple[str, ...] = ()
    stage: str = ""
    failed: bool = False
    failed_stage: str = ""
    exit_code: int | None = None
    gpus: tuple[str, ...] = ()
    log: tuple[str, ...] = ()

    @property
    def detail(self) -> str:
        """The current stage or the failure, in a sentence, with the end of the log of a failure (bounded)."""
        if self.failed:
            detail = f"The boot script failed while {self.failed_stage} (exit {self.exit_code})."
            tail = ""
            for entry in reversed(self.log):
                if len(tail) + len(entry) + 3 > _BOOT_LOG_CAP:
                    break
                tail = entry if not tail else f"{entry} | {tail}"
            return f"{detail} Log: {tail}" if tail else detail
        if not self.stage:
            return "Waiting for the node's boot script."
        detail = self.stage[0].upper() + self.stage[1:] + "."
        if self.gpus and NODE_STAGES.index(self.stage) >= NODE_STAGES.index("checking the GPU"):
            detail += " GPU: " + ", ".join(self.gpus) + "."
        return detail


def read_boot_console(text: str) -> BootProgress:
    """The boot script's progress, from the text its ``3LC_BOOT`` lines went to (a console, an output).

    Only the script's own stage names and the GPU names are repeated; anything else a line carries is left
    out. A failed script's ``3LC_BOOT_LOG`` lines are kept, already redacted on the machine.
    """
    history: list[str] = []
    gpus: list[str] = []
    log: list[str] = []
    stage, failed_stage, exit_code = "", "", None
    for line in text.splitlines():
        if "3LC_BOOT_LOG " in line:
            log.append(line.split("3LC_BOOT_LOG ", 1)[1].strip())
            continue
        if "3LC_BOOT " not in line:
            continue
        value = line.split("3LC_BOOT ", 1)[1].strip()
        if value.startswith("gpu: "):
            name = re.sub(r"[^\w .,()/+-]", "", value[5:])[:80].strip()
            if name and name not in gpus:
                gpus.append(name)
            continue
        failure = re.fullmatch(r"failed: (.+?) \(exit ([0-9]+)\)", value)
        named = failure.group(1) if failure else value
        known = next((item for item in NODE_STAGES if named == item or named.startswith(item + " ")), "")
        if failure:
            failed_stage, exit_code = known or "starting", int(failure.group(2))
        elif known:
            stage = known
            if known not in history:
                history.append(known)
    return BootProgress(
        history=tuple(history),
        stage=stage,
        failed=exit_code is not None,
        failed_stage=failed_stage,
        exit_code=exit_code,
        gpus=tuple(gpus),
        log=tuple(log) if exit_code is not None else (),
    )
