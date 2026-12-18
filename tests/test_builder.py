"""Compilación de proyectos completos: análisis, orden, configuración generada y ejecución real."""

import os
import shutil
import subprocess
import sys
import time

import pytest
import yaml

from src.builder import toolchain as tc
from src.builder.build_orchestrator import BuildOrchestrator
from src.builder.configgen import generate, is_generated
from src.builder.model import BuildPlanError, BuildStep, Component, topological_order
from src.builder.offline import is_network_error, offline_variant
from src.builder.planner import analyze, plan_steps
from src.builder.project import sync
from src.engine.compilation_engine import CompilationEngine
from src.proyect_editor.project_analyzer import ProjectAnalyzer
from src.utils import install_hints
from src.utils.target_manager import ArchTarget, OSTarget, _host_arch, _host_os

needs_gcc = pytest.mark.skipif(
    not (shutil.which("gcc") and shutil.which("g++")), reason="requiere gcc y g++"
)
needs_make = pytest.mark.skipif(not shutil.which("make"), reason="requiere make")


def project(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return str(root)


def build(root, **options):
    events = []
    orchestrator = BuildOrchestrator(root, on_event=lambda k, s, t: events.append((k, s.name)))
    orchestrator.create_pipeline(**options)
    ok = orchestrator.run()
    return ok, orchestrator, events


def components(root):
    return {c.name: c for c in analyze(root).components}


CALC = {
    "src/main.c": '#include <stdio.h>\n#include "calc/ops.h"\n#include "util.h"\n'
    'int main(void) { printf("%d %.1f\\n", add(2, 3), root(16)); return 0; }\n',
    "src/calc/ops.c": '#include "calc/ops.h"\nint add(int a, int b) { return a + b; }\n',
    "include/calc/ops.h": "#ifndef OPS_H\n#define OPS_H\nint add(int a, int b);\n#endif\n",
    "include/util.h": "#pragma once\ndouble root(double x);\n",
    "lib/helpers.c": '#include <math.h>\n#include "util.h"\ndouble root(double x) { return sqrt(x); }\n',
    "tests/test_ops.c": '#include "calc/ops.h"\nint main(void) { return add(1, 1) != 2; }\n',
}

SEVERAL = {
    "apps/server/main.cpp": '#include "core/log.hpp"\n#include "net.hpp"\n'
    "int main() { log_line(port()); }\n",
    "apps/server/net.cpp": '#include "net.hpp"\nint port() { return 80; }\n',
    "apps/server/net.hpp": "#pragma once\nint port();\n",
    "apps/client/main.cpp": '#include "core/log.hpp"\nint main() { log_line(7); }\n',
    "core/log.hpp": "#pragma once\nvoid log_line(int x);\n",
    "core/log.cpp": '#include "log.hpp"\n#include <iostream>\n#include "fmt.h"\n'
    'void log_line(int x) { std::cout << twice(x) << "\\n"; }\n',
    "core/fmt.h": '#pragma once\n#ifdef __cplusplus\nextern "C" {\n#endif\n'
    "int twice(int x);\n#ifdef __cplusplus\n}\n#endif\n",
    "core/fmt.c": '#include "fmt.h"\nint twice(int x) { return 2 * x; }\n',
    "tool.c": '#include <stdio.h>\nint main(void) { puts("tool"); return 0; }\n',
}


# ── Análisis ──


def test_un_ejecutable_con_todas_sus_fuentes(tmp_path):
    (component,) = components(project(tmp_path / "calc", CALC)).values()
    assert component.kind == "executable" and component.name == "calc"
    assert component.sources == ["lib/helpers.c", "src/calc/ops.c", "src/main.c"]
    assert component.include_dirs == ["include"]
    assert "-lm" in component.ldflags


def test_varios_programas_comparten_una_libreria(tmp_path):
    found = components(project(tmp_path / "multi", SEVERAL))
    assert set(found) == {"multi_common", "server", "client", "tool"}
    assert found["multi_common"].sources == ["core/fmt.c", "core/log.cpp"]
    assert found["server"].sources == ["apps/server/main.cpp", "apps/server/net.cpp"]
    assert found["server"].depends_on == ["multi_common"]
    assert found["tool"].depends_on == []


def test_libreria_si_no_hay_main(tmp_path):
    files = {"libfoo.c": '#include "foo.h"\nint f(void){return 1;}\n', "foo.h": "int f(void);\n"}
    (component,) = components(project(tmp_path / "libfoo", files)).values()
    assert (component.kind, component.name) == ("static_library", "foo")


def test_main_en_comentario_o_cadena_no_cuenta(tmp_path):
    files = {"a.c": '/* int main(void) {} */\nconst char *s = "int main() {";\nint a;\n'}
    (component,) = components(project(tmp_path / "x", files)).values()
    assert component.kind == "static_library"


def test_reutiliza_el_build_existente(tmp_path):
    cmake = "cmake_minimum_required(VERSION 3.1)\nproject(x)\nadd_subdirectory(src)\n"
    files = {
        "CMakeLists.txt": cmake,
        "src/CMakeLists.txt": "add_executable(x main.cpp)\n",
        "src/main.cpp": "int main(){}\n",
        "bindings/package.json": '{"scripts": {"build": "tsc"}}',
    }
    found = components(project(tmp_path / "x", files))
    assert found["x"].kind == "external"
    assert "CMAKE_POLICY_VERSION_MINIMUM" in found["x"].commands[0]
    assert found["bindings"].optional and not found["x"].optional


def test_makefile_se_adapta_al_compilador_del_equipo(tmp_path):
    files = {
        "Makefile": "CC = no-existe-cc\na: a.c\n\t$(CC) a.c -o a\n",
        "a.c": "int main(void){return 0;}\n",
    }
    (component,) = components(project(tmp_path / "a", files)).values()
    if shutil.which("make") and shutil.which("gcc"):
        assert component.commands[0].endswith("CC=gcc")


def test_orden_topologico_y_ciclos():
    graph = {"app": ["lib"], "lib": ["base"], "base": []}
    assert topological_order(graph, graph) == ["base", "lib", "app"]
    with pytest.raises(BuildPlanError, match="a → b → a"):
        topological_order("ab", {"a": ["b"], "b": ["a"]})


def test_dependencias_python_sin_estandar_ni_locales(tmp_path):
    files = {
        "main.py": "import os, json\nimport yaml\nfrom pkg import x\n"
        "try:\n    import inventado_opcional\nexcept ImportError:\n    pass\n"
        "if __name__ == '__main__':\n    pass\n",
        "pkg/__init__.py": "",
        "pkg/x.py": "import paquete_inventado\n",
    }
    plan = analyze(project(tmp_path / "p", files))
    assert set(plan.dependencies["python"]) == {"PyYAML", "paquete_inventado"}
    assert set(plan.dependencies["python_opcionales"]) == {"inventado_opcional"}
    assert "paquete_inventado" in " ".join(plan.warnings)


def test_orden_entre_lenguajes(tmp_path):
    files = {
        "app.py": "import fastmod\nif __name__ == '__main__':\n    print(fastmod.f())\n",
        "native/fast.c": "#include <Python.h>\nPyMODINIT_FUNC PyInit_fastmod(void) { return 0; }\n",
    }
    plan = analyze(project(tmp_path / "mix", files))
    order = [c.name for c in plan.components]
    assert order.index("fastmod") < order.index("mix")
    assert plan.components[-1].depends_on == ["fastmod"]


def test_genera_manifiestos_que_faltan(tmp_path):
    files = {
        "src/main.rs": "use serde::Serialize;\nuse serde_json::json;\nuse async_trait::async_trait;\n"
        "#[derive(Serialize)]\nstruct A;\nfn main() {}\n"
    }
    result = generate(analyze(project(tmp_path / "r", files)))
    assert 'serde = { version = "*", features = ["derive"] }' in result["Cargo.toml"]
    assert 'async-trait = "*"' in result["Cargo.toml"]
    assert 'serde_json = "*"' in result["Cargo.toml"]


def test_rust_detecta_crates_sin_use(tmp_path):
    code = (
        "use std::fs;\nuse std::collections::HashMap as Mapa;\nmod util;\n"
        'fn main() { fs::read("a::b"); util::v(); i32::max(1, 2); serde_json::to_string(&1); }\n'
    )
    plan = analyze(project(tmp_path / "r", {"src/main.rs": code, "src/util.rs": "pub fn v() {}\n"}))
    assert set(plan.dependencies["rust"]) == {"serde_json"}


def test_go_deduce_el_modulo_de_sus_imports(tmp_path):
    files = {
        "main.go": 'package main\n\nimport "example.com/mio/calc"\n\nfunc main() { calc.F() }\n',
        "calc/calc.go": "package calc\n\nfunc F() {}\n",
    }
    plan = analyze(project(tmp_path / "go", files))
    assert generate(plan)["go.mod"].startswith("module example.com/mio\n")
    assert "go" not in plan.dependencies


def test_modulo_nativo_junto_a_la_base_del_paquete(tmp_path):
    files = {
        "backend/app/__init__.py": "",
        "backend/app/main.py": "from .calc import f\nimport fastmod\nif __name__ == '__main__':\n    f()\n",
        "backend/app/calc.py": "def f():\n    pass\n",
        "native/fast.c": "#include <Python.h>\nPyMODINIT_FUNC PyInit_fastmod(void) { return 0; }\n",
    }
    found = components(project(tmp_path / "m", files))
    assert os.path.dirname(found["fastmod"].output) == "backend"


# ── .compilador ──


def test_config_conserva_los_cambios_del_usuario(tmp_path):
    root = project(tmp_path / "calc", CALC)
    sync(root)
    path = tmp_path / "calc" / ".compilador"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["version"] == 2 and "evidence" not in data
    data["components"][0]["cflags"].append("-DMIO=1")
    path.write_text(yaml.dump(data), encoding="utf-8")
    plan, _ = sync(root)
    assert "-DMIO=1" in plan.components[0].cflags and plan.components[0].auto is False
    plan, _ = sync(root)
    assert "-DMIO=1" in plan.components[0].cflags


def test_config_incluye_los_archivos_nuevos(tmp_path):
    root = project(tmp_path / "calc", CALC)
    sync(root)
    (tmp_path / "calc/src/extra.c").write_text("int extra;\n")
    plan, _ = sync(root)
    assert "src/extra.c" in plan.components[0].sources


def test_config_con_error_no_se_pisa(tmp_path):
    root = project(tmp_path / "calc", {**CALC, ".compilador": "a: [1\n"})
    ok, orchestrator, _ = build(root)
    assert not ok and ".compilador" in orchestrator.error
    assert (tmp_path / "calc/.compilador").read_text() == "a: [1\n"


def test_config_antigua_se_migra(tmp_path):
    old = {
        "version": 1.0,
        "evidence": ["x"],
        "targets": [{"name": "default", "steps": [{"language": "c", "command": "make"}]}],
    }
    root = project(tmp_path / "calc", {**CALC, ".compilador": yaml.dump(old)})
    plan, config = sync(root)
    assert config.get("targets")[0] == {"name": "default", "steps": [], "components": "all"}
    assert config.get("evidence") is None and plan.components


def test_pasos_propios_en_orden(tmp_path):
    python = sys.executable
    steps = [
        {
            "name": "segundo",
            "command": f"\"{python}\" -c \"open('b','w').write(open('a').read())\"",
            "depends_on": ["primero"],
        },
        {"name": "primero", "command": f"\"{python}\" -c \"open('a','w').write('ok')\""},
    ]
    config = {"version": 2, "targets": [{"name": "default", "steps": steps}]}
    root = project(tmp_path / "s", {".compilador": yaml.dump(config)})
    ok, orchestrator, _ = build(root)
    assert ok, orchestrator.error
    assert (tmp_path / "s/b").read_text() == "ok"


def test_dependencia_inexistente_o_circular(tmp_path):
    plan = analyze(project(tmp_path / "calc", CALC))
    with pytest.raises(BuildPlanError, match="no existe"):
        plan_steps(
            plan.root, plan.components, custom=[{"name": "a", "command": "x", "depends_on": ["z"]}]
        )
    loop = [
        {"name": "a", "command": "x", "depends_on": ["b"]},
        {"name": "b", "command": "x", "depends_on": ["a"]},
    ]
    with pytest.raises(BuildPlanError, match="circular"):
        plan_steps(plan.root, plan.components, custom=loop)


# ── Compilación real ──


@needs_gcc
def test_compila_y_solo_repite_lo_que_cambia(tmp_path):
    root = project(tmp_path / "calc", CALC)
    ok, orchestrator, events = build(root)
    assert ok, orchestrator.error
    (program,) = orchestrator.artifacts()
    assert subprocess.check_output([program], text=True) == "5 4.0\n"

    _, _, events = build(root)
    assert {k for k, _ in events} == {"skip"}

    time.sleep(0.02)
    (tmp_path / "calc/include/util.h").write_text("#pragma once\ndouble root(double y);\n")
    _, _, events = build(root)
    assert ("skip", "calc:src/calc/ops.c") in events
    assert {n for k, n in events if k == "done"} == {
        "calc:src/main.c",
        "calc:lib/helpers.c",
        "calc",
    }


@needs_gcc
def test_compila_varios_programas(tmp_path):
    ok, orchestrator, events = build(project(tmp_path / "multi", SEVERAL))
    assert ok, orchestrator.error
    done = [n for k, n in events if k == "done"]
    assert done.index("multi_common") < done.index("server")
    out = {
        os.path.basename(p): subprocess.check_output([p], text=True).strip()
        for p in orchestrator.artifacts()
        if not p.endswith(".a")
    }
    assert out == {"server": "160", "client": "14", "tool": "tool"}


@needs_gcc
def test_solo_un_componente(tmp_path):
    ok, orchestrator, _ = build(project(tmp_path / "multi", SEVERAL), only=["client"])
    assert ok
    assert {s.component for s in orchestrator.steps} == {"client", "multi_common"}


@needs_gcc
def test_error_de_compilacion_se_explica(tmp_path):
    files = {"main.c": "#include <no_existe_esto.h>\nint main(void){return 0;}\n"}
    ok, orchestrator, _ = build(project(tmp_path / "m", files))
    assert not ok
    assert "no_existe_esto.h" in orchestrator.error and "Posible solución" in orchestrator.error


@needs_gcc
def test_python_con_libreria_ctypes(tmp_path):
    files = {
        "main.py": "import ctypes, os\nhere = os.path.dirname(os.path.abspath(__file__))\n"
        "lib = ctypes.CDLL(os.path.join(here, 'libsuma.so'))\n"
        "if __name__ == '__main__':\n    print(lib.suma(2, 2))\n",
        "native/suma.c": "int suma(int a, int b) { return a + b; }\n",
    }
    root = project(tmp_path / "ct", files)
    ok, orchestrator, _ = build(root, only=["suma"])
    assert ok, orchestrator.error
    assert subprocess.check_output([sys.executable, "main.py"], cwd=root, text=True) == "4\n"


@needs_gcc
@needs_make
@pytest.mark.parametrize(
    "files, outputs", [(CALC, {"calc": "5 4.0"}), (SEVERAL, {"server": "160", "client": "14"})]
)
def test_el_makefile_generado_compila(tmp_path, files, outputs):
    name = next(iter(outputs)) if len(outputs) == 1 else "multi"
    root = project(tmp_path / name, files)
    result = generate(analyze(root))
    assert is_generated(result["Makefile"])
    project(tmp_path / name, result)
    subprocess.run(["make", "-j2"], cwd=root, check=True, capture_output=True)
    for program, text in outputs.items():
        assert subprocess.check_output([f"{root}/dist/{program}"], text=True).strip() == text
    # Lo generado no sustituye al análisis, y solo se regenera si nadie lo ha editado
    assert all(c.is_native for c in analyze(root).components)
    assert generate(analyze(root)) == {}
    (tmp_path / name / "Makefile").write_text(result["Makefile"] + "\n# mío\nx:\n\techo\n")
    assert "Makefile" not in generate(analyze(root))


@needs_gcc
def test_compilar_un_archivo_que_usa_otros(tmp_path):
    root = project(tmp_path / "calc", CALC)
    tool = {"name": "GCC", "command": "gcc", "type": "compiler"}
    out = str(tmp_path / "programa")
    result = CompilationEngine().compile(f"{root}/src/main.c", tool, out, [], "exe")
    assert result["success"], result["stderr"]
    assert subprocess.check_output([out], text=True) == "5 4.0\n"


def test_el_analizador_resume_el_plan(tmp_path):
    analyzer = ProjectAnalyzer(project(tmp_path / "multi", SEVERAL))
    summary = analyzer.analyze()
    assert summary["main_language"] == "c++" and summary["project_type"] == "application"
    assert summary["build_order"][0] == "multi_common"
    assert "Makefile" in summary["suggested_config_files"]
    assert "multi_common" in analyzer.get_summary()


def test_analizar_un_solo_archivo(tmp_path):
    summary = ProjectAnalyzer(project(tmp_path / "calc", CALC)).analyze("src/main.c")
    assert [f["rel_path"] for f in summary["files"]] == [os.path.join("src", "main.c")]


# ── Inferencia en proyectos reales ──


def test_un_archivo_que_reune_los_demas_no_sustituye_al_programa(tmp_path):
    root = project(
        tmp_path,
        {
            "prog.c": '#include "vm.h"\nint main(void) { return vm(); }\n',
            "vm.c": '#include "vm.h"\nint vm(void) { return 0; }\n',
            "vm.h": "int vm(void);\n",
            "todo.c": '#include "vm.c"\n#include "prog.c"\n',
        },
    )
    (found,) = components(root).values()
    assert found.kind == "executable"
    assert found.sources == ["prog.c", "vm.c"]


def test_una_libreria_con_programa_de_prueba_sigue_siendo_libreria(tmp_path):
    root = tmp_path / "libjson"
    project(
        root,
        {
            "json.c": '#include "json.h"\nint parse(void) { return 1; }\n',
            "json.h": "int parse(void);\n",
            "test.c": '#include "json.h"\nint main(void) { return !parse(); }\n',
            "fuzzing/fuzz.c": "int main(void) { return 0; }\n",
            "tests/resumen.py": "import sys\nif __name__ == '__main__':\n    print(sys.argv)\n",
        },
    )
    found = components(str(root))
    assert set(found) == {"json", "test"}
    assert found["json"].kind == "static_library"
    assert found["test"].depends_on == ["json"]


@needs_gcc
@needs_make
def test_makefile_que_no_admite_paralelo(tmp_path):
    root = project(
        tmp_path,
        {
            "a.c": "int main(void) { return 0; }\n",
            # 'prog' usa a.o sin declararlo: en paralelo se enlaza antes de que exista
            "Makefile": "all: objeto prog\nobjeto:\n\tsleep 0.3\n\tgcc -c a.c -o a.o\n"
            "prog:\n\tgcc a.o -o prog\n",
        },
    )
    orchestrator = BuildOrchestrator(root, jobs=4)
    orchestrator.create_pipeline()
    assert orchestrator.run(), orchestrator.error
    assert [os.path.basename(a) for a in orchestrator.artifacts()] == ["prog"]


# ── Otros compiladores y sistemas ──


def native(root, toolchain, monkeypatch, **options):
    from src.builder import planner

    monkeypatch.setattr(planner, "get_toolchain", lambda *a: toolchain)
    return plan_steps(root, analyze(root).components, **options)


def test_comandos_de_msvc(tmp_path, monkeypatch):
    root = project(tmp_path, SEVERAL)
    msvc = tc.Toolchain(["cl"], ["cl"], ["lib"], "windows", msvc=True)
    steps = {s.name: s for s in native(root, msvc, monkeypatch)}
    compile_step = next(s for n, s in steps.items() if n.endswith("core/log.cpp"))
    assert {"/c", "/EHsc"} <= set(compile_step.command)
    assert compile_step.outputs[0].endswith(".obj")
    server = steps["server"]
    assert server.outputs[0].endswith("server.exe")
    assert any(a.startswith("/Fe:") for a in server.command)
    for step in steps.values():
        assert not any(a.startswith(("-l", "-std", "-W", "-f")) for a in step.command)


def test_traduce_opciones_a_msvc():
    flags = [
        "-std=c99",
        "-std=gnu11",
        "-std=c++11",
        "-std=c++20",
        "-std=c++23",
        "-DX=1",
        "-pthread",
    ]
    assert tc.msvc_flags(flags) == [
        "/std:c11",
        "/std:c++14",
        "/std:c++20",
        "/std:c++latest",
        "/DX=1",
    ]
    assert tc.msvc_libraries(["-lm", "-lcurl", "-Lx"]) == ["curl.lib", "/LIBPATH:x"]


def test_compilacion_cruzada_en_carpetas_aparte(tmp_path, monkeypatch):
    root = project(tmp_path, CALC)
    monkeypatch.setattr(
        tc.shutil, "which", lambda name, **k: f"/x/{name}" if "mingw" in name else None
    )
    steps = plan_steps(root, analyze(root).components, platform="windows-x86_64")
    assert steps[-1].command[0].startswith("x86_64-w64-mingw32-")
    assert os.path.join("dist", "windows-x86_64") in steps[-1].outputs[0]
    assert steps[-1].outputs[0].endswith(".exe")


def test_plataforma_sin_compilador_o_desconocida(monkeypatch):
    monkeypatch.setattr(tc, "find_tool", lambda name: None)
    monkeypatch.setattr(tc.shutil, "which", lambda name, **k: None)
    with pytest.raises(BuildPlanError, match="Zig"):
        tc.get_toolchain("macos-arm64")
    with pytest.raises(BuildPlanError, match="desconocida"):
        tc.get_toolchain("amiga")


def test_go_y_rust_reciben_la_plataforma():
    linux_arm = tc.Toolchain([], [], [], "linux", "linux-arm64")
    _, env = linux_arm.adapt(Component("a", "external", "go"), ["go build"])
    assert (env["GOOS"], env["GOARCH"]) == ("linux", "arm64")
    commands, _ = linux_arm.adapt(Component("a", "external", "rust"), ["cargo build --release"])
    assert commands == ["cargo build --release --target aarch64-unknown-linux-gnu"]
    with pytest.raises(BuildPlanError):
        linux_arm.adapt(Component("a", "python_app", "python"), ["{python} -m PyInstaller"])


@pytest.mark.parametrize(
    "machine, expected",
    [
        ("aarch64", ArchTarget.ARM64),
        ("AMD64", ArchTarget.AMD64),
        ("i686", ArchTarget.X86),
        ("armv7l", ArchTarget.ARM),
        ("loongarch64", ArchTarget.OTHER),
    ],
)
def test_arquitectura_de_cualquier_equipo(monkeypatch, machine, expected):
    monkeypatch.setattr("platform.machine", lambda: machine)
    assert _host_arch() == expected


def test_sistema_desconocido_se_trata_como_linux(monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "OpenBSD")
    assert _host_os() == OSTarget.LINUX


# ── Qué instalar en cada sistema ──


@pytest.mark.parametrize(
    "manager, tool, header",
    [
        ("apt", "apt install cmake", "apt install libsdl2-dev"),
        ("dnf", "dnf install cmake", "dnf install 'pkgconfig(sdl2)'"),
        ("pacman", "pacman -S cmake", "pacman -S sdl2-compat"),
        ("apk", "apk add cmake", "apk add 'pc:sdl2'"),
        ("brew", "brew install cmake", "brew install sdl2-compat"),
        ("winget", "winget install Kitware.CMake", "vcpkg install sdl2"),
    ],
)
def test_sugerencias_por_sistema(monkeypatch, manager, tool, header):
    monkeypatch.setattr(install_hints, "package_manager", lambda: manager)
    monkeypatch.delenv("MINGW_PACKAGE_PREFIX", raising=False)
    assert tool in install_hints.tool_hint("cmake")
    assert header in install_hints.library_hint("SDL2/SDL.h")
    assert install_hints.tool_hint("gcc")
    assert install_hints.library_hint("no_existe.h") == ""


def test_sugerencia_sin_gestor_conocido(monkeypatch):
    monkeypatch.setattr(install_hints, "package_manager", lambda: "")
    assert install_hints.tool_hint("go").startswith("https://")
    assert "None" not in install_hints.tool_hint("gcc")


# ── Sin internet ──


def test_variantes_sin_internet(tmp_path):
    def variant(*command):
        return offline_variant(BuildStep("x", "", list(command), cwd=str(tmp_path)))

    assert variant("cargo", "build")[1] == {"CARGO_NET_OFFLINE": "true"}
    assert variant("go", "build")[1]["GOPROXY"] == "off"
    assert variant("sh", "./gradlew", "build")[0][-1] == "--offline"
    assert variant("mvn", "package")[0][-1] == "-o"
    assert variant("make", "-j4") == (["make", "-j4"], {})
    assert variant("npm", "ci")[0] == ["npm", "ci"]
    (tmp_path / "node_modules").mkdir()
    assert variant("npm", "ci")[0] == ["npm", "install", "--no-save"]


@pytest.mark.parametrize(
    "text",
    [
        "npm error code ENOTFOUND",
        "Could not resolve host: github.com",
        "dial tcp: lookup proxy.golang.org: no such host",
        "Could not connect to server",
        "java.net.UnknownHostException: repo.maven.apache.org",
    ],
)
def test_reconoce_errores_de_red(text):
    assert is_network_error(text)
    assert not is_network_error("error: expected ';' before '}' token")


def test_sin_red_reintenta_con_lo_descargado(tmp_path, monkeypatch):
    root = project(
        tmp_path,
        {
            "Cargo.toml": '[package]\nname = "a"\nversion = "0.1.0"\n',
            "src/main.rs": "fn main() {}\n",
        },
    )
    used = []

    def execute(self, command, step, extra):
        used.append(extra)
        return (0, "") if extra else (101, "Could not resolve host: index.crates.io")

    monkeypatch.setattr(BuildOrchestrator, "_execute", execute)
    monkeypatch.setattr(BuildOrchestrator, "missing_tools", lambda self: [])
    ok, orchestrator, _ = build(root)
    assert ok, orchestrator.error
    assert used == [{}, {"CARGO_NET_OFFLINE": "true"}]


def test_un_build_fallido_no_deja_manifiestos_a_medias(tmp_path, monkeypatch):
    root = project(
        tmp_path, {"main.go": 'package main\nimport "github.com/a/b"\nfunc main() { b.X() }\n'}
    )
    monkeypatch.setattr(BuildOrchestrator, "_execute", lambda *a: (1, "no such host"))
    monkeypatch.setattr(BuildOrchestrator, "missing_tools", lambda self: [])
    ok, orchestrator, _ = build(root)
    assert not ok
    assert "go mod vendor" in orchestrator.error
    assert not (tmp_path / "go.mod").exists()


# ── Panel de la interfaz ──


def test_panel_y_ajustes(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PyQt5.QtWidgets")
    from PyQt5.QtCore import Qt

    from src.proyect_editor.build_panel import BuildPanel, SettingsDialog

    app = widgets.QApplication.instance() or widgets.QApplication([])
    root = project(tmp_path, SEVERAL)
    panel = BuildPanel()
    panel.load(root)
    assert panel.restriction() == []
    item = next(i for i in panel._items() if i.data(Qt.ItemDataRole.UserRole) == "tool")
    item.setCheckState(Qt.CheckState.Unchecked)
    assert "tool" not in panel.restriction() and "server" in panel.restriction()

    dialog = SettingsDialog(root)
    dialog.selector.setCurrentText("server")
    dialog.editors["cxxflags"].setText('-DA=1 "-DB=x y"')
    dialog.save()
    plan, _ = sync(root)
    saved = {c.name: c for c in plan.components}
    assert saved["server"].cxxflags == ["-DA=1", "-DB=x y"]
    assert not saved["server"].auto and saved["client"].auto
    assert app is not None
