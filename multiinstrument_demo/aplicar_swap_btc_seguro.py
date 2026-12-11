"""Aplica el parche BTCUSD swap_mode=5 solo si el multi_demo.py coincide con
el archivo que fue revisado. Hace copia y reemplazo atomico; NO ejecuta MT5.

Uso: python aplicar_swap_btc_seguro.py --apply
     python aplicar_swap_btc_seguro.py --check
"""
from __future__ import annotations
import argparse
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

ORIGINAL_SHA256 = "2c1afb3ff32f96bc12034d4fd44dfdcacc29cb6d37176a99774391084c247e89"
PROPOSED_SHA256 = "dfb79d1656abbf677d74b2a0cb8103a45dd59ab84c9465aac9647de6e0382bab"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--apply", action="store_true", help="Crear respaldo y aplicar el parche seguro")
    group.add_argument("--check", action="store_true", help="Comprobar sin modificar archivos")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    original_path = folder / "multi_demo.py"
    new_path = folder / "multi_demo_swap5_propuesto.py"
    backup_path = folder / "multi_demo.py.bak_antes_swap5"
    if not original_path.is_file() or not new_path.is_file():
        raise SystemExit("Faltan multi_demo.py o multi_demo_swap5_propuesto.py en esta carpeta")
    new = new_path.read_bytes()
    if digest(new) != PROPOSED_SHA256:
        raise SystemExit("El archivo de parche no coincide con la version comprobada; NO se modifica nada")
    compile(new.decode("utf-8-sig"), str(new_path), "exec")
    current = original_path.read_bytes()
    actual_hash = digest(current)
    if actual_hash == PROPOSED_SHA256:
        print("El parche ya esta instalado. Sin cambios.")
        return 0
    if actual_hash != ORIGINAL_SHA256:
        raise SystemExit(
            "El multi_demo.py local difiere del archivo analizado. NO se modifica nada. "
            f"SHA256 local: {actual_hash}. Conserva el archivo y pide una adaptacion."
        )
    if backup_path.exists() and digest(backup_path.read_bytes()) != ORIGINAL_SHA256:
        raise SystemExit("Existe un respaldo previo diferente: no se sobrescribe ni se aplica el parche")
    if args.check:
        print("Compatibilidad confirmada. No se modifico ningun archivo.")
        return 0
    if not backup_path.exists():
        shutil.copy2(original_path, backup_path)
    if digest(backup_path.read_bytes()) != ORIGINAL_SHA256:
        raise SystemExit("El respaldo no coincide con el original. Parche cancelado")
    fd, temporary = tempfile.mkstemp(prefix=".multi_demo_swap5_", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(new)
            stream.flush()
            os.fsync(stream.fileno())
        if digest(original_path.read_bytes()) != ORIGINAL_SHA256:
            raise RuntimeError("El archivo cambio durante la preparacion. Parche cancelado")
        os.replace(temporary, original_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    if digest(original_path.read_bytes()) != PROPOSED_SHA256:
        raise RuntimeError("Fallo la comprobacion posterior al reemplazo")
    print("Parche instalado y verificado. Respaldo: " + backup_path.name)
    print("No se modificaron perfiles, riesgos, latches ni se conecto a MT5.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
