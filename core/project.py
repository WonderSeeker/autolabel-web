"""Project configuration and management."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from utils.colors import assign_color
from utils.fs import atomic_write_json, atomic_write_text, resolve_within

logger = logging.getLogger(__name__)


class ProjectConfigError(ValueError):
    """Raised when project.json is malformed or has invalid field values."""


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif", ".webp"}

# Video containers recognized by the video-frame-import flow (file-list drop
# + 文件 menu). Videos are never project data themselves — they get sampled
# into plain JPEG frames under the project image dir (core/video_frames.py).
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mkv", ".mov"}
_TASK_TYPES = ("detect", "pose", "classify", "segment")


def _req_str(d: dict, key: str) -> str:
    value = d.get(key)
    if not isinstance(value, str):
        raise ProjectConfigError(f"project.json: '{key}' must be a string")
    return value


def _req_str_list(d: dict, key: str) -> list[str]:
    value = d.get(key)
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        raise ProjectConfigError(f"project.json: '{key}' must be a list of strings")
    return list(value)


def _opt_str(d: dict, key: str, default: str) -> str:
    value = d.get(key, default)
    if not isinstance(value, str):
        raise ProjectConfigError(f"project.json: '{key}' must be a string")
    return value


def _opt_bool(d: dict, key: str, default: bool) -> bool:
    value = d.get(key, default)
    if not isinstance(value, bool):
        raise ProjectConfigError(f"project.json: '{key}' must be a boolean")
    return value


def _opt_unit(d: dict, key: str, default: float) -> float:
    value = d.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProjectConfigError(f"project.json: '{key}' must be a number")
    number = float(value)
    if number < 0.0 or number > 1.0:
        raise ProjectConfigError(f"project.json: '{key}' must be within [0, 1]")
    return number


def _opt_dict(d: dict, key: str, default: dict) -> dict:
    value = d.get(key, default)
    if not isinstance(value, dict):
        raise ProjectConfigError(f"project.json: '{key}' must be an object")
    return value


@dataclass
class ProjectConfig:
    """Project configuration stored in project.json."""

    name: str
    image_dir: str  # relative to project dir
    label_dir: str  # relative to project dir
    classes: list[str]
    class_colors: dict[str, str] = field(default_factory=dict)
    keypoint_templates: dict[str, dict] = field(default_factory=dict)
    default_model: str = ""
    auto_label_conf: float = 0.5
    auto_label_iou: float = 0.45
    created_at: str = ""
    version: str = "1.0"
    task_type: str = "detect"  # "detect" | "pose" | "classify" | "segment"
    auto_register_classes: bool = True
    # Project-level registry of known user tags. Per-image tag selections
    # live on ImageAnnotation.tags; this list is just the autocomplete source.
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "image_dir": self.image_dir,
            "label_dir": self.label_dir,
            "classes": self.classes,
            "class_colors": self.class_colors,
            "keypoint_templates": self.keypoint_templates,
            "default_model": self.default_model,
            "auto_label_conf": self.auto_label_conf,
            "auto_label_iou": self.auto_label_iou,
            "created_at": self.created_at,
            "version": self.version,
            "task_type": self.task_type,
            "auto_register_classes": self.auto_register_classes,
            "tags": self.tags,
        }

    @classmethod
    def from_dict(cls, d: dict) -> ProjectConfig:
        if not isinstance(d, dict):
            raise ProjectConfigError("project.json root must be a JSON object")
        colors = _opt_dict(d, "class_colors", {})
        if any(not isinstance(k, str) or not isinstance(v, str)
               for k, v in colors.items()):
            raise ProjectConfigError("project.json: 'class_colors' values must be strings")
        templates = _opt_dict(d, "keypoint_templates", {})
        if any(not isinstance(k, str) or not isinstance(v, dict)
               for k, v in templates.items()):
            raise ProjectConfigError(
                "project.json: 'keypoint_templates' values must be objects"
            )
        task_type = _opt_str(d, "task_type", "detect")
        if task_type not in _TASK_TYPES:
            raise ProjectConfigError(
                f"project.json: 'task_type' must be one of {_TASK_TYPES}"
            )
        return cls(
            name=_req_str(d, "name"),
            image_dir=_req_str(d, "image_dir"),
            label_dir=_req_str(d, "label_dir"),
            classes=_req_str_list(d, "classes"),
            class_colors=dict(colors),
            keypoint_templates={str(k): dict(v) for k, v in templates.items()},
            default_model=_opt_str(d, "default_model", ""),
            auto_label_conf=_opt_unit(d, "auto_label_conf", 0.5),
            auto_label_iou=_opt_unit(d, "auto_label_iou", 0.45),
            created_at=_opt_str(d, "created_at", ""),
            version=_opt_str(d, "version", "1.0"),
            task_type=task_type,
            auto_register_classes=_opt_bool(d, "auto_register_classes", True),
            tags=_req_str_list(d, "tags") if "tags" in d else [],
        )

    def get_class_color(self, class_name: str) -> str:
        """Get color for a class. Uses custom color if set, otherwise auto-assigns from palette."""
        if class_name in self.class_colors:
            return self.class_colors[class_name]
        idx = self.classes.index(class_name) if class_name in self.classes else 0
        return assign_color(idx)

    def get_class_id(self, class_name: str) -> int:
        """Get class index. Returns -1 if not found."""
        try:
            return self.classes.index(class_name)
        except ValueError:
            return -1


class ProjectManager:
    """Manages a project directory and its configuration."""

    def __init__(self, project_dir: Path, config: ProjectConfig):
        self.project_dir = project_dir
        self.config = config

    @classmethod
    def create(
        cls,
        project_dir: Path | str,
        name: str,
        image_dir: str = "images",
        classes: list[str] | None = None,
        task_type: str = "detect",
    ) -> ProjectManager:
        """Create a new project.

        Args:
            project_dir: Path where the project will be created.
            name: Project name.
            image_dir: Either a relative subdir name (created inside project_dir)
                       or an absolute path to an existing image directory.
            classes: Initial class list.
            task_type: Task type - "detect", "pose", "classify", or "segment".
        """
        project_dir = Path(project_dir)
        project_dir.mkdir(parents=True, exist_ok=True)

        image_path = Path(image_dir)
        if image_path.is_absolute():
            # External image directory — store relative to project or absolute
            if not image_path.exists():
                image_path.mkdir(parents=True, exist_ok=True)
            try:
                rel = image_path.relative_to(project_dir)
                image_dir_str = str(rel)
            except ValueError:
                # Outside project dir — store absolute path
                image_dir_str = str(image_path)
        else:
            image_dir_str = image_dir
            (project_dir / image_dir_str).mkdir(exist_ok=True)

        label_dir = "labels"
        (project_dir / label_dir).mkdir(exist_ok=True)

        config = ProjectConfig(
            name=name,
            image_dir=image_dir_str,
            label_dir=label_dir,
            classes=classes or [],
            created_at=datetime.now().isoformat(timespec="seconds"),
            task_type=task_type,
        )
        pm = cls(project_dir, config)
        pm.save()
        return pm

    @classmethod
    def open(cls, project_dir: Path | str) -> ProjectManager:
        """Open an existing project, preserving a bad file as ``.bak``.

        Corrupt configuration now fails with a readable ``ProjectConfigError``
        instead of an uncaught ``json.JSONDecodeError``/``KeyError``.
        """
        project_dir = Path(project_dir)
        config_path = project_dir / "project.json"
        if not config_path.exists():
            raise FileNotFoundError(f"No project.json found in {project_dir}")
        raw = ""
        try:
            raw = config_path.read_text(encoding="utf-8")
            config = ProjectConfig.from_dict(json.loads(raw))
        except (json.JSONDecodeError, ProjectConfigError, OSError,
                UnicodeDecodeError, TypeError, ValueError) as exc:
            try:
                atomic_write_text(config_path.with_suffix(".json.bak"), raw)
            except OSError:
                logger.warning("Could not preserve corrupt project.json", exc_info=True)
            raise ProjectConfigError(
                f"项目配置损坏或字段非法: {config_path} ({exc})"
            ) from exc
        return cls(project_dir, config)

    def save(self) -> None:
        """Save project config to project.json atomically."""
        path = self.project_dir / "project.json"
        atomic_write_json(path, self.config.to_dict())

    def list_images(self) -> list[Path]:
        """List all image files in the image directory, sorted by name."""
        img_dir = Path(self.config.image_dir)
        if not img_dir.is_absolute():
            img_dir = self.project_dir / img_dir
        if not img_dir.exists():
            return []
        return sorted(
            p for p in img_dir.iterdir()
            if p.suffix.lower() in IMAGE_EXTENSIONS
        )

    def label_path_for(self, image_path: Path | str) -> Path:
        """Get the label JSON path for a given image."""
        image_path = Path(image_path)
        return self.project_dir / self.config.label_dir / (image_path.stem + ".json")

    @staticmethod
    def _within_any(roots: list[Path], candidate: Path | str) -> Path:
        """Resolve ``candidate`` inside at least one allowed root."""
        last_error: ValueError | None = None
        for root in roots:
            try:
                return resolve_within(root, candidate)
            except ValueError as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    def delete_images(self, paths) -> tuple[int, int]:
        """Delete image files and their corresponding label JSONs from disk.

        Every path is resolved with ``resolve_within`` before deletion, so
        traversal (``..``), absolute paths outside the project and symlinks
        pointing outside are rejected. The configured image directory is an
        additional allowed root because projects may reference external
        images; labels may only live under the project directory.

        Returns:
            (images_deleted, labels_deleted) — counts of files actually removed.
        """
        roots = [self.project_dir.resolve()]
        image_dir = Path(self.config.image_dir)
        if not image_dir.is_absolute():
            image_dir = self.project_dir / image_dir
        roots.append(image_dir.resolve())

        img_deleted = 0
        lbl_deleted = 0
        for img_path in paths:
            img_path = Path(img_path)
            try:
                safe_image = self._within_any(roots, img_path)
            except ValueError:
                logger.warning("Refusing to delete image outside project: %s", img_path)
                continue
            try:
                if safe_image.exists():
                    safe_image.unlink()
                    img_deleted += 1
            except OSError:
                logger.warning("Failed to delete image: %s", safe_image, exc_info=True)

            candidate_label = (
                self.project_dir / self.config.label_dir / (safe_image.stem + ".json")
            )
            try:
                safe_label = resolve_within(self.project_dir, candidate_label)
                if safe_label.exists():
                    safe_label.unlink()
                    lbl_deleted += 1
            except ValueError:
                logger.warning("Refusing to delete label outside project: %s",
                               candidate_label)
            except OSError:
                logger.warning("Failed to delete label: %s", candidate_label,
                               exc_info=True)
        return img_deleted, lbl_deleted

    def add_class(self, class_name: str) -> None:
        """Add a class if it doesn't exist."""
        if class_name not in self.config.classes:
            self.config.classes.append(class_name)

    def remove_class(self, class_name: str) -> None:
        """Remove a class."""
        if class_name in self.config.classes:
            self.config.classes.remove(class_name)
            self.config.class_colors.pop(class_name, None)
