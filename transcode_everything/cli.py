"""The command line. Works without PySide6 unless the window is wanted."""
from __future__ import annotations

import argparse
import os
import signal
import sys

from . import caps as C
from . import plan as P
from .desktop import Awake
from .formats import NORMAL_FORMATS, codec_name, knobs
from .join import Clip, join
from .packages import advise, distro
from .probe import human_size, human_time, media_files, parse_time, probe
from .runner import JobError, Runner

CODEC_WORDS = {"h265": "hevc", "h266": "vvc", "x264": "libx264", "x265": "libx265", "srt": "subrip"}


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="transcode-everything", description="Convert anything to anything.",
                                 epilog="Without --to or --preset the window opens.")
    ap.add_argument("files", nargs="*", help="files or folders")
    ap.add_argument("--scan", action="store_true", help="print what this computer can do, then exit")
    g = ap.add_argument_group("convert without the window")
    g.add_argument("--to", metavar="FORMAT", help="such as mp4, mkv, mp3 or png")
    g.add_argument("--preset", choices=[k for k in P.GOALS if k != "remux"], help="one of the quick choices")
    g.add_argument("--video", metavar="CODEC", help="such as h264, hevc, av1, an FFmpeg encoder, copy or none")
    g.add_argument("--audio", metavar="CODEC", help="such as aac, opus, flac, copy or none")
    g.add_argument("--quality", type=int, metavar="N", help="video quality on the encoder's own scale")
    g.add_argument("--resolution", metavar="SIZE", help="720 for at most 720p, or an exact size such as 1280x720")
    g.add_argument("--start", metavar="TIME", help="such as 1:30 or 90")
    g.add_argument("--end", metavar="TIME")
    g.add_argument("--join", action="store_true", help="join all files into one, in the order given")
    g.add_argument("--out", metavar="FOLDER", help="where to save (default: next to each file)")
    return ap


def main() -> int:
    ap = parser()
    args = ap.parse_args()
    if args.scan:
        return print_scan()
    if args.to or args.preset:
        if not args.files:
            ap.error("no files given")
        return convert(args)
    given = [k for k in ("video", "audio", "quality", "resolution", "start", "end", "out", "join") if getattr(args, k) not in (None, False)]
    if given:
        ap.error(f"--{given[0]} needs --to or --preset")
    try:
        import PySide6.QtWidgets  # noqa: F401
    except ImportError:
        sys.exit("The window needs PySide6. Install it with:\n  " + {
            "arch": "sudo pacman -S pyside6", "debian": "sudo apt install python3-pyside6.qtwidgets",
            "fedora": "sudo dnf install python3-pyside6"}.get(distro(), "your package manager (PySide6)"))
    from .app import window
    return window(args.files)


def print_scan() -> int:
    caps = C.cached() or C.scan()
    print(caps.d["version"], f"\nGPU: {caps.gpu_name() or 'none'}\n")
    for kind, title in (("video", "Video"), ("audio", "Audio"), ("subtitle", "Subtitles")):
        print(title)
        for c in caps.codecs(kind):
            print(f"  {codec_name(c):32} {', '.join(caps.encoders(c))}")
    print("GPU decoding")
    for fam, works in caps.d["decode"].items():
        if works:
            print(f"  {fam:8} {', '.join(sorted(works))}")
    for a in advise(caps):
        print(f"\n[{a.level}] {a.title}: {a.why}" + (f"\n  {a.command}" if a.command else ""))
    return 0


def say(*text) -> None:
    print(*text, file=sys.stderr, flush=True)


def pick_track(caps: C.Caps, t: P.Track, word: str) -> None:
    word = CODEC_WORDS.get(word.lower(), word.lower())
    t.auto, t.note = False, ""
    if word in ("copy", "none"):
        t.action = "copy" if word == "copy" else "drop"
        return
    enc = caps.encoder(word)
    codec, encoder = (enc["codec"], word) if enc.get("ok") else (word, "")
    if codec not in caps.codecs(t.type):
        raise P.PlanError(f"No working {t.type} encoder called {word}. See --scan.")
    P.set_codec(caps, t, codec, encoder)


def make_plan(caps: C.Caps, media, args, container) -> P.Plan:
    plan = P.new_plan(caps, media, container or caps.container("mkv"))
    if args.preset:
        P.apply_goal(caps, plan, args.preset)
        if container:
            plan.container = container
            P.autofit(caps, plan)
    for kind, word in (("video", args.video), ("audio", args.audio)):
        for t in plan.tracks if word else []:
            if t.type == kind and t.action != "drop":
                pick_track(caps, t, word)
    encoded = [t for t in plan.tracks if t.type == "video" and t.action == "encode"]
    if (args.quality is not None or args.resolution) and not encoded:
        raise P.PlanError("The video is copied, so its quality and size stay the same. Convert it with --video.")
    for t in encoded:
        t.resolution = (args.resolution or "").lower().removesuffix("p")
        if args.quality is not None:
            k = knobs(t.encoder)
            if not k.quality or not k.lo <= args.quality <= k.hi:
                raise P.PlanError(f"{t.encoder} takes a quality from {k.lo} to {k.hi}, "
                                  f"{'higher' if k.higher_better else 'lower'} is better." if k.quality
                                  else f"{t.encoder} has no quality setting.")
            t.rate_mode, t.quality = "quality", args.quality
    plan.start, plan.end = parse_time(args.start or ""), parse_time(args.end or "")
    if args.out:
        plan.out_dir = os.path.abspath(args.out)
    return plan


def convert(args) -> int:
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)  # so that the unfinished file is deleted then too
    awake, runner, failed = Awake(), None, 0
    try:
        caps = C.cached()
        if not caps:
            say("Checking what this computer can do. This happens once.")
            caps = C.scan()
        container = None
        if args.to:
            container = next((c for c in caps.containers() if args.to.lower().lstrip(".") in (c.id, c.id.removeprefix("x-"))), None)
            if not container:
                say(f"Unknown format {args.to}. Common ones: {', '.join(sorted(NORMAL_FORMATS))}")
                return 2
            C.learn_container(caps, container)
        files = media_files(args.files)
        if not files:
            say("Nothing to convert in there.")
            return 1
        awake.hold(True)
        for path in [files] if args.join else files:
            name = f"{len(path)} files" if args.join else os.path.basename(path)

            def show(p, name=name):
                bits = [name, p.step, f"{p.fraction:.0%}" if p.fraction >= 0 else "",
                        f"{human_time(p.eta)} left" if p.eta >= 0 else ""]
                print("\r\033[K" + " · ".join(b for b in bits if b), end="", file=sys.stderr, flush=True)
            tty = sys.stderr.isatty()
            try:
                media = join([Clip(probe(f)) for f in path]) if args.join else probe(path)
                for text in media.why:
                    say(f"Converting to match the first file: {text}")
                plan = make_plan(caps, media, args, container)
                P.settle(plan)
                for w in P.check(caps, plan):
                    say(f"{name}: {w}")
                runner = Runner(caps, plan, show if tty else lambda p: None)
                r = runner.run()
            except (P.PlanError, JobError, ValueError, OSError) as e:
                failed += 1
                say(("\r\033[K" if tty else "") + f"{name}: {e}")
                continue
            if tty:
                print("\r\033[K", end="", file=sys.stderr, flush=True)
            for w in r.warnings:
                say(f"{name}: {w}")
            say(f"{name}: {human_size(plan.media.size)} → {human_size(r.size)}, took {human_time(r.seconds)}")
            print(r.output, flush=True)
    except KeyboardInterrupt:
        if runner:
            runner.cancel()
        say("\nStopped. The unfinished file was deleted.")
        return 130
    except RuntimeError as e:  # no FFmpeg
        say(e)
        return 1
    finally:
        awake.hold(False)
    return 1 if failed else 0
