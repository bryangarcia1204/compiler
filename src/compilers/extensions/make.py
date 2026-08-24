# src/compilers/extensions/make.py
import os
from typing import List, Tuple, Optional, Any, Dict
from .base import CompilerExtension

class MakeExtension(CompilerExtension):
    @property
    def name(self) -> str:
        return "make"

    @property
    def description(self) -> str:
        return "Usa Makefile para compilar proyectos C/C++"

    def can_apply_to(self, strategy_name: str) -> bool:
        # Se aplica a estrategias de C/C++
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
        # Detectar si existe Makefile en el directorio del proyecto
        project_dir = os.path.dirname(file_path)
        makefile_path = os.path.join(project_dir, "Makefile")
        if not os.path.exists(makefile_path):
            # Si no hay Makefile, no modificar
            return base_cmd, None, [], {}

        # Si hay Makefile, usar make en lugar del compilador directo
        make_cmd = ["make"]
        if release_mode:
            make_cmd.append("BUILD=release")  # Ejemplo, depende del Makefile
        if output_path:
            # Podríamos pasar el nombre del target
            make_cmd.append(f"TARGET={os.path.basename(output_path)}")
        if extra_args:
            make_cmd.extend(extra_args)

        # Devolver el comando modificado
        return make_cmd, project_dir, [], {}

    def modify_config_files(
        self,
        strategy_name: str,
        project_info: Dict,
        target: str = 'native'
    ) -> Dict[str, str]:
        # Generar un Makefile básico si no existe
        project_dir = project_info.get('project_dir', '.')
        makefile_path = os.path.join(project_dir, "Makefile")
        if os.path.exists(makefile_path):
            return {}

        # Detectar archivos fuente
        source_files = project_info.get('source_files', [])
        c_sources = [f for f in source_files if f.get('language') in ('c', 'cpp')]
        if not c_sources:
            return {}

        # Construir Makefile
        src_list = ' '.join(os.path.basename(f['rel_path']) for f in c_sources)
        target_name = project_info.get('project_name', 'program')
        compiler = strategy_name  # gcc, g++, clang
        makefile_content = f"""# Makefile generado automáticamente por el plugin MakeExtension
CC = {compiler}
CFLAGS = -Wall -Wextra -O2
LDFLAGS =

TARGET = {target_name}
SRCS = {src_list}
OBJS = $(SRCS:.c=.o)

# Detectar si es C++
ifeq ($(findstring .cpp,$(SRCS)),.cpp)
    CC = {compiler.replace('gcc', 'g++') if 'gcc' in compiler else compiler}
    CFLAGS = -Wall -Wextra -O2 -std=c++17
    OBJS = $(SRCS:.cpp=.o)
endif

all: $(TARGET)

$(TARGET): $(OBJS)
\t$(CC) $(CFLAGS) -o $@ $^ $(LDFLAGS)

%.o: %.c
\t$(CC) $(CFLAGS) -c $< -o $@

%.o: %.cpp
\t$(CC) $(CFLAGS) -c $< -o $@

clean:
\trm -f $(OBJS) $(TARGET)

run: $(TARGET)
\t./$(TARGET)

.PHONY: all clean run
"""
        return {"Makefile": makefile_content}