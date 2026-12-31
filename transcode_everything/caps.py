"""Find out what this machine can really do, by doing it.

`ffmpeg -encoders` only says what was compiled in. Every encoder, GPU decoder
and codec/container pairing offered by the app has passed a tiny real run here.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .formats import CONTAINERS, COPY_ONLY, HW_ORDER, PREFERRED, Container, family

CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "transcode-everything"
SCHEMA = 9
# Tested the first time they are picked, which keeps the first start short.
LAZY = {"m2ts", "mpg", "flv", "ogv", "wmv", "3gp", "mxf", "nut", "aiff", "caf", "mka"}
SKIP = {"wrapped_avframe", "vnull", "anull", "comfortnoise", "a64multi", "a64multi5", "xface", "libx264rgb", "ttml",
        "dvbsub", "dvdsub", "xsub", "ssa", "srt",
        # GPU frames here are 4:2:0, which would throw away what these formats are for.
        "prores_ks_vulkan", "ffv1_vulkan", "apv_vulkan"}
VENDORS = {"0x1002": "AMD", "0x8086": "Intel", "0x10de": "NVIDIA"}
HW_DECODE = ["vaapi", "cuda", "qsv", "vulkan"]
SRT = "1\n00:00:00,000 --> 00:00:01,000\nhello\n"
# Sample encoders for the GPU decode test: codec -> (encoder, args)
DECODE_SAMPLES = {
    "h264": ("libx264", []), "hevc": ("libx265", ["-x265-params", "log-level=none"]),
    "av1": ("libsvtav1", ["-preset", "12"]), "vp9": ("libvpx-vp9", ["-cpu-used", "8", "-deadline", "realtime"]),
    "vp8": ("libvpx", ["-cpu-used", "8", "-deadline", "realtime"]), "mpeg2video": ("mpeg2video", []),
    "mpeg4": ("mpeg4", []), "mjpeg": ("mjpeg", ["-pix_fmt", "yuvj420p"]), "prores": ("prores_ks", []), "ffv1": ("ffv1", ["-level", "3"]),
}


def run(args, timeout=30, **kw):
    """Run a command; never raises. Returns (ok, stdout, stderr)."""
    env = dict(os.environ, SVT_LOG="1")
    try:
        p = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL, env=env, **kw)
        return p.returncode == 0, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return False, "", "timed out"
    except OSError as e:
        return False, "", str(e)


def reason(stderr: str) -> str:
    """The first line of FFmpeg's errors that says something."""
    for line in stderr.splitlines():
        line = re.sub(r"^(\[[^\]]*\]\s*)+", "", line).strip()
        if line and "not a conformant Vulkan" not in line and not line.startswith("Svt["):
            return line[:200]
    return "failed without a message"


def device_args(fam: str, device: str = "", filters=True) -> list:
    """Global options that open the GPU for one family."""
    spec = {"vaapi": f"vaapi=va:{device}", "vulkan": "vulkan=vk:0", "cuda": "cuda=cu:0", "qsv": "qsv=qs"}.get(fam)
    if not spec:
        return []
    name = spec.split("=")[1].split(":")[0]
    return ["-init_hw_device", spec] + (["-filter_hw_device", name] if filters else [])


DEVICE_NAME = {"vaapi": "va", "vulkan": "vk", "cuda": "cu", "qsv": "qs"}
FF = ["ffmpeg", "-hide_banner", "-v", "error", "-nostdin", "-y"]


def gpus() -> list:
    found = []
    for path in sorted(glob.glob("/dev/dri/renderD*")):
        try:
            vendor = Path(f"/sys/class/drm/{Path(path).name}/device/vendor").read_text().strip()
        except OSError:
            vendor = ""
        found.append({"path": path, "vendor": VENDORS.get(vendor, vendor or "unknown"), "name": ""})
    return found


def cpu_name() -> str:
    try:
        return re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text()).group(1).strip()
    except (OSError, AttributeError):
        return "CPU"


def fingerprint() -> str:
    """Changes when FFmpeg, the kernel, a GPU or a GPU driver changes."""
    parts = [str(SCHEMA), run(["ffmpeg", "-version"])[1], os.uname().release, json.dumps(gpus())]
    patterns = ["/usr/share/vulkan/icd.d/*"]
    for lib in ("dri/*_drv_video.so", "libcuda.so.1", "libamfrt64.so.1", "lib[Ss]vt[Aa]v1*", "libx26*"):
        patterns += [f"/usr/lib*/{lib}", f"/usr/lib*/*-linux-gnu*/{lib}"]  # Debian has a folder per architecture
    for pattern in patterns:
        parts += [f"{p}:{os.stat(p).st_mtime_ns}" for p in sorted(glob.glob(pattern)) if os.path.exists(p)]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


class Caps:
    def __init__(self, data: dict):
        self.d = data

    # ---- queries -------------------------------------------------------
    def encoders(self, codec: str) -> list:
        """Working encoders for a codec: GPU first, then the best software one."""
        names = [n for n, e in self.d["encoders"].items() if e["ok"] and e["codec"] == codec]

        def rank(n):
            f = family(n)
            return (0, HW_ORDER.index(f)) if f else (1, PREFERRED.index(n) if n in PREFERRED else 99)
        return sorted(names, key=rank)

    def codecs(self, kind: str) -> list:
        return sorted({e["codec"] for e in self.d["encoders"].values() if e["ok"] and e["type"] == kind})

    def encoder(self, name: str) -> dict:
        return self.d["encoders"].get(name, {})

    def fits(self, codec: str, container: Container) -> bool:
        if codec in self.d["mux"].get(container.id, []):
            return True
        if container.only:
            return False
        return container.id in COPY_ONLY.get(codec, ())

    def container(self, cid: str) -> Container:
        return next(c for c in self.containers() if c.id == cid)

    def containers(self) -> list:
        known = [c for c in CONTAINERS if self.d["mux"].get(c.id, c.id in LAZY)]
        return known + [Container(**{**c, "args": tuple(c["args"]), "only": tuple(c["only"])}) for c in self.d["other"]]

    def decoder_for(self, codec: str, depth: int, pix_fmt: str, prefer: str = "") -> str:
        """GPU decode family for this kind of video, or '' for the CPU."""
        if not re.match(r"(yuvj?420p|nv12|p010)", pix_fmt or ""):
            return ""
        works = [f for f in HW_DECODE if f"{codec}:{depth}" in self.d["decode"].get(f, [])]
        return prefer if prefer in works else (works[0] if works else "")

    @property
    def device(self) -> str:
        return self.d.get("device", "")

    def gpu_name(self) -> str:
        return next((g["name"] for g in self.d["gpus"] if g["name"]), "")


# ---- scanning -----------------------------------------------------------
def _list_encoders() -> dict:
    out = run(["ffmpeg", "-hide_banner", "-encoders"])[1]
    res = {}
    for m in re.finditer(r"^ ([VAS])[A-Z.]{5} (\S+)\s+(.*)$", out, re.M):
        if m[2] in ("=",) or m[2] in SKIP:
            continue
        codec = re.search(r"\(codec (\S+)\)", m[3])
        res[m[2]] = {"type": {"V": "video", "A": "audio", "S": "subtitle"}[m[1]], "ok": False,
                     "codec": codec[1] if codec else {"flv": "flv1", "dca": "dts"}.get(m[2], m[2]), "desc": m[3]}
    return res


def _video_variants(name: str):
    """(size, extra args) to try until one works; some old codecs are picky."""
    if name == "dnxhd":
        return [("1280x720", ["-profile:v", "dnxhr_sq", "-pix_fmt", "yuv422p"])]
    if name == "dvvideo":
        return [("720x576", ["-pix_fmt", "yuv420p"])]
    extra = {"libsvtav1": ["-preset", "12"], "libaom-av1": ["-cpu-used", "8"], "librav1e": ["-speed", "10"],
             "libvpx-vp9": ["-cpu-used", "8"], "libx265": ["-x265-params", "log-level=none"]}.get(name, [])
    return [("352x288", extra), ("1280x720", extra), ("160x120", extra)]


def _audio_variants(name: str):
    if name == "g723_1":
        return [(8000, 1, ["-b:a", "6300"])]
    if name == "libopencore_amrnb":
        return [(8000, 1, ["-b:a", "12200"])]
    return [(48000, 2, []), (44100, 2, []), (44100, 1, []), (22050, 1, []), (16000, 1, []), (8000, 1, [])]


def _source(e: dict, spec) -> list:
    if e["type"] == "video":
        return ["-f", "lavfi", "-i", f"testsrc2=s={spec[0]}:r=25", "-frames:v", "5"]
    return ["-f", "lavfi", "-i", f"sine=r={spec[0]}", "-t", "0.3", "-ac", str(spec[1])]


def _test_encoder(name: str, e: dict, device: str, tmp: str) -> dict:
    flag = {"video": "-c:v", "audio": "-c:a", "subtitle": "-c:s"}[e["type"]]
    fam = family(name)
    r = {"ok": False}
    if e["type"] == "video":
        ok, info, _ = run(["ffmpeg", "-hide_banner", "-h", f"encoder={name}"])
        m = re.search(r"Supported pixel formats: (.+)", info)
        r["pix_fmts"] = m[1].split() if m else []
    if fam:
        if fam == "vaapi" and not device:
            return {**r, "why": "no GPU render device found"}
        depths, r["why"] = [], ""
        for depth, fmt in ((8, "nv12"), (10, "p010le")):
            vf = f"format={fmt}" + (",hwupload" if fam in ("vaapi", "vulkan") else "")
            # Decode the result as well: an encoder that writes garbage does not count.
            out = f"{tmp}/{name}{depth}.mkv"
            ok, _, err = run([*FF, *device_args(fam, device), "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25",
                              "-frames:v", "8", "-vf", vf, flag, name, out])
            if ok:
                ok, probe, err = run(["ffprobe", "-v", "error", "-select_streams", "v", "-count_frames",
                                      "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", out])
                ok = ok and probe.strip().strip(",") == "8"
            if ok:
                depths.append(depth)
            elif depth == 8:
                r["why"] = reason(err)
                break
        return {**r, "ok": bool(depths), "depths": depths}
    if e["type"] == "subtitle":
        ok, _, err = run([*FF, "-i", f"{tmp}/t.srt", flag, name, "-f", "null", "-"])
        return {**r, "ok": ok, "why": "" if ok else reason(err)}
    why = ""
    for spec in _video_variants(name) if e["type"] == "video" else _audio_variants(name):
        ok, _, err = run([*FF, *_source(e, spec), flag, name, *spec[-1], "-strict", "-2", "-f", "null", "-"])
        if ok:
            return {**r, "ok": True, "spec": list(spec)}
        why = why or reason(err)
    return {**r, "why": why}


def _test_mux(c: Container, codec: str, name: str, e: dict, tmp: str) -> bool:
    """Write a tiny file and make sure it reads back: same codec, full length, no errors."""
    if c.muxer == "image2":
        return True
    out = f"{tmp}/{c.id}-{codec}.{c.ext}"
    flag = {"video": "-c:v", "audio": "-c:a", "subtitle": "-c:s"}[e["type"]]
    if e["type"] == "subtitle":
        # Video formats need a picture track for the subtitles to belong to.
        src, extra = ["-i", f"{tmp}/t.srt"], []
    else:
        src, extra = _source(e, e["spec"]), e["spec"][-1]
    ok, _, _ = run([*FF, *src, flag, name, *extra, *c.args, "-strict", "-2", "-f", c.muxer, out], timeout=15)
    if not ok:
        return False
    ok, _, text = run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "level+info", "-i", out, "-f", "null", "-"])
    try:
        os.unlink(out)
    except OSError:
        pass
    found = re.search(r"Input #0.*?Stream #0:0.*?: (?:Video|Audio|Subtitle): (\w+)", text, re.S)
    # Animated WebP has a codec name of its own.
    if not found or found[1] not in (codec, codec + "_anim"):
        return False
    if e["type"] == "subtitle":
        return True
    length = re.findall(r"time=00:00:(\d+\.\d+)", text)
    return ok and not re.search(r"\[(error|fatal)\]", text) and bool(length) and float(length[-1]) > 0.1


def _test_decode(fam: str, codec: str, depth: int, sample: str, device: str) -> bool:
    if fam == "vaapi" and not device:
        return False
    # hwdownload fails on ordinary frames, so a silent fallback to the CPU cannot pass.
    return run([*FF, *device_args(fam, device), "-hwaccel", fam, "-hwaccel_device", DEVICE_NAME[fam],
                "-hwaccel_output_format", fam, "-i", sample, "-vf",
                f"hwdownload,format={'nv12' if depth == 8 else 'p010le'}", "-f", "null", "-"], timeout=15)[0]


def _other_containers() -> list:
    """Every remaining FFmpeg output format that has a file extension."""
    out = run(["ffmpeg", "-hide_banner", "-muxers"])[1]
    seen = {c.muxer for c in CONTAINERS} | {"null", "mp2", "psp", "ismv", "f4v", "oga", "spx", "mpeg", "dvd", "svcd"}
    names = [m[1] for m in re.finditer(r"^\s+E\s+(\S+)", out, re.M) if m[1] not in seen]

    def info(n):
        text = run(["ffmpeg", "-hide_banner", "-h", f"muxer={n}"])[1]
        ext = re.search(r"Common extensions: ([^.,]+)", text)
        label = re.search(r"Muxer \S+ \[(.+)\]", text)
        return {"id": "x-" + n, "label": f"{label[1] if label else n} (.{ext[1]})", "ext": ext[1], "muxer": n,
                "kind": "other", "args": [], "only": [], "cover": ""} if ext else None
    with ThreadPoolExecutor(8) as ex:
        return [i for i in ex.map(info, names) if i]


def scan(progress=lambda text, done, total: None) -> Caps:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("FFmpeg is not installed")
    data = {"fingerprint": fingerprint(), "gpus": gpus(), "cpu": cpu_name(), "decode": {}, "mux": {},
            "version": run(["ffmpeg", "-version"])[1].split("\n")[0], "encoders": _list_encoders(), "filters": {}}
    workers = max(2, (os.cpu_count() or 4) // 2)
    with tempfile.TemporaryDirectory(prefix="transcode-scan-") as tmp:
        Path(tmp, "t.srt").write_text(SRT)
        data["device"] = _pick_device(data["gpus"])
        enc = data["encoders"]

        def batch(ex, label, jobs, store):
            futures = {ex.submit(fn, *a): key for key, fn, *a in jobs}
            for i, f in enumerate(as_completed(futures), 1):
                store(futures[f], f.result())
                progress(label, i, len(futures))

        with ThreadPoolExecutor(workers) as cpu, ThreadPoolExecutor(3) as gpu:
            hw = [n for n in enc if family(n)]
            sw = [n for n in enc if not family(n)]
            batch(cpu, "Testing software encoders", [(n, _test_encoder, n, enc[n], data["device"], tmp) for n in sw],
                  lambda n, r: enc[n].update(r))
            batch(gpu, "Testing GPU encoders", [(n, _test_encoder, n, enc[n], data["device"], tmp) for n in hw],
                  lambda n, r: enc[n].update(r))

            samples = []
            for codec, (name, args) in DECODE_SAMPLES.items():
                if not enc.get(name, {}).get("ok"):
                    continue
                for depth, fmt in ((8, "yuv420p"), (10, "yuv420p10le")):
                    if fmt in enc[name]["pix_fmts"] or not enc[name]["pix_fmts"]:
                        samples.append((f"{codec}:{depth}", name, args, fmt, f"{tmp}/dec-{codec}{depth}.mkv"))
            made = {}
            batch(cpu, "Preparing decoder tests", [
                (s[0], run, [*FF, "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25", "-frames:v", "5", "-pix_fmt", s[3],
                             "-c:v", s[1], *s[2], s[4]]) for s in samples], lambda k, r: made.update({k: r[0]}))
            jobs = []
            for f in HW_DECODE:
                data["decode"][f] = []
                for key, *_, path in samples:
                    if made.get(key):
                        codec, depth = key.split(":")
                        jobs.append(((f, key), _test_decode, f, codec, int(depth), path, data["device"]))
            batch(gpu, "Testing GPU decoders", jobs, lambda k, ok: ok and data["decode"][k[0]].append(k[1]))

            caps = Caps(data)
            jobs = []
            for c in CONTAINERS:
                if c.id in LAZY:
                    continue
                data["mux"][c.id] = []
                kinds = {"video": ("video", "audio", "subtitle"), "audio": ("audio",), "image": ("video",),
                         "subtitle": ("subtitle",)}[c.kind]
                for kind in kinds:
                    for codec in caps.codecs(kind):
                        soft = [n for n in caps.encoders(codec) if not family(n)]
                        if soft and (not c.only or codec in c.only):
                            jobs.append(((c.id, codec), _test_mux, c, codec, soft[0], enc[soft[0]], tmp))
            batch(cpu, "Testing which formats hold which codecs", jobs,
                  lambda k, ok: ok and data["mux"][k[0]].append(k[1]))
            data["other"] = _other_containers()

        vulkan = run([*FF, "-f", "lavfi", "-i", "testsrc2=s=320x240", "-frames:v", "2", "-vf",
                      "libplacebo=tonemapping=auto:format=yuv420p", "-f", "null", "-"])[0]
        filters = run(["ffmpeg", "-hide_banner", "-filters"])[1]
        data["filters"] = {"libplacebo": vulkan, **{f: f" {f} " in filters for f in
                                                    ("zscale", "subtitles", "bwdif", "loudnorm")}}
    save(data)
    return Caps(data)


def save(data: dict) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    tmpfile = CACHE / "caps.json.tmp"
    tmpfile.write_text(json.dumps(data))
    tmpfile.replace(CACHE / "caps.json")


def _pick_device(found: list) -> str:
    """First render node with a working VAAPI driver; also fills in GPU names."""
    best = ""
    for g in found:
        ok, _, err = run(["ffmpeg", "-hide_banner", "-v", "verbose", "-init_hw_device", f"vaapi=va:{g['path']}",
                          "-f", "lavfi", "-i", "nullsrc", "-frames:v", "1", "-f", "null", "-"])
        m = re.search(r"driver: .* for (.+?) \(", err) or re.search(r"VAAPI driver: (.+)", err)
        g["name"] = (m[1] if m else g["vendor"] + " GPU").strip(". ")
        g["vaapi"] = ok
        if ok and not best:
            best = g["path"]
    return best


def cached() -> Caps | None:
    try:
        data = json.loads((CACHE / "caps.json").read_text())
    except (OSError, ValueError):
        return None
    return Caps(data) if data.get("fingerprint") == fingerprint() else None


def learn_container(caps: Caps, c: Container) -> None:
    """Test a rarely used container the first time somebody picks it."""
    if c.id in caps.d["mux"]:
        return
    enc, found = caps.d["encoders"], []
    with tempfile.TemporaryDirectory(prefix="transcode-scan-") as tmp, ThreadPoolExecutor(8) as ex:
        Path(tmp, "t.srt").write_text(SRT)
        jobs = {}
        for kind in ("video", "audio", "subtitle"):
            for codec in caps.codecs(kind):
                soft = [n for n in caps.encoders(codec) if not family(n)]
                if soft and (not c.only or codec in c.only):
                    jobs[codec] = ex.submit(_test_mux, c, codec, soft[0], enc[soft[0]], tmp)
        found = [codec for codec, f in jobs.items() if f.result()]
    caps.d["mux"][c.id] = found
    save(caps.d)
