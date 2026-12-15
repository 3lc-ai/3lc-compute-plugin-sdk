# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The node agent's TLS on its way to the agent: its environment names and the shell lines that carry them.

A create request's :class:`~tlc_plugin_sdk.infrastructure.types.AgentTls` reaches the node agent as three
environment variables beside ``TLC_NODE_TOKEN``: :data:`TLS_MODE_ENV`, and in the ``agent`` mode
:data:`TLS_CERT_ENV` and :data:`TLS_KEY_ENV`. The key is a secret of the token's class, and it goes no
further than the agent:

- :func:`agent_tls_environment` is the only source of the three names: :func:`with_agent_tls` leaves out an
  entry of the same name in the request's ``env`` or the provider's own additions.
- A script that starts the agent exports the rest of the agent's environment (:func:`without_agent_tls`)
  and sets the three names on the agent's start command alone (:func:`agent_tls_assignments`), so the
  install, the lines before the agent and any watcher the script starts do not inherit the key.
- A script whose environment already holds them (a container's, set by the platform) moves them into
  unexported shell variables and unsets them as its first step, and its ``exec`` line sets them for the
  agent alone (:func:`hold_inherited_agent_tls`). Nothing the script runs inherits the key; the script's
  own starting environment still holds it until the agent replaces the script, where a process of the
  same user can read it, and a login shell's profile runs before the first line with it exported.
- The lines that hold or set the names run with ``xtrace`` off (:func:`untraced`), so a ``set -x`` or an
  inherited ``SHELLOPTS=xtrace`` never prints the key.
- A script that does not start the agent, or a worker's or a copy tool's environment, never holds them.

:func:`~tlc_plugin_sdk.infrastructure.testing.assert_agent_tls_script` checks a rendered script against
these rules, for a provider's own tests.

Import-light: this module imports nothing beyond the standard library and the wire types.
"""

from __future__ import annotations

import shlex
from collections.abc import Mapping

from tlc_plugin_sdk.infrastructure.types import CreateNodeRequest

__all__ = [
    "AGENT_TLS_ENV",
    "TLS_CERT_ENV",
    "TLS_KEY_ENV",
    "TLS_MODE_ENV",
    "agent_tls_assignments",
    "agent_tls_environment",
    "hold_inherited_agent_tls",
    "untraced",
    "with_agent_tls",
    "without_agent_tls",
]

#: How the agent serves TLS (``agent`` or ``provider``).
TLS_MODE_ENV = "TLC_NODE_TLS_MODE"
#: ``agent`` mode only: the agent's certificate, DER in base64 on one line.
TLS_CERT_ENV = "TLC_NODE_TLS_CERT"
#: ``agent`` mode only: the certificate's private key, PKCS #8 DER in base64 on one line. A secret.
TLS_KEY_ENV = "TLC_NODE_TLS_KEY"
#: The three names, in the order a script sets them.
AGENT_TLS_ENV: tuple[str, ...] = (TLS_CERT_ENV, TLS_KEY_ENV, TLS_MODE_ENV)


def agent_tls_environment(request: CreateNodeRequest) -> dict[str, str]:
    """The agent's TLS names for a create request: the mode, and in the ``agent`` mode the certificate and key.

    Empty without ``agent_tls`` (a workspace's request): an agent without a mode does not start.

    Args:
        request: The create request.

    Returns:
        ``{name: value}`` for the names the agent gets.
    """
    tls = request.agent_tls
    if tls is None:
        return {}
    environment: dict[str, str] = {TLS_MODE_ENV: tls.mode}
    if tls.mode == "agent":
        environment[TLS_CERT_ENV] = tls.certificate
        environment[TLS_KEY_ENV] = tls.key
    return environment


def without_agent_tls(environment: Mapping[str, str]) -> dict[str, str]:
    """``environment`` without the agent's TLS names: what anything but the agent may get."""
    return {key: value for key, value in environment.items() if key not in AGENT_TLS_ENV}


def with_agent_tls(environment: Mapping[str, str], request: CreateNodeRequest) -> dict[str, str]:
    """The agent's whole environment: ``environment`` with the TLS names taken from ``request.agent_tls`` alone.

    For a platform that carries the agent's environment itself (a container's). A script that starts the
    agent passes :func:`without_agent_tls` of it to its exports and :func:`agent_tls_assignments` to the
    agent's start command.

    Args:
        environment: The rest of the agent's environment (the request's ``env``, the token, the provider's own).
        request: The create request.

    Returns:
        The environment, its TLS names from the request's ``agent_tls`` only.
    """
    return {**without_agent_tls(environment), **agent_tls_environment(request)}


def agent_tls_assignments(environment: Mapping[str, str]) -> str:
    """The agent's TLS names as assignments in front of its start command: set for the agent alone.

    Not exported, so nothing else the script runs inherits the key. Assignments, not ``env`` arguments, so
    the key is not on any process's command line. Wrap the start line in :func:`untraced`.

    Args:
        environment: The agent's environment, or :func:`agent_tls_environment`'s answer.

    Returns:
        ``NAME=value `` for each TLS name present, quoted for the shell; ``""`` for none.
    """
    return "".join(f"{key}={shlex.quote(environment[key])} " for key in AGENT_TLS_ENV if key in environment)


def untraced(lines: str, *, restore: bool = True) -> str:
    """``lines`` run with ``xtrace`` off, so a trace never prints the values they hold.

    A provider's ``set -x``, or an inherited ``SHELLOPTS=xtrace``, would otherwise print the agent key.

    Args:
        lines: Shell lines, each ending in a newline.
        restore: Turn tracing back on after them when it was on before. Not after an ``exec``.

    Returns:
        The lines between the switches.
    """
    after = "case $_tlc_xtrace in *x*) set -x ;; esac\n" if restore else ""
    return "{ _tlc_xtrace=$-; set +x; } 2>/dev/null\n" + lines + after


def hold_inherited_agent_tls(environment: Mapping[str, str]) -> tuple[str, str]:
    """For a script whose environment holds the agent's TLS names: the lines that take them out, and the prefix.

    The hold lines go first, right after the script's preamble: they move each TLS name the agent gets into
    an unexported shell variable and unset all three, so nothing the script runs inherits the key, nor a
    name the agent does not get. The prefix goes in front of the agent's ``exec`` line, which sets them
    again for the agent alone; wrap that line in :func:`untraced` with ``restore=False``.

    Args:
        environment: The agent's environment, or :func:`agent_tls_environment`'s answer: which names to hold.

    Returns:
        ``(hold, prefix)``; both ``""`` when the environment has no TLS name.
    """
    names = [name for name in AGENT_TLS_ENV if name in environment]
    if not names:
        return "", ""
    hold = "".join(f'declare +x _{name.lower()}="${name}"\n' for name in names) + f"unset {' '.join(AGENT_TLS_ENV)}\n"
    return untraced(hold), "".join(f'{name}="$_{name.lower()}" ' for name in names)
