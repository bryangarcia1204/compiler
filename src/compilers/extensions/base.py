# src/compilers/extensions/base.py
from abc import ABC, abstractmethod
from typing import List, Tuple, Optional, Any, Dict

class CompilerExtension(ABC):
    """
    Extensión que puede modificar el comportamiento de una estrategia de compilación.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Nombre único de la extensión."""
        pass

    @property
    @abstractmethod
    def description(self) -> str:
        """Descripción de la extensión."""
        pass

    @abstractmethod
    def can_apply_to(self, strategy_name: str) -> bool:
        """
        Indica si esta extensión puede aplicarse a una estrategia concreta.
        """
        pass

    def modify_build_command(
        self,
        strategy_name: str,
        file_path: str,
        base_cmd: List[str],
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = 'exe',
        release_mode: bool = False,
        target: str = 'native'
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]], Dict[str, str]]:
        """
        Modifica el comando de compilación. Puede devolver un nuevo comando, cwd, post_actions y env vars.
        """
        return base_cmd, None, [], {}

    def modify_package_command(
        self,
        strategy_name: str,
        file_path: str,
        base_cmd: List[str],
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        target: str = 'native'
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]], Dict[str, str]]:
        """
        Modifica el comando de empaquetado.
        """
        return base_cmd, None, [], {}

    def modify_config_files(
        self,
        strategy_name: str,
        project_info: Dict,
        target: str = 'native'
    ) -> Dict[str, str]:
        """
        Modifica o añade archivos de configuración generados.
        """
        return {}