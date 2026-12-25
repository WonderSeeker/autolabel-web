# -*- coding: utf-8 -*-
"""毕设新增功能自动化测试脚本（仅用 Python 标准库）。

运行前确保服务已启动: python app/server.py 8765
运行: python test_api.py
"""
import os
import json
import urllib.request

BASE = os.environ.get("AL_BASE", "http://127.0.0.1:8765").rstrip("/")
PASS, FAIL = [], []


def get(path):
    with urllib.request.urlopen(BASE + path) as r:
        return json.load(r)


def post(path, data):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("[PASS] " if cond else "[FAIL] ") + name + ("  " + str(detail) if detail else ""))


print("=" * 60)

# 1. 项目信息
p = get("/api/project")
check("1 项目信息/类别", p.get("classes") == ["circle", "square", "triangle"], p.get("classes"))

# 2. 图像列表
imgs = get("/api/overview")
check("2 图像列表", len(imgs) == 12, "共 %d 张" % len(imgs))

# 3. 统计信息
s = get("/api/stats")
check("3 统计信息", s.get("total_images") == 12 and "backend" in s, s)

# 4. 标注读取（schema 结构）
lab = get("/api/label?name=sample_01.png")
check("4 标注读取/schema", lab.get("schema_version") == 1 and "annotations" in lab,
      "%d 个框" % len(lab.get("annotations", [])))

# 5. 图像静态资源
with urllib.request.urlopen(BASE + "/api/image/sample_01.png") as r:
    head = r.read(8)
check("5 图像资源可访问", head[:4] == b"\x89PNG", head)

TEST_IMG = "sample_02.png"  # 含正方形+三角形，默认阈值下可稳定检出

# 6. 单图自动标注（先在空白图上测试）
post("/api/reset_label", {"name": TEST_IMG})
r1 = post("/api/autolabel", {"name": TEST_IMG, "conf": 0.5, "iou": 0.45})
anns = r1.get("label", {}).get("annotations", [])
check("6 自动标注产出", r1.get("detected", 0) >= 1 and r1.get("added", 0) >= 1,
      "检测 %d / 新增 %d / 引擎 %s" % (r1.get("detected"), r1.get("added"), r1.get("backend")))
check("6b 预标注字段", bool(anns) and anns[0]["confirmed"] is False and anns[0]["source"] == "model",
      anns[0]["source"] if anns else "无标注")

# 7. 人工确认写入并持久化
lab = get("/api/label?name=" + TEST_IMG)
lab["annotations"][0]["confirmed"] = True
lab["annotations"][0]["source"] = "manual"
lab["annotations"][0]["confidence"] = 1.0
post("/api/label", {"name": TEST_IMG, "label": lab})
lab2 = get("/api/label?name=" + TEST_IMG)
check("7 人工确认持久化",
      lab2["annotations"][0]["confirmed"] is True and lab2["annotations"][0]["source"] == "manual")

# 8. 置信度阈值生效（高阈值检测数应减少）
post("/api/reset_label", {"name": TEST_IMG})
r2 = post("/api/autolabel", {"name": TEST_IMG, "conf": 0.95, "iou": 0.45})
check("8 置信度阈值过滤", r2.get("detected", 0) <= r1.get("detected", 0),
      "conf0.5 -> %d, conf0.95 -> %d" % (r1.get("detected"), r2.get("detected")))

# 9. IoU 去重（对同一图重复标注不应重复添加）
again = post("/api/autolabel", {"name": TEST_IMG, "conf": 0.95, "iou": 0.45})
check("9 IoU 去重（重复标注不叠加）", again.get("added") == 0, "二次新增 %d" % again.get("added"))

# 10. 批量自动标注（同时把 TEST_IMG 恢复为待确认演示状态）
r3 = post("/api/autolabel_all", {"conf": 0.5, "iou": 0.45})
check("10 批量自动标注", r3.get("ok") is True and r3.get("added", 0) >= 0,
      "合计新增 %d" % r3.get("added"))
print("=" * 60)
print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项:", ", ".join(FAIL))
    raise SystemExit(1)
print("ALL TESTS PASSED")
