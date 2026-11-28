"""Diario de operaciones de la bóveda: qué se está haciendo y en qué paso va.

Trasladado tal cual de las herramientas de antes (`ops/lib/diario.py`, paso 2a): la ruta se lee
al llamar, no al importar.

POR QUE EXISTE (fase 2 del plan de la bóveda, 2026-10-09): una rotación toca
varios destinos en varios CT. Si se corta a mitad (la máquina se reinicia, un CT
no responde), hoy queda un valor nuevo en unos ficheros y el viejo en otros, y
nadie lo sabe hasta que algo da 401. Con el diario, cada paso queda escrito ANTES
de darse por hecho, y una operación abierta se ve y se puede completar.

REGLAS:
  - NUNCA se escribe un valor. Solo nombres, destinos, pasos y huellas. Las
    pruebas lo comprueban (regla 7: un secreto nunca en un informe ni en /tmp).
  - Una línea JSON por evento, solo se añade (append): si el proceso muere a
    mitad de una escritura, se pierde como mucho la última línea, que se ignora.
  - Para valores GENERADOS no hace falta guardar el valor pendiente: una
    operación cortada se completa hacia delante generando OTRO valor y
    aplicándolo a todos los destinos (plan §4).
"""
from __future__ import annotations

import datetime, json, os, pathlib, re, uuid


def ruta_diario() -> pathlib.Path:
    """BOVEDA_DIARIO/diario.jsonl, o ~/.local/share/boveda/diario.jsonl. Se lee al llamar."""
    return pathlib.Path(os.environ.get("BOVEDA_DIARIO", pathlib.Path.home() / ".local/share/boveda")) / "diario.jsonl"

CAMPOS_PROHIBIDOS = re.compile(r"(valor|value|secret_value|contenido|plain)", re.I)


class ValorEnElDiario(Exception):
    pass


def _ahora() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _comprobar(evento: dict) -> None:
    for k in evento:
        if CAMPOS_PROHIBIDOS.search(k):
            raise ValorEnElDiario(f"el diario no admite el campo «{k}»: ahí iría un valor")


def anotar(evento: dict, fichero: pathlib.Path | None = None) -> None:
    fichero = fichero or ruta_diario()
    _comprobar(evento)
    fichero.parent.mkdir(parents=True, exist_ok=True)
    linea = json.dumps({"cuando": _ahora(), **evento}, ensure_ascii=False)
    # Si una caída dejó la última línea a medias (sin salto), la siguiente se
    # pegaría a ella y se perdería también: se cierra antes. Lo cazó la prueba
    # de una operación cortada (2026-10-09).
    pendiente = False
    if fichero.exists() and fichero.stat().st_size:
        with open(fichero, "rb") as f:
            f.seek(-1, os.SEEK_END)
            pendiente = f.read(1) != b"\n"
    with open(fichero, "a", encoding="utf-8") as f:
        f.write(("\n" if pendiente else "") + linea + "\n")
        f.flush()
        os.fsync(f.fileno())
    try:
        os.chmod(fichero, 0o600)
    except OSError:
        pass


def abrir(tipo: str, secreto: str, destinos: list, por: str, fichero=None) -> str:
    op = uuid.uuid4().hex[:12]
    anotar({"op": op, "evento": "abrir", "tipo": tipo, "secreto": secreto,
            "destinos": destinos, "por": por}, fichero)
    return op


def paso(op: str, destino: str, estado: str, huella: str = None, fichero=None, motivo: str = None) -> None:
    """`motivo`: solo cuando el paso se marca SIN huella (una copia en base de datos marcada a mano): el texto
    que dio quien lo marcó, para que el diario diga por qué no hay huella."""
    anotar({"op": op, "evento": "paso", "destino": destino, "estado": estado,
            **({"huella": huella} if huella else {}), **({"motivo": motivo} if motivo else {})}, fichero)


def cerrar(op: str, resultado: str, fichero=None) -> None:
    anotar({"op": op, "evento": "cerrar", "resultado": resultado}, fichero)


def leer(fichero: pathlib.Path | None = None) -> list:
    fichero = fichero or ruta_diario()
    if not fichero.exists():
        return []
    eventos = []
    # Solo "\n": splitlines() corta también por U+2028 y compañía, que JSON
    # admite dentro de un texto (lo mismo que rompía tapar-en-disco).
    for linea in fichero.read_text(encoding="utf-8").split("\n"):
        if not linea.strip():
            continue
        try:
            eventos.append(json.loads(linea))
        except ValueError:
            continue    # una línea cortada por una caída: se ignora
    return eventos


def abiertas(fichero: pathlib.Path | None = None) -> dict:
    """-> {op: {"tipo", "secreto", "destinos", "hechos": {destino: estado}}}
    de las operaciones que se abrieron y no se cerraron."""
    ops = {}
    for e in leer(fichero):
        op = e.get("op")
        if e.get("evento") == "abrir":
            ops[op] = {"tipo": e.get("tipo"), "secreto": e.get("secreto"),
                       "destinos": e.get("destinos", []), "hechos": {}, "abierta": e.get("cuando")}
        elif e.get("evento") == "paso" and op in ops:
            ops[op]["hechos"][e.get("destino")] = e.get("estado")
        elif e.get("evento") == "cerrar":
            ops.pop(op, None)
    return ops
