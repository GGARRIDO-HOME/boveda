"""0.17.0: «Claves SSH» dice el nombre de cada clave y deja de aconsejar que se quite la que no reconoce.

La bóveda solo sabe de quién es una clave si ve su privada en una máquina que mira. De la del portátil y las de las máquinas en las
que no entra a propósito decía «no se sabe de quién es: si nadie la usa, quítala», con una huella de 50 letras y sin el nombre, que
sí tenía. Ahora sale el nombre, se puede decir «Es mía», y quitarla se explica con el aviso por delante."""
import json
import re

from boveda import claves_conocidas as CC
from boveda import quien_entra as QE

H = ["SHA256:" + c * 43 for c in "ABCDEF"]
CUANDO = "2027-01-01T10:00:00+00:00"


def _html(r):
    return r.get_data(as_text=True)


def _entra(huella, usuario="root", comentario="", **k):
    return {"usuario": usuario, "huella": huella, "comentario": comentario, **k}


def _visto(estado, **lugares):
    QE.guardar(estado, {k.lstrip("_"): {"ok": True, "privadas": v.get("privadas", []), "autorizadas": v.get("entra", [])}
                        for k, v in lugares.items()}, CUANDO)


def _fila(html, huella):
    return re.search(rf'<li data-huella="{re.escape(huella)}" data-est="(\w+)">(.*?)</details></li>', html, re.S).groups()


def _portatil(estado):
    _visto(estado, _201={"entra": [_entra(H[0], comentario="portatil-2026")]},
           _202={"entra": [_entra(H[0], comentario="portatil-2026")]}, _203={"entra": [_entra(H[0], "ana", "otro")]})


def test_sale_el_nombre_y_no_aconseja_quitarla(abierto, estado):
    _portatil(estado)
    html = _html(abierto.get("/claves-ssh"))
    est, fila = _fila(html, H[0])
    assert est == "leve" and "<strong>portatil-2026</strong>" in fila and "Entra en 3 sitios como ana, root" in fila
    assert "No sabemos de quién es: puede ser de un portátil" in fila and "Es mía</button>" in fila
    assert "si nadie la usa, quítala" not in html
    visible, detalle = fila.split("<details>")
    assert H[0] not in visible.split("<strong>")[1].split("</form>")[0].split('name="huella"')[0], "la huella, solo al abrirla"
    assert detalle.index("asegúrate de que nadie la usa") < detalle.index("authorized_keys")
    assert "1 por revisar" in html


def test_es_mia_y_ya_no(abierto, estado):
    _portatil(estado)
    r = abierto.post("/claves-ssh/conocida", {"huella": H[0], "es_mia": "1"})
    assert r.status_code == 302
    html = _html(abierto.get("/claves-ssh"))
    est, fila = _fila(html, H[0])
    assert est == "ok" and ">tuya</span>" in fila and "No sabemos" not in fila and "mejor una por uso" not in fila
    assert "Todas las claves que entran se reconocen" in html
    guardado = json.loads((estado / CC.FICHERO).read_text())["claves"]
    assert list(guardado) == [H[0]] and guardado[H[0]]["nombre"] == "portatil-2026"
    assert (estado / CC.FICHERO).stat().st_mode & 0o777 == 0o600
    assert abierto.post("/claves-ssh/conocida", {"huella": H[0], "es_mia": "0"}).status_code == 302
    assert _fila(_html(abierto.get("/claves-ssh")), H[0])[0] == "leve" and CC.cargar(estado) == {}


def test_otra_clave_con_el_mismo_nombre_no_pasa_por_tuya(abierto, estado):
    """El nombre lo escribe quien pone la clave: lo que se reconoce es la huella."""
    _visto(estado, _201={"entra": [_entra(H[0], comentario="portatil"), _entra(H[1], comentario="portatil")]})
    abierto.post("/claves-ssh/conocida", {"huella": H[0], "es_mia": "1"})
    html = _html(abierto.get("/claves-ssh"))
    assert _fila(html, H[0])[0] == "ok"
    est, fila = _fila(html, H[1])
    assert est == "leve" and ">tuya</span>" not in fila and "no demuestra de quién es" in fila


def test_una_sin_nombre_lo_pide(abierto, estado):
    _visto(estado, _201={"entra": [_entra(H[2])]})
    fila = _fila(_html(abierto.get("/claves-ssh")), H[2])[1]
    assert "Clave sin nombre" in fila and 'name="nombre"' in fila
    r = abierto.post("/claves-ssh/conocida", {"huella": H[2], "es_mia": "1"})
    assert r.status_code == 400 and CC.cargar(estado) == {}
    abierto.post("/claves-ssh/conocida", {"huella": H[2], "es_mia": "1", "nombre": "  Mi   móvil "})
    assert CC.cargar(estado)[H[2]]["nombre"] == "Mi móvil"
    assert "<strong>Mi móvil</strong>" in _fila(_html(abierto.get("/claves-ssh")), H[2])[1]


def test_solo_se_reconoce_una_que_se_ha_visto_entrar(abierto, estado):
    _visto(estado, _201={"entra": [_entra(H[0], comentario="a")], "privadas": [{"usuario": "root", "ruta": "/root/.ssh/k", "huella": H[3]}]})
    for h in (H[4], H[3], "", "SHA256:corta", "<b>"):
        assert abierto.post("/claves-ssh/conocida", {"huella": h, "es_mia": "1", "nombre": "x"}).status_code == 400, h
    assert CC.cargar(estado) == {}


def test_reconocer_pide_la_sesion_abierta(nav, estado):
    _portatil(estado)
    assert nav.post("/claves-ssh/conocida", {"huella": H[0], "es_mia": "1"}).status_code == 403
    assert "Es mía</button>" not in _html(nav.get("/claves-ssh")) and CC.cargar(estado) == {}


def test_el_nombre_sale_escapado_y_el_fichero_roto_no_calla_nada(abierto, estado):
    _portatil(estado)
    (estado / CC.FICHERO).write_text('{"version": 1, "claves": {"%s": {"nombre": "<script>"}, "mala": {}}}' % H[0])
    assert CC.cargar(estado) == {H[0]: {"nombre": "", "cuando": "", "por": ""}}
    assert "<script>" not in _fila(_html(abierto.get("/claves-ssh")), H[0])[1]
    (estado / CC.FICHERO).write_text("{")
    assert _fila(_html(abierto.get("/claves-ssh")), H[0])[0] == "leve"


def test_las_que_no_guarda_la_boveda_ofrecen_crear_otra_para_su_servicio(abierto, estado):
    _visto(estado, _201={"privadas": [{"usuario": "deploy", "ruta": "/home/deploy/.ssh/repo", "huella": H[5]}]})
    html = _html(abierto.get("/claves-ssh?ver=servicios"))
    trozo = html.split('id="sueltas"')[1].split("</section>")[0]
    assert "<strong>repo</strong>" in trozo and "/home/deploy/.ssh/repo" in trozo
    assert "/secretos/nuevo?tipo=ssh&amp;servicio=tienda" in trozo
    assert 'id="sueltas"' not in _html(abierto.get("/claves-ssh")), "es de otro apartado"


def test_los_enlaces_por_estado_llevan_a_las_guardadas(abierto):
    """El Resumen enlaza con `nivel`: filtra las que guarda la bóveda, no las que entran."""
    assert 'aria-current="page">De los servicios' in _html(abierto.get("/claves-ssh?nivel=leve"))
    assert 'aria-current="page">Quién entra' in _html(abierto.get("/claves-ssh?ver=otra"))
    assert "Ver y rotar" in _html(abierto.get("/claves-ssh?ver=boveda"))
