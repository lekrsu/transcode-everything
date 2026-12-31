"""The window."""
from __future__ import annotations

import os
import shlex
import shutil
import sys
import tempfile
import threading
import traceback

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QFontDatabase, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSlider, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QSplitter, QStackedWidget, QTabWidget, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import caps as C
from . import plan as P
from .cards import TrackCard, combo, dim, fill
from .clips import ClipStrip
from .desktop import Awake, notify
from .flow import Card, Chip, Flow
from .formats import CONTAINERS, CORE_FORMATS, MAIN_CODECS, NORMAL_FORMATS, codec_name, encoder_label, family
from .join import Clip, JoinError, join, lead
from .packages import advise
from .picker import Choice, Picker
from .probe import detect_crop, exact_time, human_size, human_time, media_files, parse_time, probe
from .runner import Cancelled, Runner
from .timeline import Timeline

GROUPS = [("video", "Video"), ("audio", "Audio"), ("image", "Pictures"), ("subtitle", "Subtitles"), ("other", "Everything else")]


class Worker(QObject):
    """Runs a function in a thread and brings the answer back to the window."""
    done, failed, step = Signal(object), Signal(object), Signal(object)
    alive: set = set()

    def __init__(self, fn, done, failed=None, step=None):
        super().__init__()
        Worker.alive.add(self)
        self.done.connect(done)
        if step:
            self.step.connect(step)
        self.failed.connect(failed or (lambda e: traceback.print_exception(e)))
        for sig in (self.done, self.failed):
            sig.connect(lambda _: Worker.alive.discard(self))

        def go():
            try:
                result = fn(self.step.emit) if step else fn()
            except BaseException as e:  # noqa: BLE001 - shown to the user
                self.failed.emit(e)
            else:
                self.done.emit(result)
        threading.Thread(target=go, daemon=True).start()


class NoWheel(QObject):
    """Scrolling the page must not change a setting under the pointer."""

    def eventFilter(self, w, e):
        if e.type() == QEvent.Type.Wheel and isinstance(w, (QComboBox, QAbstractSpinBox, QAbstractSlider)) \
                and not w.inherits("QScrollBar") and not w.hasFocus():
            e.ignore()
            return True
        return False


class Item:
    """One file in the list."""

    def __init__(self, plan: P.Plan):
        self.plan, self.state, self.text, self.detail, self.result = plan, "ready", "", "", None
        self.row = QListWidgetItem()
        self.widget = QWidget()
        box = QVBoxLayout(self.widget)
        box.setContentsMargins(8, 6, 8, 6)
        box.setSpacing(2)
        self.title, self.status, self.bar = QLabel(plan.media.name), QLabel(), QProgressBar()
        self.title.setToolTip(plan.media.path)
        self.title.setMinimumWidth(20)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(5)
        self.bar.hide()
        for w in (self.title, dim(self.status), self.bar):
            box.addWidget(w)
        self.set("ready")

    def set(self, state, text="", detail=""):
        self.state, self.text, self.detail = state, text, detail
        p = self.plan
        verb = {t.action for t in p.tracks if t.type == "video"} or {t.action for t in p.tracks if t.type == "audio"}
        plan = f"{p.media.format} → {p.container.ext.upper()}" + ("" if "encode" in verb else ", no quality loss")
        self.status.setText({"ready": plan, "working": "Converting…", "done": "Done", "failed": "Failed",
                             "stopped": "Stopped"}[state])
        self.bar.setVisible(state == "working")
        self.row.setSizeHint(self.widget.sizeHint())


class Window(QMainWindow):
    def __init__(self, files=()):
        super().__init__()
        self.setWindowTitle("Transcode Everything")
        room = self.screen().availableSize()
        self.resize(min(1280, room.width()), min(900, room.height() - 40))
        self.setAcceptDrops(True)
        self.caps = None
        self.items: list = []
        self.runner = self.active = None
        self.awake = Awake()
        self.settling = False
        self.queue: list = []
        self.waiting = list(files)
        self.preview_dir = tempfile.TemporaryDirectory(prefix="transcode-preview-")
        self._build()
        cached = C.cached()
        QTimer.singleShot(0, lambda: self.ready(cached) if cached else self.scan())

    # ---- layout --------------------------------------------------------------
    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        top = QHBoxLayout()
        self.add_btn = QPushButton(QIcon.fromTheme("list-add"), "Add files")
        self.add_btn.clicked.connect(self.pick_files)
        self.remove_btn = QPushButton(QIcon.fromTheme("list-remove"), "Remove")
        self.remove_btn.clicked.connect(self.remove_current)
        self.join_btn = QPushButton()
        self.join_btn.setToolTip("Play files one after another as one file.\n"
                                 "Select some with Ctrl or Shift, or join everything in the list.")
        self.join_btn.clicked.connect(self.join)
        self.machine = QPushButton(QIcon.fromTheme("cpu"), "Checking this computer…")
        self.machine.setFlat(True)
        self.machine.setToolTip("What this computer can decode and encode")
        self.machine.clicked.connect(self.show_machine)
        for w in (self.add_btn, self.remove_btn, self.join_btn):
            top.addWidget(w)
        top.addStretch(1)
        top.addWidget(self.machine)
        outer.addLayout(top)

        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)
        wait = QWidget()
        box = QVBoxLayout(wait)
        box.addStretch(1)
        self.scan_text = QLabel("Checking what this computer can do. This happens once.")
        self.scan_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scan_bar = QProgressBar()
        box.addWidget(self.scan_text)
        box.addWidget(self.scan_bar)
        self.scan_help = QLabel()
        self.scan_help.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scan_help.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.scan_help)
        box.addStretch(1)
        self.pages.addWidget(wait)

        drop = QPushButton("Drop files here, or click to choose\n\nVideo, audio, pictures or subtitles")
        drop.setFlat(True)
        f = drop.font()
        f.setPointSizeF(f.pointSizeF() * 1.5)
        drop.setFont(f)
        drop.setSizePolicy(drop.sizePolicy().Policy.Expanding, drop.sizePolicy().Policy.Expanding)
        drop.clicked.connect(self.pick_files)
        self.pages.addWidget(drop)

        split = QSplitter()
        self.list = QListWidget()
        self.list.setMinimumWidth(200)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.currentRowChanged.connect(lambda _: self.show_item())
        self.list.itemSelectionChanged.connect(self.buttons)
        split.addWidget(self.list)
        split.addWidget(self._editor())
        split.setStretchFactor(1, 1)
        split.setSizes([250, 870])
        self.pages.addWidget(split)

        bottom = QHBoxLayout()
        self.total = QProgressBar()
        self.total.setVisible(False)
        self.info = QLabel()
        self.pause_btn = QPushButton("Pause", checkable=True)
        self.pause_btn.toggled.connect(self.pause)
        self.stop_btn = QPushButton(QIcon.fromTheme("media-playback-stop"), "Stop")
        self.stop_btn.setStyleSheet("QPushButton { background: #c0392b; color: white; font-weight: bold;"
                                    " padding: 6px 18px; border-radius: 4px; }"
                                    "QPushButton:hover { background: #e74c3c; }"
                                    "QPushButton:disabled { background: #7f8c8d; }")
        self.stop_btn.setToolTip("Stop now and delete the unfinished file (Esc)")
        QShortcut(QKeySequence("Esc"), self, self.stop)
        self.stop_btn.clicked.connect(self.stop)
        self.start_btn = QPushButton(QIcon.fromTheme("media-playback-start"), "Convert")
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(self.start)
        self.sample_btn = QPushButton("Try a sample")
        self.sample_btn.setToolTip(f"Convert {P.SAMPLE} seconds from the middle and play them, to judge quality and size")
        self.sample_btn.clicked.connect(self.sample)
        bottom.addWidget(self.info, 1)
        bottom.addWidget(self.total, 1)
        for w in (self.pause_btn, self.stop_btn, self.sample_btn, self.start_btn):
            bottom.addWidget(w)
        outer.addLayout(bottom)
        QShortcut(QKeySequence.StandardKey.Open, self, self.pick_files)
        QShortcut(QKeySequence.StandardKey.Delete, self.list, self.remove_current,
                  context=Qt.ShortcutContext.WidgetShortcut)
        self.buttons()

    def _editor(self):
        w = QWidget()
        box = QVBoxLayout(w)
        box.setContentsMargins(8, 0, 0, 0)
        self.title = QLabel()
        f = QFont(self.title.font())
        f.setPointSizeF(f.pointSizeF() * 1.3)
        f.setBold(True)
        self.title.setFont(f)
        self.title.setWordWrap(True)
        self.about = dim(QLabel())
        box.addWidget(self.title)
        tools = QHBoxLayout()
        tools.addWidget(self.about, 1)
        box.addLayout(tools)

        self.outcome = Card()
        ob = QHBoxLayout(self.outcome)
        ob.setContentsMargins(0, 0, 0, 0)
        self.outcome_text = QLabel()
        self.outcome_text.setWordWrap(True)
        self.outcome_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.play_btn, self.folder_btn, self.log_btn = QPushButton("Play"), QPushButton("Show folder"), QPushButton("Details")
        self.play_btn.clicked.connect(lambda: self.open(self.item().result.output))
        self.folder_btn.clicked.connect(lambda: self.open(os.path.dirname(self.item().result.output)))
        self.log_btn.clicked.connect(self.show_log)
        ob.addWidget(self.outcome_text, 1)
        for b in (self.play_btn, self.folder_btn, self.log_btn):
            ob.addWidget(b)
        box.addWidget(self.outcome)
        self.outcome.hide()

        self.form = QWidget()
        inner = QVBoxLayout(self.form)
        inner.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.form, 1)
        self.format = Picker("All formats")
        self.format.setToolTip("Every format this FFmpeg can write. Type to search.")
        self.format.currentIndexChanged.connect(self.format_picked)
        formats = Card("Format", flow=True)
        flow = formats.flow
        self.format_chips: list = []  # (card, kind, {format: button})
        for kind, heading in GROUPS:
            common = [c for c in CONTAINERS if c.kind == kind and c.id in NORMAL_FORMATS]
            if common:
                group = Card(heading, flow=True)
                flow.addWidget(group)
                chips = {c.id: Chip(c.label.split(" ")[0], c.label, lambda i=c.id: self.press_format(i)) for c in common}
                for b in chips.values():
                    group.flow.addWidget(b)
                self.format_chips.append((group, kind, chips))
        flow.addWidget(self.format)
        inner.addWidget(formats)
        goal = QToolButton(text="Quick choices")
        goal.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(goal)
        for key, text in P.GOALS.items():
            menu.addAction(text, lambda k=key: self.goal(k))
        goal.setMenu(menu)
        tools.addWidget(goal)
        self.all_btn = QPushButton("Use for all files")
        self.all_btn.setToolTip("Give every other file these settings")
        self.all_btn.clicked.connect(self.use_for_all)
        tools.addWidget(self.all_btn)
        extra = QPushButton("Add audio or subtitles")
        extra.setToolTip("Tracks from another file that play along with this one, such as another language.\n"
                         "To play files one after another, use Join at the top.")
        extra.clicked.connect(self.add_tracks)
        tools.addWidget(extra)
        self.goal_btn, self.extra_btn = goal, extra
        self.tools = goal, self.all_btn, extra

        self.strip = ClipStrip()
        self.strip.changed.connect(self.rejoin)
        self.strip.add.connect(self.add_clips)
        self.strip.separate.connect(self.separate)
        inner.addWidget(self.strip)
        self.scroll = QScrollArea(widgetResizable=True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner.addWidget(self.scroll, 1)

        self.trim = Card()
        tb = QVBoxLayout(self.trim)
        tb.setContentsMargins(0, 0, 0, 0)
        cut = QHBoxLayout()
        self.t0, self.t1 = QLineEdit(), QLineEdit()
        self.t0.setPlaceholderText("Start")
        self.t1.setPlaceholderText("End")
        self.timeline = Timeline()
        self.timeline.changed.connect(self.trimmed)
        for e in (self.t0, self.t1):
            e.setToolTip("Such as 1:30, 1:02:03.5 or 90. Empty means the whole file.")
            e.setFixedWidth(105)
            e.textEdited.connect(self.times)
        cut.addWidget(self.t0)
        cut.addWidget(self.timeline, 1)
        cut.addWidget(self.t1)
        cut.insertStretch(2)  # keeps the end at the right when there is no timeline
        tb.addLayout(cut)
        low = QHBoxLayout()
        self.no_encode = QCheckBox("Trim without re-encoding")
        self.no_encode.setToolTip("Fast, and keeps the exact quality: every track is copied.\n"
                                  "Video can then only start at a keyframe, often a few seconds apart,\n"
                                  "so the result may start a little before the time you choose.")
        self.no_encode.toggled.connect(self.set_no_encode)
        self.kept = dim(QLabel())
        self.whole = QPushButton("Whole file")
        self.whole.clicked.connect(lambda: self.trimmed(None, None))
        low.addWidget(self.no_encode)
        low.addStretch(1)
        low.addWidget(self.kept)
        low.addWidget(self.whole)
        tb.addLayout(low)
        inner.addWidget(self.trim)

        save = Card()
        out = QHBoxLayout(save)
        out.setContentsMargins(0, 0, 0, 0)
        self.dir_btn = QPushButton(QIcon.fromTheme("folder"), "")
        self.dir_btn.clicked.connect(self.pick_dir)
        self.name = QLineEdit()
        self.name.textEdited.connect(lambda v: self.edit(out_name=v))
        self.ext = QLabel()
        self.ext.setMinimumWidth(48)
        out.addWidget(QLabel("<b>Save in</b>"))
        out.addWidget(self.dir_btn)
        out.addWidget(self.name, 1)
        out.addWidget(self.ext)
        self.adv_btn = QToolButton(text="Advanced", checkable=True)
        self.adv_btn.setToolTip("More codecs and formats, FFmpeg options and the command")
        self.adv_btn.toggled.connect(self.set_advanced)
        out.addWidget(self.adv_btn)
        inner.addWidget(save)
        self.adv = Card()
        self.adv.hide()
        adv = QVBoxLayout(self.adv)
        adv.setContentsMargins(0, 0, 0, 0)
        low = QHBoxLayout()
        self.decode = combo([("auto", "GPU when it can"), ("cpu", "CPU only")])
        self.decode.currentIndexChanged.connect(lambda _: self.edit(decode=self.decode.currentData()))
        self.meta, self.chap = QCheckBox("Keep tags"), QCheckBox("Keep chapters")
        self.meta.setToolTip("Title, date and other tags")
        self.meta.toggled.connect(lambda v: self.edit(metadata=v))
        self.chap.toggled.connect(lambda v: self.edit(chapters=v))
        self.extra = QLineEdit()
        self.extra.setToolTip("Added to the FFmpeg command as written")
        self.extra.textEdited.connect(lambda v: self.edit(extra=v))
        for x in (QLabel("Read video with"), self.decode, self.meta, self.chap, QLabel("FFmpeg options")):
            low.addWidget(x)
        low.addWidget(self.extra, 1)
        adv.addLayout(low)
        self.command = QPlainTextEdit(readOnly=True)
        self.command.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.command.setFixedHeight(self.command.fontMetrics().lineSpacing() * 3 + 14)
        self.command.setToolTip("The FFmpeg command for these settings")
        adv.addWidget(self.command)
        inner.addWidget(self.adv)
        self.warn = QLabel()
        self.warn.setWordWrap(True)
        inner.addWidget(self.warn)
        return w

    # ---- this computer ---------------------------------------------------------
    def scan(self):
        self.caps = None
        self.pages.setCurrentIndex(0)
        self.buttons()

        def step(p):
            self.scan_text.setText(p[0] + ". This happens once.")
            self.scan_bar.setMaximum(p[2])
            self.scan_bar.setValue(p[1])

        def failed(e):
            self.scan_bar.hide()
            self.scan_text.setText(str(e))
            self.machine.setText("Something is missing")
            self.scan_help.setText("\n".join(f"{a.why}\n{a.command}" for a in advise(None)))
        self.scan_bar.show()
        Worker(lambda emit: C.scan(lambda *a: emit(a)), self.ready, failed, step)

    def ready(self, caps):
        self.caps = caps
        hw = sorted({codec_name(e["codec"]).split(" ")[0] for n, e in caps.d["encoders"].items()
                     if e["ok"] and family(n) and e["codec"] in MAIN_CODECS["video"][:4]})
        self.machine.setText(f"{caps.gpu_name()} · {', '.join(hw)}" if hw else "No GPU encoding · CPU only")
        self.pages.setCurrentIndex(2 if self.items else 1)
        files, self.waiting = self.waiting, []
        self.buttons()
        self.show_item()
        if files:
            self.add(files)

    def show_machine(self):
        if self.caps or not shutil.which("ffmpeg"):
            d = MachineDialog(self, self.caps)
            d.exec()
            if d.rescan and not self.runner:
                self.scan()

    # ---- files --------------------------------------------------------------------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])

    def pick_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add files", self.item().plan.out_dir if self.item() else "")
        self.add(files)

    def add(self, paths):
        if not self.caps:
            self.waiting += paths
            return
        found = media_files(paths)
        if not found:
            return

        def load():
            good, bad = [], []
            for p in found:
                try:
                    good.append(probe(p))
                except (ValueError, OSError) as e:
                    bad.append(f"{os.path.basename(p)}: {e}")
            return good, bad

        def loaded(r):
            first = len(self.items)
            for media in r[0]:
                self.place(self.fresh(media), len(self.items))
            if r[0]:
                self.pages.setCurrentIndex(2)
                self.list.setCurrentRow(first)  # selects only this one
            self.buttons()
            if r[1]:
                QMessageBox.warning(self, "Some files were not added", "\n".join(r[1][:12]))
        Worker(load, loaded)

    def fresh(self, media):
        """A new entry. The first suggestion is another common format, so it already does something useful."""
        kinds = {s.type for s in media.streams}
        if media.still:
            cid = "jpg" if media.format == "PNG" else "png"
        elif "video" in kinds:
            cid = "mkv" if media.path.lower().endswith((".mp4", ".m4v")) else "mp4"
        else:
            cid = "mp3" if "audio" in kinds else "srt"
        return Item(P.new_plan(self.caps, media, self.caps.container(cid)))

    def place(self, it, at):
        self.items.insert(at, it)
        self.list.insertItem(at, it.row)
        self.list.setItemWidget(it.row, it.widget)

    def take(self, it):
        i = self.items.index(it)
        self.items.pop(i)
        if it in self.queue:
            self.queue.remove(it)
        self.list.takeItem(i)
        return i

    def chosen(self):
        """The selected files, in the order of the list."""
        return [i for i in self.items if i.row.isSelected()]

    # ---- joining -------------------------------------------------------------------
    def join(self):
        chosen = self.chosen()
        items = chosen if len(chosen) > 1 else list(self.items)
        clips = []
        for i in items:
            p = i.plan
            clips += p.media.clips or [Clip(p.media, p.start or 0, p.end, p)]
        try:
            media = join(clips)
        except JoinError as e:
            QMessageBox.information(self, "These cannot be joined", str(e))
            return
        first = lead(clips)
        ext = "mp4" if first.still else os.path.splitext(first.path)[1].lower().lstrip(".")
        cid = {"m4v": "mp4", "mts": "ts", "m2ts": "ts"}.get(ext, ext)
        if not self.caps.d["mux"].get(cid):
            cid = "mkv" if any(s.type == "video" for s in media.streams) else "m4a"
        it = Item(P.new_plan(self.caps, media, self.caps.container(cid)))
        it.plan.out_dir = items[0].plan.out_dir
        at = min([self.take(i) for i in items])
        self.place(it, at)
        self.list.setCurrentRow(at)
        self.show_item()
        self.buttons()

    def rejoin(self, clips):
        it = self.item()
        if len(clips) < 2:
            return self.separate(clips)
        try:
            media = join(clips)
        except JoinError as e:
            QMessageBox.information(self, "These cannot be joined", str(e))
            self.show_item()
            return
        old = it.plan
        new = P.new_plan(self.caps, media, old.container)
        P.copy_settings(self.caps, old, new)
        new.tracks += [t for t in old.tracks if t.media is not old.media]  # subtitles that were added
        new.out_dir, new.out_name = old.out_dir, old.out_name
        it.plan, it.result = new, None
        it.title.setText(media.name)
        it.set("ready")
        self.show_item()

    def add_clips(self):
        it = self.item()
        paths, _ = QFileDialog.getOpenFileNames(self, "Add clips", os.path.dirname(it.plan.media.clips[-1].media.path))
        if paths:
            def loaded(media):
                if it is self.item():
                    self.rejoin(it.plan.media.clips + [Clip(m) for m in media])
            Worker(lambda: [probe(p) for p in paths], loaded,
                   lambda e: QMessageBox.warning(self, "Cannot read this file", str(e)))

    def separate(self, clips=None):
        it = self.item()
        clips = it.plan.media.clips if clips is None else clips
        at = self.take(it)
        for i, c in enumerate(clips):
            self.place(self.fresh(c.media) if c.media.still and not c.plan else
                       Item(c.plan or P.new_plan(self.caps, c.media, it.plan.container)), at + i)
        self.list.setCurrentRow(at)
        self.show_item()
        self.buttons()

    def remove_current(self):
        gone = [i for i in self.chosen() or [self.item()] if i and i is not self.active]
        if not gone:
            return
        for it in gone:
            self.take(it)
        if not self.items:
            self.pages.setCurrentIndex(1)
        self.show_item()
        self.buttons()

    def item(self):
        i = self.list.currentRow()
        return self.items[i] if 0 <= i < len(self.items) else None

    # ---- editor --------------------------------------------------------------------
    def show_item(self):
        it = self.item()
        if not it or not self.caps:
            return
        p = it.plan
        self.title.setText(p.media.name)
        self.about.setText(p.media.describe())
        groups = []
        for kind, heading in GROUPS:
            if kind == "image" and not any(t.type == "video" for t in p.tracks):
                continue
            group = [Choice(c.id, c.label, group=heading) for c in self.caps.containers() if c.kind == kind]
            if kind == "other":
                group.sort(key=lambda x: x.text.lower())
            groups += group
        self.format.set_choices(groups, p.container.id)
        self.show_formats(p)
        self.all_btn.setVisible(len(self.items) > 1)
        for w in (self.trim, self.goal_btn, self.extra_btn):  # nothing in these for a picture
            w.setVisible(not p.media.still)
        self.strip.setVisible(bool(p.media.clips))
        if p.media.clips:
            self.strip.show_media(p.media)
        self.no_encode.setEnabled(not p.media.mixed)
        self.name.setText(p.out_name)
        self.show_times(p)
        self.timeline.setVisible(bool(p.media.duration) and any(s.type in ("video", "audio") for s in p.media.streams))
        self.timeline.set_media(p.media)
        for w, v in ((self.meta, p.metadata), (self.chap, p.chapters)):
            w.blockSignals(True)
            w.setChecked(v)
            w.blockSignals(False)
        self.extra.setText(p.extra)
        fill(self.decode, [("auto", "GPU when it can"), ("cpu", "CPU only")], p.decode)
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 6, 0)
        for t in p.tracks:
            card = TrackCard(self.caps, p, t, self.adv_btn.isChecked())
            card.changed.connect(self.touched)
            card.want_crop.connect(self.find_crop)
            card.want_twin.connect(self.twin)
            box.addWidget(card)
        box.addStretch(1)
        self.scroll.setWidget(page)
        self.unlock(it is not self.active and it not in self.queue)
        self.refresh()

    def unlock(self, on):
        """Allow changes, or not while the file is busy."""
        for w in (self.form, *self.tools):
            w.setEnabled(on)

    def show_formats(self, p):
        """Show the common formats this file has something for, and light the chosen one."""
        have = {t.type for t in p.tracks}
        kinds = have | ({"image"} if "video" in have else set())
        if p.media.still and not self.adv_btn.isChecked():
            kinds = {"image", p.container.kind}
        works = {c.id for c in self.caps.containers()}
        self.format.lit = set()
        for group, kind, chips in self.format_chips:
            shown = {i for i in chips if i in works and kind in kinds and (
                self.adv_btn.isChecked() or i in CORE_FORMATS or kind == p.container.kind != "video"
                or p.media.still and kind == "image" or i == p.container.id)}
            group.setVisible(bool(shown))
            for i, b in chips.items():
                b.setVisible(i in shown)
                b.setChecked(i == p.container.id)
            self.format.lit |= shown
        self.format.update()

    def set_advanced(self, on):
        self.adv.setVisible(on)
        if self.item():
            self.show_formats(self.item().plan)
            for card in self.scroll.widget().findChildren(TrackCard):
                card.set_advanced(on)

    def press_format(self, cid):
        if cid == self.item().plan.container.id:
            self.show_formats(self.item().plan)  # pressed again: stays lit
        else:
            self.format.setCurrentIndex(self.format.findData(cid))

    def touched(self):
        it = self.item()
        if it and it.state in ("done", "failed", "stopped"):
            it.result = None
        if it and it.plan.no_encode and any(t.action in ("encode", "burn") for t in it.plan.tracks):
            it.plan.no_encode, it.plan.before = False, ()  # a track was set to be converted after all
        if it and it is not self.active:
            it.set("ready")
        self.refresh()

    def edit(self, **kw):
        if self.item():
            for k, v in kw.items():
                setattr(self.item().plan, k, v)
            self.touched()

    def times(self):
        try:
            a, b = parse_time(self.t0.text()), parse_time(self.t1.text())
        except ValueError as e:
            self.warn.setText(str(e))
            return
        self.edit(start=a, end=b)

    def show_times(self, p):
        for w, v in ((self.t0, p.start), (self.t1, p.end)):
            w.setText("" if v is None else exact_time(v))

    def trimmed(self, start, end):
        if self.item():
            self.edit(start=start, end=end)
            self.show_times(self.item().plan)

    def set_no_encode(self, on):
        if self.item():
            P.set_no_encode(self.caps, self.item().plan, on)
            self.touched()
            self.show_item()

    def settle(self, it):
        """Look up where a copied video can really start, without holding up the window."""
        if self.settling or it.plan.settled or it is self.active:
            return
        self.settling = True

        def found(_):
            self.settling = False
            if self.item():
                self.refresh()  # also looks again if the start has moved since
        Worker(lambda: P.settle(it.plan), found, lambda _: setattr(self, "settling", False))

    def refresh(self):
        it = self.item()
        if not it:
            return
        p = it.plan
        self.dir_btn.setText(os.path.basename(p.out_dir) or p.out_dir)
        self.dir_btn.setToolTip(p.out_dir)
        self.ext.setText("." + p.container.ext)
        try:
            warnings = P.check(self.caps, p)
            work = tempfile.mkdtemp(dir=self.preview_dir.name)
            job = P.build(self.caps, p, work)
            text = "\n".join(shlex.join(["file:" + job.output if a == "file:" + job.temp else a for a in cmd])
                             for _, cmd in job.commands)
            for i, m in enumerate(p.files):
                for k, c in enumerate(m.clips):
                    text = text.replace(f"{work}/clip{i}_{k}_", shlex.quote(c.media.path))
                text = text.replace(f"{work}/in{i}", "clips.txt" if m.clips else shlex.quote(m.path))
            text = text.replace(f"{work}/first", shlex.quote(p.media.path)).replace(f"{work}/", "")
            self.command.setPlainText(text)
            self.warn.setText("\n".join(warnings))
        except P.PlanError as e:
            self.command.setPlainText("")
            self.warn.setText(f"<b>{e}</b>")
        self.warn.setVisible(bool(self.warn.text()))
        self.settle(it)
        self.timeline.set_range(p.start, p.end, p.begin)
        self.no_encode.blockSignals(True)
        self.no_encode.setChecked(p.no_encode)
        self.no_encode.blockSignals(False)
        cut = p.start is not None or p.end is not None
        self.whole.setVisible(cut)
        self.kept.setText(f"Keeps {exact_time(p.duration)} of {exact_time(p.media.duration)}"
                          if cut and p.media.duration else "")
        self.show_outcome(it)
        self.buttons()

    def show_outcome(self, it):
        r = it.result
        self.outcome.setVisible(bool(r) or it.state in ("failed", "stopped"))
        self.play_btn.setVisible(bool(r))
        self.folder_btn.setVisible(bool(r))
        self.log_btn.setVisible(bool(it.detail))
        if r:
            old = it.plan.media.size
            change = f", {abs(1 - r.size / old):.0%} {'smaller' if r.size < old else 'larger'}" if old else ""
            text = f"<b>Saved {os.path.basename(r.output)}</b><br>{human_size(old)} → {human_size(r.size)}{change}" \
                   f" · took {human_time(r.seconds)}"
            self.outcome_text.setText("<br>".join([text, *r.warnings]))
        else:
            self.outcome_text.setText(f"<b>{it.text}</b>")

    def format_picked(self):
        it, c = self.item(), self.caps.container(self.format.currentData())
        it.plan.container = c

        def learned(_):
            P.autofit(self.caps, it.plan)
            it.set("ready")
            it.result = None
            self.unlock(True)
            self.show_item()
        if c.id in self.caps.d["mux"]:
            learned(None)
        else:
            self.unlock(False)
            self.warn.setVisible(True)
            self.warn.setText(f"Testing what {c.label} can hold…")
            Worker(lambda: C.learn_container(self.caps, c), learned)

    def goal(self, key):
        P.apply_goal(self.caps, self.item().plan, key)
        self.touched()
        self.show_item()

    def use_for_all(self):
        src = self.item()
        others = [i for i in self.items if i is not src and i.state != "working" and i not in self.queue]
        for it in others:
            P.copy_settings(self.caps, src.plan, it.plan)
            it.plan.out_dir = src.plan.out_dir if src.plan.out_dir != os.path.dirname(src.plan.media.path) \
                else it.plan.out_dir
            it.result = None
            it.set("ready")
        self.info.setText(f"{len(others)} other file{'s' if len(others) != 1 else ''} now use these settings")
        self.buttons()

    def add_tracks(self):
        it = self.item()
        path, _ = QFileDialog.getOpenFileName(self, "Add audio or subtitles", os.path.dirname(it.plan.media.path))
        if not path:
            return

        def loaded(media):
            have = {t.type for t in it.plan.tracks}  # their defaults stay the defaults
            for s in media.streams:
                t = P.Track(media, s, deinterlace=s.interlaced, default=False if s.type in have else None)
                if s.type == "video" and "video" in have:
                    t.action, t.auto, t.note = "drop", False, "Only the sound and subtitles are added"
                it.plan.tracks.append(t)
            P.autofit(self.caps, it.plan)
            self.touched()
            self.show_item()
        Worker(lambda: probe(path), loaded, lambda e: QMessageBox.warning(self, "Cannot read this file", str(e)))

    def twin(self, card):
        p = self.item().plan
        if card.t.duplicate:
            p.tracks = [t for t in p.tracks if t is not card.t]
        else:
            P.add_duplicate(self.caps, p, card.t)
        self.touched()
        QTimer.singleShot(0, self.show_item)  # not while the button that was clicked is still busy

    def find_crop(self, card):
        t = card.t

        def found(crop):
            t.crop, t.auto = crop, False
            self.show_item()
            self.info.setText("Black bars found" if crop else "No black bars found")
        Worker(lambda: detect_crop(t.media, t.stream), found)

    def pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Save in", self.item().plan.out_dir)
        if d:
            self.edit(out_dir=d)

    def open(self, path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def show_log(self):
        d = QDialog(self)
        d.setWindowTitle("Details")
        d.resize(800, 420)
        box = QVBoxLayout(d)
        text = QPlainTextEdit(self.item().detail, readOnly=True)
        text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        box.addWidget(text)
        d.exec()

    # ---- converting ------------------------------------------------------------------
    def buttons(self):
        busy = self.runner is not None
        ready = [i for i in self.items if i.state in ("ready", "stopped", "failed")]
        n = len(ready)
        self.start_btn.setText(f"Convert {n} files" if n > 1 else "Convert")
        self.start_btn.setVisible(not busy)
        self.start_btn.setEnabled(bool(ready) and bool(self.caps))
        it = self.item()
        self.sample_btn.setVisible(not busy and bool(it) and P.can_sample(it.plan))
        self.pause_btn.setVisible(busy)
        self.stop_btn.setVisible(busy)
        self.stop_btn.setEnabled(busy and not self.runner.cancelled)
        self.total.setVisible(busy)
        chosen = len(self.chosen())
        self.join_btn.setText(f"Join {chosen} files" if chosen > 1 else f"Join all {len(self.items)} files")
        self.join_btn.setVisible(len(self.items) > 1)
        self.join_btn.setEnabled(not busy and bool(self.caps))
        self.remove_btn.setEnabled(bool(self.items) and self.item() is not self.active)

    def start(self):
        ready = [i for i in self.items if i.state in ("ready", "stopped", "failed")]
        for it in ready:
            try:
                P.check(self.caps, it.plan)
            except P.PlanError as e:
                self.list.setCurrentRow(self.items.index(it))
                self.info.setText(f"{it.plan.media.name}: {e}")
                return
        self.queue = ready
        self.next()

    def next(self):
        stopped = self.runner is not None and self.runner.cancelled
        self.runner = self.active = None
        if not self.queue:
            done = [i for i in self.items if i.state == "done"]
            failed = [i for i in self.items if i.state == "failed"]
            self.info.setText(" · ".join(x for x in (f"{len(done)} done" if done else "",
                                                     f"{len(failed)} failed" if failed else "") if x))
            self.pause_btn.setChecked(False)
            self.show_item()
            self.buttons()
            self.awake.hold(False)
            QApplication.alert(self)
            if not stopped and not self.isActiveWindow():
                notify("Finished converting", self.info.text())
            return
        it = self.active = self.queue.pop(0)
        it.result = None

        def done(r):
            it.result = r
            it.set("done", detail=r.log)
            it.status.setText(f"Done · {human_size(r.size)}" + (" · check the notes" if r.warnings else ""))
            self.next()

        def failed(e):
            if isinstance(e, Cancelled):
                it.set("stopped", "Stopped. Nothing was saved.")
            else:
                it.set("failed", str(e) or type(e).__name__, getattr(e, "log", "") or
                       "".join(traceback.format_exception(e)))
            self.next()
        self.launch(it, it.plan, done, failed)

    def launch(self, it, plan, done, failed):
        it.set("working")
        runner = self.runner = Runner(self.caps, plan)
        self.awake.hold(True)

        def work(emit):
            runner.report = emit
            return runner.run()

        def step(p):
            if self.active is not it:
                return
            for bar in (it.bar, self.total):
                bar.setMaximum(0 if p.fraction < 0 else 1000)
                bar.setValue(int(p.fraction * 1000))
            bits = [p.step, f"{p.fraction:.0%}" if p.fraction >= 0 else "", f"{p.speed:.3g}× speed" if p.speed else "",
                    f"{human_time(p.eta)} left" if p.eta >= 0 else "",
                    f"about {human_size(p.size / p.fraction)}" if p.fraction > 0.05 and p.size else ""]
            self.info.setText(" · ".join(b for b in bits if b))
        Worker(work, done, failed, step)
        self.show_item()
        self.buttons()

    def sample(self):
        it = self.item()
        try:
            P.check(self.caps, it.plan)
        except P.PlanError as e:
            self.info.setText(str(e))
            return
        folder = os.path.join(self.preview_dir.name, "sample")
        shutil.rmtree(folder, ignore_errors=True)  # only the latest one is kept, until the app closes
        plan = P.sample_plan(it.plan, folder)
        before = it.state, it.text, it.detail

        def over(text):
            self.runner = self.active = None
            self.awake.hold(False)
            self.pause_btn.setChecked(False)
            it.set(*before)
            self.show_item()
            self.buttons()
            self.info.setText(text)

        def done(r):
            whole = r.size / plan.duration * it.plan.duration
            over(" · ".join([f"Sample: {human_size(r.size)}. The whole file would be about {human_size(whole)}", *r.warnings]))
            self.open(r.output)
        self.active = it
        self.launch(it, plan, done, lambda e: over("Sample stopped" if isinstance(e, Cancelled) else f"Sample failed: {e}"))

    def pause(self, on):
        if self.runner:
            self.runner.pause(on)
            self.awake.hold(not on)
        self.pause_btn.setText("Continue" if on else "Pause")

    def stop(self):
        self.queue = []
        if self.runner:
            self.info.setText("Stopping…")
            self.stop_btn.setEnabled(False)
            self.runner.cancel()

    def closeEvent(self, e):
        if self.runner:
            ask = QMessageBox.question(self, "Still converting", "Stop converting and close? The unfinished file is deleted.")
            if ask != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            self.stop()
            if self.runner:
                self.runner.finished.wait(20)
        self.awake.hold(False)
        self.preview_dir.cleanup()
        e.accept()


class MachineDialog(QDialog):
    def __init__(self, parent, caps):
        super().__init__(parent)
        self.rescan = False
        self.setWindowTitle("This computer")
        self.resize(820, 560)
        box = QVBoxLayout(self)
        tabs = QTabWidget()
        box.addWidget(tabs, 1)
        if caps:
            d = caps.d
            box.insertWidget(0, QLabel(f"<b>{caps.gpu_name() or 'No usable GPU'}</b> · {d['cpu']}<br>{d['version'].split(' Copyright')[0]}"))
            tabs.addTab(self._video(caps), "Video")
            tabs.addTab(self._encoders(caps), "Every encoder")
        tabs.addTab(self._packages(caps), "Packages")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        again = buttons.addButton("Test again", QDialogButtonBox.ButtonRole.ActionRole)
        again.setEnabled(not parent.runner)
        again.clicked.connect(lambda: (setattr(self, "rescan", True), self.accept()))
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)

    @staticmethod
    def _tree(heads):
        t = QTreeWidget()
        t.setHeaderLabels(heads)
        t.setRootIsDecorated(False)
        t.setAlternatingRowColors(True)
        t.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        return t

    def _video(self, caps):
        tree = self._tree(["Codec", "GPU reads", "GPU writes", "CPU writes"])
        d = caps.d

        def bits(xs):
            return " and ".join(f"{x}-bit" for x in sorted(set(xs))) if xs else "–"
        codecs = [*dict.fromkeys([*MAIN_CODECS["video"], *C.DECODE_SAMPLES])]
        for c in codecs:
            dec = [int(k.split(":")[1]) for ks in d["decode"].values() for k in ks if k.split(":")[0] == c]
            enc = caps.encoders(c)
            hw = [x for n in enc if family(n) for x in caps.encoder(n).get("depths", [])]
            sw = [encoder_label(n).removeprefix("CPU · ") for n in enc if not family(n)]
            tree.addTopLevelItem(QTreeWidgetItem([codec_name(c), bits(dec), bits(hw), ", ".join(sw) or "–"]))
        return tree

    def _encoders(self, caps):
        tree = self._tree(["Encoder", "Makes", "Runs on", "Result"])
        for n, e in sorted(caps.d["encoders"].items(), key=lambda x: (x[1]["type"] != "video", not family(x[0]), x[0])):
            where = encoder_label(n).split(" · ")
            tree.addTopLevelItem(QTreeWidgetItem([n, codec_name(e["codec"]), where[-1] if family(n) else "CPU",
                                                  "Works" if e["ok"] else f"No: {e.get('why', '')}"]))
        return tree

    def _packages(self, caps):
        w = QWidget()
        box = QVBoxLayout(w)
        found = advise(caps)
        if not [a for a in found if a.level != "optional"]:
            box.addWidget(QLabel("<b>Nothing is missing.</b> Everything below is optional."))
        for a in found:
            text = QLabel(f"<b>{a.title}</b> ({a.level})<br>{a.why}")
            text.setWordWrap(True)
            box.addWidget(text)
            if a.command:
                row = QHBoxLayout()
                line = QLineEdit(a.command, readOnly=True)
                copy = QPushButton("Copy")
                copy.clicked.connect(lambda _, c=a.command: QApplication.clipboard().setText(c))
                row.addWidget(line, 1)
                row.addWidget(copy)
                box.addLayout(row)
        box.addWidget(dim(QLabel("This app never installs anything by itself.")))
        box.addStretch(1)
        return w


def window(files) -> int:
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Transcode Everything")
    app.setDesktopFileName("transcode-everything")
    app.setWindowIcon(QIcon.fromTheme("video-x-generic"))
    wheel = NoWheel(app)
    app.installEventFilter(wheel)
    w = Window([os.path.abspath(f) for f in files])
    w.show()
    return app.exec()
