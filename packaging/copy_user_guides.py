"""Copy the license, guides, and synthetic examples into a Windows build."""

import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).absolute().parents[1]
DISTRIBUTION_FILES = (
    "LICENSE",
    "LICENSES/README.md",
    "LICENSES/Matplotlib-3.9.4.txt",
    "LICENSES/Apache-2.0.txt",
    "docs/user-guide.md",
    "docs/user-guide.en.md",
    "examples/synthetic-ta.csv",
    "examples/background-subtraction.tas",
)


def copy_user_guides(distribution):
    for relative_path in DISTRIBUTION_FILES:
        target = distribution / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PROJECT_ROOT / relative_path, target)


if __name__ == "__main__":
    copy_user_guides(Path(sys.argv[1]))
