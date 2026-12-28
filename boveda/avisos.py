"""0.9.0: avisos por los canales que da de alta cada instalación (docs/DISENO-0.9.md §4).

Un canal es correo, Telegram o un webhook. Se da de alta en Configuración › Avisos y no se usa hasta que la persona
escribe en la web el código que la bóveda le mandó por él: así se sabe que llega. Recomendables, no obligatorios.

Dónde vive cada cosa (en el estado, nunca en el repo de datos):

  avisos.json           los canales sin sus secretos, la hora de la comprobación nocturna, su último resultado,
                        los sitios desde los que ya entró cada persona (huellas, no IP) y quién tenía acceso
  avisos-secretos.json  la contraseña, el token, la URL del webhook o el valor de su cabecera (0600)
  avisos.jsonl          lo que se mandó: cuándo, qué evento, el texto y si llegó. Nunca un valor

Los secretos de un canal no van al vault: la comprobación nocturna avisa sin la sesión abierta, y la bóveda no guarda
la identidad abierta para un temporizador (decisión D2). Con ellos solo se puede mandar un mensaje por ese canal.

La web no abre conexiones (tests/test_web_seguridad.py): lo manda el hijo `boveda.motor.avisos`, con los datos por
stdin. Cada aviso sale en un hilo aparte: un canal lento no frena la petición que lo causó.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import logging
import os
import pathlib
import platform
import re
import secrets
import tempfile
import threading
import time

from . import avisos_forma as F

log = logging.getLogger("boveda")

TIPOS = {"correo": "Correo", "telegram": "Telegram", "webhook": "Webhook"}
# campo -> secreto. El orden es el del formulario.
CAMPOS = {
    "correo": (("servidor", False), ("puerto", False), ("seguridad", False), ("usuario", False),
               ("contrasena", True), ("remitente", False), ("destinatario", False)),
    "telegram": (("token", True), ("chat", False)),
    "webhook": (("url", True), ("cabecera", False), ("valor_cabecera", True)),
}
NOMBRE = re.compile(r"[\w .-]{1,40}")
ID = re.compile(r"[0-9a-f]{8}")
CODIGO = re.compile(r"[0-9]{6}")
HORA = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
HORA_DEFECTO = "03:30"
VIDA_CODIGO = 15 * 60
MAX_INTENTOS = 5
MAX_CANALES = 10
MAX_SITIOS = 50                  # por persona
MAX_REGISTRO = 2000              # líneas que se guardan de lo enviado

# Lo que se avisa de la auditoría: acción -> (evento, texto). `{quien}` y los campos con su nombre; ninguno lleva un
# valor (registros._comprobar ya los rechaza en la auditoría).
DE_LA_AUDITORIA = {
    "acceso-passkey-alta": ("passkey", "Passkey nueva en la cuenta de {quien}."),
    "acceso-passkey-baja": ("passkey", "Se quitó una passkey de la cuenta de {quien}."),
    "acceso-contrasena": ("sesion", "{quien} cambió su contraseña de acceso."),
    "desbloqueo-limitado": ("sesion", "Demasiados intentos fallidos de desbloquear la bóveda desde {origen}: se frenan "
                                      "durante un rato."),
    "clave-entrada": ("clave-entrada", "Clave de entrada en nodos y destinos: «{paso}» por {quien}, {resultado} "
                                       "(fase: {fase}). Míralo en Claves SSH › Clave de entrada."),
    "aceptar-motor": ("version", "{quien} aceptó otra versión del motor o de los datos."),
    "repositorio-conectar": ("repositorio", "{quien} cambió la copia remota: {resultado}."),
    "repositorio-quitar": ("repositorio", "{quien} quitó la copia remota: {resultado}."),
    "nodo-conectar": ("infraestructura", "{quien} conectó el nodo {nodo}."),
    "nodo-quitar": ("infraestructura", "{quien} quitó el nodo {nodo}."),
    "destino-alta": ("infraestructura", "{quien} dio de alta el destino {destino}."),
    "destino-quitar": ("infraestructura", "{quien} quitó el destino {destino}."),
    "acceso-directo": ("infraestructura", "{quien} dio acceso directo al CT {ct} de {nodo} como {destino}: "
                                          "{resultado}."),
    "testigo-crear": ("agentes", "{quien} creó el token de agente «{nombre}» ({alcance})."),
    "miembro-invitar": ("miembros", "{quien} invitó a «{usuario}» ({papel})."),
    "miembro-papel": ("miembros", "{quien} cambió lo que puede hacer «{usuario}»: de {antes} a {papel}."),
    "miembro-quitar": ("miembros", "{quien} quitó a «{usuario}»."),
    "frase-propia": ("miembros", "{quien} puso o cambió su frase para abrir la bóveda."),
    "propuesta-de-persona": ("agentes", "{quien} propone un cambio en la bóveda ({tipo}). Míralo en el Resumen."),
    "propuesta-de-persona-rechazada": ("agentes", "{quien} mandó una propuesta con el valor de un secreto dentro. No se guardó. Van {veces} hoy."),
    "canal-lan-abrir": ("agentes", "{quien} abrió el canal de agentes en la red local, en {escucha}."),
    "agente-conectado": ("agentes", "El agente «{nombre}» ({alcance}) se conectó por primera vez, desde {maquina}."),
    "avisos-canal-comprobado": ("avisos", "Canal de aviso nuevo: «{nombre}» ({tipo}), dado de alta por {quien}."),
    "avisos-hora": ("avisos", "{quien} cambió la hora de la comprobación nocturna a {hora}."),
}
EVENTOS = {"sesion": "Sesiones", "passkey": "Passkeys", "clave-entrada": "Clave de entrada", "version": "Versiones",
           "repositorio": "Copia remota", "infraestructura": "Nodos y destinos", "agentes": "Agentes y propuestas", "miembros": "Personas",
           "a-medias": "Operaciones a medias", "nocturna": "Comprobación nocturna", "avisos": "Avisos",
           "prueba": "Prueba", "codigo": "Código de alta", "nivel": "Niveles", "root": "Root"}


class Error(Exception):
    pass


def _ahora_iso(reloj) -> str:
    return _dt.datetime.fromtimestamp(reloj(), _dt.timezone.utc).isoformat(timespec="seconds")


def _escribir(ruta: pathlib.Path, datos) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=f".{ruta.name}-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(datos, f, ensure_ascii=False, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _leer(ruta: pathlib.Path) -> dict:
    try:
        d = json.loads(ruta.read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _por_que_no_se_lee(ruta: pathlib.Path) -> str:
    """'' si se lee o si no existe todavía; si no, el motivo."""
    try:
        return "" if isinstance(json.loads(ruta.read_text()), dict) else "su contenido no es el de la bóveda"
    except FileNotFoundError:
        return ""
    except OSError as e:
        return e.strerror or type(e).__name__
    except ValueError:
        return "está dañado"


def destino_visible(canal: dict) -> str:
    """A dónde llega, sin secretos: el destinatario, el chat o el servidor del webhook (sin ruta: suele llevar el
    token)."""
    d = canal.get("datos") or {}
    if canal.get("tipo") == "correo":
        return f"{d.get('destinatario', '?')} por {d.get('servidor', '?')}"
    if canal.get("tipo") == "telegram":
        return f"chat {d.get('chat', '?')}"
    return d.get("servidor", "?")


class Avisos:
    def __init__(self, estado: pathlib.Path, enviar, reloj=time.time, en_segundo_plano: bool = True,
                 origen=lambda: "?"):
        self.ruta = pathlib.Path(estado) / "avisos.json"
        self.ruta_secretos = pathlib.Path(estado) / "avisos-secretos.json"
        self.ruta_registro = pathlib.Path(estado) / "avisos.jsonl"
        self.enviar = enviar                 # (carga: bytes) -> (ok, motivo)
        self.reloj = reloj
        self.en_segundo_plano = en_segundo_plano
        self.origen = origen                 # -> desde dónde llega la petición de ahora
        self.equipo = (platform.node() or "bóveda")[:40]
        self._lock = threading.RLock()

    # ── estado ────────────────────────────────────────────────────────────────
    def leer(self) -> dict:
        with self._lock:
            d = _leer(self.ruta)
        d.setdefault("canales", [])
        d.setdefault("hora", HORA_DEFECTO)
        return d

    def problema(self) -> str:
        """Por qué los avisos no funcionan, o ''. Un fichero que existe y no se lee NO es «no hay canales»: antes la
        primera entrada desde un sitio nuevo lo reescribía vacío y un fallo pasajero dejaba la bóveda muda para siempre
        (auditoría 2026-12)."""
        for ruta in (self.ruta, self.ruta_secretos):
            motivo = _por_que_no_se_lee(ruta)
            if motivo:
                return f"{ruta}: {motivo}"
        return ""

    def _guardar(self, d: dict) -> None:
        problema = self.problema()
        if problema:
            raise Error(f"no se puede leer la configuración de los avisos y no se escribe encima ({problema})")
        _escribir(self.ruta, d)

    def canales(self) -> list:
        return [dict(c, destino=destino_visible(c)) for c in self.leer()["canales"]]

    def comprobados(self) -> list:
        return [c for c in self.canales() if c.get("comprobado")]

    def canal(self, cid: str) -> dict:
        for c in self.leer()["canales"]:
            if c["id"] == cid:
                return c
        raise Error("ese canal no existe")

    # ── alta, código, prueba, baja ────────────────────────────────────────────
    def anadir(self, tipo: str, nombre: str, campos: dict, quien: str) -> tuple[dict, bool, str]:
        """Da de alta un canal SIN comprobar y le manda el código. -> (canal, enviado, motivo)."""
        if tipo not in CAMPOS:
            raise Error("tipo de canal no válido")
        if not isinstance(nombre, str) or not NOMBRE.fullmatch(nombre.strip()):
            raise Error("el nombre del canal: de 1 a 40 letras, números, espacios, puntos o guiones")
        datos = {k: (campos.get(k) or "").strip() for k, sec in CAMPOS[tipo] if not sec}
        secretos = {k: campos.get(k) or "" for k, sec in CAMPOS[tipo] if sec}
        if tipo == "correo" and datos.get("seguridad") not in F.SEGURIDAD:
            datos["seguridad"] = "starttls"
        try:
            F.validar({"tipo": tipo, "datos": datos, "secretos": secretos, "texto": "x"})
        except F.Invalido as e:
            raise Error(str(e)) from None
        if tipo == "webhook":
            datos["servidor"] = re.match(r"https?://([^/:]+)", secretos["url"]).group(1)
        with self._lock:
            d = self.leer()
            if len(d["canales"]) >= MAX_CANALES:
                raise Error(f"como mucho {MAX_CANALES} canales")
            canal = {"id": secrets.token_hex(4), "tipo": tipo, "nombre": nombre.strip(), "datos": datos,
                     "creado": _ahora_iso(self.reloj), "por": quien, "comprobado": ""}
            d["canales"].append(canal)
            self._guardar(d)
            sec = _leer(self.ruta_secretos)
            sec[canal["id"]] = {k: v for k, v in secretos.items() if v}
            _escribir(self.ruta_secretos, sec)
        ok, motivo = self.mandar_codigo(canal["id"])
        return canal, ok, motivo

    def mandar_codigo(self, cid: str) -> tuple[bool, str]:
        codigo = f"{secrets.randbelow(10 ** 6):06d}"
        with self._lock:
            d = self.leer()
            c = next((x for x in d["canales"] if x["id"] == cid), None)
            if c is None:
                raise Error("ese canal no existe")
            c["codigo"] = {"huella": hashlib.sha256(codigo.encode()).hexdigest(),
                           "hasta": self.reloj() + VIDA_CODIGO, "intentos": 0}
            self._guardar(d)
        texto = (f"Código para dar de alta este canal de aviso en la bóveda: {codigo}\n"
                 f"Escríbelo en Configuración › Avisos. Caduca en {VIDA_CODIGO // 60} minutos.")
        return self._a_uno(c, "codigo", "Código de alta", texto, registrar_texto="(código de alta)")

    def comprobar(self, cid: str, codigo: str) -> None:
        with self._lock:
            d = self.leer()
            c = next((x for x in d["canales"] if x["id"] == cid), None)
            if c is None:
                raise Error("ese canal no existe")
            k = c.get("codigo") or {}
            if not k or self.reloj() > k.get("hasta", 0) or k.get("intentos", 0) >= MAX_INTENTOS:
                raise Error("el código caducó o se agotaron los intentos: pide otro")
            k["intentos"] = k.get("intentos", 0) + 1
            bueno = isinstance(codigo, str) and CODIGO.fullmatch(codigo.strip() or "x") and hmac.compare_digest(
                hashlib.sha256(codigo.strip().encode()).hexdigest(), k.get("huella", ""))
            if bueno:
                c.pop("codigo", None)
                c["comprobado"] = _ahora_iso(self.reloj)
            self._guardar(d)
        if not bueno:
            raise Error("ese no es el código")

    def probar(self, cid: str) -> tuple[bool, str]:
        c = self.canal(cid)
        return self._a_uno(c, "prueba", "Prueba", "Prueba de aviso de la bóveda: si lo lees, este canal funciona.")

    def quitar(self, cid: str, quien: str) -> None:
        c = self.canal(cid)
        # Se avisa ANTES de quitarlo, también por él: quien calla un canal no lo hace sin que se sepa.
        self.avisar("avisos", f"{quien} quitó el canal de aviso «{c['nombre']}» ({TIPOS[c['tipo']]}).")
        with self._lock:
            d = self.leer()
            d["canales"] = [x for x in d["canales"] if x["id"] != cid]
            self._guardar(d)
            sec = _leer(self.ruta_secretos)
            sec.pop(cid, None)
            _escribir(self.ruta_secretos, sec)

    def poner_hora(self, hora: str) -> None:
        if hora != "" and not HORA.fullmatch(hora or ""):
            raise Error("la hora es HH:MM (por ejemplo 03:30), o vacía para no hacerla")
        with self._lock:
            d = self.leer()
            d["hora"] = hora
            self._guardar(d)

    # ── envío ─────────────────────────────────────────────────────────────────
    def _carga(self, c: dict, evento: str, asunto: str, texto: str) -> bytes:
        sec = _leer(self.ruta_secretos).get(c["id"]) or {}
        datos = {k: v for k, v in (c.get("datos") or {}).items() if k != "servidor" or c["tipo"] == "correo"}
        return json.dumps({"tipo": c["tipo"], "datos": datos, "secretos": sec, "evento": evento,
                           "asunto": f"Bóveda ({self.equipo}): {asunto}", "texto": texto},
                          ensure_ascii=False).encode()

    def _a_uno(self, c: dict, evento: str, asunto: str, texto: str, registrar_texto: str | None = None):
        try:
            ok, motivo = self.enviar(self._carga(c, evento, asunto, texto))
        except Exception as e:  # noqa: BLE001 - un canal roto no tumba nada
            ok, motivo = False, f"no se pudo lanzar el envío ({type(e).__name__})"
        self._anotar(evento, registrar_texto if registrar_texto is not None else texto, {c["id"]: [ok, motivo]})
        return ok, motivo

    def _anotar(self, evento: str, texto: str, canales: dict) -> None:
        linea = json.dumps({"cuando": _ahora_iso(self.reloj), "evento": evento, "texto": texto[:600],
                            "canales": canales}, ensure_ascii=False)
        with self._lock:
            try:
                previas = self.ruta_registro.read_text().splitlines()[-(MAX_REGISTRO - 1):]
            except OSError:
                previas = []
            fd = os.open(self.ruta_registro, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write("\n".join([*previas, linea]) + "\n")

    def registro(self, n: int = 30) -> list:
        try:
            lineas = self.ruta_registro.read_text().splitlines()[-n:]
        except OSError:
            return []
        salida = []
        for l in reversed(lineas):
            try:
                salida.append(json.loads(l))
            except ValueError:
                continue
        return salida

    def avisar(self, evento: str, texto: str, asunto: str | None = None, esperar: float = 0) -> None:
        """Manda `texto` por cada canal comprobado. Sin canales, solo queda en el registro de avisos. `esperar`: segundos
        que se da al envío antes de volver, para lo que reinicia la web justo después (el hilo moriría con ella)."""
        canales = self.comprobados()
        asunto = asunto or EVENTOS.get(evento, "Aviso")
        if not canales:
            self._anotar(evento, texto, {})
            return

        def hacer():
            resultado = {}
            for c in canales:
                try:
                    resultado[c["id"]] = list(self.enviar(self._carga(c, evento, asunto, texto)))
                except Exception as e:  # noqa: BLE001
                    resultado[c["id"]] = [False, f"no se pudo lanzar el envío ({type(e).__name__})"]
            self._anotar(evento, texto, resultado)
        if self.en_segundo_plano:
            hilo = threading.Thread(target=hacer, name=f"aviso-{evento}", daemon=True)
            hilo.start()
            if esperar:
                hilo.join(esperar)
        else:
            hacer()

    # ── de la auditoría ───────────────────────────────────────────────────────
    def sitio_nuevo(self, quien: str, origen: str) -> bool:
        """¿Es la primera vez que `quien` entra desde `origen`? Se guarda una huella, no la dirección."""
        h = hashlib.sha256(f"{quien}\0{origen}".encode()).hexdigest()[:24]
        with self._lock:
            d = self.leer()
            sitios = d.setdefault("sitios", {}).setdefault(quien, [])
            if h in sitios:
                return False
            sitios.append(h)
            del sitios[:-MAX_SITIOS]
            if self.problema():
                return False
            self._guardar(d)
        return True

    def oyente(self, accion: str, quien: str, campos: dict) -> None:
        """Lo llama la auditoría tras cada línea (registros.Auditoria.oyente)."""
        if accion == "acceso-entrada":
            origen = self.origen() or "?"
            if self.sitio_nuevo(quien, origen):
                self.avisar("sesion", f"{quien} entró en la bóveda desde un sitio nuevo ({origen}, "
                                      f"con {campos.get('via', '?')}).")
            return
        regla = DE_LA_AUDITORIA.get(accion)
        if regla is None:
            return
        evento, plantilla = regla
        valores = {k: str(v)[:80] for k, v in campos.items() if isinstance(v, (str, int))}
        try:
            texto = plantilla.format_map(_Faltan(quien=quien, **valores))
        except (ValueError, KeyError):
            texto = f"{accion} por {quien}"
        self.avisar(evento, texto)

    # ── comprobación nocturna (A10) ───────────────────────────────────────────
    def toca_nocturna(self, ahora: _dt.datetime) -> bool:
        """¿Ya pasó la hora de hoy y no se ha hecho hoy? `ahora` en la hora local."""
        d = self.leer()
        hora = d.get("hora", HORA_DEFECTO)
        if not hora:
            return False
        h, m = (int(x) for x in hora.split(":"))
        if (ahora.hour, ahora.minute) < (h, m):
            return False
        return (d.get("nocturna") or {}).get("dia") != ahora.date().isoformat()

    def marcar_nocturna(self, ahora: _dt.datetime, hallazgos: list, mirado: dict) -> None:
        with self._lock:
            d = self.leer()
            d["nocturna"] = {"dia": ahora.date().isoformat(), "cuando": _ahora_iso(self.reloj),
                             "hallazgos": hallazgos[:100], "mirado": mirado}
            if not self.problema():
                self._guardar(d)

    def personas(self, actuales: dict) -> list:
        """Las personas y sus passkeys desde la última vez: -> textos de lo nuevo. `actuales`: {usuario: nº passkeys}.
        Así sale también quien se dio de alta desde la consola, que no pasa por la web."""
        with self._lock:
            d = self.leer()
            antes = d.get("personas")
            d["personas"] = actuales
            if self.problema():
                return []
            self._guardar(d)
        if not isinstance(antes, dict):
            return []
        nuevas = [f"Persona nueva con acceso: {u}." for u in sorted(set(actuales) - set(antes))]
        nuevas += [f"{u} tiene {n - antes[u]} passkey(s) más que ayer." for u, n in sorted(actuales.items())
                   if u in antes and isinstance(antes[u], int) and n > antes[u]]
        return nuevas


class _Faltan(dict):
    def __missing__(self, k):
        return "?"
