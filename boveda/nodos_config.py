"""La configuración de los nodos, firmada por la bóveda (fase E de la 0.3.0).

Lo que hace, en orden: genera la configuración de un nodo desde el registro y la topología (la misma que
hoy, `operaciones.configuracion_nodo`), le pone una `serie` mayor que la anterior, la FIRMA con la clave de
firma de la bóveda, y la manda al nodo con el verbo `configurar` de la orden forzada. El nodo solo la acepta
si la firma es de su firmante, cabe en sus límites duros y es más nueva (ver boveda/conectores/orden_forzada.py).

La clave de firma es una clave SSH ed25519 sin frase. Vive CIFRADA para la identidad de la bóveda y la de
rescate, en `firma-nodos.age` (el estado de la bóveda). Solo se descifra en memoria, y para firmar hace falta
la identidad: con la bóveda bloqueada no se firma. `ssh-keygen -Y sign` necesita un fichero: la clave en claro
va a un fichero en /dev/shm (tmpfs, RAM), con permisos 0600, que se sobrescribe y se borra al acabar.

Fases: `cifrar_clave_pendiente` la usa el asistente (fase C) con la clave que deja el arranque en Proxmox
(fase B), `firmar` y `enviar` van en el uso normal. En la 0.3.0 se usan por la línea de órdenes:

    boveda nodos configurar NODO --host HOST --clave CLAVE --known-hosts FICHERO [--datos DIR] [--solo-mostrar]
    boveda nodos cifrar-pendiente --destinatario AGE1_IDENTIDAD --destinatario AGE1_RESCATE

La identidad (para firmar) llega por SOPS_AGE_KEY_FILE o SOPS_AGE_KEY, como en `boveda importar`.

Limitaciones declaradas: en la copia en /dev/shm la clave pasa por RAM, no por disco; el borrado de la
pendiente sobrescribe antes de borrar, pero en un sistema de copia en escritura no es garantía física. Y
`pyrage` devuelve la clave descifrada como `bytes` inmutable: esa copia no se puede borrar (igual que en
boveda/seguridad.py).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

import pyrage

from . import registros
from . import seguridad as S
from .conectores import operaciones as op
from .conectores import orden_forzada as of
from .config import Config, ErrorConfig, exigir_dueno_del_estado
from .motor import datos as D

CLAVE_AGE = "firma-nodos.age"
CLAVE_PENDIENTE = "firma-nodos.pendiente"
CLAVE_PUB = "firma-nodos.pub"
SERIES = "series-nodos.json"
TMPFS = "/dev/shm"
ARCHIVO = "firmas-retiradas"   # las claves de firma que se rotaron: cifradas, hasta que se retiren (ROTACION §2.2)
ENV_MIN = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"}


class ErrorNodos(Exception):
    pass


# ── series: el contador que el nodo exige creciente ─────────────────────────────────────────────────

def serie_siguiente(estado: pathlib.Path, nodo: str, *, guardar: bool = True, ahora_ms: int | None = None) -> int:
    """La serie de la próxima configuración de `nodo`: mayor que la anterior y que la hora en milisegundos.

    Así, aunque se pierda el fichero de series, la serie sigue creciendo (la hora avanza). Con `guardar=False`
    no se apunta nada (para `--solo-mostrar`)."""
    ruta = estado / SERIES
    anteriores = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}
    ahora = ahora_ms if ahora_ms is not None else time.time_ns() // 1_000_000
    serie = max(int(anteriores.get(nodo, -1)) + 1, ahora)
    if guardar:
        anteriores[nodo] = serie
        _escribir(ruta, (json.dumps(anteriores, indent=2, sort_keys=True) + "\n").encode("utf-8"), 0o600)
    return serie


def _escribir(ruta: pathlib.Path, datos: bytes, modo: int) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
            f.flush()
            os.fchmod(f.fileno(), modo)
            os.fsync(f.fileno())
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── la configuración de un nodo ─────────────────────────────────────────────────────────────────────

def generar(datos: D.Datos, nodo: str, serie: int, *, maquina: bool = False, niveles: dict | None = None) -> bytes:
    """La configuración de `nodo` con su `serie`, como texto JSON (claves ordenadas, la misma forma que hoy).
    0.7.1, `maquina`: la de un destino de «Destinos» (su entrada `maquina`).

    `configuracion_nodo` se niega si hay destinos que la orden no cubre: ese error sale tal cual. 0.9.3, `niveles`: las
    renuncias de la bóveda en ese nodo o destino (niveles.renuncias), que el receptor solo acepta si BAJAN el nivel."""
    cfg = op.configuracion_nodo(datos, nodo, maquina=True) if maquina else op.configuracion_nodo(datos, nodo)
    if niveles:
        cfg = {**cfg, "niveles": dict(niveles)}
    cfg = {**cfg, "version": 1, "serie": serie, "nodo": nodo}   # el nodo lo exige: un envoltorio no se reenvía
    texto = op.serializar(cfg)
    of.validar_configuracion(json.loads(texto))         # lo que se firma se puede cargar en el nodo
    return texto.encode("utf-8")


def envolver(contenido: bytes, firma: bytes) -> bytes:
    """El envoltorio de stdin del verbo `configurar`: el texto firmado, exacto, y su firma."""
    return json.dumps({"contenido": contenido.decode("utf-8"), "firma": firma.decode("utf-8")}).encode("utf-8")


# ── la clave de firma ───────────────────────────────────────────────────────────────────────────────

def _identidad(identidad: bytearray | None) -> list:
    if not identidad:
        raise ErrorNodos("la bóveda está bloqueada: no hay identidad con la que abrir la clave de firma")
    ids = []
    for linea in bytes(identidad).splitlines():
        if linea.startswith(b"AGE-SECRET-KEY-"):
            ids.append(pyrage.x25519.Identity.from_str(linea.decode("ascii")))
    if not ids:
        raise ErrorNodos("la identidad no tiene ninguna clave age")
    return ids


def _en_tmpfs(base: str) -> bool:
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            return any(l.split()[1] == base and l.split()[2] == "tmpfs" for l in f if len(l.split()) >= 3)
    except OSError:
        return False


def _borrar(ruta: str) -> None:
    try:
        tam = os.path.getsize(ruta)
        with open(ruta, "r+b") as f:
            f.write(b"\0" * tam)
            f.flush()
            os.fsync(f.fileno())
    except OSError:
        pass
    try:
        os.unlink(ruta)
    except FileNotFoundError:
        pass


def firmar(contenido: bytes, identidad: bytearray | None, cifrada: pathlib.Path,
           base_tmp: str = TMPFS) -> bytes:
    """La firma SSH (`ssh-keygen -Y sign`, espacio de nombres de la orden) de `contenido`.

    Abre la clave de firma con la identidad (en memoria), la pone en un fichero de 0600 en tmpfs, firma y
    borra. Sin identidad, o sin tmpfs en `base_tmp`, no firma: nunca cae a disco."""
    ids = _identidad(identidad)
    if not cifrada.exists():
        raise ErrorNodos("no hay clave de firma cifrada: créala con `boveda nodos cifrar-pendiente`")
    if not _en_tmpfs(base_tmp):
        raise ErrorNodos(f"{base_tmp} no es tmpfs: no firmo con la clave en un sitio que pueda ir a disco")
    try:
        clave = bytearray(pyrage.decrypt(cifrada.read_bytes(), ids))
    except Exception:  # noqa: BLE001 - no se propaga el texto del error
        raise ErrorNodos("no se pudo abrir la clave de firma con esta identidad") from None
    d = tempfile.mkdtemp(prefix="boveda-firma-", dir=base_tmp)
    try:
        ruta_clave = os.path.join(d, "clave")
        ruta_msg = os.path.join(d, "contenido")
        for ruta, datos in ((ruta_clave, bytes(clave)), (ruta_msg, contenido)):
            fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(datos)
        r = subprocess.run(["ssh-keygen", "-Y", "sign", "-f", ruta_clave, "-n", of.ESPACIO_FIRMA, ruta_msg],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                           env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"})
        if r.returncode != 0:
            raise ErrorNodos("ssh-keygen no pudo firmar")
        with open(ruta_msg + ".sig", "rb") as f:
            return f.read()
    finally:
        S.borrar(clave)
        for nombre in os.listdir(d):
            _borrar(os.path.join(d, nombre))
        os.rmdir(d)


def _receptores(destinatarios: list[str]) -> list:
    """Dos destinatarios distintos (identidad y rescate), como claves age. Sin ellos, no se cifra nada."""
    unicos = list(dict.fromkeys(d.strip() for d in destinatarios if d and d.strip()))
    if len(unicos) < 2:
        raise ErrorNodos("hacen falta dos destinatarios distintos: la identidad y la de rescate")
    try:
        return [pyrage.x25519.Recipient.from_str(d) for d in unicos]
    except Exception:  # noqa: BLE001
        raise ErrorNodos("un destinatario no es una clave pública age válida") from None


def cifrar_clave_pendiente(estado: pathlib.Path, destinatarios: list[str]) -> str:
    """Cifra la clave de firma pendiente (la que deja el arranque) para la identidad y la de rescate.

    Escribe `firma-nodos.age` y `firma-nodos.pub`, y BORRA la pendiente. Exige dos destinatarios distintos
    (identidad y rescate: sin el segundo, una identidad perdida dejaría sin firma para siempre). Si ya hay una
    clave cifrada, no la pisa. -> la línea pública de la clave de firma."""
    pendiente = estado / CLAVE_PENDIENTE
    cifrada = estado / CLAVE_AGE
    if not pendiente.exists():
        raise ErrorNodos("no hay clave de firma pendiente")
    if cifrada.exists():
        raise ErrorNodos("ya hay una clave de firma cifrada: no se pisa")
    if pendiente.stat().st_mode & 0o077:
        raise ErrorNodos("la clave pendiente tiene que ser de 0600 (ssh-keygen se niega a leer una clave abierta)")
    receptores = _receptores(destinatarios)
    r = subprocess.run(["ssh-keygen", "-y", "-f", str(pendiente)], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=60,
                       env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"})
    publica = r.stdout.decode("ascii", "replace").strip()
    if r.returncode != 0 or not publica.startswith("ssh-ed25519 "):
        raise ErrorNodos("la clave pendiente no es una clave ed25519 de OpenSSH")
    clave = bytearray(pendiente.read_bytes())
    try:
        cifrado = pyrage.encrypt(bytes(clave), receptores)
    finally:
        S.borrar(clave)
    _escribir(cifrada, cifrado, 0o600)
    _escribir(estado / CLAVE_PUB, (publica + "\n").encode("ascii"), 0o644)
    _borrar(str(pendiente))
    return publica


def rotar_clave_firma(estado: pathlib.Path, destinatarios: list[str], *, base_tmp: str = TMPFS,
                      sello: str | None = None, instalacion: frozenset) -> str:
    """Rota la clave de firma de los nodos (docs/ROTACION.md §2.2, pasos 1 a 3 y 7 en una orden).

    Genera una clave ed25519 NUEVA dentro de `base_tmp` (tmpfs, 0600, en una carpeta propia), la cifra para la
    identidad y la de rescate, y la deja como `firma-nodos.age`. La clave VIEJA no se borra: se copia cifrada a
    `firmas-retiradas/<sello>/` (ROTACION §2.2, paso 7: se retira a mano). El orden es seguro ante un corte: la copia
    de la vieja está completa antes de que la nueva sustituya a la activa (`os.replace`, atómico). La clave en claro
    nunca toca el estado: se borra del tmpfs al acabar, pase lo que pase.

    No hace falta la identidad: solo las claves públicas de los destinatarios. Cada destinatario tiene que estar en
    `instalacion` (las claves age de la bóveda, de `claves_de_la_instalacion`): una clave ajena no recibe la firma.
    No toca `series-nodos.json`: el contador no se rota. Lo firmado con la vieja deja de valer en cuanto el nodo quite
    su línea (ROTACION §2.2, paso 6).
    Orden: la vieja archivada (cifrada, con su pública) -> la pública nueva -> la clave nueva sustituye a la activa
    (`os.replace`). Si se corta entre la pública y la clave, el estado tiene la pública nueva con la clave vieja: no
    se firma con la nueva hasta repetir la orden, y la vieja ya está archivada.
    -> la línea pública nueva, que hay que fijar en los nodos ANTES de enviar con ella (paso 4)."""
    activa = estado / CLAVE_AGE
    if not activa.exists():
        raise ErrorNodos("no hay clave de firma que rotar: créala con `boveda nodos cifrar-pendiente`")
    ajenos = [d for d in destinatarios if d and d.strip() and d.strip() not in instalacion]
    if ajenos:
        raise ErrorNodos("un destinatario no es una clave de la instalación: la clave de firma solo se cifra para la "
                         "identidad y la de rescate de esta bóveda")
    receptores = _receptores(destinatarios)
    if not _en_tmpfs(os.fspath(base_tmp)):
        raise ErrorNodos(f"{base_tmp} no es tmpfs: no genero la clave nueva en un sitio que pueda ir a disco")
    d = tempfile.mkdtemp(prefix="boveda-rotacion-", dir=base_tmp)
    try:
        os.chmod(d, 0o700)
        ruta_clave = os.path.join(d, "clave")
        r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "boveda-nodos", "-f", ruta_clave],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, env=ENV_MIN)
        if r.returncode != 0:
            raise ErrorNodos("ssh-keygen no pudo generar la clave nueva")
        r = subprocess.run(["ssh-keygen", "-y", "-f", ruta_clave], stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=60, env=ENV_MIN)
        publica = r.stdout.decode("ascii", "replace").strip()
        if r.returncode != 0 or not publica.startswith("ssh-ed25519 "):
            raise ErrorNodos("la clave generada no es ed25519 de OpenSSH")
        clave = bytearray(pathlib.Path(ruta_clave).read_bytes())
        try:
            cifrado = pyrage.encrypt(bytes(clave), receptores)
        finally:
            S.borrar(clave)
        # 1) la copia de la vieja, completa, antes de tocar la activa. Es ya cifrada: se copia tal cual. Los modos van
        #    con chmod: `mkdir` aplica el umask (y el padre, creado con `parents`, no recibe `mode`).
        retiradas = estado / ARCHIVO
        retiradas.mkdir(mode=0o700, exist_ok=True)
        os.chmod(retiradas, 0o700)
        archivo = retiradas / (sello or _sello_ahora())
        archivo.mkdir(mode=0o700, exist_ok=False)
        os.chmod(archivo, 0o700)
        _escribir(archivo / CLAVE_AGE, activa.read_bytes(), 0o600)
        if (estado / CLAVE_PUB).exists():
            _escribir(archivo / CLAVE_PUB, (estado / CLAVE_PUB).read_bytes(), 0o644)
        # 2) la pública nueva, antes que la clave que anuncia (ver la nota de orden arriba)
        _escribir(estado / CLAVE_PUB, (publica + "\n").encode("ascii"), 0o644)
        # 3) la nueva, en su sitio: un solo rename por fichero, atómico
        nueva = estado / (CLAVE_AGE + ".nueva")
        _escribir(nueva, cifrado, 0o600)
        os.replace(nueva, activa)
    finally:
        for nombre in os.listdir(d):
            _borrar(os.path.join(d, nombre))
        os.rmdir(d)
    return publica


def claves_de_la_instalacion(datos: pathlib.Path) -> frozenset:
    """Las claves age con las que están cifrados el vault de servicios y el de infraestructura del repo de datos: la
    identidad y la de rescate de la instalación. Solo se leen los METADATOS de sops; no se descifra nada."""
    from . import nuevo as N   # local: el asistente de creación no hace falta para firmar
    claves = set()
    for clave in ("servicios", "infra"):
        fichero = datos / N.RUTAS_POR_DEFECTO[clave]
        if not fichero.exists():
            raise ErrorNodos(f"falta {N.RUTAS_POR_DEFECTO[clave]} en el repo de datos: "
                             "no sé qué claves son de la instalación")
        claves |= N.destinatarios_de(fichero)
    if not claves:
        raise ErrorNodos("el repo de datos no tiene destinatarios age: no sé qué claves son de la instalación")
    return frozenset(claves)


def huella_de_publica(publica: str) -> str:
    """La huella SHA256 de una línea de clave pública OpenSSH («ssh-ed25519 BLOB ...»), con la forma de `ssh-keygen -lf`."""
    import base64
    import hashlib
    blob = publica.split()[1]
    return "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(blob)).digest()).decode("ascii").rstrip("=")


def _sello_ahora() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


# ── envío ───────────────────────────────────────────────────────────────────────────────────────────

def firmar_y_enviar(estado: pathlib.Path, nodo: str, contenido: bytes, identidad: bytearray | None,
                    conexion: op.Conexion) -> str:
    """Firma `contenido` y lo manda al nodo por la orden forzada. -> «serie N huella H» que confirma el nodo."""
    firma = firmar(contenido, identidad, estado / CLAVE_AGE)
    return op.Orden({nodo: conexion}, topologia=None).configurar_nodo(nodo, envolver(contenido, firma))


# ── línea de órdenes ────────────────────────────────────────────────────────────────────────────────

def _identidad_de_entorno() -> bytearray | None:
    ruta = os.environ.pop("SOPS_AGE_KEY_FILE", None)
    clave = os.environ.pop("SOPS_AGE_KEY", None)
    if ruta:
        try:
            with open(ruta, "rb") as f:
                return S.extraer_claves(f.read())
        except (OSError, ValueError):
            raise ErrorNodos("no puedo leer la identidad de SOPS_AGE_KEY_FILE") from None
    if clave:
        try:
            return S.extraer_claves(clave.encode("utf-8"))
        except ValueError:
            raise ErrorNodos("SOPS_AGE_KEY no tiene una identidad válida") from None
    return None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="boveda nodos", description="Configuración de los nodos, firmada.")
    sub = ap.add_subparsers(dest="orden", required=True)
    c = sub.add_parser("configurar", help="genera, firma y envía la configuración de un nodo")
    c.add_argument("nodo")
    c.add_argument("--host", required=True, help="dirección del nodo (ssh)")
    c.add_argument("--clave", required=True, type=pathlib.Path, help="clave privada de la bóveda para el nodo")
    c.add_argument("--known-hosts", required=True, type=pathlib.Path, help="known_hosts propio con el nodo")
    c.add_argument("--datos", type=pathlib.Path, help="repo de datos (por defecto BOVEDA_DATOS)")
    c.add_argument("--solo-mostrar", action="store_true", help="imprime la configuración y no envía nada")
    p = sub.add_parser("cifrar-pendiente", help="cifra la clave de firma pendiente y borra la pendiente")
    p.add_argument("--destinatario", action="append", required=True, help="clave pública age (dos: identidad y rescate)")
    r = sub.add_parser("rotar-firma", help="genera una clave de firma nueva, la cifra y archiva la vieja cifrada")
    r.add_argument("--destinatario", action="append", required=True,
                   help="clave pública age de la instalación (dos: identidad y rescate)")
    r.add_argument("--datos", type=pathlib.Path, help="repo de datos: de él salen las claves de la instalación "
                                                      "(por defecto BOVEDA_DATOS)")
    a = ap.parse_args(argv)
    try:
        cfg = Config.desde_entorno()
        if a.orden == "cifrar-pendiente":
            publica = cifrar_clave_pendiente(cfg.estado, a.destinatario)
            print(f"clave de firma cifrada en {cfg.estado / CLAVE_AGE}; pública: {publica}")
            return 0
        if a.orden == "rotar-firma":
            exigir_dueno_del_estado(cfg.estado)
            datos_dir = a.datos or cfg.datos
            if datos_dir is None:
                print("boveda nodos: falta el repo de datos (--datos o BOVEDA_DATOS): de él salen las claves de la "
                      "instalación", file=sys.stderr)
                return 2
            auditoria = registros.Auditoria(cfg.auditoria)
            try:
                publica = rotar_clave_firma(cfg.estado, a.destinatario,
                                            instalacion=claves_de_la_instalacion(pathlib.Path(datos_dir)))
            except ErrorNodos as e:
                auditoria.anotar("rotar-firma-rechazada", "consola", motivo=str(e))
                raise
            huella = huella_de_publica(publica)
            auditoria.anotar("rotar-firma", "consola", huella=huella, destinatarios=len(a.destinatario))
            print(f"clave de firma rotada; la vieja queda cifrada en {cfg.estado / ARCHIVO}/ (retírala a mano, ROTACION §2.2).")
            print(f"pública nueva: {publica}")
            print(f"huella de la clave nueva: {huella} (compárala con ssh-keygen -lf de firma-nodos.pub)")
            print("fíjala en cada nodo con solape (ROTACION §2.2, paso 4) antes de enviar con ella.")
            return 0
        datos_dir = a.datos or cfg.datos
        if datos_dir is None:
            print("boveda nodos: falta el repo de datos (--datos o BOVEDA_DATOS)", file=sys.stderr)
            return 2
        datos = D.Datos.desde(pathlib.Path(datos_dir))
        serie = serie_siguiente(cfg.estado, a.nodo, guardar=not a.solo_mostrar)
        contenido = generar(datos, a.nodo, serie)
        if a.solo_mostrar:
            sys.stdout.write(contenido.decode("utf-8"))
            return 0
        conexion = op.Conexion(host=a.host, clave=a.clave, known_hosts=a.known_hosts)
        identidad = _identidad_de_entorno()
        confirmacion = firmar_y_enviar(cfg.estado, a.nodo, contenido, identidad, conexion)
    except (ErrorNodos, ErrorConfig, op.ErrorOrden, D.ErrorDatos, OSError) as e:
        print(f"boveda nodos: {e}", file=sys.stderr)
        return 1
    print(f"nodo {a.nodo}: aceptada ({confirmacion})")
    return 0
