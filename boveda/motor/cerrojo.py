"""Un solo escritor a la vez sobre el registro y el vault, y sin pisar cambios.

Trasladado tal cual de las herramientas de antes (`ops/lib/cerrojo.py`, paso 2a): la ruta del
mapa sale de `boveda.motor.datos` y la del cerrojo se lee al llamar.

POR QUE EXISTE (fase 2 del plan de la bóveda, invariante I2): la CLI, la web,
un agente y un humano con un editor pueden querer cambiar el mapa a la vez. Dos
cosas lo evitan:

  1. Un cerrojo (flock) sostenido mientras dura la operación. Si lo tiene otro,
     se dice quién y desde cuándo, y no se espera a ciegas.
  2. Compare-and-swap: se anota la huella del mapa al leerlo, y antes de
     escribir se comprueba que sigue siendo la misma. Si alguien lo cambió entre
     medias, no se escribe encima: se para y se dice.
"""
from __future__ import annotations

import contextlib, fcntl, hashlib, os, pathlib, time

from . import datos as _datos


def ruta_cerrojo() -> pathlib.Path:
    """BOVEDA_CERROJO, o ~/.local/share/boveda/cerrojo. Se lee al llamar."""
    return pathlib.Path(os.environ.get("BOVEDA_CERROJO", pathlib.Path.home() / ".local/share/boveda/cerrojo"))


class Ocupado(Exception):
    pass


class CambiadoPorOtro(Exception):
    pass


def huella(fichero: pathlib.Path | None = None) -> str:
    return hashlib.sha256((fichero or _datos.datos().mapa).read_bytes()).hexdigest()


@contextlib.contextmanager
def escritor(quien: str, fichero_cerrojo: pathlib.Path | None = None):
    """Sostiene el cerrojo durante el bloque. Lanza Ocupado si ya lo tiene otro."""
    ruta = fichero_cerrojo or ruta_cerrojo()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(ruta, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            dueño = os.pread(fd, 200, 0).decode(errors="replace").strip() or "desconocido"
            raise Ocupado(f"la bóveda está ocupada por: {dueño}")
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{quien} desde {time.strftime('%F %T')} (pid {os.getpid()})".encode(), 0)
        yield
    finally:
        try:
            os.ftruncate(fd, 0)
        except OSError:
            pass
        os.close(fd)    # cerrar suelta el flock aunque el bloque haya fallado


def escribir_si_no_cambio(fichero: pathlib.Path, huella_leida: str, contenido: str) -> None:
    """Escribe de forma atómica SOLO si el fichero sigue como cuando se leyó."""
    if huella(fichero) != huella_leida:
        raise CambiadoPorOtro(f"{fichero.name} cambió desde que se leyó: no se escribe encima")
    tmp = fichero.with_name(f".{fichero.name}.escribiendo")
    tmp.write_text(contenido)
    os.chmod(tmp, fichero.stat().st_mode & 0o7777)
    os.replace(tmp, fichero)
