"""Pasos de recuperación del asistente de instalación: pimienta, claves de los nodos, huellas y kit de
recuperación (fase C de la 0.3.0; docs/INSTALADOR-WEB.md §5). Se registran en la tabla de `instalacion.py`
(`MODULOS_DE_PASOS`) sin tocar sus pasos. Orden:

    60 pimienta      crea la pimienta de las huellas (0600, O_EXCL). NUNCA se enseña ni se registra.
    62 claves_nodos  cifra la clave de firma de los nodos (firma-nodos.pendiente) para identidad y rescate.
    64 huellas       regenera vault/huellas.json con la pimienta nueva, SOLO si el repo de datos es propio.
    66 kit           el kit de recuperación: se descarga UNA vez; «lo he guardado» cierra el paso.
    80 anclar        ancla la bóveda recién creada, solo si la regla del HEAD propio lo permite.
    90 terminar      (de A2, que estaba en 50: tiene que ser el último, porque reinicia la web).

PIMIENTA. Clave HMAC de las huellas. Vive en BOVEDA_PIMIENTA (0600). Si ya existe y sirve, el paso está
hecho y no se toca. Si existe y no sirve, o no se puede crear, el paso falla y no la pisa.

HUELLAS. El repo de datos es propio si lo creó la bóveda (`propio.es_propio`). Entonces se regenera
`vault/huellas.json` con la pimienta nueva, descifrando con la identidad. La frase se pide en el propio
paso (no se guarda) y la clave viaja al hijo por SOPS_AGE_KEY, en el entorno, nunca en argv. Luego el
commit lo hace la bóveda (`nuevo.confirmar`), con su diario y su HEAD propio. Si el repo es conectado
(p. ej. un clon del repo de datos de la v1), NO se escribe nada en él: sus huellas son de otra pimienta y las
comparaciones (propuestas de agentes y diffs) seguirán apagadas hasta que la bóveda tenga su repo propio.

KIT. Se genera al descargarlo, con el estado actual del disco: `humano.age` (ya cifrada con la frase),
`pimienta-huellas.age` (la pimienta cifrada con age para la identidad y la de rescate), `firma-nodos.age`
si existe, y `LEEME.txt`. Va en un tar sin compresión, `boveda-kit-recuperacion-AAAA-MM-DD.tar`, con
`Content-Disposition: attachment` y `Cache-Control: no-store`. Nada del kit pasa por el diario, la
auditoría ni el log: solo consta el hecho de la descarga, sin contenido.

UNA SOLA DESCARGA. Al descargar se escribe `kit-recuperacion.json` («descargado») ANTES de responder. Una
segunda descarga se niega con 409. Se reabre solo desde la consola, como el usuario de la bóveda:

    set -a; . /etc/boveda/boveda.env; set +a
    /opt/boveda/actual/venv/bin/python -I -B -m boveda.pasos_recuperacion reabrir kit

Eso borra el estado del kit y la entrada «kit» del diario. El asistente vuelve a ofrecer la descarga (el
kit se regenera con la misma pimienta). Si la descarga se corta, es la misma salida. Solo funciona con la
bóveda sin instalar (sin la marca).

Limitación declarada: `bytes` de pyrage y de str no se pueden borrar en Python; la pimienta pasa por
memoria en claro un momento, igual que en boveda/seguridad.py.

CONSOLA CON LA BÓVEDA INSTALADA (0.3.1, docs/ROTACION.md §4 y §4.2). Dos órdenes, como root o como el usuario de la
bóveda, con el entorno de boveda.env cargado:

    python -I -B -m boveda.pasos_recuperacion kit --salida CARPETA
        regenera el kit de recuperación con el estado actual del disco. Mismas garantías que el del asistente: tar sin
        compresión, miembros 0600, LEEME, nada de su contenido en logs ni auditoría. Además, ANTES de escribir, comprueba
        que la identidad abre la pimienta del kit y que humano.age es el de disco. Sale a CARPETA, que no puede estar
        dentro del repo de datos ni del estado.
    python -I -B -m boveda.pasos_recuperacion huellas regenerar
        regenera vault/huellas.json con la pimienta VIGENTE y confirma ese fichero (y solo ese) en el repo de datos, si
        es propio. Sin valores: solo recuentos.

La identidad llega por SOPS_AGE_KEY_FILE o SOPS_AGE_KEY (la del operador), o se pide la frase sin eco. Nunca por argv.
"""
from __future__ import annotations

import contextlib
import datetime
import fcntl
import getpass
import hashlib
import io
import json
import logging
import os
import pathlib
import secrets
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

import pyrage

from flask import Response, g

from . import instalacion as INS
from . import nodos_config
from . import nuevo as N
from . import propio
from . import registros
from . import seguridad as S
from .config import Config, ErrorConfig, exigir_dueno_del_estado

log = logging.getLogger("boveda.recuperacion")
KIT_ESTADO = "kit-recuperacion.json"
PIMIENTA_MIN = 32                 # lo mismo que pide huellas.cargar_pimienta
_cerrojo_kit = threading.Lock()


class ErrorRecuperacion(Exception):
    """Un motivo para la persona. Nunca contiene un valor."""


def _hora() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _destinatarios(pub: dict) -> list:
    """Las claves públicas que cifran para la identidad y, si la hay, la de rescate. Una identidad adoptada de la
    0.2.x no tiene rescate registrado: entonces solo la humana (no se inventa una clave)."""
    return [pub["humana"]] + ([pub["rescate"]] if pub.get("rescate") else [])


def _pimienta_valida(ruta) -> bool:
    try:
        return len(ruta.read_bytes().strip()) >= PIMIENTA_MIN
    except OSError:
        return False


def _tiene_pimienta(cfg) -> bool:
    return cfg.pimienta is not None and cfg.pimienta.exists() and _pimienta_valida(cfg.pimienta)


def _es_propio(cfg) -> bool:
    return bool(cfg.datos) and propio.es_propio(cfg.diario, cfg.datos)


# ── 1. Pimienta ───────────────────────────────────────────────────────────────
def _comprobar_pimienta(ctx: INS.Ctx) -> bool:
    return _tiene_pimienta(ctx.cfg)


def _hacer_pimienta(ctx: INS.Ctx) -> INS.Resultado:
    ruta = ctx.cfg.pimienta
    if ruta is None:
        return INS.Resultado(False, "Falta BOVEDA_PIMIENTA en la configuración: sin pimienta no hay huellas.")
    ruta.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return INS.Resultado(False, "Ya hay un fichero de pimienta que no sirve: no lo piso. Revísalo en la consola.")
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(secrets.token_hex(32) + "\n")
        f.flush()
        os.fsync(f.fileno())
    return INS.Resultado(True, "Pimienta creada (0600). No se muestra: va dentro del kit de recuperación.")


def _vista_pimienta(ctx: INS.Ctx) -> dict:
    return {"existe": ctx.cfg.pimienta is not None and ctx.cfg.pimienta.exists()}


# ── 2. Claves de los nodos ────────────────────────────────────────────────────
POSPUESTO = "claves_nodos_pospuesto"          # entrada del diario: «sin nodos por ahora»
ENV_SSH = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"}


def _clave_cifrada(cfg) -> bool:
    return (cfg.estado / nodos_config.CLAVE_AGE).exists()


def _clave_pendiente(cfg) -> bool:
    return (cfg.estado / nodos_config.CLAVE_PENDIENTE).exists()


def _orden_de_nodo(publica: str) -> str:
    return ("Para fijar esta clave en cada nodo, en el nodo y como root, ejecuta: python3 -I "
            "<fuente>/boveda/conectores/instalar_nodo.py --clave-pub <clave pública de la bóveda para ese nodo> "
            "--firmante-pub <fichero con esta línea: " + publica + "> --ip-boveda <IP de la bóveda> "
            "--ct <CT> --raices <rutas>.")


def _generar_clave_firma(cfg, destinatarios: list) -> str:
    """Crea la clave de firma de los nodos y la deja CIFRADA (firma-nodos.age) para `destinatarios`. La copia en
    claro vive solo en /dev/shm (tmpfs, RAM), se sobrescribe y se borra antes de volver. Nunca en el estado.
    -> la línea pública (firma-nodos.pub)."""
    cifrada = cfg.estado / nodos_config.CLAVE_AGE
    if cifrada.exists():
        raise ErrorRecuperacion("ya hay una clave de firma cifrada: no se pisa")
    if not nodos_config._en_tmpfs(nodos_config.TMPFS):
        raise ErrorRecuperacion("/dev/shm no es tmpfs: no genero la clave en un sitio que pueda ir a disco")
    unicos = list(dict.fromkeys(d.strip() for d in destinatarios if d and d.strip()))
    if len(unicos) < 2:
        raise ErrorRecuperacion("hacen falta dos destinatarios: la identidad y la de rescate")
    try:
        receptores = [pyrage.x25519.Recipient.from_str(d) for d in unicos]
    except Exception:                                  # noqa: BLE001 - sin detalle
        raise ErrorRecuperacion("un destinatario no es una clave pública age válida") from None
    d = tempfile.mkdtemp(prefix="boveda-clave-", dir=nodos_config.TMPFS)
    try:
        ruta = os.path.join(d, "clave")
        r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "boveda-firma-nodos", "-f", ruta],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, env=ENV_SSH)
        if r.returncode != 0:
            raise ErrorRecuperacion("ssh-keygen no pudo crear la clave de firma")
        clave = bytearray(open(ruta, "rb").read())
        try:
            cifrado = pyrage.encrypt(bytes(clave), receptores)
        finally:
            S.borrar(clave)
        publica = open(ruta + ".pub", encoding="ascii").read().strip()
        if not publica.startswith("ssh-ed25519 "):
            raise ErrorRecuperacion("la clave creada no es ed25519")
    finally:
        for nombre in os.listdir(d):
            nodos_config._borrar(os.path.join(d, nombre))
        os.rmdir(d)
    nodos_config._escribir(cifrada, cifrado, 0o600)
    nodos_config._escribir(cfg.estado / nodos_config.CLAVE_PUB, (publica + "\n").encode("ascii"), 0o644)
    return publica


def _pospuesto(cfg) -> bool:
    return INS.leer_diario(cfg)["pasos"].get(POSPUESTO, {}).get("estado") == "pospuesto"


def _comprobar_nodos(ctx: INS.Ctx) -> bool:
    if _clave_pendiente(ctx.cfg):
        return False
    return _clave_cifrada(ctx.cfg) or _pospuesto(ctx.cfg)


def _hacer_nodos(ctx: INS.Ctx) -> INS.Resultado:
    """Tres caminos: cifrar la pendiente que dejó el guion de Proxmox; generar la clave ya cifrada; o «sin nodos
    por ahora», anotado en el diario y retomable con `retomar nodos`. Siempre sale con la clave pública."""
    cfg = ctx.cfg
    pub = INS.leer_claves(cfg)
    if pub is None:
        return INS.Resultado(False, "Falta la identidad (paso anterior).")
    if _clave_pendiente(cfg):
        try:
            publica = nodos_config.cifrar_clave_pendiente(cfg.estado, _destinatarios(pub))
        except nodos_config.ErrorNodos as e:
            return INS.Resultado(False, str(e))
        if _clave_pendiente(cfg):
            return INS.Resultado(False, "La clave pendiente sigue en su sitio: no la doy por cifrada.")
        return INS.Resultado(True, f"Clave de firma cifrada (la dejó el guion de Proxmox). Pública: {publica}. "
                                   + _orden_de_nodo(publica))
    if ctx.form.get("accion") == "posponer":
        if _clave_cifrada(cfg):
            return INS.Resultado(True, "Ya hay clave de firma cifrada: no hay nada que posponer.")
        INS.anotar(cfg, POSPUESTO, "pospuesto")
        return INS.Resultado(True, "Sin nodos por ahora: queda anotado en el diario. Se retoma después con "
                                   "`python -I -B -m boveda.pasos_recuperacion retomar nodos`.")
    if _clave_cifrada(cfg):
        return INS.Resultado(True, "La clave de firma de los nodos ya estaba cifrada.")
    try:
        publica = _generar_clave_firma(cfg, _destinatarios(pub))
    except (ErrorRecuperacion, nodos_config.ErrorNodos) as e:
        return INS.Resultado(False, str(e))
    return INS.Resultado(True, f"Clave de firma creada y cifrada para la identidad y el rescate (nunca en claro en "
                               f"disco). Pública: {publica}. " + _orden_de_nodo(publica))


def _vista_nodos(ctx: INS.Ctx) -> dict:
    return {"pospuesto": _pospuesto(ctx.cfg), "cifrada": _clave_cifrada(ctx.cfg)}


def retomar_nodos(cfg) -> str:
    """Genera la clave de firma más tarde (p. ej. tras «sin nodos por ahora»). Solo si no hay ninguna."""
    if _clave_cifrada(cfg) or _clave_pendiente(cfg):
        raise ErrorRecuperacion("ya hay una clave de firma: no se pisa")
    pub = INS.leer_claves(cfg)
    if pub is None:
        raise ErrorRecuperacion("falta la identidad de la bóveda (no hay claves públicas en el estado)")
    publica = _generar_clave_firma(cfg, _destinatarios(pub))
    _quitar_del_diario(cfg, POSPUESTO)
    return "Clave de firma creada y cifrada. Pública: " + publica + ". " + _orden_de_nodo(publica)


# ── 3. Huellas ────────────────────────────────────────────────────────────────
AVISO_CONECTADO = ("El repo de datos es conectado (no lo creó la bóveda): aquí no escribo nada en él. Sus "
                   "huellas son de otra pimienta, así que las comparaciones (propuestas de agentes y diffs) seguirán "
                   "apagadas hasta que la bóveda tenga su repo propio.")


def _sello(cfg) -> str | None:
    if not _tiene_pimienta(cfg):
        return None
    return S.hp("pimienta", cfg.pimienta.read_bytes().strip())[:8]


def _comprobar_huellas(ctx: INS.Ctx) -> bool:
    cfg = ctx.cfg
    if not _es_propio(cfg):
        return True                       # conectado: nada que escribir (la vista lo explica)
    sello = _sello(cfg)
    if sello is None:
        return False
    try:
        h = json.loads((cfg.datos / N.RUTAS_POR_DEFECTO["huellas"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(h, dict) and h.get("pimienta") == sello


# El hijo del generador: `-I` (sin site de usuario, ni PYTHON*, ni cwd en sys.path). Como `-I` no mira el cwd, `boveda`
# se pone delante en sys.path desde FUERA (argv[1]): la carpeta que contiene el paquete que corre esta web. Así el
# paso no depende de si el venv tiene `boveda` instalado (un `uv venv` con solo las dependencias, por ejemplo).
_ARRANQUE_HUELLAS = ("import runpy, sys; sys.path.insert(0, sys.argv[1]); "
                     "sys.argv = ['huellas_cli', '--regenerar']; "
                     "runpy.run_module('boveda.motor.vault.huellas_cli', run_name='__main__', alter_sys=True)")


def orden_huellas(raiz: str) -> list:
    return [sys.executable, "-I", "-B", "-c", _ARRANQUE_HUELLAS, raiz]


def _regenerar_huellas(cfg, claves: bytearray) -> None:
    """Lanza el generador de la bóveda (boveda.motor.vault.huellas_cli) con la identidad en el entorno."""
    import boveda  # el paquete que corre esta web: el mismo código que tendrá el hijo
    raiz = str(pathlib.Path(boveda.__file__).resolve().parent.parent)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
           "HOME": os.environ.get("HOME", "/nonexistent"), "BOVEDA_DATOS": str(cfg.datos),
           "BOVEDA_PIMIENTA": str(cfg.pimienta), "SOPS_AGE_KEY_FILE": "/nonexistent",
           "SOPS_AGE_KEY": bytes(claves).decode("ascii")}
    try:
        r = subprocess.run(orden_huellas(raiz), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        raise ErrorRecuperacion("no pude lanzar la regeneración de las huellas") from None
    finally:
        env.clear()
    if r.returncode != 0:
        # La salida del hijo no se enseña: solo recuentos y nombres, pero aun así no sale de aquí.
        raise ErrorRecuperacion("la regeneración de las huellas falló: el repo de datos no se ha confirmado")


def _hacer_huellas(ctx: INS.Ctx) -> INS.Resultado:
    cfg = ctx.cfg
    if not _es_propio(cfg):
        return INS.Resultado(True, AVISO_CONECTADO)
    if _sello(cfg) is None:
        return INS.Resultado(False, "Falta la pimienta (paso anterior).")
    frase = ctx.form.get("frase", "")
    if not frase:
        return INS.Resultado(False, "Escribe la frase de la identidad: hace falta para descifrar el repo. No se guarda.")
    try:
        # Con el límite de intentos de la entrada (la frase es lo que protege la identidad).
        claves = INS.abrir_con_limite(ctx, cfg.identidad.read_bytes(), frase)
    except INS.ErrorFrase as e:
        return INS.Resultado(False, str(e))
    except OSError:
        return INS.Resultado(False, "No puedo leer la identidad.")
    try:
        _regenerar_huellas(cfg, claves)
    except ErrorRecuperacion as e:
        return INS.Resultado(False, str(e))
    finally:
        S.borrar(claves)
    try:
        N.confirmar(cfg.datos, "bóveda: huellas regeneradas con la pimienta de la instalación",
                    diario=cfg.diario, por="asistente", creacion=False)
    except N.ErrorNuevo as e:
        return INS.Resultado(False, str(e))
    return INS.Resultado(True, "Huellas regeneradas con la pimienta nueva y confirmadas en el repo de datos.")


def _vista_huellas(ctx: INS.Ctx) -> dict:
    return {"propio": _es_propio(ctx.cfg)}


# ── 4. Kit de recuperación ────────────────────────────────────────────────────
def _kit_estado(cfg) -> dict:
    try:
        datos = json.loads((cfg.estado / KIT_ESTADO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return datos if isinstance(datos, dict) else {}


def _kit_descargado(cfg) -> bool:
    return bool(_kit_estado(cfg).get("descargado"))


def _falta_para_el_kit(cfg) -> str | None:
    if not _tiene_pimienta(cfg):
        return "falta la pimienta (paso anterior)"
    if INS.leer_claves(cfg) is None or cfg.identidad is None or not cfg.identidad.exists():
        return "falta la identidad (paso anterior)"
    return None


def _leeme(fecha: str, firma: bool) -> str:
    lineas = [
        f"KIT DE RECUPERACIÓN DE LA BÓVEDA ({fecha})",
        "",
        "Contenido:",
        "- humano.age: la identidad de la bóveda, cifrada con tu frase.",
        "- pimienta-huellas.age: la pimienta de las huellas, cifrada para la identidad y para la clave de rescate.",
    ]
    if firma:
        lineas.append("- firma-nodos.age: la clave de firma de la configuración de los nodos, cifrada para la "
                      "identidad y el rescate.")
    lineas += [
        "",
        "Cómo restaurar (con age, https://age-encryption.org):",
        "",
        "1. Identidad: copia humano.age a la ruta de BOVEDA_IDENTIDAD. No hace falta descifrarla para copiarla.",
        "2. Pimienta: con tu frase, saca la identidad a un fichero de trabajo (age -d humano.age > identidad.txt),",
        "   y después: age -d -i identidad.txt pimienta-huellas.age > pimienta-huellas",
        "   Ponla en BOVEDA_PIMIENTA con permisos 0600. Borra identidad.txt al acabar.",
        "   Con la clave de rescate sirve igual (age -d -i rescate.txt ...).",
    ]
    if firma:
        lineas += ["3. Firma de nodos: copia firma-nodos.age a BOVEDA_ESTADO/firma-nodos.age. No hace falta",
                   "   descifrarla para copiarla."]
    lineas += [
        "4. Clave de rescate: NO está en este kit. Se mostró una sola vez al crear la bóveda; guárdala aparte.",
        "",
        "Guarda este kit fuera de la instalación (un gestor de contraseñas, un USB...). Quien tenga el kit y la frase puede",
        "descifrar la pimienta.",
        "",
    ]
    return "\n".join(lineas)


def _kit(cfg) -> tuple[str, bytes]:
    """-> (nombre del fichero, bytes del tar). No escribe nada en disco."""
    pub = INS.leer_claves(cfg)
    hoy = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    pim = bytearray(cfg.pimienta.read_bytes().strip())
    try:
        receptores = [pyrage.x25519.Recipient.from_str(k) for k in _destinatarios(pub)]
        pim_cifrada = pyrage.encrypt(bytes(pim), receptores)
    finally:
        S.borrar(pim)
    firma = cfg.estado / nodos_config.CLAVE_AGE
    miembros = {
        "humano.age": cfg.identidad.read_bytes(),
        "pimienta-huellas.age": pim_cifrada,
        "LEEME.txt": _leeme(hoy, firma.exists()).encode("utf-8"),
    }
    if firma.exists():
        miembros["firma-nodos.age"] = firma.read_bytes()
    raiz = f"boveda-kit-recuperacion-{hoy}"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:          # sin compresión
        for nombre, datos in miembros.items():
            info = tarfile.TarInfo(name=f"{raiz}/{nombre}")
            info.size = len(datos)
            info.mode = 0o600
            info.mtime = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
            tar.addfile(info, io.BytesIO(datos))
    return f"{raiz}.tar", buf.getvalue()


def _marcar_descargado(cfg) -> None:
    INS._escribir_privado(cfg.estado / KIT_ESTADO, json.dumps({"descargado": _hora()}))


def _comprobar_kit(ctx: INS.Ctx) -> bool:
    return INS.hecho_en_diario(ctx.cfg, "kit")


def _hacer_kit(ctx: INS.Ctx) -> INS.Resultado:
    """Solo confirma. La descarga es la ruta POST /instalar/kit/descargar."""
    if not _kit_descargado(ctx.cfg):
        return INS.Resultado(False, "Antes descarga el kit (botón de arriba). Solo se da una vez.")
    if ctx.form.get("confirmo") != "si":
        return INS.Resultado(False, "Marca la casilla: confirma que el kit está guardado fuera de este servidor.")
    return INS.Resultado(True, "Kit confirmado. Sin él, una identidad perdida se lleva también la pimienta.")


def _vista_kit(ctx: INS.Ctx) -> dict:
    cfg = ctx.cfg
    return {"falta": _falta_para_el_kit(cfg), "descargado": _kit_descargado(cfg),
            "firma": (cfg.estado / nodos_config.CLAVE_AGE).exists()}


def kit_descargar():
    """POST /instalar/kit/descargar: el kit, una sola vez. Con sesión autorizada y CSRF (un GET se
    consumiría con un prefetch o un enlace)."""
    s = INS._exigir_autorizada()
    INS._csrf_o_403(s)
    cfg = INS._cfg()
    paso = INS.paso_por_nombre("kit")
    with _cerrojo_kit:
        if _kit_descargado(cfg):
            INS._auditar("instalar-kit-negado")
            return INS._vista_de_paso(s, paso, INS.Ctx(cfg, g.quien), codigo=409,
                                      aviso="El kit ya se descargó. Si lo has perdido, pide que reabran el paso desde la consola.")
        falta = _falta_para_el_kit(cfg)
        if falta:
            return INS._vista_de_paso(s, paso, INS.Ctx(cfg, g.quien), codigo=409, aviso=f"Aún no: {falta}.")
        try:
            nombre, datos = _kit(cfg)
        except Exception as e:                       # noqa: BLE001 - sin detalle: puede llevar rutas o claves
            log.error("kit de recuperación no generado (%s)", type(e).__name__)
            return INS._vista_de_paso(s, paso, INS.Ctx(cfg, g.quien), codigo=500,
                                      aviso="No pude generar el kit. Revisa la identidad y la pimienta en la consola.")
        _marcar_descargado(cfg)                    # ANTES de responder: una segunda petición ya no lo recibe
    INS._auditar("instalar-kit-descargado")
    g.pagina_arranque = True                       # app.py deja estas cabeceras como están
    resp = Response(datos, mimetype="application/x-tar")
    resp.headers["Content-Disposition"] = f'attachment; filename="{nombre}"'
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


INS.bp.add_url_rule("/kit/descargar", endpoint="kit_descargar", view_func=kit_descargar, methods=["POST"])


# ── 5. Anclar ─────────────────────────────────────────────────────────────────
def _comprobar_anclar(ctx: INS.Ctx) -> bool:
    return INS.hecho_en_diario(ctx.cfg, "anclar")


def _hacer_anclar(ctx: INS.Ctx) -> INS.Resultado:
    """Ancla con la misma función que el arranque (ARR.anclar_recien_creada): solo acepta el HEAD de los datos
    que escribió la bóveda (el diario), y solo con el motor verificado. Si no cumple, no ancla NADA y Salud
    pide aceptar el repo como hasta ahora. Nunca falla el paso por esto."""
    from . import arranque as ARR
    from .motor.paquete import MotorPaquete
    cfg = ctx.cfg
    try:
        motor = MotorPaquete(cfg)
        anclada = ARR.anclar_recien_creada(motor, cfg)
    except Exception:                                   # noqa: BLE001 - el ancla es opcional: no tumba la instalación
        log.exception("no se pudo anclar en la instalación")
        anclada = False
    if anclada:
        return INS.Resultado(True, "Bóveda anclada: no hace falta aceptar nada.")
    return INS.Resultado(True, "No la he anclado: Salud pedirá aceptar el repo de datos, como hasta ahora.")


# ── Reabrir (consola) ─────────────────────────────────────────────────────────
def _quitar_del_diario(cfg, nombre: str) -> None:
    datos = INS.leer_diario(cfg)
    datos["pasos"].pop(nombre, None)
    INS._escribir_privado(cfg.estado / INS.DIARIO, json.dumps(datos, ensure_ascii=False, indent=1))


def reabrir(cfg, nombre: str) -> str:
    if nombre != "kit":
        raise ErrorRecuperacion("solo se puede reabrir el paso «kit»")
    if cfg.marca is not None and cfg.marca.exists():
        raise ErrorRecuperacion("la bóveda ya está instalada: no hay asistente que reabrir")
    (cfg.estado / KIT_ESTADO).unlink(missing_ok=True)
    _quitar_del_diario(cfg, "kit")
    return "Kit reabierto: la próxima descarga lo genera de nuevo y hará falta confirmarlo otra vez."


# ── Consola con la bóveda instalada: kit y huellas (0.3.1) ───────────────────────────────────────────
def _hay_terminal() -> bool:
    """¿La entrada estándar es un terminal? Solo entonces `getpass` pide la frase sin eco."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (OSError, ValueError):
        return False


def identidad_de_consola(cfg) -> bytearray:
    """La identidad para una orden de consola: la del entorno (SOPS_AGE_KEY_FILE o SOPS_AGE_KEY, la del operador), o la
    frase pedida sin eco y sin guardarla. Nunca llega por argv."""
    claves = nodos_config._identidad_de_entorno()
    if claves is not None:
        return claves
    if not _hay_terminal():
        # getpass sin terminal lee de stdin CON eco (la frase quedaría en la pantalla o en un fichero): no se pide.
        raise ErrorRecuperacion("sin terminal no pido la frase: lanza la orden desde una consola interactiva, o da la "
                                "identidad con SOPS_AGE_KEY_FILE")
    frase = getpass.getpass("Frase de la identidad (no se guarda): ")
    try:
        return S.abrir_identidad(cfg.identidad.read_bytes(), frase)
    except S.ContrasenaIncorrecta:
        raise ErrorRecuperacion("frase incorrecta") from None
    except OSError:
        raise ErrorRecuperacion("no puedo leer la identidad") from None


def _identidades(claves: bytearray) -> list:
    ids = []
    for linea in bytes(claves).splitlines():
        if linea.startswith(b"AGE-SECRET-KEY-"):
            ids.append(pyrage.x25519.Identity.from_str(linea.decode("ascii")))
    if not ids:
        raise ErrorRecuperacion("la identidad dada no tiene ninguna clave age")
    return ids


def _dentro(ruta: pathlib.Path, raiz: pathlib.Path) -> bool:
    try:
        ruta.resolve().relative_to(raiz.resolve())
        return True
    except ValueError:
        return False


def _miembros_del_tar(datos: bytes) -> dict:
    with tarfile.open(fileobj=io.BytesIO(datos)) as t:
        return {m.name.split("/", 1)[1]: t.extractfile(m).read() for m in t.getmembers() if m.isfile()}


def kit_consola(cfg, claves: bytearray, salida: pathlib.Path) -> pathlib.Path:
    """El kit con el estado de la bóveda instalada, escrito en `salida`. Antes de escribir, el kit se VERIFICA con la
    identidad dada: la pimienta que trae se abre con ella y da la pimienta de disco; humano.age es el de disco; y, si
    existe, firma-nodos.age también. Si algo no cuadra, no se escribe nada. Escritura por enlace duro (sin sobrescribir)
    desde un temporal de 0600. No marca el kit del asistente (`kit-recuperacion.json`): eso es de la instalación."""
    exigir_dueno_del_estado(cfg.estado)
    falta = _falta_para_el_kit(cfg)
    if falta:
        raise ErrorRecuperacion(f"no hay kit que regenerar: {falta}")
    salida = pathlib.Path(salida)
    if not salida.is_dir():
        raise ErrorRecuperacion("la carpeta de salida no existe")
    for zona in (cfg.datos, cfg.estado):
        if zona and _dentro(salida, pathlib.Path(zona)):
            raise ErrorRecuperacion("la carpeta de salida está dentro del repo de datos o del estado: el kit no puede "
                                    "quedar al alcance de la bóveda")
    ids = _identidades(claves)
    pub = INS.leer_claves(cfg)
    if pub is None or pub["humana"] not in {str(i.to_public()) for i in ids}:
        raise ErrorRecuperacion("la identidad dada no es la de esta bóveda")
    nombre, datos = _kit(cfg)
    miembros = _miembros_del_tar(datos)
    try:
        pim = pyrage.decrypt(miembros["pimienta-huellas.age"], ids)
    except Exception:  # noqa: BLE001 - sin el texto del error
        raise ErrorRecuperacion("la identidad no abre la pimienta del kit") from None
    if pim != cfg.pimienta.read_bytes().strip():
        raise ErrorRecuperacion("la pimienta del kit no es la de disco: no se escribe el kit")
    if miembros["humano.age"] != cfg.identidad.read_bytes():
        raise ErrorRecuperacion("humano.age no es el de disco: no se escribe el kit")
    firma = cfg.estado / nodos_config.CLAVE_AGE
    if firma.exists() and miembros.get("firma-nodos.age") != firma.read_bytes():
        raise ErrorRecuperacion("firma-nodos.age no es el de disco: no se escribe el kit")
    destino = salida / nombre
    if os.path.lexists(destino):
        raise ErrorRecuperacion(f"ya hay un kit de hoy en {salida}: quítalo o elige otra carpeta")
    tmp = salida / f".kit-{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
            f.flush()
            os.fsync(f.fileno())
        os.link(tmp, destino)                 # falla si existe: nunca se sobrescribe un kit
    finally:
        os.unlink(tmp)
    registros.Auditoria(cfg.auditoria).anotar("kit-regenerado", "consola", resultado="ok")
    return destino


@contextlib.contextmanager
def _cerrojo_de_consola(cfg, quien: str):
    """El cerrojo del motor (`cfg.cerrojo`, el mismo que toma la web): un solo escritor a la vez. Si otro lo tiene, se
    niega con quién lo tiene. Quien no lo consigue no toca el marcado del dueño (no trunca lo que escribió el otro)."""
    ruta = pathlib.Path(cfg.cerrojo)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(ruta, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            dueno = os.pread(fd, 200, 0).decode(errors="replace").strip() or "desconocido"
            raise ErrorRecuperacion(f"la bóveda está ocupada por: {dueno}") from None
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{quien} desde {time.strftime('%F %T')} (pid {os.getpid()})".encode(), 0)
        try:
            yield
        finally:
            os.ftruncate(fd, 0)
    finally:
        os.close(fd)                      # cerrar el descriptor suelta el flock


def regenerar_huellas_consola(cfg, claves: bytearray, *, por: str = "consola") -> str:
    """`vault/huellas.json` con la pimienta VIGENTE, y el commit de ese fichero (solo ese) en el repo de datos.

    Solo en un repo que la bóveda creó (el diario, `repo-propio`: la marca de `boveda.yaml` no basta), con el HEAD que
    la bóveda escribió (`propio.head_aceptable`, como la web), con el cerrojo del motor y con git desarmado (sin hooks,
    sin configuración global ni de sistema). Sin valores: el hijo solo escribe el fichero, y aquí solo se dan recuentos
    y el commit. Límite: quien pueda escribir en el estado (el uid `boveda`, o root) puede falsificar el diario; eso ya
    es la bóveda entera (docs/MODELO-DE-AMENAZAS.md, §5)."""
    exigir_dueno_del_estado(cfg.estado)
    if not cfg.datos or not propio.creado(cfg.diario, cfg.datos):
        raise ErrorRecuperacion("el repo de datos no es propio (es conectado o no lo creó la bóveda): sus huellas no se "
                                "regeneran desde aquí")
    if not _tiene_pimienta(cfg):
        raise ErrorRecuperacion("falta la pimienta vigente (BOVEDA_PIMIENTA)")
    _identidades(claves)                      # la identidad tiene que parecer una identidad antes de lanzar nada
    datos = pathlib.Path(cfg.datos)
    rel = "vault/huellas.json"
    with _cerrojo_de_consola(cfg, "huellas regenerar"):
        head_previo = N.git_desarmado(datos, "rev-parse", "HEAD").stdout.strip()
        if not propio.head_aceptable(cfg.diario, datos, head_previo):
            raise ErrorRecuperacion("el HEAD de los datos no lo escribió la bóveda: no se regeneran sus huellas; "
                                    "revísalo y acéptalo en Resumen › Revisar y aceptar")
        _regenerar_huellas(cfg, claves)
        N.git_desarmado(datos, "add", "--", rel)
        if N.git_desarmado(datos, "diff", "--cached", "--quiet", "--", rel).returncode == 0:
            return "huellas al día con la pimienta vigente: no hay nada que confirmar"
        r = N.git_desarmado(datos, "commit", "-q", "-m", "huellas: regeneradas con la pimienta vigente (sin valores)",
                            "--", rel)
        if r.returncode != 0:
            raise ErrorRecuperacion("no se pudo confirmar vault/huellas.json en el repo de datos")
        head = N.git_desarmado(datos, "rev-parse", "HEAD").stdout.strip()
        propio.registrar_head(cfg.diario, datos, head, por)
    return f"huellas regeneradas con la pimienta vigente; commit {head[:12]}"


USO = ("uso: python -I -B -m boveda.pasos_recuperacion {reabrir kit | retomar nodos | kit --salida CARPETA | "
       "huellas regenerar}")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv not in (["reabrir", "kit"], ["retomar", "nodos"], ["huellas", "regenerar"]) and not (
            len(argv) == 3 and argv[:2] == ["kit", "--salida"]):
        print(USO, file=sys.stderr)
        return 2
    try:
        cfg = Config.desde_entorno()
        if argv[0] in ("kit", "huellas"):
            exigir_dueno_del_estado(cfg.estado)   # antes de pedir la frase: como root, ni eso
        if argv[0] == "kit":
            claves = identidad_de_consola(cfg)
            try:
                destino = kit_consola(cfg, claves, pathlib.Path(argv[2]))
            finally:
                S.borrar(claves)
            print(f"kit de recuperación en {destino} ({destino.stat().st_size} bytes, "
                  f"sha256 {hashlib.sha256(destino.read_bytes()).hexdigest()[:16]})")
        elif argv[0] == "huellas":
            claves = identidad_de_consola(cfg)
            try:
                print(regenerar_huellas_consola(cfg, claves))
            finally:
                S.borrar(claves)
        else:
            print(reabrir(cfg, "kit") if argv[0] == "reabrir" else retomar_nodos(cfg))
    except (ErrorRecuperacion, ErrorConfig, nodos_config.ErrorNodos) as e:
        print(f"boveda: {e}", file=sys.stderr)
        return 1
    return 0


# ── Registro ──────────────────────────────────────────────────────────────────
INS.registrar(INS.Paso("pimienta", "Pimienta de las huellas", _comprobar_pimienta, _hacer_pimienta,
                       "instalar/paso_pimienta.html", _vista_pimienta, orden=60))
INS.registrar(INS.Paso("claves_nodos", "Clave de firma de los nodos", _comprobar_nodos, _hacer_nodos,
                       "instalar/paso_claves_nodos.html", _vista_nodos, rehacible=True, orden=62))
INS.registrar(INS.Paso("huellas", "Huellas del repo de datos", _comprobar_huellas, _hacer_huellas,
                       "instalar/paso_huellas.html", _vista_huellas, orden=64))
INS.registrar(INS.Paso("kit", "Kit de recuperación", _comprobar_kit, _hacer_kit,
                       "instalar/paso_kit.html", _vista_kit, orden=66))
INS.registrar(INS.Paso("anclar", "Anclar la bóveda", _comprobar_anclar, _hacer_anclar,
                       "instalar/paso_anclar.html", orden=80))


if __name__ == "__main__":
    sys.exit(main())
