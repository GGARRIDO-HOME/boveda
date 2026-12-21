"""0.4.16: fase 3 de la interfaz. Fechas legibles (boveda/presentacion.py), Actividad como línea de tiempo con
filtros, tablas accesibles (scope, caption) que en el móvil se leen como tarjetas, avisos con papel de alerta y
textos sin jerga de git."""
import datetime
import pathlib
import re

import pytest

from boveda import presentacion as PRE

PLANTILLAS = pathlib.Path(PRE.__file__).with_name("templates")
UTC = datetime.timezone.utc


def test_fecha_iso_se_lee_y_lleva_la_original():
    html = str(PRE.fecha("2026-11-25T21:28:13+00:00"))
    assert html.startswith('<time datetime="') and 'data-local="fecha"' in html
    local = datetime.datetime(2026, 11, 25, 21, 28, 13, tzinfo=UTC).astimezone()
    assert f"{local.day} nov 2026, {local:%H:%M}" in html
    assert "T21:28" not in html.split(">", 1)[1]                   # el texto visible no es ISO


@pytest.mark.parametrize("valor", ["ayer", "", None, "<b>x</b>"])
def test_lo_que_no_es_fecha_sale_tal_cual_y_escapado(valor):
    html = str(PRE.fecha(valor))
    assert "<time" not in html and "<b>" not in html


def test_dias_hoy_ayer_y_fecha():
    hoy = datetime.datetime.now().astimezone()
    assert PRE.dia_texto(hoy.isoformat(), hoy.date()) == "Hoy"
    assert PRE.dia_texto((hoy - datetime.timedelta(days=1)).isoformat(), hoy.date()) == "Ayer"
    assert PRE.dia_texto("2020-03-04T12:00:00+00:00", hoy.date()).endswith("mar 2020")
    assert PRE.dia_texto("no", hoy.date()) == "Sin fecha"


def test_nombre_de_accion():
    assert PRE.nombre_accion("desbloqueo") == "Abrió la bóveda"
    assert PRE.nombre_accion("algo-nuevo") == "Algo nuevo"


def test_linea_de_tiempo_junta_ordena_filtra_y_agrupa():
    diario = [{"cuando": "2026-11-24T10:00:00+00:00", "op": "op1", "evento": "abrir", "tipo": "rotar",
               "secreto": "api_token"}]
    auditoria = [{"cuando": "2026-11-25T10:00:00+00:00", "quien": "ana", "accion": "alta", "secreto": "otro"},
                 {"cuando": "2026-11-24T09:00:00+00:00", "quien": "ana", "accion": "desbloqueo"}]
    dias = PRE.linea_de_tiempo(diario, auditoria, hoy=datetime.date(2030, 1, 1))
    assert [len(f) for _, f in dias] == [1, 2]
    primero = dias[0][1][0]
    assert primero["titulo"] == "Creó un secreto" and primero["origen"] == "web" and ("secreto", "otro") in primero["pares"]
    assert dias[1][1][0]["titulo"] == "Rotó un secreto (empieza)"   # 10:00 antes que 09:00
    assert [f["origen"] for _, fs in PRE.linea_de_tiempo(diario, auditoria, "operaciones") for f in fs] == ["operacion"]
    assert all(f["origen"] == "web" for _, fs in PRE.linea_de_tiempo(diario, auditoria, "web") for f in fs)
    solo = PRE.linea_de_tiempo(diario, auditoria, buscar="API_TOKEN")
    assert [f["codigo"] for _, fs in solo for f in fs] == ["op1"]


def test_la_pagina_de_actividad(abierto):
    abierto.post("/secretos/nuevo", {"nombre": "act", "valor": "x" * 20})
    html = abierto.get("/actividad").get_data(as_text=True)
    assert "Creó un secreto" in html and "Abrió la bóveda" in html and '<ol class="linea-tiempo">' in html
    assert re.search(r'<time datetime="[^"]+" data-local="hora">\d\d:\d\d</time>', html)
    assert "Hoy" in html
    web = abierto.get("/actividad?ver=web&q=act").get_data(as_text=True)
    assert "Creó un secreto" in web and "Abrió la bóveda" not in web and "Quitar filtros" in web
    assert abierto.get("/actividad?ver=raro&n=nada").status_code == 200
    assert "Nada con esos filtros." in abierto.get("/actividad?q=zzzz-no-existe").get_data(as_text=True)


def test_cada_tabla_tiene_titulo_y_cabeceras_con_ambito():
    for f in PLANTILLAS.glob("*.html"):
        s = f.read_text(encoding="utf-8")
        for t in re.findall(r"<table.*?</table>", s, flags=re.S):
            assert "<caption" in t, f.name
            assert "<th>" not in t and "<th></th>" not in t, f.name


def test_los_avisos_que_aparecen_tras_una_accion_se_anuncian():
    for f in PLANTILLAS.glob("*.html"):
        s = f.read_text(encoding="utf-8")
        for m in re.finditer(r'\{% if (?:aviso|fallo|error|mensaje) %\}<div class="aviso[^"]*"([^>]*)>', s):
            assert "role=" in m.group(1), f.name


def test_tarjetas_moviles_y_hora_local_en_el_js_y_el_css():
    static = PLANTILLAS.with_name("static")
    js = (static / "confirmar.js").read_text()
    assert 'classList.add("tarjetas")' in js and 'setAttribute("data-label"' in js and "time[data-local]" in js
    css = (static / "estilo.css").read_text()
    assert "table.tarjetas td::before { content: attr(data-label)" in css


def test_guardar_sin_jerga_de_git(abierto):
    html = abierto.get("/guardar").get_data(as_text=True)
    assert "commit" not in re.sub(r"<dialog.*?</dialog>|guardar_commit|/guardar/commit", "", html, flags=re.S).lower()
    assert "Nada se publica solo" in html                  # 0.8.5: Guardar y Subir son un solo paso, «Publicar»


def test_comprobar_los_destinos_con_boton_claro(abierto):
    """0.8.14: en el Resumen; el informe técnico (/salud) ya no tiene botones."""
    assert "Comprobar los destinos ahora</button>" in abierto.get("/").get_data(as_text=True)
    assert "</button>" not in abierto.get("/salud").get_data(as_text=True).split('<main', 1)[1].split("</main>", 1)[0]


def test_secretos_pliega_los_filtros_menos_buscar(abierto):
    html = abierto.get("/secretos").get_data(as_text=True)
    assert '<details class="mas-filtros"><summary>' in html
    assert '<details class="mas-filtros" open>' in abierto.get("/secretos?modo=externa").get_data(as_text=True)


def test_las_paginas_vistas_no_tapan_la_actividad():
    aud = [{"cuando": "2026-11-25T10:00:00+00:00", "quien": "ana", "accion": "acceso", "ruta": "/"},
           {"cuando": "2026-11-25T10:01:00+00:00", "quien": "ana", "accion": "desbloqueo"}]
    sin = [f["codigo"] for _, fs in PRE.linea_de_tiempo([], aud) for f in fs]
    con = [f["codigo"] for _, fs in PRE.linea_de_tiempo([], aud, visitas=True) for f in fs]
    assert sin == ["desbloqueo"] and con == ["desbloqueo", "acceso"]


def test_los_pasos_de_una_operacion_llevan_el_nombre_de_la_que_se_abrio():
    diario = [{"cuando": "2026-11-25T10:00:00+00:00", "op": "abc", "evento": "abrir", "tipo": "entregar",
               "secreto": "-"},
              {"cuando": "2026-11-25T10:01:00+00:00", "op": "abc", "evento": "cerrar", "resultado": "completada"}]
    titulos = [f["titulo"] for _, fs in PRE.linea_de_tiempo(diario, []) for f in fs]
    assert titulos == ["Entregó a una máquina (termina)", "Entregó a una máquina (empieza)"]
    assert all(("secreto", "-") not in f["pares"] for _, fs in PRE.linea_de_tiempo(diario, []) for f in fs)


def test_las_visitas_no_se_comen_la_ventana_de_actividad(abierto):
    abierto.post("/secretos/nuevo", {"nombre": "viejo", "valor": "x" * 20})
    for _ in range(30):
        abierto.get("/salud")                                       # 30 páginas vistas después del alta
    html = abierto.get("/actividad?n=1").get_data(as_text=True)
    assert "Ver más antiguas" in html
    assert "viejo" in abierto.get("/actividad?n=1&q=viejo").get_data(as_text=True)
    assert "Creó un secreto" in abierto.get("/actividad?n=20").get_data(as_text=True)


def test_lineas_raras_o_fechas_extremas_no_rompen_nada():
    assert PRE.linea_de_tiempo([[1], "x", None], ["x", {"accion": "alta", "cuando": "9999-12-31T23:59:59-05:00"}])
    assert "<time" not in str(PRE.fecha("9999-12-31T23:59:59-05:00"))
