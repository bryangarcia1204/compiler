# src/compilers/extensions/cmake.py
import os
from typing import List, Tuple, Optional, Any, Dict
from .base import CompilerExtension

class CMakeExtension(CompilerExtension):
    @property
    def name(self) -> str:
        return "cmake"

    @property
    def description(self) -> str:
        return "Usa CMake para compilar proyectos C/C++"

    def can_apply_to(self, strategy_name: str) -> bool:
        return strategy_name in ["gcc", "g++", "clang"]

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
        project_dir = os.path.dirname(file_path)
        cmake_file = os.path.join(project_dir, "CMakeLists.txt")
        if not os.path.exists(cmake_file):
            return base_cmd, None, [], {}

        # Crear directorio build si no existe
        build_dir = os.path.join(project_dir, "build")
        os.makedirs(build_dir, exist_ok=True)

        # Usar cmake --build para compilar
        build_cmd = ["cmake", "--build", build_dir, "--config", "Release" if release_mode else "Debug"]
        return build_cmd, None, [], {}

    def modify_config_files(
        self,
        strategy_name: str,
        project_info: Dict,
        target: str = 'native'
    ) -> Dict[str, str]:
        project_dir = project_info.get('project_dir', '.')
        cmake_path = os.path.join(project_dir, "CMakeLists.txt")
        if os.path.exists(cmake_path):
            return {}

        source_files = project_info.get('source_files', [])
        c_sources = [f for f in source_files if f.get('language') in ('c', 'cpp')]
        if not c_sources:
            return {}

        # Construir CMakeLists.txt
        target_name = project_info.get('project_name', 'program')
        is_cpp = any(f.get('language') == 'cpp' for f in c_sources)
        standard = '17' if is_cpp else '11'
        cmake_content = f"""cmake_minimum_required(VERSION 3.10)
project({target_name} VERSION 0.1.0)

set(CMAKE_CXX_STANDARD {standard})
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# Compilador: {strategy_name}
if (CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
    set(CMAKE_CXX_FLAGS "-Wall -Wextra -O2")
else()
    set(CMAKE_CXX_FLAGS "-Wall -Wextra -O2")
endif()

file(GLOB SOURCES "*.cpp" "*.c" "*.cc" "*.cxx")
add_executable({target_name} ${{SOURCES}})

target_include_directories({target_name} PRIVATE include)
"""
        return {"CMakeLists.txt": cmake_content}