"""The main window: EasyAI's layout - engine strip, tabs, menus, status bar."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QTabWidget, QVBoxLayout, QWidget,
)

from app import VERSION_LABEL, easyai_link
from app.comfy.client import ComfyClient
from app.comfy.launcher import ComfyLauncher
from app.config import Config, ensure_folders
from app.ui import theme
from app.ui.dialogs import FirstRunDialog, ModelsDialog, SettingsDialog
from app.ui.queue_tab import QueueTab
from app.ui.upscale_tab import UpscaleTab
from app.ui.widgets import open_folder
from app.vsr import media
from app.vsr.job import Job
from app.workers import EngineWorker, QueueItem, QueueManager, ReadinessWorker, State


class StartupSplash(QDialog):
    """Shown while ComfyUI is being found or started (from EasyAI)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("EasyUpscaler")
        self.setModal(True)
        self.setFixedSize(440, 190)
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)
        t = QLabel("EasyUpscaler")
        t.setObjectName("Big")
        lay.addWidget(t)
        self.message = QLabel("Starting up…")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        bar = QProgressBar()
        bar.setRange(0, 0)
        lay.addWidget(bar)
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.skip_btn = QPushButton("Carry on without it")
        row.addWidget(self.skip_btn)
        lay.addLayout(row)

    def set_message(self, text: str) -> None:
        self.message.setText(text)


class MainWindow(QMainWindow):
    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.setWindowTitle(f"EasyUpscaler — video upscaling of any length  ·  {VERSION_LABEL}")
        self.resize(1360, 880)
        self.setMinimumSize(1040, 700)
        if cfg.get("window_geometry"):
            try:
                self.restoreGeometry(bytes.fromhex(cfg.get("window_geometry")))
            except ValueError:
                pass
        self.client = ComfyClient(cfg.server)
        self.launcher = ComfyLauncher(cfg.get("comfyui_dir") or ".", cfg.get("comfyui_launcher"),
                                      self.client, int(cfg.get("launch_timeout") or 300))
        self.engine_worker: EngineWorker | None = None
        self.ready_worker: ReadinessWorker | None = None
        self.ready = None
        self.queue = QueueManager(cfg, self.launcher, self)
        self._last_preview: dict[str, QueueItem] = {}
        self._build()
        self._build_menu()
        self._build_status_bar()
        self._wire()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll_engine)
        self.timer.start(15000)

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        strip = QWidget()
        sl = QHBoxLayout(strip)
        sl.setContentsMargins(18, 10, 18, 6)
        self.engine_pill = QLabel("engine …")
        self.engine_pill.setObjectName("EnginePill")
        sl.addWidget(self.engine_pill)
        self.ready_badge = QLabel("")
        self.ready_badge.setObjectName("Badge")
        sl.addWidget(self.ready_badge)
        self.fix_btn = QPushButton("")
        self.fix_btn.setVisible(False)
        self.fix_btn.clicked.connect(self._fix_readiness)
        sl.addWidget(self.fix_btn)
        sl.addStretch(1)
        self.counter = QLabel("")
        self.counter.setObjectName("Counter")
        sl.addWidget(self.counter)
        lay.addWidget(strip)

        self.tabs = QTabWidget()
        self.upscale = UpscaleTab(self.cfg)
        self.queue_tab = QueueTab(self.queue)
        self.tabs.addTab(self.upscale, "⬆  Upscale")
        self.tabs.addTab(self.queue_tab, "☰  Queue")
        lay.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

    def _build_menu(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("&File")
        self._act(m, "Add videos…", self.upscale._choose_files, "Ctrl+O")
        self._act(m, "Open results folder", lambda: open_folder(self.cfg.output_dir))
        self._act(m, "Open work folder", lambda: open_folder(self.cfg.work_dir))
        m.addSeparator()
        self._act(m, "Settings…", self._open_settings, "Ctrl+,")
        m.addSeparator()
        self._act(m, "Quit", self.close, "Ctrl+Q")
        e = mb.addMenu("AI &engine")
        self._act(e, "Check", self._check_engine, "F5")
        self._act(e, "Start", self._start_engine)
        self._act(e, "Download RelayVSR models…", self._open_models)
        self._act(e, "Use EasyAI's ComfyUI…", self._first_run)
        h = mb.addMenu("&Help")
        self._act(h, "How it works", self._help)
        self._act(h, "About", self._about)

    def _act(self, menu, text, slot, shortcut=None):
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        a.triggered.connect(slot)
        menu.addAction(a)

    def _build_status_bar(self) -> None:
        self.vram_label = QLabel("")
        self.vram_label.setObjectName("Mono")
        self.engine_dot = QLabel("●")
        self.engine_dot.setStyleSheet(f"color:{theme.BAD};font-size:13px;")
        self.engine_text = QLabel("AI engine: not connected")
        self.statusBar().addPermanentWidget(self.vram_label)
        self.statusBar().addPermanentWidget(self.engine_text)
        self.statusBar().addPermanentWidget(self.engine_dot)

    def _wire(self) -> None:
        up = self.upscale
        up.queue_requested.connect(self._enqueue)
        up.preview_requested.connect(self._enqueue_preview)
        up.stop_requested.connect(self.queue.stop_current)
        up.compare_requested.connect(self._compare_source)
        up.models_requested.connect(self._open_models)
        self.queue.preview.connect(up.preview.show_bytes)
        self.queue.item_changed.connect(self._on_item_changed)
        self.queue.finished.connect(self._on_item_finished)
        self.queue.changed.connect(self._update_counter)
        self.queue.emptied.connect(lambda: up.set_running(False))
        self.queue_tab.compare_requested.connect(self._compare_item)
        self.queue_tab.rejoin_requested.connect(self._rejoin)

    # ---------------------------------------------------------------- engine
    def start(self) -> None:
        ensure_folders(self.cfg)
        if not self.cfg.get("first_run_done") or not self.cfg.get("comfyui_dir"):
            self._first_run()
        unfinished = self.queue.restore()
        self._update_counter()
        if self.client.is_alive():
            self._after_engine(True, "Already running.")
        else:
            self.splash = StartupSplash(self)
            self.splash.skip_btn.clicked.connect(self._skip_startup)
            self.engine_worker = EngineWorker(self.launcher, bool(self.cfg.get("auto_launch")), self)
            self.engine_worker.status.connect(self.splash.set_message)
            self.engine_worker.done.connect(self._on_engine_ready)
            self.engine_worker.start()
            self.splash.exec()
        if unfinished:
            if QMessageBox.question(
                    self, "Resume?",
                    f"{unfinished} video(s) were not finished last time.\n\n"
                    "Resume them now? Finished chunks are kept, so work continues "
                    "from the next unfinished chunk.") == QMessageBox.Yes:
                self.tabs.setCurrentWidget(self.queue_tab)
                self._start_queue_when_ready = True
                if self.ready is not None:
                    self.queue.start()

    def _skip_startup(self) -> None:
        if self.engine_worker:
            self.engine_worker.cancel()
        self.splash.accept()
        self._after_engine(False, "")

    def _on_engine_ready(self, ok: bool, message: str) -> None:
        if hasattr(self, "splash") and self.splash.isVisible():
            self.splash.accept()
        self._after_engine(ok, message)

    def _after_engine(self, ok: bool, message: str) -> None:
        self._set_engine_indicator(ok)
        if not ok and message:
            QMessageBox.warning(self, "The AI engine did not start",
                                message + "\n\nYou can look around, but nothing can be "
                                          "upscaled until ComfyUI is running.")
        self._check_readiness()

    def _set_engine_indicator(self, alive: bool) -> None:
        self.engine_dot.setStyleSheet(f"color:{theme.OK if alive else theme.BAD};font-size:13px;")
        self.engine_text.setText("AI engine: running" if alive else "AI engine: not running")
        v = easyai_link.comfyui_version(self.cfg.get("comfyui_dir") or "")
        vtxt = f" · ComfyUI {v}" if v else ""
        self.engine_pill.setText((f"engine live · {self.cfg.server}" if alive
                                  else f"engine down · {self.cfg.server}") + vtxt)
        self.engine_pill.setStyleSheet(f"color:{theme.MUTED if alive else theme.BAD};")
        self._refresh_vram(alive)

    def _refresh_vram(self, alive: bool) -> None:
        if not alive:
            self.vram_label.setText("")
            return
        try:
            stats = self.client.system_stats()
        except Exception:
            self.vram_label.setText("")
            return
        parts = []
        for d in stats.get("devices") or []:
            total, free = d.get("vram_total") or 0, d.get("vram_free") or 0
            if total:
                parts.append(f"VRAM {(total - free) / 2**30:.1f} / {total / 2**30:.0f} GB")
                break
        s = stats.get("system") or {}
        if s.get("ram_total"):
            parts.append(f"RAM {(s['ram_total'] - s.get('ram_free', 0)) / 2**30:.0f} / "
                         f"{s['ram_total'] / 2**30:.0f} GB")
        self.vram_label.setText("   ".join(parts))

    def _poll_engine(self) -> None:
        if self.queue.is_busy():
            self._refresh_vram(True)
            return
        alive = self.client.is_alive(timeout=1.0)
        self._set_engine_indicator(alive)
        if alive and (self.ready is None or not self.ready.alive):
            self._check_readiness()

    def _check_readiness(self) -> None:
        if self.ready_worker and self.ready_worker.isRunning():
            return
        self.ready_badge.setText("checking RelayVSR…")
        self.ready_worker = ReadinessWorker(self.cfg.server, self.cfg.get("comfyui_dir") or "", self)
        self.ready_worker.done.connect(self._on_ready)
        self.ready_worker.start()

    def _on_ready(self, r) -> None:
        self.ready = r
        self.queue.set_ready(r)
        self.upscale.set_ready(r)
        self.ready_badge.setText(r.summary())
        colour = theme.OK if r.ok else (theme.WARN if r.alive else theme.BAD)
        self.ready_badge.setStyleSheet(f"color:{colour};")
        self.fix_btn.setVisible(False)
        if r.alive and not r.version_ok:
            self.fix_btn.setText("Open ComfyUI's update folder")
            self.fix_btn.setVisible(True)
        elif r.alive and not r.missing_nodes and len(r.pairs) < 2:
            self.fix_btn.setText("Download models…")
            self.fix_btn.setVisible(True)
        if getattr(self, "_start_queue_when_ready", False) and r.ok:
            self._start_queue_when_ready = False
            self.queue.start()

    def _fix_readiness(self) -> None:
        r = self.ready
        if r and not r.version_ok:
            open_folder(Path(self.cfg.get("comfyui_dir")) / "update")
        else:
            self._open_models()

    def _check_engine(self) -> None:
        alive = self.client.is_alive()
        self._set_engine_indicator(alive)
        self._check_readiness()

    def _start_engine(self) -> None:
        if self.client.is_alive():
            QMessageBox.information(self, "Already running", "The AI engine is already running.")
            return
        self._apply_engine_settings()
        self.splash = StartupSplash(self)
        self.splash.skip_btn.clicked.connect(self._skip_startup)
        self.engine_worker = EngineWorker(self.launcher, True, self)
        self.engine_worker.status.connect(self.splash.set_message)
        self.engine_worker.done.connect(self._on_engine_ready)
        self.engine_worker.start()
        self.splash.exec()

    def _apply_engine_settings(self) -> None:
        self.client = ComfyClient(self.cfg.server)
        self.launcher.client = self.client
        self.launcher.comfyui_dir = Path(self.cfg.get("comfyui_dir") or ".")
        self.launcher.launcher_name = self.cfg.get("comfyui_launcher")
        self.launcher.timeout = int(self.cfg.get("launch_timeout") or 300)

    # --------------------------------------------------------------- dialogs
    def _first_run(self) -> None:
        d = FirstRunDialog(self.cfg, self)
        if d.exec() == QDialog.Accepted:
            self._apply_engine_settings()
        elif not self.cfg.get("comfyui_dir"):
            self._open_settings()

    def _open_settings(self) -> None:
        if SettingsDialog(self.cfg, self).exec() == QDialog.Accepted:
            self._apply_engine_settings()
            self.upscale.gallery.set_folder(self.cfg.output_dir)
            self.upscale.out_label.setText(f"Saved to {self.cfg.output_dir}")
            self._check_engine()

    def _open_models(self) -> None:
        if not self.cfg.get("comfyui_dir"):
            QMessageBox.warning(self, "Models", "Set the ComfyUI folder in Settings first.")
            return
        have = set(self.ready.pairs) if self.ready else set()
        ModelsDialog(self.cfg, have, self).exec()
        self._check_readiness()

    # ----------------------------------------------------------------- queue
    def _can_run(self, scale: int) -> bool:
        r = self.ready
        if r is None or not r.alive:
            QMessageBox.warning(self, "Not ready", "ComfyUI is not running. Use AI engine → Start.")
            return False
        if not r.version_ok or r.missing_nodes:
            QMessageBox.warning(self, "Not ready", r.summary())
            return False
        if not r.has(scale):
            if QMessageBox.question(self, "Models needed",
                                    f"The ×{scale} RelayVSR models are not installed.\n\n"
                                    "Download them now?") == QMessageBox.Yes:
                self._open_models()
            return False
        return True

    def _enqueue(self, sources: list, settings) -> None:
        if not self._can_run(settings.scale):
            return
        for s in sources:
            self.queue.add(QueueItem(s, settings))
        self.upscale.set_running(True)
        self.queue.start()
        self.statusBar().showMessage(f"Added {len(sources)} video(s) to the queue.", 8000)

    def _enqueue_preview(self, source: str, settings, start: int, frames: int) -> None:
        if not self._can_run(settings.scale):
            return
        item = QueueItem(source, settings, kind="preview", rng=(start, frames))
        self._last_preview[source] = item
        self.queue.add(item, front=True)
        self.upscale.set_running(True)
        self.queue.start()

    def _rejoin(self, item: QueueItem) -> None:
        s = self.upscale.settings()
        old = item.settings
        for k in ("out_codec", "out_crf", "crossfade_frames", "keep_audio"):
            setattr(old, k, getattr(s, k))
        rj = QueueItem(item.source, old, kind="rejoin", job_folder=item.job_folder)
        self.queue.add(rj, front=True)
        self.queue.start()

    def _on_item_changed(self, item: QueueItem) -> None:
        if item.state == State.RUNNING:
            self.upscale.set_running(True)
            self.upscale.set_progress(item.progress, f"{item.name}: {item.text}")

    def _on_item_finished(self, item: QueueItem) -> None:
        self.upscale.set_running(self.queue.is_busy())
        if item.state == State.DONE:
            self.upscale.set_progress(1.0, f"Finished: {Path(item.final).name}")
            if item.kind == "preview":
                self.upscale.compare_btn.setEnabled(True)
                self.upscale.preview.show_video(item.final)
                self._compare_item(item)
            else:
                self.upscale.add_result(item.final)
        elif item.state == State.FAILED:
            self.upscale.set_progress(0, f"Failed: {item.error[:300]}")
            QMessageBox.warning(self, "Upscale failed", f"{item.name}\n\n{item.error}")
        elif item.state == State.STOPPED:
            self.upscale.set_progress(item.progress, "Stopped. Press Start in the Queue tab to resume.")
        self._update_counter()

    def _update_counter(self) -> None:
        waiting = sum(1 for i in self.queue.items if i.state in (State.WAITING, State.RUNNING))
        self.counter.setText(f"{waiting} in queue" if waiting else "queue empty")

    # --------------------------------------------------------------- compare
    def _compare_source(self, source: str) -> None:
        item = self._last_preview.get(source)
        if item and item.state == State.DONE:
            self._compare_item(item)
        else:
            QMessageBox.information(self, "Compare", "Run a Test preview first, or open a "
                                    "finished video from the Queue tab.")

    def _compare_item(self, item: QueueItem) -> None:
        from app.ui.compare import CompareDialog
        if not item.final or not Path(item.final).is_file():
            return
        try:
            job = Job.load(Path(item.job_folder))
            info = job.info or media.probe(item.source)
            start = job.rng[0] if job.rng else 0
            seams = None if job.rng else job.seams()
            dlg = CompareDialog(item.source, info, item.final, start, (job.in_w, job.in_h),
                                seams, self)
        except Exception as e:
            QMessageBox.warning(self, "Compare", f"Could not open the comparison:\n{e}")
            return
        dlg.show()

    # ------------------------------------------------------------------ help
    def _help(self) -> None:
        QMessageBox.information(self, "How EasyUpscaler works", (
            "1. EasyUpscaler reads your video and finds scene cuts.\n"
            "2. It cuts the video into chunks (as long as memory allows), placing joins on "
            "scene cuts where it can.\n"
            "3. Each chunk is upscaled by RelayVSR in ComfyUI (the same ComfyUI EasyAI uses).\n"
            "4. EasyUpscaler checks every chunk (size, frame rate, frame count), joins them - "
            "cross-fading joins that are not on a cut - and puts the original, uncut audio "
            "back.\n\n"
            "Stopping or closing is safe: finished chunks are kept and work resumes from "
            "the next one."))

    def _about(self) -> None:
        QMessageBox.about(self, "About EasyUpscaler",
                          f"EasyUpscaler {VERSION_LABEL}\n\nLong-video upscaling with RelayVSR "
                          "(Comfy-Org/RelayVSR, Apache-2.0) through ComfyUI.\n"
                          "Interface based on EasyAI.")

    # ----------------------------------------------------------------- close
    def closeEvent(self, event) -> None:
        if self.queue.is_busy():
            r = QMessageBox.question(
                self, "Still working",
                "A video is being upscaled. Close anyway?\n\nFinished chunks are kept and "
                "you can resume next time.")
            if r != QMessageBox.Yes:
                event.ignore()
                return
        self.queue.stop_everything()
        if self.engine_worker and self.engine_worker.isRunning():
            self.engine_worker.cancel()
            self.engine_worker.wait(3000)
        if self.cfg.get("stop_engine_on_exit"):
            self.launcher.stop()
        self.cfg.set("window_geometry", bytes(self.saveGeometry()).hex())
        self.cfg.save()
        event.accept()
