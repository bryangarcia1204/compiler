"""
Pruebas de integración de extremo a extremo.

Combinan análisis, generación, registro de estrategias, motor de compilación e IA
(sustituida) tal como los usa la aplicación.
"""

import os
import shutil
import subprocess
import sys
from typing import Any, List, Optional, Tuple
from unittest.mock import MagicMock, patch

import pytest

from src.compilers.base import CompilerStrategy
from src.engine.compilation_engine import CompilationEngine
from src.plugins_market.plugin_loader import PluginLoader
from src.proyect_editor.project_analyzer import ProjectAnalyzer
from src.proyect_editor.project_generator import ProjectGenerator
from src.utils.ai_client import AIClient


def requiere(herramienta):
    """Salta si falta la herramienta; en CI (REQUIRE_COMPILERS) es un fallo."""
    if shutil.which(herramienta):
        return
    if os.environ.get("REQUIRE_COMPILERS"):
        pytest.fail(f"{herramienta} no está instalado")
    pytest.skip(f"{herramienta} no está instalado")


class MockPythonStrategy(CompilerStrategy):
    @property
    def tool_name(self) -> str:
        return "python_mock"

    @property
    def supported_extensions(self) -> List[str]:
        return [".py"]

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        return ["python", file_path], None, []

    def build_package_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        return ["pyinstaller", "--onefile", file_path], None, []


class MockRustStrategy(CompilerStrategy):
    @property
    def tool_name(self) -> str:
        return "rustc_mock"

    @property
    def supported_extensions(self) -> List[str]:
        return [".rs"]

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        cmd = ["rustc", file_path]
        if output_path:
            cmd.extend(["-o", output_path])
        if release_mode:
            cmd.extend(["-C", "opt-level=3"])
        return cmd, None, []


@pytest.fixture
def sample_project(tmp_path):
    """Proyecto mixto: Python con dos módulos y un archivo Rust."""
    (tmp_path / "main.py").write_text(
        "from utils import helper\n\nif __name__ == '__main__':\n    print(helper())\n"
    )
    (tmp_path / "utils.py").write_text("def helper():\n    return 'help'\n")
    (tmp_path / "main.rs").write_text('fn main() {\n    println!("Hello Rust");\n}\n')
    return tmp_path


@pytest.fixture
def proyecto_c(tmp_path):
    (tmp_path / "main.c").write_text(
        '#include "utils.h"\nint main(void) { hola(); return 0; }\n'
    )
    (tmp_path / "utils.h").write_text("void hola(void);\n")
    (tmp_path / "utils.c").write_text(
        '#include <stdio.h>\n#include "utils.h"\nvoid hola(void) { puts("hola desde utils"); }\n'
    )
    return tmp_path


class TestFullSystemIntegration:
    """Flujo completo de la aplicación."""

    def test_analisis_generacion_y_empaquetado(self, sample_project):
        """Analizar → generar archivos → comando para empaquetar el punto de entrada."""
        info = ProjectAnalyzer(str(sample_project)).analyze()

        assert info["main_language"] == "python"
        main = next(f for f in info["main_files"] if f.endswith("main.py"))

        files = ProjectGenerator().generate_config_files(info)
        assert ".gitignore" in files

        cmd, _, _ = CompilationEngine().build_package_command(
            main, {"name": "python"}, output_path=str(sample_project / "dist" / "app")
        )
        assert cmd[0] == "pyinstaller"
        assert "--onefile" in cmd
        assert cmd[-1] == main

    def test_full_workflow_with_ai_and_plugins(self, sample_project, registro_aislado):
        """La IA analiza el resumen del analizador y el motor usa los plugins registrados."""
        registro_aislado.register(MockPythonStrategy)
        registro_aislado.register(MockRustStrategy)

        info = ProjectAnalyzer(str(sample_project)).analyze()
        resumen = ProjectAnalyzer(str(sample_project)).get_summary()

        with patch("src.utils.ai_client.OPENAI_AVAILABLE", True), patch(
            "src.utils.ai_client.OpenAI", create=True
        ) as openai:
            respuesta = MagicMock()
            respuesta.choices[0].message.content = (
                '{"project_type": "application", "suggested_configs": ["pyproject.toml"]}'
            )
            openai.return_value.chat.completions.create.return_value = respuesta
            client = AIClient(provider="openai", api_key="test_key")

            analysis = client.analyze_project(resumen)

        assert analysis["project_type"] == info["project_type"]
        engine = CompilationEngine()
        py_cmd, _, _ = engine.build_command_for(
            str(sample_project / "main.py"), {"name": "python_mock"}
        )
        rs_cmd, _, _ = engine.build_command_for(
            str(sample_project / "main.rs"), {"name": "rustc_mock"}, release_mode=True
        )
        assert py_cmd == ["python", str(sample_project / "main.py")]
        assert rs_cmd[:2] == ["rustc", str(sample_project / "main.rs")]
        assert "opt-level=3" in rs_cmd

    def test_multiple_language_support(self, sample_project, registro_aislado):
        registro_aislado.register(MockPythonStrategy)
        registro_aislado.register(MockRustStrategy)

        extensions = {
            ext for cls in registro_aislado.get_all().values() for ext in cls().supported_extensions
        }
        assert {".py", ".rs"} <= extensions

        info = ProjectAnalyzer(str(sample_project)).analyze()
        assert {"python", "rust"} <= {lang.lower() for lang in info["languages"]}


class TestRealWorldScenarios:
    """Compilación de verdad con las herramientas del sistema."""

    def test_proyecto_c_varios_archivos(self, proyecto_c):
        """Compilar main.c añade solo utils.c (lo deduce de los #include) y funciona."""
        requiere("gcc")
        salida = proyecto_c / ("app.exe" if os.name == "nt" else "app")

        result = CompilationEngine().compile(
            str(proyecto_c / "main.c"),
            {"name": "gcc", "command": "gcc", "type": "compiler"},
            output_path=str(salida),
        )

        assert result["success"], result["stderr"]
        ejecucion = subprocess.run([str(salida)], capture_output=True, text=True, timeout=10)
        assert ejecucion.stdout.strip() == "hola desde utils"

    def test_python_script(self, sample_project):
        """El intérprete se ejecuta con los imports del propio proyecto."""
        result = CompilationEngine().compile(
            str(sample_project / "main.py"),
            {"name": "mi_python", "command": sys.executable, "type": "interpreter"},
        )

        assert result["success"], result["stderr"]
        assert result["stdout"].strip() == "help"

    def test_python_script_to_executable(self, registro_aislado):
        registro_aislado.register(MockPythonStrategy)

        cmd, _, _ = CompilationEngine().build_package_command(
            "main.py", {"name": "python_mock"}, output_path="app.exe"
        )

        assert cmd == ["pyinstaller", "--onefile", "main.py"]


class TestErrorHandlingIntegration:
    """Errores que tienen que detectarse, no ocultarse."""

    def test_invalid_plugin_strategy(self, registro_aislado):
        """Una estrategia sin los métodos abstractos no se puede registrar."""

        class BadStrategy(CompilerStrategy):
            pass

        with pytest.raises(TypeError):
            registro_aislado.register(BadStrategy)

    def test_missing_plugin_export(self, tmp_path):
        """Un plugin sin STRATEGY_CLASS no se carga."""
        plugin = tmp_path / "sin_export.py"
        plugin.write_text(
            "from src.compilers.base import CompilerStrategy\n"
            "class Huerfana(CompilerStrategy):\n"
            "    tool_name = 'huerfana'\n"
            "    supported_extensions = ['.h']\n"
            "    def build_command(self, *args, **kwargs):\n"
            "        return [], None, []\n",
            encoding="utf-8",
        )

        assert PluginLoader.load_from_file(plugin) is None

    def test_herramienta_sin_soporte(self):
        with pytest.raises(ValueError):
            CompilationEngine().build_package_command("main.xyz", {"name": "no_existe"})

    def test_compilacion_fallida_informa(self, tmp_path):
        requiere("gcc")
        roto = tmp_path / "roto.c"
        roto.write_text("int main( { return 0; }\n")

        result = CompilationEngine().compile(
            str(roto), {"name": "gcc", "command": "gcc", "type": "compiler"}
        )

        assert not result["success"]
        assert result["returncode"] != 0
        assert "roto.c" in result["stderr"]
