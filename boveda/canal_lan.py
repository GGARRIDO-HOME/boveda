"""0.11.0: el canal de agentes en la red local. Un agente se conecta sin Tailscale y sin que nada salga a Internet.

Es un listener propio, aparte del de la web, con tres diferencias con él:
  1. **Escucha en la red local, solo la API** (`/api/agente/`). La web de las personas sigue en 127.0.0.1.
  2. **Siempre con TLS**, con un certificado que crea la bóveda la primera vez. No lo firma nadie: el agente se queda con
     su huella al conectarse (va en el código que tú le pegas), así que no hace falta una autoridad ni un dominio.
  3. **Solo atiende a las máquinas que has dicho.** Antes de hablar TLS se mira la IP: si no está en la lista de ningún token
     ni de ningún código vivo, se cuelga. Sin agentes dados de alta no contesta a nadie. La IP no es la llave (en una red
     local se puede imitar): la llave es el token, y va cifrado.

Se abre y se cierra desde Miembros, sin reiniciar la web (reiniciarla obligaría a desbloquear otra vez). En un contenedor se
fija con BOVEDA_AGENTES_LAN.

Por qué un servidor aquí y no waitress: waitress no habla TLS, y poner otro programa delante sería una pieza más que instalar.
Es el de la biblioteca estándar, con lo que le falta: el saludo TLS en el hilo de cada conexión (uno lento no para a los
demás), un tope de conexiones en total y por máquina, y un plazo para cada una.
"""
from __future__ import annotations

import collections
import datetime
import errno
import hashlib
import json
import logging
import os
import pathlib
import socket
import socketserver
import ssl
import subprocess
import threading
import time
from wsgiref.handlers import SimpleHandler
from wsgiref.simple_server import WSGIRequestHandler

from . import redes as R
from .canal_agentes import PREFIJO, _responder
from .seguridad import EntradaInvalida

log = logging.getLogger("boveda")

MAX_CONEXIONES = 24
MAX_POR_MAQUINA = 8
SIN_DATOS_S = 10.0        # lo que se espera a que llegue algo
VUELTA_S = 0.5            # cada cuánto mira si hay que parar
PLAZO_S = 30.0            # lo que dura una conexión, pase lo que pase
PAUSAS = (1.0, 2.0, 4.0, 8.0, 10.0, 10.0, 10.0, 60.0)
NO_SON_LA_LAN = ("lo", "docker", "br-", "veth", "tailscale", "virbr", "cni", "flannel", "cali", "tun", "wg", "tap")


# ── El certificado ───────────────────────────────────────────────────────────
def identidad_tls(estado) -> tuple[pathlib.Path, str]:
    """(fichero con la clave y el certificado, huella sha256 del certificado). Se crea la primera vez y no cambia: los
    agentes guardan su huella. Para cambiarla se borra el fichero y se vuelven a conectar todos (docs/API-AGENTES.md)."""
    f = pathlib.Path(estado) / "canal-lan.pem"
    if not f.exists():
        _crear_identidad(f)
    return f, hashlib.sha256(ssl.PEM_cert_to_DER_cert(_certificado(f))).hexdigest()


def _certificado(f: pathlib.Path) -> str:
    texto = f.read_text(encoding="ascii")
    return texto[texto.index("-----BEGIN CERTIFICATE-----"):]


def _crear_identidad(f: pathlib.Path) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    clave = ec.generate_private_key(ec.SECP256R1())
    nombre = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "boveda: canal de agentes")])
    hoy = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre).public_key(clave.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(hoy - datetime.timedelta(days=1))
            .not_valid_after(hoy + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("boveda-agentes")]), critical=False)
            .sign(clave, hashes.SHA256()))
    pem = clave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    _escribir(f, (pem + cert.public_bytes(serialization.Encoding.PEM)))


def _escribir(f: pathlib.Path, datos: bytes) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as h:
        h.write(datos)
        h.flush()
        os.fsync(h.fileno())
    os.replace(tmp, f)


def _contexto(pem: pathlib.Path) -> ssl.SSLContext:
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.minimum_version = ssl.TLSVersion.TLSv1_3
    c.load_cert_chain(pem)
    return c


# ── El servidor ──────────────────────────────────────────────────────────────
class CanalLan:
    """El envoltorio WSGI: solo la API, y la marca del canal con la IP de quien llama. Como en canal_agentes.py, la marca va
    en el entorno WSGI y una cabecera HTTP no puede crearla."""

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        if not environ.get("PATH_INFO", "").startswith(PREFIJO):
            return _responder(start_response, 404, {"error": "no existe"})
        ip = environ["REMOTE_ADDR"]
        environ["boveda.canal"] = "agentes"
        environ["boveda.nodo"] = environ["boveda.lan"] = ip
        return self.app(environ, start_response)


class _Respuesta(SimpleHandler):
    os_environ: dict = {}                       # sin esto, wsgiref mete el entorno del proceso en cada petición
    server_software = "boveda-agentes"


class _Peticion(WSGIRequestHandler):
    """Una petición por conexión, sin registro propio: el de wsgiref escribe la URL en stderr."""

    def handle(self):
        self.raw_requestline = self.rfile.readline(65537)
        if len(self.raw_requestline) > 65536:
            self.requestline = self.request_version = self.command = ""
            self.send_error(414)
            return
        if not self.raw_requestline or not self.parse_request():
            return
        r = _Respuesta(self.rfile, self.wfile, self.get_stderr(), self.get_environ(), multithread=True, multiprocess=False)
        r.request_handler = self
        r.run(self.server.app)

    def version_string(self):
        return "boveda-agentes"

    def log_message(self, *_a):
        pass


class _Conexion:
    __slots__ = ("ip", "limite", "zocalo")

    def __init__(self, ip, limite, zocalo):
        self.ip, self.limite, self.zocalo = ip, limite, zocalo


class Servidor(socketserver.TCPServer):
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(self, ip: str, puerto: int, app, contexto, admite, reloj=time.monotonic):
        self.address_family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        self.app, self.contexto, self._admite, self._reloj = app, contexto, admite, reloj
        self._vivas: dict[int, _Conexion] = {}
        self._cerrojo = threading.Lock()
        # Las últimas máquinas que llamaron sin estar en ninguna lista: la página las enseña, porque lo más normal es que el
        # agente llame desde una IP distinta de la que se escribió.
        self._fuera: collections.OrderedDict[str, float] = collections.OrderedDict()
        super().__init__((ip, puerto), _Peticion)
        self.base_environ = {"SERVER_NAME": ip, "GATEWAY_INTERFACE": "CGI/1.1", "SERVER_PORT": str(self.server_address[1]),
                             "REMOTE_HOST": "", "CONTENT_LENGTH": "", "SCRIPT_NAME": "", "HTTPS": "on"}

    def verify_request(self, request, client_address):
        d = R.ip_de(client_address[0])
        ip = str(d) if d else ""
        if ip and self._admite(ip):
            return True
        with self._cerrojo:
            self._fuera.pop(ip, None)
            self._fuera[ip] = time.time()
            while len(self._fuera) > 5:
                self._fuera.popitem(last=False)
        return False                                       # socketserver cierra: ni TLS ni una palabra

    def process_request(self, request, client_address):
        ip = str(R.ip_de(client_address[0]))
        with self._cerrojo:
            de_esa = sum(1 for c in self._vivas.values() if c.ip == ip)
            if len(self._vivas) >= MAX_CONEXIONES or de_esa >= MAX_POR_MAQUINA:
                self.shutdown_request(request)
                return
            conexion = _Conexion(ip, self._reloj() + PLAZO_S, request)
            self._vivas[id(conexion)] = conexion
        try:
            threading.Thread(target=self._atender, args=(conexion, client_address[1]), name="canal-lan-peticion",
                             daemon=True).start()
        except RuntimeError:                               # no caben más hilos: esta se cuelga y el canal sigue
            with self._cerrojo:
                self._vivas.pop(id(conexion), None)
            self.shutdown_request(request)

    def _atender(self, conexion: _Conexion, puerto: int) -> None:
        try:
            conexion.zocalo.settimeout(SIN_DATOS_S)
            conexion.zocalo = self.contexto.wrap_socket(conexion.zocalo, server_side=True, do_handshake_on_connect=False)
            conexion.zocalo.do_handshake()
            _Peticion(conexion.zocalo, (conexion.ip, puerto), self)
        except (OSError, ValueError, AttributeError):
            pass                                           # colgó, tardó de más o no hablaba TLS: nada que contar
        except Exception:                                  # noqa: BLE001 - una petición no tumba el canal
            log.exception("canal de agentes en la red local: una petición falló")
        finally:
            with self._cerrojo:
                self._vivas.pop(id(conexion), None)
            self.shutdown_request(conexion.zocalo)

    def fuera(self) -> list:
        """[{ip, cuando}] de las que llamaron sin estar en ninguna lista, la última primero."""
        with self._cerrojo:
            return [{"ip": ip, "cuando": t} for ip, t in reversed(self._fuera.items())]

    def servir(self, parada: threading.Event) -> None:
        """Atiende hasta la parada. No es serve_forever: su shutdown() espera para siempre si se llama antes de empezar."""
        self.timeout = VUELTA_S
        while not parada.is_set():
            self.handle_request()
            self.colgar_caducadas()

    def colgar_caducadas(self) -> None:
        """En cada vuelta: cuelga lo que pasó de su plazo, aunque siga mandando a gotas."""
        ahora = self._reloj()
        with self._cerrojo:
            caducadas = [c.zocalo for c in self._vivas.values() if c.limite <= ahora]
        for z in caducadas:
            _colgar(z)

    def colgar_todas(self) -> None:
        with self._cerrojo:
            todas = [c.zocalo for c in self._vivas.values()]
        for z in todas:
            _colgar(z)


def _colgar(z) -> None:
    try:
        socket.socket.shutdown(z, socket.SHUT_RDWR)        # la de TCP: la de SSLSocket deja al otro hilo sin su objeto TLS
    except (OSError, ValueError):
        pass


# ── Abrir y cerrar ───────────────────────────────────────────────────────────
class Gestor:
    """El canal de esta bóveda: dónde quiere escuchar, si escucha y por qué no. Una copia por aplicación."""

    def __init__(self, app, cfg):
        self._app, self._cfg = app, cfg
        self._fichero = pathlib.Path(cfg.estado) / "canal-lan.json"
        self._turno = threading.RLock()                    # abrir, cerrar y parar, de uno en uno; el hilo no lo toma nunca
        self._cerrojo = threading.Lock()                   # los cuatro campos de abajo
        self._servidor: Servidor | None = None
        self._hilo: threading.Thread | None = None
        self._parada = threading.Event()
        self._motivo = ""

    # ── Lo que se quiere ─────────────────────────────────────────────────────
    @property
    def fijo(self) -> bool:
        """Lo dice la configuración (BOVEDA_AGENTES_LAN): desde la web ni se abre ni se cierra."""
        return bool(self._cfg.agentes_lan)

    @property
    def posible(self) -> bool:
        return self._cfg.modo in ("produccion", "personal") and not self._cfg.instalacion

    def _contenedor(self) -> bool:
        return self._cfg.empaquetado == "docker"

    def ajuste(self) -> dict | None:
        """{ip, puerto, direccion} o None si no se ha abierto. Un fichero que no se entiende es «cerrado»."""
        if not self.posible:
            return None
        if self.fijo:
            ip, puerto = R.validar_escucha(self._cfg.agentes_lan, contenedor=self._contenedor(), web=self._cfg.puerto)
            return {"ip": ip, "puerto": puerto, "direccion": self._cfg.agentes_lan_direccion or R.con_puerto(ip, puerto)}
        try:
            d = json.loads(self._fichero.read_text(encoding="utf-8"))
            ip, puerto = R.validar_escucha(d["escucha"], web=self._cfg.puerto)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("canal de agentes en la red local: %s no se entiende; queda cerrado", self._fichero.name)
            return None
        return {"ip": ip, "puerto": puerto, "direccion": R.con_puerto(ip, puerto)}

    def estado(self) -> dict:
        a = self.ajuste()
        with self._cerrojo:
            s, motivo = self._servidor, self._motivo
        huella = ""
        if a:
            try:
                huella = identidad_tls(self._cfg.estado)[1]
            except (OSError, ValueError) as e:
                motivo = f"no puedo leer el certificado del canal: {_porque(e)}"
        return {"posible": self.posible, "fijo": self.fijo, "querido": a is not None, "motivo": motivo,
                "abierto": s is not None and bool(huella), "direccion": a["direccion"] if a else "",
                "fuera": s.fuera() if s else [], "huella": huella}

    # ── Desde la web ─────────────────────────────────────────────────────────
    def abrir(self, escucha: str) -> dict:
        """Abre ya, y lo deja escrito para la próxima vez que arranque la web. Si no puede escuchar ahí, no escribe nada."""
        if not self.posible or self.fijo:
            raise EntradaInvalida("El canal de la red local no se cambia desde la web en esta instalación.")
        ip, puerto = R.validar_escucha(escucha, web=self._cfg.puerto)
        with self._turno:
            antes = self.ajuste()
            self.parar()
            try:
                servidor = self._crear(ip, puerto)
            except (OSError, ValueError) as e:
                if antes:
                    self.arrancar()
                raise EntradaInvalida(f"No puedo escuchar en {R.con_puerto(ip, puerto)}: {_porque(e)}") from None
            _escribir(self._fichero, json.dumps({"escucha": R.con_puerto(ip, puerto)}).encode())
            self._servir(servidor)
        return self.estado()

    def cerrar(self) -> None:
        if self.fijo:
            raise EntradaInvalida("El canal lo abre la configuración (BOVEDA_AGENTES_LAN): quítala ahí para cerrarlo.")
        with self._turno:
            self._fichero.unlink(missing_ok=True)
            self.parar()

    # ── El hilo ──────────────────────────────────────────────────────────────
    def _crear(self, ip: str, puerto: int) -> Servidor:
        pem, _ = identidad_tls(self._cfg.estado)
        almacen = self._app.extensions["boveda"]["agentes"]
        return Servidor(ip, puerto, CanalLan(self._app), _contexto(pem), almacen.admite)

    def arrancar(self) -> None:
        """Al arrancar la web. Si la IP aún no está (la red tarda), reintenta en su hilo y lo dice en el diario."""
        with self._turno:
            if self._hilo is None and self.ajuste():
                self._servir(None)

    def _servir(self, servidor: Servidor | None) -> None:
        parada = threading.Event()
        hilo = threading.Thread(target=self._bucle, args=(servidor, parada), name="canal-lan", daemon=True)
        with self._cerrojo:
            self._parada, self._servidor, self._hilo, self._motivo = parada, servidor, hilo, ""
        hilo.start()

    def _anotar(self, parada: threading.Event, servidor: Servidor | None, motivo: str = "") -> None:
        """Lo que hace este hilo, si sigue siendo el del canal (tras `parar`, ya no cuenta)."""
        with self._cerrojo:
            if self._parada is parada and not parada.is_set():
                self._servidor, self._motivo = servidor, motivo

    def _bucle(self, servidor: Servidor | None, parada: threading.Event) -> None:
        fallos, dicho = 0, ""
        while not parada.is_set():
            if servidor is None:
                try:
                    a = self.ajuste()
                    if a is None:
                        return
                    servidor = self._crear(a["ip"], a["puerto"])
                except Exception as e:                     # noqa: BLE001 - el hilo no muere en silencio
                    motivo = _porque(e)
                    self._anotar(parada, None, motivo)
                    if motivo != dicho:
                        log.error("canal de agentes en la red local CERRADO: %s. La web sigue; vuelvo a probar", motivo)
                        dicho = motivo
                    parada.wait(PAUSAS[min(fallos, len(PAUSAS) - 1)])
                    fallos += 1
                    continue
            self._anotar(parada, servidor)
            log.info("canal de agentes en la red local abierto en %s:%s", *servidor.server_address[:2])
            try:
                servidor.servir(parada)
            except Exception:                              # noqa: BLE001
                log.exception("canal de agentes en la red local: se cayó; vuelvo a abrirlo")
                self._anotar(parada, None, "se cayó; lo vuelvo a abrir")
                parada.wait(PAUSAS[0])
            finally:
                servidor.server_close()
                servidor.colgar_todas()
            servidor, fallos, dicho = None, 0, ""

    def parar(self) -> None:
        with self._turno:
            with self._cerrojo:
                hilo = self._hilo
                self._parada.set()
                self._hilo = self._servidor = None
                self._motivo = ""
            if hilo is not None:
                hilo.join(timeout=5)


def _porque(e: Exception) -> str:
    n = getattr(e, "errno", None)
    if n == errno.EADDRNOTAVAIL:
        return "esa IP no es de esta máquina"
    if n == errno.EADDRINUSE:
        return "ese puerto ya lo usa otro programa"
    return getattr(e, "strerror", None) or str(e) or type(e).__name__


def ips_de_esta_maquina() -> list[str]:
    """Las IP de red local de esta máquina, para ofrecerlas en el formulario. Vacía si no se puede saber: se escribe a mano."""
    try:
        r = subprocess.run(["ip", "-j", "-4", "addr", "show", "up"], capture_output=True, text=True, timeout=5,
                           env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"})
        interfaces = json.loads(r.stdout) if r.returncode == 0 else []
        out = []
        for i in interfaces:
            if str(i.get("ifname", "")).startswith(NO_SON_LA_LAN):
                continue
            for a in i.get("addr_info") or []:
                ip = R.ip_de(a.get("local", ""))
                if ip is not None and R._dentro(ip, R.REDES_LOCALES):
                    out.append(str(ip))
        return out
    except (OSError, ValueError, AttributeError, TypeError, subprocess.SubprocessError):
        return []
