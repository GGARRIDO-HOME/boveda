"""0.9.7: lo visto al importar otra vez en el CT 917 de verdad.

- Importar capturaba TODOS los secretos del CT, no solo los marcados. Ocho que ya estaban en la bóveda habían cambiado
  en la máquina y la captura entera se paraba («HUELLA≠ … No se escribe nada con fallos pendientes»): no se importaba
  nada. Ahora se capturan solo los marcados (`--secreto`, que se puede repetir).
- Mientras la bóveda trabaja, un velo tapa la página: no se puede tocar nada debajo (static/ocupado.js).
"""
import pathlib

from boveda.motor import adopcion as A
from tests.test_motor_adopcion import VALOR, Ssh, _con_ssh, juguete  # noqa: F401 - fixture

RAIZ = pathlib.Path(__file__).resolve().parent.parent
OCUPADO = (RAIZ / "boveda/static/ocupado.js").read_text()
CSS = (RAIZ / "boveda/static/estilo.css").read_text()


def test_importar_captura_solo_los_marcados(abierto, doble):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    doble.llamadas.clear()
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "modo_VIEJA_SOLO_CT": "externa"})
    assert r.status_code == 303, r.get_data(as_text=True)[-600:]
    capturas = [x for x in doble.llamadas if x[0] == "capturar"]
    assert capturas == [("capturar", 201, "vieja")], doble.llamadas


def test_lo_que_ya_estaba_del_ct_no_se_vuelve_a_capturar(abierto, doble):
    doble.texto_mapa = doble.texto_mapa.replace("services:\n", "services:\n  otra_201:\n    rotacion: externa\n"
                                                "    captura: [\"201\", \"env_key\", \"/opt/tienda/.env\", \"OTRA\", "
                                                "\"services\"]\n", 1)
    abierto.post("/entregar/ensayo", {"ct": "201"})
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "modo_VIEJA_SOLO_CT": "externa"})
    assert r.status_code == 303, r.get_data(as_text=True)[-600:]
    assert "VIEJA" in doble.vault["services"] and "OTRA_201" not in doble.vault["services"]


def test_secreto_se_puede_repetir_y_lo_demas_no_se_toca(juguete, monkeypatch, capsys):  # noqa: F811
    ssh = _con_ssh(monkeypatch, Ssh({"pct exec 917": VALOR + "\n", "pct exec 918": VALOR + "\n"}))
    assert A.main(["--secreto", "scraper_token", "--secreto", "sin_huella"]) == 0
    salida = capsys.readouterr().out
    assert "capturados: 2 · fallos: 0" in salida, salida
    ordenes = [o for _, o, _ in ssh.llamadas]
    assert any("917" in o for o in ordenes) and any("918" in o for o in ordenes)
    assert not any("111" in o for o in ordenes), "cert_key no se pidió: no se captura"


def test_un_secreto_cambiado_que_no_se_pide_no_para_la_captura(juguete, monkeypatch, capsys):  # noqa: F811
    # scraper_token tiene otra huella en la máquina (como los ocho del CT 917); se pide solo sin_huella.
    _con_ssh(monkeypatch, Ssh({"pct exec 917": "otro-valor-distinto\n", "pct exec 918": VALOR + "\n"}))
    assert A.main(["--ct", "917", "--secreto", "scraper_token"]) == 1
    assert "HUELLA≠" in capsys.readouterr().out
    assert A.main(["--secreto", "sin_huella"]) == 0
    assert "HUELLA≠" not in capsys.readouterr().out


def test_el_velo_tapa_la_pagina_y_no_deja_tocar_debajo():
    assert 'velo.className = "velo-ocupado"' in OCUPADO
    assert "n.inert = true" in OCUPADO and "n.inert = false" in OCUPADO
    assert "mostrarVelo();" in OCUPADO and "reloj = setTimeout(mostrarVelo, 250)" in OCUPADO
    assert "s >= 45" in OCUPADO and "Quitar este aviso" in OCUPADO
    regla = CSS[CSS.index(".velo-ocupado { position: fixed; inset: 0;"):]
    regla = regla[:regla.index("}")]
    assert "backdrop-filter: blur(" in regla, "la página de debajo se difumina"


def test_el_motor_pasa_un_secreto_por_cada_marcado():
    from boveda.motor.paquete import MotorPaquete
    m = object.__new__(MotorPaquete)
    pedido = {}
    m._exigir_escritor = lambda: None
    m._mod = lambda modulo, *args: ["mod", *args]
    m._correr = lambda args, clave=None, tiempo=None: pedido.setdefault("args", args)
    m.capturar(917, "clave", ["uno", "dos"])
    assert pedido["args"] == ["mod", "--escribir", "--ct", "917", "--secreto", "uno", "--secreto", "dos"]
