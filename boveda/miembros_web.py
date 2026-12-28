"""0.13.0: invitar a una persona, cambiar lo que puede hacer y quitarla (Miembros). Solo quien administra, con la bóveda abierta y
volviendo a poner su frase: dar un papel que abre la bóveda es dar una llave.

La lista la pinta `vistas_web.miembros`; aquí va lo que cambia algo. Los papeles, en boveda/roles.py; las llaves, en boveda/llaves.py."""
from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from . import acceso as AC
from . import acceso_web as AW
from . import agentes as AG
from . import app as A
from . import llaves as LL
from . import roles as RO
from . import seguridad as S

bp = Blueprint("miembros_web", __name__)
HORAS = {RO.PROPONER: 24, RO.APROBAR: 4, RO.ADMINISTRAR: 4}       # un enlace que da una llave dura menos


@bp.errorhandler(AC.ErrorAcceso)
def _no_vale(e):
    return A.error(str(e), 409)


def _almacen() -> AC.Almacen:
    if A.cfg().acceso != "clave":
        raise A.Conflicto("Aquí se entra con el login de Tailscale: no hay usuarios propios ni papeles. Con BOVEDA_ACCESO=clave, sí.")
    return A.ext("acceso")


def _otra(usuario: str) -> dict:
    """La ficha de otra persona. Uno no se cambia a sí mismo: se quedaría fuera sin querer."""
    ficha = _almacen().ficha(usuario)
    if ficha is None:
        abort(404)
    if g.get("acceso") and usuario == g.acceso["usuario"]:
        raise A.Conflicto("Eso no te lo puedes hacer a ti: pídeselo a otra persona que administre. Tu contraseña y tu frase, en «Mi acceso».")
    return ficha


def _papel() -> str:
    rol = str(request.form.get("papel", ""))
    if rol not in RO.ROLES:
        raise S.EntradaInvalida("Elige qué puede hacer.")
    return rol


def _con_frase(hacer):
    """`hacer(identidad)` si la frase de quien pide es buena. La identidad se borra al salir."""
    claves, resp = A.comprobar_frase()
    if resp:
        return resp
    if claves is None:
        A.auditar("miembros-sin-frase")
        return A.error("Frase incorrecta: no se ha cambiado nada.", 403)
    try:
        return hacer(claves)
    finally:
        S.borrar(claves)


def _enlace(usuario: str, rol: str, claves, solo_frase: bool = False):
    """El enlace de un solo uso. Si el papel abre la bóveda, dentro va su llave (boveda/llaves.py)."""
    estado, horas = A.cfg().estado, HORAS[rol]
    testigo = _almacen().crear_enlace(usuario, horas * 60, rol, solo_frase)
    if RO.puede(rol, RO.APROBAR):
        LL.crear_traspaso(estado, usuario, testigo, claves)
    else:
        LL.quitar_traspaso(estado, usuario)
    LL.purgar(estado, _almacen().con_enlace())
    base = A.cfg().url or request.host_url.rstrip("/")
    return render_template("miembro_enlace.html", usuario=usuario, rol=rol, RO=RO, horas=horas, solo_frase=solo_frase,
                           direccion=f"{base}{url_for('acceso.enlace')}?t={testigo}")


@bp.post("/miembros/invitar")
@A.requiere_desbloqueo
def invitar():
    usuario, rol = AC.validar_usuario(request.form.get("nombre", "")), _papel()
    if _almacen().ficha(usuario) is not None:
        raise A.Conflicto(f"«{usuario}» ya está. Para darle otro enlace, usa el suyo en la lista.")

    def hacer(claves):
        pagina = _enlace(usuario, rol, claves)
        A.auditar("miembro-invitar", usuario=usuario, papel=rol)
        return pagina
    return _con_frase(hacer)


@bp.post("/miembros/<usuario>/enlace")
@A.requiere_desbloqueo
def enlace(usuario):
    """Otro enlace para alguien que ya está: perdió la contraseña o la frase, o se le pasó el plazo."""
    ficha = _otra(usuario)

    def hacer(claves):
        pagina = _enlace(usuario, ficha["rol"], claves)
        A.auditar("miembro-enlace", usuario=usuario, papel=ficha["rol"])
        return pagina
    return _con_frase(hacer)


@bp.post("/miembros/<usuario>/papel")
@A.requiere_desbloqueo
def papel(usuario):
    ficha, rol = _otra(usuario), _papel()
    if rol == ficha["rol"]:
        return redirect(url_for("vistas_web.miembros"))

    def hacer(claves):
        antes = _almacen().poner_papel(usuario, rol)
        if rol == RO.PROPONER:
            LL.quitar(A.cfg().estado, usuario)
        AW.soltar_frases_huerfanas(usuario)
        A.auditar("miembro-papel", usuario=usuario, antes=antes, papel=rol)
        if RO.puede(rol, RO.APROBAR) and LL.sobre(A.cfg().estado, usuario) is None:
            return _enlace(usuario, rol, claves, solo_frase=ficha["tiene_contrasena"])
        return redirect(url_for("vistas_web.miembros"))
    return _con_frase(hacer)


VIO = {"revelar": "secreto", "revelar-entorno": "fichero"}


def lo_que_vio(usuario: str) -> list:
    """Los secretos y los .env cuyo valor pidió ver esa persona, y los secretos cuyo valor mandó ella en una propuesta (0.14.0), según la
    auditoría: lo que conviene rotar cuando se va."""
    vistos = {}
    for x in A.ext("auditoria").leer(10 ** 9):
        campo = VIO.get(x.get("accion"))
        if campo and x.get("quien") == usuario and x.get(campo):
            vistos[(campo, str(x[campo]))] = str(x.get("cuando", ""))
        elif x.get("lo_mando") == usuario and x.get("secreto"):
            vistos[("secreto", str(x["secreto"]))] = str(x.get("cuando", ""))
    return sorted(({"que": campo, "nombre": n, "cuando": c} for (campo, n), c in vistos.items()), key=lambda v: v["cuando"], reverse=True)


@bp.get("/miembros/<usuario>/quitar")
@A.requiere_desbloqueo
def quitar(usuario):
    mapa = A.motor().mapa()
    return render_template("miembro_quitar.html", ficha=_otra(usuario), RO=RO, vistos=lo_que_vio(usuario),
                           hay={str(n) for s in S.SECCIONES for n in mapa.get(s) or {}})


@bp.post("/miembros/<usuario>/quitar")
@A.requiere_desbloqueo
def quitar_post(usuario):
    _otra(usuario)

    def hacer(_claves):
        _almacen().borrar_usuario(usuario, aunque_sea_el_ultimo=False)
        LL.quitar(A.cfg().estado, usuario)
        AW.soltar_frases_huerfanas(usuario)
        A.ext("agentes").rechazar_lo_de(AG.DE_PERSONA + usuario)
        A.auditar("miembro-quitar", usuario=usuario)
        return redirect(url_for("vistas_web.miembros"))
    return _con_frase(hacer)
