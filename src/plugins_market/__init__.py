# src/plugins_market/__init__.py
"""
Marketplace de plugins para el Compilador Profesional.
Permite instalar, desinstalar y gestionar plugins de terceros.
"""

import importlib

_EXPORTS = {
    "MarketClient": ".market_client",
    "MarketDialog": ".market_dialog",
    "PluginLoader": ".plugin_loader",
    "PluginManager": ".plugin_manager",
    "PluginMetadata": ".plugin_registry",
    "PluginRegistry": ".plugin_registry",
    "PluginStatus": ".plugin_registry",
}


def __getattr__(name):
    """Carga cada componente al usarlo, para que la CLI no necesite PyQt5."""
    if name in _EXPORTS:
        return getattr(importlib.import_module(_EXPORTS[name], __name__), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = list(_EXPORTS)
