"""Discover locally downloaded TTS/STT models on disk for reuse without re-downloading."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from app import engines as engine_registry
from app import paths as app_paths
from app import stt_engines as stt_registry

log = logging.getLogger(__name__)

__all__ = [
    "DiscoveredModel",
    "default_search_roots",
    "matches_model_dir",
    "scan_for_models",
]

_SKIP_DIR_NAMES = frozenset({
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "$recycle.bin",
    "system volume information",
    "windows",
    "program files",
    "program files (x86)",
    "appdata",
    "blobs",
    "refs",
})

_TTS_REQUIRED: dict[str, tuple[str, ...]] = {
    "chatterbox": ("ve.pt", "t3_mtl23ls_v3.safetensors", "s3gen_v3.pt", "conds.pt"),
    "voxcpm2": ("config.json", "model.safetensors", "audiovae.pth"),
}


@dataclass(frozen=True)
class DiscoveredModel:
    """A locally discovered model directory matching a Voxora Studio engine."""

    category: str  # "tts" | "stt"
    engine_key: str
    label: str
    path: Path
    size_bytes: int
    already_linked: bool = False


def _read_config_text(path: Path) -> str:
    cfg = path / "config.json"
    if not cfg.is_file():
        return ""
    try:
        data = json.loads(cfg.read_text(encoding="utf-8", errors="ignore"))
        if isinstance(data, dict):
            parts = [
                str(data.get("model_type") or ""),
                str(data.get("architectures") or ""),
                str(data.get("_name_or_path") or ""),
                str(data.get("name") or ""),
            ]
            return " ".join(parts).lower()
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return ""


def _path_hint(path: Path) -> str:
    # Include up to 3 parent parts so HuggingFace cache paths like
    # models--deepdml--faster-whisper-large-v3-turbo-ct2/snapshots/<sha>
    # preserve the repo name hint.
    parts = [p.lower() for p in path.parts[-4:]]
    return " ".join(parts)


def _has_ext(path: Path, exts: tuple[str, ...]) -> list[Path]:
    try:
        return [
            p for p in path.iterdir()
            if p.is_file() and p.suffix.lower() in exts
        ]
    except OSError:
        return []


def matches_model_dir(category: str, engine_key: str, path: Path) -> bool:
    """Return True if ``path`` contains the expected files for the specified model."""
    root = Path(path)
    if not root.is_dir():
        return False

    cat = (category or "").strip().lower()
    if cat == "tts":
        required = _TTS_REQUIRED.get(engine_key)
        if not required:
            return False
        return all((root / name).is_file() for name in required)

    if cat != "stt":
        return False

    hint = _path_hint(root)
    cfg_hint = _read_config_text(root)
    combined = f"{hint} {cfg_hint}"

    if engine_key == "whisper_turbo":
        has_bin = (root / "model.bin").is_file()
        has_cfg = (root / "config.json").is_file()
        has_tok = (root / "tokenizer.json").is_file() or (root / "vocabulary.json").is_file()
        if not (has_bin and has_cfg and has_tok):
            return False
        return (
            "whisper" in combined
            and ("turbo" in combined or "v3-turbo" in combined or "v3_turbo" in combined)
        )

    if engine_key == "balbal_v2":
        if "manas" in hint:
            return False
        has_onnx = (root / "onnx" / "model.onnx").is_file() or (root / "model.onnx").is_file()
        if not has_onnx:
            return False
        return (
            (root / "lm" / "model.binary").is_file()
            or (root / "tokenizer" / "tokenizer.model").is_file()
            or "balbal-v2" in hint
            or "balbal_v2" in hint
        )

    if engine_key == "balbal_v2_manas":
        if (root / "mem-efficient" / "onnx" / "model.onnx").is_file():
            return True
        has_onnx = (root / "onnx" / "model.onnx").is_file() or (root / "model.onnx").is_file()
        return has_onnx and "manas" in hint

    if engine_key in ("parakeet_v2", "parakeet_v3"):
        version_tok = "v2" if engine_key == "parakeet_v2" else "v3"
        candidates = _has_ext(root, (".nemo", ".onnx"))
        if not candidates:
            return False
        file_names = " ".join(p.name.lower() for p in candidates)
        scope = f"{hint} {file_names}"
        return "parakeet" in scope and version_tok in scope

    if engine_key == "qwen3_asr":
        has_weights = bool(_has_ext(root, (".safetensors",)))
        has_cfg = (root / "config.json").is_file()
        if not (has_weights and has_cfg):
            return False
        return "qwen3-asr" in combined or "qwen3_asr" in combined

    if engine_key == "cohere_transcribe":
        has_weights = bool(_has_ext(root, (".safetensors", ".onnx")))
        has_cfg = (root / "config.json").is_file()
        if not (has_weights and has_cfg):
            return False
        return "cohere-transcribe" in combined or "cohere_transcribe" in combined or "cohere_asr" in combined

    return False


def _candidate_specs() -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for spec in engine_registry.ordered():
        if not spec.bundled and spec.key in _TTS_REQUIRED:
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


def default_search_roots() -> list[Path]:
    """Return common existing directories where users keep HuggingFace or local models."""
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
        home / "Models",
        home / "models",
    ])

    seen: set[Path] = set()
    roots: list[Path] = []
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        roots.append(resolved)
    return roots


def _should_skip_dirname(name: str) -> bool:
    low = name.lower()
    if low in _SKIP_DIR_NAMES:
        return True
    if low.startswith(".") and low != ".cache":
        return True
    return False


def scan_for_models(
    roots: list[Path] | None = None,
    *,
    max_depth: int = 6,
    should_stop=None,
    on_progress=None,
) -> list[DiscoveredModel]:
    """Scan ``roots`` for known Voxora Studio TTS/STT model folders.

    Handles both plain user folders and Hugging Face Hub cache directories
    (``models--<org>--<repo>/snapshots/<rev>/``).
    """
    from app import model_manager

    search_roots = list(roots) if roots is not None else default_search_roots()
    specs = _candidate_specs()
    found: list[DiscoveredModel] = []
    seen_hits: set[tuple[str, str, Path]] = set()
    visited_dirs: set[Path] = set()
    current_links = model_manager.custom_model_paths()

    for root in search_roots:
        if should_stop is not None and should_stop():
            break
        try:
            base = Path(root).resolve()
        except OSError:
            continue
        if not base.is_dir():
            continue

        # Iterative DFS to avoid deep recursion and respect max_depth cleanly.
        stack: list[tuple[Path, int]] = [(base, 0)]
        while stack:
            if should_stop is not None and should_stop():
                return found
            current, depth = stack.pop()
            try:
                resolved = current.resolve()
            except OSError:
                continue
            if resolved in visited_dirs:
                continue
            visited_dirs.add(resolved)

            if on_progress is not None:
                try:
                    on_progress(str(current))
                except Exception:
                    pass

            matched_here = False
            for cat, key, label in specs:
                if matches_model_dir(cat, key, current):
                    hit_key = (cat, key, resolved)
                    if hit_key not in seen_hits:
                        seen_hits.add(hit_key)
                        linked_raw = current_links.get(cat, {}).get(key, "")
                        already = False
                        if linked_raw:
                            try:
                                already = Path(linked_raw).resolve() == resolved
                            except OSError:
                                already = False
                        found.append(
                            DiscoveredModel(
                                category=cat,
                                engine_key=key,
                                label=label,
                                path=resolved,
                                size_bytes=_dir_size_bytes(resolved),
                                already_linked=already,
                            )
                        )
                    matched_here = True

            if matched_here or depth >= max_depth:
                continue

            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        try:
                            if not entry.is_dir(follow_symlinks=False):
                                continue
                        except OSError:
                            continue
                        if _should_skip_dirname(entry.name):
                            continue
                        stack.append((Path(entry.path), depth + 1))
            except OSError:
                continue

    return found
