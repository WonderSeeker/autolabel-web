# -*- coding: utf-8 -*-
"""统一的文件名与目录边界校验，防止 HTTP 参数引发路径穿越。

所有来自 URL、请求体或压缩包的名称都先经过 safe_name() 规范化，
所有拼接后的目标路径再经过 contained() 校验realpath 是否落在授权目录内。
"""
import os
import re

_INVALID_CHARS = re.compile(r'[\x00-\x1f<>:"|?*]')


def safe_name(name, field="文件名"):
    """把用户输入规范为单层文件名；拒绝分隔符、.. 与控制字符。"""
    raw = str(name or "")
    raw = raw.replace("\\", "/").strip()
    if not raw or raw in (".", "..") or "/" in raw or "\x00" in raw:
        raise ValueError("非法%s: %s" % (field, name))
    if _INVALID_CHARS.search(raw):
        raise ValueError("非法%s: %s" % (field, name))
    return raw


def contained(base, target):
    """确保 target 的 realpath 位于 base 目录内，否则抛出 ValueError。"""
    base_real = os.path.realpath(base)
    target_real = os.path.realpath(target)
    if target_real != base_real and not target_real.startswith(base_real + os.sep):
        raise ValueError("路径超出允许目录")
    return target_real


def safe_join(base, *parts):
    """安全地拼接相对路径，拒绝绝对路径与任何向上穿越。"""
    clean = []
    for part in parts:
        text = str(part or "").replace("\\", "/")
        if not text or text == ".":
            continue
        if os.path.isabs(text) or re.match(r"^[A-Za-z]:", text) or ".." in text.split("/"):
            raise ValueError("路径超出允许目录")
        clean.append(text)
    return contained(base, os.path.join(base, *clean))
