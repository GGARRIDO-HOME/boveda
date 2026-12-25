"""0.9.2: Configuración › Firma (las passkeys de firma) y la página que firma un lote (docs/DISENO-0.9.md §2).

Una passkey de firma se da de alta aquí (WebAuthn, solo su parte pública) y se registra en cada nodo o máquina desde
su consola, con la orden que da esta página. Desde entonces lo que esa máquina reserva a la firma (cambiar la clave
con la que entra la bóveda; el catálogo de root en la 0.9.3) llega en un lote firmado aquí con la passkey, y es la
máquina quien comprueba la firma. La bóveda sola no puede: no tiene el dedo de la persona.

La web no abre conexiones: el lote lo arma el motor (`clave_entrada preparar`) y lo manda el motor.
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading

from flask import Blueprint, current_app, g, jsonify, redirect, render_template, request, url_for

from . import app as A
from . import passkeys as PK
from . import passkeys_firma as PF
from .conectores import orden_forzada as of

bp = Blueprint("firma_web", __name__)

VIDA_PENDIENTE = 300
ACCIONES = {"clave_entrada:seguir", "clave_entrada:cancelar", "acceso:dar"} | {f"root:{o}" for o in of.OPERACIONES_DE_ROOT}


class Pendientes:
    """El lote que espera la firma de cada sesión (uno), en memoria y con caducidad."""

    def __init__(self, reloj):
        self.reloj = reloj
        self._d: dict = {}
        self._cerrojo = threading.Lock()

    def poner(self, sid: str, datos: dict) -> None:
        with self._cerrojo:
            t = self.reloj()
            self._d = {k: v for k, v in self._d.items() if v["hasta"] > t}
            self._d[sid] = {**datos, "hasta": t + VIDA_PENDIENTE}

    def ver(self, sid: str) -> dict | None:
        with self._cerrojo:
            v = self._d.get(sid)
        return v if v and v["hasta"] > self.reloj() else None

    def tomar(self, sid: str) -> dict | None:
        with self._cerrojo:
            v = self._d.pop(sid, None)
        return v if v and v["hasta"] > self.reloj() else None


def _pendientes() -> Pendientes:
    ext = current_app.extensions["boveda"]
    if "firmas" not in ext:
        ext["firmas"] = Pendientes(A.ext("reloj"))
    return ext["firmas"]


def rp():
    return PK.parte_rp(A.cfg().url)


def _avisar(texto: str) -> None:
    try:
        A.ext("avisos").avisar("passkey", texto)
    except Exception:                                                 # noqa: BLE001
        A.log.exception("avisar de la firma")


# ── Configuración › Firma ────────────────────────────────────────────────────
@bp.get("/configuracion/firma")
@A.requiere_desbloqueo
def pagina(codigo: int = 200, **extra):
    pks = [{**p, "huella": PF.huella(p), "orden": PF.orden_consola(p), "quitar": PF.orden_quitar(p)}
           for p in PF.cargar(A.cfg().estado)]
    return render_template("firma.html", pks=pks, rp=rp(),
                           migas=[("Configuración", url_for("vistas_web.configuracion"))], **extra), codigo


@bp.post("/configuracion/firma/opciones-registro")
@A.requiere_desbloqueo
def opciones_registro():
    r = rp()
    if r is None:
        return jsonify({"error": "Sin BOVEDA_URL (https) no hay passkeys."}), 404
    opciones, reto = PF.opciones_registro(r, [p["id"] for p in PF.cargar(A.cfg().estado)])
    A.ext("retos").guardar(g.sesion.sid, "firma-registro", reto)
    return current_app.response_class(opciones, mimetype="application/json")


@bp.post("/configuracion/firma/registrar")
@A.requiere_desbloqueo
@A.escritura()
def registrar():
    r = rp()
    if r is None:
        return jsonify({"error": "Sin BOVEDA_URL (https) no hay passkeys."}), 404
    reto = A.ext("retos").tomar(g.sesion.sid, "firma-registro")
    if reto is None:
        return jsonify({"error": "El registro caducó. Vuelve a empezar."}), 409
    try:
        p = PF.registrar(A.cfg().estado, r, request.form.get("respuesta", ""), reto[0],
                         request.form.get("nombre", ""), A.por(), A.ext("reloj")())
    except (PK.ErrorPasskey, PF.ErrorFirma) as e:
        return jsonify({"error": str(e)}), 400
    A.auditar("firma-passkey-alta", nombre=p["nombre"], huella=PF.huella(p))
    _avisar(f"{A.por()} dio de alta la passkey de firma «{p['nombre']}» ({PF.huella(p)}). No vale en ninguna "
            "máquina hasta que la registres desde su consola.")
    return jsonify({"ir": url_for("firma_web.pagina") + "#firma-" + p["id"][:16]})


@bp.post("/configuracion/firma/quitar")
@A.requiere_desbloqueo
@A.escritura()
def quitar():
    p = PF.quitar(A.cfg().estado, request.form.get("id", ""))
    if p is None:
        return pagina(400, aviso="Esa passkey de firma no existe.")
    A.auditar("firma-passkey-baja", nombre=p["nombre"])
    _avisar(f"{A.por()} quitó la passkey de firma «{p['nombre']}» de la bóveda. Las máquinas la siguen aceptando hasta "
            "que la quites de su consola.")
    return pagina(200, quitada=p | {"quitar": PF.orden_quitar(p)})


# ── Firmar un lote ───────────────────────────────────────────────────────────
def pedir_firma(lote_b64: str, accion: str, resumen: list, volver: str, pedido: dict | None = None):
    """Deja el lote esperando la firma de esta sesión y lleva a la página que lo firma. `pedido`: la orden de root
    (0.9.3), con su contenido; se queda en memoria, con el lote."""
    if accion not in ACCIONES:
        raise ValueError("acción de firma desconocida")
    _pendientes().poner(g.sesion.sid, {"lote": lote_b64, "accion": accion, "resumen": resumen, "volver": volver,
                                       "pedido": pedido})
    return redirect(url_for("firma_web.firmar"))


def _lote_bytes(p: dict) -> bytes:
    return base64.b64decode(p["lote"], validate=True)


def _contenido_a_la_vista(p: dict | None) -> str:
    """Lo que se va a escribir, entero, antes de firmarlo: un fichero de root puede dar cualquier permiso, y quien firma
    tiene que verlo, no solo su huella (auditoría 2026-12)."""
    pedido = (p or {}).get("pedido") or {}
    if pedido.get("op") != "root_fichero_escribir":
        return ""
    return base64.b64decode(pedido.get("contenido") or "").decode("utf-8", "replace")


@bp.get("/firmar")
@A.requiere_desbloqueo
def firmar():
    p = _pendientes().ver(g.sesion.sid)
    pks = PF.cargar(A.cfg().estado)
    lote = json.loads(_lote_bytes(p)) if p else None
    return render_template("firmar.html", p=p, lote=lote, pks=pks, rp=rp(), contenido=_contenido_a_la_vista(p),
                           migas=[("Configuración", url_for("vistas_web.configuracion"))])


@bp.post("/firmar/opciones")
@A.requiere_desbloqueo
def firmar_opciones():
    p = _pendientes().ver(g.sesion.sid)
    r = rp()
    pks = PF.cargar(A.cfg().estado)
    if p is None:
        return jsonify({"error": "No hay nada esperando tu firma (o caducó)."}), 409
    if r is None or not pks:
        return jsonify({"error": "Hace falta BOVEDA_URL y una passkey de firma."}), 404
    reto = hashlib.sha256(_lote_bytes(p)).digest()
    return jsonify({"challenge": PK.b64u(reto), "rpId": r[0], "timeout": 120000, "userVerification": "required",
                    "allowCredentials": [{"type": "public-key", "id": x["id"]} for x in pks]})


@bp.post("/firmar/enviar")
@A.requiere_desbloqueo
@A.escritura()
def firmar_enviar():
    p = _pendientes().tomar(g.sesion.sid)
    if p is None:
        return jsonify({"error": "No hay nada esperando tu firma (o caducó)."}), 409
    try:
        c = json.loads(request.form.get("respuesta", ""))
        firma = {"id": c["id"], "authenticatorData": c["response"]["authenticatorData"],
                 "clientDataJSON": c["response"]["clientDataJSON"], "signature": c["response"]["signature"]}
        if not all(isinstance(v, str) for v in firma.values()):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return jsonify({"error": "La respuesta de la passkey no tiene la forma esperada."}), 400
    lote = _lote_bytes(p)
    pk = next((x for x in PF.cargar(A.cfg().estado) if x["id"] == firma["id"]), None)
    # La comprueba también la bóveda (la misma función que el receptor): un error se ve aquí, antes de mandarlo.
    motivo = "esa passkey no es de firma" if pk is None else \
        of.firma_webauthn_valida(PF.publica_de(pk), hashlib.sha256(lote).digest(), firma)
    if motivo:
        A.auditar("firma-rechazada", motivo=motivo[:120])
        _avisar(f"Una firma de {A.por()} no valió: {motivo}.")
        return jsonify({"error": f"La firma no vale: {motivo}."}), 400
    modulo, _, paso = p["accion"].partition(":")
    if modulo == "root":
        from . import root_web as RW
        resultados()[g.sesion.sid] = RW.enviar_firmado(p, firma, pk)
        return jsonify({"ir": p["volver"]})
    if modulo == "acceso":
        from . import destinos_web as DW
        resultados()[g.sesion.sid] = DW.acceso_firmado(p, firma, pk)
        return jsonify({"ir": p["volver"]})
    firmado = json.dumps({"lote": p["lote"], "firma": firma}).encode()
    with A.motor().escritor(f"web clave de entrada {paso} firmado ({A.por()})"):
        r = A.motor().clave_entrada(paso, firmado=firmado)
    A.auditar("firma-lote", para=p["accion"], passkey=pk["nombre"], resultado="ok" if r.ok else "fallo")
    try:
        datos = json.loads(r.texto)
    except ValueError:
        datos = {}
    if not isinstance(datos, dict):
        datos = {}
    datos["paso"] = paso
    rechazos = [s for s in datos.get("sitios") or [] if isinstance(s, dict) and s.get("estado") in ("firma", "error")
                and "firma" in str(s.get("motivo") or "")]
    if rechazos:
        _avisar("Alguna máquina rechazó la orden firmada: " + "; ".join(
            f"{s.get('nombre')}: {str(s.get('motivo'))[:120]}" for s in rechazos))
    resultados()[g.sesion.sid] = datos
    return jsonify({"ir": p["volver"]})


def resultados() -> dict:
    """Lo que contestó el motor tras firmar, por sesión, para que lo enseñe la página a la que se vuelve."""
    return current_app.extensions["boveda"].setdefault("firmas_resultado", {})
