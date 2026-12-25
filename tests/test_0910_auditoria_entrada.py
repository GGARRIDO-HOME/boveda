"""0.9.10 · Auditoría de 2026-12: la entrada, el ayudante, los rechazos de la API de agentes y los avisos."""
import json

import pytest

from ayudante_dobles import LOGINS, Montaje
from boveda import avisos as AV
from boveda.ayudante import ErrorVerbo
from boveda.registros import Auditoria, Rechazos
from test_040_acceso import CONTRA, Cliente, app_clave  # noqa: F401 - accesorios
from test_api_agentes import BASE, api


# ── el límite de intentos cuenta por la cuenta que se prueba ────────────────────────────────────────

@pytest.mark.parametrize("relleno", [lambda i: " " * i, lambda i: " " * 61 + str(i), lambda i: "\t" * i,
                                     lambda i: "\u2003" * i, lambda i: "\u00a0" * i],
                         ids=["espacios", "recorte", "tabuladores", "u2003", "u00a0"])
def test_rellenar_el_nombre_no_estrena_limite(app_clave, relleno):  # noqa: F811
    codigos = [Cliente(app_clave).entrar("ana" + relleno(i), "mala mala mala mala").status_code for i in range(12)]
    codigos.append(Cliente(app_clave).entrar("ana", CONTRA).status_code)
    otra = [Cliente(app_clave).entrar("zoe" + relleno(i), "mala mala mala mala").status_code for i in range(12)]
    assert 429 in codigos and 429 in otra, "cada relleno contaba como otra persona"


def test_los_nombres_imposibles_no_bloquean_a_nadie(app_clave):  # noqa: F811
    for i in range(12):
        Cliente(app_clave).entrar(f"Ña!{i}", "mala mala mala mala")
    assert Cliente(app_clave).entrar("ana", CONTRA).status_code == 302


# ── el ayudante no deja a la web cambiar quién entra ────────────────────────────────────────────────

def test_escribir_env_se_niega_con_la_boveda_instalada(tmp_path):
    m = Montaje(tmp_path)
    m.rutas.env.write_bytes(b"BOVEDA_LOGINS=\n")
    m.rutas.marca.write_text("instalada=x\n")
    with pytest.raises(ErrorVerbo, match="ya está instalada"):
        m.ayudante()._escribir_env({"BOVEDA_LOGINS": LOGINS})
    assert m.rutas.env.read_bytes() == b"BOVEDA_LOGINS=\n"
    m.rutas.marca.unlink()
    m.ayudante()._escribir_env({"BOVEDA_LOGINS": LOGINS})
    assert LOGINS.encode() in m.rutas.env.read_bytes()


# ── los rechazos no llenan la auditoría ─────────────────────────────────────────────────────────────

def test_un_aluvion_sin_testigo_deja_una_linea_y_luego_dice_cuantas(app_pimienta, estado, reloj):
    for _ in range(40):
        assert api(app_pimienta, "GET", BASE + "/salud", "bvda_inventado").status_code == 401
    lineas = [json.loads(l) for l in (estado / "auditoria.jsonl").read_text().splitlines()]
    assert [l["codigo"] for l in lineas if l["accion"] == "api-agente"] == [401]
    reloj.avanzar(Rechazos.VENTANA + 1)
    api(app_pimienta, "GET", BASE + "/salud", "bvda_inventado")
    ultima = json.loads((estado / "auditoria.jsonl").read_text().splitlines()[-1])
    assert ultima["codigo"] == 401 and ultima["calladas_antes"] == 39


def test_cada_clase_de_rechazo_deja_su_linea(tmp_path):
    a = Auditoria(tmp_path / "a.jsonl")
    r = Rechazos(a, lambda: 0)
    for codigo in (401, 401, 403, 429, 403):
        r.anotar("api-agente", "sin-testigo", codigo)
    assert [l["codigo"] for l in a.leer()] == [401, 403, 429]


# ── un avisos.json que no se lee no se reescribe vacío ──────────────────────────────────────────────

@pytest.mark.parametrize("roto", ['{"canales": [', "[]", ""], ids=["cortado", "otra-cosa", "vacio"])
def test_un_avisos_json_danado_se_dice_y_no_se_pisa(tmp_path, roto):
    import datetime as dt
    av = AV.Avisos(tmp_path, enviar=lambda c: (True, ""), en_segundo_plano=False)
    assert av.problema() == ""                                  # no existe todavía: no es un problema
    av.ruta.write_text(roto)
    assert str(av.ruta) in av.problema()
    assert av.sitio_nuevo("ana", "10.0.0.1") is False
    av.marcar_nocturna(dt.datetime(2026, 12, 24), [], {})
    assert av.personas({"ana": 1}) == []
    with pytest.raises(AV.Error, match="no se escribe encima"):
        av.poner_hora("03:30")
    assert av.ruta.read_text() == roto


def test_la_web_dice_que_los_avisos_no_funcionan(abierto, app):
    assert "Los avisos de la bóveda no funcionan" not in abierto.get("/").get_data(as_text=True)
    app.extensions["boveda"]["avisos"].ruta.write_text("{")
    assert "Los avisos de la bóveda no funcionan" in abierto.get("/").get_data(as_text=True)
