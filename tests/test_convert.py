"""End to end: every test really converts a file and reads the result."""
import os
import subprocess

import pytest

from transcode_everything import plan as P
from transcode_everything.formats import family
from transcode_everything.probe import parse_time, probe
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
    assert 0.2e6 < m.size < 0.62e6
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


def test_falls_back_when_the_gpu_cannot_decode(caps, clips, tmp_path, monkeypatch):
    if "h264_vaapi" not in caps.encoders("h264"):
        pytest.skip("needs VAAPI")
    subprocess.run(["ffmpeg", "-v", "error", "-i", clips / "av1.webm", "-c:v", "mpeg2video", "-c:a", "copy",
                    tmp_path / "old.mkv"], check=True)
    monkeypatch.setattr(type(caps), "decoder_for", lambda *a: "vaapi")  # a wrong promise: no MPEG-2 on this GPU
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
