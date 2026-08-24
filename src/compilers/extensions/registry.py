# src/compilers/extensions/registry.py
from typing import Dict, List, Optional, Type
from .base import CompilerExtension

class ExtensionRegistry:
    _extensions: Dict[str, Type[CompilerExtension]] = {}

    @classmethod
    def register(cls, extension_class: Type[CompilerExtension]) -> None:
        instance = extension_class()
        cls._extensions[instance.name] = extension_class

    @classmethod
    def get(cls, name: str) -> Optional[CompilerExtension]:
        ext_class = cls._extensions.get(name)
        if ext_class:
            return ext_class()
        return None

    @classmethod
    def get_for_strategy(cls, strategy_name: str) -> List[CompilerExtension]:
        result = []
        for ext_class in cls._extensions.values():
            instance = ext_class()
            if instance.can_apply_to(strategy_name):
                result.append(instance)
        return result

    @classmethod
    def get_all_extensions(cls) -> List[CompilerExtension]:
        result = []
        for ext_class in cls._extensions.values():
            result.append(ext_class())
        return result