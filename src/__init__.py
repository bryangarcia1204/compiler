# src/__init__.py
"""
Compilador/Empaquetador Profesional
===================================
Aplicación de escritorio que detecta automáticamente herramientas
de compilación y empaquetado instaladas en el sistema.

Permite compilar o empaquetar archivos fuente en múltiples formatos
de salida, con soporte para Windows, Linux y macOS.
"""

import importlib

__version__ = "1.0.0"
__author__ = "Brayan M."
__email__ = "bgarciaguibert@gmail.com"
__license__ = "MIT"

_EXPORTS = {
    "CompilerDetector": ".detector.compiler_detector",
    "LanguageDetector": ".detector.language_detector",
    "CompilationEngine": ".engine.compilation_engine",
    "ErrorParser": ".utils.error_parser",
    "ArgumentSuggester": ".utils.argument_suggester",
    "OUTPUT_TYPE_MAP": ".utils.output_types",
    "Logger": ".utils.logger",
    "ProjectAnalyzer": ".proyect_editor.project_analyzer",
    "ProjectGenerator": ".proyect_editor.project_generator",
    "ProjectGeneratorDialog": ".proyect_editor.project_generator_dialog",
    "AIClient": ".utils.ai_client",
    "TemplateLoader": ".proyect_editor.template_loader",
    "cpp_module": ".module",
}


def __getattr__(name):
    """Carga cada componente al usarlo, para que la CLI no necesite PyQt5."""
    if name in _EXPORTS:
        return getattr(importlib.import_module(_EXPORTS[name], __name__), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [*_EXPORTS, "__version__", "__author__", "__email__", "__license__"]
