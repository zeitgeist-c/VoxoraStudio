"""Voxora Studio — Maket A Tools Studio panels for all 7 FFmpeg media tools."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app import media_tools
from app.widgets import ActionButton, FileDropZone, SectionCard, StatusPill
from app.workers import MediaToolWorker
from i18n import t

__all__ = ["TOOL_ACTION_SPECS", "ToolsStudioHost"]

# Tool indices match _tool_stack in app/main_window.py:
#   0: Compress (Opus) — managed by main_window
#   1: Video -> Audio
#   2: Format Converter
#   3: Trim & Split
#   4: Merge Audio
#   5: Enhance & Normalize
#   6: Speed & Tempo
#   7: Video Dubbing & Subtitles
#   8: System Info — managed by main_window
TOOL_ACTION_SPECS: dict[int, tuple[str, str, bool]] = {
    0: ("Sıkıştırmayı Başlat", "compress", True),
    1: ("Sesi Çıkar", "video", True),
    2: ("Dönüştür", "convert", True),
    3: ("Kırp / Böl", "trim", True),
    4: ("Birleştir", "merge", True),
    5: ("İyileştir", "enhance", True),
    6: ("Hızı Uygula", "speed", True),
    7: ("Videoya Göm", "subtitles", True),
    8: ("", "info", False),
}


def _fmt_size(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024)
    if mb >= 1000:
        return f"{mb / 1024:.2f} GB"
    if mb >= 1:
        return f"{mb:.1f} MB"
    return f"{max(1, num_bytes // 1024)} KB" if num_bytes else "0 KB"


class _BaseToolPanel(QWidget):
    """Common Maket A layout helper: DropZone + 2-column settings + results card."""

    def __init__(
        self,
        host: "ToolsStudioHost",
        tool_key: str,
        *,
        extensions: tuple[str, ...],
        drop_icon: str,
        drop_title: str,
        drop_subtitle: str,
        multi_file: bool = True,
        show_stt_action: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._host = host
        self._tool_key = tool_key
        self._extensions = extensions
        self._multi_file = multi_file
        self._drop_title = drop_title
        self._drop_subtitle = drop_subtitle
        self._last_output: Path | None = None
        self._bindings: list[tuple] = []

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(12)

        # Source files card with premium drag-drop zone
        self.files_card = SectionCard(t("Kaynak Dosyalar"), "")
        self._bind_card(self.files_card, "Kaynak Dosyalar", "")

        self.drop_zone = FileDropZone(
            t(drop_title),
            t(drop_subtitle),
            t("Dosya Seç"),
            icon_name=drop_icon,
            extensions=extensions,
            parent=self.files_card,
        )
        self.drop_zone.files_dropped.connect(self._add_files)
        self.drop_zone.browse_clicked.connect(self._browse_files)
        self.files_card.content_layout.addWidget(self.drop_zone)

        self.file_list = QListWidget(self.files_card)
        self.file_list.setMinimumHeight(88)
        self.file_list.setMaximumHeight(160)
        self.files_card.content_layout.addWidget(self.file_list)

        list_actions = QHBoxLayout()
        list_actions.setSpacing(8)
        self._list_actions = list_actions
        self.btn_clear = ActionButton(t("Listeyi Temizle"), variant="ghost", size="small", icon_name="delete")
        self._bind(self.btn_clear.setText, "Listeyi Temizle")
        self.btn_clear.clicked.connect(self.clear_files)
        self.count_pill = StatusPill("0", "neutral", self.files_card)
        list_actions.addWidget(self.btn_clear)
        list_actions.addStretch(1)
        list_actions.addWidget(self.count_pill)
        self.files_card.content_layout.addLayout(list_actions)
        self._root.addWidget(self.files_card)

        # Side-by-side 2-column settings row
        self.settings_row = QHBoxLayout()
        self.settings_row.setSpacing(12)
        self.left_card = SectionCard("", "")
        self.right_card = SectionCard("", "")
        self.settings_row.addWidget(self.left_card, stretch=1)
        self.settings_row.addWidget(self.right_card, stretch=1)
        self._root.addLayout(self.settings_row)

        # Common output folder control placed in right card helper
        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.setPlaceholderText(t("Kaynak dosya ile aynı klasör"))
        self.output_dir_edit.setReadOnly(True)
        self.btn_out_dir = ActionButton(t("Seç"), variant="secondary", size="small", icon_name="folder")
        self._bind(self.btn_out_dir.setText, "Seç")
        self.btn_out_dir.clicked.connect(self._pick_output_dir)
        self.btn_out_clear = ActionButton(t("Sıfırla"), variant="ghost", size="small", icon_name="reset")
        self._bind(self.btn_out_clear.setText, "Sıfırla")
        self.btn_out_clear.clicked.connect(lambda: self.output_dir_edit.setText(""))

        # Results card
        self.results_card = SectionCard(t("Sonuçlar"), "")
        self._bind_card(self.results_card, "Sonuçlar", "")
        self.status_pill = StatusPill(t("Hazır"), "neutral", self.results_card)
        self.results_card.add_header_widget(self.status_pill)
        self.results_list = QListWidget(self.results_card)
        self.results_list.setMinimumHeight(76)
        self.results_list.setMaximumHeight(150)
        self.results_list.itemSelectionChanged.connect(self._sync_result_buttons)
        self.results_card.content_layout.addWidget(self.results_list)

        res_bar = QFrame(self.results_card)
        res_bar.setObjectName("toolResultBar")
        res_row = QHBoxLayout(res_bar)
        res_row.setContentsMargins(8, 6, 8, 6)
        res_row.setSpacing(8)
        self.btn_play_result = ActionButton(t("Dinle"), variant="secondary", size="small", icon_name="play")
        self._bind(self.btn_play_result.setText, "Dinle")
        self.btn_play_result.setEnabled(False)
        self.btn_play_result.clicked.connect(self._on_play_selected)
        res_row.addWidget(self.btn_play_result)

        self.btn_open_result = ActionButton(t("Klasörde Göster"), variant="ghost", size="small", icon_name="folder-open")
        self._bind(self.btn_open_result.setText, "Klasörde Göster")
        self.btn_open_result.setEnabled(False)
        self.btn_open_result.clicked.connect(self._on_open_selected)
        res_row.addWidget(self.btn_open_result)

        self.btn_send_stt: ActionButton | None = None
        if show_stt_action:
            self.btn_send_stt = ActionButton(t("STT'ye Gönder"), variant="primary", size="small", icon_name="microphone")
            self._bind(self.btn_send_stt.setText, "STT'ye Gönder")
            self.btn_send_stt.setEnabled(False)
            self.btn_send_stt.clicked.connect(self._on_send_stt_selected)
            res_row.addWidget(self.btn_send_stt)

        res_row.addStretch(1)
        self.results_card.content_layout.addWidget(res_bar)
        self._root.addWidget(self.results_card)
        self._root.addStretch(1)

    def _add_output_dir_row(self, card: SectionCard) -> None:
        lbl = QLabel(t("Çıktı klasörü:"))
        self._bind(lbl.setText, "Çıktı klasörü:")
        card.content_layout.addWidget(lbl)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.output_dir_edit, stretch=1)
        row.addWidget(self.btn_out_dir)
        row.addWidget(self.btn_out_clear)
        card.content_layout.addLayout(row)

    def _bind(self, setter, key: str, **kwargs) -> None:
        self._bindings.append((setter, key, kwargs))

    def _bind_card(self, card: SectionCard, title_key: str, subtitle_key: str = "") -> None:
        def _upd(_unused=""):
            card.set_text(t(title_key), t(subtitle_key) if subtitle_key else "")
        self._bindings.append((_upd, title_key, {}))

    def retranslate(self) -> None:
        self.drop_zone.set_text(t(self._drop_title), t(self._drop_subtitle), t("Dosya Seç"))
        self.output_dir_edit.setPlaceholderText(t("Kaynak dosya ile aynı klasör"))
        for setter, key, kwargs in self._bindings:
            try:
                setter(t(key, **kwargs))
            except RuntimeError:
                continue

    def _pick_output_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, t("Çıktı klasörü seç"))
        if folder:
            self.output_dir_edit.setText(folder)

    def output_dir(self) -> str | None:
        val = self.output_dir_edit.text().strip()
        return val or None

    def _browse_files(self) -> None:
        ext_filter = " ".join(f"*{e}" for e in self._extensions)
        if self._multi_file:
            paths, _ = QFileDialog.getOpenFileNames(
                self, t("Dosya Seç"), "", f"{t('Desteklenen dosyalar')} ({ext_filter});;All (*.*)"
            )
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, t("Dosya Seç"), "", f"{t('Desteklenen dosyalar')} ({ext_filter});;All (*.*)"
            )
            paths = [path] if path else []
        if paths:
            self._add_files(paths)

    def _add_files(self, paths: list[str]) -> None:
        if not self._multi_file:
            self.file_list.clear()
        existing = set(self.file_paths())
        for raw in paths:
            p = str(Path(raw))
            if p in existing:
                continue
            item = QListWidgetItem(Path(p).name)
            item.setToolTip(p)
            item.setData(Qt.ItemDataRole.UserRole, p)
            self.file_list.addItem(item)
            existing.add(p)
        self.count_pill.setText(str(self.file_list.count()))

    def file_paths(self) -> list[str]:
        return [
            str(self.file_list.item(i).data(Qt.ItemDataRole.UserRole))
            for i in range(self.file_list.count())
        ]

    def clear_files(self) -> None:
        self.file_list.clear()
        self.count_pill.setText("0")

    def set_busy(self, busy: bool) -> None:
        self.status_pill.setText(t("İşleniyor…") if busy else t("Hazır"))
        self.status_pill.set_tone("info" if busy else "neutral")

    def add_result(self, result: media_tools.MediaToolResult) -> None:
        if result.ok and result.output_path is not None:
            size_txt = _fmt_size(result.output_size)
            detail = f" · {result.summary}" if result.summary else ""
            count_note = f" ({len(result.output_paths)} {t('parça')})" if len(result.output_paths) > 1 else ""
            text = f"✓ {result.output_path.name}{count_note}  —  {size_txt}{detail}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, str(result.output_path))
            item.setToolTip(str(result.output_path))
            self._last_output = result.output_path
            self.status_pill.setText(t("Tamamlandı"))
            self.status_pill.set_tone("success")
        else:
            name = result.input_paths[0].name if result.input_paths else ""
            item = QListWidgetItem(f"✕ {name}: {result.error or t('Hata')}")
            item.setToolTip(result.error or "")
            self.status_pill.setText(t("Hata"))
            self.status_pill.set_tone("danger")
        self.results_list.addItem(item)
        self.results_list.setCurrentItem(item)
        self._sync_result_buttons()

    def _selected_result_path(self) -> str | None:
        item = self.results_list.currentItem()
        if item is not None:
            raw = item.data(Qt.ItemDataRole.UserRole)
            if raw:
                return str(raw)
        return str(self._last_output) if self._last_output else None

    def _sync_result_buttons(self) -> None:
        path = self._selected_result_path()
        enabled = bool(path and Path(path).is_file())
        is_audio = bool(enabled and Path(path).suffix.lower() in media_tools.AUDIO_EXTENSIONS)
        self.btn_play_result.setEnabled(is_audio)
        self.btn_open_result.setEnabled(enabled)
        if self.btn_send_stt is not None:
            self.btn_send_stt.setEnabled(is_audio)

    def _on_play_selected(self) -> None:
        path = self._selected_result_path()
        if path:
            self._host.play_file_requested.emit(path)

    def _on_open_selected(self) -> None:
        path = self._selected_result_path()
        if path:
            self._host.open_folder_requested.emit(path)

    def _on_send_stt_selected(self) -> None:
        path = self._selected_result_path()
        if path:
            self._host.send_to_stt_requested.emit(path)

    def build_jobs(self) -> list[tuple[str, object]]:
        raise NotImplementedError


def _make_format_combo(formats: tuple[str, ...]) -> QComboBox:
    combo = QComboBox()
    for f in formats:
        combo.addItem(f.upper(), f)
    return combo


def _make_sr_combo() -> QComboBox:
    combo = QComboBox()
    for label, val in (("16 kHz (STT)", 16000), ("44.1 kHz", 44100), ("48 kHz", 48000)):
        combo.addItem(label, val)
    combo.setCurrentIndex(2)
    return combo


def _make_channels_combo() -> QComboBox:
    combo = QComboBox()
    combo.addItem("Mono (1)", 1)
    combo.addItem("Stereo (2)", 2)
    return combo


class ToolsStudioHost(QWidget):
    """Owns all 7 new FFmpeg media tool panels and runs jobs via MediaToolWorker."""

    play_file_requested = pyqtSignal(str)
    open_folder_requested = pyqtSignal(str)
    send_to_stt_requested = pyqtSignal(str)
    status_message = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._worker: MediaToolWorker | None = None
        self._active_panel: _BaseToolPanel | None = None
        self.panels: dict[int, _BaseToolPanel] = {}
        self._build_panels()
        self.retranslate()

    def _build_panels(self) -> None:
        # Tool 1: Video -> Audio
        p1 = _BaseToolPanel(
            self, "extract_audio",
            extensions=media_tools.VIDEO_EXTENSIONS,
            drop_icon="video",
            drop_title="Video dosyalarını buraya sürükleyin veya seçin",
            drop_subtitle="MP4, MKV, MOV, WEBM · Toplu ses çıkarma desteklenir",
            multi_file=True,
            show_stt_action=True,
        )
        p1._bind_card(p1.left_card, "Ses Ayarları", "Çıkarılacak sesin biçimini ve kalitesini seçin.")
        p1._bind_card(p1.right_card, "Çıktı & Akış", "Kayıt konumu ve STT aktarımı.")
        p1.fmt_combo = _make_format_combo(("mp3", "wav", "opus", "flac"))
        p1.sr_combo = _make_sr_combo()
        p1.ch_combo = _make_channels_combo()
        p1.left_card.content_layout.addWidget(QLabel(t("Biçim:")))
        p1.left_card.content_layout.addWidget(p1.fmt_combo)
        row1 = QHBoxLayout()
        row1.addWidget(p1.sr_combo, stretch=1)
        row1.addWidget(p1.ch_combo, stretch=1)
        p1.left_card.content_layout.addLayout(row1)
        p1._add_output_dir_row(p1.right_card)
        p1.auto_stt_cb = QCheckBox(t("Bitince ilk sesi STT'ye aktar"))
        p1._bind(p1.auto_stt_cb.setText, "Bitince ilk sesi STT'ye aktar")
        p1.right_card.content_layout.addWidget(p1.auto_stt_cb)

        def _p1_jobs():
            fmt = p1.fmt_combo.currentData()
            sr = int(p1.sr_combo.currentData())
            ch = int(p1.ch_combo.currentData())
            odir = p1.output_dir()
            return [
                (
                    Path(path).name,
                    lambda p=path, f=fmt, s=sr, c=ch, o=odir: media_tools.extract_audio_from_video(
                        p, output_format=f, sample_rate=s, channels=c, output_dir=o
                    ),
                )
                for path in p1.file_paths()
            ]
        p1.build_jobs = _p1_jobs
        self.panels[1] = p1

        # Tool 2: Format Converter
        p2 = _BaseToolPanel(
            self, "convert_audio",
            extensions=media_tools.AUDIO_EXTENSIONS,
            drop_icon="convert",
            drop_title="Ses dosyalarını buraya sürükleyin veya seçin",
            drop_subtitle="WAV, MP3, OPUS, FLAC, M4A · Toplu biçim dönüştürme",
            multi_file=True,
        )
        p2._bind_card(p2.left_card, "Hedef Biçim", "Çıktı formatı, örnekleme hızı ve kanal.")
        p2._bind_card(p2.right_card, "Kalite & Çıktı", "Bitrate ve hedef klasör.")
        p2.fmt_combo = _make_format_combo(("mp3", "wav", "opus", "flac", "m4a"))
        p2.sr_combo = _make_sr_combo()
        p2.ch_combo = _make_channels_combo()
        p2.br_combo = QComboBox()
        for b in ("64k", "96k", "128k", "192k", "256k", "320k"):
            p2.br_combo.addItem(b, b)
        p2.br_combo.setCurrentIndex(3)
        p2.left_card.content_layout.addWidget(p2.fmt_combo)
        row2 = QHBoxLayout()
        row2.addWidget(p2.sr_combo, stretch=1)
        row2.addWidget(p2.ch_combo, stretch=1)
        p2.left_card.content_layout.addLayout(row2)
        br_lbl = QLabel(t("Bitrate:"))
        p2.right_card.content_layout.addWidget(br_lbl)
        p2.right_card.content_layout.addWidget(p2.br_combo)
        p2._add_output_dir_row(p2.right_card)

        def _p2_jobs():
            fmt = p2.fmt_combo.currentData()
            sr = int(p2.sr_combo.currentData())
            ch = int(p2.ch_combo.currentData())
            br = p2.br_combo.currentData()
            odir = p2.output_dir()
            return [
                (
                    Path(path).name,
                    lambda p=path, f=fmt, s=sr, c=ch, b=br, o=odir: media_tools.convert_audio_format(
                        p, output_format=f, sample_rate=s, channels=c, bitrate=b, output_dir=o
                    ),
                )
                for path in p2.file_paths()
            ]
        p2.build_jobs = _p2_jobs
        self.panels[2] = p2

        # Tool 3: Trim & Split
        p3 = _BaseToolPanel(
            self, "trim_split",
            extensions=media_tools.AUDIO_EXTENSIONS,
            drop_icon="trim",
            drop_title="Kırpılacak veya bölünecek ses dosyasını seçin",
            drop_subtitle="Ses klonlama için 15 sn temiz kesit alın veya uzun kaydı bölün",
            multi_file=False,
        )
        p3._bind_card(p3.left_card, "Kırpma / Bölme Modu", "Aralık seçin veya eşit parçalara bölün.")
        p3._bind_card(p3.right_card, "Biçim & Çıktı", "Çıktı formatı ve kayıt klasörü.")
        p3.mode_combo = QComboBox()
        p3.mode_combo.addItem(t("Aralık Kırp"), "trim")
        p3.mode_combo.addItem(t("Parçalara Böl"), "split")
        p3.left_card.content_layout.addWidget(p3.mode_combo)
        range_row = QHBoxLayout()
        p3.start_spin = QDoubleSpinBox()
        p3.start_spin.setRange(0.0, 86400.0)
        p3.start_spin.setSuffix(t(" sn"))
        p3.end_spin = QDoubleSpinBox()
        p3.end_spin.setRange(0.0, 86400.0)
        p3.end_spin.setValue(15.0)
        p3.end_spin.setSuffix(t(" sn"))
        range_row.addWidget(p3.start_spin, stretch=1)
        range_row.addWidget(p3.end_spin, stretch=1)
        p3.left_card.content_layout.addLayout(range_row)
        p3.btn_clone_preset = ActionButton(t("15 sn Klonlama Kesiti"), variant="ghost", size="small", icon_name="microphone")
        p3._bind(p3.btn_clone_preset.setText, "15 sn Klonlama Kesiti")
        p3.btn_clone_preset.clicked.connect(lambda: (p3.mode_combo.setCurrentIndex(0), p3.start_spin.setValue(0.0), p3.end_spin.setValue(15.0)))
        p3.left_card.content_layout.addWidget(p3.btn_clone_preset, alignment=Qt.AlignmentFlag.AlignLeft)
        p3.seg_spin = QDoubleSpinBox()
        p3.seg_spin.setRange(5.0, 3600.0)
        p3.seg_spin.setValue(300.0)
        p3.seg_spin.setSuffix(t(" sn"))
        p3.seg_spin.setVisible(False)
        p3.left_card.content_layout.addWidget(p3.seg_spin)
        p3.mode_combo.currentIndexChanged.connect(
            lambda idx: (
                p3.start_spin.setVisible(idx == 0),
                p3.end_spin.setVisible(idx == 0),
                p3.btn_clone_preset.setVisible(idx == 0),
                p3.seg_spin.setVisible(idx == 1),
            )
        )
        p3.fmt_combo = _make_format_combo(("wav", "mp3", "opus", "flac"))
        p3.right_card.content_layout.addWidget(p3.fmt_combo)
        p3._add_output_dir_row(p3.right_card)

        def _p3_jobs():
            paths = p3.file_paths()
            if not paths:
                return []
            src = paths[0]
            fmt = p3.fmt_combo.currentData()
            odir = p3.output_dir()
            if p3.mode_combo.currentData() == "split":
                seg = p3.seg_spin.value()
                return [(Path(src).name, lambda: media_tools.split_audio_segments(src, segment_seconds=seg, output_format=fmt, output_dir=odir))]
            s, e = p3.start_spin.value(), p3.end_spin.value()
            return [(Path(src).name, lambda: media_tools.trim_audio(src, start_sec=s, end_sec=e, output_format=fmt, output_dir=odir))]
        p3.build_jobs = _p3_jobs
        self.panels[3] = p3

        # Tool 4: Merge Audio
        p4 = _BaseToolPanel(
            self, "merge_audio",
            extensions=media_tools.AUDIO_EXTENSIONS,
            drop_icon="merge",
            drop_title="Birleştirilecek ses dosyalarını sırayla ekleyin",
            drop_subtitle="Farklı biçimler ve örnekleme hızları otomatik eşitlenir",
            multi_file=True,
        )
        p4.btn_up = ActionButton(t("Yukarı"), variant="secondary", size="small", icon_name="chevron-up")
        p4._bind(p4.btn_up.setText, "Yukarı")
        p4.btn_down = ActionButton(t("Aşağı"), variant="secondary", size="small", icon_name="chevron-down")
        p4._bind(p4.btn_down.setText, "Aşağı")
        p4._list_actions.insertWidget(0, p4.btn_up)
        p4._list_actions.insertWidget(1, p4.btn_down)
        p4.btn_up.clicked.connect(lambda: self._move_item(p4.file_list, -1))
        p4.btn_down.clicked.connect(lambda: self._move_item(p4.file_list, 1))
        p4._bind_card(p4.left_card, "Birleştirme Ayarları", "Parçalar arası sessizlik ve çıktı biçimi.")
        p4._bind_card(p4.right_card, "Çıktı Klasörü", "Birleştirilen tek dosyanın kaydedileceği yer.")
        p4.gap_spin = QDoubleSpinBox()
        p4.gap_spin.setRange(0.0, 5.0)
        p4.gap_spin.setSingleStep(0.1)
        p4.gap_spin.setValue(0.3)
        p4.gap_spin.setSuffix(t(" sn"))
        p4.fmt_combo = _make_format_combo(("wav", "mp3", "opus", "flac"))
        p4.left_card.content_layout.addWidget(QLabel(t("Ara sessizlik:")))
        p4.left_card.content_layout.addWidget(p4.gap_spin)
        p4.left_card.content_layout.addWidget(p4.fmt_combo)
        p4._add_output_dir_row(p4.right_card)

        def _p4_jobs():
            paths = p4.file_paths()
            if len(paths) < 2:
                return []
            gap = p4.gap_spin.value()
            fmt = p4.fmt_combo.currentData()
            odir = p4.output_dir()
            return [(t("Birleştiriliyor"), lambda: media_tools.merge_audio_files(paths, gap_seconds=gap, output_format=fmt, output_dir=odir))]
        p4.build_jobs = _p4_jobs
        self.panels[4] = p4

        # Tool 5: Enhance & Normalize
        p5 = _BaseToolPanel(
            self, "enhance_audio",
            extensions=media_tools.AUDIO_EXTENSIONS,
            drop_icon="enhance",
            drop_title="İyileştirilecek ses dosyalarını ekleyin",
            drop_subtitle="EBU R128 seviye dengeleme, dip gürültüsü azaltma ve sessizlik temizliği",
            multi_file=True,
        )
        p5._bind_card(p5.left_card, "İyileştirme Filtreleri", "Uygulanacak işlemleri seçin.")
        p5._bind_card(p5.right_card, "Biçim & Çıktı", "Çıktı formatı ve kayıt klasörü.")
        p5.norm_cb = QCheckBox(t("Seviye Dengele (EBU R128)"))
        p5.norm_cb.setChecked(True)
        p5._bind(p5.norm_cb.setText, "Seviye Dengele (EBU R128)")
        p5.denoise_cb = QCheckBox(t("Dip Gürültüsü Azalt"))
        p5.denoise_cb.setChecked(True)
        p5._bind(p5.denoise_cb.setText, "Dip Gürültüsü Azalt")
        p5.silence_cb = QCheckBox(t("Uzun Sessizlikleri Kısalt"))
        p5._bind(p5.silence_cb.setText, "Uzun Sessizlikleri Kısalt")
        p5.left_card.content_layout.addWidget(p5.norm_cb)
        p5.left_card.content_layout.addWidget(p5.denoise_cb)
        p5.left_card.content_layout.addWidget(p5.silence_cb)
        p5.fmt_combo = _make_format_combo(("wav", "mp3", "opus", "flac"))
        p5.right_card.content_layout.addWidget(p5.fmt_combo)
        p5._add_output_dir_row(p5.right_card)

        def _p5_jobs():
            n, d, s = p5.norm_cb.isChecked(), p5.denoise_cb.isChecked(), p5.silence_cb.isChecked()
            fmt = p5.fmt_combo.currentData()
            odir = p5.output_dir()
            return [
                (
                    Path(path).name,
                    lambda p=path: media_tools.enhance_audio(
                        p, normalize=n, denoise=d, trim_silence=s, output_format=fmt, output_dir=odir
                    ),
                )
                for path in p5.file_paths()
            ]
        p5.build_jobs = _p5_jobs
        self.panels[5] = p5

        # Tool 6: Speed & Tempo
        p6 = _BaseToolPanel(
            self, "tempo",
            extensions=media_tools.AUDIO_EXTENSIONS,
            drop_icon="speed",
            drop_title="Hızı değiştirilecek ses dosyalarını ekleyin",
            drop_subtitle="Ses tonu bozulmadan 0.5× – 2.0× arası tempo ayarı",
            multi_file=True,
        )
        p6._bind_card(p6.left_card, "Tempo & Hız", "Hız çarpanını seçin.")
        p6._bind_card(p6.right_card, "Biçim & Çıktı", "Çıktı formatı ve kayıt klasörü.")
        p6.speed_spin = QDoubleSpinBox()
        p6.speed_spin.setRange(0.5, 2.0)
        p6.speed_spin.setSingleStep(0.05)
        p6.speed_spin.setValue(1.25)
        p6.speed_spin.setSuffix("×")
        p6.left_card.content_layout.addWidget(p6.speed_spin)
        preset_row = QHBoxLayout()
        preset_row.setSpacing(4)
        for val in (0.75, 1.0, 1.25, 1.5, 2.0):
            pb = QPushButton(f"{val:g}×")
            pb.setProperty("modeTab", True)
            pb.clicked.connect(lambda _c=False, v=val: p6.speed_spin.setValue(v))
            preset_row.addWidget(pb)
        preset_row.addStretch(1)
        p6.left_card.content_layout.addLayout(preset_row)
        p6.fmt_combo = _make_format_combo(("mp3", "wav", "opus", "flac"))
        p6.right_card.content_layout.addWidget(p6.fmt_combo)
        p6._add_output_dir_row(p6.right_card)

        def _p6_jobs():
            spd = p6.speed_spin.value()
            fmt = p6.fmt_combo.currentData()
            odir = p6.output_dir()
            return [
                (
                    Path(path).name,
                    lambda p=path: media_tools.change_audio_tempo(
                        p, speed=spd, output_format=fmt, output_dir=odir
                    ),
                )
                for path in p6.file_paths()
            ]
        p6.build_jobs = _p6_jobs
        self.panels[6] = p6

        # Tool 7: Video Dubbing & Subtitles
        p7 = _BaseToolPanel(
            self, "mux_video",
            extensions=media_tools.VIDEO_EXTENSIONS,
            drop_icon="subtitles",
            drop_title="Kaynak video dosyasını buraya sürükleyin veya seçin",
            drop_subtitle="Videoya kalite kaybı olmadan yeni ses (dublaj) veya .srt/.vtt altyazı gömün",
            multi_file=False,
        )
        p7._bind_card(p7.left_card, "Ses & Altyazı Katmanları", "Eklenecek yeni ses veya altyazı dosyasını seçin.")
        p7._bind_card(p7.right_card, "Seçenekler & Çıktı", "Ses karıştırma ve kayıt klasörü.")
        p7.audio_edit = QLineEdit()
        p7.audio_edit.setPlaceholderText(t("Yeni ses dosyası (isteğe bağlı)"))
        p7.audio_edit.setReadOnly(True)
        btn_a = ActionButton(t("Ses Seç"), variant="secondary", size="small", icon_name="file-audio")
        p7._bind(btn_a.setText, "Ses Seç")
        btn_a.clicked.connect(lambda: self._pick_into(p7.audio_edit, media_tools.AUDIO_EXTENSIONS))
        arow = QHBoxLayout()
        arow.addWidget(p7.audio_edit, stretch=1)
        arow.addWidget(btn_a)
        p7.left_card.content_layout.addLayout(arow)

        p7.sub_edit = QLineEdit()
        p7.sub_edit.setPlaceholderText(t("Altyazı dosyası .srt / .vtt (isteğe bağlı)"))
        p7.sub_edit.setReadOnly(True)
        btn_s = ActionButton(t("Altyazı Seç"), variant="secondary", size="small", icon_name="subtitles")
        p7._bind(btn_s.setText, "Altyazı Seç")
        btn_s.clicked.connect(lambda: self._pick_into(p7.sub_edit, media_tools.SUBTITLE_EXTENSIONS))
        srow = QHBoxLayout()
        srow.addWidget(p7.sub_edit, stretch=1)
        srow.addWidget(btn_s)
        p7.left_card.content_layout.addLayout(srow)

        p7.replace_cb = QCheckBox(t("Mevcut video sesini değiştir"))
        p7.replace_cb.setChecked(True)
        p7._bind(p7.replace_cb.setText, "Mevcut video sesini değiştir")
        p7.right_card.content_layout.addWidget(p7.replace_cb)
        p7._add_output_dir_row(p7.right_card)

        def _p7_jobs():
            vpaths = p7.file_paths()
            if not vpaths:
                return []
            apath = p7.audio_edit.text().strip() or None
            spath = p7.sub_edit.text().strip() or None
            if not apath and not spath:
                return []
            rep = p7.replace_cb.isChecked()
            odir = p7.output_dir()
            return [(Path(vpaths[0]).name, lambda: media_tools.mux_video_media(vpaths[0], audio_path=apath, subtitle_path=spath, replace_audio=rep, output_dir=odir))]
        p7.build_jobs = _p7_jobs
        self.panels[7] = p7

    def _pick_into(self, line_edit: QLineEdit, exts: tuple[str, ...]) -> None:
        ext_filter = " ".join(f"*{e}" for e in exts)
        path, _ = QFileDialog.getOpenFileName(
            self, t("Dosya Seç"), "", f"{t('Desteklenen dosyalar')} ({ext_filter});;All (*.*)"
        )
        if path:
            line_edit.setText(path)

    @staticmethod
    def _move_item(lw: QListWidget, delta: int) -> None:
        row = lw.currentRow()
        if row < 0:
            return
        target = row + delta
        if 0 <= target < lw.count():
            item = lw.takeItem(row)
            lw.insertItem(target, item)
            lw.setCurrentRow(target)

    def panel(self, index: int) -> _BaseToolPanel | None:
        return self.panels.get(index)

    def is_running(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def stop(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(2000)

    def retranslate(self) -> None:
        for p in self.panels.values():
            p.retranslate()
        p3 = self.panels.get(3)
        if p3 is not None:
            p3.mode_combo.setItemText(0, t("Aralık Kırp"))
            p3.mode_combo.setItemText(1, t("Parçalara Böl"))
        p7 = self.panels.get(7)
        if p7 is not None:
            p7.audio_edit.setPlaceholderText(t("Yeni ses dosyası (isteğe bağlı)"))
            p7.sub_edit.setPlaceholderText(t("Altyazı dosyası .srt / .vtt (isteğe bağlı)"))

    def start_tool(self, index: int) -> None:
        panel = self.panels.get(index)
        if panel is None:
            return
        if self.is_running():
            QMessageBox.information(self, t("İşlem sürüyor"), t("Devam eden işlem bitmeden yenisi başlatılamaz."))
            return
        if not media_tools.ffmpeg_available():
            QMessageBox.warning(self, t("FFmpeg bulunamadı"), t("Bu araç için FFmpeg gereklidir."))
            return
        jobs = panel.build_jobs()
        if not jobs:
            QMessageBox.information(self, t("Eksik dosya"), t("Önce gerekli kaynak dosyaları ekleyin."))
            return
        self._active_panel = panel
        panel.set_busy(True)
        self.busy_changed.emit(True)
        self.status_message.emit(t("İşlem başlatıldı…"))

        worker = MediaToolWorker(jobs, parent=self)
        worker.progress.connect(lambda c, tot, lbl: self.status_message.emit(f"[{c}/{tot}] {lbl}"))
        worker.item_done.connect(self._on_item_done)
        worker.all_finished.connect(self._on_all_finished)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()

    def _on_item_done(self, result) -> None:
        if self._active_panel is not None:
            self._active_panel.add_result(result)
            if (
                result.ok
                and result.tool == "extract_audio"
                and result.output_path is not None
                and getattr(self._active_panel, "auto_stt_cb", None) is not None
                and self._active_panel.auto_stt_cb.isChecked()
            ):
                self._active_panel.auto_stt_cb.setChecked(False)
                self.send_to_stt_requested.emit(str(result.output_path))

    def _on_all_finished(self) -> None:
        if self._active_panel is not None:
            self._active_panel.set_busy(False)
        self.busy_changed.emit(False)
        self.status_message.emit(t("Araç işlemi tamamlandı."))

    def _on_failed(self, msg: str) -> None:
        if self._active_panel is not None:
            self._active_panel.set_busy(False)
        self.busy_changed.emit(False)
        self.status_message.emit(t("Araç işlemi başarısız: {msg}", msg=msg))

    def _on_worker_finished(self) -> None:
        worker = self.sender()
        if self._worker is worker:
            self._worker = None
        if worker is not None:
            worker.deleteLater()
