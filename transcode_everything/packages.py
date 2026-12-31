"""Work out which system packages would unlock more. Only suggests; never installs."""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .caps import Caps

# what -> package name per distribution family
NAMES = {
    "ffmpeg": {"arch": "ffmpeg", "debian": "ffmpeg", "fedora": "ffmpeg"},
    "amd": {"arch": "mesa", "debian": "mesa-va-drivers", "fedora": "mesa-va-drivers-freeworld"},
    "intel": {"arch": "intel-media-driver", "debian": "intel-media-va-driver-non-free", "fedora": "intel-media-driver"},
    "nvidia": {"arch": "nvidia-utils", "debian": "nvidia-driver", "fedora": "akmod-nvidia"},
    "vk-amd": {"arch": "vulkan-radeon", "debian": "mesa-vulkan-drivers", "fedora": "mesa-vulkan-drivers"},
    "vk-intel": {"arch": "vulkan-intel", "debian": "mesa-vulkan-drivers", "fedora": "mesa-vulkan-drivers"},
}
INSTALL = {"arch": "sudo pacman -S {}", "debian": "sudo apt install {}", "fedora": "sudo dnf install {}"}


@dataclass
class Advice:
    level: str  # needed | useful | optional
    title: str
    why: str
    command: str


def distro() -> str:
    try:
        text = Path("/etc/os-release").read_text()
    except OSError:
        return ""
    ids = " ".join(re.findall(r'^ID(?:_LIKE)?="?([^"\n]+)', text, re.M))
    return next((f for f, keys in (("arch", ("arch",)), ("debian", ("debian", "ubuntu")), ("fedora", ("fedora", "rhel")))
                 if any(k in ids for k in keys)), "")


def command(what: str) -> str:
    d = distro()
    return INSTALL[d].format(NAMES[what][d]) if d else ""


def advise(caps: Caps | None) -> list:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return [Advice("needed", "FFmpeg", "It does all the converting. Nothing works without it.", command("ffmpeg"))]
    if caps is None:
        return []
    out = []
    for g in caps.d["gpus"]:
        v = {"AMD": "amd", "Intel": "intel", "NVIDIA": "nvidia"}.get(g["vendor"])
        works = g.get("vaapi") if v != "nvidia" else any(e["ok"] for n, e in caps.d["encoders"].items()
                                                          if n.endswith("_nvenc"))
        if v and not works:
            out.append(Advice("useful", f"{g['vendor']} video driver",
                              f"{g['name']} was found, but it cannot decode or encode video yet.", command(v)))
        elif v in ("amd", "intel") and not caps.d["filters"].get("libplacebo"):
            out.append(Advice("useful", "Vulkan driver", "Turns HDR into SDR on the GPU, with better colours.",
                              command("vk-" + v)))
    aur = "paru -S {}" if shutil.which("paru") else "yay -S {}" if shutil.which("yay") else ""
    arch = distro() == "arch"
    full = aur.format("ffmpeg-full") if aur and arch else ""
    if not caps.encoders("vvc"):
        out.append(Advice("optional", "H.266 / VVC encoder",
                          "This FFmpeg cannot write H.266. A build with libvvenc can" +
                          ("; on Arch that is ffmpeg-full from the AUR. It replaces the normal ffmpeg package and "
                           "takes long to build." if arch else "."), full))
    if "libfdk_aac" not in caps.d["encoders"]:
        out.append(Advice("optional", "Fraunhofer AAC encoder",
                          "Slightly better AAC at low bitrates. The built-in encoder is fine at normal ones. " +
                          ("Also part of ffmpeg-full." if arch else "Needs an FFmpeg built with libfdk_aac."), full))
    return out
