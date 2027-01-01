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
    assert 'href="/#pendiente"' in cab and re.search(r"Avisos: \d+ por revisar", cab)
    assert "Bloquear" in cab and 'id="abrir-menu"' in cab
    assert html.index("tema.js") < html.index("</head>") and 'tema.js"></script>' in html   # sin defer: sin parpadeo


def test_sin_estilos_ni_guiones_en_linea(abierto):
    """La CSP es default-src 'self': un style="" o un <script> en línea no se ejecutarían."""
    for ruta in ("/", "/infraestructura", "/programas", "/programas?vista=lista", "/buscar?q=tienda", "/claves-ssh",
                 "/claves-ssh?vista=mapa", "/programas?vista=mapa", "/infraestructura?vista=mapa", "/conectar",
                 "/aceptar", "/miembros", "/configuracion", "/secretos/api_token", "/programas/tienda"):
        html = abierto.get(ruta).get_data(as_text=True)
        assert not re.search(r"\sstyle=", html), ruta
        assert not re.search(r"<script(?![^>]*src=\"/static/)", html), ruta
        assert not re.search(r"\son[a-z]+=", html), ruta
        _sin_valores(html)


def test_la_campana_cuenta_lo_que_hay_que_revisar(abierto):
    """0.8.14: la campana cuenta lo mismo que lista el Resumen (lo grave y lo que hay que revisar)."""
    html = abierto.get("/").get_data(as_text=True)
    n = len(re.findall(r'<li class="(?:grave|leve)" data-clave=', html))
    assert n and f"Avisos: {n} por revisar" in html and '<i aria-hidden="true"></i>' in html
    assert f'<span class="num" aria-label="{n} por revisar">{n}</span>' in _menu(html)
    abierto.post("/entregar/ensayo", {"ct": "201"})                  # el doble da PARCIAL en el 201
    html = abierto.get("/").get_data(as_text=True)
    m = len(re.findall(r'<li class="(?:grave|leve)" data-clave=', html))
    assert f"Avisos: {m} por revisar" in html and 'data-clave="diferencias"' in html


def test_la_campana_no_tumba_la_pagina(abierto, app, monkeypatch):
    from boveda import pendiente as PEN

    def roto(*a, **kw):
        raise OSError("diario ilegible")
    monkeypatch.setattr(PEN, "calcular", roto)
    r = abierto.get("/secretos")
    assert r.status_code == 200 and "Avisos: " in r.get_data(as_text=True)


def test_sin_entrar_no_hay_menu(estado, doble, reloj, desbloqueo_simulado):
    from test_040_acceso import Cliente, web
    c = Cliente(web(estado, doble, reloj))
    html = c.get("/entrar").get_data(as_text=True)
    assert 'class="lateral"' not in html and "/buscar" not in html and "Avisos" not in html


# ── Resumen ───────────────────────────────────────────────────────────────────
def test_el_resumen(abierto, doble):
    """0.8.14 (I2): las cuatro cifras con su estado y, debajo, todo lo pendiente (absorbe Operaciones)."""
    doble.texto_mapa = MAPA_COMPARTIDO
    html = abierto.get("/").get_data(as_text=True)
    assert "<h1>Resumen</h1>" in html
    cifras = dict(re.findall(r'<span>([A-Za-zé ]+)<strong>(\d+)</strong>', html))
    assert cifras == {"Equipos": "2", "Servicios": "2", "Secretos": "4", "Claves SSH": "0"}
    assert 'href="/infraestructura?nivel=leve"' in html                # la cifra abre su lista por lo más urgente
    assert '<h2 id="pendiente">' in html and 'data-clave="sin_comparar"' in html and "Comparar todas</button>" in html
    assert "/dependencias" not in html and 'action="/comparar"' in html


def test_el_resumen_avisa_y_los_errores_van_primero(abierto, app, doble):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    doble.fallar["verificar"] = "DISTINTO"                       # un grave que se calcula después de un leve
    abierto.post("/salud/verificar")
    app.extensions["boveda"]["diario"].abrir("rotar", "api_token", ["201"], "local@web")
    html = abierto.get("/").get_data(as_text=True)
    claves = re.findall(r'<li class="(grave|leve|info)" data-clave="([a-z_]+)"', html)
    assert claves[0] == ("grave", "abierta") and ("leve", "diferencias") in claves
    assert [g for g, _ in claves] == sorted([g for g, _ in claves], key=["grave", "leve", "info"].index)
    assert "Ver en el mapa" in html and 'href="/infraestructura?vista=mapa&amp;sel=maq:201"' in html


def test_resumen_vacio(abierto, doble):
    doble.texto_mapa = "services: {}\ninfrastructure: {}\ndespliegues: {}\n"
    html = abierto.get("/").get_data(as_text=True)
    assert "Todavía no hay nada" in html and 'data-clave="sin_comparar"' not in html


# ── Servicios ─────────────────────────────────────────────────────────────────
def test_servicios_en_tarjetas_lista_o_mapa(abierto):
    """0.8.14 (I2): las pestañas de estado comunes y tarjetas, lista o mapa (máquina → servicio → secretos)."""
    abierto.post("/entregar/ensayo", {"ct": "201"})                  # tienda con diferencias; notas sin simular
    html = abierto.get("/programas").get_data(as_text=True)
    assert html.count('class="caja tarjeta"') == 2 and "visible para los agentes" in html
    assert re.search(r'Por revisar <span class="cuenta">2</span>', html) and re.search(r'Al día <span class="cuenta">0</span>', html)
    assert abierto.get("/programas?nivel=ok").get_data(as_text=True).count('class="caja tarjeta"') == 0
    lista = abierto.get("/programas?vista=lista&nivel=leve").get_data(as_text=True)
    assert "<table>" in lista and 'href="/programas/notas"' in lista and 'href="/programas/tienda"' in lista
    assert 'href="/programas?nivel=leve"' in lista                       # volver a tarjetas sin perder el filtro
    mapa = abierto.get("/programas?vista=mapa").get_data(as_text=True)
    cajas = re.findall(r'<a href="(/[a-z]+/[a-z0-9_]+)" aria-label', mapa)
    assert {"/maquinas/201", "/programas/tienda", "/secretos/api_token"} <= set(cajas)
    assert cajas.count("/secretos/api_token") == 1                         # un secreto compartido sale una vez
    raro = abierto.get("/programas?nivel=%3Cx%3E&vista=otra").get_data(as_text=True)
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
    html = abierto.get("/claves-ssh?ver=servicios").get_data(as_text=True)
    assert 'href="/secretos/deploy_key"' in html and CL.huella("ssh", publica) in html
    # 0.8.14 (I2): la lista va por la máquina en la que entra cada clave (o donde está su privada)
    grupos = re.findall(r'<h2><a href="/maquinas/(\d+)">', html)
    assert grupos == ["201", "202"]
    assert "autoriza la pública a deploy" in html and "la privada en /home/deploy/.ssh/id_deploy" in html
    assert privada not in html and "PRIVATE KEY" not in html
    assert 'href="/claves-ssh/entrada"' in abierto.get("/claves-ssh?ver=boveda").get_data(as_text=True)
    mapa = abierto.get("/claves-ssh?vista=mapa").get_data(as_text=True)
    assert "Dónde está la privada" in mapa and mapa.split('<g class="cables">', 1)[1].split("</g>", 1)[0].count("<path") == 2
    detalle = abierto.get("/claves-ssh?vista=mapa&sel=clave:deploy_key").get_data(as_text=True)
    assert 'id="detalle"' in detalle and 'href="/secretos/deploy_key"' in detalle and privada not in detalle
    assert "Claves SSH<strong>1</strong>" in abierto.get("/").get_data(as_text=True)


def test_claves_ssh_vacio(abierto):
    assert "Ninguna todavía" in abierto.get("/claves-ssh?ver=servicios").get_data(as_text=True)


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


def test_dependencias_lleva_a_la_ficha_del_secreto(abierto, doble):
    """0.8.14 (I2): el mapa de cada secreto está en su ficha."""
    doble.texto_mapa = MAPA_COMPARTIDO
    r = abierto.get("/dependencias?secreto=tienda_db")
    assert r.status_code == 302 and r.headers["Location"].endswith("/secretos/tienda_db")
    assert abierto.get("/dependencias?secreto=%3Cx%3E").headers["Location"].endswith("/secretos")
    assert abierto.get("/dependencias").headers["Location"].endswith("/secretos")


def test_el_secreto_lleva_su_mapa(abierto, doble):
    doble.texto_mapa = MAPA_COMPARTIDO
    lista = abierto.get("/secretos/api_token").get_data(as_text=True)
    assert 'href="/secretos/api_token?vista=mapa"' in lista and '<g class="cables">' not in lista      # 0.17.0: si se pide
    html = abierto.get("/secretos/api_token?vista=mapa").get_data(as_text=True)
    cables = html.split('<g class="cables">', 1)[1].split("</g>", 1)[0]
    assert "A dónde va api_token" in html and cables.count('<path d="M') == 6
    assert '<g class="cables">' not in abierto.get("/secretos/libre_jwt?vista=mapa").get_data(as_text=True)   # sin destinos


# ── Operaciones, ya en el Resumen ─────────────────────────────────────────────
def test_operaciones_lleva_al_resumen(abierto):
    r = abierto.get("/operaciones")
    assert r.status_code == 302 and r.headers["Location"].endswith("/#pendiente")


def test_una_operacion_a_medias_en_el_resumen(abierto, app):
    app.extensions["boveda"]["diario"].abrir("rotar", "api_token", ["201"], "local@web")
    html = abierto.get("/").get_data(as_text=True)
    item = html.split('data-clave="abierta"', 1)[1].split("</li>", 1)[0]
    assert "rotar de api_token a medias" in item and 'action="/operaciones/reanudar"' in item and "Marcarla como resuelta" in item


def test_sin_desbloquear_el_resumen_no_mira_propuestas_ni_ofrece_botones(nav, app):
    app.extensions["boveda"]["diario"].abrir("rotar", "api_token", ["201"], "local@web")
    html = nav.get("/").get_data(as_text=True)
    assert 'data-clave="propuesta"' not in html and 'data-clave="abierta"' in html
    assert 'action="/operaciones/reanudar"' not in html


# ── Miembros y Configuración ──────────────────────────────────────────────────
def test_miembros_con_tailscale(abierto):
    html = abierto.get("/miembros").get_data(as_text=True)
    assert "Entra quien Tailscale deja pasar" in html and "Invitar a una persona" not in html and "Agentes <span class=\"cuenta\">0</span>" in html


def test_miembros_con_usuario_y_contrasena(estado, doble, reloj, desbloqueo_simulado):
    from test_040_acceso import CONTRA, Cliente, web
    app = web(estado, doble, reloj)
    app.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    app.extensions["boveda"]["acceso"].crear_usuario("bea")
    c = Cliente(app)
    assert c.entrar().status_code == 302
    html = c.get("/miembros").get_data(as_text=True)
    assert "<strong>ana</strong> <span class=\"suave\">(tú)</span>" in html and "<strong>bea</strong>" in html
    assert "sin contraseña (dale un enlace)" in html and "1 sesión abierta" in html
    lateral = html.split('class="lateral"', 1)[1].split("</aside>", 1)[0]
    assert 'href="/acceso"' in lateral and 'action="/salir"' in lateral


def test_configuracion_en_cuatro_filas(abierto):
    """0.8.14 (I2): Repositorio, Versiones, Avisos (0.9.0), Firma (0.9.2) y Ayuda. Lo demás se fue a donde se usa."""
    html = abierto.get("/configuracion").get_data(as_text=True)
    filas = html.split('<ul class="filas">', 1)[1].split("</ul>", 1)[0]
    assert re.findall(r'href="([^"]+)"', filas) == ["/repositorio", "/versiones", "/configuracion/avisos",
                                                       "/configuracion/firma", "/ayuda"]
    for ruta in ("/nodos", "/destinos", "/adoptar", "/agentes", "/propuestas", "/entornos"):
        assert f'href="{ruta}"' not in filas, ruta
    assert 'href="/salud"' in abierto.get("/ayuda").get_data(as_text=True)        # el informe técnico, en Ayuda
    miembros = abierto.get("/miembros?ver=agentes").get_data(as_text=True)
    assert 'href="/agentes/conectar"' in miembros and 'href="/propuestas"' in miembros
    abierto.post("/bloquear")
    cerrada = abierto.get("/configuracion").get_data(as_text=True)
    assert 'href="/repositorio"' not in cerrada and 'href="/configuracion/avisos"' not in cerrada
    assert "necesita la sesión desbloqueada" in cerrada
    assert 'href="/ayuda"' in cerrada


# ── Secretos: Compartidos y Externos ─────────────────────────────────────────
def test_secretos_compartidos_y_externos(abierto, doble):
    doble.texto_mapa = MAPA_COMPARTIDO
    html = abierto.get("/secretos").get_data(as_text=True)
    assert ">Compartidos (1)</option>" in html and ">Externos (1)</option>" in html
    for estado in ("compartido", "externo"):
        filas = re.findall(r'<tr data-buscar="[^"]*"><td>(?:<span class="punto p-[a-z]+" aria-hidden="true"></span> )?<a href="/secretos/([a-z0-9_]+)"',
                           abierto.get(f"/secretos?por=lista&tipo={estado}").get_data(as_text=True))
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
