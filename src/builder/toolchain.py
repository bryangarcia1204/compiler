# src/builder/toolchain.py
"""
Con qué se compila el C/C++: gcc, clang o MSVC en este equipo, o un compilador cruzado.

El resto del programa describe las opciones al estilo de gcc; aquí se traducen a lo que
entiende cada compilador.
"""

import os
import re
import shutil
import subprocess
import sys
import sysconfig
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

from ..utils.args import split_args
from ..utils.target_manager import ArchTarget, OSTarget, TargetManager
from .model import BuildPlanError, Component

# Librerías que en Windows forman parte del propio sistema o no existen
_NOT_IN_MSVC = {"-lm", "-pthread", "-lpthread", "-ldl", "-lrt", "-lstdc++"}


def find_tool(name: str) -> Optional[str]:
    """Busca una herramienta en el PATH y junto al Python en uso (pip install cmake ninja)."""
    found = shutil.which(name)
    if found or getattr(sys, "frozen", False):
        return found
    return shutil.which(name, path=sysconfig.get_path("scripts"))


@dataclass
class Toolchain:
    """Compilador, formato de los archivos que genera y variables que necesita."""

    cc: List[str]
    cxx: List[str]
    ar: List[str]
    os: str  # windows | linux | macos | wasm: donde se ejecutará lo compilado
    platform: str = ""  # "" es este equipo
    msvc: bool = False
    env: Dict[str, str] = field(default_factory=dict)

    @property
    def is_cross(self) -> bool:
        return bool(self.platform)

    @property
    def object_suffix(self) -> str:
        return ".obj" if self.msvc else ".o"

    @property
    def exe_suffix(self) -> str:
        return {"windows": ".exe", "wasm": ".wasm"}.get(self.os, "")

    def filename(self, component: Component, python_suffix: str = "") -> str:
        """Nombre del archivo final de un componente de C/C++."""
        name = component.name
        if component.kind == "executable":
            return name + self.exe_suffix
        if component.kind == "static_library":
            return f"{name}.lib" if self.msvc else f"lib{name}.a"
        if component.kind == "shared_library":
            suffix = {"windows": ".dll", "macos": ".dylib"}.get(self.os, ".so")
            return ("" if self.os == "windows" else "lib") + name + suffix
        return name + python_suffix

    def depfile(self, obj: str) -> str:
        return os.path.splitext(obj)[0] + (".json" if self.msvc else ".d")

    def compile(
        self, source: str, obj: str, flags: List[str], includes: List[str], pic: bool
    ) -> List[str]:
        is_c = source.endswith(".c")
        dep = self.depfile(obj)
        if self.msvc:
            command = [*self.cc, "/nologo", "/c", "/O2", "/MD", "/utf-8"]
            command += [] if is_c else ["/EHsc"]
            command += msvc_flags(flags) + [f"/I{d}" for d in includes]
            return [*command, "/sourceDependencies", dep, source, f"/Fo:{obj}"]
        command = [*(self.cc if is_c else self.cxx), "-O2", *flags]
        if pic and self.os not in ("windows", "wasm"):
            command.append("-fPIC")
        command += [f"-I{d}" for d in includes]
        return [*command, "-MMD", "-MF", dep, "-c", source, "-o", obj]

    def archive(self, output: str, objects: List[str]) -> List[str]:
        if self.msvc:
            return ["lib", "/nologo", f"/OUT:{output}", *objects]
        return [*self.ar, "rcs", output, *objects]

    def link(
        self,
        component: Component,
        output: str,
        files: List[str],
        ldflags: List[str],
        cpp: bool,
        library_dirs: List[str],
    ) -> List[str]:
        """Enlaza un ejecutable, librería dinámica o módulo de Python."""
        shared = component.kind != "executable"
        if self.msvc:
            # De una DLL se enlaza su librería de importación, no la propia DLL
            files = [re.sub(r"\.dll$", ".lib", f) for f in files]
            command = [*self.cc, "/nologo", "/MD", *(["/LD"] if shared else []), *files]
            command += [f"/Fe:{output}", "/link", *msvc_libraries(ldflags)]
            if shared:
                command.append(f"/IMPLIB:{os.path.splitext(output)[0]}.lib")
            if component.kind == "python_module":
                command.append(f"/LIBPATH:{os.path.join(sys.base_prefix, 'libs')}")
            return command
        if self.os == "windows":
            ldflags = [f for f in ldflags if f not in ("-ldl", "-lrt")]
            if component.kind == "python_module":
                version = f"{sys.version_info.major}{sys.version_info.minor}"
                ldflags = [
                    *ldflags,
                    f"-L{os.path.join(sys.base_prefix, 'libs')}",
                    f"-lpython{version}",
                ]
        command = list(self.cxx if cpp else self.cc)
        if shared:
            command.append("-shared")
            if component.kind == "python_module" and self.os == "macos":
                command += ["-undefined", "dynamic_lookup"]
        command += ["-o", output, *files]
        if self.os in ("linux", "macos"):
            origin = "@loader_path" if self.os == "macos" else "$ORIGIN"
            for folder in dict.fromkeys(library_dirs):
                command.append(f"-Wl,-rpath,{origin}/{folder}")
        return command + ldflags

    def adapt(self, component: Component, commands: List[str]) -> Tuple[List[str], Dict[str, str]]:
        """Comandos y variables para que otra herramienta compile para esta plataforma."""
        if not self.is_cross:
            return commands, {}
        target = TargetManager.TARGETS[self.platform]
        compiler_env = {"CC": " ".join(self.cc), "CXX": " ".join(self.cxx)}
        if component.language == "go":
            arch = {"x86_64": "amd64", "x86": "386"}.get(target.arch.value, target.arch.value)
            system = {"macos": "darwin", "wasm": "wasip1"}.get(self.os, self.os)
            arch = "wasm" if self.os == "wasm" else arch
            return commands, {"GOOS": system, "GOARCH": arch, "CGO_ENABLED": "0"}
        if component.language == "rust":
            triple = target.triple.replace("wasm32-unknown-unknown", "wasm32-wasip1")
            env = {}
            if len(self.cc) == 1:
                variable = re.sub(r"\W", "_", triple).upper()
                env[f"CARGO_TARGET_{variable}_LINKER"] = self.cc[0]
            return [
                c + f" --target {triple}" if re.match(r"(cargo build|rustc)\b", c) else c
                for c in commands
            ], env
        if component.language == "c++" and self.cc:
            system = {"windows": "Windows", "macos": "Darwin", "wasm": "WASI"}.get(self.os, "Linux")
            result = []
            for command in commands:
                if command.startswith("cmake -S"):
                    command += f" -DCMAKE_SYSTEM_NAME={system}"
                    command += f" -DCMAKE_SYSTEM_PROCESSOR={target.triple.split('-')[0]}"
                elif command.startswith("make"):
                    command += f' "CC={compiler_env["CC"]}" "CXX={compiler_env["CXX"]}"'
                elif command.startswith("meson"):
                    raise BuildPlanError(
                        f"'{component.name}' usa Meson, que necesita su propio archivo cruzado:"
                        " añade --cross-file a 'commands' en .compilador."
                    )
                result.append(command)
            return result, compiler_env
        portable = {"java", "kotlin", "javascript", "typescript"}
        if component.language in portable or component.kind == "python_library":
            return commands, {}
        raise BuildPlanError(
            f"'{component.name}' ({component.language}) no se puede compilar para "
            f"{self.platform} desde este equipo. Usa --only para elegir otros componentes."
        )


def msvc_flags(flags: List[str]) -> List[str]:
    """Traduce opciones de compilación de gcc a cl."""
    result = []
    for flag in flags:
        if flag.startswith("-std="):
            standard = flag[5:].replace("gnu", "c")
            standard = standard.replace("c++23", "c++latest")
            number = re.sub(r"\D", "", standard)
            if standard.startswith("cc++"):
                standard = standard[1:]
            if standard.startswith("c++") and number in ("98", "03", "11"):
                standard = "c++14"
            elif not standard.startswith("c++"):
                if number in ("89", "90", "99"):
                    continue  # cl ya acepta C99 sin pedirlo
                standard = "c17" if number in ("17", "18", "23") else "c11"
            result.append(f"/std:{standard}")
        elif flag == "-fopenmp":
            result.append("/openmp")
        elif flag[:2] in ("-D", "-U", "-I"):
            result.append("/" + flag[1:])
        elif flag.startswith("/"):
            result.append(flag)
        # El resto (-pthread, -Wall, -f...) no tiene equivalente necesario
    return result


def msvc_libraries(flags: List[str]) -> List[str]:
    """Traduce opciones de enlace de gcc a link."""
    result = []
    for flag in flags:
        if flag in _NOT_IN_MSVC or flag == "-fopenmp":
            continue
        if flag.startswith("-l"):
            result.append(f"{flag[2:]}.lib")
        elif flag.startswith("-L"):
            result.append(f"/LIBPATH:{flag[2:]}")
        elif not flag.startswith("-"):
            result.append(flag)
    return result


@lru_cache(maxsize=None)
def msvc_environment() -> Optional[Dict[str, str]]:
    """Variables de Visual Studio: {} si cl ya está en el PATH, None si no está instalado."""
    if os.name != "nt":
        return None
    if shutil.which("cl"):
        return {}
    base = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    vswhere = os.path.join(base, "Microsoft Visual Studio", "Installer", "vswhere.exe")
    if not os.path.isfile(vswhere):
        return None
    script = r"VC\Auxiliary\Build\vcvars64.bat"
    found = subprocess.run(
        [vswhere, "-latest", "-products", "*", "-find", script], capture_output=True, text=True
    ).stdout.splitlines()
    if not found:
        return None
    result = subprocess.run(
        f'cmd /d /c ""{found[0]}" >nul && set"', capture_output=True, text=True, errors="replace"
    )
    pairs = (line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return {key.upper(): value for key, value in pairs} if result.returncode == 0 else None


def native_toolchain() -> Toolchain:
    """El compilador de este equipo; CC y CXX mandan."""
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    pairs = [("gcc", "g++"), ("clang", "clang++"), ("cc", "c++")]
    complete = [(a, b) for a, b in pairs if shutil.which(a) and shutil.which(b)]
    if not complete and "CC" not in os.environ:
        environment = msvc_environment()
        if environment is not None:
            return Toolchain(["cl"], ["cl"], ["lib"], system, msvc=True, env=environment)
    if complete:
        cc, cxx = complete[0]
    else:
        cc = next((a for a, _ in pairs if shutil.which(a)), "gcc")
        cxx = next((b for _, b in pairs if shutil.which(b)), "g++")
    cc, cxx = os.environ.get("CC") or cc, os.environ.get("CXX") or cxx
    if os.path.splitext(os.path.basename(cc))[0].lower() == "cl":
        return Toolchain([cc], [cc], ["lib"], system, msvc=True, env=msvc_environment() or {})
    return Toolchain(split_args(cc), split_args(cxx), ["ar"], system)


def cross_platforms() -> List[str]:
    """Plataformas para las que sabemos compilar proyectos."""
    return [n for n in TargetManager.TARGETS if n not in ("native", "nodejs", "electron")]


def cross_toolchain(platform: str, needs_compiler: bool = True) -> Toolchain:
    """Compilador cruzado (gcc cruzado o zig) para una plataforma como linux-arm64."""
    if platform not in cross_platforms():
        raise BuildPlanError(
            f"Plataforma desconocida: '{platform}'. Hay: {', '.join(cross_platforms())}"
        )
    target = TargetManager.TARGETS[platform]
    system = target.os.value
    prefix = TargetManager.get_compiler_prefix(platform)
    if prefix and shutil.which(prefix + "gcc"):
        cxx = prefix + "g++"
        return Toolchain([prefix + "gcc"], [cxx], [prefix + "ar"], system, platform)
    zig, zig_target = find_tool("zig"), TargetManager.get_zig_target(platform)
    if zig and zig_target:
        options = ["-target", zig_target]
        return Toolchain(
            [zig, "cc", *options], [zig, "c++", *options], [zig, "ar"], system, platform
        )
    if not needs_compiler:
        return Toolchain([], [], [], system, platform)
    packages = {
        (OSTarget.WINDOWS, ArchTarget.X86_64): "mingw64-gcc-c++ (Fedora) o mingw-w64 (Debian)",
        (OSTarget.LINUX, ArchTarget.ARM64): "gcc-aarch64-linux-gnu",
    }
    package = packages.get((target.os, target.arch))
    raise BuildPlanError(
        f"No hay compilador para {platform}. Instala Zig (sirve para todas): https://ziglang.org/download"
        + (f", o {package}." if package else ".")
    )


def get_toolchain(platform: str = "", needs_compiler: bool = True) -> Toolchain:
    if platform and platform != "native":
        return cross_toolchain(platform, needs_compiler)
    return native_toolchain()
