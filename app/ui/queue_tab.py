"""The Queue tab: every video lined up, with chunk progress, ETA and results."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from app.ui import theme
from app.ui.widgets import open_folder, open_in_explorer
from app.workers import QueueItem, QueueManager, State

_ICON = {State.WAITING: "⏳", State.RUNNING: "▶", State.DONE: "✅",
         State.FAILED: "⚠", State.STOPPED: "⏸"}


class QueueTab(QWidget):
    compare_requested = Signal(object)        # QueueItem
    rejoin_requested = Signal(object)         # QueueItem

    def __init__(self, queue: QueueManager, parent=None):
        super().__init__(parent)
        self.queue = queue
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)

        head = QHBoxLayout()
        t = QLabel("QUEUE")
        t.setObjectName("Heading")
        head.addWidget(t)
        head.addStretch(1)
        self.start_btn = QPushButton("Start / resume")
        self.start_btn.setObjectName("Primary")
        self.start_btn.clicked.connect(self.queue.start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.clicked.connect(self.queue.stop_current)
        head.addWidget(self.start_btn)
        head.addWidget(self.stop_btn)
        lay.addLayout(head)

        split = QSplitter(Qt.Vertical)
        self.list = QListWidget()
        self.list.setSpacing(2)
        self.list.currentItemChanged.connect(lambda *_: self._update_buttons())
        self.list.itemDoubleClicked.connect(lambda *_: self._open())
        split.addWidget(self.list)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setObjectName("Mono")
        self.log.setPlaceholderText("Messages from the upscaler appear here.")
        split.addWidget(self.log)
        split.setSizes([500, 160])
        lay.addWidget(split, 1)

        row = QHBoxLayout()
        self.up_btn = QPushButton("▲")
        self.down_btn = QPushButton("▼")
        self.retry_btn = QPushButton("Retry / resume")
        self.remove_btn = QPushButton("Remove")
        self.open_btn = QPushButton("Open video")
        self.show_btn = QPushButton("Show in folder")
        self.compare_btn = QPushButton("Compare / check joins")
        self.rejoin_btn = QPushButton("Re-join")
        self.rejoin_btn.setToolTip("Rebuild the final file from the upscaled chunks with the "
                                   "current output settings (codec, quality, cross-fade). "
                                   "No upscaling is repeated.")
        self.work_btn = QPushButton("Work folder")
        self.clean_btn = QPushButton("Delete work files")
        for b in (self.up_btn, self.down_btn, self.retry_btn, self.remove_btn, self.open_btn,
                  self.show_btn, self.compare_btn, self.rejoin_btn, self.work_btn, self.clean_btn):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        self.up_btn.clicked.connect(lambda: self._sel() and self.queue.move(self._sel(), -1))
        self.down_btn.clicked.connect(lambda: self._sel() and self.queue.move(self._sel(), 1))
        self.retry_btn.clicked.connect(self._retry)
        self.remove_btn.clicked.connect(lambda: self._sel() and self.queue.remove(self._sel()))
        self.open_btn.clicked.connect(self._open)
        self.show_btn.clicked.connect(lambda: self._sel() and open_in_explorer(self._sel().final))
        self.compare_btn.clicked.connect(lambda: self._sel() and self.compare_requested.emit(self._sel()))
        self.rejoin_btn.clicked.connect(lambda: self._sel() and self.rejoin_requested.emit(self._sel()))
        self.work_btn.clicked.connect(lambda: self._sel() and open_folder(self._sel().job_folder))
        self.clean_btn.clicked.connect(self._clean)

        queue.changed.connect(self.refresh)
        queue.item_changed.connect(self._update_item)
        queue.log.connect(self.append_log)
        self.refresh()

    # ------------------------------------------------------------------
    def append_log(self, text: str) -> None:
        self.log.appendPlainText(text)

    def _sel(self) -> QueueItem | None:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _label(self, q: QueueItem) -> str:
        line2 = q.text or q.state.value
        if q.chunks_total and q.state in (State.RUNNING, State.STOPPED, State.WAITING):
            line2 = f"{q.chunks_done}/{q.chunks_total} chunks · " + line2
        s = q.settings
        size = f"input {s.input_long_side}px" if s.input_long_side else "original size"
        return f"{_ICON[q.state]}  {q.name}   ×{s.scale} · {size}\n      {line2}"

    def refresh(self) -> None:
        cur = self._sel()
        self.list.clear()
        for q in self.queue.items:
            it = QListWidgetItem(self._label(q))
            it.setData(Qt.UserRole, q)
            self._color(it, q)
            self.list.addItem(it)
            if q is cur:
                self.list.setCurrentItem(it)
        self._update_buttons()

    def _color(self, it: QListWidgetItem, q: QueueItem) -> None:
        col = {State.FAILED: theme.BAD, State.DONE: theme.OK, State.RUNNING: theme.ACCENT_2}.get(q.state)
        if col:
            from PySide6.QtGui import QColor
            it.setForeground(QColor(col))

    def _update_item(self, q: QueueItem) -> None:
        for r in range(self.list.count()):
            it = self.list.item(r)
            if it.data(Qt.UserRole) is q:
                it.setText(self._label(q))
                self._color(it, q)
                break
        else:
            self.refresh()
        self._update_buttons()

    def _update_buttons(self) -> None:
        q = self._sel()
        busy = self.queue.is_busy()
        self.stop_btn.setEnabled(busy)
        has = q is not None
        done = has and q.state == State.DONE and bool(q.final)
        work = has and bool(q.job_folder) and Path(q.job_folder).is_dir()
        self.up_btn.setEnabled(has)
        self.down_btn.setEnabled(has)
        self.retry_btn.setEnabled(has and q.state in (State.FAILED, State.STOPPED, State.DONE))
        self.remove_btn.setEnabled(has and q is not self.queue.running)
        self.open_btn.setEnabled(done)
        self.show_btn.setEnabled(done)
        self.compare_btn.setEnabled(done)
        self.rejoin_btn.setEnabled(done and work and (Path(q.job_folder) / "out").is_dir()
                                   and not busy)
        self.work_btn.setEnabled(work)
        self.clean_btn.setEnabled(work and q is not self.queue.running)

    def _retry(self) -> None:
        q = self._sel()
        if q:
            self.queue.retry(q)
            self.queue.start()

    def _open(self) -> None:
        q = self._sel()
        if q and q.final and Path(q.final).is_file():
            os.startfile(q.final)

    def _clean(self) -> None:
        q = self._sel()
        if not q or not q.job_folder:
            return
        if QMessageBox.question(
                self, "Delete work files",
                "Delete the chunk files for this video?\n\nThe finished video is kept, but "
                "Re-join and resume will no longer be possible.") != QMessageBox.Yes:
            return
        import shutil
        for sub in ("in", "out"):
            shutil.rmtree(Path(q.job_folder) / sub, ignore_errors=True)
        (Path(q.job_folder) / "joined.mp4").unlink(missing_ok=True)
        self.append_log(f"Deleted work files for {q.name}")
        self._update_buttons()
