"""0.4.15: la infraestructura como árbol (boveda/infra.py), la portada, /nodos/<nodo>, /maquinas/<destino> y las
migas de pan."""
import re
import pytest

from boveda import infra as INF

TOPO = {"nodos": {"230": "nodo2"}, "defecto": "nodo1", "vms": {"111"}, "maquinas": {"web1": "ssh", "este": "local"},
        "hosts": set()}


def test_el_nodo_de_cada_guest_sigue_la_regla_del_motor():
    assert INF.nodo_de(230, TOPO, {}) == "nodo2"                     # topologia.nodos
    assert INF.nodo_de(201, TOPO, {}) == "nodo1"                     # nodo_por_defecto
    sin = {**TOPO, "defecto": None, "nodos": {}}
    assert INF.nodo_de(201, sin, {"nodo5": {}}) == "nodo5"                # un solo nodo conectado
    assert INF.nodo_de(201, sin, {"a": {}, "b": {}}) is None        # varios y sin topología: no se sabe
    assert INF.nodo_de("web1", TOPO, {"nodo5": {}}) is None            # una máquina con nombre no es de un nodo


def test_etiquetas_de_tipo():
    assert INF.etiqueta(201, TOPO) == ("CT", "CT 201")
    assert INF.etiqueta(111, TOPO) == ("VM", "VM 111")
    assert INF.etiqueta("web1", TOPO) == ("Máquina", "web1")
    assert INF.etiqueta("este", TOPO) == ("Esta máquina", "este")


@pytest.mark.parametrize("bloques, esperado", [
    ([], "sin_ensayar"), ([{"veredicto": "IDENTICO"}, {"veredicto": "EQUIVALENTE"}], "al_dia"),
    ([{"veredicto": "IDENTICO"}, {"veredicto": "PARCIAL"}], "cambios"), ([{"veredicto": "NUEVO"}], "cambios"),
    ([{"veredicto": "ERROR"}], "error"), ([{"veredicto": "PARCIAL", "error": "x"}], "error")])
def test_estado_del_ultimo_ensayo(bloques, esperado):
    assert INF.estado_de(bloques) == esperado


def test_el_arbol_agrupa_por_nodo_y_maquina():
    desp = {"tienda": {"ct": 201, "env": "/a"}, "cola": {"ct": 201, "env": "/b", "secundario": True},
            "otra": {"ct": 230, "env": "/c"}, "web": {"ct": "web1", "env": "/d"}}
    secretos = [{"nombre": "api", "destinos": [{"ct": 201, "servicio": "tienda", "var": "API"}]}]
    ensayos = {"201": {"cuando": "ayer", "bloques": [{"servicio": "tienda", "veredicto": "IDENTICO"}]}}
    a = INF.construir(desp, TOPO, {"nodo1": {"host": "192.0.2.1", "puerto": 22}}, secretos, ensayos)
    assert [n["nombre"] for n in a["nodos"]] == ["nodo1", "nodo2"]
    nodo1, nodo2 = a["nodos"]
    assert nodo1["conectado"] and not nodo2["conectado"] and nodo1["host"] == "192.0.2.1"
    m = nodo1["maquinas"][0]
    assert m["texto"] == "CT 201" and m["estado"] == "al_dia" and m["cuando"] == "ayer"
    assert [p["svc"] for p in m["programas"]] == ["tienda", "cola"]           # el principal primero
    assert m["programas"][0]["secretos"] == ["api"] and m["programas"][1]["estado"] == "sin_ensayar"
    assert [x["clave"] for x in nodo2["maquinas"]] == ["230"]
    assert [x["clave"] for x in a["otras"]] == ["web1"] and a["sin_nodo"] == []


# ── la web ────────────────────────────────────────────────────────────────────
def test_la_infraestructura(abierto):
    html = abierto.get("/infraestructura").get_data(as_text=True)
    assert "<h1>Infraestructura" in html
    assert 'href="/maquinas/201"' in html and 'href="/programas/tienda"' in html and 'href="/programas/notas"' in html
    assert "SSH directo" in html                 # el doble no tiene topología ni nodos conectados
    assert 'href="/conectar"' in html             # 0.8.14: un solo «Conectar equipo»
    # revisión de diseño: «Todo en orden» no puede salir encima de máquinas que nunca se ensayaron
    assert "Todo en orden" not in html and "Las máquinas aún no se han comparado" in html
    assert re.search(r'Por revisar <span class="cuenta">2</span>', html)
    mapa = abierto.get("/infraestructura?vista=mapa&sel=maq:201").get_data(as_text=True)
    assert 'id="detalle"' in mapa and 'href="/maquinas/201"' in mapa and '<g class="cables">' in mapa


def _menu(html):
    return html.split('<nav aria-label="Principal" class="menu">', 1)[1].split("</nav>", 1)[0]


def test_el_menu_lateral_del_prototipo(abierto):
    """0.8: Resumen · Gestión · Supervisión · Miembros y Configuración, sin «Más»; lo demás cuelga de Configuración."""
    menu = _menu(abierto.get("/").get_data(as_text=True))
    rutas = ["/", "/infraestructura", "/programas", "/secretos", "/claves-ssh", "/actividad",
             "/miembros", "/configuracion"]        # 0.8.14: sin Dependencias ni Operaciones. 0.18.0: Proveedores, en Secretos
    assert re.findall(r'href="([^"]+)"', menu) == rutas
    assert menu.count('aria-current="page"') == 1 and 'href="/" aria-current="page"' in menu
    assert ">Servicios<" in menu and "Programas" not in menu and "menu-mas" not in menu
    conf = abierto.get("/configuracion").get_data(as_text=True)
    for ruta in ("/versiones", "/repositorio", "/ayuda"):
        assert f'href="{ruta}"' in conf, ruta
    # cada página marca su sección del menú
    for ruta, seccion in (("/guardar", "/configuracion"), ("/maquinas/201", "/infraestructura"),
                          ("/programas/tienda", "/programas"), ("/secretos/api_token", "/secretos"),
                          ("/salud", "/configuracion"), ("/nodos", "/infraestructura"),
                          ("/destinos", "/infraestructura"), ("/agentes/conectar", "/miembros"), ("/aceptar", "/"),
                          ("/claves-ssh/entrada", "/claves-ssh"), ("/secretos?por=proveedor", "/secretos")):
        assert f'href="{seccion}" aria-current="page"' in _menu(abierto.get(ruta).get_data(as_text=True)), ruta


def test_la_pagina_de_una_maquina(abierto):
    abierto.post("/entregar/ensayo", {"ct": "201"})     # 0.8.14 (A8): «Importar» junta lo que vio la simulación
    html = abierto.get("/maquinas/201").get_data(as_text=True)
    assert "<h1>CT 201" in html and 'href="/programas/tienda"' in html
    assert "Comparar ahora</button>" in html and 'href="/programas/nuevo?ct=201&amp;modo=mano"' in html
    assert 'href="/adoptar/201"' in html
    assert '<nav class="migas"' in html and 'href="/infraestructura"' in html.split('<nav class="migas"', 1)[1]
    for malo in ("999", "0201", "Web1", "a b"):
        assert abierto.get(f"/maquinas/{malo}").status_code == 404, malo


def test_la_maquina_dice_lo_que_dio_el_ultimo_ensayo(abierto):
    assert "Aún no se ha comparado" in abierto.get("/maquinas/201").get_data(as_text=True)
    abierto.post("/entregar/ensayo", {"ct": "201"})                  # el doble da PARCIAL en el 201
    assert "1 cosa por decidir" in abierto.get("/maquinas/201").get_data(as_text=True)
    html = abierto.get("/infraestructura").get_data(as_text=True)
    assert re.search(r'<span class="punto p-leve" aria-hidden="true"></span>\s*<span class="crece"><a href="/maquinas/201">', html)


def test_sin_desbloquear_se_ve_el_arbol_pero_no_las_acciones(nav):
    html = nav.get("/infraestructura").get_data(as_text=True)
    assert 'href="/maquinas/201"' in html and "Añadir servicio" not in html
    assert "Comparar ahora</button>" not in nav.get("/maquinas/201").get_data(as_text=True)


def test_el_programa_lleva_migas_hasta_su_maquina(abierto):
    html = abierto.get("/programas/tienda").get_data(as_text=True)
    migas = html.split('<nav class="migas"', 1)[1].split("</nav>", 1)[0]
    assert 'href="/infraestructura"' in migas and 'href="/maquinas/201"' in migas and '<span aria-current="page">tienda' in migas
    assert "Comparar ahora</button>" in html and "Cómo se entrega" in abierto.get("/programas/tienda?ver=ajustes").get_data(as_text=True)


def test_el_secreto_lleva_migas_a_la_lista(abierto):
    html = abierto.get("/secretos/api_token").get_data(as_text=True)
    assert 'href="/secretos"' in html.split('<nav class="migas"', 1)[1].split("</nav>", 1)[0]


def test_anadir_programa_aqui_trae_la_maquina(abierto):
    assert 'value="201"' in abierto.get("/programas/nuevo?ct=201").get_data(as_text=True)
    html = abierto.get("/programas/nuevo?modo=mano&ct=%3Cscript%3E").get_data(as_text=True)
    assert "<script>" not in html and 'name="ct" required list="maquinas" placeholder="199" autocomplete="off" value=""' in html


def _con_topologia(tmp_path, estado, doble, reloj, texto):
    from boveda.app import create_app
    from conftest import Navegador, hacer_config
    datos = tmp_path / "datos"
    datos.mkdir()
    (datos / "boveda.yaml").write_text(texto)
    nav = Navegador(create_app(hacer_config(estado, datos=datos), motor=doble, reloj=reloj))
    assert nav.desbloquear().status_code == 302
    return nav


def test_la_pagina_de_un_nodo(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    nav = _con_topologia(tmp_path, estado, doble, reloj, "topologia:\n  nodos: {201: nodo2}\n  nodo_por_defecto: nodo1\n"
                                                         "  vms: [202]\n")
    html = nav.get("/infraestructura").get_data(as_text=True)
    assert 'href="/nodos/nodo1"' in html and 'href="/nodos/nodo2"' in html and "VM 202" in html
    html = nav.get("/nodos/nodo2").get_data(as_text=True)
    assert "<h1>nodo2" in html and "Sin conectar" in html and 'href="/maquinas/201"' in html
    assert "Comprobar" not in html                                 # sin conectar: nada que comprobar
    html = nav.get("/programas/tienda").get_data(as_text=True)
    assert 'href="/nodos/nodo2"' in html.split('<nav class="migas"', 1)[1].split("</nav>", 1)[0]
    assert nav.get("/nodos/nadie").status_code == 404
    assert nav.get("/nodos/escanear").status_code == 404          # las rutas POST de «Nodos» no se tapan


def test_un_nodo_conectado_ofrece_sus_acciones_y_vuelve_a_su_pagina(tmp_path, estado, doble, reloj,
                                                                     desbloqueo_simulado):
    from boveda import nodos_conexion as NC
    nav = _con_topologia(tmp_path, estado, doble, reloj, "topologia: {}\n")
    NC.guardar(estado, "nodo5", "192.0.2.5", 22, "ssh-ed25519", "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl")
    html = nav.get("/nodos/nodo5").get_data(as_text=True)
    assert "Conectado" in html and "192.0.2.5" in html and "Comprobar</button>" in html
    assert "Quitar nodo5</button>" in nav.get("/nodos/nodo5?ver=ajustes").get_data(as_text=True)
    assert 'href="/maquinas/201"' in html                          # el único nodo conectado hace de defecto
    r = nav.post("/nodos/nodo5/comprobar", {"volver": "nodo"})
    assert "<h1>nodo5" in r.get_data(as_text=True)


def test_sin_desbloquear_el_nodo_no_ensena_su_direccion(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    """Revisión de la 0.4.15: la lista «Nodos» pide desbloquear; la página del nodo tampoco da la IP sin hacerlo."""
    from boveda import nodos_conexion as NC
    from boveda.app import create_app
    from conftest import Navegador, hacer_config
    NC.guardar(estado, "nodo5", "192.0.2.5", 22, "ssh-ed25519", "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl")
    nav = Navegador(create_app(hacer_config(estado), motor=doble, reloj=reloj))
    html = nav.get("/nodos/nodo5").get_data(as_text=True)
    assert "<h1>nodo5" in html and "192.0.2.5" not in html and "Comprobar</button>" not in html


def test_adoptar_en_ct_y_vm_y_no_en_una_maquina_con_nombre(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    """0.5: una VM también se adopta (por la orden del nodo, leer_adoptar; o por ssh y qm guest exec sin nodos)."""
    nav = _con_topologia(tmp_path, estado, doble, reloj, "topologia:\n  vms: [202]\n")
    doble.solo_ct[202] = ["SOLO_EN_LA_VM"]
    for ct in ("201", "202"):                           # 0.8.14 (A8): lo que vio la simulación, en «Importar»
        nav.post("/entregar/ensayo", {"ct": ct})
    assert 'href="/adoptar/201"' in nav.get("/maquinas/201").get_data(as_text=True)
    assert 'href="/adoptar/202"' in nav.get("/maquinas/202").get_data(as_text=True)


def test_tras_entregar_la_maquina_sale_entregada(abierto, doble):
    """En las capturas de la 0.4.15: justo después de «Entregar», la portada seguía diciendo «Cambios sin entregar»."""
    import re
    doble.solo_ct = {}                                  # la entrega deja el CT igual que la plantilla
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    pendiente = re.search(r'name="pendiente" value="([^"]+)"', html).group(1)
    r = abierto.post("/entregar/aplicar", {"pendiente": pendiente})
    assert r.status_code == 200 and 'href="/maquinas/201"' in r.get_data(as_text=True)     # «Volver», a la máquina
    # 0.8.14 (A2): tras entregar se vuelve a simular: la máquina dice lo que de verdad hay, no «Aplicado».
    assert "Todo coincide con la bóveda" in abierto.get("/maquinas/201").get_data(as_text=True)
    assert "con cambios sin entregar" not in abierto.get("/infraestructura").get_data(as_text=True)
    assert "con cambios sin entregar" not in abierto.get("/salud").get_data(as_text=True)
    abierto.post("/entregar/ensayo", {"ct": "201"})            # un ensayo nuevo vuelve a mandar
    assert "Aplicado" not in abierto.get("/maquinas/201").get_data(as_text=True)
