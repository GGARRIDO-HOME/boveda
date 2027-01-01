"""0.16.0: «Proveedores»: de quién es cada clave (LiteLLM, OpenRouter, GitHub…) y qué servicios la usan. La lógica, en
boveda/proveedores.py. Solo lee el mapa: no pregunta nada al proveedor, así que no sabe cuánto gasta cada uno.

Lo único que cambia algo es `poner`: escribe o quita el campo `proveedor` de un secreto."""
from flask import Blueprint, redirect, render_template, request, url_for

from . import app as A
from . import infra as INF
from . import mapa_texto as MT
from . import proveedores as P
from . import seguridad as S

bp = Blueprint("proveedores_web", __name__)
COMO = {"direccion": "por la dirección de su prueba o de su panel", "nombre": "por su nombre",
        "otra": "porque se prueba en la misma dirección que otra clave"}


def leer(texto) -> str:
    try:
        return P.validar_nombre(texto)
    except ValueError as e:
        raise S.EntradaInvalida(str(e)) from None


def sugeridos() -> list:
    """Lo que propone el campo: los conocidos y los servicios de aquí."""
    return sorted({c[0] for c in P.CONOCIDOS} | set(A.despliegues()), key=str.lower)


def para_la_ficha(nombre: str) -> dict:
    return {"proveedor": P.deducir(A.secretos(), A.despliegues()).get(nombre), "COMO": COMO, "proveedores": sugeridos()}


@bp.get("/proveedores")
def pagina():
    maquinas = A.arbol()["maquinas"]
    topologia = INF.leer_topologia(A.cfg().datos)
    programas = A.despliegues()
    r = P.construir(A.secretos(), programas)

    def sitio(x: dict) -> dict:
        """Cómo se llama y a dónde lleva un servicio, o la máquina si el destino no es de ninguno."""
        maquina = (maquinas.get(x["ct"]) or {}).get("texto") or (INF.etiqueta(x["ct"], topologia)[1] if x["ct"] else "—")
        url = (url_for("ver_programa", svc=x["svc"]) if x["svc"] in programas
               else url_for("maquina", destino=x["ct"]) if x["ct"] in maquinas else "")
        return {"texto": x["svc"] or maquina, "maquina": maquina if x["svc"] else "", "url": url}

    for t in r["temas"]:
        for p in t["proveedores"]:
            for c in p["claves"]:
                c["sitios"] = [sitio(x) for x in c["usan"]]
    vista = "servicio" if request.args.get("vista") == "servicio" else "proveedor"
    return render_template("proveedores.html", r=r, vista=vista, servicios=[{**s, **sitio(s)} for s in r["servicios"]])


@bp.post("/secretos/<nombre>/proveedor")
@A.requiere_desbloqueo
@A.escritura()
def poner(nombre):
    ficha, _ = A.buscar_secreto(nombre)
    cambios = {}
    if "proveedor" in request.form:
        cambios["proveedor"] = (ficha["proveedor"], leer(request.form.get("proveedor")))
    for campo, hoy in (("panel", ficha["panel_texto"]), ("nota", ficha["nota"])):       # 0.17.0
        if campo in request.form:
            cambios[campo] = (hoy, texto_de_ficha(request.form.get(campo, "")))
    cambios = {c: nuevo for c, (hoy, nuevo) in cambios.items() if nuevo != " ".join(hoy.split())}
    if cambios:
        def editar(t):
            for c, v in cambios.items():
                t = MT.marcar_campo(t, nombre, c, v) if v else MT.quitar_campo(t, nombre, c)
            return t
        with A.motor().escritor(f"web ficha {nombre} ({A.por()})"):
            A.motor().editar_mapa(editar)
        if "proveedor" in cambios:
            A.auditar("proveedor", secreto=nombre, proveedor=cambios["proveedor"] or "(lo deduce la bóveda)")
        if cambios.keys() - {"proveedor"}:
            A.auditar("secreto-ficha", secreto=nombre, campos=sorted(cambios.keys() - {"proveedor"}))
    return redirect(url_for("ver_secreto", nombre=nombre, ver="datos"))


def texto_de_ficha(v: str) -> str:
    """El panel o la nota de un secreto: una línea de texto que va EN CLARO en el mapa. No puede llevar un valor de la bóveda."""
    v = " ".join(v.split())
    if len(v) > 300 or any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise A.S.EntradaInvalida("Hasta 300 caracteres, en una línea.")
    if v and A.coincidencias_con_vault(v):
        raise A.S.EntradaInvalida("Ese texto lleva el valor de un secreto: aquí va en claro. No se guarda.")
    return v


@bp.get("/secretos/<nombre>/datos")
@A.requiere_desbloqueo
def editar(nombre):
    """0.17.0: proveedor, panel y nota, juntos en una hoja. Ni el valor ni los servicios."""
    ficha, _ = A.buscar_secreto(nombre)
    return render_template("secreto_datos.html", s=ficha, **para_la_ficha(nombre),
                           migas=[("Secretos", url_for("lista_secretos")), (nombre, url_for("ver_secreto", nombre=nombre, ver="datos"))])
