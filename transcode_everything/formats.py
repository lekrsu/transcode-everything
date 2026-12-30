"""Static knowledge: names, containers and quality controls.

Nothing in here claims that something *works* on this machine. That is what
caps.py finds out by running FFmpeg.
"""
from __future__ import annotations

from dataclasses import dataclass, field

CODEC_NAMES = {
    "h264": "H.264 / AVC", "hevc": "H.265 / HEVC", "av1": "AV1", "vp9": "VP9", "vp8": "VP8",
    "vvc": "H.266 / VVC", "mpeg4": "MPEG-4 (Xvid/DivX)", "mpeg2video": "MPEG-2", "mpeg1video": "MPEG-1",
    "prores": "Apple ProRes", "dnxhd": "DNxHR", "cfhd": "GoPro CineForm", "ffv1": "FFV1 (lossless)",
    "utvideo": "Ut Video (lossless)", "huffyuv": "HuffYUV (lossless)", "ffvhuff": "FFVHuff (lossless)",
    "magicyuv": "MagicYUV (lossless)", "theora": "Theora", "mjpeg": "Motion JPEG", "gif": "GIF",
    "webp": "WebP", "webp_anim": "WebP animated", "apng": "Animated PNG", "png": "PNG", "jpegxl": "JPEG XL", "jpegxl_anim": "JPEG XL animated",
    "tiff": "TIFF", "bmp": "BMP", "wmv1": "WMV 7", "wmv2": "WMV 8", "vc1": "VC-1", "wmv3": "WMV 9",
    "flv1": "Flash Video", "h263": "H.263", "rawvideo": "Uncompressed video", "dvvideo": "DV",
    "aac": "AAC", "opus": "Opus", "mp3": "MP3", "ac3": "Dolby Digital (AC-3)",
    "eac3": "Dolby Digital Plus (E-AC-3)", "truehd": "Dolby TrueHD", "dts": "DTS", "flac": "FLAC (lossless)",
    "alac": "ALAC (lossless)", "vorbis": "Vorbis", "mp2": "MP2", "wavpack": "WavPack", "tta": "True Audio (lossless)",
    "wmav2": "WMA 2", "wmav1": "WMA 1", "pcm_s16le": "WAV / PCM 16-bit", "pcm_s24le": "PCM 24-bit",
    "pcm_s32le": "PCM 32-bit", "pcm_f32le": "PCM 32-bit float", "amr_nb": "AMR narrowband",
    "amr_wb": "AMR wideband",
    "subrip": "SRT", "ass": "ASS / SSA", "mov_text": "MP4 text", "webvtt": "WebVTT", "ttml": "TTML", "text": "Plain text",
    "hdmv_pgs_subtitle": "Blu-ray (PGS) image", "dvd_subtitle": "DVD (VobSub) image", "dvb_subtitle": "DVB image",
    "xsub": "DivX image", "mixed": "Mixed clips",
}


def codec_name(codec: str) -> str:
    return CODEC_NAMES.get(codec, codec or "unknown")


# Shown first in every codec list, in this order. Everything else follows.
MAIN_CODECS = {
    "video": ["h264", "hevc", "av1", "vp9", "vvc", "prores", "dnxhd", "ffv1", "mpeg4", "mpeg2video", "vp8"],
    "audio": ["aac", "opus", "mp3", "ac3", "eac3", "flac", "alac", "pcm_s16le", "pcm_s24le", "vorbis", "dts", "truehd"],
    "subtitle": ["subrip", "ass", "mov_text", "webvtt"],
}
SHORT_NAMES = {"h264": "H.264", "hevc": "H.265", "vvc": "H.266", "prores": "ProRes", "ffv1": "FFV1", "ac3": "AC-3",
               "eac3": "E-AC-3", "flac": "FLAC", "alac": "ALAC", "pcm_s16le": "PCM 16", "pcm_s24le": "PCM 24",
               "ass": "ASS"}
# These get a button of their own. Everything else is in the full list next to them.
NORMAL_CODECS = {"h264", "hevc", "av1", "vvc", "vp9", "prores", "dnxhd", "ffv1",
                 "aac", "opus", "mp3", "ac3", "eac3", "flac", "alac", "pcm_s16le", "pcm_s24le",
                 "subrip", "ass", "mov_text", "webvtt"}
# The ones nearly everybody wants. The other buttons wait behind "Advanced".
CORE_CODECS = {"h264", "hevc", "av1", "aac", "opus", "mp3", "ac3", "flac", "subrip", "ass", "mov_text", "webvtt"}
CORE_FORMATS = {"mp4", "mkv", "mov", "webm", "gif", "m4a", "mp3", "opus", "flac", "wav"}
NORMAL_FORMATS = {"mp4", "mkv", "mov", "webm", "avi", "gif", "mp3", "m4a", "flac", "wav", "opus", "ogg",
                  "png", "jpg", "webp", "avif", "srt", "ass", "vtt"}
# When something must be re-encoded and nobody chose, the first one that fits wins.
DEFAULT_CODECS = {
    "video": ["h264", "av1", "vp9", "vp8", "mpeg4", "mpeg2video", "wmv2", "flv1", "theora", "h263", "gif"],
    "audio": ["aac", "opus", "vorbis", "mp3", "flac", "pcm_s16le", "ac3", "wmav2", "mp2", "pcm_s16be"],
    "subtitle": ["subrip", "ass", "mov_text", "webvtt"],
}
BITMAP_SUBS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}
LOSSLESS_AUDIO = {"flac", "alac", "tta", "truehd", "mlp", "wavpack"}

# Codecs FFmpeg can copy but has no encoder for (or that need image subtitles as
# input), so a test encode cannot tell which containers take them.
COPY_ONLY = {
    "vvc": {"mp4", "mov", "mkv", "ts"},
    "vc1": {"mkv", "ts", "m2ts", "wmv", "avi"}, "wmv3": {"mkv", "wmv", "avi"},
    "hdmv_pgs_subtitle": {"mkv", "m2ts"}, "dvd_subtitle": {"mkv", "mp4", "mpg"},
    "dvb_subtitle": {"mkv", "ts"}, "dvb_teletext": {"mkv", "ts"},
    "aac_latm": {"mkv", "ts"}, "cook": {"mkv"}, "wmapro": {"mkv", "wmv"}, "amr_wb": {"3gp", "mp4", "mov"},
}


@dataclass(frozen=True)
class Container:
    id: str
    label: str
    ext: str
    muxer: str
    kind: str  # video | audio | image | subtitle | other
    args: tuple = ()
    only: tuple = ()  # restrict to these codecs without testing others
    cover: str = ""  # "stream", "attach" or "" when cover art cannot be stored


def _c(id, label, muxer, kind, **kw):
    return Container(id, label, kw.pop("ext", id), muxer, kind, **kw)


FAST = ("-movflags", "+faststart")
CONTAINERS = [
    _c("mp4", "MP4", "mp4", "video", args=FAST, cover="stream"),
    _c("mkv", "MKV (Matroska)", "matroska", "video", cover="attach"),
    _c("mov", "MOV (QuickTime)", "mov", "video", args=FAST),
    _c("webm", "WebM", "webm", "video"),
    _c("avi", "AVI", "avi", "video"),
    _c("ts", "MPEG-TS", "mpegts", "video"),
    _c("m2ts", "M2TS (Blu-ray)", "mpegts", "video", args=("-mpegts_m2ts_mode", "1")),
    _c("mpg", "MPG (MPEG-PS)", "vob", "video"),
    _c("flv", "FLV", "flv", "video"),
    _c("ogv", "OGV", "ogv", "video"),
    _c("wmv", "WMV", "asf", "video"),
    _c("3gp", "3GP", "3gp", "video"),
    _c("mxf", "MXF", "mxf", "video"),
    _c("nut", "NUT", "nut", "video"),
    _c("gif", "GIF animation", "gif", "video", only=("gif",)),
    _c("webp-anim", "WebP animation", "webp", "video", ext="webp", args=("-loop", "0"), only=("webp",)),
    _c("apng", "Animated PNG", "apng", "video", args=("-plays", "0"), only=("apng",)),
    _c("m4a", "M4A", "ipod", "audio", args=FAST, only=("aac", "alac"), cover="stream"),
    _c("mp3", "MP3", "mp3", "audio", only=("mp3",), cover="stream"),
    _c("opus", "Opus", "opus", "audio", only=("opus",)),
    _c("flac", "FLAC", "flac", "audio", only=("flac",), cover="stream"),
    _c("wav", "WAV", "wav", "audio", only=("pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8", "adpcm_ms",
                                             "adpcm_ima_wav", "pcm_alaw", "pcm_mulaw")),
    _c("ogg", "Ogg", "ogg", "audio", only=("vorbis", "opus", "flac", "speex")),
    _c("aac", "AAC (raw)", "adts", "audio", only=("aac",)),
    _c("ac3", "AC-3", "ac3", "audio", only=("ac3",)),
    _c("eac3", "E-AC-3", "eac3", "audio", only=("eac3",)),
    _c("dts", "DTS", "dts", "audio", only=("dts",)),
    _c("aiff", "AIFF", "aiff", "audio", only=("pcm_s16be", "pcm_s24be", "pcm_s32be", "pcm_f32be")),
    _c("caf", "CAF", "caf", "audio", only=("alac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le")),
    _c("wma", "WMA", "asf", "audio", only=("wmav2", "wmav1")),
    _c("wv", "WavPack", "wv", "audio", only=("wavpack",)),
    _c("tta", "True Audio", "tta", "audio", only=("tta",)),
    _c("mka", "MKA (Matroska audio)", "matroska", "audio", cover="attach"),
    _c("png", "PNG picture", "image2", "image", only=("png",)),
    _c("jpg", "JPEG picture", "image2", "image", only=("mjpeg",)),
    _c("webp", "WebP picture", "image2", "image", only=("webp",)),
    _c("avif", "AVIF picture", "avif", "image", only=("av1",)),
    _c("jxl", "JPEG XL picture", "image2", "image", only=("jpegxl",)),
    _c("tiff", "TIFF picture", "image2", "image", only=("tiff",)),
    _c("bmp", "BMP picture", "image2", "image", only=("bmp",)),
    _c("srt", "SRT subtitles", "srt", "subtitle", only=("subrip",)),
    _c("ass", "ASS subtitles", "ass", "subtitle", only=("ass",)),
    _c("vtt", "WebVTT subtitles", "webvtt", "subtitle", only=("webvtt",)),
]


@dataclass
class Knobs:
    """How one encoder is steered. Lists are flat [option, value, ...] pairs."""
    quality: list = field(default_factory=list)  # "{q}" is replaced
    lo: int = 0
    hi: int = 51
    default: int = 23
    higher_better: bool = False
    speeds: list = field(default_factory=list)  # [(label, [args])]
    speed: int = 0
    speed_name: str = "Speed"
    lossless: list = field(default_factory=list)
    always_lossless: bool = False
    two_pass: bool = False
    bitrate: bool = True
    bitrate_args: list = field(default_factory=list)


def _presets(opt, names, labels=None):
    return [(l, [opt, n]) for n, l in zip(names, labels or names)]


_X26 = _presets("-preset", ["ultrafast", "veryfast", "fast", "medium", "slow", "veryslow"],
                ["Fastest", "Very fast", "Fast", "Balanced", "Slow (smaller)", "Slowest (smallest)"])
_VAAPI_SPEED = _presets("-compression_level", ["1", "29", "31"], ["Fastest", "Balanced", "Best quality"])
_VBR = ["-rc_mode", "VBR"]

KNOBS = {
    "libx264": Knobs(["-crf", "{q}"], 0, 51, 20, speeds=_X26, speed=3, lossless=["-qp", "0"], two_pass=True),
    "libx265": Knobs(["-crf", "{q}"], 0, 51, 22, speeds=_X26, speed=3,
                     lossless=["-x265-params", "lossless=1"], two_pass=True),
    "libsvtav1": Knobs(["-crf", "{q}"], 1, 63, 28, speed=2, two_pass=True, lossless=["-svtav1-params", "lossless=1"],
                       speeds=_presets("-preset", ["12", "8", "6", "4", "2"],
                                       ["Fastest", "Fast", "Balanced", "Slow (smaller)", "Slowest (smallest)"])),
    "libaom-av1": Knobs(["-crf", "{q}", "-b", "0"], 0, 63, 28, speed=1, lossless=["-aom-params", "lossless=1"],
                        speeds=[(l, ["-cpu-used", n, "-row-mt", "1"]) for n, l in
                                (("8", "Fast"), ("6", "Balanced"), ("4", "Slow (smaller)"))]),
    "librav1e": Knobs(["-qp", "{q}"], 0, 255, 90, speed=1,
                      speeds=_presets("-speed", ["10", "7", "4"], ["Fast", "Balanced", "Slow (smaller)"])),
    "libvpx-vp9": Knobs(["-crf", "{q}", "-b", "0"], 0, 63, 30, speed=1, lossless=["-lossless", "1"], two_pass=True,
                        speeds=[(l, ["-deadline", "good", "-cpu-used", n, "-row-mt", "1"]) for n, l in
                                (("5", "Fast"), ("3", "Balanced"), ("1", "Slow (smaller)"))]),
    "libvpx": Knobs(["-crf", "{q}", "-b", "50M"], 4, 63, 10, two_pass=True, speed=0,
                    speeds=[(l, ["-deadline", "good", "-cpu-used", n]) for n, l in
                            (("4", "Fast"), ("1", "Slow (smaller)"))]),
    "h264_vaapi": Knobs(["-rc_mode", "CQP", "-global_quality", "{q}"], 1, 51, 22, speeds=_VAAPI_SPEED, speed=1,
                        bitrate_args=_VBR),
    "hevc_vaapi": Knobs(["-rc_mode", "CQP", "-global_quality", "{q}"], 1, 51, 24, speeds=_VAAPI_SPEED, speed=1,
                        bitrate_args=_VBR),
    # av1_vaapi ignores -qp without a word; only -global_quality has an effect.
    "av1_vaapi": Knobs(["-rc_mode", "CQP", "-global_quality", "{q}"], 1, 255, 95, speeds=_VAAPI_SPEED, speed=1,
                       bitrate_args=_VBR),
    "vp9_vaapi": Knobs(["-rc_mode", "CQP", "-global_quality", "{q}"], 1, 255, 95, bitrate_args=_VBR),
    "h264_vulkan": Knobs(["-rc_mode", "cqp", "-qp", "{q}"], 1, 51, 22, bitrate_args=["-rc_mode", "vbr"]),
    "hevc_vulkan": Knobs(["-rc_mode", "cqp", "-qp", "{q}"], 1, 51, 24, bitrate_args=["-rc_mode", "vbr"]),
    "av1_vulkan": Knobs(["-rc_mode", "cqp", "-qp", "{q}"], 1, 255, 95, bitrate_args=["-rc_mode", "vbr"]),
    "mpeg4": Knobs(["-q", "{q}"], 1, 31, 3), "libxvid": Knobs(["-q", "{q}"], 1, 31, 3),
    "mjpeg": Knobs(["-q", "{q}"], 2, 31, 3), "libtheora": Knobs(["-q", "{q}"], 0, 10, 8, higher_better=True),
    "ffv1": Knobs(always_lossless=True, bitrate=False, speeds=[("Archive", ["-level", "3", "-slicecrc", "1"])]),
    "libwebp": Knobs(["-quality", "{q}"], 0, 100, 85, higher_better=True, lossless=["-lossless", "1"], bitrate=False),
    "libjxl": Knobs(["-distance", "{q}"], 0, 15, 1, bitrate=False),
    "prores_ks": Knobs(bitrate=False, speed=2, speed_name="Profile", speeds=[
        ("Proxy", ["-profile", "proxy"]), ("LT", ["-profile", "lt"]), ("422", ["-profile", "standard"]),
        ("422 HQ", ["-profile", "hq"]), ("4444", ["-profile", "4444", "-pix_fmt", "yuv444p10le"])]),
    "dnxhd": Knobs(bitrate=False, speed=1, speed_name="Profile", speeds=[
        ("LB (small)", ["-profile", "dnxhr_lb", "-pix_fmt", "yuv422p"]),
        ("SQ", ["-profile", "dnxhr_sq", "-pix_fmt", "yuv422p"]),
        ("HQ", ["-profile", "dnxhr_hq", "-pix_fmt", "yuv422p"]),
        ("HQX (10-bit)", ["-profile", "dnxhr_hqx", "-pix_fmt", "yuv422p10le"])]),
}
KNOBS["libwebp_anim"] = KNOBS["libwebp"]
for _n in ("mpeg2video", "mpeg1video", "wmv1", "wmv2", "msmpeg4", "msmpeg4v2", "flv", "h263", "h263p"):
    KNOBS[_n] = Knobs(["-q", "{q}"], 2, 31, 3)
for _n in ("png", "apng", "tiff", "bmp", "gif", "utvideo", "huffyuv", "ffvhuff", "magicyuv", "rawvideo", "qtrle",
           "v210", "dvvideo", "qoi"):
    KNOBS[_n] = Knobs(always_lossless=_n not in ("gif", "dvvideo"), bitrate=False)
# The families below cannot be tested on an AMD machine; options follow FFmpeg's documentation.
for _c_ in ("h264", "hevc", "av1"):
    _hi, _d = (255, 95) if _c_ == "av1" else (51, 23)
    KNOBS[_c_ + "_nvenc"] = Knobs(["-rc", "vbr", "-cq", "{q}", "-b", "0"], 1, 51, 24, speed=1, speeds=_presets(
        "-preset", ["p1", "p5", "p7"], ["Fastest", "Balanced", "Best quality"]), lossless=["-tune", "lossless"])
    KNOBS[_c_ + "_qsv"] = Knobs(["-global_quality", "{q}"], 1, 51, 23, speed=1, speeds=_presets(
        "-preset", ["veryfast", "medium", "veryslow"], ["Fastest", "Balanced", "Best quality"]))
    KNOBS[_c_ + "_amf"] = Knobs(["-rc", "cqp", "-qp_i", "{q}", "-qp_p", "{q}"], 1, _hi, _d, speed=1, speeds=_presets(
        "-quality", ["speed", "balanced", "quality"], ["Fastest", "Balanced", "Best quality"]))


def knobs(encoder: str) -> Knobs:
    return KNOBS.get(encoder, Knobs())


# Best software encoder first; unlisted ones keep FFmpeg's order.
PREFERRED = ["libx264", "libx265", "libsvtav1", "libaom-av1", "librav1e", "libvpx-vp9", "libvpx", "prores_ks", "mpeg4",
             "libopus", "libvorbis", "libmp3lame", "ac3", "mp2", "gif", "libwebp_anim"]
HW_ORDER = ["nvenc", "vaapi", "qsv", "amf", "vulkan", "v4l2m2m"]
FAMILY_NAMES = {"vaapi": "GPU · VAAPI", "nvenc": "GPU · NVIDIA NVENC", "qsv": "GPU · Intel Quick Sync",
                "amf": "GPU · AMD AMF", "vulkan": "GPU · Vulkan", "v4l2m2m": "GPU · V4L2", "": "CPU"}


def family(encoder: str) -> str:
    for f in HW_ORDER:
        if encoder.endswith("_" + f):
            return f
    return ""


def quality_name(k: Knobs) -> str:
    """What the encoder itself calls its quality scale."""
    option = k.quality[k.quality.index("{q}") - 1]
    if option == "-global_quality":
        return "QP" if "CQP" in k.quality else "Quality"
    return {"-crf": "CRF", "-qp": "QP", "-qp_i": "QP", "-cq": "CQ", "-q": "Q", "-distance": "Distance"}.get(option, "Quality")


def speed_text(label: str, args: list) -> str:
    """The value FFmpeg gets, then what it means."""
    for option in ("-preset", "-cpu-used", "-speed", "-compression_level", "-quality"):
        if option in args:
            value = args[args.index(option) + 1]
            return label if value == label.lower() else f"{value} · {label}"
    return label


def encoder_label(encoder: str) -> str:
    f = family(encoder)
    return FAMILY_NAMES[f] if f else "CPU · " + encoder.removeprefix("lib")


def default_audio_kbps(codec: str, channels: int) -> int:
    ch = max(1, channels or 2)
    if codec == "opus":
        return min(510, 64 * ch)
    if codec == "ac3":
        return 640 if ch > 2 else 224
    if codec == "eac3":
        return 768 if ch > 2 else 224
    if codec == "dts":
        return 1536 if ch > 2 else 768
    if codec in ("mp3", "mp2"):
        return 256 if codec == "mp2" else 224
    if codec == "amr_nb":
        return 12
    return min(1024, 96 * ch)
