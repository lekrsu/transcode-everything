"""The timeline: pictures (or the sound wave) of the whole file, with a handle at each end of the part to keep."""
from __future__ import annotations

import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from .probe import Media, exact_time

PICTURES, HEIGHT, GRIP = 12, 54, 9


def grab(args: list, timeout=60) -> QImage:
    """One picture from FFmpeg; empty when that fails."""
    try:
        out = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *args, "-fps_mode", "passthrough", "-frames:v", "1",
                              "-c:v", "png", "-f", "image2pipe", "-"], capture_output=True, stdin=subprocess.DEVNULL,
                             timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        out = b""
    return QImage.fromData(out)


def picture(media: Media, stream, at: float, height: int, quick=False) -> QImage:
    media, stream, at = media.at(stream, at)
    near = ["-skip_frame", "nokey", "-noaccurate_seek"] if quick else []
    seek = [] if media.still else [*near, "-ss", f"{at:.3f}"]
    return grab([*seek, "-i", "file:" + media.path, "-map", f"0:{stream.index}", "-vf",
                 f"scale=-2:{height}"])


def wave(media: Media) -> QImage:
    parts = [(c.media, ["-ss", f"{c.start:.3f}", "-t", f"{c.length:.3f}"], c.length) for c in media.clips]
    out = QImage(1200, 100, QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    p, x = QPainter(out), 0.0
    for m, cut, length in parts or [(media, [], media.duration)]:
        w = 1200 * length / media.duration
        p.drawImage(QRectF(x, 0, w, 100), grab(
            [*cut, "-i", "file:" + m.path, "-filter_complex",
             f"[0:a:0]aformat=channel_layouts=mono,showwavespic=s={max(2, round(w))}x100:colors=white:scale=sqrt"], timeout=300))
        x += w
    p.end()
    return out


class Timeline(QWidget):
    changed = Signal(object, object)  # start and end in seconds, None for the ends of the file
    _strip = Signal(object, int, object)
    _frame = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.media = self.stream = None
        self.start = self.end = None
        self.begin = 0.0  # where the result really starts, when that is not the chosen start
        self.active, self.dragging = "start", False
        self.hover = None  # the time under a pointer that is only looking
        self.strips: dict = {}  # path: {position: picture}
        self.asked = self.showing = None
        self.setFixedHeight(HEIGHT + 2 * 3)
        self.setMinimumWidth(200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Timeline")
        self.setToolTip("Drag the ends to choose the part to keep.\n"
                        "Arrow keys move the last used end by one frame, with Shift by one second.")
        self.popup = QLabel(self, Qt.WindowType.ToolTip)
        self.popup.setMargin(3)
        self.hide_popup = QTimer(self, singleShot=True, interval=1200)
        self.hide_popup.timeout.connect(self.popup.hide)
        self.wait = QTimer(self, singleShot=True, interval=60)
        self.wait.timeout.connect(self._look)
        self._strip.connect(self._got_strip)
        self._frame.connect(self._got_frame)

    # ---- what to show ----------------------------------------------------
    @property
    def length(self) -> float:
        return self.media.duration if self.media else 0

    def set_media(self, media: Media):
        self._stop_hover()
        self.popup.hide()
        self.media = media
        self.stream = next((s for s in media.streams if s.type == "video"), None)
        if media.key not in self.strips and self.length:
            self.strips[media.key] = {}
            threading.Thread(target=self._load, args=(media, self.stream), daemon=True).start()
        self.update()

    def set_range(self, start, end, begin=None):
        self.start, self.end = start, end
        self.begin = (start or 0) if begin is None else begin
        self.update()

    def _load(self, media, stream):
        def send(i, image):
            try:
                self._strip.emit(media, i, image)
            except RuntimeError:  # the window is gone
                pass
        if stream:
            with ThreadPoolExecutor(2) as ex:
                for i in range(PICTURES):
                    at = media.duration * (i + 0.5) / PICTURES
                    ex.submit(lambda i=i, at=at: send(i, picture(media, stream, at, HEIGHT * 2, quick=True)))
        elif any(s.type == "audio" for s in media.streams):
            send(-1, wave(media))

    def _got_strip(self, media, i, image):
        if not image.isNull():
            self.strips.setdefault(media.key, {})[i] = image
            self.update()

    # ---- places ------------------------------------------------------------
    def _x(self, t: float) -> float:
        return GRIP + (self.width() - 2 * GRIP) * min(1, max(0, t / self.length)) if self.length else GRIP

    def _t(self, x: float) -> float:
        return round(min(1, max(0, (x - GRIP) / max(1, self.width() - 2 * GRIP))) * self.length, 3)

    def _ends(self) -> tuple:
        return self.start or 0, self.length if self.end is None else min(self.end, self.length)

    def paintEvent(self, _):
        p = QPainter(self)
        pal = self.palette()
        area = QRectF(GRIP, 3, self.width() - 2 * GRIP, HEIGHT)
        p.fillRect(area, pal.color(QPalette.ColorRole.Base))
        if not self.length:
            return
        accent, a, b = pal.color(QPalette.ColorRole.Highlight), *(self._x(t) for t in self._ends())
        images = self.strips.get(self.media.key, {})
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for i, image in images.items():
            if i < 0:  # a wave, drawn in the highlight colour
                tinted = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
                q = QPainter(tinted)
                q.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                q.fillRect(tinted.rect(), accent)
                q.end()
                p.drawImage(area, tinted)
                continue
            w = area.width() / PICTURES
            cell = QRectF(area.x() + i * w, area.y(), w, area.height())
            # Fill the cell and cut off what sticks out, so pictures are never stretched.
            k = max(cell.width() / image.width(), cell.height() / image.height())
            sw, sh = cell.width() / k, cell.height() / k
            p.drawImage(cell, image, QRectF((image.width() - sw) / 2, (image.height() - sh) / 2, sw, sh))
        at = 0.0
        for c in self.media.clips[:-1]:  # where one clip ends and the next begins
            at += c.length
            p.fillRect(QRectF(self._x(at) - 1, area.top(), 2, HEIGHT), pal.color(QPalette.ColorRole.Window))
        shade = QColor(pal.color(QPalette.ColorRole.Window))
        shade.setAlphaF(0.78)
        p.fillRect(QRectF(area.left(), area.top(), a - area.left(), HEIGHT), shade)
        p.fillRect(QRectF(b, area.top(), area.right() - b, HEIGHT), shade)
        real = self._x(self.begin)
        if a - real > 1:  # what comes along because a copy has to start at a keyframe
            extra = QColor(accent)
            extra.setAlphaF(0.4)
            p.fillRect(QRectF(real, area.top(), a - real, HEIGHT), extra)
            p.setPen(QPen(accent, 1, Qt.PenStyle.DashLine))
            p.drawLine(int(real), 3, int(real), 2 + HEIGHT)
        if self.hover is not None:
            x = self._x(self.hover)
            p.fillRect(QRectF(x - 1.5, area.top(), 3, HEIGHT), QColor(0, 0, 0, 150))  # visible on any picture
            p.fillRect(QRectF(x - 0.5, area.top(), 1, HEIGHT), Qt.GlobalColor.white)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(accent, 2))
        p.drawLine(int(a), 3, int(b), 3)
        p.drawLine(int(a), 3 + HEIGHT, int(b), 3 + HEIGHT)
        for name, box in (("start", QRectF(a - GRIP, 2, GRIP, HEIGHT + 2)), ("end", QRectF(b, 2, GRIP, HEIGHT + 2))):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(box, 2, 2)
            strong = self.hasFocus() and name == self.active
            p.setPen(QPen(pal.color(QPalette.ColorRole.HighlightedText), 3 if strong else 1))
            p.drawLine(int(box.center().x()), 20, int(box.center().x()), HEIGHT - 14)

    # ---- moving --------------------------------------------------------------
    def _move(self, t: float):
        """Put the active end at t, but never past the other end."""
        gap = max(0.001, 1 / self.stream.fps if self.stream and self.stream.fps else 0.05)
        a, b = self._ends()
        if self.active == "start":
            t = round(max(0, min(t, b - gap)), 3)
            self.start, self.begin = t or None, t
        else:
            t = round(max(a + gap, t), 3)
            self.end = None if t >= self.length - 0.0005 else t
        self.hover = None
        self.update()
        self._look_soon()

    def _near_end(self, x: float) -> bool:
        return bool(self.length) and any(abs(x - self._x(t)) <= GRIP for t in self._ends())

    def _stop_hover(self):
        if self.hover is not None:
            self.hover = None
            self.wait.stop()
            self.popup.hide()
            self.update()

    def event(self, e):
        # The help would cover the preview, so it only shows on the ends, where it matters.
        if e.type() == QEvent.Type.ToolTip and self.stream and not self._near_end(e.pos().x()):
            return True
        return super().event(e)

    def leaveEvent(self, _):
        self._stop_hover()

    def changeEvent(self, e):
        if e.type() == QEvent.Type.EnabledChange:
            self._stop_hover()
        super().changeEvent(e)

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self.length:
            return
        x = e.position().x()
        a, b = (self._x(t) for t in self._ends())
        # Between the ends the nearest one comes to the pointer; when they touch, the side decides.
        self.active = "start" if x < a or (x <= b and x - a < b - x) else "end"
        self.dragging, self.hover = True, None
        self.hold = x - (a if self.active == "start" else b)
        if abs(self.hold) > GRIP:
            self.hold = 0
            self._move(self._t(x))
        self.update()

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if self.dragging:
            self._move(self._t(x - self.hold))
        else:
            self.setCursor(Qt.CursorShape.SizeHorCursor if self._near_end(x) else Qt.CursorShape.PointingHandCursor)
            if self.stream and self.length:
                self.hover = self._t(x)
                self.hide_popup.stop()  # still running after a drag
                self.update()
                self._look_soon()

    def mouseReleaseEvent(self, e):
        if self.dragging and e.button() == Qt.MouseButton.LeftButton:
            self.dragging = False
            self.hide_popup.start()
            self.changed.emit(self.start, self.end)

    def keyPressEvent(self, e):
        way = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(e.key())
        if not way or not self.length:
            return super().keyPressEvent(e)
        fps = self.stream.fps if self.stream else 0
        step = 1 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier or not fps else 1 / fps
        self._move(self._ends()[self.active == "end"] + way * step)
        self.hide_popup.start()
        self.changed.emit(self.start, self.end)

    def hideEvent(self, _):
        self.popup.hide()

    # ---- the picture above the handle or the pointer ------------------------------------------
    def _look_soon(self):
        if not self.wait.isActive():  # so it keeps up while the pointer moves
            self.wait.start()

    def _look(self):
        """Fetch the picture at the pointer or the active end. One at a time; the newest wish wins."""
        if not self.stream:
            return
        frame = 1 / (self.stream.fps or 25)
        if self.hover is not None:
            t = max(0, min(self.hover, self.length - frame))
        else:
            t = self._ends()[self.active == "end"]
            if self.active == "end":  # the last picture that is kept
                t = max(0, t - frame)
        self.asked = (self.media, self.stream, t)
        if self.showing is None:
            self._fetch()

    def _fetch(self):
        want = self.showing = self.asked

        def go():
            image = picture(*want, 180)
            try:
                self._frame.emit(want, image)
            except RuntimeError:
                pass
        threading.Thread(target=go, daemon=True).start()

    def _got_frame(self, want, image):
        self.showing = None
        if want[0] is self.media and not image.isNull() and (
                self.dragging or self.hover is not None or self.hide_popup.isActive()):
            self.popup.setPixmap(self._stamped(image, want[2]))
            self.popup.adjustSize()
            at = self._ends()[self.active == "end"] if self.hover is None else self.hover
            x = self._x(at) - self.popup.width() / 2
            x = max(0, min(x, self.width() - self.popup.width()))
            self.popup.move(self.mapToGlobal(QPoint(int(x), -self.popup.height() - 4)))
            self.popup.show()
        if self.asked is not want and self.asked[0] is self.media:
            self._fetch()

    def _stamped(self, image, t) -> QPixmap:
        """The picture with its time at the bottom."""
        pix = QPixmap.fromImage(image)
        p = QPainter(pix)
        p.setFont(self.font())
        text = exact_time(t)
        box = p.fontMetrics().boundingRect(text).adjusted(-6, -2, 6, 2)
        box.moveCenter(QPoint(pix.width() // 2, pix.height() - box.height() // 2 - 4))
        p.fillRect(box, QColor(0, 0, 0, 170))
        p.setPen(Qt.GlobalColor.white)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        p.end()
        return pix
