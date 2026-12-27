"""La página «Repositorio» (0.6.0): dónde se guarda la copia remota de los secretos cifrados, y cómo cambiarlo.

Todo pasa por boveda/remoto.py. Aquí solo van las pantallas: elegir el remoto (dirección → huella del servidor →
confirmar), ver la clave de la bóveda para registrarla en el repo, probar, traer, subir y quitar. Cada cambio pide la
sesión desbloqueada y queda en la auditoría (sin la dirección entera: el servidor y el tipo bastan).
"""
from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

from . import app as A
from . import remoto as REM

bp = Blueprint("repositorio_web", __name__)


def _raiz():
    return A.cfg().datos


def _pagina(codigo: int = 200, **extra):
    try:
        datos = A.motor().estado_motor()          # 0.8.14 (I2): los datos aceptados, antes en Diagnóstico
    except Exception:                               # noqa: BLE001 - la página no se cae por esto
        datos = None
    return render_template("repositorio.html", info=REM.estado(A.cfg(), _raiz()), datos=datos,
                           migas=[("Configuración", url_for("vistas_web.configuracion"))], **extra), codigo


@bp.get("/repositorio")
@A.requiere_desbloqueo
def pagina():
    return _pagina()


@bp.post("/repositorio/clave")
@A.requiere_desbloqueo
def clave():
    try:
        REM.asegurar_clave(A.cfg())
    except REM.ErrorRemoto as e:
        return _pagina(400, error=str(e))
    A.auditar("repositorio-clave", resultado="ok")
    return _pagina(mensaje="Clave de la bóveda lista. Regístrala en el repo como clave de despliegue con escritura.")


@bp.post("/repositorio/escanear")
@A.requiere_desbloqueo
def escanear():
    texto = str(request.form.get("url", ""))
    try:
        url = REM.analizar(texto)
        claves = REM.escanear(url) if url.tipo == "ssh" else []
        publica = REM.asegurar_clave(A.cfg()) if url.tipo == "ssh" else None
    except REM.ErrorRemoto as e:
        return _pagina(400, error=str(e), url_escrita=texto)
    return _pagina(propuesta={"url": url.texto, "tipo": url.tipo, "host": url.host, "puerto": url.puerto,
                              "claves": claves, "publica": publica})


@bp.post("/repositorio/conectar")
@A.requiere_desbloqueo
def conectar():
    texto, huella = str(request.form.get("url", "")), str(request.form.get("huella", ""))
    try:
        r = REM.conectar(A.cfg(), _raiz(), texto, huella)
        tipo = REM.analizar(texto)
    except REM.ErrorRemoto as e:
        A.auditar("repositorio-conectar", resultado="fallo")
        return _pagina(400, error=str(e), url_escrita=texto)
    A.auditar("repositorio-conectar", resultado="ok" if r.ok else "fallo", tipo=tipo.tipo, servidor=tipo.host or "local")
    return _pagina(200 if r.ok else 400, **({"mensaje": r.texto} if r.ok else {"error": r.texto}))


@bp.post("/repositorio/probar")
@A.requiere_desbloqueo
def probar():
    r = REM.probar(A.cfg(), _raiz())
    return _pagina(200 if r.ok else 400, **({"mensaje": r.texto} if r.ok else {"error": r.texto}))


@bp.post("/repositorio/quitar")
@A.requiere_desbloqueo
def quitar():
    r = REM.quitar(A.cfg(), _raiz())
    A.auditar("repositorio-quitar", resultado="ok" if r.ok else "fallo")
    return _pagina(200 if r.ok else 400, **({"mensaje": r.texto} if r.ok else {"error": r.texto}))


@bp.post("/repositorio/traer")
@A.requiere_desbloqueo
@A.escritura()
def traer():
    with A.motor().escritor(f"web traer ({A.por()})"):
        r = A.motor().traer()
    A.auditar("traer", resultado="ok" if r.ok else "fallo")
    if r.ok and not A.motor().estado_motor().anclado:
        return redirect(url_for("aceptar"))         # 0.10.0: lo que llegó hay que revisarlo: se va directo a eso
    return render_template("resultado.html", titulo="Traer", ok=r.ok, salida=r.texto,
                           texto="Traído." if r.ok else "No se pudo traer.", volver=url_for("repositorio_web.pagina"))
