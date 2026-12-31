"""Join files one after another.

Files that match are read as one long file, so they can be copied. Files that differ are brought to
the size, frame rate and sound of the first one while they are converted.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from fractions import Fraction

from .formats import codec_name
from .probe import Media, Stream, exact_time, human_time

STILL = 5.0  # seconds a picture is shown unless told otherwise
MIXED = "mixed"  # the "codec" of a joined track that has to be converted


class JoinError(ValueError):
    pass


@dataclass
class Clip:
    media: Media
    start: float = 0
    end: float | None = None
    plan: object = field(default=None, repr=False, compare=False)  # the choices to return to when it is separated

    @property
    def stop(self) -> float:
        if self.media.still:
            return self.end or STILL
        return min(self.end or self.media.duration, self.media.duration)

    @property
    def length(self) -> float:
        return max(0.0, self.stop - self.start)

    @property
    def trimmed(self) -> bool:
        return not self.media.still and (self.start > 0 or self.stop < self.media.duration)


def of(media: Media, kind: str) -> list:
    return [s for s in media.streams if s.type == kind]


def shape(s: Stream) -> tuple:
    """Width and height as shown on screen."""
    w, h = s.width, s.height
    try:
        w = round(w * (Fraction(s.raw.get("sample_aspect_ratio", "1:1").replace(":", "/")) or 1))
    except (ValueError, ZeroDivisionError):
        pass
    if s.rotation in (90, 270):
        w, h = h, w
    return w // 2 * 2, h // 2 * 2


def difference(a: Media, b: Media) -> str:
    """Why b cannot simply follow a; '' when it can."""
    for kind, word in (("video", "picture"), ("audio", "sound")):
        x, y = of(a, kind), of(b, kind)
        if len(x) != len(y):
            return f"has {len(y) or 'no'} {word}{' tracks' if y else ''}, not {len(x) or 'none'}"
        for s, t in zip(x, y):
            if s.codec != t.codec:
                return f"has {codec_name(t.codec)} {word}, not {codec_name(s.codec)}"
            if kind == "video" and shape(s) != shape(t):
                return "is {}×{}, not {}×{}".format(*shape(t), *shape(s))
            if kind == "video" and s.hdr != t.hdr:
                return f"is {t.hdr or 'SDR'}, not {s.hdr or 'SDR'}"
            if kind == "audio" and (s.rate, s.channels) != (t.rate, t.channels):
                return f"has {t.channels} channels at {t.rate / 1000:g} kHz, not {s.channels} at {s.rate / 1000:g} kHz"
    exact = ("codec_name", "extradata_hash", "time_base", "pix_fmt", "sample_aspect_ratio", "field_order", "channel_layout")

    def sign(m):
        return [(s.index, s.type, s.rotation, *(s.raw.get(k) for k in exact)) for s in m.streams
                if s.type in ("video", "audio", "subtitle")]
    return "" if sign(a) == sign(b) else "was made with other settings"


def join(clips: list) -> Media:
    """One Media that stands for all clips."""
    if len(clips) < 2:
        raise JoinError("Joining takes at least two files.")
    video = bool(of(clips[0].media, "video"))
    for c in clips:
        m = c.media
        if m.clips:
            raise JoinError(f"{m.name} is already joined.")
        if not of(m, "video") and not of(m, "audio"):
            raise JoinError(f"{m.name} has no video or sound to join.")
        if m.still and len(m.streams) > 1:
            raise JoinError(f"{m.name} holds several pictures, so it cannot be joined.")
        if c.length < 0.05:
            raise JoinError(f"{m.name} has no known length, so it cannot be joined.")
        if bool(of(m, "video")) != video:
            raise JoinError("Video and sound files cannot follow each other. Join only videos, or only sound.")
    first, why = lead(clips), []
    for c in clips:
        text = ("is a picture" if c.media.still else "is trimmed" if c.trimmed
                else difference(first, c.media) if c.media is not first else "")
        if text:
            why.append(f"{c.media.name} {text}")
    total = sum(c.length for c in clips)
    size = round(sum(c.media.size * (1 if c.media.still else c.length / c.media.duration) for c in clips))
    if why:
        streams = _mixed(clips)
    else:
        streams = [replace(s) for s in first.streams if s.type in ("video", "audio", "subtitle")]
    return Media(clips[0].media.path, f"{len(clips)} clips joined", total, size, round(size * 8 / total), streams,
                 clips=list(clips), why=why)


def lead(clips: list) -> Media:
    """The file the others are made to match: the first one that is no picture."""
    return next((c.media for c in clips if not c.media.still), clips[0].media)


def _mixed(clips: list) -> list:
    streams, first = [], lead(clips)
    pictures = [of(c.media, "video")[0] for c in clips if of(c.media, "video")]
    if pictures:
        a = of(first, "video")[0]
        w, h = shape(a)
        if first.still:  # only pictures: photos are larger than video encoders and players take
            k = min(1, 3840 / max(w, h), 2160 / min(w, h))
            w, h = (max(2, int(x * k) // 2 * 2) for x in (w, h))
        hdr = a.hdr if len({s.hdr for s in pictures}) == 1 else ""
        moving = [of(c.media, "video")[0] for c in clips if not c.media.still] or [a]
        deep = any(s.depth > 8 for s in moving)
        same = {s.pix_fmt for s in moving} == {a.pix_fmt} and a.pix_fmt.startswith("yuv4")
        fmt = a.pix_fmt if same else "yuv420p10le" if deep else "yuv420p"
        streams.append(Stream(0, "video", MIXED, {"source_codec": a.codec}, 0, lang=a.lang, default=True, width=w, height=h,
                              fps=a.fps or 25, pix_fmt=fmt, depth=10 if deep else 8, hdr=hdr))
    sounds = [of(c.media, "audio") for c in clips if of(c.media, "audio")]
    for k in range(min(map(len, sounds), default=0)):
        a = sounds[0][k]
        n = a.channels if a.channels in LAYOUTS else 2
        streams.append(Stream(len(streams), "audio", MIXED, {"source_codec": a.codec}, k, lang=a.lang, title=a.title, default=not k,
                              channels=n, layout=LAYOUTS[n], rate=a.rate or 48000))
    return streams


LAYOUTS = {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}


def segments(media: Media, begin: float, end: float) -> list:
    """The clips between two times of the joined file: (clip, where to start in it, how long, when it plays)."""
    found, at = [], 0.0
    for c in media.clips:
        a, b = max(begin, at), min(end, at + c.length)
        if b - a > 0.001:
            found.append((c, c.start + a - at, b - a, a - begin))
        at += c.length
    return found


def graph(media: Media, stream: Stream, parts: list, number: int, tonemap: list) -> str:
    """Filters that turn the inputs from `number` on into one track. Every clip lasts exactly as long
    in the picture as in the sound, or they would drift apart from clip to clip."""
    video = next((s for s in media.streams if s.type == "video"), None)
    rate = Fraction(video.fps).limit_denominator(1001) if video else Fraction(stream.rate)

    def ticks(t):
        return round(t * rate)
    out, names = [], ""
    for i, (clip, _, length, at) in enumerate(parts):
        n = max(1, ticks(at + length) - ticks(at))
        name = f"[j{stream.index}_{i}]"
        names += name
        if stream.type == "video":
            s, f = of(clip.media, "video")[0], []
            if s.interlaced:
                f.append("bwdif=mode=send_frame")
            if s.hdr and not stream.hdr:
                f += tonemap
            color = "" if stream.hdr else ":out_color_matrix=bt709:out_range=tv"
            f += ["scale=trunc(iw*sar/2)*2:ih", "setsar=1",
                  f"scale={stream.width}:{stream.height}:force_original_aspect_ratio=decrease:force_divisible_by=2"
                  f":flags=lanczos{color}", f"format={stream.pix_fmt}",
                  f"pad={stream.width}:{stream.height}:(ow-iw)/2:(oh-ih)/2", "setsar=1"]
            if not stream.hdr:
                f.append("setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709")
            f += [f"fps={rate}:start_time=0", "tpad=stop=-1:stop_mode=clone", f"trim=end_frame={n}", "setpts=PTS-STARTPTS"]
            out.append(f"[{number + i}:{s.index}]{','.join(f)}{name}")
        else:
            tracks = of(clip.media, "audio")
            samples = round(n / rate * stream.rate)
            tail = f"atrim=end_sample={samples},asetpts=N/SR/TB{name}"
            if tracks:
                s = tracks[stream.type_index]
                out.append(f"[{number + i}:{s.index}]aresample={stream.rate}:async=1:first_pts=0,aformat=sample_fmts=fltp:"
                           f"sample_rates={stream.rate}:channel_layouts={stream.layout},apad,{tail}")
            else:
                out.append(f"anullsrc=r={stream.rate}:cl={stream.layout},aformat=sample_fmts=fltp,{tail}")
    # FFmpeg 7.1 forgets the frame rate in setpts, and encoders then get a wrong one or refuse to start.
    kind = f"v=1:a=0,fps={rate}" if stream.type == "video" else "v=0:a=1"
    return ";".join(out) + f";{names}concat=n={len(parts)}:{kind}"


def chapters(parts: list) -> str:
    """One chapter per clip, in FFmpeg's metadata format."""
    text = ";FFMETADATA1\n"
    for clip, _, length, at in parts:
        title = "".join("\\" + ch if ch in "=;#\\\n" else ch for ch in clip.media.name.rpartition(".")[0] or clip.media.name)
        text += f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={round(at * 1000)}\nEND={round((at + length) * 1000)}\ntitle={title}\n"
    return text


def describe(media: Media) -> str:
    if not media.why:
        return "These match, so they can be joined without quality loss."
    more = f", and {len(media.why) - 2} more" if len(media.why) > 2 else ""
    what = "clip" if lead(media.clips) is media.clips[0].media else "video"
    return f"Everything will be converted to match the first {what}: {'; '.join(media.why[:2])}{more}."


def label(clip: Clip) -> str:
    if clip.media.still:
        return exact_time(clip.length)
    return f"{human_time(clip.length)}{' (trimmed)' if clip.trimmed else ''}"
