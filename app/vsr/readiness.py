"""Is the shared ComfyUI ready to run RelayVSR?"""
from __future__ import annotations

from dataclasses import dataclass, field

from app import easyai_link
from app.comfy.client import ComfyClient, ComfyError
from app.vsr import graph

MIN_VERSION = (0, 45, 0)


@dataclass
class Readiness:
    alive: bool = False
    version: str | None = None
    missing_nodes: list[str] = field(default_factory=list)
    pairs: dict[int, graph.ModelPair] = field(default_factory=dict)
    ram_total: int = 0
    ram_free: int = 0
    vram_total: int = 0
    vram_free: int = 0
    error: str = ""

    @property
    def version_ok(self) -> bool:
        return easyai_link.version_tuple(self.version) >= MIN_VERSION if self.version else True

    @property
    def ok(self) -> bool:
        return self.alive and self.version_ok and not self.missing_nodes and bool(self.pairs)

    def has(self, scale: int) -> bool:
        return scale in self.pairs

    def summary(self) -> str:
        if not self.alive:
            return "ComfyUI is not running"
        if not self.version_ok:
            return f"ComfyUI {self.version} found — RelayVSR needs 0.45.0 or newer"
        if self.missing_nodes:
            return "ComfyUI is missing RelayVSR nodes: " + ", ".join(self.missing_nodes)
        if not self.pairs:
            return "RelayVSR models are not installed"
        have = " / ".join(f"x{s}" for s in sorted(self.pairs))
        miss = [s for s in (2, 4) if s not in self.pairs]
        extra = f" · x{miss[0]} models not installed" if miss else ""
        return f"Ready · RelayVSR {have}{extra}"


def check(client: ComfyClient, comfyui_dir: str) -> Readiness:
    r = Readiness()
    r.version = easyai_link.comfyui_version(comfyui_dir) if comfyui_dir else None
    r.alive = client.is_alive()
    if not r.alive:
        return r
    try:
        info = client.object_info(refresh=True)
        r.missing_nodes = graph.missing_nodes(info)
    except ComfyError as e:
        r.error = str(e)
        return r
    unets = client.files_in_folder("diffusion_models")
    vaes = client.files_in_folder("vae")
    for s in (2, 4):
        pair = graph.find_model_pair(s, unets, vaes)
        if pair:
            r.pairs[s] = pair
    try:
        stats = client.system_stats()
        sysinfo = stats.get("system", {})
        r.ram_total = int(sysinfo.get("ram_total") or 0)
        r.ram_free = int(sysinfo.get("ram_free") or 0)
        dev = (stats.get("devices") or [{}])[0]
        r.vram_total = int(dev.get("vram_total") or 0)
        r.vram_free = int(dev.get("vram_free") or 0)
    except Exception:
        pass
    return r
