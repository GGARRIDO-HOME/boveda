"""Los verbos que tocan la configuración y Tailscale: escribir_env, tailscale_serve (funnel), reiniciar_boveda,
marcar_instalada y estado. Con dobles de systemctl y tailscale en el PATH."""
import json
import os
import stat

import pytest

from ayudante_dobles import DNS, LOGINS, SERVE_OK, Montaje
from boveda import ayudante as A
from boveda import funnel
from boveda import ayudante_protocolo as P

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")

SERVE_CMD = f"serve --bg --https=443 {A.URL_WEB}"


@pytest.fixture
def m(tmp_path):
    return Montaje(tmp_path)


# ── escribir_env ─────────────────────────────────────────────────────────────

def test_escribir_env_cambia_solo_su_variable_y_deja_el_resto_byte_a_byte(m):
    original = (b"# configuracion de prueba\n"
                b"BOVEDA_ESCUCHA=127.0.0.1\n"
                b"BOVEDA_LOGINS=viejo@ejemplo.invalido\n"
                b"  # comentario con sangria\n"
                b"BOVEDA_PUERTO=8470\r\n"
                b"OTRA=valor sin cambios")
    m.rutas.env.write_bytes(original)
    m.rutas.env.chmod(0o640)
    ayu = m.ayudante()
    ayu._escribir_env({"BOVEDA_LOGINS": LOGINS})
    nuevo = m.rutas.env.read_bytes()
    assert nuevo == (b"# configuracion de prueba\n"
                     b"BOVEDA_ESCUCHA=127.0.0.1\n"
                     b"BOVEDA_LOGINS=" + LOGINS.encode() + b"\n"
                     b"  # comentario con sangria\n"
                     b"BOVEDA_PUERTO=8470\r\n"
                     b"OTRA=valor sin cambios")
    assert stat.S_IMODE(m.rutas.env.stat().st_mode) == 0o640


def test_escribir_env_anade_la_variable_que_falta_y_quita_repetidas(m):
    m.rutas.env.write_text("A=1\nBOVEDA_LOGINS=x@y.z\nBOVEDA_LOGINS=otro@y.z\nB=2")
    m.ayudante()._escribir_env({"BOVEDA_LOGINS": LOGINS, "BOVEDA_AGENTES_PROHIBIDOS": "111,141"})
    assert m.rutas.env.read_text() == (f"A=1\nBOVEDA_LOGINS={LOGINS}\nB=2\n"
                                       "BOVEDA_AGENTES_PROHIBIDOS=111,141\n")


def test_escribir_env_crea_el_fichero_si_no_existe(m):
    m.rutas.env.unlink(missing_ok=True)
    m.ayudante()._escribir_env({"BOVEDA_LOGINS": LOGINS})
    assert m.rutas.env.read_text() == f"BOVEDA_LOGINS={LOGINS}\n"


@pytest.mark.parametrize("valor", [f"{LOGINS}\nBOVEDA_MOTOR=/tmp/x", f"{LOGINS}\rX=1", "a@b.c;rm -rf /", "a@b.c,"])
def test_escribir_env_no_acepta_saltos_de_linea_ni_valores_raros_aunque_llamen_directo(m, valor):
    """La función vuelve a validar: no depende de que haya pasado antes por el protocolo."""
    m.rutas.env.write_text("BOVEDA_LOGINS=intacto@ejemplo.invalido\n")
    with pytest.raises(P.ErrorProtocolo):
        m.ayudante()._escribir_env({"BOVEDA_LOGINS": valor})
    assert m.rutas.env.read_text() == "BOVEDA_LOGINS=intacto@ejemplo.invalido\n"


def test_escribir_env_no_enseña_el_contenido(m):
    m.rutas.env.write_text("BOVEDA_LOGINS=viejo@ejemplo.invalido\n")
    resultado = m.ayudante()._escribir_env({"BOVEDA_LOGINS": LOGINS})
    texto = json.dumps(resultado)
    assert LOGINS not in texto and "viejo@" not in texto
    assert resultado == {"escrito": ["BOVEDA_LOGINS"]}


def test_escribir_env_no_toca_variables_que_no_son_del_protocolo(m):
    m.rutas.env.write_text("BOVEDA_MOTOR=/opt/x\n")
    with pytest.raises(P.ErrorProtocolo):
        m.ayudante()._escribir_env({"BOVEDA_MOTOR": "/tmp/otro"})
    assert m.rutas.env.read_text() == "BOVEDA_MOTOR=/opt/x\n"


# ── tailscale_serve y funnel ─────────────────────────────────────────────────

def test_serve_aplica_la_orden_fija_si_no_hay_funnel(m):
    resultado = m.ayudante()._tailscale_serve({})
    assert resultado == {"serve": True}
    assert m.llamadas("tailscale") == ["serve status --json", "funnel status --json", SERVE_CMD]


def test_serve_se_niega_si_funnel_status_muestra_funnel(m):
    m.escribir("funnel.json", {"AllowFunnel": {"x:443": True}})
    with pytest.raises(A.ErrorVerbo, match="funnel"):
        m.ayudante()._tailscale_serve({})
    assert not any(l.startswith("serve --bg") for l in m.llamadas("tailscale"))


def test_serve_se_niega_si_serve_status_muestra_funnel(m):
    m.escribir("serve.json", {**SERVE_OK, "AllowFunnel": {"x:443": True}})
    with pytest.raises(A.ErrorVerbo, match="funnel"):
        m.ayudante()._tailscale_serve({})
    assert not any(l.startswith("serve --bg") for l in m.llamadas("tailscale"))


def test_serve_se_niega_si_la_salida_de_tailscale_no_se_entiende(m):
    """Falla cerrado: sin una salida JSON clara no se sigue."""
    m.escribir("funnel.json", "Funnel: quizá")
    with pytest.raises(A.ErrorVerbo, match="no se entiende"):
        m.ayudante()._tailscale_serve({})
    assert not any(l.startswith("serve --bg") for l in m.llamadas("tailscale"))


def test_serve_avisa_si_tailscale_falla_al_aplicar(m):
    m.escribir("serve.rc", "1")
    with pytest.raises(A.ErrorVerbo, match="no se pudo aplicar"):
        m.ayudante()._tailscale_serve({})


def test_funnel_en_la_salida_se_busca_en_cualquier_nivel():
    assert funnel.hay_funnel({"a": {"b": [{"AllowFunnel": {"x": True}}]}}) is True
    assert funnel.hay_funnel({"AllowFunnel": {"x": False}}) is False
    assert funnel.hay_funnel({}) is False


# ── reiniciar_boveda ─────────────────────────────────────────────────────────

def test_reiniciar_boveda_se_programa_y_reinicia_solo_la_unidad_web(m):
    ayu = m.ayudante()
    assert ayu._reiniciar_boveda({}) == {"reiniciada": True, "reinicio": "tras responder"}
    assert m.llamadas("systemctl") == [], "el verbo no reinicia por sí mismo"
    ayu._reiniciar_ahora()
    assert m.llamadas("systemctl") == ["restart boveda.service"]


def test_reiniciar_ahora_avisa_si_systemctl_falla(m, capsys):
    m.escribir("systemctl.rc", "3")
    m.ayudante()._reiniciar_ahora()
    assert "no pudo reiniciar" in capsys.readouterr().err


# ── marcar_instalada ─────────────────────────────────────────────────────────

def _lista_para_marcar(m):
    m.identidad()
    m.env_web(f"BOVEDA_LOGINS={LOGINS}\n")


def test_marcar_exige_identidad_logins_y_serve_sin_funnel(m):
    ayu = m.ayudante()
    with pytest.raises(A.ErrorVerbo, match="identidad"):
        ayu._marcar_instalada({})
    m.identidad()
    with pytest.raises(A.ErrorVerbo, match="BOVEDA_LOGINS"):
        ayu._marcar_instalada({})
    m.env_web(f"BOVEDA_LOGINS={LOGINS}\n")
    m.escribir("serve.json", {"Web": {}})
    with pytest.raises(A.ErrorVerbo, match="no manda el 443"):
        ayu._marcar_instalada({})
    m.escribir("serve.json", SERVE_OK)
    m.escribir("funnel.json", {"AllowFunnel": {"x:443": True}})
    with pytest.raises(A.ErrorVerbo, match="funnel"):
        ayu._marcar_instalada({})
    assert not m.rutas.marca.exists()


def test_marcar_escribe_la_marca_una_vez(m):
    _lista_para_marcar(m)
    ayu = m.ayudante()
    assert ayu._marcar_instalada({}) == {"instalada": True, "ya": False}
    assert m.rutas.marca.read_text().startswith("instalada=")
    assert oct(m.rutas.marca.stat().st_mode & 0o777) == "0o644"
    assert ayu._marcar_instalada({}) == {"instalada": True, "ya": True}


# ── estado ───────────────────────────────────────────────────────────────────

def test_estado_resume_sin_valores(m):
    _lista_para_marcar(m)
    (m.rutas.opt / "versiones" / "v0.2.1").mkdir(parents=True)
    os.symlink(m.rutas.opt / "versiones" / "v0.2.1", m.rutas.actual)
    m.escribir("unidad.estado", "active\n")
    resultado = m.ayudante()._estado({})
    assert resultado == {
        "instalada": False, "codigo_vigente": False, "boveda": "active",
        "tailscale": {"backend": "Running", "dns": DNS, "serve": True, "funnel": False,
                      "backend_state": "Running", "dns_name": DNS},
        "frente": {"modo": "tailscale", "fallos": []},
        "version": {"etiqueta": "v0.2.1", "actual": "v0.2.1", "verificada": False},
    }
    assert LOGINS not in json.dumps(resultado)


def test_estado_marca_lo_que_no_puede_saber_como_none(m):
    m.escribir("status.json", "no es json")
    resultado = m.ayudante()._estado({})
    assert resultado["tailscale"]["backend"] is None and resultado["tailscale"]["dns"] is None
    assert resultado["version"] == {"etiqueta": None, "actual": None, "verificada": False}


# ── el protocolo: una forma mala no llega al verbo ───────────────────────────

def test_un_codigo_con_forma_mala_no_se_codifica_siquiera():
    with pytest.raises(P.ErrorProtocolo):
        P.codificar_peticion("comprobar_codigo", {"codigo": "ABCD-EFGH"})


def test_estado_tailscale_desconocido_es_serve_no_y_funnel_si(m):
    m.escribir("serve.json", "no es json")
    resultado = m.ayudante()._estado({})
    assert resultado["tailscale"]["serve"] is False and resultado["tailscale"]["funnel"] is True


def test_estado_dice_si_la_version_actual_esta_verificada(m):
    d = m.rutas.versiones / "v0.2.0"
    d.mkdir(parents=True)
    (d / ".instalada").write_text("")
    (d / "VERIFICADO").write_text("etiqueta=v0.2.0\ncommit=abc\n")
    os.symlink(m.rutas.versiones / "v0.2.0", m.rutas.actual)
    assert m.ayudante()._estado({})["version"] == {"etiqueta": "v0.2.0", "actual": "v0.2.0", "verificada": True}
    (m.rutas.versiones / "v0.2.0" / ".instalando").write_text("")
    assert m.ayudante()._estado({})["version"]["verificada"] is False
