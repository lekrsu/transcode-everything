# Transcode Everything

A Linux desktop app for converting video, audio, pictures and subtitles with FFmpeg. You pick what happens to each
track in a file: copy it, convert it, or leave it out.

![The main window: a video with its format, track settings and timeline, each on a card](docs/screenshot.webp)

## Install

You need FFmpeg, Python 3.11+ and PySide6.

On Debian 13 or newer:

    sudo apt install ffmpeg python3-pyside6.qtwidgets

On Arch:

    sudo pacman -S ffmpeg pyside6

Optional: for faster converting on the GPU, install the driver for yours.

- AMD: `mesa-va-drivers` on Debian, `mesa` on Arch
- Intel: `intel-media-va-driver-non-free` on Debian, `intel-media-driver` on Arch
- NVIDIA: `nvidia-driver` on Debian, `nvidia-utils` on Arch

On Debian, the Intel and NVIDIA ones need `contrib non-free` in your APT sources.

Clone the repo and run it:

    ./transcode-everything [files...]

`./install-launcher` adds it to your application menu, and `./install-launcher --remove` takes it out again. The menu
entry points at the folder you cloned, so run it again if you move the folder.

## Usage

The first start takes about 15 seconds, or a few minutes on an older laptop, while the app tries out your FFmpeg
encoders and GPU. After that it only lists the ones that worked. `./transcode-everything --scan` prints the list.

One press picks a format, or a codec and whether the GPU or the CPU makes it. "Advanced" adds the less common codecs,
your own FFmpeg options and the finished command.

Tracks are copied when the new format can hold them and converted when it can't. Finished files get a quick check for
damage, and existing files are never overwritten.

To trim, drag the ends of the timeline or type the times. "Trim without re-encoding" is fast and lossless, but the
video has to start at a keyframe, so you may get a few seconds extra at the beginning. The timeline shows where it
will start.

"Try a sample" converts 20 seconds from the middle and plays them, so you can judge quality and size first.

To join files, add them, select the ones you want and press "Join". Drag the clips to change their order. Files that match
are joined without quality loss; otherwise everything is converted to match the first clip. A file you trimmed before
joining stays trimmed. Pictures can be joined too: select one in the row of clips to set how long it is shown.

To convert without the window, say what you want with `--to` or `--preset`:

    ./transcode-everything --to mp4 --video hevc --resolution 1080 holiday/*.mov
    ./transcode-everything --preset small --out ~/converted recordings/

Add `--join` to make one file out of all of them. `--help` lists the rest.

## Known limits

- I've only tested GPU encoding on AMD and Intel (VAAPI). NVIDIA is supported on paper.
- On Debian 13, AV1 can overshoot a target size, and animated WebP isn't offered.
- Blu-ray and DVD subtitles are images. They can be copied or burned in, but not converted to text.
- Re-encoding Dolby Vision or HDR10+ may leave you with plain HDR10.
- Trimming an MPG without re-encoding can garble the first moments of sound.
- DRM-protected files and encrypted discs don't work.

## Tests

    python3 -m pytest tests

On Debian they also need `sudo apt install python3-pytest python3-pyside6.qttest`; on Arch, `python-pytest`.
They convert real files, so they take a couple of minutes.

## Contributing

Found something broken? Feel free to open a pull request that fixes it.

## License

MIT
