"""Annotation data models for AutoLabel Dock."""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field

# Bumped when the on-disk annotation format changes incompatibly. Old records
# without the key are treated as version 0 and upgraded by ``migrate()``.
ANNOTATION_SCHEMA_VERSION = 1


class AnnotationFormatError(ValueError):
    """Raised when annotation JSON has invalid types or structure.

    Distinct from a plain ``KeyError`` so callers can tell "bad data" from a
    programming bug, and so ``label_io`` can report a CORRUPT load result.
    """


def _as_dict(value: object, context: str) -> dict:
    if not isinstance(value, dict):
        raise AnnotationFormatError(f"{context} must be a JSON object")
    return value


def _as_float(value: object, context: str, *, low: float | None = None,
              high: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AnnotationFormatError(f"{context} must be a number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise AnnotationFormatError(f"{context} must be finite")
    if low is not None and number < low:
        raise AnnotationFormatError(f"{context} must be >= {low}")
    if high is not None and number > high:
        raise AnnotationFormatError(f"{context} must be <= {high}")
    return number


def _as_int(value: object, context: str, *, low: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AnnotationFormatError(f"{context} must be an integer, got {type(value).__name__}")
    if low is not None and value < low:
        raise AnnotationFormatError(f"{context} must be >= {low}")
    return value


def _as_bool(value: object, context: str) -> bool:
    if not isinstance(value, bool):
        raise AnnotationFormatError(f"{context} must be a boolean, got {type(value).__name__}")
    return value


def _as_str(value: object, context: str) -> str:
    if not isinstance(value, str):
        raise AnnotationFormatError(f"{context} must be a string, got {type(value).__name__}")
    return value


def _as_str_list(value: object, context: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise AnnotationFormatError(f"{context} must be a list of strings")
    return list(value)


def migrate(d: dict) -> dict:
    """Upgrade an annotation dict to ``ANNOTATION_SCHEMA_VERSION``.

    Migration is deliberately separate from validation: a legacy record may
    lack the version marker entirely (version 0) and still be perfectly
    loadable. Unknown/future versions are rejected instead of being silently
    downgraded.
    """
    record = _as_dict(d, "annotation record")
    result = dict(record)
    version = result.get("schema_version", 0)
    if isinstance(version, bool) or not isinstance(version, int):
        raise AnnotationFormatError("schema_version must be an integer")
    if version > ANNOTATION_SCHEMA_VERSION:
        raise AnnotationFormatError(
            f"unsupported annotation schema_version {version} "
            f"(app supports up to {ANNOTATION_SCHEMA_VERSION})"
        )
    # v0 -> v1: the only format change so far is the explicit version marker;
    # all v0 fields are still understood. Add no-op migrations here as needed.
    result["schema_version"] = ANNOTATION_SCHEMA_VERSION
    return result


@dataclass
class Keypoint:
    """A single keypoint with normalized coordinates."""

    x: float
    y: float
    visible: int  # 0=invisible, 1=occluded, 2=visible
    label: str

    def to_dict(self) -> dict:
        return {"x": self.x, "y": self.y, "visible": self.visible, "label": self.label}

    @classmethod
    def from_dict(cls, d: dict) -> Keypoint:
        record = _as_dict(d, "keypoint")
        return cls(
            x=_as_float(record.get("x"), "keypoint.x"),
            y=_as_float(record.get("y"), "keypoint.y"),
            visible=_as_int(record.get("visible"), "keypoint.visible", low=0),
            label=_as_str(record.get("label"), "keypoint.label"),
        )

    def clamp(self) -> None:
        """Clamp coordinates to [0, 1]."""
        self.x = max(0.0, min(1.0, self.x))
        self.y = max(0.0, min(1.0, self.y))


@dataclass
class Annotation:
    """A single annotation (bbox, keypoints, or both)."""

    class_name: str
    class_id: int
    bbox: tuple[float, float, float, float] | None = None  # (cx, cy, w, h) normalized
    keypoints: list[Keypoint] = field(default_factory=list)
    # Segment (instance segmentation) polygon: [[x, y], ...] normalized [0,1].
    # None for detect/pose/classify. A polygon always carries a *derived* bbox
    # (its axis-aligned bounding box) so bbox-based logic (IoU conflict,
    # viewport culling, stats) needs no polygon awareness.
    polygon: list[list[float]] | None = None
    confidence: float = 1.0
    confirmed: bool = True
    source: str = "manual"
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    # Per-model scores when this annotation came from an ensemble. Keys are
    # model ids from models/registry.json; absent for single-model predictions.
    model_scores: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "schema_version": ANNOTATION_SCHEMA_VERSION,
            "id": self.id,
            "class_name": self.class_name,
            "class_id": self.class_id,
            "bbox": list(self.bbox) if self.bbox else None,
            "keypoints": [kp.to_dict() for kp in self.keypoints],
            # Fresh nested lists so the snapshot never aliases the live polygon
            # (undo/redo depend on to_dict/from_dict being a deep copy).
            "polygon": [[p[0], p[1]] for p in self.polygon] if self.polygon else None,
            "confidence": self.confidence,
            "confirmed": self.confirmed,
            "source": self.source,
            "model_scores": dict(self.model_scores),
        }

    @classmethod
    def from_dict(cls, d: dict) -> Annotation:
        record = migrate(_as_dict(d, "annotation"))

        bbox_raw = record.get("bbox")
        bbox: tuple[float, float, float, float] | None = None
        if bbox_raw is not None:
            if not isinstance(bbox_raw, (list, tuple)) or len(bbox_raw) != 4:
                raise AnnotationFormatError("annotation.bbox must be exactly 4 numbers")
            bbox = tuple(
                _as_float(value, f"annotation.bbox[{index}]", low=0.0, high=1.0)
                for index, value in enumerate(bbox_raw)
            )  # type: ignore[assignment]

        raw_keypoints = record.get("keypoints", [])
        if not isinstance(raw_keypoints, list):
            raise AnnotationFormatError("annotation.keypoints must be a list")
        keypoints = [Keypoint.from_dict(kp) for kp in raw_keypoints]

        raw_polygon = record.get("polygon")
        polygon: list[list[float]] | None = None
        if raw_polygon is not None:
            if not isinstance(raw_polygon, (list, tuple)):
                raise AnnotationFormatError("annotation.polygon must be a list of points")
            polygon = []
            for index, point in enumerate(raw_polygon):
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise AnnotationFormatError(
                        f"annotation.polygon[{index}] must be an [x, y] pair"
                    )
                polygon.append([
                    _as_float(point[0], f"annotation.polygon[{index}][0]"),
                    _as_float(point[1], f"annotation.polygon[{index}][1]"),
                ])

        raw_scores = record.get("model_scores", {})
        if not isinstance(raw_scores, dict):
            raise AnnotationFormatError("annotation.model_scores must be an object")
        model_scores = {
            str(key): _as_float(value, f"annotation.model_scores[{key!r}]")
            for key, value in raw_scores.items()
        }

        ann_id = record.get("id")
        if not isinstance(ann_id, str) or not ann_id:
            ann_id = str(uuid.uuid4())

        return cls(
            id=ann_id,
            class_name=_as_str(record.get("class_name"), "annotation.class_name"),
            class_id=_as_int(record.get("class_id"), "annotation.class_id", low=0),
            bbox=bbox,
            keypoints=keypoints,
            polygon=polygon,
            confidence=_as_float(
                record.get("confidence", 1.0), "annotation.confidence",
                low=0.0, high=1.0,
            ),
            confirmed=_as_bool(record.get("confirmed", True), "annotation.confirmed"),
            source=_as_str(record.get("source", "manual"), "annotation.source"),
            model_scores=model_scores,
        )

    def clamp(self) -> None:
        """Clamp bbox/polygon/keypoints to [0, 1] image bounds.

        When a polygon is present the derived bbox is recomputed from the
        clamped vertices so the polygon↔bbox invariant survives the clamp.
        """
        if self.polygon:
            for pt in self.polygon:
                pt[0] = max(0.0, min(1.0, pt[0]))
                pt[1] = max(0.0, min(1.0, pt[1]))
            xs = [p[0] for p in self.polygon]
            ys = [p[1] for p in self.polygon]
            self.bbox = (
                (min(xs) + max(xs)) / 2,
                (min(ys) + max(ys)) / 2,
                max(xs) - min(xs),
                max(ys) - min(ys),
            )
        elif self.bbox:
            cx, cy, w, h = self.bbox
            x1 = max(0.0, cx - w / 2)
            y1 = max(0.0, cy - h / 2)
            x2 = min(1.0, cx + w / 2)
            y2 = min(1.0, cy + h / 2)
            self.bbox = ((x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1)
        for kp in self.keypoints:
            kp.clamp()


@dataclass
class ImageAnnotation:
    """All annotations for a single image."""

    image_path: str
    image_size: tuple[int, int]  # (width, height)
    annotations: list[Annotation] = field(default_factory=list)
    image_tags: list[str] = field(default_factory=list)
    image_tags_confirmed: bool = True
    image_tags_source: str = "manual"
    # Confidence of the class prediction when image_tags_source is "auto" /
    # "ensemble". Old files fall back to 1.0.
    image_tags_confidence: float = 1.0
    # Workflow snapshot (stage/assignee/reviewer/version/updated_at). Kept as a
    # plain dict so old files load with {} and backup.py keeps working.
    workflow: dict = field(default_factory=dict)
    # Free-form user tags for dataset organization / filtering. Distinct from
    # image_tags (which stores the classify task's class label).
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "schema_version": ANNOTATION_SCHEMA_VERSION,
            "image_path": self.image_path,
            "image_size": list(self.image_size),
            "image_tags": self.image_tags,
            "image_tags_confirmed": self.image_tags_confirmed,
            "image_tags_source": self.image_tags_source,
            "image_tags_confidence": self.image_tags_confidence,
            "workflow": dict(self.workflow),
            "tags": self.tags,
            "annotations": [ann.to_dict() for ann in self.annotations],
        }

    @classmethod
    def from_dict(cls, d: dict) -> ImageAnnotation:
        record = migrate(_as_dict(d, "image annotation"))

        raw_size = record.get("image_size")
        if not isinstance(raw_size, (list, tuple)) or len(raw_size) != 2:
            raise AnnotationFormatError("image_size must be a [width, height] pair")
        # Zero is a legitimate placeholder written by the import pipeline
        # when image dimensions cannot be read; only reject negative sizes.
        image_size = (
            _as_int(raw_size[0], "image_size[0]", low=0),
            _as_int(raw_size[1], "image_size[1]", low=0),
        )

        raw_annotations = record.get("annotations", [])
        if not isinstance(raw_annotations, list):
            raise AnnotationFormatError("annotations must be a list")

        raw_workflow = record.get("workflow", {})
        if not isinstance(raw_workflow, dict):
            raise AnnotationFormatError("workflow must be an object")

        return cls(
            image_path=_as_str(record.get("image_path"), "image_path"),
            image_size=image_size,
            annotations=[Annotation.from_dict(a) for a in raw_annotations],
            image_tags=_as_str_list(record.get("image_tags", []), "image_tags"),
            image_tags_confirmed=_as_bool(
                record.get("image_tags_confirmed", True), "image_tags_confirmed"
            ),
            image_tags_source=_as_str(
                record.get("image_tags_source", "manual"), "image_tags_source"
            ),
            image_tags_confidence=_as_float(
                record.get("image_tags_confidence", 1.0),
                "image_tags_confidence", low=0.0, high=1.0,
            ),
            workflow=dict(raw_workflow),
            tags=_as_str_list(record.get("tags", []), "tags"),
        )

    @property
    def confirmed_count(self) -> int:

        return sum(1 for a in self.annotations if a.confirmed)

    @property
    def unconfirmed_count(self) -> int:
        return sum(1 for a in self.annotations if not a.confirmed)

    @property
    def status(self) -> str:
        """Return 'unlabeled', 'confirmed', or 'pending'."""
        if self.image_tags:
            return "confirmed" if self.image_tags_confirmed else "pending"
        if not self.annotations:
            return "unlabeled"
        if all(a.confirmed for a in self.annotations):
            return "confirmed"
        return "pending"

    @property
    def confidence_score(self) -> float:
        """Image-level confidence for sorting, in [0, 1]; lower = riskier.

        Uses the *minimum* confidence among unconfirmed annotations so a
        single weak prediction cannot be diluted by many strong ones.
        Unlabeled images score 0.0 (they sink to the bottom); fully confirmed
        images score 1.0. Classification uses image_tags_confidence.
        """
        if self.image_tags:
            if self.image_tags_confirmed:
                return 1.0
            return max(0.0, min(1.0, float(self.image_tags_confidence)))
        if not self.annotations:
            return 0.0
        pending = [float(a.confidence) for a in self.annotations if not a.confirmed]
        if not pending:
            return 1.0
        return max(0.0, min(1.0, min(pending)))

    @property
    def workflow_stage(self) -> str:
        """Current workflow stage; legacy records are treated as unlabeled."""
        stage = self.workflow.get("stage", "unlabeled")
        return str(stage) if isinstance(stage, str) else "unlabeled"


def compute_iou(bbox1: tuple[float, float, float, float],
                bbox2: tuple[float, float, float, float]) -> float:
    """Compute IoU between two (cx, cy, w, h) normalized bboxes."""
    cx1, cy1, w1, h1 = bbox1
    cx2, cy2, w2, h2 = bbox2
    # Convert to x1, y1, x2, y2
    ax1, ay1, ax2, ay2 = cx1 - w1 / 2, cy1 - h1 / 2, cx1 + w1 / 2, cy1 + h1 / 2
    bx1, by1, bx2, by2 = cx2 - w2 / 2, cy2 - h2 / 2, cx2 + w2 / 2, cy2 + h2 / 2
    # Intersection
    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter == 0.0:
        return 0.0
    area1 = w1 * h1
    area2 = w2 * h2
    union = area1 + area2 - inter
    if union <= 0.0:
        return 0.0
    return inter / union


def find_conflicts(
    existing: list[Annotation],
    predictions: list[Annotation],
    iou_threshold: float = 0.5,
) -> tuple[list[tuple[Annotation, Annotation]], list[Annotation]]:
    """Match predictions against confirmed same-class annotations by IoU.

    All eligible ``(prediction, existing)`` pairs are enumerated and matched
    greedily in descending IoU order, so the result does not depend on the
    order of ``predictions``. Each existing annotation and each prediction is
    used at most once; identity is tracked by list position rather than by
    ``Annotation.id`` (legacy/malformed records may repeat or omit ids).

    Both ``class_id`` and ``class_name`` must agree — same name with a
    different id (or vice versa) is not a conflict.
    """
    confirmed = [a for a in existing if a.confirmed and a.bbox]
    candidates: list[tuple[float, int, int, Annotation, Annotation]] = []
    for pred_index, pred in enumerate(predictions):
        if not pred.bbox:
            continue
        for ex_index, ex in enumerate(confirmed):
            if ex.class_id != pred.class_id or ex.class_name != pred.class_name:
                continue
            iou = compute_iou(ex.bbox, pred.bbox)
            if iou >= iou_threshold:
                # Negative indices make the stable tie-breaker "lower index
                # wins" work with reverse=True.
                candidates.append((iou, -ex_index, -pred_index, ex, pred))

    candidates.sort(reverse=True, key=lambda item: item[:3])
    matched_existing: set[int] = set()
    matched_predictions: set[int] = set()
    conflicts: list[tuple[Annotation, Annotation]] = []
    for _iou, neg_ex, neg_pred, ex, pred in candidates:
        ex_index, pred_index = -neg_ex, -neg_pred
        if ex_index in matched_existing or pred_index in matched_predictions:
            continue
        matched_existing.add(ex_index)
        matched_predictions.add(pred_index)
        conflicts.append((ex, pred))

    non_conflicts = [
        pred for index, pred in enumerate(predictions)
        if index not in matched_predictions
    ]
    return conflicts, non_conflicts
