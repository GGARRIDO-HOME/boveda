"""0.9.0 (A10): la comprobación nocturna, de solo lectura y sin la identidad (docs/INTERFAZ-0.9.md, decisión D2).

    python -I -B -m boveda.motor.nocturna [CT|MÁQUINA …]

Mira, sin descifrar nada:
  - si cada nodo y cada destino contesta, y la versión de su receptor;
  - de cada CT o máquina pedida, la fecha de cada fichero que le entrega la bóveda (`vivo`, con lo que dice su
    configuración firmada; ningún valor: se pide una variable que no existe, y las unidades no se miran);
  - 0.19.0: el .env de cada servicio frente a su plantilla, variable por variable (motor/sin_clave.py). Solo salen nombres.

Salida: JSON {"nodos": {n: {"ok", "receptor"|"motivo"}}, "destinos": {…}, "ficheros": {ct: {"ok", "ficheros":
{ruta: epoch|null}}|{"ok": false, "motivo"}}, "env": {ct: [bloque]}, "motivo_env"?}. La web compara esas fechas con la última
vez que entregó o simuló.
Código 0 siempre que haya podido mirar (lo que no contesta va en su sitio); 1 sin datos ni conexiones.
"""
from __future__ import annotations

import json
import re
import sys

from ..conectores import elegir
from ..conectores import operaciones as op
from . import datos as _datos
from . import sin_clave

# Una variable que ningún servicio tiene: `vivo` exige al menos una, y así no sale ningún valor.
NINGUNA = "BOVEDA_NOCTURNA_SIN_VALOR"
NOMBRE = re.compile(r"[0-9]{1,9}|[a-z][a-z0-9-]{0,62}")


def _motivo(e: Exception) -> str:
    return f"{type(e).__name__}: {e}"[:200]


def _receptor(c, lugar) -> str:
    salida = c._correr(lugar, "inventario", [], None, op.TOPE_SALIDA_TEXTO * 4)
    try:
        d = json.loads(salida.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise op.ComprobacionFallida("el inventario no es JSON") from None
    r = str(d.get("receptor") or "") if isinstance(d, dict) else ""
    return r if re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){1,3}", r) else ""


def mirar(c, cts: list) -> dict:
    nodos, destinos, ficheros = {}, {}, {}
    maquinas = set(getattr(c, "maquinas", ()) or ())
    for n in sorted(getattr(c, "conexiones", {}) or {}):
        tabla = destinos if n in maquinas else nodos
        try:
            tabla[n] = {"ok": True, "receptor": _receptor(c, c.lugar_nodo(n))}
        except Exception as e:  # noqa: BLE001 - lo que no contesta va en su sitio
            tabla[n] = {"ok": False, "motivo": _motivo(e)}
    libres = getattr(getattr(c, "libres", None), "conexiones", {}) or {}
    for n in sorted(libres):
        try:
            c.libres.inventario_maquina(n)
            destinos[n] = {"ok": True, "receptor": ""}
        except Exception as e:  # noqa: BLE001 - lo que no contesta va en su sitio
            destinos[n] = {"ok": False, "motivo": _motivo(e)}
    for ct in cts:
        try:
            v = c.vivo(c.lugar(ct), [NINGUNA])
            ficheros[ct] = {"ok": True, "ficheros": v.get("ficheros") or {}}
        except Exception as e:  # noqa: BLE001 - lo que no contesta va en su sitio
            ficheros[ct] = {"ok": False, "motivo": _motivo(e)}
    return {"nodos": nodos, "destinos": destinos, "ficheros": ficheros}


def main(argv=None) -> int:
    cts = list(sys.argv[1:] if argv is None else argv)
    if len(cts) > 500 or not all(NOMBRE.fullmatch(x) for x in cts):
        print(json.dumps({"error": "lista de máquinas no válida"}, ensure_ascii=False))
        return 2
    try:
        topo = _datos.datos().topologia
    except _datos.ErrorDatos as e:
        print(json.dumps({"error": f"sin datos: {e}"}, ensure_ascii=False))
        return 1
    c = elegir.conector(topo)
    salida = mirar(c, cts)
    try:
        salida["env"] = sin_clave.comparar(c, cts)
    except Exception as e:  # noqa: BLE001 - sin esto, quedan las fechas: se dice y se sigue
        salida["env"], salida["motivo_env"] = {}, _motivo(e)
    print(json.dumps(salida, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
