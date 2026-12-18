# Compilador / Empaquetador Profesional

Programa en Python con interfaz gráfica (PyQt5) y CLI que detecta los compiladores del equipo, compila o empaqueta archivos sueltos y construye proyectos completos de varios lenguajes. La IA es opcional: **el análisis y la compilación de proyectos tienen que funcionar sin ella**.

## Cómo trabajar aquí

- Responder en español. Código, comentarios, mensajes y commits también en español.
- Implementar primero y dejar las pruebas para el final.
- **Regla de oro:** Todo cambio en `src` debe ir acompañado de su actualización en `tests`. Si un test falla por un cambio en la API, **actualizar el test es una tarea prioritaria**. No ignorar los fallos de `pytest`.
- Commit o push solo cuando se pida.
- El objetivo es compilar cualquier proyecto. Nada de casos especiales para uno concreto (llama.cpp fue solo una prueba difícil).
- Reutilizar los archivos de build que el proyecto ya tenga; generar solo los que falten y no pisar nunca los del usuario.

## API de Plugins

- **Estabilidad:** `CompilerRegistry` debe mantener una interfaz estable.
- **Uso:** Usar siempre `CompilerRegistry.register()` y `CompilerRegistry.get()`.
- **Validación:** Todo plugin debe implementar el protocolo definido en `base.py`. No añadir lógica de terceros sin validar el hash y HTTPS.

## Comandos

```bash
.venv/bin/python compilador_gui.py            # GUI
.venv/bin/python -m src.cli.cli --help        # CLI (instalado: compilador-cli)
.venv/bin/python -m src.cli.cli build DIR     # --dry-run --only X --all --clean -j N -v --target T
                                              # --platform linux-arm64|windows-x86_64|...|list  --offline
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/test_builder.py -q
.venv/bin/isort src && .venv/bin/black src && .venv/bin/flake8 src   # el CI lo exige; líneas de 100
```

- `src` es un paquete con imports relativos: no se ejecuta `src/main.py` como script ni se importa `engine...` sin `src.`.
- La suite completa crea archivos en la raíz (`build/`, `dist/`, `out.zip`, `.compilador`...) y escribe en el HOME: mejor ejecutarla en una copia del repositorio con otro `HOME`.
- Python mínimo 3.10. En local se usa 3.15, por eso hay marcadores de versión en `requirements.txt`.

## Dos caminos de compilación

**Un archivo** (ventana principal, `compile`, `package`): `CompilerDetector` elige herramienta → `CompilationEngine` pide el comando a la estrategia del `CompilerRegistry` → se ejecuta y se aplican las `post_actions`. En C/C++, `build_compile_command` añade con `native.args_for_file` las demás fuentes, rutas `-I` y librerías que el archivo necesita, y pone los `-l` al final.

**Un proyecto** (`build`, ventana del generador), todo en `src/builder/`:

```
scanner → planner.analyze → project.sync → planner.plan_steps → BuildOrchestrator.run
archivos   componentes       .compilador     pasos ordenados       ejecución
```

| Archivo | Qué hace |
|---|---|
| `scanner.py` | Recorre el proyecto; distingue pruebas y ejemplos (`is_secondary`) |
| `model.py` | `Component` (qué se construye), `BuildStep` (un comando), `topological_order`, `BuildPlanError` |
| `native.py` | C/C++ sin build propio: `#include`, `main()`, reparto de fuentes, `-I`, estándar y librerías |
| `dependencies.py` | Dependencias externas por lenguaje y cabeceras que faltan |
| `toolchain.py` | Con qué se compila C/C++: gcc, clang, MSVC o un compilador cruzado (gcc cruzado o Zig) |
| `offline.py` | Variante sin internet de cada herramienta y cómo traer lo que falte |
| `planner.py` | Detecta los builds existentes, deduce el resto, relaciona lenguajes y crea los pasos |
| `configgen.py` | Genera Makefile, CMakeLists, setup.py, Cargo.toml, go.mod, package.json, pom.xml... |
| `project.py` | Combina lo detectado con `.compilador` y migra el formato antiguo |
| `build_orchestrator.py` | Ejecuta en paralelo, salta lo que está al día y explica los errores |

Reglas que hay que mantener:

- CLI y GUI usan el mismo `BuildOrchestrator`; no duplicar lógica de build fuera de `src/builder/`.
- Varios `main()`: un ejecutable por cada uno y el código común en la librería `<proyecto>_common`.
- El paso final de un componente se llama como el componente, así que `depends_on` sirve para ambos.
- Pasos `heavy` (make, cargo, npm...): usan todos los núcleos, se ejecutan de uno en uno y sin límite de tiempo.
- Los mensajes del compilador pueden venir traducidos: no buscar solo textos en inglés.
- Archivo generado = marca con huella (`configgen.stamp`). Si alguien lo edita, pasa a ser del usuario. Los que no pueden llevar marca (JSON, Cargo.toml, go.mod...) solo se crean si no existen.
- Con un build de CMake/Make/Cargo/Go en la raíz, los demás paquetes sueltos quedan como `optional`.
- Las opciones de C/C++ se describen al estilo de gcc y `toolchain.py` las traduce. No escribir `-fPIC`, `.o`, `.exe` ni `ar` fuera de ahí.
- Nada de suponer el equipo del autor: cada sugerencia de instalación sale de `src/utils/install_hints.py` (apt, dnf, zypper, pacman, apk, brew, winget, vcpkg, MSYS2). Si no se conoce el paquete, se da la web oficial o nada; no se inventan comandos.
- Sin internet se compila igual con lo ya descargado: si un paso falla por red se reintenta con `offline_variant`; `--offline` no toca la red. No comprobar la conexión llamando a un servidor.
- Un manifiesto creado en un build que falla se retira (un `go.mod` a medias rompería el siguiente intento).
- Compilación cruzada (`--platform`): salidas en `dist/<plataforma>/` e intermedios en `build/<plataforma>/`.
- Salidas: `dist/` (o `build.output_dir`), intermedios en `build/`, estado en `build/.compilador-state.json`.

## `.compilador` (YAML, versión 2)

Uno por proyecto, gestionado por `src/config/compilador_config.py`. Claves: `project`, `languages`, `dependencies`, `build`, `components`, `targets`, `env`, `ignore`, `ai`, `generated`. El análisis lo actualiza en cada build. `generated` guarda la huella de cada componente: si lo guardado no coincide, lo editó el usuario y manda su versión (`auto: false`). Si el YAML tiene errores, no se sobrescribe.

## Resto del código

- `src/main.py`: ventana principal. `src/cli/cli.py`: todos los comandos.
- `src/compilers/`: patrón estrategia. `built_in/` (gcc, g++, rust, go, java, dotnet, node, python) y `plugins/` (clang, emcc, pyinstaller, pkg, electron...). Cada módulo exporta `STRATEGY_CLASS`; `build_command` devuelve `(cmd, cwd, post_actions)`.
- `src/detector/`: herramientas instaladas. Usa el módulo C++ de `src/module/` si está compilado y, si no, una detección básica en Python.
- `src/proyect_editor/` (sic): `project_analyzer.py` (resumen y tipo de proyecto, se apoya en `builder`), `project_generator.py` (archivos con análisis, IA o plantillas) y su ventana.
- `src/plugins_market/`: instalar, cargar y registrar plugins. Ejecutan código de terceros: se validan id, hash y HTTPS. Los instalados van a `<CONFIG_DIR>/plugins` (`compilers/plugin_paths.py`), al final de `__path__`: no pueden sustituir ni desinstalar a los incluidos. `CompilerRegistry.load_errors` guarda los que no cargaron (`list-tools` los muestra).
- `src/utils/`: `ai_client.py` (proveedores en la nube y modelos locales con llama-cpp-python), `args.split_args` (usar siempre para dividir argumentos), `file_utils.write_with_backup`, `target_manager.py` (plataformas de compilación cruzada), `install_hints.py` (qué instalar en cada sistema) y `platform_info.py` (sistema actual y `python_command()`; las pruebas simulan otros sistemas con él).
- `src/engine/`: `prepare_command` resuelve las herramientas `.cmd` de Windows y el prefijo `env K=V`; los comandos van siempre como lista, nunca con shell; `network_hints.py` explica los fallos por falta de red.
- Nunca enviar a la IA la API key ni los valores de `env`.
- Datos del usuario: `~/.config/compilador/` (en Windows, `%APPDATA%\compilador`) y registros en `~/.compilador_app/logs/`.

## Estado (17-12-2026)

Rama `fix/errores-criticos`, subida a `origin` (commit `efc4206`). Git no tiene `user.name`/`user.email` configurados en este equipo.

Compilado y ejecutado de verdad en Linux: C, C++, Python + C++ (pybind11), TypeScript, Rust, Go, un proyecto mixto con web, llama.cpp entero con su CMake, y lua, cJSON, inih, kilo, sds y tinyexpr con y sin sus archivos de build. Compilación cruzada con Zig a linux-arm64, windows-x86_64 (los `.exe` se ejecutaron con Wine), macos-arm64 y wasm32. Modo sin internet probado sin red real (`unshare -n`) con npm, cargo y go.

GUI del generador: panel `src/proyect_editor/build_panel.py` con lista de componentes, plataforma, «Sin internet», Cancelar y «Ajustes...» (edita `.compilador` con un formulario).

### Falta por hacer

- [ ] **Nunca ejecutado:** Java, Kotlin, C#, Swift y Zig como proyectos; MSVC (los comandos solo están comprobados con pruebas, no con `cl` real); Windows y macOS reales; un modelo de IA local. Las sugerencias de instalación se contrastaron con los repositorios oficiales, pero solo se han ejecutado en Fedora.
- [ ] Compilación cruzada: los archivos `*_win.c`/`*_linux.c` y las librerías (`-l`) se eligen según este equipo, no según el destino. Meson necesita su `--cross-file` a mano. Los módulos de Python no se cruzan.
- [ ] Meson sin instalar: solo se compila desde el código si `meson.build` es sencillo; si no, se pide instalarlo.
- [ ] Sin internet: no hay orden para preparar las descargas de antemano (`cargo vendor`, `go mod vendor`...); se explica cómo hacerlo a mano.
- [ ] GUI: al abrir un proyecto guardado, el panel no se rellena hasta pulsar «Analizar proyecto».
- [ ] Deuda: `planner.py` (1200 líneas), `main.py`, `project_analyzer.py`; `compilers/plugins` (submódulo roto, sin `.gitmodules`) y `src/module/util/libwinpthread-1.dll.bak`.

Las pruebas de plugins e IA ya usan la API real (`CompilerRegistry.register/get`) y la suite completa pasa.

### Entorno local

Faltan `python3-devel` (necesario para `setup.py build_ext` y módulos pybind11), `cmake`, `meson`, `javac` y una versión activa de Rust (`rustup default stable`). Poco espacio en disco: no descargar SDK ni repositorios sin preguntar.
