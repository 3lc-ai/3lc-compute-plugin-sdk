# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""A saved config's id is a plain name, so no store method reaches a file the id would name otherwise.

The id names the config's file, and a plugin's save, open and delete routes take it from the request: an
id holding ``../`` would read, write or delete a ``.json`` file outside the plugin's folder. Each test
plants a config at the file such an id would name and checks that the store leaves it alone.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from tlc_plugin_sdk.shared import config_store
from tlc_plugin_sdk.shared.config_store import PluginConfigStore

#: Stands for an absolute path under the test's folder, which only the test knows.
_ABSOLUTE = "<absolute>"
#: Ids that are not plain names, each with what it would name: above the store, beside it, or a name of
#: another shape inside it.
_REFUSED = [
    pytest.param("../x", id="parent"),
    pytest.param("../../x", id="grandparent"),
    pytest.param(_ABSOLUTE, id="absolute"),
    pytest.param("a/b", id="slash"),
    pytest.param("a\\b", id="backslash"),
    pytest.param("a.b", id="dot"),
    pytest.param("..", id="dotdot"),
    pytest.param("x\n", id="newline"),
    pytest.param(5, id="not-a-string"),
]
#: Plain names, the shapes plugins use: a fixed record id, a uuid the store assigns, a non-ASCII letter.
_PLAIN = ["default", "node-regions", "a_b", str(uuid.uuid4()), "modèle-1"]


@dataclass
class _Cfg:
    id: str = ""
    name: str = ""
    created: str = ""
    last_run: str | None = None


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PluginConfigStore[_Cfg]:
    monkeypatch.setattr(config_store, "CONFIG_ROOT", tmp_path / "root")
    return PluginConfigStore(_Cfg, "plugin")


def _config_id(spec: object, tmp_path: Path) -> str:
    return str(tmp_path / "abs" / "x") if spec == _ABSOLUTE else cast("str", spec)


def _plant(store: PluginConfigStore[_Cfg], config_id: str) -> Path:
    """A config at the file ``config_id`` would name if the store joined it to its folder as it is."""
    target = store.directory / f"{config_id}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"id": config_id, "name": "planted", "created": "2026-01-01T00:00:00+00:00"}))
    return target


def _files(folder: Path) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize("spec", [*_REFUSED, pytest.param("", id="empty")])
def test_get_config_finds_nothing_by_an_id_that_is_not_a_plain_name(
    store: PluginConfigStore[_Cfg], tmp_path: Path, spec: object
) -> None:
    config_id = _config_id(spec, tmp_path)
    _plant(store, config_id)
    assert store.get_config(config_id) is None


@pytest.mark.parametrize("spec", [*_REFUSED, pytest.param("", id="empty")])
def test_exists_finds_nothing_by_an_id_that_is_not_a_plain_name(
    store: PluginConfigStore[_Cfg], tmp_path: Path, spec: object
) -> None:
    config_id = _config_id(spec, tmp_path)
    _plant(store, config_id)
    assert not store.exists(config_id)


@pytest.mark.parametrize("spec", [*_REFUSED, pytest.param("", id="empty")])
def test_delete_config_deletes_nothing_by_an_id_that_is_not_a_plain_name(
    store: PluginConfigStore[_Cfg], tmp_path: Path, spec: object
) -> None:
    config_id = _config_id(spec, tmp_path)
    target = _plant(store, config_id)
    before = _files(tmp_path)
    assert store.delete_config(config_id) is False
    assert target.exists()
    assert _files(tmp_path) == before


@pytest.mark.parametrize("spec", [*_REFUSED, pytest.param("", id="empty")])
def test_update_last_run_changes_no_file_by_an_id_that_is_not_a_plain_name(
    store: PluginConfigStore[_Cfg], tmp_path: Path, spec: object
) -> None:
    config_id = _config_id(spec, tmp_path)
    _plant(store, config_id)
    before = _files(tmp_path)
    store.update_last_run(config_id)
    assert _files(tmp_path) == before


@pytest.mark.parametrize("spec", _REFUSED)
def test_save_config_refuses_an_id_that_is_not_a_plain_name(
    store: PluginConfigStore[_Cfg], tmp_path: Path, spec: object
) -> None:
    config_id = _config_id(spec, tmp_path)
    (tmp_path / "abs").mkdir()
    before = _files(tmp_path)
    config = _Cfg(id=config_id, name="forged")
    with pytest.raises(ValueError, match="letters, digits"):
        store.save_config(config)
    assert _files(tmp_path) == before
    assert config == _Cfg(id=config_id, name="forged"), "a refused save leaves the config as it was"


def test_a_stamp_of_a_config_whose_own_id_is_not_a_plain_name_is_refused(
    store: PluginConfigStore[_Cfg], tmp_path: Path
) -> None:
    (store.directory / "plain.json").write_text(json.dumps({"id": "../x", "name": "planted"}))
    before = _files(tmp_path)
    with pytest.raises(ValueError, match="letters, digits"):
        store.update_last_run("plain")
    assert _files(tmp_path) == before


@pytest.mark.parametrize("config_id", _PLAIN)
def test_a_plain_name_is_saved_found_stamped_and_deleted(store: PluginConfigStore[_Cfg], config_id: str) -> None:
    saved = store.save_config(_Cfg(id=config_id, name="kept"))
    assert (store.directory / f"{config_id}.json").is_file()
    assert store.exists(config_id)
    assert store.get_config(config_id) == saved

    store.update_last_run(config_id)
    stamped = store.get_config(config_id)
    assert stamped is not None and stamped.last_run and stamped.created == saved.created

    assert store.delete_config(config_id) is True
    assert not store.exists(config_id)


def test_a_config_saved_without_an_id_gets_a_plain_one(store: PluginConfigStore[_Cfg]) -> None:
    saved = store.save_config(_Cfg(name="new"))
    assert saved.id and store.get_config(saved.id) == saved
