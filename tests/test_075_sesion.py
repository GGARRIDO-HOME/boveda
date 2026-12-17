"""0.7.5: la sesión desbloqueada no se cierra con el dueño delante.

El navegador cuenta el uso que el servidor no ve (static/sesion.js) y avisa antes del bloqueo; el servidor sigue
mandando: caduca a los BOVEDA_SESION_MIN sin uso y, se use o no, a las BOVEDA_SESION_MAX_HORAS de desbloquearla.
"""
import json
import re
import shutil
import subprocess
import pathlib

import pytest

from boveda import config as C
from boveda import seguridad as S

STATIC = pathlib.Path(__file__).resolve().parents[1] / "boveda" / "static"


def _csrf(nav):
    m = re.search(r'name="_csrf" value="([^"]+)"', nav.get("/salud").get_data(as_text=True))
    return m.group(1)


def _estado(nav):
    r = nav.get("/sesion/estado")
    assert r.status_code == 200
    return r.get_json()


def _seguir(nav, tok):
    return nav.c.post("/sesion/seguir", data={"_csrf": tok})


def _min(app):
    return app.config["BOVEDA"].sesion_min


# ── El servidor ──────────────────────────────────────────────────────────────
def test_preguntar_el_estado_no_la_alarga(abierto, app, reloj):
    reloj.avanzar(_min(app) * 60 - 100)
    j = _estado(abierto)
    assert j["desbloqueada"] and 90 <= j["quedan"] <= 100
    reloj.avanzar(101)
    assert _estado(abierto) == {"desbloqueada": False, "quedan": 0, "tope": False}


def test_el_estado_no_va_al_registro(abierto, app):
    auditoria = app.extensions["boveda"]["auditoria"].fichero
    antes = auditoria.read_text()
    _estado(abierto)
    assert auditoria.read_text() == antes


def test_seguir_la_alarga(abierto, app, reloj):
    tok = _csrf(abierto)
    reloj.avanzar(_min(app) * 60 - 30)
    r = _seguir(abierto, tok)
    assert r.status_code == 200
    j = r.get_json()
    assert j["desbloqueada"] and j["quedan"] == _min(app) * 60 and j["tope"] is False
    reloj.avanzar(_min(app) * 60 - 1)
    assert _estado(abierto)["desbloqueada"]


def test_seguir_sin_csrf_no_vale(abierto, app, reloj):
    reloj.avanzar(_min(app) * 60 - 30)
    assert abierto.c.post("/sesion/seguir", data={}).status_code == 403
    assert abierto.c.post("/sesion/seguir", data={"_csrf": "otro"}).status_code == 403
    reloj.avanzar(31)
    assert not _estado(abierto)["desbloqueada"]


def test_el_tope_de_horas_manda_aunque_se_use(abierto, app, reloj):
    tope = app.config["BOVEDA"].sesion_max_horas * 3600
    assert tope == 12 * 3600
    tok = _csrf(abierto)
    pasado = 0
    while pasado + 600 < tope - _min(app) * 60:          # uso continuo, cada 10 min
        reloj.avanzar(600)
        pasado += 600
        assert _seguir(abierto, tok).get_json()["tope"] is False
    reloj.avanzar(600)
    pasado += 600
    j = _seguir(abierto, tok).get_json()
    assert j["tope"] is True and j["quedan"] == tope - pasado
    reloj.avanzar(j["quedan"])
    assert _seguir(abierto, tok).status_code in (200, 403)
    assert not _estado(abierto)["desbloqueada"]
    assert abierto.get("/secretos/nuevo").status_code == 302          # hay que volver a desbloquear


def test_sin_tope_la_sesion_dura_mientras_se_use(estado, doble, reloj, desbloqueo_simulado):
    from boveda.app import create_app as crear_app
    from conftest import Navegador, hacer_config
    app = crear_app(hacer_config(estado, sesion_max_horas=0), motor=doble, reloj=reloj)
    nav = Navegador(app)
    nav.get("/salud")
    assert nav.desbloquear().status_code == 302
    tok = _csrf(nav)
    for _ in range(180):                                 # 30 h de uso, cada 10 min
        reloj.avanzar(600)
        assert _seguir(nav, tok).get_json()["desbloqueada"]
    reloj.avanzar(24 * 3600)
    assert not _estado(nav)["desbloqueada"]


def test_desbloquear_de_nuevo_reinicia_el_tope(abierto, app, reloj):
    reloj.avanzar(11 * 3600 + 50 * 60)
    abierto.post("/bloquear")
    assert abierto.desbloquear().status_code == 302
    assert _estado(abierto)["quedan"] == _min(app) * 60


def test_bloquear_pone_el_tope_a_cero():
    s = S.Sesion(sid="a", csrf="b", creada=0, usada=0, identidad=bytearray(b"x"), abierta=50.0, expira=60.0)
    s.bloquear()
    assert s.abierta == 0.0 and s.expira == 0.0 and s.identidad is None


@pytest.mark.parametrize("ahora,horas,esperado", [(100.0, 1, 100.0 + 900), (3000.0, 1, 3600.0), (3000.0, 0, 3900.0)])
def test_alargar(ahora, horas, esperado):
    s = S.Sesion(sid="a", csrf="b", creada=0, usada=0, abierta=0.0)
    s.alargar(ahora, 15, horas)
    assert s.expira == esperado
    assert s.en_el_tope(horas) is (horas > 0 and esperado == 3600.0)


def test_la_config_lee_el_tope(monkeypatch, tmp_path):
    monkeypatch.setenv("BOVEDA_SESION_MAX_HORAS", "4")
    monkeypatch.setenv("BOVEDA_SESION_MIN", "20")
    assert C.Config.desde_entorno().sesion_max_horas == 4
    monkeypatch.delenv("BOVEDA_SESION_MAX_HORAS")
    assert C.Config.desde_entorno().sesion_max_horas == 12


# ── La página ────────────────────────────────────────────────────────────────
def test_abierta_lleva_el_aviso_y_el_vigia(abierto, app):
    html = abierto.get("/salud").get_data(as_text=True)
    assert 'src="/static/sesion.js"' in html
    assert 'id="sesion-aviso"' in html and 'id="sesion-seguir"' in html and 'id="sesion-cuenta"' in html
    m = re.search(r'<div id="sesion-vigia" hidden data-quedan="(\d+)" data-aviso="(\d+)"', html)
    assert m and int(m.group(1)) == _min(app) * 60 and int(m.group(2)) == 120
    assert 'data-seguir="/sesion/seguir"' in html and 'data-estado="/sesion/estado"' in html
    assert re.search(r'data-csrf="%s"' % re.escape(_csrf(abierto)), abierto.get("/salud").get_data(as_text=True))
    assert "abierta · " not in html               # ya no hay cuenta de minutos que engañe: el aviso llega a tiempo


def test_bloqueada_no_lleva_el_aviso(nav):
    html = nav.get("/salud").get_data(as_text=True)
    assert "sesion.js" not in html and "sesion-aviso" not in html and "sesion-vigia" not in html


def test_el_aviso_no_pasa_de_la_mitad_de_la_sesion(estado, doble, reloj, desbloqueo_simulado):
    from boveda.app import create_app as crear_app
    from conftest import Navegador, hacer_config
    app = crear_app(hacer_config(estado, sesion_min=2), motor=doble, reloj=reloj)
    nav = Navegador(app)
    nav.get("/salud")
    nav.desbloquear()
    assert 'data-aviso="60"' in nav.get("/salud").get_data(as_text=True)


def test_el_js_usa_los_ids_de_la_pagina():
    js = (STATIC / "sesion.js").read_text()
    for i in ("sesion-vigia", "sesion-aviso", "sesion-cuenta", "sesion-aviso-tope", "sesion-seguir"):
        assert f'"{i}"' in js
    for a in ("data-quedan", "data-aviso", "data-tope", "data-csrf", "data-estado", "data-seguir", "data-desbloquear"):
        assert f'"{a}"' in js


# ── El navegador (node, con un DOM de mentira) ───────────────────────────────
NODE = shutil.which("node")
ARNES = r"""
const fs = require("fs");
let t = 0; const timers = []; const oyentes = {}; const docOyentes = {};
function evento(lista, n, ev) { (lista[n] || []).forEach(f => f(ev || {preventDefault(){}})); }
const peticiones = []; let respuesta = {desbloqueada: true, quedan: 900, tope: false};
const el = (id, attrs) => ({id, hidden: false, textContent: "", attrs: attrs || {}, oy: {},
  getAttribute(a) { return this.attrs[a]; }, addEventListener(n, f) { this.oy[n] = f; }});
const vigia = el("sesion-vigia", {"data-quedan": "900", "data-aviso": "120", "data-tope": "0", "data-csrf": "tok",
  "data-estado": "/sesion/estado", "data-seguir": "/sesion/seguir", "data-desbloquear": "/desbloquear"});
const dlg = el("sesion-aviso"); dlg.open = false;
dlg.showModal = () => { dlg.open = true; }; dlg.close = () => { dlg.open = false; };
const els = {"sesion-vigia": vigia, "sesion-aviso": dlg, "sesion-cuenta": el("sesion-cuenta"),
  "sesion-aviso-tope": el("sesion-aviso-tope"), "sesion-seguir": el("sesion-seguir")};
global.document = {hidden: false, getElementById: id => els[id] || null,
  addEventListener(n, f) { (docOyentes[n] = docOyentes[n] || []).push(f); }};
global.location = {pathname: "/secretos/x", href: ""};
global.Date = {now: () => t};
global.FormData = class { constructor() { this.d = {}; } append(k, v) { this.d[k] = v; } };
global.window = {fetch: true, addEventListener(n, f) { (oyentes[n] = oyentes[n] || []).push(f); }};
global.fetch = (url, op) => { peticiones.push([op.method, url, op.body ? op.body.d : null]);
  const r = respuesta; return Promise.resolve({ok: r !== null, json: () => Promise.resolve(r)}); };
global.setInterval = (f, ms) => timers.push(f);
eval(fs.readFileSync(process.argv[2], "utf8"));
const tic = async (s) => { for (let i = 0; i < s; i++) { t += 1000; timers.forEach(f => f()); await new Promise(r => setImmediate(r)); } };
const salida = [];
const foto = (q) => salida.push({q, abierto: dlg.open, cuenta: els["sesion-cuenta"].textContent, href: location.href,
  peticiones: peticiones.splice(0), boton: els["sesion-seguir"].textContent, tope: els["sesion-aviso-tope"].hidden});
(async () => {
  for (const paso of JSON.parse(process.argv[3])) {
    if (paso[0] === "tic") await tic(paso[1]);
    else if (paso[0] === "uso") { evento(oyentes, paso[1]); await tic(0); }
    else if (paso[0] === "resp") respuesta = paso[1];
    else if (paso[0] === "clic") { els["sesion-seguir"].oy.click(); await tic(0); }
    else if (paso[0] === "escape") { dlg.oy.cancel({preventDefault(){}}); await tic(0); }
    else if (paso[0] === "foto") foto(paso[1]);
  }
  console.log(JSON.stringify(salida));
})();
"""


def _correr(tmp_path, pasos):
    if not NODE:
        pytest.skip("sin node")
    arnes = tmp_path / "arnes.js"
    arnes.write_text(ARNES)
    r = subprocess.run([NODE, str(arnes), str(STATIC / "sesion.js"), json.dumps(pasos)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return {f["q"]: f for f in json.loads(r.stdout)}


def test_js_avisa_dos_minutos_antes_y_cuenta_atras(tmp_path):
    f = _correr(tmp_path, [["resp", {"desbloqueada": True, "quedan": 120, "tope": False}],
                           ["tic", 779], ["foto", "antes"], ["tic", 1], ["foto", "aviso"], ["tic", 30],
                           ["foto", "cuenta"]])
    assert not f["antes"]["abierto"] and f["antes"]["peticiones"] == []
    assert f["aviso"]["abierto"] and f["aviso"]["peticiones"] == [["GET", "/sesion/estado", None]]
    assert f["aviso"]["boton"] == "Seguir trabajando" and f["aviso"]["tope"] is True
    assert f["cuenta"]["cuenta"] == "1:30" and f["cuenta"]["peticiones"] == []


def test_js_otra_pestana_la_alargo_y_no_avisa(tmp_path):
    f = _correr(tmp_path, [["resp", {"desbloqueada": True, "quedan": 800, "tope": False}],
                           ["tic", 781], ["foto", "x"], ["tic", 200], ["foto", "y"]])
    assert not f["x"]["abierto"] and f["x"]["peticiones"] == [["GET", "/sesion/estado", None]]
    assert not f["y"]["abierto"]


def test_js_seguir_trabajando_cierra_y_alarga(tmp_path):
    f = _correr(tmp_path, [["resp", {"desbloqueada": True, "quedan": 120, "tope": False}], ["tic", 790],
                           ["foto", "a"], ["resp", {"desbloqueada": True, "quedan": 900, "tope": False}],
                           ["clic"], ["foto", "b"], ["tic", 700], ["foto", "c"]])
    assert f["a"]["abierto"]
    assert not f["b"]["abierto"] and f["b"]["peticiones"] == [["POST", "/sesion/seguir", {"_csrf": "tok"}]]
    assert not f["c"]["abierto"] and f["c"]["href"] == ""


def test_js_escape_es_seguir(tmp_path):
    f = _correr(tmp_path, [["resp", {"desbloqueada": True, "quedan": 120, "tope": False}], ["tic", 790],
                           ["resp", {"desbloqueada": True, "quedan": 900, "tope": False}], ["escape"], ["foto", "b"]])
    assert not f["b"]["abierto"] and ["POST", "/sesion/seguir", {"_csrf": "tok"}] in f["b"]["peticiones"]


def test_js_sin_respuesta_manda_a_desbloquear(tmp_path):
    f = _correr(tmp_path, [["resp", {"desbloqueada": True, "quedan": 120, "tope": False}], ["tic", 790],
                           ["resp", {"desbloqueada": False, "quedan": 0, "tope": False}], ["tic", 111],
                           ["foto", "fin"]])
    assert f["fin"]["href"] == "/desbloquear?siguiente=%2Fsecretos%2Fx"


def test_js_el_uso_avisa_al_servidor_como_mucho_cada_minuto(tmp_path):
    f = _correr(tmp_path, [["uso", "keydown"], ["foto", "nada"], ["tic", 60], ["uso", "keydown"],
                           ["uso", "pointerdown"], ["uso", "wheel"], ["foto", "uno"], ["tic", 30],
                           ["uso", "input"], ["foto", "otra_nada"]])
    assert f["nada"]["peticiones"] == []
    assert f["uno"]["peticiones"] == [["POST", "/sesion/seguir", {"_csrf": "tok"}]]
    assert f["otra_nada"]["peticiones"] == []


def test_js_con_el_aviso_abierto_mover_el_raton_no_cuenta(tmp_path):
    f = _correr(tmp_path, [["resp", {"desbloqueada": True, "quedan": 120, "tope": False}], ["tic", 790],
                           ["foto", "a"], ["tic", 61], ["uso", "pointerdown"], ["uso", "keydown"], ["foto", "b"]])
    assert f["a"]["abierto"] and f["b"]["abierto"] and f["b"]["peticiones"] == []


def test_js_en_el_tope_no_ofrece_seguir(tmp_path):
    f = _correr(tmp_path, [["resp", {"desbloqueada": True, "quedan": 120, "tope": True}], ["tic", 790],
                           ["foto", "a"], ["clic"], ["foto", "b"], ["tic", 50], ["foto", "c"]])
    assert f["a"]["abierto"] and f["a"]["boton"] == "Entendido" and f["a"]["tope"] is False
    assert not f["b"]["abierto"] and f["b"]["peticiones"] == []          # «Entendido» no pide alargar
    assert not f["c"]["abierto"]                                         # y no vuelve a salir


def test_js_si_el_servidor_no_contesta_al_llegar_a_cero_manda_a_desbloquear(tmp_path):
    # p. ej. la web se reinició o la entrada caducó y /sesion/estado ya no da JSON
    f = _correr(tmp_path, [["resp", {"desbloqueada": True, "quedan": 120, "tope": False}], ["tic", 790],
                           ["resp", None], ["tic", 109], ["foto", "casi"], ["tic", 2], ["foto", "fin"]])
    assert f["casi"]["href"] == "" and f["casi"]["abierto"]
    assert f["fin"]["href"] == "/desbloquear?siguiente=%2Fsecretos%2Fx"
