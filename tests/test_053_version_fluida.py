"""0.5.3: usar la bóveda sin pasos de más. La versión elegida en «Versiones» queda aceptada sin la frase otra vez; lo que
hay que revisar (una versión instalada desde la consola, la configuración de los datos cambiada fuera de la web) se
enseña al desbloquear y se acepta con la misma frase; un aviso dice si hay una versión nueva; el bloque del nodo sale
del código instalado, no de un clon de la consola."""
import pathlib

import pytest

from boveda import nodos_conexion as NC
from boveda import versiones_web as VW
from boveda.motor.paquete import MARCA_VERSION_ELEGIDA, MotorPaquete
from conftest import FRASE
from test_driver import _config, datos, instalado  # noqa: F401  (fixtures del motor instalado)

OTRO = "1" * 40
ETIQUETA = "motor-v0.2.0-rc1"          # la de VERIFICADO en el motor falso de test_driver


def _ancla(i) -> dict:
    return dict(l.split("=", 1) for l in (i["estado"] / "motor-anclado").read_text().splitlines())


# ── aceptar la versión elegida en «Versiones» ────────────────────────────────
def test_la_version_elegida_queda_aceptada_sin_frase(instalado):
    datos_antes = _ancla(instalado)["datos"]
    (instalado["estado"] / "motor-anclado").write_text(f"motor={OTRO}\ndatos={datos_antes}\n")   # venía de otra
    assert not MotorPaquete(_config(instalado)).estado_motor().anclado
    marca = instalado["estado"] / MARCA_VERSION_ELEGIDA
    marca.write_text(f"commit={instalado['commit']}\netiqueta={ETIQUETA}\n")
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert e.anclado and e.ancla == instalado["commit"]
    assert _ancla(instalado) == {"motor": instalado["commit"], "datos": datos_antes}       # los datos, intactos
    assert not marca.exists()


def test_una_marca_de_otro_commit_no_acepta_nada(instalado):
    datos_antes = _ancla(instalado)["datos"]
    (instalado["estado"] / "motor-anclado").write_text(f"motor={OTRO}\ndatos={datos_antes}\n")
    marca = instalado["estado"] / MARCA_VERSION_ELEGIDA
    marca.write_text(f"commit={'2' * 40}\netiqueta={ETIQUETA}\n")                    # misma etiqueta, otro commit
    assert not MotorPaquete(_config(instalado)).estado_motor().anclado
    assert _ancla(instalado)["motor"] == OTRO and marca.exists()          # sigue esperando a esa versión


def test_la_marca_de_otra_etiqueta_o_vieja_no_acepta(instalado):
    """Revisión de seguridad 0.5.3 (LOW-1): la marca se ata a la etiqueta instalada y caduca."""
    import os
    datos_antes = _ancla(instalado)["datos"]
    marca = instalado["estado"] / MARCA_VERSION_ELEGIDA
    for texto, edad in [(f"commit={instalado['commit']}\netiqueta=v9.9.9\n", 0),
                        (f"commit={instalado['commit']}\n", 0),
                        (f"commit={instalado['commit']}\netiqueta={ETIQUETA}\n", 2 * 24 * 3600)]:
        (instalado["estado"] / "motor-anclado").write_text(f"motor={OTRO}\ndatos={datos_antes}\n")
        marca.write_text(texto)
        if edad:
            os.utime(marca, (marca.stat().st_atime - edad, marca.stat().st_mtime - edad))
        assert not MotorPaquete(_config(instalado)).estado_motor().anclado, texto
        assert _ancla(instalado)["motor"] == OTRO


@pytest.mark.parametrize("texto", ["commit=no-es-un-sha\n", "", "etiqueta=v1.0.0\n"])
def test_una_marca_rara_no_acepta_nada(instalado, texto):
    datos_antes = _ancla(instalado)["datos"]
    (instalado["estado"] / "motor-anclado").write_text(f"motor={OTRO}\ndatos={datos_antes}\n")
    (instalado["estado"] / MARCA_VERSION_ELEGIDA).write_text(texto)
    assert not MotorPaquete(_config(instalado)).estado_motor().anclado


def test_sin_ancla_previa_la_marca_no_basta(instalado):
    """La primera aceptación (instalación nueva) no se salta: solo una actualización."""
    (instalado["estado"] / "motor-anclado").unlink()
    (instalado["estado"] / MARCA_VERSION_ELEGIDA).write_text(f"commit={instalado['commit']}\netiqueta={ETIQUETA}\n")
    assert not MotorPaquete(_config(instalado)).estado_motor().anclado
    assert not (instalado["estado"] / "motor-anclado").exists()                 # nada se ancla por la marca


def test_aceptar_la_version_no_acepta_los_datos(instalado):
    """La marca solo vale para la versión: unos datos pendientes de revisar siguen pendientes."""
    pendiente = "3" * 40
    (instalado["estado"] / "motor-anclado").write_text(f"motor={OTRO}\ndatos={pendiente}\n")
    (instalado["estado"] / MARCA_VERSION_ELEGIDA).write_text(f"commit={instalado['commit']}\netiqueta={ETIQUETA}\n")
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert e.ancla == instalado["commit"] and not e.anclado
    assert _ancla(instalado) == {"motor": instalado["commit"], "datos": pendiente}


# ── desbloquear: revisar y aceptar con la misma frase ────────────────────────
def test_el_desbloqueo_ensena_lo_que_hay_que_revisar(nav, doble):
    doble.anclado = False
    html = nav.get("/desbloquear").get_data(as_text=True)
    assert "Antes de trabajar, revisa esto" in html and "La versión instalada cambió" in html
    assert "ops/rotar.py" in html and 'name="aceptar" value="1"' in html
    seccion = html.split('<section class="revision"', 1)[1].split("</section>", 1)[0]
    import re
    assert "motor" not in re.sub(r"<[^>]+>", "", seccion).lower()                   # el texto visible, sin jerga


def test_desbloquear_sin_la_casilla_no_acepta(nav, doble):
    doble.anclado = False
    assert nav.desbloquear().status_code == 302
    assert not doble.anclado and ("aceptar_motor",) not in doble.llamadas


def test_desbloquear_con_la_casilla_acepta_con_una_sola_frase(nav, doble):
    doble.anclado = False
    head = doble.estado_motor().head
    r = nav.post("/desbloquear", {"frase": FRASE, "aceptar": "1", "head": head, "datos": "c" * 40})
    assert r.status_code == 302 and doble.anclado


def test_la_casilla_con_otra_version_no_acepta_pero_desbloquea(nav, doble):
    doble.anclado = False
    r = nav.post("/desbloquear", {"frase": FRASE, "aceptar": "1", "head": "9" * 40, "datos": "c" * 40})
    assert r.status_code == 302 and r.headers["Location"].endswith("/aceptar") and not doble.anclado


def test_con_la_frase_mala_no_se_acepta_nada(nav, doble):
    doble.anclado = False
    r = nav.post("/desbloquear", {"frase": "mala", "aceptar": "1", "head": doble.estado_motor().head})
    assert r.status_code == 403 and not doble.anclado


def test_todo_aceptado_no_ensena_revision(nav, doble):
    assert "Antes de trabajar" not in nav.get("/desbloquear").get_data(as_text=True)


# ── aviso de versión nueva ───────────────────────────────────────────────────
def test_aviso_de_version_nueva_al_desbloquear(nav, monkeypatch):
    monkeypatch.setattr(VW, "version_nueva", lambda: {"nueva": "v0.5.3", "actual": "v0.5.2"})
    html = nav.get("/desbloquear").get_data(as_text=True)
    assert "Hay una versión nueva, <strong>v0.5.3</strong> (tienes v0.5.2)" in html


def test_sin_instalacion_no_hay_aviso(app):
    with app.test_request_context():
        assert VW.version_nueva() is None


# ── el bloque del nodo, del código instalado ─────────────────────────────────
def test_el_bloque_del_nodo_sale_del_codigo_instalado():
    bloque = NC.orden_para_el_nodo("140", pathlib.Path(__file__).resolve().parent.parent / "empaquetado/allowed_signers")
    fuente = pathlib.Path(NC.__file__).read_text()
    assert "-C /opt/boveda/actual/fuente bundle create" in fuente and "git -C /root/boveda" not in fuente
    guia = (pathlib.Path(NC.__file__).parents[1] / "docs/instalar/proxmox.md").read_text()
    assert "-C /opt/boveda/actual/fuente bundle create" in guia and "git -C /root/boveda bundle" not in guia
    assert "-C /opt/boveda/actual/fuente bundle create" in bloque


def test_con_datos_cambiados_el_desbloqueo_ensena_el_parche_entero(nav, doble, monkeypatch):
    """Revisión de seguridad 0.5.3 (MEDIUM-1): un hook no se acepta sin poder leerlo."""
    from boveda.motor.contrato import EstadoMotor
    doble.anclado = False                                                     # el doble da su parche
    monkeypatch.setattr(doble, "estado_motor", lambda: EstadoMotor(
        False, "a" * 40, "a" * 40, [], " .githooks/pre-commit | 2 ++", "datos cambiados",
        datos_head="d" * 40, datos_ancla="c" * 40))
    html = nav.get("/desbloquear").get_data(as_text=True)
    assert "La configuración del repo de datos cambió fuera de la web" in html
    assert "El parche entero" in html and "diff --git" in html


def test_el_bloque_del_nodo_empaqueta_sin_hooks():
    assert "-c core.fsmonitor=false -c core.hooksPath=/dev/null -C /opt/boveda/actual/fuente" in NC.orden_para_el_nodo("140", pathlib.Path(__file__).resolve().parent.parent / "empaquetado/allowed_signers")
