"""
Voxora Studio - PyQt6 ana pencere.

Sade akış:
  - Metni yaz / panodan yapıştır
  - Üret
  - Çal / durdur / WAV-MP3 kaydet
  - Ayarlar ve ses örneği
  - Çıktı geçmişi

Dialog'lar `dialogs.py`, arka plan iş parçacıkları `workers.py`, sabitler
`constants.py` üzerinden gelir. Bu dosya yalnızca orkestrasyon ve UI kurulumu
içerir.
"""
from __future__ import annotations
from i18n import t, set_language as ui_set_language, language as ui_language, LANGUAGES as UI_LANGUAGES

import gc
import logging
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

import numpy as np
import soundfile as sf
from PyQt6.QtCore import QEasingCurve, QMetaObject, QPropertyAnimation, QSize, QThread, QTimer, QTranslator, Qt, pyqtSlot
from PyQt6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QStackedWidget,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import audio_player
import audio_compressor
from app_state import load_history, load_settings, save_history, save_settings
import chunker
from config import (
    DEFAULT_ENGINE,
    DEFAULT_MP3_BITRATE,
    DEFAULT_OPUS_BITRATE,
    DEFAULT_OUTPUT_FORMAT,
    OUTPUT_FORMAT_EXTENSIONS,
    OUTPUT_FORMAT_MP3,
    OUTPUT_FORMAT_OPUS,
    OUTPUT_FORMAT_WAV,
    VALID_OUTPUT_FORMATS,
)
from file_utils import safe_filename_from_text, safe_remove_to_trash, trash_available, unique_path

from .constants import (
    CONFIRM_CHUNK_COUNT,
    LANGUAGE_SAMPLES,
    LANGUAGES,
    OUTPUT_FORMAT_HELP,
    OUTPUT_FORMAT_OPTIONS,
    PRESETS,
    WARN_CHUNK_COUNT,
    format_label,
    quality_options_for,
)
from . import engines as engine_registry
from . import stt_engines as stt_registry
from .branding import BRAND_PRIMARY, BRAND_SECONDARY, DISPLAY_NAME, __version__
from .dialogs import ModelLoadDialog, SynthesisDialog, TranscribeDialog, VoiceGuideDialog
from .icons import navigation_icon
from .theme import (
    application_icon,
    apply_application_theme,
    mark_muted,
    theme_tokens,
)
from app.widgets import (
    ActionButton,
    ActivityProgressBar,
    FileDropZone,
    FormatTile,
    PageHeader,
    SaveBanner,
    SectionCard,
    StatusPill,
    WaveformView,
)
from .tools_studio import TOOL_ACTION_SPECS, ToolsStudioHost
from .workers import CompressWorker, EngineLoader, SttModelInstallWorker, SynthWorker, TranscribeWorker, UpdateWorker

__all__ = ["MainWindow", "estimate_duration_range", "trim_leading_silence", "queue_split_lines", "apply_theme"]

log = logging.getLogger(__name__)


def estimate_duration_range(
    words: int, parts: int, speed: float, pause: float
) -> tuple[int, int]:
    """Saf süre tahmini (spinbox'sız, unit test edilebilir).

    Args:
        words: Kelime sayısı.
        parts: Chunk sayısı.
        speed: Konuşma hızı çarpanı (0.60-1.60).
        pause: Chunk arası duraklama (saniye).

    Returns:
        (min_saniye, max_saniye) tahmini aralığı.
    """
    if words <= 0:
        return 0, 0
    safe_speed = max(float(speed), 0.01)
    raw_min = words / 170 * 60
    raw_max = words / 130 * 60
    adj_min = raw_min / safe_speed
    adj_max = raw_max / safe_speed
    n_pauses = max(0, parts - 1)
    final_min = adj_min
    final_max = adj_max + n_pauses * float(pause)
    return max(1, round(final_min)), max(1, round(final_max))


def trim_leading_silence(
    wav: np.ndarray,
    sr: int,
    threshold: float = 0.005,
    max_trim_ms: int = 500,
    pre_buffer_ms: int = 20,
) -> np.ndarray:
    """Sentez çıktısının başındaki sessiz kısmı kırp.

    Mutlak genlik eşiği yöntemiyle ilk sesli örneği bulur ve öncesini atar.
    Maks. ``max_trim_ms`` kırpılır; kırpma noktasından ``pre_buffer_ms`` kadar
    önce tutulur (atak geçişini yumuşatır). Tüm koşullar koruyucu: girdi
    zayıfsa (sr <= 0, boş, hepsi sessiz) orijinali döner.

    Args:
        wav: float32 mono dizi.
        sr: Sample rate (Hz).
        threshold: Genlik eşiği (0.0-1.0 normalize).
        max_trim_ms: Bu kadar ms'den fazla kırpma; üstü sınır.
        pre_buffer_ms: Kırpma noktası öncesi korunacak tampon (ms).

    Returns:
        Kırpılmış dizi (veya koşulsuz orijinal). dtype korunur.
    """
    # The single authority applies in tts_engine; the legacy name is kept here.
    from tts_engine import trim_leading_silence as _trim

    return _trim(
        wav,
        sr,
        threshold=threshold,
        max_trim_ms=max_trim_ms,
        pre_buffer_ms=pre_buffer_ms,
    )


def queue_split_lines(text: str) -> list[str]:
    """Çok satırlı metni dolu satırlara böler (boş olmayan, trim'li)."""
    return [line.strip() for line in text.splitlines() if line.strip()]


def format_bytes(count: int) -> str:
    """Format bytes in a human-readable string matching the active UI locale."""
    sep = "," if ui_language() == "tr" else "."
    if count < 1024:
        return f"{count} B"
    if count < 1024 ** 2:
        return f"{count / 1024:.0f} KB"
    if count < 1024 ** 3:
        return f"{count / 1024 ** 2:.1f} MB".replace(".", sep)
    return f"{count / 1024 ** 3:.2f} GB".replace(".", sep)


def _as_mono(audio) -> np.ndarray:
    """Ses verisini float32 mono numpy dizisine çevir (torch tensörü de olur)."""
    if hasattr(audio, "detach"):
        audio = audio.detach().cpu().numpy()
    data = np.asarray(audio, dtype=np.float32)
    return data.reshape(-1) if data.ndim > 1 else data


def _dir_size(root: Path) -> int:
    """Klasörün toplam bayt boyutu (alt klasörler dahil).

    ``Path.rglob("*")`` 22 000 dosyalık bir motor klasöründe 1,4 s sürüyordu:
    her dosya için ayrı ``is_file()`` + ``stat()`` çağrısı ve Path nesnesi
    üretimi var. ``os.scandir`` aynı toplamı 30 ms'de veriyor (ölçüm:
    chatterbox site-packages boyutu). Modeller sekmesi her kurulum/kaldırma
    sonrası bu etiketi yeniliyor, bu yüzden fark kullanıcıya yansıyor.
    Sembolik bağlantılar izlenmez: döngü riski yok, çift sayım olmaz.
    """
    total = 0
    stack = [str(root)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _saved_float(settings: dict, key: str, default: float) -> float:
    """Ayar dosyasından sayısal değer oku; bozuk/eksik değerde varsayılana düş.

    Ayar dosyası elle düzenlenebilir ve eski sürümler farklı tip yazmış olabilir.
    Doğrudan ``float(...)`` çağrısı bozuk tek bir alan yüzünden pencereyi hiç
    açılmaz hâle getiriyordu (``ValueError: could not convert string to float``).
    ``bool`` bilinçli olarak reddedilir: ``True`` sessizce 1,0 sn hız olurdu.
    """
    raw = settings.get(key, default)
    if raw is None or isinstance(raw, bool):
        return float(default)
    try:
        return float(raw)
    except (TypeError, ValueError):
        log.warning("Ayar değeri sayı değil, varsayılan kullanılıyor: %s=%r", key, raw)
        return float(default)


def history_delete_dialog_texts(trash_ok: bool) -> tuple[str, str]:
    """Silme diyaloğu metinleri (saf, test edilebilir).

    Returns:
        (bilgi_metni, sil_düğmesi_etiketi).
    """
    if trash_ok:
        return (
            t("Ses dosyalarını Geri Dönüşüm'e taşıyabilir veya sadece geçmiş listesinden kaldırabilirsin."),
            t("Geri Dönüşüm'e Taşı"),
        )
    return (
        t("Geri Dönüşüm kullanılamıyor (send2trash kurulu değil); dosyalar KALICI olarak silinir."),
        t("Kalıcı Sil"),
    )


def apply_theme(app, theme: str) -> str:
    """Qt temasını uygula: light / dark / system."""
    return apply_application_theme(app, theme)


_STANDARD_BUTTON_MAP = {
    "OK": "Tamam",
    "&OK": "Tamam",
    "Yes": "Evet",
    "&Yes": "Evet",
    "No": "Hayır",
    "&No": "Hayır",
    "Cancel": "İptal",
    "&Cancel": "İptal",
    "Close": "Kapat",
    "&Close": "Kapat",
}


class _VoxoraButtonTranslator(QTranslator):
    """Translate Qt's built-in QMessageBox / QDialogButtonBox buttons via i18n."""

    def translate(self, context, source_text, disambiguation=None, n=-1):
        if context in ("QPlatformTheme", "QDialogButtonBox", "QMessageBox"):
            key = _STANDARD_BUTTON_MAP.get(source_text or "")
            if key:
                return t(key)
        return ""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(DISPLAY_NAME)
        self.setWindowIcon(application_icon())
        self.resize(1080, 760)
        self.setMinimumSize(920, 640)

        self.engine = None
        self.last_wav = None
        self.last_sr = None
        self.last_output_path: str | None = None
        self.last_text: str = ""
        self.voice_prompt_path: str | None = None
        self.output_dir = self._default_output_dir()
        self.settings = load_settings()
        ui_set_language(self.settings.get("ui_language", "en"))
        app_inst = QApplication.instance()
        if app_inst is not None and not app_inst.property("_voxoraBtnTrInstalled"):
            self._btn_translator = _VoxoraButtonTranslator(app_inst)
            app_inst.installTranslator(self._btn_translator)
            app_inst.setProperty("_voxoraBtnTrInstalled", True)
        self.history = load_history()
        # Engine selection: "chatterbox" (default) or "ema"
        self._engine_name: str = DEFAULT_ENGINE
        self._engine_loading: bool = False
        # The Chatterbox language unselected while EMA is active is kept here.
        self._chatterbox_language_id: str = "tr"
        self._loader: QThread | None = None
        self._loader_seq: int = 0
        self._synth_worker: SynthWorker | None = None
        self._retiring_workers: list[QThread] = []
        self._synth_dialog: SynthesisDialog | None = None
        self._synth_cancel_requested = False
        self._history_query: str = ""  # History search filter
        self._history_kind_filter: str = "ALL"  # ALL | tts | stt
        self._queue: list[str] = []  # Batch production queue
        self._queue_total: int = 0
        self._queue_completed: int = 0
        self._voice_warning_dismissed: bool = False  # In-session: do not show the modal again
        self._queue_running: bool = False
        self._auto_play_after_synth: bool = False
        self.production_count: int = int(self.settings.get("production_count", 0))
        self._compress_files: list[str] = []
        self._compress_worker: CompressWorker | None = None
        self.compress_output_dir: str | None = self.settings.get("compress_output_dir") or None
        self._close_requested = False
        self._close_finalized = False
        # Output format/quality (Settings → Output); _load_saved_settings refreshes it.
        self._output_format = DEFAULT_OUTPUT_FORMAT
        self._quality_by_format = {
            OUTPUT_FORMAT_WAV: "",
            OUTPUT_FORMAT_MP3: DEFAULT_MP3_BITRATE,
            OUTPUT_FORMAT_OPUS: DEFAULT_OPUS_BITRATE,
        }
        self._settings_saved_on_close = False
        self._resolved_theme = "dark"
        self._page_transition = None
        self._model_worker = None
        self._model_download_queue: list[tuple[str, str]] = []
        self._active_model_download: tuple[str, str] | None = None
        self._stt_engine_name: str = stt_registry.DEFAULT_STT_ENGINE
        self._stt_audio_path: str | None = None
        self._stt_result = None
        self._stt_worker: TranscribeWorker | None = None
        self._stt_dialog: TranscribeDialog | None = None
        self._auto_scan_worker = None
        self._stt_timestamps_pref: bool = bool(self.settings.get("stt_timestamps", True))
        self._models_category: str = "TTS"
        self._models_lang_filter: str = "ALL"
        self._mic_recorder = None
        self._mic_timer = QTimer(self)
        self._mic_timer.setInterval(250)
        self._mic_timer.timeout.connect(self._update_mic_timer)
        self._first_run_dialog = None
        self._first_run_pending: bool = False
        self._model_dialog = None
        self._retired_loaders: list[QThread] = []
        self._update_worker: UpdateWorker | None = None
        self._update_manual = False
        self._update_info = None
        self._update_last_check = str(self.settings.get("update_last_check", "") or "")
        # Static text bindings refreshed live on language change: (setter, key, kwargs)
        self._tr_items: list[tuple] = []

        self._build_ui()
        self._load_saved_settings()
        # First launch: show the wizard when no downloadable engine is installed.
        try:
            from app import first_run

            self._first_run_pending = first_run.should_show()
        except Exception:
            self._first_run_pending = False
        QTimer.singleShot(0, self._maybe_show_first_run)
        # System tray icon: the t("Minimize to tray on close") preference drives this;
        # it is bound. Always created; unused when the preference is off.
        self._build_tray()
        self._refresh_history_list()
        self.update_text_info()
        self.update_settings_summary()
        self._init_engine_async()
        self._show_update_current()
        self._update_timer = QTimer(self)
        self._update_timer.setSingleShot(True)
        self._update_timer.timeout.connect(self._update_startup_check)
        self._update_timer.start(30_000)
        # First launch after an update: quietly clean old version folders.
        QTimer.singleShot(2_500, self._run_update_cleanup)
        # First launch: silently scan priority folders in the background for existing local models.
        self._auto_scan_timer = QTimer(self)
        self._auto_scan_timer.setSingleShot(True)
        self._auto_scan_timer.timeout.connect(self._maybe_start_initial_model_scan)
        self._auto_scan_timer.start(1_500)
        # First theme load: apply when set (comboBox triggers setCurrentIndex later)
        theme = self.settings.get("theme", "dark") if self.settings else "dark"
        self._resolved_theme = apply_theme(QApplication.instance(), theme)
        self._refresh_theme_icons()

    def _bind_card(self, card: SectionCard, title_key: str, subtitle_key: str = "") -> None:
        """Register a SectionCard heading/subtitle for live retranslation."""
        self._bind_text(card.set_title, title_key)
        if subtitle_key:
            self._bind_text(card.set_subtitle, subtitle_key)

    def _bind_text(self, setter, key: str, **kwargs) -> None:
        """Statik bir metni kaydet; dil değişince ``setter`` yeniden uygulanır.

        ``setter`` bir ``setText``/``setToolTip`` benzeri çağrılabilir olmalıdır.
        Metin anahtarı Türkçe tutulur, çeviri ``t()`` üzerinden gelir; böylece
        canlı dil değişiminde yeniden kurulum gerekmez.
        """
        self._tr_items.append((setter, key, kwargs))
        setter(t(key, **kwargs))

    def _render_stats_counter(self, text: str) -> None:
        """Ust sayaci guncel production_count ile yazar (canli dil icin)."""
        self.stats_label.setText(text.format(n=self.production_count))

    def _retranslate_ui(self) -> None:
        """Açık arayüzdeki kayıtlı statik metinleri seçili dile göre yenile."""
        for setter, key, kwargs in list(self._tr_items):
            try:
                setter(t(key, **kwargs))
            except RuntimeError:
                # C++ side deleted the widget: binding dead, skip quietly.
                continue
        if hasattr(self, "pages") and hasattr(self, "_page_meta"):
            idx = self.pages.currentIndex()
            if 0 <= idx < len(self._page_meta):
                title, subtitle = self._page_meta[idx]
                self.page_header.set_text(t(title), t(subtitle))
        if hasattr(self, "_tray_show_action") and self._tray_show_action is not None:
            self._tray_show_action.setText(t("Voxora Studio'yu göster"))
        if hasattr(self, "_tray_settings_action") and self._tray_settings_action is not None:
            self._tray_settings_action.setText(t("Ayarlar"))
        if hasattr(self, "_tray_quit_action") and self._tray_quit_action is not None:
            self._tray_quit_action.setText(t("Çıkış"))

    def _refresh_combo_texts(self) -> None:
        """Rebuild combo-box visible texts on language change (selection kept)."""
        pause = getattr(self, "pause_spin", None)
        if pause is not None:
            pause.setSuffix(t(" sn"))
        combo = getattr(self, "theme_combo", None)
        if combo is not None:
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(t("Karanlık"), "dark")
            combo.addItem(t("Açık"), "light")
            combo.addItem(t("Sistem"), "system")
            index = combo.findData(current)
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.blockSignals(False)
        combo = getattr(self, "preset_combo", None)
        if combo is not None:
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for preset_name in PRESETS:
                combo.addItem(t(preset_name), preset_name)
            index = combo.findData(current)
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.blockSignals(False)
        combo = getattr(self, "language_combo", None)
        if combo is not None:
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for code, name in LANGUAGES.items():
                combo.addItem(f"{t(name)} ({code})", code)
            index = combo.findData(current)
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.blockSignals(False)
        if hasattr(self, "engine_combo") or hasattr(self, "generate_engine_combo"):
            self._populate_engine_combo()
        if hasattr(self, "stt_engine_combo") or hasattr(self, "stt_generate_engine_combo"):
            self._populate_stt_engine_combo()
        self._set_button_tooltips()

    def _refresh_dynamic_texts(self) -> None:
        """Dile bağlı dinamik metinleri (özet, sayaç, kartlar) yeniden üret."""
        for name in (
            "_refresh_combo_texts",
            "_refresh_text_stats",
            "update_settings_summary",
            "update_text_info",
            "_refresh_models_page",
            "_refresh_models_disk_label",
            "_refresh_system_labels",
            "_refresh_queue_list",
            "_refresh_history_list",
            "_refresh_format_tiles",
            "_refresh_quality_options",
            "_refresh_output_dir_label",
            "_show_update_current",
        ):
            method = getattr(self, name, None)
            if callable(method):
                try:
                    method()
                except (RuntimeError, AttributeError, TypeError):
                    continue
        if hasattr(self, "activity_bar"):
            self.activity_bar.retranslate()
        if hasattr(self, "_tools_studio"):
            self._tools_studio.retranslate()
            for lbl, key in getattr(self, "_tool_group_labels", []):
                try:
                    lbl.setText(t(key))
                except RuntimeError:
                    continue
            self._sync_active_tool_action()
        if hasattr(self, "voice_card"):
            try:
                self._apply_engine_ui_state(self._engine_name)
            except (RuntimeError, AttributeError, TypeError):
                pass

    def _build_ui(self):
        central = QWidget()
        central.setObjectName("appShell")
        self.setCentralWidget(central)
        shell = QVBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # Top navigation bar: brand left, tabs beside it.
        self.topbar = QFrame()
        self.topbar.setObjectName("topNav")
        topbar_row = QHBoxLayout(self.topbar)
        topbar_row.setContentsMargins(16, 8, 16, 8)
        topbar_row.setSpacing(10)
        self.brand_logo = QLabel()
        self.brand_logo.setFixedSize(32, 32)
        self.brand_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.brand_logo.setPixmap(application_icon().pixmap(28, 28))
        self.brand_logo.setToolTip(DISPLAY_NAME)
        self.brand_text = QLabel()
        self.brand_text.setObjectName("brandTitle")
        self._update_brand_lockup()
        self.brand_version = QLabel(f"v{__version__}")
        self.brand_version.setObjectName("brandVersion")
        self.brand_version.setToolTip(t("{DISPLAY_NAME} sürümü: {__version__}", DISPLAY_NAME=DISPLAY_NAME, __version__=__version__))
        topbar_row.addWidget(self.brand_logo)
        topbar_row.addWidget(self.brand_text)
        topbar_row.addWidget(self.brand_version)
        topbar_row.addSpacing(8)

        nav_items = [
            ("Üretim", "generate", 0),
            ("Arşiv", "history", 1),
            ("Araçlar", "compress", 2),
            ("Modeller", "download", 3),
            ("Ayarlar", "settings", 4),
        ]
        self._nav_labels = [label for label, _, _ in nav_items]
        self._nav_icon_names = [icon_name for _, icon_name, _ in nav_items]
        self._nav_buttons = []
        for label, icon_name, index in nav_items:
            button = QPushButton(t(label))
            button.setIcon(navigation_icon(icon_name))
            button.setIconSize(QSize(17, 17))
            button.setProperty("topnav", True)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, i=index: self._switch_page(i))
            self._bind_text(button.setText, label)
            topbar_row.addWidget(button)
            self._nav_buttons.append(button)
        self._nav_buttons[0].setChecked(True)
        topbar_row.addStretch(1)
        self.stats_label = StatusPill("", "neutral")
        self._bind_text(
            self._render_stats_counter,
            "Toplam: {n} üretim",
        )
        topbar_row.addWidget(self.stats_label)
        shell.addWidget(self.topbar)

        content = QWidget()
        content.setObjectName("pageRoot")
        root = QVBoxLayout(content)
        root.setContentsMargins(24, 14, 24, 10)
        root.setSpacing(12)
        shell.addWidget(content, stretch=1)

        self.generate_engine_label = QLabel(t("Motor:"))
        mark_muted(self.generate_engine_label)
        self._bind_text(self.generate_engine_label.setText, "Motor:")
        self.generate_engine_combo = QComboBox()
        self.generate_engine_combo.setMinimumWidth(190)
        self.generate_engine_combo.setMaximumWidth(280)
        self.generate_engine_combo.currentIndexChanged.connect(self._on_generate_engine_changed)

        self.btn_generate = ActionButton(t("Ses Üret"), variant="primary", size="large", icon_name="generate")
        self._bind_text(self.btn_generate.setText, "Ses Üret")
        self.btn_generate.setMinimumWidth(154)

        self.stt_generate_engine_label = QLabel(t("STT Motor:"))
        mark_muted(self.stt_generate_engine_label)
        self._bind_text(self.stt_generate_engine_label.setText, "STT Motor:")
        self.stt_generate_engine_combo = QComboBox()
        self.stt_generate_engine_combo.setMinimumWidth(190)
        self.stt_generate_engine_combo.setMaximumWidth(280)
        self.stt_generate_engine_combo.currentIndexChanged.connect(self._on_stt_generate_engine_changed)
        self.btn_transcribe = ActionButton(t("Yazıya Çevir"), variant="primary", size="large", icon_name="microphone")
        self._bind_text(self.btn_transcribe.setText, "Yazıya Çevir")
        self.btn_transcribe.setMinimumWidth(154)
        self.btn_transcribe.clicked.connect(self.on_transcribe)

        self._prod_action_stack = QStackedWidget()
        self._prod_action_stack.setObjectName("prodActionStack")
        self._prod_action_stack.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        for p_widgets in (
            (self.generate_engine_label, self.generate_engine_combo, self.btn_generate),
            (self.stt_generate_engine_label, self.stt_generate_engine_combo, self.btn_transcribe),
        ):
            p_page = QWidget()
            p_layout = QHBoxLayout(p_page)
            p_layout.setContentsMargins(0, 0, 0, 0)
            p_layout.setSpacing(8)
            for pw in p_widgets:
                p_layout.addWidget(pw)
            self._prod_action_stack.addWidget(p_page)

        self.btn_compress_start = ActionButton(
            t("Sıkıştırmayı Başlat"), variant="primary", size="large", icon_name="compress"
        )
        self._bind_text(self.btn_compress_start.setText, "Sıkıştırmayı Başlat")
        self.btn_model_cancel = ActionButton(
            t("Durdur"), variant="secondary", size="large", icon_name="close"
        )
        self._bind_text(self.btn_model_cancel.setText, "Durdur")
        self.btn_model_cancel.setVisible(False)
        self.btn_model_cancel.clicked.connect(self.on_cancel_model_install)
        self.btn_settings_save = ActionButton(
            t("Kaydet"), variant="primary", size="large", icon_name="save"
        )
        self._bind_text(self.btn_settings_save.setText, "Kaydet")
        self.btn_settings_save.setMinimumWidth(116)
        self.btn_settings_save.clicked.connect(self.on_save_settings_clicked)
        self.save_banner = SaveBanner(self, anchor=self.btn_settings_save)

        self._page_action_stack = QStackedWidget()
        self._page_action_stack.setObjectName("pageActionStack")
        self._page_action_stack.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        page_actions = (
            (self._prod_action_stack,),
            (),
            (self.btn_compress_start,),
            (self.btn_model_cancel,),
            (self.btn_settings_save,),
        )
        for widgets in page_actions:
            action_page = QWidget()
            action_layout = QHBoxLayout(action_page)
            action_layout.setContentsMargins(0, 0, 0, 0)
            action_layout.setSpacing(8)
            action_layout.addStretch(1)
            for widget in widgets:
                action_layout.addWidget(widget)
            self._page_action_stack.addWidget(action_page)

        self._page_meta = (
            ("Ses Üretim Stüdyosu", "Metninizi doğal ve etkileyici bir sese dönüştürün"),
            ("Üretim Arşivi", "Seslerinizi bulun, dinleyin ve yeniden kullanın"),
            ("Araçlar", "Sıkıştırma ve sistem araçları tek merkezde"),
            ("Ses Modelleri", "Motorları indirin, kurun ve disk kullanımını yönetin"),
            ("Stüdyo Ayarları", "Ses, çıktı ve sistem tercihlerinizi yönetin"),
        )
        self.page_header = PageHeader(
            t(self._page_meta[0][0]), t(self._page_meta[0][1]), action=self._page_action_stack
        )
        root.addWidget(self.page_header)

        self.pages = QStackedWidget()
        self.pages.setObjectName("workspacePages")
        self.pages.addWidget(self._build_generate_page())
        self.pages.addWidget(self._build_history_page())
        self.pages.addWidget(self._build_compress_page())
        self.pages.addWidget(self._build_models_page())
        self.pages.addWidget(self._build_settings_page())
        root.addWidget(self.pages, stretch=1)

        status_bar = QFrame()
        status_bar.setObjectName("statusBar")
        status_bar_col = QVBoxLayout(status_bar)
        status_bar_col.setContentsMargins(14, 6, 14, 8)
        status_bar_col.setSpacing(6)
        self.activity_bar = ActivityProgressBar(status_bar)
        self.activity_bar.stop_requested.connect(self._on_activity_stop_requested)
        status_bar_col.addWidget(self.activity_bar)

        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(10)
        self.engine_status_pill = StatusPill(t("MOTOR"), "info")
        self.status_label = QLabel(t("Motor yükleniyor..."))
        self.status_label.setObjectName("statusMessage")
        self.status_label.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setMaximumWidth(180)
        status_row.addWidget(self.engine_status_pill)
        status_row.addWidget(self.status_label, stretch=1)
        status_row.addWidget(self.progress)
        status_bar_col.addLayout(status_row)
        root.addWidget(status_bar)

        self._connect_ui_signals()
        self._setup_shortcuts()
        self._set_button_tooltips()
        self._set_outputs_enabled(False)
        self._set_engine_actions_enabled(False)

    def _make_scroll_page(self, body: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(body)
        return scroll

    def _build_generate_page(self) -> QScrollArea:
        wrapper = QWidget()
        wrapper.setObjectName("pageBody")
        wrapper_col = QVBoxLayout(wrapper)
        wrapper_col.setContentsMargins(0, 0, 0, 8)
        wrapper_col.setSpacing(12)

        # Layout B: compact TTS <-> STT mode switch inside Production tab
        mode_row = QHBoxLayout()
        mode_frame = QFrame()
        mode_frame.setObjectName("modeSwitch")
        mode_layout = QHBoxLayout(mode_frame)
        mode_layout.setContentsMargins(4, 4, 4, 4)
        mode_layout.setSpacing(4)
        self._btn_mode_tts = QPushButton(t("Ses Üretimi (TTS)"))
        self._btn_mode_tts.setProperty("modeTab", True)
        self._btn_mode_tts.setCheckable(True)
        self._btn_mode_tts.setChecked(True)
        self._btn_mode_tts.clicked.connect(lambda: self._switch_production_mode(0))
        self._bind_text(self._btn_mode_tts.setText, "Ses Üretimi (TTS)")
        self._btn_mode_stt = QPushButton(t("Sesten Yazıya (STT)"))
        self._btn_mode_stt.setProperty("modeTab", True)
        self._btn_mode_stt.setCheckable(True)
        self._btn_mode_stt.clicked.connect(lambda: self._switch_production_mode(1))
        self._bind_text(self._btn_mode_stt.setText, "Sesten Yazıya (STT)")
        mode_layout.addWidget(self._btn_mode_tts)
        mode_layout.addWidget(self._btn_mode_stt)
        mode_row.addWidget(mode_frame)
        mode_row.addStretch(1)
        wrapper_col.addLayout(mode_row)

        self._prod_stack = QStackedWidget()
        body = QWidget()
        body.setObjectName("pageBody")
        main_layout = QHBoxLayout(body)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(14)

        # Left column: text studio (main focus)
        left_col = QVBoxLayout()
        left_col.setSpacing(14)
        editor_card = SectionCard(t("Metin"), t("Metni yazın ya da yapıştırın; üretim tek tıkla."))
        self._bind_card(editor_card, "Metin", "Metni yazın ya da yapıştırın; üretim tek tıkla.")
        editor_toolbar = QHBoxLayout()
        editor_toolbar.setSpacing(8)
        self.text_stats_label = QLabel(t("0 karakter • 0 kelime • 0 parça • ~0 sn"))
        self.text_stats_label.setObjectName("statusMessage")
        mark_muted(self.text_stats_label)
        self.settings_summary_label = QLabel(t("Türkçe • Anlatıcı • 0.90x • Varsayılan ses"))
        mark_muted(self.settings_summary_label)
        self.settings_summary_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.settings_summary_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.settings_summary_label.setMinimumWidth(0)
        self.settings_summary_label.setWordWrap(True)
        self.btn_paste = ActionButton(t("Yapıştır"), variant="ghost", size="small", icon_name="paste")
        self._bind_text(self.btn_paste.setText, "Yapıştır")
        self.btn_clean_text = ActionButton(t("Temizle"), variant="ghost", size="small", icon_name="clean")
        self._bind_text(self.btn_clean_text.setText, "Temizle")
        self.text_stats_label.setMinimumWidth(0)
        self.text_stats_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        editor_toolbar.addWidget(self.text_stats_label)
        editor_toolbar.addWidget(self.settings_summary_label, stretch=1)
        editor_toolbar.addWidget(self.btn_paste)
        editor_toolbar.addWidget(self.btn_clean_text)
        meta_strip = QFrame()
        meta_strip.setObjectName("metaStrip")
        meta_strip.setLayout(editor_toolbar)
        meta_strip.layout().setContentsMargins(10, 6, 10, 6)
        editor_card.content_layout.addWidget(meta_strip)
        self.text_edit = QTextEdit()
        self._bind_text(
            self.text_edit.setPlaceholderText,
            "Metni buraya yazın ya da Yapıştır ile panodan alın.\nHer dolu satır ayrı bir ses olarak üretilebilir.",
        )
        self.text_edit.setFont(QFont("Segoe UI", 11))
        editor_card.content_layout.addWidget(self.text_edit, stretch=1)
        left_col.addWidget(editor_card, stretch=3)

        queue_card = SectionCard(t("Toplu Üretim Kuyruğu"), t("Kuyruğa eklediğiniz her satır sırayla üretilir."))
        self._bind_card(queue_card, "Toplu Üretim Kuyruğu", "Kuyruğa eklediğiniz her satır sırayla üretilir.")
        queue_buttons = QHBoxLayout()
        queue_buttons.setSpacing(8)
        self.btn_queue_add = ActionButton(t("Metin Ekle"), variant="secondary", size="small", icon_name="add")
        self._bind_text(self.btn_queue_add.setText, "Metin Ekle")
        self.btn_queue_load = ActionButton(t("Dosyadan Yükle"), variant="secondary", size="small", icon_name="upload")
        self._bind_text(self.btn_queue_load.setText, "Dosyadan Yükle")
        self.btn_queue_run = ActionButton(t("Tümünü Üret"), variant="secondary", size="small", icon_name="queue")
        self._bind_text(self.btn_queue_run.setText, "Tümünü Üret")
        self.btn_queue_clear = ActionButton(t("Temizle"), variant="ghost", size="small", icon_name="delete")
        self._bind_text(self.btn_queue_clear.setText, "Temizle")
        for button in (self.btn_queue_add, self.btn_queue_load, self.btn_queue_run, self.btn_queue_clear):
            queue_buttons.addWidget(button)
        queue_buttons.addStretch(1)
        queue_card.content_layout.addLayout(queue_buttons)
        self.queue_list = QListWidget()
        self.queue_list.setMinimumHeight(90)
        queue_card.content_layout.addWidget(self.queue_list, stretch=1)
        left_col.addWidget(queue_card, stretch=1)

        # Right column: voice profile + result
        right_col = QVBoxLayout()
        right_col.setSpacing(14)
        voice_card = SectionCard(t("Ses Profili"), t("Referans ses yoksa varsayılan ses kullanılır."))
        self.voice_card = voice_card
        self.voice_label = QLabel(t("Ses örneği seçilmedi"))
        self.voice_label.setWordWrap(True)
        mark_muted(self.voice_label)
        voice_row = QHBoxLayout()
        voice_row.setSpacing(6)
        self.btn_select_voice = ActionButton(t("Seç"), variant="secondary", size="small", icon_name="microphone")
        self._bind_text(self.btn_select_voice.setText, "Seç")
        self.btn_select_voice.setToolTip(t("Referans ses örneği dosyası seç (Ctrl+Shift+V)"))
        self.btn_play_voice = ActionButton(t("Dinle"), variant="ghost", size="small", icon_name="play")
        self._bind_text(self.btn_play_voice.setText, "Dinle")
        self.btn_clear_voice = ActionButton(t("Kaldır"), variant="ghost", size="small", icon_name="close")
        self._bind_text(self.btn_clear_voice.setText, "Kaldır")
        self.btn_play_voice.setEnabled(False)
        self.btn_clear_voice.setEnabled(False)
        voice_row.addWidget(self.btn_select_voice)
        voice_row.addWidget(self.btn_play_voice)
        voice_row.addWidget(self.btn_clear_voice)
        voice_row.addStretch(1)
        self.btn_sample_voice_text = ActionButton(t("Rehber"), variant="ghost", size="small", icon_name="info")
        self._bind_text(self.btn_sample_voice_text.setText, "Rehber")
        voice_row.addWidget(self.btn_sample_voice_text)
        voice_card.content_layout.addWidget(self.voice_label)
        voice_card.content_layout.addLayout(voice_row)
        right_col.addWidget(voice_card)

        # Voice design exists only in VoxCPM2: voice from description, no reference voice.
        self.voice_design_card = SectionCard(
            t("Ses Tasarımı"),
            t("Referans ses olmadan, tarifle yeni bir ses üretin (yalnız VoxCPM2)."),
        )
        self._bind_card(
            self.voice_design_card,
            "Ses Tasarımı",
            "Referans ses olmadan, tarifle yeni bir ses üretin (yalnız VoxCPM2).",
        )
        design_row = QHBoxLayout()
        design_row.setSpacing(8)
        self.voice_design_edit = QLineEdit()
        self._bind_text(
            self.voice_design_edit.setPlaceholderText,
            "Örn: Genç bir kadın, sıcak ve sakin ton, hafif yavaş",
        )
        self.voice_design_edit.setToolTip(
            t("Yazdığınız tarif üretilen metnin başına parantez içinde eklenir.\n") +
            t("Cinsiyet, yaş, ton, duygu ve hız belirtebilirsiniz.")
        )
        design_row.addWidget(self.voice_design_edit, stretch=1)
        self.btn_design_clear = ActionButton(
            t("Temizle"), variant="ghost", size="small", icon_name="delete"
        )
        self._bind_text(self.btn_design_clear.setText, "Temizle")
        self.btn_design_clear.clicked.connect(self.voice_design_edit.clear)
        design_row.addWidget(self.btn_design_clear)
        self.voice_design_card.content_layout.addLayout(design_row)
        self.voice_design_card.setVisible(False)
        right_col.addWidget(self.voice_design_card)

        playback_card = SectionCard(t("Sonuç"), t("Üretim tamamlandığında ses burada görünür."))
        self._bind_card(playback_card, "Sonuç", "Üretim tamamlandığında ses burada görünür.")
        self.waveform_view = WaveformView()
        self.waveform_view.setMinimumHeight(70)
        playback_card.content_layout.addWidget(self.waveform_view)
        self.playback_hint = QLabel(t("Henüz ses üretilmedi."))
        self._bind_text(self.playback_hint.setText, "Henüz ses üretilmedi.")
        mark_muted(self.playback_hint)
        self.playback_hint.setWordWrap(True)
        playback_card.content_layout.addWidget(self.playback_hint)
        self.btn_play = ActionButton(t("Oynat"), variant="secondary", size="small", icon_name="play")
        self._bind_text(self.btn_play.setText, "Oynat")
        self.btn_stop = ActionButton(t("Durdur"), variant="ghost", size="small", icon_name="stop")
        self._bind_text(self.btn_stop.setText, "Durdur")
        self.btn_save_wav = ActionButton("WAV", variant="secondary", size="small", icon_name="save")
        self.btn_save_mp3 = ActionButton("MP3", variant="secondary", size="small", icon_name="download")
        playback_actions = QHBoxLayout()
        playback_actions.addWidget(self.btn_play)
        playback_actions.addWidget(self.btn_stop)
        playback_actions.addStretch(1)
        playback_actions.addWidget(self.btn_save_wav)
        playback_actions.addWidget(self.btn_save_mp3)
        playback_card.content_layout.addLayout(playback_actions)
        right_col.addWidget(playback_card)
        right_col.addStretch(1)

        main_layout.addLayout(left_col, stretch=5)
        main_layout.addLayout(right_col, stretch=2)
        self._prod_stack.addWidget(body)
        self._prod_stack.addWidget(self._build_stt_studio_panel())
        wrapper_col.addWidget(self._prod_stack, stretch=1)
        return self._make_scroll_page(wrapper)

    def _build_stt_studio_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("pageBody")
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # Left card: audio source & options
        source_card = SectionCard(
            t("Ses Kaynağı"),
            t("Ses veya video dosyasını seçin; yazıya dönüştürün."),
        )
        self._bind_card(
            source_card,
            "Ses Kaynağı",
            "Ses veya video dosyasını seçin; yazıya dönüştürün.",
        )
        self.stt_file_label = QLabel(t("Henüz ses dosyası seçilmedi."))
        self.stt_file_label.setWordWrap(True)
        mark_muted(self.stt_file_label)
        source_card.content_layout.addWidget(self.stt_file_label)

        file_row = QHBoxLayout()
        file_row.setSpacing(8)
        self.btn_stt_select_file = ActionButton(
            t("Dosya Seç"), variant="secondary", size="small", icon_name="folder"
        )
        self._bind_text(self.btn_stt_select_file.setText, "Dosya Seç")
        self.btn_stt_select_file.clicked.connect(self.on_stt_select_file)
        self.btn_stt_record = ActionButton(
            t("Mikrofondan Kaydet"), variant="secondary", size="small", icon_name="microphone"
        )
        self._bind_text(self.btn_stt_record.setText, "Mikrofondan Kaydet")
        self.btn_stt_record.clicked.connect(self.on_stt_toggle_record)
        self.stt_record_timer_label = QLabel("")
        self.stt_record_timer_label.setObjectName("modelMeta")
        file_row.addWidget(self.btn_stt_select_file)
        file_row.addWidget(self.btn_stt_record)
        file_row.addWidget(self.stt_record_timer_label)
        file_row.addStretch(1)
        source_card.content_layout.addLayout(file_row)

        lang_row = QHBoxLayout()
        lang_row.setSpacing(8)
        stt_lang_lbl = QLabel(t("Konuşma dili"))
        self._bind_text(stt_lang_lbl.setText, "Konuşma dili")
        self.stt_live_lang_combo = QComboBox()
        for code, name in (
            ("auto", "Otomatik algıla"),
            ("tr", "Türkçe"),
            ("en", "İngilizce"),
            ("de", "Almanca"),
            ("fr", "Fransızca"),
            ("es", "İspanyolca"),
            ("it", "İtalyanca"),
            ("pt", "Portekizce"),
            ("ru", "Rusça"),
            ("ar", "Arapça"),
        ):
            self.stt_live_lang_combo.addItem(t(name) if code == "auto" else f"{t(name)} ({code})", code)
        self.stt_live_lang_combo.currentIndexChanged.connect(self._on_stt_live_lang_changed)
        lang_row.addWidget(stt_lang_lbl)
        lang_row.addWidget(self.stt_live_lang_combo, stretch=1)
        source_card.content_layout.addLayout(lang_row)

        ts_row = QHBoxLayout()
        ts_row.setSpacing(8)
        self.stt_live_timestamps_cb = QCheckBox(t("Zaman damgası ekle"))
        self._bind_text(self.stt_live_timestamps_cb.setText, "Zaman damgası ekle")
        self.stt_live_timestamps_cb.toggled.connect(self._on_stt_timestamps_toggled)
        self.stt_ts_status_pill = StatusPill(t("Açık"), "info")
        ts_row.addWidget(self.stt_live_timestamps_cb)
        ts_row.addStretch(1)
        ts_row.addWidget(self.stt_ts_status_pill)
        source_card.content_layout.addLayout(ts_row)
        source_card.content_layout.addStretch(1)

        # Right card: transcript output & TXT/SRT/VTT/JSON exports
        output_card = SectionCard(
            t("Çıktı Metni"),
            t("Dönüştürülen metin burada görünür; TXT, SRT, VTT veya JSON olarak kaydedin."),
        )
        self._bind_card(
            output_card,
            "Çıktı Metni",
            "Dönüştürülen metin burada görünür; TXT, SRT, VTT veya JSON olarak kaydedin.",
        )
        self.stt_output_edit = QTextEdit()
        self._bind_text(
            self.stt_output_edit.setPlaceholderText,
            "Dönüştürülen metin burada görünecek…",
        )
        self.stt_output_edit.setFont(QFont("Segoe UI", 10))
        output_card.content_layout.addWidget(self.stt_output_edit, stretch=1)

        export_row = QHBoxLayout()
        export_row.setSpacing(6)
        self.btn_stt_copy = ActionButton(t("Kopyala"), variant="secondary", size="small", icon_name="paste")
        self._bind_text(self.btn_stt_copy.setText, "Kopyala")
        self.btn_stt_copy.clicked.connect(self.on_stt_copy)
        self.btn_stt_save_txt = ActionButton("TXT", variant="secondary", size="small", icon_name="save")
        self.btn_stt_save_txt.clicked.connect(lambda: self.on_stt_save("txt"))
        self.btn_stt_save_srt = ActionButton("SRT", variant="secondary", size="small", icon_name="save")
        self.btn_stt_save_srt.clicked.connect(lambda: self.on_stt_save("srt"))
        self.btn_stt_save_vtt = ActionButton("VTT", variant="secondary", size="small", icon_name="save")
        self.btn_stt_save_vtt.clicked.connect(lambda: self.on_stt_save("vtt"))
        self.btn_stt_save_json = ActionButton("JSON", variant="secondary", size="small", icon_name="save")
        self.btn_stt_save_json.clicked.connect(lambda: self.on_stt_save("json"))
        self.btn_stt_save_srt.setEnabled(False)
        self.btn_stt_save_vtt.setEnabled(False)
        export_row.addWidget(self.btn_stt_copy)
        export_row.addStretch(1)
        for btn in (self.btn_stt_save_txt, self.btn_stt_save_srt, self.btn_stt_save_vtt, self.btn_stt_save_json):
            export_row.addWidget(btn)
        output_card.content_layout.addLayout(export_row)

        layout.addWidget(source_card, stretch=2)
        layout.addWidget(output_card, stretch=5)
        return panel

    def _switch_production_mode(self, index: int) -> None:
        if not hasattr(self, "_prod_stack"):
            return
        idx = 1 if index == 1 else 0
        self._prod_stack.setCurrentIndex(idx)
        if hasattr(self, "_prod_action_stack"):
            self._prod_action_stack.setCurrentIndex(idx)
        self._btn_mode_tts.setChecked(idx == 0)
        self._btn_mode_stt.setChecked(idx == 1)
        if idx == 1:
            self._apply_stt_engine_ui_state(self._stt_engine_name)

    def _build_settings_page(self) -> QScrollArea:
        """Ayarlar A: sol kategori menüsü + tek kategori kartı sağda."""
        settings_tab = QWidget()
        settings_tab.setObjectName("pageBody")
        settings_layout = QHBoxLayout(settings_tab)
        settings_layout.setContentsMargins(0, 0, 0, 8)
        settings_layout.setSpacing(14)

        cat_card = SectionCard(t("Kategoriler"), t("Ayar grubunu seçin."))
        self._bind_card(cat_card, "Kategoriler", "Ayar grubunu seçin.")
        cat_list = QVBoxLayout()
        cat_list.setSpacing(6)
        self._settings_cat_buttons = []
        cat_items = [
            ("Ses", "sliders", 0),
            ("Sesten Yazıya", "microphone", 1),
            ("Çıktı", "folder", 2),
            ("Görünüm", "settings", 3),
            ("Güncelleme", "upload", 4),
            ("Sistem Bilgisi", "info", 5),
        ]
        self._settings_cat_icon_names = [icon_name for _, icon_name, _ in cat_items]
        for label, icon_name, index in cat_items:
            button = QPushButton(t(label))
            button.setIcon(navigation_icon(icon_name))
            button.setIconSize(QSize(17, 17))
            button.setProperty("subnav", True)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, i=index: self._switch_settings_cat(i))
            self._bind_text(button.setText, label)
            cat_list.addWidget(button)
            self._settings_cat_buttons.append(button)
        self._settings_cat_buttons[0].setChecked(True)
        cat_card.content_layout.addLayout(cat_list)
        cat_card.setMinimumWidth(220)
        cat_card.setMaximumWidth(250)
        cat_card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        cat_card.setObjectName("subNavPanel")
        settings_layout.addWidget(cat_card, 0, Qt.AlignmentFlag.AlignTop)

        self._settings_stack = QStackedWidget()

        # Kategori 0: Ses
        voice_panel = QWidget()
        voice_col = QVBoxLayout(voice_panel)
        voice_col.setContentsMargins(0, 0, 0, 0)
        voice_col.setSpacing(14)
        settings_card = SectionCard(t("Ses Ayarları"), t("Ses motorunu seçin; profil veya ayrıntılı ayarla üretim karakterini belirleyin."))
        self._bind_card(
            settings_card,
            "Ses Ayarları",
            "Ses motorunu seçin; profil veya ayrıntılı ayarla üretim karakterini belirleyin.",
        )
        settings_panel = QWidget()
        settings_grid = QGridLayout(settings_panel)
        settings_grid.setContentsMargins(0, 0, 0, 0)
        settings_grid.setHorizontalSpacing(14)
        settings_grid.setVerticalSpacing(12)

        self.engine_combo = QComboBox()
        # The engine list comes from the app.engines registry; an engine unfit for the hardware
        # visible in the list but not selectable (disabled item + reason in tooltip).
        self._populate_engine_combo()
        self.engine_combo.currentIndexChanged.connect(self._on_engine_changed)

        self.preset_combo = QComboBox()
        for preset_name in PRESETS:
            self.preset_combo.addItem(t(preset_name), preset_name)
        narrator_index = self.preset_combo.findData("Anlatıcı")
        if narrator_index >= 0:
            self.preset_combo.setCurrentIndex(narrator_index)
        self.btn_apply_preset = ActionButton(t("Uygula"), variant="secondary", size="small", icon_name="check")
        self._bind_text(self.btn_apply_preset.setText, "Uygula")
        self.btn_apply_preset.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        self.language_combo = QComboBox()
        for code, name in LANGUAGES.items():
            self.language_combo.addItem(f"{t(name)} ({code})", code)
        self.language_combo.setCurrentIndex(self.language_combo.findData("tr"))
        self.language_combo.currentIndexChanged.connect(self._update_language_tooltip)
        self._update_language_tooltip()

        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setRange(0.60, 1.60)
        self.speed_spin.setSingleStep(0.05)
        self.speed_spin.setValue(0.90)
        self.speed_spin.setSuffix("x")

        self.exaggeration_spin = QDoubleSpinBox()
        self.exaggeration_spin.setRange(0.10, 1.50)
        self.exaggeration_spin.setSingleStep(0.05)
        self.exaggeration_spin.setValue(0.40)

        self.cfg_spin = QDoubleSpinBox()
        self.cfg_spin.setRange(0.10, 1.50)
        self.cfg_spin.setSingleStep(0.05)
        self.cfg_spin.setValue(0.45)

        self.temperature_spin = QDoubleSpinBox()
        self.temperature_spin.setRange(0.10, 1.50)
        self.temperature_spin.setSingleStep(0.05)
        self.temperature_spin.setValue(0.30)

        self.repetition_spin = QDoubleSpinBox()
        self.repetition_spin.setRange(1.00, 3.00)
        self.repetition_spin.setSingleStep(0.10)
        self.repetition_spin.setValue(1.80)

        self.pause_spin = QDoubleSpinBox()
        self.pause_spin.setRange(0.00, 2.00)
        self.pause_spin.setSingleStep(0.05)
        self.pause_spin.setDecimals(2)
        self.pause_spin.setValue(0.35)
        self.pause_spin.setSuffix(t(" sn"))

        lbl_engine_lbl = QLabel()
        self._bind_text(lbl_engine_lbl.setText, "Ses motoru")
        settings_grid.addWidget(lbl_engine_lbl, 0, 0)
        settings_grid.addWidget(self.engine_combo, 0, 1)
        lbl_hazır_ayar_lbl = QLabel()
        self._bind_text(lbl_hazır_ayar_lbl.setText, "Hazır ayar")
        settings_grid.addWidget(lbl_hazır_ayar_lbl, 1, 0)
        settings_grid.addWidget(self.preset_combo, 1, 1)
        settings_grid.addWidget(self.btn_apply_preset, 1, 2, alignment=Qt.AlignmentFlag.AlignLeft)
        lbl_dil_lbl = QLabel()
        self._bind_text(lbl_dil_lbl.setText, "Dil")
        settings_grid.addWidget(lbl_dil_lbl, 2, 0)
        settings_grid.addWidget(self.language_combo, 2, 1)
        lbl_hız_lbl = QLabel()
        self._bind_text(lbl_hız_lbl.setText, "Hız")
        settings_grid.addWidget(lbl_hız_lbl, 2, 2)
        settings_grid.addWidget(self.speed_spin, 2, 3)
        lbl_i_fade_lbl = QLabel()
        self._bind_text(lbl_i_fade_lbl.setText, "İfade")
        settings_grid.addWidget(lbl_i_fade_lbl, 3, 0)
        settings_grid.addWidget(self.exaggeration_spin, 3, 1)
        lbl_cfg_lbl = QLabel()
        self._bind_text(lbl_cfg_lbl.setText, "Netlik")
        settings_grid.addWidget(lbl_cfg_lbl, 3, 2)
        settings_grid.addWidget(self.cfg_spin, 3, 3)
        lbl_yaratıcılık_lbl = QLabel()
        self._bind_text(lbl_yaratıcılık_lbl.setText, "Yaratıcılık")
        settings_grid.addWidget(lbl_yaratıcılık_lbl, 4, 0)
        settings_grid.addWidget(self.temperature_spin, 4, 1)
        lbl_rep_lbl = QLabel()
        self._bind_text(lbl_rep_lbl.setText, "Tekrar azaltma")
        settings_grid.addWidget(lbl_rep_lbl, 4, 2)
        settings_grid.addWidget(self.repetition_spin, 4, 3)
        lbl_pause_lbl = QLabel()
        self._bind_text(lbl_pause_lbl.setText, "Duraklama")
        settings_grid.addWidget(lbl_pause_lbl, 5, 0)
        settings_grid.addWidget(self.pause_spin, 5, 1)
        settings_grid.setColumnStretch(1, 1)
        settings_grid.setColumnStretch(3, 1)
        settings_card.content_layout.addWidget(settings_panel)
        voice_col.addWidget(settings_card)
        voice_col.addStretch(1)
        self._settings_stack.addWidget(voice_panel)

        # Kategori 1: Sesten Yazıya (STT)
        stt_panel = QWidget()
        stt_col = QVBoxLayout(stt_panel)
        stt_col.setContentsMargins(0, 0, 0, 0)
        stt_col.setSpacing(14)
        stt_settings_card = SectionCard(
            t("Sesten Yazıya (STT) Ayarları"),
            t("Varsayılan modeli, konuşma dilini ve zaman damgalı çıktı tercihini belirleyin."),
        )
        self._bind_card(
            stt_settings_card,
            "Sesten Yazıya (STT) Ayarları",
            "Varsayılan modeli, konuşma dilini ve zaman damgalı çıktı tercihini belirleyin.",
        )
        stt_grid = QGridLayout()
        stt_grid.setContentsMargins(0, 0, 0, 0)
        stt_grid.setHorizontalSpacing(14)
        stt_grid.setVerticalSpacing(12)

        lbl_stt_engine = QLabel()
        self._bind_text(lbl_stt_engine.setText, "STT modeli")
        self.stt_engine_combo = QComboBox()
        self._populate_stt_engine_combo()
        self.stt_engine_combo.currentIndexChanged.connect(self._on_stt_engine_changed)

        lbl_stt_lang = QLabel()
        self._bind_text(lbl_stt_lang.setText, "Konuşma dili")
        self.stt_language_combo = QComboBox()
        for code, name in (
            ("auto", "Otomatik algıla"),
            ("tr", "Türkçe"),
            ("en", "İngilizce"),
            ("de", "Almanca"),
            ("fr", "Fransızca"),
            ("es", "İspanyolca"),
            ("it", "İtalyanca"),
            ("pt", "Portekizce"),
            ("ru", "Rusça"),
            ("ar", "Arapça"),
        ):
            self.stt_language_combo.addItem(t(name) if code == "auto" else f"{t(name)} ({code})", code)
        self.stt_language_combo.currentIndexChanged.connect(self._on_stt_settings_lang_changed)

        lbl_stt_fmt = QLabel()
        self._bind_text(lbl_stt_fmt.setText, "Varsayılan çıktı")
        self.stt_format_combo = QComboBox()
        for fmt_key, fmt_label in (
            ("txt", "TXT (Düz metin)"),
            ("srt", "SRT (Altyazı)"),
            ("vtt", "VTT (WebVTT)"),
            ("json", "JSON (Yapılandırılmış)"),
        ):
            self.stt_format_combo.addItem(t(fmt_label), fmt_key)

        self.stt_timestamps_cb = QCheckBox(t("Zaman damgalı çıktı (SRT / VTT / [00:00])"))
        self._bind_text(self.stt_timestamps_cb.setText, "Zaman damgalı çıktı (SRT / VTT / [00:00])")
        self.stt_timestamps_cb.toggled.connect(self._on_stt_timestamps_toggled)
        self.stt_timestamps_note = QLabel("")
        self.stt_timestamps_note.setWordWrap(True)
        mark_muted(self.stt_timestamps_note)

        stt_grid.addWidget(lbl_stt_engine, 0, 0)
        stt_grid.addWidget(self.stt_engine_combo, 0, 1)
        stt_grid.addWidget(lbl_stt_lang, 1, 0)
        stt_grid.addWidget(self.stt_language_combo, 1, 1)
        stt_grid.addWidget(lbl_stt_fmt, 2, 0)
        stt_grid.addWidget(self.stt_format_combo, 2, 1)
        stt_grid.addWidget(self.stt_timestamps_cb, 3, 0, 1, 2)
        stt_grid.addWidget(self.stt_timestamps_note, 4, 0, 1, 2)
        stt_grid.setColumnStretch(1, 1)
        stt_settings_card.content_layout.addLayout(stt_grid)
        stt_col.addWidget(stt_settings_card)
        stt_col.addStretch(1)
        self._settings_stack.addWidget(stt_panel)
        self._apply_stt_engine_ui_state(self._stt_engine_name)

        # Category 2: Output
        output_panel = QWidget()
        output_col = QVBoxLayout(output_panel)
        output_col.setContentsMargins(0, 0, 0, 0)
        output_col.setSpacing(14)
        output_card = SectionCard(t("Kayıt ve Kalite"), t("Otomatik çıktı klasörünü, çıktı biçimini ve kalitesini belirleyin."))
        self._bind_card(
            output_card,
            "Kayıt ve Kalite",
            "Otomatik çıktı klasörünü, çıktı biçimini ve kalitesini belirleyin.",
        )
        output_panel_grid = QGridLayout()
        output_panel_grid.setContentsMargins(0, 0, 0, 0)
        output_panel_grid.setSpacing(8)
        self.output_dir_label = QLabel("")
        self.output_dir_label.setWordWrap(True)
        self.btn_select_output_dir = ActionButton(t("Klasör Seç"), variant="secondary", size="small", icon_name="folder")
        self._bind_text(self.btn_select_output_dir.setText, "Klasör Seç")
        self.btn_open_output_dir = ActionButton(t("Klasörü Aç"), variant="ghost", size="small", icon_name="folder-open")
        self._bind_text(self.btn_open_output_dir.setText, "Klasörü Aç")
        self.btn_reset_output_dir = ActionButton(t("Varsayılana Dön"), variant="ghost", size="small", icon_name="reset")
        self._bind_text(self.btn_reset_output_dir.setText, "Varsayılana Dön")
        lbl_varsayılan_klasör_lbl = QLabel()
        self._bind_text(lbl_varsayılan_klasör_lbl.setText, "Varsayılan klasör")
        output_panel_grid.addWidget(lbl_varsayılan_klasör_lbl, 0, 0)
        output_panel_grid.addWidget(self.output_dir_label, 0, 1, 1, 3)
        output_panel_grid.addWidget(self.btn_select_output_dir, 1, 0)
        output_panel_grid.addWidget(self.btn_open_output_dir, 1, 1)
        output_panel_grid.addWidget(self.btn_reset_output_dir, 1, 2)
        self.format_tiles: dict[str, FormatTile] = {}
        format_row = QHBoxLayout()
        format_row.setContentsMargins(0, 0, 0, 0)
        format_row.setSpacing(9)
        for format_key, format_title, format_description in OUTPUT_FORMAT_OPTIONS:
            tile = FormatTile(t(format_title), t(format_description))
            tile.clicked.connect(lambda fmt=format_key: self._on_output_format_selected(fmt))
            self.format_tiles[format_key] = tile
            format_row.addWidget(tile)
        self.quality_combo = QComboBox()
        self.quality_combo.currentIndexChanged.connect(self._on_output_quality_changed)
        format_help = QLabel(t(OUTPUT_FORMAT_HELP))
        self._bind_text(format_help.setText, OUTPUT_FORMAT_HELP)
        format_help.setWordWrap(True)
        mark_muted(format_help)
        format_box = QVBoxLayout()
        format_box.setContentsMargins(0, 0, 0, 0)
        format_box.setSpacing(7)
        format_box.addLayout(format_row)
        format_box.addWidget(self.quality_combo)
        format_box.addWidget(format_help)
        format_label_widget = QLabel()
        self._bind_text(format_label_widget.setText, "Çıktı biçimi")
        format_label_widget.setAlignment(Qt.AlignmentFlag.AlignTop)
        output_panel_grid.addWidget(format_label_widget, 2, 0)
        output_panel_grid.addLayout(format_box, 2, 1, 1, 3)
        self.output_format_note = QLabel(t("Her üretim seçilen biçimde çıktı klasörüne kaydedilir; eski kayıtlar değişmez."))
        self._bind_text(
            self.output_format_note.setText,
            "Her üretim seçilen biçimde çıktı klasörüne kaydedilir; eski kayıtlar değişmez.",
        )
        self.output_format_note.setWordWrap(True)
        mark_muted(self.output_format_note)
        output_panel_grid.addWidget(self.output_format_note, 3, 1, 1, 3)
        self._auto_play_cb = QCheckBox(t("Üretim bitince otomatik oynat"))
        self._auto_play_cb.setChecked(False)
        self._auto_play_cb.toggled.connect(self._on_auto_play_toggled)
        self._bind_text(self._auto_play_cb.setText, "Üretim bitince otomatik oynat")
        lbl_auto_play = QLabel()
        self._bind_text(lbl_auto_play.setText, "Otomatik oynatma")
        output_panel_grid.addWidget(lbl_auto_play, 4, 0)
        output_panel_grid.addWidget(self._auto_play_cb, 4, 1, 1, 3)
        output_panel_grid.setColumnStretch(3, 1)
        output_card.content_layout.addLayout(output_panel_grid)

        compress_out_card = SectionCard(t("Sıkıştırma Çıktısı"), t("Sıkıştırılmış dosyalar için varsayılan konum."))
        self._bind_card(compress_out_card, "Sıkıştırma Çıktısı", "Sıkıştırılmış dosyalar için varsayılan konum.")
        self.compress_output_label = QLabel(t("(boş = orijinal dosyanın yanına kaydet)"))
        self.compress_output_label.setWordWrap(True)
        mark_muted(self.compress_output_label)
        compress_out_row = QHBoxLayout()
        compress_out_row.addWidget(self.compress_output_label, stretch=1)
        self.btn_compress_output_dir = ActionButton(t("Seç"), variant="secondary", size="small", icon_name="folder")
        self._bind_text(self.btn_compress_output_dir.setText, "Seç")
        self.btn_compress_output_dir.clicked.connect(self.on_compress_select_output_dir)
        self.btn_compress_clear_output = ActionButton(t("Sıfırla"), variant="ghost", size="small", icon_name="reset")
        self._bind_text(self.btn_compress_clear_output.setText, "Sıfırla")
        self.btn_compress_clear_output.clicked.connect(self.on_compress_clear_output_dir)
        compress_out_row.addWidget(self.btn_compress_output_dir)
        compress_out_row.addWidget(self.btn_compress_clear_output)
        compress_out_card.content_layout.addLayout(compress_out_row)
        output_col.addWidget(output_card)
        output_col.addWidget(compress_out_card)
        output_col.addStretch(1)
        self._settings_stack.addWidget(output_panel)

        # Category 2: Appearance
        look_panel = QWidget()
        look_col = QVBoxLayout(look_panel)
        look_col.setContentsMargins(0, 0, 0, 0)
        look_col.setSpacing(14)
        look_card = SectionCard(t("Görünüm"), t("Tema ve arayüz tercihleri."))
        self._bind_card(look_card, "Görünüm", "Tema ve arayüz tercihleri.")
        look_grid = QGridLayout()
        look_grid.setContentsMargins(0, 0, 0, 0)
        look_grid.setSpacing(8)
        self.theme_combo = QComboBox()
        self.theme_combo.addItem(t("Karanlık"), "dark")
        self.theme_combo.addItem(t("Açık"), "light")
        self.theme_combo.addItem(t("Sistem"), "system")
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        lbl_tema_lbl = QLabel()
        self._bind_text(lbl_tema_lbl.setText, "Tema")
        look_grid.addWidget(lbl_tema_lbl, 0, 0)
        look_grid.addWidget(self.theme_combo, 0, 1, 1, 2)
        look_grid.setColumnStretch(1, 1)

        # Shared desktop options: autostart + minimize to tray.
        from app_options import (AutostartController, TrayOption,
                                  build_settings_widgets)

        self._autostart_controller = AutostartController(
            app_name="VoxoraStudio",
            get_setting=lambda k, d=None: self.settings.get(k, d),
            set_setting=self._set_option,
            entry_point=str(Path(__file__).resolve().parent.parent / "app.py"))
        self._tray_option = TrayOption(
            get_setting=lambda k, d=None: self.settings.get(k, d),
            set_setting=self._set_option)
        self._autostart_cb, self._tray_cb = build_settings_widgets(
            self._autostart_controller, self._tray_option)
        self._bind_text(self._autostart_cb.setText, "Windows'ta otomatik başlat")
        self._bind_text(self._tray_cb.setText, "Kapatılınca tepsiye küçült")
        lbl_windows_başlangıcı_lbl = QLabel()
        self._bind_text(lbl_windows_başlangıcı_lbl.setText, "Windows başlangıcı")
        look_grid.addWidget(lbl_windows_başlangıcı_lbl, 1, 0)
        look_grid.addWidget(self._autostart_cb, 1, 1, 1, 2)
        lbl_kapatma_davranışı_lbl = QLabel()
        self._bind_text(lbl_kapatma_davranışı_lbl.setText, "Kapatma davranışı")
        look_grid.addWidget(lbl_kapatma_davranışı_lbl, 2, 0)
        look_grid.addWidget(self._tray_cb, 2, 1, 1, 2)
        self.ui_lang_combo = QComboBox()
        for _kod, _ad in UI_LANGUAGES:
            self.ui_lang_combo.addItem(_ad, _kod)
        self.ui_lang_combo.setCurrentIndex(
            max(0, self.ui_lang_combo.findData(ui_language())))
        self.ui_lang_combo.currentIndexChanged.connect(self._on_ui_language_changed)
        lbl_arayüz_dili_lbl = QLabel()
        self._bind_text(lbl_arayüz_dili_lbl.setText, "Arayüz dili")
        look_grid.addWidget(lbl_arayüz_dili_lbl, 3, 0)
        look_grid.addWidget(self.ui_lang_combo, 3, 1, 1, 2)

        look_card.content_layout.addLayout(look_grid)
        look_col.addWidget(look_card)
        look_col.addStretch(1)
        self._settings_stack.addWidget(look_panel)

        # Category 3: Updates
        update_panel = QWidget()
        update_col = QVBoxLayout(update_panel)
        update_col.setContentsMargins(0, 0, 0, 0)
        update_col.setSpacing(14)
        update_card = SectionCard(t("Güncelleme"), t("Yeni sürümleri denetleyin ve tek tıkla kurun."))
        self._bind_card(update_card, "Güncelleme", "Yeni sürümleri denetleyin ve tek tıkla kurun.")
        update_grid = QGridLayout()
        update_grid.setContentsMargins(0, 0, 0, 0)
        update_grid.setSpacing(8)
        self.update_status_label = QLabel("")
        self.update_status_label.setWordWrap(True)
        self.update_stats_label = QLabel("")
        self.update_stats_label.setWordWrap(True)
        mark_muted(self.update_stats_label)
        self.btn_update_check = ActionButton(t("Güncellemeleri Denetle"), variant="secondary", icon_name="refresh")
        self._bind_text(self.btn_update_check.setText, "Güncellemeleri Denetle")
        self.btn_update_install = ActionButton(t("İndir ve Kur"), variant="primary", icon_name="download")
        self._bind_text(self.btn_update_install.setText, "İndir ve Kur")
        self.btn_update_cancel = ActionButton(t("Vazgeç"), variant="ghost", icon_name="close")
        self._bind_text(self.btn_update_cancel.setText, "Vazgeç")
        self.btn_update_check.clicked.connect(self.on_update_check)
        self.btn_update_install.clicked.connect(self.on_update_install)
        self.btn_update_cancel.clicked.connect(self.on_update_cancel)
        self.btn_update_install.setVisible(False)
        self.btn_update_cancel.setVisible(False)
        self.update_progress = QProgressBar()
        self.update_progress.setRange(0, 1000)
        self.update_progress.setVisible(False)
        update_grid.addWidget(self.update_status_label, 0, 0, 1, 3)
        update_grid.addWidget(self.update_stats_label, 1, 0, 1, 3)
        update_grid.addWidget(self.btn_update_check, 2, 0)
        update_grid.addWidget(self.btn_update_install, 2, 1)
        update_grid.addWidget(self.btn_update_cancel, 2, 2)
        update_grid.addWidget(self.update_progress, 3, 0, 1, 3)
        update_grid.setColumnStretch(0, 1)
        update_card.content_layout.addLayout(update_grid)
        update_col.addWidget(update_card)

        reset_card = SectionCard(t("Sıfırlama"), t("Tüm ayarları varsayılana döndürür; geçmiş korunur."))
        self._bind_card(reset_card, "Sıfırlama", "Tüm ayarları varsayılana döndürür; geçmiş korunur.")
        self.btn_reset_settings = ActionButton(t("Tüm Ayarları Sıfırla"), variant="destructive", icon_name="reset")
        self._bind_text(self.btn_reset_settings.setText, "Tüm Ayarları Sıfırla")
        self._bind_text(
            self.btn_reset_settings.setToolTip,
            "Tüm ayarları varsayılana döndürür (geçmiş korunur)",
        )
        self.btn_reset_settings.clicked.connect(self.on_reset_all_settings)
        reset_card.content_layout.addWidget(self.btn_reset_settings, alignment=Qt.AlignmentFlag.AlignLeft)
        update_col.addWidget(reset_card)
        update_col.addStretch(1)
        self._settings_stack.addWidget(update_panel)

        # Kategori 5: Sistem Bilgisi (tüm ayrıntılar satır içi)
        sys_body = QWidget()
        sys_col = QVBoxLayout(sys_body)
        sys_col.setContentsMargins(0, 0, 0, 0)
        sys_col.setSpacing(14)
        sys_card = SectionCard(t("Sistem"), t("Motor, GPU, CUDA, bellek ve ffmpeg durumu."))
        self._bind_card(sys_card, "Sistem", "Motor, GPU, CUDA, bellek ve ffmpeg durumu.")
        self.device_label = QLabel(t("Cihaz: hazırlanıyor"))
        self.gpu_label = QLabel(t("GPU: kontrol ediliyor"))
        self.btn_system_refresh = ActionButton(t("Yenile"), variant="secondary", size="small", icon_name="refresh")
        self._bind_text(self.btn_system_refresh.setText, "Yenile")
        self.btn_system_refresh.clicked.connect(lambda _c=False: self._refresh_system_labels(force=True))
        sys_card.add_header_widget(self.btn_system_refresh)
        sys_card.content_layout.addWidget(self.device_label)
        sys_card.content_layout.addWidget(self.gpu_label)

        self._sys_info_grid = QGridLayout()
        self._sys_info_grid.setContentsMargins(0, 8, 0, 0)
        self._sys_info_grid.setHorizontalSpacing(18)
        self._sys_info_grid.setVerticalSpacing(6)
        self._sys_info_values: dict[str, QLabel] = {}
        sys_rows = (
            ("engine", "Motor"),
            ("gpu", "GPU"),
            ("cuda", "CUDA"),
            ("vram", "VRAM"),
            ("ram", "RAM"),
            ("cpu", "İşlemci"),
            ("disk", "Boş disk"),
            ("ffmpeg", "FFmpeg"),
        )
        for r_idx, (key, title_key) in enumerate(sys_rows):
            lbl_k = QLabel(t(title_key))
            mark_muted(lbl_k)
            self._bind_text(lbl_k.setText, title_key)
            lbl_v = QLabel("—")
            lbl_v.setWordWrap(True)
            lbl_v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._sys_info_grid.addWidget(lbl_k, r_idx, 0)
            self._sys_info_grid.addWidget(lbl_v, r_idx, 1)
            self._sys_info_values[key] = lbl_v
        self._sys_info_grid.setColumnStretch(1, 1)
        sys_card.content_layout.addLayout(self._sys_info_grid)
        sys_col.addWidget(sys_card)

        self._sys_engines_card = SectionCard(t("Motor Uyumluluğu"), t("Her ses motorunun bu bilgisayardaki durumu."))
        self._bind_card(self._sys_engines_card, "Motor Uyumluluğu", "Her ses motorunun bu bilgisayardaki durumu.")
        self._sys_engines_label = QLabel("")
        self._sys_engines_label.setWordWrap(True)
        self._sys_engines_label.setTextFormat(Qt.TextFormat.RichText)
        self._sys_engines_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._sys_engines_card.content_layout.addWidget(self._sys_engines_label)
        sys_col.addWidget(self._sys_engines_card)
        sys_col.addStretch(1)
        self._settings_stack.addWidget(sys_body)

        settings_layout.addWidget(self._settings_stack, stretch=1)
        return self._make_scroll_page(settings_tab)

    def _switch_settings_cat(self, index: int):
        if 0 <= index < self._settings_stack.count():
            self._settings_stack.setCurrentIndex(index)
            for i, button in enumerate(self._settings_cat_buttons):
                button.setChecked(i == index)

    def _build_history_page(self) -> QWidget:
        """Arşiv B: liste solda, seçili kaydın detayı sağda."""
        history_tab = QWidget()
        history_tab.setObjectName("pageBody")
        history_layout = QHBoxLayout(history_tab)
        history_layout.setContentsMargins(0, 0, 0, 8)
        history_layout.setSpacing(14)

        list_card = SectionCard(t("Arşiv"), t("Kayıt seçin; ayrıntısı sağda açılır."))
        self._bind_card(list_card, "Arşiv", "Kayıt seçin; ayrıntısı sağda açılır.")
        self._history_search = QLineEdit()
        self._bind_text(self._history_search.setPlaceholderText, "Ara (ad veya metin)…")
        self._history_search.setClearButtonEnabled(True)
        self._history_search.textChanged.connect(self._on_history_search_changed)
        list_card.content_layout.addWidget(self._history_search)

        kind_frame = QFrame()
        kind_frame.setObjectName("modeSwitch")
        kind_row = QHBoxLayout(kind_frame)
        kind_row.setContentsMargins(4, 4, 4, 4)
        kind_row.setSpacing(4)
        self._history_kind_buttons: dict[str, QPushButton] = {}
        for k_key, k_label in (("ALL", "Tümü"), ("tts", "TTS"), ("stt", "STT")):
            btn = QPushButton(t(k_label))
            btn.setProperty("modeTab", True)
            btn.setCheckable(True)
            btn.setChecked(k_key == "ALL")
            btn.clicked.connect(lambda _c=False, k=k_key: self._set_history_kind_filter(k))
            if k_key == "ALL":
                self._bind_text(btn.setText, k_label)
            kind_row.addWidget(btn)
            self._history_kind_buttons[k_key] = btn
        list_card.content_layout.addWidget(kind_frame)
        self.history_list = QListWidget()
        self.history_list.itemSelectionChanged.connect(self._on_history_selection_changed)
        list_card.content_layout.addWidget(self.history_list, stretch=1)
        history_layout.addWidget(list_card, stretch=4)

        detail_card = SectionCard(t("Kayıt Ayrıntısı"), t("Seçili üretimin özeti ve eylemleri."))
        self._bind_card(detail_card, "Kayıt Ayrıntısı", "Seçili üretimin özeti ve eylemleri.")
        self._history_detail_name = QLabel(t("Kayıt seçilmedi"))
        self._history_detail_name.setObjectName("cardTitle")
        self._history_detail_name.setWordWrap(True)
        detail_card.content_layout.addWidget(self._history_detail_name)
        self._history_detail_wave = WaveformView()
        self._history_detail_wave.setMinimumHeight(64)
        self._history_detail_wave.setProperty("hasData", False)
        detail_card.content_layout.addWidget(self._history_detail_wave)
        self._history_detail_meta = QLabel("")
        self._history_detail_meta.setWordWrap(True)
        self._history_detail_meta.setTextFormat(Qt.TextFormat.RichText)
        mark_muted(self._history_detail_meta)
        detail_card.content_layout.addWidget(self._history_detail_meta)
        detail_actions = QGridLayout()
        detail_actions.setSpacing(8)
        self.btn_regenerate_history = ActionButton(t("Yeniden Üret"), variant="primary", icon_name="generate")
        self._bind_text(self.btn_regenerate_history.setText, "Yeniden Üret")
        self.btn_restore_history = ActionButton(t("Metni Geri Al"), variant="secondary", icon_name="refresh")
        self._bind_text(self.btn_restore_history.setText, "Metni Geri Al")
        self.btn_play_history = ActionButton(t("Çal"), variant="secondary", icon_name="play")
        self._bind_text(self.btn_play_history.setText, "Çal")
        self.btn_open_history = ActionButton(t("Klasörde Göster"), variant="ghost", icon_name="folder-open")
        self._bind_text(self.btn_open_history.setText, "Klasörde Göster")
        self.btn_delete_history = ActionButton(t("Sil"), variant="destructive", icon_name="delete")
        self._bind_text(self.btn_delete_history.setText, "Sil")
        self.btn_bulk_delete_history = ActionButton(t("Toplu Sil"), variant="ghost", icon_name="delete")
        self._bind_text(self.btn_bulk_delete_history.setText, "Toplu Sil")
        detail_actions.addWidget(self.btn_regenerate_history, 0, 0)
        detail_actions.addWidget(self.btn_restore_history, 0, 1)
        detail_actions.addWidget(self.btn_play_history, 0, 2)
        detail_actions.addWidget(self.btn_open_history, 1, 0)
        detail_actions.addWidget(self.btn_delete_history, 1, 1)
        detail_actions.addWidget(self.btn_bulk_delete_history, 1, 2)
        detail_actions.setColumnStretch(3, 1)
        detail_card.content_layout.addLayout(detail_actions)
        detail_card.content_layout.addStretch(1)
        history_layout.addWidget(detail_card, stretch=7)
        self._on_history_selection_changed()
        return self._make_scroll_page(history_tab)

    def _build_compress_page(self) -> QScrollArea:
        """Araçlar — Maket A (Stüdyo Komuta Merkezi): gruplanmış sol ray + 8 araç."""
        from app import media_tools

        compress_tab = QWidget()
        compress_tab.setObjectName("pageBody")
        compress_layout = QHBoxLayout(compress_tab)
        compress_layout.setContentsMargins(0, 0, 0, 8)
        compress_layout.setSpacing(14)

        tools_card = SectionCard(t("Araçlar"), t("Bir araç seçin."))
        self._bind_card(tools_card, "Araçlar", "Bir araç seçin.")
        tools_list = QVBoxLayout()
        tools_list.setSpacing(4)
        self._tool_buttons = []
        self._tool_icon_names = []
        self._tool_group_labels = []
        tool_groups = [
            ("SES DÖNÜŞTÜRME", [
                ("Sıkıştır (Opus)", "compress", 0),
                ("Video → Ses", "video", 1),
                ("Biçim Dönüştür", "convert", 2),
            ]),
            ("DÜZENLEME & KALİTE", [
                ("Kırp & Böl", "trim", 3),
                ("Birleştir", "merge", 4),
                ("Ses İyileştir", "enhance", 5),
                ("Hız & Tempo", "speed", 6),
            ]),
            ("VİDEO", [
                ("Dublaj & Altyazı", "subtitles", 7),
            ]),
        ]
        for group_title, items in tool_groups:
            g_lbl = QLabel(t(group_title))
            g_lbl.setObjectName("subNavGroup")
            tools_list.addWidget(g_lbl)
            self._tool_group_labels.append((g_lbl, group_title))
            for label, icon_name, index in items:
                button = QPushButton(t(label).replace("&", "&&"))
                button.setIcon(navigation_icon(icon_name))
                button.setIconSize(QSize(17, 17))
                button.setProperty("subnav", True)
                button.setCheckable(True)
                button.clicked.connect(lambda checked=False, i=index: self._switch_tool(i))
                self._bind_text(lambda txt, b=button: b.setText(txt.replace("&", "&&")), label)
                tools_list.addWidget(button)
                self._tool_buttons.append(button)
                self._tool_icon_names.append(icon_name)
        self._tool_buttons[0].setChecked(True)
        tools_card.content_layout.addLayout(tools_list)
        tools_card.setMinimumWidth(264)
        tools_card.setMaximumWidth(296)
        tools_card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        tools_card.setObjectName("subNavPanel")
        compress_layout.addWidget(tools_card, 0, Qt.AlignmentFlag.AlignTop)

        # Tool stack
        self._tool_stack = QStackedWidget()
        self._tool_stack.setObjectName("toolStack")

        # Tools 0..7: unified Tools Studio (including Compress/Opus at index 0)
        self._tools_studio = ToolsStudioHost(self)
        self._tools_studio.status_message.connect(lambda msg: self.status_label.setText(msg))
        self._tools_studio.busy_changed.connect(self._on_tools_busy_changed)
        self._tools_studio.progress_updated.connect(self._on_tools_progress_updated)
        self._tools_studio.play_file_requested.connect(self._play_tool_output)
        self._tools_studio.open_folder_requested.connect(self._show_file_in_folder)
        self._tools_studio.send_to_stt_requested.connect(self._send_audio_to_stt)

        p0 = self._tools_studio.panel(0)
        self.compress_files_card = p0.files_card
        self._compress_drop_zone = p0.drop_zone
        self.compress_file_list = p0.file_list
        self.btn_compress_clear = p0.btn_clear
        self.btn_compress_add = p0.drop_zone.browse_button
        self.compress_bitrate_combo = p0.bitrate_combo
        self.compress_results = p0.results_list
        self.compress_bitrate_combo.currentIndexChanged.connect(self._save_current_settings)
        if self.compress_output_dir:
            p0.output_dir_edit.setText(self.compress_output_dir)

        def _sync_compress_out_dir(folder: str) -> None:
            self.compress_output_dir = folder or None
            if hasattr(self, "compress_output_label"):
                if self.compress_output_dir:
                    self.compress_output_label.setText(self.compress_output_dir)
                    self.compress_output_label.setProperty("muted", False)
                else:
                    self.compress_output_label.setText(t("(boş = orijinal dosyanın yanına kaydet)"))
                    mark_muted(self.compress_output_label)
                self._refresh_widget_style(self.compress_output_label)
            self._save_current_settings()

        p0.output_dir_changed = _sync_compress_out_dir

        for tool_idx in range(8):
            panel = self._tools_studio.panel(tool_idx)
            if panel is not None:
                self._tool_stack.addWidget(panel)

        compress_layout.addWidget(self._tool_stack, stretch=1)
        return self._make_scroll_page(compress_tab)

    def _make_spec_badge(self, text: str, tone: str = "meta") -> QLabel:
        badge = QLabel(t(text))
        badge.setObjectName("specBadge")
        badge.setProperty("tone", tone)
        return badge

    def _build_models_page(self) -> QScrollArea:
        """Modeller sayfası (Maket B): TTS/STT kategori ayrımı + dil filtresi + 2 sütunlu kompakt kartlar."""
        from app import engines as engine_registry
        from app import hardware, model_manager

        profile = hardware.detect()
        body = QWidget()
        body.setObjectName("pageBody")
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 0, 8)
        col.setSpacing(12)

        # Top category & language filter bar
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        cat_frame = QFrame()
        cat_frame.setObjectName("modeSwitch")
        cat_layout = QHBoxLayout(cat_frame)
        cat_layout.setContentsMargins(4, 4, 4, 4)
        cat_layout.setSpacing(4)

        tts_count = len(engine_registry.ordered())
        stt_count = len(stt_registry.ordered())
        self._btn_models_tts = QPushButton(t("Ses Üretim · TTS ({n})", n=tts_count))
        self._btn_models_tts.setProperty("modeTab", True)
        self._btn_models_tts.setCheckable(True)
        self._btn_models_tts.setChecked(True)
        self._btn_models_tts.clicked.connect(lambda: self._switch_models_category("TTS"))

        self._btn_models_stt = QPushButton(t("Sesten Yazıya · STT ({n})", n=stt_count))
        self._btn_models_stt.setProperty("modeTab", True)
        self._btn_models_stt.setCheckable(True)
        self._btn_models_stt.clicked.connect(lambda: self._switch_models_category("STT"))

        cat_layout.addWidget(self._btn_models_tts)
        cat_layout.addWidget(self._btn_models_stt)
        filter_row.addWidget(cat_frame)
        filter_row.addStretch(1)

        lang_frame = QFrame()
        lang_frame.setObjectName("modeSwitch")
        lang_layout = QHBoxLayout(lang_frame)
        lang_layout.setContentsMargins(4, 4, 4, 4)
        lang_layout.setSpacing(4)
        self._models_lang_buttons: dict[str, QPushButton] = {}
        for lkey, llabel in (("ALL", "Tümü"), ("tr", "Türkçe"), ("en", "İngilizce")):
            btn = QPushButton(t(llabel))
            btn.setProperty("modeTab", True)
            btn.setCheckable(True)
            btn.setChecked(lkey == "ALL")
            btn.clicked.connect(lambda _c=False, k=lkey: self._set_models_lang_filter(k))
            self._bind_text(btn.setText, llabel)
            lang_layout.addWidget(btn)
            self._models_lang_buttons[lkey] = btn
        filter_row.addWidget(lang_frame)
        col.addLayout(filter_row)

        # 2-column TTS model cards grid
        self._tts_models_grid_widget = QWidget()
        self._tts_models_grid = QGridLayout(self._tts_models_grid_widget)
        self._tts_models_grid.setContentsMargins(0, 0, 0, 0)
        self._tts_models_grid.setHorizontalSpacing(12)
        self._tts_models_grid.setVerticalSpacing(12)
        self._model_cards: dict[str, dict] = {}

        for idx, spec in enumerate(engine_registry.ordered()):
            state = model_manager.state_for(spec.key)
            usable, reason = engine_registry.availability(
                spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
            )
            card = SectionCard(spec.label, engine_registry.capabilities_text(spec))
            if not usable:
                card.setProperty("unavailable", True)

            badges_row = QHBoxLayout()
            badges_row.setSpacing(5)
            badge_bindings: list[tuple[QLabel, str, str]] = []
            for raw_badge, tone in (
                (spec.lang_badge, "lang"),
                (spec.quality_badge, "metric"),
                (spec.hardware_badge, "meta"),
                (spec.speed_badge, "meta"),
            ):
                if raw_badge:
                    b_lbl = self._make_spec_badge(raw_badge, tone)
                    badges_row.addWidget(b_lbl)
                    badge_bindings.append((b_lbl, "", raw_badge))
            badges_row.addStretch(1)
            card.content_layout.addLayout(badges_row)

            row = QHBoxLayout()
            row.setSpacing(8)
            info = QVBoxLayout()
            info.setSpacing(3)
            size_label = QLabel(t("İndirme boyutu: {size}", size=state.size_label))
            size_label.setObjectName("modelMeta")
            info.addWidget(size_label)
            note = QLabel(t(spec.notice or spec.tagline))
            note.setObjectName("modelNote")
            note.setWordWrap(True)
            info.addWidget(note)
            warn = QLabel("")
            warn.setObjectName("modelWarning")
            warn.setWordWrap(True)
            if not usable and reason:
                warn.setText(reason)
                warn.setVisible(True)
            else:
                warn.setVisible(False)
            info.addWidget(warn)
            row.addLayout(info, stretch=1)

            status = StatusPill(state.status_text(), "neutral")
            card.add_header_widget(status)

            progress = QProgressBar()
            progress.setRange(0, 100)
            progress.setValue(0)
            progress.setTextVisible(False)
            progress.setMaximumWidth(110)
            progress.setVisible(False)
            row.addWidget(progress)

            action = ActionButton(t("İndir"), variant="primary", size="small", icon_name="download")
            action.setEnabled(usable and state.download_available and not state.installed)
            action.clicked.connect(lambda _c=False, key=spec.key: self._on_model_install(key))
            row.addWidget(action)

            btn_cancel = ActionButton(t("İptal"), variant="destructive", size="small", icon_name="stop")
            btn_cancel.setVisible(False)
            btn_cancel.clicked.connect(lambda _c=False, key=spec.key: self._on_cancel_card_download("tts", key))
            row.addWidget(btn_cancel)

            remove = ActionButton(t("Kaldır"), variant="secondary", size="small", icon_name="delete")
            remove.setEnabled(state.installed and not spec.bundled)
            remove.clicked.connect(lambda _c=False, key=spec.key: self._on_model_remove(key))
            row.addWidget(remove)

            card.content_layout.addLayout(row)
            self._tts_models_grid.addWidget(card, idx // 2, idx % 2)
            self._model_cards[spec.key] = {
                "status": status,
                "action": action,
                "cancel": btn_cancel,
                "remove": remove,
                "progress": progress,
                "note": note,
                "warn": warn,
                "size": size_label,
                "card": card,
                "badges": badges_row,
                "badge_bindings": badge_bindings,
            }
        self._tts_models_grid.setColumnStretch(0, 1)
        self._tts_models_grid.setColumnStretch(1, 1)
        col.addWidget(self._tts_models_grid_widget)

        # Single-column vertical STT model cards
        self._stt_models_grid_widget = QWidget()
        self._stt_models_grid = QGridLayout(self._stt_models_grid_widget)
        self._stt_models_grid.setContentsMargins(0, 0, 0, 0)
        self._stt_models_grid.setHorizontalSpacing(12)
        self._stt_models_grid.setVerticalSpacing(12)
        self._stt_model_cards: dict[str, dict] = {}

        for idx, spec in enumerate(stt_registry.ordered()):
            usable, reason = stt_registry.availability(
                spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
            )
            subtitle = f"{t(spec.lang_badge)} • {spec.size_label()} • {spec.license}"
            card = SectionCard(spec.label, subtitle)
            if not usable:
                card.setProperty("unavailable", True)

            badges_row = QHBoxLayout()
            badges_row.setSpacing(5)
            stt_badge_bindings: list[tuple[QLabel, str, str]] = []
            for raw_badge, tone in (
                (spec.lang_badge, "lang"),
                (spec.quality_badge, "metric"),
                (spec.hardware_badge, "meta"),
                (spec.speed_badge, "meta"),
            ):
                b_lbl = self._make_spec_badge(raw_badge, tone)
                badges_row.addWidget(b_lbl)
                stt_badge_bindings.append((b_lbl, "", raw_badge))
            ts_lbl = self._make_spec_badge(f"⏱ {t(spec.timestamp_label)}", "ts" if spec.timestamps else "meta")
            badges_row.addWidget(ts_lbl)
            stt_badge_bindings.append((ts_lbl, "⏱ ", spec.timestamp_label))
            if spec.gated:
                gate_lbl = self._make_spec_badge("HF Onayı", "warn")
                badges_row.addWidget(gate_lbl)
                stt_badge_bindings.append((gate_lbl, "", "HF Onayı"))
            badges_row.addStretch(1)
            card.content_layout.addLayout(badges_row)

            row = QHBoxLayout()
            row.setSpacing(8)
            info = QVBoxLayout()
            info.setSpacing(3)
            note = QLabel(t(spec.notice))
            note.setObjectName("modelNote")
            note.setWordWrap(True)
            info.addWidget(note)
            warn = QLabel("")
            warn.setObjectName("modelWarning")
            warn.setWordWrap(True)
            if not usable and reason:
                warn.setText(reason)
                warn.setVisible(True)
            else:
                warn.setVisible(False)
            info.addWidget(warn)
            row.addLayout(info, stretch=1)

            state = model_manager.stt_state_for(spec.key)
            if not usable:
                pill_text = t("CUDA gerekir")
                pill_tone = "warning"
            elif state.installed:
                pill_text = state.status_text()
                pill_tone = "success"
            elif spec.gated:
                pill_text = t("HF Onayı")
                pill_tone = "warning"
            else:
                pill_text = state.status_text()
                pill_tone = "neutral"
            status = StatusPill(pill_text, pill_tone)
            card.add_header_widget(status)

            progress = QProgressBar()
            progress.setRange(0, 100)
            progress.setValue(0)
            progress.setTextVisible(False)
            progress.setMaximumWidth(100)
            progress.setVisible(False)
            row.addWidget(progress)

            btn_install = ActionButton(t("İndir"), variant="primary", size="small", icon_name="download")
            btn_install.setEnabled(usable and state.download_available and not state.installed)
            btn_install.clicked.connect(lambda _c=False, key=spec.key: self._on_stt_model_install(key))
            row.addWidget(btn_install)

            btn_cancel = ActionButton(t("İptal"), variant="destructive", size="small", icon_name="stop")
            btn_cancel.setVisible(False)
            btn_cancel.clicked.connect(lambda _c=False, key=spec.key: self._on_cancel_card_download("stt", key))
            row.addWidget(btn_cancel)

            btn_remove = ActionButton(t("Kaldır"), variant="secondary", size="small", icon_name="delete")
            btn_remove.setEnabled(state.installed)
            btn_remove.clicked.connect(lambda _c=False, key=spec.key: self._on_stt_model_remove(key))
            row.addWidget(btn_remove)

            action = ActionButton(t("Seç"), variant="secondary", size="small", icon_name="check")
            action.setEnabled(usable)
            action.clicked.connect(lambda _c=False, key=spec.key: self._on_select_stt_model_card(key))
            row.addWidget(action)

            card.content_layout.addLayout(row)
            self._stt_models_grid.addWidget(card, idx, 0)
            self._stt_model_cards[spec.key] = {
                "card": card,
                "status": status,
                "note": note,
                "warn": warn,
                "progress": progress,
                "install": btn_install,
                "cancel": btn_cancel,
                "remove": btn_remove,
                "action": action,
                "badges": badges_row,
                "badge_bindings": stt_badge_bindings,
            }
        self._stt_models_grid.setColumnStretch(0, 1)
        self._stt_models_grid_widget.setVisible(False)
        col.addWidget(self._stt_models_grid_widget)

        # Model folder + disk status
        folder_card = SectionCard(t("Model klasörü"), t("İndirilen ağırlıklar burada tutulur."))
        self._bind_card(folder_card, "Model klasörü", "İndirilen ağırlıklar burada tutulur.")
        folder_row = QHBoxLayout()
        folder_row.setSpacing(10)
        from app import paths as app_paths

        self.model_folder_label = QLabel(str(app_paths.models_dir()))
        self.model_folder_label.setObjectName("modelPath")
        self.model_folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        folder_row.addWidget(self.model_folder_label, stretch=1)
        self.btn_model_open = ActionButton(t("Klasörü aç"), variant="secondary", size="small", icon_name="folder")
        self._bind_text(self.btn_model_open.setText, "Klasörü aç")
        self.btn_model_open.clicked.connect(self.on_open_models_folder)
        folder_row.addWidget(self.btn_model_open)
        self.btn_model_scan = ActionButton(t("Model Ara"), variant="secondary", size="small", icon_name="search")
        self._bind_text(self.btn_model_scan.setText, "Model Ara")
        self.btn_model_scan.clicked.connect(self.on_scan_local_models)
        folder_row.addWidget(self.btn_model_scan)
        self.btn_model_refresh = ActionButton(t("Yenile"), variant="ghost", size="small", icon_name="refresh")
        self._bind_text(self.btn_model_refresh.setText, "Yenile")
        self.btn_model_refresh.clicked.connect(self._refresh_models_page)
        folder_row.addWidget(self.btn_model_refresh)
        folder_strip = QFrame()
        folder_strip.setObjectName("metaStrip")
        folder_strip.setLayout(folder_row)
        folder_strip.layout().setContentsMargins(10, 6, 10, 6)
        folder_card.content_layout.addWidget(folder_strip)

        self.model_disk_label = QLabel("")
        self.model_disk_label.setObjectName("modelMeta")
        folder_card.content_layout.addWidget(self.model_disk_label)
        col.addWidget(folder_card)
        col.addStretch(1)

        self._refresh_models_page()
        return self._make_scroll_page(body)

    def _refresh_models_disk_label(self) -> None:
        """Disk kullanımı: pakette gelen + indirilen ağırlıklar."""
        if not hasattr(self, "model_disk_label"):
            return
        from app import engines as engine_registry
        from app import hardware, model_manager

        used = 0
        parts: list[str] = []
        for spec in engine_registry.ordered():
            root = model_manager.weights_dir(spec.key)
            size = _dir_size(root) if root.is_dir() else 0
            if size:
                used += size
                parts.append(f"{spec.label}: {size / 1024 ** 2:.0f} MB")
        for spec in stt_registry.ordered():
            root = model_manager.stt_weights_dir(spec.key)
            size = _dir_size(root) if root.is_dir() else 0
            if size:
                used += size
                parts.append(f"{spec.label}: {size / 1024 ** 2:.0f} MB")
        free = hardware.free_disk_gb()
        head = t("Kullanılan: {mb} MB", mb=f"{used / 1024 ** 2:.0f}")
        if parts:
            head += "  (" + " · ".join(parts) + ")"
        if free:
            head += t("    Boş alan: {free:g} GB", free=free)
        self.model_disk_label.setText(head)

    def _refresh_models_page(self) -> None:
        """Kart durumlarını yeniden ölç (kurulum sonrası çağrılır)."""
        if not hasattr(self, "_model_cards"):
            return
        from app import engines as engine_registry
        from app import hardware, model_manager

        profile = hardware.detect(force=True)
        if hasattr(self, "_btn_models_tts"):
            self._btn_models_tts.setText(t("Ses Üretim · TTS ({n})", n=len(engine_registry.ordered())))
        if hasattr(self, "_btn_models_stt"):
            self._btn_models_stt.setText(t("Sesten Yazıya · STT ({n})", n=len(stt_registry.ordered())))
        for spec in engine_registry.ordered():
            widgets = self._model_cards.get(spec.key)
            if not widgets:
                continue
            state = model_manager.state_for(spec.key)
            usable, reason = engine_registry.availability(
                spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
            )
            widgets["card"].set_text(spec.label, engine_registry.capabilities_text(spec))
            if "size" in widgets:
                widgets["size"].setText(t("İndirme boyutu: {size}", size=state.size_label))
            widgets["action"].setText(t("İndir"))
            if "cancel" in widgets:
                widgets["cancel"].setText(t("İptal"))
            for b_lbl, prefix, raw_key in widgets.get("badge_bindings", ()):
                b_lbl.setText(f"{prefix}{t(raw_key)}")
            remove_label = t("Bağlantıyı Kaldır") if state.linked_path else t("Kaldır")
            widgets["remove"].setText(remove_label)
            widgets["status"].setText(state.status_text())
            widgets["status"].set_tone(
                "success" if state.installed else ("warning" if state.partial else "neutral")
            )
            widgets["card"].setProperty("unavailable", not usable)
            self._refresh_widget_style(widgets["card"])
            busy = widgets["progress"].isVisible()
            queued = ("tts", spec.key) in self._model_download_queue
            if queued:
                widgets["status"].setText(t("Kuyrukta"))
                widgets["status"].set_tone("info")
                if "cancel" in widgets:
                    widgets["cancel"].setVisible(True)
            elif not busy and "cancel" in widgets:
                widgets["cancel"].setVisible(False)
            widgets["action"].setEnabled(
                usable and state.download_available and not state.installed and not busy and not queued
            )
            widgets["remove"].setEnabled(
                (state.installed or state.partial or bool(state.linked_path)) and not spec.bundled and not busy and not queued
            )
            if not usable and reason:
                widgets["note"].setText(t(spec.tagline))
                if "warn" in widgets:
                    widgets["warn"].setText(reason)
                    widgets["warn"].setVisible(True)
            else:
                if "warn" in widgets:
                    widgets["warn"].setVisible(False)
                if state.linked_path:
                    widgets["note"].setText(t("Bağlı konum: {path}", path=state.linked_path))
                    widgets["note"].setToolTip(state.linked_path)
                elif not state.download_available and state.detail:
                    widgets["note"].setText(t(state.detail))
                    widgets["note"].setToolTip("")
                else:
                    widgets["note"].setText(t(spec.notice or spec.tagline))
                    widgets["note"].setToolTip("")
        for spec in stt_registry.ordered():
            sw = getattr(self, "_stt_model_cards", {}).get(spec.key)
            if not sw:
                continue
            state = model_manager.stt_state_for(spec.key)
            usable, reason = stt_registry.availability(
                spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
            )
            subtitle = f"{t(spec.lang_badge)} • {spec.size_label()} • {spec.license}"
            sw["card"].set_text(spec.label, subtitle)
            sw["card"].setProperty("unavailable", not usable)
            self._refresh_widget_style(sw["card"])
            busy = sw["progress"].isVisible() if "progress" in sw else False
            queued = ("stt", spec.key) in self._model_download_queue
            if not usable:
                sw["status"].setText(t("CUDA gerekir"))
                sw["status"].set_tone("warning")
                sw["warn"].setText(reason)
                sw["warn"].setVisible(True)
            else:
                sw["warn"].setVisible(False)
                if queued:
                    sw["status"].setText(t("Kuyrukta"))
                    sw["status"].set_tone("info")
                elif state.installed:
                    sw["status"].setText(state.status_text())
                    sw["status"].set_tone("success")
                elif spec.gated:
                    sw["status"].setText(t("HF Onayı"))
                    sw["status"].set_tone("warning")
                else:
                    sw["status"].setText(state.status_text())
                    sw["status"].set_tone("neutral")
            if state.linked_path:
                sw["note"].setText(t("Bağlı konum: {path}", path=state.linked_path))
                sw["note"].setToolTip(state.linked_path)
            else:
                rt_ok, rt_reason = stt_registry.runtime_available(spec)
                if not rt_ok and usable:
                    sw["warn"].setText(rt_reason)
                    sw["warn"].setVisible(True)
                sw["note"].setText(t(spec.notice))
                sw["note"].setToolTip("")
            for b_lbl, prefix, raw_key in sw.get("badge_bindings", ()):
                b_lbl.setText(f"{prefix}{t(raw_key)}")
            if "install" in sw:
                sw["install"].setText(t("İndir"))
                sw["install"].setEnabled(usable and state.download_available and not state.installed and not busy and not queued)
            if "cancel" in sw:
                sw["cancel"].setText(t("İptal"))
                if queued:
                    sw["cancel"].setVisible(True)
                elif not busy:
                    sw["cancel"].setVisible(False)
            if "remove" in sw:
                sw["remove"].setText(t("Bağlantıyı Kaldır") if state.linked_path else t("Kaldır"))
                sw["remove"].setEnabled((state.installed or bool(state.linked_path)) and not busy and not queued)
            sw["action"].setText(t("Seç"))
            sw["action"].setEnabled(usable)
        self._apply_models_filter()
        self._refresh_models_disk_label()

    def _switch_models_category(self, category: str) -> None:
        self._models_category = "STT" if category == "STT" else "TTS"
        self._btn_models_tts.setChecked(self._models_category == "TTS")
        self._btn_models_stt.setChecked(self._models_category == "STT")
        self._tts_models_grid_widget.setVisible(self._models_category == "TTS")
        self._stt_models_grid_widget.setVisible(self._models_category == "STT")
        self._apply_models_filter()

    def _set_models_lang_filter(self, lang_filter: str) -> None:
        self._models_lang_filter = lang_filter
        for key, btn in getattr(self, "_models_lang_buttons", {}).items():
            btn.setChecked(key == lang_filter)
        self._apply_models_filter()

    def _apply_models_filter(self) -> None:
        if not hasattr(self, "_model_cards"):
            return
        lang_filter = getattr(self, "_models_lang_filter", "ALL")
        for spec in engine_registry.ordered():
            widgets = self._model_cards.get(spec.key)
            if widgets:
                widgets["card"].setVisible(engine_registry.matches_language_filter(spec, lang_filter))
        for spec in stt_registry.ordered():
            widgets = getattr(self, "_stt_model_cards", {}).get(spec.key)
            if widgets:
                widgets["card"].setVisible(stt_registry.matches_language_filter(spec, lang_filter))

    def _on_select_stt_model_card(self, key: str) -> None:
        self._sync_stt_combos(key)
        self._stt_engine_name = key
        self._apply_stt_engine_ui_state(key)
        self._save_current_settings()
        self._switch_page(0, animate=False)
        self._switch_production_mode(1)
        self.status_label.setText(t("Seçili STT modeli: {label}", label=stt_registry.spec(key).label))

    def _on_stt_model_install(self, key: str) -> None:
        from app import hardware

        widgets = getattr(self, "_stt_model_cards", {}).get(key)
        spec = stt_registry.spec(key)
        if widgets is None:
            return
        profile = hardware.detect()
        usable, reason = stt_registry.availability(
            spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
        )
        if not usable:
            QMessageBox.information(self, t("Bu motor kullanılamaz"), reason)
            return
        if self._model_worker is not None and self._model_worker.isRunning():
            item = ("stt", key)
            if item == self._active_model_download or item in self._model_download_queue:
                self.status_label.setText(t("{label} zaten indirme kuyruğunda.", label=spec.label))
                return
            self._model_download_queue.append(item)
            widgets["install"].setEnabled(False)
            if "cancel" in widgets:
                widgets["cancel"].setVisible(True)
            widgets["status"].setText(t("Kuyrukta"))
            widgets["status"].set_tone("info")
            self.status_label.setText(
                t("{label} indirme kuyruğuna eklendi (Sıra: {n}).", label=spec.label, n=len(self._model_download_queue))
            )
            return
        extra = (
            "\n\n" + t("Not: Bu model Hugging Face hesap onayı (HF_TOKEN) gerektirir.")
            if spec.gated
            else ""
        )
        rt_ok, rt_reason = stt_registry.runtime_available(spec)
        if not rt_ok:
            extra += "\n\n" + t("Uyarı: {reason}. Ağırlıklar indirilebilir ancak çalıştırmak için çalışma zamanı paketi gerekir.", reason=rt_reason)
        answer = QMessageBox.question(
            self,
            t("{label} indirilsin mi?", label=spec.label),
            t("Toplam indirme: {size}\n\n", size=spec.size_label())
            + t("İndirme sırasında programı kullanmaya devam edebilirsiniz. ")
            + t("Durdurursanız kaldığı yerden devam eder.")
            + extra,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._launch_stt_model_worker(key)

    def _launch_stt_model_worker(self, key: str) -> None:
        widgets = getattr(self, "_stt_model_cards", {}).get(key)
        spec = stt_registry.spec(key)
        if widgets is None:
            return
        widgets["progress"].setRange(0, 0)
        widgets["progress"].setValue(0)
        widgets["progress"].setVisible(True)
        widgets["install"].setEnabled(False)
        if "cancel" in widgets:
            widgets["cancel"].setVisible(True)
        widgets["status"].setText(t("İndiriliyor…"))
        widgets["status"].set_tone("info")
        self.btn_model_cancel.setVisible(True)
        self.status_label.setText(t("{label} indiriliyor…", label=spec.label))

        worker = SttModelInstallWorker(key, parent=self)
        worker.progress.connect(self._on_stt_model_progress)
        worker.message.connect(self._on_model_message)
        worker.ok.connect(self._on_stt_model_installed)
        worker.failed.connect(self._on_stt_model_failed)
        worker.cancelled.connect(self._on_stt_model_cancelled)
        worker.finished.connect(self._on_model_worker_finished)
        self._active_model_download = ("stt", key)
        self._model_worker = worker
        worker.start()

    def _on_stt_model_progress(self, done, total, speed: float, remaining: float) -> None:
        done_i = int(done or 0)
        total_i = int(total or 0)
        for widgets in getattr(self, "_stt_model_cards", {}).values():
            prog = widgets.get("progress")
            if prog is not None and prog.isVisible():
                if total_i > 0:
                    prog.setRange(0, 100)
                    pct = min(100, int(done_i * 100 / total_i))
                    prog.setValue(pct)
                    widgets["status"].setText(f"%{pct}")
                else:
                    prog.setRange(0, 0)
                    widgets["status"].setText(t("İndiriliyor…"))
                break
        if total_i > 0:
            text = t("İndiriliyor: {done} / {total}", done=format_bytes(done_i), total=format_bytes(total_i))
            if speed > 0:
                text += t(" · {speed}/sn", speed=format_bytes(int(speed)))
            if remaining:
                text += t(" · kalan ~{mm}:{ss}", mm=int(remaining // 60), ss=f"{int(remaining % 60):02d}")
            self.status_label.setText(text)

    def _on_stt_model_installed(self, key: str, _detail: str) -> None:
        self._active_model_download = None
        self.btn_model_cancel.setVisible(False)
        widgets = getattr(self, "_stt_model_cards", {}).get(key, {})
        if "progress" in widgets:
            widgets["progress"].setVisible(False)
            widgets["progress"].setRange(0, 100)
        if "cancel" in widgets:
            widgets["cancel"].setVisible(False)
        self._refresh_models_page()
        self.status_label.setText(t("{label} kuruldu.", label=stt_registry.spec(key).label))
        if self._model_download_queue:
            QTimer.singleShot(0, self._start_next_queued_model_download)

    def _on_stt_model_failed(self, key: str, message: str) -> None:
        self._active_model_download = None
        self.btn_model_cancel.setVisible(False)
        widgets = getattr(self, "_stt_model_cards", {}).get(key, {})
        if "progress" in widgets:
            widgets["progress"].setVisible(False)
        if "cancel" in widgets:
            widgets["cancel"].setVisible(False)
        self._refresh_models_page()
        self.status_label.setText(t("İndirme tamamlanamadı."))
        self._show_error(t("İndirme hatası"), message)
        if self._model_download_queue:
            QTimer.singleShot(0, self._start_next_queued_model_download)

    def _on_stt_model_cancelled(self, key: str) -> None:
        self._active_model_download = None
        self.btn_model_cancel.setVisible(False)
        widgets = getattr(self, "_stt_model_cards", {}).get(key, {})
        if "progress" in widgets:
            widgets["progress"].setVisible(False)
        if "cancel" in widgets:
            widgets["cancel"].setVisible(False)
        self._refresh_models_page()
        self.status_label.setText(t("İndirme durduruldu; kaldığı yerden devam eder."))
        if self._model_download_queue:
            QTimer.singleShot(0, self._start_next_queued_model_download)

    def on_scan_local_models(self) -> None:
        from app.dialogs import ModelScanDialog

        dialog = ModelScanDialog(self)
        if dialog.exec() and dialog.linked_count > 0:
            self.settings = load_settings()
            self._refresh_models_page()
            self._populate_stt_engine_combo()
            self.status_label.setText(
                t("{n} yerel model bağlandı.", n=dialog.linked_count)
            )

    def _maybe_start_initial_model_scan(self) -> None:
        """Silently discover and link existing local models once on first startup."""
        if self._close_requested or not self.isVisible():
            return
        if self.settings.get("initial_model_scan_done", False):
            return
        if self._auto_scan_worker is not None and self._auto_scan_worker.isRunning():
            return
        from app import model_scanner
        from app.workers import ModelScanWorker

        roots = model_scanner.priority_search_roots()
        if not roots:
            self._set_option("initial_model_scan_done", True)
            return
        worker = ModelScanWorker(roots, max_depth=8, parent=self)
        worker.finished_ok.connect(self._on_initial_model_scan_done)
        worker.failed.connect(lambda _err: self._set_option("initial_model_scan_done", True))
        worker.finished.connect(self._on_auto_scan_worker_finished)
        self._auto_scan_worker = worker
        worker.start()

    def _on_initial_model_scan_done(self, results: list) -> None:
        from app import model_manager

        linked = 0
        for entry in results or ():
            try:
                if entry.already_linked:
                    continue
                if model_manager.is_linked(entry.category, entry.engine_key):
                    continue
                if entry.category == "stt" and model_manager.stt_state_for(entry.engine_key).installed:
                    continue
                if entry.category == "tts" and model_manager.state_for(entry.engine_key).installed:
                    continue
                model_manager.link_local_model(entry.category, entry.engine_key, entry.path)
                linked += 1
            except Exception:
                log.debug("Arka plan model bağlama atlandı: %s", getattr(entry, "path", "?"), exc_info=True)
        self._set_option("initial_model_scan_done", True)
        if linked > 0:
            self._refresh_models_page()
            self._populate_stt_engine_combo()
            self.status_label.setText(
                t("Arka planda {n} yerel model bulundu ve bağlandı.", n=linked)
            )

    def _on_auto_scan_worker_finished(self) -> None:
        worker = self.sender()
        if self._auto_scan_worker is worker:
            self._auto_scan_worker = None
        if worker is not None:
            worker.deleteLater()

    def _on_stt_model_remove(self, key: str) -> None:
        from app import model_manager

        spec = stt_registry.spec(key)
        linked = model_manager.is_linked("stt", key)
        if linked:
            title = t("{label} bağlantısı kaldırılsın mı?", label=spec.label)
            body = t("Yalnızca Voxora Studio bağlantısı kaldırılacak. Diskteki model dosyalarınız silinmez.")
        else:
            title = t("{label} kaldırılsın mı?", label=spec.label)
            body = (
                t("İndirilen STT model ağırlıkları silinecek.\n\n")
                + t("Geçmiş kayıtlarınız ve ayarlarınız korunur.")
            )
        answer = QMessageBox.question(
            self,
            title,
            body,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            model_manager.remove_stt_engine(key)
        except Exception as exc:
            self._show_error(t("Kaldırılamadı"), str(exc))
            return
        self._refresh_models_page()
        self.status_label.setText(
            t("{label} bağlantısı kaldırıldı.", label=spec.label) if linked else t("{label} kaldırıldı.", label=spec.label)
        )

    # ---- STT engine & workflow ----------------------------------------------

    def _populate_stt_engine_combo(self) -> None:
        from app import hardware

        profile = hardware.detect()
        for attr in ("stt_engine_combo", "stt_generate_engine_combo"):
            combo = getattr(self, attr, None)
            if combo is None:
                continue
            combo.blockSignals(True)
            combo.clear()
            for spec in stt_registry.ordered():
                ok, reason = stt_registry.availability(
                    spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
                )
                label = f"{spec.label} ({t(spec.lang_badge)})"
                combo.addItem(label, spec.key)
                idx = combo.count() - 1
                tip_parts = [
                    f"{t(spec.quality_badge)} · {t(spec.speed_badge)}",
                    f"⏱ {t(spec.timestamp_label)} · {spec.size_label()} · {spec.license}",
                    t(spec.notice),
                ]
                if reason:
                    tip_parts.append(reason)
                combo.setItemData(idx, "\n".join(tip_parts), Qt.ItemDataRole.ToolTipRole)
                if not ok:
                    item = combo.model().item(idx)
                    if item is not None:
                        item.setEnabled(False)
            sel = combo.findData(self._stt_engine_name)
            if sel >= 0:
                combo.setCurrentIndex(sel)
            combo.blockSignals(False)

    def _sync_stt_combos(self, key: str) -> None:
        for attr in ("stt_engine_combo", "stt_generate_engine_combo"):
            combo = getattr(self, attr, None)
            if combo is None:
                continue
            idx = combo.findData(key)
            if idx >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(idx)
                combo.blockSignals(False)

    def _on_stt_engine_changed(self, _index: int = 0) -> None:
        if not hasattr(self, "stt_engine_combo"):
            return
        self._switch_stt_engine(self.stt_engine_combo.currentData())

    def _on_stt_generate_engine_changed(self, _index: int = 0) -> None:
        if not hasattr(self, "stt_generate_engine_combo"):
            return
        self._switch_stt_engine(self.stt_generate_engine_combo.currentData())

    def _switch_stt_engine(self, key: str | None) -> None:
        if key not in stt_registry.keys():
            return
        self._stt_engine_name = key
        self._sync_stt_combos(key)
        self._apply_stt_engine_ui_state(key)
        self._save_current_settings()

    def _on_stt_settings_lang_changed(self, _index: int = 0) -> None:
        if hasattr(self, "stt_live_lang_combo") and hasattr(self, "stt_language_combo"):
            val = self.stt_language_combo.currentData()
            idx = self.stt_live_lang_combo.findData(val)
            if idx >= 0:
                self.stt_live_lang_combo.blockSignals(True)
                self.stt_live_lang_combo.setCurrentIndex(idx)
                self.stt_live_lang_combo.blockSignals(False)

    def _on_stt_live_lang_changed(self, _index: int = 0) -> None:
        if hasattr(self, "stt_language_combo") and hasattr(self, "stt_live_lang_combo"):
            val = self.stt_live_lang_combo.currentData()
            idx = self.stt_language_combo.findData(val)
            if idx >= 0:
                self.stt_language_combo.blockSignals(True)
                self.stt_language_combo.setCurrentIndex(idx)
                self.stt_language_combo.blockSignals(False)

    def _on_stt_timestamps_toggled(self, checked: bool) -> None:
        spec = stt_registry.spec(self._stt_engine_name)
        if spec.timestamps:
            self._stt_timestamps_pref = bool(checked)
        self._apply_stt_engine_ui_state(self._stt_engine_name)

    def _apply_stt_engine_ui_state(self, key: str) -> None:
        spec = stt_registry.spec(key)
        for attr in ("stt_timestamps_cb", "stt_live_timestamps_cb"):
            cb = getattr(self, attr, None)
            if cb is not None:
                cb.blockSignals(True)
                if spec.timestamps:
                    cb.setEnabled(True)
                    cb.setChecked(bool(self._stt_timestamps_pref))
                else:
                    cb.setChecked(False)
                    cb.setEnabled(False)
                cb.blockSignals(False)
        if hasattr(self, "stt_timestamps_note"):
            if spec.timestamps:
                self.stt_timestamps_note.setText(
                    t("Açıkken cümle/parça zaman damgaları üretilir; SRT ve VTT dışa aktarımı açılır.")
                )
            else:
                self.stt_timestamps_note.setText(
                    t("Bu model zaman damgası üretmez; ayar otomatik kilitlendi.")
                )
        if hasattr(self, "stt_ts_status_pill"):
            if not spec.timestamps:
                self.stt_ts_status_pill.setText(t("Bu modelde yok"))
                self.stt_ts_status_pill.set_tone("neutral")
            elif self._stt_timestamps_pref:
                self.stt_ts_status_pill.setText(t("Açık"))
                self.stt_ts_status_pill.set_tone("success")
            else:
                self.stt_ts_status_pill.setText(t("Kapalı"))
                self.stt_ts_status_pill.set_tone("neutral")

    def on_stt_select_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            t("Ses veya video dosyası seç"),
            "",
            "Audio / Video (*.wav *.mp3 *.flac *.ogg *.opus *.m4a *.mp4 *.mkv *.webm);;All (*.*)",
        )
        if not path:
            return
        self._stt_audio_path = path
        self.stt_file_label.setText(Path(path).name)
        self.stt_file_label.setToolTip(path)
        self.status_label.setText(t("Seçili dosya: {name}", name=Path(path).name))

    def on_stt_toggle_record(self) -> None:
        from app.audio_recorder import MicRecorder

        if self._mic_recorder is None:
            self._mic_recorder = MicRecorder()

        if self._mic_recorder.is_recording:
            self._mic_timer.stop()
            try:
                wav_path = self._mic_recorder.stop(Path(self.output_dir) / "recordings")
            except Exception as exc:
                self.btn_stt_record.setText(t("Mikrofondan Kaydet"))
                self.stt_record_timer_label.setText("")
                self._show_error(t("Mikrofon hatası"), str(exc))
                return
            self.btn_stt_record.setText(t("Mikrofondan Kaydet"))
            self.stt_record_timer_label.setText("")
            self._stt_audio_path = str(wav_path)
            self.stt_file_label.setText(wav_path.name)
            self.stt_file_label.setToolTip(str(wav_path))
            self.status_label.setText(t("Mikrofon kaydı hazır: {name}", name=wav_path.name))
            return

        try:
            self._mic_recorder.start()
        except Exception as exc:
            self._show_error(t("Mikrofon hatası"), str(exc))
            return
        self.btn_stt_record.setText(t("Kaydı Durdur"))
        self.stt_record_timer_label.setText("● 00:00")
        self._mic_timer.start()
        self.status_label.setText(t("Mikrofon kaydı sürüyor…"))

    def _update_mic_timer(self) -> None:
        if self._mic_recorder is None or not self._mic_recorder.is_recording:
            self._mic_timer.stop()
            return
        secs = int(self._mic_recorder.elapsed_seconds)
        self.stt_record_timer_label.setText(f"● {secs // 60:02d}:{secs % 60:02d}")

    def on_transcribe(self) -> bool:
        if not self._stt_audio_path:
            QMessageBox.warning(self, t("Uyarı"), t("Önce bir ses veya video dosyası seçin."))
            return False
        if self._stt_worker and self._stt_worker.isRunning():
            QMessageBox.information(self, t("İşlem sürüyor"), t("Devam eden dönüştürme bitmeden yenisi başlatılamaz."))
            return False
        spec = stt_registry.spec(self._stt_engine_name)
        lang = self.stt_live_lang_combo.currentData() if hasattr(self, "stt_live_lang_combo") else "auto"
        use_ts = bool(spec.timestamps and self._stt_timestamps_pref)
        self.btn_transcribe.set_busy(True, t("Çevriliyor"))
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.status_label.setText(t("{label} ile yazıya çevriliyor…", label=spec.label))

        if self._stt_dialog is not None:
            old_dlg = self._stt_dialog
            self._stt_dialog = None
            old_dlg.close()
            old_dlg.deleteLater()
        self._stt_dialog = TranscribeDialog(spec.label, Path(self._stt_audio_path).name, self)
        self._stt_dialog.cancel_requested.connect(self.on_cancel_transcribe)
        self._stt_dialog.show()

        worker = TranscribeWorker(
            self._stt_engine_name,
            self._stt_audio_path,
            language=lang,
            timestamps=use_ts,
            parent=self,
        )
        self._stt_worker = worker
        worker.status.connect(self._on_stt_status)
        worker.progress.connect(self._on_stt_progress)
        worker.finished_ok.connect(self._on_stt_done)
        worker.cancelled.connect(self._on_stt_cancelled)
        worker.failed.connect(self._on_stt_failed)
        worker.finished.connect(self._on_stt_worker_finished)
        worker.start()
        return True

    def on_cancel_transcribe(self) -> None:
        if self._stt_worker and self._stt_worker.isRunning():
            self._stt_worker.request_cancel()
            self.status_label.setText(t("Dönüştürme durduruluyor…"))

    def _on_stt_status(self, message: str) -> None:
        self.status_label.setText(message)
        if self._stt_dialog:
            self._stt_dialog.add_status(message)

    def _on_stt_progress(self, percent: int, stage: str, detail: str) -> None:
        pct = max(0, min(100, int(percent)))
        self.progress.setRange(0, 1000)
        self.progress.setValue(pct * 10)
        text = f"{stage} — %{pct}" + (f" ({detail})" if detail else "")
        self.status_label.setText(text)
        if self._stt_dialog:
            self._stt_dialog.update_progress(pct, stage, detail)

    def _on_stt_cancelled(self, message: str) -> None:
        self._reset_progress()
        self.status_label.setText(message)
        if self._stt_dialog:
            self._stt_dialog.finish_error(message, cancelled=True)

    def _on_stt_done(self, result) -> None:
        from datetime import datetime
        from stt_engine import format_txt

        self._stt_result = result
        has_ts = bool(getattr(result, "has_timestamps", False))
        self.stt_output_edit.setPlainText(format_txt(result, include_timestamps=has_ts))
        self.btn_stt_save_srt.setEnabled(has_ts)
        self.btn_stt_save_vtt.setEnabled(has_ts)
        dur_sec = float(getattr(result, "duration_sec", 0.0) or 0.0)
        entry = {
            "kind": "stt",
            "path": self._stt_audio_path or "",
            "name": os.path.basename(self._stt_audio_path) if self._stt_audio_path else "stt",
            "text": getattr(result, "text", ""),
            "duration": f"{int(round(dur_sec))} sn" if dur_sec > 0 else "—",
            "engine": getattr(result, "engine_key", self._stt_engine_name),
            "language_id": getattr(result, "language", "auto"),
            "has_timestamps": has_ts,
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        self.history.append(entry)
        self.history = self.history[-100:]
        save_history(self.history)
        self._refresh_history_list()
        self._reset_progress()
        done_msg = t("Sesten yazıya dönüştürme tamamlandı.")
        self.status_label.setText(done_msg)
        if self._stt_dialog:
            self._stt_dialog.finish_ok(done_msg)

    def _on_stt_failed(self, message: str) -> None:
        self._reset_progress()
        self.status_label.setText(t("Dönüştürme tamamlanamadı."))
        if self._stt_dialog:
            self._stt_dialog.finish_error(message, cancelled=False)
        self._show_error(t("STT hatası"), message)

    def _on_stt_worker_finished(self) -> None:
        self.btn_transcribe.set_busy(False)
        worker = self.sender()
        if self._stt_worker is worker:
            self._stt_worker = None
        if worker is not None:
            worker.deleteLater()

    def on_stt_copy(self) -> None:
        text = self.stt_output_edit.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            self.status_label.setText(t("Metin panoya kopyalandı."))

    def on_stt_save(self, fmt: str) -> None:
        from stt_engine import TranscriptResult, format_json, format_srt, format_txt, format_vtt

        result = self._stt_result
        if result is None:
            raw_text = self.stt_output_edit.toPlainText().strip()
            if not raw_text:
                QMessageBox.warning(self, t("Uyarı"), t("Kaydedilecek metin yok."))
                return
            result = TranscriptResult(text=raw_text, engine_key=self._stt_engine_name)
        fmt = fmt.lower()
        if fmt == "srt":
            content = format_srt(result)
            filt = "SubRip (*.srt)"
        elif fmt == "vtt":
            content = format_vtt(result)
            filt = "WebVTT (*.vtt)"
        elif fmt == "json":
            content = format_json(result)
            filt = "JSON (*.json)"
        else:
            content = format_txt(result, include_timestamps=bool(self._stt_timestamps_pref and result.has_timestamps))
            filt = "Text (*.txt)"
        save_path, _ = QFileDialog.getSaveFileName(
            self,
            t("Çıktıyı kaydet"),
            f"transcript.{fmt}",
            filt,
        )
        if not save_path:
            return
        Path(save_path).write_text(content, encoding="utf-8")
        self.status_label.setText(t("Çıktı kaydedildi: {name}", name=Path(save_path).name))

    def on_open_models_folder(self) -> None:
        from app import paths as app_paths

        target = app_paths.models_dir()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            self._show_error(t("Klasör açılamadı"), t("{target} oluşturulamadı.", target=target))
            return
        self._open_folder(str(target))

    def _on_model_install(self, engine: str) -> None:
        """İndirmeyi arka planda başlat; ilerlemeyi karta yaz."""
        from app import engines as engine_registry
        from app.workers import ModelInstallWorker

        widgets = self._model_cards.get(engine)
        spec = engine_registry.spec(engine)
        if widgets is None:
            return
        from app import hardware

        profile = hardware.detect()
        usable, reason = engine_registry.availability(
            spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
        )
        if not usable:
            QMessageBox.information(self, t("Bu motor kullanılamaz"), reason)
            return
        if self._model_worker is not None and self._model_worker.isRunning():
            item = ("tts", engine)
            if item == self._active_model_download or item in self._model_download_queue:
                self.status_label.setText(t("{label} zaten indirme kuyruğunda.", label=spec.label))
                return
            self._model_download_queue.append(item)
            widgets["action"].setEnabled(False)
            if "cancel" in widgets:
                widgets["cancel"].setVisible(True)
            widgets["status"].setText(t("Kuyrukta"))
            widgets["status"].set_tone("info")
            self.status_label.setText(
                t("{label} indirme kuyruğuna eklendi (Sıra: {n}).", label=spec.label, n=len(self._model_download_queue))
            )
            return
        answer = QMessageBox.question(
            self,
            t("{label} indirilsin mi?", label=spec.label),
            t("Toplam indirme: {size}\n\n", size=spec.size_label()) +
            t("İndirme sırasında programı kullanmaya devam edebilirsiniz. ") +
            t("Durdurursanız kaldığı yerden devam eder."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._launch_tts_model_worker(engine)

    def _launch_tts_model_worker(self, engine: str) -> None:
        from app import engines as engine_registry
        from app.workers import ModelInstallWorker

        widgets = self._model_cards.get(engine)
        spec = engine_registry.spec(engine)
        if widgets is None:
            return
        widgets["progress"].setRange(0, 0)
        widgets["progress"].setValue(0)
        widgets["progress"].setVisible(True)
        widgets["action"].setEnabled(False)
        if "cancel" in widgets:
            widgets["cancel"].setVisible(True)
        widgets["status"].setText(t("İndiriliyor…"))
        widgets["status"].set_tone("info")
        self.btn_model_cancel.setVisible(True)
        self.status_label.setText(t("{label} indiriliyor…", label=spec.label))

        worker = ModelInstallWorker(engine)
        worker.progress.connect(self._on_model_progress)
        worker.message.connect(self._on_model_message)
        worker.ok.connect(self._on_model_installed)
        worker.failed.connect(self._on_model_failed)
        worker.cancelled.connect(self._on_model_cancelled)
        worker.finished.connect(self._on_model_worker_finished)
        self._active_model_download = ("tts", engine)
        self._model_worker = worker
        worker.start()

    def _start_next_queued_model_download(self) -> None:
        if not self._model_download_queue:
            return
        if self._model_worker is not None and self._model_worker.isRunning():
            return
        kind, key = self._model_download_queue.pop(0)
        if kind == "stt":
            self._launch_stt_model_worker(key)
        else:
            self._launch_tts_model_worker(key)

    def _on_cancel_card_download(self, kind: str, key: str) -> None:
        item = (kind, key)
        if item in self._model_download_queue:
            self._model_download_queue.remove(item)
            self._refresh_models_page()
            self.status_label.setText(t("Kuyruktan kaldırıldı."))
            return
        if item == self._active_model_download:
            self.on_cancel_model_install()

    def _on_model_progress(self, done, total, speed: float, remaining: float) -> None:
        if not hasattr(self, "_model_cards"):
            return
        done_i = int(done or 0)
        total_i = int(total or 0)
        for widgets in self._model_cards.values():
            if widgets["progress"].isVisible():
                if total_i > 0:
                    widgets["progress"].setRange(0, 100)
                    pct = min(100, int(done_i * 100 / total_i))
                    widgets["progress"].setValue(pct)
                    widgets["status"].setText(f"%{pct}")
                else:
                    widgets["progress"].setRange(0, 0)  # belirsiz
                    widgets["status"].setText(t("İndiriliyor…"))
                break
        if total_i > 0:
            text = t("İndiriliyor: {done} / {total}", done=format_bytes(done_i), total=format_bytes(total_i))
            if speed > 0:
                text += t(" · {speed}/sn", speed=format_bytes(int(speed)))
            if remaining:
                text += t(" · kalan ~{mm}:{ss}", mm=int(remaining // 60), ss=f"{int(remaining % 60):02d}")
            self.status_label.setText(text)

    def _on_model_message(self, text: str) -> None:
        self.status_label.setText(text)

    def _on_model_installed(self, engine: str, detail: str) -> None:
        self._active_model_download = None
        self.btn_model_cancel.setVisible(False)
        widgets = self._model_cards.get(engine, {})
        if widgets:
            widgets["progress"].setVisible(False)
            widgets["progress"].setRange(0, 100)
            if "cancel" in widgets:
                widgets["cancel"].setVisible(False)
        self._refresh_models_page()
        from app import engines as engine_registry

        self.status_label.setText(t("{label} kuruldu.", label=engine_registry.spec(engine).label))
        if self._model_download_queue:
            QTimer.singleShot(0, self._start_next_queued_model_download)

    def _on_model_failed(self, engine: str, message: str) -> None:
        self._active_model_download = None
        self.btn_model_cancel.setVisible(False)
        widgets = self._model_cards.get(engine, {})
        if widgets:
            widgets["progress"].setVisible(False)
            if "cancel" in widgets:
                widgets["cancel"].setVisible(False)
        self._refresh_models_page()
        self.status_label.setText(t("İndirme tamamlanamadı."))
        self._show_error(t("İndirme hatası"), message)
        if self._model_download_queue:
            QTimer.singleShot(0, self._start_next_queued_model_download)

    def _on_model_cancelled(self, engine: str) -> None:
        self._active_model_download = None
        self.btn_model_cancel.setVisible(False)
        widgets = self._model_cards.get(engine, {})
        if widgets:
            widgets["progress"].setVisible(False)
            if "cancel" in widgets:
                widgets["cancel"].setVisible(False)
        self._refresh_models_page()
        self.status_label.setText(t("İndirme durduruldu; kaldığı yerden devam eder."))
        if self._model_download_queue:
            QTimer.singleShot(0, self._start_next_queued_model_download)

    def _on_model_worker_finished(self) -> None:
        # The result signal arrives before run() returns. Release the QThread only after finished;
        # or the running worker thread is destroyed as the window closes.
        worker = self.sender()
        if self._model_worker is worker:
            self._model_worker = None
            self._active_model_download = None
        if worker is not None:
            worker.deleteLater()
        self._on_background_worker_finished()
        if self._model_worker is None and self._model_download_queue:
            QTimer.singleShot(0, self._start_next_queued_model_download)

    def on_cancel_model_install(self) -> None:
        if self._model_worker is not None and self._model_worker.isRunning():
            self._model_worker.request_cancel()
            self.status_label.setText(t("İndirme durduruluyor…"))

    def _on_model_remove(self, engine: str) -> None:
        from app import engines as engine_registry
        from app import model_manager

        spec = engine_registry.spec(engine)
        linked = model_manager.is_linked("tts", engine)
        if linked:
            title = t("{label} bağlantısı kaldırılsın mı?", label=spec.label)
            body = t("Yalnızca Voxora Studio bağlantısı kaldırılacak. Diskteki model dosyalarınız silinmez.")
        else:
            title = t("{label} kaldırılsın mı?", label=spec.label)
            body = (
                t("Motor dosyaları ve indirilen model ağırlıkları silinecek.\n\n")
                + t("Ürettiğiniz sesler ve ayarlarınız korunur. Yeniden kullanmak isterseniz tekrar indirmeniz gerekir.")
            )
        answer = QMessageBox.question(
            self,
            title,
            body,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            model_manager.remove_engine(engine)
        except Exception as exc:
            self._show_error(t("Kaldırılamadı"), str(exc))
            return
        # If the active engine was removed, fall back to the safe one.
        if self._engine_name == engine:
            self._engine_name = engine_registry.DEFAULT_ENGINE
            self._sync_engine_combos(engine_registry.DEFAULT_ENGINE)
            self._apply_engine_ui_state(self._engine_name)
            self._init_engine_async()
        self._refresh_models_page()
        self.status_label.setText(
            t("{label} bağlantısı kaldırıldı.", label=spec.label) if linked else t("{label} kaldırıldı.", label=spec.label)
        )

    def _on_tools_busy_changed(self, busy: bool) -> None:
        if not hasattr(self, "btn_compress_start"):
            return
        if busy:
            active_idx = self._tools_studio._active_index if hasattr(self, "_tools_studio") else None
            busy_label = t("Sıkıştırılıyor…") if active_idx == 0 else t("İşleniyor…")
            if isinstance(self.btn_compress_start, ActionButton):
                self.btn_compress_start.set_busy(True, busy_label)
            else:
                self.btn_compress_start.setEnabled(False)
        else:
            if isinstance(self.btn_compress_start, ActionButton):
                self.btn_compress_start.set_busy(False)
            self.btn_compress_start.setEnabled(True)
            self._sync_active_tool_action()

    def _on_tools_progress_updated(self, info) -> None:
        if hasattr(self, "activity_bar"):
            self.activity_bar.update_job(info)
        if hasattr(self, "progress"):
            if info.active:
                self.progress.hide()
                if info.percent is not None:
                    self.progress.setRange(0, 1000)
                    self.progress.setValue(int(round(max(0.0, min(100.0, float(info.percent))) * 10)))
                else:
                    self.progress.setRange(0, 0)
            else:
                self.progress.show()
                self.progress.setRange(0, 1)
                self.progress.setValue(1 if (not info.failed and info.percent == 100.0) else 0)

    def _on_activity_stop_requested(self, job_id: str) -> None:
        if job_id == "tools_studio" and hasattr(self, "_tools_studio"):
            self._tools_studio.request_cancel()

    def _sync_active_tool_action(self) -> None:
        if not hasattr(self, "_tool_stack") or not hasattr(self, "btn_compress_start"):
            return
        idx = self._tool_stack.currentIndex()
        label_key, icon_name, visible = TOOL_ACTION_SPECS.get(idx, ("", "info", False))
        self.btn_compress_start.setVisible(visible)
        if hasattr(self, "_tools_studio") and self._tools_studio.is_running():
            # Keep busy state intact while a background tool run is active.
            active_idx = self._tools_studio._active_index
            busy_label = t("Sıkıştırılıyor…") if active_idx == 0 else t("İşleniyor…")
            if isinstance(self.btn_compress_start, ActionButton):
                self.btn_compress_start.set_busy(True, busy_label)
            else:
                self.btn_compress_start.setEnabled(False)
            return
        if visible and label_key:
            self.btn_compress_start.setText(t(label_key))
            if hasattr(self.btn_compress_start, "set_icon_name"):
                self.btn_compress_start.set_icon_name(icon_name)

    def _switch_tool(self, index: int):
        if 0 <= index < self._tool_stack.count():
            self._tool_stack.setCurrentIndex(index)
            for i, button in enumerate(self._tool_buttons):
                button.setChecked(i == index)
            self._sync_active_tool_action()

    def _on_active_tool_action(self) -> None:
        idx = self._tool_stack.currentIndex() if hasattr(self, "_tool_stack") else 0
        if hasattr(self, "_tools_studio"):
            self._tools_studio.start_tool(idx)

    def _play_tool_output(self, path: str) -> None:
        if not path or not os.path.isfile(path):
            return
        try:
            audio_player.play_file(path)
            self.status_label.setText(t("Oynatılıyor: {name}", name=os.path.basename(path)))
        except Exception as exc:
            self._show_error(t("Ses çalınamadı"), str(exc))

    def _send_audio_to_stt(self, path: str) -> None:
        if not path or not os.path.isfile(path):
            return
        self._stt_audio_path = path
        if hasattr(self, "stt_file_label"):
            self.stt_file_label.setText(os.path.basename(path))
            self.stt_file_label.setToolTip(path)
        self._switch_page(0, animate=False)
        self._switch_production_mode(1)
        self.status_label.setText(t("STT için yüklendi: {name}", name=os.path.basename(path)))

    def _connect_ui_signals(self) -> None:
        self.btn_paste.clicked.connect(self.on_paste)
        self.btn_clean_text.clicked.connect(self.on_clean_text)
        self.text_edit.textChanged.connect(self.update_text_info)
        self.language_combo.currentIndexChanged.connect(self.update_settings_summary)
        self.language_combo.currentIndexChanged.connect(self._on_language_changed)
        self.speed_spin.valueChanged.connect(self.update_settings_summary)
        self.speed_spin.valueChanged.connect(self.update_text_info)
        self.pause_spin.valueChanged.connect(self.update_settings_summary)
        self.pause_spin.valueChanged.connect(self.update_text_info)
        self.preset_combo.currentIndexChanged.connect(self.update_settings_summary)
        self.btn_generate.clicked.connect(self.on_generate)
        self.btn_play.clicked.connect(self.on_play)
        self.btn_stop.clicked.connect(audio_player.stop)
        self.btn_save_wav.clicked.connect(self.on_save_wav)
        self.btn_save_mp3.clicked.connect(self.on_save_mp3)
        self.btn_select_voice.clicked.connect(self.on_select_voice)
        self.btn_play_voice.clicked.connect(self.on_play_voice)
        self.btn_sample_voice_text.clicked.connect(self.on_show_voice_sample_text)
        self.btn_clear_voice.clicked.connect(self.on_clear_voice)
        self.btn_select_output_dir.clicked.connect(self.on_select_output_dir)
        self.btn_open_output_dir.clicked.connect(self.on_open_output_dir)
        self.btn_reset_output_dir.clicked.connect(self.on_reset_output_dir)
        self.btn_apply_preset.clicked.connect(self.on_apply_preset)
        self.btn_restore_history.clicked.connect(self.on_restore_history_text)
        self.btn_regenerate_history.clicked.connect(self.on_regenerate_from_history)
        self.btn_play_history.clicked.connect(self.on_play_history)
        self.btn_open_history.clicked.connect(self.on_open_history)
        self.btn_delete_history.clicked.connect(self.on_delete_history)
        self.btn_bulk_delete_history.clicked.connect(self.on_bulk_delete_history)

        self.btn_queue_add.clicked.connect(self.on_queue_add)
        self.btn_queue_load.clicked.connect(self.on_queue_load_file)
        self.btn_queue_run.clicked.connect(self.on_queue_run)
        self.btn_queue_clear.clicked.connect(self.on_queue_clear)

        self.btn_compress_start.clicked.connect(self._on_active_tool_action)

    def _switch_page(self, index: int, *, animate: bool = True):
        """Show a workspace page and synchronize the sidebar selection."""
        if index < 0 or index >= self.pages.count():
            return
        previous_index = self.pages.currentIndex()
        self.pages.setCurrentIndex(index)
        self._page_action_stack.setCurrentIndex(index)
        title, subtitle = self._page_meta[index]
        self.page_header.set_text(t(title), t(subtitle))
        for button_index, button in enumerate(self._nav_buttons):
            button.setChecked(button_index == index)
            if button_index != index and button.hasFocus():
                button.clearFocus()

        if not animate or previous_index == index:
            return
        if self._page_transition is not None:
            self._page_transition.stop()
            previous_page = getattr(self, "_transition_page", None)
            if previous_page is not None:
                previous_page.setGraphicsEffect(None)

        page = self.pages.currentWidget()
        effect = QGraphicsOpacityEffect(page)
        page.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setStartValue(0.68)
        animation.setEndValue(1.0)
        animation.setDuration(150)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._page_transition = animation
        self._transition_page = page

        def finish_transition():
            page.setGraphicsEffect(None)
            if self._page_transition is animation:
                self._page_transition = None

        animation.finished.connect(finish_transition)
        animation.start()

    def _refresh_widget_style(self, widget: QWidget):
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()

    def _update_brand_lockup(self):
        if not hasattr(self, "brand_text"):
            return
        from app.theme import theme_tokens

        accent = theme_tokens(getattr(self, "_resolved_theme", "dark"))["colors"]["accent"]
        self.brand_text.setText(
            f'{BRAND_PRIMARY} <span style="color:{accent}">•</span> {BRAND_SECONDARY}'
        )

    def _refresh_theme_icons(self):
        """Refresh logo and semantic icons after a palette transition."""
        if hasattr(self, "brand_logo"):
            self.brand_logo.setPixmap(application_icon().pixmap(28, 28))
        self._update_brand_lockup()
        for button in self.findChildren(ActionButton):
            button.refresh_icon()
        if hasattr(self, "_nav_buttons"):
            for button, icon_name in zip(self._nav_buttons, self._nav_icon_names):
                button.setIcon(navigation_icon(icon_name))
        if hasattr(self, "_settings_cat_buttons") and hasattr(self, "_settings_cat_icon_names"):
            for button, icon_name in zip(self._settings_cat_buttons, self._settings_cat_icon_names):
                button.setIcon(navigation_icon(icon_name))
        if hasattr(self, "_tool_buttons") and hasattr(self, "_tool_icon_names"):
            for button, icon_name in zip(self._tool_buttons, self._tool_icon_names):
                button.setIcon(navigation_icon(icon_name))
        self._refresh_compress_result_colors()

    def _setup_shortcuts(self):
        """Pencere kapsamı klavye kısayolları."""
        shortcuts = [
            (QKeySequence("Ctrl+Return"), self.on_generate),
            (QKeySequence.StandardKey.Save, self.on_save_wav),
            (QKeySequence("Ctrl+Shift+S"), self.on_save_mp3),
            (QKeySequence("Ctrl+Shift+V"), self.on_select_voice),
        ]
        self._shortcuts = []  # GC guard
        for keyseq, slot in shortcuts:
            sc = QShortcut(keyseq, self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(slot)
            self._shortcuts.append(sc)

    def _set_button_tooltips(self):
        """Ana işlem butonlarına kısayol ipucu ekler."""
        self.btn_generate.setToolTip(t("Metni ses sentezine gönder (Ctrl+Enter)"))
        self.btn_save_wav.setToolTip(t("Son üretimi WAV olarak kaydet (Ctrl+S)"))
        self.btn_save_mp3.setToolTip(t("Son üretimi MP3 olarak kaydet (Ctrl+Shift+S)"))
        self.btn_select_voice.setToolTip(t("Referans ses örneği dosyası seç (Ctrl+Shift+V)"))

    # ---- engine selection -----------------------------------------------------

    def _populate_engine_combo_widget(self, combo: QComboBox, profile) -> None:
        combo.blockSignals(True)
        combo.clear()
        for spec in engine_registry.ordered():
            ok, reason = engine_registry.availability(
                spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
            )
            label = spec.label
            if not spec.bundled:
                label += f" — {spec.size_label()}"
            combo.addItem(label, spec.key)
            index = combo.count() - 1
            notes = [spec.tagline]
            if spec.notice:
                notes.append(spec.notice)
            if reason:
                notes.append(reason)
            combo.setItemData(index, "\n".join(t(n) for n in notes), Qt.ItemDataRole.ToolTipRole)
            if not ok:
                item = combo.model().item(index)
                if item is not None:
                    item.setEnabled(False)
        selected_idx = combo.findData(self._engine_name)
        if selected_idx >= 0:
            combo.setCurrentIndex(selected_idx)
        combo.setToolTip(
            t("Motor değişince model arka planda yeniden yüklenir.\n") +
            t("Gri öğeler bu bilgisayarda çalışamaz; nedeni üzerine gelince görünür.")
        )
        combo.blockSignals(False)

    def _populate_engine_combo(self):
        """Motor kutularını kayıttan doldur; donanıma uymayan öğeyi kilitle."""
        from app import hardware

        profile = hardware.detect()
        for attr in ("engine_combo", "generate_engine_combo"):
            combo = getattr(self, attr, None)
            if combo is not None:
                self._populate_engine_combo_widget(combo, profile)

    def _sync_engine_combos(self, engine_key: str) -> None:
        """Üretim ve Ayarlar motor kutularını sinyal tetiklemeden eşitle."""
        for attr in ("engine_combo", "generate_engine_combo"):
            combo = getattr(self, attr, None)
            if combo is None:
                continue
            index = combo.findData(engine_key)
            if index >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)

    def _on_engine_changed(self, _index: int = 0):
        """Ayarlar'daki motor değişti: arayüzü uygula ve motoru yeniden yükle."""
        if not hasattr(self, "engine_combo"):
            return
        self._switch_engine(self.engine_combo.currentData())

    def _on_generate_engine_changed(self, _index: int = 0):
        """Üretim sayfasındaki motor değişti: Ayarlar ile senkronize et ve yükle."""
        if not hasattr(self, "generate_engine_combo"):
            return
        self._switch_engine(self.generate_engine_combo.currentData())

    def _switch_engine(self, name: str | None) -> bool:
        if name not in engine_registry.keys():
            return False
        if name == self._engine_name:
            self._sync_engine_combos(self._engine_name)
            return True
        spec = engine_registry.spec(name)
        from app import hardware

        profile = hardware.detect()
        ok, reason = engine_registry.availability(
            spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
        )
        if not ok:
            QMessageBox.information(self, t("Bu motor kullanılamaz"), reason)
            self._revert_engine_combo()
            return False
        if self._synth_worker and self._synth_worker.isRunning():
            QMessageBox.information(
                self,
                t("Üretim sürüyor"),
                t("Motor değiştirmek için süren üretimin bitmesini bekleyin."),
            )
            self._revert_engine_combo()
            return False
        if spec.single_language:
            # Single-language engine: keep it to restore the language on exit.
            self._chatterbox_language_id = self.language_combo.currentData() or "tr"
        self._engine_name = name
        self._sync_engine_combos(name)
        self._apply_engine_ui_state(name)
        self._save_current_settings()
        self.status_label.setText(t("Ses motoru değiştiriliyor..."))
        self._init_engine_async()
        return True

    def _revert_engine_combo(self):
        """Seçicileri geçerli motora geri al (sinyal tetiklemeden)."""
        self._sync_engine_combos(self._engine_name)

    def _on_language_changed(self, _index: int = 0):
        """Dil tercihini izle (tek dilli motorda dil kilitlidir)."""
        if not engine_registry.spec(self._engine_name).single_language:
            self._chatterbox_language_id = self.language_combo.currentData() or "tr"

    def _chatterbox_only_widgets(self) -> tuple:
        """Yalnız çok dilli/klonlayan motorlarda anlamlı ayar widget'ları."""
        return (
            self.preset_combo,
            self.btn_apply_preset,
            self.exaggeration_spin,
            self.cfg_spin,
            self.temperature_spin,
            self.repetition_spin,
        )

    def _apply_engine_ui_state(self, engine_name: str):
        """Seçili motora göre arayüzü ayarla.

        Tek dilli motor (EMA): dil kilitlenir, referans ses düğmeleri ve
        örnekleme parametreleri kapanır; hız ve duraklama geçerli kalır.
        Çok dilli motor: dil açılır, ses profili kullanılabilir.
        """
        spec = engine_registry.spec(engine_name)
        self._engine_name = spec.key
        simple = spec.single_language

        preferred = spec.languages[0] if simple else self._chatterbox_language_id
        index = self.language_combo.findData(preferred)
        if index >= 0 and self.language_combo.currentIndex() != index:
            self.language_combo.blockSignals(True)
            self.language_combo.setCurrentIndex(index)
            self.language_combo.blockSignals(False)
        self._update_language_tooltip()
        self.language_combo.setEnabled(not simple)

        for widget in self._chatterbox_only_widgets():
            widget.setEnabled(not simple)

        if hasattr(self, "voice_design_card"):
            self.voice_design_card.setVisible(bool(spec.voice_design))
        if hasattr(self, "voice_card"):
            if not spec.cloning:
                self.voice_card.set_text(
                    t("Ses Profili"),
                    t("{label} sabit bir sesle okur; referans ses kullanılmaz.", label=spec.label),
                )
                self.voice_label.setText(t("{label} — sabit ses (referans gerekmez)", label=spec.label))
            else:
                self.voice_card.set_text(
                    t("Ses Profili"), t("Referans ses yoksa varsayılan ses kullanılır.")
                )
                if self.voice_prompt_path:
                    self._set_voice_prompt(self.voice_prompt_path, save=False)
                else:
                    self.voice_label.setText(t("Ses örneği seçilmedi"))

        has_voice = bool(self.voice_prompt_path)
        self.btn_select_voice.setEnabled(spec.cloning)
        self.btn_sample_voice_text.setEnabled(spec.cloning)
        self.btn_play_voice.setEnabled(spec.cloning and has_voice)
        self.btn_clear_voice.setEnabled(spec.cloning and has_voice)
        self.update_settings_summary()

    def _needs_voice_warning(self) -> bool:
        """Referans ses uyarısı yalnız klonlayan motorda ve ses örneği yokken."""
        return (
            engine_registry.spec(self._engine_name).cloning
            and not self.voice_prompt_path
            and not self._voice_warning_dismissed
        )

    def _refresh_engine_combo_enabled(self, busy: bool | None = None):
        """Motor seçiciler yalnız boştayken ve yükleme bitince kullanılabilir."""
        if busy is None:
            busy = bool(self._synth_worker and self._synth_worker.isRunning())
        enabled = not busy and not self._engine_loading
        for attr in ("engine_combo", "generate_engine_combo"):
            combo = getattr(self, attr, None)
            if combo is not None:
                combo.setEnabled(enabled)

    # ---- engine lifecycle ---------------------------------------------

    def _init_engine_async(self):
        """Model yükleme uzun sürebilir; ayrı thread."""
        old_dialog = getattr(self, "_model_dialog", None)
        if old_dialog is not None:
            self._model_dialog = None
            try:
                old_dialog.close()
                old_dialog.deleteLater()
            except RuntimeError:
                pass

        old_loader = getattr(self, "_loader", None)
        if old_loader is not None and old_loader.isRunning():
            retired = getattr(self, "_retired_loaders", None)
            if retired is None:
                retired = []
                self._retired_loaders = retired
            if old_loader not in retired:
                retired.append(old_loader)
                old_loader.finished.connect(
                    lambda w=old_loader: self._on_retired_loader_finished(w)
                )

        self._loader_seq += 1
        seq = self._loader_seq
        self._engine_loading = True
        self._refresh_engine_combo_enabled(busy=False)
        if not getattr(self, "_first_run_pending", False):
            self._model_dialog = ModelLoadDialog(self)
            spec = engine_registry.spec(self._engine_name)
            self._model_dialog.add_status(t("Uygulama açıldı. {label} hazırlanıyor.", label=spec.label))
            self._model_dialog.show()

        loader = EngineLoader(engine_name=self._engine_name)
        self._loader = loader
        loader.status.connect(lambda message, s=seq: self._on_engine_status(message) if s == self._loader_seq else None)
        loader.ok.connect(lambda engine, s=seq: self._on_engine_ready(engine) if s == self._loader_seq else None)
        loader.fail.connect(lambda msg, s=seq: self._on_engine_failed(msg) if s == self._loader_seq else None)
        loader.finished.connect(self._on_background_worker_finished)
        loader.start()

    def _on_retired_loader_finished(self, worker: QThread) -> None:
        retired = getattr(self, "_retired_loaders", None)
        if retired is not None and worker in retired:
            retired.remove(worker)
        try:
            worker.deleteLater()
        except RuntimeError:
            pass
        self._on_background_worker_finished()

    def _on_engine_status(self, message: str):
        self.status_label.setText(message)
        self.engine_status_pill.setText(t("HAZIRLANIYOR"))
        self.engine_status_pill.set_tone("info")
        if hasattr(self, "_model_dialog") and self._model_dialog:
            self._model_dialog.add_status(message)

    def _on_engine_ready(self, engine):
        self.engine = engine
        self._engine_loading = False
        self._engine_name = getattr(engine, "engine_name", self._engine_name)
        self._sync_engine_combos(self._engine_name)
        self._apply_engine_ui_state(self._engine_name)
        self._refresh_engine_combo_enabled(busy=False)
        display = getattr(engine, "display_name", type(engine.engine).__name__)
        message = t("Hazır - {display} ({device})", display=display, device=engine.device_name)
        self.status_label.setText(message)
        self.engine_status_pill.setText(t("HAZIR"))
        self.engine_status_pill.set_tone("success")
        self._reset_progress()
        self._set_engine_actions_enabled(True)
        self._refresh_system_labels()
        if hasattr(self, "_model_dialog") and self._model_dialog:
            self._model_dialog.finish_ok(message)

    def _on_engine_failed(self, msg: str):
        message = t("Motor yüklenemedi:\n{msg}", msg=msg)
        self.engine = None
        self._engine_loading = False
        self._refresh_engine_combo_enabled(busy=False)
        self.status_label.setText(t("Motor yüklenemedi."))
        self.engine_status_pill.setText(t("HATA"))
        self.engine_status_pill.set_tone("danger")
        self._reset_progress()
        self._set_engine_actions_enabled(False)
        self._refresh_system_labels()
        if hasattr(self, "_model_dialog") and self._model_dialog:
            self._model_dialog.finish_error(message)
        self._show_error("Hata", message)

    def _friendly_error(self, msg: str) -> str:
        lower = msg.lower()
        if "cuda" in lower or "gpu" in lower:
            if engine_registry.spec(self._engine_name).requires_cuda:
                return t("Bu motor NVIDIA / CUDA gerektirir. CPU ile çalıştırılamaz.")
            return t("GPU kullanılamadı veya CUDA tarafında sorun oluştu. CPU ile tekrar denenebilir.")
        if "audio_prompt" in lower or "librosa" in lower or "soundfile" in lower:
            return t("Ses örneği okunamadı. Daha kısa, temiz bir WAV/MP3 dosyası deneyebilirsin.")
        if "memory" in lower or "out of memory" in lower:
            return t("Bellek yetersiz kaldı. Metni kısaltmayı veya daha az parçayla denemeyi deneyebilirsin.")
        if "unsupported language" in lower:
            return t("Seçilen dil model tarafından desteklenmedi. Ayarlar sekmesinden başka bir dil seç.")
        if "connection" in lower or "max retries" in lower or "timed out" in lower or "offline" in lower:
            return t("İnternet bağlantısı kurulamadı. Model ilk kez indirilecekse bağlantı gerekir; sonraki çalıştırmalar çevrimdışı olabilir.")
        if "model" in lower or "pretrained" in lower or "snapshot" in lower:
            return t("Model yüklenemedi. İnternet bağlantısı, kurulum veya model dosyaları kontrol edilmeli.")
        return t("İşlem tamamlanamadı. Ayrıntı aşağıda.")

    def _show_error(self, title: str, msg: str):
        friendly = self._friendly_error(str(msg))
        body = t("{friendly}\n\nAyrıntı:\n{msg}", friendly=friendly, msg=msg)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(body)
        ok_btn = box.addButton(t("Tamam"), QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(ok_btn)
        box.setEscapeButton(ok_btn)
        for label in box.findChildren(QLabel):
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid = box.layout()
        if isinstance(grid, QGridLayout):
            grid.addItem(
                QSpacerItem(460, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding),
                grid.rowCount(),
                0,
                1,
                grid.columnCount(),
            )
        box.exec()

    def closeEvent(self, event):
        # Shared preference: t("Minimize to tray on close"). Without a tray icon
        # minimizing is impossible (the user would lose the app) → quit.
        if not self._close_finalized and self._should_minimize_to_tray():
            self._save_before_close()
            event.ignore()
            self.hide()
            self._notify_minimized_to_tray()
            return
        if self._close_finalized:
            if hasattr(self, "_tools_studio"):
                self._tools_studio.stop()
            if getattr(self, "_mic_recorder", None) is not None and self._mic_recorder.is_recording:
                self._mic_timer.stop()
                self._mic_recorder.abort()
            self._settings_saved_on_close = False
            self._save_before_close()
            audio_player.stop()
            event.accept()
            return
        workers = [
            self._loader,
            self._synth_worker,
            self._compress_worker,
            self._model_worker,
            self._stt_worker,
            getattr(getattr(self, "_tools_studio", None), "_worker", None),
            *self._retiring_workers,
            *(getattr(self, "_retired_loaders", []) or ()),
        ]
        running = any(worker and worker.isRunning() for worker in workers)
        if self._update_worker is not None and self._update_worker.isRunning() \
                and not self._close_requested:
            # Never leave a download/write half-done; cancel when the user closes.
            self._update_worker.request_cancel()
            self._update_worker.wait(5000)
        if getattr(self, "_auto_scan_timer", None) is not None:
            self._auto_scan_timer.stop()
        if getattr(self, "_auto_scan_worker", None) is not None and self._auto_scan_worker.isRunning():
            self._auto_scan_worker.request_cancel()
            self._auto_scan_worker.wait(2000)
        if running and not self._close_requested:
            reply = QMessageBox.question(
                self,
                t("İşlemler devam ediyor"),
                t("Arka plan işlemleri güvenli şekilde durdurulduktan sonra program kapatılacak. Devam edilsin mi?"),
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self._close_requested = True
            self._queue_running = False
            if self._synth_worker and self._synth_worker.isRunning():
                self._synth_cancel_requested = True
                self._synth_worker.request_cancel()
            if self._compress_worker and self._compress_worker.isRunning():
                self._compress_worker.request_cancel()
            if self._model_worker and self._model_worker.isRunning():
                self._model_worker.request_cancel()
            if hasattr(self, "_tools_studio") and self._tools_studio.is_running():
                self._tools_studio.request_cancel()
            self.status_label.setText(t("Çalışan işlem tamamlanınca program kapatılacak..."))
            event.ignore()
            return
        if running:
            event.ignore()
            return
        self._close_finalized = True
        self._settings_saved_on_close = False
        self._save_before_close()
        audio_player.stop()
        event.accept()

    def _save_before_close(self):
        if self._settings_saved_on_close:
            return
        disk = load_settings()
        merged = dict(disk if isinstance(disk, dict) else {})
        merged.update(self.settings or {})
        if isinstance(disk, dict) and "custom_model_paths" in disk:
            merged["custom_model_paths"] = disk["custom_model_paths"]
        merged.update(self._current_ui_settings())
        merged["production_count"] = self.production_count
        self.settings = merged
        save_settings(merged)
        save_history(self.history)
        self._settings_saved_on_close = True

    def _retire_synth_worker(self) -> None:
        worker = self._synth_worker
        self._synth_worker = None
        if worker is None:
            return
        if worker.isRunning():
            self._retiring_workers.append(worker)
        else:
            worker.deleteLater()

    def _on_synth_worker_finished(self, worker: QThread) -> None:
        if worker in self._retiring_workers:
            self._retiring_workers.remove(worker)
        if self._synth_worker is worker:
            self._synth_worker = None
        worker.deleteLater()
        self._on_background_worker_finished()

    def _on_background_worker_finished(self):
        if self._close_requested:
            workers = [
                self._loader,
                self._synth_worker,
                self._compress_worker,
                self._model_worker,
                self._stt_worker,
                getattr(getattr(self, "_tools_studio", None), "_worker", None),
                *self._retiring_workers,
                *(getattr(self, "_retired_loaders", []) or ()),
            ]
            if not any(worker and worker.isRunning() for worker in workers):
                self._close_finalized = True
                self.close()

    def on_paste(self):
        text = QApplication.clipboard().text().strip()
        if not text:
            QMessageBox.information(self, t("Pano boş"), t("Panoda yapıştırılacak metin bulunamadı."))
            return
        self.text_edit.setPlainText(text)
        self.status_label.setText(t("Panodaki metin üretim alanına yapıştırıldı."))
        self.update_text_info()

    def on_clean_text(self):
        original = self.text_edit.toPlainText()
        cleaned = self._clean_text(original)
        self.text_edit.setPlainText(cleaned)
        self.status_label.setText(t("Metin temizlendi."))

    def _clean_text(self, text: str) -> str:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"([A-Za-zÇĞİÖŞÜçğıöşü])-\n([A-Za-zÇĞİÖŞÜçğıöşü])", r"\1\2", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"(?<![.!?…:;])\n(?!\n)", " ", text)
        text = re.sub(r" +\n", "\n", text)
        text = re.sub(r"\n +", "\n", text)
        return text.strip()

    def update_text_info(self):
        if not hasattr(self, "text_stats_label"):
            return
        text = self.text_edit.toPlainText().strip()
        chars = len(text)
        words = len(re.findall(r"\S+", text))
        parts = len(chunker.split_into_chunks(text)) if text else 0
        speed = self.speed_spin.value() if hasattr(self, "speed_spin") else 1.0
        pause = self.pause_spin.value() if hasattr(self, "pause_spin") else 0.0
        min_seconds, max_seconds = self._estimate_duration_range(words, parts, speed, pause)
        if words == 0:
            duration = t("0 sn")
        elif max_seconds < 60:
            duration = t("{min}-{max} sn", min=min_seconds, max=max_seconds)
        else:
            duration = t("{min}-{max} dk", min=min_seconds // 60, max=max_seconds // 60)
        self.text_stats_label.setText(
            t("{chars} karakter • {words} kelime • {parts} parça • ~{duration}", chars=chars, words=words, parts=parts, duration=duration)
        )

    def _estimate_duration_range(
        self,
        words: int,
        parts: int = 0,
        speed: float = 1.0,
        pause: float = 0.0,
    ) -> tuple[int, int]:
        return estimate_duration_range(words, parts, speed, pause)

    def update_settings_summary(self):
        if not hasattr(self, "settings_summary_label"):
            return
        language = self.language_combo.currentText().split(" (")[0]
        speed = self.speed_spin.value()
        pause = self.pause_spin.value()
        spec = engine_registry.spec(self._engine_name)
        if spec.single_language:
            self.settings_summary_label.setText(
                f"{spec.label} • {language} • {speed:.2f}x • " +
                t("Duraklama {pause} sn", pause=f"{pause:.2f}") + " • " + t("Tek ses")
            )
            return
        preset = self.preset_combo.currentData()
        if spec.cloning:
            voice = t("Ses örneği var") if self.voice_prompt_path else t("Varsayılan ses")
        else:
            voice = t("Ses tasarımı")
        self.settings_summary_label.setText(
            f"{spec.label} • {language} • {t(preset)} • {speed:.2f}x • " +
            t("Duraklama {pause} sn", pause=f"{pause:.2f}") + f" • {voice}"
        )

    def _load_saved_settings(self):
        settings = self.settings or {}
        # Shared desktop options: boxes show the saved state.
        controller = getattr(self, "_autostart_controller", None)
        if controller is not None:
            self._autostart_cb.setChecked(controller.is_enabled())
        tray_option = getattr(self, "_tray_option", None)
        if tray_option is not None:
            self._tray_cb.setChecked(tray_option.is_enabled())
        preset = settings.get("preset", "Anlatıcı")
        preset_index = self.preset_combo.findData(preset)
        if preset_index >= 0:
            self.preset_combo.setCurrentIndex(preset_index)
        language = settings.get("language_id", "tr")
        index = self.language_combo.findData(language)
        if index >= 0:
            self.language_combo.setCurrentIndex(index)
        self.speed_spin.setValue(_saved_float(settings, "speed", self.speed_spin.value()))
        self.exaggeration_spin.setValue(
            _saved_float(settings, "exaggeration", self.exaggeration_spin.value()))
        self.cfg_spin.setValue(_saved_float(settings, "cfg_weight", self.cfg_spin.value()))
        self.temperature_spin.setValue(
            _saved_float(settings, "temperature", self.temperature_spin.value()))
        self.repetition_spin.setValue(
            _saved_float(settings, "repetition_penalty", self.repetition_spin.value()))
        self.pause_spin.setValue(
            _saved_float(settings, "pause_between_chunks", self.pause_spin.value()))
        fmt = str(settings.get("output_format") or DEFAULT_OUTPUT_FORMAT)
        self._output_format = fmt if fmt in VALID_OUTPUT_FORMATS else DEFAULT_OUTPUT_FORMAT
        self._quality_by_format = {
            OUTPUT_FORMAT_WAV: "",
            OUTPUT_FORMAT_MP3: str(settings.get("mp3_bitrate") or DEFAULT_MP3_BITRATE),
            OUTPUT_FORMAT_OPUS: str(settings.get("opus_bitrate") or DEFAULT_OPUS_BITRATE),
        }
        self._refresh_format_tiles()
        self._refresh_quality_options()
        self._auto_play_after_synth = bool(settings.get("auto_play_after_synth", False))
        if hasattr(self, "_auto_play_cb"):
            self._auto_play_cb.blockSignals(True)
            self._auto_play_cb.setChecked(self._auto_play_after_synth)
            self._auto_play_cb.blockSignals(False)
        theme = settings.get("theme", "dark")
        theme_index = self.theme_combo.findData(theme)
        if theme_index >= 0:
            self.theme_combo.setCurrentIndex(theme_index)
        output_dir = settings.get("output_dir")
        if output_dir:
            self._set_output_dir(output_dir, save=False)
        else:
            self._refresh_output_dir_label()
        voice_path = settings.get("audio_prompt_path") or settings.get("voice_prompt_path")
        if voice_path and os.path.exists(voice_path):
            self._set_voice_prompt(voice_path, save=False)

        # Compression settings
        self.compress_output_dir = settings.get("compress_output_dir") or None
        if self.compress_output_dir and hasattr(self, "compress_output_label"):
            self.compress_output_label.setText(self.compress_output_dir)
            self.compress_output_label.setProperty("muted", False)
            self._refresh_widget_style(self.compress_output_label)
        if hasattr(self, "_tools_studio") and self._tools_studio.panel(0) is not None:
            self._tools_studio.panel(0).output_dir_edit.setText(self.compress_output_dir or "")
        cb = settings.get("compress_bitrate")
        if cb and hasattr(self, "compress_bitrate_combo"):
            idx = self.compress_bitrate_combo.findData(cb)
            if idx >= 0:
                self.compress_bitrate_combo.setCurrentIndex(idx)

        # Speech engine (ema | chatterbox | voxcpm2) and the multilingual engine's language pick
        engine = str(settings.get("engine", engine_registry.DEFAULT_ENGINE))
        if engine not in engine_registry.keys():
            engine = engine_registry.DEFAULT_ENGINE
        else:
            # When the saved engine cannot run on this hardware anymore (e.g. VoxCPM2
            # on a CUDA-less machine) fall back to the default: never meet an error at startup.
            from app import hardware

            profile = hardware.detect()
            ok, _reason = engine_registry.availability(
                engine_registry.spec(engine),
                cuda=profile.cuda,
                disk_free_gb=profile.disk_free_gb,
            )
            if not ok:
                engine = engine_registry.DEFAULT_ENGINE
        self._chatterbox_language_id = str(
            settings.get("chatterbox_language_id") or settings.get("language_id", "tr")
        )
        self._sync_engine_combos(engine)
        self._apply_engine_ui_state(engine)

        # STT saved settings
        stt_key = str(settings.get("stt_engine", stt_registry.DEFAULT_STT_ENGINE))
        if stt_key not in stt_registry.keys():
            stt_key = stt_registry.DEFAULT_STT_ENGINE
        self._stt_engine_name = stt_key
        self._stt_timestamps_pref = bool(settings.get("stt_timestamps", True))
        self._sync_stt_combos(stt_key)
        stt_lang = str(settings.get("stt_language", "auto"))
        for attr in ("stt_language_combo", "stt_live_lang_combo"):
            combo = getattr(self, attr, None)
            if combo is not None:
                idx = combo.findData(stt_lang)
                if idx >= 0:
                    combo.blockSignals(True)
                    combo.setCurrentIndex(idx)
                    combo.blockSignals(False)
        stt_fmt = str(settings.get("stt_output_format", "txt"))
        if hasattr(self, "stt_format_combo"):
            idx = self.stt_format_combo.findData(stt_fmt)
            if idx >= 0:
                self.stt_format_combo.setCurrentIndex(idx)
        self._apply_stt_engine_ui_state(stt_key)

        self.update_settings_summary()

    def _save_current_settings(self):
        if not hasattr(self, "language_combo"):
            return
        disk = load_settings()
        merged = dict(disk if isinstance(disk, dict) else {})
        merged.update(self.settings or {})
        if isinstance(disk, dict) and "custom_model_paths" in disk:
            merged["custom_model_paths"] = disk["custom_model_paths"]
        merged.update(self._current_ui_settings())
        self.settings = merged
        save_settings(merged)

    def on_save_settings_clicked(self) -> None:
        """Ayarları kaydet, gerekiyorsa seçili motoru yükle ve onay şeridi göster."""
        self._save_current_settings()
        selected_engine = self.engine_combo.currentData() if hasattr(self, "engine_combo") else self._engine_name
        active_engine = getattr(self.engine, "engine_name", None)
        if selected_engine in engine_registry.keys() and selected_engine != active_engine and not self._engine_loading:
            if selected_engine != self._engine_name:
                self._switch_engine(selected_engine)
            else:
                self._sync_engine_combos(selected_engine)
                self._init_engine_async()
        self.update_settings_summary()
        self.status_label.setText(t("Ayarlar kaydedildi."))
        if hasattr(self, "save_banner") and self.save_banner is not None:
            self.save_banner.show_saved(t("Ayarlar kaydedildi"))
        from app.ui_sounds import play_ui_sound

        play_ui_sound("save")

    def _set_option(self, key: str, value) -> None:
        """Tek bir ayarı kaydet (ortak masaüstü seçenekleri için)."""
        disk = load_settings()
        settings = dict(disk if isinstance(disk, dict) else {})
        settings.update(self.settings or {})
        if isinstance(disk, dict) and "custom_model_paths" in disk:
            settings["custom_model_paths"] = disk["custom_model_paths"]
        settings[key] = value
        save_settings(settings)
        self.settings = settings

    def _maybe_show_first_run(self) -> None:
        """İlk açılış sihirbazını göster (yalnız bir kez, motor yoksa).

        ``exec()`` DEĞİL ``show()``: modal çağrı ana olay döngüsünü iç içe
        çalıştırır ve sihirbaz açıkken programın geri kalanı kilitlenir. Model
        yükleme ve güncelleme denetimi arka planda sürmeli. Sihirbaz modal
        değildir; kullanıcı ana pencereyi kullanmaya devam edebilir.
        """
        from app import first_run

        try:
            if not first_run.should_show():
                self._first_run_pending = False
                return
            dialog = first_run.FirstRunDialog(self)
            dialog.setModal(False)
            dialog.selected.connect(self._on_first_run_selected)
            dialog.finished.connect(self._on_first_run_closed)
            dialog.finished.connect(dialog.deleteLater)
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            self._first_run_dialog = dialog
        except Exception:
            # The app must run even when the wizard cannot open; the Models tab exists.
            self._first_run_pending = False
            log.exception("İlk açılış sihirbazı açılamadı")

    def _on_first_run_closed(self, _result: int = 0) -> None:
        self._first_run_pending = False
        self._first_run_dialog = None

    def _on_first_run_selected(self, engine: str) -> None:
        """Sihirbazda motor seçildi: kurulu değilse indir, sonra etkinleştir."""
        from app import engines as engine_registry
        from app import model_manager

        self._first_run_pending = False
        if not engine:
            self.status_label.setText(
                t("Motor seçilmedi. Modeller sekmesinden indirebilirsiniz.")
            )
            return
        spec = engine_registry.spec(engine)
        state = model_manager.state_for(spec.key)
        self._sync_engine_combos(spec.key)
        if state.installed:
            prev_engine = self._engine_name
            self._engine_name = spec.key
            self._apply_engine_ui_state(spec.key)
            self._save_current_settings()
            if (prev_engine == spec.key and self._engine_loading) or (
                self.engine is not None
                and getattr(self.engine, "engine_name", None) == spec.key
            ):
                return
            self._init_engine_async()
            return
        # Downloads progress in the Models tab; the user is pointed there.
        self._switch_page(3, animate=False)
        self._on_model_install(spec.key)

    def _build_tray(self):
        """Sistem tepsisi simgesi: göster / ayarlar / çık.

        "Kapatılınca tepsiye küçült" tercihi bu simgeye bağlıdır; simge
        olmadan küçültme uygulanamaz.
        """
        from PyQt6.QtGui import QAction
        from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

        if getattr(self, "_tray_icon", None) is not None:
            return self._tray_icon

        tray = QSystemTrayIcon(application_icon(), self)
        menu = QMenu()
        show_action = QAction(t("Voxora Studio'yu göster"), self)
        show_action.triggered.connect(self._restore_from_tray)
        settings_action = QAction(t("Ayarlar"), self)
        settings_action.triggered.connect(self._open_settings)
        quit_action = QAction(t("Çıkış"), self)
        quit_action.triggered.connect(self._quit_from_tray)
        self._tray_show_action = show_action
        self._tray_settings_action = settings_action
        self._tray_quit_action = quit_action
        menu.addAction(show_action)
        menu.addAction(settings_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray_icon = tray
        return tray

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._restore_from_tray()

    def _restore_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _open_settings(self):
        self._restore_from_tray()
        labels = getattr(self, "_nav_labels", [])
        if "Ayarlar" in labels:
            self._switch_page(labels.index("Ayarlar"))

    def _quit_from_tray(self):
        # Tepsiden çıkış da normal kapanış akışından geçmeli: çalışan işçi
        # koruması atlanmamalı, geçmiş ve sayaç son haliyle kaydedilmeli.
        tray = getattr(self, "_tray_icon", None)
        if tray is not None:
            tray.hide()
        self.show()
        self.raise_()
        self.close()

    def _notify_minimized_to_tray(self) -> None:
        """Tepsiye küçüldüğünde sesli sistem bildirimi göster."""
        tray = getattr(self, "_tray_icon", None)
        if tray is not None and tray.isVisible():
            try:
                tray.showMessage(
                    DISPLAY_NAME,
                    t("Voxora Studio sistem tepsisine küçültüldü. Arka planda çalışmaya devam ediyor."),
                    QSystemTrayIcon.MessageIcon.Information,
                    4000,
                )
            except (AttributeError, RuntimeError):
                log.debug("Tepsi bildirimi gösterilemedi", exc_info=True)
        from app.ui_sounds import play_ui_sound

        play_ui_sound("tray")

    def _should_minimize_to_tray(self) -> bool:
        """Kapatma olayında pencereyi gizlemeli miyiz?

        Tepsi simgesi yoksa küçültme uygulanamaz: kullanıcı uygulamayı
        kaybeder ve geri getiremez.
        """
        tray = getattr(self, "_tray_icon", None)
        tray_available = tray is not None and tray.isVisible()
        option = getattr(self, "_tray_option", None)
        if option is None:
            return False
        return option.should_minimize(tray_available=tray_available)

    def _on_auto_play_toggled(self, checked: bool) -> None:
        self._auto_play_after_synth = bool(checked)
        self._save_current_settings()

    def _current_ui_settings(self) -> dict:
        return {
            "engine": self.engine_combo.currentData() if hasattr(self, "engine_combo") else DEFAULT_ENGINE,
            "chatterbox_language_id": self._chatterbox_language_id,
            "preset": self.preset_combo.currentData(),
            "language_id": self.language_combo.currentData(),
            "exaggeration": self.exaggeration_spin.value(),
            "cfg_weight": self.cfg_spin.value(),
            "audio_prompt_path": self.voice_prompt_path,
            "temperature": self.temperature_spin.value(),
            "repetition_penalty": self.repetition_spin.value(),
            "min_p": 0.05,
            "top_p": 1.0,
            "speed": self.speed_spin.value(),
            "pause_between_chunks": self.pause_spin.value(),
            "output_format": getattr(self, "_output_format", DEFAULT_OUTPUT_FORMAT),
            "mp3_bitrate": (getattr(self, "_quality_by_format", None) or {}).get(OUTPUT_FORMAT_MP3, DEFAULT_MP3_BITRATE),
            "opus_bitrate": (getattr(self, "_quality_by_format", None) or {}).get(OUTPUT_FORMAT_OPUS, DEFAULT_OPUS_BITRATE),
            "auto_play_after_synth": bool(getattr(self, "_auto_play_after_synth", False)),
            "theme": self.theme_combo.currentData() if hasattr(self, "theme_combo") else "dark",
            "ui_language": ui_language(),
            "stt_engine": self._stt_engine_name,
            "stt_language": self.stt_language_combo.currentData() if hasattr(self, "stt_language_combo") else "auto",
            "stt_timestamps": bool(self._stt_timestamps_pref),
            "stt_output_format": self.stt_format_combo.currentData() if hasattr(self, "stt_format_combo") else "txt",
            "production_count": self.production_count,
            "output_dir": self.output_dir,
            "compress_output_dir": self.compress_output_dir if hasattr(self, "compress_output_dir") else None,
            "compress_bitrate": self.compress_bitrate_combo.currentData() if hasattr(self, "compress_bitrate_combo") else "48k",
            "update_last_check": self._update_last_check,
        }

    def _apply_voice_design(self, text: str) -> str:
        """Ses tasarımı tarifini metnin başına parantez içinde ekle.

        Yalnız ses tasarımı destekleyen motorlarda ve tarif doluysa uygulanır.
        Kullanıcı metne zaten parantezle başladıysa dokunulmaz.
        """
        if not hasattr(self, "voice_design_edit"):
            return text
        if not engine_registry.spec(self._engine_name).voice_design:
            return text
        description = self.voice_design_edit.text().strip()
        if not description or text.lstrip().startswith("("):
            return text
        return f"({description}){text}"

    def _current_synthesis_settings(self) -> dict:
        settings = self._current_ui_settings().copy()
        settings.pop("preset", None)
        settings.pop("output_dir", None)
        return settings

    def on_apply_preset(self):
        preset = PRESETS.get(self.preset_combo.currentData())
        if not preset:
            return
        self.speed_spin.setValue(preset["speed"])
        self.exaggeration_spin.setValue(preset["exaggeration"])
        self.cfg_spin.setValue(preset["cfg"])
        self.temperature_spin.setValue(preset["temperature"])
        self.repetition_spin.setValue(preset["repetition"])
        self.pause_spin.setValue(preset.get("pause", self.pause_spin.value()))
        self.status_label.setText(t("Hazır ayar seçildi: {name}", name=self.preset_combo.currentText()))
        self.update_settings_summary()
        self._save_current_settings()

    def _default_output_dir(self) -> str:
        from app import paths as app_paths
        # outputs her zaman yazılabilir kullanıcı veri kökündedir
        # (kaynakta depo kökü, kurulu pakette %LOCALAPPDATA%).
        return str(app_paths.outputs_dir())

    def _refresh_output_dir_label(self):
        if hasattr(self, "output_dir_label"):
            self.output_dir_label.setText(self.output_dir)

    def _set_output_dir(self, directory: str, save: bool = True):
        directory = os.path.abspath(directory or self._default_output_dir())
        self.output_dir = directory
        os.makedirs(self.output_dir, exist_ok=True)
        self._refresh_output_dir_label()
        if save:
            self._save_current_settings()
            self.status_label.setText(t("Kayıt klasörü seçildi: {d}", d=self.output_dir))

    def on_select_output_dir(self):
        directory = QFileDialog.getExistingDirectory(self, t("Varsayılan kayıt klasörünü seç"), self.output_dir)
        if not directory:
            return
        self._set_output_dir(directory)

    def on_reset_output_dir(self):
        self._set_output_dir(self._default_output_dir())

    def on_open_output_dir(self):
        os.makedirs(self.output_dir, exist_ok=True)
        self._open_folder(self.output_dir)

    # --- Output format and quality (Settings → Output) -------------------------
    def _refresh_format_tiles(self):
        """Kutucukların seçim durumunu güncel biçime göre tazele."""
        for key, tile in getattr(self, "format_tiles", {}).items():
            tile.set_selected(key == self._output_format)

    def _refresh_quality_options(self):
        """Kalite listesini seçili biçime göre yeniden kur."""
        combo = getattr(self, "quality_combo", None)
        if combo is None:
            return
        options = quality_options_for(self._output_format)
        values = {value for value, _label in options}
        defaults = {
            OUTPUT_FORMAT_MP3: DEFAULT_MP3_BITRATE,
            OUTPUT_FORMAT_OPUS: DEFAULT_OPUS_BITRATE,
        }
        current = self._quality_by_format.get(self._output_format) or defaults.get(self._output_format, "")
        if current not in values:
            current = defaults.get(self._output_format, "")
        if current not in values:
            current = options[0][0]
        combo.blockSignals(True)
        combo.clear()
        for value, label in options:
            combo.addItem(t(label), value)
        index = combo.findData(current)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.setEnabled(self._output_format != OUTPUT_FORMAT_WAV)
        combo.blockSignals(False)
        self._quality_by_format[self._output_format] = combo.currentData() or ""

    def _on_output_format_selected(self, fmt: str):
        if fmt not in VALID_OUTPUT_FORMATS or fmt == self._output_format:
            return
        self._output_format = fmt
        self._refresh_format_tiles()
        self._refresh_quality_options()
        self._save_current_settings()
        detail = t("kayıpsız") if fmt == OUTPUT_FORMAT_WAV else self.quality_combo.currentText()
        self.status_label.setText(t("Çıktı biçimi: {fmt} — {detail}", fmt=format_label(fmt), detail=detail))

    def _on_output_quality_changed(self, _index: int):
        combo = getattr(self, "quality_combo", None)
        if combo is None:
            return
        self._quality_by_format[self._output_format] = combo.currentData() or ""
        self._save_current_settings()

    def _make_output_path(self, extension: str) -> str:
        os.makedirs(self.output_dir, exist_ok=True)
        return str(unique_path(self.output_dir, safe_filename_from_text(self.last_text or self.text_edit.toPlainText(), extension)))

    def _open_folder(self, folder_path: str):
        if not folder_path:
            return
        if not os.path.isdir(folder_path):
            QMessageBox.warning(self, t("Klasör bulunamadı"), t("Bu klasör bulunamadı:\n{folder_path}", folder_path=folder_path))
            return
        try:
            os.startfile(folder_path)
        except Exception as e:
            QMessageBox.warning(self, t("Klasör açılamadı"), t("Klasör açılamadı.\n\nAyrıntı:\n{e}", e=e))

    def _show_file_in_folder(self, file_path: str):
        if not file_path:
            QMessageBox.information(self, t("Kayıt yolu yok"), t("Bu geçmiş kaydında açılacak dosya yolu bulunamadı."))
            return
        folder_path = os.path.dirname(file_path)
        if os.path.exists(file_path):
            try:
                subprocess.Popen(["explorer", f"/select,{os.path.normpath(file_path)}"])
                return
            except Exception:
                pass
        if os.path.isdir(folder_path):
            self._open_folder(folder_path)
            if not os.path.exists(file_path):
                self.status_label.setText(t("Ses dosyası bulunamadı; kayıt klasörü açıldı."))
            return
        QMessageBox.warning(self, t("Dosya bulunamadı"), t("Bu geçmiş kaydının ses dosyası artık bulunamıyor."))

    def _refresh_system_labels(self, force: bool = False):
        if not hasattr(self, "device_label"):
            return
        if self.engine:
            engine_text = (
                f"{self.engine.display_name} • {type(self.engine.engine).__name__} ({self.engine.device_name})"
            )
            self.device_label.setText(
                t("Cihaz: {dev} • Motor: {eng}", dev=self.engine.device_name, eng=self.engine.display_name)
            )
        else:
            engine_text = t("Hazırlanıyor")
            self.device_label.setText(t("Cihaz: hazırlanıyor"))
        from app import engines as engine_registry
        from app import hardware

        profile = hardware.detect(force=force)
        self.gpu_label.setText(t("GPU: {label}", label=profile.gpu_label))
        if not profile.cuda:
            self.gpu_label.setText(t("GPU: {label} • Ses üretimi: CPU (CUDA yok)", label=profile.gpu_label))

        vals = getattr(self, "_sys_info_values", None)
        if vals:
            vals["engine"].setText(engine_text)
            vals["gpu"].setText(profile.gpu_label)
            vals["cuda"].setText(t("hazır") if profile.cuda else t("yok"))
            vals["vram"].setText(f"{profile.vram_gb:g} GB" if profile.vram_gb else "—")
            vals["ram"].setText(f"{profile.ram_gb:g} GB" if profile.ram_gb else "—")
            vals["cpu"].setText(
                t("{threads} iş parçacığı", threads=profile.cpu_threads) if profile.cpu_threads else "—"
            )
            vals["disk"].setText(f"{profile.disk_free_gb:g} GB" if profile.disk_free_gb else "—")
            vals["ffmpeg"].setText(t("Var") if self._has_ffmpeg() else t("Yok"))

        eng_lbl = getattr(self, "_sys_engines_label", None)
        if eng_lbl is not None:
            html_lines: list[str] = []
            for spec in engine_registry.ordered():
                ok, reason = engine_registry.availability(
                    spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
                )
                if spec.bundled:
                    state = t("kurulu (paketle gelir)")
                elif ok:
                    state = t("indirilebilir — {size}", size=spec.size_label())
                else:
                    state = t("kullanılamaz")
                line = f"<b>{spec.label}</b>: {state}"
                if not ok and reason:
                    line += f"<br><span style='opacity:0.75'>{reason}</span>"
                html_lines.append(line)
            eng_lbl.setText("<br><br>".join(html_lines))

    def on_show_system_info(self):
        from app import engines as engine_registry
        from app import hardware

        profile = hardware.detect(force=True)
        ffmpeg = t("Var") if self._has_ffmpeg() else t("Yok")
        engine = (
            f"{self.engine.display_name} • {type(self.engine.engine).__name__} " +
            f"({self.engine.device_name})"
            if self.engine
            else t("Hazırlanıyor")
        )
        lines = [
            f"{t('Motor')}: {engine}",
            f"GPU: {profile.gpu_label}",
            t("CUDA: {durum}", durum=t("hazır") if profile.cuda else t("yok")),
        ]
        if profile.vram_gb:
            lines.append(f"VRAM: {profile.vram_gb:g} GB")
        if profile.ram_gb:
            lines.append(f"RAM: {profile.ram_gb:g} GB")
        if profile.cpu_threads:
            lines.append(t("İşlemci: {threads} iş parçacığı", threads=profile.cpu_threads))
        if profile.disk_free_gb:
            lines.append(t("Boş disk: {gb} GB", gb=f"{profile.disk_free_gb:g}"))
        lines.append(f"ffmpeg: {ffmpeg}")
        lines.append("")
        lines.append(t("Motorlar:"))
        for spec in engine_registry.ordered():
            ok, reason = engine_registry.availability(
                spec, cuda=profile.cuda, disk_free_gb=profile.disk_free_gb
            )
            if spec.bundled:
                state = t("kurulu (paketle gelir)")
            elif ok:
                state = t("indirilebilir — {size}", size=spec.size_label())
            else:
                state = t("kullanılamaz")
            lines.append(f"  • {spec.label}: {state}")
            if not ok and reason:
                lines.append(f"    {reason}")
        QMessageBox.information(self, t("Sistem Bilgisi"), "\n".join(lines))

    def _has_ffmpeg(self) -> bool:
        from shutil import which

        if which("ffmpeg"):
            return True
        try:
            from audio_player import _bundled_bin
            return _bundled_bin("ffmpeg.exe") is not None
        except Exception:
            return False

    def _describe_audio_file(self, path: str) -> tuple[str, float | None]:
        try:
            info = sf.info(path)
            duration = float(info.duration)
        except Exception:
            duration = 0.0
            try:
                from app import media_tools

                duration = float(media_tools.probe_duration(path))
            except Exception:
                duration = 0.0
            if duration <= 0.0:
                return t("Ses süresi okunamadı."), None

        if duration < 3:
            note = t("Çok kısa; 5-20 saniye temiz konuşma daha iyi sonuç verir.")
        elif duration > 30:
            note = t("Uzun; 5-20 saniyelik temiz konuşma önerilir.")
        elif 5 <= duration <= 20:
            note = t("İdeal aralıkta.")
        else:
            note = t("Kullanılabilir; 5-20 saniye aralığı en iyi sonuç verir.")
        return f"{duration:.1f} sn - {note}", duration

    def _set_voice_prompt(self, file_path: str, save: bool = True):
        self.voice_prompt_path = file_path
        description, _duration = self._describe_audio_file(file_path)
        self.voice_label.setText(t("{name} ({desc})", name=os.path.basename(file_path), desc=description))
        self.btn_play_voice.setEnabled(True)
        self.btn_clear_voice.setEnabled(True)
        self.update_settings_summary()
        if save:
            self.status_label.setText(t("Ses örneği seçildi; yeni üretimde bu ses karakteri kullanılacak."))
            self._save_current_settings()

    def on_select_voice(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            t("Ses örneği seç"),
            "",
            t("Ses dosyası (*.wav *.mp3 *.flac *.ogg *.opus *.m4a);;Tüm dosyalar (*.*)"),
        )
        if not path:
            return
        self._set_voice_prompt(path)

    def on_play_voice(self):
        if not self.voice_prompt_path:
            return
        try:
            audio_player.play_file(self.voice_prompt_path)
        except Exception as e:
            QMessageBox.warning(self, t("Ses örneği çalınamadı"), t("Ses örneği okunamadı.\n\nAyrıntı:\n{e}", e=e))

    def on_show_voice_sample_text(self):
        dialog = VoiceGuideDialog(self)
        dialog.exec()

    def on_clear_voice(self):
        self.voice_prompt_path = None
        self.voice_label.setText(t("Ses örneği seçilmedi; varsayılan ses kullanılacak."))
        self.btn_play_voice.setEnabled(False)
        self.btn_clear_voice.setEnabled(False)
        self.status_label.setText(t("Ses örneği kaldırıldı; varsayılan sese dönüldü."))
        self.update_settings_summary()
        self._save_current_settings()

    def _on_history_search_changed(self, text: str):
        self._history_query = text
        self._refresh_history_list()

    def on_queue_add(self):
        """Mevcut text_edit içeriğini kuyruğa ekle."""
        text = self.text_edit.toPlainText().strip()
        if not text:
            QMessageBox.information(self, t("Boş metin"), t("Kuyruğa eklemek için metin alanı boş olmamalı."))
            return
        self._queue.append(text)
        self._refresh_queue_list()
        self.text_edit.clear()
        self.update_text_info()
        self.status_label.setText(t("Kuyruğa eklendi. Toplam: {n}", n=len(self._queue)))

    def on_queue_load_file(self):
        """Txt dosyasından satırları kuyruğa ekle."""
        path, _ = QFileDialog.getOpenFileName(
            self, t("Metin dosyası seç"), "", t("Metin dosyası (*.txt);;Tüm dosyalar (*.*)")
        )
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                content = f.read()
        except UnicodeDecodeError:
            with open(path, encoding="utf-8", errors="replace") as f:
                content = f.read()
        except Exception as e:
            QMessageBox.warning(self, t("Dosya okunamadı"), t("Hata:\n{e}", e=e))
            return
        added = 0
        for line in queue_split_lines(content):
            self._queue.append(line)
            added += 1
        self._refresh_queue_list()
        self.status_label.setText(t("Dosyadan {a} satır eklendi. Toplam: {n}", a=added, n=len(self._queue)))

    def on_queue_run(self):
        """Kuyruktaki tüm metinleri sırayla üret."""
        if self._queue_running:
            return
        if not self._queue:
            QMessageBox.information(self, t("Kuyruk boş"), t("Kuyruğa metin ekleyin."))
            return
        if not self.engine:
            QMessageBox.warning(self, t("Uyarı"), t("Motor henüz hazır değil."))
            return
        self._queue_running = True
        self._queue_total = len(self._queue)
        self._queue_completed = 0
        self.status_label.setText(t("Kuyruk başlatıldı. {n} metin işlenecek.", n=len(self._queue)))
        self._process_next_queue_item()

    def on_queue_clear(self):
        """Kuyruğu temizle (çalışıyorsa iptal etmez)."""
        if self._queue_running:
            QMessageBox.information(self, t("Çalışıyor"), t("Kuyruk şu an çalışıyor; durdurmak için Üretimi Durdur kullanın."))
            return
        self._queue.clear()
        self._refresh_queue_list()
        self.status_label.setText(t("Kuyruk temizlendi."))

    def _process_next_queue_item(self):
        """Kuyruktaki bir sonraki metni text_edit'e al ve on_generate çağır."""
        if not self._queue:
            self._queue_running = False
            self.status_label.setText(t("Kuyruk tamamlandı."))
            return
        text = self._queue[0]  # Do not pop for re-adding on cancel
        self.text_edit.setPlainText(text)
        self.update_text_info()
        self.status_label.setText(t("Kuyruk işleniyor: {n} kaldı", n=len(self._queue)))
        if not self.on_generate():  # Current single-production flow; unlock when it cannot start
            self._queue_running = False
            self.status_label.setText(t("Kuyruk durduruldu. {n} metin kaldı.", n=len(self._queue)))

    def _refresh_queue_list(self):
        if hasattr(self, "queue_list"):
            self.queue_list.clear()
            for i, text in enumerate(self._queue, 1):
                preview = text.replace("\n", " ").strip()
                if len(preview) > 60:
                    preview = preview[:57] + "..."
                self.queue_list.addItem(f"{i}. {preview}")

    @staticmethod
    def _history_search_key(value: str) -> str:
        """TR'ye duyarlı arama anahtarı: İ/ı katlanır, birleşik işaretler atılır."""
        text = unicodedata.normalize("NFKD", (value or "").casefold())
        return "".join(ch for ch in text if not unicodedata.combining(ch)).replace(t("ı"), "i")

    def _set_history_kind_filter(self, kind: str) -> None:
        self._history_kind_filter = kind
        for key, btn in getattr(self, "_history_kind_buttons", {}).items():
            btn.setChecked(key == kind)
        self._refresh_history_list()

    def _history_matches(self, item: dict, query_key: str) -> bool:
        """Liste, seçim ve toplu silme aynı süzme kuralını kullanır."""
        return (
            query_key in self._history_search_key(item.get("name") or "")
            or query_key in self._history_search_key(item.get("text") or "")
        )

    def _filtered_history_items(self) -> list[dict]:
        q = self._history_search_key(self._history_query.strip())
        kind_filter = getattr(self, "_history_kind_filter", "ALL")
        items = []
        for item in reversed(self.history[-100:]):
            kind = str(item.get("kind") or "tts").lower()
            if kind_filter != "ALL" and kind != kind_filter:
                continue
            if q and not self._history_matches(item, q):
                continue
            items.append(item)
        return items

    def _refresh_history_list(self):
        if not hasattr(self, "history_list"):
            return
        self.history_list.clear()
        for item in self._filtered_history_items():
            kind = str(item.get("kind") or "tts").lower()
            tag = "[STT] " if kind == "stt" else ""
            name = item.get("name") or os.path.basename(item.get("path", "ses"))
            duration = item.get("duration", "?")
            file_path = item.get("path", "")
            exists = "" if (not file_path or os.path.exists(file_path)) else f" [{t('dosya yok')}]"
            extra = []
            if kind == "stt" and item.get("engine"):
                extra.append(stt_registry.spec(item["engine"]).label)
            elif item.get("preset"):
                extra.append(item["preset"])
            if item.get("speed") is not None:
                extra.append(f"{item['speed']:.2f}x")
            info = f" [{' • '.join(extra)}]" if extra else ""
            self.history_list.addItem(f"{tag}{name} - {duration}{info}{exists}")

    def _on_history_selection_changed(self):
        item = self._selected_history_item()
        has_selection = item is not None
        is_stt = bool(item and str(item.get("kind") or "tts").lower() == "stt")
        for btn in (
            self.btn_restore_history,
            self.btn_play_history,
            self.btn_open_history,
            self.btn_delete_history,
        ):
            btn.setEnabled(has_selection)
        self.btn_regenerate_history.setEnabled(has_selection and not is_stt)
        self.btn_bulk_delete_history.setEnabled(bool(self.history))
        if item is None:
            self._history_detail_name.setText(t("Kayıt seçilmedi"))
            self._history_detail_meta.setText("")
            self._history_detail_wave.clear()
            return
        name = item.get("name") or os.path.basename(item.get("path", "ses"))
        if is_stt:
            name = f"[STT] {name}"
        self._history_detail_name.setText(name)
        path_val = item.get("path", "")
        exists = os.path.exists(path_val) if path_val else False
        if is_stt:
            engine_lbl = stt_registry.spec(item.get("engine", "")).label if item.get("engine") else "—"
            snippet = (item.get("text") or "")[:240]
            rows = [
                (t("Tür"), "STT"),
                (t("Model"), engine_lbl),
                (t("Süre"), item.get("duration", "—")),
                (t("Tarih"), item.get("ts", "—")),
                (t("Metin"), snippet or "—"),
            ]
        else:
            rows = [
                (t("Süre"), item.get("duration", "?")),
                (t("Ayarlar"), " • ".join(p for p in (
                    item.get("preset"), item.get("language_id"),
                    f"{item['speed']:.2f}x" if item.get("speed") is not None else None,
                ) if p)),
                (t("Tarih"), item.get("ts", "—")),
                (t("Dosya"), (path_val or "—") + ("" if exists else f"  ({t('dosya yok')})")),
            ]
        self._history_detail_meta.setText(
            "<br>".join(f"<b>{k}:</b> {v}" for k, v in rows if v))
        self._history_detail_wave.clear()

    def _selected_history_item(self) -> dict | None:
        row = self.history_list.currentRow()
        if row < 0:
            return None
        items = self._filtered_history_items()
        if row >= len(items):
            return None
        return items[row]

    def _add_history_entry(self, file_path: str, text: str, duration: str):
        entry = {
            "path": file_path,
            "name": os.path.basename(file_path),
            "text": text,
            "duration": duration,
            "preset": self.preset_combo.currentData(),
            "language_id": self.language_combo.currentData(),
            "exaggeration": self.exaggeration_spin.value(),
            "cfg_weight": self.cfg_spin.value(),
            "temperature": self.temperature_spin.value(),
            "repetition_penalty": self.repetition_spin.value(),
            "speed": self.speed_spin.value(),
            "pause_between_chunks": self.pause_spin.value(),
            "output_format": getattr(self, "_output_format", DEFAULT_OUTPUT_FORMAT),
            "mp3_bitrate": (getattr(self, "_quality_by_format", None) or {}).get(OUTPUT_FORMAT_MP3, DEFAULT_MP3_BITRATE),
            "opus_bitrate": (getattr(self, "_quality_by_format", None) or {}).get(OUTPUT_FORMAT_OPUS, DEFAULT_OPUS_BITRATE),
            "audio_prompt_path": self.voice_prompt_path,
        }
        self.history.append(entry)
        self.history = self.history[-100:]
        save_history(self.history)
        self._refresh_history_list()

    def on_restore_history_text(self):
        item = self._selected_history_item()
        if not item:
            return
        text = item.get("text", "")
        if not text:
            QMessageBox.information(self, t("Metin yok"), t("Bu geçmiş kaydında geri alınacak metin bulunamadı."))
            return
        if str(item.get("kind") or "tts").lower() == "stt":
            self.stt_output_edit.setPlainText(text)
            self._switch_page(0, animate=False)
            self._switch_production_mode(1)
            self.status_label.setText(t("Geçmişteki metin STT alanına alındı."))
            return
        self.text_edit.setPlainText(text)
        self.status_label.setText(t("Geçmişteki metin üretim alanına alındı."))
        self.update_text_info()

    def on_regenerate_from_history(self):
        """Geçmişten seçili kaydın metnini + ayarlarını yükler, üretimi başlatır."""
        item = self._selected_history_item()
        if not item:
            return
        text = item.get("text", "")
        if not text:
            QMessageBox.information(self, t("Metin yok"), t("Bu geçmiş kaydında geri alınacak metin bulunamadı."))
            return

        # Load text
        self.text_edit.setPlainText(text)
        self.update_text_info()

        # Load settings (keep the current value when absent from history)
        if "preset" in item:
            index = self.preset_combo.findData(item["preset"])
            if index >= 0:
                self.preset_combo.setCurrentIndex(index)
        if "language_id" in item:
            index = self.language_combo.findData(item["language_id"])
            if index >= 0:
                self.language_combo.setCurrentIndex(index)
        for key, spin in (
            ("exaggeration", self.exaggeration_spin),
            ("cfg_weight", self.cfg_spin),
            ("temperature", self.temperature_spin),
            ("repetition_penalty", self.repetition_spin),
            ("speed", self.speed_spin),
            ("pause_between_chunks", self.pause_spin),
        ):
            if key in item:
                try:
                    spin.setValue(float(item[key]))
                except (TypeError, ValueError):
                    pass
        if item.get("mp3_bitrate"):
            self._quality_by_format[OUTPUT_FORMAT_MP3] = str(item["mp3_bitrate"])
        if item.get("opus_bitrate"):
            self._quality_by_format[OUTPUT_FORMAT_OPUS] = str(item["opus_bitrate"])
        if item.get("output_format") in VALID_OUTPUT_FORMATS:
            self._output_format = item["output_format"]
        self._refresh_format_tiles()
        self._refresh_quality_options()
        if "audio_prompt_path" in item and item["audio_prompt_path"]:
            path = item["audio_prompt_path"]
            if os.path.exists(path):
                self._set_voice_prompt(path, save=False)

        self.update_settings_summary()
        self.status_label.setText(t("Geçmiş ayarlar yüklendi; üretim başlatılıyor..."))

        # Start production
        self.on_generate()

    def on_play_history(self):
        item = self._selected_history_item()
        if not item:
            return
        file_path = item.get("path")
        if file_path and os.path.exists(file_path):
            audio_player.play_file(file_path)

    def on_open_history(self):
        item = self._selected_history_item()
        if not item:
            return
        self._show_file_in_folder(item.get("path", ""))

    def _ask_history_delete_mode(self, count: int) -> str | None:
        message = t("Seçili geçmiş kaydı kaldırılsın mı?")
        if count > 1:
            message = t("{count} geçmiş kaydı kaldırılsın mı?", count=count)

        box = QMessageBox(self)
        box.setWindowTitle(t("Geçmişi sil"))
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(message)
        info_text, delete_label = history_delete_dialog_texts(trash_available())
        box.setInformativeText(info_text)
        delete_files_button = box.addButton(delete_label, QMessageBox.ButtonRole.DestructiveRole)
        list_only_button = box.addButton(t("Sadece listeden kaldır"), QMessageBox.ButtonRole.AcceptRole)
        cancel_button = box.addButton(t("Vazgeç"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(list_only_button)
        box.exec()

        clicked = box.clickedButton()
        if clicked == delete_files_button:
            return "files"
        if clicked == list_only_button:
            return "list"
        if clicked == cancel_button:
            return None
        return None

    def _delete_history_items(self, items: list[dict], delete_files: bool):
        if not items:
            return

        failures = []
        failed_paths = set()
        if delete_files:
            seen_paths = set()
            for item in items:
                file_path = item.get("path")
                if not file_path or file_path in seen_paths:
                    continue
                seen_paths.add(file_path)
                if not os.path.exists(file_path):
                    continue
                ok, err = safe_remove_to_trash(file_path)
                if not ok:
                    failures.append(f"{os.path.basename(file_path)}: {err}")
                    failed_paths.add(file_path)

        target_ids = {id(item) for item in items if not delete_files or item.get("path") not in failed_paths}
        self.history = [item for item in self.history if id(item) not in target_ids]
        save_history(self.history)
        self._refresh_history_list()

        if failures:
            QMessageBox.warning(
                self,
                t("Bazı dosyalar silinemedi"),
                t("Geçmiş listesi temizlendi ama bazı ses dosyaları silinemedi.\n\n") + "\n".join(failures[:8]),
            )
        else:
            action = t("dosyalarıyla birlikte silindi") if delete_files else t("listeden kaldırıldı")
            self.status_label.setText(t("{n} geçmiş kaydı {action}.", n=len(items), action=action))

    def on_delete_history(self):
        item = self._selected_history_item()
        if not item:
            return
        mode = self._ask_history_delete_mode(1)
        if not mode:
            return
        self._delete_history_items([item], delete_files=(mode == "files"))

    def on_bulk_delete_history(self):
        if not self.history:
            QMessageBox.information(self, t("Geçmiş boş"), t("Silinecek geçmiş kaydı yok."))
            return
        q = self._history_search_key(self._history_query.strip())
        items = [it for it in self.history if self._history_matches(it, q)] if q else list(self.history)
        if not items:
            QMessageBox.information(self, t("Sonuç yok"), t("Filtreyle eşleşen geçmiş kaydı yok."))
            return
        mode = self._ask_history_delete_mode(len(items))
        if not mode:
            return
        self._delete_history_items(items, delete_files=(mode == "files"))

    def _update_language_tooltip(self, _index: int = 0):
        code = self.language_combo.currentData()
        name = LANGUAGES.get(code, code)
        sample = LANGUAGE_SAMPLES.get(code, "")
        self.language_combo.setToolTip(t("{name}: '{sample}'", name=name, sample=sample))

    def on_reset_all_settings(self):
        reply = QMessageBox.question(
            self,
            t("Ayarları sıfırla"),
            t("Tüm ayarlar varsayılana döndürülecek. Üretim geçmişi korunur.\nDevam edilsin mi?"),
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        # Preset
        narrator_index = self.preset_combo.findData("Anlatıcı")
        if narrator_index >= 0:
            self.preset_combo.setCurrentIndex(narrator_index)
        # Dil
        lang_index = self.language_combo.findData("tr")
        if lang_index >= 0:
            self.language_combo.setCurrentIndex(lang_index)
        # Spinners (defaults match the _build_ui defaults)
        self.speed_spin.setValue(0.90)
        self.exaggeration_spin.setValue(0.40)
        self.cfg_spin.setValue(0.45)
        self.temperature_spin.setValue(0.30)
        self.repetition_spin.setValue(1.80)
        self.pause_spin.setValue(0.35)
        # Output format and quality
        self._output_format = DEFAULT_OUTPUT_FORMAT
        self._quality_by_format = {
            OUTPUT_FORMAT_WAV: "",
            OUTPUT_FORMAT_MP3: DEFAULT_MP3_BITRATE,
            OUTPUT_FORMAT_OPUS: DEFAULT_OPUS_BITRATE,
        }
        self._refresh_format_tiles()
        self._refresh_quality_options()
        self._auto_play_after_synth = False
        if hasattr(self, "_auto_play_cb"):
            self._auto_play_cb.blockSignals(True)
            self._auto_play_cb.setChecked(False)
            self._auto_play_cb.blockSignals(False)
        tray_option = getattr(self, "_tray_option", None)
        if tray_option is not None:
            tray_option.set_enabled(False)
        if hasattr(self, "_tray_cb"):
            self._tray_cb.blockSignals(True)
            self._tray_cb.setChecked(False)
            self._tray_cb.blockSignals(False)
        controller = getattr(self, "_autostart_controller", None)
        if controller is not None and controller.is_enabled():
            controller.set_enabled(False)
        if hasattr(self, "_autostart_cb"):
            self._autostart_cb.blockSignals(True)
            self._autostart_cb.setChecked(False)
            self._autostart_cb.blockSignals(False)
        if hasattr(self, "voice_design_edit"):
            self.voice_design_edit.clear()
        self.compress_output_dir = None
        if hasattr(self, "compress_output_label"):
            self.compress_output_label.setText(t("(boş = orijinal dosyanın yanına kaydet)"))
            mark_muted(self.compress_output_label)
            self._refresh_widget_style(self.compress_output_label)
        if hasattr(self, "_tools_studio") and self._tools_studio.panel(0) is not None:
            self._tools_studio.panel(0).output_dir_edit.setText("")
        self._stt_engine_name = stt_registry.DEFAULT_STT_ENGINE
        self._stt_timestamps_pref = True
        if hasattr(self, "_sync_stt_combos"):
            self._sync_stt_combos(self._stt_engine_name)
        if hasattr(self, "_apply_stt_engine_ui_state"):
            self._apply_stt_engine_ui_state(self._stt_engine_name)
        # Tema
        theme_idx = self.theme_combo.findData("dark")
        if theme_idx >= 0:
            self.theme_combo.setCurrentIndex(theme_idx)
        # Voice
        self.voice_prompt_path = None
        self.voice_label.setText(t("Ses örneği seçilmedi; varsayılan ses kullanılacak."))
        self.btn_play_voice.setEnabled(False)
        self.btn_clear_voice.setEnabled(False)
        # Speech engine (preview; real load last)
        engine_index = self.engine_combo.findData(DEFAULT_ENGINE)
        engine_changed = bool(engine_index >= 0 and self.engine_combo.currentData() != DEFAULT_ENGINE)
        self._sync_engine_combos(DEFAULT_ENGINE)
        self._chatterbox_language_id = "tr"
        self._apply_engine_ui_state(DEFAULT_ENGINE)
        # Output dir
        self._set_output_dir(self._default_output_dir(), save=True)

        self.update_settings_summary()
        self.update_text_info()
        self.status_label.setText(t("Tüm ayarlar varsayılana sıfırlandı."))
        if engine_changed:
            self._init_engine_async()

    # ---- updates -------------------------------------------------------

    def _updates_possible(self) -> bool:
        from . import updater
        return updater.updates_possible()

    def _run_update_cleanup(self):
        """Güncelleme sonrası indirme kalıntılarını arka planda sil."""
        from . import updater
        try:
            if updater.run_cleanup_async(on_done=self._notify_cleanup_done):
                log.info("Güncelleme sonrası indirme kalıntısı temizliği başlatıldı")
        except Exception:
            log.exception("Güncelleme temizliği başlatılamadı")

    def _notify_cleanup_done(self):
        # Cleanup arrives from the worker thread: move it to the main thread with a queued call.
        QMetaObject.invokeMethod(self, "on_update_cleanup_done",
                                 Qt.ConnectionType.QueuedConnection)

    @pyqtSlot()
    def on_update_cleanup_done(self):
        self._show_update_current()

    def _update_startup_check(self):
        # First silent check 30 s after launch; then once a day;
        # never in a source checkout.
        if not self._updates_possible():
            return
        from . import updater
        if not updater.last_check_is_old(self._update_last_check):
            return
        self._run_update_check(manual=False)

    def on_update_check(self):
        self._run_update_check(manual=True)

    def _run_update_check(self, manual: bool):
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        if not self._updates_possible():
            if manual:
                self._show_update_error(t("Güncelleme yalnız paketlenmiş programda kullanılabilir."))
            return
        self._update_manual = manual
        if manual:
            self._show_update_checking()
        self._update_worker = UpdateWorker(__version__)
        self._update_worker.checked.connect(self._on_update_checked)
        self._update_worker.failed.connect(self._on_update_failed)
        self._update_worker.start()

    def _on_update_checked(self, info):
        from . import updater
        self._update_last_check = updater.now_stamp()
        self.settings["update_last_check"] = self._update_last_check
        self._save_current_settings()
        if info is None:
            if self._update_manual:
                self.update_status_label.setText(t("En güncel sürümdesiniz ({v}).", v=__version__))
                self.btn_update_check.setEnabled(True)
            return
        self._update_info = info
        self._render_update_offer()
        self.status_label.setText(
            t("Yeni sürüm {ver} çıktı — Ayarlar ▸ Güncelleme", ver=info.version))

    def _render_update_offer(self):
        """Bekleyen sürüm teklifi (indirme başlamadan önceki durum)."""
        from . import updater
        info = self._update_info
        if info is None:
            return
        self.update_status_label.setText(
            t("Yeni sürüm {ver} hazır ({size}). ", ver=info.version, size=updater.format_bytes(info.size)) +
            t("Program kapanıp yerinde güncellenecek; ayarlar ve çıktılar korunur."))
        self.update_stats_label.setText("")
        self.update_progress.setVisible(False)
        self.btn_update_check.setVisible(False)
        self.btn_update_install.setVisible(True)
        self.btn_update_install.setEnabled(True)
        self.btn_update_cancel.setVisible(True)
        self.btn_update_cancel.setEnabled(True)

    def _on_update_failed(self, message: str):
        if self._update_worker is not None and self._update_worker.is_cancelled():
            return
        self._show_update_error(message)

    def _show_update_error(self, message: str):
        self.update_status_label.setText(message)
        self.update_stats_label.setText("")
        self.btn_update_check.setVisible(True)
        self.btn_update_check.setEnabled(True)
        self.btn_update_install.setVisible(False)
        self.btn_update_cancel.setVisible(False)
        self.update_progress.setVisible(False)

    def _show_update_checking(self):
        self.update_status_label.setText(t("Denetleniyor…"))
        self.update_stats_label.setText("")
        self.btn_update_check.setEnabled(False)

    def _show_update_current(self):
        """Boşta satır: kurulu sürüm, son denetleme ve varsa son temizlik izi."""
        from . import updater
        if self._update_info is not None:
            return  # a prompt is already on screen; do not bury it
        self.update_stats_label.setText("")
        if self._update_last_check and not updater.last_check_is_old(self._update_last_check):
            when = self._update_last_check.replace("T", " ")
            text = t("Güncel — sürüm {__version__}. Son denetim: {when}.", __version__=__version__, when=when)
        else:
            text = t("Kurulu sürüm: {__version__}.", __version__=__version__)
        if updater.last_cleanup_result:
            text = f"{text} {updater.last_cleanup_result}."
        self.update_status_label.setText(text)

    def on_update_install(self):
        if self._update_info is None or not self._updates_possible():
            return
        from . import updater

        if updater.is_portable_install():
            page_url = getattr(self._update_info, "page_url", "") or ""
            detail = t(
                "Taşınabilir sürümde otomatik kurulum yapılmaz. Yeni sürümü GitHub Releases sayfasından -portable.zip olarak indirin."
            )
            if page_url:
                detail = f"{detail}\n\n{page_url}"
            QMessageBox.information(self, t("Taşınabilir sürüm"), detail)
            return
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        self._update_worker = UpdateWorker(__version__, mode="install",
                                           info=self._update_info)
        self._update_worker.progress.connect(self._on_update_progress)
        self._update_worker.phase.connect(self._on_update_phase)
        self._update_worker.failed.connect(self._on_update_failed)
        self._update_worker.installed.connect(self._on_update_installed)
        self.update_status_label.setText(t("Güncelleme indiriliyor…"))
        self.update_stats_label.setText(t("Sunucuya bağlanılıyor…"))
        self.update_progress.setVisible(True)
        self.update_progress.setRange(0, 0)
        self.btn_update_cancel.setVisible(True)
        self.btn_update_cancel.setEnabled(True)
        self.btn_update_install.setEnabled(False)
        self._update_worker.start()

    def on_update_cancel(self):
        running = self._update_worker is not None and self._update_worker.isRunning()
        if running:
            self._update_worker.request_cancel()
        self.update_progress.setVisible(False)
        self.update_stats_label.setText("")
        if self._update_info is not None:
            self._render_update_offer()
            if running:
                self.update_stats_label.setText(t("İndirme iptal edildi."))
        else:
            self._show_update_current()
        self.btn_update_check.setEnabled(True)

    def _on_update_progress(self, done: int, total: int, speed: float):
        from . import updater
        if total > 0:
            self.update_progress.setRange(0, 1000)
            self.update_progress.setValue(min(1000, round(done * 1000 / total)))
            percent = round(done * 100 / total)
            parts = [f"{updater.format_bytes(done)} / {updater.format_bytes(total)} (%{percent})"]
        else:
            parts = [f"{updater.format_bytes(done)} indirildi"]
        parts.append(updater.format_speed(speed))
        if total > done > 0 and speed > 0:
            parts.append(f"kalan ~{updater.format_eta((total - done) / speed)}")
        self.update_stats_label.setText("  •  ".join(parts))

    def _on_update_phase(self, phase: str):
        if phase == "verify":
            self.update_progress.setRange(0, 1000)
            self.update_progress.setValue(1000)
            self.update_status_label.setText(t("İndirme tamamlandı; paket doğrulanıyor…"))
            self.update_stats_label.setText(
                t("Sağlama toplamı denetleniyor, birkaç dakika sürebilir."))
            self.btn_update_cancel.setEnabled(False)

    def _on_update_installed(self, version: str, launcher: str):
        self.update_progress.setRange(0, 1000)
        self.update_progress.setValue(1000)
        self.update_status_label.setText(
            t("Sürüm {version} indirildi. Kurulum başlatılıyor…", version=version))
        self.update_stats_label.setText(
            t("Program kapanacak; kurulum yerinde güncelleyip bitince programı yeniden açacak."))
        self.status_label.setText(t("Sürüm {v} indirildi; kurulum başlatılıyor.", v=version))
        self._launch_update_installer(launcher)

    def _launch_update_installer(self, launcher: str):
        """İndirilen kurulumu sessiz kipte başlat, sonra kendi kapanışımızı tamamla.

        v0.6.0 kalıbı: kurulum (Inno Setup) Restart Manager ile çalışan
        uygulamayı kapatır, {app} altını yerinde günceller ve bağımsız bekçiyle
        programı yeniden açar. v0.5.x'in swap betiği ve kardeş klasör akışı
        kaldırıldı — çağrılırsa AttributeError olur ve Qt slot yakalanmayan
        istisnada süreci düşürür (canlıda sessiz çökme).
        """
        if self._close_finalized:
            return  # shutdown already follows the rule; setup is running
        from . import updater
        try:
            updater.spawn_installer(Path(launcher))
        except (updater.UpdateError, OSError) as exc:
            # If setup cannot start, the app must not quit: show the user the downloaded
            # tell the user where the file is, never hang.
            log.exception("Kurulum başlatılamadı")
            self.status_label.setText(t("Güncelleme indirildi; kurulum başlatılamadı."))
            self._show_update_error(t("Kurulum başlatılamadı; kurulum dosyasını elle çalıştırabilirsiniz."))
            QMessageBox.warning(
                self,
                t("Güncelleme indirildi"),
                t("Güncelleme indirildi ancak kurulum başlatılamadı.\n\n") +
                t("Ayrıntı: {exc}\n\n", exc=exc) +
                t("Kurulum dosyasını şuradan elle çalıştırabilirsiniz:\n") +
                f"{launcher}",
            )
            return
        if self._update_worker is not None:
            self._update_worker.wait(5000)
        self._close_requested = True
        self._queue_running = False
        if self._synth_worker and self._synth_worker.isRunning():
            self._synth_cancel_requested = True
            self._synth_worker.request_cancel()
        if self._compress_worker and self._compress_worker.isRunning():
            self._compress_worker.request_cancel()
        if hasattr(self, "_tools_studio") and self._tools_studio.is_running():
            self._tools_studio.request_cancel()
        self.close()

    def _on_theme_changed(self, _index: int):
        theme = self.theme_combo.currentData() if hasattr(self, "theme_combo") else "dark"
        self._resolved_theme = apply_theme(QApplication.instance(), theme)
        self._refresh_theme_icons()
        self._save_current_settings()

    def _on_ui_language_changed(self, _index: int):
        kod = self.ui_lang_combo.currentData() if hasattr(self, "ui_lang_combo") else "en"
        ui_set_language(kod or "en")
        self._set_option("ui_language", kod or "en")
        self._retranslate_ui()
        self._refresh_dynamic_texts()

    def _set_outputs_enabled(self, enabled: bool):
        for button in (self.btn_play, self.btn_stop, self.btn_save_wav, self.btn_save_mp3):
            button.setEnabled(enabled)

    def _set_engine_actions_enabled(self, enabled: bool):
        self.btn_generate.setEnabled(enabled)

    def _set_busy(self, busy: bool, message: str | None = None):
        if isinstance(self.btn_generate, ActionButton):
            if busy:
                self.btn_generate.set_busy(True, t("Üretiliyor"))
            else:
                self.btn_generate.set_busy(False)
                self._set_engine_actions_enabled(self.engine is not None)
        else:
            self._set_engine_actions_enabled(not busy and self.engine is not None)
        if message:
            self.status_label.setText(message)
        if busy:
            self.engine_status_pill.setText(t("ÇALIŞIYOR"))
            self.engine_status_pill.set_tone("info")
            if not (hasattr(self, "activity_bar") and self.activity_bar.is_showing_active()):
                self.progress.setRange(0, 0)
        elif self.engine is not None:
            self.engine_status_pill.setText(t("HAZIR"))
            self.engine_status_pill.set_tone("success")
            if not (hasattr(self, "activity_bar") and self.activity_bar.is_showing_active()):
                self.progress.setRange(0, 1)
                self.progress.setValue(0)
        self._refresh_engine_combo_enabled(busy=busy)

    def on_generate(self) -> bool:
        text = self.text_edit.toPlainText().strip()
        if not text:
            QMessageBox.warning(self, t("Uyarı"), t("Metin boş."))
            return False
        if not self.engine:
            QMessageBox.warning(self, t("Uyarı"), t("Motor henüz hazır değil."))
            return False
        if getattr(self.engine, "engine_name", self._engine_name) != self._engine_name:
            QMessageBox.warning(
                self,
                t("Uyarı"),
                t("Seçili ses motoru henüz yüklenmedi; motor yeniden hazırlanıyor."),
            )
            if not self._engine_loading:
                self._init_engine_async()
            return False
        if self._synth_worker and self._synth_worker.isRunning():
            QMessageBox.information(
                self, t("Üretim sürüyor"), t("Devam eden üretim bitmeden yeni üretim başlatılamaz.")
            )
            return False

        # Warn the user without a reference voice sample (EMA reads with one voice; optional).
        if self._needs_voice_warning():
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(t("Referans ses örneği yok"))
            box.setText(
                t("Referans ses örneği seçmediniz.\n") +
                t("Varsayılan ses kullanılacak; ses robotik olabilir.")
            )
            box.setInformativeText(t("Ses Örneği Seç, Yine de Üret veya İptal."))
            btn_select = box.addButton(t("Ses Örneği Seç"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(t("Yine de Üret"), QMessageBox.ButtonRole.DestructiveRole)
            btn_cancel = box.addButton(t("İptal"), QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(btn_select)
            box.exec()
            clicked = box.clickedButton()
            if clicked == btn_select:
                self.on_select_voice()
                return False  # This run is cancelled; if the user picked a voice, the next Produce resumes it
            if clicked == btn_cancel:
                return False
            # t("Produce anyway") -> do not ask again this session
            self._voice_warning_dismissed = True

        self.last_text = text
        self._save_current_settings()

        # Voice design (VoxCPM2 only): the description is prepended to the text.
        text = self._apply_voice_design(text)
        chunks = chunker.split_into_chunks(text)
        if not chunks:
            QMessageBox.warning(self, t("Uyarı"), t("Metin boş."))
            return False

        # Item 3: Multi-part production warning (skip modals during unattended queue runs)
        parts = len(chunks)
        if not self._queue_running:
            if parts > CONFIRM_CHUNK_COUNT:
                reply = QMessageBox.question(
                    self,
                    t("Çok parçalı üretim"),
                    t("{parts} parça üretilecek. Bu uzun sürer.\nDevam edilsin mi?", parts=parts),
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return False
            elif parts > WARN_CHUNK_COUNT:
                QMessageBox.warning(
                    self,
                    t("Parçalı üretim"),
                    t("Metin {parts} parçaya bölündü. Üretim uzun sürebilir.", parts=parts),
                )
        elif parts > WARN_CHUNK_COUNT:
            log.info("Kuyruk öğesi %d parçaya bölündü.", parts)

        self._synth_cancel_requested = False
        self._set_busy(True, t("Üretiliyor... 0/{n}", n=len(chunks)))
        self.progress.setRange(0, len(chunks) * 1000)
        self.progress.setValue(0)

        if self._queue_running and self._synth_dialog is not None and self._synth_dialog.isVisible():
            self._synth_dialog.reset_for_next_item(
                len(chunks),
                self._queue_completed + 1,
                max(self._queue_total, self._queue_completed + len(self._queue)),
            )
        else:
            if self._synth_dialog is not None:
                old_dlg = self._synth_dialog
                self._synth_dialog = None
                old_dlg.close()
                old_dlg.deleteLater()
            self._synth_dialog = SynthesisDialog(len(chunks), self)
            self._synth_dialog.cancel_requested.connect(self.on_cancel_synthesis)
            self._synth_dialog.show()

        worker = SynthWorker(self.engine, chunks, self._current_synthesis_settings(), parent=self)
        self._synth_worker = worker
        worker.chunk_started.connect(self._on_synth_chunk_started)
        worker.sampling_progress.connect(self._on_synth_sampling_progress)
        worker.chunk_done.connect(self._on_synth_chunk_done)
        worker.finished_ok.connect(self._on_synth_done)
        worker.cancelled.connect(self._on_synth_cancelled)
        worker.failed.connect(self._on_synth_failed)
        worker.finished.connect(lambda w=worker: self._on_synth_worker_finished(w))
        worker.start()
        return True

    def on_cancel_synthesis(self):
        if not self._synth_worker or not self._synth_worker.isRunning():
            return
        if self._synth_cancel_requested:
            return

        self._synth_cancel_requested = True
        self._synth_worker.request_cancel()
        self.status_label.setText(t("Üretim durduruluyor..."))
        audio_player.stop()
        if self._synth_dialog:
            self._synth_dialog.cancel_button.setEnabled(False)
            self._synth_dialog.status_label.setText(t("Üretim durduruluyor..."))
            self._synth_dialog.detail.appendPlainText("Üretim durduruluyor; model yanıt vermezse işlem zorla kesilecek.")

    def _on_synth_chunk_started(self, index: int, total: int, text: str):
        self.status_label.setText(t("Üretiliyor... Parça {i}/{n}", i=index, n=total))
        if self._synth_dialog:
            self._synth_dialog.chunk_started(index, total, text)

    def _on_synth_sampling_progress(
        self,
        index: int,
        total_chunks: int,
        percent: int,
        current: int,
        total_steps: int,
        elapsed: str,
        remaining: str,
        rate: str,
    ):
        value = (index - 1) * 1000 + int(percent * 10)
        self.progress.setRange(0, total_chunks * 1000)
        self.progress.setValue(min(value, total_chunks * 1000))
        rate_text = f" - {rate}" if rate else ""
        self.status_label.setText(
            t("Üretiliyor... Parça {index}/{total_chunks}: %{percent} ({current}/{total_steps}) | ", index=index, total_chunks=total_chunks, percent=percent, current=current, total_steps=total_steps) +
            t("Geçen: {elapsed} | Kalan: {remaining}{rate_text}", elapsed=elapsed, remaining=remaining, rate_text=rate_text)
        )
        if self._synth_dialog:
            self._synth_dialog.sampling_progress(index, total_chunks, percent, current, total_steps, elapsed, remaining, rate)

    def _on_synth_chunk_done(self, done: int, total: int, seconds: float):
        self.progress.setRange(0, total * 1000)
        self.progress.setValue(done * 1000)
        self.status_label.setText(t("Üretiliyor... {d}/{n} tamamlandı", d=done, n=total))
        if self._synth_dialog:
            self._synth_dialog.chunk_done(done, total, seconds)

    def _on_synth_done(self, wav, sr):
        if self._synth_cancel_requested:
            self._on_synth_cancelled(t("Üretim kullanıcı tarafından durduruldu."))
            return
        self._retire_synth_worker()
        wav = trim_leading_silence(wav, sr)
        self.last_wav = wav
        self.last_sr = sr
        self.waveform_view.set_data(wav)
        self._set_outputs_enabled(True)
        duration_text = f"{len(wav) / sr:.1f} sn"
        self.last_output_path = None
        save_error = None
        try:
            self.last_output_path = self._auto_save_generated_audio(wav, sr, self.last_text or self.text_edit.toPlainText())
            self._add_history_entry(self.last_output_path, self.last_text or self.text_edit.toPlainText(), duration_text)
        except Exception as exc:
            save_error = str(exc)
            log.exception("Otomatik kayit basarisiz")

        message = t("Üretildi - {duration_text} @ {sr} Hz", duration_text=duration_text, sr=sr)
        self._reset_progress()
        self._set_busy(False, message)
        # Item 1: Counter
        self.production_count += 1
        self.stats_label.setText(t("Toplam: {n} üretim", n=self.production_count))
        # Madde 2: Last path
        filename = os.path.basename(self.last_output_path) if self.last_output_path else "—"
        self.status_label.setText(t("{msg} | Son: {name}", msg=message, name=filename))
        if self.last_output_path:
            self.playback_hint.setText(t("{name} • {dur} • {sr} Hz", name=filename, dur=duration_text, sr=sr))
        elif save_error:
            self.playback_hint.setText(t("Ses hazır; otomatik kayıt tamamlanamadı: {err}", err=save_error))
        else:
            self.playback_hint.setText(t("Ses hazır • {dur} • {sr} Hz", dur=duration_text, sr=sr))

        # Auto-play is opt-in and always suppressed during batch queue production
        if getattr(self, "_auto_play_after_synth", False) and not self._queue_running:
            audio_player.play_tensor(wav, sr)

        # Queue: drop the finished entry from the list, free RAM, start the next one
        if self._queue_running and self._queue:
            self._queue.pop(0)
            self._queue_completed += 1
            self._refresh_queue_list()
            if self._queue:
                # Release large audio buffer between batch items to keep peak RAM bounded
                self.last_wav = None
                gc.collect()
                torch_mod = sys.modules.get("torch")
                if torch_mod is not None:
                    try:
                        if torch_mod.cuda.is_available():
                            torch_mod.cuda.empty_cache()
                    except Exception:
                        pass
                QTimer.singleShot(0, self._process_next_queue_item)
            else:
                self._queue_running = False
                done_msg = t("Kuyruk tamamlandı ({n} üretim).", n=self._queue_completed)
                self.status_label.setText(done_msg)
                if self._synth_dialog:
                    self._synth_dialog.finish_ok(done_msg)
        else:
            if self._synth_dialog:
                self._synth_dialog.finish_ok(message)

    def _on_synth_cancelled(self, msg: str):
        self._retire_synth_worker()
        self._synth_cancel_requested = False
        self._reset_progress()
        self._set_busy(False, msg)
        if self._synth_dialog:
            self._synth_dialog.finish_error(msg, cancelled=True)
        # Kuyruk: iptal edildi, kalan entry'ler korunur
        if self._queue_running:
            self._queue_running = False
            self.status_label.setText(t("Kuyruk durduruldu. {n} metin kaldı.", n=len(self._queue)))

    def _on_synth_failed(self, msg: str):
        if self._synth_cancel_requested:
            self._on_synth_cancelled(t("Üretim kullanıcı tarafından durduruldu."))
            return
        self._retire_synth_worker()
        self._reset_progress()
        self._set_busy(False, t("Sentez başarısız."))
        if self._synth_dialog:
            self._synth_dialog.finish_error(msg, cancelled=False)
        self._show_error(t("Sentez hatası"), msg)

        # Queue: unlock after failure (remaining texts are kept).
        if self._queue_running:
            self._queue_running = False
            self.status_label.setText(t("Kuyruk durduruldu (hata). {n} metin kaldı.", n=len(self._queue)))

    def _auto_save_generated_audio(self, wav, sr, text: str) -> str:
        """Üretimi seçilen biçimde çıktı klasörüne yaz (Ayarlar → Çıktı).

        WAV kayıpsız yazılır; MP3/OPUS pydub + ffmpeg ile üretilir. Dönüştürme
        başarısız olursa (ffmpeg yok/hatalı) aynı adla WAV kaydedilir ve durum
        çubuğuna not düşülür; üretim hiçbir durumda kaybolmaz.
        """
        fmt = self._output_format if self._output_format in VALID_OUTPUT_FORMATS else DEFAULT_OUTPUT_FORMAT
        extension = OUTPUT_FORMAT_EXTENSIONS.get(fmt, ".wav")
        os.makedirs(self.output_dir, exist_ok=True)
        file_path = unique_path(self.output_dir, safe_filename_from_text(text, extension))
        if fmt == OUTPUT_FORMAT_WAV:
            sf.write(file_path, _as_mono(wav), sr)
            return str(file_path)
        default_bitrate = DEFAULT_MP3_BITRATE if fmt == OUTPUT_FORMAT_MP3 else DEFAULT_OPUS_BITRATE
        bitrate = self._quality_by_format.get(fmt) or default_bitrate
        try:
            self._export_compressed(wav, sr, file_path, fmt, bitrate)
            return str(file_path)
        except Exception as exc:
            log.warning("Sıkıştırılmış çıktı yazılamadı (%s): %s", fmt, exc)
            fallback = file_path.with_suffix(".wav")
            sf.write(fallback, _as_mono(wav), sr)
            self.status_label.setText(
                t("{fmt} yazılamadı; WAV olarak kaydedildi: {name}", fmt=format_label(fmt), name=fallback.name))
            return str(fallback)

    def _export_compressed(self, wav, sr, file_path: Path, fmt: str, bitrate: str) -> None:
        """Stream float32 mono audio directly to ffmpeg (no pydub, no CMD popup)."""
        ffmpeg = audio_compressor._ffmpeg_path()
        sr_int = max(1, int(sr))
        codec_args = (
            ["-c:a", "libmp3lame", "-b:a", bitrate]
            if fmt == OUTPUT_FORMAT_MP3
            else ["-c:a", "libopus", "-b:a", bitrate, "-vbr", "on"]
        )
        cmd = [
            ffmpeg,
            "-y",
            "-nostdin",
            "-v", "error",
            "-f", "f32le",
            "-ar", str(sr_int),
            "-ac", "1",
            "-i", "pipe:0",
            *codec_args,
            str(file_path),
        ]
        mono = _as_mono(wav)
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=audio_compressor._no_window_flags(),
        )
        chunk_samples = sr_int  # 1-second chunks to keep peak RAM minimal
        try:
            assert proc.stdin is not None
            for start in range(0, mono.size, chunk_samples):
                piece = np.clip(mono[start:start + chunk_samples], -1.0, 1.0).astype("<f4", copy=False)
                proc.stdin.write(piece.tobytes())
            proc.stdin.close()
        except BrokenPipeError:
            pass
        finally:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
        try:
            stderr_bytes = proc.stderr.read() if proc.stderr else b""
            proc.wait(timeout=600)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise RuntimeError("FFmpeg zaman aşımı (600 sn).") from None
        if proc.returncode != 0:
            err = stderr_bytes.decode("utf-8", errors="replace").strip()
            tail = err.splitlines()[-1] if err else f"exit code {proc.returncode}"
            raise RuntimeError(f"FFmpeg hatası ({fmt}): {tail}")

    def on_play(self):
        if self.last_wav is not None and self.last_sr is not None:
            audio_player.play_tensor(self.last_wav, self.last_sr)

    def on_save_wav(self):
        if self.last_wav is None:
            return
        default_path = self.last_output_path or self._make_output_path(".wav")
        file_path, _ = QFileDialog.getSaveFileName(self, t("WAV olarak kaydet"), default_path, "WAV (*.wav)")
        if not file_path:
            return
        sf.write(file_path, _as_mono(self.last_wav), self.last_sr)
        self.last_output_path = file_path
        self._add_history_entry(file_path, self.last_text or self.text_edit.toPlainText(), f"{len(self.last_wav) / self.last_sr:.1f} sn")
        self.status_label.setText(t("Kaydedildi: {path}", path=file_path))

    def on_save_mp3(self):
        if self.last_wav is None:
            return
        default_path = self._make_output_path(".mp3")
        file_path, _ = QFileDialog.getSaveFileName(self, t("MP3 olarak kaydet"), default_path, "MP3 (*.mp3)")
        if not file_path:
            return
        try:
            bitrate = self._quality_by_format.get(OUTPUT_FORMAT_MP3) or DEFAULT_MP3_BITRATE
            self._export_compressed(self.last_wav, self.last_sr, Path(file_path), OUTPUT_FORMAT_MP3, bitrate)
            self._add_history_entry(file_path, self.last_text or self.text_edit.toPlainText(), f"{len(self.last_wav) / self.last_sr:.1f} sn")
            self.status_label.setText(t("Kaydedildi: {path}", path=file_path))
        except Exception as e:
            QMessageBox.warning(
                self,
                t("MP3 kayıt başarısız"),
                t("MP3 kaydı yapılamadı. WAV olarak kaydedebilirsin.\n\nAyrıntı:\n{e}", e=e),
            )

    def _add_compress_paths(self, paths: list[str]) -> None:
        for path in paths:
            if path not in self._compress_files:
                self._compress_files.append(path)
                size = os.path.getsize(path) if os.path.exists(path) else 0
                size_str = f"{size / 1_048_576:.1f} MB" if size > 0 else "?"
                self.compress_file_list.addItem(f"{os.path.basename(path)}  ({size_str})")
        self.status_label.setText(t("Sıkıştırma listesi: {n} dosya", n=len(self._compress_files)))

    def on_compress_add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, t("Sıkıştırılacak ses dosyalarını seç"), "",
            t("Ses dosyası (*.wav *.mp3 *.flac *.ogg *.opus);;Tüm dosyalar (*.*)")
        )
        if not paths:
            return
        self._add_compress_paths(paths)

    def on_compress_clear(self):
        self._compress_files.clear()
        self.compress_file_list.clear()
        self.compress_results.clear()
        self.status_label.setText(t("Sıkıştırma listesi temizlendi."))

    def on_compress_select_output_dir(self):
        directory = QFileDialog.getExistingDirectory(self, t("Sıkıştırılmış dosyalar için çıktı klasörü seç"), self.compress_output_dir or "")
        if not directory:
            return
        self.compress_output_dir = directory
        self.compress_output_label.setText(directory)
        self.compress_output_label.setProperty("muted", False)
        self._refresh_widget_style(self.compress_output_label)
        if hasattr(self, "_tools_studio") and self._tools_studio.panel(0) is not None:
            self._tools_studio.panel(0).output_dir_edit.setText(directory)
        self._save_current_settings()

    def on_compress_clear_output_dir(self):
        self.compress_output_dir = None
        self.compress_output_label.setText(t("(boş = orijinal dosyanın yanına kaydet)"))
        mark_muted(self.compress_output_label)
        self._refresh_widget_style(self.compress_output_label)
        self.compress_output_label.setWordWrap(True)
        if hasattr(self, "_tools_studio") and self._tools_studio.panel(0) is not None:
            self._tools_studio.panel(0).output_dir_edit.setText("")
        self._save_current_settings()

    def on_compress_start(self):
        if self._compress_worker and self._compress_worker.isRunning():
            QMessageBox.information(
                self, t("Sıkıştırma sürüyor"), t("Devam eden sıkıştırma bitmeden yenisi başlatılamaz.")
            )
            return
        if not self._compress_files:
            QMessageBox.information(self, t("Liste boş"), t("Önce sıkıştırılacak dosyaları ekleyin."))
            return
        if not audio_compressor.ffmpeg_available():
            QMessageBox.warning(self, t("FFmpeg bulunamadı"),
                               t("Sistemde FFmpeg bulunamadı. Sıkıştırma yapılamaz.\n\n") +
                               t("FFmpeg kurmak için:\n")
                               + t("winget install Gyan.FFmpeg --accept-package-agreements --accept-source-agreements"))
            return

        if isinstance(self.btn_compress_start, ActionButton):
            self.btn_compress_start.set_busy(True, t("Sıkıştırılıyor…"))
        else:
            self.btn_compress_start.setEnabled(False)
        self.btn_compress_add.setEnabled(False)
        self.btn_compress_clear.setEnabled(False)
        self.compress_results.clear()
        self.status_label.setText(t("Sıkıştırma başlatıldı..."))
        self._compress_ok_count = 0
        self._compress_fail_count = 0

        bitrate = self.compress_bitrate_combo.currentData()
        ch = 1
        if hasattr(self, "_tools_studio") and self._tools_studio.panel(0) is not None:
            ch_combo = getattr(self._tools_studio.panel(0), "ch_combo", None)
            if ch_combo is not None and ch_combo.currentData():
                ch = int(ch_combo.currentData())
        self._compress_worker = CompressWorker(
            list(self._compress_files), bitrate=bitrate, channels=ch, output_dir=self.compress_output_dir
        )
        self._compress_worker.file_done.connect(self._on_compress_file_done)
        self._compress_worker.all_finished.connect(self._on_compress_finished)
        self._compress_worker.cancelled.connect(self._on_compress_cancelled)
        self._compress_worker.finished.connect(self._on_background_worker_finished)
        self._compress_worker.start()

    def _on_compress_file_done(self, result: audio_compressor.CompressionResult):
        name = result.input_path.name
        if result.ok:
            self._compress_ok_count += 1
            orig_mb = result.original_size / 1_048_576
            comp_mb = result.compressed_size / 1_048_576
            pct = (1 - result.ratio) * 100 if result.ratio else 0
            output_str = f"  → {result.output_path}" if result.output_path else ""
            self._append_compress_result(
                t("✓ {name}  {orig_mb:.1f} MB → {comp_mb:.1f} MB  (%{pct:.0f} küçüldü)", name=name, orig_mb=orig_mb, comp_mb=comp_mb, pct=pct),
                "success",
            )
            if output_str:
                self._append_compress_result(output_str, "muted")
            log.info(
                "Opus sıkıştırma başarılı: %s (%.1f MB → %.1f MB, %s, %.1f sn)",
                name, orig_mb, comp_mb, result.bitrate, result.duration_seconds,
            )
        else:
            self._compress_fail_count += 1
            self._append_compress_result(f"✗ {name}  — {result.error}", "danger")
            log.warning("Opus sıkıştırma başarısız: %s — %s", name, result.error)

    def _append_compress_result(self, text: str, tone: str) -> None:
        self.compress_results.addItem(text)
        item = self.compress_results.item(self.compress_results.count() - 1)
        item.setData(Qt.ItemDataRole.UserRole, tone)
        self._style_compress_result_item(item)

    def _style_compress_result_item(self, item) -> None:
        colors = theme_tokens(self._resolved_theme)["colors"]
        token = {
            "success": "success",
            "danger": "danger",
            "muted": "text_muted",
        }.get(item.data(Qt.ItemDataRole.UserRole), "text_secondary")
        item.setForeground(QColor(colors[token]))

    def _refresh_compress_result_colors(self) -> None:
        if not hasattr(self, "compress_results"):
            return
        for index in range(self.compress_results.count()):
            self._style_compress_result_item(self.compress_results.item(index))

    def _on_compress_finished(self):
        if isinstance(self.btn_compress_start, ActionButton):
            self.btn_compress_start.set_busy(False)
        else:
            self.btn_compress_start.setEnabled(True)
        self.btn_compress_add.setEnabled(True)
        self.btn_compress_clear.setEnabled(True)
        total = self._compress_ok_count + self._compress_fail_count
        msg = t("✓ {ok} başarılı", ok=self._compress_ok_count)
        if self._compress_fail_count > 0:
            msg += t(", ✗ {fail} başarısız", fail=self._compress_fail_count)
        self.status_label.setText(t("Sıkıştırma tamamlandı: {msg}", msg=msg))
        QMessageBox.information(
            self,
            t("Sıkıştırma tamamlandı"),
            t("Sıkıştırma tamamlandı.\n\n{msg}\n\nToplam: {total} dosya", msg=msg, total=total),
        )

    def _on_compress_cancelled(self):
        if isinstance(self.btn_compress_start, ActionButton):
            self.btn_compress_start.set_busy(False)
        else:
            self.btn_compress_start.setEnabled(True)
        self.btn_compress_add.setEnabled(True)
        self.btn_compress_clear.setEnabled(True)
        self.status_label.setText(t("Sıkıştırma güvenli şekilde durduruldu."))

    def _reset_progress(self):
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
