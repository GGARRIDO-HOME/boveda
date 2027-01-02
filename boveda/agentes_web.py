"""Pantallas del dueño para los testigos y las propuestas de los agentes (paso 6).

Todo va por la sesión desbloqueada y el CSRF de la web. Un agente no llega aquí.
Flujo de una propuesta: pendiente -> aprobada (el dueño aprueba el HASH que ve, y
la aprobación fija la huella del estado de la bóveda) -> ensayo -> confirmar ->
aplicar. Si el hash o el estado cambian antes de ensayar, vuelve a pendiente.
"""
import datetime
import hashlib
import hmac
import pathlib
import re

from flask import Blueprint, Response, abort, g, redirect, render_template, request, url_for

from . import agentes as AG
from . import app as A
from . import ayudas as AY
from . import canal_lan as CLAN
from . import mapa_texto as MT
from . import redes as R
from . import seguridad as S
from . import valor_enviado as VE

bp = Blueprint("agentes_web", __name__)
SIN_MISTERIO = re.compile(r"(?i)true|false|yes|no|on|off|[0-9.]{1,12}")      # un valor así no es una clave, se llame como se llame
ETIQUETAS = {"programa": "Programa", "asignacion": "Asignación", "destino": "Destino", "rotacion": "Rotación",
             "alta": "Alta de un secreto", "ajuste": "Ajustes"}
FORMAS = {"env_key": "la variable {clave} de {fichero}", "entrecomillado": "el valor entre comillas de {clave} en {fichero}",
          "fichero": "el fichero {fichero} entero", "fichero_b64": "el fichero {fichero} entero, en base64"}


def _de_donde(o: dict) -> str:
    return FORMAS[o["tipo"]].format(clave=o.get("clave", ""), fichero=o["fichero"]) + f" (CT {o['ct']})"


def _pide_valor(p: dict) -> bool:
    """¿El valor lo pone el dueño en la página? Una asignación con secreto nuevo, o un alta sin origen."""
    d = p["datos"] or {}
    return bool(d.get("nuevo")) or (p["tipo"] == "alta" and "origen" not in d)


# ── El valor que manda quien propone (0.14.0, boveda/valor_enviado.py) ───────
def _del_secreto(p: dict) -> str:
    """El nombre del secreto de una propuesta que lleva valor."""
    d = p["datos"]
    return str(d.get("nombre") or d.get("secreto") or (d.get("nuevo") or {}).get("nombre") or "")


def abrir_valor(p: dict) -> bytearray:
    """El valor que venía en la propuesta, con la identidad de la sesión de quien la revisa."""
    if not p.get("sobre"):
        raise A.Conflicto("Esta propuesta ya no lleva ningún valor. Vuelve a abrirla.")
    valor = VE.abrir(p["sobre"], g.sesion.clave())
    if valor is None:
        raise A.Conflicto("El valor que mandó no se puede abrir: la clave de la bóveda cambió después. Pídele que lo mande otra vez, o pon tú "
                          "el valor.")
    g.sesion.recordar(valor)
    return valor


def nota_del_valor(p: dict, valor) -> str:
    """Lo que necesita saber quien aprueba, sin el valor. Que ya esté guardado solo se le dice a él: a quien lo mandó le serviría para adivinar."""
    ya = sorted(str(n).lower() for n in A.coincidencias_con_vault(bytes(valor).decode(errors="replace")))
    return f"El valor es el que mandó «{p['testigo']['nombre']}»: {VE.describir(valor)}." + (
        f" Ojo: ese valor ya está guardado en {', '.join(ya)}." if ya else "")


def para_rotar(nombre: str, pid: str) -> dict | None:
    """La propuesta aprobada de cambiar ese secreto que trae el valor nuevo, o None."""
    p = _almacen().propuesta(pid) if pid else None
    if p is None or p["tipo"] != "rotacion" or p["estado"] != "aprobada" or p.get("retenida") or not p.get("sobre") \
            or p["datos"].get("secreto") != nombre:
        return None
    return p


def valor_para_rotar(nombre: str, pid: str) -> tuple:
    """-> (propuesta, valor) para la rotación. Mira otra vez que siga aprobada y que quien la mandó siga estando."""
    p = para_rotar(nombre, pid)
    if p is None:
        raise A.Conflicto("Esa propuesta ya no está aprobada para este secreto. Vuelve a abrirla.")
    _exigir_testigo_vigente(p)
    return p, abrir_valor(p)


def rotada(pid: str) -> None:
    """El valor que traía ya es el del secreto: la propuesta está hecha (y su sobre se borra)."""
    _almacen().actualizar_propuesta(pid, estado="aplicada", aplicada={
        "por": g.quien, "cuando": _almacen().ahora_iso(), "via": "rotación con el valor que traía"})


@bp.errorhandler(AG.Prohibido)
def _prohibido(_e):
    return A.error("Esa máquina está fuera del alcance de los agentes: la propuesta no se aplica.", 403)


@bp.errorhandler(AG.SinConfiguracion)
def _sin_configuracion(_e):
    return A.error(AG.MENSAJE_SIN_CONFIGURACION, 503)


@bp.errorhandler(AG.SinTopologia)
def _sin_topologia(_e):
    return A.error("no se puede leer la topología de boveda.yaml: sin ella no se sabe en qué nodo vive cada guest "
                   "y la lista de agentes tiene nodos", 503)


def _prohibido_aqui(ct: int, desp: dict, p: dict) -> bool:
    """La lista fija y la topología vienen de la configuración de la bóveda, la que tiene el proceso ahora mismo. Para lo que propone
    una persona no hay máquinas vetadas (AG.PERSONA)."""
    if AG.es_persona(p):
        return False
    fijos = A.cfg().agentes_prohibidos
    if fijos is None:
        raise AG.SinConfiguracion()
    return AG.ct_prohibido(ct, desp, fijos, AG.topologia_de(A.cfg().datos))


def _exigir_testigo_vigente(p: dict) -> None:
    """Un testigo revocado no tiene propuestas que aprobar ni ensayar (al revocarlo, quedan rechazadas). Una persona, mientras esté."""
    if AG.es_persona(p):
        if A.cfg().acceso != "clave" or A.ext("acceso").ficha(p["testigo"]["id"][len(AG.DE_PERSONA):]) is None:
            raise A.Conflicto("La persona que la propuso ya no está en la bóveda: recházala.")
        return
    if not _almacen().testigo_activo(p["testigo"]["id"]):
        raise A.Conflicto("El testigo que la propuso está revocado o en cuarentena: la propuesta no se aprueba ni se ensaya.")


def _almacen() -> AG.Almacen:
    return A.ext("agentes")


def _motor():
    return A.motor()


def _propuesta(pid: str) -> dict:
    p = _almacen().propuesta(pid)
    if p is None:
        abort(404)
    return p


def _hoy() -> str:
    return datetime.date.today().isoformat()


# ── Testigos ─────────────────────────────────────────────────────────────────
@bp.get("/agentes")
@A.requiere_desbloqueo
def agentes_lista():
    """0.18.0: están en Miembros."""
    return redirect(url_for("vistas_web.miembros", ver="agentes"))


@bp.post("/agentes/testigos")
@A.requiere_desbloqueo
def testigo_crear():
    t, token = _almacen().crear_testigo(str(request.form.get("nombre", "")).strip(),
                                        str(request.form.get("alcance", "")))
    A.auditar("testigo-crear", testigo=t["id"], nombre=t["nombre"], alcance=t["alcance"])
    # El valor se enseña UNA vez, en esta respuesta. No se guarda en ningún sitio en claro.
    return render_template("testigo_nuevo.html", t=t, token=token)


@bp.post("/agentes/testigos/<tid>/revocar")
@A.requiere_desbloqueo
def testigo_revocar(tid):
    try:
        t = _almacen().revocar_testigo(tid)
    except AG.NoEncontrado:
        abort(404)
    A.auditar("testigo-revocar", testigo=t["id"], nombre=t["nombre"])
    return redirect(url_for("vistas_web.miembros", ver="agentes"))


# ── Conectar un agente (0.11.0) ──────────────────────────────────────────────
def _canal() -> CLAN.Gestor:
    return A.ext("canal_lan")


def _por_la_web() -> str:
    """La dirección de la web, si un agente puede entrar por ella solo con su token: https, con acceso por contraseña y sin
    exigir un login de Tailscale (un agente no tiene ni contraseña ni login)."""
    c = A.cfg()
    return c.url if c.url.startswith("https://") and c.acceso == "clave" and not c.logins else ""


# 0.12.0: el programa que usa el agente (un servidor MCP por stdio). Se ejecuta en SU máquina: aquí solo se ofrece el fichero, el
# mismo que va en esta versión. No se importa: lo vigila tests/test_0120_mcp.py.
CLIENTE = pathlib.Path(__file__).parent / "cliente" / "boveda_mcp.py"
EN_GITHUB = re.compile(r"https://github\.com/([A-Za-z0-9._-]+/[A-Za-z0-9._-]+?)(?:\.git)?/?")


@bp.get("/agentes/cliente")
def cliente():
    return Response(CLIENTE.read_bytes(), mimetype="text/x-python",
                    headers={"Content-Disposition": "attachment; filename=boveda-mcp.py", "Cache-Control": "no-store"})


def _cliente() -> dict:
    """De dónde lo baja la máquina del agente: la etiqueta firmada de ESTA versión en GitHub, y la huella que tiene que salir. La
    huella es la del fichero de aquí: si lo de allí no es lo mismo, no cuadra."""
    m = EN_GITHUB.fullmatch(A.cfg().origen_repo or "") if re.fullmatch(r"\d+\.\d+\.\d+", A.VERSION) else None
    url = f"https://raw.githubusercontent.com/{m[1]}/v{A.VERSION}/boveda/cliente/boveda_mcp.py" if m else ""
    return {"huella": hashlib.sha256(CLIENTE.read_bytes()).hexdigest(), "url": url}


@bp.get("/agentes/conectar")
@A.requiere_desbloqueo
def conectar():
    canal = _canal().estado()
    fuera = [{"ip": x["ip"], "cuando": AG._ahora_iso(x["cuando"])} for x in canal["fuera"]]
    return render_template("agente_conectar.html", canal=canal, fuera=fuera, web=_por_la_web(), puerto=R.PUERTO,
                           ips=[] if canal["querido"] or not canal["posible"] else CLAN.ips_de_esta_maquina(),
                           codigos=_almacen().codigos(), cliente=_cliente())


@bp.post("/agentes/canal/abrir")
@A.requiere_desbloqueo
def canal_abrir():
    ip, puerto = (str(request.form.get(k, "")).strip() for k in ("ip", "puerto"))
    e = _canal().abrir(R.con_puerto(ip.strip("[]"), puerto or R.PUERTO))
    A.auditar("canal-lan-abrir", escucha=e["direccion"])
    return redirect(url_for("agentes_web.conectar"))


@bp.post("/agentes/canal/cerrar")
@A.requiere_desbloqueo
def canal_cerrar():
    _canal().cerrar()
    A.auditar("canal-lan-cerrar")
    return redirect(url_for("agentes_web.conectar"))


@bp.post("/agentes/conectar")
@A.requiere_desbloqueo
def codigo_crear():
    nombre, alcance, via = (str(request.form.get(k, "")).strip() for k in ("nombre", "alcance", "via"))
    if via == "web":
        url, huella, desde = _por_la_web(), "", []
        if not url:
            raise S.EntradaInvalida("Por la dirección de la web no puede entrar un agente en esta instalación.")
    else:
        canal = _canal().estado()
        if not canal["abierto"]:
            raise A.Conflicto("El canal de la red local no está abierto: ábrelo antes de dar un código.")
        url, huella = "https://" + canal["direccion"], canal["huella"]
        desde = R.validar_origenes(request.form.get("desde", ""))
    x, texto = _almacen().crear_codigo(nombre, alcance, desde, url, huella)
    A.auditar("agente-codigo", nombre=x["nombre"], alcance=x["alcance"], maquina=", ".join(desde) or "la dirección de la web")
    return render_template("agente_codigo.html", x=x, codigo=texto, url=url, segundos=AG.VIDA_CODIGO_S)


@bp.post("/agentes/codigos/<cid>/anular")
@A.requiere_desbloqueo
def codigo_anular(cid):
    try:
        x = _almacen().anular_codigo(cid)
    except AG.NoEncontrado:
        abort(404)
    A.auditar("agente-codigo-anular", nombre=x["nombre"])
    return redirect(url_for("agentes_web.conectar"))


def resumen(p: dict) -> str:
    """Una propuesta en una línea, con nombres. Un campo retenido sale como nota, nunca lo que llevaba."""
    d = _nota(p["datos"] or {})
    texto = {"alta": lambda: f"guardar el secreto «{d['nombre']}»",
             "programa": lambda: f"añadir el servicio «{d['servicio']}» (CT {d['ct']})",
             "asignacion": lambda: f"dar {d['variable']} a «{d['programa']}»",
             "destino": lambda: f"escribir «{d['secreto']}» en otro fichero de «{d['programa']}»",
             "ajuste": lambda: f"cambiar {d['ajustes'][0]['variable'] if len(d['ajustes']) == 1 else str(len(d['ajustes'])) + ' ajustes'} de «{d['programa']}»",
             "rotacion": lambda: f"rotar «{d['secreto']}»"}.get(p["tipo"])
    try:
        return texto()[:200]
    except (KeyError, TypeError):
        return ETIQUETAS.get(p["tipo"], "un cambio").lower()


# ── Propuestas: lista y detalle ──────────────────────────────────────────────
def _nota(v):
    """Un valor retenido (marcador) se enseña como nota; el resto, tal cual."""
    if isinstance(v, str):
        return "«retenido: valor del vault»" if AG.es_marcador(v) else v
    if isinstance(v, dict):
        return {k: _nota(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_nota(x) for x in v]
    return v


def _legible(p: dict) -> list:
    """Pares (etiqueta, valor) con NOMBRES, para que el dueño vea lo que aprueba. Un marcador se enseña como nota."""
    d, filas = {k: (_nota(v) if isinstance(v, (str, dict, list)) else v) for k, v in p["datos"].items()}, []
    for k, v in d.items():
        if k == "destino":
            filas += [(f"destino · {kk}", vv) for kk, vv in v.items() if kk != "servicio"]
        elif k == "nuevo":
            filas += [("secreto nuevo · nombre", v["nombre"]), ("secreto nuevo · modo", v["modo"])]
        elif k == "origen" and isinstance(v, dict):
            filas.append(("de dónde sale el valor", _de_donde(v)))
        elif k == "modo" and p["tipo"] == "alta":
            filas.append(("cómo se cambia", AY.NOMBRE_MODO.get(v, v)))
        elif k == "variables":
            filas.append(("variables", ", ".join(v) or "—"))
        elif k == "ajustes":
            continue                                    # van en su tabla, con el valor de ahora al lado (`_ajustes`)
        else:
            filas.append((k, v))
    if p.get("sobre"):
        filas.append(("de dónde sale el valor", f"lo manda «{p['testigo']['nombre']}», cifrado"))
    elif p["tipo"] == "alta" and "origen" not in d:
        filas.append(("de dónde sale el valor", "lo pones tú al aceptarla"))
    return filas


def _ajustes(p: dict) -> list:
    """0.19.0: cada ajuste que propone, con el valor que tiene ahora la bóveda. Uno que coincide con un secreto no se enseña."""
    if p["tipo"] != "ajuste":
        return []
    tpl = _motor().plantilla(p["datos"]["programa"]) or ""
    ahora = {v["var"]: v["valor"] for v in MT.valores_plantilla(tpl)}
    return [{"var": _nota(x["variable"]), "valor": _nota(x["valor"]), "nueva": x["variable"] not in ahora,
             "ahora": A._mostrar_valor(ahora.get(x["variable"])), "igual": ahora.get(x["variable"]) == x["valor"],
             "ojo": x["variable"] not in ahora and S.parece_secreto(x["variable"]) and not SIN_MISTERIO.fullmatch(x["valor"])}
            for x in p["datos"]["ajustes"]]


@bp.get("/propuestas")
@A.requiere_desbloqueo
def propuestas_lista():
    orden = {"pendiente": 0, "aprobada": 1, "aplicada": 2, "rechazada": 3, "retirada": 4}
    ps = sorted(_almacen().propuestas(), key=lambda p: (orden.get(p["estado"], 9), p["creada"]))
    return render_template("propuestas.html", propuestas=ps, etiquetas=ETIQUETAS)


@bp.get("/propuestas/<pid>")
@A.requiere_desbloqueo
def propuesta_ver(pid):
    p = _propuesta(pid)
    return render_template("propuesta.html", p=p, etiqueta=ETIQUETAS.get(p["tipo"], p["tipo"]),
                           filas=_legible(p), alfabetos=sorted(S.ALFABETOS), modos=S.MODOS,
                           campos=AG.campos_retenidos(p["datos"], p["motivo"]), motivo=_nota(p["motivo"]),
                           ajustes=_ajustes(p), nuevo=_pide_valor(p), enviado=p["testigo"]["nombre"] if p.get("sobre") else "")


@bp.get("/propuestas/<pid>/valor")
@A.requiere_desbloqueo
def propuesta_valor(pid):
    """0.14.0: ver el valor que manda quien propone, antes de decidir. Como en la ficha de un secreto: la frase otra vez, y queda apuntado."""
    p = _propuesta(pid)
    if not p.get("sobre"):
        abort(404)
    return render_template("revelar.html", s={"nombre": _del_secreto(p)}, volver="", accion=url_for("agentes_web.propuesta_valor_post", pid=pid))


@bp.post("/propuestas/<pid>/valor")
@A.requiere_desbloqueo
def propuesta_valor_post(pid):
    p = _propuesta(pid)
    nombre = _del_secreto(p)
    ident, resp = A.comprobar_frase()
    if resp:
        return resp
    if ident is None:
        A.auditar("revelar-fallido", secreto=nombre, propuesta=pid)
        return A.error("Frase incorrecta.", 403)
    S.borrar(ident)
    valor = abrir_valor(p)
    A.auditar("revelar", secreto=nombre, propuesta=pid)
    try:
        return render_template("revelado.html", s={"nombre": nombre}, valor=bytes(valor).decode(errors="replace"), volver="",
                               otra_vez=url_for("agentes_web.propuesta_valor", pid=pid), sigue=url_for("agentes_web.propuesta_ver", pid=pid))
    finally:
        S.borrar(valor)


@bp.post("/propuestas/<pid>/aprobar")
@A.requiere_desbloqueo
def propuesta_aprobar(pid):
    p = _propuesta(pid)
    if p.get("retenida"):
        raise A.Conflicto("Propuesta retenida: lleva un valor del vault en campos que el agente no debía enviar. "
                          "No se aprueba: recházala.")
    if p["estado"] != "pendiente":
        raise A.Conflicto("La propuesta ya no está pendiente.")
    _exigir_testigo_vigente(p)
    if not hmac.compare_digest(str(request.form.get("hash", "")), p["hash"]):
        raise A.Conflicto("La propuesta cambió desde que la leíste. Vuelve a leerla y a aprobarla.")
    _almacen().actualizar_propuesta(pid, estado="aprobada", aprobada={
        "hash": p["hash"], "huella_estado": _motor().huella_estado(), "por": g.quien,
        "cuando": _almacen().ahora_iso()})
    A.auditar("propuesta-aprobar", propuesta=pid, tipo=p["tipo"])
    if request.form.get("seguir") == "1" and p["tipo"] != "rotacion":
        return propuesta_ensayo(pid)            # 0.10.0: aprobar y ver qué cambia, de una vez. Confirmar sigue aparte.
    return redirect(url_for("agentes_web.propuesta_ver", pid=pid))


@bp.post("/propuestas/<pid>/rechazar")
@A.requiere_desbloqueo
def propuesta_rechazar(pid):
    p = _propuesta(pid)
    if p["estado"] not in AG.ABIERTAS:
        raise A.Conflicto("Esa propuesta ya no admite cambios.")
    _almacen().actualizar_propuesta(pid, estado="rechazada")
    A.auditar("propuesta-rechazar", propuesta=pid, tipo=p["tipo"])
    return redirect(url_for("agentes_web.propuesta_ver", pid=pid))


@bp.post("/propuestas/<pid>/cerrar")
@A.requiere_desbloqueo
def propuesta_cerrar_rotacion(pid):
    """Una rotación se hace en su pantalla (la de siempre). Aquí solo se marca hecha."""
    p = _propuesta(pid)
    if p["tipo"] != "rotacion" or p["estado"] != "aprobada":
        raise A.Conflicto("Solo se cierra una rotación aprobada.")
    _almacen().actualizar_propuesta(pid, estado="aplicada", aplicada={
        "por": g.quien, "cuando": _almacen().ahora_iso(), "via": "pantalla de rotación"})
    A.auditar("propuesta-cerrar", propuesta=pid, tipo=p["tipo"])
    return redirect(url_for("agentes_web.propuesta_ver", pid=pid))


# ── Ensayo y aplicar ─────────────────────────────────────────────────────────
def _exigir_aprobacion_vigente(p: dict) -> None:
    ap = p.get("aprobada") or {}
    if not hmac.compare_digest(str(ap.get("hash", "")), p["hash"]) \
            or ap.get("huella_estado") != _motor().huella_estado():
        _almacen().actualizar_propuesta(p["id"], estado="pendiente", aprobada=None)
        A.auditar("propuesta-recaida", propuesta=p["id"])
        raise A.Conflicto("Cambió el estado de la bóveda desde la aprobación: vuelve a leer la propuesta y a aprobarla.")


def _exigir_ct_vigente(ct_guardado, ct_actual, desp: dict, p: dict) -> None:
    """El CT que se guardó al proponer tiene que ser el del programa AHORA, y no estar prohibido."""
    if str(ct_guardado) != str(ct_actual):
        raise A.Conflicto("El CT del programa ha cambiado desde la propuesta: hay que volver a proponerla.")
    if _prohibido_aqui(ct_actual, desp, p):
        raise AG.Prohibido()


def _plan_de(p: dict, mapa: dict):
    """-> (plan, cambios, diff, ensayo del destino | None). Solo lectura."""
    d, tipo, m = p["datos"], p["tipo"], _motor()
    desp = A.despliegues(mapa)
    antes = m.mapa_texto()
    if tipo == "programa":
        svc, ct = d["servicio"], d["ct"]
        if svc in desp:
            raise A.Conflicto("Ya existe un programa con ese nombre.")
        if _prohibido_aqui(ct, desp, p):
            raise AG.Prohibido()
        if m.plantilla(svc) is not None:
            raise A.Conflicto(f"Ya hay una plantilla services/{svc}/.env.template.")
        entrada = {"ct": ct, "env": d["ruta"], **({"unidad": d["unidad"]} if d.get("unidad") else {}),
                   **({"mundo": "desarrollo"} if d["mundo"] == "desarrollo" else {})}
        despues = MT.anadir_despliegue(antes, svc, entrada)
        cambios = [f"Se crea el programa «{svc}» en el CT {ct}, con el .env en {d['ruta']}.",
                   f"Plantilla nueva con {len(d['variables'])} variable(s) sin valor: "
                   f"{', '.join(d['variables']) or 'ninguna'}."]
        plan = {"tipo": tipo, "svc": svc, "ct": ct, "entrada": entrada, "variables": d["variables"]}
        return plan, cambios, A._diff(antes, despues), None
    if tipo == "asignacion":
        svc, var = d["programa"], d["variable"]
        ct = desp[svc]["ct"]
        if _prohibido_aqui(ct, desp, p):
            raise AG.Prohibido()
        destino = {"ct": ct, "servicio": svc, "var": var}
        if "secreto" in d:
            nombre = d["secreto"]
            if MT.seccion_de(mapa, nombre) != "services":
                raise A.Conflicto(f"«{nombre}» ya no es un secreto de services.")
            despues = MT.anadir_destino(antes, nombre, destino)
            cambios = [f"«{nombre}» se asigna a {var} de «{svc}» (CT {ct}).",
                       f"La plantilla pasa a leer ${{SECRET:{nombre}}}."]
            plan = {"tipo": tipo, "svc": svc, "ct": ct, "var": var, "secreto": nombre, "destino": destino}
        else:
            n = d["nuevo"]
            if MT.seccion_de(mapa, n["nombre"]):
                raise A.Conflicto(f"Ya existe un secreto llamado «{n['nombre']}».")
            entrada = {"rotacion": n["modo"], "creado": _hoy(), "destinos": [destino]}
            despues = MT.anadir_entrada(antes, "services", n["nombre"], entrada)
            cambios = [f"Se crea el secreto «{n['nombre']}» (modo {n['modo']}).",
                       f"Se asigna a {var} de «{svc}» (CT {ct}); la plantilla pasa a leer ${{SECRET:{n['nombre']}}}."]
            plan = {"tipo": tipo, "svc": svc, "ct": ct, "var": var, "nuevo": dict(n), "destino": destino,
                    "secreto": n["nombre"]}
        return plan, cambios, A._diff(antes, despues), None
    if tipo == "destino":
        svc, nombre, destino = d["programa"], d["secreto"], d["destino"]
        ct = desp[svc]["ct"]
        _exigir_ct_vigente(destino["ct"], ct, desp, p)
        if MT.seccion_de(mapa, nombre) is None:
            raise A.Conflicto(f"«{nombre}» ya no está en el registro.")
        despues = MT.anadir_destino(antes, nombre, destino)
        _, info = m.ensayar_destino(destino)
        cambios = [f"«{nombre}» escribirá en {destino['formato']} {destino['fichero']} (CT {ct})"
                   + (f", clave {destino['clave']}" if destino.get("clave") else "") + "."]
        plan = {"tipo": tipo, "svc": svc, "ct": ct, "secreto": nombre, "destino": destino}
        return plan, cambios, A._diff(antes, despues), info
    if tipo == "ajuste":
        svc = d["programa"]
        ct = (desp.get(svc) or {}).get("ct")
        tpl = m.plantilla(svc) if ct is not None else None
        if tpl is None:
            raise A.Conflicto(f"«{svc}» ya no está en la bóveda, o no tiene plantilla.")
        if _prohibido_aqui(ct, desp, p):
            raise AG.Prohibido()
        secretas = {v["var"] for v in MT.variables_plantilla(tpl) if v["secretos"]}
        ahora = {v["var"]: v["valor"] for v in MT.valores_plantilla(tpl)}
        ajustes = [(x["variable"], A.valor_de_configuracion(x["valor"])) for x in d["ajustes"]]
        if secretas & {v for v, _ in ajustes}:
            raise A.Conflicto("Una de esas variables la rellena ahora un secreto: esta propuesta ya no vale.")
        cambian = [(v, x) for v, x in ajustes if ahora.get(v) != x]
        if not cambian:
            raise A.Conflicto("La bóveda ya tiene esos valores: no hay nada que cambiar. Recházala.")
        cambios = [f"{v}: {A._mostrar_valor(ahora[v]) if v in ahora else '(nueva)'} → {x}" for v, x in cambian]
        plan = {"tipo": tipo, "svc": svc, "ct": ct, "ajustes": [list(x) for x in cambian]}
        return plan, cambios, A._diff(tpl, _con_ajustes(tpl, cambian), plantilla=True), None
    if tipo == "alta":
        return _plan_alta(p, mapa, antes, desp)
    raise S.EntradaInvalida("Esta propuesta no tiene ensayo.")


def _con_ajustes(tpl: str, ajustes: list) -> str:
    for var, valor in ajustes:
        tpl = MT.fijar_linea_plantilla(tpl, var, f"{var}={valor}")
    return tpl


NO_LEIDO = {"NOACCESIBLE": "no existe o no se puede leer", "NOENCONTRADO": "esa clave no está en el fichero"}


def _con_ese_valor(huella: str) -> list:
    """Los secretos que ya guardan el valor de esa huella: dar de alta lo mismo con otro nombre casi nunca se quiere."""
    h = _motor().huellas() or {}
    nombres = {str(n).lower() for n, d in (h.get("secretos") or {}).items()
               if isinstance(d, dict) and d.get("huella") == huella}
    entero = (h.get("agujas") or {}).get(huella)
    return sorted(nombres | ({str(entero).lower()} if entero else set()))


def _plan_alta(p: dict, mapa: dict, antes: str, desp: dict):
    """El alta de un secreto. Con `origen`, la bóveda lee el valor ahora (solo su huella) y al aplicar guarda ESE: si
    cambia entre medias, la captura no cuadra y no se guarda nada."""
    d = p["datos"]
    nombre, o = d["nombre"], d.get("origen")
    if MT.seccion_de(mapa, nombre):
        raise A.Conflicto(f"Ya existe un secreto llamado «{nombre}».")
    A._nombre_libre(nombre, mapa)
    extra = {k: d[k] for k in ("nota", "panel") if d.get(k)}
    entrada = {"rotacion": d["modo"], "creado": _hoy(), **extra}
    cambios = [f"Se crea el secreto «{nombre}». {AY.NOMBRE_MODO_CORTO.get(d['modo'], d['modo'])}."]
    if o:
        if _prohibido_aqui(o["ct"], desp, p):
            raise AG.Prohibido()
        _, info = _motor().huella_captura(o["ct"], o["fichero"], o.get("clave", ""), "services", o["tipo"])
        if not info["ok"]:
            motivo = NO_LEIDO.get(info["motivo"], info["motivo"])
            raise A.Conflicto(f"No se pudo leer {_de_donde(o)}: {motivo}. No se guarda nada. Si la carpeta no está entre las "
                              "permitidas del nodo, añádela en su consola o da el secreto de alta a mano.")
        clave = (o["clave"],) if o.get("clave") else ()
        entrada["origen"] = {"ct": o["ct"], "fichero_real": o["fichero"], "clave": o.get("clave") or "-",
                             "huella": info["huella"]}
        entrada["captura"] = [str(o["ct"]), o["tipo"], o["fichero"], *clave, "services"]
        cambios.append(f"El valor lo lee la bóveda, y ya lo ha encontrado: {_de_donde(o)}. No pasa por el agente ni por esta "
                       "página.")
        if o["tipo"] == "fichero_b64":
            cambios.append("Se guarda en base64: para recuperarlo, copia el valor y pásalo por «base64 -d».")
        repetidos = _con_ese_valor(info["huella"])
        if repetidos:
            cambios.append(f"Ojo: ese mismo valor ya está guardado en {', '.join(repetidos)}.")
        cambios.append("En la máquina no se escribe nada.")
    entrada["destinos"] = []
    despues = MT.anadir_entrada(antes, "services", nombre, entrada)
    plan = {"tipo": "alta", "svc": None, "secreto": nombre, "entrada": entrada, "ct": o["ct"] if o else None,
            "pide_valor": not o}
    return plan, cambios, A._diff(antes, despues), None


@bp.post("/propuestas/<pid>/ensayo")
@A.requiere_desbloqueo
@A.escritura()
def propuesta_ensayo(pid):
    p = _propuesta(pid)
    if p["estado"] != "aprobada":
        raise A.Conflicto("Hay que aprobarla antes de ensayarla.")
    _exigir_testigo_vigente(p)
    _exigir_aprobacion_vigente(p)
    mapa = _motor().mapa()
    plan, cambios, diff, info = _plan_de(p, mapa)
    valor = None
    if plan.get("nuevo") or plan.get("pide_valor"):
        if request.form.get("origen") == "enviado":
            valor = abrir_valor(p)
            plan["lo_mando"] = p["testigo"]["nombre"]
            cambios.append(nota_del_valor(p, valor))
        else:
            valor = A.leer_valor(seccion="services")
            g.sesion.recordar(valor)
            cambios.append("El valor es el que has puesto tú.")
    if info is not None and not info.get("ok"):
        S.borrar(valor)
        pagina = render_template("programa_confirmar.html", svc=plan["svc"], titulo=f"Propuesta {pid}",
                                 cambios=cambios, diff=diff, peligro=False, ensayo=info, pendiente=None,
                                 bloqueo="El ensayo no deja escribir: la propuesta no se puede aplicar tal cual.",
                                 aplicar_url="", volver_url=url_for("agentes_web.propuesta_ver", pid=pid))
        return pagina, 400
    try:
        pend = A.nuevo_pendiente("propuesta", {"propuesta": pid, "hash": p["hash"], "plan": plan,
                                               "cambios": cambios}, valor=valor)
    except Exception:
        S.borrar(valor)
        raise
    A.auditar("propuesta-ensayo", propuesta=pid, tipo=p["tipo"])
    return render_template("programa_confirmar.html", svc=plan["svc"], titulo=f"Propuesta {pid}",
                           cambios=cambios, diff=diff, peligro=False, ensayo=info, pendiente=pend.id,
                           aplicar_url=url_for("agentes_web.propuesta_aplicar", pid=pid),
                           volver_url=url_for("agentes_web.propuesta_ver", pid=pid))


def _aplicar_alta(plan: dict, valor, avisos: list) -> None:
    m, nombre = _motor(), plan["secreto"]
    m.editar_mapa(lambda t: MT.anadir_entrada(t, "services", nombre, plan["entrada"]))
    try:
        r = m.poner(nombre, "services", valor, g.sesion.clave()) if plan["pide_valor"] \
            else m.capturar(plan["ct"], g.sesion.clave(), [nombre])
        if not r.ok or "No se escribe nada" in r.texto:
            raise A.Conflicto("No se guardó nada; el mapa queda como estaba. Si dice «HUELLA≠», el valor cambió en la máquina "
                              f"desde que lo viste: vuelve a revisar la propuesta. {r.texto[-300:]}")
    except Exception:
        m.editar_mapa(lambda t: MT.quitar_entrada(t, "services", nombre))
        raise
    aviso = A.regenerar_huellas()
    if aviso:
        avisos.append(aviso)


def _aplicar(plan: dict, valor, avisos: list) -> None:
    if plan["tipo"] == "alta":
        return _aplicar_alta(plan, valor, avisos)
    m = _motor()
    antes = m.mapa_texto()
    svc = plan["svc"]
    if plan["tipo"] == "programa":
        m.editar_mapa(lambda t: MT.anadir_despliegue(t, svc, plan["entrada"]))
        try:
            m.editar_plantilla(svc, lambda t: MT.plantilla_nueva(svc, plan["variables"]), crear=True)
        except Exception:
            m.editar_mapa(lambda t: antes)
            raise
        return
    if plan["tipo"] == "asignacion":
        nombre, var = plan["secreto"], plan["var"]
        if "nuevo" in plan:
            entrada = {"rotacion": plan["nuevo"]["modo"], "creado": _hoy(), "destinos": [plan["destino"]]}
            m.editar_mapa(lambda t: MT.anadir_entrada(t, "services", nombre, entrada))
            r = m.poner(nombre, "services", valor, g.sesion.clave())
            if not r.ok:
                m.editar_mapa(lambda t: MT.quitar_entrada(t, "services", nombre))
                raise A.Conflicto(f"No se pudo guardar en el vault; el mapa queda como estaba. {r.texto[:300]}")
            aviso = A.regenerar_huellas()
            if aviso:
                avisos.append(aviso)
        else:
            m.editar_mapa(lambda t: MT.anadir_destino(t, nombre, plan["destino"]))
        try:
            m.editar_plantilla(svc, lambda t: MT.fijar_linea_plantilla(t, var, f"{var}=${{SECRET:{nombre}}}"),
                               crear=True)
        except Exception:
            if "nuevo" not in plan:
                m.editar_mapa(lambda t: antes)
            raise
        return
    if plan["tipo"] == "destino":
        m.editar_mapa(lambda t: MT.anadir_destino(t, plan["secreto"], plan["destino"]))
        return
    if plan["tipo"] == "ajuste":
        m.editar_plantilla(svc, lambda t: _con_ajustes(t, plan["ajustes"]))
        return
    raise S.EntradaInvalida("Esta propuesta no se aplica desde aquí.")


@bp.post("/propuestas/<pid>/aplicar")
@A.requiere_desbloqueo
@A.escritura()
def propuesta_aplicar(pid):
    p = _propuesta(pid)
    pend = A.tomar_pendiente("propuesta")
    avisos = []
    try:
        d = pend.datos
        if d.get("propuesta") != pid or p["estado"] != "aprobada" or not hmac.compare_digest(str(d.get("hash")), p["hash"]):
            raise A.Conflicto("El ensayo no corresponde a esta propuesta. Vuelve a ensayar.")
        plan = d["plan"]
        # Lo que llegue por cualquier camino: el CT (y el del destino, si lo hay) se mira otra vez contra el
        # registro vigente, no contra el que se guardó al proponer.
        desp_ahora = A.despliegues()
        if plan["tipo"] in ("programa", "alta"):
            if plan["ct"] is not None and _prohibido_aqui(plan["ct"], desp_ahora, p):
                raise AG.Prohibido()
        else:
            if plan["svc"] not in desp_ahora:
                raise A.Conflicto("El programa ya no existe: hay que volver a proponer.")
            _exigir_ct_vigente(plan["ct"], desp_ahora[plan["svc"]]["ct"], desp_ahora, p)
            if plan.get("destino"):
                _exigir_ct_vigente(plan["destino"]["ct"], desp_ahora[plan["svc"]]["ct"], desp_ahora, p)
        with _motor().escritor(f"agente propuesta {pid} ({A.por()})"):
            A.exigir_mismo_estado(pend)
            op = A.ext("diario").abrir(f"propuesta-{plan['tipo']}", plan.get("secreto") or plan["svc"], [],
                                       A.por())
            try:
                _aplicar(plan, pend.valor, avisos)
            except Exception:
                A.ext("diario").cerrar(op, "fallida")
                raise
            A.ext("diario").cerrar(op, "completada")
        _almacen().actualizar_propuesta(pid, estado="aplicada", aplicada={
            "por": g.quien, "cuando": _almacen().ahora_iso(), "via": "ensayo y confirmación"})
        # 0.14.0: quien mandó el valor lo conoce. Queda escrito para cuando deje el equipo (miembros_web.lo_que_vio).
        A.auditar("propuesta-aplicar", propuesta=pid, tipo=p["tipo"],
                  **({"secreto": plan["secreto"], "lo_mando": plan["lo_mando"]} if plan.get("lo_mando") else {}))
    finally:
        S.borrar(pend.valor)
    alta = p["tipo"] == "alta"
    # 0.19.0: guardado no es aplicado. El paso que falta sale con su botón, solo para ese servicio.
    falta = {"entregar_ct": plan["ct"], "entregar_svc": plan["svc"]} if plan["svc"] and p["tipo"] != "programa" else {}
    texto = (f"«{plan['secreto']}» guardado en el vault y en el mapa. {A.falta_publicar()}" if alta else
             "Guardado en la bóveda. La máquina aún tiene lo de antes: falta aplicarlo." if falta else
             "Guardado en la bóveda. En la máquina no se ha tocado nada.")
    return render_template("resultado.html", titulo=f"Propuesta {pid}", ok=True, avisos=avisos, texto=texto, **falta,
                           volver=url_for("ver_secreto", nombre=plan["secreto"]) if alta
                           else url_for("agentes_web.propuesta_ver", pid=pid))
