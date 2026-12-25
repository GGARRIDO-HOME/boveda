"""El ayudante con root de la bóveda (0.3.0, fase A1). Ver docs/INSTALADOR-WEB.md §2.

Es el único proceso con root que habla con la web. Corre como `boveda-ayudante.service` (python -I -B -m
boveda.ayudante), activado por `boveda-ayudante.socket`, y atiende UNA petición por conexión:

  - solo llaman el uid de `boveda` y el de root (SO_PEERCRED); cualquier otro se corta sin leer nada;
  - la petición se valida con `ayudante_protocolo` (lista cerrada de verbos, argumentos enteros);
  - cada llamada deja una línea en la auditoría (verbo, NOMBRES de argumentos, uid, resultado). Sin valores.
    Si no se puede escribir la auditoría, no se ejecuta nada.

Consola de root (nunca por el socket): `boveda-ayudante nuevo-codigo`, `reabrir`, `marcar`, `volver` y `acceso`.

MODO PRUEBA. Las rutas de root y el socket se cambian SOLO con `--prueba`, y nunca como root:
BOVEDA_AYUDANTE_ETC, _OPT, _LIB, _LOG y _MARCA; `--socket RUTA`; `--uid N` (uid extra que puede llamar).
Sin `--prueba` esas variables se ignoran: la unidad de producción no las usa aunque alguien las ponga.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import hmac
import json
import os
import pathlib
import pwd
import re
import secrets
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass

from . import ayudante_protocolo as P
from . import frente as FR
from . import funnel as F

ETC = pathlib.Path("/etc/boveda")
OPT = pathlib.Path("/opt/boveda")
LIB = pathlib.Path("/var/lib/boveda")
LOG = pathlib.Path("/var/log/boveda-ayudante.jsonl")
# Las mismas rutas que la web de la fase D (boveda/versiones_web.py): tests/test_ayudante_instalar.py lo vigila.
DESCARGAS_CLON = LIB / "descargas" / "boveda.git"      # clon que mantiene la web (BOVEDA_DESCARGAS)
PAQUETES_DESCARGAS = LIB / "descargas" / "paquetes"    # ruedas por etiqueta (fase D las baja más tarde)
FIRMANTES = ETC / "allowed_signers"                    # firmante fijado (BOVEDA_FIRMANTES)
# Los binarios se buscan en el PATH de producción (systemd da uno mínimo). En pruebas, el del proceso.
RUTA_BIN = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PUERTO_WEB = 8470
URL_WEB = f"http://127.0.0.1:{PUERTO_WEB}"
UNIDAD_WEB = "boveda.service"
MAX_INTENTOS = 5
VIDA_CODIGO = 30 * 60
TIEMPO_LECTURA = 5.0
TIEMPO_RESPUESTA = 30.0
PLAZO_INSTALAR = 1800
ORDENES_CONSOLA = ("nuevo-codigo", "reabrir", "marcar", "volver", "acceso")
# Plazos de instalar_version, en segundos. Su suma tiene que caber en P.TIEMPO_VERBO (lo prueba
# test_el_presupuesto_del_ayudante_cabe_en_lo_que_espera_la_web).
PLAZO_PREPARAR = 120   # git init del repo nuevo
PLAZO_FETCH = 300      # traer la etiqueta del paquete (git bundle) copiado
# Pausa entre enviar la respuesta y reiniciar la web: sin ella, systemd para la web mientras esta todavía
# escribe su propia respuesta al navegador, y la persona ve una conexión cortada en el último paso.
PAUSA_REINICIO = 3.0
# Topes de las ruedas que se copian (las baja la web): número, tamaño de cada una y tamaño total.
MAX_BUNDLE = 100 * 1024 * 1024   # el `git bundle` de una etiqueta (la web lo deja en descargas/bundles/)
MAX_RUEDAS = 300
MAX_RUEDA = 50 * 1024 * 1024
MAX_RUEDAS_TOTAL = 400 * 1024 * 1024

# Git sin nada que ejecute, en las órdenes que lanza el ayudante. Estos -c desarman lo que ejecuta el CLIENTE (git
# en el repo de origen, que es nuevo y vacío). Lo que llega del paquete (un `git bundle` copiado por root) no trae
# configuración que git ejecute: se lee como fichero, sin upload-pack ni configuración de ningún repo ajeno. La
# defensa de la configuración GLOBAL del proceso es el entorno de `_git` (GIT_CONFIG_GLOBAL=/dev/null).
# Prueba: test_el_fetch_del_ayudante_no_ejecuta_un_hook_de_configuracion_global.
GIT_NEUTRO = [
    "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.pager=cat",
    "-c", "core.sshCommand=ssh", "-c", "core.askPass=", "-c", "credential.helper=",
    "-c", "uploadpack.packObjectsHook=/bin/false", "-c", "diff.external=",
    "-c", "gpg.program=/bin/false", "-c", "gpg.openpgp.program=/bin/false", "-c", "gpg.x509.program=/bin/false",
    # Lo que llega del paquete se comprueba al recibirlo (objetos malformados, árboles con nombres raros).
    "-c", "fetch.fsckObjects=true",
]


class ErrorVerbo(Exception):
    """Un verbo que no se puede cumplir. El texto se enseña a la persona: nunca repite un valor."""


class ErrorConfig(RuntimeError):
    """El ayudante no puede arrancar (o la consola no puede correr) con estas opciones."""


@dataclass(frozen=True)
class Rutas:
    etc: pathlib.Path = ETC
    opt: pathlib.Path = OPT
    lib: pathlib.Path = LIB
    log: pathlib.Path = LOG
    marca: pathlib.Path | None = None

    def __post_init__(self):
        if self.marca is None:
            object.__setattr__(self, "marca", self.etc / "instalada")

    @property
    def env(self) -> pathlib.Path:
        return self.etc / "boveda.env"

    @property
    def codigo(self) -> pathlib.Path:
        return self.etc / "instalacion.codigo"

    @property
    def identidad(self) -> pathlib.Path:
        return self.lib / "humano.age"

    @property
    def descargas(self) -> pathlib.Path:
        return self.lib / "descargas" / "boveda.git"

    @property
    def actual(self) -> pathlib.Path:
        return self.opt / "actual"

    @property
    def versiones(self) -> pathlib.Path:
        return self.opt / "versiones"

    @property
    def suelo(self) -> pathlib.Path:
        """La versión mínima que la web puede pedir (la escribe instalar.sh al subir; bajarla es cosa de la consola)."""
        return self.etc / "version-minima"

    @classmethod
    def de(cls, prueba: bool) -> "Rutas":
        """Producción: las rutas de root, sin mirar el entorno. Solo con `--prueba` se leen las variables."""
        if not prueba:
            return cls()

        def ruta(nombre: str, defecto: pathlib.Path) -> pathlib.Path:
            crudo = os.environ.get(f"BOVEDA_AYUDANTE_{nombre}", "").strip()
            return pathlib.Path(crudo) if crudo else defecto

        etc = ruta("ETC", ETC)
        return cls(etc=etc, opt=ruta("OPT", OPT), lib=ruta("LIB", LIB), log=ruta("LOG", LOG),
                   marca=ruta("MARCA", etc / "instalada"))


def generar_codigo() -> str:
    """Un código de instalación con el alfabeto y el formato de ayudante_protocolo (~80 bits)."""
    return "-".join("".join(secrets.choice(P.ALFABETO_CODIGO) for _ in range(4)) for _ in range(4))


def uid_del_llamante(conn) -> int | None:
    """El uid del otro extremo del socket Unix (SO_PEERCRED). None si no se puede saber."""
    try:
        _pid, uid, _gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                                              struct.calcsize("3i")))
    except OSError:
        return None
    return uid


def uids_de_sistema(prueba: bool, extra=()) -> frozenset:
    """Quién puede llamar: root y el usuario `boveda`. En pruebas, además los que se indiquen."""
    uids = {0}
    try:
        uids.add(pwd.getpwnam("boveda").pw_uid)
    except KeyError:
        if not prueba:
            raise ErrorConfig("no existe el usuario boveda: el ayudante no arranca sin él") from None
    uids.update(extra)
    return frozenset(uids)


def _lineas(datos: bytes) -> list[bytes]:
    partes = datos.split(b"\n")
    lineas = [p + b"\n" for p in partes[:-1]]
    if partes[-1]:
        lineas.append(partes[-1])
    return lineas


def _fsync_dir(carpeta: pathlib.Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(carpeta, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _escribir_atomico(ruta: pathlib.Path, datos: bytes, modo: int) -> None:
    """Escribe en un fichero nuevo del mismo directorio, con el modo dado, y lo cambia de una vez."""
    tmp = ruta.with_name(f".{ruta.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, modo)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, modo)
        os.replace(tmp, ruta)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    _fsync_dir(ruta.parent)


# El criterio de funnel es el de boveda/funnel.py (hay_funnel), el mismo que el guion del nodo: un solo sitio.
# Prueba: tests/test_funnel.py y los mutantes de 030-cierre.


def _serve_activo(obj) -> bool:
    """¿`tailscale serve` manda el 443 de esta máquina a la web (127.0.0.1:8470)?"""
    web = obj.get("Web") if isinstance(obj, dict) else None
    if not isinstance(web, dict):
        return False
    for hostport, entrada in web.items():
        if not str(hostport).endswith(":443") or not isinstance(entrada, dict):
            continue
        handlers = entrada.get("Handlers")
        if isinstance(handlers, dict) and any(isinstance(h, dict) and h.get("Proxy") == URL_WEB
                                              for h in handlers.values()):
            return True
    return False


def _verificada(verificado: pathlib.Path, etiqueta: str) -> bool:
    try:
        lineas = verificado.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    return f"etiqueta={etiqueta}" in lineas


def _orden_version(etiqueta: str) -> tuple:
    """vX.Y.Z -> (X, Y, Z), para comparar. La etiqueta ya viene validada por RE_ETIQUETA."""
    return tuple(int(x) for x in etiqueta[1:].split("."))


def _ultima_linea(texto: bytes | str) -> str:
    if isinstance(texto, bytes):
        texto = texto.decode("utf-8", "replace")
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]
    return (lineas[-1] if lineas else "sin salida")[:300]


def _respuesta_error(texto: str) -> bytes:
    return P.codificar_respuesta(False, error=texto[:300])


def _leer_linea(conn) -> bytes:
    buf = bytearray()
    while b"\n" not in buf and len(buf) <= P.MAX_LINEA:
        trozo = conn.recv(4096)
        if not trozo:
            break
        buf += trozo
    fin = buf.find(b"\n")
    return bytes(buf[: fin + 1] if fin >= 0 else buf)


class Ayudante:
    def __init__(self, rutas: Rutas, *, prueba: bool = False, uids_extra=(), reloj=time.time, ruta_bin=None):
        if uids_extra and not prueba:
            raise ErrorConfig("--uid solo existe en modo prueba")
        self.r = rutas
        self.prueba = prueba
        self.reloj = reloj
        self._reinicio_pendiente = False
        # Tras cambiar de versión, este proceso sale después de responder: lo tiene que relanzar el socket con el
        # código de `actual`. Sin esto, el ayudante seguiría con el código de la versión anterior en memoria.
        self._salir_tras_responder = False
        self.pausa_reinicio = PAUSA_REINICIO
        self.ruta_bin =ruta_bin or (os.environ.get("PATH", RUTA_BIN) if prueba else RUTA_BIN)
        self.uids = uids_de_sistema(prueba, uids_extra)
        self.verbos = {
            "estado": self._estado,
            "comprobar_codigo": self._comprobar_codigo,
            "escribir_env": self._escribir_env,
            "tailscale_serve": self._tailscale_serve,
            "reiniciar_boveda": self._reiniciar_boveda,
            "marcar_instalada": self._marcar_instalada,
            "instalar_version": self._instalar_version,
            "volver_version": self._volver_version,
        }
        if set(self.verbos) != set(P.VERBOS):
            raise ErrorConfig("los verbos del ayudante no coinciden con ayudante_protocolo")

    # ── socket y auditoría ──────────────────────────────────────────────────────

    def bucle(self, sock, parar: threading.Event | None = None) -> None:
        """Atiende conexiones una a una. Serie a propósito: el estado del código no admite carreras."""
        sock.settimeout(0.2)
        while parar is None or not parar.is_set():
            try:
                conn, _ = sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                try:
                    self.atender(conn)
                except Exception as e:  # noqa: BLE001 — una petición rota no tumba el ayudante
                    print(f"boveda-ayudante: {type(e).__name__} atendiendo una conexión", file=sys.stderr)
            if self._salir_tras_responder:
                # Ya se contestó: el socket lanza otro ayudante con el código de la versión activa.
                break

    def atender(self, conn) -> str:
        """Una petición por conexión. Devuelve el resultado (también para las pruebas)."""
        self._reinicio_pendiente = False
        uid = uid_del_llamante(conn)
        if uid is None or uid not in self.uids:
            # Se corta SIN leer nada: un uid ajeno no llega ni a la validación.
            self._auditar_seguro(None, [], uid, "rechazada")
            return "rechazada"
        conn.settimeout(TIEMPO_LECTURA)
        try:
            linea = _leer_linea(conn)
        except OSError:
            self._auditar_seguro(None, [], uid, "tiempo")
            return "tiempo"
        try:
            verbo, args = P.decodificar_peticion(linea)
        except P.ErrorProtocolo as e:
            self._responder(conn, _respuesta_error(str(e)))
            self._auditar_seguro(None, [], uid, "malformada")
            return "malformada"
        try:
            self._comprobar_registro()
        except ErrorVerbo as e:
            # Sin constancia no se hace nada: la auditoría va antes que la acción.
            print(f"boveda-ayudante: {e}", file=sys.stderr)
            self._responder(conn, _respuesta_error(str(e)))
            return "sin_registro"
        try:
            resultado = self.verbos[verbo](args)
            respuesta, motivo = P.codificar_respuesta(True, resultado), "ok"
        except ErrorVerbo as e:
            respuesta, motivo = _respuesta_error(str(e)), "error"
        except Exception as e:  # noqa: BLE001 — se contesta sin detalles y el registro del sistema lo dice
            print(f"boveda-ayudante: {type(e).__name__} en {verbo}", file=sys.stderr)
            respuesta, motivo = _respuesta_error("error interno: mira el registro del sistema"), "interno"
        self._auditar_seguro(verbo, sorted(args), uid, motivo)
        self._responder(conn, respuesta)
        if self._reinicio_pendiente:
            self._reinicio_pendiente = False
            self._reiniciar_ahora()
        return motivo

    def _responder(self, conn, datos: bytes) -> None:
        with contextlib.suppress(OSError):
            conn.settimeout(TIEMPO_RESPUESTA)
            conn.sendall(datos)

    def _comprobar_registro(self) -> None:
        try:
            fd = os.open(self.r.log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        except OSError:
            raise ErrorVerbo("no se puede dejar constancia en el registro: no se hace nada") from None
        os.close(fd)

    def _auditar(self, verbo, args, uid, motivo) -> None:
        registro = {"fecha": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
                    "verbo": verbo, "args": args, "uid": uid, "resultado": motivo}
        fd = os.open(self.r.log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="ascii") as f:
            f.write(json.dumps(registro, ensure_ascii=True, sort_keys=True) + "\n")

    def _auditar_seguro(self, verbo, args, uid, motivo) -> None:
        try:
            self._auditar(verbo, args, uid, motivo)
        except OSError:
            print("boveda-ayudante: no se pudo escribir en la auditoría", file=sys.stderr)

    # ── órdenes del sistema (sin shell, con el PATH fijado) ──────────────────────

    def _entorno(self, extra=None) -> dict:
        return {"PATH": self.ruta_bin, "HOME": "/nonexistent", "LC_ALL": "C.UTF-8", "PIP_NO_CACHE_DIR": "1",
                **(extra or {})}

    def _ejecutar_crudo(self, orden, *, env=None, cwd=None, timeout=60):
        exe = orden[0]
        if not os.path.isabs(exe):
            hallado = shutil.which(exe, path=self.ruta_bin)
            if hallado is None:
                raise ErrorVerbo(f"falta «{exe}» en el sistema")
            orden = [hallado, *orden[1:]]
        try:
            return subprocess.run(orden, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                  env=env or self._entorno(), cwd=cwd, check=False)
        except subprocess.TimeoutExpired:
            raise ErrorVerbo("una orden del sistema tardó demasiado") from None
        except OSError:
            raise ErrorVerbo("no se pudo ejecutar una orden del sistema") from None

    def _ejecutar(self, nombre: str, *args, timeout=60):
        return self._ejecutar_crudo([nombre, *args], timeout=timeout)

    def _git(self, args, *, cwd=None, timeout=120, permitir_file=False):
        env = self._entorno({"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
                             "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
                             "GIT_ALLOW_PROTOCOL": "file" if permitir_file else "none"})
        return self._ejecutar_crudo(["git", *GIT_NEUTRO, *args], env=env, cwd=cwd, timeout=timeout)

    def _ts_json(self, *args):
        r = self._ejecutar("tailscale", *args, "--json")
        if r.returncode != 0:
            raise ErrorVerbo("tailscale no responde")
        try:
            return json.loads(r.stdout.decode("utf-8", "replace") or "null")
        except ValueError:
            raise ErrorVerbo("la salida de tailscale no se entiende: no se sigue") from None

    def _estado_serve(self) -> tuple[bool, bool]:
        """(serve apunta a la web, hay funnel). Falla cerrado: sin una salida que se entienda, lanza.
        El estado de `serve status` se lee con boveda/funnel.leer_estado (un objeto JSON, o nada). El de
        `funnel status` admite «null» o vacío (sin configuración), como antes; lo que no sea un objeto ni eso, se
        rechaza."""
        r = self._ejecutar("tailscale", "serve", "status", "--json")
        if r.returncode != 0:
            raise ErrorVerbo("tailscale no responde")
        try:
            serve = F.leer_estado(r.stdout.decode("utf-8", "replace"))
            crudo = self._ejecutar("tailscale", "funnel", "status", "--json")
            if crudo.returncode != 0:
                raise ErrorVerbo("tailscale no responde")
            texto = crudo.stdout.decode("utf-8", "replace").strip()
            funnel = {} if texto in ("", "null") else F.leer_estado(texto)
        except ValueError:
            raise ErrorVerbo("la salida de tailscale no se entiende: no se sigue") from None
        return _serve_activo(serve), F.hay_funnel(serve) or F.hay_funnel(funnel)

    def _leer_env(self) -> dict:
        try:
            texto = self.r.env.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        datos = {}
        for linea in texto.splitlines():
            if "=" in linea and not linea.lstrip().startswith("#"):
                clave, _, valor = linea.partition("=")
                datos[clave] = valor  # como systemd: gana la última
        return datos

    # ── el código de instalación ────────────────────────────────────────────────

    def _leer_codigo(self) -> dict | None:
        try:
            datos = json.loads(self.r.codigo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not (isinstance(datos, dict) and isinstance(datos.get("sha256"), str)
                and re.fullmatch(r"[0-9a-f]{64}", datos["sha256"])
                and isinstance(datos.get("caduca"), int) and isinstance(datos.get("intentos"), int)):
            return None
        return datos

    def _escribir_codigo(self, datos: dict) -> None:
        _escribir_atomico(self.r.codigo, json.dumps(datos, sort_keys=True).encode("ascii"), 0o600)

    def _quemar(self) -> None:
        """Quita el código: se usa una vez, o caduca, o agota sus intentos."""
        try:
            os.unlink(self.r.codigo)
        except FileNotFoundError:
            pass

    def _codigo_vigente(self) -> bool:
        datos = self._leer_codigo()
        return datos is not None and self.reloj() < datos["caduca"] and datos["intentos"] < MAX_INTENTOS

    def crear_codigo(self) -> str:
        """Consola: un código nuevo (sustituye al anterior). Solo se guarda su sha256."""
        if self.r.marca.exists():
            raise ErrorVerbo("la bóveda ya está marcada como instalada: `boveda-ayudante reabrir` quita la marca")
        codigo = generar_codigo()
        self._escribir_codigo({"sha256": hashlib.sha256(codigo.encode("ascii")).hexdigest(),
                               "caduca": int(self.reloj()) + VIDA_CODIGO, "intentos": 0})
        return codigo

    def reabrir(self) -> bool:
        """Consola: quita la marca. Devuelve si había una."""
        try:
            os.unlink(self.r.marca)
            return True
        except FileNotFoundError:
            return False

    # ── verbos ──────────────────────────────────────────────────────────────────

    def _estado(self, _args) -> dict:
        return {
            "instalada": self.r.marca.exists(),
            "codigo_vigente": self._codigo_vigente(),
            "boveda": self._estado_unidad(UNIDAD_WEB),
            "tailscale": self._tailscale_resumen(),
            "frente": self._frente(),
            "version": self._version_actual(),
        }

    def _frente(self) -> dict:
        """0.7.0: cómo se llega a la web (boveda/frente.py) y lo que le falta. Con Tailscale, su serve y su funnel; sin
        él (proxy o local), Tailscale no es obligatorio: si no está o no contesta, no cuenta. Falla cerrado en lo que
        importa: con «tailscale», lo que no se sabe es «sin serve» y «con funnel»."""
        env = self._leer_env()
        modo = FR.modo(env.get("BOVEDA_FRENTE"))
        serve = funnel = None
        try:
            serve, funnel = self._estado_serve()
        except ErrorVerbo:
            if modo == "tailscale":
                serve, funnel = False, True
        return {"modo": modo,
                "fallos": FR.fallos(modo, url=env.get("BOVEDA_URL", "").strip().rstrip("/"),
                                    acceso=FR.acceso_de(env), serve=serve, funnel=funnel)}

    def _estado_unidad(self, nombre: str) -> str:
        try:
            r = self._ejecutar("systemctl", "is-active", nombre)
        except ErrorVerbo:
            return "desconocido"
        return r.stdout.decode("utf-8", "replace").strip() or "desconocido"

    def _tailscale_resumen(self) -> dict:
        """Siempre booleanos en serve y funnel. Lo que no se sabe es ante todo: serve False, funnel True
        (falla cerrado: la web no se da por servida y no se acepta un funnel que no se ha podido descartar)."""
        backend = dns = None
        try:
            estado = self._ts_json("status")
            if isinstance(estado, dict):
                backend = estado.get("BackendState")
                dns = str((estado.get("Self") or {}).get("DNSName") or "").rstrip(".") or None
        except ErrorVerbo:
            pass
        try:
            serve, funnel = self._estado_serve()
        except ErrorVerbo:
            serve, funnel = False, True
        # Los nombres de la cabecera de ayudante_cliente (fase A2) van junto a los de siempre.
        return {"backend": backend, "dns": dns, "serve": bool(serve), "funnel": bool(funnel),
                "backend_state": backend, "dns_name": dns}

    def _version_actual(self) -> dict:
        """La versión de `actual` y si está instalada COMPLETA y con VERIFICADO de su misma etiqueta."""
        try:
            nombre = os.path.basename(os.readlink(self.r.actual))
        except OSError:
            return {"etiqueta": None, "actual": None, "verificada": False}
        if not re.fullmatch(P.RE_ETIQUETA, nombre):
            return {"etiqueta": None, "actual": None, "verificada": False}
        destino = self.r.versiones / nombre
        verificada = (destino.is_dir() and (destino / ".instalada").exists()
                      and not (destino / ".instalando").exists()
                      and _verificada(destino / "VERIFICADO", nombre))
        return {"etiqueta": nombre, "actual": nombre, "verificada": bool(verificada)}

    def _comprobar_codigo(self, args) -> dict:
        _, args = P.validar("comprobar_codigo", args)
        candidato = hashlib.sha256(args["codigo"].encode("ascii")).hexdigest()
        datos = self._leer_codigo()
        guardado = datos["sha256"] if datos else "0" * 64
        # Siempre se compara, aunque no haya código: el tiempo no dice si hay uno o no.
        coincide = hmac.compare_digest(candidato, guardado)
        if datos is None:
            with contextlib.suppress(OSError):
                if self.r.codigo.exists():
                    self._quemar()  # un fichero roto no vale para nada
            return {"valido": False}
        if self.reloj() >= datos["caduca"] or datos["intentos"] >= MAX_INTENTOS:
            self._quemar()
            return {"valido": False}
        if coincide:
            try:
                self._quemar()  # se quema ANTES de contestar: un código, un uso
            except OSError:
                return {"valido": False}
            return {"valido": True}
        datos["intentos"] += 1
        if datos["intentos"] >= MAX_INTENTOS:
            self._quemar()
        else:
            self._escribir_codigo(datos)
        return {"valido": False}

    def _escribir_env(self, args) -> dict:
        # Se valida OTRA vez aquí: esta función no depende de que la haya llamado el protocolo.
        _, args = P.validar("escribir_env", args)
        if self.r.marca.exists():
            # Es del asistente. Con la bóveda ya instalada, una web comprometida cambiaba con esto quién entra y hasta el
            # modo de entrada (auditoría 2026-12).
            raise ErrorVerbo("la bóveda ya está instalada: quién entra se cambia en su consola, en boveda.env, o con "
                             "`boveda-ayudante reabrir`")
        ruta = self.r.env
        try:
            original = ruta.read_bytes()
            modo = stat.S_IMODE(ruta.stat().st_mode)
        except FileNotFoundError:
            original, modo = b"", 0o640
        pendientes = {k.encode("ascii"): v.encode("ascii") for k, v in args.items()}
        escritas: set[bytes] = set()
        nuevas: list[bytes] = []
        for linea in _lineas(original):
            clave = next((k for k in pendientes if linea.startswith(k + b"=")), None)
            if clave is None:
                nuevas.append(linea)  # el resto de líneas, byte a byte
                continue
            if clave not in escritas:
                nuevas.append(clave + b"=" + pendientes[clave] + b"\n")
                escritas.add(clave)
            # Una asignación repetida de la misma clave se quita: systemd se queda con la última de todas formas.
        for clave, valor in pendientes.items():
            if clave not in escritas:
                if nuevas and not nuevas[-1].endswith(b"\n"):
                    nuevas[-1] += b"\n"
                nuevas.append(clave + b"=" + valor + b"\n")
        _escribir_atomico(ruta, b"".join(nuevas), modo)
        return {"escrito": sorted(args)}

    def _tailscale_serve(self, _args) -> dict:
        _serve, funnel = self._estado_serve()
        if funnel:
            raise ErrorVerbo("tailscale tiene funnel activo: no se sirve así. Apágalo a mano antes")
        r = self._ejecutar("tailscale", "serve", "--bg", "--https=443", URL_WEB)
        if r.returncode != 0:
            raise ErrorVerbo("tailscale serve no se pudo aplicar")
        return {"serve": True}

    def _reiniciar_boveda(self, _args) -> dict:
        """Programa el reinicio de la web. NO se reinicia aquí: `atender` contesta primero y reinicia después,
        porque reiniciar antes deja la respuesta sin enviar (la web de origen daría «fallo» aunque la versión
        ya haya cambiado)."""
        self._reinicio_pendiente = True
        return {"reiniciada": True, "reinicio": "tras responder"}

    def _reiniciar_ahora(self) -> None:
        """Reinicio programado por un verbo, ejecutado después de enviar la respuesta. Un fallo queda en el
        registro del sistema (la respuesta ya salió). Espera `pausa_reinicio` para que la web entregue su propia
        respuesta al navegador antes de morir."""
        time.sleep(self.pausa_reinicio)
        r = self._ejecutar("systemctl", "restart", UNIDAD_WEB, timeout=120)
        if r.returncode != 0:
            print("boveda-ayudante: systemctl no pudo reiniciar la bóveda tras el verbo", file=sys.stderr)

    def _marcar_instalada(self, _args) -> dict:
        if self.r.marca.exists():
            return {"instalada": True, "ya": True}
        env = self._leer_env()
        identidad = pathlib.Path(env.get("BOVEDA_IDENTIDAD") or self.r.identidad)
        if not identidad.is_file():
            raise ErrorVerbo("falta la identidad de la bóveda: créala en el asistente antes de terminar")
        self._exigir_quien_entra(env)
        if FR.modo(env.get("BOVEDA_FRENTE")) == "tailscale":
            serve, funnel = self._estado_serve()
            if not serve:
                raise ErrorVerbo("tailscale serve no manda el 443 a la web (127.0.0.1:8470)")
            if funnel:
                raise ErrorVerbo("tailscale tiene funnel activo: no se marca como instalada")
        else:
            # 0.7.0: detrás de un proxy propio o solo en local, Tailscale no hace falta (boveda/frente.py).
            fallos = self._frente()["fallos"]
            if fallos:
                raise ErrorVerbo("no se marca como instalada: " + "; ".join(fallos))
        try:
            fd = os.open(self.r.marca, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            return {"instalada": True, "ya": True}
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(f"instalada={_dt.datetime.now(_dt.timezone.utc).isoformat(timespec='seconds')}\n")
        return {"instalada": True, "ya": False}

    def _exigir_quien_entra(self, env: dict) -> None:
        """Alguien tiene que poder entrar después de reiniciar. El modo de acceso se decide como en config.py:
        BOVEDA_ACCESO, o «tailscale» si hay BOVEDA_LOGINS, o «clave». Con «tailscale», BOVEDA_LOGINS; con «clave»,
        al menos un usuario en `acceso.json` (0.4: `boveda-ayudante acceso enlace NOMBRE` crea el primero)."""
        logins = env.get("BOVEDA_LOGINS", "").strip()
        acceso = env.get("BOVEDA_ACCESO", "").strip().lower() or ("tailscale" if logins else "clave")
        if acceso == "tailscale":
            if not logins:
                raise ErrorVerbo("falta BOVEDA_LOGINS: con BOVEDA_ACCESO=tailscale no hay control de quién entra")
            return
        if acceso != "clave":
            raise ErrorVerbo("BOVEDA_ACCESO no es «clave» ni «tailscale»")
        if not self._hay_usuarios(env):
            raise ErrorVerbo("nadie podría entrar: no hay usuarios de acceso (créalo con «boveda-ayudante acceso "
                             "enlace TU_NOMBRE») ni BOVEDA_LOGINS")

    def _hay_usuarios(self, env: dict) -> bool:
        """¿Hay algún usuario en BOVEDA_ESTADO/acceso.json? Lo escribe la web (uid boveda): se abre sin seguir
        enlaces, con tope de tamaño, y de él solo sale este sí o no."""
        ruta = pathlib.Path(env.get("BOVEDA_ESTADO", "").strip() or self.r.lib) / "acceso.json"
        try:
            fd = os.open(ruta, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return False
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return False
            with os.fdopen(fd, "rb", closefd=False) as f:
                crudo = f.read((1 << 20) + 1)
        finally:
            os.close(fd)
        if len(crudo) > 1 << 20:
            return False
        try:
            usuarios = json.loads(crudo).get("usuarios")
        except (ValueError, AttributeError):
            return False
        return isinstance(usuarios, dict) and bool(usuarios)

    def acceso_como_boveda(self, args: list) -> int:
        """`boveda-ayudante acceso …` (consola de root): `boveda acceso …` como el usuario de la web, con las
        BOVEDA_* de su boveda.env (que ese usuario no puede leer). Así el primer usuario se crea con una orden."""
        entorno = {k: v for k, v in self._leer_env().items() if re.fullmatch(r"BOVEDA_[A-Z0-9_]+", k)}
        entorno.update(PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", LANG="C.UTF-8",
                       LC_ALL="C.UTF-8", HOME=str(self.r.lib))
        argv = [str(self.r.actual / "venv" / "bin" / "python"), "-I", "-B", "-m", "boveda.cli", "acceso", *args]
        if self.prueba:
            return subprocess.run(argv, env=entorno, cwd="/").returncode
        web = pwd.getpwnam("boveda")
        return subprocess.run(argv, env=entorno, cwd="/", user=web.pw_uid, group=web.pw_gid,
                              extra_groups=[]).returncode

    def _destino_actual(self) -> str | None:
        try:
            return os.readlink(self.r.actual)
        except OSError:
            return None

    def _apuntar_actual(self, destino: str) -> bool:
        """Cambia `actual` de una vez (enlace nuevo + replace). -> si `actual` apunta a `destino` al acabar."""
        tmp = self.r.opt / ".actual-nuevo"
        try:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            os.symlink(destino, tmp)
            os.replace(tmp, self.r.actual)
        except OSError:
            return False
        return self._destino_actual() == destino

    def _comprobar_suelo(self, etiqueta: str) -> None:
        """La web no baja de la versión mínima. Sin el fichero no hay suelo (instalar.sh lo crea al instalar)."""
        try:
            minima = self.r.suelo.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError):
            raise ErrorVerbo("no se puede leer la versión mínima: no se cambia nada") from None
        if not re.fullmatch(P.RE_ETIQUETA, minima):
            raise ErrorVerbo("la versión mínima no es una etiqueta: no se cambia nada")
        if _orden_version(etiqueta) < _orden_version(minima):
            raise ErrorVerbo(f"{etiqueta} es anterior a la versión mínima ({minima}): bajar de versión solo desde la consola")

    def _instalar_version(self, args) -> dict:
        _, args = P.validar("instalar_version", args)
        etiqueta = args["etiqueta"]
        self._comprobar_suelo(etiqueta)
        instalador = self.r.actual / "fuente" / "empaquetado" / "instalar.sh"
        if not instalador.is_file():
            raise ErrorVerbo("no hay un instalador verificado en la versión actual")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="boveda-version-"))
        try:
            # Un repo NUEVO y vacío. Root no lee nada del clon de la web: copia el `git bundle` que dejó la web para la
            # etiqueta (un fichero, sin seguir enlaces) y trae la etiqueta DE ESE FICHERO. Git no lanza upload-pack
            # ni lee la configuración de ningún repo ajeno; lo que se verifica es este objeto, con la firma de siempre.
            origen = tmp / "origen.git"
            r = self._git(["init", "--bare", "--quiet", "--initial-branch=main", "--template=", str(origen)],
                          cwd=str(tmp), timeout=PLAZO_PREPARAR)
            if r.returncode != 0:
                raise ErrorVerbo("no se pudo preparar el repositorio de la versión")
            paquete = self._copiar_bundle(etiqueta, tmp)
            r = self._git(["--git-dir", str(origen), "fetch", "--quiet", "--no-tags", "--no-recurse-submodules",
                           str(paquete), f"+refs/tags/{etiqueta}:refs/tags/{etiqueta}"],
                          cwd=str(tmp), timeout=PLAZO_FETCH, permitir_file=True)  # un bundle es transporte «file»
            if r.returncode != 0:
                raise ErrorVerbo(f"el paquete de descargas no trae la etiqueta {etiqueta}")
            # Las dependencias: las ruedas que bajó la web, copiadas a un sitio de root. Sin red: los hashes son los
            # del lock de la etiqueta verificada, así que una rueda cambiada no entra.
            paquetes = self._copiar_paquetes(etiqueta, tmp)
            # El instalador es el de la versión ACTUAL (verificada): nunca el del clon. Él verifica la firma
            # contra el firmante fijado y luego cambia `actual`. Si falla DESPUÉS de cambiarlo, se vuelve atrás.
            anterior = self._destino_actual()
            r = self._ejecutar_crudo(["/bin/bash", str(instalador), "--version", etiqueta, "--origen", str(origen),
                                      "--paquetes", str(paquetes)], timeout=PLAZO_INSTALAR)
            if r.returncode != 0:
                texto = self._fallo_del_instalador(etiqueta, anterior, _ultima_linea(r.stderr or r.stdout))
                self._limpiar_intento(etiqueta)
                raise ErrorVerbo(texto)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self._reiniciar_boveda({})
        self._salir_tras_responder = True
        return {"instalada": etiqueta}

    def _limpiar_intento(self, etiqueta: str) -> None:
        """Tras un fallo de instalar.sh, la carpeta de esa versión queda a medias: root la creó con el UMask de la
        unidad (0077), así que la web ni siquiera puede mirar dentro (la página daba 500). Se quita, salvo que tenga su
        marca de instalada o sea la versión activa. Nunca se sigue un enlace: `rmtree` no entra en ellos."""
        destino = self.r.versiones / etiqueta
        try:
            if not destino.is_dir() or destino.is_symlink() or os.path.lexists(destino / ".instalada"):
                return
            if os.path.realpath(self.r.actual) == os.path.realpath(destino):
                return
        except OSError:
            return
        for dirpath, _dirs, _ficheros in os.walk(destino):
            with contextlib.suppress(OSError):
                os.chmod(dirpath, 0o700)
        shutil.rmtree(destino, ignore_errors=True)

    def _fallo_del_instalador(self, etiqueta: str, anterior: str | None, motivo: str) -> str:
        """Lo que se contesta cuando instalar.sh falla. Mira el estado REAL de `actual`: si el instalador lo cambió
        antes de caer, vuelve a la versión anterior y lo dice; si no puede volver, también lo dice."""
        if self._destino_actual() == anterior:
            return f"instalar.sh no instaló {etiqueta}: {motivo}"
        if anterior is not None and self._apuntar_actual(anterior):
            return f"instalar.sh falló después de cambiar la versión a {etiqueta}: he vuelto a la anterior. {motivo}"
        return (f"instalar.sh falló después de cambiar la versión a {etiqueta} y no pude volver a la anterior: "
                f"revisa {self.r.actual} a mano. {motivo}")

    def _copiar_bundle(self, etiqueta: str, tmp: pathlib.Path) -> pathlib.Path:
        """Copia a `tmp/paquete.bundle` el `git bundle` que dejó la web para `etiqueta`. Root NO lee el clon de la web
        (N-C3): solo este fichero, abriéndolo componente a componente con O_NOFOLLOW desde `lib` (ningún nivel puede ser
        un enlace), regular, con tope de tamaño y sin bloquearse con una tubería. Lo que se copia lo lee después git,
        y la firma la comprueba instalar.sh contra el firmante fijado."""
        nombre = f"{etiqueta}.bundle"
        fd = None
        try:
            fd = os.open(self.r.lib, os.O_RDONLY | os.O_DIRECTORY)
            for parte in ("descargas", "bundles"):
                siguiente = os.open(parte, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = siguiente
            bundle_fd = os.open(nombre, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except OSError:
            raise ErrorVerbo(f"no hay paquete de {etiqueta}: búscala primero desde la web") from None
        finally:
            if fd is not None:
                os.close(fd)
        with os.fdopen(bundle_fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise ErrorVerbo("el paquete de descargas no es un fichero regular: no se usa")
            datos = f.read(MAX_BUNDLE + 1)
        if len(datos) > MAX_BUNDLE:
            raise ErrorVerbo("el paquete de descargas es demasiado grande: no se usa")
        destino = tmp / "paquete.bundle"
        salida = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(salida, "wb") as g:
            g.write(datos)
        return destino

    def _copiar_paquetes(self, etiqueta: str, tmp: pathlib.Path) -> pathlib.Path:
        """Copia las RUEDAS de la etiqueta a `tmp/paquetes`, sin seguir ningún enlace: ni la carpeta
        `paquetes/<etiqueta>` ni una rueda pueden serlo (O_NOFOLLOW). Solo `*.whl` regulares, con topes de número y
        de tamaño. Lo que se copia, pip lo verifica después contra los hashes del lock verificado."""
        padre = self.r.lib / "descargas" / "paquetes"
        origen = padre / etiqueta
        if not os.path.lexists(origen):
            raise ErrorVerbo(f"faltan las dependencias de {etiqueta}: la web las baja antes de instalar")
        if padre.is_symlink():
            raise ErrorVerbo("las dependencias traen enlaces: no se usan")
        try:
            fd = os.open(origen, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            raise ErrorVerbo("las dependencias traen enlaces o no son una carpeta: no se usan") from None
        destino = tmp / "paquetes"
        destino.mkdir(mode=0o700)
        total = 0
        try:
            nombres = sorted(os.listdir(fd))
            if not nombres or len(nombres) > MAX_RUEDAS:
                raise ErrorVerbo("las dependencias no tienen un número de ruedas admisible: no se usan")
            for nombre in nombres:
                if not nombre.endswith(".whl"):
                    raise ErrorVerbo("en las dependencias hay algo que no es una rueda: no se usa")
                st = os.stat(nombre, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(st.st_mode):
                    raise ErrorVerbo("las dependencias traen enlaces: no se usan")
                if not stat.S_ISREG(st.st_mode):
                    raise ErrorVerbo("una rueda no es un fichero regular: no se usa")
                total += st.st_size
                if st.st_size > MAX_RUEDA or total > MAX_RUEDAS_TOTAL:
                    raise ErrorVerbo("las dependencias son demasiado grandes: no se usan")
                # Se comprueba lo ABIERTO, no el nombre: entre el stat y el open, una tubería puesta en su sitio no
                # cuelga el ayudante (O_NONBLOCK) y no pasa el fstat, que solo admite ficheros regulares.
                entrada = os.open(nombre, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(entrada, "rb") as f:
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                        raise ErrorVerbo("una rueda no es un fichero regular: no se usa")
                    datos = f.read(MAX_RUEDA + 1)  # el tamaño real, no el que dijo stat
                if len(datos) > MAX_RUEDA:
                    raise ErrorVerbo("las dependencias son demasiado grandes: no se usan")
                salida = os.open(destino / nombre, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(salida, "wb") as g:
                    g.write(datos)
        finally:
            os.close(fd)
        return destino

    def _volver_version(self, args, *, consola: bool = False) -> dict:
        _, args = P.validar("volver_version", args)
        etiqueta = args["etiqueta"]
        if not consola:  # bajar de la versión mínima es cosa de la consola
            self._comprobar_suelo(etiqueta)
        destino = self.r.versiones / etiqueta
        if not destino.is_dir() or destino.is_symlink():
            raise ErrorVerbo("esa versión no está instalada")
        if (destino / ".instalando").exists() or not (destino / ".instalada").exists():
            raise ErrorVerbo("esa versión está a medias: no se usa")
        if not _verificada(destino / "VERIFICADO", etiqueta):
            raise ErrorVerbo("esa versión no tiene VERIFICADO con su etiqueta: no se usa")
        if not self._apuntar_actual(str(destino)):
            raise ErrorVerbo("no pude cambiar la versión activa: sigue la anterior")
        if not consola:
            self._reiniciar_boveda({})
            self._salir_tras_responder = True
        return {"actual": etiqueta}

    def volver_consola(self, etiqueta: str) -> str:
        """Consola de root: vuelve a una versión instalada y verificada, SIN el suelo, y reinicia la web ahora."""
        self._volver_version({"etiqueta": etiqueta}, consola=True)
        self._reiniciar_ahora()
        return etiqueta


# ── arranque: servidor (systemd o prueba) y consola ──────────────────────────────

def _socket_de_systemd() -> socket.socket:
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        raise ErrorConfig("hace falta exactamente un socket de systemd (LISTEN_FDS=1): arranca con boveda-ayudante.socket")
    return socket.socket(fileno=3)  # SD_LISTEN_FDS_START


def _socket_de_prueba(ruta: str) -> socket.socket:
    p = pathlib.Path(ruta)
    if p.is_socket():
        p.unlink()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(p))
    s.listen(16)
    return s


def servidor(argv) -> int:
    prueba = "--prueba" in argv
    socket_ruta, uids, resto = None, [], []
    it = iter([a for a in argv if a != "--prueba"])
    for a in it:
        if a == "--socket":
            socket_ruta = next(it, None)
        elif a == "--uid":
            valor = next(it, "")
            if not valor.isdigit():
                print("boveda-ayudante: --uid pide un número", file=sys.stderr)
                return 2
            uids.append(int(valor))
        else:
            resto.append(a)
    if resto:
        print(f"boveda-ayudante: opción desconocida: {resto[0]}", file=sys.stderr)
        return 2
    try:
        if (socket_ruta or uids) and not prueba:
            raise ErrorConfig("--socket y --uid solo existen en modo prueba (--prueba)")
        _exigir_root(prueba)
        ayudante = Ayudante(Rutas.de(prueba), prueba=prueba, uids_extra=uids)
        sock = _socket_de_prueba(socket_ruta) if socket_ruta else _socket_de_systemd()
    except ErrorConfig as e:
        print(f"boveda-ayudante: {e}", file=sys.stderr)
        return 2
    ayudante.bucle(sock)
    return 0


def _exigir_root(prueba: bool) -> None:
    if prueba and os.geteuid() == 0:
        raise ErrorConfig("--prueba no corre como root: sus rutas son de prueba")
    if not prueba and os.geteuid() != 0:
        raise ErrorConfig("solo root (el ayudante de producción corre como root)")


USO = """boveda-ayudante: consola de root del ayudante (nunca por la web)

  boveda-ayudante nuevo-codigo        crea el código de instalación (uno solo, 30 min) y lo imprime una vez
  boveda-ayudante reabrir             quita la marca de «instalada»: la web vuelve al asistente
  boveda-ayudante marcar              marca «instalada» si hay identidad, quién entre y serve sin funnel (como la web)
  boveda-ayudante acceso ORDEN …      `boveda acceso` como el usuario de la web: enlace NOMBRE, usuario NOMBRE, lista,
                                      cerrar-sesiones [NOMBRE] y borrar NOMBRE (docs/ACCESO.md)
  boveda-ayudante volver vX.Y.Z       vuelve a una versión instalada y verificada, aunque esté por debajo del suelo
"""


def consola(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    prueba = "--prueba" in argv
    argv = [a for a in argv if a != "--prueba"]
    if not argv or argv[0] in ("-h", "--help"):
        print(USO, end="")
        return 0 if argv else 2
    if argv[0] == "acceso":
        if len(argv) < 2:
            print(USO, end="", file=sys.stderr)
            return 2
        try:
            _exigir_root(prueba)
            return Ayudante(Rutas.de(prueba), prueba=prueba).acceso_como_boveda(argv[1:])
        except ErrorConfig as e:
            print(f"boveda-ayudante: {e}", file=sys.stderr)
            return 1
    necesita = 2 if argv[0] == "volver" else 1
    if len(argv) != necesita or argv[0] not in ORDENES_CONSOLA:
        print(USO, end="", file=sys.stderr)
        return 2
    try:
        _exigir_root(prueba)
        ayudante = Ayudante(Rutas.de(prueba), prueba=prueba)
        orden = argv[0]
        if orden == "nuevo-codigo":
            codigo = ayudante.crear_codigo()
            print("Código de instalación (un solo uso, caduca en 30 minutos). No se vuelve a ver:")
            print(codigo)
        elif orden == "reabrir":
            quitada = ayudante.reabrir()
            print("Marca quitada: la web vuelve al asistente de instalación." if quitada
                  else "No había marca: nada que quitar.")
        elif orden == "marcar":
            resultado = ayudante._marcar_instalada({})
            print("Ya estaba marcada como instalada." if resultado["ya"] else "Marcada como instalada.")
        else:
            etiqueta = ayudante.volver_consola(argv[1])
            print(f"Versión activa: {etiqueta}. La web se reinicia ahora.")
    except (ErrorVerbo, ErrorConfig, P.ErrorProtocolo) as e:
        print(f"boveda-ayudante: {e}", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    sin_prueba = [a for a in argv if a != "--prueba"]
    if sin_prueba and sin_prueba[0] in ORDENES_CONSOLA + ("-h", "--help"):
        return consola(argv)
    return servidor(argv)


if __name__ == "__main__":
    sys.exit(main())
