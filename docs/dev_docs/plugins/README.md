# 🧩 Ejemplos de Plugins Personalizados

Esta guía contiene ejemplos prácticos de cómo crear plugins personalizados para el sistema de compilación.

---

## 📋 Tabla de Contenidos

1. [Plugin Mínimo](#plugin-mínimo)
2. [Plugin con Sugerencias de Argumentos](#plugin-con-sugerencias-de-argumentos)
3. [Plugin para Empaquetar Scripts](#plugin-para-empaquetar-scripts)
4. [Plugin que Genera Configuraciones](#plugin-que-genera-configuraciones)
5. [Plugin Multi-Lenguaje](#plugin-multi-lenguaje)
6. [Plugin con Actions Post-Compilación](#plugin-con-actions-post-compilación)
7. [Plugin con Detección de Herramienta](#plugin-con-deteccion-de-herramienta)

---

## Plugin Mínimo

Un plugin que implementa la interfaz mínima necesaria.

```python
# src/compilers/plugins/milang.py
from typing import Optional, List, Tuple, Any
from ..base import CompilerStrategy

class MiLangStrategy(CompilerStrategy):
    """Estrategia para el lenguaje ficticio MiLang."""

    @property
    def tool_name(self) -> str:
        """Nombre de la herramienta."""
        return 'milang'

    @property
    def supported_extensions(self) -> List[str]:
        """Extensiones soportadas."""
        return ['.ml']

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]]]:
        """Construye el comando de compilación."""
        cmd = ['milang', 'compile', file_path]

        if output_path:
            cmd.extend(['-o', output_path])
        if release_mode:
            cmd.append('--release')

        return cmd, None, []

# IMPORTANTE: Exportar la estrategia
STRATEGY_CLASS = MiLangStrategy
```

**Resultado**: Este plugin permite compilar archivos `.ml` usando el comando `milang compile`.

---

## Plugin con Sugerencias de Argumentos

Un plugin que proporciona sugerencias de argumentos inteligentes.

```python
# src/compilers/plugins/estilo.py
from typing import Optional, List, Tuple, Any
from ..base import CompilerStrategy

class EstiloStrategy(CompilerStrategy):
    """Estrategia para el lenguaje de estilo ficticio."""

    @property
    def tool_name(self) -> str:
        return 'estilo'

    @property
    def supported_extensions(self) -> List[str]:
        return ['.sty']

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]]]:
        cmd = ['estilo', 'compile', file_path]

        # Argumentos predefinidos
        if release_mode:
            cmd.append('--optimize')
        if target == 'wasm':
            cmd.append('--target=wasm')

        # Argumentos adicionales del usuario
        if extra_args:
            cmd.extend(extra_args)

        if output_path:
            cmd.extend(['-o', output_path])

        return cmd, None, []

    def generate_argument_suggestions(self, output_type: str, release_mode: bool) -> List[str]:
        """Genera sugerencias de argumentos."""
        suggestions = []

        if output_type in ('dll', 'so', 'dylib'):
            suggestions.append('--shared')
        elif output_type in ('exe', 'bin'):
            suggestions.append('--executable')
        elif output_type == 'a' or output_type == 'lib':
            suggestions.append('--static')

        if release_mode:
            suggestions.append('--optimize')

        if target == 'wasm':
            suggestions.append('--target=wasm')

        return suggestions

STRATEGY_CLASS = EstiloStrategy
```

**Resultado**: Este plugin proporciona sugerencias contextuales basadas en el tipo de salida y modo release.

---

## Plugin para Empaquetar Scripts

Un plugin para empaquetar scripts de diferentes lenguajes.

```python
# src/compilers/plugins/packager.py
from typing import Optional, List, Tuple, Any, Dict
from ..base import CompilerStrategy
import os

class ScriptPackagerStrategy(CompilerStrategy):
    """Estrategia para empaquetar scripts (Python, JS, Ruby, etc.)."""

    @property
    def tool_name(self) -> str:
        return 'scriptpacker'

    @property
    def supported_extensions(self) -> List[str]:
        return ['.py', '.js', '.rb', '.sh', '.bash']

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]]]:
        # Detectar el lenguaje basado en la extensión
        ext = os.path.splitext(file_path)[1].lower()

        cmd = []

        if ext == '.py':
            cmd = ['pyinstaller', '--onefile', '--console', file_path]
            if release_mode:
                cmd.append('--noupx')

        elif ext == '.js':
            cmd = ['pkg', '--targets', 'node18-linux-x64', file_path]
            if output_path:
                cmd.extend(['-o', output_path])

        elif ext == '.rb':
            cmd = ['fpm', 'build', file_path]
            if output_type == 'exe':
                cmd.extend(['-t', 'deb', '-v', '1.0.0'])

        else:
            cmd = ['shc', '-o', output_path or 'output', file_path]

        return cmd, None, []

    def build_package_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]]]:
        """Sobrescribe para empaquetar scripts como ejecutables."""
        cmd = ['shc', '-o', output_path or 'output.sh', '-r', file_path]
        return cmd, None, []

STRATEGY_CLASS = ScriptPackagerStrategy
```

**Resultado**: Este plugin puede empaquetar scripts de múltiples lenguajes como ejecutables.

---

## Plugin que Genera Configuraciones

Un plugin que genera archivos de configuración automáticamente.

```python
# src/compilers/plugins/config_generator.py
from typing import Optional, List, Tuple, Any, Dict
from ..base import CompilerStrategy
import os

class ConfigGeneratorStrategy(CompilerStrategy):
    """Estrategia que genera archivos de configuración."""

    @property
    def tool_name(self) -> str:
        return 'configgen'

    @property
    def supported_extensions(self) -> List[str]:
        return ['.c', '.cpp', '.py', '.go', '.rs']

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]]]:
        cmd = ['configgen', 'compile', file_path]
        return cmd, None, []

    def generate_config_files(self, project_info: dict, target: str = "native") -> dict:
        """
        Genera archivos de configuración para el proyecto.

        Args:
            project_info: Información del proyecto
            target: Target específico

        Returns:
            Diccionario con archivos generados
        """
        file_path = project_info.get('file_path', 'main.c')
        ext = os.path.splitext(file_path)[1].lower()
        filename = os.path.splitext(os.path.basename(file_path))[0]

        configs = {}

        # Generar Makefile
        if ext in ('.c', '.cpp'):
            configs['Makefile'] = self._generate_makefile_cpp(filename, target)

        # Generar pyproject.toml para Python
        elif ext == '.py':
            configs['pyproject.toml'] = self._generate_pyproject_py(filename, target)

        # Generar Cargo.toml para Rust
        elif ext == '.rs':
            configs['Cargo.toml'] = self._generate_cargo_rs(filename, target)

        # Generar go.mod para Go
        elif ext == '.go':
            configs['go.mod'] = self._generate_go_mod(filename, target)

        return configs

    def _generate_makefile_cpp(self, filename: str, target: str) -> str:
        """Genera un Makefile para C/C++."""
        return f'''# Makefile para {filename}

CC = gcc
CFLAGS = -Wall -Wextra -O2
LDFLAGS =

TARGET = {filename}
SRC = {filename}.c

.PHONY: all clean run test

all: {TARGET}

{TARGET}: {SRC}
\t{CC} {CFLAGS} -o $@ $< {LDFLAGS}

clean:
\trm -f {TARGET}

run: {TARGET}
\t./{TARGET}

test:
\t./{TARGET} --test

'''

    def _generate_pyproject_py(self, filename: str, target: str) -> str:
        """Genera pyproject.toml para Python."""
        return f'''[build-system]
requires = ["setuptools>=45", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "{filename}"
version = "0.1.0"
description = "Proyecto generado por Compiler"
readme = "README.md"
requires-python = ">=3.10"
dependencies = []

[project.scripts]
{filename} = "{filename}:main"

[tool.setuptools]
package-dir = {{"" = "."}}
packages = ["{filename}"]

[tool.black]
line-length = 100
target-version = ["py310", "py311", "py312", "py313"]

[tool.isort]
profile = "black"
line_length = 100
'''

    def _generate_cargo_rs(self, filename: str, target: str) -> str:
        """Genera Cargo.toml para Rust."""
        return f'''[package]
name = "{filename}"
version = "0.1.0"
edition = "2021"
description = "Proyecto generado por Compiler"
authors = []

[dependencies]

[profile.release]
opt-level = 3
lto = true
codegen-units = 1
strip = true
'''

    def _generate_go_mod(self, filename: str, target: str) -> str:
        """Genera go.mod para Go."""
        return f'''module {filename}

go 1.21

require (
)

exclude (
)
'''

STRATEGY_CLASS = ConfigGeneratorStrategy
```

**Resultado**: Este plugin genera automáticamente archivos de configuración según el lenguaje detectado.

---

## Plugin Multi-Lenguaje

Un plugin que soporta múltiples lenguajes a través de un único comando.

```python
# src/compilers/plugins/compile_all.py
from typing import Optional, List, Tuple, Any, Dict
from ..base import CompilerStrategy
import os

class CompileAllStrategy(CompilerStrategy):
    """Estrategia para compilar múltiples lenguajes con un solo comando."""

    @property
    def tool_name(self) -> str:
        return 'compileall'

    @property
    def supported_extensions(self) -> List[str]:
        return ['.c', '.cpp', '.py', '.go', '.rs']

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]]]:
        cmd = ['compileall', file_path]

        if output_path:
            cmd.extend(['-o', output_path])

        if release_mode:
            cmd.append('--optimize')

        return cmd, None, []

    def build_package_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]]]:
        cmd = ['compileall', '--package', file_path]
        return cmd, None, []

STRATEGY_CLASS = CompileAllStrategy
```

**Resultado**: Este plugin compila archivos de cualquier lenguaje soportado con un solo comando.

---

## Plugin con Actions Post-Compilación

Un plugin que ejecuta acciones adicionales después de la compilación.

```python
# src/compilers/plugins/post_action.py
from typing import Optional, List, Tuple, Any
from ..base import CompilerStrategy
import os
import subprocess

class PostActionStrategy(CompilerStrategy):
    """Estrategia que ejecuta acciones post-compilación."""

    @property
    def tool_name(self) -> str:
        return 'postaction'

    @property
    def supported_extensions(self) -> List[str]:
        return ['.c', '.cpp', '.go']

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]]]:
        cmd = ['gcc', '-o', output_path or 'output', file_path]

        # Ejecutar después de compilar
        post_actions = [
            ('static_analysis', {'tool': 'cppcheck', 'file': output_path or 'output'}),
            ('format_check', {'tool': 'clang-format', 'file': file_path}),
        ]

        return cmd, None, post_actions

    def execute_post_action(self, action_name: str, params: Dict[str, Any]) -> Tuple[bool, str]:
        """Ejecuta una acción post-compilación."""
        if action_name == 'static_analysis':
            tool = params.get('tool')
            file = params.get('file')
            try:
                result = subprocess.run([tool, '--quiet', file], capture_output=True)
                return True, result.stdout.decode('utf-8')
            except Exception as e:
                return False, str(e)
        elif action_name == 'format_check':
            tool = params.get('tool')
            file = params.get('file')
            try:
                result = subprocess.run([tool, '--dry-run', file], capture_output=True)
                return True, result.stdout.decode('utf-8')
            except Exception as e:
                return False, str(e)
        return False, "Unknown action"

STRATEGY_CLASS = PostActionStrategy
```

**Resultado**: Este plugin ejecuta análisis estático y verificación de formato después de compilar.

---

## Plugin con Detección de Herramienta

Un plugin que detecta automáticamente qué herramienta usar.

```python
# src/compilers/plugins/autodetect_tool.py
from typing import Optional, List, Tuple, Any
from ..base import CompilerStrategy
import shutil

class AutoDetectToolStrategy(CompilerStrategy):
    """Estrategia que detecta la mejor herramienta automáticamente."""

    @property
    def tool_name(self) -> str:
        return 'autodetect'

    @property
    def supported_extensions(self) -> List[str]:
        return ['.c', '.cpp', '.go', '.rs', '.py']

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[str, Any]]]:
        ext = os.path.splitext(file_path)[1].lower()
        cmd = []
        cwd = None

        # Detectar herramienta según extensión
        if ext == '.c' or ext == '.cpp':
            if shutil.which('gcc'):
                cmd = ['gcc', '-o', output_path or 'output', file_path]
            elif shutil.which('clang'):
                cmd = ['clang', '-o', output_path or 'output', file_path]
            elif shutil.which('cl'):
                cmd = ['cl', '/Fe:', output_path or 'output', file_path]

        elif ext == '.go':
            if shutil.which('go'):
                cmd = ['go', 'build', '-o', output_path or 'output', file_path]
                cwd = os.path.dirname(file_path)

        elif ext == '.rs':
            if shutil.which('rustc'):
                cmd = ['rustc', '-o', output_path or 'output', file_path]

        elif ext == '.py':
            if shutil.which('python'):
                cmd = ['python', file_path]
            elif shutil.which('python3'):
                cmd = ['python3', file_path]

        return cmd, cwd, []

STRATEGY_CLASS = AutoDetectToolStrategy
```

**Resultado**: Este plugin detecta automáticamente la mejor herramienta según el lenguaje y disponibilidad.

---

## 🎯 Tips para Crear Plugins

1. **Usa Type Hints**: Siempre especifica los tipos de parámetros y retornos
2. **Documenta tu código**: Agrega docstrings a tus métodos
3. **Valida argumentos**: Verifica que los argumentos sean válidos
4. **Maneja errores**: Usa excepciones apropiadas
5. **Sigue convenciones**: Usa el mismo estilo que los plugins existentes
6. **Haz pruebas**: Crea tests para tu plugin
7. **Exporta la clase**: No olvides exportar `STRATEGY_CLASS`

---

## 📝 Checklist para Publicar un Plugin

- [ ] Implementar `tool_name`
- [ ] Implementar `supported_extensions`
- [ ] Implementar `build_command`
- [ ] (Opcional) Implementar `build_package_command`
- [ ] (Opcional) Implementar `generate_config_files`
- [ ] (Opcional) Implementar `generate_argument_suggestions`
- [ ] (Opcional) Implementar `execute_post_action`
- [ ] Añadir tests para el plugin
- [ ] Probar el plugin manualmente
- [ ] Documentar el plugin

---

## 🆘 Resolución de Problemas

### Error: "STRATEGY_CLASS no está definido"
Asegúrate de exportar tu estrategia:
```python
STRATEGY_CLASS = MiClaseStrategy
```

### Error: "Módulo no encontrado"
Verifica que tu plugin esté en el directorio correcto: `src/compilers/plugins/`

### Error: "No se encuentra la herramienta"
Verifica que la herramienta esté instalada y en el PATH.

---

## 📚 Referencias Adicionales

- [Documentación API](../api/README.md)
- [Compiladores Integrados](../../src/compilers/built_in/)
- [Plugins Ejemplo](../../src/compilers/plugins/)

---

**¿Tienes dudas sobre cómo crear un plugin?** Revisa los ejemplos o abre un issue en GitHub.
