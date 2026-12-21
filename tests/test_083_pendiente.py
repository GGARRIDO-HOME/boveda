"""0.8.3: lo que falta por guardar o por subir, en la cabecera (boveda/app.py `pendiente_guardar`, remoto.por_subir).

La 0.8 quitó «Guardar» del menú y nada decía que hubiera algo pendiente: en el CT 140 quedaron sin guardar claves
nuevas y valores quitados, y se dio por hecho que se guardaba solo. Guardar y Subir siguen siendo a mano; la cabecera
lo recuerda. Cada prueba tiene su mutante en tests/mutantes.d/083-pendiente.py.
"""
import re

from boveda import remoto as REM
from test_060_remoto import Cfg, bare, commit, repo


def _boton(html):
    """0.8.5: el botón es «Publicar (N)» y abre el formulario que publica (antes, un enlace a /guardar)."""
    m = re.search(r'<summary class="boton pendiente" id="pendiente-guardar"[^>]*>.*?</svg>(.*?)</summary>\s*'
                  r'<form method="post" action="([^"]+)"', html, re.S)
    # 0.8.14: «Publicar » va en un <span class="texto-cab"> (en el móvil solo queda el número)
    return (m.group(2), re.sub(r"<[^>]+>", "", m.group(1)).strip().replace("  ", " ")) if m else None


# ── por subir (git de verdad, remoto en carpeta) ───────────────────────────────────────────────────────────────────

def test_por_subir_cuenta_los_commits_que_el_remoto_no_tiene(tmp_path):
    (tmp_path / "estado").mkdir()
    cfg = Cfg(tmp_path / "estado")
    datos, remoto = repo(tmp_path / "datos"), bare(tmp_path / "remoto.git")
    assert REM.por_subir(cfg, datos) == 0, "sin remoto no hay nada que subir"
    assert REM.conectar(cfg, datos, str(remoto)).ok and REM.subir(cfg, datos).ok
    assert REM.por_subir(cfg, datos) == 0
    commit(datos, "b.txt", "dos\n")
    commit(datos, "c.txt", "tres\n")
    assert REM.por_subir(cfg, datos) == 2
    assert REM.subir(cfg, datos).ok and REM.por_subir(cfg, datos) == 0


def test_por_subir_sin_repo_es_cero(tmp_path):
    (tmp_path / "estado").mkdir()
    (tmp_path / "nada").mkdir()
    assert REM.por_subir(Cfg(tmp_path / "estado"), tmp_path / "nada") == 0


# ── la cabecera ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_sin_nada_pendiente_no_sale_el_boton(abierto):
    assert _boton(abierto.get("/salud").get_data(as_text=True)) is None


def test_con_cambios_sin_guardar_sale_guardar_con_su_numero(abierto, doble):
    doble.sucios |= {"ops/vault-mapa.yaml", "vault/huellas.json"}
    assert _boton(abierto.get("/salud").get_data(as_text=True)) == ("/guardar/publicar", "Publicar (2)")
    # En cualquier página, no solo en la portada.
    assert _boton(abierto.get("/configuracion").get_data(as_text=True)) == ("/guardar/publicar", "Publicar (2)")


def test_guardado_sin_subir_sale_subir_y_la_pagina_lo_dice(abierto, monkeypatch):
    monkeypatch.setattr(REM, "por_subir", lambda cfg, raiz: 3)
    assert _boton(abierto.get("/salud").get_data(as_text=True)) == ("/guardar/publicar", "Publicar (3)")
    html = abierto.get("/guardar").get_data(as_text=True)
    assert "3 cambios guardados sin subir." in html
    assert "Nada se publica solo" in html


def test_primero_guardar_luego_subir(abierto, doble, monkeypatch):
    monkeypatch.setattr(REM, "por_subir", lambda cfg, raiz: 1)
    doble.sucios.add("vault/huellas.json")
    html = abierto.get("/salud").get_data(as_text=True)
    assert _boton(html)[1] == "Publicar (1)" and 'id="publicar-mensaje"' in html, "con algo sin guardar, pide el mensaje"


def test_con_la_sesion_bloqueada_no_se_cuenta(nav, doble):
    doble.sucios.add("vault/huellas.json")
    llamadas = []
    original = doble.cambios
    doble.cambios = lambda: llamadas.append(1) or original()
    assert _boton(nav.get("/salud").get_data(as_text=True)) is None
    assert not llamadas, "sin desbloquear la cabecera no pregunta al motor"


def test_si_contar_falla_la_pagina_sale_igual(abierto, doble, monkeypatch):
    def rompe():
        raise RuntimeError("git no responde")
    doble.cambios = rompe
    monkeypatch.setattr(REM, "por_subir", lambda cfg, raiz: (_ for _ in ()).throw(OSError("sin disco")))
    r = abierto.get("/salud")
    assert r.status_code == 200 and _boton(r.get_data(as_text=True)) is None


def test_sin_repo_de_datos_no_hay_nada_por_subir(tmp_path):
    (tmp_path / "estado").mkdir()
    assert REM.por_subir(Cfg(tmp_path / "estado"), None) == 0
