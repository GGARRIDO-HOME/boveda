"""0.4 · fase 4: «Cambiar valor», el CRUD de un secreto que ya existe. Pegado o generado, ensayo y confirmación,
vault → huellas → despliegue → verificación, como la rotación externa. Nunca se enseña el valor."""
import re



def _pendiente(html):
    m = re.search(r'name="pendiente" value="([^"]+)"', html)
    assert m, html
    return m.group(1)


def test_la_ficha_ofrece_cambiar_valor(abierto):
    assert "/secretos/tienda_db/valor" in abierto.get("/secretos/tienda_db").get_data(as_text=True)
    assert "/secretos/cert_key/valor" not in abierto.get("/secretos/cert_key").get_data(as_text=True)


def test_cambiar_valor_pegado(abierto, doble):
    nuevo = 'otro "valor" con $raros = 1'
    html = abierto.get("/secretos/tienda_db/valor").get_data(as_text=True)
    assert "DB_PASSWORD" in html
    html = abierto.post("/secretos/tienda_db/valor/ensayo", {"origen": "pegado", "seccion": "services",
                                                             "valor": nuevo}).get_data(as_text=True)
    assert nuevo not in html and "Cambiar el valor" in html
    assert doble.vault["services"]["TIENDA_DB"] != nuevo                  # nada antes de confirmar
    r = abierto.post("/secretos/tienda_db/valor/aplicar", {"pendiente": _pendiente(html)})
    out = r.get_data(as_text=True)
    assert r.status_code == 200 and nuevo not in out
    assert doble.vault["services"]["TIENDA_DB"] == nuevo
    orden = [x[0] for x in doble.llamadas]
    assert orden.index("poner") < orden.index("huellas_regenerar") < orden.index("desplegar")
    assert ("desplegar", 201) in [(x[0], x[1]) for x in doble.llamadas if len(x) > 1]


def test_cambiar_valor_generado(abierto, doble):
    viejo = doble.vault["services"]["LIBRE_JWT"]
    html = abierto.post("/secretos/libre_jwt/valor/ensayo", {"origen": "generado", "longitud": "40",
                                                             "alfabeto": "alnum"}).get_data(as_text=True)
    assert abierto.post("/secretos/libre_jwt/valor/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    nuevo = doble.vault["services"]["LIBRE_JWT"]
    assert nuevo != viejo and len(nuevo) == 40 and nuevo.isalnum()
    assert "desplegar" not in [x[0] for x in doble.llamadas]              # sin destinos: solo el vault


def test_infrastructure_no_se_cambia(abierto, doble):
    r = abierto.post("/secretos/cert_key/valor/ensayo", {"origen": "pegado", "valor": "x" * 20})
    assert r.status_code == 409 and "poner" not in [x[0] for x in doble.llamadas]


def test_sin_desbloquear_no(nav, doble):
    r = nav.post("/secretos/tienda_db/valor/ensayo", {"origen": "pegado", "valor": "x" * 20})
    assert r.status_code in (302, 403) and "poner" not in [x[0] for x in doble.llamadas]


def test_el_pendiente_es_del_secreto(abierto, doble):
    html = abierto.post("/secretos/tienda_db/valor/ensayo", {"origen": "pegado", "valor": "v" * 20}).get_data(as_text=True)
    r = abierto.post("/secretos/api_token/valor/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 409 and "poner" not in [x[0] for x in doble.llamadas]


def test_un_pendiente_de_rotacion_no_sirve_para_valor(abierto, doble):
    abierto.post("/secretos/api_token/copias")
    html = abierto.post("/secretos/api_token/rotar/ensayo", {"origen": "pegado", "seccion": "services",
                                                             "valor": "w" * 20}).get_data(as_text=True)
    r = abierto.post("/secretos/api_token/valor/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code in (400, 409) and "poner" not in [x[0] for x in doble.llamadas]


def test_la_auditoria_no_lleva_el_valor(abierto, doble, estado):
    nuevo = "valor-que-no-debe-salir-1234"
    html = abierto.post("/secretos/tienda_db/valor/ensayo", {"origen": "pegado", "valor": nuevo}).get_data(as_text=True)
    abierto.post("/secretos/tienda_db/valor/aplicar", {"pendiente": _pendiente(html)})
    texto = (estado / "auditoria.jsonl").read_text()
    assert "valor-cambiado" in texto and nuevo not in texto


def test_aviso_en_base_de_datos(abierto, doble):
    doble.texto_mapa = doble.texto_mapa.replace("  tienda_db:\n    rotacion: interna", "  tienda_db:\n    rotacion: postgres")
    html = abierto.get("/secretos/tienda_db/valor").get_data(as_text=True)
    assert "NO la cambia en el servidor" in html
