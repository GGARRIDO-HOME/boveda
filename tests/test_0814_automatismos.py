"""0.8.14 (I3 de docs/INTERFAZ-0.9.md): lo que la bóveda hace sola para ahorrar pasos.

A2 vuelve a simular tras entregar, A3 publica sola, A4 pone al día, A5 busca las copias al abrir Rotar, A6 retira en
un plan, A7 refresca el inventario de los nodos, A8 junta Importar, A9 quita los duplicados y A11 desbloquea sin perder
el sitio. Cada una con su garantía: no entrega dos veces, no sube un valor, se para en el primer fallo…
"""
import re


def _pendiente(html):
    m = re.search(r'name="pendiente" value="([^"]+)"', html)
    assert m, html
    return m.group(1)


# ── A2: tras entregar, vuelve a simular ───────────────────────────────────────
def test_tras_entregar_vuelve_a_simular_sin_entregar_dos_veces(abierto, doble):
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    antes = len(doble.llamadas)
    html = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html), "quitar_solo_ct": "1"}).get_data(
        as_text=True)
    despues = [c for c in doble.llamadas[antes:] if c[0] in ("desplegar", "ensayo")]
    assert despues == [("desplegar", 201), ("ensayo", 201)]
    assert 'id="comprobacion"' in html and "CT 201: <strong" in html


def test_si_la_entrega_falla_no_vuelve_a_simular(abierto, doble):
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    doble.fallar["desplegar"] = "UNHEALTHY"
    antes = len(doble.llamadas)
    html = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html), "quitar_solo_ct": "1"}).get_data(as_text=True)
    assert ("desplegar", 201) in doble.llamadas[antes:] and "No se pudo aplicar" in html
    assert ("ensayo", 201) not in doble.llamadas[antes:] and 'id="comprobacion"' not in html


# ── A5: Rotar busca las copias al abrirse ─────────────────────────────────────
def test_rotar_busca_las_copias_al_abrirse_y_no_repite_una_vigente(abierto, doble):
    abierto.get("/secretos/api_token/rotar")
    assert sum(1 for c in doble.llamadas if c[0] == "buscar_copias") == 1
    abierto.get("/secretos/api_token/rotar")
    assert sum(1 for c in doble.llamadas if c[0] == "buscar_copias") == 1


def test_rotar_vuelve_a_buscar_si_el_estado_cambio(abierto, doble):
    abierto.get("/secretos/api_token/rotar")
    svc = next(iter(doble.plantillas))
    doble.plantillas[svc] += "OTRA=${SECRET:api_token}\n"
    abierto.get("/secretos/api_token/rotar")
    assert sum(1 for c in doble.llamadas if c[0] == "buscar_copias") == 2


# ── A11: desbloquear sin perder el sitio ──────────────────────────────────────
def test_un_get_bloqueado_vuelve_con_su_consulta(nav):
    r = nav.get("/secretos/nuevo?tipo=ssh")
    assert r.status_code == 302 and "siguiente=/secretos/nuevo?tipo%3Dssh" in r.headers["Location"]


def test_un_post_bloqueado_ofrece_desbloquear_y_vuelve_a_la_pagina(nav):
    from conftest import FRASE
    nav.get("/secretos")
    r = nav.post("/entregar/ensayo", {"ct": "201"}, headers={"Referer": "http://localhost/maquinas/201?x=1"})
    html = r.get_data(as_text=True)
    assert r.status_code == 403 and "necesita la sesión desbloqueada" in html
    assert 'name="siguiente" value="/maquinas/201?x=1"' in html and "data-hoja" in html
    r = nav.post("/desbloquear", {"frase": FRASE, "siguiente": "/maquinas/201?x=1"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/maquinas/201?x=1")


def test_un_referer_de_otro_sitio_no_se_usa(nav):
    nav.get("/secretos")
    r = nav.post("/entregar/ensayo", {"ct": "201"}, headers={"Referer": "https://malo.invalid/maquinas/201"})
    assert 'name="siguiente" value=""' in r.get_data(as_text=True)


def test_el_desbloquear_de_la_cabecera_vuelve_a_la_pagina(nav):
    html = nav.get("/secretos").get_data(as_text=True)
    assert 'href="/desbloquear?siguiente=/secretos" data-hoja' in html


# ── A9: quitar los duplicados de una vez ──────────────────────────────────────
def _sobrantes(doble):
    doble.vault["services"]["PANEL_VIEJA"] = "valor-api-de-prueba-123"     # copia de api_token
    doble.vault["services"]["OTRA_COPIA"] = "valor-api-de-prueba-123"      # otra copia
    doble.vault["services"]["SUELTA"] = "otro-valor"                      # sin igual
    doble.huellas = lambda: {"version": 1, "secretos": {k: {"seccion": "services", "huella": h} for k, h in {
        "API_TOKEN": "a" * 16, "TIENDA_DB": "b" * 16, "LIBRE_JWT": "c" * 16, "PANEL_VIEJA": "a" * 16,
        "OTRA_COPIA": "a" * 16, "SUELTA": "d" * 16}.items()}}


def test_quitar_los_duplicados_solo_quita_los_que_tienen_igual(abierto, doble):
    _sobrantes(doble)
    html = abierto.get("/vault/sobrantes").get_data(as_text=True)
    assert 'id="quitar-duplicados"' in html and "Quitar los duplicados (2)" in html
    html = abierto.post("/vault/sobrantes-duplicados/ensayo").get_data(as_text=True)
    assert "PANEL_VIEJA" in html and "OTRA_COPIA" in html and "PANEL_VIEJA" in doble.vault["services"]
    r = abierto.post("/vault/sobrantes-duplicados/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 200 and "no se ha perdido nada" in r.get_data(as_text=True)
    assert "PANEL_VIEJA" not in doble.vault["services"] and "OTRA_COPIA" not in doble.vault["services"]
    assert "SUELTA" in doble.vault["services"] and "API_TOKEN" in doble.vault["services"]
    assert sum(1 for x in doble.llamadas if x[0] == "huellas_regenerar") == 1


def test_sin_duplicados_no_sale_el_boton(abierto, doble):
    doble.vault["services"]["SUELTA"] = "otro-valor"
    doble.huellas = lambda: {"version": 1, "secretos": {k: {"seccion": "services", "huella": k.lower() * 4}
                                                        for k in doble.vault["services"]}}
    assert 'id="quitar-duplicados"' not in abierto.get("/vault/sobrantes").get_data(as_text=True)
    assert abierto.post("/vault/sobrantes-duplicados/ensayo").status_code == 409


# ── A6: retirar un secreto con destinos en un solo plan ───────────────────────
def test_retirar_con_destinos_quita_la_variable_entrega_y_despues_lo_quita(abierto, doble):
    import yaml
    html = abierto.post("/secretos/tienda_db/retirar/ensayo").get_data(as_text=True)
    assert "DB_PASSWORD" in html and "máquina 201" in html and "TIENDA_DB" in doble.vault["services"]
    antes = len(doble.llamadas)
    r = abierto.post("/secretos/tienda_db/retirar/aplicar", {"pendiente": _pendiente(html)})
    texto = r.get_data(as_text=True)
    assert r.status_code == 200 and "Hecho" in texto and 'id="comprobacion"' in texto
    assert "DB_PASSWORD" not in doble.plantillas["tienda"] and "API_TOKEN" in doble.plantillas["tienda"]
    assert "TIENDA_DB" not in doble.vault["services"]
    assert "tienda_db" not in yaml.safe_load(doble.texto_mapa)["services"]
    orden = [c[0] for c in doble.llamadas[antes:] if c[0] in ("desplegar", "quitar_del_vault")]
    assert orden == ["desplegar", "quitar_del_vault"]                     # entrega antes de quitar


def test_retirar_no_quita_del_vault_si_una_entrega_falla(abierto, doble):
    import yaml
    html = abierto.post("/secretos/tienda_db/retirar/ensayo").get_data(as_text=True)
    doble.fallar["desplegar"] = "UNHEALTHY"
    r = abierto.post("/secretos/tienda_db/retirar/aplicar", {"pendiente": _pendiente(html)})
    assert "Falló" in r.get_data(as_text=True)
    assert "TIENDA_DB" in doble.vault["services"] and "tienda_db" in yaml.safe_load(doble.texto_mapa)["services"]
    assert not any(c[0] == "quitar_del_vault" for c in doble.llamadas)
    assert "operación a medias" in abierto.get("/").get_data(as_text=True).lower() or \
        'data-clave="abierta"' in abierto.get("/").get_data(as_text=True)


def test_retirar_con_un_destino_sin_servicio_no_tiene_plan(abierto, doble):
    doble.texto_mapa = doble.texto_mapa.replace("""    - ct: 201
      servicio: tienda
      var: DB_PASSWORD""", """    - ct: 299
      var: DB_PASSWORD""")
    html = abierto.get("/secretos/tienda_db/retirar").get_data(as_text=True)
    assert "no puede retirarlo sola" in html
    assert abierto.post("/secretos/tienda_db/retirar/ensayo").status_code == 409


# ── A7: nodos ────────────────────────────────────────────────────────────────
def _nodos(estado, *nombres):
    from boveda import nodos_conexion as NC
    from boveda import nodos_web as NW
    from test_050_nodos import ED
    NW._intentos.clear()
    for i, n in enumerate(nombres):
        NC.guardar(estado, n, f"192.0.2.{10 + i}", 22, "ssh-ed25519", ED)


def test_infraestructura_refresca_el_inventario_viejo_una_vez(abierto, doble, estado):
    from boveda import nodos_conexion as NC
    _nodos(estado, "nodo5")
    NC.guardar_inventario(estado, "nodo5", [], "2020-01-01T00:00:00+00:00")
    abierto.get("/infraestructura")
    assert ("nodo", "inventario", "nodo5") in doble.llamadas
    n = len([c for c in doble.llamadas if c[:2] == ("nodo", "inventario")])
    abierto.get("/infraestructura")                                   # ya es de hoy: no se repite
    assert len([c for c in doble.llamadas if c[:2] == ("nodo", "inventario")]) == n


def test_un_nodo_que_no_contesta_no_se_reintenta_en_cada_visita(abierto, doble, estado):
    _nodos(estado, "nodo5")
    doble.fallar["nodo"] = "sin respuesta"
    abierto.get("/infraestructura")
    abierto.get("/infraestructura")
    assert len([c for c in doble.llamadas if c[:2] == ("nodo", "inventario")]) == 1


def test_sin_sesion_no_se_llama_a_los_nodos(nav, doble, estado):
    _nodos(estado, "nodo5")
    nav.get("/infraestructura")
    assert not [c for c in doble.llamadas if c[:2] == ("nodo", "inventario")]


def test_configurar_todos_los_nodos_sigue_aunque_uno_falle(abierto, doble, estado):
    _nodos(estado, "nodo5", "pve")
    html = abierto.get("/infraestructura").get_data(as_text=True)
    assert 'id="configurar-todos"' in html
    r = abierto.post("/nodos-configurar-todos")
    assert r.status_code == 200 and [c[2] for c in doble.llamadas if c[:2] == ("nodo", "configurar")] == ["nodo5", "pve"]


# ── A8: un solo «Importar» por máquina ────────────────────────────────────────
def test_explorar_se_guarda_con_su_fecha_y_se_ve_sin_repetirlo(con_destino_a8, doble):
    con_destino_a8.post("/maquinas/vps-web/explorar", {})
    n = sum(1 for c in doble.llamadas if c[:2] == ("nodo", "explorar"))
    html = con_destino_a8.get("/maquinas/vps-web").get_data(as_text=True)
    assert sum(1 for c in doble.llamadas if c[:2] == ("nodo", "explorar")) == n       # no se repite
    seccion = html.split('id="importar"', 1)[1].split("</section>", 1)[0]
    assert "Buscado" in seccion and "/maquinas/vps-web/importar?ruta=/srv/app/.env" in seccion
    assert "Buscar otra vez en la máquina<small>" in html


def test_importar_junta_ficheros_y_variables_solo_en_la_maquina(abierto, doble):
    abierto.post("/entregar/ensayo", {"ct": "201"})                   # el doble deja VIEJA_SOLO_CT en el 201
    html = abierto.get("/maquinas/201").get_data(as_text=True)
    seccion = html.split('id="cosas"', 1)[1].split("</section>", 1)[0]        # 0.17.0: arriba, en lo que hay que decidir
    assert 'data-tipo="solo_ct"' in seccion and "VIEJA_SOLO_CT" in seccion and 'href="/adoptar/201"' in seccion
    assert "¿Hay variables en la máquina" not in html                 # ya no hay otra entrada aparte


def test_lo_explorado_no_se_ve_sin_la_sesion(nav, estado, doble):
    from boveda.registros import CacheEnsayos
    CacheEnsayos(estado / "exploraciones.json").guardar("201", {"encontrados": [
        {"ruta": "/srv/x/.env", "tam": 1, "cuando": 1, "variables": ["A"], "secretas": []}]})
    assert "/srv/x/.env" not in nav.get("/maquinas/201").get_data(as_text=True)


import pytest  # noqa: E402


@pytest.fixture
def con_destino_a8(abierto, estado, doble):
    from boveda import destinos as DS
    from test_050_nodos import ED
    DS.guardar(estado, "vps-web", host="192.0.2.20", puerto=22, usuario="root", modo="restringido",
               tipo="ssh-ed25519", blob=ED)
    doble.ficheros_guest = [["/srv/app/.env", 120, 1764000000]]
    doble.variables_guest = {"/srv/app/.env": ["DB_PASSWORD", "PUERTO"]}
    return abierto


# ── A4: «Poner al día» ────────────────────────────────────────────────────────
def test_poner_al_dia_hace_todos_los_pasos(abierto, doble):
    html = abierto.get("/poner-al-dia").get_data(as_text=True)
    assert 'data-paso="aceptar"' not in html                         # anclado: nada que aceptar
    r = abierto.post("/poner-al-dia")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and html.count('data-estado="hecho"') == 3
    hechas = [c[0] for c in doble.llamadas]
    assert "huellas_regenerar" in hechas and ("ensayo", 201) in doble.llamadas and ("ensayo", 202) in doble.llamadas
    assert "verificar" in hechas


def test_poner_al_dia_se_para_en_el_primer_fallo_y_dice_cual(abierto, doble):
    doble.fallar["coherencia"] = "las listas no cuadran"
    r = abierto.post("/poner-al-dia")
    html = r.get_data(as_text=True)
    assert r.status_code == 409 and "Comprobar la coherencia" in html.split("Se paró en", 1)[1][:80]
    assert 'data-paso="comparar" data-estado="no_hecho"' in html and ("ensayo", 201) not in doble.llamadas


def test_poner_al_dia_acepta_con_la_frase_una_vez(abierto, doble):
    from conftest import FRASE
    doble.anclado = False
    html = abierto.get("/poner-al-dia").get_data(as_text=True)
    head = re.search(r'name="head" value="([^"]*)"', html).group(1)
    r = abierto.post("/poner-al-dia", {"frase": "mala", "head": head, "datos": ""})
    assert r.status_code == 409 and not doble.anclado and "Frase incorrecta" in r.get_data(as_text=True)
    r = abierto.post("/poner-al-dia", {"frase": FRASE, "head": head, "datos": ""})
    assert r.status_code == 200 and doble.anclado and ("ensayo", 201) in doble.llamadas


def test_el_resumen_ofrece_poner_al_dia_con_varias_cosas(abierto, doble):
    doble.anclado = False
    assert 'id="poner-al-dia"' in abierto.get("/").get_data(as_text=True)     # aceptar + sin simular
    doble.anclado = True
    abierto.post("/poner-al-dia")
    assert 'id="poner-al-dia"' not in abierto.get("/").get_data(as_text=True)


def test_el_formulario_dice_desde_donde_se_envio(nav):
    nav.get("/secretos")
    r = nav.post("/entregar/ensayo", {"ct": "201", "_desde": "/maquinas/201"})
    assert 'name="siguiente" value="/maquinas/201"' in r.get_data(as_text=True)
    r = nav.post("/entregar/ensayo", {"ct": "201", "_desde": "//malo.invalid/x"})
    assert 'name="siguiente" value=""' in r.get_data(as_text=True)


# ── A3: publicar sola ─────────────────────────────────────────────────────────
@pytest.fixture
def solo(estado, doble, reloj, desbloqueo_simulado):
    from boveda.app import create_app
    from conftest import Navegador, hacer_config
    n = Navegador(create_app(hacer_config(estado, publicar_solo=True), motor=doble, reloj=reloj))
    n.get("/")
    assert n.desbloquear().status_code == 302
    return n


def test_un_cambio_aplicado_se_guarda_solo_con_un_mensaje_sin_valores(solo, doble):
    html = solo.post("/secretos/libre_jwt/retirar/ensayo").get_data(as_text=True)
    assert not doble.commits                                           # simular no guarda nada
    solo.post("/secretos/libre_jwt/retirar/aplicar", {"pendiente": _pendiente(html)})
    assert len(doble.commits) == 1 and not doble.sucios
    mensaje = doble.commits[0][0]
    assert mensaje.startswith("bóveda: ") and "retirar libre_jwt" in mensaje
    assert "jwt-de-prueba-789" not in mensaje                          # nunca un valor
    assert "Publicar (" not in solo.get("/").get_data(as_text=True)


def test_lo_que_se_acaba_de_simular_sigue_valiendo_tras_guardarse_solo(solo, doble):
    """Crear un servicio enseña su simulación y se guarda solo: «Aplicar cambios» en esa página tiene que aplicar."""
    r = solo.post("/programas/nuevo", {"servicio": "blog", "ct": "201", "ruta": "/opt/blog/.env", "reinicio": "ninguno",
                                       "v0_var": "TOKEN", "v0_origen": "generado"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and len(doble.commits) == 1
    r = solo.post("/entregar/aplicar", {"pendiente": _pendiente(html), "quitar_solo_ct": "1"})
    assert r.status_code == 200, r.get_data(as_text=True)[-600:]
    assert any(l[0] == "desplegar" and str(l[1]) == "201" for l in doble.llamadas)


def test_si_algo_cambio_entre_medias_la_simulacion_no_vale(solo, doble):
    """Solo sigue valiendo lo que se simuló con el estado que se guarda: un cambio de otro la caduca, como siempre."""
    html = solo.post("/secretos/libre_jwt/retirar/ensayo").get_data(as_text=True)
    doble.plantillas["tienda"] += "# de otro\n"
    assert solo.post("/secretos/libre_jwt/retirar/aplicar", {"pendiente": _pendiente(html)}).status_code == 409


def test_si_guardar_falla_queda_el_boton_publicar(solo, doble):
    doble.fallar["commit"] = "no se pudo"
    html = solo.post("/secretos/libre_jwt/retirar/ensayo").get_data(as_text=True)
    solo.post("/secretos/libre_jwt/retirar/aplicar", {"pendiente": _pendiente(html)})
    assert not doble.commits and doble.sucios
    assert re.search(r"Publicar (?:</span>)?\(\d+\)", solo.get("/").get_data(as_text=True))


def test_no_se_guarda_con_una_operacion_a_medias(solo, doble):
    html = solo.post("/secretos/tienda_db/retirar/ensayo").get_data(as_text=True)
    doble.fallar["desplegar"] = "UNHEALTHY"
    solo.post("/secretos/tienda_db/retirar/aplicar", {"pendiente": _pendiente(html)})
    assert not doble.commits and doble.sucios                          # la plantilla cambió, pero queda a medias


def test_el_mensaje_solo_lleva_nombres():
    from boveda.app import mensaje_automatico
    m = mensaje_automatico([("ensayo", {"ct": 201}), ("rotar", {"secreto": "api_token", "modo": "externa"}),
                            ("entregar", {"cts": [201, 202]}), ("asignar", {"secreto": "x y; rm -rf"})])
    assert m == "bóveda: rotar api_token; entregar 201 202; asignar"
