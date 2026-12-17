# src/module/__init__.py
"""
Módulo C++ para detección de compiladores (opcional).
Si no está compilado, CompilerDetector usa una detección equivalente en Python.
"""

try:
    from . import cpp_module
except ImportError:
    cpp_module = None

# Sin compilar, Python importa la carpeta de fuentes como un paquete vacío
if not hasattr(cpp_module, "detect_compilers"):
    cpp_module = None

__all__ = ["cpp_module"]
