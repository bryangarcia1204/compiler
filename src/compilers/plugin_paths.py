# src/compilers/plugin_paths.py
"""
Dónde están los plugins.

- Incluidos: src/compilers/plugins/, dentro del programa. En el ejecutable de PyInstaller
  es una carpeta temporal y en una instalación del sistema no se puede escribir en ella,
  así que ahí no se instala nada.
- Del usuario: <carpeta de configuración>/plugins (~/.config/compilador/plugins, o
  %APPDATA%\\compilador\\plugins en Windows). Ahí van los que se instalan o se crean.

La carpeta del usuario se añade AL FINAL de src.compilers.plugins.__path__: si un plugin del
usuario se llama como uno incluido, se carga el incluido. Los que instaló una versión
anterior dentro de la carpeta incluida siguen cargándose desde allí; no se mueve ni se
borra nada.
"""

from pathlib import Path
from typing import List, MutableSequence

BUNDLED_DIR = Path(__file__).parent / "plugins"

# Plugins que trae el programa: no se pueden instalar encima ni desinstalar
BUNDLED_IDS = frozenset(
    {
        "clang",
        "electron_builder",
        "electron_packager",
        "emcc",
        "pkg",
        "pyinstaller",
        "pyoxidizer",
        "python_build",
        "wasm_pack",
    }
)


def user_plugins_dir() -> Path:
    from ..config.config_manager import CONFIG_DIR

    return Path(CONFIG_DIR) / "plugins"


def plugin_dirs() -> List[Path]:
    """Carpetas de plugins en orden de prioridad (la incluida primero)."""
    return [BUNDLED_DIR, user_plugins_dir()]


def is_bundled(plugin_id: str) -> bool:
    return plugin_id in BUNDLED_IDS


def add_user_dir(package_path: MutableSequence[str]) -> None:
    """Añade la carpeta del usuario al final del __path__ del paquete, si existe."""
    user_dir = user_plugins_dir()
    if user_dir.is_dir() and str(user_dir) not in package_path:
        package_path.append(str(user_dir))


def find_plugin_file(plugin_id: str) -> Path:
    """Archivo del plugin en la primera carpeta que lo tenga (o el de la del usuario)."""
    for folder in plugin_dirs():
        candidate = folder / f"{plugin_id}.py"
        if candidate.is_file():
            return candidate
    return user_plugins_dir() / f"{plugin_id}.py"
