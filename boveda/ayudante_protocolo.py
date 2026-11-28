"""Protocolo entre la web (usuario `boveda`) y el ayudante con root. Ver docs/INSTALADOR-WEB.md §2.

Una petición y una respuesta por conexión al socket Unix, cada una UNA línea JSON terminada en "\n",
de MAX_LINEA bytes como mucho:

    petición:  {"verbo": "<nombre>", "args": {"<arg>": "<texto>", ...}}
    respuesta: {"ok": true, "resultado": {...}}  |  {"ok": false, "error": "<texto para la persona>"}

La lista de verbos es CERRADA y cada argumento es un texto que tiene que casar ENTERO con su expresión.
Lo que no está aquí no existe: ni órdenes libres, ni `tailscale funnel`, ni cambiar el firmante fijado.
Ningún verbo devuelve un valor secreto. `comprobar_codigo` recibe el código de instalación, que es de un
solo uso, y no lo devuelve nunca.

Este módulo no hace nada con root ni con la red: solo codifica, decodifica y valida. Lo importan los
dos lados (el ayudante, `boveda/ayudante.py`, y el cliente de la web).
"""
import json
import re

SOCKET = "/run/boveda/ayudante.sock"
MAX_LINEA = 64 * 1024

# Alfabeto del código de instalación: sin 0/O ni 1/I, para dictarlo sin dudas. 16 símbolos, ~80 bits.
ALFABETO_CODIGO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_SIMBOLO = "[A-HJ-NP-Z2-9]"
RE_CODIGO = rf"{_SIMBOLO}{{4}}(?:-{_SIMBOLO}{{4}}){{3}}"
_LOGIN = r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}"
RE_LOGINS = rf"{_LOGIN}(?:,{_LOGIN}){{0,19}}"
RE_GUESTS = r"(?:[1-9][0-9]{0,5}(?:,[1-9][0-9]{0,5}){0,99})?"
# Como `instalar.sh --version` (vX.Y.Z). Sin «-rc»: instalar.sh no acepta una candidata, así que el protocolo
# tampoco la deja pasar (antes la aceptaba y el instalador la rechazaba después, con la lista ya enseñada).
RE_ETIQUETA = r"v[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}"

# verbo -> {argumento: expresión}. `escribir_env` admite uno o varios de sus argumentos; el resto de
# verbos, exactamente los suyos.
VERBOS: dict[str, dict[str, str]] = {
    "estado": {},
    "comprobar_codigo": {"codigo": RE_CODIGO},
    "escribir_env": {"BOVEDA_LOGINS": RE_LOGINS, "BOVEDA_AGENTES_PROHIBIDOS": RE_GUESTS},
    "tailscale_serve": {},
    "reiniciar_boveda": {},
    "marcar_instalada": {},
    "instalar_version": {"etiqueta": RE_ETIQUETA},
    "volver_version": {"etiqueta": RE_ETIQUETA},
}
_PARCIALES = {"escribir_env"}

# Cuánto puede tardar cada verbo que hace trabajo largo, en segundos. El ayudante lo reparte en sus pasos (ver
# boveda/ayudante.py: PLAZO_PREPARAR, PLAZO_FETCH, PLAZO_INSTALAR) y la web espera ese total más un margen. Lo que
# no esté aquí se contesta en TIEMPO_LIMITE de la web (20 s).
TIEMPO_VERBO: dict[str, int] = {"instalar_version": 2400, "volver_version": 120}
MARGEN_CLIENTE = 30


class ErrorProtocolo(ValueError):
    """Petición o respuesta mal formada. El texto se puede enseñar: no repite ningún valor."""


def validar(verbo, args) -> tuple[str, dict]:
    if not isinstance(verbo, str) or verbo not in VERBOS:
        raise ErrorProtocolo("verbo desconocido")
    if not isinstance(args, dict):
        raise ErrorProtocolo("los argumentos van en un objeto")
    permitidos = VERBOS[verbo]
    sobran = set(args) - set(permitidos)
    if sobran:
        raise ErrorProtocolo(f"{verbo}: argumentos no admitidos: {', '.join(sorted(map(str, sobran)))}")
    if verbo in _PARCIALES:
        if not args:
            raise ErrorProtocolo(f"{verbo}: falta al menos un argumento")
    elif set(args) != set(permitidos):
        raise ErrorProtocolo(f"{verbo}: faltan argumentos: {', '.join(sorted(set(permitidos) - set(args)))}")
    for nombre, valor in args.items():
        if not isinstance(valor, str) or not re.fullmatch(permitidos[nombre], valor):
            raise ErrorProtocolo(f"{verbo}: {nombre} no tiene la forma esperada")
    return verbo, dict(args)


def _linea(obj) -> bytes:
    datos = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"
    if len(datos) > MAX_LINEA:
        raise ErrorProtocolo("mensaje demasiado largo")
    return datos


def _leer(linea: bytes) -> dict:
    if not isinstance(linea, (bytes, bytearray)) or len(linea) > MAX_LINEA:
        raise ErrorProtocolo("mensaje demasiado largo o vacío")
    if not linea.endswith(b"\n") or b"\n" in linea[:-1]:
        raise ErrorProtocolo("un mensaje es una sola línea terminada en salto de línea")
    try:
        obj = json.loads(linea.decode("ascii"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ErrorProtocolo("JSON no válido") from None
    if not isinstance(obj, dict):
        raise ErrorProtocolo("el mensaje es un objeto JSON")
    return obj


def codificar_peticion(verbo: str, args: dict | None = None) -> bytes:
    verbo, args = validar(verbo, args or {})
    return _linea({"verbo": verbo, "args": args})


def decodificar_peticion(linea: bytes) -> tuple[str, dict]:
    obj = _leer(linea)
    if set(obj) != {"verbo", "args"}:
        raise ErrorProtocolo("la petición lleva exactamente verbo y args")
    return validar(obj["verbo"], obj["args"])


def codificar_respuesta(ok: bool, resultado: dict | None = None, error: str | None = None) -> bytes:
    if ok:
        return _linea({"ok": True, "resultado": resultado or {}})
    return _linea({"ok": False, "error": str(error or "error")})


def decodificar_respuesta(linea: bytes) -> dict:
    obj = _leer(linea)
    if obj.get("ok") is True and isinstance(obj.get("resultado"), dict) and set(obj) == {"ok", "resultado"}:
        return obj
    if obj.get("ok") is False and isinstance(obj.get("error"), str) and set(obj) == {"ok", "error"}:
        return obj
    raise ErrorProtocolo("respuesta mal formada")
