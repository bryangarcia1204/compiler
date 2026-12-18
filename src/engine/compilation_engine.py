# compilation_engine.py
import os
import queue
import re
import shutil
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

from ..builder.native import args_for_file
from ..builder.offline import is_network_error
from ..compilers.base import native_output_path
from ..compilers.registry import CompilerRegistry
from ..detector.language_detector import LanguageDetector
from ..utils import logger, platform_info
from ..utils.args import split_args
from ..utils.install_hints import tool_hint
from .network_hints import network_hint

log = logger.Logger()

# Configuración multiplataforma para ocultar ventanas
if sys.platform == "win32":
    CREATE_NO_WINDOW = 0x08000000
    STARTUP_INFO = subprocess.STARTUPINFO()
    STARTUP_INFO.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    STARTUP_INFO.wShowWindow = 0
else:
    CREATE_NO_WINDOW = 0
    STARTUP_INFO = None


class CompilationEngine:
    """Gestiona la ejecución de compiladores, intérpretes y empaquetadores."""

    def __init__(self, project_dir: Optional[str] = None):
        self.process = None
        self.output_queue: queue.Queue = queue.Queue()
        self.project_dir = project_dir or os.getcwd()
        self.config = None
        self.detector = LanguageDetector()
        if project_dir:
            from ..config.compilador_config import CompiladorConfig

            self.config = CompiladorConfig(project_dir, auto_create=False)

    def _get_build_command_from_config(self, language: str) -> Optional[str]:
        """Obtiene comando de build desde .compilador"""
        if self.config:
            return self.config.get_build_command_for_language(language)
        return None

    def build_package_command(
        self, file_path, tool, output_path=None, extra_args=None, target="native"
    ):
        """Construye (cmd, cwd, post_actions) para empaquetar."""
        extra_args = extra_args or []
        name = (tool.get("name") or "").lower()

        language = self.detector.detect(file_path)

        # Delegar en estrategia de empaquetado si existe
        strategy = CompilerRegistry.get(name)
        if strategy and hasattr(strategy, "build_package_command"):
            return strategy.build_package_command(file_path, output_path, extra_args, target)

        # ── 4. VERIFICAR SI .compilador TIENE UN COMANDO DEFINIDO ──
        if self.config and language:
            config_cmd = self._get_build_command_from_config(language.get("language", "").lower())
            if config_cmd:
                log.info(
                    f"[CompilationEngine] Usando comando desde .compilador para {language.get('language')}: {config_cmd}"
                )
                # Dividir el comando y reemplazar placeholders
                cmd_parts = split_args(config_cmd)
                cmd_parts = [p.replace("{file}", file_path) for p in cmd_parts]
                if output_path:
                    cmd_parts = [p.replace("{output}", output_path) for p in cmd_parts]
                if target != "native":
                    cmd_parts = [p.replace("{target}", target) for p in cmd_parts]
                # Variables de entorno
                return cmd_parts, None, []

        # Fallback: usar la estrategia de compilación con output_type='exe'
        if strategy:
            return strategy.build_command(file_path, output_path, extra_args, "exe", False, target)

        # Si no hay estrategia, lanzar error (como original)
        raise ValueError(f"Herramienta de empaquetado no soportada: {tool.get('name')}")

    def build_command_for(
        self,
        file_path,
        tool,
        output_path=None,
        extra_args=None,
        output_type="",
        release_mode=False,
        target="native",
    ):
        """Construye (cmd, cwd, post_actions) según tool, file_path y output_type."""
        extra_args = extra_args or []

        # ── 1. WASM ──
        if output_type == "wasm":
            if shutil.which("emcc"):
                log.debug("[CompilationEngine] Usando emcc para WASM")
                cmd = [
                    "emcc",
                    file_path,
                    "-o",
                    output_path or (os.path.splitext(file_path)[0] + ".wasm"),
                ]
                return cmd, None, []
            if shutil.which("wasm-pack"):
                log.debug("[CompilationEngine] Usando wasm-pack para WASM")
                cmd = ["wasm-pack", "build"]
                cwd = os.path.dirname(file_path) or None
                return cmd, cwd, []

        # ── 2. OBTENER NOMBRE DE LA HERRAMIENTA Y LENGUAJE ──
        name = (tool.get("name") if tool.get("name") else tool.get("command") or "").lower()
        language = self.detector.detect(file_path)

        # ── 3. DELEGAR EN ESTRATEGIA ──
        strategy = CompilerRegistry.get(name)
        if strategy:
            log.debug(f"[CompilationEngine] Usando estrategia para: {name}")
            return strategy.build_command(
                file_path, output_path, extra_args, output_type, release_mode, target
            )

        # ── 4. VERIFICAR SI .compilador TIENE UN COMANDO DEFINIDO ──
        if self.config and language:
            config_cmd = self._get_build_command_from_config(language.get("language", "").lower())
            if config_cmd:
                log.info(
                    f"[CompilationEngine] Usando comando desde .compilador para {language.get('language')}: {config_cmd}"
                )
                # Dividir el comando y reemplazar placeholders
                cmd_parts = split_args(config_cmd)
                cmd_parts = [p.replace("{file}", file_path) for p in cmd_parts]
                if output_path:
                    cmd_parts = [p.replace("{output}", output_path) for p in cmd_parts]
                if target != "native":
                    cmd_parts = [p.replace("{target}", target) for p in cmd_parts]
                # Variables de entorno
                return cmd_parts, None, []

        # ── 5. FALLBACK LEGACY ──
        log.debug(f"[CompilationEngine] Sin estrategia para '{name}', usando fallback original")
        cmd, cwd, post_actions = self._legacy_fallback(
            file_path, tool, output_path, extra_args, output_type, release_mode
        )
        return cmd, cwd, post_actions

    def _legacy_fallback(
        self,
        file_path,
        tool,
        output_path=None,
        extra_args=None,
        output_type="exe",
        release_mode=False,
    ):
        """
        Copia exacta del código original de build_command_for
        para el caso de "compiler" e "interpreter".
        """
        extra_args = extra_args or []
        cmd = None
        post_actions = []

        out = output_path

        # Fallback for C/C++ and other compilers
        if tool.get("type") == "compiler":
            log.debug("[CompilationEngine] Fallback para C/C++ y otros lenguajes compilados")
            cmd = [tool["command"]]
            out = native_output_path(out or os.path.splitext(file_path)[0], output_type)
            if output_type in ("dll", "so", "dylib", "pyd"):
                cmd.append("-shared")
            if output_type in ("obj", "o"):
                cmd.append("-c")
            # Nunca escribir encima del archivo fuente
            if os.path.abspath(out) == os.path.abspath(file_path):
                out += ".out"
            command = os.path.splitext(os.path.basename(tool["command"]))[0].lower()
            if command == "cl":
                # MSVC no usa -o ni -shared
                if output_type in ("obj", "o"):
                    cmd = [tool["command"], "/nologo", "/c", file_path, f"/Fo:{out}"]
                else:
                    cmd = [tool["command"], "/nologo", file_path, f"/Fe:{out}"]
                    if output_type in ("dll", "so", "dylib", "pyd"):
                        cmd.insert(2, "/LD")
            elif command == "zig":
                if file_path.endswith(".zig"):
                    sub = "build-exe"
                    if output_type in ("dll", "so", "dylib", "pyd"):
                        sub = "build-lib"
                    elif output_type in ("obj", "o"):
                        sub = "build-obj"
                    cmd = [tool["command"], sub, file_path, f"-femit-bin={out}"]
                    if sub == "build-lib":
                        cmd.append("-dynamic")
                else:
                    cmd.insert(1, "cc" if file_path.endswith(".c") else "c++")
                    cmd.extend([file_path, "-o", out])
            else:
                cmd.extend([file_path, "-o", out])
            if extra_args:
                cmd.extend(extra_args)
            return cmd, None, post_actions

        # Interpreter fallback
        if tool.get("type") == "interpreter":
            log.debug("[CompilationEngine] Fallback para lenguajes interpretados")
            cmd = [tool["command"], file_path]
            if extra_args:
                cmd.extend(extra_args)
            return cmd, None, post_actions

        # Si no matcheó nada
        log.debug("[CompilationEngine] No ha matcheado con ningún lenguaje de la lista")
        return None, None, []

    def build_compile_command(
        self,
        file_path,
        tool,
        output_path=None,
        extra_args=None,
        output_type="",
        release_mode=False,
        target="native",
    ):
        """
        Como build_command_for, pero si el archivo es C/C++ y usa otros del proyecto añade
        esas fuentes, sus rutas -I y las librerías con las que hay que enlazar.
        """
        extra_args = list(extra_args or [])
        cmd, cwd, post_actions = self.build_command_for(
            file_path, tool, output_path, extra_args, output_type, release_mode, target
        )
        if not cmd or not self._is_gcc_like(cmd) or not os.path.isfile(file_path):
            return cmd, cwd, post_actions

        objects_only = output_type in ("obj", "o", "a", "lib")
        project_args = args_for_file(file_path, objects_only)
        if any(a.startswith("-std=") for a in extra_args):
            project_args = [a for a in project_args if not a.startswith("-std=")]
        project_args = [a for a in project_args if a not in cmd]
        shared = output_type in ("dll", "so", "dylib", "pyd")
        # -fPIC solo hace falta (y solo se admite sin aviso) fuera de Windows
        if shared and not platform_info.is_windows() and "-fPIC" not in cmd:
            project_args.append("-fPIC")
        # En macOS un módulo de Python no enlaza con libpython: los símbolos los da el intérprete
        if output_type == "pyd" and platform_info.is_macos() and "dynamic_lookup" not in cmd:
            project_args += ["-undefined", "dynamic_lookup"]
        # El enlazador solo usa una librería si aparece después del código que la necesita
        cmd = cmd + project_args
        libraries = [a for a in cmd if a.startswith("-l")]
        cmd = [a for a in cmd if not a.startswith("-l")] + list(dict.fromkeys(libraries))
        return cmd, cwd, post_actions

    @staticmethod
    def _is_gcc_like(cmd):
        name = os.path.splitext(os.path.basename(cmd[0]))[0].lower()
        return bool(re.search(r"(^|-)(gcc|g\+\+|clang|clang\+\+|cc|c\+\+|zig)(-\d+)?$", name))

    @staticmethod
    def prepare_command(
        cmd: List[str], cwd: Optional[str] = None
    ) -> Tuple[List[str], Optional[Dict[str, str]]]:
        """
        Deja el comando listo para subprocess (lista, sin shell) en cualquier sistema:
        quita el prefijo ["env", "K=V", ...] y devuelve esas variables en un entorno completo
        (o None si no hay), y en Windows cambia npm, npx, pkg... por la ruta de su .cmd.
        """
        cmd, extra_env = platform_info.split_env_prefix(list(cmd))
        cmd = platform_info.resolve_command(cmd)
        env = {**os.environ, **extra_env} if extra_env else None
        return cmd, env

    @staticmethod
    def explain_failure(cmd: List[str], output: str) -> str:
        """Explicación para añadir a la salida de un comando fallido, o ""."""
        if cmd and is_network_error(output):
            return network_hint(cmd)
        return ""

    @staticmethod
    def missing_tool_message(cmd: List[str]) -> str:
        """Qué decir cuando el sistema no encuentra el programa del comando."""
        name = cmd[0] if cmd else ""
        message = f"No se encuentra '{name}'. Comprueba que está instalado y en el PATH."
        hint = tool_hint(name) if name else ""
        return f"{message}\nPara instalarlo: {hint}" if hint else message

    def _run_subprocess(self, cmd, cwd=None, timeout=None):
        cmd, env = self.prepare_command(cmd, cwd)
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
                cwd=cwd,
                env=env,
                creationflags=CREATE_NO_WINDOW,
                startupinfo=STARTUP_INFO,
            )
        except subprocess.TimeoutExpired:
            return -1, "", "Tiempo de ejecución excedido."
        except FileNotFoundError:
            if cwd and not os.path.isdir(cwd):
                return -1, "", f"No existe la carpeta de trabajo: {cwd}"
            return -1, "", self.missing_tool_message(cmd)
        except (OSError, ValueError) as e:  # permisos, ejecutable no válido, argumento nulo
            return -1, "", f"No se pudo ejecutar '{cmd[0]}': {e}"
        stdout = self._text(result.stdout)
        stderr = self._text(result.stderr)
        if result.returncode != 0:
            hint = self.explain_failure(cmd, stdout + "\n" + stderr)
            if hint:
                stderr = "\n".join(filter(None, [stderr, hint]))
        return result.returncode, stdout, stderr

    @staticmethod
    def _text(data) -> str:
        return data if isinstance(data, str) else platform_info.decode_output(data)

    @staticmethod
    def _cargo_executables(target_dir: str) -> List[str]:
        """
        Ejecutables que deja cargo en target/<perfil>/ (o target/<triple>/<perfil>/). No se
        miran build/, deps/... (scripts de build y copias con hash) y, en Windows, donde
        todo archivo "es ejecutable", solo los .exe.
        """
        skip = {"build", "deps", "incremental", ".fingerprint", "examples"}
        found = []
        for root, dirs, files in os.walk(target_dir):
            dirs[:] = [d for d in dirs if d not in skip]
            for name in files:
                path = os.path.join(root, name)
                if platform_info.is_windows():
                    if name.lower().endswith(".exe"):
                        found.append(path)
                elif os.access(path, os.X_OK) and not os.path.splitext(name)[1]:
                    found.append(path)
        return found

    @staticmethod
    def _archiver_command(obj_path: str, lib_path: str) -> Optional[List[str]]:
        """Comando para crear una librería estática con lo que haya instalado."""
        for tool in ("ar", "llvm-ar"):
            if shutil.which(tool):
                return [tool, "rcs", lib_path, obj_path]
        if platform_info.is_windows() and shutil.which("lib"):
            return ["lib", "/nologo", f"/OUT:{lib_path}", obj_path]
        return None

    def _perform_post_actions(self, post_actions, cwd=None):
        """Ejecuta acciones posteriores. Devuelve la lista de errores (vacía si todo fue bien)."""
        errors = []
        for action in post_actions:
            kind = action[0]
            try:
                if kind == "cargo_move":
                    dest = action[1]
                    candidates = self._cargo_executables(os.path.join(cwd or ".", "target"))
                    if candidates:
                        src = sorted(candidates, key=os.path.getmtime)[-1]
                        shutil.move(src, dest)
                    else:
                        errors.append("Cargo no generó ningún ejecutable en 'target'.")
                elif kind == "archive":
                    obj_path, lib_path = action[1]
                    archiver = self._archiver_command(obj_path, lib_path)
                    if not archiver:
                        errors.append(
                            "No se encontró 'ar', 'llvm-ar' ni 'lib' (MSVC) para crear "
                            "la librería estática."
                        )
                        continue
                    result = subprocess.run(archiver, capture_output=True, cwd=cwd)
                    if result.returncode != 0:
                        detail = self._text(result.stderr) or self._text(result.stdout)
                        errors.append(f"No se pudo crear {lib_path}: {detail}")
                elif kind == "jar":
                    jar_path = action[1]
                    class_dir = action[2] or os.path.dirname(jar_path)
                    if shutil.which("jar"):
                        result = subprocess.run(["jar", "cf", jar_path, "-C", class_dir, "."])
                        if result.returncode != 0:
                            errors.append(f"No se pudo crear {jar_path}.")
                    else:
                        shutil.make_archive(os.path.splitext(jar_path)[0], "zip", class_dir)
                        zipname = os.path.splitext(jar_path)[0] + ".zip"
                        if os.path.exists(zipname):
                            shutil.move(zipname, jar_path)
                elif kind == "wheel_move":
                    dest = action[1]
                    dist_dir = os.path.join(cwd or ".", "dist")
                    if os.path.isdir(dist_dir):
                        wheels = [f for f in os.listdir(dist_dir) if f.endswith(".whl")]
                        if wheels:
                            wheels.sort(
                                key=lambda f: os.path.getmtime(os.path.join(dist_dir, f)),
                                reverse=True,
                            )
                            src = os.path.join(dist_dir, wheels[0])
                            if os.path.isdir(dest):
                                shutil.move(src, os.path.join(dest, wheels[0]))
                            else:
                                shutil.move(src, dest)
                elif kind == "move":
                    src = action[1]
                    dst = action[2]
                    if not os.path.isabs(src):
                        src = os.path.join(cwd or ".", src)
                    if os.path.exists(src):
                        shutil.move(src, dst)
            except Exception as e:
                log.error(f"Post action failed: {e}")
                errors.append(f"Falló la acción '{kind}': {e}")
        return errors

    def compile(
        self,
        file_path,
        tool,
        output_path=None,
        extra_args=None,
        output_type="",
        release_mode=False,
        target="native",
    ):
        """Compila o interpreta un archivo usando la herramienta especificada."""
        cmd, cwd, post_actions = self.build_compile_command(
            file_path, tool, output_path, extra_args, output_type, release_mode, target
        )
        if not cmd:
            return {
                "success": False,
                "stdout": "",
                "stderr": "No se pudo construir el comando para esta combinación.",
                "returncode": -1,
                "output_file": None,
            }

        timeout = 300
        if output_type in ("cargo-release", "wasm", "apk", "jar", "whl"):
            timeout = 600

        log.debug(f"[CompilationEngine] [Compile] Comando a utilizar: {' '.join(cmd)}")
        returncode, stdout, stderr = self._run_subprocess(cmd, cwd=cwd, timeout=timeout)

        if returncode == 0 and post_actions:
            errors = self._perform_post_actions(post_actions, cwd)
            if errors:
                returncode = -1
                stderr = "\n".join(filter(None, [stderr, *errors]))

        output_file = output_path
        if not output_file and post_actions:
            for a in post_actions:
                if a[0] == "cargo_move":
                    output_file = a[1]
                elif a[0] == "archive":
                    output_file = a[1][1]
                elif a[0] == "jar":
                    output_file = a[1]
                elif a[0] == "wheel_move":
                    output_file = a[1]

        result = {
            "success": returncode == 0,
            "stdout": stdout,
            "stderr": stderr,
            "returncode": returncode,
            "output_file": output_file,
        }
        return result

    def package(self, file_path, tool, output_path=None, extra_args=None, target="native"):
        """Empaqueta un script interpretado usando la herramienta especificada."""
        cmd, cwd, post_actions = self.build_package_command(
            file_path, tool, output_path, extra_args, target
        )
        if not cmd:
            return {
                "success": False,
                "stdout": "",
                "stderr": "No se pudo construir el comando para empaquetado.",
                "returncode": -1,
                "output_file": None,
            }

        timeout = 600
        log.debug(f"[CompilationEngine] [Package] Comando a utilizar: {' '.join(cmd)}")
        returncode, stdout, stderr = self._run_subprocess(cmd, cwd=cwd, timeout=timeout)

        if returncode == 0 and post_actions:
            errors = self._perform_post_actions(post_actions, cwd=cwd)
            if errors:
                returncode = -1
                stderr = "\n".join(filter(None, [stderr, *errors]))

        output_file = output_path
        if not output_file and post_actions:
            for a in post_actions:
                if a[0] == "wheel_move":
                    output_file = a[1]

        result = {
            "success": returncode == 0,
            "stdout": stdout,
            "stderr": stderr,
            "returncode": returncode,
            "output_file": output_file,
        }
        return result
