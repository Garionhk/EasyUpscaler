"""Reading video for EasyUpscaler: probing, a constant-frame-rate frame stream,
scene-cut scanning, and the shared encoder helpers.

Everything here is done by EasyUpscaler itself (PyAV), never by ComfyUI.

Constant frame rate
-------------------
``cfr_frames`` maps every decoded frame onto output slots ``n = round((t - t0)
* fps)``, duplicating or dropping frames as needed - the same idea as ffmpeg's
``fps`` filter. For a normal constant-rate file this is the identity. Because
the same mapping is used for the scan pass, the split pass and the preview, a
frame index means the same picture everywhere.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from fractions import Fraction
from pathlib import Path
from typing import Callable, Iterator

import av
import numpy as np

#: Standard rates a variable-rate source is snapped to when it is close.
STANDARD_RATES = (Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001),
                  Fraction(30), Fraction(50), Fraction(60000, 1001), Fraction(60))


@dataclass
class SourceInfo:
    path: str
    width: int              # as displayed (after rotation)
    height: int
    fps_num: int
    fps_den: int
    duration: float         # seconds, video stream
    frames_estimate: int
    rotation: int           # degrees counter-clockwise to apply for display
    vfr: bool
    has_audio: bool
    video_start: float
    audio_start: float
    pix_fmt: str
    high_bit_depth: bool

    @property
    def fps(self) -> Fraction:
        return Fraction(self.fps_num, self.fps_den)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SourceInfo":
        return cls(**d)


def _snap_rate(rate: Fraction) -> Fraction:
    for std in STANDARD_RATES:
        if abs(float(rate) - float(std)) < 0.02 * float(std):
            return std
    return Fraction(rate).limit_denominator(1001)


def _rotation_of(stream, frame=None) -> int:
    """Degrees counter-clockwise to rotate a decoded frame for display."""
    rot = 0
    if frame is not None:
        try:
            rot = int(round(frame.rotation or 0))
        except Exception:
            rot = 0
    if not rot:
        tag = (stream.metadata or {}).get("rotate")
        if tag:
            try:
                rot = -int(tag)       # legacy tag is clockwise
            except ValueError:
                rot = 0
    rot %= 360
    return rot if rot in (0, 90, 180, 270) else 0


def probe(path: str | Path) -> SourceInfo:
    path = str(path)
    with av.open(path) as c:
        vs = c.streams.video[0]
        avg = vs.average_rate or vs.guessed_rate or vs.base_rate or Fraction(25)
        guessed = vs.guessed_rate or avg
        vfr = abs(float(avg) - float(guessed)) > 0.01 * float(guessed)
        fps = _snap_rate(Fraction(avg)) if vfr else Fraction(guessed)
        if vs.duration is not None and vs.time_base:
            duration = float(vs.duration * vs.time_base)
        elif c.duration:
            duration = c.duration / av.time_base
        else:
            duration = 0.0
        vstart = float(vs.start_time * vs.time_base) if vs.start_time is not None else 0.0
        has_audio = bool(c.streams.audio)
        astart = 0.0
        if has_audio:
            a = c.streams.audio[0]
            astart = float(a.start_time * a.time_base) if a.start_time is not None else vstart
        # One frame tells us the rotation reliably.
        rotation = 0
        for frame in c.decode(vs):
            rotation = _rotation_of(vs, frame)
            break
        w, h = vs.codec_context.width, vs.codec_context.height
        if rotation in (90, 270):
            w, h = h, w
        pix_fmt = vs.codec_context.pix_fmt or ""
        frames_est = vs.frames or int(round(duration * float(fps)))
    return SourceInfo(path, w, h, fps.numerator, fps.denominator, duration, frames_est,
                      rotation, vfr, has_audio, vstart, astart, pix_fmt,
                      any(x in pix_fmt for x in ("10", "12", "16")))


def even(n: float) -> int:
    n = int(round(n))
    return max(2, n - (n % 2))


def scaled_size(width: int, height: int, long_side: int) -> tuple[int, int]:
    """Display size after optional pre-downscale, always even."""
    if long_side and max(width, height) > long_side:
        f = long_side / max(width, height)
        return even(width * f), even(height * f)
    return even(width), even(height)


def cfr_frames(path: str | Path, fps: Fraction, start_slot: int = 0,
               stop_slot: int | None = None) -> Iterator[tuple[int, "av.VideoFrame"]]:
    """Yield (slot, decoded frame) at a constant ``fps``.

    The frame object is yielded undecoded-to-RGB so a consumer that only skips
    pays for decoding, not for colour conversion.
    """
    with av.open(str(path)) as c:
        vs = c.streams.video[0]
        vs.thread_type = "AUTO"
        t0 = None
        next_slot = 0
        last = None
        last_t = 0.0
        for frame in c.decode(vs):
            if frame.pts is None:
                t = (last_t + 1 / float(fps)) if last is not None else 0.0
            else:
                t = float(frame.pts * frame.time_base)
            last_t = t
            if t0 is None:
                t0 = t
            slot = int(round((t - t0) * float(fps)))
            if slot < next_slot:          # duplicate time stamp: drop
                last = frame
                continue
            while next_slot <= slot:
                if stop_slot is not None and next_slot >= stop_slot:
                    return
                if next_slot >= start_slot:
                    # Fill a gap with the previous frame, the slot itself with this one.
                    yield next_slot, (frame if next_slot == slot else (last or frame))
                next_slot += 1
            last = frame


def count_and_scan(path: str | Path, fps: Fraction,
                   progress: Callable[[int], None] | None = None,
                   should_stop: Callable[[], bool] | None = None,
                   want_cuts: bool = True) -> tuple[int, list[float]]:
    """One pass over the video: exact CFR frame count and a per-frame scene score.

    The score for slot n is the difference between frames n-1 and n (0..1),
    from 32-bin luma histograms plus a coarse 16x9 thumbnail difference.
    """
    scores: list[float] = []
    prev_hist = prev_thumb = None
    prev_frame = None
    cache_score = 0.0
    n = -1
    for n, frame in cfr_frames(path, fps):
        if should_stop and should_stop():
            raise InterruptedError
        if want_cuts:
            if frame is prev_frame:
                scores.append(0.0)       # duplicated frame
            else:
                g = frame.reformat(width=64, height=36, format="gray").to_ndarray().astype(np.float32)
                hist = np.histogram(g, bins=32, range=(0, 255))[0].astype(np.float32)
                hist /= max(hist.sum(), 1.0)
                thumb = g.reshape(9, 4, 16, 4).mean(axis=(1, 3))
                if prev_hist is None:
                    cache_score = 0.0
                else:
                    h = 0.5 * float(np.abs(hist - prev_hist).sum())
                    d = float(np.abs(thumb - prev_thumb).mean()) / 255.0
                    # Both the tonal make-up and the picture must change: a geometric
                    # mean ignores a small brightness shift that moves histogram bins.
                    cache_score = float(np.sqrt(h * min(1.0, d * 4)))
                prev_hist, prev_thumb = hist, thumb
                scores.append(cache_score)
            prev_frame = frame
        if progress and n % 50 == 0:
            progress(n)
    return n + 1, scores


def detect_cuts(scores: list[float], fps: Fraction, threshold: float = 0.35,
                min_gap_seconds: float = 2.0) -> list[int]:
    """Frame indices that start a new shot.

    A score must also stand clearly above its neighbours, so a fast pan or a
    flash does not count; cuts closer than ``min_gap_seconds`` are ignored.
    """
    cuts: list[int] = []
    min_gap = int(round(min_gap_seconds * float(fps)))
    for i in range(1, len(scores)):
        s = scores[i]
        if s < threshold:
            continue
        lo, hi = max(1, i - 6), min(len(scores), i + 7)
        neighbours = [scores[j] for j in range(lo, hi) if j != i]
        base = (sorted(neighbours)[len(neighbours) // 2] if neighbours else 0.0)
        if s < base + threshold * 0.8:
            continue
        if cuts and i - cuts[-1] < min_gap:
            continue
        if i < min_gap or len(scores) - i < min_gap:
            continue
        cuts.append(i)
    return cuts


def to_rgb(frame, rotation: int, width: int, height: int) -> np.ndarray:
    """Decoded frame -> upright RGB ndarray of exactly ``width`` x ``height``."""
    if rotation in (90, 270):
        fw, fh = height, width
    else:
        fw, fh = width, height
    if frame.width != fw or frame.height != fh:
        arr = frame.reformat(width=fw, height=fh, format="rgb24",
                             interpolation="LANCZOS").to_ndarray()
    else:
        arr = frame.to_ndarray(format="rgb24")
    if rotation:
        arr = np.ascontiguousarray(np.rot90(arr, k=rotation // 90))
    return arr


# ---------------------------------------------------------------------------
# Encoding helpers
# ---------------------------------------------------------------------------
class FrameWriter:
    """Write RGB frames to a video file with PyAV at an exact constant rate."""

    def __init__(self, path: str | Path, width: int, height: int, fps: Fraction,
                 codec: str = "libx264", crf: float | None = 18, lossless: bool = False,
                 preset: str | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.container = av.open(str(self.path), mode="w")
        self.stream = self.container.add_stream(codec, rate=fps)
        self.stream.width = width
        self.stream.height = height
        self.stream.pix_fmt = "yuv420p"
        self.tb = Fraction(fps.denominator, fps.numerator)
        self.stream.time_base = self.tb
        opts: dict[str, str] = {}
        if codec in ("libx264", "libx265"):
            if lossless:
                opts["qp"] = "0"
            elif crf is not None:
                opts["crf"] = str(int(crf))
            opts["preset"] = preset or ("veryfast" if lossless else "medium")
            if codec == "libx265":
                opts["x265-params"] = "log-level=error"
        elif codec.endswith("_nvenc"):
            opts["preset"] = "p5"
            opts["rc"] = "vbr"
            opts["cq"] = str(int(crf if crf is not None else 19))
            opts["b:v"] = "0"
        self.stream.options = opts
        self.count = 0

    def write(self, rgb: np.ndarray) -> None:
        frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
        frame.pts = self.count
        frame.time_base = self.tb
        for packet in self.stream.encode(frame):
            self.container.mux(packet)
        self.count += 1

    def close(self) -> None:
        try:
            for packet in self.stream.encode():
                self.container.mux(packet)
        finally:
            self.container.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def read_rgb_frames(path: str | Path) -> Iterator[np.ndarray]:
    """Every frame of a (constant-rate) file as RGB, in order."""
    with av.open(str(path)) as c:
        vs = c.streams.video[0]
        vs.thread_type = "AUTO"
        for frame in c.decode(vs):
            yield frame.to_ndarray(format="rgb24")


@dataclass
class StreamCheck:
    width: int
    height: int
    fps: Fraction
    frames: int


def inspect(path: str | Path, count: bool = True) -> StreamCheck:
    """ffprobe-style facts about a file. Frames are counted by demuxing packets."""
    with av.open(str(path)) as c:
        vs = c.streams.video[0]
        rate = vs.average_rate or vs.guessed_rate or Fraction(0)
        frames = 0
        if count:
            for packet in c.demux(vs):
                if packet.size:
                    frames += 1
        else:
            frames = vs.frames
        return StreamCheck(vs.codec_context.width, vs.codec_context.height, Fraction(rate), frames)


def same_rate(a: Fraction, b: Fraction) -> bool:
    return abs(float(a) - float(b)) < 0.001 * max(float(b), 1.0)
