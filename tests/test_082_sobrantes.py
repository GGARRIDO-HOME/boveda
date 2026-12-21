"""0.8.2: los valores del vault sin secreto en el mapa (boveda/app.py `sobrantes`, templates/sobrantes.html).

Quedan así cuando una entrada del mapa se quita a mano o en un PR del repo de datos: en el CT 140 había
PANEL_HEALTHCHECKS_CLAVE, con el mismo valor que HEALTHCHECKS_API_KEY, y ninguna forma de quitarla desde la bóveda.
Cada prueba tiene su mutante en tests/mutantes.d/082-sobrantes.py.
"""
import re

from boveda import app as A
from boveda.motor import paquete as P


def _huellas(doble, por_clave: dict):
    """Huellas a medida: el doble da la misma a todo, y aquí importa cuáles coinciden."""
    doble.huellas = lambda: {"version": 1, "secretos": {k: {"seccion": "services", "huella": h}
                                                        for k, h in por_clave.items()}}


def _con_sobrantes(doble):
    doble.vault["services"]["PANEL_VIEJA"] = "valor-api-de-prueba-123"     # copia de api_token
    doble.vault["services"]["SUELTA"] = "otro-valor"                      # sin copia en el mapa
    doble.vault["infrastructure"]["infra_suelta"] = "x"
    _huellas(doble, {"API_TOKEN": "a" * 16, "TIENDA_DB": "b" * 16, "LIBRE_JWT": "c" * 16,
                     "PANEL_VIEJA": "a" * 16, "SUELTA": "d" * 16})


def _ensayar(n, nombre):
    r = n.post(f"/vault/sobrantes/{nombre}/ensayo")
    assert r.status_code == 200, r.get_data(as_text=True)[:400]
    html = r.get_data(as_text=True)
    return html, re.search(r'name="pendiente" value="([^"]+)"', html).group(1)


# ── Qué se lista ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_la_regla_del_nombre_es_la_del_motor():
    for nombre, seccion in (("panel_vieja", "services"), ("cert_key", "infrastructure")):
        assert A.clave_en_vault(nombre, seccion) == P.clave_vault(nombre, seccion)


def test_sin_sobrantes_no_sale_nada(abierto, doble):
    html = abierto.get("/vault/sobrantes").get_data(as_text=True)
    assert "Ninguno: cada clave del vault tiene su secreto en el mapa." in html
    assert 'data-clave="sobrantes"' not in abierto.get("/").get_data(as_text=True)     # 0.8.14: en el Resumen


def test_lista_las_claves_sin_secreto_y_dice_cual_es_copia(abierto, doble):
    _con_sobrantes(doble)
    html = abierto.get("/vault/sobrantes").get_data(as_text=True)
    filas = re.findall(r"<tr><td><code>([A-Za-z_]+)</code></td><td>(\w+)</td>\s*<td>(.*?)</td>", html, re.S)
    claves = {f[0]: f for f in filas}
    assert set(claves) == {"PANEL_VIEJA", "SUELTA", "infra_suelta"}           # las del mapa no salen
    assert "api_token" in claves["PANEL_VIEJA"][2] and "tienda_db" not in claves["PANEL_VIEJA"][2]
    assert "ninguno" in claves["SUELTA"][2]
    # Ningún valor llega a la página.
    assert "valor-api-de-prueba-123" not in html and "otro-valor" not in html


def test_las_de_infrastructure_no_se_quitan_desde_la_web(abierto, doble):
    _con_sobrantes(doble)
    html = abierto.get("/vault/sobrantes").get_data(as_text=True)
    assert "/vault/sobrantes/infra_suelta/ensayo" not in html
    assert "desde la consola: es de infrastructure" in html
    assert abierto.post("/vault/sobrantes/infra_suelta/ensayo").status_code == 404


def test_diagnostico_las_cuenta_y_enlaza(abierto, doble):
    _con_sobrantes(doble)
    html = abierto.get("/salud").get_data(as_text=True)
    assert "3 valor(es) del vault sin secreto en el mapa" in html
    assert 'href="/vault/sobrantes"' in html


def test_un_secreto_del_mapa_no_se_quita_por_aqui(abierto, doble):
    _con_sobrantes(doble)
    assert abierto.post("/vault/sobrantes/api_token/ensayo").status_code == 404
    assert abierto.post("/vault/sobrantes/NO-VALE/ensayo").status_code == 404


# ── Quitar ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_quitar_pide_simular_y_desbloqueo(nav, doble):
    _con_sobrantes(doble)
    r = nav.post("/vault/sobrantes/panel_vieja/ensayo")
    assert r.status_code in (302, 303, 401, 403), r.status_code
    assert "PANEL_VIEJA" in doble.vault["services"]


def test_quitar_una_copia(abierto, doble):
    _con_sobrantes(doble)
    html, pendiente = _ensayar(abierto, "panel_vieja")
    assert "Tiene el mismo valor que" in html and "quitarla no pierde nada" in html
    assert "PANEL_VIEJA" in doble.vault["services"]                                # simular no toca nada
    r = abierto.post("/vault/sobrantes/panel_vieja/aplicar", {"pendiente": pendiente})
    assert r.status_code == 200, r.get_data(as_text=True)[:400]
    texto = r.get_data(as_text=True)
    assert "PANEL_VIEJA" not in doble.vault["services"]
    assert "api_token" in texto and "no se ha perdido nada" in texto and "Publicar" in texto
    assert ("quitar_del_vault", "panel_vieja", "services") in [tuple(x) for x in doble.llamadas if x[0] == "quitar_del_vault"]
    assert any(x[0] == "huellas_regenerar" for x in doble.llamadas)
    # El resto, intacto: el mapa no cambia y la otra sobrante sigue.
    assert "SUELTA" in doble.vault["services"] and "API_TOKEN" in doble.vault["services"]
    assert doble.mapa()["services"].keys() == {"api_token", "tienda_db", "libre_jwt"}


def test_sin_copia_avisa_antes_de_quitar(abierto, doble):
    _con_sobrantes(doble)
    html, _ = _ensayar(abierto, "suelta")
    assert "la bóveda deja de tenerlo" in html and "Borrar no revoca" in html


def test_el_ensayo_no_vale_para_otra_clave(abierto, doble):
    _con_sobrantes(doble)
    _, pendiente = _ensayar(abierto, "panel_vieja")
    r = abierto.post("/vault/sobrantes/suelta/aplicar", {"pendiente": pendiente})
    assert r.status_code == 409
    assert "SUELTA" in doble.vault["services"] and "PANEL_VIEJA" in doble.vault["services"]


def test_si_el_vault_cambia_entre_simular_y_quitar_se_para(abierto, doble):
    _con_sobrantes(doble)
    _, pendiente = _ensayar(abierto, "panel_vieja")
    doble.vault["services"]["OTRA"] = "cambio-de-otro"
    r = abierto.post("/vault/sobrantes/panel_vieja/aplicar", {"pendiente": pendiente})
    assert r.status_code == 409
    assert "PANEL_VIEJA" in doble.vault["services"]


def test_queda_en_el_diario_y_en_la_auditoria(abierto, doble, estado):
    _con_sobrantes(doble)
    _, pendiente = _ensayar(abierto, "panel_vieja")
    abierto.post("/vault/sobrantes/panel_vieja/aplicar", {"pendiente": pendiente})
    auditoria = (estado / "auditoria.jsonl").read_text(encoding="utf-8")
    assert '"quitar-sobrante"' in auditoria and "panel_vieja" in auditoria
    assert "valor-api-de-prueba-123" not in auditoria
    diario = "".join(p.read_text(encoding="utf-8") for p in estado.glob("diario*"))
    assert "quitar-del-vault" in diario and "completada" in diario


def test_si_el_motor_falla_no_se_da_por_hecho(abierto, doble):
    _con_sobrantes(doble)
    _, pendiente = _ensayar(abierto, "panel_vieja")
    doble.fallar["quitar_del_vault"] = "sops: no"
    r = abierto.post("/vault/sobrantes/panel_vieja/aplicar", {"pendiente": pendiente})
    assert r.status_code == 409 and "No se pudo quitar del vault" in r.get_data(as_text=True)
