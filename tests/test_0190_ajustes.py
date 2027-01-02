"""0.19.0: un agente propone ajustes (los valores de un .env que no son secretos) y la persona ve el de ahora al lado.

Sin esto, para cambiar un modelo o un límite un agente editaba el fichero en la máquina, y la bóveda lo deshacía la siguiente vez que
aplicaba. Un ajuste va en claro: aquí se prueba sobre todo lo que NO puede entrar por ahí."""
import pytest

from boveda import agentes as AG
from conftest import Navegador, hacer_config
from conftest_agentes import VALORES_VAULT
from test_agentes_web import BASE, agente, almacen, aprobar, hash_visto, owner, pendiente_de, ref  # noqa: F401

CLAVE_CON_FORMA = "ghp_" + "A1b2C3d4E5" * 3 + "F6g7H8"


def _html(r):
    return r.get_data(as_text=True)


@pytest.fixture
def manda(app_pimienta, agente):
    """manda({VAR: valor}) -> la respuesta de la API."""
    def _manda(ajustes, servicio="tienda", motivo="el modelo de antes se retira", **datos):
        lista = [{"variable": k, "valor": v} for k, v in ajustes.items()] if isinstance(ajustes, dict) else ajustes
        cuerpo = {"tipo": "ajuste", "motivo": motivo, "datos": {"programa": ref(app_pimienta, "programa", servicio), "ajustes": lista, **datos}}
        return app_pimienta.test_client().post(f"{BASE}/propuestas", json=cuerpo, headers={"Authorization": f"Bearer {agente}"})
    return _manda


def _ensayo(owner, pid):
    aprobar(owner, pid)
    return owner.post(f"/propuestas/{pid}/ensayo")


# ── de punta a punta ─────────────────────────────────────────────────────────
def test_se_ve_el_valor_de_ahora_y_se_guarda_lo_que_se_vio(owner, app_pimienta, manda, almacen, doble):
    r = manda({"LOG_LEVEL": "debug", "MODELO": "sonnet|haiku"})
    assert r.status_code == 201, _html(r)
    pid = r.get_json()["id"]
    html = _html(owner.get(f"/propuestas/{pid}"))
    tabla = html[html.index('id="ajustes"'):html.index("</table>")]
    assert "<code>info</code>" in tabla and "<code>debug</code>" in tabla and "<code>sonnet|haiku</code>" in tabla and "no está" in tabla
    assert "propone: cambiar 2 ajustes de «tienda»" in _html(owner.get("/"))
    assert "LOG_LEVEL=info" in doble.plantillas["tienda"], "verla no cambia nada"
    html = _html(_ensayo(owner, pid))
    assert "LOG_LEVEL: info → debug" in html and "MODELO: (nueva) → sonnet|haiku" in html
    assert "LOG_LEVEL=info" in doble.plantillas["tienda"], "ver qué cambia, tampoco"
    r = owner.post(f"/propuestas/{pid}/aplicar", {"pendiente": pendiente_de(html)})
    tpl = doble.plantillas["tienda"]
    assert r.status_code == 200 and "LOG_LEVEL=debug\n" in tpl and "MODELO=sonnet|haiku\n" in tpl and "API_TOKEN=${SECRET:api_token}" in tpl
    assert almacen.propuesta(pid)["estado"] == "aplicada"
    # Falta la máquina: el paso sale con su botón, y solo para ese servicio.
    html = _html(r)
    assert "falta aplicarlo" in html and 'name="ct" value="201"' in html and 'name="servicio" value="tienda"' in html
    assert not any(c[0].startswith("desplegar") for c in doble.llamadas)
    # El diario y la auditoría dicen qué pasó, no los valores.
    registro = app_pimienta.extensions["boveda"]["auditoria"].leer()
    assert any(a["accion"] == "propuesta-aplicar" for a in registro) and "sonnet|haiku" not in str(registro)


def test_uno_solo_se_dice_por_su_nombre(owner, manda):
    manda({"LOG_LEVEL": "debug"})
    assert "propone: cambiar LOG_LEVEL de «tienda»" in _html(owner.get("/"))


def test_lo_que_ya_es_asi_no_se_toca_y_si_no_cambia_nada_se_dice(owner, manda, doble):
    pid = manda({"LOG_LEVEL": "info", "NUEVA": "1"}).get_json()["id"]
    assert "ya es así" in _html(owner.get(f"/propuestas/{pid}"))
    html = _html(_ensayo(owner, pid))
    assert "NUEVA: (nueva) → 1" in html and "LOG_LEVEL: info" not in html
    pid = manda({"LOG_LEVEL": "info"}).get_json()["id"]
    r = _ensayo(owner, pid)
    assert r.status_code == 409 and "ya tiene esos valores" in _html(r)


# ── lo que no entra ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("ajustes, dice", [
    ({"API_TOKEN": "otro"}, "la rellena un secreto"),
    ({"CLAVE": CLAVE_CON_FORMA}, "forma de una clave"),
    ({"X": "con espacio"}, "admite"), ({"X": "a\nB=1"}, "admite"), ({"X": "a\n"}, "admite"), ({"X": ""}, "admite"),
    ({"X": "${SECRET:api_token}"}, "admite"), ({"X": "a" * 513}, "admite"),
    ({"x; rm": "1"}, None), ({}, "de 1 a 64"), ("LOG_LEVEL=1", "de 1 a 64"),
    ({f"V{i}": "1" for i in range(65)}, "de 1 a 64"),
    ([{"variable": "X", "valor": "1"}, {"variable": "X", "valor": "2"}], "dos veces"),
    ([{"variable": "X", "valor": 1}], "de texto"), ([{"variable": "X"}], "de texto"), ([{"variable": "X", "valor": "1", "mas": "2"}], "de texto"),
])
def test_lo_que_no_es_un_ajuste_se_rechaza_sin_repetirlo(manda, almacen, ajustes, dice):
    r = manda(ajustes)
    assert r.status_code == 400 and almacen.propuestas() == []
    assert dice is None or dice in r.get_json()["error"]
    assert CLAVE_CON_FORMA not in _html(r) and "x; rm" not in _html(r)


def test_la_plantilla_y_la_maquina_mandan(app_pimienta, manda, doble, agente):
    assert manda({"X": "1"}, otro="campo").status_code == 400
    assert manda({"X": "1"}, servicio="notas").status_code == 403, "su máquina es de desarrollo: un agente no la toca"
    del doble.plantillas["tienda"]
    assert "plantilla" in manda({"X": "1"}).get_json()["error"]


def test_sin_la_lista_de_maquinas_vetadas_no_se_admite(app_pimienta, manda, monkeypatch):
    import dataclasses
    monkeypatch.setitem(app_pimienta.config, "BOVEDA", dataclasses.replace(app_pimienta.config["BOVEDA"], agentes_prohibidos=None))
    assert manda({"X": "1"}).status_code == 503


def test_un_valor_de_la_boveda_no_se_nota_al_mandarlo_y_no_se_puede_aprobar(owner, manda, almacen):
    bien, mal = manda({"LOG_LEVEL": "debug"}), manda({"LOG_LEVEL": VALORES_VAULT[0]})
    assert bien.status_code == mal.status_code == 201 and set(bien.get_json()) == set(mal.get_json())
    p = almacen.propuesta(mal.get_json()["id"])
    assert p["retenida"] and VALORES_VAULT[0] not in str(p)
    html = _html(owner.get(f"/propuestas/{p['id']}"))
    assert "Sospechosa" in html and VALORES_VAULT[0] not in html and "retenido" in html
    assert owner.post(f"/propuestas/{p['id']}/aprobar", {"hash": p["hash"]}).status_code == 409


def test_si_por_el_nombre_parece_un_secreto_se_avisa_a_quien_decide(owner, manda):
    html = _html(owner.get(f"/propuestas/{manda({'PANEL_PASSWORD': 'hola-que-tal', 'PLAY_TOKEN_REQUIRED': 'true'}).get_json()['id']}"))
    assert html.count("podría ser un secreto") == 1 and html.index("PANEL_PASSWORD") < html.index("podría ser un secreto") < html.index("PLAY_TOKEN_REQUIRED")


def test_si_ahora_la_rellena_un_secreto_ya_no_vale(owner, manda, doble, almacen):
    pid = manda({"LOG_LEVEL": "debug"}).get_json()["id"]
    doble.plantillas["tienda"] = doble.plantillas["tienda"].replace("LOG_LEVEL=info", "LOG_LEVEL=${SECRET:libre_jwt}")
    r = _ensayo(owner, pid)
    assert r.status_code == 409 and "ya no vale" in _html(r) and "${SECRET:libre_jwt}" in doble.plantillas["tienda"]


def test_un_valor_que_entro_en_la_boveda_despues_no_se_guarda_en_claro(owner, manda, doble):
    """Al proponerlo no era de nadie; cuando se revisa, ya es un secreto."""
    pid = manda({"LOG_LEVEL": "recien-estrenado-9"}).get_json()["id"]
    doble.vault["services"]["LIBRE_JWT"] = "recien-estrenado-9"
    r = _ensayo(owner, pid)
    assert r.status_code == 400 and "libre_jwt" in _html(r) and "recien-estrenado-9" not in doble.plantillas["tienda"]


# ── el símbolo «|» ───────────────────────────────────────────────────────────
def test_la_web_admite_la_barra_en_un_ajuste(abierto_pim, doble):
    html = _html(abierto_pim.post("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "LOG_LEVEL", "valor": "gemini|pro"}))
    abierto_pim.post("/programas/tienda/valores/aplicar", {"pendiente": pendiente_de(html)})
    assert "LOG_LEVEL=gemini|pro\n" in doble.plantillas["tienda"]
    for malo in ("a|b c", "a;b", "a$b", "a`b"):
        assert abierto_pim.post("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "LOG_LEVEL", "valor": malo}).status_code == 400


def test_los_tipos_y_sus_campos():
    assert "ajuste" in AG.TIPOS and "ajuste" in AG.TIPOS_TEXTO and AG.CAMPOS["ajuste"] == {"programa", "ajustes"}
