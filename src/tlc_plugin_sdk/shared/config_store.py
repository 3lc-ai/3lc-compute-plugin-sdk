# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Generic on-disk store for a plugin's saved job configs.

A "config" here is a **reusable job parameterization** a user names and re-runs
from the plugin UI (the "New config" / config-bar feature driven by
:func:`tlc_plugin_sdk.shared.config_ui.config_ui_script`) — NOT the
service/host settings (those live in ``persistent_settings`` / ``settings.json``).

Each plugin keeps its own ``@dataclass`` config schema and hands the *type* to
:class:`PluginConfigStore`, which owns the JSON-on-disk CRUD. The config
dataclass must carry the common envelope fields the store manages:

- ``id: str``         — assigned on first save; a plain name (see :class:`PluginConfigStore`)
- ``created: str``    — ISO timestamp, assigned on first save; list order key
- ``last_run: str | None`` — bumped by :meth:`update_last_run`

(``name: str`` is conventional for the UI but not required by the store.)

Configs live under a per-plugin directory within :func:`config_root`. Pass
``legacy_dir`` to lazily migrate a pre-standardization location in the default store.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import uuid
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Generic, TypeVar

logger = logging.getLogger(__name__)

#: In-process override for :func:`config_root`. A harness sets it for its lifetime.
CONFIG_ROOT: Path | None = None
_CONFIG_DIR_ENV = "TLC_PLUGIN_CONFIG_DIR"
#: A config's id is the name of its file in the store, so it must be a plain name: one holding a path separator or
#: ``..`` would name a file outside the store's directory.
_CONFIG_ID = re.compile(r"[\w-]+")


class ConfigRootUnavailable(RuntimeError):
    """The config root follows the home directory and the process has none."""


def config_root() -> Path:
    """The root of all plugins' saved configs: ``CONFIG_ROOT``, ``TLC_PLUGIN_CONFIG_DIR``, ``~/.3lc-plugin-configs``.

    The first that is set wins. ``TLC_PLUGIN_CONFIG_DIR`` is the environment variable a host sets so
    that it and its workers keep their configs apart from other instances on the machine; a relative
    value is resolved against the current directory.

    Resolved per call, not at import: a worker whose environment carries no home directory still
    imports and serves, and only a store it actually builds fails.

    Returns:
        The config root.

    Raises:
        ConfigRootUnavailable: When neither override is set and the home directory cannot be resolved.
    """
    if CONFIG_ROOT is not None:
        return CONFIG_ROOT
    if configured := os.environ.get(_CONFIG_DIR_ENV):
        return Path(configured).expanduser().resolve()
    try:
        home = Path.home()
    except RuntimeError as exc:
        msg = (
            "Cannot place plugin configs: no home directory (set USERPROFILE on Windows, HOME elsewhere, "
            "or set TLC_PLUGIN_CONFIG_DIR to an absolute directory)"
        )
        raise ConfigRootUnavailable(msg) from exc
    return home / ".3lc-plugin-configs"


T = TypeVar("T")


class PluginConfigStore(Generic[T]):
    """Persist a plugin's saved job configs as JSON files, one per config.

    Args:
        config_cls: The plugin's config ``@dataclass`` (must have ``id`` /
            ``created`` / ``last_run`` fields). Instances are (de)serialized via
            :func:`dataclasses.asdict` and ``config_cls(**known_fields)``.
        plugin_id: The plugin's manifest id, appended to :func:`config_root`.
        legacy_dir: Optional back-compat directory. If the standardized
            directory has no configs yet and ``legacy_dir`` holds some, they are
            moved on construction (one-time, idempotent). An environment-selected
            store skips this migration so existing configs stay in place.

    A config's id is a plain name: letters, digits, ``_`` and ``-``, as the ids the store assigns are. It
    names the config's file, so the store takes no other: :meth:`get_config` and :meth:`exists` find
    nothing for one, :meth:`delete_config` and :meth:`update_last_run` change no file, and
    :meth:`save_config` refuses it.

    Raises:
        ConfigRootUnavailable: When the config root cannot be resolved (see :func:`config_root`).

    """

    def __init__(self, config_cls: type[T], plugin_id: str, *, legacy_dir: Path | str | None = None) -> None:
        if not is_dataclass(config_cls):
            msg = f"PluginConfigStore requires a dataclass config type, got {config_cls!r}"
            raise TypeError(msg)
        self._cls = config_cls
        self._dir = config_root() / plugin_id
        # Configs hold provider keys and tokens: owner-only directory and files.
        self._dir.mkdir(parents=True, exist_ok=True)
        _restrict(self._dir, 0o700)
        if legacy_dir is not None and (CONFIG_ROOT is not None or not os.environ.get(_CONFIG_DIR_ENV)):
            self._migrate_legacy(Path(legacy_dir))

    # ── CRUD ─────────────────────────────────────────────────────────────
    def list_configs(self) -> list[T]:
        """Return all saved configs, newest first (by ``created``)."""
        configs: list[T] = []
        for f in sorted(self._dir.glob("*.json")):
            cfg = self._read(f)
            if cfg is not None:
                configs.append(cfg)
        configs.sort(key=lambda c: getattr(c, "created", "") or "", reverse=True)
        return configs

    def get_config(self, config_id: str) -> T | None:
        """Load a config by id, or None if missing/unreadable or the id is not a plain name."""
        path = self._path(config_id)
        return None if path is None else self._read(path)

    def save_config(self, config: T) -> T:
        """Save a config, assigning ``id`` and ``created`` on first save.

        A save of a stored id that leaves ``created`` empty or ``last_run`` unset keeps the stored
        values: a page that does not send them back must not make an old config look new or unused.

        Raises:
            ValueError: When the config's id is not a plain name; the config is left as it was.
        """
        config_id = getattr(config, "id", "") or str(uuid.uuid4())
        path = self._path(config_id)
        if path is None:
            msg = "A saved config's id is letters, digits, '_' and '-'"
            raise ValueError(msg)
        config.id = config_id  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]
        stored = self._read(path)
        if stored is not None:
            if not getattr(config, "created", ""):
                config.created = getattr(stored, "created", "")  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]
            if getattr(config, "last_run", None) is None:
                config.last_run = getattr(stored, "last_run", None)  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]
        if not getattr(config, "created", ""):
            config.created = datetime.now(UTC).isoformat()  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(config), f, indent=2)  # type: ignore[call-overload]  # ty: ignore[invalid-argument-type]
        _restrict(path, 0o600)  # an existing world-readable file is tightened too
        return config

    def exists(self, config_id: str) -> bool:
        """True when a config with ``config_id`` is saved (no read, no deserialisation)."""
        path = self._path(config_id)
        return path is not None and path.exists()

    def delete_config(self, config_id: str) -> bool:
        """Delete a config. Returns True if it existed."""
        path = self._path(config_id)
        if path is not None and path.exists():
            path.unlink()
            return True
        return False

    def update_last_run(self, config_id: str) -> None:
        """Stamp ``last_run`` with the current time, if the config exists.

        Raises:
            ValueError: When the stored config's own ``id`` is not a plain name (see :meth:`save_config`).
        """
        config = self.get_config(config_id)
        if config is not None:
            config.last_run = datetime.now(UTC).isoformat()  # type: ignore[attr-defined]  # ty: ignore[invalid-assignment]
            self.save_config(config)

    # ── internals ────────────────────────────────────────────────────────
    @property
    def directory(self) -> Path:
        """Where this plugin's configs live (read-only view for callers that need the path)."""
        return self._dir

    def _path(self, config_id: str) -> Path | None:
        """The file of config ``config_id``, or None when the id is not a plain name."""
        if isinstance(config_id, str) and _CONFIG_ID.fullmatch(config_id):
            return self._dir / f"{config_id}.json"
        return None

    def _read(self, path: Path) -> T | None:
        """Load + deserialize one config file, tolerating drift/corruption.

        Unknown keys (older/newer schema) are dropped and missing fields fall
        back to dataclass defaults, so a config schema can evolve without
        invalidating saved files.
        """
        if not path.exists():
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            known = {k: v for k, v in data.items() if k in self._cls.__dataclass_fields__}  # type: ignore[attr-defined]
            return self._cls(**known)
        except (json.JSONDecodeError, OSError, TypeError):
            return None

    def _migrate_legacy(self, legacy_dir: Path) -> None:
        """Move configs from a pre-standardization dir into the new location once."""
        if not legacy_dir.is_dir() or any(self._dir.glob("*.json")):
            return
        moved = 0
        for f in legacy_dir.glob("*.json"):
            dest = self._dir / f.name
            if not dest.exists():
                shutil.move(str(f), str(dest))
                moved += 1
        if moved:
            logger.info("Migrated %d config(s) from %s → %s", moved, legacy_dir, self._dir)


def _restrict(path: Path, mode: int) -> None:
    """Best-effort chmod: the store must keep working on filesystems without POSIX modes."""
    try:
        os.chmod(path, mode)
    except OSError:
        logger.debug("Could not chmod %s", path, exc_info=True)
