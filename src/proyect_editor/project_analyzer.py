# src/project_analyzer.py
"""
Analizador semántico avanzado de proyectos.
Escanea recursivamente todos los archivos, lee su contenido (texto) y deduce
el tipo de proyecto, dependencias, estructura y posibles acciones a realizar.
"""

import ast
import fnmatch
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import tomllib  # Python 3.11+
except ImportError:
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ImportError:
        tomllib = None

from ..builder.scanner import CODE_LANGUAGES, is_secondary, walk_project
from ..utils import logger
from ..utils.ai_client import AIClient

log = logger.Logger()

# ──────────────────────────────────────────────────────────────
# 1. CONSTANTES Y MAPAS
# ──────────────────────────────────────────────────────────────

# Mapas de extensiones a lenguajes (prioridad)
EXTENSION_MAP = {
    # Lenguajes compilados
    ".c": "c",
    ".cpp": "c++",
    ".cc": "c++",
    ".cxx": "c++",
    ".h": "c",
    ".hpp": "c++",
    ".hxx": "c++",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".cs": "csharp",
    ".fs": "fsharp",
    ".vb": "vbnet",
    ".swift": "swift",
    ".kt": "kotlin",
    ".scala": "scala",
    ".dart": "dart",
    ".zig": "zig",
    ".nim": "nim",
    ".odin": "odin",
    ".v": "vlang",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".hs": "haskell",
    ".lhs": "haskell",
    ".clj": "clojure",
    ".cljs": "clojure",
    ".rkt": "racket",
    ".ml": "ocaml",
    ".mli": "ocaml",
    ".cppo": "ocaml",
    ".pm": "perl",
    ".pl": "perl",
    # Lenguajes interpretados
    ".py": "python",
    ".pyw": "python",
    ".rb": "ruby",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".php": "php",
    ".lua": "lua",
    ".r": "r",
    ".m": "matlab",
    ".mm": "objective-c",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "zsh",
    ".fish": "fish",
    ".ps1": "powershell",
    ".bat": "batch",
    ".cmd": "batch",
    ".sql": "sql",
    # Web
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".sass": "sass",
    ".less": "less",
    ".vue": "vue",
    ".svelte": "svelte",
    ".xml": "xml",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".ini": "ini",
    ".cfg": "ini",
    ".conf": "conf",
    ".dockerfile": "dockerfile",
    ".makefile": "makefile",
    ".mk": "makefile",
    ".cmake": "cmake",
}

# Lenguajes y sus archivos de configuración típicos
CONFIG_FILES = {
    "python": [
        "requirements.txt",
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "tox.ini",
        ".pylintrc",
        ".flake8",
    ],
    "rust": ["Cargo.toml", "rust-toolchain.toml", ".cargo/config.toml"],
    "go": ["go.mod", "go.sum", ".golangci.yml"],
    "java": [
        "pom.xml",
        "build.gradle",
        "settings.gradle",
        "gradle.properties",
        "gradlew",
        "gradlew.bat",
    ],
    "c": ["Makefile", "CMakeLists.txt", "configure"],
    "c++": ["Makefile", "CMakeLists.txt", "configure"],
    "javascript": [
        "package.json",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        ".npmrc",
        ".eslintrc.js",
        ".prettierrc",
    ],
    "typescript": ["package.json", "tsconfig.json", ".eslintrc.js"],
    "php": ["composer.json", "composer.lock", ".php-cs-fixer.php"],
    "ruby": ["Gemfile", "Gemfile.lock", ".ruby-version", "Rakefile"],
    "csharp": [
        "*.csproj",
        "*.sln",
        "*.fsproj",
        "*.vbproj",
        "Directory.Build.props",
        "appsettings.json",
    ],
    "dart": ["pubspec.yaml", "pubspec.lock"],
    "elixir": ["mix.exs", "mix.lock"],
    "haskell": ["*.cabal", "stack.yaml"],
    "kotlin": ["build.gradle.kts", "settings.gradle.kts", "gradle.properties"],
    "swift": ["Package.swift", "*.xcodeproj"],
}

# Librerías que delatan el tipo de proyecto: (nombres, peso)
TYPE_LIBRARIES = {
    "web": (
        {"flask", "django", "fastapi", "aiohttp", "tornado", "express", "koa", "react", "vue"}
        | {"@angular/core", "next", "svelte", "actix-web", "axum", "actix_web"},
        4,
    ),
    "gui": (
        {"tkinter", "pyqt5", "pyqt6", "pyside2", "pyside6", "wx", "wxpython", "kivy", "electron"}
        | {"customtkinter", "pygame"},
        4,
    ),
    "data_science": (
        {
            "numpy",
            "pandas",
            "scipy",
            "matplotlib",
            "tensorflow",
            "torch",
            "scikit-learn",
            "sklearn",
        },
        2,
    ),
    "cli": ({"argparse", "click", "typer", "commander", "yargs", "clap"}, 1),
}

CODE_LANGUAGE_NAMES = set(CODE_LANGUAGES.values())

# Mapeo de arquitecturas de build
BUILD_ARCHITECTURES = {
    "python_setuptools": {
        "config_files": ["setup.py"],
        "build_cmd": "python setup.py build_ext --inplace",
        "outputs": ["pyd", "so"],
    },
    "python_setuptools_cython": {
        "config_files": ["setup.py"],
        "build_cmd": "python setup.py build_ext --inplace",
        "outputs": ["pyd", "so"],
        "requires": ["cython"],
    },
    "python_scikit_build": {
        "config_files": ["pyproject.toml"],
        "build_cmd": "python -m build --wheel",
        "outputs": ["whl"],
        "requires": ["scikit-build"],
    },
    "python_maturin": {
        "config_files": ["pyproject.toml", "Cargo.toml"],
        "build_cmd": "maturin build",
        "outputs": ["whl", "pyd", "so"],
        "requires": ["maturin"],
    },
    "c_cmake": {
        "config_files": ["CMakeLists.txt"],
        "build_cmd": "cmake -B build && cmake --build build",
        "outputs": ["exe", "so", "dll", "a", "lib"],
    },
    "c_makefile": {
        "config_files": ["Makefile"],
        "build_cmd": "make",
        "outputs": ["exe", "so", "dll", "a", "lib"],
    },
    "cpp_cmake": {
        "config_files": ["CMakeLists.txt"],
        "build_cmd": "cmake -B build && cmake --build build",
        "outputs": ["exe", "so", "dll", "a", "lib"],
    },
    "cpp_makefile": {
        "config_files": ["Makefile"],
        "build_cmd": "make",
        "outputs": ["exe", "so", "dll", "a", "lib"],
    },
    "rust_cargo": {
        "config_files": ["Cargo.toml"],
        "build_cmd": "cargo build",
        "outputs": ["exe", "rlib", "so"],
    },
    "rust_cargo_release": {
        "config_files": ["Cargo.toml"],
        "build_cmd": "cargo build --release",
        "outputs": ["exe", "rlib", "so"],
    },
    "go_build": {"config_files": ["go.mod"], "build_cmd": "go build", "outputs": ["exe", "go-bin"]},
    "java_maven": {
        "config_files": ["pom.xml"],
        "build_cmd": "mvn clean compile package",
        "outputs": ["jar"],
    },
    "java_gradle": {
        "config_files": ["build.gradle"],
        "build_cmd": "gradle build",
        "outputs": ["jar"],
    },
    "dotnet_build": {
        "config_files": ["*.csproj", "*.sln"],
        "build_cmd": "dotnet build",
        "outputs": ["exe", "dll"],
    },
    "dotnet_publish": {
        "config_files": ["*.csproj", "*.sln"],
        "build_cmd": "dotnet publish -c Release",
        "outputs": ["exe"],
    },
    "node_npm": {
        "config_files": ["package.json"],
        "build_cmd": "npm install && npm run build",
        "outputs": ["nodebin"],
    },
    "php_composer": {
        "config_files": ["composer.json"],
        "build_cmd": "composer install",
        "outputs": ["phar"],
    },
    "ruby_gem": {"config_files": ["Gemfile"], "build_cmd": "bundle install", "outputs": ["gem"]},
    "elixir_mix": {"config_files": ["mix.exs"], "build_cmd": "mix compile", "outputs": ["exe"]},
}


# ──────────────────────────────────────────────────────────────
# 2. CLASE PRINCIPAL
# ──────────────────────────────────────────────────────────────


class ProjectAnalyzer:
    """
    Analizador semántico avanzado de proyectos.
    """

    def __init__(
        self,
        project_dir: str,
        use_ai: bool = False,
        provider: str = "plataformia",
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        max_file_size: int = 1024 * 1024,  # 1MB
    ):

        self.project_dir = Path(project_dir).resolve()
        self.use_ai = use_ai
        self.max_file_size = max_file_size
        self.ai_client = None
        self.provider = provider
        if use_ai:
            self.ai_client = AIClient(provider=provider, api_key=api_key, model=model)

        # Estructura de análisis
        self.file_entries: List[Dict[str, Any]] = []
        self.summary: Dict[str, Any] = {
            "project_dir": str(self.project_dir),
            "languages": Counter(),
            "files": [],
            "config_files": [],
            "source_files": [],
            "binary_files": [],
            "total_files": 0,
            "total_size": 0,
            "directories": [],
            "dependencies": set(),
            "imports": defaultdict(set),
            "exports": defaultdict(set),
            "main_files": [],
            "project_type": "unknown",
            "intent_confidence": 0.0,
            "suggested_actions": [],
            "suggested_config_files": [],
            "suggested_build_architecture": None,
            "evidence": [],
            "ai_suggestions": None,
            "score_breakdown": {},
            "main_language": "unknown",
        }

        self.plan = None

        self.ignore_files = {".DS_Store", "Thumbs.db"}

    # ──────────────────────────────────────────────────────────
    # 3. ESCANEO DE ARCHIVOS
    # ──────────────────────────────────────────────────────────

    def analyze(self, archivo=None) -> Dict[str, Any]:
        """
        Realiza el análisis completo del proyecto.
        """
        log.info(f"[ProjectAnalyzer] Analizando proyecto en: {self.project_dir}")
        from ..config.compilador_config import CompiladorConfig

        self.compilador = CompiladorConfig(str(self.project_dir), auto_create=True)

        # 1. Escanear archivos
        self._scan_files(archivo)

        # 2. Analizar contenido de archivos fuente
        self._analyze_sources()

        # 3. Componentes, orden de compilación y dependencias reales
        self._detect_build_needs()
        self._detect_dependencies()

        # 4. Archivos principales, tipo de proyecto y sugerencias
        self._detect_main_files()
        self._classify_project_type()
        self._detect_build_architecture()
        self._generate_suggestions()

        # 8. Usar IA si está disponible
        if self.use_ai and self.ai_client and self.ai_client.is_available():
            self._get_ai_suggestions()

        # ── 11. ACTUALIZAR .compilador con el análisis ──
        self._update_compilador()

        resumen = self.summary
        for dicc in resumen["files"]:
            if dicc.get("content"):
                dicc.pop("content")

        log.info(
            f"[ProjectAnalyzer] Análisis completado. Tipo: {self.summary['project_type']}, "
            f"Lenguaje: {self.summary['main_language']}"
        )

        return self.summary

    # project_analyzer.py - Añadir al final de analyze()

    def _update_compilador(self):
        """Guarda el análisis en .compilador sin pisar lo que el usuario haya cambiado."""
        if not hasattr(self, "compilador") or self.plan is None:
            return
        generated = self.compilador.get("generated", {})
        current = self.compilador.get("project.type", "")
        # "application" es el valor de fábrica: no cuenta como elección del usuario
        if current in ("", "application", "unknown", generated.get("project.type")):
            self.compilador.set("project.type", self.summary["project_type"])
            self.compilador.set(
                "generated", {**generated, "project.type": self.summary["project_type"]}
            )
        self.compilador.save()

    # ──────────────────────────────────────────────────────────────
    # 3. ESCANEO DE ARCHIVOS (VERSIÓN CORREGIDA)
    # ──────────────────────────────────────────────────────────────

    def _scan_files(self, archivo=None):
        """Registra los archivos del proyecto, o solo `archivo` si se indica."""
        if archivo:
            path = Path(archivo)
            if not path.is_absolute():
                path = self.project_dir / path
            self._add_file(str(path.resolve()))
            return
        ignore = self.compilador.get_ignore_patterns() if hasattr(self, "compilador") else []
        for rel_dir, names in walk_project(str(self.project_dir), ignore):
            self.summary["directories"].append("" if rel_dir == "." else rel_dir)
            for name in names:
                if name not in self.ignore_files:
                    self._add_file(os.path.join(self.project_dir, rel_dir, name))

    def _add_file(self, file_path: str):
        """Clasifica un archivo (binario, código, configuración) y guarda su contenido."""
        file_path = os.path.normpath(file_path)
        name = os.path.basename(file_path)
        ext = os.path.splitext(name)[1].lower()
        try:
            size = os.path.getsize(file_path)
        except OSError:
            return
        entry = {
            "path": file_path,
            "rel_path": os.path.relpath(file_path, self.project_dir),
            "name": name,
            "ext": ext,
            "size": size,
            "is_binary": False,
            "is_source": False,
            "is_config": False,
            "language": None,
            "content": "",
            "hash": None,
            "shebang": None,
        }
        try:
            with open(file_path, "rb") as f:
                raw = f.read(self.max_file_size)
        except OSError:
            raw = b""
        if b"\0" in raw[:8192]:
            entry["is_binary"] = True
            self.summary["binary_files"].append(entry)
        else:
            if size < self.max_file_size:
                content = raw.decode("utf-8", errors="replace")
                entry["content"] = content
                entry["hash"] = hashlib.md5(raw).hexdigest()
                if content.startswith("#!"):
                    entry["shebang"] = content.splitlines()[0]
            if ext in EXTENSION_MAP:
                entry["is_source"] = True
                entry["language"] = EXTENSION_MAP[ext]
                self.summary["source_files"].append(entry)
                self.summary["languages"][entry["language"]] += 1
            patterns = {pattern for configs in CONFIG_FILES.values() for pattern in configs}
            if any(fnmatch.fnmatch(name, pattern) for pattern in patterns):
                entry["is_config"] = True
                self.summary["config_files"].append(entry)
        self.summary["files"].append(entry)
        self.summary["total_files"] += 1
        self.summary["total_size"] += size

    # ──────────────────────────────────────────────────────────
    # 4. ANÁLISIS DE CONTENIDO
    # ──────────────────────────────────────────────────────────

    def _analyze_sources(self):
        """Analiza el contenido de los archivos fuente."""
        for entry in self.summary["source_files"]:
            if entry["content"]:
                self._analyze_file_content(entry)

    def _analyze_file_content(self, entry: Dict):
        """Analiza el contenido de un archivo individual."""
        content = entry["content"]
        lang = entry["language"]

        # Analizar según lenguaje
        analyzers = {
            "python": self._analyze_python_content,
            "javascript": self._analyze_js_content,
            "typescript": self._analyze_js_content,
            "rust": self._analyze_rust_content,
            "go": self._analyze_go_content,
            "java": self._analyze_java_content,
            "c": self._analyze_cpp_content,
            "c++": self._analyze_cpp_content,
            "php": self._analyze_php_content,
            "ruby": self._analyze_ruby_content,
            "elixir": self._analyze_elixir_content,
            "csharp": self._analyze_csharp_content,
            "swift": self._analyze_swift_content,
            "kotlin": self._analyze_kotlin_content,
            "bash": self._analyze_bash_content,
            "lua": self._analyze_lua_content,
        }

        if lang in analyzers:
            analyzers[lang](entry)

        # Detectar si es archivo principal
        if self._has_main_entry(content, lang) or os.path.splitext(entry["name"])[0] == "main":
            if entry["path"] not in self.summary["main_files"]:
                self.summary["main_files"].append(entry["path"])

    def _has_main_entry(self, content: str, lang: str) -> bool:
        """Detecta si un contenido tiene una función/entry point main."""
        patterns = {
            "python": r'(?:if\s+__name__\s*==\s*["\']__main__["\']|def\s+main\s*\()',
            "rust": r"fn\s+main\s*\(",
            "go": r"func\s+main\s*\(",
            "java": r"public\s+static\s+void\s+main\s*\(",
            "c": r"int\s+main\s*\(",
            "c++": r"int\s+main\s*\(",
            "javascript": r"(?:require\.main\s*===|module\.parent\s*===)",
            "php": r"#!/usr/bin/env\s+php",
            "ruby": r"#!/usr/bin/env\s+ruby",
            "elixir": r"def\s+main\s*\(",
            "csharp": r"static\s+void\s+Main\s*\(",
            "swift": r"@main\s+struct|UIApplicationMain",
            "kotlin": r"fun\s+main\s*\(",
        }
        if lang in patterns:
            return bool(re.search(patterns[lang], content))
        return False

    def _analyze_python_content(self, entry: Dict):
        """Analiza contenido de Python."""
        content = entry["content"]
        try:
            tree = ast.parse(content)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.summary["imports"]["python"].add(alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        self.summary["imports"]["python"].add(node.module.split(".")[0])
                # Detectar uso de pybind11
                if isinstance(node, ast.Name) and node.id == "pybind11":
                    self.summary["imports"]["python"].add("pybind11")
        except Exception:
            # Fallback: regex
            imports = re.findall(r"^(?:from|import)\s+([\w.]+)", content, re.MULTILINE)
            for imp in imports:
                self.summary["imports"]["python"].add(imp.split(".")[0])

    def _analyze_js_content(self, entry: Dict):
        """Analiza contenido de JavaScript/TypeScript."""
        content = entry["content"]
        # Require
        for match in re.findall(r"require\s*\(\s*['\"]([^'\"]+)['\"]\s*\)", content):
            if not match.startswith("."):
                self.summary["imports"]["javascript"].add(match.split("/")[0])
        # Import
        for match in re.findall(r"import\s+.*\s+from\s+['\"]([^'\"]+)['\"]", content):
            if not match.startswith("."):
                self.summary["imports"]["javascript"].add(match.split("/")[0])
        # ES6 import statements
        for match in re.findall(r"import\s+['\"]([^'\"]+)['\"]", content):
            if not match.startswith("."):
                self.summary["imports"]["javascript"].add(match.split("/")[0])

        if "export" in content or "import" in content:
            self.summary["evidence"].append(f"Archivo {entry['rel_path']} usa ES6 modules")

    def _analyze_rust_content(self, entry: Dict):
        """Analiza contenido de Rust."""
        content = entry["content"]
        # Use statements
        for match in re.findall(r"use\s+([\w:]+);", content):
            dep = match.split("::")[0]
            if dep not in ["std", "core", "alloc", "proc_macro"]:
                self.summary["imports"]["rust"].add(dep)
        # Extern crate
        for match in re.findall(r"extern\s+crate\s+([\w_]+);", content):
            self.summary["imports"]["rust"].add(match)

    def _analyze_go_content(self, entry: Dict):
        """Analiza contenido de Go."""
        content = entry["content"]
        # Single imports
        for match in re.findall(r'import\s+["\']([^"\']+)["\']', content):
            if not match.startswith("."):
                self.summary["imports"]["go"].add(match)
        # Import block
        for block in re.findall(r"import\s+\(([^)]*)\)", content, re.DOTALL):
            for line in re.findall(r'"([^"]+)"', block):
                if not line.startswith("."):
                    self.summary["imports"]["go"].add(line)

    def _analyze_java_content(self, entry: Dict):
        """Analiza contenido de Java."""
        content = entry["content"]
        for match in re.findall(r"import\s+([\w.]+);", content):
            self.summary["imports"]["java"].add(match)

    def _analyze_cpp_content(self, entry: Dict):
        """Analiza contenido de C/C++."""
        content = entry["content"]
        if not content:
            return

        # Detectar includes
        import re

        include_matches = re.findall(r'#include\s+[<"]([^>"]+)[>"]', content)
        for inc in include_matches:
            self.summary["imports"]["c++"].add(inc)

        # Detectar pybind11 (importante para extensiones Python)
        if "pybind11" in content:
            self.summary["imports"]["c++"].add("pybind11")
            self.summary["evidence"].append(f"Archivo {entry['rel_path']} usa pybind11")

    def _analyze_php_content(self, entry: Dict):
        """Analiza contenido de PHP."""
        content = entry["content"]
        for match in re.findall(r"use\s+([\w\\\\]+);", content):
            self.summary["imports"]["php"].add(match.split("\\")[0])
        for match in re.findall(r'(?:require|include)\s+[\'"]([^\'"]+)[\'"]', content):
            if not match.startswith("."):
                self.summary["imports"]["php"].add(match)

    def _analyze_ruby_content(self, entry: Dict):
        """Analiza contenido de Ruby."""
        content = entry["content"]
        for match in re.findall(r'require\s+[\'"]([^\'"]+)[\'"]', content):
            self.summary["imports"]["ruby"].add(match)
        for match in re.findall(r'gem\s+[\'"]([^\'"]+)[\'"]', content):
            self.summary["imports"]["ruby"].add(match)

    def _analyze_elixir_content(self, entry: Dict):
        """Analiza contenido de Elixir."""
        content = entry["content"]
        for match in re.findall(r"use\s+([\w.]+)", content):
            self.summary["imports"]["elixir"].add(match)
        for match in re.findall(r"import\s+([\w.]+)", content):
            self.summary["imports"]["elixir"].add(match)

    def _analyze_csharp_content(self, entry: Dict):
        """Analiza contenido de C#."""
        content = entry["content"]
        for match in re.findall(r"using\s+([\w.]+);", content):
            self.summary["imports"]["csharp"].add(match)

    def _analyze_swift_content(self, entry: Dict):
        """Analiza contenido de Swift."""
        content = entry["content"]
        for match in re.findall(r"import\s+([\w.]+)", content):
            self.summary["imports"]["swift"].add(match)

    def _analyze_kotlin_content(self, entry: Dict):
        """Analiza contenido de Kotlin."""
        content = entry["content"]
        for match in re.findall(r"import\s+([\w.]+)", content):
            self.summary["imports"]["kotlin"].add(match)

    def _analyze_bash_content(self, entry: Dict):
        """Analiza contenido de Bash."""
        content = entry["content"]
        for match in re.findall(r"(?:source|\.)\s+([^\s]+)", content):
            self.summary["imports"]["bash"].add(match)

    def _analyze_lua_content(self, entry: Dict):
        """Analiza contenido de Lua."""
        content = entry["content"]
        for match in re.findall(r'require\s*\(\s*["\']([^"\']+)["\']\s*\)', content):
            self.summary["imports"]["lua"].add(match)

    # ──────────────────────────────────────────────────────────
    # 5. DETECCIÓN DE DEPENDENCIAS
    # ──────────────────────────────────────────────────────────

    def _detect_dependencies(self):
        """Librerías externas: las que usa el código y las que declaran los manifiestos."""
        if getattr(self, "plan", None):
            for names in self.plan.dependencies.values():
                self.summary["dependencies"].update(names)
        if any("pybind11" in names for names in self.summary["imports"].values()):
            self.summary["dependencies"].add("pybind11")

        # Leer dependencias desde archivos de configuración
        for entry in self.summary["config_files"]:
            content = entry.get("content", "")
            if not content:
                continue

            if entry["name"] == "requirements.txt":
                for line in content.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        dep = re.split(r"[=<>\[;]", line)[0].strip()
                        if dep:
                            self.summary["dependencies"].add(dep)

            elif entry["name"] == "pyproject.toml" and tomllib:
                try:
                    data = tomllib.loads(content)
                    deps = data.get("project", {}).get("dependencies", [])
                    for dep in deps:
                        if isinstance(dep, str):
                            clean = re.split(r"[=<>\[;]", dep)[0].strip()
                            if clean:
                                self.summary["dependencies"].add(clean)
                except Exception:
                    pass

            elif entry["name"] == "package.json":
                try:
                    data = json.loads(content)
                    for dep in data.get("dependencies", {}).keys():
                        self.summary["dependencies"].add(dep)
                    for dep in data.get("devDependencies", {}).keys():
                        self.summary["dependencies"].add(dep)
                except Exception:
                    pass

            elif entry["name"] == "Cargo.toml" and tomllib:
                try:
                    data = tomllib.loads(content)
                    for dep in data.get("dependencies", {}).keys():
                        self.summary["dependencies"].add(dep)
                except Exception:
                    pass

            elif entry["name"] == "go.mod":
                for line in content.splitlines():
                    if line.strip().startswith("require"):
                        dep = re.findall(r"([\w./-]+)\s+", line)
                        if dep:
                            self.summary["dependencies"].add(dep[0])

            elif entry["name"] == "composer.json":
                try:
                    data = json.loads(content)
                    for dep in data.get("require", {}).keys():
                        self.summary["dependencies"].add(dep)
                    for dep in data.get("require-dev", {}).keys():
                        self.summary["dependencies"].add(dep)
                except Exception:
                    pass

            elif entry["name"] == "Gemfile":
                for line in content.splitlines():
                    match = re.match(r'gem\s+[\'"]([^\'"]+)[\'"]', line)
                    if match:
                        self.summary["dependencies"].add(match.group(1))

            elif entry["name"] == "mix.exs":
                for match in re.findall(r"{:([\w_]+),", content):
                    self.summary["dependencies"].add(match)

            elif entry["name"] in ["pom.xml", "build.gradle"]:
                # Extraer groupId:artifactId
                for match in re.findall(r"<artifactId>([^<]+)</artifactId>", content):
                    self.summary["dependencies"].add(match)

    # ──────────────────────────────────────────────────────────
    # 6. DETECCIÓN DE ARCHIVOS PRINCIPALES
    # ──────────────────────────────────────────────────────────

    def _detect_main_files(self):
        """Consolida los archivos principales, empezando por los que arrancan algo que se construye."""
        paths = list(dict.fromkeys(self.summary["main_files"]))
        if not paths and self.summary["source_files"]:
            names = ("main", "app", "program", "index", "run")
            sources = self.summary["source_files"]
            best = next(
                (e for e in sources if any(n in e["name"].lower() for n in names)), sources[0]
            )
            paths = [best["path"]]
        starts = set()
        if getattr(self, "plan", None):
            for component in self.plan.components:
                if component.kind in ("executable", "python_module", "python_app"):
                    starts.update(
                        os.path.join(self.plan.root, *s.split("/")) for s in component.sources
                    )
        self.summary["main_files"] = sorted(paths, key=lambda path: path not in starts)

    # ──────────────────────────────────────────────────────────
    # 7. CLASIFICACIÓN DEL PROYECTO
    # ──────────────────────────────────────────────────────────

    def _classify_project_type(self):
        """Deduce el tipo de proyecto por lo que se construye y las librerías que usa."""
        scores = defaultdict(float)
        if self.summary["languages"]:
            code = Counter(
                {k: v for k, v in self.summary["languages"].items() if k in CODE_LANGUAGE_NAMES}
            )
            # Las cabeceras .h cuentan como C aunque el proyecto sea C++
            if code["c++"] and not any(e["ext"] == ".c" for e in self.summary["source_files"]):
                code["c++"] += code.pop("c", 0)
            languages = code or self.summary["languages"]
            self.summary["main_language"] = languages.most_common(1)[0][0]

        by_kind = {
            "executable": "application",
            "python_app": "application",
            "static_library": "library",
            "shared_library": "library",
            "python_module": "extension",
            "python_library": "library",
        }
        weights = {"python_module": 5, "python_library": 1.5}
        components = self.plan.components if getattr(self, "plan", None) else []
        for component in components:
            if component.optional:
                continue
            if component.kind in by_kind:
                scores[by_kind[component.kind]] += weights.get(component.kind, 3)
                continue
            files = [f for f in self.plan.component_files(component) if not is_secondary(f.rel)]
            text = "\n".join(f.text for f in files if f.language == component.language)
            manifests = "\n".join(f.text for f in files if not f.language or f.name == "setup.py")
            if re.search(r"ext_modules|Extension\s*\(|cdylib|pybind11_add_module", manifests):
                scores["extension"] += 5
            if self._has_main_entry(text, component.language) or "[project.scripts]" in manifests:
                scores["application"] += 3
            else:
                scores["library"] += 3

        used = {d.lower() for d in self.summary["dependencies"]}
        used |= {d.lower() for names in self.summary["imports"].values() for d in names}
        for kind, (names, weight) in TYPE_LIBRARIES.items():
            found = used & names
            if found:
                scores[kind] += weight
                self.summary["evidence"].append(f"Usa {', '.join(sorted(found))} ({kind})")

        if not scores:
            self.summary["project_type"] = "unknown"
            self.summary["intent_confidence"] = 0.3
            return
        ranking = sorted(scores.items(), key=lambda item: -item[1])
        self.summary["project_type"] = ranking[0][0]
        self.summary["intent_confidence"] = ranking[0][1] / sum(scores.values())
        self.summary["score_breakdown"] = dict(ranking[:5])

    # ──────────────────────────────────────────────────────────
    # 8. DETECCIÓN DE ARQUITECTURA DE BUILD
    # ──────────────────────────────────────────────────────────

    def _detect_build_architecture(self):
        """Detecta la arquitectura de build más adecuada."""
        config_names = [e["name"] for e in self.summary["config_files"]]
        main_lang = self.summary.get("main_language", "unknown")
        deps = self.summary.get("dependencies", set())

        # Buscar en BUILD_ARCHITECTURES
        for arch, info in BUILD_ARCHITECTURES.items():
            configs_match = (
                all(
                    any(fnmatch.fnmatch(cfg, pattern) for cfg in config_names)
                    for pattern in info["config_files"]
                )
                if info["config_files"]
                else False
            )

            # Verificar dependencias requeridas
            requires_ok = True
            if info.get("requires"):
                for req in info["requires"]:
                    if req not in deps:
                        requires_ok = False
                        break

            if configs_match and requires_ok:
                self.summary["suggested_build_architecture"] = arch
                return

        # Fallback por lenguaje
        lang_arch_map = {
            "python": "python_setuptools",
            "rust": "rust_cargo",
            "go": "go_build",
            "c": "c_makefile",
            "c++": "cpp_makefile",
            "java": "java_maven",
            "csharp": "dotnet_build",
            "javascript": "node_npm",
            "typescript": "node_npm",
            "php": "php_composer",
            "ruby": "ruby_gem",
            "elixir": "elixir_mix",
        }
        if main_lang in lang_arch_map:
            self.summary["suggested_build_architecture"] = lang_arch_map[main_lang]

    # ──────────────────────────────────────────────────────────
    # 9. GENERACIÓN DE SUGERENCIAS
    # ──────────────────────────────────────────────────────────

    def _generate_suggestions(self):
        """Archivos de configuración que faltan de verdad y qué hacer a continuación."""
        if getattr(self, "plan", None) is None:
            return
        from ..builder.configgen import generate

        files = list(generate(self.plan))
        actions = [f"Resolver: {w}" for w in self.plan.warnings]
        if files:
            actions.append(f"Generar los archivos que faltan: {', '.join(files)}")
        if self.summary["build_order"]:
            actions.append(
                f"Compilar, en este orden: {' → '.join(self.summary['build_order'][:12])}"
            )
        self.summary["suggested_config_files"] = files
        self.summary["suggested_actions"] = actions

    def _prepare_summary_for_ai(
        self, include_content: bool = False, max_content_size: int = 2000
    ) -> Dict:
        """
        Prepara una copia del summary para enviar a la IA.
        - Si include_content es True, incluye el contenido de los archivos (limitado).
        - max_content_size: límite de caracteres por archivo.
        """
        import copy

        summary_copy = copy.deepcopy(self.summary)

        # Convertir sets a listas para JSON
        summary_copy["dependencies"] = list(summary_copy["dependencies"])
        summary_copy["imports"] = {k: list(v) for k, v in summary_copy["imports"].items()}
        summary_copy["exports"] = {k: list(v) for k, v in summary_copy["exports"].items()}
        summary_copy["languages"] = dict(summary_copy["languages"])

        # Manejar archivos
        for file_entry in summary_copy.get("files", []):
            if include_content and file_entry.get("content"):
                # Limitar tamaño del contenido
                content = file_entry["content"]
                if len(content) > max_content_size:
                    file_entry["content"] = content[:max_content_size] + "\n... (truncado)"
            else:
                # Eliminar contenido para no sobrecargar
                file_entry.pop("content", None)

        return summary_copy

    # ──────────────────────────────────────────────────────────
    # 10. INTEGRACIÓN CON IA (ENRIQUECIDA)
    # ──────────────────────────────────────────────────────────

    def _get_ai_suggestions(self):
        """
        Usa IA para mejorar la detección y sugerencias.
        Envía TODO el summary a la IA.
        """
        if not self.ai_client or not self.ai_client.is_available():
            return

        # Preparar una copia del summary con contenido de archivos limitado
        summary_for_ai = self._prepare_summary_for_ai(include_content=True, max_content_size=2000)

        prompt = f"""
    Eres un analista de proyectos experto en compilación. Analiza TODOS los datos del siguiente resumen de proyecto y proporciona sugerencias para mejorar la compilación y estructura del proyecto.

    DATOS COMPLETOS DEL PROYECTO (en JSON):
    {json.dumps(summary_for_ai, indent=2, default=str)}

    Basándote en TODA esta información, responde SOLO con el siguiente JSON:
    {{
        "project_type": "tipo_principal",
        "project_subtype": "subtipo_especifico",
        "confidence": 0.85,
        "missing_configs": ["archivo1", "archivo2"],
        "build_commands": ["comando1", "comando2"],
        "recommendations": ["recomendación1", "recomendación2"],
        "binary_target": "pyd|so|dll|exe|jar|whl|ninguno"
    }}
    """

        try:
            kwargs = {}
            if self.provider == "deepseek":
                kwargs["extra_body"] = {"thinking": {"type": "enabled"}}

            response = self.ai_client.chat(
                messages=[
                    {
                        "role": "system",
                        "content": "Eres un analista de proyectos experto en compilación. Responde SOLO con el JSON.",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=1000,
                **kwargs,
            )

            if not response:
                log.warning("[ProjectAnalyzer] No se recibió respuesta de IA")
                return

            log.debug(f"[ProjectAnalyzer] Respuesta cruda de IA: {response[:300]}...")

            cleaned = self._extract_json_from_response(response)
            if not cleaned:
                log.warning("[ProjectAnalyzer] No se pudo extraer JSON de la respuesta")
                return

            data = json.loads(cleaned)

            # Guardar sugerencias
            self.summary["ai_suggestions"] = data

            # Mejorar clasificación si la IA da más confianza
            if data.get("confidence", 0) > self.summary.get("intent_confidence", 0):
                self.summary["project_type"] = data.get(
                    "project_type", self.summary["project_type"]
                )
                self.summary["intent_confidence"] = data.get(
                    "confidence", self.summary["intent_confidence"]
                )

            # Añadir configuraciones sugeridas
            for cfg in data.get("missing_configs", []):
                if cfg not in self.summary["suggested_config_files"]:
                    self.summary["suggested_config_files"].append(cfg)

            if data.get("build_commands"):
                self.summary["ai_build_commands"] = data.get("build_commands")

            if data.get("recommendations"):
                self.summary["ai_recommendations"] = data.get("recommendations")

            if data.get("binary_target"):
                self.summary["binary_target"] = data.get("binary_target")

            log.info(
                f"[ProjectAnalyzer] Sugerencias de IA aplicadas: {data.get('project_type')} (confianza: {data.get('confidence', 0)})"
            )

        except json.JSONDecodeError as e:
            log.warning(f"[ProjectAnalyzer] No se pudo parsear JSON de IA: {e}")
            log.debug(
                f"[ProjectAnalyzer] Respuesta que falló: {response[:300] if response else 'None'}"
            )
        except Exception as e:
            log.error(f"[ProjectAnalyzer] Error en IA: {e}")

    # ──────────────────────────────────────────────────────────
    # 12. VEREDICTO CON IA (ENRIQUECIDO PARA TINYLLAMA)
    # ──────────────────────────────────────────────────────────

    def get_ai_veredict(self, custom_instructions: str = "") -> Optional[Dict]:
        """
        Obtiene un veredicto final de la IA sobre el proyecto.
        Enriquecido con información detallada para TinyLlama.
        """
        if not self.ai_client or not self.ai_client.is_available():
            log.warning("[ProjectAnalyzer] IA no disponible para veredicto")
            return None

        # ── 1. RECOPILAR INFORMACIÓN DETALLADA ──
        languages = dict(self.summary["languages"])
        project_type = self.summary["project_type"]
        config_files = [e["name"] for e in self.summary["config_files"]]
        deps = list(self.summary["dependencies"])[:10]
        main_files = [os.path.basename(f) for f in self.summary["main_files"]]
        evidence = self.summary["evidence"][:5]
        score_breakdown = self.summary.get("score_breakdown", {})

        # Detectar si es extensión Python (pybind11)
        has_pybind11 = "pybind11" in self.summary["dependencies"]
        has_cpp = any(lang in ("c", "c++", "cpp") for lang in languages.keys())

        # Detectar archivos de prueba
        has_tests = any("test" in f["rel_path"].lower() for f in self.summary["source_files"])

        # ── 2. CONSTRUIR PROMPT ENRIQUECIDO ──
        prompt = f"""Eres un experto en análisis de proyectos. Estos son los datos con los q trabajas datos:

PROYECTO: {self.summary['project_dir']}
LENGUAJES DETECTADOS: {', '.join(languages.keys()) if languages else 'Desconocido'}
TIPO ACTUAL: {project_type}
CONFIANZA ACTUAL: {self.summary.get('intent_confidence', 0):.2f}

DEPENDENCIAS CLAVE:
{chr(10).join(f'  - {d}' for d in deps) if deps else '  - Ninguna'}

ARCHIVOS DE CONFIGURACIÓN:
{chr(10).join(f'  - {c}' for c in config_files) if config_files else '  - Ninguno'}

ARCHIVOS PRINCIPALES:
{chr(10).join(f'  - {f}' for f in main_files) if main_files else '  - Ninguno'}

EVIDENCIA:
{chr(10).join(f'  - {e}' for e in evidence) if evidence else '  - Ninguna'}

PUNTUACIÓN DE INTENCIONES:
{chr(10).join(f'  - {k}: {v:.2f}' for k, v in score_breakdown.items()) if score_breakdown else '  - No disponible'}

DATOS ADICIONALES:
- Tiene pybind11: {'Sí' if has_pybind11 else 'No'}
- Tiene C/C++: {'Sí' if has_cpp else 'No'}
- Tiene tests: {'Sí' if has_tests else 'No'}

Rectifica y mejora el análisis. {custom_instructions if custom_instructions else ''}

Da tu veredicto final en este formato exacto solo modifica los valores no las llaves:
{{
    "project_type": "extension",
    "main_language": "cpp",
    "intent_confidence": 0.85,
    "suggested_config_files": ["CMakeLists.txt", "Makefile"],
    "suggested_actions": ["Compilar con CMake", "Ejecutar pruebas"]
}}

SOLO EL JSON, sin explicaciones ni texto adicional.
"""

        try:
            # Usar temperatura baja para más precisión
            response = self.ai_client.chat(
                messages=[
                    {
                        "role": "system",
                        "content": "Eres un analista de proyectos que vas a dar tu "
                        "veredicto final segun los datos que se te den para finalizar la compilacion "
                        "de un proyecto. Responde SOLO con el JSON.",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=1000,
            )

            if not response:
                log.warning("[ProjectAnalyzer] No se recibió respuesta de IA")
                return None

            log.debug(f"[ProjectAnalyzer] Respuesta cruda de IA: {response}")

            # Limpiar y extraer JSON
            cleaned = self._extract_json_from_response(response)
            if not cleaned:
                log.warning("[ProjectAnalyzer] No se pudo extraer JSON de la respuesta")
                return None

            veredict = json.loads(cleaned)

            # Validar campos mínimos
            if "project_type" in veredict:
                log.info(
                    f"[ProjectAnalyzer] Veredicto obtenido: {veredict.get('project_type')} (confianza: {veredict.get('intent_confidence', 0)})"
                )
                return veredict
            else:
                log.warning("[ProjectAnalyzer] Veredicto incompleto, falta project_type")
                return None

        except json.JSONDecodeError as e:
            log.error(f"[ProjectAnalyzer] Error parseando JSON: {e}")
            log.debug(
                f"[ProjectAnalyzer] Respuesta que falló: {response[:300] if response else 'None'}"
            )
            return None
        except Exception as e:
            log.error(f"[ProjectAnalyzer] Error obteniendo veredicto: {e}")
            return None

    def _extract_json_from_response(self, response: str) -> Optional[str]:
        """
        Extrae un objeto JSON de una respuesta de IA.
        Maneja respuestas que incluyen texto adicional.
        """
        import re

        if not response:
            return None

        # 1. Buscar JSON entre llaves (incluyendo anidado)
        json_pattern = r"\{[^{}]*\}(?:\s*\{[^{}]*\})*"
        matches = re.findall(json_pattern, response)

        for match in matches:
            try:
                json.loads(match)
                return match
            except json.JSONDecodeError:
                continue

        # 2. Buscar JSON entre ```json y ```
        json_block = re.search(r"```json\s*([\s\S]*?)\s*```", response)
        if json_block:
            try:
                content = json_block.group(1).strip()
                json.loads(content)
                return content
            except json.JSONDecodeError:
                pass

        # 3. Buscar JSON entre ``` y ```
        code_block = re.search(r"```\s*([\s\S]*?)\s*```", response)
        if code_block:
            try:
                content = code_block.group(1).strip()
                json.loads(content)
                return content
            except json.JSONDecodeError:
                pass

        # 4. Buscar cualquier cosa que parezca un objeto JSON con balance de llaves
        brace_count = 0
        start = -1
        for i, char in enumerate(response):
            if char == "{":
                if brace_count == 0:
                    start = i
                brace_count += 1
            elif char == "}":
                brace_count -= 1
                if brace_count == 0 and start != -1:
                    candidate = response[start : i + 1]
                    try:
                        json.loads(candidate)
                        return candidate
                    except json.JSONDecodeError:
                        continue

        # 5. Si no se encuentra JSON, buscar palabras clave y construir uno
        if "project_type" in response.lower():
            log.warning("[ProjectAnalyzer] No se encontró JSON, construyendo desde la respuesta...")
            return self._build_json_from_text(response)

        return None

    def _build_json_from_text(self, text: str) -> Optional[str]:
        """
        Intenta construir un JSON a partir de texto cuando TinyLlama no devuelve JSON puro.
        """
        import re

        result: Dict[str, Any] = {}

        # Buscar patrones comunes
        patterns = {
            "project_type": r'project_type["\s:]+([a-zA-Z_]+)',
            "main_language": r'main_language["\s:]+([a-zA-Z_]+)',
            "intent_confidence": r'intent_confidence["\s:]+([0-9.]+)',
        }

        for key, pattern in patterns.items():
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                value = match.group(1)
                if key == "intent_confidence":
                    try:
                        result[key] = float(value)
                    except Exception:
                        result[key] = 0.5
                else:
                    result[key] = value

        # Si no se encontró project_type, usar el que ya tenemos
        if "project_type" not in result:
            result["project_type"] = self.summary.get("project_type", "unknown")

        if "main_language" not in result:
            result["main_language"] = self.summary.get("main_language", "unknown")

        if "intent_confidence" not in result:
            result["intent_confidence"] = self.summary.get("intent_confidence", 0.5)

        # Añadir campos adicionales por defecto
        result["suggested_config_files"] = self.summary.get("suggested_config_files", [])
        result["suggested_actions"] = self.summary.get("suggested_actions", [])

        return json.dumps(result, indent=2)

    def get_summary(self) -> str:
        """Devuelve un resumen legible del análisis."""
        result = self.summary
        evidence = result.get("evidence", [])[:5]
        lines = [
            "=" * 70,
            f"📁 Proyecto: {result.get('project_dir')}",
            f"📝 Lenguaje principal: {result.get('main_language', 'Desconocido')}",
            f"📄 Tipo: {result.get('project_type', 'Desconocido')}",
            f"🎯 Confianza: {result.get('intent_confidence', 0) * 100:.1f}%",
            f"📦 Total archivos: {result.get('total_files', 0)}",
            f"📂 Archivos fuente: {len(result.get('source_files', []))}",
            f"⚙️ Archivos de configuración: {len(result.get('config_files', []))}",
            f"📋 Archivos principales: {', '.join([os.path.basename(f) for f in result.get('main_files', [])[:3]])}",
            f"🔧 Arquitectura de build: {result.get('suggested_build_architecture', 'No detectada')}",
            f"🔍 **Evidencia:**\n {chr(10).join(['  • ' + e for e in evidence])}",
            "",
            "📦 Dependencias detectadas:",
        ]

        if result.get("dependencies"):
            for dep in list(result["dependencies"])[:10]:
                lines.append(f"  - {dep}")
            if len(result["dependencies"]) > 10:
                lines.append(f"  ... y {len(result['dependencies']) - 10} más")
        else:
            lines.append("  (Ninguna detectada)")

        if result.get("components"):
            lines += ["", "🧱 Qué se construye, en orden:"]
            for number, c in enumerate(result["components"], 1):
                detail = f"{len(c['sources'])} fuentes" if c.get("sources") else c["language"]
                after = f", después de {', '.join(c['depends_on'])}" if c.get("depends_on") else ""
                extra = " (accesorio)" if c.get("optional") else ""
                lines.append(f"  {number}. {c['name']} [{c['kind']}] {detail}{after}{extra}")
        if result.get("build_warnings"):
            lines += ["", "⚠️ A tener en cuenta:"]
            lines += [f"  - {w}" for w in result["build_warnings"]]

        lines.append("")
        lines.append("📊 Puntuación de intenciones:")
        for intent, score in result.get("score_breakdown", {}).items():
            lines.append(f"  - {intent}: {score:.2f}")

        if result.get("suggested_config_files"):
            lines.append("")
            lines.append("💡 Archivos de configuración sugeridos:")
            for cfg in result["suggested_config_files"]:
                lines.append(f"  - {cfg}")

        if result.get("suggested_actions"):
            lines.append("")
            lines.append("🚀 Acciones sugeridas:")
            for action in result["suggested_actions"]:
                lines.append(f"  - {action}")

        if result.get("ai_suggestions"):
            lines.append("")
            lines.append("🤖 Sugerencias de IA:")
            ai = result["ai_suggestions"]
            if ai.get("project_type"):
                lines.append(f"  - Tipo sugerido: {ai['project_type']}")
            if ai.get("build_commands"):
                lines.append(f"  - Comandos de build: {', '.join(ai['build_commands'][:2])}")
            if ai.get("recommendations"):
                for rec in ai.get("recommendations", [])[:3]:
                    lines.append(f"  - {rec}")

        lines.append("=" * 70)
        return "\n".join(lines)

    def _detect_build_needs(self):
        """Calcula qué se construye, en qué orden y qué falta, a partir del código."""
        from ..builder.model import BuildPlanError
        from ..builder.planner import plan_steps
        from ..builder.project import sync

        self.plan = None
        self.summary.update(
            {"components": [], "build_order": [], "build_plan": [], "build_warnings": []}
        )
        try:
            plan, _ = sync(str(self.project_dir), self.compilador, save=False)
            self.plan = plan
            self.summary["components"] = [c.to_dict() for c in plan.components]
            self.summary["build_order"] = [c.name for c in plan.components if not c.optional]
            self.summary["build_warnings"] = list(plan.warnings)
            steps = plan_steps(
                plan.root,
                plan.components,
                plan.output_dir,
                self.compilador.get_jobs(),
                (),
                plan.files,
            )
        except (BuildPlanError, ValueError) as e:
            log.error(f"[ProjectAnalyzer] {e}")
            self.summary["build_warnings"].append(str(e))
            return
        self.summary["build_plan"] = [
            {
                "name": s.name,
                "component": s.component,
                "language": s.language,
                "description": s.description,
                "build_command": " ".join(s.command),
                "depends_on": s.depends_on,
                "produces": s.outputs,
            }
            for s in steps
        ]
