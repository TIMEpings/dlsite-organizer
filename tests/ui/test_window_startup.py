"""Exercise real Windows handles without displaying windows during the offline suite."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Qt's Windows platform plugin")
def test_hidden_mode_keeps_its_startup_geometry(tmp_path: Path) -> None:
    # Qt selects its platform once per process. The normal offscreen test app
    # never delivers the queued Win32 resize that used to reset hidden windows.
    subprocess.run(
        [sys.executable, "-m", "tests.ui.test_window_startup", str(tmp_path)],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "QT_QPA_PLATFORM": "windows", "LOCALAPPDATA": str(tmp_path),
             "APPDATA": str(tmp_path)},
        check=True,
        timeout=30,
    )


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    from tests.ui.test_mode_undo_sync import _windows

    app = QApplication([])
    db, _, signals, full, light = _windows(Path(sys.argv[1]))
    try:
        # Either window can be the one left hidden when the event loop starts.
        expected = [full.geometry(), light.geometry()]
        app.processEvents()
        for window, initial in zip((full, light), expected, strict=True):
            assert window.geometry() == initial, (window.windowTitle(), initial, window.geometry())
            assert window.windowHandle().geometry() == initial
    finally:
        full.close()
        light.close()
        db.dispose()
