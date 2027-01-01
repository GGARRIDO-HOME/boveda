"""0.18.0: las listas con las reglas de las fichas. Secretos por grupos (absorbe «Proveedores»), una fila por máquina, «Nuevo servicio»
empieza por la máquina y los agentes están en Miembros."""
import re

import pytest

from boveda import agrupar as G
from test_0160_proveedores import MAPA, _plano


def _html(r):
    return r.get_data(as_text=True)


def _grupos(html):
    """{título: [secretos]} de los grupos, en su orden."""
    return {re.search(r"<strong>(.*?)</strong>", g).group(1): re.findall(r'data-nombre="(\w+)"', g)
            for g in re.findall(r'<details class="grupo".*?</details>', html, re.S)}


# ── Secretos por grupos ───────────────────────────────────────────────────────

def test_por_servicio_cada_secreto_sale_donde_se_usa(nav, doble):
    doble.texto_mapa = MAPA
    html = _html(nav.get("/secretos"))
    g = _grupos(html)
    assert "litellm_master" in g["litellm"] and "litellm_master" in g["tienda"] and "litellm_master" in g["notas"]
    assert list(g)[-1] == G.SUELTOS and "editor_key" in g[G.SUELTOS], "los que no van a ninguna máquina, al final"
    assert list(g)[:3] == sorted(list(g)[:3]) and "CT 204" in g, "lo que no dice su servicio va por su máquina"
    fila = re.search(r'data-nombre="litellm_master".*?</li>', html.split("<strong>tienda</strong>")[1], re.S).group(0)
    assert "LiteLLM" in fila and "también en" in fila and "notas" in fila and "tienda" not in fila.split("también en")[1]
    assert 'href="/programas/tienda">Abrir el servicio' in html and 'aria-current="true">Servicio</a>' in html


def test_un_secreto_compartido_cuenta_una_vez(nav, doble):
    doble.texto_mapa = MAPA
    html = _html(nav.get("/secretos"))
    n = int(re.search(r'id="cuenta-secretos">(\d+)<', html).group(1))
    nombres = re.findall(r'data-nombre="(\w+)"', html)
    assert n == len(set(nombres)) < len(nombres)


def test_los_filtros_valen_en_todas_las_vistas(nav, doble):
    doble.texto_mapa = MAPA
    for por in ("servicio", "proveedor", "lista"):
        html = _html(nav.get(f"/secretos?por={por}&q=litellm_master"))
        assert set(re.findall(r'href="/secretos/(\w+)"', html.split('id="los-secretos"')[1])) == {"litellm_master"}, por
        assert f'name="por" value="{por}"' in html or por == "servicio"
        assert f"por={por}" in re.search(r'href="([^"]+)"[^>]*><span class="punto p-grave"', html).group(1) or por == "servicio"
    assert list(_grupos(_html(nav.get("/secretos?programa=notas")))) == ["notas"], "se pidió uno: solo ese"


def test_plegados_si_son_muchos_y_abiertos_si_se_busca(nav, doble, monkeypatch):
    from boveda import app as A
    monkeypatch.setattr(A, "ABRE_SOLOS", 1)
    doble.texto_mapa = MAPA
    assert not re.search(r'<details class="grupo"[^>]* open>', _html(nav.get("/secretos")))
    assert re.search(r'<details class="grupo"[^>]* open>', _html(nav.get("/secretos?q=litellm")))


def test_el_orden_lleva_a_la_lista(nav):
    html = _html(nav.get("/secretos?orden=cambio"))
    assert 'id="tabla-secretos"' in html and '<details class="grupo"' not in html
    assert 'id="tabla-secretos"' not in _html(nav.get("/secretos?por=raro"))


def test_por_proveedor_las_pestanas_cuentan_lo_que_sale(nav, doble):
    doble.texto_mapa = MAPA
    html = _html(nav.get("/secretos?por=proveedor"))
    todos = int(re.search(r'>Todos <span class="cuenta">(\d+)</span>', html).group(1))
    assert todos == len(set(re.findall(r'data-nombre="(\w+)"', html)))
    assert "Las contraseñas propias de cada servicio no salen aquí" in html


def test_ningun_valor_en_la_lista(nav, doble):
    for por in ("servicio", "proveedor", "lista"):
        html = _html(nav.get(f"/secretos?por={por}"))
        assert not any(v in html for d in doble.vault.values() for v in d.values())


def test_los_grupos_dicen_lo_peor_que_tienen():
    s = lambda n, nivel, *ds: {"nombre": n, "nivel": nivel, "servicios": [], "destinos": list(ds)}          # noqa: E731
    d = {"ct": 201, "servicio": "web"}
    g = G.por_servicio([s("a", "ok", d), s("b", "grave", d), s("c", "leve")], {"201": "CT 201"}, lambda svc, ct: "", {})
    assert [(x["titulo"], x["nivel"], len(x["filas"])) for x in g] == [("web", "grave", 2), (G.SUELTOS, "leve", 1)]
    assert G.por_servicio([], {}, lambda svc, ct: "", {}) == []


# ── Infraestructura ───────────────────────────────────────────────────────────

def test_cada_maquina_dice_si_coincide(abierto, doble):
    html = _html(abierto.get("/infraestructura"))
    assert html.count(">sin comparar</span>") == 2 and "Las máquinas aún no se han comparado" in html
    doble.solo_ct = {201: ["SUELTA"]}
    r = abierto.post("/comparar", {"volver": "infraestructura"})
    assert r.headers["Location"].endswith("/infraestructura")
    filas = dict(re.findall(r'<a href="/maquinas/(\d+)"><strong>.*?<span class="estado-fila"><span class="\w*">(.*?)</span>',
                            _html(abierto.get("/infraestructura")), re.S))
    assert filas == {"201": "1 por decidir", "202": "igual"}


def _con_nodo(estado, guests=()):
    from boveda import nodos_conexion as NC
    NC.guardar(estado, "pve", "192.0.2.10", 22, "ssh-ed25519", "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl")
    NC.guardar_inventario(estado, "pve", list(guests), "2099-01-01T00:00:00+00:00")


GUESTS = [{"id": str(i), "tipo": "ct", "nombre": f"maq{i}", "estado": "running", "permitido": True} for i in (201, 202, 301, 302)]


def test_las_que_no_tienen_servicios_salen_plegadas(abierto, estado):
    _con_nodo(estado, GUESTS)
    html = _html(abierto.get("/infraestructura"))
    plegadas = html.split('<details class="sin-servicios">')[1].split("</details>")[0]
    assert "2 máquinas sin servicios" in plegadas and "maq301" in plegadas and "maq201" not in plegadas
    assert "maq201" in html.split('<details class="sin-servicios">')[0]


def test_el_mantenimiento_del_nodo_va_en_su_menu(abierto, estado):
    _con_nodo(estado, GUESTS)
    html = _html(abierto.get("/infraestructura"))
    menu = html.split('class="menu-mas al-final"')[1].split("</details>")[0]
    assert 'action="/nodos/pve/comprobar"' in menu and 'action="/nodos/pve/configurar"' in menu and "/nodos/pve?ver=ajustes" in menu


def test_la_pagina_del_nodo_cerrada_no_da_nada_que_hacer(nav, estado):
    _con_nodo(estado, GUESTS)
    for ver in ("maquinas", "ajustes"):
        html = _html(nav.get(f"/nodos/pve?ver={ver}")).split("<main")[1].split("</main>")[0]
        assert "192.0.2.10" not in html and "<form" not in html, ver


# ── Nuevo servicio ────────────────────────────────────────────────────────────

def test_nuevo_servicio_empieza_por_la_maquina(abierto, estado):
    fuera = [{**g, "permitido": g["id"] != "202"} for g in GUESTS]                 # la 202 tiene un servicio, pero ya no deja entrar
    _con_nodo(estado, [*fuera, {"id": "140", "tipo": "ct", "nombre": "la-boveda", "estado": "running", "permitido": False}])
    html = _html(abierto.get("/programas/nuevo"))
    assert 'href="/maquinas/301?anadir=1#anadir"' in html and "maq301" in html and "la-boveda" not in html and "maq202" not in html
    assert 'name="servicio"' not in html and "/programas/nuevo?modo=mano" in html
    ficha = _html(abierto.get("/maquinas/301?anadir=1"))
    assert re.search(r'<details class="opcion" id="anadir" open>', ficha) and "Buscar en la máquina<small>" in ficha
    assert not re.search(r'id="anadir" open>', _html(abierto.get("/maquinas/301")))


def test_con_la_maquina_elegida_no_se_pide_su_numero(abierto, estado):
    _con_nodo(estado, GUESTS)
    html = _html(abierto.get("/programas/nuevo?ct=301&modo=mano"))
    assert '<input type="hidden" name="ct" value="301">' in html and "maq301" in html and 'list="maquinas"' not in html
    assert 'list="maquinas"' in _html(abierto.get("/programas/nuevo?ct=999&modo=mano")), "una que no se conoce se puede corregir"
    assert 'value="/opt/x/.env"' in _html(abierto.get("/programas/nuevo?ruta=/opt/x/.env"))


# ── Miembros ──────────────────────────────────────────────────────────────────

def test_los_agentes_estan_en_miembros(abierto):
    assert abierto.get("/agentes").headers["Location"].endswith("/miembros?ver=agentes")
    abierto.post("/agentes/testigos", {"nombre": "agente-uno", "alcance": "proponer"})
    html = _html(abierto.get("/miembros?ver=agentes"))
    fila = re.search(r'<li data-testigo="agente-uno">.*?</li>', html, re.S).group(0)
    assert "Lee y propone" in fila and "Revocar</button>" in fila and 'href="/agentes/conectar"' in html
    tid = re.search(r'action="(/agentes/testigos/[^"]+/revocar)"', fila).group(1)
    assert abierto.post(tid, {}).headers["Location"].endswith("/miembros?ver=agentes")
    html = _html(abierto.get("/miembros?ver=agentes"))
    assert 'data-testigo="agente-uno"' not in html and "agente-uno · revocado" in html
    assert 'id="testigos"' not in _html(abierto.get("/miembros")), "cada cosa en su pestaña"


def test_con_la_boveda_cerrada_solo_se_ve_cuantos(abierto):
    abierto.post("/agentes/testigos", {"nombre": "agente-uno", "alcance": "leer"})
    abierto.post("/bloquear")
    html = _html(abierto.get("/miembros?ver=agentes"))
    assert "1 agente activo" in html and "agente-uno" not in html and "Desbloquear para verlos" in html


@pytest.mark.parametrize("papel, ve", [("administrar", True), ("aprobar", False)])
def test_los_agentes_solo_los_ve_quien_administra(estado, doble, reloj, desbloqueo_simulado, papel, ve):
    from test_0130_roles import CONTRA, Persona, hacer_config
    from boveda.app import create_app
    app = create_app(hacer_config(estado, acceso="clave", url="https://boveda.ejemplo.org"), motor=doble, reloj=reloj)
    app.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA, papel)
    app.extensions["boveda"]["agentes"].crear_testigo("agente-uno", "leer")
    html = _html(Persona(app, "ana").get("/miembros?ver=agentes"))
    assert ("Los gestiona quien administra" in html) is not ve and "agente-uno" not in html


def test_lo_que_hay_en_cada_vista_es_lo_mismo(nav, doble):
    """Ningún secreto se pierde por el camino: las tres vistas juntas enseñan los mismos."""
    doble.texto_mapa = MAPA
    de = lambda u: set(re.findall(r'href="/secretos/(\w+)"', _html(nav.get(u)).split('id="los-secretos"')[1]))        # noqa: E731
    assert de("/secretos") == de("/secretos?por=lista") >= de("/secretos?por=proveedor") and _plano(_html(nav.get("/secretos")))
