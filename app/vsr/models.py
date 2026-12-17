"""The RelayVSR model files and a resumable downloader.

Downloads only ever start from an explicit click in the UI.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

HF_BASE = "https://huggingface.co/Comfy-Org/RelayVSR/resolve/main"


@dataclass(frozen=True)
class ModelFile:
    scale: int
    folder: str          # ComfyUI models sub-folder
    name: str
    size: int            # bytes, exact
    sha256: str = ""

    @property
    def url(self) -> str:
        return f"{HF_BASE}/{self.folder}/{self.name}"


FILES = (
    ModelFile(2, "diffusion_models", "relayvsr_x2_lightx2v_int8_convrot.safetensors", 5_163_295_248,
              "240e75e0c17cf2845d559b25254a230ff7458f81449d7a8c5e7e3fb8275c7b3c"),
    ModelFile(2, "vae", "relayvsr_flash_vae_x2_fp32.safetensors", 127_759_464,
              "b5bb0339acb5b52545911ea29a51b4c5b805776a779222b5a14591571f42e21c"),
    ModelFile(4, "diffusion_models", "relayvsr_x4_int8_convrot.safetensors", 5_164_179_952,
              "21303b3c5f9ab4e1fd3fe00df5dd2e0b343f0cf2e3d269e03a9872000a313a2e"),
    ModelFile(4, "vae", "relayvsr_flash_vae_x4_fp32.safetensors", 127_759_784,
              "7b8b8c99275fd5c4501b0589cc7b4c4506456a5df83160ef4e207e147b30f714"),
)


def files_for(scales) -> list[ModelFile]:
    return [f for f in FILES if f.scale in set(scales)]


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return str(n)


class Stopped(Exception):
    pass


def download(f: ModelFile, models_dir: Path,
             on_progress: Callable[[int, int], None] | None = None,
             should_stop: Callable[[], bool] | None = None) -> Path:
    """Download one file into ``models_dir/<folder>/``, resuming a .part file."""
    target = Path(models_dir) / f.folder / f.name
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={have}-"} if have else {}
    with requests.get(f.url, headers=headers, stream=True, timeout=(15, 120),
                      allow_redirects=True) as r:
        if r.status_code == 416:            # already complete
            os.replace(part, target)
            return target
        r.raise_for_status()
        if have and r.status_code != 206:   # server ignored Range: start over
            have = 0
        total = have + int(r.headers.get("Content-Length") or 0)
        with open(part, "ab" if have else "wb") as out:
            done = have
            for block in r.iter_content(4 << 20):
                if should_stop and should_stop():
                    raise Stopped()
                out.write(block)
                done += len(block)
                if on_progress:
                    on_progress(done, total or f.size)
    os.replace(part, target)
    return target
