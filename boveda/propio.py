"""Repos de datos PROPIOS de la bóveda, y el diario de los HEAD que ella escribió.

Un repo de datos es propio cuando lo creó la bóveda (el importador `boveda importar` y el
asistente de arranque, que usan boveda/nuevo.py) o cuando su `boveda.yaml` lleva
`origen: boveda`. Un repo propio solo debe tener commits que escribió la bóveda: el diario
guarda el HEAD de cada uno (`repo-head`) y el de la creación (`repo-propio`). Un HEAD que
no está ahí se rechaza hasta que el dueño lo acepta en Salud, como el ancla.

Un checkout que no es propio (el repo de datos de la v1, donde escriben agentes a todas horas)
no se mira. Que el repo es propio se decide con el DIARIO, no solo con la marca: quitar la
marca de `boveda.yaml` no basta para que un commit ajeno pase.

Los eventos son datos (ruta, HEAD, quién): nunca un valor. Pasan por registros.Diario, que lo
comprueba.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import threading

import yaml

from . import registros

MARCA_CLAVE = "origen"
MARCA_VALOR = "boveda"
EV_CREADO = "repo-propio"
EV_HEAD = "repo-head"

_lock = threading.Lock()
_cache: dict = {}


def _clave(raiz) -> str:
    return str(pathlib.Path(raiz).resolve())


def marcado(raiz) -> bool:
    """El boveda.yaml del repo lleva `origen: boveda`. Ilegible, no vale."""
    try:
        crudo = yaml.safe_load((pathlib.Path(raiz) / "boveda.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return False
    return isinstance(crudo, dict) and crudo.get(MARCA_CLAVE) == MARCA_VALOR


def _indice(diario) -> dict:
    """{raiz: {"creado": bool, "heads": set}} del diario. Se relee solo si el fichero cambió."""
    fichero = pathlib.Path(diario) / "diario.jsonl"
    try:
        st = fichero.stat()
    except OSError:
        return {}
    firma = (str(fichero), st.st_mtime_ns, st.st_size)
    with _lock:
        if _cache.get("firma") == firma:
            return _cache["indice"]
    indice: dict = {}
    for linea in fichero.read_text(encoding="utf-8").split("\n"):
        if not linea.strip():
            continue
        try:
            e = json.loads(linea)
        except ValueError:
            continue
        if not isinstance(e, dict) or not isinstance(e.get("raiz"), str):
            continue
        fila = indice.setdefault(e["raiz"], {"creado": False, "heads": set(), "ultimo": None})
        if e.get("evento") == EV_CREADO:
            fila["creado"] = True
        elif e.get("evento") == EV_HEAD and isinstance(e.get("head"), str):
            fila["heads"].add(e["head"])
            fila["ultimo"] = e["head"]          # el diario va en orden: el último es el HEAD vigente
    with _lock:
        _cache.update(firma=firma, indice=indice)
    return indice


def creado(diario, raiz) -> bool:
    return _indice(diario).get(_clave(raiz), {}).get("creado", False)


def es_propio(diario, raiz) -> bool:
    return marcado(raiz) or creado(diario, raiz)


def heads_escritos(diario, raiz) -> set:
    return set(_indice(diario).get(_clave(raiz), {}).get("heads", set()))


def ultimo_head(diario, raiz):
    """El último HEAD que escribió la bóveda en ese repo (el vigente), o None."""
    return _indice(diario).get(_clave(raiz), {}).get("ultimo")


def head_aceptable(diario, raiz, head: str) -> bool:
    """¿Vale ese HEAD como el de los datos? Solo el último HEAD registrado por la bóveda, o un descendiente suyo
    que la bóveda también registró. Un `git reset --hard` a un HEAD antiguo (escrito alguna vez) NO vale: un vault
    de antes de una rotación no se acepta en silencio."""
    ultimo = ultimo_head(diario, raiz)
    if not ultimo or not head:
        return False
    if head == ultimo:
        return True
    if head not in heads_escritos(diario, raiz):
        return False
    r = subprocess.run(["git", "-C", str(pathlib.Path(raiz)), "-c", "core.fsmonitor=false",
                        "merge-base", "--is-ancestor", ultimo, head],
                       capture_output=True, timeout=60)
    return r.returncode == 0


def _anotar(diario, raiz, evento: str, head: str, por: str) -> None:
    registros.Diario(pathlib.Path(diario)).anotar(
        {"evento": evento, "raiz": _clave(raiz), "head": head, "por": por})


def registrar_creado(diario, raiz, head: str, por: str) -> None:
    """La creación: el repo es propio desde aquí, y su primer HEAD es de la bóveda."""
    _anotar(diario, raiz, EV_CREADO, head, por)
    _anotar(diario, raiz, EV_HEAD, head, por)


def registrar_head(diario, raiz, head: str, por: str) -> None:
    """Un commit que hizo la bóveda en un repo propio."""
    _anotar(diario, raiz, EV_HEAD, head, por)
