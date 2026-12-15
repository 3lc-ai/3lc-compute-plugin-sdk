# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The node agent's TLS on its way to the agent: the environment names that carry it.

A create request's :class:`~tlc_plugin_sdk.infrastructure.types.AgentTls` reaches the node agent as three
environment variables beside ``TLC_NODE_TOKEN``: :data:`TLS_MODE_ENV`, and in the ``agent`` mode
:data:`TLS_CERT_ENV` and :data:`TLS_KEY_ENV`. The key is a secret of the token's class, and it goes no
further than the agent:

- :func:`agent_tls_environment` is the only source of the three names: :func:`with_agent_tls` leaves out an
  entry of the same name in the request's ``env`` or the provider's own additions.
- A worker's or a copy tool's environment never holds them (:func:`without_agent_tls`).

Import-light: this module imports nothing beyond the standard library and the wire types.
"""

from __future__ import annotations

from collections.abc import Mapping

from tlc_plugin_sdk.infrastructure.types import CreateNodeRequest

__all__ = [
    "AGENT_TLS_ENV",
    "TLS_CERT_ENV",
    "TLS_KEY_ENV",
    "TLS_MODE_ENV",
    "agent_tls_environment",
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

    Args:
        environment: The rest of the agent's environment (the request's ``env``, the token, the provider's own).
        request: The create request.

    Returns:
        The environment, its TLS names from the request's ``agent_tls`` only.
    """
    return {**without_agent_tls(environment), **agent_tls_environment(request)}
