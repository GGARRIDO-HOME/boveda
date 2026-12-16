"""El asistente de arranque (G3): solo sin identidad ni datos, CSRF, el rescate una sola vez y no-cache."""
import os
import re
import stat
import pathlib

import pyrage
import pytest
import yaml

from banco_repos import SENTINELA, descifrar, git, sops
from boveda import arranque as ARR
from boveda import nuevo as N
from boveda import seguridad as S
from boveda.app import create_app
from boveda.config import Config
from conftest import csrf_de

FRASE = "frase nueva de juguete larga"
RESCATE_RE = re.compile(r"AGE-SECRET-KEY-[0-9A-Z]+")


class Reloj:
    t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def sin_boveda(tmp_path):
    base = tmp_path / "bov"
    cfg = Config(modo="taller", estado=base / "estado", identidad=base / "estado/identidad.age",
                 datos=base / "datos", sin_tailscale=True, cookie_segura=False, diario=base / "estado",
                 cerrojo=base / "estado/cerrojo")
    cfg.estado.mkdir(parents=True)
    app = create_app(cfg, reloj=Reloj())
    return app, cfg


def _post(cliente, csrf, frase=FRASE, repetida=FRASE):
    return cliente.post("/arranque", data={"_csrf": csrf, "frase": frase, "frase2": repetida})


def test_sin_boveda_todo_va_al_asistente(sin_boveda):
    app, _ = sin_boveda
    r = app.test_client().get("/salud")
    assert r.status_code == 302 and r.headers["Location"].endswith("/arranque")


def test_sin_cookie_el_post_no_pasa(sin_boveda):
    app, cfg = sin_boveda
    r = app.test_client().post("/arranque", data={"frase": FRASE, "frase2": FRASE})
    assert r.status_code == 403
    assert not cfg.identidad.exists() and not cfg.datos.exists()


def test_la_pagina_lleva_no_cache(sin_boveda):
    app, _ = sin_boveda
    r = app.test_client().get("/arranque")
    assert r.status_code == 200
    cc = r.headers["Cache-Control"]
    assert "no-store" in cc and "no-cache" in cc and "must-revalidate" in cc
    assert r.headers["Pragma"] == "no-cache" and r.headers["Expires"] == "0"


def test_csrf_mal_da_403_y_no_crea_nada(sin_boveda):
    app, cfg = sin_boveda
    c = app.test_client()
    c.get("/arranque")
    r = _post(c, "token-inventado")
    assert r.status_code == 403
    assert not cfg.identidad.exists() and not cfg.datos.exists()


def test_frase_corta_o_distinta_no_crea_nada(sin_boveda):
    app, cfg = sin_boveda
    c = app.test_client()
    c.get("/arranque")
    csrf = csrf_de(c, "/arranque")
    assert _post(c, csrf, frase="corta", repetida="corta").status_code == 400
    assert _post(c, csrf, frase=FRASE, repetida=FRASE + " x").status_code == 400
    assert not cfg.identidad.exists() and not cfg.datos.exists()


def test_crea_la_boveda_y_enseña_el_rescate_una_vez(sin_boveda):
    app, cfg = sin_boveda
    c = app.test_client()
    c.get("/arranque")
    csrf = csrf_de(c, "/arranque")
    r = _post(c, csrf)
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    rescate = RESCATE_RE.search(html).group(0)
    # Identidad con frase, 0600, y se abre con la frase.
    assert stat.S_IMODE(os.stat(cfg.identidad).st_mode) == 0o600
    claves = S.abrir_identidad(cfg.identidad.read_bytes(), FRASE)
    humana = bytes(claves).decode().strip()
    S.borrar(claves)
    pub_humana = str(pyrage.x25519.Identity.from_str(humana).to_public())
    # El repo de datos: esquema 1, dos destinatarios (humano y rescate), y una sola confirmación.
    datos = cfg.datos
    assert yaml.safe_load((datos / "boveda.yaml").read_text())["origen"] == "boveda"
    dests = N.destinatarios_de(datos / N.RUTAS_POR_DEFECTO["servicios"])
    assert pub_humana in dests and len(dests) == 2
    assert git(datos, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    # El rescate abre el repo también.
    assert descifrar(datos / N.RUTAS_POR_DEFECTO["infra"], rescate).strip() == b"{}"
    assert descifrar(datos / N.RUTAS_POR_DEFECTO["infra"], humana).strip() == b"{}"
    # Y ya no se puede volver a usar.
    assert c.get("/arranque").status_code == 409
    csrf2 = csrf_de(c, "/salud")
    r2 = _post(c, csrf2, frase="otra frase distinta y larga")
    assert r2.status_code == 409
    assert cfg.identidad.read_bytes() == pathlib.Path(cfg.identidad).read_bytes()
    assert descifrar(datos / N.RUTAS_POR_DEFECTO["infra"], humana).strip() == b"{}"


def test_el_rescate_no_queda_en_ningun_sitio_salvo_la_respuesta(sin_boveda, caplog):
    import logging
    app, cfg = sin_boveda
    caplog.set_level(logging.DEBUG)
    c = app.test_client()
    c.get("/arranque")
    csrf = csrf_de(c, "/arranque")
    rescate = RESCATE_RE.search(_post(c, csrf).get_data(as_text=True)).group(0)
    trozo = rescate[-12:]
    for raiz in (cfg.estado, cfg.datos):
        for f in raiz.rglob("*"):
            if f.is_file():
                assert trozo.encode() not in f.read_bytes(), f
    assert rescate not in caplog.text and trozo not in caplog.text
    assert SENTINELA not in caplog.text


def test_la_auditoria_no_lleva_la_frase_ni_el_rescate(sin_boveda):
    app, cfg = sin_boveda
    c = app.test_client()
    c.get("/arranque")
    rescate = RESCATE_RE.search(_post(c, csrf_de(c, "/arranque")).get_data(as_text=True)).group(0)
    texto = cfg.auditoria.read_text() if cfg.auditoria.exists() else ""
    assert rescate not in texto and FRASE not in texto
    assert "arranque" in texto


def test_tras_crear_queda_anclada_sin_pasar_por_salud(sin_boveda):
    app, cfg = sin_boveda
    c = app.test_client()
    c.get("/arranque")
    _post(c, csrf_de(c, "/arranque"))
    assert c.get("/").status_code == 200          # 0.4.15: la portada (el árbol) con una bóveda recién creada
    r = c.get("/salud")
    assert r.status_code == 200
    pagina = re.sub(rb"<dialog.*?</dialog>", b"", r.data, flags=re.S)   # 0.4.14: las ayudas explican «solo lectura»
    assert b"solo lectura" not in pagina and b"no hay ancla" not in pagina
    ancla = (cfg.estado / "motor-anclado").read_text()
    assert "datos=" in ancla and ancla.split("datos=")[1].strip() == git(cfg.datos, "rev-parse", "HEAD").stdout.strip()
    assert "arranque-ancla" in cfg.auditoria.read_text() and "anclada" in cfg.auditoria.read_text()


def test_anclada_al_crear_sigue_guardando_lo_vigilado(sin_boveda):
    # Anclada por el asistente no quiere decir inmune: cambiar .sops.yaml desancla, como siempre.
    app, cfg = sin_boveda
    c = app.test_client()
    c.get("/arranque")
    _post(c, csrf_de(c, "/arranque"))
    (cfg.datos / ".sops.yaml").write_text((cfg.datos / ".sops.yaml").read_text() + "# cambio\n")
    git(cfg.datos, "commit", "-qam", "cambio ajeno")
    e = app.extensions["boveda"]["motor"].estado_motor()
    # Un commit que no escribió la bóveda desancla antes que nada: es lo primero que se mira.
    assert not e.anclado and "no lo escribió la bóveda" in e.motivo


class _MotorFalso:
    def __init__(self, motivo, head="", datos_head="a" * 40):
        self._e = type("E", (), {"anclado": False, "motivo": motivo, "head": head, "datos_head": datos_head})()
        self.aceptado = []

    def estado_motor(self):
        return self._e

    def aceptar_motor(self, esperado, datos):
        self.aceptado.append((esperado, datos))
        return esperado or datos


def test_no_ancla_si_el_motor_no_esta_verificado(tmp_path, monkeypatch):
    from boveda import propio as PR
    cfg = Config(modo="taller", estado=tmp_path, diario=tmp_path, datos=tmp_path / "d")
    monkeypatch.setattr(PR, "heads_escritos", lambda diario, raiz: {"a" * 40})
    m = _MotorFalso("el motor no está verificado (falta VERIFICADO): lo instala empaquetado/instalar.sh")
    assert ARR.anclar_recien_creada(m, cfg) is False
    assert m.aceptado == []


def test_no_ancla_un_head_que_no_escribio_la_boveda(tmp_path, monkeypatch):
    from boveda import propio as PR
    cfg = Config(modo="taller", estado=tmp_path, diario=tmp_path, datos=tmp_path / "d")
    monkeypatch.setattr(PR, "heads_escritos", lambda diario, raiz: set())
    m = _MotorFalso("no hay ancla de los datos: acéptalos en Salud")
    assert ARR.anclar_recien_creada(m, cfg) is False
    assert m.aceptado == []


def test_no_ancla_si_el_motivo_no_es_de_falta_de_ancla(tmp_path, monkeypatch):
    from boveda import propio as PR
    cfg = Config(modo="taller", estado=tmp_path, diario=tmp_path, datos=tmp_path / "d")
    monkeypatch.setattr(PR, "heads_escritos", lambda diario, raiz: {"a" * 40})
    m = _MotorFalso("cambió .sops.yaml, ops/ o los hooks desde el ancla de los datos")
    assert ARR.anclar_recien_creada(m, cfg) is False
    assert m.aceptado == []


def test_si_falla_a_mitad_no_queda_nada(sin_boveda, monkeypatch):
    app, cfg = sin_boveda
    monkeypatch.setattr(N, "confirmar", lambda *a, **k: (_ for _ in ()).throw(N.ErrorNuevo("forzado")))
    c = app.test_client()
    c.get("/arranque")
    r = _post(c, csrf_de(c, "/arranque"))
    assert r.status_code == 400
    assert not cfg.identidad.exists() and not cfg.datos.exists()


def test_con_identidad_y_sin_datos_no_es_asistente(tmp_path):
    cfg = Config(modo="taller", estado=tmp_path / "e", identidad=tmp_path / "id.age", datos=tmp_path / "d",
                 sin_tailscale=True)
    (tmp_path / "id.age").write_bytes(b"x")
    assert not ARR.pendiente(cfg)


def test_hecho_sale_con_el_color_de_exito_tambien_en_oscuro():
    # El aviso «Hecho.» usaba el fondo ámbar (de avisos) en modo oscuro. Ahora tiene su propio fondo de éxito.
    plantilla = (pathlib.Path(__file__).resolve().parent.parent / "boveda/templates/resultado.html").read_text()
    assert "'exito' if ok else 'grave'" in plantilla
    css = (pathlib.Path(__file__).resolve().parent.parent / "boveda/static/estilo.css").read_text()
    assert ".aviso.exito { background: var(--exito-fondo);" in css
    bloques_oscuros = css.split("prefers-color-scheme: dark")[1].split(":root[data-theme=\"dark\"]")[0]
    assert "--exito-fondo:" in bloques_oscuros
    assert "--exito-fondo:" in css.split(':root[data-theme="dark"]')[1].split("}")[0]


def test_la_boveda_recien_creada_se_ancla_con_el_texto_de_la_053(tmp_path, monkeypatch):
    """0.5.3 cambió el texto de «sin ancla del motor» (sin jerga); la bóveda recién creada se sigue anclando sola."""
    from boveda import propio as PR
    cfg = Config(modo="taller", estado=tmp_path, diario=tmp_path, datos=tmp_path / "d")
    monkeypatch.setattr(PR, "heads_escritos", lambda diario, raiz: {"a" * 40})
    m = _MotorFalso("todavía no se ha aceptado ninguna versión: revísala y acéptala al desbloquear")
    assert ARR.anclar_recien_creada(m, cfg) is True
