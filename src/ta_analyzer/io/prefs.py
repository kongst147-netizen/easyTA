# -*- coding: utf-8 -*-
"""用户偏好 JSON 读写（P1 从 v1 main.py:1919-1977 迁出）。"""
import json
import math
import os
import uuid

# 用户偏好（当前主题等）存放在一个小 JSON 文件里，程序启动时读取。
PREFS_FILENAME = "TA_Data_Viewer_settings.json"
ICON_FILENAME = "ta_icon.ico"
PREFS_ENV_VAR = "TA_PREFS_FILE"
PREFS_VERSION = 1

RECENT_LIMIT = 10
BATCH_RECIPES_LIMIT = 20
RECENT_FILES_KEY = "recent_files"
RECENT_PROJECTS_KEY = "recent_projects"
BATCH_RECIPES_KEY = "batch_recipes"

ALLOWED_PREFS_KEYS = frozenset({
    "prefs_version",
    "theme",
    "lang",
    "unit_scale",
    "wl_mode",
    "default_cmap",
    "plot_style",
    "show_legends",
    "onboarding_seen",
    "power_beams",
    "last_open_dir",
    "last_project_dir",
    "last_export_dir",
    "window_geometry",
    RECENT_FILES_KEY,
    RECENT_PROJECTS_KEY,
    BATCH_RECIPES_KEY,
})

_SENSITIVE_KEY_TOKENS = (
    "api_key", "apikey", "token", "secret", "password", "passwd", "credential",
)

_DEFAULT_USER_PREFS = {
    "prefs_version": PREFS_VERSION,
    "theme": "light",
    "lang": "EN",
    "unit_scale": 1000.0,
    "wl_mode": "nm",
    "default_cmap": "RdBu_r",
    "plot_style": "Original Modern",
    "show_legends": True,
    "onboarding_seen": False,
    "last_open_dir": "",
    "last_project_dir": "",
    "last_export_dir": "",
    "window_geometry": None,
}

_PLOT_STYLES = (
    "Original Modern",
    "Nature Classic",
    "Nature Bright",
    "Nature Muted",
)

_VALID_CMAPS = frozenset({
    "RdBu_r", "seismic", "coolwarm", "bwr", "Spectral",
    "viridis", "plasma", "inferno", "magma", "turbo",
    "cividis", "jet", "twilight", "RdYlBu", "rainbow",
})


def is_sensitive_key(key):
    """Return True if a preference key looks like a credential or API secret."""
    lower = str(key or "").strip().lower().replace("-", "_")
    return any(tok in lower for tok in _SENSITIVE_KEY_TOKENS)


def _safe_int_coord(value):
    """Parse a finite non-boolean numeric coordinate into int, else raise ValueError."""
    if isinstance(value, bool):
        raise ValueError("boolean is not a coordinate")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite coordinate")
        return int(value)
    if isinstance(value, str):
        parsed = float(value.strip())
        if not math.isfinite(parsed):
            raise ValueError("non-finite coordinate")
        return int(parsed)
    raise TypeError("unsupported coordinate type")


def sanitize_window_geometry(raw):
    """Validate and normalize stored window geometry dict, or return None."""
    if not isinstance(raw, dict):
        return None
    try:
        x = _safe_int_coord(raw["x"])
        y = _safe_int_coord(raw["y"])
        w = _safe_int_coord(raw["width"])
        h = _safe_int_coord(raw["height"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if w < 320 or h < 240 or w > 16384 or h > 16384:
        return None
    if abs(x) > 32768 or abs(y) > 32768:
        return None
    return {
        "x": x,
        "y": y,
        "width": w,
        "height": h,
        "maximized": bool(raw.get("maximized", False)),
    }


def _sanitize_dir(value):
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if not cleaned:
        return ""
    return os.path.abspath(cleaned) if os.path.isdir(cleaned) else ""


def _sanitize_path_list(raw, limit):
    """Keep only deduplicated non-empty string paths up to ``limit``."""
    if not isinstance(raw, list):
        return []
    seen = set()
    cleaned = []
    cap = max(0, int(limit))
    for entry in raw:
        if not isinstance(entry, str) or not entry.strip():
            continue
        abspath = os.path.abspath(entry.strip())
        norm = os.path.normcase(abspath)
        if norm in seen:
            continue
        seen.add(norm)
        cleaned.append(abspath)
        if len(cleaned) >= cap:
            break
    return cleaned


def _sanitize_unit_scale(raw):
    if isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(val):
        return None
    return val if val in (1.0, 1000.0) else None


def _sanitize_cmap(raw):
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned if cleaned in _VALID_CMAPS else None


def _sanitize_pref_value(key, val):
    """Validate one whitelisted preference field; return (accepted, clean_value)."""
    if key == "power_beams":
        if not isinstance(val, dict):
            return False, None
        allowed = {"profile", "meter", "wavelength_nm", "hz", "pump_um",
                   "probe_um", "transmission", "duty"}
        valid = {}
        for name, config in val.items():
            if (not isinstance(name, str) or not 0 < len(name) <= 60
                    or not isinstance(config, dict) or set(config) != allowed
                    or config["profile"] not in ("uniform", "center", "probe")
                    or config["meter"] not in ("before", "after")):
                continue
            try:
                if all(isinstance(v, str) and len(v) <= 40 and
                       (not v or math.isfinite(float(v)))
                       for k, v in config.items() if k not in ("profile", "meter")):
                    valid[name] = dict(config)
            except (ValueError, OverflowError):
                continue
        return True, valid
    if key == "prefs_version":
        return (True, PREFS_VERSION)
    if key == "theme":
        theme = str(val or "").strip().lower()
        return (True, theme) if theme in ("light", "dark") else (False, None)
    if key == "lang":
        lang = str(val or "").strip().upper()
        return (True, lang) if lang in ("EN", "ZH") else (False, None)
    if key == "unit_scale":
        unit = _sanitize_unit_scale(val)
        return (True, unit) if unit is not None else (False, None)
    if key == "wl_mode":
        wl = str(val or "").strip().lower()
        if wl == "ev":
            return (True, "eV")
        if wl == "nm":
            return (True, "nm")
        return (False, None)
    if key == "default_cmap":
        cmap = _sanitize_cmap(val)
        return (True, cmap) if cmap is not None else (False, None)
    if key == "plot_style":
        return (True, val) if val in _PLOT_STYLES else (False, None)
    if key == "onboarding_seen":
        return (True, val) if isinstance(val, bool) else (False, None)
    if key == "show_legends":
        if isinstance(val, bool) or (isinstance(val, int) and val in (0, 1)):
            return (True, bool(val))
        return (False, None)
    if key in ("last_open_dir", "last_project_dir", "last_export_dir"):
        if not isinstance(val, str):
            return (False, None)
        cleaned = val.strip()
        if not cleaned:
            return (True, "")
        return (True, os.path.abspath(cleaned)) if os.path.isdir(cleaned) else (False, None)
    if key == "window_geometry":
        if val is None:
            return (True, None)
        geom = sanitize_window_geometry(val)
        return (True, geom) if geom is not None else (False, None)
    if key in (RECENT_FILES_KEY, RECENT_PROJECTS_KEY):
        if not isinstance(val, list):
            return (False, None)
        return (True, _sanitize_path_list(val, RECENT_LIMIT))
    if key == BATCH_RECIPES_KEY:
        if not isinstance(val, list):
            return (False, None)
        return (True, _sanitize_path_list(val, BATCH_RECIPES_LIMIT))
    return (False, None)


def sanitize_prefs(raw):
    """Extract only whitelisted user preferences with safe validation & defaults."""
    raw = raw if isinstance(raw, dict) else {}
    prefs = dict(_DEFAULT_USER_PREFS)

    theme = str(raw.get("theme") or "").strip().lower()
    if theme in ("light", "dark"):
        prefs["theme"] = theme

    lang = str(raw.get("lang") or "").strip().upper()
    if lang in ("EN", "ZH"):
        prefs["lang"] = lang

    unit_val = _sanitize_unit_scale(raw.get("unit_scale"))
    if unit_val is not None:
        prefs["unit_scale"] = unit_val

    wl_raw = str(raw.get("wl_mode") or "").strip().lower()
    if wl_raw == "ev":
        prefs["wl_mode"] = "eV"
    elif wl_raw == "nm":
        prefs["wl_mode"] = "nm"

    cmap_val = _sanitize_cmap(raw.get("default_cmap"))
    if cmap_val is not None:
        prefs["default_cmap"] = cmap_val

    style_raw = raw.get("plot_style")
    if style_raw in _PLOT_STYLES:
        prefs["plot_style"] = style_raw

    if "show_legends" in raw:
        raw_leg = raw["show_legends"]
        if isinstance(raw_leg, bool) or (isinstance(raw_leg, int) and raw_leg in (0, 1)):
            prefs["show_legends"] = bool(raw_leg)

    accepted, seen = _sanitize_pref_value("onboarding_seen", raw.get("onboarding_seen"))
    if accepted:
        prefs["onboarding_seen"] = seen

    for dir_key in ("last_open_dir", "last_project_dir", "last_export_dir"):
        prefs[dir_key] = _sanitize_dir(raw.get(dir_key))

    prefs["window_geometry"] = sanitize_window_geometry(raw.get("window_geometry"))
    return prefs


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


def _clean_pref_dict(data):
    """Keep only whitelisted, non-sensitive, type-validated preference entries."""
    if not isinstance(data, dict):
        return {}
    cleaned = {}
    for key, val in data.items():
        if key not in ALLOWED_PREFS_KEYS or is_sensitive_key(key):
            continue
        ok, clean_val = _sanitize_pref_value(key, val)
        if ok:
            cleaned[key] = clean_val
    return cleaned


def read_prefs():
    """Read the preferences file, returning {} when it is missing or broken."""
    if is_prefs_isolated():
        return {}
    for path in prefs_candidates():
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                return _clean_pref_dict(data)
        except Exception:
            continue
    return {}


def load_user_prefs():
    """Return strictly whitelisted & validated startup user preferences."""
    return sanitize_prefs(read_prefs())


def write_prefs(**values):
    """Merge ``values`` into the preferences file atomically; never raise.

    Enforces ``ALLOWED_PREFS_KEYS`` and per-field sanitization, rejecting unknown
    keys, sensitive credentials, and invalid nested values.
    Returns the path that was written, or None when every candidate failed.
    """
    if is_prefs_isolated():
        return None
    data = read_prefs()
    for key, val in values.items():
        if key not in ALLOWED_PREFS_KEYS or is_sensitive_key(key):
            continue
        ok, clean_val = _sanitize_pref_value(key, val)
        if ok:
            data[key] = clean_val
    data["prefs_version"] = PREFS_VERSION
    for path in prefs_candidates():
        tmp_path = None
        try:
            abs_path = os.path.abspath(path)
            folder = os.path.dirname(abs_path)
            if folder and not os.path.isdir(folder):
                os.makedirs(folder, exist_ok=True)
            fd = None
            for _ in range(8):
                candidate = os.path.join(
                    folder,
                    f".ta_prefs_{os.getpid()}_{uuid.uuid4().hex[:12]}.tmp",
                )
                try:
                    fd = os.open(
                        candidate,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                        0o600,
                    )
                    tmp_path = candidate
                    break
                except FileExistsError:
                    continue
            if fd is None:
                continue
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    fd = None
                    json.dump(data, handle, ensure_ascii=False, indent=2)
                    handle.flush()
            finally:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            for attempt in range(5):
                try:
                    os.replace(tmp_path, abs_path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    import time

                    time.sleep(0.02 * (attempt + 1))
            tmp_path = None
            return path
        except Exception:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            continue
    return None


def get_pref_dir(key):
    """Return a valid remembered directory for ``key``, or empty string."""
    if key not in ("last_open_dir", "last_project_dir", "last_export_dir"):
        return ""
    val = load_user_prefs().get(key) or ""
    return val if (val and os.path.isdir(val)) else ""


def remember_pref_dir(key, path):
    """Persist the directory containing ``path`` under ``key``."""
    if key not in ("last_open_dir", "last_project_dir", "last_export_dir"):
        return ""
    if not path or not str(path).strip():
        return ""
    raw = os.path.abspath(str(path).strip())
    folder = raw if os.path.isdir(raw) else os.path.dirname(raw)
    if not folder or not os.path.isdir(folder):
        return ""
    write_prefs(**{key: folder})
    return folder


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
