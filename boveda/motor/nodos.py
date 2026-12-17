"""Los nodos conectados, desde el motor (0.5): comprobar que la orden forzada contesta y mandar la configuración
firmada. Lo llama la web (página «Nodos») como proceso hijo, como cualquier otra herramienta del motor.

    python -I -B -m boveda.motor.nodos comprobar NODO
    SOPS_AGE_KEY=… python -I -B -m boveda.motor.nodos configurar NODO
    python -I -B -m boveda.motor.nodos inventario NODO          (0.5: JSON con sus CT y VM)
    python -I -B -m boveda.motor.nodos buscar NODO GUEST        (0.5: JSON con sus ficheros con aspecto de secretos)

`comprobar` es de solo lectura (`cerrojo_leer` en el nodo: contesta si la clave, la huella y la orden forzada están
bien). `configurar` firma con la clave de firma de la bóveda y manda lo que sale del registro de ahora.

0.7.1: NODO también puede ser un destino de «Destinos». `comprobar` e `inventario` le piden su inventario (versión del
receptor y contenedores Docker: JSON en `inventario`); `configurar` le manda su configuración firmada. Un destino en
modo libre no tiene receptor: `comprobar` lee el cerrojo por ssh directo y `configurar` no aplica.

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
    destino = False
    try:
        try:
            topo = _datos.datos().topologia
        except _datos.ErrorDatos:
            topo = _datos.Topologia()
        c = elegir.conector(topo)
        if not isinstance(c, elegir.OrdenFirmada) or not (nodo in c.conexiones or c.es_destino(nodo)):
            print(f"el nodo {nodo} no está conectado: conéctalo en «Nodos» (o dalo de alta en «Destinos»)")
            return 1
        if c.es_destino(nodo):
            destino = True
            return _destino(c, accion, nodo)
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
        if destino:
            print(f"no llego al destino {nodo}: {e}. ¿Pegaste en él la línea del alta (y no se retiró la clave) y la "
                  "dirección es la buena?")
        else:
            print(f"no llego al nodo {nodo}: {e}. ¿Pegaste la orden en su Shell y la IP es la buena?")
    except (op.ErrorOrden, _datos.ErrorDatos) as e:
        print(f"el {'destino' if destino else 'nodo'} {nodo} no aceptó: {e}")
    return 1


def _estado_corto(estado: str) -> str:
    """«Up 3 hours» -> «up»: la forma corta del inventario de un receptor."""
    p = (estado.split() or [""])[0].lower()
    return p if re.fullmatch(r"[a-z]{1,20}", p) else "desconocido"


def _destino(c, accion: str, nombre: str) -> int:
    """0.7.1: las mismas acciones sobre un destino (máquina SSH)."""
    if accion == "buscar":
        print("buscar en un destino llega en la 0.7.2 (Explorar)")
        return 2
    libre = nombre in c.libres.conexiones
    if accion == "configurar":
        if libre:
            print(f"{nombre} está en modo libre: no tiene receptor ni configuración que mandar")
            return 0
        confirmacion = c.asegurar_configuracion(nombre)
        if confirmacion is None:
            print("hace falta la bóveda desbloqueada para firmar la configuración")
            return 1
        print(f"el destino {nombre} aceptó la configuración ({confirmacion})")
        return 0
    if libre:
        try:
            c.cerrojo_leer(c.lugar_nodo(nombre))
        except op.NoExiste:
            pass
        if accion == "inventario":
            try:
                lista = c.contenedores(c.lugar(nombre))
                docker, estados = lista.docker, lista.estados
            except op.FalloComando:
                docker, estados = False, ()          # hay docker, pero ese usuario no puede usarlo
            print(json.dumps({"maquina": {"receptor": "", "docker": docker,
                                          "contenedores": [{"nombre": n, "estado": _estado_corto(e)}
                                                           for n, e in estados]}},
                             sort_keys=True))
        else:
            print(f"el destino {nombre} contesta por ssh (modo libre)")
        return 0
    inv = c.inventario_maquina(nombre)
    if accion == "inventario":
        print(json.dumps({"maquina": inv}, sort_keys=True))
    else:
        print(f"el destino {nombre} contesta por su receptor (versión {inv['receptor'] or '?'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
