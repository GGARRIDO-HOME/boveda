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
    kw = {"modo": "personal", "acceso": "clave", "estado": base / "estado", "cookie_segura": False,
          "pimienta": base / "estado" / "pimienta-huellas", **kw}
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
    # 0.8.14 (A3): el alta ya queda guardada sola, con un mensaje de nombres, sin pulsar «Publicar».
    import subprocess
    ultimo = subprocess.run(["git", "-C", str(cfg.datos), "log", "-1", "--format=%s"], capture_output=True,
                            text=True).stdout.strip()
    assert ultimo == "bóveda: alta primer_token", ultimo
    assert not subprocess.run(["git", "-C", str(cfg.datos), "status", "--porcelain", "mapa"], capture_output=True,
                              text=True).stdout.strip()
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


# ── 0.5.5: lo que sacó la prueba en WSL con una bóveda personal recién creada ────────────────────────────────
def _texto(r) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r.get_data(as_text=True)))


def test_sin_boveda_el_aviso_lleva_a_arranque(tmp_path):
    cfg = personal(tmp_path)
    app = create_app(cfg, reloj=Reloj())
    app.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    c = Cliente(app)
    c.entrar()
    html = c.get("/arranque").get_data(as_text=True)
    assert 'href="/arranque"' in html and "Todavía no hay bóveda" in html
    assert "créala en Arranque" not in html                 # el aviso de antes, sin enlace


@pytest.mark.skipif(not _motor_importable(), reason="el motor corre con `python -I`: hace falta la bóveda instalada "
                                                    "en este Python (pip install -e .)")
def test_personal_recien_creada_sale_sana_y_con_fecha(tmp_path):
    import datetime
    import stat
    cfg = personal(tmp_path)
    app = create_app(cfg, reloj=Reloj())
    app.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    c = Cliente(app)
    c.entrar()
    c.post("/arranque", {"frase": FRASE, "frase2": FRASE}, "/arranque")
    # La pimienta la crea el arranque (antes, Salud: «Las huellas no están al día»), 0600 y junto a la identidad.
    assert stat.S_IMODE(cfg.pimienta.stat().st_mode) == 0o600 and len(cfg.pimienta.read_text().strip()) == 64
    assert "Todavía no hay bóveda" not in c.get("/salud").get_data(as_text=True)
    assert c.post("/desbloquear", {"frase": FRASE}, "/desbloquear").status_code == 302
    salud = _texto(c.get("/salud"))
    assert "cosa(s) que revisar" not in salud and "Las listas cuadran." in salud, salud[:1500]
    r = c.post("/secretos/nuevo", {"nombre": "eeeee", "seccion": "services", "modo": "interna", "panel": "",
                                   "nota": "", "origen": "pegado", "valor": "un valor de prueba largo"},
               "/secretos/nuevo")
    alta = _texto(r)
    assert r.status_code == 200 and "Hecho." in alta and "no se regeneraron" not in alta, alta[:900]
    assert "cosa(s) que revisar" not in _texto(c.get("/salud"))
    lista = _texto(c.get("/secretos"))
    assert "Sin cambiar hace más de un año (0)" in lista, lista[:900]
    assert f'datetime="{datetime.date.today().isoformat()}"' in c.get("/secretos/eeeee?ver=datos").get_data(as_text=True)


@pytest.mark.skipif(not _motor_importable(), reason="el motor corre con `python -I`: hace falta la bóveda instalada "
                                                    "en este Python (pip install -e .)")
def test_bovedas_de_antes_sin_pimienta_la_crean_al_dar_de_alta(tmp_path):
    cfg = personal(tmp_path)
    app = create_app(cfg, reloj=Reloj())
    app.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    c = Cliente(app)
    c.entrar()
    c.post("/arranque", {"frase": FRASE, "frase2": FRASE}, "/arranque")
    cfg.pimienta.unlink()                                   # como una bóveda creada con la 0.5.4
    c.post("/desbloquear", {"frase": FRASE}, "/desbloquear")
    alta = _texto(c.post("/secretos/nuevo", {"nombre": "otro", "seccion": "services", "modo": "interna",
                                             "origen": "generado", "longitud": "32", "alfabeto": "alnum"},
                         "/secretos/nuevo"))
    assert "Bitwarden" not in alta and "no se regeneraron" not in alta, alta[:900]
    assert cfg.pimienta.exists()
    assert "cosa(s) que revisar" not in _texto(c.get("/salud"))


def test_la_pimienta_de_personal_va_junto_a_la_identidad(monkeypatch, tmp_path):
    _entorno(monkeypatch, BOVEDA_MODO="personal", BOVEDA_ESTADO=str(tmp_path / "e"))
    assert Config.desde_entorno().pimienta == tmp_path / "e/pimienta-huellas"
    _entorno(monkeypatch, BOVEDA_MODO="personal", BOVEDA_ESTADO=str(tmp_path / "e"), BOVEDA_PIMIENTA=str(tmp_path / "p"))
    assert Config.desde_entorno().pimienta == tmp_path / "p"
    _entorno(monkeypatch)
    assert Config.desde_entorno().pimienta is None          # producción: la pone el asistente de instalación


def test_coherencia_que_se_para_dice_por_que():
    from boveda.motor import interpretes as I
    d = I.coherencia("  \x1b[31mEl registro de despliegues no es válido: algo\x1b[0m\n", 1)
    assert not d["ok"] and d["fallos"] == ["El registro de despliegues no es válido: algo"]
    assert I.coherencia("", 1)["fallos"] == ["la comprobación terminó con el código 1 sin decir por qué"]
    assert I.coherencia("OK  algo\nLas listas cuadran.\n", 0) == {"ok": True, "lineas": ["algo"], "fallos": [],
                                                                    "avisos": []}
