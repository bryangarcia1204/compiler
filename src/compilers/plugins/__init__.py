# src/compilers/plugins/__init__.py
"""
Plugins de la comunidad para el Compilador Profesional.

Cada módulo de esta carpeta, o de la carpeta de plugins del usuario, que exporta
STRATEGY_CLASS se registra al cargar CompilerRegistry. Aquí no se importa ningún plugin a
propósito: si uno está roto, se salta ese y los demás se cargan igual (ver
compilers/plugin_check.py). Las carpetas se explican en compilers/plugin_paths.py.
"""

from ..plugin_paths import add_user_dir

add_user_dir(__path__)
