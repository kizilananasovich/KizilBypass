# -*- coding: utf-8 -*-
"""Точка входа KizilBypass."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kizilbypass.qtgui import main

if __name__ == "__main__":
    main()
