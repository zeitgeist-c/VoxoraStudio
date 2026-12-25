"""Voxora Studio — Unified Tools Studio panels for all 8 FFmpeg media tools."""
from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, pyqtSignal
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
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app import job_progress, media_tools
from app.widgets import ActionButton, FileDropZone, SectionCard, StatusPill, _repolish
from app.workers import MediaToolWorker
from i18n import language as ui_language, t

__all__ = ["TOOL_ACTION_SPECS", "ToolsStudioHost", "QueueRowWidget"]

# Tool indices match _tool_stack in app/main_window.py:
#   0: Compress (Opus)
#   1: Video -> Audio
#   2: Format Converter
#   3: Trim & Split
#   4: Merge Audio
#   5: Enhance & Normalize
#   6: Speed & Tempo
#   7: Video Dubbing & Subtitles
TOOL_ACTION_SPECS: dict[int, tuple[str, str, bool]] = {
    0: ("Sıkıştırmayı Başlat", "compress", True),
    1: ("Sesi Çıkar", "video", True),
    2: ("Dönüştür", "convert", True),
    3: ("Kırp / Böl", "trim", True),
    4: ("Birleştir", "merge", True),
    5: ("İyileştir", "enhance", True),
    6: ("Hızı Uygula", "speed", True),
    7: ("Videoya Göm", "subtitles", True),
}


def _fmt_size(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024)
    if mb >= 1000:
        return f"{mb / 1024:.2f} GB"
    if mb >= 1:
        return f"{mb:.1f} MB"
    return f"{max(1, num_bytes // 1024)} KB" if num_bytes else "0 KB"


def _norm_path(raw: str | Path) -> str:
    return os.path.normpath(str(Path(raw)))


class QueueRowWidget(QWidget):
    """Compact queue item showing per-file state, size/progress/speed, and remove button."""

    remove_clicked = pyqtSignal(str)

    _GLYPHS = {
        "pending": "○",
        "running": "●",
        "done": "✓",
        "error": "✕",
        "cancelled": "■",
    }

    def __init__(self, path: str, size_bytes: int = 0, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("queueRow")
        self._path = path
        self._size_bytes = size_bytes
        self._state = "pending"
        self._custom_meta = ""
        self._meta_key = ""
        self._meta_snap: dict | None = None
        self._percent: float | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 4, 8, 5)
        root.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)

        self.icon_label = QLabel(self._GLYPHS["pending"], self)
        self.icon_label.setObjectName("queueRowIcon")
        self.icon_label.setProperty("state", "pending")
        self.icon_label.setFixedWidth(14)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.icon_label)

        self.name_label = QLabel(Path(path).name, self)
        self.name_label.setObjectName("queueRowName")
        self.name_label.setMinimumWidth(0)
        self.name_label.setMinimumHeight(18)
        self.name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.name_label.setToolTip(path)
        top.addWidget(self.name_label, stretch=1)

        size_txt = _fmt_size(size_bytes) if size_bytes > 0 else ""
        self.meta_label = QLabel(size_txt, self)
        self.meta_label.setObjectName("queueRowMeta")
        self.meta_label.setProperty("state", "pending")
        self.meta_label.setMinimumHeight(18)
        self.meta_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.meta_label, 0)

        self.btn_remove = QPushButton("×", self)
        self.btn_remove.setObjectName("queueRowRemove")
        self.btn_remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_remove.setToolTip(t("Listeden çıkar"))
        self.btn_remove.clicked.connect(lambda: self.remove_clicked.emit(self._path))
        top.addWidget(self.btn_remove, 0)

        root.addLayout(top)

        self.progress = QProgressBar(self)
        self.progress.setObjectName("queueRowProgress")
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        root.addWidget(self.progress)

    def path(self) -> str:
        return self._path

    def state(self) -> str:
        return self._state

    def set_removable(self, enabled: bool) -> None:
        self.btn_remove.setEnabled(enabled)

    def set_state(
        self,
        state: str,
        *,
        meta: str = "",
        meta_key: str = "",
        meta_snap: dict | None = None,
        percent: float | None = None,
        tooltip: str = "",
    ) -> None:
        normalized = state if state in self._GLYPHS else "pending"
        self._state = normalized
        self._custom_meta = meta
        self._meta_key = meta_key
        self._meta_snap = dict(meta_snap) if meta_snap is not None else None
        self._percent = percent

        self.icon_label.setText(self._GLYPHS[normalized])
        self.icon_label.setProperty("state", normalized)
        _repolish(self.icon_label)

        self.meta_label.setProperty("state", normalized)
        if meta_snap is not None:
            self.meta_label.setText(self._format_progress_meta(meta_snap))
        elif meta_key:
            self.meta_label.setText(t(meta_key))
        elif meta:
            self.meta_label.setText(meta)
        elif normalized == "pending":
            self.meta_label.setText(_fmt_size(self._size_bytes) if self._size_bytes > 0 else "")
        elif normalized == "running":
            self.meta_label.setText(t("İşleniyor…"))
        elif normalized == "done":
            self.meta_label.setText(t("Tamamlandı"))
        elif normalized == "error":
            self.meta_label.setText(t("Hata"))
        elif normalized == "cancelled":
            self.meta_label.setText(t("Durduruldu"))
        _repolish(self.meta_label)

        if tooltip:
            self.setToolTip(tooltip)
        else:
            self.setToolTip(self._path)

        if normalized == "running":
            self.progress.setVisible(True)
            if percent is None:
                self.progress.setRange(0, 0)
            else:
                clamped = max(0.0, min(100.0, float(percent)))
                self.progress.setRange(0, 1000)
                self.progress.setValue(int(round(clamped * 10)))
        else:
            self.progress.setVisible(False)
            self.progress.setRange(0, 1000)
            self.progress.setValue(1000 if normalized == "done" else 0)

    @staticmethod
    def _format_progress_meta(snap: dict) -> str:
        lang = ui_language()
        pct = snap.get("percent")
        speed = snap.get("speed")
        eta = snap.get("eta_seconds")
        parts: list[str] = []
        if pct is not None:
            parts.append(f"%{int(round(pct))}" if lang == "tr" else f"{int(round(pct))}%")
        if speed is not None and speed > 0:
            parts.append(job_progress.format_speed(speed, lang))
        if eta is not None and eta >= 1.0:
            parts.append(t("{eta} kaldı", eta=job_progress.format_duration(eta, lang)))
        return " · ".join(parts) if parts else t("İşleniyor…")

    def retranslate(self) -> None:
        self.btn_remove.setToolTip(t("Listeden çıkar"))
        if self._meta_snap is not None:
            self.set_state(
                self._state,
                meta_snap=self._meta_snap,
                percent=self._percent,
                tooltip=self.toolTip(),
            )
        elif self._meta_key:
            self.set_state(
                self._state,
                meta_key=self._meta_key,
                percent=self._percent,
                tooltip=self.toolTip(),
            )
        elif not self._custom_meta and self._state != "pending":
            self.set_state(self._state, percent=self._percent, tooltip=self.toolTip())


class _BaseToolPanel(QWidget):
    """Unified layout used by all 8 Tools Studio panels (including Compress/Opus)."""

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
        self._retranslate_callbacks: list = []
        self._row_widgets: dict[str, QueueRowWidget] = {}
        self._ok_count = 0
        self._fail_count = 0
        self._busy = False
        self._last_status_mode = "ready"  # ready | running | done | partial | error | cancelled

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(12)

        # Source files card with drag-drop zone + queue list with row states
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
        self.file_list.setObjectName("queueList")
        self.file_list.setMinimumHeight(96)
        self.file_list.setMaximumHeight(220)
        self.file_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.file_list.setFixedHeight(112)
        self.file_list.setAccessibleName(t("Kaynak Dosyalar"))
        self.files_card.content_layout.addWidget(self.file_list)

        list_actions = QHBoxLayout()
        list_actions.setSpacing(8)
        self._list_actions = list_actions
        self.btn_clear = ActionButton(t("Listeyi Temizle"), variant="ghost", size="small", icon_name="delete")
        self._bind(self.btn_clear.setText, "Listeyi Temizle")
        self.btn_clear.clicked.connect(self.clear_files)
        self.count_pill = StatusPill("0", "neutral", self.files_card)
        self.queue_progress_pill = StatusPill("", "info", self.files_card)
        self.queue_progress_pill.setVisible(False)
        list_actions.addWidget(self.btn_clear)
        list_actions.addStretch(1)
        list_actions.addWidget(self.queue_progress_pill)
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

        # Common output folder controls
        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.setPlaceholderText(t("Kaynak dosya ile aynı klasör"))
        self.output_dir_edit.setReadOnly(True)
        self.output_dir_edit.setAccessibleName(t("Çıktı klasörü"))
        self.btn_out_dir = ActionButton(t("Seç"), variant="secondary", size="small", icon_name="folder")
        self._bind(self.btn_out_dir.setText, "Seç")
        self.btn_out_dir.clicked.connect(self._pick_output_dir)
        self.btn_out_clear = ActionButton(t("Sıfırla"), variant="ghost", size="small", icon_name="reset")
        self._bind(self.btn_out_clear.setText, "Sıfırla")
        self.btn_out_clear.clicked.connect(self._reset_output_dir)
        self.output_dir_changed = lambda _val: None

        # Results card
        self.results_card = SectionCard(t("Sonuçlar"), "")
        self._bind_card(self.results_card, "Sonuçlar", "")
        self.status_pill = StatusPill(t("Hazır"), "neutral", self.results_card)
        self.results_card.add_header_widget(self.status_pill)
        self.results_list = QListWidget(self.results_card)
        self.results_list.setMinimumHeight(88)
        self.results_list.setMaximumHeight(190)
        self.results_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.results_list.setFixedHeight(104)
        self.results_list.setAccessibleName(t("Sonuçlar"))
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
        self.btn_clear_results = ActionButton(t("Sonuçları Temizle"), variant="ghost", size="small", icon_name="delete")
        self._bind(self.btn_clear_results.setText, "Sonuçları Temizle")
        self.btn_clear_results.clicked.connect(self.clear_results)
        res_row.addWidget(self.btn_clear_results)
        self.results_card.content_layout.addWidget(res_bar)
        self._root.addWidget(self.results_card)
        self._root.addStretch(1)
        # Allow the stacked tool pane to fit 1080-1280px windows without squeezing
        # the left subnav rail (especially under offscreen fallback fonts).
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def _add_output_dir_row(self, card: SectionCard) -> None:
        lbl = QLabel(t("Çıktı klasörü:"))
        self._bind(lbl.setText, "Çıktı klasörü:")
        lbl.setBuddy(self.output_dir_edit)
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
        card.set_text(t(title_key), t(subtitle_key) if subtitle_key else "")

        def _upd(_unused=""):
            card.set_text(t(title_key), t(subtitle_key) if subtitle_key else "")

        self._bindings.append((_upd, title_key, {}))

    def _on_retranslate(self, fn) -> None:
        self._retranslate_callbacks.append(fn)

    def retranslate(self) -> None:
        self.drop_zone.set_text(t(self._drop_title), t(self._drop_subtitle), t("Dosya Seç"))
        self.output_dir_edit.setPlaceholderText(t("Kaynak dosya ile aynı klasör"))
        self.file_list.setAccessibleName(t("Kaynak Dosyalar"))
        self.results_list.setAccessibleName(t("Sonuçlar"))
        for setter, key, kwargs in self._bindings:
            try:
                setter(t(key, **kwargs))
            except RuntimeError:
                continue
        for fn in self._retranslate_callbacks:
            try:
                fn()
            except RuntimeError:
                continue
        for row in self._row_widgets.values():
            row.retranslate()
        self._apply_status_badge(self._last_status_mode)

    def _pick_output_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, t("Çıktı klasörü seç"), self.output_dir_edit.text().strip())
        if folder:
            self.output_dir_edit.setText(folder)
            self.output_dir_changed(folder)

    def _reset_output_dir(self) -> None:
        self.output_dir_edit.setText("")
        self.output_dir_changed("")

    def output_dir(self) -> str | None:
        val = self.output_dir_edit.text().strip()
        return val or None

    def _browse_files(self) -> None:
        ext_filter = " ".join(f"*{e}" for e in self._extensions)
        filt = f"{t('Desteklenen dosyalar')} ({ext_filter});;{t('Tüm dosyalar (*.*)')}"
        if self._multi_file:
            paths, _ = QFileDialog.getOpenFileNames(self, t("Dosya Seç"), "", filt)
        else:
            path, _ = QFileDialog.getOpenFileName(self, t("Dosya Seç"), "", filt)
            paths = [path] if path else []
        if paths:
            self._add_files(paths)

    def _add_files(self, paths: list[str]) -> None:
        if not self._multi_file:
            self.file_list.clear()
            self._row_widgets.clear()
        existing = set(self.file_paths())
        for raw in paths:
            p = _norm_path(raw)
            if p in existing:
                continue
            try:
                size_bytes = os.path.getsize(p) if os.path.isfile(p) else 0
            except OSError:
                size_bytes = 0
            item = QListWidgetItem(self.file_list)
            item.setData(Qt.ItemDataRole.UserRole, p)
            item.setToolTip(p)
            row = QueueRowWidget(p, size_bytes, self.file_list)
            row.remove_clicked.connect(self.remove_file)
            row.set_removable(not self._busy)
            item.setSizeHint(QSize(0, max(32, row.sizeHint().height())))
            self.file_list.addItem(item)
            self.file_list.setItemWidget(item, row)
            self._row_widgets[p] = row
            existing.add(p)
        self.count_pill.setText(str(self.file_list.count()))

    def remove_file(self, path: str) -> None:
        if self._busy:
            return
        norm = _norm_path(path)
        for i in range(self.file_list.count()):
            item = self.file_list.item(i)
            if item is not None and _norm_path(str(item.data(Qt.ItemDataRole.UserRole))) == norm:
                self.file_list.takeItem(i)
                break
        self._row_widgets.pop(norm, None)
        self.count_pill.setText(str(self.file_list.count()))

    def _refresh_row_size_hint(self, path: str) -> None:
        norm = _norm_path(path)
        row = self._row_widgets.get(norm)
        if row is None:
            return
        for i in range(self.file_list.count()):
            item = self.file_list.item(i)
            if item is not None and _norm_path(str(item.data(Qt.ItemDataRole.UserRole))) == norm:
                target_h = 46 if row.state() == "running" else 34
                item.setSizeHint(QSize(0, max(target_h, row.sizeHint().height())))
                break

    def _scroll_to_path(self, path: str) -> None:
        norm = _norm_path(path)
        for i in range(self.file_list.count()):
            item = self.file_list.item(i)
            if item is not None and _norm_path(str(item.data(Qt.ItemDataRole.UserRole))) == norm:
                self.file_list.scrollToItem(item)
                break

    def reset_queue_states(self) -> None:
        for row in self._row_widgets.values():
            row.set_state("pending")
            self._refresh_row_size_hint(row.path())
        self.queue_progress_pill.setVisible(False)

    def mark_item_started(self, path: str, idx: int, total: int) -> None:
        if total > 0:
            self.queue_progress_pill.setText(f"{idx}/{total}")
            self.queue_progress_pill.setVisible(True)
        norm = _norm_path(path)
        row = self._row_widgets.get(norm)
        if row is not None:
            row.set_state("running", meta_key="Başlatılıyor…", percent=None)
            self._refresh_row_size_hint(norm)
            self._scroll_to_path(norm)

    def mark_item_progress(self, path: str, snap: dict) -> None:
        norm = _norm_path(path)
        row = self._row_widgets.get(norm)
        if row is None:
            return
        pct = snap.get("percent")
        row.set_state("running", meta_snap=snap, percent=pct)
        self._refresh_row_size_hint(norm)

    def mark_item_finished(
        self,
        paths: list[Path],
        ok: bool,
        *,
        meta: str = "",
        error: str = "",
        cancelled: bool = False,
    ) -> None:
        state = "cancelled" if cancelled else ("done" if ok else "error")
        for p in paths:
            norm = _norm_path(p)
            row = self._row_widgets.get(norm)
            if row is not None:
                row.set_state(state, meta=meta if ok else "", tooltip=error if not ok else str(p))
                self._refresh_row_size_hint(norm)

    def mark_remaining_cancelled(self) -> None:
        for row in self._row_widgets.values():
            if row.state() in {"pending", "running"}:
                row.set_state("cancelled")
                self._refresh_row_size_hint(row.path())

    def file_paths(self) -> list[str]:
        return [
            _norm_path(str(self.file_list.item(i).data(Qt.ItemDataRole.UserRole)))
            for i in range(self.file_list.count())
        ]

    def clear_files(self) -> None:
        if self._busy:
            return
        self.file_list.clear()
        self._row_widgets.clear()
        self.count_pill.setText("0")
        self.queue_progress_pill.setVisible(False)

    def clear_results(self) -> None:
        self.results_list.clear()
        self._last_output = None
        self._ok_count = 0
        self._fail_count = 0
        if not self._busy:
            self._apply_status_badge("ready")
        self._sync_result_buttons()

    def _apply_status_badge(self, mode: str) -> None:
        self._last_status_mode = mode
        if mode == "running":
            self.status_pill.setText(t("İşleniyor…"))
            self.status_pill.set_tone("info")
        elif mode == "done":
            self.status_pill.setText(t("Tamamlandı ({ok})", ok=self._ok_count) if self._ok_count else t("Tamamlandı"))
            self.status_pill.set_tone("success")
        elif mode == "partial":
            self.status_pill.setText(t("Kısmi ({ok}/{tot})", ok=self._ok_count, tot=self._ok_count + self._fail_count))
            self.status_pill.set_tone("warning")
        elif mode == "error":
            self.status_pill.setText(t("Hata ({fail})", fail=self._fail_count) if self._fail_count else t("Hata"))
            self.status_pill.set_tone("danger")
        elif mode == "cancelled":
            self.status_pill.setText(t("Durduruldu"))
            self.status_pill.set_tone("warning")
        else:
            self.status_pill.setText(t("Hazır"))
            self.status_pill.set_tone("neutral")

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.btn_clear.setEnabled(not self._busy)
        self.drop_zone.setEnabled(not self._busy)
        for row in self._row_widgets.values():
            row.set_removable(not self._busy)
        if self._busy:
            self._ok_count = 0
            self._fail_count = 0
            self.results_list.clear()
            self._last_output = None
            self.reset_queue_states()
            self._apply_status_badge("running")
            self._sync_result_buttons()

    def finish_run(self, *, cancelled: bool = False, failed: bool = False) -> None:
        self.set_busy(False)
        if cancelled:
            self.mark_remaining_cancelled()
            self._apply_status_badge("cancelled")
        elif failed and self._ok_count == 0:
            self._apply_status_badge("error")
        elif self._fail_count > 0 and self._ok_count > 0:
            self._apply_status_badge("partial")
        elif self._fail_count > 0:
            self._apply_status_badge("error")
        elif self._ok_count > 0:
            self._apply_status_badge("done")
        else:
            self._apply_status_badge("ready")
        self.queue_progress_pill.setVisible(False)

    def add_result(self, result: media_tools.MediaToolResult) -> None:
        lang = ui_language()
        dur_txt = job_progress.format_duration(result.duration_seconds, lang) if result.duration_seconds > 0 else ""
        if result.ok and result.output_path is not None:
            self._ok_count += 1
            size_txt = _fmt_size(result.output_size)
            detail_parts = [p for p in (size_txt, result.summary, dur_txt) if p]
            count_note = f" ({len(result.output_paths)} {t('parça')})" if len(result.output_paths) > 1 else ""
            text = f"✓ {result.output_path.name}{count_note}  —  {' · '.join(detail_parts)}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, str(result.output_path))
            item.setToolTip(str(result.output_path))
            self._last_output = result.output_path
            self.mark_item_finished(result.input_paths, True, meta=size_txt)
        else:
            self._fail_count += 1
            name = result.input_paths[0].name if result.input_paths else ""
            err_msg = result.error or t("Hata")
            item = QListWidgetItem(f"✕ {name}: {err_msg}")
            item.setToolTip(err_msg)
            self.mark_item_finished(result.input_paths, False, error=err_msg, cancelled=result.cancelled)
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

    def validate_before_start(self) -> tuple[bool, str, str]:
        if not self.file_paths():
            return False, t("Eksik dosya"), t("Önce gerekli kaynak dosyaları ekleyin.")
        return True, "", ""

    def build_jobs(self) -> list[tuple[str, object]]:
        raise NotImplementedError


def _make_format_combo(formats: tuple[str, ...]) -> QComboBox:
    combo = QComboBox()
    for f in formats:
        combo.addItem(f.upper(), f)
    return combo


def _make_sr_combo() -> QComboBox:
    combo = QComboBox()
    combo.addItem(f"16 kHz ({t('STT')})", 16000)
    combo.addItem("44.1 kHz", 44100)
    combo.addItem("48 kHz", 48000)
    combo.setCurrentIndex(2)
    return combo


def _make_channels_combo() -> QComboBox:
    combo = QComboBox()
    combo.addItem(t("Mono (1)"), 1)
    combo.addItem(t("Stereo (2)"), 2)
    combo.setCurrentIndex(1)
    return combo


def _populate_sr_for_format(combo: QComboBox, fmt: str, *, keep_current: bool = True) -> None:
    spec = media_tools.format_spec(fmt)
    prev = combo.currentData() if keep_current else None
    combo.blockSignals(True)
    combo.clear()
    for sr in spec["sample_rates"]:
        label = media_tools.format_sample_rate_label(sr)
        if sr == 16000:
            label = f"{label} ({t('STT')})"
        combo.addItem(label, sr)
    target = prev if prev in spec["sample_rates"] else spec["default_sr"]
    idx = combo.findData(target)
    combo.setCurrentIndex(idx if idx >= 0 else combo.count() - 1)
    combo.blockSignals(False)


def _populate_bitrate_for_format(combo: QComboBox, fmt: str, *, keep_current: bool = True) -> None:
    spec = media_tools.format_spec(fmt)
    prev = combo.currentData() if keep_current else None
    combo.blockSignals(True)
    combo.clear()
    if spec["lossless"]:
        combo.addItem(t("Kayıpsız (bitrate kullanılmaz)"), "")
        combo.setEnabled(False)
    else:
        for b in spec["bitrates"]:
            combo.addItem(b, b)
        target = prev if prev in spec["bitrates"] else spec["default_bitrate"]
        idx = combo.findData(target)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.setEnabled(True)
    combo.blockSignals(False)


def _sync_format_controls(
    fmt_combo: QComboBox,
    sr_combo: QComboBox,
    ch_combo: QComboBox,
    br_combo: QComboBox,
    *,
    apply_default_channels: bool = False,
) -> None:
    fmt = fmt_combo.currentData() or "mp3"
    spec = media_tools.format_spec(fmt)
    _populate_sr_for_format(sr_combo, fmt, keep_current=not apply_default_channels)
    _populate_bitrate_for_format(br_combo, fmt, keep_current=not apply_default_channels)
    if apply_default_channels:
        idx = ch_combo.findData(spec["default_channels"])
        if idx >= 0:
            ch_combo.setCurrentIndex(idx)


class ToolsStudioHost(QWidget):
    """Owns all 8 FFmpeg media tool panels and runs jobs via MediaToolWorker."""

    play_file_requested = pyqtSignal(str)
    open_folder_requested = pyqtSignal(str)
    send_to_stt_requested = pyqtSignal(str)
    status_message = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)
    progress_updated = pyqtSignal(object)  # job_progress.JobProgress

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._worker: MediaToolWorker | None = None
        self._active_panel: _BaseToolPanel | None = None
        self._active_index: int | None = None
        self._active_path_by_index: dict[int, str] = {}
        self._active_total: int = 0
        self._last_status_spec: tuple[str, dict] | None = None
        self._job_id = "tools_studio"
        self.panels: dict[int, _BaseToolPanel] = {}
        self._build_panels()
        self.retranslate()

    def _emit_status(self, key: str, **kwargs) -> None:
        self._last_status_spec = (key, dict(kwargs))
        self.status_message.emit(t(key, **kwargs))

    def _emit_raw_status(self, text: str) -> None:
        self._last_status_spec = None
        self.status_message.emit(text)

    def _format_last_status(self) -> str | None:
        if self._last_status_spec is None:
            return None
        key, kwargs = self._last_status_spec
        if key == "__all_finished__":
            ok_n = int(kwargs.get("ok", 0))
            fail_n = int(kwargs.get("fail", 0))
            if ok_n + fail_n <= 0:
                return t("Araç işlemi tamamlandı.")
            summary = t("✓ {ok} başarılı", ok=ok_n)
            if fail_n > 0:
                summary += t(", ✗ {fail} başarısız", fail=fail_n)
            return t("Araç işlemi tamamlandı: {msg}", msg=summary)
        return t(key, **kwargs)

    def _build_panels(self) -> None:
        # Tool 0: Compress (Opus) — unified panel design
        p0 = _BaseToolPanel(
            self, "compress",
            extensions=media_tools.AUDIO_EXTENSIONS,
            drop_icon="compress",
            drop_title="Ses dosyalarını buraya sürükleyin veya seçin",
            drop_subtitle="WAV, MP3, FLAC, OGG, OPUS, M4A, AAC, WMA · Toplu Opus sıkıştırma",
            multi_file=True,
        )
        p0._bind_card(p0.left_card, "Sıkıştırma Ayarları", "Konuşma için dengeli Opus kalitesini ve kanal ayarını seçin.")
        p0._bind_card(p0.right_card, "Çıktı Klasörü", "Sıkıştırılan dosyaların kaydedileceği konum.")
        p0.bitrate_combo = QComboBox()
        br_lbl0 = QLabel(t("Bitrate:"))
        p0._bind(br_lbl0.setText, "Bitrate:")
        br_lbl0.setBuddy(p0.bitrate_combo)
        p0.left_card.content_layout.addWidget(br_lbl0)
        p0.left_card.content_layout.addWidget(p0.bitrate_combo)

        p0.ch_combo = _make_channels_combo()
        p0.ch_combo.setCurrentIndex(0)  # Speech compression defaults to Mono
        ch_lbl0 = QLabel(t("Kanal:"))
        p0._bind(ch_lbl0.setText, "Kanal:")
        ch_lbl0.setBuddy(p0.ch_combo)
        p0.left_card.content_layout.addWidget(ch_lbl0)
        p0.left_card.content_layout.addWidget(p0.ch_combo)

        def _refill_p0_combos() -> None:
            cur_br = p0.bitrate_combo.currentData()
            p0.bitrate_combo.blockSignals(True)
            p0.bitrate_combo.clear()
            for label, val in (
                (t("Düşük (32 kbps)"), "32k"),
                (t("Normal (48 kbps)"), "48k"),
                (t("Yüksek (64 kbps)"), "64k"),
                (t("Çok yüksek (96 kbps)"), "96k"),
            ):
                p0.bitrate_combo.addItem(label, val)
            idx = p0.bitrate_combo.findData(cur_br)
            p0.bitrate_combo.setCurrentIndex(idx if idx >= 0 else 1)
            p0.bitrate_combo.blockSignals(False)

            cur_ch = p0.ch_combo.currentData()
            p0.ch_combo.blockSignals(True)
            p0.ch_combo.clear()
            p0.ch_combo.addItem(t("Mono (1)"), 1)
            p0.ch_combo.addItem(t("Stereo (2)"), 2)
            idx_c = p0.ch_combo.findData(cur_ch)
            p0.ch_combo.setCurrentIndex(idx_c if idx_c >= 0 else 0)
            p0.ch_combo.blockSignals(False)

        _refill_p0_combos()
        p0._on_retranslate(_refill_p0_combos)
        p0._add_output_dir_row(p0.right_card)

        def _p0_jobs():
            import audio_compressor

            br = p0.bitrate_combo.currentData() or "48k"
            ch = int(p0.ch_combo.currentData() or 1)
            odir = p0.output_dir()
            jobs = []
            for path in p0.file_paths():
                def _run(cb=None, stop=None, p=path, b=br, c=ch, o=odir):
                    res = audio_compressor.compress_to_opus(
                        p, bitrate=b, channels=c, output_dir=o,
                        progress_callback=cb, should_stop=stop,
                    )
                    if res.ok and res.output_path is not None:
                        pct = (1.0 - res.ratio) * 100.0 if res.ratio else 0.0
                        return media_tools.MediaToolResult(
                            ok=True,
                            tool="compress",
                            input_paths=[res.input_path],
                            output_path=res.output_path,
                            output_paths=[res.output_path],
                            original_size=res.original_size,
                            output_size=res.compressed_size or 0,
                            duration_seconds=res.duration_seconds or 0.0,
                            summary=f"OPUS {b} · -{pct:.0f}%",
                        )
                    return media_tools.MediaToolResult(
                        ok=False,
                        tool="compress",
                        input_paths=[res.input_path],
                        original_size=res.original_size,
                        duration_seconds=res.duration_seconds or 0.0,
                        error=res.error or t("Sıkıştırma başarısız."),
                        cancelled=res.cancelled,
                    )

                jobs.append((Path(path).name, _run))
            return jobs

        p0.build_jobs = _p0_jobs
        self.panels[0] = p0

        # Tool 1: Video -> Audio
        p1 = _BaseToolPanel(
            self, "extract_audio",
            extensions=media_tools.VIDEO_EXTENSIONS,
            drop_icon="video",
            drop_title="Video dosyalarını buraya sürükleyin veya seçin",
            drop_subtitle="MP4, MKV, MOV, WEBM, AVI, M4V, TS · Toplu ses çıkarma desteklenir",
            multi_file=True,
            show_stt_action=True,
        )
        p1._bind_card(p1.left_card, "Ses Ayarları", "Çıkarılacak sesin biçimini ve kalitesini seçin.")
        p1._bind_card(p1.right_card, "Bitrate & Çıktı", "Kayıt konumu, bitrate ve STT aktarımı.")
        p1.fmt_combo = _make_format_combo(("mp3", "wav", "opus", "flac", "m4a"))
        p1.sr_combo = _make_sr_combo()
        p1.ch_combo = _make_channels_combo()
        p1.br_combo = QComboBox()

        lbl_fmt1 = QLabel(t("Biçim:"))
        p1._bind(lbl_fmt1.setText, "Biçim:")
        lbl_fmt1.setBuddy(p1.fmt_combo)
        p1.left_card.content_layout.addWidget(lbl_fmt1)
        p1.left_card.content_layout.addWidget(p1.fmt_combo)

        row1_lbl = QHBoxLayout()
        lbl_sr1 = QLabel(t("Örnekleme hızı:"))
        p1._bind(lbl_sr1.setText, "Örnekleme hızı:")
        lbl_sr1.setBuddy(p1.sr_combo)
        lbl_ch1 = QLabel(t("Kanal:"))
        p1._bind(lbl_ch1.setText, "Kanal:")
        lbl_ch1.setBuddy(p1.ch_combo)
        row1_lbl.addWidget(lbl_sr1, stretch=1)
        row1_lbl.addWidget(lbl_ch1, stretch=1)
        p1.left_card.content_layout.addLayout(row1_lbl)

        row1 = QHBoxLayout()
        row1.addWidget(p1.sr_combo, stretch=1)
        row1.addWidget(p1.ch_combo, stretch=1)
        p1.left_card.content_layout.addLayout(row1)

        lbl_br1 = QLabel(t("Bitrate:"))
        p1._bind(lbl_br1.setText, "Bitrate:")
        lbl_br1.setBuddy(p1.br_combo)
        p1.right_card.content_layout.addWidget(lbl_br1)
        p1.right_card.content_layout.addWidget(p1.br_combo)
        p1._add_output_dir_row(p1.right_card)
        p1.auto_stt_cb = QCheckBox(t("Bitince ilk sesi STT'ye aktar"))
        p1._bind(p1.auto_stt_cb.setText, "Bitince ilk sesi STT'ye aktar")
        p1.right_card.content_layout.addWidget(p1.auto_stt_cb)

        def _sync_p1(apply_defaults: bool = False) -> None:
            _sync_format_controls(
                p1.fmt_combo, p1.sr_combo, p1.ch_combo, p1.br_combo,
                apply_default_channels=apply_defaults,
            )

        _sync_p1(apply_defaults=True)
        p1.fmt_combo.currentIndexChanged.connect(lambda _i: _sync_p1(apply_defaults=True))

        def _retranslate_p1() -> None:
            cur_ch = p1.ch_combo.currentData()
            p1.ch_combo.blockSignals(True)
            p1.ch_combo.clear()
            p1.ch_combo.addItem(t("Mono (1)"), 1)
            p1.ch_combo.addItem(t("Stereo (2)"), 2)
            idx_c = p1.ch_combo.findData(cur_ch)
            p1.ch_combo.setCurrentIndex(idx_c if idx_c >= 0 else 1)
            p1.ch_combo.blockSignals(False)
            _sync_p1(apply_defaults=False)

        p1._on_retranslate(_retranslate_p1)

        def _p1_jobs():
            fmt = p1.fmt_combo.currentData()
            sr = int(p1.sr_combo.currentData())
            ch = int(p1.ch_combo.currentData())
            br = p1.br_combo.currentData() or None
            odir = p1.output_dir()
            return [
                (
                    Path(path).name,
                    lambda cb=None, stop=None, p=path, f=fmt, s=sr, c=ch, b=br, o=odir: media_tools.extract_audio_from_video(
                        p, output_format=f, sample_rate=s, channels=c, bitrate=b, output_dir=o,
                        progress_callback=cb, should_stop=stop,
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

        lbl_fmt2 = QLabel(t("Biçim:"))
        p2._bind(lbl_fmt2.setText, "Biçim:")
        lbl_fmt2.setBuddy(p2.fmt_combo)
        p2.left_card.content_layout.addWidget(lbl_fmt2)
        p2.left_card.content_layout.addWidget(p2.fmt_combo)

        row2_lbl = QHBoxLayout()
        lbl_sr2 = QLabel(t("Örnekleme hızı:"))
        p2._bind(lbl_sr2.setText, "Örnekleme hızı:")
        lbl_sr2.setBuddy(p2.sr_combo)
        lbl_ch2 = QLabel(t("Kanal:"))
        p2._bind(lbl_ch2.setText, "Kanal:")
        lbl_ch2.setBuddy(p2.ch_combo)
        row2_lbl.addWidget(lbl_sr2, stretch=1)
        row2_lbl.addWidget(lbl_ch2, stretch=1)
        p2.left_card.content_layout.addLayout(row2_lbl)

        row2 = QHBoxLayout()
        row2.addWidget(p2.sr_combo, stretch=1)
        row2.addWidget(p2.ch_combo, stretch=1)
        p2.left_card.content_layout.addLayout(row2)

        br_lbl2 = QLabel(t("Bitrate:"))
        p2._bind(br_lbl2.setText, "Bitrate:")
        br_lbl2.setBuddy(p2.br_combo)
        p2.right_card.content_layout.addWidget(br_lbl2)
        p2.right_card.content_layout.addWidget(p2.br_combo)
        p2._add_output_dir_row(p2.right_card)

        def _sync_p2(apply_defaults: bool = False) -> None:
            _sync_format_controls(
                p2.fmt_combo, p2.sr_combo, p2.ch_combo, p2.br_combo,
                apply_default_channels=apply_defaults,
            )

        _sync_p2(apply_defaults=True)
        p2.fmt_combo.currentIndexChanged.connect(lambda _i: _sync_p2(apply_defaults=True))

        def _retranslate_p2() -> None:
            cur_ch = p2.ch_combo.currentData()
            p2.ch_combo.blockSignals(True)
            p2.ch_combo.clear()
            p2.ch_combo.addItem(t("Mono (1)"), 1)
            p2.ch_combo.addItem(t("Stereo (2)"), 2)
            idx_c = p2.ch_combo.findData(cur_ch)
            p2.ch_combo.setCurrentIndex(idx_c if idx_c >= 0 else 1)
            p2.ch_combo.blockSignals(False)
            _sync_p2(apply_defaults=False)

        p2._on_retranslate(_retranslate_p2)

        def _p2_jobs():
            fmt = p2.fmt_combo.currentData()
            sr = int(p2.sr_combo.currentData())
            ch = int(p2.ch_combo.currentData())
            br = p2.br_combo.currentData() or None
            odir = p2.output_dir()
            return [
                (
                    Path(path).name,
                    lambda cb=None, stop=None, p=path, f=fmt, s=sr, c=ch, b=br, o=odir: media_tools.convert_audio_format(
                        p, output_format=f, sample_rate=s, channels=c, bitrate=b, output_dir=o,
                        progress_callback=cb, should_stop=stop,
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
        lbl_mode3 = QLabel(t("İşlem:"))
        p3._bind(lbl_mode3.setText, "İşlem:")
        lbl_mode3.setBuddy(p3.mode_combo)
        p3.left_card.content_layout.addWidget(lbl_mode3)
        p3.left_card.content_layout.addWidget(p3.mode_combo)

        p3.range_widget = QWidget()
        range_col = QVBoxLayout(p3.range_widget)
        range_col.setContentsMargins(0, 0, 0, 0)
        range_col.setSpacing(4)
        range_lbl_row = QHBoxLayout()
        lbl_start = QLabel(t("Başlangıç:"))
        p3._bind(lbl_start.setText, "Başlangıç:")
        lbl_end = QLabel(t("Bitiş:"))
        p3._bind(lbl_end.setText, "Bitiş:")
        range_lbl_row.addWidget(lbl_start, stretch=1)
        range_lbl_row.addWidget(lbl_end, stretch=1)
        range_col.addLayout(range_lbl_row)
        range_row = QHBoxLayout()
        p3.start_spin = QDoubleSpinBox()
        p3.start_spin.setRange(0.0, 86400.0)
        p3.start_spin.setSuffix(t(" sn"))
        lbl_start.setBuddy(p3.start_spin)
        p3.end_spin = QDoubleSpinBox()
        p3.end_spin.setRange(0.0, 86400.0)
        p3.end_spin.setValue(15.0)
        p3.end_spin.setSuffix(t(" sn"))
        lbl_end.setBuddy(p3.end_spin)
        range_row.addWidget(p3.start_spin, stretch=1)
        range_row.addWidget(p3.end_spin, stretch=1)
        range_col.addLayout(range_row)
        p3.btn_clone_preset = ActionButton(t("15 sn Klonlama Kesiti"), variant="ghost", size="small", icon_name="microphone")
        p3._bind(p3.btn_clone_preset.setText, "15 sn Klonlama Kesiti")
        p3.btn_clone_preset.clicked.connect(lambda: (p3.mode_combo.setCurrentIndex(0), p3.start_spin.setValue(0.0), p3.end_spin.setValue(15.0)))
        range_col.addWidget(p3.btn_clone_preset, alignment=Qt.AlignmentFlag.AlignLeft)
        p3.left_card.content_layout.addWidget(p3.range_widget)

        p3.seg_widget = QWidget()
        seg_col = QVBoxLayout(p3.seg_widget)
        seg_col.setContentsMargins(0, 0, 0, 0)
        seg_col.setSpacing(4)
        lbl_seg = QLabel(t("Parça süresi:"))
        p3._bind(lbl_seg.setText, "Parça süresi:")
        p3.seg_spin = QDoubleSpinBox()
        p3.seg_spin.setRange(5.0, 3600.0)
        p3.seg_spin.setValue(300.0)
        p3.seg_spin.setSuffix(t(" sn"))
        lbl_seg.setBuddy(p3.seg_spin)
        seg_col.addWidget(lbl_seg)
        seg_col.addWidget(p3.seg_spin)
        p3.seg_widget.setVisible(False)
        p3.left_card.content_layout.addWidget(p3.seg_widget)

        p3.mode_combo.currentIndexChanged.connect(
            lambda idx: (
                p3.range_widget.setVisible(idx == 0),
                p3.seg_widget.setVisible(idx == 1),
            )
        )
        p3.fmt_combo = _make_format_combo(("wav", "mp3", "opus", "flac"))
        lbl_fmt3 = QLabel(t("Biçim:"))
        p3._bind(lbl_fmt3.setText, "Biçim:")
        lbl_fmt3.setBuddy(p3.fmt_combo)
        p3.right_card.content_layout.addWidget(lbl_fmt3)
        p3.right_card.content_layout.addWidget(p3.fmt_combo)
        p3._add_output_dir_row(p3.right_card)

        def _retranslate_p3() -> None:
            p3.mode_combo.setItemText(0, t("Aralık Kırp"))
            p3.mode_combo.setItemText(1, t("Parçalara Böl"))
            p3.start_spin.setSuffix(t(" sn"))
            p3.end_spin.setSuffix(t(" sn"))
            p3.seg_spin.setSuffix(t(" sn"))

        p3._on_retranslate(_retranslate_p3)

        def _p3_validate() -> tuple[bool, str, str]:
            if not p3.file_paths():
                return False, t("Eksik dosya"), t("Önce kırpılacak veya bölünecek ses dosyasını ekleyin.")
            if p3.mode_combo.currentData() == "trim" and p3.end_spin.value() <= p3.start_spin.value():
                return False, t("Geçersiz aralık"), t("Bitiş süresi başlangıç süresinden büyük olmalıdır.")
            return True, "", ""

        def _p3_jobs():
            paths = p3.file_paths()
            if not paths:
                return []
            src = paths[0]
            fmt = p3.fmt_combo.currentData()
            odir = p3.output_dir()
            if p3.mode_combo.currentData() == "split":
                seg = p3.seg_spin.value()
                return [(
                    Path(src).name,
                    lambda cb=None, stop=None, s_src=src, sg=seg, f=fmt, o=odir: media_tools.split_audio_segments(
                        s_src, segment_seconds=sg, output_format=f, output_dir=o,
                        progress_callback=cb, should_stop=stop,
                    ),
                )]
            s, e = p3.start_spin.value(), p3.end_spin.value()
            return [(
                Path(src).name,
                lambda cb=None, stop=None, s_src=src, st=s, en=e, f=fmt, o=odir: media_tools.trim_audio(
                    s_src, start_sec=st, end_sec=en, output_format=f, output_dir=o,
                    progress_callback=cb, should_stop=stop,
                ),
            )]

        p3.validate_before_start = _p3_validate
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
        p4._bind_card(p4.right_card, "Biçim & Çıktı", "Çıktı formatı ve kayıt klasörü.")
        p4.gap_spin = QDoubleSpinBox()
        p4.gap_spin.setRange(0.0, 5.0)
        p4.gap_spin.setSingleStep(0.1)
        p4.gap_spin.setValue(0.3)
        p4.gap_spin.setSuffix(t(" sn"))
        lbl_gap = QLabel(t("Ara sessizlik:"))
        p4._bind(lbl_gap.setText, "Ara sessizlik:")
        lbl_gap.setBuddy(p4.gap_spin)
        p4.left_card.content_layout.addWidget(lbl_gap)
        p4.left_card.content_layout.addWidget(p4.gap_spin)
        p4.fmt_combo = _make_format_combo(("wav", "mp3", "opus", "flac"))
        lbl_fmt4 = QLabel(t("Biçim:"))
        p4._bind(lbl_fmt4.setText, "Biçim:")
        lbl_fmt4.setBuddy(p4.fmt_combo)
        p4.right_card.content_layout.addWidget(lbl_fmt4)
        p4.right_card.content_layout.addWidget(p4.fmt_combo)
        p4._add_output_dir_row(p4.right_card)
        p4._on_retranslate(lambda: p4.gap_spin.setSuffix(t(" sn")))

        def _p4_validate() -> tuple[bool, str, str]:
            if len(p4.file_paths()) < 2:
                return False, t("Eksik dosya"), t("Birleştirmek için en az 2 ses dosyası ekleyin.")
            return True, "", ""

        def _p4_jobs():
            paths = p4.file_paths()
            if len(paths) < 2:
                return []
            gap = p4.gap_spin.value()
            fmt = p4.fmt_combo.currentData()
            odir = p4.output_dir()
            return [(
                t("Birleştiriliyor"),
                lambda cb=None, stop=None, ps=paths, g=gap, f=fmt, o=odir: media_tools.merge_audio_files(
                    ps, gap_seconds=g, output_format=f, output_dir=o,
                    progress_callback=cb, should_stop=stop,
                ),
            )]

        p4.validate_before_start = _p4_validate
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
        lbl_fmt5 = QLabel(t("Biçim:"))
        p5._bind(lbl_fmt5.setText, "Biçim:")
        lbl_fmt5.setBuddy(p5.fmt_combo)
        p5.right_card.content_layout.addWidget(lbl_fmt5)
        p5.right_card.content_layout.addWidget(p5.fmt_combo)
        p5._add_output_dir_row(p5.right_card)

        def _p5_validate() -> tuple[bool, str, str]:
            if not p5.file_paths():
                return False, t("Eksik dosya"), t("Önce iyileştirilecek ses dosyalarını ekleyin.")
            if not (p5.norm_cb.isChecked() or p5.denoise_cb.isChecked() or p5.silence_cb.isChecked()):
                return False, t("Filtre seçilmedi"), t("En az bir iyileştirme seçeneği etkin olmalıdır.")
            return True, "", ""

        def _p5_jobs():
            n, d, s = p5.norm_cb.isChecked(), p5.denoise_cb.isChecked(), p5.silence_cb.isChecked()
            fmt = p5.fmt_combo.currentData()
            odir = p5.output_dir()
            return [
                (
                    Path(path).name,
                    lambda cb=None, stop=None, p=path, nv=n, dv=d, sv=s, f=fmt, o=odir: media_tools.enhance_audio(
                        p, normalize=nv, denoise=dv, trim_silence=sv, output_format=f, output_dir=o,
                        progress_callback=cb, should_stop=stop,
                    ),
                )
                for path in p5.file_paths()
            ]

        p5.validate_before_start = _p5_validate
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
        lbl_spd = QLabel(t("Hız çarpanı:"))
        p6._bind(lbl_spd.setText, "Hız çarpanı:")
        lbl_spd.setBuddy(p6.speed_spin)
        p6.left_card.content_layout.addWidget(lbl_spd)
        p6.left_card.content_layout.addWidget(p6.speed_spin)
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        p6.preset_buttons: list[tuple[float, QPushButton]] = []
        for val in (0.75, 1.0, 1.25, 1.5, 2.0):
            pb = QPushButton(f"{val:g}×")
            pb.setProperty("modeTab", True)
            pb.setCheckable(True)
            pb.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            pb.clicked.connect(lambda _c=False, v=val: p6.speed_spin.setValue(v))
            preset_row.addWidget(pb)
            p6.preset_buttons.append((val, pb))
        preset_row.addStretch(1)
        p6.left_card.content_layout.addLayout(preset_row)

        def _sync_speed_presets(val: float) -> None:
            for pv, btn in p6.preset_buttons:
                btn.setChecked(abs(pv - val) < 1e-3)

        p6.speed_spin.valueChanged.connect(_sync_speed_presets)
        _sync_speed_presets(p6.speed_spin.value())

        p6.fmt_combo = _make_format_combo(("mp3", "wav", "opus", "flac"))
        lbl_fmt6 = QLabel(t("Biçim:"))
        p6._bind(lbl_fmt6.setText, "Biçim:")
        lbl_fmt6.setBuddy(p6.fmt_combo)
        p6.right_card.content_layout.addWidget(lbl_fmt6)
        p6.right_card.content_layout.addWidget(p6.fmt_combo)
        p6._add_output_dir_row(p6.right_card)

        def _p6_jobs():
            spd = p6.speed_spin.value()
            fmt = p6.fmt_combo.currentData()
            odir = p6.output_dir()
            return [
                (
                    Path(path).name,
                    lambda cb=None, stop=None, p=path, sp=spd, f=fmt, o=odir: media_tools.change_audio_tempo(
                        p, speed=sp, output_format=f, output_dir=o,
                        progress_callback=cb, should_stop=stop,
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
        btn_a_clr = ActionButton("", variant="icon", size="small", icon_name="close")
        btn_a_clr.setToolTip(t("Temizle"))
        btn_a_clr.clicked.connect(lambda: p7.audio_edit.setText(""))
        arow = QHBoxLayout()
        arow.setSpacing(6)
        arow.addWidget(p7.audio_edit, stretch=1)
        arow.addWidget(btn_a)
        arow.addWidget(btn_a_clr)
        p7.left_card.content_layout.addLayout(arow)

        p7.sub_edit = QLineEdit()
        p7.sub_edit.setPlaceholderText(t("Altyazı dosyası .srt / .vtt (isteğe bağlı)"))
        p7.sub_edit.setReadOnly(True)
        btn_s = ActionButton(t("Altyazı Seç"), variant="secondary", size="small", icon_name="subtitles")
        p7._bind(btn_s.setText, "Altyazı Seç")
        btn_s.clicked.connect(lambda: self._pick_into(p7.sub_edit, media_tools.SUBTITLE_EXTENSIONS))
        btn_s_clr = ActionButton("", variant="icon", size="small", icon_name="close")
        btn_s_clr.setToolTip(t("Temizle"))
        btn_s_clr.clicked.connect(lambda: p7.sub_edit.setText(""))
        srow = QHBoxLayout()
        srow.setSpacing(6)
        srow.addWidget(p7.sub_edit, stretch=1)
        srow.addWidget(btn_s)
        srow.addWidget(btn_s_clr)
        p7.left_card.content_layout.addLayout(srow)

        p7.replace_cb = QCheckBox(t("Mevcut video sesini değiştir"))
        p7.replace_cb.setChecked(True)
        p7._bind(p7.replace_cb.setText, "Mevcut video sesini değiştir")
        p7.right_card.content_layout.addWidget(p7.replace_cb)
        p7._add_output_dir_row(p7.right_card)

        def _retranslate_p7() -> None:
            p7.audio_edit.setPlaceholderText(t("Yeni ses dosyası (isteğe bağlı)"))
            p7.sub_edit.setPlaceholderText(t("Altyazı dosyası .srt / .vtt (isteğe bağlı)"))
            btn_a_clr.setToolTip(t("Temizle"))
            btn_s_clr.setToolTip(t("Temizle"))

        p7._on_retranslate(_retranslate_p7)

        def _p7_validate() -> tuple[bool, str, str]:
            if not p7.file_paths():
                return False, t("Eksik dosya"), t("Önce kaynak video dosyasını ekleyin.")
            if not p7.audio_edit.text().strip() and not p7.sub_edit.text().strip():
                return False, t("Eksik katman"), t("En az bir ses veya altyazı dosyası seçilmelidir.")
            return True, "", ""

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
            return [(
                Path(vpaths[0]).name,
                lambda cb=None, stop=None, v=vpaths[0], a=apath, s=spath, r=rep, o=odir: media_tools.mux_video_media(
                    v, audio_path=a, subtitle_path=s, replace_audio=r, output_dir=o,
                    progress_callback=cb, should_stop=stop,
                ),
            )]

        p7.validate_before_start = _p7_validate
        p7.build_jobs = _p7_jobs
        self.panels[7] = p7

    def _pick_into(self, line_edit: QLineEdit, exts: tuple[str, ...]) -> None:
        ext_filter = " ".join(f"*{e}" for e in exts)
        path, _ = QFileDialog.getOpenFileName(
            self, t("Dosya Seç"), "", f"{t('Desteklenen dosyalar')} ({ext_filter});;{t('Tüm dosyalar (*.*)')}"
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

    def request_cancel(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._emit_status("İşlem durduruluyor…")

    def stop(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(5000)

    def retranslate(self) -> None:
        for p in self.panels.values():
            p.retranslate()
        refreshed = self._format_last_status()
        if refreshed is not None:
            self.status_message.emit(refreshed)

    def start_tool(self, index: int) -> bool:
        panel = self.panels.get(index)
        if panel is None:
            return False
        if self.is_running():
            QMessageBox.information(self, t("İşlem sürüyor"), t("Devam eden işlem bitmeden yenisi başlatılamaz."))
            return False
        if not media_tools.ffmpeg_available():
            QMessageBox.warning(self, t("FFmpeg bulunamadı"), t("Bu araç için FFmpeg gereklidir."))
            return False
        ok, title, msg = panel.validate_before_start()
        if not ok:
            QMessageBox.information(self, title, msg)
            return False
        jobs = panel.build_jobs()
        if not jobs:
            QMessageBox.information(self, t("Eksik dosya"), t("Önce gerekli kaynak dosyaları ekleyin."))
            return False

        self._active_panel = panel
        self._active_index = index
        self._active_total = len(jobs)
        panel_paths = panel.file_paths()
        self._active_path_by_index = {
            i: panel_paths[i - 1]
            for i in range(1, len(jobs) + 1)
            if i - 1 < len(panel_paths)
        }
        panel.set_busy(True)
        self.busy_changed.emit(True)
        self._emit_status("İşlem başlatıldı…")
        self.progress_updated.emit(
            job_progress.JobProgress(
                job_id=self._job_id,
                title=t(TOOL_ACTION_SPECS.get(index, ("Araç", "", True))[0]),
                title_key=TOOL_ACTION_SPECS.get(index, ("Araç", "", True))[0],
                stage=t("Hazırlanıyor…"),
                stage_key="Hazırlanıyor…",
                percent=None,
                total_items=len(jobs),
                cancellable=True,
                active=True,
            )
        )

        worker = MediaToolWorker(jobs, parent=self)
        worker.progress.connect(self._on_item_started)
        worker.item_progress.connect(self._on_item_progress)
        worker.item_done.connect(self._on_item_done)
        worker.all_finished.connect(self._on_all_finished)
        worker.cancelled.connect(self._on_cancelled)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()
        return True

    def _on_item_started(self, idx: int, total: int, label: str) -> None:
        self._emit_raw_status(f"[{idx}/{total}] {label}")
        if self._active_panel is not None:
            path = self._active_path_by_index.get(idx, "")
            if path and len(self._active_panel.file_paths()) == total:
                self._active_panel.mark_item_started(path, idx, total)
            elif total == 1 and self._active_panel.file_paths():
                for p in self._active_panel.file_paths():
                    self._active_panel.mark_item_started(p, 1, 1)
        overall = ((idx - 1) / max(1, total)) * 100.0 if total > 1 else None
        self.progress_updated.emit(
            job_progress.JobProgress(
                job_id=self._job_id,
                title=f"[{idx}/{total}] {label}" if total > 1 else label,
                stage=t("Başlatılıyor…"),
                stage_key="Başlatılıyor…",
                percent=overall,
                done_items=idx,
                total_items=total,
                cancellable=True,
                active=True,
            )
        )

    def _on_item_progress(self, idx: int, total: int, label: str, snap: dict) -> None:
        if self._active_panel is not None:
            path = self._active_path_by_index.get(idx, "")
            if path and len(self._active_panel.file_paths()) == total:
                self._active_panel.mark_item_progress(path, snap)
            elif total == 1 and self._active_panel.file_paths():
                self._active_panel.mark_item_progress(self._active_panel.file_paths()[0], snap)
        file_pct = snap.get("percent")
        overall_pct: float | None
        if file_pct is not None and total > 0:
            overall_pct = (((idx - 1) + (float(file_pct) / 100.0)) / total) * 100.0
        else:
            overall_pct = None
        stage_key = "Sıkıştırılıyor…" if self._active_index == 0 else "İşleniyor…"
        self.progress_updated.emit(
            job_progress.JobProgress(
                job_id=self._job_id,
                title=f"[{idx}/{total}] {label}" if total > 1 else label,
                stage=t(stage_key),
                stage_key=stage_key,
                percent=overall_pct,
                done_seconds=float(snap.get("done_seconds") or 0.0),
                total_seconds=float(snap.get("total_seconds") or 0.0),
                speed=snap.get("speed"),
                eta_seconds=snap.get("eta_seconds"),
                elapsed_seconds=snap.get("elapsed_seconds"),
                done_items=idx,
                total_items=total,
                cancellable=True,
                active=True,
            )
        )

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
        ok_n = self._active_panel._ok_count if self._active_panel is not None else 0
        fail_n = self._active_panel._fail_count if self._active_panel is not None else 0
        if self._active_panel is not None:
            self._active_panel.finish_run()
        self.busy_changed.emit(False)
        summary = t("✓ {ok} başarılı", ok=ok_n)
        if fail_n > 0:
            summary += t(", ✗ {fail} başarısız", fail=fail_n)
        msg = t("Araç işlemi tamamlandı: {msg}", msg=summary) if (ok_n + fail_n) > 0 else t("Araç işlemi tamamlandı.")
        self._last_status_spec = ("__all_finished__", {"ok": ok_n, "fail": fail_n})
        self.status_message.emit(msg)
        stage_key = "Tamamlandı" if fail_n == 0 else "Kısmi hata"
        self.progress_updated.emit(
            job_progress.JobProgress(
                job_id=self._job_id,
                title=t("Araçlar"),
                title_key="Araçlar",
                stage=t(stage_key),
                stage_key=stage_key,
                percent=100.0 if fail_n == 0 else None,
                detail=summary,
                detail_counts=(ok_n, fail_n),
                active=False,
                failed=fail_n > 0 and ok_n == 0,
            )
        )

    def _on_cancelled(self) -> None:
        if self._active_panel is not None:
            self._active_panel.finish_run(cancelled=True)
        self.busy_changed.emit(False)
        msg = t("İşlem güvenli şekilde durduruldu.")
        self._emit_status("İşlem güvenli şekilde durduruldu.")
        self.progress_updated.emit(
            job_progress.JobProgress(
                job_id=self._job_id,
                title=t("Araçlar"),
                title_key="Araçlar",
                stage=t("Durduruldu"),
                stage_key="Durduruldu",
                percent=0.0,
                detail=msg,
                detail_key="İşlem güvenli şekilde durduruldu.",
                active=False,
                failed=False,
            )
        )

    def _on_failed(self, msg: str) -> None:
        if self._active_panel is not None:
            self._active_panel.finish_run(failed=True)
        self.busy_changed.emit(False)
        self._emit_status("Araç işlemi başarısız: {msg}", msg=msg)
        self.progress_updated.emit(
            job_progress.JobProgress(
                job_id=self._job_id,
                title=t("Araçlar"),
                title_key="Araçlar",
                stage=t("Hata"),
                stage_key="Hata",
                percent=0.0,
                detail=msg,
                active=False,
                failed=True,
            )
        )

    def _on_worker_finished(self) -> None:
        worker = self.sender()
        if self._worker is worker:
            self._worker = None
        self._active_index = None
        self._active_path_by_index.clear()
        if worker is not None:
            worker.deleteLater()
