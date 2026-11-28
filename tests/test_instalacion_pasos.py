"""Los pasos del asistente de instalación (A2): orden, identidad con rescate de un solo uso, datos (nueva y conectar),
terminar, y que el diario no lleva valores. Ayudante FALSO; sops y age son los de verdad."""
import os
import re
import stat

import pyrage
import pytest

from ayudante_falso import AyudanteFalso
from banco_repos import identidad_nueva
from boveda import arranque as ARR
from boveda import instalacion as INS
from boveda import nuevo as N
from boveda import seguridad as S
from boveda.app import create_app
from boveda.config import Config
from boveda.motor.doble import MotorDoble
from test_instalacion import CODIGO, HOST, LOGIN, OTRO, Reloj, csrf_de, entrar, pedir

FRASE = "frase de prueba de dieciseis o mas"
RESCATE_RE = re.compile(r"AGE-SECRET-KEY-[0-9A-Z]+")


@pytest.fixture
def base(tmp_path):
    b = tmp_path / "b"
    (b / "estado").mkdir(parents=True)
    return b


@pytest.fixture
def ayudante(base):
    with AyudanteFalso(base / "ayudante.sock", marca=base / "instalada") as fake:
        yield fake


@pytest.fixture
def cfg(base, ayudante):
    return Config(modo="produccion", motor=base / "motor", estado=base / "estado", identidad=base / "humano.age",
                  datos=base / "datos", marca=base / "instalada", ayudante_socket=ayudante.ruta, cookie_segura=True,
                  escucha="127.0.0.1")


@pytest.fixture
def app(cfg):
    return create_app(cfg, reloj=Reloj())


def paso(c, nombre, login=LOGIN, **datos):
    csrf = csrf_de(pedir(c, "get", "/instalar/pasos", login).get_data(as_text=True))
    return pedir(c, "post", f"/instalar/pasos/{nombre}", login, data={"_csrf": csrf, **datos})


def diario_texto(cfg) -> str:
    return (cfg.estado / INS.DIARIO).read_text(encoding="utf-8")


# ── Orden y comprobaciones ───────────────────────────────────────────────────
def test_no_se_salta_ningun_paso(app, ayudante, cfg):
    c = entrar(app, ayudante)
    r = paso(c, "identidad", frase=FRASE, frase2=FRASE)
    assert r.status_code == 409
    assert not cfg.identidad.exists()


def test_comprobaciones_refusa_funnel_y_serve_apagado(app, ayudante):
    ayudante.funnel = True
    c = entrar(app, ayudante)
    r = paso(c, "comprobaciones")
    assert r.status_code == 400
    assert "funnel" in r.get_data(as_text=True)
    ayudante.funnel = False
    ayudante.serve = False
    assert paso(c, "comprobaciones").status_code == 400


def test_comprobaciones_sin_versión_verificada(app, ayudante):
    ayudante.verificada = False
    c = entrar(app, ayudante)
    assert paso(c, "comprobaciones").status_code == 400


def test_comprobaciones_ok_y_quien_entra_pide_tu_login(app, ayudante):
    c = entrar(app, ayudante)
    assert paso(c, "comprobaciones").status_code == 200
    r = paso(c, "quien_entra", logins=OTRO)
    assert r.status_code == 400                                  # sin tu login: no se guarda
    assert "BOVEDA_LOGINS" not in ayudante.env
    assert ayudante.env == {}


def test_quien_entra_escribe_los_logins_sin_enseñarlos(app, ayudante, cfg):
    c = entrar(app, ayudante)
    paso(c, "comprobaciones")
    r = paso(c, "quien_entra", logins=f"{LOGIN},{OTRO}")
    assert r.status_code == 200
    assert ayudante.env == {"BOVEDA_LOGINS": f"{LOGIN},{OTRO}"}
    assert OTRO not in r.get_data(as_text=True)
    assert '"quien_entra"' in diario_texto(cfg)


def test_quien_entra_con_formato_malo_no_llega_al_ayudante(app, ayudante):
    c = entrar(app, ayudante)
    paso(c, "comprobaciones")
    r = paso(c, "quien_entra", logins="esto no es un login")
    assert r.status_code == 400
    assert ayudante.env == {}


# ── Identidad y rescate ──────────────────────────────────────────────────────
def _hasta_quien_entra(app, ayudante):
    c = entrar(app, ayudante)
    paso(c, "comprobaciones")
    assert paso(c, "quien_entra", logins=LOGIN).status_code == 200
    return c


def test_frase_de_15_caracteres_se_rechaza(app, ayudante, cfg):
    c = _hasta_quien_entra(app, ayudante)
    r = paso(c, "identidad", frase="x" * 15, frase2="x" * 15)
    assert r.status_code == 400
    assert not cfg.identidad.exists()
    assert "16" in r.get_data(as_text=True)


def test_frase_minima_es_16():
    assert ARR.FRASE_MIN == 16


def test_la_identidad_se_crea_y_el_rescate_sale_una_vez(app, ayudante, cfg):
    c = _hasta_quien_entra(app, ayudante)
    r = paso(c, "identidad", frase=FRASE, frase2=FRASE)
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    rescate = RESCATE_RE.search(html).group(0)
    assert "no-store" in r.headers["Cache-Control"] and "no-cache" in r.headers["Cache-Control"]
    assert stat.S_IMODE(os.stat(cfg.identidad).st_mode) == 0o600
    # Las públicas guardadas son las de la identidad y del rescate que se enseñaron.
    claves = S.abrir_identidad(cfg.identidad.read_bytes(), FRASE)
    humana = bytes(claves).decode().strip()
    S.borrar(claves)
    pub = INS.leer_claves(cfg)
    assert pub["humana"] == str(pyrage.x25519.Identity.from_str(humana).to_public())
    assert pub["rescate"] == str(pyrage.x25519.Identity.from_str(rescate).to_public())
    # Una sola vez: ni la página siguiente ni un segundo POST vuelven a enseñarla.
    assert not RESCATE_RE.search(c.get("/instalar/pasos/identidad", headers={"Tailscale-User-Login": LOGIN},
                                       base_url=HOST).get_data(as_text=True))
    r2 = paso(c, "identidad", frase=FRASE, frase2=FRASE)
    assert r2.status_code == 200 and not RESCATE_RE.search(r2.get_data(as_text=True))


def test_diario_no_lleva_valores(app, ayudante, cfg):
    c = _hasta_quien_entra(app, ayudante)
    frase_mala = "clave-secreta-7"                              # 15: se rechaza, y no debe quedar en el diario
    assert paso(c, "identidad", frase=frase_mala, frase2=frase_mala).status_code == 400
    # Se mira AQUÍ: un reintento bueno sobrescribe la entrada del paso y taparía el fallo.
    assert frase_mala not in diario_texto(cfg)
    r = paso(c, "identidad", frase=FRASE, frase2=FRASE)
    rescate = RESCATE_RE.search(r.get_data(as_text=True)).group(0)
    texto = diario_texto(cfg)
    for prohibido in (frase_mala, FRASE, LOGIN, CODIGO, rescate, "AGE-SECRET", "age1"):
        assert prohibido not in texto, prohibido
    assert "frase" not in texto


# ── Datos ────────────────────────────────────────────────────────────────────
def _con_identidad(app, ayudante):
    c = _hasta_quien_entra(app, ayudante)
    assert paso(c, "identidad", frase=FRASE, frase2=FRASE).status_code == 200
    return c


def test_bóveda_nueva_crea_el_repo_cifrado_para_identidad_y_rescate(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    r = paso(c, "datos", modo="nueva")
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    datos = cfg.datos
    pub = INS.leer_claves(cfg)
    dests = N.destinatarios_de(datos / N.RUTAS_POR_DEFECTO["servicios"])
    assert dests == {pub["humana"], pub["rescate"]}
    assert "AGE-SECRET" not in r.get_data(as_text=True)
    assert INS._acceso_al_vault(cfg)


def test_conectar_sin_acceso_enseña_la_clave_y_la_orden(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    # Un repo ajeno: cifrado para otra clave, no para la identidad de la web.
    otra_secreta, otra_publica = identidad_nueva()
    N.preparar(cfg.datos, [otra_publica])
    N.cifrar_vacios(cfg.datos)
    r = paso(c, "datos", modo="conectar")
    assert r.status_code == 400
    html = r.get_data(as_text=True)
    assert INS.leer_claves(cfg)["humana"] in html
    assert "sops updatekeys" in html
    assert not INS._comprobar_datos(INS.Ctx(cfg, LOGIN))


def test_conectar_con_acceso_queda_hecho(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    assert paso(c, "datos", modo="nueva").status_code == 200
    r = paso(c, "datos", modo="conectar")
    assert r.status_code == 200
    assert INS._comprobar_datos(INS.Ctx(cfg, LOGIN))


def test_la_clave_privada_nunca_se_pide_ni_se_guarda(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    paso(c, "datos", modo="nueva")
    secreta_ajena, _ = identidad_nueva()
    r = paso(c, "datos", modo="conectar", clave=secreta_ajena)   # el formulario no la pide: se ignora
    assert secreta_ajena not in r.get_data(as_text=True)
    assert secreta_ajena not in diario_texto(cfg)


# ── Terminar ─────────────────────────────────────────────────────────────────
def _recuperacion_hecha(c, cfg):
    """Los pasos de la fase C (recuperación) hechos: «terminar» no se hace sin ellos (test_pasos_recuperacion.py)."""
    from test_pasos_recuperacion import descargar, pendiente
    cfg.pimienta = cfg.estado.parent / "pimienta-huellas"    # la app lee esta misma configuración
    pendiente(cfg)
    assert paso(c, "pimienta").status_code == 200
    assert paso(c, "claves_nodos").status_code == 200
    assert paso(c, "huellas", frase=FRASE).status_code == 200
    assert descargar(c).status_code == 200
    assert paso(c, "kit", confirmo="si").status_code == 200
    assert paso(c, "anclar").status_code == 200


def test_terminar_marca_la_bóveda_y_reinicia(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    paso(c, "datos", modo="nueva")
    _recuperacion_hecha(c, cfg)
    r = paso(c, "terminar")
    assert r.status_code == 200
    assert cfg.marca.exists()
    assert ayudante.reinicios == 1
    assert ("marcar_instalada", []) in ayudante.llamadas


def test_terminar_no_se_hace_sin_los_pasos_anteriores(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    assert paso(c, "terminar").status_code == 409
    assert not cfg.marca.exists()
    assert ayudante.reinicios == 0


def test_tras_terminar_la_web_es_la_normal(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    paso(c, "datos", modo="nueva")
    _recuperacion_hecha(c, cfg)
    paso(c, "terminar")
    normal_cfg = Config(modo="produccion", motor=None, estado=cfg.estado, identidad=cfg.identidad, datos=cfg.datos,
                        marca=cfg.marca, logins=(LOGIN,), cookie_segura=False, escucha="127.0.0.1")
    assert not normal_cfg.instalacion
    normal = create_app(normal_cfg, motor=MotorDoble(), reloj=Reloj())
    assert pedir(normal.test_client(), "get", "/instalar/").status_code == 404
