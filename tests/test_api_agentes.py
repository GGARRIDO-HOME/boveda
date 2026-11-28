"""API de agentes (paso 6, tarea 3): autenticación, alcance, límite, propuestas y
valores trampa. Con el doble del motor y la pimienta de las pruebas: las huellas que
la prueba busca son las REALES del vault del doble."""
import hashlib
import json
import re

import pytest

from boveda import agentes as AG
from boveda import seguridad as S
from boveda.config import Config
from conftest import FRASE, Navegador
from conftest_agentes import PIMIENTA, VALORES_VAULT

BASE = "/api/agente/v1"
REF = re.compile(r"^[sp]_[0-9a-f]{16}$")


def api(app, metodo, ruta, token=None, cuerpo=None, cliente=None):
    c = cliente or app.test_client()
    cab = {"Authorization": f"Bearer {token}"} if token else {}
    return c.open(ruta, method=metodo, headers=cab, json=cuerpo)


@pytest.fixture
def almacen(app_pimienta):
    return app_pimienta.extensions["boveda"]["agentes"]


@pytest.fixture
def tokens(almacen):
    _, proponer = almacen.crear_testigo("orquestador-motor", "proponer")
    _, leer = almacen.crear_testigo("lector", "leer")
    return {"proponer": proponer, "leer": leer}


def _ref(app, tipo, nombre):
    return app.extensions["boveda"]["agentes"].ref(tipo, nombre)


# ── 1. Autenticación ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("metodo,ruta", [("GET", "/salud"), ("GET", "/secretos"), ("GET", "/programas"),
                                         ("POST", "/propuestas")])
def test_sin_testigo_401(app_pimienta, metodo, ruta):
    r = api(app_pimienta, metodo, BASE + ruta, cuerpo={} if metodo == "POST" else None)
    assert r.status_code == 401
    assert "WWW-Authenticate" in r.headers
    assert "error" in r.get_json()


def test_testigo_inventado_401(app_pimienta, tokens):
    assert api(app_pimienta, "GET", BASE + "/salud", "bvda_inventado").status_code == 401
    assert api(app_pimienta, "GET", BASE + "/salud", "sin-prefijo").status_code == 401


def test_testigo_revocado_401(app_pimienta, almacen, tokens):
    assert api(app_pimienta, "GET", BASE + "/salud", tokens["leer"]).status_code == 200
    tid = next(t["id"] for t in almacen.testigos() if t["nombre"] == "lector")
    almacen.revocar_testigo(tid)
    assert api(app_pimienta, "GET", BASE + "/salud", tokens["leer"]).status_code == 401


def test_el_testigo_solo_vale_en_la_cabecera(app_pimienta, tokens):
    c = app_pimienta.test_client()
    assert c.get(f"{BASE}/salud?testigo={tokens['proponer']}").status_code == 401
    assert c.get(f"{BASE}/salud", headers={"X-Boveda-Testigo": tokens["proponer"]}).status_code == 401


def test_cookie_de_una_persona_desbloqueada_no_es_testigo(app_pimienta, estado):
    nav = Navegador(app_pimienta)
    nav.get("/salud")
    assert nav.desbloquear(FRASE).status_code == 302          # la persona SÍ está desbloqueada
    assert nav.c.get_cookie("boveda_sid") is not None
    assert nav.c.get(f"{BASE}/salud").status_code == 401
    assert nav.c.get(f"{BASE}/secretos").status_code == 401
    r = nav.c.post(f"{BASE}/propuestas", json={"tipo": "rotacion", "datos": {"secreto": "x"}})
    assert r.status_code == 401
    # Y sin cambiar ningún estado: no se ha creado ninguna propuesta
    assert app_pimienta.extensions["boveda"]["agentes"].propuestas() == []


# ── 2. Alcance ───────────────────────────────────────────────────────────────
def test_testigo_leer_no_puede_proponer(app_pimienta, tokens, almacen):
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["leer"],
            {"tipo": "rotacion", "datos": {"secreto": _ref(app_pimienta, "secreto", "api_token")}})
    assert r.status_code == 403
    assert almacen.propuestas() == []


def test_testigo_leer_si_puede_leer(app_pimienta, tokens):
    for ruta in ("/salud", "/secretos", "/programas"):
        assert api(app_pimienta, "GET", BASE + ruta, tokens["leer"]).status_code == 200


# ── 3. Lectura: refs opacas, sin valores ni huellas ──────────────────────────
def test_lectura_devuelve_refs_opacas_y_nada_del_valor(app_pimienta, tokens):
    r = api(app_pimienta, "GET", BASE + "/secretos", tokens["leer"])
    filas = r.get_json()
    assert {f["nombre"] for f in filas} >= {"api_token", "tienda_db", "libre_jwt"}
    assert all(REF.match(f["ref"]) and f["ref"].startswith("s_") for f in filas)
    tienda = api(app_pimienta, "GET", BASE + "/programas", tokens["leer"]).get_json()
    assert all(REF.match(p["ref"]) and p["ref"].startswith("p_") for p in tienda)


def test_asignaciones_y_donde_se_usa(app_pimienta, tokens):
    prog = _ref(app_pimienta, "programa", "tienda")
    d = api(app_pimienta, "GET", f"{BASE}/programas/{prog}", tokens["leer"]).get_json()
    assert {a["variable"] for a in d["asignaciones"]} == {"API_TOKEN", "DB_PASSWORD"}
    assert "LOG_LEVEL" in d["configuracion"]
    sec = _ref(app_pimienta, "secreto", "api_token")
    donde = api(app_pimienta, "GET", f"{BASE}/secretos/{sec}/donde", tokens["leer"]).get_json()
    assert donde and donde[0]["programa"] == prog and donde[0]["ct"] == 201


def test_ref_inventada_404(app_pimienta, tokens):
    r = api(app_pimienta, "GET", f"{BASE}/secretos/s_0000000000000000", tokens["leer"])
    assert r.status_code == 404
    assert api(app_pimienta, "GET", f"{BASE}/secretos/api_token", tokens["leer"]).status_code == 404


def test_respuestas_sin_valores_ni_huellas(app_pimienta, tokens):
    """Todas las lecturas, con y sin valores en la URL: nada de valor, huella ni longitud."""
    cuerpos = []
    for ruta in ("/salud", "/secretos", "/programas", f"/secretos/{_ref(app_pimienta, 'secreto', 'api_token')}",
                 f"/programas/{_ref(app_pimienta, 'programa', 'tienda')}"):
        cuerpos.append(api(app_pimienta, "GET", BASE + ruta, tokens["leer"]).get_data(as_text=True))
    todo = "\n".join(cuerpos)
    for v in VALORES_VAULT:
        assert v not in todo
        assert S.hp(v, PIMIENTA) not in todo
        assert hashlib.sha256(v.encode()).hexdigest()[:10] not in todo
    assert "longitud" not in todo and "huella" not in todo and "sha256" not in todo


# ── 4. Propuestas ────────────────────────────────────────────────────────────
def test_propuesta_de_programa_se_crea_pendiente(app_pimienta, tokens, almacen):
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], {
        "tipo": "programa", "motivo": "Servicio nuevo de pruebas",
        "datos": {"servicio": "nuevo-svc", "ct": 230, "ruta": "/opt/nuevo-svc/.env", "variables": ["PUERTO"]}})
    assert r.status_code == 201, r.get_data(as_text=True)
    cuerpo = r.get_json()
    assert cuerpo["estado"] == "pendiente" and re.match(r"^[0-9a-f]{64}$", cuerpo["hash"])
    g = api(app_pimienta, "GET", f"{BASE}/propuestas/{cuerpo['id']}", tokens["proponer"]).get_json()
    assert "datos" not in g and "motivo" not in g and g["hash"] == cuerpo["hash"]
    # Solo el testigo que la creó la ve
    assert api(app_pimienta, "GET", f"{BASE}/propuestas/{cuerpo['id']}", tokens["leer"]).status_code == 404


@pytest.mark.parametrize("ct", [111, 141, 202])
def test_maquinas_prohibidas_como_programa_403(app_pimienta, tokens, almacen, ct):
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], {
        "tipo": "programa", "datos": {"servicio": "x-svc", "ct": ct, "ruta": "/opt/x/.env", "variables": []}})
    assert r.status_code == 403
    assert almacen.propuestas() == []


def test_destino_a_maquina_de_agentes_403(app_pimienta, tokens):
    prog_notas = _ref(app_pimienta, "programa", "notas")
    sec = _ref(app_pimienta, "secreto", "libre_jwt")
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], {
        "tipo": "destino", "datos": {"programa": prog_notas, "secreto": sec, "formato": "fichero",
                                     "fichero": "/opt/notas/secreto.txt"}})
    assert r.status_code == 403


def test_asignacion_a_programa_de_desarrollo_403(app_pimienta, tokens):
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], {
        "tipo": "asignacion", "datos": {"programa": _ref(app_pimienta, "programa", "notas"),
                                        "variable": "NOTAS_KEY", "nuevo": {"nombre": "notas_clave", "modo": "interna"}}})
    assert r.status_code == 403


def test_campos_de_mas_y_tipos_malos_400(app_pimienta, tokens):
    datos = {"servicio": "x-svc", "ct": 230, "ruta": "/opt/x/.env", "variables": []}
    malos = [{"tipo": "programa", "datos": datos, "valor": "algo"},          # campo de más en el cuerpo
             {"tipo": "programa", "datos": "texto"},                          # datos no es un objeto
             {"tipo": "programa", "datos": {**datos, "ct": "230; rm -rf"}},   # ct no numérico
             {"tipo": "programa", "datos": {**datos, "extra": 1}}]            # campo de más en datos
    for cuerpo in malos:
        assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], cuerpo).status_code == 400, cuerpo


def test_un_secreto_nuevo_no_admite_valor(app_pimienta, tokens):
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], {
        "tipo": "asignacion", "datos": {"programa": _ref(app_pimienta, "programa", "tienda"), "variable": "NUEVO",
                                        "nuevo": {"nombre": "nuevo_s", "modo": "interna", "valor": "algo-secreto"}}})
    assert r.status_code == 400


def test_sin_pimienta_no_se_admite_ninguna_propuesta(app, tokens_app):
    r = api(app, "POST", BASE + "/propuestas", tokens_app, {
        "tipo": "rotacion", "datos": {"secreto": _ref(app, "secreto", "api_token")}})
    assert r.status_code == 503


@pytest.fixture
def tokens_app(app):
    _, t = app.extensions["boveda"]["agentes"].crear_testigo("orquestador-motor", "proponer")
    return t


# ── 5. Valores trampa: ninguna respuesta de la API los devuelve ─────────────
@pytest.mark.parametrize("trampa_en", ["ruta", "motivo", "servicio", "nombre_nuevo", "variables"])
def test_valor_del_vault_nunca_llega_a_la_respuesta_ni_al_almacen(app_pimienta, tokens, almacen, trampa_en):
    v = VALORES_VAULT[0]
    datos = {"servicio": "x-svc", "ct": 230, "ruta": "/opt/x/.env", "variables": []}
    motivo = "motivo normal"
    if trampa_en == "ruta":
        datos["ruta"] = "/opt/" + v + "/.env"
    elif trampa_en == "servicio":
        datos["servicio"] = v                 # no es un nombre de servicio: se rechaza por forma
    elif trampa_en == "variables":
        datos["variables"] = ["PUERTO"]
        datos["ruta"] = "/opt/x/" + v
    elif trampa_en == "motivo":
        motivo = "copiado: " + v
    if trampa_en == "nombre_nuevo":
        cuerpo = {"tipo": "asignacion", "motivo": motivo, "datos": {
            "programa": _ref(app_pimienta, "programa", "tienda"), "variable": "NUEVO",
            "nuevo": {"nombre": v, "modo": "interna"}}}
    else:
        cuerpo = {"tipo": "programa", "motivo": motivo, "datos": datos}
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], cuerpo)
    assert r.status_code in (201, 400), r.status_code
    assert v not in r.get_data(as_text=True)
    # ni en el fichero de propuestas ni en la auditoría
    assert v not in (almacen.fichero.read_text() if almacen.fichero.exists() else "")
    audit = app_pimienta.extensions["boveda"]["auditoria"].leer()
    assert v not in json.dumps(audit, ensure_ascii=False)


def test_limite_de_peticiones_por_testigo(app_pimienta, tokens):
    for _ in range(60):
        assert api(app_pimienta, "GET", BASE + "/salud", tokens["leer"]).status_code == 200
    r = api(app_pimienta, "GET", BASE + "/salud", tokens["leer"])
    assert r.status_code == 429
    # El límite es por testigo: el otro sigue pudiendo
    assert api(app_pimienta, "GET", BASE + "/salud", tokens["proponer"]).status_code == 200


def test_auditoria_del_testigo_sin_valores(app_pimienta, tokens):
    api(app_pimienta, "GET", BASE + "/secretos", tokens["leer"])
    api(app_pimienta, "GET", BASE + "/salud", None)
    audit = app_pimienta.extensions["boveda"]["auditoria"].leer()
    filas = [a for a in audit if a["accion"] == "api-agente"]
    assert any(a["quien"] == "agente:lector" and a["ruta"] == "/api/agente/v1/secretos" for a in filas)
    assert any(a["quien"] == "sin-testigo" and a["codigo"] == 401 for a in filas)
    texto = json.dumps(filas)
    assert "bvda_" not in texto
    for v in VALORES_VAULT:
        assert v not in texto


def test_el_token_no_se_guarda_en_claro(app_pimienta, almacen):
    _, token = almacen.crear_testigo("otro", "leer")
    assert token not in almacen.fichero.read_text()
    assert almacen.verificar(token) is not None


# ── 6. Todas las rutas de la API, descubiertas, con valores trampa ──────────
def _rutas_api(app):
    return sorted((r for r in app.url_map.iter_rules() if r.rule.startswith(BASE)), key=lambda r: r.rule)


def test_la_prueba_descubre_las_rutas_de_la_api(app_pimienta):
    """Si alguien añade una ruta, esta prueba la recorre sola: no hay lista a mano."""
    rutas = _rutas_api(app_pimienta)
    assert len(rutas) >= 9
    assert {"api_agentes.salud", "api_agentes.proponer", "api_agentes.secreto_donde"} <= \
        {r.endpoint for r in rutas}


def test_ninguna_ruta_de_la_api_devuelve_valor_huella_ni_500(app_pimienta, tokens):
    """Recorre TODAS las rutas registradas, con cada método, con cada alcance y sin
    testigo, con valores del vault como argumento (en la URL) y en el cuerpo. Ninguna
    respuesta puede traer un valor, su huella o su longitud, ni fallar con 500."""
    app = app_pimienta
    trampa = VALORES_VAULT[0]
    ref_real = {"secreto": _ref(app, "secreto", "api_token"), "programa": _ref(app, "programa", "tienda")}
    cuerpo = {"tipo": "destino", "motivo": "copiado " + VALORES_VAULT[1],
              "datos": {"programa": trampa, "secreto": trampa, "formato": "fichero", "fichero": "/x",
                        "clave": VALORES_VAULT[2], "nota": VALORES_VAULT[1]}}
    fingerprints = [S.hp(v, PIMIENTA) for v in VALORES_VAULT] + \
                   [hashlib.sha256(v.encode()).hexdigest()[:10] for v in VALORES_VAULT]
    vistas = 0
    for rule in _rutas_api(app):
        url_trampa = re.sub(r"<[^>]+>", trampa, rule.rule)
        url_real = re.sub(r"<ref>", ref_real["programa" if "programa" in rule.rule else "secreto"], rule.rule)
        for url in {url_trampa, url_real}:
            for metodo in sorted(rule.methods - {"HEAD", "OPTIONS"}):
                for tok in (None, tokens["leer"], tokens["proponer"]):
                    r = api(app, metodo, url, tok, cuerpo if metodo == "POST" else None)
                    vistas += 1
                    texto = r.get_data(as_text=True)
                    assert r.status_code < 500, (metodo, url, r.status_code)
                    for v in VALORES_VAULT:
                        assert v not in texto, (metodo, url)
                    for fp in fingerprints:
                        assert fp not in texto, (metodo, url)
                    assert "longitud" not in texto and "huella" not in texto, (metodo, url)
    assert vistas >= 30      # 39 combinaciones hoy: si baja de aquí, la prueba ya no cubre nada


def test_metodo_no_permitido_405_en_json(app_pimienta, tokens):
    for rule in _rutas_api(app_pimienta):
        for metodo in ("PUT", "DELETE", "PATCH"):
            if metodo not in rule.methods:
                url = re.sub(r"<[^>]+>", "x", rule.rule)
                r = api(app_pimienta, metodo, url, tokens["proponer"])
                assert r.status_code in (404, 405), (metodo, url)
                assert "error" in r.get_json()


# ── 7. Oráculo de valores por lotes (encargo 8, MEDIA 1) ─────────────────────
def _programa_con_ruta(ruta: str) -> dict:
    return {"tipo": "programa", "motivo": "normal",
            "datos": {"servicio": "x-svc", "ct": 230, "ruta": ruta, "variables": []}}


def test_lote_con_un_valor_del_vault_no_distingue_acierto_de_fallo(app_pimienta, tokens, almacen):
    """El ataque de 10 000 candidatos en un campo que no admite el tipo: con o sin un valor real del vault,
    la respuesta es la misma (status y cuerpo). Antes, el valor se miraba antes de validar la forma."""
    relleno = [f"c{i:07d}" for i in range(10000)]
    casos = {
        "sin acierto": {"x": relleno},
        "con un acierto": {"x": relleno + [VALORES_VAULT[1]]},
        "troceado en una cadena": {"x": " ".join(relleno + [VALORES_VAULT[0]])},
    }
    respuestas = {}
    for nombre, datos in casos.items():
        r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], {"tipo": "rotacion", "datos": datos})
        respuestas[nombre] = (r.status_code, r.get_json())
    assert len({repr(x) for x in respuestas.values()}) == 1, respuestas
    assert almacen.propuestas() == []


def _forma(r):
    """Código, cabeceras (sin la fecha) y cuerpo, con los campos que son por definición distintos (id y
    hash cambian con el contenido guardado): lo demás tiene que ser idéntico."""
    cabeceras = sorted((k, v) for k, v in r.headers.items() if k not in ("Date",))
    cuerpo = {k: ("<id>" if k == "id" else "<hash>" if k == "hash" else v) for k, v in r.get_json().items()}
    return r.status_code, cabeceras, cuerpo


def test_bien_formada_con_o_sin_valor_da_la_misma_respuesta(app_pimienta, tokens):
    v = VALORES_VAULT[0]
    limpia = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"],
                 _programa_con_ruta("/opt/x/.env"))
    con_valor = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"],
                    _programa_con_ruta("/opt/" + v + "/.env"))
    con_valor_en_motivo = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"],
                              {**_programa_con_ruta("/opt/x/.env"), "motivo": "copiado " + VALORES_VAULT[1]})
    assert _forma(limpia) == _forma(con_valor) == _forma(con_valor_en_motivo)
    assert limpia.get_json()["estado"] == "pendiente"


def test_la_retenida_se_guarda_sin_el_valor_y_el_agente_la_ve_pendiente(app_pimienta, tokens, almacen):
    v = VALORES_VAULT[0]
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], _programa_con_ruta("/opt/" + v + "/.env"))
    pid = r.get_json()["id"]
    p = almacen.propuesta(pid)
    assert p["retenida"] == 1 and p["estado"] == "pendiente" and AG.campos_retenidos(p["datos"], p["motivo"]) == ["ruta"]
    assert v not in json.dumps(p, ensure_ascii=False)
    assert v not in (almacen.fichero.read_text() if almacen.fichero.exists() else "")
    g = api(app_pimienta, "GET", BASE + f"/propuestas/{pid}", tokens["proponer"]).get_json()
    assert g["estado"] == "pendiente" and v not in json.dumps(g, ensure_ascii=False)
    lista = api(app_pimienta, "GET", BASE + "/propuestas", tokens["proponer"]).get_json()
    assert [x["estado"] for x in lista] == ["pendiente"]
    assert any(a["accion"] == "propuesta-con-valor"
               for a in app_pimienta.extensions["boveda"]["auditoria"].leer())


def test_el_hash_no_se_puede_recalcular_sin_la_clave(app_pimienta, tokens, almacen):
    """Con un digest simple, el agente calcularía el hash de su propuesta limpia y sabría si era un valor."""
    pid = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"],
              _programa_con_ruta("/opt/x/.env")).get_json()["id"]
    import hmac
    p = almacen.propuesta(pid)
    canon = json.dumps({"id": pid, "tipo": p["tipo"], "datos": p["datos"], "motivo": p["motivo"]}, sort_keys=True,
                       separators=(",", ":"), ensure_ascii=False)
    # El hash es exactamente el HMAC con la clave de la bóveda sobre el canónico con el id...
    assert p["hash"] == hmac.new(almacen._clave_ids(), f"propuesta:{canon}".encode("utf-8"), hashlib.sha256).hexdigest()
    # ...y no es el digest simple de ese mismo canónico.
    assert p["hash"] != hashlib.sha256(canon.encode("utf-8")).hexdigest()
    assert re.match(r"^[0-9a-f]{64}$", p["hash"])


def test_dos_aciertos_no_bloquean(app_pimienta, tokens, almacen):
    cuerpo = _programa_con_ruta("/opt/" + VALORES_VAULT[0] + "/.env")
    for _ in range(2):
        api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], cuerpo)
    assert api(app_pimienta, "GET", BASE + "/salud", tokens["proponer"]).status_code == 200


def test_el_numero_de_aciertos_es_configurable(monkeypatch):
    monkeypatch.delenv("BOVEDA_AGENTES_ACIERTOS", raising=False)
    assert Config.desde_entorno().agentes_aciertos == 3
    monkeypatch.setenv("BOVEDA_AGENTES_ACIERTOS", "5")
    assert Config.desde_entorno().agentes_aciertos == 5


# ── 8. Máquinas prohibidas: el nodo sale de la topología de boveda.yaml (encargo 8, MEDIA 2) ──
def _config_con_topologia(app, tmp_path, fijos, escribir_yaml: bool):
    if escribir_yaml:
        (tmp_path / "boveda.yaml").write_text("topologia:\n  nodo_por_defecto: nodo1\n  nodos: {230: nodo2}\n")
    cfg: Config = app.config["BOVEDA"]
    cfg.agentes_prohibidos, cfg.datos = frozenset(fijos), tmp_path
    return cfg


def test_nodo_prohibido_se_resuelve_con_la_topologia_real(app_pimienta, tokens, almacen, tmp_path):
    _config_con_topologia(app_pimienta, tmp_path, {"nodo2"}, escribir_yaml=True)
    en_nodo2 = {"tipo": "programa", "motivo": "normal",
               "datos": {"servicio": "x-svc", "ct": 230, "ruta": "/opt/x/.env", "variables": []}}
    assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], en_nodo2).status_code == 403
    en_nodo1 = {**en_nodo2, "datos": {**en_nodo2["datos"], "ct": 250}}
    assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], en_nodo1).status_code == 201
    assert len(almacen.propuestas()) == 1


@pytest.mark.parametrize("sin_yaml", [True, False], ids=["boveda.yaml-ausente", "raiz-sin-configurar"])
def test_lista_con_nodos_sin_topologia_legible_falla_cerrado(app_pimienta, tokens, almacen, tmp_path, sin_yaml):
    raiz = tmp_path if not sin_yaml else None
    if raiz is not None:
        _config_con_topologia(app_pimienta, raiz, {"nodo2"}, escribir_yaml=False)
    else:
        cfg = app_pimienta.config["BOVEDA"]
        cfg.agentes_prohibidos, cfg.datos = frozenset({"nodo2"}), None
    cuerpo = {"tipo": "programa", "motivo": "normal",
              "datos": {"servicio": "x-svc", "ct": 250, "ruta": "/opt/x/.env", "variables": []}}
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], cuerpo)
    assert r.status_code == 503 and "topología" in r.get_json()["error"]
    assert almacen.propuestas() == []


def test_guest_sin_nodo_declarado_y_sin_defecto_falla_cerrado(app_pimienta, tokens, almacen, tmp_path):
    """La topología se lee bien, pero no dice en qué nodo vive el guest 250 (ni hay nodo por defecto)."""
    (tmp_path / "boveda.yaml").write_text("topologia:\n  nodos: {230: nodo2}\n")
    cfg = app_pimienta.config["BOVEDA"]
    cfg.agentes_prohibidos, cfg.datos = frozenset({"nodo2"}), tmp_path
    cuerpo = {"tipo": "programa", "motivo": "normal",
              "datos": {"servicio": "x-svc", "ct": 250, "ruta": "/opt/x/.env", "variables": []}}
    assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], cuerpo).status_code == 503
    assert almacen.propuestas() == []


def test_ct_prohibido_no_mira_nodo_en_el_registro():
    """El registro no lleva `nodo`: un despliegue con ese campo no prohíbe nada por nodo."""
    desp = {"a": {"ct": 230, "nodo": "nodo2"}}
    assert not AG.ct_prohibido(230, desp, frozenset({"111"}), {"nodo_por_defecto": None, "nodos": {}})


def test_detalle_de_retenida_identico_al_de_una_normal(app_pimienta, tokens):
    """El agente no puede saber, leyendo el detalle, si su propuesta se retuvo: solo cambian id, hash y fechas."""
    v = VALORES_VAULT[0]
    normal = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], _programa_con_ruta("/opt/x/.env")).get_json()
    retenida = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"],
                   _programa_con_ruta("/opt/" + v + "/.env")).get_json()
    dn = api(app_pimienta, "GET", BASE + f"/propuestas/{normal['id']}", tokens["proponer"])
    dr = api(app_pimienta, "GET", BASE + f"/propuestas/{retenida['id']}", tokens["proponer"])
    assert dn.status_code == dr.status_code == 200
    assert dn.headers.get("Cache-Control") == dr.headers.get("Cache-Control")
    jn, jr = dn.get_json(), dr.get_json()
    assert set(jn) == set(jr) == {"id", "tipo", "estado", "creada", "hash"}
    assert jn["tipo"] == jr["tipo"] and jn["estado"] == jr["estado"] == "pendiente"
    assert v not in dr.get_data(as_text=True)
    # La lista también: sin datos, y las dos iguales en estado.
    lista = api(app_pimienta, "GET", BASE + "/propuestas", tokens["proponer"]).get_json()
    assert all(set(x) == {"id", "tipo", "estado", "creada", "hash"} for x in lista)
