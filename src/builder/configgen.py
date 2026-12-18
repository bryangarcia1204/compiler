# src/builder/configgen.py
"""
Genera los archivos de configuración que le faltan al proyecto, a partir del análisis real.

Los archivos propios del usuario nunca se tocan. Los generados llevan una marca con la
huella de su contenido: se actualizan mientras nadie los edite y, si alguien los edita,
pasan a considerarse del usuario.
"""

import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
from typing import Dict, Iterable, List, Tuple

from .dependencies import (
    go_module,
    js_dependencies,
    project_python,
    python_dependencies,
    rust_dependencies,
)
from .model import Component, topological_order
from .scanner import is_secondary, is_under

_MARK = "Generado por Compilador Profesional"
_MARK_RE = re.compile(r"^# " + _MARK + r" \[(\w{12})\][^\n]*\n", re.M)

# Crates cuyo nombre lleva guion bajo de verdad (en el resto, "_" en el código es "-" en crates.io)
_RUST_UNDERSCORE = {
    "serde_json", "serde_yaml", "serde_derive", "serde_urlencoded", "serde_repr", "lazy_static",
    "once_cell", "num_cpus", "parking_lot", "rand_core", "rand_chacha", "env_logger",
    "pretty_assertions", "thread_local",
}  # fmt: skip

# import de Java -> (groupId, artifactId, versión)
_MAVEN = {
    "com.google.gson": ("com.google.code.gson", "gson", "2.10.1"),
    "com.google.common": ("com.google.guava", "guava", "33.0.0-jre"),
    "com.fasterxml.jackson": ("com.fasterxml.jackson.core", "jackson-databind", "2.17.0"),
    "org.apache.commons.lang3": ("org.apache.commons", "commons-lang3", "3.14.0"),
    "org.apache.commons.io": ("commons-io", "commons-io", "2.15.1"),
    "org.slf4j": ("org.slf4j", "slf4j-api", "2.0.12"),
    "org.json": ("org.json", "json", "20240303"),
    "okhttp3": ("com.squareup.okhttp3", "okhttp", "4.12.0"),
    "org.postgresql": ("org.postgresql", "postgresql", "42.7.2"),
    "lombok": ("org.projectlombok", "lombok", "1.18.30"),
}


def _digest(body: str) -> str:
    return hashlib.sha256(body.strip().encode("utf-8")).hexdigest()[:12]


def stamp(body: str) -> str:
    """Añade la marca de archivo generado."""
    return f"# {_MARK} [{_digest(body)}]. Si lo editas, se respetarán tus cambios.\n{body}"


def is_generated(text: str) -> bool:
    """True si el archivo lo generó este programa y nadie lo ha editado."""
    match = _MARK_RE.match(text)
    return bool(match) and _digest(text[match.end() :]) == match.group(1)


def safe_name(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-_") or "app"


def generate(plan) -> Dict[str, str]:
    """{ruta relativa: contenido} de los archivos que faltan o que se pueden actualizar."""
    result: Dict[str, str] = dict(required_manifests(plan))
    native = [c for c in plan.components if c.is_native]
    if native:
        result["Makefile"] = stamp(makefile(plan, native))
        result["CMakeLists.txt"] = stamp(cmakelists(plan, native))
        modules = [c for c in native if c.kind == "python_module"]
        if modules:
            result["setup.py"] = stamp(setup_py(plan, modules))
            requires = ["setuptools>=64"]
            if any(_uses_pybind11(plan, c) for c in modules):
                requires.append("pybind11>=2.10")
            result["pyproject.toml"] = stamp(
                f"[build-system]\nrequires = {json.dumps(requires)}\n"
                'build-backend = "setuptools.build_meta"\n'
            )
    for component in plan.components:
        if component.kind in ("python_app", "python_library"):
            text = requirements(plan, component)
            if text and not _declares_python_dependencies(plan, component.root):
                result[posixpath.normpath(f"{component.root}/requirements.txt")] = stamp(text)
    result[".gitignore"] = gitignore({c.language for c in plan.components})

    def writable(rel: str) -> bool:
        path = os.path.join(plan.root, *rel.split("/"))
        if not os.path.exists(path):
            return True
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            current = f.read()
        return is_generated(current) and current != result[rel]

    return {rel: text for rel, text in result.items() if writable(rel)}


def required_manifests(plan) -> Dict[str, str]:
    """Archivos sin los que la herramienta del lenguaje no puede compilar (Cargo.toml...)."""
    result = {}
    for rel, component_name in plan.needed_files.items():
        component = next((c for c in plan.components if c.name == component_name), None)
        if component is None or os.path.exists(os.path.join(plan.root, *rel.split("/"))):
            continue
        writer = _MANIFESTS.get(os.path.basename(rel)) or (
            csproj if rel.endswith(".csproj") else None
        )
        if writer:
            result[rel] = writer(plan, component)
    return result


# ── C / C++ ──


def _uses_pybind11(plan, component: Component) -> bool:
    return any("pybind11/" in plan.files[s].text for s in component.sources if s in plan.files)


def native_order(components: List[Component]) -> List[Component]:
    by_name = {c.name: c for c in components}
    order = topological_order(by_name, {c.name: c.depends_on for c in components})
    return [by_name[name] for name in order]


def _make_quote(value: str) -> str:
    return value.replace("$", "$$").replace(" ", "\\ ")


def makefile(plan, components: List[Component]) -> str:
    components = native_order(components)
    by_name = {c.name: c for c in components}
    lines = [
        "CC ?= cc",
        "CXX ?= c++",
        "AR ?= ar",
        "PYTHON ?= python3",
        "OPT ?= -O2",
        f"OUT := {plan.output_dir}",
        "OBJ := build/make",
        "",
    ]
    outputs = {}
    for c in components:
        filename = {
            "executable": c.name,
            "static_library": f"lib{c.name}.a",
            "shared_library": f"lib{c.name}.so",
            "python_module": f"{c.name}$(PY_SUFFIX)",
        }[c.kind]
        outputs[c.name] = _make_quote(c.output) if c.output else f"$(OUT)/{filename}"
    if any(c.kind == "python_module" for c in components):
        lines += [
            'PY_SUFFIX := $(shell $(PYTHON) -c "import sysconfig;'
            "print(sysconfig.get_config_var('EXT_SUFFIX'))\")",
            'PY_FLAGS := $(shell $(PYTHON) -c "import sysconfig;'
            "print('-I'+sysconfig.get_paths()['include'])\")",
        ]
        if any(_uses_pybind11(plan, c) for c in components):
            lines.append("PY_FLAGS += $(shell $(PYTHON) -m pybind11 --includes)")
        lines.append("")
    lines += [
        ".PHONY: all clean",
        "all: " + " ".join(outputs[c.name] for c in components),
        "",
    ]
    shared_needed = {d for c in components if c.kind != "executable" for d in c.depends_on}
    for c in components:
        var = re.sub(r"\W", "_", c.name)
        pic = (
            " -fPIC"
            if c.kind in ("shared_library", "python_module") or c.name in shared_needed
            else ""
        )
        python = " $(PY_FLAGS)" if c.kind == "python_module" else ""
        includes = "".join(f" -I{shlex.quote(d)}" for d in c.include_dirs)
        objects = [f"$(OBJ)/{c.name}/{_make_quote(s)}.o" for s in c.sources]
        lines.append(f"# {c.name} ({c.kind})")
        lines.append(f"{var}_OBJS := " + " \\\n  ".join(objects))
        for source, obj in zip(c.sources, objects):
            is_c = source.endswith(".c")
            compiler, user = ("$(CC)", "$(CFLAGS)") if is_c else ("$(CXX)", "$(CXXFLAGS)")
            flags = " ".join(c.cflags if is_c else c.cxxflags)
            lines += [
                f"{obj}: {_make_quote(source)}",
                "\t@mkdir -p $(@D)",
                f"\t{compiler} $(OPT) {flags}{pic}{includes}{python} $(CPPFLAGS) {user}"
                " -MMD -MP -c $< -o $@",
            ]
        deps = [by_name[d] for d in link_order(c, by_name)]
        dep_outputs = " ".join(outputs[d.name] for d in deps)
        lines.append(f"{outputs[c.name]}: $({var}_OBJS) {dep_outputs}".rstrip())
        lines.append("\t@mkdir -p $(@D)")
        if c.kind == "static_library":
            lines += ["\trm -f $@", f"\t$(AR) rcs $@ $({var}_OBJS)"]
        else:
            linker = "$(CXX)" if any(x.language == "c++" for x in [c, *deps]) else "$(CC)"
            shared = " -shared" if c.kind != "executable" else ""
            libs = " ".join(_merge_flags([c, *deps]))
            lines.append(f"\t{linker}{shared} $(LDFLAGS) $^ -o $@ {libs} $(LDLIBS)".rstrip())
        lines += [f"-include $({var}_OBJS:.o=.d)", ""]
    lines += ["clean:", "\trm -rf $(OBJ) " + " ".join(outputs.values()), ""]
    return "\n".join(lines)


def link_order(component: Component, by_name: Dict[str, Component]) -> List[str]:
    """Librerías en orden de enlace: cada una antes que las que ella necesita."""
    graph = {name: c.depends_on for name, c in by_name.items()}
    order = topological_order(component.depends_on, graph)
    seen, pending = set(order), list(order)
    while pending:
        for dep in graph.get(pending.pop(), ()):
            if dep in by_name and dep not in seen:
                seen.add(dep)
                pending.append(dep)
    order = topological_order(sorted(seen), graph)
    return [
        n
        for n in reversed(order)
        if n in by_name and by_name[n].kind in ("static_library", "shared_library")
    ]


def _merge_flags(components: Iterable[Component]) -> List[str]:
    return list(dict.fromkeys(flag for c in components for flag in c.ldflags))


def cmakelists(plan, components: List[Component]) -> str:
    components = native_order(components)
    by_name = {c.name: c for c in components}
    languages = ["C"] if any(s.endswith(".c") for c in components for s in c.sources) else []
    if any(c.language == "c++" for c in components):
        languages.append("CXX")
    lines = [
        "cmake_minimum_required(VERSION 3.18)",
        f"project({re.sub(r'[^A-Za-z0-9_-]', '_', plan.name)} LANGUAGES {' '.join(languages)})",
        "",
        "if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)",
        "  set(CMAKE_BUILD_TYPE Release)",
        "endif()",
        "",
    ]
    flags = {f for c in components for f in c.ldflags + c.cflags + c.cxxflags}
    if "-pthread" in flags:
        lines.append("find_package(Threads REQUIRED)")
    if "-fopenmp" in flags:
        lines.append("find_package(OpenMP REQUIRED)")
    modules = [c for c in components if c.kind == "python_module"]
    if modules:
        lines.append("find_package(Python COMPONENTS Interpreter Development.Module REQUIRED)")
        if any(_uses_pybind11(plan, c) for c in modules):
            lines += [
                'execute_process(COMMAND "${Python_EXECUTABLE}" -m pybind11 --cmakedir',
                "  OUTPUT_VARIABLE pybind11_DIR OUTPUT_STRIP_TRAILING_WHITESPACE)",
                "find_package(pybind11 CONFIG REQUIRED)",
            ]
    shared_needed = {d for c in components if c.kind != "executable" for d in c.depends_on}
    for c in components:
        name = re.sub(r"[^A-Za-z0-9_.+-]", "_", c.name)
        sources = "".join(f'\n  "{s}"' for s in c.sources)
        head = {
            "executable": f"add_executable({name}",
            "static_library": f"add_library({name} STATIC",
            "shared_library": f"add_library({name} SHARED",
            "python_module": (
                f"pybind11_add_module({name}"
                if _uses_pybind11(plan, c)
                else f"Python_add_library({name} MODULE WITH_SOABI"
            ),
        }[c.kind]
        lines += ["", f"{head}{sources})"]
        standard = next((f for f in c.cxxflags if f.startswith("-std=")), "")
        if standard:
            lines.append(f"target_compile_features({name} PRIVATE cxx_std_{standard[-2:]})")
        if any(s.endswith(".c") for s in c.sources):
            lines.append(f"set_target_properties({name} PROPERTIES C_STANDARD 11)")
        if c.include_dirs:
            dirs = " ".join(f'"{d}"' for d in c.include_dirs)
            lines.append(f"target_include_directories({name} PRIVATE {dirs})")
        options = [
            f
            for f in dict.fromkeys(c.cflags + c.cxxflags)
            if not f.startswith("-std=") and f not in ("-pthread", "-fopenmp")
        ]
        if options:
            lines.append(f"target_compile_options({name} PRIVATE {' '.join(options)})")
        libraries = [d for d in c.depends_on if d in by_name]
        for flag in c.ldflags:
            if flag == "-pthread":
                libraries.append("Threads::Threads")
            elif flag == "-fopenmp":
                libraries.append("OpenMP::OpenMP_" + ("CXX" if c.language == "c++" else "C"))
            else:
                libraries.append(flag[2:] if flag.startswith("-l") else flag)
        if libraries:
            scope = "PUBLIC" if c.kind == "static_library" else "PRIVATE"
            lines.append(f"target_link_libraries({name} {scope} {' '.join(libraries)})")
        if c.name in shared_needed:
            lines.append(f"set_target_properties({name} PROPERTIES POSITION_INDEPENDENT_CODE ON)")
    return "\n".join(lines) + "\n"


# ── Python ──


def setup_py(plan, modules: List[Component]) -> str:
    uses_pybind = any(_uses_pybind11(plan, c) for c in modules)
    by_name = {c.name: c for c in plan.components}
    blocks = []
    for c in modules:
        # setuptools compila las librerías compartidas del proyecto dentro del módulo
        members = [c] + [by_name[d] for d in link_order(c, by_name)]
        sources = sorted({s for m in members for s in m.sources})
        includes = list(dict.fromkeys(d for m in members for d in m.include_dirs))
        flags = list(dict.fromkeys(f for m in members for f in (m.cxxflags or m.cflags)))
        if any(s.endswith(".c") for s in sources) and any(not s.endswith(".c") for s in sources):
            flags = [f for f in flags if not f.startswith("-std=")]
        include_code = json.dumps(includes)
        if _uses_pybind11(plan, c):
            include_code += " + [pybind11.get_include()]"
        name = c.name
        if c.output and "/" in c.output:
            folder = posixpath.dirname(c.output)
            if f"{folder}/__init__.py" in plan.files:
                name = folder.replace("/", ".") + "." + c.name
        blocks.append(
            f"    Extension(\n        {json.dumps(name)},\n"
            f"        sources={json.dumps(sources)},\n"
            f"        include_dirs={include_code},\n"
            f"        extra_compile_args={json.dumps(flags + ['-O2'])},\n"
            f"        extra_link_args={json.dumps(_merge_flags(members))},\n"
            f"        language={json.dumps('c++' if c.language == 'c++' else 'c')},\n    ),"
        )
    imports = "import pybind11\n" if uses_pybind else ""
    return (
        f"{imports}from setuptools import Extension, find_packages, setup\n\n"
        "ext_modules = [\n" + "\n".join(blocks) + "\n]\n\n"
        f'setup(\n    name={json.dumps(safe_name(plan.name))},\n    version="0.1.0",\n'
        "    packages=find_packages(),\n    ext_modules=ext_modules,\n)\n"
    )


def _declares_python_dependencies(plan, root: str) -> bool:
    for name in ("pyproject.toml", "setup.py", "setup.cfg", "Pipfile"):
        file = plan.files.get(posixpath.normpath(f"{root}/{name}"))
        if file and not is_generated(file.text):
            if name != "pyproject.toml" or re.search(
                r"^\[(project|tool\.poetry)\]", file.text, re.M
            ):
                return True
    return False


def requirements(plan, component: Component) -> str:
    local = {c.name for c in plan.components}
    needed, optional = python_dependencies(
        plan.component_files(component), project_python(plan.root), local
    )
    lines = [f"{name}>={version}" if version else name for name, version in needed.items()]
    lines += [f"# opcional: {name}" for name in optional]
    return "\n".join(lines) + "\n" if needed else ""


# ── Archivos imprescindibles de otros lenguajes ──


def cargo_toml(plan, component: Component) -> str:
    files = [f for f in plan.component_files(component) if f.language == "rust"]
    code = "\n".join(f.text for f in files)
    prefix = "" if component.root == "." else component.root + "/"
    lines = [
        "[package]",
        f'name = "{safe_name(component.name)}"',
        'version = "0.1.0"',
        'edition = "2021"',
        "",
    ]
    main = component.sources[0][len(prefix) :]
    if main not in ("src/main.rs", "src/lib.rs"):
        is_binary = bool(re.search(r"\bfn\s+main\s*\(", plan.files[component.sources[0]].text))
        header = "[[bin]]" if is_binary else "[lib]"
        target_name = safe_name(component.name)
        if not is_binary:
            target_name = target_name.replace("-", "_")
        lines += [header, f'name = "{target_name}"', f'path = "{main}"', ""]
    lines.append("[dependencies]")
    for crate in sorted(rust_dependencies(files)):
        name = crate if crate in _RUST_UNDERSCORE else crate.replace("_", "-")
        features = []
        if crate == "serde" and re.search(r"\b(De)?[Ss]erialize\b", code):
            features = ["derive"]
        elif crate == "tokio":
            features = ["full"]
        elif crate == "clap" and re.search(r"derive\([^)]*(Parser|Subcommand|Args)", code):
            features = ["derive"]
        elif crate == "reqwest":
            features = (["blocking"] if "reqwest::blocking" in code else []) + ["json"]
        elif crate == "uuid":
            features = ["v4"]
        if features:
            lines.append(f'{name} = {{ version = "*", features = {json.dumps(features)} }}')
        else:
            lines.append(f'{name} = "*"')
    return "\n".join(lines) + "\n"


def go_mod(plan, component: Component) -> str:
    version = "1.21"
    if shutil.which("go"):
        result = subprocess.run(["go", "env", "GOVERSION"], capture_output=True, text=True)
        match = re.search(r"go(\d+\.\d+)", result.stdout)
        version = match.group(1) if match else version
    module = go_module(plan.component_files(component), component.root)
    if not module:
        module = safe_name(component.name)
        if module in ("go", "cmd", "std", "main", "toolchain"):
            module += "-app"  # nombres reservados por Go
    return f"module {module}\n\ngo {version}\n"


def package_json(plan, component: Component) -> str:
    files = plan.component_files(component)
    used, dev = js_dependencies(files)
    typescript = any(f.language == "typescript" for f in files)
    data = {"name": safe_name(component.name), "version": "0.1.0", "private": True}
    if typescript:
        data["scripts"] = {"build": "tsc -p ."}
        dev |= {"typescript", "@types/node"}
        if used & {"react", "react-dom"}:
            dev |= {"@types/react", "@types/react-dom"}
    elif any(
        f.ext == ".js" and re.search(r"^\s*(import\s.+from\s|export\s)", f.text, re.M)
        for f in files
    ):
        data["type"] = "module"
    if used:
        data["dependencies"] = {name: "latest" for name in sorted(used)}
    if dev:
        data["devDependencies"] = {name: "latest" for name in sorted(dev)}
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def tsconfig_json(plan, component: Component) -> str:
    prefix = "" if component.root == "." else component.root + "/"
    sources = [
        f.rel[len(prefix) :]
        for f in plan.component_files(component)
        if f.language == "typescript" and not is_secondary(f.rel)
    ]
    in_src = bool(sources) and all(is_under(s, "src") for s in sources)
    options = {
        "target": "es2022",
        "module": "nodenext",
        "moduleResolution": "nodenext",
        "rootDir": "src" if in_src else ".",
        "outDir": "dist",
        "strict": False,
        "esModuleInterop": True,
        "skipLibCheck": True,
        "types": ["node"],
    }
    if any(s.endswith(".tsx") for s in sources):
        options["jsx"] = "react-jsx"
    data = {
        "compilerOptions": options,
        "include": ["src"] if in_src else ["**/*.ts", "**/*.tsx"],
        "exclude": ["node_modules", "dist", "build", "**/*.test.ts", "**/*.spec.ts"],
    }
    return json.dumps(data, indent=2) + "\n"


def java_main_class(files) -> str:
    for f in files:
        if re.search(r"\bstatic\s+(?:final\s+)?void\s+main\s*\(", f.text):
            package = re.search(r"^\s*package\s+([\w.]+)\s*;", f.text, re.M)
            return f"{package.group(1)}.{f.stem}" if package else f.stem
    return ""


def maven_dependencies(names: Iterable[str]) -> Tuple[List[Tuple[str, str, str]], List[str]]:
    """(dependencias conocidas, paquetes que no se sabe de qué librería son)."""
    known, unknown = [], []
    for name in sorted(names):
        match = next((v for k, v in _MAVEN.items() if name == k or name.startswith(k + ".")), None)
        if match is None:
            unknown.append(name)
        elif match not in known:
            known.append(match)
    return known, unknown


def pom_xml(plan, component: Component) -> str:
    from .dependencies import java_dependencies

    files = plan.component_files(component)
    main_class = java_main_class([f for f in files if f.language == "java"])
    prefix = "" if component.root == "." else component.root + "/"
    folder = "src/main/java"
    if not all(is_under(s[len(prefix) :], folder) for s in component.sources):
        in_src = all(is_under(s[len(prefix) :], "src") for s in component.sources)
        folder = "src" if in_src else "."
    known, _ = maven_dependencies(java_dependencies(files))
    dependencies = "".join(
        f"    <dependency>\n      <groupId>{g}</groupId>\n      <artifactId>{a}</artifactId>\n"
        f"      <version>{v}</version>\n    </dependency>\n"
        for g, a, v in known
    )
    plugin = ""
    if main_class:
        plugin = f"""    <plugins>
      <plugin>
        <groupId>org.apache.maven.plugins</groupId>
        <artifactId>maven-jar-plugin</artifactId>
        <configuration>
          <archive><manifest><mainClass>{main_class}</mainClass></manifest></archive>
        </configuration>
      </plugin>
    </plugins>
"""
    name = safe_name(component.name)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>local.{name.replace("-", "_")}</groupId>
  <artifactId>{name}</artifactId>
  <version>0.1.0</version>
  <packaging>jar</packaging>
  <properties>
    <maven.compiler.source>17</maven.compiler.source>
    <maven.compiler.target>17</maven.compiler.target>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>
  <dependencies>
{dependencies}  </dependencies>
  <build>
    <sourceDirectory>{folder}</sourceDirectory>
{plugin}  </build>
</project>
"""


def csproj(plan, component: Component) -> str:
    version = "8.0"
    if shutil.which("dotnet"):
        result = subprocess.run(["dotnet", "--version"], capture_output=True, text=True)
        match = re.match(r"(\d+\.\d+)", result.stdout)
        version = match.group(1) if match else version
    code = "\n".join(f.text for f in plan.component_files(component) if f.language == "csharp")
    is_app = re.search(r"\bstatic\s+(async\s+)?\w+\s+Main\s*\(", code) or "namespace" not in code
    return f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>{"Exe" if is_app else "Library"}</OutputType>
    <TargetFramework>net{version}</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>disable</Nullable>
  </PropertyGroup>
</Project>
"""


_MANIFESTS = {
    "Cargo.toml": cargo_toml,
    "go.mod": go_mod,
    "package.json": package_json,
    "tsconfig.json": tsconfig_json,
    "pom.xml": pom_xml,
}


def gitignore(languages: Iterable[str]) -> str:
    entries = ["build/", "dist/"]
    languages = set(languages)
    if languages & {"c", "c++"}:
        entries += ["*.o", "*.a", "*.so", "*.dll", "*.dylib", "*.exe"]
    if "python" in languages:
        entries += ["__pycache__/", "*.py[cod]", ".venv/", "venv/", "*.egg-info/"]
    if "rust" in languages or "java" in languages:
        entries.append("target/")
    if languages & {"javascript", "typescript"}:
        entries.append("node_modules/")
    if "csharp" in languages:
        entries += ["bin/", "obj/"]
    return "\n".join(entries) + "\n"
