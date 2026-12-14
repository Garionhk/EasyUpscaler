"""Background threads and the job queue.

Same split as EasyAI's app/jobs.py + app/queue.py: Qt threads here, all the
real work in Qt-free modules (app.vsr.*) so it can be tested without a window.
"""
from __future__ import annotations

import json
import os
import traceback
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from app.comfy.client import ComfyClient
from app.comfy.launcher import ComfyLauncher
from app.config import Config, ROOT
from app import easyai_link
from app.vsr import models, readiness
from app.vsr.job import Context, Hooks, Job, JobFailed, JobSettings, Runner, Stopped


# --------------------------------------------------------------------------
class EngineWorker(QThread):
    """Gets ComfyUI running without blocking the UI (from EasyAI)."""

    status = Signal(str)
    done = Signal(bool, str)

    def __init__(self, launcher: ComfyLauncher, auto_launch: bool, parent=None):
        super().__init__(parent)
        self.launcher = launcher
        self.auto_launch = auto_launch
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            result = self.launcher.ensure_running(
                auto_launch=self.auto_launch, on_status=self.status.emit,
                should_stop=lambda: self._cancelled)
            self.done.emit(result.ok, result.message)
        except Exception as e:
            traceback.print_exc()
            self.done.emit(False, f"Could not start the AI engine:\n{e}")


class ReadinessWorker(QThread):
    """Checks version, nodes and models without freezing the window."""

    done = Signal(object)            # readiness.Readiness

    def __init__(self, server: str, comfyui_dir: str, parent=None):
        super().__init__(parent)
        self.server, self.comfyui_dir = server, comfyui_dir

    def run(self) -> None:
        try:
            r = readiness.check(ComfyClient(self.server), self.comfyui_dir)
        except Exception as e:
            r = readiness.Readiness(error=str(e))
        self.done.emit(r)


class DownloadWorker(QThread):
    progress = Signal(int, str)       # percent, text
    done = Signal(bool, str)

    def __init__(self, files: list[models.ModelFile], models_dir: Path, parent=None):
        super().__init__(parent)
        self.files, self.models_dir = files, Path(models_dir)
        self._stop = False

    def cancel(self) -> None:
        self._stop = True

    def run(self) -> None:
        total = sum(f.size for f in self.files) or 1
        before = 0
        try:
            for f in self.files:
                def prog(done, size, f=f, before=before):
                    pct = int(100 * (before + done) / total)
                    self.progress.emit(min(pct, 100),
                                       f"{f.name}  {models.human(done)} / {models.human(size)}")
                models.download(f, self.models_dir, prog, lambda: self._stop)
                before += f.size
            self.done.emit(True, "Models downloaded.")
        except models.Stopped:
            self.done.emit(False, "Download paused. Start it again to continue where it stopped.")
        except Exception as e:
            self.done.emit(False, f"Download failed: {e}")


# --------------------------------------------------------------------------
class State(str, Enum):
    WAITING = "waiting"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass
class QueueItem:
    source: str
    settings: JobSettings
    kind: str = "full"                     # full | preview | rejoin
    rng: tuple[int, int] | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    state: State = State.WAITING
    progress: float = 0.0
    text: str = ""
    final: str = ""
    job_folder: str = ""
    error: str = ""
    chunks_done: int = 0
    chunks_total: int = 0

    @property
    def name(self) -> str:
        tag = {"preview": "  (test preview)", "rejoin": "  (re-join)"}.get(self.kind, "")
        return Path(self.source).name + tag

    def to_dict(self) -> dict:
        d = asdict(self)
        d["settings"] = asdict(self.settings)
        d["state"] = self.state.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "QueueItem":
        d = dict(d)
        d["settings"] = JobSettings(**d["settings"])
        d["state"] = State(d.get("state", "waiting"))
        d["rng"] = tuple(d["rng"]) if d.get("rng") else None
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class JobWorker(QThread):
    progress = Signal(float, str)
    preview = Signal(bytes)
    log = Signal(str)
    chunk = Signal(int, int)               # done, total
    finished_ok = Signal(str)
    failed = Signal(str)
    stopped = Signal()

    def __init__(self, item: QueueItem, cfg: Config, launcher: ComfyLauncher,
                 ready: readiness.Readiness, parent=None):
        super().__init__(parent)
        self.item, self.cfg, self.launcher, self.ready = item, cfg, launcher, ready
        self._stop = False
        self.job: Job | None = None

    def cancel(self) -> None:
        self._stop = True

    def _ensure_engine(self) -> bool:
        try:
            return self.launcher.ensure_running(auto_launch=True,
                                                should_stop=lambda: self._stop).ok
        except Exception:
            return False

    def run(self) -> None:
        item = self.item
        try:
            client = ComfyClient(self.cfg.server)
            s = item.settings
            pair = self.ready.pairs.get(s.scale)
            if pair is None and item.kind != "rejoin":
                raise JobFailed(f"The x{s.scale} RelayVSR models are not installed.")
            comfy_root = None
            if self.cfg.server.split(":")[0] in ("127.0.0.1", "localhost") and self.cfg.get("comfyui_dir"):
                root = easyai_link.comfyui_root(self.cfg.get("comfyui_dir"))
                if (root / "input").is_dir():
                    comfy_root = root
            work = self.cfg.work_dir / ("preview" if item.kind == "preview" else "")
            if item.kind == "rejoin" and item.job_folder:
                self.job = Job.load(Path(item.job_folder))
                for k in ("out_codec", "out_crf", "crossfade_frames", "keep_audio"):
                    setattr(self.job.settings, k, getattr(s, k))
            else:
                self.job = Job.open(Path(item.source), s, work, item.rng)
            item.job_folder = str(self.job.folder)

            calib = dict(self.cfg.get("memory_calibration") or {})

            def on_cal(k, v):
                calib[k] = v
                self.cfg.set("memory_calibration", dict(calib))

            ctx = Context(client=client, pair=pair, output_dir=self.cfg.output_dir,
                          comfy_root=comfy_root,
                          clean_comfy_output=bool(self.cfg.get("clean_comfy_output")),
                          ram_free=self.ready.ram_free, calibration=calib,
                          on_calibrated=on_cal,
                          delete_work=bool(self.cfg.get("delete_work_after_success")))
            hooks = Hooks(
                progress=lambda f, t: self.progress.emit(f, t),
                preview=self.preview.emit,
                log=self.log.emit,
                should_stop=lambda: self._stop,
                ensure_engine=self._ensure_engine,
                chunk_done=lambda j: self.chunk.emit(j.done_chunks(), len(j.chunks)),
            )
            runner = Runner(self.job, ctx, hooks)
            if item.kind == "rejoin":
                final = runner.finish()
            else:
                runner.analyse()
                self.chunk.emit(self.job.done_chunks(), len(self.job.chunks))
                final = runner.run()
            self.finished_ok.emit(str(final))
        except Stopped:
            self.stopped.emit()
        except Exception as e:
            traceback.print_exc()
            self.failed.emit(str(e) or e.__class__.__name__)


class QueueManager(QObject):
    """Runs queued videos one after another; remembers them across restarts."""

    changed = Signal()
    item_changed = Signal(object)
    preview = Signal(bytes)
    log = Signal(str)
    finished = Signal(object)              # QueueItem
    emptied = Signal()

    PATH = ROOT / "queue.json"

    def __init__(self, cfg: Config, launcher: ComfyLauncher, parent=None):
        super().__init__(parent)
        self.cfg, self.launcher = cfg, launcher
        self.items: list[QueueItem] = []
        self.running: QueueItem | None = None
        self.worker: JobWorker | None = None
        self.ready: readiness.Readiness = readiness.Readiness()
        self.paused = False

    # -- persistence ---------------------------------------------------------
    def save(self) -> None:
        keep = [i.to_dict() for i in self.items if i.kind != "preview"]
        tmp = self.PATH.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(keep, indent=1), encoding="utf-8")
            os.replace(tmp, self.PATH)
        except OSError as e:
            print(f"[queue] could not save: {e}")

    def restore(self) -> int:
        """Load the saved queue. Returns how many items are unfinished."""
        try:
            data = json.loads(self.PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return 0
        for d in data:
            try:
                it = QueueItem.from_dict(d)
            except Exception:
                continue
            if it.state == State.RUNNING:
                it.state = State.STOPPED
            self.items.append(it)
        self.changed.emit()
        return len(self.unfinished())

    # -- queue ops -------------------------------------------------------------
    def unfinished(self) -> list[QueueItem]:
        return [i for i in self.items if i.state in (State.WAITING, State.RUNNING, State.STOPPED)]

    def add(self, item: QueueItem, front: bool = False) -> None:
        if front:
            pos = 0
            if self.running in self.items:
                pos = self.items.index(self.running) + 1
            self.items.insert(pos, item)
        else:
            self.items.append(item)
        self.save()
        self.changed.emit()

    def remove(self, item: QueueItem) -> None:
        if item is self.running:
            return
        self.items.remove(item)
        self.save()
        self.changed.emit()

    def move(self, item: QueueItem, delta: int) -> None:
        i = self.items.index(item)
        j = max(0, min(len(self.items) - 1, i + delta))
        self.items.insert(j, self.items.pop(i))
        self.save()
        self.changed.emit()

    def retry(self, item: QueueItem) -> None:
        if item.state in (State.FAILED, State.STOPPED, State.DONE):
            item.state = State.WAITING
            item.error = ""
            self.save()
            self.item_changed.emit(item)

    def set_ready(self, ready: readiness.Readiness) -> None:
        self.ready = ready

    def start(self) -> None:
        self.paused = False
        for it in self.items:
            if it.state == State.STOPPED:
                it.state = State.WAITING
        self._next()

    def stop_current(self) -> None:
        """Stop the running job; finished chunks are kept for resume."""
        self.paused = True
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            try:
                ComfyClient(self.cfg.server).interrupt()
            except Exception:
                pass

    def stop_everything(self) -> None:
        self.stop_current()
        if self.worker:
            self.worker.wait(15000)
        self.save()

    def is_busy(self) -> bool:
        return self.running is not None

    def _next(self) -> None:
        if self.running or self.paused:
            return
        nxt = next((i for i in self.items if i.state == State.WAITING), None)
        if nxt is None:
            self.emptied.emit()
            return
        self.running = nxt
        nxt.state, nxt.text, nxt.error = State.RUNNING, "Starting…", ""
        self.item_changed.emit(nxt)
        w = JobWorker(nxt, self.cfg, self.launcher, self.ready, self)
        self.worker = w
        w.progress.connect(lambda f, t, it=nxt: self._on_progress(it, f, t))
        w.preview.connect(self.preview.emit)
        w.log.connect(self.log.emit)
        w.chunk.connect(lambda d, n, it=nxt: self._on_chunk(it, d, n))
        w.finished_ok.connect(lambda path, it=nxt: self._done(it, State.DONE, final=path))
        w.failed.connect(lambda msg, it=nxt: self._done(it, State.FAILED, error=msg))
        w.stopped.connect(lambda it=nxt: self._done(it, State.STOPPED))
        w.start()

    def _on_progress(self, it: QueueItem, f: float, text: str) -> None:
        it.progress, it.text = f, text
        self.item_changed.emit(it)

    def _on_chunk(self, it: QueueItem, done: int, total: int) -> None:
        it.chunks_done, it.chunks_total = done, total
        self.item_changed.emit(it)
        self.save()

    def _done(self, it: QueueItem, state: State, final: str = "", error: str = "") -> None:
        it.state = state
        if final:
            it.final = final
            it.progress = 1.0
            it.text = "Done"
        if error:
            it.error = error
            it.text = "Failed: " + error.splitlines()[0][:160]
            self.log.emit(f"{it.name}: {error}")
        if state == State.STOPPED:
            it.text = "Stopped — press Start to resume from the next chunk"
        self.running = None
        self.worker = None
        self.cfg.save()            # memory calibration may have changed
        self.save()
        self.item_changed.emit(it)
        self.finished.emit(it)
        self._next()
