"""Reusable widgets, taken from EasyAI so EasyUpscaler looks and behaves the same.

* :class:`DropZone`      - click-or-drag file input.
* :class:`PreviewPane`   - live preview during a run, a frame of the result after.
* :class:`ResultGallery` - finished videos, newest first.
* :class:`Switch`, :class:`ColumnScroll`, :class:`ChipGroup`.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from app.i18n import t
from app.ui import theme
_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
_VIDEO_EXT = {".mp4", ".webm", ".mkv", ".mov", ".avi"}
_AUDIO_EXT = {".flac", ".mp3", ".wav", ".ogg", ".m4a"}


def open_in_explorer(path: str | Path) -> None:
    """Open the file manager with this file selected.

    Explorer wants the switch and the path as a single argument -
    ``/select,C:\\pictures\\a.png``. Passing them as two arguments makes it
    ignore both and open Documents instead. If the file has gone, fall back to
    showing the folder rather than opening the wrong window.
    """
    path = Path(path)
    if not path.exists():
        open_folder(path.parent)
        return
    try:
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{path}"')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path.parent)])
    except OSError:
        open_folder(path.parent)


def open_folder(path: str | Path) -> None:
    """Open a folder itself, rather than selecting something inside it."""
    path = Path(path)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    try:
        if sys.platform == "win32":
            subprocess.Popen(f'explorer "{path}"')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError:
        pass


def _square(pixmap: QPixmap, side: int) -> QPixmap:
    """Centre a picture on a transparent square of the given size."""
    scaled = pixmap.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    canvas = QPixmap(side, side)
    canvas.fill(Qt.transparent)
    painter = QPainter(canvas)
    painter.drawPixmap((side - scaled.width()) // 2,
                       (side - scaled.height()) // 2, scaled)
    painter.end()
    return canvas


class ColumnScroll(QScrollArea):
    """Scrolls up and down only, and is never narrower than what it holds.

    A plain scroll area reports almost no minimum width, so a splitter squeezes
    it and the right-hand edge of its contents - buttons, borders - is cut off
    with no way to scroll to it. Reporting the contents' own minimum width
    keeps the column as wide as it was before it scrolled.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        inner = self.widget()
        if inner is None:
            return hint
        width = (inner.minimumSizeHint().width()
                 + self.verticalScrollBar().sizeHint().width()
                 + 2 * self.frameWidth())
        return QSize(max(width, hint.width()), hint.height())


class Switch(QCheckBox):
    """A tick box drawn as a sliding switch.

    Still a QCheckBox underneath - isChecked, setChecked and toggled all behave
    normally - so nothing that uses one has to know it looks different.
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(
            f"QCheckBox{{color:{theme.MUTED};font-size:13px;spacing:10px;}}"
            f"QCheckBox:hover{{color:{theme.TEXT};}}"
            f"QCheckBox::indicator{{width:34px;height:19px;border-radius:10px;"
            f"border:1px solid {theme.LINE_2};background:{theme.SURFACE_2};}}"
            f"QCheckBox::indicator:checked{{background:{theme.ACCENT};"
            f"border-color:{theme.ACCENT};}}")


class DropZone(QFrame):
    """A click-or-drop target for one input file."""

    changed = Signal(str)   # empty string when cleared

    def __init__(self, label: str, kinds: set[str], compact: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self.setAcceptDrops(True)
        self._label = label
        self._kinds = kinds
        self._path: str = ""
        self._compact = compact

        # Compact zones let a workflow that wants ten reference pictures still
        # show several at once without pushing the Create button off screen.
        # Two lines of text plus padding; the earlier heights cropped the
        # "click to choose" caption once the theme grew its type.
        thumb_size = 42 if compact else 60
        self.setFixedHeight(72 if compact else 96)

        layout = QHBoxLayout(self)
        margin = 6 if compact else 10
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(8 if compact else 10)

        self.thumb = QLabel()
        self.thumb.setFixedSize(thumb_size, thumb_size)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setStyleSheet(
            f"background:{theme.BG_INPUT};border-radius:6px;color:{theme.TEXT_DIM};")
        layout.addWidget(self.thumb)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self.title = QLabel(label)
        self.title.setObjectName("Heading")
        self.caption = QLabel(t("Click to choose, or drag one here"))
        self.caption.setObjectName("Hint")
        self.caption.setWordWrap(not compact)
        text_col.addWidget(self.title)
        text_col.addWidget(self.caption)
        layout.addLayout(text_col, 1)

        self.clear_btn = QPushButton(t("Remove"))
        self.clear_btn.setVisible(False)
        self.clear_btn.clicked.connect(lambda: self.set_path(""))
        layout.addWidget(self.clear_btn)

        self._reset_thumb()

    # -- state -------------------------------------------------------------
    def path(self) -> str:
        return self._path

    def set_path(self, path: str) -> None:
        self._path = path or ""
        if self._path:
            name = Path(self._path).name
            self.caption.setText(name if len(name) <= 42 else name[:20] + "…" + name[-18:])
            self.caption.setToolTip(self._path)
            self.clear_btn.setVisible(True)
            self._show_thumb(self._path)
        else:
            self.caption.setText(t("Click to choose, or drag one here"))
            self.caption.setToolTip("")
            self.clear_btn.setVisible(False)
            self._reset_thumb()
        self.changed.emit(self._path)

    def retranslate(self) -> None:
        self.clear_btn.setText(t("Remove"))
        if not self._path:
            self.caption.setText(t("Click to choose, or drag one here"))

    def _reset_thumb(self) -> None:
        icon = "🖼" if _IMAGE_EXT & self._kinds else ("🎵" if _AUDIO_EXT & self._kinds else "🎬")
        self.thumb.setPixmap(QPixmap())
        self.thumb.setText(icon)

    def _show_thumb(self, path: str) -> None:
        if Path(path).suffix.lower() in _IMAGE_EXT:
            pix = QPixmap(path)
            if not pix.isNull():
                side = self.thumb.width()
                self.thumb.setText("")
                self.thumb.setPixmap(pix.scaled(side, side, Qt.KeepAspectRatio,
                                                Qt.SmoothTransformation))
                return
        self._reset_thumb()

    # -- interaction -------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        patterns = " ".join(f"*{e}" for e in sorted(self._kinds))
        path, _ = QFileDialog.getOpenFileName(
            self, f"Choose a {self._label.lower()}", "", f"Files ({patterns})")
        if path:
            self.set_path(path)

    def dragEnterEvent(self, event) -> None:
        if self._first_accepted(event):
            event.acceptProposedAction()
            self.setStyleSheet(f"QFrame#Panel {{ border: 2px solid {theme.ACCENT}; }}")

    def dragLeaveEvent(self, event) -> None:
        self.setStyleSheet("")

    def dropEvent(self, event) -> None:
        self.setStyleSheet("")
        path = self._first_accepted(event)
        if path:
            self.set_path(path)
            event.acceptProposedAction()

    def _first_accepted(self, event) -> str:
        if not event.mimeData().hasUrls():
            return ""
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if local and Path(local).suffix.lower() in self._kinds:
                return local
        return ""


# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
class PreviewPane(QLabel):
    """Shows ComfyUI's live preview while running, then the finished picture."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumHeight(260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet(
            f"background:{theme.BG_INPUT};border:1px solid {theme.BORDER};"
            f"border-radius:10px;color:{theme.TEXT_DIM};")
        self._pixmap: QPixmap | None = None
        #: The video whose frame we are waiting for. Guards against a slow
        #: grab landing after the user has moved on to something else.
        self._awaiting: str | None = None
        self.clear_preview()

    def clear_preview(self, message: str = "Your picture will appear here") -> None:
        self._pixmap = None
        self.setText(message)

    def show_bytes(self, data: bytes) -> None:
        image = QImage.fromData(data)
        if not image.isNull():
            self.show_pixmap(QPixmap.fromImage(image))

    def show_file(self, path: str | Path) -> None:
        pix = QPixmap(str(path))
        if not pix.isNull():
            self.show_pixmap(pix)
        else:
            self.clear_preview(f"Saved:\n{Path(path).name}")

    def show_video(self, path: str | Path) -> None:
        """Show a video's opening frame, so results are comparable at a glance.

        Until it arrives the filename is shown, which is what this pane used to
        say permanently. Decoding is asynchronous, so a slow or unreadable file
        never holds up the window.
        """
        from app.ui.video import grabber

        path = str(path)
        self._awaiting = path
        found = grabber().cached(path)
        if found is not None:
            self._show_frame(path, *found)
            return

        self.clear_preview(t("Saved {name}", name=Path(path).name))
        source = grabber()
        source.ready.connect(self._on_frame_ready)
        source.request(path)

    def _on_frame_ready(self, path: str, image: QImage, info) -> None:
        if path == getattr(self, "_awaiting", None):
            self._show_frame(path, image, info)

    def _show_frame(self, path: str, image: QImage, info) -> None:
        self.show_pixmap(QPixmap.fromImage(image))
        self.setToolTip(f"{Path(path).name}\n{info.summary()}")

    def show_pixmap(self, pix: QPixmap) -> None:
        self._pixmap = pix
        self._awaiting = None
        self.setText("")
        self._rescale()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rescale()

    def _rescale(self) -> None:
        if self._pixmap and not self._pixmap.isNull():
            super().setPixmap(self._pixmap.scaled(
                self.size() - QSize(8, 8), Qt.KeepAspectRatio, Qt.SmoothTransformation))


# --------------------------------------------------------------------------
class ResultGallery(QWidget):
    """Everything made this session, newest first. Click to open."""

    selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header = QHBoxLayout()
        self.title = QLabel(t("Your results"))
        self.title.setObjectName("Heading")
        header.addWidget(self.title)
        header.addStretch(1)
        self.open_folder_btn = QPushButton(t("Open folder"))
        self.open_folder_btn.setEnabled(False)
        self.open_folder_btn.clicked.connect(self._open_folder)
        header.addWidget(self.open_folder_btn)
        layout.addLayout(header)

        self.list = QListWidget()
        self.list.setIconSize(QSize(52, 52))
        self.list.itemClicked.connect(self._on_click)
        self.list.itemDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self.list, 1)

        self.empty_hint = QLabel(
            t("Nothing yet — press Create to make something."))
        self.empty_hint.setObjectName("Hint")
        self.empty_hint.setWordWrap(True)
        layout.addWidget(self.empty_hint)

        self._last_dir: Path | None = None
        self._folder: Path | None = None
        self._listening = False

    def add(self, path: str | Path) -> None:
        path = Path(path)
        item = QListWidgetItem(path.name)
        item.setData(Qt.UserRole, str(path))
        item.setSizeHint(QSize(0, 62))
        if path.suffix.lower() in _IMAGE_EXT:
            pix = QPixmap(str(path))
            if not pix.isNull():
                # Pad to a square so every row's text starts at the same place;
                # a tall 2:3 picture is otherwise much narrower than a wide one
                # and its filename crowds the thumbnail.
                item.setIcon(_square(pix, self.list.iconSize().width()))
        elif path.suffix.lower() in _VIDEO_EXT:
            # A real thumbnail rather than a symbol: this list is where several
            # takes get compared, so telling them apart matters most here.
            from app.ui.video import grabber

            item.setText("🎬  " + path.name)
            source = grabber()
            found = source.cached(str(path))
            if found is not None:
                self._set_frame(str(path), found[0], found[1])
            else:
                # Once only: this list is rebuilt whenever the Read tab is
                # opened, and a fresh connection per video would leave the
                # handler running once per rebuild.
                if not self._listening:
                    source.ready.connect(self._on_frame_ready)
                    self._listening = True
                source.request(str(path))
        elif path.suffix.lower() in _AUDIO_EXT:
            item.setText("🎵  " + path.name)
        else:
            # Prompt Helper saves its result as .txt, which is neither a
            # picture nor a sound - a music note in front of a written prompt
            # says nothing true about it.
            item.setText("📝  " + path.name)
        item.setToolTip(f"{path}\n\n" + t("Double-click to open it"))
        self.list.insertItem(0, item)
        self.list.setCurrentRow(0)
        self._last_dir = path.parent
        self.open_folder_btn.setEnabled(True)
        self.empty_hint.setVisible(False)

    def clear(self) -> None:
        """Empty the list so it can be rebuilt from a folder.

        Used by the Read tab, which shows what is on disk rather than what this
        session made, and so has to redraw when the folder changes.
        """
        self.list.clear()
        self._last_dir = None
        self.empty_hint.setVisible(True)

    def _on_frame_ready(self, path: str, image: QImage, info) -> None:
        self._set_frame(path, image, info)

    def _set_frame(self, path: str, image: QImage, info) -> None:
        """Fill in a video's thumbnail once it has been decoded."""
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(Qt.UserRole) != path:
                continue
            item.setIcon(_square(QPixmap.fromImage(image),
                                 self.list.iconSize().width()))
            item.setText(Path(path).name)          # the symbol is now redundant
            if info and info.summary():
                item.setToolTip(f"{path}\n{info.summary()}\n\n"
                                + t("Double-click to open it"))
            return

    def retranslate(self) -> None:
        self.title.setText(t("Your results"))
        self.open_folder_btn.setText(t("Open folder"))
        self.empty_hint.setText(t("Nothing yet — press Create to make something."))

    def _on_click(self, item: QListWidgetItem) -> None:
        self.selected.emit(item.data(Qt.UserRole))

    def _on_double_click(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.UserRole)
        try:
            if sys.platform == "win32":
                os.startfile(path)
            else:
                subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open", path])
        except OSError:
            open_in_explorer(path)

    def set_folder(self, folder: str | Path) -> None:
        """Where this tab saves its results.

        Set up front so the button works before anything has been made, which
        is when someone is most likely to go looking for the folder.
        """
        self._folder = Path(folder)
        self.open_folder_btn.setEnabled(True)
        self.open_folder_btn.setToolTip(str(self._folder))

    def _open_folder(self) -> None:
        target = self._last_dir or getattr(self, "_folder", None)
        if target:
            open_folder(target)


# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
class ChipGroup(QWidget):
    """A row of exclusive checkable chips (EasyAI's ratio-chip look)."""

    changed = Signal(object)

    def __init__(self, options: list[tuple[str, object]], parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self._values: list[object] = []
        for i, (label, value) in enumerate(options):
            b = QPushButton(label)
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b, i)
            self._values.append(value)
            row.addWidget(b)
        row.addStretch(1)
        self.group.idClicked.connect(lambda i: self.changed.emit(self._values[i]))

    def value(self):
        i = self.group.checkedId()
        return self._values[i] if i >= 0 else None

    def set_value(self, value) -> None:
        for i, v in enumerate(self._values):
            if v == value:
                self.group.button(i).setChecked(True)
                return
        if self._values:
            self.group.button(0).setChecked(True)

    def set_enabled_value(self, value, enabled: bool, tip: str = "") -> None:
        for i, v in enumerate(self._values):
            if v == value:
                self.group.button(i).setEnabled(enabled)
                self.group.button(i).setToolTip(tip)
