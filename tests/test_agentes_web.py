"""Pantallas del dueño para testigos y propuestas (paso 6). La persona desbloqueada
aprueba, ensaya y aplica; el agente solo propone. Con el doble del motor."""
import json
import re

import pytest

from conftest import Navegador
from conftest_agentes import VALORES_VAULT

BASE = "/api/agente/v1"
PROPONER = {"tipo": "programa", "motivo": "servicio de pruebas",
            "datos": {"servicio": "nuevo-svc", "ct": 230, "ruta": "/opt/nuevo-svc/.env", "variables": ["PUERTO"]}}
DESTINO_ENV = {"tipo": "destino", "motivo": "clave de la tienda", "datos": {
    "programa": None, "secreto": None, "formato": "env_ml", "fichero": "/opt/tienda/.env", "clave": "LIBRE_JWT"}}
ENTORNO_TIENDA = "  tienda:\n    ct: 201\n    env: /opt/tienda/.env\n"


@pytest.fixture
def owner(app_pimienta):
    n = Navegador(app_pimienta)
    n.get("/salud")
    assert n.desbloquear().status_code == 302
    return n


@pytest.fixture
def almacen(app_pimienta):
    return app_pimienta.extensions["boveda"]["agentes"]


@pytest.fixture
def agente(almacen):
    """Token de un testigo que propone."""
    _, tok = almacen.crear_testigo("orquestador-motor", "proponer")
    return tok


def proponer(app, tok, cuerpo):
    r = app.test_client().post(f"{BASE}/propuestas", json=cuerpo, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()


def hash_visto(owner, pid):
    html = owner.get(f"/propuestas/{pid}").get_data(as_text=True)
    m = re.search(r'name="hash" value="([0-9a-f]{64})"', html)
    assert m, "la pantalla no enseña el hash de lo que se aprueba"
    return m.group(1)


def aprobar(owner, pid):
    return owner.post(f"/propuestas/{pid}/aprobar", {"hash": hash_visto(owner, pid)})


def pendiente_de(html):
    return re.search(r'name="pendiente" value="([^"]+)"', html).group(1)


def token_de(texto):
    m = re.search(r"bvda_[A-Za-z0-9_-]{20,}", texto)
    assert m, "la respuesta debe enseñar el testigo"
    return m.group(0)


def ref(app, tipo, nombre):
    return app.extensions["boveda"]["agentes"].ref(tipo, nombre)


# ── Testigos ─────────────────────────────────────────────────────────────────
def test_crear_testigo_ensenia_el_valor_una_vez_y_no_lo_guarda(owner, almacen, app_pimienta):
    token = token_de(owner.post("/agentes/testigos", {"nombre": "orquestador-motor", "alcance": "proponer"})
                     .get_data(as_text=True))
    assert almacen.verificar(token) is not None
    assert token not in almacen.fichero.read_text(encoding="utf-8")       # en disco, solo el hash
    lista = owner.get("/miembros?ver=agentes").get_data(as_text=True)
    assert token not in lista and "orquestador-motor" in lista                  # no vuelve a enseñarse
    assert any(a["accion"] == "testigo-crear" for a in app_pimienta.extensions["boveda"]["auditoria"].leer())


def test_crear_testigo_sin_desbloqueo_403(app_pimienta, almacen):
    n = Navegador(app_pimienta)
    n.get("/salud")
    assert n.post("/agentes/testigos", {"nombre": "x", "alcance": "leer"}).status_code == 403
    assert almacen.testigos() == []


def test_revocar_testigo_corta_la_api(owner, app_pimienta, almacen):
    token = token_de(owner.post("/agentes/testigos", {"nombre": "lector", "alcance": "leer"}).get_data(as_text=True))
    cliente = app_pimienta.test_client()
    cab = {"Authorization": f"Bearer {token}"}
    assert cliente.get(f"{BASE}/salud", headers=cab).status_code == 200
    tid = next(t["id"] for t in almacen.testigos() if t["nombre"] == "lector")
    assert owner.post(f"/agentes/testigos/{tid}/revocar").status_code == 302
    assert cliente.get(f"{BASE}/salud", headers=cab).status_code == 401


def test_pantallas_de_propuestas_necesitan_desbloqueo(app_pimienta):
    n = Navegador(app_pimienta)
    n.get("/salud")
    assert n.get("/propuestas").status_code == 302
    assert n.get("/agentes").status_code == 302


# ── Aprobación atada al hash ─────────────────────────────────────────────────
def test_la_pantalla_muestra_lo_que_se_aprueba(owner, app_pimienta, agente):
    p = proponer(app_pimienta, agente, PROPONER)
    html = owner.get(f"/propuestas/{p['id']}").get_data(as_text=True)
    assert "nuevo-svc" in html and "/opt/nuevo-svc/.env" in html and "servicio de pruebas" in html
    assert p["hash"] in html


def test_aprobar_con_hash_distinto_409(owner, app_pimienta, agente, almacen):
    p = proponer(app_pimienta, agente, PROPONER)
    assert owner.post(f"/propuestas/{p['id']}/aprobar", {"hash": "0" * 64}).status_code == 409
    assert almacen.propuesta(p["id"])["estado"] == "pendiente"


def test_aprobar_lo_visto_ensayar_y_aplicar(owner, app_pimienta, agente, almacen):
    doble = app_pimienta.extensions["boveda"]["motor"]
    p = proponer(app_pimienta, agente, PROPONER)
    assert aprobar(owner, p["id"]).status_code == 302
    assert almacen.propuesta(p["id"])["estado"] == "aprobada"
    r = owner.post(f"/propuestas/{p['id']}/ensayo")
    assert r.status_code == 200 and "nuevo-svc" in r.get_data(as_text=True)
    r = owner.post(f"/propuestas/{p['id']}/aplicar", {"pendiente": pendiente_de(r.get_data(as_text=True))})
    assert r.status_code == 200 and "Guardado en la bóveda" in r.get_data(as_text=True)
    assert almacen.propuesta(p["id"])["estado"] == "aplicada"
    assert "nuevo-svc" in doble.mapa()["despliegues"]
    assert "PUERTO=" in doble.plantillas["nuevo-svc"]


def test_aplicar_con_pendiente_inventado_409_y_no_escribe(owner, app_pimienta, agente):
    doble = app_pimienta.extensions["boveda"]["motor"]
    p = proponer(app_pimienta, agente, PROPONER)
    aprobar(owner, p["id"])
    assert owner.post(f"/propuestas/{p['id']}/aplicar", {"pendiente": "inventado"}).status_code == 409
    assert "nuevo-svc" not in doble.mapa()["despliegues"]


def test_ensayar_sin_aprobar_409(owner, app_pimienta, agente):
    p = proponer(app_pimienta, agente, PROPONER)
    assert owner.post(f"/propuestas/{p['id']}/ensayo").status_code == 409


def test_rechazar_una_propuesta_y_no_se_puede_aprobar(owner, app_pimienta, agente, almacen):
    p = proponer(app_pimienta, agente, PROPONER)
    owner.post(f"/propuestas/{p['id']}/rechazar")
    assert almacen.propuesta(p["id"])["estado"] == "rechazada"
    assert owner.post(f"/propuestas/{p['id']}/aprobar", {"hash": p["hash"]}).status_code == 409


# ── Si cambia algo después de aprobar, hay que volver a aprobar ─────────────
def test_cambio_del_estado_tras_aprobar_vuelve_a_pendiente(owner, app_pimienta, agente, almacen):
    doble = app_pimienta.extensions["boveda"]["motor"]
    p = proponer(app_pimienta, agente, PROPONER)
    aprobar(owner, p["id"])
    doble.texto_mapa += "\n# cambio ajeno a la propuesta\n"          # el dueño toca el registro
    assert owner.post(f"/propuestas/{p['id']}/ensayo").status_code == 409
    assert almacen.propuesta(p["id"])["estado"] == "pendiente"
    assert "nuevo-svc" not in doble.mapa()["despliegues"]


# ── Máquinas prohibidas: también si el registro cambia después ──────────────
def _destino_env(app, tok):
    cuerpo = {**DESTINO_ENV, "datos": {**DESTINO_ENV["datos"], "programa": ref(app, "programa", "tienda"),
                                       "secreto": ref(app, "secreto", "libre_jwt")}}
    return proponer(app, tok, cuerpo)


def test_destino_que_pasa_a_maquina_prohibida_se_para_al_ensayar(owner, app_pimienta, agente, monkeypatch):
    """La huella del estado NO cambia (se fija aquí) pero el registro manda tienda a
    `mundo: desarrollo`: el ensayo lo rechaza igual."""
    doble = app_pimienta.extensions["boveda"]["motor"]
    monkeypatch.setattr(doble, "huella_estado", lambda: "constante")
    p = _destino_env(app_pimienta, agente)
    aprobar(owner, p["id"])
    doble.texto_mapa = doble.texto_mapa.replace(ENTORNO_TIENDA, ENTORNO_TIENDA + "    mundo: desarrollo\n")
    assert owner.post(f"/propuestas/{p['id']}/ensayo").status_code == 403
    assert not any(c[0] == "ensayar_destino" for c in doble.llamadas)


def test_destino_que_pasa_a_maquina_prohibida_se_para_al_aplicar(owner, app_pimienta, agente, monkeypatch):
    """Ensayo correcto; luego el registro cambia con la misma huella: el apply lo para
    antes de escribir nada."""
    doble = app_pimienta.extensions["boveda"]["motor"]
    monkeypatch.setattr(doble, "huella_estado", lambda: "constante")
    p = _destino_env(app_pimienta, agente)
    aprobar(owner, p["id"])
    html = owner.post(f"/propuestas/{p['id']}/ensayo").get_data(as_text=True)
    assert "Aplicar" in html
    doble.texto_mapa = doble.texto_mapa.replace(ENTORNO_TIENDA, ENTORNO_TIENDA + "    mundo: desarrollo\n")
    n_antes = len(doble.llamadas)
    r = owner.post(f"/propuestas/{p['id']}/aplicar", {"pendiente": pendiente_de(html)})
    assert r.status_code == 403
    assert not any(c[0] in ("editar_mapa", "entregar_destino", "desplegar") for c in doble.llamadas[n_antes:])


def test_destino_normal_se_ensaya_y_se_aplica(owner, app_pimienta, agente, almacen):
    doble = app_pimienta.extensions["boveda"]["motor"]
    p = _destino_env(app_pimienta, agente)
    aprobar(owner, p["id"])
    html = owner.post(f"/propuestas/{p['id']}/ensayo").get_data(as_text=True)
    assert "Aplicar" in html
    assert owner.post(f"/propuestas/{p['id']}/aplicar", {"pendiente": pendiente_de(html)}).status_code == 200
    assert almacen.propuesta(p["id"])["estado"] == "aplicada"
    assert any(d.get("formato") == "env_ml" for d in doble.mapa()["services"]["libre_jwt"]["destinos"])


# ── Secreto nuevo: el valor lo pone el dueño, nunca el agente ───────────────
def test_secreto_nuevo_lo_pone_el_dueno_y_no_queda_en_la_propuesta(owner, app_pimienta, agente, almacen):
    doble = app_pimienta.extensions["boveda"]["motor"]
    p = proponer(app_pimienta, agente, {"tipo": "asignacion", "motivo": "token nuevo", "datos": {
        "programa": ref(app_pimienta, "programa", "tienda"), "variable": "NUEVO_TOKEN",
        "nuevo": {"nombre": "nuevo_token", "modo": "interna"}}})
    aprobar(owner, p["id"])
    valor = "valor-nuevo-de-prueba-999"
    r = owner.post(f"/propuestas/{p['id']}/ensayo", {"origen": "pegado", "valor": valor, "seccion": "services"})
    assert r.status_code == 200
    assert valor not in r.get_data(as_text=True)
    assert owner.post(f"/propuestas/{p['id']}/aplicar", {"pendiente": pendiente_de(r.get_data(as_text=True))}) \
        .status_code == 200
    assert doble.vault["services"].get("NUEVO_TOKEN") == valor
    assert "NUEVO_TOKEN=${SECRET:nuevo_token}" in doble.plantillas["tienda"]
    assert valor not in almacen.fichero.read_text(encoding="utf-8")
    assert valor not in json.dumps(almacen.propuestas())
    for v in VALORES_VAULT:
        assert v not in json.dumps(almacen.propuestas())


# ── Rotación: se hace en su pantalla, aquí solo se cierra ───────────────────
def test_rotacion_no_tiene_ensayo_y_se_cierra_a_mano(owner, app_pimienta, agente, almacen):
    doble = app_pimienta.extensions["boveda"]["motor"]
    p = proponer(app_pimienta, agente, {"tipo": "rotacion", "motivo": "tocar", "datos": {
        "secreto": ref(app_pimienta, "secreto", "api_token")}})
    aprobar(owner, p["id"])
    assert owner.post(f"/propuestas/{p['id']}/ensayo").status_code == 400
    # El enlace de la propuesta lleva a la pantalla de rotar (la del flujo nuevo), y esa pantalla carga.
    html = owner.get(f"/propuestas/{p['id']}").get_data(as_text=True)
    assert "/secretos/api_token/rotar" in html
    assert owner.get("/secretos/api_token/rotar").status_code == 200
    assert owner.post(f"/propuestas/{p['id']}/cerrar").status_code == 302
    assert almacen.propuesta(p["id"])["estado"] == "aplicada"
    assert not any(c[0] in ("rotar_interna", "poner") for c in doble.llamadas)


def test_pendiente_de_otra_propuesta_no_sirve(owner, app_pimienta, agente, almacen):
    doble = app_pimienta.extensions["boveda"]["motor"]
    a = proponer(app_pimienta, agente, PROPONER)
    b = proponer(app_pimienta, agente, {**PROPONER, "datos": {**PROPONER["datos"], "servicio": "otro-svc"}})
    aprobar(owner, a["id"])
    pend_a = pendiente_de(owner.post(f"/propuestas/{a['id']}/ensayo").get_data(as_text=True))
    aprobar(owner, b["id"])
    assert owner.post(f"/propuestas/{b['id']}/aplicar", {"pendiente": pend_a}).status_code == 409
    assert "otro-svc" not in doble.mapa()["despliegues"]


# ── Destinos: el CT guardado al proponer tiene que ser el del programa AHORA (encargo 8, BAJA 5) ──
def test_destino_con_ct_guardado_distinto_del_actual_no_se_ensaya(owner, app_pimienta, agente, monkeypatch):
    doble = app_pimienta.extensions["boveda"]["motor"]
    monkeypatch.setattr(doble, "huella_estado", lambda: "constante")
    p = _destino_env(app_pimienta, agente)
    aprobar(owner, p["id"])
    doble.texto_mapa = doble.texto_mapa.replace(ENTORNO_TIENDA, ENTORNO_TIENDA.replace("ct: 201", "ct: 202"))
    assert owner.post(f"/propuestas/{p['id']}/ensayo").status_code == 409
    assert not any(c[0] == "ensayar_destino" for c in doble.llamadas)


def test_destino_con_ct_guardado_distinto_del_actual_no_se_aplica(owner, app_pimienta, agente, monkeypatch):
    doble = app_pimienta.extensions["boveda"]["motor"]
    monkeypatch.setattr(doble, "huella_estado", lambda: "constante")
    p = _destino_env(app_pimienta, agente)
    aprobar(owner, p["id"])
    html = owner.post(f"/propuestas/{p['id']}/ensayo").get_data(as_text=True)
    doble.texto_mapa = doble.texto_mapa.replace(ENTORNO_TIENDA, ENTORNO_TIENDA.replace("ct: 201", "ct: 202"))
    n_antes = len(doble.llamadas)
    assert owner.post(f"/propuestas/{p['id']}/aplicar", {"pendiente": pendiente_de(html)}).status_code == 409
    assert not any(c[0] in ("editar_mapa", "entregar_destino") for c in doble.llamadas[n_antes:])


# ── Revocar un testigo: sus propuestas abiertas se rechazan (encargo 8, BAJA 9) ──
def test_revocar_testigo_rechaza_sus_propuestas_abiertas(owner, app_pimienta, agente, almacen):
    p1 = proponer(app_pimienta, agente, PROPONER)
    otra = {**PROPONER, "datos": {**PROPONER["datos"], "servicio": "otro-svc", "ruta": "/opt/otro-svc/.env"}}
    p2 = proponer(app_pimienta, agente, otra)
    aprobar(owner, p2["id"])
    tid = next(t["id"] for t in almacen.testigos() if t["nombre"] == "orquestador-motor")
    assert owner.post(f"/agentes/testigos/{tid}/revocar").status_code == 302
    assert almacen.propuesta(p1["id"])["estado"] == "rechazada"
    assert almacen.propuesta(p2["id"])["estado"] == "rechazada"
    assert owner.post(f"/propuestas/{p1['id']}/aprobar", {"hash": p1["hash"]}).status_code == 409
    assert owner.post(f"/propuestas/{p2['id']}/ensayo").status_code == 409


def test_testigo_revocado_no_aprueba_ni_ensaya_aunque_una_propuesta_quedara_abierta(owner, app_pimienta, agente,
                                                                                   almacen):
    doble = app_pimienta.extensions["boveda"]["motor"]
    p = proponer(app_pimienta, agente, PROPONER)
    tid = next(t["id"] for t in almacen.testigos() if t["nombre"] == "orquestador-motor")
    almacen.revocar_testigo(tid)
    # Simula una propuesta que hubiera quedado abierta (la revocación ya la rechaza): ni se aprueba ni se ensaya.
    almacen.actualizar_propuesta(p["id"], estado="pendiente")
    assert aprobar(owner, p["id"]).status_code == 409
    almacen.actualizar_propuesta(p["id"], estado="aprobada", aprobada={
        "hash": p["hash"], "huella_estado": doble.huella_estado(), "por": "t", "cuando": "t"})
    assert owner.post(f"/propuestas/{p['id']}/ensayo").status_code == 409
    assert not any(c[0] == "ensayar_destino" for c in doble.llamadas)


# ── Propuestas retenidas: el dueño las ve marcadas y no las aprueba (encargo: oráculo de un bit) ──
def test_retenida_se_ve_sospechosa_y_no_se_aprueba(owner, app_pimienta, agente, almacen):
    v = VALORES_VAULT[0]
    r = app_pimienta.test_client().post(f"{BASE}/propuestas", json={
        "tipo": "programa", "motivo": "normal",
        "datos": {"servicio": "nuevo-svc", "ct": 230, "ruta": "/opt/" + v + "/.env", "variables": []}},
        headers={"Authorization": f"Bearer {agente}"})
    assert r.status_code == 201
    pid = r.get_json()["id"]
    html = owner.get(f"/propuestas/{pid}").get_data(as_text=True)
    assert "Sospechosa" in html and "ruta" in html and v not in html
    assert 'name="hash"' not in html                       # sin formulario de aprobar
    assert owner.post(f"/propuestas/{pid}/aprobar", {"hash": almacen.propuesta(pid)["hash"]}).status_code == 409
    assert owner.post(f"/propuestas/{pid}/ensayo").status_code == 409
    assert almacen.propuesta(pid)["retenida"] == 1
    assert owner.post(f"/propuestas/{pid}/rechazar").status_code == 302
    assert almacen.propuesta(pid)["estado"] == "rechazada"
