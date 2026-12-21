"""Los nodos conectados, desde el motor (0.5): comprobar que la orden forzada contesta y mandar la configuración
firmada. Lo llama la web (página «Nodos») como proceso hijo, como cualquier otra herramienta del motor.

    python -I -B -m boveda.motor.nodos comprobar NODO
    SOPS_AGE_KEY=… python -I -B -m boveda.motor.nodos configurar NODO
    python -I -B -m boveda.motor.nodos inventario NODO          (0.5: JSON con sus CT y VM)
    python -I -B -m boveda.motor.nodos buscar NODO GUEST        (0.5: JSON con sus ficheros con aspecto de secretos)
    python -I -B -m boveda.motor.nodos explorar NODO [GUEST]    (0.7.2: servicios, ficheros y nombres de variables)

`comprobar` es de solo lectura (`cerrojo_leer` en el nodo: contesta si la clave, la huella y la orden forzada están
bien). `configurar` firma con la clave de firma de la bóveda y manda lo que sale del registro de ahora.

0.7.1: NODO también puede ser un destino de «Destinos». `comprobar` e `inventario` le piden su inventario (versión del
receptor y contenedores Docker: JSON en `inventario`); `configurar` le manda su configuración firmada. Un destino en
modo libre no tiene receptor: `comprobar` lee el cerrojo por ssh directo y `configurar` no aplica.

0.7.2, `explorar`: en un guest de un nodo (NODO GUEST) o en un destino (NODO solo), sus proyectos de docker compose y
unidades de systemd (`servicios`), sus ficheros con aspecto de secretos (`buscar`) y, de cada .env, los NOMBRES de sus
variables. Para sacar los nombres el motor lee el fichero (`leer_adoptar`); los valores no salen de este proceso.

0.7.4, `acceso NODO GUEST NOMBRE` («Darle acceso directo»): el nodo instala en su CT el receptor de una máquina, con
la clave de entrada de la bóveda. JSON con la versión del receptor y la clave de servidor del CT; darlo de alta en
«Destinos» lo hace la web.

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
    if args[:1] == ["acceso"]:
        return _acceso(args[1:])
    buscar = len(args) == 3 and args[0] in ("buscar", "explorar") and re.fullmatch(r"[0-9]{1,9}", args[2])
    if not buscar and (len(args) != 2 or args[0] not in ("comprobar", "configurar", "inventario", "explorar")) \
            or not _datos.NODO_OK.match(args[1]):
        print("uso: python -m boveda.motor.nodos comprobar|configurar|inventario|explorar NODO · buscar|explorar NODO "
              "GUEST")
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
            if len(args) == 3:
                print(f"{nodo} es un destino, no un nodo de Proxmox: no tiene guests")
                return 2
            return _destino(c, accion, nodo)
        if accion == "explorar":
            if len(args) != 3:
                print(f"en un nodo de Proxmox se explora un guest: explorar {nodo} GUEST")
                return 2
            print(json.dumps(explorar(c, op.Lugar(nodo, args[2])), sort_keys=True))
            return 0
        if accion == "inventario":
            print(json.dumps(c.inventario_nodo(nodo), sort_keys=True))     # 0.9.1: con el nivel del nodo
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


def _acceso(args: list) -> int:
    from .. import nodos_conexion as NC
    if len(args) != 3 or not _datos.NODO_OK.match(args[0]) or not re.fullmatch(r"[1-9][0-9]{0,8}", args[1]) \
            or not op.of.VALIDOS["destino"](args[2]):
        print("uso: python -m boveda.motor.nodos acceso NODO CT NOMBRE")
        return 2
    nodo, ct, nombre = args
    try:
        try:
            topo = _datos.datos().topologia
        except _datos.ErrorDatos:
            topo = _datos.Topologia()
        c = elegir.conector(topo)
        if not isinstance(c, elegir.OrdenFirmada) or nodo not in c.conexiones or c.es_destino(nodo):
            print(f"el nodo {nodo} no está conectado: conéctalo en «Nodos»")
            return 1
        pub = NC.publica(c.ruta_estado)
        if not pub:
            print("la bóveda no tiene clave de entrada")
            return 1
        print(json.dumps(c.dar_acceso(op.Lugar(nodo, ct), nombre, pub), sort_keys=True))
        return 0
    except op.ErrorConexion as e:
        print(f"no llego al nodo {nodo}: {e}")
    except op.ErrorOrden as e:
        print(f"el nodo {nodo} no dio acceso directo al CT {ct}: {e}")
    return 1


# ── 0.7.2: Explorar ─────────────────────────────────────────────────────────────────────────────────────────

VARIABLE = re.compile(r"(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]{0,127})[ \t]*=")
MAX_ENV_LEIDOS = 40          # .env de los que se sacan nombres en una exploración
MAX_VARIABLES = 300          # nombres por fichero


def es_env(ruta: str) -> bool:
    """¿Tiene forma de fichero de entorno (`.env`, `x.env`, `.env.prod`)? Los demás se listan sin abrirlos."""
    base = ruta.rsplit("/", 1)[-1]
    return base == ".env" or base.endswith(".env") or base.startswith(".env.")


def nombres_de_env(texto: str) -> list:
    """Los nombres de las variables de un .env, en orden y sin repetir. Nunca sus valores."""
    vistos = []
    for linea in texto.splitlines():
        m = VARIABLE.match(linea.lstrip())
        if m and not linea.lstrip().startswith("#") and m.group(1) not in vistos:
            vistos.append(m.group(1))
            if len(vistos) >= MAX_VARIABLES:
                break
    return vistos


def explorar(c, lugar) -> dict:
    """Lo que hay en un guest o un destino: {"servicios", "ficheros": [[ruta, tamaño, fecha, nombres|None]], "avisos"}.
    Un receptor anterior a la 0.7.2 no sabe `servicios`: se dice y se sigue con los ficheros."""
    avisos = []
    try:
        servicios = c.servicios(lugar)
    except op.OrdenRechazada:
        servicios = {"compose": [], "systemd": []}
        avisos.append("su receptor es anterior a la 0.7.2 y no lista servicios: vuelve a pegar la línea del alta para "
                      "ponerlo al día")
    ficheros, leidos = [], 0
    for ruta, tam, fecha in c.buscar(lugar):
        nombres = None
        if es_env(ruta) and leidos < MAX_ENV_LEIDOS:
            leidos += 1
            try:
                nombres = nombres_de_env(c.leer_adoptar(lugar, ruta).decode("utf-8", "replace"))
            except op.ErrorOrden:
                nombres = None
        ficheros.append([ruta, tam, fecha, nombres])
    return {"servicios": servicios, "ficheros": ficheros, "avisos": avisos}


def _estado_corto(estado: str) -> str:
    """«Up 3 hours» -> «up»: la forma corta del inventario de un receptor."""
    p = (estado.split() or [""])[0].lower()
    return p if re.fullmatch(r"[a-z]{1,20}", p) else "desconocido"


def _destino(c, accion: str, nombre: str) -> int:
    """0.7.1: las mismas acciones sobre un destino (máquina SSH)."""
    if accion == "buscar":
        print(json.dumps({"ficheros": [[r, t, f] for r, t, f in c.buscar(c.lugar(nombre))]}, sort_keys=True))
        return 0
    if accion == "explorar":
        print(json.dumps(explorar(c, c.lugar(nombre)), sort_keys=True))
        return 0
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
