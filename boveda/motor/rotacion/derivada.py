"""Secretos `derivada` con su herramienta: apr1 y bcrypt para basicAuth/htpasswd.

POR QUÉ EXISTE (paso 3d-ii del plan de la bóveda completa, 2026-11-14): un secreto
`derivada` no es una cadena libre. Lo que se guarda en el vault y en el destino es un
HASH, y la persona que lo usa necesita la contraseña EN CLARO. Generar 32 caracteres
al azar y meterlos como valor deja el servicio sin acceso (lo dice el propio mapa).
El 2026-11-12 el hash apr1 de la contraseña de admin de Traefik salió en la salida de
una sesión; apr1 es MD5 iterado y cae con un diccionario, así que el modelo nuevo es
bcrypt, y la herramienta lo hace bien a la primera.

LOS TRES CUIDADOS, cada uno con su motivo:

  · La contraseña en claro NUNCA va en argv, ni por pantalla, ni a un registro. apr1
    se calcula con `openssl passwd -stdin` (la contraseña entra por stdin); bcrypt, en
    proceso. El diario solo recibe la huella del hash.
  · La contraseña se ENTREGA antes de cambiar nada en el servidor. Se escribe en un
    fichero 0600 en /dev/shm, se da la ruta a la persona, y la rotación solo sigue si
    la persona confirma que la tiene. Si cancela o no hay respuesta, no cambia nada.
    Al acabar (confirmado o no) el fichero se destruye: se sobrescribe con ceros y se borra,
    siempre por descriptor y sin seguir enlaces (ver `destruir`).
  · El hash se VERIFICA contra su contraseña antes de escribirlo: un hash mal hecho
    dejaría a la persona sin acceso sin que nada lo avisara.
"""
from __future__ import annotations

import contextlib
import os
import pathlib
import re
import secrets
import stat
import string
import subprocess

HERRAMIENTAS = ("apr1", "bcrypt")
USUARIO_OK = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
SAL_APR1 = string.ascii_letters + string.digits + "./"
ALFABETO = string.ascii_letters + string.digits
LONGITUD = 32


class ErrorDerivada(Exception):
    pass


def generar_claro(longitud: int = LONGITUD) -> str:
    """La contraseña en claro. Solo alfanuméricos: va en un `user:pass` de basicAuth."""
    return "".join(secrets.choice(ALFABETO) for _ in range(longitud))


def hash_apr1(claro: str, sal: str | None = None) -> str:
    sal = sal or "".join(secrets.choice(SAL_APR1) for _ in range(8))
    r = subprocess.run(["openssl", "passwd", "-apr1", "-salt", sal, "-stdin"],
                       input=claro, capture_output=True, text=True, timeout=30)
    salida = r.stdout.strip()
    if r.returncode != 0 or not salida.startswith("$apr1$"):
        raise ErrorDerivada("openssl no generó el hash apr1")
    return salida


def hash_bcrypt(claro: str) -> str:
    import bcrypt
    # `$2y$` es el prefijo de htpasswd, el que espera cualquier lector (Traefik incluido).
    return "$2y$" + bcrypt.hashpw(claro.encode(), bcrypt.gensalt(12)).decode()[4:]


def hash_de(herramienta: str, claro: str) -> str:
    if herramienta == "apr1":
        return hash_apr1(claro)
    if herramienta == "bcrypt":
        return hash_bcrypt(claro)
    raise ErrorDerivada(f"herramienta desconocida: {herramienta!r}")


def comprobar(herramienta: str, claro: str, hash_: str) -> bool:
    """¿Este hash es de esta contraseña? Antes de escribir nada."""
    if herramienta == "bcrypt":
        import bcrypt
        try:
            return bcrypt.checkpw(claro.encode(), hash_.encode())
        except ValueError:          # un hash mal formado no comprueba nada
            return False
    if herramienta == "apr1":
        m = re.match(r"^\$apr1\$([^$]+)\$", hash_)
        return bool(m) and hash_apr1(claro, m.group(1)) == hash_
    raise ErrorDerivada(f"herramienta desconocida: {herramienta!r}")


def linea_htpasswd(herramienta: str, usuario: str, claro: str) -> str:
    """Lo que se guarda en el vault: `usuario:hash`, la línea de htpasswd. Lanza si el
    hash no comprueba la contraseña (no se escribe un hash que no sirve)."""
    if not USUARIO_OK.match(usuario):
        raise ErrorDerivada(f"usuario no válido: {usuario!r}")
    h = hash_de(herramienta, claro)
    if not comprobar(herramienta, claro, h):
        raise ErrorDerivada("el hash recién hecho no comprueba la contraseña: no se escribe nada")
    return f"{usuario}:{h}"


def carpeta_entrega() -> pathlib.Path:
    """/dev/shm (memoria, no disco) salvo BOVEDA_ENTREGA, que solo usan las pruebas."""
    return pathlib.Path(os.environ.get("BOVEDA_ENTREGA", "/dev/shm"))


def _propia(ruta: str) -> os.stat_result | None:
    """lstat de una entrega. None si no existe. Un enlace, otro tipo de fichero o de otra cuenta
    NO se toca: /dev/shm lo escribe cualquier usuario (sticky, pero un enlace ajeno no se puede
    seguir ni sobrescribir). Nunca se abre por nombre: quien llame usa `_abrir_propia`."""
    try:
        st = os.lstat(ruta)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.geteuid():
        raise ErrorDerivada("la entrega no es un fichero regular de esta cuenta: no se toca")
    return st


def _abrir_propia(ruta: str, modo: int, st: os.stat_result) -> int:
    """Abre `ruta` sin seguir enlaces y comprueba que es el MISMO fichero que se miró (dispositivo
    e inodo): cubre la carrera entre el lstat y el open."""
    try:
        fd = os.open(ruta, modo | os.O_NOFOLLOW)
    except OSError as e:
        raise ErrorDerivada(f"no se pudo abrir la entrega sin seguir enlaces ({e.strerror})") from None
    try:
        f = os.fstat(fd)
        if not stat.S_ISREG(f.st_mode) or (f.st_dev, f.st_ino) != (st.st_dev, st.st_ino):
            raise ErrorDerivada("la entrega cambió mientras se abría: no se toca")
    except BaseException:
        os.close(fd)
        raise
    return fd


def crear_entrega(carpeta: pathlib.Path, claro: str) -> str:
    """Escribe la contraseña en un fichero NUEVO (O_EXCL: nunca toma uno existente, ni un enlace),
    no seguible (O_NOFOLLOW) y con 0600. -> ruta."""
    ruta = str(carpeta / f"boveda-{secrets.token_hex(6)}")
    fd = os.open(ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(claro + "\n")
    return ruta


def leer_entrega(ruta: str) -> str:
    """La contraseña de una entrega, sin seguir enlaces ni leer un fichero de otra cuenta."""
    st = _propia(ruta)
    if st is None:
        raise FileNotFoundError(ruta)
    fd = _abrir_propia(ruta, os.O_RDONLY, st)
    with os.fdopen(fd, "rb") as f:
        return f.read().decode("utf-8").rstrip("\n")


def destruir(ruta: str) -> bool:
    """Sobrescribe con ceros y borra la entrega, por descriptor y sin seguir enlaces. -> True si no
    queda nada (o no existía); False si no es una entrega nuestra y NO se ha tocado."""
    try:
        st = _propia(ruta)
        if st is None:
            return True
        fd = _abrir_propia(ruta, os.O_WRONLY, st)
    except ErrorDerivada:
        return False
    try:
        restante = st.st_size
        while restante > 0:
            restante -= os.write(fd, b"\0" * min(restante, 65536))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.unlink(ruta)
    return True


@contextlib.contextmanager
def entregar(claro: str, confirmar=None):
    """Pone la contraseña en un fichero 0600 y espera a que la persona la tenga.

    Sale con la contraseña entregada SOLO si la persona confirma (Enter). Cualquier
    otra salida (cancelar, EOF, excepción) lanza ErrorDerivada y el llamador no cambia
    nada. El fichero se destruye al salir, pase lo que pase.
    """
    carpeta = carpeta_entrega()
    if not carpeta.is_dir():
        raise ErrorDerivada(f"no existe {carpeta}: no hay dónde entregar la contraseña sin tocar disco")
    ruta = crear_entrega(carpeta, claro)
    try:
        print(f"  Contraseña nueva en: {ruta}")
        print("  Cópiala ahora (no se muestra aquí). Cuando la tengas guardada, pulsa Enter")
        print("  y se cambia el servidor. Ctrl+C o Ctrl+D: no se cambia nada.")
        try:
            (confirmar or input)("  ¿Guardada? ")
        except (EOFError, KeyboardInterrupt):
            raise ErrorDerivada("cancelado: no se ha cambiado nada") from None
        yield
    finally:
        if destruir(ruta):
            print("  Fichero de entrega destruido.")
        else:
            print("  AVISO: la entrega no es un fichero nuestro y no se ha tocado: bórrala a mano.")

