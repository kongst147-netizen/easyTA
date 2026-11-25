# -*- coding: utf-8 -*-
"""用户偏好 JSON 读写（P1 从 v1 main.py:1919-1977 迁出）。"""
import json
import os

# 用户偏好（当前主题等）存放在一个小 JSON 文件里，程序启动时读取。
PREFS_FILENAME = "TA_Data_Viewer_settings.json"
ICON_FILENAME = "ta_icon.ico"
PREFS_ENV_VAR = "TA_PREFS_FILE"

RECENT_LIMIT = 10
RECENT_FILES_KEY = "recent_files"
RECENT_PROJECTS_KEY = "recent_projects"


def _override_prefs_file():
    """Return explicit TA_PREFS_FILE override path when set, else None."""
    raw = (os.environ.get(PREFS_ENV_VAR) or "").strip()
    return os.path.abspath(raw) if raw else None


def is_prefs_isolated():
    """Return True when offscreen/smoke tests must not touch user %APPDATA%."""
    if _override_prefs_file() is not None:
        return False
    if (os.environ.get("QT_QPA_PLATFORM") or "").strip().lower() == "offscreen":
        return True
    for key, val in os.environ.items():
        if (key.startswith("TA_QT_") and key.endswith("_SMOKE")
                and str(val or "").strip()):
            return True
    return False


def prefs_candidates():
    """Preferred preference locations, in order (roaming profile first)."""
    override = _override_prefs_file()
    if override is not None:
        return [override]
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
    if is_prefs_isolated():
        return {}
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
    if is_prefs_isolated():
        return None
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


def _norm_path_key(path):
    """Normalize a file path for case-insensitive MRU deduplication."""
    return os.path.normcase(os.path.abspath(str(path)))


def get_recent_list(key, limit=RECENT_LIMIT):
    """Return deduplicated recent file/project paths (newest first)."""
    raw = read_prefs().get(key)
    if not isinstance(raw, list):
        return []
    seen = set()
    cleaned = []
    for entry in raw:
        if not isinstance(entry, str) or not entry.strip():
            continue
        abspath = os.path.abspath(entry.strip())
        norm = os.path.normcase(abspath)
        if norm in seen:
            continue
        seen.add(norm)
        cleaned.append(abspath)
        if len(cleaned) >= max(0, int(limit)):
            break
    return cleaned


def add_recent_path(key, path, limit=RECENT_LIMIT):
    """Prepend ``path`` to MRU list ``key``, deduplicated and capped."""
    if not path or not str(path).strip():
        return get_recent_list(key, limit=limit)
    abspath = os.path.abspath(str(path).strip())
    target = os.path.normcase(abspath)
    existing = get_recent_list(key, limit=max(1, int(limit)) * 2)
    updated = [abspath] + [
        item for item in existing if os.path.normcase(item) != target
    ]
    updated = updated[:max(0, int(limit))]
    write_prefs(**{key: updated})
    return updated


def remove_recent_path(key, path):
    """Remove ``path`` from MRU list ``key`` and persist the result."""
    if not path or not str(path).strip():
        return get_recent_list(key)
    target = _norm_path_key(path)
    existing = get_recent_list(key)
    updated = [item for item in existing if os.path.normcase(item) != target]
    if len(updated) != len(existing):
        write_prefs(**{key: updated})
    return updated


def clear_recent_paths():
    """Clear both recent_files and recent_projects lists."""
    write_prefs(**{RECENT_FILES_KEY: [], RECENT_PROJECTS_KEY: []})
