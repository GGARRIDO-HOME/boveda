"""031-nodo (N-C2): ningún componente de la ruta DADA puede ser un enlace, aunque el destino quede dentro de la raíz.

Antes, `comprobar_fichero_nodo` solo miraba los componentes de la ruta RESUELTA, y un enlace intermedio que apuntaba a
otro sitio dentro de una raíz pasaba. Aquí se prueba la función directamente, con el disco de prueba: no hace falta
`configurar`. Los modos de los directorios se fijan a 0755 (la umask de quien corre las pruebas puede dejarlos 0775).
"""
import os

import pytest

from boveda.conectores import orden_forzada as of


def _raiz(tmp_path):
    r = tmp_path / "raiz"
    (r / "real").mkdir(parents=True)
    for d in (r, r / "real"):
        os.chmod(d, 0o755)
    fichero = r / "real" / "x"
    fichero.write_bytes(b"contenido\n")
    os.chmod(fichero, 0o644)
    return r, fichero


def test_ruta_normal_dentro_de_la_raiz_pasa(tmp_path):
    r, fichero = _raiz(tmp_path)
    of.comprobar_fichero_nodo(str(fichero), [str(r)])          # no lanza


def test_enlace_intermedio_dentro_de_la_raiz_se_rechaza(tmp_path):
    # El caso de N-C2: `enlace` apunta a `real`, dentro de la misma raíz. La ruta resuelta cae dentro de la raíz, así
    # que la versión anterior lo aceptaba. Ahora un componente de la ruta dada es un enlace, y se niega.
    r, _ = _raiz(tmp_path)
    (r / "enlace").symlink_to(r / "real")
    with pytest.raises(of.Parada) as e:
        of.comprobar_fichero_nodo(str(r / "enlace" / "x"), [str(r)])
    assert e.value.codigo == of.RECHAZO
    assert "enlace" in str(e.value)


def test_enlace_en_el_ultimo_componente_se_rechaza(tmp_path):
    r, fichero = _raiz(tmp_path)
    (r / "otro").symlink_to(fichero)
    with pytest.raises(of.Parada) as e:
        of.comprobar_fichero_nodo(str(r / "otro"), [str(r)])
    assert e.value.codigo == of.RECHAZO


def test_enlace_que_sale_de_la_raiz_se_rechaza(tmp_path):
    r, _ = _raiz(tmp_path)
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "x").write_bytes(b"x\n")
    (r / "d").symlink_to(fuera)
    with pytest.raises(of.Parada) as e:
        of.comprobar_fichero_nodo(str(r / "d" / "x"), [str(r)])
    assert e.value.codigo == of.RECHAZO


def test_fichero_nuevo_en_directorio_real_pasa(tmp_path):
    # El último componente puede no existir (escritura nueva): sus padres ya se comprobaron.
    r, _ = _raiz(tmp_path)
    of.comprobar_fichero_nodo(str(r / "real" / "nuevo"), [str(r)])


def test_la_ruta_no_se_resuelve_con_realpath_para_saltarse_el_bucle(tmp_path, monkeypatch):
    # Si `realpath` dijera otra cosa, la comprobación no debe depender de ello: el bucle mira la ruta dada.
    r, _ = _raiz(tmp_path)
    (r / "enlace").symlink_to(r / "real")
    monkeypatch.setattr(of.os.path, "realpath", lambda p: str(r / "real" / "x"))
    with pytest.raises(of.Parada):
        of.comprobar_fichero_nodo(str(r / "enlace" / "x"), [str(r)])


def test_fichero_fuera_de_las_raices_sin_enlaces_se_rechaza(tmp_path):
    # Sin ningún enlace: la ruta es la resuelta, y aun así sale de las raíces del nodo. Lo cubre la comprobación de
    # raíces, que no depende de los enlaces (la configuración ya lo impide, pero aquí no se confía solo en ella).
    r, _ = _raiz(tmp_path)
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    os.chmod(fuera, 0o755)
    (fuera / "x").write_bytes(b"x\n")
    os.chmod(fuera / "x", 0o644)
    with pytest.raises(of.Parada) as e:
        of.comprobar_fichero_nodo(str(fuera / "x"), [str(r)])
    assert e.value.codigo == of.RECHAZO
    assert "raíces" in str(e.value)


def test_lista_negra_en_el_nodo_se_niega_aunque_la_raiz_la_contenga():
    # /etc/default es de la lista negra del nodo (N-C4). Con /etc como raíz, la raíz sola no basta para tocarlo.
    with pytest.raises(of.Parada) as e:
        of.comprobar_fichero_nodo("/etc/default/x", ["/etc"])
    assert e.value.codigo == of.RECHAZO
    assert "bloqueada" in str(e.value)
