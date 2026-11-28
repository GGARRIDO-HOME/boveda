"""La derivada en pasos que usa la web (paso 6a, B3): `ensayo`, `entregar`, `aplicar`, `cancelar`.

Las mismas fronteras que test_motor_rotacion_3dii (ssh, sops y openssl falsos; `shred` real). La
contraseña no sale por la salida, ni por argv, y `aplicar` solo destruye la ruta de una entrega.
"""
import json
import pathlib
import stat

import pytest

from boveda.motor.rotacion import derivada_web as dw

from test_motor_rotacion import entorno, toy, claro_del_vault  # noqa: F401
from test_motor_rotacion_3dii import ADMIN_VIEJO, _sin_vivo, toy3  # noqa: F401


def _json(texto: str) -> dict:
    lineas = [l for l in texto.splitlines() if l.startswith("JSON ")]
    assert lineas, texto
    return json.loads(lineas[-1][5:])


def _vault(toy3) -> bytes:
    return (toy3 / "vault/sops/services.sops.env").read_bytes()


def test_ensayo_no_cambia_nada_ni_genera_entrega(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch, funcional=True)
    antes = _vault(toy3)
    assert dw.main(["ensayo", "admin_auth"]) == 0
    info = _json(capsys.readouterr().out)
    assert info["ok"] is True and info["herramienta"] == "apr1" and info["cts"] == ["202"]
    assert _vault(toy3) == antes and not list(toy3.glob("boveda-*"))


def test_entregar_deja_0600_la_contrasena_y_no_cambia_el_vault(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch, funcional=True)
    antes = _vault(toy3)
    assert dw.main(["entregar", "admin_auth"]) == 0
    salida = capsys.readouterr().out
    info = _json(salida)
    ruta = pathlib.Path(info["ruta"])
    assert ruta.parent == toy3 and ruta.name.startswith("boveda-")
    assert stat.S_IMODE(ruta.stat().st_mode) == 0o600
    claro = ruta.read_text().rstrip("\n")
    assert claro and _vault(toy3) == antes
    # La contraseña nunca sale por la salida: solo la ruta.
    assert claro not in salida


def test_aplicar_lee_la_entrega_escribe_los_destinos_y_la_destruye(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch, funcional=True)
    dw.main(["entregar", "admin_auth"])
    ruta = pathlib.Path(_json(capsys.readouterr().out)["ruta"])
    claro = ruta.read_text().rstrip("\n")
    assert dw.main(["aplicar", "admin_auth", str(ruta)]) == 0
    nuevo = claro_del_vault(toy3)["ADMIN_AUTH"]
    assert nuevo.startswith("admin:$apr1$") and nuevo != ADMIN_VIEJO
    assert entorno.escritos == [("/opt/web/routers.yml", nuevo)]
    assert not ruta.exists()                                  # la entrega se destruye al aplicar
    salida = capsys.readouterr().out
    assert claro not in salida and nuevo not in salida


def test_aplicar_que_no_abre_la_prueba_revierte_y_destruye_igual(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch, funcional=False)
    dw.main(["entregar", "admin_auth"])
    ruta = pathlib.Path(_json(capsys.readouterr().out)["ruta"])
    assert dw.main(["aplicar", "admin_auth", str(ruta)]) == 1
    assert claro_del_vault(toy3)["ADMIN_AUTH"] == ADMIN_VIEJO
    assert not ruta.exists()


@pytest.mark.parametrize("nombre_malo", ["notes.txt", "boveda-zz.txt", "boveda-0123456789ab.bak"])
def test_aplicar_no_destruye_ni_lee_ficheros_que_no_son_entregas(toy3, entorno, monkeypatch, capsys, nombre_malo):
    _sin_vivo(monkeypatch, funcional=True)
    fichero = toy3 / nombre_malo
    fichero.write_text("no es mío")
    assert dw.main(["aplicar", "admin_auth", str(fichero)]) == 1
    assert fichero.read_text() == "no es mío"
    assert _json(capsys.readouterr().out)["ok"] is False


def test_aplicar_fuera_de_la_carpeta_de_entrega_no_destruye_nada(toy3, entorno, monkeypatch, tmp_path, capsys):
    _sin_vivo(monkeypatch, funcional=True)
    fuera = tmp_path / "otra" / "boveda-0123456789ab"
    fuera.parent.mkdir()
    fuera.write_text("contraseña ajena")
    assert dw.main(["aplicar", "admin_auth", str(fuera)]) == 1
    assert fuera.read_text() == "contraseña ajena"
    assert dw.main(["cancelar", str(fuera)]) == 1
    assert fuera.exists()


def test_aplicar_sin_entrega_no_cambia_el_vault(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch, funcional=True)
    antes = _vault(toy3)
    assert dw.main(["aplicar", "admin_auth", str(toy3 / "boveda-0123456789ab")]) == 1
    assert _vault(toy3) == antes and not entorno.escritos


def test_cancelar_destruye_la_entrega_sin_cambiar_nada(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch, funcional=True)
    antes = _vault(toy3)
    dw.main(["entregar", "admin_auth"])
    ruta = pathlib.Path(_json(capsys.readouterr().out)["ruta"])
    assert dw.main(["cancelar", str(ruta)]) == 0
    assert not ruta.exists() and _vault(toy3) == antes


def test_un_secreto_que_no_es_derivada_se_niega_en_la_orden(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch, funcional=True)
    assert dw.main(["entregar", "otro"]) == 1
    info = _json(capsys.readouterr().out)
    assert info["ok"] is False and "interna" in info["motivo"]
    assert not list(toy3.glob("boveda-*"))


def test_cancelar_no_toca_un_fichero_ajeno_en_la_carpeta(toy3, entorno, monkeypatch, capsys):
    ajeno = toy3 / "notas-del-usuario.txt"
    ajeno.write_text("no es mía")
    assert dw.main(["cancelar", str(ajeno)]) == 1
    assert ajeno.read_text() == "no es mía"

