"""Model ve motor paketi indirici.

Neden kendi indirici: ``huggingface_hub`` ilerleme çubuğunu kapatmak zorunda
kalıyoruz (konsolsuz pakette tqdm ``OSError 22`` atıyor) ve iptal/duraklatma
sunmuyor. Kullanıcı 4,6 GB indirirken ilerleme görmeli, durdurabilmeli ve
kaldığı yerden devam edebilmeli.

Desen WordArc'ta sınanmıştır:

- Her dosya ``<ad>.<revizyon>.part`` olarak iner; bitince ``os.replace`` ile
  atomik olarak yerine konur. Yarım dosya asla geçerli sayılmaz.
- Sunucu ``Range`` destekliyorsa kaldığı yerden devam eder; desteklemiyorsa
  (206 dönmezse) baştan indirir.
- Her dosya indikten sonra boyut + SHA-256 doğrulanır.
- İptal her 256 KB'lık blokta kontrol edilir; iptal edilen indirme
  ``Cancelled`` atar ve ``.part`` dosyası korunur (yeniden başlatınca devam).
- Disk alanı önceden kontrol edilir; yetmezse indirme hiç başlamaz.
"""
from __future__ import annotations
from i18n import t

import fnmatch
import http.client
import json
import logging
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .operations import ProgressThrottle

log = logging.getLogger(__name__)

__all__ = [
    "Cancelled",
    "DownloadError",
    "DownloadProgress",
    "download_file",
    "download_hf_model",
    "free_space_for",
]

_CHUNK = 128 * 1024
_TIMEOUT = 20
_USER_AGENT = "VoxoraStudio/1.0 (+https://github.com/zeitgeist-c/VoxoraStudio)"
#: attempts per file (resuming where it left off).
_ATTEMPTS = 3


class DownloadError(Exception):
    """Kullanıcıya gösterilecek indirme hatası."""


class Cancelled(Exception):
    """Kullanıcı indirmeyi durdurdu; hata değil, normal akış."""


@dataclass(frozen=True)
class DownloadProgress:
    """İlerleme anlık görüntüsü (motor/arayüz bunu okur)."""

    completed: int
    total: int
    speed: float          # bayt/sn
    remaining: float | None
    filename: str = ""
    phase: str = "download"   # download | verifying | connecting

    @property
    def percent(self) -> float:
        if not self.total:
            return 0.0
        return min(100.0, self.completed * 100.0 / self.total)


def free_space_for(path: Path | str, needed_bytes: int) -> None:
    """Hedef diskte yer var mı; yoksa indirme başlamadan anlaşılır hata ver."""
    probe = Path(path)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        return  # block when unmeasurable
    # 64 MB safety margin: temp file + archive extraction.
    if free < needed_bytes + 64 * 1024 * 1024:
        raise DownloadError(
            t("Yeterli disk alanı yok: {gb} GB gerekiyor, ", gb=f"{needed_bytes / 1024 ** 3:.1f}") +
            t("{gb} GB boş.", gb=f"{free / 1024 ** 3:.1f}")
        )


def _open(url: str, offset: int = 0):
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    if url.startswith("https://huggingface.co/"):
        token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
    if offset:
        request.add_header("Range", f"bytes={offset}-")
    return urllib.request.urlopen(request, timeout=_TIMEOUT)


def download_file(
    url: str,
    destination: Path | str,
    *,
    expected_size: int = 0,
    expected_sha256: str = "",
    revision: str = "",
    should_stop=None,
    on_progress=None,
) -> Path:
    """Tek dosyayı indir, doğrula, atomik olarak yerine koy.

    Args:
        url: İndirme adresi.
        destination: Nihai dosya yolu.
        expected_size: Beklenen boyut (0 = bilinmiyor, doğrulama atlanır).
        expected_sha256: Beklenen SHA-256 ("" = doğrulama atlanır).
        revision: ``.part`` adında kullanılır; revizyon değişince eski yarım
            dosya yeniden kullanılmaz.
        should_stop: Çağrılabilir; True dönerse ``Cancelled`` atılır.
        on_progress: ``DownloadProgress`` alan çağrılabilir.

    Returns:
        Nihai dosya yolu.
    """
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and _matches(target, expected_size, expected_sha256):
        return target

    part = target.with_name(f"{target.name}.{revision[:12] or 'x'}.part")
    offset = part.stat().st_size if part.is_file() else 0
    if expected_size and offset > expected_size:
        offset = 0
        part.write_bytes(b"")
    if expected_size:
        free_space_for(target, expected_size - offset)

    started = time.monotonic()
    received = 0
    throttle = ProgressThrottle()
    completed_base = offset

    def report(phase: str = "download", force: bool = False):
        now = time.monotonic()
        if on_progress and throttle.ready(completed_base + received,
                                          expected_size, now, force=force):
            elapsed = max(now - started, 0.001)
            speed = received / elapsed
            remaining = None
            if expected_size and speed > 0:
                remaining = max(0.0, (expected_size - (completed_base + received)) / speed)
            on_progress(DownloadProgress(
                completed=completed_base + received,
                total=expected_size,
                speed=speed,
                remaining=remaining,
                filename=target.name,
                phase=phase,
            ))

    def check():
        if should_stop is not None and should_stop():
            raise Cancelled()

    check()
    report("connecting", force=True)

    for attempt in range(_ATTEMPTS):
        try:
            # Boyut bilinmiyorsa (0) yine indir; "boyut yok" != "dosya tam".
            if not expected_size or offset < expected_size:
                with _open(url, offset) as response:
                    status = getattr(response, "status", 200)
                    if offset and status == 200:
                        # The server ignored Range: start over.
                        offset = 0
                        completed_base = 0
                        received = 0
                    elif offset and status != 206:
                        raise DownloadError(
                            t("Sunucu kaldığı yerden devam etmeyi desteklemiyor.")
                        )
                    with open(part, "ab" if offset else "wb") as sink:
                        while True:
                            check()
                            block = response.read(_CHUNK)
                            check()
                            if not block:
                                break
                            sink.write(block)
                            offset += len(block)
                            received += len(block)
                            if expected_size and offset > expected_size:
                                raise DownloadError(
                                    t("İndirilen dosya beklenenden büyük: {name}", name=target.name)
                                )
                            report()
            report("verifying", force=True)
            _verify(part, expected_size, expected_sha256, target.name)
            os.replace(part, target)
            report("verifying", force=True)
            return target
        except Cancelled:
            raise
        except urllib.error.HTTPError as exc:
            if should_stop is not None and should_stop():
                raise Cancelled() from None
            if exc.code == 416 and part.is_file():
                part.unlink(missing_ok=True)
                offset = 0
                completed_base = 0
                received = 0
            if attempt == _ATTEMPTS - 1:
                raise DownloadError(
                    t("İndirme tamamlanamadı: {name}\n{exc}", name=target.name, exc=exc)
                ) from exc
            log.warning("İndirme yeniden denenecek (%d/%d): %s", attempt + 1, _ATTEMPTS, exc)
            for _ in range(5 * (attempt + 1)):
                check()
                time.sleep(0.2)
            offset = part.stat().st_size if part.is_file() else 0
            completed_base = offset
            received = 0
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, DownloadError) as exc:
            if should_stop is not None and should_stop():
                raise Cancelled() from None
            # Corrupt content downloads corrupt again next time: drop the half file so
            # so the retry makes a clean download.
            if isinstance(exc, DownloadError) and part.is_file():
                part.unlink(missing_ok=True)
                offset = 0
                completed_base = 0
                received = 0
            if attempt == _ATTEMPTS - 1:
                if isinstance(exc, DownloadError):
                    raise
                raise DownloadError(
                    t("İndirme tamamlanamadı: {name}\n{exc}", name=target.name, exc=exc)
                ) from exc
            log.warning("İndirme yeniden denenecek (%d/%d): %s", attempt + 1, _ATTEMPTS, exc)
            # Cancellation-aware wait (5, 10 s).
            for _ in range(5 * (attempt + 1)):
                check()
                time.sleep(0.2)
            offset = part.stat().st_size if part.is_file() else 0
            completed_base = offset
            received = 0
    raise DownloadError(t("İndirme tamamlanamadı: {name}", name=target.name))


def _matches(path: Path, expected_size: int, expected_sha256: str) -> bool:
    if expected_size and path.stat().st_size != expected_size:
        return False
    if expected_sha256:
        return _sha256(path) == expected_sha256.lower()
    return True


def _verify(path: Path, expected_size: int, expected_sha256: str, label: str) -> None:
    if not path.is_file():
        raise DownloadError(t("İndirilen dosya oluşmadı: {label}", label=label))
    if expected_size and path.stat().st_size != expected_size:
        raise DownloadError(
            t("İndirilen dosyanın boyutu tutmuyor: {label} ", label=label) +
            f"({path.stat().st_size} / {expected_size} bayt)."
        )
    if expected_sha256 and _sha256(path) != expected_sha256.lower():
        raise DownloadError(
            t("İndirilen dosya bozuk (SHA-256 tutmuyor): {label}. ", label=label) +
            t("İndirmeyi yeniden deneyin.")
        )


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --- Hugging Face model weights -------------------------------------------
def download_hf_model(
    repo_id: str,
    destination: Path | str,
    *,
    allow_patterns: list[str] | tuple[str, ...] | None = None,
    should_stop=None,
    on_progress=None,
) -> Path:
    """HF deposundan yalnız gereken dosyaları indir (kendi indiricimizle).

    ``huggingface_hub`` kullanılmaz: ilerleme/iptal/doğrulama bizde kalsın ve
    ağırlıklar kullanıcının seçtiği model klasörüne insin.

    Depo manifesti ``?blobs=true`` ile alınır; her dosyanın ``size`` ve
    ``lfs.sha256`` değeri oradadır. ``allow_patterns`` verilmezse tüm dosyalar
    iner (README, resim vb. dahil) — motorlar için her zaman liste verilir.
    """
    target_dir = Path(destination)
    target_dir.mkdir(parents=True, exist_ok=True)
    manifest = _hf_manifest(repo_id)
    revision = str(manifest.get("sha") or "main")
    siblings = manifest.get("siblings") or []
    wanted = list(allow_patterns or [row.get("rfilename", "") for row in siblings])

    def _is_glob(pattern: str) -> bool:
        return any(ch in pattern for ch in ("*", "?", "["))

    exact_patterns = [p for p in wanted if p and not _is_glob(p)]
    glob_patterns = [p for p in wanted if p and _is_glob(p)]

    rows = []
    matched_names: set[str] = set()
    for row in siblings:
        name = str(row.get("rfilename") or "")
        if not name:
            continue
        is_exact = name in exact_patterns
        is_glob_match = any(
            fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(PurePosixPath(name).name, pat)
            for pat in glob_patterns
        )
        if not (is_exact or is_glob_match):
            continue
        matched_names.add(name)
        size = int(row.get("size") or 0)
        sha = ""
        lfs = row.get("lfs")
        if isinstance(lfs, dict):
            sha = str(lfs.get("sha256") or "")
            size = int(lfs.get("size") or size)
        rows.append({"path": name, "size": size, "sha256": sha})
    missing = [name for name in exact_patterns if name not in matched_names]
    if missing:
        raise DownloadError(
            t("Model deposunda beklenen dosyalar yok: {files}", files=", ".join(missing[:4]))
        )
    if not rows:
        raise DownloadError(t("Model deposunda indirilecek dosya bulunamadı: {repo_id}", repo_id=repo_id))

    # The repo manifest arrives REMOTELY: if ``rfilename`` contains ``../`` or a drive
    # a path in it would write the file outside the model folder (path traversal).
    # Pin every name under the target root before downloading.
    for row in rows:
        row["path"] = _safe_relative(row["path"], target_dir)

    total_bytes = sum(row["size"] for row in rows)
    completed_before = 0
    remaining_bytes = 0
    for row in rows:
        existing = target_dir / row["path"]
        if existing.is_file() and _matches(existing, row["size"], row["sha256"]):
            completed_before += row["size"]
            continue
        remaining_bytes += row["size"]
    if remaining_bytes > 0:
        free_space_for(target_dir, remaining_bytes)

    if on_progress and total_bytes > 0:
        on_progress(DownloadProgress(
            completed=completed_before,
            total=total_bytes,
            speed=0.0,
            remaining=None,
            filename=repo_id,
            phase="connecting",
        ))

    for row in rows:
        name = row["path"]
        existing = target_dir / name
        if existing.is_file() and _matches(existing, row["size"], row["sha256"]):
            continue
        file_offset = completed_before

        def _cumulative_progress(update: DownloadProgress, base: int = file_offset) -> None:
            if on_progress is None:
                return
            cum_total = total_bytes if total_bytes > 0 else update.total
            cum_done = base + update.completed
            rem = None
            if cum_total and update.speed > 0:
                rem = max(0.0, (cum_total - cum_done) / update.speed)
            on_progress(DownloadProgress(
                completed=cum_done,
                total=cum_total,
                speed=update.speed,
                remaining=rem if rem is not None else update.remaining,
                filename=update.filename,
                phase=update.phase,
            ))

        url = (
            f"https://huggingface.co/{repo_id}/resolve/{revision}/"
            f"{urllib.parse.quote(name)}?download=true"
        )
        download_file(
            url,
            existing,
            expected_size=row["size"],
            expected_sha256=row["sha256"],
            revision=revision,
            should_stop=should_stop,
            on_progress=_cumulative_progress if on_progress else None,
        )
        completed_before += row["size"]
    return target_dir


def _safe_relative(name: str, root: Path) -> str:
    """Depo dosya adını doğrula: hedef kökün altında kalıyorsa adı aynen döndür.

    Hugging Face manifesti uzaktan gelir; ``rfilename`` alanı ``../x``,
    ``C:/x`` ya da UNC yolu taşıyabilir. Böyle bir ad ``target_dir / name``
    ile birleştirildiğinde dosya model klasörünün dışına yazılırdı. Geçerli
    depo adları bu kalıpları hiç içermez, bu yüzden kaçış denemesi hata sayılır
    (sessizce yeniden yazmak indirme URL'ini de bozardı).
    """
    raw = str(name)
    normalized = raw.replace("\\", "/")
    if not normalized or normalized.startswith("/") or ":" in normalized.split("/")[0]:
        raise DownloadError(t("Model deposunda geçersiz dosya yolu: {raw!r}", raw=raw))
    parts = PurePosixPath(normalized).parts
    if not parts or ".." in parts:
        raise DownloadError(t("Model deposunda kök dışına çıkan dosya yolu: {raw!r}", raw=raw))
    resolved = (root / Path(*parts)).resolve()
    root_resolved = root.resolve()
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise DownloadError(t("Model deposunda kök dışına çıkan dosya yolu: {raw!r}", raw=raw))
    return raw


def _hf_manifest(repo_id: str) -> dict:
    url = f"https://huggingface.co/api/models/{repo_id}?blobs=true"
    try:
        with _open(url) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise DownloadError(t("Model deposu bulunamadı: {repo_id}", repo_id=repo_id)) from None
        if exc.code in (401, 403):
            raise DownloadError(
                t("Model deposuna erişim reddedildi ({code}): {repo}. Gerekirse HF_TOKEN ayarlayın.",
                  code=exc.code, repo=repo_id)
            ) from None
        raise DownloadError(t("Model bilgisi alınamadı ({code}): {repo}", code=exc.code, repo=repo_id)) from None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise DownloadError(
            t("Model bilgisi alınamadı: {repo_id}\n{exc}\n", repo_id=repo_id, exc=exc) +
            t("İnternet bağlantısını kontrol edin.")
        ) from exc
