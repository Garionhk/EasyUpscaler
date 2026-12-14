"""Chunk planning: where to cut a long video so ComfyUI can upscale it in pieces.

Pure functions, no I/O, so they are unit-tested directly.

Terms
-----
* A chunk's **core** is ``[start, end)``; cores tile ``[0, total)`` exactly.
* ``pre`` is how many frames before ``start`` the chunk also feeds to ComfyUI
  (the overlap). It is 0 at the first chunk and at seams that sit on a scene cut.
* The ComfyUI input is therefore ``[start - pre, end)``.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

SEAM_START, SEAM_CUT, SEAM_OVERLAP = "start", "cut", "overlap"


@dataclass
class Chunk:
    start: int
    end: int
    pre: int = 0
    seam: str = SEAM_START          # how this chunk joins the previous one
    state: str = "pending"          # pending | done | failed
    attempts: int = 0
    seconds: float = 0.0            # processing time, for ETA
    out: str = ""                   # relative path of the verified output chunk

    @property
    def in_start(self) -> int:
        return self.start - self.pre

    @property
    def in_frames(self) -> int:
        return self.end - self.in_start

    @property
    def core(self) -> int:
        return self.end - self.start

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Chunk":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


@dataclass
class PlanSettings:
    target: int                     # wanted core length, frames
    cap: int                        # most frames ComfyUI may get in one go
    overlap: int = 16
    use_cuts: bool = True
    window: float = 0.25            # how far (fraction of target) a cut may move a split


def plan(total: int, s: PlanSettings, cuts: list[int] | None = None) -> list[Chunk]:
    """Split ``total`` frames into chunks. See module doc for the terms."""
    if total <= 0:
        return []
    cap = max(2, s.cap)
    overlap = max(0, min(s.overlap, cap // 2))
    target = max(1, min(s.target, cap))
    cut_set = sorted(set(c for c in (cuts or []) if 0 < c < total)) if s.use_cuts else []

    chunks: list[Chunk] = []
    pos = 0
    seam = SEAM_START
    while pos < total:
        pre = overlap if seam == SEAM_OVERLAP else 0
        pre = min(pre, pos)
        core_cap = cap - pre                      # input frames must stay <= cap
        remaining = total - pos

        if remaining <= core_cap and remaining <= target * (1 + s.window):
            chunks.append(Chunk(pos, total, pre, seam))
            break

        want = min(target, core_cap)
        lo = pos + max(1, int(want * (1 - s.window)))
        hi_cut = pos + min(core_cap, int(want * (1 + s.window)))
        # A seam on a cut means the *next* chunk has no overlap, so a cut may
        # use the full core_cap; a plain split must leave room for nothing more.
        best = None
        for c in cut_set:
            if c < lo:
                continue
            if c > hi_cut:
                break
            if best is None or abs(c - (pos + want)) < abs(best - (pos + want)):
                best = c

        if best is not None:
            end, next_seam = best, SEAM_CUT
        else:
            end, next_seam = pos + want, SEAM_OVERLAP

        # Never leave a crumb at the end: fold a tiny remainder into this chunk
        # when that still fits, otherwise balance the last two chunks.
        rest = total - end
        if 0 < rest < max(overlap * 2, int(target * s.window)):
            if total - pos <= core_cap:
                end = total
            else:
                end = pos + (total - pos) // 2
                next_seam = SEAM_OVERLAP
        chunks.append(Chunk(pos, end, pre, seam))
        pos, seam = end, next_seam
    return chunks


def split_chunk(ch: Chunk, overlap: int) -> tuple[Chunk, Chunk]:
    """Halve a chunk that ran out of memory. The halves join with an overlap."""
    mid = ch.start + ch.core // 2
    pre_b = min(overlap, mid - ch.in_start)
    a = Chunk(ch.start, mid, ch.pre, ch.seam)
    b = Chunk(mid, ch.end, pre_b, SEAM_OVERLAP if pre_b else SEAM_CUT)
    return a, b


def frame_bytes(out_w: int, out_h: int, in_w: int, in_h: int) -> float:
    """Rough peak RAM ComfyUI needs per frame of a chunk.

    VSRDecode returns float32 RGB at output size and SaveVideo converts it once
    more; the low-res input is held as float32 as well.
    """
    return out_w * out_h * 3 * 4 * 2.0 + in_w * in_h * 3 * 4 * 2.0


def memory_cap(ram_free: int, per_frame: float, safety: float = 0.6,
               floor: int = 32, ceiling: int = 100_000) -> int:
    if ram_free <= 0 or per_frame <= 0:
        return 240
    return int(max(floor, min(ceiling, ram_free * safety / per_frame)))


def seam_list(chunks: list[Chunk]) -> list[tuple[int, str]]:
    """(frame index, kind) for every join between chunks."""
    return [(c.start, c.seam) for c in chunks[1:]]


@dataclass
class Totals:
    chunks: int = 0
    seams: int = 0
    cut_seams: int = 0
    done: int = 0
    extra: dict = field(default_factory=dict)


def totals(chunks: list[Chunk]) -> Totals:
    t = Totals(len(chunks), max(0, len(chunks) - 1))
    t.cut_seams = sum(1 for c in chunks[1:] if c.seam == SEAM_CUT)
    t.done = sum(1 for c in chunks if c.state == "done")
    return t
