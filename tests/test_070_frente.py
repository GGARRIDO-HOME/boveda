"""0.7.0: la web detrás de Tailscale, de un proxy HTTPS propio o solo en local (boveda/frente.py, BOVEDA_FRENTE).

Lo que se vigila: sin Tailscale se puede terminar la instalación, pero solo con la puerta de usuario y contraseña
(detrás de un proxy público, la cabecera de Tailscale la pondría cualquiera) y con una BOVEDA_URL coherente."""
import json
import os

import pytest

from ayudante_dobles import DNS, LOGINS, Montaje
from boveda import ayudante as A
from boveda import frente as FR
from boveda import instalacion as INS
from boveda.config import Config, ErrorConfig
from boveda.passkeys import parte_rp

no_root = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")


# ── el criterio ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", ["https://boveda.ejemplo.org", "https://boveda.ejemplo.org:8443", "http://localhost:8470",
                                 "http://localhost", "https://10.0.0.1", "http://ejemplo.org", "https://a", "",
                                 "https://boveda.ejemplo.org/ruta", "ftp://x.org", "https://-x.org", "http://localhost:0",
                                 "http://localhost:70000", "https://boveda.ejemplo.org/"])
def test_url_valida_dice_lo_mismo_que_passkeys(url):
    assert FR.url_valida(url) == (parte_rp(url) is not None)


def test_tailscale_exige_serve_y_sin_funnel():
    assert FR.fallos("tailscale", url="", acceso="tailscale", serve=True, funnel=False) == []
    assert any("serve" in f for f in FR.fallos("tailscale", url="", acceso="clave", serve=False, funnel=False))
    assert any("funnel" in f for f in FR.fallos("tailscale", url="", acceso="clave", serve=True, funnel=None))


def test_proxy_con_clave_y_https_vale_sin_tailscale():
    assert FR.fallos("proxy", url="https://boveda.ejemplo.org", acceso="clave") == []


@pytest.mark.parametrize("frente,url", [("proxy", "https://boveda.ejemplo.org"), ("local", "http://localhost:8470")])
def test_sin_tailscale_la_cabecera_no_vale_de_puerta(frente, url):
    assert any("BOVEDA_ACCESO=clave" in f for f in FR.fallos(frente, url=url, acceso="tailscale"))


@pytest.mark.parametrize("url", ["", "http://localhost:8470", "https://10.0.0.1"])
def test_proxy_pide_url_https(url):
    assert any("https://" in f for f in FR.fallos("proxy", url=url, acceso="clave"))


@pytest.mark.parametrize("url", ["", "https://boveda.ejemplo.org"])
def test_local_pide_url_de_localhost(url):
    assert any("localhost" in f for f in FR.fallos("local", url=url, acceso="clave"))


def test_local_con_funnel_no_es_local():
    assert FR.fallos("local", url="http://localhost:8470", acceso="clave", funnel=None) == []
    assert any("funnel" in f for f in FR.fallos("local", url="http://localhost:8470", acceso="clave", funnel=True))


def test_frente_desconocido():
    assert FR.fallos("internet", url="https://x.org", acceso="clave")
    assert FR.modo("") == "tailscale" and FR.modo(" Proxy ") == "proxy"


def test_acceso_como_config():
    assert FR.acceso_de({}) == "clave"
    assert FR.acceso_de({"BOVEDA_LOGINS": "a@b"}) == "tailscale"
    assert FR.acceso_de({"BOVEDA_LOGINS": "a@b", "BOVEDA_ACCESO": "clave"}) == "clave"


# ── config: la web no arranca mal servida ─────────────────────────────────────

def test_config_proxy_con_acceso_tailscale_no_arranca(tmp_path):
    with pytest.raises(ErrorConfig, match="BOVEDA_ACCESO=clave"):
        Config(estado=tmp_path, acceso="tailscale", frente="proxy", url="https://boveda.ejemplo.org").comprobar_acceso()


def test_config_proxy_bien(tmp_path):
    Config(estado=tmp_path, acceso="clave", frente="proxy", url="https://boveda.ejemplo.org").comprobar_acceso()
    Config(estado=tmp_path, acceso="clave", frente="local", url="http://localhost:8470").comprobar_acceso()


def test_config_sin_frente_es_lo_de_siempre(tmp_path):
    Config(estado=tmp_path, acceso="tailscale").comprobar_acceso()


def test_config_frente_desconocido(tmp_path):
    with pytest.raises(ErrorConfig, match="BOVEDA_FRENTE"):
        Config(estado=tmp_path, acceso="clave", frente="internet", url="https://x.org").comprobar_acceso()


# ── el ayudante ───────────────────────────────────────────────────────────────

@pytest.fixture
def m(tmp_path):
    return Montaje(tmp_path)


def _usuario_web(m):
    (m.rutas.lib / "acceso.json").write_text(json.dumps({"usuarios": {"ana": {}}}))


SIN_SERVE = {"Web": {}}


@no_root
def test_marcar_detras_de_un_proxy_sin_tailscale(m):
    m.identidad()
    _usuario_web(m)
    m.escribir("serve.json", SIN_SERVE)
    m.env_web("BOVEDA_FRENTE=proxy\nBOVEDA_URL=https://boveda.ejemplo.org\n")
    ayu = m.ayudante()
    assert ayu._estado({})["frente"] == {"modo": "proxy", "fallos": []}
    assert ayu._marcar_instalada({}) == {"instalada": True, "ya": False}


@no_root
def test_marcar_detras_de_un_proxy_sin_ningun_tailscale_instalado(m):
    m.identidad()
    _usuario_web(m)
    (m.bin / "tailscale").unlink()
    m.ruta_bin = str(m.bin)
    m.env_web("BOVEDA_FRENTE=proxy\nBOVEDA_URL=https://boveda.ejemplo.org\n")
    assert m.ayudante()._marcar_instalada({}) == {"instalada": True, "ya": False}


@no_root
def test_proxy_con_logins_de_tailscale_no_se_marca(m):
    """BOVEDA_LOGINS sin BOVEDA_ACCESO es acceso «tailscale»: detrás de un proxy, la cabecera es de quien la mande."""
    m.identidad()
    m.escribir("serve.json", SIN_SERVE)
    m.env_web(f"BOVEDA_FRENTE=proxy\nBOVEDA_URL=https://boveda.ejemplo.org\nBOVEDA_LOGINS={LOGINS}\n")
    with pytest.raises(A.ErrorVerbo, match="BOVEDA_ACCESO=clave"):
        m.ayudante()._marcar_instalada({})
    assert not m.rutas.marca.exists()


@no_root
def test_proxy_sin_url_https_no_se_marca(m):
    m.identidad()
    _usuario_web(m)
    m.env_web("BOVEDA_FRENTE=proxy\nBOVEDA_URL=http://localhost:8470\n")
    with pytest.raises(A.ErrorVerbo, match="https://"):
        m.ayudante()._marcar_instalada({})
    assert not m.rutas.marca.exists()


@no_root
def test_local_con_funnel_no_se_marca(m):
    m.identidad()
    _usuario_web(m)
    m.escribir("funnel.json", {"AllowFunnel": {f"{DNS}:443": True}})
    m.env_web("BOVEDA_FRENTE=local\nBOVEDA_URL=http://localhost:8470\n")
    with pytest.raises(A.ErrorVerbo, match="funnel"):
        m.ayudante()._marcar_instalada({})


@no_root
def test_sin_decir_frente_sigue_pidiendo_serve(m):
    m.identidad()
    _usuario_web(m)
    m.escribir("serve.json", SIN_SERVE)
    m.env_web("BOVEDA_URL=https://boveda.ejemplo.org\n")
    with pytest.raises(A.ErrorVerbo, match="no manda el 443"):
        m.ayudante()._marcar_instalada({})


@no_root
def test_estado_tailscale_sin_tailscale_falla_cerrado(m):
    (m.bin / "tailscale").unlink()
    m.ruta_bin = str(m.bin)
    m.env_web("")
    fr = m.ayudante()._estado({})["frente"]
    assert fr["modo"] == "tailscale" and len(fr["fallos"]) == 2


# ── el asistente ──────────────────────────────────────────────────────────────

VERIFICADA = {"verificada": True}


def test_asistente_con_proxy_no_pide_tailscale():
    e = {"tailscale": {"serve": False, "funnel": True}, "frente": {"modo": "proxy", "fallos": []},
         "version": VERIFICADA}
    assert INS._fallos_de_estado(e) == []


def test_asistente_con_proxy_enseña_los_fallos_del_ayudante():
    e = {"frente": {"modo": "proxy", "fallos": ["falta algo"]}, "version": {"verificada": False}}
    assert INS._fallos_de_estado(e) == ["falta algo", "la versión instalada no está verificada"]


@pytest.mark.parametrize("fallos", ["nada", [None], [{"x": 1}], None])
def test_asistente_con_fallos_mal_formados_no_sigue(fallos):
    e = {"frente": {"modo": "proxy", "fallos": fallos}, "version": VERIFICADA}
    assert INS._fallos_de_estado(e) == ["el ayudante no dio el estado del acceso a la web"]


def test_asistente_sin_frente_es_lo_de_siempre():
    e = {"tailscale": {"serve": False, "funnel": False}, "version": VERIFICADA}
    assert any("serve" in f for f in INS._fallos_de_estado(e))
    e = {"tailscale": {"serve": False, "funnel": False}, "frente": {"modo": "tailscale", "fallos": []},
         "version": VERIFICADA}
    assert any("serve" in f for f in INS._fallos_de_estado(e)), "con tailscale manda su propio estado"
