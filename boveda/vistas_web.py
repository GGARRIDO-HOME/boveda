"""Las pantallas nuevas de la 0.8 (prototipo «Bóveda 4»): Buscar, Claves SSH, Dependencias, Operaciones, Miembros y
Configuración. Solo LEEN lo que la bóveda ya tiene (el mapa, el árbol de la infraestructura, el diario, la caché de
simulaciones); las acciones siguen en sus páginas de siempre, con su simulación y su confirmación en el servidor.

Ninguna enseña un valor: de un secreto salen su nombre, su tipo, sus destinos y, de una clave, la pública y su huella.
"""
from __future__ import annotations

from flask import Blueprint, g, redirect, render_template, request, url_for

from . import app as A
from . import infra as INF

bp = Blueprint("vistas_web", __name__)

TIPOS_CLAVE = ("ssh", "wireguard")
FORMATOS_SSH = ("clave_ssh", "authorized_keys", "authorized_keys_anadir")
MAX_RESULTADOS = 50


# ── El mapa de dependencias (secreto → servicios → máquinas), en SVG sin JS ───
ANCHO, FILA, MARGEN = 1000, 72, 14
COL = {"secreto": (10, 270), "servicio": (380, 640), "maquina": (750, 990)}


def _corto(texto: str, n: int = 26) -> str:
    texto = str(texto)
    return texto if len(texto) <= n else texto[: n - 1] + "…"


def _curva(x1, y1, x2, y2) -> str:
    medio = (x1 + x2) / 2
    return f"M{x1} {y1} C {medio} {y1} {medio} {y2} {x2} {y2}"


def diagrama(s: dict, arbol: dict, mini: bool = False) -> dict:
    """Las cajas y las líneas del mapa de un secreto. Cada servicio, una fila; el secreto, a media altura; cada
    máquina, a la altura media de sus servicios. -> {alto, cajas: [...], lineas: [d], filas: [...]}"""
    # En pequeño (el Resumen), el lienzo es más estrecho: el mismo dibujo sale con la letra más grande.
    k = 0.72 if mini else 1.0
    col = {c: (round(a * k), round(b * k)) for c, (a, b) in COL.items()}
    largo = 20 if mini else 26
    servicios = []
    for d in s["destinos"]:
        svc, ct = str(d.get("servicio") or "—"), str(d.get("ct") or "")
        if (svc, ct) not in [(x["svc"], x["ct"]) for x in servicios]:
            servicios.append({"svc": svc, "ct": ct, "var": str(d.get("var") or d.get("formato") or "")})
    n = max(1, len(servicios))
    alto = n * FILA + 2 * MARGEN
    y = [MARGEN + FILA * (i + 0.5) for i in range(n)]
    cajas, lineas = [], []
    y_sec = alto / 2
    x1, x2 = col["secreto"]
    cajas.append({"x": x1, "y": y_sec - 26, "w": x2 - x1, "h": 52, "clase": "nodo-secreto",
                  "titulo": _corto(s["nombre"], largo + 2), "sub": s["tipo"] or ("Servicio" if s["seccion"] == "services"
                                                                      else "Infraestructura"),
                  "url": url_for("ver_secreto", nombre=s["nombre"])})
    por_maquina: dict = {}
    for i, x in enumerate(servicios):
        a, b = col["servicio"]
        hay_programa = x["svc"] in A.despliegues()
        cajas.append({"x": a, "y": y[i] - 24, "w": b - a, "h": 48, "clase": "nodo-servicio", "titulo": _corto(x["svc"], largo),
                      "sub": _corto(x["var"], largo + 2),
                      "url": url_for("ver_programa", svc=x["svc"]) if hay_programa else ""})
        lineas.append(_curva(x2, y_sec, a, y[i]))
        por_maquina.setdefault(x["ct"], []).append(i)
    for ct, filas in por_maquina.items():
        a, b = col["maquina"]
        ym = sum(y[i] for i in filas) / len(filas)
        m = arbol["maquinas"].get(ct)
        cajas.append({"x": a, "y": ym - 24, "w": b - a, "h": 48, "clase": "nodo-maquina",
                      "titulo": _corto(m["texto"] if m else ct or "—", largo),
                      "sub": _corto((m or {}).get("nombre") or (m or {}).get("nodo") or "", largo),
                      "url": url_for("maquina", destino=ct) if m else ""})
        for i in filas:
            lineas.append(_curva(col["servicio"][1], y[i], a, ym))
    return {"alto": int(alto), "ancho": round(ANCHO * k), "cajas": cajas, "lineas": lineas, "filas": servicios}


# ── 0.8.14 (I2): el mapa de tres columnas de Infraestructura, Servicios y Claves SSH ─────────────────────────────
RH, BH, W3, X3, ANCHO3 = 62, 48, 232, (12, 322, 632), 880


def grafo3(cols: list, aristas: list, sel: str = "") -> dict:
    """Tres columnas de cajas unidas por cables. Cada caja: {key, t, sub, est (grave | leve | ok), url}. Cada columna se
    centra en el alto de la más larga. -> {alto, ancho, cajas: [...], lineas: [d]}"""
    filas = max([len(c) for c in cols] + [1])
    pos, cajas = {}, []
    for i, col in enumerate(cols):
        for j, n in enumerate(col):
            y = 14 + (j + (filas - len(col)) / 2) * RH + BH / 2
            pos[n["key"]] = (X3[i], y)
            cajas.append({**n, "x": X3[i], "y": round(y - BH / 2, 1), "w": W3, "h": BH, "cy": round(y, 1),
                          "titulo": _corto(n["t"], 19), "subt": _corto(n.get("sub") or "", 26),
                          "sel": n["key"] == sel})
    lineas = []
    for a_, b_ in aristas:
        if a_ in pos and b_ in pos:
            (x1, y1), (x2, y2) = pos[a_], pos[b_]
            lineas.append(f"M{x1 + W3} {round(y1, 1)} C {x1 + W3 + 40} {round(y1, 1)} {x2 - 40} {round(y2, 1)} {x2} {round(y2, 1)}")
    return {"alto": int(filas * RH + 22), "ancho": ANCHO3, "cajas": cajas, "lineas": lineas}


def mapa_infra(arbol: dict, nv: dict, sel: str = "", url_sel=None) -> dict:
    """Nodo (o «SSH directo») → máquina → servicio, con el color de lo peor de cada rama. Y el mismo árbol en lista
    para el móvil. `url_sel(key)` da el enlace de cada caja (marcarla y ver su detalle)."""
    url_sel = url_sel or (lambda k: url_for("infraestructura", vista="mapa", sel=k))
    raices, maquinas, servicios, aristas, arbol_lista = [], [], [], [], []
    grupos = [(f"nodo:{n['nombre']}", n["nombre"], "Proxmox" if n["conectado"] else "sin conectar", n["maquinas"])
              for n in arbol["nodos"]]
    sueltas = arbol["sin_nodo"] + arbol["otras"]
    if sueltas:
        grupos.append(("nodo:", "SSH directo", "sin Proxmox", sueltas))
    for key, texto, sub, ms in grupos:
        est = nv.get(key, "ok") if key != "nodo:" else _peor3([nv.get(f"maq:{m['clave']}", "ok") for m in ms])
        raices.append({"key": key, "t": texto, "sub": sub, "est": est, "url": url_sel(key)})
        hijos = []
        for m in ms:
            mk = f"maq:{m['clave']}"
            maquinas.append({"key": mk, "t": m["texto"], "sub": m.get("nombre") or m.get("host") or "",
                             "est": nv.get(mk, "ok"), "url": url_sel(mk)})
            aristas.append((key, mk))
            nietos = []
            for p in m["programas"]:
                sk = f"svc:{p['svc']}"
                if sk not in [s["key"] for s in servicios]:
                    servicios.append({"key": sk, "t": p["svc"], "sub": f"{len(p['secretos'])} secreto(s)",
                                      "est": nv.get(sk, "ok"), "url": url_sel(sk)})
                aristas.append((mk, sk))
                nietos.append({"key": sk, "t": p["svc"], "sub": "servicio", "est": nv.get(sk, "ok"), "url": url_sel(sk)})
            hijos.append({**maquinas[-1], "hijos": nietos})
        arbol_lista.append({**raices[-1], "hijos": hijos})
    return {**grafo3([raices, maquinas, servicios], aristas, sel), "lista": arbol_lista,
            "pies": ["Nodo o SSH directo", "Máquina", "Servicio"]}


def mapa_servicios(arbol: dict, progs: list, nv: dict, secretos: list) -> dict:
    """0.8.14 (I2): Servicios › Ver como mapa. Máquina → servicio → secretos que recibe; un secreto compartido sale una
    vez, con un cable a cada servicio. Cada caja abre su ficha. En el móvil, árbol servicio → secretos."""
    import datetime
    from . import pendiente as PEN
    hoy = datetime.date.fromtimestamp(A.ahora())
    por_nombre = {s["nombre"]: s for s in secretos}
    de_svc = {p["svc"]: p["secretos"] for m in arbol["maquinas"].values() for p in m["programas"]}
    maqs, svcs, secs, aristas, lista = [], [], [], [], []
    vistos_m, vistos_s = set(), set()
    for p in progs:
        ct = str(p["ct"])
        mk, sk = f"maq:{ct}", f"svc:{p['servicio']}"
        if mk not in vistos_m:
            vistos_m.add(mk)
            m = arbol["maquinas"].get(ct)
            maqs.append({"key": mk, "t": m["texto"] if m else ct, "sub": (m or {}).get("nombre") or "",
                         "est": nv.get(mk, "ok"), "url": url_for("maquina", destino=ct) if m else "#"})
        svcs.append({"key": sk, "t": p["servicio"], "sub": f"{p['secretos']} secreto(s)", "est": p["nivel"],
                     "url": url_for("ver_programa", svc=p["servicio"])})
        aristas.append((mk, sk))
        hijos = []
        for n in de_svc.get(p["servicio"], []):
            k = f"sec:{n}"
            s = por_nombre.get(n)
            est = PEN.nivel_secreto(s, hoy) if s else "grave"
            if k not in vistos_s:
                vistos_s.add(k)
                secs.append({"key": k, "t": n, "sub": f"{len(s['destinos'])} destino(s)" if s else "no existe",
                             "est": est, "url": url_for("ver_secreto", nombre=n)})
            aristas.append((sk, k))
            hijos.append({"key": k, "t": n, "sub": "secreto", "est": est, "url": url_for("ver_secreto", nombre=n)})
        lista.append({**svcs[-1], "sub": maqs[-1]["t"] if maqs else "", "hijos": hijos})
    return {**grafo3([maqs, svcs, secs], aristas), "lista": lista, "pies": ["Máquina", "Servicio", "Secretos"]}


def detalle_caja(arbol: dict, sel: str, nv: dict, todo: list) -> dict | None:
    """El detalle de una caja del mapa: qué es, su estado, lo pendiente suyo y lo que tiene dentro."""
    from . import pendiente as PEN
    tipo, _, clave = sel.partition(":")
    items = [x for x in todo if x["en"] == sel]
    if tipo == "maq" and clave in arbol["maquinas"]:
        m = arbol["maquinas"][clave]
        return {"titulo": m["texto"] + (f" · {m['nombre']}" if m.get("nombre") else ""), "est": nv.get(sel, "ok"),
                "estado": INF.ESTADOS.get(m["estado"], ("", ""))[0], "pend": PEN.visibles(items),
                "abrir": url_for("maquina", destino=clave), "abrir_texto": "Abrir la máquina",
                "dentro": [{"t": p["svc"], "url": url_for("ver_programa", svc=p["svc"]),
                            "est": nv.get(f"svc:{p['svc']}", "ok")} for p in m["programas"]]}
    if tipo == "svc" and clave in A.despliegues():
        ct = str(A.despliegues()[clave]["ct"])
        m = arbol["maquinas"].get(ct) or {}
        return {"titulo": clave, "est": nv.get(sel, "ok"), "estado": f"en {m.get('texto', ct)}",
                "pend": PEN.visibles(items) + [x for x in items if x["clave"] == "svc_sin_comparar"],
                "abrir": url_for("ver_programa", svc=clave), "abrir_texto": "Abrir el servicio",
                "dentro": [{"t": n, "url": url_for("ver_secreto", nombre=n), "est": "ok"}
                           for p in m.get("programas", []) if p["svc"] == clave for n in p["secretos"]]}
    if tipo == "nodo":
        n = INF.buscar_nodo(arbol, clave) if clave else None
        ms = n["maquinas"] if n else arbol["sin_nodo"] + arbol["otras"]
        return {"titulo": n["nombre"] if n else "SSH directo",
                "est": nv.get(sel, "ok") if n else _peor3([nv.get(f"maq:{m['clave']}", "ok") for m in ms]),
                "estado": ("conectado" if n["conectado"] else "sin conectar") if n else "máquinas sin Proxmox",
                "pend": [], "abrir": url_for("nodos_web.nodo", nodo=n["nombre"]) if n else "",
                "abrir_texto": "Abrir el nodo",
                "dentro": [{"t": m["texto"], "url": url_for("infraestructura", vista="mapa", sel=f"maq:{m['clave']}"),
                            "est": nv.get(f"maq:{m['clave']}", "ok")} for m in ms]}
    return None


def _peor3(niveles: list) -> str:
    return "grave" if "grave" in niveles else "leve" if "leve" in niveles else "ok"


# ── Páginas ──────────────────────────────────────────────────────────────────
@bp.get("/buscar")
def buscar():
    """Lo que hay en la cabecera (Ctrl+K): servicios, máquinas y secretos por nombre (y, los secretos, por lo que
    mira «Buscar» de Secretos: programas, máquinas, variables, nota y panel). Nunca un valor."""
    q = request.args.get("q", "").strip()[:100]
    servicios = maquinas = secretos = []
    if q:
        a = A.arbol()
        nombres = {k: str(m.get("nombre") or "") for k, m in a["maquinas"].items()}
        servicios = [{"svc": svc, "texto": a["maquinas"].get(str(d["ct"]), {}).get("texto", str(d["ct"]))}
                     for svc, d in sorted(A.despliegues().items())
                     if A.casa_busqueda(q, A.plano(f"{svc} {d['ct']} {nombres.get(str(d['ct']), '')}"))][:MAX_RESULTADOS]
        maquinas = [m for k, m in sorted(a["maquinas"].items(), key=lambda kv: INF.orden(kv[0]))
                    if A.casa_busqueda(q, A.plano(f"{m['texto']} {k} {m.get('nombre') or ''} {m.get('nodo') or ''} "
                                                   f"{m.get('host') or ''}"))][:MAX_RESULTADOS]
        secretos = [s for s in A.secretos() if A.casa_busqueda(q, A.texto_de_busqueda(s, nombres))][:MAX_RESULTADOS]
    return render_template("buscar.html", q=q, servicios=servicios, maquinas=maquinas, secretos=secretos,
                           ESTADOS=INF.ESTADOS)


@bp.get("/claves-ssh")
def claves_ssh():
    """0.17.0: tres apartados (`ver`). «Quién entra» (el de entrada): cada clave que dejan entrar las máquinas, por su nombre.
    «De los servicios»: las que guarda la bóveda (SSH y WireGuard), como en la 0.8.14 (por máquina, con las pestañas de
    estado, o en mapa), y las privadas que están en las máquinas y la bóveda no guarda. «La de la bóveda»: con la que entra
    ella (destinos_web.clave_entrada_pagina la rota)."""
    import datetime
    from . import pendiente as PEN
    hoy = datetime.date.fromtimestamp(A.ahora())
    claves = [s for s in A.secretos() if s["tipo"] in TIPOS_CLAVE]
    nv = {s["nombre"]: PEN.nivel_secreto(s, hoy) for s in claves}
    nivel = PEN.estado_valido(request.args.get("nivel", ""))
    vista = "mapa" if request.args.get("vista") == "mapa" else "lista"
    sel = request.args.get("sel", "")[:120]
    ver = A.apartado(("entra", "servicios", "boveda"))
    if nivel or vista == "mapa":                    # los enlaces de antes (y los del Resumen) filtran las que guarda la bóveda
        ver = "servicios"
    cuentas = PEN.cuentas(claves, lambda s: nv[s["nombre"]])
    vis = [s for s in claves if not nivel or nv[s["nombre"]] == nivel]
    maquinas = A.arbol()["maquinas"]
    texto = lambda k: maquinas[k]["texto"] if k in maquinas else k           # noqa: E731
    grupos: dict = {}
    sin = []
    for s in vis:
        if not s["destinos"]:
            sin.append(s)
        for d in s["destinos"]:
            ct = str(d.get("ct") or "")
            grupos.setdefault(ct, []).append({"secreto": s["nombre"], "est": nv[s["nombre"]], "como": _como(d),
                                              "servicio": d.get("servicio") or "", "huella": s.get("huella_publica")})
    lista = [{"clave": k, "texto": texto(k), "conocida": k in maquinas, "accesos": v}
             for k, v in sorted(grupos.items(), key=lambda kv: (len(kv[0]), kv[0]))]
    mapa = detalle = None
    if vista == "mapa":
        mapa = _mapa_claves(vis, nv, texto, sel)
        nombre = sel.partition(":")[2] if sel.startswith("clave:") else ""
        s = next((x for x in claves if x["nombre"] == nombre), None)
        if s:
            detalle = {"titulo": s["nombre"], "est": nv[s["nombre"]], "s": s,
                       "accesos": [{"maquina": texto(str(d.get("ct") or "")), "ct": str(d.get("ct") or ""),
                                    "como": _como(d)} for d in s["destinos"]]}
    cuando, cruce = _quien_entra(claves, texto)
    from . import claves_fuera as CF
    fuera = [{**c, "texto": f"el nodo {c['lugar'][5:]}" if c["lugar"].startswith("nodo:") else texto(c["lugar"])}
             for c in CF.cargar(A.cfg().estado)]
    todas = [_para_ver(c) for c in (cruce or {}).get("claves", [])]
    sueltas = [c for c in todas if c["privadas"] and not (c["boveda"] or c["es_entrada"] or c["fuera"])]
    for c in sueltas:
        c["servicios"] = sorted({p["svc"] for x in c["privadas"] if x["lugar"] in maquinas
                                 for p in maquinas[x["lugar"]]["programas"]})[:3]
    return render_template("claves_ssh.html", claves=claves, lista=lista, sin=sin, nivel=nivel, vista=vista, ver=ver,
                           cuentas=cuentas, mapa=mapa, detalle=detalle, sel=sel, cruce=cruce, cruce_cuando=cuando,
                           fuera=fuera, entran=[c for c in todas if c["entra"]], sueltas=sueltas,
                           de_la_boveda=[c for c in todas if c["es_entrada"]])


def que_entran_en(lugar: str) -> list:
    """0.17.0: las claves que dejan entrar en una máquina, con su nombre, y cómo entran (`aqui`)."""
    claves = [s for s in A.secretos() if s["tipo"] in TIPOS_CLAVE]
    _, cruce = _quien_entra(claves, lambda k: k)
    out = [{**c, "aqui": [e for e in c["entra"] if e["lugar"] == lugar]} for c in (cruce or {}).get("claves", [])]
    return [c for c in out if c["aqui"]]


def _para_ver(c: dict) -> dict:
    return {**c, "sitios": len({e["lugar"] for e in c["entra"]}), "usuarios": sorted({e["usuario"] for e in c["entra"]})}


@bp.post("/claves-ssh/conocida")
@A.requiere_desbloqueo
def clave_conocida():
    """0.17.0: «Es mía» (o «Ya no es mía»): apunta en el estado de la bóveda que esa huella se conoce. No toca ninguna máquina. Solo
    vale para una clave de las que se vieron: no se apunta una huella cualquiera que venga en el formulario."""
    import datetime
    from . import claves_conocidas as CC
    huella = request.form.get("huella", "")
    claves = [s for s in A.secretos() if s["tipo"] in TIPOS_CLAVE]
    c = next((x for x in (_quien_entra(claves, lambda k: k)[1] or {}).get("claves", []) if x["huella"] == huella), None)
    if c is None or not c["entra"]:
        raise A.S.EntradaInvalida("Esa clave no está entre las que se vieron la última vez: vuelve a mirar.")
    if request.form.get("es_mia") == "1":
        nombre = CC.nombre_limpio(request.form.get("nombre", "")) or c["nombre"]
        if not nombre:
            raise A.S.EntradaInvalida("Ponle un nombre (hasta 60 caracteres): es como la verás a partir de ahora.")
        CC.marcar(A.cfg().estado, huella, nombre, datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), A.por())
        A.auditar("clave-conocida", huella=huella, nombre=nombre)
    elif CC.olvidar(A.cfg().estado, huella):
        A.auditar("clave-desconocida", huella=huella)
    return redirect(url_for("vistas_web.claves_ssh"))


def cifra_claves(claves: list, hoy) -> dict:
    """0.16.2: la cifra de «Claves SSH» del Resumen. Cuenta las que guarda la bóveda y las que se vieron en las máquinas (una vez
    cada una, por su huella). `sin_mirar`: nadie lo ha mirado nunca, y «0 · al día» no era verdad. `sin_nivel`: lo que hay
    que ver está en «Quién entra», así que el enlace no filtra por estado (eso es de las que guarda la bóveda)."""
    from . import pendiente as PEN
    c = PEN.cuentas(claves, lambda s: PEN.nivel_secreto(s, hoy))
    suyas = c["grave"] + c["leve"]
    _, cruce = _quien_entra(claves, lambda k: k)
    if cruce is None:
        return {**c, "sin_mirar": True, "sin_nivel": not suyas}
    for k in cruce["claves"]:
        if not k["boveda"]:
            c[""] += 1
            c[k["est"]] += 1
    return {**c, "sin_nivel": not suyas}


def _quien_entra(claves: list, texto) -> tuple:
    """0.9.1: lo último que contestaron las máquinas (`claves_listar`), cruzado con las claves de la bóveda y con su
    clave de entrada. -> (cuándo, cruce) o ("", None) si no se ha mirado nunca."""
    from . import nodos_conexion as NC
    from . import quien_entra as QE
    cuando, lugares = QE.cargar(A.cfg().estado)
    if not cuando:
        return "", None
    secretos: dict = {}
    for s in claves:
        if s.get("huella_publica", "").startswith("SHA256:"):
            secretos.setdefault(s["huella_publica"], []).append(s["nombre"])
    pub = NC.publica(A.cfg().estado)
    entrada = {NC.huella(pub.split()[1])} if pub else set()
    nombres = lambda k: (f"el nodo {k[5:]}" if k.startswith("nodo:") else texto(k))      # noqa: E731
    from . import claves_conocidas as CC
    from . import claves_fuera as CF
    return cuando, QE.cruzar(lugares, secretos, entrada, nombres, CF.por_huella(CF.cargar(A.cfg().estado)),
                             CC.cargar(A.cfg().estado))


@bp.post("/claves-ssh/mirar")
@A.requiere_desbloqueo
def claves_ssh_mirar():
    """0.9.1: «Mirar las claves de las máquinas»: `claves_listar` (nivel lectura) en cada nodo, guest encendido y
    destino. Solo huellas, usuarios y rutas: ningún contenido de una clave sale de las máquinas."""
    import datetime
    import json
    from . import quien_entra as QE
    r = A.motor().quien_entra()
    if r.ok:
        try:
            lugares = json.loads(r.texto.strip().splitlines()[-1]).get("lugares")
        except (ValueError, IndexError, AttributeError):
            lugares = None
        if isinstance(lugares, dict):
            limpio = QE.guardar(A.cfg().estado, lugares,
                                datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))
            A.anotar_niveles({k: v.get("nivel") for k, v in limpio.items()})
            A.auditar("claves-mirar", lugares=str(len(limpio)))
            return redirect(url_for("vistas_web.claves_ssh"))       # 0.17.0: a la lista, que ya dice quién no contestó
    return render_template("resultado.html", titulo="Mirar las claves", ok=False,
                           texto=(r.texto or "el motor no contestó")[-300:], volver=url_for("vistas_web.claves_ssh")), 502


PRIVADA = ("clave_ssh", "wireguard")


def _como(d: dict) -> str:
    f, u, r = str(d.get("formato") or ""), str(d.get("usuario") or ""), str(d.get("ruta") or d.get("env") or "")
    if f in ("authorized_keys", "authorized_keys_anadir"):
        return "autoriza la pública" + (f" a {u}" if u else "")
    if f == "clave_ssh":
        return f"la privada en {r}" if r else "la privada"
    if f == "wireguard_par":
        return "la pública en un [Peer]"
    if f == "wireguard":
        return "la privada del [Interface]"
    return f or "en el fichero del servicio"


def _mapa_claves(claves: list, nv: dict, texto, sel: str) -> dict:
    """Dónde está la privada (o «solo en la bóveda») → clave → dónde entra, y como quién."""
    izq, centro, der, aristas, arbol_lista = [], [], [], [], []
    url = lambda k: url_for("vistas_web.claves_ssh", vista="mapa", sel=k)         # noqa: E731
    for s in claves:
        ck = f"clave:{s['nombre']}"
        est = nv[s["nombre"]]
        privadas = [d for d in s["destinos"] if str(d.get("formato") or "") in PRIVADA]
        entradas = [d for d in s["destinos"] if str(d.get("formato") or "") not in PRIVADA]
        centro.append({"key": ck, "t": s["nombre"], "sub": "WireGuard" if s["tipo"] == "wireguard" else "SSH",
                       "est": est, "url": url(ck)})
        origen = [f"p:{d.get('ct')}" for d in privadas] or ["p:"]
        for o in origen:
            if o not in [x["key"] for x in izq]:
                izq.append({"key": o, "t": texto(o[2:]) if o != "p:" else "Solo en la bóveda",
                            "sub": "la privada" if o != "p:" else "no se entrega", "est": "ok", "url": url(ck)})
            aristas.append((o, ck))
        hijos = []
        for d in entradas:
            ek = f"e:{d.get('ct')}"
            if ek not in [x["key"] for x in der]:
                der.append({"key": ek, "t": texto(str(d.get("ct") or "")), "sub": str(d.get("usuario") or ""),
                            "est": "ok", "url": url_for("maquina", destino=str(d.get("ct") or "")) if d.get("ct") else url(ck)})
            aristas.append((ck, ek))
            hijos.append({"key": ek, "t": texto(str(d.get("ct") or "")), "sub": _como(d), "est": est, "url": der[-1]["url"]})
        arbol_lista.append({**centro[-1], "hijos": hijos})
    # el color de cada máquina, el peor de las claves que tocan
    peor: dict = {}
    for a_, b_ in aristas:
        c = a_ if a_.startswith("clave:") else b_
        o = b_ if c == a_ else a_
        peor[o] = _peor3([peor.get(o, "ok"), nv[c.partition(":")[2]]])
    for x in izq + der:
        x["est"] = peor.get(x["key"], "ok")
    return {**grafo3([izq, centro, der], aristas, sel), "lista": arbol_lista,
            "pies": ["Dónde está la privada", "Clave", "Dónde entra"]}


@bp.get("/dependencias")
def dependencias():
    """0.8.14 (I2): el mapa de cada secreto está en su ficha. `/dependencias?secreto=X` lleva a ella."""
    elegido = request.args.get("secreto", "")
    if elegido and any(s["nombre"] == elegido for s in A.secretos()):
        return redirect(url_for("ver_secreto", nombre=elegido))
    return redirect(url_for("lista_secretos"))


@bp.get("/operaciones")
def operaciones():
    """0.8.14 (I2): Operaciones se fusiona con el Resumen."""
    return redirect(url_for("inicio") + "#pendiente")


@bp.get("/miembros")
def miembros():
    """Quién puede entrar y qué puede hacer (boveda/roles.py). Lo que cambia algo está en miembros_web.py."""
    from . import llaves as LL
    from . import roles as RO
    cfg = A.cfg()
    usuarios = []
    if cfg.acceso == "clave":
        alm = A.ext("acceso")
        pendientes = alm.con_enlace()
        for u in alm.usuarios():
            f = alm.ficha(u) or {}
            usuarios.append({"nombre": u, "passkeys": len(f.get("passkeys") or []),
                             "contrasena": bool(f.get("tiene_contrasena")), "sesiones": f.get("sesiones", 0),
                             "yo": u == g.get("quien"), "rol": f.get("rol", RO.PROPONER), "enlace": u in pendientes,
                             "frase": LL.sobre(cfg.estado, u) is not None})
    testigos = A.ext("agentes").testigos()
    ver = A.apartado(("personas", "agentes"))
    # Quién es cada agente y desde dónde entra, solo para quien los gestiona y con la bóveda abierta, como en su página de antes.
    suyos = ver == "agentes" and A.puede(RO.ADMINISTRAR) and A.desbloqueada()
    return render_template("miembros.html", usuarios=usuarios, logins=list(cfg.logins), modo=cfg.acceso, ver=ver,
                           n_personas=len(usuarios) if cfg.acceso == "clave" else len(cfg.logins),
                           tokens=sum(not t.get("revocado") for t in testigos), testigos=testigos if suyos else [],
                           codigos=A.ext("agentes").codigos() if suyos else [], canal=A.ext("canal_lan").estado() if suyos else {},
                           RO=RO, gestiona=cfg.acceso == "clave" and A.puede(RO.ADMINISTRAR))


@bp.get("/configuracion")
def configuracion():
    return render_template("configuracion.html")
