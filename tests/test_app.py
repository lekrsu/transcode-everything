"""Drive the real window, off screen."""
import os
import subprocess
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QTreeWidget  # noqa: E402

from conftest import ff  # noqa: E402
from transcode_everything.app import MachineDialog, Window  # noqa: E402
from transcode_everything.cards import TrackCard  # noqa: E402


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication([])


def until(qt, ok, seconds=30):
    end = time.time() + seconds
    while not ok():
        qt.processEvents()
        time.sleep(0.01)
        assert time.time() < end, "timed out"


def shot(w, name):
    if os.environ.get("SHOTS"):
        w.grab().save(f"{os.environ['SHOTS']}/{name}.png")


@pytest.fixture
def notes(monkeypatch):
    """Notifications the app wanted to show; the real desktop stays quiet."""
    seen = []
    monkeypatch.setattr("transcode_everything.app.notify", lambda *a: seen.append(a[-1]))
    monkeypatch.setattr(Window, "isActiveWindow", lambda self: False)
    return seen


@pytest.fixture
def win(qt, caps, clips, tmp_path, notes):
    w = Window([str(clips / "movie.mkv"), str(clips / "hdr.mkv"), str(clips / "song.flac")])
    w.resize(1280, 900)  # the off-screen display is tiny
    w.show()
    until(qt, lambda: len(w.items) == 3)
    for i in w.items:
        i.plan.out_dir = str(tmp_path)
    yield w
    w.stop()
    until(qt, lambda: not w.runner)
    w.close()


def cards(w):
    return w.scroll.widget().findChildren(TrackCard)


def pick(box, data):
    i = box.findData(data)
    assert i >= 0, (data, [box.itemData(x) for x in range(box.count())])
    box.setCurrentIndex(i)


def test_convert_all(qt, win, tmp_path, notes):
    shot(win, "1-loaded")
    c = cards(win)[0]
    pick(c.codec, "=hevc")
    qt.processEvents()
    shot(win, "2-options")
    assert "hevc" in win.command.toPlainText() and "/in0" not in win.command.toPlainText()
    win.start_btn.click()
    until(qt, lambda: not win.runner, 60)
    assert [i.state for i in win.items] == ["done"] * 3, [i.detail for i in win.items]
    assert notes == ["3 done"]
    assert sorted(os.listdir(tmp_path)) == ["hdr.mp4", "movie.mp4", "song.mp3"]
    win.list.setCurrentRow(0)
    qt.processEvents()
    shot(win, "3-done")


def test_format_change_goals_and_all(qt, win):
    pick(win.format, "webm")
    assert cards(win)[0].t.codec in ("av1", "vp9")
    pick(win.format, "flv")  # tested on first use
    until(qt, lambda: win.form.isEnabled())
    for g in ("small", "edit", "archive", "compatible", "remux"):
        win.goal(g)
        qt.processEvents()
    pick(win.format, "gif")
    qt.processEvents()
    win.goal("small")
    shot(win, "4-small")
    win.use_for_all()
    assert [i.plan.container.id for i in win.items] == ["mkv"] * 3


def test_every_codec_can_be_picked(qt, win):
    pick(win.format, "mkv")
    for n in range(len(cards(win))):
        box = cards(win)[n].codec
        for i in range(box.count()):
            if box.itemData(i):
                box.setCurrentIndex(i)
    qt.processEvents()


def popup(qt, picker):
    picker.showPopup()
    qt.processEvents()
    tree = picker.popup.findChild(QTreeWidget)
    return tree, {tree.topLevelItem(n).data(0, 0x100): tree.topLevelItem(n) for n in range(tree.topLevelItemCount())}


def chip(card, value, gpu=False):
    return next(b for b, v, g in card.chips if (v, g) == (value, gpu))


def lit(card):
    return [(v, g) for b, v, g in card.chips if b.isChecked()]


def test_full_lists(qt, win):
    pick(win.format, "mkv")
    box = cards(win)[0].codec
    tree, rows = popup(qt, box)
    shot(box.popup, "6-codecs")
    badges = [r.text(1) for r in rows.values() if r.text(1)]
    assert len(rows) > 15 and badges == sorted(badges, reverse=True)  # every GPU row is above every CPU row
    row = rows["=mpeg2video"]
    tree.itemClicked.emit(row, 0)
    tree.itemActivated.emit(row, 0)
    assert box.popup is None and cards(win)[0].t.codec == "mpeg2video" and lit(cards(win)[0]) == []
    tree, rows = popup(qt, win.format)
    shot(win.format.popup, "8-formats")
    tree.itemClicked.emit(rows["webm"], 0)
    assert win.item().plan.container.id == "webm"


def test_advanced(qt, win):
    pick(win.format, "mkv")
    v, a = cards(win)[:2]

    def shown(card):
        return {value for b, value, _ in card.chips if b.isVisibleTo(card)} - {"copy", "drop"}
    assert shown(v) <= {"=h264", "=hevc", "=av1"} and shown(a) <= {"=aac", "=opus", "=mp3", "=ac3", "=flac"}
    assert not win.command.isVisible() and not v.codec.isVisibleTo(v)
    pick(v.codec, "=ffv1")
    qt.processEvents()
    assert "=ffv1" in shown(v) and not v.extra_box.isVisibleTo(v)  # what is chosen always shows
    win.adv_btn.click()
    assert "=vp9" in shown(v) and win.command.isVisible() and v.codec.isVisibleTo(v) and v.extra_box.isVisibleTo(v)
    shot(win, "15-advanced")
    win.list.setCurrentRow(1)
    assert cards(win)[0].advanced  # stays on for the next file
    win.adv_btn.click()
    pick(win.format, "wav")
    win.list.setCurrentRow(0)
    pick(win.format, "wav")
    assert "=pcm_s24le" in shown(cards(win)[1])  # none of the usual ones fit


def test_nothing_in_use_is_hidden(qt, win):
    pick(win.format, "webm")
    enc = win.caps.d["encoders"]  # a GPU that only makes VP9
    for n in [n for n in enc if n.startswith("av1_")]:
        del enc[n]
    enc["vp9_vaapi"] = {"ok": True, "codec": "vp9", "type": "video", "depths": [8]}
    win.show_item()
    c = cards(win)[0]
    pick(c.codec, "=av1")
    gpu, cpu = [label for label, _ in c.heads]
    assert gpu.isHidden() and not cpu.isHidden()  # no heading without buttons
    win.adv_btn.click()
    assert not gpu.isHidden()
    c._set(extra="-g 48")
    win.adv_btn.click()
    assert not c.extra_box.isHidden()


def test_one_press(qt, win, caps):
    """Common codecs, where they run, and formats take one click and stay in step with the lists."""
    formats = {i: b for _, _, chips in win.format_chips for i, b in chips.items()}
    formats["mkv"].click()
    qt.processEvents()
    assert win.item().plan.container.id == "mkv" and [i for i, b in formats.items() if b.isChecked()] == ["mkv"]
    c = cards(win)[0]
    assert lit(c) == [("copy", False)]
    chip(c, "=hevc").click()
    assert c.t.encoder == "libx265" and c.codec.currentData() == "=hevc" and lit(c) == [("=hevc", False)]
    c._set(quality=30)
    chip(c, "=hevc").click()  # again: nothing is lost
    assert c.t.quality == 30 and lit(c) == [("=hevc", False)]
    gpus = [v for _, v, g in c.chips if g]
    if gpus:
        order = [g for _, v, g in c.chips if v.startswith("=")]
        assert order == sorted(order, reverse=True)  # GPU first
        chip(c, gpus[0], True).click()
        assert c.t.encoder == caps.encoders(gpus[0][1:])[0] and lit(c) == [(gpus[0], True)]
    chip(c, "drop").click()
    assert c.t.action == "drop" and not c.more.isVisibleTo(c)


def test_mistakes_are_explained(qt, win):
    win.t0.setText("abc")
    win.times()
    assert "not a time" in win.warn.text()
    sub = next(c for c in cards(win) if c.t.type == "subtitle")
    pick(sub.codec, "burn")
    assert "Burned-in" in win.warn.text()
    win.start_btn.click()
    assert win.runner is None and "Burned-in" in win.info.text()


def drag(w, a, b):
    y = w.height() // 2
    QTest.mousePress(w, Qt.MouseButton.LeftButton, pos=QPoint(int(a), y))
    QTest.mouseMove(w, QPoint(int(b), y))
    QTest.mouseRelease(w, Qt.MouseButton.LeftButton, pos=QPoint(int(b), y))


def test_timeline(qt, win, clips, tmp_path):
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=12", "-c:v", "libx264", "-g", 48, "-sc_threshold", 0, "-bf", 3,
       tmp_path / "cut.mkv")
    win.add([str(tmp_path / "cut.mkv")])
    until(qt, lambda: len(win.items) == 4)
    p, line = win.item().plan, win.timeline
    until(qt, lambda: len(line.strips[p.media.path]) == 12)
    win.no_encode.click()
    assert p.no_encode and p.container.id == "mp4" and cards(win)[0].t.action == "copy"
    drag(line, line._x(0) - 3, line._x(5) - 3)
    drag(line, line._x(12) + 3, line._x(9) + 3)
    assert abs(p.start - 5) < 0.05 and abs(p.end - 9) < 0.05
    until(qt, lambda: p.settled and "instead of" in win.warn.text())
    assert abs(line.begin - 4) < 0.01 and win.t0.text().startswith("0:0")
    qt.processEvents()
    shot(win, "10-timeline")
    QTest.keyClick(line, Qt.Key.Key_Left)  # one frame, on the end that was used last
    assert abs(p.end - 9 + 1 / 24) < 0.05
    drag(line, line._x(p.end) + 3, line._x(1))
    assert p.end > p.start  # the ends cannot pass each other
    win.t1.setText("9")
    win.times()
    pick(cards(win)[0].codec, "=h264")  # converting after all: exact again
    assert not p.no_encode and not win.no_encode.isChecked() and p.begin == p.start
    win.no_encode.click()
    win.no_encode.click()
    assert cards(win)[0].t.action == "encode"
    win.no_encode.click()
    until(qt, lambda: p.settled)
    win.start_btn.click()
    until(qt, lambda: not win.runner, 60)
    it = win.items[3]
    assert it.state == "done" and it.result.warnings == [], it.detail
    win.whole.click()
    assert p.start is None and p.end is None and win.t0.text() == ""
    win.list.setCurrentRow(2)  # sound only: a wave
    until(qt, lambda: -1 in line.strips[win.item().plan.media.path])
    assert line.strips[win.item().plan.media.path][-1].hasAlphaChannel() and line.width() > 500
    qt.processEvents()
    shot(win, "11-wave")


def test_hover_shows_the_picture(qt, win):
    p, line = win.item().plan, win.timeline
    qt.processEvents()
    y = line.height() // 2
    QTest.mouseMove(line, QPoint(int(line._x(2)), y))
    until(qt, lambda: line.popup.isVisible())
    assert abs(line.hover - 2) < 0.05 and p.start is None and p.end is None  # only looking
    shot(win, "16-hover")
    shot(line.popup, "17-hover-popup")
    QTest.mouseMove(line, QPoint(line.width() - 1, y))  # the very end still has a picture
    until(qt, lambda: line.showing is None and not line.wait.isActive() and line.asked[2] > 3.9)
    assert line.popup.isVisible()
    qt.sendEvent(line, QEvent(QEvent.Type.Leave))
    assert line.hover is None and not line.popup.isVisible()
    QTest.mouseMove(line, QPoint(int(line._x(1)), y))
    until(qt, lambda: line.popup.isVisible())
    drag(line, line._x(0) - 3, line._x(1) - 3)
    assert line.hover is None and abs(p.start - 1) < 0.05
    QTest.mouseMove(line, QPoint(int(line._x(3)), y))
    win.form.setEnabled(False)  # a conversion starts
    assert line.hover is None and not line.popup.isVisible()


def test_pictures_in_the_window(qt, win, tmp_path):
    ff("-f", "lavfi", "-i", "testsrc2=s=1000x700", "-frames:v", 1, tmp_path / "a.jpg")
    ff("-i", tmp_path / "a.jpg", tmp_path / "b.png")
    win.add([str(tmp_path / "a.jpg"), str(tmp_path / "b.png")])
    until(qt, lambda: len(win.items) == 5)
    assert [i.plan.container.id for i in win.items[3:]] == ["png", "jpg"]
    shown = [i for _, _, chips in win.format_chips for i, b in chips.items() if not b.isHidden()]
    assert {"png", "jpg", "webp"} <= set(shown) <= {"png", "jpg", "webp", "avif"} and win.trim.isHidden()
    qt.processEvents()
    shot(win, "18-picture")
    win.list.clearSelection()
    for i in (win.items[0], win.items[3], win.items[4]):
        i.row.setSelected(True)
    win.join_btn.click()
    media, strip = win.item().plan.media, win.strip
    assert len(media.clips) == 3 and not strip.time.isVisible() and abs(media.duration - 14) < 0.1
    strip.list.setCurrentRow(1)
    assert strip.time.isVisible() and strip.time.value() == 5
    strip.time.setValue(2.5)
    until(qt, lambda: abs(win.item().plan.media.duration - 11.5) < 0.1)
    assert strip.list.currentRow() == 1 and strip.time.value() == 2.5
    strip.same.click()
    assert abs(win.item().plan.media.duration - 9) < 0.1
    until(qt, lambda: len(strip.icons) == 3 and len(win.timeline.strips.get(win.item().plan.media.key, {})) == 12)
    qt.processEvents()
    shot(win, "19-picture-join")
    strip.separate.emit()
    assert len(win.items) == 5 and win.items[1].plan.container.id == "png"


def test_stop_leaves_nothing_behind(qt, win, tmp_path, notes):
    c = cards(win)[0]
    pick(c.codec, "=av1")
    c.t.encoder, c.t.speed = "libsvtav1", 4
    win.start_btn.click()
    until(qt, lambda: win.runner and win.runner.proc)
    win.pause_btn.setChecked(True)
    qt.processEvents()
    win.stop()
    until(qt, lambda: not win.runner)
    assert win.items[0].state == "stopped" and os.listdir(tmp_path) == [] and notes == []


def heavy(qt, win, clips, tmp_path):
    """A conversion that is slow to react: full-size GIF frames."""
    ff("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=60:d=20", "-c:v", "libx264", "-preset", "ultrafast", clips / "big.mp4")
    while win.items:
        win.remove_current()
    win.add([str(clips / "big.mp4")])
    until(qt, lambda: win.items)
    win.item().plan.out_dir = str(tmp_path)
    pick(win.format, "gif")
    assert "very slow" in win.warn.text()
    win.start_btn.click()
    until(qt, lambda: win.runner and win.runner.proc and win.total.value() > 0)
    return win.runner.proc


def test_stop_is_immediate(qt, win, clips, tmp_path):
    proc = heavy(qt, win, clips, tmp_path)
    shot(win, "9-busy")
    begin = time.time()
    win.stop_btn.click()
    until(qt, lambda: not win.runner)
    assert time.time() - begin < 1 and proc.poll() is not None and os.listdir(tmp_path) == []


def test_closing_stops_ffmpeg(qt, win, clips, tmp_path, monkeypatch):
    proc = heavy(qt, win, clips, tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    win.close()
    assert proc.poll() is not None and os.listdir(tmp_path) == []


def test_ffmpeg_dies_with_the_app(clips, tmp_path):
    """Even kill -9 on the app must not leave FFmpeg running."""
    code = ("import sys;sys.path.insert(0,sys.argv[1]);from transcode_everything import caps,plan,probe,runner\n"
            "c=caps.cached();p=plan.new_plan(c,probe.probe(sys.argv[2]),c.container('gif'));p.out_dir=sys.argv[3]\n"
            "r=runner.Runner(c,p);r.report=lambda x:x.fraction>0 and print(r.proc.pid,flush=True)\nr.run()")
    ff("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=60:d=20", "-c:v", "libx264", "-preset", "ultrafast", tmp_path / "b.mp4")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    app = subprocess.Popen([sys.executable, "-c", code, root, str(tmp_path / "b.mp4"), str(tmp_path)],
                           stdout=subprocess.PIPE, text=True)
    pid = int(app.stdout.readline())
    assert os.path.exists(f"/proc/{pid}")
    app.kill()
    app.wait()
    end = time.time() + 5
    while os.path.exists(f"/proc/{pid}") and time.time() < end:
        time.sleep(0.05)
    assert not os.path.exists(f"/proc/{pid}")


def test_unreadable_file(qt, win, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: seen.append(a[-1]))
    (tmp_path / "no.mp4").write_text("nope")
    win.add([str(tmp_path / "no.mp4")])
    until(qt, lambda: seen)
    assert "no.mp4" in seen[0] and len(win.items) == 3


def test_machine_dialog(qt, win, caps):
    d = MachineDialog(win, caps)
    d.show()
    qt.processEvents()
    shot(d, "5-machine")
    d.findChildren(type(d.children()[0]))


def test_default_and_twice_in_the_window(qt, win):
    pick(win.format, "mkv")
    a, b = [c for c in cards(win) if c.t.type == "audio"]
    a.default_box.setChecked(True)
    b.default_box.setChecked(True)
    assert not a.default_box.isChecked() and (a.t.default, b.t.default) == (False, True)
    a.want_twin.emit(a)
    until(qt, lambda: len([c for c in cards(win) if c.t.type == "audio"]) == 3)
    twin = next(c for c in cards(win) if c.t.duplicate)
    qt.processEvents()
    shot(win, "12-twice")
    twin.want_twin.emit(twin)
    until(qt, lambda: len([c for c in cards(win) if c.t.type == "audio"]) == 2)


def test_burned_subtitles_can_change_encoding(qt, win, tmp_path):
    from transcode_everything import plan as P
    from transcode_everything.probe import probe
    (tmp_path / "x.srt").write_bytes("1\n00:00:00,000 --> 00:00:02,000\nBlåbær\n".encode("cp1252"))
    m, p = probe(str(tmp_path / "x.srt")), win.item().plan
    pick(cards(win)[0].codec, "=h264")  # burning in needs a converted video
    p.tracks.append(P.Track(m, m.streams[0], action="burn", auto=False))
    win.show_item()
    card = cards(win)[-1]
    assert card.more.isVisibleTo(card) and "Western European" in win.warn.text()
    pick(card.more.findChildren(type(win.decode))[0], "cp1251")
    assert "Cyrillic" in win.warn.text()


def test_sample_button(qt, win, tmp_path, monkeypatch):
    assert not win.sample_btn.isVisible()  # too short to need one
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=60", "-c:v", "libx264", tmp_path / "long.mkv")
    win.add([str(tmp_path / "long.mkv")])
    until(qt, lambda: len(win.items) == 4)
    pick(cards(win)[0].codec, "=h264")
    opened = []
    monkeypatch.setattr(win, "open", opened.append)
    assert win.sample_btn.isVisible()
    shot(win, "13-sample")
    win.sample_btn.click()
    assert win.awake.proc or not os.path.exists("/usr/bin/systemd-inhibit")
    until(qt, lambda: not win.runner)
    assert opened and os.path.exists(opened[0]) and "whole file would be about" in win.info.text(), win.info.text()
    assert win.item().state == "ready" and win.form.isEnabled() and not win.awake.proc
    assert os.listdir(tmp_path) == ["long.mkv"]


def test_join_in_the_window(qt, win, tmp_path, monkeypatch):
    from test_join import clip, rgb
    while win.items:
        win.remove_current()
    for n, c, size in (("one", "red", "320x180"), ("two", "lime", "320x180"), ("three", "blue", "240x240")):
        clip(tmp_path / f"{n}.mp4", c, size)
    win.add([str(tmp_path / f"{n}.mp4") for n in ("one", "two", "three")])
    until(qt, lambda: len(win.items) == 3)
    assert win.join_btn.text() == "Join all 3 files" and not win.strip.isVisible()
    first = win.items[0].plan
    for i in win.items[:2]:
        i.row.setSelected(True)
    win.items[2].row.setSelected(False)
    assert win.join_btn.text() == "Join 2 files"
    win.join_btn.click()
    assert len(win.items) == 2 and win.strip.isVisible() and "without quality loss" in win.strip.about.text()
    monkeypatch.setattr("transcode_everything.app.QFileDialog.getOpenFileNames", lambda *a: ([str(tmp_path / "three.mp4")], ""))
    win.strip.add.emit()
    until(qt, lambda: len(win.item().plan.media.clips) == 3)
    assert "240×240, not 320×180" in win.strip.about.text() and not win.no_encode.isEnabled()
    win.strip.list.setCurrentRow(2)
    win.strip.left.click()
    win.strip.left.click()  # follows the clip that is being moved
    assert [c.media.name for c in win.item().plan.media.clips] == ["three.mp4", "one.mp4", "two.mp4"]
    model = win.strip.list.model()  # what dragging the last clip to the front does
    from PySide6.QtCore import QModelIndex
    model.moveRow(QModelIndex(), 2, QModelIndex(), 0)
    until(qt, lambda: win.item().plan.media.clips[0].media.name == "two.mp4")
    until(qt, lambda: len(win.strip.icons) == 3 and len(win.timeline.strips.get(win.item().plan.media.key, {})) == 12)
    qt.processEvents()
    shot(win, "14-join")
    assert "clips.txt" not in win.command.toPlainText() and "two.mp4" in win.command.toPlainText()
    win.start_btn.click()
    until(qt, lambda: not win.runner)
    it = win.items[0]
    assert it.state == "done" and it.result.warnings == [], (it.detail, it.result)
    assert [rgb(it.result.output, t) for t in (1, 3, 5)] == ["g", "b", "r"]
    win.strip.list.setCurrentRow(1)
    win.strip.drop.click()
    assert len(it.plan.media.clips) == 2 and not it.plan.media.why
    win.strip.separate.emit()
    assert len(win.items) == 3 and first in [i.plan for i in win.items] and not win.strip.isVisible()
