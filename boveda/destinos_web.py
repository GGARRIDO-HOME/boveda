"""La página «Destinos» (0.7.1, docs/DESTINOS.md): dar de alta una máquina cualquiera a la que la bóveda entra por SSH
directo con su propia clave, sin Proxmox.

  1. Añadir: nombre, dirección, puerto, modo (restringido o libre) y, en restringido, las carpetas de los servicios. La
     web prepara el programa de alta (boveda/destinos_alta.py) y enseña UNA línea para pegar en el destino: descarga
     el programa con un código de un solo uso, comprueba su huella y lo ejecuta. La bóveda nunca pide la contraseña de
     root ni una clave de la persona.
  2. Confirmar: la web pregunta la clave de servidor del destino (`ssh-keyscan`) y la persona pega la huella que
     imprimió el programa. Solo si coinciden se guarda.
  3. Comprobar y configurar: el motor pregunta al receptor (inventario) y le manda su configuración firmada.

`/alta/<código>` es la única ruta que no pide entrar: la pide el propio destino con `curl`. Sirve el programa una sola
vez, durante 15 minutos, y el programa no lleva ningún secreto.

Las máquinas de la 0.4 (`topologia.maquinas` de boveda.yaml, que van por el ssh del sistema) salen en «Por migrar»:
darlas de alta aquí con el MISMO nombre las pasa a la clave de la bóveda sin tocar el mapa.
"""
import base64
import json
import re

from flask import Blueprint, Response, g, redirect, render_template, request, url_for

from . import app as A
from . import destinos as DS
from . import destinos_alta as DA
from . import nodos_conexion as NC

bp = Blueprint("destinos_web", __name__)
FIRMA_PUB = "firma-nodos.pub"            # nodos_config.CLAVE_PUB (sin importar el módulo de firma en la web)


def _estado():
    return A.cfg().estado


def _por_migrar(destinos: dict) -> list:
    """Las máquinas de boveda.yaml que van por ssh (no `local`) y aún no son un destino: [(nombre, ssh, puerto)]."""
    import pathlib

    import yaml
    raiz = A.cfg().datos
    if raiz is None:
        return []
    try:
        crudo = yaml.safe_load(pathlib.Path(raiz, "boveda.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return []
    maquinas = ((crudo.get("topologia") or {}).get("maquinas") or {}) if isinstance(crudo, dict) else {}
    salida = []
    for nombre, m in (maquinas.items() if isinstance(maquinas, dict) else []):
        if isinstance(nombre, str) and isinstance(m, dict) and isinstance(m.get("ssh"), str) and nombre not in destinos:
            puerto = m.get("puerto") if isinstance(m.get("puerto"), int) else 22
            salida.append((nombre, m["ssh"], puerto))
    return sorted(salida)


def _pagina(codigo: int = 200, **extra):
    try:
        destinos = DS.cargar(_estado())
        fallo = ""
    except DS.ErrorDestinos as e:
        destinos, fallo = {}, str(e)
    pub = NC.publica(_estado())
    previo = {"nombre": request.values.get("nombre", ""), "host": request.values.get("host", ""),
              "puerto": request.values.get("puerto", "22"), "usuario": request.values.get("usuario", "root")}
    return render_template("destinos.html", destinos=destinos, fallo=fallo, por_migrar=_por_migrar(destinos),
                           huella_pub=NC.huella(pub.split()[1]) if pub else "", previo=previo,
                           fase_clave=fase_clave(_estado()),
                           falta_firma=not (_estado() / FIRMA_PUB).exists(),
                           migas=[("Infraestructura", url_for("infraestructura"))], **extra), codigo


@bp.get("/destinos")
@A.requiere_desbloqueo
def pagina():
    return _pagina()


def _campos() -> dict:
    """Los campos del alta, validados (lanza DS.ErrorDestinos)."""
    modo = DS.validar_modo(request.form.get("modo", "restringido"))
    nombre = DS.validar_nombre(request.form.get("nombre", ""))
    host = DS.validar_host(request.form.get("host", ""))
    puerto = DS.validar_puerto(request.form.get("puerto", "22"))
    usuario = DS.validar_usuario(request.form.get("usuario", "root"), modo)
    espacios = DS.validar_espacios(request.form.get("espacios", "")) if modo == "restringido" else []
    kubeconfig = DS.validar_kubeconfig(request.form.get("kubeconfig", "")) if espacios else ""
    raices = DS.validar_raices(request.form.get("raices", ""), opcional=bool(espacios)) if modo == "restringido" else []
    ssh_usuarios = DS.validar_ssh_usuarios(request.form.get("ssh_usuarios", "")) if modo == "restringido" else []
    return {"nombre": nombre, "host": host, "puerto": puerto, "usuario": usuario, "modo": modo, "raices": raices,
            "ssh_usuarios": ssh_usuarios, "espacios": espacios, "kubeconfig": kubeconfig}


def _espacios(c: dict) -> str:
    return c["espacios"] if c["espacios"] == "todos" else ",".join(c["espacios"])


def _claves(modo: str = "restringido") -> tuple:
    """(clave pública de la bóveda, clave pública de firma). Lanza DS.ErrorDestinos si falta alguna. En libre no hace
    falta la de firma (sin receptor no hay configuración firmada): vacía."""
    pub = NC.publica(_estado())
    if not pub:
        raise DS.ErrorDestinos("esta bóveda no tiene su clave para entrar en las máquinas (.ssh/id_ed25519_nodos.pub "
                               "en su estado; la crea el instalador)")
    try:
        firma = " ".join((_estado() / FIRMA_PUB).read_text(encoding="ascii").split()[:2])   # sin el comentario
    except (OSError, UnicodeDecodeError):
        firma = ""
    if modo == "libre":
        return pub, ""
    if not DA.CLAVE.match(firma):
        raise DS.ErrorDestinos("esta bóveda aún no tiene la clave con la que firma las configuraciones: créala con "
                               "«Crear la clave de firma», arriba, y vuelve a preparar el alta")
    return pub, firma


def _programa(c: dict, ip: str) -> bytes:
    pub, firma = _claves(c["modo"])
    try:
        return DA.programa(nombre=c["nombre"], modo=c["modo"], ip=ip, raices=c["raices"], clave_pub=pub,
                           firmante_pub=firma, ssh_usuarios=c.get("ssh_usuarios") or [],
                           kubernetes=c.get("espacios") or [], kubeconfig=c.get("kubeconfig") or "")
    except DA.ErrorAlta as e:
        raise DS.ErrorDestinos(str(e)) from None


def _ip(c: dict) -> str:
    """La IP con la que esta bóveda llega al destino (va en `from=`): la escrita, o la de la ruta hacia él."""
    import ipaddress
    ip = (request.form.get("ip") or "").strip() or DS.ip_hacia(c["host"], c["puerto"])
    if not ip:
        raise DS.ErrorDestinos("no sé con qué IP llega esta bóveda a esa máquina: escríbela en «IP de la bóveda»")
    try:
        valida = ipaddress.ip_address(ip)
    except ValueError:
        raise DS.ErrorDestinos("la IP de la bóveda: una IP (192.0.2.5), no un nombre") from None
    if valida.version == 6 and valida.scope_id:
        raise DS.ErrorDestinos("la IP de la bóveda: sin identificador de zona (%)")
    return str(valida)


@bp.post("/destinos/clave-firma")
@A.requiere_desbloqueo
@A.escritura()
def crear_firma():
    """Ensayo real de la 0.7.1: quien instala sin Proxmox desmarca «usaré nodos» en el asistente y la clave de firma
    queda pospuesta; sin ella no hay alta restringida. Se crea aquí, ya cifrada para la identidad y el rescate (solo
    hacen falta sus claves públicas), con el mismo paso que `pasos_recuperacion retomar nodos`."""
    from . import pasos_recuperacion as PR
    try:
        PR.retomar_nodos(A.cfg())
    except PR.ErrorRecuperacion as e:
        return _pagina(400, aviso=f"No se creó la clave de firma: {e}")
    A.auditar("clave-firma-nodos", origen="destinos")
    return _pagina(200, resultado=("", True, "Clave de firma creada y cifrada para tu identidad y tu clave de rescate. "
                                             "Ya puedes preparar el alta."))


@bp.post("/destinos/preparar")
@A.requiere_desbloqueo
def preparar():
    """Paso 1: el programa de alta y la línea que se pega en el destino."""
    try:
        c = _campos()
        if c["nombre"] in DS.ocupados(_estado()):
            raise DS.ErrorDestinos(f"{c['nombre']} ya es un nodo conectado: elige otro nombre")
        existentes = DS.cargar(_estado())
        otro = DS.choque_de_modo(existentes, c["nombre"], c["host"], c["puerto"], c["usuario"], c["modo"])
        if otro:
            raise DS.ErrorDestinos(f"{c['usuario']}@{c['host']} ya es el destino {otro} en modo "
                                   f"{existentes[otro]['modo']}: la misma clave no puede ser restringida y libre para "
                                   f"el mismo usuario (la segunda alta cambiaría lo que puede hacer la primera). Usa el "
                                   f"mismo modo, u otro usuario.")
        ip = _ip(c)
        contenido = _programa(c, ip)
        sha = DA.huella(contenido)
        codigo = DS.preparar_alta(_estado(), A.ahora(), ip=ip, sha=sha, **c)
        linea = DA.linea(A.cfg().url or request.url_root, codigo, sha)    # BOVEDA_URL, si la hay (proxy)
    except (DS.ErrorDestinos, DA.ErrorAlta) as e:
        return _pagina(400, aviso=str(e))
    try:
        anterior = DS.cargar(_estado()).get(c["nombre"])
    except DS.ErrorDestinos:
        anterior = None
    A.auditar("destino-alta-preparada", destino=c["nombre"], host=c["host"], modo=c["modo"], huella=sha[:16])
    return render_template("destino_alta.html", c=c, ip=ip, linea=linea, sha=sha, anterior=anterior,
                           linea_descargado=DA.linea_descargado(sha), raices=",".join(c["raices"]),
                           ssh_usuarios=",".join(c["ssh_usuarios"]), espacios=_espacios(c))


@bp.post("/destinos/descargar")
@A.requiere_desbloqueo
def descargar():
    """El mismo programa como fichero, para un destino que no llega a la web de la bóveda."""
    try:
        c = _campos()
        contenido = _programa(c, _ip(c))
    except (DS.ErrorDestinos, DA.ErrorAlta) as e:
        return _pagina(400, aviso=str(e))
    A.auditar("destino-alta-descargada", destino=c["nombre"], huella=DA.huella(contenido)[:16])
    return Response(contenido, mimetype="text/x-python",
                    headers={"Content-Disposition": 'attachment; filename="boveda-alta"'})


@bp.get("/alta/<codigo>")
def alta_programa(codigo):
    """Lo pide el destino con curl: sin entrar (lo deja pasar `antes()` de boveda/app.py). Una vez, 15 minutos."""
    a = DS.tomar_alta(_estado(), codigo, A.ahora())
    if a is None:
        return Response("Ese código no vale: caducó o ya se usó. Prepara el alta otra vez en «Destinos».\n",
                        status=404, mimetype="text/plain")
    try:
        contenido = _programa({**{k: a[k] for k in ("nombre", "modo", "raices")},
                               "ssh_usuarios": a.get("ssh_usuarios") or [], "espacios": a.get("espacios") or [],
                               "kubeconfig": a.get("kubeconfig") or ""}, a["ip"])
    except (DS.ErrorDestinos, KeyError):
        contenido = b""
    if not contenido or DA.huella(contenido) != a.get("sha"):
        # La bóveda cambió (otra versión, otra clave) desde que se enseñó la línea: su huella ya no casaría.
        return Response("La bóveda cambió desde que preparaste el alta: prepárala otra vez en «Destinos».\n",
                        status=410, mimetype="text/plain")
    A.auditar("destino-alta-servida", destino=a["nombre"], origen=request.remote_addr or "?")
    return Response(contenido, mimetype="text/plain")


@bp.post("/destinos/escanear")
@A.requiere_desbloqueo
def escanear():
    """Paso 2: la clave de servidor que dice tener el destino, para que la persona la compare."""
    try:
        c = _campos()
        claves = NC.escanear(c["host"], c["puerto"])
    except DS.ErrorDestinos as e:
        return _pagina(400, aviso=str(e))
    except NC.ErrorNodos as e:
        return _pagina(502, aviso=str(e).replace("del nodo", "del destino"))
    try:
        anterior = DS.cargar(_estado()).get(c["nombre"])
    except DS.ErrorDestinos:
        anterior = None
    return render_template("destino_confirmar.html", c=c, clave=claves[0], anterior=anterior,
                           raices=",".join(c["raices"]), ssh_usuarios=",".join(c["ssh_usuarios"]), espacios=_espacios(c))


def _comprobar_y_configurar(nombre: str, modo: str):
    """-> (ok, texto). Comprueba que contesta y, en restringido, le manda su configuración firmada."""
    r = A.motor().nodo("comprobar", nombre)
    if not r.ok or modo != "restringido":
        return r.ok, r.texto
    r2 = A.motor().nodo("configurar", nombre, g.sesion.clave())
    A.auditar("destino-configurar", destino=nombre, resultado="ok" if r2.ok else "fallo")
    if not r2.ok:
        return False, f"{r.texto}, pero no aceptó la configuración: {r2.texto}"
    return True, f"{nombre} listo: {r.texto}. Ya puedes elegirlo como destino de un secreto o de un programa."


@bp.post("/destinos/confirmar")
@A.requiere_desbloqueo
@A.escritura()
def confirmar():
    try:
        c = _campos()
        tipo, blob = request.form.get("tipo", ""), request.form.get("blob", "")
        huella = NC.huella(blob)
        if not NC.huella_coincide(request.form.get("huella_destino", ""), huella):
            return _pagina(400, aviso="La huella que pegaste no es la de la máquina que contesta en esa dirección: no "
                                      "se da de alta. Comprueba la dirección y vuelve a pegar la huella que imprimió "
                                      "el programa de alta.")
        if c["nombre"] in DS.ocupados(_estado()):
            raise DS.ErrorDestinos(f"{c['nombre']} ya es un nodo conectado")
        anterior = DS.cargar(_estado()).get(c["nombre"])
        DS.guardar(_estado(), c["nombre"], host=c["host"], puerto=c["puerto"], usuario=c["usuario"], modo=c["modo"],
                   tipo=tipo, blob=blob)
    except (DS.ErrorDestinos, NC.ErrorNodos) as e:
        return _pagina(400, aviso=str(e))
    A.auditar("destino-alta", destino=c["nombre"], host=c["host"], huella=huella, modo=c["modo"],
              reconectado="si" if anterior else "no")
    ok, texto = _comprobar_y_configurar(c["nombre"], c["modo"])
    return _pagina(200 if ok else 502, resultado=(c["nombre"], ok, texto))


def _destino(nombre: str) -> dict:
    d = DS.cargar(_estado()).get(DS.validar_nombre(nombre))
    if d is None:
        raise DS.ErrorDestinos(f"{nombre} no es un destino de esta bóveda")
    return d


@bp.post("/destinos/<nombre>/comprobar")
@A.requiere_desbloqueo
def comprobar(nombre):
    try:
        _destino(nombre)
    except DS.ErrorDestinos as e:
        return _pagina(400, aviso=str(e))
    r = A.motor().nodo("inventario", nombre)
    texto = r.texto
    if r.ok:
        import json
        try:
            inv = json.loads(r.texto.strip().splitlines()[-1]).get("maquina") or {}
            A.anotar_niveles({nombre: inv.get("nivel")})          # 0.9.1
            n = len(inv.get("contenedores") or [])
            texto = (f"{nombre} contesta" + (f" (receptor {inv['receptor']})" if inv.get("receptor") else "") +
                     (f": {n} contenedor{'es' if n != 1 else ''} Docker" if inv.get("docker") else ": sin Docker"))
        except (ValueError, IndexError, AttributeError):
            texto = f"{nombre} contesta"
    return _respuesta(200 if r.ok else 502, resultado=(nombre, r.ok, texto))


def _respuesta(codigo: int, **extra):
    """0.8.14 (I2): desde Infraestructura o la ficha de la máquina (en una hoja), el resultado y volver allí; si no,
    la página de Destinos, como antes."""
    volver = request.form.get("volver", "")
    if volver in ("infraestructura", "maquina") and "resultado" in extra:
        nombre, ok, texto = extra["resultado"]
        url = url_for("infraestructura") if volver == "infraestructura" else url_for("maquina", destino=nombre, ver="acceso")
        return render_template("resultado.html", titulo=nombre, ok=ok, texto=texto, volver=url), codigo
    return _pagina(codigo, **extra)


@bp.post("/destinos/<nombre>/configurar")
@A.requiere_desbloqueo
@A.escritura()
def configurar(nombre):
    try:
        _destino(nombre)
    except DS.ErrorDestinos as e:
        return _pagina(400, aviso=str(e))
    r = A.motor().nodo("configurar", nombre, g.sesion.clave())
    A.auditar("destino-configurar", destino=nombre, resultado="ok" if r.ok else "fallo")
    return _respuesta(200 if r.ok else 502, resultado=(nombre, r.ok, r.texto))


@bp.post("/destinos/<nombre>/quitar")
@A.requiere_desbloqueo
@A.escritura()
def quitar(nombre):
    try:
        d = DS.quitar(_estado(), nombre)
    except DS.ErrorDestinos as e:
        return _pagina(400, aviso=str(e))
    if d is None:
        return _pagina(400, aviso=f"{nombre} no es un destino de esta bóveda")
    A.auditar("destino-quitar", destino=nombre)
    pub = NC.publica(_estado())
    huella = NC.huella(pub.split()[1]) if pub else "SHA256:…"
    if d["modo"] == "restringido":
        retirar = f"python3 -I /usr/local/lib/boveda/instalar_nodo.py --retirar-clave-ssh {huella}"
    else:
        retirar = f"sed -i '/ {DS_LIBRE}$/d' ~/.ssh/authorized_keys"
    return _pagina(200, retirado=(nombre, d["modo"], retirar))


DS_LIBRE = "boveda-libre"                 # instalar_nodo.COMENTARIO_LIBRE


# ── 0.7.4: «Darle acceso directo» a un CT por su nodo ────────────────────────────────────────────────

@bp.post("/destinos/acceso-directo")
@A.requiere_desbloqueo
@A.escritura()
def acceso_directo():
    """El nodo instala en su CT el receptor de una máquina (con lo que el nodo ya permite) y devuelve la clave de
    servidor del CT; aquí se da de alta como destino restringido con esa clave, sin preguntar a la red cuál es.
    0.9.10: aquí solo se arma la orden; se hace al firmarla (`acceso_firmado`)."""
    from . import firma_web as FW
    guest = request.form.get("guest", "")
    m = A.arbol()["maquinas"].get(guest) if re.fullmatch(r"[1-9][0-9]{0,8}", guest) else None
    if m is None or m.get("tipo") != "CT" or not m.get("nodo"):
        return _pagina(400, aviso="Eso no es un CT de un nodo conectado.")
    try:
        nombre = DS.validar_nombre(request.form.get("nombre", ""))
        host = DS.validar_host(request.form.get("host", ""))
        puerto = DS.validar_puerto(request.form.get("puerto", "22"))
        if nombre in DS.ocupados(_estado()) or nombre in DS.cargar(_estado()):
            raise DS.ErrorDestinos(f"{nombre} ya es un nodo o un destino de esta bóveda")
    except DS.ErrorDestinos as e:
        return _pagina(400, aviso=str(e))
    pub = NC.publica(_estado())
    if not pub:
        return _pagina(400, aviso="La bóveda no tiene clave de entrada: créala en «Nodos».")
    # 0.9.10: instala una clave que se queda en esa máquina, así que la firma la persona (antes bastaba la clave SSH de la
    # bóveda; auditoría 2026-12). El nodo no la hace sin una passkey registrada en su consola.
    pedido = {"sitio": {"clase": "maquina", "nombre": guest}, "op": "dar_acceso", "args": [nombre],
              "contenido": base64.b64encode((" ".join(pub.split()[:2]) + "\n").encode()).decode()}
    r = A.motor().root("preparar", json.dumps(pedido).encode())
    try:
        lote = json.loads(r.texto)["lote"]
    except (ValueError, KeyError, TypeError):
        return _pagina(502, resultado=(nombre, False, "El motor no pudo armar la orden: " + r.texto[-300:]))
    resumen = [f"En el nodo {m['nodo']}: instalar en el CT {guest} el receptor de la bóveda y la clave con la que entra "
               f"({NC.huella(pub.split()[1])}), y darlo de alta como destino «{nombre}» en {host}:{puerto}."]
    return FW.pedir_firma(lote, "acceso:dar", resumen, url_for("destinos_web.acceso_resultado"),
                          pedido={**pedido, "nodo": m["nodo"], "host": host, "puerto": puerto})


def acceso_firmado(p: dict, firma: dict, pk: dict) -> dict:
    """Desde /firmar/enviar, con la firma ya comprobada aquí: la manda el motor y, si el CT contesta con su clave de
    servidor, se da de alta con ella. -> lo que enseña `acceso_resultado`."""
    pedido = p["pedido"]
    guest, nombre, nodo = pedido["sitio"]["nombre"], pedido["args"][0], pedido["nodo"]
    orden = {k: pedido[k] for k in ("sitio", "op", "args", "contenido")}
    with A.motor().escritor(f"web acceso directo a {guest} ({A.por()})"):
        r = A.motor().root("enviar", json.dumps({**orden, "lote": p["lote"], "firma": firma}).encode())
    try:
        datos = json.loads(r.texto)
        ok = r.ok and datos["ok"] is True
        tipo, blob = json.loads(datos["salida"])["clave_servidor"].split() if ok else ("", "")
    except (ValueError, KeyError, TypeError, AttributeError):
        datos, ok = {}, False
    A.auditar("acceso-directo", ct=guest, nodo=nodo, destino=nombre, passkey=pk["nombre"],
              resultado="ok" if ok else "fallo")
    if not ok:
        motivo = str((datos if isinstance(datos, dict) else {}).get("error") or r.texto or "falló")[-400:]
        return {"acceso": True, "nombre": nombre, "ok": False, "texto": motivo}
    try:
        DS.guardar(_estado(), nombre, host=pedido["host"], puerto=pedido["puerto"], usuario="root", modo="restringido",
                   tipo=tipo, blob=blob)
    except DS.ErrorDestinos as e:
        return {"acceso": True, "nombre": nombre, "ok": False, "texto": str(e)}
    A.auditar("destino-alta", destino=nombre, host=pedido["host"], huella=NC.huella(blob), modo="restringido",
              reconectado="no")
    ok, texto = _comprobar_y_configurar(nombre, "restringido")
    return {"acceso": True, "nombre": nombre, "ok": ok,
            "texto": f"{texto} El mapa sigue llegando al CT {guest} por su nodo; cuando lo saques de él, cambia "
                     f"«ct: {guest}» por «ct: {nombre}»."}


@bp.get("/destinos/acceso-directo")
@A.requiere_desbloqueo
def acceso_resultado():
    from . import firma_web as FW
    r = FW.resultados().pop(g.sesion.sid, None)
    if not (isinstance(r, dict) and r.get("acceso")):
        return redirect(url_for("destinos_web.pagina"))
    return _pagina(200 if r["ok"] else 502, resultado=(r["nombre"], r["ok"], r["texto"]))


# ── 0.7.3: rotar la clave de entrada (motor/clave_entrada.py) ────────────────────────────────────────

def fase_clave(estado) -> str:
    """La fase de la rotación por los ficheros del estado, sin llamar al motor (lo mismo que `clave_entrada.fase`)."""
    clave = estado / NC.CLAVE
    if clave.with_name(clave.name + ".nueva").exists():
        return "anadiendo"
    if clave.with_name(clave.name + ".vieja").exists():
        return "retirando"
    return "ninguna"


def _pagina_clave(codigo: int = 200, **extra):
    pub = NC.publica(_estado())
    return render_template("clave_entrada.html", huella_pub=NC.huella(pub.split()[1]) if pub else "",
                           fase_clave=fase_clave(_estado()),
                           migas=[("Claves SSH", url_for("vistas_web.claves_ssh"))], **extra), codigo


@bp.get("/claves-ssh/entrada")
@A.requiere_desbloqueo
def clave_entrada_pagina():
    if request.args.get("firmado"):
        # 0.9.2: lo que contestó el motor al mandar el lote firmado (firma_web.firmar_enviar).
        from . import firma_web as FW
        datos = FW.resultados().pop(g.sesion.sid, None)
        if datos:
            return _pagina_clave(clave_resultado=datos)
    return _pagina_clave()


@bp.post("/destinos/clave-entrada/firmar")
@A.requiere_desbloqueo
def clave_entrada_firmar():
    """0.9.2: algún sitio tiene passkeys registradas. El motor arma el lote (añadir la nueva, dejarla sola y, para
    cancelar, dejar la de ahora, en cada sitio) y se firma con la passkey: un solo toque para toda la rotación."""
    import json
    from . import firma_web as FW
    para = request.form.get("para", "seguir")
    if para not in ("seguir", "cancelar"):
        return _pagina_clave(400, aviso="esa acción no existe")
    r = A.motor().clave_entrada("preparar")
    try:
        datos = json.loads(r.texto)
        lote = datos["lote"]
    except (ValueError, KeyError, TypeError):
        return _pagina_clave(502, aviso="el motor no pudo armar el lote: " + (r.texto or "")[-300:])
    if not r.ok:
        return _pagina_clave(502, aviso=str(datos.get("error") or "el motor no pudo armar el lote"))
    resumen = [f"En {o.get('sitio')}: {'añadir' if o.get('accion') == 'anadir' else 'dejar sola'} la clave "
               f"{o.get('clave')}" for o in datos.get("ordenes") or [] if isinstance(o, dict)]
    return FW.pedir_firma(lote, f"clave_entrada:{para}", resumen,
                          url_for("destinos_web.clave_entrada_pagina", firmado=1))


@bp.post("/destinos/clave-entrada/<accion>")
@A.requiere_desbloqueo
@A.escritura()
def clave_entrada(accion):
    import json
    if accion not in ("empezar", "seguir", "cancelar"):
        return _pagina_clave(404, aviso="esa acción no existe")
    with A.motor().escritor(f"web clave de entrada {accion} ({A.por()})"):      # Ocupado: 409 (app.py)
        r = A.motor().clave_entrada(accion)
    try:
        datos = json.loads(r.texto)
        if not isinstance(datos, dict):
            raise ValueError
    except ValueError:
        datos = {"error": "el motor no devolvió el estado de la rotación"}
    A.auditar("clave-entrada", paso=accion, resultado="ok" if r.ok else "fallo", fase=str(datos.get("fase", "?")))
    datos["paso"] = accion
    return _pagina_clave(200 if r.ok else 502, clave_resultado=datos)

