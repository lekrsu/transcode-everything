"""One card per track: what it is now, and what it becomes."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget)

from . import plan as P
from .caps import Caps
from .formats import LOSSLESS_AUDIO, MAIN_CODECS, NORMAL_CODECS, codec_name, encoder_label, family, knobs
from .picker import Choice, Picker
from .probe import CHARSETS

KIND = {"video": "Video", "audio": "Audio", "subtitle": "Subtitles", "cover": "Cover art", "attachment": "Attachment",
        "data": "Data"}
MODES = [("quality", "Constant quality"), ("bitrate", "Bitrate"), ("size", "File size"), ("lossless", "Lossless")]


def combo(items, current=None, tip="") -> QComboBox:
    """items: (value, text), or None for a separator."""
    box = QComboBox()
    box.setMaxVisibleItems(24)
    fill(box, items, current)
    if tip:
        box.setToolTip(tip)
    return box


def fill(box: QComboBox, items, current=None):
    box.blockSignals(True)
    box.clear()
    for it in items:
        box.insertSeparator(box.count()) if it is None else box.addItem(it[1], it[0])
    i = box.findData(current)
    if i < 0 and isinstance(current, str) and current and box.isEditable():
        box.setEditText(current)
    else:
        box.setCurrentIndex(max(i, 0))
    box.blockSignals(False)


def dim(label: QLabel) -> QLabel:
    pal = label.palette()
    color = pal.color(QPalette.ColorRole.WindowText)
    color.setAlphaF(0.65)
    pal.setColor(QPalette.ColorRole.WindowText, color)
    label.setPalette(pal)
    return label


class TrackCard(QFrame):
    changed = Signal()
    want_crop = Signal(object)
    want_twin = Signal(object)  # use this track twice, or stop doing so

    def __init__(self, caps: Caps, plan: P.Plan, track: P.Track):
        super().__init__()
        self.caps, self.plan, self.t = caps, plan, track
        self.setFrameShape(QFrame.Shape.StyledPanel)
        s = track.stream
        grid = QGridLayout(self)
        grid.setColumnStretch(1, 1)
        kind = QLabel(f"<b>{KIND.get(s.type, s.type)}</b>")
        kind.setMinimumWidth(80)
        grid.addWidget(kind, 0, 0)

        name = QVBoxLayout()
        name.setSpacing(0)
        now = QLabel(s.describe())
        now.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        now.setWordWrap(True)
        name.addWidget(now)
        about = [x for x in (s.lang, s.title, "default" if s.default else "", "forced" if s.forced else "",
                             "used again" if track.duplicate else "",
                             f"from {track.media.name}" if track.media is not plan.media else "") if x]
        if about:
            name.addWidget(dim(QLabel(" · ".join(about))))
        grid.addLayout(name, 0, 1)
        grid.addWidget(QLabel("→"), 0, 2)

        self.codec = Picker()
        self.codec.setToolTip("What this track becomes")
        self.codec.set_choices(self._codec_items(), self._codec_value())
        self.codec.setMinimumWidth(230)
        self.codec.currentIndexChanged.connect(self._codec_picked)
        grid.addWidget(self.codec, 0, 3)
        self.gear = QToolButton(text="Options", checkable=True)
        self.gear.toggled.connect(self._toggle)
        grid.addWidget(self.gear, 0, 4)
        keep = self.gear.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.gear.setSizePolicy(keep)
        self.gear.setVisible(s.type in ("video", "audio", "subtitle"))

        self.note = QLabel(track.note)
        self.note.setWordWrap(True)
        grid.addWidget(self.note, 1, 1, 1, 4)
        self.main = QWidget()
        grid.addWidget(self.main, 2, 1, 1, 4)
        self.more = QWidget()
        grid.addWidget(self.more, 3, 1, 1, 4)
        self.more.hide()
        self._rebuild()

    # ---- codec list ------------------------------------------------------
    def _codec_items(self):
        s, c = self.t.stream, self.plan.container
        items = []
        if self.caps.fits(s.codec, c) and c.kind != "image" or s.type in ("attachment", "cover") and self.t.action == "copy":
            items.append(Choice("copy", "Keep as it is"))
        elif s.type == "data" and c.id in ("mov", "mp4"):
            items.append(Choice("copy", "Keep as it is"))
        if s.type == "subtitle" and c.kind in ("video", "image", "other"):
            items.append(Choice("burn", "Burn into the picture"))
        items.append(Choice("drop", "Leave out"))
        if s.type in MAIN_CODECS and not s.bitmap:
            main = MAIN_CODECS[s.type]
            able = sorted((x for x in self.caps.codecs(s.type) if self.caps.fits(x, c)),
                          key=lambda x: (main.index(x) if x in main else 99, codec_name(x).lower()))
            gpu = [x for x in able if any(family(e) for e in self.caps.encoders(x))]
            for x in gpu + [x for x in able if x not in gpu]:
                # Only video can use the GPU, so only video needs to say so.
                group = "Convert to" if s.type != "video" else "GPU: fast" if x in gpu else "CPU only: slower"
                items.append(Choice("=" + x, "Convert to " + codec_name(x), codec_name(x), group,
                                    "" if s.type != "video" else "GPU" if x in gpu else "CPU", x in NORMAL_CODECS))
        return items

    def _codec_value(self):
        return "=" + self.t.codec if self.t.action == "encode" else self.t.action

    def _codec_picked(self):
        v = self.codec.currentData()
        self.t.auto, self.t.note = False, ""
        if v.startswith("="):
            P.set_codec(self.caps, self.t, v[1:])
        else:
            self.t.action = v
        self._rebuild()
        self.changed.emit()

    def _toggle(self, on):
        self.more.setVisible(on)

    # ---- controls ----------------------------------------------------------
    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self.t, k, v)
        self.t.auto = False
        self.changed.emit()

    def _rebuild(self):
        self.note.setText(self.t.note)
        self.note.setVisible(bool(self.t.note))
        for w in (self.main, self.more):
            if w.layout():
                QWidget().setLayout(w.layout())  # hands the old layout and its widgets to a throwaway parent
        encode = self.t.action == "encode"
        self.main.setVisible(encode and self.t.type in ("video", "audio"))
        if encode and self.t.type == "video":
            self._video()
        elif encode and self.t.type == "audio":
            self._audio()
        self.default_box = None
        # Burned-in subtitles have one option left: how to read the letters.
        keep = self.t.action in ("copy", "encode") or self.t.action == "burn" and bool(self.t.media.charset)
        self.gear.setEnabled(keep)
        self.more.setVisible(keep and self.gear.isChecked())
        if keep and self.t.type in ("video", "audio", "subtitle"):
            self._options()

    def _row(self):
        row = QHBoxLayout(self.main)
        row.setContentsMargins(0, 0, 0, 0)
        return row

    def _video(self):
        t, k, row = self.t, knobs(self.t.encoder), self._row()
        enc = combo([(e, encoder_label(e)) for e in self.caps.encoders(t.codec)], t.encoder,
                    "GPU is much faster. CPU gives smaller files for the same quality.")

        def pick():
            t.encoder = enc.currentData()
            t.quality = t.speed = None
            nk = knobs(t.encoder)
            if t.rate_mode == "quality" and not nk.quality and nk.bitrate or t.rate_mode == "lossless" and not nk.lossless:
                t.rate_mode = "quality" if nk.quality or not nk.bitrate else "bitrate"
            t.auto = False
            self._rebuild()
            self.changed.emit()
        enc.currentIndexChanged.connect(pick)
        row.addWidget(enc)
        modes = [m for m in MODES if {"quality": bool(k.quality), "bitrate": k.bitrate, "size": k.bitrate,
                                      "lossless": bool(k.lossless)}[m[0]]]
        if modes:
            mode = combo(modes, t.rate_mode)

            def pick_mode():
                self.t.rate_mode = mode.currentData()
                if self.t.rate_mode == "size" and not self.t.size_mb:
                    self.t.size_mb = max(1, round(self.plan.media.size / 2e6))
                self.t.auto = False
                self._rebuild()
                self.changed.emit()
            mode.currentIndexChanged.connect(pick_mode)
            row.addWidget(mode)
        if t.rate_mode == "quality" and k.quality:
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(k.lo, k.hi)
            sl.setInvertedAppearance(not k.higher_better)  # right is always better
            sl.setInvertedControls(not k.higher_better)
            sl.setMinimumWidth(110)
            sl.setValue(t.quality if t.quality is not None else k.default)
            text = QLabel(quality_text(k, sl.value()))
            text.setMinimumWidth(105)

            def moved(v):
                text.setText(quality_text(k, v))
                self._set(quality=v)
            sl.valueChanged.connect(moved)
            row.addWidget(sl, 1)
            row.addWidget(text)
        elif t.rate_mode == "bitrate":
            sp = QSpinBox(minimum=50, maximum=800000, singleStep=500, suffix=" kb/s", value=t.kbps)
            sp.valueChanged.connect(lambda v: self._set(kbps=v))
            row.addWidget(sp)
        elif t.rate_mode == "size":
            sz = QDoubleSpinBox(minimum=0.1, maximum=9999999, decimals=1, singleStep=10, suffix=" MB", value=t.size_mb)
            sz.setToolTip("Size of the whole finished file")
            sz.valueChanged.connect(lambda v: self._set(size_mb=v))
            row.addWidget(sz)
        if len(k.speeds) > 1:
            sp = combo([(i, l) for i, (l, _) in enumerate(k.speeds)], t.speed if t.speed is not None else k.speed,
                       k.speed_name)
            sp.currentIndexChanged.connect(lambda _: self._set(speed=sp.currentData()))
            row.addWidget(sp)
        if not (t.rate_mode == "quality" and k.quality):
            row.addStretch(1)

    def _audio(self):
        t, row = self.t, self._row()
        if not (t.codec in LOSSLESS_AUDIO or t.codec.startswith(("pcm", "adpcm"))):
            rates = sorted({32, 64, 96, 128, 160, 192, 224, 256, 320, 384, 448, 512, 640, 768, 1024, 1536, t.kbps})
            br = combo([(r, f"{r} kb/s") for r in rates], t.kbps, "Bitrate")
            br.currentIndexChanged.connect(lambda _: self._set(kbps=br.currentData()))
            row.addWidget(br)
        n = t.stream.channels
        ch = combo([(0, "Same channels")] + [(c, l) for c, l in ((1, "Mono"), (2, "Stereo"), (6, "5.1"), (8, "7.1"))
                                             if c < n], t.channels, "Channels")
        ch.currentIndexChanged.connect(lambda _: self._set(channels=ch.currentData()))
        row.addWidget(ch)
        norm = QCheckBox("Even out loudness")
        norm.setChecked(t.normalize)
        norm.toggled.connect(lambda v: self._set(normalize=v))
        row.addWidget(norm)
        row.addStretch(1)

    def _options(self):
        t, s = self.t, self.t.stream
        form = QFormLayout(self.more)
        form.setContentsMargins(0, 4, 0, 0)

        def add(label, w):
            form.addRow(label, w)
            return w

        def choose(label, attr, items, tip="", editable=False):
            box = combo([], tip=tip)
            box.setEditable(editable)
            fill(box, items, getattr(t, attr))
            if editable:
                def edited(text):
                    i = box.findText(text)
                    self._set(**{attr: box.itemData(i) if i >= 0 else text.strip()})
                box.currentTextChanged.connect(edited)
            else:
                box.currentIndexChanged.connect(lambda _: self._set(**{attr: box.currentData()}))
            return add(label, box)

        def line(label, attr, hint="", value=None):
            e = QLineEdit(getattr(t, attr) if value is None else value)
            e.setPlaceholderText(hint)
            e.textEdited.connect(lambda v: self._set(**{attr: v}))
            return add(label, e)

        if t.media.charset:
            cs = combo([(k, f"{name} ({k})") for k, name in CHARSETS], t.media.charset, "Change this if letters look wrong")

            def read_as():
                t.media.charset = cs.currentData()
                self.changed.emit()
            cs.currentIndexChanged.connect(read_as)
            add("Text encoding", cs)
        if t.action == "burn":
            return
        if t.action == "encode" and t.type == "video":
            short = min(s.width, s.height)
            choose("Size", "resolution", [("", f"Same as source ({s.width}×{s.height})")] + [
                (str(h), f"{h}p" if h < short else f"{h}p (already smaller)")
                for h in (4320, 2160, 1440, 1080, 720, 576, 480, 360) if h < short or str(h) == t.resolution],
                "These never enlarge the picture. To enlarge it, type an exact size such as 1920x1080", editable=True)
            choose("Frame rate", "fps", [("", f"Same as source ({s.fps:.5g})")] + [
                (f, l) for f, l in (("24000/1001", "23.976"), ("24", "24"), ("25", "25"), ("30000/1001", "29.97"),
                                    ("30", "30"), ("50", "50"), ("60", "60"))], editable=True)
            enc = self.caps.encoder(t.encoder)
            depths = enc.get("depths")
            fmts = ([f for d, f in ((8, "nv12"), (10, "p010le")) if d in depths] if depths else enc.get("pix_fmts", []))
            names = {"nv12": "8-bit 4:2:0", "p010le": "10-bit 4:2:0", "yuv420p": "8-bit 4:2:0 (yuv420p)",
                     "yuv420p10le": "10-bit 4:2:0 (yuv420p10le)"}
            choose("Colour depth", "pix_fmt", [("", "Automatic")] + [(f, names.get(f, f)) for f in fmts])
            if s.hdr:
                choose("HDR", "hdr", [("auto", f"Keep {s.hdr} if the format can"), ("keep", "Always keep"),
                                      ("sdr", "Convert to SDR")])
            choose("Rotate", "rotate", [(0, "No"), (90, "90° right"), (180, "180°"), (270, "90° left")])
            box = QHBoxLayout()
            crop = QLineEdit(t.crop)
            crop.setPlaceholderText("width:height:x:y")
            crop.textEdited.connect(lambda v: self._set(crop=v.strip()))
            find = QPushButton("Find black bars")
            find.clicked.connect(lambda: (find.setEnabled(False), find.setText("Looking…"), self.want_crop.emit(self)))
            box.addWidget(crop, 1)
            box.addWidget(find)
            form.addRow("Crop", box)
            de = QCheckBox("Deinterlace")
            de.setChecked(t.deinterlace)
            de.toggled.connect(lambda v: self._set(deinterlace=v))
            form.addRow("", de)
            sm = QCheckBox(f"Smoother motion: {s.fps * 2:.5g} instead of {s.fps:.5g} frames per second")
            sm.setChecked(t.smooth)
            sm.setEnabled(t.deinterlace)
            sm.setToolTip("Makes a full picture of each half picture. The file gets larger.")
            sm.toggled.connect(lambda v: self._set(smooth=v))
            de.toggled.connect(sm.setEnabled)
            form.addRow("", sm)
        if t.action == "encode" and t.type == "audio":
            choose("Sample rate", "rate", [(0, "Automatic")] + [(r, f"{r / 1000:g} kHz") for r in
                                                               (22050, 32000, 44100, 48000, 88200, 96000, 192000)])
            g = QDoubleSpinBox(minimum=-30, maximum=30, singleStep=1, suffix=" dB", value=t.gain)
            g.valueChanged.connect(lambda v: self._set(gain=v))
            add("Volume", g)
        line("Language", "lang", "Three letters, such as eng or dan", s.lang if t.lang is None else t.lang)
        line("Title", "title", value=s.title if t.title is None else t.title)
        d = QCheckBox("Play this track by default")
        d.setChecked(s.default if t.default is None else t.default)
        d.toggled.connect(self._default)
        self.default_box = d
        form.addRow("", d)
        if t.action == "encode":
            line("Extra FFmpeg options", "extra", "For this track only, such as -tune film")
        twin = QPushButton("Remove this copy" if t.duplicate else "Use this track twice")
        twin.setToolTip("For example to keep the original sound and add a stereo AAC version")
        twin.clicked.connect(lambda: self.want_twin.emit(self))
        form.addRow("", twin)

    def _default(self, on):
        P.set_default(self.plan, self.t, on)
        for card in self.parentWidget().findChildren(TrackCard) if on else []:
            if card is not self and card.t.type == self.t.type and card.default_box:
                card.default_box.blockSignals(True)
                card.default_box.setChecked(False)
                card.default_box.blockSignals(False)
        self._set()


def quality_text(k, v) -> str:
    better = (v - k.default if k.higher_better else k.default - v) / max(1, k.hi - k.lo)
    word = ("Excellent" if better > 0.1 else "High" if better > -0.05 else "Medium" if better > -0.16 else "Low")
    return f"{v} · {word}"
