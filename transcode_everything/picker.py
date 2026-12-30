"""A drop-down list with headings, for everything that has no button of its own."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QComboBox, QFrame, QHeaderView, QTreeWidget, QTreeWidgetItem, QVBoxLayout

ROLE = Qt.ItemDataRole.UserRole


@dataclass
class Choice:
    value: str
    text: str  # shown when picked
    short: str = ""  # shown in the list
    group: str = ""  # heading it is listed under
    badge: str = ""  # right-hand column
    normal: bool = True  # common enough for a button of its own


class Picker(QComboBox):
    """Behaves like any combo box; only the opened list is different."""

    def __init__(self, resting="", parent=None):
        super().__init__(parent)
        self.resting = resting  # shown while the choice is already lit on a button
        self.lit: set = set()  # values that have a button
        self.choices: list = []
        self.popup = None
        # Narrow, so it fits after the buttons; the opened list is wider.
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(9)

    def set_choices(self, choices, current=None):
        self.blockSignals(True)
        self.clear()
        self.choices = list(choices)
        for c in self.choices:
            self.addItem(c.text, c.value)
        self.setCurrentIndex(max(self.findData(current), 0))
        self.blockSignals(False)

    def initStyleOption(self, option):
        super().initStyleOption(option)
        if self.currentData() in self.lit:
            option.currentText = self.resting

    def showPopup(self):
        self.popup = pop = QFrame(self, Qt.WindowType.Popup)
        pop.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        pop.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)  # a click on the box closes, not reopens
        pop.setFrameShape(QFrame.Shape.StyledPanel)
        box = QVBoxLayout(pop)
        box.setContentsMargins(4, 4, 4, 4)
        tree = self._list(self.choices, self.currentData())
        box.addWidget(tree)
        rows = tree.topLevelItemCount()
        height = min(560, 14 + rows * max(20, tree.sizeHintForRow(0)))
        pop.resize(max(self.width(), 340), height)
        below = self.mapToGlobal(QPoint(0, self.height()))
        screen = self.screen().availableGeometry()
        x = max(screen.left(), min(below.x(), screen.right() - pop.width()))
        y = below.y() if below.y() + height <= screen.bottom() else max(
            screen.top(), self.mapToGlobal(QPoint(0, 0)).y() - height)
        pop.move(x, y)
        pop.show()
        tree.setFocus()

    def hidePopup(self):
        if self.popup:
            pop, self.popup = self.popup, None
            pop.close()
        super().hidePopup()

    def _list(self, choices, now):
        tree = QTreeWidget()
        tree.setColumnCount(2)
        tree.setHeaderHidden(True)
        tree.setRootIsDecorated(False)
        tree.setFrameShape(QFrame.Shape.NoFrame)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        group = ""
        for c in choices:
            if c.group != group:
                group = c.group
                if group:
                    head = QTreeWidgetItem([group])
                    head.setFlags(Qt.ItemFlag.ItemIsEnabled)  # readable, not selectable
                    font = head.font(0)
                    font.setBold(True)
                    head.setFont(0, font)
                    tree.addTopLevelItem(head)
                    head.setFirstColumnSpanned(True)
            row = QTreeWidgetItem([c.short or c.text, c.badge])
            row.setData(0, ROLE, c.value)
            tree.addTopLevelItem(row)
            if c.value == now:
                tree.setCurrentItem(row)
        tree.itemClicked.connect(self._picked)
        tree.itemActivated.connect(self._picked)
        return tree

    def _picked(self, row, _column=0):
        value = row.data(0, ROLE)
        if value is None or not self.popup:  # a heading, or the second signal of one click
            return
        self.hidePopup()
        self.setCurrentIndex(self.findData(value))
