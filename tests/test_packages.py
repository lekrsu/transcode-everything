from pathlib import PurePath
from types import SimpleNamespace

import pytest

from transcode_everything import caps as C
from transcode_everything import packages


@pytest.mark.parametrize("family", ["arch", "debian", "fedora", ""])
def test_advice_fits_the_distribution(monkeypatch, family):
    monkeypatch.setattr(packages, "distro", lambda: family)
    monkeypatch.setattr(packages.shutil, "which", lambda name: f"/usr/bin/{name}")
    found = packages.advise(C.Caps({"gpus": [], "encoders": {}, "filters": {}}))
    assert len(found) == 2
    for a in found:
        assert ("ffmpeg-full" in a.why) == (family == "arch")
        assert a.command == ("paru -S ffmpeg-full" if family == "arch" else "")


@pytest.mark.parametrize("path", ["/usr/lib/libx265.so.215", "/usr/lib/x86_64-linux-gnu/libx265.so.215",
                                  "/usr/lib/x86_64-linux-gnu/libSvtAv1Enc.so.2", "/usr/lib/x86_64-linux-gnu/libcuda.so.1",
                                  "/usr/lib/x86_64-linux-gnu/dri/iHD_drv_video.so"])
def test_a_changed_library_means_a_new_scan(monkeypatch, path):
    changed = [1]
    with monkeypatch.context() as m:
        m.setattr(C, "run", lambda *a, **k: (True, "ffmpeg", ""))
        m.setattr(C, "gpus", lambda: [])
        m.setattr(C.glob, "glob", lambda p: [path] if PurePath(path).match(p) else [])
        m.setattr(C.os.path, "exists", lambda p: True)
        m.setattr(C.os, "stat", lambda p: SimpleNamespace(st_mtime_ns=changed[0]))
        before = C.fingerprint()
        changed[0] = 2
        after = C.fingerprint()
    assert before != after
