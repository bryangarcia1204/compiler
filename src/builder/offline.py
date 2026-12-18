# src/builder/offline.py
"""
Compilar sin internet: cada herramienta usa lo que ya tiene descargado y, si falta algo, se
explica cómo traerlo desde otro equipo.
"""

import os
import re
from typing import Dict, List, Tuple

from .model import BuildStep

_NETWORK_ERROR = re.compile(
    r"could not resolve|couldn't resolve|name resolution|resoluci[oó]n (del|de) nombre|getaddrinfo|"
    r"ENOTFOUND|EAI_AGAIN|ENETUNREACH|ETIMEDOUT|ECONNREFUSED|EADDRNOTAVAIL|(could not|failed to) connect to|no such host|unknown ?host|"
    r"network is unreachable|la red es inaccesible|no route to host|connection timed out|"
    r"failed to (lookup|establish a new connection)|NU1301",
    re.IGNORECASE,
)

# Herramienta -> cómo llevar sus descargas a un equipo sin internet
_BRING = {
    "cargo": "ejecuta 'cargo vendor' y copia la carpeta vendor/ y lo que imprime en .cargo/config.toml",
    "go": "ejecuta 'go mod vendor' y copia la carpeta vendor/",
    "npm": "ejecuta 'npm ci' y copia node_modules/ (mismo sistema y arquitectura)",
    "pnpm": "ejecuta 'pnpm install' y copia el almacén que indica 'pnpm store path'",
    "yarn": "ejecuta 'yarn install' y copia la caché que indica 'yarn cache dir'",
    "bun": "ejecuta 'bun install' y copia node_modules/ (mismo sistema y arquitectura)",
    "mvn": "ejecuta 'mvn dependency:go-offline' y copia ~/.m2/repository",
    "gradle": "compila una vez y copia ~/.gradle (caches/ y wrapper/)",
    "dotnet": "ejecuta 'dotnet restore' y copia ~/.nuget/packages",
    "composer": "ejecuta 'composer install' y copia la carpeta vendor/",
    "pip": "ejecuta 'pip download -d paquetes ...' y aquí 'pip install --no-index --find-links paquetes ...'",
    "cmake": "descarga los proyectos que pide FetchContent y añade -DFETCHCONTENT_SOURCE_DIR_<NOMBRE>=ruta"
    " a 'commands' en .compilador",
}


def tool_of(command: List[str]) -> str:
    """Nombre de la herramienta de un comando, también si va con un lanzador (sh ./gradlew)."""
    if "pip" in command[1:4]:
        return "pip"
    names = [re.sub(r"\.(exe|cmd|bat)$", "", os.path.basename(c).lower()) for c in command[:2]]
    name = names[1] if names[0] == "sh" and len(names) > 1 else names[0]
    return {"mvnw": "mvn", "gradlew": "gradle"}.get(name, name)


def is_network_error(output: str) -> bool:
    return bool(_NETWORK_ERROR.search(output))


def offline_variant(step: BuildStep) -> Tuple[List[str], Dict[str, str]]:
    """El mismo comando (y variables) usando solo lo que ya está descargado."""
    command = list(step.command)
    tool = tool_of(command)
    folder = step.cwd or "."
    if tool == "cargo":
        return command, {"CARGO_NET_OFFLINE": "true"}
    if tool == "go":
        return command, {"GOPROXY": "off", "GOSUMDB": "off", "GOTOOLCHAIN": "local"}
    if tool == "composer":
        return command, {"COMPOSER_DISABLE_NETWORK": "1"}
    if tool == "npm":
        if command[1:2] == ["ci"] and os.path.isdir(os.path.join(folder, "node_modules")):
            # 'npm ci' borra node_modules antes de saber si podrá rehacerla
            command[1:2] = ["install", "--no-save"]
        return command, {"npm_config_offline": "true"}
    if tool == "pnpm" and command[1:2] == ["install"]:
        return [*command, "--offline"], {}
    if tool == "yarn" and command[1:2] == ["install"]:
        classic = False
        lock = os.path.join(folder, "yarn.lock")
        if os.path.isfile(lock):
            with open(lock, "r", encoding="utf-8", errors="replace") as f:
                classic = "yarn lockfile v1" in f.read(300)
        return ([*command, "--offline"], {}) if classic else (command, {"YARN_ENABLE_NETWORK": "0"})
    if tool in ("mvn", "gradle"):
        return [*command, "-o" if tool == "mvn" else "--offline"], {}
    if tool == "pip":
        extra = ["--no-build-isolation"] if "wheel" in command else []
        return [*command, *extra], {"PIP_NO_INDEX": "1"}
    if tool == "cmake" and "-B" in command:
        build = command[command.index("-B") + 1]
        if os.path.isdir(os.path.join(build, "_deps")):
            return [*command, "-DFETCHCONTENT_FULLY_DISCONNECTED=ON"], {}
    return command, {}


def offline_hint(step: BuildStep) -> str:
    """Cómo conseguir lo que falta cuando ni la caché local basta."""
    way = _BRING.get(tool_of(step.command))
    if not way:
        return "Este paso necesita internet y no se ha podido conectar."
    return f"Sin internet y sin todo lo necesario en este equipo. En otro con conexión, {way}."
