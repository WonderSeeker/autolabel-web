"""Read/write the internal JSON annotation format."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from core.annotation import AnnotationFormatError, ImageAnnotation
from utils.fs import atomic_write_json

logger = logging.getLogger(__name__)


class LoadStatus(str, Enum):
    """Three-state result of loading one annotation record."""

    MISSING = "missing"
    CORRUPT = "corrupt"
    OK = "ok"


@dataclass(frozen=True)
class AnnotationLoadResult:
    """Structured load result for callers that must distinguish bad data.

    ``status`` is one of :class:`LoadStatus` values (a ``str`` enum, so plain
    comparisons such as ``result.status == "ok"`` work). ``annotation`` is
    non-None only for OK; ``error`` is a short human-readable reason for
    CORRUPT and None otherwise.
    """

    status: LoadStatus
    annotation: ImageAnnotation | None = None
    error: str | None = None


def _workflow_has_data(workflow: object) -> bool:
    """True when a workflow snapshot carries anything worth preserving.

    A record with no annotations/tags but a non-default stage, positive
    version, assignee, reviewer or timestamp must never be deleted as an
    "empty" record — doing so silently resets the audit chain.
    """
    if not isinstance(workflow, dict):
        return bool(workflow)
    for key, value in workflow.items():
        if key == "stage":
            if value not in (None, "", "unlabeled"):
                return True
        elif key == "version":
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) and value > 0:
                return True
            if isinstance(value, str) and value.strip() not in ("", "0"):
                return True
        elif value not in (None, "", [], {}, False, 0):
            return True
    return False


def save_annotation(image_annotation: ImageAnnotation, path: Path | str) -> None:
    """Save an ImageAnnotation to a JSON file atomically.

    A record with no annotations, no image tags, no user tags *and* no
    workflow state is equivalent to no file on disk, so the existing file is
    removed. Any workflow data (stage/version/assignee/reviewer/...) keeps the
    file on disk — otherwise saving an emptied record would erase the audit
    trail.
    """
    path = Path(path)
    if (
        not image_annotation.annotations
        and not image_annotation.image_tags
        and not image_annotation.tags
        and not _workflow_has_data(image_annotation.workflow)
    ):
        if path.exists():
            try:
                path.unlink()
            except OSError:
                logger.warning("Failed to delete empty label: %s", path, exc_info=True)
        return
    atomic_write_json(path, image_annotation.to_dict())


def _quarantine_corrupt(path: Path) -> Path | None:
    """Rename a corrupt record aside so a later save cannot overwrite it."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = path.with_name(f"{path.name}.corrupt-{stamp}")
    try:
        os.replace(path, target)
        logger.warning("Quarantined corrupt annotation %s -> %s", path, target)
        return target
    except OSError:
        logger.warning("Failed to quarantine corrupt annotation %s", path, exc_info=True)
        return None


def load_annotation_ex(path: Path | str) -> AnnotationLoadResult:
    """Load one record with a structured three-state result.

    Unlike :func:`load_annotation`, corrupt files are reported explicitly and
    moved to ``<name>.corrupt-<timestamp>`` so a subsequent save cannot
    silently overwrite them.
    """
    path = Path(path)
    if not path.exists():
        return AnnotationLoadResult(LoadStatus.MISSING, None, None)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        annotation = ImageAnnotation.from_dict(data)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError,
            AnnotationFormatError, ValueError, TypeError, KeyError) as exc:
        error = f"{type(exc).__name__}: {exc}"
        logger.warning("Corrupt annotation %s: %s", path, error)
        _quarantine_corrupt(path)
        return AnnotationLoadResult(LoadStatus.CORRUPT, None, error)
    return AnnotationLoadResult(LoadStatus.OK, annotation, None)


def load_annotation(path: Path | str) -> ImageAnnotation | None:
    """Load an ImageAnnotation from a JSON file.

    Legacy contract preserved: missing or corrupt files return ``None`` and
    never raise. Callers needing the reason should use
    :func:`load_annotation_ex`.
    """
    result = load_annotation_ex(path)
    return result.annotation if result.status is LoadStatus.OK else None
