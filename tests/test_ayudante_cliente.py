"""El cliente de la web para el ayudante (boveda/ayudante_cliente.py): errores claros, tiempo límite, nada de
argumentos en los registros. Ayudante FALSO en un socket temporal."""
import io
import logging
import getpass
import sys

import pyrage
import pytest

from ayudante_falso import AyudanteFalso
from boveda import ayudante_cliente as AY
from boveda import ayudante_protocolo as P
from boveda import crear_identidad as CI

CODIGO = "ABCD-EFGH-JKLM-NP23"
LOGIN = "ana@github"


@pytest.fixture
def ayudante(tmp_path):
    with AyudanteFalso(tmp_path / "a.sock") as fake:
        yield fake


def test_respuesta_correcta(ayudante):
    r = AY.llamar("estado", socket_path=ayudante.ruta)
    assert r["tailscale"]["serve"] is True and r["version"]["verificada"] is True


def test_socket_que_no_existe_da_un_motivo_claro(tmp_path):
    with pytest.raises(AY.ErrorAyudante, match="no está activo"):
        AY.llamar("estado", socket_path=str(tmp_path / "no.sock"))


def test_no_contesta_a_tiempo(ayudante):
    ayudante.cuelga = True
    with pytest.raises(AY.ErrorAyudante, match="a tiempo"):
        AY.llamar("estado", socket_path=ayudante.ruta, tiempo=0.3)


def test_respuesta_mal_formada(ayudante):
    ayudante.respuesta_cruda = b"esto no es json\n"
    with pytest.raises(AY.ErrorAyudante, match="no entiendo"):
        AY.llamar("estado", socket_path=ayudante.ruta)


def test_respuesta_demasiado_larga(ayudante):
    ayudante.respuesta_cruda = b"x" * (P.MAX_LINEA + 10)
    with pytest.raises(AY.ErrorAyudante, match="demasiado largo"):
        AY.llamar("estado", socket_path=ayudante.ruta)


def test_error_del_ayudante_se_muestra_tal_cual(ayudante):
    with pytest.raises(AY.ErrorAyudante, match="no lo hace el ayudante de prueba"):
        AY.llamar("tailscale_serve", socket_path=ayudante.ruta)


def test_verbo_fuera_de_la_lista_no_sale_a_la_red(ayudante):
    with pytest.raises(AY.ErrorAyudante):
        AY.llamar("tailscale_funnel", socket_path=ayudante.ruta)
    assert ayudante.llamadas == []


def test_argumentos_mal_formados_no_llegan(ayudante):
    with pytest.raises(AY.ErrorAyudante):
        AY.comprobar_codigo("no-es-un-codigo", ayudante.ruta)
    assert ayudante.llamadas == []


def test_los_argumentos_no_se_registran(ayudante, caplog):
    caplog.set_level(logging.DEBUG)
    ayudante.emitir_codigo(CODIGO)
    assert AY.comprobar_codigo(CODIGO, ayudante.ruta) is True
    AY.escribir_env(ayudante.ruta, BOVEDA_LOGINS=LOGIN)
    assert CODIGO not in caplog.text and LOGIN not in caplog.text


def test_el_codigo_se_quema_en_el_ayudante(ayudante):
    ayudante.emitir_codigo(CODIGO)
    assert AY.comprobar_codigo(CODIGO, ayudante.ruta) is True
    assert AY.comprobar_codigo(CODIGO, ayudante.ruta) is False


def test_el_codigo_se_quema_tras_cinco_fallos(ayudante):
    ayudante.emitir_codigo(CODIGO)
    for _ in range(5):
        assert AY.comprobar_codigo("ZZZZ-ZZZZ-ZZZZ-ZZZZ", ayudante.ruta) is False
    assert AY.comprobar_codigo(CODIGO, ayudante.ruta) is False


def test_escribir_env_envia_solo_los_nombres_en_el_registro_del_ayudante(ayudante):
    AY.escribir_env(ayudante.ruta, BOVEDA_LOGINS=LOGIN)
    assert ayudante.llamadas == [("escribir_env", ["BOVEDA_LOGINS"])]
    assert ayudante.env == {"BOVEDA_LOGINS": LOGIN}


def test_crear_identidad_cli_exige_16(monkeypatch, tmp_path):
    ident = str(pyrage.x25519.Identity.generate()).encode() + b"\n"

    class Entrada:
        buffer = io.BytesIO(ident)

        def isatty(self):
            return False

    monkeypatch.setattr(sys, "stdin", Entrada())
    monkeypatch.setattr(getpass, "getpass", lambda _: "x" * 15)
    assert CI.main([str(tmp_path / "h.age")]) == 1
    assert not (tmp_path / "h.age").exists()
