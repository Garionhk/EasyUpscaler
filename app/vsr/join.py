"""Joining upscaled chunks and putting the original sound back - all in EasyUpscaler.

Join rule at an overlap seam (shared frames S[0..pre-1], cross-fade C):
the previous chunk supplies S[0..pre-C-1] (it has full context there), then
S[pre-C..pre-1] are a linear blend previous -> next, then the next chunk's own
core follows. Every source frame is written exactly once, so the frame count
of the result always equals the source's.
"""
from __future__ import annotations

import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Callable

import numpy as np

from app.vsr import media
from app.vsr.planner import Chunk, SEAM_OVERLAP


class JoinError(Exception):
    pass


def hold_for(chunks: list[Chunk], k: int, crossfade: int) -> int:
    """How many trailing frames of chunk k are blended into chunk k+1."""
    if k + 1 >= len(chunks):
        return 0
    nxt = chunks[k + 1]
    return min(crossfade, nxt.pre) if nxt.seam == SEAM_OVERLAP else 0


def join(chunks: list[Chunk], paths: list[Path], out_path: Path, width: int, height: int,
         fps: Fraction, codec: str = "libx264", crf: float = 18, crossfade: int = 8,
         progress: Callable[[int, int], None] | None = None,
         should_stop: Callable[[], bool] | None = None,
         reader=media.read_rgb_frames) -> int:
    total = sum(c.core for c in chunks)
    written = 0
    held: list[np.ndarray] = []
    with media.FrameWriter(out_path, width, height, fps, codec=codec, crf=crf) as w:
        for k, (ch, path) in enumerate(zip(chunks, paths)):
            frames = reader(path)

            def take(what: str) -> np.ndarray:
                try:
                    f = next(frames)
                except StopIteration:
                    raise JoinError(f"Chunk {k + 1} ({Path(path).name}) is shorter than "
                                    f"planned while reading {what}.") from None
                if f.shape[0] != height or f.shape[1] != width:
                    raise JoinError(f"Chunk {k + 1} is {f.shape[1]}x{f.shape[0]}, "
                                    f"expected {width}x{height}.")
                return f

            c_here = len(held)
            for _ in range(ch.pre - c_here):          # context frames we do not use
                take("context")
            for j in range(c_here):                    # cross-fade
                b = take("cross-fade")
                t = (j + 1) / (c_here + 1)
                mix = held[j].astype(np.float32) * (1 - t) + b.astype(np.float32) * t
                w.write(np.clip(mix + 0.5, 0, 255).astype(np.uint8))
                written += 1
            held = []
            keep_back = hold_for(chunks, k, crossfade)
            core_count = ch.core
            for i in range(core_count):
                if should_stop and should_stop():
                    raise InterruptedError
                f = take("frames")
                if i >= core_count - keep_back:
                    held.append(f)
                else:
                    w.write(f)
                    written += 1
                if progress and written % 25 == 0:
                    progress(written, total)
            # A chunk with extra frames would shift everything after it.
            extra = next(frames, None)
            if extra is not None:
                raise JoinError(f"Chunk {k + 1} has more frames than planned.")
        if held:
            raise JoinError("Internal error: frames held back after the last chunk.")
    if written != total:
        raise JoinError(f"Joined {written} frames, expected {total}.")
    return written


# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------
def ffmpeg_exe() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    flags = 0x08000000 if sys.platform == "win32" else 0   # CREATE_NO_WINDOW
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                          creationflags=flags)


def mux_audio(video_only: Path, source: Path, out_path: Path, audio_offset: float = 0.0,
              start_seconds: float | None = None, duration: float | None = None) -> None:
    """Put the source's full original audio track on the joined video.

    ``audio_offset`` = source audio start - source video start, so sound keeps
    the sync it had in the original. ``start_seconds``/``duration`` cut the audio
    for a preview range.
    """
    exe = ffmpeg_exe()
    src_args: list[str] = []
    shift = audio_offset - (start_seconds or 0.0)
    if start_seconds:
        src_args += ["-ss", f"{start_seconds:.6f}"]
    elif shift < -0.0005:
        src_args += ["-ss", f"{-shift:.6f}"]
    if shift > 0.0005 and not start_seconds:
        src_args = ["-itsoffset", f"{shift:.6f}"] + src_args
    tail = ["-t", f"{duration:.6f}"] if duration else []
    base = [exe, "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(video_only), *src_args, "-i", str(source),
            "-map", "0:v:0", "-map", "1:a:0?", "-c:v", "copy"]
    tmp = out_path.with_name(out_path.stem + ".mux" + out_path.suffix)
    for audio in (["-c:a", "copy"], ["-c:a", "aac", "-b:a", "256k"]):
        r = _run(base + audio + tail + ["-movflags", "+faststart", str(tmp)])
        if r.returncode == 0:
            tmp.replace(out_path)
            return
    raise JoinError("Could not add the original audio: " + (r.stderr or "").strip()[-400:])
