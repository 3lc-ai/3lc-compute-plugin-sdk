# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""Bounded reads from an untrusted working folder, without following links."""

from __future__ import annotations

import os
import stat
from pathlib import Path, PurePosixPath


def read_private(root: Path, name: str, maximum: int) -> bytes:
    """Read a single regular file through directory descriptors, including parents."""
    path = PurePosixPath(name)
    if not name or path.is_absolute() or ".." in path.parts or not path.parts or maximum < 0:
        msg = "Only files in the working folder can be read"
        raise ValueError(msg)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(root, flags | os.O_DIRECTORY)
    try:
        for index, part in enumerate(path.parts):
            child = os.open(part, flags | (os.O_DIRECTORY if index < len(path.parts) - 1 else 0), dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum or info.st_nlink != 1:
            msg = "File is not a regular file within the size limit"
            raise ValueError(msg)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            content = stream.read(maximum + 1)
        if len(content) > maximum:
            msg = "File exceeds the size limit"
            raise ValueError(msg)
        return content
    finally:
        os.close(fd)
