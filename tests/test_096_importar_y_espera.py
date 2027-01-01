"""0.9.6: lo visto al importar en el CT 917 de verdad.

- «Importar los marcados» sin marcar nada decía «Hecho. No se marcó ninguna variable.» y «Volver» llevaba otra vez
  al formulario: parecía que había importado. Ahora vuelve al formulario con un error.
- Las que por su nombre parecen secretos vienen marcadas «secreto».
- Tras importar se vuelve a simular la máquina y se va a su ficha, que dice qué se hizo (una vez).
- Mientras la bóveda trabaja se ve: el botón pulsado no se puede volver a pulsar y sale una barra (static/ocupado.js).
"""
import pathlib
import re

RAIZ = pathlib.Path(__file__).resolve().parent.parent
OCUPADO = (RAIZ / "boveda/static/ocupado.js").read_text()


def _ensayo(abierto):
    abierto.post("/entregar/ensayo", {"ct": "201"})


def test_sin_marcar_nada_vuelve_al_formulario_con_un_error(abierto, doble):
    _ensayo(abierto)
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "ignorar"})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "Hecho" not in html
    assert 'id="adoptar-error"' in html and 'name="accion_VIEJA_SOLO_CT"' in html


def test_lo_que_parece_secreto_viene_marcado(abierto, doble, app):
    _ensayo(abierto)
    app.extensions["boveda"]["ensayos"].guardar(201, [{
        "ct": 201, "servicio": "tienda", "ruta": "/opt/tienda/.env", "veredicto": "PARCIAL", "diff": [],
        "solo_ct": ["SNAPSHOT_SIGNING_KEY", "TELEGRAM_SESSION_STRING", "TELEGRAM_API_HASH", "MODO_RAPIDO_ENABLED"], "solo_tpl": [],
        "error": ""}])
    html = abierto.get("/adoptar/201").get_data(as_text=True)

    def elegido(var):
        sel = re.search(rf'<select name="accion_{var}">(.*?)</select>', html, re.S).group(1)
        return re.search(r'<option value="(\w+)" selected', sel)

    assert elegido("SNAPSHOT_SIGNING_KEY").group(1) == "secreto"
    assert elegido("TELEGRAM_SESSION_STRING").group(1) == "secreto"
    assert elegido("TELEGRAM_API_HASH").group(1) == "secreto"
    assert elegido("MODO_RAPIDO_ENABLED") is None, "lo que no suena a secreto se queda en «dejar»"


def test_tras_importar_simula_y_va_a_la_ficha(abierto, doble):
    _ensayo(abierto)
    doble.llamadas.clear()
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "modo_VIEJA_SOLO_CT": "externa"})
    assert r.status_code == 303 and r.headers["Location"].endswith("/maquinas/201")
    assert ("capturar", 201, "vieja") in doble.llamadas
    assert doble.llamadas.index(("ensayo", 201)) > doble.llamadas.index(("capturar", 201, "vieja")), doble.llamadas
    html = abierto.get("/maquinas/201").get_data(as_text=True)
    assert 'id="hecho"' in html and "Importados 1 secreto(s)" in html
    assert 'id="hecho"' not in abierto.get("/maquinas/201").get_data(as_text=True), "se enseña una vez"


def test_si_la_simulacion_falla_lo_importado_se_queda(abierto, doble, monkeypatch):
    from boveda import app as A
    _ensayo(abierto)

    def roto(ct):
        raise RuntimeError("sin red")

    monkeypatch.setattr(A, "ensayar", roto)
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "modo_VIEJA_SOLO_CT": "externa"})
    assert r.status_code == 303 and "VIEJA" in doble.vault["services"]
    html = abierto.get("/maquinas/201").get_data(as_text=True)
    assert "No se pudo volver a comparar la máquina" in html


def test_la_configuracion_sola_tambien_va_a_la_ficha(abierto, doble):
    _ensayo(abierto)
    doble.env_guest = {"/opt/tienda/.env": "API_TOKEN=tok-del-ct\nVIEJA_SOLO_CT=\"modo rapido\"\n"}
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "configuracion"})
    assert r.status_code == 303
    assert "Importadas 1 variable(s) de configuración" in abierto.get("/maquinas/201").get_data(as_text=True)


def test_la_espera_se_ve_en_todas_las_paginas(abierto):
    html = abierto.get("/").get_data(as_text=True)
    hoja, ocupado = html.find("hoja.js"), html.find("ocupado.js")
    assert 0 < hoja < ocupado, "ocupado.js va después de hoja.js: lo que envía la hoja no se marca dos veces"


def test_ocupado_bloquea_el_segundo_envio_y_respeta_las_descargas():
    assert 'f.hasAttribute("data-enviando")' in OCUPADO and "ev.preventDefault(); ev.stopImmediatePropagation();" in OCUPADO
    assert 'f.hasAttribute("data-sin-espera")' in OCUPADO and "ev.defaultPrevented" in OCUPADO
    assert "setTimeout(function () { boton.disabled = true; }, 0);" in OCUPADO
    assert "ev.persisted" in OCUPADO
    for plantilla in ("destino_alta.html", "instalar/etapa_kit.html", "instalar/paso_kit.html"):
        assert "data-sin-espera" in (RAIZ / "boveda/templates" / plantilla).read_text(), plantilla
