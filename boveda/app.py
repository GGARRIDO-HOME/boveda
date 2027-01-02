"""La web de la bóveda (v1). Flask + Jinja2, CSS propio y un JS suelto para confirmar.

Ciclo de lo que escribe en producción (rotar, retirar, entregar): ensayo ->
confirmación -> aplicar -> resultado. El plan confirmado vive en la sesión del
servidor (`Pendiente`), con el valor, si lo hay, en un bytearray que se borra al
aplicar, al bloquear o al caducar. Un valor NUNCA vuelve al navegador, salvo en
Revelar.
"""
import datetime
import difflib
import functools
import hmac
import json
import pathlib
import logging
import re
import secrets
import time
import unicodedata

import yaml
from flask import Flask, Response, abort, current_app, g, jsonify, redirect, render_template, request, url_for

from . import acceso as AC
from . import arranque as ARR
from . import ayudas as AY
from . import infra as INF
from . import instalacion as INS
from . import despliegues as DESP
from . import mapa_texto as MT
from . import passkeys as PK
from . import presentacion as PRE
from . import roles as RO
from . import seguridad as S
from .config import Config
from .motor import CONTRATO, CambiadoPorOtro, ErrorMotor, Motor, MotorDesanclado, Ocupado
from .motor import claves as CL
from .motor import formas as FO
from .motor.contrato import NO_PASA, SE_PERDERIAN, SIN_COMPARAR
from .registros import Auditoria, CacheEnsayos, Diario, Rechazos, ValorEnRegistro

COOKIE = "boveda_sid"
CSP = "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
VIDA_PENDIENTE = 600
SESION_AVISO = 120                   # 0.7.5: segundos antes del bloqueo por inactividad en que sale el aviso
URL_PANEL = re.compile(r"https?://[^\s'\"<>]+")
DOMINIO_PANEL = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}(/[^\s'\"<>]*)?$")
VIDA_COPIAS = 3600                       # una búsqueda de copias vale una hora para autorizar una rotación
HUELLA_BD = re.compile(r"^[0-9a-f]{10}$")
log = logging.getLogger("boveda.acceso")
# 0.9.6: lo que acaba de hacerse, para enseñarlo una vez en la página a la que se vuelve (por sesión, en memoria).
HECHOS: dict = {}


class Conflicto(Exception):
    """409 con un mensaje para la persona."""


# ── Arranque ──────────────────────────────────────────────────────────────────
def create_app(config: Config | None = None, motor: Motor | None = None, reloj=None) -> Flask:
    from . import agentes as AG   # aquí y no arriba: agentes.py importa de este fichero
    from . import canal_lan as CLAN
    config = config or Config.desde_entorno()
    app = Flask(__name__)
    app.config["BOVEDA"] = config
    app.config["MAX_CONTENT_LENGTH"] = 128 * 1024
    reloj = reloj or S.ahora
    sin_bóveda = ARR.pendiente(config)           # sin identidad ni datos: solo el asistente de arranque
    instalando = config.instalacion              # producción sin la marca: solo /instalar (docs §3)
    if instalando:
        motor = ARR.MotorVacio(config)           # nada del motor corre en el modo instalación
    elif motor is None:
        if sin_bóveda:
            motor = ARR.MotorVacio(config)
        else:
            from .motor.paquete import MotorPaquete
            motor = MotorPaquete(config)
    AY.registrar(app)
    PRE.registrar(app)
    from . import comparar as CMP
    app.context_processor(lambda: {"modo_taller": config.modo == "taller", "modo_personal": config.modo == "personal"})
    auditoria = Auditoria(config.auditoria)
    app.extensions["boveda"] = {
        "motor": motor, "reloj": reloj, "sesiones": S.Sesiones(reloj),
        "limitador": S.Limitador(reloj, config.intentos, config.ventana_min * 60),
        "auditoria": auditoria, "rechazos": Rechazos(auditoria, reloj), "diario": Diario(config.diario),
        # 0.17.0: «verificacion» ya no se pierde al reiniciar (comparar.Comparaciones, comparaciones.json).
        "ensayos": CacheEnsayos(config.estado / "ensayos.json"), "verificacion": CMP.Comparaciones(config.estado / "comparaciones.json"),
        # 0.8.14 (A8): lo último que vio Explorar en cada máquina (rutas y nombres de variables; nunca un valor).
        "exploraciones": CacheEnsayos(config.estado / "exploraciones.json"),
        "copias": {}, "barrido": {"ultimo": -1e9},
        "agentes": AG.Almacen(config.estado, reloj), "cubo": AG.Cubo(reloj),
        "canal_lan": CLAN.Gestor(app, config),   # 0.11.0: cerrado hasta que se abre; lo arranca servidor.py
        "instalacion": INS.Almacen(reloj, config.sesion_min),
        # 0.4: la puerta de usuario y contraseña (o passkey). Solo se usa con BOVEDA_ACCESO=clave.
        "acceso": AC.Almacen(config.estado, reloj, config.acceso_dias), "retos": PK.Retos(reloj),
        # Las sesiones de quien aún no ha entrado van aparte: un aluvión anónimo no expulsa las de nadie dentro.
        "sesiones_anon": S.Sesiones(reloj, maximo=1000, horas_anonima=1),
        "limitador_acceso": S.Limitador(reloj, config.intentos, config.ventana_min * 60),
        # Se decide al crear la app y no cambia: escribir la marca (último paso) no pasa a modo normal a mitad.
        "instalando": instalando,
    }
    # 0.9.0: los avisos. Los manda un hijo del motor (la web no abre conexiones) y los dispara la auditoría.
    from . import avisos as AVI
    avisos = AVI.Avisos(config.estado, _enviar_por_el_motor(app), reloj=reloj,
                        en_segundo_plano=config.avisos_en_segundo_plano, origen=_sitio_de_la_peticion)
    app.extensions["boveda"]["avisos"] = avisos
    if not instalando:
        app.extensions["boveda"]["auditoria"].oyente = avisos.oyente
    logging.getLogger("werkzeug").setLevel(logging.ERROR)   # su log lleva la URL con la query
    _registrar(app)
    if not sin_bóveda and not instalando:
        with app.app_context():                            # lo que quedó de una caída, fuera al arrancar
            _barrido_seguro(todas=False)
    # La API de agentes y sus pantallas van en módulos aparte (paso 6): dependen de los
    # helpers de este fichero, así que se importan aquí, cuando ya está cargado.
    from . import agentes_web, avisos_web, destinos_web, nodos_web, repositorio_web, versiones_web, vistas_web
    from . import firma_web
    from . import miembros_web, proponer_web, proveedores_web
    from . import root_web
    from .api_agentes import bp as bp_api
    if config.acceso == "clave":
        from .acceso_web import bp as bp_acceso
        app.register_blueprint(bp_acceso)        # también en modo instalación: allí también hay que entrar
    if instalando:
        INS.cargar_pasos()
        app.register_blueprint(INS.bp)           # con la marca, /instalar no existe
        return app
    app.register_blueprint(bp_api)
    app.register_blueprint(agentes_web.bp)
    app.register_blueprint(nodos_web.bp)
    app.register_blueprint(destinos_web.bp)      # 0.7.1: máquinas por SSH directo, sin Proxmox
    app.register_blueprint(repositorio_web.bp)   # 0.6.0: dónde se guarda la copia remota
    app.register_blueprint(vistas_web.bp)        # 0.8: Buscar, Claves SSH, Dependencias, Operaciones…
    app.register_blueprint(versiones_web.bp)     # fase D: solo en modo normal (la de instalación se ha vuelto antes)
    app.register_blueprint(avisos_web.bp)        # 0.9.0: Configuración › Avisos
    app.register_blueprint(firma_web.bp)         # 0.9.2: Configuración › Firma y la página que firma un lote
    app.register_blueprint(miembros_web.bp)      # 0.13.0: invitar, cambiar el papel y quitar a una persona
    app.register_blueprint(proponer_web.bp)      # 0.13.0: la bóveda de quien solo propone
    app.register_blueprint(proveedores_web.bp)   # 0.16.0: de quién es cada clave y qué servicios la usan
    app.register_blueprint(root_web.bp)          # 0.9.3: «Root (firmado)» en máquinas y nodos
    return app


def _enviar_por_el_motor(app):
    """0.9.0: (carga) -> (ok, motivo), por el hijo `boveda.motor.avisos` del motor que haya en ese momento (puede
    cambiar al aceptar otra versión). Sin motor que sepa mandar (modo instalación): no sale."""
    def enviar(carga: bytes) -> tuple[bool, str]:
        m = app.extensions["boveda"]["motor"]
        if not hasattr(m, "enviar_aviso"):
            return False, "no hay motor que mande avisos"
        r = m.enviar_aviso(carga)
        try:
            d = json.loads((r.texto or "").splitlines()[0])
        except (ValueError, IndexError):
            return False, f"el envío no contestó bien (código {r.rc})"
        if not isinstance(d, dict):
            return False, "el envío no contestó bien"
        return bool(d.get("ok")) and r.ok, str(d.get("motivo") or "")[:200]
    return enviar


_NAVEGADOR = (("Firefox", "Firefox"), ("Edg/", "Edge"), ("Chrome", "Chrome"), ("Safari", "Safari"))
_SISTEMA = (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
            ("Mac OS X", "macOS"), ("Linux", "Linux"))


def _sitio_de_la_peticion() -> str:
    """0.9.0: desde dónde entra alguien, para «un sitio nuevo»: la dirección y el navegador con su sistema. Detrás de
    `tailscale serve` la dirección es siempre la de la máquina, así que lo que cambia es el navegador."""
    try:
        ua = request.headers.get("User-Agent", "")
        nav = next((n for k, n in _NAVEGADOR if k in ua), "otro navegador")
        so = next((n for k, n in _SISTEMA if k in ua), "otro sistema")
        return f"{request.remote_addr or '?'}, {nav} en {so}"
    except RuntimeError:                                  # sin petición (el hilo de la nocturna)
        return "?"


def ext(nombre):
    return current_app.extensions["boveda"][nombre]


def cfg() -> Config:
    return current_app.config["BOVEDA"]


def _hay_canal() -> bool:
    """0.9.1: si hay al menos un canal de aviso comprobado (sin la extensión, en la instalación, no)."""
    av = current_app.extensions["boveda"].get("avisos")
    try:
        return bool(av and av.comprobados())
    except Exception:                                                 # noqa: BLE001
        return False


def anotar_niveles(vistos: dict) -> list:
    """0.9.1: apunta el nivel que dijo cada máquina (boveda/niveles.py) y avisa por los canales si alguno cambió
    (lo cambia la persona en la consola de esa máquina, o alguien con su root). -> los cambios."""
    from . import niveles as NV
    cambios = NV.anotar(cfg().estado, vistos)
    if cambios:
        try:
            ext("avisos").avisar("nivel", "Cambió el nivel de la bóveda en " + NV.texto_cambios(cambios) +
                                 ". Si no lo cambiaste tú desde la consola, mira quién tiene el root de esa máquina.")
        except Exception:                                             # noqa: BLE001
            log.exception("avisar de un nivel")
    return cambios


def motor() -> Motor:
    return ext("motor")


def ahora() -> float:
    return ext("reloj")()


def apartado(validos: tuple) -> str:
    """0.17.0: la pestaña que se pide (`?ver=`) en una ficha por apartados; si no es ninguna de las suyas, la primera."""
    v = request.args.get("ver", "")
    return v if v in validos else validos[0]


def por() -> str:
    return f"{g.quien}@web"


def auditar(accion: str, **campos) -> None:
    if g.get("eventos") is None:
        g.eventos = []
    g.eventos.append((accion, campos))          # 0.8.14 (A3): el mensaje del guardado automático sale de aquí
    valores = list(g.sesion.valores) if g.get("sesion") else []
    try:
        ext("auditoria").anotar(accion, g.quien, valores=valores, **campos)
    except ValorEnRegistro:
        ext("auditoria").anotar(accion, g.quien, aviso="línea descartada: llevaba un valor")


def error(mensaje: str, codigo: int = 400):
    return render_template("error.html", mensaje=mensaje, codigo=codigo), codigo


def desbloqueada() -> bool:
    return bool(g.get("sesion")) and g.sesion.desbloqueada(ahora())


# A dónde puede volver el desbloqueo: una ruta local, con su consulta. «//host» o «/\\host» serían otro sitio.
SIGUIENTE_BUENO = re.compile(r"/(?!/)[a-z0-9/_-]*(?:\?[A-Za-z0-9=&_.:%+-]*)?")


def aqui() -> str:
    """La ruta de esta petición con su consulta, si vale como «siguiente» del desbloqueo; si no, solo la ruta."""
    ruta = request.full_path.rstrip("?")
    return ruta if SIGUIENTE_BUENO.fullmatch(ruta) else request.path


def _de_donde_vino() -> str:
    """0.8.14 (A11): la página desde la que se envió un formulario: su campo «_desde» (static/confirmar.js) o, si no
    lo trae, su Referer (solo si es de este sitio). Solo rutas locales."""
    desde = request.form.get("_desde", "")
    if SIGUIENTE_BUENO.fullmatch(desde):
        return desde
    m = re.fullmatch(r"https?://([^/?#]+)(/[^#]*)?(?:#.*)?", request.referrer or "")
    ruta = (m.group(2) or "/") if m else ""
    return ruta if m and m.group(1) == request.host and SIGUIENTE_BUENO.fullmatch(ruta) else ""


def requiere_desbloqueo(f):
    @functools.wraps(f)
    def envoltura(*a, **kw):
        if not desbloqueada():
            if request.method == "GET":
                return redirect(url_for("desbloquear", siguiente=aqui()))
            # 0.8.14 (A11): en vez de un error, el desbloqueo (en la hoja si se pidió desde una), y después se vuelve
            # a la página desde la que se pidió, para seguir con lo que ibas a hacer.
            return current_app.view_functions["desbloquear"].pagina(
                403, siguiente=_de_donde_vino(), motivo="Esta acción necesita la sesión desbloqueada.")
        return f(*a, **kw)
    return envoltura


def solo_lectura_motivo() -> str | None:
    if getattr(motor(), "contrato", None) != CONTRATO:
        return f"el motor cumple el contrato {getattr(motor(), 'contrato', '?')} y la web necesita el {CONTRATO}"
    e = motor().estado_motor()
    return None if e.anclado else (e.motivo or "motor desanclado")


def escritura(libre: bool = True):
    """Seguridad 7 y 11: con el motor desanclado, 409; con el cerrojo ocupado o
    una operación abierta en el diario, 409 y no se empieza otra."""
    def deco(f):
        @functools.wraps(f)
        def envoltura(*a, **kw):
            motivo = solo_lectura_motivo()
            if motivo:
                return error(f"Solo lectura: {motivo}. Se revisa al desbloquear (o en Resumen › Revisar y aceptar).", 409)
            if libre:
                ocupado = motor().ocupado()
                if ocupado:
                    return error(f"La bóveda está ocupada ({ocupado}). Espera a que termine.", 409)
                if any(o.get("tipo") != TIPO_ENTREGA for o in ext("diario").abiertas().values()):
                    return error("Hay una operación a medias en el diario. Resuélvela en el Resumen antes de empezar otra.",
                                 409)
            return f(*a, **kw)
        return envoltura
    return deco


def origen_peticion() -> str:
    """Para el límite de intentos. Detrás de `tailscale serve` todo llega desde
    127.0.0.1: con la IP sola, el límite sería global. Con el login de Tailscale
    (ya filtrado por BOVEDA_LOGINS) cuenta por persona."""
    # Solo cuenta un login que la lista de BOVEDA_LOGINS admite: la cabecera la manda el cliente, y sin esa lista
    # (taller) cualquiera cambiaría de «persona» con cada petición y el límite no pararía nada.
    if cfg().acceso == "clave":
        acceso = g.get("acceso")
        return f"usuario:{acceso['usuario']}" if acceso else (request.remote_addr or "?")
    login = request.headers.get("Tailscale-User-Login", "").strip()
    if login and login in cfg().logins:
        return f"login:{login}"
    return request.remote_addr or "?"


def puede(papel: str) -> bool:
    """0.13.0: ¿tiene quien pide este papel (boveda/roles.py) o uno mayor?"""
    return RO.puede(g.get("rol"), papel)


def _su_sobre():
    """Con qué fichero se comprueba la frase de quien pide: el suyo, si lo tiene. El de siempre (BOVEDA_IDENTIDAD) solo vale para quien
    administra: una persona que aprueba no puede probar frases contra él. None: todavía no tiene ninguno."""
    from . import llaves as LL
    propio = LL.sobre(cfg().estado, g.acceso["usuario"]) if g.get("acceso") else None
    if propio is not None:
        return propio
    return (cfg().identidad or "") if puede(RO.ADMINISTRAR) else None


def comprobar_frase():
    """-> (identidad | None, respuesta de error | None). El intento se RESERVA antes de descifrar (cuenta para
    el límite aunque la frase sea buena o el proceso se caiga a mitad); una contraseña mala se queda contada."""
    origen = origen_peticion()
    espera = ext("limitador").reservar(origen)
    if espera:
        auditar("desbloqueo-limitado", origen=origen)
        return None, error(f"Demasiados intentos. Vuelve a probar en {espera // 60 + 1} min.", 429)
    ruta = _su_sobre()
    if ruta is None:
        ext("limitador").anular(origen)
        return None, error("Todavía no tienes tu frase para abrir la bóveda. Pide a quien la administra un enlace nuevo, en Miembros.", 403)
    if not ruta or not ruta.exists():
        ext("limitador").anular(origen)
        return None, error("No hay fichero de identidad configurado (BOVEDA_IDENTIDAD).", 500)
    try:
        ident = S.abrir_identidad(ruta.read_bytes(), request.form.get("frase", ""))
    except S.ContrasenaIncorrecta:
        return None, None
    except BaseException:
        ext("limitador").anular(origen)
        raise
    ext("limitador").exito(origen)
    return ident, None


def maquinas() -> frozenset:
    """Las máquinas con nombre de `topologia` (boveda.yaml) y, desde la 0.7.1, los destinos de «Destinos»: los destinos
    que no son un CT."""
    from . import agentes as AG
    from . import destinos as DS
    return AG.maquinas_de(cfg().datos) | frozenset(DS.cargar_seguro(cfg().estado))


def nuevo_pendiente(tipo: str, datos: dict, valor: bytearray | None = None) -> S.Pendiente:
    for p in g.sesion.pendientes.values():
        S.borrar(p.valor)
        _cancelar_entrega(p.datos)              # una contraseña entregada que nadie aplicará: fuera
    g.sesion.pendientes.clear()
    # Lo ensayado queda atado al estado que lo produjo (mapa, plantillas, vault, HEAD):
    # si cambia antes de aplicar, `exigir_mismo_estado` lo para.
    datos = {**datos, "estado": motor().huella_estado()}
    p = S.Pendiente(id=secrets.token_urlsafe(16), tipo=tipo, datos=datos, valor=valor, creada=ahora())
    g.sesion.pendientes[p.id] = p
    return p


def tomar_pendiente(tipo: str) -> S.Pendiente:
    p = g.sesion.pendientes.pop(request.form.get("pendiente", ""), None)
    if p is None or p.tipo != tipo or ahora() - p.creada > VIDA_PENDIENTE:
        if p:
            S.borrar(p.valor)
        raise Conflicto("No hay un ensayo confirmable (caducó o ya se usó). Vuelve a ensayar.")
    return p


def _seguir_vigentes(antes: str) -> None:
    """0.15.0: lo que se acaba de enseñar sigue valiendo cuando la bóveda guarda sola: el commit apunta los mismos ficheros y
    solo mueve el HEAD. Sin esto, «Aplicar cambios» tras crear o importar un servicio se negaba siempre la primera vez. Solo
    lo que se ensayó con ESE estado (`antes`): si algo cambió entre medias, sigue sin valer."""
    ahora_ = motor().huella_estado()
    for p in g.sesion.pendientes.values():
        if p.datos.get("estado") == antes:
            p.datos["estado"] = ahora_


def exigir_mismo_estado(p: S.Pendiente) -> None:
    """Dentro del escritor, antes de aplicar: lo que se aplica es lo que se ensayó."""
    if motor().huella_estado() != p.datos.get("estado"):
        S.borrar(p.valor)
        raise Conflicto("El mapa, una plantilla, el vault o el motor cambiaron desde el ensayo. Vuelve a ensayar.")


def panel_de(texto):
    texto = str(texto or "")
    m = URL_PANEL.search(texto)
    if m:
        return m.group(0)
    primero = texto.split()[0] if texto.split() else ""
    return "https://" + primero if DOMINIO_PANEL.match(primero) else None


def despliegues(mapa=None) -> dict:
    mapa = mapa if mapa is not None else motor().mapa()
    # 0.4.15: también los programas en una máquina con nombre (antes se perdían de todas las listas).
    return {str(k): v for k, v in (mapa.get("despliegues") or {}).items()
            if isinstance(v, dict) and DESP.destino_ok(v.get("ct"))}


def nodos_conectados() -> dict:
    from . import nodos_conexion as NC
    try:
        return NC.cargar(cfg().estado)
    except NC.ErrorNodos:
        return {}                               # la página «Nodos» dice por qué; el árbol sale sin ellos


def capturable(captura: list, seccion: str) -> bool:
    """¿Sabe la bóveda leer ese secreto de su máquina y quedarse con él desde la web? 0.10.0: además de una variable de un .env, un
    fichero suelto (el token del CI del CT 917). Los de infrastructure no: guardarlos pide la clave «infra», que aquí no está."""
    tipo = captura[1] if len(captura) > 1 else ""
    if tipo == "env_key":
        return len(captura) == 5
    return seccion == "services" and len(captura) == {"entrecomillado": 5, "fichero": 4, "fichero_b64": 4}.get(tipo, 0)


def arbol() -> dict:
    """0.4.15: la infraestructura como árbol (boveda/infra.py): nodo → máquina → programas → secretos."""
    from . import nodos_conexion as NC
    from . import destinos as DS
    return INF.construir(despliegues(), INF.leer_topologia(cfg().datos), nodos_conectados(), secretos(),
                         ext("ensayos").leer(), NC.ofrecidos(cfg().estado), NC.cargar_inventario(cfg().estado),
                         DS.cargar_seguro(cfg().estado))


def migas_de(destino, *resto) -> list:
    """Las migas de pan hasta una máquina (Infraestructura › nodo › máquina), más lo que se añada: [(texto, url)]."""
    a = arbol()
    m = a["maquinas"].get(str(destino))
    salida = [("Infraestructura", url_for("infraestructura"))]
    if m and m["nodo"]:
        salida.append((INF.buscar_nodo(a, m["nodo"])["nombre"], url_for("nodos_web.nodo", nodo=m["nodo"])))
    tipo, texto = (m["tipo"], m["texto"]) if m else INF.etiqueta(destino, INF.leer_topologia(cfg().datos))
    salida.append((texto, url_for("maquina", destino=str(destino))))
    return salida + list(resto)


def _version(raiz: pathlib.Path | None = None) -> str:
    """La versión del código que corre. Primero el pyproject.toml que va junto al paquete: producción y la imagen
    Docker ejecutan fuente/ por un .pth, sin metadatos de paquete, y un venv de desarrollo puede tenerlos viejos.
    Si no está (instalado con pip), la de los metadatos."""
    raiz = raiz or pathlib.Path(__file__).resolve().parent.parent
    try:
        m = re.search(r'(?m)^version\s*=\s*"([0-9][0-9A-Za-z.+-]{0,30})"\s*$', (raiz / "pyproject.toml").read_text("utf-8"))
        if m:
            return m.group(1)
    except (OSError, UnicodeDecodeError):
        pass
    try:
        from importlib.metadata import version
        return version("boveda")
    except Exception:                                   # noqa: BLE001 - sin instalar ni pyproject: sin número
        return ""


VERSION = _version()


def n_avisos() -> int:
    """0.8.14: cuántas cosas hay que hacer o revisar (la campana y el número del Resumen): las mismas que lista el
    Resumen (boveda/pendiente.py), sin las huellas, que piden al motor. Ningún nodo, nada descifrado."""
    from . import pendiente as PEN
    try:
        return PEN.contar(PEN.calcular(arbol()))
    except Exception:                                   # noqa: BLE001 - la campana no tumba ninguna página
        log.exception("contar avisos")
        return 0


def por_guardar(cambios: dict) -> tuple:
    """0.8.5: (lo que guarda «Publicar», lo demás). El motor solo guarda lo suyo (GESTIONADOS): contar también un
    fichero ajeno dejaría el botón encendido para siempre (visto en la demo)."""
    patron = getattr(motor(), "GESTIONADOS", None)
    ficheros = cambios.get("ficheros", [])
    if patron is None:
        return list(ficheros), []
    return [f for f in ficheros if patron.match(f)], [f for f in ficheros if not patron.match(f)]


def pendiente_guardar() -> dict:
    """0.8.3: lo que falta por guardar (ficheros cambiados sin commit) y por subir (commits que el remoto no tiene). Va en
    la cabecera: la 0.8 quitó «Guardar» del menú y nada decía que hubiera algo pendiente (visto en producción)."""
    from . import remoto as REM
    try:
        sin_guardar = len(por_guardar(motor().cambios())[0])
    except Exception:                                   # noqa: BLE001 - el aviso no tumba ninguna página
        log.exception("contar lo que falta por guardar")
        sin_guardar = 0
    try:
        sin_subir = REM.por_subir(cfg(), cfg().datos)
    except Exception:                                   # noqa: BLE001
        log.exception("contar lo que falta por subir")
        sin_subir = 0
    return {"sin_guardar": sin_guardar, "sin_subir": sin_subir}


# 0.8.14 (A3): lo que no describe un cambio (lecturas, sesión, el propio guardado) no entra en el mensaje.
NO_DESCRIBE = re.compile(r"^(ensayo|ensayo-pendientes|verificar|buscar-copias|explorar|huellas-regenerar|commit.*|"
                         r"subir|buscar-novedades|desbloqueo.*|bloqueo|sesion-.*|acceso.*|revelar.*|.*-ensayo|.*-fallido|"
                         r"publicar-solo)$")
NOMBRE_CAMPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")


def mensaje_automatico(eventos: list) -> str:
    """El mensaje del guardado automático: qué se hizo y sobre qué, con NOMBRES (secreto, servicio, máquina), nunca
    un valor. «bóveda: rotar api_token; entregar 201»."""
    partes = []
    for accion, campos in eventos:
        if NO_DESCRIBE.match(accion) or campos.get("resultado") == "fallo":
            continue
        sobre = []
        for k in ("secreto", "servicio", "nombre", "nodo", "ct", "cts", "secretos"):
            v = campos.get(k)
            for x in (v if isinstance(v, (list, tuple)) else [v])[:3]:
                if x is not None and NOMBRE_CAMPO.fullmatch(str(x)) and str(x) not in sobre:
                    sobre.append(str(x))
        frase = f"{accion} {' '.join(sobre)}".strip()
        if frase not in partes:
            partes.append(frase)
    return ("bóveda: " + "; ".join(partes))[:300] if partes else "bóveda: cambios desde la web"


def falta_publicar() -> str:
    return ("Se guarda y se sube solo; si la subida falla, sale «Publicar» arriba." if cfg().publicar_solo
            else "Falta «Publicar» (el botón de arriba).")


def _publicas_de(clave: str) -> set:
    """0.8.4: las claves públicas de una identidad: para saber, sin descifrar, si un fichero cifrado se abre."""
    import pyrage
    out = set()
    for linea in clave.splitlines():
        linea = linea.strip()
        if linea.startswith("AGE-SECRET-KEY-"):
            try:
                out.add(str(pyrage.x25519.Identity.from_str(linea).to_public()))
            except Exception:                          # noqa: BLE001 - una línea rara no tumba la página
                pass
    return out


def avisos_rapidos(a: dict) -> list:
    """Lo que hay que revisar sin preguntar a nadie (la portada no hace esperar): el detalle está en Salud."""
    m = motor()
    avisos = []
    if not m.estado_motor().anclado:
        avisos.append("La bóveda está en solo lectura: revisa la versión o los datos al desbloquear")
    abiertas = ext("diario").abiertas()
    if abiertas:
        avisos.append(f"{len(abiertas)} operación(es) sin terminar")
    v = ext("verificacion").get("todo")
    if v and (v.get("graves") or v.get("rara")):
        avisos.append("La última comprobación de los destinos encontró diferencias")
    cambios = sum(1 for x in a["maquinas"].values() if x["estado"] in ("cambios", "error"))
    if cambios:
        avisos.append(f"{cambios} máquina(s) con cambios sin entregar o errores")
    if m.ocupado():
        avisos.append("Hay una operación en curso")
    return avisos


# 0.9.12: qué dice una comprobación de los destinos. Antes todo lo que no era «OK» contaba como «diferencias»: lo que la
# bóveda no puede mirar desde aquí (sin la clave de infraestructura, sin lector para ese formato, de escritura manual) salía
# en rojo en el Resumen, y la única diferencia de verdad (un fichero suelto) ni se enseñaba.
VIVO_GRAVES = ("DISTINTO", "RANCIO", "NO EXISTE", "NO CAPTURADO")
VIVO_NO_COMPROBABLES = ("n/d", "BLOQUEADO", "MANUAL")


def veredicto_verificacion(ok: bool, filas: list) -> dict:
    """{cuando…} se pone fuera. graves: las filas que no coinciden; sin_respuesta: las de máquinas que no contestaron;
    rara: la comprobación salió mal sin que ninguna fila diga por qué; cuadra: nada de eso."""
    graves = [f for f in filas if f.get("estado") in VIVO_GRAVES]
    sin = [f for f in filas if f.get("estado") == "SIN RESPUESTA"]
    rara = not ok and not graves and not sin
    return {"ok": ok, "filas": filas, "graves": graves, "sin_respuesta": sin,
            "no_comprobables": sum(f.get("estado") in VIVO_NO_COMPROBABLES for f in filas),
            "bien": sum(f.get("estado") == "OK" for f in filas), "rara": rara,
            "cuadra": not graves and not sin and not rara}


def _en_vault(clave: str, claves) -> bool:
    return clave in claves or any(str(c).startswith(clave + "__") for c in claves)


def ficha(nombre: str, seccion: str, e, vault: dict) -> dict:
    e = e if isinstance(e, dict) else {}
    destinos = [d for d in (e.get("destinos") or []) if isinstance(d, dict)]
    pf = e.get("prueba_funcional")
    clave = nombre.upper() if seccion == "services" else nombre.lower()
    return {
        "nombre": nombre, "seccion": seccion, "modo": str(e.get("rotacion") or "—"), "destinos": destinos,
        "servicios": sorted({str(d.get("servicio")) for d in destinos if d.get("servicio")}),
        # 0.5.5: uno que nunca se ha rotado cambió por última vez al crearlo (antes salía «sin fecha» y contaba
        # como «hace más de un año»).
        "rotado": str(e.get("rotado") or e.get("creado") or ""), "panel": panel_de(e.get("panel") or e.get("revocar")),
        "panel_texto": str(e.get("panel") or ""), "revocar": str(e.get("revocar") or ""),
        # 0.9.11: un secreto partido (pdm_tokens → pdm_tokens__n5, …; la regla de vault/poner.py) está en el vault si
        # está alguna de sus subclaves. Antes salía «falta en el vault» y contaba como «actuar» en el Resumen.
        "nota": str(e.get("nota") or ""), "en_vault": _en_vault(clave, vault.get(seccion) or ()),
        "partido": clave not in (vault.get(seccion) or ()) and _en_vault(clave, vault.get(seccion) or ()),
        "rol": str(e.get("rol") or ""), "herramienta": str(e.get("herramienta") or ""),
        "usuario": str(e.get("usuario") or ""), "procedimiento": str(e.get("procedimiento") or ""),
        "aviso_rotacion": str(e.get("aviso_rotacion") or ""),
        "prueba": pf if isinstance(pf, dict) else ({"tipo": "ninguna (declarado)"} if pf == "none" else None),
        # 0.7.3: una clave (ssh, wireguard). La pública no es secreta: se enseña, con su huella.
        "tipo": str(e.get("tipo") or ""), "publica": str(e.get("publica") or ""),
        "huella_publica": _huella_publica(e),
        # 0.16.0: quién da la clave, si se ha escrito (boveda/proveedores.py lo deduce cuando no), y si es un secreto o
        # un identificador que viaja con ellos.
        "proveedor": str(e.get("proveedor") or ""), "es_secreto": e.get("es_secreto") is not False,
    }


def _huella_publica(e: dict) -> str:
    if not e.get("tipo") or not e.get("publica"):
        return ""
    try:
        return CL.huella(str(e["tipo"]), str(e["publica"]))
    except CL.ClaveNoValida:
        return "(la pública del mapa no se entiende)"


MAX_ACTIVIDAD = 2000
# 0.17.0: lo que dice una fila de la comparación (motor/verificacion/vivo.py), para una persona.
ESTADO_DESTINO = {"OK": ("igual", "ok"), "DISTINTO": ("tiene otro valor", "mal"), "RANCIO": ("falta reiniciar", "ojo"),
                  "PENDIENTE": ("falta reiniciar", "ojo"), "NO EXISTE": ("falta su fichero", "mal"), "NO CAPTURADO": ("tiene otro valor", "mal"),
                  "SIN RESPUESTA": ("su máquina no contestó", ""), "n/d": ("no se puede mirar desde aquí", ""),
                  "BLOQUEADO": ("no se puede mirar desde aquí", ""), "MANUAL": ("lo escribes tú", "")}
COPIA_BOVEDA = re.compile(r"\.bak-[0-9]{8}-[0-9]{6}$")    # la copia previa que deja «Entregar»

# 0.5.1 (I1, I2, I4): la lista de Secretos. Accesos rápidos (`estado`), orden de la tabla y «viejo».
ESTADOS_SECRETO = ("falta", "sin_destinos", "viejo", "compartido", "externo")
ORDENES_SECRETO = ("nombre", "cambio", "vault")
ABRE_SOLOS = 12                     # con tan pocos resultados los grupos salen abiertos: plegados solo sería un clic de más
DIAS_VIEJO = 365


def plano(texto) -> str:
    """Para buscar: sin mayúsculas ni tildes («Contraseña» y «contrasena» casan)."""
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def texto_de_busqueda(s: dict, nombres_maquina: dict) -> str:
    """Todo lo que «Buscar» mira de un secreto: nombre, programas, máquinas de los destinos (número o nombre, y el
    nombre del inventario), variables, nota y panel. Nunca el valor."""
    partes = [s["nombre"], s["nota"], s["panel_texto"], *s["servicios"]]
    for d in s["destinos"]:
        ct = str(d.get("ct") or "")
        partes += [ct, nombres_maquina.get(ct, ""), str(d.get("var") or "")]
    return plano(" ".join(partes))


def casa_busqueda(q: str, texto: str) -> bool:
    """Cada palabra de `q` tiene que estar en el texto (en cualquier orden)."""
    return all(p in texto for p in plano(q).split())


def es_viejo(s: dict, hoy: datetime.date) -> bool:
    """Sin cambiar hace más de un año, o sin fecha válida de último cambio. Los que no se cambian nunca
    (`no_rotar`) no cuentan: son así a propósito."""
    if s.get("modo") == "no_rotar":
        return False
    d = PRE.dia_de(s["rotado"])
    return d is None or (hoy - d).days > DIAS_VIEJO


def en_estado(s: dict, estado: str, hoy: datetime.date) -> bool:
    if estado == "falta":
        return not s["en_vault"]
    if estado == "sin_destinos":
        return not s["destinos"]
    if estado == "viejo":
        return es_viejo(s, hoy)
    # 0.8 (prototipo «Bóveda 4»): los que usan varios servicios (un cambio toca a todos) y los que vienen de fuera.
    if estado == "compartido":
        return len({(str(d.get("ct")), str(d.get("servicio") or d.get("ruta") or "")) for d in s["destinos"]}) > 1
    if estado == "externo":
        return s["modo"] == "externa"
    return True


def ordenar_secretos(lista: list, orden: str) -> list:
    """`nombre` (A-Z); `cambio`: los que llevan más tiempo sin cambiar primero (sin fecha, los primeros);
    `vault`: primero los que faltan."""
    if orden == "cambio":
        return sorted(lista, key=lambda s: (PRE.dia_de(s["rotado"]) or datetime.date.min, s["nombre"]))
    if orden == "vault":
        return sorted(lista, key=lambda s: (s["en_vault"], s["nombre"]))
    return sorted(lista, key=lambda s: s["nombre"])


def _nombres_de_secretos(mapa: dict) -> set:
    """Los nombres que no se proponen: los del mapa y las claves del vault aunque no estén en el mapa (una huérfana
    se pisaría al dar de alta)."""
    vault = motor().claves_en_vault()
    return ({str(n) for sec in S.SECCIONES for n in (mapa.get(sec) or {})}
            | {str(k).lower() for sec in S.SECCIONES for k in vault.get(sec, ())})


def _nombre_libre(nombre: str, mapa: dict) -> None:
    """Un valor que está en el vault sin entrada en el mapa (un sobrante) no se pisa: puede ser el único sitio donde
    queda (auditoría 2026-12)."""
    if nombre in _nombres_de_secretos(mapa) and MT.seccion_de(mapa, nombre) is None:
        raise S.EntradaInvalida(f"En el vault ya hay un valor con el nombre «{nombre}» que no está en el mapa. Elige otro "
                                "nombre, o quítalo antes en «Sobrantes».")


def nombres_propuestos(svc: str, variables, existentes=()) -> dict:
    """0.5.1 (I5): el nombre que se propone para el secreto de cada variable de un programa: `programa_variable`
    en minúsculas, sin repetir el programa si la variable ya empieza por él (`prueba` + `PRUEBA_TOKEN` →
    `prueba_token`). Si ese nombre corto ya existe en la bóveda, o choca con el de otra variable del mismo
    formulario (`TOKEN` también daría `prueba_token`), se queda el largo. Solo cambia lo que se propone."""
    base = re.sub(r"[^a-z0-9_]", "_", str(svc).lower())
    variables = list(variables)

    def largo(v):
        return re.sub(r"[^a-z0-9_]", "_", f"{base}_{v}".lower())

    def corto(v):
        c = re.sub(r"[^a-z0-9_]", "_", str(v).lower())
        return c if c.startswith(base + "_") and len(c) > len(base) + 1 else None

    ocupados = set(existentes) | {largo(v) for v in variables if corto(v) is None}
    return {v: (corto(v) if corto(v) and corto(v) not in ocupados else largo(v)) for v in variables}


def secretos(mapa=None) -> list:
    mapa = mapa if mapa is not None else motor().mapa()
    vault = motor().claves_en_vault()
    out = []
    for seccion in S.SECCIONES:
        for nombre, e in (mapa.get(seccion) or {}).items():
            out.append(ficha(str(nombre), seccion, e, vault))
    return sorted(out, key=lambda x: x["nombre"])


def clave_en_vault(nombre: str, seccion: str) -> str:
    """Cómo se llama un secreto dentro del fichero SOPS: la misma regla que `motor.paquete.clave_vault` (la prueba
    test_082_sobrantes lo comprueba). Aquí sin importar el motor."""
    return nombre.upper() if seccion == "services" else nombre.lower()


def sobrantes(mapa=None) -> list:
    """0.8.2: las claves del vault sin secreto en el mapa. Quedan así cuando se quita una entrada del mapa a mano o en
    un PR (la web, al retirar, quita las dos cosas). Solo nombres: nada se descifra. `igual_a` son los secretos del
    mapa con la misma huella, es decir, con el mismo valor: quitar una copia así no pierde nada. Solo las de
    `services` se pueden quitar desde aquí: las de infrastructure piden la clave «infra», que la bóveda no tiene."""
    mapa = mapa if mapa is not None else motor().mapa()
    vault = motor().claves_en_vault()
    huellas = (motor().huellas() or {}).get("secretos") or {}

    def huella(clave):
        h = huellas.get(clave)
        return h.get("huella") if isinstance(h, dict) else None

    out = []
    for seccion in S.SECCIONES:
        del_mapa = {clave_en_vault(str(n), seccion): str(n) for n in (mapa.get(seccion) or {})}
        for clave in sorted(vault.get(seccion, ())):
            # 0.8.12: `base__algo` es una subclave de un secreto que sí está en el mapa (ci_runner_credenciales__runner,
            # pdm_tokens__n5: la regla de vault/poner.py). No sobra.
            if clave in del_mapa or ("__" in clave and clave.split("__", 1)[0] in del_mapa):
                continue
            h = huella(clave)
            nombre = str(clave).lower()
            out.append({"clave": clave, "seccion": seccion, "nombre": nombre,
                        "igual_a": sorted(n for c, n in del_mapa.items() if h and huella(c) == h),
                        "se_quita": seccion == "services" and bool(S.NOMBRE_OK.fullmatch(nombre))})
    return out


def buscar_sobrante(nombre: str) -> dict:
    if not S.NOMBRE_OK.fullmatch(nombre or ""):
        abort(404)
    for s in sobrantes():
        if s["nombre"] == nombre and s["se_quita"]:
            return s
    abort(404)


def buscar_secreto(nombre: str):
    if not S.NOMBRE_OK.match(nombre or ""):
        abort(404)
    mapa = motor().mapa()
    s = MT.seccion_de(mapa, nombre)
    if not s:
        abort(404)
    return ficha(nombre, s, mapa[s][nombre], motor().claves_en_vault()), mapa


def programa(svc: str) -> dict:
    d = despliegues().get(svc)
    if d is None:
        abort(404)
    return d


def ensayar(ct: int):
    return guardar_ensayo(ct, *motor().ensayo(ct, g.sesion.clave()))


def guardar_ensayo(ct, r, bloques: list) -> tuple:
    if not bloques:
        # El motor ya tapa los valores; de su salida solo se enseña la última línea con texto (el motivo).
        lineas = [l.strip() for l in (r.texto or "").splitlines() if l.strip()]
        motivo = lineas[-1][:300] if lineas else "el ensayo no devolvió resultado (¿clave, SSH o registro?)"
        bloques = [{"ct": ct, "servicio": "(ninguno)", "ruta": "(sin leer)", "veredicto": "ERROR", "diff": [],
                    "solo_ct": [], "solo_tpl": [], "error": motivo}]
    ext("ensayos").guardar(ct, bloques)
    return r, bloques


def comprobar_entregadas(cts, solo=None) -> list:
    """0.8.14 (A2): tras entregar, vuelve a simular (solo lectura) cada máquina tocada y dice si quedó idéntica o
    cuál es su diferencia real. No entrega nada: solo ensaya. -> [{ct, estado, texto, clase, diferencias}]."""
    from . import comparar as CMP
    filas = []
    for ct in dict.fromkeys(cts):
        _, bloques = CMP.una(ct)                # 0.17.0: también lo que usa el proceso, no solo el fichero
        if solo is not None:                    # de lo que no se ha aplicado no se dice nada aquí: ya sale en la ficha
            bloques = [b for b in bloques if b.get("servicio") in solo]
        estado = INF.estado_de(bloques)
        texto, clase = ("Idéntica", "ok") if estado == "al_dia" else INF.ESTADOS[estado]
        diferencias = [f"{b.get('servicio')} · {b.get('ruta')}: {b.get('error') or b.get('veredicto')}"
                       for b in bloques if b.get("veredicto") not in INF.AL_DIA or b.get("error")]
        filas.append({"ct": ct, "donde": INF.etiqueta(ct, INF.leer_topologia(cfg().datos))[1], "estado": estado, "texto": texto, "clase": clase, "diferencias": diferencias})
    return filas


def clave_pegada(tipo: str, texto: str) -> bytearray:
    try:
        return bytearray(CL.normalizar(tipo, texto).encode())
    except CL.ClaveNoValida as e:
        raise S.EntradaInvalida(f"No es una {CL.NOMBRE_TIPO.get(tipo, tipo)} válida: {e}.") from None


def publica_de(f: dict, valor) -> str:
    """La pública de una clave, lista para darla de alta donde tenga que entrar. Vacío si el secreto no es una clave."""
    if not f["tipo"]:
        return ""
    return CL.publica(f["tipo"], bytes(valor).decode(), f"boveda:{f['nombre']}" if f["tipo"] == "ssh" else "")


def leer_valor(prefijo: str = "", seccion: str | None = None, tipo: str = "") -> bytearray:
    """El valor de un formulario de alta/rotación: pegado o generado. `seccion`,
    la de verdad cuando el secreto ya existe (no la que diga el formulario).
    0.7.3: con `tipo` (ssh, wireguard), una clave: generada con su algoritmo o pegada y comprobada."""
    origen = request.form.get(prefijo + "origen", "pegado")
    seccion = seccion or request.form.get(prefijo + "seccion", "services")
    if tipo:
        if seccion != "services":
            raise S.EntradaInvalida("Una clave va en services: la bóveda la tiene que poder descifrar para entregarla.")
        if tipo not in CL.TIPOS:
            raise S.EntradaInvalida("Tipo de clave desconocido.")
        if origen == "generado":
            return bytearray(CL.generar(tipo).encode())
        return clave_pegada(tipo, request.form.get(prefijo + "valor", ""))
    if origen == "generado":
        try:
            n = int(request.form.get(prefijo + "longitud", "32"))
        except ValueError:
            raise S.EntradaInvalida("La longitud tiene que ser un número.") from None
        return S.generar_valor(n, request.form.get(prefijo + "alfabeto", "alnum"))
    valor = request.form.get(prefijo + "valor", "")
    S.validar_valor_pegado(valor, seccion)
    return bytearray(valor.encode())


# ── Ficha del programa: valores de configuración, reinicio, prueba, mover, retirar ──
VALOR_PLANO = re.compile(r"^[A-Za-z0-9_.:/@+,=%?&|~-]{1,512}$")      # 0.19.0: también «|» (modelo|reserva)
VALOR_PLANO_TEXTO = "letras, cifras y ._:/@+,=%?&|~- (1 a 512)"
REINICIOS_WEB = ("compose", "systemd", "kubernetes", "ninguno")


def reinicio_de(ruta: str, reinicio: str) -> str:
    """0.15.0: lo que está en un Secret de Kubernetes se reinicia allí (o no se reinicia); lo demás, como siempre."""
    if ruta.startswith(DESP.RAIZ_KUBERNETES):
        if not DESP.SECRET_OK.fullmatch(ruta):
            raise S.EntradaInvalida("Un Secret de Kubernetes se escribe /kubernetes/ESPACIO/SECRET.")
        return "ninguno" if reinicio == "ninguno" else "kubernetes"
    if reinicio == "kubernetes":
        raise S.EntradaInvalida("Para reiniciar en Kubernetes, el fichero es un Secret: /kubernetes/ESPACIO/SECRET.")
    return reinicio
MODOS_IMPORTAR = ("externa", "interna", "no_rotar")     # 0.7.2: cómo se rota lo importado (el «i» lo explica)
FILAS_PROGRAMA = 4          # filas de variables en «Nuevo programa» (sin JavaScript: las vacías no cuentan)
PRUEBA_ESPERA_DEFECTO = 200
CAMPOS_DESPLIEGUE = (("ct", "CT"), ("env", "fichero .env"), ("unidad", "unidad"), ("reinicio", "reinicio"),
                     ("prueba_funcional", "prueba funcional"))


def pimienta_bytes() -> bytes | None:
    try:
        return cfg().pimienta.read_bytes().strip() if cfg().pimienta else None
    except OSError:
        return None


def comprobable() -> bool:
    """¿Se pueden comparar valores con las huellas del vault? Sin pimienta, o si la
    pimienta no es la de las huellas, no: y entonces no se muestra ni se guarda nada."""
    pim = pimienta_bytes()
    if not pim:
        return False
    h = motor().huellas()
    return isinstance(h, dict) and h.get("pimienta") == S.hp("pimienta", pim)[:8]


def coincidencias_con_vault(texto: str) -> set:
    """Nombres de los secretos del vault que aparecen en `texto`, por huella: nunca
    se compara ni se muestra el valor. Vacío si no hay coincidencias o no se puede
    comprobar: usa `comprobable()` antes si eso importa."""
    if not comprobable():
        return set()
    pim = pimienta_bytes()
    h = motor().huellas()
    nombres = set(S.secretos_por_huellas(texto, h, pim))
    entero = (h.get("agujas") or {}).get(S.hp(texto, pim))         # el valor entero, aunque sea corto
    if entero:
        nombres.add(entero)
    return nombres


def parece_clave(texto: str) -> bool:
    """¿Lleva algo con la forma de una clave conocida (sk-…, ghp_…, un PEM)? Un ajuste se guarda y se sube en claro."""
    return bool(FO.buscar_formatos(texto))


def valor_de_configuracion(valor: str) -> str:
    """Un valor que NO es secreto (va en la plantilla tal cual). Si coincide con un
    secreto del vault, se niega y se dice el NOMBRE del secreto, nunca el valor."""
    if not VALOR_PLANO.fullmatch(valor or ""):
        raise S.EntradaInvalida(f"Un valor de configuración admite {VALOR_PLANO_TEXTO}. Un secreto no va aquí: va como secreto.")
    if not comprobable():
        raise S.EntradaInvalida("Sin la pimienta de las huellas no se puede comprobar que el valor no sea un "
                                "secreto: no se guarda.")
    hallados = coincidencias_con_vault(valor)
    if hallados:
        raise S.EntradaInvalida(f"Ese valor coincide con el secreto «{sorted(hallados)[0]}» del vault. "
                                f"No es configuración: dale su variable como secreto.")
    return valor


def _mostrar_valor(valor) -> str:
    if valor is None:
        return "—"
    if not comprobable() or coincidencias_con_vault(str(valor)):
        return "••• (no se muestra)"
    return str(valor)


def _valores_visibles(tpl: str | None) -> list:
    """Los valores de configuración de una plantilla. Los que coinciden con el
    vault, o todos si no se puede comprobar, salen ocultos."""
    return [{"var": v["var"], "valor": _mostrar_valor(v["valor"])} for v in MT.valores_plantilla(tpl or "")]


# ── Destinos de cualquier formato (paso 5c, B1) ──────────────────────────────
# La web valida la forma de cada campo; las reglas del registro (formato, clave, combinaciones) las
# comprueba el hijo en el ensayo (`boveda.motor.localizar`), antes de que nada se guarde.
FORMATOS_WEB = ("fichero", "pem", "env_ml", "yaml", "yaml_lista", "php", "postfix_sasl", "postgres_fila",
                "clave_ssh", "authorized_keys", "wireguard", "wireguard_par")
FORMATOS_ENTERO = ("fichero", "pem", "clave_ssh")
CLAVE_DESTINO = re.compile(r"^[A-Za-z0-9_.:=@+-]{1,128}$")
TRAMO_DESTINO = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
BASE_DESTINO = re.compile(r"^[A-Za-z0-9_]{1,63}$")
DUENO_DESTINO = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
MODO_DESTINO = re.compile(r"^0[0-7]{3}$")
CAMPOS_ENSAYO_DESTINO = ("ct", "servicio", "formato", "fichero", "clave", "var", "seccion", "dentro", "modo", "dueno")


def _sin_formato(d: dict) -> bool:
    """0.9.11: un destino con fichero pero sin formato que no es un .env (p. ej. un config.php al que le falta
    `formato: php`). Sin formato se trata como un .env o como fichero entero, y así se puede corregir con «Editar»."""
    fichero = str(d.get("fichero") or "")
    nombre = fichero.rsplit("/", 1)[-1]
    return fichero.startswith("/") and not (nombre.endswith(".env") or nombre.startswith(".env"))


def _destinos_formateados(svc: str) -> list:
    """Destinos de cualquier formato que escriben en este programa. `indice` es la posición del destino
    en la lista `destinos` de su secreto (la misma que usa el registro y la entrega)."""
    out = []
    mapa = motor().mapa()
    for seccion in S.SECCIONES:
        for nombre, e in (mapa.get(seccion) or {}).items():
            for i, d in enumerate(((e or {}).get("destinos") or [])):
                if isinstance(d, dict) and d.get("servicio") == svc and (d.get("formato") or _sin_formato(d)):
                    out.append({"secreto": nombre, "indice": i, "ct": d.get("ct"), "formato": d.get("formato") or "",
                                "sin_formato": not d.get("formato"),
                                "fichero": d.get("fichero") or "—", "clave": d.get("clave") or d.get("var") or "",
                                "seccion": d.get("seccion") or "", "dentro": d.get("dentro") or "",
                                "modo": d.get("modo") or "", "dueno": d.get("dueno") or ""})
    return out


def _destino_del_formulario(ct: int, svc: str) -> dict:
    """El destino tal como se guardaría. Solo se pasan los campos que el formulario trae."""
    formato = request.form.get("formato", "")
    if formato not in FORMATOS_WEB:
        raise S.EntradaInvalida("Formato desconocido.")
    fichero = request.form.get("fichero", "").strip()
    if formato == "postgres_fila":
        if not BASE_DESTINO.match(fichero):
            raise S.EntradaInvalida("En postgres_fila el fichero es el nombre de la base (letras, cifras y _).")
    elif formato == "authorized_keys":
        if not DUENO_DESTINO.match(fichero):
            raise S.EntradaInvalida("En authorized_keys el fichero es el USUARIO cuyas claves se gestionan "
                                    "(minúsculas, cifras, _ y -).")
    else:
        fichero = S.validar_ruta(fichero)
    destino = {"ct": ct, "servicio": svc, "formato": formato, "fichero": fichero}
    for campo, patron, aviso in (
            ("clave", CLAVE_DESTINO, "La clave admite letras, cifras y ._:=@+- (hasta 128)."),
            ("seccion", TRAMO_DESTINO, "La sección admite letras, cifras y ._- (solo yaml)."),
            ("dentro", TRAMO_DESTINO, "El contenedor admite letras, cifras y ._-.")):
        v = request.form.get(campo, "").strip()
        if v:
            if not patron.match(v):
                raise S.EntradaInvalida(aviso)
            destino[campo] = v
    modo = request.form.get("modo", "").strip()
    dueno = request.form.get("dueno", "").strip()
    if modo or dueno:
        if formato not in FORMATOS_ENTERO:
            raise S.EntradaInvalida("Modo y dueño solo se fijan en un fichero entero (formato fichero, pem o "
                                    "clave_ssh).")
        if modo:
            if not MODO_DESTINO.match(modo):
                raise S.EntradaInvalida("El modo es octal de cuatro cifras, como 0600.")
            destino["modo"] = modo
        if dueno:
            if not DUENO_DESTINO.match(dueno):
                raise S.EntradaInvalida("El dueño es un usuario de sistema (minúsculas, cifras, _ y -).")
            destino["dueno"] = dueno
    return destino


def _nombres_secretos() -> list:
    mapa = motor().mapa()
    return sorted(n for s in S.SECCIONES for n in (mapa.get(s) or {}))


def _ensayo_formateado(nombre: str, i: int, d: dict) -> dict:
    _, info = motor().ensayar_destino({k: d[k] for k in CAMPOS_ENSAYO_DESTINO if d.get(k) is not None})
    return {"secreto": nombre, "indice": i, "formato": d["formato"], "fichero": d.get("fichero") or "—", "ct": d.get("ct"),
            "servicio": d.get("servicio") or "", "var": str(d.get("var") or d.get("clave") or d["formato"]), "info": info}


def en_su_fichero(nombre: str) -> tuple:
    """0.16.2: los destinos del secreto que no van en un .env -> ([(índice, destino)], [los que escribe una persona]). El
    desplegador solo sabe de .env: un valor cambiado en la web se guardaba en el vault y estos seguían con el anterior.
    authorized_keys va al final: la pública de antes no se quita hasta que las privadas son las nuevas."""
    mapa = motor().mapa()
    e = (mapa.get("services") or {}).get(nombre) or (mapa.get("infrastructure") or {}).get(nombre) or {}
    todos = [(i, d) for i, d in enumerate(e.get("destinos") or []) if isinstance(d, dict)]
    a_mano = [d for _, d in todos if str(d.get("escritura") or "").startswith("manual")]
    return (sorted(((i, d) for i, d in todos if d.get("formato") and d not in a_mano),
                   key=lambda x: x[1]["formato"] == "authorized_keys"), a_mano)


def _ensayar_formateados(ct: int) -> list:
    """Los destinos de cualquier formato de este CT, ensayados (solo lectura). Va en la entrega."""
    out = []
    mapa = motor().mapa()
    for seccion in S.SECCIONES:
        for nombre, e in (mapa.get(seccion) or {}).items():
            for i, d in enumerate(((e or {}).get("destinos") or [])):
                if isinstance(d, dict) and d.get("formato") and d.get("ct") == ct:
                    out.append(_ensayo_formateado(nombre, i, d))
    return out


def _campos_datos() -> dict:
    """Lo que el formulario de datos pide. Un campo en blanco vuelve al valor por defecto."""
    ruta = S.validar_ruta(request.form.get("ruta"))
    unidad = S.validar_unidad(request.form.get("unidad")) or None
    reinicio = request.form.get("reinicio", "compose")
    if reinicio not in REINICIOS_WEB:
        raise S.EntradaInvalida("Reinicio desconocido.")
    reinicio = reinicio_de(ruta, reinicio)
    url = request.form.get("prueba_url", "").strip()
    espera = request.form.get("prueba_espera", "").strip() or str(PRUEBA_ESPERA_DEFECTO)
    prueba = None
    if url:
        if not espera.isdigit():
            raise S.EntradaInvalida("El código HTTP esperado es un número (100 a 599).")
        prueba = {"tipo": "http", "url": url, "espera": int(espera)}
    return {"env": ruta, "unidad": unidad, "reinicio": None if reinicio == "compose" else reinicio,
            "prueba_funcional": prueba}


def _exigir_programa_cabe(mapa: dict, svc: str, entrada: dict) -> dict:
    """0.4.13: antes de escribir nada, que el registro siga valiendo con el programa nuevo (un fichero por programa).
    Si no, se dice qué hacer en vez de dejar un registro que el motor no carga. 0.8.7: en un CT que ya tiene su
    programa principal, el nuevo entra como secundario (un CT admite tantos como ficheros); devuelve la entrada tal
    como se escribirá."""
    desp = mapa.get("despliegues") or {}
    for otro, e in desp.items():
        if isinstance(e, dict) and e.get("ct") == entrada["ct"] and e.get("env") == entrada["env"]:
            raise S.EntradaInvalida(f"El programa «{otro}» ya escribe {entrada['env']} en {entrada['ct']}: elige otro "
                                    f"fichero, o retira «{otro}» antes (su página → «Más opciones» → «Retirar»).")
    if any(isinstance(x, dict) and x.get("ct") == entrada["ct"] and not x.get("secundario") for x in desp.values()):
        entrada = {**entrada, "secundario": True}
    try:
        # El desplegador indexa por destino (CT o máquina): un programa principal en cada uno.
        DESP.normalizar({**{n: x for n, x in desp.items() if isinstance(x, dict) and DESP.destino_ok(x.get("ct"))},
                         svc: entrada})
    except DESP.ErrorDespliegues as e:
        raise S.EntradaInvalida(f"El registro no quedaría válido: {e}") from None
    return entrada


def _plan_mapa(texto: str, plan: dict) -> str:
    svc = plan["svc"]
    if plan["accion"] == "datos":
        for clave, valor in plan["campos"].items():
            texto = MT.fijar_clave_despliegue(texto, svc, clave, valor)
        return texto
    if plan["accion"] == "mover":
        return _ascender_secundario(MT.cambiar_ct_programa(texto, svc, plan["ct"]), texto, svc)
    if plan["accion"] == "retirar":
        return _ascender_secundario(MT.retirar_programa(texto, svc), texto, svc)
    raise S.EntradaInvalida("Acción desconocida.")


def _ascender_secundario(despues: str, antes: str, svc: str) -> str:
    """0.8.7: si `svc` era el principal de su CT y se va (retirado o movido), el primer secundario que queda en ese
    CT pasa a principal. Sin esto, el registro se quedaría con secundarios sin principal y no cargaría."""
    previo = ((yaml.safe_load(antes) or {}).get("despliegues") or {}).get(svc) or {}
    if not isinstance(previo, dict) or previo.get("secundario"):
        return despues
    quedan = (yaml.safe_load(despues) or {}).get("despliegues") or {}
    del_ct = [n for n, e in quedan.items() if isinstance(e, dict) and e.get("ct") == previo.get("ct")]
    if not del_ct or any(not quedan[n].get("secundario") for n in del_ct):
        return despues
    try:
        return MT.fijar_clave_despliegue(despues, del_ct[0], "secundario", None)
    except MT.EdicionImposible as e:
        raise S.EntradaInvalida(f"«{del_ct[0]}» tendría que pasar a principal de {previo.get('ct')} y no se pudo "
                                f"editar el mapa: {e}") from None


def _plan_plantilla(texto: str, plan: dict) -> str:
    if plan["accion"] == "valor":
        return MT.fijar_linea_plantilla(texto, plan["var"], f"{plan['var']}={plan['valor']}")
    if plan["accion"] == "quitar_valor":
        return MT.quitar_linea_plantilla(texto, plan["var"])
    raise S.EntradaInvalida("Acción desconocida.")


def _v_despliegue(clave: str, valor) -> str:
    if valor is None:
        return "—"
    if clave == "prueba_funcional" and isinstance(valor, dict):
        return f"{valor.get('url')} (espera HTTP {valor.get('espera')})"
    return str(valor)


def _resumen_mapa(antes: dict, despues: dict, plan: dict) -> list:
    """Lo que cambia, en frases. Nunca un valor de secreto: los campos del mapa no los llevan."""
    svc = plan["svc"]
    a = (antes.get("despliegues") or {}).get(svc) or {}
    d = (despues.get("despliegues") or {}).get(svc) or {}
    lineas = []
    if plan["accion"] == "retirar" and svc not in (despues.get("despliegues") or {}):
        lineas.append(f"«{svc}» sale de despliegues. Su plantilla se queda como está.")
    for clave, nombre in CAMPOS_DESPLIEGUE:
        if a.get(clave) != d.get(clave):
            lineas.append(f"{nombre}: {_v_despliegue(clave, a.get(clave))} → {_v_despliegue(clave, d.get(clave))}")
    for seccion in ("services", "infrastructure"):
        for nombre, e in (antes.get(seccion) or {}).items():
            antes_d = [x for x in ((e or {}).get("destinos") or []) if isinstance(x, dict) and x.get("servicio") == svc]
            ahora_d = [x for x in ((((despues.get(seccion) or {}).get(nombre)) or {}).get("destinos") or [])
                       if isinstance(x, dict) and x.get("servicio") == svc]
            if antes_d == ahora_d:
                continue
            if len(antes_d) == len(ahora_d):
                for x, y in zip(antes_d, ahora_d):
                    if x != y:
                        lineas.append(f"Destino {nombre} ({x.get('var', '—')}): CT {x.get('ct')} → CT {y.get('ct')}")
            else:
                lineas.append(f"Destinos de {nombre} hacia {svc}: {len(antes_d)} → {len(ahora_d)}")
    return lineas


def _diff(antes: str, despues: str, plantilla: bool = False) -> str:
    """El diff tal cual, con las líneas que contienen un valor del vault ocultas.
    En una plantilla, sin pimienta no se puede comprobar nada: no se enseña el diff."""
    if plantilla and not comprobable():
        return "[diff oculto: sin la pimienta no se puede comprobar que no haya secretos]"
    out = []
    for linea in difflib.unified_diff(antes.splitlines(), despues.splitlines(), "actual", "nuevo", n=2,
                                      lineterm=""):
        if linea.startswith(("---", "+++", "@@")):
            out.append(linea)
            continue
        # Contexto (" "), quitada (-) y añadida (+): todas pueden llevar un valor.
        if coincidencias_con_vault(linea[1:]):
            linea = linea[:1] + "[línea oculta: contiene un valor del vault]"
        out.append(linea)
    return "\n".join(out)


def _confirmar(svc, tipo, plan, titulo, cambios, diff, peligro, aplicar_url, volver_url):
    p = nuevo_pendiente(tipo, {"plan": plan, "cambios": cambios})
    return render_template("programa_confirmar.html", svc=svc, titulo=titulo, cambios=cambios, diff=diff,
                           pendiente=p.id, peligro=peligro, aplicar_url=aplicar_url, volver_url=volver_url)


def _ensayo_mapa(svc: str, tipo: str, plan: dict, titulo: str, peligro: bool, aplicar: str):
    antes = motor().mapa_texto()
    despues = _plan_mapa(antes, plan)
    if despues == antes:
        raise S.EntradaInvalida("No cambia nada: no hay nada que aplicar.")
    try:
        DESP.normalizar((yaml.safe_load(despues) or {}).get("despliegues"))
    except DESP.ErrorDespliegues as e:
        raise S.EntradaInvalida(f"El registro no quedaría válido: {e}") from None
    cambios = _resumen_mapa(yaml.safe_load(antes) or {}, yaml.safe_load(despues) or {}, plan)
    auditar("programa-ensayo", servicio=svc, operacion=plan["accion"])
    return _confirmar(svc, tipo, plan, titulo, cambios, _diff(antes, despues), peligro,
                      url_for(aplicar, svc=svc), url_for("ver_programa", svc=svc))


def _aplicar_programa(svc: str, tipo: str) -> None:
    """Aplica lo ensayado. Bajo el escritor, y solo si el estado no ha cambiado (409).
    Mover y retirar tocan varios sitios: van en el diario, como las altas y las rotaciones."""
    p = tomar_pendiente(tipo)
    if p.datos["plan"]["svc"] != svc:
        S.borrar(p.valor)
        raise Conflicto("El ensayo confirmado es de otro programa.")
    plan = p.datos["plan"]
    with motor().escritor(f"web programa {svc} {plan['accion']} ({por()})"):
        exigir_mismo_estado(p)
        if plan["accion"] in ("valor", "quitar_valor"):
            motor().editar_plantilla(svc, lambda t: _plan_plantilla(t, plan))
        elif plan["accion"] in ("mover", "retirar"):
            op = ext("diario").abrir(f"programa-{plan['accion']}", svc,
                                     [str(plan["ct"])] if plan["accion"] == "mover" else [], por())
            try:
                motor().editar_mapa(lambda t: _plan_mapa(t, plan))
            except Exception:
                ext("diario").cerrar(op, "fallida")
                raise
            ext("diario").paso(op, "mapa", "escrito")
            ext("diario").cerrar(op, "completada")
        else:
            motor().editar_mapa(lambda t: _plan_mapa(t, plan))
    # Auditoría: nombres de campos y de variables, nunca valores.
    auditar("programa-" + plan["accion"], servicio=svc,
            campos=sorted(plan["campos"]) if plan["accion"] == "datos" else [],
            variable=plan.get("var"))


def regenerar_huellas() -> str:
    r = motor().huellas_regenerar(g.sesion.clave())
    if not r.ok and cfg().modo == "personal" and "Falta la pimienta" in r.texto and ARR.crear_pimienta(cfg()):
        # 0.5.5: una bóveda personal creada con la 0.5.4 o antes no tiene pimienta (el arranque no la creaba). Se
        # crea aquí, una vez, y se reintenta: el mensaje de antes mandaba a Bitwarden y a una orden de homelab-ops.
        r = motor().huellas_regenerar(g.sesion.clave())
    return "" if r.ok else f"Las huellas no se regeneraron: {r.texto[:300]}"


# ── Rotar: flujo único (paso 6a, B3) ─────────────────────────────────────────
# Modo → flujo. Cada flujo llama a una orden del motor; la web no rota nada por su cuenta.
FLUJOS = ("interna", "externa", "postgres", "mysql", "derivada")


def flujo_de_rotacion(f: dict) -> tuple:
    """-> (flujo, motivo). `flujo` es None si el secreto no se rota desde la web, y `motivo` dice por qué."""
    if f["seccion"] == "infrastructure":
        return None, ("los secretos de infrastructure no se rotan desde la web: su rotación necesita la clave "
                      "«infra», que la bóveda no tiene")
    modo = f["modo"]
    if modo == "interna" and f.get("tipo") == "ssh" and not any(d.get("formato") == "authorized_keys" for d in f["destinos"]):
        # 0.16.2: ninguna máquina de la bóveda tiene su pública: está dada de alta fuera (GitHub…). Cambiarla de una vez
        # dejaría al servicio sin entrar; primero se enseña la pública nueva, como con cualquier proveedor.
        return "externa", ""
    if modo in ("interna", "externa", "postgres", "mysql"):
        return modo, ""
    if modo == "derivada":
        if f.get("herramienta"):
            return "derivada", ""
        return None, ("sin herramienta: el valor no es una cadena libre (es un hash o un par de claves). La "
                      "bóveda no lo genera; genéralo con su herramienta y guárdalo a mano")
    if modo == "no_rotar":
        return None, "rotarlo rompe algo por diseño. Sigue el procedimiento declarado"
    if modo == "manual":
        return None, "este secreto tiene un problema sin resolver: mira el aviso de rotación"
    return None, f"el modo «{modo}» no se rota desde la web"


# 0.16.2: ssh lee el fichero de la clave en cada conexión, y sshd su authorized_keys: no hay que reiniciar nada.
SIN_REINICIO = ("clave_ssh", "authorized_keys")
SSH_NO_REINICIA = ("No se ha reiniciado nada: ssh lee la clave en cada conexión. Si el servicio la guarda en memoria, reinícialo tú.")


def cts_desplegables(f: dict) -> list:
    """Los destinos de `f` que son programas que el desplegador sabe escribir: los CTs y, desde la 0.4, las máquinas
    con nombre que son el `ct` de algún programa. Un nodo o un host sin programa no se despliega."""
    programas = {str(d.get("ct")) for d in despliegues().values() if isinstance(d, dict)}
    salida = set()
    for d in f["destinos"]:
        if d.get("formato") in SIN_REINICIO:
            continue
        ct = d.get("ct")
        if isinstance(ct, int) and not isinstance(ct, bool):
            salida.add(ct)
        elif isinstance(ct, str) and ct in programas and S.MAQUINA.fullmatch(ct):
            salida.add(ct)
    return sorted(salida, key=str)


# Cambiar el valor (0.4): qué aviso lleva cada modo. El valor de estos vive también fuera de la bóveda.
AVISO_VALOR = {
    "postgres": "Este valor es la contraseña de un rol de base de datos. Cambiarlo aquí NO la cambia en el servidor: "
                "si no la has cambiado ya allí, usa «Rotar», que cambia las dos cosas.",
    "mysql": "Este valor es la contraseña de un usuario de MariaDB. Cambiarlo aquí NO la cambia en el servidor: "
             "si no la has cambiado ya allí, usa «Rotar», que cambia las dos cosas.",
    "derivada": "Este valor es un hash o un derivado. Pega el valor ya derivado, no la contraseña en claro.",
    "no_rotar": "Este secreto está marcado para no rotarse: cambiarlo puede romper algo por diseño. Sigue antes su "
                "procedimiento.",
}


def aplicar_valor_nuevo(nombre: str, p: S.Pendiente, clave: str, tipo: str) -> tuple:
    """El valor de `p` al vault, huellas, y despliegue en cada destino de `p.datos["cts"]`, con su operación en el
    diario. Lo usan la rotación externa y «Cambiar valor». -> (resultados, avisos, ok, escrito)."""
    resultados, avisos = [], []
    for ct in p.datos["cts"]:
        # Solo si se NEGARÍA: una máquina que no contesta ya sale en rojo en el ensayo, y cambiar el valor es a veces lo
        # urgente (el anterior ya está revocado).
        r = motor().previa(ct, clave, nombre)
        if r.rc == SE_PERDERIAN:
            raise Conflicto(f"No se ha cambiado nada, ni siquiera el vault: no se podría desplegar en {ct}. "
                            f"{r.texto.strip()[-400:]}")
    suyos, a_mano = en_su_fichero(nombre)
    op = ext("diario").abrir(tipo, nombre, [*(str(c) for c in p.datos["cts"]),
                                            *(f"{d.get('ct')}:{d.get('fichero', '')}" for _, d in suyos)], por())
    r = motor().poner(nombre, p.datos["seccion"], p.valor, clave)
    ok = r.ok
    resultados.append({"ct": "vault", "ok": r.ok, "texto": r.texto})
    if ok:
        ext("diario").paso(op, "vault", "escrito")
        tipo = (motor().mapa().get("services") or {}).get(nombre, {}).get("tipo")
        if tipo:
            # 0.7.3: una clave nueva tiene otra parte pública: el mapa la apunta para comprobar sus destinos.
            publica = CL.publica(tipo, bytes(p.valor).decode())
            motor().editar_mapa(lambda t: MT.marcar_campo(t, nombre, "publica", publica))
            ext("diario").paso(op, "publica", "apuntada")
        # 0.16.2: la fecha del último cambio, como al rotar una interna. Sin ella salía «por revisar» recién cambiada.
        hoy = datetime.date.today().isoformat()
        try:
            motor().editar_mapa(lambda t: MT.marcar_campo(t, nombre, "rotado", hoy))
        except MT.EdicionImposible as e:                # el valor ya está en el vault: por una fecha no se deja a medias
            avisos.append(f"La fecha del cambio no se ha apuntado en el mapa ({e}): ponla a mano en «rotado».")
        # Las huellas van ANTES de desplegar: el despliegue las lee tal como quedan.
        aviso = regenerar_huellas()
        avisos += [aviso] if aviso else []
        for i, d in suyos:
            if d["formato"] == "authorized_keys" and not ok:
                continue                                # alguna privada sigue siendo la de antes: su pública no se quita
            # Si uno falla se sigue con los demás: el valor de antes puede estar ya revocado.
            rr = motor().entregar_destino(nombre, i, clave)
            ext("diario").paso(op, f"{nombre}#{i}", "aplicado" if rr.ok else "fallo")
            resultados.append({"etiqueta": f"{d.get('ct')} · {d.get('fichero') or d['formato']}", "ct": d.get("ct"), "ok": rr.ok,
                               "texto": rr.texto})
            ok &= rr.ok
        if a_mano:
            avisos.append("ESCRÍBELO TÚ, la bóveda no llega ahí: " + ", ".join(
                f"{d.get('fichero') or d.get('var') or '—'} ({d.get('servicio') or d.get('ct')})" for d in a_mano) + ".")
        if any(d["formato"] == "clave_ssh" for _, d in suyos):
            avisos.append(SSH_NO_REINICIA)
        for ct in p.datos["cts"]:
            rr = motor().desplegar(ct, clave, de=nombre)        # 0.17.0: de esa máquina, solo los servicios que lo usan
            ext("diario").paso(op, str(ct), "aplicado" if rr.ok else "fallo")
            resultados.append({"ct": ct, "ok": rr.ok, "texto": rr.texto})
            ok &= rr.ok
            if not rr.ok:
                break
    if ok:
        ext("diario").cerrar(op, "completada")
    elif not resultados[0]["ok"]:
        ext("diario").cerrar(op, "fallo-vault")
    return resultados, avisos, ok, resultados[0]["ok"]


DEJA_DE_ENTRAR = " Hazlo ya: la base de datos no le deja abrir conexiones nuevas con ella."
LOS_DEMAS = " Hazlo ya: los demás ya usan el nuevo, y puede que no le dejen entrar."
ROTADO_NO_PASA = ("El valor nuevo está puesto, pero no pasa su prueba. Reinicia lo que falta y comprueba que todo funciona; si no, "
                  "pon otro valor.")


def los_reinicia_su_dueno(nombre: str) -> tuple:
    """0.16.1: los programas que usan el secreto y tienen «Nada (lo reinicio yo)», y si lo usa además alguno que no."""
    m = motor().mapa()
    desp = despliegues(m)
    ent = (m.get("services") or {}).get(nombre) or (m.get("infrastructure") or {}).get(nombre) or {}
    destinos = [d for d in ent.get("destinos") or [] if isinstance(d, dict)]
    suyos = [d for d in destinos if desp.get(str(d.get("servicio")), {}).get("reinicio") == "ninguno"
             and d.get("formato") not in SIN_REINICIO]
    return sorted({f"{d['servicio']} en {d['ct']}" for d in suyos}), len(suyos) < len(destinos)


def verificar_lo_nuevo(nombre: str) -> tuple:
    """Tras cambiar o rotar: ¿lo usan sus destinos? -> (ok, filas, avisos). No haber podido comparar nada no es un fallo
    (hay destinos sin lector, y tienen que poder rotarse), pero tampoco es «verificado»: se dice."""
    r, filas = motor().verificar(nombre, recien=True)
    if not r.ok and r.rc != SIN_COMPARAR:
        return False, filas, []
    suyos, otros = los_reinicia_su_dueno(nombre)
    if suyos:
        modo = ((motor().mapa().get("services") or {}).get(nombre) or {}).get("rotacion")
        return True, filas, [f"FALTA QUE REINICIES: {', '.join(suyos)}. El valor nuevo ya está en su sitio, pero hasta entonces sigue con el "
                             "anterior." + {"externa": " No lo revoques antes.", "postgres": DEJA_DE_ENTRAR, "mysql": DEJA_DE_ENTRAR}.get(
                                 modo, LOS_DEMAS if otros else "")]
    if r.ok:
        return True, filas, []
    return True, filas, ["SIN VERIFICAR: la bóveda no sabe leer ninguno de sus destinos, así que no se ha comparado "
                         "nada. Comprueba a mano que el servicio funciona con el valor nuevo."]


def _rol_de(f: dict) -> str:
    """El rol de base de datos: el del mapa o, si no lo dice, el mismo criterio que `rotar.py`."""
    if f["rol"]:
        return f["rol"]
    return f["nombre"].replace("pg_", "") if f["modo"] == "postgres" else f["nombre"].replace("_db", "")


def copias_vigentes(nombre: str) -> tuple:
    """-> (¿autoriza?, motivo). La búsqueda de copias no declaradas es el paso 2 de toda rotación: solo rc 0
    autoriza, y solo si se hizo con el mismo mapa, plantillas, vault y motor que tiene la rotación."""
    c = ext("copias").get(nombre)
    if not c:
        return False, "Antes de rotar, busca copias no declaradas («Buscar copias no declaradas»)."
    if ahora() - c["cuando"] > VIDA_COPIAS:
        return False, "La búsqueda de copias es de hace más de una hora: búscalas otra vez."
    if c["estado"] != motor().huella_estado():
        return False, ("El mapa, una plantilla, el vault o el motor cambiaron desde la búsqueda de copias: "
                       "búscalas otra vez.")
    if c["rc"] == 2:
        return False, "La búsqueda de copias quedó INCOMPLETA: algún CT o VM no respondió. Eso no autoriza a rotar."
    if c["rc"] == 1:
        return False, "Hay copias fuera del mapa: decláralas como destinos antes de rotar."
    if c["rc"] != 0:
        return False, "La búsqueda de copias falló: no autoriza a rotar."
    return True, ""


def _huella_del_valor_nuevo(op: str) -> str:
    """La huella del valor nuevo de una rotación, tal como la guardó el diario. Solo la usa la comprobación
    de `bd_marcar`: NUNCA se enseña (la copia se marca leyendo el valor en la base, no copiando esto)."""
    eventos = ext("diario").leer(10 ** 6)
    return next((e.get("huella") for e in eventos if e.get("op") == op and e.get("destino") == "vault"
                 and e.get("huella")), "") or ""


def _sin_huella(texto: str, conocidas=()) -> str:
    """La salida del motor puede llevar la huella del valor nuevo, y esta página enseña el formulario que la pide.
    Se tapa en la web: la huella que sigue a la palabra «huella», y cualquier huella conocida del diario. (El
    motor sigue escribiéndola; quitarla también allí es para la próxima versión.)"""
    t = re.sub(r"(huella\D{0,40}?)[0-9a-f]{10}\b", r"\1••••••••••", texto or "", flags=re.IGNORECASE)
    for h in conocidas:
        if h:
            t = t.replace(h, "••••••••••")
    return t


def copias_pendientes(nombre: str) -> list:
    """Las copias en bases de datos que una rotación de `nombre` dejó sin marcar. La rotación no se cierra
    hasta que una persona las marca: lee el valor nuevo en la base y escribe su huella. Aquí no sale la huella."""
    pasos = (motor().mapa().get("en_base_de_datos")) or {}
    out = []
    for op, o in ext("diario").abiertas().items():
        if o.get("tipo") != "rotar" or o.get("secreto") != nombre:
            continue
        con_huella = bool(_huella_del_valor_nuevo(op))
        for k, estado in o["hechos"].items():
            if k.startswith("bd:") and estado == "pendiente":
                bd = k[3:]
                out.append({"op": op, "bd": bd, "con_huella": con_huella,
                            "pasos": str((pasos.get(bd) or {}).get("pasos") or "")})
    return out


def copias_de_bd(nombre: str) -> list:
    """Las copias en bases de datos que declara el mapa para `nombre`: lo que la rotación va a dejar pendiente."""
    return [{"bd": k, "pasos": str((e or {}).get("pasos") or "")}
            for k, e in ((motor().mapa().get("en_base_de_datos")) or {}).items()
            if isinstance(e, dict) and e.get("secreto") == nombre]


def plan_de_destinos(f: dict) -> list:
    """Dónde se escribe, con el formato de cada destino (lo que la persona ve antes de confirmar)."""
    return [{"ct": d.get("ct"), "servicio": d.get("servicio") or d.get("fichero") or "—",
             "var": d.get("var") or d.get("clave") or "—", "formato": d.get("formato") or "env",
             "fichero": d.get("fichero") or ""} for d in f["destinos"]]


# ── Entregas de derivada: una contraseña en claro en /dev/shm no se queda hasta reiniciar ──────────
# Cada entrega es una operación «rotar-entrega» del diario, con su caducidad (tiempo de sesión). El barrido
# destruye (con el motor, que valida la ruta) las caducadas, o todas al bloquear, y cierra su operación.
TIPO_ENTREGA = "rotar-entrega"
RUTA_ENTREGA = re.compile(r"^/[^\0]+/boveda-[0-9a-f]{12}$")
BARRIDO_CADA = 5                                        # segundos mínimos entre dos barridos


def _registrar_entrega(nombre: str, ruta: str) -> str:
    """Abre la operación de una entrega. Su caducidad es el tiempo de sesión, contado desde ahora."""
    op = ext("diario").abrir(TIPO_ENTREGA, nombre, [ruta], por())
    ext("diario").paso(op, "caduca", str(int(ahora() + cfg().sesion_min * 60)))
    return op


def _cerrar_operacion(op: str, resultado: str) -> None:
    """Cierra la operación. Si el diario no deja cerrarla, queda abierta con el motivo: el rastro no se pierde."""
    if op not in ext("diario").abiertas():
        return
    try:
        ext("diario").cerrar(op, resultado)
    except Exception as e:                              # noqa: BLE001
        log.warning("no se pudo cerrar la operación %s", op)
        _anotar_barrido(op, f"no se pudo cerrar ({resultado}): {e.__class__.__name__}")


def _anotar_barrido(op: str, motivo: str) -> None:
    """Deja el motivo en la operación, una sola vez por motivo (el barrido corre en cada petición)."""
    try:
        o = ext("diario").abiertas().get(op)
        if o is None or o["hechos"].get("barrido") == motivo:
            return
        ext("diario").paso(op, "barrido", motivo)
    except Exception:                                   # noqa: BLE001
        log.warning("no se pudo anotar el motivo del barrido de %s", op)


def _cancelar_entrega(datos: dict, resultado: str = "cancelada") -> None:
    """Destruye la entrega de un ensayo pendiente (si la hay) y cierra su operación. Quita ruta y op del ensayo.
    La operación se cierra SOLO si el motor confirmó la destrucción: si no, queda abierta con el motivo y el
    barrido la reintenta (como en `barrer_entregas`)."""
    ruta, op = datos.pop("ruta", None), datos.pop("op", None)
    if ruta:
        try:
            r = motor().derivada_cancelar(ruta)
            if not r.ok:
                raise ErrorMotor(r.texto[:200] or "el motor no la destruyó")
        except Exception as e:                          # noqa: BLE001 - no debe tumbar la petición
            log.warning("no se pudo destruir una entrega de rotación pendiente")
            if op:
                _anotar_barrido(op, f"no cancelada: {e}")
            return
    if op:
        _cerrar_operacion(op, resultado)


def barrer_entregas(todas: bool = False) -> list:
    """Destruye las contraseñas entregadas que nadie aplicó ni canceló: las caducadas, o todas si `todas`.
    Solo toca las rutas que guarda el diario en sus operaciones de entrega: nada de comodines sobre /dev/shm."""
    barridas = []
    for op, o in ext("diario").abiertas().items():
        if o.get("tipo") != TIPO_ENTREGA:
            continue
        caduca = o["hechos"].get("caduca")
        if not todas and caduca is not None and ahora() < float(caduca):
            continue                                    # vigente: no se toca
        ruta = (o.get("destinos") or [""])[0]
        if not RUTA_ENTREGA.match(ruta):
            _anotar_barrido(op, "ruta fuera del patrón de entrega de la bóveda: no se toca")
            continue
        try:
            r = motor().derivada_cancelar(ruta)
            if not r.ok:
                raise ErrorMotor(r.texto[:200] or "el motor no la destruyó")
        except Exception as e:                          # noqa: BLE001
            _anotar_barrido(op, f"no cancelada: {e}")
            continue
        _cerrar_operacion(op, "bloqueada" if todas else "caducada")
        barridas.append(op)
    return barridas


def _barrido_seguro(todas: bool) -> None:
    try:
        barrer_entregas(todas=todas)
    except Exception:                                   # noqa: BLE001 - un fallo del barrido no tumba la web
        log.exception("barrido de entregas")


def _barrido_periodico() -> None:
    """En cada petición, con un límite de BARRIDO_CADA segundos: barata y sin tareas de fondo."""
    b = ext("barrido")
    if ahora() - b["ultimo"] < BARRIDO_CADA:
        return
    b["ultimo"] = ahora()
    _barrido_seguro(todas=False)


def _pagina_arranque(creada: bool = False, rescate: str = "", aviso: str = "", codigo: int = 200):
    """La página del asistente. El rescate va en ESTA respuesta y en ninguna otra: no-cache a rajatabla."""
    html = render_template("arranque.html", creada=creada, rescate=rescate, aviso=aviso)
    resp = current_app.make_response((html, codigo))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    g.pagina_arranque = True
    return resp


def pendiente_vigente(tipo: str) -> S.Pendiente:
    """Como `tomar_pendiente`, pero sin sacarlo de la sesión (los pasos intermedios lo siguen usando)."""
    p = g.sesion.pendientes.get(request.form.get("pendiente", ""))
    if p is None or p.tipo != tipo or ahora() - p.creada > VIDA_PENDIENTE:
        raise Conflicto("No hay un ensayo confirmable (caducó o ya se usó). Vuelve a ensayar.")
    return p


# ── Rutas ─────────────────────────────────────────────────────────────────────
def _registrar(app: Flask) -> None:
    from . import comparar as CMP

    @app.before_request
    def antes():
        g.t0 = time.monotonic()
        g.sesion = None
        if ext("instalando"):
            return INS.antes()                   # modo instalación: 403 sin cabecera, o solo /instalar
        if request.method == "POST":
            g.abiertas_antes = None
            try:
                g.abiertas_antes = set(ext("diario").abiertas())     # 0.9.0: para avisar si una queda a medias
            except Exception:                                         # noqa: BLE001
                log.exception("diario")
        if request.environ.get("boveda.canal") == "agentes":
            # El canal de agentes lo pone el envoltorio (boveda/canal_agentes.py) tras identificar el nodo.
            # Segunda barrera, en la propia app: el envoltorio solo mira el prefijo de la ruta cruda, y una
            # ruta como /api/agente/../desbloquear o %2e%2e pasa ese filtro. Aquí solo entra lo que enruta
            # a la API de agentes; cualquier otra cosa (incluida una ruta de personas con la marca puesta a
            # mano en el entorno) responde 404 antes de llegar a ninguna vista de personas.
            if request.blueprint != "api_agentes":
                abort(404)
            # Un nodo no tiene login de persona: su autenticación es el testigo, en boveda/api_agentes.py.
            g.quien = "agente:" + str(request.environ.get("boveda.nodo", ""))
            return None
        if request.endpoint == "destinos_web.alta_programa" and request.method == "GET":
            # 0.7.1: el programa de alta lo pide el propio destino con curl, sin entrar ni cookie: lo protege su código
            # de un solo uso (boveda/destinos_web.py) y no lleva ningún secreto.
            g.quien = "alta"
            return None
        g.rol = RO.ADMINISTRAR                        # sin usuarios propios no hay papeles: quien entra, administra
        if cfg().acceso == "clave":
            # 0.4: usuario y contraseña (o passkey). La sesión de la frase se ata a la de acceso (g.login_sesion).
            from .acceso_web import puerta
            respuesta = puerta()
            if respuesta is not None:
                return respuesta
            login = g.login_sesion
        else:
            permitidos = cfg().logins
            login = request.headers.get("Tailscale-User-Login", "").strip()
            if permitidos and login not in permitidos:
                # Respuesta fija, SIN plantilla: la plantilla de error calcula el estado del motor (venv, fuente,
                # git) y enseñaría el motivo a quien no tiene login. Un 403 de login no toca el motor.
                g.quien = login or "anónimo"
                return Response("Prohibido.\n", status=403, mimetype="text/plain",
                                headers={"Cache-Control": "no-store"})
            g.quien = login or "local"
        if request.endpoint == "static":
            return
        # Las pantallas de acceso van antes que el asistente: sin entrar no se llega a /arranque (puerta) y, si
        # /entrar también mandara a /arranque, el navegador daría vueltas entre las dos.
        if (ARR.pendiente(cfg()) and request.endpoint not in ("arranque", "arranque_post")
                and request.blueprint != "acceso"):
            return redirect(url_for("arranque"))          # sin bóveda, la única pantalla es el asistente
        _barrido_periodico()
        if request.path.startswith("/api/agente/"):
            # La API de agentes NO usa sesiones ni cookies: un testigo no es una persona.
            # Su autenticación está en boveda/api_agentes.py.
            g.sesion = None
            return
        anonimo = cfg().acceso == "clave" and not g.get("acceso")
        ses = ext("sesiones_anon") if anonimo else ext("sesiones")
        s = ses.obtener(request.cookies.get(COOKIE))
        if s is not None and s.login != login:
            s = None
        g.cookie_nueva = s is None
        g.sesion = s or ses.nueva(login)
        # 0.13.0: el papel, antes de llegar a ninguna vista. Sin sesión de acceso (g.rol None) solo se llega aquí a las pantallas de
        # entrar, que la puerta ya ha dejado pasar.
        if g.rol is not None and request.endpoint and not puede(RO.de_la_vista(request.endpoint)):
            if request.endpoint == "inicio":
                return redirect(url_for("proponer_web.inicio"))
            hace_falta = RO.de_la_vista(request.endpoint)
            auditar("papel-insuficiente", ruta=request.path[:200], papel=str(g.rol))
            return error(f"Esto lo hace quien puede «{RO.NOMBRE[hace_falta].lower()}» en la bóveda, y tu papel es "
                         f"«{RO.NOMBRE.get(g.rol, '?').lower()}». Lo cambia quien la administra, en Miembros.", 403)
        if request.method == "POST":
            if g.cookie_nueva or not S.csrf_valido(g.sesion, request.form.get("_csrf")):
                abort(403)
        # 0.7.5: preguntar cuánto queda (/sesion/estado) no es usarla: ni la alarga ni va al registro.
        solo_mira = request.endpoint == "sesion_estado"
        if g.sesion.desbloqueada(ahora()):
            if not solo_mira:                                      # 15 min SIN USO, con el tope de horas
                g.sesion.alargar(ahora(), cfg().sesion_min, cfg().sesion_max_horas)
        elif g.sesion.identidad is not None:
            g.sesion.bloquear()                                    # caducó: se borra ya
            auditar("sesion-caducada")
        if request.method == "GET" and not anonimo and not solo_mira:   # sin entrar no se audita cada GET
            auditar("acceso", ruta=request.path)

    def _publicar_solo(resp) -> None:
        """0.8.14 (A3, decisión D1): tras un POST que salió bien y dejó cambios de la bóveda, se guardan con un mensaje
        que escribe ella (nombres, nunca un valor) y, si hay copia remota, se suben. Si algo falla, los cambios se
        quedan y el botón «Publicar» de la cabecera lo dice: nada se pierde. No con una operación a medias en el diario
        (lo guardado sería un estado partido) ni con el cerrojo de otro."""
        from . import remoto as REM
        if (request.method != "POST" or resp.status_code >= 400 or not cfg().publicar_solo or cfg().instalacion
                or not g.get("eventos") or request.path.startswith("/guardar") or not desbloqueada()):
            return
        try:
            if solo_lectura_motivo() or motor().ocupado() \
                    or any(o.get("tipo") != TIPO_ENTREGA for o in ext("diario").abiertas().values()):
                return
            hay = bool(por_guardar(motor().cambios())[0])
            remoto = REM.url_actual(cfg(), cfg().datos) if cfg().datos else None
            if not hay and not (remoto and REM.por_subir(cfg(), cfg().datos)):
                return
            eventos = list(g.eventos)
            mensaje = mensaje_automatico(eventos)
            if hay and _mensaje_con_valor(mensaje):
                auditar("commit-rechazado", motivo="el mensaje automático llevaba un valor")
                return
            with motor().escritor(f"web publicar solo ({por()})"):
                ok = True
                if hay:
                    antes = motor().huella_estado()
                    r = motor().commit(mensaje)
                    ok = r.ok
                    _seguir_vigentes(antes)
                    auditar("commit", resultado="ok" if r.ok else "fallo", automatico=True)
                if ok and remoto:
                    r = motor().subir()
                    auditar("subir", resultado="ok" if r.ok else "fallo", automatico=True)
        except Exception:                                   # noqa: BLE001 - publicar no tumba lo ya hecho
            log.exception("publicar solo")

    def _avisar_a_medias() -> None:
        """0.9.0: una operación que se abrió en esta petición y no se cerró (se cortó un paso, un destino no
        contestó) sale por los canales de aviso."""
        antes = g.get("abiertas_antes")
        if antes is None:
            return
        try:
            for op, o in sorted(ext("diario").abiertas().items()):
                # Una entrega de derivada se queda abierta a propósito hasta que caduca (TIPO_ENTREGA): no avisa.
                if op not in antes and o.get("tipo") != TIPO_ENTREGA:
                    ext("avisos").avisar("a-medias", f"Quedó a medias una operación «{o.get('tipo', '?')}»"
                                         + (f" de {o['secreto']}" if o.get("secreto") else "")
                                         + f", de {g.get('quien') or '?'}. Reanúdala o márcala como resuelta en "
                                           "el Resumen.")
        except Exception:                                             # noqa: BLE001
            log.exception("avisar a medias")

    @app.after_request
    def despues(resp):
        _avisar_a_medias()
        _publicar_solo(resp)
        if g.get("sesion") is not None and (g.get("cookie_nueva") or g.get("cookie_rotada")):
            resp.set_cookie(COOKIE, g.sesion.sid, httponly=True, samesite="Strict", secure=cfg().cookie_segura,
                            path="/")
        if not g.get("pagina_arranque"):                       # el asistente pone la suya, más estricta
            resp.headers["Cache-Control"] = "no-store"
            resp.headers["Pragma"] = "no-cache"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Frame-Options"] = "DENY"
        # Log propio: método, ruta SIN query y código. Nunca cuerpos ni valores.
        log.info("%s %s %s %dms", request.method, request.path, resp.status_code,
                 int((time.monotonic() - g.get("t0", time.monotonic())) * 1000))
        return resp

    @app.context_processor
    def contexto():
        s = g.get("sesion")
        abierta = s is not None and s.desbloqueada(ahora())
        restante = int((s.expira - ahora()) // 60) if abierta else 0
        return {"csrf": s.csrf if s else "", "desbloqueada": desbloqueada(), "quien": g.get("quien", ""),
                "acceso_clave": cfg().acceso == "clave", "con_acceso": bool(g.get("acceso")),
                "rol": g.get("rol") or "", "puede": puede,                    # 0.13.0: boveda/roles.py
                "minutos": restante,
                # 0.7.5: lo que necesita el aviso de inactividad (base.html y static/sesion.js).
                "sesion_quedan": int(s.expira - ahora()) if abierta else 0,
                "sesion_tope": abierta and s.en_el_tope(cfg().sesion_max_horas),
                "sesion_min": cfg().sesion_min, "sesion_max_horas": cfg().sesion_max_horas, "sesion_aviso": min(SESION_AVISO, cfg().sesion_min * 30),
                # Instalando, aún no hay bóveda: el aviso de solo lectura («créala en Arranque») confunde. En su lugar,
                # base.html dice que se sigue en el asistente (0.4.2, visto en la primera instalación real).
                "instalando": cfg().instalacion,
                "solo_lectura": None if cfg().instalacion else solo_lectura_motivo(),
                # 0.5.5: sin bóveda, el aviso lleva a Arranque (antes lo nombraba sin enlace y el menú no lo tiene).
                "arranque_pendiente": not cfg().instalacion and ARR.pendiente(cfg()),
                # 0.7.2: las máquinas de boveda.yaml que van por el ssh del sistema (0.4) y aún no son un destino. La
                # 0.7 retira ese transporte: el aviso sale en todas las páginas, no solo en Destinos.
                "n_por_migrar": _cuantas_por_migrar() if desbloqueada() and not cfg().instalacion else 0,
                "avisos_rotos": _avisos_rotos(),
                # 0.8: el número de la campana y de «Operaciones» (barato: el diario y la caché de simulaciones).
                "n_avisos": n_avisos() if not cfg().instalacion and (cfg().acceso != "clave" or g.get("acceso")) else 0,
                # 0.8.3: «Guardar (N)» / «Subir (N)» en la cabecera; solo con la sesión abierta (la página lo pide).
                "pendiente": pendiente_guardar() if desbloqueada() and not cfg().instalacion else {"sin_guardar": 0, "sin_subir": 0},
                # 0.8.14 (I2): el candado de la cabecera, solo mientras alguien tiene el cerrojo; y lo que bloquea
                # «Aplicar» (el cerrojo o una operación a medias).
                **_cerrojo(),
                # A11: el «Desbloquear» de la cabecera vuelve aquí (solo la ruta: el texto de la consulta no se refleja)
                "aqui": request.path if request.method == "GET" and SIGUIENTE_BUENO.fullmatch(request.path) else "",
                "publicar_solo": cfg().publicar_solo,                  # A3: la cabecera y Publicar lo dicen
                "version_boveda": VERSION}

    def _cerrojo() -> dict:
        if cfg().instalacion or (cfg().acceso == "clave" and not g.get("acceso")):
            return {"cerrojo": None, "bloqueo_aplicar": None}
        try:
            quien = motor().ocupado()
        except Exception:                                      # noqa: BLE001
            quien = None
        try:
            medias = len(ext("diario").abiertas())
        except Exception:                                      # noqa: BLE001
            medias = 0
        bloqueo = (f"Hay una operación en curso ({quien}): espera a que termine." if quien else
                   f"Hay {medias} operación(es) a medias: reanúdala o márcala como resuelta en el Resumen."
                   if medias else None)
        return {"cerrojo": quien, "bloqueo_aplicar": bloqueo}

    def _avisos_rotos() -> str:
        av = app.extensions["boveda"].get("avisos")
        return av.problema() if av is not None and not cfg().instalacion and desbloqueada() else ""

    def _cuantas_por_migrar() -> int:
        from . import destinos as DS
        from . import destinos_web as DW
        try:
            return len(DW._por_migrar(DS.cargar_seguro(cfg().estado)))
        except Exception:                                      # noqa: BLE001 - un aviso no tumba ninguna página
            return 0

    @app.errorhandler(403)
    def e403(_):
        return error("Prohibido.", 403)

    @app.errorhandler(404)
    def e404(_):
        if request.path.startswith("/api/agente/"):
            return jsonify({"error": "no existe"}), 404
        return error("No existe.", 404)

    @app.errorhandler(405)
    def e405(_):
        if request.path.startswith("/api/agente/"):
            return jsonify({"error": "método no permitido"}), 405
        return error("Método no permitido.", 405)

    @app.errorhandler(Conflicto)
    def e_conflicto(e):
        return error(str(e), 409)

    @app.errorhandler(MotorDesanclado)
    def e_desanclado(e):
        return error(f"Solo lectura hasta que revises la versión o los datos (se hace al desbloquear): {e}.", 409)

    @app.errorhandler(Ocupado)
    def e_ocupado(e):
        return error(str(e), 409)

    @app.errorhandler(CambiadoPorOtro)
    def e_cambiado(e):
        return error(f"{e}. Recarga y vuelve a intentarlo.", 409)

    @app.errorhandler(S.EntradaInvalida)
    def e_entrada(e):
        return error(str(e), 400)

    @app.errorhandler(MT.EdicionImposible)
    def e_edicion(e):
        return error(f"No se puede editar: {e}", 400)

    @app.errorhandler(ErrorMotor)
    def e_motor(e):
        return error(f"El motor falló: {e}", 500)

    # ── Sin desbloquear ──────────────────────────────────────────────────────
    @app.get("/")
    def inicio():
        """0.8.14 (I2): el Resumen absorbe Operaciones (y lo que hacía Diagnóstico): las cuatro cifras, cada una con
        cuántas hay que actuar y cuántas revisar, y debajo todo lo pendiente con su botón (boveda/pendiente.py)."""
        from . import novedades as NOV
        from . import pendiente as PEN
        from . import vistas_web as VW
        if desbloqueada():
            NOV.buscar_si_toca(current_app._get_current_object())       # 0.10.0: sin esperar; saldrá en la siguiente
        a = arbol()
        lista = secretos()
        todo = PEN.calcular(a, completo=True)
        nv = PEN.niveles(a, todo)
        hoy = datetime.date.fromtimestamp(ahora())
        servicios = sorted({p["svc"] for m in a["maquinas"].values() for p in m["programas"]})
        claves = [s for s in lista if s["tipo"] in VW.TIPOS_CLAVE]
        cifras = [
            ("infraestructura", "azul", "servidor", "Equipos",
             PEN.cuentas(a["maquinas"], lambda k: nv.get(f"maq:{k}", "ok"))),
            ("lista_programas", "verde", "rejilla", "Servicios",
             PEN.cuentas(servicios, lambda s: nv.get(f"svc:{s}", "ok"))),
            ("lista_secretos", "violeta", "llave", "Secretos", PEN.cuentas(lista, lambda s: PEN.nivel_secreto(s, hoy))),
            ("vistas_web.claves_ssh", "naranja", "ssh", "Claves SSH", VW.cifra_claves(claves, hoy)),
        ]
        # 0.8.14 (A4): «Poner al día» arriba cuando hay más de una cosa que la bóveda puede hacer sola.
        solas = {x["clave"] for x in todo} & {"aceptar", "huellas", "sin_comparar", "comparacion_rara"}
        return render_template("inicio.html", arbol=a, pendientes=PEN.visibles(todo), cifras=cifras,
                               comparado=CMP.resumen(todo), ocupado=motor().ocupado(),
                               al_dia=len(solas) > 1, novedades={**NOV.ver(), **NOV.ultima()})

    @app.post("/novedades")
    @requiere_desbloqueo
    def buscar_novedades():
        """0.10.0: el botón del Resumen. Solo mira (versiones y repositorio de datos): no instala ni trae."""
        from . import novedades as NOV
        d = NOV.buscar_ahora()
        auditar("buscar-novedades", resultado="fallo" if d["problema_version"] or d["problema_repositorio"] else "ok")
        return redirect(url_for("inicio") + "#novedades")

    @app.get("/infraestructura")
    def infraestructura():
        """0.8.14 (I2): absorbe Nodos y Destinos. Una lista por nodo (con sus acciones en la cabecera) y el grupo «SSH
        directo», con las pestañas de estado; o el mapa nodo → máquina → servicio, coloreado por lo pendiente, con el
        detalle de la caja marcada (`sel`)."""
        from . import nodos_web as NW
        from . import pendiente as PEN
        from . import vistas_web as VW
        if desbloqueada() and not solo_lectura_motivo():
            NW.refrescar_viejos()                        # 0.8.14 (A7): la lista de CT y VM, si tiene más de un día
        a = arbol()
        todo = PEN.calcular(a)
        nv = PEN.niveles(a, todo)
        nivel = PEN.estado_valido(request.args.get("nivel", ""))
        vista = "mapa" if request.args.get("vista") == "mapa" else "lista"
        sel = request.args.get("sel", "")[:120]
        cuentas = PEN.cuentas(a["maquinas"], lambda k: nv.get(f"maq:{k}", "ok"))
        visibles = {k for k in a["maquinas"] if not nivel or nv.get(f"maq:{k}", "ok") == nivel}
        detalle = VW.detalle_caja(a, sel, nv, todo) if vista == "mapa" and sel else None
        mapa = VW.mapa_infra(a, nv, sel) if vista == "mapa" else None
        try:
            e = motor().entornos() or {}
        except Exception:                                   # noqa: BLE001
            e = {}
        enteros = {k: len(v) for k, v in (e.get("por_maquina") or {}).items()}
        return render_template("infraestructura.html", arbol=a, nv=nv, nivel=nivel, vista=vista, cuentas=cuentas,
                               visibles=visibles, mapa=mapa, detalle=detalle, sel=sel, comparado=CMP.resumen(todo),
                               estados=CMP.etiquetas(a), hay_servicios=any(m["programas"] for m in a["maquinas"].values()),
                               enteros=enteros, enteros_sueltos=len(e.get("rutas") or []))

    @app.get("/conectar")
    def conectar():
        """0.8.14 (I2): un solo «Conectar equipo». Pregunta qué conectar y lleva al alta que toca, que sigue siendo
        una página (hay que pegar una orden en otra consola y esperar)."""
        return render_template("conectar.html", migas=[("Infraestructura", url_for("infraestructura"))])

    @app.get("/maquinas/<destino>")
    def maquina(destino):
        """Una máquina (CT, VM o máquina con nombre) y sus programas: aquí se entrega todo lo de la máquina."""
        if not (INF.GUEST.fullmatch(destino) or S.MAQUINA.fullmatch(destino)):
            abort(404)
        a = arbol()
        m = a["maquinas"].get(destino)
        if m is None:
            abort(404)
        return _pagina_maquina(destino, m)

    def _secretos_de(destino: str, cosas: list) -> list:
        """Los secretos que van a una máquina, cada uno con dónde se usa y cómo está (según lo último que se comparó)."""
        mal = {}
        visto = ext("verificacion").lugar(destino)
        comparados = {b.get("servicio") for b in CMP.ultimo(ext("ensayos").leer().get(destino) or {}, visto).get("bloques", [])}
        for x in cosas:
            if x["tipo"] == "maquina":
                mal[x["secreto"]] = ("cambió en la máquina", "ojo")
            elif x["tipo"] == "fichero":
                mal[x["secreto"]] = ("falta su fichero" if x["falta"] else "su fichero tiene otro valor", "mal")
            else:
                texto = {"aplicar": "sin aplicar", "reiniciar": "falta reiniciar"}.get(x["tipo"])
                for v in x["vars"] if texto else ():
                    mal.setdefault((x["svc"], v), (texto, "ojo"))
        filas = {}
        for f in visto.get("filas") or []:
            filas[str(f.get("var"))] = ESTADO_DESTINO.get(f.get("estado"))
        out = []
        for s in secretos():
            ds = [d for d in s["destinos"] if str(d.get("ct")) == destino]
            if not ds:
                continue
            est = mal.get(s["nombre"]) or next((mal[k] for d in ds if (k := (d.get("servicio"), d.get("var"))) in mal), None)
            if est is None and all(d.get("formato") for d in ds):
                est = filas.get(s["nombre"]) or filas.get(str(ds[0].get("var") or ds[0].get("clave") or ds[0]["formato"])) or ("sin comparar", "")
            if est is None:
                est = ("igual", "ok") if any(d.get("servicio") in comparados for d in ds) else ("sin comparar", "")
            if not s["en_vault"]:
                est = ("falta en la bóveda", "mal")
            out.append({"nombre": s["nombre"], "est": est,
                        "donde": sorted({str(d.get("servicio") or d.get("fichero") or "—") for d in ds})})
        return sorted(out, key=lambda x: (x["est"][1] in ("ok", ""), x["nombre"]))

    def _pagina_maquina(destino, m, codigo=200, **extra):
        """0.17.0: la ficha por apartados (`ver`): servicios, secretos y acceso. Arriba, su estado y lo que hay que decidir."""
        usados = {d["env"] for d in despliegues().values() if str(d["ct"]) == destino}
        enteros = enteros_de(destino)
        abre = False
        if enteros and desbloqueada():
            e = motor().entornos() or {}
            abre = bool(_publicas_de(g.sesion.clave()) & set(e.get("destinatarios", [])))
        from . import pendiente as PEN
        try:
            # Lo de comparar ya sale arriba, con sus botones: aquí, lo demás que esté pendiente en esta máquina.
            pend = [x for x in PEN.visibles(PEN.calcular(arbol())) if x.get("en") == f"maq:{destino}" and x["clave"] != "diferencias"]
        except Exception:                                   # noqa: BLE001 - la ficha no se cae por lo pendiente
            log.exception("pendiente de la máquina")
            pend = []
        buscado = "encontrados" in extra
        anadir = request.args.get("anadir") == "1"              # 0.18.0: se viene de «Nuevo servicio», que empieza por la máquina
        if not buscado and desbloqueada():
            # 0.8.14 (A8): lo que vio Explorar la última vez, con su fecha: no hay que repetirlo para verlo.
            guardado = ext("exploraciones").leer().get(destino) or {}
            datos = guardado.get("bloques") if isinstance(guardado.get("bloques"), dict) else None
            if datos is not None:
                extra.update(encontrados=datos.get("encontrados") or [], compose=datos.get("compose") or [],
                             systemd=datos.get("systemd") or [], avisos_exploracion=datos.get("avisos") or [],
                             explorado=guardado.get("cuando"))
        from . import niveles as NV
        nivel = NV.nivel(cfg().estado, destino)                 # 0.9.1: el que dijo la máquina la última vez
        sin_canal = nivel == "root" and not _hay_canal()
        from . import quien_entra as QE
        from . import vistas_web as VW
        claves_cuando, lugares = QE.cargar(cfg().estado)
        claves_maquina = lugares.get(destino) if claves_cuando else None        # 0.9.1: lo último que dijo
        entran_aqui = VW.que_entran_en(destino) if claves_maquina else []
        hecho = HECHOS.pop(g.sesion.sid, None) if desbloqueada() else None
        est = CMP.estado(destino)
        return render_template("maquina.html", m=m, hecho=hecho, ESTADOS=INF.ESTADOS, usados=usados, est=est, frase=CMP.frase,
                               ver=apartado(("servicios", "secretos", "acceso")), secretos=_secretos_de(destino, est["cosas"]),
                               de_svc=CMP.por_servicio(est["cosas"]), buscado=buscado or anadir,
                               migas=migas_de(destino)[:-1], enteros=enteros,
                               enteros_abre=abre, pendientes=pend, nivel=nivel,
                               nivel_que=NV.QUE_PUEDE, sin_canal=sin_canal, claves_maquina=claves_maquina,
                               claves_cuando=claves_cuando, entran_aqui=entran_aqui,
                               orden_nivel=lambda n: NV.orden_consola("local" if m["tipo"] == "Destino" else destino, n),
                               **extra), codigo

    def _ruta_buena(r: str) -> bool:
        try:
            return S.validar_ruta(r) == r
        except S.EntradaInvalida:
            return False

    @app.post("/maquinas/<destino>/explorar")
    @app.post("/maquinas/<destino>/buscar")
    @requiere_desbloqueo
    def maquina_buscar(destino):
        """0.5: los ficheros con aspecto de secretos de un CT o VM, por la orden forzada de su nodo: rutas, tamaño y
        fecha; nunca contenidos. 0.7.2, «Explorar»: también en un destino, con sus servicios (compose y systemd) y los
        NOMBRES de las variables de cada .env (el motor los saca; los valores no salen de él)."""
        if not (INF.GUEST.fullmatch(destino) or S.MAQUINA.fullmatch(destino)):
            abort(404)
        m = arbol()["maquinas"].get(destino)
        if m is None or not (m.get("nodo") and INF.GUEST.fullmatch(destino) or m["tipo"] == "Destino"):
            abort(404)
        r = motor().nodo("explorar", m["nodo"], guest=destino) if m.get("nodo") else motor().nodo("explorar", destino)
        auditar("explorar", ct=destino, resultado="ok" if r.ok else "fallo")
        if not r.ok:
            return _pagina_maquina(destino, m, 502, fallo_busqueda=r.texto)
        try:
            d = json.loads(r.texto.strip().splitlines()[-1])
            crudo = d.get("ficheros") or []
            servicios = d.get("servicios") or {}
            avisos = [a for a in d.get("avisos") or [] if isinstance(a, str)][:5]
        except (ValueError, IndexError, AttributeError):
            return _pagina_maquina(destino, m, 502, fallo_busqueda="no devolvió una lista válida")
        # 0.5.2: las copias que deja la propia bóveda al entregar (RUTA.bak-AAAAMMDD-HHMMSS) no se ofrecen para adoptar.
        encontrados = []
        for f in crudo:
            if not (isinstance(f, list) and len(f) in (3, 4) and isinstance(f[0], str) and _ruta_buena(f[0])
                    and not COPIA_BOVEDA.search(f[0])
                    and re.fullmatch(r"[0-9]{1,12}", str(f[1])) and re.fullmatch(r"[0-9]{1,12}", str(f[2]))):
                continue
            nombres = f[3] if len(f) == 4 and isinstance(f[3], list) else None
            nombres = [n for n in nombres if isinstance(n, str) and S.VARIABLE_ENV.fullmatch(n)][:300] \
                if nombres is not None else None
            encontrados.append({"ruta": f[0], "tam": int(f[1]), "cuando": int(f[2]), "variables": nombres,
                                "secretas": [n for n in nombres or [] if S.parece_secreto(n)]})
            if len(encontrados) >= 500:
                break
        compose = [c for c in servicios.get("compose") or [] if isinstance(c, dict)
                   and isinstance(c.get("proyecto"), str) and isinstance(c.get("dir"), str) and _ruta_buena(c["dir"])][:200]
        systemd = [u for u in servicios.get("systemd") or [] if isinstance(u, str) and S.UNIDAD_WEB.fullmatch(u)][:200]
        ext("exploraciones").guardar(destino, {"encontrados": encontrados, "compose": compose, "systemd": systemd,
                                                "avisos": avisos})
        return _pagina_maquina(destino, m, encontrados=encontrados, compose=compose, systemd=systemd,
                               avisos_exploracion=avisos, explorado=ext("exploraciones").leer()[destino]["cuando"])

    # ── 0.7.2: importar un .env que ya existe ────────────────────────────────
    def _importable(destino: str, ruta: str):
        """La máquina y la ruta de una importación, o 404/EntradaInvalida. Solo lo que se puede explorar: un guest de
        un nodo conectado o un destino; y un fichero que no sea ya de un programa."""
        if not (INF.GUEST.fullmatch(destino) or S.MAQUINA.fullmatch(destino)):
            abort(404)
        m = arbol()["maquinas"].get(destino)
        if m is None or not (m.get("nodo") and INF.GUEST.fullmatch(destino) or m["tipo"] == "Destino"):
            abort(404)
        ruta = S.validar_ruta((ruta or "").strip())
        if ruta in {d["env"] for d in despliegues().values() if str(d["ct"]) == destino}:
            raise S.EntradaInvalida(f"{ruta} ya es de un programa de {m['texto']}: está gestionado.")
        return m, ruta

    def _servicio_propuesto(ruta: str) -> str:
        """De `/srv/mi-app/.env`, «mi-app» (sin lo que no vale en un nombre de programa)."""
        # 0.15.0: de /kubernetes/tienda/api-env, «api-env».
        partes = [p for p in (ruta if ruta.startswith(DESP.RAIZ_KUBERNETES) else ruta.rsplit("/", 1)[0]).split("/") if p]
        base = re.sub(r"[^a-z0-9-]+", "-", (partes[-1] if partes else "app").lower()).strip("-")
        return base[:40] or "app"

    @app.get("/maquinas/<destino>/importar")
    @requiere_desbloqueo
    def importar_env(destino):
        m, ruta = _importable(destino, request.args.get("ruta", ""))
        r, info = motor().importar_env(destino, ruta)
        if not info["ok"]:
            return error(f"No se pudo leer {ruta} en {m['texto']}: {info['motivo']}", 502)
        svc = request.args.get("servicio", "").strip() or _servicio_propuesto(ruta)
        svc = svc if S.SERVICIO_OK.match(svc) and len(svc) <= 64 else _servicio_propuesto(ruta)
        if not request.args.get("servicio") and motor().plantilla(svc) is not None:
            # 0.8.7: varios ficheros de una carpeta (backend.env, secretos.env…) no proponen el mismo nombre.
            fichero = re.sub(r"[^a-z0-9-]+", "-", ruta.rsplit("/", 1)[-1].removesuffix(".env").lower()).strip("-")
            if fichero:
                svc = f"{svc}-{fichero}"[:64]
        variables = info["variables"]
        en_kubernetes = ruta.startswith(DESP.RAIZ_KUBERNETES)
        propuestos = nombres_propuestos(svc, [v["nombre"] for v in variables if v["gestionable"]],
                                        _nombres_de_secretos(motor().mapa()))
        for v in variables:
            # 0.15.0: lo que está en un Secret se da por secreto; de un .env, lo que lo parece.
            v["secreta"] = v["gestionable"] and (en_kubernetes or S.parece_secreto(v["nombre"]))
            v["propuesto"] = propuestos.get(v["nombre"], "")
        return render_template("importar.html", m=m, ruta=ruta, svc=svc, variables=variables, modos=MODOS_IMPORTAR,
                               reinicios=REINICIOS_WEB, migas=migas_de(destino), en_kubernetes=en_kubernetes)

    @app.post("/maquinas/<destino>/importar")
    @requiere_desbloqueo
    @escritura()
    def importar_env_post(destino):
        """0.7.2: el servicio, su plantilla y sus secretos de un .env que ya funciona, sin enseñar un valor. La
        plantilla es el propio fichero con las variables marcadas como secreto cambiadas por ${SECRET:x}; lo demás
        (configuración) se queda tal cual. Los valores se capturan con la huella que se calculó al leerlo: si cambian
        en medio, no se guarda nada. Nada se escribe en la máquina: lo siguiente es ver la entrega."""
        m, ruta = _importable(destino, request.form.get("ruta", ""))
        svc = S.validar_servicio(request.form.get("servicio"))
        if motor().plantilla(svc) is not None:
            raise S.EntradaInvalida(f"Ya hay un programa {svc}: elige otro nombre.")
        reinicio = request.form.get("reinicio", "")
        if reinicio not in REINICIOS_WEB:
            raise S.EntradaInvalida("Elige qué reiniciar después de escribir el .env.")
        reinicio = reinicio_de(ruta, reinicio)
        unidad = S.validar_unidad(request.form.get("unidad"))
        if reinicio == "ninguno" and unidad:
            raise S.EntradaInvalida("Sin reinicio no hace falta unidad: déjala vacía.")
        _, leido = motor().importar_env(destino, ruta)
        if not leido["ok"]:
            raise Conflicto(f"No se pudo leer {ruta}: {leido['motivo']}")
        # Lo que se decide es lo que se vio: si el fichero cambió entre la página y el botón, una variable nueva entraba
        # como configuración, en claro, sin que nadie la mirase (auditoría 2026-12).
        if sorted(request.form.get("vistas", "").split(",")) != sorted(v["nombre"] for v in leido["variables"]):
            raise Conflicto(f"Las variables de {ruta} no son las que viste: vuelve a abrir la página de importar.")
        mapa = motor().mapa()
        ocupados = _nombres_de_secretos(mapa)
        secretos, modos = {}, {}
        for v in leido["variables"]:
            if request.form.get(f"accion_{v['nombre']}", "configuracion") != "secreto":
                if not v["gestionable"] and v["motivo"] != "está vacía" and S.parece_secreto(v["nombre"]):
                    raise S.EntradaInvalida(f"{v['nombre']} parece un secreto y no se puede guardar como tal: "
                                            f"{v['motivo']}. Tal cual, su valor quedaría en claro en la plantilla. "
                                            "Arregla esa línea en la máquina y vuelve a importar.")
                continue
            if not v["gestionable"]:
                raise S.EntradaInvalida(f"{v['nombre']} no se puede guardar como secreto: {v['motivo']}.")
            nombre = S.validar_nombre(request.form.get(f"nombre_{v['nombre']}", ""))
            if nombre in secretos.values():
                raise S.EntradaInvalida(f"Dos variables darían el secreto «{nombre}»: cambia uno.")
            if MT.seccion_de(mapa, nombre) or nombre in ocupados:
                raise S.EntradaInvalida(f"Ya hay un secreto «{nombre}»: elige otro nombre para {v['nombre']}.")
            modo = request.form.get(f"modo_{v['nombre']}", "externa")
            if modo not in MODOS_IMPORTAR:
                raise S.EntradaInvalida("Modo desconocido.")
            secretos[v["nombre"]], modos[v["nombre"]] = nombre, modo
        if not secretos:
            raise S.EntradaInvalida("Marca al menos una variable como secreto: si no hay ninguna, no hace falta "
                                    "importar el fichero.")
        _, info = motor().importar_env(destino, ruta, secretos)
        if not info["ok"]:
            raise Conflicto(f"No se pudo preparar la importación: {info['motivo']}")
        if info["raras"]:
            raise S.EntradaInvalida("Hay líneas que no tienen la forma VARIABLE=valor y su contenido quedaría en claro en "
                                    f"la plantilla: línea(s) {', '.join(map(str, info['raras']))} de {ruta}. "
                                    "Arréglalas en la máquina y vuelve a importar.")
        for linea in info["plantilla"].split("\n"):
            if "=" in linea and "${SECRET:" not in linea and coincidencias_con_vault(linea.split("=", 1)[1]):
                raise S.EntradaInvalida(f"{linea.split('=', 1)[0]} tiene un valor que ya es un secreto de la bóveda: "
                                        "márcala como secreto, no como configuración.")
        ctv = int(destino) if destino.isdigit() else destino
        entrada = {"ct": ctv, "env": ruta, **({"unidad": unidad} if unidad else {}),
                   **({"reinicio": reinicio} if reinicio != "compose" else {})}
        entrada = _exigir_programa_cabe(mapa, svc, entrada)
        antes_mapa = motor().mapa_texto()
        with motor().escritor(f"web importar {svc} en {destino} ({por()})"):
            op = ext("diario").abrir("importar", svc, [destino], por())
            try:
                motor().editar_mapa(lambda t: MT.anadir_despliegue(t, svc, entrada))
                motor().editar_plantilla(svc, lambda t: info["plantilla"], crear=True)
                for var, nombre in secretos.items():
                    e = {"rotacion": modos[var], "creado": datetime.date.today().isoformat(),
                         "origen": {"ct": ctv, "clave": var, "huella": info["huellas"][var]},
                         "captura": [destino, "env_key", ruta, var, "services"],
                         "destinos": [{"ct": ctv, "servicio": svc, "var": var}]}
                    motor().editar_mapa(lambda t, n=nombre, e=e: MT.anadir_entrada(t, "services", n, e))
                r = motor().capturar(destino, g.sesion.clave())
                if not r.ok or "No se escribe nada" in r.texto:
                    raise Conflicto(f"La captura falló; no se ha guardado nada. {r.texto[-400:]}")
            except Exception:
                motor().editar_mapa(lambda t: antes_mapa)
                motor().borrar_plantilla(svc)
                ext("diario").cerrar(op, "fallida-deshecha")
                raise
            aviso = regenerar_huellas()
            ext("diario").cerrar(op, "completada")
        auditar("importar", ct=destino, servicio=svc, secretos=sorted(secretos.values()),
                configuracion=len(leido["variables"]) - len(secretos))
        texto = (f"{svc} importado: {len(secretos)} secreto(s) guardados sin enseñarlos; el resto del fichero es su "
                 "plantilla. Nada ha cambiado en la máquina. Esto es lo que escribiría una entrega: debería ser lo "
                 "que ya hay (sin los comentarios).")
        if aviso:
            texto += " " + aviso
        if solo_lectura_motivo():
            return redirect(url_for("ver_programa", svc=svc))
        return _pagina_ensayo(ctv, texto, svc)

    @app.get("/salud")
    def salud():
        m = motor()
        e = m.estado_motor()
        huellas = coherencia = estado = None
        if not solo_lectura_motivo():
            try:
                _, huellas = m.huellas_comprobar()
                _, coherencia = m.coherencia(g.sesion.clave() if desbloqueada() else None)
                _, estado = m.estado_cli()
            except ErrorMotor as ex:
                coherencia = {"ok": False, "lineas": [], "fallos": [str(ex)], "avisos": []}
        deriva, sin_simular = [], []
        try:
            vigentes = {(str(e["ct"]), n) for n, e in despliegues().items()}
        except Exception:                               # noqa: BLE001 - un mapa roto no tumba Diagnóstico
            vigentes = None
        ensayos = ext("ensayos").leer()
        for ct, d in sorted(ensayos.items()):
            for b in d.get("bloques", []):
                # 0.8.8: el ensayo de un programa que ya no está en el registro (retirado, o de una prueba) no es
                # deriva de nada: antes seguía saliendo, y contaba como pendiente si no se había entregado.
                if vigentes is not None and (str(ct), b.get("servicio")) not in vigentes:
                    continue
                deriva.append({"ct": ct, "cuando": d.get("cuando"), "entregado": d.get("entregado"), **b})
        if vigentes is not None:
            # 0.8.8: un programa que nunca se ha simulado no se sabe si está alineado con su CT.
            simulados = {(str(b["ct"]), b.get("servicio")) for b in deriva}
            sin_simular = sorted(vigentes - simulados, key=lambda x: (len(x[0]), x[0], x[1]))
        parche = m.diff_motor() if not e.anclado else ""
        try:
            n_sobrantes = len(sobrantes())
        except Exception:                               # noqa: BLE001 - un mapa roto no tumba Diagnóstico
            n_sobrantes = 0
        return render_template("salud.html", motor=e, parche=parche, huellas=huellas, coherencia=coherencia,
                               estado=estado, n_sobrantes=n_sobrantes, sin_simular=sin_simular,
                               deriva=deriva, abiertas=ext("diario").abiertas(), ocupado=m.ocupado(),
                               verificacion=ext("verificacion").get("todo"))

    @app.get("/aceptar")
    def aceptar():
        """0.8.14 (I2): aceptar una versión o unos datos que no escribió esta bóveda tiene su página (antes, dentro de
        Diagnóstico): es la pantalla que más hay que leer antes de decidir, así que no va en una hoja."""
        m = motor()
        e = m.estado_motor()
        return render_template("aceptar.html", motor=e, parche=m.diff_motor() if not e.anclado else "",
                               migas=[("Resumen", url_for("inicio"))])

    # ── 0.8.14 (A4): «Poner al día» en un solo trabajo ──────────────────────
    # Tras traer datos, aceptar o instalar una versión: aceptar (con la frase, una vez), regenerar las huellas,
    # comprobar la coherencia, comparar todas las máquinas y actualizar el inventario de los nodos. Se para en el primer
    # paso que falla y dice cuál; lo que encuentra (una diferencia) no es un fallo.
    PASOS_AL_DIA = (("aceptar", "Aceptar la versión y los datos"), ("huellas", "Regenerar las huellas"),
                    ("coherencia", "Comprobar la coherencia"), ("comparar", "Comparar todas las máquinas"),
                    ("nodos", "Actualizar la lista de CT y VM de los nodos"))

    def _pasos_al_dia() -> list:
        from . import nodos_conexion as NC
        try:
            hay_nodos = bool(NC.cargar(cfg().estado))
        except NC.ErrorNodos:
            hay_nodos = False
        anclado = motor().estado_motor().anclado
        return [{"clave": k, "texto": t, "estado": "por_hacer", "detalle": ""} for k, t in PASOS_AL_DIA
                if (k != "aceptar" or not anclado) and (k != "nodos" or hay_nodos)]

    @app.get("/poner-al-dia")
    @requiere_desbloqueo
    def poner_al_dia():
        return render_template("poner_al_dia.html", pasos=_pasos_al_dia(), motor=motor().estado_motor(),
                               migas=[("Resumen", url_for("inicio"))])

    @app.post("/poner-al-dia")
    @requiere_desbloqueo
    def poner_al_dia_post():
        from . import nodos_web as NW
        pasos = _pasos_al_dia()
        e = motor().estado_motor()

        def hacer(p) -> tuple:
            k = p["clave"]
            if k == "aceptar":
                ident, resp = comprobar_frase()
                if resp:
                    return False, "No se pudo comprobar la frase."
                if ident is None:
                    auditar("aceptar-motor-fallido")
                    return False, "Frase incorrecta."
                S.borrar(ident)
                try:
                    nuevo = motor().aceptar_motor(request.form.get("head", ""), request.form.get("datos", ""))
                except (CambiadoPorOtro, ErrorMotor, OSError) as err:
                    auditar("aceptar-motor-fallido", motivo=str(err)[:200])
                    return False, f"Cambió desde que lo revisaste: vuelve a revisarlo. {str(err)[:200]}"
                auditar("aceptar-motor", antes=e.ancla, ahora=nuevo)
                return True, ""
            motivo = solo_lectura_motivo()
            if motivo:
                return False, f"Solo lectura: {motivo}."
            if k == "huellas":
                ocupado = motor().ocupado()
                if ocupado:
                    return False, f"La bóveda está ocupada ({ocupado})."
                if any(o.get("tipo") != TIPO_ENTREGA for o in ext("diario").abiertas().values()):
                    return False, "Hay una operación a medias en el diario: resuélvela en el Resumen."
                with motor().escritor(f"web poner al día ({por()})"):
                    aviso = regenerar_huellas()
                auditar("huellas-regenerar", resultado="fallo" if aviso else "ok")
                return (False, aviso) if aviso else (True, "")
            if k == "coherencia":
                _, c = motor().coherencia(g.sesion.clave())
                return (True, "Todo cuadra.") if c.get("ok") else (False, "; ".join(c.get("fallos") or [])[:400])
            if k == "comparar":
                cts = list(dict.fromkeys(d["ct"] for d in despliegues().values()))
                r, _ = CMP.todas(cts)
                auditar("comparar", ct="todas", resultado="ok" if r.ok else "con diferencias")
                malas = sum(bool(CMP.estado(ct)["cosas"]) for ct in cts)
                v = ext("verificacion").get("todo")
                partes = [f"{malas} con algo por decidir (en el Resumen)" if malas else "todas coinciden con la bóveda"]
                if v["no_comprobables"]:
                    partes.append(f"{v['no_comprobables']} destino(s) no se pueden mirar desde aquí")
                if v["rara"]:
                    partes.append("la comprobación no terminó bien (en el Resumen)")
                return True, f"{len(cts)} máquina(s): " + "; ".join(partes) + "."
            if k == "nodos":
                hechos = [(n, NW.actualizar_inventario(n)) for n in sorted(_nodos_conectados())]
                malos = [n for n, (ok, _) in hechos if not ok]
                return (False, f"No contestó: {', '.join(malos)}.") if malos else (True, f"{len(hechos)} nodo(s).")
            return False, "Paso desconocido."

        parado = False
        for p in pasos:
            if parado:
                p["estado"] = "no_hecho"
                continue
            ok, p["detalle"] = hacer(p)
            p["estado"] = "hecho" if ok else "fallo"
            parado = not ok
        auditar("poner-al-dia", resultado="fallo" if parado else "ok",
                paso=next((p["clave"] for p in pasos if p["estado"] == "fallo"), ""))
        return render_template("poner_al_dia.html", pasos=pasos, hecho=True, ok=not parado,
                               motor=motor().estado_motor(), migas=[("Resumen", url_for("inicio"))]), \
            200 if not parado else 409

    def _nodos_conectados() -> list:
        from . import nodos_conexion as NC
        try:
            return list(NC.cargar(cfg().estado))
        except NC.ErrorNodos:
            return []

    @app.post("/salud/huellas")
    @requiere_desbloqueo
    @escritura()
    def regenerar_huellas_post():
        """0.8.8: regenerar las huellas a mano. Se quedan viejas cuando el vault cambia por fuera de la bóveda (un commit
        desde otra máquina), y sin ellas «Comprobar los destinos» no puede dar veredicto. Antes solo se regeneraban como
        efecto de otra escritura. Deja vault/huellas.json para «Publicar»."""
        with motor().escritor(f"web regenerar huellas ({por()})"):
            aviso = regenerar_huellas()
        auditar("huellas-regenerar", resultado="fallo" if aviso else "ok")
        if aviso:
            raise Conflicto(aviso)
        return redirect(url_for("inicio"))

    @app.get("/secretos")
    def lista_secretos():
        """0.5.1: «Buscar» mira todo (I1, `casa_busqueda`); los accesos rápidos (I2) son `seccion` o `estado`, con
        su contador sobre lo que dejan los demás filtros; `orden` ordena la tabla (I4). Todo por GET, sin JS."""
        q = request.args.get("q", "").strip()[:100]
        seccion, modo, prog = (request.args.get(k, "") for k in ("seccion", "modo", "programa"))
        estado = request.args.get("estado", "")
        tipo = request.args.get("tipo", "")             # 0.8.14 (I2): el desplegable «Tipo» une sección y estado
        if tipo in S.SECCIONES:
            seccion = tipo
        elif tipo in ESTADOS_SECRETO:
            estado, seccion = tipo, ""
        seccion = seccion if seccion in S.SECCIONES else ""
        estado = estado if estado in ESTADOS_SECRETO and not seccion else ""
        orden = request.args.get("orden", "nombre")
        orden = orden if orden in ORDENES_SECRETO else "nombre"
        # 0.18.0: por grupos. Un orden solo tiene sentido en la lista: los enlaces de antes, con `orden`, siguen yendo a ella.
        por_ = request.args.get("por", "")
        por_ = por_ if por_ in ("servicio", "proveedor", "lista") else "lista" if orden != "nombre" else "servicio"
        from . import nodos_conexion as NC
        todos = secretos()
        hoy = datetime.date.fromtimestamp(ahora())
        nombres_maquina = {str(g_["id"]): g_["nombre"] for inv in NC.cargar_inventario(cfg().estado).values()
                           for g_ in inv["guests"] if g_.get("nombre")}
        for s in todos:
            s["buscar"] = texto_de_busqueda(s, nombres_maquina)
            s["viejo"] = es_viejo(s, hoy)
            s["fecha_ok"] = PRE.dia_de(s["rotado"]) is not None
        base = [s for s in todos if (not q or casa_busqueda(q, s["buscar"])) and (not modo or s["modo"] == modo)
                and (not prog or prog in s["servicios"])]
        cuentas = {**{x: sum(s["seccion"] == x for s in base) for x in S.SECCIONES},
                   **{x: sum(en_estado(s, x, hoy) for s in base) for x in ESTADOS_SECRETO}}
        from . import pendiente as PEN
        nivel = PEN.estado_valido(request.args.get("nivel", ""))
        del_tipo = [s for s in base if (not seccion or s["seccion"] == seccion)
                    and (not estado or en_estado(s, estado, hoy))]
        for s in del_tipo:
            s["nivel"] = PEN.nivel_secreto(s, hoy)
        progs, r_prov = despliegues(), None
        if por_ == "proveedor":                            # aquí solo salen las claves que da alguien: las pestañas cuentan esas
            from . import proveedores as PV
            r_prov = PV.construir(todos, progs)
            dadas = {c["secreto"] for t in r_prov["temas"] for p in t["proveedores"] for c in p["claves"]} | set(r_prov["sin"])
            del_tipo = [s for s in del_tipo if s["nombre"] in dadas]
        niveles = PEN.cuentas(del_tipo, lambda s: s["nivel"])
        filtrados = ordenar_secretos([s for s in del_tipo if not nivel or s["nivel"] == nivel], orden)
        grupos = []
        if por_ != "lista":
            from . import agrupar as AGR
            from . import proveedores as PV
            a = arbol()["maquinas"]
            topo = INF.leer_topologia(cfg().datos)
            textos = {str(d.get("ct")): INF.etiqueta(d["ct"], topo)[1] for s in todos for d in s["destinos"] if d.get("ct")}
            textos |= {k: m["texto"] + (f" · {m['nombre']}" if m.get("nombre") else "") for k, m in a.items()}

            def url_de(svc, ct):
                return url_for("ver_programa", svc=svc) if svc in progs else url_for("maquina", destino=ct) if not svc and ct in a else ""
            if por_ == "servicio":
                grupos = AGR.por_servicio(filtrados, textos, url_de, PV.deducir(todos, progs))
                if prog:                                   # se pidió uno: los demás servicios de un compartido no vienen a cuento
                    grupos = [x for x in grupos if x["titulo"] == prog]
            else:
                grupos = AGR.por_proveedor(filtrados, r_prov, textos, url_de)
        return render_template("secretos.html", secretos=filtrados, total=len(todos), q=q, seccion=seccion, por=por_, por_grupos=grupos,
                               abiertos=bool(q) or len(grupos) == 1 or len(filtrados) <= ABRE_SOLOS,
                               modo=modo, programa=prog, estado=estado, orden=orden, cuentas=cuentas,
                               nivel=nivel, niveles=niveles, tipo=seccion or estado,
                               modos=sorted({s["modo"] for s in todos}), programas=sorted(despliegues()))

    @app.get("/secretos/<nombre>")
    def ver_secreto(nombre):
        """0.17.0: por apartados (`ver`): dónde se usa, datos e historia. Arriba, cómo está y los tres botones de siempre."""
        f, _ = buscar_secreto(nombre)
        ver = apartado(("donde", "datos", "historia"))
        lugares = ext("verificacion").leer()["lugares"]
        en_mal = {}                                     # lo que dice la comparación de cada máquina: manda sobre la fila suelta
        for ct in {str(d.get("ct")) for d in f["destinos"]}:
            for x in CMP.hallazgos(ct, lugar=lugares.get(ct) or {}):
                for d in f["destinos"]:
                    if str(d.get("ct")) == ct and (x.get("secreto") == nombre or x["svc"] and d.get("servicio") == x["svc"] and d.get("var") in x["vars"]):
                        en_mal[id(d)] = {"maquina": ("cambió en la máquina", "ojo"), "reiniciar": ("falta reiniciar", "ojo"),
                                         "fichero": ("tiene otro valor", "mal")}.get(x["tipo"], ("sin aplicar", "ojo"))
        desp = despliegues()
        for d in f["destinos"]:
            fila = next((x["estado"] for x in (lugares.get(str(d.get("ct"))) or {}).get("filas") or []
                         if x["var"] == (d.get("var") or d.get("clave") or d.get("formato")) or x["tipo"] != "env" and x["var"] == nombre), "")
            d["estado"] = en_mal.get(id(d)) or ESTADO_DESTINO.get(fila, ("sin comparar", ""))
            d["lo_reinicias_tu"] = (desp.get(str(d.get("servicio"))) or {}).get("reinicio") == "ninguno"
        ops = {e["op"] for e in ext("diario").leer() if e.get("evento") == "abrir" and e.get("secreto") == nombre}
        historia = [e for e in ext("diario").leer() if e.get("op") in ops]
        from . import proveedores_web
        from . import vistas_web as VW
        # 0.8.14 (I2): el mapa de Dependencias (secreto → servicios → máquinas). 0.17.0: si se pide; la lista dice lo mismo.
        vista = "mapa" if request.args.get("vista") == "mapa" and f["destinos"] else ""
        return render_template("secreto.html", s=f, historia=historia, pendientes_bd=copias_pendientes(nombre), ver=ver, vista=vista,
                               **proveedores_web.para_la_ficha(nombre), est=_estado_del_secreto(f),
                               maquinas=arbol()["maquinas"], mapa=VW.diagrama(f, arbol()) if vista else None,
                               nombre=nombre, migas=[("Secretos", url_for("lista_secretos"))])

    def _estado_del_secreto(f: dict) -> dict:
        """La línea de arriba: lo que haya que hacer con él o, si nada, que está igual en todas partes."""
        hoy = datetime.date.fromtimestamp(ahora())
        malos = [d for d in f["destinos"] if d["estado"][1] in ("mal", "ojo")]
        if not f["en_vault"]:
            return {"nivel": "grave", "titulo": "Falta en la bóveda", "detalle": "ponle un valor con «Cambiar valor» o «Rotar»"}
        if malos:
            return {"nivel": "grave" if any(d["estado"][1] == "mal" for d in malos) else "leve", "detalle": "decídelo en la ficha de la máquina",
                    "titulo": f"No coincide en {len(malos)} de {len(f['destinos'])} sitios"}
        if not f["destinos"]:
            return {"nivel": "leve", "titulo": "Solo está en la bóveda", "detalle": "no va a ninguna máquina"}
        if es_viejo(f, hoy):
            return {"nivel": "leve", "titulo": "Lleva más de un año sin cambiar" if PRE.dia_de(f["rotado"]) else "No se sabe cuándo cambió por última vez",
                    "detalle": "al rotarlo o cambiarlo queda apuntado"}
        if all(d["estado"][0] == "sin comparar" for d in f["destinos"]):
            return {"nivel": "nada", "titulo": "Aún no se ha comparado con sus máquinas", "detalle": ""}
        return {"nivel": "ok", "titulo": "Igual en todos sus sitios" if len(f["destinos"]) > 1 else "Igual en su sitio", "detalle": ""}

    @app.get("/programas")
    def lista_programas():
        """0.8: «Servicios», en tarjetas o en lista, con los filtros del prototipo (todos, con error, sin comprobar)."""
        a = arbol()
        estado_de = {p["svc"]: (p["estado"], m) for m in a["maquinas"].values() for p in m["programas"]}
        progs = []
        for svc, d in despliegues().items():
            tpl = motor().plantilla(svc)
            estado, m = estado_de.get(svc, ("sin_ensayar", None))
            progs.append({"servicio": svc, **d, "tiene_plantilla": tpl is not None,
                          "variables": len(MT.variables_plantilla(tpl or "")),
                          "agentes": d.get("mundo") == "desarrollo", "estado": estado,
                          "maquina": m["texto"] if m else str(d.get("ct")),
                          "secretos": len(next((p["secretos"] for p in (m or {}).get("programas", [])
                                                if p["svc"] == svc), []))})
        progs.sort(key=lambda p: p["servicio"])
        # 0.8.14 (I2): las pestañas de estado comunes (las de Infraestructura) y «Ver como mapa».
        from . import pendiente as PEN
        from . import vistas_web as VW
        nv = PEN.niveles(a, PEN.calcular(a))
        for p in progs:
            p["nivel"] = nv.get(f"svc:{p['servicio']}", PEN.NIVEL_ESTADO.get(p["estado"], "ok"))
        nivel = PEN.estado_valido(request.args.get("nivel", ""))
        cuentas = PEN.cuentas(progs, lambda p: p["nivel"])
        vista = request.args.get("vista", "")
        vista = vista if vista in ("lista", "mapa") else "tarjetas"
        vis = [p for p in progs if not nivel or p["nivel"] == nivel]
        mapa = VW.mapa_servicios(a, vis, nv, secretos()) if vista == "mapa" else None
        return render_template("programas.html", programas=vis, cuentas=cuentas, nivel=nivel, vista=vista,
                               ESTADOS=INF.ESTADOS, mapa=mapa, n_maquinas=len({str(p["ct"]) for p in progs}),
                               total=len(progs))

    @app.get("/programas/<svc>")
    def ver_programa(svc):
        """0.17.0: la ficha por apartados (`ver`): secretos, configuración, claves y ficheros, y ajustes. Cada variable se cambia en su
        hoja (`variable`): antes, cada fila llevaba un desplegable con todos los secretos de la bóveda."""
        d = programa(svc)
        ver = apartado(("secretos", "configuracion", "ficheros", "ajustes"))
        tpl = motor().plantilla(svc)
        est = CMP.estado(d["ct"], svc)
        marcas = {v: {"maquina": "cambió en la máquina", "ajuste": "cambió en la máquina", "reiniciar": "falta reiniciar"}.get(x["tipo"], "sin aplicar")
                  for x in est["cosas"] if x["tipo"] in ("maquina", "ajuste", "aplicar", "reiniciar") for v in x["vars"]}
        secretas = [{**v, "est": marcas.get(v["var"])} for v in MT.variables_plantilla(tpl or "") if v["secretos"]]
        vista = "mapa" if request.args.get("vista") == "mapa" and ver == "secretos" else ""
        mapa = None
        if secretas and ver == "secretos":
            # 0.8.14 (I2): el mapa de la ficha, el inverso del del secreto: máquina → servicio → secretos.
            from . import pendiente as PEN
            from . import vistas_web as VW
            try:
                a = arbol()
                nv = PEN.niveles(a, PEN.calcular(a)) if vista else {}
                suyos = next((p["secretos"] for m in a["maquinas"].values() for p in m["programas"] if p["svc"] == svc), [])
                mapa = VW.mapa_servicios(a, [{"servicio": svc, "ct": d["ct"], "secretos": len(suyos),
                                              "nivel": nv.get(f"svc:{svc}", "ok")}], nv, secretos()) if suyos else None
            except Exception:                                   # noqa: BLE001 - la ficha no se cae por el mapa
                log.exception("mapa del servicio")
        pf = d.get("prueba_funcional")
        return render_template("programa.html", svc=svc, mapa=mapa, vista=vista, ver=ver, d=d, secretas=secretas, tiene_plantilla=tpl is not None,
                               est=est, frase=CMP.frase, agentes=d.get("mundo") == "desarrollo",
                               valores=[{**v, "est": marcas.get(v["var"])} for v in _valores_visibles(tpl)],
                               otros=_destinos_formateados(svc), reinicio=d.get("reinicio") or "compose",
                               prueba=pf if isinstance(pf, dict) else {}, comprobable=comprobable(), migas=migas_de(d["ct"]),
                               donde=INF.etiqueta(d["ct"], INF.leer_topologia(cfg().datos))[1])

    def _pagina_variable(svc: str, d: dict, var: str, clase: str):
        tpl = motor().plantilla(svc)
        v = next((x for x in MT.variables_plantilla(tpl or "") if x["var"] == var), None) if var else None
        if var and v is None:
            abort(404)
        linea = next((x for x in (tpl or "").splitlines() if x.partition("=")[0].strip() == var and not x.startswith("#")), "") if var else ""
        plano = next((x["valor"] for x in MT.valores_plantilla(tpl or "") if x["var"] == var), None) if var else None
        if plano is not None and (not comprobable() or coincidencias_con_vault(plano)):
            plano = ""                                      # no se enseña: puede ser un secreto
        return render_template(
            "variable.html", svc=svc, var=var, clase=clase, secretos=v["secretos"] if v else [], valor=plano,
            compuesta=bool(v and v["secretos"]) and not re.fullmatch(r"\$\{SECRET:[a-z0-9_]+\}", linea.partition("=")[2].strip()),
            nombres=[s["nombre"] for s in secretos() if s["seccion"] == "services"], comprobable=comprobable(),
            propuesto=nombres_propuestos(svc, [var], _nombres_de_secretos(motor().mapa()))[var] if var else "",
            tiene_plantilla=tpl is not None, alfabetos=sorted(S.ALFABETOS), en_kubernetes=str(d.get("env")).startswith(DESP.RAIZ_KUBERNETES),
            migas=[*migas_de(d["ct"]), (svc, url_for("ver_programa", svc=svc))])

    @app.get("/programas/<svc>/variables")
    @requiere_desbloqueo
    def variable_nueva(svc):
        d = programa(svc)
        return _pagina_variable(svc, d, "", "valor" if request.args.get("clase") == "valor" else "secreto")

    @app.get("/programas/<svc>/variables/<var>")
    @requiere_desbloqueo
    def variable(svc, var):
        """0.17.0: una variable del servicio: qué la rellena y cómo cambiarlo."""
        d = programa(svc)
        es_valor = any(v["var"] == var for v in MT.valores_plantilla(motor().plantilla(svc) or ""))
        return _pagina_variable(svc, d, var, "valor" if es_valor else "secreto")

    def _pagina_ajustes(svc: str, mover: bool):
        d = programa(svc)
        pf = d.get("prueba_funcional")
        return render_template("programa_editar.html", svc=svc, d=d, mover=mover, maquinas=sorted(maquinas()),
                               reinicio=d.get("reinicio") or "compose", reinicios=REINICIOS_WEB, prueba=pf if isinstance(pf, dict) else {},
                               donde=INF.etiqueta(d["ct"], INF.leer_topologia(cfg().datos))[1],
                               migas=[*migas_de(d["ct"]), (svc, url_for("ver_programa", svc=svc, ver="ajustes"))])

    @app.get("/programas/<svc>/editar")
    @requiere_desbloqueo
    def programa_editar(svc):
        return _pagina_ajustes(svc, False)

    @app.get("/programas/<svc>/mover")
    @requiere_desbloqueo
    def programa_mover(svc):
        return _pagina_ajustes(svc, True)

    @app.get("/ayuda")
    def ayuda():
        """0.9.11: el informe técnico, los tutoriales por pestaña y, plegadas, las explicaciones de cada «i» (a donde
        lleva el botón sin JavaScript)."""
        return render_template("ayuda.html", secciones=AY.por_secciones(), tutoriales=AY.tutoriales())

    @app.get("/actividad")
    def actividad():
        """Una sola línea de tiempo por días (0.4.16). `ver`: todo | operaciones | web; `q`: texto; `visitas`: con
        las páginas vistas; `n`: cuántas entradas se enseñan (100 por defecto, hasta 2000). Se filtra sobre los
        registros enteros y después se corta: si no, las páginas vistas se comerían la ventana."""
        ver = request.args.get("ver", "todo")
        ver = ver if ver in ("todo", "operaciones", "web") else "todo"
        q = request.args.get("q", "")[:100]
        visitas = request.args.get("visitas") == "1"
        try:
            n = max(1, min(MAX_ACTIVIDAD, int(request.args.get("n", "100"))))
        except ValueError:
            n = 100
        filas = PRE.sucesos(ext("diario").leer(10 ** 9), ext("auditoria").leer(10 ** 9), ver, q, visitas)
        return render_template("actividad.html", dias=PRE.agrupar(filas[:n]), ver=ver, q=q, n=n, visitas=visitas,
                               hay_mas=len(filas) > n, siguiente=min(MAX_ACTIVIDAD, n * 3))

    # ── Arranque (sin bóveda: sin identidad ni datos) ────────────────────────
    @app.get("/arranque")
    def arranque():
        if not ARR.pendiente(cfg()):
            return error("La bóveda ya está creada: no hay nada que arrancar.", 409)
        return _pagina_arranque()

    @app.post("/arranque")
    def arranque_post():
        if not ARR.pendiente(cfg()):
            return error("La bóveda ya está creada: el asistente no pisa nada.", 409)
        try:
            rescate = ARR.crear(cfg(), request.form.get("frase", ""), request.form.get("frase2", ""))
        except ARR.ErrorArranque as e:
            auditar("arranque-rechazado")
            return _pagina_arranque(aviso=str(e), codigo=400)
        auditar("arranque", resultado="creada")
        from .motor.paquete import MotorPaquete
        try:
            motor_nuevo = MotorPaquete(cfg())
            current_app.extensions["boveda"]["motor"] = motor_nuevo
        except Exception:                                  # noqa: BLE001 - el rescate se enseña igual
            log.exception("el motor no arrancó tras crear la bóveda")
            return _pagina_arranque(creada=True, rescate=rescate,
                                    aviso="Bóveda creada, pero el motor no arrancó: reinicia el servicio.")
        # La dueña acaba de crearla en esta sesión: queda anclada sin un paso más (ver ARR.anclar_recien_creada).
        anclada = ARR.anclar_recien_creada(motor_nuevo, cfg())
        auditar("arranque-ancla", resultado="anclada" if anclada else "pendiente-de-salud")
        return _pagina_arranque(creada=True, rescate=rescate)

    # ── Sesión ───────────────────────────────────────────────────────────────
    def _revision_pendiente():
        """0.5.3: lo que hay que revisar antes de trabajar, en palabras normales, para la página de desbloqueo (y la
        casilla que lo acepta con la misma frase). None si todo está aceptado."""
        try:
            e = motor().estado_motor()
        except Exception:                       # la página de desbloqueo no se cae por esto; Salud lo dice
            return None
        if e.anclado:
            return None
        version = bool(e.modo == "produccion" and e.head and e.head != e.ancla)
        datos = bool(e.sucio or (e.datos_head and e.datos_head != e.datos_ancla))
        parche, entero = "", True
        if datos:
            # Revisión de seguridad 0.5.3 (MEDIUM-1): el parche entero, no solo los nombres: lo que se acepta (hooks,
            # ops/) se ejecuta con la identidad abierta.
            try:
                parche, entero = motor().revision()
            except Exception:                   # sin poder enseñarlo no se ofrece aceptarlo (auditoría 2026-12)
                log.exception("no se pudo calcular qué cambió en los datos")
                parche, entero = "", False
        return {"version": version, "datos": datos, "head": e.head, "datos_head": e.datos_head,
                "diff_stat": e.diff_stat, "parche": parche, "sucio": e.sucio, "motivo": e.motivo,
                "aceptable": (version or datos) and not e.sucio and entero, "entero": entero}

    def _pagina_desbloqueo(codigo=200, **extra):
        from . import versiones_web as VW
        return render_template("desbloquear.html", siguiente=extra.pop("siguiente", ""),
                               revision=_revision_pendiente() if puede(RO.ADMINISTRAR) else None,
                               nueva=VW.version_nueva() if puede(RO.ADMINISTRAR) else None, **extra), codigo

    @app.get("/desbloquear")
    def desbloquear():
        return _pagina_desbloqueo(siguiente=request.args.get("siguiente", ""))
    desbloquear.pagina = _pagina_desbloqueo

    @app.post("/desbloquear")
    def desbloquear_post():
        ident, resp = comprobar_frase()
        if resp:
            return resp
        if ident is None:
            auditar("desbloqueo-fallido", origen=origen_peticion())
            return _pagina_desbloqueo(403, fallo=True)
        g.sesion.bloquear()
        g.sesion.identidad = ident
        g.sesion.abierta = ahora()
        g.sesion.alargar(ahora(), cfg().sesion_min, cfg().sesion_max_horas)
        ext("sesiones").rotar(g.sesion)
        g.cookie_rotada = True
        auditar("desbloqueo")
        if request.form.get("aceptar") == "1" and puede(RO.ADMINISTRAR):
            # 0.5.3: con la misma frase, se acepta lo que se enseñó (versión y datos). Se ancla lo que se vio: si
            # cambió entre la página y el clic, no se acepta y Salud lo dice.
            try:
                e = motor().estado_motor()
                nuevo = motor().aceptar_motor(request.form.get("head", ""), request.form.get("datos", ""))
            except (CambiadoPorOtro, ErrorMotor, OSError) as err:
                auditar("aceptar-motor-fallido", motivo=str(err)[:200])
                return redirect(url_for("aceptar"))      # 0.8.14: a revisar lo que hay por aceptar
            auditar("aceptar-motor", antes=e.ancla, ahora=nuevo)
        from . import novedades as NOV
        NOV.buscar_si_toca(current_app._get_current_object(), NOV.ESPERA_AL_ENTRAR)
        siguiente = request.form.get("siguiente", "")
        # Solo rutas locales: «//host» o «/\\host» serían otro sitio (redirección abierta).
        return redirect(siguiente if SIGUIENTE_BUENO.fullmatch(siguiente or "") else url_for("inicio"))

    # ── 0.7.5: el aviso de inactividad (static/sesion.js) ────────────────────
    # El navegador cuenta el uso de verdad (teclado, ratón, rueda, tocar): antes solo contaban las peticiones, y leer
    # o rellenar un formulario largo bloqueaba la bóveda con el dueño delante. Dos minutos antes avisa y deja seguir.
    def _estado_sesion():
        s = g.sesion
        abierta = s.desbloqueada(ahora())
        return jsonify({"desbloqueada": abierta,
                        "quedan": max(0, int(s.expira - ahora())) if abierta else 0,
                        "tope": abierta and s.en_el_tope(cfg().sesion_max_horas)})

    @app.get("/sesion/estado")
    def sesion_estado():
        return _estado_sesion()

    @app.post("/sesion/seguir")
    def sesion_seguir():
        return _estado_sesion()            # el uso ya la alargó en antes(); aquí solo se cuenta lo que queda

    @app.post("/bloquear")
    def bloquear():
        _barrido_seguro(todas=True)                     # al bloquear, ninguna contraseña entregada queda fuera
        g.sesion.bloquear()
        auditar("bloqueo")
        return redirect(url_for("inicio"))

    @app.post("/motor/aceptar")
    @requiere_desbloqueo
    def aceptar_motor():
        ident, resp = comprobar_frase()
        if resp:
            return resp
        if ident is None:
            auditar("aceptar-motor-fallido")
            return error("Frase incorrecta.", 403)
        S.borrar(ident)
        e = motor().estado_motor()
        # Se ancla el HEAD que se enseñó, no el que haya ahora: un pull entre la
        # revisión y el clic no se cuela (CambiadoPorOtro -> 409).
        nuevo = motor().aceptar_motor(request.form.get("head", ""), request.form.get("datos", ""))
        auditar("aceptar-motor", antes=e.ancla, ahora=nuevo)
        return redirect(url_for("inicio"))

    # ── Alta ─────────────────────────────────────────────────────────────────
    @app.get("/secretos/nuevo")
    @requiere_desbloqueo
    def nuevo_secreto():
        tipo = request.args.get("tipo", "")             # 0.8.14 (A12): «Nueva clave» llega con el tipo elegido
        from . import proveedores_web
        return render_template("nuevo_secreto.html", proveedores=proveedores_web.sugeridos(), modos=S.MODOS, alfabetos=sorted(S.ALFABETOS),
                               tipos=CL.TIPOS, NOMBRE_TIPO=CL.NOMBRE_TIPO, tipo=tipo if tipo in CL.TIPOS else "",
                               servicios=_con_ficheros(), servicio=request.args.get("servicio", ""))

    def _con_ficheros() -> list:
        """Los servicios a los que se les puede dejar un fichero al lado: los de un Secret de Kubernetes no tienen."""
        return [{"svc": n, "ct": d["ct"]} for n, d in sorted(despliegues().items())
                if not str(d.get("env")).startswith(DESP.RAIZ_KUBERNETES)]

    def _destino_de_clave_nueva() -> dict:
        """0.16.2: una clave SSH creada para un servicio se escribe en su máquina en el mismo paso. Solo en un fichero que aún no
        existe: así nunca pisa una clave que esté en uso, y nadie la usa todavía."""
        svc = request.form.get("para_servicio", "")
        d = next((x for x in _con_ficheros() if x["svc"] == svc), None)
        if d is None:
            raise S.EntradaInvalida("Ese servicio no está en el registro, o va en Kubernetes: ahí una clave no es un fichero.")
        fichero, dueno = request.form.get("para_fichero", "").strip(), request.form.get("para_usuario", "").strip()
        if not fichero:
            raise S.EntradaInvalida("Di en qué fichero se escribe la clave.")
        destino = {"ct": d["ct"], "servicio": svc, "formato": "clave_ssh", "fichero": S.validar_ruta(fichero), "modo": "0600"}
        if "/.ssh/" in fichero:
            raise S.EntradaInvalida("La bóveda no escribe en .ssh: pon el fichero en otra carpeta y dile a ssh que la use (IdentityFile, o ssh -i).")
        if dueno:
            if not DUENO_DESTINO.match(dueno):
                raise S.EntradaInvalida("El usuario es uno del sistema (minúsculas, cifras, _ y -).")
            destino["dueno"] = dueno
        _, info = motor().ensayar_destino(destino)
        if not info["ok"]:
            raise S.EntradaInvalida(f"Ahí no se puede escribir: {info['motivo']}.")
        if info["accion"] != "crear":
            raise S.EntradaInvalida(f"Ya hay un fichero en {fichero}: elige otro nombre. Así la clave de ahora sigue valiendo hasta que "
                                    "cambies el servicio a la nueva.")
        return destino

    def _alta(nombre: str, seccion: str, modo: str, valor: bytearray, destinos: list, extra: dict) -> list:
        """Mapa + vault (+ huellas). Bajo el escritor. Devuelve avisos."""
        _nombre_libre(nombre, motor().mapa())
        entrada = {"rotacion": modo, "creado": datetime.date.today().isoformat(), **extra, "destinos": destinos}
        motor().editar_mapa(lambda t: MT.anadir_entrada(t, seccion, nombre, entrada))
        r = motor().poner(nombre, seccion, valor, g.sesion.clave())
        if not r.ok:
            motor().editar_mapa(lambda t: MT.quitar_entrada(t, seccion, nombre))
            raise Conflicto(f"No se pudo guardar en el vault; el mapa queda como estaba. {r.texto[:300]}")
        aviso = regenerar_huellas()
        return [aviso] if aviso else []

    @app.post("/secretos/nuevo")
    @requiere_desbloqueo
    @escritura()
    def nuevo_secreto_post():
        nombre = S.validar_nombre(request.form.get("nombre"))
        seccion = request.form.get("seccion", "services")
        modo = request.form.get("modo", "interna")
        if seccion not in S.SECCIONES or modo not in S.MODOS:
            raise S.EntradaInvalida("Sección o modo desconocidos.")
        extra = {}
        for campo in ("nota", "panel"):
            v = request.form.get(campo, "").strip()
            if v:
                if "\n" in v or len(v) > 500:
                    raise S.EntradaInvalida(f"El campo {campo} es demasiado largo o tiene saltos de línea.")
                extra[campo] = v
        from . import proveedores_web
        if proveedor := proveedores_web.leer(request.form.get("proveedor")):
            extra["proveedor"] = proveedor
        tipo = request.form.get("tipo", "")
        if tipo and tipo not in CL.TIPOS:
            raise S.EntradaInvalida("Tipo de clave desconocido.")
        destino = _destino_de_clave_nueva() if tipo == "ssh" and request.form.get("para_servicio") else None
        valor = leer_valor(tipo=tipo)
        g.sesion.recordar(valor)
        escrito = None
        if tipo:
            # 0.7.3: la parte pública va al mapa (no es secreta): se enseña y con ella se comprueban los destinos.
            extra["tipo"] = tipo
            extra["publica"] = CL.publica(tipo, bytes(valor).decode())
        try:
            with motor().escritor(f"web alta {nombre} ({por()})"):
                op = ext("diario").abrir("alta", nombre, [], por())
                try:
                    avisos = _alta(nombre, seccion, modo, valor, [destino] if destino else [], extra)
                    if destino:
                        escrito = motor().entregar_destino(nombre, 0, g.sesion.clave())
                        ext("diario").paso(op, f"{nombre}#0", "aplicado" if escrito.ok else "fallo")
                except Exception:
                    ext("diario").cerrar(op, "fallida")
                    raise
                ext("diario").cerrar(op, "completada")
        finally:
            S.borrar(valor)
        auditar("alta", secreto=nombre, seccion=seccion, modo=modo, **({"escrita": "sí" if escrito.ok else "no"} if escrito else {}))
        texto = "Guardado en el vault y en el mapa. " + falta_publicar()
        if escrito is not None and escrito.ok:
            texto = f"La clave ya está en {destino['fichero']} ({destino['servicio']}, {destino['ct']}). {texto}"
        elif escrito is not None:
            texto = (f"La clave está guardada, pero no se ha podido escribir en {destino['fichero']}: mira que la carpeta y el usuario "
                     "existan en la máquina, y vuelve a aplicar.")
        return render_template("resultado.html", titulo=f"Alta de {nombre}", ok=escrito is None or escrito.ok, avisos=avisos, texto=texto,
                               resultados=[{"ct": destino["ct"], "ok": False, "texto": escrito.texto}] if escrito and not escrito.ok else [],
                               entregar_ct=destino["ct"] if escrito and not escrito.ok else None,
                               publica=f"{extra['publica']} boveda:{nombre}" if tipo == "ssh" else extra.get("publica"), tipo=tipo,
                               para=destino, volver=url_for("ver_secreto", nombre=nombre))

    # ── Asignar y entregar ───────────────────────────────────────────────────
    @app.post("/programas/<svc>/asignar")
    @requiere_desbloqueo
    @escritura()
    def asignar(svc):
        d = programa(svc)
        var = S.validar_variable(request.form.get("var"), str(d.get("env")).startswith(DESP.RAIZ_KUBERNETES))
        elegido = request.form.get("secreto", "")
        nuevo = elegido == "__nuevo__"
        # Sin nombre, el mismo que propone «Nuevo programa» (0.5.1: sin repetir el programa, nombres_propuestos).
        mapa = motor().mapa()
        if nuevo:
            ocupados = _nombres_de_secretos(mapa)
            escrito = request.form.get("nuevo_nombre", "").strip()
            nombre = S.validar_nombre(escrito or nombres_propuestos(svc, [var], ocupados)[var])
            if nombre in ocupados and MT.seccion_de(mapa, nombre) is None:
                # Revisión de seguridad 0.5.1 (M1): una clave del vault sin entrada en el mapa no se pisa.
                raise S.EntradaInvalida(f"«{nombre}» ya está en el vault sin estar en el mapa: elige otro nombre.")
        else:
            nombre = S.validar_nombre(elegido)
        if not nuevo and MT.seccion_de(mapa, nombre) != "services":
            raise S.EntradaInvalida("Solo se asignan secretos de services (los de infrastructure no van en un .env).")
        destino = {"ct": d["ct"], "servicio": svc, "var": var}
        avisos, valor = [], None
        if nuevo:
            modo = request.form.get("modo", "interna")
            if modo not in S.MODOS:
                raise S.EntradaInvalida("Modo desconocido.")
            valor = leer_valor()
            g.sesion.recordar(valor)
        texto_mapa_antes = motor().mapa_texto()
        try:
            with motor().escritor(f"web asignar {svc}.{var} ({por()})"):
                op = ext("diario").abrir("asignar", nombre, [f"{d['ct']}:{svc}:{var}"], por())
                try:
                    if nuevo:
                        avisos = _alta(nombre, "services", modo, valor, [destino], {})
                    else:
                        motor().editar_mapa(lambda t: MT.anadir_destino(t, nombre, destino))
                    try:
                        motor().editar_plantilla(svc, lambda t: MT.fijar_linea_plantilla(
                            t, var, f"{var}=${{SECRET:{nombre}}}"), crear=True)
                    except Exception:
                        if not nuevo:
                            motor().editar_mapa(lambda t: texto_mapa_antes)
                        raise
                except Exception:
                    ext("diario").cerrar(op, "fallida")
                    raise
                ext("diario").cerrar(op, "completada")
        finally:
            S.borrar(valor)
        auditar("asignar", servicio=svc, variable=var, secreto=nombre, nuevo=nuevo)
        return render_template("resultado.html", titulo=f"{svc}: {var} → {nombre}", ok=True, avisos=avisos,
                               texto="Guardado en la bóveda. La máquina aún no lo tiene: falta aplicarlo.",
                               entregar_ct=d["ct"], entregar_svc=svc, volver=url_for("ver_programa", svc=svc))

    @app.post("/entregar/ensayo")
    @requiere_desbloqueo
    def entregar_ensayo():
        """«Ver y aplicar»: qué cambiaría en una máquina. 0.17.0: con `servicio`, solo ese; con `repetir`, aunque no cambie nada
        (un servicio que sigue con lo de antes y hay que reiniciar)."""
        ct = S.validar_destino(request.form.get("ct"), maquinas())
        suyos = {n for n, v in despliegues().items() if v["ct"] == ct}
        if not suyos:
            raise S.EntradaInvalida("Ese CT no está en `despliegues`.")
        servicio = request.form.get("servicio", "")
        if servicio and servicio not in suyos:
            raise S.EntradaInvalida("Ese servicio no está en esa máquina.")
        motivo = solo_lectura_motivo()
        if motivo:
            return error(f"Solo lectura: {motivo}.", 409)
        return _pagina_ensayo(ct, servicio=servicio, repetir=request.form.get("repetir") == "1")

    def _pagina_ensayo(ct, aviso: str = "", servicio: str = "", repetir: bool = False):
        """Compara la máquina (solo lectura) y enseña, por servicio, qué cambiaría. 0.17.0: se aplica por servicio. Salen marcados los
        que cambian; los demás ni se escriben ni se reinician. Un fichero suelto que no dice de qué servicio es se escribe sin
        reiniciar ninguno, salvo que en la máquina solo haya uno."""
        r, bloques = CMP.una(ct)
        filas = ext("verificacion").lugar(ct).get("filas") or []
        estados = {}                                # dos destinos pueden llamarse igual (un token por nodo en el mismo YAML): vale el conjunto
        for f in filas:
            estados.setdefault((f.get("tipo"), str(f.get("var"))), set()).add(f.get("estado"))
        suyos = [b["servicio"] for b in bloques if b.get("veredicto") != "ERROR" or b["servicio"] != "(ninguno)"]
        formateados = _ensayar_formateados(ct)
        for f in formateados:
            f["servicio"] = f["servicio"] or (suyos[0] if len(suyos) == 1 else "")
            # Recién comparado: «OK» es que ya tiene el valor de la bóveda. Sin lector (o sin poder mirarlo), se escribe.
            f["igual"] = (estados.get(("fichero", f["secreto"])) or estados.get(("env", f["var"]))) == {"OK"}
        if servicio:
            bloques = [b for b in bloques if b["servicio"] in (servicio, "(ninguno)")]
            formateados = [f for f in formateados if f["servicio"] == servicio]       # lo que no dice de quién es, con la máquina entera
        cambian = {b["servicio"] for b in bloques if b.get("veredicto") not in INF.AL_DIA} | \
            {f["servicio"] for f in formateados if not f["igual"] and f["servicio"]}
        modos = {n: d.get("reinicio") or "compose" for n, d in despliegues().items()}
        for b in bloques:
            b["cambia"], b["reinicio"] = b["servicio"] in cambian, modos.get(b["servicio"], "compose")
            b["marcado"] = b["cambia"] or bool(servicio and repetir)
        escribir = [f for f in formateados if not f["igual"]]
        # 0.9.9: lo que solo tiene la máquina se perdería al aplicar. Se enseña y hay que confirmarlo.
        perdidas = {b["servicio"]: sorted(b["solo_ct"]) for b in bloques if b.get("solo_ct")}
        # 0.9.10: un secreto que el mapa no destina a ese programa, pedido por la plantilla, se confirma aparte.
        ajenos = {b["servicio"]: sorted(b["ajenos"]) for b in bloques if b.get("ajenos")}
        p = nuevo_pendiente("desplegar", {"cts": [ct], "servicios": [b["servicio"] for b in bloques], "perdidas": perdidas, "ajenos": ajenos,
                                          "destinos": [{"nombre": f["secreto"], "indice": f["indice"], "servicio": f["servicio"]}
                                                       for f in escribir]})
        auditar("ensayo", ct=ct)
        hay_error = any(b["veredicto"] == "ERROR" for b in bloques) or any(not f["info"]["ok"] for f in formateados)
        return render_template("ensayo.html", bloques=bloques, formateados=escribir, sueltos=[f for f in escribir if not f["servicio"]],
                               perdidas=perdidas, ajenos=ajenos, pendiente=None if hay_error else p.id, ct=ct, texto=r.texto, aviso=aviso,
                               hay=bool(cambian or escribir), servicio=servicio,
                               donde=INF.etiqueta(ct, INF.leer_topologia(cfg().datos))[1])

    def _elegidos(p) -> tuple:
        """Los servicios que se marcaron de los que se simularon, con lo que perderían y los secretos ajenos que recibirían."""
        marcados = request.form.getlist("servicio") or (p.datos["servicios"] if len(p.datos["servicios"]) == 1 else [])
        servicios = [x for x in p.datos["servicios"] if x in marcados]
        if set(marcados) - set(p.datos["servicios"]):
            raise S.EntradaInvalida("Ese servicio no estaba en la simulación: vuelve a mirarla.")
        return (servicios, sorted({v for x in servicios for v in p.datos["perdidas"].get(x, [])}),
                [f"{x}:{n}" for x in servicios for n in p.datos["ajenos"].get(x, [])])

    @app.post("/entregar/aplicar")
    @requiere_desbloqueo
    @escritura()
    def entregar_aplicar():
        previo = g.sesion.pendientes.get(request.form.get("pendiente", ""))
        if previo is not None and previo.tipo == "desplegar" and ahora() - previo.creada <= VIDA_PENDIENTE:
            # Lo que falta por confirmar no gasta la simulación: se puede volver atrás, marcar la casilla o importarlas antes.
            servicios, perdidas, ajenos = _elegidos(previo)
            if perdidas and request.form.get("quitar_solo_ct") != "1":
                return error("Al aplicar se quitarían de la máquina variables que la bóveda no conoce ("
                             + ", ".join(perdidas) + "). Impórtalas antes, o marca «Sí, quitarlas de la "
                             "máquina» si de verdad sobran.", 400)
            if ajenos and request.form.get("entregar_ajenos") != "1":
                return error("La plantilla pide secretos que el mapa no destina a ese programa ("
                             + ", ".join(ajenos) + "). Mira quién lo puso. Si es a propósito, declara el "
                             "destino en el mapa o marca la casilla de la simulación.", 400)
            if not servicios and not any(not f["servicio"] for f in previo.datos["destinos"]):
                return error("No has marcado ningún servicio: marca los que quieres aplicar.", 400)
        p = tomar_pendiente("desplegar")
        servicios, perdidas, ajenos = _elegidos(p)
        ct = p.datos["cts"][0]
        destinos = [f for f in p.datos["destinos"] if not f["servicio"] or f["servicio"] in servicios]
        resultados, ok = [], True
        with motor().escritor(f"web entregar {ct} {' '.join(servicios)} ({por()})"):
            exigir_mismo_estado(p)
            op = ext("diario").abrir("entregar", "-", [str(ct)], por())
            # Primero los destinos de formato (un config.php, un PEM…): el desplegador reinicia después.
            for f in destinos:
                r = motor().entregar_destino(f["nombre"], f["indice"], g.sesion.clave())
                ext("diario").paso(op, f"{f['nombre']}#{f['indice']}", "aplicado" if r.ok else "fallo")
                resultados.append({"etiqueta": f"{f['nombre']} · destino {f['indice']}", "ct": "", "ok": r.ok,
                                   "texto": r.texto})
                ok &= r.ok
                if not r.ok:
                    break
            if ok and servicios:
                r = motor().desplegar(ct, g.sesion.clave(), perdidas or None, ajenos or None, solo=servicios)
                ext("diario").paso(op, str(ct), "aplicado" if r.ok else "fallo")
                resultados.append({"ct": ct, "ok": r.ok, "texto": r.texto})
                if r.ok:
                    ext("ensayos").marcar_entregado(ct)     # 0.4.15: la portada no sigue diciendo «sin entregar»
                ok &= r.ok
            if ok:
                ext("diario").cerrar(op, "completada")
        comprobacion = comprobar_entregadas([ct], servicios) if ok and servicios else []
        donde = INF.etiqueta(ct, INF.leer_topologia(cfg().datos))[1]
        auditar("entregar", cts=[ct], servicios=servicios, resultado="ok" if ok else "fallo")
        return render_template("resultado.html", titulo="Aplicado" if ok else "Aplicar", ok=ok, resultados=resultados,
                               comprobacion=comprobacion,
                               texto=(f"{', '.join(servicios)}, en {donde}." if servicios else f"Ficheros escritos en {donde}.") if ok
                               else "No se pudo aplicar: la operación queda ABIERTA en el diario.",
                               volver=url_for("maquina", destino=str(ct)) if str(ct) in arbol()["maquinas"] else url_for("inicio"))

    # ── 0.17.0: «Comparar» ───────────────────────────────────────────────────
    @app.post("/maquinas/<destino>/comparar")
    @requiere_desbloqueo
    def comparar_una(destino):
        """Lo que tiene la máquina frente a lo que dice la bóveda (boveda/comparar.py). Solo lectura."""
        ct = S.validar_destino(destino, maquinas())
        if ct not in {v["ct"] for v in despliegues().values()}:
            abort(404)
        motivo = solo_lectura_motivo()
        if motivo:
            return error(f"Solo lectura: {motivo}.", 409)
        CMP.una(ct)
        auditar("comparar", ct=ct)
        svc = request.form.get("volver", "")
        return redirect(url_for("ver_programa", svc=svc) if svc in despliegues() else url_for("maquina", destino=destino))

    @app.post("/comparar")
    @app.post("/salud/simular", endpoint="simular_pendientes")
    @app.post("/salud/verificar", endpoint="verificar")
    def comparar_todas():
        """Todas las máquinas. Con la bóveda cerrada no se puede calcular el .env, pero sí mirar por huellas lo que tiene cada sitio."""
        motivo = solo_lectura_motivo()
        if motivo:
            return error(f"Solo lectura: {motivo}.", 409)
        if desbloqueada():
            r, _ = CMP.todas([d["ct"] for d in despliegues().values()])
        else:
            r, filas = motor().verificar()
            ext("verificacion").guardar_filas(filas, ok=r.ok)
        auditar("comparar", ct="todas", resultado="ok" if r.ok else "con diferencias")
        return redirect(url_for("infraestructura") if request.form.get("volver") == "infraestructura" else url_for("inicio") + "#pendiente")

    # ── Programa nuevo ───────────────────────────────────────────────────────
    @app.get("/programas/nuevo")
    @requiere_desbloqueo
    def nuevo_programa():
        ct = request.args.get("ct", "").strip()           # 0.4.15: «Añadir programa aquí» desde una máquina
        ct = ct if INF.GUEST.fullmatch(ct) or ct in maquinas() else ""
        a = arbol()["maquinas"]
        if not ct and not request.args.get("ruta") and request.args.get("modo") != "mano":
            # 0.18.0: lo primero, la máquina: su ficha ofrece buscar lo que ya hay en ella.
            donde = [{**m, "buscar": plano(f"{m['texto']} {k} {m.get('nombre') or ''} {' '.join(p['svc'] for p in m['programas'])}")}
                     for k, m in sorted(a.items(), key=lambda kv: INF.orden(kv[0])) if m.get("alcanzable") is not False]
            return render_template("nuevo_donde.html", maquinas=donde)
        nombres = sorted(motor().mapa().get("services") or {})
        ruta = request.args.get("ruta", "").strip()       # 0.5: «Crear un programa con este fichero» (Buscar)
        ruta = ruta if ruta and _ruta_buena(ruta) else ""
        return render_template("nuevo_programa.html", maquinas=sorted(maquinas()), filas=range(FILAS_PROGRAMA),
                               nombres=nombres, reinicios=REINICIOS_WEB, ct=ct, ruta=ruta, maquina=a.get(ct),
                               migas=migas_de(ct) if ct in a else [("Servicios", url_for("lista_programas"))])

    def _filas_de_variables(svc: str, secret: bool = False) -> list:
        """Las filas de variables del formulario: [(VAR, accion, secreto)]. accion: generado, pegado o existente."""
        filas, vistas = [], set()
        for i in range(FILAS_PROGRAMA):
            crudo = request.form.get(f"v{i}_var", "").strip()
            if not crudo:
                continue
            var = S.validar_variable(crudo, secret)
            if var in vistas:
                raise S.EntradaInvalida(f"La variable {var} está dos veces.")
            vistas.add(var)
            accion = request.form.get(f"v{i}_origen", "generado")
            accion, _, elegido = accion.partition(":")     # «existente:NOMBRE»: un secreto que ya está en la bóveda
            if accion not in ("generado", "pegado", "existente"):
                raise S.EntradaInvalida("Origen del valor desconocido.")
            secreto = S.validar_nombre(elegido or request.form.get(f"v{i}_secreto", "")) if accion == "existente" else None
            filas.append((var, accion, secreto, i))
        nuevas = [var for var, accion, _, _ in filas if accion != "existente"]
        propuestos = nombres_propuestos(svc, nuevas, _nombres_de_secretos(motor().mapa())) if nuevas else {}
        return [(var, accion, secreto or S.validar_nombre(propuestos[var]), i) for var, accion, secreto, i in filas]

    @app.post("/programas/nuevo")
    @requiere_desbloqueo
    @escritura()
    def nuevo_programa_post():
        """0.4.11: un solo formulario. Crea el programa, sus secretos (generados, pegados o ya existentes) y la
        plantilla, y enseña directamente el ensayo de la entrega: lo siguiente es «Entregar». Nada toca el CT
        hasta entonces."""
        svc = S.validar_servicio(request.form.get("servicio"))
        ct = S.validar_destino(request.form.get("ct"), maquinas())
        ruta = S.validar_ruta(request.form.get("ruta", "").strip() or f"/opt/{svc}/.env")
        reinicio = request.form.get("reinicio", "compose")
        if reinicio == "":
            raise S.EntradaInvalida("Elige qué reiniciar después de escribir el .env (el «i» lo explica).")
        if reinicio not in REINICIOS_WEB:
            raise S.EntradaInvalida("Forma de reiniciar desconocida.")
        reinicio = reinicio_de(ruta, reinicio)
        unidad = S.validar_unidad(request.form.get("unidad"))
        if reinicio == "ninguno" and unidad:
            raise S.EntradaInvalida("Sin reinicio no hace falta unidad: déjala vacía.")
        mundo = request.form.get("mundo", "produccion")
        if mundo not in ("produccion", "desarrollo"):
            raise S.EntradaInvalida("Mundo desconocido.")
        nombres_ejemplo = S.nombres_de_env_example(request.form.get("env_example", ""))
        if motor().plantilla(svc) is not None:
            raise S.EntradaInvalida(f"Ya hay un programa {svc}: elige otro nombre.")
        filas = _filas_de_variables(svc, ruta.startswith(DESP.RAIZ_KUBERNETES))
        mapa = motor().mapa()
        ocupados = _nombres_de_secretos(mapa)
        nuevos = [secreto for _v, accion, secreto, _i in filas if accion != "existente"]
        if len(set(nuevos)) != len(nuevos):
            # Revisión de seguridad 0.5.1 (L1): dos filas con el mismo secreto nuevo, antes de escribir nada.
            raise S.EntradaInvalida("Dos variables darían el mismo nombre de secreto: cambia una de ellas.")
        for var, accion, secreto, _i in filas:
            seccion = MT.seccion_de(mapa, secreto)
            if accion == "existente" and seccion != "services":
                raise S.EntradaInvalida(f"{secreto}: no es un secreto de services (los de un .env).")
            if accion != "existente" and seccion is not None:
                raise S.EntradaInvalida(f"Ya hay un secreto {secreto}: en la fila de {var}, elige «Usar uno que ya "
                                        "tengo».")
            if accion != "existente" and secreto in ocupados:
                raise S.EntradaInvalida(f"«{secreto}» ya está en el vault sin estar en el mapa: en la fila de {var}, "
                                        "elige otro programa o usa la ficha del programa con otro nombre.")
        entrada = {"ct": ct, "env": ruta, **({"unidad": unidad} if unidad else {}),
                   **({"reinicio": reinicio} if reinicio != "compose" else {}),
                   **({"mundo": "desarrollo"} if mundo == "desarrollo" else {})}
        entrada = _exigir_programa_cabe(mapa, svc, entrada)
        valores = {}
        try:
            for var, accion, secreto, i in filas:
                if accion == "generado":
                    valores[var] = S.generar_valor(32, "alnum")
                elif accion == "pegado":
                    valores[var] = leer_valor(f"v{i}_")
                    g.sesion.recordar(valores[var])
            todas = list(dict.fromkeys([v for v, *_ in filas] + list(nombres_ejemplo)))
            avisos = []
            with motor().escritor(f"web programa {svc} ({por()})"):
                op = ext("diario").abrir("programa-nuevo", svc, [str(ct)], por())
                try:
                    motor().editar_mapa(lambda t: MT.anadir_despliegue(t, svc, entrada))
                    motor().editar_plantilla(svc, lambda t: MT.plantilla_nueva(svc, todas), crear=True)
                    for var, accion, secreto, _i in filas:
                        destino = {"ct": ct, "servicio": svc, "var": var}
                        if accion == "existente":
                            motor().editar_mapa(lambda t, n=secreto, d=destino: MT.anadir_destino(t, n, d))
                        else:
                            modo = "interna" if accion == "generado" else "externa"
                            avisos += _alta(secreto, "services", modo, valores[var], [destino], {})
                        motor().editar_plantilla(svc, lambda t, v=var, n=secreto: MT.fijar_linea_plantilla(
                            t, v, f"{v}=${{SECRET:{n}}}"))
                except Exception:
                    ext("diario").cerrar(op, "fallida")
                    raise
                ext("diario").cerrar(op, "completada")
        finally:
            for v in valores.values():
                S.borrar(v)
        auditar("programa-nuevo", servicio=svc, ct=ct, variables=len(todas), secretos=len(filas), mundo=mundo)
        aviso = (f"Programa {svc} creado con {len(filas)} secreto(s). Nada ha llegado aún al CT {ct}: esto es lo "
                 "que se escribiría. Si está bien, pulsa «Aplicar cambios».")
        if avisos:
            aviso += " " + " ".join(avisos)
        motivo = solo_lectura_motivo()
        if motivo:
            return redirect(url_for("ver_programa", svc=svc))
        return _pagina_ensayo(ct, aviso, svc)

    # ── Ficha del programa ───────────────────────────────────────────────────
    @app.post("/programas/<svc>/datos/ensayo")
    @requiere_desbloqueo
    @escritura()
    def programa_datos_ensayo(svc):
        programa(svc)
        plan = {"svc": svc, "accion": "datos", "campos": _campos_datos()}
        return _ensayo_mapa(svc, "programa-datos", plan, f"Datos de {svc}", False,
                            "programa_datos_aplicar")

    @app.post("/programas/<svc>/datos/aplicar")
    @requiere_desbloqueo
    @escritura()
    def programa_datos_aplicar(svc):
        programa(svc)
        _aplicar_programa(svc, "programa-datos")
        return render_template("resultado.html", titulo=f"Datos de {svc}", ok=True, texto=(
            "Mapa actualizado. El .env del CT no se ha tocado: para que el servicio lo use, ensaya la "
            "entrega y entrega (y reinicia si el registro lo pide)."), volver=url_for("ver_programa", svc=svc))

    @app.post("/programas/<svc>/valores/ensayo")
    @requiere_desbloqueo
    @escritura()
    def programa_valor_ensayo(svc):
        d = programa(svc)
        tpl = motor().plantilla(svc)
        if tpl is None:
            raise S.EntradaInvalida("Este programa no tiene plantilla: no hay donde poner valores.")
        var = S.validar_variable(request.form.get("var"), str(d.get("env")).startswith(DESP.RAIZ_KUBERNETES))
        actual = next((v for v in MT.variables_plantilla(tpl) if v["var"] == var), None)
        accion = request.form.get("accion", "")
        if accion == "fijar":
            if actual and actual["secretos"]:
                raise S.EntradaInvalida(f"{var} es un secreto: se cambia desde Asignar, no aquí.")
            plan = {"svc": svc, "accion": "valor", "var": var,
                    "valor": valor_de_configuracion(request.form.get("valor", ""))}
        elif accion == "quitar":
            if not actual or actual["secretos"]:
                raise S.EntradaInvalida(f"{var} no es un valor de configuración de esta plantilla.")
            plan = {"svc": svc, "accion": "quitar_valor", "var": var}
        else:
            raise S.EntradaInvalida("Acción desconocida.")
        despues = _plan_plantilla(tpl, plan)
        if despues == tpl:
            raise S.EntradaInvalida("No cambia nada.")
        antes_v = next((v["valor"] for v in MT.valores_plantilla(tpl) if v["var"] == var), None)
        cambios = [f"{var}: {_mostrar_valor(antes_v)} → "
                   f"{_mostrar_valor(plan['valor']) if plan['accion'] == 'valor' else '(se quita)'}"]
        auditar("programa-ensayo", servicio=svc, operacion=plan["accion"], variable=var)
        return _confirmar(svc, "programa-valores", plan, f"Valor de {svc}: {var}", cambios,
                          _diff(tpl, despues, plantilla=True), False,
                          url_for("programa_valores_aplicar", svc=svc), url_for("ver_programa", svc=svc))

    @app.post("/programas/<svc>/valores/aplicar")
    @requiere_desbloqueo
    @escritura()
    def programa_valores_aplicar(svc):
        programa(svc)
        _aplicar_programa(svc, "programa-valores")
        return render_template("resultado.html", titulo=f"Valores de {svc}", ok=True, texto=(
            "Plantilla actualizada. El .env del CT no se ha tocado: ensaya la entrega y entrega."),
            volver=url_for("ver_programa", svc=svc))

    @app.post("/programas/<svc>/mover/ensayo")
    @requiere_desbloqueo
    @escritura()
    def programa_mover_ensayo(svc):
        d = programa(svc)
        ct = S.validar_destino(request.form.get("ct"), maquinas())
        if ct == d["ct"]:
            raise S.EntradaInvalida(f"El programa ya está en el CT {ct}.")
        plan = {"svc": svc, "accion": "mover", "ct": ct}
        return _ensayo_mapa(svc, "programa-mover", plan, f"Mover {svc} del CT {d['ct']} al CT {ct}", True,
                            "programa_mover_aplicar")

    @app.post("/programas/<svc>/mover/aplicar")
    @requiere_desbloqueo
    @escritura()
    def programa_mover_aplicar(svc):
        programa(svc)
        _aplicar_programa(svc, "programa-mover")
        return render_template("resultado.html", titulo=f"Mover {svc}", ok=True, texto=(
            "Mapa actualizado: el programa y sus destinos apuntan al CT nuevo. El .env NO se ha copiado: "
            "ensaya la entrega en el CT nuevo y entrega."), volver=url_for("ver_programa", svc=svc))

    @app.post("/programas/<svc>/retirar/ensayo")
    @requiere_desbloqueo
    @escritura()
    def programa_retirar_ensayo(svc):
        programa(svc)
        plan = {"svc": svc, "accion": "retirar"}
        return _ensayo_mapa(svc, "programa-retirar", plan, f"Retirar {svc}", True, "programa_retirar_aplicar")

    @app.post("/programas/<svc>/retirar/aplicar")
    @requiere_desbloqueo
    @escritura()
    def programa_retirar_aplicar(svc):
        programa(svc)
        _aplicar_programa(svc, "programa-retirar")
        return render_template("resultado.html", titulo=f"Retirado {svc}", ok=True, revocar=False, texto=(
            "Sale de despliegues y de los destinos. Los secretos siguen en el vault. El .env del CT no se ha "
            "tocado: si el servicio sigue vivo, decide tú qué hacer con él."), volver=url_for("lista_programas"))

    # ── Destinos de cualquier formato (B1) ───────────────────────────────────
    @app.get("/programas/<svc>/destinos/nuevo")
    @requiere_desbloqueo
    def programa_destino_nuevo(svc):
        d = programa(svc)
        return render_template("destino_form.html", svc=svc, ct=d["ct"], accion="anadir", indice=None,
                               secreto="", nombres=_nombres_secretos(), formatos=FORMATOS_WEB, v={})

    @app.get("/programas/<svc>/destinos/<nombre>/<int:indice>")
    @requiere_desbloqueo
    def programa_destino_editar(svc, nombre, indice):
        d = programa(svc)
        if not S.NOMBRE_OK.match(nombre):
            abort(404)
        mapa = motor().mapa()
        seccion = MT.seccion_de(mapa, nombre)
        destinos = ((mapa.get(seccion) or {}).get(nombre) or {}).get("destinos") or [] if seccion else []
        if not 0 <= indice < len(destinos) or not isinstance(destinos[indice], dict) \
                or destinos[indice].get("servicio") != svc:
            abort(404)
        return render_template("destino_form.html", svc=svc, ct=d["ct"], accion="editar", indice=indice,
                               secreto=nombre, nombres=[], formatos=FORMATOS_WEB, v=destinos[indice])

    @app.post("/programas/<svc>/destinos/ensayo")
    @requiere_desbloqueo
    @escritura()
    def programa_destino_ensayo(svc):
        d = programa(svc)
        accion = request.form.get("accion", "")
        if accion not in ("anadir", "editar", "quitar"):
            raise S.EntradaInvalida("Acción desconocida.")
        nombre = S.validar_nombre(request.form.get("secreto", ""))
        mapa = motor().mapa()
        seccion = MT.seccion_de(mapa, nombre)
        if not seccion:
            raise S.EntradaInvalida("Ese secreto no está en el registro.")
        actuales = ((mapa.get(seccion) or {}).get(nombre) or {}).get("destinos") or []
        indice = None
        if accion in ("editar", "quitar"):
            try:
                indice = int(request.form.get("indice", ""))
            except ValueError:
                raise S.EntradaInvalida("Destino desconocido.") from None
            if not 0 <= indice < len(actuales) or not isinstance(actuales[indice], dict) \
                    or actuales[indice].get("servicio") != svc:
                raise S.EntradaInvalida("Ese destino no es de este programa.")
        if accion == "quitar":
            antes = actuales[indice]
            plan = {"svc": svc, "accion": "quitar", "secreto": nombre, "indice": indice, "destino": None}
            cambios = [f"Se quita el destino {indice} de «{nombre}»: {antes.get('formato')} en "
                       f"{antes.get('fichero') or '—'} (CT {antes.get('ct')}). El secreto sigue en el vault."]
            info = None
        else:
            destino = _destino_del_formulario(d["ct"], svc)
            _, info = motor().ensayar_destino(destino)
            plan = {"svc": svc, "accion": accion, "secreto": nombre, "indice": indice, "destino": destino}
            cambios = [f"«{nombre}» escribirá en {destino['formato']} {destino['fichero']} (CT {destino['ct']})"
                       + (f", clave {destino['clave']}" if destino.get("clave") else "") + "."]
        auditar("destino-ensayo", servicio=svc, operacion=accion, secreto=nombre,
                formato=(plan["destino"] or {}).get("formato"))
        ok = info is None or info["ok"]
        p = nuevo_pendiente("destino", {"plan": plan, "cambios": cambios}) if ok else None
        pagina = render_template("programa_confirmar.html", svc=svc, titulo=f"Destino de {svc}: {nombre}",
                                 cambios=cambios, diff="", peligro=accion == "quitar", ensayo=info,
                                 pendiente=p.id if p else None,
                                 bloqueo="El ensayo no deja escribir: corrige el destino y ensaya otra vez.",
                                 aplicar_url=url_for("programa_destino_aplicar", svc=svc),
                                 volver_url=url_for("ver_programa", svc=svc))
        return (pagina, 200) if ok else (pagina, 400)

    @app.post("/programas/<svc>/destinos/aplicar")
    @requiere_desbloqueo
    @escritura()
    def programa_destino_aplicar(svc):
        programa(svc)
        p = tomar_pendiente("destino")
        plan = p.datos["plan"]
        if plan["svc"] != svc:
            raise Conflicto("El ensayo confirmado es de otro programa.")
        nombre, accion, indice, destino = plan["secreto"], plan["accion"], plan["indice"], plan["destino"]
        with motor().escritor(f"web destino {svc} {accion} ({por()})"):
            exigir_mismo_estado(p)
            op = ext("diario").abrir(f"destino-{accion}", nombre, [f"{svc}:{accion}"], por())
            try:
                if accion == "anadir":
                    motor().editar_mapa(lambda t: MT.anadir_destino(t, nombre, destino))
                else:
                    motor().editar_mapa(lambda t: MT.cambiar_destino(t, nombre, indice, destino))
            except Exception:
                ext("diario").cerrar(op, "fallida")
                raise
            ext("diario").paso(op, "mapa", "escrito")
            ext("diario").cerrar(op, "completada")
        auditar("destino-" + accion, servicio=svc, secreto=nombre, formato=(destino or {}).get("formato"))
        return render_template("resultado.html", titulo=f"Destino de {svc}: {nombre}", ok=True, texto=(
            "Guardado en el registro. El fichero del CT no se ha tocado: ensaya la entrega y entrega."),
            volver=url_for("ver_programa", svc=svc))

    # ── Rotar: flujo único (paso 6a, B3) ─────────────────────────────────────
    # Dónde se usa → copias no declaradas (autoriza) → ensayo → confirmar → aplicar → verificar. Cada modo
    # llama a su orden del motor. Un valor pegado solo viaja por stdin, y su sesión lo olvida al aplicar.
    @app.get("/secretos/<nombre>/rotar")
    @requiere_desbloqueo
    def rotar(nombre):
        f, _ = buscar_secreto(nombre)
        filas = []
        if not solo_lectura_motivo() and f["destinos"]:
            _, filas = motor().verificar(nombre)
        flujo, motivo = flujo_de_rotacion(f)
        autoriza, motivo_copias = copias_vigentes(nombre)
        salida_copias = ""
        c = ext("copias").get(nombre)
        if (f["seccion"] == "services" and flujo and not solo_lectura_motivo()
                and (not c or ahora() - c["cuando"] > VIDA_COPIAS or c["estado"] != motor().huella_estado())):
            # 0.8.14 (A5): las copias se buscan solas al abrir Rotar (solo lectura). Una búsqueda vigente no se repite.
            salida_copias = _buscar_copias(nombre).texto
            autoriza, motivo_copias = copias_vigentes(nombre)
        from . import agentes_web as AGW
        enviado = AGW.para_rotar(nombre, request.args.get("propuesta", "")) if flujo == "externa" else None
        return render_template("rotar.html", s=f, filas=filas, flujo=flujo, motivo=motivo, autoriza=autoriza, enviado=enviado,
                               motivo_copias=motivo_copias, copias=ext("copias").get(nombre), salida_copias=salida_copias,
                               destinos=plan_de_destinos(f), bd=copias_de_bd(nombre),
                               pendientes_bd=copias_pendientes(nombre))

    def _buscar_copias(nombre):
        estado = motor().huella_estado()        # antes de buscar: si cambia durante la búsqueda, no vale
        cuando = ahora()
        r = motor().buscar_copias(nombre, g.sesion.clave())
        ext("copias")[nombre] = {"rc": r.rc, "estado": estado, "cuando": cuando}
        auditar("buscar-copias", secreto=nombre, rc=r.rc)
        return r

    @app.post("/secretos/<nombre>/copias")
    @requiere_desbloqueo
    def copias(nombre):
        f, _ = buscar_secreto(nombre)
        motivo = solo_lectura_motivo()
        if motivo:
            return error(f"Solo lectura: {motivo}.", 409)
        if f["seccion"] != "services":
            raise S.EntradaInvalida("buscar-copias solo mira services: en infrastructure no hay manera de "
                                    "autorizar una rotación.")
        r = _buscar_copias(nombre)
        return render_template("resultado.html", titulo=f"Copias no declaradas de {nombre}", ok=r.rc == 0,
                               texto={0: "Ninguna copia fuera de lo declarado.", 1: "Hay copias fuera del mapa: "
                                      "declara esos destinos antes de rotar.", 2: "INCOMPLETO: algún CT o VM no respondió;"
                                      " no autoriza a rotar."}.get(r.rc, "La búsqueda falló."),
                               salida=r.texto, volver=url_for("rotar", nombre=nombre))

    @app.post("/secretos/<nombre>/rotar/ensayo")
    @requiere_desbloqueo
    @escritura()
    def rotar_ensayo(nombre):
        f, _ = buscar_secreto(nombre)
        flujo, motivo = flujo_de_rotacion(f)
        if flujo is None:
            return error(f"No se rota desde aquí: {motivo}.", 409)
        autoriza, motivo_copias = copias_vigentes(nombre)
        if not autoriza:
            return error(motivo_copias, 409)
        clave = g.sesion.clave()
        if flujo == "interna":
            r, plan = motor().rotar_interna(nombre, False, clave)
            if not plan["plan"]:
                return error(f"No se puede rotar desde aquí: {plan['error'] or r.texto[:300]}", 409)
            p = nuevo_pendiente("rotar", {"nombre": nombre, "modo": "interna"})
            auditar("rotar-ensayo", secreto=nombre, modo="interna")
            return render_template("rotar_confirmar.html", s=f, flujo=flujo, plan=plan["plan"],
                                   reinicios=plan["reinicios"], pendiente=p.id, bloques=[], texto="", ruta=None,
                                   bd=copias_de_bd(nombre))
        if flujo == "externa":
            if f["seccion"] != "services":
                raise S.EntradaInvalida("En la v1 solo se rotan desde la web los secretos de services.")
            de, nota = {}, ""
            if request.form.get("origen") == "enviado":          # 0.14.0: el que mandó quien lo propuso
                from . import agentes_web as AGW
                pro, valor = AGW.valor_para_rotar(nombre, request.form.get("propuesta", ""))
                de, nota = {"propuesta": pro["id"], "lo_mando": pro["testigo"]["nombre"]}, AGW.nota_del_valor(pro, valor)
                if f["tipo"]:
                    valor = clave_pegada(f["tipo"], bytes(valor).decode("utf-8", "replace"))
                    g.sesion.recordar(valor)
            else:
                valor = leer_valor(seccion=f["seccion"], tipo=f["tipo"])
                g.sesion.recordar(valor)
            cts = cts_desplegables(f)
            bloques = []
            for ct in cts:
                bloques += ensayar(ct)[1]
            formateados = [_ensayo_formateado(nombre, i, d) for i, d in en_su_fichero(nombre)[0]]
            p = nuevo_pendiente("rotar", {"nombre": nombre, "modo": "externa", "seccion": f["seccion"], "cts": cts, **de},
                                valor)
            auditar("rotar-ensayo", secreto=nombre, modo="externa")
            return render_template("rotar_confirmar.html", s=f, flujo=flujo, plan=plan_de_destinos(f), reinicios="",
                                   pendiente=p.id, bloques=bloques, texto="", ruta=None, bd=[], nota=nota, formateados=formateados,
                                   publica=publica_de(f, valor), minutos=VIDA_PENDIENTE // 60)
        if flujo in ("postgres", "mysql"):
            r = motor().rotar_clave_bd(nombre, _rol_de(f), False, clave)
            if not r.ok:
                return error(f"No se puede rotar desde aquí: {r.texto[:300]}", 409)
            p = nuevo_pendiente("rotar", {"nombre": nombre, "modo": flujo, "rol": _rol_de(f)})
            auditar("rotar-ensayo", secreto=nombre, modo=flujo)
            return render_template("rotar_confirmar.html", s=f, flujo=flujo, plan=plan_de_destinos(f), reinicios="",
                                   pendiente=p.id, bloques=[], texto=r.texto, ruta=None, bd=[])
        # derivada con herramienta
        r, info = motor().derivada_ensayo(nombre, clave)
        if not info["ok"]:
            return error(f"No se puede rotar desde aquí: {info['motivo'] or r.texto[:300]}", 409)
        p = nuevo_pendiente("rotar", {"nombre": nombre, "modo": "derivada"})
        auditar("rotar-ensayo", secreto=nombre, modo="derivada")
        return render_template("rotar_confirmar.html", s=f, flujo=flujo, plan=plan_de_destinos(f), reinicios="",
                               pendiente=p.id, bloques=[], texto=r.texto, ruta=None, bd=[], info=info)

    @app.post("/secretos/<nombre>/rotar/entregar")
    @requiere_desbloqueo
    @escritura()
    def rotar_entregar(nombre):
        """Derivada: genera la contraseña y la deja en un fichero 0600 de /dev/shm. El servidor no cambia."""
        f, _ = buscar_secreto(nombre)
        p = pendiente_vigente("rotar")
        if p.datos["nombre"] != nombre or p.datos["modo"] != "derivada":
            raise Conflicto("El ensayo confirmado es de otro secreto o de otro modo. Vuelve a ensayar.")
        with motor().escritor(f"web entregar contraseña {nombre} ({por()})"):
            exigir_mismo_estado(p)
            _cancelar_entrega(p.datos)                  # una entrega anterior de este ensayo, si la hay
            r, info = motor().derivada_entregar(nombre, g.sesion.clave())
            if info["ok"]:
                try:
                    p.datos["op"] = _registrar_entrega(nombre, info["ruta"])
                except Exception:
                    _cancelar_entrega({"ruta": info["ruta"]})   # ni una contraseña sin operación en el diario
                    raise
                p.datos["ruta"] = info["ruta"]
        if not info["ok"]:
            return error(f"No se pudo entregar la contraseña: {info['motivo'] or r.texto[:300]}", 409)
        auditar("rotar-entregada", secreto=nombre, modo="derivada")
        return render_template("rotar_confirmar.html", s=f, flujo="derivada", plan=plan_de_destinos(f), reinicios="",
                               pendiente=p.id, bloques=[], texto="", ruta=info["ruta"], bd=[], info=None)

    @app.post("/secretos/<nombre>/rotar/cancelar")
    @requiere_desbloqueo
    def rotar_cancelar(nombre):
        buscar_secreto(nombre)
        p = g.sesion.pendientes.pop(request.form.get("pendiente", ""), None)
        if p is not None:
            S.borrar(p.valor)
            _cancelar_entrega(p.datos)
        return redirect(url_for("rotar", nombre=nombre))

    @app.post("/secretos/<nombre>/rotar/aplicar")
    @requiere_desbloqueo
    @escritura()
    def rotar_aplicar(nombre):
        f, _ = buscar_secreto(nombre)
        p = tomar_pendiente("rotar")
        modo = p.datos["modo"]
        if p.datos["nombre"] != nombre:
            S.borrar(p.valor)
            _cancelar_entrega(p.datos)
            raise Conflicto("El ensayo confirmado es de otro secreto.")
        if modo == "derivada" and (not p.datos.get("ruta") or p.datos.get("op") not in ext("diario").abiertas()):
            raise Conflicto("La contraseña no está entregada o caducó: genérala otra vez.")
        propuesta = p.datos.get("propuesta")
        if propuesta:
            from . import agentes_web as AGW
            if AGW.para_rotar(nombre, propuesta) is None:        # la retiraron o la rechazaron con la página abierta
                S.borrar(p.valor)
                raise Conflicto("Esa propuesta ya no está aprobada: no se ha cambiado nada.")
        clave = g.sesion.clave()
        avisos, resultados, filas, ok, rotado = [], [], [], False, False
        try:
            with motor().escritor(f"web rotar {nombre} ({por()})"):
                exigir_mismo_estado(p)
                if modo == "interna":
                    r, _plan = motor().rotar_interna(nombre, True, clave, por())
                    # rc 3: rotado, pero quedan copias en bases de datos por marcar: la operación sigue abierta.
                    resultados.append({"ct": "—", "ok": r.rc in (0, 3), "texto": r.texto})
                    rotado = r.rc in (0, 3)
                    ok = r.rc == 0
                elif modo == "externa":
                    resultados, avisos, ok, rotado = aplicar_valor_nuevo(nombre, p, clave, "rotar-externa")
                elif modo in ("postgres", "mysql"):
                    r = motor().rotar_clave_bd(nombre, p.datos["rol"], True, clave)
                    resultados.append({"ct": "BD", "ok": r.ok, "texto": r.texto})
                    ok = rotado = r.ok
                else:                                      # derivada
                    r = motor().derivada_aplicar(nombre, p.datos["ruta"], clave)
                    resultados.append({"ct": "BD", "ok": r.ok, "texto": r.texto})
                    ok = rotado = r.ok
                    # El motor destruye la entrega pase lo que pase: ya no hay nada que barrer.
                    p.datos.pop("ruta", None)
                    _cerrar_operacion(p.datos.pop("op"), "completada" if ok else "fallida")
                if rotado and modo != "externa":          # la externa ya las regeneró tras escribir el vault
                    aviso = regenerar_huellas()
                    avisos += [aviso] if aviso else []
        finally:
            S.borrar(p.valor)
            if modo == "derivada" and not ok:
                _cancelar_entrega(p.datos, "fallida")  # si el aplicar no llegó a correr, la entrega sigue ahí
        if ok:
            ok, filas, sin = verificar_lo_nuevo(nombre)
            avisos += sin
        no_pasa = rotado and any(NO_PASA in x["texto"] for x in resultados)
        ok = ok and not no_pasa
        pendientes = copias_pendientes(nombre) if rotado else []
        auditar("rotar", secreto=nombre, modo=modo, resultado="ok" if ok else "fallo",
                copias_pendientes=len(pendientes), **({"lo_mando": p.datos["lo_mando"]} if propuesta and rotado else {}))
        if propuesta and rotado:
            AGW.rotada(propuesta)
        if pendientes and rotado:
            texto = (f"Rotado. La operación sigue ABIERTA: falta marcar {len(pendientes)} copia(s) en bases de "
                     "datos. Márcalas aquí, con la huella del valor nuevo.")
        else:
            texto = "" if ok or no_pasa else "La rotación no terminó bien: revisa la operación en el Resumen."
        if no_pasa:
            texto = f"{ROTADO_NO_PASA} {texto}".strip()
        conocidas = {_huella_del_valor_nuevo(x["op"]) for x in pendientes}
        resultados = [{**x, "texto": _sin_huella(x["texto"], conocidas)} for x in resultados]
        return render_template("resultado.html", titulo=f"Rotar {nombre}", ok=ok or bool(pendientes and rotado and not no_pasa),
                               resultados=resultados, avisos=avisos, filas=filas, revocar=modo == "externa", s=f, vieja=f["huella_publica"],
                               texto=_sin_huella(texto, conocidas), volver=url_for("ver_secreto", nombre=nombre),
                               bd_pendientes=pendientes, nombre=nombre)

    @app.post("/secretos/<nombre>/bd/marcar")
    @requiere_desbloqueo
    @escritura(libre=False)
    def bd_marcar(nombre):
        """Una persona confirma que la copia en la base ya tiene el valor nuevo. La web exige la huella del
        valor nuevo (la del diario) antes de llamar al motor. El motor también acepta `--sin-huella` desde la CLI;
        la web nunca lo usa."""
        buscar_secreto(nombre)
        op, bd = request.form.get("op", ""), request.form.get("bd", "")
        huella = request.form.get("huella", "").strip().lower()
        pendiente = next((x for x in copias_pendientes(nombre) if x["op"] == op and x["bd"] == bd), None)
        if pendiente is None:
            raise Conflicto("Esa copia no está pendiente: quizá ya se marcó o su operación se cerró.")
        if not HUELLA_BD.match(huella):
            raise S.EntradaInvalida("La huella son 10 caracteres hexadecimales: la del valor nuevo.")
        esperada = _huella_del_valor_nuevo(op)
        if not esperada or not secrets.compare_digest(huella, esperada):
            raise S.EntradaInvalida("La huella no es la del valor nuevo de esa rotación: no se marca.")
        with motor().escritor(f"web marcar-bd {op} {bd} ({por()})"):
            r = motor().marcar_bd(op, bd, huella, por())
        ok = r.rc in (0, 3)
        auditar("marcar-bd", secreto=nombre, copia=bd, resultado="ok" if ok else "fallo")
        return render_template("resultado.html", titulo=f"Copia {bd} de {nombre}", ok=ok,
                               texto=r.texto if not ok else ("Marcada. Quedan copias por marcar."
                                                             if r.rc == 3 else "Marcada. La operación está cerrada."),
                               volver=url_for("ver_secreto", nombre=nombre), bd_pendientes=copias_pendientes(nombre),
                               nombre=nombre)

    # ── Retirar ──────────────────────────────────────────────────────────────
    def _plantillas_que_usan(nombre: str) -> list:
        return [svc for svc in despliegues()
                if any(nombre in v["secretos"] for v in MT.variables_plantilla(motor().plantilla(svc) or ""))]

    def _plan_retirar(nombre: str, f: dict) -> dict:
        """0.8.14 (A6): retirar un secreto con destinos en un solo plan. Las líneas de cada plantilla que lo usan, las
        máquinas donde se vuelve a entregar, los ficheros de otro formato que se quedan donde están y los destinos
        que la bóveda no sabe tocar (sin servicio): con alguno de esos, no hay plan y se dice por qué."""
        desp = despliegues()
        servicios = set(_plantillas_que_usan(nombre))
        sueltos, ficheros = [], []
        for d in f["destinos"]:
            if d.get("servicio") in desp:
                servicios.add(d["servicio"])
                if (d.get("formato") or "env") != "env":
                    ficheros.append({"servicio": d["servicio"], "ct": desp[d["servicio"]]["ct"],
                                     "fichero": d.get("fichero") or d.get("formato")})
            else:
                sueltos.append(d)
        lineas = [{"svc": svc, "var": v["var"]} for svc in sorted(servicios)
                  for v in MT.variables_plantilla(motor().plantilla(svc) or "") if nombre in v["secretos"]]
        cts = sorted({desp[svc]["ct"] for svc in servicios}, key=str)
        return {"lineas": lineas, "cts": cts, "ficheros": ficheros, "sueltos": sueltos}

    @app.get("/secretos/<nombre>/retirar")
    @requiere_desbloqueo
    def retirar(nombre):
        f, _ = buscar_secreto(nombre)
        return render_template("retirar.html", s=f, plan=_plan_retirar(nombre, f))

    @app.post("/secretos/<nombre>/retirar/ensayo")
    @requiere_desbloqueo
    @escritura()
    def retirar_ensayo(nombre):
        f, _ = buscar_secreto(nombre)
        plan = _plan_retirar(nombre, f)
        if plan["sueltos"]:
            return error("Tiene destinos sin servicio: la bóveda no sabe quitarlos. Quítalos del mapa a mano.", 409)
        p = nuevo_pendiente("retirar", {"nombre": nombre, "seccion": f["seccion"], "en_vault": f["en_vault"],
                                        "plan": plan})
        return render_template("retirar.html", s=f, plan=plan, pendiente=p.id, ensayo=True)

    @app.post("/secretos/<nombre>/retirar/aplicar")
    @requiere_desbloqueo
    @escritura()
    def retirar_aplicar(nombre):
        f, _ = buscar_secreto(nombre)
        p = tomar_pendiente("retirar")
        if p.datos["nombre"] != nombre:
            raise Conflicto("El ensayo confirmado ya no vale. Vuelve a ensayar.")
        plan = p.datos.get("plan") or {"lineas": [], "cts": [], "ficheros": [], "sueltos": []}
        avisos, resultados, ok = [], [], True
        with motor().escritor(f"web retirar {nombre} ({por()})"):
            exigir_mismo_estado(p)
            op = ext("diario").abrir("retirar", nombre, [str(c) for c in plan["cts"]], por())
            # 1. La variable sale de cada plantilla. 2. Se entrega en cada máquina. 3. Solo si todas salieron bien,
            # fuera del vault y del mapa: lo que aún tiene destinos sin tocar no se quita (la operación queda abierta).
            for linea in plan["lineas"]:
                motor().editar_plantilla(linea["svc"], lambda t, v=linea["var"]: MT.quitar_linea_plantilla(t, v))
                ext("diario").paso(op, f"{linea['svc']}:{linea['var']}", "quitada")
            # 0.9.9: estas sí se quitan. 0.9.10: cada una solo en el .env de su programa: una variable que se llama igual en
            # otra máquina y puso alguien a mano se borraba sin que nadie la viera (auditoría 2026-12). Y también las que ya
            # no están en la plantilla porque un intento anterior la cambió y luego falló: si no, repetir no acababa nunca.
            desp = despliegues()
            suyas = {(linea["svc"], linea["var"]) for linea in plan["lineas"]} \
                | {(d["servicio"], d["var"]) for d in f["destinos"] if d.get("servicio") in desp and d.get("var")
                   and (d.get("formato") or "env") == "env"}
            for ct in plan["cts"]:
                quitadas = sorted(f"{svc}:{var}" for svc, var in suyas if desp[svc]["ct"] == ct) or None
                r = motor().desplegar(ct, g.sesion.clave(), quitadas,
                                      solo=sorted({svc for svc, _ in suyas if desp[svc]["ct"] == ct}) or None)
                ext("diario").paso(op, str(ct), "aplicado" if r.ok else "fallo")
                resultados.append({"ct": ct, "ok": r.ok, "texto": r.texto})
                ok &= r.ok
                if not r.ok:
                    break
            if ok:
                if f["en_vault"] and not f.get("partido"):    # las subclaves de uno partido no se quitan desde aquí
                    r = motor().quitar_del_vault(nombre, f["seccion"], g.sesion.clave())
                    if not r.ok:
                        ext("diario").cerrar(op, "fallo-vault")
                        raise Conflicto(f"No se pudo quitar del vault: {r.texto[:300]}")
                    ext("diario").paso(op, "vault", "quitado")
                motor().editar_mapa(lambda t: MT.quitar_entrada(t, f["seccion"], nombre))
                ext("diario").paso(op, "mapa", "quitado")
                aviso = regenerar_huellas()
                avisos += [aviso] if aviso else []
                ext("diario").cerrar(op, "completada")
        comprobacion = comprobar_entregadas(plan["cts"]) if ok and plan["cts"] else []
        auditar("retirar", secreto=nombre, resultado="ok" if ok else "fallo")
        if not ok:
            return render_template("resultado.html", titulo=f"Retirar {nombre}", ok=False, resultados=resultados,
                                   texto=("La variable ya no está en las plantillas, pero una entrega falló: el secreto "
                                          "sigue en el vault y en el mapa. La operación queda abierta en el Resumen."),
                                   volver=url_for("ver_secreto", nombre=nombre))
        for x in plan["ficheros"]:
            avisos.append(f"El fichero {x['fichero']} de {x['servicio']} (máquina {x['ct']}) sigue en la máquina con "
                          "el valor viejo: bórralo allí si ya no se usa.")
        return render_template("resultado.html", titulo=f"Retirado {nombre}", ok=True, avisos=avisos, revocar=True,
                               resultados=resultados, comprobacion=comprobacion, s=f,
                               texto="Quitado del vault y del mapa. Borrar NO revoca: revócalo en el proveedor.",
                               volver=url_for("lista_secretos"))

    # ── 0.8.2: valores del vault sin secreto en el mapa ─────────────────────
    @app.get("/vault/sobrantes")
    def vault_sobrantes():
        return render_template("sobrantes.html", sobrantes=sobrantes())

    # 0.8.14 (A9): los sobrantes que valen lo mismo que un secreto del mapa se quitan de una vez: no pierden nada. Los
    # que no tienen igual siguen yendo uno a uno, con su aviso.
    def _duplicados():
        return [s for s in sobrantes() if s["se_quita"] and s["igual_a"]]

    @app.post("/vault/sobrantes-duplicados/ensayo")
    @requiere_desbloqueo
    @escritura()
    def duplicados_ensayo():
        dup = _duplicados()
        if not dup:
            raise Conflicto("No queda ningún sobrante con el mismo valor que un secreto del mapa.")
        p = nuevo_pendiente("quitar-duplicados", {"nombres": [s["nombre"] for s in dup]})
        return render_template("sobrantes.html", sobrantes=sobrantes(), duplicados=dup, pendiente=p.id)

    @app.post("/vault/sobrantes-duplicados/aplicar")
    @requiere_desbloqueo
    @escritura()
    def duplicados_aplicar():
        p = tomar_pendiente("quitar-duplicados")
        avisos, quitados, fallo = [], [], ""
        with motor().escritor(f"web quitar duplicados del vault ({por()})"):
            exigir_mismo_estado(p)
            ahora_dup = {s["nombre"]: s for s in _duplicados()}
            # Solo los que siguen teniendo igual: si uno dejó de tenerlo, no se toca (y se dice).
            nombres = [n for n in p.datos["nombres"] if n in ahora_dup]
            op = ext("diario").abrir("quitar-del-vault", "duplicados", nombres, por())
            for n in nombres:
                r = motor().quitar_del_vault(n, "services", g.sesion.clave())
                ext("diario").paso(op, n, "quitado" if r.ok else "fallo")
                if not r.ok:
                    fallo = f"No se pudo quitar {ahora_dup[n]['clave']}: {r.texto[:300]}"
                    break
                quitados.append(ahora_dup[n]["clave"])
            if quitados:
                aviso = regenerar_huellas()
                avisos += [aviso] if aviso else []
            ext("diario").cerrar(op, "fallo-vault" if fallo else "completada")
        auditar("quitar-duplicados", secretos=quitados, resultado="fallo" if fallo else "ok")
        texto = fallo or (f"Quitados del vault: {', '.join(quitados)}. Cada uno tenía el mismo valor que un secreto "
                          "del mapa: no se ha perdido nada.")
        return render_template("resultado.html", titulo="Quitar los duplicados", ok=not fallo, avisos=avisos,
                               texto=texto, volver=url_for("vault_sobrantes"))

    @app.post("/vault/sobrantes/<nombre>/ensayo")
    @requiere_desbloqueo
    @escritura()
    def sobrante_ensayo(nombre):
        s = buscar_sobrante(nombre)
        p = nuevo_pendiente("quitar-sobrante", {"nombre": nombre, "clave": s["clave"]})
        return render_template("sobrantes.html", sobrantes=sobrantes(), elegido=s, pendiente=p.id)

    @app.post("/vault/sobrantes/<nombre>/aplicar")
    @requiere_desbloqueo
    @escritura()
    def sobrante_aplicar(nombre):
        s = buscar_sobrante(nombre)
        p = tomar_pendiente("quitar-sobrante")
        if p.datos["nombre"] != nombre:
            raise Conflicto("El ensayo confirmado ya no vale. Vuelve a ensayar.")
        avisos = []
        with motor().escritor(f"web quitar del vault {s['clave']} ({por()})"):
            exigir_mismo_estado(p)
            op = ext("diario").abrir("quitar-del-vault", nombre, [], por())
            r = motor().quitar_del_vault(nombre, "services", g.sesion.clave())
            if not r.ok:
                ext("diario").cerrar(op, "fallo-vault")
                raise Conflicto(f"No se pudo quitar del vault: {r.texto[:300]}")
            ext("diario").paso(op, "vault", "quitado")
            aviso = regenerar_huellas()
            avisos += [aviso] if aviso else []
            ext("diario").cerrar(op, "completada")
        auditar("quitar-sobrante", secreto=nombre)
        texto = (f"Quitado {s['clave']} del vault. {falta_publicar()} "
                 + (f"Tenía el mismo valor que {', '.join(s['igual_a'])}: no se ha perdido nada."
                    if s["igual_a"] else "Borrar NO revoca: si ese valor se usa en algún sitio, revócalo allí."))
        return render_template("resultado.html", titulo=f"Quitado {s['clave']}", ok=True, avisos=avisos,
                               texto=texto, volver=url_for("vault_sobrantes"))

    # ── Revelar ──────────────────────────────────────────────────────────────
    # ── Cambiar el valor (0.4): el CRUD de un secreto que ya existe ─────────
    @app.get("/secretos/<nombre>/valor")
    @requiere_desbloqueo
    def cambiar_valor(nombre):
        f, _ = buscar_secreto(nombre)
        return render_template("valor.html", s=f, destinos=plan_de_destinos(f), aviso=AVISO_VALOR.get(f["modo"], ""),
                               cts=cts_desplegables(f))

    @app.post("/secretos/<nombre>/valor/ensayo")
    @requiere_desbloqueo
    @escritura()
    def cambiar_valor_ensayo(nombre):
        f, _ = buscar_secreto(nombre)
        if f["seccion"] != "services":
            return error("Los secretos de infrastructure no se cambian desde la web: hace falta la clave «infra», "
                         "que la bóveda no tiene.", 409)
        valor = leer_valor(seccion=f["seccion"], tipo=f["tipo"])
        g.sesion.recordar(valor)
        cts = cts_desplegables(f)
        bloques = []
        for ct in cts:
            bloques += ensayar(ct)[1]
        formateados = [_ensayo_formateado(nombre, i, d) for i, d in en_su_fichero(nombre)[0]]
        p = nuevo_pendiente("valor", {"nombre": nombre, "seccion": f["seccion"], "cts": cts}, valor)
        auditar("valor-ensayo", secreto=nombre, destinos=len(cts))
        return render_template("valor_confirmar.html", s=f, plan=plan_de_destinos(f), cts=cts, bloques=bloques, formateados=formateados,
                               pendiente=p.id, aviso=AVISO_VALOR.get(f["modo"], ""))

    @app.post("/secretos/<nombre>/valor/aplicar")
    @requiere_desbloqueo
    @escritura()
    def cambiar_valor_aplicar(nombre):
        f, _ = buscar_secreto(nombre)
        p = tomar_pendiente("valor")
        if p.datos["nombre"] != nombre:
            S.borrar(p.valor)
            raise Conflicto("El ensayo confirmado es de otro secreto.")
        clave = g.sesion.clave()
        try:
            with motor().escritor(f"web valor {nombre} ({por()})"):
                exigir_mismo_estado(p)
                resultados, avisos, ok, escrito = aplicar_valor_nuevo(nombre, p, clave, "cambiar-valor")
        finally:
            S.borrar(p.valor)
        filas = []
        if ok and f["destinos"]:
            ok, filas, sin = verificar_lo_nuevo(nombre)
            avisos += sin
        auditar("valor-cambiado", secreto=nombre, resultado="ok" if ok else ("vault" if escrito else "fallo"))
        texto = "" if ok else ("El valor está en el vault, pero algún destino falló: revisa la operación en el Resumen."
                               if escrito else "No se cambió nada: el vault no aceptó el valor.")
        return render_template("resultado.html", titulo=f"Cambiar el valor de {nombre}", ok=ok, resultados=resultados,
                               avisos=avisos, filas=filas, revocar=False, s=f, texto=texto,
                               volver=url_for("ver_secreto", nombre=nombre), bd_pendientes=[], nombre=nombre)

    @app.get("/secretos/<nombre>/revelar")
    @requiere_desbloqueo
    def revelar(nombre):
        f, _ = buscar_secreto(nombre)
        return render_template("revelar.html", s=f, volver=request.args.get("volver", ""))

    @app.post("/secretos/<nombre>/revelar")
    def revelar_post(nombre):
        if not desbloqueada():
            return error("Revelar necesita la sesión desbloqueada.", 403)
        f, _ = buscar_secreto(nombre)
        if not request.form.get("frase"):
            auditar("revelar-sin-frase", secreto=nombre)
            return error("Revelar vuelve a pedir la frase.", 403)
        ident, resp = comprobar_frase()
        if resp:
            return resp
        if ident is None:
            auditar("revelar-fallido", secreto=nombre)
            return error("Frase incorrecta.", 403)
        S.borrar(ident)
        valor = motor().revelar(nombre, f["seccion"], g.sesion.clave())
        g.sesion.recordar(valor)
        auditar("revelar", secreto=nombre)
        try:
            return render_template("revelado.html", s=f, valor=bytes(valor).decode(errors="replace"),
                                   volver=request.form.get("volver", ""))
        finally:
            S.borrar(valor)

    # ── 0.8.4: ficheros enteros (entornos-locales) ──────────────────────────
    def _entornos():
        e = motor().entornos()
        if e is None:
            abort(404)
        return e

    def _entorno_pedido(datos) -> tuple:
        """(ruta, máquina o None) de un enlace o formulario, si existe en el fichero; si no, 404."""
        e, ruta, maq = _entornos(), datos.get("ruta", ""), datos.get("maquina", "") or None
        if (maq is None and ruta not in e["rutas"]) or (maq is not None and ruta not in e["por_maquina"].get(maq, [])):
            abort(404)
        return ruta, maq

    def enteros_de(destino: str) -> list:
        """0.8.14: los ficheros enteros de una máquina, sin descifrar (para su ficha)."""
        try:
            e = motor().entornos()
        except Exception:                                   # noqa: BLE001 - la ficha no se cae por esto
            return []
        return list((e or {}).get("por_maquina", {}).get(destino, []))

    @app.get("/entornos")
    @requiere_desbloqueo
    def entornos():
        """0.8.14: los ficheros enteros van en la ficha de su máquina. Esta página queda para los que el fichero aún
        no dice de qué máquina son (el formato de la 0.8.4) y como índice."""
        e = motor().entornos()
        if e and not e.get("error") and not e["rutas"] and len(e.get("por_maquina", {})) == 1:
            return redirect(url_for("maquina", destino=next(iter(e["por_maquina"]))) + "#ficheros-enteros")
        publicas = _publicas_de(g.sesion.clave()) if e else set()
        abre = bool(e and publicas & set(e["destinatarios"]))
        return render_template("entornos.html", e=e, abre=abre, publicas=sorted(publicas),
                               maquinas=arbol()["maquinas"])

    @app.get("/entornos/revelar")
    @requiere_desbloqueo
    def revelar_entorno():
        ruta, maq = _entorno_pedido(request.args)
        return render_template("revelar_entorno.html", ruta=ruta, maquina=maq)

    @app.post("/entornos/revelar")
    def revelar_entorno_post():
        if not desbloqueada():
            return error("Revelar necesita la sesión desbloqueada.", 403)
        ruta, maq = _entorno_pedido(request.form)
        if not request.form.get("frase"):
            auditar("revelar-entorno-sin-frase", fichero=ruta)
            return error("Revelar vuelve a pedir la frase.", 403)
        ident, resp = comprobar_frase()
        if resp:
            return resp
        if ident is None:
            auditar("revelar-entorno-fallido", fichero=ruta)
            return error("Frase incorrecta.", 403)
        S.borrar(ident)
        try:
            valor = motor().revelar_entorno(ruta, g.sesion.clave(), maq)
        except ErrorMotor as e:
            auditar("revelar-entorno-fallido", fichero=ruta, motivo="no se descifra")
            return error(str(e), 409)
        g.sesion.recordar(valor)
        auditar("revelar-entorno", fichero=ruta, **({"maquina": maq} if maq else {}))
        try:
            return render_template("revelado_entorno.html", ruta=ruta, maquina=maq,
                                   valor=bytes(valor).decode(errors="replace"))
        finally:
            S.borrar(valor)

    # ── Adoptar ──────────────────────────────────────────────────────────────
    def _en_plantilla(servicio) -> set:
        try:
            return {x["var"] for x in MT.variables_plantilla(motor().plantilla(servicio) or "")}
        except Exception:                                   # noqa: BLE001 - sin plantilla legible, no se filtra
            return set()

    def _solo_ct(ct: int) -> list:
        """Lo que la última simulación vio solo en la máquina. 0.9.9: sin lo que la plantilla ya tiene. Una
        simulación vieja (en el CT 917, anterior a unos datos aceptados después) ofrecía variables que ya eran
        secretos con otro nombre, e importarlas los duplicaba."""
        out, plantillas = [], {}
        for b in CMP.ultimo(ext("ensayos").leer().get(str(ct)) or {}, ext("verificacion").lugar(ct)).get("bloques", []):
            svc = b.get("servicio")
            if svc not in plantillas:
                plantillas[svc] = _en_plantilla(svc)
            for var in b.get("solo_ct", []):
                if var not in plantillas[svc] and S.VARIABLE_ENV.fullmatch(var):
                    out.append({"var": var, "servicio": svc, "ruta": b.get("ruta")})
        return out

    def _candidatas(ct) -> dict:
        """0.9.9: var -> {var, servicio, ruta, usos: [{var, servicio, ruta}]}. Una variable que está en varios
        servicios del mismo CT (SCRAPING_PROXY_URL en el backend y en el scraper del 917) se importa en todos."""
        out = {}
        for v in _solo_ct(ct):
            c = out.setdefault(v["var"], {"var": v["var"], "servicio": v["servicio"], "ruta": v["ruta"], "usos": []})
            c["usos"].append(v)
        return out

    def _lineas_de_configuracion(ct, variables: list) -> list:
        """0.8.9: las variables marcadas «configuración» -> [(servicio, VAR, línea tal como está en el CT)]. Antes no
        se tocaban y la siguiente entrega completa las quitaba del CT. La línea sale del fichero del CT con el resto de
        variables tapadas (`${SECRET:oculto}`): a la web solo llegan las que se piden. Una línea que contiene un valor
        del vault no se copia: sería un secreto marcado como configuración."""
        salida = []
        for ruta in sorted({v["ruta"] for v in variables}):
            pedidas = {v["var"]: v for v in variables if v["ruta"] == ruta}
            _, leido = motor().importar_env(ct, ruta)
            if not leido["ok"]:
                raise Conflicto(f"No se pudo leer {ruta}: {leido['motivo']}")
            gestionables = {x["nombre"] for x in leido["variables"] if x["gestionable"]}
            for var in pedidas:
                if var not in gestionables:
                    raise S.EntradaInvalida(f"{var} no se puede copiar: no tiene la forma VAR=valor de una línea.")
            tapadas = {n: "oculto" for n in gestionables if n not in pedidas}
            if not tapadas:
                raise S.EntradaInvalida(f"{ruta}: todas sus variables son configuración; impórtalo como programa.")
            _, info = motor().importar_env(ct, ruta, tapadas)
            if not info["ok"]:
                raise Conflicto(f"No se pudo leer {ruta}: {info['motivo']}")
            for linea in info["plantilla"].splitlines():
                var = linea.split("=", 1)[0] if "=" in linea and not linea.startswith("#") else None
                if var in pedidas:
                    if coincidencias_con_vault(linea.split("=", 1)[1]):
                        raise S.EntradaInvalida(f"{var} tiene un valor que es un secreto del vault: márcala como "
                                                "secreto, no como configuración.")
                    salida.append((pedidas[var]["servicio"], var, linea))
        return salida

    def _poner_configuracion(lineas: list) -> None:
        for svc, var, linea in lineas:
            motor().editar_plantilla(svc, lambda t, x=var, l=linea: MT.fijar_linea_plantilla(t, x, l))

    @app.get("/adoptar")
    @requiere_desbloqueo
    def adoptar_lista():
        # 0.7.2: en cualquier destino (un CT o una máquina con nombre), no solo en los CT.
        cts = sorted({str(v["ct"]) for v in despliegues().values()}, key=INF.orden)
        return render_template("adoptar_lista.html", cts=[{"ct": c, "n": len(_solo_ct(c))} for c in cts])

    def _destino_adoptable(ct: str) -> str:
        if not (INF.GUEST.fullmatch(ct) or S.MAQUINA.fullmatch(ct)) \
                or ct not in {str(v["ct"]) for v in despliegues().values()}:
            abort(404)
        return ct

    def _pagina_adoptar(ct, codigo=200, error=None):
        variables = list(_candidatas(ct).values())
        for v in variables:                       # solo lectura: la huella con pimienta, nunca el valor
            huellas = []
            for u in v["usos"]:
                _, info = motor().huella_captura(ct, u["ruta"], v["var"], "services")
                huellas.append(info)
            v["huella"], v["huella_motivo"] = huellas[0]["huella"], huellas[0]["motivo"]
            v["distinta"] = len({h["huella"] for h in huellas}) > 1     # no es el mismo valor en todos sus ficheros
            v["servicio"] = ", ".join(u["servicio"] for u in v["usos"])
            v["secreta"] = S.parece_secreto(v["var"])        # 0.9.6: viene marcada «secreto»; la persona decide
        return render_template("adoptar.html", ct=ct, variables=variables, modos=S.MODOS, error=error), codigo

    @app.get("/adoptar/<ct>")
    @requiere_desbloqueo
    def adoptar(ct):
        return _pagina_adoptar(_destino_adoptable(ct))

    def _adoptado(ct, ctv, texto, avisos=(), salida=""):
        """0.9.6: tras importar, se vuelve a simular la máquina (así lo importado deja de salir como «solo en la
        máquina») y se va a su ficha con el resultado. Un fallo de la simulación no deshace la importación."""
        try:
            CMP.una(ctv)
        except Exception:                                   # noqa: BLE001 - lo importado ya está guardado
            log.exception("comparar tras importar en %s", ct)
            avisos = [*avisos, "No se pudo volver a comparar la máquina: pulsa «Comparar ahora» para confirmar."]
        HECHOS[g.sesion.sid] = {"texto": texto, "avisos": list(avisos), "salida": salida}
        return redirect(url_for("maquina", destino=str(ct)), 303)

    @app.post("/adoptar/<ct>")
    @requiere_desbloqueo
    @escritura()
    def adoptar_post(ct):
        ct = _destino_adoptable(ct)
        ctv = int(ct) if ct.isdigit() else ct          # en el mapa, un CT es un número y una máquina su nombre
        dep = despliegues()
        candidatas = _candidatas(ct)
        elegidas, configuracion = [], []
        for var, v in candidatas.items():
            accion = request.form.get(f"accion_{var}", "ignorar")
            if accion not in ("secreto", "configuracion"):
                continue
            for u in v["usos"]:
                if u["servicio"] not in dep:
                    raise S.EntradaInvalida(f"{u['servicio']} no está en `despliegues`.")
            if accion == "secreto":
                nombre = S.validar_nombre(request.form.get(f"nombre_{var}") or var.lower())
                modo = request.form.get(f"modo_{var}", "externa")
                if modo not in S.MODOS:
                    raise S.EntradaInvalida("Modo desconocido.")
                elegidas.append((var, nombre, modo, v))
            else:
                configuracion.append(var)
        if not elegidas and not configuracion:
            return _pagina_adoptar(ct, 400, error="No has marcado ninguna variable: elige en cada una «secreto» o "
                                                  "«configuración». Con «dejar» no se importa nada.")
        lineas_conf = _lineas_de_configuracion(ct, [u for v in configuracion for u in candidatas[v]["usos"]])
        if not elegidas:
            antes_tpl = {u["servicio"]: motor().plantilla(u["servicio"]) for v in configuracion
                         for u in candidatas[v]["usos"]}
            with motor().escritor(f"web adoptar configuración CT{ct} ({por()})"):
                try:
                    _poner_configuracion(lineas_conf)
                except Exception:
                    for svc, tpl in antes_tpl.items():
                        if tpl is not None:
                            motor().editar_plantilla(svc, lambda t, x=tpl: x)
                    raise
            auditar("adoptar", ct=ct, secretos=[], configuracion=configuracion)
            return _adoptado(ct, ctv, f"Importadas {len(configuracion)} variable(s) de configuración: copiadas a la "
                                      f"plantilla con el valor que tienen allí ({', '.join(configuracion)}).")
        mapa = motor().mapa()
        for _, nombre, _, _ in elegidas:
            if MT.seccion_de(mapa, nombre):
                raise S.EntradaInvalida(f"«{nombre}» ya existe en el mapa.")
            _nombre_libre(nombre, mapa)
        # La huella que se declara es la del valor que hay AHORA en el CT. Si el formulario trae la que se
        # enseñó, debe coincidir: si el valor cambió desde entonces, no se adopta.
        huellas = {}
        for var, nombre, _, v in elegidas:
            vistas = set()
            for u in v["usos"]:
                _, info = motor().huella_captura(ct, u["ruta"], var, "services")
                if not info["ok"]:
                    raise Conflicto(f"No se puede calcular la huella de {var}: {info['motivo']}. No se adopta nada.")
                vistas.add(info["huella"])
            if len(vistas) > 1:
                raise Conflicto(f"{var} no tiene el mismo valor en todos sus ficheros "
                                f"({', '.join(u['ruta'] for u in v['usos'])}): no es un solo secreto. No se adopta nada.")
            huella = vistas.pop()
            mostrada = request.form.get(f"huella_{var}", "")
            if mostrada and mostrada != huella:
                raise Conflicto(f"{var} en el CT cambió desde que se mostró. Vuelve a abrir Adoptar y confírmalo.")
            huellas[nombre] = huella
        antes_mapa = motor().mapa_texto()
        antes_tpl = {u["servicio"]: motor().plantilla(u["servicio"]) for _, _, _, v in elegidas for u in v["usos"]}
        antes_tpl.update({u["servicio"]: motor().plantilla(u["servicio"]) for v in configuracion
                          for u in candidatas[v]["usos"]})
        with motor().escritor(f"web adoptar CT{ct} ({por()})"):
            op = ext("diario").abrir("adoptar", ",".join(n for _, n, _, _ in elegidas), [str(ct)], por())
            try:
                for var, nombre, modo, v in elegidas:
                    entrada = {"rotacion": modo, "creado": datetime.date.today().isoformat(),
                               "origen": {"ct": ctv, "clave": var, "huella": huellas[nombre]},
                               "captura": [str(ct), "env_key", v["ruta"], var, "services"],
                               "destinos": [{"ct": ctv, "servicio": u["servicio"], "var": var} for u in v["usos"]]}
                    motor().editar_mapa(lambda t, n=nombre, e=entrada: MT.anadir_entrada(t, "services", n, e))
                    for u in v["usos"]:
                        motor().editar_plantilla(u["servicio"], lambda t, x=var, n=nombre: MT.fijar_linea_plantilla(
                            t, x, f"{x}=${{SECRET:{n}}}"))
                _poner_configuracion(lineas_conf)
                r = motor().capturar(ctv, g.sesion.clave(), [n for _, n, _, _ in elegidas])
                if not r.ok or "No se escribe nada" in r.texto:
                    raise Conflicto("La captura falló; se deshacen el mapa y la plantilla. Si dice «HUELLA≠», ese "
                                    "secreto cambió en la máquina: míralo en «Secretos que cambiaron en la máquina», "
                                    f"en su ficha. {r.texto[-400:]}")
            except Exception:
                motor().editar_mapa(lambda t: antes_mapa)
                for svc, tpl in antes_tpl.items():
                    if tpl is not None:
                        motor().editar_plantilla(svc, lambda t, x=tpl: x)
                ext("diario").cerrar(op, "fallida-deshecha")
                raise
            aviso = regenerar_huellas()
            ext("diario").cerrar(op, "completada")
        auditar("adoptar", ct=ct, secretos=[n for _, n, _, _ in elegidas], configuracion=configuracion)
        texto = (f"Importados {len(elegidas)} secreto(s): capturados sin enseñar el valor, dados de alta y "
                 "referenciados en la plantilla.")
        if configuracion:
            texto += f" Y {len(configuracion)} de configuración ({', '.join(configuracion)})."
        return _adoptado(ct, ctv, texto, [aviso] if aviso else [], r.texto)

    # ── 0.9.8: quedarse con el valor de la máquina ─────────────────────────────
    # Un secreto que la bóveda ya guarda y que alguien cambió en la máquina (lo que paraba la importación en el CT 917:
    # «HUELLA≠»). Entregar ahí pisaría el valor nuevo con el viejo. Aquí se ve cuáles son y, si el bueno es el de la
    # máquina, la bóveda lo captura y guarda su huella nueva. Ningún valor sale: solo huellas con pimienta.
    def _maquina_con_capturas(destino: str) -> str:
        if not (INF.GUEST.fullmatch(destino) or S.MAQUINA.fullmatch(destino)):
            abort(404)
        if destino not in arbol()["maquinas"]:
            abort(404)
        return destino

    def _destinos_fuera(mapa: dict, seccion: str, nombre: str, destino: str) -> list:
        ds = ((mapa.get(seccion) or {}).get(nombre) or {}).get("destinos") or []
        return sorted({str(d.get("ct")) for d in ds if isinstance(d, dict) and str(d.get("ct")) != destino})

    def _pagina_cambiados(destino, codigo=200, error=None):
        _, info = motor().comparar_maquina(destino)
        mapa = motor().mapa()
        for s in info["secretos"]:
            s["elegible"] = capturable(CMP.captura(mapa, s["nombre"]), s["seccion"])
            s["fuera"] = _destinos_fuera(mapa, s["seccion"], s["nombre"], destino)
        m = arbol()["maquinas"][destino]
        return render_template("cambiados.html", destino=destino, m=m, info=info, error=error,
                               distintos=[s for s in info["secretos"] if s["estado"] in ("distinta", "sin_huella")
                                          and s["huella_nueva"]]), codigo

    @app.get("/maquinas/<destino>/cambiados")
    @requiere_desbloqueo
    def cambiados(destino):
        return _pagina_cambiados(_maquina_con_capturas(destino))

    @app.post("/maquinas/<destino>/cambiados")
    @requiere_desbloqueo
    @escritura()
    def cambiados_post(destino):
        destino = _maquina_con_capturas(destino)
        destv = int(destino) if destino.isdigit() else destino
        nombres = list(dict.fromkeys(request.form.getlist("quedarse")))
        if not nombres:
            return _pagina_cambiados(destino, 400, error="No has marcado ninguno: marca los secretos cuyo valor "
                                                         "bueno es el que hay ahora en la máquina.")
        mapa = motor().mapa()
        elegidos = []
        for nombre in nombres:
            seccion = MT.seccion_de(mapa, nombre)
            e = ((mapa.get(seccion) or {}).get(nombre) or {}) if seccion else {}
            c = e.get("captura") or []
            if not c or str(c[0]) != destino:
                raise S.EntradaInvalida(f"«{nombre}» no se captura de {destino}.")
            if not capturable(c, c[-1]):
                raise S.EntradaInvalida(f"«{nombre}» no está en un .env ni en un fichero suelto que la bóveda sepa guardar: "
                                        "hazlo desde la consola.")
            ruta, var = c[2], c[3] if len(c) == 5 else ""
            _, info = motor().huella_captura(destino, ruta, var, c[-1], c[1])
            if not info["ok"]:
                raise Conflicto(f"No se puede calcular la huella de {nombre}: {info['motivo']}. No se cambia nada.")
            mostrada = request.form.get(f"huella_{nombre}", "")
            if not mostrada or mostrada != info["huella"]:
                raise Conflicto(f"{nombre} cambió otra vez en la máquina desde que se mostró. Vuelve a comprobarlo.")
            elegidos.append((nombre, info["huella"], var or "-"))
        antes_mapa = motor().mapa_texto()
        lista = [n for n, _, _ in elegidos]
        with motor().escritor(f"web quedarse con el valor de {destino} ({por()})"):
            op = ext("diario").abrir("quedarse-maquina", ",".join(lista), [destino], por())
            try:
                for nombre, huella, var in elegidos:
                    e = mapa[MT.seccion_de(mapa, nombre)][nombre] or {}
                    if isinstance(e.get("origen"), dict):
                        motor().editar_mapa(lambda t, n=nombre, h=huella: MT.fijar_huella_origen(t, n, h))
                    else:                   # 0.9.9: sin `origen` en el mapa: se le pone, con la huella
                        origen = {"ct": destv, "clave": var, "huella": huella}
                        motor().editar_mapa(lambda t, n=nombre, o=origen: MT.marcar_campo(t, n, "origen", o))
                r = motor().capturar(destv, g.sesion.clave(), lista)
                if not r.ok or "No se escribe nada" in r.texto:
                    raise Conflicto(f"La captura falló; se deja el mapa como estaba. {r.texto[-400:]}")
            except Exception:
                motor().editar_mapa(lambda t: antes_mapa)
                ext("diario").cerrar(op, "fallida-deshecha")
                raise
            aviso = regenerar_huellas()
            ext("diario").cerrar(op, "completada")
        auditar("quedarse-maquina", ct=destino, secretos=lista)
        fuera = sorted({x for n in lista for x in _destinos_fuera(mapa, MT.seccion_de(mapa, n), n, destino)})
        avisos = [aviso] if aviso else []
        if fuera:
            avisos.append(f"Estos secretos también van a {', '.join(fuera)}: la próxima vez que apliques allí se "
                          "escribirá este valor.")
        return _adoptado(destino, destv, f"Guardado el valor que hay en la máquina de {len(lista)} secreto(s): "
                                         f"{', '.join(lista)}.", avisos, r.texto)

    @app.post("/maquinas/<destino>/ajuste")
    @requiere_desbloqueo
    @escritura()
    def ajuste_de_la_maquina(destino):
        """0.19.0: un ajuste que alguien cambió a mano en la máquina: se queda el de allí. Solo el que se vio (por su huella)."""
        destino = _destino_adoptable(destino)
        svc, dep = request.form.get("servicio", ""), despliegues()
        if svc not in dep or str(dep[svc]["ct"]) != destino or str(dep[svc]["env"]).startswith(DESP.RAIZ_KUBERNETES):
            abort(404)
        var, ruta = S.validar_variable(request.form.get("var")), dep[svc]["env"]
        if var not in {v["var"] for v in MT.valores_plantilla(motor().plantilla(svc) or "")}:
            raise S.EntradaInvalida("Esa variable no es un ajuste de este servicio.")
        (_, _, linea), = _lineas_de_configuracion(destino, [{"var": var, "servicio": svc, "ruta": ruta}])
        pim = pimienta_bytes()
        if not pim or not hmac.compare_digest(request.form.get("huella", ""), S.hp(CMP.sin_comillas(linea.partition("=")[2]), pim)):
            raise Conflicto(f"{var} cambió otra vez en la máquina desde que se comparó. Compara de nuevo.")
        if parece_clave(linea):
            raise S.EntradaInvalida(f"{var} tiene ahora algo que parece una clave. Un ajuste se guarda en claro: dale un secreto.")
        with motor().escritor(f"web quedarse con el ajuste de {destino} ({por()})"):
            op = ext("diario").abrir("quedarse-ajuste", f"{svc}:{var}", [destino], por())
            try:
                _poner_configuracion([(svc, var, linea)])
            except Exception:
                ext("diario").cerrar(op, "fallida")
                raise
            ext("diario").cerrar(op, "completada")
        auditar("quedarse-ajuste", ct=destino, servicio=svc, variable=var)
        return _adoptado(destino, int(destino) if destino.isdigit() else destino, f"Guardado en la bóveda el valor que tiene la máquina para {var}.")

    # ── Guardar ──────────────────────────────────────────────────────────────
    @app.get("/guardar")
    @requiere_desbloqueo
    def guardar():
        cambios = motor().cambios()
        suyos, otros = por_guardar(cambios)
        return render_template("guardar.html", cambios=dict(cambios, ficheros=suyos), otros=otros)

    def _mensaje_con_valor(mensaje: str) -> bool:
        if S.contiene_valor(mensaje, g.sesion.valores):
            return True
        pim = None
        try:
            pim = cfg().pimienta.read_bytes().strip() if cfg().pimienta else None
        except OSError:
            pass
        return bool(pim and S.secretos_por_huellas(mensaje, motor().huellas(), pim))

    @app.post("/guardar/commit")
    @requiere_desbloqueo
    @escritura()
    def guardar_commit():
        mensaje = request.form.get("mensaje", "").strip()
        if not (3 <= len(mensaje) <= 300) or "\x00" in mensaje:
            raise S.EntradaInvalida("El mensaje tiene que tener entre 3 y 300 caracteres.")
        if _mensaje_con_valor(mensaje):
            auditar("commit-rechazado", motivo="el mensaje llevaba un valor")
            return error("El mensaje contiene un valor secreto: no se hace el commit. Escribe otro mensaje.", 400)
        with motor().escritor(f"web guardar ({por()})"):
            r = motor().commit(mensaje)
        auditar("commit", resultado="ok" if r.ok else "fallo")
        return render_template("resultado.html", titulo="Guardar", ok=r.ok, salida=r.texto,
                               texto="Guardado. Falta subirlo: «Publicar» arriba." if r.ok else "El commit no se hizo.",
                               volver=url_for("guardar"))

    @app.post("/guardar/subir")
    @requiere_desbloqueo
    @escritura()
    def guardar_subir():
        with motor().escritor(f"web subir ({por()})"):
            r = motor().subir()
        auditar("subir", resultado="ok" if r.ok else "fallo")
        return render_template("resultado.html", titulo="Subir", ok=r.ok, salida=r.texto,
                               texto="Subido." if r.ok else "No se pudo subir.", volver=url_for("guardar"))

    @app.post("/guardar/publicar")
    @requiere_desbloqueo
    @escritura()
    def guardar_publicar():
        """0.8.5: Guardar y Subir en un paso (el botón «Publicar» de la cabecera). Con cambios, pide el mensaje y los
        guarda; luego sube lo guardado si hay copia remota. Si guardar falla, no se sube nada."""
        from . import remoto as REM
        hay_cambios = bool(por_guardar(motor().cambios())[0])
        pasos = []
        if hay_cambios:
            mensaje = request.form.get("mensaje", "").strip()
            if not (3 <= len(mensaje) <= 300) or "\x00" in mensaje:
                raise S.EntradaInvalida("El mensaje tiene que tener entre 3 y 300 caracteres.")
            if _mensaje_con_valor(mensaje):
                auditar("commit-rechazado", motivo="el mensaje llevaba un valor")
                return error("El mensaje contiene un valor secreto: no se publica nada. Escribe otro mensaje.", 400)
            with motor().escritor(f"web publicar ({por()})"):
                r = motor().commit(mensaje)
            auditar("commit", resultado="ok" if r.ok else "fallo")
            pasos.append(("Guardar", r.ok, r.texto))
            if not r.ok:
                return render_template("resultado.html", titulo="Publicar", ok=False, salida=r.texto,
                                       texto="No se pudo guardar: no se ha subido nada.", volver=url_for("guardar"))
        if not REM.url_actual(cfg(), cfg().datos):
            texto = ("Guardado. No hay copia remota: se queda solo en este servidor (elígela en Repositorio)."
                     if hay_cambios else "No hay nada que publicar.")
            return render_template("resultado.html", titulo="Publicar", ok=hay_cambios, texto=texto,
                                   salida="\n".join(t for _, _, t in pasos), volver=url_for("guardar"))
        with motor().escritor(f"web subir ({por()})"):
            r = motor().subir()
        auditar("subir", resultado="ok" if r.ok else "fallo")
        pasos.append(("Subir", r.ok, r.texto))
        if r.ok:
            texto = "Publicado: guardado y subido a la copia remota." if hay_cambios else "Publicado: subido a la copia remota."
        else:
            texto = ("Guardado, pero no se pudo subir: el botón «Publicar» de arriba lo seguirá avisando."
                     if hay_cambios else "No se pudo subir.")
        return render_template("resultado.html", titulo="Publicar", ok=r.ok, texto=texto,
                               salida="\n".join(f"{n}: {t}" for n, _, t in pasos), volver=url_for("guardar"))

    # ── Operaciones abiertas ─────────────────────────────────────────────────
    @app.post("/operaciones/reanudar")
    @requiere_desbloqueo
    @escritura(libre=False)
    def reanudar():
        with motor().escritor(f"web reanudar ({por()})"):
            r = motor().reanudar(g.sesion.clave())
            aviso = regenerar_huellas() if r.ok else ""
        auditar("reanudar", resultado="ok" if r.ok else "fallo")
        return render_template("resultado.html", titulo="Reanudar", ok=r.ok, salida=r.texto,
                               avisos=[aviso] if aviso else [], volver=url_for("inicio"))

    @app.post("/operaciones/<op>/cerrar")
    @requiere_desbloqueo
    @escritura(libre=False)
    def cerrar_operacion(op):
        if not re.match(r"^[0-9a-f]{6,32}$", op) or op not in ext("diario").abiertas():
            abort(404)
        ext("diario").cerrar(op, "cerrada-a-mano-desde-la-web")
        auditar("cerrar-operacion", op=op)
        return redirect(url_for("inicio"))
