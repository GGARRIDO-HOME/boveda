"""0.4 · fase 2: modo personal (BOVEDA_MODO=personal). Una persona, su usuario, sin root, sin ayudante y sin
Tailscale obligatorio. El motor es el paquete instalado (como en el taller), pero con datos de verdad.
Ver docs/PERSONAL.md.
"""
import re
import sys

import pytest

from boveda.acceso_cli import main as cli_acceso
from boveda.app import create_app
from boveda.config import Config, ErrorConfig
from boveda.servidor import comprobar

CONTRA = "una contraseña larga de verdad"
FRASE = "frase nueva de juguete larga"


class Reloj:
    t = 1_000_000.0

    def __call__(self):
        return self.t


def _entorno(monkeypatch, **vars_):
    for k in [k for k in __import__("os").environ if k.startswith("BOVEDA_") or k == "HOMELAB_PIMIENTA"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in vars_.items():
        monkeypatch.setenv(k, v)


def personal(base, **kw):
    kw = {"modo": "personal", "acceso": "clave", "estado": base / "estado", "cookie_segura": False, **kw}
    cfg = Config(**kw)
    if cfg.identidad is None:
        cfg.identidad = cfg.estado / "identidad.age"
    if cfg.datos is None:
        cfg.datos = cfg.estado / "datos"
    cfg.estado.mkdir(parents=True, exist_ok=True)
    return cfg


class Cliente:
    def __init__(self, app):
        self.c = app.test_client()

    def get(self, ruta):
        return self.c.get(ruta)

    def csrf(self, ruta):
        html = self.get(ruta).get_data(as_text=True)
        m = re.search(r'name="_csrf" value="([^"]+)"', html)
        assert m, f"sin CSRF en {ruta}: {html[:300]}"
        return m.group(1)

    def post(self, ruta, datos, desde):
        return self.c.post(ruta, data={"_csrf": self.csrf(desde), **datos})

    def entrar(self):
        return self.post("/entrar", {"usuario": "ana", "contrasena": CONTRA}, "/entrar")


# ── Configuración ─────────────────────────────────────────────────────────────
def test_personal_desde_el_entorno_pone_todo_bajo_el_estado(monkeypatch, tmp_path):
    _entorno(monkeypatch, BOVEDA_MODO="personal", BOVEDA_ESTADO=str(tmp_path / "e"))
    c = Config.desde_entorno()
    assert c.modo == "personal" and c.acceso == "clave"
    assert c.identidad == tmp_path / "e/identidad.age" and c.datos == tmp_path / "e/datos"
    assert c.marca is None and not c.instalacion           # sin ayudante no hay asistente /instalar
    comprobar(c)                                             # arranca sin BOVEDA_MOTOR, sin logins y sin root


def test_personal_respeta_rutas_explicitas(monkeypatch, tmp_path):
    _entorno(monkeypatch, BOVEDA_MODO="personal", BOVEDA_ESTADO=str(tmp_path / "e"),
             BOVEDA_IDENTIDAD=str(tmp_path / "id.age"), BOVEDA_DATOS=str(tmp_path / "repo"))
    c = Config.desde_entorno()
    assert c.identidad == tmp_path / "id.age" and c.datos == tmp_path / "repo"


def test_produccion_sigue_igual_sin_rutas_por_defecto(monkeypatch, tmp_path):
    _entorno(monkeypatch, BOVEDA_ESTADO=str(tmp_path / "e"))
    c = Config.desde_entorno()
    assert c.modo == "produccion" and c.identidad is None and c.datos is None
    assert str(c.marca) == "/etc/boveda/instalada"


@pytest.mark.parametrize("kw, error", [
    ({"motor": "/opt/boveda/motor"}, "BOVEDA_MOTOR"),
    ({"sin_tailscale": True}, "BOVEDA_SIN_TAILSCALE"),
    ({"acceso": "tailscale"}, "BOVEDA_LOGINS"),
])
def test_personal_rechaza_lo_que_no_es_suyo(tmp_path, kw, error):
    with pytest.raises(ErrorConfig, match=error):
        personal(tmp_path, **kw).comprobar_modo()


def test_personal_con_tailscale_y_logins_vale(tmp_path):
    personal(tmp_path, acceso="tailscale", logins=("ana@ts",)).comprobar_modo()


def test_personal_no_abre_el_canal_de_agentes(tmp_path):
    cfg = personal(tmp_path, agentes_nodos=("tag:agentes",), agentes_escucha="100.64.1.2:8472")
    with pytest.raises(ErrorConfig, match="producción"):
        cfg.comprobar_agentes()


# ── Del primer arranque a la bóveda anclada ───────────────────────────────────
def test_sin_boveda_y_sin_entrar_no_hay_bucle_de_redirecciones(tmp_path):
    cfg = personal(tmp_path)
    c = Cliente(create_app(cfg, reloj=Reloj()))
    assert c.get("/entrar").status_code == 200
    r = c.get("/salud")
    assert r.status_code == 302 and r.headers["Location"].endswith("/entrar")
    r = c.get("/arranque")
    assert r.status_code == 302 and r.headers["Location"].endswith("/entrar")
    assert c.c.post("/arranque", data={"frase": FRASE, "frase2": FRASE}).status_code == 403
    assert not cfg.identidad.exists() and not cfg.datos.exists()


def test_personal_de_cero_a_anclada(tmp_path):
    cfg = personal(tmp_path)
    app = create_app(cfg, reloj=Reloj())
    app.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    c = Cliente(app)
    assert c.entrar().status_code == 302
    r = c.get("/salud")
    assert r.status_code == 302 and r.headers["Location"].endswith("/arranque")
    r = c.post("/arranque", {"frase": FRASE, "frase2": FRASE}, "/arranque")
    assert r.status_code == 200 and "AGE-SECRET-KEY-" in r.get_data(as_text=True)
    motor = app.extensions["boveda"]["motor"]
    assert motor.python == sys.executable and motor.motor_dir is None
    e = motor.estado_motor()
    assert e.anclado, e.motivo
    assert e.modo == "personal"
    html = c.get("/salud").get_data(as_text=True)
    assert "MODO PERSONAL" in html and "MODO TALLER" not in html


def _motor_importable() -> bool:
    import subprocess
    return subprocess.run([sys.executable, "-I", "-c", "import boveda.motor"], capture_output=True).returncode == 0


@pytest.mark.skipif(not _motor_importable(), reason="el motor corre con `python -I`: hace falta la bóveda instalada "
                                                    "en este Python (pip install -e .)")
def test_personal_de_cero_al_primer_secreto(tmp_path):
    """El primer alta en un repo recién creado (mapa con `services: {}`) fallaba: lo encontró el ensayo del 24-11."""
    cfg = personal(tmp_path)
    app = create_app(cfg, reloj=Reloj())
    app.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    c = Cliente(app)
    c.entrar()
    c.post("/arranque", {"frase": FRASE, "frase2": FRASE}, "/arranque")
    assert c.post("/desbloquear", {"frase": FRASE}, "/desbloquear").status_code == 302
    r = c.post("/secretos/nuevo", {"nombre": "primer_token", "seccion": "services", "modo": "interna",
                                   "origen": "generado", "longitud": "32", "alfabeto": "alnum"}, "/secretos/nuevo")
    assert r.status_code == 200, re.sub(r"<[^>]+>|\s+", " ", r.get_data(as_text=True))[:900]
    r = c.post("/guardar/commit", {"mensaje": "primer secreto"}, "/guardar")
    assert r.status_code == 200 and "Falló" not in r.get_data(as_text=True), r.get_data(as_text=True)[:600]
    assert "primer_token" in c.get("/secretos").get_data(as_text=True)


def test_el_aviso_de_taller_no_sale_en_personal(tmp_path):
    cfg = personal(tmp_path)
    app = create_app(cfg, reloj=Reloj())
    html = Cliente(app).get("/entrar").get_data(as_text=True)
    assert "MODO TALLER" not in html


# ── Consola ───────────────────────────────────────────────────────────────────
def test_la_consola_crea_el_estado_en_personal(monkeypatch, tmp_path, capsys):
    estado = tmp_path / "nuevo" / "estado"
    _entorno(monkeypatch, BOVEDA_MODO="personal", BOVEDA_ESTADO=str(estado))
    assert cli_acceso(["enlace", "ana"]) == 0
    assert estado.is_dir() and (estado.stat().st_mode & 0o777) == 0o700
    assert "http://127.0.0.1:8470/acceso/enlace?t=" in capsys.readouterr().out


def test_la_consola_no_crea_el_estado_en_produccion(monkeypatch, tmp_path):
    estado = tmp_path / "nuevo" / "estado"
    _entorno(monkeypatch, BOVEDA_ESTADO=str(estado))
    assert cli_acceso(["enlace", "ana"]) != 0
    assert not estado.exists()
