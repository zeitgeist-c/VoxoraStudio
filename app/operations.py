"""Ortak işlem yürütme yardımcıları: iptal, ilerleme kısıtlama, geçici temizlik.

Beş QThread worker (``workers.py``), iki indirici (``downloader`` +
``updater``) ve iki staging akışı (``delta`` + ``engine_pack``) aynı üç
sorumluluğu ayrı ayrı uyguluyordu: iptal bayrağı, ilerleme sıklığı ve
yarım dosya/klasör temizliği. Davranış farkları korunur (devam eden
``.part`` saklanır, doğrulanmamış kurulum silinir), yalnız mekanizma
burada teklenir.
"""
from __future__ import annotations

import shutil
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

__all__ = ["CancelToken", "ProgressThrottle", "discard", "discard_tree", "staging_dir"]

#: GUI'yi boğmamak için ilerleme sinyali sıklığı (downloader/updater ile aynı).
PROGRESS_INTERVAL = 0.15


class CancelToken:
    """Thread-safe iptal bayrağı; iki indirici API'siyle de uyumlu.

    - ``downloader`` ``should_stop`` çağrılabilirini bekler.
    - ``updater.download`` ``cancel.is_set()`` yoklar.
    - worker'lar ``request_cancel()`` / ``is_cancelled()`` kullanır.
    """

    def __init__(self) -> None:
        self._event = threading.Event()

    def request_cancel(self) -> None:
        self._event.set()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    # updater.download uyumluluğu (threading.Event gibi davranır)
    def is_set(self) -> bool:
        return self._event.is_set()

    # downloader uyumluluğu (should_stop=token.should_stop)
    def should_stop(self) -> bool:
        return self._event.is_set()

    def __call__(self) -> bool:
        return self._event.is_set()

    def __bool__(self) -> bool:
        return self._event.is_set()


class ProgressThrottle:
    """Süre tabanlı ilerleme kapısı; ``done == total`` her zaman geçer.

    Hız hesabı yapılmaz (downloader toplam-süre, updater kayan pencere
    kullanır); yalnız GUI'ye ne sıklıkla sinyal gideceğini söyler.
    """

    def __init__(self, interval: float = PROGRESS_INTERVAL) -> None:
        self._interval = interval
        self._last_emit = 0.0

    def ready(self, done: int, total: int, now: float | None = None,
              *, force: bool = False) -> bool:
        if force or done == total:
            self._last_emit = time.monotonic() if now is None else now
            return True
        current = time.monotonic() if now is None else now
        if current - self._last_emit >= self._interval:
            self._last_emit = current
            return True
        return False


@contextmanager
def staging_dir(prefix: str, parent: Path | str | None = None) -> Iterator[Path]:
    """Geçici hazırlık klasörü; hata olursa silinir, başarıda korunur.

    ``delta.stage`` ve ``engine_pack.install_pack`` buraya çıkarır:
    doğrulama bitmeden program klasörüne hiçbir şey yazılmaz.
    """
    path = Path(tempfile.mkdtemp(prefix=prefix,
                                 dir=str(parent) if parent is not None else None))
    try:
        yield path
    except BaseException:
        shutil.rmtree(path, ignore_errors=True)
        raise


def discard(path: Path | str) -> None:
    """Yarım/doğrulanmamış dosyayı sessizce sil (yoksa hiçbir şey yapmaz)."""
    Path(path).unlink(missing_ok=True)


def discard_tree(path: Path | str) -> None:
    """Hazırlık klasörünü sessizce sil (staging hatalarından sonra)."""
    shutil.rmtree(path, ignore_errors=True)
