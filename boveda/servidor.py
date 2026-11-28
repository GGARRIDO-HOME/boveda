"""`boveda-web`: la bóveda en waitress, UN SOLO PROCESO con hilos.

La identidad desbloqueada vive en la memoria de este proceso: con varios
procesos cada uno tendría su sesión (y su copia). Por eso no hay workers.
"""
import logging
import sys
import threading
import time

from .config import Config, ErrorConfig


def comprobar(config: Config) -> None:
    # Primero las de seguridad de siempre (escucha, logins) y luego el modo: cada una dice lo suyo.
    config.comprobar_escucha()
    config.comprobar_acceso()
    config.comprobar_logins()
    config.comprobar_modo()
    config.comprobar_agentes()
    config.comprobar_marca()
    if config.modo == "taller":
        logging.getLogger("boveda").warning("MODO TALLER: el motor es código SIN firmar de este checkout")
    if not config.identidad:
        raise ErrorConfig("Falta BOVEDA_IDENTIDAD (identidad age cifrada con frase).")


def no_volcable() -> bool:
    """prctl(PR_SET_DUMPABLE, 0): sin volcado de memoria y, sobre todo, sin
    /proc/<pid>/mem ni ptrace para los procesos del MISMO usuario. Los hijos del
    motor y los hooks de git corren con este usuario; con `kernel.yama.ptrace_scope`
    a 0 (lo normal en Debian/Proxmox) podrían leer la identidad desbloqueada de
    esta memoria. Lo mismo que hace ssh-agent."""
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(4, 0, 0, 0, 0) == 0          # PR_SET_DUMPABLE = 4
    except (OSError, AttributeError):
        return False


def _pasada(app) -> None:
    """Una pasada del hilo: purga las sesiones caducadas y barre las entregas caducadas. El barrido necesita
    contexto de app (usa current_app) y, sin tráfico HTTP, nadie más lo llamaría: por eso va aquí."""
    log = logging.getLogger("boveda")
    if app.extensions["boveda"]["instalando"]:
        return                                   # modo instalación: no hay sesiones de persona ni entregas
    try:
        app.extensions["boveda"]["sesiones"].purgar()
    except Exception:  # noqa: BLE001 - el hilo no puede morir
        log.exception("purgando sesiones")
    try:
        from .app import _barrido_periodico
        with app.app_context():
            _barrido_periodico()
    except Exception:  # noqa: BLE001
        log.exception("barriendo entregas")


def _purgador(app, cada: float = 15.0):
    def bucle():
        while True:
            time.sleep(cada)
            _pasada(app)
    t = threading.Thread(target=bucle, name="purgador-sesiones", daemon=True)
    t.start()
    return t


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if not no_volcable():
        logging.getLogger("boveda").warning("no se pudo marcar el proceso como no volcable (prctl)")
    try:
        config = Config.desde_entorno()
        comprobar(config)
        config.estado.mkdir(parents=True, exist_ok=True, mode=0o700)
        from .app import create_app
        app = create_app(config)
    except ErrorConfig as e:
        print(f"boveda: {e}", file=sys.stderr)
        return 2
    _purgador(app)
    import waitress
    host = config.escucha.strip("[]")
    if config.agentes_nodos:
        _canal_agentes(app, config)
    logging.getLogger("boveda").info("escuchando en %s:%s (un proceso, hilos)", host, config.puerto)
    waitress.serve(app, host=host, port=config.puerto, threads=8, ident="boveda",
                   clear_untrusted_proxy_headers=True)
    return 0


def _canal_agentes(app, config: Config) -> threading.Thread:
    """El segundo listener, solo para la API de agentes, en una IP de la tailnet (ver canal_agentes.py)."""
    import waitress
    from .canal_agentes import CanalAgentes
    from .nodos_agentes import Nodos
    host, puerto = config.escucha_agentes()
    canal = CanalAgentes(app, Nodos(config.agentes_nodos, time.monotonic))
    logging.getLogger("boveda").info("canal de agentes en %s:%s (nodos %s)", host, puerto,
                                     ", ".join(config.agentes_nodos))
    t = threading.Thread(target=waitress.serve, name="canal-agentes", daemon=True,
                         kwargs={"app": canal, "host": host, "port": puerto, "threads": 4,
                                 "ident": "boveda-agentes", "clear_untrusted_proxy_headers": True})
    t.start()
    return t


if __name__ == "__main__":
    sys.exit(main())
