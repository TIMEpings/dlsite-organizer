"""Folder-oriented batch picker for the history page."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QStyle,
)

from dlsite_organizer.domain.rename_execution import RenameTransactionSummary, TransactionStatus
from dlsite_organizer.ui.formatting import batch_title, elided_folder_name, local_wall_time
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS
from dlsite_organizer.ui.tooltips import ItemToolTipDelegate


class HistoryBatchList(QListWidget):
    """Identify batches by their original folder, with location and time below."""

    ID_ROLE = Qt.ItemDataRole.UserRole
    STATUS_ROLE = Qt.ItemDataRole.UserRole + 1
    ROOT_ROLE = Qt.ItemDataRole.UserRole + 2
    COUNT_ROLE = Qt.ItemDataRole.UserRole + 3
    TIME_ROLE = Qt.ItemDataRole.UserRole + 4
    NAME_ROLE = Qt.ItemDataRole.UserRole + 5

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("renameTransactionList")
        self.setAccessibleName("重命名批次，最新的在前")
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setSpacing(1)
        self.setItemDelegate(_HistoryMasterDelegate(self))
        self.setStyleSheet("QListWidget { border: 0; background: transparent; }")

    def add_batch(
        self,
        transaction: RenameTransactionSummary,
    ) -> QListWidgetItem:
        local_time = local_wall_time(transaction.created_at)
        status = transaction_status_text(transaction.display_status)
        count = transaction.operation_count
        root = transaction.root.name or str(transaction.root)
        source = transaction.first_source_name
        title = batch_title(source or root, count)
        context = str(transaction.root)
        if source:
            pair = f"{source} → {transaction.first_target_name}"
            context = f"{pair}\n{context}" if count == 1 else f"首项　{pair}\n{context}"
        accessible_text = f"{context}，{local_time}，{count} 项，{status}"
        item = QListWidgetItem(f"{local_time}\n{title}\n{count} 项 · {status}")
        item.setSizeHint(QSize(0, 64))
        item.setData(self.ID_ROLE, transaction.transaction_id)
        item.setData(self.STATUS_ROLE, transaction.display_status)
        item.setData(self.ROOT_ROLE, root)
        item.setData(self.NAME_ROLE, source or root)
        item.setData(self.COUNT_ROLE, count)
        item.setData(self.TIME_ROLE, local_time)
        item.setData(Qt.ItemDataRole.AccessibleTextRole, accessible_text)
        item.setData(Qt.ItemDataRole.ToolTipRole, context)
        self.addItem(item)
        return item

    def find_batch(self, transaction_id: str | None) -> QListWidgetItem | None:
        if transaction_id is None:
            return None
        for index in range(self.count()):
            item = self.item(index)
            if item.data(self.ID_ROLE) == transaction_id:
                return item
        return None


def transaction_status_text(status: TransactionStatus) -> str:
    return {
        TransactionStatus.PENDING: "进行中",
        TransactionStatus.COMPLETED: "已完成",
        TransactionStatus.PARTIAL: "部分完成",
        TransactionStatus.FAILED: "失败",
        TransactionStatus.UNDONE: "已撤销",
        TransactionStatus.UNDO_PARTIAL: "部分撤销",
        TransactionStatus.RECOVERY_REQUIRED: "需要检查",
    }[status]


def _master_status_visual(status: TransactionStatus) -> tuple[str, str]:
    """UI-only shape/color mapping of the existing durable projection."""
    return {
        TransactionStatus.PENDING: ("pending", LIGHT_COLORS.text_secondary),
        TransactionStatus.COMPLETED: ("success", LIGHT_COLORS.success),
        TransactionStatus.PARTIAL: ("partial", LIGHT_COLORS.warning),
        TransactionStatus.FAILED: ("error", LIGHT_COLORS.error),
        TransactionStatus.UNDONE: ("reversed", LIGHT_COLORS.text_secondary),
        TransactionStatus.UNDO_PARTIAL: ("partial", LIGHT_COLORS.warning),
        TransactionStatus.RECOVERY_REQUIRED: ("attention", LIGHT_COLORS.warning),
    }[status]


def _master_status_mark_rect(
    secondary: QRectF,
    metrics: QFontMetricsF,
    label: str,
    left: float = 0,
    size: float = 14,
) -> QRectF:
    """Center the shared mark box on the status label's measured glyph bounds."""
    baseline = secondary.top() + (secondary.height() - metrics.height()) / 2 + metrics.ascent()
    glyph_bounds = metrics.tightBoundingRect(label)
    visual_center = baseline + glyph_bounds.center().y()
    return QRectF(left, visual_center - size / 2, size, size)


def _paint_master_status_mark(painter, rect: QRectF, shape: str, color: str) -> None:
    """Small vector marks using the application's rounded line-icon convention."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(rect.topLeft())
    painter.setPen(
        QPen(
            QColor(color),
            1.5,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if shape == "success":
        painter.drawPolyline(QPolygonF([QPointF(2, 7), QPointF(5.5, 10.5), QPointF(12, 3.5)]))
    elif shape == "reversed":
        arrow = QPainterPath(QPointF(5.5, 1.75))
        arrow.lineTo(2.5, 4.75)
        arrow.lineTo(5.5, 7.75)
        arrow.moveTo(2.5, 4.75)
        arrow.lineTo(8, 4.75)
        arrow.cubicTo(13.5, 4.75, 13.5, 11.5, 8, 11.5)
        arrow.lineTo(5.5, 11.5)
        painter.drawPath(arrow)
    elif shape == "error":
        painter.drawLine(QPointF(3, 3), QPointF(11, 11))
        painter.drawLine(QPointF(11, 3), QPointF(3, 11))
    elif shape == "attention":
        painter.drawPolygon(QPolygonF([QPointF(7, 1.5), QPointF(13, 12), QPointF(1, 12)]))
        painter.drawLine(QPointF(7, 5), QPointF(7, 8))
        painter.drawPoint(QPointF(7, 10))
    else:
        painter.drawEllipse(QRectF(2, 2, 10, 10))
        if shape == "partial":
            painter.setBrush(QColor(color))
            painter.drawPie(QRectF(2, 2, 10, 10), 90 * 16, 180 * 16)
        else:
            painter.drawLine(QPointF(7, 4), QPointF(7, 7))
            painter.drawLine(QPointF(7, 7), QPointF(10, 8))
    painter.restore()


class _HistoryMasterDelegate(ItemToolTipDelegate):
    """Prefer the folder and outcome, with a single line for time and location."""

    def paint(self, painter, option, index) -> None:
        painter.save()
        rect = QRectF(option.rect).adjusted(1, 1, -1, -1)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.setBrush(QColor(LIGHT_COLORS.selection))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.setBrush(QColor(LIGHT_COLORS.sidebar_hover))
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setPen(QPen(QColor(LIGHT_COLORS.focus), 1))
        painter.drawRoundedRect(rect, 7, 7)

        status = TransactionStatus(index.data(HistoryBatchList.STATUS_ROLE))
        label = transaction_status_text(status)
        shape, color = _master_status_visual(status)
        top = rect.adjusted(9, 7, -9, -32)
        font = QFont(option.font)
        metrics = QFontMetricsF(font)
        left = top.right() - metrics.horizontalAdvance(label) - 18
        mark = _master_status_mark_rect(top, metrics, label, left)
        _paint_master_status_mark(painter, mark, shape, color)
        painter.setFont(font)
        painter.setPen(QColor(color))
        baseline = top.center().y() - metrics.height() / 2 + metrics.ascent()
        painter.drawText(QPointF(left + 18, baseline), label)

        left_aligned = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(LIGHT_COLORS.text_primary))
        # Reserve the count even when the first folder has a long title.
        name = index.data(HistoryBatchList.NAME_ROLE)
        suffix = batch_title("", index.data(HistoryBatchList.COUNT_ROLE))
        metrics = QFontMetricsF(font)
        room = left - 6 - top.left() - metrics.horizontalAdvance(suffix)
        name = elided_folder_name(name, metrics, max(0, int(room)))
        painter.drawText(top, left_aligned, name + suffix)

        font.setWeight(QFont.Weight.Normal)
        font.setPointSizeF(9.0)
        painter.setFont(font)
        painter.setPen(QColor(LIGHT_COLORS.text_secondary))
        lower = rect.adjusted(9, 32, -9, -7)
        right_aligned = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        metrics = QFontMetricsF(font)
        time = index.data(HistoryBatchList.TIME_ROLE)
        painter.drawText(lower, left_aligned, time)
        room = lower.width() - metrics.horizontalAdvance(time) - 12
        root = index.data(HistoryBatchList.ROOT_ROLE)
        if room > 0:
            location = metrics.elidedText(root, Qt.TextElideMode.ElideMiddle, room)
            painter.drawText(lower, right_aligned, location)
        painter.restore()
