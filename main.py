# -*- coding: utf-8 -*-
"""Run the TA Data Viewer desktop application or command-line interface."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from ta_analyzer.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
