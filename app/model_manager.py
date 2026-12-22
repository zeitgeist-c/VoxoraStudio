"""Model yöneticisi — indirilebilir motorların kurulum durumu.

Bir motorun kullanılabilir olması iki parçaya bağlıdır:

1. **çalışma zamanı** (``.vxp``): Python kütüphaneleri, ``engines/<motor>``
   altına kurulur ve ``sys.path``e eklenir.
2. **ağırlıklar**: Hugging Face'ten ``models/<motor>`` altına iner.

İkisi ayrı tutulur çünkü güncelleme sırasında kütüphane değişir ama 3 GB'lık
ağırlık yeniden inmez (ya da tersi). Kullanıcıya ise tek bir "kurulu / kurulu
değil" durumu gösterilir.

Bu modül arayüz bilmez: ilerleme ve iptal çağrılabilir olarak dışarıdan verilir,
böylece hem GUI hem komut satırı aynı yolu kullanır.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app import downloader, engine_pack, engines as engine_registry
from app.operations import discard, discard_tree, staging_dir
from i18n import t

log = logging.getLogger(__name__)

__all__ = [
    "EngineState",
    "LOCAL_ENGINE",
    "pins",
    "urls_for",
    "state_for",
    "install_engine",
    "remove_engine",
    "weights_dir",
    "runtime_installed",
    "stt_weights_dir",
    "stt_state_for",
    "install_stt_engine",
    "remove_stt_engine",
    "custom_model_paths",
    "linked_path",
    "is_linked",
    "link_local_model",
    "unlink_local_model",
]

#: engine whose files ship in the package (no download needed).
LOCAL_ENGINE = "ema"

MANIFEST_NAME = "engine_packs.json"


def _manifest_path() -> Path:
    """Pin dosyası: donmuş pakette ``_internal/assets``, kaynakta ``assets``."""
    from app import paths as app_paths

    bundled = app_paths.package_root() / "assets" / MANIFEST_NAME
    if bundled.is_file():
        return bundled
    # Development: repo root/assets
    return Path(__file__).resolve().parent.parent / "assets" / MANIFEST_NAME


def pins() -> dict:
    """Sürüm pinleri (yoksa boş sözlük — arayüz "henüz yayınlanmadı" der)."""
    try:
        return json.loads(_manifest_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.warning("Motor paketi pin dosyası okunamadı: %s", _manifest_path())
        return {}


def _pin_for(engine: str) -> dict:
    return (pins().get("engines") or {}).get(engine) or {}


def _runtime_engine_key(engine: str) -> str:
    """Return the engine folder key holding the runtime (supports shared runtimes)."""
    runtime = _pin_for(engine).get("runtime") or {}
    shared = str(runtime.get("shared_engine") or "").strip()
    return shared or engine


def _pip_packages_for(engine: str) -> list[str]:
    runtime = _pin_for(engine).get("runtime") or {}
    raw = runtime.get("pip_packages") or []
    return [str(pkg).strip() for pkg in raw if str(pkg).strip()]


def _import_check_for(engine: str) -> str:
    runtime = _pin_for(engine).get("runtime") or {}
    return str(runtime.get("import_check") or "").strip()


def urls_for(engine: str) -> tuple[str, str]:
    """(runtime paket URL'i, ağırlık deposu kimliği).

    Paket henüz yayınlanmadıysa URL boş döner; arayüz bunu "henüz hazır değil"
    olarak gösterir, indirmeye kalkışmaz.
    """
    data = pins()
    entry = _pin_for(engine)
    runtime = entry.get("runtime") or {}
    file_name = str(runtime.get("file") or "")
    repo = str(data.get("release_repo") or "")
    tag = str(data.get("tag") or "")
    url = ""
    if file_name and repo and tag:
        url = f"https://github.com/{repo}/releases/download/{tag}/{file_name}"
    weights = str((entry.get("weights") or {}).get("repo_id") or "")
    return url, weights


def custom_model_paths() -> dict[str, dict[str, str]]:
    """Return user-linked external model directories from settings.json."""
    import app_state

    settings = app_state.load_settings()
    raw = settings.get("custom_model_paths")
    result: dict[str, dict[str, str]] = {"tts": {}, "stt": {}}
    if isinstance(raw, dict):
        for cat in ("tts", "stt"):
            sub = raw.get(cat)
            if isinstance(sub, dict):
                result[cat] = {str(k): str(v) for k, v in sub.items() if v}
    return result


def linked_path(category: str, engine_key: str) -> Path | None:
    """Return validated external model path if linked and still present on disk."""
    from app import model_scanner

    cat = (category or "").strip().lower()
    raw = custom_model_paths().get(cat, {}).get(engine_key, "")
    if not raw:
        return None
    candidate = Path(raw)
    if candidate.is_dir() and model_scanner.matches_model_dir(cat, engine_key, candidate):
        return candidate
    return None


def is_linked(category: str, engine_key: str) -> bool:
    """Return True when an engine is configured to use a linked external folder."""
    cat = (category or "").strip().lower()
    return bool(custom_model_paths().get(cat, {}).get(engine_key, ""))


def link_local_model(category: str, engine_key: str, folder: Path | str) -> Path:
    """Validate and save a local external folder as the weight path for an engine."""
    import app_state
    from app import model_scanner

    cat = (category or "").strip().lower()
    if cat not in ("tts", "stt"):
        raise ValueError(f"Unsupported model category: {category!r}")
    resolved = Path(folder).resolve()
    if not model_scanner.matches_model_dir(cat, engine_key, resolved):
        raise ValueError(
            t("Seçilen klasör bu model için beklenen dosyaları içermiyor: {path}", path=str(resolved))
        )
    settings = app_state.load_settings()
    mapping = settings.get("custom_model_paths")
    if not isinstance(mapping, dict):
        mapping = {}
    cat_map = mapping.get(cat)
    if not isinstance(cat_map, dict):
        cat_map = {}
    cat_map[engine_key] = str(resolved)
    mapping[cat] = cat_map
    settings["custom_model_paths"] = mapping
    app_state.save_settings(settings)
    log.info("Yerel model bağlandı (%s/%s): %s", cat, engine_key, resolved)
    return resolved


def unlink_local_model(category: str, engine_key: str) -> None:
    """Remove a linked external folder entry without touching files on disk."""
    import app_state

    cat = (category or "").strip().lower()
    settings = app_state.load_settings()
    mapping = settings.get("custom_model_paths")
    if not isinstance(mapping, dict):
        return
    cat_map = mapping.get(cat)
    if not isinstance(cat_map, dict) or engine_key not in cat_map:
        return
    cat_map.pop(engine_key, None)
    mapping[cat] = cat_map
    settings["custom_model_paths"] = mapping
    app_state.save_settings(settings)
    log.info("Yerel model bağlantısı kaldırıldı (%s/%s)", cat, engine_key)


def weights_dir(engine: str) -> Path:
    """Ağırlık klasörü: pakette gelen motor için paket içi, bağlıysa dış yol, diğerleri kullanıcıda."""
    from app import paths as app_paths

    if engine == LOCAL_ENGINE:
        bundled = app_paths.bundled_models_dir() / "ema-onnx"
        if bundled.is_dir():
            return bundled
    linked = linked_path("tts", engine)
    if linked is not None:
        return linked
    return app_paths.models_dir() / engine


def runtime_installed(engine: str) -> bool:
    """Motor çalışma zamanı kurulu mu? (Pakette gelen motor her zaman hazır.)"""
    if engine == LOCAL_ENGINE:
        return True
    rt_key = _runtime_engine_key(engine)
    expected = str((_pin_for(engine).get("runtime") or {}).get("version") or "")
    if engine_pack.is_installed(rt_key) and (
        not expected or engine_pack.installed_version(rt_key) == expected
    ):
        return True
    import_name = _import_check_for(engine)
    if import_name:
        try:
            if importlib.util.find_spec(import_name) is not None:
                return True
        except (ImportError, ValueError):
            pass
    return False


def _weights_ready(engine: str) -> bool:
    entry = _pin_for(engine)
    wanted = (entry.get("weights") or {}).get("files") or []
    if not wanted:
        return False
    root = weights_dir(engine)
    return all((root / name).is_file() for name in wanted)


@dataclass(frozen=True)
class EngineState:
    """Bir motorun bu bilgisayardaki durumu (arayüz bunu okur)."""

    engine: str
    label: str
    bundled: bool
    runtime_ok: bool
    weights_ok: bool
    size_label: str
    download_available: bool
    detail: str = ""
    linked_path: str = ""

    @property
    def installed(self) -> bool:
        """Motor kullanıma hazır mı."""
        return self.runtime_ok and self.weights_ok

    @property
    def partial(self) -> bool:
        """Yarım kurulum: bir parça var, öteki yok."""
        return (self.runtime_ok or self.weights_ok) and not self.installed

    def status_text(self) -> str:
        if self.bundled:
            return t("Kurulu (programla gelir)")
        if self.installed:
            return t("Kurulu")
        if self.partial:
            missing = t("ağırlıklar") if self.runtime_ok else t("motor dosyaları")
            return t("Yarım kurulum — {missing} eksik", missing=missing)
        if not self.download_available:
            return t("Henüz yayınlanmadı")
        return t("İndirilmedi")


def state_for(engine: str) -> EngineState:
    """Tek motorun durumunu ölç (ağa çıkmaz)."""
    spec = engine_registry.spec(engine)
    runtime_ok = runtime_installed(engine)
    weights_ok = _weights_ready(engine) if engine != LOCAL_ENGINE else runtime_ok
    url, weights_repo = urls_for(engine)
    has_pip = bool(_pip_packages_for(engine))
    available = bool((url or has_pip) and weights_repo) or spec.bundled
    detail = ""
    if not spec.bundled and not (url or has_pip):
        detail = (
            "Motor paketi bu sürümde henüz yayınlanmadı; "
            "yayınlandığında buradan indirilebilir."
        )
    elif spec.notice:
        detail = spec.notice
    ext_path = linked_path("tts", spec.key)
    return EngineState(
        engine=spec.key,
        label=spec.label,
        bundled=spec.bundled,
        runtime_ok=runtime_ok,
        weights_ok=weights_ok,
        size_label=spec.size_label(),
        download_available=available,
        detail=detail,
        linked_path=str(ext_path) if ext_path is not None else "",
    )


def _replace_dir_with_retry(
    src: Path,
    dst: Path,
    *,
    attempts: int = 6,
    delay: float = 0.5,
) -> None:
    """Replace ``dst`` with ``src``, retrying transient Windows file locks."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            log.warning(
                "Klasör taşınırken geçici kilit (%d/%d): %s -> %s",
                attempt + 1, attempts, src, dst,
            )
            time.sleep(delay)


def _find_pip_python(*, require_voxcpm_abi: bool = False) -> tuple[list[str], tuple[int, int]] | None:
    """Locate a Python interpreter with ``pip`` suitable for installing engine runtimes.

    In source runs, uses ``sys.executable``. In packaged (.exe) runs, probes
    standard Windows Python installations (preferring the bundled minor version,
    then 3.11, 3.12, 3.10).
    """
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    def _probe(cmd: list[str]) -> tuple[int, int] | None:
        try:
            proc = subprocess.run(
                [
                    *cmd,
                    "-c",
                    "import sys, pip; print(f'{sys.version_info[0]}.{sys.version_info[1]}')",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=creationflags,
            )
            if proc.returncode != 0:
                return None
            parts = (proc.stdout or "").strip().splitlines()[-1].split(".")
            if len(parts) < 2:
                return None
            return (int(parts[0]), int(parts[1]))
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            return None

    def _abi_ok(ver: tuple[int, int]) -> bool:
        return ((3, 10) <= ver < (3, 13)) if require_voxcpm_abi else (ver >= (3, 10))

    if not getattr(sys, "frozen", False):
        ver = sys.version_info[:2]
        if not _abi_ok(ver):
            return None
        return ([sys.executable], ver)

    preferred_versions: list[tuple[int, int]] = []
    running_ver = sys.version_info[:2]
    if _abi_ok(running_ver):
        preferred_versions.append(running_ver)
    for ver in ((3, 11), (3, 12), (3, 10)):
        if ver not in preferred_versions:
            preferred_versions.append(ver)

    candidates: list[list[str]] = []
    if shutil.which("py"):
        candidates.extend(["py", f"-{maj}.{min_}"] for maj, min_ in preferred_versions)
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        for maj, min_ in preferred_versions:
            exe = Path(local_app) / "Programs" / "Python" / f"Python{maj}{min_}" / "python.exe"
            if exe.is_file():
                candidates.append([str(exe)])
    for maj, min_ in preferred_versions:
        exe = Path(f"C:/Python{maj}{min_}/python.exe")
        if exe.is_file():
            candidates.append([str(exe)])
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found:
            candidates.append([found])

    seen: set[tuple[str, ...]] = set()
    for cmd in candidates:
        key = tuple(c.lower() for c in cmd)
        if key in seen:
            continue
        seen.add(key)
        ver = _probe(cmd)
        if ver is not None and _abi_ok(ver):
            return (cmd, ver)
    return None


def _install_pip_runtime(
    rt_key: str,
    packages: list[str],
    *,
    version: str,
    on_progress=None,
    should_stop=None,
) -> None:
    """Install engine Python dependencies into an isolated staging site-packages folder."""
    is_voxcpm = any(pkg.lower().startswith("voxcpm") for pkg in packages)
    found = _find_pip_python(require_voxcpm_abi=is_voxcpm)
    if found is None:
        if getattr(sys, "frozen", False):
            raise downloader.DownloadError(
                t(
                    "Paketli sürümde bu motorun kütüphanelerini kurmak için bilgisayarda "
                    "pip içeren Python 3.10–3.12 (önerilen: 3.11) bulunmalıdır."
                )
            )
        ver = sys.version_info[:2]
        raise downloader.DownloadError(
            t(
                "VoxCPM2 için Python 3.10–3.12 gerekir (mevcut sürüm: {v}).",
                v=f"{ver[0]}.{ver[1]}",
            )
        )
    py_cmd, py_ver = found
    if not packages:
        raise downloader.DownloadError(t("Kurulacak motor paketi tanımlı değil."))

    target = engine_pack.engine_root(rt_key)
    target.parent.mkdir(parents=True, exist_ok=True)
    with staging_dir(prefix=f".{rt_key}-", parent=target.parent) as staging:
        packages_dir = staging / "site-packages"
        packages_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            *py_cmd,
            "-m",
            "pip",
            "install",
            "--target",
            str(packages_dir),
            "--no-user",
            "--disable-pip-version-check",
            "--progress-bar",
            "off",
        ]
        try:
            from app import hardware

            if is_voxcpm and hardware.detect().cuda:
                cmd.extend(["--extra-index-url", "https://download.pytorch.org/whl/cu124"])
        except Exception:
            pass
        cmd.extend(packages)
        log.info(
            "Motor çalışma zamanı pip ile kuruluyor (%s, Python %d.%d): %s",
            rt_key, py_ver[0], py_ver[1], " ".join(packages),
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        tail_lines: deque[str] = deque(maxlen=40)
        progress_prefixes = (
            "Collecting ",
            "Downloading ",
            "Using cached ",
            "Building wheel",
            "Installing collected packages",
            "Successfully installed",
            "ERROR:",
        )

        def _drain_output() -> None:
            stream = proc.stdout
            if stream is None:
                return
            last_emit = 0.0
            try:
                for raw_line in stream:
                    line = raw_line.strip()
                    if not line:
                        continue
                    tail_lines.append(line)
                    if on_progress and any(line.startswith(p) for p in progress_prefixes):
                        now = time.monotonic()
                        if now - last_emit >= 0.25:
                            last_emit = now
                            on_progress(downloader.DownloadProgress(
                                completed=0,
                                total=0,
                                speed=0.0,
                                remaining=None,
                                filename=f"{rt_key}: {line[:90]}",
                                phase="download",
                            ))
            except (OSError, ValueError):
                pass

        reader: threading.Thread | None = None
        if proc.stdout is not None:
            reader = threading.Thread(
                target=_drain_output,
                name=f"pip-drain-{rt_key}",
                daemon=True,
            )
            reader.start()

        try:
            while proc.poll() is None:
                if should_stop is not None and should_stop():
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    if reader is not None:
                        reader.join(timeout=2)
                    raise downloader.Cancelled()
                time.sleep(0.2)
            if reader is not None:
                reader.join(timeout=5)
        finally:
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass

        if proc.returncode != 0:
            captured = list(tail_lines)
            if captured:
                log.error("pip kurulumu başarısız (%s, çıkış=%s):\n%s", rt_key, proc.returncode, "\n".join(captured))
            tail = " | ".join(captured[-4:]) if captured else f"exit code {proc.returncode}"
            raise downloader.DownloadError(
                t("Motor bağımlılıkları kurulamadı ({rt}): {err}", rt=rt_key, err=tail)
            )

        state = {
            "engine": rt_key,
            "engine_version": version or "1.0.0",
            "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "pip",
            "packages": list(packages),
        }
        (staging / "installed.json").write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        old = None
        if target.exists():
            old = target.with_name(f"{target.name}.old-{os.getpid()}")
            if old.exists():
                discard_tree(old)
            _replace_dir_with_retry(target, old)
        try:
            _replace_dir_with_retry(staging, target)
        except OSError:
            if old is not None and not target.exists():
                _replace_dir_with_retry(old, target)
            raise
        if old is not None:
            discard_tree(old)
    if on_progress:
        on_progress(downloader.DownloadProgress(
            completed=1, total=1, speed=0.0, remaining=0.0,
            filename=f"{rt_key} motoru hazır", phase="verifying",
        ))


def install_engine(
    engine: str,
    *,
    on_progress=None,
    should_stop=None,
) -> EngineState:
    """Motoru indir ve kur: önce çalışma zamanı paketi, sonra ağırlıklar.

    Sıra önemli: ağırlıklar 3-5 GB, kütüphane ~400 MB. Kütüphane önce inerse
    kullanıcı daha erken geri bildirim görür ve bozuk bir pakette ağırlık boşa
    indirilmemiş olur.

    Herhangi bir adım iptal edilir ya da başarısız olursa yarım kalan dosyalar
    korunur (``.part``); yeniden çağrıldığında kaldığı yerden devam eder.
    """
    spec = engine_registry.spec(engine)
    if spec.bundled:
        return state_for(engine)
    if spec.requires_cuda:
        from app import hardware

        usable, reason = engine_registry.availability(spec, cuda=hardware.detect().cuda)
        if not usable:
            raise downloader.DownloadError(reason)
    url, weights_repo = urls_for(engine)
    pip_packages = _pip_packages_for(engine)
    has_pip = bool(pip_packages)
    if not (url or has_pip) or not weights_repo:
        raise downloader.DownloadError(
            f"{spec.label} motoru bu sürümde henüz yayınlanmadı."
        )
    entry = _pin_for(engine)
    runtime = entry.get("runtime") or {}
    weights = entry.get("weights") or {}
    rt_key = _runtime_engine_key(engine)

    def announce(phase: str, done: int = 0, total: int = 0):
        if on_progress:
            on_progress(downloader.DownloadProgress(
                completed=done, total=total, speed=0.0, remaining=None,
                filename=phase, phase="download",
            ))

    # 1) Runtime package (.vxp archive or isolated pip install)
    if not runtime_installed(engine):
        if url:
            announce(f"{spec.label} motor dosyaları indiriliyor")
            pack_path = engine_pack.engine_root(rt_key).parent / f".{rt_key}.vxp.download"
            downloader.download_file(
                url,
                pack_path,
                expected_size=int(runtime.get("size") or 0),
                expected_sha256=str(runtime.get("sha256") or ""),
                revision=str(runtime.get("file") or ""),
                should_stop=should_stop,
                on_progress=on_progress,
            )
            announce(f"{spec.label} motor dosyaları kuruluyor")
            engine_pack.install_pack(
                pack_path,
                expected_sha256=str(runtime.get("sha256") or "") or None,
            )
            discard(pack_path)
        else:
            announce(f"{spec.label} motor paketleri kuruluyor (pip)")
            _install_pip_runtime(
                rt_key,
                pip_packages,
                version=str(runtime.get("version") or "1.0.0"),
                on_progress=on_progress,
                should_stop=should_stop,
            )

    # 2) Weights
    if not _weights_ready(engine):
        announce(f"{spec.label} model ağırlıkları indiriliyor")
        downloader.download_hf_model(
            weights_repo,
            weights_dir(engine),
            allow_patterns=weights.get("files") or None,
            should_stop=should_stop,
            on_progress=on_progress,
        )

    log.info("%s motoru kuruldu", spec.label)
    return state_for(engine)


def remove_engine(engine: str, *, remove_weights: bool = True) -> None:
    """Motoru kaldır. Ortak çalışma zamanı başka bir modelce kullanılıyorsa korunur."""
    spec = engine_registry.spec(engine)
    if spec.bundled:
        raise downloader.DownloadError(
            f"{spec.label} programla birlikte gelir ve kaldırılamaz."
        )
    rt_key = _runtime_engine_key(engine)
    shared_still_in_use = any(
        other.key != engine
        and not other.bundled
        and _runtime_engine_key(other.key) == rt_key
        and (_weights_ready(other.key) or is_linked("tts", other.key))
        for other in engine_registry.ordered()
    )
    if not shared_still_in_use:
        engine_pack.remove_engine(rt_key)
    if is_linked("tts", engine):
        unlink_local_model("tts", engine)
        return
    if remove_weights:
        import shutil

        root = weights_dir(engine)
        if root.is_dir():
            try:
                shutil.rmtree(root)
            except OSError:
                log.exception("Model ağırlıkları silinemedi: %s", root)


# --- STT model management ----------------------------------------------------
_STT_WEIGHT_EXTS = (".onnx", ".bin", ".safetensors", ".nemo", ".pt")


def _stt_pin_for(engine: str) -> dict:
    return (pins().get("stt_engines") or {}).get(engine) or {}


def stt_weights_dir(engine: str) -> Path:
    """Folder holding downloaded or linked STT model weights."""
    from app import paths as app_paths

    linked = linked_path("stt", engine)
    if linked is not None:
        return linked
    return app_paths.models_dir() / "stt" / engine


def _stt_weights_ready(engine: str) -> bool:
    root = stt_weights_dir(engine)
    if not root.is_dir():
        return False
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in _STT_WEIGHT_EXTS:
            return True
    return False


def stt_state_for(engine: str) -> EngineState:
    """Inspect local installation state for one STT model (offline)."""
    from app import stt_engines as stt_registry

    spec = stt_registry.spec(engine)
    pin = _stt_pin_for(spec.key)
    repo_id = str(pin.get("repo_id") or spec.repo_id or "")
    ready = _stt_weights_ready(spec.key)
    rt_ok, rt_reason = stt_registry.runtime_available(spec)
    detail = spec.notice
    if not rt_ok:
        detail = (f"{rt_reason} — " + (spec.notice or "")).strip(" —")
    if spec.gated and not ready:
        detail = (
            "Hugging Face hesap onayı (HF_TOKEN) gerektirir. "
            + (detail or "")
        ).strip()
    ext_path = linked_path("stt", spec.key)
    return EngineState(
        engine=spec.key,
        label=spec.label,
        bundled=False,
        runtime_ok=rt_ok and ready,
        weights_ok=ready,
        size_label=spec.size_label(),
        download_available=bool(repo_id),
        detail=detail,
        linked_path=str(ext_path) if ext_path is not None else "",
    )


def install_stt_engine(
    engine: str,
    *,
    on_progress=None,
    should_stop=None,
) -> EngineState:
    """Download one STT model from Hugging Face into ``models/stt/<engine>``."""
    from app import hardware, stt_engines as stt_registry

    spec = stt_registry.spec(engine)
    usable, reason = stt_registry.availability(spec, cuda=hardware.detect().cuda)
    if not usable:
        raise downloader.DownloadError(reason)
    pin = _stt_pin_for(spec.key)
    repo_id = str(pin.get("repo_id") or spec.repo_id or "")
    if not repo_id:
        raise downloader.DownloadError(f"{spec.label} için indirme kaynağı tanımlı değil.")
    patterns = pin.get("allow_patterns") or None
    if on_progress:
        on_progress(downloader.DownloadProgress(
            completed=0, total=0, speed=0.0, remaining=None,
            filename=f"{spec.label} indiriliyor", phase="connecting",
        ))
    downloader.download_hf_model(
        repo_id,
        stt_weights_dir(spec.key),
        allow_patterns=patterns,
        should_stop=should_stop,
        on_progress=on_progress,
    )
    log.info("%s STT modeli kuruldu", spec.label)
    return stt_state_for(spec.key)


def remove_stt_engine(engine: str) -> None:
    """Delete downloaded STT model weights from user data, or unlink if external."""
    if is_linked("stt", engine):
        unlink_local_model("stt", engine)
        return
    import shutil

    root = stt_weights_dir(engine)
    if root.is_dir():
        try:
            shutil.rmtree(root)
        except OSError:
            log.exception("STT model ağırlıkları silinemedi: %s", root)
            raise downloader.DownloadError(
                f"STT modeli silinemedi: {root}\nProgramı kapatıp yeniden deneyin."
            ) from None
