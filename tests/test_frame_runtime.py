# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Execute the assembled public runtime against a hostile/mocked parent boundary."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tlc_plugin_sdk import SDK_CONTRACT_VERSION
from tlc_plugin_sdk.shared.frame_runtime import FRAME_PROTOCOL, frame_runtime_script


def test_packaged_runtime_has_version_and_helpers() -> None:
    source = frame_runtime_script()
    assert FRAME_PROTOCOL == 1
    assert f"var FRAME_VERSION = '{SDK_CONTRACT_VERSION}'" in source
    assert "/* SDK_JOB_TRACKER */" not in source
    assert "__SDK_FRAME_VERSION__" not in source


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("close_mode", ["unload", "host-close"])
def test_runtime_boundary_and_lifecycle(tmp_path: Path, close_mode: str) -> None:
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime.cjs")), str(script), close_mode],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_runtime_takes_hub_assets_as_text(tmp_path: Path) -> None:
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_assets.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_slow_routes_wait_as_long_as_in_the_hub(tmp_path: Path) -> None:
    """A job start or other plugin/infra request without a timeout waits 120 s, as the Hub would, not 10 s."""
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_timeouts.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_kept_page_sees_the_hub_hiding_it_as_page_visibility(tmp_path: Path) -> None:
    """The Hub hides and shows a kept page; `document.hidden` and `visibilitychange` follow, with the tab's own."""
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_visibility.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_page_back_from_the_back_forward_cache_asks_the_hub_for_a_new_port(tmp_path: Path) -> None:
    """Left for the back/forward cache, the page lets its port and sockets go, and gets them back when shown."""
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_resume.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_pages_tools_are_said_to_the_hub_and_run_when_it_asks(tmp_path: Path) -> None:
    """`PLUGIN_API.tools.handle`: said on the port, run on a `tool` message, answered as JSON, said again on resume."""
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_tools.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_page_form_is_a_run_body_and_a_kept_page_form_comes_back(tmp_path: Path) -> None:
    """`state.values()` on any page; on a kept page the form is kept, given back and Reset."""
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_state.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_markdown_is_the_hubs_renderer_with_this_frames_hub_lab_and_dashboard(tmp_path: Path) -> None:
    """PLUGIN_API.markdown wraps the renderer the Hub sends with its libraries; a Hub that sends none leaves it out.

    PLUGIN_API.labUrl is the Hub's Lab address when the Hub sends a Lab path, and '' otherwise.
    """
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_markdown.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_hub_path_links_go_to_the_hub(tmp_path: Path) -> None:
    """A relative Hub link in the page (e.g. Open in Project) navigates the Hub, not the frame's compute origin."""
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_links.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_runtime_fill_layout_and_hub_links(tmp_path: Path) -> None:
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_fill.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_create_page_gets_the_node_lookups_the_connection_chooser_and_the_intent(tmp_path: Path) -> None:
    """Each call is there only when the Hub's init names it, and travels as the Hub's bridge expects."""
    script = tmp_path / "frame.js"
    script.write_text(frame_runtime_script(), encoding="utf-8")
    subprocess.run(
        ["node", str(Path(__file__).with_name("frame_runtime_node_create.cjs")), str(script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
