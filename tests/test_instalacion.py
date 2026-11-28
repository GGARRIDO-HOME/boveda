"""El asistente de instalación (A2): modo, entrada con código, sesión atada al login, CSRF y no-ejecución del motor.

Todo con el ayudante FALSO (tests/ayudante_falso.py) en un socket temporal. Las pruebas de los pasos están en
tests/test_instalacion_pasos.py y las del cliente en tests/test_ayudante_cliente.py.
"""
import re

import pytest

from ayudante_falso import AyudanteFalso
from boveda import arranque as ARR
from boveda.app import create_app
from boveda.config import Config, ErrorConfig
from boveda.motor.doble import MotorDoble

LOGIN = "ana@github"
OTRO = "bea@github"
CODIGO = "ABCD-EFGH-JKLM-NP23"
HOST = "https://boveda.ts.net"
CSRF_RE = re.compile(r'name="_csrf" value="([^"]+)"')


class Reloj:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t

    def avanzar(self, s):
        self.t += s


@pytest.fixture
def base(tmp_path):
    b = tmp_path / "b"
    (b / "estado").mkdir(parents=True)
    return b


@pytest.fixture
def ayudante(base):
    with AyudanteFalso(base / "ayudante.sock", marca=base / "instalada") as fake:
        yield fake


def config_instalacion(base, fake, **kw):
    base_kw = dict(modo="produccion", motor=base / "motor", estado=base / "estado", identidad=base / "humano.age",
                   datos=base / "datos", marca=base / "instalada", ayudante_socket=fake.ruta, cookie_segura=True,
                   escucha="127.0.0.1")
    base_kw.update(kw)
    return Config(**base_kw)


@pytest.fixture
def app(base, ayudante):
    return create_app(config_instalacion(base, ayudante), reloj=Reloj())


def pedir(c, metodo, ruta, login=LOGIN, **kw):
    cab = {"Tailscale-User-Login": login} if login else {}
    return getattr(c, metodo)(ruta, headers=cab, base_url=HOST, **kw)


def csrf_de(html):
    m = CSRF_RE.search(html)
    assert m, "la página no lleva token CSRF"
    return m.group(1)


def entrar(app, ayudante, login=LOGIN):
    """Un cliente que ha metido el código bien: queda con la cookie de instalación y autorizado."""
    ayudante.emitir_codigo(CODIGO)
    c = app.test_client()
    csrf = csrf_de(pedir(c, "get", "/instalar/", login).get_data(as_text=True))
    r = pedir(c, "post", "/instalar/codigo", login, data={"_csrf": csrf, "codigo": CODIGO})
    assert r.status_code == 302, r.status_code
    return c


def csrf_autorizado(c, login=LOGIN):
    return csrf_de(pedir(c, "get", "/instalar/pasos", login).get_data(as_text=True))


# ── Modo ──────────────────────────────────────────────────────────────────────
def test_con_marca_no_hay_modo_instalacion(base, ayudante):
    marca = base / "instalada"
    marca.write_text("ok")
    cfg = config_instalacion(base, ayudante)
    assert not cfg.instalacion


def test_sin_marca_en_produccion_es_modo_instalacion(base, ayudante):
    cfg = config_instalacion(base, ayudante)
    assert cfg.instalacion


def test_el_taller_no_cambia(base, ayudante):
    cfg = config_instalacion(base, ayudante, modo="taller", motor=None, sin_tailscale=True)
    assert not cfg.instalacion
    cfg.comprobar_modo()


def test_instalacion_no_exige_logins(base, ayudante):
    cfg = config_instalacion(base, ayudante)
    cfg.comprobar_logins()                           # no levanta: es el modo que lo pone a mano


def test_con_la_marca_los_logins_siguen_obligatorios(base, ayudante):
    (base / "instalada").write_text("ok")
    cfg = config_instalacion(base, ayudante)
    with pytest.raises(ErrorConfig, match="BOVEDA_LOGINS"):
        cfg.comprobar_logins()


def test_escribir_la_marca_no_cambia_el_modo_de_un_proceso_vivo(base, ayudante):
    """Al marcar «instalada» (último paso) el proceso sigue en modo instalación hasta reiniciarse."""
    app = create_app(config_instalacion(base, ayudante), reloj=Reloj())
    (base / "instalada").write_text("ok")
    r = pedir(app.test_client(), "get", "/salud")
    assert r.status_code == 302 and r.headers["Location"].endswith("/instalar/")


def test_con_la_marca_no_existe_instalar(base, ayudante):
    (base / "instalada").write_text("ok")
    (base / "humano.age").write_bytes(b"cifrada-de-mentira")
    app = create_app(config_instalacion(base, ayudante, logins=(LOGIN,)), motor=MotorDoble(), reloj=Reloj())
    c = app.test_client()
    r = pedir(c, "get", "/instalar/")
    assert r.status_code == 404
    assert not any(v == "instalar.inicio" for v in app.view_functions)


def test_en_modo_instalacion_nada_del_motor_corre(base, ayudante):
    class Explosivo:
        contrato = None

        def __getattr__(self, nombre):
            raise AssertionError(f"el motor no debe correr: {nombre}")

    app = create_app(config_instalacion(base, ayudante), motor=Explosivo(), reloj=Reloj())
    assert type(app.extensions["boveda"]["motor"]).__name__ == "MotorVacio"
    c = app.test_client()
    assert pedir(c, "get", "/instalar/").status_code == 200
    r = pedir(c, "get", "/salud")
    assert r.status_code == 302


def test_en_modo_instalacion_solo_se_sirve_instalar_y_estaticos(app):
    c = app.test_client()
    for ruta in ("/salud", "/secretos", "/arranque", "/"):
        r = pedir(c, "get", ruta)
        assert r.status_code == 302 and r.headers["Location"].endswith("/instalar/"), ruta
    assert pedir(c, "get", "/static/estilo.css").status_code == 200


def test_el_canal_de_agentes_no_se_abre_en_instalacion(base, ayudante):
    cfg = config_instalacion(base, ayudante, agentes_nodos=("tag:agentes",), agentes_escucha="100.64.1.2:8472")
    with pytest.raises(ErrorConfig, match="instalada"):
        cfg.comprobar_agentes()


# ── Entrada ───────────────────────────────────────────────────────────────────
def test_sin_cabecera_de_tailscale_403(app):
    c = app.test_client()
    assert pedir(c, "get", "/instalar/", login=None).status_code == 403
    assert pedir(c, "post", "/instalar/codigo", login=None, data={"codigo": CODIGO}).status_code == 403


def test_login_fuera_de_la_lista_403(base, ayudante):
    app = create_app(config_instalacion(base, ayudante, logins=(OTRO,)), reloj=Reloj())
    assert pedir(app.test_client(), "get", "/instalar/", login=LOGIN).status_code == 403


def test_la_entrada_crea_la_cookie_con_sus_atributos(app, ayudante):
    r = pedir(app.test_client(), "get", "/instalar/")
    assert r.status_code == 200
    cookie = r.headers["Set-Cookie"]
    for marca in ("boveda_instalar=", "Secure", "HttpOnly", "SameSite=Strict", "Path=/instalar"):
        assert marca in cookie, marca


def test_sin_codigo_no_se_llega_a_ningun_paso(app, ayudante):
    c = app.test_client()
    assert pedir(c, "get", "/instalar/pasos").status_code == 302
    assert pedir(c, "get", "/instalar/pasos/identidad").status_code == 302
    csrf = csrf_de(pedir(c, "get", "/instalar/").get_data(as_text=True))   # con token, pero sin código
    r = pedir(c, "post", "/instalar/pasos/quien_entra", data={"_csrf": csrf, "logins": LOGIN})
    assert r.status_code == 403
    assert ayudante.env == {}
    assert ("escribir_env", ["BOVEDA_LOGINS"]) not in ayudante.llamadas


def test_codigo_malo_no_abre_sesion(app, ayudante):
    ayudante.emitir_codigo(CODIGO)
    c = app.test_client()
    csrf = csrf_de(pedir(c, "get", "/instalar/").get_data(as_text=True))
    r = pedir(c, "post", "/instalar/codigo", data={"_csrf": csrf, "codigo": "ZZZZ-ZZZZ-ZZZZ-ZZZZ"})
    assert r.status_code == 403
    assert pedir(c, "get", "/instalar/pasos").status_code == 302


def test_el_codigo_no_se_puede_reutilizar(base, app, ayudante):
    entrar(app, ayudante)                              # el primero lo quema el ayudante
    c2 = app.test_client()
    csrf = csrf_de(pedir(c2, "get", "/instalar/").get_data(as_text=True))
    r = pedir(c2, "post", "/instalar/codigo", data={"_csrf": csrf, "codigo": CODIGO})
    assert r.status_code == 403
    assert pedir(c2, "get", "/instalar/pasos").status_code == 302


def test_el_codigo_se_normaliza_con_espacios_y_minusculas(app, ayudante):
    ayudante.emitir_codigo(CODIGO)
    c = app.test_client()
    csrf = csrf_de(pedir(c, "get", "/instalar/").get_data(as_text=True))
    r = pedir(c, "post", "/instalar/codigo", data={"_csrf": csrf, "codigo": " abcd-efgh jklm-np23 "})
    assert r.status_code == 302


def test_limite_de_intentos_de_codigo(app, ayudante):
    ayudante.emitir_codigo(CODIGO)
    c = app.test_client()
    csrf = csrf_de(pedir(c, "get", "/instalar/").get_data(as_text=True))
    for _ in range(5):
        assert pedir(c, "post", "/instalar/codigo", data={"_csrf": csrf, "codigo": "ZZZZ-ZZZZ-ZZZZ-ZZZZ"}).status_code == 403
    assert pedir(c, "post", "/instalar/codigo", data={"_csrf": csrf, "codigo": CODIGO}).status_code == 429


def test_la_sesion_de_otro_login_da_403(app, ayudante):
    entrar(app, ayudante, LOGIN)
    sesion_de_ana = next(iter(app.extensions["boveda"]["instalacion"]._s.values()))
    c = app.test_client()                             # alguien con la cookie de ana y su propio login
    c.set_cookie("boveda_instalar", sesion_de_ana.sid, domain="boveda.ts.net", path="/instalar")
    assert pedir(c, "get", "/instalar/pasos", login=OTRO).status_code == 403
    assert pedir(c, "get", "/instalar/pasos", login=LOGIN).status_code == 200


def test_la_sesion_caduca_por_inactividad(base, ayudante):
    reloj = Reloj()
    app = create_app(config_instalacion(base, ayudante), reloj=reloj)
    c = entrar(app, ayudante)
    assert pedir(c, "get", "/instalar/pasos").status_code == 200
    reloj.avanzar(15 * 60 + 1)
    r = pedir(c, "get", "/instalar/pasos")
    assert r.status_code == 302
    assert pedir(c, "get", "/instalar/").status_code == 200   # vuelve a pedir código


# ── CSRF ──────────────────────────────────────────────────────────────────────
def test_csrf_en_el_codigo(app, ayudante):
    ayudante.emitir_codigo(CODIGO)
    c = app.test_client()
    csrf = csrf_de(pedir(c, "get", "/instalar/").get_data(as_text=True))
    assert pedir(c, "post", "/instalar/codigo", data={"codigo": CODIGO}).status_code == 403
    assert pedir(c, "post", "/instalar/codigo", data={"_csrf": "inventado", "codigo": CODIGO}).status_code == 403
    assert ayudante.codigo_vigente == CODIGO          # un POST sin CSRF no llega a gastar el código
    assert pedir(c, "post", "/instalar/codigo", data={"_csrf": csrf, "codigo": CODIGO}).status_code == 302


def test_csrf_en_cada_post_de_la_sesion(app, ayudante):
    c = entrar(app, ayudante)
    assert pedir(c, "post", "/instalar/pasos/quien_entra", data={"logins": LOGIN}).status_code == 403
    assert pedir(c, "post", "/instalar/pasos/quien_entra",
                 data={"_csrf": "inventado", "logins": LOGIN}).status_code == 403
    assert pedir(c, "post", "/instalar/salir", data={}).status_code == 403
    assert ayudante.env == {}


def test_salir_cierra_la_sesion(app, ayudante):
    c = entrar(app, ayudante)
    csrf = csrf_autorizado(c)
    assert pedir(c, "post", "/instalar/salir", data={"_csrf": csrf}).status_code == 302
    assert pedir(c, "get", "/instalar/pasos").status_code == 302
