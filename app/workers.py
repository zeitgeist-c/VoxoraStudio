"""
Voxora Studio - arka plan iş parçacıkları.

Üç bileşen:
  - TqdmProgressBridge: terminal tqdm çıktısını Qt sinyaline çevirir
  - SynthWorker: sentez işlemini UI'ı bloklamadan yapar
  - EngineLoader: motor yükleme uzun sürerse ayrı thread'de çalıştırır
  - CompressWorker: ses sıkıştırma işlemini UI'ı bloklamadan yapar
"""
from __future__ import annotations

import contextlib
import logging
import re
import sys
import time
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

try:
    from i18n import t as _t
except Exception:  # pragma: no cover - katalog yoksa ham metin
    def _t(key, **kwargs):
        try:
            return key.format(**kwargs)
        except Exception:
            return key

import audio_compressor
from tts_engine import TTSEngine

from . import updater
from .operations import CancelToken, ProgressThrottle

__all__ = ["TqdmProgressBridge", "SynthWorker", "EngineLoader", "CompressWorker",
           "UpdateWorker", "ModelInstallWorker", "TranscribeWorker", "SttModelInstallWorker",
           "ModelScanWorker", "MediaToolWorker"]

log = logging.getLogger(__name__)


class TqdmProgressBridge:
    """Terminale yazılan TQDM ilerlemesini Qt sinyaline çevirir."""

    _PROGRESS_RE = re.compile(r"(\d+)%.*?\|\s*(\d+)/(\d+)\s*\[(\d+:\d+)<(\d+:\d+),\s*([^\]]+/s)\]")

    def __init__(self, emit_progress, chunk_index: int, total_chunks: int, passthrough=None):
        self.emit_progress = emit_progress
        self.chunk_index = chunk_index
        self.total_chunks = total_chunks
        self.passthrough = passthrough
        self._buffer = ""
        self._last_percent = -1

    def write(self, text: str) -> int:
        if not text:
            return 0
        if self.passthrough:
            try:
                self.passthrough.write(text)
                self.passthrough.flush()
            except OSError:
                pass
        self._buffer = (self._buffer + text)[-1200:]
        matches = list(self._PROGRESS_RE.finditer(self._buffer.replace("\r", "\n")))
        if matches:
            match = matches[-1]
            percent = int(match.group(1))
            current = int(match.group(2))
            total = int(match.group(3))
            elapsed = match.group(4)
            remaining = match.group(5)
            rate = match.group(6)
            if percent != self._last_percent:
                self._last_percent = percent
                self.emit_progress.emit(
                    self.chunk_index,
                    self.total_chunks,
                    percent,
                    current,
                    total,
                    elapsed,
                    remaining,
                    rate,
                )
        return len(text)

    def flush(self) -> None:
        if self.passthrough:
            try:
                self.passthrough.flush()
            except OSError:
                pass

    def isatty(self) -> bool:
        try:
            return bool(self.passthrough and self.passthrough.isatty())
        except Exception:
            return False


class SynthWorker(QThread):
    """Uzun işlemleri UI'ı bloklamadan arka planda yapar."""

    chunk_started = pyqtSignal(int, int, str)
    sampling_progress = pyqtSignal(int, int, int, int, int, str, str, str)
    chunk_done = pyqtSignal(int, int, float)
    finished_ok = pyqtSignal(object, int)
    cancelled = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, engine: TTSEngine, chunks: list[str], settings: dict, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.chunks = chunks
        self.settings = settings
        self._cancel = CancelToken()

    def request_cancel(self):
        self._cancel.request_cancel()

    def is_cancelled(self) -> bool:
        return self._cancel.is_cancelled()

    def run(self):
        try:
            if not self.chunks:
                self.failed.emit("Boş metin.")
                return

            waves = []
            sr = None
            total = len(self.chunks)
            for index, text_chunk in enumerate(self.chunks, start=1):
                if self._cancel.is_cancelled():
                    self.cancelled.emit(_t("Üretim kullanıcı tarafından durduruldu."))
                    return

                self.chunk_started.emit(index, total, text_chunk)
                started_at = time.perf_counter()
                stdout_stream = TqdmProgressBridge(self.sampling_progress, index, total, sys.__stdout__)
                stderr_stream = TqdmProgressBridge(self.sampling_progress, index, total, sys.__stderr__)
                with contextlib.redirect_stdout(stdout_stream), contextlib.redirect_stderr(stderr_stream):
                    raw = self.settings.copy()
                    pause_seconds = float(raw.pop("pause_between_chunks", 0) or 0)
                    allowed = {
                        "language_id", "exaggeration", "cfg_weight", "audio_prompt_path",
                        "temperature", "repetition_penalty", "min_p", "top_p", "speed",
                    }
                    engine_settings = {k: v for k, v in raw.items() if k in allowed}
                    wav, s = self.engine.synthesize(text_chunk, **engine_settings)
                if self._cancel.is_cancelled():
                    self.cancelled.emit(_t("Üretim kullanıcı tarafından durduruldu."))
                    return
                elapsed = time.perf_counter() - started_at
                waves.append(np.asarray(wav, dtype=np.float32).reshape(-1))
                sr = s
                if pause_seconds > 0 and index < total:
                    pause_samples = int(pause_seconds * sr)
                    if pause_samples > 0:
                        waves.append(np.zeros(pause_samples, dtype=np.float32))
                self.chunk_done.emit(index, total, elapsed)

            if sr is None:
                self.failed.emit("Ses örnekleme oranı alınamadı.")
                return

            if waves:
                total_samples = sum(w.size for w in waves)
                merged = np.empty(total_samples, dtype=np.float32)
                offset = 0
                for i in range(len(waves)):
                    piece = waves[i]
                    end = offset + piece.size
                    merged[offset:end] = piece
                    offset = end
                    waves[i] = None
                waves.clear()
            else:
                merged = np.zeros(0, dtype=np.float32)
            self.finished_ok.emit(merged, sr)
        except Exception as e:
            log.exception("Sentez hatası")
            self.failed.emit(str(e))


class ModelInstallWorker(QThread):
    """İndirilebilir motoru arka planda indirir ve kurar.

    Arayüz iş parçacığı donmaz; iptal ``request_cancel`` ile istenir ve indirici
    her 256 KB'da bunu kontrol eder. İptal edilen indirme ``.part`` dosyasını
    korur, yeniden başlatıldığında kaldığı yerden devam eder.
    """

    # Use Python object for byte counts so >2.14 GB models (e.g. Parakeet, Chatterbox, VoxCPM2)
    # never trigger PyQt6 32-bit C++ int OverflowError!
    progress = pyqtSignal(object, object, float, float)   # done, total, speed, remaining
    message = pyqtSignal(str)
    ok = pyqtSignal(str, str)                       # engine, details
    failed = pyqtSignal(str, str)                   # motor, hata
    cancelled = pyqtSignal(str)                     # motor

    def __init__(self, engine: str, parent=None):
        super().__init__(parent)
        self._engine = engine
        self._cancel = CancelToken()

    def request_cancel(self) -> None:
        self._cancel.request_cancel()

    def is_cancelled(self) -> bool:
        return self._cancel.is_cancelled()

    def run(self) -> None:
        from app import downloader, engines as engine_registry, model_manager

        label = engine_registry.spec(self._engine).label
        try:
            state = model_manager.install_engine(
                self._engine,
                on_progress=self._on_progress,
                should_stop=self._cancel.should_stop,
            )
        except downloader.Cancelled:
            self.cancelled.emit(self._engine)
            return
        except Exception as exc:
            log.exception("Motor kurulumu başarısız: %s", self._engine)
            self.failed.emit(self._engine, str(exc))
            return
        if self._cancel.is_cancelled():
            self.cancelled.emit(self._engine)
            return
        self.ok.emit(self._engine, f"{label} kuruldu — {state.size_label}")

    def _on_progress(self, update) -> None:
        # İndirici zaten kısıtlar (connecting/verifying zorunlu); burada
        # ikinci filtre faz bildirimlerini yutardı (özellikle toplam
        # bilinmezken). Her bildirim arayüze aynen iletilir.
        if self._cancel.is_cancelled():
            return
        filename = update.filename or ""
        if update.phase == "verifying":
            self.message.emit(f"Doğrulanıyor: {filename}")
        elif update.phase == "connecting":
            self.message.emit(f"Bağlanıyor: {filename}")
        elif filename and not filename.endswith(".onnx") and not filename.endswith(".vxp"):
            # If a file name is a stage text, show it.
            self.message.emit(filename)
        self.progress.emit(
            int(update.completed),
            int(update.total),
            float(update.speed),
            float(update.remaining or 0.0),
        )


class EngineLoader(QThread):
    """Model yükleme uzun sürebilir; ayrı thread'de kullanıcıya bildirir."""

    ok = pyqtSignal(object)
    fail = pyqtSignal(str)
    status = pyqtSignal(str)

    def __init__(self, engine_name: str | None = None, status_callback=None, parent=None):
        super().__init__(parent)
        self._status_callback = status_callback
        self._engine_name = engine_name

    def run(self):
        try:
            self._emit("Kurulu donanım ve hızlandırma seçenekleri kontrol ediliyor...")
            engine = TTSEngine(engine_name=self._engine_name, status_callback=self._emit)
            self.ok.emit(engine)
        except Exception as e:
            log.exception("Motor yüklenemedi")
            self.fail.emit(str(e))

    def _emit(self, message: str):
        log.info(message)
        self.status.emit(message)
        if self._status_callback:
            self._status_callback(message)


class CompressWorker(QThread):
    """Ses dosyalarını arka planda sıkıştırır."""

    file_started = pyqtSignal(int, int, str)  # idx (1-based), total, path
    file_progress = pyqtSignal(int, int, str, object)  # idx, total, path, snapshot dict
    file_done = pyqtSignal(object)
    all_finished = pyqtSignal()
    cancelled = pyqtSignal()

    def __init__(self, file_paths: list[str], bitrate: str = "48k", channels: int = 1, output_dir: str | None = None):
        super().__init__()
        self.file_paths = list(file_paths)
        self.bitrate = bitrate
        self.channels = channels
        self.output_dir = output_dir
        self._cancel = CancelToken()

    def request_cancel(self):
        self._cancel.request_cancel()

    def is_cancelled(self) -> bool:
        return self._cancel.is_cancelled()

    def run(self):
        total = len(self.file_paths)
        for idx, path in enumerate(self.file_paths, start=1):
            if self._cancel.is_cancelled():
                self.cancelled.emit()
                return
            self.file_started.emit(idx, total, path)

            def _on_prog(snap: dict, _i=idx, _t=total, _p=path) -> None:
                if not self._cancel.is_cancelled():
                    self.file_progress.emit(_i, _t, _p, snap)

            try:
                result = audio_compressor.compress_to_opus(
                    path,
                    bitrate=self.bitrate,
                    channels=self.channels,
                    output_dir=self.output_dir,
                    progress_callback=_on_prog,
                    should_stop=self._cancel.should_stop,
                )
            except Exception as exc:
                # An exception escaping QThread.run silently ends the process; stop and report it here.
                log.exception("Sıkıştırma sırasında beklenmeyen hata: %s", path)
                result = audio_compressor.CompressionResult(
                    ok=False,
                    input_path=Path(path),
                    output_path=None,
                    original_size=0,
                    compressed_size=None,
                    ratio=None,
                    duration_seconds=None,
                    codec="libopus",
                    bitrate=self.bitrate,
                    error=str(exc),
                )
            if result.cancelled or self._cancel.is_cancelled():
                self.cancelled.emit()
                return
            self.file_done.emit(result)
        if self._cancel.is_cancelled():
            self.cancelled.emit()
            return
        self.all_finished.emit()


class UpdateWorker(QThread):
    """Güncelleme sunucusunu UI'ı bloklamadan sorgular ya da kurulumu indirir.

    mode="check": sürümü sorar, `checked` yayınlar (None = zaten güncel).
    mode="install": kurulum dosyasını indirir, boyut + SHA-256 doğrular,
    `installed` yayınlar. Kurulumu çalıştırmak GUI tarafının işidir: önce
    programın kendi kapanış akışı tamamlanmalı, sonra kurulum devreye girer.
    İptal edilen/bozuk indirme hiçbir zaman çalıştırılabilir dosya bırakmaz.
    """

    checked = pyqtSignal(object)        # UpdateInfo or None (already current)
    failed = pyqtSignal(str)
    progress = pyqtSignal(object, object, float)  # inen bayt, toplam bayt, bayt/sn
    phase = pyqtSignal(str)             # "verify" (summary verification)
    installed = pyqtSignal(str, str)    # version, downloaded file path

    def __init__(self, current: str, mode: str = "check", info=None,
                 use_delta: bool = False, parent=None):
        super().__init__(parent)
        self._current = current
        self._mode = mode
        self._info = info
        self._use_delta = use_delta
        self._cancel = CancelToken()
        self._meter = updater.RateMeter()
        self._throttle = ProgressThrottle()

    def is_delta(self) -> bool:
        """Bu worker delta paketi mi indiriyor?"""
        return bool(self._use_delta)

    def request_cancel(self):
        self._cancel.request_cancel()

    def is_cancelled(self) -> bool:
        return self._cancel.is_cancelled()

    def run(self):
        if self._mode == "install":
            self._install()
            return
        try:
            info = updater.check_for_update(self._current)
        except updater.UpdateError as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            log.exception("Güncelleme denetimi başarısız")
            self.failed.emit(str(exc))
            return
        self.checked.emit(info)

    def _install(self):
        info = self._info
        asset = info.delta_name if self._use_delta else info.asset_name
        try:
            target = updater.updates_dir() / asset
            if self._use_delta:
                updater.download_delta(info, target, progress=self._progress,
                                       cancel=self._cancel, phase=self.phase.emit)
            else:
                updater.download(info, target, progress=self._progress,
                                 cancel=self._cancel, phase=self.phase.emit)
        except updater.UpdateError as exc:
            if self._cancel.is_cancelled():
                log.info("güncelleme indirmesi iptal edildi")
                return
            self.failed.emit(str(exc))
            return
        except Exception as exc:  # disk full, permission error: report to the GUI
            log.exception("Güncelleme indirmesi başarısız")
            self.failed.emit(f"Güncelleme indirilemedi: {exc}")
            return
        self.installed.emit(info.version, str(target))

    def _progress(self, done: int, total: int):
        # Time-based publishing: keep the speed/remaining indicator live, but never let the GUI
        # the worker thread must not drown in every 256 KB chunk.
        now = time.monotonic()
        self._meter.add(done, now)
        if self._throttle.ready(done, total, now):
            self.progress.emit(done, total, self._meter.rate())


class TranscribeWorker(QThread):
    """Run speech-to-text transcription off the UI thread."""

    status = pyqtSignal(str)
    progress = pyqtSignal(int, str, str)  # percent (0..100), stage, detail
    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal(str)

    def __init__(
        self,
        engine_name: str,
        audio_path: str,
        *,
        language: str | None = None,
        timestamps: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self._engine_name = engine_name
        self._audio_path = audio_path
        self._language = language
        self._timestamps = bool(timestamps)
        self._cancel = CancelToken()

    def request_cancel(self) -> None:
        self._cancel.request_cancel()

    def is_cancelled(self) -> bool:
        return self._cancel.is_cancelled()

    def _on_progress(self, percent: int, stage: str, detail: str) -> None:
        if not self._cancel.is_cancelled():
            self.progress.emit(max(0, min(100, int(percent))), str(stage), str(detail))

    def run(self) -> None:
        from stt_engine import STTEngine

        if self._cancel.is_cancelled():
            self.cancelled.emit(_t("İşlem kullanıcı tarafından durduruldu."))
            return
        try:
            engine = STTEngine(engine_name=self._engine_name, status_callback=self.status.emit)
            result = engine.transcribe(
                self._audio_path,
                language=self._language,
                timestamps=self._timestamps,
                progress_callback=self._on_progress,
                should_stop=self._cancel.should_stop,
            )
        except RuntimeError as exc:
            if str(exc) == "CANCELLED" or self._cancel.is_cancelled():
                self.cancelled.emit(_t("İşlem kullanıcı tarafından durduruldu."))
                return
            log.exception("STT dönüştürme hatası")
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            if self._cancel.is_cancelled():
                self.cancelled.emit(_t("İşlem kullanıcı tarafından durduruldu."))
                return
            log.exception("STT dönüştürme hatası")
            self.failed.emit(str(exc))
            return
        if self._cancel.is_cancelled():
            self.cancelled.emit(_t("İşlem kullanıcı tarafından durduruldu."))
            return
        self.finished_ok.emit(result)


class SttModelInstallWorker(QThread):
    """Download one STT model in the background with progress and cancel support."""

    # Use Python object for byte counts to avoid 32-bit int OverflowError on >2.14 GB STT models.
    progress = pyqtSignal(object, object, float, float)   # done, total, speed, remaining
    message = pyqtSignal(str)
    ok = pyqtSignal(str, str)                       # engine, details
    failed = pyqtSignal(str, str)                   # engine, error
    cancelled = pyqtSignal(str)                     # engine

    def __init__(self, engine: str, parent=None):
        super().__init__(parent)
        self._engine = engine
        self._cancel = CancelToken()

    def request_cancel(self) -> None:
        self._cancel.request_cancel()

    def is_cancelled(self) -> bool:
        return self._cancel.is_cancelled()

    def run(self) -> None:
        from app import downloader, model_manager, stt_engines as stt_registry

        label = stt_registry.spec(self._engine).label
        try:
            state = model_manager.install_stt_engine(
                self._engine,
                on_progress=self._on_progress,
                should_stop=self._cancel.should_stop,
            )
        except downloader.Cancelled:
            self.cancelled.emit(self._engine)
            return
        except Exception as exc:
            log.exception("STT model kurulumu başarısız: %s", self._engine)
            self.failed.emit(self._engine, str(exc))
            return
        if self._cancel.is_cancelled():
            self.cancelled.emit(self._engine)
            return
        self.ok.emit(self._engine, f"{label} kuruldu — {state.size_label}")

    def _on_progress(self, update) -> None:
        if self._cancel.is_cancelled():
            return
        filename = update.filename or ""
        if update.phase == "verifying":
            self.message.emit(f"Doğrulanıyor: {filename}")
        elif update.phase == "connecting":
            self.message.emit(f"Bağlanıyor: {filename}")
        elif filename:
            self.message.emit(filename)
        self.progress.emit(
            int(update.completed),
            int(update.total),
            float(update.speed),
            float(update.remaining or 0.0),
        )


class ModelScanWorker(QThread):
    """Scan all selected PC drives or folders for existing Voxora Studio models."""

    progress = pyqtSignal(int, str)  # scanned folder count, current path
    found_one = pyqtSignal(object)   # DiscoveredModel emitted live as soon as found
    finished_ok = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, roots: list[Path] | None = None, *, max_depth: int = 16, parent=None):
        super().__init__(parent)
        self._roots = list(roots) if roots is not None else None
        self._max_depth = max_depth
        self._cancel = CancelToken()

    def request_cancel(self) -> None:
        self._cancel.request_cancel()

    def is_cancelled(self) -> bool:
        return self._cancel.is_cancelled()

    def run(self) -> None:
        from app import model_scanner

        try:
            results = model_scanner.scan_for_models(
                self._roots,
                max_depth=self._max_depth,
                should_stop=self._cancel.should_stop,
                on_progress=self._on_progress,
                on_found=self._on_found,
            )
        except Exception as exc:
            log.exception("Model arama hatası")
            self.failed.emit(str(exc))
            return
        self.finished_ok.emit(results)

    def _on_progress(self, count: int, path_text: str) -> None:
        if not self._cancel.is_cancelled():
            self.progress.emit(int(count), str(path_text))

    def _on_found(self, entry) -> None:
        if not self._cancel.is_cancelled():
            self.found_one.emit(entry)


class MediaToolWorker(QThread):
    """Run one or more FFmpeg studio media jobs off the UI thread."""

    progress = pyqtSignal(int, int, str)  # current, total, label
    item_progress = pyqtSignal(int, int, str, object)  # current, total, label, snapshot dict
    item_done = pyqtSignal(object)        # MediaToolResult
    all_finished = pyqtSignal()
    cancelled = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, jobs: list[tuple[str, object]], parent=None):
        super().__init__(parent)
        self._jobs = list(jobs)
        self._cancel = CancelToken()

    def request_cancel(self) -> None:
        self._cancel.request_cancel()

    def is_cancelled(self) -> bool:
        return self._cancel.is_cancelled()

    def run(self) -> None:
        total = len(self._jobs)
        try:
            for idx, (label, fn) in enumerate(self._jobs, start=1):
                if self._cancel.is_cancelled():
                    self.cancelled.emit()
                    return
                self.progress.emit(idx, total, label)

                def _on_prog(snap: dict, _i=idx, _t=total, _l=label) -> None:
                    if not self._cancel.is_cancelled():
                        self.item_progress.emit(_i, _t, _l, snap)

                try:
                    result = fn(_on_prog, self._cancel.should_stop)
                except TypeError:
                    # Backwards compatibility for 0-arg job callables in tests/callers.
                    result = fn()
                if getattr(result, "cancelled", False) or self._cancel.is_cancelled():
                    self.cancelled.emit()
                    return
                self.item_done.emit(result)
            if self._cancel.is_cancelled():
                self.cancelled.emit()
                return
            self.all_finished.emit()
        except Exception as exc:
            log.exception("Medya aracı hatası")
            self.failed.emit(str(exc))
