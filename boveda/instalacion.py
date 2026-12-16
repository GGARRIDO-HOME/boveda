"""El asistente de instalación por pasos (docs/INSTALADOR-WEB.md §3). Solo existe con `Config.instalacion`:
producción sin la marca de «instalada». Con la marca, este módulo no registra ninguna ruta.

ENTRADA. Solo llegan peticiones con la cabecera `Tailscale-User-Login` (`app.py` lo comprueba antes que
nada). Primero se pide el código de un solo uso al ayudante (`comprobar_codigo`). Si vale, se abre una
sesión de instalación atada a ese login: cookie `Secure`, `HttpOnly`, `SameSite=Strict`, con CSRF en cada
POST y caducidad por inactividad (`BOVEDA_SESION_MIN`). Otro login con esa cookie → 403.

DIARIO. `BOVEDA_ESTADO/instalacion.json` guarda, por paso, solo `estado` y `hora`. Nunca valores. Las
claves PÚBLICAS de la identidad y del rescate, que los pasos 3 y 4 necesitan, van aparte, en
`BOVEDA_ESTADO/instalacion-claves.json` (0600): no son secretas, pero no son parte del diario.

PASOS. Cada paso es un `Paso` que se registra con `registrar()`:

    registrar(Paso(
        nombre="mi_paso",                  # clave en el diario: [a-z][a-z0-9_]{0,31}, única
        titulo="Lo que se ve",
        comprobar=lambda ctx: ...,         # True si ya está hecho (idempotente, se mira en cada vista)
        hacer=lambda ctx: Resultado(...),  # hace lo que falta; ctx.form trae el formulario
        plantilla="instalar/paso_mi_paso.html",   # el formulario; recibe `ver` (de vista())
        vista=lambda ctx: {...},           # datos extra para la plantilla (opcional)
        rehacible=False,                   # True: el POST ejecuta hacer aunque comprobar() ya sea True
        orden=60,                          # los de A usan 10-50; las fases siguientes, 60 y más
    ))

Los pasos van en orden: un paso no se hace si el anterior no está comprobado. Un módulo de otra fase se
añade a `MODULOS_DE_PASOS` (en este fichero) y `cargar_pasos()` lo importa al crear la app: al importarse,
su `registrar()` lo deja en la tabla.
"""
from __future__ import annotations

import datetime
import importlib
import json
import logging
import os
import pathlib
import re
import secrets
import threading
from dataclasses import dataclass, field
from typing import Callable

from flask import Blueprint, Response, abort, current_app, g, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException

import pyrage

from . import arranque as ARR
from . import frente as FR
from . import ayudante_cliente as AY
from . import ayudante_protocolo as P
from . import nuevo as N
from . import remoto as REM
from . import seguridad as S
from .ayudante_cliente import ErrorAyudante

COOKIE = "boveda_instalar"
RUTA_COOKIE = "/instalar"
DIARIO = "instalacion.json"
CLAVES = "instalacion-claves.json"
MODULOS_DE_PASOS: tuple = ("boveda.pasos_recuperacion", "boveda.instalacion_etapas")   # fase C: cada uno llama a registrar() al importarse
NOMBRE_PASO = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
log = logging.getLogger("boveda.instalacion")
bp = Blueprint("instalar", __name__, url_prefix="/instalar")


# ── Pasos ─────────────────────────────────────────────────────────────────────
@dataclass
class Ctx:
    """Lo que un paso necesita: la configuración, el login de quien instala y el formulario (si lo hay)."""
    cfg: object
    login: str
    form: dict = field(default_factory=dict)

    @property
    def socket(self) -> str:
        return self.cfg.ayudante_socket


@dataclass
class Resultado:
    ok: bool
    mensaje: str
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Paso:
    nombre: str
    titulo: str
    comprobar: Callable[[Ctx], bool]
    hacer: Callable[[Ctx], Resultado]
    plantilla: str
    vista: Callable[[Ctx], dict] = lambda ctx: {}
    rehacible: bool = False
    orden: int = 100


PASOS: list[Paso] = []


def registrar(paso: Paso) -> Paso:
    if not NOMBRE_PASO.match(paso.nombre):
        raise ValueError(f"nombre de paso no válido: {paso.nombre!r}")
    if any(p.nombre == paso.nombre for p in PASOS):
        raise ValueError(f"ya hay un paso llamado {paso.nombre!r}")
    PASOS.append(paso)
    PASOS.sort(key=lambda p: p.orden)
    return paso


def cargar_pasos() -> None:
    for modulo in MODULOS_DE_PASOS:
        importlib.import_module(modulo)


def paso_por_nombre(nombre: str) -> Paso | None:
    return next((p for p in PASOS if p.nombre == nombre), None)


# ── Claves públicas y diario ──────────────────────────────────────────────────
def _escribir_privado(ruta: pathlib.Path, texto: str) -> None:
    ruta.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + f".{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(texto)
    os.replace(tmp, ruta)


def leer_claves(cfg) -> dict | None:
    """Las claves públicas de la identidad («humana») y del rescate, o None si aún no existen. El rescate puede
    estar VACÍO: una identidad adoptada de una instalación anterior (0.2.x) no tenía clave de rescate registrada."""
    try:
        datos = json.loads((cfg.estado / CLAVES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(datos, dict) or not datos.get("humana"):
        return None
    return {"humana": str(datos["humana"]), "rescate": str(datos.get("rescate") or "")}


def guardar_claves(cfg, humana: str, rescate: str) -> None:
    _escribir_privado(cfg.estado / CLAVES, json.dumps({"humana": humana, "rescate": rescate}))


def leer_diario(cfg) -> dict:
    try:
        datos = json.loads((cfg.estado / DIARIO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"pasos": {}}
    return datos if isinstance(datos, dict) and isinstance(datos.get("pasos"), dict) else {"pasos": {}}


def anotar(cfg, nombre: str, estado: str) -> None:
    """Solo el nombre del paso, «hecho» o «fallo» y la hora. Ningún valor."""
    datos = leer_diario(cfg)
    datos["pasos"][nombre] = {"estado": estado, "hora": datetime.datetime.now(datetime.timezone.utc).isoformat(
        timespec="seconds")}
    _escribir_privado(cfg.estado / DIARIO, json.dumps(datos, ensure_ascii=False, indent=1))


def hecho_en_diario(cfg, nombre: str) -> bool:
    return leer_diario(cfg)["pasos"].get(nombre, {}).get("estado") == "hecho"


# ── Sesiones de instalación ───────────────────────────────────────────────────
@dataclass
class SesionInst:
    sid: str
    csrf: str
    login: str
    usada: float
    autorizada: bool = False


class Almacen:
    """Sesiones de instalación en memoria. Se pierden al reiniciar: entonces hace falta un código nuevo."""
    MAX = 200

    def __init__(self, reloj, minutos: int):
        self._reloj, self._minutos = reloj, minutos
        self._s: dict[str, SesionInst] = {}
        self._lock = threading.Lock()

    def _purgar(self) -> None:
        ahora = self._reloj()
        for sid, s in list(self._s.items()):
            if ahora - s.usada > self._minutos * 60:
                self._s.pop(sid, None)

    def nueva(self, login: str) -> SesionInst:
        with self._lock:
            self._purgar()
            if len(self._s) >= self.MAX:
                for sid in sorted(self._s, key=lambda k: self._s[k].usada)[: len(self._s) - self.MAX + 1]:
                    self._s.pop(sid, None)
            s = SesionInst(sid=secrets.token_urlsafe(32), csrf=secrets.token_urlsafe(32), login=login,
                           usada=self._reloj())
            self._s[s.sid] = s
            return s

    def buscar(self, sid: str | None) -> SesionInst | None:
        if not sid:
            return None
        with self._lock:
            self._purgar()
            s = self._s.get(sid)
            if s is not None:
                s.usada = self._reloj()
            return s

    def rotar(self, s: SesionInst) -> None:
        """Identificador y CSRF nuevos al autorizarse: una cookie fijada antes no sirve después."""
        with self._lock:
            self._s.pop(s.sid, None)
            s.sid, s.csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self._s[s.sid] = s

    def eliminar(self, sid: str) -> None:
        with self._lock:
            self._s.pop(sid, None)


def _almacen() -> Almacen:
    return current_app.extensions["boveda"]["instalacion"]


def _cfg():
    return current_app.config["BOVEDA"]


def _auditar(accion: str, **campos) -> None:
    current_app.extensions["boveda"]["auditoria"].anotar(accion, g.quien, **campos)


def _sin_cache(resp: Response) -> Response:
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


def _pagina(plantilla: str, codigo: int = 200, **ctx) -> Response:
    """Todas las páginas del asistente: sin caché (una clave de rescate no puede quedar en ninguna)."""
    html = render_template(plantilla, **ctx)
    g.pagina_arranque = True                 # app.py deja estas cabeceras como están (no-store del todo)
    return _sin_cache(Response(html, status=codigo, mimetype="text/html"))


def _cookie(resp: Response, s: SesionInst) -> Response:
    resp.set_cookie(COOKIE, s.sid, httponly=True, samesite="Strict", secure=True, path=RUTA_COOKIE)
    return resp


def _sesion_de_la_peticion() -> SesionInst | None:
    """La sesión de esta petición. Una cookie de OTRO login es un 403, no una sesión vacía."""
    s = _almacen().buscar(request.cookies.get(COOKIE))
    if s is not None and s.login != g.quien:
        abort(403)
    return s


def _exigir_autorizada() -> SesionInst | None:
    s = _sesion_de_la_peticion()
    return s if s is not None and s.autorizada else None


def _csrf_o_403(s: SesionInst | None) -> None:
    if s is None or not S.csrf_valido(s, request.form.get("_csrf")):
        abort(403)


# ── Antes de cada petición (lo llama app.py en modo instalación) ─────────────
def antes() -> Response | None:
    """Sin cabecera de Tailscale (o con un login fuera de BOVEDA_LOGINS), 403. Lo que no es /instalar y
    no son estáticos, redirige. Nada del motor corre en este modo: las vistas de aquí no lo tocan."""
    if request.environ.get("boveda.canal"):
        abort(404)
    if request.endpoint == "static":
        return None
    if _cfg().acceso == "clave":
        # 0.4: también aquí se entra con usuario y contraseña (`boveda acceso enlace` crea el primero). Después
        # sigue haciendo falta el código de un solo uso del ayudante: la sesión de acceso sola no instala.
        from .acceso_web import puerta
        respuesta = puerta()
        if respuesta is not None:
            return respuesta
        if request.blueprint == "acceso":
            from .acceso_web import sesion_de_pagina
            sesion_de_pagina()                   # CSRF y retos de passkey: piden la sesión de cookie de la web
            return None
        if request.blueprint != bp.name:
            return redirect(url_for("instalar.inicio"))
        return None
    login = request.headers.get("Tailscale-User-Login", "").strip()
    permitidos = _cfg().logins
    if not login or (permitidos and login not in permitidos):
        g.quien = login or "anónimo"
        return Response("Prohibido.\n", status=403, mimetype="text/plain", headers={"Cache-Control": "no-store"})
    g.quien = login
    if request.blueprint != bp.name:
        return redirect(url_for("instalar.inicio"))
    return None


# ── Vistas ────────────────────────────────────────────────────────────────────
@bp.get("/")
def inicio():
    s = _sesion_de_la_peticion()
    if s is not None and s.autorizada:
        return redirect(url_for("instalar.etapas"))
    if s is None:
        s = _almacen().nueva(g.quien)
    return _cookie(_pagina("instalar_codigo.html", csrf=s.csrf), s)


_AVISO_CODIGO = "Código no válido o ya usado. Pide uno nuevo en la consola: boveda-ayudante nuevo-codigo"


def _codigo_normalizado(texto: str) -> str | None:
    """Con o sin guiones, con espacios o en minúsculas: AAAA-BBBB-CCCC-DDDD, o None si no tiene 16 símbolos."""
    limpio = re.sub(r"[\s-]", "", texto or "").upper()
    if len(limpio) != 16:
        return None
    dado = "-".join(limpio[i:i + 4] for i in range(0, 16, 4))
    return dado if re.fullmatch(P.RE_CODIGO, dado) else None


@bp.post("/codigo")
def codigo():
    s = _sesion_de_la_peticion()
    if s is not None and s.autorizada:
        return redirect(url_for("instalar.etapas"))
    _csrf_o_403(s)
    cfg = _cfg()
    limite = ("codigo:" + g.quien)
    limitador = current_app.extensions["boveda"]["limitador"]
    espera = limitador.reservar(limite)
    if espera:
        _auditar("instalar-codigo-limitado")
        return _pagina("instalar_codigo.html", 429, csrf=s.csrf,
                       aviso=f"Demasiados intentos. Vuelve a probar en {espera // 60 + 1} min.")
    codigo_dado = _codigo_normalizado(request.form.get("codigo", ""))
    if codigo_dado is None:                          # un formato malo no llega al ayudante; cuenta como intento
        _auditar("instalar-codigo-no-valido")
        return _pagina("instalar_codigo.html", 403, csrf=s.csrf, aviso=_AVISO_CODIGO)
    try:
        valido = AY.comprobar_codigo(codigo_dado, cfg.ayudante_socket)
    except ErrorAyudante as e:
        limitador.anular(limite)
        return _pagina("instalar_codigo.html", 503, csrf=s.csrf, aviso=str(e))
    if not valido:
        _auditar("instalar-codigo-no-valido")
        return _pagina("instalar_codigo.html", 403, csrf=s.csrf, aviso=_AVISO_CODIGO)
    limitador.exito(limite)
    _almacen().rotar(s)
    s.autorizada = True
    _auditar("instalar-codigo-ok")
    return _cookie(redirect(url_for("instalar.etapas")), s)


@bp.post("/salir")
def salir():
    s = _sesion_de_la_peticion()
    _csrf_o_403(s)
    _almacen().eliminar(s.sid)
    resp = redirect(url_for("instalar.inicio"))
    resp.delete_cookie(COOKIE, path=RUTA_COOKIE, secure=True, httponly=True, samesite="Strict")
    return resp


class ErrorFrase(Exception):
    """La frase no sirve (o hay demasiados intentos). El texto se enseña a la persona: nunca la frase."""


def abrir_con_limite(ctx: "Ctx", cifrada: bytes, frase: str) -> bytearray:
    """Descifra la identidad con la frase del formulario, con LIMITADOR de intentos por login (el de la entrada,
    `boveda.seguridad.Limitador`). Por qué: la frase es lo único que separa la identidad de un atacante con el
    fichero. Cada intento cuenta antes de probarlo; un acierto borra el contador. -> la identidad (bytearray, que
    quien llama borra)."""
    limitador = current_app.extensions["boveda"]["limitador"]
    clave = "frase:" + ctx.login
    espera = limitador.reservar(clave)
    if espera:
        _auditar("instalar-frase-limitada")
        raise ErrorFrase(f"Demasiados intentos con la frase. Vuelve a probar en {espera // 60 + 1} min.")
    try:
        claves = S.abrir_identidad(cifrada, frase)
    except (S.ContrasenaIncorrecta, ValueError):
        _auditar("instalar-frase-no-valida")
        raise ErrorFrase("Frase incorrecta.") from None
    except OSError:
        limitador.anular(clave)  # un fallo del fichero no es una frase mala
        raise ErrorFrase("No puedo leer la identidad: revisa el fichero en la consola.") from None
    limitador.exito(clave)
    return claves


def _estado_de_pasos(ctx: Ctx) -> list:
    """Cada paso con si está hecho. Uno no hecho bloquea los siguientes."""
    filas, anterior_ok = [], True
    for p in PASOS:
        hecho = bool(p.comprobar(ctx))
        filas.append({"paso": p, "hecho": hecho, "bloqueado": not anterior_ok})
        anterior_ok = anterior_ok and hecho
    return filas


# Una línea por paso para la lista (modo tutorial, 0.4.2). La explicación larga está en instalar/ayuda/<paso>.html.
RESUMEN_DE_PASOS = {
    "comprobaciones": "Que la web solo se ve en tu red y el código es el firmado",
    "quien_entra": "Quién puede entrar en la web",
    "identidad": "Tu llave para descifrar, protegida con una frase, y la clave de rescate",
    "datos": "Dónde se guardan los secretos cifrados: un repo nuevo o el tuyo",
    "pimienta": "La clave que protege las huellas de los secretos",
    "claves_nodos": "La firma de las órdenes que la bóveda manda a tus nodos",
    "huellas": "Las huellas de los secretos, con tu pimienta",
    "kit": "Tu copia de seguridad: se descarga una sola vez",
    "anclar": "Qué programa y qué datos son los buenos",
    "terminar": "Cerrar el asistente y empezar a usar la bóveda",
}


@bp.get("/pasos")
def pasos():
    s = _exigir_autorizada()
    if s is None:
        return redirect(url_for("instalar.inicio"))
    ctx = Ctx(_cfg(), g.quien)
    return _pagina("instalar_pasos.html", csrf=s.csrf, filas=_estado_de_pasos(ctx), resumen=RESUMEN_DE_PASOS)


def _vista_de_paso(s: SesionInst, paso: Paso, ctx: Ctx, codigo: int = 200, aviso: str = "", ok: bool | None = None,
                   extra: dict | None = None):
    """La página de un paso. `extra` solo viaja en esta respuesta (la clave de rescate, p. ej.)."""
    filas = _estado_de_pasos(ctx)
    i = next(n for n, f in enumerate(filas) if f["paso"] is paso)
    fila = filas[i]
    ver = {**paso.vista(ctx), "hecho": fila["hecho"]}
    # Modo tutorial (0.4.2): «Paso N de M», qué hace y por qué (instalar/ayuda/<paso>.html) y el enlace al siguiente.
    siguiente = filas[i + 1]["paso"] if i + 1 < len(filas) else None
    return _pagina("instalar_paso.html", codigo, csrf=s.csrf, paso=paso, ver=ver, bloqueado=fila["bloqueado"],
                   aviso=aviso, ok=ok, extra=extra or {}, numero=i + 1, total=len(filas), siguiente=siguiente)


@bp.get("/pasos/<nombre>")
def paso(nombre):
    s = _exigir_autorizada()
    if s is None:
        return redirect(url_for("instalar.inicio"))
    p = paso_por_nombre(nombre)
    if p is None:
        abort(404)
    return _vista_de_paso(s, p, Ctx(_cfg(), g.quien))


@bp.post("/pasos/<nombre>")
def paso_post(nombre):
    s = _exigir_autorizada()
    _csrf_o_403(s)
    p = paso_por_nombre(nombre)
    if p is None:
        abort(404)
    cfg = _cfg()
    ctx = Ctx(cfg, g.quien, form=request.form.to_dict())
    previos = [q for q in PASOS if q.orden < p.orden]
    if not all(q.comprobar(ctx) for q in previos):
        return _vista_de_paso(s, p, ctx, codigo=409, aviso="Antes de este paso hay que terminar los anteriores.")
    if p.comprobar(ctx) and not p.rehacible:
        return _vista_de_paso(s, p, ctx, aviso="Este paso ya estaba hecho: no se ha tocado nada.", ok=True)
    r = ejecutar_paso(ctx, p)
    return _vista_de_paso(s, p, ctx, codigo=200 if r.ok else 400, aviso=r.mensaje, ok=r.ok, extra=r.extra)


def ejecutar_paso(ctx: Ctx, p: Paso) -> Resultado:
    """Hace un paso y lo apunta (diario y auditoría). Lo usan la página de cada paso y las etapas del asistente
    (boveda/instalacion_etapas.py): el mismo camino, así una etapa no puede saltarse lo que un paso exige."""
    try:
        r = p.hacer(ctx)
    except ErrorAyudante as e:
        r = Resultado(False, str(e))
    except ARR.ErrorArranque as e:
        r = Resultado(False, str(e))
    except N.ErrorNuevo as e:
        r = Resultado(False, str(e))
    anotar(ctx.cfg, p.nombre, "hecho" if r.ok else "fallo")
    _auditar("instalar-paso", paso=p.nombre, resultado="hecho" if r.ok else "fallo")
    return r


# ── Pasos de la fase A ────────────────────────────────────────────────────────
def _fallos_de_estado(e: dict) -> list:
    """Lo que falla en `estado` para poder instalar. Textos para la persona, sin valores."""
    fallos = []
    fr = e.get("frente") if isinstance(e, dict) else None
    if isinstance(fr, dict) and fr.get("modo") in FR.FRENTES and fr.get("modo") != "tailscale":
        # 0.7.0: detrás de un proxy propio o solo en local; los fallos los calcula el ayudante con boveda/frente.py.
        lista = fr.get("fallos")
        if not isinstance(lista, list) or not all(isinstance(x, str) for x in lista):
            return ["el ayudante no dio el estado del acceso a la web"]
        fallos.extend(lista)
        ver = e.get("version")
        if not isinstance(ver, dict) or ver.get("verificada") is not True:
            fallos.append("la versión instalada no está verificada")
        return fallos
    ts = e.get("tailscale") if isinstance(e, dict) else None
    if not isinstance(ts, dict):
        return ["el ayudante no dio el estado de Tailscale"]
    if ts.get("serve") is not True:
        fallos.append("«tailscale serve» no está activo: no hay HTTPS delante de la web")
    if ts.get("funnel") is not False:
        fallos.append("hay «tailscale funnel» activo (la web sería pública): no sigo hasta que se quite")
    ver = e.get("version")
    if not isinstance(ver, dict) or ver.get("verificada") is not True:
        fallos.append("la versión instalada no está verificada")
    return fallos


def _estado(ctx: Ctx) -> dict | None:
    try:
        return AY.estado(ctx.socket)
    except ErrorAyudante:
        return None


def _comprobar_comprobaciones(ctx: Ctx) -> bool:
    e = _estado(ctx)
    return e is not None and not _fallos_de_estado(e)


def _hacer_comprobaciones(ctx: Ctx) -> Resultado:
    e = _estado(ctx)
    if e is None:
        return Resultado(False, "el ayudante no contesta: revisa boveda-ayudante.socket")
    fallos = _fallos_de_estado(e)
    if fallos:
        return Resultado(False, "No puedo seguir: " + "; ".join(fallos) + ".")
    return Resultado(True, f"Comprobaciones correctas: {FR.resumen(_frente_de(e))} y versión verificada.")


def _frente_de(e) -> str:
    fr = e.get("frente") if isinstance(e, dict) else None
    modo = fr.get("modo") if isinstance(fr, dict) else None
    return modo if modo in FR.FRENTES else "tailscale"


def _vista_comprobaciones(ctx: Ctx) -> dict:
    e = _estado(ctx)
    return {"fallos": ["el ayudante no contesta"] if e is None else _fallos_de_estado(e),
            "resumen": FR.resumen(_frente_de(e))}


def _logins_de(texto: str) -> list:
    vistos = []
    for login in (x.strip() for x in (texto or "").split(",")):
        if login and login not in vistos:
            vistos.append(login)
    return vistos


def _comprobar_quien(ctx: Ctx) -> bool:
    # Con BOVEDA_ACCESO=clave quién entra lo dicen los usuarios de `boveda acceso`: este paso ya está hecho.
    return ctx.cfg.acceso == "clave" or hecho_en_diario(ctx.cfg, "quien_entra")


def _hacer_quien(ctx: Ctx) -> Resultado:
    logins = _logins_de(ctx.form.get("logins", ""))
    if not logins:
        return Resultado(False, "Pon al menos un login.")
    if ctx.login not in logins:
        return Resultado(False, "Tu propio login tiene que estar en la lista: si no, te quedarías fuera al reiniciar.")
    try:
        AY.escribir_env(ctx.socket, BOVEDA_LOGINS=",".join(logins))
    except ErrorAyudante as e:
        return Resultado(False, str(e))
    return Resultado(True, "Quién entra: guardado. Se aplica al reiniciar la bóveda (último paso).")


def _vista_quien(ctx: Ctx) -> dict:
    return {"propuesta": ctx.login}


def _publicas(ctx: Ctx) -> dict | None:
    return leer_claves(ctx.cfg)


def _comprobar_identidad(ctx: Ctx) -> bool:
    return bool(ARR._hay_identidad(ctx.cfg)) and _publicas(ctx) is not None


def _adoptar_identidad(ctx: Ctx) -> Resultado:
    """Hay una identidad de una instalación anterior (0.2.x) que no tiene su clave pública registrada aquí. Se
    descifra con su frase (con límite de intentos) SOLO para leer la clave pública humana: no se crea ni se cambia
    nada. El rescate no se puede recuperar de ese fichero, así que queda sin registrar (como lo dice el resultado)."""
    cfg = ctx.cfg
    frase = ctx.form.get("frase", "")
    if not frase:
        return Resultado(False, "Ya hay una identidad de una instalación anterior: escribe su frase para registrar su "
                                "clave pública. No se crea otra.")
    try:
        claves = abrir_con_limite(ctx, cfg.identidad.read_bytes(), frase)
    except (ErrorFrase, OSError) as e:
        return Resultado(False, str(e) if isinstance(e, ErrorFrase) else "No puedo leer la identidad.")
    try:
        publica = str(pyrage.x25519.Identity.from_str(bytes(claves).decode("ascii").strip()).to_public())
    except (ValueError, UnicodeDecodeError):
        return Resultado(False, "La identidad no es una clave age que el asistente entienda: revísala en la consola.")
    finally:
        S.borrar(claves)
    guardar_claves(cfg, publica, "")
    return Resultado(True, "Identidad existente registrada: su clave pública está lista. Esa instalación no tenía clave "
                           "de rescate registrada: «bóveda nueva» no estará disponible; «conectar» sí.")


def _hacer_identidad(ctx: Ctx) -> Resultado:
    cfg = ctx.cfg
    if cfg.identidad is None:
        return Resultado(False, "Falta BOVEDA_IDENTIDAD en la configuración.")
    if cfg.identidad.exists():
        return _adoptar_identidad(ctx)
    try:
        rescate, humana, publica_rescate = ARR.crear_identidad(cfg, ctx.form.get("frase", ""),
                                                               ctx.form.get("frase2", ""))
    except ARR.ErrorArranque as e:
        return Resultado(False, str(e))
    try:
        guardar_claves(cfg, humana, publica_rescate)
    except OSError:
        # Sin las públicas, la identidad no sirve para el paso siguiente: se quita y se empieza de nuevo.
        cfg.identidad.unlink(missing_ok=True)
        return Resultado(False, "No se pudieron guardar las claves públicas: no queda nada; vuelve a intentarlo.")
    return Resultado(True, "Identidad creada. La clave de rescate se muestra UNA vez: guárdala ahora.",
                     extra={"rescate": rescate})


def _vista_identidad(ctx: Ctx) -> dict:
    return {"claves": _publicas(ctx)}


def _acceso_al_vault(cfg) -> bool:
    """¿Está la clave pública humana entre los destinatarios de los ficheros cifrados? Solo se leen los
    METADATOS de sops: no se descifra nada."""
    pub = leer_claves(cfg)
    if pub is None or not cfg.datos:
        return False
    try:
        for clave in ("servicios", "infra"):
            fichero = cfg.datos / N.RUTAS_POR_DEFECTO[clave]
            if not fichero.exists() or pub["humana"] not in N.destinatarios_de(fichero):
                return False
    except (OSError, ValueError, KeyError):
        return False
    return True


def _comprobar_datos(ctx: Ctx) -> bool:
    return bool(ctx.cfg.datos) and ARR._hay_datos(ctx.cfg.datos) and _acceso_al_vault(ctx.cfg)


def _hacer_datos(ctx: Ctx) -> Resultado:
    cfg = ctx.cfg
    if not cfg.datos:
        return Resultado(False, "Falta BOVEDA_DATOS en la configuración.")
    modo = ctx.form.get("modo", "")
    if modo == "nueva":
        pub = leer_claves(cfg)
        if pub is None:
            return Resultado(False, "Primero crea la identidad (paso anterior).")
        if not pub["rescate"]:
            return Resultado(False, "Esta identidad vino de una instalación anterior y no tiene clave de rescate: "
                                    "una bóveda nueva necesita una. Usa «conectar» con el repo que ya tienes.")
        try:
            ARR.crear_repo(cfg, [pub["humana"], pub["rescate"]])
        except ARR.ErrorArranque as e:
            return Resultado(False, str(e))
        return Resultado(True, "Bóveda nueva: repo de datos vacío, en esquema 1, cifrado para la identidad y el rescate.")
    if modo in ("remoto-ver", "remoto-clonar"):
        return _datos_desde_remoto(ctx, modo)
    if modo != "conectar":
        return Resultado(False, "Elige «bóveda nueva» o «conectar».")
    if not ARR._hay_datos(cfg.datos):
        return Resultado(False, "No hay repo de datos en BOVEDA_DATOS: elige «bóveda nueva».")
    if REM.url_actual(cfg, cfg.datos):
        # 0.6.0: lo que quien ya tiene acceso subió (las claves nuevas en .sops.yaml), sin ir a la consola.
        REM.traer(cfg, cfg.datos)
    if _acceso_al_vault(cfg):
        return Resultado(True, "Conectado: la identidad abre el vault.")
    pub = leer_claves(cfg)
    return Resultado(False, "Tu identidad todavía no puede abrir este repo. Quien ya tiene acceso lo añade así:",
                     extra={"publica": pub["humana"] if pub else "", "publica_rescate": (pub or {}).get("rescate") or "",
                            "orden": _orden_de_acceso()})


def _datos_desde_remoto(ctx: Ctx, modo: str) -> Resultado:
    """0.6.0: traer desde la web un repo de datos que ya existe, en cualquier servidor git por SSH o en una carpeta.
    «remoto-ver»: la clave de la bóveda y la huella del servidor, para registrar y comprobar. «remoto-clonar»: con la
    huella confirmada, fija el servidor y clona en BOVEDA_DATOS. Nada de `gh` ni de cuentas: una clave de despliegue."""
    cfg, texto = ctx.cfg, str(ctx.form.get("url", ""))
    if ARR._hay_datos(cfg.datos):
        return Resultado(False, "Ya hay un repo de datos aquí: pulsa «Comprobar acceso».")
    try:
        url = REM.analizar(texto)
        if modo == "remoto-ver":
            claves = REM.escanear(url) if url.tipo == "ssh" else []
            publica = REM.asegurar_clave(cfg) if url.tipo == "ssh" else None
            return Resultado(False, "Registra la clave de la bóveda en ese repo y comprueba la huella del servidor; "
                                    "después, «Traer el repo».",
                             extra={"remoto": {"url": url.texto, "tipo": url.tipo, "host": url.host,
                                               "claves": claves, "publica": publica}})
        r = REM.clonar(cfg, cfg.datos, texto, str(ctx.form.get("huella", "")))
    except REM.ErrorRemoto as e:
        return Resultado(False, str(e))
    if not r.ok:
        return Resultado(False, r.texto)
    if _acceso_al_vault(cfg):
        return Resultado(True, r.texto + " Tu identidad lo abre.")
    pub = leer_claves(cfg)
    return Resultado(False, r.texto + " Pero tu identidad todavía no puede abrirlo. Quien ya tiene acceso lo añade así:",
                     extra={"publica": pub["humana"] if pub else "", "publica_rescate": (pub or {}).get("rescate") or "",
                            "orden": _orden_de_acceso()})


def _orden_de_acceso() -> list:
    return ["En el repo de datos, añade las claves públicas de arriba a .sops.yaml (creation_rules de los dos ficheros).",
            "Luego, en ese repo: sops updatekeys vault/sops/services.sops.env",
            "y: sops updatekeys vault/sops/infrastructure.sops.yaml",
            "Sube el cambio a la copia remota.",
            "Vuelve aquí y pulsa «Comprobar acceso»: la bóveda trae el cambio sola."]


def _vista_datos(ctx: Ctx) -> dict:
    return {"hay_datos": bool(ctx.cfg.datos) and ARR._hay_datos(ctx.cfg.datos),
            "datos": str(ctx.cfg.datos) if ctx.cfg.datos else "", "pub": _publicas(ctx)}


def _comprobar_terminar(ctx: Ctx) -> bool:
    return ctx.cfg.marca is not None and ctx.cfg.marca.exists()


def _hacer_terminar(ctx: Ctx) -> Resultado:
    sock = ctx.socket
    try:
        AY.marcar_instalada(sock)
    except ErrorAyudante as e:
        return Resultado(False, str(e))
    try:
        AY.reiniciar_boveda(sock)
    except ErrorAyudante as e:
        # La marca ya está puesta: la próxima vista lo ve hecho. El reinicio puede cortar esta misma conexión.
        return Resultado(True, f"Marcada como instalada. No he podido confirmar el reinicio ({e}): si la web sigue "
                               "en el asistente, reinicia boveda.service desde la consola.")
    return Resultado(True, "Bóveda instalada. Reiniciando: en unos segundos, la web vuelve a su modo normal.")


def _registrar_pasos_de_la_fase_a() -> None:
    registrar(Paso("comprobaciones", "Comprobaciones", _comprobar_comprobaciones, _hacer_comprobaciones,
                   "instalar/paso_comprobaciones.html", _vista_comprobaciones, orden=10))
    registrar(Paso("quien_entra", "Quién entra", _comprobar_quien, _hacer_quien,
                   "instalar/paso_quien_entra.html", _vista_quien, rehacible=True, orden=20))
    registrar(Paso("identidad", "Identidad", _comprobar_identidad, _hacer_identidad,
                   "instalar/paso_identidad.html", _vista_identidad, orden=30))
    registrar(Paso("datos", "Datos", _comprobar_datos, _hacer_datos,
                   "instalar/paso_datos.html", _vista_datos, orden=40))
    # 90: el último. Terminar reinicia la web y /instalar deja de existir, así que las fases C (60-80) van antes.
    registrar(Paso("terminar", "Terminar", _comprobar_terminar, _hacer_terminar,
                   "instalar/paso_terminar.html", orden=90))


_registrar_pasos_de_la_fase_a()


_MENSAJES = {400: "Petición no válida.", 403: "Prohibido.", 404: "No existe.", 405: "Método no permitido.",
             409: "No se puede ahora.", 429: "Demasiados intentos.", 500: "Algo ha fallado.",
             503: "El ayudante no contesta."}


def _error(e: HTTPException):
    return _pagina("instalar_error.html", e.code or 500, mensaje=_MENSAJES.get(e.code, "Error."))


for _codigo in _MENSAJES:                       # por código: el manejador de la app (403, 404…) iría antes
    bp.register_error_handler(_codigo, _error)
