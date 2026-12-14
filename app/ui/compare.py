"""Before/after comparison with a wipe slider, a frame scrubber and seam jumps.

"Before" is the input RelayVSR saw (after any pre-downscale) enlarged with plain
bicubic scaling, so the comparison shows exactly what the model added.
"""
from __future__ import annotations

import os
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSlider,
    QVBoxLayout, QWidget,
)

from app.ui import theme
from app.vsr import media


class _Seeker:
    """Random access to frames of one file by time (seconds)."""

    def __init__(self, path: str):
        self.c = av.open(path)
        self.vs = self.c.streams.video[0]
        self.start = float(self.vs.start_time * self.vs.time_base) if self.vs.start_time else 0.0

    def frame_at(self, t: float, fps: float):
        t += self.start
        target = int(t / self.vs.time_base)
        self.c.seek(max(0, target), stream=self.vs, backward=True, any_frame=False)
        best = None
        for fr in self.c.decode(self.vs):
            ft = float(fr.pts * fr.time_base) if fr.pts is not None else t
            best = fr
            if ft >= t - 0.5 / fps:
                break
        return best

    def close(self):
        try:
            self.c.close()
        except Exception:
            pass


def _qimage(rgb: np.ndarray) -> QImage:
    h, w, _ = rgb.shape
    return QImage(np.ascontiguousarray(rgb).data, w, h, 3 * w, QImage.Format_RGB888).copy()


class WipeView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.before: QImage | None = None
        self.after: QImage | None = None
        self.split = 0.5
        self.zoom = 0.0              # 0 = fit
        self.center = QPointF(0.5, 0.5)
        self._pan_from = None
        self.setMinimumSize(640, 360)
        self.setMouseTracking(True)

    def set_images(self, before: QImage, after: QImage):
        self.before, self.after = before, after
        self.update()

    def _target(self) -> QRectF:
        if not self.after:
            return QRectF()
        iw, ih = self.after.width(), self.after.height()
        fit = min(self.width() / iw, self.height() / ih)
        z = fit if self.zoom <= 0 else self.zoom
        w, h = iw * z, ih * z
        cx = self.width() / 2 - (self.center.x() - 0.5) * w
        cy = self.height() / 2 - (self.center.y() - 0.5) * h
        if self.zoom <= 0:
            cx, cy = self.width() / 2, self.height() / 2
        return QRectF(cx - w / 2, cy - h / 2, w, h)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.BG_INPUT))
        if not (self.before and self.after):
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect(), Qt.AlignCenter, "Loading…")
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform, self.zoom <= 1.0)
        r = self._target()
        x = self.width() * self.split
        p.save()
        p.setClipRect(QRectF(0, 0, x, self.height()))
        p.drawImage(r, self.before)
        p.restore()
        p.save()
        p.setClipRect(QRectF(x, 0, self.width() - x, self.height()))
        p.drawImage(r, self.after)
        p.restore()
        p.setPen(QPen(QColor(theme.ACCENT), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        p.setPen(QColor(theme.TEXT))
        p.drawText(12, 22, "Before (bicubic)")
        p.drawText(int(x) + 12, 22, "RelayVSR")

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._move_split(e.position().x())
        else:
            self._pan_from = (e.position(), QPointF(self.center))

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self._move_split(e.position().x())
        elif self._pan_from and self.zoom > 0:
            start, c0 = self._pan_from
            r = self._target()
            d = e.position() - start
            self.center = QPointF(c0.x() - d.x() / max(1, r.width()),
                                  c0.y() - d.y() / max(1, r.height()))
            self.update()

    def mouseReleaseEvent(self, e):
        self._pan_from = None

    def wheelEvent(self, e):
        if not self.after:
            return
        r = self._target()
        cur = r.width() / self.after.width()
        step = 1.25 if e.angleDelta().y() > 0 else 0.8
        nz = cur * step
        fit = min(self.width() / self.after.width(), self.height() / self.after.height())
        if nz <= fit:
            self.zoom = 0.0
            self.center = QPointF(0.5, 0.5)
        else:
            # zoom about the mouse position
            pos = e.position()
            fx = (pos.x() - r.left()) / r.width()
            fy = (pos.y() - r.top()) / r.height()
            if self.zoom <= 0:
                self.center = QPointF(0.5, 0.5)
            self.zoom = min(nz, 8.0)
            self.center = QPointF(self.center.x() + (fx - self.center.x()) * (1 - 1 / step),
                                  self.center.y() + (fy - self.center.y()) * (1 - 1 / step))
        self.update()

    def _move_split(self, x: float):
        self.split = min(1.0, max(0.0, x / max(1, self.width())))
        self.update()


class CompareDialog(QDialog):
    def __init__(self, source: str, info: media.SourceInfo, result: str, start_slot: int,
                 in_size: tuple[int, int], seams: list[tuple[float, str]] | None = None,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Compare — {Path(result).name}")
        self.resize(1200, 800)
        self.info, self.result, self.start_slot = info, result, start_slot
        self.in_w, self.in_h = in_size
        self.fps = float(info.fps)
        self.src = _Seeker(source)
        self.res = _Seeker(result)
        chk = media.inspect(result, count=False)
        self.out_w, self.out_h = chk.width, chk.height
        frames = chk.frames
        if not frames:
            dur = (self.res.c.duration or 0) / 1e6
            frames = max(1, int(dur * self.fps))

        lay = QVBoxLayout(self)
        body = QHBoxLayout()
        self.view = WipeView()
        body.addWidget(self.view, 1)
        if seams:
            side = QVBoxLayout()
            t = QLabel("JOINS")
            t.setObjectName("Heading")
            side.addWidget(t)
            self.seam_list = QListWidget()
            self.seam_list.setMaximumWidth(220)
            for sec, kind in seams:
                it = QListWidgetItem(f"{_ts(sec)}  {'scene cut' if kind == 'cut' else 'cross-fade'}")
                it.setData(Qt.UserRole, sec)
                self.seam_list.addItem(it)
            self.seam_list.itemClicked.connect(
                lambda it: self.slider.setValue(int(it.data(Qt.UserRole) * self.fps)))
            side.addWidget(self.seam_list, 1)
            hint = QLabel("Click a join to check it. Step frames with ← →.")
            hint.setObjectName("Hint")
            hint.setWordWrap(True)
            side.addWidget(hint)
            body.addLayout(side)
        lay.addLayout(body, 1)

        row = QHBoxLayout()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, max(0, frames - 1))
        self.slider.valueChanged.connect(self._show)
        self.pos = QLabel("")
        self.pos.setObjectName("Mono")
        row.addWidget(self.slider, 1)
        row.addWidget(self.pos)
        play = QPushButton("Play result")
        play.clicked.connect(lambda: os.startfile(result))
        row.addWidget(play)
        lay.addLayout(row)
        hint = QLabel("Drag on the picture to move the divider. Scroll to zoom, right-drag to pan.")
        hint.setObjectName("Hint")
        lay.addWidget(hint)
        self._show(0)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Right:
            self.slider.setValue(self.slider.value() + 1)
        elif e.key() == Qt.Key_Left:
            self.slider.setValue(self.slider.value() - 1)
        else:
            super().keyPressEvent(e)

    def _show(self, k: int):
        t_res = k / self.fps
        t_src = (self.start_slot + k) / self.fps
        rf = self.res.frame_at(t_res, self.fps)
        sf = self.src.frame_at(t_src, self.fps)
        if rf is None or sf is None:
            return
        after = rf.to_ndarray(format="rgb24")
        small = media.to_rgb(sf, self.info.rotation, self.in_w, self.in_h)
        big = av.VideoFrame.from_ndarray(small, format="rgb24").reformat(
            width=after.shape[1], height=after.shape[0], format="rgb24",
            interpolation="BICUBIC").to_ndarray()
        self.view.set_images(_qimage(big), _qimage(after))
        self.pos.setText(f"{_ts(t_res)}  frame {k}")

    def closeEvent(self, e):
        self.src.close()
        self.res.close()
        super().closeEvent(e)


def _ts(sec: float) -> str:
    m, s = divmod(sec, 60)
    return f"{int(m)}:{s:05.2f}"
