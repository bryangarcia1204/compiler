# src/plugins_market/plugin_loader.py
"""
Cargador dinámico de plugins.
Permite cargar plugins desde archivos, directorios o el registro.
Integración completa con PluginManager y PluginRegistry.
"""

import importlib
import importlib.util
import pkgutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Type

from ..compilers.base import CompilerStrategy
from ..compilers.plugin_check import module_strategy_problem, strategy_class_problem
from ..compilers.plugin_paths import add_user_dir, find_plugin_file, plugin_dirs, user_plugins_dir
from ..compilers.registry import CompilerRegistry
from ..utils import logger
from .plugin_registry import PluginRegistry, PluginStatus

log = logger.Logger()


class PluginLoader:
    """Cargador dinámico de plugins con integración completa."""

    # Donde se guardan los plugins nuevos (la carpeta del usuario, ver plugin_paths)
    PLUGINS_DIR = user_plugins_dir()
    _loaded_plugins: Dict[str, Type[CompilerStrategy]] = {}
    _callbacks: List[Callable] = []

    @classmethod
    def load_from_file(cls, filepath: Path) -> Optional[Type[CompilerStrategy]]:
        """
        Carga un plugin desde un archivo Python.

        Args:
            filepath: Ruta al archivo del plugin

        Returns:
            La clase STRATEGY_CLASS si se encuentra, None en caso contrario.
        """
        if not filepath.exists():
            log.error(f"[PluginLoader] Archivo no existe: {filepath}")
            return None

        try:
            # Importar el módulo usando importlib con el contexto del paquete
            # Esto permite que los imports relativos funcionen
            module_name = f"src.compilers.plugins.{filepath.stem}"

            # Si el módulo ya está cargado, recargarlo
            if module_name in sys.modules:
                module = sys.modules[module_name]
                importlib.reload(module)
            else:
                # Crear un loader que maneje correctamente los imports relativos
                spec = importlib.util.spec_from_file_location(module_name, filepath)
                if spec is None or spec.loader is None:
                    log.error(f"[PluginLoader] No se pudo cargar el archivo: {filepath}")
                    return None

                module = importlib.util.module_from_spec(spec)
                # Añadir el módulo al sys.modules ANTES de ejecutarlo
                # para que los imports relativos funcionen
                sys.modules[module_name] = module
                spec.loader.exec_module(module)

            if not hasattr(module, "STRATEGY_CLASS"):
                log.warning(f"[PluginLoader] No se encontró STRATEGY_CLASS en {filepath.name}")
                return None
            strategy_class = module.STRATEGY_CLASS
            problem = strategy_class_problem(strategy_class)
            if problem:
                log.error(f"[PluginLoader] {filepath.name}: {problem}")
                return None
            log.debug(f"[PluginLoader] Plugin cargado: {strategy_class.__name__}")
            return strategy_class

        except Exception as e:
            # Código de terceros: cualquier fallo al importarlo deja el plugin sin cargar
            log.error(
                f"[PluginLoader] Error cargando plugin {filepath.name}: {type(e).__name__}: {e}"
            )

        return None

    @classmethod
    def load_from_directory(cls, directory: Path) -> List[Type[CompilerStrategy]]:
        """
        Carga todos los plugins de un directorio.

        Returns:
            Lista de clases de estrategia cargadas.
        """
        loaded: List[Type[CompilerStrategy]] = []
        if not directory.exists():
            log.warning(f"[PluginLoader] Directorio no existe: {directory}")
            return loaded

        for file in directory.glob("*.py"):
            if file.name.startswith("__"):
                continue
            strategy = cls.load_from_file(file)
            if strategy:
                loaded.append(strategy)
                # Guardar referencia
                cls._loaded_plugins[file.stem] = strategy

        return loaded

    @classmethod
    def load_all_plugins(cls, registry: Optional[PluginRegistry] = None) -> int:
        """
        Carga todos los plugins del directorio de plugins.
        Actualiza el estado en PluginRegistry si se proporciona.

        Args:
            registry: Instancia de PluginRegistry para actualizar estados

        Returns:
            Número de plugins cargados.
        """
        loaded = 0
        cls._loaded_plugins.clear()
        inactive = {p.id for p in registry.get_all_plugins() if not p.active} if registry else set()

        # Los módulos del paquete de plugins
        try:
            import src.compilers.plugins as plugins_package
        except Exception as e:
            log.error(f"[PluginLoader] No se pudo importar la carpeta de plugins: {e}")
        else:
            add_user_dir(plugins_package.__path__)
            for module_info in pkgutil.iter_modules(
                plugins_package.__path__, prefix="src.compilers.plugins."
            ):
                plugin_id = module_info.name.rsplit(".", 1)[-1]
                if plugin_id in inactive:
                    continue
                try:
                    module = importlib.import_module(module_info.name)
                except Exception as e:
                    log.error(
                        f"[PluginLoader] Error cargando el plugin {plugin_id}: "
                        f"{type(e).__name__}: {e}"
                    )
                    continue
                problem = module_strategy_problem(module)
                if problem:
                    log.warning(f"[PluginLoader] Plugin {plugin_id} sin cargar: {problem}")
                    continue
                CompilerRegistry.register(module.STRATEGY_CLASS)
                cls._loaded_plugins[plugin_id] = module.STRATEGY_CLASS
                loaded += 1
                log.debug(f"[PluginLoader] Plugin {plugin_id} cargado desde paquete")

        # Archivos de la carpeta que no se cargaron como módulo del paquete
        files = [
            f for folder in plugin_dirs() if folder.is_dir() for f in sorted(folder.glob("*.py"))
        ]
        for file in files:
            plugin_id = file.stem
            if file.name.startswith("__") or plugin_id in inactive:
                continue
            if plugin_id not in cls._loaded_plugins:
                strategy_class = cls.load_from_file(file)
                if not strategy_class:
                    continue
                CompilerRegistry.register(strategy_class)
                cls._loaded_plugins[plugin_id] = strategy_class
                loaded += 1
                log.debug(f"[PluginLoader] Plugin {plugin_id} cargado desde archivo")
            if registry:
                cls._mark_active(registry, plugin_id, cls._loaded_plugins[plugin_id], True)

        log.debug(f"[PluginLoader] Cargados {loaded} plugins")
        cls._notify_callbacks()
        return loaded

    @classmethod
    def load_plugin_by_id(cls, plugin_id: str, registry: Optional[PluginRegistry] = None) -> bool:
        """
        Carga un plugin específico por su ID.

        Args:
            plugin_id: ID del plugin (nombre del archivo sin extensión)
            registry: PluginRegistry para actualizar estado

        Returns:
            True si se cargó correctamente, False en caso contrario.
        """
        # Primero, como módulo del paquete de plugins
        module_name = f"src.compilers.plugins.{plugin_id}"
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as e:
            if e.name != module_name:
                # El plugin existe, pero importa algo que no está instalado
                log.error(f"[PluginLoader] {plugin_id} necesita el módulo '{e.name}', que falta")
                return False
            module = None  # no está en el paquete: se busca el archivo
        except Exception as e:
            log.error(f"[PluginLoader] Error importando {plugin_id}: {type(e).__name__}: {e}")
            return False

        if module is not None:
            problem = module_strategy_problem(module)
            if problem:
                log.error(f"[PluginLoader] Plugin {plugin_id} sin cargar: {problem}")
                return False
            CompilerRegistry.register(module.STRATEGY_CLASS)
            cls._loaded_plugins[plugin_id] = module.STRATEGY_CLASS
            if registry:
                cls._mark_active(registry, plugin_id, module.STRATEGY_CLASS)
            log.info(f"[PluginLoader] Plugin {plugin_id} cargado desde paquete")
            cls._notify_callbacks()
            return True

        # Si no está en el paquete, cargar desde archivo
        filepath = find_plugin_file(plugin_id)
        strategy_class = cls.load_from_file(filepath)

        if not strategy_class:
            return False
        CompilerRegistry.register(strategy_class)  # load_from_file ya la validó
        cls._loaded_plugins[plugin_id] = strategy_class
        if registry:
            cls._mark_active(registry, plugin_id, strategy_class)
        log.info(f"[PluginLoader] Plugin {plugin_id} cargado y registrado")
        cls._notify_callbacks()
        return True

    @staticmethod
    def _mark_active(
        registry: PluginRegistry,
        plugin_id: str,
        strategy_class: Type[CompilerStrategy],
        create: bool = False,
    ) -> None:
        """Marca el plugin como activo en el registro; con create, lo añade si no estaba."""
        plugin = registry.get_plugin(plugin_id)
        if plugin:
            plugin.status = PluginStatus.ACTIVE
            plugin.active = True
            registry.update_plugin(plugin_id, plugin)
        elif create:
            from .plugin_registry import PluginMetadata

            registry.add_plugin(
                PluginMetadata(
                    id=plugin_id,
                    name=plugin_id.replace("_", " ").title(),
                    version="0.0.1",
                    description=f"Plugin {plugin_id} cargado automáticamente",
                    author="Unknown",
                    installed_at=datetime.now().isoformat(),
                    active=True,
                    status=PluginStatus.ACTIVE,
                    strategy_class=strategy_class.__name__,
                )
            )

    @classmethod
    def unload_plugin(cls, plugin_id: str) -> bool:
        """
        Descarga un plugin (elimina del registro).

        Nota: Esto no elimina el archivo, solo lo desactiva.
        """
        if plugin_id in cls._loaded_plugins:
            CompilerRegistry.unregister(cls._loaded_plugins.pop(plugin_id))
            log.info(f"[PluginLoader] Plugin {plugin_id} descargado")
            cls._notify_callbacks()
            return True
        return False

    @classmethod
    def reload_plugin(cls, plugin_id: str, registry: Optional[PluginRegistry] = None) -> bool:
        """
        Recarga un plugin (útil para desarrollo).

        Args:
            plugin_id: ID del plugin
            registry: PluginRegistry para actualizar estado

        Returns:
            True si se recargó correctamente.
        """
        # Eliminar del caché de módulos para forzar recarga
        module_name = f"src.compilers.plugins.{plugin_id}"
        if module_name in sys.modules:
            del sys.modules[module_name]

        # Descargar primero
        cls.unload_plugin(plugin_id)
        # Luego cargar de nuevo
        return cls.load_plugin_by_id(plugin_id, registry)

    @classmethod
    def get_loaded_plugins(cls) -> Dict[str, Type[CompilerStrategy]]:
        """Obtiene los plugins cargados actualmente."""
        return cls._loaded_plugins.copy()

    @classmethod
    def get_loaded_ids(cls) -> List[str]:
        """Obtiene los IDs de los plugins cargados."""
        return list(cls._loaded_plugins.keys())

    @classmethod
    def is_loaded(cls, plugin_id: str) -> bool:
        """Verifica si un plugin está cargado."""
        return plugin_id in cls._loaded_plugins

    @classmethod
    def register_callback(cls, callback: Callable):
        """Registra un callback que se ejecuta cuando cambia el estado de los plugins."""
        cls._callbacks.append(callback)

    @classmethod
    def _notify_callbacks(cls):
        """Notifica a los callbacks registrados."""
        for callback in cls._callbacks:
            try:
                callback(cls._loaded_plugins)
            except Exception as e:
                log.error(f"[PluginLoader] Error en callback: {e}")

    @classmethod
    def create_plugin_template(cls, name: str, languages: List[str]) -> str:
        """
        Genera una plantilla para un nuevo plugin.

        Args:
            name: Nombre del plugin
            languages: Lenguajes soportados

        Returns:
            Código de la plantilla del plugin.
        """
        ext_str = ", ".join(f"'.{lang}'" for lang in languages)

        return f'''# {name}.py
"""
Plugin: {name}
Generado por Compilador Profesional
"""

from typing import List, Tuple, Optional, Any
from src.compilers.base import CompilerStrategy


class {name.capitalize()}Strategy(CompilerStrategy):
    """
    Estrategia para {name}.
    """

    @property
    def tool_name(self) -> str:
        return '{name}'

    @property
    def supported_extensions(self) -> List[str]:
        return [{ext_str}]

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = 'exe',
        release_mode: bool = False,
        target: str = 'native'
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        """
        Construye el comando de compilación para {name}.
        """
        extra_args = extra_args or []
        cmd = ['{name}', file_path]

        if output_path:
            cmd.extend(['-o', output_path])

        if release_mode:
            cmd.append('--release')

        if extra_args:
            cmd.extend(extra_args)

        return cmd, None, []

    def generate_config_files(self, project_info: dict, target: str = 'native') -> dict:
        """
        Genera archivos de configuración para {name}.
        """
        return {{
            '.{name}-config': '# Configuración para {name}\\n# Generado automáticamente'
        }}


STRATEGY_CLASS = {name.capitalize()}Strategy
'''
