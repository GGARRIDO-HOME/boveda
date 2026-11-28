"""030-nodo2 (N10): el criterio único de «hay funnel» (boveda/funnel.py), con vectores fijos.

Regla: hay funnel si, bajo CUALQUIER clave que contiene «Funnel» y a CUALQUIER profundidad, hay un valor booleano
`true` (dentro de objetos y listas). Un mapa «host:puerto» -> bool con todos los valores en false no es funnel.
Una entrada que no sea un objeto JSON falla cerrado (ValueError). El guion del nodo y el ayudante llaman a esta misma
función; las pruebas del guion (test_arranque_nodo.py) prueban que el guion la usa.
"""
import pathlib

import pytest

from boveda import funnel

RAIZ = pathlib.Path(__file__).resolve().parent.parent
WEB = {"Web": {"boveda.tail1234.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8470"}}}}}


@pytest.mark.parametrize("estado, esperado", [
    (WEB, False),                                                       # serve sin funnel
    ({**WEB, "AllowFunnel": {"h:443": False}}, False),                  # mapa con todos los valores false: no es funnel
    ({**WEB, "AllowFunnel": {"h:443": True}}, True),                    # mapa con un true
    ({**WEB, "AllowFunnel": True}, True),                               # booleano verdadero
    ({**WEB, "AllowFunnel": False}, False),                             # booleano falso
    ({**WEB, "AllowFunnel": {}}, False),                                # mapa vacío
    ({**WEB, "AllowFunnel": []}, False),                                # lista vacía
    ({**WEB, "AllowFunnel": [{"h:443": False}]}, False),                # lista sin ningún true
    ({**WEB, "AllowFunnel": [{"h:443": True}]}, True),                  # lista con un true, dentro de un objeto
    ({"Servicios": {"otro": {"AllowFunnel": {"h:443": True}}}}, True),  # nivel anidado
    ({"AllowFunnel": {"a": {"b": {"c": True}}}}, True),                 # true a profundidad arbitraria
    ({"Lista": [{"AllowFunnel": True}]}, True),                         # dentro de una lista
    ({"X": {"FunnelEnabled": True}}, True),                             # la clave solo tiene que CONTENER «Funnel»
    ({"X": {"funnel": True}}, False),                                   # mayúsculas: «Funnel» es literal
    ({"X": {"Otra": True}}, False),                                     # clave sin «Funnel»
    ({"AllowFunnel": "true"}, False),                                   # texto no es booleano
    ({}, False), ([], False), (None, False), ("AllowFunnel", False),    # formas que no son el estado
])
def test_vectores_de_hay_funnel(estado, esperado):
    assert funnel.hay_funnel(estado) is esperado


@pytest.mark.parametrize("crudo", ["", "no es json", "{\"AllowFunnel\": ", "[1, 2]", "\"texto\"", "3", "null"])
def test_entrada_ilegible_o_que_no_es_objeto_falla_cerrado(crudo):
    with pytest.raises(ValueError):
        funnel.leer_estado(crudo)


def test_entrada_valida_se_lee_como_objeto():
    estado = funnel.leer_estado('{"AllowFunnel": {"h:443": true}}')
    assert isinstance(estado, dict) and funnel.hay_funnel(estado)


def test_el_guion_usa_el_criterio_comun_y_no_tiene_uno_propio():
    # El guion del nodo no define su «AllowFunnel»: importa boveda/funnel.py de la copia verificada.
    texto = (RAIZ / "empaquetado" / "arranque-proxmox.sh").read_text(encoding="utf-8")
    assert "AllowFunnel" not in texto
    assert "from funnel import hay_funnel, leer_estado" in texto
