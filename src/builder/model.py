# src/builder/model.py
"""Modelo del build: componentes (qué se construye) y pasos (cómo se construye)."""

from dataclasses import dataclass, field, fields
from typing import Any, Dict, Iterable, List, Mapping, Optional

NATIVE_KINDS = ("executable", "static_library", "shared_library", "python_module")


class BuildPlanError(Exception):
    """El proyecto no se puede planificar (por ejemplo, dependencias circulares)."""


@dataclass
class Component:
    """
    Una pieza que se construye: un ejecutable, una librería, un paquete...

    Los de C/C++ (NATIVE_KINDS) se describen con fuentes y opciones; el resto, con los
    comandos de su propia herramienta (cargo, npm, cmake...). Es lo que guarda .compilador.
    """

    name: str
    kind: str
    language: str
    root: str = "."
    sources: List[str] = field(default_factory=list)
    include_dirs: List[str] = field(default_factory=list)
    cflags: List[str] = field(default_factory=list)
    cxxflags: List[str] = field(default_factory=list)
    ldflags: List[str] = field(default_factory=list)
    commands: List[str] = field(default_factory=list)
    output: str = ""
    entry: str = ""  # módulo de Python que arranca la aplicación (si usa imports relativos)
    depends_on: List[str] = field(default_factory=list)
    optional: bool = False  # no se construye salvo que se pida (--all o --only)
    auto: bool = True  # False: el usuario lo editó y no se vuelve a calcular

    @property
    def is_native(self) -> bool:
        return self.kind in NATIVE_KINDS

    def to_dict(self) -> Dict[str, Any]:
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        return {
            k: (list(v) if isinstance(v, list) else v)
            for k, v in data.items()
            if v not in ([], "") or k in ("name", "kind", "language")
            if (k, v) not in (("auto", True), ("optional", False), ("root", "."))
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Component":
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known and v is not None}
        missing = [k for k in ("name", "kind", "language") if not values.get(k)]
        if missing:
            raise BuildPlanError(
                f"Componente de .compilador sin {', '.join(missing)}: {data.get('name', data)}"
            )
        return cls(**values)


@dataclass
class BuildStep:
    """Un comando del build, con lo que lee, lo que genera y los pasos que necesita antes."""

    name: str
    description: str
    command: List[str]
    cwd: Optional[str] = None
    depends_on: List[str] = field(default_factory=list)
    inputs: List[str] = field(default_factory=list)  # vacío: se ejecuta siempre
    outputs: List[str] = field(default_factory=list)
    depfile: str = ""  # cabeceras reales que leyó el compilador (gcc -MMD)
    component: str = ""
    language: str = ""
    heavy: bool = False  # usa todos los núcleos por sí mismo: no lanzar varios a la vez
    files: Dict[str, str] = field(default_factory=dict)  # archivos auxiliares que crear antes
    fallback: List[str] = field(default_factory=list)  # si falla, probar con este comando
    env: Dict[str, str] = field(default_factory=dict)  # variables solo para este paso
    fresh_output: bool = False  # borrar la salida antes (ar añade a lo que ya hubiera)


def topological_order(nodes: Iterable[str], depends_on: Mapping[str, Iterable[str]]) -> List[str]:
    """
    Ordena para que cada nodo vaya después de sus dependencias, respetando el orden de
    entrada cuando da igual. Lanza BuildPlanError indicando el ciclo si lo hay.
    """
    nodes = list(nodes)
    known = set(nodes)
    done: Dict[str, bool] = {}  # False: en proceso, True: terminado
    order: List[str] = []

    for start in nodes:
        if start in done:
            continue
        done[start] = False
        stack = [(start, iter([d for d in depends_on.get(start, ()) if d in known]))]
        while stack:
            node, pending = stack[-1]
            dep = next(pending, None)
            if dep is None:
                stack.pop()
                done[node] = True
                order.append(node)
            elif dep not in done:
                done[dep] = False
                stack.append((dep, iter([d for d in depends_on.get(dep, ()) if d in known])))
            elif not done[dep]:
                path = [n for n, _ in stack]
                cycle = path[path.index(dep) :] + [dep]
                raise BuildPlanError("Dependencia circular: " + " → ".join(cycle))
    return order
