"""
Pruebas de integración del cliente de IA.

No se conecta a ningún proveedor: se sustituye el cliente de OpenAI (o el modelo local)
y se comprueba lo que AIClient le envía y cómo interpreta la respuesta.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from src.utils.ai_client import AIClient


def respuesta_openai(texto):
    """Objeto con la forma de la respuesta de chat.completions.create."""
    respuesta = MagicMock()
    respuesta.choices[0].message.content = texto
    return respuesta


@pytest.fixture
def openai_falso():
    """Sustituye la clase OpenAI; devuelve el mock de la instancia creada."""
    with patch("src.utils.ai_client.OPENAI_AVAILABLE", True), patch(
        "src.utils.ai_client.OpenAI", create=True
    ) as clase:
        yield clase.return_value


@pytest.fixture
def cliente(openai_falso):
    return AIClient(provider="openai", api_key="test_key")


class TestAIClientBasic:
    """Inicialización por proveedor."""

    def test_client_initialization_openai(self, openai_falso, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "test_key")

        client = AIClient(provider="openai")

        assert client.provider == "openai"
        assert client.api_key == "test_key"
        assert client.base_url == "https://api.openai.com/v1"
        assert client.client is openai_falso
        assert client.is_available()

    def test_client_initialization_groq(self, openai_falso, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key")

        client = AIClient(provider="groq")

        assert client.provider == "groq"
        assert client.api_key == "gsk_test_key"
        assert "groq.com" in client.base_url

    def test_client_initialization_qwen_local(self, monkeypatch, tmp_path):
        """'qwen' es un alias del modelo local; la ruta sale de QWEN_PATH."""
        modelo = tmp_path / "qwen.gguf"
        monkeypatch.setenv("QWEN_PATH", str(modelo))

        with patch("src.utils.ai_client.LLAMA_CPP_AVAILABLE", False):
            client = AIClient(provider="qwen")

        assert client.provider == "qwen-code"
        assert client.is_local
        assert client.model_path == str(modelo)
        assert client.api_key is None

    def test_client_with_custom_params(self, tmp_path):
        ruta = str(tmp_path / "modelo.gguf")

        with patch("src.utils.ai_client.LLAMA_CPP_AVAILABLE", False):
            client = AIClient(provider="qwen", model_path=ruta, n_ctx=2048, n_threads=2)

        assert client.model_path == ruta
        assert client.n_ctx == 2048
        assert client.n_threads == 2

    def test_modelo_local_cargado(self, tmp_path):
        modelo = tmp_path / "modelo.gguf"
        modelo.write_bytes(b"gguf")

        with patch("src.utils.ai_client.LLAMA_CPP_AVAILABLE", True), patch(
            "src.utils.ai_client.Llama", create=True
        ) as llama:
            client = AIClient(provider="qwen-code", model_path=str(modelo), n_ctx=512)

        llama.assert_called_once()
        assert llama.call_args.kwargs["model_path"] == str(modelo)
        assert llama.call_args.kwargs["n_ctx"] == 512
        assert client.is_available()


class TestAIClientConversation:
    """chat() recibe la conversación completa en formato OpenAI."""

    def test_chat_envia_los_mensajes(self, cliente, openai_falso):
        openai_falso.chat.completions.create.return_value = respuesta_openai("Hola")
        mensajes = [
            {"role": "system", "content": "Eres un asistente útil."},
            {"role": "user", "content": "Hola"},
        ]

        assert cliente.chat(mensajes, temperature=0.1, max_tokens=50) == "Hola"

        kwargs = openai_falso.chat.completions.create.call_args.kwargs
        assert kwargs["messages"] == mensajes
        assert kwargs["model"] == "gpt-4o-mini"
        assert kwargs["temperature"] == 0.1
        assert kwargs["max_tokens"] == 50

    def test_conversation_chain(self, cliente, openai_falso):
        """Varias vueltas: quien llama añade la respuesta y la siguiente pregunta."""
        openai_falso.chat.completions.create.side_effect = [
            respuesta_openai("Con for."),
            respuesta_openai("Con def."),
        ]
        mensajes = [
            {"role": "system", "content": "Eres un experto en Python."},
            {"role": "user", "content": "¿Cómo hago un ciclo?"},
        ]

        primera = cliente.chat(mensajes)
        mensajes += [
            {"role": "assistant", "content": primera},
            {"role": "user", "content": "¿Y una función?"},
        ]
        segunda = cliente.chat(mensajes)

        assert (primera, segunda) == ("Con for.", "Con def.")
        enviados = openai_falso.chat.completions.create.call_args.kwargs["messages"]
        assert [m["role"] for m in enviados] == ["system", "user", "assistant", "user"]

    def test_chat_local(self, tmp_path):
        modelo = tmp_path / "modelo.gguf"
        modelo.write_bytes(b"gguf")
        with patch("src.utils.ai_client.LLAMA_CPP_AVAILABLE", True), patch(
            "src.utils.ai_client.Llama", create=True
        ) as llama:
            llama.return_value.create_chat_completion.return_value = {
                "choices": [{"message": {"content": "  2 + 2 = 4\n"}}]
            }
            client = AIClient(provider="qwen-code", model_path=str(modelo))

            assert client.chat([{"role": "user", "content": "¿2 + 2?"}]) == "2 + 2 = 4"


class TestAIClientMethods:
    """Métodos especializados."""

    def test_analyze_project(self, cliente, openai_falso):
        datos = {"project_type": "application", "suggested_configs": ["Makefile"]}
        openai_falso.chat.completions.create.return_value = respuesta_openai(json.dumps(datos))

        assert cliente.analyze_project("main.c, utils.c") == datos
        prompt = openai_falso.chat.completions.create.call_args.kwargs["messages"][-1]["content"]
        assert "main.c, utils.c" in prompt

    def test_analyze_project_json_en_markdown(self, cliente, openai_falso):
        """Los modelos pequeños envuelven el JSON en ```json ... ``` con texto alrededor."""
        texto = 'Aquí tienes:\n```json\n{"project_type": "library"}\n```\nEspero que sirva.'
        openai_falso.chat.completions.create.return_value = respuesta_openai(texto)

        assert cliente.analyze_project("resumen") == {"project_type": "library"}

    def test_generate_code(self, cliente, openai_falso):
        openai_falso.chat.completions.create.return_value = respuesta_openai("all:\n\tgcc main.c")

        assert cliente.generate_code("Genera un Makefile", context="main.c", language="make") == (
            "all:\n\tgcc main.c"
        )
        mensajes = openai_falso.chat.completions.create.call_args.kwargs["messages"]
        assert "make" in mensajes[0]["content"]
        assert "main.c" in mensajes[1]["content"]


class TestAIClientErrorHandling:
    """Los fallos no se propagan: chat devuelve None y lo registra."""

    def test_invalid_provider(self):
        with pytest.raises(ValueError, match="desconocido"):
            AIClient(provider="invalid_provider")

    def test_missing_api_key_for_cloud_provider(self, openai_falso, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        client = AIClient(provider="openai")

        assert client.client is None
        assert not client.is_available()
        assert client.chat([{"role": "user", "content": "hola"}]) is None

    def test_error_de_la_api(self, cliente, openai_falso):
        openai_falso.chat.completions.create.side_effect = RuntimeError("timeout")
        assert cliente.chat([{"role": "user", "content": "hola"}]) is None

    def test_response_parsing_error(self, cliente, openai_falso):
        openai_falso.chat.completions.create.return_value = respuesta_openai("esto no es JSON")
        assert cliente.analyze_project("resumen") is None

    def test_respuesta_vacia(self, cliente, openai_falso):
        openai_falso.chat.completions.create.return_value = respuesta_openai(None)
        assert cliente.analyze_project("resumen") is None
