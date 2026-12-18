# src/engine/network_hints.py
"""
Qué intentaba descargar un comando de un solo archivo cuando falla por falta de internet,
y cómo conseguirlo sin conexión. No se comprueba la red de antemano: se ejecuta el comando
y, si su salida es un error de red (builder.offline.is_network_error), se explica.
"""

import os
import re
from typing import List


def _tool(cmd: List[str]) -> str:
    name = os.path.basename(cmd[0]).lower()
    return re.sub(r"\.(exe|cmd|bat)$", "", name)


def _npx_package(cmd: List[str]) -> str:
    """Primer argumento de npx que no es una opción: el paquete que ejecuta."""
    for arg in cmd[1:]:
        if not arg.startswith("-"):
            return arg
    return ""


def network_hint(cmd: List[str]) -> str:
    """Explicación para un comando que ha fallado por no poder descargar algo."""
    tool = _tool(cmd)
    args = [a.lower() for a in cmd[1:]]
    head = "Sin conexión a internet: "

    if tool == "npx":
        package = _npx_package(cmd) or "el paquete"
        return (
            f"{head}npx tenía que descargar {package} porque no está instalado en el proyecto. "
            f"Con conexión, ejecuta 'npm install --save-dev {package}' en la carpeta del "
            "proyecto (o copia su node_modules/ desde otro equipo del mismo sistema)."
        )
    if tool == "pkg":
        cache = os.environ.get("PKG_CACHE_PATH") or os.path.join("~", ".pkg-cache")
        return (
            f"{head}pkg descarga la primera vez los binarios base de Node.js para cada "
            f"sistema de destino. Ejecútalo una vez con conexión o copia la carpeta {cache} "
            "desde otro equipo."
        )
    if "-m" in args and "build" in args:
        return (
            f"{head}'python -m build' crea un entorno aislado e instala setuptools y wheel "
            "desde PyPI. Si ya están instalados, añade --no-isolation."
        )
    if tool in ("pip", "pip3") or ("-m" in args and "pip" in args):
        return (
            f"{head}pip descarga de PyPI. En un equipo con conexión: "
            "'pip download -d paquetes ...'; aquí: 'pip install --no-index --find-links paquetes ...'."
        )
    if tool == "cargo":
        return (
            f"{head}cargo tiene que descargar crates. Si ya se descargaron antes, añade "
            "--offline; si no, ejecuta 'cargo vendor' en un equipo con conexión y copia vendor/."
        )
    if tool == "wasm-pack":
        return (
            f"{head}wasm-pack descarga wasm-bindgen y los crates. Instala wasm-bindgen-cli "
            "(la versión de Cargo.lock) y usa '--mode no-install -- --offline'."
        )
    if tool == "pyoxidizer":
        return (
            f"{head}PyOxidizer descarga una distribución de Python la primera vez que "
            "compila para cada sistema. Ejecútalo una vez con conexión."
        )
    if tool in ("electron-builder", "electron-packager"):
        return (
            f"{head}{tool} descarga Electron para el sistema de destino. Ejecútalo una vez con "
            "conexión o copia su caché (ELECTRON_CACHE, o ~/.cache/electron en Linux, "
            "~/Library/Caches/electron en macOS, %LOCALAPPDATA%\\electron\\Cache en Windows)."
        )
    if tool == "dotnet":
        return (
            f"{head}dotnet tiene que restaurar paquetes NuGet. Con conexión ejecuta "
            "'dotnet restore' (o copia ~/.nuget/packages) y luego añade --no-restore."
        )
    if tool == "go":
        return (
            f"{head}go tiene que descargar módulos. Con conexión ejecuta 'go mod vendor' y "
            "copia vendor/, o copia la caché de 'go env GOMODCACHE'."
        )
    if tool in ("npm", "pnpm", "yarn"):
        return (
            f"{head}{tool} tiene que descargar paquetes. Copia node_modules/ desde otro "
            "equipo del mismo sistema, o su caché, y repite con --offline."
        )
    return f"{head}'{cmd[0]}' necesitaba descargar algo y no ha podido conectarse."
