import importlib
import pkgutil
from types import ModuleType
from typing import Dict, Optional, Set, Type

from ..utils import logger
from .base import CompilerStrategy
from .plugin_check import module_strategy_problem, verify_plugin_directory
from .plugin_paths import BUNDLED_DIR, add_user_dir, user_plugins_dir

log = logger.Logger()


class CompilerRegistry:
    _strategies: Dict[str, Type[CompilerStrategy]] = {}
    _loaded = False
    # Módulos que no se pudieron cargar y por qué ({"src.compilers.plugins.x": motivo})
    load_errors: Dict[str, str] = {}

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
        cls.load_errors = {}

        # Los builtins son parte del programa: si no se pueden importar, es un error que
        # tiene que verse, no un registro vacío
        from . import built_in

        cls._load_package(built_in, set())
        # Antes de los plugins: leer los desactivados vuelve a pasar por el registro
        cls._loaded = True

        problems = verify_plugin_directory(BUNDLED_DIR)
        user_dir = user_plugins_dir()
        if user_dir.is_dir():
            problems += verify_plugin_directory(user_dir, package=False)
        for problem in problems:
            log.warning(f"[CompilerRegistry] Plugins: {problem}")
        try:
            from . import plugins
        except Exception as e:
            cls.load_errors["src.compilers.plugins"] = str(e)
            log.error(f"[CompilerRegistry] No se pudo importar la carpeta de plugins: {e}")
            return
        add_user_dir(plugins.__path__)  # por si se creó después de importar el paquete

        try:
            inactive = cls._inactive_plugin_ids()
        except Exception as e:
            # Sin el estado de activación se cargan todos: mejor que no cargar ninguno
            log.warning(f"[CompilerRegistry] No se pudo leer qué plugins están desactivados: {e}")
            inactive = set()
        cls._load_package(plugins, inactive)

    @classmethod
    def _load_package(cls, package: ModuleType, skip: Set[str]) -> None:
        """Registra cada módulo del paquete por separado: uno roto no impide cargar el resto."""
        prefix = package.__name__ + "."
        for module_info in pkgutil.iter_modules(package.__path__, prefix=prefix):
            if module_info.name.rsplit(".", 1)[-1] in skip:
                continue
            try:
                module = importlib.import_module(module_info.name)
            except Exception as e:
                reason = f"{type(e).__name__}: {e}"
            else:
                reason = module_strategy_problem(module)
                if reason is None:
                    cls.register(module.STRATEGY_CLASS)
                    continue
            cls.load_errors[module_info.name] = reason
            log.warning(f"[CompilerRegistry] {module_info.name} no se ha cargado: {reason}")
