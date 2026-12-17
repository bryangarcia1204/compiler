"""Utilidades para escribir archivos sin perder el contenido anterior."""

import os
import shutil
from typing import Optional


def write_with_backup(filepath: str, content: str) -> Optional[str]:
    """
    Escribe `content` en `filepath`. Si el archivo ya existía con otro contenido,
    guarda antes una copia .bak (sin pisar copias previas).

    Returns:
        Ruta de la copia creada, o None si no hizo falta.
    """
    backup = None
    if os.path.exists(filepath):
        with open(filepath, "rb") as f:
            changed = f.read() != content.encode("utf-8")
        if changed:
            backup = f"{filepath}.bak"
            n = 1
            while os.path.exists(backup):
                backup = f"{filepath}.bak{n}"
                n += 1
            shutil.copy2(filepath, backup)

    parent = os.path.dirname(filepath)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(filepath, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    return backup
