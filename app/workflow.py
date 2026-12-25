# -*- coding: utf-8 -*-
"""工作流状态机与审计存储（从桌面版 autolabel-dock 移植，Qt-free）。

包含：7 阶段状态机、3 角色权限矩阵、哈希链审计日志 events.jsonl、
每张图的版本快照 versions/<stem>/vNNNN.json 与单调计数器 counter.json。
数据结构与桌面版一致，两边可共用 workflow/ 目录。
"""
import os
import json
import time
import hashlib
import threading
from datetime import datetime
from enum import Enum
import safepath

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOW_DIR = os.path.join(ROOT, "workflow")

_GENESIS_HASH = "0" * 64
_EVENT_LOCK = threading.Lock()
_VERSION_LOCK = threading.Lock()


class WorkflowStage(str, Enum):
    UNLABELED = "unlabeled"
    AI_PENDING = "ai_pending"
    INITIAL_EDITING = "initial_editing"
    INITIAL_SUBMITTED = "initial_submitted"
    REVIEWING = "reviewing"
    APPROVED = "approved"
    REJECTED = "rejected"


class WorkflowRole(str, Enum):
    INITIAL_REVIEWER = "initial_reviewer"   # 初审人员
    REVIEWER = "reviewer"                   # 复核/审核人员
    ADMIN = "admin"                         # 管理员


class WorkflowAction(str, Enum):
    AUTO_LABEL = "auto_label"
    EDIT = "edit"
    HIGH_CONFIRM = "high_confirm"
    INITIAL_SUBMIT = "initial_submit"
    ROLLBACK = "rollback"
    CLAIM_REVIEW = "claim_review"
    APPROVE = "approve"
    REJECT = "reject"
    REOPEN = "reopen"


# (当前阶段, 动作) -> 允许执行的角色集合
_TRANSITIONS = {
    ("unlabeled", "auto_label"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("ai_pending", "edit"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("unlabeled", "initial_submit"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("ai_pending", "initial_submit"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("initial_editing", "edit"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("initial_editing", "high_confirm"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("initial_editing", "initial_submit"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("initial_editing", "rollback"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("initial_submitted", "claim_review"): {WorkflowRole.REVIEWER, WorkflowRole.ADMIN},
    ("initial_submitted", "rollback"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("reviewing", "approve"): {WorkflowRole.REVIEWER, WorkflowRole.ADMIN},
    ("reviewing", "reject"): {WorkflowRole.REVIEWER, WorkflowRole.ADMIN},
    ("reviewing", "rollback"): {WorkflowRole.REVIEWER, WorkflowRole.ADMIN},
    ("rejected", "edit"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("rejected", "initial_submit"): {WorkflowRole.INITIAL_REVIEWER, WorkflowRole.ADMIN},
    ("approved", "reopen"): {WorkflowRole.ADMIN},
}

_TARGET = {
    "auto_label": "ai_pending",
    "edit": "initial_editing",
    "high_confirm": "initial_editing",
    "initial_submit": "initial_submitted",
    "rollback": "initial_editing",
    "claim_review": "reviewing",
    "approve": "approved",
    "reject": "rejected",
    "reopen": "initial_editing",
}

STAGE_LABELS = {
    "unlabeled": "未标注", "ai_pending": "待初审", "initial_editing": "初审中",
    "initial_submitted": "待复核", "reviewing": "复核中", "approved": "已定稿",
    "rejected": "已驳回",
}
ROLE_LABELS = {
    "initial_reviewer": "初审人员", "reviewer": "审核人员", "admin": "管理员",
}
ACTION_LABELS = {
    "auto_label": "自动预标注", "edit": "编辑标注", "high_confirm": "高置信确认",
    "initial_submit": "提交初审", "rollback": "版本回退", "claim_review": "领取复核",
    "approve": "复核通过", "reject": "驳回", "reopen": "重新打开",
}


def can_transition(stage, action, role):
    try:
        allowed = _TRANSITIONS.get((str(stage), str(action)), set())
        return WorkflowRole(str(role)) in allowed
    except ValueError:
        return False


def target_stage(action):
    return _TARGET.get(str(action), "initial_editing")


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def _event_hash(event):
    payload = {k: v for k, v in event.items() if k != "hash"}
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _atomic_write(path, text):
    """Windows 下 os.replace 偶发被杀软/索引占用，短重试后直接写回退。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except OSError as e:
            if getattr(e, "winerror", None) not in (5, 32) or attempt == 4:
                break
            time.sleep(0.05 * (attempt + 1))
    # 回退：目标可写时直接覆盖，避免审计/计数器丢失。
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    try:
        os.remove(tmp)
    except OSError:
        pass


def _atomic_append(path, text):
    with open(path, "a", encoding="utf-8") as f:
        f.write(text)


class WorkflowStore:
    """Append-only hash-chained event log + per-image version snapshots."""

    def __init__(self, project_dir=ROOT):
        self._dir = os.path.join(project_dir, "workflow")

    @property
    def events_path(self):
        return os.path.join(self._dir, "events.jsonl")

    @property
    def counter_path(self):
        return os.path.join(self._dir, "counter.json")

    def versions_dir(self, stem):
        safe = safepath.safe_name(stem, "图像名")
        base = os.path.join(self._dir, "versions")
        return safepath.contained(base, os.path.join(base, safe))

    def _last_hash(self):
        if not os.path.exists(self.events_path):
            return _GENESIS_HASH
        try:
            with open(self.events_path, "r", encoding="utf-8") as f:
                lines = [x for x in f.read().splitlines() if x.strip()]
            if not lines:
                return _GENESIS_HASH
            digest = json.loads(lines[-1]).get("hash")
            return digest if isinstance(digest, str) and len(digest) == 64 else _GENESIS_HASH
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return _GENESIS_HASH

    def append_event(self, actor, role, action, image, from_stage, to_stage,
                     version, detail=None, snapshot_hash=None):
        with _EVENT_LOCK:
            prev = self._last_hash()
            event = {
                "ts": now_iso(), "actor": actor, "role": role, "action": action,
                "image": image, "from_stage": from_stage, "to_stage": to_stage,
                "version": version, "detail": detail or {}, "prev_hash": prev,
            }
            if snapshot_hash is not None:
                event["snapshot_hash"] = snapshot_hash
            event["hash"] = _event_hash(event)
            os.makedirs(self._dir, exist_ok=True)
            _atomic_append(self.events_path, json.dumps(event, ensure_ascii=False) + "\n")
        return dict(event)

    def read_events(self, image=None, limit=None):
        if not os.path.exists(self.events_path):
            return []
        events = []
        try:
            with open(self.events_path, "r", encoding="utf-8") as f:
                lines = f.read().splitlines()
        except (OSError, UnicodeDecodeError):
            return []
        for line in lines:
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict) and (image is None or ev.get("image") == image):
                events.append(ev)
        if limit:
            return events[-limit:]
        return events

    def verify_chain(self):
        events = self.read_events()
        prev = _GENESIS_HASH
        problems = []
        for i, ev in enumerate(events):
            if ev.get("prev_hash") != prev:
                problems.append({"index": i, "reason": "prev_hash 不连续"})
            if _event_hash(ev) != ev.get("hash"):
                problems.append({"index": i, "reason": "hash 校验失败"})
            prev = ev.get("hash", prev)
        return {"count": len(events), "valid": not problems, "problems": problems}

    def _next_version(self, stem):
        with _VERSION_LOCK:
            counters = {}
            if os.path.exists(self.counter_path):
                try:
                    with open(self.counter_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    raw = data.get("counters", data) if isinstance(data, dict) else {}
                    if isinstance(raw, dict):
                        counters = raw
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    pass
            legacy = 0
            vdir = self.versions_dir(stem)
            if os.path.isdir(vdir):
                for fn in os.listdir(vdir):
                    if fn.startswith("v") and fn.endswith(".json") and fn[1:-5].isdigit():
                        legacy = max(legacy, int(fn[1:-5]))
            stored = counters.get(stem, 0)
            current = legacy
            if isinstance(stored, int) and not isinstance(stored, bool):
                current = max(current, stored)
            number = current + 1
            counters[stem] = number
            os.makedirs(self._dir, exist_ok=True)
            _atomic_write(self.counter_path, json.dumps({"counters": counters}, ensure_ascii=False, indent=2))
            return number

    def save_version(self, stem, record):
        number = self._next_version(stem)
        vdir = self.versions_dir(stem)
        os.makedirs(vdir, exist_ok=True)
        path = os.path.join(vdir, "v%04d.json" % number)
        _atomic_write(path, json.dumps(record, ensure_ascii=False, indent=2))
        return path, number

    def list_versions(self, stem):
        vdir = self.versions_dir(stem)
        if not os.path.isdir(vdir):
            return []
        names = [x for x in os.listdir(vdir) if x.startswith("v") and x.endswith(".json")]
        return sorted(names, key=lambda x: int(x[1:-5]) if x[1:-5].isdigit() else -1)

    def load_version(self, stem, name):
        vdir = self.versions_dir(stem)
        path = safepath.safe_join(vdir, safepath.safe_name(name, "版本文件名"))
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None

    def commit_transition(self, stem, record, actor, role, action, image,
                          from_stage, detail=None):
        path, number = self.save_version(stem, record)
        digest = hashlib.sha256(
            json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        event = self.append_event(
            actor, role, action, image, from_stage, target_stage(action), number,
            detail=detail, snapshot_hash=digest,
        )
        return {"version": number, "version_path": path, "event": event}
