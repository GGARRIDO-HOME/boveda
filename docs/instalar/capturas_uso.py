"""Saca las capturas de «después de instalar» para la guía (docs/instalar/img/1x-*.png): conectar un nodo en «Nodos» y
entregar un primer secreto a un CT.

Arranca la web con el motor DOBLE de las pruebas (tests: boveda/motor/doble.py), en una carpeta temporal, sin root ni
red: el nodo no existe (su clave de servidor es de juguete) y nada sale de la máquina. Las pantallas son las de verdad.

    python docs/instalar/capturas_uso.py          # con playwright instalado (pip install playwright)
"""
import base64
import os
import pathlib
import shutil
import socket
import sys
import tempfile
import threading

RAIZ = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(RAIZ), str(RAIZ / "tests")]

from playwright.sync_api import sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

from boveda import nodos_conexion as NC  # noqa: E402
from boveda import seguridad as S  # noqa: E402
from boveda.app import create_app  # noqa: E402
from boveda.config import Config  # noqa: E402
from boveda.motor.doble import MotorDoble  # noqa: E402

SALIDA = RAIZ / "docs" / "instalar" / "img"
FRASE = "una frase de ejemplo bastante larga"
ANCHO = 900
# Una clave de servidor de juguete para el nodo (no es de ninguna máquina).
BLOB = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(1, 33))).decode()


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> None:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="capturas-uso-"))
    estado = tmp / "estado"
    os.environ["CAPTURAS_ESTADO"] = str(estado)
    (estado / ".ssh").mkdir(parents=True, mode=0o700)
    (estado / "identidad.age").write_bytes(b"de-juguete")
    (estado / ".ssh/id_ed25519_nodos.pub").write_text(f"ssh-ed25519 {BLOB} boveda-nodos\n")
    S.abrir_identidad = lambda cifrada, frase: bytearray(b"AGE-SECRET-KEY-1JUGUETE")   # sin scrypt: es de juguete
    NC.escanear = lambda host, puerto=22: [("ssh-ed25519", BLOB, NC.huella(BLOB))]
    cfg = Config(estado=estado, identidad=estado / "identidad.age", cookie_segura=False)
    doble = MotorDoble()
    doble.sin_env = {199}
    app = create_app(cfg, motor=doble)
    puerto = puerto_libre()
    base = f"http://localhost:{puerto}"
    srv = make_server("127.0.0.1", puerto, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            chrome = os.environ.get("CHROME") or shutil.which("google-chrome")
            nav = p.chromium.launch(executable_path=chrome) if chrome else p.chromium.launch()
            pag = nav.new_page(viewport={"width": ANCHO, "height": 700})
            pag.on("dialog", lambda d: d.accept())       # los «¿seguro?» de la web: se acepta, como haría la persona
            recorrer(pag, base)
            nav.close()
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"Capturas en {SALIDA}")


def foto(pag, nombre: str) -> None:
    pag.screenshot(path=str(SALIDA / f"{nombre}.png"), full_page=True)
    print("  ", nombre)


def pulsar(pag, texto: str) -> None:
    pag.get_by_role("button", name=texto, exact=True).first.click()
    confirmar = pag.locator("#confirmar-global[open]")       # 0.4.14: el «¿Seguro?» de la web es un diálogo propio
    if confirmar.count():
        with pag.expect_navigation():
            confirmar.get_by_role("button", name="Sí, seguir").click()
    pag.wait_for_load_state()


def recorrer(pag, base: str) -> None:
    pag.goto(f"{base}/desbloquear")
    pag.locator("#frase").fill(FRASE)
    pag.locator("form button[type=submit]").first.click()
    pag.wait_for_load_state()

    # Nodos: 1. la orden para el nodo
    pag.goto(f"{base}/nodos")
    pag.locator("#ct").fill("140")
    pulsar(pag, "Ver la orden")
    foto(pag, "10-nodos-orden")
    # 2. el bloque, pegado en el nodo, deja su oferta: al recargar sale «Conectar»
    estado = pathlib.Path(os.environ["CAPTURAS_ESTADO"])
    (estado / NC.OFRECIDOS).mkdir(exist_ok=True)
    (estado / NC.OFRECIDOS / "pve.json").write_text(
        '{"version": 1, "nodo": "pve", "host": "192.0.2.10", "puerto": 22, "tipo": "ssh-ed25519", "blob": "%s"}' % BLOB)
    pag.goto(f"{base}/nodos")
    foto(pag, "11-nodos-listo")
    pulsar(pag, "Conectar pve")
    foto(pag, "12-nodos-conectado")

    # Un programa en el CT de prueba, con su secreto, en un solo formulario
    pag.goto(f"{base}/programas/nuevo")
    pag.locator("#servicio").fill("prueba")
    pag.locator("#ct").fill("199")
    pag.locator("#reinicio").select_option("ninguno")
    pag.locator("input[name=v0_var]").fill("PRUEBA_TOKEN")
    foto(pag, "13-programa-nuevo")
    pulsar(pag, "Crear y ver qué se entregaría")
    foto(pag, "14-programa-ensayo")
    pulsar(pag, "Entregar")
    foto(pag, "15-entregado")
    pag.goto(f"{base}/programas/prueba")
    foto(pag, "16-programa")
    pag.goto(f"{base}/")
    foto(pag, "17-infraestructura")

if __name__ == "__main__":
    main()
