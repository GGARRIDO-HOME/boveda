"""0.9.3: «Root (firmado)», el catálogo de root desde la página de una máquina o de un nodo (docs/DISENO-0.9.md §3).

Cada orden se arma aquí con lo del formulario, el motor la convierte en un lote (`motor/root.py preparar`), la
passkey lo firma en /firmar y el motor la manda (`enviar`). La máquina comprueba su nivel (`root`, que solo da su
consola) y la firma. Sin un canal de aviso comprobado no se ofrece (§4): lo que se hace con root se avisa siempre.

La web no abre conexiones. El contenido de un fichero a escribir viaja en la memoria de la petición pendiente, nunca
en el disco de la bóveda. Lo que lee `root_fichero_leer` se enseña una vez y no se guarda.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import shlex

from flask import Blueprint, g, redirect, render_template, request, url_for

from . import app as A
from . import claves_fuera as CF
from .conectores import orden_forzada as of

bp = Blueprint("root_web", __name__)

QUE = {"root_clave_generar": "generar una clave SSH", "root_clave_borrar": "borrar una clave SSH",
       "root_autorizar": "cambiar un authorized_keys", "root_fichero_leer": "leer un fichero",
       "root_fichero_escribir": "escribir un fichero", "root_servicio": "un servicio de systemd",
       "root_usuario": "un usuario"}
OPERACIONES = tuple(QUE)
TOPE_TEXTO = 256 << 10


class Malo(ValueError):
    pass


def pedido_de_formulario(clase: str, nombre: str, form=None) -> tuple[dict, list]:
    """El formulario -> (pedido para el motor, resumen para la página de firmar). Malo si algo no vale."""
    f = form if form is not None else request.form
    campo = lambda k, d="": (f.get(k) or d).strip()                     # noqa: E731
    operacion = campo("op")
    if operacion not in OPERACIONES:
        raise Malo("esa operación de root no existe")
    contenido = b""
    u = campo("usuario")
    if operacion in ("root_clave_generar", "root_clave_borrar"):
        args = [u, campo("nombre")]
        texto = f"{'generar' if operacion == 'root_clave_generar' else 'borrar'} la clave ~{u}/.ssh/{args[1]}"
    elif operacion == "root_autorizar":
        accion = campo("accion")
        clave = " ".join(campo("clave").split()[:2])
        args = [u, accion]
        if accion == "anadir":
            datos = {"clave": clave, "restrict": f.get("restrict") == "1"}
            for k in ("from", "command", "comentario"):
                if campo(k):
                    datos[k] = campo(k)
            contenido = json.dumps(datos, sort_keys=True).encode()
            try:
                linea = of.linea_root_autorizar(contenido).decode()
            except of.Parada as e:
                raise Malo(str(e)) from None
            texto = f"añadir a ~{u}/.ssh/authorized_keys: {linea[:200]}"
        else:
            contenido = clave.encode()
            texto = f"quitar de ~{u}/.ssh/authorized_keys la clave {clave[:60]}…"
    elif operacion == "root_fichero_leer":
        args = [campo("ruta")]
        texto = f"leer {args[0]}"
    elif operacion == "root_fichero_escribir":
        cuerpo = (f.get("contenido") or "").replace("\r\n", "\n")
        contenido = cuerpo.encode("utf-8")
        if not contenido or len(contenido) > TOPE_TEXTO:
            raise Malo("el contenido está vacío o pasa de 256 KiB")
        sello = datetime.datetime.fromtimestamp(A.ahora()).strftime("%Y%m%d-%H%M%S")
        args = [campo("ruta"), campo("modo", "-"), campo("previo", "nuevo"), campo("dueno", "-"), sello,
                hashlib.sha256(contenido).hexdigest()]
        texto = (f"escribir {args[0]} ({len(contenido)} bytes, huella {args[5][:12]}…; "
                 f"{'nuevo' if args[2] == 'nuevo' else 'sustituye al de huella ' + args[2][:12] + '…'})")
    elif operacion == "root_servicio":
        args = [campo("unidad"), campo("accion")]
        texto = f"{args[1]} {args[0]}"
    else:
        args = [u, campo("accion")]
        texto = f"{args[1]} el usuario {u}"
    if operacion in ("root_fichero_leer", "root_fichero_escribir") and of.ruta_protegida(args[0]):
        raise Malo(f"{args[0]}: {of.MOTIVOS_ROOT[9][1]}")
    try:
        # Como lo validará la máquina (el objetivo lo pone el motor: aquí uno cualquiera que valga).
        of.interpretar(shlex.join([operacion, "nodo", *args]))
    except of.Parada as e:
        raise Malo(str(e)) from None
    if operacion == "root_servicio" and args[1] == "parar" and args[0].removesuffix(".service") in of.NO_SE_PARAN:
        raise Malo(f"{args[0]} no se para desde la bóveda: te quedarías sin entrar")
    if operacion == "root_usuario" and u == "root":
        raise Malo("root no se crea ni se bloquea desde la bóveda")
    pedido = {"sitio": {"clase": clase, "nombre": nombre}, "op": operacion, "args": args,
              "contenido": base64.b64encode(contenido).decode()}
    return pedido, [f"Con root en {texto_sitio(clase, nombre)}: {texto}."]


def texto_sitio(clase: str, nombre: str) -> str:
    return f"el nodo {nombre}" if clase == "nodo" else nombre


def volver_a(clase: str, nombre: str) -> str:
    return url_for("nodos_web.nodo", nodo=nombre) if clase == "nodo" else url_for("maquina", destino=nombre, ver="acceso")


def _sitio_bueno(clase: str, nombre: str) -> bool:
    return clase in ("maquina", "nodo") and bool(of.NODO.fullmatch(nombre) or of.re.fullmatch(r"[1-9][0-9]{0,8}",
                                                                                                 nombre))


@bp.post("/root/<clase>/<nombre>")
@A.requiere_desbloqueo
def preparar(clase, nombre):
    from . import firma_web as FW
    if not _sitio_bueno(clase, nombre):
        return A.error("Ese sitio no existe.", 404)
    if not A._hay_canal():
        return A.error("Sin un canal de aviso comprobado no se usa root: añade uno en Configuración › Avisos.", 409)
    try:
        pedido, resumen = pedido_de_formulario(clase, nombre)
    except Malo as e:
        return A.error(f"No se puede pedir eso: {e}.", 400)
    r = A.motor().root("preparar", json.dumps(pedido).encode())
    try:
        datos = json.loads(r.texto)
    except ValueError:
        datos = {}
    if not r.ok or not isinstance(datos, dict) or "lote" not in datos:
        return A.error("El motor no pudo armar la orden: " + str((datos or {}).get("error") or r.texto)[-300:], 502)
    return FW.pedir_firma(datos["lote"], f"root:{pedido['op']}", resumen, url_for("root_web.resultado"),
                          pedido=pedido)


def enviar_firmado(p: dict, firma: dict, pk: dict) -> dict:
    """Desde /firmar/enviar, con la firma ya comprobada aquí: el motor la manda. -> el resultado para la página."""
    pedido = {**p["pedido"], "lote": p["lote"], "firma": firma}
    sitio = pedido["sitio"]
    donde = texto_sitio(sitio["clase"], sitio["nombre"])
    with A.motor().escritor(f"web root {pedido['op']} en {donde} ({A.por()})"):
        r = A.motor().root("enviar", json.dumps(pedido).encode())
    try:
        datos = json.loads(r.texto)
    except ValueError:
        datos = {}
    datos = datos if isinstance(datos, dict) else {}
    ok = r.ok and datos.get("ok") is True
    salida = str(datos.get("salida") or "") if ok else ""
    res = {"root": True, "op": pedido["op"], "que": QUE[pedido["op"]], "args": pedido["args"], "sitio": sitio,
           "donde": donde, "ok": ok, "error": "" if ok else str(datos.get("error") or r.texto or "falló")[-400:],
           "volver": volver_a(sitio["clase"], sitio["nombre"])}
    if ok and pedido["op"] == "root_fichero_leer":
        contenido = salida.encode("utf-8", "surrogateescape")
        res.update(leido=salida, huella=hashlib.sha256(contenido).hexdigest(), tamano=len(contenido))
    elif ok and pedido["op"] == "root_clave_generar":
        publica = " ".join(salida.split()[:2])
        res["publica"] = publica
        CF.anotar(A.cfg().estado, sitio["nombre"] if sitio["clase"] == "maquina" else f"nodo:{sitio['nombre']}",
                  pedido["args"][0], pedido["args"][1], publica,
                  datetime.datetime.fromtimestamp(A.ahora()).isoformat(timespec="seconds"))
    elif ok and pedido["op"] == "root_clave_borrar":
        CF.quitar(A.cfg().estado, sitio["nombre"] if sitio["clase"] == "maquina" else f"nodo:{sitio['nombre']}",
                  pedido["args"][0], pedido["args"][1])
    elif ok:
        res["salida"] = salida[:2000]
    # Lo que se lee no va en el registro ni en el aviso: solo qué se hizo y dónde.
    A.auditar("root", op=pedido["op"], en=donde, passkey=pk["nombre"], resultado="ok" if ok else "fallo")
    _avisar(f"{'Hecho' if ok else 'No se pudo'} con root en {donde}: {QUE[pedido['op']]} "
            f"({' '.join(a for a in pedido['args'] if len(a) < 64)}), firmado por la passkey «{pk['nombre']}» "
            f"({A.por()})." + ("" if ok else f" Motivo: {res['error'][:200]}"))
    return res


def _avisar(texto: str) -> None:
    try:
        A.ext("avisos").avisar("root", texto)
    except Exception:                                                 # noqa: BLE001
        A.log.exception("avisar de root")


@bp.get("/root/resultado")
@A.requiere_desbloqueo
def resultado():
    from . import firma_web as FW
    r = FW.resultados().pop(g.sesion.sid, None)
    if not (isinstance(r, dict) and r.get("root")):
        return A.error("No hay ninguna orden de root acabada que enseñar.", 404)
    return render_template("root_resultado.html", r=r, migas=[(r["donde"], r["volver"])])


# ── 0.9.3: renunciar a un nivel desde la web ─────────────────────────────────
#
# La bóveda puede quedarse por debajo del nivel que le dio la consola en un sitio (no subirse: eso solo la consola).
# La renuncia va en la configuración firmada del nodo o destino, y el receptor la aplica (`nivel_de`).

def receptor_de(clase: str, nombre: str) -> tuple[str, str]:
    """El sitio de la web -> (receptor al que va la configuración, objetivo dentro de él). Malo si no tiene receptor."""
    if clase == "nodo":
        return nombre, "nodo"
    m = A.arbol()["maquinas"].get(nombre)
    if m is None:
        raise Malo("esa máquina no está en la bóveda")
    if m.get("tipo") == "Destino":
        if m.get("modo") == "libre":
            raise Malo("un destino libre no tiene receptor")
        return nombre, "local"
    if m.get("tipo") in ("CT", "VM") and m.get("nodo"):
        return m["nodo"], nombre
    raise Malo("esa máquina no está detrás de un receptor")


@bp.app_context_processor
def _renuncias():
    def renuncia_de(clase: str, nombre: str) -> str:
        try:
            receptor, objetivo = receptor_de(clase, nombre)
        except (Malo, Exception):                                     # noqa: BLE001 - la ficha no se cae por esto
            return ""
        from . import niveles as NV
        return (NV.renuncias(A.cfg().estado).get(receptor) or {}).get(objetivo, "")
    return {"renuncia_de": renuncia_de}


@bp.post("/niveles/renunciar")
@A.requiere_desbloqueo
@A.escritura()
def renunciar():
    from . import niveles as NV
    clase, nombre, nivel = (request.form.get(k, "").strip() for k in ("clase", "nombre", "nivel"))
    if not _sitio_bueno(clase, nombre) or nivel not in ("", "lectura", "secretos"):
        return A.error("Esa renuncia no vale.", 400)
    try:
        receptor, objetivo = receptor_de(clase, nombre)
    except Malo as e:
        return A.error(f"No se puede: {e}.", 400)
    actual = NV.nivel(A.cfg().estado, f"nodo:{nombre}" if clase == "nodo" else nombre)
    if nivel and (not actual or NV.NIVELES.index(nivel) >= NV.NIVELES.index(actual)):
        # Pedir más de lo que tiene haría que el receptor rechazara la configuración entera.
        return A.error(f"Solo se renuncia a menos de lo que tiene ahora ({actual or 'sin comprobar'}).", 400)
    NV.renunciar(A.cfg().estado, receptor, objetivo, nivel)
    donde = texto_sitio(clase, nombre)
    r = A.motor().nodo("configurar", receptor, g.sesion.clave())
    A.auditar("nivel-renuncia", en=donde, nivel=nivel or "consola", resultado="ok" if r.ok else "fallo")
    texto = (f"La bóveda renuncia en {donde}: se queda en «{nivel}»." if nivel else
             f"La bóveda vuelve en {donde} al nivel que le dio la consola.")
    try:
        A.ext("avisos").avisar("nivel", f"{texto} ({A.por()})" + ("" if r.ok else " Aún no llegó a la máquina."))
    except Exception:                                                 # noqa: BLE001
        A.log.exception("avisar de la renuncia")
    if not r.ok:
        return A.error(f"{texto} Queda apuntado, pero la configuración no llegó a la máquina: {r.texto[-300:]} "
                       "Irá con la próxima.", 502)
    return redirect(volver_a(clase, nombre))
