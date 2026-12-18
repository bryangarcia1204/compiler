# 🤖 Integración con IA

Cómo usa el programa la inteligencia artificial y cómo usarla desde el código. La IA es
**opcional**: el análisis de proyectos, la generación de archivos de build y la compilación
funcionan sin ella. Todo lo que aparece aquí existe en `src/utils/ai_client.py`,
`src/proyect_editor/project_generator.py` y `src/proyect_editor/project_analyzer.py`.

---

## 📋 Contenido

1. [Qué hace la IA en el programa](#qué-hace-la-ia-en-el-programa)
2. [Proveedores](#proveedores)
3. [Configuración](#configuración)
4. [AIClient](#aiclient)
5. [Generar y mejorar archivos de un proyecto](#generar-y-mejorar-archivos-de-un-proyecto)
6. [Modelo local (GGUF)](#modelo-local-gguf)
7. [Sin conexión y errores](#sin-conexión-y-errores)
8. [Privacidad](#privacidad)
9. [Pruebas](#pruebas)

---

## Qué hace la IA en el programa

| Dónde | Para qué |
|---|---|
| `ProjectAnalyzer(use_ai=True).get_ai_veredict()` | Opinión sobre el tipo de proyecto, a partir del resumen del análisis. |
| `ProjectGenerator(use_ai=True).generate_config_files(info, custom_prompt)` | Archivos de build. Lo deducido del código manda, salvo que se pase un prompt propio. |
| `ProjectGenerator.enhance_files_with_ai(info, existing_files)` | Propuestas de mejora de los archivos y un comando de build. |
| CLI: `analyze`, `generate`, `enhance` con `--ai --provider ... --model ... --api-key ...` | Lo mismo desde la terminal. |

Lo que se deduce del código siempre es la base. La IA solo añade cosas o, si el usuario le
pide algo concreto, lo sustituye.

---

## Proveedores

| `provider` | Tipo | API key (variable) | Modelo por defecto |
|---|---|---|---|
| `plataformia` (por defecto) | nube | `PLATAFORMIA_API_KEY` | `agent-xs` |
| `deepseek` | nube | `DEEPSEEK_API_KEY` | `deepseek-coder` |
| `openai` | nube | `OPENAI_API_KEY` | `gpt-4o-mini` |
| `groq` | nube | `GROQ_API_KEY` | `llama3-70b-8192` |
| `huggingface` | nube | `HIGGING_API_KEY` | `deepseek-ai/DeepSeek-V4-Pro-0813:fireworks-ai` |
| `qwen-code` (alias `qwen` y `tinyllama`) | local, GGUF | — | `qwen2.5-coder-1.5b-instruct-q3_k_m.gguf` |

Los proveedores en la nube usan el paquete `openai` (todos tienen una API compatible); el
modelo local usa `llama-cpp-python`. Si falta el paquete que corresponde, el cliente se crea
igual, pero no está disponible (`is_available()` devuelve `False`) y `last_error` dice qué
instalar.

---

## Configuración

**Variables de entorno.** La GUI carga un archivo `.env` del directorio actual
(`python-dotenv`); la CLI usa las del sistema o `--api-key`.

```env
PLATAFORMIA_API_KEY=...
OPENAI_API_KEY=sk-...
GROQ_API_KEY=gsk_...
DEEPSEEK_API_KEY=...
QWEN_PATH=/ruta/al/modelo.gguf
```

**`.compilador`** (por proyecto):

```yaml
ai:
  enabled: false
  provider: plataformia
  model: agent-xs
  api_key: ""     # mejor en la variable de entorno: este archivo se comparte
```

**En código:**

```python
from src.utils.ai_client import AIClient

client = AIClient(provider="openai")                       # API key de OPENAI_API_KEY
client = AIClient(provider="groq", api_key="gsk_...", model="llama3-70b-8192")
client = AIClient(provider="openai", base_url="http://localhost:8000/v1", api_key="x")
```

`base_url` sirve para cualquier servidor compatible con la API de OpenAI (vLLM, LM Studio,
Ollama con su endpoint `/v1`...).

---

## AIClient

| Miembro | Descripción |
|---|---|
| `AIClient(provider="plataformia", api_key=None, base_url=None, model=None, model_path=None, n_ctx=8192, n_threads=4, verbose=False)` | Un proveedor desconocido lanza `ValueError`. Si falta la API key o el modelo, no falla: `client` queda en `None`. |
| `chat(messages, model=None, temperature=0.5, max_tokens=2000, **kwargs) -> Optional[str]` | Mensajes en formato OpenAI. Si falla, devuelve `None` y deja el motivo en `last_error`. Los `kwargs` van a la API (por ejemplo, `extra_body`). |
| `generate_code(prompt, context="", language="python") -> Optional[str]` | Pide solo código. |
| `analyze_project(project_summary) -> Optional[dict]` | Devuelve el JSON de la respuesta, aunque venga dentro de un bloque de Markdown o con texto alrededor. Si no hay JSON válido, `None`. |
| `is_available() -> bool` | Si hay cliente (y API key en los proveedores en la nube). No comprueba la red. |
| `last_error: str` | Por qué falló la última llamada, para mostrarlo al usuario. |

### Una pregunta

```python
client = AIClient(provider="openai")
respuesta = client.chat([
    {"role": "system", "content": "Eres un experto en compiladores."},
    {"role": "user", "content": "¿Qué opciones de gcc uso para una versión de producción?"},
])
if respuesta is None:
    print("Sin IA:", client.last_error)
```

### Conversación de varias vueltas

No hay un objeto conversación: se mantiene la lista de mensajes y se vuelve a llamar a `chat`.

```python
mensajes = [{"role": "system", "content": "Eres un experto en CMake."}]
for pregunta in ["¿Cómo enlazo una librería?", "¿Y si es estática?"]:
    mensajes.append({"role": "user", "content": pregunta})
    respuesta = client.chat(mensajes) or ""
    mensajes.append({"role": "assistant", "content": respuesta})
```

### Analizar un proyecto

```python
from src.proyect_editor.project_analyzer import ProjectAnalyzer

analyzer = ProjectAnalyzer("./mi_proyecto")
analyzer.analyze()
datos = client.analyze_project(analyzer.get_summary())
# {"project_type": ..., "suggested_configs": [...], "recommendations": [...], ...} o None
```

---

## Generar y mejorar archivos de un proyecto

`ProjectGenerator` devuelve los archivos como `{nombre: contenido}`; **no escribe nada**. Quien
lo llama decide qué guardar. Para no pisar archivos del usuario, usa
`src.utils.file_utils.write_with_backup`.

```python
from src.proyect_editor.project_analyzer import ProjectAnalyzer
from src.proyect_editor.project_generator import ProjectGenerator

info = ProjectAnalyzer("./mi_proyecto").analyze()

# Sin IA: lo que se deduce del código (Makefile, CMakeLists.txt, setup.py, Cargo.toml...)
files = ProjectGenerator().generate_config_files(info)

# Con IA: completa lo deducido; con prompt propio, su respuesta manda
generator = ProjectGenerator(use_ai=True, provider="openai")
files = generator.generate_config_files(info, custom_prompt="Usa un Makefile sencillo")

# Mejoras sobre archivos existentes
result = generator.enhance_files_with_ai(info, {"Makefile": open("Makefile").read()})
result["files"]           # archivos propuestos (o los mismos si la IA no respondió)
result["build_command"]   # {"command": ..., "description": ...} o None
```

La IA responde a `generate_config_files` con este formato, que `_parse_ai_response` convierte
en un diccionario:

```
--- Makefile ---
contenido
--- FIN ---
```

---

## Modelo local (GGUF)

```bash
pip install llama-cpp-python
```

```python
client = AIClient(
    provider="qwen-code",
    model_path="./models/qwen2.5-coder-1.5b-instruct-q3_k_m.gguf",
    n_ctx=8192,    # contexto
    n_threads=4,   # hilos de CPU
)
```

Si no se indica `model_path`, se usa `QWEN_PATH`, después `TINYLLAMA_PATH` y por último
`models/<modelo por defecto>`. La plantilla de chat sale del propio GGUF, y la generación usa
`seed=42`, `top_p=0.9` y `repeat_penalty=1.1`. El modelo local funciona sin internet.

---

## Sin conexión y errores

La IA en la nube falla rápido y explica el motivo:

- Timeout de conexión de **10 s**, **1 reintento** y lectura de hasta 180 s (por defecto, el
  paquete `openai` espera hasta 10 minutos y reintenta dos veces). Las constantes son
  `CONNECT_TIMEOUT`, `READ_TIMEOUT` y `MAX_RETRIES` en `ai_client.py`.
- Sin red, la llamada falla en cuanto el sistema no resuelve el nombre o no puede conectar
  (normalmente en menos de un segundo; como mucho, unos 20 s si la red no responde).
- `chat` nunca lanza la excepción. Devuelve `None` y deja en `last_error` un mensaje para el
  usuario:

| Situación | `last_error` |
|---|---|
| Sin conexión o servidor inaccesible | «Sin conexión con openai (...). La IA en la nube necesita internet: sin ella, usa un modelo local (qwen-code) o sigue sin IA.» |
| Tiempo agotado | «openai no ha respondido a tiempo (...).» |
| API key rechazada | «openai ha rechazado la API key. Revísala.» |
| Límite de uso o de saldo | «openai indica que se ha superado el límite de uso o de saldo.» |
| Falta la API key | «Falta la API key de openai (variable OPENAI_API_KEY)» |
| Falta el paquete | «La IA en la nube necesita el paquete openai: pip install openai» |

Cuando la IA no responde, `ProjectGenerator` y `ProjectAnalyzer` siguen sin ella con lo que se
deduce del código.

---

## Privacidad

- La API key nunca se envía en los mensajes. `CompiladorConfig.enhance_with_ai` quita
  `ai.api_key` antes de enviar la configuración.
- Los valores de `env` de `.compilador` no se envían a la IA.
- Con un proveedor en la nube, el resumen del proyecto (nombres de archivo, dependencias y
  fragmentos de código) sale del equipo. Si eso no es aceptable, usa el modelo local.

---

## Pruebas

Las pruebas no se conectan a ningún proveedor: sustituyen la clase `OpenAI` (o `Llama`) y
comprueban qué se envía y cómo se interpreta la respuesta. Ver `tests/test_ai_integration.py`
y [la guía de pruebas](../tests/README.md#ia-sin-conexión).

```python
from unittest.mock import MagicMock, patch

with patch("src.utils.ai_client.OPENAI_AVAILABLE", True), patch(
    "src.utils.ai_client.OpenAI", create=True
) as openai_falso:
    respuesta = MagicMock()
    respuesta.choices[0].message.content = '{"project_type": "library"}'
    openai_falso.return_value.chat.completions.create.return_value = respuesta
    client = AIClient(provider="openai", api_key="test")
    assert client.analyze_project("resumen") == {"project_type": "library"}
```
