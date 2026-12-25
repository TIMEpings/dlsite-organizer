"""Single drop owner for local folders. The compact window also shows the last batch."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.app.branding import load_branding_pixmap
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Artwork
from dlsite_organizer.ui.tooltips import ItemToolTipDelegate


class DirectoryDropZone(QFrame):
    """Both modes recheck the complete drop before emitting a single batch."""

    paths_dropped = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._accepted_drag: QMimeData | None = None
        self.setAcceptDrops(True)
        self.setProperty("dragActive", False)

    def _set_highlight(self, active: bool) -> None:
        if self.property("dragActive") != active:
            self.setProperty("dragActive", active)
            self.update()

    def _accept_drag(self, event: QDragMoveEvent) -> None:
        mime = event.mimeData()
        valid = self.acceptDrops() and bool(local_directory_paths(mime))
        self._accepted_drag = mime if valid else None
        self._set_highlight(valid)
        if valid:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self._accept_drag(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        # Moving the pointer over an accepted drag shouldn't hit every directory
        # on disk again. Never use this shortcut to authorize the actual drop.
        if (self.acceptDrops() and self._accepted_drag is not None
                and self._accepted_drag is event.mimeData()):
            event.acceptProposedAction()
            return
        self._accept_drag(event)

    def cancel_drag(self) -> None:
        self._accepted_drag = None
        self._set_highlight(False)

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self.cancel_drag()
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = local_directory_paths(event.mimeData()) if self.acceptDrops() else ()
        self.cancel_drag()
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self.paths_dropped.emit(paths)


class RecentOperationList(QListWidget):
    """Keep full names for keyboard and pointer users when the visible row is elided."""

    def __init__(self, drop_surface: DirectoryDropZone) -> None:
        super().__init__(drop_surface)
        self._drop_surface = drop_surface
        self.setObjectName("quickOperationList")
        self.setItemDelegate(ItemToolTipDelegate(self))
        self.setAccessibleName("最近操作")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setWordWrap(False)
        self.setUniformItemSizes(True)
        self.setMinimumHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        model = self.model()
        model.rowsInserted.connect(self._sync_rows)
        model.rowsRemoved.connect(self._sync_rows)
        model.modelReset.connect(self._sync_rows)
        self.hide()

    def _sync_rows(self) -> None:
        self.setVisible(self.count() > 0)
        self.updateGeometry()

    def _row_height(self) -> int:
        return max(26, self.fontMetrics().height() + 7)

    def sizeHint(self) -> QSize:
        return QSize(1, min(2, self.count()) * self._row_height() + 2)

    def add_full_text(self, text: str, *, summary: str | None = None) -> QListWidgetItem:
        item = QListWidgetItem()
        # Native Windows 11 reserves a touch-sized row and widens the item past
        # the viewport. A narrow hint lets Qt elide text as the list resizes.
        item.setSizeHint(QSize(1, self._row_height()))
        item.setData(Qt.ItemDataRole.UserRole, text)
        item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
        item.setToolTip(text)
        item.setText(summary if summary is not None else text.replace("\n", "  ·  "))
        self.addItem(item)
        return item

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self._drop_surface.dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        self._drop_surface.dragMoveEvent(event)

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._drop_surface.dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._drop_surface.dropEvent(event)


class UnifiedDropZone(DirectoryDropZone):
    """Keep the immediate effect visible while dragging or inspecting a result."""

    def __init__(self, title: str, description: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("unifiedDropZone")
        self._idle_title = title
        self._idle_description = description
        self.branding_pixmap = load_branding_pixmap(336)
        self._busy = False
        self.surface = QVBoxLayout(self)
        self.surface.setContentsMargins(10, 10, 10, 8)
        self.surface.setSpacing(8)

        self.main_content = QWidget(self)
        self.main_content.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.main_content.setMinimumHeight(68)
        self._instructions = QVBoxLayout(self.main_content)
        self._instructions.setSpacing(7)
        self._instructions.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self._instruction_heading = QLabel(title)
        self._instruction_heading.setObjectName("dropZoneTitle")
        self._instruction_detail = QLabel(description)
        self._instruction_detail.setObjectName("dropZoneDescription")
        self._instruction_detail.setWordWrap(True)
        self._instructions.addWidget(self._instruction_heading)
        self._instructions.addWidget(self._instruction_detail)
        self.surface.addWidget(self.main_content, 1)

        self.status_label = QLabel()
        self.status_label.setObjectName("statusLabel")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.setContentsMargins(4, 0, 4, 0)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_label.hide()
        self.surface.addWidget(self.status_label)
        self.operation_list = RecentOperationList(self)
        self.surface.addWidget(self.operation_list)
        self.configure_drop_descendants()

    def configure_drop_descendants(self) -> None:
        # Qt climbs to the nearest accepting ancestor, including over the list's viewport.
        for child in self.findChildren(QWidget):
            child.setAcceptDrops(False)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        right = min(194, self.width() // 3) if self.branding_pixmap else 22
        self._instructions.setContentsMargins(26, 8, right, 8)

    def set_drop_enabled(self, enabled: bool, *, busy: bool = False) -> None:
        self._busy = busy
        self.setAcceptDrops(enabled)
        self.cancel_drag()

    def _accept_drag(self, event: QDragMoveEvent) -> None:
        super()._accept_drag(event)
        if not event.isAccepted() and self.acceptDrops():
            self._instruction_heading.setText("仅支持本地文件夹")

    def _set_highlight(self, active: bool) -> None:
        super()._set_highlight(active)
        if not self.acceptDrops():
            heading = "正在处理" if self._busy else "重命名已暂停"
            detail = ""
        elif active:
            heading, detail = "松开以立即重命名", "使用当前命名规则"
        else:
            heading, detail = self._idle_title, self._idle_description
        self._instruction_heading.setText(heading)
        self._instruction_detail.setText(detail)
        self._instruction_detail.setVisible(bool(detail))

    def _art_rect(self) -> QRectF:
        rect = QRectF(self.main_content.geometry())
        side = min(150.0, rect.width() * 0.30, rect.height() - 14)
        return QRectF(rect.right() - side - 24, rect.center().y() - side / 2, side, side)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        active = self.property("dragActive") is True
        rect = QRectF(self.main_content.geometry()).adjusted(1, 1, -1, -1)
        panel = QPainterPath()
        panel.addRoundedRect(rect, 15, 15)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        if active:
            gradient.setColorAt(0, QColor(Artwork.PALE_BLUE))
            gradient.setColorAt(1, QColor(LIGHT_COLORS.navigation_background))
        else:
            gradient.setColorAt(0, QColor(LIGHT_COLORS.navigation_background))
            gradient.setColorAt(0.52, QColor(LIGHT_COLORS.background))
            gradient.setColorAt(1, QColor(LIGHT_COLORS.preview))
        painter.fillPath(panel, gradient)
        if self.branding_pixmap is not None:
            painter.save()
            painter.setClipPath(panel)
            art = self._art_rect()
            center = art.center()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 116))
            radius = art.width() * 0.64
            painter.drawEllipse(center, radius, radius)
            painter.setBrush(QColor(255, 255, 255, 78))
            painter.drawEllipse(center, radius * 1.34, radius * 1.34)
            painter.drawPixmap(art, self.branding_pixmap, QRectF(self.branding_pixmap.rect()))
            painter.restore()
        border = QPen(QColor(LIGHT_COLORS.accent if active else Artwork.LIGHT_BLUE),
                      2 if active else 1)
        if not active:
            border.setDashPattern([5, 5])
        painter.setPen(border)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(panel)


def local_directory_paths(mime: QMimeData) -> tuple[Path, ...]:
    if not mime.hasUrls():
        return ()
    urls = mime.urls()
    if not urls or any(not url.isLocalFile() for url in urls):
        return ()
    paths = tuple(Path(url.toLocalFile()) for url in urls)
    if any(not path.is_dir() for path in paths):
        return ()
    return paths
