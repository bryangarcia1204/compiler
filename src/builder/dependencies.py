# src/builder/dependencies.py
"""Dependencias externas reales: sin librería estándar ni módulos del propio proyecto."""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import warnings
from functools import lru_cache
from typing import Dict, Iterable, List, Set, Tuple

from .native import library_flags
from .scanner import ProjectFile, is_secondary

# Paquetes cuyo nombre en PyPI no coincide con el del import
PYPI_NAMES = {
    "attr": "attrs",
    "bs4": "beautifulsoup4",
    "Crypto": "pycryptodome",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "docx": "python-docx",
    "dotenv": "python-dotenv",
    "fitz": "PyMuPDF",
    "git": "GitPython",
    "github": "PyGithub",
    "google.protobuf": "protobuf",
    "jose": "python-jose",
    "jwt": "PyJWT",
    "llama_cpp": "llama-cpp-python",
    "magic": "python-magic",
    "MySQLdb": "mysqlclient",
    "OpenGL": "PyOpenGL",
    "OpenSSL": "pyOpenSSL",
    "PIL": "Pillow",
    "pptx": "python-pptx",
    "psycopg2": "psycopg2-binary",
    "serial": "pyserial",
    "skimage": "scikit-image",
    "sklearn": "scikit-learn",
    "socketio": "python-socketio",
    "telegram": "python-telegram-bot",
    "usb": "pyusb",
    "win32api": "pywin32",
    "win32con": "pywin32",
    "win32gui": "pywin32",
    "wx": "wxPython",
    "yaml": "PyYAML",
    "zmq": "pyzmq",
}

NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants",
    "crypto", "dgram", "diagnostics_channel", "dns", "domain", "events", "fs", "http", "http2",
    "https", "inspector", "module", "net", "os", "path", "perf_hooks", "process", "punycode",
    "querystring", "readline", "repl", "stream", "string_decoder", "timers", "tls", "trace_events",
    "tty", "url", "util", "v8", "vm", "wasi", "worker_threads", "zlib",
}  # fmt: skip

_JS_IMPORT = re.compile(
    r"""(?:\brequire\s*\(\s*|\bimport\s*\(\s*|\bfrom\s+|^\s*import\s+)['"]([^'"\n]+)['"]""", re.M
)
_JS_COMMENT = re.compile(r"/\*.*?\*/|(?<![:'\"])//[^\n]*", re.S)


class PythonImports:
    """Imports de un archivo: obligatorios y opcionales (dentro de try/except ImportError)."""

    def __init__(self, text: str):
        self.required: Set[str] = set()
        self.optional: Set[str] = set()
        self.has_relative = False
        try:
            with warnings.catch_warnings():
                # Los avisos son sobre el código analizado, no sobre este programa
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(text)
        except (SyntaxError, ValueError):
            for name in re.findall(r"^\s*(?:from|import)\s+([A-Za-z_][\w.]*)", text, re.M):
                self.required.add(name)
            return
        self._visit(tree, False)
        self.optional -= self.required

    def _visit(self, node: ast.AST, optional: bool):
        target = self.optional if optional else self.required
        if isinstance(node, ast.Import):
            target.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                self.has_relative = True
            elif node.module:
                target.add(node.module)
                target.update(f"{node.module}.{a.name}" for a in node.names if a.name != "*")
        if isinstance(node, ast.Try) and any(_catches_import_error(h) for h in node.handlers):
            for child in node.body:
                self._visit(child, True)
            for handler in node.handlers:
                self._visit(handler, True)
            for child in node.orelse + node.finalbody:
                self._visit(child, optional)
            return
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test):
            for child in node.body:
                self._visit(child, True)
            for child in node.orelse:
                self._visit(child, optional)
            return
        for sub in ast.iter_child_nodes(node):
            self._visit(sub, optional)


def _catches_import_error(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names = {n.id for n in ast.walk(handler.type) if isinstance(n, ast.Name)}
    return bool(names & {"ImportError", "ModuleNotFoundError", "Exception"})


@lru_cache(maxsize=None)
def python_environment(python: str) -> Dict:
    """Datos del intérprete del proyecto: paquetes instalados, cabeceras, herramientas."""
    code = (
        "import json,sys,sysconfig,importlib.util as u,os\n"
        "from importlib import metadata as m\n"
        "inc=sysconfig.get_paths()['include']\n"
        "pb=''\n"
        "try:\n import pybind11; pb=pybind11.get_include()\n"
        "except Exception: pass\n"
        "ver={}\n"
        "names=m.packages_distributions() if hasattr(m,'packages_distributions') else {}\n"
        "for k,v in names.items():\n"
        " try: ver[k]=[v[0],m.version(v[0])]\n"
        " except Exception: pass\n"
        "print(json.dumps({'include':inc,'has_headers':os.path.exists(os.path.join(inc,'Python.h')),"
        "'pybind11':pb,'suffix':sysconfig.get_config_var('EXT_SUFFIX') or '.so','packages':ver,"
        "'pyinstaller':bool(u.find_spec('PyInstaller')),'stdlib':list(getattr(sys,'stdlib_module_names',[]))}))"
    )
    empty = {
        "include": "",
        "has_headers": False,
        "pybind11": "",
        "suffix": ".pyd" if os.name == "nt" else ".so",
        "packages": {},
        "pyinstaller": False,
        "stdlib": [],
    }
    try:
        result = subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=30)
        return {**empty, **json.loads(result.stdout)} if result.returncode == 0 else empty
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return empty


def project_python(project_dir: str) -> str:
    """El Python del entorno virtual del proyecto, o el que haya disponible."""
    for venv in (".venv", "venv", "env"):
        for sub in (("bin", "python"), ("Scripts", "python.exe")):
            candidate = os.path.join(project_dir, venv, *sub)
            if os.path.isfile(candidate):
                return candidate
    if not getattr(sys, "frozen", False) and sys.executable:
        return sys.executable
    return shutil.which("python3") or shutil.which("python") or "python"


def local_python_modules(files: Iterable[ProjectFile]) -> Set[str]:
    """Nombres importables que define el propio proyecto."""
    names = set()
    for f in files:
        if f.language == "python":
            names.add(f.stem)
            names.update(part for part in f.dir.split("/") if part != ".")
    return names


def python_dependencies(
    files: Iterable[ProjectFile], python: str, local: Iterable[str] = ()
) -> Tuple[Dict[str, str], Dict[str, str]]:
    """({paquete: versión instalada o ''}, {opcionales}) que importan estos archivos."""
    files = [f for f in files if f.language == "python"]
    environment = python_environment(python)
    skip = set(environment["stdlib"]) | set(getattr(sys, "stdlib_module_names", ())) | set(local)
    skip |= local_python_modules(files) | {"__future__", "setuptools", "distutils", "pkg_resources"}

    def resolve(names: Iterable[str]) -> Dict[str, str]:
        found = {}
        for name in sorted(names):
            top = name.split(".")[0]
            if top in skip:
                continue
            installed = environment["packages"].get(top)
            if name in PYPI_NAMES or top in PYPI_NAMES:
                package = PYPI_NAMES.get(name) or PYPI_NAMES[top]
                found[package] = installed[1] if installed else ""
            elif installed:
                found[installed[0]] = installed[1]
            else:
                found[top] = ""
        return found

    required: Set[str] = set()
    optional: Set[str] = set()
    for f in files:
        if is_secondary(f.rel) or f.name == "setup.py":
            continue
        imports = PythonImports(f.text)
        required |= imports.required
        optional |= imports.optional
    needed = resolve(required)
    return needed, {k: v for k, v in resolve(optional).items() if k not in needed}


def js_dependencies(files: Iterable[ProjectFile]) -> Tuple[Set[str], Set[str]]:
    """(paquetes que usa el código, paquetes que solo usan las pruebas)."""
    used: Set[str] = set()
    dev: Set[str] = set()
    for f in files:
        if f.language not in ("javascript", "typescript"):
            continue
        for name in _JS_IMPORT.findall(_JS_COMMENT.sub("", f.text)):
            if name.startswith((".", "/", "node:", "@/", "~", "#")) or "://" in name:
                continue
            parts = name.split("/")
            package = "/".join(parts[:2]) if name.startswith("@") else parts[0]
            valid = re.fullmatch(r"(@[a-z0-9~-][\w.~-]*/)?[a-z0-9~-][\w.~-]*", package)
            if valid and package not in NODE_BUILTINS:
                (dev if is_secondary(f.rel) else used).add(package)
    return used, dev - used


def rust_dependencies(files: Iterable[ProjectFile]) -> Set[str]:
    files = [f for f in files if f.language == "rust"]
    local = {f.stem for f in files} | {f.dir.rsplit("/", 1)[-1] for f in files}
    for f in files:
        local.update(re.findall(r"\b(?:mod|enum|struct|trait)\s+(\w+)", f.text))
    skip = local | {"std", "core", "alloc", "crate", "self", "super", "proc_macro", "test"}
    skip |= set("bool char str u8 u16 u32 u64 u128 usize i8 i16 i32 i64 i128 isize f32 f64".split())
    found: Set[str] = set()
    for f in files:
        code = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', " ", f.text, flags=re.S)
        uses = re.findall(r"\buse\s+(?:::)?([^;]+);", code)
        found.update(m.group(1) for u in uses for m in [re.match(r"\s*(\w+)", u)] if m)
        found.update(re.findall(r"^\s*extern\s+crate\s+(\w+)", code, re.M))
        # Rutas completas sin `use` (serde_json::to_string), salvo nombres ya importados
        imported = {word for u in uses for word in re.findall(r"\w+", u.partition("::")[2])}
        without_use = re.sub(r"\buse\s+[^;]+;", " ", code)
        paths = set(re.findall(r"(?<![\w:.])([a-z_]\w*)::(?!<)", without_use))
        found.update(paths - imported)
    return {name for name in found - skip if name.islower() and name != "_"}


def go_imports(files: Iterable[ProjectFile]) -> Set[str]:
    found = set()
    for f in files:
        if f.language != "go":
            continue
        blocks = re.findall(r"^import\s*\(([^)]*)\)", f.text, re.M | re.S)
        blocks += re.findall(r'^import\s+(?:\w+\s+)?("[^"]+")', f.text, re.M)
        found.update(re.findall(r'"([^"]+)"', "\n".join(blocks)))
    return found


def go_module(files: Iterable[ProjectFile], root: str) -> str:
    """Nombre del módulo según cómo importa el código sus propias carpetas, o ''."""
    files = [f for f in files if f.language == "go"]
    prefix = "" if root == "." else root + "/"
    folders = {f.dir[len(prefix) :] for f in files if f.dir != root and f.dir.startswith(prefix)}
    candidates = [
        name[: -len(folder) - 1]
        for name in go_imports(files)
        for folder in folders
        if name.endswith("/" + folder)
    ]
    return min(candidates, key=lambda c: (-candidates.count(c), -len(c)), default="")


def go_dependencies(files: Iterable[ProjectFile], root: str = ".") -> Set[str]:
    """Imports externos de Go: los de la librería estándar no llevan punto en el dominio."""
    files = list(files)
    module = go_module(files, root)
    return {
        name
        for name in go_imports(files)
        if "." in name.split("/")[0]
        and not (module and (name == module or name.startswith(module + "/")))
    }


def java_dependencies(files: Iterable[ProjectFile]) -> Set[str]:
    files = [f for f in files if f.language == "java"]
    packages = {m for f in files for m in re.findall(r"^\s*package\s+([\w.]+)\s*;", f.text, re.M)}
    found = set()
    for f in files:
        for name in re.findall(r"^\s*import\s+(?:static\s+)?([\w.]+)", f.text, re.M):
            standard = name.startswith(
                ("java.", "javax.swing", "javax.crypto", "javax.net", "jdk.")
            )
            if not standard and not any(name.startswith(p + ".") for p in packages):
                found.add(".".join(name.split(".")[:3]))
    return found


# ── Cabeceras del sistema que faltan ──


def missing_headers(headers: Iterable[str], include_dirs: Iterable[str] = ()) -> List[str]:
    """Cabeceras externas que el compilador no encuentra en este equipo."""
    headers = sorted({h for h in headers if re.fullmatch(r"[\w./+-]+", h)})
    compiler = shutil.which("g++") or shutil.which("clang++") or shutil.which("c++")
    if not headers or not compiler:
        return []
    code = "".join(
        f"#if !__has_include(<{h}>)\nCP_MISSING {i}\n#endif\n" for i, h in enumerate(headers)
    )
    cflags, _ = library_flags(headers)
    command = [compiler, "-E", "-P", "-x", "c++", "-std=c++23", *cflags]
    command += [f"-I{d}" for d in include_dirs if d]
    try:
        result = subprocess.run(
            [*command, "-"], input=code, capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [headers[int(i)] for i in re.findall(r"CP_MISSING (\d+)", result.stdout)]
