"""
Portabilidad del camino de UN archivo (Linux, Windows y macOS).

Cada sistema se simula cambiando platform_info._PLATFORM. Lo que solo se puede comprobar
ejecutando en ese sistema (que CreateProcess acepte la ruta de un .cmd, la página de
códigos de la consola...) se prueba aquí hasta donde llega la lógica; ver el informe.
"""

import os
import sys
from unittest.mock import patch

import pytest

from src.compilers.base import native_output_path, static_library_paths
from src.compilers.built_in.gcc import GCCStrategy
from src.compilers.built_in.go import GoStrategy
from src.compilers.built_in.gpp import GPPStrategy
from src.compilers.built_in.java import JavaStrategy
from src.compilers.built_in.python import PythonStrategy
from src.compilers.plugins.clang import ClangStrategy
from src.compilers.plugins.electron_builder import ElectronBuilderStrategy
from src.compilers.plugins.electron_packager import ElectronPackagerStrategy
from src.compilers.plugins.pyinstaller import PyInstallerStrategy
from src.engine.compilation_engine import CompilationEngine
from src.engine.network_hints import network_hint
from src.utils import platform_info

LINUX, WINDOWS, MACOS = "linux", "win32", "darwin"


@pytest.fixture
def sistema(monkeypatch):
    """sistema("win32") simula Windows en platform_info."""

    def cambiar(nombre):
        monkeypatch.setattr(platform_info, "_PLATFORM", nombre)

    return cambiar


def which_falso(disponibles):
    """shutil.which que solo encuentra lo que hay en `disponibles` ({nombre: ruta})."""
    return lambda name, *a, **k: disponibles.get(name)


class TestNombresDeSalida:
    @pytest.mark.parametrize(
        "plataforma, tipo, esperado",
        [
            (LINUX, "exe", "app"),
            (WINDOWS, "exe", "app.exe"),
            (MACOS, "exe", "app"),
            (WINDOWS, "", "app.exe"),
            (LINUX, "so", "app.so"),
            (WINDOWS, "dll", "app.dll"),
            (MACOS, "dylib", "app.dylib"),
            (LINUX, "pyd", "app.so"),
            (WINDOWS, "pyd", "app.pyd"),
            (MACOS, "pyd", "app.so"),
            (LINUX, "obj", "app.o"),
            (WINDOWS, "obj", "app.obj"),
        ],
    )
    def test_native_output_path(self, sistema, plataforma, tipo, esperado):
        sistema(plataforma)
        assert native_output_path("app", tipo) == esperado

    def test_no_duplica_la_extension(self, sistema):
        sistema(WINDOWS)
        assert native_output_path("app.exe", "exe") == "app.exe"
        assert native_output_path("APP.EXE", "exe") == "APP.EXE"
        assert native_output_path("lib.dll", "dll") == "lib.dll"

    @pytest.mark.parametrize(
        "plataforma, objeto, libreria",
        [(LINUX, "m.o", "m.a"), (WINDOWS, "m.obj", "m.lib"), (MACOS, "m.o", "m.a")],
    )
    def test_libreria_estatica(self, sistema, plataforma, objeto, libreria):
        sistema(plataforma)
        assert static_library_paths("m") == (objeto, libreria)

    @pytest.mark.parametrize("estrategia", [GCCStrategy, GPPStrategy, ClangStrategy])
    def test_compiladores_c_iguales_en_cada_sistema(self, sistema, estrategia):
        """gcc, g++ y clang nombran igual la salida (antes gcc no añadía .exe ni .dll)."""
        sistema(WINDOWS)
        exe, _, _ = estrategia().build_command("src/main.c", output_type="exe")
        dll, _, _ = estrategia().build_command("src/main.c", "lib/x", output_type="dll")
        assert exe[exe.index("-o") + 1] == os.path.join("src", "main") + ".exe"
        assert dll[dll.index("-o") + 1] == "lib/x.dll"
        assert "-shared" in dll

        sistema(LINUX)
        exe, _, _ = estrategia().build_command("src/main.c", output_type="exe")
        assert exe[exe.index("-o") + 1] == os.path.join("src", "main")

    def test_rutas_con_espacios_son_un_solo_argumento(self, sistema):
        sistema(WINDOWS)
        ruta = r"C:\Mis proyectos\hola mundo.c"
        cmd, _, _ = GCCStrategy().build_command(ruta, r"C:\Mis proyectos\salida")
        assert ruta in cmd
        assert r"C:\Mis proyectos\salida.exe" in cmd


class TestOpcionesDeCompilacion:
    @pytest.fixture
    def fuente(self, tmp_path):
        archivo = tmp_path / "mod.c"
        archivo.write_text("int f(void) { return 1; }\n")
        return str(archivo)

    GCC = {"name": "gcc", "command": "gcc", "type": "compiler"}

    @pytest.mark.parametrize("tipo", ["so", "dll", "pyd"])
    def test_fpic_fuera_de_windows(self, sistema, fuente, tipo):
        sistema(LINUX)
        cmd, _, _ = CompilationEngine().build_compile_command(fuente, self.GCC, output_type=tipo)
        assert "-fPIC" in cmd

    @pytest.mark.parametrize("tipo", ["dll", "pyd"])
    def test_sin_fpic_en_windows(self, sistema, fuente, tipo):
        sistema(WINDOWS)
        cmd, _, _ = CompilationEngine().build_compile_command(fuente, self.GCC, output_type=tipo)
        assert "-fPIC" not in cmd

    def test_modulo_python_en_macos(self, sistema, fuente):
        """En macOS un módulo de Python no enlaza con libpython."""
        sistema(MACOS)
        cmd, _, _ = CompilationEngine().build_compile_command(fuente, self.GCC, output_type="pyd")
        i = cmd.index("-undefined")
        assert cmd[i + 1] == "dynamic_lookup"

        sistema(LINUX)
        cmd, _, _ = CompilationEngine().build_compile_command(fuente, self.GCC, output_type="pyd")
        assert "-undefined" not in cmd


class TestComandos:
    @pytest.mark.parametrize(
        "plataforma, instalados, esperado",
        [
            (WINDOWS, {"py": "py.exe", "python": "python.exe"}, ["py", "-3"]),
            (WINDOWS, {"python": "python.exe"}, ["python"]),
            (LINUX, {"python3": "/usr/bin/python3", "python": "/usr/bin/python"}, ["python3"]),
            (LINUX, {"python": "/usr/bin/python"}, ["python"]),
            (MACOS, {"python3": "/usr/bin/python3"}, ["python3"]),
        ],
    )
    def test_python_command(self, sistema, plataforma, instalados, esperado):
        sistema(plataforma)
        with patch("src.utils.platform_info.shutil.which", which_falso(instalados)):
            assert platform_info.python_command() == esperado

    def test_sin_python_en_el_path_usa_el_actual(self, sistema):
        sistema(LINUX)
        with patch("src.utils.platform_info.shutil.which", which_falso({})):
            assert platform_info.python_command() == [sys.executable]

    def test_estrategia_python(self, sistema):
        sistema(WINDOWS)
        with patch("src.utils.platform_info.shutil.which", which_falso({"py": "py.exe"})):
            cmd, _, _ = PythonStrategy().build_command("main.py")
        assert cmd == ["py", "-3", "main.py"]

    def test_pyinstaller_como_modulo(self, sistema):
        """Si el ejecutable no está en el PATH, se usa 'python -m PyInstaller'."""
        sistema(LINUX)
        with patch("src.utils.platform_info.shutil.which", which_falso({"python3": "x"})):
            cmd, _, _ = PyInstallerStrategy().build_package_command("main.py")
        assert cmd[:3] == ["python3", "-m", "PyInstaller"]

    def test_java_con_ruta_relativa(self):
        _, _, acciones = JavaStrategy().build_command("Main.java", "app.jar")
        assert acciones == [("jar", "app.jar", ".")]
        cmd, _, _ = JavaStrategy().build_package_command("Main.java")
        assert cmd[cmd.index("-C") + 1] == "."


class TestResolverEjecutables:
    def test_cmd_en_windows(self, sistema):
        sistema(WINDOWS)
        ruta = r"C:\Program Files\nodejs\npx.CMD"
        with patch("src.utils.platform_info.shutil.which", which_falso({"npx": ruta})):
            assert platform_info.resolve_command(["npx", "pkg", "a b.js"]) == [
                ruta,
                "pkg",
                "a b.js",
            ]

    def test_exe_en_windows_no_cambia(self, sistema):
        sistema(WINDOWS)
        with patch("src.utils.platform_info.shutil.which", which_falso({"gcc": r"C:\gcc.exe"})):
            assert platform_info.resolve_command(["gcc", "a.c"]) == ["gcc", "a.c"]

    def test_ruta_explicita_no_cambia(self, sistema):
        sistema(WINDOWS)
        assert platform_info.resolve_command([r"C:\tools\x.cmd"]) == [r"C:\tools\x.cmd"]

    def test_fuera_de_windows_no_cambia(self, sistema):
        sistema(LINUX)
        with patch("src.utils.platform_info.shutil.which", which_falso({"npx": "/x/npx.cmd"})):
            assert platform_info.resolve_command(["npx"]) == ["npx"]

    def test_prepare_command_no_usa_shell(self, sistema):
        """Sigue siendo una lista: nada se interpreta por un shell, ni con .cmd."""
        sistema(WINDOWS)
        with patch(
            "src.utils.platform_info.shutil.which", which_falso({"pkg": r"C:\n\pkg.cmd"})
        ):
            cmd, env = CompilationEngine.prepare_command(["pkg", "a & b.js"])
        assert cmd == [r"C:\n\pkg.cmd", "a & b.js"]
        assert env is None


class TestEntorno:
    def test_split_env_prefix(self):
        cmd, env = platform_info.split_env_prefix(
            ["env", "GOOS=linux", "GOARCH=arm64", "go", "build", "-o", "x=y", "m.go"]
        )
        assert cmd == ["go", "build", "-o", "x=y", "m.go"]
        assert env == {"GOOS": "linux", "GOARCH": "arm64"}

    def test_sin_prefijo(self):
        assert platform_info.split_env_prefix(["go", "build"]) == (["go", "build"], {})

    @pytest.mark.parametrize("plataforma", [LINUX, WINDOWS, MACOS])
    def test_go_compilacion_cruzada(self, sistema, plataforma):
        """En los tres sistemas el motor pasa GOOS/GOARCH como variables, sin 'env'."""
        sistema(plataforma)
        cmd, _, _ = GoStrategy().build_command("m.go", "out", target="linux-arm64")
        listo, env = CompilationEngine.prepare_command(cmd)
        assert listo[0] == "go"
        assert env["GOOS"] == "linux" and env["GOARCH"] == "arm64"
        assert env["PATH"] == os.environ["PATH"]  # el resto del entorno se conserva

    def test_variables_llegan_al_proceso(self):
        """Ejecución real: el prefijo env funciona sin el programa 'env'."""
        code, out, err = CompilationEngine()._run_subprocess(
            ["env", "PRUEBA_PORTABLE=hola", sys.executable, "-c",
             "import os; print(os.environ['PRUEBA_PORTABLE'])"]
        )
        assert (code, out.strip()) == (0, "hola"), err


class TestSalidaDeProgramas:
    def test_utf8(self):
        assert platform_info.decode_output("ñandú ✓".encode("utf-8")) == "ñandú ✓"

    def test_codificacion_del_sistema(self, sistema):
        sistema(LINUX)
        with patch("src.utils.platform_info.locale.getpreferredencoding", return_value="cp1252"):
            assert platform_info.decode_output("café".encode("cp1252")) == "café"

    def test_bytes_ilegibles_no_fallan(self, sistema):
        sistema(LINUX)
        with patch("src.utils.platform_info.locale.getpreferredencoding", return_value="ascii"):
            assert platform_info.decode_output(b"\xff\xfe ok").endswith(" ok")

    def test_vacio(self):
        assert platform_info.decode_output(b"") == platform_info.decode_output(None) == ""

    def test_ejecucion_real_con_bytes_no_utf8(self):
        """Antes, text=True con la codificación del sistema podía hacer fallar la compilación."""
        code, out, _ = CompilationEngine()._run_subprocess(
            [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'caf\\xe9\\n')"]
        )
        assert code == 0 and out.startswith("caf")

    def test_herramienta_que_no_existe(self):
        code, _, err = CompilationEngine()._run_subprocess(["herramienta-que-no-existe-xyz"])
        assert code == -1
        assert "No se encuentra 'herramienta-que-no-existe-xyz'" in err


class TestAccionesPosteriores:
    def test_cargo_en_windows_solo_exe(self, sistema, tmp_path):
        sistema(WINDOWS)
        debug = tmp_path / "target" / "debug"
        (debug / "deps").mkdir(parents=True)
        (debug / "app.exe").write_text("")
        (debug / "app.pdb").write_text("")
        (debug / "app.d").write_text("")
        (debug / "deps" / "app-1234.exe").write_text("")
        assert CompilationEngine._cargo_executables(str(tmp_path / "target")) == [
            str(debug / "app.exe")
        ]

    @pytest.mark.skipif(os.name == "nt", reason="permisos de ejecución POSIX")
    def test_cargo_en_linux(self, sistema, tmp_path):
        sistema(LINUX)
        release = tmp_path / "target" / "release"
        (release / "build" / "x").mkdir(parents=True)
        for nombre in ("app", "libapp.so", "app.d"):
            (release / nombre).write_text("")
            os.chmod(release / nombre, 0o755)
        (release / "build" / "x" / "build-script").write_text("")
        os.chmod(release / "build" / "x" / "build-script", 0o755)
        assert CompilationEngine._cargo_executables(str(tmp_path / "target")) == [
            str(release / "app")
        ]

    @pytest.mark.parametrize(
        "plataforma, instalados, esperado",
        [
            (LINUX, {"ar": "/usr/bin/ar"}, ["ar", "rcs", "m.a", "m.o"]),
            (MACOS, {"llvm-ar": "/x/llvm-ar"}, ["llvm-ar", "rcs", "m.a", "m.o"]),
            (WINDOWS, {"lib": r"C:\msvc\lib.exe"}, ["lib", "/nologo", "/OUT:m.lib", "m.obj"]),
            (LINUX, {"lib": "/x/lib"}, None),
        ],
    )
    def test_archivador(self, sistema, plataforma, instalados, esperado):
        sistema(plataforma)
        obj, lib = static_library_paths("m")
        with patch("src.engine.compilation_engine.shutil.which", which_falso(instalados)):
            assert CompilationEngine._archiver_command(obj, lib) == esperado


class TestElectron:
    def test_package_json_en_carpeta_superior(self, tmp_path):
        (tmp_path / "package.json").write_text("{}")
        (tmp_path / "node_modules" / "dep").mkdir(parents=True)
        (tmp_path / "node_modules" / "dep" / "package.json").write_text("{}")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "main.js").write_text("")

        cmd, cwd, _ = ElectronBuilderStrategy().build_package_command(
            str(tmp_path / "src" / "main.js")
        )

        assert cwd == str(tmp_path)  # no el de node_modules
        assert cmd[:2] == ["npx", "electron-builder"]

    def test_nunca_publica(self, tmp_path):
        """--publish sube a GitHub con un token: compilar en release no debe publicar."""
        (tmp_path / "package.json").write_text("{}")
        (tmp_path / "main.js").write_text("")

        cmd, _, _ = ElectronBuilderStrategy().build_package_command(
            str(tmp_path / "main.js"), release_mode=True
        )

        assert cmd[cmd.index("--publish") + 1] == "never"

    def test_sin_npx_hay_comando_y_el_motor_lo_explica(self):
        with patch("shutil.which", return_value=None):
            cmd, _, _ = ElectronPackagerStrategy().build_package_command("app/main.js")
        assert cmd[0] == "npx"
        assert "npx" in CompilationEngine.missing_tool_message(cmd)


class TestSinInternet:
    """Se ejecuta y, si el error es de red, se explica qué faltaba (sin llamar a servidores)."""

    @pytest.mark.parametrize(
        "cmd, palabra",
        [
            (["npx", "@electron/packager", "."], "@electron/packager"),
            (["npx.cmd", "electron-builder"], "electron-builder"),
            (["pkg", "main.js"], "binarios base"),
            (["python3", "-m", "build", "--wheel"], "--no-isolation"),
            (["cargo", "build"], "--offline"),
            (["wasm-pack", "build"], "no-install"),
            (["pyoxidizer", "build"], "distribución de Python"),
            (["dotnet", "publish"], "--no-restore"),
            (["go", "build", "m.go"], "go mod vendor"),
        ],
    )
    def test_explica_que_faltaba(self, cmd, palabra):
        assert palabra in network_hint(cmd)

    def test_solo_con_errores_de_red(self):
        assert CompilationEngine.explain_failure(["cargo", "build"], "error[E0308]: mismatched") == ""
        hint = CompilationEngine.explain_failure(
            ["cargo", "build"], "error: failed to download: Could not resolve host: index.crates.io"
        )
        assert "--offline" in hint

    def test_compile_anade_la_explicacion(self):
        """Ejecución real de un comando que falla con un error de red."""
        script = "import sys; print('getaddrinfo ENOTFOUND registry.npmjs.org', file=sys.stderr); sys.exit(1)"
        code, _, err = CompilationEngine()._run_subprocess([sys.executable, "-c", script])
        assert code == 1
        assert "ENOTFOUND" in err and "Sin conexión a internet" in err
