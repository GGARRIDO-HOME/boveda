"""0.8.14 (I2 de docs/INTERFAZ-0.9.md): las vistas fusionadas y lo que fijó el prototipo.

Lo pendiente sale de un solo sitio (boveda/pendiente.py): el Resumen, la campana, el color del mapa y la ficha de cada
máquina lo leen de ahí. Aquí, las páginas nuevas (aceptar, conectar), el candado del cerrojo y lo que se mudó de
sitio.
"""
import re

from boveda import pendiente as PEN


# ── pendiente.py ──────────────────────────────────────────────────────────────
def test_los_niveles_suben_de_la_maquina_al_nodo():
    arbol = {"maquinas": {"201": {"estado": "al_dia", "programas": [{"svc": "a", "estado": "error"}]},
                          "202": {"estado": "al_dia", "programas": []}},
             "nodos": [{"nombre": "n1", "conectado": True, "maquinas": [{"clave": "201"}, {"clave": "202"}]},
                       {"nombre": "n2", "conectado": False, "maquinas": []}]}
    nv = PEN.niveles(arbol, [{"g": "leve", "en": "maq:202"}, {"g": "info", "en": None}])
    assert nv["svc:a"] == "grave" and nv["maq:201"] == "grave" and nv["maq:202"] == "leve"
    assert nv["nodo:n1"] == "grave" and nv["nodo:n2"] == "leve"          # sin conectar: por revisar


def test_la_campana_no_cuenta_las_marcas_ni_lo_informativo():
    lista = [{"g": "grave", "clave": "abierta"}, {"g": "leve", "clave": "sin_comparar"},
             {"g": "info", "clave": "svc_sin_comparar"}, {"g": "info", "clave": "propuesta"}]
    assert PEN.contar(lista) == 2 and [x["clave"] for x in PEN.visibles(lista)] == ["abierta", "sin_comparar",
                                                                                      "propuesta"]
    assert PEN.estado_valido("<x>") == "" and PEN.estado_valido("ok") == "ok"


# ── las páginas nuevas ────────────────────────────────────────────────────────
def test_conectar_pregunta_que_y_lleva_al_alta(abierto):
    html = abierto.get("/conectar").get_data(as_text=True)
    assert 'href="/nodos"' in html and 'href="/destinos#anadir"' in html and "data-fuera" in html
    assert 'href="/conectar" data-hoja' in abierto.get("/infraestructura").get_data(as_text=True)


def test_aceptar_tiene_su_pagina_y_el_resumen_la_pide(abierto, doble):
    assert abierto.get("/aceptar").status_code == 200
    doble.anclado = False
    html = abierto.get("/").get_data(as_text=True)
    item = html.split('data-clave="aceptar"', 1)[1].split("</li>", 1)[0]
    assert 'href="/aceptar"' in item and 'class="grave"' in html.split('data-clave="aceptar"', 1)[0][-40:]


def test_el_informe_tecnico_es_solo_lectura(abierto):
    html = abierto.get("/salud").get_data(as_text=True)
    main = html.split("<main", 1)[1].split("</main>", 1)[0]
    assert "<form" not in main and 'id="informe"' in main


# ── el cerrojo ────────────────────────────────────────────────────────────────
def test_el_candado_solo_sale_con_el_cerrojo_cogido_y_aplicar_se_desactiva(abierto, doble):
    cab = lambda h: h.split('<header class="cabecera">', 1)[1].split("</header>", 1)[0]   # noqa: E731
    assert 'class="cerrojo"' not in cab(abierto.get("/").get_data(as_text=True))
    html = abierto.post("/secretos/tienda_db/valor/ensayo", {"origen": "pegado", "seccion": "services",
                                                                 "valor": "otro-valor-de-prueba-1"}).get_data(as_text=True)
    assert 'name="pendiente"' in html and 'id="bloqueo-aplicar"' not in html
    doble.ocupado_por = "boveda rotar x (alguien@cli)"
    html = abierto.get("/").get_data(as_text=True)
    assert 'class="cerrojo"' in cab(html) and "boveda rotar x (alguien@cli)" in cab(html)


def test_una_operacion_a_medias_para_antes_de_simular(abierto, app):
    app.extensions["boveda"]["diario"].abrir("rotar", "api_token", ["201"], "local@web")
    r = abierto.post("/secretos/tienda_db/valor/ensayo", {"origen": "pegado", "seccion": "services",
                                                          "valor": "otro-valor-de-prueba-1"})
    assert r.status_code == 409 and "Resuélvela en el Resumen" in r.get_data(as_text=True)


def test_con_el_cerrojo_cogido_el_plan_sale_con_aplicar_apagado(abierto, doble):
    doble.ocupado_por = "boveda rotar x (alguien@cli)"
    r = abierto.post("/secretos/tienda_db/valor/ensayo", {"origen": "pegado", "seccion": "services",
                                                          "valor": "otro-valor-de-prueba-1"})
    html = r.get_data(as_text=True)
    if 'name="pendiente"' in html:                       # simular solo lee: puede enseñar el plan
        assert 'id="bloqueo-aplicar"' in html and "boveda rotar x (alguien@cli)" in html
        assert re.search(r'<button type="submit"[^>]* disabled aria-describedby="bloqueo-aplicar"', html)
    else:
        assert r.status_code == 409


# ── lo que se mudó ────────────────────────────────────────────────────────────
def test_nueva_clave_llega_con_el_tipo_elegido(abierto):
    html = abierto.get("/secretos/nuevo?tipo=ssh").get_data(as_text=True)
    assert '<option value="ssh" selected>' in html
    assert "selected" not in abierto.get("/secretos/nuevo?tipo=%3Cx%3E").get_data(as_text=True).split(
        'id="tipo"', 1)[1].split("</select>", 1)[0]


def test_la_maquina_lleva_su_pendiente(abierto):
    abierto.post("/entregar/ensayo", {"ct": "201"})                  # el doble da PARCIAL en el 201
    html = abierto.get("/maquinas/201").get_data(as_text=True)
    assert 'id="cosas"' in html and "1 cosa por decidir" in html and 'data-clave="diferencias"' not in html      # 0.17.0: una vez
    assert 'id="cosas"' not in abierto.get("/maquinas/202").get_data(as_text=True)


def test_la_ficha_del_servicio_lleva_su_mapa(abierto):
    html = abierto.get("/programas/tienda?vista=mapa").get_data(as_text=True)
    cajas = re.findall(r'<a href="(/[a-z]+/[a-z0-9_]+)" aria-label', html)
    assert cajas[0] == "/maquinas/201" and "/programas/tienda" in cajas and "/secretos/api_token" in cajas


def test_nodos_y_destinos_quedan_para_el_alta(abierto):
    nodos = abierto.get("/nodos").get_data(as_text=True)
    assert "<h1>Conectar un nodo de Proxmox" in nodos and "<h2>Conectados" not in nodos
    destinos = abierto.get("/destinos").get_data(as_text=True)
    assert "<h1>Conectar una máquina por SSH" in destinos and "Dados de alta" not in destinos
    assert 'href="/infraestructura"' in destinos.split('<nav class="migas"', 1)[1].split("</nav>", 1)[0]
