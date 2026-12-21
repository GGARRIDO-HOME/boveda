"""0.9.3: las «claves de fuera», las que la bóveda hizo generar en una máquina (`root_clave_generar`). La privada se
queda allí; la bóveda guarda solo la parte pública, para saber de dónde viene cada clave cuando la ve autorizada en
otro sitio (quien_entra.cruzar) y para autorizarla después.

En el estado de la bóveda:

  claves-fuera.json     {"version": 1, "claves": [{"lugar", "usuario", "nombre", "publica", "huella", "cuando"}]}

No abre conexiones.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import tempfile

from . import nodos_conexion as NC
from . import quien_entra as QE
from .conectores import orden_forzada as of

FICHERO = "claves-fuera.json"
MAX = 1000


def _valida(c) -> bool:
    return (isinstance(c, dict) and isinstance(c.get("lugar"), str) and QE.CLAVE.match(c["lugar"]) is not None
            and isinstance(c.get("usuario"), str) and QE.USUARIO.match(c["usuario"]) is not None
            and isinstance(c.get("nombre"), str) and of.NOMBRE_CLAVE.fullmatch(c["nombre"]) is not None
            and isinstance(c.get("publica"), str) and of.linea_autorizable(c["publica"].encode())
            and isinstance(c.get("cuando"), str) and len(c["cuando"]) <= 40)


def cargar(estado) -> list:
    try:
        d = json.loads((pathlib.Path(estado) / FICHERO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    claves = d.get("claves") if isinstance(d, dict) else None
    return [{**c, "huella": NC.huella(c["publica"].split()[1])} for c in (claves or [])[:MAX] if _valida(c)]


def _guardar(estado, claves: list) -> None:
    ruta = pathlib.Path(estado) / FICHERO
    ruta.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "claves": [{k: c[k] for k in ("lugar", "usuario", "nombre", "publica", "cuando")}
                                                for c in claves]}, f, indent=2, sort_keys=True)
            f.write("\n")
            os.fchmod(f.fileno(), 0o600)
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def anotar(estado, lugar: str, usuario: str, nombre: str, publica: str, cuando: str) -> None:
    nueva = {"lugar": lugar, "usuario": usuario, "nombre": nombre, "publica": " ".join(publica.split()[:2]),
             "cuando": cuando}
    if not _valida(nueva):
        raise ValueError("clave de fuera no válida")
    claves = [c for c in cargar(estado) if (c["lugar"], c["usuario"], c["nombre"]) != (lugar, usuario, nombre)]
    _guardar(estado, (claves + [nueva])[-MAX:])


def quitar(estado, lugar: str, usuario: str, nombre: str) -> None:
    claves = cargar(estado)
    quedan = [c for c in claves if (c["lugar"], c["usuario"], c["nombre"]) != (lugar, usuario, nombre)]
    if len(quedan) != len(claves):
        _guardar(estado, quedan)


def por_huella(claves: list) -> dict:
    """{huella: [clave de fuera]}, para quien_entra.cruzar."""
    res: dict = {}
    for c in claves:
        res.setdefault(c["huella"], []).append(c)
    return res
