"""API de agentes: /api/agente/v1/ (paso 6, tarea 3). Solo JSON.

Autenticación (decisión): un testigo en la cabecera `Authorization: Bearer bvda_…`.
La API NO lee cookies, ni CSRF, ni la sesión de nadie: una petición con la cookie de
una persona desbloqueada y sin testigo recibe 401. Delante sigue estando el login de
Tailscale (`BOVEDA_LOGINS`, en `antes()` de la web), que se aplica igual a la API.

Alcances: `leer` cubre los GET; `proponer` cubre también el POST de propuestas. Un
testigo `leer` no puede proponer. Cada petición autenticada se anota en la auditoría
con el nombre del testigo y la RUTA (la plantilla, sin valores).
"""
import json
import re

from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.exceptions import HTTPException

from . import agentes as AG
from . import redes as R
from . import seguridad as S
from .motor import CONTRATO, ErrorMotor, MotorDesanclado

bp = Blueprint("api_agentes", __name__, url_prefix="/api/agente/v1")


def _ext(nombre):
    return current_app.extensions["boveda"][nombre]


def _motor():
    return _ext("motor")


def _error(codigo: int, mensaje: str):
    return jsonify({"error": mensaje}), codigo


def _desde_la_lan() -> str | None:
    """La IP del que llama por el canal de la red local; None por los otros dos caminos (el de Tailscale y el de la web).
    La pone el envoltorio (boveda/canal_lan.py) en el entorno WSGI: una cabecera no puede."""
    return request.environ.get("boveda.lan")


def _auditar(testigo, codigo: int) -> None:
    ruta = request.url_rule.rule if request.url_rule else "(sin ruta)"
    quien = f"agente:{testigo['nombre']}" if testigo else "sin-testigo"
    campos = {"metodo": request.method, "ruta": ruta, "codigo": codigo}
    if testigo:
        campos["testigo"] = testigo["id"]
    if _desde_la_lan():
        campos["maquina"] = _desde_la_lan()
    # Sin testigo (401, o el 403 de la puerta de la web) o pasado el límite (429), agregado; el resto, línea a línea.
    donde = "rechazos" if testigo is None or codigo == 429 else "auditoria"
    _ext(donde).anotar("api-agente", quien, **campos)


# ── Autenticación, alcance y límite ──────────────────────────────────────────
@bp.before_request
def _autenticar():
    if request.endpoint == "api_agentes.conectar":
        return None                                  # aún no tiene testigo: trae un código de un solo uso
    cabecera = request.headers.get("Authorization", "")
    testigo = _ext("agentes").verificar(cabecera[7:].strip()) if cabecera.startswith("Bearer ") else None
    if testigo is None:
        resp, codigo = _error(401, "hace falta un testigo de agente (cabecera Authorization: Bearer)")
        resp.headers["WWW-Authenticate"] = 'Bearer realm="boveda-agentes"'
        return resp, codigo
    g.testigo = testigo
    if not _ext("cubo").permitir(testigo["id"]):
        return _error(429, "demasiadas peticiones: espera un minuto")
    lan, desde = _desde_la_lan(), testigo.get("desde")
    if (lan is None) != (not desde) or (lan is not None and not R.viene_de(lan, desde)):
        # Un testigo de la red local solo vale ahí y desde sus máquinas: copiado a otro sitio no sirve. Y uno sin lista de
        # máquinas no entra por la red local, que es donde la lista cuenta.
        return _error(403, "este testigo no vale desde aquí: solo por el canal y desde las máquinas con que se dio de alta")
    if request.method == "POST" and testigo["alcance"] != "proponer":
        return _error(403, "el testigo no tiene alcance para proponer")
    return None


@bp.after_request
def _despues(resp):
    resp.headers["Cache-Control"] = "no-store"
    _auditar(g.get("testigo"), resp.status_code)      # también los 401 (testigo None)
    return resp


# ── Errores: siempre JSON, sin texto del motor ni de la entrada ─────────────
@bp.errorhandler(S.EntradaInvalida)
def _e_entrada(e):
    return _error(400, str(e))


@bp.errorhandler(AG.Prohibido)
def _e_prohibido(e):
    return _error(403, "esa máquina no es un destino admisible para los agentes")


@bp.errorhandler(AG.SinConfiguracion)
def _e_sin_configuracion(e):
    return _error(503, AG.MENSAJE_SIN_CONFIGURACION)


@bp.errorhandler(AG.SinComprobacion)
def _e_sin_comprobacion(e):
    return _error(503, "sin la pimienta de las huellas no se puede comprobar una propuesta: no se admite")


@bp.errorhandler(AG.TechoAlcanzado)
def _e_techo(e):
    return _error(429, "demasiadas propuestas hoy: vuelve mañana")


@bp.errorhandler(AG.SinTopologia)
def _e_sin_topologia(e):
    return _error(503, "no se puede leer la topología de boveda.yaml: sin ella no se sabe en qué nodo vive "
                       "cada guest y no se admiten propuestas de máquina")


@bp.errorhandler(AG.NoEncontrado)
def _e_no_existe(e):
    return _error(404, "no existe")


@bp.errorhandler(MotorDesanclado)
def _e_desanclado(e):
    return _error(409, "la bóveda está en solo lectura")


@bp.errorhandler(ErrorMotor)
def _e_motor(e):
    return _error(500, "el motor falló")


@bp.errorhandler(HTTPException)
def _e_http(e):
    return _error(e.code or 500, e.name)


@bp.errorhandler(Exception)
def _e_otro(e):
    current_app.logger.exception("error en la API de agentes")
    return _error(500, "error interno")


# ── Conectar (0.11.0) ───────────────────────────────────────────────────────
@bp.post("/conectar")
def conectar():
    """El agente cambia su código de un solo uso por su testigo. El testigo no pasa por la pantalla de nadie."""
    ip = _desde_la_lan()
    if not _ext("cubo").permitir(f"conectar:{ip or 'web'}"):
        return _error(429, "demasiadas peticiones: espera un minuto")
    cuerpo = request.get_json(silent=True)
    if not isinstance(cuerpo, dict) or set(cuerpo) != {"secreto"}:
        raise S.EntradaInvalida("El cuerpo es {\"secreto\": …}, el del código de conexión.")
    r = _ext("agentes").canjear(cuerpo["secreto"], ip)
    if r is None:
        return _error(401, "el código no vale: caducó, ya se usó, o no es para esta máquina. Pide otro en la bóveda")
    testigo, token = r
    g.testigo = testigo
    _ext("auditoria").anotar("agente-conectado", f"agente:{testigo['nombre']}", testigo=testigo["id"],
                             nombre=testigo["nombre"], alcance=testigo["alcance"], maquina=ip or "la dirección de la web")
    return jsonify({"testigo": token, "nombre": testigo["nombre"], "alcance": testigo["alcance"]}), 201


# ── Lectura ──────────────────────────────────────────────────────────────────
def _mapa():
    return _motor().mapa()


def _despliegues(mapa) -> dict:
    return {str(k): v for k, v in (mapa.get("despliegues") or {}).items() if isinstance(v, dict)}


@bp.get("/salud")
def salud():
    m = _motor()
    e = m.estado_motor()
    mapa = _mapa()
    pendientes = sum(1 for p in _ext("agentes").propuestas() if AG.estado_publico(p) == "pendiente")
    ver = (_ext("verificacion").get("todo") or {})
    return jsonify({
        "contrato": CONTRATO,
        "modo": current_app.config["BOVEDA"].modo,
        "motor_anclado": bool(e.anclado),
        "secretos": sum(len(mapa.get(s) or {}) for s in S.SECCIONES),
        "programas": len(_despliegues(mapa)),
        "propuestas_pendientes": pendientes,
        "verificacion": {"cuando": ver["cuando"], "ok": ver["ok"]} if ver else None,
    })


def _resumen_secreto(almacen, nombre, seccion, e, despliegues) -> dict:
    destinos = [d for d in (e.get("destinos") or []) if isinstance(d, dict)]
    return {"ref": almacen.ref("secreto", nombre), "nombre": nombre, "seccion": seccion,
            "modo": str(e.get("rotacion") or "—"),
            "programas": sorted({almacen.ref("programa", str(d["servicio"])) for d in destinos
                                 if d.get("servicio") and str(d["servicio"]) in despliegues})}


@bp.get("/secretos")
def secretos():
    almacen, mapa = _ext("agentes"), _mapa()
    desp = _despliegues(mapa)
    return jsonify([_resumen_secreto(almacen, str(n), s, e if isinstance(e, dict) else {}, desp)
                    for s in S.SECCIONES for n, e in (mapa.get(s) or {}).items()])


@bp.get("/secretos/<ref>")
def secreto(ref):
    almacen, mapa = _ext("agentes"), _mapa()
    nombre, seccion, e = AG.secreto_por_ref(almacen, mapa, ref)
    return jsonify({**_resumen_secreto(almacen, nombre, seccion, e, _despliegues(mapa)),
                    "creado": str(e.get("creado") or ""), "rotado": str(e.get("rotado") or ""),
                    "usos": len([d for d in (e.get("destinos") or []) if isinstance(d, dict)])})


@bp.get("/secretos/<ref>/donde")
def secreto_donde(ref):
    almacen, mapa = _ext("agentes"), _mapa()
    nombre, _, e = AG.secreto_por_ref(almacen, mapa, ref)
    desp = _despliegues(mapa)
    donde = []
    for d in (e.get("destinos") or []):
        if not isinstance(d, dict):
            continue
        svc = str(d.get("servicio") or "")
        donde.append({"programa": almacen.ref("programa", svc) if svc in desp else None,
                      "ct": d.get("ct"), "tipo": "variable" if d.get("var") else "destino",
                      "variable": d.get("var"), "formato": d.get("formato"), "fichero": d.get("fichero")})
    return jsonify(donde)


def _asignaciones(almacen, plantilla: str) -> tuple:
    secretos_, configuracion = [], []
    for linea in (plantilla or "").split("\n"):
        m = re.match(r"^([A-Z][A-Z0-9_]*)=\$\{SECRET:([a-z0-9_]+)\}\s*$", linea)
        if m:
            secretos_.append({"variable": m.group(1), "secreto": almacen.ref("secreto", m.group(2))})
        else:
            m2 = re.match(r"^([A-Z][A-Z0-9_]*)=", linea)
            if m2:
                configuracion.append(m2.group(1))      # solo el nombre: el valor no sale
    return secretos_, configuracion


@bp.get("/programas")
def programas():
    almacen, mapa = _ext("agentes"), _mapa()
    out = []
    for svc, d in _despliegues(mapa).items():
        out.append({"ref": almacen.ref("programa", svc), "servicio": svc, "ct": d.get("ct"),
                    "ruta": str(d.get("env") or ""), "mundo": str(d.get("mundo") or "produccion"),
                    "reinicio": str(d.get("reinicio") or "compose"),
                    "tiene_plantilla": _motor().plantilla(svc) is not None})
    return jsonify(out)


@bp.get("/programas/<ref>")
def programa(ref):
    almacen, mapa = _ext("agentes"), _mapa()
    svc, d = AG.programa_por_ref(almacen, _despliegues(mapa), ref)
    secretos_, configuracion = _asignaciones(almacen, _motor().plantilla(svc) or "")
    return jsonify({"ref": ref, "servicio": svc, "ct": d.get("ct"), "ruta": str(d.get("env") or ""),
                    "mundo": str(d.get("mundo") or "produccion"), "reinicio": str(d.get("reinicio") or "compose"),
                    "asignaciones": secretos_, "configuracion": configuracion})


# ── Propuestas ───────────────────────────────────────────────────────────────
def _propuesta_publica(p) -> dict:
    """Lo que el agente ve de SU propuesta: ni `datos` ni `motivo`. Ya sabe lo que envió, y un campo
    sustituido (propuesta retenida) se notaría en la vista. Así el detalle no distingue retenidas."""
    return {"id": p["id"], "tipo": p["tipo"], "estado": AG.estado_publico(p), "creada": p["creada"],
            "hash": p["hash"]}


@bp.get("/propuestas")
def propuestas_lista():
    almacen = _ext("agentes")
    return jsonify([{"id": p["id"], "tipo": p["tipo"], "estado": AG.estado_publico(p), "creada": p["creada"],
                     "hash": p["hash"]} for p in almacen.propuestas(g.testigo["id"])])


@bp.get("/propuestas/<pid>")
def propuesta(pid):
    almacen = _ext("agentes")
    p = almacen.propuesta(pid)
    if p is None or p["testigo"]["id"] != g.testigo["id"]:
        raise AG.NoEncontrado()
    return jsonify(_propuesta_publica(p))


@bp.post("/propuestas")
def proponer():
    almacen, mapa = _ext("agentes"), _mapa()
    cuerpo = request.get_json(silent=True)
    if not isinstance(cuerpo, dict):
        raise S.EntradaInvalida("El cuerpo tiene que ser un objeto JSON.")
    if set(cuerpo) - {"tipo", "datos", "motivo"}:
        raise S.EntradaInvalida("El cuerpo solo admite tipo, datos y motivo.")
    tipo = cuerpo.get("tipo")
    motivo = cuerpo.get("motivo", "")
    if not isinstance(tipo, str) or tipo not in AG.TIPOS:
        raise S.EntradaInvalida(f"Tipo de propuesta desconocido ({AG.TIPOS_TEXTO}).")
    if not isinstance(motivo, str) or "\n" in motivo or "\r" in motivo or len(motivo) > AG.MOTIVO_MAX:
        raise S.EntradaInvalida(f"El motivo es una línea de hasta {AG.MOTIVO_MAX} caracteres.")
    if AG.MARCA in json.dumps(cuerpo, ensure_ascii=False):
        # El carácter de los marcadores no se admite en la entrada: así un marcador es siempre nuestro.
        raise S.EntradaInvalida("Hay un carácter que no se admite en la propuesta.")
    cfg = current_app.config["BOVEDA"]
    # Atajo: el techo se mira también ANTES de mirar los datos (el mismo 429, lleve o no un valor). La
    # comprobación que decide es la de crear_propuesta, dentro de su cerrojo: esta no basta sola, dos peticiones
    # a la vez pasarían las dos por ella.
    if almacen.del_dia(g.testigo["id"]) >= cfg.agentes_techo_dia:
        raise AG.TechoAlcanzado()
    fijos = cfg.agentes_prohibidos
    # Forma primero (normalizar); después, valores (retener_valores). El camino con valor y el sin valor hacen
    # lo mismo: una línea de auditoría con una acción de igual longitud y UNA escritura del testigo y la
    # propuesta. La respuesta no depende de si hubo valor.
    datos = AG.normalizar(almacen, mapa, tipo, cuerpo.get("datos"), fijos, AG.topologia_de(cfg.datos), _motor().plantilla)
    datos, motivo_guardado, valor = AG.retener_valores(datos, motivo)
    _ext("auditoria").anotar("propuesta-con-valor" if valor else "propuesta-sin-valor",
                             f"agente:{g.testigo['nombre']}", testigo=g.testigo["id"])
    p = almacen.crear_propuesta(g.testigo, tipo, datos, motivo_guardado.strip(), valor=valor,
                                maximo=cfg.agentes_aciertos, techo=cfg.agentes_techo_dia)
    return jsonify({"id": p["id"], "tipo": tipo, "estado": AG.estado_publico(p), "hash": p["hash"]}), 201
