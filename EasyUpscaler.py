"""EasyUpscaler - upscale videos of any length with RelayVSR through EasyAI's ComfyUI.

Start it with:   python EasyUpscaler.py   (or EasyUpscaler.bat)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _make_console_utf8_safe() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _report_fatal(error: BaseException) -> None:
    """Show a startup failure: EasyUpscaler.bat uses pythonw, which has no console."""
    import traceback

    details = "".join(traceback.format_exception(error))
    print(details, file=sys.stderr)
    message = (f"EasyUpscaler could not start.\n\n{type(error).__name__}: {error}\n\n"
               "Run EasyUpscaler.bat from a Command Prompt to see the full message.")
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication([])
        box = QMessageBox(QMessageBox.Critical, "EasyUpscaler", message)
        box.setDetailedText(details)
        box.exec()
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "EasyUpscaler", 0x10)
        except Exception:
            pass


def _selftest(report: str) -> int:
    """``EasyUpscaler.exe --selftest out.txt``: prove the packaged video stack works.

    Writes a short clip, reads it back, joins it and adds audio with the bundled
    ffmpeg - everything a job does except ComfyUI. Used after a build.
    """
    import tempfile
    import traceback
    from fractions import Fraction

    lines = []
    try:
        import numpy as np
        from app.vsr import join, media, planner
        from app.vsr.graph import load_template

        lines.append(f"template nodes: {len(load_template())}")
        exe = join.ffmpeg_exe()
        lines.append(f"ffmpeg: {exe} exists={Path(exe).is_file()}")
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = d / "a.mp4"
            with media.FrameWriter(src, 64, 48, Fraction(24), lossless=True) as w:
                for i in range(48):
                    w.write(np.full((48, 64, 3), i * 5, np.uint8))
            total, scores = media.count_and_scan(src, Fraction(24))
            chunks = planner.plan(total, planner.PlanSettings(target=20, cap=40, overlap=8))
            paths = []
            for k, c in enumerate(chunks):
                p = d / f"c{k}.mp4"
                with media.FrameWriter(p, 64, 48, Fraction(24), lossless=True) as w:
                    for i in range(c.in_start, c.end):
                        w.write(np.full((48, 64, 3), i * 5, np.uint8))
                paths.append(p)
            out = d / "j.mp4"
            n = join.join(chunks, paths, out, 64, 48, Fraction(24), crossfade=4)
            join._run([exe, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                       "sine=duration=2", "-c:a", "aac", str(d / "s.m4a")])
            final = d / "f.mp4"
            join.mux_audio(out, d / "s.m4a", final)
            lines.append(f"frames {total} chunks {len(chunks)} joined {n} "
                         f"final {media.inspect(final).frames} audio {media.probe(final).has_audio}")
        lines.append("SELFTEST OK")
        code = 0
    except Exception:
        lines.append(traceback.format_exc())
        lines.append("SELFTEST FAILED")
        code = 1
    Path(report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return code


def main() -> int:
    _make_console_utf8_safe()
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        return _selftest(sys.argv[2])
    from PySide6.QtWidgets import QApplication

    from app import i18n
    from app.config import Config, ensure_folders
    from app.ui import theme
    from app.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("EasyUpscaler")
    app.setOrganizationName("EasyUpscaler")
    i18n.start()
    theme.apply(app)

    cfg = Config()
    ensure_folders(cfg)
    window = MainWindow(cfg)
    window.show()
    window.start()
    return app.exec()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException as fatal:  # noqa: BLE001
        _report_fatal(fatal)
        raise SystemExit(1)
