# src/builder/planner.py
"""
Planificador: del código del proyecto a componentes, y de componentes a pasos ordenados.

Regla general: si el proyecto ya trae su sistema de build (CMake, Make, Cargo, npm...), se usa
ese. Solo se deduce cómo compilar lo que no tiene ninguno.
"""

import json
import os
import posixpath
import re
import shutil
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from ..utils.args import split_args
from ..utils.install_hints import library_hint, pip_command, tool_hint
from .configgen import is_generated, java_main_class, link_order, maven_dependencies
from .dependencies import (
    PythonImports,
    go_dependencies,
    java_dependencies,
    js_dependencies,
    missing_headers,
    project_python,
    python_dependencies,
    python_environment,
    rust_dependencies,
)
from .model import BuildPlanError, BuildStep, Component, topological_order
from .native import HEADER_EXTS, SOURCE_EXTS, NativeProject, native_components
from .scanner import ProjectFile, is_secondary, is_under, scan
from .toolchain import Toolchain, find_tool, get_toolchain, native_toolchain

BUILD_DIR = "build"
_NATIVE = {"c", "c++"}
_JS = {"javascript", "typescript"}
_BUILDABLE = _NATIVE | _JS | {"python", "rust", "go", "java", "kotlin", "csharp", "swift", "zig"}
# Código de terceros incluido en el proyecto: lo construye quien lo usa, no se entrega aparte
_VENDOR = re.compile(
    r"(^|/)(third[_-]?party|vendor|vendored|external|extern|deps|submodules)(/|$)", re.I
)
_MAIN_PY = re.compile(r"^if\s+__name__\s*==\s*['\"]__main__['\"]", re.M)
_GUI_IMPORTS = {"PyQt5", "PyQt6", "PySide2", "PySide6", "tkinter", "wx", "customtkinter", "kivy"}
_DATA_DIRS = ("templates", "static", "assets", "resources", "data", "images", "icons", "locales")
_SHARED_REF = re.compile(r"""["']([\w./\\-]*?)(?:lib)?([\w-]+)\.(?:so|dll|dylib)["']""")

# Sistemas con un solo comando razonable: archivo -> (lenguaje, comandos)
_SIMPLE_TOOLS = {
    "Package.swift": ("swift", ["swift build -c release"]),
    "build.zig": ("zig", ["zig build -Doptimize=ReleaseSafe"]),
    "mix.exs": ("elixir", ["mix deps.get", "mix compile"]),
    "composer.json": ("php", ["composer install --no-interaction"]),
    "stack.yaml": ("haskell", ["stack build"]),
    "pubspec.yaml": ("dart", ["dart pub get"]),
}


@dataclass
class ProjectPlan:
    """Resultado del análisis: componentes ya ordenados y lo que conviene saber de ellos."""

    root: str
    name: str
    files: Dict[str, ProjectFile]
    output_dir: str = "dist"
    components: List[Component] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    dependencies: Dict[str, Dict[str, str]] = field(default_factory=dict)
    needed_files: Dict[str, str] = field(default_factory=dict)  # archivo -> componente

    def component_files(self, component: Component) -> List[ProjectFile]:
        if component.is_native:
            return [self.files[s] for s in component.sources if s in self.files]
        return [f for f in self.files.values() if is_under(f.rel, component.root)]


def analyze(
    root: str, name: str = "", ignore: Iterable[str] = (), output_dir: str = "dist"
) -> ProjectPlan:
    """Analiza un proyecto sin ejecutar nada de él."""
    root = os.path.realpath(root)
    files = scan(root, [*ignore, output_dir])
    plan = ProjectPlan(root, name or os.path.basename(root) or "proyecto", files, output_dir)
    _Discovery(plan).run()
    return plan


class _Discovery:
    def __init__(self, plan: ProjectPlan):
        self.plan = plan
        self.files = plan.files
        self.by_dir: Dict[str, Dict[str, ProjectFile]] = {}
        for f in plan.files.values():
            self.by_dir.setdefault(f.dir, {})[f.name] = f
        self.covered: Dict[str, List[str]] = {}  # lenguaje -> carpetas con su propio build
        self.names: Set[str] = set()
        self.native: Optional[NativeProject] = None

    # ── utilidades ──

    def warn(self, text: str):
        if text not in self.plan.warnings:
            self.plan.warnings.append(text)

    def is_covered(self, rel: str, language: str) -> bool:
        return any(is_under(rel, d) for d in self.covered.get(language, []))

    def cover(self, directory: str, languages: Iterable[str]):
        for language in languages:
            self.covered.setdefault(language, []).append(directory)

    def unique(self, name: str) -> str:
        candidate, n = name, 2
        while candidate in self.names:
            candidate, n = f"{name}_{n}", n + 1
        self.names.add(candidate)
        return candidate

    def add(self, kind: str, language: str, root: str, name: str = "", **values) -> Component:
        default = self.plan.name if root == "." else root.rsplit("/", 1)[-1]
        component = Component(
            name=self.unique(name or default), kind=kind, language=language, root=root, **values
        )
        self.plan.components.append(component)
        return component

    def roots(self, *names: str, language: str = "") -> List[str]:
        """Carpetas con alguno de esos archivos; de las anidadas, solo la de fuera."""
        found: List[str] = []
        for directory in sorted(self.by_dir, key=lambda d: (d != ".", d.count("/"), d)):
            here = self.by_dir[directory]
            if not any(n in here and not is_generated(here[n].text) for n in names):
                continue
            if directory != "." and (is_secondary(directory + "/x") or _VENDOR.search(directory)):
                continue
            if any(is_under(directory, d) for d in found):
                continue
            if language and self.is_covered(directory, language):
                continue
            found.append(directory)
        return found

    def own(self, languages: Iterable[str]) -> List[ProjectFile]:
        """Código sin sistema de build propio. Las pruebas solo cuentan si no hay otra cosa."""
        languages = set(languages)
        files = [
            f
            for f in self.files.values()
            if f.language in languages and not self.is_covered(f.rel, f.language)
        ]
        main = [f for f in files if not is_secondary(f.rel)]
        return main or ([] if self.has_main_code() else files)

    def has_main_code(self) -> bool:
        """True si hay código que no sea de pruebas ni de ejemplo, en el lenguaje que sea."""
        return any(
            f.language in _BUILDABLE and not is_secondary(f.rel) for f in self.files.values()
        )

    # ── orden del análisis ──

    def run(self):
        self.python_packages()
        self.existing_native()
        self.cargo()
        self.go()
        self.java()
        self.dotnet()
        self.node()
        self.simple_tools()
        self.loose_rust()
        self.loose_native()
        self.loose_java()
        self.loose_kotlin()
        self.python_apps()
        self.submodules()
        self.name_main()
        self.link_components()
        self.mark_optional()
        self.collect_dependencies()
        by_name = {c.name: c for c in self.plan.components}
        order = topological_order(by_name, {c.name: c.depends_on for c in by_name.values()})
        self.plan.components = [by_name[n] for n in order]

    # ── C / C++ con su propio build ──

    def existing_native(self):
        names = (
            "CMakeLists.txt",
            "meson.build",
            "configure",
            "Makefile",
            "makefile",
            "GNUmakefile",
        )
        for directory in self.roots(*names, language="c++"):
            options = self.native_options(directory)
            if not options:
                continue
            # Si hay varios sistemas, el primero cuya herramienta esté en este equipo
            preferred = options[0][0]
            tool, commands = next(((t, c) for t, c in options if find_tool(t)), options[0])
            if tool != preferred:
                self.warn(
                    f"{preferred} no está instalado: se usa {tool}, que el proyecto también trae."
                )
            elif not find_tool(tool):
                cmake = self.by_dir[directory].get("CMakeLists.txt")
                meson = self.by_dir[directory].get("meson.build")
                simple = cmake and self.simple_cmake(directory, cmake.text)
                simple = simple or (meson and tool == "meson" and self.simple_meson(meson.text))
                hint = tool_hint(tool)
                hint = f" Para usarlo: {hint}" if hint else ""
                if tool == "make" or simple:
                    self.warn(
                        f"{tool} no está instalado: se compila directamente a partir del código.{hint}"
                    )
                    continue
            self.add("external", "c++", directory, commands=commands)
            self.cover(directory, _NATIVE)

    def native_options(self, directory: str) -> List[Tuple[str, List[str]]]:
        """Sistemas de build de C/C++ que trae una carpeta, por preferencia: (herramienta, comandos)."""
        here = {n: f for n, f in self.by_dir[directory].items() if not is_generated(f.text)}
        options = []
        cmake, meson = here.get("CMakeLists.txt"), here.get("meson.build")
        if cmake and re.search(r"\bproject\s*\(", cmake.text, re.I):
            options.append(("cmake", cmake_commands(cmake.text)))
        if meson and re.search(r"\bproject\s*\(", meson.text):
            folder = "{build_dir}/meson/{name}"
            setup = f"meson setup {folder} . --buildtype=release --reconfigure"
            options.append(("meson", [setup, f"meson compile -C {folder}"]))
        makefile = next(
            (here[n] for n in ("GNUmakefile", "makefile", "Makefile") if n in here), None
        )
        if makefile and self.compiles_native(directory, makefile):
            options.append(("make", ["make -j{jobs}" + self.make_overrides(makefile.text)]))
        elif "configure" in here and not makefile:
            options.append(("make", ["sh ./configure", "make -j{jobs}"]))
        return options

    def compiles_native(self, directory: str, makefile: ProjectFile) -> bool:
        """Un Makefile puede ser solo una lista de atajos (make test, make docs...)."""
        compiles = re.search(
            r"\$[({](CC|CXX|COMPILE|MAKE)|\b(gcc|g\+\+|clang|cc|c\+\+)\b|\.o\b", makefile.text
        )
        sources = any(
            f.ext in SOURCE_EXTS and is_under(f.rel, directory) for f in self.files.values()
        )
        return bool(compiles) and sources and "CMAKE generated file" not in makefile.text

    def simple_cmake(self, directory: str, text: str) -> bool:
        """True si el CMakeLists no hace nada que se perdería al compilar sin CMake."""
        nested = any(
            f.name == "CMakeLists.txt" and f.dir != directory and is_under(f.rel, directory)
            for f in self.files.values()
        )
        special = re.search(
            r"\b(add_subdirectory|configure_file|FetchContent|ExternalProject|add_custom_|option|"
            r"find_package|add_definitions|target_compile_definitions|include|if)\s*\(",
            re.sub(r"#[^\n]*", "", text),
            re.I,
        )
        return not nested and not special

    def simple_meson(self, text: str) -> bool:
        """True si meson.build solo enumera programas y librerías."""
        text = re.sub(r"#[^\n]*", "", text)
        return not re.search(
            r"\b(subdir|subproject|configure_file|configuration_data|custom_target|generator|"
            r"dependency|find_library|run_command|add_\w*arguments)\s*\(|\bc(pp)?_args\s*:",
            text,
        )

    def make_overrides(self, text: str) -> str:
        """Cambia el compilador fijado en el Makefile cuando no está en este equipo."""
        result = ""
        native = native_toolchain()
        if native.msvc:
            return result
        for variable, fallback in (("CC", native.cc[0]), ("CXX", native.cxx[0])):
            fixed = re.search(rf"^\s*{variable}\s*[:?]?=\s*([\w./+-]+)\s*$", text, re.M)
            if fixed and not shutil.which(fixed.group(1)) and shutil.which(fallback):
                self.warn(f"El Makefile pide {fixed.group(1)}, que no está: se usa {fallback}.")
                result += f" {variable}={fallback}"
        return result

    # ── otros sistemas de build ──

    def cargo(self):
        for directory in self.roots("Cargo.toml", language="rust"):
            self.add("external", "rust", directory, commands=["cargo build --release"])
            self.cover(directory, ("rust", "c", "c++"))

    def go(self):
        for directory in self.roots("go.mod", "go.work"):
            self.go_component(directory, [])
        loose = self.own(["go"])
        if loose:
            root = posixpath.commonpath([f.dir for f in loose]) if len(loose) > 1 else loose[0].dir
            root = root or "."
            before = ["go mod tidy"] if go_dependencies(loose, root) else []
            component = self.go_component(root, before)
            self.plan.needed_files[posixpath.normpath(f"{root}/go.mod")] = component.name

    def go_component(self, directory: str, before: List[str]) -> Component:
        files = [
            f for f in self.files.values() if f.language == "go" and is_under(f.rel, directory)
        ]
        has_main = any(re.search(r"^package main\b", f.text, re.M) for f in files)
        command = "go build -trimpath -o {output_dir}/ ./..." if has_main else "go build ./..."
        component = self.add("external", "go", directory, commands=[*before, command])
        self.cover(directory, ["go"])
        for folder in {f.dir for f in files if re.search(r'^import\s+"C"', f.text, re.M)}:
            self.cover(folder, _NATIVE)  # cgo compila el C que haya junto al .go
        return component

    def java(self):
        for directory in self.roots("pom.xml"):
            tool = self.wrapper(directory, "mvnw", "mvn")
            self.add("external", "java", directory, commands=[f"{tool} -B -q -DskipTests package"])
            self.cover(directory, ("java", "kotlin"))
        gradle = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
        for directory in self.roots(*gradle, language="java"):
            tool = self.wrapper(directory, "gradlew", "gradle")
            self.add("external", "java", directory, commands=[f"{tool} build -x test"])
            self.cover(directory, ("java", "kotlin"))

    def wrapper(self, directory: str, script: str, tool: str) -> str:
        if script not in self.by_dir[directory]:
            return tool
        return f"{script}.bat" if os.name == "nt" else f"sh ./{script}"

    def dotnet(self):
        projects: List[ProjectFile] = []
        for ext in (".sln", ".slnx", ".csproj", ".fsproj", ".vbproj"):
            for f in self.files.values():
                if f.ext == ext and not any(is_under(f.rel, p.dir) for p in projects):
                    projects.append(f)
        for f in projects:
            command = f'dotnet build "{f.name}" -c Release'
            self.add("external", "csharp", f.dir, name=f.stem, commands=[command])
            self.cover(f.dir, ["csharp"])
        if self.own(["csharp"]):
            component = self.add(
                "external",
                "csharp",
                ".",
                commands=[f'dotnet build "{self.plan.name}.csproj" -c Release'],
            )
            self.plan.needed_files[f"{self.plan.name}.csproj"] = component.name

    def node(self):
        workspaces: List[str] = []
        directories = [d for d in sorted(self.by_dir) if "package.json" in self.by_dir[d]]
        for directory in sorted(directories, key=lambda d: (d != ".", d.count("/"))):
            if is_secondary(directory + "/x") or _VENDOR.search(directory):
                continue
            if any(is_under(directory, w) for w in workspaces):
                continue
            here = self.by_dir[directory]
            try:
                data = json.loads(here["package.json"].text)
                scripts = data.get("scripts") or {}
            except (ValueError, AttributeError):
                self.warn(f"{here['package.json'].rel} no es un JSON válido.")
                continue
            if data.get("workspaces") or "pnpm-workspace.yaml" in here:
                workspaces.append(directory)
            self.node_component(directory, data, scripts)
            self.cover(directory, _JS)

        loose = self.own(_JS)
        used, _ = js_dependencies(loose)
        typescript = any(f.language == "typescript" for f in loose)
        if not used and not typescript:
            return
        folders = {f.dir for f in loose}
        root = posixpath.commonpath(folders) if "." not in folders else "."
        if root.rsplit("/", 1)[-1] in ("src", "lib"):
            root = posixpath.dirname(root)
        root = root or "."
        commands = ["npm install"] + (["npm run build"] if typescript else [])
        language = "typescript" if typescript else "javascript"
        component = self.add("external", language, root, commands=commands)
        self.plan.needed_files[posixpath.normpath(f"{root}/package.json")] = component.name
        if typescript:
            self.plan.needed_files[posixpath.normpath(f"{root}/tsconfig.json")] = component.name

    def node_component(self, directory: str, data: Dict, scripts: Dict):
        here = self.by_dir[directory]
        manager, install = "npm", "npm install"
        if "pnpm-lock.yaml" in here:
            manager, install = "pnpm", "pnpm install --frozen-lockfile"
        elif "yarn.lock" in here:
            manager, install = "yarn", "yarn install"
        elif "bun.lock" in here or "bun.lockb" in here:
            manager, install = "bun", "bun install"
        elif "package-lock.json" in here:
            install = "npm ci"
        all_deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
        commands = [install] if all_deps or data.get("workspaces") else []
        if scripts.get("build"):
            commands.append(f"{manager} run build")
        elif "tsconfig.json" in here and "typescript" in all_deps:
            commands.append("npx tsc -p .")
        if commands:
            typescript = "tsconfig.json" in here
            language = "typescript" if typescript else "javascript"
            self.add("external", language, directory, commands=commands)

    def simple_tools(self):
        for filename, (language, commands) in _SIMPLE_TOOLS.items():
            for directory in self.roots(filename):
                self.add("external", language, directory, commands=list(commands))
                self.cover(directory, [language])

    # ── código sin sistema de build ──

    def loose_native(self):
        files = [
            f
            for f in self.files.values()
            if f.ext in SOURCE_EXTS | HEADER_EXTS and not self.is_covered(f.rel, f.language)
        ]
        main = [f for f in files if not is_secondary(f.rel)]
        if any(f.ext in SOURCE_EXTS for f in main) or self.has_main_code():
            files = main
        shared = {name for _, name, _ in self.shared_references()}
        components, self.native = native_components(files, self.plan.name, shared)
        renamed = {}
        for component in components:
            renamed[component.name] = self.unique(component.name)
        for component in components:
            component.name = renamed[component.name]
            component.depends_on = [renamed[d] for d in component.depends_on]
        self.plan.components += components
        if not components:
            return
        self.native_outputs(components)
        for origin, name in self.native.missing_includes()[:10]:
            self.warn(f'{origin} incluye "{name}", que no está en el proyecto.')
        python = python_environment(project_python(self.plan.root))
        headers = self.native.external_headers()
        if any(c.kind == "python_module" for c in components) and "Python.h" not in headers:
            headers.append("Python.h")  # pybind11 la incluye por dentro
        for header in missing_headers(headers, [python["include"], python["pybind11"]]):
            hint = library_hint(header)
            if header.startswith("pybind11/"):
                hint = pip_command(["pybind11"], project_python(self.plan.root))
            self.warn(
                f"Falta la cabecera <{header}>." + (f" Instálala con: {hint}" if hint else "")
            )

    def shared_references(self) -> List[Tuple[ProjectFile, str, str]]:
        """(archivo, librería, ruta escrita) de las librerías propias que se cargan en ejecución."""
        found = []
        for f in self.files.values():
            if f.language in ("python", "javascript", "typescript") and not is_secondary(f.rel):
                for folder, name in _SHARED_REF.findall(f.text):
                    found.append((f, name, folder.replace("\\", "/").strip("/")))
            elif f.language in ("java", "kotlin"):
                for name in re.findall(r'System\.loadLibrary\("([\w-]+)"\)', f.text):
                    found.append((f, name, ""))
        return found

    def native_outputs(self, components: List[Component]):
        """Deja los módulos y librerías donde los va a buscar el código que los usa."""
        for c in components:
            if c.kind == "shared_library":
                for f, name, folder in self.shared_references():
                    if name == c.name and f.language == "python":
                        base = folder if folder and not folder.startswith(".") else f.dir
                        suffix = os.path.splitext(native_toolchain().filename(c))[1]
                        filename = f"lib{c.name}{suffix}"
                        c.output = posixpath.normpath(f"{base}/{filename}")
                        break
            elif c.kind == "python_module":
                suffix = python_environment(project_python(self.plan.root))["suffix"]
                for f in self.files.values():
                    if f.language != "python" or is_secondary(f.rel) or f.name == "setup.py":
                        continue
                    imports = PythonImports(f.text)
                    names = imports.required | imports.optional
                    match = next((n for n in names if n.split(".")[-1] == c.name), None)
                    relative = re.search(
                        rf"^\s*from\s+\.\w*\s+import\b[^\n]*\b{c.name}\b|^\s*from\s+\.{c.name}\b",
                        f.text,
                        re.M,
                    )
                    if not match and not relative:
                        continue
                    # Un import absoluto se busca desde la base de los paquetes, no junto al archivo
                    folder = f.dir if relative else self.python_module(".", f)[0]
                    package = posixpath.dirname(match.replace(".", "/")) if match else ""
                    if package and package in self.by_dir:
                        folder = package
                    c.output = posixpath.normpath(f"{folder}/{c.name}{suffix}")
                    break

    def loose_rust(self):
        files = self.own(["rust"])
        if not files:
            return
        mains = [
            f for f in files if re.search(r"^\s*(pub\s+)?(async\s+)?fn\s+main\s*\(", f.text, re.M)
        ]
        modules = {
            m for f in files for m in re.findall(r"^\s*(?:pub\s+)?mod\s+(\w+)\s*;", f.text, re.M)
        }
        mains = [f for f in mains if f.stem not in modules]
        roots = (
            mains
            or [f for f in files if f.name == "lib.rs"]
            or [f for f in files if f.stem not in modules]
        )
        for f in roots[: None if mains else 1]:
            folder = posixpath.dirname(f.dir) if f.dir.endswith("src") else f.dir
            folder = folder or "."
            generic = f.stem in ("main", "lib")
            name = "" if generic else f.stem
            external = rust_dependencies([x for x in files if is_under(x.rel, f.dir)])
            if external:
                component = self.add(
                    "external",
                    "rust",
                    folder,
                    name,
                    sources=[f.rel],
                    commands=["cargo build --release"],
                )
                self.plan.needed_files[posixpath.normpath(f"{folder}/Cargo.toml")] = component.name
                break  # un Cargo.toml por carpeta
            command = "rustc --edition 2021 -O {sources}"
            if mains:
                command += " -o {output_dir}/{name}{exe}"
            else:
                command += " --crate-type rlib --out-dir {output_dir}"
            self.add("external", "rust", folder, name, sources=[f.rel], commands=[command])

    def loose_java(self):
        files = self.own(["java"])
        if not files:
            return
        folder = (
            posixpath.commonpath([f.dir for f in files])
            if "." not in {f.dir for f in files}
            else "."
        )
        for layout in ("src/main/java", "src"):
            if folder == layout or folder.startswith(layout + "/") or f"/{layout}" in folder:
                folder = folder.split(layout)[0].strip("/")
                break
        folder = folder or "."
        sources = [f.rel for f in files]
        jars = [f.rel for f in self.files.values() if f.ext == ".jar" and is_under(f.rel, folder)]
        known, unknown = maven_dependencies(java_dependencies(files))
        if known and not jars and not unknown:
            component = self.add(
                "external",
                "java",
                folder,
                sources=sources,
                commands=["mvn -B -q -DskipTests package"],
            )
            self.plan.needed_files[posixpath.normpath(f"{folder}/pom.xml")] = component.name
            return
        if (known or unknown) and not jars:
            names = ", ".join(sorted(java_dependencies(files)))
            self.warn(
                f"Java usa librerías que no están en el proyecto ({names}): pon los .jar en lib/."
            )
        classpath = f' -cp "{os.pathsep.join("{project_dir}/" + j for j in jars)}"' if jars else ""
        main = java_main_class(files)
        entry = f" --main-class {main}" if main else ""
        classes = "{build_dir}/classes/{name}"
        self.add(
            "external",
            "java",
            folder,
            sources=sources,
            commands=[
                f"javac -encoding UTF-8 -d {classes}{classpath} {{sources}}",
                f"jar --create --file {{output_dir}}/{{name}}.jar{entry} -C {classes} .",
            ],
        )

    def loose_kotlin(self):
        files = self.own(["kotlin"])
        if files:
            command = "kotlinc {sources} -include-runtime -d {output_dir}/{name}.jar"
            self.add("external", "kotlin", ".", sources=[f.rel for f in files], commands=[command])

    # ── Python ──

    def python_packages(self):
        python = python_environment(project_python(self.plan.root))
        for directory in self.roots("pyproject.toml", "setup.py"):
            here = self.by_dir[directory]
            pyproject = here["pyproject.toml"].text if "pyproject.toml" in here else ""
            if is_generated(pyproject):
                pyproject = ""
            setup = here["setup.py"].text if "setup.py" in here else ""
            if is_generated(setup):
                setup = ""
            is_package = setup or re.search(
                r"^\[(project|build-system|tool\.poetry)\]", pyproject, re.M
            )
            if not is_package:
                continue  # pyproject solo con opciones de black, pytest...
            backend = re.search(r'build-backend\s*=\s*["\']([\w.]+)', pyproject)
            backend = backend.group(1) if backend else ""
            native = bool(re.search(r"ext_modules|Extension\s*\(|cffi_modules", setup + pyproject))
            if backend.startswith("maturin"):
                self.cover(directory, ["rust"])
            elif backend.startswith(("scikit_build_core", "mesonpy")) or "skbuild" in setup:
                self.cover(directory, _NATIVE)
            elif native:
                self.cover(directory, _NATIVE)
            if native and setup and "build-system" not in pyproject:
                commands = ["{python} setup.py build_ext --inplace"]
                needed = {"setuptools"} | ({"pybind11"} if "pybind11" in setup else set())
                needed |= {"Cython"} if re.search(r"cython", setup, re.I) else set()
                installed = {k.lower() for k in python["packages"]}
                for package in sorted(n for n in needed if n.lower() not in installed):
                    self.warn(
                        f"setup.py necesita {package}. Instálalo con: "
                        + pip_command([package], project_python(self.plan.root))
                    )
            else:
                commands = ["{python} -m pip wheel . --no-deps -w {output_dir}"]
            self.add("external", "python", directory, commands=commands)
            self.cover(directory, ["python"])

    def python_apps(self):
        files = [f for f in self.own(["python"]) if f.name not in ("setup.py", "conftest.py")]
        if not files:
            return
        python = python_environment(project_python(self.plan.root))
        # Cada carpeta de primer nivel con su propio requirements/entrada es una aplicación
        groups: Dict[str, List[ProjectFile]] = {}
        separate = [d for d in self.by_dir if d != "." and "requirements.txt" in self.by_dir[d]]
        for f in files:
            root = next(
                (d for d in sorted(separate, key=len, reverse=True) if is_under(f.rel, d)), "."
            )
            groups.setdefault(root, []).append(f)
        for root, members in groups.items():
            self.python_app(root, members, python)

    def python_app(self, root: str, files: List[ProjectFile], python: Dict):
        sources = [f.rel for f in files]
        entry = self.python_entry(root, files)
        check = "{python} -X pycache_prefix={build_dir}/pycache -m compileall -q {sources}"
        spec = next((f for f in self.by_dir.get(root, {}).values() if f.ext == ".spec"), None)
        if entry is None or entry.name == "manage.py":
            self.add("python_library", "python", root, sources=sources, commands=[check])
            return
        if not python["pyinstaller"]:
            self.warn(
                "PyInstaller no está instalado: el código Python se comprueba, pero no se genera"
                " ejecutable. Instálalo con: "
                + pip_command(["pyinstaller"], project_python(self.plan.root))
            )
            self.add("python_app", "python", root, sources=sources, commands=[check])
            return
        work = "{build_dir}/pyinstaller"
        options = f"--noconfirm --distpath {{output_dir}} --workpath {work}"
        if spec:
            command = f'{{python}} -m PyInstaller {options} "{spec.name}"'
            self.add("python_app", "python", root, sources=sources, commands=[check, command])
            return

        base, module = self.python_module(root, entry)
        options += f" --specpath {work} --onefile --name {{name}}"
        options += f' --paths "{{project_dir}}/{base}"'
        imports = {n.split(".")[0] for f in files for n in PythonImports(f.text).required}
        if imports & _GUI_IMPORTS:
            options += " --windowed"
        for folder in _DATA_DIRS:
            rel = posixpath.normpath(f"{entry.dir}/{folder}")
            if any(is_under(d, rel) for d in self.by_dir):
                target = posixpath.relpath(rel, base)
                options += f' --add-data "{{project_dir}}/{rel}{os.pathsep}{target}"'
        needs_launcher = entry.name == "__main__.py" or PythonImports(entry.text).has_relative
        if needs_launcher:
            options += f" --hidden-import {module}"
        script = "{launcher}" if needs_launcher else f"{{project_dir}}/{entry.rel}"
        self.add(
            "python_app",
            "python",
            root,
            sources=sources,
            entry=module if needs_launcher else "",
            commands=[check, f'{{python}} -m PyInstaller {options} "{script}"'],
        )

    def python_entry(self, root: str, files: List[ProjectFile]) -> Optional[ProjectFile]:
        """El archivo que arranca la aplicación: ejecutable, no importado y con nombre típico."""
        imported = set()
        for f in files:
            found = PythonImports(f.text)
            imported |= {n for n in found.required | found.optional}
        imported_names = {n.split(".")[-1] for n in imported}
        typical = ["__main__", "main", "app", self.plan.name.lower(), "cli", "run", "manage", "gui"]

        def score(f: ProjectFile):
            stem = f.stem.lower()
            return (
                typical.index(stem) if stem in typical else len(typical),
                f.stem in imported_names,
                f.rel.count("/"),
                f.rel,
            )

        runnable = [f for f in files if f.name == "__main__.py" or _MAIN_PY.search(f.text)]
        if not runnable:
            runnable = [f for f in files if f.stem.lower() in typical and f.name != "__main__.py"]
        if not runnable:
            return None
        best = min(runnable, key=score)
        others = [f.rel for f in runnable if f is not best and score(f)[0] < len(typical)]
        if others:
            self.warn(
                f"Se toma {best.rel} como entrada de Python (también arrancan: {', '.join(others[:5])})."
            )
        return best

    def python_module(self, root: str, entry: ProjectFile) -> Tuple[str, str]:
        """(carpeta base de imports, nombre de módulo) del archivo de entrada."""
        base = entry.dir
        while base not in (".", root) and "__init__.py" in self.by_dir.get(base, {}):
            base = posixpath.dirname(base) or "."
        if PythonImports(entry.text).has_relative and base == entry.dir:
            base = root  # paquete sin __init__.py
        rel = posixpath.relpath(entry.rel, base)
        return base, rel[: -len(".py")].replace("/", ".")

    # ── relaciones entre componentes ──

    def submodules(self):
        """Un submódulo de git sin descargar deja el proyecto sin parte de su código."""
        modules = os.path.join(self.plan.root, ".gitmodules")
        if not os.path.isfile(modules):
            return
        with open(modules, "r", encoding="utf-8", errors="replace") as f:
            paths = re.findall(r"^\s*path\s*=\s*(.+?)\s*$", f.read(), re.M)
        empty = [
            path
            for path in paths
            if not os.path.isdir(os.path.join(self.plan.root, path))
            or not os.listdir(os.path.join(self.plan.root, path))
        ]
        if empty:
            self.warn(
                f"Hay submódulos de git sin descargar ({', '.join(empty[:5])}). "
                "Ejecuta: git submodule update --init --recursive"
            )

    def link_components(self):
        components = self.plan.components
        graph = {c.name: c.depends_on for c in components}

        def connect(user: Component, needed: Component):
            if user is needed or needed.name in user.depends_on:
                return
            pending, seen = [needed.name], set()
            while pending:  # no crear ciclos a partir de indicios
                name = pending.pop()
                if name == user.name:
                    return
                if name not in seen:
                    seen.add(name)
                    pending.extend(graph.get(name, ()))
            user.depends_on.append(needed.name)

        references = self.shared_references()
        texts: Dict[str, str] = {}
        for user in components:
            if user.is_native:
                continue
            own = [f for f in self.plan.component_files(user) if not is_secondary(f.rel)]
            own_rel = {f.rel for f in own if f.language == user.language}
            code = [f for f in own if f.language or f.name in ("build.rs", "package.json")]
            texts[user.name] = "\n".join(f.text for f in code)
            for needed in components:
                if needed.kind == "python_module" and user.language == "python":
                    if re.search(
                        rf"^\s*(from|import)\b[^\n]*\b{needed.name}\b", texts[user.name], re.M
                    ):
                        connect(user, needed)
                elif needed.kind == "shared_library":
                    if any(n == needed.name and f.rel in own_rel for f, n, _ in references):
                        connect(user, needed)
                        self.bundle_library(user, needed)
                if needed.is_native and user.language in ("go", "rust"):
                    link = rf"-l{re.escape(needed.name)}\b|rustc-link-lib=(\w+=)?{re.escape(needed.name)}\b"
                    link += rf'|#\[link\([^)]*name\s*=\s*"{re.escape(needed.name)}"'
                    if re.search(link, texts[user.name]):
                        connect(user, needed)
                if needed.kind == "external" and needed.language in _JS:
                    if needed.root != "." and not is_under(user.root, needed.root):
                        built = rf"{re.escape(needed.root)}/(dist|build|out)\b"
                        local = rf"file:[./]*{re.escape(needed.root.rsplit('/', 1)[-1])}\b"
                        pattern = local if user.language in _JS else built
                        if re.search(pattern, texts[user.name]):
                            connect(user, needed)

    def bundle_library(self, app: Component, library: Component):
        """Mete en el ejecutable de PyInstaller la librería que se carga con ctypes."""
        if not library.output or app.kind != "python_app":
            return
        base = re.search(r'--paths "\{project_dir\}/([^"]*)"', app.commands[-1])
        if not base:
            return
        target = posixpath.relpath(posixpath.dirname(library.output) or ".", base.group(1))
        option = f'--add-binary "{{project_dir}}/{library.output}{os.pathsep}{target}" '
        app.commands[-1] = app.commands[-1].replace("--paths ", option + "--paths ", 1)

    def main_components(self) -> List[Component]:
        """El build principal de la raíz (CMake, Make, Cargo, Go), si lo hay."""
        return [
            c
            for c in self.plan.components
            if c.kind == "external" and c.root == "." and c.language in ("c++", "rust", "go")
        ]

    def name_main(self):
        """El nombre del proyecto es para su build principal, no para el paquete que lo acompaña."""
        main = self.main_components()
        holder = next((c for c in self.plan.components if c.name == self.plan.name), None)
        if main and holder and holder not in main:
            holder.name = self.unique(f"{self.plan.name}-{holder.language}")
            for file, name in self.plan.needed_files.items():
                if name == self.plan.name:
                    self.plan.needed_files[file] = holder.name
            main[0].name = self.plan.name

    def mark_optional(self):
        """
        Con un build principal en la raíz, los otros paquetes sueltos (bindings, webs de ejemplo...)
        son accesorios: se listan, pero no se construyen salvo que se pidan.
        """
        main = self.main_components()
        if not main:
            return
        needed = {d for c in self.plan.components for d in c.depends_on}
        for c in self.plan.components:
            if c not in main and c.name not in needed and not c.depends_on:
                c.optional = True
        skipped = [c.name for c in self.plan.components if c.optional]
        if skipped:
            self.warn(
                f"Partes accesorias que no se construyen por defecto: {', '.join(skipped)}"
                " (usa --all o --only)."
            )

    def collect_dependencies(self):
        plan = self.plan
        python = project_python(plan.root)
        own_names = {c.name for c in plan.components}
        own_names |= {part for directory in self.by_dir for part in directory.split("/")}
        files = [f for f in plan.files.values() if not is_secondary(f.rel)]
        if any(f.language == "python" for f in files):
            needed, optional = python_dependencies(files, python, own_names)
            if needed:
                plan.dependencies["python"] = needed
            if optional:
                plan.dependencies["python_opcionales"] = optional
            apps = any(c.kind in ("python_app", "python_library") for c in plan.components)
            absent = sorted(n for n, version in needed.items() if not version)
            if absent and apps:
                self.warn(
                    f"Paquetes de Python sin instalar: {', '.join(absent)}. "
                    f"Instálalos con: {pip_command(absent, python)}"
                )
        javascript = js_dependencies(files)[0]
        declared: Set[str] = set()
        manifests = [f for f in files if f.name == "package.json"]
        for f in manifests:
            try:
                data = json.loads(f.text)
                declared |= {*data.get("dependencies", {}), *data.get("devDependencies", {})}
            except (ValueError, AttributeError, TypeError):
                pass
        groups = {
            "javascript": javascript & declared if manifests else javascript,
            "rust": rust_dependencies(files),
            "java": java_dependencies(files),
            "go": go_dependencies(files),
            "system": {f[2:] for c in plan.components for f in c.ldflags if f.startswith("-l")},
        }
        for group, names in groups.items():
            if names:
                plan.dependencies[group] = {name: "" for name in sorted(names)}


# ── Herramientas de este equipo ──


def default_jobs() -> int:
    """Tareas a la vez: un núcleo por tarea, sin agotar la memoria libre (~1 GB por tarea)."""
    cpus = os.cpu_count() or 1
    try:
        with open("/proc/meminfo", "r", encoding="ascii") as f:
            available = int(re.search(r"MemAvailable:\s+(\d+)", f.read()).group(1)) / 1024**2
    except (OSError, AttributeError, ValueError):
        return cpus
    return max(1, min(cpus, round(available)))


def cmake_commands(text: str) -> List[str]:
    configure = "cmake -S . -B {build_dir}/cmake/{name} -DCMAKE_BUILD_TYPE=Release"
    if re.search(r"include\s*\(\s*CTest\s*\)|BUILD_TESTING", text):
        configure += " -DBUILD_TESTING=OFF"
    minimum = re.search(r"cmake_minimum_required\s*\(\s*VERSION\s+(\d+)\.(\d+)", text, re.I)
    if minimum and (int(minimum.group(1)), int(minimum.group(2))) < (3, 5):
        # CMake 4 rechaza los proyectos que piden una versión tan antigua
        configure += " -DCMAKE_POLICY_VERSION_MINIMUM=3.5"
    build = "cmake --build {build_dir}/cmake/{name} --config Release --parallel {jobs}"
    return [configure, build]


# ── De componentes a pasos ──


def plan_steps(
    root: str,
    components: List[Component],
    output_dir: str = "dist",
    jobs: int = 0,
    custom: Iterable[Dict] = (),
    files: Optional[Dict[str, ProjectFile]] = None,
    platform: str = "",
) -> List[BuildStep]:
    """
    Convierte componentes (y pasos escritos a mano) en pasos ordenados.

    El paso final de cada componente se llama como el componente, así que `depends_on` vale
    igual para componentes y para pasos. Lanza BuildPlanError si falta algo o hay un ciclo.

    platform: compilar para otro sistema (linux-arm64, windows-x86_64...), en carpetas aparte.
    """
    needs_compiler = any(c.is_native or c.language == "c++" for c in components)
    toolchain = get_toolchain(platform, needs_compiler)
    planner = _StepPlanner(root, components, output_dir, jobs, files or {}, toolchain)
    return planner.plan(custom)


class _StepPlanner:
    def __init__(self, root, components, output_dir, jobs, files, toolchain: Toolchain):
        self.toolchain = toolchain
        self.root = os.path.realpath(root)
        self.components = components
        self.by_name = {c.name: c for c in components}
        self.out = os.path.join(self.root, output_dir, toolchain.platform).rstrip(os.sep)
        self.build = os.path.join(self.root, BUILD_DIR, toolchain.platform).rstrip(os.sep)
        self.jobs = jobs or default_jobs()
        self.files = files
        self.python = project_python(self.root)
        self.steps: List[BuildStep] = []
        # Lo que acaba dentro de una librería dinámica necesita código reubicable
        self.pic: Set[str] = set()
        for c in components:
            if c.kind in ("shared_library", "python_module"):
                self.pic |= {c.name, *link_order(c, self.by_name)}

    def plan(self, custom: Iterable[Dict]) -> List[BuildStep]:
        if len(self.by_name) != len(self.components):
            raise BuildPlanError("Hay dos componentes con el mismo nombre en .compilador.")
        for component in self.components:
            if component.is_native:
                self.native_steps(component)
            elif component.commands:
                self.command_steps(component)
            else:
                raise BuildPlanError(f"El componente '{component.name}' no tiene 'commands'.")
        for index, data in enumerate(custom, 1):
            self.custom_step(index, data)

        names = [s.name for s in self.steps]
        repeated = (
            {n for n in names if names.count(n) > 1} if len(set(names)) != len(names) else set()
        )
        if repeated:
            raise BuildPlanError(f"Pasos con el mismo nombre: {', '.join(sorted(repeated))}")
        known = set(names)
        for step in self.steps:
            unknown = [d for d in step.depends_on if d not in known]
            if unknown:
                raise BuildPlanError(f"'{step.name}' depende de '{unknown[0]}', que no existe.")
        by_name = {s.name: s for s in self.steps}
        order = topological_order(names, {s.name: s.depends_on for s in self.steps})
        return [by_name[n] for n in order]

    def path(self, rel: str) -> str:
        return os.path.normpath(os.path.join(self.root, *rel.split("/")))

    def output_of(self, c: Component) -> str:
        if c.output and self.toolchain.is_cross:
            # No pisar el de este equipo, que está junto al código que lo usa
            return os.path.join(self.out, self.toolchain.filename(c))
        if c.output:
            return self.path(c.output)
        suffix = python_environment(self.python)["suffix"] if c.kind == "python_module" else ""
        return os.path.join(self.out, self.toolchain.filename(c, suffix))

    def native_steps(self, c: Component):
        if not c.sources:
            raise BuildPlanError(f"El componente '{c.name}' no tiene 'sources'.")
        toolchain = self.toolchain
        if toolchain.is_cross and c.kind == "python_module":
            raise BuildPlanError(
                f"'{c.name}' es un módulo de Python y necesita el Python de {toolchain.platform}:"
                " compílalo en ese sistema. Usa --only para elegir otros componentes."
            )
        includes = [self.path(d) for d in c.include_dirs]
        if c.kind == "python_module":
            python = python_environment(self.python)
            includes += [d for d in (python["include"], python["pybind11"]) if d]
        # Una dependencia que no es C/C++ puede generar código: hay que esperarla para compilar
        before = [d for d in c.depends_on if d not in self.by_name or not self.by_name[d].is_native]
        objects, compile_names = [], []
        for source in c.sources:
            is_c = source.endswith(".c")
            safe = source.replace("../", "__/")
            obj = os.path.join(self.build, "obj", c.name, *safe.split("/"))
            obj += toolchain.object_suffix
            flags = c.cflags if is_c else c.cxxflags
            command = toolchain.compile(
                self.path(source), obj, flags, includes, pic=c.name in self.pic
            )
            name = f"{c.name}:{source}"
            self.steps.append(
                BuildStep(
                    name=name,
                    description=f"Compilar {source}",
                    command=command,
                    cwd=self.root,
                    depends_on=list(before),
                    inputs=[self.path(source)],
                    outputs=[obj],
                    depfile=toolchain.depfile(obj),
                    component=c.name,
                    language="c" if is_c else "c++",
                )
            )
            objects.append(obj)
            compile_names.append(name)

        output = self.output_of(c)
        libraries = [self.by_name[n] for n in link_order(c, self.by_name)]
        library_files = [self.output_of(x) for x in libraries]
        if c.kind == "static_library":
            command = toolchain.archive(output, objects)
        else:
            folders = [
                os.path.relpath(os.path.dirname(self.output_of(x)), os.path.dirname(output))
                for x in libraries
                if x.kind == "shared_library"
            ]
            command = toolchain.link(
                c,
                output,
                [*objects, *library_files],
                list(dict.fromkeys(f for x in [c, *libraries] for f in x.ldflags)),
                cpp=any(x.language == "c++" for x in [c, *libraries]),
                library_dirs=folders,
            )
        what = {
            "executable": "ejecutable",
            "static_library": "librería estática",
            "shared_library": "librería dinámica",
            "python_module": "módulo de Python",
        }[c.kind]
        self.steps.append(
            BuildStep(
                name=c.name,
                description=f"Enlazar {what} {os.path.basename(output)}",
                command=command,
                cwd=self.root,
                depends_on=list(dict.fromkeys([*compile_names, *c.depends_on])),
                inputs=[*objects, *([] if c.kind == "static_library" else library_files)],
                outputs=[output],
                component=c.name,
                language=c.language,
                fresh_output=c.kind == "static_library",
            )
        )

    def expand(self, command: str, c: Component, launcher: str = "") -> List[str]:
        values = {
            "python": self.python,
            "root": self.path(c.root),
            "project_dir": self.root,
            "output_dir": self.out,
            "build_dir": self.build,
            "jobs": str(self.jobs),
            "name": c.name,
            "launcher": launcher,
            "exe": ".exe" if os.name == "nt" else "",
        }
        result = []
        for arg in split_args(command):
            if arg == "{sources}":
                result += [self.path(s) for s in c.sources]
            else:
                result.append(
                    re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), arg)
                )
        return result

    def command_steps(self, c: Component):
        launcher = os.path.join(self.build, f"launch_{c.name}.py") if c.entry else ""
        previous = list(c.depends_on)
        commands, env = self.toolchain.adapt(c, c.commands)
        for index, text in enumerate(commands, 1):
            last = index == len(commands)
            command = self.expand(text, c, launcher)
            step = BuildStep(
                name=c.name if last else f"{c.name}:{index}",
                description=f"{c.name}: {self.short(text, c)}",
                command=command,
                cwd=self.path(c.root),
                depends_on=previous,
                component=c.name,
                language=c.language,
                heavy=True,
                env=dict(env),
            )
            if command[0] == "make" and any(re.fullmatch(r"-j\d+", a) for a in command):
                # Muchos Makefile no declaran bien el orden y solo funcionan de uno en uno
                step.fallback = [a for a in command if not re.fullmatch(r"-j\d+", a)]
            if launcher and "{launcher}" in text:
                step.files[launcher] = (
                    f'import runpy\n\nrunpy.run_module("{c.entry}", run_name="__main__", alter_sys=True)\n'
                )
            self.track_files(step, c, text)
            self.steps.append(step)
            previous = [step.name]

    def short(self, text: str, c: Component) -> str:
        """El comando en forma legible, con rutas relativas."""
        names = {"build_dir": BUILD_DIR, "output_dir": os.path.relpath(self.out, self.root)}
        names |= {
            "exe": "",
            "name": c.name,
            "jobs": str(self.jobs),
            "project_dir": ".",
            "python": "python",
        }
        text = re.sub(r"\{(\w+)\}", lambda m: names.get(m.group(1), m.group(0)), text)
        text = text.replace("{sources}", f"({len(c.sources)} archivos)")
        return text if len(text) <= 90 else text[:87] + "..."

    def track_files(self, step: BuildStep, c: Component, text: str):
        """Entradas y salidas de los comandos que no saben por sí solos si hay cambios."""
        folder = self.path(c.root)
        if re.match(r"(npm|yarn|pnpm|bun) (ci|install)\b", text):
            locks = ("package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock")
            step.inputs = [p for n in locks for p in [os.path.join(folder, n)] if os.path.exists(p)]
            # npm reescribe su lock al instalar: solo cuenta package.json
            if text == "npm install":
                step.inputs = [os.path.join(folder, "package.json")]
            step.outputs = [os.path.join(folder, "node_modules")]
        elif "-m PyInstaller" in text and "--onefile" in text:
            suffix = ".exe" if os.name == "nt" else ""
            step.inputs = [self.path(s) for s in c.sources]
            step.inputs += [
                f.path
                for f in self.files.values()
                for m in re.findall(r'--add-data "\{project_dir\}/([^"]*?)[:;][^":;]*"', text)
                if is_under(f.rel, m)
            ]
            step.inputs += [
                self.output_of(self.by_name[d])
                for d in c.depends_on
                if d in self.by_name and self.by_name[d].is_native
            ]
            step.outputs = [os.path.join(self.out, c.name + suffix)]

    def custom_step(self, index: int, data: Dict):
        if not isinstance(data, dict) or not data.get("command") or data["command"] == "auto":
            return
        pseudo = Component(
            name=str(data.get("name") or f"paso_{index}"), kind="external", language=""
        )
        try:
            command = self.expand(str(data["command"]), pseudo)
        except ValueError as e:
            raise BuildPlanError(f"Comando no válido en '{pseudo.name}': {e}") from e
        self.steps.append(
            BuildStep(
                name=pseudo.name,
                description=str(data.get("description") or data["command"]),
                command=command,
                cwd=self.path(str(data.get("cwd") or ".")),
                depends_on=[str(d) for d in data.get("depends_on") or []],
                inputs=[self.path(str(i)) for i in data.get("inputs") or []],
                outputs=[self.path(str(o)) for o in data.get("outputs") or []],
                language=str(data.get("language") or ""),
            )
        )
