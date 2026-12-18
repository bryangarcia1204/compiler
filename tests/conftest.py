"""Fixtures compartidas por las pruebas."""

import pytest

from src.compilers.registry import CompilerRegistry


@pytest.fixture
def registro_aislado():
    """
    CompilerRegistry guarda las estrategias a nivel de clase: lo que registra una prueba
    lo verían las demás. Este fixture carga las estrategias reales, deja que la prueba
    registre las suyas y al terminar devuelve el registro a como estaba.
    """
    CompilerRegistry.get_all()  # carga builtins y plugins antes de copiar
    guardadas = dict(CompilerRegistry._strategies)
    cargado = CompilerRegistry._loaded
    errores = dict(CompilerRegistry.load_errors)
    yield CompilerRegistry
    CompilerRegistry._strategies.clear()
    CompilerRegistry._strategies.update(guardadas)
    CompilerRegistry._loaded = cargado
    CompilerRegistry.load_errors = errores
