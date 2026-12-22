"""La regla de la versión mínima (docs/FIRMA.md, «La versión mínima segura»; N-C1 de la ronda 3, M3 de la ronda 4).

Toda versión declara en `empaquetado/version-minima` la versión más antigua a la que la web puede volver. Si la
versión arregla algo de seguridad, esa mínima es ella misma: si no, una web comprometida podría volver a la versión
vulnerable, que sigue firmada e instalable.

Cómo se sabe que la versión arregla algo de seguridad: en su sección de `CHANGELOG.md` (`## X.Y.Z ...`) hay una línea
EXACTA `Seguridad: sí` o `Seguridad: no`. En las versiones posteriores a la 0.3.0 esa línea es obligatoria. Cualquier
línea que empiece por «Seguridad» (con viñeta, en negrita, sin tilde, en minúsculas o con otro valor) no cumple: no se
puede saltar la regla con una errata. Dos líneas exactas en una sección tampoco.

`problemas(raiz)` devuelve la lista de incumplimientos de un árbol (vacía = cumple). Lo usan test_031_ayudante.py,
que lo pasa por el repo real y por árboles de juguete, test_031_cierre.py, y los mutantes de
tests/mutantes.d/031-ayudante.py y 031-cierre.py.
"""
from __future__ import annotations

import pathlib
import re
import tomllib

BASE_REGLA = (0, 3, 0)        # las versiones posteriores a esta llevan la línea de seguridad obligatoria
RE_MINIMA = re.compile(r"v\d+\.\d+\.\d+")
EXACTA = re.compile(r"Seguridad: (sí|no)")                        # una línea entera, sin nada alrededor
CANDIDATA = re.compile(r"[ \t]*(?:[-*+][ \t]+)?(?:\*\*|__)?[ \t]*seguridad\b", re.IGNORECASE)
RE_CABECERA = re.compile(r"^## (\d+\.\d+\.\d+)(?=[ \t(]|$)", re.MULTILINE)
RE_SECCION = r"^## {version}(?=[ \t(]|$)"


def _num(version: str) -> tuple:
    return tuple(int(x) for x in version.split("."))


def _tupla(etiqueta: str) -> tuple:
    return _num(etiqueta[1:])


def seccion(changelog: str, version: str) -> str | None:
    """El texto de la sección `## version` hasta la siguiente `## `, o None si no existe."""
    m = re.search(RE_SECCION.format(version=re.escape(version)), changelog, re.MULTILINE)
    if m is None:
        return None
    siguiente = re.search(r"^## ", changelog[m.end():], re.MULTILINE)
    return changelog[m.start(): m.end() + siguiente.start()] if siguiente else changelog[m.start():]


def marca_seguridad(changelog: str, version: str) -> str | None:
    """«sí», «no» o None (sin línea). Lanza ValueError si la sección trae más de una marca exacta."""
    sec = seccion(changelog, version) or ""
    marcas = [m.group(1) for linea in sec.splitlines() if (m := EXACTA.fullmatch(linea))]
    if len(marcas) > 1:
        raise ValueError(f"la sección {version} trae {len(marcas)} líneas «Seguridad:»")
    return marcas[0] if marcas else None


def problemas(raiz: pathlib.Path) -> list[str]:
    raiz = pathlib.Path(raiz)
    out: list[str] = []
    version = tomllib.loads((raiz / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    etiqueta = f"v{version}"
    ruta = raiz / "empaquetado" / "version-minima"
    if not ruta.is_file():
        return ["falta empaquetado/version-minima"]
    minima = ruta.read_text(encoding="ascii").strip()
    if not RE_MINIMA.fullmatch(minima):
        return [f"empaquetado/version-minima no tiene la forma vX.Y.Z: «{minima}»"]
    if _tupla(minima) > _tupla(etiqueta):
        out.append(f"la versión mínima ({minima}) es posterior a la versión del pyproject ({etiqueta})")
    texto = (raiz / "CHANGELOG.md").read_text(encoding="utf-8")
    # Una línea que empieza por «Seguridad» y no es exacta hace fallar la regla, esté donde esté.
    for n, linea in enumerate(texto.splitlines(), 1):
        if CANDIDATA.match(linea) and not EXACTA.fullmatch(linea):
            out.append(f"CHANGELOG.md, línea {n}: «{linea.strip()}» no es «Seguridad: sí» ni «Seguridad: no» (exacto)")
    if seccion(texto, version) is None:
        out.append(f"CHANGELOG.md no tiene sección para {version}")
        return out
    try:
        marca = marca_seguridad(texto, version)
    except ValueError as e:
        return out + [str(e)]
    if marca == "sí" and minima != etiqueta:
        out.append(f"{version} arregla algo de seguridad (Seguridad: sí) y la mínima es {minima}: tiene que ser {etiqueta}")
    if _num(version) > BASE_REGLA and marca is None:
        out.append(f"{version} es posterior a la 0.3.0 y no lleva «Seguridad: sí» ni «Seguridad: no»")
    # Las demás versiones posteriores a la 0.3.0 que estén en el CHANGELOG también la llevan.
    for v in sorted(set(RE_CABECERA.findall(texto)) - {version}, key=_num):
        if _num(v) <= BASE_REGLA:
            continue
        try:
            otra = marca_seguridad(texto, v)
        except ValueError as e:
            out.append(str(e))
            continue
        if otra is None:
            out.append(f"{v} es posterior a la 0.3.0 y no lleva «Seguridad: sí» ni «Seguridad: no»")
        # Con «Seguridad: no» la mínima puede quedarse atrás, pero nunca por debajo de la última versión que arregló
        # algo de seguridad: si no, la web podría volver a la que tenía el fallo.
        elif otra == "sí" and _num(v) < _num(version) and _tupla(minima) < _num(v):
            out.append(f"la mínima ({minima}) es anterior a {v}, que arregla algo de seguridad: tiene que ser v{v} o posterior")
    return out
