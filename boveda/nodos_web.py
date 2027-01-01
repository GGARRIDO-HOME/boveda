"""La página «Nodos» (0.5): conectar la bóveda con los nodos de Proxmox desde la web.

Tres pasos, todos con la bóveda desbloqueada (deciden a qué máquina van los valores):

  1. Preparar el nodo: la web enseña el bloque que se pega en la Shell del nodo (copia el código del CT, comprueba la
     firma EN EL NODO e instala la orden forzada). La web nunca pide la contraseña de root del nodo.
  2. Conectar: nombre e IP del nodo. La web pregunta su clave de servidor (`ssh-keyscan`) y enseña la huella; la
     persona la compara con la que imprimió el bloque en el nodo. Solo si la confirma se guarda.
  3. Comprobar y enviar la configuración: el motor llama a la orden forzada (solo lectura) y manda la configuración
     firmada. Después, entregar a un CT de ese nodo ya va por la orden forzada (boveda/conectores/elegir.py).

La web no importa el motor: lo guardado lo maneja `nodos_conexion` y lo demás va por `motor().nodo(...)`.
"""
from flask import Blueprint, g, redirect, render_template, request, url_for

from . import app as A
from . import nodos_conexion as NC

bp = Blueprint("nodos_web", __name__)


def _estado():
    return A.cfg().estado


def _pagina(codigo: int = 200, **extra):
    try:
        nodos = NC.cargar(_estado())
        fallo = ""
    except NC.ErrorNodos as e:
        nodos, fallo = {}, str(e)
    ct = request.values.get("ct", "").strip()
    bloque = ""
    if ct:
        try:
            bloque = NC.orden_para_el_nodo(ct, A.cfg().firmantes)
        except NC.ErrorNodos as e:
            extra.setdefault("aviso", str(e))
    pub = NC.publica(_estado())
    huella_pub = NC.huella(pub.split()[1]) if pub else ""
    return render_template("nodos.html", nodos=nodos, fallo=fallo, ct=ct, bloque=bloque, huella_pub=huella_pub,
                           ofrecidos=NC.ofrecidos(_estado()),
                           migas=[("Infraestructura", url_for("infraestructura"))], **extra), codigo


@bp.get("/nodos")
@A.requiere_desbloqueo
def pagina():
    return _pagina()


def _pagina_nodo(nombre: str, codigo: int = 200, **extra):
    """0.4.15: un nodo y sus máquinas (boveda/infra.py). Se ve sin desbloquear, como un programa; las acciones,
    no."""
    from . import infra as INF
    a = A.arbol()
    n = INF.buscar_nodo(a, nombre)
    if n is None:
        return A.error("Ese nodo no está en la bóveda (ni conectado ni en `topologia` de boveda.yaml).", 404)
    from . import niveles as NV
    nivel = NV.nivel(_estado(), f"nodo:{n['nombre']}")      # 0.9.1: el del propio nodo, como lo dijo la última vez
    from . import comparar as CMP
    from . import pendiente as PEN
    return render_template("nodo.html", n=n, nivel=nivel, nivel_que=NV.QUE_PUEDE, ver=A.apartado(("maquinas", "ajustes")),
                           estados=CMP.etiquetas(a), nv=PEN.niveles(a, PEN.calcular(a)),
                           inventario=(NC.cargar_inventario(_estado()).get(n["nombre"]) or {}).get("cuando"),
                           sin_canal=nivel == "root" and not A._hay_canal(),
                           orden_nivel=lambda x: NV.orden_consola("nodo", x),
                           migas=[("Infraestructura", url_for("infraestructura"))], **extra), codigo


@bp.get("/nodos/<nodo>")
def nodo(nodo):
    return _pagina_nodo(nodo)


def actualizar_inventario(nombre: str):
    """0.5: pide al nodo sus CT y VM (verbo `inventario` de su orden forzada) y lo guarda para el árbol. -> (ok, texto)."""
    import datetime
    import json
    r = A.motor().nodo("inventario", nombre)
    if not r.ok:
        return False, r.texto
    try:
        d = json.loads(r.texto.strip().splitlines()[-1])
        guests = d.get("guests")
    except (ValueError, IndexError, AttributeError):
        return False, "el nodo no devolvió un inventario válido"
    NC.guardar_inventario(_estado(), nombre, guests,
                          datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))
    limpio = NC.limpiar_inventario(guests)
    # 0.9.1: el nivel del propio nodo y el de cada guest, tal como los dicen sus límites.
    A.anotar_niveles({f"nodo:{nombre}": d.get("nivel"),
                      **{str(g.get("id")): g.get("nivel") for g in guests if isinstance(g, dict)}}
                     if isinstance(guests, list) else {f"nodo:{nombre}": d.get("nivel")})
    cts = sum(1 for g in limpio if g["tipo"] == "ct")
    return True, f"{nombre}: {cts} CT y {len(limpio) - cts} VM"


INVENTARIO_VIDA = 86400          # 0.8.14 (A7): la lista de CT y VM de un nodo se refresca sola si tiene más de un día
_intentos: dict = {}             # (estado, nodo) -> cuándo se intentó: un nodo que no contesta no se reintenta en cada visita


def refrescar_viejos() -> list:
    """0.8.14 (A7): al abrir Infraestructura, el inventario (solo lectura en el nodo) de cada nodo conectado que tenga
    más de un día o ninguno. Un fallo deja el inventario de antes y no se reintenta hasta el día siguiente.
    -> [(nodo, ok)] de los que se intentaron."""
    import datetime
    import time
    try:
        nodos = NC.cargar(_estado())
    except NC.ErrorNodos:
        return []
    inv = NC.cargar_inventario(_estado())
    ahora = datetime.datetime.now(datetime.timezone.utc)
    hechos = []
    for n in sorted(nodos):
        try:
            edad = (ahora - datetime.datetime.fromisoformat((inv.get(n) or {}).get("cuando") or "")).total_seconds()
        except (TypeError, ValueError):
            edad = float("inf")
        clave = (str(_estado()), n)
        if edad < INVENTARIO_VIDA or time.time() - _intentos.get(clave, float("-inf")) < INVENTARIO_VIDA:
            continue
        _intentos[clave] = time.time()
        ok, _ = actualizar_inventario(n)
        if ok:
            _intentos.pop(clave, None)
        hechos.append((n, ok))
    return hechos


def _respuesta(nombre: str, codigo: int, **extra):
    """Tras una acción, a la página de donde vino: la del nodo (0.4.15) o la lista de «Nodos»."""
    if request.form.get("volver") == "nodo":
        return _pagina_nodo(nombre, codigo, **extra)
    if request.form.get("volver") == "infraestructura" and "resultado" in extra:
        # 0.8.14 (I2): desde Infraestructura (en una hoja): el resultado y volver allí.
        _, ok, texto = extra["resultado"]
        return render_template("resultado.html", titulo=nombre, ok=ok, texto=texto,
                               volver=url_for("infraestructura")), codigo
    return _pagina(codigo, **extra)


@bp.post("/nodos/escanear")
@A.requiere_desbloqueo
def escanear():
    try:
        nombre = NC.validar_nodo(request.form.get("nodo", ""))
        host = NC.validar_host(request.form.get("host", ""))
        claves = NC.escanear(host)
    except NC.ErrorNodos as e:
        return _pagina(400, aviso=str(e))
    try:
        anterior = NC.cargar(_estado()).get(nombre)
    except NC.ErrorNodos:
        anterior = None
    return render_template("nodos_confirmar.html", nodo=nombre, host=host, clave=claves[0], anterior=anterior)


@bp.post("/nodos/confirmar")
@A.requiere_desbloqueo
@A.escritura()
def confirmar():
    try:
        nombre = NC.validar_nodo(request.form.get("nodo", ""))
        host = NC.validar_host(request.form.get("host", ""))
        tipo, blob = request.form.get("tipo", ""), request.form.get("blob", "")
        huella = NC.huella(blob)
        # La huella la pega la persona desde la Shell del nodo: se compara aquí, no solo a ojo.
        if not NC.huella_coincide(request.form.get("huella_nodo", ""), huella):
            return _pagina(400, aviso="La huella que pegaste no es la de la máquina que contesta en esa IP: no se "
                                      "conecta. Comprueba la IP y vuelve a pegar la última línea del bloque.")
        anterior = NC.cargar(_estado()).get(nombre)
        NC.guardar(_estado(), nombre, host, 22, tipo, blob)
    except NC.ErrorNodos as e:
        return _pagina(400, aviso=str(e))
    A.auditar("nodo-conectar", nodo=nombre, host=host, huella=huella,
              reconectado="si" if anterior else "no")
    r = A.motor().nodo("comprobar", nombre)
    return _respuesta(nombre, 200 if r.ok else 502, resultado=(nombre, r.ok, r.texto))


@bp.post("/nodos/ofrecido/<nodo>/conectar")
@A.requiere_desbloqueo
@A.escritura()
def conectar_ofrecido(nodo):
    """0.4.9: un botón. Lo que dejó el nodo al prepararse (su IP y su clave de servidor, leídas por él mismo como
    root) se guarda, se comprueba y se le manda la configuración firmada."""
    try:
        anterior = NC.cargar(_estado()).get(NC.validar_nodo(nodo))
        o = NC.aceptar_oferta(_estado(), nodo)
    except NC.ErrorNodos as e:
        return _pagina(400, aviso=str(e))
    A.auditar("nodo-conectar", nodo=nodo, host=o["host"], huella=o["huella"], origen="oferta",
              reconectado="si" if anterior else "no")
    r = A.motor().nodo("comprobar", nodo)
    if not r.ok:
        return _pagina(502, resultado=(nodo, False, r.texto))
    r = A.motor().nodo("configurar", nodo, g.sesion.clave())
    A.auditar("nodo-configurar", nodo=nodo, resultado="ok" if r.ok else "fallo")
    texto = (f"{nodo} conectado y con su configuración: ya puedes entregar a sus CT." if r.ok else
             f"{nodo} conectado, pero no aceptó la configuración: {r.texto}")
    if r.ok:
        actualizar_inventario(nodo)                 # el árbol enseña ya sus CT y VM, aunque no tengan programas
    return _pagina(200 if r.ok else 502, resultado=(nodo, r.ok, texto))


@bp.post("/nodos/ofrecido/<nodo>/descartar")
@A.requiere_desbloqueo
@A.escritura()
def descartar_ofrecido(nodo):
    try:
        NC.descartar_oferta(_estado(), nodo)
    except NC.ErrorNodos as e:
        return _pagina(400, aviso=str(e))
    A.auditar("nodo-oferta-descartada", nodo=nodo)
    return redirect(url_for("nodos_web.pagina"))


@bp.post("/nodos/<nodo>/comprobar")
@A.requiere_desbloqueo
def comprobar(nodo):
    try:
        nombre = NC.validar_nodo(nodo)
    except NC.ErrorNodos as e:
        return _pagina(400, aviso=str(e))
    r = A.motor().nodo("comprobar", nombre)
    texto = r.texto
    if r.ok:
        ok_inv, txt_inv = actualizar_inventario(nombre)
        texto = f"{r.texto}. {txt_inv}" if ok_inv else f"{r.texto}. No pude leer sus CT y VM: {txt_inv}"
    return _respuesta(nombre, 200 if r.ok else 502, resultado=(nombre, r.ok, texto))


@bp.post("/nodos/<nodo>/inventario")
@A.requiere_desbloqueo
def inventario(nodo):
    """0.5: «Actualizar la lista de CT y VM» del nodo (solo lectura en el nodo)."""
    try:
        nombre = NC.validar_nodo(nodo)
    except NC.ErrorNodos as e:
        return _pagina(400, aviso=str(e))
    ok, texto = actualizar_inventario(nombre)
    return _respuesta(nombre, 200 if ok else 502, resultado=(nombre, ok, texto))


@bp.post("/nodos/<nodo>/configurar")
@A.requiere_desbloqueo
@A.escritura()
def configurar(nodo):
    try:
        nombre = NC.validar_nodo(nodo)
    except NC.ErrorNodos as e:
        return _pagina(400, aviso=str(e))
    r = A.motor().nodo("configurar", nombre, g.sesion.clave())
    A.auditar("nodo-configurar", nodo=nombre, resultado="ok" if r.ok else "fallo")
    return _respuesta(nombre, 200 if r.ok else 502, resultado=(nombre, r.ok, r.texto))


@bp.post("/nodos-configurar-todos")
@A.requiere_desbloqueo
@A.escritura()
def configurar_todos():
    """0.8.14 (A7): «Enviar la configuración a todos los nodos» de una vez (tras instalar una versión con receptor
    nuevo). Firma con la sesión abierta. Sigue con el siguiente aunque uno falle, y dice cuál."""
    try:
        nodos = sorted(NC.cargar(_estado()))
    except NC.ErrorNodos as e:
        return A.error(str(e), 409)
    resultados = []
    for nombre in nodos:
        r = A.motor().nodo("configurar", nombre, g.sesion.clave())
        A.auditar("nodo-configurar", nodo=nombre, resultado="ok" if r.ok else "fallo")
        resultados.append({"etiqueta": nombre, "ok": r.ok, "texto": r.texto})
    ok = all(r["ok"] for r in resultados)
    return render_template("resultado.html", titulo="Configuración de los nodos", ok=ok, resultados=resultados,
                           texto="" if ok else "Algún nodo no la aceptó: mira cuál abajo.",
                           volver=url_for("infraestructura")), 200 if ok else 502


@bp.post("/nodos/<nodo>/quitar")
@A.requiere_desbloqueo
@A.escritura()
def quitar(nodo):
    try:
        nombre = NC.validar_nodo(nodo)
        NC.quitar(_estado(), nombre)
    except NC.ErrorNodos as e:
        return _pagina(400, aviso=str(e))
    A.auditar("nodo-quitar", nodo=nombre)
    return redirect(url_for("infraestructura"))
