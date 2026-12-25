# -*- coding: utf-8 -*-
"""路径穿越与上传边界安全回归测试（仅用 Python 标准库）。

运行前确保服务已启动: python app/server.py 8765
可通过环境变量 AL_BASE / AL_ROOT 指定服务地址与工程根目录。
"""
import base64
import io
import os
import json
import zipfile
import urllib.request
import urllib.error

BASE = os.environ.get("AL_BASE", "http://127.0.0.1:8765").rstrip("/")
PASS, FAIL = [], []


def req(path, data=None, token=None, method=None, raw_status=False):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = json.dumps(data or {}).encode() if data is not None else None
    r = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)
    try:
        resp = urllib.request.urlopen(r, timeout=15)
        payload = resp.read()
        return (resp.status, payload) if raw_status else (resp.status, json.loads(payload))
    except urllib.error.HTTPError as e:
        payload = e.read()
        try:
            parsed = json.loads(payload)
        except Exception:
            parsed = {"raw": payload[:80]}
        return (e.code, parsed) if raw_status else (e.code, parsed)


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("[PASS] " if cond else "[FAIL] ") + name + ("  " + str(detail) if detail else ""))


print("=" * 64)
# 正常图片仍可访问
s, body = req("/api/image/sample_01.png", raw_status=True)
check("正常图片资源可访问", s == 200 and body[:4] == b"\x89PNG", s)

# 静态资源与图片路径穿越
for label, path in [
    ("图片路径 ../", "/api/image/../settings.json"),
    ("图片路径 URL 编码", "/api/image/%2e%2e%2fsettings.json"),
    ("静态目录 ../", "/web/../app/server.py"),
    ("静态目录 URL 编码", "/web/%2e%2e/app/server.py"),
    ("项目名穿越", "/api/image/..%2f..%2fsettings.json"),
]:
    s, d = req(path, raw_status=True)
    check("拒绝 %s" % label, s in (400, 404), "HTTP %s" % s)

# 标注读写路径穿越
s, d = req("/api/label?name=../settings.json")
check("拒绝读取越界标注", s == 400, s)
s, d = req("/api/label", {"name": "..\\evil.png", "label": {"annotations": []}})
check("拒绝写入越界标注", s == 400, s)
s, d = req("/api/reset_label", {"name": "../settings.json"})
check("拒绝重置越界标注", s == 400, s)

# 项目创建与图片上传边界
s, d = req("/api/project/create", {"name": "../escape"})
check("拒绝创建穿越项目名", s == 400, s)
s, d = req("/api/project/upload", {"name": "../escape.png", "data": "AQID"})
check("拒绝上传穿越文件名", s == 400, s)
s, d = req("/api/project/switch", {"name": "../demo"})
check("拒绝切换到越界项目", s == 400, s)

# 登录后接口边界
s, d = req("/api/login", {"name": "admin", "password": "admin123"})
token = d.get("token", "")
check("管理员登录", s == 200 and bool(token), s)

s, d = req("/api/workflow/versions?name=../../settings.json", token=token)
check("拒绝越界版本查询", s == 400, s)

s, d = req("/api/export/annotations", {
    "format": "yolo", "output_dir": "../outside_export", "token": token,
})
check("拒绝越界导出目录", s == 400, s)

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as zf:
    zf.writestr("../escape.txt", "bad")
s, d = req("/api/import/annotations", {
    "format": "coco", "filename": "evil.zip",
    "data": base64.b64encode(buf.getvalue()).decode(), "token": token,
})
check("拒绝含穿越路径的压缩包", s == 400, s)

print("=" * 64)
print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项:", ", ".join(FAIL))
    raise SystemExit(1)
print("ALL SECURITY TESTS PASSED")
