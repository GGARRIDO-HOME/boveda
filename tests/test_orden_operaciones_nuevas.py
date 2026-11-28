"""Pruebas de las operaciones nuevas de la orden forzada (paso 10.9): el estado de contenedores, la prueba
funcional, el cerrojo del desplegador, el dueño y el sello de las escrituras, y las copias para leer.

Igual que `test_orden_forzada.py`: el envoltorio se ejecuta como proceso, con binarios falsos (tests/orden_fakes)
y sin tocar ningún nodo. El cerrojo va a una ruta de la configuración del juguete, nunca a /run/lock.
Entradas hostiles: argumentos de más, nombres fuera de la lista, valores con comillas, `$`, espacios y saltos.
"""
import grp
import hashlib
import os
import pathlib
import pwd
import sys

import pytest

from orden_fakes import Banco
from boveda.conectores import orden_forzada as of

PY = sys.executable

DOCKER_OPERACIONES = f"""#!{PY}
import sys
a = sys.argv[1:]
if a[:2] == ["ps", "-a"]:
    print("app\\tUp 3 minutes (healthy)")
    sys.exit(0)
if a[:1] == ["ps"] and "-q" in a:
    print("abc123")
    sys.exit(0)
if a[:1] == ["inspect"]:
    print("/app 2")
    sys.exit(0)
sys.exit(1)
"""

CURL = f"""#!{PY}
import sys
print("200")
sys.exit(0)
"""


@pytest.fixture
def banco(tmp_path):
    b = Banco(tmp_path)
    b.cfg["cerrojo"] = b.p("run/cerrojo")
    (b.raiz / "run").mkdir()
    b.escribir_config()
    return b


def _binario(banco, nombre, cuerpo):
    f = banco.bin / nombre
    f.write_text(cuerpo)
    f.chmod(0o755)


def rechazada(banco, linea, entrada=None):
    rc, out, err = banco.orden(linea, entrada)
    assert rc == of.RECHAZO, (linea, rc, err)
    return err


def _usuario_y_grupo():
    return pwd.getpwuid(os.getuid()).pw_name, grp.getgrgid(os.getgid()).gr_name


# ── contenedores (el estado del healthcheck) ───────────────────────────────

def test_contenedores_da_los_estados_y_los_reinicios(banco):
    _binario(banco, "docker", DOCKER_OPERACIONES)
    rc, out, err = banco.orden("contenedores 201")
    assert rc == 0, err
    assert out.decode().split("\n") == ["DOCKER", "app\tUp 3 minutes (healthy)", "--REINICIOS--", "/app 2", ""]


def test_contenedores_sin_docker_lo_dice(tmp_path):
    """El guion usa `command -v docker`: con un PATH sin docker, dice SIN_DOCKER y no hace nada más.
    Se ejecuta el guion directamente, para que no dependa de si este equipo tiene docker."""
    import subprocess
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    r = subprocess.run(["/bin/sh", "-c", of.GUION_CONTENEDORES], env={"PATH": str(vacio)},
                       capture_output=True)
    assert r.returncode == 0 and r.stdout == b"SIN_DOCKER\n"


def test_contenedores_no_admite_argumentos_de_sobra(banco):
    rechazada(banco, "contenedores 201 extra")


def test_contenedores_no_va_al_nodo(banco):
    rechazada(banco, "contenedores nodo")


# ── prueba funcional: solo HTTP en loopback, desde dentro del CT ────────────

def test_prueba_http_en_loopback_devuelve_el_codigo(banco):
    _binario(banco, "curl", CURL)
    rc, out, err = banco.orden("prueba_http 201 http://127.0.0.1:8080/health 5")
    assert rc == 0, err
    assert out.strip() == b"200"


@pytest.mark.parametrize("url", [
    "http://10.0.0.5/health",            # fuera de loopback
    "https://127.0.0.1/health",          # no es http
    "http://127.0.0.1/a;id",             # un punto y coma
    "http://127.0.0.1/$(id)",            # una sustitución
    "http://127.0.0.1/a b",              # un espacio
    "http://127.0.0.1/a'b",              # una comilla
    "http://evil.example/health",        # otro host
])
def test_prueba_http_con_url_hostil_se_rechaza(banco, url):
    _binario(banco, "curl", CURL)
    rechazada(banco, f"prueba_http 201 {url} 5")
    assert banco.ejecutado() == [], "una orden rechazada no puede ejecutar nada"


@pytest.mark.parametrize("segundos", ["0", "100", "-1", "5s"])
def test_prueba_http_con_tiempo_fuera_de_rango_se_rechaza(banco, segundos):
    rechazada(banco, f"prueba_http 201 http://127.0.0.1/health {segundos}")


def test_escribir_con_huella_del_ct_que_no_es_la_del_contenido_da_6(banco):
    """Mentir con el formato bueno tampoco pasa: la huella tiene que ser la del contenido que se envió."""
    banco.fijar(mentir_formato=True)
    ruta = pathlib.Path(banco.p("opt/app/.env"))
    rc, _, _ = banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")
    assert rc == of.COMPROBACION


# ── cerrojo del desplegador (en el nodo) ───────────────────────────────────

def test_cerrojo_toma_una_vez_el_segundo_da_ocupado_y_se_suelta(banco):
    ruta = pathlib.Path(banco.p("run/cerrojo"))
    rc, _, err = banco.orden("cerrojo_tomar nodo 1234@host:99")
    assert rc == 0, err
    assert ruta.read_text() == "1234@host:99\n"
    rc, _, _ = banco.orden("cerrojo_tomar nodo 5678@otro:1")
    assert rc == of.OCUPADO
    assert ruta.read_text() == "1234@host:99\n", "el segundo no puede pisar el cerrojo"
    rc, out, _ = banco.orden("cerrojo_leer nodo")
    assert rc == 0 and out == b"13\n1234@host:99\n"          # el tamaño en bytes, y luego el contenido
    rc, _, _ = banco.orden("cerrojo_soltar nodo 5678@otro:1")
    assert rc == of.OCUPADO and ruta.exists(), "soltar el cerrojo de otro no se puede"
    rc, _, _ = banco.orden("cerrojo_soltar nodo 1234@host:99")
    assert rc == 0 and not ruta.exists()


def test_cerrojo_de_cero_bytes_se_lee_como_cero(banco):
    ruta = pathlib.Path(banco.p("run/cerrojo"))
    ruta.write_bytes(b"")
    rc, out, _ = banco.orden("cerrojo_leer nodo")
    assert rc == 0 and out == b"0\n"


@pytest.mark.parametrize("linea", [
    "cerrojo_tomar nodo 'pid 1'", "cerrojo_tomar nodo a$b", "cerrojo_tomar nodo x;y", "cerrojo_tomar nodo a'b",
    "cerrojo_tomar nodo x/y",
])
def test_cerrojo_quien_hostil_se_rechaza(banco, linea):
    rechazada(banco, linea)
    assert not pathlib.Path(banco.p("run/cerrojo")).exists()


def test_cerrojo_solo_va_al_nodo(banco):
    rechazada(banco, "cerrojo_tomar 201 x@y:1")
    rechazada(banco, "cerrojo_leer 201")


def test_la_ruta_del_cerrojo_la_pone_la_configuracion_no_la_orden(banco):
    """La orden no trae ninguna ruta de cerrojo: va a la de la configuración del nodo."""
    rc, _, _ = banco.orden("cerrojo_tomar nodo 1@x:1")
    assert rc == 0 and pathlib.Path(banco.p("run/cerrojo")).exists()


# ── dueño y sello de las escrituras ────────────────────────────────────────

def test_dueno_que_la_configuracion_no_dice_se_rechaza(banco):
    ruta = banco.p("opt/app/.env")
    rechazada(banco, f"escribir 201 {ruta} 0600 nuevo nobody 20260101-010101", entrada=b"A=1\n")
    assert not pathlib.Path(ruta).exists()


def test_dueno_de_la_configuracion_se_exige_y_se_confirma(banco):
    usuario, grupo = _usuario_y_grupo()
    ruta = banco.p("opt/app/.env")
    banco.cfg["cts"]["201"]["ficheros"][ruta] = f"0600 {usuario}:{grupo}"
    banco.escribir_config()
    rechazada(banco, f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")
    rc, out, err = banco.orden(f"escribir 201 {ruta} 0600 nuevo {usuario}:{grupo} 20260101-010101", entrada=b"A=1\n")
    assert rc == 0, err
    assert out.decode().split()[2:] == ["600", f"{usuario}:{grupo}"]


def test_sello_hostil_se_rechaza(banco):
    ruta = banco.p("opt/app/.env")
    rechazada(banco, f"escribir 201 {ruta} 0600 nuevo - ../../x", entrada=b"A=1\n")
    rechazada(banco, f"escribir 201 {ruta} 0600 nuevo - 2026-01-01", entrada=b"A=1\n")
    assert not pathlib.Path(ruta).exists()


def test_el_sello_pone_el_nombre_de_la_copia(banco):
    ruta = pathlib.Path(banco.p("opt/app/.env"))
    ruta.write_bytes(b"VIEJO=1\n")
    previo = hashlib.sha256(b"VIEJO=1\n").hexdigest()
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {previo} - 20260102-030405", entrada=b"NUEVO=2\n")
    assert rc == 0, err
    copia = pathlib.Path(f"{ruta}.bak-20260102-030405")
    assert copia.read_bytes() == b"VIEJO=1\n"
    assert oct(copia.stat().st_mode & 0o777) == "0o600"


def test_modo_guion_deja_el_modo_como_estaba(banco):
    ruta = pathlib.Path(banco.p("opt/app/.env"))
    ruta.write_bytes(b"A=1\n")
    ruta.chmod(0o644)
    banco.cfg["cts"]["201"]["ficheros"][str(ruta)] = "-"
    banco.escribir_config()
    previo = hashlib.sha256(b"A=1\n").hexdigest()
    rc, out, err = banco.orden(f"escribir 201 {ruta} - {previo} - 20260101-010101", entrada=b"A=2\n")
    assert rc == 0, err
    assert oct(ruta.stat().st_mode & 0o777) == "0o644" and out.decode().split()[2] == "644"


def test_modo_guion_se_acepta_aunque_la_lista_fije_el_modo(banco):
    """Un formato parcial (env_linea) manda «-»: no cambia el modo, y la lista puede fijarlo (0600)."""
    ruta = banco.p("opt/app/.env")
    rc, out, err = banco.orden(f"escribir 201 {ruta} - nuevo - 20260101-010101", entrada=b"A=1\n")
    assert rc == 0, err
    assert pathlib.Path(ruta).read_bytes() == b"A=1\n"


def test_modo_guion_no_salta_el_modo_que_pide_la_lista_con_otro_modo(banco):
    """«-» acepta cualquier modo de la lista, pero un modo concreto distinto sigue rechazado."""
    ruta = banco.p("opt/app/.env")
    rechazada(banco, f"escribir 201 {ruta} 0640 nuevo - 20260101-010101", entrada=b"A=1\n")


# ── copias: se leen solo si la ruta base está en la lista ──────────────────

def test_leer_una_copia_de_una_ruta_permitida(banco):
    ruta = pathlib.Path(banco.p("opt/app/.env"))
    copia = pathlib.Path(f"{ruta}.bak-20260101-010101")
    copia.write_bytes(b"DE_ENTONCES=1\n")
    rc, out, err = banco.orden(f"leer 201 {copia}")
    assert rc == 0, err
    assert out == b"DE_ENTONCES=1\n"


@pytest.mark.parametrize("sufijo", [".bak-x", ".bak-20260101-010101x", ".bak-20260101-010101/y", ".bak-2026"])
def test_leer_una_copia_con_sufijo_raro_se_rechaza(banco, sufijo):
    ruta = banco.p("opt/app/.env")
    rechazada(banco, f"leer 201 {ruta}{sufijo}")


def test_leer_una_copia_de_una_ruta_no_permitida_se_rechaza(banco):
    rechazada(banco, f"leer 201 {banco.p('root/secrets/otro')}.bak-20260101-010101")


def test_escribir_no_admite_una_copia_como_destino(banco):
    ruta = banco.p("opt/app/.env.bak-20260101-010101")
    rechazada(banco, f"escribir 201 {ruta} 0600 nuevo - 20260101-020202", entrada=b"A=1\n")


# ── el nodo: el mapa de postfix lo dice la configuración ───────────────────

def test_postfix_recargar_con_otro_mapa_se_rechaza(banco):
    rechazada(banco, "postfix_recargar nodo /etc/otro/sasl_passwd")
    assert banco.ejecutado() == []


def test_postfix_recargar_con_el_mapa_de_la_configuracion(banco):
    rc, _, err = banco.orden(f"postfix_recargar nodo {banco.p('etc/postfix/sasl_passwd')}")
    assert rc == 0, err
