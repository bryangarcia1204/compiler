# src/builder/scanner.py
"""Recorrido del proyecto: qué archivos cuentan, en qué lenguaje están y cuáles son pruebas."""

import fnmatch
import os
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Tuple

# Carpetas que nunca contienen código propio del proyecto. Ojo: lib/, include/, bin/ y share/
# NO están aquí, porque muchos proyectos guardan ahí su código.
IGNORED_DIRS = {
    "__pycache__",
    "node_modules",
    "bower_components",
    "site-packages",
    "target",
    "dist",
    "build",
    "out",
    "htmlcov",
    "CMakeFiles",
}
IGNORED_DIR_PATTERNS = ("cmake-build-*", "*.egg-info", "*.dSYM")

CODE_LANGUAGES = {
    ".c": "c",
    ".cpp": "c++",
    ".cc": "c++",
    ".cxx": "c++",
    ".h": "c",
    ".hpp": "c++",
    ".hh": "c++",
    ".hxx": "c++",
    ".inl": "c++",
    ".ipp": "c++",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".kt": "kotlin",
    ".cs": "csharp",
    ".swift": "swift",
    ".zig": "zig",
    ".py": "python",
    ".pyw": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
}

_TEST_DIRS = {"test", "tests", "testing", "spec", "specs", "__tests__", "testes"}
_TEST_DIRS |= {"unittest", "unittests", "fuzz", "fuzzing", "fuzzers"}
_SAMPLE_DIRS = {
    "example",
    "examples",
    "demo",
    "demos",
    "sample",
    "samples",
    "bench",
    "benchmark",
    "benchmarks",
}
_TEST_FILE = re.compile(r"^(test_.*|.*_test|.*\.(test|spec))\.\w+$|^conftest\.py$")


@dataclass
class ProjectFile:
    """Un archivo del proyecto. `rel` usa siempre '/' como separador."""

    path: str
    rel: str

    @property
    def name(self) -> str:
        return self.rel.rsplit("/", 1)[-1]

    @property
    def stem(self) -> str:
        return os.path.splitext(self.name)[0]

    @property
    def ext(self) -> str:
        return os.path.splitext(self.name)[1].lower()

    @property
    def dir(self) -> str:
        return self.rel.rsplit("/", 1)[0] if "/" in self.rel else "."

    @property
    def language(self) -> str:
        return CODE_LANGUAGES.get(self.ext, "")

    @cached_property
    def text(self) -> str:
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""


def _matches(rel: str, name: str, patterns: Iterable[str]) -> bool:
    for pattern in patterns:
        pattern = str(pattern).rstrip("/")
        if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(rel, pattern):
            return True
    return False


def walk_project(root: str, ignore: Iterable[str] = ()) -> Iterator[Tuple[str, List[str]]]:
    """Como os.walk, pero sin carpetas generadas, ocultas ni entornos virtuales, y ordenado."""
    ignore = list(ignore or ())
    for current, dirs, files in os.walk(root):
        rel = os.path.relpath(current, root).replace(os.sep, "/")
        prefix = "" if rel == "." else rel + "/"
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".")
            and d not in IGNORED_DIRS
            and not _matches(prefix + d, d, IGNORED_DIR_PATTERNS)
            and not _matches(prefix + d, d, ignore)
            and not os.path.exists(os.path.join(current, d, "pyvenv.cfg"))
        )
        yield rel, sorted(f for f in files if not _matches(prefix + f, f, ignore))


def scan(root: str, ignore: Iterable[str] = ()) -> Dict[str, ProjectFile]:
    """Devuelve {ruta relativa: ProjectFile}."""
    root = str(Path(root).resolve())
    result = {}
    for rel_dir, names in walk_project(root, ignore):
        for name in names:
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            result[rel] = ProjectFile(os.path.join(root, *rel.split("/")), rel)
    return result


def is_secondary(rel: str) -> bool:
    """True para pruebas y ejemplos: no forman parte de lo que se entrega."""
    parts = rel.lower().split("/")
    return any(p in _TEST_DIRS or p in _SAMPLE_DIRS for p in parts[:-1]) or bool(
        _TEST_FILE.match(parts[-1])
    )


def is_under(rel: str, directory: str) -> bool:
    return directory == "." or rel == directory or rel.startswith(directory + "/")


def distance(a_dir: str, b_dir: str) -> int:
    """Saltos entre dos carpetas, sin contar src/ e include/ (lib/include/x.h ~ lib/src/x.c)."""

    def parts(d):
        return [p for p in d.split("/") if p not in (".", "src", "source", "include", "inc")]

    a, b = parts(a_dir), parts(b_dir)
    common = 0
    for x, y in zip(a, b):
        if x != y:
            break
        common += 1
    return len(a) + len(b) - 2 * common
