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
    nuevo = leer(request.form.get("proveedor"))
    if nuevo != ficha["proveedor"]:
        with A.motor().escritor(f"web proveedor {nombre} ({A.por()})"):
            A.motor().editar_mapa(lambda t: MT.marcar_campo(t, nombre, "proveedor", nuevo) if nuevo
                                  else MT.quitar_campo(t, nombre, "proveedor"))
        A.auditar("proveedor", secreto=nombre, proveedor=nuevo or "(lo deduce la bóveda)")
    return redirect(url_for("ver_secreto", nombre=nombre))
