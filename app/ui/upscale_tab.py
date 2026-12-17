"""The Upscale tab: EasyAI's three-column generate layout, for video upscaling.

Left: the videos to upscale. Middle: settings, with the action footer pinned at
the bottom. Right: live preview and finished results.
"""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QProgressBar,
    QPushButton, QSlider, QSpinBox, QSplitter, QToolButton, QVBoxLayout, QWidget,
)

from app.config import Config
from app.ui import theme
from app.ui.widgets import ChipGroup, ColumnScroll, PreviewPane, ResultGallery, Switch, open_folder
from app.vsr import media, planner
from app.vsr.job import JobSettings

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mts", ".m2ts", ".ts", ".wmv", ".flv"}

INPUT_SIZES = [("Original", 0), ("1080p", 1920), ("720p", 1280), ("540p", 960), ("480p", 854)]
CODEC_CHOICES = [("H.264 (CPU)", "h264"), ("H.265 (CPU)", "hevc"),
                 ("H.264 NVENC (GPU)", "h264_nvenc"), ("H.265 NVENC (GPU)", "hevc_nvenc")]


def _fmt_time(sec: float) -> str:
    sec = max(0.0, sec)
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class VideoList(QListWidget):
    """Videos waiting to be upscaled. Accepts drag-and-drop of many files."""

    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)
        self.setIconSize(QSize(64, 40))
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls()]
        paths = [p for p in paths if p and Path(p).suffix.lower() in VIDEO_EXT]
        if paths:
            self.files_dropped.emit(paths)
            e.acceptProposedAction()


def _section(title: str) -> QLabel:
    lab = QLabel(title.upper())
    lab.setObjectName("Heading")
    return lab


class UpscaleTab(QWidget):
    #: (sources, settings) - add these to the queue and start it
    queue_requested = Signal(list, object)
    #: (source, settings, start_slot, frames) - run a short test
    preview_requested = Signal(str, object, int, int)
    stop_requested = Signal()
    compare_requested = Signal(str)          # source path (uses last preview)
    models_requested = Signal()

    def __init__(self, cfg: Config, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.infos: dict[str, media.SourceInfo] = {}
        self.ready = None
        self._loading = True
        self._build()
        self._load_settings()
        self._loading = False
        self._update_estimate()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        split = QSplitter(Qt.Horizontal)
        outer.addWidget(split)

        # -- left: videos ----------------------------------------------------
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        lv.addWidget(_section("Videos"))
        self.videos = VideoList()
        self.videos.files_dropped.connect(self.add_files)
        self.videos.currentItemChanged.connect(lambda *_: self._on_select())
        lv.addWidget(self.videos, 1)
        self.drop_hint = QLabel("Drag videos here, or press Add.")
        self.drop_hint.setObjectName("Hint")
        self.drop_hint.setWordWrap(True)
        lv.addWidget(self.drop_hint)
        row = QHBoxLayout()
        add = QPushButton("Add…")
        add.clicked.connect(self._choose_files)
        rem = QPushButton("Remove")
        rem.clicked.connect(self._remove_selected)
        row.addWidget(add)
        row.addWidget(rem)
        lv.addLayout(row)
        self.info_label = QLabel("")
        self.info_label.setObjectName("Mono")
        self.info_label.setWordWrap(True)
        lv.addWidget(self.info_label)
        split.addWidget(left)

        # -- middle: settings + footer ----------------------------------------
        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(6, 0, 6, 0)
        scroll = ColumnScroll()
        inner = QWidget()
        f = QVBoxLayout(inner)
        f.setContentsMargins(0, 0, 8, 0)
        f.setSpacing(8)

        f.addWidget(_section("Upscale"))
        self.scale_chips = ChipGroup([("×2", 2), ("×4", 4)])
        self.scale_chips.changed.connect(lambda *_: self._changed())
        f.addWidget(self.scale_chips)
        self.models_btn = QPushButton("Download RelayVSR models…")
        self.models_btn.clicked.connect(self.models_requested.emit)
        self.models_btn.setVisible(False)
        f.addWidget(self.models_btn)

        f.addSpacing(6)
        f.addWidget(_section("Input size (shrink before upscaling)"))
        self.size_chips = ChipGroup(INPUT_SIZES)
        self.size_chips.changed.connect(lambda *_: self._changed())
        f.addWidget(self.size_chips)
        self.size_label = QLabel("")
        self.size_label.setObjectName("MonoAccent")
        f.addWidget(self.size_label)
        hint = QLabel("RelayVSR restores real detail best from genuinely low-resolution input. "
                      "Shrinking first also keeps the output size and memory use sane.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        f.addWidget(hint)

        f.addSpacing(6)
        f.addWidget(_section("Chunks (for any length of video)"))
        crow = QHBoxLayout()
        self.chunk_slider = QSlider(Qt.Horizontal)
        self.chunk_slider.setRange(5, 60)
        self.chunk_slider.valueChanged.connect(lambda *_: self._changed())
        self.chunk_value = QLabel("")
        self.chunk_value.setObjectName("Mono")
        self.chunk_value.setMinimumWidth(48)
        crow.addWidget(self.chunk_slider, 1)
        crow.addWidget(self.chunk_value)
        f.addLayout(crow)
        self.scene_switch = Switch("Split at scene cuts (invisible joins)")
        self.scene_switch.toggled.connect(lambda *_: self._changed())
        f.addWidget(self.scene_switch)
        self.estimate = QLabel("")
        self.estimate.setObjectName("Hint")
        self.estimate.setWordWrap(True)
        f.addWidget(self.estimate)

        f.addSpacing(6)
        f.addWidget(_section("Quality"))
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.addWidget(QLabel("Detail"), 0, 0)
        self.detail = QSlider(Qt.Horizontal)
        self.detail.setRange(0, 100)
        self.detail.valueChanged.connect(lambda v: self.detail_value.setText(f"{v / 100:.2f}"))
        self.detail.valueChanged.connect(lambda *_: self._changed())
        g.addWidget(self.detail, 0, 1)
        self.detail_value = QLabel("1.00")
        self.detail_value.setObjectName("Mono")
        g.addWidget(self.detail_value, 0, 2)
        g.addWidget(QLabel("Seed"), 1, 0)
        self.seed = QSpinBox()
        self.seed.setRange(0, 2 ** 31 - 1)
        self.seed.valueChanged.connect(lambda *_: self._changed())
        g.addWidget(self.seed, 1, 1)
        f.addLayout(g)

        f.addSpacing(6)
        f.addWidget(_section("Output file"))
        o = QGridLayout()
        o.setHorizontalSpacing(10)
        o.addWidget(QLabel("Codec"), 0, 0)
        self.codec = QComboBox()
        for label, val in CODEC_CHOICES:
            self.codec.addItem(label, val)
        self.codec.currentIndexChanged.connect(lambda *_: self._changed())
        o.addWidget(self.codec, 0, 1)
        o.addWidget(QLabel("Quality (CRF)"), 1, 0)
        self.crf = QSpinBox()
        self.crf.setRange(0, 40)
        self.crf.setToolTip("Lower is better quality and a bigger file. 16-20 is visually lossless.")
        self.crf.valueChanged.connect(lambda *_: self._changed())
        o.addWidget(self.crf, 1, 1)
        f.addLayout(o)
        self.audio_switch = Switch("Keep the original audio")
        self.audio_switch.toggled.connect(lambda *_: self._changed())
        f.addWidget(self.audio_switch)
        orow = QHBoxLayout()
        self.out_label = QLabel("")
        self.out_label.setObjectName("Hint")
        self.out_label.setWordWrap(True)
        orow.addWidget(self.out_label, 1)
        ob = QPushButton("Change…")
        ob.clicked.connect(self._choose_output)
        orow.addWidget(ob)
        f.addLayout(orow)

        # Advanced, folded away.
        self.adv_btn = QToolButton()
        self.adv_btn.setText("Advanced ▸")
        self.adv_btn.setCheckable(True)
        self.adv_btn.setStyleSheet(f"QToolButton{{border:none;color:{theme.MUTED};}}")
        self.adv_btn.toggled.connect(self._toggle_adv)
        f.addWidget(self.adv_btn)
        self.adv = QFrame()
        a = QGridLayout(self.adv)
        a.setContentsMargins(0, 0, 0, 0)
        a.addWidget(QLabel("Overlap frames"), 0, 0)
        self.overlap = QSpinBox()
        self.overlap.setRange(0, 64)
        self.overlap.setToolTip("Frames shared by neighbouring chunks when a join is not on a "
                                "scene cut. 16 = one RelayVSR keyframe window.")
        self.overlap.valueChanged.connect(lambda *_: self._changed())
        a.addWidget(self.overlap, 0, 1)
        a.addWidget(QLabel("Cross-fade frames"), 1, 0)
        self.crossfade = QSpinBox()
        self.crossfade.setRange(0, 32)
        self.crossfade.valueChanged.connect(lambda *_: self._changed())
        a.addWidget(self.crossfade, 1, 1)
        a.addWidget(QLabel("Chunk files"), 2, 0)
        self.intermediate = QComboBox()
        self.intermediate.addItem("H.264 near-lossless (smaller)", "h264")
        self.intermediate.addItem("ProRes (largest, no loss)", "prores")
        self.intermediate.currentIndexChanged.connect(lambda *_: self._changed())
        a.addWidget(self.intermediate, 2, 1)
        self.adv.setVisible(False)
        f.addWidget(self.adv)
        f.addStretch(1)
        scroll.setWidget(inner)
        mv.addWidget(scroll, 1)

        # footer
        foot = QFrame()
        foot.setObjectName("Panel")
        fv = QVBoxLayout(foot)
        fv.setContentsMargins(12, 10, 12, 10)
        self.go_btn = QPushButton("Add to queue && start")
        self.go_btn.setObjectName("Primary")
        self.go_btn.setMinimumHeight(42)
        self.go_btn.clicked.connect(self._go)
        fv.addWidget(self.go_btn)
        prow = QHBoxLayout()
        self.preview_btn = QPushButton("Test preview")
        self.preview_btn.setToolTip("Upscale a few seconds first and compare before/after.")
        self.preview_btn.clicked.connect(self._preview)
        prow.addWidget(self.preview_btn)
        prow.addWidget(QLabel("at"))
        self.preview_at = QDoubleSpinBox()
        self.preview_at.setRange(0, 1e6)
        self.preview_at.setDecimals(1)
        self.preview_at.setSuffix(" s")
        prow.addWidget(self.preview_at)
        prow.addWidget(QLabel("for"))
        self.preview_len = QSpinBox()
        self.preview_len.setRange(1, 10)
        self.preview_len.setSuffix(" s")
        prow.addWidget(self.preview_len)
        prow.addStretch(1)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        prow.addWidget(self.stop_btn)
        fv.addLayout(prow)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        fv.addWidget(self.bar)
        self.status = QLabel("Add a video to begin.")
        self.status.setObjectName("Hint")
        self.status.setWordWrap(True)
        fv.addWidget(self.status)
        mv.addWidget(foot)
        split.addWidget(mid)

        # -- right: preview + results -------------------------------------------
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(6, 0, 0, 0)
        rv.addWidget(_section("Preview"))
        self.preview = PreviewPane()
        self.preview.clear_preview("The picture being upscaled will appear here")
        rv.addWidget(self.preview, 3)
        self.compare_btn = QPushButton("Compare before / after")
        self.compare_btn.setEnabled(False)
        self.compare_btn.clicked.connect(self._compare)
        rv.addWidget(self.compare_btn)
        self.gallery = ResultGallery()
        self.gallery.title.setText("FINISHED VIDEOS")
        self.gallery.empty_hint.setText("Nothing yet — upscaled videos appear here.")
        self.gallery.set_folder(self.cfg.output_dir)
        self.gallery.selected.connect(self.preview.show_video)
        rv.addWidget(self.gallery, 2)
        split.addWidget(right)
        split.setSizes([250, 570, 380])
        split.setStretchFactor(1, 1)

    def _toggle_adv(self, on: bool) -> None:
        self.adv.setVisible(on)
        self.adv_btn.setText("Advanced ▾" if on else "Advanced ▸")

    # ------------------------------------------------------------- settings
    def _load_settings(self) -> None:
        c = self.cfg
        self.scale_chips.set_value(int(c.get("scale")))
        self.size_chips.set_value(int(c.get("input_long_side")))
        self.chunk_slider.setValue(int(c.get("chunk_seconds")))
        self.scene_switch.setChecked(bool(c.get("scene_cuts")))
        self.detail.setValue(int(round(float(c.get("detail")) * 100)))
        self.seed.setValue(int(c.get("seed")))
        self.codec.setCurrentIndex(max(0, self.codec.findData(c.get("out_codec"))))
        self.crf.setValue(int(c.get("out_crf")))
        self.audio_switch.setChecked(bool(c.get("keep_audio")))
        self.overlap.setValue(int(c.get("overlap_frames")))
        self.crossfade.setValue(int(c.get("crossfade_frames")))
        self.intermediate.setCurrentIndex(max(0, self.intermediate.findData(c.get("intermediate"))))
        self.preview_len.setValue(int(c.get("preview_seconds")))
        self.detail_value.setText(f"{self.detail.value() / 100:.2f}")
        self.chunk_value.setText(f"{self.chunk_slider.value()} s")
        self.out_label.setText(f"Saved to {self.cfg.output_dir}")

    def _save_settings(self) -> None:
        c = self.cfg
        c.set("scale", self.scale_chips.value() or 2)
        c.set("input_long_side", self.size_chips.value() or 0)
        c.set("chunk_seconds", self.chunk_slider.value())
        c.set("scene_cuts", self.scene_switch.isChecked())
        c.set("detail", self.detail.value() / 100)
        c.set("seed", self.seed.value())
        c.set("out_codec", self.codec.currentData())
        c.set("out_crf", self.crf.value())
        c.set("keep_audio", self.audio_switch.isChecked())
        c.set("overlap_frames", self.overlap.value())
        c.set("crossfade_frames", self.crossfade.value())
        c.set("intermediate", self.intermediate.currentData())
        c.set("preview_seconds", self.preview_len.value())

    def settings(self) -> JobSettings:
        self._save_settings()
        return JobSettings.from_config(self.cfg)

    def _changed(self) -> None:
        self.chunk_value.setText(f"{self.chunk_slider.value()} s")
        if self._loading:
            return
        self._save_settings()
        self._update_estimate()

    # ------------------------------------------------------------- videos
    def _choose_files(self) -> None:
        pats = " ".join(f"*{e}" for e in sorted(VIDEO_EXT))
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose videos", "", f"Videos ({pats})")
        if paths:
            self.add_files(paths)

    def add_files(self, paths: list[str]) -> None:
        bad = []
        for p in paths:
            p = str(Path(p))
            if p in self.infos:
                continue
            try:
                info = media.probe(p)
            except Exception as e:
                bad.append(f"{Path(p).name}: {e}")
                continue
            self.infos[p] = info
            item = QListWidgetItem(f"{Path(p).name}\n{info.width}×{info.height} · "
                                   f"{_fmt_time(info.duration)} · {float(info.fps):.3g} fps")
            item.setData(Qt.UserRole, p)
            item.setToolTip(p)
            self.videos.addItem(item)
            self._thumb(item, p)
        if self.videos.currentRow() < 0 and self.videos.count():
            self.videos.setCurrentRow(0)
        self.drop_hint.setVisible(self.videos.count() == 0)
        if self.videos.count():
            self.status.setText("Press Test preview to try a few seconds, or Add to queue to upscale.")
        if bad:
            QMessageBox.warning(self, "Could not open", "These files could not be read:\n\n"
                                + "\n".join(bad))
        self._update_estimate()

    def _thumb(self, item: QListWidgetItem, path: str) -> None:
        try:
            import av
            info = self.infos[path]
            with av.open(path) as c:
                for fr in c.decode(c.streams.video[0]):
                    w = 160
                    h = max(2, int(w * info.height / max(1, info.width)))
                    rgb = media.to_rgb(fr, info.rotation, w, h)
                    img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
                    item.setIcon(QPixmap.fromImage(img))
                    break
        except Exception:
            pass

    def _remove_selected(self) -> None:
        for it in self.videos.selectedItems():
            self.infos.pop(it.data(Qt.UserRole), None)
            self.videos.takeItem(self.videos.row(it))
        self.drop_hint.setVisible(self.videos.count() == 0)
        self._update_estimate()

    def current_source(self) -> str | None:
        it = self.videos.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _on_select(self) -> None:
        src = self.current_source()
        if not src:
            self.info_label.setText("")
            return
        i = self.infos[src]
        notes = []
        if i.vfr:
            notes.append(f"variable frame rate → {float(i.fps):.3f} fps constant")
        if i.rotation:
            notes.append(f"rotated {i.rotation}°")
        if i.high_bit_depth:
            notes.append("10-bit/HDR → 8-bit output")
        if not i.has_audio:
            notes.append("no audio")
        self.info_label.setText(
            f"{i.width}×{i.height}  {float(i.fps):.3f} fps\n"
            f"{_fmt_time(i.duration)}  ≈{i.frames_estimate} frames"
            + ("\n" + "\n".join(notes) if notes else ""))
        self.preview_at.setMaximum(max(0.0, i.duration - 1))
        self._update_estimate()

    # ------------------------------------------------------------ estimate
    def set_ready(self, ready) -> None:
        self.ready = ready
        missing = [s for s in (2, 4) if not ready or not ready.has(s)]
        for s in (2, 4):
            ok = bool(ready and ready.has(s))
            self.scale_chips.set_enabled_value(s, ok, "" if ok else f"x{s} models not installed")
        if ready and ready.pairs and not ready.has(self.scale_chips.value() or 2):
            self.scale_chips.set_value(sorted(ready.pairs)[0])
        self.models_btn.setVisible(bool(ready and ready.alive and missing))
        self._update_estimate()

    def _update_estimate(self) -> None:
        src = self.current_source()
        scale = self.scale_chips.value() or 2
        if not src:
            self.size_label.setText("")
            self.estimate.setText("Long videos are cut into chunks, upscaled one by one, then "
                                  "joined by EasyUpscaler with the original audio put back.")
            return
        i = self.infos[src]
        in_w, in_h = media.scaled_size(i.width, i.height, self.size_chips.value() or 0)
        out_w, out_h = in_w * scale, in_h * scale
        self.size_label.setText(f"{in_w}×{in_h}  →  {out_w}×{out_h}")
        fps = float(i.fps)
        frames = max(1, i.frames_estimate)
        target = int(self.chunk_slider.value() * fps)
        per = planner.frame_bytes(out_w, out_h, in_w, in_h)
        cal = (self.cfg.get("memory_calibration") or {}).get(f"x{scale}")
        if cal:
            per = max(per * 0.5, cal * out_w * out_h * 1.2)
        ram = self.ready.ram_free if self.ready and self.ready.ram_free else 0
        cap = planner.memory_cap(ram, per) if ram else None
        core = min(target, (cap - self.overlap.value()) if cap else target)
        core = max(1, core)
        n = max(1, math.ceil(frames / core))
        txt = (f"≈ {n} chunk{'s' if n != 1 else ''}, {n - 1} join{'s' if n != 2 else ''}"
               f" (fewer when joins land on scene cuts).")
        if cap:
            cap_s = cap / fps
            txt += f"\nMemory allows ≈ {cap_s:.0f} s per chunk at {out_w}×{out_h}."
            if cap < target:
                txt += " Chunks will be shorter than you asked; shrink the input or use ×2 for longer ones."
                self.estimate.setStyleSheet(f"color:{theme.WARN};")
            else:
                self.estimate.setStyleSheet("")
        self.estimate.setText(txt)

    # ------------------------------------------------------------- actions
    def _choose_output(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Save upscaled videos in", str(self.cfg.output_dir))
        if d:
            self.cfg.set_folder("output_dir", d)
            self.cfg.save()
            self.out_label.setText(f"Saved to {self.cfg.output_dir}")
            self.gallery.set_folder(self.cfg.output_dir)

    def _go(self) -> None:
        sel = [it.data(Qt.UserRole) for it in self.videos.selectedItems()]
        if len(sel) <= 1:
            sel = [self.videos.item(r).data(Qt.UserRole) for r in range(self.videos.count())]
        if not sel:
            self._choose_files()
            return
        self.queue_requested.emit(sel, self.settings())

    def _preview(self) -> None:
        src = self.current_source()
        if not src:
            self._choose_files()
            return
        i = self.infos[src]
        fps = float(i.fps)
        start = int(self.preview_at.value() * fps)
        n = int(self.preview_len.value() * fps)
        start = max(0, min(start, max(0, i.frames_estimate - n - 1)))
        self.preview_requested.emit(src, self.settings(), start, max(2, n))

    def _compare(self) -> None:
        src = self.current_source()
        if src:
            self.compare_requested.emit(src)

    # ------------------------------------------------------------- feedback
    def set_running(self, running: bool) -> None:
        self.stop_btn.setEnabled(running)

    def set_progress(self, frac: float, text: str) -> None:
        self.bar.setValue(int(frac * 1000))
        self.status.setText(text)

    def flash_status(self, text: str) -> None:
        self.status.setText(text)

    def add_result(self, path: str) -> None:
        self.gallery.add(path)
        self.preview.show_video(path)
