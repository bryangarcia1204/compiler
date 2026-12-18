# src/utils/platform_info.py
"""
Diferencias entre Linux, Windows y macOS en un solo sitio.

Todo lo que depende del sistema pregunta aquí (is_windows(), exe_suffix()...) en lugar de
mirar os.name o sys.platform. Las pruebas cambian _PLATFORM para simular otro sistema.
"""

import locale
import os
import shutil
import sys
from typing import Dict, List, Optional, Tuple

_PLATFORM = sys.platform


def is_windows() -> bool:
    return _PLATFORM == "win32"


def is_macos() -> bool:
    return _PLATFORM == "darwin"


def exe_suffix() -> str:
    return ".exe" if is_windows() else ""


def object_suffix() -> str:
    return ".obj" if is_windows() else ".o"


def static_lib_suffix() -> str:
    return ".lib" if is_windows() else ".a"


def python_extension_suffix() -> str:
    """Extensión de un módulo de Python compilado (.pyd en Windows, .so en el resto)."""
    return ".pyd" if is_windows() else ".so"


def python_command() -> List[str]:
    """
    Cómo lanzar Python 3 en este equipo: en Windows el lanzador 'py -3' (si está) y si no
    'python'; en Linux y macOS 'python3' antes que 'python', que puede no existir o ser
    Python 2. Si no hay ninguno, el intérprete que ejecuta este programa (salvo si es el
    ejecutable empaquetado, que no es un Python).
    """
    if is_windows():
        candidates: List[List[str]] = [["py", "-3"], ["python"], ["python3"]]
    else:
        candidates = [["python3"], ["python"]]
    for candidate in candidates:
        if shutil.which(candidate[0]):
            return list(candidate)
    if not getattr(sys, "frozen", False) and sys.executable:
        return [sys.executable]
    return list(candidates[0])


def resolve_command(cmd: List[str]) -> List[str]:
    """
    En Windows, subprocess sin shell solo encuentra .exe: npm, npx, pkg, electron-*... son
    .cmd o .bat. Se sustituye el nombre por la ruta completa que da shutil.which (que sí
    usa PATHEXT). En el resto de sistemas no cambia nada.
    """
    if not cmd or not is_windows():
        return list(cmd)
    name = cmd[0]
    if os.path.dirname(name) or os.path.splitext(name)[1]:
        return list(cmd)
    found = shutil.which(name)
    if found and os.path.splitext(found)[1].lower() in (".cmd", ".bat"):
        return [found, *cmd[1:]]
    return list(cmd)


def split_env_prefix(cmd: List[str]) -> Tuple[List[str], Dict[str, str]]:
    """
    Separa el prefijo ["env", "CLAVE=valor", ...] que usan las estrategias para pasar
    variables de entorno, de modo que se apliquen sin depender del programa 'env' (que no
    existe en Windows).
    """
    if not cmd or cmd[0] != "env":
        return list(cmd), {}
    env: Dict[str, str] = {}
    i = 1
    while i < len(cmd) and "=" in cmd[i] and not cmd[i].startswith("-"):
        key, value = cmd[i].split("=", 1)
        env[key] = value
        i += 1
    return list(cmd[i:]), env


def decode_output(data: Optional[bytes]) -> str:
    """
    Texto de la salida de un programa. Los compiladores escriben en UTF-8 casi siempre,
    pero en Windows algunos usan la página de códigos de la consola: si no es UTF-8 válido
    se usa la codificación del sistema y lo que no se pueda leer se sustituye.
    """
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    encoding = "oem" if is_windows() and sys.platform == "win32" else None
    encoding = encoding or locale.getpreferredencoding(False) or "latin-1"
    try:
        return data.decode(encoding, errors="replace")
    except LookupError:
        return data.decode("latin-1", errors="replace")


def pyinstaller_command() -> List[str]:
    """'pyinstaller' si está en el PATH; si no, el módulo con el Python del sistema."""
    if shutil.which("pyinstaller"):
        return ["pyinstaller"]
    return [*python_command(), "-m", "PyInstaller"]
