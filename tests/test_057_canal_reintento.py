"""0.5.7: el canal de agentes no muere sin avisar.

Lo que pasó en el CT 140 (16-12): `BOVEDA_AGENTES_ESCUCHA` apuntaba a la IP de la tailnet, pero al arrancar la web esa IP
aún no estaba en `tailscale0` (o no lo estaba nunca: Tailscale en modo userspace no crea interfaz). El bind fallaba en el
hilo del canal, el hilo moría, y en el diario quedaba «canal de agentes en …» como si estuviera abierto. La web de las
personas seguía, sin canal y sin ningún ERROR.

Ahora el canal reintenta un rato, deja un ERROR claro si no puede abrir, sigue probando más despacio, y solo dice que
escucha cuando escucha. La web de las personas no espera al canal ni cae con él (la identidad desbloqueada vive en la
memoria de este proceso: tirarlo obligaría a desbloquear otra vez)."""
import errno
import http.client
import logging
import socket
import time

import pytest
import waitress

from boveda import servidor
from boveda.config import Config

ETIQUETA = "tag:agentes"
# Una IP de la tailnet (100.64.0.0/10) que no es de este equipo: el bind da EADDRNOTAVAIL, como en el CT 140.
IP_AJENA = "100.127.255.253"


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _app_que_no_se_llama(environ, start_response):  # pragma: no cover - el canal responde 404 antes de llegar aquí
    raise AssertionError("una ruta de personas no llega a la aplicación por el canal")


@pytest.fixture
def rapido(monkeypatch):
    """Los tiempos del canal en décimas de segundo, para que las pruebas no esperen minutos."""
    monkeypatch.setattr(servidor, "CANAL_ESPERA", 0.3, raising=False)
    monkeypatch.setattr(servidor, "CANAL_PAUSAS", (0.01, 0.02), raising=False)
    monkeypatch.setattr(servidor, "CANAL_DESPUES", 0.05, raising=False)


@pytest.fixture
def parar():
    """Para el hilo del canal al acabar la prueba (con el código viejo no hay nada que parar)."""
    hilos = []
    yield hilos.append
    for t in hilos:
        p = getattr(t, "parar", None)
        if p is not None:
            p()
        t.join(timeout=5)


def _registros(caplog, nivel):
    return [r for r in caplog.records if r.name == "boveda" and r.levelno == nivel]


def _esperar(condicion, tope=5.0):
    fin = time.monotonic() + tope
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(0.01)
    return condicion()


def test_bind_fallido_deja_un_error_claro_y_el_canal_sigue_probando(rapido, parar, caplog):
    """La reproducción del CT 140, con un bind de verdad a una IP de la tailnet que no está en el equipo."""
    with socket.socket() as s:
        try:
            s.bind((IP_AJENA, 0))
            pytest.skip(f"{IP_AJENA} es de este equipo: no sirve para provocar el fallo")
        except OSError as e:
            assert e.errno == errno.EADDRNOTAVAIL
    caplog.set_level(logging.INFO, logger="boveda")
    puerto = _puerto_libre()
    config = Config(agentes_nodos=(ETIQUETA,), agentes_escucha=f"{IP_AJENA}:{puerto}")
    hilo = servidor._canal_agentes(_app_que_no_se_llama, config)
    parar(hilo)
    assert _esperar(lambda: _registros(caplog, logging.ERROR)), \
        "el bind falló y en el diario no hay ningún ERROR: el canal murió sin avisar"
    error = _registros(caplog, logging.ERROR)[0].getMessage()
    assert f"{IP_AJENA}:{puerto}" in error and "CERRADO" in error
    assert "Cannot assign requested address" in error or "EADDRNOTAVAIL" in error, "el motivo del sistema"
    assert "tailscale ip -4" in error and "userspace" in error, "qué mirar"
    assert "La web sigue" in error
    assert hilo.is_alive(), "tras el ERROR el canal sigue probando: cuando la IP llegue, abre solo"
    assert _registros(caplog, logging.WARNING), "cada intento fallido deja su aviso"
    assert not [r for r in _registros(caplog, logging.INFO) if "canal" in r.getMessage()], \
        "nada dice que el canal escucha si no escucha"


def _ocupar(puerto: int) -> socket.socket:
    """Otro programa escuchando en el puerto del canal: el bind del canal da EADDRINUSE de verdad."""
    s = socket.socket()
    s.bind(("127.0.0.1", puerto))
    s.listen(1)
    return s


def _abierto(caplog):
    return [r.getMessage() for r in _registros(caplog, logging.INFO) if "abierto" in r.getMessage()]


def test_bind_que_falla_y_luego_abre_sirve_el_canal(rapido, parar, caplog, monkeypatch):
    """La IP (aquí, el puerto) llega unos segundos después de arrancar la web: el canal abre en cuanto puede."""
    monkeypatch.setattr(servidor, "CANAL_ESPERA", 30.0)
    caplog.set_level(logging.INFO, logger="boveda")
    puerto = _puerto_libre()
    ocupado = _ocupar(puerto)
    config = Config(agentes_nodos=(ETIQUETA,), agentes_escucha=f"127.0.0.1:{puerto}")
    hilo = servidor._canal_agentes(_app_que_no_se_llama, config)
    parar(hilo)
    assert _esperar(lambda: len(_registros(caplog, logging.WARNING)) >= 2), "cada intento fallido deja su aviso"
    aviso = _registros(caplog, logging.WARNING)[0].getMessage()
    assert f"127.0.0.1:{puerto}" in aviso and "Address already in use" in aviso and "reintento" in aviso
    assert not _abierto(caplog), "no dice que escucha mientras no escucha"
    ocupado.close()
    assert _esperar(lambda: _abierto(caplog)), "el canal no abrió al quedar libre"
    assert not _registros(caplog, logging.ERROR), "abrió dentro del plazo: sin ERROR"
    assert f"127.0.0.1:{puerto}" in _abierto(caplog)[0] and ETIQUETA in _abierto(caplog)[0]
    c = http.client.HTTPConnection("127.0.0.1", puerto, timeout=5)
    c.request("GET", "/")
    assert c.getresponse().status == 404, "el canal responde (y una ruta de personas no pasa)"
    c.close()


def test_error_tras_el_plazo_y_abre_cuando_llega_la_ip(rapido, parar, caplog):
    """Después del ERROR sigue probando en silencio, y cuando abre lo dice: no hace falta reiniciar la web."""
    caplog.set_level(logging.INFO, logger="boveda")
    puerto = _puerto_libre()
    ocupado = _ocupar(puerto)
    config = Config(agentes_nodos=(ETIQUETA,), agentes_escucha=f"127.0.0.1:{puerto}")
    hilo = servidor._canal_agentes(_app_que_no_se_llama, config)
    parar(hilo)
    assert _esperar(lambda: _registros(caplog, logging.ERROR))
    assert len(_registros(caplog, logging.ERROR)) == 1
    avisos = len(_registros(caplog, logging.WARNING))
    time.sleep(0.3)                                  # unos cuantos reintentos de CANAL_DESPUES (0,05 s)
    assert len(_registros(caplog, logging.WARNING)) == avisos, "tras el ERROR prueba en silencio, sin llenar el diario"
    assert len(_registros(caplog, logging.ERROR)) == 1, "el ERROR va una vez"
    ocupado.close()
    assert _esperar(lambda: _abierto(caplog)), "cuando queda libre, abre sin reiniciar la web"


def test_reintentar_no_acumula_hilos_ni_descriptores(rapido, parar, caplog, monkeypatch):
    """Un `create_server` que falla en el bind ya ha creado su trigger y su socket (y, con su despachador, sus hilos de
    trabajo), y waitress no los cierra. Reintentando cada minuto durante horas se acumularían: aquí, decenas de intentos
    fallidos no dejan nada."""
    import os
    import threading
    monkeypatch.setattr(servidor, "CANAL_ESPERA", 30.0)
    caplog.set_level(logging.INFO, logger="boveda")
    puerto = _puerto_libre()
    ocupado = _ocupar(puerto)
    fds, hilos = len(os.listdir("/proc/self/fd")), threading.active_count()
    config = Config(agentes_nodos=(ETIQUETA,), agentes_escucha=f"127.0.0.1:{puerto}")
    hilo = servidor._canal_agentes(_app_que_no_se_llama, config)
    parar(hilo)
    assert _esperar(lambda: len(_registros(caplog, logging.WARNING)) >= 20), "pocos reintentos para medir"
    assert threading.active_count() == hilos + 1, "solo el hilo del canal: ningún hilo de trabajo de los intentos"
    assert len(os.listdir("/proc/self/fd")) <= fds + 1, "los intentos fallidos no dejan descriptores abiertos"
    ocupado.close()
    assert _esperar(lambda: _abierto(caplog))
    assert threading.active_count() == hilos + 1 + servidor.CANAL_HILOS, "abierto: sus hilos de trabajo, una vez"

def test_si_el_canal_se_cae_lo_dice_y_vuelve_a_abrir(rapido, parar, caplog, monkeypatch):
    """Un fallo dentro del servidor ya abierto tampoco mata el canal en silencio."""
    caplog.set_level(logging.INFO, logger="boveda")
    real = waitress.create_server
    servidores = []

    class Cae:
        def __init__(self, s):
            self.s, self.trigger, self._map, self.task_dispatcher = s, s.trigger, s._map, s.task_dispatcher

        def run(self):
            raise RuntimeError("se rompió el bucle")

        def close(self):
            self.s.close()
            self.task_dispatcher.shutdown()

    def create_server(app, **kw):
        s = real(app, **kw)
        servidores.append(s)
        return Cae(s) if len(servidores) == 1 else s
    monkeypatch.setattr(waitress, "create_server", create_server)
    config = Config(agentes_nodos=(ETIQUETA,), agentes_escucha=f"127.0.0.1:{_puerto_libre()}")
    hilo = servidor._canal_agentes(_app_que_no_se_llama, config)
    parar(hilo)
    assert _esperar(lambda: len(servidores) >= 2), "tras caerse, el canal vuelve a abrir"
    caida = [r for r in _registros(caplog, logging.ERROR) if "se cayó" in r.getMessage()]
    assert caida and caida[0].exc_info, "la caída queda en el diario con su traza"


def test_un_fallo_inesperado_queda_en_el_diario_y_el_canal_vuelve_a_empezar(rapido, parar, caplog, monkeypatch):
    """Cualquier excepción, no solo la del bind: queda con su traza en el diario de la bóveda (no solo en stderr, como
    la de un hilo que muere) y el canal vuelve a empezar."""
    caplog.set_level(logging.INFO, logger="boveda")
    real = servidor._abrir
    llamadas = []

    def abrir(*a):
        llamadas.append(1)
        if len(llamadas) == 1:
            raise ValueError("algo que nadie esperaba")
        return real(*a)
    monkeypatch.setattr(servidor, "_abrir", abrir)
    config = Config(agentes_nodos=(ETIQUETA,), agentes_escucha=f"127.0.0.1:{_puerto_libre()}")
    hilo = servidor._canal_agentes(_app_que_no_se_llama, config)
    parar(hilo)
    assert _esperar(lambda: _abierto(caplog)), "tras el fallo, el canal vuelve a empezar y abre"
    fallo, = [r for r in _registros(caplog, logging.ERROR) if "fallo inesperado" in r.getMessage()]
    assert fallo.exc_info and "algo que nadie esperaba" in str(fallo.exc_info[1])

def test_la_web_arranca_despues_de_tailscaled_sin_exigirlo():
    """Con Tailscale en el equipo, la web (y su canal) arrancan después de tailscaled. Donde no lo hay, nada cambia:
    `After=` solo ordena, no exige."""
    import configparser
    import pathlib
    unidad = configparser.ConfigParser(strict=False, interpolation=None)
    unidad.read(pathlib.Path(__file__).resolve().parent.parent / "empaquetado/boveda.service", encoding="utf-8")
    assert "tailscaled.service" in unidad["Unit"]["After"].split()
    for clave in ("Wants", "Requires", "BindsTo", "Requisite"):
        assert "tailscaled" not in unidad["Unit"].get(clave, "")
