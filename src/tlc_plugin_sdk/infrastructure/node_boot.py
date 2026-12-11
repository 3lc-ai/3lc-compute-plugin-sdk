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
that downloads a wheel from its storage with the machine's identity, the command that removes the machine,
files to write, and shell lines of its own before the install and before the agent starts.

**A node nobody attends to ends itself.** The agent runs its terminate command once nothing has talked to it
for the idle TTL. On a machine that exists only to be this node (:attr:`NodeLayout.power_off`) the script
always gives the agent one: the provider's removal, tried three times, then a power-off whatever came of it,
so a provider whose removal is refused, or that has none, still leaves a stopped machine and never a running
one. A container cannot power anything off: its terminate script is the provider's removal alone, and a
provider gives one unless its platform removes a container whose process has ended. Whatever the script is,
it also runs when the boot fails, and when the boot has not brought the agent up by :data:`BOOT_DEADLINE_S`,
where there is no agent to watch the idle TTL. That is all that watches: the script starts the agent once
and looks for it once, so a machine whose agent dies after the deadline, or that is started again after a
stop or a reboot, has nothing on it that ends it. The script owns the name ``TLC_NODE_TERMINATE_CMD`` whenever it
writes one: an entry of that name in the environment it is given is left out. A machine of the user's own is
never ended.

The script carries the agent's environment (its token included) unless the layout inherits it: it is the
same trust class as the machine itself, and belongs only in the channel a cloud gives a machine's first boot.

Standard library only, and no import of the rest of the SDK at run time.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import math
import re
import shlex
from contextvars import ContextVar
from typing import TYPE_CHECKING, Literal

from tlc_plugin_sdk.infrastructure.boot import (
    AGENT_WHEEL_URLS_ENV,
    CORE_SPEC_ENV,
    SYSTEM_PACKAGES,
    BootProgress,
    InvalidBootInput,
    apply_boot_progress,
    apt_block,
    checked_schemes,
    core_spec,
    env_key,
    host_wheels,
    index_install_flags,
    preamble,
    read_boot_lines,
    requirement_spec,
    script_size,
    shell_path,
    snippet,
    uv_install_block,
    wheel_directives,
    wheels_block,
)

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping, Sequence

    from tlc_plugin_sdk.infrastructure.types import CreateNodeRequest, NodeStateResponse

__all__ = [
    "AGENT_WHEEL_URLS_ENV",
    "BOOT_DEADLINE_S",
    "BOOT_FAILURE_GRACE_S",
    "CONTAINER",
    "COPY_ENV_NAMES_ENV",
    "CORE_SPEC_ENV",
    "MACHINE",
    "NEVER_FORWARD_ENV",
    "NODE_STAGES",
    "TERMINATE_ENV",
    "TLS_CERT_ENV",
    "TLS_KEY_ENV",
    "TLS_MODE_ENV",
    "USER",
    "WORKER_ENV_NAMES_ENV",
    "BootProgress",
    "NodeLayout",
    "RenderedNodeBoot",
    "apply_node_boot",
    "node_agent_command",
    "node_environment",
    "parse_forwarded_env_names",
    "read_boot_console",
    "render_node_agent_start",
    "render_node_script",
    "rendered_boots",
    "rendered_scripts",
]

_AGENT_DISTRIBUTION = "3lc-compute"
_NODE_PYTHON = "3.12"
#: How long a node's boot may take to bring the agent up before the node ends itself: twice a host's wait
#: for a new node's agent, so no boot a host still waits for is cut short.
BOOT_DEADLINE_S = 1800
#: How long a node whose boot failed stays up, for a host to read the failure from its console or output.
BOOT_FAILURE_GRACE_S = 300
# One try of the provider's removal: an API call or two, with room for a CLI that installs itself first.
_TERMINATE_ATTEMPT_S = 90
# Entries of the create request's ``env`` that direct the boot script and never reach the agent's environment.
_DIRECTIVES = frozenset({CORE_SPEC_ENV, AGENT_WHEEL_URLS_ENV})
# The agent's terminate command. The script sets it whenever it writes a terminate script.
TERMINATE_ENV = "TLC_NODE_TERMINATE_CMD"
#: How the agent serves TLS (``agent`` or ``provider``), and in the ``agent`` mode its certificate and
#: private key, base64 DER on one line each. Set from the request's ``agent_tls`` alone.
TLS_MODE_ENV = "TLC_NODE_TLS_MODE"
TLS_CERT_ENV = "TLC_NODE_TLS_CERT"
TLS_KEY_ENV = "TLC_NODE_TLS_KEY"
_TLS_ENV = frozenset({TLS_MODE_ENV, TLS_CERT_ENV, TLS_KEY_ENV})
# Bind addresses that mean every interface: a process on the machine reaches such an agent on the loopback.
_EVERY_INTERFACE = frozenset({"0.0.0.0", "::"})
_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:-]*$|^::[A-Za-z0-9.:]*$")

#: Every stage the script reports, in order; ``installing system packages`` only with :attr:`NodeLayout.apt`,
#: ``downloading agent wheels`` only with wheels, ``checking the GPU`` only for a GPU node, and
#: ``node agent started`` only when the script starts the agent in the background and it answers.
NODE_STAGES = (
    "initializing",
    "installing uv",
    "installing system packages",
    "creating Python environment",
    "downloading agent wheels",
    "installing Compute Service",
    "checking the GPU",
    "starting node agent",
    "node agent started",
)

# The node installs uv before apt runs, and uv's installer needs curl and CA certificates: an image without them
# fails in ``installing uv``, so apt never installs them here.
_NODE_PACKAGES = tuple(package for package in SYSTEM_PACKAGES if package not in {"curl", "ca-certificates"})

WORKER_ENV_NAMES_ENV = "TLC_NODE_WORKER_ENV_NAMES"
COPY_ENV_NAMES_ENV = "TLC_NODE_COPY_ENV_NAMES"
#: Host credentials and bootstrap directives never become worker or copy-tool credentials.
NEVER_FORWARD_ENV = frozenset({"TLC_API_KEY", "TLC_CONFIG_API_KEY", "TLC_COMPUTE_TOKEN", "TLC_BOOTSTRAP_TOKEN"})


def parse_forwarded_env_names(value: str) -> tuple[str, ...]:
    """Read an exact-name JSON declaration; malformed declarations fail closed."""
    try:
        raw = json.loads(value)
    except (ValueError, TypeError):
        return ()
    if not isinstance(raw, list) or len(raw) > 256 or any(not isinstance(name, str) for name in raw):
        return ()
    names: list[str] = []
    for name in raw:
        try:
            env_key(name)
        except InvalidBootInput:
            return ()
        if name.startswith(("TLC_NODE_", "UV_INDEX_")) or name in NEVER_FORWARD_ENV:
            return ()
        if name not in names:
            names.append(name)
    return tuple(names)


def _forwarding_declaration(names: Sequence[str]) -> str:
    encoded = json.dumps(list(dict.fromkeys(names)), separators=(",", ":"))
    if names and not parse_forwarded_env_names(encoded):
        msg = "A forwarded environment declaration names an invalid or reserved variable"
        raise InvalidBootInput(msg)
    return encoded


_FILE_EOF = "__3LC_FILE__"
_WHEEL_NAME_RE = re.compile(r"^([A-Za-z0-9_.]+)-[^/]*\.whl$")


@dataclasses.dataclass(frozen=True)
class NodeLayout:
    """Where a node's pieces go on the machine, and how the script runs there.

    Paths may use ``$HOME``; the script expands it.

    Attributes:
        root: The node's own directory, private to its owner: uv in ``<root>/bin``, the terminate script.
        venv: The agent's virtualenv.
        log_file: Where everything the script prints goes; ``""`` leaves it on standard output.
        agent_log: Where the agent's output goes when the script starts it in the background.
        progress: Where ``3LC_BOOT`` lines go: the machine's ``console``, or the script's ``stdout``.
        home: Exported as ``HOME`` when set (a cloud's first boot runs without one).
        start: ``background``: start the agent and wait for it to answer. ``exec``: become the agent (a
            container's main process). ``none``: stop once it is installed; the provider starts it.
        inherit_env: The agent's environment is already in the script's (a container's), so the script
            carries none of its values and its install reads the index credentials by name. Its first lines
            move the TLS names it inherits into unexported shell variables, and its start command sets them
            for the agent alone. Without it, a script that starts the agent exports the environment but for the
            TLS names, which it sets on the agent's start command alone, and one that does not
            (``start="none"``) carries only the index credentials, for its install. Not with ``start="none"``.
        keep_venv: Keep an existing virtualenv and upgrade ``3lc-compute`` and ``3lc`` in it, instead of
            building it afresh.
        apt: Install the :data:`~tlc_plugin_sdk.infrastructure.boot.SYSTEM_PACKAGES` that are missing, but for
            ``curl`` and ``ca-certificates``: uv's installer runs first and needs them in the image.
        power_off: The machine exists only to be this node, and the script runs as root on it: its terminate
            script tries the provider's removal three times and ends in a power-off, and there is one
            whether or not the provider has a removal. Only with ``start="background"``. Never for a machine
            that is someone's own.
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
    power_off: bool = False

    def __post_init__(self) -> None:
        for path in (self.root, self.venv, self.log_file, self.agent_log, self.home):
            if path:
                shell_path(path)
        if self.inherit_env and self.start == "none":
            msg = "A layout whose script starts no agent has no agent environment to inherit"
            raise InvalidBootInput(msg)
        if self.start == "background" and not self.agent_log:
            msg = "A layout that starts the agent in the background needs an agent log"
            raise InvalidBootInput(msg)
        if self.power_off and self.start != "background":
            msg = "Only a layout that starts the agent in the background can power its machine off"
            raise InvalidBootInput(msg)

    @property
    def terminate_script(self) -> str:
        """Where the script writes what ends the machine (the agent's ``TLC_NODE_TERMINATE_CMD`` runs it)."""
        return f"{self.root}/terminate-self.sh"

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
#: in the background, and a machine that ends itself when nobody attends to it.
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
    power_off=True,
)
#: A container's start command (``bash -lc <script>``): the environment comes with the container, everything
#: goes to its output, and the script becomes the agent. A failed boot keeps the container up for
#: :data:`BOOT_FAILURE_GRACE_S` before the terminate script runs, since the script is its main process.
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


def _excluded_names(drop_env: Sequence[str]) -> tuple[str, ...]:
    """Names removed from both supplied values and an inherited launch shell; the TLS names are never among them."""
    return tuple(
        sorted(
            (
                _DIRECTIVES
                | NEVER_FORWARD_ENV
                | {env_key(name) for name in drop_env}
                | {WORKER_ENV_NAMES_ENV, COPY_ENV_NAMES_ENV}
            )
            - _TLS_ENV
        )
    )


def _unset_environment(drop_env: Sequence[str], *, inherited_names: Sequence[str] = ()) -> str:
    # Container platforms supply the declared environment. Every other inherited node control belongs
    # to a different launch and must not select credentials, commands, or forwarding policy for this one.
    keep = "|".join(env_key(name) for name in inherited_names if name.startswith("TLC_NODE_"))
    skip = f"case $_tlc_inherited_name in {keep}) continue ;; esac\n" if keep else ""
    return (
        "for _tlc_inherited_name in ${!TLC_NODE_@}; do\n"
        + skip
        + 'unset "$_tlc_inherited_name"\ndone\nunset _tlc_inherited_name\n'
        + "unset "
        + " ".join(_excluded_names(drop_env))
        + "\n"
    )


def node_environment(
    request: CreateNodeRequest,
    *,
    env: Mapping[str, str] | None = None,
    drop_env: Sequence[str] = (),
    settings_env: Mapping[str, str] | None = None,
    worker_env: Sequence[str] = (),
    copy_env: Sequence[str] = (),
) -> dict[str, str]:
    """The node agent's environment: ``request.env``, its token and idle TTL, then ``env``, less directives.

    ``TLC_NODE_TOKEN`` is ``request.token`` and ``TLC_NODE_IDLE_TTL_S`` is ``request.idle_ttl_s`` in whole
    seconds (1800 when not finite); ``env`` is laid over all of it. The directives (:data:`CORE_SPEC_ENV`,
    :data:`AGENT_WHEEL_URLS_ENV`) and the names in ``drop_env`` are left out. A provider whose platform
    carries the environment (a container's) passes this to it; the script reads the same through
    :func:`render_node_script`.

    The request's ``agent_tls`` becomes :data:`TLS_MODE_ENV`, and in the ``agent`` mode :data:`TLS_CERT_ENV`
    and :data:`TLS_KEY_ENV`. Those names come from ``agent_tls`` alone: an entry of the same name anywhere
    else is left out, and without ``agent_tls`` there is none, so the agent refuses to start. The key is a
    secret of the token's class: a script that starts the agent sets the three on the agent's start command
    alone (:func:`render_node_script`, :func:`render_node_agent_start`), so nothing else the script runs sees
    them, and the script of a layout that inherits its environment or starts no agent holds none of them.

    Raises:
        InvalidBootInput: For a name that is not an environment variable's, or a value with a NUL character.
    """
    try:
        ttl = float(request.idle_ttl_s)
    except (TypeError, ValueError):
        ttl = math.nan
    merged = {
        **(settings_env or {}),
        **request.env,
        "TLC_NODE_TOKEN": request.token,
        "TLC_NODE_IDLE_TTL_S": str(int(ttl)) if math.isfinite(ttl) else "1800",
        **(env or {}),
    }
    merged = {key: value for key, value in merged.items() if key not in _TLS_ENV}
    tls = request.agent_tls
    if tls is not None:
        merged[TLS_MODE_ENV] = tls.mode
        if tls.mode == "agent":
            merged[TLS_CERT_ENV], merged[TLS_KEY_ENV] = tls.certificate, tls.key
    dropped = set(_excluded_names(drop_env))
    kept: dict[str, str] = {}
    for key, value in merged.items():
        env_key(key)
        if "\0" in str(value):
            msg = f"The value of {key} holds a NUL character"
            raise InvalidBootInput(msg)
        if key not in dropped:
            kept[key] = str(value)
    for declaration, names in ((WORKER_ENV_NAMES_ENV, worker_env), (COPY_ENV_NAMES_ENV, copy_env)):
        if set(names) & dropped:
            msg = "A forwarded environment declaration names an excluded variable"
            raise InvalidBootInput(msg)
        kept[declaration] = _forwarding_declaration(names)
    return kept


def _is_agent_wheel(address: str) -> bool:
    """Whether the wheel at ``address`` holds :data:`_AGENT_DISTRIBUTION`, by its file name."""
    name = address.split("#", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    match = _WHEEL_NAME_RE.match(name)
    return match is not None and re.sub(r"[-_.]+", "-", match.group(1)).lower() == _AGENT_DISTRIBUTION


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


def _has_idle_ttl(agent_env: Mapping[str, str]) -> bool:
    """Whether the agent ends an idle node: its ``TLC_NODE_IDLE_TTL_S`` is above zero.

    Read as the agent reads it: a missing or empty value is its default, which is above zero. A value that is
    not a number counts as above zero too, so a node is never left without its end over a malformed TTL.
    """
    raw = agent_env.get("TLC_NODE_IDLE_TTL_S", "").strip()
    if not raw:
        return True
    try:
        return not float(raw) <= 0
    except ValueError:
        return True


def _probe_address(agent_host: str) -> str:
    """The address a process on the machine reaches an agent bound to ``agent_host`` at.

    Raises:
        InvalidBootInput: ``agent_host`` is not a host name or an IP address.
    """
    host = agent_host.strip()
    if not _HOST_RE.fullmatch(host):
        msg = f"{agent_host[:80]!r} is not an address the node agent can bind"
        raise InvalidBootInput(msg)
    return "127.0.0.1" if host in _EVERY_INTERFACE else host


def _detached_output(layout: NodeLayout) -> str:
    """Shell that sets ``out`` to where a detached process of the script writes: the console when it can.

    A console that cannot be opened must not keep the process from starting, so it is tried first.
    """
    if layout.progress != "console":
        return "out=/dev/null\n"
    return 'out=/dev/console; { : > "$out"; } 2>/dev/null || out=/dev/null\n'


def _terminate_script(layout: NodeLayout, command: str) -> str:
    """The content of the layout's terminate script: ``command``, and on a machine of the node's own a power-off.

    The power-off script moves into a session of its own first, so it finishes whatever becomes of the process
    that started it (an agent that stops waiting, a boot script that has ended), and answers its caller at once.
    """
    if not layout.power_off:
        return f"#!/bin/bash\n{command}\n"
    removal = ""
    if command:
        removal = (
            "for attempt in 1 2 3; do\n"
            f"  if timeout {_TERMINATE_ATTEMPT_S} /bin/bash -c {shlex.quote(command)}; then break; fi\n"
            '  echo "3LC_NODE the removal of this machine failed (attempt $attempt of 3)"\n'
            "  sleep 10\n"
            "done\n"
        )
    return (
        "#!/bin/bash\n"
        "# Ends this machine: the provider's removal, then a power-off whatever came of it.\n"
        'if [ -z "${TLC_NODE_ENDING:-}" ]; then\n'
        + "".join(f"  {line}\n" for line in _detached_output(layout).splitlines())
        + '  TLC_NODE_ENDING=1 setsid nohup /bin/bash "$0" > "$out" 2>&1 < /dev/null &\n'
        "  exit 0\n"
        "fi\n" + removal + 'echo "3LC_NODE powering this machine off"\n'
        "shutdown -P now || poweroff -f\n"
    )


def _end_command(layout: NodeLayout) -> str:
    """One line of shell that runs the terminate script until it succeeds, three times at most.

    A power-off script answers at once and does its own tries; a container's is the provider's removal itself,
    so the tries here are its only ones when no agent runs it.
    """
    script = shell_path(layout.terminate_script)
    return f"for attempt in 1 2 3; do /bin/bash {script} && break; sleep 10; done"


def _deadline_block(layout: NodeLayout, address: str, port: int) -> str:
    """Shell that ends the node if the agent does not answer by :data:`BOOT_DEADLINE_S`.

    A watcher in a session of its own, so it outlives the boot script; it looks at the deadline only, so
    nothing needs to disarm it, and it leaves for good once the agent answers. An agent that does not answer
    is asked six times over a minute before the node is ended, so one refused connection ends nothing. It
    starts after the script has set the agent's environment, so the terminate script it runs has what the
    agent's own run of it has.
    """
    watch = (
        f"sleep {BOOT_DEADLINE_S}; for look in 1 2 3 4 5 6; do "
        f"(exec 9<>/dev/tcp/{address}/{port}) 2>/dev/null && exit 0; sleep 10; done; "
        f'echo "3LC_NODE no node agent after {BOOT_DEADLINE_S} s"; '
        f"{_end_command(layout)}"
    )
    return (
        _detached_output(layout) + f'setsid nohup /bin/bash -c {shlex.quote(watch)} > "$out" 2>&1 < /dev/null 3>&- &\n'
    )


def _failure_block(layout: NodeLayout) -> str:
    """Shell for the failure report's end: end the node once a host has had time to read the failure.

    A machine's script hands that to a session of its own and ends. A container's script is the container's
    main process, and what it leaves behind dies with it, so it stays to do it itself.
    """
    end = f"sleep {BOOT_FAILURE_GRACE_S}; {_end_command(layout)}"
    if layout.start == "exec":
        return f"  {end} || true\n"
    return f"  setsid nohup /bin/bash -c {shlex.quote(end)} > /dev/null 2>&1 < /dev/null 3>&- &\n"


def _tls_assignments(agent_env: Mapping[str, str]) -> str:
    """The agent's TLS names as assignments in front of its start command: set for the agent alone.

    Not exported, so the install, the ``before_agent`` lines and the deadline watcher do not inherit the key.
    Assignments, not ``env`` arguments, so the key is not on any process's command line.
    """
    return "".join(f"{key}={shlex.quote(agent_env[key])} " for key in sorted(_TLS_ENV) if key in agent_env)


def _untraced(lines: str, *, restore: bool = True) -> str:
    """``lines`` run with ``xtrace`` off, so a trace never prints the values they hold.

    A provider's ``set -x``, or an inherited ``SHELLOPTS=xtrace``, would otherwise print the agent key. With
    ``restore``, tracing is back on after them when it was on before.
    """
    after = "case $_tlc_xtrace in *x*) set -x ;; esac\n" if restore else ""
    return "{ _tlc_xtrace=$-; set +x; } 2>/dev/null\n" + lines + after


def _held_tls(agent_env: Mapping[str, str]) -> tuple[str, str]:
    """For an inherited environment: the lines that take the agent's TLS names out of it, and their start prefix.

    The script's first lines move each TLS name the agent gets into an unexported shell variable and unset
    it, so nothing the script runs inherits the key, and the agent's start command sets them again for itself.
    The script's own starting environment is unchanged: until the agent replaces it, a process of the same user
    can still read the key there, and a login shell's profile runs before the first line with it exported.
    """
    names = sorted(name for name in _TLS_ENV if name in agent_env)
    if not names:
        return "", ""
    hold = "".join(f'declare +x _{name.lower()}="${name}"\n' for name in names) + f"unset {' '.join(names)}\n"
    return _untraced(hold), "".join(f'{name}="$_{name.lower()}" ' for name in names)


def _start_block(layout: NodeLayout, host: str, port: int, *, tls: str = "") -> str:
    address = _probe_address(host)
    command = node_agent_command(layout=layout, host=host, port=port)
    if layout.start == "none":
        return ""
    if layout.start == "exec":
        # exec replaces the script, so a failure after it is reported by nobody: import the agent first.
        start = f"{tls}exec {command} 3>&-\n"
        return (
            'stage="starting node agent"\nreport "$stage"\n'
            f"{shell_path(layout.python)} -c 'import tlc_compute.node_agent'\n"
            + (_untraced(start, restore=False) if tls else start)
        )
    log = shell_path(layout.agent_log)
    out = "> /dev/console" if layout.progress == "console" else ">&3"
    start = f"{tls}nohup {command} >> {log} 2>&1 < /dev/null 3>&- &\n"
    if tls:
        start = _untraced(start)
    return f"""stage="starting node agent"
report "$stage"
{start}agent_pid=$!
# An agent that exits at once (a wrong build, a missing module) is otherwise invisible until the host's boot timeout.
for _ in $(seq 1 30); do
  sleep 2
  if ! kill -0 "$agent_pid" 2>/dev/null; then
    agent_status=0
    wait "$agent_pid" || agent_status=$?
    tail -n 40 {log} | redact | cut -c1-200 | sed 's/^/3LC_BOOT_LOG /' {out} || true
    boot_log_quoted=1
    exit $((agent_status == 0 ? 1 : agent_status))
  fi
  if (exec 9<>/dev/tcp/{address}/{port}) 2>/dev/null; then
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
    settings_env: Mapping[str, str] | None = None,
    worker_env: Sequence[str] = (),
    copy_env: Sequence[str] = (),
    max_bytes: int | None = None,
    drop_env: Sequence[str] = (),
    wheel_urls: Sequence[str] = (),
    download_command: str = "",
    wheel_fallback: bool = True,
    wheel_schemes: Sequence[str] | None = None,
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
        settings_env: Default environment, overridden by request values and provider additions.
        worker_env: Exact names workers may inherit; reserved control names are refused.
        copy_env: Exact names copy tools may inherit; independent of worker access.
        max_bytes: The provider's maximum script size in UTF-8 bytes, if bounded.
        env: The provider's additions to the agent's environment (its identity's client id, a TTL of its own).
        drop_env: Names never copied onto the node, whoever put them in the environment (credential variables).
        wheel_urls: Wheels to download with ``download_command`` and install as files, each
            ``<url>#sha256=<hex>``; the ``3lc-compute`` requirement is left out when one of them holds it.
            Without any, the wheels the host names in the request's :data:`AGENT_WHEEL_URLS_ENV` are
            downloaded as written, else those ``settings_env`` names. A provider whose download command
            takes another address than the host writes (an ``https://`` endpoint for an ``abfss://`` URL,
            say) passes the host's wheels here in that form.
            A provider that passes addresses owns the choice between the host's wheels and its configured
            ones, and ``wheel_schemes`` is then not consulted.
        download_command: Shell that downloads the URL ``$1`` into the directory ``$2`` with the machine's
            identity. Needed with ``wheel_urls``.
        wheel_fallback: When a download fails after three tries, install from the index instead of failing.
            Never when the host names wheels, whoever passes their addresses. A file with another digest
            than its address names always fails the boot.
        wheel_schemes: The URL schemes ``download_command`` fetches (``["s3"]``). When a wheel the host
            selects (:data:`AGENT_WHEEL_URLS_ENV`) is on any other scheme, the host's wheels are all left
            out, the script says so, and the node installs as if the host had sent none. ``None`` takes
            every host wheel. Not consulted when ``wheel_urls`` are passed: the provider then owns the
            host's addresses.
        terminate_command: Shell that removes this machine at its provider, which the agent runs when nothing
            has talked to it for the idle TTL (``TLC_NODE_TERMINATE_CMD``, through
            :attr:`NodeLayout.terminate_script`). A layout with :attr:`NodeLayout.power_off` tries it three
            times, :data:`_TERMINATE_ATTEMPT_S` seconds each, and then powers the machine off whatever came of
            it; without a command it only powers off. A container's script needs one unless the platform
            removes a container whose process has ended. Whenever there is a terminate script, the boot runs
            it too, :data:`BOOT_FAILURE_GRACE_S` after it failed and when it outlasts :data:`BOOT_DEADLINE_S`,
            unless the node has no idle TTL. The command gets the agent's environment in every case, and an
            ``env`` or request entry named ``TLC_NODE_TERMINATE_CMD`` is left out in favour of the script's own.
            Not with ``start="none"``.
        files: Files to write before the install, ``{path: content}``, readable by their owner only.
        before_install: Shell lines run before anything is installed (a mirror choice, say).
        before_agent: Shell lines run once the agent is installed, before it starts; with ``start="none"``
            the script's last lines.
        agent_host: The address the agent binds. The script looks for the agent there, on the loopback when
            it is every interface (``0.0.0.0``, ``::``).

    Returns:
        The script, starting with ``#!/bin/bash``.

    The script exports ``TLC_COMPUTE_UV`` (the layout's uv, ``$HOME`` expanded) for every layout once uv is
    installed, so the agent it starts, and shell lines of ``before_agent``, have it.

    Raises:
        InvalidBootInput: An environment name or value, a directive, a requirement, a wheel address or a file
            cannot go into the script, or a parameter a chosen option needs is missing.
    """
    checked_schemes(wheel_schemes)
    if terminate_command.strip() and layout.start == "none":
        msg = "A node whose agent the provider starts gets its terminate command from the provider"
        raise InvalidBootInput(msg)
    ends = bool(terminate_command.strip()) or layout.power_off
    address = _probe_address(agent_host)
    agent_env = node_environment(
        request,
        env=env,
        settings_env=settings_env,
        worker_env=worker_env,
        copy_env=copy_env,
        drop_env=(*drop_env, TERMINATE_ENV) if ends else drop_env,
    )
    install_env = {**(settings_env or {}), **request.env, **(env or {})}
    exports = ""
    if layout.inherit_env:
        exports = "".join(
            f"export {key}={shlex.quote(agent_env[key])}\n" for key in (WORKER_ENV_NAMES_ENV, COPY_ENV_NAMES_ENV)
        )
    held, tls = _held_tls(agent_env) if layout.inherit_env else ("", "")
    if layout.start != "none" and not layout.inherit_env:
        exports = "".join(
            f"export {key}={shlex.quote(value)}\n" for key, value in sorted(agent_env.items()) if key not in _TLS_ENV
        )
        tls = _tls_assignments(agent_env)
    inline = layout.start == "none"
    index_flags, index_exports = index_install_flags(install_env if inline else agent_env, inline_credentials=inline)
    terminate, on_failure = "", ""
    if ends:
        path = layout.terminate_script
        terminate = _files_block({path: _terminate_script(layout, terminate_command.strip())}) + (
            f"export {TERMINATE_ENV}={shell_path('/bin/bash ' + path)}\n"
        )
        # A node without an idle TTL is one its host means to keep: it is not ended for a slow or failed boot either.
        if _has_idle_ttl(agent_env):
            terminate += _deadline_block(layout, address, int(request.agent_port))
            on_failure = _failure_block(layout)
    # Wheels the host names are the build that must run: a download that fails ends the boot. The provider's
    # own addresses for them are the ones its download command fetches. Without any, the host's are downloaded
    # as written, unless the download command cannot fetch them: then the node installs as if it had named none.
    left_out = ""
    if wheel_urls:
        if wheel_directives(request.env):
            wheel_fallback = False
    else:
        selected, left_out = host_wheels(request.env, schemes=wheel_schemes)
        if selected:
            wheel_urls, wheel_fallback = selected, False
        else:
            wheel_urls = wheel_directives(settings_env or {})
    spec = requirement_spec(request.compute_spec.strip() or default_compute_spec.strip() or _AGENT_DISTRIBUTION)
    core = core_spec(install_env, default="")
    venv = shell_path(layout.venv)
    targets: list[str] = []
    wheels = left_out
    if wheel_urls:
        holds_agent = any(_is_agent_wheel(address) for address in wheel_urls)
        fallback = None if not wheel_fallback else [spec] if holds_agent else []
        wheels += wheels_block(wheel_urls, download_command, label="agent wheels", fallback=fallback)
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
        f"[ -x {shell_path(layout.python)} ] || uv venv --clear {venv} --python {_NODE_PYTHON}"
        if layout.keep_venv
        else f"uv venv --clear {venv} --python {_NODE_PYTHON}"
    )
    authenticate = index_exports + "\n" if index_exports else ""
    # Bounded so the whole boot stays well inside the host's wait for a new node's agent.
    apt = apt_block(_NODE_PACKAGES, update_s=60, install_s=300)
    system = f'stage="installing system packages"\nreport "$stage"\n{apt}' if layout.apt else ""
    gpu = _gpu_block() if request.kind == "gpu" else ""
    script = (
        preamble(log_file=layout.log_file, progress=layout.progress, home=layout.home, on_failure=on_failure)
        + held
        + 'report "$stage"\n'
        + f"(umask 077 && mkdir -p {shell_path(layout.root)})\n"
        + _unset_environment(
            (*drop_env, TERMINATE_ENV) if ends else drop_env,
            inherited_names=tuple(name for name in agent_env if name not in _TLS_ENV) if layout.inherit_env else (),
        )
        + exports
        + terminate
        + _files_block(files or {})
        + snippet(before_install)
        + uv_install_block(layout.uv_dir)
        + f"export TLC_COMPUTE_UV={shell_path(layout.uv)}\n"
        + system
        + 'stage="creating Python environment"\nreport "$stage"\n'
        + f"{create}\n"
        + wheels
        + 'stage="installing Compute Service"\nreport "$stage"\n'
        + f"echo {shlex.quote(f'installing {spec}')}\n"
        + authenticate
        + f"uv pip install --python {shell_path(layout.python)}{flags}{upgrade} {' '.join(targets)}\n"
        + gpu
        + snippet(before_agent)
        + _start_block(layout, agent_host, int(request.agent_port), tls=tls)
    )

    script_size(script, max_bytes)
    for seen in _recorders.get():
        seen.append(script)
    for boots in _boot_recorders.get():
        boots.append(RenderedNodeBoot(script, layout, dict(agent_env), ends and _has_idle_ttl(agent_env)))
    return script


_recorders: ContextVar[tuple[list[str], ...]] = ContextVar("node_scripts", default=())


@dataclasses.dataclass(frozen=True)
class RenderedNodeBoot:
    """A rendered boot and the policy its conformance checks exercise."""

    script: str
    layout: NodeLayout
    environment: dict[str, str]
    ends_itself: bool


_boot_recorders: ContextVar[tuple[list[RenderedNodeBoot], ...]] = ContextVar("node_boots", default=())


@contextlib.contextmanager
def rendered_boots() -> Generator[list[RenderedNodeBoot], None, None]:
    """Collect boot policy in this context and threads to which its context propagates."""
    boots: list[RenderedNodeBoot] = []
    token = _boot_recorders.set((*_boot_recorders.get(), boots))
    try:
        yield boots
    finally:
        _boot_recorders.reset(token)


@contextlib.contextmanager
def rendered_scripts() -> Generator[list[str], None, None]:
    """Collect node scripts rendered inside the block, including worker threads inheriting its context."""
    scripts: list[str] = []
    token = _recorders.set((*_recorders.get(), scripts))
    try:
        yield scripts
    finally:
        _recorders.reset(token)


# ── reading the progress back ────────────────────────────────────────────────


def read_boot_console(text: str, *, secrets: Iterable[str] = ()) -> BootProgress:
    """The node script's progress from the text its ``3LC_BOOT`` lines went to (a console, an output).

    Its :data:`NODE_STAGES`, GPU names, and a failure with its exit code and the redacted log it quoted. A
    script that runs again (a restarted container) starts the reading afresh.
    """
    return read_boot_lines(text, NODE_STAGES, secrets=secrets)


def apply_node_boot(state: NodeStateResponse, text: str, *, secrets: Iterable[str] = ()) -> NodeStateResponse:
    """Fill node boot diagnostics without changing the provider's lifecycle decision."""
    return apply_boot_progress(state, read_boot_console(text, secrets=secrets))


def node_agent_command(*, layout: NodeLayout = USER, host: str, port: int, python: str | None = None) -> str:
    """The shared agent command for a provider that owns process supervision or SSH.

    Args:
        layout: Where the SDK's script installed the agent; its interpreter runs it. Not used with ``python``.
        host: The address the agent listens on.
        port: The port the agent listens on.
        python: An interpreter the provider did not install (``python3``, ``/opt/env/bin/python3.12``,
            ``~/env/bin/python``), on a machine its owner set up. It runs the agent in place of the layout's,
            as written, without the whitespace around it; a leading ``~/`` is written ``$HOME/``, which the
            double quotes expand, and any other leading ``~`` is refused.

    Raises:
        InvalidBootInput: The host, the port or ``python`` cannot go into the command.
    """
    _probe_address(host)
    if not 1 <= port <= 65535:
        msg = "The node agent port must be between 1 and 65535"
        raise InvalidBootInput(msg)
    if python is None:
        python = layout.python
    else:
        python = python.strip()
        if python.startswith("~/"):
            python = "$HOME/" + python[2:]
        elif python.startswith("~"):
            # Double quotes expand no tilde, and another user's home has no $HOME to write in its place.
            msg = f"{python[:80]!r} cannot be the node agent's interpreter. Write $HOME/ in place of ~"
            raise InvalidBootInput(msg)
    interpreter = shell_path(python)
    return f"{interpreter} -m tlc_compute.node_agent --host {shlex.quote(host)} --port {port}"


def render_node_agent_start(
    request: CreateNodeRequest,
    *,
    layout: NodeLayout = USER,
    host: str = "127.0.0.1",
    settings_env: Mapping[str, str] | None = None,
    env: Mapping[str, str] | None = None,
    drop_env: Sequence[str] = (),
    worker_env: Sequence[str] = (),
    copy_env: Sequence[str] = (),
    python: str | None = None,
) -> str:
    """Shell that starts an installed agent with the shared environment policy.

    A provider owns SSH, detachment, log redirection and PID tracking. This fragment replaces its shell
    with the agent; it never powers off a user's machine or copies boot install directives to the agent.

    ``python`` is an interpreter the provider did not install (:func:`node_agent_command`). The fragment then
    exports no ``TLC_COMPUTE_UV``: the layout's uv is not known to be on such a machine, and the agent uses
    the uv beside that interpreter or on the machine's ``PATH``.
    """
    environment = node_environment(
        request, settings_env=settings_env, env=env, drop_env=drop_env, worker_env=worker_env, copy_env=copy_env
    )
    exports = "".join(
        f"export {key}={shlex.quote(value)}\n" for key, value in sorted(environment.items()) if key not in _TLS_ENV
    )
    return (
        _unset_environment(drop_env)
        + exports
        + (f"export TLC_COMPUTE_UV={shell_path(layout.uv)}\n" if python is None else "")
        + _tls_assignments(environment)
        + "exec "
        + node_agent_command(layout=layout, host=host, port=request.agent_port, python=python)
        + "\n"
    )
