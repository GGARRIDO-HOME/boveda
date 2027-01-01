"""Piezas comunes de las pruebas.

Tres capas (encargo 8):
  1. La web con el DOBLE del motor (rápida). El desbloqueo se simula para no
     pagar 2 s de scrypt por prueba, pero sigue exigiendo la frase correcta.
  2. Desbloqueo REAL: identidad age con scrypt (pyrage) y `age -d` de verdad
     (tests/test_desbloqueo_real.py).
  3. Contrato: las herramientas reales de BOVEDA_MOTOR_REAL sobre el repo de
     juguete (tests/test_contrato.py, marca `contrato`).
"""
import os
import pathlib
import re
import sys

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from boveda import seguridad as S  # noqa: E402
from boveda.app import create_app  # noqa: E402
from boveda.config import Config  # noqa: E402
from boveda.motor.doble import MotorDoble  # noqa: E402

FRASE = "frase de juguete para las pruebas"
IDENTIDAD_FALSA = b"AGE-SECRET-KEY-1QQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQ\n"
# Un valor que se lleva por delante cualquier escapado ingenuo.
VALOR_RARO = 'v4l0r "con comillas" \'simples\' a=b $HOME y espacios `x`'


def pytest_configure(config):
    config.addinivalue_line("markers", "contrato: pruebas contra las herramientas reales del motor "
                                       "(necesitan BOVEDA_MOTOR_REAL)")
    config.addinivalue_line("markers", "lento: pruebas que tardan más de unos segundos")


def pytest_collection_modifyitems(config, items):
    if os.environ.get("BOVEDA_MOTOR_REAL"):
        return
    salto = pytest.mark.skip(reason="sin BOVEDA_MOTOR_REAL: las pruebas de contrato se saltan")
    for it in items:
        if "contrato" in it.keywords:
            it.add_marker(salto)


class Reloj:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def avanzar(self, s):
        self.t += s


@pytest.fixture
def reloj():
    return Reloj()


@pytest.fixture
def desbloqueo_simulado(monkeypatch):
    """Sustituye scrypt por una comprobación instantánea de la frase."""
    def abrir(cifrada, frase):
        if frase != FRASE:
            raise S.ContrasenaIncorrecta()
        return bytearray(IDENTIDAD_FALSA)
    monkeypatch.setattr(S, "abrir_identidad", abrir)


@pytest.fixture
def estado(tmp_path):
    d = tmp_path / "estado"
    d.mkdir()
    (d / "identidad.age").write_bytes(b"cifrada-de-mentira")
    return d


def hacer_config(estado, **kw):
    # Las pruebas de la API de agentes necesitan una lista fija; la prueba de «sin variable» la quita.
    # 0.8.14 (A3): las pruebas de antes miran lo que queda por publicar; las del guardado automático lo encienden.
    base = dict(estado=estado, identidad=estado / "identidad.age", cookie_segura=False,
                agentes_prohibidos=frozenset({"111", "141"}), publicar_solo=False, avisos_en_segundo_plano=False)
    base.update(kw)
    return Config(**base)


@pytest.fixture
def doble():
    return MotorDoble()


@pytest.fixture
def app(estado, doble, reloj, desbloqueo_simulado):
    return create_app(hacer_config(estado), motor=doble, reloj=reloj)


def csrf_de(cliente, ruta="/") -> str:
    html = cliente.get(ruta).get_data(as_text=True)
    m = re.search(r'name="_csrf" value="([^"]+)"', html)
    if not m and ruta == "/":                    # 0.17.0: sin máquinas y cerrada, el Resumen no tiene ningún formulario
        m = re.search(r'name="_csrf" value="([^"]+)"', cliente.get("/desbloquear").get_data(as_text=True))
    assert m, "la página no lleva token CSRF"
    return m.group(1)


class Navegador:
    """Cliente de pruebas que se comporta como un navegador: guarda la cookie y
    manda siempre el token CSRF vigente."""

    def __init__(self, app, **environ):
        self.c = app.test_client()
        self.environ = environ

    def get(self, ruta, **kw):
        return self.c.get(ruta, environ_base=self.environ, **kw)

    def token(self):
        return csrf_de(self.c, "/") if not self.environ else \
            re.search(r'name="_csrf" value="([^"]+)"',
                      self.get("/").get_data(as_text=True)).group(1)

    def post(self, ruta, datos=None, csrf=True, **kw):
        datos = dict(datos or {})
        if csrf:
            datos["_csrf"] = self.token()
        return self.c.post(ruta, data=datos, environ_base=self.environ, **kw)

    def desbloquear(self, frase=FRASE):
        return self.post("/desbloquear", {"frase": frase})


@pytest.fixture
def nav(app):
    n = Navegador(app)
    n.get("/")
    return n


@pytest.fixture
def abierto(nav):
    r = nav.desbloquear()
    assert r.status_code == 302, r.get_data(as_text=True)
    return nav


PIMIENTA_PRUEBAS = b"pimienta-de-juguete-para-las-pruebas"


@pytest.fixture
def app_pimienta(estado, doble, reloj, desbloqueo_simulado):
    """La web CON pimienta. Las huellas del doble salen de su vault, como las del driver
    (agujas por HMAC y la marca de la pimienta), así que la comprobación de valores es real."""
    ruta = estado / "pimienta"
    ruta.write_bytes(PIMIENTA_PRUEBAS)

    def huellas():
        agujas = {S.hp(v, PIMIENTA_PRUEBAS): k.lower()
                  for seccion in ("services", "infrastructure") for k, v in doble.vault[seccion].items()}
        return {"version": 1, "pimienta": S.hp("pimienta", PIMIENTA_PRUEBAS)[:8], "secretos": {}, "agujas": agujas}

    doble.huellas = huellas
    return create_app(hacer_config(estado, pimienta=ruta), motor=doble, reloj=reloj)


@pytest.fixture
def abierto_pim(app_pimienta):
    n = Navegador(app_pimienta)
    n.get("/")
    assert n.desbloquear().status_code == 302
    return n


@pytest.fixture(autouse=True)
def _tmp_borrable(request):
    """El instalador deja `versiones/<v>`, `fuente/` y `venv/` sin permiso de escritura, a propósito.
    Dentro de tmp_path eso impide que pytest borre sus temporales: se quedan como `garbage-*` en
    `pytest-of-<usuario>` y llenan el disco (2026-11-16: 561 directorios y varios GB). Al acabar cada
    prueba se devuelve el permiso de escritura al dueño, solo dentro de su tmp_path."""
    yield
    raiz = getattr(request.node, "funcargs", {}).get("tmp_path")
    if raiz is None:
        return
    for carpeta, dirs, _ in os.walk(raiz, followlinks=False):
        for d in dirs:
            p = os.path.join(carpeta, d)
            if not os.path.islink(p):
                try:
                    os.chmod(p, os.stat(p).st_mode | 0o700)
                except OSError:
                    pass
