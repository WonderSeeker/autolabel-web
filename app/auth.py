# -*- coding: utf-8 -*-
"""轻量鉴权：PBKDF2 加盐密码 + 内存 token（与桌面版 auth_server 设计一致）。

默认内置三个角色账号用于毕设演示：
  admin / admin123              管理员
  initial / initial123          初审人员
  reviewer / reviewer123        审核人员
"""
import os
import json
import hmac
import hashlib
import secrets
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USERS_PATH = os.path.join(ROOT, "workflow", "users.json")
TOKEN_TTL = 3600
ROLES = ("initial_reviewer", "reviewer", "admin")
_LOCK = threading.RLock()
_TOKENS = {}


def hash_password(password, salt=None):
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return salt.hex(), digest.hex()


def _default_users():
    users = []
    for name, pwd, role in (
        ("admin", "admin123", "admin"),
        ("initial", "initial123", "initial_reviewer"),
        ("reviewer", "reviewer123", "reviewer"),
    ):
        salt, digest = hash_password(pwd)
        users.append({"name": name, "role": role, "salt": salt, "password_hash": digest})
    return users


def load_users():
    os.makedirs(os.path.dirname(USERS_PATH), exist_ok=True)
    if os.path.exists(USERS_PATH):
        try:
            with open(USERS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            users = data.get("users", [])
            if users:
                return users
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
    users = _default_users()
    save_users(users)
    return users


def save_users(users):
    os.makedirs(os.path.dirname(USERS_PATH), exist_ok=True)
    tmp = USERS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"users": users}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, USERS_PATH)


def login(name, password):
    name = (name or "").strip()
    for u in load_users():
        if u.get("name") != name:
            continue
        try:
            salt = bytes.fromhex(u["salt"])
        except (KeyError, TypeError, ValueError):
            return None
        _, digest = hash_password(password, salt)
        if hmac.compare_digest(digest, u.get("password_hash", "")):
            token = secrets.token_hex(24)
            with _LOCK:
                _TOKENS[token] = {
                    "name": name, "role": u["role"],
                    "expires_at": time.time() + TOKEN_TTL,
                }
            return {"token": token, "name": name, "role": u["role"]}
    return None


def verify(token):
    if not token:
        return None
    with _LOCK:
        info = _TOKENS.get(token)
        if not info:
            return None
        if info["expires_at"] <= time.time():
            _TOKENS.pop(token, None)
            return None
        return dict(info)


def logout(token):
    with _LOCK:
        _TOKENS.pop(token, None)


def list_users():
    return [{"name": u["name"], "role": u["role"]} for u in load_users()]


def add_user(name, password, role):
    name = (name or "").strip()
    if not name or not password or role not in ROLES:
        raise ValueError("用户名/密码不能为空且角色必须合法")
    users = load_users()
    if any(u["name"] == name for u in users):
        raise ValueError("用户已存在")
    salt, digest = hash_password(password)
    users.append({"name": name, "role": role, "salt": salt, "password_hash": digest})
    save_users(users)
    return {"name": name, "role": role}


def remove_user(name):
    users = load_users()
    remain = [u for u in users if u["name"] != name]
    if len(remain) == len(users):
        return False
    save_users(remain)
    return True


def change_password(name, old_password, new_password):
    """校验旧密码后更新当前用户密码，并使该用户已有 token 全部失效。"""
    if not new_password:
        raise ValueError("新密码不能为空")
    users = load_users()
    for user in users:
        if user.get("name") != name:
            continue
        try:
            salt = bytes.fromhex(user["salt"])
        except (KeyError, TypeError, ValueError):
            return False
        _, digest = hash_password(old_password, salt)
        if not hmac.compare_digest(digest, user.get("password_hash", "")):
            return False
        new_salt, new_digest = hash_password(new_password)
        user["salt"] = new_salt
        user["password_hash"] = new_digest
        save_users(users)
        with _LOCK:
            for token, info in list(_TOKENS.items()):
                if info.get("name") == name:
                    _TOKENS.pop(token, None)
        return True
    return False


def token_from_header(header):
    if not header:
        return None
    parts = header.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    return None
