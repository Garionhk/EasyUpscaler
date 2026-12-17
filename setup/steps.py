"""What the installer does, in order.

Follows the other Easy* installers: a list of steps, each of which checks
whether its work is already done first. A second run costs nothing, and a
stopped download carries on where it was.

One thing is different here. The other programs are a single .exe; EasyUpscaler
is an .exe plus a folder of libraries (300 MB of video code that a single .exe
would have to unpack on every start). So in the EasyAI folder there are:

    EasyUpscaler.exe         beside EasyAI.exe
    EasyUpscaler_internal\\   the program's libraries - replaced by an update
    EasyUpscaler\\            settings, queue, work files, results - never replaced

Nothing here touches Qt, so the same sequence runs from a test.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from app import easyai_link
from app.paths import APP_FOLDER, EASYAI_MARKERS, resource_dir
from app.vsr import models
from setup.download import Cancelled, DownloadError, download, free_space

APP_EXE = "EasyUpscaler.exe"
SETUP_EXE = "EasyUpscaler Setup.exe"
LIBRARIES = "EasyUpscaler_internal"          # contents_directory in EasyUpscaler.spec
PAYLOAD = "payload.zip"                      # made by "EasyUpscaler Setup.spec"

#: The unpacked program, twice over: an update holds old and new side by side.
PROGRAM_BYTES = 800 * 1024 ** 2

MIN_COMFYUI = (0, 45, 0)

#: ComfyUI reads either name for the same models.
_SAME_FOLDER = {"diffusion_models": ("diffusion_models", "unet")}


class SetupError(Exception):
    """Something that stops the install, phrased for a person."""


@dataclass
class Report:
    done: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failed


@dataclass
class Choices:
    easyai_dir: Path
    #: Which RelayVSR pairs to fetch. EasyUpscaler needs at least one.
    scales: tuple[int, ...] = (2, 4)


# -- finding things ---------------------------------------------------------

def looks_like_easyai(folder: Path | str) -> bool:
    """EasyAI's own program file, and nothing else: several programs here have
    a settings.json, so that proves nothing."""
    folder = Path(folder)
    return any((folder / marker).is_file() for marker in EASYAI_MARKERS)


def guess_easyai_dir() -> Path | None:
    """This installer's own folder first, since it is often dropped beside
    EasyAI.exe; then the EasyAI on this PC with the newest ComfyUI."""
    here = Path(sys.executable).parent
    if looks_like_easyai(here):
        return here
    found = easyai_link.find()
    if found and looks_like_easyai(found.folder):
        return found.folder
    return next((c for c in easyai_link.candidates() if looks_like_easyai(c)), None)


def model_roots(comfyui_dir: Path | str, folder: str) -> list[Path]:
    """Every place this ComfyUI looks for one kind of model.

    Its own models folder, plus anything in extra_model_paths.yaml - EasyAI
    Setup writes that file when models are kept on another drive, and missing
    it would mean downloading ten gigabytes somebody already has.
    """
    root = easyai_link.comfyui_root(comfyui_dir)
    names = _SAME_FOLDER.get(folder, (folder,))
    roots = [root / "models" / name for name in names]
    config = root / "extra_model_paths.yaml"
    try:
        import yaml
        sections = yaml.safe_load(config.read_text(encoding="utf-8-sig")) or {}
    except Exception:            # no file, or not one we can read
        return roots
    for section in sections.values() if isinstance(sections, dict) else ():
        if not isinstance(section, dict):
            continue
        base = Path(os.path.expandvars(os.path.expanduser(str(section.get("base_path") or ""))))
        for name in names:
            for line in str(section.get(name) or "").splitlines():
                if line.strip():
                    roots.append(root / base / line.strip())
    return roots


def present(model: models.ModelFile, comfyui_dir: Path | str) -> Path | None:
    """Where this model already is, whole, or None. Sub-folders count."""
    for base in model_roots(comfyui_dir, model.folder):
        try:
            for found in base.rglob(model.name):
                if found.is_file() and found.stat().st_size == model.size:
                    return found
        except OSError:
            continue
    return None


def missing(scales, comfyui_dir: Path | str) -> list[models.ModelFile]:
    return [m for m in models.files_for(scales) if present(m, comfyui_dir) is None]


def _gb(n: float) -> str:
    return f"{n / 1024 ** 3:.1f} GB"


# -- the installation -------------------------------------------------------

class Installer:
    """One installation attempt."""

    def __init__(self, choices: Choices, on_say=None, on_progress=None,
                 should_stop=None, payload: Path | None = None):
        self.choices = choices
        self.easyai_dir = Path(choices.easyai_dir)
        self.data_dir = self.easyai_dir / APP_FOLDER
        self.payload = Path(payload) if payload else resource_dir() / PAYLOAD
        self._say_cb = on_say
        self._progress_cb = on_progress
        self._stop = should_stop or (lambda: False)
        self.report = Report()
        self.easyai: easyai_link.EasyAISettings | None = None

    def _say(self, message: str) -> None:
        print(f"[setup] {message}")
        if self._say_cb:
            self._say_cb(message)

    def _problem(self, message: str) -> None:
        self._say(f"  !! {message}")
        self.report.failed.append(message)

    def run(self) -> Report:
        steps = (
            ("Checking the folder", self.check_folder),
            ("Checking disk space", self.check_space),
            ("Installing the program", self.install_program),
            ("Writing the settings", self.write_settings),
            ("Fetching the RelayVSR models", self.install_models),
        )
        for index, (title, step) in enumerate(steps, start=1):
            if self._stop():
                self.report.failed.append("Stopped.")
                break
            self._say("")
            self._say(f"[{index}/{len(steps)}] {title}")
            try:
                step()
            except Cancelled:
                self._problem("Stopped.")
                break
            except SetupError as e:
                self._problem(str(e))
                break
            except (OSError, zipfile.BadZipFile) as e:
                self._problem(f"{title}: {e}")
                break
        return self.report

    # -- 1 -----------------------------------------------------------------
    def check_folder(self) -> None:
        if not looks_like_easyai(self.easyai_dir):
            raise SetupError(f"There is no EasyAI.exe in {self.easyai_dir}. "
                             "Choose the folder EasyAI.exe is in.")
        self._say(f"  found EasyAI in {self.easyai_dir}")
        self.easyai = easyai_link.read(self.easyai_dir)
        if self.easyai is None:
            return
        comfyui = self.easyai.comfyui_dir
        self._say(f"  ComfyUI is at {comfyui}")
        version = easyai_link.comfyui_version(comfyui)
        if version is None:
            return
        self._say(f"  ComfyUI version {version}")
        if easyai_link.version_tuple(version) < MIN_COMFYUI:
            self._problem(f"ComfyUI {version} is too old for RelayVSR, which needs 0.45.0 or "
                          "newer. Run EasyAI Setup to update it.")

    # -- 2 -----------------------------------------------------------------
    def check_space(self) -> None:
        needs: dict[str, list] = {}

        def add(where: Path, amount: int) -> None:
            drive = Path(where).resolve().anchor
            needs.setdefault(drive, [where, 0])[1] += amount

        add(self.easyai_dir, PROGRAM_BYTES)
        if self.easyai:
            root = easyai_link.comfyui_root(self.easyai.comfyui_dir)
            if root.is_dir():
                add(root, sum(m.size for m in missing(self.choices.scales, root)))
        for drive, (where, amount) in needs.items():
            free = free_space(where)
            self._say(f"  {drive}  {_gb(free)} free, about {_gb(amount)} needed")
            if free < amount:
                raise SetupError(f"There is not enough room on {drive} - {_gb(free)} free, "
                                 f"and about {_gb(amount)} is needed.")

    # -- 3 -----------------------------------------------------------------
    def install_program(self) -> None:
        if not self.payload.is_file():
            # Only when run from source, where nothing has been built.
            self._say(f"  no built {APP_EXE} to install (running from source)")
            self.report.skipped.append(APP_EXE)
            return
        exe, libraries = self.easyai_dir / APP_EXE, self.easyai_dir / LIBRARIES
        if exe.is_file():
            try:
                with open(exe, "r+b"):
                    pass
            except PermissionError:
                raise SetupError("EasyUpscaler is open, so it cannot be replaced. Close it and "
                                 "press Install again. Nothing has been changed.") from None

        # Unpacked to one side first, so a full disk or a lost connection to a
        # drive never leaves half a program where a working one was.
        staging = self.easyai_dir / f"{LIBRARIES}.new"
        shutil.rmtree(staging, ignore_errors=True)
        try:
            with zipfile.ZipFile(self.payload) as archive:
                names = archive.namelist()
                if APP_EXE not in names or not any(n.startswith(LIBRARIES + "/") for n in names):
                    raise SetupError("This installer is incomplete. Download it again.")
                for name in names:
                    if self._stop():
                        raise Cancelled(APP_EXE)
                    archive.extract(name, staging)
            self._swap_in(staging, exe, libraries)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self._say(f"  {APP_EXE} installed")
        self.report.done.append(APP_EXE)
        self._install_self()

    def _swap_in(self, staging: Path, exe: Path, libraries: Path) -> None:
        """Replace the program in one go, putting the old one back on failure."""
        moved = []
        try:
            for target in (libraries, exe):
                old = target.with_name(target.name + ".old")
                if old.is_dir():
                    shutil.rmtree(old)
                elif old.exists():
                    old.unlink()
                if target.exists():
                    os.replace(target, old)
                    moved.append((old, target))
                os.replace(staging / target.name, target)
        except OSError as e:
            for old, target in reversed(moved):
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                elif target.exists():
                    target.unlink()
                os.replace(old, target)
            raise SetupError(f"EasyUpscaler could not be put in place ({e}). Close it if it is "
                             "open and press Install again. Any earlier copy was kept.") from e
        for old, _target in moved:
            if old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
            else:
                try:
                    old.unlink()
                except OSError:
                    pass

    def _install_self(self) -> None:
        """Leave a copy of the installer too, to add the other scale later."""
        if not getattr(sys, "frozen", False):
            return
        source, target = Path(sys.executable), self.easyai_dir / SETUP_EXE
        try:
            if source.resolve() != target.resolve():
                shutil.copy2(source, target)
                self._say(f"  {SETUP_EXE} installed")
        except OSError:
            self._say("  (could not leave a copy of the installer here)")

    # -- 4 -----------------------------------------------------------------
    def write_settings(self) -> None:
        """Point EasyUpscaler at EasyAI's ComfyUI. EasyAI's own file is only read.

        Merged into what is there, so running this again keeps every choice.
        """
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / "settings.json"
        current: dict = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8-sig"))
                current = loaded if isinstance(loaded, dict) else {}
            except (OSError, json.JSONDecodeError):
                pass
        current["easyai_dir"] = str(self.easyai_dir)
        if self.easyai is None:
            self._say("  EasyAI has no ComfyUI yet, so EasyUpscaler will ask for it on first start")
        elif not current.get("comfyui_dir"):
            current.update(self.easyai.values)
            current["first_run_done"] = True
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
        self._say(f"  settings are in {path}")

    # -- 5 -----------------------------------------------------------------
    def install_models(self) -> None:
        if not self.choices.scales:
            self._say("  skipped, as asked")
            return
        root = easyai_link.comfyui_root(self.easyai.comfyui_dir) if self.easyai else None
        if root is None or not root.is_dir():
            self._problem("The models were not downloaded, because EasyAI has no ComfyUI yet. "
                          "Run EasyAI Setup, then this again.")
            return
        todo = missing(self.choices.scales, root)
        for model in models.files_for(self.choices.scales):
            if model not in todo:
                self._say(f"  {model.name} is already here")
                self.report.skipped.append(model.name)
        for model in todo:
            if self._stop():
                raise Cancelled(model.name)
            self._say(f"  fetching {model.name} ({_gb(model.size)})")
            try:
                download(model.url, root / "models" / model.folder / model.name,
                         expected_bytes=model.size, sha256=model.sha256,
                         on_progress=self._progress_cb, should_stop=self._stop)
                self.report.done.append(model.name)
            except DownloadError as e:
                self._problem(f"{model.name}: {e}")


def summarise(report: Report, choices: Choices) -> str:
    lines = []
    if report.done:
        lines.append("Installed: " + ", ".join(report.done))
    if report.skipped:
        lines.append("Already there: " + ", ".join(report.skipped))
    lines.append("")
    if report.failed:
        lines.append("These did not work:")
        lines += [f"  • {problem}" for problem in report.failed]
    else:
        lines.append(f"Done. {APP_EXE} is in {choices.easyai_dir}.")
    return "\n".join(lines)
