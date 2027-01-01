"""0.17.0: las claves SSH que una persona ha reconocido como suyas («Es mía», en Claves SSH).

La bóveda solo sabe de quién es una clave si encuentra su privada en una máquina que mira. La de un portátil, o la de una
máquina en la que no entra a propósito, no la encuentra nunca: de ellas decía «no se sabe de quién es: si nadie la usa,
quítala», y quitarla habría dejado a su dueño en la calle. Aquí se apunta que esa huella se conoce, y con qué nombre.

En el estado de la bóveda:

  claves-conocidas.json  {"version": 1, "claves": {HUELLA: {"nombre", "cuando", "por"}}}

Solo huellas y un nombre: ni la pública ni nada secreto. No cambia ninguna máquina.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import tempfile

from .quien_entra import HUELLA

FICHERO = "claves-conocidas.json"
NOMBRE = re.compile(r"[^\x00-\x1f\x7f<>]{1,60}\Z")
MAX = 500


def nombre_limpio(v) -> str:
    """El nombre que se enseña, o «» si no vale (vacío, demasiado largo o con caracteres de control)."""
    v = " ".join(v.split()) if isinstance(v, str) else ""
    return v if NOMBRE.match(v) else ""


def cargar(estado) -> dict:
    """{huella: {"nombre", "cuando", "por"}}. Sin fichero o roto: {} (todas vuelven a salir por revisar: no se calla nada)."""
    try:
        d = json.loads((pathlib.Path(estado) / FICHERO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    claves = d.get("claves") if isinstance(d, dict) else None
    return {h: {"nombre": nombre_limpio(c.get("nombre")), "cuando": str(c.get("cuando") or "")[:40], "por": str(c.get("por") or "")[:80]}
            for h, c in (claves.items() if isinstance(claves, dict) else ())
            if isinstance(h, str) and HUELLA.match(h) and isinstance(c, dict)}


def marcar(estado, huella: str, nombre: str, cuando: str, por: str) -> None:
    if not HUELLA.match(huella or ""):
        raise ValueError("no es una huella SHA256")
    claves = cargar(estado)
    if huella not in claves and len(claves) >= MAX:
        raise ValueError(f"ya hay {MAX} claves reconocidas")
    claves[huella] = {"nombre": nombre_limpio(nombre), "cuando": cuando, "por": por}
    _escribir(estado, claves)


def olvidar(estado, huella: str) -> bool:
    claves = cargar(estado)
    if claves.pop(huella, None) is None:
        return False
    _escribir(estado, claves)
    return True


def _escribir(estado, claves: dict) -> None:
    ruta = pathlib.Path(estado) / FICHERO
    ruta.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "claves": claves}, f, indent=2, sort_keys=True, ensure_ascii=False)
            f.write("\n")
            os.fchmod(f.fileno(), 0o600)
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
