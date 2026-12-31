"""Joining files: matching ones are copied, different ones are brought to the shape of the first."""
import os
import subprocess

import pytest

from conftest import ff
from test_convert import cli, frames, go, make, of
from transcode_everything import plan as P
from transcode_everything.join import Clip, JoinError, difference, join
from transcode_everything.probe import probe
from transcode_everything.timeline import picture


def clip(path, color="red", size="320x180", fps=25, d=2, hz=440, video="libx264 -preset ultrafast -g 25 -bf 2", audio="aac", extra=()):
    a = ["-f", "lavfi", "-i", f"sine={hz}:d={d}:r=48000"] if audio else []
    src = f"color={color}:s={size}:r={fps}:d={d}" if color != "test" else f"testsrc2=s={size}:r={fps}:d={d}"
    ff("-f", "lavfi", "-i", src, *a, "-pix_fmt", "yuv420p", "-c:v", *video.split(), *(["-c:a", audio, "-ac", 2] if audio else []), *extra, path)
    return probe(str(path))


def plan(caps, clips, cid, out):
    p = P.new_plan(caps, join([c if isinstance(c, Clip) else Clip(c) for c in clips]), caps.container(cid))
    p.out_dir = str(out / "out")
    return p


def rgb(path, at, area="8:8:156:86"):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", path, "-frames:v", "1", "-vf", f"crop={area},format=rgb24",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return "rgb"[max(range(3), key=lambda i: raw[i])] if max(raw[:3]) > 90 else "black"


def loud(path, at, d=0.4):
    err = subprocess.run(["ffmpeg", "-hide_banner", "-ss", str(at), "-t", str(d), "-i", path, "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    return float(err.split("max_volume:")[1].split()[0]) > -40


@pytest.mark.parametrize("ext", ["mp4", "mkv", "ts"])
def test_matching_clips_are_copied(caps, tmp_path, ext):
    m = [clip(tmp_path / f"it's {i}.{ext}", "test", hz=300 + i, d=2 + i) for i in range(3)]
    p = plan(caps, m, ext, tmp_path)
    assert not p.media.why and {t.action for t in p.tracks} == {"copy"}
    out = go(caps, p)
    assert frames(out.path) == [f for x in m for f in frames(x.path)]
    assert abs(out.duration - 9) < 0.2 and len(of(out, "audio")) == 1
    if ext != "ts":
        assert out.chapters == 3
    # Cut in the middle of the second clip: copying starts at the keyframe before.
    p.start, p.end = 3.5, 6
    P.settle(p)
    assert abs(p.begin - 3) < 0.1
    out = go(caps, p)
    every = [f for x in m for f in frames(x.path)]
    got = frames(out.path)
    # Pictures are stored out of order, so the last few before the cut may have a gap.
    assert got[:-3] == every[75:75 + len(got) - 3] and set(got) <= set(every[75:]) and abs(len(got) - 75) <= 3


def test_matching_clips_can_be_converted(caps, tmp_path):
    m = [clip(tmp_path / f"{c}.mp4", c) for c in ("red", "lime", "blue")]
    for enc in caps.encoders("h264"):
        p = plan(caps, m, "mkv", tmp_path)
        P.set_codec(caps, p.tracks[0], "h264", enc)
        p.start, p.end = 1, 5
        out = go(caps, p)
        assert abs(out.duration - 4) < 0.1 and [rgb(out.path, t) for t in (0.5, 2, 3.5)] == ["r", "g", "b"], enc


def test_different_clips(caps, tmp_path):
    m = [clip(tmp_path / "a.mp4", "red"),
         clip(tmp_path / "b.webm", "lime", "240x240", 30, video="libvpx-vp9 -cpu-used 8 -deadline realtime", audio="libopus"),
         clip(tmp_path / "c.mkv", "blue", "640x360", 60, audio=None),
         clip(tmp_path / "d.mp4", "red", extra=["-ar", "44100"])]
    for enc in caps.encoders("h264"):
        p = plan(caps, m, "mp4", tmp_path)
        P.set_codec(caps, p.tracks[0], "h264", enc)
        out = go(caps, p)
        v = of(out, "video")[0]
        assert (v.width, v.height, v.fps) == (320, 180, 25) and abs(out.duration - 8) < 0.1
        assert [rgb(out.path, t) for t in (1, 3, 5, 7)] == ["r", "g", "b", "r"], enc
        assert rgb(out.path, 3, "8:8:4:86") == "black"  # bars, not stretched
        assert [loud(out.path, t) for t in (1, 3, 5, 7)] == [True, True, False, True]
    p.start, p.end = 3, 7
    out = go(caps, p)
    assert abs(out.duration - 4) < 0.1 and [rgb(out.path, t) for t in (0.5, 2, 3.5)] == ["g", "b", "r"] and out.chapters == 3


def test_picture_and_sound_stay_together(caps, tmp_path):
    """Lengths that are no whole number of frames must not add up."""
    m = clip(tmp_path / "a.mp4", "red", fps="30000/1001", d=0.77)
    n = clip(tmp_path / "b.mp4", "blue", "160x90", fps=25, d=0.77)
    p = plan(caps, [m, n] * 20, "mkv", tmp_path)
    out = go(caps, p).path
    ends = [float(subprocess.run(["ffprobe", "-v", "error", "-select_streams", k, "-show_entries", "packet=pts_time", "-of", "csv=p=0", out],
                                 capture_output=True, text=True).stdout.split()[-1].strip(",")) for k in "va"]
    assert abs(ends[0] - ends[1]) < 0.06 and abs(ends[0] - p.duration) < 0.1


def test_trimmed_turned_and_hdr(caps, clips, tmp_path):
    a, b = clip(tmp_path / "a.mp4", "red", d=4), clip(tmp_path / "b.mp4", "lime")
    ff("-display_rotation", 90, "-i", tmp_path / "b.mp4", "-c", "copy", tmp_path / "turned.mp4")
    p = plan(caps, [Clip(a, 1, 2), b, probe(str(tmp_path / "turned.mp4")), probe(str(clips / "hdr.mkv"))], "mp4", tmp_path)
    assert "is trimmed" in p.media.why[0] and "hdr.mkv" in p.media.why[-1] and p.tracks[0].stream.hdr == ""
    out = go(caps, p)
    assert abs(out.duration - 9) < 0.1 and not of(out, "video")[0].hdr
    assert rgb(out.path, 4, "8:8:60:86") == "black" and rgb(out.path, 4) == "g"  # upright between bars
    assert not picture(p.media, p.media.streams[0], 6, 50).isNull()


def test_options_work_on_joined_files(caps, clips, tmp_path):
    m = [clip(tmp_path / "a.mp4", "red"), clip(tmp_path / "b.mp4", "lime", "160x90")]
    p = plan(caps, m, "mkv", tmp_path)
    s = probe(str(clips / "s.srt"))
    p.tracks.append(P.Track(s, s.streams[0], action="burn", auto=False))
    p.tracks[0].rate_mode, p.tracks[0].size_mb, p.tracks[0].encoder = "size", 0.3, "libx264"  # two passes
    p.tracks[0].resolution, p.tracks[0].auto = "90", False
    p.tracks[1].normalize = True
    P.add_duplicate(caps, p, p.tracks[1])
    out = go(caps, p)
    assert of(out, "video")[0].height == 90 and len(of(out, "audio")) == 2
    p.tracks[0].resolution = ""  # GPUs refuse tiny pictures
    for goal in P.GOALS:
        P.apply_goal(caps, p, goal)
        go(caps, p)
    p = plan(caps, m, "gif", tmp_path)
    assert abs(go(caps, p).duration - 4) < 0.1


def test_sound_only(caps, clips, tmp_path):
    ff("-f", "lavfi", "-i", "sine=d=2:r=44100", tmp_path / "x.mp3")
    song = probe(str(clips / "song.flac"))
    out = go(caps, plan(caps, [song, probe(str(tmp_path / "x.mp3"))], "mp3", tmp_path))
    assert abs(out.duration - 6) < 0.2
    with pytest.raises(JoinError, match="cannot follow"):
        join([Clip(song), Clip(probe(str(clips / "movie.mkv")))])
    with pytest.raises(JoinError, match="cannot follow"):
        join([Clip(song), Clip(probe(str(clips / "c.jpg")))])


def still(path, color, size):
    ff("-f", "lavfi", "-i", f"color={color}:s={size}", "-frames:v", 1, path)
    return probe(str(path))


def test_pictures_are_recognised(tmp_path):
    for ext in ("png", "jpg", "webp", "avif", "bmp", "tiff"):
        m = still(tmp_path / f"x.{ext}", "red", "200x100")
        assert m.still and not m.duration and not m.bitrate, ext
    assert not clip(tmp_path / "v.mp4", d=0.04).still


def test_pictures_between_videos(caps, tmp_path):
    a, b = still(tmp_path / "a.png", "red", "1001x701"), still(tmp_path / "b.jpg", "blue", "400x900")
    v = clip(tmp_path / "v.mp4", "lime")
    for enc in caps.encoders("h264"):
        p = plan(caps, [Clip(a, end=3), v, Clip(b, end=1.5)], "mp4", tmp_path)
        P.set_codec(caps, p.tracks[0], "h264", enc)
        out = go(caps, p)
        s = of(out, "video")[0]
        assert (s.width, s.height, s.fps) == (320, 180, 25) and abs(out.duration - 6.5) < 0.1  # the video decides
        assert [rgb(out.path, t) for t in (0.5, 2.8, 4, 6)] == ["r", "r", "g", "b"], enc
        assert [loud(out.path, t) for t in (1, 4, 5.5)] == [False, True, False]
    p.start, p.end = 1, 6  # starts inside a picture
    out = go(caps, p)
    assert abs(out.duration - 5) < 0.1 and [rgb(out.path, t) for t in (0.5, 3, 4.6)] == ["r", "g", "b"]
    assert not picture(p.media, p.media.streams[0], 2.5, 50).isNull()


def test_only_pictures(caps, tmp_path):
    a, b = still(tmp_path / "a.png", "red", "6000x4000"), still(tmp_path / "b.png", "blue", "400x900")
    p = plan(caps, [a, Clip(b, end=2)], "mp4", tmp_path)
    assert "sound" not in str(p.media.why) and p.duration == 7
    out = go(caps, p)
    s = of(out, "video")[0]
    assert (s.width, s.height) == (3240, 2160) and abs(out.duration - 7) < 0.1
    assert [rgb(out.path, t, "8:8:1600:1000") for t in (1, 6)] == ["r", "b"]


def test_differences_are_named(tmp_path):
    a = clip(tmp_path / "a.mp4")
    assert difference(a, clip(tmp_path / "b.mp4", "blue")) == ""
    assert difference(a, clip(tmp_path / "c.mp4", size="160x90")) == "is 160×90, not 320×180"
    assert "no sound" in difference(a, clip(tmp_path / "d.mp4", audio=None))
    assert "other settings" in difference(a, clip(tmp_path / "e.mp4", video="libx264 -preset slow"))


def test_join_on_the_command_line(caps, tmp_path):
    clip(tmp_path / "a.mp4")
    clip(tmp_path / "b.mp4", "blue")
    r = cli("--to", "mp4", "--join", "--out", tmp_path / "out", tmp_path / "b.mp4", tmp_path / "a.mp4")
    assert r.returncode == 0, r.stderr
    out = r.stdout.strip()
    assert os.path.basename(out) == "b (joined).mp4" and [rgb(out, t) for t in (1, 3)] == ["b", "r"]
