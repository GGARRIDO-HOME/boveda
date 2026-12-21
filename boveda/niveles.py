"""0.9.1: el nivel de cada máquina, tal como lo dijo la propia máquina (docs/DISENO-0.9.md §1).

El nivel (`lectura`, `secretos`, `root`) lo fija la persona en la consola de cada nodo o máquina
(`instalar_nodo.py --nivel OBJ=NIVEL`); la bóveda no puede subírselo. Aquí solo se apunta lo que contestó la máquina en
su inventario, para enseñarlo en su página y avisar si cambia.

En el estado de la bóveda:

  niveles.json      {"version": 1, "niveles": {CLAVE: {"nivel", "cuando"}}}

CLAVE es la de la máquina en el árbol: el número de un CT o VM, el nombre de un destino, o «nodo:NOMBRE» para el propio
nodo. No hay secretos: no importa nada del motor ni abre conexiones.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import pathlib
import re
import tempfile

FICHERO = "niveles.json"
NIVELES = ("lectura", "secretos", "root")          # los de conectores/orden_forzada.NIVELES (lo comprueba un test)
CLAVE = re.compile(r"(nodo:)?[A-Za-z0-9][A-Za-z0-9.-]{0,62}\Z")
QUE_PUEDE = {"lectura": "ver lo que hay (inventario, servicios, claves), sin escribir nada",
             "secretos": "entregar los ficheros de sus programas y reiniciar sus servicios",
             "root": "además, el catálogo de root, cada operación firmada por tu passkey"}


def cargar(estado) -> dict:
    """{clave: {"nivel", "cuando"}}. Sin fichero o roto: vacío."""
    try:
        d = json.loads((pathlib.Path(estado) / FICHERO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    n = d.get("niveles") if isinstance(d, dict) else None
    if not isinstance(n, dict):
        return {}
    return {k: {"nivel": v["nivel"], "cuando": str(v.get("cuando") or "")[:40]} for k, v in n.items()
            if isinstance(k, str) and CLAVE.match(k) and isinstance(v, dict) and v.get("nivel") in NIVELES}


def nivel(estado, clave: str) -> str:
    return (cargar(estado).get(clave) or {}).get("nivel", "")


def anotar(estado, vistos: dict, cuando: str | None = None) -> list:
    """Apunta los niveles `vistos` ({clave: nivel}; lo que no es un nivel se ignora). -> [(clave, antes, ahora)] de los
    que cambiaron (no los nuevos: la primera vez no es un cambio)."""
    cuando = cuando or _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    datos = cargar(estado)
    cambios = []
    for k, n in sorted(vistos.items()):
        if not (isinstance(k, str) and CLAVE.match(k) and n in NIVELES):
            continue
        antes = (datos.get(k) or {}).get("nivel")
        if antes and antes != n:
            cambios.append((k, antes, n))
        datos[k] = {"nivel": n, "cuando": cuando}
    ruta = pathlib.Path(estado) / FICHERO
    ruta.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "niveles": datos}, f, indent=2, sort_keys=True)
            f.write("\n")
            os.fchmod(f.fileno(), 0o600)
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return cambios


def orden_consola(objetivo: str, nivel_: str) -> str:
    """La orden que se pega en la consola del nodo o la máquina para poner ese nivel."""
    return f"python3 -I /usr/local/lib/boveda/instalar_nodo.py --nivel {objetivo}={nivel_}"


def texto_cambios(cambios: list) -> str:
    return "; ".join(f"{k}: de «{a}» a «{b}»" for k, a, b in cambios)
