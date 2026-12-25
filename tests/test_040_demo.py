"""0.4 · fase 6: la demo es autocontenida. Sin `--motor` ni nada de fuera del paquete, monta un repo de juguete
sobre el que el motor REAL (modo taller) funciona: anclado, verificación contra los «CT» de juguete y despliegue."""
import os
import shutil

import pytest

from boveda import demo
from boveda.config import Config
from boveda.motor.paquete import MotorPaquete
from boveda import seguridad as S

pytestmark = pytest.mark.skipif(not (shutil.which("sops") and shutil.which("age-keygen")),
                                reason="sin sops o age-keygen")


@pytest.fixture
def montada(tmp_path, monkeypatch):
    info = demo.montar(tmp_path / "demo")
    for k, v in info["entorno_web"].items():
        monkeypatch.setenv(k, v)
    cfg = Config(modo="taller", datos=info["repo"], estado=info["estado"], identidad=info["identidad"],
                 pimienta=info["pimienta"], sin_tailscale=True, cerrojo=info["estado"] / "cerrojo",
                 diario=info["estado"])
    return info, MotorPaquete(cfg)


def test_la_demo_no_necesita_nada_de_fuera(montada):
    info, motor = montada
    assert not (info["repo"] / "ops" / "vault-poner.py").exists()         # nada copiado de otro repo
    e = motor.estado_motor()
    assert e.anclado, e.motivo
    assert "api_token" in motor.mapa().get("services", {}) or motor.mapa()


def test_el_motor_real_verifica_y_despliega_en_la_demo(montada):
    info, motor = montada
    clave = bytearray(S.abrir_identidad(info["identidad"].read_bytes(), info["frase"]))
    try:
        r, plan = motor.ensayo(201, clave.decode().strip())
        assert r.rc in (0, 1, 3), r.texto[-500:]
        with motor.escritor("prueba de la demo"):
            # 0.9.9: la demo tiene VIEJA_SOLO_CT en la máquina: sin confirmarlo, el desplegador no escribe nada.
            r = motor.desplegar(201, clave.decode().strip())
            assert not r.ok and "NO SE DESPLIEGA" in r.texto and "VIEJA_SOLO_CT" in r.texto
            r = motor.desplegar(201, clave.decode().strip(), ["VIEJA_SOLO_CT"])
        assert r.ok, r.texto[-800:]
    finally:
        S.borrar(clave)
    env = (info["raiz"] / "cts" / "201" / "opt" / "tienda" / ".env").read_text()
    assert info["valores"]["TIENDA_DB"] in env


def test_cambiar_boveda_yaml_desancla(montada):
    # boveda.yaml decide a qué máquinas van los valores y qué bases se rotan: se vigila como ops/ y .sops.yaml.
    info, motor = montada
    yaml_ = info["repo"] / "boveda.yaml"
    yaml_.write_text(yaml_.read_text() + "  maquinas:\n    otra: {ssh: alguien@otra.ejemplo.org}\n")
    e = motor.estado_motor()
    assert not e.anclado and "boveda.yaml" in " ".join(e.sucio)


def test_buscar_copias_en_la_demo_sale_en_verde(montada):
    """0.9.10: se compara la ruta, no solo la máquina: la demo recién montada no puede tener copias sin declarar (ni
    dar por buenas las que se pongan)."""
    info, motor = montada
    clave = S.abrir_identidad(info["identidad"].read_bytes(), info["frase"]).decode().strip()
    env = info["raiz"] / "cts" / "201" / "opt" / "tienda" / ".env"
    r = motor.buscar_copias("tienda_db", clave)
    assert r.rc == 0, r.texto
    (env.parent.parent / "olvidado").mkdir()
    shutil.copy(env, env.parent.parent / "olvidado" / ".env")
    r = motor.buscar_copias("tienda_db", clave)
    assert r.rc == 1 and "olvidado/.env" in r.texto
