"""Las pantallas nuevas de la 0.8 (prototipo «Bóveda 4»): Buscar, Claves SSH, Dependencias, Operaciones, Miembros y
Configuración. Solo LEEN lo que la bóveda ya tiene (el mapa, el árbol de la infraestructura, el diario, la caché de
simulaciones); las acciones siguen en sus páginas de siempre, con su simulación y su confirmación en el servidor.

Ninguna enseña un valor: de un secreto salen su nombre, su tipo, sus destinos y, de una clave, la pública y su huella.
"""
from __future__ import annotations

from flask import Blueprint, g, render_template, request, url_for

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


def secreto_mas_compartido(secretos: list) -> dict | None:
    con_destinos = [s for s in secretos if s["destinos"]]
    if not con_destinos:
        return None
    return max(con_destinos, key=lambda s: (len({(d.get("servicio"), str(d.get("ct"))) for d in s["destinos"]}),
                                            -ord(s["nombre"][0])))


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
        maquinas = [m for k, m in sorted(a["maquinas"].items(), key=lambda kv: INF._orden(kv[0]))
                    if A.casa_busqueda(q, A.plano(f"{m['texto']} {k} {m.get('nombre') or ''} {m.get('nodo') or ''} "
                                                   f"{m.get('host') or ''}"))][:MAX_RESULTADOS]
        secretos = [s for s in A.secretos() if A.casa_busqueda(q, A.texto_de_busqueda(s, nombres))][:MAX_RESULTADOS]
    return render_template("buscar.html", q=q, servicios=servicios, maquinas=maquinas, secretos=secretos,
                           ESTADOS=INF.ESTADOS)


@bp.get("/claves-ssh")
def claves_ssh():
    """Las claves que guarda la bóveda (SSH y WireGuard): su pública, su huella y a dónde van. Y la clave con la que
    entra la propia bóveda, que se rota en Destinos."""
    claves = [s for s in A.secretos() if s["tipo"] in TIPOS_CLAVE]
    accesos = []
    for s in claves:
        for d in s["destinos"]:
            accesos.append({"secreto": s["nombre"], "ct": str(d.get("ct") or ""), "servicio": d.get("servicio") or "",
                            "formato": str(d.get("formato") or ""), "usuario": str(d.get("usuario") or ""),
                            "ruta": str(d.get("ruta") or d.get("env") or "")})
    return render_template("claves_ssh.html", claves=claves, accesos=accesos)


@bp.get("/dependencias")
def dependencias():
    lista = A.secretos()
    con_destinos = [s for s in lista if s["destinos"]]
    elegido = request.args.get("secreto", "")
    s = next((x for x in con_destinos if x["nombre"] == elegido), None) or secreto_mas_compartido(lista)
    mapa = diagrama(s, A.arbol()) if s else None
    orden = sorted(con_destinos, key=lambda x: (-len(x["destinos"]), x["nombre"]))
    return render_template("dependencias.html", s=s, mapa=mapa, opciones=orden)


@bp.get("/operaciones")
def operaciones():
    """Qué cambios llegaron a cada máquina, por fases: lo que está a medias, las diferencias detectadas, lo que nunca
    se comprobó y la última verificación. El detalle técnico (versión, huellas, listas) sigue en Diagnóstico."""
    a = A.arbol()
    abiertas = A.ext("diario").abiertas()
    maquinas = list(a["maquinas"].values())
    diferencias = [m for m in maquinas if m["estado"] in ("cambios", "error")]
    sin_comprobar = [m for m in maquinas if m["estado"] == "sin_ensayar"]
    al_dia = [m for m in maquinas if m["estado"] in ("al_dia", "entregado")]
    pendientes = []
    if A.desbloqueada():
        pendientes = [p for p in A.ext("agentes").propuestas() if p["estado"] == "pendiente"]
    return render_template("operaciones.html", abiertas=abiertas, diferencias=diferencias,
                           sin_comprobar=sin_comprobar, al_dia=al_dia, total=len(maquinas),
                           verificacion=A.ext("verificacion").get("todo"), ocupado=A.motor().ocupado(),
                           avisos=A.avisos_rapidos(a), pendientes=pendientes, ESTADOS=INF.ESTADOS)


@bp.get("/miembros")
def miembros():
    """Quién puede entrar. La bóveda no tiene roles: quien entra y desbloquea con la frase puede todo."""
    cfg = A.cfg()
    usuarios = []
    if cfg.acceso == "clave":
        alm = A.ext("acceso")
        for u in alm.usuarios():
            f = alm.ficha(u) or {}
            usuarios.append({"nombre": u, "passkeys": len(f.get("passkeys") or []),
                             "contrasena": bool(f.get("tiene_contrasena")), "sesiones": f.get("sesiones", 0),
                             "yo": u == g.get("quien")})
    testigos = [t for t in A.ext("agentes").testigos() if not t.get("revocado")]
    return render_template("miembros.html", usuarios=usuarios, logins=list(cfg.logins), modo=cfg.acceso,
                           tokens=len(testigos))


@bp.get("/configuracion")
def configuracion():
    return render_template("configuracion.html")
