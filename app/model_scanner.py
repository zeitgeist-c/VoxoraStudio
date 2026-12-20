"""Discover locally downloaded TTS/STT models across the entire PC without re-downloading.

Features:
- Automatic Windows drive enumeration (fixed + removable drives via kernel32)
- Smart OS/browser/venv pruning while keeping ``AppData\\Local`` AI apps searchable
- Fast anchor-file pre-check from ``os.scandir`` (minimal disk I/O)
- Content-based architectural fingerprinting so renamed folders are still recognized
- Two-phase parallel scan: instant priority roots first, then full-PC multi-drive sweep
- Live streaming callback (``on_found``) and throttled progress reporting
"""
from __future__ import annotations

import concurrent.futures
import ctypes
import inspect
import json
import logging
import os
import string
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from app import engines as engine_registry
from app import paths as app_paths
from app import stt_engines as stt_registry

log = logging.getLogger(__name__)

__all__ = [
    "DiscoveredModel",
    "list_pc_drives",
    "priority_search_roots",
    "default_search_roots",
    "matches_model_dir",
    "scan_for_models",
]

# True OS/build/browser junk directory names that never contain user ML model weights.
# NOTE: "appdata" is intentionally NOT skipped so Windows AI apps inside
# AppData\Local / AppData\Roaming are discovered automatically.
_SKIP_DIR_NAMES = frozenset({
    "windows",
    "winsxs",
    "$recycle.bin",
    "system volume information",
    "recovery",
    "msocache",
    "perflogs",
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "site-packages",
    "blobs",
    "refs",
    "crashdumps",
    "code cache",
    "gpucache",
    "shader cache",
    "cachestorage",
})

# Lowercased backslash/slash-normalized subpath fragments to skip on Windows.
_SKIP_SUBPATHS = (
    "program files/windowsapps",
    "programdata/microsoft",
    "appdata/local/temp",
    "appdata/local/microsoft",
    "appdata/local/packages",
    "appdata/local/google/chrome",
    "appdata/local/mozilla",
    "appdata/local/crashdumps",
    "appdata/local/nvidia",
    "appdata/local/amd",
    "appdata/local/intel",
)

# Common AI/model folders probed first during Phase 1 for instant results.
_DRIVE_PRIORITY_NAMES = (
    "AI",
    "Models",
    "models",
    "HuggingFace",
    "Pinokio",
    "ComfyUI",
    "LMStudio",
    "Ollama",
    "Whisper",
    "Projeler",
    "Downloads",
)

_ANCHOR_FILES = frozenset({
    "model.bin",
    "config.json",
    "ve.pt",
    "s3gen_v3.pt",
    "s3gen_v3.safetensors",
    "s3gen.pt",
    "t3_mtl23ls_v3.safetensors",
    "t3_23lang.safetensors",
    "t3_cfg.safetensors",
    "audiovae.pth",
    "model.safetensors",
    "model.onnx",
    "model-plain.onnx",
    "encoder.int8.onnx",
    "encoder.onnx",
    "conv_frontend.onnx",
    "tokens.txt",
    "conds.pt",
})

_TTS_KEYS = ("chatterbox", "voxcpm2")


@dataclass(frozen=True)
class DiscoveredModel:
    """A locally discovered model directory matching a Voxora Studio engine."""

    category: str  # "tts" | "stt"
    engine_key: str
    label: str
    path: Path
    size_bytes: int
    already_linked: bool = False


def list_pc_drives() -> list[tuple[Path, str]]:
    """Return all available local drives as ``(Path, kind)`` where kind is ``'fixed'`` or ``'removable'``."""
    if os.name != "nt":
        home = Path.home()
        return [(home, "fixed")] if home.is_dir() else []

    drives: list[tuple[Path, str]] = []
    try:
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for idx, letter in enumerate(string.ascii_uppercase):
            if not (bitmask & (1 << idx)):
                continue
            root_str = f"{letter}:\\"
            dtype = ctypes.windll.kernel32.GetDriveTypeW(root_str)
            # 3 = DRIVE_FIXED, 2 = DRIVE_REMOVABLE
            if dtype in (2, 3):
                root = Path(root_str)
                try:
                    if root.is_dir():
                        drives.append((root, "fixed" if dtype == 3 else "removable"))
                except OSError:
                    continue
    except Exception:
        log.exception("Windows diskleri listelenemedi")
    if not drives:
        home = Path.home()
        if home.is_dir():
            drives.append((home, "fixed"))
    return drives


def _read_json_dict(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _config_text(data: dict) -> str:
    if not data:
        return ""
    parts = [
        str(data.get("model_type") or ""),
        str(data.get("architectures") or ""),
        str(data.get("_name_or_path") or ""),
        str(data.get("name") or ""),
        str(data.get("model_name") or ""),
    ]
    return " ".join(parts).lower()


def _path_hint(path: Path) -> str:
    # Preserve repo hint for HF cache paths like models--org--repo/snapshots/<sha>
    return " ".join(p.lower() for p in path.parts[-4:])


def _has_ext(path: Path, exts: tuple[str, ...]) -> list[Path]:
    try:
        return [
            p for p in path.iterdir()
            if p.is_file() and p.suffix.lower() in exts
        ]
    except OSError:
        return []


def _has_anchor_file(file_names: set[str]) -> bool:
    if not file_names:
        return False
    if file_names & _ANCHOR_FILES:
        return True
    for name in file_names:
        if name.endswith((".nemo", ".safetensors")):
            return True
    return False


def _is_whisper_turbo_signature(root: Path, cfg: dict, hint: str, cfg_hint: str) -> bool:
    model_bin = root / "model.bin"
    if not model_bin.is_file() or not cfg:
        return False
    has_tok = (root / "tokenizer.json").is_file() or (root / "vocabulary.json").is_file()
    if not has_tok:
        return False

    combined = f"{hint} {cfg_hint}"
    if "whisper" in combined and any(tok in combined for tok in ("turbo", "v3-turbo", "v3_turbo")):
        return True

    # Architectural fingerprint #1: Whisper large-v3-turbo uses 128 mel bins and ONLY 4 decoder layers
    # (so every alignment head's layer index is <= 3), even inside an arbitrarily renamed folder.
    pre_cfg = _read_json_dict(root / "preprocessor_config.json")
    n_mels = cfg.get("num_mel_bins") or cfg.get("n_mels") or pre_cfg.get("feature_size")
    has_128_mels = (n_mels == 128)
    align_heads = cfg.get("alignment_heads")
    if isinstance(align_heads, list) and align_heads and has_128_mels:
        try:
            max_layer = max(int(pair[0]) for pair in align_heads if isinstance(pair, (list, tuple)) and len(pair) >= 2)
            if max_layer <= 3:
                return True
        except (TypeError, ValueError):
            pass

    # Architectural fingerprint #2: CTranslate2 Whisper turbo file size band + 128 mel bins + suppress_ids.
    if has_128_mels and "suppress_ids" in cfg:
        try:
            size = model_bin.stat().st_size
            if 500 * 1024 * 1024 <= size <= 2100 * 1024 * 1024:
                return True
        except OSError:
            pass

    return False


def matches_model_dir(category: str, engine_key: str, path: Path) -> bool:
    """Return True if ``path`` contains the expected files or architectural fingerprint for the model."""
    root = Path(path)
    if not root.is_dir():
        return False

    cat = (category or "").strip().lower()
    if cat == "tts":
        if engine_key == "chatterbox":
            has_ve = (root / "ve.pt").is_file()
            has_t3 = any(
                (root / f).is_file()
                for f in ("t3_mtl23ls_v3.safetensors", "t3_23lang.safetensors", "t3_cfg.safetensors")
            )
            has_s3 = any(
                (root / f).is_file()
                for f in ("s3gen_v3.pt", "s3gen_v3.safetensors", "s3gen.pt")
            )
            has_conds = (root / "conds.pt").is_file()
            return has_ve and has_t3 and has_s3 and has_conds
        if engine_key == "voxcpm2":
            return (
                (root / "config.json").is_file()
                and (root / "model.safetensors").is_file()
                and (root / "audiovae.pth").is_file()
            )
        return False

    if cat != "stt":
        return False

    hint = _path_hint(root)
    cfg = _read_json_dict(root / "config.json")
    cfg_hint = _config_text(cfg)
    combined = f"{hint} {cfg_hint}"

    if engine_key == "whisper_turbo":
        return _is_whisper_turbo_signature(root, cfg, hint, cfg_hint)

    if engine_key == "balbal_v2":
        if "manas" in combined:
            return False
        has_onnx = any(
            (root / rel).is_file()
            for rel in ("onnx/model-plain.onnx", "onnx/model.onnx", "model-plain.onnx", "model.onnx")
        )
        if not has_onnx:
            return False
        model_meta = _config_text(_read_json_dict(root / "model.json"))
        return (
            (root / "lm" / "model.binary").is_file()
            or (root / "tokenizer" / "tokenizer.vocab").is_file()
            or (root / "tokenizer" / "tokenizer.model").is_file()
            or "balbal" in f"{combined} {model_meta}"
        )

    if engine_key == "balbal_v2_manas":
        if any(
            (root / rel).is_file()
            for rel in ("mem-efficient/onnx/model-plain.onnx", "mem-efficient/onnx/model.onnx")
        ):
            return True
        has_onnx = any(
            (root / rel).is_file()
            for rel in ("onnx/model-plain.onnx", "onnx/model.onnx", "model-plain.onnx", "model.onnx")
        )
        return has_onnx and "manas" in combined

    if engine_key in ("parakeet_v2", "parakeet_v3"):
        version_tok = "v2" if engine_key == "parakeet_v2" else "v3"
        candidates = _has_ext(root, (".nemo", ".onnx"))
        if not candidates:
            return False
        file_names = " ".join(p.name.lower() for p in candidates)
        scope = f"{combined} {file_names}"
        return "parakeet" in scope and version_tok in scope

    if engine_key == "qwen3_asr":
        has_onnx_layout = (
            (root / "conv_frontend.onnx").is_file()
            and any((root / f).is_file() for f in ("encoder.int8.onnx", "encoder.onnx"))
            and any((root / f).is_file() for f in ("decoder.int8.onnx", "decoder.onnx"))
        )
        if has_onnx_layout:
            return True
        has_weights = bool(_has_ext(root, (".safetensors",)))
        if not (has_weights and cfg):
            return False
        return any(tok in combined for tok in ("qwen3-asr", "qwen3_asr", "qwen3asr"))

    if engine_key == "cohere_transcribe":
        has_onnx_layout = (
            any((root / f).is_file() for f in ("encoder.int8.onnx", "encoder.onnx"))
            and any((root / f).is_file() for f in ("decoder.int8.onnx", "decoder.onnx"))
            and (root / "tokens.txt").is_file()
            and "cohere" in combined
        )
        if has_onnx_layout:
            return True
        has_weights = bool(_has_ext(root, (".safetensors", ".onnx")))
        if not (has_weights and cfg):
            return False
        return any(tok in combined for tok in ("cohere-transcribe", "cohere_transcribe", "cohere_asr"))

    return False


def _candidate_specs() -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for spec in engine_registry.ordered():
        if not spec.bundled and spec.key in _TTS_KEYS:
            out.append(("tts", spec.key, spec.label))
    for spec in stt_registry.ordered():
        out.append(("stt", spec.key, spec.label))
    return out


def _dir_size_bytes(root: Path) -> int:
    total = 0
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for fname in filenames:
                fp = Path(dirpath) / fname
                try:
                    if not fp.is_symlink():
                        total += fp.stat().st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def priority_search_roots(base_roots: list[Path] | None = None) -> list[Path]:
    """Return high-probability existing directories scanned first for instant hits."""
    candidates: list[Path] = []
    for env_key in ("HF_HOME", "HUGGINGFACE_HUB_CACHE"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            candidates.append(Path(raw))

    home = Path.home()
    candidates.extend([
        home / ".cache" / "huggingface" / "hub",
        home / ".cache",
        app_paths.models_dir(),
        home / "Downloads",
        home / "Desktop",
        home / "Documents",
        home / "Models",
        home / "models",
    ])

    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app))

    roots_for_hints = base_roots if base_roots is not None else [d for d, kind in list_pc_drives() if kind == "fixed"]
    for root in roots_for_hints:
        r = Path(root)
        for name in _DRIVE_PRIORITY_NAMES:
            candidates.append(r / name)

    seen: set[Path] = set()
    result: list[Path] = []
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        try:
            if not resolved.is_dir():
                continue
        except OSError:
            continue
        seen.add(resolved)
        result.append(resolved)
    return result


def default_search_roots() -> list[Path]:
    """Return all fixed drives on the PC (full-PC search by default)."""
    return [d for d, kind in list_pc_drives() if kind == "fixed"]


def _should_skip_dir(path: Path, base_root: Path) -> bool:
    name = path.name.lower()
    if name in _SKIP_DIR_NAMES:
        return True
    if name.startswith(".") and name not in (".cache", ".huggingface", ".ollama", ".lmstudio"):
        return True
    try:
        rel = path.relative_to(base_root)
    except ValueError:
        rel = path
    norm = str(rel).replace("\\", "/").lower()
    return any(sub in norm for sub in _SKIP_SUBPATHS)


def _call_progress(on_progress, count: int, path_text: str, accepts_two_args: bool) -> None:
    if on_progress is None:
        return
    try:
        if accepts_two_args:
            on_progress(count, path_text)
        else:
            on_progress(path_text)
    except Exception:
        pass


def _progress_accepts_two_args(on_progress) -> bool:
    if on_progress is None:
        return False
    try:
        sig = inspect.signature(on_progress)
        params = list(sig.parameters.values())
        if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params):
            return True
        return len(params) >= 2
    except (TypeError, ValueError):
        return True


def scan_for_models(
    roots: list[Path] | None = None,
    *,
    max_depth: int = 16,
    should_stop=None,
    on_progress=None,
    on_found=None,
) -> list[DiscoveredModel]:
    """Two-phase parallel scan for known Voxora Studio TTS/STT models across drives.

    - Phase 1 probes high-probability AI/cache folders first for instant results.
    - Phase 2 sweeps all requested ``roots`` (or every fixed drive when ``roots`` is None)
      in parallel without re-visiting directories scanned in Phase 1.
    """
    from app import model_manager

    explicit_roots = roots is not None
    search_roots = list(roots) if explicit_roots else default_search_roots()
    specs = _candidate_specs()
    current_links = model_manager.custom_model_paths()

    lock = threading.Lock()
    visited_remaining: dict[Path, int] = {}
    seen_hits: set[tuple[str, str, Path]] = set()
    found: list[DiscoveredModel] = []
    scanned_count = 0
    last_progress_ts = 0.0
    two_arg_progress = _progress_accepts_two_args(on_progress)

    def _emit_found(entry: DiscoveredModel) -> None:
        if on_found is not None:
            try:
                on_found(entry)
            except Exception:
                pass

    def _record_dir_match(current: Path, resolved: Path) -> bool:
        matched_here = False
        for cat, key, label in specs:
            if not matches_model_dir(cat, key, current):
                continue
            hit_key = (cat, key, resolved)
            with lock:
                if hit_key in seen_hits:
                    matched_here = True
                    continue
                seen_hits.add(hit_key)
            linked_raw = current_links.get(cat, {}).get(key, "")
            already = False
            if linked_raw:
                try:
                    already = Path(linked_raw).resolve() == resolved
                except OSError:
                    already = False
            entry = DiscoveredModel(
                category=cat,
                engine_key=key,
                label=label,
                path=resolved,
                size_bytes=_dir_size_bytes(resolved),
                already_linked=already,
            )
            with lock:
                found.append(entry)
            _emit_found(entry)
            matched_here = True
        return matched_here

    def _sweep_root(root_path: Path, depth_limit: int) -> None:
        nonlocal scanned_count, last_progress_ts
        try:
            base = Path(root_path).resolve()
        except OSError:
            return
        if not base.is_dir():
            return

        stack: list[tuple[Path, int]] = [(base, 0)]
        while stack:
            if should_stop is not None and should_stop():
                return
            current, depth = stack.pop()
            try:
                resolved = current.resolve()
            except OSError:
                continue
            remaining = depth_limit - depth
            with lock:
                prev_rem = visited_remaining.get(resolved, -1)
                if prev_rem >= remaining:
                    continue
                visited_remaining[resolved] = remaining
                scanned_count += 1
                count_now = scanned_count
                now = time.monotonic()
                emit_prog = (now - last_progress_ts) >= 0.12 or count_now == 1
                if emit_prog:
                    last_progress_ts = now

            if emit_prog:
                _call_progress(on_progress, count_now, str(current), two_arg_progress)

            subdirs: list[Path] = []
            file_names: set[str] = set()
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                sub = Path(entry.path)
                                if depth < depth_limit and not _should_skip_dir(sub, base):
                                    subdirs.append(sub)
                            elif entry.is_file(follow_symlinks=False):
                                file_names.add(entry.name.lower())
                        except OSError:
                            continue
            except OSError:
                continue

            matched_here = False
            if _has_anchor_file(file_names):
                matched_here = _record_dir_match(current, resolved)

            # Skip descending inside a matched model dir (unless a nested HF cache subdir exists)
            if not matched_here and subdirs:
                for sub in subdirs:
                    stack.append((sub, depth + 1))

    # Phase 1: fast priority roots whenever scanning full PC or drive roots (e.g. C:\, D:\)
    scanning_drives = (not explicit_roots) or any(len(Path(r).parts) <= 1 for r in search_roots)
    if scanning_drives:
        for proot in priority_search_roots(search_roots):
            if should_stop is not None and should_stop():
                return found
            # Keep Phase 1 snappy with depth 6; Phase 2 finishes deeper subtrees.
            _sweep_root(proot, min(6, max_depth))

    # Phase 2: parallel sweep over all roots up to full max_depth
    valid_roots: list[Path] = []
    for r in search_roots:
        try:
            rp = Path(r)
            if rp.is_dir():
                valid_roots.append(rp)
        except OSError:
            continue

    if len(valid_roots) <= 1:
        for r in valid_roots:
            _sweep_root(r, max_depth)
    else:
        workers = min(6, len(valid_roots))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_sweep_root, r, max_depth) for r in valid_roots]
            for fut in concurrent.futures.as_completed(futs):
                try:
                    fut.result()
                except Exception:
                    log.exception("Disk tarama hatası")

    _call_progress(on_progress, scanned_count, "", two_arg_progress)
    return found
