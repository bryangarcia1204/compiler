"""CompileWorker (src/main.py): el runner de la GUI, ejecutado sin hilo."""

import sys

import pytest

pytest.importorskip("PyQt5")

from src.engine.compilation_engine import CompilationEngine  # noqa: E402
from src.main import CompileWorker  # noqa: E402


def ejecutar(script_o_cmd, tool):
    engine = CompilationEngine()
    worker = CompileWorker(engine, "x.py", tool, None, [], "")
    lineas, resultado = [], {}
    worker.line_stdout.connect(lineas.append)
    worker.line_stderr.connect(lineas.append)
    worker.finished.connect(resultado.update)
    engine.build_compile_command = lambda *a, **k: (script_o_cmd, None, [])
    worker.run()  # sin start(): se ejecuta en este hilo
    # Las líneas que emiten los hilos lectores solo llegan con el bucle de eventos de Qt;
    # aquí se comprueba el resultado final, que reúne toda la salida
    return resultado, lineas


def test_salida_no_utf8():
    cmd = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'caf\\xe9\\r\\nok\\n')"]
    resultado, _ = ejecutar(cmd, {"type": "interpreter"})
    assert resultado["success"]
    primera, segunda = resultado["stdout"].split("\n")
    assert primera.startswith("caf") and not primera.endswith("\r")
    assert segunda == "ok"


def test_herramienta_que_no_existe():
    resultado, _ = ejecutar(["herramienta-que-no-existe-xyz", "a"], {"type": "compiler"})
    assert not resultado["success"]
    assert "No se encuentra 'herramienta-que-no-existe-xyz'" in resultado["stderr"]


def test_variables_de_entorno_sin_env():
    cmd = ["env", "PRUEBA_GUI=si", sys.executable, "-c",
           "import os; print(os.environ['PRUEBA_GUI'])"]
    resultado, _ = ejecutar(cmd, {"type": "interpreter"})
    assert resultado["success"], resultado["stderr"]
    assert resultado["stdout"] == "si"


def test_error_de_red_explicado():
    script = "import sys; print('getaddrinfo ENOTFOUND github.com', file=sys.stderr); sys.exit(2)"
    resultado, lineas = ejecutar([sys.executable, "-c", script], {"type": "interpreter"})
    assert not resultado["success"]
    assert "Sin conexión a internet" in resultado["stderr"]
    assert any("Sin conexión a internet" in linea for linea in lineas)
