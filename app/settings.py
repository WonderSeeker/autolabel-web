# -*- coding: utf-8 -*-
"""Web 端设置中心后端：把桌面版的设置能力统一以 JSON 形式管理。

涵盖六大块（对应桌面版各面板/对话框）：
  1. 模型管理   models/registry.json —— 注册/导入/删除/重命名/设为当前/结构查看
  2. 自动标注   conf / iou / overlap_iou / class_match_mode
  3. 训练配置   底模/设备/预设/超参/数据增强 + 训练模板
  4. 鉴权设置   auth_mode(local/server) / auth_server_url
  5. 导出设置   格式 / confirmed_only / approved_only / include_confidence
  6. 项目配置   类别 / task_type / tag 注册表

所有数据落在项目根目录的 settings.json 与 models/registry.json，均为
人类可读 JSON，桌面版与 Web 版可共用同一份配置。
"""
import os
import json
import uuid
import shutil
import threading
from datetime import datetime

import safepath

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_PATH = os.path.join(ROOT, "settings.json")
MODELS_DIR = os.path.join(ROOT, "models")
REGISTRY_PATH = os.path.join(MODELS_DIR, "registry.json")
_LOCK = threading.RLock()

DEFAULT_SETTINGS = {
    "autolabel": {
        "conf": 0.5, "iou": 0.45, "overlap_iou": 0.45,
        "class_match_mode": "class_id",
    },
    "training": {
        "task": "detect", "base_model": "yolov8n.pt", "device": "cpu",
        "preset": "default", "epochs": 100, "batch": 16, "imgsz": 640,
        "workers": 8, "patience": 100, "freeze": 0,
        "optimizer": "auto", "lr0": 0.01, "lrf": 0.01,
        "momentum": 0.937, "weight_decay": 0.0005,
        "warmup_epochs": 3.0, "warmup_momentum": 0.8, "warmup_bias_lr": 0.1,
        "augment": {
            "hsv_h": 0.015, "hsv_s": 0.7, "hsv_v": 0.4,
            "degrees": 0.0, "translate": 0.1, "scale": 0.5,
            "shear": 0.0, "perspective": 0.0, "flipud": 0.0,
            "fliplr": 0.5, "mosaic": 1.0, "mixup": 0.0,
            "copy_paste": 0.0, "erasing": 0.4,
        },
        "auto_augment": "randaugment", "dropout": 0.0,
        "include_detect_params": False, "include_classify_params": False,
        "include_pose_params": False,
        "pose": 12.0, "kobj": 1.0, "kpt_shape": None,
        "resume": False, "val_ratio": 0.2, "tag_filter": [],
    },
    "train_templates": [],
    "auth": {"mode": "local", "server_url": "http://127.0.0.1:8765"},
    "export": {
        "format": "yolo", "output_dir": "exports", "confirmed_only": True,
        "approved_only": False, "include_confidence": False,
    },
    "project": {
        "classes": ["circle", "square", "triangle"], "task_type": "detect",
        "tags": [], "image_dir": "images", "class_colors": {},
        "auto_register_classes": True,
    },
    "general": {
        "enable_locateanything": True,
        "detect_pose_sort": "filename", "score_strategy": "min",
        "classify_grid_density": 96, "classify_grid_sort": "filename",
        "classify_preview_width": 320, "classify_preview_visible": True,
        "annotation_panel_splitter_sizes": [], "annotation_panel_collapsed": {},
        "window_geometry": {"x": 100, "y": 100, "width": 1400, "height": 900},
        "recent_projects": [], "script_tools": {},
    },
    "high_confidence_threshold": 0.90,
}


def _atomic_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load():
    with _LOCK:
        data = json.loads(json.dumps(DEFAULT_SETTINGS))  # deep copy
        if os.path.exists(SETTINGS_PATH):
            try:
                with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                for key, val in saved.items():
                    if isinstance(val, dict) and isinstance(data.get(key), dict):
                        data[key].update(val)
                    else:
                        data[key] = val
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
        return data


def update(section, values):
    with _LOCK:
        data = load()
        if section not in data:
            raise ValueError("未知设置分组: %s" % section)
        if isinstance(data[section], dict) and isinstance(values, dict):
            data[section].update(values)
        else:
            data[section] = values
        _atomic_write(SETTINGS_PATH, data)
        return data[section]


def reset():
    with _LOCK:
        _atomic_write(SETTINGS_PATH, json.loads(json.dumps(DEFAULT_SETTINGS)))
        return load()


def save_template(name, task, params):
    """新增或覆盖一个训练模板（与桌面版 train_templates.json 语义一致）。"""
    with _LOCK:
        name = (name or "").strip()
        if not name:
            raise ValueError("模板名称不能为空")
        if not isinstance(params, dict):
            raise ValueError("模板参数必须是 JSON 对象")
        data = load()
        templates = data.get("train_templates")
        if not isinstance(templates, list):
            templates = []
        item = next((t for t in templates if isinstance(t, dict)
                     and t.get("name") == name), None)
        if item is None:
            item = {"name": name}
            templates.append(item)
        item.update({"task": task or "detect", "params": params})
        data["train_templates"] = templates
        _atomic_write(SETTINGS_PATH, data)
        return item


def delete_template(name):
    with _LOCK:
        data = load()
        templates = data.get("train_templates") or []
        remain = [t for t in templates if not (isinstance(t, dict) and t.get("name") == name)]
        changed = len(remain) != len(templates)
        if changed:
            data["train_templates"] = remain
            _atomic_write(SETTINGS_PATH, data)
        return changed


# ── 模型注册表 ──────────────────────────────────────────
def _load_registry():
    if os.path.exists(REGISTRY_PATH):
        try:
            with open(REGISTRY_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get("models", []) if isinstance(data, dict) else []
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
    return []


def _save_registry(models):
    _atomic_write(REGISTRY_PATH, {"models": models})


def models():
    with _LOCK:
        regs = _load_registry()
        setting = load()
        for m in regs:
            m["is_current"] = (m.get("name") == setting.get("current_model", ""))
        return regs


def import_model(name, rel_path, task="detect", base_model="imported"):
    with _LOCK:
        regs = _load_registry()
        name = (name or "").strip()
        if not name:
            raise ValueError("模型名称不能为空")
        if any(m.get("name") == name for m in regs):
            raise ValueError("模型已存在")
        info = {
            "id": str(uuid.uuid4()), "name": name, "path": rel_path,
            "task": task, "base_model": base_model,
            "classes": load()["project"]["classes"], "metrics": {},
            "trained_at": datetime.now().isoformat(timespec="seconds"),
            "epochs": 0, "dataset_size": 0, "train_params": {},
            "backend_id": "ultralytics", "model_format": _format_of(rel_path),
        }
        regs.append(info)
        _save_registry(regs)
        return info


def _format_of(path):
    ext = os.path.splitext(path)[1].lower()
    return ext[1:] if ext else "pt"


def delete_model(model_id):
    with _LOCK:
        regs = _load_registry()
        remain = [m for m in regs if m.get("id") != model_id]
        if len(remain) == len(regs):
            return False
        _save_registry(remain)
        return True


def rename_model(model_id, new_name):
    with _LOCK:
        regs = _load_registry()
        for m in regs:
            if m.get("id") == model_id:
                m["name"] = new_name.strip()
                _save_registry(regs)
                return True
        return False


def set_current_model(name):
    with _LOCK:
        data = load()
        data["current_model"] = name
        _atomic_write(SETTINGS_PATH, data)
        return name


def current_model():
    return load().get("current_model", "")


def save_model_file(filename, data_b64):
    import base64
    filename = safepath.safe_name(filename or "model.pt", "模型文件名")
    if not filename.lower().endswith((".pt", ".onnx")):
        raise ValueError("仅支持 .pt / .onnx 模型文件")
    os.makedirs(MODELS_DIR, exist_ok=True)
    target = os.path.join(MODELS_DIR, filename)
    n = 1
    while os.path.exists(target):
        stem, ext = os.path.splitext(filename)
        target = os.path.join(MODELS_DIR, "%s_%d%s" % (stem, n, ext))
        n += 1
    with open(target, "wb") as f:
        f.write(base64.b64decode(data_b64))
    return os.path.basename(target)


def model_structure(model_id):
    """解析模型层级结构（用于辅助设置 freeze）——调用桌面版已有的解析器。"""
    regs = _load_registry()
    info = next((m for m in regs if m.get("id") == model_id), None)
    if info is None:
        raise ValueError("找不到模型")
    path = info.get("path", "")
    path = safepath.contained(ROOT, path if os.path.isabs(path) else os.path.join(ROOT, path))
    if not os.path.exists(path):
        raise ValueError("模型文件不存在: %s" % path)
    import sys
    sys.path.insert(0, ROOT)
    from core.model_structure import parse_model_structure, ModelStructureError
    try:
        layers = parse_model_structure(path)
    except ModelStructureError as e:
        raise ValueError(str(e))
    return [{"index": l.index, "name": l.name, "type": l.type,
             "params": l.params, "output_shape": l.output_shape} for l in layers]
