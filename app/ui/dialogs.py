"""Settings, first-run (find EasyAI) and model download dialogs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from app import easyai_link
from app.comfy.launcher import ComfyLauncher
from app.comfy.client import ComfyClient
from app.config import Config
from app.ui import theme
from app.vsr import models


class PathRow(QWidget):
    """A line edit with a Browse… button (from EasyAI's settings dialog)."""

    def __init__(self, value: str = "", folder: bool = True, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(value)
        b = QPushButton("Browse…")
        b.clicked.connect(self._browse)
        row.addWidget(self.edit, 1)
        row.addWidget(b)
        self.folder = folder

    def _browse(self):
        start = self.edit.text() or str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "Choose a folder", start)
        if d:
            self.edit.setText(str(Path(d)))

    def text(self) -> str:
        return self.edit.text().strip()

    def setText(self, s: str) -> None:
        self.edit.setText(s)


# --------------------------------------------------------------------------
class FirstRunDialog(QDialog):
    """Ask where EasyAI is, and borrow its ComfyUI settings."""

    def __init__(self, cfg: Config, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("Welcome to EasyUpscaler")
        self.setMinimumWidth(620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        title = QLabel("Where is EasyAI?")
        title.setObjectName("Big")
        lay.addWidget(title)
        msg = QLabel("EasyUpscaler uses the same ComfyUI as EasyAI, so you only need one copy of "
                     "the AI engine. Point to your EasyAI folder and its engine settings will "
                     "be used here.")
        msg.setWordWrap(True)
        lay.addWidget(msg)
        found = easyai_link.find()
        self.path = PathRow(str(found.folder) if found else cfg.get("easyai_dir") or "")
        self.path.edit.textChanged.connect(self._check)
        lay.addWidget(self.path)
        self.result = QLabel("")
        self.result.setWordWrap(True)
        lay.addWidget(self.result)
        btns = QDialogButtonBox()
        self.ok = btns.addButton("Use this EasyAI", QDialogButtonBox.AcceptRole)
        self.ok.setObjectName("Primary")
        skip = btns.addButton("Set ComfyUI up by hand", QDialogButtonBox.RejectRole)
        skip.setToolTip("Open Settings and enter the ComfyUI folder yourself.")
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self._found = None
        self._check()

    def _check(self):
        self._found = easyai_link.read(self.path.text()) if self.path.text() else None
        if self._found:
            v = easyai_link.comfyui_version(self._found.comfyui_dir)
            ok_v = easyai_link.version_tuple(v) >= (0, 45, 0) if v else True
            vtxt = f"ComfyUI {v}" if v else "ComfyUI (version unknown)"
            colour = theme.OK if ok_v else theme.WARN
            extra = "" if ok_v else " — RelayVSR needs 0.45.0 or newer; update ComfyUI first."
            self.result.setText(f"Found: {self._found.comfyui_dir}\n{vtxt} at "
                                f"{self._found.values.get('comfyui_server', '127.0.0.1:8188')}{extra}")
            self.result.setStyleSheet(f"color:{colour};")
        else:
            self.result.setText("No EasyAI settings.json with a ComfyUI folder found there.")
            self.result.setStyleSheet(f"color:{theme.BAD};")
        self.ok.setEnabled(bool(self._found))

    def _accept(self):
        if self._found:
            easyai_link.apply(self.cfg, self._found)
            self.cfg.set("first_run_done", True)
            self.cfg.save()
            self.accept()


# --------------------------------------------------------------------------
class SettingsDialog(QDialog):
    def __init__(self, cfg: Config, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("Settings")
        self.setMinimumWidth(660)
        lay = QVBoxLayout(self)

        g1 = QGroupBox("EasyAI")
        f1 = QFormLayout(g1)
        self.easyai = PathRow(cfg.get("easyai_dir") or "")
        f1.addRow("EasyAI folder", self.easyai)
        imp = QPushButton("Re-import ComfyUI settings from EasyAI")
        imp.clicked.connect(self._import)
        f1.addRow("", imp)
        lay.addWidget(g1)

        g2 = QGroupBox("The AI engine (ComfyUI)")
        f2 = QFormLayout(g2)
        self.comfy = PathRow(cfg.get("comfyui_dir") or "")
        self.comfy.edit.textChanged.connect(self._fill_launchers)
        f2.addRow("ComfyUI folder", self.comfy)
        self.launcher = QComboBox()
        self.launcher.setEditable(True)
        f2.addRow("Start file", self.launcher)
        self.server = QLineEdit(cfg.server)
        f2.addRow("Address", self.server)
        self.auto = QCheckBox("Start ComfyUI automatically")
        self.auto.setChecked(bool(cfg.get("auto_launch")))
        f2.addRow("", self.auto)
        self.stop_exit = QCheckBox("Stop ComfyUI when EasyUpscaler closes (if EasyUpscaler started it)")
        self.stop_exit.setChecked(bool(cfg.get("stop_engine_on_exit")))
        f2.addRow("", self.stop_exit)
        test_row = QHBoxLayout()
        tb = QPushButton("Test now")
        tb.clicked.connect(self._test)
        self.test_label = QLabel("")
        test_row.addWidget(tb)
        test_row.addWidget(self.test_label, 1)
        f2.addRow("", test_row)
        lay.addWidget(g2)

        g3 = QGroupBox("Folders and clean-up")
        f3 = QFormLayout(g3)
        self.out = PathRow(str(cfg.output_dir))
        f3.addRow("Finished videos", self.out)
        self.work = PathRow(str(cfg.work_dir))
        f3.addRow("Work files (chunks)", self.work)
        self.del_work = QCheckBox("Delete chunk files when a video finishes (no Re-join afterwards)")
        self.del_work.setChecked(bool(cfg.get("delete_work_after_success")))
        f3.addRow("", self.del_work)
        self.clean = QCheckBox("Delete ComfyUI's own copy of each chunk after it is collected")
        self.clean.setChecked(bool(cfg.get("clean_comfy_output")))
        f3.addRow("", self.clean)
        lay.addWidget(g3)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self._fill_launchers()

    def _fill_launchers(self):
        cur = self.launcher.currentText() or self.cfg.get("comfyui_launcher")
        self.launcher.clear()
        names = ComfyLauncher(self.comfy.text() or ".", "", ComfyClient(self.cfg.server)).find_launchers()
        self.launcher.addItems(names)
        self.launcher.setCurrentText(cur)

    def _import(self):
        found = easyai_link.read(self.easyai.text())
        if not found:
            QMessageBox.warning(self, "EasyAI", "No EasyAI settings were found in that folder.")
            return
        v = found.values
        self.comfy.setText(v.get("comfyui_dir", ""))
        self.launcher.setCurrentText(v.get("comfyui_launcher", "run_nvidia_gpu.bat"))
        self.server.setText(v.get("comfyui_server", "127.0.0.1:8188"))
        self.auto.setChecked(bool(v.get("auto_launch", True)))
        self.stop_exit.setChecked(bool(v.get("stop_engine_on_exit", True)))
        self.test_label.setText("Imported — press Save to keep.")

    def _test(self):
        c = ComfyClient(self.server.text().strip())
        v = easyai_link.comfyui_version(self.comfy.text())
        alive = c.is_alive()
        self.test_label.setText(("Running" if alive else "Not running") +
                                (f" · ComfyUI {v}" if v else ""))
        self.test_label.setStyleSheet(f"color:{theme.OK if alive else theme.WARN};")

    def _save(self):
        c = self.cfg
        c.set("easyai_dir", self.easyai.text())
        c.set("comfyui_dir", self.comfy.text())
        c.set("comfyui_launcher", self.launcher.currentText())
        c.set("comfyui_server", self.server.text().strip() or "127.0.0.1:8188")
        c.set("auto_launch", self.auto.isChecked())
        c.set("stop_engine_on_exit", self.stop_exit.isChecked())
        c.set_folder("output_dir", self.out.text())
        c.set_folder("work_dir", self.work.text())
        c.set("delete_work_after_success", self.del_work.isChecked())
        c.set("clean_comfy_output", self.clean.isChecked())
        c.save()
        self.accept()


# --------------------------------------------------------------------------
class ModelsDialog(QDialog):
    """Download the RelayVSR model files into ComfyUI - only on the user's click."""

    def __init__(self, cfg: Config, have: set[int], parent=None):
        super().__init__(parent)
        from app.workers import DownloadWorker
        self._Worker = DownloadWorker
        self.cfg = cfg
        self.models_dir = easyai_link.comfyui_root(cfg.get("comfyui_dir")) / "models"
        self.setWindowTitle("Download RelayVSR models")
        self.setMinimumWidth(600)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Files go into:\n{self.models_dir}"))
        self.boxes = {}
        for s in (2, 4):
            files = models.files_for([s])
            size = sum(f.size for f in files)
            names = "\n    ".join(f"{f.folder}/{f.name}" for f in files)
            cb = QCheckBox(f"×{s} upscaling — {models.human(size)}\n    {names}")
            cb.setChecked(s not in have)
            cb.setEnabled(s not in have)
            if s in have:
                cb.setText(cb.text() + "\n    (already installed)")
            self.boxes[s] = cb
            lay.addWidget(cb)
        src = QLabel("Source: huggingface.co/Comfy-Org/RelayVSR (Apache-2.0). "
                     "An interrupted download continues where it stopped.")
        src.setObjectName("Hint")
        src.setWordWrap(True)
        lay.addWidget(src)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        lay.addWidget(self.bar)
        self.status = QLabel("")
        self.status.setObjectName("Mono")
        lay.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        self.go = QPushButton("Download")
        self.go.setObjectName("Primary")
        self.go.clicked.connect(self._start)
        self.cancel = QPushButton("Close")
        self.cancel.clicked.connect(self._close)
        row.addWidget(self.go)
        row.addWidget(self.cancel)
        lay.addLayout(row)
        self.worker = None
        self.success = False

    def _start(self):
        scales = [s for s, b in self.boxes.items() if b.isChecked() and b.isEnabled()]
        if not scales:
            return
        files = models.files_for(scales)
        self.go.setEnabled(False)
        self.worker = self._Worker(files, self.models_dir, self)
        self.worker.progress.connect(lambda p, t: (self.bar.setValue(p), self.status.setText(t)))
        self.worker.done.connect(self._done)
        self.worker.start()

    def _done(self, ok: bool, msg: str):
        self.status.setText(msg)
        self.go.setEnabled(not ok)
        self.success = ok
        if ok:
            self.bar.setValue(100)

    def _close(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(5000)
        self.accept() if self.success else self.reject()

    def closeEvent(self, e):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(5000)
        super().closeEvent(e)
