"""0.18.0: la lista de Secretos por grupos: por el servicio que los recibe o por quien da la clave.

Eran 123 filas en once pantallas, y «Proveedores» otra página con las mismas claves en otro orden. Aquí solo se ordena lo que ya está
en el mapa: ni valores ni red. De quién es cada clave lo decide `proveedores.py`.

Un grupo: {id, titulo, sub, url, ver, filas: [{s, tambien, sitios, avisos}], nivel, tema}. Un secreto que usan dos servicios sale en los
dos, y en cada uno dice dónde más está.
"""
from __future__ import annotations

import re
import unicodedata

PEOR = {"grave": 2, "leve": 1, "ok": 0}
SUELTOS = "No van a ninguna máquina"


def _id(texto: str) -> str:
    t = unicodedata.normalize("NFKD", str(texto).lower())
    return "g-" + (re.sub(r"[^a-z0-9]+", "-", "".join(c for c in t if not unicodedata.combining(c))).strip("-") or "x")


def _peor(filas: list) -> str:
    return max((f["s"].get("nivel", "ok") for f in filas), key=lambda n: PEOR.get(n, 0), default="ok")


def _grupo(titulo: str, filas: list, sub: str = "", url: str = "", ver: str = "", tema: str = "", nota: str = "") -> dict:
    return {"id": _id(titulo), "titulo": titulo, "sub": sub, "url": url, "ver": ver, "tema": tema, "nota": nota, "filas": filas,
            "nivel": _peor(filas)}


def por_servicio(lista: list, maquinas: dict, url_de, proveedor: dict) -> list:
    """`maquinas`: {clave: texto}; `url_de(servicio, máquina)` -> dirección o «». Los destinos que no dicen de qué servicio son van por su
    máquina; los secretos sin destinos, al final y juntos."""
    def sitios(s: dict) -> list:
        vistos = {}
        for d in s["destinos"]:
            svc, ct = str(d.get("servicio") or ""), str(d.get("ct") or "")
            vistos.setdefault(svc or f"ct:{ct}", (svc, ct))
        return list(vistos.values())

    def nombre(svc: str, ct: str) -> str:
        return svc or maquinas.get(ct) or ct or "Sin máquina"
    grupos: dict = {}
    sueltos = []
    for s in lista:
        donde = sitios(s)
        for svc, ct in donde:
            otros = [nombre(*x) for x in donde if x != (svc, ct)]
            grupos.setdefault((svc, "" if svc else ct), {"ct": ct, "filas": []})["filas"].append(
                {"s": s, "tambien": otros, "proveedor": (proveedor.get(s["nombre"]) or {}).get("nombre", "")})
        if not donde:
            sueltos.append({"s": s, "tambien": [], "proveedor": (proveedor.get(s["nombre"]) or {}).get("nombre", "")})
    out = [_grupo(nombre(svc, ct or g["ct"]), g["filas"], maquinas.get(g["ct"], g["ct"]) if svc else "ficheros que no dicen de qué servicio son",
                  url_de(svc, g["ct"]), "Abrir el servicio" if svc else "Abrir la máquina")
           for (svc, ct), g in sorted(grupos.items(), key=lambda kv: (not kv[0][0], kv[0][0], len(kv[0][1]), kv[0][1]))]
    if sueltos:
        out.append(_grupo(SUELTOS, sueltos, "solo están en la bóveda"))
    return out


def por_proveedor(lista: list, r: dict, maquinas: dict, url_de) -> list:
    """`r`: proveedores.construir de TODOS los secretos (quién comparte una clave no depende de lo que se esté filtrando)."""
    por_nombre = {s["nombre"]: s for s in lista}
    out = []
    for t in r["temas"]:
        for p in t["proveedores"]:
            filas = [{"s": por_nombre[c["secreto"]], "proveedor": c["proveedor"], "propia": c["propia"], "compartida": c["compartida"],
                      "usan": [x["svc"] or maquinas.get(x["ct"]) or x["ct"] or "—" for x in c["usan"]]}
                     for c in p["claves"] if c["secreto"] in por_nombre]
            if filas:
                nota = (f"Una de sus claves es la que {p['nombre']} lleva dentro: quien la tiene puede administrarlo. Lo normal es dar una distinta "
                        "a cada servicio." if any(f["propia"] for f in filas) else "")
                varios = sum(f["compartida"] for f in filas)
                out.append(_grupo(p["nombre"], filas, f"{varios} compartida{'s' if varios > 1 else ''} entre varios" if varios else "",
                                  url_de(p["servicio"], ""), "Abrir el servicio", t["titulo"], nota))
    sin = [{"s": por_nombre[n], "proveedor": "", "propia": False, "compartida": False, "usan": por_nombre[n]["servicios"]}
           for n in r["sin"] if n in por_nombre]
    if sin:
        out.append(_grupo("Sin proveedor conocido", sin, "vienen de fuera y no se sabe de quién", tema="Por apuntar",
                          nota="Si alguna es de un proveedor, ábrela y escríbelo en «Datos»."))
    return out
