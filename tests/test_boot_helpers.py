# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Shared boot policy at provider boundaries."""

from datetime import UTC, datetime

import pytest

from tlc_plugin_sdk.infrastructure.boot import InvalidBootInput, env_key, pin_wheel, script_size
from tlc_plugin_sdk.infrastructure.deployment_boot import apply_deployment_boot
from tlc_plugin_sdk.infrastructure.node_boot import (
    CONTAINER,
    COPY_ENV_NAMES_ENV,
    MACHINE,
    USER,
    WORKER_ENV_NAMES_ENV,
    apply_node_boot,
    node_agent_command,
    node_environment,
    parse_forwarded_env_names,
    render_node_agent_start,
    render_node_script,
    rendered_boots,
)
from tlc_plugin_sdk.infrastructure.types import CreateNodeRequest, NodeStateResponse
from tlc_plugin_sdk.shared.http import retry_after_seconds


def request(**kwargs):
    return CreateNodeRequest(node_id="test", node_type="test", token="node-token", **kwargs)


def test_environment_precedence_and_explicit_forwarding():
    env = node_environment(
        request(env={"Value": "request", "TLC_API_KEY": "host-secret", WORKER_ENV_NAMES_ENV: '["EVIL"]'}),
        settings_env={"Value": "setting", "Other": "setting"},
        env={"Value": "provider"},
        worker_env=["Value"],
        copy_env=["Other"],
    )
    assert env["Value"] == "provider" and env["Other"] == "setting"
    assert "TLC_API_KEY" not in env
    assert parse_forwarded_env_names(env[WORKER_ENV_NAMES_ENV]) == ("Value",)
    assert parse_forwarded_env_names(env[COPY_ENV_NAMES_ENV]) == ("Other",)
    assert env_key("mixed_CASE") == "mixed_CASE"


@pytest.mark.parametrize("value", ["{}", "[1]", '["X", "TLC_NODE_TOKEN"]', '["UV_INDEX_X_PASSWORD"]', '["bad-name"]'])
def test_forwarding_parser_fails_closed(value):
    assert parse_forwarded_env_names(value) == ()


def test_container_exports_declarations_but_no_identity_values():
    script = render_node_script(
        request(),
        layout=CONTAINER,
        default_compute_spec="3lc-compute",
        env={"NOVEL_IDENTITY": "secret-value"},
        worker_env=["NOVEL_IDENTITY"],
    )
    assert WORKER_ENV_NAMES_ENV in script and "NOVEL_IDENTITY" in script
    assert "secret-value" not in script


def test_explicit_host_wheels_cannot_fall_back():
    wheel = pin_wheel("https://host.test/3lc_compute-1-py3-none-any.whl", "a" * 64)
    script = render_node_script(
        request(env={"TLC_NODE_AGENT_WHEEL_URLS": wheel}),
        layout=USER,
        default_compute_spec="3lc-compute",
        wheel_fallback=True,
        download_command="false",
    )
    assert "a download failed after three tries" in script
    assert "agent wheels unavailable: installing from the index" not in script


def test_console_diagnostics_preserve_lifecycle_and_scrub_before_truncation():
    answer = NodeStateResponse(state="exited", detail="provider lifecycle", restartable=False)
    console = (
        "3LC_BOOT installing Compute Service\n"
        "3LC_BOOT failed: installing Compute Service (exit 1)\n3LC_BOOT_LOG secret-value"
    )
    result = apply_node_boot(answer, console, secrets=["secret-value"])
    assert result.state == "exited" and result.restartable is False and result.detail == answer.detail
    assert result.bootstrap_failed and "secret-value" not in result.bootstrap_detail
    assert not answer.bootstrap_history
    deployment = apply_deployment_boot(
        answer,
        (
            "3LC_BOOT failed: starting the services (exit 1)\n"
            "3LC_JOURNAL_BEGIN 3lc-compute\n3LC_JOURNAL 3lc-compute secret-value"
        ),
        secrets=["secret-value"],
    )
    assert "Compute Service's journal" in deployment.bootstrap_detail
    assert "secret-value" not in deployment.bootstrap_detail


def test_utf8_limits_and_structured_capture():
    assert script_size("é", 2) == "é"
    with pytest.raises(InvalidBootInput):
        script_size("é", 1)
    with rendered_boots() as captured:
        render_node_script(request(), layout=USER, default_compute_spec="3lc-compute")
    assert captured[0].layout == USER and not captured[0].ends_itself
    with pytest.raises(InvalidBootInput):
        render_node_script(request(), layout=USER, default_compute_spec="3lc-compute", max_bytes=1)


@pytest.mark.parametrize("value", [None, "", "garbage", "nan", "inf", "-2"])
def test_retry_after_invalid(value):
    assert retry_after_seconds(value) is None


def test_retry_after_seconds_and_http_date():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert retry_after_seconds("3", now=now) == 3
    assert retry_after_seconds("Thu, 01 Jan 2026 00:01:00 GMT", now=now) == 60
    assert retry_after_seconds("Wed, 31 Dec 2025 23:59:00 GMT", now=now) == 0


def test_capture_contexts_do_not_collect_unrelated_renders():
    from contextvars import Context

    with rendered_boots() as captured:
        Context().run(render_node_script, request(), layout=USER, default_compute_spec="3lc-compute")
        assert captured == []
        render_node_script(request(), layout=USER, default_compute_spec="3lc-compute")
    assert len(captured) == 1


def test_own_machine_start_uses_filtered_environment(tmp_path):
    import dataclasses
    import json
    import os
    import subprocess

    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    python = venv / "bin" / "python"
    python.write_text("#!/usr/bin/env python3\nimport json, os\nprint(json.dumps(dict(os.environ)))\n")
    python.chmod(0o700)
    layout = dataclasses.replace(USER, root=str(tmp_path), venv=str(venv))
    fragment = render_node_agent_start(
        request(env={"TLC_NODE_CORE_SPEC": "3lc==3.6", "TLC_API_KEY": "host-key"}),
        layout=layout,
        env={"NOVEL_IDENTITY": "node"},
        worker_env=["NOVEL_IDENTITY"],
        drop_env=["PROVIDER_CREDENTIAL"],
    )
    inherited = {
        **os.environ,
        "TLC_API_KEY": "inherited-host",
        "TLC_NODE_CORE_SPEC": "inherited-directive",
        "PROVIDER_CREDENTIAL": "inherited-cloud",
        "TLC_NODE_CREDENTIAL": "previous-node-credential",
        "TLC_NODE_TERMINATE_CMD": "previous-node-terminate",
        "TLC_NODE_FUTURE_CONTROL": "previous-node-control",
    }
    result = subprocess.run(["bash", "-c", fragment], text=True, capture_output=True, check=True, env=inherited)
    environment = json.loads(result.stdout)
    assert environment["TLC_NODE_TOKEN"] == "node-token"
    assert environment["NOVEL_IDENTITY"] == "node"
    assert "TLC_NODE_CORE_SPEC" not in environment and "host-key" not in result.stdout
    assert environment["TLC_COMPUTE_UV"] == layout.uv
    assert (
        not {
            "TLC_API_KEY",
            "TLC_NODE_CORE_SPEC",
            "PROVIDER_CREDENTIAL",
            "TLC_NODE_CREDENTIAL",
            "TLC_NODE_TERMINATE_CMD",
            "TLC_NODE_FUTURE_CONTROL",
        }
        & environment.keys()
    )
    explicit = render_node_agent_start(request(env={"TLC_NODE_CREDENTIAL": "this-node-credential"}), layout=layout)
    result = subprocess.run(["bash", "-c", explicit], text=True, capture_output=True, check=True, env=inherited)
    assert json.loads(result.stdout)["TLC_NODE_CREDENTIAL"] == "this-node-credential"


@pytest.mark.parametrize("layout", [USER, MACHINE, CONTAINER])
def test_render_clears_undeclared_inherited_node_controls(layout):
    import os
    import subprocess

    script = render_node_script(
        request(env={"TLC_NODE_CREDENTIAL": "explicit"}), layout=layout, default_compute_spec="3lc-compute"
    )
    # Run the actual renderer's environment boundary without provisioning or installing software.
    start = script.index("for _tlc_inherited_name")
    end = script.index("unset _tlc_inherited_name", start) + len("unset _tlc_inherited_name")
    boundary = script[start:end]
    probe = (
        boundary
        + '\nprintf "%s|%s|%s" "${TLC_NODE_CREDENTIAL-}" "${TLC_NODE_FUTURE_CONTROL-}" "${TLC_NODE_TERMINATE_CMD-}"'
    )
    result = subprocess.run(
        ["bash", "-c", probe],
        text=True,
        capture_output=True,
        check=True,
        env={
            **os.environ,
            "TLC_NODE_CREDENTIAL": "explicit",
            "TLC_NODE_FUTURE_CONTROL": "stale",
            "TLC_NODE_TERMINATE_CMD": "stale",
        },
    )
    assert result.stdout == ("explicit||" if layout.inherit_env else "||")


_LEFT_OUT = 'report "host wheels left out: this machine cannot download them"\n'


def _node_script_with_host_wheels(*addresses, **kwargs):
    return render_node_script(
        request(env={"TLC_NODE_AGENT_WHEEL_URLS": ",".join(addresses)}),
        layout=USER,
        default_compute_spec="3lc-compute",
        download_command='aws s3 cp "$1" "$2"',
        **kwargs,
    )


def test_a_host_wheel_on_a_scheme_the_provider_fetches_is_kept_and_cannot_fall_back():
    wheel = pin_wheel("s3://bucket/wheels/3lc_compute-1-py3-none-any.whl", "a" * 64)
    script = _node_script_with_host_wheels(wheel, wheel_schemes=["S3"])
    assert "s3://bucket/wheels/3lc_compute-1-py3-none-any.whl" in script
    assert "a download failed after three tries" in script
    assert script == _node_script_with_host_wheels(wheel)
    assert "left out" not in script


def test_a_host_wheel_on_another_scheme_is_left_out_and_the_node_installs_from_the_index():
    foreign = pin_wheel("abfss://wheels@account.dfs.core.windows.net/3lc_compute-1-py3-none-any.whl", "a" * 64)
    script = _node_script_with_host_wheels(foreign, wheel_schemes=["s3"])
    assert "abfss://" not in script
    assert "downloading agent wheels" not in script
    # But for the line that says so, the script is the one of a request whose host selected no wheels.
    assert script.count(_LEFT_OUT) == 1
    assert script.replace(_LEFT_OUT, "") == _node_script_with_host_wheels("")
    # Without wheel_schemes the wheel is taken, whatever its scheme.
    assert (
        "abfss://wheels@account.dfs.core.windows.net/3lc_compute-1-py3-none-any.whl"
        in _node_script_with_host_wheels(foreign)
    )


def test_one_host_wheel_on_another_scheme_leaves_out_all_of_them():
    fetched = pin_wheel("s3://bucket/wheels/3lc_compute-1-py3-none-any.whl", "a" * 64)
    foreign = pin_wheel("gs://bucket/wheels/3lc_compute_plugin_sdk-1-py3-none-any.whl", "b" * 64)
    script = _node_script_with_host_wheels(fetched, foreign, wheel_schemes=["s3"])
    assert "s3://" not in script and "gs://" not in script
    assert script.replace(_LEFT_OUT, "") == _node_script_with_host_wheels("")
    assert "s3://" in _node_script_with_host_wheels(fetched, foreign, wheel_schemes=["s3", "gs"])
    # A wheel address is checked whether or not it is then left out.
    with pytest.raises(InvalidBootInput, match="has no digest"):
        _node_script_with_host_wheels("gs://bucket/extra-1-py3-none-any.whl", wheel_schemes=["s3"])


def test_the_settings_wheels_keep_their_fallback_when_the_host_s_are_left_out():
    foreign = pin_wheel("abfss://wheels@account.dfs.core.windows.net/3lc_compute-1-py3-none-any.whl", "a" * 64)
    own = pin_wheel("s3://bucket/own/3lc_compute-2-py3-none-any.whl", "c" * 64)
    script = _node_script_with_host_wheels(
        foreign, wheel_schemes=["s3"], settings_env={"TLC_NODE_AGENT_WHEEL_URLS": own}
    )
    assert "s3://bucket/own/3lc_compute-2-py3-none-any.whl" in script
    assert "agent wheels unavailable: installing from the index" in script
    assert script.index(_LEFT_OUT) < script.index("downloading agent wheels")


def test_wheel_schemes_do_not_judge_the_addresses_a_provider_passes_for_the_host_s_wheels():
    host = pin_wheel("abfss://wheels@account.dfs.core.windows.net/3lc_compute-1-py3-none-any.whl", "a" * 64)
    mapped = pin_wheel("https://account.blob.core.windows.net/wheels/3lc_compute-1-py3-none-any.whl", "a" * 64)
    # The schemes are those of what the download command fetches, which the host did not write.
    script = _node_script_with_host_wheels(host, wheel_schemes=["https"], wheel_urls=[mapped], wheel_fallback=True)
    assert "https://account.blob.core.windows.net/wheels/3lc_compute-1-py3-none-any.whl" in script
    assert "abfss://" not in script and "left out" not in script
    # They are the host's wheels: a download that fails ends the boot.
    assert "installing from the index" not in script
    assert script == _node_script_with_host_wheels(host, wheel_urls=[mapped])


@pytest.mark.parametrize("schemes", ["s3", ["s3://"], [""], ["s3", "my bucket"], [None], ["3s"]])
def test_wheel_schemes_is_a_list_of_url_schemes(schemes):
    wheel = pin_wheel("s3://bucket/wheels/3lc_compute-1-py3-none-any.whl", "a" * 64)
    with pytest.raises(InvalidBootInput, match="A wheel scheme is a URL scheme such as s3"):
        _node_script_with_host_wheels(wheel, wheel_schemes=schemes)
    with pytest.raises(InvalidBootInput, match="A wheel scheme is a URL scheme such as s3"):
        _node_script_with_host_wheels(wheel_schemes=schemes)
    # Also when the provider passes its own addresses, and the schemes are then not consulted.
    with pytest.raises(InvalidBootInput, match="A wheel scheme is a URL scheme such as s3"):
        _node_script_with_host_wheels(wheel_schemes=schemes, wheel_urls=[wheel])


_AGENT = "-m tlc_compute.node_agent --host 127.0.0.1 --port"


@pytest.mark.parametrize(
    ("python", "written"),
    [
        ("/opt/env/bin/python3.12", '"/opt/env/bin/python3.12"'),
        ("python3", '"python3"'),
        ("$HOME/venv/bin/python", '"$HOME/venv/bin/python"'),
        ("~/venv/bin/python3.12", '"$HOME/venv/bin/python3.12"'),
        ("  /usr/bin/python3\n", '"/usr/bin/python3"'),
        (" ~/venv/bin/python ", '"$HOME/venv/bin/python"'),
    ],
)
def test_an_interpreter_the_provider_did_not_install_runs_the_agent_as_written(python, written):
    assert node_agent_command(host="127.0.0.1", port=8100, python=python) == f"{written} {_AGENT} 8100"
    # With one, the layout is not used.
    assert node_agent_command(layout=MACHINE, host="127.0.0.1", port=8100, python=python) == f"{written} {_AGENT} 8100"
    start = render_node_agent_start(request(), python=python)
    assert start.endswith(f"exec {written} {_AGENT} {request().agent_port}\n")


@pytest.mark.parametrize("python", ["", "   ", "$(id)", "`id`", 'py"thon', "python3\nid", "a\\b", "~/$(id)"])
def test_an_interpreter_that_cannot_be_a_path_is_refused(python):
    with pytest.raises(InvalidBootInput, match="cannot be a path"):
        node_agent_command(host="127.0.0.1", port=8100, python=python)
    with pytest.raises(InvalidBootInput, match="cannot be a path"):
        render_node_agent_start(request(), python=python)


def test_without_an_interpreter_the_agent_runs_with_the_layout_s_and_its_uv():
    assert node_agent_command(layout=USER, host="127.0.0.1", port=8100) == f'"{USER.python}" {_AGENT} 8100'
    assert node_agent_command(host="127.0.0.1", port=8100, python=None) == f'"{USER.python}" {_AGENT} 8100'
    start = render_node_agent_start(request())
    assert f'export TLC_COMPUTE_UV="{USER.uv}"\n' in start
    assert start.endswith(f'exec "{USER.python}" {_AGENT} {request().agent_port}\n')
    assert render_node_agent_start(request(), python=None) == start


def test_with_an_interpreter_the_start_exports_no_uv_and_is_otherwise_the_layout_s():
    start = render_node_agent_start(request(), python="/usr/bin/python3")
    assert "TLC_COMPUTE_UV" not in start
    layout_start = render_node_agent_start(request())
    assert start == layout_start.replace(f'export TLC_COMPUTE_UV="{USER.uv}"\n', "").replace(
        f'"{USER.python}"', '"/usr/bin/python3"'
    )


@pytest.mark.parametrize("python", ["~", "~bob/venv/bin/python", " ~bob/python", "~root"])
def test_a_tilde_that_is_not_the_user_s_own_home_is_refused(python):
    with pytest.raises(InvalidBootInput, match=r"Write \$HOME/ in place of ~"):
        node_agent_command(host="127.0.0.1", port=8100, python=python)
    with pytest.raises(InvalidBootInput, match=r"Write \$HOME/ in place of ~"):
        render_node_agent_start(request(), python=python)
