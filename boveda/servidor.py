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
    try:
        from .avisos_web import nocturna_si_toca
        nocturna_si_toca(app)                    # 0.9.0 (A10): una vez al día, pasada su hora
    except Exception:  # noqa: BLE001
        log.exception("comprobación nocturna")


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
    app.extensions["boveda"]["canal_lan"].arrancar()          # 0.11.0: el de la red local, si está abierto
    logging.getLogger("boveda").info("escuchando en %s:%s (un proceso, hilos)", host, config.puerto)
    waitress.serve(app, host=host, port=config.puerto, threads=8, ident="boveda",
                   clear_untrusted_proxy_headers=True)
    return 0


# Canal de agentes (0.5.7). Si no puede escuchar (la IP de la tailnet aún no está en tailscale0 al arrancar, o no lo
# estará nunca porque Tailscale va en modo userspace), reintenta CANAL_ESPERA segundos con las pausas de CANAL_PAUSAS
# (la última se repite) y un aviso por intento. Luego deja un ERROR y sigue probando cada CANAL_DESPUES segundos sin
# llenar el diario: cuando llega la IP, abre solo. La web de las personas no espera al canal ni cae con él.
CANAL_ESPERA = 120.0
CANAL_PAUSAS = (1.0, 2.0, 4.0, 8.0, 10.0)
CANAL_DESPUES = 60.0
CANAL_HILOS = 4
CANAL_PISTA = ("Mira que `tailscale ip -4` dé esa IP y que Tailscale no vaya en modo userspace (sin /dev/net/tun no "
               "hay interfaz con la IP de la tailnet): docs/API-AGENTES.md")


def _abrir(canal, host: str, puerto: int):
    """El servidor del canal ya escuchando, u OSError si no puede. Si falla no deja nada atrás: waitress crea su trigger
    y su socket antes del bind y no los cierra si el bind falla, y con su despachador arrancaría además sus hilos de
    trabajo. Por eso el mapa y el despachador son nuestros, y los hilos arrancan solo con el servidor ya escuchando.
    (El bind lo hace waitress: este módulo no importa `socket`, test_web_seguridad.py.)"""
    import waitress
    from waitress import wasyncore
    from waitress.task import ThreadedTaskDispatcher
    mapa, despachador = {}, ThreadedTaskDispatcher()
    try:
        servidor = waitress.create_server(canal, map=mapa, _dispatcher=despachador, host=host, port=puerto,
                                          threads=CANAL_HILOS, ident="boveda-agentes",
                                          clear_untrusted_proxy_headers=True)
    except BaseException:
        wasyncore.close_all(mapa, ignore_all=True)
        raise
    despachador.set_thread_count(CANAL_HILOS)
    return servidor


def _cerrar(servidor) -> None:
    """Cierra el listener, su trigger y las conexiones abiertas, y para los hilos de trabajo. Cada paso por su lado: que
    uno falle no deja el otro sin hacer."""
    from waitress import wasyncore
    for paso in (lambda: wasyncore.close_all(servidor._map, ignore_all=True),
                 lambda: servidor.task_dispatcher.shutdown()):
        try:
            paso()
        except Exception:  # noqa: BLE001 - cerrar un servidor roto no puede tumbar el hilo del canal
            logging.getLogger("boveda").debug("cerrando el canal de agentes", exc_info=True)


def _mantener_canal(canal, host: str, puerto: int, nodos: tuple, parada: threading.Event, actual: list) -> None:
    """El hilo del canal. Nunca muere en silencio: un fallo que no se esperaba queda en el diario con su traza y el canal
    vuelve a empezar."""
    while not parada.is_set():
        try:
            _servir_canal(canal, host, puerto, nodos, parada, actual)
        except Exception:  # noqa: BLE001 - el hilo del canal no puede morir
            logging.getLogger("boveda").exception("canal de agentes: fallo inesperado en %s:%s; vuelvo a empezar en "
                                                  "%.0f s", host, puerto, CANAL_DESPUES)
            parada.wait(CANAL_DESPUES)


def _servir_canal(canal, host: str, puerto: int, nodos: tuple, parada: threading.Event, actual: list) -> None:
    """Abre y sirve. Si no puede abrir, o si el servidor se cae, lo dice y vuelve a probar, hasta la parada."""
    log = logging.getLogger("boveda")
    donde = f"{host}:{puerto}"
    inicio, intento, avisado, caidas = time.monotonic(), 0, False, 0
    while not parada.is_set():
        try:
            servidor = _abrir(canal, host, puerto)
        except OSError as e:
            motivo = e.strerror or str(e)
            if avisado:
                pausa = CANAL_DESPUES
            elif time.monotonic() - inicio >= CANAL_ESPERA:
                log.error("canal de agentes CERRADO: no puedo escuchar en %s (%s) tras %.0f s. La web sigue; los "
                          "agentes no entran. Sigo probando cada %.0f s. %s",
                          donde, motivo, time.monotonic() - inicio, CANAL_DESPUES, CANAL_PISTA)
                avisado, pausa = True, CANAL_DESPUES
            else:
                pausa = CANAL_PAUSAS[min(intento, len(CANAL_PAUSAS) - 1)]
                log.warning("canal de agentes: aún no puedo escuchar en %s (%s); reintento en %.0f s",
                            donde, motivo, pausa)
            intento += 1
            parada.wait(pausa)
            continue
        actual[:] = [servidor]
        abierto = time.monotonic()
        try:
            if parada.is_set():
                return
            log.info("canal de agentes abierto en %s (nodos %s)", donde, ", ".join(nodos))
            servidor.run()                      # vuelve cuando se vacía su mapa: con parar(), o si se cierra solo
            if parada.is_set():
                return
            log.error("canal de agentes: se cerró solo en %s; vuelvo a abrirlo", donde)
        except Exception:  # noqa: BLE001
            log.exception("canal de agentes: se cayó en %s; vuelvo a abrirlo", donde)
        finally:
            actual[:] = []
            _cerrar(servidor)
        # Caídas seguidas (sin llegar a durar CANAL_ESPERA abierto): cada vez más espera, y al final una por minuto.
        caidas = caidas + 1 if time.monotonic() - abierto < CANAL_ESPERA else 1
        pausa = CANAL_PAUSAS[caidas - 1] if caidas <= len(CANAL_PAUSAS) else CANAL_DESPUES
        inicio, intento, avisado = time.monotonic(), 0, False
        parada.wait(pausa)


def _canal_agentes(app, config: Config) -> threading.Thread:
    """El segundo listener, solo para la API de agentes, en una IP de la tailnet (ver canal_agentes.py). Va en su hilo,
    que reintenta si la IP aún no está (ver _servir_canal). `parar()` del hilo lo cierra (para las pruebas)."""
    from .canal_agentes import CanalAgentes
    from .nodos_agentes import Nodos
    host, puerto = config.escucha_agentes()
    canal = CanalAgentes(app, Nodos(config.agentes_nodos, time.monotonic))
    parada, actual = threading.Event(), []
    t = threading.Thread(target=_mantener_canal, name="canal-agentes", daemon=True,
                         args=(canal, host, puerto, tuple(config.agentes_nodos), parada, actual))

    def parar() -> None:
        # El cierre va DENTRO del bucle de waitress (el trigger lo despierta y corre la función allí): cerrar sus
        # sockets desde otro hilo lo rompería a medio `select`. Con el mapa vacío, `run()` vuelve y el hilo acaba.
        from waitress import wasyncore
        parada.set()
        for servidor in list(actual):
            try:
                servidor.trigger.pull_trigger(lambda s=servidor: wasyncore.close_all(s._map, ignore_all=True))
            except OSError:
                pass                              # el trigger ya estaba cerrado: el hilo ve la parada y acaba solo
    t.parar = parar
    t.start()
    return t


if __name__ == "__main__":
    sys.exit(main())
