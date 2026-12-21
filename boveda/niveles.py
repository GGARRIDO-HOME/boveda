"""0.9.1: el nivel de cada máquina, tal como lo dijo la propia máquina (docs/DISENO-0.9.md §1).

El nivel (`lectura`, `secretos`, `root`) lo fija la persona en la consola de cada nodo o máquina
(`instalar_nodo.py --nivel OBJ=NIVEL`); la bóveda no puede subírselo. Aquí solo se apunta lo que contestó la máquina en
su inventario, para enseñarlo en su página y avisar si cambia.

En el estado de la bóveda:

  niveles.json      {"version": 1, "niveles": {CLAVE: {"nivel", "cuando"}}}
  niveles-renuncias.json  (0.9.3) {"version": 1, "renuncias": {RECEPTOR: {OBJETIVO: NIVEL}}}: lo que la bóveda deja
                    por su cuenta (va en la configuración firmada de ese nodo o destino, que solo puede BAJAR el nivel).
                    Es una renuncia de la bóveda, no un techo: el techo es el de la consola.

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
RENUNCIAS = "niveles-renuncias.json"
RECEPTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}\Z")
OBJETIVO = re.compile(r"nodo|local|[1-9][0-9]{0,8}\Z")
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


def _escribir(ruta: pathlib.Path, datos: dict) -> None:
    ruta.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(datos, f, indent=2, sort_keys=True)
            f.write("\n")
            os.fchmod(f.fileno(), 0o600)
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def renuncias(estado) -> dict:
    """0.9.3: {receptor: {objetivo: nivel}}. Sin fichero o roto: vacío (sin renuncias: lo que diga la consola)."""
    try:
        d = json.loads((pathlib.Path(estado) / RENUNCIAS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    r = d.get("renuncias") if isinstance(d, dict) else None
    return {k: {o: n for o, n in v.items() if isinstance(o, str) and OBJETIVO.fullmatch(o) and n in NIVELES[:2]}
            for k, v in (r.items() if isinstance(r, dict) else ()) if isinstance(k, str) and RECEPTOR.match(k)
            and isinstance(v, dict)}


def renunciar(estado, receptor: str, objetivo: str, nivel_: str) -> dict:
    """La bóveda se queda en `nivel_` (lectura o secretos) en `objetivo` de `receptor`; con "", vuelve a lo de la
    consola. -> las renuncias de ese receptor, que van en su configuración firmada."""
    if not (RECEPTOR.match(receptor or "") and OBJETIVO.fullmatch(objetivo or "") and nivel_ in ("", *NIVELES[:2])):
        raise ValueError("renuncia no válida")
    todas = renuncias(estado)
    suyas = {**todas.get(receptor, {})}
    if nivel_:
        suyas[objetivo] = nivel_
    else:
        suyas.pop(objetivo, None)
    if suyas:
        todas[receptor] = suyas
    else:
        todas.pop(receptor, None)
    _escribir(pathlib.Path(estado) / RENUNCIAS, {"version": 1, "renuncias": todas})
    return suyas


def orden_consola(objetivo: str, nivel_: str) -> str:
    """La orden que se pega en la consola del nodo o la máquina para poner ese nivel."""
    return f"python3 -I /usr/local/lib/boveda/instalar_nodo.py --nivel {objetivo}={nivel_}"


def texto_cambios(cambios: list) -> str:
    return "; ".join(f"{k}: de «{a}» a «{b}»" for k, a, b in cambios)
