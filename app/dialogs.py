"""Voxora Studio dialog windows.

The dialogs keep their public signals, attributes and progress methods stable,
while sharing the same cards, headers and action hierarchy as the main window.
All visual styling lives in :mod:`app.theme`.
"""
from __future__ import annotations
from i18n import t

from PyQt6.QtCore import QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QVBoxLayout,
)

from .constants import REFERENCE_SAMPLE_TEXT
from .theme import application_icon
from .widgets import ActionButton, PageHeader, SectionCard, StatusPill

__all__ = ["ModelLoadDialog", "VoiceGuideDialog", "SynthesisDialog", "TranscribeDialog", "ModelScanDialog"]


def _dialog_actions(parent: QDialog) -> tuple[QFrame, QHBoxLayout]:
    """Create the one canonical action row used by a dialog."""
    container = QFrame(parent)
    container.setObjectName("dialogActions")
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    layout.addStretch(1)
    return container, layout


class ModelLoadDialog(QDialog):
    """Model indirme/yükleme sürecini kullanıcıya görünür yapar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("modelLoadDialog")
        self.setWindowIcon(application_icon())
        self.setWindowTitle(t("Model hazırlanıyor"))
        self.setModal(False)
        self.resize(600, 390)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(18)

        self.state_pill = StatusPill(t("Hazırlanıyor"), "info", self)
        self.header = PageHeader(
            t("Ses motoru hazırlanıyor..."),
            t("Yerel üretim motoru kullanıma hazırlanıyor."),
            self.state_pill,
            self,
        )
        self.header.setProperty("context", "dialog")
        self.title_label = self.header.title_label
        self.title_label.setObjectName("dialogTitle")
        self.header.subtitle_label.setObjectName("dialogSubtitle")
        root.addWidget(self.header)

        self.body_card = SectionCard(parent=self)
        self.body_card.setProperty("context", "dialogBody")

        self.status_label = QLabel(
            t("İlk çalıştırmada model dosyaları indirilebilir; bu birkaç dakika sürebilir."),
            self.body_card,
        )
        self.status_label.setObjectName("dialogStatus")
        self.status_label.setWordWrap(True)
        self.body_card.content_layout.addWidget(self.status_label)

        self.progress = QProgressBar(self.body_card)
        self.progress.setObjectName("dialogProgress")
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.body_card.content_layout.addWidget(self.progress)

        self.detail = QPlainTextEdit(self.body_card)
        self.detail.setObjectName("dialogDetails")
        self.detail.setReadOnly(True)
        self.detail.setMaximumBlockCount(200)
        self.detail.setPlaceholderText(t("Model hazırlama ayrıntıları burada görünecek."))
        self.body_card.content_layout.addWidget(self.detail, stretch=1)
        root.addWidget(self.body_card, stretch=1)

        actions, action_layout = _dialog_actions(self)
        self.close_button = ActionButton(
            t("Kapat"),
            actions,
            variant="primary",
            icon_name="close",
        )
        self.close_button.setProperty("dialogAction", "close")
        self.close_button.setEnabled(False)
        self.close_button.clicked.connect(self.accept)
        action_layout.addWidget(self.close_button)
        root.addWidget(actions)

        self._seconds = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)
        self.finished.connect(lambda _result: self._timer.stop())

    def _tick(self):
        self._seconds += 1
        self.title_label.setText(
            t("Ses motoru hazırlanıyor... ({seconds} sn)", seconds=self._seconds)
        )

    def add_status(self, message: str):
        self.status_label.setText(message)
        self.detail.appendPlainText(message)

    def finish_ok(self, message: str):
        self._timer.stop()
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.title_label.setText(t("Model hazır"))
        self.state_pill.setText(t("Hazır"))
        self.state_pill.set_tone("success")
        self.add_status(message)
        self.close_button.set_icon_name("check")
        self.close_button.setEnabled(True)
        QTimer.singleShot(900, self.accept)

    def finish_error(self, message: str):
        self._timer.stop()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.title_label.setText(t("Model yüklenemedi"))
        self.state_pill.setText(t("Hata"))
        self.state_pill.set_tone("danger")
        self.add_status(message)
        self.close_button.setEnabled(True)


class VoiceGuideDialog(QDialog):
    """Referans ses kaydı için kısa rehber penceresi."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("voiceGuideDialog")
        self.setWindowIcon(application_icon())
        self.setWindowTitle(t("Ses Örneği Rehberi"))
        self.resize(680, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(18)

        self.header = PageHeader(
            t("Daha iyi benzerlik için ses örneği"),
            t("Temiz ve doğal bir referans, üretilen sesin karakterini belirler."),
            parent=self,
        )
        self.header.setProperty("context", "dialog")
        self.header.title_label.setObjectName("dialogTitle")
        self.header.subtitle_label.setObjectName("dialogSubtitle")
        root.addWidget(self.header)

        guidance_card = SectionCard(
            t("Kayıt standardı"),
            t("Önerilen süre 5–20 saniye; ideal hedef 10–15 saniye temiz, tek kişilik konuşmadır."),
            self,
        )
        guidance_card.setProperty("context", "dialogBody")
        tips = QLabel(
            t("• Tek kişi konuşsun, arka plan sessiz olsun.\n") +
            t("• Müzik, yankı ve mikrofon patlaması olmasın.\n") +
            t("• Üreteceğin tarza yakın bir tonla oku.\n") +
            t("• Çok hızlı okuma; doğal duraklamalar bırak."),
            guidance_card,
        )
        tips.setObjectName("dialogGuidance")
        tips.setWordWrap(True)
        guidance_card.content_layout.addWidget(tips)
        root.addWidget(guidance_card)

        sample_card = SectionCard(
            t("Okunacak örnek metin"),
            t("Kaydı alırken aşağıdaki metni doğal bir ritimle oku."),
            self,
        )
        sample_card.setProperty("context", "dialogBody")
        self.sample_text = QPlainTextEdit(sample_card)
        self.sample_text.setObjectName("dialogDetails")
        self.sample_text.setPlainText(REFERENCE_SAMPLE_TEXT)
        self.sample_text.setReadOnly(True)
        sample_card.content_layout.addWidget(self.sample_text, stretch=1)
        root.addWidget(sample_card, stretch=1)

        actions, action_layout = _dialog_actions(self)
        self.btn_copy = ActionButton(
            t("Metni Kopyala"),
            actions,
            variant="secondary",
            icon_name="copy",
        )
        self.btn_copy.setProperty("dialogAction", "copy")
        self.btn_close = ActionButton(
            t("Tamam"),
            actions,
            variant="primary",
            icon_name="check",
        )
        self.btn_close.setProperty("dialogAction", "close")
        self.btn_copy.clicked.connect(self.copy_text)
        self.btn_close.clicked.connect(self.accept)
        action_layout.addWidget(self.btn_copy)
        action_layout.addWidget(self.btn_close)
        root.addWidget(actions)

    def copy_text(self):
        QApplication.clipboard().setText(REFERENCE_SAMPLE_TEXT)
        self.btn_copy.setText(t("Kopyalandı"))
        self.btn_copy.set_icon_name("check")


class SynthesisDialog(QDialog):
    """Ses üretim sürecini görünür yapar."""

    cancel_requested = pyqtSignal()

    def __init__(self, total_chunks: int, parent=None):
        super().__init__(parent)
        self.setObjectName("synthesisDialog")
        self.setWindowIcon(application_icon())
        self.total_chunks = max(total_chunks, 1)
        self.setWindowTitle(t("Ses üretiliyor"))
        self.setModal(False)
        self.resize(600, 410)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(18)

        self.state_pill = StatusPill(t("Üretiliyor"), "info", self)
        self.header = PageHeader(
            t("Ses üretimi başladı"),
            t("Metin, yerel ses motoruyla parça parça işleniyor."),
            self.state_pill,
            self,
        )
        self.header.setProperty("context", "dialog")
        self.title_label = self.header.title_label
        self.title_label.setObjectName("dialogTitle")
        self.header.subtitle_label.setObjectName("dialogSubtitle")
        root.addWidget(self.header)

        self.body_card = SectionCard(parent=self)
        self.body_card.setProperty("context", "dialogBody")

        self.status_label = QLabel(
            t("Metin {parts} parçaya bölündü.", parts=self.total_chunks), self.body_card
        )
        self.status_label.setObjectName("dialogStatus")
        self.status_label.setWordWrap(True)
        self.body_card.content_layout.addWidget(self.status_label)

        self.progress = QProgressBar(self.body_card)
        self.progress.setObjectName("dialogProgress")
        self.progress.setRange(0, self.total_chunks * 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.body_card.content_layout.addWidget(self.progress)

        self.detail = QPlainTextEdit(self.body_card)
        self.detail.setObjectName("dialogDetails")
        self.detail.setReadOnly(True)
        self.detail.setMaximumBlockCount(300)
        self.detail.setPlaceholderText(t("Üretim ayrıntıları burada görünecek."))
        self.body_card.content_layout.addWidget(self.detail, stretch=1)
        root.addWidget(self.body_card, stretch=1)

        actions, action_layout = _dialog_actions(self)
        self.cancel_button = ActionButton(
            t("Üretimi Durdur"),
            actions,
            variant="destructive",
            icon_name="stop",
        )
        self.cancel_button.setProperty("dialogAction", "cancel")
        self.cancel_button.clicked.connect(self._request_cancel)
        self.close_button = ActionButton(
            t("Kapat"),
            actions,
            variant="primary",
            icon_name="close",
        )
        self.close_button.setProperty("dialogAction", "close")
        self.close_button.setEnabled(False)
        self.close_button.clicked.connect(self.accept)
        action_layout.addWidget(self.cancel_button)
        action_layout.addWidget(self.close_button)
        root.addWidget(actions)

        self._seconds = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)
        self.finished.connect(lambda _result: self._timer.stop())

    def _tick(self):
        self._seconds += 1
        self.title_label.setText(
            t("Ses üretiliyor... ({seconds} sn)", seconds=self._seconds)
        )

    def _request_cancel(self):
        self.cancel_button.setEnabled(False)
        self.state_pill.setText(t("Durduruluyor"))
        self.state_pill.set_tone("warning")
        self.status_label.setText(t("Durdurma isteği alındı. Üretim kesiliyor..."))
        self.detail.appendPlainText(
            t("Durdurma isteği alındı. Gerekirse işlem zorla kesilecek."))
        self.cancel_requested.emit()

    def chunk_started(self, index: int, total: int, text: str):
        preview = text.replace("\n", " ").strip()
        if len(preview) > 120:
            preview = preview[:117] + "..."
        self.progress.setRange(0, total * 1000)
        self.progress.setValue((index - 1) * 1000)
        self.status_label.setText(
            t("Parça {index}/{total} işleniyor...", index=index, total=total))
        self.detail.appendPlainText(
            t("Parça {index}/{total} başladı: {preview}",
              index=index, total=total, preview=preview))

    def sampling_progress(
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
            t("Parça {index}/{total_chunks}: %{percent} ({current}/{total_steps}) | ", index=index, total_chunks=total_chunks, percent=percent, current=current, total_steps=total_steps) +
            t("Geçen: {elapsed} | Kalan: {remaining}{rate_text}", elapsed=elapsed, remaining=remaining, rate_text=rate_text)
        )

    def chunk_done(self, done: int, total: int, seconds: float):
        self.progress.setRange(0, total * 1000)
        self.progress.setValue(done * 1000)
        pct = int(round((done * 100.0) / max(1, total)))
        eta_text = ""
        if done > 0 and done < total and self._seconds > 0:
            est_total = self._seconds * (float(total) / float(done))
            rem = max(0, int(round(est_total - self._seconds)))
            eta_text = t(" • Kalan ~{mm}:{ss}", mm=rem // 60, ss=f"{rem % 60:02d}")
        elapsed_text = f"{self._seconds // 60:02d}:{self._seconds % 60:02d}"
        self.status_label.setText(
            t(
                "Parça {done}/{total} tamamlandı (%{pct}) • Geçen: {elapsed}{eta}",
                done=done,
                total=total,
                pct=pct,
                elapsed=elapsed_text,
                eta=eta_text,
            )
        )
        self.detail.appendPlainText(
            t("Parça {done}/{total} tamamlandı: {seconds} sn",
              done=done, total=total, seconds=f"{seconds:.1f}"))

    def reset_for_next_item(self, total_chunks: int, queue_done: int, queue_total: int):
        """Reuse the active dialog for the next queue item without stealing focus."""
        self.total_chunks = max(1, int(total_chunks))
        self.progress.setRange(0, self.total_chunks * 1000)
        self.progress.setValue(0)
        self.title_label.setText(t("Ses üretiliyor... ({seconds} sn)", seconds=self._seconds))
        self.state_pill.setText(t("Üretiliyor"))
        self.state_pill.set_tone("info")
        self.status_label.setText(
            t(
                "Kuyruk {done}/{total} • {parts} parça",
                done=queue_done,
                total=queue_total,
                parts=self.total_chunks,
            )
        )
        self.detail.appendPlainText(
            f"─── " + t("Kuyruk {done}/{total} ({parts} parça)", done=queue_done, total=queue_total, parts=self.total_chunks)
        )
        self.cancel_button.setEnabled(True)
        self.close_button.setEnabled(False)
        if not self._timer.isActive():
            self._timer.start(1000)

    def finish_ok(self, message: str):
        self._timer.stop()
        self.progress.setValue(self.progress.maximum())
        self.title_label.setText(t("Ses hazır"))
        self.state_pill.setText(t("Hazır"))
        self.state_pill.set_tone("success")
        self.status_label.setText(message)
        self.detail.appendPlainText(message)
        self.cancel_button.setEnabled(False)
        self.close_button.set_icon_name("check")
        self.close_button.setEnabled(True)
        QTimer.singleShot(1100, self.accept)

    def finish_error(self, message: str, cancelled: bool = False):
        self._timer.stop()
        lower = message.lower()
        was_cancelled = cancelled or any(
            token in lower for token in ("durdur", "stopped", "cancel")
        )
        self.title_label.setText(
            t("Üretim durduruldu") if was_cancelled else t("Üretim başarısız"))
        self.state_pill.setText(t("Durduruldu") if was_cancelled else t("Hata"))
        self.state_pill.set_tone("warning" if was_cancelled else "danger")
        self.status_label.setText(message)
        self.detail.appendPlainText(message)
        self.cancel_button.setEnabled(False)
        self.close_button.setEnabled(True)


class TranscribeDialog(QDialog):
    """Live progress dialog for Speech-to-Text (STT) transcription."""

    cancel_requested = pyqtSignal()

    def __init__(self, engine_label: str, filename: str, parent=None):
        super().__init__(parent)
        self.setObjectName("transcribeDialog")
        self.setWindowIcon(application_icon())
        self.setWindowTitle(t("Sesten yazıya çevriliyor"))
        self.setModal(False)
        self.resize(620, 400)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(18)

        self.state_pill = StatusPill(t("Çevriliyor"), "info", self)
        self.header = PageHeader(
            t("Sesten yazıya dönüştürme başladı"),
            f"{engine_label} • {filename}",
            self.state_pill,
            self,
        )
        self.header.setProperty("context", "dialog")
        self.title_label = self.header.title_label
        self.title_label.setObjectName("dialogTitle")
        self.header.subtitle_label.setObjectName("dialogSubtitle")
        root.addWidget(self.header)

        self.body_card = SectionCard(parent=self)
        self.body_card.setProperty("context", "dialogBody")

        self.status_label = QLabel(t("Hazırlanıyor…"), self.body_card)
        self.status_label.setObjectName("dialogStatus")
        self.status_label.setWordWrap(True)
        self.body_card.content_layout.addWidget(self.status_label)

        self.progress = QProgressBar(self.body_card)
        self.progress.setObjectName("dialogProgress")
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.body_card.content_layout.addWidget(self.progress)

        self.detail = QPlainTextEdit(self.body_card)
        self.detail.setObjectName("dialogDetails")
        self.detail.setReadOnly(True)
        self.detail.setMaximumBlockCount(300)
        self.detail.setPlaceholderText(t("Dönüştürme aşamaları burada görünecek."))
        self.body_card.content_layout.addWidget(self.detail, stretch=1)
        root.addWidget(self.body_card, stretch=1)

        actions, action_layout = _dialog_actions(self)
        self.cancel_button = ActionButton(
            t("Durdur"),
            actions,
            variant="destructive",
            icon_name="stop",
        )
        self.cancel_button.setProperty("dialogAction", "cancel")
        self.cancel_button.clicked.connect(self._request_cancel)
        self.close_button = ActionButton(
            t("Kapat"),
            actions,
            variant="primary",
            icon_name="close",
        )
        self.close_button.setProperty("dialogAction", "close")
        self.close_button.setEnabled(False)
        self.close_button.clicked.connect(self.accept)
        action_layout.addWidget(self.cancel_button)
        action_layout.addWidget(self.close_button)
        root.addWidget(actions)

        self._seconds = 0
        self._last_percent = 0
        self._last_stage = ""
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)
        self.finished.connect(lambda _result: self._timer.stop())

    def _tick(self):
        self._seconds += 1
        self.title_label.setText(
            t("Sesten yazıya çevriliyor... ({seconds} sn)", seconds=self._seconds)
        )

    def _request_cancel(self):
        self.cancel_button.setEnabled(False)
        self.state_pill.setText(t("Durduruluyor"))
        self.state_pill.set_tone("warning")
        self.status_label.setText(t("Durdurma isteği alındı…"))
        self.detail.appendPlainText(t("Durdurma isteği alındı."))
        self.cancel_requested.emit()

    def add_status(self, message: str):
        if message:
            self.status_label.setText(message)
            self.detail.appendPlainText(message)

    def update_progress(self, percent: int, stage: str, detail: str = ""):
        pct = max(0, min(100, int(percent)))
        self._last_percent = pct
        self.progress.setRange(0, 1000)
        self.progress.setValue(pct * 10)
        eta_text = ""
        if pct >= 5 and pct < 100 and self._seconds > 0:
            est_total = self._seconds * (100.0 / float(pct))
            rem = max(0, int(round(est_total - self._seconds)))
            eta_text = t(" • Kalan ~{mm}:{ss}", mm=rem // 60, ss=f"{rem % 60:02d}")
        elapsed_text = f"{self._seconds // 60:02d}:{self._seconds % 60:02d}"
        head = f"{stage} — %{pct} • {elapsed_text}{eta_text}"
        self.status_label.setText(f"{head} ({detail})" if detail else head)
        if stage and stage != self._last_stage:
            self._last_stage = stage
            self.detail.appendPlainText(f"[{elapsed_text}] {stage}" + (f": {detail}" if detail else ""))
        elif detail:
            self.detail.appendPlainText(f"[{elapsed_text}] %{pct} — {detail}")

    def finish_ok(self, message: str):
        self._timer.stop()
        self.progress.setRange(0, 1000)
        self.progress.setValue(1000)
        self.title_label.setText(t("Metin hazır"))
        self.state_pill.setText(t("Hazır"))
        self.state_pill.set_tone("success")
        self.status_label.setText(message)
        self.detail.appendPlainText(message)
        self.cancel_button.setEnabled(False)
        self.close_button.set_icon_name("check")
        self.close_button.setEnabled(True)
        QTimer.singleShot(1100, self.accept)

    def finish_error(self, message: str, cancelled: bool = False):
        self._timer.stop()
        lower = message.lower()
        was_cancelled = cancelled or any(
            token in lower for token in ("durdur", "stopped", "cancel")
        )
        self.title_label.setText(
            t("Dönüştürme durduruldu") if was_cancelled else t("Dönüştürme başarısız"))
        self.state_pill.setText(t("Durduruldu") if was_cancelled else t("Hata"))
        self.state_pill.set_tone("warning" if was_cancelled else "danger")
        self.status_label.setText(message)
        self.detail.appendPlainText(message)
        self.cancel_button.setEnabled(False)
        self.close_button.setEnabled(True)


class ModelScanDialog(QDialog):
    """Scan all PC drives (or a chosen folder) and link existing models live."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from app import model_scanner

        self.setObjectName("modelScanDialog")
        self.setWindowIcon(application_icon())
        self.setWindowTitle(t("Yerel Model Ara"))
        self.resize(740, 520)
        self._worker = None
        self._linked_count = 0
        self._seen_keys: set[tuple[str, str, str]] = set()
        self._drive_checks: list[tuple[QCheckBox, object]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(14)

        self.state_pill = StatusPill(t("Hazır"), "info", self)
        self.header = PageHeader(
            t("Bilgisayarda model ara"),
            t("Tüm disklerdeki mevcut modelleri (farklı klasör adları dahil) otomatik bulup bağlar."),
            self.state_pill,
            self,
        )
        self.header.setProperty("context", "dialog")
        self.header.title_label.setObjectName("dialogTitle")
        self.header.subtitle_label.setObjectName("dialogSubtitle")
        root.addWidget(self.header)

        controls_card = SectionCard(parent=self)
        controls_card.setProperty("context", "dialogBody")

        # Drive selection row (auto-detected fixed & removable drives)
        drives = model_scanner.list_pc_drives()
        drives_row = QHBoxLayout()
        drives_row.setSpacing(10)
        drives_lbl = QLabel(t("Taranacak diskler:"), controls_card)
        drives_lbl.setObjectName("modelMeta")
        drives_row.addWidget(drives_lbl)
        for drive_path, kind in drives:
            label = str(drive_path)
            if kind == "removable":
                label = f"{drive_path} ({t('Çıkarılabilir')})"
            cb = QCheckBox(label, controls_card)
            cb.setChecked(kind == "fixed")
            drives_row.addWidget(cb)
            self._drive_checks.append((cb, drive_path))
        drives_row.addStretch(1)
        controls_card.content_layout.addLayout(drives_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)
        self.btn_quick_scan = ActionButton(
            t("Tüm Bilgisayarı Tara"), controls_card, variant="primary", size="small", icon_name="search"
        )
        self.btn_pick_folder = ActionButton(
            t("Özel Klasör Seç"), controls_card, variant="secondary", size="small", icon_name="folder"
        )
        self.btn_stop = ActionButton(
            t("Durdur"), controls_card, variant="ghost", size="small", icon_name="stop"
        )
        self.btn_stop.setEnabled(False)
        ctrl_row.addWidget(self.btn_quick_scan)
        ctrl_row.addWidget(self.btn_pick_folder)
        ctrl_row.addWidget(self.btn_stop)
        ctrl_row.addStretch(1)
        controls_card.content_layout.addLayout(ctrl_row)

        self.status_label = QLabel(
            t("Önce yapay zekâ ve önbellek klasörleri, ardından seçili tüm diskler paralel taranır. Bulunanlar anında listelenir."),
            controls_card,
        )
        self.status_label.setObjectName("dialogStatus")
        self.status_label.setWordWrap(True)
        controls_card.content_layout.addWidget(self.status_label)

        self.progress = QProgressBar(controls_card)
        self.progress.setObjectName("dialogProgress")
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        controls_card.content_layout.addWidget(self.progress)
        root.addWidget(controls_card)

        list_card = SectionCard(t("Bulunan modeller"), parent=self)
        list_card.setProperty("context", "dialogBody")
        self.results_list = QListWidget(list_card)
        self.results_list.setObjectName("modelScanResults")
        list_card.content_layout.addWidget(self.results_list, stretch=1)
        root.addWidget(list_card, stretch=1)

        actions, action_layout = _dialog_actions(self)
        self.btn_close = ActionButton(
            t("Kapat"), actions, variant="ghost", icon_name="close"
        )
        self.btn_link = ActionButton(
            t("Seçilenleri Bağla"), actions, variant="primary", icon_name="check"
        )
        self.btn_link.setEnabled(False)
        action_layout.addWidget(self.btn_close)
        action_layout.addWidget(self.btn_link)
        root.addWidget(actions)

        self.btn_quick_scan.clicked.connect(self._on_scan_drives)
        self.btn_pick_folder.clicked.connect(self._on_pick_folder)
        self.btn_stop.clicked.connect(self._on_stop_scan)
        self.btn_link.clicked.connect(self._on_link_selected)
        self.btn_close.clicked.connect(self.reject)
        self.results_list.itemChanged.connect(lambda _item: self._sync_link_button())
        self.finished.connect(lambda _res: self._stop_worker_sync())

    @property
    def linked_count(self) -> int:
        return self._linked_count

    def selected_drives(self) -> list:
        return [path for cb, path in self._drive_checks if cb.isChecked()]

    def _on_scan_drives(self) -> None:
        drives = self.selected_drives()
        if not drives:
            self.state_pill.setText(t("Uyarı"))
            self.state_pill.set_tone("warning")
            self.status_label.setText(t("En az bir disk seçin."))
            return
        self._start_scan(drives)

    def _on_pick_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, t("Taranacak klasörü seçin"))
        if not folder:
            return
        from pathlib import Path

        self._start_scan([Path(folder)])

    def _start_scan(self, roots) -> None:
        from app.workers import ModelScanWorker

        if self._worker is not None and self._worker.isRunning():
            return
        self.results_list.clear()
        self._seen_keys.clear()
        self.btn_link.setEnabled(False)
        self.btn_quick_scan.setEnabled(False)
        self.btn_pick_folder.setEnabled(False)
        self.btn_stop.setEnabled(True)
        for cb, _ in self._drive_checks:
            cb.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.state_pill.setText(t("Taranıyor"))
        self.state_pill.set_tone("info")
        self.status_label.setText(t("Klasörler taranıyor…"))

        worker = ModelScanWorker(roots, max_depth=16, parent=self)
        worker.progress.connect(self._on_scan_progress)
        worker.found_one.connect(self._append_discovered)
        worker.finished_ok.connect(self._on_scan_done)
        worker.failed.connect(self._on_scan_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()

    def _on_stop_scan(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self.status_label.setText(t("Arama durduruluyor…"))
            self.btn_stop.setEnabled(False)

    def _stop_worker_sync(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(2000)

    def _restore_scan_controls(self) -> None:
        self.progress.setVisible(False)
        self.btn_quick_scan.setEnabled(True)
        self.btn_pick_folder.setEnabled(True)
        self.btn_stop.setEnabled(False)
        for cb, _ in self._drive_checks:
            cb.setEnabled(True)

    def _on_worker_finished(self) -> None:
        worker = self.sender()
        if self._worker is worker:
            self._worker = None
        if worker is not None:
            worker.deleteLater()

    def _on_scan_progress(self, count: int, path_text: str) -> None:
        if not path_text:
            return
        short = path_text if len(path_text) <= 72 else "…" + path_text[-71:]
        self.status_label.setText(t("{count} klasör tarandı · {path}", count=count, path=short))

    def _on_scan_failed(self, message: str) -> None:
        self._restore_scan_controls()
        self.state_pill.setText(t("Hata"))
        self.state_pill.set_tone("danger")
        self.status_label.setText(message)

    def _append_discovered(self, entry) -> None:
        key = (entry.category, entry.engine_key, str(entry.path))
        if key in self._seen_keys:
            return
        self._seen_keys.add(key)
        self.results_list.blockSignals(True)
        mb = entry.size_bytes / (1024 * 1024)
        size_txt = f"{mb / 1024:.1f} GB" if mb >= 1000 else f"{mb:.0f} MB"
        kind = entry.category.upper()
        linked_tag = f"  [{t('Zaten bağlı')}]" if entry.already_linked else ""
        text = f"{entry.label} ({kind} · {size_txt}){linked_tag}\n{entry.path}"
        item = QListWidgetItem(text)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(
            Qt.CheckState.Unchecked if entry.already_linked else Qt.CheckState.Checked
        )
        item.setData(Qt.ItemDataRole.UserRole, entry)
        self.results_list.addItem(item)
        self.results_list.blockSignals(False)
        self.state_pill.setText(t("{n} bulundu", n=self.results_list.count()))
        self.state_pill.set_tone("success")
        self._sync_link_button()

    def _on_scan_done(self, discovered: list) -> None:
        self._restore_scan_controls()
        for entry in discovered:
            self._append_discovered(entry)
        total = self.results_list.count()
        if total == 0:
            self.state_pill.setText(t("Bulunamadı"))
            self.state_pill.set_tone("warning")
            self.status_label.setText(
                t("Desteklenen model bulunamadı. Farklı bir klasör seçip tekrar deneyebilirsiniz.")
            )
        else:
            self.state_pill.setText(t("{n} bulundu", n=total))
            self.state_pill.set_tone("success")
            self.status_label.setText(
                t("{n} eşleşen model bulundu. Bağlamak istediklerinizi seçin.", n=total)
            )
        self._sync_link_button()

    def populate_results(self, discovered: list) -> None:
        self.results_list.clear()
        self._seen_keys.clear()
        self._on_scan_done(discovered)

    def _sync_link_button(self) -> None:
        checked = sum(
            1
            for i in range(self.results_list.count())
            if self.results_list.item(i).checkState() == Qt.CheckState.Checked
        )
        self.btn_link.setEnabled(checked > 0)

    def _on_link_selected(self) -> None:
        from app import model_manager

        linked = 0
        errors: list[str] = []
        for i in range(self.results_list.count()):
            item = self.results_list.item(i)
            if item.checkState() != Qt.CheckState.Checked:
                continue
            entry = item.data(Qt.ItemDataRole.UserRole)
            try:
                model_manager.link_local_model(entry.category, entry.engine_key, entry.path)
                linked += 1
            except Exception as exc:
                errors.append(f"{entry.label}: {exc}")
        self._linked_count = linked
        if errors:
            self.state_pill.setText(t("Hata"))
            self.state_pill.set_tone("danger")
            self.status_label.setText("\n".join(errors[:3]))
            return
        self.accept()
