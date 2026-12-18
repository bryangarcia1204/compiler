# 📚 Documentación para desarrolladores

Guía técnica para contribuir al proyecto o ampliarlo. Todo lo que aparece aquí existe en el código.
Si cambias una firma, actualiza también este documento.

---

## 📖 Contenido

1. [Arquitectura](#arquitectura)
2. [API](#api)
   - [CompilerStrategy](#compilerstrategy)
   - [CompilerRegistry](#compilerregistry)
   - [CompilationEngine](#compilationengine)
   - [LanguageDetector y CompilerDetector](#languagedetector-y-compilerdetector)
3. [Sistema de plugins](#sistema-de-plugins)
4. [Integración con IA](#integración-con-ia)
5. [Pruebas](#pruebas)

---

## 🏗️ Arquitectura

`src` es un paquete con imports relativos: se importa siempre como `src.<módulo>` (por ejemplo,
`from src.compilers.registry import CompilerRegistry`) y la aplicación se arranca con
`python compilador_gui.py` o `python -m src.cli.cli`.

Hay dos caminos de compilación:

- **Un archivo** (ventana principal, comandos `compile` y `package`): `CompilerDetector` elige la
  herramienta, `CompilationEngine` pide el comando a la estrategia registrada en
  `CompilerRegistry`, lo ejecuta y aplica las `post_actions`.
- **Un proyecto** (comando `build`, ventana del generador): todo en `src/builder/`
  (`scanner → planner → project → BuildOrchestrator`). Ver `CLAUDE.md`.

```
┌──────────────────────────────────────────────┐
│  Interfaz: src/main.py (GUI) · src/cli/cli.py │
├──────────────────────────────────────────────┤
│  CompilationEngine · BuildOrchestrator        │
├──────────────────────────────────────────────┤
│  CompilerRegistry → CompilerStrategy          │
│  (src/compilers/built_in y plugins)           │
├──────────────────────────────────────────────┤
│  detector · config · utils (IA, logger...)    │
└──────────────────────────────────────────────┘
```

---

## 📚 API

### CompilerStrategy

Clase base abstracta de las estrategias de compilación (`src/compilers/base.py`). Hay que
implementar `tool_name`, `supported_extensions` y `build_command`; si falta alguno, la clase no se
puede instanciar ni registrar (`TypeError`).

| Miembro | Descripción |
|---|---|
| `tool_name -> str` (propiedad) | Nombre con el que se registra (`"gcc"`, `"rust"`...). No distingue mayúsculas. |
| `supported_extensions -> List[str]` (propiedad) | Extensiones que compila (`[".c"]`). |
| `build_command(file_path, output_path=None, extra_args=None, output_type="", release_mode=False, target="native")` | Devuelve `(cmd, cwd, post_actions)`. |
| `build_package_command(file_path, output_path=None, extra_args=None, target="native")` | Empaqueta. Por defecto llama a `build_command(..., "exe", False, target)`. |
| `generate_config_files(project_info, target="native") -> Dict[str, str]` | Archivos de configuración `{nombre: contenido}`. Por defecto `{}`. |

El retorno `(cmd, cwd, post_actions)` es:

- `cmd`: lista de argumentos (sin shell). Para dividir texto en argumentos, usar
  `src.utils.args.split_args`.
- `cwd`: directorio donde ejecutarlo, o `None`.
- `post_actions`: lista de tuplas `(tipo, ...)` que el motor aplica si el comando termina bien:
  `("move", origen, destino)`, `("jar", jar, carpeta_clases)`, `("archive", ...)`,
  `("cargo_move", ...)`, `("wheel_move", ...)`.

El contrato no incluye variables de entorno: si una herramienta las necesita, el comando
empieza por `["env", "CLAVE=valor", ...]` (la estrategia de Go lo usa para `GOOS`/`GOARCH`).
`CompilationEngine.prepare_command` quita ese prefijo y pasa las variables al proceso, así que
funciona también en Windows, donde no existe el programa `env`.

Para que una estrategia funcione en los tres sistemas:

- Nombres de salida con `native_output_path(out, output_type)` (`src/compilers/base.py`):
  `.exe` en Windows, `.so`/`.pyd` para módulos de Python, `.o`/`.obj`...
- Las diferencias de sistema, en `src/utils/platform_info.py` (`is_windows()`, `exe_suffix()`,
  `python_command()`...), no con `os.name`: así las pruebas pueden simular cada sistema.
- Python con `platform_info.python_command()` (`python3`, o `py -3` en Windows), nunca con
  `"python"` a secas.
- Herramientas de npm (`npx`, `pkg`...) por su nombre: en Windows, el motor las cambia por la
  ruta de su `.cmd`. Siempre listas, nunca `shell=True`.

```python
from typing import Any, List, Optional, Tuple

from src.compilers.base import CompilerStrategy


class MiCompilador(CompilerStrategy):
    @property
    def tool_name(self) -> str:
        return "micc"

    @property
    def supported_extensions(self) -> List[str]:
        return [".mi"]

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        cmd = ["micc", file_path]
        if output_path:
            cmd += ["-o", output_path]
        if release_mode:
            cmd.append("-O3")
        cmd += extra_args or []
        return cmd, None, []
```

---

### CompilerRegistry

Registro de estrategias (`src/compilers/registry.py`). Todos los métodos son de clase: no hace
falta crear una instancia y el registro es compartido por toda la aplicación.

| Método | Descripción |
|---|---|
| `register(strategy_class)` | Registra una **clase** (no una instancia) con su `tool_name`. Si ya había una con ese nombre, la sustituye. |
| `get(tool_name) -> Optional[CompilerStrategy]` | Devuelve una instancia nueva, o `None`. Acepta los alias del detector (`rustc` y `cargo` → `rust`, `node.js` → `node`). |
| `unregister(strategy_class)` | Quita la estrategia (por ejemplo, al desactivar su plugin). |
| `get_all() -> Dict[str, Type[CompilerStrategy]]` | `{tool_name: clase}` de todas las registradas. |

La primera llamada a `get` o `get_all` carga los módulos de `src/compilers/built_in/` y
`src/compilers/plugins/` que exportan `STRATEGY_CLASS`, salvo los plugins desactivados.

```python
from src.compilers.registry import CompilerRegistry

CompilerRegistry.register(MiCompilador)
strategy = CompilerRegistry.get("micc")
cmd, cwd, post_actions = strategy.build_command("hola.mi", "hola")

# Extensiones que se pueden compilar
extensiones = {
    ext for cls in CompilerRegistry.get_all().values() for ext in cls().supported_extensions
}
```

---

### CompilationEngine

Construye y ejecuta comandos para un archivo (`src/engine/compilation_engine.py`). `tool` es el
diccionario de herramienta que devuelve `CompilerDetector`: se usan `name`, `command` y `type`
(`"compiler"` o `"interpreter"`).

| Método | Descripción |
|---|---|
| `CompilationEngine(project_dir=None)` | Con `project_dir`, lee su `.compilador` (sin crearlo). |
| `build_command_for(file_path, tool, output_path=None, extra_args=None, output_type="", release_mode=False, target="native")` | `(cmd, cwd, post_actions)`. Orden: WASM, estrategia de `tool["name"]`, comando de `.compilador` y fallback por `tool["type"]`. Sin ninguno devuelve `(None, None, [])`. |
| `build_compile_command(...)` | Como `build_command_for`, pero en C/C++ añade las otras fuentes del proyecto, las rutas `-I` y las librerías. |
| `build_package_command(file_path, tool, output_path=None, extra_args=None, target="native")` | Comando de empaquetado. Lanza `ValueError` si no hay estrategia ni comando en `.compilador`. |
| `compile(...)` / `package(...)` | Ejecutan el comando y las `post_actions`. Devuelven `{"success", "stdout", "stderr", "returncode", "output_file"}`. |
| `prepare_command(cmd, cwd=None) -> (cmd, env)` | Deja el comando listo para `subprocess` en cualquier sistema (prefijo `env`, `.cmd` en Windows). Lo usan `compile`/`package` y la GUI. |
| `explain_failure(cmd, output) -> str` | Si la salida es un error de red, explica qué intentaba descargar la herramienta y cómo conseguirlo sin conexión. |

La salida de los programas se lee en binario y se decodifica con
`platform_info.decode_output`: UTF-8 y, si no lo es, la codificación del sistema. No se comprueba
la red antes de ejecutar: si un comando falla por no poder descargar algo, se añade la
explicación de `src/engine/network_hints.py`.

En `.compilador`, los comandos pueden usar `{file}`, `{output}` y `{target}`.

```python
from src.engine.compilation_engine import CompilationEngine

engine = CompilationEngine()
gcc = {"name": "gcc", "command": "gcc", "type": "compiler"}
result = engine.compile("main.c", gcc, output_path="app")
if not result["success"]:
    print(result["stderr"])
```

---

### LanguageDetector y CompilerDetector

En `src/detector/`.

- `LanguageDetector.detect(file_path)` (método de clase): `{"extension", "language", "type",
  "allowed_outputs"}` según la extensión, o `None` si no la conoce.
- `CompilerDetector` (métodos estáticos):
  - `get_all_tools(force_refresh=False)`: herramientas instaladas.
  - `get_tool_for_file(file_path)`: herramienta para un archivo.
  - `filter_tools_by_language(tools, extension, lang_type=None)`.
  - `get_tool_output_capabilities(tool)`: tipos de salida que admite.
  - `get_installation_suggestion(tool_name)`: cómo instalarla.

```python
from src.detector.compiler_detector import CompilerDetector
from src.detector.language_detector import LanguageDetector

LanguageDetector.detect("main.rs")["language"]  # "Rust"
tool = CompilerDetector.get_tool_for_file("main.rs")
```

---

## 🧩 Sistema de plugins

Un plugin es un módulo Python con una subclase de `CompilerStrategy` que se exporta como
`STRATEGY_CLASS`. Hay dos carpetas (`src/compilers/plugin_paths.py`):

- `src/compilers/plugins/`: los que trae el programa (`BUNDLED_IDS`). No se pueden
  desinstalar ni instalar otros con el mismo id.
- `<carpeta de configuración>/plugins` (`~/.config/compilador/plugins`, o
  `%APPDATA%\compilador\plugins` en Windows): los que se instalan del mercado o se crean. Se
  añade al final de `src.compilers.plugins.__path__`, así que un plugin del usuario no puede
  sustituir a uno incluido. Los que instaló una versión anterior dentro del programa siguen
  cargándose desde allí.

`src/plugins_market/` gestiona la instalación, la activación y la carga (`PluginLoader`).
Antes de cargar, `src/compilers/plugin_check.py` revisa las carpetas; un plugin roto se salta
y su motivo queda en `CompilerRegistry.load_errors`. Los plugins ejecutan código de terceros: se validan el id, el hash y que la
descarga sea por HTTPS.

```python
# ~/.config/compilador/plugins/milang.py (o src/compilers/plugins/ si va con el programa)
from typing import Any, List, Optional, Tuple

from ..base import CompilerStrategy


class MiLangStrategy(CompilerStrategy):
    @property
    def tool_name(self) -> str:
        return "milang"

    @property
    def supported_extensions(self) -> List[str]:
        return [".ml"]

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        cmd = ["milang", "build"]
        if output_path:
            cmd += ["-o", output_path]
        if release_mode:
            cmd.append("--release")
        cmd += extra_args or []
        cmd.append(file_path)
        return cmd, None, []

    def generate_config_files(self, project_info: dict, target: str = "native") -> dict:
        main = project_info.get("main_file", "main.ml")
        return {"Makefile": f"all:\n\tmilang build -o app {main}\n"}


# Sin esta línea el plugin no se carga
STRATEGY_CLASS = MiLangStrategy
```

Cargar un plugin desde un archivo:

```python
from pathlib import Path

from src.plugins_market.plugin_loader import PluginLoader

cls = PluginLoader.load_from_file(Path("milang.py"))  # None si no exporta STRATEGY_CLASS
```

Más detalles en [la documentación de plugins](./plugins/README.md).

---

## 🤖 Integración con IA

La IA es opcional: el análisis y la compilación de proyectos funcionan sin ella.
`src/utils/ai_client.py` usa la API de OpenAI para los proveedores en la nube y
`llama-cpp-python` para los modelos locales.

| Proveedor | Variable de la API key | Tipo |
|---|---|---|
| `plataformia` (por defecto) | `PLATAFORMIA_API_KEY` | nube |
| `deepseek` | `DEEPSEEK_API_KEY` | nube |
| `openai` | `OPENAI_API_KEY` | nube |
| `groq` | `GROQ_API_KEY` | nube |
| `huggingface` | `HIGGING_API_KEY` | nube |
| `qwen-code` (alias `qwen`, `tinyllama`) | — (ruta en `QWEN_PATH` o `model_path`) | local, GGUF |

| Método | Descripción |
|---|---|
| `AIClient(provider="plataformia", api_key=None, base_url=None, model=None, model_path=None, n_ctx=..., n_threads=..., verbose=False)` | Proveedor desconocido: `ValueError`. Sin API key o sin modelo, no falla: `client` queda en `None`. |
| `chat(messages, model=None, temperature=0.5, max_tokens=2000, **kwargs) -> Optional[str]` | Mensajes en formato OpenAI. Devuelve `None` si falla (y lo registra). |
| `generate_code(prompt, context="", language="python") -> Optional[str]` | Genera código. |
| `analyze_project(project_summary) -> Optional[dict]` | Devuelve el JSON de la respuesta (aunque venga dentro de un bloque de Markdown), o `None`. |
| `is_available() -> bool` | Si hay cliente (y API key en los proveedores en la nube). |

```python
from src.utils.ai_client import AIClient

client = AIClient(provider="qwen", model_path="./models/qwen2.5-coder-1.5b-instruct-q3_k_m.gguf")
if client.is_available():
    respuesta = client.chat([
        {"role": "system", "content": "Eres un experto en C++."},
        {"role": "user", "content": "¿Qué opciones de gcc usar en release?"},
    ])
```

Una conversación de varias vueltas consiste en ir añadiendo a la lista los mensajes de
`assistant` y `user` y llamar otra vez a `chat`.

Para generar archivos de un proyecto se usa `ProjectGenerator` (`src/proyect_editor/`):

- `generate_config_files(project_info, custom_prompt="")`: lo deducido del código manda, salvo que
  se pase un prompt propio.
- `enhance_files_with_ai(project_info, existing_files)`: pide a la IA mejoras y un comando de build.

Nunca se envían a la IA la API key ni los valores de `env` de `.compilador`. Más detalles en
[la documentación de IA](./ai/README.md).

---

## 🧪 Pruebas

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/ -q
```

La suite crea archivos en la raíz y escribe en el HOME: mejor ejecutarla en una copia del
repositorio con otro `HOME`. Guía completa en [la documentación de pruebas](./tests/README.md).

```python
# tests/test_compilation_engine.py
from src.engine.compilation_engine import CompilationEngine


def test_fallback_compilador():
    tool = {"name": "mycc", "command": "mycc", "type": "compiler"}
    cmd, cwd, post_actions = CompilationEngine().build_command_for(
        "main.c", tool, output_path="app"
    )
    assert cmd[:2] == ["mycc", "main.c"]
```

---

## 🔄 Cómo contribuir

1. Crea una rama para el cambio.
2. Sigue la arquitectura existente. La lógica de build de proyectos va solo en `src/builder/`.
3. Añade o actualiza las pruebas.
4. Pasa los linters que exige el CI:
   `isort src && black src && flake8 src && mypy src --ignore-missing-imports --no-strict-optional`
   (líneas de 100 caracteres).
5. Actualiza esta documentación si cambias una API.
6. Abre el Pull Request.

---

## 📝 Convenciones

- Código, comentarios y mensajes en español.
- PEP 8 con `black` y `isort` (perfil `black`), líneas de 100.
- Anotaciones de tipo en el código nuevo; Python mínimo 3.10.
- Captura excepciones concretas, o registra el motivo: no ocultes errores con `except: pass`.

---

**Más documentación:**
- [Plugins](./plugins/README.md)
- [IA](./ai/README.md)
- [Pruebas](./tests/README.md)
