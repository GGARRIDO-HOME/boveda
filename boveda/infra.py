"""La infraestructura como árbol (0.4.15): nodo → máquina (CT, VM o máquina con nombre) → programas → secretos.

Es la portada de la web y lo que dan las migas de pan. Solo LEE lo que la bóveda ya tiene, sin preguntar a ningún
nodo:

  - los programas y su destino (`despliegues` del registro);
  - en qué nodo vive cada guest y qué guest son VM (`topologia` de boveda.yaml, leída como datos: la web no importa
    el motor);
  - los nodos conectados (`nodos_conexion`);
  - los secretos que usa cada programa (sus `destinos`);
  - el último ensayo de cada máquina (lo que guarda la web).

0.5: los CT y VM sin programas salen si el nodo dio su inventario (verbo `inventario` de su orden forzada, guardado
en `nodos-inventario.json`); el tipo real (CT o VM) también sale de ahí. Los k3s aún no existen en el código.

La regla del nodo de un guest es la del motor (`Topologia.nodo_de` y `elegir.topologia_con_nodos`): el de
`topologia.nodos`, si no el `nodo_por_defecto` y, si no hay ninguno y solo hay un nodo conectado, ese.
"""
from __future__ import annotations

import pathlib
import re

import yaml

GUEST = re.compile(r"[1-9][0-9]{0,8}")
AL_DIA = ("IDENTICO", "EQUIVALENTE")

# Lo que la persona lee del estado de una máquina o un programa, según su último ensayo.
ESTADOS = {
    "sin_ensayar": ("Sin comprobar", ""),
    "al_dia": ("Al día", "ok"),
    "cambios": ("Diferencias detectadas", "ojo"),
    "error": ("Con errores", "mal"),
    "entregado": ("Aplicado", "ok"),
    "sin_programas": ("Sin servicios", ""),
}


def leer_topologia(raiz) -> dict:
    """`topologia` de boveda.yaml como datos, tolerante: lo que no se entiende se ignora (la vista no decide a dónde
    va un valor; eso lo valida el motor). -> {nodos: {guest: nodo}, defecto, vms: set, maquinas: {nombre: tipo},
    hosts: set}."""
    vacia = {"nodos": {}, "defecto": None, "vms": set(), "maquinas": {}, "hosts": set()}
    if raiz is None:
        return vacia
    try:
        crudo = yaml.safe_load(pathlib.Path(raiz, "boveda.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return vacia
    t = crudo.get("topologia") if isinstance(crudo, dict) else None
    if not isinstance(t, dict):
        return vacia
    nodos = {str(g): str(n).strip().lower() for g, n in (t.get("nodos") or {}).items()
             if GUEST.fullmatch(str(g)) and n} if isinstance(t.get("nodos"), dict) else {}
    vms = {str(g) for g in (t.get("vms") or []) if GUEST.fullmatch(str(g))} if isinstance(t.get("vms"), list) else set()
    maquinas = {}
    if isinstance(t.get("maquinas"), dict):
        for n, v in t["maquinas"].items():
            if isinstance(n, str) and (v == "local" or isinstance(v, dict) and isinstance(v.get("ssh"), str)):
                maquinas[n] = "local" if v == "local" else "ssh"
    hosts = {str(h) for h in (t.get("hosts") or [])} if isinstance(t.get("hosts"), list) else set()
    defecto = str(t["nodo_por_defecto"]).strip().lower() if t.get("nodo_por_defecto") else None
    return {"nodos": nodos, "defecto": defecto, "vms": vms, "maquinas": maquinas, "hosts": hosts}


def estado_de(bloques: list, entregado: bool = False) -> str:
    """El estado de un último ensayo (sus bloques) en una de las claves de ESTADOS. `entregado`: después de ese
    ensayo se entregó con éxito (CacheEnsayos.marcar_entregado)."""
    if not bloques:
        return "sin_ensayar"
    veredictos = [str(b.get("veredicto") or "") for b in bloques]
    if any(v == "ERROR" or b.get("error") for v, b in zip(veredictos, bloques)):
        return "error"
    if all(v in AL_DIA for v in veredictos):
        return "al_dia"
    return "entregado" if entregado else "cambios"


def etiqueta(destino, topo: dict) -> tuple[str, str]:
    """(tipo, texto) de un destino: («CT», «CT 199»), («VM», «VM 111») o («Máquina», «web1»)."""
    s = str(destino)
    if GUEST.fullmatch(s):
        tipo = "VM" if s in topo["vms"] else "CT"
        return tipo, f"{tipo} {s}"
    if s in topo["maquinas"]:
        return ("Esta máquina" if topo["maquinas"][s] == "local" else "Máquina"), s
    return "Máquina", s


def nodo_de(destino, topo: dict, conectados: dict) -> str | None:
    """El nodo de Proxmox donde vive un guest (la regla del motor). Una máquina con nombre no tiene nodo (None),
    salvo que el destino sea el propio nodo."""
    s = str(destino)
    nombres = {n.lower() for n in conectados}
    if not GUEST.fullmatch(s):
        return s.lower() if s.lower() in nombres or s.lower() in set(topo["nodos"].values()) else None
    if s in topo["nodos"]:
        return topo["nodos"][s]
    if topo["defecto"]:
        return topo["defecto"]
    return next(iter(nombres)) if len(nombres) == 1 else None


def _orden(destino) -> tuple:
    s = str(destino)
    return (0, int(s), "") if GUEST.fullmatch(s) else (1, 0, s)


def construir(despliegues: dict, topo: dict, conectados: dict, secretos: list, ensayos: dict,
              ofrecidos: dict | None = None, inventario: dict | None = None, destinos: dict | None = None) -> dict:
    """El árbol entero. -> {"nodos": [nodo], "otras": [maquina], "sin_nodo": [maquina], "maquinas": {str: maquina}}

    nodo    = {nombre, host, puerto, conectado, ofrecido, maquinas: [maquina]}
    maquina = {destino, clave, tipo, texto, nodo, estado, cuando, programas: [programa]}
    programa= {svc, env, secundario, mundo, estado, secretos: [nombre]}"""
    usados: dict = {}
    for s in secretos:
        for d in s.get("destinos") or []:
            if d.get("servicio"):
                usados.setdefault((str(d.get("ct")), str(d["servicio"])), set()).add(s["nombre"])
    maquinas: dict = {}
    for svc, d in despliegues.items():
        clave = str(d["ct"])
        if clave not in maquinas:
            tipo, texto = etiqueta(d["ct"], topo)
            ens = ensayos.get(clave) or {}
            maquinas[clave] = {"destino": d["ct"], "clave": clave, "tipo": tipo, "texto": texto,
                               "nodo": nodo_de(d["ct"], topo, conectados),
                               "estado": estado_de(ens.get("bloques"), bool(ens.get("entregado"))),
                               "cuando": ens.get("cuando") or "", "programas": []}
        ens = ensayos.get(clave) or {}
        bloques = [b for b in ens.get("bloques", []) if b.get("servicio") == svc]
        maquinas[clave]["programas"].append({
            "svc": svc, "env": d.get("env"), "secundario": bool(d.get("secundario")), "mundo": d.get("mundo"),
            "estado": estado_de(bloques, bool(ens.get("entregado"))),
            "secretos": sorted(usados.get((clave, svc), set()))})
    # 0.5: lo que dijo cada nodo de sus guest. El tipo real corrige al de boveda.yaml; los que no tienen programas
    # entran también (si la bóveda puede llegar a ellos: los excluidos, como el CT de la propia bóveda, no).
    for nodo_inv, inv in (inventario or {}).items():
        for g in inv.get("guests", []):
            tipo = "VM" if g["tipo"] == "vm" else "CT"
            m = maquinas.get(g["id"])
            if m is None:
                if not g["permitido"]:
                    continue
                m = maquinas[g["id"]] = {"destino": int(g["id"]), "clave": g["id"], "tipo": tipo,
                                         "texto": f"{tipo} {g['id']}", "nodo": nodo_inv.lower(),
                                         "estado": "sin_programas", "cuando": "", "programas": []}
            m.update(tipo=tipo, texto=f"{tipo} {g['id']}", nombre=g["nombre"], encendida=g["estado"] == "running",
                     agente=g.get("agente"), alcanzable=g["permitido"])
    # 0.7.2: los destinos de «Destinos» (máquinas por SSH con la clave de la bóveda) están aunque no tengan programas:
    # en su ficha se exploran y se importa lo que tienen.
    for nombre, d in (destinos or {}).items():
        m = maquinas.get(nombre)
        if m is None:
            m = maquinas[nombre] = {"destino": nombre, "clave": nombre, "tipo": "Destino", "texto": nombre,
                                    "nodo": None, "estado": "sin_programas", "cuando": "", "programas": []}
        m.update(tipo="Destino", nodo=None, modo=d.get("modo"), host=d.get("host"))
    for m in maquinas.values():
        m["programas"].sort(key=lambda p: (p["secundario"], p["svc"]))
    ofrecidos = ofrecidos or {}
    nombres = {n.lower(): n for n in conectados}
    todos = set(nombres) | set(topo["nodos"].values()) | ({topo["defecto"]} if topo["defecto"] else set())
    todos |= {m["nodo"] for m in maquinas.values() if m["nodo"]}
    nodos = []
    for n in sorted(todos):
        c = conectados.get(nombres.get(n, n)) or {}
        nodos.append({"nombre": nombres.get(n, n), "host": c.get("host", ""), "puerto": c.get("puerto", 22),
                      "conectado": n in nombres, "ofrecido": n in {o.lower() for o in ofrecidos},
                      "maquinas": sorted((m for m in maquinas.values() if m["nodo"] == n),
                                         key=lambda m: _orden(m["destino"]))})
    sueltas = sorted((m for m in maquinas.values() if not m["nodo"]), key=lambda m: _orden(m["destino"]))
    return {"nodos": nodos, "maquinas": maquinas,
            "otras": [m for m in sueltas if not GUEST.fullmatch(m["clave"])],
            "sin_nodo": [m for m in sueltas if GUEST.fullmatch(m["clave"])]}


def buscar_nodo(arbol: dict, nombre: str) -> dict | None:
    return next((n for n in arbol["nodos"] if n["nombre"].lower() == str(nombre).lower()), None)
