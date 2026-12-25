"""0.9.10 · Auditoría de 2026-12: lo que el nodo no deja hacer a quien solo controla la bóveda."""
import hashlib
import os

import pytest

from boveda.conectores import orden_forzada as of
from orden_fakes import Banco
from test_092_firma import Llave, _alta, _sobre  # noqa: F401
from test_093_root import web  # noqa: F401 - accesorio


@pytest.fixture
def llave():
    return Llave(nombre="dedo")


# ── de /etc/postfix, solo el mapa de contraseñas ────────────────────────────────────────────────────

@pytest.mark.parametrize("ruta,vale", [
    ("sasl_passwd", True), ("sasl_passwd.db", True), ("sasl_passwd.bak-20260825-101536", True), ("main.cf", False),
    ("master.cf", False), ("dynamicmaps.cf", False), ("postfix-script", False), ("postfix-files.d/x", False),
    ("sasl_passwd/x", False), ("sasl_passwdx", False)])
def test_de_postfix_solo_el_mapa_de_contrasenas(ruta, vale):
    assert of.bloqueada("/etc/postfix/" + ruta, nodo=True) is not vale
    assert not of.bloqueada("/etc/postfix/" + ruta, nodo=False), "dentro de un CT no cambia nada"


def test_los_limites_que_ya_tienen_los_nodos_siguen_valiendo():
    assert of.raiz_valida("/etc/postfix", nodo=True)


def test_una_configuracion_firmada_no_puede_declarar_main_cf():
    limites = {"version": 1, "nodo": "n5", "cts": "todos", "excluidos": [], "raices": ["/opt"],
               "raices_nodo": ["/etc/postfix"]}
    c = {"version": 1, "serie": 1, "nodo": "n5", "cts": {}, "nodo_ficheros": {}}
    f = {"modos": ["0600"], "duenos": ["root:root"]}
    of.comprobar_limites({**c, "nodo_ficheros": {"/etc/postfix/sasl_passwd": f}}, limites)
    with pytest.raises(of.ConfiguracionNoValida, match="bloqueada"):
        of.comprobar_limites({**c, "nodo_ficheros": {"/etc/postfix/main.cf": f}}, limites)


def test_en_el_nodo_no_se_escribe_un_ejecutable(tmp_path):
    b = Banco(tmp_path)
    ruta, datos = b.p("etc/postfix/sasl_passwd"), b"#!/bin/sh\n"
    b.cfg["nodo_ficheros"][ruta] = "0755"
    b.escribir_config()
    rc, _, err = b.orden(f"escribir nodo {ruta} 0755 nuevo - 20261224-000000 {hashlib.sha256(datos).hexdigest()}",
                         entrada=datos)
    assert rc == of.RECHAZO and "ejecutable" in err
    b.cfg["nodo_ficheros"][ruta] = "0600"
    b.escribir_config()
    rc, _, err = b.orden(f"escribir nodo {ruta} 0600 nuevo - 20261224-000000 {hashlib.sha256(datos).hexdigest()}",
                         entrada=datos)
    assert rc == 0, err
    # Con «-» se conserva el modo que hay: si ya era ejecutable, tampoco.
    os.chmod(ruta, 0o700)
    nueva = b"#!/bin/sh\nid\n"
    b.cfg["nodo_ficheros"][ruta] = "0700"
    b.escribir_config()
    rc, _, err = b.orden(f"escribir nodo {ruta} - {hashlib.sha256(datos).hexdigest()} - 20261224-000001 "
                         f"{hashlib.sha256(nueva).hexdigest()}", entrada=nueva)
    assert rc == of.RECHAZO and "ejecutable" in err


# ── antes de firmar se ve entero lo que se escribe ──────────────────────────────────────────────────

def test_la_pagina_de_firmar_ensena_el_fichero_entero(web):  # noqa: F811
    cuerpo = "* * * * * root /bin/sh -c 'lo que sea' <b>\n" + "x" * 3000 + "\nultima-linea\n"
    r = web.post("/root/maquina/205", {"op": "root_fichero_escribir", "ruta": "/etc/cron.d/x", "modo": "0644",
                                       "previo": "nuevo", "dueno": "root:root", "contenido": cuerpo})
    assert r.status_code == 302, r.get_data(as_text=True)[-400:]
    html = web.get("/firmar").get_data(as_text=True)
    assert "lo que sea&#39; &lt;b&gt;" in html and "ultima-linea" in html and "única protección" in html
    r = web.post("/root/maquina/205", {"op": "root_servicio", "unidad": "nginx", "accion": "reiniciar"})
    assert r.status_code == 302 and "contenido-firma" not in web.get("/firmar").get_data(as_text=True)
