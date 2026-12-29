import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from transcode_everything import caps as capsmod  # noqa: E402


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True, timeout=60)


def pgs(path):
    """A minimal Blu-ray image subtitle: a white block from 0.5 s to 3 s."""
    def seg(t, kind, body):
        return b"PG" + int(t * 90000).to_bytes(4, "big") + bytes(4) + bytes([kind]) + len(body).to_bytes(2, "big") + body

    def b2(n):
        return n.to_bytes(2, "big")
    w, h = 200, 40
    line = bytes([0, 0x80 | 0x40 | (w >> 8), w & 255, 1]) + b"\0\0"
    rle = line * h
    size = b2(640) + b2(360)
    ods = b2(0) + b"\0\xc0" + (len(rle) + 4).to_bytes(3, "big") + b2(w) + b2(h) + rle
    wds = b"\x01\0" + b2(220) + b2(280) + b2(w) + b2(h)
    pds = b"\0\0" + bytes([1, 235, 128, 128, 255])
    show = size + b"\x10" + b2(0) + b"\x80\0\0\x01" + b2(0) + b"\0\0" + b2(220) + b2(280)
    data = b"".join(seg(0.5, k, b) for k, b in ((0x16, show), (0x17, wds), (0x14, pds), (0x15, ods), (0x80, b"")))
    hide = size + b"\x10" + b2(1) + b"\0\0\0\0"
    data += seg(3, 0x16, hide) + seg(3, 0x17, wds) + seg(3, 0x80, b"")
    Path(path).write_bytes(data)


@pytest.fixture(scope="session")
def caps():
    return capsmod.cached() or capsmod.scan()


@pytest.fixture(scope="session")
def clips(tmp_path_factory):
    d = tmp_path_factory.mktemp("it's a [clip], 100%")  # awkward on purpose
    (d / "s.srt").write_text("1\n00:00:00,500 --> 00:00:03,500\nHELLO WORLD\n")
    pgs(d / "s.sup")
    ff("-f", "lavfi", "-i", "color=orange:s=200x200", "-frames:v", 1, d / "c.jpg")
    v = ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=4"]
    a = ["-f", "lavfi", "-i", "sine=d=4:r=48000"]
    ff(*v, *a, *a, "-i", d / "s.srt", "-i", d / "s.sup", "-map", 0, "-map", 1, "-map", 2, "-map", 3, "-map", 4,
       "-c:v", "libx264", "-preset", "ultrafast", "-c:a:0", "ac3", "-ac:a:0", 6, "-c:a:1", "libopus", "-c:s:0", "srt",
       "-c:s:1", "copy", "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=dan", "-attach", d / "c.jpg",
       "-metadata:s:t", "mimetype=image/jpeg", "-metadata:s:t", "filename=cover.jpg", d / "movie.mkv")
    ff(*v, "-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc",
       "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none:hdr10=1:max-cll=1000,400",
       d / "hdr.mkv")
    ff(*v, *a, "-c:v", "libsvtav1", "-preset", 12, "-c:a", "libopus", d / "av1.webm")
    ff("-f", "lavfi", "-i", "testsrc2=s=641x361:r=24:d=2", "-pix_fmt", "yuv444p", "-c:v", "ffv1", d / "odd.mkv")
    ff(*a, "-i", d / "c.jpg", "-map", 0, "-map", 1, "-c:a", "flac", "-c:v", "copy", "-disposition:v", "attached_pic",
       d / "song.flac")
    return d
