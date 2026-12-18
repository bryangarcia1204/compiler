import os
from abc import ABC, abstractmethod
from typing import Any, List, Optional, Tuple

from ..utils import platform_info

SHARED_TYPES = ("dll", "so", "dylib", "pyd")
EXE_TYPES = ("exe", "bin", "go-bin", "rust-bin", "cargo-release")


def static_library_paths(out: str) -> Tuple[str, str]:
    """Devuelve (objeto, librería) para generar una librería estática a partir de `out`."""
    root, ext = os.path.splitext(out)
    if ext.lower() in (".a", ".lib"):
        lib = out
    else:
        root = out
        lib = out + platform_info.static_lib_suffix()
    return root + platform_info.object_suffix(), lib


def native_output_path(out: str, output_type: str) -> str:
    """
    Nombre del archivo que genera un compilador nativo para `output_type` en este sistema:
    .exe en Windows, .so/.pyd para módulos de Python, .o/.obj para objetos...
    """
    if output_type in EXE_TYPES or not output_type:
        suffix = platform_info.exe_suffix()
        return out if not suffix or out.lower().endswith(suffix) else out + suffix
    if output_type in ("dll", "so", "dylib"):
        ext = "." + output_type
        return out if out.endswith(ext) else out + ext
    if output_type == "pyd":
        ext = platform_info.python_extension_suffix()
        return out if out.endswith(ext) else out + ext
    if output_type in ("obj", "o"):
        return out + platform_info.object_suffix()
    return out


class CompilerStrategy(ABC):
    """
    Clase base para todas las estrategias de compilación.
    """

    @property
    @abstractmethod
    def tool_name(self) -> str:
        """Nombre de la herramienta (ej: 'gcc')."""

    @property
    @abstractmethod
    def supported_extensions(self) -> List[str]:
        """Extensiones de archivo que soporta (ej: ['.c'])."""

    # src/compilers/base.py
    @abstractmethod
    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",  # <-- NUEVO
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        """
        Construye el comando de compilación/ejecución.

        Returns:
            Tupla (cmd, cwd, post_actions)
        """

    def build_package_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        target: str = "native",  # <-- NUEVO
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        """
        (Opcional) Construye el comando para empaquetar.
        Por defecto, usa build_command con output_type='exe'.
        """
        return self.build_command(file_path, output_path, extra_args, "exe", False, target)

    def generate_config_files(self, project_info: dict, target: str = "native") -> dict:
        """
        Genera archivos de configuración adicionales para el target específico.
        Por defecto retorna dict vacío.
        Los plugins pueden sobrescribir este método.
        """
        return {}
