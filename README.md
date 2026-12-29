# Transcode Everything

A Linux desktop app for converting video, audio, pictures and subtitles with FFmpeg. You pick what happens to each
track in a file: copy it, convert it, or leave it out.

## Install

You need FFmpeg, Python 3.11+ and PySide6. On Arch:

    sudo pacman -S ffmpeg pyside6

GPU encoding also needs your video driver (`mesa`, `intel-media-driver` or `nvidia-utils`).

Clone the repo and run it:

    ./transcode-everything [files...]

`./install-launcher` adds it to your application menu, and `./install-launcher --remove` takes it out again. The menu
entry points at the folder you cloned, so run it again if you move the folder.

## Usage

The first start takes about 15 seconds while the app tries out your FFmpeg encoders and GPU. After that it only lists
the ones that worked. `./transcode-everything --scan` prints the list.

Tracks are copied when the new format can hold them and converted when it can't. Finished files get a quick check for
damage, and existing files are never overwritten.

To trim, drag the ends of the timeline or type the times. "Trim without re-encoding" is fast and lossless, but the
video has to start at a keyframe, so you may get a few seconds extra at the beginning. The timeline shows where it
will start.

## Known limits

- I've only tested GPU encoding on AMD. NVIDIA and Intel are supported on paper.
- Blu-ray and DVD subtitles are images. They can be copied or burned in, but not converted to text.
- Re-encoding Dolby Vision or HDR10+ may leave you with plain HDR10.
- Trimming an MPG without re-encoding can garble the first moments of sound.
- DRM-protected files and encrypted discs don't work.

## Tests

    python -m pytest tests

They convert real files, so they take a couple of minutes.

## Contributing

Found something broken? Feel free to open a pull request that fixes it. Please don't open issues without a fix.

## License

MIT
