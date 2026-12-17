"""EasyUpscaler Setup, against a pretend EasyAI folder. Nothing is downloaded."""
from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest

from app import paths
from app.vsr import models
from setup import steps


def _touch(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _place(model: models.ModelFile, folder: Path, size: int | None = None) -> None:
    """A file of the right length that takes no room."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / model.name, "wb") as f:
        f.truncate(model.size if size is None else size)


@pytest.fixture
def small_models(monkeypatch):
    """Same names and folders, but a few bytes each."""
    files = tuple(models.ModelFile(m.scale, m.folder, m.name, 10 + i)
                  for i, m in enumerate(models.FILES))
    monkeypatch.setattr(models, "FILES", files)
    return files


@pytest.fixture
def easyai(tmp_path, small_models) -> Path:
    root = tmp_path / "EasyAI"
    _touch(root / "EasyAI.exe")
    portable = root / "ComfyUI_windows_portable"
    (portable / "ComfyUI" / "models").mkdir(parents=True)
    _touch(portable / "ComfyUI" / "comfyui_version.py", '__version__ = "0.48.2"\n')
    _touch(root / "settings.json", json.dumps({
        "comfyui_dir": str(portable), "comfyui_server": "127.0.0.1:8188",
        "comfyui_launcher": "run_nvidia_gpu.bat", "theme": "dark"}))
    return root


def _payload(tmp_path: Path, version: str = "new") -> Path:
    path = tmp_path / f"{version}.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(steps.APP_EXE, version)
        z.writestr(f"{steps.LIBRARIES}/{version}.dll", version)
    return path


@pytest.fixture
def downloads(monkeypatch):
    """Stand in for the network, and record what was asked of it."""
    asked = []

    def fake(url, target, expected_bytes=0, sha256="", on_progress=None, should_stop=None):
        asked.append((url, Path(target)))
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(b"0" * expected_bytes)
        return target

    monkeypatch.setattr(steps, "download", fake)
    return asked


def _install(easyai, payload, scales=(2, 4), **kw):
    return steps.Installer(steps.Choices(easyai, scales), payload=payload, **kw).run()


def test_a_first_install(easyai, tmp_path, downloads):
    before = (easyai / "settings.json").read_bytes()
    report = _install(easyai, _payload(tmp_path))
    assert report.ok, report.failed
    assert (easyai / "EasyUpscaler.exe").read_text() == "new"
    assert (easyai / "EasyUpscaler_internal" / "new.dll").is_file()
    assert not list(easyai.glob("*.new")) and not list(easyai.glob("*.old"))
    ours = json.loads((easyai / "EasyUpscaler" / "settings.json").read_text("utf-8"))
    assert ours["comfyui_dir"] == str(easyai / "ComfyUI_windows_portable")
    assert ours["easyai_dir"] == str(easyai) and ours["first_run_done"] is True
    assert "theme" not in ours
    assert (easyai / "settings.json").read_bytes() == before, "EasyAI's file was changed"
    root = easyai / "ComfyUI_windows_portable" / "ComfyUI" / "models"
    assert [t for _u, t in downloads] == [root / m.folder / m.name for m in models.FILES]


def test_only_the_chosen_scale_is_fetched(easyai, tmp_path, downloads):
    _install(easyai, _payload(tmp_path), scales=(2,))
    assert len(downloads) == 2 and all("_x2_" in url for url, _t in downloads)


def test_a_second_run_downloads_nothing_and_keeps_choices(easyai, tmp_path, downloads):
    _install(easyai, _payload(tmp_path))
    downloads.clear()
    settings = easyai / "EasyUpscaler" / "settings.json"
    kept = json.loads(settings.read_text("utf-8")) | {"scale": 4, "comfyui_server": "127.0.0.1:9000"}
    settings.write_text(json.dumps(kept), encoding="utf-8")
    video = _touch(easyai / "EasyUpscaler" / "output" / "holiday.mp4")

    report = _install(easyai, _payload(tmp_path, "newer"))
    assert report.ok and not downloads
    assert (easyai / "EasyUpscaler.exe").read_text() == "newer"
    assert not (easyai / "EasyUpscaler_internal" / "new.dll").exists(), "old libraries left behind"
    assert json.loads(settings.read_text("utf-8")) == kept
    assert video.is_file()


def test_a_running_program_is_left_alone(easyai, tmp_path, downloads, monkeypatch):
    _install(easyai, _payload(tmp_path))
    real = open

    def locked(file, mode="r", *a, **k):
        if Path(file).name == steps.APP_EXE and "+" in mode:
            raise PermissionError(13, "in use")
        return real(file, mode, *a, **k)

    monkeypatch.setattr("builtins.open", locked)
    report = _install(easyai, _payload(tmp_path, "newer"))
    assert "Close it" in report.failed[0]
    assert (easyai / "EasyUpscaler.exe").read_text() == "new"


def test_a_failed_swap_puts_the_old_program_back(easyai, tmp_path, downloads, monkeypatch):
    _install(easyai, _payload(tmp_path))
    real = os.replace

    def fails_on_the_exe(src, dst):
        if Path(src).parent.name.endswith(".new") and Path(dst).name == steps.APP_EXE:
            raise PermissionError(13, "in use")
        return real(src, dst)

    monkeypatch.setattr(steps.os, "replace", fails_on_the_exe)
    report = _install(easyai, _payload(tmp_path, "newer"))
    assert not report.ok
    assert (easyai / "EasyUpscaler.exe").read_text() == "new"
    assert [p.name for p in (easyai / "EasyUpscaler_internal").iterdir()] == ["new.dll"]


def test_not_an_easyai_folder(tmp_path, downloads):
    report = _install(tmp_path, _payload(tmp_path))
    assert not report.ok and not downloads
    assert not (tmp_path / "EasyUpscaler.exe").exists()


def test_easyai_without_comfyui_gets_the_program_and_is_told(easyai, tmp_path, downloads):
    (easyai / "settings.json").unlink()
    report = _install(easyai, _payload(tmp_path))
    assert (easyai / "EasyUpscaler.exe").is_file() and not downloads
    assert "Run EasyAI Setup" in report.failed[0]


def test_an_old_comfyui_is_reported(easyai, tmp_path, downloads):
    _touch(easyai / "ComfyUI_windows_portable" / "ComfyUI" / "comfyui_version.py",
           '__version__ = "0.44.1"\n')
    assert "0.45.0" in _install(easyai, _payload(tmp_path)).failed[0]


def test_models_are_found_wherever_comfyui_looks(easyai, tmp_path):
    comfy = easyai / "ComfyUI_windows_portable"
    x2_net, x2_vae, x4_net, x4_vae = models.FILES
    _place(x2_net, comfy / "ComfyUI" / "models" / "unet" / "RelayVSR")
    shelf = tmp_path / "AI Models"
    _place(x2_vae, shelf / "vae" / "RelateVSR")
    _place(x4_vae, shelf / "vae", size=3)                    # cut short
    _touch(comfy / "ComfyUI" / "extra_model_paths.yaml",
           f"shelf:\n  base_path: {shelf.as_posix()}\n  vae: |\n    nowhere/\n    vae/\n")
    assert steps.missing((2, 4), comfy) == [x4_net, x4_vae]


def test_settings_stay_out_of_easyais_own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "frozen", lambda: True)
    monkeypatch.setattr(paths, "install_dir", lambda: tmp_path)
    assert paths.data_dir() == tmp_path                      # the portable zip
    _touch(tmp_path / "EasyAI.exe")
    assert paths.data_dir() == tmp_path / "EasyUpscaler"     # installed by Setup


def test_the_window_opens_and_shows_what_is_missing(easyai, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from setup.ui import SetupWindow
    monkeypatch.setattr(steps, "guess_easyai_dir", lambda: easyai)
    window = SetupWindow()
    assert window.install_btn.isEnabled() and "0.48.2" in window.folder_hint.text()
    assert all("to download" in tick.text() for tick in window.scales.values())
    for m in models.files_for([2]):
        _place(m, easyai / "ComfyUI_windows_portable" / "ComfyUI" / "models" / m.folder)
    window._check_folder()
    assert "already installed" in window.scales[2].text()
    window.folder.setText(str(easyai.parent))
    assert not window.install_btn.isEnabled()
