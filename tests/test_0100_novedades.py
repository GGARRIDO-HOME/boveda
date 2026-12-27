"""0.10.0: el Resumen avisa de lo que hay fuera: una versión nueva y cambios del repositorio de datos sin traer.

Con una versión publicada y un cambio del mapa esperando en el repositorio, el Resumen no decía nada. Y dar un secreto de
alta sin haber traído antes separa las dos copias de los datos. Con git de verdad y el remoto en una carpeta.
"""
import subprocess
import threading
import time

import pytest

from boveda import novedades as NOV
from boveda import remoto as REM
from boveda import versiones_web as VW
from boveda.motor.contrato import EstadoMotor
from tests.test_060_remoto import bare, commit, git, repo


@pytest.fixture
def copias(app, tmp_path):
    """El repo de datos de la bóveda con su remoto, y otra copia desde la que alguien sube cambios."""
    cfg = app.config["BOVEDA"]
    datos, remoto, otra = repo(tmp_path / "copia/datos"), bare(tmp_path / "remoto.git"), tmp_path / "otra"
    cfg.datos = datos
    assert REM.conectar(cfg, datos, str(remoto)).ok and REM.subir(cfg, datos).ok
    subprocess.run(["git", "clone", "-q", str(remoto), str(otra)], check=True)
    return datos, otra


def llega(otra, nombre="mapa.txt"):
    commit(otra, nombre, "nuevo\n")
    git(otra, "push", "-q", "origin", "main")


def test_mirar_cuenta_lo_que_falta_y_no_toca_los_datos(app, copias):
    datos, otra = copias
    llega(otra)
    cfg, antes = app.config["BOVEDA"], git(datos, "rev-parse", "HEAD").stdout
    assert REM.cuentas(cfg, datos) == (0, 0), "sin mirar, no se sabe"
    assert REM.mirar(cfg, datos).ok and REM.cuentas(cfg, datos) == (0, 1)
    assert git(datos, "rev-parse", "HEAD").stdout == antes and not (datos / "mapa.txt").exists()
    assert REM.asuntos_por_traer(cfg, datos) == ["cambia mapa.txt"]


def test_el_boton_busca_y_el_resumen_lo_ensena(abierto, copias):
    _, otra = copias
    llega(otra)
    assert 'data-clave="traer"' not in abierto.get("/").get_data(as_text=True)
    r = abierto.post("/novedades")
    assert r.status_code == 302 and r.headers["Location"].endswith("/#novedades")
    html = abierto.get("/").get_data(as_text=True)
    assert 'data-clave="traer"' in html and "1 cambio(s) en el repositorio de datos sin traer" in html
    assert "Llega: cambia mapa.txt." in html and 'action="/repositorio/traer"' in html
    assert "Tráelos antes de cambiar nada aquí" in html and "Última búsqueda" in html


def test_un_asunto_raro_no_se_cuela(app, abierto, copias):
    datos, otra = copias
    (otra / "x").write_text("x")
    git(otra, "add", "x")
    git(otra, "commit", "-q", "-m", "<script>alert(1)</script>\u202eoculto")
    git(otra, "push", "-q", "origin", "main")
    abierto.post("/novedades")
    html = abierto.get("/").get_data(as_text=True)
    assert "<script>alert" not in html and "\u202e" not in html and "&lt;script&gt;" in html


def test_si_las_copias_se_separan_es_grave_y_no_ofrece_traer(abierto, copias):
    datos, otra = copias
    llega(otra)
    commit(datos, "aqui.txt", "alta en la web\n")
    abierto.post("/novedades")
    html = abierto.get("/").get_data(as_text=True)
    assert 'class="grave" data-clave="separadas"' in html and 'data-clave="traer"' not in html
    assert 'action="/repositorio/traer"' not in html


def test_un_fallo_se_dice_y_no_tumba_el_resumen(abierto, copias, tmp_path):
    (tmp_path / "remoto.git").rename(tmp_path / "se-fue.git")
    assert abierto.post("/novedades").status_code == 302
    html = abierto.get("/").get_data(as_text=True)
    assert 'id="novedades-repositorio"' in html


def test_version_nueva_en_pendiente_y_en_la_campana(abierto, monkeypatch):
    from boveda import pendiente as PEN
    monkeypatch.setattr(VW, "version_nueva", lambda: {"nueva": "v9.0.0", "actual": "v0.10.0"})
    html = abierto.get("/").get_data(as_text=True)
    assert 'class="leve" data-clave="version"' in html and "Hay una versión nueva de la bóveda: v9.0.0" in html
    assert PEN.contar([{"g": "leve", "clave": "version"}]) == 1


def test_sin_desbloquear_no_se_busca_ni_se_ofrece(nav, copias, monkeypatch):
    monkeypatch.setattr(NOV, "buscar_si_toca", lambda *a: pytest.fail("sin sesión no se sale a la red"))
    html = nav.get("/").get_data(as_text=True)
    assert 'action="/novedades"' not in html
    assert nav.post("/novedades").status_code == 403


# ── en segundo plano ─────────────────────────────────────────────────────────
@pytest.fixture
def produccion(app, monkeypatch):
    app.config["BOVEDA"].modo = "personal"
    veces = []
    monkeypatch.setattr(NOV, "_mirar", lambda: (veces.append(threading.current_thread().name),
                                                NOV._guardar({"cuando": time.time()})))
    return app, veces


def test_se_busca_como_mucho_cada_cuarto_de_hora(produccion):
    app, veces = produccion
    with app.test_request_context():
        NOV.buscar_si_toca(app, 5)
        NOV.buscar_si_toca(app, 5)
        assert veces == ["boveda-novedades"]
        NOV._guardar({"cuando": time.time() - NOV.CADA - 1})
        NOV.buscar_si_toca(app, 5)
    assert len(veces) == 2


def test_en_el_taller_no_se_sale_a_la_red(app, monkeypatch):
    veces = []
    monkeypatch.setattr(NOV, "_mirar", lambda: veces.append(1))
    app.config["BOVEDA"].modo = "taller"
    with app.test_request_context():
        NOV.buscar_si_toca(app, 5)
    assert veces == [], "la demo y el taller no salen a la red"


def test_un_remoto_lento_no_hace_esperar_a_la_pagina(app, monkeypatch):
    app.config["BOVEDA"].modo = "personal"
    suelta = threading.Event()
    monkeypatch.setattr(NOV, "_mirar", lambda: suelta.wait(10))
    with app.test_request_context():
        t = time.monotonic()
        NOV.buscar_si_toca(app, 0.05)
        assert time.monotonic() - t < 2
        assert NOV._buscando.locked()
        suelta.set()
        assert NOV._buscando.acquire(timeout=5), "al acabar deja buscar otra vez"
        NOV._buscando.release()


def test_lo_que_se_guarda_de_la_busqueda_es_solo_tuyo(app, copias):
    with app.test_request_context():
        NOV.buscar_ahora()
        assert NOV._ruta().stat().st_mode & 0o077 == 0
        assert set(NOV.ultima()) == {"cuando", "problema_version", "problema_repositorio"}
        NOV._ruta().write_text("{roto")
        assert NOV.ultima() == {}


# ── «Traer» lleva a aceptar ──────────────────────────────────────────────────
def test_traer_lleva_a_aceptar_si_hay_algo_que_revisar(abierto, doble, monkeypatch):
    traer = doble.traer

    def y_queda_por_aceptar():
        r = traer()
        monkeypatch.setattr(doble, "estado_motor", lambda: EstadoMotor(
            False, "a" * 40, "a" * 40, [], "", "datos nuevos", datos_head="d" * 40, datos_ancla="c" * 40))
        return r
    monkeypatch.setattr(doble, "traer", y_queda_por_aceptar)
    r = abierto.post("/repositorio/traer")
    assert r.status_code == 302 and r.headers["Location"].endswith("/aceptar")


def test_traer_sin_nada_que_aceptar_lo_dice_como_siempre(abierto, doble):
    r = abierto.post("/repositorio/traer")
    assert r.status_code == 200 and "Traído." in r.get_data(as_text=True)
