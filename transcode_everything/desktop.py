"""The little things a long conversion wants from the desktop. All of it is optional."""
from __future__ import annotations

import shutil
import subprocess


class Awake:
    """Keeps the computer from going to sleep. The screen may still turn off."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None

    def hold(self, on: bool) -> None:
        if not on:
            if self.proc:
                self.proc.stdin.close()
                self.proc.wait()
            self.proc = None
        elif not self.proc and shutil.which("systemd-inhibit"):
            # "cat" ends when this pipe closes, so the lock also goes away if the app is killed.
            # Its own session keeps it clear of Ctrl+C and of password questions in the terminal.
            self.proc = subprocess.Popen(
                ["systemd-inhibit", "--what=sleep", "--who=Transcode Everything", "--why=Converting files", "cat"],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def notify(title: str, text: str) -> None:
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "Transcode Everything", "-i", "video-x-generic", title, text],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
