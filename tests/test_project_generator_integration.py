"""
Pruebas de integración de la generación de proyectos.

Flujo real: ProjectAnalyzer analiza el código y ProjectGenerator devuelve los archivos de
build que faltan ({nombre: contenido}, sin escribirlos). La IA es opcional: se sustituye
AIClient.chat para no depender de ningún proveedor.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from src.compilers.registry import CompilerRegistry
from src.detector.language_detector import LanguageDetector
from src.proyect_editor.project_analyzer import ProjectAnalyzer
from src.proyect_editor.project_generator import ProjectGenerator


@pytest.fixture
def proyecto_c(tmp_path):
    """Proyecto C sin archivos de build: main.c usa una función de utils.c."""
    (tmp_path / "main.c").write_text(
        '#include <stdio.h>\n#include "utils.h"\nint main(void) { hola(); return 0; }\n'
    )
    (tmp_path / "utils.h").write_text("void hola(void);\n")
    (tmp_path / "utils.c").write_text(
        '#include <stdio.h>\nvoid hola(void) { puts("hola"); }\n'
    )
    return tmp_path


@pytest.fixture
def info_c(proyecto_c):
    return ProjectAnalyzer(str(proyecto_c)).analyze()


def con_ia(respuesta):
    """ProjectGenerator con IA cuyo chat devuelve `respuesta`."""
    generator = ProjectGenerator(use_ai=True, provider="openai", api_key="test_key")
    generator.ai_client.client = MagicMock()  # como si el cliente se hubiera conectado
    generator.ai_client.chat = MagicMock(return_value=respuesta)
    return generator


class TestProjectGenerationFlow:
    """Análisis + generación sin IA."""

    def test_analyze_and_generate_configs(self, proyecto_c, info_c):
        assert info_c["main_language"] == "c"
        assert info_c["project_type"] == "application"

        files = ProjectGenerator().generate_config_files(info_c)

        assert {"Makefile", "CMakeLists.txt", ".gitignore"} <= set(files)
        # El Makefile compila las dos fuentes y enlaza un solo ejecutable
        assert "main.c" in files["Makefile"]
        assert "utils.c" in files["Makefile"]
        # Generar no escribe nada en el proyecto
        assert not (proyecto_c / "Makefile").exists()

    def test_archivos_generados_llevan_marca(self, info_c):
        """Los archivos generados llevan la huella que permite detectar ediciones."""
        files = ProjectGenerator().generate_config_files(info_c)
        assert files["Makefile"].startswith("# Generado por Compilador Profesional")

    def test_proyecto_python(self, tmp_path):
        (tmp_path / "main.py").write_text(
            "from utils import ayuda\nif __name__ == '__main__':\n    print(ayuda())\n"
        )
        (tmp_path / "utils.py").write_text("def ayuda():\n    return 'ayuda'\n")

        info = ProjectAnalyzer(str(tmp_path)).analyze()
        files = ProjectGenerator().generate_config_files(info)

        assert info["main_language"] == "python"
        assert any(f.endswith("main.py") for f in info["main_files"])
        assert ".gitignore" in files


class TestGeneracionConIA:
    """La IA completa lo deducido del código; con prompt propio, manda la IA."""

    RESPUESTA = "--- Makefile ---\n# Makefile de la IA\nall:\n\tcc main.c utils.c\n--- FIN ---"

    def test_sin_prompt_manda_el_analisis(self, info_c):
        files = con_ia(self.RESPUESTA).generate_config_files(info_c)

        assert "Makefile de la IA" not in files["Makefile"]
        assert "CMakeLists.txt" in files

    def test_con_prompt_manda_la_ia(self, info_c):
        generator = con_ia(self.RESPUESTA)

        files = generator.generate_config_files(info_c, custom_prompt="Usa un Makefile simple")

        assert "Makefile de la IA" in files["Makefile"]
        assert "CMakeLists.txt" in files  # lo demás sigue saliendo del análisis
        prompt = generator.ai_client.chat.call_args.kwargs["messages"][-1]["content"]
        assert "Usa un Makefile simple" in prompt

    def test_ia_sin_respuesta(self, info_c):
        files = con_ia(None).generate_config_files(info_c, custom_prompt="algo")
        assert {"Makefile", "CMakeLists.txt"} <= set(files)


class TestMejoraConIA:
    """enhance_files_with_ai: la IA devuelve JSON con archivos y comando de build."""

    EXISTENTES = {"Makefile": 'all:\n\t@echo "Makefile básico"\n'}

    def test_config_improvement_workflow(self, info_c):
        mejorado = "all: program\nprogram:\n\tgcc -o program main.c utils.c\nclean:\n\trm -f program\n"
        respuesta = json.dumps(
            {
                "files": {"Makefile": mejorado},
                "build_command": {"command": "make", "description": "Compila con make"},
            }
        )

        result = con_ia(respuesta).enhance_files_with_ai(info_c, self.EXISTENTES)

        assert result["files"]["Makefile"] == mejorado
        assert result["build_command"]["command"] == "make"

    def test_json_invalido_conserva_los_archivos(self, info_c):
        result = con_ia("no es JSON").enhance_files_with_ai(info_c, self.EXISTENTES)

        assert result["files"] == self.EXISTENTES
        assert result["build_command"] is None

    def test_sin_ia_conserva_los_archivos(self, info_c):
        result = ProjectGenerator().enhance_files_with_ai(info_c, self.EXISTENTES)

        assert result == {"files": self.EXISTENTES, "build_command": None}

    def test_no_envia_secretos(self, info_c):
        """La API key nunca va en lo que se manda a la IA."""
        generator = con_ia(json.dumps({"files": {}}))

        generator.enhance_files_with_ai(info_c, self.EXISTENTES)

        enviado = json.dumps(generator.ai_client.chat.call_args.kwargs["messages"])
        assert "test_key" not in enviado


class TestLanguageDetectionIntegration:
    """Detección de lenguaje por extensión y estrategias disponibles."""

    @pytest.mark.parametrize(
        "archivo, lenguaje",
        [("main.c", "C"), ("utils.py", "Python"), ("app.js", "JavaScript"), ("main.rs", "Rust")],
    )
    def test_detect_language_from_files(self, archivo, lenguaje):
        assert LanguageDetector.detect(archivo)["language"] == lenguaje

    def test_extension_desconocida(self):
        assert LanguageDetector.detect("datos.xyz123") is None

    @pytest.mark.parametrize("ext", [".c", ".py", ".rs", ".go"])
    def test_get_tools_for_language(self, ext):
        tools = [
            name
            for name, cls in CompilerRegistry.get_all().items()
            if ext in cls().supported_extensions
        ]
        assert tools, f"ninguna estrategia compila {ext}"


class TestPlantillas:
    """Sin proyecto que analizar se usan las plantillas por lenguaje."""

    def test_plantilla_sin_analisis(self, tmp_path):
        info = {"project_dir": str(tmp_path / "vacio"), "main_language": "python"}

        with patch.object(ProjectGenerator, "_generate_from_analysis", return_value=None):
            files = ProjectGenerator().generate_config_files(info)

        assert files, "sin análisis debería devolver al menos una plantilla"
