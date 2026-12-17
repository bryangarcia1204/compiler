import importlib
import pkgutil
from typing import Dict, Optional, Type

from .base import CompilerStrategy


class CompilerRegistry:
    _strategies: Dict[str, Type[CompilerStrategy]] = {}
    _loaded = False

    # Nombres que usa el detector y que no coinciden con el tool_name de la estrategia
    _ALIASES = {"rustc": "rust", "cargo": "rust", "node.js": "node"}

    @classmethod
    def register(cls, strategy_class: Type[CompilerStrategy]) -> None:
        instance = strategy_class()
        cls._strategies[instance.tool_name.lower()] = strategy_class

    @classmethod
    def get(cls, tool_name: str) -> Optional[CompilerStrategy]:
        cls._load_all()
        name = tool_name.lower()
        strategy_class = cls._strategies.get(name) or cls._strategies.get(
            cls._ALIASES.get(name, "")
        )
        if strategy_class:
            return strategy_class()
        return None

    @classmethod
    def unregister(cls, strategy_class: Type[CompilerStrategy]) -> None:
        """Quita una estrategia, por ejemplo al desactivar su plugin."""
        cls._strategies.pop(strategy_class().tool_name.lower(), None)

    @staticmethod
    def _inactive_plugin_ids() -> set:
        # Import diferido: plugins_market depende de este módulo
        from ..plugins_market.plugin_registry import PluginRegistry

        return {p.id for p in PluginRegistry().get_all_plugins() if not p.active}

    @classmethod
    def get_all(cls) -> Dict[str, Type[CompilerStrategy]]:
        cls._load_all()
        return cls._strategies

    @classmethod
    def _load_all(cls) -> None:
        if cls._loaded:
            return

        # Cargar builtins
        try:
            from . import built_in

            for module_info in pkgutil.iter_modules(
                built_in.__path__, prefix="src.compilers.built_in."
            ):
                module = importlib.import_module(module_info.name)
                if hasattr(module, "STRATEGY_CLASS"):
                    cls.register(module.STRATEGY_CLASS)
        except ImportError:
            pass

        # Cargar plugins
        try:
            from . import plugins

            inactive = cls._inactive_plugin_ids()
            for module_info in pkgutil.iter_modules(
                plugins.__path__, prefix="src.compilers.plugins."
            ):
                if module_info.name.rsplit(".", 1)[-1] in inactive:
                    continue
                module = importlib.import_module(module_info.name)
                if hasattr(module, "STRATEGY_CLASS"):
                    cls.register(module.STRATEGY_CLASS)
        except ImportError:
            pass

        cls._loaded = True
