"""0.9.9: la rotación de una clave de MySQL leía al revés el resultado de propagar a los destinos con formato.

`propagar_formatos` devuelve la lista de los destinos que FALLARON ([] si todos fueron bien). El camino de MySQL hacía
`if not propagar_formatos(...): return 1`: con todo bien salía con error y la contraseña ya cambiada en la base y en
el vault; con un destino fallido seguía y decía «Rotado». Además deshacía el vault con `git checkout` y no devolvía
la anterior a la base si fallaba un destino. Aquí no hay base ni red: se sustituyen las piezas de la frontera.
"""
import types

import pytest

from boveda.motor.rotacion import rotar_clave_bd as bd

VIEJA = "vieja-de-juguete-mysql-1111"
NUEVA = "nueva-de-juguete-mysql-2222"


@pytest.fixture
def mysql(tmp_path, monkeypatch):
    sops = tmp_path / "services.sops.env"
    sops.write_bytes(b"cifrado-de-antes\n")
    estado = {"base": VIEJA, "destinos": VIEJA, "cambios": [], "propagados": [], "fallan": [], "conecta_nueva": True,
              "cambiar_ok": True}

    def escribir_vault(claves):
        sops.write_bytes(b"cifrado-con-" + claves["MOODLE_DB"].encode())
        return True

    def cambiar(ct, rol, host, clave):
        estado["cambios"].append(clave)
        if not estado["cambiar_ok"] and clave == NUEVA:
            return False
        if not estado["cambiar_ok"] and clave == VIEJA and len(estado["cambios"]) > 1:
            return False
        estado["base"] = clave
        return True

    def comprobar(ct, rol, base, clave):
        return clave == estado["base"] and (clave != NUEVA or estado["conecta_nueva"])

    def propagar(clave_vault, clave):
        estado["propagados"].append(clave)
        if clave == NUEVA and estado["fallan"]:
            return list(estado["fallan"])
        estado["destinos"] = clave
        return []

    monkeypatch.setenv("BOVEDA_DIARIO", str(tmp_path))
    monkeypatch.setattr(bd, "PAUSA", 0, raising=False)
    monkeypatch.setattr(bd, "roles_mysql", lambda: {"moodle": ("MOODLE_DB", "902", "moodle", "localhost")})
    monkeypatch.setattr(bd, "leer_vault", lambda: {"MOODLE_DB": VIEJA})
    monkeypatch.setattr(bd, "generar", lambda: NUEVA)
    monkeypatch.setattr(bd, "_sops", lambda: sops)
    monkeypatch.setattr(bd, "escribir_vault", escribir_vault)
    monkeypatch.setattr(bd, "mysql_cambiar", cambiar)
    monkeypatch.setattr(bd, "mysql_comprobar", comprobar)
    monkeypatch.setattr(bd, "propagar_formatos", propagar)
    monkeypatch.setattr(bd.subprocess, "run", lambda *a, **k: pytest.fail("no se usa git checkout para deshacer"))
    estado["sops"] = sops
    return estado


def _rotar():
    return bd.rotar_mysql(types.SimpleNamespace(rol="moodle", aplicar=True))


def test_si_todo_va_bien_dice_rotado_y_sale_con_0(mysql, capsys):
    assert _rotar() == 0
    salida = capsys.readouterr().out
    assert "Rotado." in salida and "Falló" not in salida
    assert mysql["base"] == NUEVA and mysql["destinos"] == NUEVA
    assert mysql["sops"].read_bytes() == b"cifrado-con-" + NUEVA.encode()
    assert VIEJA not in salida and NUEVA not in salida, "ningún valor por pantalla"


def test_si_falla_un_destino_no_dice_rotado_y_lo_devuelve_todo(mysql, capsys):
    mysql["fallan"] = ["CT128 /var/www/config.php"]
    assert _rotar() == 1
    salida = capsys.readouterr().out
    assert "Rotado." not in salida and "Falló (destinos con formato)" in salida
    assert "Fallo al escribir CT128 /var/www/config.php" in salida
    assert mysql["base"] == VIEJA, "la base vuelve a la anterior"
    assert mysql["sops"].read_bytes() == b"cifrado-de-antes\n", "el vault vuelve a sus bytes de antes"
    assert mysql["propagados"] == [NUEVA, VIEJA] and mysql["destinos"] == VIEJA


def test_si_no_conecta_con_la_nueva_lo_devuelve_todo(mysql, capsys):
    mysql["conecta_nueva"] = False
    assert _rotar() == 1
    salida = capsys.readouterr().out
    assert "Falló (conexión)" in salida and "Rotado." not in salida
    assert mysql["base"] == VIEJA and mysql["sops"].read_bytes() == b"cifrado-de-antes\n"


def test_si_el_servidor_no_cambia_el_vault_vuelve_a_sus_bytes(mysql, capsys):
    mysql["cambiar_ok"] = False
    assert _rotar() == 1
    assert mysql["sops"].read_bytes() == b"cifrado-de-antes\n"
    assert mysql["propagados"] == [], "no se escribe en ningún destino"
    assert "Nada ha cambiado" in capsys.readouterr().out


def test_si_no_se_puede_devolver_la_anterior_no_se_toca_nada_mas(mysql, capsys, monkeypatch):
    mysql["fallan"] = ["CT128 /var/www/config.php"]
    llamadas = []

    def cambiar(ct, rol, host, clave):
        llamadas.append(clave)
        if clave == NUEVA:
            mysql["base"] = NUEVA           # 0.9.10: si falla la vuelta, se le pregunta a la base cuál tiene
        return clave == NUEVA

    monkeypatch.setattr(bd, "mysql_cambiar", cambiar)
    assert _rotar() == 1
    salida = capsys.readouterr().out
    assert "NO SE PUDO devolver la contraseña anterior a MariaDB" in salida
    assert llamadas == [NUEVA, VIEJA]
    assert mysql["sops"].read_bytes() == b"cifrado-con-" + NUEVA.encode(), "el vault cuadra con el servidor"


def test_el_ensayo_no_toca_nada(mysql, capsys):
    assert bd.rotar_mysql(types.SimpleNamespace(rol="moodle", aplicar=False)) == 0
    assert mysql["cambios"] == [] and mysql["sops"].read_bytes() == b"cifrado-de-antes\n"
