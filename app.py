"""
Voxora Studio - PyQt6 app entry point.

Classes moved into the `app/` package:
  - app.constants: LANGUAGES, PRESETS, REFERENCE_SAMPLE_TEXT
  - app.dialogs: ModelLoadDialog, VoiceGuideDialog, SynthesisDialog
  - app.workers: TqdmProgressBridge, SynthWorker, EngineLoader
  - app.main_window: MainWindow
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from app.branding import APP_USER_MODEL_ID, DISPLAY_NAME, TECHNICAL_NAME
from app.main_window import MainWindow
from app.theme import application_icon
from logging_config import setup_logging

log = logging.getLogger(__name__)


def _log_uncaught(exc_type, exc_value, exc_tb):
    """Log uncaught exceptions; keep a trace on --noconsole runs too."""
    log.critical("Yakalanmayan istisna", exc_info=(exc_type, exc_value, exc_tb))


def main():
    # Delta yardımcı kipleri: arayüz, loglama ve tek örnek kilidi yok.
    if len(sys.argv) >= 2 and sys.argv[1] == "--apply-delta":
        from app.tools.apply_delta import main as delta_main

        raise SystemExit(delta_main(["apply_delta", *sys.argv[2:]]))
    if len(sys.argv) >= 2 and sys.argv[1] == "--apply-delta-marker":
        if len(sys.argv) < 4:
            print("usage: --apply-delta-marker <marker> <result_json>", file=sys.stderr)
            raise SystemExit(2)
        from app import updater as updater_mod

        raise SystemExit(updater_mod.apply_delta_marker(
            Path(sys.argv[2]), Path(sys.argv[3])))
    setup_logging()
    sys.excepthook = _log_uncaught
    # Konsolsuz (noconsole) pakette stdout tanımsızdır: tqdm/huggingface_hub progress
    # yazımı OSError 22 ile motoru düşürür. İndirme çubuklarını baştan kapat.
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("TQDM_DISABLE", "1")
    # Kullanıcı klasöründe symlink desteklenmezse huggingface_hub uyarı basar;
    # bu yalnız bilgilendirmedir, susturulur.
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    # Kullanıcı verisi program klasörünün dışında: klasörleri açılışta hazırla ve
    # eski taşınabilir kurulumdan ayar/geçmiş devral (yalnız ilk açılışta).
    from app import paths as app_paths
    app_paths.ensure_user_dirs()
    try:
        import faulthandler

        crash_log = app_paths.logs_dir() / "crash.log"
        crash_log.parent.mkdir(parents=True, exist_ok=True)
        _crash_fp = open(crash_log, "a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=_crash_fp, all_threads=True)
    except Exception:
        log.debug("Could not enable faulthandler crash log.", exc_info=True)
    migrated_note = app_paths.migrate_legacy_state()
    # Önceki kapanışta yarım kalan delta güncellemesi varsa şimdi uygula.
    from app import updater as updater_mod
    if updater_mod.run_pending_delta():
        # Bekçi kuruldu: bu süreç güncellenecek, arayüz açmadan çık.
        raise SystemExit(0)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:
            log.debug("Could not set the Windows AppUserModelID.", exc_info=True)
    app = QApplication([])
    app.setApplicationName(TECHNICAL_NAME)
    app.setApplicationDisplayName(DISPLAY_NAME)
    app.setWindowIcon(application_icon())
    win = MainWindow()
    if migrated_note:
        win.status_label.setText(migrated_note)
    win.show()
    app.exec()


if __name__ == "__main__":
    main()
