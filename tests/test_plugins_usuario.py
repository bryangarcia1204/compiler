"""
Plugins en la carpeta del usuario (<CONFIG_DIR>/plugins) en lugar de dentro del programa.

CONFIG_DIR se calcula al importar, así que cada prueba ejecuta Python en un proceso aparte
con otro HOME (y APPDATA, que es lo que se usa en Windows).
"""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from src.compilers.plugin_paths import BUNDLED_DIR, BUNDLED_IDS

RAIZ = Path(__file__).resolve().parent.parent

PLUGIN = textwrap.dedent(
    """
    from src.compilers.base import CompilerStrategy

    class Mio(CompilerStrategy):
        tool_name = "{tool}"
        supported_extensions = [".mio"]

        def build_command(self, file_path, *args, **kwargs):
            return ["{tool}", file_path], None, []

    STRATEGY_CLASS = Mio
    """
)


def config_dir(home: Path) -> Path:
    if sys.platform == "win32":
        return home / "AppData" / "compilador"
    return home / ".config" / "compilador"


def ejecutar(home: Path, codigo: str) -> dict:
    """Ejecuta `codigo` con otro HOME; lo que imprime en la última línea es JSON."""
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData"),
        "QT_QPA_PLATFORM": "offscreen",
    }
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(codigo)],
        cwd=RAIZ,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.fixture
def home(tmp_path):
    (tmp_path / "AppData").mkdir()
    return tmp_path


def test_lista_de_incluidos_al_dia():
    """BUNDLED_IDS coincide con los plugins que trae el programa."""
    en_disco = {p.stem for p in BUNDLED_DIR.glob("*.py") if not p.name.startswith("_")}
    # Si falla porque sobra uno: es un plugin nuevo que hay que añadir a BUNDLED_IDS (o
    # uno que instaló una versión antigua en esta carpeta)
    assert en_disco == BUNDLED_IDS


def test_install_local_va_a_la_carpeta_del_usuario(home):
    datos = ejecutar(
        home,
        f"""
        import json
        from src.plugins_market.plugin_manager import PluginManager
        from src.compilers.registry import CompilerRegistry
        from src.compilers.plugin_paths import user_plugins_dir
        ok = PluginManager().install_local_plugin("mio", {PLUGIN.format(tool="mio")!r})
        print(json.dumps({{
            "ok": ok,
            "carpeta": str(user_plugins_dir()),
            "registrado": CompilerRegistry.get("mio") is not None,
        }}))
        """,
    )
    assert datos["ok"] and datos["registrado"]
    assert Path(datos["carpeta"]) == config_dir(home) / "plugins"
    assert (config_dir(home) / "plugins" / "mio.py").is_file()
    assert not (BUNDLED_DIR / "mio.py").exists()  # el programa no se toca


def test_se_carga_al_arrancar(home):
    """Un plugin ya instalado en la carpeta del usuario se registra solo."""
    carpeta = config_dir(home) / "plugins"
    carpeta.mkdir(parents=True)
    (carpeta / "mio.py").write_text(PLUGIN.format(tool="mio"), encoding="utf-8")

    datos = ejecutar(
        home,
        """
        import json
        from src.compilers.registry import CompilerRegistry
        s = CompilerRegistry.get("mio")
        print(json.dumps({"cmd": s.build_command("a.mio")[0] if s else None,
                          "errores": CompilerRegistry.load_errors}))
        """,
    )
    assert datos["cmd"] == ["mio", "a.mio"]
    assert datos["errores"] == {}


def test_no_sustituye_a_un_incluido(home):
    """Un clang.py del usuario no reemplaza al clang incluido."""
    carpeta = config_dir(home) / "plugins"
    carpeta.mkdir(parents=True)
    (carpeta / "clang.py").write_text(PLUGIN.format(tool="clang"), encoding="utf-8")

    datos = ejecutar(
        home,
        """
        import json
        from src.compilers.registry import CompilerRegistry
        print(json.dumps({"clase": type(CompilerRegistry.get("clang")).__name__}))
        """,
    )
    assert datos["clase"] == "ClangStrategy"


@pytest.mark.parametrize("metodo", ["install_local_plugin", "install_plugin"])
def test_rechaza_ids_de_incluidos(home, metodo):
    args = '("pkg", "X = 1")' if metodo == "install_local_plugin" else '("pkg")'
    datos = ejecutar(
        home,
        f"""
        import json
        from src.plugins_market.plugin_manager import PluginManager
        print(json.dumps({{"ok": PluginManager().{metodo}{args}}}))
        """,
    )
    assert datos["ok"] is False
    assert not (config_dir(home) / "plugins" / "pkg.py").exists()


def test_no_desinstala_un_incluido(home):
    datos = ejecutar(
        home,
        """
        import json
        from src.plugins_market.plugin_manager import PluginManager
        m = PluginManager()
        m.load_all_plugins()  # los incluidos quedan en el registro como instalados
        print(json.dumps({"ok": m.uninstall_plugin("clang")}))
        """,
    )
    assert datos["ok"] is False
    assert (BUNDLED_DIR / "clang.py").is_file()


def test_desinstalar_uno_del_usuario(home):
    datos = ejecutar(
        home,
        f"""
        import json
        from src.plugins_market.plugin_manager import PluginManager
        m = PluginManager()
        m.install_local_plugin("mio", {PLUGIN.format(tool="mio")!r})
        print(json.dumps({{"ok": m.uninstall_plugin("mio")}}))
        """,
    )
    assert datos["ok"] is True
    assert not (config_dir(home) / "plugins" / "mio.py").exists()


def test_plugin_antiguo_en_la_carpeta_del_programa(home, tmp_path_factory):
    """Los instalados por versiones anteriores dentro del programa siguen funcionando."""
    antigua = tmp_path_factory.mktemp("programa_antiguo")
    (antigua / "viejo.py").write_text(PLUGIN.format(tool="viejo"), encoding="utf-8")

    datos = ejecutar(
        home,
        f"""
        import json
        from pathlib import Path
        from src.compilers import plugin_paths
        plugin_paths.BUNDLED_DIR = Path({str(antigua)!r})
        from src.plugins_market.plugin_loader import PluginLoader
        ok = PluginLoader.load_plugin_by_id("viejo")
        from src.compilers.registry import CompilerRegistry
        print(json.dumps({{"ok": ok, "registrado": CompilerRegistry.get("viejo") is not None}}))
        """,
    )
    assert datos == {"ok": True, "registrado": True}
    assert (antigua / "viejo.py").is_file()  # no se mueve ni se borra
