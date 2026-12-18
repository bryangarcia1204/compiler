"""PluginRegistry: un plugins_registry.json dañado no se pierde al volver a guardar."""

import json
import os
import shutil
from unittest.mock import patch

import pytest

from src.plugins_market.plugin_registry import PluginMetadata, PluginRegistry, PluginStatus


@pytest.fixture
def archivo(tmp_path, monkeypatch):
    """Ruta del registro en tmp_path y un PluginRegistry nuevo (es un singleton)."""
    ruta = tmp_path / "config" / PluginRegistry.REGISTRY_FILE
    ruta.parent.mkdir()
    monkeypatch.setattr(PluginRegistry, "_instance", None)
    monkeypatch.setattr(PluginRegistry, "_plugins", {})
    monkeypatch.setattr(PluginRegistry, "_loaded", False)
    monkeypatch.setattr(PluginRegistry, "_save_blocked", False)
    monkeypatch.setattr(PluginRegistry, "backup_path", None)
    monkeypatch.setattr(PluginRegistry, "_get_registry_path", lambda self: ruta)
    return ruta


def plugin(plugin_id, **extra):
    return PluginMetadata(
        id=plugin_id, name=plugin_id, version="1.0", description="", author="yo", **extra
    )


def copias(ruta):
    return sorted(ruta.parent.glob(ruta.name + ".danado-*"))


class TestCargaYGuardado:
    def test_ida_y_vuelta(self, archivo):
        PluginRegistry().add_plugin(plugin("uno", status=PluginStatus.ACTIVE))

        datos = json.loads(archivo.read_text(encoding="utf-8"))
        assert datos["uno"]["status"] == "active"
        assert not list(archivo.parent.glob("*.tmp"))  # no quedan temporales

    def test_lee_lo_guardado(self, archivo):
        archivo.write_text(json.dumps({"uno": plugin("uno").to_dict()}), encoding="utf-8")

        registry = PluginRegistry()

        assert registry.get_plugin("uno").name == "uno"
        assert copias(archivo) == []
        assert registry.backup_path is None

    def test_sin_archivo(self, archivo):
        assert PluginRegistry().get_all_plugins() == []
        assert not archivo.exists()


class TestArchivoDanado:
    @pytest.mark.parametrize(
        "contenido, motivo",
        [("{esto no es json", "JSON no válido"), ("[1, 2]", "objeto JSON")],
    )
    def test_guarda_copia_antes_de_sobrescribir(self, archivo, contenido, motivo):
        archivo.write_text(contenido, encoding="utf-8")

        with patch("src.plugins_market.plugin_registry.log") as log:
            registry = PluginRegistry()
        registry.add_plugin(plugin("nuevo"))

        (copia,) = copias(archivo)
        assert copia.read_text(encoding="utf-8") == contenido  # lo original sigue ahí
        assert registry.backup_path == copia
        assert motivo in log.warning.call_args.args[0]
        assert str(copia) in log.warning.call_args.args[0]
        assert "nuevo" in json.loads(archivo.read_text(encoding="utf-8"))

    def test_una_entrada_mala_no_borra_las_demas(self, archivo):
        datos = {
            "bueno": plugin("bueno").to_dict(),
            "malo": {**plugin("malo").to_dict(), "status": "inventado"},
            "raro": "no es un objeto",
        }
        archivo.write_text(json.dumps(datos), encoding="utf-8")

        with patch("src.plugins_market.plugin_registry.log") as log:
            registry = PluginRegistry()

        assert registry.get_plugin("bueno") is not None
        assert registry.get_plugin("malo") is None
        aviso = log.warning.call_args.args[0]
        assert "malo" in aviso and "raro" in aviso
        (copia,) = copias(archivo)
        assert json.loads(copia.read_text(encoding="utf-8")) == datos

    def test_sin_copia_no_sobrescribe(self, archivo):
        archivo.write_text("{roto", encoding="utf-8")

        with patch.object(shutil, "copy2", side_effect=PermissionError("solo lectura")), patch(
            "src.plugins_market.plugin_registry.log"
        ) as log:
            registry = PluginRegistry()
            registry.add_plugin(plugin("nuevo"))

        assert archivo.read_text(encoding="utf-8") == "{roto"
        assert "No se guardan los cambios" in log.error.call_args.args[0]

    def test_codificacion_invalida(self, archivo):
        archivo.write_bytes(b"\xff\xfe\x00basura")

        with patch("src.plugins_market.plugin_registry.log"):
            registry = PluginRegistry()
        registry.add_plugin(plugin("nuevo"))

        (copia,) = copias(archivo)
        assert copia.read_bytes() == b"\xff\xfe\x00basura"


class TestGuardadoAtomico:
    def test_error_al_escribir_no_deja_el_archivo_a_medias(self, archivo):
        registry = PluginRegistry()
        registry.add_plugin(plugin("uno"))
        original = archivo.read_text(encoding="utf-8")

        with patch("src.plugins_market.plugin_registry.os.replace", side_effect=OSError("disco")), patch(
            "src.plugins_market.plugin_registry.log"
        ) as log:
            registry.add_plugin(plugin("dos"))

        assert archivo.read_text(encoding="utf-8") == original
        assert not list(archivo.parent.glob("*.tmp"))
        assert "disco" in log.error.call_args.args[0]

    @pytest.mark.skipif(os.name == "nt", reason="los permisos POSIX no se aplican en Windows")
    def test_carpeta_sin_permiso_de_escritura(self, archivo):
        registry = PluginRegistry()
        os.chmod(archivo.parent, 0o500)
        try:
            with patch("src.plugins_market.plugin_registry.log") as log:
                registry.add_plugin(plugin("uno"))
        finally:
            os.chmod(archivo.parent, 0o700)

        if os.geteuid() != 0:  # root escribe igual
            assert log.error.called
