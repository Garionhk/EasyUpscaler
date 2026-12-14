"""Build the RelayVSR API prompt for one chunk.

The template is the official ``utility_relayvsr_video_x2_upscale`` workflow with
its UI subgraph flattened into API format. Audio is deliberately not wired: the
original soundtrack is muxed once, by us, after the join.

SaveVideo in ComfyUI >= 0.45 uses nested DynamicCombo inputs whose API keys are
dot-joined paths (``format`` -> ``format.codec`` -> ``format.codec.encoding`` ->
``format.codec.encoding.crf``); see comfy_api/latest/_io.py finalize_prefix.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.paths import resource_dir

TEMPLATE_PATH = resource_dir() / "workflows" / "relayvsr_api.json"

REQUIRED_NODES = ("LoadVideo", "GetVideoComponents", "UNETLoader", "VAELoader",
                  "RelayVSRConditioning", "KSampler", "VSRDecode", "CreateVideo", "SaveVideo")

# Node ids in the template.
N_LOAD, N_UNET, N_VAE, N_SAMPLER, N_DECODE, N_SAVE = "1", "4", "7", "6", "104", "106"


@dataclass(frozen=True)
class ModelPair:
    scale: int
    unet: str
    vae: str


def _basename(name: str) -> str:
    return PurePosixPath(name.replace("\\", "/")).name.lower()


def find_model_pair(scale: int, unets: list[str], vaes: list[str]) -> ModelPair | None:
    """Pick the matching diffusion model + VAE for ``scale`` from ComfyUI's lists.

    Names may include subfolders (``RelayVSR\\relayvsr_x4_int8_convrot.safetensors``);
    only the file name is matched, and x2/x4 files are never mixed.
    """
    tag = f"x{scale}"
    unet = next((u for u in unets
                 if _basename(u).startswith("relayvsr_") and f"_{tag}_" in _basename(u)
                 and "vae" not in _basename(u)), None)
    vae = next((v for v in vaes
                if _basename(v).startswith("relayvsr_") and "vae" in _basename(v)
                and f"_{tag}_" in _basename(v)), None)
    if unet and vae:
        return ModelPair(scale, unet, vae)
    return None


def load_template() -> dict:
    return json.loads(Path(TEMPLATE_PATH).read_text(encoding="utf-8"))


def build(input_name: str, pair: ModelPair, prefix: str, *, seed: int = 42,
          steps: int = 1, detail: float = 1.0, intermediate: str = "h264",
          crf: float = 8.0, template: dict | None = None) -> dict:
    """The API prompt for one chunk."""
    g = copy.deepcopy(template or load_template())
    g[N_LOAD]["inputs"]["file"] = input_name
    g[N_UNET]["inputs"]["unet_name"] = pair.unet
    g[N_VAE]["inputs"]["vae_name"] = pair.vae
    g[N_SAMPLER]["inputs"]["seed"] = int(seed)
    g[N_SAMPLER]["inputs"]["steps"] = int(steps)
    g[N_DECODE]["inputs"]["detail"] = float(detail)

    save = g[N_SAVE]["inputs"]
    save["filename_prefix"] = prefix
    for k in [k for k in save if k.startswith("format")]:
        del save[k]
    if intermediate == "prores":
        save["format"] = "mov"
        save["format.codec"] = "prores"
    else:
        save["format"] = "mkv"
        save["format.codec"] = "h264"
        save["format.codec.encoding"] = "re-encode"
        save["format.codec.encoding.crf"] = float(crf)
    return g


def missing_nodes(object_info: dict) -> list[str]:
    return [n for n in REQUIRED_NODES if n not in object_info]
