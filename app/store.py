# -*- coding: utf-8 -*-
"""项目与标注数据的读写层，遵循 labels/*.json 的 schema_version=1 结构。

支持通过 set_project() 切换当前项目（demo 或 projects/ 下的子项目）。
"""
import os
import uuid
import json
import safepath

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CURRENT = {"name": "demo"}


def set_project(name):
    import projects
    safepath.safe_name(name, "项目名")
    if not projects.exists(name):
        raise ValueError("项目不存在: %s" % name)
    _CURRENT["name"] = name


def current_project():
    return _CURRENT["name"]


def _paths():
    import projects
    name = _CURRENT["name"]
    return (projects.project_file(name), projects.image_dir(name), projects.label_dir(name))


def project():
    with open(_paths()[0], "r", encoding="utf-8") as f:
        return json.load(f)


def class_names():
    return project().get("classes", [])


def class_id(name):
    try:
        return class_names().index(name)
    except ValueError:
        return -1


def images():
    imgdir = _paths()[1]
    if not os.path.isdir(imgdir):
        return []
    return sorted(fn for fn in os.listdir(imgdir)
                  if fn.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp")))


def label_path(name):
    stem = os.path.splitext(safepath.safe_name(name, "图片名"))[0]
    return safepath.safe_join(_paths()[2], stem + ".json")


def image_path(name):
    return safepath.safe_join(_paths()[1], safepath.safe_name(name, "图片名"))


def empty_label(name):
    try:
        from detector import imread
        img = imread(image_path(name))
    except Exception:
        img = None
    h, w = img.shape[:2] if img is not None else (0, 0)
    return {
        "schema_version": 1, "image_path": name, "image_size": [w, h],
        "image_tags": [], "image_tags_confirmed": False, "image_tags_source": "manual",
        "image_tags_confidence": 0.0, "workflow": {}, "tags": [], "annotations": [],
    }


def load_label(name):
    p = label_path(name)
    if not os.path.exists(p):
        return empty_label(name)
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("annotations", [])
    return data


def save_label(name, data):
    labeldir = _paths()[2]
    os.makedirs(labeldir, exist_ok=True)
    data["image_path"] = name
    data["schema_version"] = 1
    with open(label_path(name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return True


def merge_detections(label, dets, iou_threshold=0.45):
    """合并模型检测结果；同类别且 IoU 超阈值时视为重复框并丢弃。

    置信度高的预测优先保留；不同类别的重叠框不自动丢弃，交由人工复核，
    避免类别错判的检测结果掩盖真实目标。
    """
    added = 0
    existing = label.get("annotations", [])
    for d in sorted(dets, key=lambda x: float(x.get("confidence", 0)), reverse=True):
        bbox = d["bbox"]
        cls = d["class_name"]
        if any(a.get("class_name") == cls and _iou(bbox, a.get("bbox", [])) > iou_threshold
               for a in existing if a.get("bbox")):
            continue
        existing.append({
            "schema_version": 1, "id": str(uuid.uuid4()),
            "class_name": cls, "class_id": class_id(cls),
            "bbox": bbox, "keypoints": [], "polygon": None,
            "confidence": d["confidence"], "confirmed": False, "source": "model",
            "model_scores": d.get("model_scores", {}),
        })
        added += 1
    label["annotations"] = existing
    return added


def _iou(a, b):
    if len(a) < 4 or len(b) < 4:
        return 0.0
    ax, ay, aw, ah = a[:4]
    bx, by, bw, bh = b[:4]
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    iw, ih = max(0.0, x2 - x1), max(0.0, y2 - y1)
    inter = iw * ih
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def overview():
    rows = []
    for name in images():
        lab = load_label(name)
        anns = lab.get("annotations", [])
        confirmed = sum(1 for a in anns if a.get("confirmed"))
        pending = len(anns) - confirmed
        # 图像级置信度：与桌面版 image_score(min) 口径一致，取未确认框最小置信度
        pending_scores = [float(a.get("confidence", 0.0)) for a in anns
                          if not a.get("confirmed") and a.get("confidence") is not None]
        score = 0.0 if not anns else (1.0 if not pending_scores else round(min(pending_scores), 4))
        rows.append({
            "name": name, "total": len(anns), "confirmed": confirmed, "pending": pending,
            "score": score,
            "status": "done" if confirmed and pending == 0 else ("pending" if pending else "empty"),
        })
    return rows
