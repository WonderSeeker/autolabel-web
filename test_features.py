# -*- coding: utf-8 -*-
"""新增功能端到端测试：登录门禁、项目/上传、标注框说明字段。

可通过环境变量 AL_BASE / AL_ROOT 指定服务地址与工程根目录。
"""
import base64
import json
import os
import shutil
import tempfile
import urllib.request
import urllib.error
from pathlib import Path

BASE = os.environ.get("AL_BASE", "http://127.0.0.1:8765").rstrip("/")
ROOT = Path(os.environ.get("AL_ROOT", Path(__file__).resolve().parent))
TEST_PROJECT = "testproj_features"
BACKUP = {
    ROOT / "settings.json": None,
    ROOT / "workflow" / "users.json": None,
    ROOT / "labels" / "sample_01.json": None,
}
for _p in BACKUP:
    if _p.exists():
        BACKUP[_p] = _p.read_bytes()
PASS, FAIL = [], []
test_proj_dir = ROOT / "projects" / TEST_PROJECT
export_zip = None
export_out = None
video_path = os.path.join(tempfile.gettempdir(), "test_features_video.avi")
new_frames = []


def req(path, data=None, token=None, method=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = json.dumps(data or {}).encode() if data is not None else None
    r = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)
    try:
        resp = urllib.request.urlopen(r)
        return resp.status, json.load(resp)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("[PASS] " if cond else "[FAIL] ") + name + ("  " + str(detail) if detail else ""))


def cleanup():
    """无论测试是否异常中断，都尽力恢复备份并删除临时产物。"""
    for name in new_frames:
        (ROOT / "images" / name).unlink(missing_ok=True)
    if os.path.exists(video_path):
        os.remove(video_path)
    if export_out and export_out.exists():
        shutil.rmtree(export_out, ignore_errors=True)
    if export_zip and export_zip.exists():
        export_zip.unlink(missing_ok=True)
    if test_proj_dir.exists():
        shutil.rmtree(test_proj_dir, ignore_errors=True)
    for _p, _data in BACKUP.items():
        try:
            if _data is None:
                if _p.exists():
                    _p.unlink()
            else:
                _p.parent.mkdir(parents=True, exist_ok=True)
                _p.write_bytes(_data)
        except OSError as e:
            print("[WARN] 恢复 %s 失败: %s" % (_p, e))


print("=" * 64)
try:
    # 1. 登录门禁：未登录 me 应 401
    s, d = req("/api/me")
    check("未登录 /api/me 返回401", s == 401)

    # 2. 登录
    s, d = req("/api/login", {"name": "initial", "password": "initial123"})
    token = d.get("token", "")
    check("初审员登录", s == 200 and d.get("role") == "initial_reviewer")
    s, d = req("/api/me", token=token)
    check("带token访问me", s == 200 and d.get("name") == "initial")

    # 3. 项目列表
    s, d = req("/api/projects", token=token)
    names = [p["name"] for p in d.get("projects", [])]
    check("项目列表含demo", "demo" in names, names)

    # 4. 新建项目（使用独立测试项目，避免与历史数据冲突）
    if test_proj_dir.exists():
        shutil.rmtree(test_proj_dir)
    s, d = req("/api/project/create", {"name": TEST_PROJECT, "classes": ["circle", "square"]}, token=token)
    check("新建项目", s == 200 and d.get("ok"), d.get("error"))

    # 5. 切换到新项目
    s, d = req("/api/project/switch", {"name": TEST_PROJECT}, token=token)
    check("切换项目", s == 200 and d.get("current") == TEST_PROJECT
          and d.get("project", {}).get("classes") == ["circle", "square"], d.get("error"))

    # 6. 上传图片（1x1 PNG）
    png_b64 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==")
    s, d = req("/api/project/upload", {"name": "uploaded.png", "data": base64.b64encode(png_b64).decode()}, token=token)
    check("上传图片", s == 200 and d.get("ok") and d.get("name") == "uploaded.png", d.get("error", d.get("name")))

    # 7. 新项目图片列表含上传图
    s, d = req("/api/overview", token=token)
    check("新项目图片列表", any(r["name"] == "uploaded.png" for r in d), [r["name"] for r in d])

    # 8. 标注框 description 字段持久化
    lab = {"schema_version": 1, "image_path": "uploaded.png", "image_size": [1, 1],
           "annotations": [{"schema_version": 1, "id": "t1", "class_name": "circle", "class_id": 0,
                            "bbox": [0.1, 0.1, 0.3, 0.3], "confidence": 1.0, "confirmed": True,
                            "source": "manual", "description": "圆形-测试说明", "model_scores": {}}]}
    s, d = req("/api/label", {"name": "uploaded.png", "label": lab}, token=token)
    s, d = req("/api/label?name=uploaded.png", token=token)
    desc = d.get("annotations", [{}])[0].get("description")
    check("形状说明字段持久化", desc == "圆形-测试说明", desc)

    # 9. 切回 demo 项目
    s, d = req("/api/project/switch", {"name": "demo"}, token=token)
    check("切回demo项目", s == 200 and d.get("current") == "demo")

    # 10. demo 图片仍可访问
    s, d = req("/api/label?name=sample_01.png", token=token)
    check("demo标注仍可读取", s == 200 and "annotations" in d)

    # 11. 设置中心全量配置（桌面版配置项）
    s, d = req("/api/login", {"name": "admin", "password": "admin123"})
    admin_token = d.get("token", "")
    check("管理员登录（设置中心）", s == 200 and bool(admin_token))
    s, cfg = req("/api/settings", token=admin_token)
    check("设置分组齐全", s == 200 and all(k in cfg for k in (
        "autolabel", "training", "train_templates", "auth", "export", "project", "general")), sorted(cfg) if s == 200 else cfg)
    check("训练高级参数齐全", all(k in cfg["training"] for k in (
        "workers", "patience", "lrf", "momentum", "weight_decay", "warmup_epochs",
        "auto_augment", "pose", "kobj", "kpt_shape", "resume", "val_ratio", "tag_filter")))
    check("导出/项目细项齐全", "output_dir" in cfg["export"] and all(k in cfg["project"] for k in (
        "image_dir", "class_colors", "auto_register_classes")))

    for section, values in (
        ("general", {"enable_locateanything": False, "score_strategy": "mean",
                     "detect_pose_sort": "confidence", "classify_grid_density": 128}),
        ("training", {"workers": 4, "resume": True, "val_ratio": 0.1, "kpt_shape": [17, 3]}),
        ("export", {"format": "yolo-seg", "output_dir": "out_labels"}),
        ("project", {"image_dir": "imgs", "class_colors": {"circle": "#ff0000"},
                     "auto_register_classes": False}),
    ):
        s, d = req("/api/settings/update", {"section": section, "values": values, "token": admin_token})
        check("保存设置分组 " + section, s == 200 and d.get("ok"), d.get("error"))
    s, cfg = req("/api/settings", token=admin_token)
    check("全量设置持久化", cfg["general"]["score_strategy"] == "mean"
          and cfg["training"]["kpt_shape"] == [17, 3]
          and cfg["export"]["format"] == "yolo-seg"
          and cfg["project"]["class_colors"] == {"circle": "#ff0000"}, cfg["general"]["score_strategy"])

    s, d = req("/api/settings/template/save", {"name": "smoke", "task": "detect",
               "params": {"epochs": 7}, "token": admin_token})
    check("保存训练模板", s == 200 and d.get("ok"), d.get("error"))
    s, cfg = req("/api/settings", token=admin_token)
    check("训练模板持久化", any(t["name"] == "smoke" and t["params"]["epochs"] == 7
                           for t in cfg["train_templates"]))
    s, d = req("/api/settings/template/delete", {"name": "smoke", "token": admin_token})
    check("删除训练模板", s == 200 and d.get("ok"), d)

    s, d = req("/api/roles")
    check("高置信确认动作可用", "high_confirm" in d.get("actions", {}))

    s, d = req("/api/users", {"name": "pwdtest", "password": "old123", "role": "reviewer"},
               token=admin_token)
    check("创建改密测试用户", s == 200 and d.get("ok"), d.get("error"))
    s, d = req("/api/login", {"name": "pwdtest", "password": "old123"})
    ptoken = d.get("token", "")
    s, d = req("/api/change_password", {"old_password": "old123", "new_password": "new456",
               "token": ptoken})
    check("修改密码", s == 200 and d.get("ok"), d.get("error"))
    s, _ = req("/api/login", {"name": "pwdtest", "password": "old123"})
    check("旧密码已失效", s == 401)
    s, d = req("/api/login", {"name": "pwdtest", "password": "new456"})
    check("新密码可登录", s == 200 and bool(d.get("token")))
    s, _ = req("/api/users?name=pwdtest&token=" + admin_token, method="DELETE")
    check("清理改密测试用户", s == 200)

    # 12. Web 闭环：导入标注 / 导出结果 / 视频帧导入
    coco = {
        "images": [{"id": 1, "file_name": "sample_01.png", "width": 100, "height": 100}],
        "categories": [{"id": 1, "name": "circle"}],
        "annotations": [{"id": 1, "image_id": 1, "category_id": 1,
                         "bbox": [10, 10, 20, 20], "area": 400, "iscrowd": 0}],
    }
    s, d = req("/api/import/annotations", {
        "format": "coco", "filename": "smoke.json",
        "data": base64.b64encode(json.dumps(coco).encode()).decode(),
        "conflict_mode": "overwrite", "token": admin_token,
    })
    check("COCO 标注导入接口", s == 200 and d.get("imported") == 1 and d.get("annotations") == 1, d)
    s, d = req("/api/label?name=sample_01.png", token=admin_token)
    check("导入标注落盘", any(a.get("class_name") == "circle" for a in (d.get("annotations") or [])))

    s, d = req("/api/export/annotations", {
        "format": "yolo", "output_dir": "exports/test_features",
        "confirmed_only": False, "approved_only": False,
        "include_confidence": True, "token": admin_token,
    })
    check("YOLO 导出接口", s == 200 and d.get("ok") and d.get("count", 0) > 0, d)
    export_zip = ROOT / "workflow" / "exports" / (d.get("id", "") + ".zip")
    export_out = ROOT / "exports" / "test_features"
    try:
        dl = urllib.request.Request(BASE + d["download"],
                                    headers={"Authorization": "Bearer " + admin_token})
        with urllib.request.urlopen(dl, timeout=20) as resp:
            payload = resp.read()
        check("导出包下载", payload[:2] == b"PK", len(payload))
    except Exception as e:
        check("导出包下载", False, e)

    import cv2
    import numpy as np
    writer = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*"MJPG"), 5, (32, 32))
    for _ in range(5):
        writer.write(np.full((32, 32, 3), 80, dtype="uint8"))
    writer.release()
    images_dir = ROOT / "images"
    before_images = set(os.listdir(images_dir))
    with open(video_path, "rb") as f:
        video_b64 = base64.b64encode(f.read()).decode()
    s, d = req("/api/video/import", {
        "videos": [{"name": "test_features_video.avi", "data": video_b64}],
        "mode": "interval", "interval": 1, "max_frames": 3, "token": admin_token,
    })
    check("视频帧导入接口", s == 200 and d.get("written", 0) > 0, d)
    prefix = (d.get("results") or [{}])[0].get("prefix", "")
    new_frames = [p for p in set(os.listdir(images_dir)) - before_images
                  if p.startswith(prefix + "_f")]
    check("视频帧写入项目", len(new_frames) > 0, new_frames)
finally:
    cleanup()

print("=" * 64)
print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项:", ", ".join(FAIL))
    raise SystemExit(1)
print("ALL FEATURE TESTS PASSED")
