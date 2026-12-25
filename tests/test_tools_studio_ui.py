"""UI contract tests for Maket A Tools Studio and FileDropZone."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication  # noqa: E402

import i18n  # noqa: E402
from app import main_window  # noqa: E402
from app.widgets import FileDropZone  # noqa: E402


class ToolsStudioUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _window(self, settings: dict | None = None):
        stored = dict(settings or {"ui_language": "tr"})
        with patch.object(main_window, "load_settings", return_value=stored), \
             patch.object(main_window, "load_history", return_value=[]), \
             patch.object(main_window, "save_settings", side_effect=lambda d: stored.update(d)), \
             patch.object(main_window.MainWindow, "_init_engine_async"), \
             patch.object(main_window.MainWindow, "_build_tray"):
            win = main_window.MainWindow()
        self.addCleanup(win.close)
        self.addCleanup(i18n.set_language, "en")
        return win

    def test_all_eight_tools_present_and_sysinfo_in_settings(self):
        win = self._window({"ui_language": "tr"})
        self.assertEqual(len(win._tool_buttons), 8)
        self.assertEqual(win._tool_stack.count(), 8)

        win._switch_page(2, animate=False)
        for idx in range(8):
            win._switch_tool(idx)
            self.assertEqual(win._tool_stack.currentIndex(), idx)
            self.assertFalse(win.btn_compress_start.isHidden())

        win._switch_tool(1)
        self.assertEqual(win.btn_compress_start.text(), "Sesi Çıkar")
        win._switch_tool(0)
        self.assertEqual(win.btn_compress_start.text(), "Sıkıştırmayı Başlat")

        # Reset merged into Updates tab (index 4); Sistem Bilgisi at index 5 with inline details
        self.assertEqual(len(win._settings_cat_buttons), 6)
        self.assertEqual(win._settings_stack.count(), 6)
        win._switch_page(4, animate=False)
        win._switch_settings_cat(4)
        self.assertEqual(win._settings_stack.currentIndex(), 4)
        self.assertTrue(win._settings_stack.widget(4).isAncestorOf(win.btn_reset_settings))
        win._switch_settings_cat(5)
        self.assertEqual(win._settings_stack.currentIndex(), 5)
        self.assertTrue(win._settings_stack.widget(5).isAncestorOf(win.gpu_label))
        self.assertTrue(win._settings_stack.widget(5).isAncestorOf(win._sys_engines_label))
        self.assertFalse(hasattr(win, "btn_system_info"))

    def test_ui_chime_sounds_valid_wav_and_safe_offscreen(self):
        from app import ui_sounds

        for kind in ("save", "tray"):
            data = ui_sounds._build_chime_wav(kind)
            self.assertTrue(data.startswith(b"RIFF"))
            self.assertIn(b"WAVE", data[:16])
            self.assertGreater(len(data), 1000)
        # QT_QPA_PLATFORM is "offscreen" in tests, so play_ui_sound must skip cleanly
        self.assertFalse(ui_sounds.play_ui_sound("save"))
        self.assertFalse(ui_sounds.play_ui_sound("tray"))

    def test_send_to_stt_switches_to_stt_studio(self):
        win = self._window({"ui_language": "tr"})
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            temp_audio = Path(tf.name)
        try:
            win._tools_studio.send_to_stt_requested.emit(str(temp_audio))
            self.assertEqual(win._stt_audio_path, str(temp_audio))
            self.assertEqual(win.pages.currentIndex(), 0)
            self.assertEqual(win._prod_stack.currentIndex(), 1)
            self.assertEqual(win.stt_file_label.text(), temp_audio.name)
        finally:
            temp_audio.unlink(missing_ok=True)

    def test_live_retranslate_updates_tools_studio(self):
        win = self._window({"ui_language": "tr"})
        i18n.set_language("en")
        win._refresh_dynamic_texts()
        win._switch_tool(1)
        self.assertEqual(win.btn_compress_start.text(), "Extract Audio")
        i18n.set_language("tr")
        win._refresh_dynamic_texts()
        self.assertEqual(win.btn_compress_start.text(), "Sesi Çıkar")

    def test_file_drop_zone_filters_extensions(self):
        zone = FileDropZone("Drop", "Hint", "Browse", extensions=(".mp4", ".mkv"))
        from PyQt6.QtCore import QMimeData, QUrl
        mime = QMimeData()
        mime.setUrls([
            QUrl.fromLocalFile(r"C:\tmp\video.mp4"),
            QUrl.fromLocalFile(r"C:\tmp\notes.txt"),
            QUrl.fromLocalFile(r"C:\tmp\movie.mkv"),
        ])
        matched = zone._matching_paths(mime)
        self.assertEqual(len(matched), 2)
        self.assertTrue(all(p.endswith((".mp4", ".mkv")) for p in matched))

    def test_subnav_panels_fit_content_height_and_no_clip(self):
        win = self._window({"ui_language": "tr"})
        win.resize(1280, 800)
        win.show()
        win._switch_page(2, animate=False)
        self.app.processEvents()
        tools_card = win._tool_buttons[0].parentWidget()
        last_btn = win._tool_buttons[-1]
        last_bottom = last_btn.mapTo(tools_card, last_btn.rect().bottomLeft()).y()
        # Rail ends right below its last item (no huge blank space underneath).
        self.assertLessEqual(tools_card.height() - last_bottom, 48)
        for btn in win._tool_buttons:
            self.assertGreaterEqual(btn.width(), btn.sizeHint().width() - 2, btn.text())

        win._switch_page(4, animate=False)
        self.app.processEvents()
        cat_card = win._settings_cat_buttons[0].parentWidget()
        last_cat = win._settings_cat_buttons[-1]
        last_cat_bottom = last_cat.mapTo(cat_card, last_cat.rect().bottomLeft()).y()
        self.assertLessEqual(cat_card.height() - last_cat_bottom, 48)

    def test_format_controls_adapt_for_opus_and_lossless(self):
        win = self._window({"ui_language": "tr"})
        for tool_idx in (1, 2):
            panel = win._tools_studio.panel(tool_idx)
            # Opus must exclude 44.1 kHz and use 48 kHz + enabled bitrate
            panel.fmt_combo.setCurrentIndex(panel.fmt_combo.findData("opus"))
            srs = [panel.sr_combo.itemData(i) for i in range(panel.sr_combo.count())]
            self.assertNotIn(44100, srs)
            self.assertIn(48000, srs)
            self.assertTrue(panel.br_combo.isEnabled())
            # WAV/FLAC disable bitrate control
            for lossless in ("wav", "flac"):
                panel.fmt_combo.setCurrentIndex(panel.fmt_combo.findData(lossless))
                self.assertFalse(panel.br_combo.isEnabled(), f"tool {tool_idx} {lossless}")
            # MP3 restores 44.1 kHz and bitrate control
            panel.fmt_combo.setCurrentIndex(panel.fmt_combo.findData("mp3"))
            srs_mp3 = [panel.sr_combo.itemData(i) for i in range(panel.sr_combo.count())]
            self.assertIn(44100, srs_mp3)
            self.assertTrue(panel.br_combo.isEnabled())

    def test_queue_rows_track_states_and_remove_single_item(self):
        win = self._window({"ui_language": "tr"})
        p0 = win._tools_studio.panel(0)
        p0._add_files([r"C:\tmp\a.wav", r"C:\tmp\b.wav", r"C:\tmp\c.wav"])
        self.assertEqual(p0.file_list.count(), 3)
        self.assertEqual(p0.count_pill.text(), "3")

        # Single-item removal
        p0.remove_file(r"C:\tmp\b.wav")
        self.assertEqual(p0.file_list.count(), 2)
        self.assertEqual(p0.count_pill.text(), "2")

        # Active/progress/done/error states + partial status pill
        from app import media_tools
        paths = p0.file_paths()
        p0.set_busy(True)
        p0.mark_item_started(paths[0], 1, 2)
        p0.mark_item_progress(paths[0], {"percent": 55.0, "speed": 4.2, "eta_seconds": 8.0})
        row0 = p0._row_widgets[paths[0]]
        self.assertEqual(row0.state(), "running")
        self.assertFalse(row0.progress.isHidden())
        self.assertIn("%55", row0.meta_label.text())

        p0.add_result(media_tools.MediaToolResult(
            ok=True, tool="compress", input_paths=[Path(paths[0])],
            output_path=Path(paths[0]), output_paths=[Path(paths[0])], output_size=2048,
        ))
        self.assertEqual(row0.state(), "done")
        # Still busy after first item; status pill must NOT jump to "Tamamlandı"
        self.assertIn("İşleniyor", p0.status_pill.text())
        p0.add_result(media_tools.MediaToolResult(
            ok=False, tool="compress", input_paths=[Path(paths[1])], error="bozuk",
        ))
        p0.finish_run()
        self.assertIn("Kısmi", p0.status_pill.text())
        self.assertEqual(p0._row_widgets[paths[1]].state(), "error")

    def test_activity_bar_renders_progress_and_emits_stop(self):
        from app.job_progress import JobProgress

        win = self._window({"ui_language": "tr"})
        emitted = []
        win.activity_bar.stop_requested.connect(emitted.append)
        win._on_tools_progress_updated(JobProgress(
            job_id="tools_studio",
            title="[3/26] ders_03.wav",
            stage="İşleniyor…",
            percent=62.0,
            done_seconds=12.0,
            total_seconds=20.0,
            speed=4.2,
            eta_seconds=9.0,
            done_items=3,
            total_items=26,
            cancellable=True,
            active=True,
        ))
        self.assertFalse(win.activity_bar.isHidden())
        self.assertEqual(win.activity_bar.bar.value(), 620)
        self.assertIn("%62", win.activity_bar.meta_label.text())
        self.assertIn("4,2×", win.activity_bar.meta_label.text())
        self.assertFalse(win.activity_bar.stop_button.isHidden())
        win.activity_bar.stop_button.click()
        self.assertEqual(emitted, ["tools_studio"])

    def test_live_retranslate_updates_running_rows_activity_and_status(self):
        from app.job_progress import JobProgress

        win = self._window({"ui_language": "tr"})
        p0 = win._tools_studio.panel(0)
        p0._add_files([r"C:\tmp\a.wav", r"C:\tmp\b.wav"])
        paths = p0.file_paths()
        p0.set_busy(True)
        p0.mark_item_started(paths[0], 1, 2)
        p0.mark_item_progress(paths[1], {"percent": 64.0, "speed": 4.5, "eta_seconds": 8.0})
        win._tools_studio._emit_status("İşlem başlatıldı…")
        win._on_tools_progress_updated(JobProgress(
            job_id="tools_studio",
            title="[2/2] b.wav",
            stage="Sıkıştırılıyor…",
            stage_key="Sıkıştırılıyor…",
            percent=64.0,
            done_seconds=32.0,
            total_seconds=50.0,
            speed=4.5,
            eta_seconds=8.0,
            done_items=2,
            total_items=2,
            cancellable=True,
            active=True,
        ))
        self.assertIn("Başlatılıyor", p0._row_widgets[paths[0]].meta_label.text())
        self.assertIn("kaldı", p0._row_widgets[paths[1]].meta_label.text())
        self.assertIn("Sıkıştırılıyor", win.activity_bar.stage_label.text())

        i18n.set_language("de")
        win._refresh_dynamic_texts()
        self.assertEqual(p0._row_widgets[paths[0]].meta_label.text(), i18n.t("Başlatılıyor…"))
        self.assertIn("64%", p0._row_widgets[paths[1]].meta_label.text())
        self.assertNotIn("kaldı", p0._row_widgets[paths[1]].meta_label.text())
        self.assertIn("noch 8s", p0._row_widgets[paths[1]].meta_label.text())
        self.assertIn("Wird komprimiert", win.activity_bar.stage_label.text())
        self.assertNotIn("Sıkıştırılıyor", win.activity_bar.stage_label.text())
        self.assertEqual(win.status_label.text(), i18n.t("İşlem başlatıldı…"))

        # Finished toast & detail also retranslate cleanly
        p0._ok_count = 1
        p0._fail_count = 0
        win._tools_studio._last_status_spec = ("__all_finished__", {"ok": 1, "fail": 0})
        win._on_tools_progress_updated(JobProgress(
            job_id="tools_studio",
            title="Araçlar",
            title_key="Araçlar",
            stage="Tamamlandı",
            stage_key="Tamamlandı",
            percent=100.0,
            detail="✓ 1 başarılı",
            detail_counts=(1, 0),
            active=False,
        ))
        i18n.set_language("en")
        win._refresh_dynamic_texts()
        self.assertEqual(
            win.activity_bar.stage_label.text(),
            f"{i18n.t('Araçlar')}: {i18n.t('Tamamlandı')}",
        )
        self.assertIn(i18n.t("✓ {ok} başarılı", ok=1), win.activity_bar.meta_label.text())
        self.assertIn("100%", win.activity_bar.meta_label.text())
        self.assertIn("Tool finished:", win.status_label.text())

    def test_validation_messages_and_busy_button_preserved_on_switch(self):
        win = self._window({"ui_language": "tr"})
        p4 = win._tools_studio.panel(4)
        p4._add_files([r"C:\tmp\only_one.wav"])
        ok, _title, msg = p4.validate_before_start()
        self.assertFalse(ok)
        self.assertIn("2", msg)

        p7 = win._tools_studio.panel(7)
        p7._add_files([r"C:\tmp\clip.mp4"])
        ok7, _t7, msg7 = p7.validate_before_start()
        self.assertFalse(ok7)
        self.assertIn("altyazı", msg7.lower())

        p3 = win._tools_studio.panel(3)
        p3._add_files([r"C:\tmp\a.wav"])
        p3.start_spin.setValue(10.0)
        p3.end_spin.setValue(5.0)
        ok3, _t3, _m3 = p3.validate_before_start()
        self.assertFalse(ok3)

        p5 = win._tools_studio.panel(5)
        p5._add_files([r"C:\tmp\a.wav"])
        p5.norm_cb.setChecked(False)
        p5.denoise_cb.setChecked(False)
        p5.silence_cb.setChecked(False)
        ok5, _t5, _m5 = p5.validate_before_start()
        self.assertFalse(ok5)

        # Tool 6 preset buttons reflect active speed
        p6 = win._tools_studio.panel(6)
        p6.speed_spin.setValue(1.5)
        checked = [v for v, b in p6.preset_buttons if b.isChecked()]
        self.assertEqual(checked, [1.5])

        # Busy button text must stay busy when switching tools mid-run
        win._switch_page(2, animate=False)
        with patch.object(win._tools_studio, "is_running", return_value=True):
            win._tools_studio._active_index = 0
            win._on_tools_busy_changed(True)
            win._switch_tool(1)
            self.assertEqual(win.btn_compress_start.text(), "Sıkıştırılıyor…")
            self.assertFalse(win.btn_compress_start.isEnabled())
            win._tools_studio._active_index = None
        win._on_tools_busy_changed(False)
        self.assertEqual(win.btn_compress_start.text(), "Sesi Çıkar")
        self.assertTrue(win.btn_compress_start.isEnabled())

    def test_tools_studio_i18n_keys_present_in_all_12_languages(self):
        expected_keys = (
            "Kaynak Dosyalar",
            "Normal (48 kbps)",
            "Sonuçları Temizle",
            "Örnekleme hızı:",
            "Kanal:",
            "Kayıpsız (bitrate kullanılmaz)",
            "Listeden çıkar",
            "{eta} kaldı",
            "Birleştirmek için en az 2 ses dosyası ekleyin.",
            "En az bir ses veya altyazı dosyası seçilmelidir.",
            "Sıkıştırılıyor…",
        )
        for code in ("en", "de", "es", "fr", "it", "pt-BR", "ru", "pl", "nl", "zh-CN", "ja", "ko"):
            tbl = i18n.TABLES[code]
            for key in expected_keys:
                self.assertIn(key, tbl, f"{code} missing {key!r}")

        # Verify every drop_title / drop_subtitle key is genuinely localized (not EN fallback).
        import re
        src = (ROOT / "app" / "tools_studio.py").read_text(encoding="utf-8")
        drop_keys = set(re.findall(r'drop_(?:title|subtitle)\s*=\s*"([^"]+)"', src))
        en = i18n.TABLES["en"]
        for code in ("de", "es", "fr", "it", "pt-BR", "ru", "pl", "nl", "zh-CN", "ja", "ko"):
            tbl = i18n.TABLES[code]
            for key in drop_keys:
                self.assertIn(key, tbl, f"{code} missing {key!r}")
                self.assertNotEqual(tbl[key], en[key], f"{code} fell back to EN for {key!r}")


if __name__ == "__main__":
    unittest.main()
