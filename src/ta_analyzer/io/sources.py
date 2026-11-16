# -*- coding: utf-8 -*-
"""文件来源与资源路径（P3：从 v1 main.py 迁出）。

来源：v1 main.py:1157-1196（相对路径 / sha256 / 来源记录）与 1978-1987
（resource_path，保留源码运行与 PyInstaller sys._MEIPASS 两种布局）。
"""
import hashlib
import os
import sys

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


def file_sha256(path, chunk=1 << 20):
    """SHA-256 of a source CSV, used to detect changed input files."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while True:
                block = handle.read(chunk)
                if not block:
                    break
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def source_file_record(path):
    """Absolute path plus integrity metadata for one source CSV."""
    absolute = os.path.abspath(path)
    try:
        stat = os.stat(absolute)
        size, mtime = int(stat.st_size), float(stat.st_mtime)
    except OSError:
        size, mtime = None, None
    return {"path": absolute, "size": size, "mtime": mtime,
            "sha256": file_sha256(absolute)}



def resource_path(name):
    """Locate a bundled resource in the source tree and in a PyInstaller build."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", name)
