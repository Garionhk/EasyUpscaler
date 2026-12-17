"""Find an EasyAI install and borrow its ComfyUI settings.

EasyUpscaler does not keep its own ComfyUI. It reads EasyAI's settings.json and uses
the same engine folder, launcher and address, so both apps share one ComfyUI.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

def candidates() -> list[Path]:
    """Where EasyAI usually is, checked in order when no folder is chosen yet:
    the folder EasyUpscaler is in, beside it, then a few common places on every drive."""
    from app.paths import install_dir

    here = install_dir()
    found = [here, here.parent / "EasyAI", here.parent.parent / "EasyAI"]
    import string
    for letter in string.ascii_uppercase[2:]:          # C: onwards
        root = Path(f"{letter}:\\")
        if not root.exists():
            continue
        for sub in ("EasyAI", r"ai-tools\EasyAI", r"AI\EasyAI", r"Programs\EasyAI"):
            found.append(root / sub)
    return found

#: Keys copied from EasyAI's settings into ours.
IMPORTED_KEYS = ("comfyui_dir", "comfyui_launcher", "comfyui_server",
                 "auto_launch", "launch_timeout", "stop_engine_on_exit")


@dataclass
class EasyAISettings:
    folder: Path
    values: dict

    @property
    def comfyui_dir(self) -> Path:
        return Path(self.values.get("comfyui_dir", ""))


def _settings_files(folder: Path):
    # Source checkout: settings.json beside EasyAI.py. Built copy: same, beside EasyAI.exe.
    yield folder / "settings.json"


def read(folder: str | Path) -> EasyAISettings | None:
    """EasyAI's settings from ``folder``, or None if it is not an EasyAI folder."""
    folder = Path(folder)
    for path in _settings_files(folder):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or not data.get("comfyui_dir"):
            continue
        values = {k: data[k] for k in IMPORTED_KEYS if k in data}
        cdir = Path(str(values["comfyui_dir"]))
        if not cdir.is_absolute():
            cdir = folder / cdir
        values["comfyui_dir"] = str(cdir)
        return EasyAISettings(folder, values)
    return None


def find() -> EasyAISettings | None:
    """The best EasyAI found: the one whose ComfyUI is newest (RelayVSR needs
    0.45+), the first one found when versions tie."""
    best, best_v, seen = None, (), set()
    for c in candidates():
        key = str(c).lower()
        if key in seen:
            continue
        seen.add(key)
        found = read(c)
        if not found:
            continue
        v = (version_tuple(comfyui_version(found.comfyui_dir)), has_relayvsr_models(found.comfyui_dir))
        if best is None or v > best_v:
            best, best_v = found, v
    return best


def apply(cfg, found: EasyAISettings) -> None:
    """Copy EasyAI's engine settings into our config (not saved here)."""
    cfg.set("easyai_dir", str(found.folder))
    for k, v in found.values.items():
        cfg.set(k, v)


def comfyui_version(comfyui_dir: str | Path) -> str | None:
    """Version string read from ComfyUI/comfyui_version.py, if present."""
    base = Path(comfyui_dir)
    for p in (base / "ComfyUI" / "comfyui_version.py", base / "comfyui_version.py"):
        try:
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.startswith("__version__"):
                    return line.split("=", 1)[1].strip().strip("\"'")
        except OSError:
            continue
    return None


def version_tuple(v: str | None) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in (v or "").split(".")[:3])
    except ValueError:
        return ()


def has_relayvsr_models(comfyui_dir: str | Path) -> bool:
    """True if any RelayVSR diffusion model sits in this ComfyUI's models folder."""
    d = comfyui_root(comfyui_dir) / "models" / "diffusion_models"
    try:
        return any(d.rglob("relayvsr_*.safetensors"))
    except OSError:
        return False


def comfyui_root(comfyui_dir: str | Path) -> Path:
    """The ComfyUI folder itself (inside a portable install, or the dir)."""
    base = Path(comfyui_dir)
    return base / "ComfyUI" if (base / "ComfyUI").is_dir() else base
