"""Where SW Listener keeps its files: %APPDATA%\SW Listener (settings, the
schedule cache, the log).  Works the same from source and from the .exe."""

import os
import sys

APP_NAME = "SW Listener"
APP_VERSION = "1.2.1"
APP_AUTHOR = "Brett Williams, WA6SXU"
APP_FEEDBACK = "WA6SXU@ARRL.NET"

DATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
os.makedirs(DATA_DIR, exist_ok=True)

# Folder holding the program (the .exe's folder when frozen by PyInstaller).
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
    BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
else:
    APP_DIR = BUNDLE_DIR = os.path.dirname(os.path.abspath(__file__))
