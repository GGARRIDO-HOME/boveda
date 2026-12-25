"""Nada de lo que la bóveda lee o escribe en el repo de datos puede ser un enlace simbólico.

POR QUÉ EXISTE (auditoría 2026-12): un commit traído del remoto puede traer enlaces. Una plantilla que es un enlace
hace que se lea (y se entregue) otro fichero, y un temporal con nombre fijo que es un enlace hace que se escriba
donde apunte, por ejemplo en `.git/config`.
"""
from __future__ import annotations

import contextlib
import os
import pathlib
import stat
import tempfile


class EsEnlace(Exception):
    pass


def exigir_sin_enlaces(raiz, ruta) -> None:
    """EsEnlace si `ruta` se sale de `raiz` o si ella, o una carpeta entre las dos, es un enlace. Lo que no existe
    todavía no cuenta."""
    raiz, ruta = pathlib.Path(raiz), pathlib.Path(ruta)
    try:
        partes = ruta.relative_to(raiz).parts
    except ValueError:
        raise EsEnlace(f"{ruta} está fuera del repo de datos") from None
    if ".." in partes:
        raise EsEnlace(f"{ruta} está fuera del repo de datos")
    actual = raiz
    for p in partes:
        actual = actual / p
        try:
            st = os.lstat(actual)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(st.st_mode):
            raise EsEnlace(f"{actual.relative_to(raiz)} es un enlace simbólico: la bóveda no lee ni escribe a través "
                           "de enlaces. Quítalo del repo de datos y mira quién lo puso.")


def escribir(ruta, datos: bytes, modo: int) -> None:
    """Escribe entero o nada: un temporal nuevo (nombre al azar, O_EXCL) en la misma carpeta, y cambio de nombre."""
    ruta = pathlib.Path(ruta)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".boveda-", suffix=".escribiendo")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
            os.fchmod(f.fileno(), modo)
        os.replace(tmp, ruta)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
