# 🧪 Pruebas

Cómo está organizada la suite, cómo ejecutarla y cómo escribir pruebas nuevas contra la API real.
La API está descrita en [la documentación para desarrolladores](../README.md).

---

## 🗂️ Estructura

```
tests/
├── conftest.py                          # Fixtures compartidas (registro_aislado)
├── fixtures/                            # Archivos de ejemplo (los crea test_integration_compilation)
├── test_ai_client.py                    # AIClient: inicialización y chat
├── test_ai_integration.py               # AIClient: proveedores, conversación, análisis, errores
├── test_builder.py                      # src/builder: análisis, plan y build de proyectos
├── test_cli.py                          # Comandos de la CLI
├── test_compilation_engine.py           # CompilationEngine: comandos por herramienta
├── test_compilation_integration.py      # Motor + estrategias registradas + fallbacks
├── test_config_manager.py               # .compilador
├── test_detector.py                     # Detección de lenguajes y herramientas
├── test_full_integration.py             # Análisis → generación → compilación real
├── test_integration.py                  # Integración general
├── test_integration_compilation.py      # Compila archivos reales con lo instalado
├── test_logger.py                       # Registro
├── test_plugin_integration.py           # CompilerRegistry y PluginLoader
├── test_project_analyzer.py             # ProjectAnalyzer
├── test_project_generator.py            # ProjectGenerator
├── test_project_generator_integration.py # Análisis + generación, con y sin IA
├── test_regresiones.py                  # Errores corregidos que no deben volver
└── test_template_loader.py              # Plantillas
```

---

## 🏃 Ejecutar las pruebas

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/ -q
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/test_builder.py -q
.venv/bin/python -m pytest tests/ -k plugin -v
.venv/bin/python -m pytest tests/ --cov=src --cov-report=term   # necesita pytest-cov
```

⚠️ **La suite escribe fuera de `tests/`.** Crea `build/`, `dist/`, `out.zip`, `.compilador`... en
la raíz del repositorio y escribe en el HOME (`~/.config/compilador/`, `~/.compilador_app/`).
Para no ensuciar tu copia de trabajo, ejecútala en una copia con otro `HOME`:

```bash
REPO=$PWD T=$(mktemp -d)
rsync -a --exclude .venv --exclude .git --exclude __pycache__ --exclude .mypy_cache ./ "$T/repo/"
(cd "$T/repo" && HOME="$T/home" PATH="$REPO/.venv/bin:$PATH" QT_QPA_PLATFORM=offscreen \
    "$REPO/.venv/bin/python" -m pytest tests/ -q)
rm -rf "$T"
```

`PATH` incluye `.venv/bin` porque algunas pruebas ejecutan `pyinstaller`, que se instala ahí.

### Compiladores

Las pruebas que compilan de verdad (`test_integration_compilation.py`, `test_full_integration.py`)
se saltan si falta la herramienta. Con `REQUIRE_COMPILERS=1` (así se ejecuta el CI en Linux),
que falte es un **fallo**, no un salto.

---

## 🎯 Tipos de prueba

- **Unitarias**: una pieza aislada y sin servicios externos (`test_compilation_engine.py`,
  `test_detector.py`...).
- **Integración**: varias piezas juntas tal como las usa la aplicación (`test_*_integration.py`).
  Cuando hace falta, compilan y ejecutan el resultado.
- **Regresión** (`test_regresiones.py`): una prueba por cada error corregido.

---

## 📝 Escribir pruebas

### Importar desde `src`

`src` es un paquete con imports relativos: importa siempre con `src.` delante. `from engine...` o
`from compilers...` fallan.

```python
from src.compilers.registry import CompilerRegistry
from src.engine.compilation_engine import CompilationEngine
```

### Registrar estrategias de prueba: `registro_aislado`

`CompilerRegistry` guarda las estrategias a nivel de clase, así que lo que registra una prueba lo
ven todas las demás. Usa el fixture `registro_aislado` (de `conftest.py`): carga las estrategias
reales y, al terminar, deja el registro como estaba.

```python
def test_plugin_registration(registro_aislado):
    registro_aislado.register(MockPluginStrategy)  # la clase, no una instancia

    strategy = registro_aislado.get("mocktool")
    assert isinstance(strategy, MockPluginStrategy)


def test_motor_usa_el_plugin(registro_aislado):
    registro_aislado.register(MockPluginStrategy)

    cmd, cwd, post_actions = CompilationEngine().build_command_for(
        "test.mock", {"name": "mocktool"}, output_path="out"
    )
    assert cmd == ["mocktool", "build", "test.mock", "-o", "out"]
```

Las estrategias de prueba heredan de `CompilerStrategy` e implementan `tool_name`,
`supported_extensions` y `build_command`. Ejemplos completos en `tests/test_plugin_integration.py`.

### IA sin conexión

No hagas mocks de métodos de `AIClient` que no existen. Sustituye lo que hay por debajo (la clase
`OpenAI` o `Llama`) y comprueba lo que se le envía y cómo se interpreta la respuesta:

```python
from unittest.mock import MagicMock, patch

from src.utils.ai_client import AIClient


def test_analyze_project():
    with patch("src.utils.ai_client.OPENAI_AVAILABLE", True), patch(
        "src.utils.ai_client.OpenAI", create=True
    ) as openai:
        respuesta = MagicMock()
        respuesta.choices[0].message.content = '{"project_type": "library"}'
        openai.return_value.chat.completions.create.return_value = respuesta

        client = AIClient(provider="openai", api_key="test_key")

        assert client.analyze_project("resumen") == {"project_type": "library"}
```

Para `ProjectGenerator` basta con sustituir `generator.ai_client.chat` (ver
`tests/test_project_generator_integration.py`).

### Archivos temporales

Usa `tmp_path` de pytest en lugar de `tempfile` y nunca escribas en el directorio actual:

```python
def test_analisis(tmp_path):
    (tmp_path / "main.c").write_text("int main(void) { return 0; }\n")
    info = ProjectAnalyzer(str(tmp_path)).analyze()
    assert info["main_language"] == "c"
```

### Qué comprobar

- El resultado concreto (`cmd == [...]`), no que la prueba haya llegado al final.
- Los errores tal como los da el código: `build_package_command` lanza `ValueError`, `AIClient.chat`
  devuelve `None`, `PluginLoader.load_from_file` devuelve `None`...
- No hagas un mock del mismo método que estás probando ni compruebes valores que escribe la propia
  prueba: esas pruebas siempre pasan.

---

## 📈 CI

`.github/workflows/ci.yml` ejecuta `pytest tests/` en Linux, Windows y macOS con Python 3.10–3.13,
tras compilar el módulo C++ (`python setup.py build_ext --inplace`). El trabajo `lint` pasa
`isort`, `black`, `autoflake`, `flake8` y `mypy` sobre `src/`.
