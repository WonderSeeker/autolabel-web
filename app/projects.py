# -*- coding: utf-8 -*-
"""多项目管理：projects/ 下每个子目录是一个独立标注项目。

默认项目 "demo" 直接指向工程根目录，兼容既有 images/labels/project.json。
每个项目结构：project.json / images/ / labels/ / workflow/。
"""
import os
import json
import shutil
import safepath

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECTS_DIR = os.path.join(ROOT, "projects")
DEFAULT_CLASSES = ["circle", "square", "triangle"]


def _root(name):
    if name == "demo":
        return ROOT
    safe = safepath.safe_name(name, "项目名")
    return safepath.contained(PROJECTS_DIR, os.path.join(PROJECTS_DIR, safe))


def exists(name):
    if name == "demo":
        return True
    return os.path.isdir(_root(name))


def list_projects():
    out = [{
        "name": "demo", "path": ".",
        "images": len([f for f in os.listdir(os.path.join(ROOT, "images")) if f.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp"))])
        if os.path.isdir(os.path.join(ROOT, "images")) else 0,
    }]
    if os.path.isdir(PROJECTS_DIR):
        for name in sorted(os.listdir(PROJECTS_DIR)):
            d = os.path.join(PROJECTS_DIR, name)
            if not os.path.isdir(d):
                continue
            imgdir = os.path.join(d, "images")
            n = len([f for f in os.listdir(imgdir) if f.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp"))]) if os.path.isdir(imgdir) else 0
            out.append({"name": name, "path": "projects/" + name, "images": n})
    return out


def create(name, class_names=None):
    name = safepath.safe_name(name, "项目名")
    if name == "demo":
        raise ValueError("项目名非法或已存在")
    target = _root(name)
    if os.path.exists(target):
        raise ValueError("项目已存在")
    for sub in ("images", "labels", "workflow"):
        os.makedirs(os.path.join(target, sub), exist_ok=True)
    cfg = {
        "name": name, "image_dir": "images", "label_dir": "labels",
        "classes": class_names or DEFAULT_CLASSES, "class_colors": {},
        "keypoint_templates": {}, "default_model": "",
        "auto_label_conf": 0.5, "auto_label_iou": 0.45, "version": "1.0",
        "task_type": "detect", "auto_register_classes": True, "tags": [],
    }
    with open(os.path.join(target, "project.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return {"name": name, "path": "projects/" + name, "images": 0}


def project_file(name):
    p = os.path.join(_root(name), "project.json")
    if not os.path.exists(p):
        return os.path.join(ROOT, "project.json")
    return p


def image_dir(name):
    return os.path.join(_root(name), "images")


def label_dir(name):
    return os.path.join(_root(name), "labels")


def workflow_dir(name):
    return os.path.join(_root(name), "workflow")


def save_upload(name, filename, data_b64):
    """把 base64 图片写入项目 images/，返回保存的文件名。"""
    import base64
    filename = safepath.safe_name(filename or "image.png", "文件名")
    stem, ext = os.path.splitext(filename)
    ext = ext.lower() if ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp") else ".png"
    final = stem + ext
    target = safepath.safe_join(image_dir(name), final)
    n = 1
    while os.path.exists(target):
        final = "%s_%d%s" % (stem, n, ext)
        target = os.path.join(image_dir(name), final)
        n += 1
    os.makedirs(image_dir(name), exist_ok=True)
    with open(target, "wb") as f:
        f.write(base64.b64decode(data_b64))
    return final
