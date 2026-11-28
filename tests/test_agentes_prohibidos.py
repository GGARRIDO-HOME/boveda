"""BOVEDA_AGENTES_PROHIBIDOS: la lista de máquinas que los agentes no pueden usar sale de la
configuración, no del código. Sin variable: falla cerrado. Vacía: ninguna fija. Con valores:
esas. Las de `mundo: desarrollo` del registro siempre cuentan."""
import pytest

from boveda import agentes as AG
from boveda.config import ErrorConfig, agentes_prohibidos

BASE = "/api/agente/v1"


@pytest.fixture
def cfg(app_pimienta):
    return app_pimienta.extensions["boveda"]["motor"], app_pimienta.config["BOVEDA"]


@pytest.fixture
def tok(app_pimienta):
    _, t = app_pimienta.extensions["boveda"]["agentes"].crear_testigo("orquestador-motor", "proponer")
    return t


def proponer(app, tok, cuerpo):
    return app.test_client().post(f"{BASE}/propuestas", json=cuerpo, headers={"Authorization": f"Bearer {tok}"})


def programa(ct, nombre="svc-nuevo"):
    return {"tipo": "programa", "motivo": "prueba", "datos": {
        "servicio": nombre, "ct": ct, "ruta": "/opt/x/.env", "variables": []}}


# ── Parseo y validación de la variable ──────────────────────────────────────
def test_sin_variable_es_none():
    assert agentes_prohibidos(None) is None


def test_vacia_es_conjunto_vacio_no_none():
    assert agentes_prohibidos("") == frozenset()
    assert agentes_prohibidos(" , ") == frozenset()


def test_desde_entorno_vacia_no_es_sin_variable(monkeypatch, tmp_path):
    from boveda.config import Config
    monkeypatch.setenv("BOVEDA_AGENTES_PROHIBIDOS", "")
    assert Config.desde_entorno().agentes_prohibidos == frozenset()
    monkeypatch.delenv("BOVEDA_AGENTES_PROHIBIDOS")
    assert Config.desde_entorno().agentes_prohibidos is None
    monkeypatch.setenv("BOVEDA_AGENTES_PROHIBIDOS", "111,141")
    assert Config.desde_entorno().agentes_prohibidos == frozenset({"111", "141"})


def test_guests_y_nodos_validos():
    assert agentes_prohibidos("111,141") == frozenset({"111", "141"})
    assert agentes_prohibidos(" 111 , pve-2 ") == frozenset({"111", "pve-2"})


@pytest.mark.parametrize("malo", ["111;rm", "0111", "a b", "1234567", "-x", "111,\"x\""])
def test_token_invalido_es_error_de_arranque(malo):
    with pytest.raises(ErrorConfig):
        agentes_prohibidos(malo)


def test_ct_prohibido_por_nodo_y_por_guest_y_por_desarrollo(tmp_path):
    # El registro NO lleva `nodo`: el guest 230 vive en pve-2 según la topología de boveda.yaml.
    (tmp_path / "boveda.yaml").write_text("topologia:\n  nodo_por_defecto: nodo1\n  nodos: {230: pve-2}\n")
    topo = AG.topologia_de(tmp_path)
    desp = {"a": {"ct": 230}, "b": {"ct": 240, "mundo": "desarrollo"}, "c": {"ct": 250}}
    assert AG.ct_prohibido(230, desp, frozenset({"pve-2"}), topo)    # por nodo (topología)
    assert not AG.ct_prohibido(250, desp, frozenset({"pve-2"}), topo)  # en nodo1: el nodo no está en la lista
    assert AG.ct_prohibido(250, desp, frozenset({"250"}))            # por guest
    assert AG.ct_prohibido(240, desp, frozenset())                   # desarrollo, sin lista fija
    assert not AG.ct_prohibido(250, desp, frozenset())               # ninguna fija: pasa


# ── API: sin variable se niega en producción ────────────────────────────────
@pytest.mark.parametrize("cuerpo", [programa(230),
                                    {"tipo": "asignacion", "datos": {"programa": "p_0000000000000000",
                                                                    "variable": "X", "nuevo": {"nombre": "n1",
                                                                                              "modo": "interna"}}}])
def test_sin_variable_la_api_niega_con_error_claro(cfg, tok, app_pimienta, cuerpo):
    _, c = cfg
    c.agentes_prohibidos = None
    r = proponer(app_pimienta, tok, cuerpo)
    assert r.status_code == 503
    assert "BOVEDA_AGENTES_PROHIBIDOS" in r.get_json()["error"]
    assert app_pimienta.extensions["boveda"]["agentes"].propuestas() == []


def test_sin_variable_no_bloquea_las_rotaciones(cfg, tok, app_pimienta):
    _, c = cfg
    c.agentes_prohibidos = None
    ref = app_pimienta.extensions["boveda"]["agentes"].ref("secreto", "api_token")
    r = proponer(app_pimienta, tok, {"tipo": "rotacion", "datos": {"secreto": ref}})
    assert r.status_code == 201


def test_sin_variable_el_destino_tambien_se_niega(cfg, tok, app_pimienta):
    _, c = cfg
    c.agentes_prohibidos = None
    almacen = app_pimienta.extensions["boveda"]["agentes"]
    r = proponer(app_pimienta, tok, {"tipo": "destino", "datos": {
        "programa": almacen.ref("programa", "tienda"), "secreto": almacen.ref("secreto", "libre_jwt"),
        "formato": "fichero", "fichero": "/opt/tienda/x.txt"}})
    assert r.status_code == 503


# ── API: vacía no prohíbe ninguna fija, pero sí las de desarrollo ───────────
def test_vacia_no_prohibe_ninguna_fija(cfg, tok, app_pimienta):
    _, c = cfg
    c.agentes_prohibidos = frozenset()
    assert proponer(app_pimienta, tok, programa(111, "uno")).status_code == 201
    assert proponer(app_pimienta, tok, programa(141, "dos")).status_code == 201


def test_vacia_si_prohibe_las_de_desarrollo(cfg, tok, app_pimienta):
    _, c = cfg
    c.agentes_prohibidos = frozenset()
    assert proponer(app_pimienta, tok, programa(202, "tres")).status_code == 403   # notas: mundo desarrollo


# ── API: con valores, prohíbe esos ──────────────────────────────────────────
def test_con_valores_prohibe_esos(cfg, tok, app_pimienta):
    _, c = cfg
    c.agentes_prohibidos = frozenset({"555"})
    assert proponer(app_pimienta, tok, programa(555, "cuatro")).status_code == 403
    assert proponer(app_pimienta, tok, programa(111, "cinco")).status_code == 201   # 111 ya no es fija
    assert proponer(app_pimienta, tok, programa(202, "seis")).status_code == 403    # desarrollo sigue


# ── Dueño: si la variable falta al ensayar, también se para ─────────────────
def test_el_dueno_no_ensaya_sin_variable(cfg, tok, app_pimienta):
    from conftest import Navegador
    from test_agentes_web import aprobar, hash_visto  # noqa: F401
    _, c = cfg
    p = proponer(app_pimienta, tok, programa(230, "nuevo-x")).get_json()
    n = Navegador(app_pimienta)
    n.get("/salud")
    assert n.desbloquear().status_code == 302
    aprobar(n, p["id"])
    c.agentes_prohibidos = None
    r = n.post(f"/propuestas/{p['id']}/ensayo")
    assert r.status_code == 503
    assert "BOVEDA_AGENTES_PROHIBIDOS" in r.get_data(as_text=True)
