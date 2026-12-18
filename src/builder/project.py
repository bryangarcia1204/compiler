# src/builder/project.py
"""
Une el análisis con .compilador: lo detectado se actualiza solo y lo que el usuario cambió
a mano se conserva.
"""

import hashlib
import json
from dataclasses import replace
from typing import Dict, List, Optional, Tuple

from ..config.compilador_config import CompiladorConfig
from ..utils import logger
from .model import BuildPlanError, Component, topological_order
from .planner import ProjectPlan, analyze

log = logger.Logger()

CONFIG_VERSION = 2

# Claves que versiones anteriores escribían y que no servían para compilar
_OBSOLETE_KEYS = (
    "main_files",
    "evidence",
    "score_breakdown",
    "suggested_config_files",
    "suggested_build_architecture",
    "build_plan",
    "cross_compilation",
    "tools",
    "analyzer",
)
# Comandos fijos por lenguaje que escribía el orquestador antiguo
_OLD_COMMANDS = {
    "auto",
    "make",
    "cmake",
    "cmake --build .",
    "python setup.py build_ext --inplace",
    "python -m build",
    "npm install",
    "npm run build",
    "npx electron-builder",
    "electron-builder",
    "cargo build --release",
    "cargo build",
    "go build",
    "mvn compile",
    "emcc -o output.wasm",
    "",
}


def _fingerprint(component: Component) -> str:
    data = {k: v for k, v in component.to_dict().items() if k != "auto"}
    text = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _migrate(config: CompiladorConfig):
    """Pasa un .compilador antiguo al formato actual sin perder lo escrito a mano."""
    try:
        if float(config.get("version", 1)) >= CONFIG_VERSION:
            return
    except (TypeError, ValueError):
        pass
    for key in _OBSOLETE_KEYS:
        config.config.pop(key, None)
    targets = [t for t in config.get("targets", []) or [] if isinstance(t, dict)]
    for target in targets:
        steps = [
            s
            for s in target.get("steps") or []
            if isinstance(s, dict)
            and str(s.get("command") or "").replace("-c mingw32", "").strip() not in _OLD_COMMANDS
        ]
        names = {str(s["name"]) for s in steps if s.get("name")}
        for step in steps:
            step["depends_on"] = [d for d in step.get("depends_on") or [] if d in names]
            if not step["depends_on"]:
                del step["depends_on"]
        target["steps"] = steps
        if not steps:
            target["components"] = "all"
    config.config["targets"] = targets or [{"name": "default", "components": "all", "steps": []}]
    config.set("version", CONFIG_VERSION)


def merge_components(
    detected: List[Component], saved: List[Dict], generated: Dict[str, str]
) -> Tuple[List[Component], Dict[str, str]]:
    """
    Combina lo detectado con lo guardado.

    `generated` guarda la huella de cada componente tal como lo escribió el programa: si lo
    guardado ya no coincide, lo cambió el usuario y manda su versión.
    """
    users: Dict[str, Component] = {}
    saved_names = set()
    for data in saved:
        if not isinstance(data, dict):
            raise BuildPlanError(f"Componente no válido en .compilador: {data!r}")
        component = Component.from_dict(data)
        saved_names.add(component.name)
        if not component.auto or generated.get(component.name) != _fingerprint(component):
            users[component.name] = replace(component, auto=False)

    result: List[Component] = []
    marks: Dict[str, str] = {}
    for component in detected:
        mark = _fingerprint(component)
        if component.name in users:
            result.append(users.pop(component.name))
            marks[component.name] = generated.get(component.name, mark)
        elif component.name in generated and component.name not in saved_names:
            marks[component.name] = generated[component.name]  # el usuario lo quitó
        else:
            result.append(component)
            marks[component.name] = mark
    result += users.values()

    # Nadie puede depender de un componente automático que ya no está
    present = {c.name for c in result}
    for component in result:
        if component.auto:
            component.depends_on = [d for d in component.depends_on if d in present]
    by_name = {c.name: c for c in result}
    order = topological_order(by_name, {c.name: c.depends_on for c in result})
    return [by_name[n] for n in order], marks


def sync(
    project_dir: str, config: Optional[CompiladorConfig] = None, save: bool = True
) -> Tuple[ProjectPlan, CompiladorConfig]:
    """Analiza el proyecto y actualiza .compilador. `plan.components` queda ya combinado."""
    config = config or CompiladorConfig(project_dir, auto_create=False)
    if config.load_error:
        raise BuildPlanError(f".compilador no se puede leer: {config.load_error}")
    if not config.config:
        config._create_default()
    _migrate(config)

    plan = analyze(
        project_dir,
        name=config.get("project.name", ""),
        ignore=config.get_ignore_patterns(),
        output_dir=config.get_output_dir(),
    )
    generated = config.get("generated", {})
    plan.components, marks = merge_components(
        plan.components,
        config.get("components", []),
        generated if isinstance(generated, dict) else {},
    )
    present = {c.name for c in plan.components}
    plan.needed_files = {f: c for f, c in plan.needed_files.items() if c in present}

    counts: Dict[str, int] = {}
    for f in plan.files.values():
        if f.language:
            counts[f.language] = counts.get(f.language, 0) + 1
    config.set("languages", sorted(counts, key=lambda name: (-counts[name], name)))
    config.set("dependencies", plan.dependencies)
    config.set("components", [c.to_dict() for c in plan.components])
    config.set("generated", marks)
    if save:
        config.save()
    return plan, config
