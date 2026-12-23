"""0.9.8: «Secretos que cambiaron en la máquina».

En el CT 917 de verdad, ocho secretos que la bóveda ya guardaba los había cambiado el propio proyecto en la máquina.
Aplicar cambios ahí habría escrito los valores viejos. Ahora la ficha lleva a una página que compara cada uno (solo
huellas, ningún valor) y deja quedarse con el valor de la máquina: se captura y se guarda su huella nueva.
"""
import hashlib

import pytest
import yaml

from boveda import mapa_texto as MT
from boveda.motor import adopcion as A
from boveda.motor.paquete import _info_comparar
from tests.test_motor_adopcion import ESPERADA, VALOR, Ssh, _con_ssh, juguete  # noqa: F401 - fixture

CAPTURA = ('    origen: {ct: 201, clave: API_TOKEN, huella: abcdef0123}\n'
           '    captura: ["201", "env_key", "/opt/tienda/.env", "API_TOKEN", "services"]\n')


def _nueva(ct="201", ruta="/opt/tienda/.env", var="API_TOKEN", seccion="services"):
    """La huella que da el doble al leer la variable en la máquina."""
    return hashlib.sha256(f"{ct}|{ruta}|{var}|{seccion}".encode()).hexdigest()[:16]


@pytest.fixture
def con_captura(doble):
    doble.texto_mapa = doble.texto_mapa.replace("    panel: https://ejemplo.invalid/tokens\n",
                                                "    panel: https://ejemplo.invalid/tokens\n" + CAPTURA, 1)
    doble.cambiados = {"201": {"api_token": _nueva()}}
    return doble


def test_la_ficha_lleva_a_comprobar_si_algo_cambio(abierto, con_captura):
    html = abierto.get("/maquinas/201").get_data(as_text=True)
    assert 'id="cambiados"' in html and "/maquinas/201/cambiados" in html
    assert 'id="cambiados"' not in abierto.get("/maquinas/202").get_data(as_text=True), "202 no tiene capturas"


def test_la_pagina_dice_cual_cambio_sin_ningun_valor(abierto, con_captura):
    r = abierto.get("/maquinas/201/cambiados")
    html = r.get_data(as_text=True)
    assert r.status_code == 200, html[-600:]
    assert 'id="cambiados-aviso"' in html and 'data-estado="distinta"' in html
    assert 'name="quedarse" value="api_token"' in html and f'name="huella_api_token" value="{_nueva()}"' in html
    assert ("comparar_maquina", "201") in con_captura.llamadas


def test_si_nada_cambio_lo_dice(abierto, con_captura):
    con_captura.cambiados = {}
    html = abierto.get("/maquinas/201/cambiados").get_data(as_text=True)
    assert 'id="cambiados-iguales"' in html and 'name="quedarse"' not in html


def test_sin_marcar_nada_vuelve_con_un_error(abierto, con_captura):
    antes = con_captura.texto_mapa
    r = abierto.post("/maquinas/201/cambiados", {})
    assert r.status_code == 400 and 'id="cambiados-error"' in r.get_data(as_text=True)
    assert con_captura.texto_mapa == antes


def test_quedarse_guarda_la_huella_nueva_y_captura_solo_ese(abierto, con_captura, app):
    con_captura.llamadas.clear()
    r = abierto.post("/maquinas/201/cambiados", {"quedarse": "api_token", "huella_api_token": _nueva()})
    assert r.status_code == 303 and r.headers["Location"].endswith("/maquinas/201"), r.get_data(as_text=True)[-600:]
    mapa = yaml.safe_load(con_captura.texto_mapa)
    assert mapa["services"]["api_token"]["origen"] == {"ct": 201, "clave": "API_TOKEN", "huella": _nueva()}
    assert "# Mapa del doble. Este comentario tiene que sobrevivir" in con_captura.texto_mapa
    assert [x for x in con_captura.llamadas if x[0] == "capturar"] == [("capturar", 201, "api_token")]
    assert "API_TOKEN" in con_captura.vault["services"]
    assert any(a["accion"] == "quedarse-maquina" for a in app.extensions["boveda"]["auditoria"].leer())
    html = abierto.get("/maquinas/201").get_data(as_text=True)
    assert 'id="hecho"' in html and "Guardado el valor que hay en la máquina de 1 secreto(s): api_token" in html


def test_si_cambio_otra_vez_no_se_toca_nada(abierto, con_captura):
    antes = con_captura.texto_mapa
    r = abierto.post("/maquinas/201/cambiados", {"quedarse": "api_token", "huella_api_token": "0" * 16})
    assert r.status_code == 409 and "cambió otra vez" in r.get_data(as_text=True)
    assert con_captura.texto_mapa == antes
    assert not [x for x in con_captura.llamadas if x[0] == "capturar"]


def test_sin_la_huella_mostrada_no_se_acepta(abierto, con_captura):
    r = abierto.post("/maquinas/201/cambiados", {"quedarse": "api_token"})
    assert r.status_code == 409


def test_si_la_captura_falla_el_mapa_vuelve_a_como_estaba(abierto, con_captura):
    antes = con_captura.texto_mapa
    con_captura.fallar["capturar"] = "HUELLA≠ api_token"
    r = abierto.post("/maquinas/201/cambiados", {"quedarse": "api_token", "huella_api_token": _nueva()})
    assert r.status_code >= 400
    assert con_captura.texto_mapa == antes


def test_un_secreto_que_no_es_de_esta_maquina_no_se_toca(abierto, con_captura):
    # tienda_db se captura de la 202: desde la página de la 201 no se toca.
    con_captura.texto_mapa = con_captura.texto_mapa.replace(
        "  tienda_db:\n    rotacion: interna\n",
        "  tienda_db:\n    rotacion: interna\n    origen: {ct: 202, clave: DB_PASSWORD, huella: abcdef0123}\n"
        "    captura: [\"202\", \"env_key\", \"/opt/tienda/.env\", \"DB_PASSWORD\", \"services\"]\n", 1)
    assert "captura: [\"202\"" in con_captura.texto_mapa
    antes = con_captura.texto_mapa
    r = abierto.post("/maquinas/201/cambiados", {"quedarse": "tienda_db", "huella_tienda_db": _nueva()})
    assert r.status_code == 400 and "no se captura de 201" in r.get_data(as_text=True)
    assert con_captura.texto_mapa == antes


def test_si_va_a_otras_maquinas_se_avisa(abierto, con_captura):
    con_captura.texto_mapa = con_captura.texto_mapa.replace(
        "      var: API_TOKEN\n", "      var: API_TOKEN\n    - ct: 202\n      servicio: notas\n      var: API_TOKEN\n", 1)
    html = abierto.get("/maquinas/201/cambiados").get_data(as_text=True)
    assert "<td>202</td>" in html
    abierto.post("/maquinas/201/cambiados", {"quedarse": "api_token", "huella_api_token": _nueva()})
    html = abierto.get("/maquinas/201").get_data(as_text=True)
    assert "también van a 202" in html


def test_una_maquina_que_no_existe_da_404(abierto, con_captura):
    assert abierto.get("/maquinas/999/cambiados").status_code == 404
    assert abierto.get("/maquinas/..%2Fx/cambiados").status_code == 404


# ── el mapa como texto ────────────────────────────────────────────────────────

MAPA_BLOQUE = """services:
  # comentario
  uno:
    rotacion: externa
    origen:
      ct: 917
      clave: UNO
      huella: abcdef0123
    destinos: []
  dos:
    rotacion: externa
    origen:
      ct: 917
      clave: DOS
    destinos: []
  tres:
    rotacion: externa
    origen: {ct: 917, clave: TRES, huella: abcdef0123}  # a mano
    destinos: []
"""


def test_fijar_huella_en_bloque_en_linea_y_sin_huella():
    h = "0123456789abcdef"
    t = MT.fijar_huella_origen(MAPA_BLOQUE, "uno", h)
    assert yaml.safe_load(t)["services"]["uno"]["origen"]["huella"] == h and "# comentario" in t
    t = MT.fijar_huella_origen(MAPA_BLOQUE, "dos", h)
    assert yaml.safe_load(t)["services"]["dos"]["origen"] == {"ct": 917, "clave": "DOS", "huella": h}
    en_linea = MAPA_BLOQUE.replace("  # a mano", "")
    t = MT.fijar_huella_origen(en_linea, "tres", h)
    assert yaml.safe_load(t)["services"]["tres"]["origen"] == {"ct": 917, "clave": "TRES", "huella": h}
    with pytest.raises(MT.EdicionImposible):
        MT.fijar_huella_origen(MAPA_BLOQUE, "tres", h)          # el comentario se perdería
    with pytest.raises(MT.EdicionImposible):
        MT.fijar_huella_origen(MAPA_BLOQUE, "uno", "no-es-huella")
    with pytest.raises(MT.EdicionImposible):
        MT.fijar_huella_origen(MAPA_BLOQUE, "cuatro", h)


# ── el motor ──────────────────────────────────────────────────────────────────

def test_comparar_dice_cual_cambio_y_su_huella_nueva_sin_el_valor(juguete, monkeypatch):  # noqa: F811
    pim = b"p" * 32
    monkeypatch.setattr(A._huellas, "cargar_pimienta", lambda: pim)
    _con_ssh(monkeypatch, Ssh({"pct exec 917": "otro-valor-distinto\n"}))
    r = A.comparar_ct("917")
    assert r["ok"]
    por = {s["nombre"]: s for s in r["secretos"]}
    assert set(por) == {"scraper_token"}, "solo lo que se captura de 917"
    s = por["scraper_token"]
    assert s["estado"] == "distinta" and s["huella_nueva"] == A._huellas.hp("otro-valor-distinto", pim)
    assert s["var"] == "SCRAPER_TOKEN" and "otro-valor-distinto" not in repr(r)


def test_comparar_igual_sin_huella_y_fallo(juguete, monkeypatch):  # noqa: F811
    monkeypatch.setattr(A._huellas, "cargar_pimienta", lambda: b"p" * 32)
    _con_ssh(monkeypatch, Ssh({"pct exec 917": VALOR + "\n", "pct exec 918": VALOR + "\n"}))
    assert [s["estado"] for s in A.comparar_ct("917")["secretos"]] == ["igual"]
    assert A.comparar_ct("917")["secretos"][0]["huella_nueva"] == ""
    sin = A.comparar_ct("918")["secretos"]
    assert [s["estado"] for s in sin] == ["sin_huella"]
    assert sin[0]["huella_nueva"] == A._huellas.hp(VALOR, b"p" * 32), "la de la máquina, para poder guardarla"
    _con_ssh(monkeypatch, Ssh({"pct exec 917": "NOENCONTRADO\n"}))
    assert [s["estado"] for s in A.comparar_ct("917")["secretos"]] == ["fallo"]


def test_comparar_sin_pimienta_o_con_una_maquina_rara_no_compara(juguete, monkeypatch):  # noqa: F811
    monkeypatch.setattr(A._huellas, "cargar_pimienta", lambda: None)
    assert A.comparar_ct("917")["ok"] is False
    monkeypatch.setattr(A._huellas, "cargar_pimienta", lambda: b"p" * 32)
    assert A.comparar_ct("../x")["ok"] is False
    assert ESPERADA  # la fixture declara la huella de scraper_token


def test_la_respuesta_del_motor_se_valida():
    texto = ('{"ok": true, "secretos": ['
             '{"nombre": "bueno", "seccion": "services", "estado": "distinta", "huella_nueva": "0123456789abcdef"},'
             '{"nombre": "mala huella", "estado": "distinta"},'
             '{"nombre": "raro", "estado": "otro"},'
             '{"nombre": "corta", "estado": "distinta", "huella_nueva": "zz"}]}')
    r = _info_comparar(texto)
    assert [s["nombre"] for s in r["secretos"]] == ["bueno", "corta"]
    assert r["secretos"][1]["huella_nueva"] == ""
    assert _info_comparar("no json")["ok"] is False


# ── 0.9.9: los que no tienen huella en el registro ─────────────────────────────

def test_un_secreto_sin_huella_se_puede_guardar_con_la_de_la_maquina(abierto, con_captura):
    # Como los seis de mytvtime: en el mapa, con su captura, pero sin `origen`.
    con_captura.texto_mapa = con_captura.texto_mapa.replace(
        "    origen: {ct: 201, clave: API_TOKEN, huella: abcdef0123}\n", "", 1)
    html = abierto.get("/maquinas/201/cambiados").get_data(as_text=True)
    assert 'id="cambiados-sin-huella"' in html and 'data-estado="sin_huella"' in html
    assert 'name="quedarse" value="api_token"' in html
    r = abierto.post("/maquinas/201/cambiados", {"quedarse": "api_token", "huella_api_token": _nueva()})
    assert r.status_code == 303, r.get_data(as_text=True)[-600:]
    origen = yaml.safe_load(con_captura.texto_mapa)["services"]["api_token"]["origen"]
    assert origen == {"ct": 201, "clave": "API_TOKEN", "huella": _nueva()}
