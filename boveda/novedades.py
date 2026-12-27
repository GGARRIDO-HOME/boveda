"""0.10.0: lo que hay fuera y todavía no está aquí: una versión nueva de la bóveda y cambios del repositorio de datos sin
traer.

POR QUÉ EXISTE. Con la 0.9.12 publicada y un cambio del mapa esperando en el repositorio, el Resumen decía que no había
nada que hacer: la versión nueva solo salía en la página de desbloquear, y nadie miraba el repositorio hasta pulsar
«Traer». Peor: quien da un secreto de alta sin haber traído antes separa las dos copias de los datos (pasó el 2026-12-25).

Se mira al desbloquear y al abrir el Resumen, como mucho cada CADA segundos, y siempre que se pulsa «Buscar novedades».
Solo baja: las etiquetas al clon de descargas y la rama a `refs/remotes/`. No instala, no avanza la rama de los datos ni
toca un fichero suyo: eso sigue siendo «Instalar» y «Traer», con su revisión. Un fallo nunca tumba una página.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

from flask import g

from . import app as A
from . import remoto as REM
from . import versiones_web as VW

log = logging.getLogger("boveda.novedades")

CADA = 15 * 60
ESPERA_AL_ENTRAR = 4.0          # al desbloquear se espera un poco: así el Resumen ya sale con lo que haya
FICHERO = "novedades.json"
_buscando = threading.Lock()


def _ruta():
    return A.cfg().estado / FICHERO


def ultima() -> dict:
    """{"cuando": segundos, "problema_version", "problema_repositorio"}. Vacío si nunca se ha buscado."""
    try:
        d = json.loads(_ruta().read_text(encoding="utf-8"))
        return {"cuando": float(d["cuando"]), "problema_version": str(d.get("problema_version") or "")[:300],
                "problema_repositorio": str(d.get("problema_repositorio") or "")[:300]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _guardar(d: dict) -> None:
    ruta = _ruta()
    tmp = ruta.with_name(ruta.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False))
    os.replace(tmp, ruta)


def _mirar() -> dict:
    """Baja las etiquetas y la rama. Pide contexto de aplicación. Cada fallo se dice por separado."""
    cfg, d = A.cfg(), {"cuando": time.time(), "problema_version": "", "problema_repositorio": ""}
    _guardar({**ultima(), "cuando": d["cuando"]})               # antes de empezar: un fallo no se reintenta en cada página
    try:
        if VW._base() is not None:
            VW.descargar(VW._ajustes(), cfg.modo)
    except Exception as e:                                       # noqa: BLE001 - es un aviso, nunca tumba nada
        log.info("buscar versiones: %s", e)
        d["problema_version"] = str(e) if isinstance(e, VW.ErrorVersiones) else "no se pudieron buscar versiones"
    try:
        r = REM.mirar(cfg, cfg.datos)
        d["problema_repositorio"] = "" if r.ok else r.texto
    except Exception as e:                                       # noqa: BLE001
        log.info("mirar el repositorio: %s", e)
        d["problema_repositorio"] = "no se pudo mirar el repositorio"
    _guardar(d)
    return d


def buscar_ahora() -> dict:
    """Lo que hace el botón: espera a que termine."""
    with _buscando:
        return _mirar()


def buscar_si_toca(app, esperar: float = 0.0) -> None:
    """En segundo plano y como mucho cada CADA. Con `esperar`, le da ese tiempo antes de seguir con la página."""
    if A.cfg().modo == "taller" or time.time() - ultima().get("cuando", 0) < CADA:
        return
    if not _buscando.acquire(blocking=False):
        return

    def trabajo():
        try:
            with app.app_context():
                _mirar()
        except Exception:                                        # noqa: BLE001
            log.exception("buscar novedades")
        finally:
            _buscando.release()

    hilo = threading.Thread(target=trabajo, name="boveda-novedades", daemon=True)
    hilo.start()
    if esperar:
        hilo.join(esperar)


def ver() -> dict:
    """Lo que se sabe ahora, sin red: {"version": {"nueva", "actual"} | None, "hay_remoto", "delante", "detras"}. Se
    calcula una vez por petición: la campana lo pide en cada página."""
    if "novedades" not in g:
        d = {"version": None, "hay_remoto": False, "delante": 0, "detras": 0}
        try:
            d["version"] = VW.version_nueva()
        except Exception:                                        # noqa: BLE001
            log.exception("versión nueva")
        try:
            c = REM.cuentas(A.cfg(), A.cfg().datos)
            if c is not None:
                d.update(hay_remoto=True, delante=c[0], detras=c[1])
        except Exception:                                        # noqa: BLE001
            log.exception("cambios sin traer")
        g.novedades = d
    return g.novedades


def que_llega() -> list:
    """Las primeras líneas de los commits por traer. Es texto de fuera: se recorta y solo pasa lo que se ve."""
    try:
        return REM.asuntos_por_traer(A.cfg(), A.cfg().datos)
    except Exception:                                            # noqa: BLE001
        log.exception("asuntos por traer")
        return []
