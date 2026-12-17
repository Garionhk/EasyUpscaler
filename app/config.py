"""Persistent user settings (same pattern as EasyAI).

A defaults dict merged with settings.json, so adding a setting never breaks an
existing file. Writes go through a temp file + os.replace.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from app.paths import data_dir

ROOT = data_dir()

DEFAULTS = {
    # --- EasyAI link (ComfyUI settings are imported from EasyAI) ---
    "easyai_dir": "",

    # --- ComfyUI backend ---
    "comfyui_dir": "",
    "comfyui_launcher": "run_nvidia_gpu.bat",
    "comfyui_server": "127.0.0.1:8188",
    "auto_launch": True,
    "launch_timeout": 300,
    "stop_engine_on_exit": True,
    #: Delete ComfyUI's own copy of each chunk once we have downloaded it.
    "clean_comfy_output": True,

    # --- Folders (relative = beside EasyUpscaler) ---
    "output_dir": "output",
    "work_dir": "work",
    "delete_work_after_success": True,

    # --- Upscale defaults ---
    "scale": 2,                     # 2 or 4
    "input_long_side": 0,           # 0 = original, else pre-downscale to this long side
    "chunk_seconds": 30,            # target chunk length
    "scene_cuts": True,             # align split points with scene cuts
    "overlap_frames": 16,           # one RelayVSR window
    "crossfade_frames": 8,
    "seed": 42,
    "lock_seed": True,
    "detail": 1.0,
    "steps": 1,
    #: Chunk files coming back from ComfyUI: "h264" (crf 8) or "prores".
    "intermediate": "h264",
    "intermediate_crf": 8,

    # --- Final file ---
    "out_codec": "h264",            # h264 | hevc | h264_nvenc | hevc_nvenc
    "out_crf": 18,
    "keep_audio": True,
    "preview_seconds": 3,

    #: Learned memory cost: {"x2@960x540": bytes_per_output_pixel_frame, ...}
    "memory_calibration": {},

    # --- UI ---
    "language": "en",
    "window_geometry": "",
    "first_run_done": False,
}

SETTINGS_PATH = ROOT / "settings.json"
FOLDER_KEYS = ("output_dir", "work_dir")


class Config:
    def __init__(self, path: Path | str = SETTINGS_PATH):
        self.path = Path(path)
        self.data = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                self.data.update(stored)
        except FileNotFoundError:
            pass
        except (json.JSONDecodeError, OSError) as e:
            print(f"[config] could not read {self.path}: {e} - using defaults")

    def save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError as e:
            print(f"[config] could not write {self.path}: {e}")

    def get(self, key: str, default=None):
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value) -> None:
        self.data[key] = value

    __getitem__ = get

    def __setitem__(self, key, value):
        self.set(key, value)

    @property
    def server(self) -> str:
        return str(self.get("comfyui_server") or "127.0.0.1:8188").strip().rstrip("/")

    def folder(self, key: str) -> Path:
        path = Path(str(self.get(key) or DEFAULTS[key]))
        return path if path.is_absolute() else ROOT / path

    def set_folder(self, key: str, value) -> None:
        path = Path(value)
        try:
            self.set(key, str(path.relative_to(ROOT)) if path.is_absolute() else str(path))
        except ValueError:
            self.set(key, str(path))

    @property
    def output_dir(self) -> Path:
        return self.folder("output_dir")

    @property
    def work_dir(self) -> Path:
        return self.folder("work_dir")


def ensure_folders(cfg: Config) -> None:
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    cfg.work_dir.mkdir(parents=True, exist_ok=True)
