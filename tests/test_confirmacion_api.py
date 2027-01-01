"""Cuarentena silenciosa (confirmación por lectura, punto 5): sin revocación automática ni cambio de respuesta
tras los aciertos; techo diario por testigo con el mismo 429; vista del dueño."""
from conftest_agentes import VALORES_VAULT
from test_agentes_web import owner  # noqa: F401
from test_api_agentes import BASE, almacen, api, tokens  # noqa: F401


def _cuerpo(ruta="/opt/x/.env", motivo="motivo normal"):
    return {"tipo": "programa", "motivo": motivo,
            "datos": {"servicio": "x-svc", "ct": 230, "ruta": ruta, "variables": []}}


def _forma(r):
    """Código, cabeceras (sin la fecha) y las claves y tipos del cuerpo. id y hash cambian por definición."""
    cabeceras = sorted((k, v) for k, v in r.headers.items() if k != "Date")
    cuerpo = r.get_json()
    return r.status_code, cabeceras, sorted(cuerpo) if isinstance(cuerpo, dict) else cuerpo


def test_la_secuencia_de_un_agente_que_acierta_es_la_de_uno_que_no(app_pimienta, tokens, almacen):
    _, otro = almacen.crear_testigo("silencioso", "proponer")
    con_aciertos = [_cuerpo(ruta="/opt/" + VALORES_VAULT[i % 3] + "/.env") for i in range(3)] + [_cuerpo()] * 3
    sin_aciertos = [_cuerpo()] * 6
    a = [_forma(api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], c)) for c in con_aciertos]
    b = [_forma(api(app_pimienta, "POST", BASE + "/propuestas", otro, c)) for c in sin_aciertos]
    assert a == b
    assert all(f[0] == 201 for f in a)
    # Sigue vivo: ni 401 ni revocación, y su cuarentena se ve en el almacén.
    assert api(app_pimienta, "GET", BASE + "/salud", tokens["proponer"]).status_code == 200
    t = next(t for t in almacen.testigos() if t["nombre"] == "orquestador-motor")
    assert t["revocado"] is None and t["cuarentena"] == 1 and t["aciertos"] == 3
    # Sus propuestas (incluidas las que no llevaban valor, tras la cuarentena) quedan retenidas; las del otro no.
    assert all(p["retenida"] == 1 for p in almacen.propuestas(t["id"]))
    assert all(p["retenida"] == 0 for p in almacen.propuestas(next(x["id"] for x in almacen.testigos() if x["nombre"] == "silencioso")))


def test_la_cuarentena_no_aprueba_lo_suyo(app_pimienta, tokens, almacen, owner):
    from test_agentes_web import aprobar
    pid = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], _cuerpo()).get_json()["id"]
    for i in range(3):
        api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], _cuerpo(ruta="/opt/" + VALORES_VAULT[i] + "/.env"))
    assert aprobar(owner, pid).status_code == 409


def _lineas_de_auditoria(app):
    f = app.config["BOVEDA"].auditoria
    return [l for l in f.read_text().splitlines() if '"propuesta-' in l] if f.exists() else []


def test_techo_diario_da_el_mismo_429_con_o_sin_valor(app_pimienta, tokens, almacen, reloj):
    app_pimienta.config["BOVEDA"].agentes_techo_dia = 2
    c_limpio, c_valor = _cuerpo(), _cuerpo(ruta="/opt/" + VALORES_VAULT[0] + "/.env")
    assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], c_limpio).status_code == 201
    assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], c_valor).status_code == 201
    antes = _lineas_de_auditoria(app_pimienta)
    r_limpio = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], c_limpio)
    r_valor = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], c_valor)
    assert r_limpio.status_code == r_valor.status_code == 429
    # Un rechazo por techo no deja rastro: ni línea de «propuesta» en la auditoría, con o sin valor.
    assert _lineas_de_auditoria(app_pimienta) == antes
    assert r_limpio.get_json() == r_valor.get_json()
    assert _forma(r_limpio) == _forma(r_valor)
    reloj.avanzar(86400)                       # al día siguiente, otra vez
    assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], c_limpio).status_code == 201


def test_el_dueño_ve_el_testigo_en_cuarentena(app_pimienta, tokens, almacen, owner):
    for i in range(3):
        api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], _cuerpo(ruta="/opt/" + VALORES_VAULT[i] + "/.env"))
    html = owner.get("/miembros?ver=agentes").get_data(as_text=True)
    assert "En cuarentena: 3 propuesta(s) llevaban valores de la bóveda" in html
    assert VALORES_VAULT[0] not in html
