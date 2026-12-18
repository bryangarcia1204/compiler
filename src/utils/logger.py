import logging
import os
import sys
import tempfile
from datetime import datetime


class _SafeStreamHandler(logging.StreamHandler):
    """
    Consola que no falla con caracteres que su codificación no tiene (en Windows con la
    salida redirigida suele ser cp1252 y los mensajes llevan tildes y emojis).
    """

    def emit(self, record):
        try:
            msg = self.format(record) + self.terminator
            try:
                self.stream.write(msg)
            except UnicodeEncodeError:
                encoding = getattr(self.stream, "encoding", None) or "ascii"
                self.stream.write(msg.encode(encoding, "backslashreplace").decode(encoding))
            self.flush()
        except RecursionError:
            raise
        except Exception:
            self.handleError(record)


def _log_dir() -> str:
    """Carpeta de registros; si la del usuario no se puede crear, una temporal."""
    preferred = os.path.join(os.path.expanduser("~"), ".compilador_app", "logs")
    for folder in (preferred, os.path.join(tempfile.gettempdir(), "compilador_app", "logs")):
        try:
            os.makedirs(folder, exist_ok=True)
            return folder
        except OSError:
            continue
    return ""


class Logger:
    """Gestor de logs de la aplicación."""

    _instance = None
    _initialized = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if not self._initialized:
            self._initialized = True
            # Configurar logging
            self.logger = logging.getLogger("CompiladorApp")
            self.logger.setLevel(logging.DEBUG)

            formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")

            # Archivo: si no se puede escribir en ningún sitio, el programa sigue sin él
            log_dir = _log_dir()
            if log_dir:
                log_file = os.path.join(log_dir, f'app_{datetime.now().strftime("%Y%m%d")}.log')
                try:
                    file_handler = logging.FileHandler(log_file, encoding="utf-8")
                except OSError:
                    file_handler = None
                if file_handler:
                    file_handler.setLevel(logging.DEBUG)
                    file_handler.setFormatter(formatter)
                    self.logger.addHandler(file_handler)

            # Consola (en el ejecutable con ventana de PyInstaller no hay)
            if sys.stderr is not None:
                console_handler = _SafeStreamHandler(sys.stderr)
                console_handler.setLevel(logging.INFO)
                console_handler.setFormatter(formatter)
                self.logger.addHandler(console_handler)

    def debug(self, msg):
        self.logger.debug(msg)

    def info(self, msg):
        self.logger.info(msg)

    def warning(self, msg):
        self.logger.warning(msg)

    def error(self, msg):
        self.logger.error(msg)

    def critical(self, msg):
        self.logger.critical(msg)
