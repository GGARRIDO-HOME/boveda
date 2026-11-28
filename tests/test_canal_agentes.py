"""Canal de agentes (paso 8, arreglo 4): el segundo listener, solo para `/api/agente/` y solo para nodos
etiquetados. Tres garantías, cada una con su prueba: (1) una ruta de personas no llega a la aplicación;
(2) un nodo sin etiqueta de agente no pasa, aunque mande cabeceras de persona; (3) con etiqueta y testigo,
la API responde. El canal está apagado por defecto y falla cerrado."""
import pytest
from werkzeug.test import Client

from boveda.canal_agentes import CanalAgentes
from boveda.config import Config, ErrorConfig
from boveda.app import create_app
from boveda.nodos_agentes import Nodos
from conftest import hacer_config
from conftest_agentes import PIMIENTA

AGENTE = "100.101.2.3"       # nodo etiquetado tag:agentes
PERSONA = "100.101.9.9"      # portátil de una persona: etiqueta distinta, o ninguna
ETIQUETA = "tag:agentes"
BASE = "/api/agente/v1"


def fake_whois(mapa):
    """whois falso: `mapa` es {ip: {"Node": {...}}} o una excepción."""
    llamadas = []

    def whois(ip):
        llamadas.append(ip)
        valor = mapa.get(ip)
        if isinstance(valor, Exception):
            raise valor
        if valor is None:
            raise RuntimeError("sin nodo")
        return valor
    whois.llamadas = llamadas
    return whois


NODO_AGENTE = {"Node": {"Name": "orquestador.tailnet", "Tags": [ETIQUETA]}}
NODO_PERSONA = {"Node": {"Name": "portatil", "Tags": ["tag:persona"]}}


class Reloj:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


# ── 1. Configuración: apagado por defecto y falla cerrado ───────────────────

def test_apagado_por_defecto(monkeypatch):
    for v in ("BOVEDA_AGENTES_NODOS", "BOVEDA_AGENTES_ESCUCHA"):
        monkeypatch.delenv(v, raising=False)
    c = Config.desde_entorno()
    assert c.agentes_nodos == () and c.agentes_escucha == ""
    c.comprobar_agentes()                       # no hace nada


@pytest.mark.parametrize("nodos,escucha,motivo", [
    ("tag:agentes", "", "Falta BOVEDA_AGENTES_ESCUCHA"),
    ("", "100.101.2.3:8472", "sin BOVEDA_AGENTES_NODOS"),
    ("tag:agentes", "10.20.30.10:8472", "no es una IP de la tailnet"),
    ("tag:agentes", "127.0.0.1:8472", "no es una IP de la tailnet"),
    ("tag:agentes", "0.0.0.0:8472", "no es una IP de la tailnet"),
    ("tag:agentes", "100.101.2.3", "IP:puerto"),
    ("tag:agentes", "100.101.2.3:8470", "el puerto tiene que estar libre"),
    ("tag:agentes", "100.101.2.3:99999", "el puerto tiene que estar libre"),
])
def test_configuracion_mala_no_arranca(nodos, escucha, motivo):
    c = Config(agentes_nodos=(ETIQUETA,) if nodos else (), agentes_escucha=escucha)
    with pytest.raises(ErrorConfig, match=motivo):
        c.comprobar_agentes()


def test_modo_taller_no_abre_el_canal():
    c = Config(modo="taller", sin_tailscale=True, agentes_nodos=(ETIQUETA,), agentes_escucha="100.101.2.3:8472")
    with pytest.raises(ErrorConfig, match="producción"):
        c.comprobar_agentes()


@pytest.mark.parametrize("escucha", ["100.101.2.3:8472", "[fd7a:115c:a1e0::5]:8472"])
def test_escucha_en_la_tailnet_se_acepta(escucha):
    c = Config(agentes_nodos=(ETIQUETA,), agentes_escucha=escucha)
    c.comprobar_agentes()
    host, puerto = c.escucha_agentes()
    assert puerto == 8472 and host in ("100.101.2.3", "fd7a:115c:a1e0::5")


def test_etiqueta_mal_formada_es_error_de_arranque(monkeypatch):
    monkeypatch.setenv("BOVEDA_AGENTES_NODOS", "orquestador")
    with pytest.raises(ErrorConfig, match="etiqueta de Tailscale"):
        Config.desde_entorno()


def test_varias_etiquetas_se_leen_separadas_por_coma(monkeypatch):
    monkeypatch.setenv("BOVEDA_AGENTES_NODOS", "tag:agentes, tag:otro")
    assert Config.desde_entorno().agentes_nodos == ("tag:agentes", "tag:otro")


# ── 2. Identidad del nodo ───────────────────────────────────────────────────

def test_nodo_con_etiqueta_de_agente_pasa_y_da_su_nombre():
    n = Nodos([ETIQUETA], Reloj(), whois=fake_whois({AGENTE: NODO_AGENTE}))
    assert n.comprobar(AGENTE) == (True, "orquestador.tailnet")


def test_nodo_de_persona_no_pasa():
    n = Nodos([ETIQUETA], Reloj(), whois=fake_whois({PERSONA: NODO_PERSONA}))
    admitido, motivo = n.comprobar(PERSONA)
    assert not admitido and "no tiene una etiqueta de agente" in motivo


def test_fallo_de_whois_no_deja_pasar():
    n = Nodos([ETIQUETA], Reloj(), whois=fake_whois({AGENTE: RuntimeError("tailscaled caído")}))
    assert n.comprobar(AGENTE) == (False, "no se pudo identificar el nodo")


@pytest.mark.parametrize("ip", ["127.0.0.1", "::1", "0.0.0.0", "no-es-ip"])
def test_loopback_y_direcciones_raras_ni_se_preguntan(ip):
    w = fake_whois({})
    n = Nodos([ETIQUETA], Reloj(), whois=w)
    assert n.comprobar(ip)[0] is False
    assert w.llamadas == []


def test_respuesta_de_whois_sin_etiquetas_validas_no_pasa():
    n = Nodos([ETIQUETA], Reloj(), whois=fake_whois({AGENTE: {"Node": {"Tags": "tag:agentes"}}}))
    assert n.comprobar(AGENTE)[0] is False


def test_el_acierto_se_cachea_un_minuto_y_no_el_fallo():
    reloj = Reloj()
    w = fake_whois({AGENTE: NODO_AGENTE, PERSONA: NODO_PERSONA})
    n = Nodos([ETIQUETA], reloj, whois=w)
    n.comprobar(AGENTE); n.comprobar(AGENTE)
    assert w.llamadas == [AGENTE]
    reloj.t += 61
    n.comprobar(AGENTE)
    assert w.llamadas == [AGENTE, AGENTE]
    n.comprobar(PERSONA); n.comprobar(PERSONA)
    assert w.llamadas.count(PERSONA) == 2          # un rechazo no se cachea


# ── 3. El envoltorio WSGI: ruta y nodo antes que nada ───────────────────────

def _app_que_recuerda(visto):
    def app(environ, start_response):
        visto.append(dict(environ))
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"dentro"]
    return app


def test_ruta_de_personas_responde_404_sin_preguntar_quien_es():
    visto, w = [], fake_whois({AGENTE: NODO_AGENTE})
    c = Client(CanalAgentes(_app_que_recuerda(visto), Nodos([ETIQUETA], Reloj(), whois=w)))
    r = c.get("/", environ_base={"REMOTE_ADDR": AGENTE})
    assert r.status_code == 404 and visto == [] and w.llamadas == []
    r = c.get("/agentes", environ_base={"REMOTE_ADDR": AGENTE})
    assert r.status_code == 404 and visto == []


def test_api_de_un_nodo_de_persona_403_y_sin_entrar():
    visto = []
    c = Client(CanalAgentes(_app_que_recuerda(visto), Nodos([ETIQUETA], Reloj(), whois=fake_whois({PERSONA: NODO_PERSONA}))))
    r = c.get(BASE + "/salud", environ_base={"REMOTE_ADDR": PERSONA})
    assert r.status_code == 403 and visto == []


def test_nodo_de_agente_entra_y_la_app_lo_ve_marcado_por_el_envoltorio():
    visto = []
    c = Client(CanalAgentes(_app_que_recuerda(visto), Nodos([ETIQUETA], Reloj(), whois=fake_whois({AGENTE: NODO_AGENTE}))))
    r = c.get(BASE + "/salud", environ_base={"REMOTE_ADDR": AGENTE})
    assert r.status_code == 200 and visto[0]["boveda.canal"] == "agentes" and visto[0]["boveda.nodo"] == "orquestador.tailnet"


def test_una_cabecera_no_crea_la_marca_del_canal():
    visto = []
    c = Client(CanalAgentes(_app_que_recuerda(visto), Nodos([ETIQUETA], Reloj(), whois=fake_whois({PERSONA: NODO_PERSONA}))))
    r = c.get(BASE + "/salud", headers={"boveda.canal": "agentes", "Tailscale-User-Login": "ana@"},
              environ_base={"REMOTE_ADDR": PERSONA})
    assert r.status_code == 403 and visto == []


# ── 4. La aplicación real detrás del canal ──────────────────────────────────

@pytest.fixture
def web(estado, doble, reloj, desbloqueo_simulado, monkeypatch):
    """La bóveda con pimienta y con login de Tailscale exigido (como en producción)."""
    ruta = estado / "pimienta"
    ruta.write_bytes(PIMIENTA)
    cfg = hacer_config(estado, pimienta=ruta, logins=("ana@",))
    return create_app(cfg, motor=doble, reloj=reloj)


@pytest.fixture
def testigo(web):
    _, t = web.extensions["boveda"]["agentes"].crear_testigo("orquestador-motor", "leer")
    return t


def _canal(web, mapa):
    return Client(CanalAgentes(web, Nodos([ETIQUETA], Reloj(), whois=fake_whois(mapa))))


def test_agente_con_testigo_lee_la_api_por_el_canal(web, testigo):
    c = _canal(web, {AGENTE: NODO_AGENTE})
    r = c.get(BASE + "/salud", headers={"Authorization": f"Bearer {testigo}"}, environ_base={"REMOTE_ADDR": AGENTE})
    assert r.status_code == 200 and "motor_anclado" in r.get_json()


def test_agente_sin_testigo_401(web):
    c = _canal(web, {AGENTE: NODO_AGENTE})
    r = c.get(BASE + "/salud", environ_base={"REMOTE_ADDR": AGENTE})
    assert r.status_code == 401


def test_cabecera_de_persona_falsificada_no_abre_el_canal(web):
    # Sin testigo, un nodo de agente que dice ser `ana@` sigue en 401: la cabecera no cuenta.
    c = _canal(web, {AGENTE: NODO_AGENTE})
    r = c.get(BASE + "/salud", headers={"Tailscale-User-Login": "ana@"}, environ_base={"REMOTE_ADDR": AGENTE})
    assert r.status_code == 401


def test_nodo_de_agente_no_llega_a_la_web_de_personas(web, testigo):
    c = _canal(web, {AGENTE: NODO_AGENTE})
    for ruta in ("/", "/agentes", "/salud", "/secretos", "/arranque"):
        r = c.get(ruta, headers={"Authorization": f"Bearer {testigo}"}, environ_base={"REMOTE_ADDR": AGENTE})
        assert r.status_code == 404, ruta


def test_persona_con_testigo_no_entra_por_el_canal(web, testigo):
    c = _canal(web, {PERSONA: NODO_PERSONA})
    r = c.get(BASE + "/salud", headers={"Authorization": f"Bearer {testigo}"}, environ_base={"REMOTE_ADDR": PERSONA})
    assert r.status_code == 403


def test_en_la_web_de_personas_sin_login_de_tailscale_403(web, testigo):
    # El listener de personas (loopback, tras `tailscale serve`) sigue exigiendo el login. Un nodo de agente
    # que llegue ahí no tiene login: 403, aunque lleve testigo.
    r = web.test_client().get(BASE + "/salud", headers={"Authorization": f"Bearer {testigo}"})
    assert r.status_code == 403
    r = web.test_client().get(BASE + "/salud", headers={"Tailscale-User-Login": "intruso@", "Authorization": f"Bearer {testigo}"})
    assert r.status_code == 403


def test_persona_sin_testigo_no_llega_a_la_api(web):
    r = web.test_client().get(BASE + "/salud", headers={"Tailscale-User-Login": "ana@"})
    assert r.status_code == 401


# ── 5. Segunda barrera: la app solo deja pasar lo que enruta a la API de agentes ───

@pytest.mark.parametrize("ruta", [
    "/api/agente/../desbloquear",
    "/api/agente/%2e%2e/desbloquear",
    "/api/agente//x",
    "/api/agente/%2e%2e/%2e%2e/salud",
])
def test_ruta_con_prefijo_de_agente_que_no_es_la_api_no_llega_a_personas(web, ruta):
    # Por el canal (con su envoltorio): el prefijo pasa el filtro de la cruda, y la app tiene que negarse.
    c = _canal(web, {AGENTE: NODO_AGENTE})
    r = c.get(ruta, environ_base={"REMOTE_ADDR": AGENTE})
    assert r.status_code == 404


@pytest.mark.parametrize("ruta", ["/desbloquear", "/salud", "/agentes", "/arranque", "/"])
def test_marca_de_canal_puesta_a_mano_no_abre_rutas_de_personas(web, ruta):
    # Sin pasar por el envoltorio: el entorno lleva la marca del canal. La app tiene que negarse igual.
    r = web.test_client().get(ruta, environ_overrides={"boveda.canal": "agentes", "boveda.nodo": "falso"})
    assert r.status_code == 404
