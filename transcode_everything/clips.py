"""The clips of a joined file, in playing order."""
from __future__ import annotations

import threading

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QGroupBox, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
                               QPushButton, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout)

from .join import describe, label
from .timeline import picture

SIZE = QSize(128, 72)


class Below(QStyledItemDelegate):
    """The name under the picture. Qt's own icon mode does that too, but cannot reorder by dragging."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.decorationPosition = QStyleOptionViewItem.Position.Top
        option.decorationAlignment = option.displayAlignment = Qt.AlignmentFlag.AlignCenter


class ClipStrip(QGroupBox):
    changed = Signal(list)  # the clips in their new order
    add = Signal()
    separate = Signal()
    _image = Signal(object, object)

    def __init__(self):
        super().__init__("Clips, in playing order")
        self.icons: dict = {}
        self.clips: list = []
        box = QVBoxLayout(self)
        self.about = QLabel()
        self.about.setWordWrap(True)
        box.addWidget(self.about)
        self.list = QListWidget()
        self.list.setFlow(QListView.Flow.LeftToRight)
        self.list.setWrapping(False)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.setIconSize(SIZE)
        self.list.setSpacing(3)
        self.list.setItemDelegate(Below(self.list))
        self.list.setToolTip("Drag a clip to another place, or use the buttons below")
        self.list.setAccessibleName("Clips in playing order")
        line = self.list.fontMetrics().height()
        self.cell = QSize(SIZE.width() + 12, SIZE.height() + 2 * line + 12)
        self.list.setFixedHeight(self.cell.height() + 28)
        self.list.setStyleSheet("QListWidget::item { padding: 2px; }")
        self.list.model().rowsMoved.connect(lambda *_: QTimer.singleShot(0, self._read))
        self.list.currentRowChanged.connect(lambda _: self._buttons())
        box.addWidget(self.list)
        row = QHBoxLayout()
        self.left, self.right = QPushButton("Move left"), QPushButton("Move right")
        self.left.clicked.connect(lambda: self.move_by(-1))
        self.right.clicked.connect(lambda: self.move_by(1))
        self.drop = QPushButton("Remove clip")
        self.drop.clicked.connect(self.remove)
        more, apart = QPushButton(QIcon.fromTheme("list-add"), "Add clips"), QPushButton("Separate again")
        more.clicked.connect(self.add)
        apart.setToolTip("Turn this back into single files")
        apart.clicked.connect(self.separate)
        for w in (self.left, self.right, self.drop):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(more)
        row.addWidget(apart)
        box.addLayout(row)
        QShortcut(QKeySequence.StandardKey.Delete, self.list, self.remove, context=Qt.ShortcutContext.WidgetShortcut)
        self._image.connect(self._got)

    def show_media(self, media):
        keep = self.current()
        self.clips = list(media.clips)
        self.about.setText(describe(media))
        self.list.clear()
        for i, c in enumerate(self.clips):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, c)
            item.setSizeHint(self.cell)
            item.setToolTip(c.media.path)
            item.setText(f"{i + 1}. {c.media.name}\n{label(c)}")
            item.setIcon(self._icon(c))
            self.list.addItem(item)
        at = next((i for i, c in enumerate(self.clips) if c is keep), 0)
        self.list.setCurrentRow(at)
        self._buttons()

    def _key(self, clip):
        return clip.media.path, round(clip.start, 1)

    def _icon(self, clip) -> QIcon:
        key = self._key(clip)
        if key not in self.icons:
            blank = QPixmap(SIZE)
            blank.fill(QColor(0, 0, 0, 40))
            self.icons[key] = QIcon(blank)
            stream = next((s for s in clip.media.streams if s.type == "video"), None)
            if stream:
                def go():
                    image = picture(clip.media, stream, clip.start + min(1, clip.length / 3), SIZE.height() * 2)
                    try:
                        self._image.emit(key, image)
                    except RuntimeError:  # the window is gone
                        pass
                threading.Thread(target=go, daemon=True).start()
        return self.icons[key]

    def _got(self, key, image: QImage):
        if image.isNull():
            return
        self.icons[key] = QIcon(QPixmap.fromImage(image))
        for i in range(self.list.count()):
            if self._key(self.list.item(i).data(Qt.ItemDataRole.UserRole)) == key:
                self.list.item(i).setIcon(self.icons[key])

    def current(self):
        i = self.list.currentRow()
        return self.clips[i] if 0 <= i < len(self.clips) else None

    def _buttons(self):
        i = self.list.currentRow()
        self.left.setEnabled(i > 0)
        self.right.setEnabled(0 <= i < len(self.clips) - 1)
        self.drop.setEnabled(i >= 0)

    def _read(self):
        order = [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
        if [id(c) for c in order] != [id(c) for c in self.clips]:
            row = self.list.currentRow()
            self.clips = order
            self.list.setCurrentRow(row)
            self.changed.emit(order)

    def move_by(self, way: int):
        i = self.list.currentRow()
        if 0 <= i < len(self.clips) and 0 <= i + way < len(self.clips):
            order = list(self.clips)
            order.insert(i + way, order.pop(i))
            self.clips = order
            self.list.blockSignals(True)
            self.list.setCurrentRow(i + way)
            self.list.blockSignals(False)
            self.changed.emit(order)

    def remove(self):
        i = self.list.currentRow()
        if i >= 0:
            self.changed.emit(self.clips[:i] + self.clips[i + 1:])
