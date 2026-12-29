"""Decide what happens to each track and turn that into FFmpeg commands."""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field, replace
from pathlib import Path

from .caps import DEVICE_NAME, Caps, device_args
from .formats import (DEFAULT_CODECS, LOSSLESS_AUDIO, Container, codec_name, default_audio_kbps, family, knobs)
from .probe import Media, Stream, exact_time, human_time, keyframe_before


class PlanError(Exception):
    """Something the user has to change before the job can run."""


@dataclass
class Track:
    media: Media
    stream: Stream
    action: str = "copy"  # copy | encode | burn | drop
    codec: str = ""
    encoder: str = ""
    auto: bool = True  # still ours to change when the container changes
    note: str = ""
    # video
    rate_mode: str = "quality"  # quality | bitrate | size | lossless
    quality: int | None = None
    speed: int | None = None
    kbps: int = 0
    size_mb: float = 0
    resolution: str = ""  # "", "1080" (short side) or "1280x720"
    fps: str = ""
    pix_fmt: str = ""  # "", or an exact pixel format
    hdr: str = "auto"  # auto | keep | sdr
    deinterlace: bool = False
    crop: str = ""  # w:h:x:y
    rotate: int = 0
    # audio
    channels: int = 0
    rate: int = 0
    normalize: bool = False
    gain: float = 0
    # everything
    lang: str | None = None
    title: str | None = None
    default: bool | None = None
    extra: str = ""

    @property
    def type(self) -> str:
        return self.stream.type


@dataclass
class Plan:
    media: Media
    container: Container
    tracks: list = field(default_factory=list)
    decode: str = "auto"  # auto | cpu
    start: float | None = None
    end: float | None = None
    no_encode: bool = False  # trim only: every track is copied or left out
    before: tuple = ()  # the choices to return to when no_encode is switched off
    keyframe: tuple = ()  # (wanted start, stream, where a copy really starts), see settle()
    chapters: bool = True
    metadata: bool = True
    out_dir: str = ""
    out_name: str = ""
    extra: str = ""

    @property
    def duration(self) -> float:
        total = self.media.duration
        end = min(self.end, total) if self.end and total else (self.end or total)
        return max(0.0, end - self.begin)

    @property
    def copied_video(self):
        """The track that decides where a cut can start: copied video starts at a keyframe."""
        return next((t for t in self.tracks if t.type == "video" and t.action == "copy"), None)

    @property
    def settled(self) -> bool:
        t = self.copied_video
        return not (self.start and t) or self.keyframe[:2] == (self.start, id(t.stream))

    @property
    def begin(self) -> float:
        """Where the result really starts."""
        if self.start and self.copied_video and self.settled and self.keyframe[2] is not None:
            return self.keyframe[2]
        return self.start or 0

    @property
    def seek(self) -> float:
        """What to give FFmpeg as -ss."""
        t = self.copied_video
        if not self.begin or not t or not self.settled or self.keyframe[2] is None:
            return self.begin
        # With B-frames FFmpeg seeks 3/23 s too early on purpose, which would land on the keyframe
        # before. MP4 is exempt, and MPEG streams have no index and need the head start.
        early = (t.media.format not in ("MP4 / MOV", "MPEG-TS", "MPEG")
                 and any(s.raw.get("has_b_frames") for s in t.media.streams if s.type == "video"))
        return self.begin + (0.1305 if early else 0)

    @property
    def files(self) -> list:
        seen = []
        for t in self.tracks:
            if t.media not in seen:
                seen.append(t.media)
        return seen or [self.media]


def settle(plan: Plan) -> None:
    """Find out where a copied video can really start. Reads the file, so not for the window's thread."""
    start, t = plan.start, plan.copied_video  # read once: the window may change them meanwhile
    if start and t and not plan.settled:
        plan.keyframe = (start, id(t.stream), keyframe_before(t.media, t.stream, start))


def seconds(x: float) -> str:
    """Never rounded: a hair too early would mean another keyframe."""
    return f"{x:.6f}".rstrip("0").rstrip(".")


# ---- choosing -----------------------------------------------------------
def pick_codec(caps: Caps, c: Container, kind: str) -> str:
    fitting = [k for k in caps.codecs(kind) if caps.fits(k, c)]
    return next((k for k in DEFAULT_CODECS[kind] if k in fitting), fitting[0] if fitting else "")


def set_codec(caps: Caps, t: Track, codec: str, encoder: str = "") -> None:
    """Switch a track to a codec with sensible starting values."""
    works = caps.encoders(codec)
    if not works:
        raise PlanError(f"This FFmpeg has no working {codec_name(codec)} encoder.")
    t.action, t.codec, t.encoder = "encode", codec, encoder if encoder in works else works[0]
    t.quality = t.speed = None
    k = knobs(t.encoder)
    if t.type == "video":
        t.rate_mode = "quality" if (k.quality or not k.bitrate) else "bitrate"
        t.kbps = t.kbps or guess_kbps(t.stream)
    elif t.type == "audio":
        t.kbps = default_audio_kbps(codec, t.channels or t.stream.channels)


def guess_kbps(s: Stream) -> int:
    return max(300, round((s.width * s.height * (s.fps or 25) * 0.08) / 1000 / 100) * 100)


def autofit(caps: Caps, plan: Plan) -> None:
    """Make every track fit the container, copying whenever that is possible."""
    c = plan.container
    usable = {"video": ("video",), "audio": ("audio",), "image": ("video",), "subtitle": ("subtitle",),
              "other": ("video", "audio", "subtitle")}[c.kind]
    if c.kind == "video":
        usable = ("video", "audio", "subtitle")
    single = c.kind in ("image", "subtitle") or c.id in ("gif", "webp-anim", "apng", "mp3", "aac", "ac3", "eac3", "dts",
                                                         "flac", "wv", "tta", "opus", "wav", "aiff", "caf")
    taken = set()
    for t in plan.tracks:
        s, kind = t.stream, t.type
        fits_now = (t.action == "drop" or t.action == "burn" and c.kind in ("video", "image", "other")
                    or t.action == "copy" and caps.fits(s.codec, c)
                    or t.action == "encode" and caps.fits(t.codec, c))
        if not t.auto and fits_now and kind in usable:
            if t.action in ("copy", "encode"):
                taken.add(kind)
            continue
        t.note = ""
        if plan.no_encode and t.action in ("encode", "burn"):
            t.action = "copy"
        if kind in ("cover", "attachment", "data"):
            keep = {"cover": bool(c.cover) and s.codec in ("mjpeg", "png"), "attachment": c.muxer == "matroska",
                    "data": False}[kind]
            t.action = "copy" if keep else "drop"
            if not keep and kind != "data":
                t.note = f"{c.label} cannot hold this"
            continue
        t.auto = True
        if kind not in usable or (single and kind in taken):
            t.action = "drop"
            t.note = f"{c.label} holds one {kind} track" if kind in usable else f"{c.label} has no {kind}"
            continue
        if caps.fits(s.codec, c) and c.kind != "image":
            t.action = "copy"
            taken.add(kind)
            continue
        if plan.no_encode:
            t.action = "drop"
            t.note = f"{c.label} cannot hold {codec_name(s.codec)} without converting it"
            continue
        want = "" if s.bitmap else pick_codec(caps, c, kind)
        if not want:
            t.action = "drop"
            t.note = ("Image subtitles do not fit here. Burn them in, or use MKV." if s.bitmap
                      else f"{c.label} cannot hold {kind} tracks")
            continue
        set_codec(caps, t, want)
        t.note = f"{c.label} cannot hold {codec_name(s.codec)}, so this is converted"
        if c.kind == "image":
            t.note = "One picture, taken at the start time"
        taken.add(kind)


def new_plan(caps: Caps, media: Media, container: Container) -> Plan:
    plan = Plan(media, container, [Track(media, s, deinterlace=s.interlaced) for s in media.streams],
                out_dir=os.path.dirname(os.path.abspath(media.path)), out_name=Path(media.path).stem)
    autofit(caps, plan)
    return plan


def set_no_encode(caps: Caps, plan: Plan, on: bool) -> None:
    """Copy everything, so that only the length changes. Switching it off restores the earlier choices."""
    if on == plan.no_encode:
        return
    plan.no_encode = on
    if not on:
        container, old = plan.before or (plan.container, [])
        plan.before = ()
        for t, was in old:
            t.__dict__.update(was)
        if old:
            plan.container = container
        autofit(caps, plan)
        return
    plan.before = (plan.container, [(t, dict(t.__dict__)) for t in plan.tracks])
    # Stay with the chosen format if it takes every track, else the format of the source, else MKV.
    real = [t.stream.codec for t in plan.tracks if t.type in ("video", "audio", "subtitle") and t.action != "drop"]
    known = {x.id: x for x in caps.containers()}
    ext = Path(plan.media.path).suffix[1:].lower()
    options = [plan.container, known.get({"m4v": "mp4", "jpeg": "jpg", "mts": "m2ts"}.get(ext, ext)), known.get("mkv")]
    plan.container = next((x for x in options if x and x.kind in ("video", "audio", "other") and x.id in caps.d["mux"]
                           and all(caps.fits(k, x) for k in real)), plan.container)
    for t in plan.tracks:
        if t.action in ("encode", "burn"):
            t.auto, t.action = True, "copy"
    autofit(caps, plan)


GOALS = {
    "remux": "Change the format only, keep quality",
    "compatible": "Play on anything (MP4, H.264, AAC)",
    "small": "Make it small (MKV, AV1, Opus)",
    "edit": "Edit it (MOV, ProRes, PCM)",
    "archive": "Archive it (MKV, lossless)",
    "audio": "Only the sound (M4A)",
}


def apply_goal(caps: Caps, plan: Plan, goal: str) -> None:
    cid = {"compatible": "mp4", "small": "mkv", "edit": "mov", "archive": "mkv", "audio": "m4a"}.get(goal)
    plan.no_encode, plan.before = False, ()
    if cid:
        plan.container = caps.container(cid)
    for t in plan.tracks:
        t.auto, t.action = True, "copy"
        t.channels, t.kbps = 0, 0  # nothing may linger from an earlier choice
    autofit(caps, plan)
    want = {"compatible": ("h264", "aac"), "small": ("av1", "opus"), "edit": ("prores", "pcm_s24le"),
            "archive": ("ffv1", "flac")}.get(goal)
    for t in plan.tracks if want else []:
        codec = dict(zip(("video", "audio"), want)).get(t.type)
        if not codec or t.action == "drop" or not caps.encoders(codec):
            continue
        plays = t.type == "audio" or (t.stream.depth == 8 and t.stream.pix_fmt in ("yuv420p", "yuvj420p"))
        if t.stream.codec == codec and plays or goal == "small" and t.type == "audio" and 0 < t.stream.bitrate < 200_000:
            continue
        set_codec(caps, t, codec)
        t.auto, t.note = False, ""
        if goal == "compatible" and t.type == "audio":
            t.channels = min(2, t.stream.channels)
            t.kbps = default_audio_kbps(codec, t.channels)


def copy_settings(caps: Caps, src: Plan, dst: Plan) -> None:
    """Use one file's choices for another: first video like first video, and so on."""
    dst.container, dst.decode = src.container, src.decode
    dst.no_encode, dst.before = src.no_encode, ()
    dst.chapters, dst.metadata, dst.extra = src.chapters, src.metadata, src.extra
    seen: dict = {}
    keep = ("media", "stream", "lang", "title", "default", "crop", "note")
    for t in dst.tracks:
        same = [x for x in src.tracks if x.type == t.type]
        n = seen.get(t.type, 0)
        seen[t.type] = n + 1
        if not same:
            continue
        like = same[min(n, len(same) - 1)]
        for name in Track.__dataclass_fields__:
            if name not in keep:
                setattr(t, name, getattr(like, name))
        t.deinterlace = t.stream.interlaced
        if t.action == "burn" and n:
            t.action = "drop"
    autofit(caps, dst)


# ---- geometry and colour --------------------------------------------------
def output_size(t: Track) -> tuple:
    """Width and height after crop, rotation and scaling."""
    w, h = t.stream.width, t.stream.height
    if t.stream.rotation in (90, 270):
        w, h = h, w
    if t.crop:
        w, h = (int(x) for x in t.crop.split(":")[:2])
    if t.rotate in (90, 270):
        w, h = h, w
    if "x" in t.resolution:
        w, h = (int(x) for x in t.resolution.split("x"))
    elif t.resolution:
        short = int(t.resolution)
        k = short / min(w, h)
        w, h = (round(w * k / 2) * 2, short) if w >= h else (short, round(h * k / 2) * 2)
    return w, h


def output_format(caps: Caps, t: Track) -> str:
    """Pixel format to encode in; '' lets FFmpeg pick the closest one."""
    if t.pix_fmt:
        return t.pix_fmt
    k = knobs(t.encoder)
    args = [a for _, sp in k.speeds[t.speed if t.speed is not None else k.speed:][:1] for a in sp]
    if "-pix_fmt" in args:
        return args[args.index("-pix_fmt") + 1]
    if family(t.encoder):
        depths = caps.encoder(t.encoder).get("depths", [8])
        return "p010le" if t.stream.depth > 8 and 10 in depths else "nv12"
    if t.codec in ("h264", "hevc", "av1", "vp9", "vp8"):
        fmts = caps.encoder(t.encoder).get("pix_fmts", [])
        if t.rate_mode == "lossless" and t.stream.pix_fmt in fmts:
            return t.stream.pix_fmt
        # 10-bit H.264 barely plays anywhere, so H.264 is 8-bit unless asked otherwise.
        ten = t.stream.depth > 8 and t.codec != "h264" and "yuv420p10le" in fmts
        return "yuv420p10le" if ten else "yuv420p"
    return ""


def deep(caps: Caps, t: Track) -> bool:
    """Can the chosen output format hold more than 8 bits?"""
    fmts = [output_format(caps, t)]
    if not fmts[0]:
        fmts = caps.encoder(t.encoder).get("pix_fmts", [])
    return any(re.search(r"(?:p|gray|x2rgb|x2bgr|gbrap|rgb|p0)(?:9|10|12|14|16|48|64|f16|f32)(?:le|be|$)", f) for f in fmts)


def to_sdr(caps: Caps, t: Track) -> bool:
    if not t.stream.hdr or t.hdr == "keep":
        return False
    return t.hdr == "sdr" or not deep(caps, t) or t.codec in ("gif", "webp", "mjpeg", "png", "apng", "tiff", "bmp")


def _filters(caps: Caps, plan: Plan, t: Track, links: dict) -> tuple:
    """(filters before a bitmap overlay, filters after it) for frames in system memory."""
    s, a, b = t.stream, [], []
    if t.deinterlace:
        a.append("bwdif")
    if t.crop:
        a.append(f"crop={t.crop}")
    if to_sdr(caps, t):
        if caps.d["filters"].get("libplacebo"):
            a.append("libplacebo=tonemapping=auto:colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
                     ":format=yuv420p10le")
        else:
            a.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                     "zscale=t=bt709:m=bt709:r=tv,format=yuv420p10le")
        # Otherwise players still see an HDR label on an SDR picture.
        a += [f"sidedata=mode=delete:type={x}" for x in ("MASTERING_DISPLAY_METADATA", "CONTENT_LIGHT_LEVEL")]
    for sub in plan.tracks:
        if sub.action == "burn" and not sub.stream.bitmap and is_burn_target(plan, t):
            shift = plan.seek
            f = f"subtitles=filename={links[id(sub.media)]}:si={sub.stream.type_index}"
            b.append(f"setpts=PTS+{shift}/TB,{f},setpts=PTS-{shift}/TB" if shift else f)
    if t.rotate:
        b.append({90: "transpose=clock", 180: "hflip,vflip", 270: "transpose=cclock"}[t.rotate])
    if t.fps:
        b.append(f"fps={t.fps}")
    w, h = output_size(t)
    fmt = output_format(caps, t)
    if t.resolution:
        b.append(f"scale={w}:{h}:flags=lanczos")
    elif re.search(r"420|nv12|p010", fmt) and (w % 2 or h % 2):
        b.append("crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0")
    if t.codec == "gif":
        # One palette per frame: good colours without holding the whole clip in memory.
        b.append("split[pa][pb];[pa]palettegen=stats_mode=single[pal];[pb][pal]paletteuse=new=1")
    elif fmt:
        b.append(f"format={fmt}")
    return a, b


def is_burn_target(plan: Plan, t: Track) -> bool:
    return t is next((x for x in plan.tracks if x.type == "video" and x.action == "encode"), None)


# ---- commands -------------------------------------------------------------
@dataclass
class Job:
    commands: list  # [(what it does, argv)]
    output: str
    temp: str
    duration: float
    decode: list  # human readable
    uses_gpu_decode: bool


def check(caps: Caps, plan: Plan) -> list:
    """Raise PlanError for things that cannot work; return warnings for the rest."""
    c, warn = plan.container, []
    if plan.no_encode and c.kind in ("video", "image"):
        for t in plan.tracks:
            if t.type == "video" and t.auto and t.action == "drop" and (c.kind == "image" or not caps.fits(t.stream.codec, c)):
                raise PlanError(f"{c.label} cannot take this {codec_name(t.stream.codec)} video without re-encoding. "
                                "Pick another format, or allow re-encoding.")
    live = [t for t in plan.tracks if t.action in ("copy", "encode")]
    if not [t for t in live if t.type in ("video", "audio", "subtitle")]:
        raise PlanError("Nothing is left to save. Keep at least one track.")
    if plan.media.duration and (plan.start or 0) >= plan.media.duration:
        raise PlanError("The start time is after the end of the file.")
    if plan.end is not None and plan.end <= (plan.start or 0):
        raise PlanError("The end time must be after the start time.")
    for t in live:
        if t.type in ("video", "audio", "subtitle"):
            codec = t.codec if t.action == "encode" else t.stream.codec
            if not caps.fits(codec, c):
                raise PlanError(f"{c.label} cannot hold {codec_name(codec)}.")
            if t.type == "subtitle" and t.action == "encode" and t.stream.bitmap:
                raise PlanError("Image subtitles cannot become text. Copy them, burn them in or remove them.")
    burns = [t for t in plan.tracks if t.action == "burn"]
    target = next((t for t in live if t.type == "video" and t.action == "encode"), None)
    if burns and not target:
        raise PlanError("Burned-in subtitles become part of the picture, so the video must be converted, not copied.")
    if burns and target and target.stream.hdr and not to_sdr(caps, target):
        warn.append("Burned-in subtitles can look very bright on HDR video.")
    if burns and not caps.d["filters"].get("subtitles") and any(not b.stream.bitmap for b in burns):
        raise PlanError("This FFmpeg was built without libass, so it cannot burn in text subtitles.")
    if plan.start and plan.copied_video:
        if plan.copied_video.media.format == "MPEG":
            warn.append("MPG files cannot be cut cleanly without converting: the first moments of sound may be damaged.")
        if not plan.settled or plan.keyframe[2] is None:
            warn.append("Copied video can only be cut at a keyframe, so it may start a little early.")
        elif plan.start - plan.begin > 0.002:
            warn.append(f"Starts at {exact_time(plan.begin)} instead of {exact_time(plan.start)}: copied video can only "
                        "start at a keyframe. To start exactly, convert the video.")
    for t in live:
        if t.type == "video" and t.action == "encode":
            if t.stream.hdr and t.hdr == "keep" and not deep(caps, t):
                warn.append("Keeping HDR in 8-bit video causes visible banding.")
            if t.rate_mode == "size":
                video_kbps(plan, t)
            w, h = output_size(t)
            if t.codec == "gif" and w * h > 800 * 600 and plan.duration > 3:
                warn.append("GIF at this size is very slow and makes a huge file. Under Options, try Size 480p and "
                            "Frame rate 15.")
    if len(live) != len([t for t in plan.tracks if t.action != "burn" and t.type != "data"]):
        n = len([t for t in plan.tracks if t.action == "drop" and t.type != "data"])
        warn.append(f"{n} track{'s' if n > 1 else ''} will be left out.")
    return warn


def video_kbps(plan: Plan, t: Track) -> int:
    if t.rate_mode != "size":
        return int(t.kbps)
    if not plan.duration:
        raise PlanError("The length of this file is unknown, so a target size cannot be worked out.")
    budget = t.size_mb * 8000 / plan.duration * 0.98
    others = 0
    for o in plan.tracks:
        if o is t or o.action not in ("copy", "encode"):
            continue
        if o.type == "video" and o.action == "encode" and o.rate_mode != "size":
            others += o.kbps if o.rate_mode == "bitrate" else 0
        elif o.type == "audio" and o.action == "encode":
            others += 1500 if o.codec in LOSSLESS_AUDIO or o.codec.startswith("pcm") else o.kbps
        else:
            others += o.stream.bitrate / 1000
    sharing = len([o for o in plan.tracks if o.type == "video" and o.action == "encode" and o.rate_mode == "size"])
    left = (budget - others) / sharing
    if left < 50:
        raise PlanError(f"{t.size_mb:g} MB is too small for {human_time(plan.duration)}. "
                        "Raise the size, or lower the audio bitrate.")
    return int(left)


def _user_args(text: str, spec: str = "") -> list:
    try:
        parts = shlex.split(text)
    except ValueError as e:
        raise PlanError(f"Extra options: {e}") from None
    return [p + spec if spec and re.match(r"-[a-zA-Z]", p) and ":" not in p else p for p in parts]


def _spec(args: list, n: int, **values) -> list:
    """Tie flat [option, value] pairs to output stream n."""
    return [f"{a}:{n}" if i % 2 == 0 else a.format(**values) for i, a in enumerate(args)]


def _video_args(caps: Caps, plan: Plan, t: Track, n: int, passno: int, log: str) -> list:
    k = knobs(t.encoder)
    speed = min(t.speed if t.speed is not None else k.speed, len(k.speeds) - 1)
    args = [f"-c:{n}", t.encoder]
    if k.speeds:
        sp = list(k.speeds[speed][1])
        if "-pix_fmt" in sp:  # already part of the filters
            i = sp.index("-pix_fmt")
            del sp[i:i + 2]
        args += _spec(sp, n)
    x265 = []
    if t.rate_mode == "lossless" and k.lossless:
        args += _spec(k.lossless, n)
    elif t.rate_mode in ("bitrate", "size") and k.bitrate:
        kbps = video_kbps(plan, t)
        args += _spec(k.bitrate_args, n) + [f"-b:{n}", f"{kbps}k"]
        if family(t.encoder):
            args += [f"-maxrate:{n}", f"{kbps * 3 // 2}k", f"-bufsize:{n}", f"{kbps * 2}k"]
        if passno and t.encoder == "libx265":
            x265 = [f"-x265-params:{n}", f"pass={passno}:stats={log}-{n}.x265"]
        elif passno:
            args += [f"-pass:{n}", str(passno), f"-passlogfile:{n}", log]
    elif k.quality:
        args += _spec(k.quality, n, q=t.quality if t.quality is not None else k.default)
    if t.encoder == "libx265" and x265:
        args += x265
    return args


def _two_pass(t: Track) -> bool:
    return (t.type == "video" and t.action == "encode" and t.rate_mode in ("bitrate", "size")
            and knobs(t.encoder).two_pass)


def build(caps: Caps, plan: Plan, workdir: str, output: str = "", force_cpu_decode=False) -> Job:
    check(caps, plan)
    c, files = plan.container, plan.files
    cpu_only = force_cpu_decode or plan.decode == "cpu"
    # Filters need heavy escaping for paths; short links avoid all of it.
    links = {}
    for i, m in enumerate(files):
        link = os.path.join(workdir, f"in{i}")
        if not os.path.islink(link):
            os.symlink(os.path.abspath(m.path), link)
        links[id(m)] = link
    output = output or unique_path(plan)
    temp = os.path.join(os.path.dirname(output), f".{Path(output).stem[:80]}.{os.getpid()}.part.{c.ext}")

    live = [t for t in plan.tracks if t.action in ("copy", "encode")]
    order = {"video": 0, "audio": 1, "subtitle": 2, "cover": 3, "data": 4, "attachment": 5}
    live.sort(key=lambda t: order[t.type])
    encoded = [t for t in live if t.type == "video" and t.action == "encode"]
    bitmap = [t for t in plan.tracks if t.action == "burn" and t.stream.bitmap]

    # GPU families in use
    decode, info = {}, []
    for t in encoded:
        s = t.stream
        fam = "" if cpu_only else caps.decoder_for(s.codec, s.depth, s.pix_fmt,
                                                   {"nvenc": "cuda"}.get(family(t.encoder), family(t.encoder)))
        if id(t.media) in decode and decode[id(t.media)] != fam:
            fam = ""
        decode[id(t.media)] = fam
        info.append(f"{codec_name(s.codec)} on the {'GPU' if fam else 'CPU'}")

    on_gpu = set()  # inputs whose frames never leave the GPU
    for m in files:
        users = [t for t in encoded if t.media is m]
        fam = decode.get(id(m))
        plain = [not (t.deinterlace or t.crop or t.rotate or t.fps or t.stream.rotation or t.pix_fmt or to_sdr(caps, t))
                 and not (is_burn_target(plan, t) and any(x.action == "burn" for x in plan.tracks))
                 and family(t.encoder) == {"cuda": "nvenc"}.get(fam, fam)
                 and output_size(t)[0] % 2 == 0 and output_size(t)[1] % 2 == 0 for t in users]
        if users and fam in ("vaapi", "cuda") and all(plain):
            on_gpu.add(id(m))

    cut = plan.copied_video if plan.settled else None
    fams = [f for f in dict.fromkeys(decode.values()) if f]
    uploads = [f for f in dict.fromkeys(family(t.encoder) for t in encoded) if f in ("vaapi", "vulkan")]
    if len(uploads) > 1:
        raise PlanError("Two video tracks use different GPU encoders. Pick the same one for both.")
    head = [*FFMPEG]
    for f in dict.fromkeys(fams + uploads):
        head += device_args(f, caps.device, filters=False)
    if uploads:
        head += ["-filter_hw_device", DEVICE_NAME[uploads[0]]]

    for m in files:
        fam = decode.get(id(m))
        if fam:
            head += ["-hwaccel", fam, "-hwaccel_device", DEVICE_NAME[fam]]
            if id(m) in on_gpu:
                head += ["-hwaccel_output_format", fam]
        if plan.seek:
            if cut and cut.media is m:
                head += ["-noaccurate_seek"]  # or converted sound would start later than the picture
            head += ["-ss", seconds(plan.seek)]
        head += ["-i", links[id(m)]]
    length = seconds(max(0.001, plan.duration - (plan.seek - plan.begin)))
    number = {id(m): i for i, m in enumerate(files)}

    def one(passno: int) -> list:
        maps, opts, graph, log = [], [], [], os.path.join(workdir, "pass")
        tracks = [t for t in live if _two_pass(t)] if passno == 1 else live
        n = 0
        for t in tracks:
            s, src = t.stream, f"{number[id(t.media)]}:{t.stream.index}"
            if t.type == "cover" and c.cover == "attach":
                continue
            if t.type == "video" and t.action == "encode":
                fam = family(t.encoder)
                if id(t.media) in on_gpu:
                    w, h = output_size(t)
                    scaler = {"vaapi": "scale_vaapi", "cuda": "scale_cuda"}[decode[id(t.media)]]
                    size = f"w={w}:h={h}:" if t.resolution else ""
                    fmt = {"p010le": "p010"}.get(output_format(caps, t), "nv12")
                    chain, burn = [f"{scaler}={size}format={fmt}"], False
                else:
                    before, after = _filters(caps, plan, t, links)
                    if fam in ("vaapi", "vulkan"):
                        after.append("hwupload")
                    burn = bool(bitmap) and is_burn_target(plan, t)
                    chain = before + after
                if burn:
                    vw = output_size(replace(t, resolution="", rotate=0))[0]
                    graph.append(f"[{src}]{','.join(before) or 'null'}[b0]")
                    for i, sub in enumerate(bitmap):
                        graph.append(f"[{number[id(sub.media)]}:{sub.stream.index}]scale={vw}:-1[s{i}]")
                        graph.append(f"[b{i}][s{i}]overlay=(W-w)/2:(H-h)/2:eof_action=pass[b{i + 1}]")
                    graph.append(f"[b{len(bitmap)}]{','.join(after) or 'null'}[v{n}]")
                    maps += ["-map", f"[v{n}]"]
                else:
                    maps += ["-map", src]
                    if chain:
                        opts += [f"-filter:{n}", ",".join(chain)]
                opts += _video_args(caps, plan, t, n, passno, log)
            else:
                maps += ["-map", src]
            out_codec = t.codec if t.action == "encode" else s.codec
            if t.action == "copy":
                opts += [f"-c:{n}", "copy"]
            elif t.type == "audio":
                opts += _audio_args(caps, t, n)
            elif t.type == "subtitle":
                opts += [f"-c:{n}", t.encoder]
            if t.type == "video" and out_codec == "hevc" and c.muxer in ("mp4", "mov"):
                # Apple players want "hvc1", which keeps headers only in the file header. VAAPI's
                # real headers differ from the ones FFmpeg announces, so take them from the stream;
                # without this the picture is green garbage.
                if t.action == "encode":
                    opts += [f"-bsf:{n}", "extract_extradata", f"-tag:{n}", "hvc1"]
                elif s.hdr != "Dolby Vision":
                    opts += [f"-tag:{n}", "hvc1"]
            elif t.type == "video" and t.action == "encode" and t.encoder == "hevc_vaapi" and c.muxer == "matroska":
                opts += [f"-bsf:{n}", "extract_extradata"]
            if t.type == "subtitle" and (plan.start or plan.end is not None):
                # A line showing across a cut would otherwise shift or lengthen the whole file.
                stop = f"{length}/TB-max(PTS\\,0)"
                opts += [f"-bsf:{n}", "setts=pts=max(PTS\\,0):dts=max(DTS\\,0):"
                         f"duration=max(1\\,min(DURATION+min(PTS\\,0)\\,{stop}))"]
            if passno != 1:
                opts += _tags(t, n)
            opts += _user_args(t.extra, f":{n}") if t.action == "encode" else []
            n += 1
        if graph:
            maps = ["-filter_complex", ";".join(graph)] + maps
        if passno == 1:
            return head + maps + opts + (["-t", length] if plan.end is not None else []) + ["-f", "null", "-"]
        covers = [t for t in live if t.type == "cover"] if c.cover == "attach" else []
        for i, t in enumerate(covers):
            jpeg = t.stream.codec == "mjpeg"
            opts += ["-attach", cover_path(workdir, i, t), f"-metadata:s:{n}",
                     f"mimetype=image/{'jpeg' if jpeg else 'png'}", f"-metadata:s:{n}",
                     f"filename=cover.{'jpg' if jpeg else 'png'}"]
            n += 1
        tail = ["-map_metadata", "0" if plan.metadata else "-1", "-map_chapters", "0" if plan.chapters else "-1"]
        if plan.end is not None:
            tail += ["-t", length]
        if plan.seek and cut:
            tail += ["-avoid_negative_ts", "make_zero"]  # else MP4 players skip the first frames
        tail += ["-max_muxing_queue_size", "4096", "-strict", "-2", *c.args]
        if c.kind == "image":
            tail += ["-frames:v", "1"] + (["-update", "1"] if c.muxer == "image2" else ["-still-picture", "1"]
                                          if encoded and encoded[0].encoder == "libaom-av1" else [])
        return head + maps + opts + tail + _user_args(plan.extra) + ["-f", c.muxer, "file:" + temp]

    commands = []
    if c.cover == "attach":
        for i, t in enumerate(x for x in live if x.type == "cover"):
            commands.append(("Reading cover art", [*FFMPEG, "-i", links[id(t.media)], "-map", f"0:{t.stream.index}",
                             "-c", "copy", "-frames:v", "1", "-update", "1", "-f", "image2", cover_path(workdir, i, t)]))
    if any(_two_pass(t) for t in live):
        commands += [("Pass 1 of 2: measuring", one(1)), ("Pass 2 of 2: converting", one(2))]
    else:
        commands.append(("Converting" if any(t.action == "encode" for t in live) else "Copying", one(0)))
    return Job(commands, output, temp, plan.duration, info, bool(fams))


FFMPEG = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "warning", "-nostats"]


def cover_path(workdir: str, i: int, t: Track) -> str:
    return os.path.join(workdir, f"cover{i}.{'jpg' if t.stream.codec == 'mjpeg' else 'png'}")


def _audio_args(caps: Caps, t: Track, n: int) -> list:
    args, f = [f"-c:{n}", t.encoder], []
    ch = t.channels or t.stream.channels
    if t.gain:
        f.append(f"volume={t.gain:g}dB")
    if t.normalize:
        f.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    limit = {"opus": 8, "mp3": 2, "mp2": 2, "ac3": 6, "eac3": 6, "dts": 6, "wmav2": 2, "wmav1": 2, "amr_nb": 1}.get(
        t.codec, 8)
    ch = min(ch, limit)
    layout = {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}.get(ch)
    # Also turns "5.1(side)", which libopus refuses, into plain 5.1.
    if layout and (ch != t.stream.channels or t.stream.layout != layout) and t.encoder != "dca":
        f.append(f"aformat=channel_layouts={layout}")
    if f:
        args += [f"-filter:{n}", ",".join(f)]
    spec = caps.encoder(t.encoder).get("spec")
    rate = t.rate or (48000 if t.normalize else 0)
    if spec and spec[0] != 48000:  # this encoder refused 48 kHz stereo when tested
        rate = rate or spec[0]
        args += [f"-ac:{n}", str(min(ch, spec[1]))]
    if rate:
        args += [f"-ar:{n}", str(rate)]
    if t.kbps and not (t.codec in LOSSLESS_AUDIO or t.codec.startswith(("pcm", "adpcm"))):
        args += [f"-b:{n}", f"{t.kbps}k" if t.codec != "amr_nb" else "12200"]
    return args


def _tags(t: Track, n: int) -> list:
    args = []
    if t.lang is not None:
        args += [f"-metadata:s:{n}", f"language={t.lang or 'und'}"]
    if t.title is not None:
        args += [f"-metadata:s:{n}", f"title={t.title}"]
    if t.type == "cover":
        args += [f"-disposition:{n}", "attached_pic"]
    elif t.default is not None:
        flags = "+".join([x for x, on in (("default", t.default), ("forced", t.stream.forced)) if on]) or "0"
        args += [f"-disposition:{n}", flags]
    if t.action == "encode":  # the old numbers describe the source
        for key in ("BPS", "NUMBER_OF_BYTES", "NUMBER_OF_FRAMES", "_STATISTICS_TAGS", "ENCODER"):
            args += [f"-metadata:s:{n}", f"{key}="]
    return args


def unique_path(plan: Plan) -> str:
    """Never the source, never an existing file."""
    name = plan.out_name.replace("/", "-").strip() or "output"
    base = os.path.join(plan.out_dir or ".", name)
    path, i = f"{base}.{plan.container.ext}", 1
    while os.path.lexists(path):
        path, i = f"{base} ({i}).{plan.container.ext}", i + 1
    return path
