"""Capture the real Qt windows with fictional data, without opening a user library."""

from __future__ import annotations

import argparse
import os
import tempfile
import time
from contextlib import chdir
from dataclasses import replace
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from dlsite_organizer.__main__ import _create_application
from dlsite_organizer.app.settings import AppSettings, SettingsService
from dlsite_organizer.domain.rename_execution import RenameTransaction
from dlsite_organizer.domain.work import AgeCategory, Work
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.cover import CoverService
from dlsite_organizer.services.lookup import LookupService
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.services.organizer import OrganizerService
from dlsite_organizer.services.quick_rename import QuickRenameService
from dlsite_organizer.services.rename_executor import RenameExecutor
from dlsite_organizer.services.rename_history import RenameHistoryService
from dlsite_organizer.services.undo_service import UndoService
from dlsite_organizer.ui.lightweight_window import LightweightWindow
from dlsite_organizer.ui.main_window import MainPage, MainWindow

COVER = Path(__file__).with_name("demo_cover.svg").resolve()
WORKS = {
    "RJ01234567": ("海辺の図書室", "雨音レコード"),
    "RJ01234568": ("星降る夜のラジオ", "夜間飛行"),
    "RJ01234569": ("海辺の図書室 2", "雨音レコード"),
    "RJ01234570": ("春色ポスト", "ふたば文庫"),
    "RJ01234571": ("雪解けの街", "窓辺の猫"),
    "RJ01234572": ("おやすみ、雨の日", "雲のゆくえ"),
    "RJ01234573": ("旅のスケッチ", "青い栞"),
    "RJ01234574": ("月とミルクティー", "夜間飛行"),
}


class DemoProvider:
    def fetch_work(self, workno: str) -> Work:
        title, maker = WORKS[workno]
        return Work(
            workno=workno, title=title, maker_name=maker, maker_id="RG00001",
            release_date=date(2026, 8, 31), series_name="夜の音だより",
            cvs=["朝霧なぎ", "汐見つき"], tags=["日常", "癒し", "ASMR"],
            language="JPN", age_category=AgeCategory.GENERAL,
            cover_url=COVER.as_uri(),
        )


class DemoCovers(CoverService):
    def fetch_for_work(self, workno: str, url: str) -> bytes:
        content = COVER.read_bytes()
        self.remember_cached_cover(workno, content)
        return content


class DemoHistory(RenameHistoryService):
    """Keep the temporary directory and Windows user name out of screenshots."""

    def get_transaction(self, transaction_id: str) -> RenameTransaction:
        batch = super().get_transaction(transaction_id)
        base = Path.cwd()
        return replace(
            batch,
            root=batch.root.relative_to(base),
            operations=tuple(
                replace(
                    op,
                    source_path=op.source_path.relative_to(base),
                    target_path=op.target_path.relative_to(base),
                )
                for op in batch.operations
            ),
        )


def render(app: QApplication, output: Path, database: Database, width: int, height: int) -> None:
    def capture(name: str, window: QWidget) -> None:
        # Let Qt finish the clear-button fade before recording an input field.
        QTest.qWait(250)
        dest = output / f"{name}.png"
        if not window.grab().save(str(dest)):
            raise OSError(f"Could not save {dest}")
        print(dest)

    library = Path("作品库") / "音声作品"
    library.mkdir(parents=True)
    for code in WORKS:
        (library / code).mkdir()
    (library / "制作笔记").mkdir()
    journal = TransactionJournal(database)
    executor = RenameExecutor(journal)
    undo = UndoService(journal)
    settings = SettingsService(
        AppSettings(database_path=Path("library.sqlite3")), config_path=Path("config.toml")
    )
    lookup = LookupService(DemoProvider(), NamingService())
    organizer = OrganizerService(lookup)
    quick = QuickRenameService(organizer, executor)
    full = MainWindow(
        lookup, DemoCovers(), organizer_service=organizer, rename_executor=executor,
        undo_service=undo, settings_service=settings,
        rename_history_service=DemoHistory(journal),
    )
    light = LightweightWindow(quick, undo, settings)
    for window in (full, light):
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    try:
        light.show()
        capture("lightweight", light)
        light.hide()
        full.resize(width, height)
        full.show()
        capture("welcome", full)
        page = full.organizer_page
        page.set_root_path(library)
        preview = organizer.preview(library)
        page.set_preview(preview)
        page.search.input.setText("海辺")
        capture("organizer", full)
        full.navigate_to(MainPage.LOOKUP)
        query = full.lookup_page
        query.code_input.setText("RJ01234567")
        query.query_button.click()
        deadline = time.monotonic() + 10
        while query.is_busy():
            app.processEvents()
            if time.monotonic() >= deadline:
                raise TimeoutError("Demo lookup did not complete")
            time.sleep(0.005)
        if query.cover_label.pixmap().isNull():
            raise RuntimeError("Demo cover was not rendered")
        capture("lookup", full)
        full.navigate_to(MainPage.SETTINGS)
        full.settings_page.tabs.setCurrentIndex(1)
        capture("naming", full)
        full.navigate_to(MainPage.ABOUT)
        capture("about", full)
        # Exercise both directions on the disposable folders created above.
        batches = (preview.plans[:1], preview.plans[1:2], preview.plans[2:4], preview.plans[4:])
        for index, rows in enumerate(batches):
            result = executor.execute(library, rows, confirmed=True)
            if result.success_count != len(rows):
                raise RuntimeError("Demo rename failed")
            if index == 1 and undo.undo(result.transaction_id, confirmed=True).success_count != 1:
                raise RuntimeError("Demo undo failed")
        full.navigate_to(MainPage.HISTORY)
        deadline = time.monotonic() + 10
        while full.rename_history_page.checking_paths():
            if time.monotonic() >= deadline:
                raise TimeoutError("Demo path check did not complete")
            QTest.qWait(10)
        capture("history", full)
    finally:
        full.close()
        light.close()
        app.processEvents()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/desktop-preview"))
    parser.add_argument("--width", type=int, default=1240)
    parser.add_argument("--height", type=int, default=840)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as directory, chdir(directory):
        os.environ["LOCALAPPDATA"] = directory
        os.environ["APPDATA"] = directory
        app = _create_application(())
        database = Database(Path(directory) / "library.sqlite3")
        try:
            database.initialize()
            render(app, output, database, args.width, args.height)
        finally:
            database.dispose()


if __name__ == "__main__":
    main()
