"""Saca las capturas del asistente de instalación para la guía (docs/instalar/img/).

Arranca la web en modo instalación con el ayudante FALSO de las pruebas (tests/ayudante_falso.py), en una carpeta
temporal y sin root, y la recorre con Chromium sin pantalla (Playwright), como haría una persona: antes y después de
cada paso. La clave de rescate que se ve en la captura se tapa: es de esta instalación de usar y tirar, pero en una
imagen no debe parecer una clave de verdad.

    python docs/instalar/capturas.py          # con playwright instalado (pip install playwright)
"""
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

from ayudante_falso import AyudanteFalso  # noqa: E402
from boveda import acceso as AC  # noqa: E402
from boveda.app import create_app  # noqa: E402
from boveda.config import Config  # noqa: E402

SALIDA = RAIZ / "docs" / "instalar" / "img"
CODIGO = "ABCD-EFGH-JKLM-NP23"
CLAVE = "contraseña-de-ejemplo-larga"
FRASE = "una frase de ejemplo bastante larga"
LOGIN = "ana@ejemplo"
ANCHO = 900
RAIZ_TMP = ""


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> None:
    SALIDA.mkdir(parents=True, exist_ok=True)
    # Las rutas de una instalación de verdad, colgadas de una carpeta temporal que se borra de las imágenes.
    global RAIZ_TMP
    RAIZ_TMP = tempfile.mkdtemp(prefix="capturas-")
    tmp = pathlib.Path(RAIZ_TMP)
    lib = tmp / "var/lib/boveda"
    lib.mkdir(parents=True, mode=0o700)
    (tmp / "srv/boveda/datos").mkdir(parents=True, mode=0o700)
    (tmp / "etc/boveda").mkdir(parents=True)
    puerto = puerto_libre()
    base = f"http://localhost:{puerto}"
    with AyudanteFalso(tmp / "ayudante.sock", marca=tmp / "etc/boveda/instalada") as ayudante:
        cfg = Config(modo="produccion", motor=tmp / "opt/boveda/actual", estado=lib, identidad=lib / "humano.age",
                     datos=tmp / "srv/boveda/datos", marca=tmp / "etc/boveda/instalada", ayudante_socket=ayudante.ruta,
                     pimienta=lib / "pimienta-huellas",
                     cookie_segura=False, escucha="127.0.0.1", acceso="clave", url=base)
        app = create_app(cfg)
        srv = make_server("127.0.0.1", puerto, app, threaded=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        enlace = AC.Almacen(cfg.estado).crear_enlace("ana", 15)
        ayudante.emitir_codigo(CODIGO)
        try:
            with sync_playwright() as p:
                chrome = os.environ.get("CHROME") or shutil.which("google-chrome")
                nav = p.chromium.launch(executable_path=chrome) if chrome else p.chromium.launch()
                pag = nav.new_page(viewport={"width": ANCHO, "height": 700},
                                   extra_http_headers={"Tailscale-User-Login": LOGIN}, accept_downloads=True)
                recorrer(pag, base, enlace)
                nav.close()
        finally:
            srv.shutdown()
    print(f"Capturas en {SALIDA}")


# Las que usan las guías (docs/instalar/servidor.md y proxmox.md). Con CAPTURAS_TODAS=1 se guardan todas.
USADAS = {"01-usuario-contrasena", "02-codigo", "03-identidad", "04-identidad-rescate", "05-datos",
          "06-preparar", "07-preparar-hecho", "08-kit", "09-instalada"}


def foto(pag, nombre: str) -> None:
    if nombre not in USADAS and not os.environ.get("CAPTURAS_TODAS"):
        return
    pag.evaluate("""() => document.querySelectorAll('pre.revelado').forEach(e =>
        e.textContent = 'AGE-SECRET-KEY-1…  (aquí sale tu clave de rescate: apúntala)')""")
    pag.evaluate("""(raiz) => { const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        for (let n = w.nextNode(); n; n = w.nextNode()) n.nodeValue = n.nodeValue.split(raiz).join(''); }""", RAIZ_TMP)
    pag.screenshot(path=str(SALIDA / f"{nombre}.png"), full_page=True)
    print("  ", nombre)


def pulsar(pag, texto: str) -> None:
    pag.get_by_role("button", name=texto).click()
    pag.wait_for_load_state()


def recorrer(pag, base: str, enlace: str) -> None:
    # Tu usuario de la web: el enlace de un solo uso
    pag.goto(f"{base}/acceso/enlace?t={enlace}")
    foto(pag, "01-usuario-contrasena")
    campos = pag.locator("input[type=password]")
    for i in range(campos.count()):
        campos.nth(i).fill(CLAVE)
    pulsar(pag, "Guardar y entrar")
    # Como en una instalación de verdad: al guardar la contraseña, la web lleva sola a la página del código.
    if not pag.url.rstrip("/").endswith("/instalar"):
        raise SystemExit(f"tras la contraseña no fue al asistente, sino a {pag.url}")
    foto(pag, "02-codigo")
    pag.locator("input[name=codigo]").fill(CODIGO)
    pulsar(pag, "Entrar")

    # 1. Tu identidad
    foto(pag, "03-identidad")
    pag.locator("#frase").fill(FRASE)
    pag.locator("#frase2").fill(FRASE)
    pulsar(pag, "Crear la identidad")
    foto(pag, "04-identidad-rescate")

    # 2. Tus datos
    pag.get_by_role("link", name="Siguiente: Tus datos →").click()
    pag.wait_for_load_state()
    pag.evaluate("() => document.querySelectorAll('details.opcion').forEach(d => d.open = true)")
    foto(pag, "05-datos")
    pulsar(pag, "Crear bóveda nueva")

    # 3. Preparar
    pag.get_by_role("link", name="Siguiente: Preparar la bóveda →").click()
    pag.wait_for_load_state()
    foto(pag, "06-preparar")
    pag.locator("#frase").fill(FRASE)
    pulsar(pag, "Preparar")
    foto(pag, "07-preparar-hecho")

    # 4. Tu kit
    pag.get_by_role("link", name="Siguiente: Tu kit de recuperación →").click()
    pag.wait_for_load_state()
    foto(pag, "08-kit")
    with pag.expect_download():
        pag.get_by_role("button", name="1. Descargar el kit (una sola vez)").click()
    pag.locator("input[name=confirmo]").check()
    pulsar(pag, "2. Lo he guardado: terminar la instalación")
    foto(pag, "09-instalada")

if __name__ == "__main__":
    main()
