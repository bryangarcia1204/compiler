# src/builder/native.py
"""
Análisis de proyectos C/C++ sin sistema de build propio.

Lee los #include y las definiciones para saber qué archivos forman cada ejecutable o
librería, qué rutas -I hacen falta y con qué librerías hay que enlazar.
"""

import os
import posixpath
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .model import Component
from .scanner import ProjectFile, distance, scan

SOURCE_EXTS = {".c", ".cpp", ".cc", ".cxx"}
CPP_EXTS = {".cpp", ".cc", ".cxx"}
HEADER_EXTS = {".h", ".hpp", ".hh", ".hxx", ".inl", ".ipp"}
_DEMO = re.compile(
    r"^((unit|smoke)?_?tests?|examples?|demos?|samples?|bench(mark)?s?|smoke)(\d*$|[_-])"
    r"|[_-](tests?|examples?|demo|bench(mark)?|smoke)\d*$",
    re.I,
)
GENERIC_NAMES = {"main", "app", "program", "index", "run", "start"}

# (cabecera, paquete de pkg-config, opciones si pkg-config no lo conoce)
_LIBRARIES = [
    (r"(math|tgmath|complex)\.h$", "", ["-lm"]),
    (
        r"(pthread\.h|thread|mutex|shared_mutex|future|condition_variable|threads\.h)$",
        "",
        ["-pthread"],
    ),
    (r"dlfcn\.h$", "", ["-ldl"]),
    (r"omp\.h$", "", ["-fopenmp"]),
    (r"curl/", "libcurl", ["-lcurl"]),
    (r"openssl/", "openssl", ["-lssl", "-lcrypto"]),
    (r"zlib\.h$", "zlib", ["-lz"]),
    (r"bzlib\.h$", "", ["-lbz2"]),
    (r"lzma\.h$", "liblzma", ["-llzma"]),
    (r"zstd\.h$", "libzstd", ["-lzstd"]),
    (r"png\.h$", "libpng", ["-lpng"]),
    (r"jpeglib\.h$", "libjpeg", ["-ljpeg"]),
    (r"sqlite3\.h$", "sqlite3", ["-lsqlite3"]),
    (r"(mysql/)?mysql\.h$", "mysqlclient", ["-lmysqlclient"]),
    (r"libpq-fe\.h$", "libpq", ["-lpq"]),
    (r"(n?curses)\.h$", "ncurses", ["-lncurses"]),
    (r"readline/", "readline", ["-lreadline"]),
    (r"SDL2/|SDL\.h$", "sdl2", ["-lSDL2"]),
    (r"(SDL2/)?SDL_image\.h$", "SDL2_image", ["-lSDL2_image"]),
    (r"(SDL2/)?SDL_ttf\.h$", "SDL2_ttf", ["-lSDL2_ttf"]),
    (r"(SDL2/)?SDL_mixer\.h$", "SDL2_mixer", ["-lSDL2_mixer"]),
    (r"SFML/Graphics", "sfml-graphics", ["-lsfml-graphics", "-lsfml-window", "-lsfml-system"]),
    (r"SFML/Audio", "sfml-audio", ["-lsfml-audio", "-lsfml-system"]),
    (r"SFML/Network", "sfml-network", ["-lsfml-network", "-lsfml-system"]),
    (r"GLFW/", "glfw3", ["-lglfw"]),
    (r"GL/glew\.h$", "glew", ["-lGLEW", "-lGL"]),
    (r"GL/(free)?glut\.h$", "", ["-lglut", "-lGLU", "-lGL"]),
    (r"GL/glu\.h$", "glu", ["-lGLU", "-lGL"]),
    (r"GL/gl\.h$", "gl", ["-lGL"]),
    (r"X11/", "x11", ["-lX11"]),
    (r"gtk/gtk\.h$", "gtk+-3.0", ["-lgtk-3"]),
    (r"glib\.h$", "glib-2.0", ["-lglib-2.0"]),
    (r"raylib\.h$", "raylib", ["-lraylib", "-lm"]),
    (r"uuid/uuid\.h$", "uuid", ["-luuid"]),
    (r"libxml/", "libxml-2.0", ["-lxml2"]),
    (r"expat\.h$", "expat", ["-lexpat"]),
    (r"yaml-cpp/", "yaml-cpp", ["-lyaml-cpp"]),
    (r"fmt/", "fmt", ["-lfmt"]),
    (r"spdlog/", "spdlog", ["-lspdlog", "-lfmt"]),
    (r"gtest/", "gtest", ["-lgtest", "-pthread"]),
    (r"jansson\.h$", "jansson", ["-ljansson"]),
    (r"cjson/", "libcjson", ["-lcjson"]),
    (r"json-c/", "json-c", ["-ljson-c"]),
    (r"event2/", "libevent", ["-levent"]),
    (r"uv\.h$", "libuv", ["-luv"]),
    (r"zmq\.h(pp)?$", "libzmq", ["-lzmq"]),
    (r"opencv2/", "opencv4", ["-lopencv_core", "-lopencv_imgproc", "-lopencv_highgui"]),
    (r"Eigen/", "eigen3", []),
    (r"boost/filesystem", "", ["-lboost_filesystem"]),
    (r"boost/program_options", "", ["-lboost_program_options"]),
    (r"boost/thread", "", ["-lboost_thread", "-pthread"]),
]

_CXX_STANDARDS = [
    ("c++23", r"#\s*include\s*<(print|expected|generator|mdspan)>"),
    (
        "c++20",
        r"#\s*include\s*<(concepts|ranges|span|format|coroutine|bit|numbers|source_location|"
        r"semaphore|latch|barrier|stop_token|compare)>|\bco_(await|yield|return)\b|"
        r"\brequires\s*[({]|\bconsteval\b|\bconstinit\b|<=>|std::jthread",
    ),
]

_STD_C_HEADERS = {
    "assert.h", "complex.h", "ctype.h", "errno.h", "fenv.h", "float.h", "inttypes.h", "iso646.h",
    "limits.h", "locale.h", "math.h", "setjmp.h", "signal.h", "stdalign.h", "stdarg.h",
    "stdatomic.h", "stdbool.h", "stddef.h", "stdint.h", "stdio.h", "stdlib.h", "stdnoreturn.h",
    "string.h", "tgmath.h", "threads.h", "time.h", "uchar.h", "wchar.h", "wctype.h",
}  # fmt: skip

_KEYWORDS = {"if", "for", "while", "switch", "return", "else", "do", "sizeof", "defined", "catch"}
_COMMENT_OR_STRING = re.compile(
    r'R"(?P<d>[^\s()\\]{0,16})\(.*?\)(?P=d)"'
    r"|//[^\n]*|/\*.*?\*/"
    r'|"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\[^\n]{1,8}|[^'\\\n])'",
    re.DOTALL,
)
_IF_ZERO = re.compile(r"^[ \t]*#[ \t]*if[ \t]+0\b.*?^[ \t]*#[ \t]*(?:endif|else)\b", re.S | re.M)
_INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*([<"])([^>"\n]+)[>"]', re.M)
_MAIN = re.compile(r"\bw?(?:main|WinMain)\s*\([^;{}]*\)\s*(?:->\s*\w+\s*)?\{")
_MODULE = re.compile(r"\bPYBIND11_MODULE\s*\(\s*(\w+)|\bPyInit_(\w+)\s*\(")
_FUNCTION = re.compile(r"^(?!#)[A-Za-z_][\w \t*&:<>,~]{0,200}?([\w~]+)[ \t]*\(", re.M)
_TYPE = re.compile(r"\b(?:class|struct)\s+(?:[A-Z_]+\s+)?(\w+)\s*(?:final\s*)?(?::[^:]|\{)")
_PLATFORM = re.compile(r"[_-](win|win32|windows|linux|mac|macos|darwin|osx|posix|unix)$", re.I)
_OPTIONAL_MAIN = re.compile(r"TEST|DEMO|EXAMPLE|STANDALONE|MAIN", re.I)


def _strip(text: str, keep_strings: bool) -> str:
    def replace(match):
        token = match.group(0)
        if token.startswith("/"):
            return " " + "\n" * token.count("\n")
        return token if keep_strings else '""'

    return _COMMENT_OR_STRING.sub(replace, text)


def _in_optional_block(code: str, position: int) -> bool:
    """True si la posición está dentro de un #ifdef tipo MODULE_TEST (main de autoprueba)."""
    stack: List[str] = []
    for m in re.finditer(r"^[ \t]*#[ \t]*(if\w*|else|elif|endif)\b([^\n]*)", code[:position], re.M):
        directive, condition = m.group(1), m.group(2)
        if directive in ("if", "ifdef"):
            stack.append("" if "!" in condition else condition)
        elif directive == "ifndef":
            stack.append("")
        elif directive == "endif" and stack:
            stack.pop()
        elif stack:
            stack[-1] = ""
    return any(_OPTIONAL_MAIN.search(c) for c in stack)


def _conditional_includes(text: str) -> Set[str]:
    """Nombres incluidos dentro de un #if (sin contar las guardas de cabecera)."""
    stack: List[bool] = []
    found: Set[str] = set()
    pattern = r"^[ \t]*#[ \t]*(include|if\w*|endif)\b[ \t]*([^\n]*)"
    for m in re.finditer(pattern, text, re.M):
        directive, rest = m.group(1), m.group(2).strip()
        if directive == "include":
            if any(stack):
                found.add(rest.strip('<>" \t').split(">")[0].split('"')[0])
        elif directive == "endif":
            if stack:
                stack.pop()
        else:
            symbol = re.search(r"\w+$", rest.rstrip(") "))
            guard = symbol and re.match(
                r"\s*#[ \t]*define[ \t]+" + symbol.group(0) + r"\b", text[m.end() :]
            )
            stack.append(not guard)
    return found


def _other_platform(stem: str) -> bool:
    match = _PLATFORM.search(stem)
    if not match:
        return False
    tag = match.group(1).lower()
    if tag.startswith("win"):
        return os.name != "nt"
    if tag in ("posix", "unix"):
        return os.name == "nt"
    if tag == "linux":
        return not sys.platform.startswith("linux")
    return sys.platform != "darwin"


class _Unit:
    """Lo que se sabe de un archivo C/C++ tras leerlo."""

    def __init__(self, file: ProjectFile):
        self.file = file
        self.rel = file.rel
        self.is_header = file.ext in HEADER_EXTS
        with_strings = _IF_ZERO.sub("", _strip(file.text, keep_strings=True))
        code = _strip(with_strings, keep_strings=False)
        self.code = code
        self.includes = [
            (m.group(2).strip(), m.group(1) == '"') for m in _INCLUDE.finditer(with_strings)
        ]
        self.conditional = _conditional_includes(with_strings)
        main = None if self.is_header else _MAIN.search(code)
        self.has_main = bool(main) and not _in_optional_block(code, main.start())
        module = None if self.is_header else _MODULE.search(code)
        self.module = (module.group(1) or module.group(2)) if module else ""
        self.defines: Set[str] = set()
        self.declares: Set[str] = set(_TYPE.findall(code)) if self.is_header else set()
        for m in _FUNCTION.finditer(code):
            name = m.group(1)
            line = m.group(0)
            if name in _KEYWORDS or line.startswith(("static ", "typedef ", "return ", "else ")):
                continue
            semicolon, brace = code.find(";", m.end()), code.find("{", m.end())
            is_definition = brace != -1 and (semicolon == -1 or brace < semicolon)
            owner = re.search(r"(\w+)::~?\w+\s*\($", line)
            if is_definition:
                self.defines.add(owner.group(1) if owner else name)
            elif not owner:
                self.declares.add(name)


class NativeProject:
    """Grafo de archivos C/C++ de un proyecto."""

    def __init__(self, files: Iterable[ProjectFile]):
        self.units: Dict[str, _Unit] = {
            f.rel: _Unit(f)
            for f in files
            if f.ext in HEADER_EXTS or (f.ext in SOURCE_EXTS and not _other_platform(f.stem))
        }
        self._by_name: Dict[str, List[str]] = {}
        for rel in self.units:
            self._by_name.setdefault(rel.rsplit("/", 1)[-1], []).append(rel)
        self._definers: Dict[str, List[str]] = {}
        for unit in self.units.values():
            if not unit.is_header and not unit.has_main:
                for symbol in unit.defines:
                    self._definers.setdefault(symbol, []).append(unit.rel)
        self._implementations: Dict[str, Set[str]] = {}
        self._drop_amalgamations()
        # Un .c incluido desde otro archivo no se compila por separado
        self.included_sources = {
            target
            for unit in self.units.values()
            for name, quoted in unit.includes
            for target in [self.resolve(unit.rel, name, quoted)[0]]
            if target and not self.units[target].is_header
        }

    def _drop_amalgamations(self):
        """
        Quita los archivos que solo reúnen programas que ya existen por separado (#include "main.c"):
        son otra forma de compilar lo mismo.
        """
        for rel, unit in list(self.units.items()):
            if unit.is_header:
                continue
            targets = [self.resolve(rel, name, quoted)[0] for name, quoted in unit.includes]
            if any(t and t != rel and self.units[t].has_main for t in targets):
                del self.units[rel]
                for names in (*self._by_name.values(), *self._definers.values()):
                    if rel in names:
                        names.remove(rel)

    @property
    def sources(self) -> List[str]:
        return [
            r for r, u in self.units.items() if not u.is_header and r not in self.included_sources
        ]

    def resolve(self, origin: str, name: str, quoted: bool) -> Tuple[Optional[str], Optional[str]]:
        """Devuelve (archivo del proyecto, carpeta -I necesaria) para un #include."""
        origin_dir = posixpath.dirname(origin) or "."
        if quoted:
            direct = posixpath.normpath(posixpath.join(origin_dir, name))
            if direct in self.units:
                return direct, None
        elif name in _STD_C_HEADERS:
            return None, None
        clean = re.sub(r"^(\.\.?/)+", "", name)
        candidates = [
            rel
            for rel in self._by_name.get(clean.rsplit("/", 1)[-1], [])
            if rel == clean or rel.endswith("/" + clean)
        ]
        if not candidates:
            return None, None
        best = min(candidates, key=lambda r: (distance(posixpath.dirname(r) or ".", origin_dir), r))
        return best, best[: -len(clean)].rstrip("/") or "."

    def implementations(self, header: str) -> Set[str]:
        """Fuentes que implementan lo que declara una cabecera."""
        if header not in self._implementations:
            unit = self.units[header]
            here = unit.file.dir

            def nearest(options):
                return min(options, key=lambda r: (distance(self.units[r].file.dir, here), r))

            found = set()
            same_stem = [
                r
                for r, u in self.units.items()
                if not u.is_header and not u.has_main and u.file.stem == unit.file.stem
            ]
            if same_stem:
                found.add(nearest(same_stem))
            for symbol in unit.declares:
                if symbol in self._definers:
                    found.add(nearest(self._definers[symbol]))
            self._implementations[header] = found - self.included_sources
        return self._implementations[header]

    def closure(self, roots: Iterable[str]) -> Set[str]:
        """Todos los archivos del proyecto que hacen falta para enlazar `roots`."""
        seen: Set[str] = set()
        pending = list(roots)
        while pending:
            rel = pending.pop()
            if rel in seen:
                continue
            seen.add(rel)
            unit = self.units[rel]
            for name, quoted in unit.includes:
                target, _ = self.resolve(rel, name, quoted)
                if target:
                    pending.append(target)
            if unit.is_header:
                pending.extend(self.implementations(rel))
        return seen

    def with_headers(self, sources: Iterable[str]) -> Set[str]:
        """Las fuentes dadas y las cabeceras que incluyen, sin seguir a otras fuentes."""
        seen: Set[str] = set()
        pending = list(sources)
        while pending:
            rel = pending.pop()
            if rel in seen:
                continue
            seen.add(rel)
            for name, quoted in self.units[rel].includes:
                target, _ = self.resolve(rel, name, quoted)
                if target:
                    pending.append(target)
        return seen

    def options(self, sources: Iterable[str]) -> Dict[str, List[str]]:
        """Rutas de cabeceras, opciones y librerías que necesitan estas fuentes."""
        files = sorted(self.with_headers(sources))
        include_dirs: List[str] = []
        external: List[str] = []
        optional: List[str] = []
        for rel in files:
            for name, quoted in self.units[rel].includes:
                target, directory = self.resolve(rel, name, quoted)
                if directory and directory not in include_dirs:
                    include_dirs.append(directory)
                if not target and name not in external:
                    (optional if name in self.units[rel].conditional else external).append(name)
        if optional:
            # Dentro de un #if: solo cuenta la librería si está instalada
            from .dependencies import missing_headers

            absent = set(missing_headers(optional))
            external += [h for h in dict.fromkeys(optional) if h not in absent | set(external)]
        cflags, ldflags = library_flags(external)
        if any("#pragma omp" in self.units[r].code for r in files):
            for flags in (cflags, ldflags):
                if "-fopenmp" not in flags:
                    flags.append("-fopenmp")
        code = "\n".join(self.units[r].file.text for r in files)
        standard = next((s for s, rx in _CXX_STANDARDS if re.search(rx, code)), "c++17")
        has_c = any(r.endswith(".c") for r in sources)
        has_cpp = any(os.path.splitext(r)[1] in CPP_EXTS for r in sources)
        return {
            "include_dirs": include_dirs,
            "cflags": (["-std=gnu11"] + cflags) if has_c else [],
            "cxxflags": ([f"-std={standard}"] + cflags) if has_cpp else [],
            "ldflags": ldflags,
        }

    def needs_python(self, sources: Iterable[str]) -> bool:
        return any(
            name == "Python.h" or name.startswith("pybind11/")
            for rel in self.with_headers(s for s in sources if s in self.units)
            for name, _ in self.units[rel].includes
        )

    def external_headers(self) -> List[str]:
        """Cabeceras ajenas al proyecto que hacen falta siempre (no las que van en un #if)."""
        found = {
            name
            for unit in self.units.values()
            for name, quoted in unit.includes
            if name not in unit.conditional and not self.resolve(unit.rel, name, quoted)[0]
        }
        return sorted(found)

    def missing_includes(self) -> List[Tuple[str, str]]:
        """#include "x" que no están en el proyecto ni son de una librería conocida."""
        return [
            (unit.rel, name)
            for unit in self.units.values()
            for name, quoted in unit.includes
            if quoted
            and name not in unit.conditional
            and not self.resolve(unit.rel, name, quoted)[0]
            and name not in _STD_C_HEADERS
            and name != "Python.h"
            and not name.startswith("pybind11/")
            and not any(re.search(rx, name) for rx, _, _ in _LIBRARIES)
        ]


@lru_cache(maxsize=None)
def _pkg_config(package: str, option: str) -> Optional[List[str]]:
    if not shutil.which("pkg-config"):
        return None
    result = subprocess.run(["pkg-config", option, package], capture_output=True, text=True)
    return result.stdout.split() if result.returncode == 0 else None


def library_flags(headers: Iterable[str]) -> Tuple[List[str], List[str]]:
    """(opciones de compilación, opciones de enlace) para las cabeceras externas usadas."""
    cflags: List[str] = []
    ldflags: List[str] = []
    for header in headers:
        for pattern, package, fallback in _LIBRARIES:
            if not re.match(pattern, header):
                continue
            compile_options = _pkg_config(package, "--cflags") if package else None
            link_options = _pkg_config(package, "--libs") if package else None
            if compile_options is None or link_options is None:
                compile_options = [f for f in fallback if f in ("-pthread", "-fopenmp")]
                link_options = list(fallback)
            cflags += [f for f in compile_options if f not in cflags]
            ldflags += [f for f in link_options if f not in ldflags]
    return cflags, ldflags


def _target_name(project: NativeProject, root: str, project_name: str, alone: bool) -> str:
    file = project.units[root].file
    if file.stem.lower() not in GENERIC_NAMES:
        return file.stem
    parents = [p for p in file.dir.split("/") if p not in (".", "src", "source", "app", "apps")]
    return project_name if alone or not parents else parents[-1]


def native_components(
    files: Iterable[ProjectFile], project_name: str, shared_names: Iterable[str] = ()
) -> Tuple[List[Component], NativeProject]:
    """
    Reparte las fuentes en ejecutables, módulos de Python y librerías.

    shared_names: librerías que otros lenguajes cargan en ejecución (ctypes, JNI...).
    """
    project = NativeProject(files)
    sources = project.sources
    if not sources:
        return [], project

    roots: Dict[str, Tuple[str, str]] = {}  # fuente raíz -> (tipo, nombre)
    for rel in sources:
        unit = project.units[rel]
        if unit.module:
            roots[rel] = ("python_module", unit.module)
    mains = [r for r in sources if project.units[r].has_main and r not in roots]
    for rel in mains:
        alone = len(mains) == 1
        roots[rel] = ("executable", _target_name(project, rel, project_name, alone))
    shared_names = sorted(set(shared_names))
    for name in shared_names:
        match = next(
            (
                r
                for r in sources
                if r not in roots and project.units[r].file.stem in (name, f"lib{name}")
            ),
            None,
        )
        if match:
            roots[match] = ("shared_library", name)

    used: Set[str] = set()

    def unique(name: str) -> str:
        candidate, n = name, 2
        while candidate in used:
            candidate, n = f"{name}_{n}", n + 1
        used.add(candidate)
        return candidate

    def build(name: str, kind: str, members: Iterable[str], deps: Iterable[str] = ()) -> Component:
        members = sorted(members)
        is_cpp = any(os.path.splitext(m)[1] in CPP_EXTS for m in members)
        return Component(
            name=unique(name),
            kind=kind,
            language="c++" if is_cpp else "c",
            sources=members,
            depends_on=list(deps),
            **project.options(members),  # type: ignore[arg-type]  # solo claves List[str]
        )

    if not roots:
        # Sin main ni módulos: el proyecto es una librería
        kind = "shared_library" if shared_names else "static_library"
        name = shared_names[0] if len(shared_names) == 1 else project_name
        return [build(re.sub(r"^lib(?=.)", "", name), kind, sources)], project

    others = [s for s in sources if s not in roots]
    # Si los programas solo prueban o enseñan el código, el proyecto es la librería
    is_library = bool(others) and all(
        kind == "executable" and _DEMO.search(project.units[root].file.stem)
        for root, (kind, _) in roots.items()
    )
    if len(roots) == 1 and not is_library:
        root, (kind, name) = next(iter(roots.items()))
        return [build(name, kind, sources)], project

    # Varias raíces: cada fuente es de la raíz que la usa; las compartidas van a una librería
    reach = {root: project.closure([root]) for root in roots}
    owned: Dict[str, List[str]] = {root: [root] for root in roots}
    common: List[str] = []
    for source in others:
        users = [root for root in roots if source in reach[root]]
        if not users:
            # Nadie la incluye: es de la única raíz que haya en su carpeta o por encima
            folder = project.units[source].file.dir
            users = [
                r
                for r in roots
                if project.units[r].file.dir != "."
                and (folder + "/").startswith(project.units[r].file.dir + "/")
            ]
        if len(users) == 1 and not is_library:
            owned[users[0]].append(source)
        else:
            common.append(source)

    components = []
    common_name = ""
    if common:
        library_name = re.sub(r"^lib(?=.)", "", project_name) if is_library else ""
        library = build(library_name or f"{project_name}_common", "static_library", common)
        common_name = library.name
        components.append(library)
    for root, (kind, name) in roots.items():
        # Enlazar solo lo común que hace falta; ante la duda (código huérfano), también
        needs = any(c in reach[root] for c in common) or any(
            not any(c in r for r in reach.values()) for c in common
        )
        components.append(
            build(name, kind, owned[root], [common_name] if needs and common_name else [])
        )
    return components, project


def args_for_file(file_path: str, objects_only: bool = False) -> List[str]:
    """
    Argumentos extra para compilar UN archivo que usa otros del proyecto: las demás
    fuentes que necesita, sus rutas -I y las librerías.
    """
    path = os.path.abspath(file_path)
    if os.path.splitext(path)[1].lower() not in SOURCE_EXTS or not os.path.isfile(path):
        return []
    root = os.path.dirname(path)
    if os.path.basename(root) in ("src", "source", "app"):
        root = os.path.dirname(root)
    rel = os.path.relpath(path, root).replace(os.sep, "/")

    # Sin includes propios no hace falta recorrer la carpeta
    own = _Unit(ProjectFile(path, rel))
    if any(quoted for _, quoted in own.includes):
        files = [f for f in scan(root).values() if f.ext in SOURCE_EXTS | HEADER_EXTS]
    else:
        files = [own.file]
    project = NativeProject(files)
    if rel not in project.units:
        return []
    sources = (
        [rel]
        if objects_only
        else sorted(set(project.closure([rel])) & set(project.sources) | {rel})
    )
    options = project.options(sources)

    def full(relative: str) -> str:
        return os.path.normpath(os.path.join(root, relative))

    args = [full(s) for s in sources if s != rel]
    args += [f"-I{full(d)}" for d in options["include_dirs"]]
    cpp_only = all(os.path.splitext(s)[1] in CPP_EXTS for s in sources)
    flags = options["cxxflags"] if cpp_only else options["cflags"][1:] or options["cxxflags"][1:]
    args += flags
    if not objects_only:
        args += options["ldflags"]
        if path.endswith(".c") and options["cxxflags"]:
            args.append("-lstdc++")
    return args
