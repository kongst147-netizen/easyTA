# -*- coding: utf-8 -*-
"""文件来源与资源路径（P3：从 v1 main.py 迁出）。

来源：v1 main.py:1157-1196（相对路径 / sha256 / 来源记录）与 1978-1987
（resource_path，保留源码运行与 PyInstaller sys._MEIPASS 两种布局）。
"""
from collections import OrderedDict
import hashlib
import os
import sys
import threading

_SHA256_CACHE_MAX = 512
_SHA256_CACHE = OrderedDict()
_SHA256_CACHE_LOCK = threading.Lock()


def clear_sha256_cache():
    """Clear the in-memory source file SHA-256 cache."""
    with _SHA256_CACHE_LOCK:
        _SHA256_CACHE.clear()


def _relative_or_absolute(path, base_dir):
    """Relative path where possible; the absolute path across drives/roots.

    os.path.relpath raises ValueError when the two paths live on different
    Windows drives (data on D:, project saved to C:), which used to abort the
    save with a raw traceback.
    """
    try:
        return os.path.relpath(path, base_dir)
    except ValueError:
        return os.path.abspath(path)


def _stat_identity(stat_res):
    """Stable file-instance fingerprint consistent across stat() and fstat()."""
    # On Windows Python 3.12, os.stat().st_ctime_ns reports CreationTime while
    # os.fstat().st_ctime_ns reports ChangeTime; st_birthtime_ns matches both.
    birth_ns = getattr(stat_res, "st_birthtime_ns", None)
    extra_ns = (
        int(birth_ns)
        if sys.platform == "win32" and birth_ns is not None
        else int(stat_res.st_ctime_ns)
    )
    return (
        int(stat_res.st_dev),
        int(stat_res.st_ino),
        int(stat_res.st_size),
        int(stat_res.st_mtime_ns),
        extra_ns,
    )


def _hash_stream(handle, chunk):
    """Compute hex SHA-256 from an open binary file handle."""
    digest = hashlib.sha256()
    while True:
        block = handle.read(chunk)
        if not block:
            break
        digest.update(block)
    return digest.hexdigest()


def _hash_and_stat_path(absolute, chunk=1 << 20, *, use_cache=True):
    """Return (stat_res, sha256_hex) with swap-safe fstat/stat validation."""
    norm_path = os.path.normcase(os.path.abspath(absolute))
    if use_cache and chunk > 0:
        try:
            path_stat = os.stat(absolute)
        except OSError:
            return None, None
        key = (norm_path,) + _stat_identity(path_stat)
        with _SHA256_CACHE_LOCK:
            cached = _SHA256_CACHE.get(key)
            if cached is not None:
                _SHA256_CACHE.move_to_end(key)
                return path_stat, cached

    last_stat = None
    for _attempt in range(2):
        try:
            with open(absolute, "rb") as handle:
                fd_before = os.fstat(handle.fileno())
                value = _hash_stream(handle, chunk)
                fd_after = os.fstat(handle.fileno())
            path_after = os.stat(absolute)
        except OSError:
            try:
                return os.stat(absolute), None
            except OSError:
                return None, None
        last_stat = path_after
        id_before = _stat_identity(fd_before)
        id_after = _stat_identity(fd_after)
        id_path = _stat_identity(path_after)
        if (
            id_before == id_after == id_path
            and int(fd_before.st_ctime_ns) == int(fd_after.st_ctime_ns)
        ):
            if chunk > 0:
                key = (norm_path,) + id_after
                with _SHA256_CACHE_LOCK:
                    _SHA256_CACHE[key] = value
                    _SHA256_CACHE.move_to_end(key)
                    while len(_SHA256_CACHE) > _SHA256_CACHE_MAX:
                        _SHA256_CACHE.popitem(last=False)
            return fd_after, value
    return last_stat, None


def file_sha256(path, chunk=1 << 20, *, use_cache=True):
    """SHA-256 of a source CSV, used to detect changed input files."""
    absolute = os.path.abspath(path)
    if chunk <= 0:
        try:
            with open(absolute, "rb") as handle:
                return _hash_stream(handle, chunk)
        except OSError:
            return None
    _stat_res, sha256 = _hash_and_stat_path(
        absolute, chunk=chunk, use_cache=use_cache)
    return sha256


def source_file_record(path, *, use_cache=True):
    """Absolute path plus integrity metadata for one source CSV."""
    absolute = os.path.abspath(path)
    stat_res, sha256 = _hash_and_stat_path(absolute, use_cache=use_cache)
    if stat_res is None:
        return {"path": absolute, "size": None, "mtime": None, "sha256": None}
    return {"path": absolute, "size": int(stat_res.st_size),
            "mtime": float(stat_res.st_mtime), "sha256": sha256}



def resource_path(name):
    """Locate a bundled resource in the source tree and in a PyInstaller build."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", name)
