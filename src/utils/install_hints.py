# src/utils/install_hints.py
"""
Cómo instalar lo que falta, según el sistema: Linux (apt, dnf, pacman, zypper, apk),
macOS (Homebrew y Xcode) y Windows (winget, MSYS2 y vcpkg).

Si no se conoce el paquete exacto, se dice qué hace falta en vez de inventar un comando.
"""

import os
import re
import shutil
import sys
from functools import lru_cache
from typing import Dict, Iterable, Optional

_LINUX_MANAGERS = {
    "apt": ("apt-get", "apt install"),
    "dnf": ("dnf", "dnf install"),
    "zypper": ("zypper", "zypper install"),
    "pacman": ("pacman", "pacman -S"),
    "apk": ("apk", "apk add"),
}
_BUILD_TOOLS = (
    "winget install Microsoft.VisualStudio.2022.BuildTools --override "
    '"--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"'
)
_XCODE = "xcode-select --install"

# Herramienta -> paquete en cada gestor. "url" es la alternativa oficial si no hay paquete.
# En "brew" y "winget" un texto con espacios es ya el comando completo.
_TOOLS: Dict[str, Dict[str, str]] = {
    "gcc": {
        "apt": "build-essential",
        "dnf": "gcc",
        "zypper": "gcc",
        "pacman": "base-devel",
        "apk": "build-base",
        "brew": _XCODE,
        "winget": _BUILD_TOOLS,
    },
    "g++": {
        "apt": "build-essential",
        "dnf": "gcc-c++",
        "zypper": "gcc-c++",
        "pacman": "base-devel",
        "apk": "build-base",
        "brew": _XCODE,
        "winget": _BUILD_TOOLS,
    },
    "make": {"*": "make", "brew": _XCODE, "winget": "ezwinports.make"},
    "cmake": {"*": "cmake", "winget": "Kitware.CMake", "pip": "cmake"},
    "ninja": {
        "*": "ninja",
        "apt": "ninja-build",
        "dnf": "ninja-build",
        "apk": "ninja-build",
        "winget": "Ninja-build.Ninja",
        "pip": "ninja",
    },
    "meson": {"*": "meson", "winget": "mesonbuild.meson", "pip": "meson ninja"},
    "git": {"*": "git", "winget": "Git.Git"},
    "pkg-config": {
        "apt": "pkg-config",
        "dnf": "pkgconf-pkg-config",
        "zypper": "pkgconf-pkg-config",
        "pacman": "pkgconf",
        "apk": "pkgconf",
        "brew": "pkgconf",
    },
    "cargo": {"winget": "Rustlang.Rustup", "url": "https://rustup.rs"},
    "go": {
        "*": "go",
        "apt": "golang-go",
        "dnf": "golang",
        "winget": "GoLang.Go",
        "url": "https://go.dev/dl",
    },
    "node": {
        "*": "nodejs npm",
        "dnf": "nodejs nodejs-npm",
        "zypper": "nodejs-default npm-default",
        "brew": "node",
        "winget": "OpenJS.NodeJS.LTS",
        "url": "https://nodejs.org",
    },
    "javac": {
        "apt": "default-jdk",
        "dnf": "java-latest-openjdk-devel",
        "zypper": "java-21-openjdk-devel",
        "pacman": "jdk-openjdk",
        "apk": "openjdk21",
        "brew": "brew install --cask temurin",
        "winget": "EclipseAdoptium.Temurin.21.JDK",
        "url": "https://adoptium.net",
    },
    "mvn": {"*": "maven", "winget": "", "url": "https://maven.apache.org/download.cgi"},
    "gradle": {
        "pacman": "gradle",
        "apk": "gradle",
        "brew": "gradle",
        "url": "https://gradle.org/install",
    },
    "kotlinc": {
        "pacman": "kotlin",
        "brew": "kotlin",
        "url": "https://kotlinlang.org/docs/command-line.html",
    },
    "dotnet": {
        "dnf": "dotnet-sdk-10.0",
        "pacman": "dotnet-sdk",
        "apk": "dotnet10-sdk",
        "brew": "brew install --cask dotnet-sdk",
        "winget": "Microsoft.DotNet.SDK.10",
        "url": "https://dotnet.microsoft.com/download",
    },
    "swift": {"brew": _XCODE, "url": "https://www.swift.org/install"},
    "zig": {
        "dnf": "zig",
        "pacman": "zig",
        "apk": "zig",
        "brew": "zig",
        "winget": "zig.zig",
        "pip": "ziglang",
        "url": "https://ziglang.org/download",
    },
    "composer": {"*": "composer", "winget": "", "url": "https://getcomposer.org/download"},
    "mix": {"*": "elixir", "winget": "", "url": "https://elixir-lang.org/install.html"},
    "stack": {
        "apt": "haskell-stack",
        "pacman": "stack",
        "brew": "haskell-stack",
        "url": "https://docs.haskellstack.org",
    },
    "dart": {"url": "https://dart.dev/get-dart"},
    "bun": {"url": "https://bun.sh"},
    "emcc": {"brew": "emscripten", "url": "https://emscripten.org/docs/getting_started"},
}
_ALIASES = {
    "cc": "gcc",
    "clang": "gcc",
    "cl": "gcc",
    "ar": "gcc",
    "c++": "g++",
    "clang++": "g++",
    "rustc": "cargo",
    "rustup": "cargo",
    "npm": "node",
    "npx": "node",
    "jar": "javac",
    "java": "javac",
}

# (cabecera, nombre en pkg-config, apt, pacman, brew, vcpkg)
_LIBRARIES = [
    (r"Python\.h$", "", "python3-dev", "python", "python", ""),
    (r"curl/", "libcurl", "libcurl4-openssl-dev", "curl", "curl", "curl"),
    (r"openssl/", "openssl", "libssl-dev", "openssl", "openssl@3", "openssl"),
    (r"zlib\.h$", "zlib", "zlib1g-dev", "zlib", "zlib", "zlib"),
    (r"bzlib\.h$", "bzip2", "libbz2-dev", "bzip2", "bzip2", "bzip2"),
    (r"lzma\.h$", "liblzma", "liblzma-dev", "xz", "xz", "liblzma"),
    (r"zstd\.h$", "libzstd", "libzstd-dev", "zstd", "zstd", "zstd"),
    (r"png\.h$", "libpng", "libpng-dev", "libpng", "libpng", "libpng"),
    (r"jpeglib\.h$", "libjpeg", "libjpeg-dev", "libjpeg-turbo", "jpeg-turbo", "libjpeg-turbo"),
    (r"sqlite3\.h$", "sqlite3", "libsqlite3-dev", "sqlite", "sqlite", "sqlite3"),
    (
        r"(mysql/)?mysql\.h$",
        "mysqlclient",
        "default-libmysqlclient-dev",
        "mariadb-libs",
        "mysql-client",
        "libmysql",
    ),
    (r"libpq-fe\.h$", "libpq", "libpq-dev", "postgresql-libs", "libpq", "libpq"),
    (r"n?curses\.h$", "ncurses", "libncurses-dev", "ncurses", "ncurses", "pdcurses"),
    (r"readline/", "readline", "libreadline-dev", "readline", "readline", ""),
    (
        r"(SDL2/)?SDL_image\.h$",
        "SDL2_image",
        "libsdl2-image-dev",
        "sdl2_image",
        "sdl2_image",
        "sdl2-image",
    ),
    (r"(SDL2/)?SDL_ttf\.h$", "SDL2_ttf", "libsdl2-ttf-dev", "sdl2_ttf", "sdl2_ttf", "sdl2-ttf"),
    (
        r"(SDL2/)?SDL_mixer\.h$",
        "SDL2_mixer",
        "libsdl2-mixer-dev",
        "sdl2_mixer",
        "sdl2_mixer",
        "sdl2-mixer",
    ),
    (r"SDL2/|SDL\.h$", "sdl2", "libsdl2-dev", "sdl2-compat", "sdl2-compat", "sdl2"),
    (r"SFML/", "sfml-all", "libsfml-dev", "sfml", "sfml", "sfml"),
    (r"GLFW/", "glfw3", "libglfw3-dev", "glfw", "glfw", "glfw3"),
    (r"GL/glew\.h$", "glew", "libglew-dev", "glew", "glew", "glew"),
    (r"GL/(free)?glut\.h$", "glut", "freeglut3-dev", "freeglut", "freeglut", "freeglut"),
    (r"GL/glu\.h$", "glu", "libglu1-mesa-dev", "glu", "", ""),
    (r"GL/", "gl", "libgl1-mesa-dev", "mesa", "", ""),
    (r"X11/", "x11", "libx11-dev", "libx11", "", ""),
    (r"gtk/gtk\.h$", "gtk+-3.0", "libgtk-3-dev", "gtk3", "gtk+3", "gtk"),
    (r"glib\.h$", "glib-2.0", "libglib2.0-dev", "glib2", "glib", "glib"),
    (r"raylib\.h$", "raylib", "libraylib-dev", "raylib", "raylib", "raylib"),
    (r"uuid/uuid\.h$", "uuid", "uuid-dev", "util-linux-libs", "", ""),
    (r"libxml/", "libxml-2.0", "libxml2-dev", "libxml2", "libxml2", "libxml2"),
    (r"expat\.h$", "expat", "libexpat1-dev", "expat", "expat", "expat"),
    (r"yaml-cpp/", "yaml-cpp", "libyaml-cpp-dev", "yaml-cpp", "yaml-cpp", "yaml-cpp"),
    (r"fmt/", "fmt", "libfmt-dev", "fmt", "fmt", "fmt"),
    (r"spdlog/", "spdlog", "libspdlog-dev", "spdlog", "spdlog", "spdlog"),
    (r"gtest/", "gtest", "libgtest-dev", "gtest", "googletest", "gtest"),
    (r"jansson\.h$", "jansson", "libjansson-dev", "jansson", "jansson", "jansson"),
    (r"cjson/", "libcjson", "libcjson-dev", "cjson", "cjson", "cjson"),
    (r"json-c/", "json-c", "libjson-c-dev", "json-c", "json-c", "json-c"),
    (r"event2/", "libevent", "libevent-dev", "libevent", "libevent", "libevent"),
    (r"uv\.h$", "libuv", "libuv1-dev", "libuv", "libuv", "libuv"),
    (r"zmq\.h(pp)?$", "libzmq", "libzmq3-dev", "zeromq", "zeromq", "zeromq"),
    (r"opencv2/", "opencv4", "libopencv-dev", "opencv", "opencv", "opencv4"),
    (r"Eigen/", "eigen3", "libeigen3-dev", "eigen", "eigen", "eigen3"),
    (r"boost/", "", "libboost-all-dev", "boost", "boost", "boost"),
    (r"omp\.h$", "", "", "", "libomp", ""),
]
# Donde pkgconfig(...) no sirve
_RPM_PACKAGES = {r"Python\.h$": "python3-devel", r"boost/": "boost-devel"}


@lru_cache(maxsize=None)
def package_manager() -> str:
    """apt, dnf, zypper, pacman, apk, brew, winget, o "" si no se reconoce."""
    if sys.platform == "darwin":
        return "brew"
    if os.name == "nt":
        return "winget"
    return next((n for n, (tool, _) in _LINUX_MANAGERS.items() if shutil.which(tool)), "")


def _as_admin(command: str) -> str:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return command
    return f"{'doas' if shutil.which('doas') and not shutil.which('sudo') else 'sudo'} {command}"


def install_command(packages: str, manager: str) -> str:
    """Comando completo para instalar paquetes con un gestor."""
    if manager in _LINUX_MANAGERS:
        return _as_admin(f"{_LINUX_MANAGERS[manager][1]} {packages}")
    if manager == "brew":
        return f"brew install {packages}"
    return f"winget install {packages}"


def tool_hint(tool: str) -> str:
    """Cómo instalar una herramienta (cmake, go, npm...) en este sistema, o ""."""
    name = os.path.splitext(os.path.basename(tool))[0].lower()
    if name in ("pnpm", "yarn"):
        return f"npm install -g {name}"
    options = _TOOLS.get(_ALIASES.get(name, name))
    if not options:
        return ""
    manager = package_manager()
    package = options.get(manager, options.get("*", "") if manager else "")
    if " install" in package or package == _XCODE:
        return package
    if package:
        return install_command(package, manager)
    if options.get("url"):
        return options["url"]
    if options.get("pip"):
        return pip_command(options["pip"].split(), sys.executable)
    return ""


def library_hint(header: str) -> str:
    """Cómo instalar la librería que trae una cabecera de C/C++, o ""."""
    match = next((row for row in _LIBRARIES if re.match(row[0], header)), None)
    if match is None:
        return ""
    pattern, pkgconfig, apt, pacman, brew, vcpkg = match
    manager = package_manager()
    if manager == "winget":
        if header == "Python.h":
            return "reinstala Python desde python.org con las cabeceras de desarrollo"
        if not vcpkg:
            return ""
        prefix = os.environ.get("MINGW_PACKAGE_PREFIX")
        if prefix:  # consola de MSYS2
            return f"pacman -S {prefix}-{pacman}"
        return f"vcpkg install {vcpkg}  (https://vcpkg.io)"
    if manager in ("dnf", "zypper"):
        package = _RPM_PACKAGES.get(pattern) or (f"'pkgconfig({pkgconfig})'" if pkgconfig else "")
    elif manager == "apk":
        package = "python3-dev" if header == "Python.h" else ""
        if pkgconfig:
            package = f"'pc:{pkgconfig}'"
    else:
        package = {"apt": apt, "pacman": pacman, "brew": brew}.get(manager, "")
    return install_command(package, manager) if package else ""


def pip_command(packages: Iterable[str], python: str = "") -> str:
    """
    Comando de pip para el Python indicado. Si es el del sistema y no admite instalar
    paquetes (PEP 668), propone crear antes un entorno virtual en el proyecto.
    """
    names = " ".join(packages)
    executable = python or "python"
    if os.name == "nt":
        activate = r".venv\Scripts\python"
    else:
        activate = ".venv/bin/python"
    if _externally_managed(executable):
        return f"{_quote(executable)} -m venv .venv && {activate} -m pip install {names}"
    return f"{_quote(executable)} -m pip install {names}"


def _quote(path: str) -> str:
    return f'"{path}"' if " " in path else path


@lru_cache(maxsize=None)
def _externally_managed(python: str) -> bool:
    import subprocess

    code = (
        "import sys,sysconfig,os;"
        "print(sys.prefix==sys.base_prefix and "
        "os.path.exists(os.path.join(sysconfig.get_path('stdlib'),'EXTERNALLY-MANAGED')))"
    )
    try:
        result = subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.stdout.strip() == "True"


def known_error_hint(output: str) -> Optional[str]:
    """Programas que parecen instalados pero solo avisan de que faltan."""
    if re.search(r"invalid active developer path|no developer tools were found", output):
        return f"Faltan las herramientas de Xcode: {_XCODE}"
    if "Unable to locate a Java Runtime" in output:
        return f"No hay Java instalado: {tool_hint('javac')}"
    if "Python was not found" in output and "Microsoft Store" in output:
        return "No hay Python instalado: winget install Python.Python.3.13"
    if "no default toolchain" in output or "could not choose a version of" in output:
        return "Rust no tiene versión activa: rustup default stable"
    return None
