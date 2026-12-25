"""Filesystem helpers."""
from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

_APPEND_LOCKS_GUARD = threading.Lock()
_APPEND_LOCKS: dict[str, threading.Lock] = {}


def _append_lock(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _APPEND_LOCKS_GUARD:
        return _APPEND_LOCKS.setdefault(key, threading.Lock())


def _fsync_directory(directory: Path) -> None:
    """Best-effort directory fsync; Windows and some filesystems reject it."""
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_text(
    path: Path | str,
    text: str,
    *,
    encoding: str = "utf-8",
    newline: str | None = None,
) -> Path:
    """Write text atomically: temp file in same directory -> fsync -> replace.

    A failed write leaves the previous target untouched. This is the shared
    primitive for label/config/registry/audit files that must never end up as
    half-written JSON after a crash.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline=newline) as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
        _fsync_directory(path.parent)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def atomic_write_json(
    path: Path | str,
    data: object,
    *,
    indent: int | None = 2,
    ensure_ascii: bool = False,
) -> Path:
    """Serialise ``data`` as JSON and write it atomically."""
    return atomic_write_text(
        path,
        json.dumps(data, indent=indent, ensure_ascii=ensure_ascii),
        encoding="utf-8",
    )


def atomic_append_text(path: Path | str, text: str, *, encoding: str = "utf-8") -> Path:
    """Append text without ever leaving a partial line in the target file.

    Implementation rewrites the whole file through :func:`atomic_write_text`
    under a per-path in-process lock. Event logs are small, and full-line
    atomicity is more important than append throughput.
    """
    path = Path(path)
    with _append_lock(path):
        existing = ""
        if path.exists():
            try:
                existing = path.read_text(encoding=encoding)
            except (OSError, UnicodeDecodeError):
                logger.warning("Append target %s is unreadable; starting fresh", path)
        separator = "" if not existing or existing.endswith("\n") else "\n"
        return atomic_write_text(path, existing + separator + text, encoding=encoding)


def resolve_within(root: Path | str, candidate: Path | str) -> Path:
    """Resolve ``candidate`` and guarantee it stays inside ``root``.

    Absolute candidates are accepted only when they resolve inside ``root``;
    traversal via ``..`` and symlinks is rejected with ``ValueError``.
    """
    root_path = Path(root).resolve()
    candidate_path = Path(candidate)
    resolved = candidate_path.resolve()
    try:
        resolved.relative_to(root_path)
    except ValueError as exc:
        raise ValueError(
            f"Path {candidate_path} escapes project root {root_path}"
        ) from exc
    return resolved


def link_or_copy(src: Path, dst: Path) -> str:
    """Materialize *dst* pointing at *src* using the cheapest viable method.

    Tries in order:
      1. symbolic link (Linux/Mac default; Windows requires developer mode)
      2. hard link (works on Windows NTFS without privilege; same volume only)
      3. file copy (last-resort, always works)

    Returns the strategy used: ``"symlink"``, ``"hardlink"``, or ``"copy"``.
    Caller is responsible for ensuring *dst* does not already exist.
    """
    src_resolved = Path(src).resolve()
    dst = Path(dst)

    try:
        dst.symlink_to(src_resolved)
        return "symlink"
    except OSError as e:
        logger.debug("symlink failed (%s); trying hardlink", e)

    try:
        os.link(src_resolved, dst)
        return "hardlink"
    except OSError as e:
        logger.debug("hardlink failed (%s); falling back to copy", e)

    shutil.copy2(src_resolved, dst)
    return "copy"
