"""0.8.9: en «Importar secretos detectados», «configuración» copia la línea del CT a la plantilla. Antes no se tocaba
y la siguiente entrega completa quitaba la variable del CT (pasó con las 15 de configuración del CT 917)."""
import yaml

ENV = "# la tienda\nAPI_TOKEN=tok-del-ct\nVIEJA_SOLO_CT=\"modo rapido\"\nDB_PASSWORD=pw-del-ct\n"


def _preparar(abierto, doble):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    doble.env_guest = {"/opt/tienda/.env": ENV}


def test_configuracion_copia_la_linea_del_ct(abierto, doble):
    _preparar(abierto, doble)
    antes_mapa = doble.texto_mapa
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "configuracion"})
    html = r.get_data(as_text=True)
    assert r.status_code == 303 and r.headers["Location"].endswith("/maquinas/201"), html[-600:]
    tpl = doble.plantillas["tienda"]
    assert 'VIEJA_SOLO_CT="modo rapido"' in tpl
    assert "tok-del-ct" not in tpl and "pw-del-ct" not in tpl, "solo llega la línea pedida"
    # Las demás variables del fichero se piden tapadas: su valor no llega a la web.
    assert ("importar_env", "201", "/opt/tienda/.env", "API_TOKEN", "DB_PASSWORD") in doble.llamadas, doble.llamadas
    assert doble.texto_mapa == antes_mapa and not [x for x in doble.llamadas if x[0] == "capturar"]
    assert "tok-del-ct" not in html and "pw-del-ct" not in html


def test_configuracion_y_secretos_a_la_vez(abierto, doble, app):
    _preparar(abierto, doble)
    doble.env_guest["/opt/tienda/.env"] += "OTRA_SOLO_CT=1\n"
    app.extensions["boveda"]["ensayos"].guardar(201, [{
        "ct": 201, "servicio": "tienda", "ruta": "/opt/tienda/.env", "veredicto": "PARCIAL", "diff": [],
        "solo_ct": ["VIEJA_SOLO_CT", "OTRA_SOLO_CT"], "solo_tpl": [], "error": ""}])
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "modo_VIEJA_SOLO_CT": "externa", "accion_OTRA_SOLO_CT": "configuracion"})
    assert r.status_code == 303, r.get_data(as_text=True)[-600:]
    tpl = doble.plantillas["tienda"]
    assert "VIEJA_SOLO_CT=${SECRET:vieja}" in tpl and "OTRA_SOLO_CT=1" in tpl
    assert "vieja" in yaml.safe_load(doble.texto_mapa)["services"]


def test_un_valor_del_vault_no_se_copia_como_configuracion(abierto, doble, monkeypatch):
    from boveda import app as A
    _preparar(abierto, doble)
    antes = doble.plantillas["tienda"]
    monkeypatch.setattr(A, "coincidencias_con_vault", lambda texto: {"api_token"})
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "configuracion"})
    assert r.status_code == 400 and "márcala como secreto" in r.get_data(as_text=True)
    assert doble.plantillas["tienda"] == antes


def test_dejar_no_toca_nada(abierto, doble):
    _preparar(abierto, doble)
    antes = doble.plantillas["tienda"]
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "ignorar"})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and 'id="adoptar-error"' in html and "No has marcado ninguna variable" in html
    assert 'action="/adoptar/201"' in html, "vuelve al mismo formulario"
    assert doble.plantillas["tienda"] == antes
