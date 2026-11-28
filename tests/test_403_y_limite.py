"""Un 403 de login no toca el motor (N3), y el límite de intentos no depende de una cabecera que manda el
cliente cuando no hay lista de logins (taller)."""
import pytest

from boveda.app import create_app
from conftest import hacer_config
from conftest import Navegador, FRASE


@pytest.fixture
def web_con_logins(estado, doble, reloj, desbloqueo_simulado, monkeypatch):
    llamadas = []
    real = doble.estado_motor

    def estado_espiado(*a, **kw):
        llamadas.append(1)
        return real(*a, **kw)
    monkeypatch.setattr(doble, "estado_motor", estado_espiado)
    app = create_app(hacer_config(estado, logins=("ana@",)), motor=doble, reloj=reloj)
    return app, llamadas


def test_un_403_de_login_no_calcula_el_estado_ni_lo_enseña(web_con_logins):
    app, llamadas = web_con_logins
    r = app.test_client().get("/salud", headers={"Tailscale-User-Login": "intruso@"})
    assert r.status_code == 403
    assert llamadas == []                                   # no se recalcula el motor
    cuerpo = r.get_data(as_text=True)
    assert "anclado" not in cuerpo and "motor" not in cuerpo.lower() and "solo lectura" not in cuerpo.lower()


def test_el_limite_no_cambia_con_una_cabecera_inventada_sin_lista_de_logins(estado, doble, reloj, desbloqueo_simulado):
    # Taller: sin BOVEDA_LOGINS, cada cabecera «nueva» NO puede abrir un cubo de límite nuevo.
    app = create_app(hacer_config(estado), motor=doble, reloj=reloj)
    for i in range(5):
        a = Navegador(app, REMOTE_ADDR="10.9.9.9", HTTP_TAILSCALE_USER_LOGIN=f"falso{i}@x")
        assert a.desbloquear("mal").status_code == 403
    assert Navegador(app, REMOTE_ADDR="10.9.9.9", HTTP_TAILSCALE_USER_LOGIN="otro@x").desbloquear(FRASE).status_code == 429
