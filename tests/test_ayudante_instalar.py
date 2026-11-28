"""El ayudante en el instalador: sus unidades (endurecimiento y lo que puede escribir), y `instalar.sh --origen`
con el instalador REAL: la etiqueta se verifica contra el firmante fijado aunque venga de otro repo."""
import pathlib
import shutil
import subprocess

import pytest

from test_instalador import correr

RAIZ = pathlib.Path(__file__).resolve().parent.parent
EMPAQ = RAIZ / "empaquetado"
ESCRIBIBLES = {"/etc/boveda", "/opt/boveda", "/var/lib/boveda", "/etc/systemd/system",
               "-/var/log/boveda-ayudante.jsonl"}


def test_el_servicio_del_ayudante_esta_endurecido():
    texto = (EMPAQ / "boveda-ayudante.service").read_text()
    for linea in ("NoNewPrivileges=yes", "PrivateNetwork=yes", "ProtectHome=yes", "ProtectSystem=strict",
                  "RestrictAddressFamilies=AF_UNIX", "PrivateTmp=yes", "Requires=boveda-ayudante.socket"):
        assert linea in texto, linea
    exec_ = [l for l in texto.splitlines() if l.startswith("ExecStart=")]
    assert exec_ == ["ExecStart=/opt/boveda/actual/venv/bin/python -I -B -m boveda.ayudante"], exec_
    activas = "\n".join(l for l in texto.splitlines() if not l.startswith("#"))
    assert "--prueba" not in activas and "BOVEDA_AYUDANTE" not in activas


def test_el_servicio_solo_puede_escribir_donde_dice_el_contrato():
    rw = [l for l in (EMPAQ / "boveda-ayudante.service").read_text().splitlines() if l.startswith("ReadWritePaths=")]
    assert len(rw) == 1
    rutas = set(rw[0].split("=", 1)[1].split())
    assert rutas == ESCRIBIBLES, rutas


def test_el_socket_es_de_root_y_lo_llama_el_grupo_boveda():
    texto = (EMPAQ / "boveda-ayudante.socket").read_text()
    for linea in ("ListenStream=/run/boveda/ayudante.sock", "SocketUser=root", "SocketGroup=boveda",
                  "SocketMode=0660", "Accept=no"):
        assert linea in texto, linea


def test_la_web_no_tiene_directorio_de_ejecucion_propio():
    """/run/boveda lo crea systemd-tmpfiles como root:boveda 0750: la web no puede borrarlo ni sustituir el socket."""
    texto = (EMPAQ / "boveda.service").read_text()
    for linea in ("RuntimeDirectory=", "RuntimeDirectoryPreserve="):
        assert linea not in texto, linea
    assert "After=network-online.target boveda-ayudante.socket" in texto
    tmpf = (EMPAQ / "boveda.tmpfiles.conf").read_text()
    assert "d       /run/boveda     0750  root    boveda -" in tmpf
    # El endurecimiento de la web sigue como estaba (docs/INSTALADOR-WEB.md §1, regla 1).
    for linea in ("NoNewPrivileges=yes", "ProtectSystem=strict", "CapabilityBoundingSet="):
        assert linea in texto, linea


# ── instalar.sh --origen, con firma de verdad ────────────────────────────────

def _clave(carpeta: pathlib.Path, nombre: str) -> pathlib.Path:
    k = carpeta / nombre
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(k)], check=True)
    return k


def _firmante(clave_pub: pathlib.Path) -> str:
    return f'firmante@prueba namespaces="git" {clave_pub.read_text().strip()}\n'


@pytest.fixture
def repo_firmado(tmp_path):
    """Un checkout de prueba con la etiqueta v0.3.0 firmada por la clave A, y un repo desnudo que la contiene."""
    claves = tmp_path / "claves"
    claves.mkdir()
    a = _clave(claves, "a")
    repo = tmp_path / "repo"
    repo.mkdir()
    for nombre in ("boveda", "empaquetado", "pyproject.toml", "requirements.lock"):
        src = RAIZ / nombre
        if src.is_dir():
            shutil.copytree(src, repo / nombre, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
        else:
            shutil.copy(src, repo / nombre)
    git = ["git", "-C", str(repo), "-c", "user.name=prueba", "-c", "user.email=prueba@ejemplo.invalido"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "versión de prueba"], check=True)
    subprocess.run([*git, "-c", "gpg.format=ssh", "-c", f"user.signingkey={a}.pub",
                    "tag", "-s", "v0.3.0", "-m", "prueba"], check=True)
    origen = tmp_path / "origen.git"
    subprocess.run(["git", "clone", "--bare", "--quiet", str(repo), str(origen)], check=True)
    fijar = claves / "fijar"
    fijar.write_text(_firmante(a.with_suffix(".pub")))
    return {"repo": repo, "origen": origen, "claves": claves, "a": a, "fijar": fijar,
            "script": repo / "empaquetado" / "instalar.sh"}


def test_origen_produccion_verifica_e_instala_y_deja_el_ayudante(repo_firmado, tmp_path):
    x = tmp_path / "p"
    r = correr("--version", "v0.3.0", "--origen", str(repo_firmado["origen"]), "--firmantes",
               str(repo_firmado["fijar"]), "--prefijo", str(x), script=repo_firmado["script"])
    assert r.returncode == 0, r.stdout + r.stderr
    dest = x / "opt/boveda/versiones/v0.3.0"
    assert (dest / "VERIFICADO").read_text().startswith("etiqueta=v0.3.0\ncommit=")
    assert (x / "opt/boveda/actual").resolve() == dest.resolve()
    # Los dos de la unidad del ayudante, y el registro de auditoría 0600
    for u in ("boveda-ayudante.socket", "boveda-ayudante.service"):
        assert (x / "etc/systemd/system" / u).read_text() == (EMPAQ / u).read_text(), u
    log = x / "var/log/boveda-ayudante.jsonl"
    assert log.exists() and oct(log.stat().st_mode & 0o777) == "0o600"
    # La consola está en el PATH del CT: el enlace apunta al venv de actual y responde.
    enlace = x / "usr/local/bin/boveda-ayudante"
    assert enlace.is_symlink() and enlace.resolve() == (dest / "venv/bin/boveda-ayudante").resolve()
    ayuda = subprocess.run([str(enlace), "--help"], capture_output=True, text=True)
    assert ayuda.returncode == 0 and "nuevo-codigo" in ayuda.stdout
    assert (dest / "venv/bin/boveda-ayudante").read_text().startswith(f"#!{dest}/venv/bin/python -IB\n")
    assert "sin código (--prefijo)" in r.stdout


def test_origen_con_firma_de_otro_firmante_no_instala(repo_firmado, tmp_path):
    otro = _clave(repo_firmado["claves"], "b")
    fijar = repo_firmado["claves"] / "solo_b"
    fijar.write_text(_firmante(otro.with_suffix(".pub")))
    x = tmp_path / "p"
    r = correr("--version", "v0.3.0", "--origen", str(repo_firmado["origen"]), "--firmantes", str(fijar),
               "--prefijo", str(x), script=repo_firmado["script"])
    assert r.returncode != 0 and "no está firmada" in r.stderr
    assert not (x / "opt/boveda/versiones/v0.3.0").exists()


def test_origen_bare_con_include_se_rechaza_sin_ejecutar_nada(repo_firmado, tmp_path):
    """El repo desnudo también pasa la comprobación de configuración, como el checkout."""
    subprocess.run(["git", "--git-dir", str(repo_firmado["origen"]), "config", "include.path", "/nada"], check=True)
    x = tmp_path / "p"
    r = correr("--version", "v0.3.0", "--origen", str(repo_firmado["origen"]), "--firmantes",
               str(repo_firmado["fijar"]), "--prefijo", str(x), script=repo_firmado["script"])
    assert r.returncode != 0 and "define filter./include." in r.stderr
    assert not (x / "opt/boveda/versiones/v0.3.0").exists()


def test_origen_solo_con_produccion_y_version(repo_firmado, tmp_path):
    r = correr("--modo", "taller", "--usuario", "--origen", str(repo_firmado["origen"]), "--prefijo",
               str(tmp_path / "t"), script=repo_firmado["script"])
    assert r.returncode != 0 and "--origen va con --modo produccion y --version" in r.stderr
    r2 = correr("--version", "v0.3.0", "--origen", str(tmp_path / "no-existe"), "--prefijo",
                str(tmp_path / "u"), script=repo_firmado["script"])
    assert r2.returncode != 0 and "no existe el repositorio de --origen" in r2.stderr


def test_desinstalar_produccion_quita_las_unidades_del_ayudante(repo_firmado, tmp_path):
    x = tmp_path / "p"
    assert correr("--version", "v0.3.0", "--origen", str(repo_firmado["origen"]), "--firmantes",
                  str(repo_firmado["fijar"]), "--prefijo", str(x), script=repo_firmado["script"]).returncode == 0
    r = correr("--prefijo", str(x), "--desinstalar", script=repo_firmado["script"])
    assert r.returncode == 0, r.stderr
    assert not (x / "etc/systemd/system/boveda-ayudante.socket").exists()
    assert not (x / "etc/systemd/system/boveda-ayudante.service").exists()


# ── --paquetes: dependencias sin red, con los hashes del lock de la etiqueta firmada ────────────────────

def _rueda(carpeta: pathlib.Path, contenido: bytes = b"VALOR = 1\n") -> pathlib.Path:
    """Una rueda pura y mínima de `pruebapaquete` 0.1 (juguete, sin nada de red)."""
    import zipfile
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / "pruebapaquete-0.1-py3-none-any.whl"
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("pruebapaquete/__init__.py", contenido)
        z.writestr("pruebapaquete-0.1.dist-info/METADATA", "Metadata-Version: 2.1\nName: pruebapaquete\nVersion: 0.1\n")
        z.writestr("pruebapaquete-0.1.dist-info/WHEEL",
                   "Wheel-Version: 1.0\nGenerator: prueba\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr("pruebapaquete-0.1.dist-info/RECORD", "")
    return ruta


@pytest.fixture
def repo_ruedas(tmp_path):
    """Como repo_firmado, pero con un requirements.lock de juguete que fija la rueda BUENA por su sha256."""
    import hashlib
    claves = tmp_path / "claves"
    claves.mkdir()
    a = _clave(claves, "a")
    buena = _rueda(tmp_path / "ruedas-buenas")
    lock = f"pruebapaquete==0.1 \\\n    --hash=sha256:{hashlib.sha256(buena.read_bytes()).hexdigest()}\n"
    repo = tmp_path / "repo"
    repo.mkdir()
    for nombre in ("boveda", "empaquetado", "pyproject.toml"):
        src = RAIZ / nombre
        if src.is_dir():
            shutil.copytree(src, repo / nombre, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
        else:
            shutil.copy(src, repo / nombre)
    (repo / "requirements.lock").write_text(lock)
    git = ["git", "-C", str(repo), "-c", "user.name=prueba", "-c", "user.email=prueba@ejemplo.invalido"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "versión de prueba"], check=True)
    subprocess.run([*git, "-c", "gpg.format=ssh", "-c", f"user.signingkey={a}.pub",
                    "tag", "-s", "v0.3.0", "-m", "prueba"], check=True)
    origen = tmp_path / "origen.git"
    subprocess.run(["git", "clone", "--bare", "--quiet", str(repo), str(origen)], check=True)
    fijar = claves / "fijar"
    fijar.write_text(_firmante(a.with_suffix(".pub")))
    return {"origen": origen, "fijar": fijar, "script": repo / "empaquetado" / "instalar.sh", "buena": buena,
            "tmp": tmp_path}


def _instalar_con_ruedas(f, ruedas: pathlib.Path, x: pathlib.Path):
    return correr("--version", "v0.3.0", "--origen", str(f["origen"]), "--firmantes", str(f["fijar"]),
                  "--paquetes", str(ruedas), "--prefijo", str(x), script=f["script"])


def _instalado(x: pathlib.Path) -> bool:
    if not (x / "opt/boveda/versiones/v0.3.0/venv/bin/python").exists():
        return False
    r = subprocess.run([str(x / "opt/boveda/versiones/v0.3.0/venv/bin/python"), "-I", "-c",
                        "import pruebapaquete; print('ok')"], capture_output=True, text=True)
    return r.stdout.strip() == "ok"


def test_paquetes_integros_se_instalan_sin_red_desde_la_rueda(repo_ruedas, tmp_path):
    x = tmp_path / "p"
    r = _instalar_con_ruedas(repo_ruedas, repo_ruedas["buena"].parent, x)
    # El pip de las dependencias pasa (la rueda casa con el hash del lock firmado) y la instalación llega al
    # chequeo de imports de la bóveda, que aquí no tiene flask: ese es el único fallo esperado.
    assert "pip no pudo" not in r.stderr, r.stderr
    assert "no importan" in r.stderr, r.stdout + r.stderr
    assert _instalado(x), "pruebapaquete debía quedar instalado desde la rueda"


def test_una_rueda_cambiada_en_el_directorio_hace_fallar_la_instalacion(repo_ruedas, tmp_path):
    x = tmp_path / "p"
    mala = _rueda(tmp_path / "ruedas-cambiadas", contenido=b"VALOR = 'cambiado'\n")  # mismo nombre, otro contenido
    assert mala.read_bytes() != repo_ruedas["buena"].read_bytes()
    r = _instalar_con_ruedas(repo_ruedas, mala.parent, x)
    assert r.returncode != 0
    assert "pip no pudo instalar requirements.lock con sus hashes desde" in r.stderr, r.stderr
    assert not (x / "opt/boveda/versiones/v0.3.0/venv/bin/python").exists() or not _instalado(x)
    assert not (x / "opt/boveda/versiones/v0.3.0/.instalada").exists()


def test_sin_la_rueda_del_lock_la_instalacion_falla(repo_ruedas, tmp_path):
    x = tmp_path / "p"
    vacia = tmp_path / "ruedas-vacias"
    vacia.mkdir()
    r = _instalar_con_ruedas(repo_ruedas, vacia, x)
    assert r.returncode != 0 and "pip no pudo instalar requirements.lock con sus hashes desde" in r.stderr


def test_paquetes_solo_con_produccion_y_version(repo_ruedas, tmp_path):
    r = correr("--modo", "taller", "--usuario", "--paquetes", str(repo_ruedas["buena"].parent), "--prefijo",
               str(tmp_path / "t"), script=repo_ruedas["script"])
    assert r.returncode != 0 and "--paquetes va con --modo produccion y --version" in r.stderr
    r2 = correr("--version", "v0.3.0", "--paquetes", str(tmp_path / "no-existe"), "--prefijo",
                str(tmp_path / "u"), script=repo_ruedas["script"])
    assert r2.returncode != 0 and "no existe el directorio de --paquetes" in r2.stderr


# ── arranque de la web en producción ──────────────────────────────────────────

def test_sin_marca_la_web_arranca_sola_en_modo_instalacion(repo_firmado, tmp_path):
    x = tmp_path / "p"
    firmantes = repo_firmado["claves"] / "fijar"
    firmantes.write_text(_firmante(repo_firmado["a"].with_suffix(".pub")))
    r = correr("--version", "v0.3.0", "--firmantes", str(firmantes), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "systemctl restart boveda.service" in r.stdout
    assert "NO arrancada" not in r.stdout


def test_con_marca_la_web_no_arranca_sola(repo_firmado, tmp_path):
    x = tmp_path / "p"
    (x / "etc/boveda").mkdir(parents=True)
    (x / "etc/boveda/instalada").write_text("instalada=ayer\n")
    firmantes = repo_firmado["claves"] / "fijar"
    firmantes.write_text(_firmante(repo_firmado["a"].with_suffix(".pub")))
    r = correr("--version", "v0.3.0", "--firmantes", str(firmantes), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "systemctl restart boveda.service" not in r.stdout
    assert "NO arrancada" in r.stdout


def test_las_rutas_del_ayudante_son_las_de_la_web_de_la_fase_D():
    """Lo que el ayudante lee de root tiene que ser lo que la web escribe (boveda/versiones_web.py)."""
    from boveda import config as C
    from boveda import ayudante as A
    assert A.DESCARGAS_CLON == C.DESCARGAS_POR_DEFECTO
    assert A.FIRMANTES == C.FIRMANTES_POR_DEFECTO
    assert A.PAQUETES_DESCARGAS == C.DESCARGAS_POR_DEFECTO.parent / "paquetes"
    assert A.Rutas.de(False).descargas == A.DESCARGAS_CLON
    assert A.Rutas.de(False).lib / "descargas" / "paquetes" == A.PAQUETES_DESCARGAS
