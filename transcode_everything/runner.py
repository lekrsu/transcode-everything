"""Run jobs, report progress and check the result."""
from __future__ import annotations

import collections
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .caps import Caps, reason, run
from .plan import Plan, PlanError, build, settle, unique_path
from .probe import human_time, probe


class Cancelled(Exception):
    pass


class JobError(Exception):
    def __init__(self, message: str, log: str = ""):
        super().__init__(message)
        self.log = log


@dataclass
class Result:
    output: str
    size: int
    seconds: float
    warnings: list = field(default_factory=list)
    log: str = ""


@dataclass
class Progress:
    step: str
    fraction: float  # 0..1, or -1 when unknown
    speed: float = 0
    fps: float = 0
    eta: float = -1
    size: int = 0


class Runner:
    """Converts one file. cancel() and pause() may be called from another thread."""

    def __init__(self, caps: Caps, plan: Plan, on_progress=lambda p: None):
        self.caps, self.plan, self.report = caps, plan, on_progress
        self.proc: subprocess.Popen | None = None
        self.cancelled = self.paused = False
        self.lock = threading.Lock()
        self.finished = threading.Event()  # set once nothing runs and the unfinished file is gone

    def cancel(self):
        with self.lock:
            self.cancelled = True
            if self.proc and self.proc.poll() is None:
                # Asked politely, FFmpeg first finishes what it is doing, which can take very long.
                # The unfinished file is thrown away anyway. This also works while paused.
                self.proc.kill()

    def pause(self, on: bool):
        with self.lock:
            self.paused = on
            if self.proc and self.proc.poll() is None:
                self.proc.send_signal(signal.SIGSTOP if on else signal.SIGCONT)

    def run(self) -> Result:
        try:
            return self._run()
        finally:
            self.finished.set()

    def _run(self) -> Result:
        begin = time.monotonic()
        settle(self.plan)
        with tempfile.TemporaryDirectory(prefix="transcode-") as work:
            job = build(self.caps, self.plan, work)
            os.makedirs(os.path.dirname(job.output) or ".", exist_ok=True)
            notes = []
            try:
                try:
                    log = self._all(job)
                except JobError:
                    if not job.uses_gpu_decode:
                        raise
                    notes.append("The GPU could not decode this file, so the CPU did.")
                    job = build(self.caps, self.plan, work, output=job.output, force_cpu_decode=True)
                    log = self._all(job)
                if not os.path.exists(job.temp) or not os.path.getsize(job.temp):
                    raise JobError("FFmpeg finished but wrote nothing.", log)
                self.report(Progress("Checking the result", -1))
                notes += verify(self.plan, job.temp)
                if self.cancelled:
                    raise Cancelled
                final = job.output if not os.path.lexists(job.output) else unique_path(self.plan)
                os.rename(job.temp, final)
            finally:
                if os.path.exists(job.temp):
                    os.unlink(job.temp)
        return Result(final, os.path.getsize(final), time.monotonic() - begin, notes, log)

    def _all(self, job) -> str:
        return "\n".join(self._one(step, argv, job.duration) for step, argv in job.commands)

    def _one(self, step: str, argv: list, duration: float) -> str:
        argv = [argv[0], "-progress", "pipe:1", *argv[1:]]
        # If this app crashes or is killed, the kernel stops FFmpeg too.
        tied = ["setpriv", "--pdeathsig", "KILL", "--"] if shutil.which("setpriv") else []
        with self.lock:
            if self.cancelled:
                raise Cancelled
            self.proc = subprocess.Popen(tied + argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, errors="replace",
                                         env=dict(os.environ, SVT_LOG="1"))
            if self.paused:
                self.proc.send_signal(signal.SIGSTOP)
        lines = collections.deque(maxlen=300)
        reader = threading.Thread(target=lambda: lines.extend(self.proc.stderr), daemon=True)
        reader.start()
        state = {}
        self.report(Progress(step, 0 if duration else -1))
        for line in self.proc.stdout:
            key, _, value = line.strip().partition("=")
            state[key] = value
            if key != "progress":
                continue

            def num(name):
                try:
                    return float(state.get(name, "0").rstrip("x "))
                except ValueError:
                    return 0.0
            at, speed = num("out_time_us") / 1e6, num("speed")
            frac = min(1.0, max(0.0, at / duration)) if duration else -1
            eta = (duration - at) / speed if duration and speed else -1
            self.report(Progress(step, frac, speed, num("fps"), max(eta, 0) if eta != -1 else -1, int(num("total_size"))))
        code = self.proc.wait()
        reader.join(2)
        log = "$ " + " ".join(argv) + "\n" + "".join(lines)
        if self.cancelled:
            raise Cancelled
        if code:
            raise JobError(reason("".join(lines)), log)
        return log


def verify(plan: Plan, path: str) -> list:
    """Look for damage FFmpeg does not report: it can exit with 0 on a broken file."""
    try:
        out = probe(path)
    except ValueError as e:
        return [f"The result cannot be read back: {e}"]
    c, warn = plan.container, []
    if c.kind in ("subtitle", "other"):
        return []
    live = [t for t in plan.tracks if t.action in ("copy", "encode")]
    for kind in ("video", "audio", "subtitle"):
        want, got = (len([x for x in xs if x.type == kind]) for xs in (live, out.streams))
        if got < want:
            warn.append(f"Only {got} of {want} {kind} tracks are in the result.")
    if c.kind == "image":
        return warn
    if plan.duration and out.duration and abs(out.duration - plan.duration) > max(2, plan.duration * 0.02):
        warn.append(f"The result is {human_time(out.duration)} long, expected {human_time(plan.duration)}.")
    length = out.duration or plan.duration
    # Transport streams cannot be entered cleanly in the middle, so only their start is decoded.
    spots = [0.0] if c.muxer in ("mpegts", "vob") or length < 3 else [length * f for f in (0.08, 0.5, 0.9)]

    def decodes(at):
        _, _, err = run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{at:.2f}", "-i", "file:" + path,
                         "-t", "1", "-map", "0:v?", "-map", "0:a?", "-f", "null", "-"], timeout=120)
        bad = [x for x in err.splitlines() if x.strip() and "monotonically" not in x]
        return f"Damage found at {human_time(at)}: {reason(bad[0])}" if bad else ""

    first = next((t for t in live if t.type == "video"), None)
    compare = first and first.action == "encode" and not (first.crop or first.rotate or first.media.mixed)

    def similar(at):
        small = "scale=320:180,format=gray,trim=end_frame=1,settb=1/1000,setpts=0"
        real, own, then = first.media.at(first.stream, at + plan.begin)
        _, _, err = run(["ffmpeg", "-hide_banner", "-nostdin", "-ss", f"{at:.2f}", "-i", "file:" + path,
                         "-ss", f"{then:.2f}", "-i", "file:" + real.path, "-lavfi",
                         f"[0:v:0]{small}[a];[1:{own.index}]{small}[b];[a][b]ssim", "-f", "null", "-"],
                        timeout=120)
        try:
            score = float(err.split("All:")[1].split()[0])
        except (IndexError, ValueError):
            return ""
        return f"The picture at {human_time(at)} does not look like the source. Check it before deleting the original." \
            if score < 0.3 else ""

    with ThreadPoolExecutor(3) as ex:
        found = list(ex.map(decodes, spots)) + (list(ex.map(similar, spots)) if compare else [])
    return warn + [x for x in found if x][:3]


__all__ = ["Cancelled", "JobError", "PlanError", "Progress", "Result", "Runner", "verify"]
