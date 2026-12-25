# -*- coding: utf-8 -*-
"""角色分权与审核流程端到端测试。

覆盖：三角色登录、越权拒绝、初审→复核→定稿完整链路、审核记录哈希链完整性。
运行: python test_workflow.py
"""
import os
import json
import urllib.request
import urllib.error

BASE = os.environ.get("AL_BASE", "http://127.0.0.1:8765").rstrip("/")
PASS, FAIL = [], []
TEST_IMG = "sample_06.png"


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


print("=" * 64)

# 1. 三角色登录
tokens = {}
for name, pwd, role in [
    ("admin", "admin123", "admin"),
    ("initial", "initial123", "initial_reviewer"),
    ("reviewer", "reviewer123", "reviewer"),
]:
    s, d = req("/api/login", {"name": name, "password": pwd})
    check("登录 %s(%s)" % (name, role), s == 200 and d.get("role") == role, d.get("error", ""))
    tokens[role] = d.get("token", "")

# 2. 错误密码
s, d = req("/api/login", {"name": "admin", "password": "wrong"})
check("错误密码被拒绝", s == 401, d.get("error"))

# 3. 未登录访问队列被拒绝
s, d = req("/api/workflow/queue")
check("未登录访问队列被拒绝", s == 401)

# 4. 普通用户不能列用户（403）
s, d = req("/api/users", token=tokens["initial_reviewer"])
check("初审员无权列用户(403)", s == 403, d.get("error"))

# 5. 管理员可列用户
s, d = req("/api/users", token=tokens["admin"])
check("管理员可列用户", s == 200 and len(d.get("users", [])) >= 3,
      [u["name"] for u in d.get("users", [])])

# 6. 重置测试图标注到初始状态
req("/api/reset_label", {"name": TEST_IMG})

# 7. 越权：审核人员不能在 unlabeled 阶段提交初审
s, d = req("/api/workflow/action", {"name": TEST_IMG, "action": "initial_submit", "token": tokens["reviewer"]})
check("审核员越权提交初审被拒(403)", s == 403, d.get("error"))

# 8. 初审员：自动预标注动作 -> ai_pending
s, d = req("/api/workflow/action", {"name": TEST_IMG, "action": "auto_label", "token": tokens["initial_reviewer"]})
check("初审员自动标注->待初审", s == 200 and d.get("stage") == "ai_pending", d.get("error", d.get("stage")))

# 9. 初审员：提交初审 -> initial_submitted
s, d = req("/api/workflow/action", {"name": TEST_IMG, "action": "initial_submit", "token": tokens["initial_reviewer"]})
check("初审员提交初审", s == 200 and d.get("stage") == "initial_submitted", d.get("error", d.get("stage")))

# 10. 初审员不能在待复核阶段复核通过
s, d = req("/api/workflow/action", {"name": TEST_IMG, "action": "approve", "token": tokens["initial_reviewer"]})
check("初审员越权复核被拒(403)", s == 403, d.get("error"))

# 11. 审核员：领取复核 -> reviewing
s, d = req("/api/workflow/action", {"name": TEST_IMG, "action": "claim_review", "token": tokens["reviewer"]})
check("审核员领取复核", s == 200 and d.get("stage") == "reviewing", d.get("error", d.get("stage")))

# 12. 审核员：复核通过 -> approved
s, d = req("/api/workflow/action", {"name": TEST_IMG, "action": "approve", "token": tokens["reviewer"]})
check("审核员复核通过->定稿", s == 200 and d.get("stage") == "approved", d.get("error", d.get("stage")))

# 13. 已定稿后初审员不能再次编辑
s, d = req("/api/workflow/action", {"name": TEST_IMG, "action": "edit", "token": tokens["initial_reviewer"]})
check("定稿后编辑被拒(403)", s == 403, d.get("error"))

# 14. 管理员可重新打开 -> initial_editing
s, d = req("/api/workflow/action", {"name": TEST_IMG, "action": "reopen", "token": tokens["admin"]})
check("管理员重新打开", s == 200 and d.get("stage") == "initial_editing", d.get("error", d.get("stage")))

# 15. 审核记录哈希链完整
s, d = req("/api/workflow/events", token=tokens["admin"])
chain = d.get("chain", {})
check("审核记录哈希链完整",
      chain.get("valid") is True and chain.get("count", 0) >= 5,
      "共 %d 条, valid=%s" % (chain.get("count"), chain.get("valid")))

# 16. 记录中保留角色与操作人
events = d.get("events", [])
roles_in_log = {e.get("role") for e in events}
check("审核记录含三类角色", {"admin", "initial_reviewer", "reviewer"} <= roles_in_log, roles_in_log)

# 17. 按图片过滤审核记录
s, d = req("/api/workflow/events?name=" + TEST_IMG, token=tokens["admin"])
check("按图片过滤审核记录", len(d.get("events", [])) >= 5, len(d.get("events", [])))

# 18. 版本快照存在
s, d = req("/api/workflow/versions?name=" + TEST_IMG, token=tokens["admin"])
check("版本快照已生成", len(d.get("versions", [])) >= 2, d.get("versions"))

print("=" * 64)
print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项:", ", ".join(FAIL))
    raise SystemExit(1)
print("ALL WORKFLOW TESTS PASSED")
