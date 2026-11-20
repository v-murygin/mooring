import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # put panel/ on sys.path

# Set BEFORE any test module imports wm_panel.config, which refuses to import on
# an incomplete environment. A fixture would be too late: pytest imports the test
# modules, and their `from wm_panel import ...` runs at collection.
os.environ.setdefault("WM_CORE_URL", "http://127.0.0.1:1")
os.environ.setdefault("WM_PANEL_TOKEN", "panel-token-for-tests")
os.environ.setdefault("WM_TELEGRAM_TOKEN", "telegram-token-for-tests")

import pytest


@pytest.fixture
def web_dir(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html><body>app</body></html>")
    (tmp_path / "assets" / "a.js").write_text("console.log(1)")
    return tmp_path
