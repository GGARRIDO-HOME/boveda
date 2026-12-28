"""Pantallas y puerta del acceso con contraseña y passkeys (BOVEDA_ACCESO=clave). Ver boveda/acceso.py.

La puerta corre en el `before_request` de la web (y del modo instalación): sin una sesión de acceso válida solo
se llega a /entrar, al enlace de un solo uso y a los estáticos. Si además hay BOVEDA_LOGINS, se exige también la
cabecera de Tailscale de un login de la lista (la web solo escucha en loopback: la cabecera la pone `serve`).

La sesión de desbloqueo (la de la frase, en memoria) se ata a la sesión de acceso: al salir, o si la sesión de
acceso se cierra desde otro sitio, la identidad desbloqueada no la recoge nadie más.
"""
from flask import (Blueprint, Response, abort, current_app, g, jsonify, redirect, render_template, request,
                   url_for)

from . import acceso as AC
from . import llaves as LL
from . import passkeys as PK
from . import roles as RO
from . import seguridad as S

bp = Blueprint("acceso", __name__)
COOKIE = "boveda_acceso"
LIBRES = frozenset({"acceso.entrar", "acceso.entrar_post", "acceso.enlace", "acceso.enlace_post",
                    "acceso.passkey_opciones_entrada", "acceso.passkey_entrar", "static"})


def _ext(nombre):
    return current_app.extensions["boveda"][nombre]


def _cfg():
    return current_app.config["BOVEDA"]


def _auditar(accion: str, **campos) -> None:
    _ext("auditoria").anotar(accion, g.get("quien") or "anónimo", **campos)


def _prohibido() -> Response:
    return Response("Prohibido.\n", status=403, mimetype="text/plain", headers={"Cache-Control": "no-store"})


def rp() -> tuple | None:
    return PK.parte_rp(_cfg().url)


# ── Puerta ────────────────────────────────────────────────────────────────────
def puerta() -> Response | None:
    """Pone g.quien, g.acceso (la sesión de acceso o None) y g.login_sesion (a qué se ata la sesión de la frase).
    Devuelve una respuesta si la petición no pasa."""
    g.acceso = g.rol = None
    permitidos = _cfg().logins
    if permitidos:                                  # Tailscale opcional: si hay lista, se suma a la contraseña
        login_ts = request.headers.get("Tailscale-User-Login", "").strip()
        if login_ts not in permitidos:
            g.quien = login_ts or "anónimo"
            return _prohibido()
    if request.blueprint == "api_agentes":
        # 0.11.0: un agente no tiene contraseña ni cookie, tiene su testigo (boveda/api_agentes.py). Hasta la 0.10.0 la API
        # respondía 403 con este acceso, que es el de Docker y el de un proxy: allí no podía entrar ninguno. Se mira la
        # vista a la que va la petición, no el principio de la ruta.
        g.quien, g.login_sesion = "agente", ""
        return None
    s = _ext("acceso").sesion(request.cookies.get(COOKIE))
    if s is not None:
        g.acceso = s
        g.quien, g.rol = s["usuario"], s["rol"]
        g.login_sesion = f"{s['usuario']}#{s['id']}"
        return None
    g.quien = ""
    g.login_sesion = ""
    if request.endpoint in LIBRES:
        return None
    if request.method == "GET" and not request.path.startswith("/api/"):
        return redirect(url_for("acceso.entrar"))
    return _prohibido()


def sesion_de_pagina() -> None:
    """Modo instalación: allí la web no abre sesiones de frase, pero las pantallas de acceso necesitan CSRF y un
    sitio donde atar los retos de passkey. Hace lo mismo que el before_request normal, y nada más."""
    from . import seguridad as S
    from .app import COOKIE as COOKIE_SID
    ses = _ext("sesiones") if g.get("acceso") else _ext("sesiones_anon")
    s = ses.obtener(request.cookies.get(COOKIE_SID))
    if s is not None and s.login != g.login_sesion:
        s = None
    g.cookie_nueva = s is None
    g.sesion = s or ses.nueva(g.login_sesion)
    if request.method == "POST" and (g.cookie_nueva or not S.csrf_valido(g.sesion, request.form.get("_csrf"))):
        abort(403)


def poner_cookie(resp, testigo: str):
    resp.set_cookie(COOKIE, testigo, httponly=True, samesite="Strict", secure=_cfg().cookie_segura, path="/",
                    max_age=_cfg().acceso_dias * 86400)
    return resp


def _origenes(usuario: str | None) -> list:
    """Cubos del límite. El de IP va primero (si choca, no gasta plaza del usuario) y solo cuando la IP dice algo:
    detrás de `tailscale serve` o de un proxy todo llega de loopback, y un cubo único dejaría a cualquiera
    bloquear la entrada de todos. El del usuario es el que protege cada cuenta."""
    ip = request.remote_addr or ""
    origenes = [] if ip in ("127.0.0.1", "::1", "") else [f"ip:{ip}"]
    if usuario is not None:
        origenes.append(f"usuario:{usuario}")
    return origenes


def _limitar(usuario: str | None) -> int:
    """Segundos de espera, o 0."""
    lim = _ext("limitador_acceso")
    for origen in _origenes(usuario):
        espera = lim.reservar(origen)
        if espera:
            return espera
    return 0


def _exito(usuario: str | None) -> None:
    for origen in _origenes(usuario):
        _ext("limitador_acceso").exito(origen)


def _usuario_auditable(usuario: str) -> str:
    """Lo escrito en «usuario» solo va a la auditoría si parece un usuario: alguien puede pegar ahí su contraseña."""
    return usuario if AC.NOMBRE.match(usuario or "") else "(no válido)"


def soltar_frases_huerfanas(usuario: str) -> None:
    """Tras cerrar sesiones de acceso: las sesiones de frase atadas a ellas se bloquean ya (la identidad descifrada
    no se queda en memoria hasta que caduque)."""
    vivas = _ext("acceso").ids_sesiones(usuario)
    for s in _ext("sesiones").todas():
        dueno, _, id_ = (s.login or "").partition("#")
        if dueno == usuario and id_ not in vivas:
            _ext("sesiones").eliminar(s.sid)


def _entrar_como(usuario: str, via: str, passkey: str | None = None) -> str:
    """Abre la sesión de acceso y suelta la sesión de la frase anterior (la de antes de entrar no vale)."""
    testigo = _ext("acceso").nueva_sesion(usuario, via, passkey)
    g.quien = usuario
    _auditar("acceso-entrada", via=via)
    return testigo


# ── Entrar y salir ────────────────────────────────────────────────────────────
@bp.get("/entrar")
def entrar():
    if g.get("acceso"):
        return redirect(url_for("inicio"))
    return _pagina_entrar()


def _pagina_entrar(fallo: str = "", codigo: int = 200, usuario: str = ""):
    hay = _ext("acceso").hay_usuarios()
    return render_template("acceso_entrar.html", fallo=fallo, usuario=usuario, hay_usuarios=hay,
                           passkeys=rp() is not None), codigo


@bp.post("/entrar")
def entrar_post():
    # Un solo nombre para contar intentos, comprobar y anotar. Antes se contaba lo escrito y se comprobaba lo escrito sin
    # sus espacios: rellenando el nombre, cada intento estrenaba cuenta y el límite no llegaba (auditoría 2026-12). Lo que
    # no puede ser un nombre comparte un cubo: nunca entraría.
    try:
        usuario = AC.validar_usuario(request.form.get("usuario") or "")
    except AC.ErrorAcceso:
        usuario = ""
    espera = _limitar(usuario)
    if espera:                                      # sin auditar: un aluvión limitado no llena el log
        return _pagina_entrar(f"Demasiados intentos. Vuelve a probar en {espera // 60 + 1} min.", 429, usuario)
    if not _ext("acceso").comprobar_contrasena(usuario, request.form.get("contrasena", "")):
        _auditar("acceso-fallo", usuario=_usuario_auditable(usuario))
        return _pagina_entrar("Usuario o contraseña incorrectos.", 403, usuario)
    _exito(usuario)
    testigo = _entrar_como(AC.validar_usuario(usuario), "clave")
    return poner_cookie(redirect(url_for("inicio")), testigo)


@bp.post("/salir")
def salir():
    from .app import _barrido_seguro
    if g.get("sesion") is not None:
        _barrido_seguro(todas=True)
        g.sesion.bloquear()
        _ext("sesiones").eliminar(g.sesion.sid)
    _ext("acceso").cerrar_sesion(request.cookies.get(COOKIE))
    _auditar("acceso-salida")
    resp = redirect(url_for("acceso.entrar"))
    resp.delete_cookie(COOKIE, path="/")
    return resp


# ── Enlace de un solo uso (primer acceso y recuperación) ─────────────────────
def _pagina_enlace(usuario: str, t: str, fallo: str = "", codigo: int = 200):
    return render_template("acceso_enlace.html", caducado=False, usuario=usuario, t=t, fallo=fallo, minimo=AC.MIN_CONTRASENA,
                           solo_frase=_ext("acceso").es_solo_frase(t), pide_frase=LL.hay_traspaso(_cfg().estado, usuario),
                           minimo_frase=LL.FRASE_MIN), codigo


def _enlace_caducado():
    return render_template("acceso_enlace.html", caducado=True), 404


@bp.get("/acceso/enlace")
def enlace():
    t = request.args.get("t", "")
    usuario = _ext("acceso").ver_enlace(t)
    return _enlace_caducado() if usuario is None else _pagina_enlace(usuario, t)


@bp.post("/acceso/enlace")
def enlace_post():
    """La contraseña y, si la invitación trae la llave de la bóveda, la frase de esta persona. El enlace se gasta al final: hasta
    entonces, un dato que no vale se corrige con el mismo."""
    t = request.form.get("t", "")
    almacen, estado = _ext("acceso"), _cfg().estado
    usuario = almacen.ver_enlace(t)
    if usuario is None:
        return _enlace_caducado()
    solo_frase = almacen.es_solo_frase(t)
    c1 = None if solo_frase else request.form.get("contrasena", "")
    fallo = ""
    if not solo_frase:
        try:
            AC.validar_contrasena(c1)
        except AC.ErrorAcceso as e:
            fallo = str(e)
        if c1 != request.form.get("repetida", ""):
            fallo = "Las dos contraseñas no coinciden."
    cifrado = None
    if not fallo and LL.hay_traspaso(estado, usuario):
        frase = request.form.get("frase", "")
        fallo = LL.validar_frase(frase, request.form.get("frase2", ""), c1 or "")
        if not fallo:
            claves = LL.abrir_traspaso(estado, usuario, t)
            if claves is None:
                return _enlace_caducado()
            try:
                cifrado = LL.cerrar_sobre(claves, frase)
            finally:
                S.borrar(claves)
    if fallo:
        return _pagina_enlace(usuario, t, fallo, 400)
    usuario = almacen.usar_enlace(t, c1)
    if usuario is None:
        return _enlace_caducado()
    if cifrado is not None:
        LL.guardar_sobre(estado, usuario, cifrado)
        g.quien = usuario
        _auditar("frase-propia")
    if solo_frase:
        return redirect(url_for("acceso.cuenta" if g.get("acceso") and g.acceso["usuario"] == usuario else "acceso.entrar"))
    testigo = _entrar_como(usuario, "enlace")
    # Instalando (producción sin la marca), lo siguiente es el asistente: se va directo (0.4.3, primera instalación
    # real: el usuario no sabía a dónde ir después de poner la contraseña).
    destino = "/instalar/" if _cfg().instalacion else url_for("acceso.cuenta")
    return poner_cookie(redirect(destino), testigo)


# ── Passkeys: entrar ─────────────────────────────────────────────────────────
@bp.post("/acceso/passkeys/opciones-entrada")
def passkey_opciones_entrada():
    r = rp()
    if r is None:
        abort(404)
    opciones, reto = PK.opciones_entrada(r)
    _ext("retos").guardar(g.sesion.sid, "entrada", reto)
    return Response(opciones, mimetype="application/json")


@bp.post("/acceso/passkeys/entrar")
def passkey_entrar():
    r = rp()
    if r is None:
        abort(404)
    espera = _limitar(None)
    if espera:
        return jsonify({"error": f"Demasiados intentos. Vuelve a probar en {espera // 60 + 1} min."}), 429
    reto = _ext("retos").tomar(g.sesion.sid, "entrada")
    respuesta = request.form.get("respuesta", "")
    try:
        if reto is None:
            raise PK.ErrorPasskey("sin reto")
        encontrada = _ext("acceso").passkey(PK.id_de_respuesta(respuesta))
        if encontrada is None:
            raise PK.ErrorPasskey("passkey desconocida")
        usuario, pk = encontrada
        contador = PK.verificar_entrada(r, respuesta, reto[0], pk["clave"], pk["contador"])
        if not _ext("acceso").passkey_usada(pk["id"], contador, pk["contador"]):
            raise PK.ErrorPasskey("contador ya usado (¿dos firmas a la vez o un clon?)")
    except PK.ErrorPasskey as e:
        _auditar("acceso-fallo", via="passkey", motivo=str(e)[:120])
        return jsonify({"error": "La passkey no vale para entrar aquí."}), 401   # siempre el mismo mensaje
    _exito(None)
    testigo = _entrar_como(usuario, "passkey", pk["id"])
    return poner_cookie(jsonify({"ir": url_for("inicio")}), testigo)


# ── Mi acceso (con sesión) ────────────────────────────────────────────────────
def _usuario() -> str:
    if not g.get("acceso"):
        abort(403)
    return g.acceso["usuario"]


@bp.get("/acceso")
def cuenta():
    usuario = _usuario()
    return render_template("acceso_cuenta.html", ficha=_ext("acceso").ficha(usuario), passkeys_ok=rp() is not None,
                           url_configurada=bool(_cfg().url), aviso=AVISOS.get(request.args.get("aviso", ""), ""),
                           minimo=AC.MIN_CONTRASENA, sesion_actual=g.acceso, RO=RO, minimo_frase=LL.FRASE_MIN,
                           frase_propia=LL.sobre(_cfg().estado, usuario) is not None)


AVISOS = {
    "actual-mal": "La contraseña actual no es correcta.",
    "limitado": "Demasiados intentos. Vuelve a probar en unos minutos.",
    "no-coinciden": "Las dos contraseñas nuevas no coinciden.",
    "no-vale": f"La contraseña nueva no vale: al menos {AC.MIN_CONTRASENA} caracteres y como mucho {AC.MAX_CONTRASENA}.",
    "cambiada": "Contraseña cambiada. Las demás sesiones se han cerrado.",
    "cerradas": "Las demás sesiones se han cerrado.",
    "frase-mal": "Esa no es tu frase actual.",
    "frase-no-vale": f"La frase nueva no vale: al menos {LL.FRASE_MIN} caracteres, las dos iguales.",
    "frase-cambiada": "Ya tienes frase nueva. La anterior no abre la bóveda con tu usuario.",
    "passkey-alta": "Passkey añadida.",
    "passkey-baja": "Passkey borrada; las sesiones que abrió se han cerrado.",
    "passkey-no-existe": "Esa passkey no existe.",
}


def _volver(codigo: str):
    """El aviso va por código: la página no enseña texto que venga de la URL."""
    return redirect(url_for("acceso.cuenta", aviso=codigo))


def _reautenticar(usuario: str) -> str:
    """Vuelve a pedir la contraseña actual (para cambiarla o añadir una passkey). -> código de fallo o ''."""
    if _limitar(usuario):
        return "limitado"
    if not _ext("acceso").comprobar_contrasena(usuario, request.form.get("actual", "")):
        _auditar("acceso-reautenticacion-fallo")
        return "actual-mal"
    _exito(usuario)
    return ""


@bp.post("/acceso/contrasena")
def contrasena():
    usuario = _usuario()
    fallo = _reautenticar(usuario)
    nueva, repetida = request.form.get("nueva", ""), request.form.get("repetida", "")
    if not fallo and nueva != repetida:
        fallo = "no-coinciden"
    if not fallo:
        try:
            _ext("acceso").poner_contrasena(usuario, nueva, salvo_sesion=request.cookies.get(COOKIE))
        except AC.ErrorAcceso:
            fallo = "no-vale"
    if fallo:
        return _volver(fallo)
    soltar_frases_huerfanas(usuario)
    _auditar("acceso-contrasena")
    return _volver("cambiada")


@bp.post("/acceso/sesiones/cerrar")
def cerrar_otras():
    usuario = _usuario()
    n = _ext("acceso").cerrar_sesiones(usuario, salvo=request.cookies.get(COOKIE))
    soltar_frases_huerfanas(usuario)
    _auditar("acceso-cerrar-sesiones", cerradas=n)
    return _volver("cerradas")


@bp.post("/acceso/passkeys/opciones-registro")
def passkey_opciones_registro():
    usuario = _usuario()
    r = rp()
    if r is None:
        return jsonify({"error": "Sin BOVEDA_URL no hay passkeys."}), 404
    fallo = _reautenticar(usuario)
    if fallo:
        return jsonify({"error": AVISOS[fallo]}), 429 if fallo == "limitado" else 403
    opciones, reto, manija = PK.opciones_registro(r, usuario, _ext("acceso").ids_passkeys(usuario))
    _ext("retos").guardar(g.sesion.sid, "registro", reto, usuario=f"{usuario}\n{manija}")
    return Response(opciones, mimetype="application/json")


@bp.post("/acceso/passkeys/registrar")
def passkey_registrar():
    usuario = _usuario()
    r = rp()
    if r is None:
        abort(404)
    reto = _ext("retos").tomar(g.sesion.sid, "registro")
    if reto is None or not reto[1] or reto[1].split("\n")[0] != usuario:
        return jsonify({"error": "El registro caducó. Vuelve a empezar."}), 409
    manija = reto[1].split("\n")[1]
    try:
        cred = PK.verificar_registro(r, request.form.get("respuesta", ""), reto[0])
        _ext("acceso").anadir_passkey(usuario, id_=cred["id"], clave=cred["clave"], contador=cred["contador"],
                                      nombre=request.form.get("nombre", ""), manija=manija)
    except (PK.ErrorPasskey, AC.ErrorAcceso) as e:
        return jsonify({"error": str(e)}), 400
    _auditar("acceso-passkey-alta")
    return jsonify({"ir": url_for("acceso.cuenta", aviso="passkey-alta")})


@bp.post("/acceso/passkeys/borrar")
def passkey_borrar():
    usuario = _usuario()
    if not _ext("acceso").borrar_passkey(usuario, request.form.get("id", "")):
        return _volver("passkey-no-existe")
    soltar_frases_huerfanas(usuario)
    _auditar("acceso-passkey-baja")
    return _volver("passkey-baja")


# ── La frase propia (0.13.0) ─────────────────────────────────────────────────
@bp.post("/acceso/frase")
def frase():
    """Cambia la frase con la que ESTA persona abre la bóveda. Pide la de ahora: con ella se abre la identidad y se cierra con la nueva."""
    from .app import comprobar_frase
    usuario = _usuario()
    nueva = request.form.get("nueva", "")
    if LL.validar_frase(nueva, request.form.get("repetida", "")):
        return _volver("frase-no-vale")
    claves, resp = comprobar_frase()
    if resp:
        return resp
    if claves is None:
        _auditar("frase-propia-fallo")
        return _volver("frase-mal")
    try:
        cifrado = LL.cerrar_sobre(claves, nueva)
    finally:
        S.borrar(claves)
    LL.guardar_sobre(_cfg().estado, usuario, cifrado)
    _auditar("frase-propia")
    return _volver("frase-cambiada")
