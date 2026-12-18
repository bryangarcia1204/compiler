# src/ai_client.py
"""
Cliente unificado para servicios de IA.
Soporta: PlataformIA, DeepSeek, OpenAI, Groq, HuggingFace y modelos GGUF locales (Qwen)
"""

import json
import os
import re
from typing import Any, Dict, List, Optional

try:
    import openai
    from openai import OpenAI

    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False


try:
    from llama_cpp import Llama

    LLAMA_CPP_AVAILABLE = True
except ImportError:
    LLAMA_CPP_AVAILABLE = False

from . import logger

log = logger.Logger()

# Sin conexión hay que enterarse en segundos, no a los 10 minutos que espera openai por
# defecto (y con dos reintentos). La respuesta en sí puede tardar: lectura generosa.
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 180.0
MAX_RETRIES = 1


class AIClient:
    """Cliente unificado para servicios de IA."""

    # Configuración por proveedor
    PROVIDERS: Dict[str, Dict[str, Any]] = {
        "plataformia": {
            "base_url": "https://apigateway.avangenio.net",
            "default_model": "agent-xs",
            "api_key_env": "PLATAFORMIA_API_KEY",
            "local": False,
        },
        "deepseek": {
            "base_url": "https://api.deepseek.com/v1",
            "default_model": "deepseek-coder",
            "api_key_env": "DEEPSEEK_API_KEY",
            "local": False,
        },
        "openai": {
            "base_url": "https://api.openai.com/v1",
            "default_model": "gpt-4o-mini",
            "api_key_env": "OPENAI_API_KEY",
            "local": False,
        },
        "groq": {
            "base_url": "https://api.groq.com/openai/v1",
            "default_model": "llama3-70b-8192",
            "api_key_env": "GROQ_API_KEY",
            "local": False,
        },
        "huggingface": {
            "base_url": "https://router.huggingface.co/v1",
            "default_model": "deepseek-ai/DeepSeek-V4-Pro-0813:fireworks-ai",
            "api_key_env": "HIGGING_API_KEY",
            "local": False,
        },
        "qwen-code": {
            "base_url": None,
            "default_model": "qwen2.5-coder-1.5b-instruct-q3_k_m.gguf",
            "api_key_env": None,
            "local": True,
        },
    }

    # Nombres antiguos que se siguen aceptando
    PROVIDER_ALIASES = {"tinyllama": "qwen-code", "qwen": "qwen-code"}

    def __init__(
        self,
        provider: str = "plataformia",
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        model_path: Optional[str] = None,
        n_ctx: int = 8192,
        n_threads: int = 4,
        verbose: bool = False,
    ):
        """
        Inicializa el cliente de IA.

        Args:
            provider: Proveedor a usar (plataformia, deepseek, openai, groq, huggingface, qwen-code)
            api_key: API Key (no necesaria para modelos locales)
            base_url: URL base de la API (opcional)
            model: Nombre del modelo (opcional)
            model_path: Ruta al archivo .gguf del modelo local
            n_ctx: Contexto del modelo local
            n_threads: Hilos del modelo local
            verbose: Verbosidad del modelo local
        """
        self.provider = provider.lower()
        self.provider = self.PROVIDER_ALIASES.get(self.provider, self.provider)
        if self.provider not in self.PROVIDERS:
            raise ValueError(
                f"Proveedor de IA desconocido: '{provider}'. Opciones: {', '.join(self.PROVIDERS)}"
            )
        key_env = self.PROVIDERS[self.provider]["api_key_env"]
        self.api_key = api_key or (os.getenv(key_env) if key_env else None)
        self.base_url = base_url or self.PROVIDERS[self.provider]["base_url"]
        self.model = model or self.PROVIDERS[self.provider]["default_model"]
        self.is_local = self.PROVIDERS[self.provider].get("local", False)

        # Modelo local: argumento, variable de entorno o carpeta models/
        self.model_path = (
            model_path
            or os.getenv("QWEN_PATH")
            or os.getenv("TINYLLAMA_PATH")
            or os.path.join("models", self.model)
        )
        self.n_ctx = n_ctx
        self.n_threads = n_threads
        self.verbose = verbose

        # Clientes
        self.client = None
        self.last_error = ""  # por qué falló la última petición (para mostrarlo al usuario)
        self._init_client()

    def _init_client(self):
        """Inicializa el cliente según el proveedor."""
        if self.is_local:
            self._init_local()
        else:
            self._init_openai_client()

    def _init_openai_client(self):
        """Inicializa cliente OpenAI (para PlataformIA, DeepSeek, OpenAI, Groq)."""
        if not OPENAI_AVAILABLE:
            log.error("[AIClient] OpenAI no está instalado. Instala con: pip install openai")
            return

        if not self.api_key:
            log.error(f"[AIClient] No se encontró API key para {self.provider}")
            return

        try:
            self.client = OpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout=openai.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
                max_retries=MAX_RETRIES,
            )
            log.info(f"[AIClient] Cliente inicializado para {self.provider} - Modelo: {self.model}")
        except Exception as e:
            log.error(f"[AIClient] Error inicializando cliente {self.provider}: {e}")

    def _init_local(self):
        """Inicializa el modelo local con llama-cpp-python."""
        if not LLAMA_CPP_AVAILABLE:
            log.error(
                "[AIClient] llama-cpp-python no está instalado. Instala con: pip install llama-cpp-python"
            )
            return

        if not os.path.exists(self.model_path):
            log.error(
                f"[AIClient] Modelo local no encontrado en: {self.model_path}. "
                "Indica la ruta al archivo .gguf en la variable QWEN_PATH."
            )
            return

        try:
            self.client = Llama(
                model_path=self.model_path,
                n_ctx=self.n_ctx,
                n_threads=self.n_threads,
                verbose=self.verbose,
                seed=42,  # Resultados deterministas
            )
            log.info(f"[AIClient] Qwen cargado correctamente desde: {self.model_path}")
        except Exception as e:
            log.error(f"[AIClient] Error cargando Qwen: {e}")

    def chat(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.5,
        max_tokens: int = 2000,
        **kwargs,
    ) -> Optional[str]:
        """
        Realiza una petición de chat al modelo.

        Args:
            messages: Lista de mensajes en formato OpenAI
            model: Modelo a usar (si no, usa el predeterminado)
            temperature: Temperatura (0-1)
            max_tokens: Tokens máximos de respuesta
            **kwargs: Argumentos adicionales para la API

        Returns:
            str: Contenido de la respuesta, o None si falla
        """
        self.last_error = ""
        if not self.client:
            self.last_error = self._unavailable_reason()
            log.error(f"[AIClient] {self.last_error}")
            return None

        try:
            if self.is_local:
                return self._chat_local(messages, temperature, max_tokens)
            else:
                return self._chat_openai(messages, model, temperature, max_tokens, **kwargs)

        except Exception as e:  # errores del proveedor o del modelo: se explican y se sigue sin IA
            self.last_error = self._explain_error(e)
            log.error(f"[AIClient] {self.last_error}")
            return None

    def _unavailable_reason(self) -> str:
        if self.is_local:
            if not LLAMA_CPP_AVAILABLE:
                return "La IA local necesita llama-cpp-python: pip install llama-cpp-python"
            return f"No se pudo cargar el modelo local {self.model_path}"
        if not OPENAI_AVAILABLE:
            return "La IA en la nube necesita el paquete openai: pip install openai"
        if not self.api_key:
            variable = self.PROVIDERS[self.provider]["api_key_env"]
            return f"Falta la API key de {self.provider} (variable {variable})"
        return f"No se pudo crear el cliente de {self.provider}"

    def _explain_error(self, error: Exception) -> str:
        """Mensaje claro para los fallos habituales: sin red, sin permiso, límite de uso."""
        if OPENAI_AVAILABLE and not self.is_local:
            if isinstance(error, openai.APITimeoutError):
                return (
                    f"{self.provider} no ha respondido a tiempo ({self.base_url}). "
                    "Comprueba la conexión o usa un modelo local (qwen-code)."
                )
            if isinstance(error, openai.APIConnectionError):
                return (
                    f"Sin conexión con {self.provider} ({self.base_url}). La IA en la nube "
                    "necesita internet: sin ella, usa un modelo local (qwen-code) o sigue sin IA."
                )
            if isinstance(error, openai.AuthenticationError):
                return f"{self.provider} ha rechazado la API key. Revísala."
            if isinstance(error, openai.RateLimitError):
                return f"{self.provider} indica que se ha superado el límite de uso o de saldo."
        return f"Error en la solicitud a {self.provider}: {type(error).__name__}: {error}"

    def _chat_openai(self, messages, model, temperature, max_tokens, **kwargs):
        """Método para clientes OpenAI (PlataformIA, DeepSeek, OpenAI, Groq)."""
        response = self.client.chat.completions.create(
            model=model or self.model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            **kwargs,
        )
        return response.choices[0].message.content

    def _chat_local(self, messages, temperature, max_tokens):
        """Chat con el modelo local, usando la plantilla incluida en el propio GGUF."""
        response = self.client.create_chat_completion(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=0.9,
            repeat_penalty=1.1,  # Evita repeticiones
        )
        return (response["choices"][0]["message"]["content"] or "").strip()

    def generate_code(
        self, prompt: str, context: str = "", language: str = "python"
    ) -> Optional[str]:
        """
        Especializado para generar código.

        Args:
            prompt: Descripción de lo que se quiere generar
            context: Contexto adicional (archivos, dependencias, etc.)
            language: Lenguaje de programación

        Returns:
            str: Código generado
        """
        system_prompt = f"""Eres un experto en desarrollo de software especializado en {language}.
Genera código limpio, bien estructurado y siguiendo las mejores prácticas.
Responde solo con el código, sin explicaciones adicionales, a menos que se solicite explícitamente.
Incluye comentarios relevantes en el código."""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Contexto del proyecto:\n{context}\n\nTarea: {prompt}"},
        ]

        return self.chat(messages, temperature=0.3, max_tokens=4000)

    def analyze_project(self, project_summary: str) -> Optional[Dict[str, Any]]:
        """
        Analiza un proyecto y devuelve sugerencias estructuradas en JSON.

        Args:
            project_summary: Resumen del proyecto (archivos, dependencias, etc.)

        Returns:
            Dict con sugerencias
        """
        system_prompt = """Eres un experto en análisis de proyectos de software.
Analiza la información proporcionada y devuelve sugerencias en formato JSON.
Incluye: tipo de proyecto, archivos de configuración necesarios, recomendaciones."""

        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": f"Analiza este proyecto:\n\n{project_summary}\n\nResponde en formato JSON con las siguientes claves: project_type, suggested_configs, recommendations, binary_config.",
            },
        ]

        response = self.chat(messages, temperature=0.4, max_tokens=2000)
        if response:
            # Intentar extraer JSON de la respuesta (en caso de que TinyLlama no devuelva JSON puro)
            response = self._extract_json(response)
            try:
                return json.loads(response)
            except json.JSONDecodeError:
                log.error(f"[AIClient] Error parseando JSON de la IA. Respuesta: {response[:200]}")
                return None
        return None

    def _extract_json(self, text: str) -> str:
        """
        Intenta extraer un objeto JSON de un texto que puede contener markdown o texto adicional.
        """
        # Buscar JSON entre ```json ... ``` o directamente el objeto JSON
        patterns = [
            r"```json\s*([\s\S]*?)\s*```",  # Bloque JSON con markdown
            r"```\s*([\s\S]*?)\s*```",  # Bloque sin especificar
            r"\{[\s\S]*\}",  # Cualquier objeto JSON
        ]

        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                extracted = match.group(1) if len(match.groups()) > 0 else match.group(0)
                # Verificar que es un JSON válido
                try:
                    json.loads(extracted)
                    return extracted
                except json.JSONDecodeError:
                    continue

        # Si no se encuentra JSON, devolver el texto original
        return text

    def is_available(self) -> bool:
        """Verifica si el cliente está disponible y funcional."""
        if not self.client:
            return False

        # Un modelo local no necesita API key: si hay cliente, está cargado
        if self.is_local:
            return True

        # Para APIs, verificar que hay API key
        return bool(self.api_key)
