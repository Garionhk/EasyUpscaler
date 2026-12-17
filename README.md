# EasyUpscaler

**Upscale videos of any length with RelayVSR (×2 or ×4), using the ComfyUI you already have for EasyAI.**

RelayVSR is a real-world video super-resolution model: a large generator (adapted from Wan 2.2)
draws detailed keyframes and a small "flash" network carries that detail to every frame. It runs
natively in ComfyUI, but one ComfyUI run can only hold a few seconds to a minute of video in
memory, and the public demo stops at 65 frames.

EasyUpscaler removes that limit. It cuts the video into chunks, upscales them one by one in ComfyUI,
checks each result, and joins them back together with the original sound. A 20-minute video is
just a longer queue.

![Windows](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-blue)
![ComfyUI](https://img.shields.io/badge/ComfyUI-0.45.0%2B%20(tested%200.48.2)-orange)
![License](https://img.shields.io/badge/license-Apache%202.0-green)

## What's new in v1.2.0

- **EasyUpscaler Setup.** One file installs everything: it finds your EasyAI folder, puts
  `EasyUpscaler.exe` beside `EasyAI.exe`, connects it to EasyAI's ComfyUI, and downloads the
  RelayVSR models (×2, ×4 or both). Models you already have are not downloaded again, a stopped
  download carries on, and every file is checked before use.
- **At home in the EasyAI folder.** Installed there, EasyUpscaler keeps its settings, queue and
  videos in an `EasyUpscaler` folder of its own, away from EasyAI's. The portable zip works as
  before, with everything beside the exe.
- The library folder is now called `EasyUpscaler_internal` (it was `_internal`).

## What's new in v1.1.0

- **RealVSR is now EasyUpscaler**, to sit with the rest of the EasyAI family. The
  program, the exe and this repository are renamed (the old
  `github.com/Garionhk/RealVSR` address redirects here). To keep your settings and any
  unfinished jobs, unzip EasyUpscaler into your old RealVSR folder (they live beside the
  exe), then delete RealVSR.exe; a language chosen in RealVSR is carried over either way. Finished
  videos are now named `…_EasyUpscaler_x2.mp4`. The model is still **RelayVSR**.
- **Tested on ComfyUI 0.48.2**, the version EasyAI 1.3.0 installs and every Easy*
  program now shares. The RelayVSR workflow was checked against it node for node and
  needed no change. The minimum stays **0.45.0**, the first ComfyUI with the RelayVSR
  nodes built in.

## Features

- **Any length.** Chunks are as long as your memory allows (default 30 s). Joins are moved onto
  scene cuts where possible, so they cannot be seen.
- **Clean joins.** Joins that are not on a cut share 16 overlap frames and get a short
  cross-fade. Every source frame is written exactly once, so the result has the same frame count
  as the original.
- **Original audio, untouched.** The sound is never cut into pieces. The full track from your
  source is put back on the finished video, so there are no clicks and no drift.
- **Checked, not trusted.** Each upscaled chunk must have the right size, frame rate and frame
  count before it is used. A chunk that runs out of memory is split in half and retried.
- **Stop and resume.** Close the app or lose power: finished chunks are kept and work continues
  from the next one.
- **Batch queue.** Line up as many videos as you like.
- **Test preview and compare.** Upscale a few seconds first, then compare before/after with a
  wipe slider. For finished videos, jump straight to every join to check it.
- **Shrink first.** Optional pre-downscale (1080p / 720p / 540p / 480p). RelayVSR restores most
  detail from genuinely low-resolution input, and it keeps the output size sensible.
- **Handles real-world files.** Variable frame rate becomes constant, phone rotation is
  respected, and a source with no audio is fine.
- **Re-join.** Change the codec, quality or cross-fade and rebuild the final file without
  upscaling again.
- **Same look as EasyAI.** Shares EasyAI's ComfyUI settings, so there is only one AI engine to
  install.

## Installation

See **[INSTALL.md](INSTALL.md)** for the full guide. In short:

1. Have **EasyAI** with **ComfyUI 0.45.0 or newer** and an NVIDIA GPU. EasyUpscaler is tested on
   **0.48.2**, the version EasyAI 1.3.0 and later install.
2. Download **`EasyUpscaler Setup.exe`** from
   [Releases](https://github.com/Garionhk/EasyUpscaler/releases) and run it.
3. Check the EasyAI folder it found, tick ×2 and/or ×4 (about 4.9 GB each), and press **Install**.
4. Start `EasyUpscaler.exe`, which is now beside `EasyAI.exe`.

Without EasyAI, use the portable `EasyUpscaler-v1.2.0-win64.zip` with any ComfyUI.

## How to use

1. **Upscale** tab: drag videos into the list.
2. Pick **×2** or **×4**, and an input size. The line under it shows the output size, for
   example `960×540 → 1920×1080`.
3. Optional: **Test preview** a few seconds and press **Compare before / after**.
4. Press **Add to queue & start**. Progress, the chunk count and the time left are shown in the
   **Queue** tab.
5. The finished file is saved as `<name>_EasyUpscaler_x2.mp4` in the `output` folder, with a
   `.seams.txt` beside it listing every join.

## How long does it take?

Measured on an RTX A4000 (16 GB): about **10 megapixels of output per second**. For a 20-minute,
30 fps video at ×2:

| Input | Output | Approximate time |
|---|---|---|
| 540p | 1080p | 2–2.5 hours |
| 720p | 1440p | about 4 hours |
| 1080p | 4K | 9 hours or more |

Your own numbers come from a Test preview. The Queue shows a live estimate after the first
chunk.

## How it works

```
source video
  │  read once: constant frame rate, rotation, scene-cut scan          (EasyUpscaler)
  ▼
chunk plan ── joins moved onto scene cuts; others get 16-frame overlap   (EasyUpscaler)
  ▼
for each chunk:  lossless chunk file → ComfyUI RelayVSR → check size / fps / frames
  ▼
join: straight cut at scene cuts, cross-fade at overlaps → one video   (EasyUpscaler)
  ▼
original full audio track muxed back on → finished file + seams.txt    (EasyUpscaler)
```

ComfyUI only does the upscaling. Splitting, checking, joining and audio are done by EasyUpscaler
itself with PyAV and ffmpeg.

## Running from source

```powershell
git clone https://github.com/Garionhk/EasyUpscaler.git
cd EasyUpscaler
python -m pip install -r requirements.txt
python EasyUpscaler.py
```

Or double-click `EasyUpscaler.bat`, which installs the libraries the first time. Python 3.10 or newer
is needed.

Tests (no ComfyUI needed): `python -m pytest`

Build the Windows app: double-click `Build EXE.bat`. The results are `dist\EasyUpscaler\` and
`dist\EasyUpscaler Setup.exe`, which has the program inside it.

## Project layout

| Path | What |
|---|---|
| `app/vsr/` | The pipeline, free of Qt: `media` (reading, constant frame rate, scene cuts, encoding), `planner`, `graph`, `job` (runner and resume), `join` (join and audio), `models`, `readiness` |
| `app/comfy/` | ComfyUI client and launcher (shared with EasyAI) |
| `app/ui/` | Main window, Upscale and Queue tabs, compare view, dialogs |
| `setup/` | EasyUpscaler Setup: the steps, its window, and the resuming downloader |
| `workflows/relayvsr_api.json` | The official RelayVSR ComfyUI template, flattened to API format |
| `tests/` | Unit tests |

## Limitations

- v1 writes 8-bit SDR video. 10-bit and HDR sources are converted, with a warning.
- Chunk length is limited by system RAM, because ComfyUI keeps a whole chunk in memory.
  ×4 to 4K gets short chunks (a few seconds each) on a 32 GB machine.
- Windows only (it starts ComfyUI the way EasyAI does).

## Credits

- [RelayVSR](https://huggingface.co/kopper/RelayVSR) by kopperx, with ComfyUI packaging by
  [Comfy-Org](https://huggingface.co/Comfy-Org/RelayVSR) (Apache 2.0).
- [ComfyUI](https://github.com/comfyanonymous/ComfyUI), [PyAV](https://github.com/PyAV-Org/PyAV),
  [FFmpeg](https://ffmpeg.org/) (via imageio-ffmpeg), and [Qt for Python](https://www.qt.io/qt-for-python).

## License

Apache License 2.0. See [LICENSE](LICENSE).
