"""0.8.4: los ficheros enteros de vault/sops/entornos-locales.sops.yaml, vistos desde la bóveda (boveda/app.py
`entornos`, `revelar_entorno`; motor `entornos`, `revelar_entorno`).

Los .env de la VM 111 se guardaban enteros (ops/entornos-locales.py) y la bóveda no los veía: la auditoría del
18-12 los encontró registrados pero inaccesibles. La lista sale sin descifrar (en un YAML de SOPS las claves van en
claro); el contenido, como un secreto: con la frase otra vez, una vez y auditado.
Cada prueba tiene su mutante en tests/mutantes.d/084-entornos.py.
"""
import html
import json
import re
import shutil
import subprocess

import pytest

from boveda import app as A
from boveda.app import create_app
from boveda.config import Config
from boveda.motor.paquete import MotorPaquete
from conftest import FRASE, Navegador
from test_desbloqueo_real import FRASE_REAL, checkout_sops, clave_age, identidad_cifrada  # noqa: F401 - fixtures

CONTENIDO = "API_KEY=valor-entero-de-prueba-789\nOTRA=cosa\n"


def _con_ficheros(doble, monkeypatch, abre=True):
    doble.ficheros_enteros = {"development/panel/.env": CONTENIDO, "development/web/.env.local": "X=1\n"}
    monkeypatch.setattr(A, "_publicas_de", lambda clave: {"age1destinatariodeprueba"} if abre else {"age1otra"})


# ── la lista ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_sin_fichero_lo_dice(abierto):
    html = abierto.get("/entornos").get_data(as_text=True)
    assert 'id="sin-entornos"' in html
    assert abierto.get("/entornos/revelar?ruta=x").status_code == 404


def test_lista_las_rutas_sin_descifrar(abierto, doble, monkeypatch):
    _con_ficheros(doble, monkeypatch)
    html = abierto.get("/entornos").get_data(as_text=True)
    assert "development/panel/.env" in html and "development/web/.env.local" in html
    assert "valor-entero-de-prueba-789" not in html
    assert not [c for c in doble.llamadas if c[0] == "revelar_entorno"], "listar no descifra"
    assert 'href="/entornos/revelar?ruta=development/panel/.env"' in html and 'id="no-abre"' not in html


def test_si_no_esta_cifrado_para_la_boveda_lo_explica(abierto, doble, monkeypatch):
    _con_ficheros(doble, monkeypatch, abre=False)
    html = abierto.get("/entornos").get_data(as_text=True)
    assert 'id="no-abre"' in html and "sops updatekeys" in html and "age1otra" in html
    assert "/entornos/revelar?" not in html


def test_necesita_la_sesion_abierta(nav, doble, monkeypatch):
    _con_ficheros(doble, monkeypatch)
    assert nav.get("/entornos").status_code == 302
    assert nav.post("/entornos/revelar", {"ruta": "development/panel/.env", "frase": FRASE}).status_code == 403


def test_configuracion_lo_enlaza(abierto):
    assert 'href="/entornos"' in abierto.get("/configuracion").get_data(as_text=True)


# ── revelar ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_revelar_pide_la_frase_otra_vez(abierto, doble, estado, monkeypatch):
    _con_ficheros(doble, monkeypatch)
    assert abierto.post("/entornos/revelar", {"ruta": "development/panel/.env"}).status_code == 403
    # Sin frase ni se intenta abrir la identidad (no gasta un intento): queda anotado como tal.
    assert '"accion": "revelar-entorno-sin-frase"' in (estado / "auditoria.jsonl").read_text()
    assert abierto.post("/entornos/revelar", {"ruta": "development/panel/.env", "frase": "mala"}).status_code == 403
    assert not [c for c in doble.llamadas if c[0] == "revelar_entorno"]


def test_solo_rutas_de_la_lista(abierto, doble, monkeypatch):
    _con_ficheros(doble, monkeypatch)
    assert abierto.post("/entornos/revelar", {"ruta": "../../etc/shadow", "frase": FRASE}).status_code == 404
    assert abierto.get("/entornos/revelar?ruta=development/otra/.env").status_code == 404


def test_revela_una_vez_y_audita_sin_el_contenido(abierto, doble, estado, monkeypatch):
    _con_ficheros(doble, monkeypatch)
    r = abierto.post("/entornos/revelar", {"ruta": "development/panel/.env", "frase": FRASE})
    assert r.status_code == 200 and "valor-entero-de-prueba-789" in r.get_data(as_text=True)
    assert r.headers["Cache-Control"] == "no-store"
    aud = (estado / "auditoria.jsonl").read_text()
    assert '"accion": "revelar-entorno"' in aud and "development/panel/.env" in aud
    assert "valor-entero-de-prueba-789" not in aud


# ── con sops de verdad ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.skipif(not shutil.which("sops"), reason="falta sops")
def test_con_sops_de_verdad(checkout_sops, identidad_cifrada, clave_age, monkeypatch):  # noqa: F811
    raiz, estado = checkout_sops
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", "/no/existe")
    claro = json.dumps({"development/panel/.env": CONTENIDO, "development/web/.env.local": "X=1\n"})
    f = raiz / "vault" / "sops" / "entornos-locales.sops.yaml"
    r = subprocess.run(["sops", "-e", "--input-type", "json", "--output-type", "yaml", "--filename-override",
                        "vault/sops/entornos-locales.sops.yaml", "/dev/stdin"], input=claro, cwd=raiz,
                       capture_output=True, text=True, check=True)
    f.write_text(r.stdout)
    assert "valor-entero" not in f.read_text()
    m = MotorPaquete(Config(modo="taller", datos=raiz, estado=estado))
    e = m.entornos()
    assert e["rutas"] == ["development/panel/.env", "development/web/.env.local"]
    assert e["destinatarios"] == [clave_age[1]] and not e["error"]

    cfg = Config(modo="taller", datos=raiz, estado=estado, identidad=identidad_cifrada, cookie_segura=False)
    n = Navegador(create_app(cfg, motor=MotorPaquete(cfg)))
    n.get("/salud")
    assert n.desbloquear(FRASE_REAL).status_code == 302
    pagina = n.get("/entornos").get_data(as_text=True)
    assert 'id="no-abre"' not in pagina, "la clave de la sesión es destinataria: se abre"
    r = n.post("/entornos/revelar", {"ruta": "development/panel/.env", "frase": FRASE_REAL})
    assert r.status_code == 200
    m = re.search(r'<pre class="revelado"[^>]*>(.*?)</pre>', r.get_data(as_text=True), re.S)
    assert m and html.unescape(m.group(1)) == CONTENIDO, "ese fichero entero, byte a byte, y solo ese"


def test_un_fichero_que_no_es_de_sops(tmp_path):
    (tmp_path / "vault" / "sops").mkdir(parents=True)
    (tmp_path / "vault" / "sops" / "entornos-locales.sops.yaml").write_text("a: 1\n")
    m = MotorPaquete.__new__(MotorPaquete)
    m.raiz = tmp_path
    assert m.entornos()["error"] and m.entornos()["rutas"] == []
    m.raiz = tmp_path / "otro"
    assert m.entornos() is None
