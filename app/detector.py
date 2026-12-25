# -*- coding: utf-8 -*-
"""自动预标注检测器。

优先使用 models/ 目录下的 YOLO 权重 (.pt) 进行深度学习推理；
若未提供权重，则回退到内置的几何图形检测器（基于 HSV 颜色分割 + 轮廓特征），
保证系统在纯 CPU、离线环境下开箱即用。

输出统一为归一化 bbox: [x, y, w, h]，与项目 labels/*.json 格式一致。
"""
import os
import json
import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_DIR = os.path.join(ROOT, "models")

_yolo_model = None
_yolo_tried = False
_current_model = ""  # 由设置中心指定；为空时自动选择 models/ 下第一个权重


def set_current_model(name):
    """切换当前推理模型；名称变化时丢弃缓存以便下次重新加载。"""
    global _current_model, _yolo_model, _yolo_tried
    name = name or ""
    if name != _current_model:
        _current_model = name
        _yolo_model = None
        _yolo_tried = False


def _load_yolo():
    """尝试加载 YOLO 权重；返回 None 表示不可用（回退几何检测器）。"""
    global _yolo_model, _yolo_tried
    if _yolo_tried:
        return _yolo_model
    _yolo_tried = True
    if not os.path.isdir(MODEL_DIR):
        return None
    path = None
    if _current_model:
        candidate = _current_model if os.path.isabs(_current_model) else os.path.join(MODEL_DIR, _current_model)
        if os.path.exists(candidate):
            path = candidate
    if path is None:
        weights = [f for f in os.listdir(MODEL_DIR) if f.lower().endswith(".pt")]
        if not weights:
            return None
        path = os.path.join(MODEL_DIR, weights[0])
    try:
        from ultralytics import YOLO
        _yolo_model = YOLO(path)
        return _yolo_model
    except Exception:
        _yolo_model = None
    return None


def imread(path):
    """兼容中文路径的图像读取（cv2.imread 在 Windows 中文路径下会失败）。"""
    data = np.fromfile(path, dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def _circularity(cnt):
    area = cv2.contourArea(cnt)
    peri = cv2.arcLength(cnt, True)
    if peri <= 0:
        return 0.0
    return 4 * np.pi * area / (peri * peri)


def _classify(cnt):
    """根据轮廓特征判定 circle / square / triangle，返回 (类别, 基础置信度)。"""
    peri = cv2.arcLength(cnt, True)
    approx = cv2.approxPolyDP(cnt, 0.03 * peri, True)
    n = len(approx)
    circ = _circularity(cnt)
    x, y, w, h = cv2.boundingRect(cnt)
    aspect = min(w, h) / max(w, h) if max(w, h) else 0
    if n == 3:
        return "triangle", 0.90
    if n == 4:
        # 四边形：正方形/矩形归为 square，置信度随方正程度提高
        return "square", 0.82 + 0.10 * aspect
    if n >= 7 and circ > 0.72:
        return "circle", 0.80 + 0.18 * circ
    if circ > 0.80:
        return "circle", 0.78 + 0.15 * circ
    # 兜底：按圆度在 circle / square 间选择，置信度较低（体现难例）
    if circ > 0.62:
        return "circle", 0.55 + 0.20 * circ
    return "square", 0.50


def _geometric_detect(path, conf_thresh=0.5, iou_thresh=0.45):
    img = imread(path)
    if img is None:
        return []
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    # 彩色图形：高饱和度；白底与黑色文字被排除
    mask = cv2.inRange(hsv, (0, 70, 60), (180, 255, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for cnt in cnts:
        area = cv2.contourArea(cnt)
        if area < 300:
            continue
        cx, cy, bw, bh = cv2.boundingRect(cnt)
        name, base_conf = _classify(cnt)
        # 面积占比参与置信度：过小的目标降低置信度
        ratio = area / float(w * h)
        conf = float(np.clip(base_conf * (0.85 + 0.15 * min(ratio * 10, 1.0)), 0.30, 0.99))
        if conf < conf_thresh:
            continue
        out.append({
            "class_name": name,
            "bbox": [round(cx / w, 6), round(cy / h, 6), round(bw / w, 6), round(bh / h, 6)],
            "confidence": round(conf, 4),
            "model_scores": {"detector": "geometric-v1", "shape_score": round(base_conf, 4)},
        })
    return _nms(out, iou_thresh)


def _yolo_detect(path, conf_thresh=0.5, iou_thresh=0.45, class_names=None):
    model = _load_yolo()
    if model is None:
        return None
    try:
        results = model.predict(source=path, conf=conf_thresh, iou=iou_thresh, verbose=False)
    except Exception:
        return None
    names = class_names or ["circle", "square", "triangle"]
    out = []
    for r in results:
        if r.boxes is None:
            continue
        for box in r.boxes:
            cls_id = int(box.cls[0])
            name = names[cls_id] if cls_id < len(names) else str(cls_id)
            conf = float(box.conf[0])
            xyxy = box.xyxy[0].tolist()
            img_h, img_w = r.orig_shape
            x1, y1, x2, y2 = xyxy
            out.append({
                "class_name": name,
                "bbox": [round(x1 / img_w, 6), round(y1 / img_h, 6),
                         round((x2 - x1) / img_w, 6), round((y2 - y1) / img_h, 6)],
                "confidence": round(conf, 4),
                "model_scores": {"detector": "yolo", "cls_id": cls_id},
            })
    return out


def _iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    iw, ih = max(0.0, x2 - x1), max(0.0, y2 - y1)
    inter = iw * ih
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _nms(dets, iou_thresh):
    dets = sorted(dets, key=lambda d: d["confidence"], reverse=True)
    kept = []
    for d in dets:
        if any(_iou(d["bbox"], k["bbox"]) > iou_thresh for k in kept):
            continue
        kept.append(d)
    return kept


def detect(path, conf_thresh=0.5, iou_thresh=0.45, class_names=None):
    """返回检测结果列表。每个元素含 class_name / bbox / confidence / model_scores。"""
    yolo = _yolo_detect(path, conf_thresh, iou_thresh, class_names)
    if yolo is not None:
        return yolo
    return _geometric_detect(path, conf_thresh, iou_thresh)


def backend():
    return "yolo" if _load_yolo() is not None else "geometric-v1"
