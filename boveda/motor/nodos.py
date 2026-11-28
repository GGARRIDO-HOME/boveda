"""Los nodos conectados, desde el motor (0.5): comprobar que la orden forzada contesta y mandar la configuración
firmada. Lo llama la web (página «Nodos») como proceso hijo, como cualquier otra herramienta del motor.

    python -I -B -m boveda.motor.nodos comprobar NODO
    SOPS_AGE_KEY=… python -I -B -m boveda.motor.nodos configurar NODO
    python -I -B -m boveda.motor.nodos inventario NODO          (0.5: JSON con sus CT y VM)
    python -I -B -m boveda.motor.nodos buscar NODO GUEST        (0.5: JSON con sus ficheros con aspecto de secretos)

`comprobar` es de solo lectura (`cerrojo_leer` en el nodo: contesta si la clave, la huella y la orden forzada están
bien). `configurar` firma con la clave de firma de la bóveda y manda lo que sale del registro de ahora.

Códigos: 0 bien · 1 el nodo no contesta o no acepta (con el motivo, sin valores) · 2 petición no válida.
"""
from __future__ import annotations

import json
import re
import sys

from ..conectores import elegir
from ..conectores import operaciones as op
from . import datos as _datos


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    buscar = len(args) == 3 and args[0] == "buscar" and re.fullmatch(r"[0-9]{1,9}", args[2])
    if not buscar and (len(args) != 2 or args[0] not in ("comprobar", "configurar", "inventario")) \
            or not _datos.NODO_OK.match(args[1]):
        print("uso: python -m boveda.motor.nodos comprobar|configurar|inventario NODO · buscar NODO GUEST")
        return 2
    accion, nodo = args[0], args[1]
    try:
        try:
            topo = _datos.datos().topologia
        except _datos.ErrorDatos:
            topo = _datos.Topologia()
        c = elegir.conector(topo)
        if not isinstance(c, elegir.OrdenFirmada) or nodo not in c.conexiones:
            print(f"el nodo {nodo} no está conectado: conéctalo en «Nodos»")
            return 1
        if accion == "inventario":
            print(json.dumps({"guests": c.inventario(nodo)}, sort_keys=True))
            return 0
        if accion == "buscar":
            ficheros = c.buscar(op.Lugar(nodo, args[2]))
            print(json.dumps({"ficheros": [[r, t, f] for r, t, f in ficheros]}, sort_keys=True))
            return 0
        if accion == "comprobar":
            try:
                c.cerrojo_leer(c.lugar_nodo(nodo))
            except op.NoExiste:
                pass                                  # sin cerrojo: el nodo contestó, que es lo que se comprueba
            print(f"el nodo {nodo} contesta por su orden forzada")
            return 0
        confirmacion = c.asegurar_configuracion(nodo)
        if confirmacion is None:
            print("hace falta la bóveda desbloqueada para firmar la configuración")
            return 1
        print(f"el nodo {nodo} aceptó la configuración ({confirmacion})")
        return 0
    except op.ErrorConexion as e:
        print(f"no llego al nodo {nodo}: {e}. ¿Pegaste la orden en su Shell y la IP es la buena?")
    except (op.ErrorOrden, _datos.ErrorDatos) as e:
        print(f"el nodo {nodo} no aceptó: {e}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
