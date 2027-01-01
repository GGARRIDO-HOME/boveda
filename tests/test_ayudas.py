"""0.4.14: las ayudas «ⓘ» (boveda/ayudas.py, boveda/ayudas.yaml)."""
import pathlib
import re

import yaml

from boveda import ayudas as AY

PLANTILLAS = pathlib.Path(AY.__file__).with_name("templates")
USO = re.compile(r"""ayuda\(\s*["']([a-z0-9_.]+)["']""")


def _claves_usadas() -> dict:
    usadas = {}
    for f in PLANTILLAS.rglob("*.html"):
        for clave in USO.findall(f.read_text(encoding="utf-8")):
            usadas.setdefault(clave, []).append(f.name)
    return usadas


def test_cada_ayuda_de_las_plantillas_tiene_texto():
    faltan = {c: fs for c, fs in _claves_usadas().items() if c not in AY.todas()}
    assert not faltan, f"claves sin texto en ayudas.yaml: {faltan}"


def test_cada_entrada_tiene_titulo_y_que_y_no_es_larga():
    crudo = yaml.safe_load(AY.FICHERO.read_text(encoding="utf-8"))
    for clave, a in crudo.items():
        assert re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", clave), clave
        assert set(a) <= set(AY.CAMPOS), (clave, set(a) - set(AY.CAMPOS))
        assert a.get("titulo") and a.get("que"), clave
        palabras = sum(len(str(a.get(c, "")).split()) for c in ("que", "dudas", "cuidado"))
        assert palabras <= 80, (clave, palabras)
        assert "<" not in "".join(str(v) for v in a.values()), f"{clave}: sin HTML (se escapa igualmente)"


def test_las_anclas_no_se_repiten():
    anclas = [AY.ancla(c) for c in AY.todas()]
    assert len(anclas) == len(set(anclas))


def test_la_pagina_de_ayuda_las_tiene_todas(nav):
    html = nav.get("/ayuda").get_data(as_text=True)
    for clave, a in AY.todas().items():
        assert f'id="{AY.ancla(clave)}"' in html, clave


def test_un_boton_y_un_dialogo_por_clave_aunque_se_repita(abierto):
    html = abierto.get("/programas/tienda/variables").get_data(as_text=True)
    anc = AY.ancla("programa.nueva_variable")
    assert html.count(f'data-ayuda="{anc}"') >= 2                # en cada forma de rellenarla
    assert html.count(f'<dialog class="ayuda" id="{anc}"') == 1
    assert f'href="/ayuda#{anc}"' in html                          # sin JS lleva a la página de ayuda
    assert 'id="confirmar-global"' in html


def test_una_clave_que_no_existe_no_rompe_la_pagina(app):
    with app.test_request_context("/"):
        assert str(AY.boton("no.existe")) == ""


def test_los_textos_se_escapan(app, monkeypatch):
    monkeypatch.setattr(AY, "todas", lambda: {"x.y": {"titulo": "<b>t</b>", "que": "q", "dudas": "", "cuidado": ""}})
    with app.test_request_context("/"):
        assert "<b>" not in str(AY.boton("x.y"))


def test_reinicio_obligatorio_en_nuevo_programa(abierto, doble):
    html = abierto.get("/programas/nuevo?modo=mano").get_data(as_text=True)
    assert '<select id="reinicio" name="reinicio" required>' in html
    assert '<option value="" selected disabled>' in html
    r = abierto.post("/programas/nuevo", {"servicio": "otra", "ct": "230", "reinicio": "", "v0_var": "TOK"})
    assert r.status_code == 400 and "Elige qué reiniciar" in r.get_data(as_text=True)


def test_asignar_no_trae_un_secreto_elegido_en_una_variable_de_configuracion(abierto):
    """Visto en la revisión: LOG_LEVEL salía con el primer secreto elegido y un clic lo asignaba."""
    html = abierto.get("/programas/tienda/variables/LOG_LEVEL").get_data(as_text=True)
    fila = html.split('name="secreto" required>', 1)[1].split("</select>", 1)[0]
    assert '<option value="" disabled selected>' in fila and "selected" not in fila.replace('<option value="" disabled selected>', "")


def test_cambiar_valor_ofrece_lo_que_acepta_el_servidor(abierto):
    from boveda import seguridad as S
    html = abierto.get("/secretos/api_token/valor").get_data(as_text=True)
    assert f'max="{S.LONGITUD_MAX}"' in html and f'min="{S.LONGITUD_MIN}"' in html
    for a in S.ALFABETOS:
        assert f'<option value="{a}">' in html


def test_salud_resume_en_una_linea(abierto):
    # 0.8.8: los dos programas del doble no se han simulado nunca, y eso es algo que revisar.
    assert "2 servicio(s) sin comparar nunca" in abierto.get("/salud").get_data(as_text=True)
    abierto.post("/entregar/ensayo", {"ct": "201"})                  # el doble da PARCIAL en el 201
    html = abierto.get("/salud").get_data(as_text=True)
    assert "Todo en orden." not in html and "con cambios sin entregar" in html and "1 servicio(s) sin comparar" in html
    assert '<details class="avanzado" open>' in html
