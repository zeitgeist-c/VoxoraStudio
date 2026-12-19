"""Delta güncellemeyi yükseltilmiş yetkiyle uygulayan yardımcı.

Uygulama Program Files'ta yönetici olarak çalışmaz; delta dosyalarını oraya
yazmak için bu yardımcı ``runas`` ile başlatılır. Kurulumun dosya kopyalama
işini üstlenir; kayıt defteri ve kısayollara dokunmaz (onlar Setup'ın işi ve
sürümden bağımsızdır).

Kullanım (uygulama tarafından, ShellExecute ``runas`` ile):
    VoxoraStudio.exe --apply-delta <staged_klasör> <hedef_klasör> <sonuç_json>

Bu dosya paket içinde ``_internal/app/tools/`` altına girer; PyInstaller
``app.tools.apply_delta`` modülü olarak da çalıştırılabilir:
    python -m app.tools.apply_delta <staged> <target> <result_json>

Yardımcı, sonucu JSON olarak yazar: {"ok": true, "written": [...]} ya da
{"ok": false, "error": "..."}. Uygulama bu dosyayı bekler.
"""
from __future__ import annotations

import json
import shutil
import sys
import traceback
from pathlib import Path


def _apply(staged: Path, target: Path, manifest_path: Path) -> list[str]:
    """Hazırlanmış dosyaları hedefe taşı (manifest staged içinde)."""
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    written: list[str] = []
    for entry in payload.get("files") or []:
        name = str(entry["path"])
        relative = Path(*name.replace("\\", "/").split("/"))
        source = staged / relative
        destination = (target / relative).resolve()
        # Security: never write outside the target folder.
        target_resolved = target.resolve()
        if target_resolved not in destination.parents and destination != target_resolved:
            raise ValueError(f"hedef dışı yol: {name}")
        if not source.is_file():
            raise ValueError(f"kaynak eksik: {name}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        # A running EXE cannot delete itself (WinError 5); on the same volume re-
        # renaming is allowed. Rename the old copy to `.old`, then delete the leftover.
        stale = destination.with_name(destination.name + ".old")
        if stale.exists():
            try:
                stale.unlink()
            except OSError:
                pass
        if destination.exists():
            destination.rename(stale)
        try:
            shutil.move(str(source), str(destination))
        except OSError:
            if stale.exists() and not destination.exists():
                stale.rename(destination)
            raise
        if stale.exists():
            try:
                stale.unlink()
            except OSError:
                pass
        written.append(name)
    target_resolved = target.resolve()
    for name in payload.get("removed") or []:
        raw = str(name or "")
        norm = raw.replace("\\", "/")
        if not norm or norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
            raise ValueError(f"hedef dışı silme yolu: {name}")
        parts = norm.split("/")
        if ".." in parts:
            raise ValueError(f"hedef dışı silme yolu: {name}")
        relative = Path(*parts)
        candidate = (target / relative).resolve()
        if target_resolved not in candidate.parents:
            raise ValueError(f"hedef dışı silme yolu: {name}")
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            pass
    return written


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print("kullanım: apply_delta <staged> <target> <result_json>", file=sys.stderr)
        return 2
    staged, target, result_path = Path(argv[1]), Path(argv[2]), Path(argv[3])
    try:
        written = _apply(staged, target, staged / "manifest.json")
        result_path.write_text(
            json.dumps({"ok": True, "written": written}, ensure_ascii=False),
            encoding="utf-8")
        # never delete the staged folder HERE: the result file is inside it and the caller
        # the process has not read it yet. The caller does the cleanup (its own `finally`).
        return 0
    except Exception as exc:  # noqa: BLE001 - written to the result file
        try:
            result_path.write_text(
                json.dumps({"ok": False, "error": f"{exc}"}, ensure_ascii=False),
                encoding="utf-8")
        except OSError:
            pass
        print(traceback.format_exc(), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
