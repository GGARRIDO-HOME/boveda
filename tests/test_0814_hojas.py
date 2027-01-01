"""0.8.14 (I1 de docs/INTERFAZ-0.9.md): las hojas y el plan común.

El servidor no cambia por tener hojas: las mismas peticiones dan las mismas respuestas. Lo nuevo es que las páginas
que se pueden enseñar en una hoja lo dicen (`<main data-hoja>`), que los enlaces y formularios que las abren llevan
`data-hoja`, y que el «¿Seguro?» extra solo queda en lo irreversible. Lo del navegador (abrir, «atrás», vaciar al
cerrar) se prueba con Playwright; aquí, lo que el JS necesita encontrar.
"""
import pathlib
import re

from tests.conftest import FRASE, csrf_de

STATIC = pathlib.Path(__file__).resolve().parent.parent / "boveda" / "static"
PLANTILLAS = pathlib.Path(__file__).resolve().parent.parent / "boveda" / "templates"


def _main(html):
    return re.search(r"<main [^>]*>", html).group(0)


def test_la_base_carga_hoja_js_despues_de_confirmar_js(nav):
    html = nav.get("/").get_data(as_text=True)
    assert html.index("/static/confirmar.js") < html.index("/static/hoja.js")      # confirmar decide primero
    assert nav.get("/static/hoja.js").status_code == 200


def test_la_ficha_abre_sus_acciones_en_hoja(abierto):
    html = abierto.get("/secretos/api_token").get_data(as_text=True)
    for accion in ("rotar", "valor", "revelar"):
        assert re.search(rf'href="/secretos/api_token/{accion}"[^>]*data-hoja', html), accion
    assert re.search(r'href="/secretos/api_token/retirar"[^>]*data-hoja', abierto.get("/secretos/api_token?ver=datos").get_data(as_text=True))
    assert "data-hoja" not in _main(html)                                           # la ficha es un sitio: página


def test_las_paginas_de_una_decision_corta_se_dejan_poner_en_hoja(abierto):
    for ruta in ("/secretos/api_token/valor", "/secretos/api_token/revelar", "/secretos/api_token/rotar",
                 "/secretos/api_token/retirar"):
        assert "data-hoja" in _main(abierto.get(ruta).get_data(as_text=True)), ruta


def test_el_valor_revelado_va_en_hoja_y_sigue_sin_cache(abierto, doble):
    token = csrf_de(abierto, "/secretos/api_token/revelar")
    r = abierto.post("/secretos/api_token/revelar", {"frase": FRASE, "_csrf": token})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "data-hoja" in _main(html)
    assert "no-store" in r.headers.get("Cache-Control", "")
    assert html.count(doble.vault["services"]["API_TOKEN"]) == 1


def test_simular_un_valor_nuevo_no_pide_seguro_dos_veces(abierto):
    token = csrf_de(abierto, "/secretos/api_token/valor")
    html = abierto.post("/secretos/api_token/valor/ensayo",
                        {"_csrf": token, "seccion": "services", "origen": "generado", "longitud": "32",
                         "alfabeto": "alnum"}).get_data(as_text=True)
    assert "data-hoja" in _main(html) and 'action="/secretos/api_token/valor/aplicar"' in html
    form = html.split('action="/secretos/api_token/valor/aplicar"', 1)[1].split(">", 1)[0]
    assert "data-confirmar" not in form                                              # la simulación ya confirma


def test_lo_irreversible_conserva_la_confirmacion():
    rotar = (PLANTILLAS / "rotar_confirmar.html").read_text()
    assert 'data-confirmar="¿Rotar {{ s.nombre }}' in rotar
    assert "rotar_entregar" in rotar and "Todavía no cambia nada en el servidor." not in rotar   # generar no es irreversible
    assert 'data-confirmar="¿Retirar {{ s.nombre }}? Borrar no revoca."' in (PLANTILLAS / "retirar.html").read_text()
    prog = (PLANTILLAS / "programa_confirmar.html").read_text()
    assert '{% if peligro %} data-confirmar=' in prog
    assert "data-confirmar" not in (PLANTILLAS / "ensayo.html").read_text()


def test_las_altas_siguen_siendo_paginas():
    # Hay que pegar algo que imprime otra consola: en una hoja se perdería al recargar.
    for p in ("destino_confirmar.html", "nodos_confirmar.html", "destino_alta.html"):
        assert "set hoja = true" not in (PLANTILLAS / p).read_text(), p


def test_el_plan_comun_lo_usan_las_confirmaciones():
    for p in ("valor_confirmar.html", "rotar_confirmar.html"):
        assert '{% from "_plan.html" import' in (PLANTILLAS / p).read_text(), p


def test_hoja_js_sigue_las_reglas():
    js = (STATIC / "hoja.js").read_text()
    assert "cuerpo.replaceChildren();    // un valor revelado no se queda en el DOM" in js   # se borra, no se oculta
    assert 'history.pushState({ hoja: 1 }, "")' in js and 'addEventListener("popstate"' in js   # «atrás» la cierra
    assert 'main.hasAttribute("data-hoja")' in js                                    # solo lo que el servidor permite
    assert "ev.defaultPrevented" in js                                               # respeta la confirmación
    assert "boveda:hoja-cerrada" in js and "innerHTML" not in js                     # sin HTML en cadenas


def test_confirmar_js_no_abre_un_dialogo_encima_de_la_hoja():
    js = (STATIC / "confirmar.js").read_text()
    assert 'f.closest("dialog.hoja")' in js and "Pulsa otra vez para confirmar" in js
    assert 'addEventListener("boveda:hoja-cerrada"' in js                          # el valor se quita al cerrar
    assert "window.bovedaIniciar = function (raiz)" in js


def test_ninguna_pagina_lleva_guion_en_linea(abierto):
    for ruta in ("/secretos/api_token", "/secretos/api_token/valor", "/secretos/api_token/revelar"):
        html = abierto.get(ruta).get_data(as_text=True)
        assert not re.search(r"<script(?![^>]*src=\"/static/)", html), ruta
