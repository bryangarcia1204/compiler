# src/compilers/builtin/go.py
import os
from typing import Any, Dict, List, Optional, Tuple

from ...utils.target_manager import TargetManager
from ..base import CompilerStrategy


class GoStrategy(CompilerStrategy):
    @property
    def tool_name(self) -> str:
        return "go"

    @property
    def supported_extensions(self) -> List[str]:
        return [".go"]

    def build_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        output_type: str = "exe",
        release_mode: bool = False,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        extra_args = extra_args or []
        out = output_path or os.path.splitext(file_path)[0]

        # Go compila para otra plataforma con las variables GOOS y GOARCH
        env: Dict[str, str] = {}
        if target != "native":
            target_info = TargetManager.get_target(target)
            if target_info:
                goos_map = {
                    "windows": "windows",
                    "linux": "linux",
                    "macos": "darwin",
                    "freebsd": "freebsd",
                    "android": "android",
                }
                goarch_map = {
                    "x86_64": "amd64",
                    "x86": "386",
                    "arm64": "arm64",
                    "arm": "arm",
                    "riscv64": "riscv64",
                    "wasm32": "wasm",
                }
                os_name = target_info.os.value
                arch_name = target_info.arch.value
                if os_name in goos_map and arch_name in goarch_map:
                    env["GOOS"] = goos_map[os_name]
                    env["GOARCH"] = goarch_map[arch_name]

        cmd = ["go", "build", "-o", out, file_path]
        if release_mode:
            cmd.extend(["-ldflags", "-s -w"])
        if extra_args:
            cmd.extend(extra_args)

        # El contrato (cmd, cwd, post_actions) no lleva entorno: se usa el prefijo "env", que
        # CompilationEngine.prepare_command convierte en variables (también en Windows)
        if env:
            cmd = ["env", *(f"{k}={v}" for k, v in env.items()), *cmd]
        return cmd, None, []

    def build_package_command(
        self,
        file_path: str,
        output_path: Optional[str] = None,
        extra_args: Optional[List[str]] = None,
        target: str = "native",
    ) -> Tuple[List[str], Optional[str], List[Tuple[Any, ...]]]:
        extra_args = extra_args or []
        out = output_path or os.path.splitext(file_path)[0]
        cmd = ["go", "build", "-o", out, file_path]
        if extra_args:
            cmd.extend(extra_args)
        return cmd, None, []

    def generate_config_files(self, project_info: Dict, target: str = "native") -> Dict[str, str]:
        """Genera archivos de configuración para Go."""
        project_name = os.path.basename(project_info.get("project_dir", "mi_proyecto"))
        files = {}
        files["go.mod"] = f"""module {project_name}

go 1.21

require (
    # Añade aquí tus dependencias
)
"""
        files[".gitignore"] = """*.exe
*.test
*.out
vendor/
"""
        return files


STRATEGY_CLASS = GoStrategy
