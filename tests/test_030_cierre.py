"""0.3.0, cierre: el funnel único del ayudante, las versiones que no se pueden leer, el intento fallido que no deja
carpeta, las ruedas guardadas que no cuadran con el lock, el suelo de versión y el motivo de un fallo de pip.

Cada prueba tiene su mutante en tests/mutantes.d/030-cierre.py.
"""
import os
import pathlib
import shutil
import subprocess
import types
import zipfile
import hashlib

import pytest

from boveda import ayudante as A
from boveda import funnel
from boveda import versiones_web as V

from test_ayudante_instalar import RAIZ, _clave, _firmante, _rueda, correr, repo_ruedas  # noqa: F401
from test_ayudante_versiones import m, descargas, instalador  # noqa: F401
from test_versiones_web import app_v, ayudante, entorno, espia, nav  # noqa: F401


# ── 1. Un solo criterio de funnel: boveda/funnel.py ─────────────────────────────────────────────────

def _salida(texto: str, rc: int = 0):
    return types.SimpleNamespace(returncode=rc, stdout=texto.encode(), stderr=b"")


def _ts(m_, serve: str, funnel_txt: str = "null"):
    """Un `tailscale` falso para `_estado_serve`: `serve status --json` y `funnel status --json`."""
    ay = m_.ayudante()

    def falso(nombre, *args, timeout=60):
        assert nombre == "tailscale", nombre
        return _salida(serve if args[:2] == ("serve", "status") else funnel_txt)

    ay._ejecutar = falso
    return ay


@pytest.mark.parametrize("serve,funnel_txt,esperado", [
    ('{"Web": {"boveda.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8470"}}}}}', "null",
     (True, False)),
    ('{"AllowFunnel": {"h.ts.net:443": true}}', "null", (False, True)),                 # anidado en serve
    ('{"Web": {"x": {"Otro": [{"AllowFunnel": {"h:443": true}}]}}}', "{}", (False, True)),
    ('{}', '{"AllowFunnel": {"h:443": true}}', (False, True)),                          # en funnel status
    ('{}', '{"AllowFunnel": {"h:443": false}}', (False, False)),                        # un mapa sin true no es funnel
    ('{}', "", (False, False)),                                                         # funnel sin salida = sin config
])
def test_el_ayudante_usa_el_criterio_unico_de_funnel(m, serve, funnel_txt, esperado):
    assert _ts(m, serve, funnel_txt)._estado_serve() == esperado


@pytest.mark.parametrize("serve", ["", "no es json", "[]", "null"])
def test_sin_una_salida_de_serve_que_se_entienda_se_falla_cerrado(m, serve):
    with pytest.raises(A.ErrorVerbo):
        _ts(m, serve)._estado_serve()


def test_el_ayudante_no_tiene_criterio_propio_de_funnel():
    assert not hasattr(A, "_funnel_en") and not hasattr(A, "_hay_true")
    assert A.F is funnel


# ── 2. Una versión que no se puede leer no da error en la página ────────────────────────────────────

def _stat_que_niega(carpeta_suffix: str, real):
    def falso(ruta, *a, **k):
        if str(ruta).endswith(carpeta_suffix):
            raise PermissionError(13, "Permiso denegado", str(ruta))
        return real(ruta, *a, **k)
    return falso


def test_una_version_con_permisos_cerrados_no_tumba_la_lista(tmp_path, monkeypatch):
    base = tmp_path / "opt"
    d = base / "versiones" / "v0.3.0"
    d.mkdir(parents=True)
    (d / ".instalada").touch()
    monkeypatch.setattr(V.os, "stat", _stat_que_niega("v0.3.0/.instalada", os.stat))
    actual, disponibles, malas = V._leer_versiones(base)
    assert actual is None and disponibles == {}
    assert ("v0.3.0", "no legible o incompleta") in malas
    assert V.instaladas(base) == (None, {})


def test_una_carpeta_a_medias_se_enseña_como_incompleta(tmp_path):
    base = tmp_path / "opt"
    (base / "versiones" / "v0.3.1").mkdir(parents=True)     # sin .instalada: un intento que no acabó
    _, disponibles, malas = V._leer_versiones(base)
    assert disponibles == {} and [n for n, _ in malas] == ["v0.3.1"]
    assert "incompleta" in dict(malas)["v0.3.1"]


def test_la_pagina_versiones_no_da_500_y_enseña_la_version_sin_leer(nav, entorno, monkeypatch):
    sin_leer = entorno.base / "versiones" / "v0.2.1"
    sin_leer.mkdir()
    (sin_leer / ".instalada").touch()
    monkeypatch.setattr(V.os, "stat", _stat_que_niega("v0.2.1/.instalada", os.stat))
    r = nav.get("/versiones")
    assert r.status_code == 200
    assert "v0.2.1" in r.text and "no legible o incompleta" in r.text


# ── 3. Un intento fallido no deja la carpeta de la versión ───────────────────────────────────────────

def test_un_intento_fallido_no_deja_la_carpeta_de_la_version(m, descargas, instalador, monkeypatch):  # noqa: F811
    ay = m.ayudante()
    destino = m.rutas.versiones / "v0.3.0"
    original = A.Ayudante._ejecutar_crudo

    def instalador_que_falla(self, orden, **kw):
        if len(orden) > 1 and str(orden[1]).endswith("instalar.sh"):
            (destino / "fuente").mkdir(parents=True, mode=0o700)
            (destino / ".instalando").touch()
            return subprocess.CompletedProcess(orden, 1, b"", "instalar.sh: fallo a propósito\n".encode())
        return original(self, orden, **kw)

    monkeypatch.setattr(A.Ayudante, "_ejecutar_crudo", instalador_que_falla)
    with pytest.raises(A.ErrorVerbo, match="instalar.sh no instaló v0.3.0"):
        ay._instalar_version({"etiqueta": "v0.3.0"})
    assert not destino.exists()


def test_la_limpieza_no_toca_la_version_activa_ni_una_instalada(m, monkeypatch):
    ay = m.ayudante()
    activa = m.rutas.versiones / "v0.3.0"
    activa.mkdir(parents=True)
    (activa / ".instalada").touch()
    (m.rutas.opt / "actual").symlink_to(activa)
    ay._limpiar_intento("v0.3.0")
    assert activa.is_dir()
    ay._limpiar_intento("v0.3.9")                            # no existe: nada que hacer
    assert activa.is_dir()
    instalada = m.rutas.versiones / "v0.2.9"                 # instalada y verificada, pero no la activa: se conserva
    instalada.mkdir(parents=True)
    (instalada / ".instalada").touch()
    ay._limpiar_intento("v0.2.9")
    assert instalada.is_dir()


# ── 4. Las ruedas guardadas se comprueban contra el lock, no se dan por buenas ──────────────────────

def _lock_de_rueda(rueda: pathlib.Path) -> bytes:
    h = hashlib.sha256(rueda.read_bytes()).hexdigest()
    return f"pruebapaquete==0.1 \\\n    --hash=sha256:{h}\n".encode("ascii")


def test_ruedas_que_cuadran_con_el_lock_son_ya(tmp_path):
    buena = _rueda(tmp_path / "buenas")
    lock = _lock_de_rueda(buena)
    assert V._ruedas_cuadran(buena.parent, V._lock_estricto(lock, "v0.3.0"))


def test_ruedas_cambiadas_extra_o_que_faltan_no_cuadran(tmp_path):
    buena = _rueda(tmp_path / "buenas")
    lock = V._lock_estricto(_lock_de_rueda(buena), "v0.3.0")
    cambiada = _rueda(tmp_path / "cambiadas", contenido=b"VALOR = 2\n")
    assert not V._ruedas_cuadran(cambiada.parent, lock)
    vacia = tmp_path / "vacia"
    vacia.mkdir()
    assert not V._ruedas_cuadran(vacia, lock)
    (buena.parent / "otra-0.2-py3-none-any.whl").write_bytes(b"x")
    assert not V._ruedas_cuadran(buena.parent, lock)


def test_una_descarga_guardada_mala_se_tira_y_se_baja_otra_vez(tmp_path, monkeypatch):
    buena = _rueda(tmp_path / "buenas")
    lock = _lock_de_rueda(buena)
    ajustes = V.Ajustes(origen="https://ejemplo.invalido/r.git", descargas=tmp_path / "descargas" / "boveda.git",
                        firmantes=tmp_path / "firmantes")
    monkeypatch.setattr(V, "verificar_etiqueta", lambda a, e: "c" * 40)
    monkeypatch.setattr(V, "preparar_bundle", lambda a, e: None)     # 0.3.1: no hay clon real con esa etiqueta
    monkeypatch.setattr(V, "_lock_de", lambda a, c: lock)
    final = V.paquetes_de(ajustes) / "v0.3.0"
    final.mkdir(parents=True)
    (final / buena.name).write_bytes(b"VALOR = 'cambiada a mano'\n")     # lo guardado no es lo que pide el lock
    pedidos = []
    real = subprocess.run

    def pip_falso(orden, *a, **k):
        if "download" in orden:
            pedidos.append(orden)
            shutil.copy(buena, pathlib.Path(orden[orden.index("--dest") + 1]) / buena.name)
            return subprocess.CompletedProcess(orden, 0, b"", b"")
        return real(orden, *a, **k)

    monkeypatch.setattr(V.subprocess, "run", pip_falso)
    assert V.descargar_paquetes(ajustes, "v0.3.0") == "bajadas"
    assert len(pedidos) == 1 and V._ruedas_cuadran(final, V._lock_estricto(lock, "v0.3.0"))
    pedidos.clear()
    assert V.descargar_paquetes(ajustes, "v0.3.0") == "ya" and pedidos == []


# ── 5. El suelo de versión: el de la versión instalada, sin bajar nunca; y el motivo de un fallo de pip ─────

def _copiar_arbol(repo: pathlib.Path):
    for nombre in ("boveda", "empaquetado", "pyproject.toml", "requirements.lock"):
        src = RAIZ / nombre
        if src.is_dir():
            shutil.copytree(src, repo / nombre, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
        else:
            shutil.copy(src, repo / nombre)


@pytest.fixture
def repo_suelo(tmp_path):
    """Tres etiquetas firmadas: v0.3.0 declara v0.3.0; v0.3.1 declara v0.3.1; v0.3.2 NO declara su mínima."""
    claves = tmp_path / "claves"
    claves.mkdir()
    a = _clave(claves, "a")
    repo = tmp_path / "repo"
    repo.mkdir()
    _copiar_arbol(repo)
    git = ["git", "-C", str(repo), "-c", "user.name=prueba", "-c", "user.email=prueba@ejemplo.invalido"]
    firma = ["-c", "gpg.format=ssh", "-c", f"user.signingkey={a}.pub"]
    minima = repo / "empaquetado" / "version-minima"
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    for etiqueta, contenido in (("v0.3.0", "v0.3.0\n"), ("v0.3.1", "v0.3.1\n"), ("v0.3.2", None)):
        if contenido is None:
            minima.unlink()
        else:
            minima.write_text(contenido)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", etiqueta], check=True)
        subprocess.run([*git, *firma, "tag", "-s", etiqueta, "-m", etiqueta], check=True)
    origen = tmp_path / "origen.git"
    subprocess.run(["git", "clone", "--bare", "--quiet", str(repo), str(origen)], check=True)
    fijar = claves / "fijar"
    fijar.write_text(_firmante(a.with_suffix(".pub")))
    return {"origen": origen, "fijar": fijar, "script": repo / "empaquetado" / "instalar.sh"}


def _instalar(f, etiqueta: str, x: pathlib.Path, *fijar):
    extra = ["--firmantes", str(f["fijar"])] if fijar else []
    return correr("--version", etiqueta, "--origen", str(f["origen"]), *extra, "--prefijo", str(x),
                  script=f["script"])


def test_el_suelo_sube_con_la_minima_declarada_y_nunca_baja(repo_suelo, tmp_path):
    x = tmp_path / "p"
    suelo = x / "etc/boveda/version-minima"
    assert _instalar(repo_suelo, "v0.3.0", x, "fijar").returncode == 0
    assert suelo.read_text() == "v0.3.0\n"
    assert _instalar(repo_suelo, "v0.3.1", x).returncode == 0
    assert suelo.read_text() == "v0.3.1\n"
    # Volver a instalar una anterior (v0.3.0, declara v0.3.0) no baja el suelo.
    assert _instalar(repo_suelo, "v0.3.0", x).returncode == 0
    assert suelo.read_text() == "v0.3.1\n"


def test_una_version_que_no_declara_su_minima_no_se_instala(repo_suelo, tmp_path):
    x = tmp_path / "p"
    r = _instalar(repo_suelo, "v0.3.2", x, "fijar")
    assert r.returncode != 0 and "no declara su versión mínima" in r.stderr, r.stderr
    assert not (x / "opt/boveda/versiones/v0.3.2").exists()
    assert not (x / "etc/boveda/version-minima").exists()


def test_una_rueda_cambiada_se_dice_en_el_mensaje(repo_ruedas, tmp_path):
    """El motivo de pip (la línea «ERROR: … DO NOT MATCH THE HASHES») llega al ayudante, no solo «pip no pudo»."""
    mala = _rueda(tmp_path / "ruedas-cambiadas", contenido=b"VALOR = 'cambiado'\n")
    r = correr("--version", "v0.3.0", "--origen", str(repo_ruedas["origen"]), "--firmantes", str(repo_ruedas["fijar"]),
               "--paquetes", str(mala.parent), "--prefijo", str(tmp_path / "p"), script=repo_ruedas["script"])
    assert r.returncode != 0
    assert "DO NOT MATCH THE HASHES" in r.stderr, r.stderr


# ── 6. Volver desde la web: no por debajo del suelo ─────────────────────────────────────────────────

def test_volver_por_debajo_del_suelo_no_llega_al_ayudante(nav, entorno, espia, ayudante):  # noqa: F811
    (entorno.tmp / "version-minima").write_text("v0.3.0\n")
    nav.post("/versiones/actualizar")
    pagina = nav.get("/versiones").text
    assert "Versión mínima" in pagina and "v0.3.0" in pagina
    r = nav.post("/versiones/volver", {"etiqueta": "v0.2.0", "confirmar": "v0.2.0"})
    assert r.status_code == 409 and "versión mínima" in r.text
    assert espia == [] and ayudante.llamadas == []
