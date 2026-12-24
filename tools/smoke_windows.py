"""Run both startup modes against source or a locally built Windows distribution."""

from __future__ import annotations

import argparse
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from dlsite_organizer import __version__


def check_startup(command: list[str], mode: str) -> None:
    with TemporaryDirectory(prefix="dlsite-smoke-") as directory:
        profile = Path(directory) / "dlsite-organizer"
        if mode == "full":
            profile.mkdir()
            (profile / "config.toml").write_text('startup_mode = "full"\n', encoding="utf-8")

        result = subprocess.run(
            command,
            cwd=directory,
            env={
                **os.environ,
                "LOCALAPPDATA": directory,
                "APPDATA": directory,
                "DLSITE_ORGANIZER_STARTUP_SMOKE": "1",
                "QT_QPA_PLATFORM": "offscreen",
            },
            capture_output=True,
            timeout=45,
        )
        log = profile / "logs" / "dlsite-organizer.log"
        content = log.read_text(encoding="utf-8") if log.is_file() else ""
        expected = (
            f"Starting DLsite Organizer v{__version__} ",
            f"Startup smoke passed: mode={mode} ",
            "DLsite Organizer stopped",
        )
        if result.returncode or not all(marker in content for marker in expected):
            stderr = result.stderr.decode(errors="replace")
            raise RuntimeError(
                f"{mode} startup failed (exit {result.returncode})\n{stderr}\n{content}"
            )

        database = (profile / "metadata.sqlite3").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(database, uri=True)) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchall()
            if integrity != [("ok",)]:
                raise RuntimeError(f"Database integrity check failed: {integrity}")
        print(f"v{__version__} {mode}: startup, navigation, SQLite and shutdown OK")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, help="Directory containing dlsite-organizer.exe")
    options = parser.parse_args()
    command = [sys.executable, "-I", "-m", "dlsite_organizer"]
    if options.dist:
        command = [str((options.dist / "dlsite-organizer.exe").resolve(strict=True))]
    for mode in ("lightweight", "full"):
        check_startup(command, mode)


if __name__ == "__main__":
    main()
