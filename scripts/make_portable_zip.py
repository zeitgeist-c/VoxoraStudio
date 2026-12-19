"""Build a clean, self-contained portable ZIP archive for Voxora Studio.

Usage:
    python scripts/make_portable_zip.py --version 0.8.0 \\
        --source dist/VoxoraStudio-0.8.0 \\
        --output release/VoxoraStudio-0.8.0-portable.zip
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import zipfile
from pathlib import Path

MIN_EXE_BYTES = 1_048_576
EXCLUDED_DIRS = frozenset({"data", "state", "logs", "outputs", "updates", ".venv", "__pycache__"})
EXCLUDED_FILES = frozenset({".env", ".env.local"})

PORTABLE_README_TEMPLATE = """\
Voxora Studio {version} - Portable Edition
==========================================

How to run:
1. Extract the entire folder to a writable location (e.g. Desktop, D:\\Tools, or USB drive).
2. Double-click VoxoraStudio.exe.

Self-contained storage:
- The file `portable.flag` next to VoxoraStudio.exe enables portable mode.
- All settings, history, logs, generated audio, downloaded voice models, and
  optional engine packs are stored inside the `data\\` folder next to the EXE.
- Nothing is written to %LOCALAPPDATA%\\VoxoraStudio.
- Do not delete `portable.flag` if you want to keep portable mode enabled.

Updating:
- Download the newer `VoxoraStudio-<version>-portable.zip` from GitHub Releases.
- Copy your existing `data\\` folder into the new extracted portable folder.

Note:
- The bundled EMA Lightning Turkish engine works offline with zero extra downloads.
- Optional engines (Chatterbox, VoxCPM2) can be downloaded from Settings -> Models.
"""


def _validate_source(source: Path) -> None:
    exe = source / "VoxoraStudio.exe"
    base_zip = source / "_internal" / "base_library.zip"
    ema_dir = source / "_internal" / "models" / "ema-onnx"
    if not exe.is_file():
        raise ValueError(f"Source has no VoxoraStudio.exe: {source}")
    if exe.stat().st_size < MIN_EXE_BYTES:
        raise ValueError(f"VoxoraStudio.exe is smaller than {MIN_EXE_BYTES} bytes: {exe}")
    if not base_zip.is_file():
        raise ValueError(f"Missing _internal/base_library.zip: {base_zip}")
    if not ema_dir.is_dir():
        raise ValueError(f"Missing bundled EMA ONNX model dir: {ema_dir}")


def _is_excluded(rel_path: Path) -> bool:
    for part in rel_path.parts[:-1]:
        if part.lower() in EXCLUDED_DIRS:
            return True
    name = rel_path.name.lower()
    if name in EXCLUDED_FILES:
        return True
    if name.endswith((".pyc", ".pyo")):
        return True
    return False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_portable_zip(version: str, source: Path, output: Path) -> tuple[Path, Path, str]:
    source = source.resolve()
    output = output.resolve()
    _validate_source(source)

    root_name = f"VoxoraStudio-{version}-portable"
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp_output = output.with_suffix(output.suffix + ".tmp")

    with zipfile.ZipFile(tmp_output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        # Write marker and English README at the portable root.
        archive.writestr(f"{root_name}/portable.flag", "portable=1\n")
        archive.writestr(
            f"{root_name}/PORTABLE-README.txt",
            PORTABLE_README_TEMPLATE.format(version=version),
        )
        for item in sorted(source.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(source)
            if _is_excluded(rel):
                continue
            if rel.name.lower() in {"portable.flag", "portable-readme.txt"}:
                continue
            archive.write(item, arcname=f"{root_name}/{rel.as_posix()}")

    tmp_output.replace(output)
    digest = _sha256_file(output)
    sha_file = output.with_name(output.name + ".sha256")
    sha_file.write_text(f"{digest}  {output.name}\n", encoding="utf-8")
    return output, sha_file, digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Voxora Studio portable ZIP package.")
    parser.add_argument("--version", required=True, help="App version string (e.g. 0.8.0).")
    parser.add_argument("--source", required=True, type=Path, help="PyInstaller onedir folder.")
    parser.add_argument("--output", required=True, type=Path, help="Destination ZIP path.")
    args = parser.parse_args(argv)

    zip_path, sha_path, digest = build_portable_zip(args.version, args.source, args.output)
    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"[OK] Portable ZIP: {zip_path}  ({size_mb:.1f} MB)")
    print(f"[OK] SHA256 file : {sha_path}")
    print(f"SHA256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
