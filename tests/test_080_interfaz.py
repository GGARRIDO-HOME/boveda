"""0.8: la interfaz del prototipo «Bóveda 4».

Menú lateral (Resumen · Gestión · Supervisión · Miembros y Configuración), cabecera con buscador, tema y avisos, y las
pantallas nuevas: Resumen, Infraestructura con árbol, Servicios en tarjetas, Buscar, Claves SSH, Dependencias,
Operaciones, Miembros y Configuración. Solo leen; ninguna enseña un valor.
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

from boveda import vistas_web as VW
from boveda.motor import claves as CL

STATIC = pathlib.Path(__file__).resolve().parents[1] / "boveda" / "static"
VALORES = ("valor-api-de-prueba-123", "clave-db-de-prueba-456")

MAPA_COMPARTIDO = """
services:
  api_token:
    rotacion: externa
    destinos:
    - ct: 201
      servicio: tienda
      var: API_TOKEN
    - ct: 202
      servicio: notas
      var: NOTAS_TOKEN
    - ct: 201
      servicio: caja
      var: TOKEN
  tienda_db:
    rotacion: interna
    destinos:
    - ct: 201
      servicio: tienda
      var: DB_PASSWORD
  libre_jwt:
    rotacion: interna
    destinos: []
infrastructure:
  cert_key:
    rotacion: no_rotar
    destinos: []
despliegues:
  tienda:
    ct: 201
    env: /opt/tienda/.env
  notas:
    ct: 202
    env: /opt/notas/.env
    mundo: desarrollo
"""


def _sin_valores(html):
    for v in VALORES:
        assert v not in html


def _menu(html):
    return html.split('<nav aria-label="Principal" class="menu">', 1)[1].split("</nav>", 1)[0]


# ── El armazón ────────────────────────────────────────────────────────────────
def test_la_cabecera_lleva_buscador_tema_avisos_y_sesion(abierto):
    html = abierto.get("/").get_data(as_text=True)
    cab = html.split('<header class="cabecera">', 1)[1].split("</header>", 1)[0]
    assert 'action="/buscar"' in cab and 'name="q"' in cab and "Ctrl K" in cab
    assert 'id="cambiar-tema" hidden' in cab                       # sin JS no hay botón que no hace nada
    assert 'href="/operaciones"' in cab and "Avisos: 0 por revisar" in cab and "<i " not in cab
    assert "Bloquear" in cab and 'id="abrir-menu"' in cab
    assert html.index("tema.js") < html.index("</head>") and 'tema.js"></script>' in html   # sin defer: sin parpadeo


def test_sin_estilos_ni_guiones_en_linea(abierto):
    """La CSP es default-src 'self': un style="" o un <script> en línea no se ejecutarían."""
    for ruta in ("/", "/infraestructura", "/programas", "/programas?vista=lista", "/buscar?q=tienda", "/claves-ssh",
                 "/dependencias", "/operaciones", "/miembros", "/configuracion", "/secretos/api_token"):
        html = abierto.get(ruta).get_data(as_text=True)
        assert not re.search(r"\sstyle=", html), ruta
        assert not re.search(r"<script(?![^>]*src=\"/static/)", html), ruta
        assert not re.search(r"\son[a-z]+=", html), ruta
        _sin_valores(html)


def test_la_campana_cuenta_lo_que_hay_que_revisar(abierto):
    abierto.post("/entregar/ensayo", {"ct": "201"})                  # el doble da PARCIAL en el 201
    html = abierto.get("/").get_data(as_text=True)
    assert "Avisos: 1 por revisar" in html and '<i aria-hidden="true"></i>' in html
    assert '<span class="num" aria-label="1 por revisar">1</span>' in _menu(html)


def test_la_campana_no_tumba_la_pagina(abierto, app, monkeypatch):
    def roto():
        raise OSError("diario ilegible")
    monkeypatch.setattr(app.extensions["boveda"]["diario"], "abiertas", roto)
    assert "Avisos: 0 por revisar" in abierto.get("/secretos").get_data(as_text=True)


def test_sin_entrar_no_hay_menu(estado, doble, reloj, desbloqueo_simulado):
    from test_040_acceso import Cliente, web
    c = Cliente(web(estado, doble, reloj))
    html = c.get("/entrar").get_data(as_text=True)
    assert 'class="lateral"' not in html and "/buscar" not in html and "Avisos" not in html


# ── Resumen ───────────────────────────────────────────────────────────────────
def test_el_resumen(abierto, doble):
    doble.texto_mapa = MAPA_COMPARTIDO
    html = abierto.get("/").get_data(as_text=True)
    assert "<h1>Resumen</h1>" in html
    cifras = dict(re.findall(r'<span>([A-Za-zé ]+)<strong>(\d+)</strong>', html))
    assert cifras == {"Equipos": "2", "Servicios": "2", "Secretos": "4", "Claves SSH": "0"}
    assert 'href="/dependencias?secreto=api_token"' in html            # el más compartido, en el mapa
    assert '<svg viewBox="0 0 720 ' in html and 'href="/secretos/api_token"' in html
    assert "Todo está al día" in html and 'href="/programas/tienda"' in html and 'href="/programas/notas"' in html


def test_el_resumen_avisa_y_los_errores_van_primero(abierto):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    html = abierto.get("/").get_data(as_text=True)
    assert "1 máquina(s) con cambios sin entregar o errores" in html and "Todo está al día" not in html
    teselas = re.findall(r'<a class="tesela caja" href="/programas/([a-z]+)"', html)
    assert teselas == ["tienda", "notas"]                              # la que tiene diferencias, primero


def test_resumen_vacio(abierto, doble):
    doble.texto_mapa = "services: {}\ninfrastructure: {}\ndespliegues: {}\n"
    html = abierto.get("/").get_data(as_text=True)
    assert "Ningún secreto tiene destinos todavía" in html and "Todavía no hay nada" in html


# ── Servicios ─────────────────────────────────────────────────────────────────
def test_servicios_en_tarjetas_y_en_lista(abierto):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    html = abierto.get("/programas").get_data(as_text=True)
    assert html.count('class="caja tarjeta"') == 2 and "visible para los agentes" in html
    assert re.search(r'Diferencias <span class="cuenta">1</span>', html)
    assert re.search(r'Sin comprobar <span class="cuenta">1</span>', html)
    solo = abierto.get("/programas?estado=cambios").get_data(as_text=True)
    assert 'href="/programas/tienda"' in solo and 'href="/programas/notas"' not in solo
    lista = abierto.get("/programas?vista=lista&estado=sin_ensayar").get_data(as_text=True)
    assert "<table>" in lista and 'href="/programas/notas"' in lista and 'href="/programas/tienda"' not in lista
    assert 'href="/programas?estado=sin_ensayar"' in lista               # volver a tarjetas sin perder el filtro
    raro = abierto.get("/programas?estado=%3Cx%3E&vista=otra").get_data(as_text=True)
    assert raro.count('class="caja tarjeta"') == 2 and "<x>" not in raro


# ── Buscar ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("q, servicios, maquinas, secretos", [
    ("tienda", ["tienda"], [], ["api_token", "tienda_db"]),
    ("201", ["tienda"], ["201"], ["api_token", "tienda_db"]),
    ("JWT", [], [], ["libre_jwt"]),
    ("nada-de-nada", [], [], []),
])
def test_buscar(abierto, q, servicios, maquinas, secretos):
    html = abierto.get(f"/buscar?q={q}").get_data(as_text=True)
    principal = html.split('<main id="principal"', 1)[1]
    assert re.findall(r'<li><a href="/programas/([a-z]+)">', principal) == servicios
    assert re.findall(r'<li><a href="/maquinas/([a-z0-9-]+)">', principal) == maquinas
    assert re.findall(r'<li><a href="/secretos/([a-z_]+)">', principal) == secretos
    _sin_valores(html)
    if not (servicios or maquinas or secretos):
        assert "Sin coincidencias." in html


def test_buscar_nunca_mira_los_valores(abierto):
    html = abierto.get("/buscar?q=valor-api-de-prueba").get_data(as_text=True)
    assert "Sin coincidencias." in html


def test_buscar_escapa_y_corta(abierto):
    html = abierto.get("/buscar?q=%3Cscript%3Ealert(1)%3C/script%3E").get_data(as_text=True)
    assert "<script>alert" not in html and "&lt;script&gt;" in html
    largo = abierto.get("/buscar?q=" + "a" * 500).get_data(as_text=True)
    assert "a" * 101 not in largo
    assert "resultado" not in abierto.get("/buscar").get_data(as_text=True)


def test_buscar_sin_desbloquear_tambien(nav):
    assert 'href="/programas/tienda"' in nav.get("/buscar?q=tienda").get_data(as_text=True)


# ── Claves SSH ────────────────────────────────────────────────────────────────
def test_claves_ssh(abierto, doble):
    privada = CL.generar("ssh")
    publica = CL.publica("ssh", privada)
    doble.texto_mapa = MAPA_COMPARTIDO.replace("infrastructure:\n", f"""  deploy_key:
    rotacion: interna
    tipo: ssh
    publica: {publica}
    destinos:
    - ct: 202
      formato: authorized_keys
      usuario: deploy
    - ct: 201
      formato: clave_ssh
      ruta: /home/deploy/.ssh/id_deploy
infrastructure:
""")
    html = abierto.get("/claves-ssh").get_data(as_text=True)
    assert 'href="/secretos/deploy_key"' in html and CL.huella("ssh", publica) in html
    assert "autoriza la pública a <code>deploy</code>" in html and "la privada en <code>/home/deploy/.ssh/id_deploy</code>" in html
    assert privada not in html and "PRIVATE KEY" not in html
    assert 'href="/destinos#clave-entrada"' in html
    assert "Claves SSH<strong>1</strong>" in abierto.get("/").get_data(as_text=True)


def test_claves_ssh_vacio(abierto):
    assert "Ninguna todavía" in abierto.get("/claves-ssh").get_data(as_text=True)


# ── Dependencias ──────────────────────────────────────────────────────────────
def test_el_diagrama_coloca_cada_cosa_en_su_fila(abierto, app, doble):
    doble.texto_mapa = MAPA_COMPARTIDO
    with app.test_request_context():
        from boveda import app as A
        s = next(x for x in A.secretos() if x["nombre"] == "api_token")
        d = VW.diagrama(s, A.arbol())
    assert [f["svc"] for f in d["filas"]] == ["tienda", "notas", "caja"]
    assert d["alto"] == 3 * VW.FILA + 2 * VW.MARGEN and d["ancho"] == 1000
    cajas = {c["titulo"]: c for c in d["cajas"]}
    assert set(cajas) == {"api_token", "tienda", "notas", "caja", "CT 201", "CT 202"}
    assert cajas["api_token"]["y"] + 26 == d["alto"] / 2                       # el secreto, a media altura
    filas_201 = [cajas["tienda"]["y"] + 24, cajas["caja"]["y"] + 24]
    assert cajas["CT 201"]["y"] + 24 == sum(filas_201) / 2                     # la máquina, entre sus servicios
    assert len(d["lineas"]) == 6                                               # 3 al secreto y 3 a las máquinas
    assert cajas["caja"]["url"] == "" and cajas["tienda"]["url"] == "/programas/tienda"   # «caja» no es un programa
    assert cajas["CT 201"]["url"] == "/maquinas/201"


def test_diagrama_mini_y_nombres_largos(abierto, app, doble):
    with app.test_request_context():
        from boveda import app as A
        s = dict(next(x for x in A.secretos() if x["nombre"] == "api_token"), nombre="n" * 60)
        d = VW.diagrama(s, A.arbol(), mini=True)
    assert d["ancho"] == 720 and max(c["x"] + c["w"] for c in d["cajas"]) <= 720
    assert d["cajas"][0]["titulo"] == "n" * 21 + "…"


def test_la_pagina_de_dependencias(abierto, doble):
    doble.texto_mapa = MAPA_COMPARTIDO
    html = abierto.get("/dependencias").get_data(as_text=True)
    assert '<option value="api_token" selected>' in html                       # el más compartido
    cables = html.split('<g class="cables">', 1)[1].split("</g>", 1)[0]
    assert "3 servicios en 2 máquinas" in html and cables.count("<path d=\"M") == 6
    html = abierto.get("/dependencias?secreto=tienda_db").get_data(as_text=True)
    assert '<option value="tienda_db" selected>' in html and "1 servicio en 1 máquina" in html
    html = abierto.get("/dependencias?secreto=libre_jwt").get_data(as_text=True)   # sin destinos: el de siempre
    assert '<option value="api_token" selected>' in html
    html = abierto.get("/dependencias?secreto=%3Cx%3E").get_data(as_text=True)
    assert "<x>" not in html and '<option value="api_token" selected>' in html


def test_dependencias_sin_destinos(abierto, doble):
    doble.texto_mapa = "services:\n  solo:\n    rotacion: interna\n    destinos: []\ninfrastructure: {}\ndespliegues: {}\n"
    assert "Ningún secreto tiene destinos todavía" in abierto.get("/dependencias").get_data(as_text=True)


def test_el_secreto_enlaza_su_mapa(abierto):
    assert 'href="/dependencias?secreto=api_token"' in abierto.get("/secretos/api_token").get_data(as_text=True)
    assert "/dependencias?secreto=libre_jwt" not in abierto.get("/secretos/libre_jwt").get_data(as_text=True)


# ── Operaciones ───────────────────────────────────────────────────────────────
def test_operaciones_por_fases(abierto):
    html = abierto.get("/operaciones").get_data(as_text=True)
    assert "Nada a medias." in html and "Ninguna en la última simulación" in html
    assert re.search(r"Sin comprobar<strong>2</strong>", html) and "Máquinas al día<strong>0 de 2</strong>" in html
    assert 'action="/salud/verificar"' in html and "Ninguna pendiente." in html
    abierto.post("/entregar/ensayo", {"ct": "201"})
    html = abierto.get("/operaciones").get_data(as_text=True)
    dif = html.split("Diferencias detectadas", 1)[1].split("</section>", 1)[0]
    assert 'href="/maquinas/201"' in dif and "tienda" in dif
    assert 'Incidencias<strong class="mal">1</strong>' in html


def test_operaciones_con_una_operacion_a_medias(abierto, app):
    app.extensions["boveda"]["diario"].abrir("rotar", "api_token", ["201"], "local@web")
    html = abierto.get("/operaciones").get_data(as_text=True)
    assert "1 operación(es) sin terminar" in html and "<code>api_token</code>" in html
    assert 'href="/salud#motor"' in html


def test_operaciones_sin_desbloquear_no_mira_propuestas(nav):
    html = nav.get("/operaciones").get_data(as_text=True)
    assert "Propuestas de agentes" not in html and "Diferencias detectadas" in html


# ── Miembros y Configuración ──────────────────────────────────────────────────
def test_miembros_con_tailscale(abierto):
    html = abierto.get("/miembros").get_data(as_text=True)
    assert "La bóveda no tiene roles" in html and "Tailscale" in html and "0 token(s) de agente" in html


def test_miembros_con_usuario_y_contrasena(estado, doble, reloj, desbloqueo_simulado):
    from test_040_acceso import CONTRA, Cliente, web
    app = web(estado, doble, reloj)
    app.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    app.extensions["boveda"]["acceso"].crear_usuario("bea")
    c = Cliente(app)
    assert c.entrar().status_code == 302
    html = c.get("/miembros").get_data(as_text=True)
    assert "<strong>ana</strong> <span class=\"suave\">(tú)</span>" in html and "<strong>bea</strong>" in html
    assert "sin contraseña (pendiente del enlace)" in html and "1 sesión abierta" in html
    lateral = html.split('class="lateral"', 1)[1].split("</aside>", 1)[0]
    assert 'href="/acceso"' in lateral and 'action="/salir"' in lateral


def test_configuracion_lleva_a_todo(abierto):
    html = abierto.get("/configuracion").get_data(as_text=True)
    # 0.8.5: Guardar sale de Configuración: es el botón «Publicar» de la cabecera.
    for ruta in ("/nodos", "/destinos", "/adoptar", "/repositorio", "/versiones", "/agentes",
                 "/propuestas", "/salud", "/ayuda"):
        assert f'href="{ruta}"' in html, ruta
    abierto.post("/bloquear")
    cerrada = abierto.get("/configuracion").get_data(as_text=True)
    assert 'href="/nodos"' not in cerrada and "necesita la sesión desbloqueada" in cerrada
    assert 'href="/agentes"' in cerrada and 'href="/salud"' in cerrada


# ── Secretos: Compartidos y Externos ─────────────────────────────────────────
def test_secretos_compartidos_y_externos(abierto, doble):
    doble.texto_mapa = MAPA_COMPARTIDO
    html = abierto.get("/secretos").get_data(as_text=True)
    assert re.search(r'>Compartidos <span class="cuenta">\(1\)</span>', html)
    assert re.search(r'>Externos <span class="cuenta">\(1\)</span>', html)
    for estado in ("compartido", "externo"):
        filas = re.findall(r'<tr data-buscar="[^"]*"><td><a href="/secretos/([a-z0-9_]+)"',
                           abierto.get(f"/secretos?estado={estado}").get_data(as_text=True))
        assert filas == ["api_token"], estado


# ── El JS (node, con un DOM de mentira) ──────────────────────────────────────
NODE = shutil.which("node")
ARNES = r"""
const fs = require("fs");
const almacen = {}; const oy = {}; const docOy = {};
const el = (id) => ({id, hidden: true, attrs: {}, clases: new Set(), title: "", oy: {},
  setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k] ?? null; },
  addEventListener(n, f) { this.oy[n] = f; }, focus() { global.foco = this.id; }, select() { global.sel = this.id; },
  contains(x) { return x === this; }, querySelector() { return els.primero; },
  classList: null});
const els = {"cambiar-tema": el("cambiar-tema"), "abrir-menu": el("abrir-menu"), "lateral": el("lateral"),
             "buscar-global": el("buscar-global"), primero: el("primero")};
for (const e of Object.values(els)) { e.classList = {add: c => e.clases.add(c), remove: c => e.clases.delete(c),
  contains: c => e.clases.has(c)}; }
const raiz = {attrs: {}, className: "", setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k] ?? null; }};
global.document = {documentElement: raiz, getElementById: id => els[id] || null,
  addEventListener(n, f) { (docOy[n] = docOy[n] || []).push(f); }};
global.window = {localStorage: {getItem: k => almacen[k] ?? null, setItem: (k, v) => { almacen[k] = v; }},
  matchMedia: q => ({matches: process.argv[4] === "oscuro"})};
const pasos = JSON.parse(process.argv[3]); const salida = [];
if (process.argv[5]) almacen["boveda-tema"] = process.argv[5];
eval(fs.readFileSync(process.argv[2] + "/tema.js", "utf8"));
eval(fs.readFileSync(process.argv[2] + "/interfaz.js", "utf8"));
for (const p of pasos) {
  if (p === "tema") els["cambiar-tema"].oy.click();
  if (p === "menu") els["abrir-menu"].oy.click({stopPropagation() {}});
  if (p === "fuera") docOy.click.forEach(f => f({target: {}}));
  if (p === "ctrlk") docOy.keydown.forEach(f => f({ctrlKey: true, key: "k", preventDefault() { global.prev = 1; }}));
  if (p === "escape") docOy.keydown.forEach(f => f({key: "Escape"}));
  salida.push({tema: raiz.getAttribute("data-theme"), guardado: almacen["boveda-tema"] ?? null,
    pulsado: els["cambiar-tema"].getAttribute("aria-pressed"), visible: !els["cambiar-tema"].hidden,
    menu: els.lateral.clases.has("abierto"), expandido: els["abrir-menu"].getAttribute("aria-expanded"),
    foco: global.foco ?? null, js: raiz.className.includes("js")});
}
console.log(JSON.stringify(salida));
"""


def _js(tmp_path, pasos, sistema="claro", guardado=""):
    if not NODE:
        pytest.skip("sin node")
    arnes = tmp_path / "arnes.js"
    arnes.write_text(ARNES)
    r = subprocess.run([NODE, str(arnes), str(STATIC), json.dumps(pasos), sistema, guardado],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_js_el_tema_se_cambia_y_se_recuerda(tmp_path):
    a, b, c = _js(tmp_path, ["nada", "tema", "tema"])
    assert a == dict(a, tema=None, guardado=None, pulsado="false", visible=True, js=True)
    assert b["tema"] == "dark" and b["guardado"] == "dark" and b["pulsado"] == "true"
    assert c["tema"] == "light" and c["guardado"] == "light" and c["pulsado"] == "false"


def test_js_sin_elegir_manda_el_sistema_y_lo_guardado_manda_sobre_el(tmp_path):
    (a, b) = _js(tmp_path, ["nada", "tema"], sistema="oscuro")
    assert a["pulsado"] == "true" and b["tema"] == "light"
    (c,) = _js(tmp_path, ["nada"], sistema="oscuro", guardado="light")
    assert c["tema"] == "light" and c["pulsado"] == "false"
    (d,) = _js(tmp_path, ["nada"], guardado="<script>")
    assert d["tema"] is None                                            # lo raro de localStorage no se pone


def test_js_el_menu_del_movil(tmp_path):
    abierto, fuera, otra, esc = _js(tmp_path, ["menu", "fuera", "menu", "escape"])
    assert abierto["menu"] and abierto["expandido"] == "true" and abierto["foco"] == "primero"
    assert not fuera["menu"] and fuera["expandido"] == "false"
    assert otra["menu"] and not esc["menu"] and esc["foco"] == "abrir-menu"


def test_js_ctrl_k_lleva_al_buscador(tmp_path):
    (a,) = _js(tmp_path, ["ctrlk"])
    assert a["foco"] == "buscar-global"


def test_sin_js_el_menu_del_movil_se_ve_entero():
    css = (STATIC / "estilo.css").read_text()
    assert ".js .lateral { position: fixed; width: 260px; display: none; }" in css
    assert ".js .lateral.abierto { display: flex;" in css
