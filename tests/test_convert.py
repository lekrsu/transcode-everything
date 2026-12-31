"""End to end: every test really converts a file and reads the result."""
import os
import shutil
import subprocess

import pytest

from transcode_everything import plan as P
from transcode_everything.formats import family
from transcode_everything.probe import exact_time, guess_charset, media_files, parse_time, probe
from transcode_everything.runner import JobError, Runner, verify


def make(caps, path, cid, out, **video):
    p = P.new_plan(caps, probe(str(path)), caps.container(cid))
    p.out_dir = str(out)
    for t in p.tracks:
        if t.type == "video" and video:
            v = dict(video)
            P.set_codec(caps, t, v.pop("codec"), v.pop("encoder", ""))
            t.auto = False
            for k, x in v.items():
                setattr(t, k, x)
    return p


def go(caps, p, clean=True):
    r = Runner(caps, p).run()
    if clean:
        assert r.warnings == [], r.log
    assert not [f for f in os.listdir(p.out_dir) if ".part." in f]
    return probe(r.output)


def of(m, kind):
    return [s for s in m.streams if s.type == kind]


def yavg(path, crop, at=1):
    out = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", path, "-frames:v", "1", "-vf",
                          f"crop={crop},format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return sum(out) / len(out)


MATRIX = [("h264", "mp4"), ("hevc", "mp4"), ("hevc", "mkv"), ("av1", "mp4"), ("av1", "webm"), ("vp9", "webm"),
          ("prores", "mov"), ("dnxhd", "mov"), ("ffv1", "mkv"), ("mpeg4", "avi"), ("mpeg2video", "mpg"),
          ("h264", "ts"), ("vp8", "webm")]


@pytest.mark.parametrize("src", ["movie.mkv", "av1.webm", "hdr.mkv"])
@pytest.mark.parametrize("codec,cid", MATRIX)
def test_every_encoder(caps, clips, tmp_path, codec, cid, src):
    from transcode_everything.caps import learn_container
    learn_container(caps, caps.container(cid))
    for enc in caps.encoders(codec):
        if enc in ("prores_aw", "libaom-av1", "librav1e"):
            continue
        m = go(caps, make(caps, clips / src, cid, tmp_path, codec=codec, encoder=enc))
        v = of(m, "video")[0]
        assert (v.codec, v.width, v.height) == (codec, 640, 360), enc
        if codec == "hevc" and cid == "mp4":
            assert v.raw["codec_tag_string"] == "hvc1"
        if src == "hdr.mkv":  # HDR stays with 10 bits and is converted with 8
            assert bool(v.hdr) == (v.depth >= 10), (enc, v.hdr, v.depth)


def test_remux_keeps_everything(caps, clips, tmp_path):
    p = make(caps, clips / "movie.mkv", "mkv", tmp_path)
    assert {t.action for t in p.tracks} == {"copy"}
    m = go(caps, p)
    assert [s.codec for s in m.streams] == ["h264", "ac3", "opus", "subrip", "hdmv_pgs_subtitle", "mjpeg"]
    assert of(m, "cover") and [s.lang for s in of(m, "audio")] == ["eng", "dan"]


def test_containers_decide(caps, clips, tmp_path):
    p = make(caps, clips / "movie.mkv", "webm", tmp_path)
    got = {t.stream.codec: (t.action, t.codec) for t in p.tracks}
    assert got["opus"][0] == "copy" and got["ac3"] == ("encode", "opus")
    assert got["h264"][0] == "encode" and got["hdmv_pgs_subtitle"][0] == "drop"
    assert [s.codec for s in go(caps, p).streams][1:] == ["opus", "opus", "webvtt"]


@pytest.mark.parametrize("goal", list(P.GOALS))
@pytest.mark.parametrize("src", ["movie.mkv", "hdr.mkv"])
def test_goals(caps, clips, tmp_path, goal, src):
    p = make(caps, clips / src, "mkv", tmp_path)
    if goal == "audio" and src == "hdr.mkv":
        P.apply_goal(caps, p, goal)
        with pytest.raises(P.PlanError):
            P.check(caps, p)
        return
    P.apply_goal(caps, p, goal)
    m = go(caps, p)
    if goal == "compatible":
        assert of(m, "video")[0].codec == "h264" and not of(m, "video")[0].hdr


@pytest.mark.parametrize("cid", ["mp3", "m4a", "opus", "flac", "wav", "ogg", "ac3", "wma", "aiff", "mka", "dts", "caf"])
@pytest.mark.parametrize("src", ["movie.mkv", "song.flac"])
def test_audio(caps, clips, tmp_path, cid, src):
    from transcode_everything.caps import learn_container
    learn_container(caps, caps.container(cid))
    m = go(caps, make(caps, clips / src, cid, tmp_path))
    assert of(m, "audio") and not of(m, "video")
    if src == "song.flac" and cid in ("mp3", "m4a", "mka", "flac"):
        assert of(m, "cover")


@pytest.mark.parametrize("cid", ["gif", "webp-anim", "apng", "png", "jpg", "webp", "avif", "jxl", "tiff", "bmp"])
@pytest.mark.parametrize("src", ["movie.mkv", "hdr.mkv", "odd.mkv"])
def test_pictures(caps, clips, tmp_path, cid, src):
    if cid == "webp-anim" and cid not in [c.id for c in caps.containers()]:
        pytest.skip("this FFmpeg cannot read animated WebP back, so the app does not offer it")
    assert of(go(caps, make(caps, clips / src, cid, tmp_path)), "video")


@pytest.mark.parametrize("cid", ["srt", "ass", "vtt"])
def test_subtitles_out(caps, clips, tmp_path, cid):
    p = make(caps, clips / "movie.mkv", cid, tmp_path)
    assert "HELLO WORLD" in open(Runner(caps, p).run().output).read()


@pytest.mark.parametrize("encoder", ["", "libx264"])
@pytest.mark.parametrize("which", ["subrip", "hdmv_pgs_subtitle"])
@pytest.mark.parametrize("start", [None, 1.0])
def test_burn_in(caps, clips, tmp_path, which, encoder, start):
    area = "200:40:220:280" if which != "subrip" else "140:24:250:326"
    values = []
    for burn in (False, True):
        p = make(caps, clips / "movie.mkv", "mp4", tmp_path, codec="h264", encoder=encoder)
        p.start = start
        for t in p.tracks:
            if t.type == "subtitle":
                t.auto, t.action = False, "burn" if burn and t.stream.codec == which else "drop"
        r = Runner(caps, p).run()
        values.append(yavg(r.output, area, 0.5))
    assert abs(values[1] - values[0]) > 5, values


@pytest.mark.parametrize("encoder", ["libx264", "libx265", "libvpx-vp9", "libsvtav1", "h264_vaapi"])
def test_target_size(caps, clips, tmp_path, encoder):
    codec = caps.encoder(encoder)["codec"]
    if encoder not in caps.encoders(codec):
        pytest.skip("not on this machine")
    p = make(caps, clips / "av1.webm", "mkv", tmp_path, codec=codec, encoder=encoder, rate_mode="size", size_mb=0.5)
    m = go(caps, p)
    # Short clips are hard to hit, above all for SVT-AV1 before version 3.
    assert 0.2e6 < m.size < {"libsvtav1": 0.85e6, "libvpx-vp9": 0.66e6}.get(encoder, 0.62e6)
    p.tracks[0].size_mb = 0.01
    with pytest.raises(P.PlanError, match="too small"):
        P.check(caps, p)


@pytest.mark.parametrize("encoder", ["h264_vaapi", "libx264"])
def test_picture_options(caps, clips, tmp_path, encoder):
    if encoder not in caps.encoders("h264"):
        pytest.skip("not on this machine")
    def size(**kw):
        v = of(go(caps, make(caps, clips / "movie.mkv", "mp4", tmp_path, codec="h264", encoder=encoder, **kw)), "video")[0]
        return v.width, v.height, round(v.fps)
    assert size(resolution="180") == (320, 180, 24)
    assert size(rotate=90, resolution="180") == (180, 320, 24)
    assert size(crop="640:270:0:45", fps="12") == (640, 270, 12)
    assert size(deinterlace=True, rate_mode="lossless")[:2] == (640, 360)


def test_odd_size_and_chroma(caps, clips, tmp_path):
    for enc in caps.encoders("h264") + caps.encoders("av1")[:1]:
        m = go(caps, make(caps, clips / "odd.mkv", "mkv", tmp_path, codec=caps.encoder(enc)["codec"], encoder=enc))
        assert (m.streams[0].width, m.streams[0].height, m.streams[0].pix_fmt) == (640, 360, "yuv420p"), enc


def test_trim_and_audio_options(caps, clips, tmp_path):
    p = make(caps, clips / "movie.mkv", "mp4", tmp_path, codec="h264")
    p.start, p.end = 1.0, 3.0
    a = [t for t in p.tracks if t.type == "audio"]
    P.set_codec(caps, a[0], "aac")
    a[0].auto, a[0].channels, a[0].normalize, a[0].lang, a[0].title = False, 2, True, "swe", "Söt; 'x'"
    m = go(caps, p)
    s = of(m, "audio")[0]
    assert abs(m.duration - 2) < 0.2 and (s.channels, s.lang, s.codec) == (2, "swe", "aac")


def frames(path):
    """A fingerprint per picture, to see exactly which source frames a cut kept."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough", "-f",
                          "framemd5", "-"], capture_output=True, check=True, text=True).stdout
    return [x.split(",")[-1].strip() for x in out.splitlines() if x[0] != "#"]


@pytest.mark.parametrize("src,out,video", [
    ("mkv", "mkv", "libx264 -bf 3"), ("mkv", "mp4", "libx264 -bf 3"), ("mp4", "mp4", "libx264 -bf 3"),
    ("mp4", "mkv", "libx264 -bf 0"), ("ts", "ts", "libx264 -bf 3"), ("ts", "mp4", "libx264 -bf 3"),
    ("mkv", "mkv", "libx265 -bf 3 -x265-params log-level=none:open-gop=0"), ("avi", "avi", "mpeg4 -bf 2"),
    ("mkv", "mov", "prores_ks"), ("flv", "flv", "libx264 -bf 3")])
def test_cut_without_encoding(caps, tmp_path, src, out, video):
    from transcode_everything.caps import learn_container
    for c in (src, out):
        learn_container(caps, caps.container(c))
    clip = tmp_path / f"src.{src}"
    sound = "mp2" if src == "avi" else "aac"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=10", "-f", "lavfi", "-i",
                    "sine=d=10:r=48000", "-pix_fmt", "yuv422p10le" if "prores" in video else "yuv420p", "-c:v",
                    *video.split(), "-g", "48", "-sc_threshold", "0", "-c:a", sound, clip], check=True)
    whole = frames(clip)
    shown = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=best_effort_timestamp_time",
                            "-of", "csv=p=0", clip], capture_output=True, check=True, text=True).stdout.split()
    shown = [float(x.strip(",")) - probe(str(clip)).first for x in shown]
    for start in (5.0, 4.05):  # far from a keyframe, and just after one
        p = make(caps, clip, out, tmp_path)
        P.set_no_encode(caps, p, True)
        p.start, p.end = start, 8.0
        assert {t.action for t in p.tracks} == {"copy"} and p.container.id == out
        P.settle(p)
        p.start = p.begin if start < 5 else start  # exactly on one
        P.settle(p)
        # Depending on the FFmpeg version, the picture starts with the sound or 21 ms later.
        first = max(i for i in range(0, len(shown), 1 if "prores" in video else 48) if shown[i] <= p.start + 0.001)
        assert abs(p.begin - first / 24) < 0.1, p.begin
        r = Runner(caps, p).run()
        assert r.warnings == [], r.log
        got = frames(r.output)
        assert whole.index(got[0]) == first, (start, whole.index(got[0]))
        assert abs(whole.index(got[-1]) - 191) <= 6 and probe(r.output).streams[0].codec == p.tracks[0].stream.codec
        at = [float(s.raw.get("start_time", 0)) for s in probe(r.output).streams]
        assert abs(at[0] - at[1]) < 0.25, at


def test_no_encode_picks_a_format_and_can_be_undone(caps, clips, tmp_path):
    p = make(caps, clips / "movie.mkv", "webm", tmp_path, codec="av1", quality=40)
    was = [(t.action, t.codec, t.quality) for t in p.tracks]
    P.set_no_encode(caps, p, True)
    assert p.container.id == "mkv" and {t.action for t in p.tracks} == {"copy"}
    p.container = caps.container("webm")
    P.autofit(caps, p)
    assert "encode" not in {t.action for t in p.tracks}
    with pytest.raises(P.PlanError, match="without re-encoding"):
        P.check(caps, p)
    P.set_no_encode(caps, p, False)
    assert p.container.id == "webm" and [(t.action, t.codec, t.quality) for t in p.tracks] == was


def test_second_file_can_add_tracks(caps, clips, tmp_path):
    p = make(caps, clips / "av1.webm", "mkv", tmp_path)
    extra = probe(str(clips / "song.flac"))
    p.tracks += [P.Track(extra, s) for s in extra.streams]
    P.autofit(caps, p)
    assert [s.codec for s in go(caps, p).streams] == ["av1", "opus", "flac", "mjpeg"]


def test_never_overwrites_the_source(caps, clips, tmp_path):
    ff = tmp_path / "a.mkv"
    ff.write_bytes((clips / "av1.webm").read_bytes())
    before = ff.read_bytes()
    r = Runner(caps, make(caps, ff, "mkv", tmp_path)).run()
    assert r.output.endswith("a (1).mkv") and ff.read_bytes() == before


def test_corrupt_output_is_noticed(caps, clips, tmp_path):
    if "hevc_vaapi" not in caps.encoders("hevc"):
        pytest.skip("needs VAAPI HEVC")
    if next(g["vendor"] for g in caps.d["gpus"] if g["path"] == caps.device) != "AMD":
        pytest.skip("only AMD's driver writes other headers than FFmpeg announces")
    p = make(caps, clips / "movie.mkv", "mp4", tmp_path, codec="hevc", encoder="hevc_vaapi")
    job = P.build(caps, p, str(tmp_path))
    cmd = job.commands[-1][1]
    i = cmd.index("extract_extradata")
    subprocess.run(cmd[:i - 1] + cmd[i + 1:], check=True, capture_output=True)  # the known green-video mistake
    assert verify(p, job.temp)


def test_bad_options_fail_cleanly(caps, clips, tmp_path):
    p = make(caps, clips / "av1.webm", "mkv", tmp_path)
    p.extra = "-no_such_option 1"
    with pytest.raises(JobError) as e:
        Runner(caps, p).run()
    assert "no_such_option" in str(e.value) and os.listdir(tmp_path) == []


def test_copy_settings(caps, clips, tmp_path):
    a = make(caps, clips / "movie.mkv", "mp4", tmp_path, codec="hevc", quality=30)
    b = make(caps, clips / "av1.webm", "mkv", tmp_path)
    P.copy_settings(caps, a, b)
    assert b.container.id == "mp4" and (b.tracks[0].codec, b.tracks[0].quality) == ("hevc", 30)
    go(caps, b)


def test_quick_choices_do_not_leak_into_each_other(caps, clips, tmp_path):
    p = make(caps, clips / "movie.mkv", "mkv", tmp_path)
    P.apply_goal(caps, p, "compatible")
    P.apply_goal(caps, p, "small")
    assert [s.channels for s in of(go(caps, p), "audio")] == [6, 1]


def test_parse_time():
    assert parse_time("1:02:03.5") == 3723.5 and parse_time("90") == 90 and parse_time(" ") is None
    for bad in ("abc", "1:2:3:4", "-5"):
        with pytest.raises(ValueError):
            parse_time(bad)


def test_exact_time():
    assert [exact_time(x) for x in (3723.512, 90, 1.5, 59.9996)] == ["1:02:03.512", "1:30", "0:01.5", "1:00"]
    assert parse_time(exact_time(12345.678)) == 12345.678


def test_falls_back_when_the_gpu_cannot_decode(caps, clips, tmp_path, monkeypatch):
    if "h264_vaapi" not in caps.encoders("h264"):
        pytest.skip("needs VAAPI")
    subprocess.run(["ffmpeg", "-v", "error", "-i", clips / "av1.webm", "-c:v", "ffv1", "-c:a", "copy",
                    tmp_path / "old.mkv"], check=True)
    monkeypatch.setattr(type(caps), "decoder_for", lambda *a: "vaapi")  # a wrong promise: no GPU does FFV1 this way
    r = Runner(caps, make(caps, tmp_path / "old.mkv", "mp4", tmp_path, codec="h264", encoder="h264_vaapi")).run()
    assert probe(r.output).streams[0].codec == "h264" and "CPU did" in r.warnings[0]


def test_black_bars(caps, tmp_path):
    from transcode_everything.probe import detect_crop
    for name, vf in (("bars", "pad=640:360:0:46"), ("full", "scale=640:360")):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x268:d=3", "-vf", vf, "-c:v",
                        "ffv1", tmp_path / f"{name}.mkv"], check=True)
    m = [probe(str(tmp_path / f"{n}.mkv")) for n in ("bars", "full")]
    assert [detect_crop(x, x.streams[0]) for x in m] == ["640:268:0:46", ""]


def test_families():
    assert family("hevc_vaapi") == "vaapi" and family("prores_ks_vulkan") == "vulkan" and family("libx264") == ""


def test_only_one_default_track(caps, clips, tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-i", clips / "movie.mkv", "-map", "0:v", "-map", "0:a", "-c", "copy",
                    "-disposition:a:0", "default+hearing_impaired", "-disposition:a:1", "0", tmp_path / "in.mkv"], check=True)
    p = make(caps, tmp_path / "in.mkv", "mkv", tmp_path)
    P.set_default(p, [t for t in p.tracks if t.type == "audio"][1], True)
    a = of(go(caps, p), "audio")
    assert [s.default for s in a] == [False, True] and a[0].raw["disposition"]["hearing_impaired"]


LINE = "Blåbærgrød på øen"


@pytest.mark.parametrize("cid", ["srt", "vtt", "mkv"])
def test_old_subtitle_encodings(caps, clips, tmp_path, cid):
    f = tmp_path / "old.srt"
    f.write_bytes(f"1\n00:00:00,000 --> 00:00:02,000\n{LINE}\n".encode("cp1252"))
    p = make(caps, clips / "av1.webm" if cid == "mkv" else f, cid, tmp_path)
    if cid == "mkv":  # added to a video, copied and not converted
        m = probe(str(f))
        p.tracks += [P.Track(m, s) for s in m.streams]
        P.autofit(caps, p)
    assert "Western European" in P.check(caps, p)[0]
    out = go(caps, p).path
    text = subprocess.run(["ffmpeg", "-v", "error", "-i", out, "-f", "srt", "-"], capture_output=True, check=True).stdout
    assert LINE in text.decode()


def test_guess_charset():
    word = "Привет, как дела"
    assert [guess_charset(x) for x in (LINE.encode(), LINE.encode("cp1252"), word.encode("cp1251"), word.encode("utf-16"))] \
        == ["", "cp1252", "cp1251", ""]


def test_deinterlace_keeps_the_frame_rate(caps, tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=2", "-vf", "setfield=tff",
                    "-c:v", "libx264", "-flags", "+ildct+ilme", "-x264opts", "tff=1", tmp_path / "in.mkv"], check=True)
    for smooth, fps in ((False, 25), (True, 50)):
        p = make(caps, tmp_path / "in.mkv", "mkv", tmp_path, codec="h264", smooth=smooth)
        assert p.tracks[0].deinterlace and of(go(caps, p), "video")[0].fps == fps


def test_folders(tmp_path):
    for n in ("a.mkv", "b.jpg", "c.srt", "d.ass", "e.sub", "e.idx", "notes.txt", ".hidden.mkv", "music/x.mp3", "music/cover.jpg"):
        (tmp_path / n).parent.mkdir(exist_ok=True)
        (tmp_path / n).write_text("x")
    (tmp_path / "code.ts").write_text("let a = 1")
    (tmp_path / "tv.ts").write_bytes(b"G" + bytes(187))
    got = [os.path.relpath(f, tmp_path) for f in media_files([str(tmp_path)])]
    assert got == ["a.mkv", "b.jpg", "c.srt", "d.ass", "e.idx", "tv.ts", "music/x.mp3"]


def test_sizes_never_enlarge(caps, clips, tmp_path):
    for enc in caps.encoders("h264"):
        for src, res, size in (("movie.mkv", "1080", (640, 360)), ("odd.mkv", "1080", (640, 360)), ("movie.mkv", "1280x720", (1280, 720))):
            v = of(go(caps, make(caps, clips / src, "mkv", tmp_path, codec="h264", encoder=enc, resolution=res)), "video")[0]
            assert (v.width, v.height) == size, (enc, src, res)
    with pytest.raises(P.PlanError, match="not a size"):
        P.check(caps, make(caps, clips / "movie.mkv", "mkv", tmp_path, codec="h264", resolution="1280x"))


def test_track_twice(caps, clips, tmp_path):
    p = make(caps, clips / "movie.mkv", "mkv", tmp_path)
    P.add_duplicate(caps, p, next(t for t in p.tracks if t.type == "audio"))
    twin = next(t for t in p.tracks if t.duplicate)
    P.set_codec(caps, twin, "aac")
    twin.auto, twin.channels = False, 2
    other = make(caps, clips / "movie.mkv", "mp4", tmp_path)
    P.copy_settings(caps, p, other)
    P.copy_settings(caps, p, other)  # again: no pile of copies
    for x in (p, other):
        assert [(s.codec, s.channels) for s in of(go(caps, x), "audio")] == [("ac3", 6), ("aac", 2), ("opus", 1)]
    P.apply_goal(caps, p, "compatible")
    assert len([t for t in p.tracks if t.type == "audio"]) == 2


def test_sample(caps, tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=60", "-c:v", "libx264", "-g", "20",
                    tmp_path / "long.mkv"], check=True)
    for kw in ({}, {"codec": "h264"}, {"codec": "h264", "rate_mode": "size", "size_mb": 6}):
        p = make(caps, tmp_path / "long.mkv", "mkv", tmp_path, **kw)
        s = P.sample_plan(p, str(tmp_path / "sample"))
        r = Runner(caps, s).run()
        assert P.can_sample(p) and r.warnings == [] and abs(probe(r.output).duration - 20) < 2.2
        assert p.start is None and s.start == 20
    assert 1e6 < r.size < 2.6e6


def cli(*args):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return subprocess.run([os.path.join(root, "transcode-everything"), *map(str, args)], capture_output=True, text=True, timeout=90)


def test_command_line(caps, clips, tmp_path):
    r = cli("--to", "mkv", "--video", "x264", "--audio", "opus", "--resolution", "180p", "--quality", 30, "--end", 2,
            "--out", tmp_path / "new", clips / "movie.mkv")
    assert r.returncode == 0, r.stderr
    m = probe(r.stdout.strip())
    assert (m.streams[0].codec, m.streams[0].height) == ("h264", 180) and {s.codec for s in of(m, "audio")} == {"opus"}
    assert abs(m.duration - 2) < 0.2 and os.path.dirname(m.path) == str(tmp_path / "new")
    r = cli("--preset", "audio", "--out", tmp_path, clips / "song.flac", clips / "missing.mkv")
    assert r.returncode == 1 and "missing.mkv" in r.stderr and probe(r.stdout.strip()).streams[0].codec in ("aac", "alac")
    for bad, why in ((("--to", "nope"), "Unknown format"), (("--video", "av1"), "needs --to"), (("--to", "mkv", "--quality", "5"), "is copied"),
                     (("--to", "mkv", "--video", "zzz"), "No working"), (("--to", "mkv", "--start", "abc"), "not a time")):
        r = cli(*bad, "--out", tmp_path, clips / "movie.mkv")
        assert r.returncode and why in r.stderr and "Traceback" not in r.stderr, r.stderr


def test_command_line_stops_cleanly(caps, clips, tmp_path):
    import signal
    import time
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for sig in (signal.SIGINT, signal.SIGTERM):
        p = subprocess.Popen([os.path.join(root, "transcode-everything"), "--to", "mkv", "--video", "libaom-av1", "--resolution", "3840x2160",
                              "--out", str(tmp_path), str(clips / "movie.mkv")], stderr=subprocess.PIPE, text=True)
        end = time.time() + 20
        while not os.listdir(tmp_path) and time.time() < end:
            time.sleep(0.05)
        assert os.listdir(tmp_path)
        p.send_signal(sig)
        assert p.wait(10) == 130 and os.listdir(tmp_path) == []


def test_awake():
    if not shutil.which("systemd-inhibit"):
        pytest.skip("needs systemd")
    import time
    from transcode_everything.desktop import Awake

    def held():
        return "Transcode Everything" in subprocess.run(["systemd-inhibit", "--list"], capture_output=True, text=True).stdout
    if held():
        pytest.skip("the app is converting something")
    a = Awake()
    a.hold(True)
    end = time.time() + 5
    while not held() and time.time() < end:
        time.sleep(0.05)
    assert held()
    a.hold(False)
    assert not held()


def test_copied_sound_starts_with_the_picture(caps, tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=8", "-f", "lavfi", "-i", "sine=d=8", "-c:v",
                    "libx264", "-g", "250", "-c:a", "aac", tmp_path / "in.mkv"], check=True)
    for cid in ("mkv", "mp4"):
        p = make(caps, tmp_path / "in.mkv", cid, tmp_path, codec="h264")
        p.start, p.end = 5, 7
        assert [t.action for t in p.tracks] == ["encode", "copy"]
        m = go(caps, p)
        assert abs(m.duration - 2) < 0.1 and all(abs(float(s.raw["start_time"])) < 0.06 for s in m.streams), cid
