"""Build a Windows application directory with PyInstaller."""

import os
from pathlib import Path
import subprocess
import sys


PROJECT_ROOT = Path(__file__).absolute().parents[1]


def main():
    output = Path(sys.argv[1]).absolute() if len(sys.argv) > 1 else PROJECT_ROOT / "dist"
    windows = Path(os.environ["SystemRoot"])
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join(
        str(path) for path in (Path(sys.executable).parent, windows / "System32", windows)
    )
    subprocess.run(
        [sys.executable, "-B", "-I", "-m", "PyInstaller", "--noconfirm",
         "--distpath", str(output), "--workpath", str(PROJECT_ROOT / "build"),
         "packaging/main_onedir.spec"],
        cwd=PROJECT_ROOT, env=env, check=True,
    )
    subprocess.run(
        [sys.executable, "-B", "-I", "packaging/copy_user_guides.py", str(output / "TA_Data_Viewer")],
        cwd=PROJECT_ROOT, env=env, check=True,
    )


if __name__ == "__main__":
    main()
