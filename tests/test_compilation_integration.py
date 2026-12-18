"""
Pruebas de integración del motor de compilación con estrategias registradas.

CompilationEngine.build_command_for(file_path, tool, ...) elige la estrategia por
tool["name"] en CompilerRegistry; si no hay, usa el comando de .compilador y, si tampoco,
el fallback por tipo de herramienta (compiler / interpreter).
"""

import os
from typing import Any, List, Optional, Tuple
from unittest.mock import Mock

import pytest

from src.compilers.base import CompilerStrategy
from src.engine.compilation_engine import CompilationEngine


class MockCCompilerStrategy(CompilerStrategy):
    """Estrategia simulada de compilador C."""

    @property
    def tool_name(self) -> str:
        return "gcc_mock"

    @property
    def supported_extensions(self) -> List[str]:
        return [".c", ".cpp"]

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        cmd = ["gcc", "-c", file_path]
        if output_path:
            cmd.extend(["-o", output_path])
        if release_mode:
            cmd.append("-O3")
        cmd.extend(extra_args or [])
        return cmd, None, []

    def build_package_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        return ["gcc", "-shared", "-o", output_path or "output.dll", file_path], None, []


class MockPythonStrategy(CompilerStrategy):
    """Estrategia simulada de Python."""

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
        return ["python", "-m", "PyInstaller", "--onefile", file_path], None, []


GCC_MOCK = {"name": "gcc_mock"}
PYTHON_MOCK = {"name": "python_mock"}


@pytest.fixture
def engine(registro_aislado):
    registro_aislado.register(MockCCompilerStrategy)
    registro_aislado.register(MockPythonStrategy)
    return CompilationEngine()


class TestCompilationEngine:
    """El motor delega en la estrategia registrada."""

    def test_engine_initialization(self):
        engine = CompilationEngine()
        assert engine.project_dir == os.getcwd()
        assert engine.config is None

    def test_build_command_creation(self, engine):
        cmd, cwd, post_actions = engine.build_command_for(
            "test.c", GCC_MOCK, output_path="test.exe", release_mode=True
        )

        assert cmd == ["gcc", "-c", "test.c", "-o", "test.exe", "-O3"]
        assert cwd is None
        assert post_actions == []

    def test_build_command_with_extra_args(self, engine):
        cmd, _, _ = engine.build_command_for(
            "main.cpp", GCC_MOCK, output_path="app.exe", extra_args=["-Wall", "-Wextra", "-std=c++17"]
        )

        assert cmd[-3:] == ["-Wall", "-Wextra", "-std=c++17"]
        assert "main.cpp" in cmd

    def test_build_package_command(self, engine):
        cmd, _, _ = engine.build_package_command("script.py", PYTHON_MOCK, output_path="script.exe")
        assert cmd == ["python", "-m", "PyInstaller", "--onefile", "script.py"]

    def test_build_package_command_sin_herramienta(self, engine):
        with pytest.raises(ValueError, match="no soportada"):
            engine.build_package_command("script.xyz", {"name": "no_registrada"})

    def test_get_build_command_from_config(self):
        engine = CompilationEngine()
        engine.config = Mock()
        engine.config.get_build_command_for_language = Mock(return_value="gcc -c")

        assert engine._get_build_command_from_config("c") == "gcc -c"
        engine.config.get_build_command_for_language.assert_called_once_with("c")

    def test_sin_config_no_hay_comando(self):
        assert CompilationEngine()._get_build_command_from_config("c") is None

    def test_comando_de_compilador_con_marcadores(self, engine):
        """Sin estrategia, se usa el comando de .compilador sustituyendo {file} y {output}."""
        engine.config = Mock()
        engine.config.get_build_command_for_language = Mock(
            return_value="mycc {file} -o {output}"
        )

        cmd, _, _ = engine.build_command_for(
            "main.c", {"name": "no_registrada"}, output_path="app"
        )

        assert cmd == ["mycc", "main.c", "-o", "app"]
        engine.config.get_build_command_for_language.assert_called_once_with("c")


class TestCompilationScenarios:
    """Escenarios con archivos reales."""

    def test_compile_c_file_command(self, engine, tmp_path):
        source = tmp_path / "prog.c"
        source.write_text("int main() { return 0; }")

        cmd, _, _ = engine.build_command_for(str(source), GCC_MOCK, output_path="output.exe")

        assert cmd[:3] == ["gcc", "-c", str(source)]
        assert "output.exe" in cmd

    def test_compile_python_script(self, engine, tmp_path):
        script = tmp_path / "script.py"
        script.write_text("print('hola')")

        cmd, _, _ = engine.build_command_for(str(script), PYTHON_MOCK, output_type="pyd")

        assert cmd == ["python", str(script)]

    @pytest.mark.parametrize("output_type", ["exe", "dll", "so", "a", "lib", "jar"])
    def test_different_output_types(self, engine, output_type):
        cmd, _, _ = engine.build_command_for(
            "test.c", GCC_MOCK, output_path=f"test.{output_type}", output_type=output_type
        )
        assert f"test.{output_type}" in cmd

    def test_release_mode_flag(self, engine):
        debug, _, _ = engine.build_command_for("test.c", GCC_MOCK, output_path="t")
        release, _, _ = engine.build_command_for(
            "test.c", GCC_MOCK, output_path="t", release_mode=True
        )

        assert "-O3" not in debug
        assert "-O3" in release


class TestToolDetectionIntegration:
    """Búsqueda de estrategias por nombre y extensión."""

    def test_detect_tool_by_extension(self, engine, registro_aislado):
        assert ".cpp" in registro_aislado.get("gcc_mock").supported_extensions
        assert ".py" in registro_aislado.get("python_mock").supported_extensions

    def test_multiple_tools_same_extension(self, registro_aislado):
        """Varias estrategias reales compilan C (gcc, clang...)."""
        tools = [
            name
            for name, cls in registro_aislado.get_all().items()
            if ".c" in cls().supported_extensions
        ]
        assert {"gcc", "clang"} <= set(tools)


class TestCompilationEdgeCases:
    """Herramientas sin estrategia: fallback por tipo."""

    def test_tool_not_registered(self, engine):
        """Ni estrategia, ni .compilador, ni tipo conocido: no hay comando."""
        assert engine.build_command_for("test.c", {"name": "no_registrada"}) == (None, None, [])

    def test_fallback_compilador(self, engine):
        tool = {"name": "mycc", "command": "mycc", "type": "compiler"}

        cmd, _, _ = engine.build_command_for(
            "main.c", tool, output_path="app", extra_args=["-Wall"]
        )

        assert cmd == ["mycc", "main.c", "-o", "app" + (".exe" if os.name == "nt" else ""), "-Wall"]

    def test_fallback_libreria_compartida(self, engine):
        tool = {"name": "mycc", "command": "mycc", "type": "compiler"}

        cmd, _, _ = engine.build_command_for("lib.c", tool, output_path="lib", output_type="so")

        assert "-shared" in cmd
        assert cmd[-1] == "lib.so"

    def test_fallback_no_pisa_la_fuente(self, engine):
        tool = {"name": "mycc", "command": "mycc", "type": "compiler"}

        cmd, _, _ = engine.build_command_for("main.c", tool, output_path="main.c")

        assert cmd[-1] != "main.c"

    def test_fallback_interprete(self, engine):
        tool = {"name": "myinterp", "command": "myinterp", "type": "interpreter"}

        cmd, _, _ = engine.build_command_for("run.xyz", tool, extra_args=["--fast"])

        assert cmd == ["myinterp", "run.xyz", "--fast"]
