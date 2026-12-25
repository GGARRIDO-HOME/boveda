"""0.9.3: el catálogo de root, desde la web (docs/DISENO-0.9.md §3). Una orden de root solo la hace la máquina dentro de
`firmada`, con la firma de una passkey suya: aquí se arma el lote y, firmado, se manda.

    python -I -B -m boveda.motor.root preparar    stdin: {"sitio": {"clase": "maquina"|"nodo", "nombre"},
                                                          "op": "root_…", "args": [... sin el objetivo],
                                                          "contenido": base64}
    python -I -B -m boveda.motor.root enviar      stdin: lo mismo y además {"lote": base64, "firma": {…}}

`preparar` dice {"lote", "nodo", "objetivo"}; `enviar`, {"ok": true, "salida": texto} o {"error", "codigo"}. La firma
la comprueba la máquina (y antes la web): el motor no tiene nada que firmar ni que decidir. Lo que se manda es
exactamente lo del lote: si `enviar` trae otra orden, otro sitio u otro contenido, no se manda.

Códigos: 0 bien · 1 la máquina no la hizo (sale en `error`) · 2 petición no válida.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shlex
import sys
import time

from ..conectores import elegir
from ..conectores import operaciones as op
from . import datos as _datos

OPERACIONES = ("root_clave_generar", "root_clave_borrar", "root_autorizar", "root_fichero_leer",
               "root_fichero_escribir", "root_servicio", "root_usuario",
               "dar_acceso")        # 0.9.10: no es de root, pero va igual: un lote de una orden, firmado
TOPE_CONTENIDO = 512 << 10


class ErrorRoot(Exception):
    pass


def _conector():
    try:
        topo = _datos.datos().topologia
    except _datos.ErrorDatos:
        topo = _datos.Topologia()
    c = elegir.conector(topo)
    if not isinstance(c, elegir.OrdenFirmada):
        raise ErrorRoot("no hay ningún nodo ni destino con receptor conectado")
    return c


def lugar_de(c, sitio) -> op.Lugar:
    """El sitio de la web -> dónde va la orden. Solo donde hay receptor: un nodo, un CT o VM de un nodo conectado, o
    un destino restringido. Un destino libre (ssh directo) no tiene receptor que compruebe una firma."""
    if not isinstance(sitio, dict) or sitio.get("clase") not in ("maquina", "nodo") \
            or not isinstance(sitio.get("nombre"), str):
        raise ErrorRoot("sitio no válido")
    nombre = sitio["nombre"]
    if nombre in c.libres.conexiones:
        raise ErrorRoot(f"{nombre} es un destino libre: no tiene receptor que compruebe la firma")
    try:
        lugar = c.lugar_nodo(nombre) if sitio["clase"] == "nodo" else c.lugar(nombre)
    except (op.ErrorOrden, KeyError, ValueError) as e:
        raise ErrorRoot(f"no sé llegar a {nombre}: {e}") from None
    if lugar.nodo not in c.conexiones:
        raise ErrorRoot(f"{nombre} no está detrás de un receptor de la bóveda")
    return lugar


def orden_de(c, pedido: dict) -> tuple:
    """-> (lugar, op, args completos, contenido). Los argumentos se validan como los validará la máquina."""
    if not isinstance(pedido, dict) or pedido.get("op") not in OPERACIONES:
        raise ErrorRoot("operación de root no válida")
    lugar = lugar_de(c, pedido.get("sitio"))
    argumentos = pedido.get("args")
    if not isinstance(argumentos, list) or not all(isinstance(a, str) for a in argumentos):
        raise ErrorRoot("argumentos no válidos")
    try:
        contenido = base64.b64decode(pedido.get("contenido") or "", validate=True)
    except ValueError:
        raise ErrorRoot("contenido no válido") from None
    if len(contenido) > TOPE_CONTENIDO:
        raise ErrorRoot("contenido demasiado grande")
    args = [lugar.objetivo, *argumentos]
    try:
        operacion, args = op.of.interpretar(shlex.join([pedido["op"], *args]))
    except op.of.Parada as e:
        raise ErrorRoot(str(e)) from None
    lleva = op.of.OPERACIONES[operacion][1]
    if lleva and not contenido:
        raise ErrorRoot("esta operación lleva contenido")
    return lugar, operacion, args, (contenido if lleva else b"")


def preparar(c, pedido: dict, ahora=None) -> dict:
    lugar, operacion, args, contenido = orden_de(c, pedido)
    lote = op.armar_lote([(lugar.nodo, operacion, args, contenido)], int(time.time() if ahora is None else ahora))
    return {"lote": base64.b64encode(lote).decode(), "nodo": lugar.nodo, "objetivo": lugar.objetivo}


def enviar(c, pedido: dict) -> dict:
    lugar, operacion, args, contenido = orden_de(c, pedido)
    try:
        lote = base64.b64decode(pedido.get("lote") or "", validate=True)
        ordenes = json.loads(lote)["ordenes"]
    except (ValueError, KeyError, TypeError):
        raise ErrorRoot("el lote firmado no tiene la forma esperada") from None
    esperada = {"nodo": lugar.nodo, "op": operacion, "args": args, "contenido": hashlib.sha256(contenido).hexdigest()}
    if ordenes != [esperada]:
        raise ErrorRoot("el lote firmado no es esta orden")
    firma = pedido.get("firma")
    if not isinstance(firma, dict):
        raise ErrorRoot("la firma no tiene la forma esperada")
    salida = c.firmada(lugar, (lote, firma, 0), contenido or None)
    if operacion == "dar_acceso":
        op.respuesta_de_acceso(salida.decode("utf-8", "replace"))      # lanza si no trae una clave de servidor
    return {"ok": True, "salida": salida.decode("utf-8", "replace")}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args not in (["preparar"], ["enviar"]):
        print("uso: python -m boveda.motor.root preparar|enviar (la petición, JSON por stdin)")
        return 2
    try:
        pedido = json.loads(sys.stdin.buffer.read(2 << 20))
    except ValueError:
        pedido = None
    if not isinstance(pedido, dict):
        print(json.dumps({"error": "la petición no es JSON"}, ensure_ascii=False))
        return 2
    if not os.environ.get(elegir.VARIABLE, "").strip():
        print(json.dumps({"error": "el motor no sabe dónde está el estado de la bóveda"}, ensure_ascii=False))
        return 1
    try:
        c = _conector()
        out = preparar(c, pedido) if args[0] == "preparar" else enviar(c, pedido)
    except ErrorRoot as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 2
    except op.ErrorOrden as e:
        print(json.dumps({"error": str(e), "codigo": type(e).__name__}, ensure_ascii=False))
        return 1
    print(json.dumps(out, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
