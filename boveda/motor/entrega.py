"""Entrega de UN destino con formato (paso 5c del plan de la bóveda completa).

POR QUÉ EXISTE: «entregar» solo llevaba los `.env` (el desplegador). Un destino de otro formato
(un config.php, un PEM, una fila de Postgres) se escribía solo al rotar. Esto lo entrega por su
cuenta: el valor sale del vault en ESTE proceso hijo y va al escritor de su formato. La web no lo ve.

    SOPS_AGE_KEY=… python -I -B -m boveda.motor.entrega NOMBRE INDICE --aplicar

NOMBRE es el secreto; INDICE, la posición de su destino en `destinos` del registro. Sin --aplicar no
se toca nada: solo dice qué haría (y no lee el valor).

REGLAS:
  · El valor se lee aquí, del vault (sops), y lo escribe `boveda.motor.escritores` (por stdin del
    guion, y releído con su huella). La salida de este módulo nunca lleva el valor.
  · Un destino con `escritura: manual…` no se escribe: son pasos para una persona.
  · `modo` y `dueno` solo se aplican a un fichero entero (fichero, pem): tras escribir, con chmod y
    chown, y se relee con stat. Un destino de otro formato no cambia de dueño.
  · Este módulo NO toca el registro ni el vault. La web lo llama bajo el escritor, con la huella
    del estado comprobada.

Códigos: 0 entregado y releído · 1 no se entregó (con el motivo) · 2 petición no válida (no se ha
tocado nada).
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field

from . import datos as _datos
from . import registro as _registro
from .escritores import entrada_valida, escribir_resultado

SECCIONES = ("services", "infrastructure")
FICHERO_ENTERO = _registro.FICHERO_ENTERO
CLAVE_OBLIGATORIA = ("yaml", "yaml_lista", "php", "env_ml", "postgres_fila", "wireguard_par")
SIN_CLAVE = ("fichero", "pem", "postfix_sasl", "clave_ssh", "wireguard", "authorized_keys")
CT_OK = re.compile(r"^(?:[0-9]{1,9}|[a-z][a-z0-9-]{0,62})\Z")
MODO_OK = re.compile(r"^0[0-7]{3}\Z")
NOMBRE_OK = re.compile(r"^[a-z0-9_]{1,64}\Z")


class Negado(Exception):
    """El destino no se puede entregar. Se dice por qué; no se ha escrito nada."""


@dataclass
class Entrega:
    ok: bool
    lineas: list = field(default_factory=list)


def _tapar(texto: str, valor: str) -> str:
    """Nada del valor sale de aquí, ni siquiera en un error del guest que lo repita."""
    for v in {valor, valor.rstrip("\n")}:
        if v:
            texto = texto.replace(v, "••••")
    return texto


def _destino(nombre: str, indice: int, mapa: dict) -> tuple:
    seccion = next((s for s in SECCIONES if nombre in (mapa.get(s) or {})), None)
    if seccion is None:
        raise Negado(f"«{nombre}» no está en el registro")
    destinos = (mapa[seccion][nombre] or {}).get("destinos") or []
    if not 0 <= indice < len(destinos) or not isinstance(destinos[indice], dict):
        raise Negado(f"«{nombre}» no tiene el destino {indice}")
    return seccion, destinos[indice]


def plan(d: dict) -> dict:
    """Lo que se escribiría, validado con las mismas reglas que el escritor. Lanza Negado."""
    formato = d.get("formato")
    if formato not in _registro.FORMATOS:
        raise Negado("este destino no tiene formato: los .env los entrega el desplegador")
    if str(d.get("escritura") or "").startswith("manual"):
        raise Negado("el destino es de escritura manual: lo hace una persona")
    ct = d.get("ct")
    ct = str(ct) if isinstance(ct, (int, str)) and not isinstance(ct, bool) else ""
    if not CT_OK.match(ct):
        raise Negado("el destino no tiene un CT válido")
    ruta = d.get("fichero")
    if not isinstance(ruta, str) or not ruta:
        raise Negado("falta el fichero (o el nombre de la base, en postgres_fila)")
    clave = d.get("clave") or d.get("var") or None
    dentro = d.get("dentro") or None
    destino_seccion = d.get("seccion") or None
    if formato in CLAVE_OBLIGATORIA and not clave:
        raise Negado(f"el formato {formato} necesita clave")
    if formato in SIN_CLAVE and clave:
        raise Negado(f"el formato {formato} escribe el fichero entero: no lleva clave")
    if destino_seccion and formato != "yaml":
        raise Negado("seccion solo vale con el formato yaml")
    malo = entrada_valida(ruta, clave, dentro, destino_seccion,
                          formato if formato in ("postgres_fila", "authorized_keys") else None)
    if malo:
        raise Negado(f"{malo}: caracteres no permitidos")
    modo = d.get("modo")
    dueno = d.get("dueno")
    if modo is not None and not (isinstance(modo, str) and MODO_OK.match(modo)):
        raise Negado("modo: octal entre comillas, como '0600'")
    if dueno is not None and not (isinstance(dueno, str) and _registro.DUENO_OK.match(dueno)):
        raise Negado("dueno: un usuario de sistema")
    if formato not in FICHERO_ENTERO:
        modo, dueno = None, None
    return {"ct": ct, "formato": formato, "ruta": ruta, "clave": clave, "dentro": dentro,
            "seccion": destino_seccion, "modo": modo, "dueno": dueno}


def _valor(seccion: str, nombre: str) -> str:
    """El valor del vault, leído aquí con la identidad que trae el entorno (SOPS_AGE_KEY)."""
    d = _datos.datos()
    k = nombre.upper() if seccion == "services" else nombre.lower()
    fichero = d.servicios if seccion == "services" else d.infra
    r = subprocess.run(["sops", "-d", "--extract", json.dumps([k]), str(fichero)], cwd=str(d.raiz),
                       capture_output=True, timeout=60, env=dict(os.environ))
    if r.returncode != 0:
        raise Negado(f"no se pudo leer {k} del vault")
    try:
        return r.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise Negado("el valor no es texto UTF-8: no se entrega") from None


def entregar(nombre: str, indice: int, aplicar: bool, conector=None) -> Entrega:
    mapa = _registro.cargar()                 # un registro que no cumple el esquema no se entrega
    seccion, d = _destino(nombre, indice, mapa)
    p = plan(d)
    donde = f"authorized_keys de {p['ruta']}" if p["formato"] == "authorized_keys" else f"{p['formato']} en {p['ruta']}"
    descripcion = f"{donde} (CT {p['ct']})" + (f", en {p['dentro']}" if p["dentro"] else "")
    if not aplicar:
        return Entrega(True, [f"ensayo: se entregaría {descripcion}.", "Sin --aplicar no se escribe nada."])
    if conector is None:
        from ..conectores.elegir import conector as _elegir
        conector = _elegir()
    valor = _valor(seccion, nombre)
    # El escritor imprime su progreso; aquí no se enseña. Lo que se dice sale de este módulo, tapado.
    # El modo y el dueño van en la misma escritura: la orden los fija y los confirma con stat (paso 10.9).
    with contextlib.redirect_stdout(io.StringIO()):
        esc = escribir_resultado(p["ct"], p["formato"], p["ruta"], valor, p["clave"], p["dentro"],
                                 p["seccion"], conector=conector, modo=p["modo"], dueno=p["dueno"], secreto=nombre)
    if not esc.ok:
        motivo = _tapar(str(esc.motivo or "el escritor no confirmó la escritura"), valor)[:300]
        return Entrega(False, [f"NO entregado: {descripcion}. {motivo}"])
    return Entrega(True, [f"entregado: {descripcion}, huella {esc.huella}."])


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    aplicar = "--aplicar" in args
    pos = [a for a in args if not a.startswith("--")]
    if len(pos) != 2 or not NOMBRE_OK.match(pos[0]) or not re.fullmatch(r"[0-9]{1,2}", pos[1]):
        print("uso: python -m boveda.motor.entrega NOMBRE INDICE [--aplicar]")
        return 2
    try:
        e = entregar(pos[0], int(pos[1]), aplicar)
    except Negado as x:
        print(f"no se entrega: {x}")
        return 1
    except (_registro.ErrorRegistro, _datos.ErrorDatos, OSError) as x:
        print(f"no se pudo leer el registro o los datos: {type(x).__name__}")
        return 1
    except Exception as x:                    # noqa: BLE001 - sin traza: podría llevar un valor
        print(f"error inesperado: {type(x).__name__}")
        return 1
    for linea in e.lineas:
        print(linea)
    return 0 if e.ok else 1


if __name__ == "__main__":
    sys.exit(main())
