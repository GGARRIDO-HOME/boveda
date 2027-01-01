"""0.9.1: «quién entra dónde», cruzando huellas (docs/DISENO-0.9.md §1, `claves_listar`).

Lo que contestó cada máquina (motor/quien_entra.py) se guarda en el estado y aquí se cruza: por cada clave (su huella
SHA256), dónde está su privada (en qué máquina, de qué usuario, o en la bóveda como secreto) y dónde entra (en qué
máquina, como qué usuario, con qué restricciones). Nunca hay contenido de una clave: solo huellas, rutas y usuarios.

En el estado de la bóveda:

  quien-entra.json      {"version": 1, "cuando", "lugares": {CLAVE: {...}}}

No abre conexiones ni importa nada del motor.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import tempfile

FICHERO = "quien-entra.json"
HUELLA = re.compile(r"SHA256:[A-Za-z0-9+/]{43}\Z")
CLAVE = re.compile(r"(nodo:)?[A-Za-z0-9][A-Za-z0-9.-]{0,62}\Z")
USUARIO = re.compile(r"[a-z_][a-z0-9_.-]{0,31}\Z")
RUTA = re.compile(r"/[A-Za-z0-9._/@+-]{1,500}\Z")
DESDE = re.compile(r"[0-9A-Fa-f:.,/*!?-]{1,500}\Z")
COMENTARIO = re.compile(r"[\x21-\x7e]{1,100}\Z")
NIVELES = ("lectura", "secretos", "root")
EN_TODO = 3            # una clave que entra en tantas máquinas o más es «una que entra en todo» (guía de la 0.9.4)
MAX = 2000


def _txt(v, patron) -> str:
    return v if isinstance(v, str) and patron.match(v) else ""


def limpiar(lugares) -> dict:
    """Lo que contestó el motor, otra vez validado: solo huellas, usuarios, rutas y comentarios con su forma."""
    res: dict = {}
    for k, v in (lugares.items() if isinstance(lugares, dict) else ()):
        if not (isinstance(k, str) and CLAVE.match(k) and isinstance(v, dict)):
            continue
        nivel = v.get("nivel") if v.get("nivel") in NIVELES else ""
        if v.get("ok") is not True:
            res[k] = {"ok": False, "motivo": str(v.get("motivo") or "no contestó")[:200], "nivel": nivel}
            continue
        privadas = [{"usuario": _txt(p.get("usuario"), USUARIO), "ruta": _txt(p.get("ruta"), RUTA),
                     "huella": _txt(p.get("huella"), HUELLA)}
                    for p in (v.get("privadas") or [])[:MAX] if isinstance(p, dict)]
        autorizadas = [{"usuario": _txt(a.get("usuario"), USUARIO), "huella": _txt(a.get("huella"), HUELLA),
                        "desde": _txt(a.get("desde"), DESDE), "command": a.get("command") is True,
                        "comentario": _txt(a.get("comentario"), COMENTARIO)}
                       for a in (v.get("autorizadas") or [])[:MAX] if isinstance(a, dict)]
        res[k] = {"ok": True, "nivel": nivel,
                  "privadas": [p for p in privadas if p["usuario"] and p["ruta"]],
                  "autorizadas": [a for a in autorizadas if a["usuario"] and a["huella"]],
                  **({"sin_lista": str(v["sin_lista"])[:200]} if v.get("sin_lista") else {})}
    return res


def guardar(estado, lugares, cuando: str) -> dict:
    limpio = limpiar(lugares)
    ruta = pathlib.Path(estado) / FICHERO
    ruta.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "cuando": cuando, "lugares": limpio}, f, indent=2, sort_keys=True)
            f.write("\n")
            os.fchmod(f.fileno(), 0o600)
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return limpio


def cargar(estado) -> tuple[str, dict]:
    """(cuándo, {clave: {...}}). Sin fichero o roto: ("", {})."""
    try:
        d = json.loads((pathlib.Path(estado) / FICHERO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", {}
    if not isinstance(d, dict):
        return "", {}
    return str(d.get("cuando") or "")[:40], limpiar(d.get("lugares"))


def _nombre(c: dict) -> str:
    """0.17.0: cómo se llama una clave, para no enseñar solo su huella: el nombre que le puso quien la reconoció, el del secreto
    de la bóveda, o el comentario que lleva en los `authorized_keys` (el más repetido). «» si no tiene ninguno."""
    if c["conocida"] and c["conocida"]["nombre"]:
        return c["conocida"]["nombre"]
    if c["boveda"]:
        return c["boveda"][0]
    if c["es_entrada"]:
        return "La de la bóveda"
    if c["fuera"]:
        return c["fuera"][0]["nombre"]
    comentarios = [e["comentario"] for e in c["entra"] if e["comentario"]]
    if comentarios:
        return min(set(comentarios), key=lambda x: (-comentarios.count(x), x))
    return c["privadas"][0]["ruta"].rsplit("/", 1)[-1] if c["privadas"] else ""


def cruzar(lugares: dict, secretos: dict, entrada: set, texto=lambda k: k, fuera: dict | None = None,
           conocidas: dict | None = None) -> dict:
    """-> {"claves": [{huella, nombre, est, privadas, boveda, es_entrada, entra}], "fallos": [...]}.

    `secretos`: {huella: [nombre]} de las claves que guarda la bóveda; `entrada`: las huellas de la clave con la que
    entra la propia bóveda; `texto(clave)` el nombre de una máquina para enseñarlo. Cada clave, con:
      - privadas: dónde está su privada [{lugar, texto, usuario, ruta}];
      - boveda: los secretos de la bóveda que son esa clave;
      - entra: dónde está autorizada [{lugar, texto, usuario, desde, command, comentario}];
      - fuera: (0.9.3) si la generó la bóveda en una máquina (`fuera`: {huella: [clave de fuera]}, claves_fuera.py);
      - conocida: (0.17.0) lo que apuntó quien la reconoció como suya (`conocidas`, claves_conocidas.py), o None;
      - est: «leve» si entra y nadie conocido tiene su privada, o si entra en EN_TODO máquinas o más; si no, «ok». Una
        reconocida es «ok»: la de un portátil entra en muchas y su privada no se puede ver desde aquí.
    """
    por: dict = {}

    def de(h):
        return por.setdefault(h, {"huella": h, "privadas": [], "entra": []})

    fallos = []
    for k, v in sorted(lugares.items()):
        if not v.get("ok"):
            fallos.append({"lugar": k, "texto": texto(k), "motivo": v.get("motivo", "")})
            continue
        if v.get("sin_lista"):               # el nodo contestó, pero no pudo decir qué máquinas tiene
            fallos.append({"lugar": k, "texto": texto(k), "motivo": v["sin_lista"]})
        for p in v["privadas"]:
            if p["huella"]:
                de(p["huella"])["privadas"].append({"lugar": k, "texto": texto(k), "usuario": p["usuario"],
                                                    "ruta": p["ruta"]})
        for a in v["autorizadas"]:
            de(a["huella"])["entra"].append({"lugar": k, "texto": texto(k), **{c: a[c] for c in
                                             ("usuario", "desde", "command", "comentario")}})
    claves = []
    for h, c in por.items():
        c["boveda"] = sorted(secretos.get(h, []))
        c["fuera"] = [{"lugar": f["lugar"], "texto": texto(f["lugar"]), "usuario": f["usuario"], "nombre": f["nombre"]}
                      for f in (fuera or {}).get(h, [])]
        c["es_entrada"] = h in entrada
        c["conocida"] = (conocidas or {}).get(h)
        c["nombre"] = _nombre(c)
        maquinas = {e["lugar"] for e in c["entra"]}
        c["sin_origen"] = bool(c["entra"]) and not (c["privadas"] or c["boveda"] or c["es_entrada"] or c["fuera"] or c["conocida"])
        c["en_todo"] = len(maquinas) >= EN_TODO and not (c["es_entrada"] or c["conocida"])
        c["est"] = "leve" if c["sin_origen"] or c["en_todo"] else "ok"
        claves.append(c)
    claves.sort(key=lambda c: (c["est"] != "leve", not c["entra"], c["nombre"].lower() or "~", c["huella"]))
    return {"claves": claves, "fallos": fallos}
