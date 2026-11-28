"""Hallazgos N2, N5, N6, N8 y N10 de la segunda ronda de la revisión 0.3.0 (docs/INSTALADOR-WEB.md).
Cada control tiene su prueba; los mutantes van en tests/mutantes.d/030-ayudante3.py. Claves y frases de juguete."""
import os
import pathlib
import subprocess
import sys
import threading

import pytest

from boveda import funnel
from ayudante_dobles import Montaje, clave_de_prueba, etiqueta_firmada, firmantes_de, git
from test_ayudante_instalar import correr, repo_firmado  # noqa: F401  (fixture y helper del instalador)
from test_fase_030_ayudante2 import LOCK_BUENO, _env_previo, _tailscale_doble, pip_doble  # noqa: F401
from test_ayudante_versiones import m, instalador  # noqa: F401  (fixtures del ayudante)
from boveda import ayudante as A
from boveda import versiones_web as V

NO_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")
RAIZ = pathlib.Path(__file__).resolve().parent.parent


# ── N2: la etiqueta se verifica ANTES de leer su lock; el lock solo pasa si es nombre==versión con hashes ─────

def _origen(tmp_path: pathlib.Path, lock: str = LOCK_BUENO, tag: str = "firmada", nombre: str = "v0.3.0"):
    """Un origen con UNA etiqueta `nombre` del tipo `tag`: firmada | ligera | sin_firma | otro_firmante | movida.
    Devuelve los ajustes de la web (firmante fijado = la clave `a`) con el clon ya traído."""
    a = clave_de_prueba(tmp_path, "a")
    b = clave_de_prueba(tmp_path, "b")
    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", cwd=src)
    (src / "requirements.lock").write_text(lock)
    git("add", "-A", cwd=src)
    git("commit", "-q", "-m", "versión", cwd=src)
    if tag == "firmada":
        etiqueta_firmada(src, nombre, a)
    elif tag == "otro_firmante":
        etiqueta_firmada(src, nombre, b)
    elif tag == "sin_firma":
        git("tag", "-a", nombre, "-m", nombre, cwd=src)
    elif tag == "ligera":
        git("tag", nombre, cwd=src)
    elif tag == "movida":
        etiqueta_firmada(src, "v0.3.1", a)  # firmada, pero con el nombre v0.3.1
        objeto = git("rev-parse", "refs/tags/v0.3.1", cwd=src).stdout.strip()
        git("update-ref", f"refs/tags/{nombre}", objeto, cwd=src)
    bare = tmp_path / "origen.git"
    git("clone", "--bare", "-q", str(src), str(bare))
    (tmp_path / "fijado").mkdir()
    fijar = firmantes_de(tmp_path / "fijado", a)
    (tmp_path / "var/lib/boveda").mkdir(parents=True)
    desc = tmp_path / "var/lib/boveda/descargas/boveda.git"
    ajustes = V.Ajustes(origen="file://" + str(bare), descargas=desc, firmantes=fijar)
    V.descargar(ajustes, "taller")
    return ajustes


def test_etiqueta_firmada_con_lock_bueno_llega_a_pip_con_el_lock_filtrado(tmp_path, pip_doble):
    ajustes = _origen(tmp_path)
    escrito = {}

    def guardar_lock(destino):
        escrito["lock"] = pathlib.Path(pip_doble["llamadas"][-1][0][-1]).read_text()
        (destino / "flask-3.1.0-py3-none-any.whl").write_bytes(b"rueda de juguete\n")
        return subprocess.CompletedProcess([], 0, b"", b"")
    pip_doble["escribir"] = guardar_lock
    assert V.descargar_paquetes(ajustes, "v0.3.0") == "bajadas"
    # Lo que llega a pip son solo los requisitos aceptados: sin el comentario «# via».
    assert escrito["lock"] == "flask==3.1.0 \\\n    --hash=sha256:" + "a" * 64 + " \\\n    --hash=sha256:" + "b" * 64 + "\n"


def test_etiqueta_ligera_se_rechaza_por_no_ser_anotada(tmp_path, pip_doble):
    ajustes = _origen(tmp_path, tag="ligera")
    with pytest.raises(V.ErrorVersiones, match="no es una etiqueta anotada"):
        V.descargar_paquetes(ajustes, "v0.3.0")
    assert pip_doble["llamadas"] == []


@pytest.mark.parametrize("tag", ["ligera", "sin_firma", "otro_firmante", "movida"])
def test_etiqueta_que_no_verifica_no_llega_ni_a_leer_su_lock_ni_a_pip(tmp_path, pip_doble, monkeypatch, tag):
    ajustes = _origen(tmp_path, tag=tag)

    def no_debia_leerse(*_a, **_k):
        raise AssertionError("se leyó el lock de una etiqueta que no verifica")
    monkeypatch.setattr(V, "_lock_de", no_debia_leerse)
    with pytest.raises(V.ErrorVersiones) as e:
        V.descargar_paquetes(ajustes, "v0.3.0")
    assert e.value.codigo == 422
    assert pip_doble["llamadas"] == []
    assert not (ajustes.descargas.parent / "paquetes").exists() or not any((ajustes.descargas.parent / "paquetes").iterdir())


MALOS = {
    "index-url": "--index-url https://ejemplo.invalido/simple",
    "extra-index-url": "--extra-index-url https://ejemplo.invalido/simple",
    "find-links": "--find-links /tmp/ruedas",
    "trusted-host": "--trusted-host ejemplo.invalido",
    "no-binary": "--no-binary :all:",
    "editable": "-e ./proyecto",
    "requirements-anidado": "-r otro.txt",
    "constraints": "-c restricciones.txt",
    "url": "https://ejemplo.invalido/rueda.whl",
    "ruta": "./proyecto",
    "marcador": 'pyyaml==6.0.3; python_version < "3.12"',
    "comentario-en-linea": "pyyaml==6.0.3 --hash=sha256:" + "c" * 64 + " # comentario",
    "sin-hash": "pyyaml==6.0.3",
    "repetido": "flask==3.1.0 --hash=sha256:" + "c" * 64,
    "tabulador": "pyyaml==6.0.3\t--hash=sha256:" + "c" * 64,
}


@pytest.mark.parametrize("mala", list(MALOS.values()), ids=list(MALOS.keys()))
def test_lock_con_opciones_se_rechaza_sin_pip(tmp_path, pip_doble, mala):
    lock = LOCK_BUENO + mala + "\n"
    ajustes = _origen(tmp_path, lock=lock)
    with pytest.raises(V.ErrorVersiones, match="no se descarga") as e:
        V.descargar_paquetes(ajustes, "v0.3.0")
    assert e.value.codigo == 422
    assert pip_doble["llamadas"] == [], "pip no debe correr con un lock que trae opciones"


def test_el_lock_real_del_repo_se_acepta_entero():
    texto = (RAIZ / "requirements.lock").read_bytes()
    filtrado = V._lock_estricto(texto, "v0.3.0").decode("ascii")
    requisitos = [l for l in filtrado.splitlines() if "==" in l and not l.startswith(" ")]
    # Los 20 requisitos del lock y sus 531 hashes (0.4: webauthn y las suyas), todos conservados.
    assert len(requisitos) == 20
    assert filtrado.count("--hash=sha256:") == texto.decode().count("--hash=sha256:") == 531
    assert "# via" not in filtrado


@pytest.mark.parametrize("bueno", [
    "flask==3.1.0 --hash=sha256:" + "a" * 64 + "\n",
    "# comentario\n\nflask==3.1.0 \\\n    --hash=sha256:" + "a" * 64 + "\n    # via boveda\n",
    "Flask_Login==0.6.3 --hash=sha256:" + "a" * 64 + " --hash=sha256:" + "b" * 64 + "\n",
])
def test_lock_estricto_acepta_lo_que_pip_acepta(bueno):
    assert V._lock_estricto(bueno.encode("ascii"), "v0.3.0").endswith(b"\n")


@pytest.mark.parametrize("malo", [
    b"", b"# solo comentarios\n", b"flask==3.1.0 \\\n", "flask==3.1.0 é\n".encode("utf-8"),
    b"flask==3.1.0 --hash=sha256:AAAA\n", b"flask==3.1.0 \\\n# comentario dentro\n    --hash=sha256:" + b"a" * 64,
    b"flask==3.1.0 --hash=sha256:" + b"a" * 64 + b"\nFlask==3.2.0 --hash=sha256:" + b"b" * 64 + b"\n",
])
def test_lock_estricto_rechaza_lo_que_no_es_nombre_version_hash(malo):
    with pytest.raises(V.ErrorVersiones):
        V._lock_estricto(malo, "v0.3.0")


def test_orden_de_pip_es_la_pedida_y_el_entorno_es_minimo(tmp_path):
    orden, entorno = V._orden_pip(tmp_path / "l.lock", tmp_path / "r")
    assert orden[orden.index("--index-url") + 1] == "https://pypi.org/simple"
    assert "-I" in orden and "--isolated" in orden and "--require-hashes" in orden and "--no-deps" in orden
    assert "--only-binary=:all:" in orden and "--no-cache-dir" in orden
    assert orden[orden.index("-m") + 1] == "pip" and orden[orden.index("-m") - 3] == sys.executable
    assert set(entorno) == {"PATH", "LC_ALL", "HOME", "PIP_CONFIG_FILE", "PIP_NO_CACHE_DIR"}
    assert entorno["PIP_CONFIG_FILE"] == "/dev/null" and entorno["HOME"] == "/nonexistent"


def test_pip_corre_en_su_sesion_y_con_el_entorno_minimo(tmp_path, pip_doble, monkeypatch):
    ajustes = _origen(tmp_path)
    vistos = {}
    original = subprocess.run

    def espiar(orden, **kw):
        if "pip" in orden:
            vistos.update(kw)
        return original(orden, **kw)
    monkeypatch.setattr(subprocess, "run", espiar)
    V.descargar_paquetes(ajustes, "v0.3.0")
    assert vistos.get("start_new_session") is True
    assert set(vistos["env"]) == {"PATH", "LC_ALL", "HOME", "PIP_CONFIG_FILE", "PIP_NO_CACHE_DIR"}


# ── N10: el criterio de funnel, en todos los niveles y con la forma `AllowFunnel: true` ───────────────────────

@pytest.mark.parametrize("obj,esperado", [
    ({"AllowFunnel": True}, True),
    ({"AllowFunnel": {"h.ts.net:443": True}}, True),          # un true dentro del mapa
    ({"Web": {"h:443": {"AllowFunnel": True}}}, True),        # anidado
    ([{"Otro": {"FunnelEnabled": [1, True]}}], True),         # true dentro de una lista, bajo otra clave «Funnel»
    ({"AllowFunnel": {"h.ts.net:443": {"x": {"y": True}}}}, True),  # a cualquier profundidad
    ({"AllowFunnel": False}, False),
    ({"AllowFunnel": {"h.ts.net:443": False}}, False),        # un mapa sin true NO es funnel
    ({"AllowFunnel": {}}, False),
    ({"AllowFunnel": []}, False),
    ({"AllowFunnel": [False, {"a": False}]}, False),
    ({"Web": {"h:443": {"Handlers": {}}}, "Otro": True}, False),  # true, pero fuera de una clave «Funnel»
])
def test_criterio_de_funnel_en_cualquier_nivel(obj, esperado):
    assert funnel.hay_funnel(obj) is esperado


@NO_ROOT
def test_serve_con_allowfunnel_true_se_niega(m, tmp_path):  # noqa: F811
    """El ayudante ve el funnel cuando AllowFunnel trae un true (booleano): no sirve la web así."""
    m.escribir("funnel.json", {})
    m.escribir("serve.json", {"Web": {"x:443": {"Handlers": {"/": {"Proxy": A.URL_WEB}}}}, "AllowFunnel": True})
    with pytest.raises(A.ErrorVerbo, match="funnel"):
        m.ayudante()._tailscale_serve({})


# ── N6: una tubería con nombre no cuelga la copia de ruedas ─────────────────────────────────────────────────

@NO_ROOT
def test_una_tuberia_puesta_entre_el_stat_y_el_open_no_cuelga_la_copia(m, instalador, monkeypatch, tmp_path):  # noqa: F811
    ruedas = m.rutas.lib / "descargas" / "paquetes" / "v0.3.0"
    nombre = "trampa-0.1-py3-none-any.whl"
    (ruedas / nombre).write_bytes(b"rueda de juguete\n")
    real_stat = os.stat

    def stat_con_trampa(path, *args, **kw):
        st = real_stat(path, *args, **kw)
        if path == nombre and "dir_fd" in kw:  # tras el stat (regular), el nombre pasa a ser una tubería
            os.unlink(path, dir_fd=kw["dir_fd"])
            os.mkfifo(path, dir_fd=kw["dir_fd"])
        return st
    monkeypatch.setattr(A.os, "stat", stat_con_trampa)
    (tmp_path / "t").mkdir()
    resultado = {}

    def copiar():
        try:
            m.ayudante()._copiar_paquetes("v0.3.0", tmp_path / "t")
        except A.ErrorVerbo as e:
            resultado["e"] = str(e)
    hilo = threading.Thread(target=copiar, daemon=True)
    hilo.start()
    hilo.join(10)
    assert not hilo.is_alive(), "la copia de ruedas se quedó colgada con una tubería con nombre"
    assert "no es un fichero regular" in resultado.get("e", ""), resultado


# ── N5 y N8: instalar.sh ────────────────────────────────────────────────────────────────────────────────────

def _instalar(repo, x, version="v0.3.0", origen=None, env=None):
    return correr("--version", version, "--origen", str(origen or repo["origen"]), "--firmantes",
                  str(repo["fijar"]), "--prefijo", str(x), env=env, script=repo["script"])


def test_tmpfiles_sin_cambios_salta_su_bloque(repo_firmado, tmp_path):
    x = (tmp_path / "p").resolve()
    assert _instalar(repo_firmado, x).returncode == 0
    r = _instalar(repo_firmado, x)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "El fichero de tmpfiles no cambia" in r.stdout
    assert "haría: escribir" not in r.stdout


def test_fallo_al_escribir_una_unidad_no_cambia_actual(repo_firmado, tmp_path):
    """N8: lo que puede fallar va ANTES de cambiar `actual`. Aquí falla la unidad del ayudante."""
    x = (tmp_path / "p").resolve()
    assert _instalar(repo_firmado, x).returncode == 0
    actual = (x / "opt/boveda/actual").resolve()
    assert actual.name == "v0.3.0"
    git_ = ["git", "-C", str(repo_firmado["repo"]), "-c", "user.name=prueba", "-c", "user.email=p@ejemplo.invalido"]
    etiqueta_firmada(repo_firmado["repo"], "v0.3.1", repo_firmado["a"])
    origen2 = tmp_path / "origen2.git"
    subprocess.run(["git", "clone", "--bare", "--quiet", str(repo_firmado["repo"]), str(origen2)], check=True)
    unidad = x / "etc/systemd/system/boveda-ayudante.service"
    unidad.unlink()
    unidad.mkdir()  # la unidad ya no se puede escribir: el guion falla antes de cambiar `actual`
    r = _instalar(repo_firmado, x, version="v0.3.1", origen=origen2)
    assert r.returncode != 0, r.stdout + r.stderr
    assert (x / "opt/boveda/actual").resolve() == actual


def test_cadena_que_falla_corta_el_guion_y_no_cambia_actual(repo_firmado, tmp_path):
    """N8: la lectura del fichero de tmpfiles estaba en una cadena `&&`, que no cortaba. Sin ese fichero en el
    commit, la instalación tiene que fallar antes de cambiar `actual`."""
    x = (tmp_path / "p").resolve()
    assert _instalar(repo_firmado, x).returncode == 0
    actual = (x / "opt/boveda/actual").resolve()
    repo = repo_firmado["repo"]
    git_ = ["git", "-C", str(repo), "-c", "user.name=prueba", "-c", "user.email=p@ejemplo.invalido"]
    subprocess.run([*git_, "rm", "-q", "empaquetado/boveda.tmpfiles.conf"], check=True)
    subprocess.run([*git_, "commit", "-q", "-m", "sin tmpfiles"], check=True)
    etiqueta_firmada(repo, "v0.3.2", repo_firmado["a"])
    origen2 = tmp_path / "origen2.git"
    subprocess.run(["git", "clone", "--bare", "--quiet", str(repo), str(origen2)], check=True)
    r = _instalar(repo_firmado, x, version="v0.3.2", origen=origen2)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "boveda.tmpfiles.conf" in r.stderr
    assert (x / "opt/boveda/actual").resolve() == actual


# ── huellas: el hijo del generador importa el paquete de la web, no el del venv ─────────────────────────────

def test_el_generador_de_huellas_importa_el_paquete_de_la_web():
    """Con `-I` el hijo no mira el cwd: el paquete se pasa como raíz de sys.path. Sin eso, un venv con solo las
    dependencias (sin `boveda` instalado) falla el paso «huellas» (11 pruebas de test_pasos_recuperacion y
    test_instalacion_pasos: ver el informe de la ronda 2)."""
    from boveda import pasos_recuperacion as PR
    orden = PR.orden_huellas("/ruta/del/paquete")
    assert orden[1:4] == ["-I", "-B", "-c"] and orden[-1] == "/ruta/del/paquete"
    assert "sys.path.insert(0, sys.argv[1])" in orden[4]
    assert "boveda.motor.vault.huellas_cli" in orden[4]


@NO_ROOT
def test_salida_de_tailscale_ilegible_falla_cerrado(m):  # noqa: F811
    """Una salida que no es JSON no deja pasar la web: el servir se niega."""
    m.escribir("serve.json", "esto no es json")
    with pytest.raises(A.ErrorVerbo):
        m.ayudante()._tailscale_serve({})
