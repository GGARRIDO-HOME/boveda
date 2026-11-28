"""Fallos que salieron en la prueba de integración real (CT desechable, nodo2, root de verdad). Cada prueba fija
la forma del arreglo; lo que solo se ve como root (dueño ajeno del clon de descargas) lo comprobó la integración."""
import os
import pathlib
import socket
import threading

import pytest

from test_ayudante_versiones import descargas, instalador, m  # noqa: F401  (accesorios)
from boveda import ayudante as A

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")
RAIZ = pathlib.Path(__file__).resolve().parent.parent


def test_el_fetch_del_ayudante_trae_la_etiqueta_del_paquete_copiado(m, descargas, instalador):  # noqa: F811
    """Fallo de la integración (N-C3 lo cambió de raíz): el ayudante (root) traía la etiqueta del clon de la web con
    upload-pack, y por «dubious ownership» hubo que meter un safe.directory en esa orden. Ahora root trae la etiqueta
    del `git bundle` que copia a su carpeta temporal; ni upload-pack ni el clon aparecen en ninguna orden."""
    ayu = m.ayudante()
    llamadas = []
    original = ayu._git

    def espia(args, **kw):
        llamadas.append(list(args))
        return original(args, **kw)

    ayu._git = espia
    ayu._instalar_version({"etiqueta": "v0.3.0"})
    fetch = next(a for a in llamadas if "fetch" in a)
    assert not any("upload-pack" in " ".join(a) or "safe.directory" in " ".join(a) for a in llamadas)
    assert fetch[-2].endswith("paquete.bundle"), fetch


def test_el_reinicio_espera_una_pausa_antes_de_parar_la_web(m, monkeypatch):  # noqa: F811
    """Fallo de la integración: el reinicio tras «Terminar» llegaba en el mismo segundo que la respuesta del
    ayudante, y systemd paraba la web antes de que ella contestara al navegador (conexión cortada)."""
    ayu = m.ayudante()
    durmiendo = []
    monkeypatch.setattr(A.time, "sleep", lambda s: durmiendo.append(s))
    ayu._reiniciar_ahora()
    # Otras esperas del proceso (hilos de prueba) también pasan por time.sleep: se cuenta solo la pausa de reinicio.
    assert durmiendo.count(A.PAUSA_REINICIO) == 1 and A.PAUSA_REINICIO >= 2
    assert m.llamadas("systemctl") == ["restart boveda.service"]


def test_tras_un_cambio_de_version_el_ayudante_sale_despues_de_responder(m, instalador, descargas):  # noqa: F811
    """Fallo de la integración: el ayudante es un bucle de larga vida. Tras cambiar `actual`, seguía con el código
    de la versión anterior en memoria. Tras responder, sale y el socket lo relanza con el código nuevo."""
    ayu = m.ayudante()
    assert ayu._salir_tras_responder is False
    ayu._instalar_version({"etiqueta": "v0.3.0"})
    assert ayu._salir_tras_responder is True


def test_el_bucle_del_ayudante_termina_cuando_hay_que_salir(m, tmp_path):  # noqa: F811
    ayu = m.ayudante()
    ruta = tmp_path / "ayu.sock"
    servidor = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    servidor.bind(str(ruta))
    servidor.listen(1)

    def atender(conn):
        ayu._salir_tras_responder = True
        return "ok"

    ayu.atender = atender
    hilo = threading.Thread(target=ayu.bucle, args=(servidor,), daemon=True)
    hilo.start()
    cliente = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    cliente.connect(str(ruta))
    hilo.join(timeout=5)
    cliente.close()
    servidor.close()
    assert not hilo.is_alive(), "el bucle siguió aceptando tras pedir salir"


def test_las_unidades_del_ayudante_tienen_urls_validas_en_documentation():
    """Fallo de la integración: `Documentation=` llevaba texto que no es URL; systemd lo avisaba en cada carga."""
    for nombre in ("boveda-ayudante.service", "boveda-ayudante.socket", "boveda.service"):
        for linea in (RAIZ / "empaquetado" / nombre).read_text(encoding="utf-8").splitlines():
            if linea.startswith("Documentation="):
                for token in linea.split("=", 1)[1].split():
                    assert token.startswith(("https://", "http://", "man:", "file:")), (nombre, token)
