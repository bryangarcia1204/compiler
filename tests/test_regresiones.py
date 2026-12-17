"""Pruebas de regresión: cada una reproduce un fallo real ya corregido."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from src.builder.build_orchestrator import BuildOrchestrator
from src.compilers.registry import CompilerRegistry
from src.config.compilador_config import CompiladorConfig
from src.detector import compiler_detector
from src.detector.compiler_detector import CompilerDetector
from src.engine.compilation_engine import CompilationEngine
from src.plugins_market.market_client import MarketClient
from src.plugins_market.plugin_loader import PluginLoader
from src.plugins_market.plugin_manager import PluginManager
from src.utils.ai_client import AIClient
from src.utils.args import split_args
from src.utils.file_utils import write_with_backup

ROOT = Path(__file__).resolve().parent.parent
GCC = {"name": "GCC", "command": "gcc", "type": "compiler"}


def run(*args, **kwargs):
    return subprocess.run(
        [sys.executable, *args], cwd=ROOT, capture_output=True, text=True, timeout=120, **kwargs
    )


# ── Arranque ──


def test_punto_de_entrada_cli():
    assert "src.cli.cli:main" in (ROOT / "setup.py").read_text(encoding="utf-8")
    assert run("-c", "from src.cli.cli import main").returncode == 0


def test_cli_no_necesita_qt():
    code = "import sys; sys.modules['PyQt5'] = None; import src.cli.cli as c; " + (
        "sys.argv = ['x', 'list-tools']; c.main()"
    )
    result = run("-c", code)
    assert result.returncode == 0, result.stderr


def test_gui_arranca():
    code = (
        "import sys; from PyQt5.QtWidgets import QApplication; app = QApplication([]); "
        "import compilador_gui; from src.main import MainWindow; MainWindow()"
    )
    result = run("-c", code, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert result.returncode == 0, result.stderr


# ── Motor ──


@pytest.mark.parametrize("command", ["mycc", "cl", "zig"])
def test_fallback_no_invierte_entrada_y_salida(command):
    tool = {"name": "desconocida", "command": command, "type": "compiler"}
    cmd, _, _ = CompilationEngine().build_command_for("a.c", tool, "out", [], "exe")
    assert "a.c" in cmd
    assert cmd[cmd.index("a.c") - 1] != "-o"


def test_fallback_no_escribe_sobre_la_fuente():
    tool = {"name": "desconocida", "command": "mycc", "type": "compiler"}
    cmd, _, _ = CompilationEngine().build_command_for("fuente", tool, None, [], "bin")
    assert cmd[cmd.index("-o") + 1] != "fuente"


@pytest.mark.parametrize("name,expected", [("Rustc", "rust"), ("Cargo", "rust"), ("Node.js", "node")])
def test_alias_de_estrategias(name, expected):
    assert CompilerRegistry.get(name).tool_name == expected


@pytest.mark.skipif(not (shutil.which("gcc") and shutil.which("ar")), reason="requiere gcc y ar")
def test_libreria_estatica_se_crea(tmp_path):
    src = tmp_path / "con.ar" / "x.c"
    src.parent.mkdir()
    src.write_text("int f(void){return 1;}\n")
    out = src.parent / "libx.a"
    result = CompilationEngine().compile(str(src), GCC, str(out), [], "a")
    assert result["success"], result["stderr"]
    assert out.read_bytes().startswith(b"!<arch>")


def test_fallo_en_accion_posterior_no_es_exito(tmp_path):
    engine = CompilationEngine()
    with patch.object(engine, "_run_subprocess", return_value=(0, "", "")), patch(
        "src.engine.compilation_engine.shutil.which", return_value=None
    ):
        result = engine.compile(str(tmp_path / "x.c"), GCC, str(tmp_path / "x.a"), [], "a")
    assert not result["success"]
    assert "ar" in result["stderr"]


# ── Configuración ──


def test_config_no_se_comparte_entre_proyectos(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    CompiladorConfig(tmp_path / "a").set("ai.api_key", "SECRETO")
    CompiladorConfig(tmp_path / "b")
    assert "SECRETO" not in (tmp_path / "b" / ".compilador").read_text(encoding="utf-8")


def test_secretos_no_llegan_a_la_ia(tmp_path):
    config = CompiladorConfig(tmp_path)
    config.set("ai.api_key", "SECRETO1")
    config.set("env", {"TOKEN": "SECRETO2"})
    client = MagicMock()
    client.chat.return_value = yaml.dump({"ai": {"api_key": ""}, "project": {"type": "cli"}})
    assert config.enhance_with_ai(client)
    assert "SECRETO" not in str(client.chat.call_args)
    assert config.get("ai.api_key") == "SECRETO1"
    assert config.get("env.TOKEN") == "SECRETO2"
    assert config.get("project.type") == "cli"


def test_respuesta_invalida_de_la_ia_no_rompe_la_config(tmp_path):
    client = MagicMock()
    client.chat.return_value = "solo texto"
    assert CompiladorConfig(tmp_path).enhance_with_ai(client) is False


def test_comando_auto_no_se_ejecuta(tmp_path):
    config = CompiladorConfig(tmp_path)
    config.config["targets"][0]["steps"] = [{"language": "c", "command": "auto"}]
    assert config.get_build_command_for_language("c") is None


# ── IA local ──


@pytest.mark.parametrize("provider", ["qwen-code", "tinyllama"])
def test_proveedor_local_se_inicia_sin_api_key(provider):
    client = AIClient(provider=provider)
    assert client.is_local and not client.is_available()


def test_chat_local():
    client = AIClient(provider="qwen-code")
    client.client = MagicMock()
    client.client.create_chat_completion.return_value = {
        "choices": [{"message": {"content": "a\n\nb"}}]
    }
    assert client.is_available()
    assert client.chat([{"role": "user", "content": "hola"}]) == "a\n\nb"


def test_proveedor_desconocido():
    with pytest.raises(ValueError, match="desconocido"):
        AIClient(provider="nadie")


# ── Resultados correctos ──


def test_build_sin_pasos_falla(tmp_path):
    assert BuildOrchestrator(str(tmp_path)).run() is False


def test_generate_guarda_copia(tmp_path):
    target = tmp_path / "Makefile"
    target.write_text("original")
    backup = write_with_backup(str(target), "nuevo")
    assert Path(backup).read_text() == "original"
    assert target.read_text() == "nuevo"
    assert write_with_backup(str(target), "nuevo") is None


def test_deteccion_sin_modulo_cpp():
    with patch.object(compiler_detector.shutil, "which", side_effect=lambda c: c == "gcc"), patch.object(
        compiler_detector, "_get_version", return_value="1"
    ):
        assert [t["name"] for t in compiler_detector._detect_basic_tools()] == ["GCC"]


def test_no_elige_una_herramienta_de_otro_lenguaje():
    cargo = {"name": "Cargo", "extensions": [".rs"], "type": "compiler"}
    with patch.object(CompilerDetector, "get_all_tools", return_value=[cargo]):
        assert CompilerDetector.get_tool_for_file("x.c") is None


def test_worker_pasa_el_target():
    from src.main import CompileWorker

    engine = MagicMock()
    engine.build_compile_command.return_value = (None, None, [])
    CompileWorker(engine, "a.c", GCC, None, [], "exe", target="linux-arm64").run()
    assert engine.build_compile_command.call_args.args[-1] == "linux-arm64"


def test_split_args_respeta_comillas():
    assert split_args('-I "mi ruta/include" -O2') == ["-I", "mi ruta/include", "-O2"]
    assert split_args(None) == []
    with pytest.raises(ValueError):
        split_args('"abierta')


# ── Plugins ──


@pytest.mark.parametrize("plugin_id", ["../../main", "a/b", "", "a.b"])
def test_id_de_plugin_no_puede_ser_una_ruta(plugin_id):
    assert PluginManager().install_plugin(plugin_id) is False
    assert PluginManager().install_local_plugin(plugin_id, "x = 1") is False


def test_hash_del_plugin():
    def client(sha):
        c = MarketClient()
        c._cache = {"plugins": [{"id": "p", "content": "codigo", "sha256": sha}]}
        return c

    good = hashlib.sha256(b"codigo").hexdigest()
    assert client(good).download_plugin("p") == "codigo"
    assert client("0" * 64).download_plugin("p") is None


def test_descarga_solo_por_https():
    c = MarketClient()
    c._cache = {"plugins": [{"id": "p", "download_url": "http://x/p.py", "content": "codigo"}]}
    assert c.download_plugin("p") is None


def test_descargar_plugin_lo_quita_del_registro():
    assert PluginLoader.load_plugin_by_id("pkg")
    try:
        assert PluginLoader.unload_plugin("pkg")
        assert CompilerRegistry.get("pkg") is None
    finally:
        PluginLoader.load_plugin_by_id("pkg")
