# Transcode Everything

Anything to anything. Drop in a file, see every track inside it, and choose what each one becomes.

    ./transcode-everything [files...]
    ./transcode-everything --scan     # print what this computer can do
    ./install-launcher                # add it to the application menu

## How it decides

- **It tests instead of guessing.** On first start it runs every FFmpeg encoder, GPU decoder and common
  codec/format pairing for real, and offers only what worked. This takes about 15 seconds. The result is kept in
  `~/.cache/transcode-everything` and redone when FFmpeg, the kernel or a driver changes. Rare formats are tested
  the first time you pick them.
- **It copies when it can.** Changing MKV to MP4 re-encodes only the tracks MP4 cannot hold.
- **It checks the result.** FFmpeg can report success on a broken file, so each result is decoded at up to three
  points and compared with the source.
- **It never overwrites.** Unfinished files are hidden, and deleted if you stop or something fails.

## Needs

FFmpeg, Python 3.11 or newer, and PySide6. On Arch: `sudo pacman -S ffmpeg pyside6`, plus a video driver for the
GPU (`mesa`, `intel-media-driver` or `nvidia-utils`). *This computer → Packages* in the app lists what is missing.
The app never installs anything.

## Limits

- Tested on AMD (VAAPI and Vulkan). NVENC, Quick Sync and AMF follow FFmpeg's documentation but have not been run.
- Image subtitles (Blu-ray, DVD) can be copied or burned in, not turned into text.
- Re-encoding Dolby Vision or HDR10+ may keep only the basic HDR10 layer.
- Encrypted discs and DRM-protected files cannot be read.

## Code

| File | Does |
| --- | --- |
| `caps.py` | Tests the machine |
| `formats.py` | Names, containers, quality settings per encoder |
| `probe.py` | Reads files |
| `plan.py` | Decides per track and builds FFmpeg commands |
| `runner.py` | Runs, pauses, cancels, verifies |
| `packages.py` | Suggests packages |
| `app.py`, `cards.py`, `picker.py` | The window |

Tests convert real files: `python -m pytest tests`
