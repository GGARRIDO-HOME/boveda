"""La página «Versiones» de la web (docs/INSTALADOR-WEB.md §6, fase D).

Solo con la bóveda desbloqueada. La web:
- trae las etiquetas del repo de origen a su clon de descargas (`git fetch`, con git desarmado). El origen sale
  de la configuración (`BOVEDA_REPO_ORIGEN`, en `config.py`), nunca de la petición;
- baja las ruedas (dependencias) de una etiqueta con `pip download --require-hashes` a `paquetes/<etiqueta>`, al
  pulsar «Actualizar» (la más nueva) y antes de «Instalar». Lo que baja NO es la garantía: la da el ayudante, que
  instala con los hashes del lock de la etiqueta verificada;
- lista las etiquetas `vX.Y.Z`, la instalada y las ya instaladas, y dice si la firma de cada una es válida contra
  el firmante fijado. Esa comprobación es SOLO INFORMATIVA: la que cuenta es la del ayudante, que vuelve a verificar
  con `instalar.sh` antes de tocar nada;
- pide al ayudante `instalar_version` o `volver_version`, con la etiqueta escrita para confirmar y la auditoría
  (sin valores).

El firmante no se edita en ningún sitio: se enseña su huella, de solo lectura.
En modo instalación esta página no existe: `app.py` la registra solo en modo normal.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass

from flask import Blueprint, render_template, request

from . import app as A
from . import ayudante_cliente as AY
from . import ayudante_protocolo as P
from .ayudante_cliente import ErrorAyudante

bp = Blueprint("versiones_web", __name__)
log = logging.getLogger("boveda.versiones")

TIEMPO_RED = 120        # segundos para el fetch de etiquetas
TIEMPO_LOCAL = 20       # segundos para una orden git local
TIEMPO_RUEDAS = 900     # segundos para bajar las ruedas de una etiqueta (pip download)
RE_ETIQUETA = re.compile(P.RE_ETIQUETA)
# Topes de lo que baja pip: los mismos que el ayudante (boveda/ayudante.py), para que lo que pasa aquí pase allí.
MAX_RUEDAS = 300
MAX_RUEDA = 50 * 1024 * 1024
MAX_RUEDAS_TOTAL = 400 * 1024 * 1024
MAX_LOCK = 1024 * 1024
MAX_REQUISITOS = 300
# El índice de pip es FIJO: ni el lock, ni el entorno, ni la petición lo cambian. Es el mismo que el de pip por omisión.
INDICE_PIP = "https://pypi.org/simple"
# Un requisito del lock: `nombre==versión` y, detrás, solo `--hash=sha256:<64 hex>` (ver _lock_estricto).
RE_REQUISITO = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9][A-Za-z0-9._+!-]*)$")
RE_HASH_LOCK = re.compile(r"^--hash=sha256:([0-9a-f]{64})$")

# Lo mismo que GIT_DESARMADO de empaquetado/instalar.sh. Un `-c` gana a la configuración del repo, que es lo que
# escribe quien escribió el clon: hooks, fsmonitor, pager, programas de firma, credenciales.
DESARMADO = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.pager=cat",
             "-c", "core.sshCommand=ssh", "-c", "core.askPass=", "-c", "credential.helper=",
             "-c", "uploadpack.packObjectsHook=/bin/false", "-c", "diff.external=",
             "-c", "gpg.program=/bin/false", "-c", "gpg.openpgp.program=/bin/false",
             "-c", "gpg.x509.program=/bin/false", "-c", "fetch.recurseSubmodules=false", "-c", "gc.auto=0"]
# Tope de escritura por fichero para lo que escribe git (ulimit -f, en bloques de sh: 512 MiB con dash).
LIMITE_FICHERO = "1048576"


class ErrorVersiones(Exception):
    """Un motivo para la persona. Nunca contiene un valor ni un argumento de la llamada."""

    def __init__(self, mensaje: str, codigo: int = 400):
        super().__init__(mensaje)
        self.codigo = codigo


@dataclass(frozen=True)
class Ajustes:
    origen: str
    descargas: pathlib.Path
    firmantes: pathlib.Path


def _ajustes() -> Ajustes:
    """La configuración del ARRANQUE (config.py), no la de la petición."""
    cfg = A.cfg()
    return Ajustes(origen=cfg.origen_repo, descargas=pathlib.Path(cfg.descargas), firmantes=pathlib.Path(cfg.firmantes))


def _base() -> pathlib.Path | None:
    """`BOVEDA_MOTOR` apunta a `<base>/actual`: las versiones viven en `<base>/versiones/`. Sin motor (taller), no hay."""
    motor = A.cfg().motor
    return pathlib.Path(motor).parent if motor else None


# ── git desarmado ─────────────────────────────────────────────────────────────
def _entorno(protocolo: str) -> dict:
    # Solo lo necesario: ni HOME, ni GIT_* del proceso, ni la configuración del usuario o del sistema.
    return {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": "/nonexistent", "XDG_CONFIG_HOME": "/nonexistent",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_LAZY_FETCH": "1",
            "GIT_ALLOW_PROTOCOL": protocolo, "GIT_TERMINAL_PROMPT": "0"}


def _git(args, *, git_dir=None, cwd=None, protocolo: str = "none", tiempo: float = TIEMPO_LOCAL, extra=()):
    orden = ["git", *DESARMADO, *extra]
    if git_dir is not None:
        orden += ["--git-dir", str(git_dir)]
    # `ulimit -f` antes de ejecutar git: lo que escribe un fetch tiene tope. Si no se puede poner, no se ejecuta.
    envoltorio = ["/bin/sh", "-c", f'ulimit -f {LIMITE_FICHERO} || exit 125; exec "$@"', "sh", *orden, *args]
    try:
        return subprocess.run(envoltorio, env=_entorno(protocolo), cwd=cwd, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=tiempo, check=False)
    except subprocess.TimeoutExpired:
        raise ErrorVersiones("git tardó demasiado y se cortó", 504) from None
    except OSError:
        raise ErrorVersiones("no se pudo ejecutar git", 500) from None


def protocolo_de(origen: str, modo: str) -> str:
    """Solo https. `file://` es del taller (datos de juguete, sin firma): en producción no existe."""
    if origen.startswith("https://"):
        return "https"
    if origen.startswith("file://") and modo == "taller":
        return "file"
    raise ErrorVersiones("el origen de las etiquetas no es https: en producción no se admite otro", 500)


# ── clon de descargas ─────────────────────────────────────────────────────────
def _asegurar_clon(ruta: pathlib.Path) -> None:
    if ruta.is_dir():
        return
    if not ruta.parent.parent.is_dir():
        raise ErrorVersiones(f"no existe {ruta.parent.parent}: lo prepara el instalador", 500)
    # `descargas/` la crea la web, solo para ella (0700): el ayudante lo lee como root, nadie más hace falta.
    ruta.parent.mkdir(mode=0o700, exist_ok=True)
    r = _git(["init", "--bare", "--quiet", "--initial-branch=main", "--template=", str(ruta)])
    if r.returncode:
        raise ErrorVersiones("no se pudo crear el clon de descargas", 500)


def descargar(ajustes: Ajustes, modo: str) -> None:
    """`git fetch` de las etiquetas, del origen fijado en la configuración. Nada de la petición entra aquí."""
    protocolo = protocolo_de(ajustes.origen, modo)
    _asegurar_clon(ajustes.descargas)
    r = _git(["fetch", "--quiet", "--no-write-fetch-head", "--no-auto-gc", "--no-recurse-submodules",
              "--", ajustes.origen, "+refs/tags/*:refs/tags/*"],
             git_dir=ajustes.descargas, protocolo=protocolo, tiempo=TIEMPO_RED,
             extra=["-c", "fetch.fsckObjects=true"])
    if r.returncode:
        log.warning("fetch de etiquetas: git salió con %s", r.returncode)
        raise ErrorVersiones("no se pudieron traer las etiquetas del origen (ver el registro)", 502)


def verificar_etiqueta(ajustes: Ajustes, etiqueta: str) -> str:
    """Antes de leer NADA de una etiqueta (su lock, sus ruedas) se comprueba lo mismo que instalar.sh, con git
    desarmado y contra el firmante FIJADO: (1) `refs/tags/<etiqueta>` apunta a un objeto de tipo `tag`; (2) su
    cabecera dice `tag <etiqueta>`, así que no sirve una etiqueta movida con otro nombre; (3) la firma es válida
    (`Good "git" signature`). -> el commit de la etiqueta. Si algo no cuadra, lanza ErrorVersiones y no se hace nada más.
    Esto es la garantía de la descarga; la del ayudante (que vuelve a verificar al instalar) va aparte."""
    if not ajustes.descargas.is_dir():
        raise ErrorVersiones(f"{etiqueta} no está en el clon de descargas", 404)
    gd = ajustes.descargas
    r = _git(["rev-parse", "-q", "--verify", f"refs/tags/{etiqueta}"], git_dir=gd)
    objeto = r.stdout.decode("ascii", "replace").strip()
    if r.returncode or not re.fullmatch(r"[0-9a-f]{40,64}", objeto):
        raise ErrorVersiones(f"{etiqueta} no está en el clon de descargas", 404)
    tipo = _git(["cat-file", "-t", objeto], git_dir=gd).stdout.decode("ascii", "replace").strip()
    if tipo != "tag":
        raise ErrorVersiones(f"{etiqueta} no es una etiqueta anotada: no se usa", 422)
    cabecera = _git(["cat-file", "tag", objeto], git_dir=gd).stdout.split(b"\n\n", 1)[0]
    if f"tag {etiqueta}".encode("ascii") not in cabecera.split(b"\n"):
        raise ErrorVersiones(f"{etiqueta} apunta a una etiqueta con otro nombre: no se usa", 422)
    r = _git(["verify-tag", "-v", objeto], git_dir=gd,
             extra=["-c", "gpg.format=ssh", "-c", "gpg.ssh.program=ssh-keygen",
                    "-c", f"gpg.ssh.allowedSignersFile={ajustes.firmantes}"])
    if r.returncode or not re.search(rb'^Good "git" signature', r.stdout + r.stderr, re.M):
        raise ErrorVersiones(f"{etiqueta} no está firmada por el firmante fijado: no se usa", 422)
    commit = _git(["rev-parse", "-q", "--verify", f"{objeto}^{{commit}}"], git_dir=gd).stdout.decode("ascii", "replace").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ErrorVersiones(f"{etiqueta} no apunta a un commit: no se usa", 422)
    return commit


def bundles_de(ajustes: Ajustes) -> pathlib.Path:
    """`descargas/bundles/`, hermano del clon. Ahí deja la web el `git bundle` de cada etiqueta verificada, y de ahí lo
    copia el ayudante (root NO lee el clon de la web: N-C3)."""
    return ajustes.descargas.parent / "bundles"


def preparar_bundle(ajustes: Ajustes, etiqueta: str) -> None:
    """Un `git bundle` con SOLO la etiqueta, hecho desde el clon de la web. Se llama DESPUÉS de verificar_etiqueta, así
    que el paquete es de la etiqueta verificada. Se escribe en una carpeta temporal y se renombra: el ayudante nunca
    ve un paquete a medias. Lo que root hace con él lo decide el ayudante, que vuelve a verificar la firma."""
    padre = bundles_de(ajustes)
    padre.mkdir(mode=0o700, exist_ok=True)
    trabajo = pathlib.Path(tempfile.mkdtemp(prefix=f".{etiqueta}.", dir=padre))
    try:
        trabajo.chmod(0o700)
        r = _git(["bundle", "create", str(trabajo / "paquete.bundle"), f"refs/tags/{etiqueta}"],
                 git_dir=ajustes.descargas, tiempo=TIEMPO_RED)
        if r.returncode:
            log.warning("git bundle de %s salió con %s", etiqueta, r.returncode)
            raise ErrorVersiones(f"no se pudo preparar el paquete de {etiqueta} (ver el registro)", 500)
        os.replace(trabajo / "paquete.bundle", padre / f"{etiqueta}.bundle")
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)


def _lock_de(ajustes: Ajustes, commit: str) -> bytes:
    """El requirements.lock del COMMIT ya verificado (sin filtrar todavía: eso lo hace _lock_estricto)."""
    r = _git(["show", f"{commit}:requirements.lock"], git_dir=ajustes.descargas)
    if r.returncode or not r.stdout or len(r.stdout) > MAX_LOCK:
        raise ErrorVersiones("la versión no trae un requirements.lock utilizable", 422)
    return r.stdout


def _lock_estricto(datos: bytes, etiqueta: str) -> bytes:
    """Solo `nombre==versión --hash=sha256:<64 hex>` (con `\\` para continuar la línea) y comentarios de línea
    entera. Cualquier otra cosa hace que se rechace el lock ENTERO, sin decir su contenido: opciones (--index-url,
    --extra-index-url, --find-links, --trusted-host, --no-binary, -e, -r, -c…), URLs, rutas, marcadores «; …»,
    comentarios en línea, tabuladores o caracteres fuera de ASCII imprimible. Devuelve el lock RECONSTRUIDO solo
    con lo aceptado: lo que lee pip es lo que pasó este filtro. Pruebas: test_lock_con_opciones_se_rechaza_sin_pip."""
    def rechazo(motivo: str) -> ErrorVersiones:
        return ErrorVersiones(f"el requirements.lock de {etiqueta} trae algo que no es nombre==versión con hashes "
                              f"({motivo}): no se descarga", 422)
    try:
        texto = datos.decode("ascii")
    except UnicodeDecodeError:
        raise rechazo("no es ASCII") from None
    if re.search(r"[^\x20-\x7e\n]", texto):
        raise rechazo("caracteres no admitidos")
    logicas: list = []   # [(número de línea, [tokens])]
    actual = None
    for num, linea in enumerate(texto.split("\n"), 1):
        if actual is None:
            if not linea.strip() or linea.strip().startswith("#"):
                continue
            actual = (num, [])
        contenido = linea.strip()
        continua = contenido.endswith("\\")
        if continua:
            contenido = contenido[:-1].rstrip()
        if contenido.startswith("#"):
            raise rechazo(f"línea {num}: comentario dentro de una continuación")
        actual[1].extend(contenido.split())
        if not continua:
            logicas.append(actual)
            actual = None
    if actual is not None:
        raise rechazo("continuación sin terminar")
    requisitos, vistos = [], set()
    for num, tokens in logicas:
        m = RE_REQUISITO.fullmatch(tokens[0]) if tokens else None
        if m is None:
            raise rechazo(f"línea {num}: no empieza por nombre==versión")
        hashes = []
        for t in tokens[1:]:
            h = RE_HASH_LOCK.fullmatch(t)
            if h is None:
                raise rechazo(f"línea {num}: lo que sigue no es --hash=sha256:…")
            hashes.append(h.group(1))
        if not hashes:
            raise rechazo(f"línea {num}: sin hash")
        clave = re.sub(r"[-_.]+", "-", m.group(1)).lower()
        if clave in vistos:
            raise rechazo(f"línea {num}: requisito repetido")
        vistos.add(clave)
        requisitos.append((m.group(1), m.group(2), hashes))
    if not requisitos or len(requisitos) > MAX_REQUISITOS:
        raise rechazo("sin requisitos o demasiados")
    bloques = [" \\\n    ".join([f"{n}=={v}", *[f"--hash=sha256:{h}" for h in hs]]) for n, v, hs in requisitos]
    return ("\n".join(bloques) + "\n").encode("ascii")


def _orden_pip(lock: pathlib.Path, destino: pathlib.Path) -> tuple[list, dict]:
    """La orden y el entorno de `pip download`. Un proceso NUEVO (exec): no hereda la memoria de la web (ni la
    identidad, ni la clave), ni los descriptores (subprocess cierra los que no son de la orden). El entorno es el
    de `env -i` con lo imprescindible: PATH, LC_ALL, HOME vacío y sin pip.conf. Con `-I` y `--isolated`, pip ignora
    PIP_* y los ficheros de configuración del proceso. Solo ruedas (`--only-binary=:all:`), con hashes
    (`--require-hashes`), sin dependencias (`--no-deps`: el lock ya las lista todas) y con el índice fijo.
    `ulimit -f` pone tope a lo que escribe."""
    orden = ["/bin/sh", "-c", f'ulimit -f {LIMITE_FICHERO} || exit 125; exec "$@"', "sh",
             sys.executable, "-I", "-B", "-m", "pip", "download", "--quiet", "--disable-pip-version-check",
             "--isolated", "--no-cache-dir", "--index-url", INDICE_PIP, "--no-deps", "--only-binary=:all:",
             "--require-hashes", "--timeout", "30", "--retries", "2", "--dest", str(destino), "-r", str(lock)]
    entorno = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": "/nonexistent", "PIP_CONFIG_FILE": "/dev/null",
               "PIP_NO_CACHE_DIR": "1"}
    return orden, entorno


def paquetes_de(ajustes: Ajustes) -> pathlib.Path:
    """`descargas/paquetes/`, el hermano del clon. El ayudante lee `/var/lib/boveda/descargas/paquetes/<etiqueta>`."""
    return ajustes.descargas.parent / "paquetes"


def _clave_paquete(nombre: str) -> str:
    return re.sub(r"[-_.]+", "-", nombre).lower()


def _requisitos_del_lock(lock: bytes) -> dict:
    """{nombre normalizado: (versión, {sha256 admitidos})} de un lock YA filtrado por _lock_estricto."""
    salida = {}
    for linea in lock.decode("ascii").replace("\\\n", " ").splitlines():
        tokens = linea.split()
        if not tokens:
            continue
        m = RE_REQUISITO.fullmatch(tokens[0])
        hashes = {RE_HASH_LOCK.fullmatch(x).group(1) for x in tokens[1:]}
        salida[_clave_paquete(m.group(1))] = (m.group(2), hashes)
    return salida


def _ruedas_cuadran(carpeta: pathlib.Path, lock: bytes) -> bool:
    """¿Lo guardado en `carpeta` es EXACTAMENTE lo que pide el lock? Una rueda por requisito, con su nombre y
    versión, y con un sha256 que el lock admite. Cualquier otra cosa (una rueda cambiada, una de más, una que falta,
    una bajada a medias) da False. Sin esto, «ya están» se daba por bueno y el ayudante fallaba después."""
    pedidos = _requisitos_del_lock(lock)
    vistos = set()
    for nombre in os.listdir(carpeta):
        if not nombre.endswith(".whl"):
            return False
        partes = nombre[:-4].split("-")
        if len(partes) < 5:
            return False
        clave = _clave_paquete(partes[0])
        pedido = pedidos.get(clave)
        if pedido is None or pedido[0] != partes[1] or clave in vistos:
            return False
        ruta = carpeta / nombre
        if not stat.S_ISREG(os.stat(ruta, follow_symlinks=False).st_mode):
            return False
        digest = hashlib.sha256(ruta.read_bytes()).hexdigest()
        if digest not in pedido[1]:
            return False
        vistos.add(clave)
    return vistos == set(pedidos)


def descargar_paquetes(ajustes: Ajustes, etiqueta: str) -> str:
    """Baja las ruedas que pide el lock de la etiqueta a `paquetes/<etiqueta>`. Si ya están Y cuadran con el lock,
    no hace nada; si están pero no cuadran (una rueda cambiada o a medias), se tiran y se bajan de nuevo.
    Orden: (1) la etiqueta se VERIFICA (verificar_etiqueta); (2) su lock se lee del commit verificado y se filtra
    (_lock_estricto); (3) pip baja a una carpeta temporal, que se renombra al acabar. Nada de (2) ni (3) corre si (1)
    falla. -> 'ya' | 'bajadas'. Lanza ErrorVersiones con un motivo para la persona."""
    if not RE_ETIQUETA.fullmatch(etiqueta):
        raise ErrorVersiones("Etiqueta no válida.", 400)
    commit = verificar_etiqueta(ajustes, etiqueta)
    preparar_bundle(ajustes, etiqueta)   # el paquete que copia el ayudante: de la etiqueta que se acaba de verificar
    padre = paquetes_de(ajustes)
    final = padre / etiqueta
    lock_bytes = _lock_estricto(_lock_de(ajustes, commit), etiqueta)
    if os.path.lexists(final):
        if final.is_symlink() or not final.is_dir():
            raise ErrorVersiones("Las dependencias de esa versión están mal guardadas: bórralas a mano.", 500)
        if _ruedas_cuadran(final, lock_bytes):
            return "ya"
        # Lo guardado no es lo que pide el lock verificado: se tira y se baja otra vez, en vez de dar «ya».
        log.warning("las ruedas de %s no cuadran con su lock: se bajan otra vez", etiqueta)
        shutil.rmtree(final)
    padre.mkdir(mode=0o700, parents=True, exist_ok=True)
    trabajo = pathlib.Path(tempfile.mkdtemp(prefix=f".{etiqueta}.", dir=padre))
    try:
        trabajo.chmod(0o700)
        lock = trabajo / "requirements.lock"
        lock.write_bytes(lock_bytes)
        ruedas = trabajo / "ruedas"
        ruedas.mkdir(mode=0o700)
        orden, entorno = _orden_pip(lock, ruedas)
        try:
            r = subprocess.run(orden, env=entorno, cwd=str(trabajo), stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=TIEMPO_RUEDAS, check=False, start_new_session=True)
        except subprocess.TimeoutExpired:
            raise ErrorVersiones("bajar las dependencias tardó demasiado y se cortó", 504) from None
        except OSError:
            raise ErrorVersiones("no se pudo ejecutar pip", 500) from None
        if r.returncode:
            # La salida de pip no se enseña: puede traer URLs. Basta el código de salida en el registro.
            log.warning("pip download de %s salió con %s", etiqueta, r.returncode)
            raise ErrorVersiones(f"no se pudieron bajar las dependencias de {etiqueta} (ver el registro)", 502)
        _comprobar_ruedas(ruedas)
        os.replace(ruedas, final)
        return "bajadas"
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)


def _comprobar_ruedas(carpeta: pathlib.Path) -> None:
    """Lo que bajó pip debe ser solo ruedas regulares, con topes. Si no, se tira (lo hace quien llama)."""
    nombres = os.listdir(carpeta)
    if not nombres or len(nombres) > MAX_RUEDAS:
        raise ErrorVersiones("pip bajó un número de ficheros que no cuadra: no se guarda", 502)
    total = 0
    for nombre in nombres:
        ruta = carpeta / nombre
        st = os.stat(ruta, follow_symlinks=False)
        if not nombre.endswith(".whl") or not stat.S_ISREG(st.st_mode) or st.st_size > MAX_RUEDA:
            raise ErrorVersiones("pip bajó algo que no es una rueda regular: no se guarda", 502)
        total += st.st_size
        if total > MAX_RUEDAS_TOTAL:
            raise ErrorVersiones("las dependencias son demasiado grandes: no se guardan", 502)


def _clave(nombre: str):
    return tuple(int(x) for x in nombre[1:].split("."))


def etiquetas(ajustes: Ajustes) -> list[str]:
    """Solo `vX.Y.Z` (con RE_ETIQUETA), de más nueva a más vieja. Las demás etiquetas del repo no cuentan."""
    if not ajustes.descargas.is_dir():
        return []
    r = _git(["for-each-ref", "--format=%(refname:short)", "refs/tags/"], git_dir=ajustes.descargas)
    if r.returncode:
        raise ErrorVersiones("no se pudo leer el clon de descargas", 500)
    nombres = [n for n in r.stdout.decode("utf-8", "replace").split() if RE_ETIQUETA.fullmatch(n)]
    return sorted(nombres, key=_clave, reverse=True)


def existe_etiqueta(ajustes: Ajustes, etiqueta: str) -> bool:
    if not ajustes.descargas.is_dir():
        return False
    return _git(["rev-parse", "-q", "--verify", f"refs/tags/{etiqueta}"], git_dir=ajustes.descargas).returncode == 0


def firma(ajustes: Ajustes, etiqueta: str) -> str:
    """'valida' | 'no valida' | 'sin firma'. INFORMATIVO: el ayudante vuelve a verificar antes de instalar."""
    r = _git(["verify-tag", "-v", f"refs/tags/{etiqueta}"], git_dir=ajustes.descargas,
             extra=["-c", "gpg.format=ssh", "-c", "gpg.ssh.program=ssh-keygen",
                    "-c", f"gpg.ssh.allowedSignersFile={ajustes.firmantes}"])
    if r.returncode == 0 and re.search(rb'^Good "git" signature', r.stdout + r.stderr, re.M):
        return "valida"
    objeto = _git(["cat-file", "tag", f"refs/tags/{etiqueta}"], git_dir=ajustes.descargas).stdout
    return "no valida" if re.search(rb"^-----BEGIN (SSH|PGP) SIGNATURE-----", objeto, re.M) else "sin firma"


# ── lo instalado (en disco) y el firmante ─────────────────────────────────────
def _verificado(directorio: pathlib.Path) -> dict | None:
    """Lo que dice `VERIFICADO` de una versión instalada: {etiqueta, commit}, o None."""
    try:
        lineas = (directorio / "VERIFICADO").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    datos = {}
    for linea in lineas:
        clave, sep, valor = linea.partition("=")
        if sep and clave in ("etiqueta", "commit"):
            datos[clave] = valor.strip()
    if not RE_ETIQUETA.fullmatch(datos.get("etiqueta", "")):
        return None
    return {"etiqueta": datos["etiqueta"], "commit": datos.get("commit", "")}


def _leer_versiones(base: pathlib.Path | None):
    """(la actual, {etiqueta: directorio}, [(nombre, motivo)]). Solo cuenta lo marcado como instalado (`.instalada`,
    sin `.instalando`) y con su `VERIFICADO` legible. Lo que hay en `versiones/` y no sirve (un directorio que root
    dejó a medias, con permisos cerrados, sin VERIFICADO legible…) va en la tercera lista, con su motivo: la página
    lo enseña como «no legible o incompleta» y no falla. Cada entrada se mira por separado: una no tumba a las demás."""
    if base is None:
        return None, {}, []
    disponibles: dict = {}
    malas: list = []
    carpeta = base / "versiones"
    try:
        nombres = sorted(os.listdir(carpeta))
    except FileNotFoundError:
        nombres = []
    except OSError:
        nombres = []
        malas.append(("versiones", "la carpeta no se puede leer"))
    for nombre in nombres:
        d = carpeta / nombre
        try:
            st = os.lstat(d)
        except OSError:
            malas.append((nombre, "no legible"))
            continue
        if stat.S_ISLNK(st.st_mode):
            malas.append((nombre, "es un enlace, no una versión"))
            continue
        if not stat.S_ISDIR(st.st_mode):
            continue
        try:
            os.stat(d / ".instalada")
        except FileNotFoundError:
            malas.append((nombre, "incompleta: no tiene su marca de instalada"))
            continue
        except OSError:
            # Un intento fallido que dejó root con permisos cerrados: la web no puede mirar dentro.
            malas.append((nombre, "no legible o incompleta"))
            continue
        try:
            en_curso = os.path.lexists(d / ".instalando")
        except OSError:
            en_curso = True
        if en_curso:
            malas.append((nombre, "incompleta: quedó a medias (.instalando)"))
            continue
        v = _verificado(d)
        if v:
            disponibles[v["etiqueta"]] = d
        else:
            malas.append((nombre, "no legible o incompleta: sin VERIFICADO legible"))
    actual = None
    try:
        enlace = base / "actual"
        if os.path.lexists(enlace):
            v = _verificado(enlace.resolve())
            if v:
                actual = v
    except OSError:
        actual = None
    return actual, disponibles, malas


def instaladas(base: pathlib.Path | None) -> tuple[dict | None, dict]:
    """(la actual, {etiqueta: directorio}) de lo que se puede usar. Ver _leer_versiones."""
    actual, disponibles, _malas = _leer_versiones(base)
    return actual, disponibles


def huellas_firmantes(ruta: pathlib.Path) -> list[str]:
    """SHA256 de cada clave del fichero de firmantes, con el mismo formato que `ssh-keygen -l`. Solo lectura."""
    try:
        texto = ruta.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    huellas = []
    for linea in texto.splitlines():
        partes = linea.split()
        if not partes or partes[0].startswith("#"):
            continue
        for i, token in enumerate(partes[:-1]):
            if re.match(r"^(ssh-|ecdsa-|sk-)", token):
                try:
                    blob = base64.b64decode(partes[i + 1], validate=True)
                except ValueError:
                    break
                digest = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
                huellas.append(f"SHA256:{digest}")
                break
    return huellas


# ── comprobaciones de una acción ──────────────────────────────────────────────
def _sin_operacion_abierta() -> None:
    ocupado = A.motor().ocupado()
    if ocupado:
        raise ErrorVersiones(f"La bóveda está ocupada ({ocupado}). Espera a que termine.", 409)
    if any(o.get("tipo") != A.TIPO_ENTREGA for o in A.ext("diario").abiertas().values()):
        raise ErrorVersiones("Hay una operación a medias en el diario. Resuélvela en el Resumen antes de cambiar de versión.",
                             409)


def suelo() -> str | None:
    """La versión mínima (`version-minima`, junto al firmante fijado). Solo lectura. None si no hay o no se entiende.
    Lo escribe instalar.sh al instalar: sube al máximo entre lo que había y lo que declara la versión instalada."""
    ruta = pathlib.Path(A.cfg().firmantes).parent / "version-minima"
    try:
        texto = ruta.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return texto if RE_ETIQUETA.fullmatch(texto) else None


def _orden(etiqueta: str) -> tuple:
    return tuple(int(x) for x in etiqueta[1:].split("."))


def como_se_actualiza(cfg) -> str:
    """Sin instalación del motor que cambiar, cómo se pasa a la versión siguiente. Vacío en el taller."""
    if cfg.empaquetado == "docker":
        return ("se actualiza con la imagen de la etiqueta firmada siguiente: `git verify-tag`, `docker build` y "
                "`docker compose up -d` (docs/DOCKER.md). El volumen se queda como está")
    if cfg.modo == "personal":
        return "se actualiza con la versión firmada siguiente y `pipx install --force .` (docs/PERSONAL.md)"
    return ""


def _comprobar_accion(verbo: str, ajustes: Ajustes, etiqueta: str) -> None:
    base = _base()
    if base is None:
        modo = A.cfg().modo
        como = como_se_actualiza(A.cfg()) or "no hay nada que cambiar"
        raise ErrorVersiones(f"esta bóveda no tiene instalación del motor (modo {modo}): {como}", 409)
    if not existe_etiqueta(ajustes, etiqueta):
        raise ErrorVersiones(f"{etiqueta} no está en el clon de descargas: pulsa «Actualizar» primero", 404)
    actual, disponibles = instaladas(base)
    if actual and actual["etiqueta"] == etiqueta:
        raise ErrorVersiones(f"{etiqueta} ya es la versión actual", 409)
    minima_ = suelo()
    if verbo == "instalar_version" and minima_ and _orden(etiqueta) < _orden(minima_):
        raise ErrorVersiones(f"{etiqueta} está por debajo de la versión mínima ({minima_}): solo desde la consola de "
                             "root", 409)
    if verbo == "instalar_version" and etiqueta in disponibles:
        raise ErrorVersiones(f"{etiqueta} ya está instalada: para usarla, «Volver a esta»", 409)
    if verbo == "volver_version" and etiqueta not in disponibles:
        raise ErrorVersiones(f"{etiqueta} no está instalada: primero «Instalar»", 400)
    minima = suelo()
    if verbo == "volver_version" and minima and _orden(etiqueta) < _orden(minima):
        raise ErrorVersiones(f"{etiqueta} está por debajo de la versión mínima ({minima}): bajar de ahí solo desde la "
                             "consola de root", 409)
    _sin_operacion_abierta()


def _marcar_version_elegida(etiqueta: str) -> pathlib.Path | None:
    """0.5.3: apunta el commit de la etiqueta que el dueño acaba de elegir (firmada y escrita para confirmar), para
    que tras el reinicio quede aceptada sin pedir la frase otra vez (motor/paquete.py, _aceptar_version_elegida).
    Si la etiqueta no se puede verificar aquí, no se apunta nada: se acepta a mano, como antes."""
    from .motor.paquete import MARCA_VERSION_ELEGIDA
    try:
        commit = verificar_etiqueta(_ajustes(), etiqueta)
    except ErrorVersiones:
        return None
    marca = A.cfg().ancla.with_name(MARCA_VERSION_ELEGIDA)
    try:
        marca.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(marca, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(f"commit={commit}\netiqueta={etiqueta}\n")
    except OSError:
        return None
    return marca


def _llamar_ayudante(verbo: str, etiqueta: str) -> dict:
    return AY.llamar(verbo, {"etiqueta": etiqueta}, socket_path=A.cfg().ayudante_socket)


# ── páginas ───────────────────────────────────────────────────────────────────
def _pagina(*, mensaje: str | None = None, error: str | None = None, codigo: int = 200):
    ajustes = _ajustes()
    actual, disponibles, malas = _leer_versiones(_base())
    minima = suelo()
    filas, aviso_lista = [], None
    try:
        for e in etiquetas(ajustes):
            filas.append({"nombre": e, "firma": firma(ajustes, e), "instalada": e in disponibles,
                          "actual": bool(actual and actual["etiqueta"] == e),
                          "bajo_suelo": bool(minima and _orden(e) < _orden(minima))})
    except ErrorVersiones as err:
        aviso_lista = str(err)
    # 0.8.14 (I2): de las nuevas, solo «Instalar» la última (las intermedias van incluidas); «Volver a esta» en cada
    # anterior firmada, instalada o no, si no baja de la mínima.
    if filas:
        firmadas = [f["nombre"] for f in filas if f["firma"] == "valida" and not f["bajo_suelo"]]
        ultima = max(firmadas, key=_orden) if firmadas else None
        hoy_ = actual["etiqueta"] if actual and RE_ETIQUETA.fullmatch(str(actual.get("etiqueta", ""))) else None
        for f in filas:
            nueva = hoy_ is None or _orden(f["nombre"]) > _orden(hoy_)
            if f["actual"]:
                f["accion"] = None
            elif f["bajo_suelo"]:
                f["accion"] = "suelo"
            elif f["firma"] != "valida":
                f["accion"] = "sin_firma"
            elif nueva:
                f["accion"] = "instalar" if f["nombre"] == ultima else "incluida"
            else:
                f["accion"] = "volver" if f["instalada"] else "volver_instalar"
        filas.sort(key=lambda f: _orden(f["nombre"]), reverse=True)
    html = render_template("versiones.html", etiquetas=filas, aviso_lista=aviso_lista, mensaje=mensaje,
                           error=error, actual=actual, origen=ajustes.origen,
                           firmantes=huellas_firmantes(ajustes.firmantes),
                           hay_clon=ajustes.descargas.is_dir(), hay_base=_base() is not None,
                           minima=minima, malas=malas, modo=A.cfg().modo,
                           como_actualizar=como_se_actualiza(A.cfg()), version_codigo=A.VERSION)
    return html, codigo


@bp.get("/versiones")
@A.requiere_desbloqueo
def pagina():
    return _pagina()


@bp.post("/versiones/actualizar")
@A.requiere_desbloqueo
def actualizar():
    ajustes = _ajustes()
    try:
        descargar(ajustes, A.cfg().modo)
    except ErrorVersiones as err:
        A.auditar("versiones-actualizar", resultado="fallo")
        return _pagina(error=str(err), codigo=err.codigo)
    # Las dependencias de la más nueva, para que «Instalar» la tenga a mano. Un fallo aquí no tumba la lista.
    aviso = None
    try:
        nombres = etiquetas(ajustes)
        if nombres:
            descargar_paquetes(ajustes, nombres[0])
    except ErrorVersiones as err:
        aviso = f"Las dependencias de la última versión no se bajaron: {err}"
    A.auditar("versiones-actualizar", resultado="ok")
    return _pagina(mensaje="Etiquetas actualizadas desde el origen fijado.", error=aviso)


@bp.post("/versiones/instalar")
@A.requiere_desbloqueo
def instalar():
    return _accion("instalar_version")


@bp.post("/versiones/volver")
@A.requiere_desbloqueo
def volver():
    return _accion("volver_version")


def _avisar(texto: str) -> None:
    try:
        A.ext("avisos").avisar("version", texto, esperar=8)
    except Exception:                                                 # noqa: BLE001 - un aviso no para el cambio
        A.log.exception("avisar de una versión")


def _accion(verbo: str):
    accion = "versiones-instalar" if verbo == "instalar_version" else "versiones-volver"
    etiqueta = str(request.form.get("etiqueta", ""))
    # Primero la forma: una etiqueta fuera de RE_ETIQUETA no se enseña a nada. Su texto no se registra.
    if not RE_ETIQUETA.fullmatch(etiqueta):
        A.auditar(accion, resultado="rechazado", motivo="etiqueta")
        return _pagina(error="Etiqueta no válida.", codigo=400)
    if str(request.form.get("confirmar", "")) != etiqueta:
        A.auditar(accion, etiqueta=etiqueta, resultado="rechazado", motivo="confirmacion")
        return _pagina(error=f"Para confirmar, escribe exactamente {etiqueta}.", codigo=400)
    try:
        _comprobar_accion(verbo, _ajustes(), etiqueta)
    except ErrorVersiones as err:
        A.auditar(accion, etiqueta=etiqueta, resultado="rechazado", motivo="estado")
        return _pagina(error=str(err), codigo=err.codigo)
    if verbo == "instalar_version":
        # Las ruedas de la etiqueta, antes de pedirle nada al ayudante: sin ellas, el ayudante se niega.
        try:
            descargar_paquetes(_ajustes(), etiqueta)
        except ErrorVersiones as err:
            A.auditar(accion, etiqueta=etiqueta, resultado="fallo", motivo="ruedas")
            return _pagina(error=str(err), codigo=err.codigo)
    marca = _marcar_version_elegida(etiqueta)
    A.auditar(accion, etiqueta=etiqueta, resultado="pedido")
    # Cambiar de versión es cambiar el código que guarda los secretos: sale por los avisos, y antes de pedirlo, porque el
    # ayudante reinicia la web (auditoría 2026-12: no salía ninguno). Un canal caído no impide instalar.
    _avisar(f"{A.por()} pidió {'instalar la versión' if verbo == 'instalar_version' else 'volver a la versión'} "
            f"{etiqueta} de la bóveda.")
    try:
        _llamar_ayudante(verbo, etiqueta)
    except ErrorAyudante as err:
        A.auditar(accion, etiqueta=etiqueta, resultado="fallo")
        _avisar(f"El cambio a la versión {etiqueta} no se hizo: el ayudante se negó o falló.")
        if marca is not None:
            marca.unlink(missing_ok=True)
        return _pagina(error=f"El ayudante no hizo el cambio: {err}", codigo=502)
    A.auditar(accion, etiqueta=etiqueta, resultado="ok")
    return _pagina(mensaje=(f"Versión cambiada a {etiqueta}. La web (boveda.service) se reinicia: se corta unos segundos. Recarga "
                            "esta página para ver la versión nueva; no hace falta aceptarla otra vez."))


# ── 0.5.3: aviso de versión nueva al entrar y búsqueda en segundo plano ──────────────────────────────────────────
CADA_BUSQUEDA = 6 * 3600        # como mucho una búsqueda de etiquetas en segundo plano cada 6 h
_busqueda_en_curso = threading.Lock()


def version_nueva() -> dict | None:
    """{"nueva", "actual"} si en el clon de descargas hay una etiqueta vX.Y.Z más nueva que la instalada; si no, None.
    Solo mira lo ya bajado (sin red) y nunca falla: es un aviso."""
    try:
        base = _base()
        if base is None:
            return None
        actual, _disp = instaladas(base)
        nombres = etiquetas(_ajustes())
    except Exception:          # un aviso no tumba la página de desbloqueo
        return None
    if not actual or not nombres or not RE_ETIQUETA.fullmatch(actual.get("etiqueta", "")):
        return None
    if _orden(nombres[0]) > _orden(actual["etiqueta"]):
        return {"nueva": nombres[0], "actual": actual["etiqueta"]}
    return None


def buscar_en_segundo_plano(app) -> None:
    """Al desbloquear: trae las etiquetas del origen sin hacer esperar a nadie, como mucho cada CADA_BUSQUEDA.
    Sin auditoría de valores ni nada de la petición: el origen es el de la configuración. Un fallo (sin red, repo
    privado sin acceso) solo se registra en el log; «Versiones» lo dice al pulsar «Buscar versiones»."""
    if _base() is None or A.cfg().modo != "produccion":
        return
    ajustes, modo = _ajustes(), A.cfg().modo
    sello = A.cfg().estado / "versiones-busqueda"
    try:
        if time.time() - sello.stat().st_mtime < CADA_BUSQUEDA:
            return
    except OSError:
        pass
    if not _busqueda_en_curso.acquire(blocking=False):
        return

    def trabajo():
        try:
            with app.app_context():
                sello.touch()
                descargar(ajustes, modo)
        except Exception as err:          # noqa: BLE001 — es un aviso, nunca tumba nada
            log.info("búsqueda de versiones en segundo plano: %s", err)
        finally:
            _busqueda_en_curso.release()

    threading.Thread(target=trabajo, name="boveda-versiones", daemon=True).start()
