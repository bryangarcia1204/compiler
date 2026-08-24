# src/compilers/registry.py (añadir carga de extensiones)

import importlib
import pkgutil
from typing import Dict, Optional, Type, List, Tuple

from .base import CompilerStrategy
from .extensions.registry import ExtensionRegistry
from .extensions.base import CompilerExtension

class CompilerRegistry:
    _strategies: Dict[str, Type[CompilerStrategy]] = {}
    _loaded = False

    @classmethod
    def register(cls, strategy_class: Type[CompilerStrategy]) -> None:
        instance = strategy_class()
        cls._strategies[instance.tool_name.lower()] = strategy_class

    @classmethod
    def get(cls, tool_name: str) -> Optional[CompilerStrategy]:
        cls._load_all()
        strategy_class = cls._strategies.get(tool_name.lower())
        if strategy_class:
            return strategy_class()
        return None

    @classmethod
    def get_with_extensions(cls, tool_name: str) -> Tuple[Optional[CompilerStrategy], List[CompilerExtension]]:
        """Obtiene la estrategia y las extensiones aplicables."""
        strategy = cls.get(tool_name)
        if not strategy:
            return None, []
        extensions = ExtensionRegistry.get_for_strategy(tool_name)
        return strategy, extensions

    @classmethod
    def get_all(cls) -> Dict[str, Type[CompilerStrategy]]:
        cls._load_all()
        return cls._strategies

    @classmethod
    def _load_all(cls) -> None:
        if cls._loaded:
            return

        # Cargar estrategias builtin
        try:
            from . import built_in
            for module_info in pkgutil.iter_modules(built_in.__path__, prefix='src.compilers.built_in.'):
                module = importlib.import_module(module_info.name)
                if hasattr(module, 'STRATEGY_CLASS'):
                    cls.register(module.STRATEGY_CLASS)
        except ImportError:
            pass

        # Cargar plugins
        try:
            from . import plugins
            for module_info in pkgutil.iter_modules(plugins.__path__, prefix='src.compilers.plugins.'):
                module = importlib.import_module(module_info.name)
                if hasattr(module, 'STRATEGY_CLASS'):
                    cls.register(module.STRATEGY_CLASS)
        except ImportError:
            pass

        # Cargar extensiones
        try:
            from .extensions import MakeExtension, CMakeExtension
            ExtensionRegistry.register(MakeExtension)
            ExtensionRegistry.register(CMakeExtension)
            # También cargar extensiones desde el directorio extensions/plugins si existe
            try:
                from .extensions import plugins as ext_plugins
                for module_info in pkgutil.iter_modules(ext_plugins.__path__, prefix='src.compilers.extensions.plugins.'):
                    module = importlib.import_module(module_info.name)
                    if hasattr(module, 'EXTENSION_CLASS'):
                        ExtensionRegistry.register(module.EXTENSION_CLASS)
            except ImportError:
                pass
        except ImportError:
            pass

        cls._loaded = True