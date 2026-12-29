"""Drive the real window, off screen."""
import os
import subprocess
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QTabWidget  # noqa: E402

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
    c.gear.setChecked(True)
    win.adv_btn.setChecked(True)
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
    tabs = picker.popup.findChild(QTabWidget)
    rows = {}
    for i in range(tabs.count()):
        tree = tabs.widget(i)
        rows[tabs.tabText(i)] = [(tree.topLevelItem(n).data(0, 0x100), tree.topLevelItem(n).text(1))
                                 for n in range(tree.topLevelItemCount())]
    return tabs, rows


def test_normal_and_all_tabs(qt, win):
    pick(win.format, "mkv")
    box = cards(win)[0].codec
    tabs, rows = popup(qt, box)
    shot(box.popup, "6-normal")
    assert tabs.currentIndex() == 0 and len(rows["Normal"]) < 15 < len(rows["All"])
    for r in rows.values():
        badges = [b for _, b in r if b]
        assert badges == sorted(badges, reverse=True)  # every GPU row is above every CPU row
    everything = tabs.widget(1)
    tabs.setCurrentIndex(1)
    qt.processEvents()
    shot(box.popup, "7-all")
    row = next(everything.topLevelItem(n) for n in range(everything.topLevelItemCount())
               if everything.topLevelItem(n).data(0, 0x100) == "=mpeg2video")
    everything.itemClicked.emit(row, 0)
    everything.itemActivated.emit(row, 0)
    assert box.popup is None and cards(win)[0].t.codec == "mpeg2video"
    tabs, _ = popup(qt, box)
    assert tabs.tabText(tabs.currentIndex()) == "All"  # opens where the choice is
    box.hidePopup()
    tabs, rows = popup(qt, win.format)
    shot(win.format.popup, "8-formats")
    tree = tabs.widget(0)
    row = next(tree.topLevelItem(n) for n in range(tree.topLevelItemCount()) if tree.topLevelItem(n).data(0, 0x100) == "webm")
    tree.itemClicked.emit(row, 0)
    assert win.item().plan.container.id == "webm"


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
    for c in (a, b):
        c.gear.setChecked(True)
    a.default_box.setChecked(True)
    b.default_box.setChecked(True)
    assert not a.default_box.isChecked() and (a.t.default, b.t.default) == (False, True)
    a.want_twin.emit(a)
    until(qt, lambda: len([c for c in cards(win) if c.t.type == "audio"]) == 3)
    twin = next(c for c in cards(win) if c.t.duplicate)
    twin.gear.setChecked(True)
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
    assert card.gear.isEnabled() and "Western European" in win.warn.text()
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
