# -*- coding: utf-8 -*-
"""用户偏好 JSON 读写（P1 从 v1 main.py:1919-1977 迁出）。"""
import json
import os

# 用户偏好（当前主题等）存放在一个小 JSON 文件里，程序启动时读取。
PREFS_FILENAME = "TA_Data_Viewer_settings.json"
ICON_FILENAME = "ta_icon.ico"


def prefs_candidates():
    """Preferred preference locations, in order (roaming profile first)."""
    candidates = []
    base = os.environ.get("APPDATA")
    if base:
        candidates.append(os.path.join(base, "TA_Data_Viewer", PREFS_FILENAME))
    # 受限环境（只读用户目录 / 沙箱）里回退到程序所在目录。
    candidates.append(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), PREFS_FILENAME))
    return candidates


def prefs_path():
    """The preference file in use: the first one that already exists."""
    candidates = prefs_candidates()
    for path in candidates:
        if os.path.exists(path):
            return path
    return candidates[0]


def read_prefs():
    """Read the preferences file, returning {} when it is missing or broken."""
    for path in prefs_candidates():
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


def write_prefs(**values):
    """Merge ``values`` into the preferences file; never raise.

    Returns the path that was written, or None when every candidate failed.
    """
    data = read_prefs()
    data.update(values)
    for path in prefs_candidates():
        try:
            folder = os.path.dirname(path)
            if folder and not os.path.isdir(folder):
                os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
            return path
        except Exception:
            continue
    return None
