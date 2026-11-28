"""030-nodo2 (N4): cada operación sobre un fichero del nodo mira el disco de AHORA.

La configuración se firma y se instala con `configurar` (la fixture `nodo` de test_configuracion_firmada.py); DESPUÉS
se cambia el disco (un enlace, un directorio convertido en enlace, un componente de otro dueño) y la operación tiene
que negarse ANTES de lanzar ningún guion. La comprobación cubre `leer` y `escribir` sobre el nodo.
"""
import hashlib
import io
import os
import pathlib
import stat

import pytest

from boveda.conectores import orden_forzada as of
from test_configuracion_firmada import NODO, enviar, nodo, texto  # noqa: F401  (fixture `nodo`)

SELLO = "20260101-000000"


def modos_de_prueba(n):
    """La umask de quien corre las pruebas (0002 aquí) deja los directorios 0775: escribibles por grupo. En un nodo
    real son de root y 0755. Se fijan los de la raíz de prueba para que la comprobación vea lo que vería en producción."""
    for d in [n["tmp"] / "r", n["tmp"] / "r" / "d", n["tmp"] / "fuera"]:
        if d.is_dir() and not d.is_symlink():
            os.chmod(d, 0o755)


def configurar(n, serie, nodo_ficheros):
    modos_de_prueba(n)
    contenido = texto({"version": 1, "serie": serie, "nodo": NODO, "registro": str(n["registro"]), "cts": {},
                       "nodo_ficheros": nodo_ficheros})
    rc, _, err = enviar(n, contenido)
    assert rc == of.OK, err


def escribir(n, ruta, contenido: bytes, previo="nuevo", modo="0600"):
    huella = hashlib.sha256(contenido).hexdigest()
    linea = f"escribir nodo {ruta} {modo} {previo} - {SELLO} {huella}"
    err = io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": linea}, stdin=io.BytesIO(contenido), stdout=io.BytesIO(),
                 stderr=err, argv=[str(n["cfg"])])
    return rc, err.getvalue()


def leer(n, ruta):
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": f"leer nodo {ruta}"}, stdin=io.BytesIO(b""), stdout=out,
                 stderr=err, argv=[str(n["cfg"])])
    return rc, out.getvalue(), err.getvalue()


def test_control_escritura_normal_tras_configurar(nodo):  # noqa: F811
    r = nodo["tmp"] / "r"
    fichero = r / "x"
    configurar(nodo, 5, {str(fichero): "0600"})
    rc, err = escribir(nodo, fichero, b"contenido\n")
    assert rc == of.OK, err
    assert fichero.read_bytes() == b"contenido\n"


def test_enlace_creado_despues_de_configurar_no_lleva_la_escritura_fuera(nodo):  # noqa: F811
    r = nodo["tmp"] / "r"
    fuera = nodo["tmp"] / "fuera"
    secreto = fuera / "secreto"
    secreto.write_bytes(b"original\n")
    fichero = r / "x"
    configurar(nodo, 5, {str(fichero): "0600"})
    fichero.symlink_to(secreto)                       # ← DESPUÉS de configurar
    rc, _ = escribir(nodo, fichero, b"pirata\n", previo="nuevo")
    assert rc == of.RECHAZO
    assert secreto.read_bytes() == b"original\n"


def test_directorio_convertido_en_enlace_no_crea_ficheros_fuera(nodo):  # noqa: F811
    # El caso que el guion solo no vería: el padre del fichero, no el fichero, es el enlace que sale de la raíz.
    r = nodo["tmp"] / "r"
    fuera = nodo["tmp"] / "fuera"
    (r / "d").mkdir()
    configurar(nodo, 5, {str(r / "d" / "x"): "0600"})
    (r / "d").rmdir()
    (r / "d").symlink_to(fuera, target_is_directory=True)     # ← DESPUÉS de configurar
    rc, _ = escribir(nodo, r / "d" / "x", b"pirata\n", previo="nuevo")
    assert rc == of.RECHAZO
    assert not (fuera / "x").exists()


def test_leer_tambien_se_comprueba_en_el_nodo(nodo):  # noqa: F811
    r = nodo["tmp"] / "r"
    fuera = nodo["tmp"] / "fuera"
    secreto = fuera / "secreto"
    secreto.write_bytes(b"no se lee\n")
    os.chmod(secreto, 0o600)          # de root: que solo la contención pueda negarlo, no la comprobación de componentes
    fichero = r / "x"
    configurar(nodo, 5, {str(fichero): "0600"})
    fichero.symlink_to(secreto)
    rc, salida, _ = leer(nodo, fichero)
    assert rc == of.RECHAZO and salida == b""


def test_enlace_a_zona_bloqueada_despues_de_configurar_se_niega_al_leer(nodo):  # noqa: F811
    # La RUTA RESUELTA cae en la lista negra del nodo (/etc/passwd): se niega aunque la raíz la contenga por nombre.
    r = nodo["tmp"] / "r"
    fichero = r / "x"
    configurar(nodo, 5, {str(fichero): "0600"})
    fichero.symlink_to("/etc/passwd")
    rc, salida, _ = leer(nodo, fichero)
    assert rc == of.RECHAZO and salida == b""


def test_componente_de_otro_dueno_se_rechaza(nodo):  # noqa: F811
    # La comprobación de dueño, directamente: en producción `duenos` es {0}. Aquí el dueño es el usuario de pruebas.
    r = nodo["tmp"] / "r"
    modos_de_prueba(nodo)
    fichero = r / "x"
    fichero.write_bytes(b"x")
    os.chmod(fichero, 0o644)
    with pytest.raises(of.Parada) as e:
        of.comprobar_fichero_nodo(str(fichero), [str(r)], duenos={0})
    assert e.value.codigo == of.RECHAZO
    # Control: con el dueño que corre las pruebas, pasa.
    of.comprobar_fichero_nodo(str(fichero), [str(r)])


def test_componente_escribible_por_otros_se_rechaza_salvo_sticky(nodo):  # noqa: F811
    r = nodo["tmp"] / "r"
    modos_de_prueba(nodo)
    (r / "g").mkdir()
    (r / "g" / "x").write_bytes(b"x")
    os.chmod(r / "g" / "x", 0o644)
    os.chmod(r / "g", 0o777)
    with pytest.raises(of.Parada):
        of.comprobar_fichero_nodo(str(r / "g" / "x"), [str(r)])
    os.chmod(r / "g", 0o1777)       # sticky (como /tmp): quien no es dueño no borra ni renombra lo ajeno
    of.comprobar_fichero_nodo(str(r / "g" / "x"), [str(r)])
    assert stat.S_ISDIR(os.stat(r / "g").st_mode)


def test_sin_raices_del_nodo_no_se_toca_ningun_fichero():
    with pytest.raises(of.Parada) as e:
        of.comprobar_fichero_nodo("/opt/x", [])
    assert e.value.codigo == of.RECHAZO


def test_la_comprobacion_va_antes_de_lanzar_el_guion(nodo, monkeypatch):  # noqa: F811
    # Con un enlace fuera, no se llega a `_correr`: ni `sh` ni el guion se lanzan.
    r = nodo["tmp"] / "r"
    fuera = nodo["tmp"] / "fuera"
    (fuera / "y").write_bytes(b"y\n")
    fichero = r / "y"
    configurar(nodo, 5, {str(fichero): "0600"})
    fichero.symlink_to(fuera / "y")
    lanzados = []
    monkeypatch.setattr(of, "_correr", lambda *a, **k: lanzados.append(a) or (0, b""))
    rc, _ = escribir(nodo, fichero, b"z\n")
    assert rc == of.RECHAZO and lanzados == []
    assert pathlib.Path(fuera / "y").read_bytes() == b"y\n"


def test_permisos_niega_una_ruta_bloqueada_aunque_la_configuracion_la_liste():
    # `comprobar_limites` ya la negaría al configurar; aquí la configuración se da por buena a propósito, para probar
    # la segunda barrera de `_permiso_fichero` (la lista negra también al operar, no solo al cargar).
    cfg = {"version": 1, "serie": 1, "nodo": NODO, "cts": {}, "nodo_ficheros": {"/etc/passwd": "0600"}}
    with pytest.raises(of.Parada) as e:
        of.permisos(cfg, "escribir", ["nodo", "/etc/passwd", "0600", "nuevo", "-", SELLO, "0" * 64])
    assert e.value.codigo == of.RECHAZO


def test_enlace_a_zona_bloqueada_se_niega_aunque_la_raiz_la_contenga(tmp_path):
    # La contención pasa (la ruta resuelta cae bajo una raíz que, a propósito, la contiene: /etc), y solo la lista
    # negra por ruta RESUELTA puede negarla. `comprobar_fichero_nodo` recibe la lista de raíces directamente.
    raiz = tmp_path / "r"
    raiz.mkdir()
    os.chmod(raiz, 0o755)
    enlace = raiz / "x"
    enlace.symlink_to("/etc/passwd")
    with pytest.raises(of.Parada) as e:
        of.comprobar_fichero_nodo(str(enlace), [str(raiz), "/etc"])
    assert e.value.codigo == of.RECHAZO
