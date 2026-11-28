"""Entregas de contraseña en /dev/shm (derivada): ni destruir ni leer siguen enlaces, ni tocan un
fichero de otra cuenta, y la creación es exclusiva y 0600 (paso 8, arreglo 3)."""
import os
import pathlib
import stat

import pytest

from boveda.motor.rotacion import derivada as der
from boveda.motor.rotacion import derivada_web as dw


@pytest.fixture
def carpeta(tmp_path):
    c = tmp_path / "shm"
    c.mkdir(mode=0o700)
    return c


def test_crear_entrega_es_0600_y_no_pisa_una_existente(carpeta, monkeypatch):
    ruta = der.crear_entrega(carpeta, "ClaveNueva12345abc")
    assert stat.S_IMODE(os.stat(ruta).st_mode) == 0o600
    assert pathlib.Path(ruta).read_text() == "ClaveNueva12345abc\n"
    # El nombre aleatorio choca con uno existente: O_EXCL falla, no sobrescribe.
    monkeypatch.setattr(der.secrets, "token_hex", lambda n: "a" * (2 * n))
    der.crear_entrega(carpeta, "uno")
    with pytest.raises(FileExistsError):
        der.crear_entrega(carpeta, "otro")
    assert pathlib.Path(carpeta / ("boveda-" + "a" * 12)).read_text() == "uno\n"


def test_destruir_no_sigue_un_enlace_y_no_toca_el_objetivo(carpeta, tmp_path):
    objetivo = tmp_path / "secreto_ajeno"
    objetivo.write_text("NO TOCAR\n")
    enlace = carpeta / "boveda-000000000001"
    enlace.symlink_to(objetivo)
    assert der.destruir(str(enlace)) is False
    assert objetivo.read_text() == "NO TOCAR\n"
    assert enlace.is_symlink()                       # no se borra lo que no es nuestro


def test_leer_entrega_no_sigue_un_enlace(carpeta, tmp_path):
    objetivo = tmp_path / "clave_ajena"
    objetivo.write_text("filtrada\n")
    enlace = carpeta / "boveda-000000000002"
    enlace.symlink_to(objetivo)
    with pytest.raises(der.ErrorDerivada):
        der.leer_entrega(str(enlace))
    assert objetivo.read_text() == "filtrada\n"


def test_destruir_no_toca_un_fichero_de_otra_cuenta(carpeta, monkeypatch):
    ruta = der.crear_entrega(carpeta, "ClaveDeOtro123456")
    monkeypatch.setattr(der.os, "geteuid", lambda: os.getuid() + 1)   # el dueño no es esta cuenta
    assert der.destruir(ruta) is False
    assert pathlib.Path(ruta).read_text() == "ClaveDeOtro123456\n"


def test_destruir_se_niega_si_el_fichero_cambio_entre_lstat_y_open(carpeta, monkeypatch):
    victima = der.crear_entrega(carpeta, "ClaveDeLaVictima98765")
    otro = carpeta / "otro"
    otro.write_text("x")
    # Simula la carrera: se mira `otro`, pero se abre `victima`. El dispositivo e inodo no cuadran.
    monkeypatch.setattr(der, "_propia", lambda ruta: os.lstat(otro))
    with pytest.raises(der.ErrorDerivada):
        der._abrir_propia(victima, os.O_WRONLY, os.lstat(otro))
    assert pathlib.Path(victima).read_text() == "ClaveDeLaVictima98765\n"


def test_destruir_sobrescribe_y_borra_una_entrega_propia(carpeta):
    ruta = der.crear_entrega(carpeta, "ClaveParaBorrar1234")
    with open(ruta, "rb") as f:
        assert f.read().startswith(b"ClaveParaBorrar")
    assert der.destruir(ruta) is True
    assert not os.path.exists(ruta)
    assert der.destruir(ruta) is True                # ya no hay nada: no es un error


def test_abrir_usa_o_nofollow(carpeta, monkeypatch):
    ruta = der.crear_entrega(carpeta, "ClaveConFlags1234567")
    vistos = []
    real = os.open

    def espiar(p, flags, *a, **kw):
        vistos.append(flags)
        return real(p, flags, *a, **kw)
    monkeypatch.setattr(der.os, "open", espiar)
    der.leer_entrega(ruta)
    assert vistos and all(f & os.O_NOFOLLOW for f in vistos)


def test_aplicar_no_lee_una_entrega_que_es_un_enlace(carpeta, tmp_path, monkeypatch):
    monkeypatch.setenv("BOVEDA_ENTREGA", str(carpeta))
    objetivo = tmp_path / "clave_ajena"
    objetivo.write_text("filtrada\n")
    enlace = carpeta / "boveda-000000000003"
    enlace.symlink_to(objetivo)
    with pytest.raises(dw.Fallo, match="fichero regular|no se pudo abrir"):
        dw.aplicar("nombre_cualquiera", str(enlace))
    assert objetivo.read_text() == "filtrada\n"
