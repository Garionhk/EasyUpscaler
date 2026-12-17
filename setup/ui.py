"""The installer's window: choose where and what, then watch it happen.

The work runs on a QThread and reaches the window only through signals. The
page scrolls; the progress bar and buttons are pinned below it, because they
are what somebody looks at during a ten-gigabyte download.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from app import VERSION_LABEL, easyai_link
from app.ui import theme
from app.vsr import models
from setup import steps
from setup.download import Progress, format_eta
from setup.scroll import fit_to_screen, vertical_scroll

TITLE = "EasyUpscaler Setup"


class _Worker(QThread):
    said = Signal(str)
    progressed = Signal(object)      # setup.download.Progress
    done = Signal(object)            # steps.Report

    def __init__(self, choices: steps.Choices, parent=None):
        super().__init__(parent)
        self.choices = choices
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        installer = steps.Installer(
            self.choices, on_say=self.said.emit, on_progress=self.progressed.emit,
            should_stop=lambda: self._cancelled)
        try:
            report = installer.run()
        except Exception as e:                  # never let a thread die silently
            import traceback
            traceback.print_exc()
            report = installer.report
            report.failed.append(f"{type(e).__name__}: {e}")
        self.done.emit(report)


class SetupWindow(QMainWindow):
    WANTED = (760, 780)
    SMALLEST = (560, 320)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{TITLE}  ·  {VERSION_LABEL}")
        self._worker: _Worker | None = None
        self._build()
        fit_to_screen(self, self.WANTED, self.SMALLEST, margin=80)

    # ------------------------------------------------------------- layout
    def _build(self) -> None:
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(22, 20, 22, 14)
        column.setSpacing(14)
        title = QLabel("Install EasyUpscaler")
        title.setObjectName("Title")
        column.addWidget(title)
        blurb = QLabel(
            "EasyUpscaler goes into your EasyAI folder, so the programs sit together and share "
            "one ComfyUI. Its settings and videos are kept in an EasyUpscaler folder of their "
            "own. EasyAI's files are not changed.")
        blurb.setObjectName("Hint")
        blurb.setWordWrap(True)
        column.addWidget(blurb)
        column.addWidget(self._folder_box())
        column.addWidget(self._models_box())
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(120)
        column.addWidget(self.log, 1)
        outer.addWidget(vertical_scroll(page), 1)

        pinned = QWidget()
        bottom = QVBoxLayout(pinned)
        bottom.setContentsMargins(22, 8, 22, 16)
        bottom.setSpacing(8)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setVisible(False)
        bottom.addWidget(self.bar)
        self.status = QLabel("")
        self.status.setObjectName("Hint")
        self.status.setWordWrap(True)
        bottom.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self._close_or_stop)
        buttons.addWidget(self.close_btn)
        self.install_btn = QPushButton("Install")
        self.install_btn.setObjectName("Primary")
        self.install_btn.setMinimumHeight(38)
        self.install_btn.setMinimumWidth(150)
        self.install_btn.clicked.connect(self._start)
        buttons.addWidget(self.install_btn)
        bottom.addLayout(buttons)
        outer.addWidget(pinned)

        self.setCentralWidget(root)
        self._check_folder()

    @staticmethod
    def _panel(heading: str) -> tuple[QFrame, QVBoxLayout]:
        box = QFrame()
        box.setObjectName("Panel")
        column = QVBoxLayout(box)
        column.setContentsMargins(12, 11, 12, 11)
        column.setSpacing(6)
        label = QLabel(heading)
        label.setObjectName("Heading")
        column.addWidget(label)
        return box, column

    def _folder_box(self) -> QWidget:
        box, column = self._panel("Your EasyAI folder")
        row = QHBoxLayout()
        row.setSpacing(6)
        guess = steps.guess_easyai_dir()
        self.folder = QLineEdit(str(guess) if guess else "")
        self.folder.setPlaceholderText("The folder EasyAI.exe is in")
        self.folder.textChanged.connect(self._check_folder)
        row.addWidget(self.folder, 1)
        self.browse = QPushButton("Browse…")
        self.browse.clicked.connect(self._browse)
        row.addWidget(self.browse)
        column.addLayout(row)
        self.folder_hint = QLabel("")
        self.folder_hint.setWordWrap(True)
        column.addWidget(self.folder_hint)
        return box

    def _models_box(self) -> QWidget:
        box, column = self._panel("RelayVSR models")
        self.scales: dict[int, QCheckBox] = {}
        for scale in (2, 4):
            tick = QCheckBox()
            tick.setChecked(True)
            self.scales[scale] = tick
            column.addWidget(tick)
        hint = QLabel(
            "EasyUpscaler needs at least one. ×2 doubles the width and height, ×4 makes them "
            "four times larger. Models ComfyUI already has are not downloaded again. "
            "Source: huggingface.co/Comfy-Org/RelayVSR.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        column.addWidget(hint)
        return box

    # -------------------------------------------------------------- checks
    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Where is EasyAI?", self.folder.text())
        if chosen:
            self.folder.setText(chosen)

    def _check_folder(self) -> None:
        """Say whether this is the right folder, before anything is written."""
        path = self.folder.text().strip()
        good = bool(path) and steps.looks_like_easyai(path)
        comfyui = None
        colour = theme.WARN
        if not path:
            text, colour = "Choose the folder EasyAI.exe is in.", theme.MUTED
        elif not good:
            text = "There is no EasyAI.exe in that folder."
        else:
            link = easyai_link.read(path)
            comfyui = link.comfyui_dir if link else None
            version = easyai_link.comfyui_version(comfyui) if comfyui else None
            if comfyui is None:
                text = ("EasyAI found, but it has no ComfyUI yet. Run EasyAI Setup first, so "
                        "there is somewhere to put the models.")
            elif version and easyai_link.version_tuple(version) < steps.MIN_COMFYUI:
                text = (f"EasyAI found, but its ComfyUI is {version} and RelayVSR needs 0.45.0 "
                        "or newer. Run EasyAI Setup to update it.")
            else:
                text = f"EasyAI found. ComfyUI {version or ''} is at {comfyui}."
                colour = theme.OK
        self.folder_hint.setText(text)
        self.folder_hint.setStyleSheet(f"color:{colour};")
        self.install_btn.setEnabled(good)
        for scale, tick in self.scales.items():
            files = models.files_for([scale])
            todo = steps.missing([scale], comfyui) if comfyui else files
            size = sum(m.size for m in todo) / 1024 ** 3
            extra = f"{size:.1f} GB to download" if todo else "already installed"
            tick.setText(f"×{scale} upscaling  ({extra})")

    # ------------------------------------------------------------ running
    def _set_busy(self, busy: bool) -> None:
        for widget in (self.install_btn, self.folder, self.browse, *self.scales.values()):
            widget.setEnabled(not busy)
        self.close_btn.setEnabled(True)
        self.close_btn.setText("Stop" if busy else "Close")

    def _start(self) -> None:
        choices = steps.Choices(
            easyai_dir=Path(self.folder.text().strip()),
            scales=tuple(s for s, tick in self.scales.items() if tick.isChecked()))
        self._set_busy(True)
        self.log.setPlainText("")
        self._worker = _Worker(choices, self)
        self._worker.said.connect(self.log.appendPlainText)
        self._worker.progressed.connect(self._on_progress)
        self._worker.done.connect(lambda report: self._on_done(report, choices))
        self._worker.start()

    def _on_progress(self, progress: Progress) -> None:
        self.bar.setVisible(bool(progress.total))
        self.bar.setValue(progress.percent)
        parts = [progress.name, f"{progress.done / 1024 ** 3:.2f} of "
                                f"{progress.total / 1024 ** 3:.2f} GB"]
        if progress.speed:
            parts.append(f"{progress.speed / 1024 ** 2:.1f} MB/s")
        eta = format_eta(progress.eta_seconds)
        self.status.setText("  ·  ".join(parts + ([eta] if eta else [])))

    def _on_done(self, report: steps.Report, choices: steps.Choices) -> None:
        self.bar.setVisible(False)
        self.status.setText("")
        self._set_busy(False)
        self._check_folder()
        self.install_btn.setText("Run it again")
        self.log.appendPlainText("\n" + "=" * 58)
        self.log.appendPlainText(steps.summarise(report, choices))
        if report.ok:
            QMessageBox.information(self, TITLE, (
                f"EasyUpscaler is installed.\n\nYou will find {steps.APP_EXE} in "
                f"{choices.easyai_dir}, beside EasyAI.exe."))
        elif report.failed != ["Stopped."]:
            QMessageBox.warning(self, TITLE, "\n".join(
                ["Some of it did not work:", ""] + [f"• {p}" for p in report.failed]))

    # ------------------------------------------------------------ closing
    def _running(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _close_or_stop(self) -> None:
        if not self._running():
            self.close()
            return
        self.close_btn.setEnabled(False)
        self.status.setText("Stopping… a part-finished download is kept.")
        self._worker.cancel()

    def closeEvent(self, event) -> None:
        if self._running():
            answer = QMessageBox.question(
                self, TITLE, "The install is still going. Stop it?\n\nA part-finished download "
                             "is kept, so starting again carries on from there.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self._worker.cancel()
            if not self._worker.wait(70_000):    # a stalled connection times out in 60 s
                event.ignore()
                return
        super().closeEvent(event)
