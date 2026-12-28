"""0.13.0: la bóveda de quien solo propone. Ve nombres, manda propuestas y mira cómo van. Son las mismas propuestas que las de un agente
(boveda/agentes.py), con las mismas reglas de forma, y las revisa quien aprueba en el mismo sitio.

Dos diferencias con un agente:
  - Una persona no tiene máquinas vetadas: esa lista es para que un agente no apunte a la que él controla.
  - Si lo que manda lleva el valor de un secreto, se le dice. Casi siempre es un despiste (pegarlo en el motivo), y así lo corrige. Para que no
    sirva de comprobador de contraseñas, a la tercera en un día ya no puede proponer hasta el siguiente, y queda en la auditoría.

0.14.0: si la clave nueva la tiene ella, puede mandarla en su campo: se cifra al llegar y solo la abre quien aprueba (valor_enviado.py)."""
from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from . import agentes as AG
from . import agentes_web as AGW
from . import app as A
from . import seguridad as S
from . import valor_enviado as VE

bp = Blueprint("proponer_web", __name__)
VALORES_AL_DIA = 3
TIPOS = {
    "alta": ("Guardar un secreto nuevo", "Una clave que tienes tú, y la mandas cifrada, o que está en una máquina, y dices dónde."),
    "asignacion": ("Dar un secreto a un servicio", "Una variable de su .env, con un secreto que ya existe o con uno nuevo."),
    "programa": ("Añadir un servicio", "Un programa que la bóveda aún no conoce: dónde corre y qué variables lleva."),
    "rotacion": ("Cambiar un valor", "Un secreto que ha caducado o que se ha podido ver. Si ya tienes el nuevo, lo mandas cifrado."),
}
FORMAS = (("", "No está en ninguna máquina"), ("env_key", "En una variable de un .env"),
          ("entrecomillado", "Entre comillas en un Gradle, TOML o JSON"), ("fichero", "En un fichero de una línea, entero"),
          ("fichero_b64", "En un fichero binario o de varias líneas"))


@bp.errorhandler(AG.TechoAlcanzado)
def _techo(_e):
    return A.error("Has llegado al tope de propuestas de hoy. Mañana puedes seguir.", 429)


@bp.errorhandler(AG.SinComprobacion)
def _sin_comprobacion(_e):
    return A.error("Ahora no se pueden recibir propuestas: a la bóveda le falta la pimienta de las huellas. Díselo a quien la administra.", 503)


@bp.errorhandler(VE.NoSePuedeCifrar)
def _sin_clave(_e):
    return A.error("Ahora no se puede cifrar el valor: la bóveda no encuentra su clave pública. No se ha guardado nada. Mándala sin el valor y "
                   "díselo a quien la administra.", 503)


@bp.errorhandler(AG.NoEncontrado)
def _no_esta(_e):
    return A.error("Ese secreto o ese servicio ya no están en la bóveda. Vuelve a elegirlo.", 409)


def _yo() -> dict:
    return {"id": AG.DE_PERSONA + g.quien, "nombre": g.quien}


def _almacen() -> AG.Almacen:
    return A.ext("agentes")


def _que_hay() -> tuple:
    """(servicios, secretos), con sus referencias y solo nombres."""
    mapa, alm = A.motor().mapa(), _almacen()
    desp = A.despliegues(mapa)
    servicios = [{"ref": alm.ref("programa", str(n)), "nombre": str(n), "ct": d.get("ct")} for n, d in sorted(desp.items())]
    secretos = []
    for seccion in S.SECCIONES:
        for nombre, e in sorted((mapa.get(seccion) or {}).items()):
            e = e if isinstance(e, dict) else {}
            usos = [x for x in e.get("destinos") or [] if isinstance(x, dict)]
            secretos.append({"ref": alm.ref("secreto", str(nombre)), "nombre": str(nombre), "seccion": seccion,
                             "modo": str(e.get("rotacion") or "—"), "rotado": str(e.get("rotado") or e.get("creado") or ""),
                             "servicios": sorted({str(x["servicio"]) for x in usos if x.get("servicio")})})
    return servicios, secretos


@bp.get("/proponer")
def inicio():
    suyas = sorted(_almacen().propuestas(_yo()["id"]), key=lambda p: p["creada"], reverse=True)
    return render_template("proponer.html", tipos=TIPOS, propuestas=[{**p, "resumen": AGW.resumen(p)} for p in suyas])


@bp.get("/proponer/que-hay")
def que_hay():
    servicios, secretos = _que_hay()
    return render_template("proponer_que_hay.html", servicios=servicios, secretos=secretos)


def _formulario(tipo: str, fallo: str = "", codigo: int = 200):
    servicios, secretos = _que_hay()
    if tipo == "rotacion":
        secretos = [s for s in secretos if s["modo"] in ("interna", "externa")]
    if tipo == "asignacion":
        secretos = [s for s in secretos if s["seccion"] == "services"]
    return render_template("proponer_nueva.html", tipo=tipo, titulo=TIPOS[tipo][0], que=TIPOS[tipo][1], servicios=servicios,
                           secretos=secretos, formas=FORMAS, fallo=fallo, f=request.form, maximo=AG.MOTIVO_MAX), codigo


@bp.get("/proponer/<tipo>")
def nueva(tipo):
    if tipo not in TIPOS:
        abort(404)
    return _formulario(tipo)


def _datos(tipo: str) -> dict:
    """Del formulario a la forma de la API: solo lo que se ha rellenado."""
    f = {k: str(v).strip() for k, v in request.form.items() if str(v).strip()}
    if tipo == "rotacion":
        return {"secreto": f.get("secreto", "")}
    if tipo == "programa":
        return {**{k: f[k] for k in ("servicio", "ct", "ruta", "unidad") if k in f},
                "variables": f.get("variables", "").replace(",", " ").split()}
    if tipo == "asignacion":
        d = {k: f[k] for k in ("programa", "variable") if k in f}
        if f.get("cual") == "nuevo":
            return {**d, "nuevo": {"nombre": f.get("nombre", ""), "modo": f.get("modo", "externa")}}
        return {**d, "secreto": f.get("secreto", "")}
    d = {k: f[k] for k in ("nombre", "modo", "nota", "panel") if k in f}
    if f.get("forma"):
        d["origen"] = {"tipo": f["forma"], **{k: f[k] for k in ("ct", "fichero", "clave") if k in f}}
    return d


def _valor_que_manda(tipo: str, datos: dict, mapa: dict, motivo: str) -> bytearray | None:
    """El valor del formulario, si lo hay y esa propuesta puede llevarlo."""
    valor = VE.leer(request.form.get("valor", ""))
    if valor is None:
        return None
    if tipo == "alta":
        porque = "Has dicho en qué máquina está: la bóveda lo leerá de ahí. Deja el valor vacío, o quita la máquina." if "origen" in datos else ""
    elif tipo == "asignacion":
        porque = "" if "nuevo" in datos else "Ese secreto ya tiene su valor. Si hay que cambiarlo, usa «Cambiar un valor»."
    elif tipo == "rotacion":
        e = (mapa.get("services") or {}).get(datos["secreto"])
        porque = "" if e and e.get("rotacion") == "externa" else "Ese secreto no admite un valor en la propuesta. Deja el campo vacío y propón solo el cambio."
    else:
        porque = "Un servicio nuevo no lleva valores: pide después cada secreto."
    if not porque and VE.tambien_en(valor, [datos, motivo]):
        porque = "Has escrito el valor también en otro campo, y ese se guarda sin cifrar. Déjalo solo en el suyo."
    if porque:
        S.borrar(valor)
        raise S.EntradaInvalida(porque)
    return valor


@bp.post("/proponer/<tipo>")
def nueva_post(tipo):
    if tipo not in TIPOS:
        abort(404)
    alm, yo, cfg = _almacen(), _yo(), A.cfg()
    motivo = str(request.form.get("motivo", "")).strip()
    if alm.valores_hoy(yo["id"]) >= VALORES_AL_DIA:
        return A.error("Hoy has mandado varias veces el valor de un secreto. Por seguridad, no puedes proponer hasta mañana. Si es urgente, "
                       "díselo a quien revisa las propuestas.", 429)
    try:
        if not motivo or len(motivo) > AG.MOTIVO_MAX or not motivo.isprintable():
            raise S.EntradaInvalida(f"Di por qué, en una línea de hasta {AG.MOTIVO_MAX} caracteres: es lo que leerá quien la revise.")
        mapa = A.motor().mapa()
        datos = AG.normalizar(alm, mapa, tipo, _datos(tipo), AG.PERSONA)
        valor = _valor_que_manda(tipo, datos, mapa, motivo)
    except S.EntradaInvalida as e:
        # El valor no vuelve a la página: si lo había, hay que escribirlo otra vez.
        return _formulario(tipo, str(e) + (" Vuelve a escribir el valor." if request.form.get("valor") else ""), 400)
    try:
        sobre = VE.cerrar(valor, A.motor().destinatarios()) if valor else ""
    finally:
        S.borrar(valor)
    _, _, lleva_valor = AG.retener_valores(datos, motivo)
    if lleva_valor:
        van = alm.contar_valor(yo["id"])
        A.auditar("propuesta-de-persona-rechazada", tipo=tipo, veces=van)
        # No se vuelve a pintar el formulario: llevaría el valor de vuelta a la página.
        return A.error("Eso lleva el valor de un secreto que ya está en la bóveda, y en una propuesta no va ninguno. No se ha guardado nada. "
                       "Vuelve a escribirla sin él: basta con su nombre.", 400)
    p = alm.crear_propuesta(yo, tipo, datos, motivo, valor=False, maximo=10 ** 9, techo=cfg.agentes_techo_dia, sobre=sobre)
    A.auditar("propuesta-de-persona", propuesta=p["id"], tipo=tipo, cifrado=bool(sobre))
    return redirect(url_for("proponer_web.inicio"))


@bp.post("/proponer/<pid>/retirar")
def retirar(pid):
    """Se equivocó, o mandó el valor que no era: su propuesta se cierra y el sobre se borra."""
    try:
        p = _almacen().retirar(pid, _yo()["id"])
    except AG.NoEncontrado:
        return A.error("Esa propuesta ya no se puede retirar: se ha aplicado o rechazado.", 409)
    A.auditar("propuesta-retirar", propuesta=pid, tipo=p["tipo"])
    return redirect(url_for("proponer_web.inicio"))
