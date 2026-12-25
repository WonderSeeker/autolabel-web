# -*- coding: utf-8 -*-
"""半自动图像标注系统后端服务（Python 标准库实现，无需额外 Web 依赖）。

在标注能力之上，接入从桌面版移植的角色分权、初审/复核工作流与哈希链审核记录。

启动: python app/server.py [port]
"""
import os
import sys
import json
import uuid
import shutil
import zipfile
import base64
import mimetypes
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote
import safepath

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP_DIR)
sys.path.insert(0, APP_DIR)
sys.path.insert(0, ROOT)
import store
import detector
import auth
import workflow
import projects
import settings

WEB_DIR = os.path.join(ROOT, "web")
IMG_DIR = os.path.join(ROOT, "images")
WORK_DIR = os.path.join(ROOT, "workflow")
IMPORT_TMP_DIR = os.path.join(WORK_DIR, "tmp_import")
EXPORT_DIR = os.path.join(WORK_DIR, "exports")
WF = workflow.WorkflowStore(ROOT)

_IMPORT_FORMATS = {
    "yolo": "YOLO", "coco": "COCO", "labelme": "labelme", "imagefolder": "ImageFolder",
}
_EXPORT_FORMATS = {
    "yolo": "YOLO", "yolo-seg": "YOLO-seg", "coco": "COCO", "labelme": "labelme",
    "imagefolder": "ImageFolder", "csv": "CSV",
}


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


# ── Web 闭环：导入 / 导出 / 视频抽帧 ─────────────────────
def _decode_upload(filename, data_b64):
    """把前端 base64 文件落到临时目录；zip 自动解压并阻止路径穿越与符号链接。"""
    filename = safepath.safe_name(filename or "upload.bin", "上传文件名")
    raw = base64.b64decode(data_b64 or "")
    if not raw:
        raise ValueError("文件数据为空")
    folder = os.path.join(IMPORT_TMP_DIR, uuid.uuid4().hex)
    os.makedirs(folder, exist_ok=True)
    target = safepath.safe_join(folder, filename)
    with open(target, "wb") as f:
        f.write(raw)
    if not filename.lower().endswith(".zip"):
        return target
    with zipfile.ZipFile(target) as zf:
        for info in zf.infolist():
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError("压缩包包含符号链接")
            parts = [p for p in info.filename.replace("\\", "/").split("/") if p and p != "."]
            safepath.safe_join(folder, *parts)
        zf.extractall(folder)
    os.remove(target)
    return folder


def _find_file(root, exts):
    exts = tuple(e.lower() for e in exts)
    if os.path.isfile(root) and root.lower().endswith(exts):
        return root
    for current, _, files in os.walk(root if os.path.isdir(root) else os.path.dirname(root)):
        for name in files:
            if name.lower().endswith(exts):
                return os.path.join(current, name)
    raise ValueError("未找到可导入文件")


def _find_source_dir(root, exts):
    exts = tuple(e.lower() for e in exts)
    base = root if os.path.isdir(root) else os.path.dirname(root)
    for current, _, files in os.walk(base):
        if any(name.lower().endswith(exts) for name in files):
            return current
    return base


def _add_classes(names):
    """把导入发现的新类别写回当前项目 project.json。"""
    added = []
    path = projects.project_file(store.current_project())
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    classes = cfg.get("classes") or []
    for raw in names:
        name = str(raw or "").strip()
        if name and name not in classes:
            classes.append(name)
            added.append(name)
    if added:
        cfg["classes"] = classes
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    return added


def _image_name_for(record):
    """导入记录的 image_path 可能是无扩展名的 stem，映射到项目内真实图片。"""
    raw = Path(str(getattr(record, "image_path", "") or "")).name
    if not raw:
        return ""
    if Path(raw).suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
        return raw
    stem = Path(raw).stem
    for name in store.images():
        if os.path.splitext(name)[0] == stem:
            return name
    return raw


def _merge_import_records(records, mode):
    valid_images = set(store.images())
    added_classes = _add_classes(
        ann.class_name for rec in records for ann in getattr(rec, "annotations", []))
    classes = store.class_names()
    imported = skipped = annotation_count = 0
    details = []
    for rec in records:
        name = _image_name_for(rec)
        if name not in valid_images:
            skipped += 1
            details.append({"image": name or "(未知)", "result": "图片不在当前项目"})
            continue
        label = store.load_label(name)
        existing = label.get("annotations") or []
        if mode == "skip" and existing:
            skipped += 1
            details.append({"image": name, "result": "已有标注，跳过"})
            continue
        incoming = []
        for ann in getattr(rec, "annotations", []):
            data = ann.to_dict()
            if data.get("class_name") in classes:
                data["class_id"] = classes.index(data["class_name"])
            incoming.append(data)
        if mode == "overwrite":
            label["annotations"] = incoming
        else:
            kept = list(existing)
            for data in incoming:
                bbox = data.get("bbox") or []
                duplicate = any(
                    a.get("class_name") == data.get("class_name")
                    and store._iou(bbox, a.get("bbox") or []) > 0.45 for a in kept)
                if not duplicate:
                    kept.append(data)
            label["annotations"] = kept
        size = list(getattr(rec, "image_size", (0, 0)) or (0, 0))
        if any(size):
            label["image_size"] = size
        store.save_label(name, label)
        imported += 1
        annotation_count += len(incoming)
        details.append({"image": name, "result": "导入 %d 个标注" % len(incoming)})
    return {"ok": True, "imported": imported, "skipped": skipped,
            "annotations": annotation_count, "new_classes": added_classes,
            "details": details[:50]}


def _import_imagefolder(source, mode):
    from core.formats.imagefolder import ImageFolderImporter
    structure = ImageFolderImporter().scan_structure(Path(source))
    if not structure:
        raise ValueError("未发现 ImageFolder 类别目录")
    added_classes = _add_classes(structure.keys())
    image_dir = projects.image_dir(store.current_project())
    imported = skipped = 0
    details = []
    for cls, paths in structure.items():
        for src in paths:
            final = os.path.basename(str(src))
            target = os.path.join(image_dir, final)
            if os.path.exists(target):
                if mode == "skip":
                    skipped += 1
                    continue
                stem, ext = os.path.splitext(final)
                n = 1
                while os.path.exists(target):
                    final = "%s_%d%s" % (stem, n, ext)
                    target = os.path.join(image_dir, final)
                    n += 1
            shutil.copy2(str(src), target)
            label = store.empty_label(final)
            label["image_tags"] = [cls]
            label["image_tags_confirmed"] = True
            label["image_tags_source"] = "import"
            store.save_label(final, label)
            imported += 1
            details.append({"image": final, "class": cls})
    return {"ok": True, "imported": imported, "skipped": skipped,
            "new_classes": added_classes, "details": details[:50]}


def _do_import(data):
    from core.formats import get_import_registry
    key = str(data.get("format", "")).strip().lower()
    fmt = _IMPORT_FORMATS.get(key)
    if not fmt:
        raise ValueError("不支持的导入格式: %s" % key)
    mode = str(data.get("conflict_mode", "skip")).strip().lower()
    if mode not in ("skip", "overwrite", "merge"):
        raise ValueError("冲突策略必须是 skip / overwrite / merge")
    source = _decode_upload(data.get("filename", ""), data.get("data", ""))
    if fmt == "ImageFolder":
        return _import_imagefolder(source, mode)
    registry = get_import_registry()
    info = registry.get(fmt)
    if info is None:
        raise ValueError("导入格式未注册: %s" % fmt)
    if info.input_is_file:
        source = _find_file(source, [".json"] if fmt == "COCO" else [".txt", ".json"])
    else:
        exts = [".json"] if fmt == "labelme" else [".txt"]
        source = _find_source_dir(source, exts)
    records = registry.import_records(fmt, source, store.class_names())
    return _merge_import_records(records, mode)


def _to_annotation(name):
    """Web 字典标注 → 桌面 dataclass；过滤历史 model_scores 中的非数值元信息。"""
    from core.annotation import ImageAnnotation
    data = store.load_label(name)
    for ann in data.get("annotations") or []:
        scores = ann.get("model_scores")
        if isinstance(scores, dict):
            ann["model_scores"] = {
                k: float(v) for k, v in scores.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
        else:
            ann["model_scores"] = {}
    return ImageAnnotation.from_dict(data)


def _do_export(data):
    from core.formats import get_export_registry
    cfg = (settings.load().get("export") or {})
    key = str(data.get("format") or cfg.get("format") or "yolo").strip().lower()
    fmt = _EXPORT_FORMATS.get(key)
    if not fmt:
        raise ValueError("不支持的导出格式: %s" % key)
    relative = str(data.get("output_dir") or cfg.get("output_dir") or "exports")
    out_dir = safepath.contained(ROOT, relative if os.path.isabs(relative) else os.path.join(ROOT, relative))
    os.makedirs(out_dir, exist_ok=True)
    only_confirmed = bool(data.get("confirmed_only", cfg.get("confirmed_only", True)))
    approved_only = bool(data.get("approved_only", cfg.get("approved_only", False)))
    include_confidence = bool(data.get("include_confidence", cfg.get("include_confidence", False)))
    annotations = [_to_annotation(name) for name in store.images()]
    get_export_registry().export(
        fmt, annotations, out_dir, classes=store.class_names(),
        only_confirmed=only_confirmed,
        source_image_dir=projects.image_dir(store.current_project()),
        stage_filter=["approved"] if approved_only else None,
        include_confidence=include_confidence,
    )
    files = []
    for current, _, names in os.walk(out_dir):
        for name in names:
            full = os.path.join(current, name)
            files.append(os.path.relpath(full, out_dir).replace("\\", "/"))
    bundle_id = uuid.uuid4().hex
    os.makedirs(EXPORT_DIR, exist_ok=True)
    zip_path = os.path.join(EXPORT_DIR, bundle_id + ".zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in files:
            zf.write(os.path.join(out_dir, *name.split("/")), arcname=name)
    return {"ok": True, "id": bundle_id, "format": fmt,
            "download": "/api/export/download?id=" + bundle_id,
            "files": sorted(files), "count": len(files)}


def _do_video_import(data):
    from core.video_frames import SamplingParams, assign_output_prefixes, extract_frames
    videos = data.get("videos") or []
    if not videos:
        raise ValueError("请至少选择一个视频")
    params = SamplingParams(
        mode=str(data.get("mode", "interval")),
        interval=max(1, int(data.get("interval", 30))),
        target_fps=max(0.1, float(data.get("target_fps", 1.0))),
        max_frames=max(1, int(data.get("max_frames", 500))),
    )
    paths = []
    for item in videos:
        paths.append(Path(_decode_upload(item.get("name", "video.mp4"), item.get("data", ""))))
    prefixes = assign_output_prefixes(paths)
    out_dir = projects.image_dir(store.current_project())
    results = []
    for path, prefix in zip(paths, prefixes):
        result = extract_frames(path, out_dir, params, prefix=prefix)
        results.append({"video": path.name, "prefix": prefix,
                        "written": result.written, "skipped": result.skipped,
                        "failed": result.failed, "error": result.error})
    return {"ok": True, "written": sum(r["written"] for r in results),
            "skipped": sum(r["skipped"] for r in results),
            "failed": sum(1 for r in results if r["failed"]), "results": results}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,DELETE,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _identity(self):
        info = auth.verify(auth.token_from_header(self.headers.get("Authorization")))
        if info is None:
            info = auth.verify(self._body_token_cache)
        return info

    def _require(self, role=None):
        token = auth.token_from_header(self.headers.get("Authorization"))
        if token is None:
            # 兼容 body 中携带 token 的调用方
            token = getattr(self, "_body_token_cache", None)
        info = auth.verify(token)
        if info is None:
            self._send(401, _json_bytes({"error": "未登录或登录已过期"}))
            return None
        if role and info["role"] != role and info["role"] != "admin":
            self._send(403, _json_bytes({"error": "当前角色无权执行此操作"}))
            return None
        return info

    def do_OPTIONS(self):
        self._send(200)

    # ───────────────────────── GET ─────────────────────────
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        self._body_token_cache = qs.get("token", [None])[0]
        try:
            if path == "/api/project":
                return self._send(200, _json_bytes(store.project()))
            if path == "/api/overview":
                return self._send(200, _json_bytes(store.overview()))
            if path == "/api/stats":
                return self._send(200, _json_bytes(self._stats()))
            if path == "/api/label":
                name = qs.get("name", [""])[0]
                return self._send(200, _json_bytes(store.load_label(name)))
            if path.startswith("/api/image/"):
                name = safepath.safe_name(unquote(path[len("/api/image/"):]), "图片名")
                return self._serve_file(store.image_path(name))

            # ---- 项目管理 ----
            if path == "/api/projects":
                return self._send(200, _json_bytes({
                    "projects": projects.list_projects(), "current": store.current_project(),
                }))

            # ---- 设置中心 ----
            if path == "/api/settings":
                if not self._require():
                    return None
                return self._send(200, _json_bytes(settings.load()))
            if path == "/api/settings/models":
                if not self._require():
                    return None
                return self._send(200, _json_bytes({"models": settings.models()}))
            if path == "/api/settings/model/structure":
                if not self._require():
                    return None
                mid = qs.get("id", [""])[0]
                try:
                    return self._send(200, _json_bytes({"layers": settings.model_structure(mid)}))
                except ValueError as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
            if path == "/api/export/download":
                if not self._require():
                    return None
                bundle_id = qs.get("id", [""])[0]
                if not bundle_id or any(c not in "0123456789abcdef" for c in bundle_id.lower()):
                    return self._send(400, _json_bytes({"error": "无效的下载编号"}))
                return self._serve_file(safepath.safe_join(EXPORT_DIR, bundle_id + ".zip"))
            if path == "/admin.html" or path == "/settings.html":
                return self._serve_file(os.path.join(WEB_DIR, path[1:]))

            # ---- 鉴权与工作流 ----
            if path == "/api/me":
                info = self._require()
                return self._send(200, _json_bytes({"ok": True, **info})) if info else None
            if path == "/api/roles":
                return self._send(200, _json_bytes({
                    "roles": workflow.ROLE_LABELS, "stages": workflow.STAGE_LABELS,
                    "actions": workflow.ACTION_LABELS,
                }))
            if path == "/api/users":
                if not self._require("admin"):
                    return None
                return self._send(200, _json_bytes({"users": auth.list_users()}))
            if path == "/api/workflow/queue":
                if not self._require():
                    return None
                stage = qs.get("stage", [None])[0]
                return self._send(200, _json_bytes(self._queue(stage)))
            if path == "/api/workflow/events":
                name = qs.get("name", [None])[0]
                limit = qs.get("limit", [None])[0]
                limit = int(limit) if limit and limit.isdigit() else None
                return self._send(200, _json_bytes({
                    "events": WF.read_events(image=name, limit=limit),
                    "chain": WF.verify_chain(),
                }))
            if path == "/api/workflow/versions":
                name = safepath.safe_name(qs.get("name", [""])[0], "图片名")
                stem = os.path.splitext(name)[0]
                return self._send(200, _json_bytes({"versions": WF.list_versions(stem)}))

            if path == "/" or path == "/index.html":
                return self._serve_file(os.path.join(WEB_DIR, "index.html"))
            if path.startswith("/web/"):
                rel = unquote(path[len("/web/"):])
                return self._serve_file(safepath.safe_join(WEB_DIR, rel))
            return self._send(404, _json_bytes({"error": "not found"}))
        except ValueError as e:
            return self._send(400, _json_bytes({"error": str(e)}))
        except Exception as e:
            return self._send(500, _json_bytes({"error": str(e)}))

    # ───────────────────────── POST ────────────────────────
    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        data = self._body()
        self._body_token_cache = data.get("token")
        try:
            if path == "/api/label":
                name = data.get("name", "")
                if not name:
                    return self._send(400, _json_bytes({"error": "missing name"}))
                store.save_label(name, data.get("label", {}))
                return self._send(200, _json_bytes({"ok": True}))
            if path == "/api/autolabel":
                name = data.get("name", "")
                cfg = settings.load()["autolabel"]
                conf = float(data.get("conf", cfg["conf"]))
                iou = float(data.get("iou", cfg["iou"]))
                detector.set_current_model(settings.current_model())
                dets = detector.detect(store.image_path(name), conf, iou, store.class_names())
                label = store.load_label(name)
                added = store.merge_detections(label, dets, iou_threshold=iou)
                store.save_label(name, label)
                return self._send(200, _json_bytes({
                    "ok": True, "added": added, "detected": len(dets),
                    "backend": detector.backend(), "label": label,
                }))
            if path == "/api/autolabel_all":
                cfg = settings.load()["autolabel"]
                conf = float(data.get("conf", cfg["conf"]))
                iou = float(data.get("iou", cfg["iou"]))
                detector.set_current_model(settings.current_model())
                class_names = store.class_names()
                total, detail = 0, []
                for name in store.images():
                    dets = detector.detect(store.image_path(name), conf, iou, class_names)
                    label = store.load_label(name)
                    added = store.merge_detections(label, dets, iou_threshold=iou)
                    if added:
                        store.save_label(name, label)
                    total += added
                    detail.append({"name": name, "added": added})
                return self._send(200, _json_bytes({
                    "ok": True, "added": total, "conf": conf, "iou": iou,
                    "backend": detector.backend(), "detail": detail,
                }))
            if path == "/api/high_confirm":
                info = self._require()
                if not info:
                    return None
                cfg = settings.load()
                threshold = max(0.0, min(1.0, float(data.get("threshold", cfg.get("high_confidence_threshold", 0.9)))))
                targets = [data["name"]] if data.get("name") else store.images()
                confirmed_boxes, changed, skipped = 0, [], []
                for name in targets:
                    label = store.load_label(name)
                    hits = [a for a in label.get("annotations", [])
                            if not a.get("confirmed") and float(a.get("confidence", 0.0)) >= threshold]
                    if not hits:
                        continue
                    stage = (label.get("workflow") or {}).get("stage", "unlabeled")
                    if not workflow.can_transition(stage, "high_confirm", info["role"]):
                        skipped.append({"name": name, "reason": "当前阶段或角色不允许高置信确认"})
                        continue
                    for a in hits:
                        a["confirmed"] = True
                    store.save_label(name, label)
                    result, code = self._workflow_action(info, {"name": name, "action": "high_confirm"})
                    if code != 200:
                        skipped.append({"name": name, "reason": result.get("error", "工作流拒绝")})
                        continue
                    confirmed_boxes += len(hits)
                    changed.append(name)
                return self._send(200, _json_bytes({
                    "ok": True, "threshold": threshold, "images": len(changed),
                    "confirmed_boxes": confirmed_boxes, "skipped": skipped,
                }))
            if path == "/api/reset_label":
                name = data.get("name", "")
                if not name:
                    return self._send(400, _json_bytes({"error": "missing name"}))
                p = store.label_path(name)
                if os.path.exists(p):
                    os.remove(p)
                return self._send(200, _json_bytes({"ok": True, "label": store.load_label(name)}))

            # ---- 项目切换/新建/上传 ----
            if path == "/api/project/switch":
                name = data.get("name", "demo")
                try:
                    store.set_project(name)
                except ValueError as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
                return self._send(200, _json_bytes({
                    "ok": True, "current": name, "project": store.project(),
                    "images": store.images(),
                }))
            if path == "/api/project/create":
                try:
                    info = projects.create(data.get("name", ""), data.get("classes"))
                except ValueError as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
                return self._send(200, _json_bytes({"ok": True, "project": info}))
            if path == "/api/project/upload":
                name = data.get("name", "")
                b64 = data.get("data", "")
                if not name or not b64:
                    return self._send(400, _json_bytes({"error": "缺少文件数据"}))
                try:
                    saved = projects.save_upload(store.current_project(), name, b64)
                except Exception as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
                return self._send(200, _json_bytes({"ok": True, "name": saved}))

            # ---- 导入 / 导出 / 视频帧 ----
            if path == "/api/import/annotations":
                if not self._require():
                    return None
                try:
                    return self._send(200, _json_bytes(_do_import(data)))
                except Exception as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
            if path == "/api/export/annotations":
                if not self._require():
                    return None
                try:
                    return self._send(200, _json_bytes(_do_export(data)))
                except Exception as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
            if path == "/api/video/import":
                if not self._require():
                    return None
                try:
                    return self._send(200, _json_bytes(_do_video_import(data)))
                except Exception as e:
                    return self._send(400, _json_bytes({"error": str(e)}))

            # ---- 设置中心 ----
            if path == "/api/settings/update":
                if not self._require("admin"):
                    return None
                try:
                    section = data.get("section", "")
                    result = settings.update(section, data.get("values", {}))
                    return self._send(200, _json_bytes({"ok": True, "section": result}))
                except ValueError as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
            if path == "/api/settings/reset":
                if not self._require("admin"):
                    return None
                return self._send(200, _json_bytes({"ok": True, "settings": settings.reset()}))
            if path == "/api/settings/model/upload":
                if not self._require("admin"):
                    return None
                try:
                    saved = settings.save_model_file(data.get("name", ""), data.get("data", ""))
                    return self._send(200, _json_bytes({"ok": True, "filename": saved}))
                except ValueError as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
            if path == "/api/settings/model/import":
                if not self._require("admin"):
                    return None
                try:
                    info = settings.import_model(
                        data.get("name", ""), data.get("path", ""),
                        data.get("task", "detect"), data.get("base_model", "imported"))
                    return self._send(200, _json_bytes({"ok": True, "model": info}))
                except ValueError as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
            if path == "/api/settings/model/delete":
                if not self._require("admin"):
                    return None
                return self._send(200, _json_bytes({"ok": settings.delete_model(data.get("id", ""))}))
            if path == "/api/settings/model/rename":
                if not self._require("admin"):
                    return None
                return self._send(200, _json_bytes({
                    "ok": settings.rename_model(data.get("id", ""), data.get("name", ""))}))
            if path == "/api/settings/model/current":
                if not self._require("admin"):
                    return None
                return self._send(200, _json_bytes({
                    "ok": True, "current": settings.set_current_model(data.get("name", ""))}))
            if path == "/api/settings/template/save":
                if not self._require("admin"):
                    return None
                try:
                    item = settings.save_template(
                        data.get("name", ""), data.get("task", "detect"),
                        data.get("params", {}))
                    return self._send(200, _json_bytes({"ok": True, "template": item}))
                except ValueError as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
            if path == "/api/settings/template/delete":
                if not self._require("admin"):
                    return None
                return self._send(200, _json_bytes({
                    "ok": settings.delete_template(data.get("name", ""))}))

            # ---- 鉴权 ----
            if path == "/api/login":
                info = auth.login(data.get("name", ""), data.get("password", ""))
                if info is None:
                    return self._send(401, _json_bytes({"error": "用户名或密码错误"}))
                return self._send(200, _json_bytes({"ok": True, **info}))
            if path == "/api/change_password":
                info = self._require()
                if not info:
                    return None
                try:
                    changed = auth.change_password(
                        info["name"], data.get("old_password", ""),
                        data.get("new_password", ""))
                except ValueError as e:
                    return self._send(400, _json_bytes({"error": str(e)}))
                if not changed:
                    return self._send(400, _json_bytes({"error": "旧密码错误或用户不存在"}))
                return self._send(200, _json_bytes({"ok": True}))
            if path == "/api/logout":
                auth.logout(getattr(self, "_body_token_cache", None))
                return self._send(200, _json_bytes({"ok": True}))
            if path == "/api/users":
                if not self._require("admin"):
                    return None
                try:
                    return self._send(200, _json_bytes({
                        "ok": True,
                        "user": auth.add_user(data.get("name", ""), data.get("password", ""), data.get("role", "")),
                    }))
                except ValueError as e:
                    return self._send(400, _json_bytes({"error": str(e)}))

            # ---- 工作流动作 ----
            if path == "/api/workflow/action":
                info = self._require()
                if not info:
                    return None
                result, code = self._workflow_action(info, data)
                return self._send(code, _json_bytes(result))
            if path == "/api/workflow/rollback":
                info = self._require()
                if not info:
                    return None
                result, code = self._rollback(info, data)
                return self._send(code, _json_bytes(result))

            return self._send(404, _json_bytes({"error": "not found"}))
        except ValueError as e:
            return self._send(400, _json_bytes({"error": str(e)}))
        except Exception as e:
            return self._send(500, _json_bytes({"error": str(e)}))

    def do_DELETE(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        self._body_token_cache = qs.get("token", [None])[0]
        if parsed.path == "/api/users":
            if not self._require("admin"):
                return None
            name = qs.get("name", [""])[0]
            return self._send(200, _json_bytes({"ok": auth.remove_user(name)}))
        return self._send(404, _json_bytes({"error": "not found"}))

    # ─────────────────── 工作流业务 ───────────────────
    def _workflow_action(self, info, data):
        name = data.get("name", "")
        action = data.get("action", "")
        if not name or action not in workflow._TARGET:
            return {"error": "参数不完整或动作非法"}, 400
        label = store.load_label(name)
        wf = dict(label.get("workflow") or {})
        stage = wf.get("stage", "unlabeled")
        role = info["role"]
        if not workflow.can_transition(stage, action, role):
            return {
                "error": "当前阶段 %s 不允许 %s 执行 %s" % (
                    workflow.STAGE_LABELS.get(stage, stage), workflow.ROLE_LABELS.get(role, role),
                    workflow.ACTION_LABELS.get(action, action)),
                "stage": stage, "role": role, "action": action,
            }, 403
        stem = os.path.splitext(name)[0]
        version = int(wf.get("version", 0))
        detail = {}
        if action == "reject":
            detail["reason"] = data.get("reason", "")
        if action == "high_confirm":
            cfg = settings.load()
            detail["threshold"] = cfg.get("high_confidence_threshold", 0.9)
            detail["score_strategy"] = (cfg.get("general") or {}).get("score_strategy", "min")
        trans = WF.commit_transition(
            stem, label, actor=info["name"], role=role, action=action,
            image=name, from_stage=stage, detail=detail,
        )
        new_version = max(version + 1, trans["version"])
        wf["stage"] = workflow.target_stage(action)
        wf["version"] = new_version
        wf["updated_at"] = workflow.now_iso()
        if action in ("initial_submit", "edit", "high_confirm", "rollback"):
            wf["assignee"] = info["name"]
        if action in ("approve", "reject", "claim_review"):
            wf["reviewer"] = info["name"]
        label["workflow"] = wf
        store.save_label(name, label)
        return {
            "ok": True, "name": name, "action": action,
            "from_stage": stage, "stage": wf["stage"], "version": new_version,
            "actor": info["name"], "role": role, "event": trans["event"],
        }, 200

    def _rollback(self, info, data):
        name = data.get("name", "")
        if not name:
            return {"error": "缺少图片名"}, 400
        label = store.load_label(name)
        wf = dict(label.get("workflow") or {})
        stage = wf.get("stage", "unlabeled")
        role = info["role"]
        if not workflow.can_transition(stage, "rollback", role):
            return {"error": "当前阶段不允许该角色回退"}, 403
        stem = os.path.splitext(name)[0]
        versions = WF.list_versions(stem)
        if not versions:
            return {"error": "没有可回退的版本"}, 400
        target = data.get("version") or versions[-1]
        snapshot = WF.load_version(stem, target)
        if snapshot is None:
            return {"error": "版本文件不存在或损坏"}, 400
        new_label = dict(snapshot)
        new_wf = dict(new_label.get("workflow") or {})
        version = int(wf.get("version", 0))
        trans = WF.commit_transition(
            stem, label, actor=info["name"], role=role, action="rollback",
            image=name, from_stage=stage, detail={"restored": target},
        )
        new_version = max(version + 1, trans["version"])
        new_wf["stage"] = "initial_editing"
        new_wf["version"] = new_version
        new_wf["updated_at"] = workflow.now_iso()
        new_wf["assignee"] = info["name"]
        new_wf["reviewer"] = ""
        new_label["workflow"] = new_wf
        store.save_label(name, new_label)
        return {
            "ok": True, "name": name, "restored": target,
            "stage": "initial_editing", "version": new_version, "event": trans["event"],
        }, 200

    def _queue(self, stage=None):
        rows = []
        for name in store.images():
            label = store.load_label(name)
            wf = label.get("workflow") or {}
            current = wf.get("stage", "unlabeled")
            if stage and current != stage:
                continue
            anns = label.get("annotations", [])
            confs = [a.get("confidence", 0) for a in anns if isinstance(a.get("confidence"), (int, float))]
            score = round(sum(confs) / len(confs), 3) if confs else 0.0
            rows.append({
                "name": name, "stage": current, "score": score,
                "assignee": wf.get("assignee", ""), "reviewer": wf.get("reviewer", ""),
                "version": wf.get("version", 0), "updated_at": wf.get("updated_at", ""),
            })
        rows.sort(key=lambda r: (r["score"], r["name"]))
        return {"queue": rows}

    def _stats(self):
        rows = store.overview()
        total_box = sum(r["total"] for r in rows)
        confirmed = sum(r["confirmed"] for r in rows)
        stages = {}
        for name in store.images():
            wf = store.load_label(name).get("workflow") or {}
            st = wf.get("stage", "unlabeled")
            stages[st] = stages.get(st, 0) + 1
        return {
            "total_images": len(rows),
            "labeled_images": sum(1 for r in rows if r["total"] > 0),
            "done_images": sum(1 for r in rows if r["status"] == "done"),
            "total_boxes": total_box, "confirmed_boxes": confirmed,
            "pending_boxes": sum(r["pending"] for r in rows),
            "progress": round(confirmed / total_box * 100, 1) if total_box else 0.0,
            "backend": detector.backend(), "stages": stages,
            "audit_events": len(WF.read_events()),
        }

    def _serve_file(self, full):
        if not os.path.isfile(full):
            return self._send(404, _json_bytes({"error": "not found"}))
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            return self._send(200, f.read(), ctype)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("AutoLabel server running at http://127.0.0.1:%d" % port, flush=True)
    print("Backend detector:", detector.backend(), flush=True)
    print("Auth users:", auth.list_users(), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
