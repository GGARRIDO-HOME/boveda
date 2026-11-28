"""Cliente de la web para el ayudante de root (docs/INSTALADOR-WEB.md §2). La web no tiene root: todo lo que
necesita root se pide por el socket, y solo con los verbos de `ayudante_protocolo`.

Reglas de este fichero:
- nunca registra ni enseña los argumentos (un código de instalación o una lista de logins no salen de aquí);
- todo error se convierte en `ErrorAyudante` con un texto para la persona, sin valores;
- cada llamada tiene tiempo límite: un ayudante colgado no cuelga la web.

Forma esperada de `resultado` de `estado` (la fija el servidor, `boveda/ayudante.py`, fase A1):
    {"instalada": bool, "codigo_vigente": bool,
     "boveda": {"activa": bool},
     "tailscale": {"backend_state": str, "dns_name": str, "serve": bool, "funnel": bool},
     "version": {"actual": str, "verificada": bool}}
"""
import logging
import socket

from . import ayudante_protocolo as P

log = logging.getLogger("boveda.ayudante")   # nunca con argumentos: solo el verbo y el motivo

TIEMPO_LIMITE = 20.0   # segundos por llamada, salvo los verbos largos (ver P.TIEMPO_VERBO)


def tiempo_de(verbo: str) -> float:
    """Lo que la web espera por un verbo: el del ayudante más un margen, o TIEMPO_LIMITE si el verbo es corto."""
    if verbo in P.TIEMPO_VERBO:
        return float(P.TIEMPO_VERBO[verbo] + P.MARGEN_CLIENTE)
    return TIEMPO_LIMITE


class ErrorAyudante(Exception):
    """Un motivo para la persona. Nunca contiene un argumento de la llamada."""


def llamar(verbo: str, args: dict | None = None, *, socket_path: str = P.SOCKET,
           tiempo: float | None = None) -> dict:
    """Una petición, una respuesta. -> el `resultado` del ayudante. Lanza ErrorAyudante."""
    log.debug("llamada al ayudante: %s", verbo)
    try:
        linea = P.codificar_peticion(verbo, args)
    except P.ErrorProtocolo as e:
        raise ErrorAyudante(str(e)) from None
    if tiempo is None:
        tiempo = tiempo_de(verbo)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(tiempo)
    try:
        sock.connect(socket_path)
        sock.sendall(linea)
        recibido = bytearray()
        while not recibido.endswith(b"\n"):
            trozo = sock.recv(4096)
            if not trozo:
                break
            recibido += trozo
            if len(recibido) > P.MAX_LINEA:
                raise ErrorAyudante("el ayudante contestó con un mensaje demasiado largo")
    except TimeoutError:
        log.warning("el ayudante no contestó a tiempo (%s)", verbo)
        raise ErrorAyudante("el ayudante no contestó a tiempo") from None
    except (FileNotFoundError, ConnectionRefusedError):
        raise ErrorAyudante("el ayudante no está activo (boveda-ayudante.socket)") from None
    except PermissionError:
        raise ErrorAyudante("el ayudante no admite esta conexión (¿es la web el usuario boveda?)") from None
    except OSError:
        raise ErrorAyudante("fallo de conexión con el ayudante") from None
    finally:
        sock.close()
    try:
        respuesta = P.decodificar_respuesta(bytes(recibido))
    except P.ErrorProtocolo:
        raise ErrorAyudante("el ayudante contestó algo que no entiendo") from None
    if not respuesta["ok"]:
        raise ErrorAyudante(respuesta["error"])
    return respuesta["resultado"]


def estado(socket_path: str = P.SOCKET) -> dict:
    return llamar("estado", socket_path=socket_path)


def comprobar_codigo(codigo: str, socket_path: str = P.SOCKET) -> bool:
    """El código se quema en el ayudante si acierta (o tras 5 fallos). Devuelve solo si vale."""
    return bool(llamar("comprobar_codigo", {"codigo": codigo}, socket_path=socket_path).get("valido") is True)


def escribir_env(socket_path: str = P.SOCKET, **variables: str) -> None:
    llamar("escribir_env", variables, socket_path=socket_path)


def marcar_instalada(socket_path: str = P.SOCKET) -> None:
    llamar("marcar_instalada", socket_path=socket_path)


def reiniciar_boveda(socket_path: str = P.SOCKET) -> None:
    llamar("reiniciar_boveda", socket_path=socket_path)
