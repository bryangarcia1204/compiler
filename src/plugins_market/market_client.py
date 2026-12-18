# src/plugins_market/market_client.py
"""
Cliente para comunicarse con el marketplace de plugins.
"""

import hashlib
import http.client
import json
import urllib.error
import urllib.request
from typing import Dict, List, Optional

from ..utils import logger

log = logger.Logger()


class MarketClient:
    """Cliente del marketplace de plugins."""

    # URL del repositorio oficial (puede ser local o remoto)
    DEFAULT_REPO_URL = "https://raw.githubusercontent.com/bryangarcia1204/compiler-plugins/main/data/plugins_registry.json"
    LOCAL_REPO_FILE = "plugins_repo.json"

    def __init__(self, repo_url: Optional[str] = None):
        self.repo_url = repo_url or self.DEFAULT_REPO_URL
        self._cache: Optional[Dict] = None

    def _load_repo(self) -> Dict:
        """Carga el repositorio de plugins."""
        if self._cache is not None:
            return self._cache

        # Intentar desde URL
        try:
            with urllib.request.urlopen(self.repo_url, timeout=5) as response:
                data = response.read().decode("utf-8")
                self._cache = json.loads(data)
                return self._cache
        except (OSError, ValueError, http.client.HTTPException) as e:  # red, timeout o JSON
            url_error = str(e)
            log.debug(f"[MarketClient] No se pudo cargar desde URL: {e}")

        # Fallback: intentar archivo local
        try:
            with open(self.LOCAL_REPO_FILE, "r", encoding="utf-8") as f:
                self._cache = json.load(f)
                return self._cache
        except FileNotFoundError:
            local_error = f"no existe {self.LOCAL_REPO_FILE}"
        except (OSError, ValueError) as e:
            local_error = str(e)

        # Sin catálogo: el mercado sale vacío, así que hay que decir por qué
        log.warning(
            f"[MarketClient] No hay catálogo de plugins. URL ({self.repo_url}): {url_error}. "
            f"Archivo local: {local_error}"
        )
        self._cache = {"plugins": []}
        return self._cache

    def list_plugins(self) -> List[Dict]:
        """Lista todos los plugins disponibles."""
        repo = self._load_repo()
        return repo.get("plugins", [])

    def get_plugin_info(self, plugin_id: str, version: Optional[str] = None) -> Optional[Dict]:
        """Obtiene información de un plugin específico."""
        plugins = self.list_plugins()
        for plugin in plugins:
            if plugin.get("id") == plugin_id:
                if version:
                    # Buscar versión específica
                    for v in plugin.get("versions", []):
                        if v.get("version") == version:
                            return {**plugin, **v}
                # Si no se pide versión, devolver la última
                versions = plugin.get("versions", [])
                if versions:
                    return {**plugin, **versions[-1]}
                return plugin
        return None

    def get_latest_version(self, plugin_id: str) -> Optional[str]:
        """Obtiene la última versión de un plugin."""
        info = self.get_plugin_info(plugin_id)
        if info:
            return info.get("version")
        return None

    def download_plugin(self, plugin_id: str, version: Optional[str] = None) -> Optional[str]:
        """Descarga el código fuente de un plugin."""
        info = self.get_plugin_info(plugin_id, version)
        if not info:
            return None

        # Intentar descargar desde la URL del plugin
        content = None
        download_url = info.get("download_url")
        if download_url:
            if not download_url.lower().startswith("https://"):
                log.error(f"[MarketClient] {plugin_id}: solo se permiten descargas por HTTPS")
                return None
            try:
                with urllib.request.urlopen(download_url, timeout=10) as response:
                    content = response.read().decode("utf-8")
            except (OSError, ValueError, http.client.HTTPException) as e:
                log.error(f"[MarketClient] Error descargando {plugin_id}: {e}")

        # Fallback: usar el contenido embebido
        if content is None:
            content = info.get("content")
        if content is None or not self._verify_hash(plugin_id, content, info.get("sha256")):
            return None
        return content

    @staticmethod
    def _verify_hash(plugin_id: str, content: str, expected: Optional[str]) -> bool:
        """Comprueba el SHA-256 publicado en el registro del marketplace."""
        if not expected:
            log.warning(
                f"[MarketClient] {plugin_id} no publica 'sha256': no se puede verificar su código"
            )
            return True
        actual = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if actual != expected.lower():
            log.error(f"[MarketClient] El SHA-256 de {plugin_id} no coincide. No se instala.")
            return False
        return True

    def refresh(self) -> None:
        """Fuerza la recarga del repositorio."""
        self._cache = None
        self._load_repo()
