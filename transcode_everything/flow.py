"""Rows of buttons and fields that wrap when the window is narrow, and the cards that group them."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QToolButton, QWidget


class Card(QWidget):
    """A background that shows what belongs together. A card inside a card stands out a little more."""

    def __init__(self, heading="", flow=False):
        super().__init__()
        self.setContentsMargins(8, 6, 8, 6)
        self.flow = Flow(self) if flow else None
        if flow and heading:
            label = QLabel(f"<b>{heading}</b>")
            label.setContentsMargins(0, 0, 4, 0)
            self.flow.addWidget(label)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.palette().color(QPalette.ColorRole.WindowText)  # see-through, so it fits light and dark themes
        color.setAlphaF(0.12)
        p.setPen(color)
        color.setAlphaF(0.045)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)


class Flow(QLayout):
    """Places widgets like words in a paragraph."""

    def __init__(self, parent=None, gap=4):
        super().__init__(parent)
        self.items: list = []
        self.gap = gap
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, i):
        return self.items[i] if 0 <= i < len(self.items) else None

    def takeAt(self, i):
        return self.items.pop(i) if 0 <= i < len(self.items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, True)

    def sizeHint(self):
        """Everything on one row."""
        shown = [i.sizeHint().width() for i in self.items if not i.isEmpty()]
        width = sum(shown) + self.gap * max(0, len(shown) - 1)
        return QSize(width, self.heightForWidth(width))

    def minimumSize(self):
        size = QSize()
        for i in self.items:
            size = size.expandedTo(i.minimumSize())
        return size

    @staticmethod
    def _height(item, width):
        return item.heightForWidth(width) if item.hasHeightForWidth() else item.sizeHint().height()

    def _place(self, rect, move):
        rows, row, x = [], [], 0
        for i in self.items:
            if i.isEmpty():  # hidden
                continue
            w = min(i.sizeHint().width(), max(rect.width(), i.minimumSize().width()))
            if row and x + w > rect.width():
                rows.append(row)
                row, x = [], 0
            row.append((i, x, w))
            x += w + self.gap
        if row:
            rows.append(row)
        y = 0
        for row in rows:
            high = max(self._height(i, w) for i, _, w in row)
            for i, x, w in row if move else []:
                h = self._height(i, w)
                i.setGeometry(QRect(QPoint(rect.x() + x, rect.y() + y + (high - h) // 2), QSize(w, h)))
            y += high + self.gap
        return max(0, y - self.gap)


class Chip(QToolButton):
    """One choice, one press. The chosen one is lit."""

    def __init__(self, text, tip, press):
        super().__init__(text=text, checkable=True, toolTip=tip)
        self.setStyleSheet("QToolButton { border: 1px solid palette(mid); border-radius: 3px; padding: 3px 8px;"
                           " background: palette(button); color: palette(button-text); }"
                           "QToolButton:hover, QToolButton:focus { border-color: palette(highlight); }"
                           "QToolButton:checked { background: palette(highlight); color: palette(highlighted-text);"
                           " border-color: palette(highlight); }"
                           "QToolButton:disabled { color: palette(mid); }"
                           "QToolButton:checked:disabled { background: palette(mid); color: palette(button);"
                           " border-color: palette(mid); }")
        self.clicked.connect(lambda: press())


def field(label: str, *widgets) -> QWidget:
    """A label that stays next to what it names."""
    w = QWidget()
    row = QHBoxLayout(w)
    row.setContentsMargins(0, 0, 8, 0)
    row.setSpacing(4)
    if label:
        row.addWidget(QLabel(label))
    for x in widgets:
        row.addWidget(x)
    return w
