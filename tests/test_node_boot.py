# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""The shared node boot script: each layout and option, run with stub tools, and read back."""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from tlc_plugin_sdk.infrastructure.boot import UV_VERSION, apt_block, pin_wheel
from tlc_plugin_sdk.infrastructure.node_boot import (
    CONTAINER,
    MACHINE,
    NODE_STAGES,
    TLS_CERT_ENV,
    TLS_KEY_ENV,
    TLS_MODE_ENV,
    USER,
    InvalidBootInput,
    NodeLayout,
    node_environment,
    read_boot_console,
    render_node_agent_start,
    render_node_script,
)
from tlc_plugin_sdk.infrastructure.testing import assert_node_script
from tlc_plugin_sdk.infrastructure.types import AgentTls, CreateNodeRequest

_TOKEN = "tlc_node_" + "t" * 32
_TLS = AgentTls(mode="agent", certificate="MIIBcert" + "C" * 40, key="MIGHkey" + "K" * 40)
_PASSWORD = "it's $ecret"
_GOLDEN = Path(__file__).parent / "fixtures" / "node_boot"
_LAYOUTS = {"machine": MACHINE, "container": CONTAINER, "user": USER}
_STAGING_ENV = {
    "TLC_NODE_PIP_INDEX_URLS": "https://staging.example.test/simple",
    "TLC_NODE_PIP_INDEX_STAGING_URL": "https://staging.example.test/simple",
    "TLC_NODE_PIP_INDEX_STAGING_USERNAME": "reader",
    "TLC_NODE_PIP_INDEX_STAGING_PASSWORD": _PASSWORD,
    "TLC_NODE_CORE_SPEC": "3lc==3.6.0.dev4",
}

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash, as the machine has")


def _request(**overrides: Any) -> CreateNodeRequest:
    fields: dict[str, Any] = {
        "node_id": "node_1",
        "node_type": "g5.xlarge",
        "token": _TOKEN,
        "env": {"TLC_RUNTIME_CONFIG": "prod", **_STAGING_ENV},
        "compute_spec": "3lc-compute==1.3.0.dev5",
        "agent_tls": _TLS,
    }
    fields.update(overrides)
    return CreateNodeRequest(**fields)


def _render(request: CreateNodeRequest | None = None, **kwargs: Any) -> str:
    kwargs.setdefault("layout", MACHINE)
    kwargs.setdefault("default_compute_spec", "3lc-compute")
    return render_node_script(request or _request(), **kwargs)


def test_the_module_imports_only_the_standard_library() -> None:
    code = (
        "import sys, tlc_plugin_sdk.infrastructure.node_boot as m; "
        "bad = [n for n in ('litestar', 'uvicorn', 'tlc', 'socketio') if n in sys.modules]; "
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


# ── rendering ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", sorted(_LAYOUTS))
def test_each_layout_renders_its_golden_script(name: str) -> None:
    """The whole script per layout; ``TLC_UPDATE_GOLDEN=1`` rewrites the files after a deliberate change."""
    script = _render(layout=_LAYOUTS[name])
    golden = _GOLDEN / f"{name}.sh"
    if os.environ.get("TLC_UPDATE_GOLDEN") == "1":
        golden.parent.mkdir(parents=True, exist_ok=True)
        golden.write_text(script)
    assert script == golden.read_text()


@pytest.mark.parametrize(
    ("name", "kind", "wheels", "extras"),
    list(itertools.product(sorted(_LAYOUTS), ("gpu", "cpu"), (False, True), (False, True))),
)
def test_every_layout_and_option_is_valid_bash(name: str, kind: str, wheels: bool, extras: bool) -> None:
    layout = _LAYOUTS[name]
    options: dict[str, Any] = {}
    if wheels:
        options["wheel_urls"] = [pin_wheel("s3://b/3lc_compute-1.3-py3-none-any.whl", "a" * 64)]
        options["download_command"] = 'aws s3 cp "$1" "$2"'
    if extras:
        options |= {
            "files": {"/opt/3lc/self_delete.py": "#!/usr/bin/env python3\nprint('bye')\n"},
            "before_install": "echo before install\n",
            "before_agent": "echo before agent",
            "drop_env": ["AZURE_CLIENT_SECRET"],
        }
        if layout.start != "none":
            options["terminate_command"] = "/usr/bin/python3 /opt/3lc/self_delete.py"
    assert_node_script(_render(_request(kind=kind), layout=layout, **options))


def test_a_machine_exports_the_environment_and_authenticates_indexes_by_name() -> None:
    script = _render(env={"AZURE_CLIENT_ID": "cid"}, drop_env=["AZURE_CLIENT_SECRET"])
    assert f"export TLC_NODE_TOKEN={_TOKEN}\n" in script
    assert "export AZURE_CLIENT_ID=cid\n" in script
    assert "export TLC_NODE_PIP_INDEX_STAGING_PASSWORD='it'\"'\"'s $ecret'\n" in script
    assert "export TLC_NODE_CORE_SPEC=" not in script.split('stage="installing uv"')[0]
    assert 'export UV_INDEX_STAGING_PASSWORD="$TLC_NODE_PIP_INDEX_STAGING_PASSWORD"\n' in script
    assert (
        'uv pip install --python "/opt/3lc-agent/bin/python" --index-strategy unsafe-first-match '
        "--index staging=https://staging.example.test/simple 3lc-compute==1.3.0.dev5 3lc==3.6.0.dev4\n"
    ) in script
    assert 'export TLC_COMPUTE_UV="/opt/3lc-node/bin/uv"\n' in script
    assert script.index('stage="installing uv"') < script.index('stage="installing system packages"')
    assert "timeout 300 $APT install" in script and "libglib2.0-0|libglib2.0-0t64" in script
    # uv's installer needs curl before apt runs, so apt is never asked for it here.
    packages = script.split("for package in ", 1)[1].split("; do", 1)[0]
    assert "curl" not in packages and "ca-certificates" not in packages
    assert script.index("command -v curl") < script.index("https://astral.sh/uv/")


def test_a_container_carries_no_value_of_its_environment() -> None:
    script = _render(layout=CONTAINER)
    assert_node_script(script, secrets=[_TOKEN, _PASSWORD, "reader"])
    assert 'export UV_INDEX_STAGING_USERNAME="$TLC_NODE_PIP_INDEX_STAGING_USERNAME"\n' in script
    assert script.endswith(
        'exec "/opt/3lc-agent/bin/python" -m tlc_compute.node_agent --host 0.0.0.0 --port 8800 3>&-\n'
    )
    assert "apt-get" not in script and "/dev/console" not in script


def test_a_user_install_keeps_its_venv_carries_index_credentials_inline_and_starts_nothing() -> None:
    script = _render(layout=USER, before_agent='echo "agent installed"')
    assert _TOKEN not in script and "export TLC_RUNTIME_CONFIG" not in script
    assert "export UV_INDEX_STAGING_PASSWORD='it'\"'\"'s $ecret'\n" in script
    assert '[ -x "$HOME/.3lc-node-agent/venv/bin/python" ] || uv venv --clear' in script
    assert 'export TLC_COMPUTE_UV="$HOME/.3lc-node-agent/bin/uv"\n' in script
    assert "--upgrade-package 3lc-compute --upgrade-package 3lc " in script
    assert "tlc_compute.node_agent" not in script
    assert script.endswith('echo "agent installed"\n')
    with pytest.raises(InvalidBootInput, match="terminate"):
        _render(layout=USER, terminate_command="true")


def test_without_a_core_spec_nothing_is_installed_beside_the_agent() -> None:
    env = {key: value for key, value in _STAGING_ENV.items() if key != "TLC_NODE_CORE_SPEC"}
    script = _render(_request(env=env, compute_spec=""))
    assert "3lc>=0.0.0.dev0" not in script
    assert script.split("uv pip install", 1)[1].splitlines()[0].endswith(" 3lc-compute")
    with pytest.raises(InvalidBootInput, match="TLC_NODE_CORE_SPEC"):
        _render(_request(env={"TLC_NODE_CORE_SPEC": "numpy; rm -rf /"}))


def test_an_agent_wheel_replaces_the_requirement_and_another_wheel_does_not() -> None:
    agent = pin_wheel("s3://b/3lc_compute-1.3-py3-none-any.whl", "a" * 64)
    sdk = pin_wheel("s3://b/3lc_compute_plugin_sdk-0.8-py3-none-any.whl", "b" * 64)
    with_agent = _render(wheel_urls=[agent, sdk], download_command="true")
    assert '/simple "${INSTALL[@]}" 3lc==3.6.0.dev4\n' in with_agent
    assert "INSTALL=(3lc-compute==1.3.0.dev5)" in with_agent
    only_sdk = _render(wheel_urls=[sdk], download_command="true")
    assert '"${INSTALL[@]}" 3lc-compute==1.3.0.dev5 3lc==3.6.0.dev4\n' in only_sdk
    assert "INSTALL=()" in only_sdk
    strict = _render(wheel_urls=[agent], download_command="true", wheel_fallback=False)
    assert "installing from the index" not in strict
    with pytest.raises(InvalidBootInput, match="download"):
        _render(wheel_urls=[agent])
    with pytest.raises(InvalidBootInput, match="no digest"):
        _render(wheel_urls=["s3://b/3lc_compute-1.3-py3-none-any.whl"], download_command="true")


def test_the_providers_addresses_for_the_hosts_wheels_are_the_ones_downloaded() -> None:
    host = pin_wheel("abfss://c@acct.dfs.core.windows.net/w/3lc_compute-1.3-py3-none-any.whl", "a" * 64)
    blob = pin_wheel("https://acct.blob.core.windows.net/c/w/3lc_compute-1.3-py3-none-any.whl", "a" * 64)
    request = _request(env={"TLC_NODE_AGENT_WHEEL_URLS": host})
    # The provider's download command fetches the Blob endpoint, so that is the address it passes.
    mapped = _render(request, wheel_urls=[blob], download_command="true", wheel_fallback=True)
    assert "https://acct.blob.core.windows.net/c/w/3lc_compute-1.3-py3-none-any.whl" in mapped
    assert "abfss://" not in mapped
    # They are still the host's wheels: a download that fails ends the boot.
    assert "installing from the index" not in mapped
    # A provider that passes none has the host's downloaded as written, ahead of its settings'.
    setting = pin_wheel("s3://b/3lc_compute-1.2-py3-none-any.whl", "b" * 64)
    as_written = _render(request, download_command="true", settings_env={"TLC_NODE_AGENT_WHEEL_URLS": setting})
    assert "abfss://c@acct.dfs.core.windows.net/w/3lc_compute-1.3-py3-none-any.whl" in as_written
    assert "s3://b/" not in as_written
    from_settings = _render(download_command="true", settings_env={"TLC_NODE_AGENT_WHEEL_URLS": setting})
    assert "s3://b/3lc_compute-1.2-py3-none-any.whl" in from_settings


@pytest.mark.parametrize(
    "spec", ["--index-url=https://evil.example.test/simple", "-e .", "pkg; rm -rf /", "http://x/a.whl"]
)
def test_a_spec_that_is_not_a_requirement_is_refused(spec: str) -> None:
    with pytest.raises(InvalidBootInput, match="not a package requirement"):
        _render(_request(compute_spec=spec))
    with pytest.raises(InvalidBootInput, match="not a package requirement"):
        _render(_request(compute_spec=""), default_compute_spec=spec)
    assert "https://x.example.test/3lc_compute-1.3-py3-none-any.whl" in _render(
        _request(compute_spec="https://x.example.test/3lc_compute-1.3-py3-none-any.whl")
    )


def test_the_terminate_command_is_a_file_the_agent_runs_without_a_shell() -> None:
    script = _render(terminate_command='aws ec2 terminate-instances --instance-ids "$I"')
    assert "timeout 90 /bin/bash -c 'aws ec2 terminate-instances --instance-ids \"$I\"'" in script
    assert 'export TLC_NODE_TERMINATE_CMD="/bin/bash /opt/3lc-node/terminate-self.sh"\n' in script


def test_a_machine_ends_itself_with_or_without_a_removal_of_the_providers() -> None:
    for script in (_render(), _render(terminate_command="remove-me")):
        assert_node_script(script, ends_itself=True)
    assert "remove-me" not in _render()
    # The watcher and the failure's end come before anything that can fail, the install above all.
    script = _render()
    watch = "sleep 1800; for look in 1 2 3 4 5 6; do (exec 9<>/dev/tcp/127.0.0.1/8800) 2>/dev/null && exit 0; sleep 10"
    assert script.index(watch) < script.index('stage="installing uv"')
    assert script.index("sleep 300; for attempt in 1 2 3; do /bin/bash") < script.index("trap boot_exit EXIT")
    # The watcher starts with the agent's environment, which the provider's removal may read.
    assert script.index("export TLC_NODE_TOKEN=") < script.index("sleep 1800;")


def test_the_terminate_command_is_the_scripts_own_whoever_names_another() -> None:
    theirs = {"TLC_NODE_TERMINATE_CMD": "/bin/true"}
    for script in (
        _render(env=theirs),
        _render(_request(env={**_STAGING_ENV, **theirs})),
        _render(layout=CONTAINER, env=theirs, terminate_command="remove-pod"),
    ):
        assert "/bin/true" not in script
        assert script.count("TLC_NODE_TERMINATE_CMD=") == 1
        assert_node_script(script, ends_itself=True)
    # A script that writes no terminate script leaves the name to its provider.
    assert "export TLC_NODE_TERMINATE_CMD=/bin/true\n" in _render(
        layout=dataclasses.replace(MACHINE, power_off=False), env=theirs
    )
    with pytest.raises(AssertionError, match="a single terminate command"):
        assert_node_script(_render() + "\nexport TLC_NODE_TERMINATE_CMD=/bin/true\n", ends_itself=True)


def test_the_script_looks_for_the_agent_where_it_binds() -> None:
    assert "/dev/tcp/127.0.0.1/8800" in _render(agent_host="::")
    script = _render(agent_host="10.0.0.5")
    assert script.count("/dev/tcp/10.0.0.5/8800") == 2 and "/dev/tcp/127.0.0.1" not in script
    assert "/dev/tcp/::1/8800" in _render(agent_host="::1")
    for host in ("", "0.0.0.0; reboot", "$(reboot)", "a/b"):
        with pytest.raises(InvalidBootInput, match="not an address"):
            _render(agent_host=host)


def test_an_empty_idle_ttl_is_the_agents_default() -> None:
    assert "sleep 1800;" in _render(env={"TLC_NODE_IDLE_TTL_S": ""})
    assert "sleep 1800;" not in _render(env={"TLC_NODE_IDLE_TTL_S": "0"})


def test_a_machine_its_host_keeps_is_not_ended_for_a_slow_or_failed_boot() -> None:
    script = _render(_request(idle_ttl_s=0))
    assert "export TLC_NODE_TERMINATE_CMD=" in script
    assert "sleep 1800" not in script and "sleep 300" not in script
    with pytest.raises(AssertionError, match="never brings the agent up, an end to a boot that failed"):
        assert_node_script(script, ends_itself=True)


def test_a_container_and_a_users_machine_are_never_powered_off() -> None:
    for layout in (CONTAINER, USER):
        script = _render(layout=layout)
        assert "shutdown" not in script and "poweroff" not in script and "TLC_NODE_TERMINATE_CMD" not in script
    container = _render(layout=CONTAINER, terminate_command="remove-pod")
    assert "remove-pod" in container and "shutdown" not in container
    assert 'export TLC_NODE_TERMINATE_CMD="/bin/bash /opt/3lc-node/terminate-self.sh"\n' in container
    with pytest.raises(InvalidBootInput, match="power its machine off"):
        dataclasses.replace(CONTAINER, power_off=True)


def test_a_container_with_a_removal_ends_itself_and_one_without_does_not_claim_to() -> None:
    container = _render(layout=CONTAINER, terminate_command="remove-pod")
    assert_node_script(container, ends_itself=True)
    # The container's main process does the failed boot's end itself: what it leaves behind dies with it.
    assert "  sleep 300; for attempt in 1 2 3; do /bin/bash" in container
    assert "nohup /bin/bash -c 'sleep 300;" not in container
    with pytest.raises(AssertionError, match="does not end an unattended node"):
        assert_node_script(_render(layout=CONTAINER), ends_itself=True)
    kept = _render(_request(idle_ttl_s=0), layout=CONTAINER, terminate_command="remove-pod")
    assert "sleep 1800" not in kept and "sleep 300" not in kept


def test_values_that_cannot_go_into_the_script_are_refused() -> None:
    with pytest.raises(InvalidBootInput, match="environment variable name"):
        _render(env={"BAD-NAME": "x"})
    with pytest.raises(InvalidBootInput, match="NUL"):
        _render(env={"X": "a\0b"})
    with pytest.raises(InvalidBootInput, match="__3LC_FILE__"):
        _render(files={"/opt/x": "a\n__3LC_FILE__\nrm -rf /"})
    with pytest.raises(InvalidBootInput, match="absolute"):
        _render(files={"relative/x": "a"})
    with pytest.raises(InvalidBootInput, match="path"):
        dataclasses.replace(MACHINE, venv='/opt/"$(reboot)"')
    with pytest.raises(InvalidBootInput, match="agent log"):
        dataclasses.replace(MACHINE, agent_log="")
    with pytest.raises(InvalidBootInput, match="inherit"):
        dataclasses.replace(USER, inherit_env=True)


def test_the_agent_environment_drops_directives_and_named_variables() -> None:
    env = node_environment(
        _request(idle_ttl_s=float("inf"), env={"TLC_NODE_AGENT_WHEEL_URLS": "s3://x", "SECRET_X": "s", "A": "1"}),
        env={"A": "2"},
        drop_env=["SECRET_X"],
    )
    assert env == {
        "A": "2",
        "TLC_NODE_TOKEN": _TOKEN,
        "TLC_NODE_IDLE_TTL_S": "1800",
        TLS_MODE_ENV: "agent",
        TLS_CERT_ENV: _TLS.certificate,
        TLS_KEY_ENV: _TLS.key,
        "TLC_NODE_WORKER_ENV_NAMES": "[]",
        "TLC_NODE_COPY_ENV_NAMES": "[]",
    }
    assert node_environment(_request(idle_ttl_s=90.7))["TLC_NODE_IDLE_TTL_S"] == "90"


def test_assert_node_script_names_what_is_wrong_and_never_the_secret() -> None:
    with pytest.raises(AssertionError, match="#!/bin/bash"):
        assert_node_script("echo hi\n")
    with pytest.raises(AssertionError, match="not valid bash"):
        assert_node_script("#!/bin/bash\nif then\n")
    with pytest.raises(AssertionError, match="number") as leaked:
        assert_node_script("#!/bin/bash\necho hunter2\n", secrets=["", "hunter2"])
    assert "hunter2" not in str(leaked.value)
    with pytest.raises(AssertionError, match="over the 10"):
        assert_node_script("#!/bin/bash\necho long enough\n", max_bytes=10)


# ── running it ───────────────────────────────────────────────────────────────

_FAKE_UV = f"""#!/bin/bash
case "$1" in
  --version) echo "uv {UV_VERSION} (stub)" ;;
  venv)
    echo "venv $*" >> "$STUB_CALLS"
    for arg in "$@"; do case "$arg" in -*|venv|3.*) ;; *) dir=$arg ;; esac; done
    if [ -e "$dir" ] && [[ " $* " != *" --clear "* ]]; then
      echo "error: A virtual environment already exists at $dir"
      exit 2
    fi
    rm -rf "$dir"
    mkdir -p "$dir/bin"
    cp "$STUB_DIR/fake-python" "$dir/bin/python" ;;
  pip)
    echo "pip $*" >> "$STUB_CALLS"
    if [ -n "${{TLC_NODE_TLS_KEY+x}}" ]; then echo "pip saw the agent key" >> "$STUB_CALLS"; fi
    if [ -n "$STUB_PIP_SAYS" ]; then echo "$STUB_PIP_SAYS"; fi
    exit "${{STUB_PIP_EXIT:-0}}" ;;
esac
"""

# The agent: ``-c`` is the script's import check; with STUB_AGENT_LISTEN it listens on its port for a while.
_FAKE_PYTHON = """#!/bin/bash
{ set +x; } 2>/dev/null
if [ "$1" = -c ]; then
  if [ -n "${TLC_NODE_TLS_KEY+x}" ]; then echo "the import check saw the agent key" >> "$STUB_CALLS"; fi
  exit "${STUB_IMPORT_EXIT:-0}"
fi
if [ -n "${TLC_NODE_TLS_KEY+x}" ]; then
  echo "agent key=$TLC_NODE_TLS_KEY cert=$TLC_NODE_TLS_CERT mode=$TLC_NODE_TLS_MODE" >> "$STUB_CALLS"
fi
echo "agent $* uv=$TLC_COMPUTE_UV"
if [ -n "$STUB_AGENT_LISTEN" ]; then
  listen="import socket, time; s = socket.socket(); s.bind(('127.0.0.1', ${@: -1})); s.listen(); time.sleep(5)"
  exec "$STUB_PYTHON" -c "$listen"
fi
exit "${STUB_AGENT_EXIT:-0}"
"""

_FAKE_CURL = """#!/bin/bash
echo "curl $*" >> "$STUB_CALLS"
if [ -n "${TLC_NODE_TLS_KEY+x}" ]; then echo "curl saw the agent key" >> "$STUB_CALLS"; fi
if [ -n "$STUB_CURL_EXIT" ]; then exit "$STUB_CURL_EXIT"; fi
if [ -n "$STUB_INSTALLER_EMPTY" ]; then exit 0; fi
printf 'mkdir -p "$UV_UNMANAGED_INSTALL" && cp %s "$UV_UNMANAGED_INSTALL/uv"\\n' "$STUB_DIR/fake-uv"
"""


def _run(tmp_path: Path, script: str, **stub_env: str) -> tuple[int, str, str]:
    """Run ``script`` with stub ``curl``/``sleep``/``nvidia-smi`` first on PATH; return (exit, stdout, calls)."""
    stubs = tmp_path / "stubs"
    stubs.mkdir(exist_ok=True)
    for name, body in {
        "fake-uv": _FAKE_UV,
        "fake-python": _FAKE_PYTHON,
        "curl": _FAKE_CURL,
        "sleep": "#!/bin/bash\nexec /bin/sleep 0.1\n",
        "nvidia-smi": "#!/bin/bash\nexit 9\n",
    }.items():
        (stubs / name).write_text(body)
        (stubs / name).chmod(0o755)
    calls = tmp_path / "calls"
    env = {
        "PATH": f"{stubs}:/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(tmp_path / "home"),
        "STUB_DIR": str(stubs),
        "STUB_CALLS": str(calls),
        "STUB_PYTHON": sys.executable,
        **stub_env,
    }
    done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, check=False)
    return done.returncode, done.stdout, calls.read_text() if calls.exists() else ""


def _local(tmp_path: Path, **overrides: Any) -> NodeLayout:
    """A layout under ``tmp_path`` that reports on standard output."""
    fields: dict[str, Any] = {
        "root": str(tmp_path / "node"),
        "venv": str(tmp_path / "venv"),
        "log_file": str(tmp_path / "boot.log"),
        "agent_log": str(tmp_path / "agent.log"),
        "progress": "stdout",
        "home": "",
        "start": "exec",
        "apt": False,
        # The scripts run on this machine: none of them may end it, but for the tests that stub the power-off.
        "power_off": False,
    }
    fields.update(overrides)
    return dataclasses.replace(MACHINE, **fields)


def _ending(tmp_path: Path) -> NodeLayout:
    """A layout that powers off, and the stubs that stand in for it: ``shutdown`` and ``poweroff`` only record."""
    stubs = tmp_path / "stubs"
    stubs.mkdir(exist_ok=True)
    record = 'echo "$(basename "$0") $*" >> "$STUB_CALLS"\n'
    for name, body in {
        "shutdown": record,
        "poweroff": record,
        "setsid": 'exec "$@"\n',
        "nohup": 'exec "$@"\n',
        "timeout": 'shift\nexec "$@"\n',
        "remove-me": record + 'exit "${STUB_REMOVE_EXIT:-0}"\n',
    }.items():
        (stubs / name).write_text("#!/bin/bash\n" + body)
        (stubs / name).chmod(0o755)
    return _local(tmp_path, start="background", power_off=True)


def _calls_when(tmp_path: Path, done: str, *, wait_s: float = 10) -> str:
    """The stubs' calls once ``done`` is among them (what a detached script does comes after its caller)."""
    calls = tmp_path / "calls"
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if calls.exists() and done in calls.read_text():
            break
        time.sleep(0.05)
    return calls.read_text() if calls.exists() else ""


@pytest.mark.parametrize(("exit_code", "tries"), [("0", 1), ("7", 3)])
def test_the_terminate_script_tries_the_removal_then_powers_off_whatever_came_of_it(
    tmp_path: Path, exit_code: str, tries: int
) -> None:
    layout = _ending(tmp_path)
    script = _render(_request(kind="cpu", idle_ttl_s=0), layout=layout, terminate_command="remove-me now")
    terminate = tmp_path / "node" / "terminate-self.sh"
    head = script[: script.index("export TLC_NODE_TERMINATE_CMD=")]
    code, _, _ = _run(tmp_path, head + f"/bin/bash {terminate}\n", STUB_REMOVE_EXIT=exit_code)
    assert code == 0, "the caller is answered at once"
    calls = _calls_when(tmp_path, "shutdown").splitlines()
    assert calls == ["remove-me now"] * tries + ["shutdown -P now"]


def test_a_boot_that_fails_ends_the_machine(tmp_path: Path) -> None:
    layout = _ending(tmp_path)
    code, out, _ = _run(tmp_path, _render(_request(kind="cpu"), layout=layout), STUB_PIP_EXIT="3")
    assert code == 3
    assert _stages(out)[-1] == "failed: installing Compute Service (exit 3)"
    assert "shutdown -P now" in _calls_when(tmp_path, "shutdown")


def test_the_boot_deadline_ends_a_machine_without_an_agent_and_leaves_one_with(tmp_path: Path) -> None:
    import socket

    layout = _ending(tmp_path)
    with socket.socket() as agent:
        agent.bind(("127.0.0.1", 0))
        agent.listen()
        port = agent.getsockname()[1]
        script = _render(_request(kind="cpu", agent_port=port), layout=layout)
        # Up to the watcher and no further: nothing is installed and no agent is started.
        head = script[: script.index('stage="installing uv"')]
        assert f"(exec 9<>/dev/tcp/127.0.0.1/{port})" in head
        _run(tmp_path, head + "/bin/sleep 1\n")
        assert "shutdown" not in _calls_when(tmp_path, "shutdown", wait_s=1), "an agent that answers is left alone"
    _run(tmp_path, head)
    assert "shutdown -P now" in _calls_when(tmp_path, "shutdown")


def test_a_container_whose_boot_fails_or_never_starts_the_agent_runs_its_removal(tmp_path: Path) -> None:
    layout = _ending(tmp_path)
    layout = dataclasses.replace(layout, start="exec", power_off=False)
    import socket

    # Something answers on the agent's port, so the deadline's watcher leaves the first run to the failure's end.
    with socket.socket() as answering:
        answering.bind(("127.0.0.1", 0))
        answering.listen()
        port = answering.getsockname()[1]
        script = _render(_request(kind="cpu", agent_port=port), layout=layout, terminate_command="remove-me pod")
        code, out, calls = _run(tmp_path, script, STUB_PIP_EXIT="3", STUB_REMOVE_EXIT="7")
    assert code == 3
    assert _stages(out)[-1] == "failed: installing Compute Service (exit 3)"
    assert calls.splitlines().count("remove-me pod") == 3, "the script stays to try the removal three times"
    (tmp_path / "calls").unlink()
    _run(tmp_path, script[: script.index('stage="installing uv"')])
    assert "remove-me pod" in _calls_when(tmp_path, "remove-me pod")


def test_the_terminate_script_ends_the_machine_without_a_console_to_write_to(tmp_path: Path) -> None:
    from tlc_plugin_sdk.infrastructure.node_boot import _terminate_script

    layout = dataclasses.replace(_ending(tmp_path), progress="console")
    terminate = tmp_path / "terminate-self.sh"
    terminate.write_text(_terminate_script(layout, ""))
    assert 'out=/dev/console; { : > "$out"; } 2>/dev/null || out=/dev/null' in terminate.read_text()
    code, _, _ = _run(tmp_path, f"/bin/bash {terminate}\n")
    assert code == 0
    assert "shutdown -P now" in _calls_when(tmp_path, "shutdown")


def _stages(out: str) -> list[str]:
    return [line.split(" ", 1)[1] for line in out.splitlines() if line.startswith("3LC_BOOT ")]


def test_a_failed_uv_download_fails_the_boot_in_installing_uv(tmp_path: Path) -> None:
    """The installer piped from a failed download is an empty script that succeeds; pipefail catches it."""
    code, out, calls = _run(tmp_path, _render(layout=_local(tmp_path)), STUB_CURL_EXIT="7")
    assert code == 7
    assert _stages(out)[-1] == "failed: installing uv (exit 7)"
    assert "creating Python environment" not in out and "pip" not in calls
    progress = read_boot_console(out)
    assert progress.failed and progress.failed_stage == "installing uv" and progress.exit_code == 7


def test_a_boot_reports_its_stages_in_order_and_becomes_the_agent(tmp_path: Path) -> None:
    layout = _local(tmp_path)
    code, out, calls = _run(tmp_path, _render(layout=layout, before_agent='echo "before agent"'))
    assert code == 0, out
    assert _stages(out) == [
        "initializing",
        "installing uv",
        "creating Python environment",
        "installing Compute Service",
        "checking the GPU",
        "gpu: nvidia-smi sees no GPU",
        "starting node agent",
    ]
    agent = f"agent -m tlc_compute.node_agent --host 0.0.0.0 --port 8800 uv={layout.uv}"
    assert agent in (tmp_path / "boot.log").read_text()
    assert "--index staging=https://staging.example.test/simple 3lc-compute==1.3.0.dev5 3lc==3.6.0.dev4" in calls
    assert "before agent" in (tmp_path / "boot.log").read_text()
    assert [stage for stage in _stages(out) if stage in NODE_STAGES] == [
        stage for stage in NODE_STAGES if stage in _stages(out)
    ]
    # Run again: the pinned uv already there is kept.
    _run(tmp_path, _render(layout=layout))
    assert (tmp_path / "calls").read_text().count("install.sh") == 1


def test_a_terminated_boot_reports_the_stage_it_was_in(tmp_path: Path) -> None:
    script = _render(layout=_local(tmp_path), before_install="kill -TERM $$\necho after")
    code, out, calls = _run(tmp_path, script)
    assert code == 143
    assert _stages(out)[-1] == "failed: initializing (exit 143)"
    assert "after" not in (tmp_path / "boot.log").read_text() and "install.sh" not in calls


def test_a_wheel_with_another_digest_ends_the_boot_before_any_install(tmp_path: Path) -> None:
    wheel = tmp_path / "3lc_compute-1.3-py3-none-any.whl"
    wheel.write_bytes(b"the wheel the host built")
    good = hashlib.sha256(b"the wheel the host built").hexdigest()
    options: dict[str, Any] = {"layout": _local(tmp_path), "download_command": 'cp "$1" "$2"'}
    code, out, calls = _run(tmp_path, _render(wheel_urls=[pin_wheel(str(wheel), good)], **options))
    assert code == 0, out
    assert f"{wheel.name} 3lc==3.6.0.dev4" in calls and "3lc-compute==1.3.0.dev5" not in calls
    (tmp_path / "calls").unlink()
    code, out, calls = _run(tmp_path, _render(wheel_urls=[pin_wheel(str(wheel), "0" * 64)], **options))
    assert code == 1
    assert f"failed: wheel {wheel.name} is not the file the host built" in out
    assert _stages(out)[-1] == "failed: downloading agent wheels (exit 1)"
    assert "pip" not in calls


def test_a_download_that_fails_without_a_fallback_ends_the_boot(tmp_path: Path) -> None:
    address = pin_wheel(str(tmp_path / "missing" / "3lc_compute-1.3-py3-none-any.whl"), "0" * 64)
    options: dict[str, Any] = {"download_command": 'cp "$1" "$2"', "wheel_fallback": False}
    script = _render(layout=_local(tmp_path), wheel_urls=[address], **options)
    code, out, calls = _run(tmp_path, script)
    assert code == 1 and _stages(out)[-1] == "failed: downloading agent wheels (exit 1)"
    assert "pip" not in calls


def test_a_failed_install_quotes_its_log_redacted(tmp_path: Path) -> None:
    said = f"error: TLC_NODE_TOKEN={_TOKEN} rejected by https://reader:hunter2@pkgs.example.test/simple"
    code, out, _ = _run(tmp_path, _render(layout=_local(tmp_path)), STUB_PIP_EXIT="3", STUB_PIP_SAYS=said)
    assert code == 3
    assert _TOKEN not in out and "hunter2" not in out
    assert "3LC_BOOT_LOG error: TLC_NODE_TOKEN=REDACTED" in out
    progress = read_boot_console(out)
    assert (progress.failed_stage, progress.exit_code) == ("installing Compute Service", 3)
    assert "TLC_NODE_TOKEN=REDACTED" in progress.detail


def test_an_agent_that_exits_at_once_fails_the_boot_with_its_log(tmp_path: Path) -> None:
    layout = _local(tmp_path, start="background")
    code, out, _ = _run(tmp_path, _render(_request(kind="cpu"), layout=layout), STUB_AGENT_EXIT="5")
    assert code == 5
    assert "3LC_BOOT_LOG agent -m tlc_compute.node_agent" in out
    assert _stages(out)[-1] == "failed: starting node agent (exit 5)"
    progress = read_boot_console(out)
    assert "agent -m tlc_compute.node_agent" in progress.detail
    assert "installing Compute Service" not in " ".join(progress.log)


def test_an_agent_that_answers_is_reported_started(tmp_path: Path) -> None:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    layout = _local(tmp_path, start="background")
    script = _render(_request(kind="cpu", agent_port=port), layout=layout)
    started = time.monotonic()
    code, out, _ = _run(tmp_path, script, STUB_AGENT_LISTEN="1")
    assert code == 0, out
    assert time.monotonic() - started < 4, "the agent kept the script's output open"
    assert _stages(out)[-2:] == ["starting node agent", "node agent started"]
    assert read_boot_console(out).stage == "node agent started"


def test_an_agent_that_cannot_import_fails_before_exec(tmp_path: Path) -> None:
    code, out, _ = _run(tmp_path, _render(layout=_local(tmp_path)), STUB_IMPORT_EXIT="1")
    assert code == 1
    assert _stages(out)[-1] == "failed: starting node agent (exit 1)"
    assert "agent -m" not in (tmp_path / "boot.log").read_text()


def test_an_installer_that_leaves_no_uv_fails_in_installing_uv(tmp_path: Path) -> None:
    code, out, calls = _run(tmp_path, _render(layout=_local(tmp_path)), STUB_INSTALLER_EMPTY="1")
    assert code == 1
    assert _stages(out)[-1] == "failed: installing uv (exit 1)"
    assert "uv is not at" in read_boot_console(out).detail
    assert "\nvenv " not in calls


def test_a_user_install_runs_again_on_the_kept_venv_and_its_directory_stays_private(tmp_path: Path) -> None:
    layout = dataclasses.replace(
        USER,
        root=str(tmp_path / "state"),
        venv=str(tmp_path / "state" / "venv"),
        log_file=str(tmp_path / "state" / "boot.log"),
    )
    script = _render(layout=layout, before_agent='echo "agent installed" >&3')
    code, out, calls = _run(tmp_path, script)
    assert code == 0, out
    assert out.splitlines()[-1] == "agent installed"
    assert (tmp_path / "state").stat().st_mode & 0o077 == 0
    assert (tmp_path / "state" / "boot.log").stat().st_mode & 0o077 == 0
    code, out, calls = _run(tmp_path, script)
    assert code == 0, out
    assert [line for line in calls.splitlines() if line.startswith("venv ")] == [calls.splitlines()[1]]
    assert calls.count("--upgrade-package 3lc-compute --upgrade-package 3lc ") == 2
    assert "export UV_INDEX" not in out and _PASSWORD not in out
    # An interpreter that is gone (a Python removed under the venv) leaves a venv uv must replace.
    python = tmp_path / "state" / "venv" / "bin" / "python"
    python.unlink()
    python.symlink_to(tmp_path / "gone" / "python3.12")
    code, out, calls = _run(tmp_path, script)
    assert code == 0, out
    assert "venv --clear" in calls.splitlines()[-2] and python.exists()


def _run_apt(tmp_path: Path, *, installed: bool) -> str:
    stubs = tmp_path / "apt-stubs"
    stubs.mkdir()
    # Installed under the Ubuntu 24.04 name of glib only, as on noble.
    present = "case \"$4\" in libglib2.0-0) exit 1 ;; *) printf 'install ok installed' ;; esac"
    (stubs / "dpkg-query").write_text(f"#!/bin/bash\n{present if installed else 'exit 1'}\n")
    (stubs / "apt-get").write_text(f'#!/bin/bash\necho "apt-get $*" >> {tmp_path}/apt\n')
    (stubs / "timeout").write_text('#!/bin/bash\nshift\nexec "$@"\n')
    for stub in stubs.iterdir():
        stub.chmod(0o755)
    env = {"PATH": f"{stubs}:/usr/bin:/bin"}
    block = apt_block(["libgl1", "libglib2.0-0|libglib2.0-0t64", "curl"])
    subprocess.run(["bash", "-c", "set -e -o pipefail\n" + block], env=env, check=True)
    return (tmp_path / "apt").read_text() if (tmp_path / "apt").exists() else ""


def test_system_packages_already_there_skip_apt(tmp_path: Path) -> None:
    assert _run_apt(tmp_path, installed=True) == ""


def test_missing_system_packages_are_installed(tmp_path: Path) -> None:
    calls = _run_apt(tmp_path, installed=False)
    assert "update -y" in calls and "install -y libgl1 libglib2.0-0 curl" in calls
    with pytest.raises(InvalidBootInput, match="package name"):
        apt_block(["curl; reboot"])


# ── reading it back ──────────────────────────────────────────────────────────


def test_the_console_reads_back_stages_gpus_and_the_exit_code() -> None:
    console = "\n".join([
        "[   12.3] cloud-init: something else",
        "3LC_BOOT initializing",
        "3LC_BOOT installing uv",
        "3LC_BOOT creating Python environment",
        "3LC_BOOT installing Compute Service",
        "3LC_BOOT checking the GPU",
        "3LC_BOOT gpu: NVIDIA A10G, 23028 MiB",
        "3LC_BOOT gpu: NVIDIA A10G, 23028 MiB",
        "3LC_BOOT starting node agent",
    ])
    progress = read_boot_console(console)
    assert progress.history[0] == "initializing" and progress.stage == "starting node agent"
    assert progress.gpus == ("NVIDIA A10G, 23028 MiB",)
    assert not progress.failed and progress.exit_code is None
    assert progress.detail == "Starting node agent. GPU: NVIDIA A10G, 23028 MiB."
    failed = read_boot_console(
        console + "\n3LC_BOOT_LOG ModuleNotFoundError: tlc_compute\n3LC_BOOT failed: starting node agent (exit 1)"
    )
    assert failed.failed and failed.failed_stage == "starting node agent" and failed.exit_code == 1
    assert failed.log == ("ModuleNotFoundError: tlc_compute",)
    assert failed.detail == (
        "The boot script failed while starting node agent (exit 1). Log: ModuleNotFoundError: tlc_compute"
    )
    assert read_boot_console("").detail == "Waiting for the boot script."
    restarted = read_boot_console(
        console + "\n3LC_BOOT failed: starting node agent (exit 1)\n3LC_BOOT initializing\n3LC_BOOT installing uv"
    )
    assert not restarted.failed and restarted.exit_code is None and restarted.log == ()
    assert restarted.history == ("initializing", "installing uv") and restarted.gpus == ()
    unknown = read_boot_console("3LC_BOOT failed: somewhere else (exit 2)")
    assert unknown.failed and unknown.failed_stage == "" and unknown.detail == "The boot script failed (exit 2)."


# ── the agent's TLS ──────────────────────────────────────────────────────────


def test_the_agent_tls_of_the_request_is_in_the_agent_environment_and_nothing_else_sets_it() -> None:
    planted = {TLS_MODE_ENV: "provider", TLS_CERT_ENV: "planted", TLS_KEY_ENV: "planted"}
    env = node_environment(
        _request(env={**_STAGING_ENV, **planted}), env=planted, settings_env=planted, drop_env=[TLS_KEY_ENV]
    )
    assert (env[TLS_MODE_ENV], env[TLS_CERT_ENV], env[TLS_KEY_ENV]) == ("agent", _TLS.certificate, _TLS.key)

    provider = node_environment(_request(agent_tls=AgentTls(mode="provider"), env=planted))
    assert provider[TLS_MODE_ENV] == "provider" and TLS_CERT_ENV not in provider and TLS_KEY_ENV not in provider

    none = node_environment(_request(agent_tls=None, env=planted))
    assert not {TLS_MODE_ENV, TLS_CERT_ENV, TLS_KEY_ENV} & set(none), "without agent_tls the agent refuses to start"


def test_the_agent_key_travels_only_where_the_token_does() -> None:
    for layout in (CONTAINER, USER):
        script = _render(layout=layout)
        assert _TLS.key not in script and _TOKEN not in script, layout


def _tls_prefix() -> str:
    return f"{TLS_CERT_ENV}={_TLS.certificate} {TLS_KEY_ENV}={_TLS.key} {TLS_MODE_ENV}=agent "


def test_a_machine_script_sets_the_agent_tls_on_the_agent_start_command_alone() -> None:
    """Not exported: the install, the before_agent lines and the deadline watcher never see the key."""
    machine = _render(layout=MACHINE, before_agent="echo before", terminate_command="echo end")
    holding = [line for line in machine.splitlines() if _TLS.key in line]
    assert len(holding) == 1 and holding[0].startswith(_tls_prefix() + "nohup "), holding
    assert "tlc_compute.node_agent" in holding[0]
    for name in (TLS_MODE_ENV, TLS_CERT_ENV, TLS_KEY_ENV):
        assert f"export {name}=" not in machine, name
    assert machine.index("echo before") < machine.index(holding[0]), "before_agent runs before, without it"
    assert f"export TLC_NODE_TOKEN={_TOKEN}\n" in machine, "the rest of the agent environment is still exported"


def test_an_exec_layout_without_an_inherited_environment_sets_the_tls_on_its_exec() -> None:
    layout = dataclasses.replace(CONTAINER, inherit_env=False)
    script = _render(layout=layout)
    holding = [line for line in script.splitlines() if _TLS.key in line]
    assert len(holding) == 1 and holding[0].startswith(_tls_prefix() + "exec "), holding


def test_the_agent_start_fragment_sets_the_tls_on_its_exec_alone() -> None:
    start = render_node_agent_start(_request(), host="0.0.0.0")
    holding = [line for line in start.splitlines() if _TLS.key in line]
    assert len(holding) == 1 and holding[0].startswith(_tls_prefix() + "exec "), holding
    assert f"export {TLS_KEY_ENV}=" not in start and f"export {TLS_MODE_ENV}=" not in start


def test_the_agent_alone_gets_the_tls_from_its_start_line(tmp_path: Path) -> None:
    """Run as bash: the agent's command sees the three names, a line before it does not."""
    seen = tmp_path / "seen"
    start = render_node_agent_start(_request(), host="0.0.0.0", python=str(tmp_path / "python"))
    fake = tmp_path / "python"
    fake.write_text(f"#!/bin/bash\nenv > {seen}\n")
    fake.chmod(0o755)
    before = tmp_path / "before"
    assert _tls_prefix() in start
    script = start.replace(_tls_prefix(), f"env > {before}\n{_tls_prefix()}", 1)
    subprocess.run(["/bin/bash", "-c", script], check=True, env={"PATH": os.environ.get("PATH", "")})
    agent = seen.read_text()
    assert f"{TLS_KEY_ENV}={_TLS.key}" in agent and f"{TLS_MODE_ENV}=agent" in agent
    assert f"TLC_NODE_TOKEN={_TOKEN}" in before.read_text(), "the exported environment is there before"
    assert "TLC_NODE_TLS_" not in before.read_text()


def test_a_container_holds_the_tls_it_was_given_and_unsets_one_it_was_not() -> None:
    def kept(script: str) -> str:
        return script.split("case $_tlc_inherited_name in ")[1].split(")")[0]

    given = _render(layout=CONTAINER)
    assert f'declare +x _tlc_node_tls_key="${TLS_KEY_ENV}"\n' in given, "the names its platform supplies are held"
    bare = _render(_request(agent_tls=None), layout=CONTAINER)
    assert "declare +x" not in bare
    for script in (given, bare):
        assert TLS_KEY_ENV not in kept(script), "an inherited TLS variable the request did not send is unset"


def _saw(what: str) -> str:
    """Shell for a child process that records whether it inherited the agent key."""
    return f'bash -c \'if [ -n "${{TLC_NODE_TLS_KEY+x}}" ]; then echo "{what} saw the agent key" >> "$STUB_CALLS"; fi\''


_INHERITED = {TLS_MODE_ENV: "agent", TLS_CERT_ENV: _TLS.certificate, TLS_KEY_ENV: _TLS.key}


def test_a_container_holds_the_inherited_tls_back_from_everything_but_the_agent(tmp_path: Path) -> None:
    """Run as bash with the TLS names in the container's environment: only the agent's exec gets them."""
    layout = dataclasses.replace(
        _ending(tmp_path), start="exec", power_off=False, inherit_env=True, log_file="", agent_log=""
    )
    script = _render(
        _request(kind="cpu"),
        layout=layout,
        before_install=_saw("before_install") + "\n",
        before_agent=_saw("before_agent") + "\n",
        terminate_command=_saw("the deadline watcher") + '; echo terminate ran >> "$STUB_CALLS"',
    )
    assert _TLS.key not in script
    code, out, _ = _run(tmp_path, script, **_INHERITED)
    assert code == 0, out
    calls = _calls_when(tmp_path, "terminate ran")
    assert "curl " in calls and "pip install" in calls and "terminate ran" in calls, calls
    assert "saw the agent key" not in calls, calls
    agent = next(line for line in calls.splitlines() if line.startswith("agent "))
    assert agent == f"agent key={_TLS.key} cert={_TLS.certificate} mode=agent", agent


@pytest.mark.parametrize("how", ["before_agent", "SHELLOPTS"])
def test_a_traced_container_script_never_prints_the_agent_key(tmp_path: Path, how: str) -> None:
    layout = _local(tmp_path, inherit_env=True, log_file="", agent_log="")
    script = _render(_request(kind="cpu"), layout=layout, before_agent="set -x" if how == "before_agent" else "")
    stub_env = {**_INHERITED, **({"SHELLOPTS": "xtrace"} if how == "SHELLOPTS" else {})}
    code, out, calls = _run(tmp_path, "exec 2>&1\n" + script, **stub_env)
    assert code == 0, out
    assert "+ stage=" in out, "the script is traced"
    assert _TLS.key not in out
    assert f"agent key={_TLS.key}" in calls


def test_a_container_given_no_agent_key_holds_back_only_the_names_it_gets() -> None:
    script = _render(_request(agent_tls=AgentTls(mode="provider")), layout=CONTAINER)
    assert f"unset {TLS_MODE_ENV}\n" in script
    assert f'{TLS_MODE_ENV}="$_tlc_node_tls_mode" exec ' in script and TLS_KEY_ENV not in script


def test_the_agent_key_is_never_a_name_workers_or_copy_tools_may_inherit() -> None:
    with pytest.raises(InvalidBootInput):
        node_environment(_request(), worker_env=[TLS_KEY_ENV])
    with pytest.raises(InvalidBootInput):
        node_environment(_request(), copy_env=[TLS_CERT_ENV])
