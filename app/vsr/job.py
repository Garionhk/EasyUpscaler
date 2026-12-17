"""One video's upscale job: plan -> split -> ComfyUI per chunk -> verify -> join -> audio.

All state lives in ``work/<job_id>/job.json`` so a crash, a closed window or a
reboot resumes at the next unfinished chunk.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, asdict
from fractions import Fraction
from pathlib import Path
from typing import Callable

from app.comfy.client import ComfyClient, ComfyError
from app.vsr import graph, join, media, planner
from app.vsr.planner import Chunk

JOB_VERSION = 1

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
UPSCALE_KEYS = ("scale", "input_long_side", "seed", "detail", "steps", "chunk_seconds",
                "scene_cuts", "overlap_frames", "intermediate", "intermediate_crf")
JOIN_KEYS = ("out_codec", "out_crf", "crossfade_frames", "keep_audio")

CODECS = {          # UI name -> PyAV encoder
    "h264": "libx264", "hevc": "libx265",
    "h264_nvenc": "h264_nvenc", "hevc_nvenc": "hevc_nvenc",
}


@dataclass
class JobSettings:
    scale: int = 2
    input_long_side: int = 0
    seed: int = 42
    detail: float = 1.0
    steps: int = 1
    chunk_seconds: float = 30
    scene_cuts: bool = True
    overlap_frames: int = 16
    intermediate: str = "h264"
    intermediate_crf: float = 8
    out_codec: str = "h264"
    out_crf: float = 18
    crossfade_frames: int = 8
    keep_audio: bool = True

    @classmethod
    def from_config(cls, cfg) -> "JobSettings":
        s = cls()
        for k in asdict(s):
            v = cfg.get(k)
            if v is not None:
                setattr(s, k, type(getattr(s, k))(v))
        return s

    def upscale_part(self) -> dict:
        d = asdict(self)
        return {k: d[k] for k in UPSCALE_KEYS}


def job_id_for(source: Path, settings: JobSettings, rng: tuple[int, int] | None = None) -> str:
    st = source.stat()
    key = json.dumps({"p": str(source.resolve()).lower(), "s": st.st_size,
                      "m": int(st.st_mtime), "u": settings.upscale_part(), "r": rng},
                     sort_keys=True)
    return hashlib.sha1(key.encode()).hexdigest()[:12]


# --------------------------------------------------------------------------
# Hooks the UI supplies
# --------------------------------------------------------------------------
@dataclass
class Hooks:
    progress: Callable[[float, str], None] = lambda f, t: None
    preview: Callable[[bytes], None] = lambda b: None
    log: Callable[[str], None] = lambda s: print("[job]", s)
    should_stop: Callable[[], bool] = lambda: False
    #: Restart ComfyUI if it died; True when it is back.
    ensure_engine: Callable[[], bool] = lambda: False
    #: Called after each chunk finishes, with the job (for the UI to refresh).
    chunk_done: Callable[["Job"], None] = lambda j: None


class JobFailed(Exception):
    pass


class Stopped(Exception):
    pass


def is_oom(message: str) -> bool:
    m = message.lower()
    return any(s in m for s in ("out of memory", "outofmemory", "not enough memory",
                                "cuda error: out", "allocat", "oom"))


# --------------------------------------------------------------------------
# The splitter: one forward pass over the source, producing chunk input files
# --------------------------------------------------------------------------
class Splitter:
    def __init__(self, info: media.SourceInfo, in_w: int, in_h: int, offset: int = 0,
                 keep: int = 64):
        self.info = info
        self.in_w, self.in_h = in_w, in_h
        self.offset = offset            # source slot of local frame 0 (preview ranges)
        self.keep = keep
        self._reset()

    def _reset(self):
        self.gen = media.cfr_frames(self.info.path, self.info.fps, start_slot=self.offset)
        self.pos = 0                    # next local slot the generator will yield
        self.buf: "OrderedDict[int, object]" = OrderedDict()

    def _get(self, slot: int, convert: bool):
        if slot in self.buf:
            return self.buf[slot]
        if slot < self.pos:
            self._reset()
        while self.pos <= slot:
            try:
                s, frame = next(self.gen)
            except StopIteration:
                raise JobFailed(f"The source ended early at frame {self.pos}.") from None
            local = s - self.offset
            self.pos = local + 1
            if local == slot:
                rgb = media.to_rgb(frame, self.info.rotation, self.in_w, self.in_h) if convert else None
                if convert:
                    self.buf[local] = rgb
                    while len(self.buf) > self.keep:
                        self.buf.popitem(last=False)
                return rgb
        return None

    def write(self, first: int, last_excl: int, path: Path, should_stop) -> None:
        tmp = path.with_name(path.stem + ".tmp" + path.suffix)
        with media.FrameWriter(tmp, self.in_w, self.in_h, self.info.fps, lossless=True) as w:
            for slot in range(first, last_excl):
                if should_stop():
                    raise Stopped()
                w.write(self._get(slot, True))
        os.replace(tmp, path)


def write_from_file(src: Path, first: int, last_excl: int, path: Path, w: int, h: int,
                    fps: Fraction) -> None:
    """Cut frames [first, last_excl) out of a lossless chunk file (OOM halving)."""
    tmp = path.with_name(path.stem + ".tmp" + path.suffix)
    with media.FrameWriter(tmp, w, h, fps, lossless=True) as out:
        for i, rgb in enumerate(media.read_rgb_frames(src)):
            if i >= last_excl:
                break
            if i >= first:
                out.write(rgb)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# The job
# --------------------------------------------------------------------------
@dataclass
class Job:
    id: str
    source: str
    settings: JobSettings
    folder: Path
    info: media.SourceInfo | None = None
    total: int = 0
    in_w: int = 0
    in_h: int = 0
    cuts: list[int] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)
    cap: int = 0
    rng: tuple[int, int] | None = None      # (start slot, frames) for a test preview
    state: str = "new"                     # new | planned | upscaled | done | failed
    final: str = ""
    error: str = ""
    created: float = field(default_factory=time.time)

    # -- persistence ---------------------------------------------------------
    @property
    def path(self) -> Path:
        return self.folder / "job.json"

    @property
    def out_w(self) -> int:
        return self.in_w * self.settings.scale

    @property
    def out_h(self) -> int:
        return self.in_h * self.settings.scale

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        data = {
            "version": JOB_VERSION, "id": self.id, "source": self.source,
            "settings": asdict(self.settings), "info": self.info.to_dict() if self.info else None,
            "total": self.total, "in_w": self.in_w, "in_h": self.in_h, "cuts": self.cuts,
            "chunks": [c.to_dict() for c in self.chunks], "cap": self.cap,
            "rng": list(self.rng) if self.rng else None, "state": self.state,
            "final": self.final, "error": self.error, "created": self.created,
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    @classmethod
    def load(cls, folder: Path) -> "Job":
        d = json.loads((Path(folder) / "job.json").read_text(encoding="utf-8"))
        j = cls(d["id"], d["source"], JobSettings(**d["settings"]), Path(folder))
        j.info = media.SourceInfo.from_dict(d["info"]) if d.get("info") else None
        j.total, j.in_w, j.in_h = d["total"], d["in_w"], d["in_h"]
        j.cuts = d.get("cuts") or []
        j.chunks = [Chunk.from_dict(c) for c in d.get("chunks") or []]
        j.cap = d.get("cap") or 0
        j.rng = tuple(d["rng"]) if d.get("rng") else None
        j.state, j.final, j.error = d.get("state", "new"), d.get("final", ""), d.get("error", "")
        j.created = d.get("created", time.time())
        return j

    @classmethod
    def open(cls, source: Path, settings: JobSettings, work_dir: Path,
             rng: tuple[int, int] | None = None) -> "Job":
        """Load the matching job if one exists (resume), else start a new one."""
        jid = job_id_for(Path(source), settings, rng)
        folder = Path(work_dir) / jid
        if (folder / "job.json").is_file():
            try:
                j = cls.load(folder)
                # Join settings may have changed; upscale settings cannot (same id).
                for k in JOIN_KEYS:
                    setattr(j.settings, k, getattr(settings, k))
                return j
            except (OSError, ValueError, KeyError, TypeError) as e:
                print(f"[job] could not resume {folder}: {e}; starting again")
        return cls(jid, str(source), settings, folder, rng=rng)

    # -- convenience ----------------------------------------------------------
    def chunk_name(self, ch: Chunk) -> str:
        return f"rvsr_{self.id}_{ch.start:07d}_{ch.end:07d}"

    def in_path(self, ch: Chunk) -> Path:
        return self.folder / "in" / (self.chunk_name(ch) + ".mp4")

    def out_path(self, ch: Chunk) -> Path:
        ext = ".mov" if self.settings.intermediate == "prores" else ".mkv"
        return self.folder / "out" / (self.chunk_name(ch) + ext)

    @property
    def fps(self) -> Fraction:
        return self.info.fps

    def done_chunks(self) -> int:
        return sum(1 for c in self.chunks if c.state == "done")

    def eta_seconds(self) -> float | None:
        times = [c.seconds / max(1, c.in_frames) for c in self.chunks
                 if c.state == "done" and c.seconds > 0]
        if not times:
            return None
        per_frame = sum(times) / len(times)
        left = sum(c.in_frames for c in self.chunks if c.state != "done")
        return per_frame * left

    def seams(self) -> list[tuple[float, str]]:
        return [(f / float(self.fps), kind) for f, kind in planner.seam_list(self.chunks)]


# --------------------------------------------------------------------------
# Runner
# --------------------------------------------------------------------------
@dataclass
class Context:
    client: ComfyClient
    pair: graph.ModelPair
    output_dir: Path
    comfy_root: Path | None          # local ComfyUI folder (None = remote engine)
    clean_comfy_output: bool = True
    ram_free: int = 0
    calibration: dict = field(default_factory=dict)   # {"x2": bytes per out px per frame}
    on_calibrated: Callable[[str, float], None] = lambda k, v: None
    delete_work: bool = False


class Runner:
    def __init__(self, job: Job, ctx: Context, hooks: Hooks):
        self.job, self.ctx, self.h = job, ctx, hooks
        self.splitter: Splitter | None = None

    def _stop(self) -> bool:
        return self.h.should_stop()

    def _check_stop(self):
        if self._stop():
            raise Stopped()

    # -- 1. analyse + plan -------------------------------------------------
    def analyse(self) -> None:
        j, s = self.job, self.job.settings
        if j.chunks:
            return
        self.h.progress(0.0, "Reading the video…")
        j.info = media.probe(j.source)
        if j.info.high_bit_depth:
            self.h.log("This video is 10-bit or HDR. EasyUpscaler v1 writes 8-bit SDR output.")
        j.in_w, j.in_h = media.scaled_size(j.info.width, j.info.height, s.input_long_side)
        fps = j.info.fps

        if j.rng:
            j.total = j.rng[1]
            j.cuts = []
        else:
            est = max(1, j.info.frames_estimate)

            def prog(n):
                self.h.progress(min(0.99, n / est) * 0.05, f"Analysing video… {n}/{est} frames")
            try:
                j.total, scores = media.count_and_scan(j.source, fps, progress=prog,
                                                       should_stop=self._stop,
                                                       want_cuts=s.scene_cuts)
            except InterruptedError:
                raise Stopped()
            j.cuts = media.detect_cuts(scores, fps) if s.scene_cuts else []
        if j.total <= 0:
            raise JobFailed("No video frames could be read from this file.")

        out_px = j.out_w * j.out_h
        key = f"x{s.scale}"
        per_frame = planner.frame_bytes(j.out_w, j.out_h, j.in_w, j.in_h)
        if self.ctx.calibration.get(key):
            per_frame = max(per_frame * 0.5, self.ctx.calibration[key] * out_px * 1.2)
        j.cap = planner.memory_cap(self.ctx.ram_free, per_frame)
        target = int(round(s.chunk_seconds * float(fps)))
        if j.rng:
            target = j.cap = max(j.total, 2)
        j.chunks = planner.plan(j.total, planner.PlanSettings(
            target=target, cap=j.cap, overlap=s.overlap_frames, use_cuts=s.scene_cuts), j.cuts)
        j.state = "planned"
        j.save()
        t = planner.totals(j.chunks)
        self.h.log(f"{j.total} frames → {t.chunks} chunk(s), {t.seams} seam(s) "
                   f"({t.cut_seams} on scene cuts). Memory cap {j.cap} frames per chunk.")

    # -- 2. chunks ---------------------------------------------------------
    def _ensure_input(self, ch: Chunk) -> Path:
        p = self.job.in_path(ch)
        if p.is_file():
            try:
                if media.inspect(p).frames == ch.in_frames:
                    return p
            except Exception:
                pass
        p.parent.mkdir(parents=True, exist_ok=True)
        if self.splitter is None:
            j = self.job
            self.splitter = Splitter(j.info, j.in_w, j.in_h,
                                     offset=j.rng[0] if j.rng else 0,
                                     keep=max(64, j.settings.overlap_frames * 2))
        self.splitter.write(ch.in_start, ch.end, p, self._stop)
        return p

    def _next_pending(self, i: int) -> Chunk | None:
        for c in self.job.chunks[i + 1:]:
            if c.state != "done":
                return c
        return None

    def _verify_out(self, ch: Chunk, p: Path) -> str | None:
        j = self.job
        try:
            c = media.inspect(p)
        except Exception as e:
            return f"unreadable ({e})"
        if (c.width, c.height) != (j.out_w, j.out_h):
            return f"size {c.width}x{c.height}, expected {j.out_w}x{j.out_h}"
        if c.fps and not media.same_rate(c.fps, j.fps):
            return f"frame rate {float(c.fps):.3f}, expected {float(j.fps):.3f}"
        if c.frames != ch.in_frames:
            return f"{c.frames} frames, expected {ch.in_frames}"
        return None

    def _put_input(self, p: Path) -> str:
        root = self.ctx.comfy_root
        if root and (root / "input").is_dir():
            dst = root / "input" / p.name
            try:
                if dst.exists():
                    dst.unlink()
                os.link(p, dst)
            except OSError:
                shutil.copy2(p, dst)
            return p.name
        return self.ctx.client.upload_file(p)

    def _remove_input(self, name: str) -> None:
        root = self.ctx.comfy_root
        if root:
            try:
                (root / "input" / name).unlink()
            except OSError:
                pass

    def _run_chunk(self, ch: Chunk, i: int, n: int) -> None:
        j, client = self.job, self.ctx.client
        in_p = self._ensure_input(ch)
        name = self._put_input(in_p)
        # Unique per attempt: an identical prompt would be answered from ComfyUI's
        # cache with a file we may already have cleaned up.
        prefix = f"easyupscaler/{j.id}/{j.chunk_name(ch)}_{int(time.time())}"
        g = graph.build(name, self.ctx.pair, prefix, seed=j.settings.seed,
                        steps=j.settings.steps, detail=j.settings.detail,
                        intermediate=j.settings.intermediate, crf=j.settings.intermediate_crf)
        t0 = time.time()
        sampler = _RamSampler(client.server)
        sampler.start()
        try:
            pid, cid = client.queue(g)
            # While ComfyUI works, cut the next chunk (CPU) so the GPU never waits.
            nxt = self._next_pending(i)
            if nxt is not None:
                try:
                    self._ensure_input(nxt)
                except Stopped:
                    client.interrupt()
                    raise
            timeout = int(600 + ch.in_frames * (j.out_w * j.out_h / 1e6) * 3)
            finished = False
            try:
                finished = client.listen(cid, pid, on_preview=self.h.preview,
                                         should_stop=self._stop, timeout=timeout)
            except ComfyError:
                raise
            except Exception as e:      # websocket trouble: fall back to polling
                self.h.log(f"Progress connection lost ({e}); waiting for the result.")
            if self._stop():
                client.interrupt()
                raise Stopped()
            results = client.wait_for_results(pid, finished=finished, timeout=timeout,
                                              should_stop=self._stop)
            if not results:
                raise ComfyError(_history_error(client, pid) or
                                 "ComfyUI finished without producing a video.")
            # History also lists LoadVideo's preview of the *input* (type "input"):
            # only our SaveVideo output, recognised by its sub-folder, counts.
            want_sub = f"easyupscaler/{j.id}"
            vids = [r for r in results if r.type == "output"
                    and r.subfolder.replace("\\", "/").startswith(want_sub)
                    and r.suffix in ("mkv", "mp4", "mov", "webm")]
            if not vids:
                vids = [r for r in client.collect_results(pid, ("images", "videos", "gifs", "video"))
                        if r.type == "output" and r.subfolder.replace("\\", "/").startswith(want_sub)]
            if not vids:
                raise ComfyError("ComfyUI finished but the upscaled chunk was not in its output.")
            res = vids[-1]
            out_p = j.out_path(ch)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            local = (self.ctx.comfy_root / "output" / res.subfolder / res.filename
                     if self.ctx.comfy_root else None)
            if local and local.is_file():
                tmp = out_p.with_name(out_p.name + ".part")
                shutil.copy2(local, tmp)
                os.replace(tmp, out_p)
            else:
                client.download_to(res, out_p, should_stop=self._stop)
            problem = self._verify_out(ch, out_p)
            if problem:
                raise _VerifyError(problem)
            if local and self.ctx.clean_comfy_output:
                try:
                    local.unlink()
                except OSError:
                    pass
        finally:
            sampler.stop()
            self._remove_input(name)
        ch.seconds = time.time() - t0
        ch.state, ch.out = "done", str(j.out_path(ch).relative_to(j.folder))
        try:
            in_p.unlink()
        except OSError:
            pass
        self._learn(sampler, ch)

    def _learn(self, sampler: "_RamSampler", ch: Chunk) -> None:
        used = sampler.peak_used()
        if used <= 0:
            return
        j = self.job
        per_px = used / (ch.in_frames * j.out_w * j.out_h)
        key = f"x{j.settings.scale}"
        old = self.ctx.calibration.get(key) or 0
        # Remember the larger of recent measurements, decaying old ones a little.
        val = max(per_px, old * 0.9)
        self.ctx.calibration[key] = val
        self.ctx.on_calibrated(key, val)

    def upscale(self) -> None:
        j = self.job
        i = 0
        while i < len(j.chunks):
            self._check_stop()
            ch = j.chunks[i]
            n = len(j.chunks)
            if ch.state == "done" and (j.folder / ch.out).is_file():
                i += 1
                continue
            done = j.done_chunks()
            eta = j.eta_seconds()
            eta_s = f" · ETA {_fmt_dur(eta)}" if eta else ""
            self.h.progress(0.05 + 0.85 * done / n, f"Chunk {done + 1}/{n}{eta_s}")
            try:
                self._run_chunk(ch, i, n)
            except Stopped:
                j.save()
                raise
            except (ComfyError, _VerifyError, OSError) as e:
                msg = str(e)
                alive = self.ctx.client.is_alive()
                if not alive:
                    self.h.log("ComfyUI stopped responding - restarting it.")
                    if not self.h.ensure_engine():
                        ch.state = "failed"
                        j.save()
                        raise JobFailed("ComfyUI stopped and could not be restarted. "
                                        "Press Start again to resume.") from e
                if (is_oom(msg) or not alive) and ch.in_frames > 4 * max(8, j.settings.overlap_frames):
                    self._halve(i)
                    continue
                ch.attempts += 1
                if ch.attempts >= 2:
                    ch.state = "failed"
                    j.save()
                    raise JobFailed(f"Chunk {i + 1} failed twice: {msg}") from e
                self.h.log(f"Chunk {i + 1} failed ({msg}); trying once more.")
                j.save()
                continue
            j.save()
            self.h.chunk_done(j)
            i += 1
        j.state = "upscaled"
        j.save()

    def _halve(self, i: int) -> None:
        j = self.job
        ch = j.chunks[i]
        a, b = planner.split_chunk(ch, j.settings.overlap_frames)
        self.h.log(f"Out of memory on {ch.in_frames} frames - splitting the chunk in two.")
        src = j.in_path(ch)
        if not src.is_file():
            self._ensure_input(ch)
        for part in (a, b):
            write_from_file(src, part.in_start - ch.in_start, part.end - ch.in_start,
                            j.in_path(part), j.in_w, j.in_h, j.fps)
        try:
            src.unlink()
        except OSError:
            pass
        j.chunks[i:i + 1] = [a, b]
        j.cap = min(j.cap, max(a.in_frames, b.in_frames))
        key = f"x{j.settings.scale}"
        bump = planner.frame_bytes(j.out_w, j.out_h, j.in_w, j.in_h) / (j.out_w * j.out_h)
        self.ctx.calibration[key] = max(self.ctx.calibration.get(key, 0) * 1.5, bump)
        self.ctx.on_calibrated(key, self.ctx.calibration[key])
        j.save()

    # -- 3. join + audio ---------------------------------------------------
    def finish(self) -> Path:
        j, s = self.job, self.job.settings
        paths = [j.folder / c.out for c in j.chunks]
        missing = [p for p in paths if not p.is_file()]
        if missing:
            raise JobFailed(f"{len(missing)} upscaled chunk(s) are missing; upscale again.")
        joined = j.folder / "joined.mp4"
        codec = CODECS.get(s.out_codec, "libx264")

        def prog(done, total):
            self.h.progress(0.9 + 0.08 * done / max(1, total), f"Joining… {done}/{total} frames")
        try:
            join.join(j.chunks, paths, joined, j.out_w, j.out_h, j.fps, codec=codec,
                      crf=s.out_crf, crossfade=s.crossfade_frames, progress=prog,
                      should_stop=self._stop)
        except InterruptedError:
            raise Stopped()
        except Exception as e:
            if codec.endswith("_nvenc"):
                self.h.log(f"NVENC failed ({e}); using the CPU encoder instead.")
                codec = codec.replace("h264_nvenc", "libx264").replace("hevc_nvenc", "libx265")
                join.join(j.chunks, paths, joined, j.out_w, j.out_h, j.fps, codec=codec,
                          crf=s.out_crf, crossfade=s.crossfade_frames, progress=prog,
                          should_stop=self._stop)
            else:
                raise

        final = self._final_path()
        self.h.progress(0.98, "Adding the original audio…")
        if s.keep_audio and j.info.has_audio:
            start = dur = None
            if j.rng:
                start = j.rng[0] / float(j.fps)
                dur = j.rng[1] / float(j.fps)
            join.mux_audio(joined, Path(j.source), final,
                           audio_offset=j.info.audio_start - j.info.video_start,
                           start_seconds=start, duration=dur)
            joined.unlink(missing_ok=True)
        else:
            os.replace(joined, final)

        chk = media.inspect(final)
        problems = []
        if chk.frames != j.total:
            problems.append(f"{chk.frames} frames instead of {j.total}")
        if (chk.width, chk.height) != (j.out_w, j.out_h):
            problems.append(f"size {chk.width}x{chk.height}")
        if problems:
            raise JobFailed("The finished file failed its check: " + ", ".join(problems))
        self._write_seams(final)
        j.final, j.state, j.error = str(final), "done", ""
        j.save()
        self.h.progress(1.0, "Done")
        return final

    def _final_path(self) -> Path:
        j = self.job
        if j.rng:
            return j.folder / "preview.mp4"
        out_dir = Path(self.ctx.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(j.source).stem
        base = out_dir / f"{stem}_EasyUpscaler_x{j.settings.scale}.mp4"
        if j.final and Path(j.final).parent == out_dir:
            return Path(j.final)            # re-join replaces our own previous result
        p, n = base, 1
        while p.exists():
            p = out_dir / f"{base.stem}_{n}.mp4"
            n += 1
        return p

    def _write_seams(self, final: Path) -> None:
        j = self.job
        lines = [f"EasyUpscaler seams for {Path(j.source).name} -> {final.name}",
                 f"{j.total} frames at {float(j.fps):.3f} fps, {len(j.chunks)} chunk(s)", ""]
        for t, kind in j.seams():
            lines.append(f"{_fmt_ts(t)}  {'scene cut' if kind == 'cut' else 'cross-fade'}")
        (j.folder / "seams.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        if not j.rng:
            try:
                final.with_suffix(".seams.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
            except OSError:
                pass

    # -- all of it -----------------------------------------------------------
    def run(self) -> Path:
        j = self.job
        try:
            self.analyse()
            if j.state in ("planned", "new", "failed") or any(c.state != "done" for c in j.chunks):
                self.upscale()
            final = self.finish()
            if self.ctx.delete_work and not j.rng:
                self.cleanup_work()
            return final
        except Stopped:
            j.save()
            raise
        except Exception as e:
            j.state, j.error = "failed", str(e)
            j.save()
            raise

    def cleanup_work(self) -> None:
        j = self.job
        for sub in ("in", "out"):
            shutil.rmtree(j.folder / sub, ignore_errors=True)
        (j.folder / "joined.mp4").unlink(missing_ok=True)


class _VerifyError(Exception):
    pass


class _RamSampler(threading.Thread):
    """Samples ComfyUI's free RAM while a chunk runs, to learn the real cost."""

    def __init__(self, server: str):
        super().__init__(daemon=True)
        self.client = ComfyClient(server, http_timeout=5)
        self._halt = threading.Event()
        self.start_free = 0
        self.min_free = 0

    def _free(self) -> int:
        try:
            return int(self.client.system_stats()["system"]["ram_free"])
        except Exception:
            return 0

    def run(self):
        self.start_free = self.min_free = self._free()
        while not self._halt.wait(1.0):
            f = self._free()
            if f:
                self.min_free = min(self.min_free or f, f)

    def stop(self):
        self._halt.set()

    def peak_used(self) -> int:
        if not self.start_free or not self.min_free:
            return 0
        return max(0, self.start_free - self.min_free)


def _history_error(client: ComfyClient, pid: str) -> str | None:
    try:
        entry = client.history(pid).get(pid) or {}
    except ComfyError:
        return None
    for kind, data in (entry.get("status") or {}).get("messages") or []:
        if kind == "execution_error":
            return f"{data.get('node_type', 'A node')} failed: {data.get('exception_message', '')}".strip()
    return None


def _fmt_dur(sec: float) -> str:
    sec = int(sec)
    if sec < 90:
        return f"{sec} s"
    if sec < 5400:
        return f"{sec // 60} min"
    return f"{sec // 3600} h {sec % 3600 // 60:02d} min"


def _fmt_ts(t: float) -> str:
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:06.3f}"
