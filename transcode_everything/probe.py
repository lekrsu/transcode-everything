"""Read what is inside a file."""
from __future__ import annotations

import json
import mimetypes
import os
import re
from dataclasses import dataclass, field
from fractions import Fraction

from .caps import run
from .formats import BITMAP_SUBS, codec_name


@dataclass
class Stream:
    index: int
    type: str  # video | audio | subtitle | cover | attachment | data
    codec: str
    raw: dict = field(repr=False, default_factory=dict)
    type_index: int = 0  # position among streams of FFmpeg's own type
    profile: str = ""
    lang: str = ""
    title: str = ""
    default: bool = False
    forced: bool = False
    bitrate: int = 0
    width: int = 0
    height: int = 0
    fps: float = 0
    pix_fmt: str = ""
    depth: int = 8
    hdr: str = ""  # "", HDR10, HLG, Dolby Vision ...
    interlaced: bool = False
    rotation: int = 0
    channels: int = 0
    layout: str = ""
    rate: int = 0

    @property
    def bitmap(self) -> bool:
        return self.codec in BITMAP_SUBS

    def describe(self) -> str:
        bits = [codec_name(self.codec)]
        if self.type in ("video", "cover"):
            bits.append(f"{self.width}×{self.height}")
        if self.type == "video":
            if self.fps:
                bits.append(f"{self.fps:.5g} fps")
            bits.append(f"{self.depth}-bit")
            chroma = re.search(r"4[24][024]", self.pix_fmt)
            if chroma and chroma[0] != "420":
                bits.append(":".join(chroma[0]))
            if self.hdr:
                bits.append(self.hdr)
            if self.interlaced:
                bits.append("interlaced")
        if self.type == "audio":
            if self.profile.startswith("DTS") or "Atmos" in self.profile:
                bits[0] = self.profile
            bits.append(self.layout.replace("(side)", "") or f"{self.channels} ch")
            bits.append(f"{self.rate / 1000:g} kHz")
        if self.bitrate:
            bits.append(human_rate(self.bitrate))
        return " · ".join(bits)


@dataclass
class Media:
    path: str
    format: str
    duration: float
    size: int
    bitrate: int
    streams: list
    chapters: int = 0
    first: float = 0  # timestamp the file starts at; all other times count from here
    charset: str = ""  # text encoding of a subtitle file that is not Unicode
    clips: list = field(default_factory=list)  # for joined files, see join.py; path is then the first one's
    why: list = field(default_factory=list)  # why the clips have to be converted
    still: bool = False  # a picture

    @property
    def name(self) -> str:
        return self.format if self.clips else os.path.basename(self.path)

    @property
    def mixed(self) -> bool:
        return bool(self.why)

    @property
    def key(self):
        return tuple((c.media.path, c.start, c.stop) for c in self.clips) or self.path

    def at(self, stream: Stream, t: float) -> tuple:
        """The real file, track and time behind a moment, which only differ for joined files."""
        if self.still:
            return self, stream, 0
        for i, c in enumerate(self.clips):
            if t < c.length or i == len(self.clips) - 1:
                own = [s for s in c.media.streams if s.type == stream.type]
                same = own[0] if self.mixed else next(s for s in c.media.streams if s.index == stream.index)
                return c.media.at(same, min(c.start + t, c.stop))
            t -= c.length
        return self, stream, t

    def describe(self) -> str:
        bits = [self.format]
        if self.duration:
            bits.append(human_time(self.duration))
        bits.append(human_size(self.size))
        if self.bitrate:
            bits.append(human_rate(self.bitrate))
        if self.chapters:
            bits.append(f"{self.chapters} chapters")
        return " · ".join(bits)


def human_size(n: float) -> str:
    for unit in ("B", "kB", "MB", "GB"):
        if abs(n) < 1000:
            return f"{n:.3g} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1000
    return f"{n:.3g} TB"


def human_rate(bps: float) -> str:
    return f"{bps / 1e6:.3g} Mb/s" if bps >= 1e6 else f"{bps / 1e3:.0f} kb/s"


def human_time(s: float) -> str:
    s = int(s + 0.5)
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def exact_time(s: float) -> str:
    """Like human_time, but to the millisecond, so that parse_time gives the same time back."""
    ms = round(s * 1000)
    text = human_time(ms // 1000)
    return text + f".{ms % 1000:03}".rstrip("0") if ms % 1000 else text


def parse_time(text: str) -> float | None:
    """'1:02:03.5', '62:03' or '90' to seconds. None when empty, ValueError when wrong."""
    text = text.strip()
    if not text:
        return None
    if not re.fullmatch(r"(\d+:){0,2}\d+([.,]\d+)?", text):
        raise ValueError(f"“{text}” is not a time. Use h:mm:ss or seconds.")
    total = 0.0
    for part in text.replace(",", ".").split(":"):
        total = total * 60 + float(part)
    return total


CHARSETS = [("cp1252", "Western European"), ("cp1250", "Central European"), ("cp1251", "Cyrillic"), ("koi8_r", "Cyrillic (KOI8-R)"),
            ("cp1253", "Greek"), ("cp1254", "Turkish"), ("cp1255", "Hebrew"), ("cp1256", "Arabic"), ("cp1257", "Baltic"),
            ("cp1258", "Vietnamese"), ("cp874", "Thai"), ("gb18030", "Chinese, simplified"), ("big5", "Chinese, traditional"),
            ("shift_jis", "Japanese"), ("cp949", "Korean")]


def guess_charset(data: bytes) -> str:
    """'' for Unicode, which FFmpeg reads by itself, else a guess the user can change."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return ""
    try:
        data.decode("utf-8")
        return ""
    except UnicodeDecodeError:
        pass
    # Accents are rare in Latin text. When most letters are not ASCII it is another script.
    high, low = sum(b > 0xBF for b in data), len(re.findall(rb"[A-Za-z]", data))
    return "cp1251" if high > low else "cp1252"


SUBTITLE_FILES = {".srt", ".ass", ".ssa", ".vtt", ".sup", ".sub", ".idx"}


def media_files(paths: list) -> list:
    """Replace folders by the media files in them. Files that were named are always kept."""
    found = []
    for p in paths:
        if not os.path.isdir(p):
            found.append(p)
            continue
        for base, dirs, names in os.walk(p):
            dirs.sort()
            kinds = {n: _file_kind(os.path.join(base, n)) for n in sorted(names) if not n.startswith(".")}
            for n, kind in kinds.items():
                stem = os.path.splitext(n)[0]
                cover = kind == "image" and stem.lower() in ("cover", "folder", "front") and "audio" in kinds.values()
                pair = n.lower().endswith(".sub") and {stem + ".idx", stem + ".IDX"} & kinds.keys()  # read through the .idx
                if kind and not cover and not pair:
                    found.append(os.path.join(base, n))
    return found


def _file_kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in SUBTITLE_FILES:
        return "subtitle"
    if ext in (".ts", ".mts", ".m2ts"):  # .ts is also TypeScript
        try:
            with open(path, "rb") as f:
                head = f.read(5)
        except OSError:
            return ""
        return "video" if head[:1] == b"G" or head[4:] == b"G" else ""
    kind = mimetypes.guess_type(path)[0] or ""
    return kind.split("/")[0] if kind.startswith(("video/", "audio/", "image/")) and "svg" not in kind else ""


def _int(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _hdr(s: dict) -> str:
    kinds = [d.get("side_data_type", "") for d in s.get("side_data_list", [])]
    if any("DOVI" in k for k in kinds):
        return "Dolby Vision"
    trc = s.get("color_transfer")
    return {"smpte2084": "HDR10", "arib-std-b67": "HLG"}.get(trc, "")


def _depth(s: dict) -> int:
    n = _int(s.get("bits_per_raw_sample"))
    m = re.search(r"(?:p|gray|x2rgb|gbrp)(9|10|12|14|16)(?:le|be|$)", s.get("pix_fmt", ""))
    return int(m[1]) if m else (n if n in (9, 10, 12, 14, 16) and s.get("codec_type") != "video" else 8)


def probe(path: str) -> Media:
    # "file:" keeps names such as "a:b.mkv" from being read as a protocol.
    ok, out, err = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-show_chapters", "-show_data_hash", "md5", "-of", "json",
                        "file:" + path], timeout=60)
    try:
        data = json.loads(out)
    except ValueError:
        data = {}
    if not ok or not data.get("streams"):
        detail = err.strip().splitlines()
        raise ValueError(detail[-1].split(": ")[-1] if detail else "No audio, video or subtitles found")
    fmt, streams, counts = data["format"], [], {}
    for s in data["streams"]:
        kind = s.get("codec_type", "data")
        disp, tags = s.get("disposition", {}), {k.lower(): v for k, v in s.get("tags", {}).items()}
        ti = counts.get(kind, 0)
        counts[kind] = ti + 1
        st = Stream(s["index"], kind, s.get("codec_name", ""), s, ti, s.get("profile", "") or "",
                    tags.get("language", ""), tags.get("title", ""), bool(disp.get("default")),
                    bool(disp.get("forced")), _int(s.get("bit_rate") or tags.get("bps") or tags.get("bps-eng")))
        if st.lang == "und":
            st.lang = ""
        if kind == "video":
            st.type = "cover" if disp.get("attached_pic") else "video"
            st.width, st.height = _int(s.get("width")), _int(s.get("height"))
            st.pix_fmt, st.depth, st.hdr = s.get("pix_fmt", ""), _depth(s), _hdr(s)
            for key in ("avg_frame_rate", "r_frame_rate"):
                try:
                    st.fps = st.fps or float(Fraction(s.get(key, "0")))
                except (ZeroDivisionError, ValueError):
                    pass
            st.interlaced = s.get("field_order", "progressive") in ("tt", "bb", "tb", "bt")
            for d in s.get("side_data_list", []):
                if "rotation" in d:
                    st.rotation = _int(d["rotation"]) % 360
        elif kind == "audio":
            st.channels, st.rate = _int(s.get("channels")), _int(s.get("sample_rate"))
            st.layout = s.get("channel_layout", "")
        streams.append(st)
    size = _int(fmt.get("size")) or os.path.getsize(path)
    names = {"matroska,webm": "MKV / WebM", "mov,mp4,m4a,3gp,3g2,mj2": "MP4 / MOV", "mpegts": "MPEG-TS"}
    duration = float(fmt.get("duration") or 0)
    video = [s for s in streams if s.type == "video"]
    # FFmpeg calls some pictures a video of one frame, with a length and a frame rate.
    kind = fmt["format_name"]
    still = bool(video) and len(video) == len(streams) and (
        kind == "image2" or kind.endswith("_pipe") or not duration
        and fmt.get("tags", {}).get("major_brand") in ("avif", "heic", "heix", "mif1"))
    if still:
        duration = 0.0
        for s in video:
            s.fps, s.bitrate = 0, 0
        names[kind] = {"mjpeg": "JPEG", "av1": "AVIF", "hevc": "HEIC"}.get(video[0].codec, codec_name(video[0].codec))
    # MKV rarely stores bitrates; with one video track the rest of the file is the video.
    if len(video) == 1 and not video[0].bitrate and duration:
        rest = sum(s.bitrate for s in streams)
        video[0].bitrate = max(0, _int(fmt.get("bit_rate")) - rest)
    charset = ""
    if all(s.type == "subtitle" and not s.bitmap for s in streams) and size < 50_000_000:
        with open(path, "rb") as f:
            charset = guess_charset(f.read())
    return Media(path, names.get(kind, kind.split(",")[0].upper()), duration, size, 0 if still else _int(fmt.get("bit_rate")),
                 streams, len(data.get("chapters", [])), float(fmt.get("start_time") or 0), charset, still=still)


def keyframe_before(media: Media, stream: Stream, at: float) -> float | None:
    """The last point at or before `at` where this video can be cut without converting it."""
    if media.clips:
        real, own, local = media.at(stream, at)
        found = keyframe_before(real, own, local)
        return None if found is None else max(0.0, at - local + found)
    target = at + media.first
    # Reading starts near the wanted time, so this is quick in huge files too. Some formats land
    # after the keyframe, or have them far apart; then look further back.
    for back in (0, 5, 30, 120, None):
        begin = "" if back is None or target - back <= media.first else f"{target - back:.6f}"
        _, out, _ = run(["ffprobe", "-v", "error", "-select_streams", str(stream.index), "-read_intervals",
                         f"{begin}%{target + 0.1:.6f}", "-show_entries", "packet=pts_time,dts_time,flags", "-of",
                         "json", "file:" + media.path], timeout=120)
        try:
            packets = json.loads(out).get("packets", [])
        except ValueError:
            packets = []
        times = [float(p.get("pts_time") or p["dts_time"]) for p in packets
                 if "K" in p.get("flags", "") and ("pts_time" in p or "dts_time" in p)]
        times = [t for t in times if t <= target + 0.001]  # typed times are rounded to milliseconds
        if times:
            return max(0.0, max(times) - media.first)
        if not begin:
            break
    return None


def detect_crop(media: Media, stream: Stream) -> str:
    """Find black bars. Returns 'w:h:x:y', or '' when there are none."""
    areas = []
    for f in (0.15, 0.35, 0.5, 0.65, 0.85):
        real, own, at = media.at(stream, media.duration * f)
        _, _, err = run(["ffmpeg", "-hide_banner", "-nostdin", "-ss", f"{at:.2f}", "-i",
                         "file:" + real.path, "-map", f"0:{own.index}", "-frames:v", "12", "-vf",
                         "cropdetect=limit=0.1:round=2:reset=0", "-f", "null", "-"], timeout=60)
        found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", err)
        if found:
            areas.append([int(x) for x in found[-1]])
    if not areas:
        return ""
    # The largest area seen in any scene, so a dark scene cannot cut into the picture.
    x, y = min(a[2] for a in areas), min(a[3] for a in areas)
    w, h = max(a[2] + a[0] for a in areas) - x, max(a[3] + a[1] for a in areas) - y
    full = (stream.height, stream.width) if stream.rotation in (90, 270) else (stream.width, stream.height)
    return "" if w < 16 or h < 16 or (full[0] - w < 4 and full[1] - h < 4) else f"{w}:{h}:{x}:{y}"
