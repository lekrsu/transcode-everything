"""One card per track: what it is now, and what it becomes."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget)

from . import plan as P
from .caps import Caps
from .flow import Card, Chip, Flow, field
from .formats import (CORE_CODECS, LOSSLESS_AUDIO, MAIN_CODECS, NORMAL_CODECS, SHORT_NAMES, codec_name, encoder_label,
                      family, knobs, quality_name, speed_text)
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


class TrackCard(Card):
    changed = Signal()
    want_crop = Signal(object)
    want_twin = Signal(object)  # use this track twice, or stop doing so

    def __init__(self, caps: Caps, plan: P.Plan, track: P.Track, advanced=False):
        super().__init__()
        self.advanced = advanced
        self.caps, self.plan, self.t = caps, plan, track
        s = track.stream
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        kind = QLabel(f"<b>{'Picture' if track.media.still else KIND.get(s.type, s.type)}</b>")
        kind.setMinimumWidth(64)

        about = [x for x in (s.lang, s.title, "default" if s.default else "", "forced" if s.forced else "",
                             "used again" if track.duplicate else "",
                             f"from {track.media.name}" if track.media is not plan.media else "") if x]
        name = QHBoxLayout()
        name.addWidget(kind)
        now = QLabel(s.describe())
        now.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        name.addWidget(now)
        more = dim(QLabel(" · ".join(about)))
        more.setWordWrap(True)
        name.addWidget(more, 1)
        box.addLayout(name)

        self.codec = Picker("All codecs")
        self.codec.setToolTip("Everything this computer can make for this format. Type to search.")
        self.codec.set_choices(self._codec_items(), self._codec_value())
        self.codec.currentIndexChanged.connect(self._codec_picked)
        self.chips: list = []  # (button, codec picker value, on the GPU)
        self.heads: list = []  # (GPU or CPU card, its buttons)
        choices = QWidget()
        flow = Flow(choices)
        self._chips(flow)
        flow.addWidget(self.codec)
        box.addWidget(choices)
        choices.setVisible(not (plan.media.still and plan.container.kind == "image"))  # the format says it all

        self.note = QLabel(track.note)
        self.note.setWordWrap(True)
        box.addWidget(self.note)
        self.body = QVBoxLayout()
        box.addLayout(self.body)
        self.main = self.more = None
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

    def _chips(self, flow):
        """A button for every common choice. For video that includes where it runs, GPU first."""
        def chip(text, tip, value, encoder="", row=flow):
            b = Chip(text, tip, lambda: self._choose(value, encoder))
            self.chips.append((b, value, bool(family(encoder))))
            self.codec.lit.add(value)
            row.addWidget(b)
        common = [c for c in self.codec.choices if c.normal]
        for c in common:
            if not c.value.startswith("="):
                chip({"copy": "Copy", "burn": "Burn in", "drop": "Leave out"}[c.value], c.text, c.value)
        codecs = [c.value[1:] for c in common if c.value.startswith("=")]
        works = {x: self.caps.encoders(x) for x in codecs}
        groups = [("GPU", True), ("CPU", False)] if self.t.type == "video" else [("", False)]
        for head, gpu in groups:
            found = [(x, next((e for e in works[x] if bool(family(e)) == gpu), "")) for x in codecs]
            found = [(x, e) for x, e in found if e]
            card = Card(head, flow=True) if head else None
            if card:
                flow.addWidget(card)
            first = len(self.chips)
            for x, e in found:
                chip(SHORT_NAMES.get(x, codec_name(x)), f"{codec_name(x)}, made by {e}", "=" + x, e,
                     card.flow if card else flow)
            if card:
                self.heads.append((card, [b for b, _, _ in self.chips[first:]]))

    def _codec_value(self):
        return "=" + self.t.codec if self.t.action == "encode" else self.t.action

    def _codec_picked(self):
        self._choose(self.codec.currentData())

    def _choose(self, value, encoder=""):
        t = self.t
        same = value == self._codec_value() and (not encoder or bool(family(encoder)) == bool(family(t.encoder)))
        if same and not t.auto:
            return self._light()  # pressed again: keep the settings below
        t.auto, t.note = False, ""
        if not same:
            if value.startswith("="):
                P.set_codec(self.caps, t, value[1:], encoder)
            else:
                t.action = value
        self._rebuild()
        self.changed.emit()

    def _light(self):
        """Show the choice on the buttons and in the list."""
        now, gpu = self._codec_value(), bool(family(self.t.encoder))
        for b, value, on_gpu in self.chips:
            b.setChecked(value == now and (self.t.type != "video" or not value.startswith("=") or on_gpu == gpu))
        self.codec.blockSignals(True)
        self.codec.setCurrentIndex(self.codec.findData(now))
        self.codec.blockSignals(False)
        self.codec.update()
        self._show_chips()

    def _show_chips(self):
        """The usual codecs, plus whatever is chosen. All of them when advanced, or when no usual one fits."""
        usual = any(value[1:] in CORE_CODECS for _, value, _ in self.chips if value.startswith("="))
        for b, value, _ in self.chips:
            b.setVisible(self.advanced or not usual or not value.startswith("=") or value[1:] in CORE_CODECS or b.isChecked())
        for card, buttons in self.heads:
            card.setVisible(any(not b.isHidden() for b in buttons))
        others = any(c.value not in self.codec.lit for c in self.codec.choices)
        self.codec.setVisible(others and (self.advanced or self.codec.currentData() not in self.codec.lit))

    def set_advanced(self, on):
        self.advanced = on
        self._show_chips()
        if self.extra_box:
            self.extra_box.setVisible(on or bool(self.t.extra))  # never hide what is in use

    # ---- controls ----------------------------------------------------------
    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self.t, k, v)
        self.t.auto = False
        self.changed.emit()

    def _rebuild(self):
        self.note.setText(self.t.note)
        self.note.setVisible(bool(self.t.note))
        self._light()
        for w in (self.main, self.more):
            if w:
                self.body.removeWidget(w)
                w.hide()
                w.deleteLater()  # later: the control that was just used may be inside
        self.main, self.more = Card("Sound", flow=self.t.type == "audio"), QWidget()
        self.body.addWidget(self.main)
        self.body.addWidget(self.more)
        encode = self.t.action == "encode"
        if encode and self.t.type == "video":
            self._video()
        elif encode and self.t.type == "audio":
            self._audio()
        else:
            self.main.hide()
        self.default_box = self.extra_box = None
        # Burned-in subtitles have one option left: how to read the letters.
        if self.t.type in ("video", "audio", "subtitle") and (
                self.t.action in ("copy", "encode") or self.t.action == "burn" and self.t.media.charset):
            self._options()
        else:
            self.more.hide()

    def _row(self):
        row = QHBoxLayout(self.main)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("<b>Quality</b>"))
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
            exact = QSpinBox(minimum=k.lo, maximum=k.hi, value=sl.value())
            exact.setToolTip(f"{k.lo} to {k.hi}, {'higher' if k.higher_better else 'lower'} is better. "
                             f"{k.default} is a good start.")

            def moved(v):
                exact.setValue(v)
                self._set(quality=v)
            sl.valueChanged.connect(moved)
            exact.valueChanged.connect(sl.setValue)
            row.addWidget(QLabel(quality_name(k)))
            row.addWidget(exact)
            row.addWidget(sl, 1)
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
            sp = combo([(i, speed_text(l, a)) for i, (l, a) in enumerate(k.speeds)], t.speed if t.speed is not None else k.speed,
                       k.speed_name)
            sp.currentIndexChanged.connect(lambda _: self._set(speed=sp.currentData()))
            row.addWidget(sp)
        if not (t.rate_mode == "quality" and k.quality):
            row.addStretch(1)

    def _audio(self):
        t, row = self.t, self.main.flow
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
        row.addWidget(field("", norm))
        rate = combo([(0, "Auto")] + [(r, f"{r / 1000:g} kHz") for r in (22050, 32000, 44100, 48000, 88200, 96000, 192000)],
                     t.rate)
        rate.currentIndexChanged.connect(lambda _: self._set(rate=rate.currentData()))
        row.addWidget(field("Sample rate", rate))
        gain = QDoubleSpinBox(minimum=-30, maximum=30, singleStep=1, suffix=" dB", value=t.gain)
        gain.valueChanged.connect(lambda v: self._set(gain=v))
        row.addWidget(field("Volume", gain))

    def _options(self):
        t, s = self.t, self.t.stream
        groups = Flow(self.more, gap=6)
        track = Card("Track", flow=True)
        group = track

        def add(label, *w):
            group.flow.addWidget(field(label, *w))
            return w[0]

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

        def line(label, attr, width, tip="", value=None):
            e = QLineEdit(getattr(t, attr) if value is None else value)
            e.setFixedWidth(width)
            e.setToolTip(tip)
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
            groups.addWidget(track)
            return
        if t.action == "encode" and t.type == "video":
            group = Card("Picture", flow=True)
            groups.addWidget(group)
            short, picture = min(s.width, s.height), self.plan.container.kind == "image"
            choose("Size", "resolution", [("", f"Source ({s.width}×{s.height})")] + [
                (str(h), f"{h}p" if h < short else f"{h}p (already smaller)")
                for h in (4320, 2160, 1440, 1080, 720, 576, 480, 360) if h < short or str(h) == t.resolution],
                "These never enlarge the picture. To enlarge it, type an exact size such as 1920x1080", editable=True)
            if not picture:
                choose("FPS", "fps", [("", f"Source ({s.fps:.5g})")] + [
                    (f, l) for f, l in (("24000/1001", "23.976"), ("24", "24"), ("25", "25"), ("30000/1001", "29.97"),
                                        ("30", "30"), ("50", "50"), ("60", "60"))], editable=True)
            enc = self.caps.encoder(t.encoder)
            depths = enc.get("depths")
            fmts = ([f for d, f in ((8, "nv12"), (10, "p010le")) if d in depths] if depths else enc.get("pix_fmts", []))
            names = {"nv12": "8-bit 4:2:0", "p010le": "10-bit 4:2:0", "yuv420p": "8-bit 4:2:0 (yuv420p)",
                     "yuv420p10le": "10-bit 4:2:0 (yuv420p10le)"}
            choose("Pixels", "pix_fmt", [("", "Auto")] + [(f, names.get(f, f)) for f in fmts])
            if s.hdr:
                choose("HDR", "hdr", [("auto", f"Keep {s.hdr} if the format can"), ("keep", "Always keep"),
                                      ("sdr", "Convert to SDR")])
            choose("Rotate", "rotate", [(0, "No"), (90, "90° right"), (180, "180°"), (270, "90° left")])
            crop = QLineEdit(t.crop)
            crop.setPlaceholderText("w:h:x:y")
            crop.setFixedWidth(120)
            crop.textEdited.connect(lambda v: self._set(crop=v.strip()))
            find = QPushButton("Find black bars")
            find.clicked.connect(lambda: (find.setEnabled(False), find.setText("Looking…"), self.want_crop.emit(self)))
            add("Crop", crop, find)
            if self.plan.media.still:
                return self._own_options(line)
            de = QCheckBox("Deinterlace")
            de.setChecked(t.deinterlace)
            de.toggled.connect(lambda v: self._set(deinterlace=v))
            sm = QCheckBox(f"to {s.fps * 2:.5g} fps")
            sm.setChecked(t.smooth)
            sm.setEnabled(t.deinterlace)
            sm.setToolTip("Smoother motion: makes a full picture of each half picture. The file gets larger.")
            sm.toggled.connect(lambda v: self._set(smooth=v))
            de.toggled.connect(sm.setEnabled)
            add("", de, sm)
            group = track
        groups.addWidget(track)
        line("Language", "lang", 48, "Three letters, such as eng or dan", s.lang if t.lang is None else t.lang)
        line("Title", "title", 170, value=s.title if t.title is None else t.title)
        d = QCheckBox("Default")
        d.setToolTip("Play this track by default")
        d.setChecked(s.default if t.default is None else t.default)
        d.toggled.connect(self._default)
        self.default_box = d
        add("", d)
        if t.action == "encode":
            self._own_options(line)
        twin = QPushButton("Remove this copy" if t.duplicate else "Use twice")
        twin.setToolTip("For example to keep the original sound and add a stereo AAC version")
        twin.clicked.connect(lambda: self.want_twin.emit(self))
        add("", twin)

    def _own_options(self, line):
        extra = line("FFmpeg options", "extra", 200, "For this track only, such as -tune film")
        self.extra_box = extra.parentWidget()  # with its label
        self.extra_box.setVisible(self.advanced or bool(self.t.extra))

    def _default(self, on):
        P.set_default(self.plan, self.t, on)
        for card in self.parentWidget().findChildren(TrackCard) if on else []:
            if card is not self and card.t.type == self.t.type and card.default_box:
                card.default_box.blockSignals(True)
                card.default_box.setChecked(False)
                card.default_box.blockSignals(False)
        self._set()
