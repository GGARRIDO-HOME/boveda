"""0.9.5: arreglos de interfaz vistos al probar la 0.9.4 en una instalación de verdad.

- En Avisos se elige el tipo de canal con un botón y solo sale su formulario.
- Los campos sin `type` (y los de correo) tienen el mismo estilo que el resto.
- Los formularios de las hojas (desbloquear) no se ponen en fila como los botones de un diálogo de confirmación.
- Tras dar de alta una passkey de firma se recarga la página, aunque la bóveda mande a la misma con otro ancla.
"""
import pathlib
import re

RAIZ = pathlib.Path(__file__).resolve().parent.parent
CSS = (RAIZ / "boveda/static/estilo.css").read_text()
FIRMA_JS = (RAIZ / "boveda/static/firma.js").read_text()


def _formularios(html):
    return re.findall(r'<form[^>]*id="alta-(\w+)"', html)


def test_sin_elegir_tipo_solo_salen_los_botones(abierto):
    html = abierto.get("/configuracion/avisos").get_data(as_text=True)
    assert 'id="tipos-canal"' in html and _formularios(html) == []
    for t in ("correo", "telegram", "webhook"):
        assert f'href="/configuracion/avisos?tipo={t}#alta-canal"' in html


def test_cada_boton_saca_solo_su_formulario(abierto):
    for t in ("correo", "telegram", "webhook"):
        html = abierto.get(f"/configuracion/avisos?tipo={t}").get_data(as_text=True)
        assert _formularios(html) == [t], t
        assert 'aria-current="true"' in html


def test_un_tipo_desconocido_no_saca_ninguno(abierto):
    html = abierto.get("/configuracion/avisos?tipo=sms").get_data(as_text=True)
    assert _formularios(html) == [] and 'aria-current="true"' not in html


def test_un_error_vuelve_con_su_formulario(abierto):
    r = abierto.post("/configuracion/avisos/alta", {"tipo": "correo", "nombre": "C", "servidor": "smtp x",
                                                    "puerto": "25", "remitente": "a@x.org", "destinatario": "b@x.org"})
    assert r.status_code == 400 and _formularios(r.get_data(as_text=True)) == ["correo"]


def test_los_campos_sin_tipo_tienen_estilo():
    reglas = [r for r in re.findall(r"([^{}]+)\{([^}]*)\}", CSS) if "input[type=text]" in r[0]]
    assert reglas and all("input:not([type])" in sel and "input[type=email]" in sel for sel, _ in reglas)
    assert any("font-weight: 400" in cuerpo for _, cuerpo in reglas)


def test_los_formularios_de_las_hojas_no_van_en_fila():
    assert re.search(r"(?m)^dialog:where\(:not\(\.hoja\)\) form \{[^}]*display: flex", CSS)
    assert not re.search(r"(?m)^dialog form \{", CSS)


def test_la_passkey_nueva_se_ve_sin_recargar_a_mano():
    assert "window.location.reload()" in FIRMA_JS
    assert FIRMA_JS.count("ir(d.ir)") == 2 and "window.location.assign(d.ir)" not in FIRMA_JS
