# src/builder/build_orchestrator.py
"""
Orquestador: ejecuta los pasos del build en orden de dependencias, en paralelo cuando se
puede y sin repetir lo que ya está al día. Lo usan por igual la CLI y la interfaz gráfica.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait

from ..utils import logger
from ..utils.install_hints import known_error_hint, library_hint, pip_command, tool_hint
from .configgen import required_manifests
from .model import BuildPlanError, BuildStep
from .offline import is_network_error, offline_hint, offline_variant
from .planner import BUILD_DIR, ProjectPlan, default_jobs, plan_steps
from .project import sync
from .toolchain import find_tool, native_toolchain

log = logger.Logger()


class BuildOrchestrator:
    """
    Uso: create_pipeline() prepara los pasos y run() los ejecuta.

    on_event(tipo, paso, texto) recibe el progreso; tipo es "start", "output" (una línea
    de un comando largo), "done", "skip" o "fail".

    offline: no intentar descargar nada; usar solo lo que ya está en este equipo.
    """

    def __init__(
        self,
        project_dir: str,
        jobs: int = 0,
        on_event: Callable[[str, BuildStep, str], None] | None = None,
        offline: bool = False,
    ):
        self.offline = offline
        self.project_dir = os.path.realpath(project_dir)
        self.requested_jobs = jobs
        self.jobs = jobs or default_jobs()
        self.on_event = on_event
        self.steps: list[BuildStep] = []
        self.plan: ProjectPlan | None = None
        self.warnings: list[str] = []
        self.error = ""
        self.created_files: list[str] = []
        self._manifests: dict[str, str] = {}
        self.env = os.environ.copy()
        self.platform = ""
        self.build_dir = os.path.join(self.project_dir, BUILD_DIR)
        self._state_path = os.path.join(self.build_dir, ".compilador-state.json")
        self._cancel = threading.Event()
        self._processes: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    # ── Preparación ──

    def create_pipeline(
        self,
        project_info: dict | None = None,
        target: str = "",
        only: Iterable[str] = (),
        include_optional: bool = False,
        platform: str = "",
    ) -> list[BuildStep]:
        """
        Analiza el proyecto, actualiza .compilador y calcula los pasos. Si algo lo impide,
        devuelve una lista vacía y deja el motivo en `error`.

        project_info se acepta por compatibilidad: el plan siempre sale del código actual.
        platform: sistema para el que se compila (linux-arm64...); vacío es este equipo.
        """
        self.steps, self.error = [], ""
        self.platform = "" if platform == "native" else platform
        self.build_dir = os.path.join(self.project_dir, BUILD_DIR, self.platform).rstrip(os.sep)
        self._state_path = os.path.join(self.build_dir, ".compilador-state.json")
        try:
            self.plan, config = sync(self.project_dir)
            self.warnings = list(self.plan.warnings)
            selected = config.get_target(target)
            if selected is None:
                names = ", ".join(str(t.get("name")) for t in config.get("targets", []))
                raise BuildPlanError(f"No existe el target '{target}'. Hay: {names or 'ninguno'}")
            custom = selected.get("steps") or []
            components = self._select(selected, custom, list(only), include_optional)
            self.jobs = self.requested_jobs or config.get_jobs() or default_jobs()
            self._load_environment(config.get_env_vars())
            self.steps = plan_steps(
                self.project_dir,
                components,
                self.plan.output_dir,
                self.jobs,
                custom if not only else [],
                self.plan.files,
                self.platform,
            )
            if config.should_clean_before_build():
                self.clean()
        except (BuildPlanError, ValueError) as e:
            self.error = str(e)
            log.error(f"[BuildOrchestrator] {e}")
        if not self.steps and not self.error:
            self.error = "No se ha encontrado nada que compilar en este proyecto."
        return self.steps

    def _select(self, target: dict, custom: list, only: list[str], include_optional: bool):
        """Componentes del target (o los pedidos con `only`) junto con todo lo que necesitan."""
        by_name = {c.name: c for c in self.plan.components}
        wanted = target.get("components", [] if custom else "all")
        if only:
            names = only
        elif wanted == "all":
            names = [n for n, c in by_name.items() if include_optional or not c.optional]
        else:
            names = [wanted] if isinstance(wanted, str) else list(wanted or [])
        step_names = {str(s.get("name")) for s in custom if isinstance(s, dict)}
        pending, chosen = list(names), set()
        while pending:
            name = pending.pop()
            if name in chosen or (name in step_names and name not in by_name):
                continue
            if name not in by_name:
                raise BuildPlanError(
                    f"No existe el componente '{name}'. Hay: {', '.join(by_name) or 'ninguno'}"
                )
            chosen.add(name)
            pending.extend(by_name[name].depends_on)
        return [c for c in self.plan.components if c.name in chosen]

    def _load_environment(self, variables: dict):
        self.env = {**os.environ, **native_toolchain().env}
        self.env.update({str(k): str(v) for k, v in (variables or {}).items()})
        # npm espera más de un minuto antes de rendirse si no hay conexión
        self.env.setdefault("npm_config_fetch_retry_mintimeout", "1000")
        self.env.setdefault("npm_config_fetch_retry_maxtimeout", "5000")
        ninja = find_tool("ninja")
        if ninja:
            # Reparte mejor el trabajo que make; no afecta a una carpeta ya configurada
            self.env.setdefault("CMAKE_GENERATOR", "Ninja")
            if not shutil.which("ninja", path=self.env.get("PATH")):
                folders = [self.env.get("PATH", ""), os.path.dirname(ninja)]
                self.env["PATH"] = os.pathsep.join(filter(None, folders))

    def clean(self):
        """Borra lo que generan los pasos de C/C++ y el estado del build."""
        for step in self.steps:
            if step.component and not step.heavy:
                for path in [*step.outputs, step.depfile]:
                    if path and os.path.isfile(path):
                        os.remove(path)
        for folder in ("obj", "cmake", "meson", "classes", "pyinstaller"):
            shutil.rmtree(os.path.join(self.build_dir, folder), ignore_errors=True)
        if os.path.exists(self._state_path):
            os.remove(self._state_path)

    # ── Ejecución ──

    def run(self, force: bool = False) -> bool:
        """Ejecuta los pasos. Devuelve False si alguno falla; el motivo queda en `error`."""
        if not self.steps:
            self.error = self.error or "No hay pasos de compilación para este proyecto."
            log.error(f"[BuildOrchestrator] {self.error}")
            return False
        self.error = ""
        self._cancel.clear()
        missing = self.missing_tools()
        if missing:
            self.error = "Faltan herramientas para compilar:\n" + "\n".join(missing)
            log.error(f"[BuildOrchestrator] {self.error}")
            return False
        self._write_manifests()
        self._reset_stale_cmake()

        state = {} if force else self._read_state()
        started = time.monotonic()
        try:
            ok = self._run_graph(state, force)
        finally:
            self._write_state(state)
        if not ok:
            self._discard_manifests()
        if ok:
            log.info(f"[BuildOrchestrator] Build completado en {time.monotonic() - started:.1f}s")
        else:
            log.error(f"[BuildOrchestrator] {self.error.splitlines()[0]}")
        return ok

    def artifacts(self) -> list[str]:
        """Archivos finales que existen: ejecutables, librerías, módulos..."""
        found = []
        for step in self.steps:
            if ":" in step.name:
                continue
            found += [p for p in step.outputs if os.path.isfile(p)]
            if step.heavy and not step.outputs:
                folder = step.cwd or self.project_dir
                folders = [os.path.join(self.build_dir, t, step.name) for t in ("cmake", "meson")]
                if "--target" in step.command:
                    triple = step.command[step.command.index("--target") + 1]
                    folders.append(os.path.join(folder, "target", triple, "release"))
                elif not self.platform:
                    folders.append(os.path.join(folder, "target", "release"))
                folders.append(os.path.join(self.project_dir, self.plan.output_dir, self.platform))
                for path in folders:
                    found += built_files(path)
                if os.path.basename(step.command[0]) == "make":
                    sources = set(self.plan.files)
                    found += [
                        path
                        for path in built_files(folder, binaries_only=True)
                        if os.path.relpath(path, self.project_dir).replace(os.sep, "/")
                        not in sources
                    ]
        return list(dict.fromkeys(found))

    def cancel(self):
        """Detiene el build desde otro hilo."""
        self._cancel.set()
        with self._lock:
            for process in self._processes:
                process.terminate()

    def _run_graph(self, state: dict[str, str], force: bool) -> bool:
        waiting = {s.name: set(s.depends_on) for s in self.steps}
        by_name = {s.name: s for s in self.steps}
        ready = [s.name for s in self.steps if not waiting[s.name]]
        position = {s.name: i for i, s in enumerate(self.steps)}
        running: dict[Future, str] = {}
        heavy_running = False
        failures: list[str] = []

        with ThreadPoolExecutor(max_workers=self.jobs) as pool:
            while ready or running:
                if failures or self._cancel.is_set():
                    ready = []
                # Un comando como make ya usa todos los núcleos: se ejecuta solo
                for name in sorted(ready, key=position.get):
                    if len(running) >= self.jobs or heavy_running:
                        break
                    step = by_name[name]
                    if step.heavy and running:
                        continue
                    ready.remove(name)
                    running[pool.submit(self._run_step, step, state, force)] = name
                    heavy_running = step.heavy
                if not running:
                    break
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    name = running.pop(future)
                    if by_name[name].heavy:
                        heavy_running = False
                    problem = future.result()
                    if problem:
                        failures.append(problem)
                        continue
                    for other, needed in waiting.items():
                        if name in needed:
                            needed.discard(name)
                            if not needed:
                                ready.append(other)
        if self._cancel.is_set():
            self.error = "Compilación cancelada."
        elif failures:
            self.error = "\n\n".join(failures)
        return not self.error

    def _run_step(self, step: BuildStep, state: dict[str, str], force: bool) -> str:
        """Ejecuta un paso. Devuelve "" si va bien o la explicación del fallo."""
        signature = self._signature(step)
        if not force and state.get(step.name) == signature and self._up_to_date(step):
            self._emit("skip", step)
            return ""
        self._emit("start", step)
        with self._lock:
            state.pop(step.name, None)
        try:
            os.makedirs(
                os.path.join(self.project_dir, self.plan.output_dir if self.plan else "dist"),
                exist_ok=True,
            )
            for path in step.outputs:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                if step.fresh_output and os.path.exists(path):
                    os.remove(path)
            for path, text in step.files.items():
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            code, output = self._attempt(step)
        except OSError as e:
            code, output = -1, str(e)

        if code == 0:
            absent = [p for p in step.outputs if not os.path.exists(p)]
            if absent and not step.heavy:
                code, output = -1, f"El comando terminó bien pero no creó {absent[0]}\n{output}"
        if code != 0:
            self._emit("fail", step, output)
            return self._explain(step, code, output)
        for path in step.outputs:
            if os.path.isdir(path):
                os.utime(path)
        with self._lock:
            state[step.name] = signature
        self._emit("done", step, output)
        return ""

    def _attempt(self, step: BuildStep) -> tuple[int, str]:
        """Ejecuta el comando del paso y, si falla, las alternativas que tengan sentido."""
        command: list[str] = step.command
        extra: dict[str, str] = {}
        if self.offline:
            command, extra = offline_variant(step)
        code, output = self._execute(command, step, extra)
        if code and not self._cancel.is_set() and not self.offline and is_network_error(output):
            command, extra = offline_variant(step)
            if (command, extra) != (step.command, {}):
                log.warning(f"[Build] Sin conexión: {step.name} se reintenta con lo descargado")
                code, retry = self._execute(command, step, extra)
                output = retry if code == 0 else f"{output}\n{retry}"
        if code and step.fallback and not self._cancel.is_set():
            log.warning(f"[Build] {step.name} falló en paralelo: se reintenta de uno en uno")
            code, output = self._execute(step.fallback, step, extra)
        return code, output

    def _execute(
        self, command: list[str], step: BuildStep, extra: dict[str, str]
    ) -> tuple[int, str]:
        command = [self._find(command[0]) or command[0], *command[1:]]
        # 0x08000000 = CREATE_NO_WINDOW: sin ventana de consola en Windows
        creationflags = 0x08000000 if os.name == "nt" else 0
        process = subprocess.Popen(
            command,
            cwd=step.cwd or self.project_dir,
            env={**self.env, **step.env, **extra},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        with self._lock:
            self._processes.add(process)
            if self._cancel.is_set():
                process.terminate()
        lines = []
        try:
            for line in process.stdout:
                lines.append(line)
                if step.heavy and self.on_event and line.strip():
                    self.on_event("output", step, line.rstrip())
            process.wait()
        finally:
            process.stdout.close()
            with self._lock:
                self._processes.discard(process)
        return process.returncode, "".join(lines)

    def _emit(self, kind: str, step: BuildStep, text: str = ""):
        if kind == "fail":
            log.error(f"[Build] {step.description}: falló")
        else:
            log.debug(f"[Build] {kind}: {step.description}")
        if self.on_event:
            self.on_event(kind, step, text)

    # ── Antes de ejecutar ──

    def _find(self, tool: str) -> str | None:
        if os.path.isabs(tool) or os.sep in tool:
            return tool if os.path.exists(tool) else None
        return shutil.which(tool, path=self.env.get("PATH")) or find_tool(tool)

    def missing_tools(self) -> list[str]:
        missing: dict[str, str] = {}
        for step in self.steps:
            tool = step.command[0]
            if tool in missing or self._find(tool):
                continue
            if step.depends_on and (os.sep in tool or tool.startswith(".")):
                continue  # lo puede crear un paso anterior
            hint = tool_hint(tool)
            missing[tool] = f"  - {tool} (para {step.component or step.name})" + (
                f": {hint}" if hint else ""
            )
        if missing and self.offline:
            missing[""] = (
                "  Sin internet: descarga esos instaladores en otro equipo con el mismo sistema"
                " y arquitectura, cópialos a este e instálalos."
            )
        return list(missing.values())

    def _write_manifests(self):
        """Crea los archivos sin los que la herramienta no arranca (Cargo.toml, go.mod...)."""
        if not self.plan:
            return
        active = {s.component for s in self.steps}
        for rel, text in required_manifests(self.plan).items():
            if self.plan.needed_files.get(rel) not in active:
                continue
            path = os.path.join(self.project_dir, *rel.split("/"))
            with open(path, "x", encoding="utf-8") as f:
                f.write(text)
            self.created_files.append(rel)
            self._manifests[rel] = text
            log.info(f"[BuildOrchestrator] Creado {rel}")

    def _discard_manifests(self):
        """
        Retira los manifiestos recién creados si el build falla: a medio completar (un go.mod sin
        sus dependencias), el siguiente intento los tomaría por los del proyecto.
        """
        for rel in list(self.created_files):
            path = os.path.join(self.project_dir, *rel.split("/"))
            try:
                with open(path, "r", encoding="utf-8") as f:
                    untouched = f.read() == self._manifests.get(rel)
                if untouched:
                    os.remove(path)
                    self.created_files.remove(rel)
            except OSError as e:
                log.warning(f"[BuildOrchestrator] No se pudo retirar {rel}: {e}")

    def _reset_stale_cmake(self):
        """Una caché de CMake hecha en otra ruta o con un compilador ausente no sirve."""
        base = os.path.join(self.build_dir, "cmake")
        if not os.path.isdir(base):
            return
        for name in os.listdir(base):
            cache = os.path.join(base, name, "CMakeCache.txt")
            if not os.path.isfile(cache):
                continue
            with open(cache, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            folder = re.search(r"^CMAKE_CACHEFILE_DIR:INTERNAL=(.+)$", text, re.MULTILINE)
            compiler_paths = re.findall(
                r"^CMAKE_C(?:XX)?_COMPILER:\w+=(/.+|\w:.+)$", text, re.MULTILINE
            )
            moved = folder and os.path.realpath(folder.group(1)) != os.path.realpath(
                os.path.join(base, name)
            )
            if moved or any(not os.path.exists(c) for c in compiler_paths):
                shutil.rmtree(os.path.join(base, name), ignore_errors=True)

    # ── Qué está al día ──

    def _signature(self, step: BuildStep) -> str:
        data = json.dumps(
            [
                step.command,
                step.cwd,
                sorted(step.files.items()),
                sorted(step.inputs),
                sorted(step.env.items()),
            ]
        )
        return hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]

    def _up_to_date(self, step: BuildStep) -> bool:
        if not step.inputs or not step.outputs:
            return False
        try:
            oldest = min(os.stat(p).st_mtime_ns for p in step.outputs)
            inputs = list(step.inputs)
            if step.depfile:
                inputs += read_depfile(step.depfile, step.cwd or self.project_dir)
            return all(os.stat(p).st_mtime_ns <= oldest for p in inputs)
        except OSError:
            return False

    def _read_state(self) -> dict[str, str]:
        try:
            with open(self._state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_state(self, state: dict[str, str]):
        try:
            os.makedirs(os.path.dirname(self._state_path), exist_ok=True)
            with open(self._state_path, "w", encoding="utf-8") as f:
                json.dump(state, f)
        except OSError as e:
            log.warning(f"[BuildOrchestrator] No se pudo guardar el estado: {e}")

    # ── Errores comprensibles ──

    def _explain(self, step: BuildStep, code: int, output: str) -> str:
        lines = output.strip().splitlines()
        important = [
            i
            for i, x in enumerate(lines)
            if re.search(r"\berror\b|undefined ref", x, re.IGNORECASE)
        ]
        if len(lines) > 60 and important:
            first = max(0, important[0] - 2)
            lines = lines[first : first + 25] + ["[...]"] + lines[-15:]
        elif len(lines) > 60:
            lines = lines[-60:]
        text = f"Falló '{step.name}' (código {code}): {step.description}\n" + "\n".join(lines)
        hints = self._hints(output)
        if is_network_error(output) or (self.offline and offline_variant(step)[1:] != ({},)):
            hints.insert(0, offline_hint(step))
        if hints:
            text += "\n\nPosible solución:\n" + "\n".join(f"  - {h}" for h in hints)
        return text

    @staticmethod
    def _hints(output: str) -> list[str]:
        hints = []
        for header in re.findall(r"fatal error: '?([\w./+-]+)'?(?: file not found|: )", output):
            hint = library_hint(header)
            hints.append(f"Falta la cabecera {header}" + (f": {hint}" if hint else "."))
        for library in re.findall(
            r"\bld[^\n]*: [^\n]*-l([\w.+-]+)|library '?(\w+)'? not found", output
        ):
            hints.append(f"Falta la librería {library[0] or library[1]} (paquete de desarrollo).")
        for module in re.findall(r"No module named '?([\w.]+)", output):
            name = module.split(".")[0]
            hints.append(f"Falta el paquete de Python {name}: {pip_command([name])}")
        for option in re.findall(r"-D[A-Z][A-Z0-9_]+=(?:OFF|ON|0|1)\b", output):
            hints.append(
                f"El propio proyecto sugiere {option}: añádelo a 'commands' en .compilador."
            )
        known = known_error_hint(output)
        if known:
            hints.append(known)
        if re.search(r"Killed signal|out of memory|cannot allocate memory", output, re.IGNORECASE):
            hints.append("Se acabó la memoria: baja build.jobs en .compilador.")
        return list(dict.fromkeys(hints))[:6]


def is_binary(path: str) -> bool:
    """True si es un programa o librería compilados (ELF, Mach-O o Windows), no un script."""
    magic = (b"\x7fELF", b"MZ", b"!<arch>", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")
    try:
        with open(path, "rb") as f:
            return f.read(8).startswith(magic)
    except OSError:
        return False


def built_files(folder: str, binaries_only: bool = False) -> list[str]:
    """Ejecutables y librerías que dejó una herramienta externa."""
    found = []
    skipped = {"CMakeFiles", "deps", "build", "incremental", "_deps"}
    if binaries_only:  # la carpeta del proyecto, no una de salida
        skipped |= {".git", "node_modules", ".venv", "venv", "dist", "target"}
    for current, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in skipped)
        for name in sorted(names):
            path = os.path.join(current, name)
            ext = os.path.splitext(name)[1].lower()
            if os.path.islink(path):
                continue
            if (
                ext in (".exe", ".dll", ".dylib", ".so", ".whl", ".jar")
                or ".so." in name
                or os.name != "nt"
                and not ext
                and os.access(path, os.X_OK)
                or (binaries_only and ext in (".a", ".lib"))
            ):
                if not binaries_only or is_binary(path):
                    found.append(path)
    return found


def read_depfile(path: str, cwd: str) -> list[str]:
    """Archivos que leyó el compilador, según su .d (formato de make)."""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    if path.endswith(".json"):  # MSVC
        return list(json.loads(text).get("Data", {}).get("Includes", []))
    text = text.replace("\\\n", " ")
    _, _, dependencies = text.partition(": ")
    names = re.findall(r"(?:\\ |[^\s])+", dependencies.split("\n")[0])
    return [os.path.join(cwd, n.replace("\\ ", " ")) for n in names]


def format_steps(steps: Iterable[BuildStep]) -> str:
    """Los pasos numerados en el orden en que se ejecutan."""
    lines = []
    for number, step in enumerate(steps, 1):
        after = f"  (después de: {', '.join(step.depends_on[:4])}" if step.depends_on else ""
        if after:
            after += f" y {len(step.depends_on) - 4} más)" if len(step.depends_on) > 4 else ")"
        lines.append(f"{number:>4}. {step.description}{after}")
    return "\n".join(lines)
