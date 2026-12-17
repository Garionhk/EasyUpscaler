"""Tests for planning, splitting, joining and audio - no ComfyUI needed."""
from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from app.vsr import graph, join, media, planner
from app.vsr.planner import Chunk, PlanSettings, SEAM_CUT, SEAM_OVERLAP


# --------------------------------------------------------------------------
# planner
# --------------------------------------------------------------------------
def _check_tiling(chunks, total, cap, overlap):
    assert chunks[0].start == 0 and chunks[0].pre == 0
    assert chunks[-1].end == total
    for a, b in zip(chunks, chunks[1:]):
        assert a.end == b.start
        if b.seam == SEAM_CUT:
            assert b.pre == 0
        else:
            assert b.seam == SEAM_OVERLAP and b.pre == min(overlap, a.core + a.pre)
    for c in chunks:
        assert c.core > 0
        assert c.in_frames <= cap


@pytest.mark.parametrize("total", [1, 10, 100, 719, 720, 721, 7200, 12345])
def test_plan_tiles_exactly(total):
    s = PlanSettings(target=720, cap=900, overlap=16)
    chunks = planner.plan(total, s)
    _check_tiling(chunks, total, 900, 16)


def test_plan_respects_memory_cap():
    s = PlanSettings(target=720, cap=200, overlap=16)
    chunks = planner.plan(5000, s)
    _check_tiling(chunks, 5000, 200, 16)
    assert len(chunks) >= 5000 // 200


def test_plan_snaps_to_cuts_and_skips_overlap():
    cuts = [700, 1500, 2160]
    s = PlanSettings(target=720, cap=2000, overlap=16)
    chunks = planner.plan(3000, s, cuts)
    _check_tiling(chunks, 3000, 2000, 16)
    starts = [c.start for c in chunks[1:]]
    assert 700 in starts and 1500 in starts and 2160 in starts
    assert all(c.seam == SEAM_CUT for c in chunks[1:] if c.start in cuts)


def test_cut_never_exceeds_cap():
    # Target equals the cap: a cut just after the target must not be used.
    s = PlanSettings(target=500, cap=500, overlap=16)
    chunks = planner.plan(3000, s, [520, 1400])
    _check_tiling(chunks, 3000, 500, 16)
    assert 520 not in [c.start for c in chunks]


def test_cuts_ignored_when_disabled():
    s = PlanSettings(target=720, cap=2000, overlap=16, use_cuts=False)
    chunks = planner.plan(3000, s, [700])
    assert all(c.seam == SEAM_OVERLAP for c in chunks[1:])


def test_no_tiny_last_chunk():
    s = PlanSettings(target=720, cap=2000, overlap=16)
    chunks = planner.plan(1450, s)
    assert min(c.core for c in chunks) > 100


def test_split_chunk_halves():
    ch = Chunk(1000, 1600, 16, SEAM_OVERLAP)
    a, b = planner.split_chunk(ch, 16)
    assert a.start == 1000 and a.end == b.start and b.end == 1600
    assert a.pre == 16 and b.pre == 16 and b.seam == SEAM_OVERLAP
    assert a.in_start == ch.in_start


# --------------------------------------------------------------------------
# graph
# --------------------------------------------------------------------------
def test_model_pairs_never_mix():
    unets = ["RelayVSR\\relayvsr_x2_lightx2v_int8_convrot.safetensors",
             "RelayVSR\\relayvsr_x4_int8_convrot.safetensors", "other.safetensors"]
    vaes = ["RelateVSR\\relayvsr_flash_vae_x2_fp32.safetensors",
            "RelateVSR\\relayvsr_flash_vae_x4_fp32.safetensors"]
    p2 = graph.find_model_pair(2, unets, vaes)
    p4 = graph.find_model_pair(4, unets, vaes)
    assert "x2" in p2.unet and "x2" in p2.vae
    assert "x4" in p4.unet and "x4" in p4.vae
    assert graph.find_model_pair(4, unets[:1], vaes) is None


def test_build_graph():
    pair = graph.ModelPair(4, "a_x4.safetensors", "vae_x4.safetensors")
    g = graph.build("chunk.mp4", pair, "easyupscaler/j/c", seed=7, detail=0.5)
    assert g["1"]["inputs"]["file"] == "chunk.mp4"
    assert g["4"]["inputs"]["unet_name"] == "a_x4.safetensors"
    assert g["7"]["inputs"]["vae_name"] == "vae_x4.safetensors"
    assert g["6"]["inputs"]["seed"] == 7
    assert g["104"]["inputs"]["detail"] == 0.5
    save = g["106"]["inputs"]
    assert save["format"] == "mkv" and save["format.codec"] == "h264"
    assert save["format.codec.encoding.crf"] == 8.0
    assert "audio" not in g["105"]["inputs"]
    gp = graph.build("c.mp4", pair, "p", intermediate="prores")
    assert gp["106"]["inputs"]["format"] == "mov" and "format.codec.encoding" not in gp["106"]["inputs"]


# --------------------------------------------------------------------------
# media + join, on synthetic video
# --------------------------------------------------------------------------
def _frame(i, w=64, h=48):
    """A frame whose index can be read back: every pixel = i % 256 in R."""
    a = np.zeros((h, w, 3), np.uint8)
    a[..., 0] = (i * 23) % 256
    a[..., 1] = 128
    a[..., 2] = (i // 37 * 50) % 256
    return a


def _make(path, n, fps=Fraction(24), w=64, h=48, start=0):
    with media.FrameWriter(path, w, h, fps, lossless=True) as wr:
        for i in range(start, start + n):
            wr.write(_frame(i, w, h))


def test_cfr_count_and_split(tmp_path):
    src = tmp_path / "src.mp4"
    _make(src, 100)
    info = media.probe(src)
    assert (info.width, info.height) == (64, 48)
    assert info.fps == Fraction(24)
    total, scores = media.count_and_scan(src, info.fps)
    assert total == 100 and len(scores) == 100


def test_join_frame_count_and_alignment(tmp_path):
    """Upscaled chunks are simulated by cutting the source; the join must
    rebuild exactly the source, frame for frame (cross-fades of identical
    frames are identical)."""
    total, fps = 300, Fraction(24)
    chunks = planner.plan(total, PlanSettings(target=80, cap=120, overlap=16), [170])
    paths = []
    for k, c in enumerate(chunks):
        p = tmp_path / f"c{k}.mp4"
        _make(p, c.in_frames, start=c.in_start)
        paths.append(p)
    out = tmp_path / "joined.mp4"
    n = join.join(chunks, paths, out, 64, 48, fps, crf=0, crossfade=8)
    assert n == total
    got = list(media.read_rgb_frames(out))
    assert len(got) == total
    for i in (0, 1, 79, 80, 81, 170, 299):
        assert abs(int(got[i][..., 0].mean()) - (i * 23) % 256) <= 6, i


def test_join_rejects_short_chunk(tmp_path):
    chunks = [Chunk(0, 50), Chunk(50, 100, 16, SEAM_OVERLAP)]
    p0, p1 = tmp_path / "a.mp4", tmp_path / "b.mp4"
    _make(p0, 50)
    _make(p1, 40, start=34)       # should be 66 frames
    with pytest.raises(join.JoinError):
        join.join(chunks, [p0, p1], tmp_path / "o.mp4", 64, 48, Fraction(24))


def test_verify_detects_wrong_rate(tmp_path):
    p = tmp_path / "x.mp4"
    _make(p, 30, fps=Fraction(30))
    c = media.inspect(p)
    assert c.frames == 30
    assert not media.same_rate(c.fps, Fraction(24))
    assert media.same_rate(c.fps, Fraction(30))


def test_vfr_source_becomes_cfr(tmp_path):
    """A source with a gap (missing timestamps) is filled to constant rate."""
    import av
    p = tmp_path / "vfr.mkv"
    with av.open(str(p), "w") as c:
        s = c.add_stream("libx264", rate=Fraction(1000))
        s.width, s.height, s.pix_fmt = 64, 48, "yuv420p"
        s.time_base = Fraction(1, 1000)
        t = 0
        for i in range(48):
            f = av.VideoFrame.from_ndarray(_frame(i), format="rgb24")
            f.pts = t
            f.time_base = Fraction(1, 1000)
            for pk in s.encode(f):
                c.mux(pk)
            t += 83 if i % 2 else 42          # alternating 1/24 and 2/24 s
        for pk in s.encode():
            c.mux(pk)
    slots = [n for n, _ in media.cfr_frames(p, Fraction(24))]
    assert slots == list(range(len(slots)))   # contiguous, no gaps
    assert 68 <= len(slots) <= 74             # ~ 47 intervals * 1.5 frames


def test_scene_cut_detection(tmp_path):
    p = tmp_path / "cuts.mp4"
    fps = Fraction(24)
    with media.FrameWriter(p, 64, 48, fps, lossless=True) as w:
        for i in range(240):
            a = np.full((48, 64, 3), 30 if i < 120 else 220, np.uint8)
            a[:, : (i % 64)] += 5            # slow motion inside the shot
            w.write(a)
    total, scores = media.count_and_scan(p, fps)
    cuts = media.detect_cuts(scores, fps)
    assert cuts == [120]


def test_mux_audio_keeps_duration(tmp_path):
    exe = join.ffmpeg_exe()
    src = tmp_path / "with_audio.mp4"
    subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=size=64x48:rate=24:duration=4",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(src)],
                   check=True)
    info = media.probe(src)
    assert info.has_audio
    video = tmp_path / "v.mp4"
    _make(video, 96)
    out = tmp_path / "final.mp4"
    join.mux_audio(video, src, out, info.audio_start - info.video_start)
    import av
    with av.open(str(out)) as c:
        assert len(c.streams.audio) == 1
        a = c.streams.audio[0]
        dur = float(a.duration * a.time_base) if a.duration else c.duration / 1e6
        assert abs(dur - 4.0) < 0.1
    assert media.inspect(out).frames == 96


def test_easyai_link(tmp_path):
    from app import easyai_link
    (tmp_path / "settings.json").write_text(json.dumps({
        "comfyui_dir": "ComfyUI_windows_portable", "comfyui_server": "127.0.0.1:8190",
        "comfyui_launcher": "run_nvidia_gpu.bat", "auto_launch": True, "other": 1}))
    found = easyai_link.read(tmp_path)
    assert found and found.values["comfyui_server"] == "127.0.0.1:8190"
    assert Path(found.values["comfyui_dir"]) == tmp_path / "ComfyUI_windows_portable"
    assert "other" not in found.values
    assert easyai_link.read(tmp_path / "nope") is None
    assert easyai_link.version_tuple("0.45.0") >= (0, 45, 0)
    assert easyai_link.version_tuple("0.43.2") < (0, 45, 0)
