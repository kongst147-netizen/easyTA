# -*- coding: utf-8 -*-
"""PyInstaller entry point: import the package entry so relative imports work."""
import sys

from ta_analyzer.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
