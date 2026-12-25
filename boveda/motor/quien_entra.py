"""0.9.1: «quién entra dónde». Las claves SSH de cada máquina que alcanza la bóveda, de solo lectura y sin la identidad.

    python -I -B -m boveda.motor.quien_entra

Por cada nodo conectado: el propio nodo y cada CT encendido (y cada VM con el agente respondiendo) que permiten sus
límites; por cada destino, su máquina. De cada uno, `claves_listar` (nivel `lectura`): por usuario, sus claves
privadas (solo la huella, nunca el contenido) y las líneas de su authorized_keys (tipo, huella, opciones from= y
command=, comentario). Y el nivel que dice cada uno.

Salida: JSON {"lugares": {CLAVE: {"ok": true, "nivel", "privadas", "autorizadas"} | {"ok": false, "motivo"}}}, con
CLAVE la de la máquina en el árbol (número de guest, nombre de destino, o «nodo:NOMBRE»). Código 0 si ha podido mirar
(lo que no contesta va en su sitio); 1 sin datos. En un nodo, `sin_lista` si no pudo listar sus máquinas.
"""
from __future__ import annotations

import json
import sys

from ..conectores import elegir
from ..conectores import operaciones as op
from . import datos as _datos

MAX_LUGARES = 500


def _motivo(e: Exception) -> str:
    return f"{type(e).__name__}: {e}"[:200]


def _listar(c, lugar, nivel: str) -> dict:
    try:
        r = c.claves_listar(lugar)
    except Exception as e:  # noqa: BLE001 - lo que no contesta va en su sitio
        return {"ok": False, "motivo": _motivo(e), "nivel": nivel}
    return {"ok": True, "nivel": nivel, "privadas": r["privadas"], "autorizadas": r["autorizadas"]}


def mirar(c) -> dict:
    lugares: dict = {}
    maquinas = set(getattr(c, "maquinas", ()) or ())
    for n in sorted(getattr(c, "conexiones", {}) or {}):
        if len(lugares) >= MAX_LUGARES:
            break
        if n in maquinas:
            try:
                nivel = c.inventario_maquina(n).get("nivel", "")
            except Exception as e:  # noqa: BLE001
                lugares[n] = {"ok": False, "motivo": _motivo(e)}
                continue
            lugares[n] = _listar(c, op.Lugar(n, op.of.OBJETIVO_LOCAL), nivel)
            continue
        try:
            inv = c.inventario_nodo(n)
        except Exception as e:  # noqa: BLE001
            lugares[f"nodo:{n}"] = {"ok": False, "motivo": _motivo(e)}
            continue
        lugares[f"nodo:{n}"] = _listar(c, c.lugar_nodo(n), inv.get("nivel", ""))
        fallos = "; ".join(inv.get("fallos") or [])
        if fallos:
            lugares[f"nodo:{n}"]["sin_lista"] = f"no se sabe qué máquinas tiene en marcha: {fallos}"[:200]
        for g in inv["guests"]:
            if len(lugares) >= MAX_LUGARES:
                break
            if not g["permitido"] or g["estado"] == "stopped" or \
                    (g["estado"] == "running" and g["tipo"] == "vm" and g.get("agente") != "responde"):
                continue
            if g["estado"] != "running":
                # 0.9.10 (R1-01): si el nodo no sabe si está en marcha, se dice; antes desaparecía de la lista.
                lugares[g["id"]] = {"ok": False, "nivel": g.get("nivel", ""),
                                    "motivo": f"no se ha mirado: su nodo no sabe si está en marcha ({g['estado']})"}
                continue
            lugares[g["id"]] = _listar(c, op.Lugar(n, g["id"]), g.get("nivel", ""))
    libres = getattr(getattr(c, "libres", None), "conexiones", {}) or {}
    for n in sorted(libres):
        if len(lugares) >= MAX_LUGARES:
            break
        lugares[n] = _listar(c.libres, c.libres.lugar(n), "")     # sin receptor: no hay nivel (todo lo que da ssh)
    return {"lugares": lugares}


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args:
        print(json.dumps({"error": "uso: python -m boveda.motor.quien_entra"}, ensure_ascii=False))
        return 2
    try:
        topo = _datos.datos().topologia
    except _datos.ErrorDatos as e:
        print(json.dumps({"error": f"sin datos: {e}"}, ensure_ascii=False))
        return 1
    c = elegir.conector(topo)
    print(json.dumps(mirar(c), sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
