# src/compilers/plugin_check.py
"""
Comprobaciones de los plugins antes de cargarlos.

verify_plugin_directory revisa la carpeta sin importar nada; strategy_class_problem revisa
lo que exporta un módulo ya importado. Así un plugin roto se salta con un motivo claro en
lugar de impedir que se carguen los demás.
"""

import inspect
from pathlib import Path
from types import ModuleType
from typing import Any, List, Optional

from .base import CompilerStrategy


def verify_plugin_directory(directory: Path, package: bool = True) -> List[str]:
    """
    Problemas de estructura de la carpeta de plugins; lista vacía si está bien. La del
    usuario (package=False) no es un paquete: no necesita __init__.py.
    """
    if not directory.is_dir():
        return [f"No existe la carpeta de plugins: {directory}"]

    problems = []
    if package and not (directory / "__init__.py").is_file():
        problems.append(f"Falta {directory / '__init__.py'}: no se puede importar ningún plugin")

    for path in sorted(directory.iterdir()):
        if path.name.startswith(("_", ".")):
            continue
        if path.is_file() and path.suffix == ".py":
            name = path.stem
        elif path.is_dir() and (path / "__init__.py").is_file():
            name = path.name
        else:
            continue
        # Un punto en el nombre se toma como subpaquete: Python no encuentra el módulo
        if "." in name:
            problems.append(f"{path.name}: el nombre tiene un punto, así que no se cargará")
    return problems


def strategy_class_problem(strategy_class: Any) -> Optional[str]:
    """Por qué no se puede registrar `strategy_class`, o None si se puede."""
    if not inspect.isclass(strategy_class) or not issubclass(strategy_class, CompilerStrategy):
        return "STRATEGY_CLASS no es una subclase de CompilerStrategy"
    if inspect.isabstract(strategy_class):
        missing = ", ".join(sorted(strategy_class.__abstractmethods__))
        return f"{strategy_class.__name__} no implementa: {missing}"
    return None


def module_strategy_problem(module: ModuleType) -> Optional[str]:
    """Por qué el módulo no aporta una estrategia válida, o None si la aporta."""
    if not hasattr(module, "STRATEGY_CLASS"):
        return "no exporta STRATEGY_CLASS"
    return strategy_class_problem(module.STRATEGY_CLASS)
