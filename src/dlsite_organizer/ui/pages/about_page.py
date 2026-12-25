"""Public About page for the desktop application."""

from __future__ import annotations

import logging

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QThread, QUrl, Slot
from PySide6.QtGui import QDesktopServices, QKeyEvent, QMouseEvent, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer import __version__
from dlsite_organizer.app.branding import load_branding_pixmap
from dlsite_organizer.app.resources import application_resource_path
from dlsite_organizer.services.update_checker import (
    UpdateCheckResult,
    UpdateCheckService,
    UpdateCheckStatus,
)
from dlsite_organizer.ui.theme import ButtonRole, set_button_role
from dlsite_organizer.ui.theme.tokens import Geometry
from dlsite_organizer.ui.widgets.constrained_content import (
    ConstrainedContent,
    ContentAlignment,
)
from dlsite_organizer.ui.widgets.page_header import PageHeader
from dlsite_organizer.ui.workers.update_check_worker import (
    UpdateCheckServiceLike,
    UpdateCheckWorker,
)

logger = logging.getLogger(__name__)


class _ActionFlow(QLayout):
    """Compact action row that wraps using each control's natural size."""

    def __init__(self) -> None:
        super().__init__()
        self._items: list[QLayoutItem] = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(8)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < self.count() else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < self.count() else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), False)

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, True)

    def _arrange(self, rect: QRect, apply: bool) -> int:
        rows: list[list[tuple[QLayoutItem, QSize]]] = [[]]
        row_width = 0
        for item in self._items:
            if item.isEmpty():
                continue
            size = self._natural_size(item)
            next_width = size.width() if not rows[-1] else row_width + self.spacing() + size.width()
            if rows[-1] and next_width > rect.width():
                rows.append([])
                row_width = 0
            if rows[-1]:
                row_width += self.spacing()
            rows[-1].append((item, size))
            row_width += size.width()

        y = rect.y()
        for row in rows:
            arranged = [(item, self._fit_width(item, size, rect.width())) for item, size in row]
            row_height = max((size.height() for _, size in arranged), default=0)
            x = rect.x()
            for item, size in arranged:
                if apply:
                    item.setGeometry(QRect(QPoint(x, y + (row_height - size.height()) // 2), size))
                x += size.width() + self.spacing()
            y += row_height + self.spacing()
        return max(0, y - rect.y() - (self.spacing() if rows else 0))

    @staticmethod
    def _natural_size(item: QLayoutItem) -> QSize:
        size = item.sizeHint().expandedTo(item.minimumSize()).boundedTo(item.maximumSize())
        widget = item.widget()
        if isinstance(widget, QLabel) and widget.wordWrap():
            margins = widget.contentsMargins()
            text_width = widget.fontMetrics().horizontalAdvance(widget.text())
            text_width += margins.left() + margins.right() + 2 * widget.margin()
            size.setWidth(max(size.width(), text_width))
            if item.hasHeightForWidth():
                size.setHeight(max(item.minimumSize().height(), item.heightForWidth(size.width())))
        return size

    @staticmethod
    def _fit_width(item: QLayoutItem, size: QSize, available_width: int) -> QSize:
        widget = item.widget()
        if (
            not isinstance(widget, QLabel)
            or not widget.wordWrap()
            or size.width() <= available_width
        ):
            return size
        width = max(1, available_width)
        height = item.heightForWidth(width) if item.hasHeightForWidth() else size.height()
        return QSize(width, max(height, item.minimumSize().height()))


class _UpdateActionButton(QPushButton):
    """Record whether an update check was activated by mouse or keyboard."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self._activation_source = "other"

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._activation_source = "mouse"
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # This page's action is not a dialog default button. Activate on
            # press and consume the event so Qt cannot also activate it.
            event.accept()
            if (
                not event.isAutoRepeat()
                and self.isEnabled()
                and self.isVisible()
                and self.hasFocus()
            ):
                self._activation_source = "keyboard"
                self.click()
            return
        if event.key() == Qt.Key.Key_Space:
            self._activation_source = "keyboard"
        super().keyPressEvent(event)

    def consume_activation_source(self) -> str:
        source = self._activation_source
        self._activation_source = "other"
        return source


class AboutPage(QWidget):
    """Show product identity, licensing, provenance, and privacy information."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        update_check_service: UpdateCheckServiceLike | None = None,
    ) -> None:
        super().__init__(parent)
        self._update_check_service = (
            update_check_service if update_check_service is not None else UpdateCheckService()
        )
        self._update_thread: QThread | None = None
        self._update_worker: UpdateCheckWorker | None = None
        self._restore_update_button_focus = False
        self._release_url: str | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        layout = self._page_layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = ConstrainedContent(
            880,
            alignment=ContentAlignment.CENTERED_INFORMATIONAL,
        )
        scroll.setAlignment(content.alignment.value | Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        content_layout = self._content_layout = content.content_layout
        self._sections: list[QVBoxLayout] = []
        self._shortcut_columns: list[QFormLayout] = []
        content_layout.setSpacing(12)
        content_layout.addWidget(self._product_header())
        content_layout.addWidget(self._shortcuts())
        content_layout.addWidget(self._data_and_privacy())
        content_layout.addWidget(self._licenses())
        content_layout.addStretch(1)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        compact = self.height() < Geometry.COMPACT_PAGE_HEIGHT
        self._page_layout.setContentsMargins(*(16, 10, 16, 10) if compact else (24, 20, 24, 18))
        short = self.height() < Geometry.SHORT_PAGE_HEIGHT
        self._content_layout.setSpacing(8 if short else 12)
        hero = 6 if short else 15
        self._hero_layout.setContentsMargins(20, hero, 20, hero)
        padding = 7 if short else 12
        for section in self._sections:
            section.setContentsMargins(20, padding, 20, padding)
            section.setSpacing(5 if short else 9)
        for column in self._shortcut_columns:
            column.setVerticalSpacing(3 if short else 6)

    def _product_header(self) -> QFrame:
        hero = QFrame()
        hero.setObjectName("aboutHero")
        header = self._hero_layout = QHBoxLayout(hero)
        header.setContentsMargins(20, 15, 20, 15)
        header.setSpacing(20)
        self.branding_image = QLabel()
        self.branding_image.setObjectName("aboutBrandingImage")
        self.branding_image.setFixedSize(104, 104)
        self.branding_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.branding_image.setAccessibleName("DLsite Organizer 吉祥物，仓鼠收仓")
        self.branding_image.setToolTip("收仓 · DLsite Organizer 吉祥物")
        dpr = self.devicePixelRatioF()
        pixmap = load_branding_pixmap(round(self.branding_image.width() * dpr))
        if pixmap is None:
            self.branding_image.hide()
        else:
            pixmap.setDevicePixelRatio(dpr)
            self.branding_image.setPixmap(pixmap)
        header.addWidget(self.branding_image)

        text = QVBoxLayout()
        text.setSpacing(10)
        self.about_header = PageHeader("DLsite Organizer", "查询作品信息，整理本地文件夹")
        self.about_header.title_label.setWordWrap(True)
        text.addWidget(self.about_header)
        self.update_section = QWidget()
        self.update_section.setObjectName("aboutUpdateSection")
        self.update_section.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        updates = _ActionFlow()
        self.version_value = QLabel(f"v{__version__}")
        self.version_value.setObjectName("aboutVersion")
        self.check_update_button = _UpdateActionButton("检查更新")
        self.check_update_button.setObjectName("checkUpdateButton")
        self.check_update_button.setToolTip("检查 GitHub 上的最新正式版")
        self.check_update_button.clicked.connect(self.start_update_check)
        self.release_page_button = QPushButton("查看发布页面")
        self.release_page_button.setObjectName("releasePageButton")
        self.release_page_button.clicked.connect(self._open_release_page)
        self.release_page_button.setEnabled(False)
        self.release_page_button.hide()

        updates.addWidget(self.version_value)
        for action, role in (
            (self.check_update_button, ButtonRole.SECONDARY),
            (self.release_page_button, ButtonRole.PRIMARY),
        ):
            set_button_role(action, role)
            action.setCursor(Qt.CursorShape.PointingHandCursor)
            updates.addWidget(action)

        self.update_status_label = QLabel()
        self.update_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_status_label.setObjectName("statusLabel")
        self.update_status_label.setWordWrap(True)
        self.update_status_label.hide()
        updates.addWidget(self.update_status_label)
        self.update_section.setLayout(updates)
        text.addWidget(self.update_section)
        header.addLayout(text, 1)
        return hero

    def _section(
        self, title: str, name: str = "aboutSection", *, caption: QLabel | None = None
    ) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName(name)
        layout = QVBoxLayout(card)
        self._sections.append(layout)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(9)
        heading = QLabel(title)
        heading.setObjectName("sectionLabel")
        if caption is None:
            layout.addWidget(heading)
        else:
            title_row = _ActionFlow()
            title_row.setSpacing(14)
            title_row.addWidget(heading)
            title_row.addWidget(caption)
            layout.addLayout(title_row)
        return card, layout

    def _shortcuts(self) -> QFrame:
        card, layout = self._section("常用快捷键")
        row = QHBoxLayout()
        row.setSpacing(18)
        for items in (
            (
                ("Ctrl+1 / 2 / 3", "整理、查询、历史"),
                ("Ctrl+O", "选择目录"),
                ("Ctrl+L", "定位路径或作品编号"),
                ("Ctrl+F", "查找预览项"),
                ("F3", "下一个匹配项"),
            ),
            (
                ("Ctrl+Z", "撤销最近一次重命名"),
                ("F5", "刷新查询或历史"),
                ("F8", "定位下一个问题"),
                ("Ctrl+,", "打开设置"),
                ("Ctrl+S", "保存设置"),
            ),
        ):
            column = QFormLayout()
            self._shortcut_columns.append(column)
            column.setHorizontalSpacing(14)
            column.setVerticalSpacing(6)
            column.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            for keys, description in items:
                key = QLabel(keys)
                key.setObjectName("shortcutKey")
                label = QLabel(description)
                label.setObjectName("shortcutLabel")
                label.setWordWrap(True)
                column.addRow(key, label)
            row.addLayout(column, 1)
        layout.addLayout(row)
        return card

    @staticmethod
    def _info(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("aboutInfo")
        label.setWordWrap(True)
        return label

    def _data_and_privacy(self) -> QFrame:
        card, layout = self._section("数据与网络")
        self.privacy_value = self._info(
            "数据保存在本机，无遥测、分析或远程错误上报。查询作品和下载封面会访问 DLsite。\n"
            "仅在点击「检查更新」时，应用才会通过匿名 HTTPS 请求访问 GitHub Releases。"
        )
        layout.addWidget(self.privacy_value)
        return card

    def _licenses(self) -> QFrame:
        self.copyright_value = self._info("Copyright © 2026 TIMEpings")
        self.copyright_value.setWordWrap(False)
        card, layout = self._section("开源许可", "aboutLicenses", caption=self.copyright_value)
        self.disclaimer_value = self._info("本工具与 DLsite 及株式会社エイシス无官方关联。")
        layout.addWidget(self.disclaimer_value)
        buttons = _ActionFlow()
        buttons.setSpacing(4)

        def link(title: str, name: str, path: str) -> QPushButton:
            button = QPushButton(title)
            button.setObjectName(name)
            set_button_role(button, ButtonRole.QUIET)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda: self._open_resource(path, title))
            buttons.addWidget(button)
            return button

        self.license_button = link("MIT 许可证", "licenseButton", "LICENSE")
        self.third_party_notices_button = link(
            "第三方声明", "thirdPartyNoticesButton", "THIRD_PARTY_NOTICES.md"
        )
        self.third_party_licenses_button = link(
            "第三方许可证目录", "thirdPartyLicensesButton", "licenses"
        )
        layout.addLayout(buttons)
        return card

    @Slot()
    def start_update_check(self) -> None:
        """Start one manual release check unless another is still active."""
        if self._update_thread is not None or self._update_worker is not None:
            return

        activation_source = self.check_update_button.consume_activation_source()
        self._restore_update_button_focus = (
            activation_source == "keyboard" and self.check_update_button.hasFocus()
        )
        if self.check_update_button.hasFocus():
            # Disabling a focused button makes Qt choose the next tab stop. Keep
            # focus with the update section while the action is unavailable.
            self.update_section.setFocus(Qt.FocusReason.MouseFocusReason)

        self._clear_release()
        self.check_update_button.setEnabled(False)
        self._set_update_status("正在检查…", "loading")

        thread: QThread | None = None
        worker: UpdateCheckWorker | None = None
        try:
            thread = QThread()
            thread.setObjectName("about-update-check")
            worker = UpdateCheckWorker(self._update_check_service)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.finished.connect(self._handle_update_result)
            worker.finished.connect(worker.deleteLater)
            thread.finished.connect(thread.deleteLater)
            thread.finished.connect(self._update_finished)
            self._update_thread = thread
            self._update_worker = worker
            thread.start()
        except Exception:
            logger.exception("Failed to start update check")
            if thread is not None:
                thread.quit()
                if thread.isRunning():
                    thread.wait()
                thread.deleteLater()
            self._update_thread = None
            self._update_worker = None
            self.check_update_button.setText("重新检查")
            self.check_update_button.setEnabled(True)
            self._set_update_status("检查失败，请稍后重试", "error")
            self._restore_update_focus_if_needed()

    @Slot(object)
    def _handle_update_result(self, value: object) -> None:
        """Render one worker result, then request the owned thread to stop."""
        if self._update_thread is None:
            return

        try:
            self._render_update_result(value if isinstance(value, UpdateCheckResult) else None)
        finally:
            self._update_thread.quit()

    def _clear_release(self) -> None:
        self._release_url = None
        self.release_page_button.setEnabled(False)
        self.release_page_button.hide()

    def _render_update_result(self, result: UpdateCheckResult | None) -> None:
        """Render only the public state of the service result."""
        self._clear_release()
        if result and result.status is UpdateCheckStatus.UP_TO_DATE:
            self._set_update_status("已是最新版本", "success")
        elif (
            result
            and result.status is UpdateCheckStatus.UPDATE_AVAILABLE
            and result.latest_version
            and result.release_url
            and result.release_url.strip()
        ):
            self._release_url = result.release_url
            self._set_update_status(f"发现新版本 {result.latest_version}", "success")
            self.release_page_button.setEnabled(True)
            self.release_page_button.show()
        else:
            self._set_update_status("检查失败，请稍后重试", "error")

    @Slot()
    def _update_finished(self) -> None:
        """Release both owned objects only after the QThread has stopped."""
        self._update_thread = None
        self._update_worker = None
        self.check_update_button.setText("重新检查")
        self.check_update_button.setEnabled(True)
        self._restore_update_focus_if_needed()

    def _restore_update_focus_if_needed(self) -> None:
        restore_focus = self._restore_update_button_focus
        self._restore_update_button_focus = False
        if (
            restore_focus
            and self.isVisible()
            and QApplication.focusWidget() is self.update_section
            and self.check_update_button.isVisible()
            and self.check_update_button.isEnabled()
            and self.check_update_button.focusPolicy() is not Qt.FocusPolicy.NoFocus
        ):
            self.check_update_button.setFocus(Qt.FocusReason.TabFocusReason)

    @Slot()
    def _open_release_page(self) -> None:
        """Open only the validated release URL after an explicit user click."""
        if not self._release_url or self.release_page_button.isHidden():
            return
        url = QUrl(self._release_url)
        if not url.isValid() or not url.toString():
            return
        QDesktopServices.openUrl(url)

    def is_busy(self) -> bool:
        """Return whether the manual update check still owns live Qt objects."""
        return self._update_thread is not None or self._update_worker is not None

    def _set_update_status(self, text: str, state: str) -> None:
        self.update_status_label.setProperty("state", state)
        self.update_status_label.setText(text)
        self.update_status_label.setVisible(bool(text))
        self.update_status_label.style().unpolish(self.update_status_label)
        self.update_status_label.style().polish(self.update_status_label)

    @Slot()
    def _open_resource(self, relative_path: str, display_name: str) -> None:
        """Open a packaged/source resource through Qt's safe URL boundary."""
        try:
            path = application_resource_path(relative_path)
        except ValueError:
            self._show_resource_error(display_name)
            return
        if not path.exists():
            self._show_resource_error(display_name)
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self._show_resource_error(display_name)

    def _show_resource_error(self, display_name: str) -> None:
        QMessageBox.warning(self, "无法打开资源", f"未找到或无法打开 {display_name}。")
