"""Pruebas del instalador: shellcheck, taller con --prefijo (con y sin --comprobar), idempotencia, producción
con firma fijada (firmante, etiqueta firmada y no firmada, firmante cambiado), y desinstalar.

El modo --sin-red usa los paquetes del python3 del sistema. Si ese python3 no tiene flask, pyyaml, pyrage,
waitress y bcrypt (en este entorno están en el venv de pruebas), o si es un venv (como en el runner propio,
donde el python3 del PATH es el venv de CI), las pruebas que instalan usan un python3 de prueba: para
--sin-red da a la venv el sitio de paquetes del venv que corre pytest. El instalador no cambia y sigue
comprobando las dependencias con su propio python.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
INSTALAR = RAIZ / "empaquetado" / "instalar.sh"
DEPS = "import flask, yaml, pyrage, waitress, bcrypt"


def _python3_con_sistema(sitio: str) -> dict:
    """PATH con un python3 de prueba: para --sin-red, la venv ve el sitio de paquetes `sitio` (los paquetes
    del «sistema» simulado). El resto de llamadas usan el python que corre pytest."""
    carpeta = pathlib.Path(tempfile.mkdtemp(prefix="boveda-python3-"))
    (carpeta / "python3").write_text(
        "#!/bin/sh\n"
        'while [ \"$1\" = \"-I\" ] || [ \"$1\" = \"-B\" ]; do shift; done\n'
        f'if [ \"$1\" = \"-m\" ] && [ \"$2\" = \"venv\" ] && [ \"$3\" = \"--system-site-packages\" ]; then\n'
        f'  \"{sys.executable}\" -m venv \"$4\" || exit 1\n'
        f'  printf \"%s\\n\" \"{sitio}\" > \"$4/lib/$(ls \"$4/lib\")/site-packages/sistema.pth\"\n'
        "  exit 0\n"
        "fi\n"
        f'exec \"{sys.executable}\" \"$@\"\n')
    (carpeta / "python3").chmod(0o755)
    return {"PATH": f"{carpeta}{os.pathsep}{os.environ.get('PATH', '')}"}


def _python3_de_prueba() -> dict:
    """PATH extra con un python3 de prueba, o {} si el python3 del PATH es un python del sistema con las
    dependencias. Un venv no cuenta: su base (/usr/bin/python3) no tiene los paquetes."""
    sonda = "import sys; assert sys.prefix == sys.base_prefix; " + DEPS
    if subprocess.run(["python3", "-c", sonda], capture_output=True).returncode == 0:
        return {}
    return _python3_con_sistema(sysconfig.get_paths()["purelib"])


_ENV_PY3 = _python3_de_prueba()


def correr(*args, env=None, cwd=None, script=INSTALAR):
    e = {**os.environ, **_ENV_PY3, **(env or {})}
    return subprocess.run(["bash", str(script), *args], capture_output=True, text=True, env=e, timeout=300,
                          cwd=cwd)


SHELLCHECK = shutil.which("shellcheck", path=os.pathsep.join([os.path.dirname(sys.executable), os.environ.get("PATH", "")]))


@pytest.mark.skipif(not SHELLCHECK, reason="sin shellcheck")
def test_shellcheck_limpio():
    r = subprocess.run([SHELLCHECK, "-x", str(INSTALAR)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _arbol(d: pathlib.Path) -> set:
    return {str(p.relative_to(d)) for p in d.rglob("*")} if d.exists() else set()


def test_taller_comprobar_no_toca_nada(tmp_path):
    x = tmp_path / "x"
    r = correr("--modo", "taller", "--usuario", "--prefijo", str(x), "--comprobar", "--motor", "/motor")
    assert r.returncode == 0, r.stderr
    assert "haría:" in r.stdout and "boveda-taller.service" in r.stdout
    assert _arbol(x) == set()


def test_taller_con_prefijo_instala_y_es_idempotente(tmp_path):
    x = tmp_path / "x"
    r = correr("--modo", "taller", "--usuario", "--prefijo", str(x), "--motor", "/motor")
    assert r.returncode == 0, r.stdout + r.stderr
    base = x / ".local/share/boveda"
    assert (base / "actual").is_symlink() and (base / "actual/bin/boveda-demo").exists()
    unidad = (x / ".config/systemd/user/boveda-taller.service").read_text()
    assert f"{base}/actual/bin/boveda-demo --dir {base}/demo --puerto 8471" in unidad
    env = (x / ".config/boveda/boveda-taller.env").read_text()
    assert "BOVEDA_MOTOR_REAL=/motor" in env and "BOVEDA_ESCUCHA=127.0.0.1" in env
    assert oct((base / "demo").stat().st_mode & 0o777) == "0o700"
    assert "NO arrancada" in r.stdout
    # El venv funciona de verdad
    v = subprocess.run([str(base / "actual/bin/python"), "-c", "import boveda.app; print('ok')"],
                       capture_output=True, text=True)
    assert v.stdout.strip() == "ok", v.stderr
    # Segunda vez: no rompe ni pisa la configuración
    (x / ".config/boveda/boveda-taller.env").write_text("# editado a mano\n")
    r2 = correr("--modo", "taller", "--usuario", "--prefijo", str(x), "--motor", "/motor")
    assert r2.returncode == 0, r2.stderr
    assert "ya está instalada" in r2.stdout and "no cambia" in r2.stdout and "Se conserva" in r2.stdout
    assert (x / ".config/boveda/boveda-taller.env").read_text() == "# editado a mano\n"
    # Desinstalar quita versiones y unidad, deja configuración y estado
    r3 = correr("--modo", "taller", "--usuario", "--prefijo", str(x), "--desinstalar")
    assert r3.returncode == 0, r3.stderr
    assert not (base / "actual").exists() and not (x / ".config/systemd/user/boveda-taller.service").exists()
    assert (x / ".config/boveda/boveda-taller.env").exists() and (base / "demo").exists()


# ── Producción: firma fijada ─────────────────────────────────────────────────

def _clave(carpeta: pathlib.Path, nombre: str) -> pathlib.Path:
    k = carpeta / nombre
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(k)], check=True)
    return k


def _linea_firmante(clave_pub: pathlib.Path) -> str:
    return f'firmante@prueba namespaces="git" {clave_pub.read_text().strip()}\n'


@pytest.fixture
def repo_firmado(tmp_path):
    """Un checkout de prueba (fuera del repo real) con la etiqueta v0.2.0 firmada por la clave A."""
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
                    "tag", "-s", "v0.2.0", "-m", "prueba"], check=True)
    return {"repo": repo, "claves": claves, "a": a, "script": repo / "empaquetado" / "instalar.sh"}


def test_produccion_exige_version(tmp_path):
    r = correr("--prefijo", str(tmp_path / "p"))
    assert r.returncode != 0 and "indica --version" in r.stderr


def test_produccion_sin_firmante_fijado_no_instala(repo_firmado, tmp_path):
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--prefijo", str(x), script=repo_firmado["script"])
    assert r.returncode != 0 and "no hay firmante fijado" in r.stderr
    assert not (x / "opt/boveda").exists()


def test_firma_de_otro_firmante_no_instala(repo_firmado, tmp_path):
    x = tmp_path / "p"
    b = _clave(repo_firmado["claves"], "b")
    firmantes = repo_firmado["claves"] / "solo_b"
    firmantes.write_text(_linea_firmante(b))
    # La configuración del usuario acepta la clave A (la que firmó): el instalador no le hace caso.
    cfg_usuario = repo_firmado["claves"] / "gitconfig_usuario"
    a_lista = repo_firmado["claves"] / "a_lista"
    a_lista.write_text(_linea_firmante(repo_firmado["a"].with_suffix(".pub")))
    cfg_usuario.write_text(f"[gpg \"ssh\"]\n\tallowedSignersFile = {a_lista}\n")
    r = correr("--version", "v0.2.0", "--firmantes", str(firmantes), "--prefijo", str(x),
               script=repo_firmado["script"], env={"GIT_CONFIG_GLOBAL": str(cfg_usuario)})
    assert r.returncode != 0 and "no está firmada por ningún firmante" in r.stderr
    assert not (x / "opt/boveda/versiones").exists()
    # El firmante fijado queda como estaba: el fallo es antes de tocar nada
    assert (x / "etc/boveda/allowed_signers").read_text() == firmantes.read_text()


def test_firma_valida_pasa_la_verificacion(repo_firmado, tmp_path):
    # Con el firmante correcto, la etiqueta pasa; lo que venga después (dependencias, instalación) no es esta prueba.
    x = tmp_path / "p"
    firmantes = repo_firmado["claves"] / "fijar"
    firmantes.write_text(_linea_firmante(repo_firmado["a"].with_suffix(".pub")))
    r = correr("--version", "v0.2.0", "--firmantes", str(firmantes), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert "no está firmada" not in r.stderr and "no hay firmante" not in r.stderr, r.stderr
    assert r.returncode == 0, r.stdout + r.stderr


def test_instalador_instala_con_hashes_y_sin_configuracion_de_pip():
    texto = INSTALAR.read_text()
    # El pip de producción: hashes obligatorios, sin dependencias, solo ruedas binarias (PIP_ORIGEN), y con
    # --paquetes, sin índice (--no-index --find-links), siempre con el lock de la etiqueta verificada.
    assert "--require-hashes --no-deps \"${PIP_ORIGEN[@]}\" -r \"$VENV/fuente/requirements.lock\"" in texto
    assert "PIP_ORIGEN=(--only-binary=:all:)" in texto
    assert "--no-index --find-links \"$PAQUETES\"" in texto
    assert texto.count("PIP_CONFIG_FILE=/dev/null") >= 2


def test_etiqueta_sin_firmar_no_instala_aunque_el_usuario_confie(repo_firmado, tmp_path):
    subprocess.run(["git", "-C", str(repo_firmado["repo"]), "-c", "user.name=prueba", "-c", "user.email=prueba@ejemplo.invalido",
                    "tag", "v0.3.0", "-m", "sin firma"], check=True)
    x = tmp_path / "p"
    firmantes = repo_firmado["claves"] / "a.pub.firmantes"
    firmantes.write_text(_linea_firmante(repo_firmado["a"].with_suffix(".pub")))
    r = correr("--version", "v0.3.0", "--firmantes", str(firmantes), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode != 0 and "no está firmada" in r.stderr
    assert not (x / "opt/boveda/versiones").exists()


def test_firmante_fijado_distinto_no_se_cambia_desde_el_instalador(repo_firmado, tmp_path):
    x = tmp_path / "p"
    b = _clave(repo_firmado["claves"], "b")
    fijado = x / "etc/boveda/allowed_signers"
    fijado.parent.mkdir(parents=True)
    fijado.write_text(_linea_firmante(repo_firmado["a"].with_suffix(".pub")))
    otro = repo_firmado["claves"] / "otro"
    otro.write_text(_linea_firmante(b))
    r = correr("--version", "v0.2.0", "--firmantes", str(otro), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode != 0 and "no se cambia desde el instalador" in r.stderr
    assert "firmante@prueba" in fijado.read_text() and fijado.read_text() != otro.read_text()


def test_produccion_comprobar_no_toca_nada(repo_firmado, tmp_path):
    x = tmp_path / "p"
    firmantes = repo_firmado["claves"] / "fijar"
    firmantes.write_text(_linea_firmante(repo_firmado["a"].with_suffix(".pub")))
    r = correr("--version", "v0.2.0", "--firmantes", str(firmantes), "--prefijo", str(x), "--comprobar",
               script=repo_firmado["script"])
    assert r.returncode == 0, r.stderr
    assert "haría:" in r.stdout and "solo lectura" in r.stdout
    assert _arbol(x) == set()


def test_produccion_con_prefijo_instala_firmado_y_de_solo_lectura(repo_firmado, tmp_path):
    x = tmp_path / "p"
    firmantes = repo_firmado["claves"] / "fijar"
    firmantes.write_text(_linea_firmante(repo_firmado["a"].with_suffix(".pub")))
    r = correr("--version", "v0.2.0", "--firmantes", str(firmantes), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "sin useradd" in r.stdout and "sin systemctl" in r.stdout
    dest = x / "opt/boveda/versiones/v0.2.0"
    assert (dest / "VERIFICADO").read_text().startswith("etiqueta=v0.2.0\ncommit=")
    assert (x / "opt/boveda/actual").resolve() == dest.resolve()
    assert (dest / "fuente/boveda/app.py").exists() and (dest / "fuente/requirements.lock").exists()
    # El venv ve el código verificado a través del .pth, y ni fuente/ ni venv/ ni VERIFICADO son escribibles
    v = subprocess.run([str(dest / "venv/bin/python"), "-I", "-c", "import boveda.app, bcrypt; print('ok')"],
                       capture_output=True, text=True)
    assert v.stdout.strip() == "ok", v.stderr
    for ruta in (dest / "fuente", dest / "venv", dest / "VERIFICADO", dest):
        assert ruta.stat().st_mode & 0o222 == 0, ruta
    env = (x / "etc/boveda/boveda.env").read_text()
    assert "BOVEDA_MOTOR=/opt/boveda/actual" in env
    for linea in env.splitlines():
        if linea and not linea.startswith("#"):
            k, v_ = linea.split("=", 1)
            assert v_ == "" or v_.startswith("/") or v_.isdigit() or v_ in ("127.0.0.1", "produccion"), linea
    assert oct((x / "var/lib/boveda").stat().st_mode & 0o777) == "0o700"
    unidad = (x / "etc/systemd/system/boveda.service").read_text()
    for d in ("NoNewPrivileges=yes", "ProtectSystem=strict", "ReadWritePaths=", "ProtectHome=yes", "PrivateTmp=yes",
              "PrivateDevices=yes", "CapabilityBoundingSet=\n", "LimitCORE=0", "MemorySwapMax=0",
              "EnvironmentFile=/etc/boveda/boveda.env"):
        assert d in unidad, d
    assert f"ExecStart={x}/opt/boveda/actual/venv/bin/boveda-web" in unidad


def test_produccion_reinstalar_la_misma_version_no_cambia_nada(repo_firmado, tmp_path):
    x = tmp_path / "p"
    firmantes = repo_firmado["claves"] / "fijar"
    firmantes.write_text(_linea_firmante(repo_firmado["a"].with_suffix(".pub")))
    args = ("--version", "v0.2.0", "--firmantes", str(firmantes), "--prefijo", str(x))
    assert correr(*args, script=repo_firmado["script"]).returncode == 0
    antes = _arbol(x / "opt/boveda/versiones")
    r = correr(*args, script=repo_firmado["script"])
    assert r.returncode == 0, r.stderr
    assert "ya está instalada" in r.stdout
    assert _arbol(x / "opt/boveda/versiones") == antes


def test_produccion_con_umask_077_deja_la_version_legible_para_la_web(repo_firmado, tmp_path):
    """0.5.3 en CT 140 (2026-12-15): el ayudante corre con UMask=0077 y la versión instalada desde «Versiones» quedó
    en 0500/0400; la web (uid boveda) no podía ejecutar boveda-web (203/EXEC, 502 en la URL)."""
    x = tmp_path / "p"
    firmantes = repo_firmado["claves"] / "fijar"
    firmantes.write_text(_linea_firmante(repo_firmado["a"].with_suffix(".pub")))
    r = subprocess.run(["bash", str(repo_firmado["script"]), "--version", "v0.2.0", "--firmantes", str(firmantes),
                        "--prefijo", str(x)], capture_output=True, text=True, timeout=300,
                       env={**os.environ, **_ENV_PY3}, preexec_fn=lambda: os.umask(0o077))
    assert r.returncode == 0, r.stdout + r.stderr
    dest = x / "opt/boveda/versiones/v0.2.0"
    for ruta in [dest, *dest.rglob("*")]:
        if ruta.is_symlink():
            continue
        modo = ruta.stat().st_mode
        assert modo & 0o004, f"otros no leen {ruta} ({oct(modo & 0o777)})"
        if ruta.is_dir():
            assert modo & 0o001, f"otros no entran en {ruta} ({oct(modo & 0o777)})"
        assert modo & 0o222 == 0 or ruta.name == ".instalada", f"escribible: {ruta} ({oct(modo & 0o777)})"
    assert os.stat(dest / "venv/bin/boveda-web").st_mode & 0o001, "la web no puede ejecutar boveda-web"
    # El umask de quien instala se respeta en lo demás: el estado sigue cerrado.
    assert oct((x / "var/lib/boveda").stat().st_mode & 0o777) == "0o700"


def test_desinstalar_produccion_quita_versiones_aunque_sean_de_solo_lectura(tmp_path):
    x = tmp_path / "p"
    dest = x / "opt/boveda/versiones/v0.2.0"
    (dest / "fuente").mkdir(parents=True)
    (dest / "fuente/a.py").write_text("x = 1\n")
    (dest / "fuente").chmod(0o555)
    (dest / "fuente/a.py").chmod(0o444)
    r = correr("--prefijo", str(x), "--desinstalar")
    assert r.returncode == 0, r.stderr
    assert not (x / "opt/boveda/versiones").exists()


def test_taller_sin_usuario_se_niega(tmp_path):
    r = correr("--modo", "taller", "--prefijo", str(tmp_path / "t"))
    assert r.returncode != 0 and "--usuario" in r.stderr


def test_version_mal_formada(tmp_path):
    assert correr("--version", "main", "--prefijo", str(tmp_path / "t")).returncode != 0


def test_sin_red_exige_bcrypt_en_el_sistema(tmp_path):
    # Un «sistema» con flask, pyyaml, pyrage y waitress, pero sin bcrypt: el instalador tiene que negarse.
    sitio = tmp_path / "sistema" / "site-packages"
    sitio.mkdir(parents=True)
    purelib = pathlib.Path(sysconfig.get_paths()["purelib"])
    for entrada in purelib.iterdir():
        if not entrada.name.startswith("bcrypt"):
            (sitio / entrada.name).symlink_to(entrada)
    env = _python3_con_sistema(str(sitio))
    x = tmp_path / "x"
    r = correr("--modo", "taller", "--usuario", "--prefijo", str(x), "--motor", "/motor", env=env)
    assert r.returncode != 0 and "bcrypt" in r.stderr, r.stdout + r.stderr
    assert not (x / ".local/share/boveda/actual").exists()


# ── Producción: etiqueta atada al objeto, checkout limpio y en la versión, y el layout con .git ──

def _sobre(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=prueba", "-c",
                           "user.email=prueba@ejemplo.invalido", *args], capture_output=True, text=True, check=True)


def _firmantes(repo_firmado, nombre="fijar"):
    f = repo_firmado["claves"] / nombre
    f.write_text(_linea_firmante(repo_firmado["a"].with_suffix(".pub")))
    return f


def test_tag_movida_a_otro_objeto_firmado_no_instala(repo_firmado, tmp_path):
    # refs/tags/v0.3.0 apunta al objeto firmado de v0.2.0: la firma es válida, pero el nombre no es el suyo.
    repo = repo_firmado["repo"]
    objeto = _sobre(repo, "rev-parse", "refs/tags/v0.2.0").stdout.strip()
    _sobre(repo, "update-ref", "refs/tags/v0.3.0", objeto)
    x = tmp_path / "p"
    r = correr("--version", "v0.3.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode != 0 and "apunta a una etiqueta con otro nombre" in r.stderr
    assert not (x / "opt/boveda/versiones").exists()


def test_checkout_en_otra_version_no_instala(repo_firmado, tmp_path):
    repo = repo_firmado["repo"]
    (repo / "otro.txt").write_text("x\n")
    _sobre(repo, "add", "otro.txt")
    _sobre(repo, "commit", "-q", "-m", "posterior")
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode != 0 and "el checkout no está en" in r.stderr


def test_checkout_con_cambios_no_instala(repo_firmado, tmp_path):
    (repo_firmado["repo"] / "boveda" / "app.py").write_text("# cambio sin commit\n")
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode != 0 and "cambios sin commit" in r.stderr


def test_sin_red_en_produccion_sin_prefijo_se_niega(repo_firmado):
    r = correr("--version", "v0.2.0", "--sin-red", script=repo_firmado["script"])
    assert r.returncode != 0 and "--sin-red en producción solo vale con --prefijo" in r.stderr


def test_lanzadores_con_I_en_el_shebang_y_fuente_con_git(repo_firmado, tmp_path, monkeypatch):
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode == 0, r.stdout + r.stderr
    dest = x / "opt/boveda/versiones/v0.2.0"
    for lanzador in ("boveda-web", "boveda-crear-identidad", "boveda-demo", "boveda"):
        assert (dest / "venv/bin" / lanzador).read_text().startswith(f"#!{dest}/venv/bin/python -IB\n")
    # El clon tiene .git y su HEAD es el commit verificado (el que dice VERIFICADO)
    commit = [l.split("=", 1)[1] for l in (dest / "VERIFICADO").read_text().splitlines() if l.startswith("commit=")][0]
    assert (dest / "fuente/.git").exists()
    assert _sobre(dest / "fuente", "rev-parse", "HEAD").stdout.strip() == commit
    # Layout real con fuente/ de OTRO dueño: git solo lo lee si safe.directory lo admite (la web corre como boveda)
    import boveda.motor.paquete as P
    real = subprocess.run
    def como_otro_dueno(orden, *a, **kw):
        if orden and orden[0] == "git":
            kw["env"] = {**(kw.get("env") or {}), "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}
        return real(orden, *a, **kw)
    monkeypatch.setattr(P.subprocess, "run", como_otro_dueno)
    assert P._git_seguro(dest / "fuente", "rev-parse", "HEAD").stdout.strip() == commit
    assert P._git_seguro(dest / "fuente", "status", "--porcelain").stdout.strip() == ""


# ── Ronda 2 (revisión final): lanzadores que arrancan, y firma que no se puede falsear desde el checkout ──

@pytest.fixture
def prefijo_corto():
    """Un prefijo corto: la ruta del lanzador tiene que caber en el límite de shebang del kernel. Va en
    /tmp, fuera de tmp_path, así que se borra aquí al acabar: el instalador deja partes sin permiso de
    escritura y, sin esto, cada pasada dejaba una instalación entera en /tmp (2026-11-17: 539 carpetas
    y 8,4 GB de un tmpfs en RAM, hasta «No space left on device»)."""
    d = pathlib.Path(tempfile.mkdtemp(prefix="bvr", dir="/tmp"))
    yield d
    for carpeta, dirs, _ in os.walk(d):
        for nombre in dirs:
            ruta = os.path.join(carpeta, nombre)
            if not os.path.islink(ruta):
                os.chmod(ruta, os.stat(ruta).st_mode | 0o700)
    shutil.rmtree(d, ignore_errors=True)


def test_lanzador_instalado_arranca_aislado(repo_firmado, prefijo_corto):
    x = prefijo_corto
    try:
        firmantes = _firmantes(repo_firmado)
        r = correr("--version", "v0.2.0", "--firmantes", str(firmantes), "--prefijo", str(x),
                   script=repo_firmado["script"])
        assert r.returncode == 0, r.stdout + r.stderr
        lanzador = x / "opt/boveda/versiones/v0.2.0/venv/bin/boveda-crear-identidad"
        assert len(str(lanzador)) < 120
        # Un módulo «sombra» en PYTHONPATH: si el lanzador no va con -I, lo carga y sale con 77.
        sombra = x / "sombra"
        (sombra / "boveda").mkdir(parents=True)
        (sombra / "boveda/__init__.py").write_text("")
        (sombra / "boveda/crear_identidad.py").write_text(
            "import sys\ndef main():\n    sys.stderr.write('SOMBRA\\n')\n    return 77\n")
        e = {**os.environ, "PYTHONPATH": str(sombra)}
        # Sin argumentos, el lanzador REAL imprime su uso y sale con 2 (el de la instalación, no la sombra).
        p = subprocess.run([str(lanzador)], capture_output=True, text=True, env=e, timeout=60)
        assert p.returncode == 2, (p.returncode, p.stderr)
        assert "cifra una identidad age" in p.stderr and "SOMBRA" not in p.stderr, p.stderr
        assert "Unknown option" not in p.stderr
    finally:
        shutil.rmtree(x, ignore_errors=True)


def _tag_pgp_falso(repo, nombre):
    """Una etiqueta anotada con un bloque PGP falso (git elige el verificador por el formato de la firma)."""
    commit = _sobre(repo, "rev-parse", "HEAD").stdout.strip()
    cuerpo = (f"object {commit}\ntype commit\ntag {nombre}\n"
              "tagger x <x@x.invalid> 1700000000 +0000\n\nfalsa\n"
              "-----BEGIN PGP SIGNATURE-----\n\nAAAA\n-----END PGP SIGNATURE-----\n")
    obj = subprocess.run(["git", "-C", str(repo), "mktag"], input=cuerpo, capture_output=True, text=True, check=True)
    _sobre(repo, "update-ref", f"refs/tags/{nombre}", obj.stdout.strip())


def _verificador_mentiroso(dirpath):
    """Un programa que dice GOODSIG y «Good "git" signature» y sale con 0. Deja una marca al lado
    (`mentiroso.usado`) si alguien lo ejecuta: la defensa es que el instalador NUNCA lo llame, no que
    alguna comprobación posterior lo pare por casualidad."""
    p = pathlib.Path(dirpath) / "mentiroso"
    p.write_text("#!/bin/sh\n"
                 f"touch '{p}.usado'\n"
                 "echo '[GNUPG:] NEWSIG'\n"
                 "echo '[GNUPG:] GOODSIG 0123456789ABCDEF falso'\n"
                 "echo '[GNUPG:] VALIDSIG 0123456789ABCDEF0123456789ABCDEF01234567 2026-01-01 1 0 4 0 1 10 00 0123'\n"
                 "echo '[GNUPG:] TRUST_ULTIMATE 0 pgp'\n"
                 "echo 'Good \"git\" signature for firmante@prueba with ED25519 key SHA256:falso'\nexit 0\n")
    p.chmod(0o755)
    return p


def test_pgp_falso_con_gpg_program_del_checkout_no_pasa(repo_firmado, tmp_path):
    repo = repo_firmado["repo"]
    mentiroso = _verificador_mentiroso(tmp_path)
    _sobre(repo, "config", "gpg.program", str(mentiroso))      # el .git/config del checkout
    _tag_pgp_falso(repo, "v0.3.0")
    x = tmp_path / "p"
    r = correr("--version", "v0.3.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode != 0 and "no está firmada" in r.stderr, r.stderr
    assert not (x / "opt/boveda/versiones").exists()
    # Lo determinista: el gpg.program del checkout no se ejecuta nunca (el revisor vio sobrevivir una vez
    # al mutante que quita el desarme, porque la instalación fallaba igual por otro motivo).
    assert not pathlib.Path(f"{mentiroso}.usado").exists(), "el instalador ejecutó el gpg.program del checkout"


def test_verificador_mudo_con_rc_0_no_se_acepta(repo_firmado, tmp_path):
    # Un verificador que sale con 0 pero no dice nada: git 2.53 ya lo rechaza (y el instalador exige además la
    # línea «Good "git" signature»). Esta prueba fija ese comportamiento.
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "ssh-keygen").write_text("#!/bin/sh\nexit 0\n")
    (fake / "ssh-keygen").chmod(0o755)
    x = tmp_path / "p"
    env = {"PATH": f"{fake}{os.pathsep}{os.environ.get('PATH', '')}"}
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"], env=env)
    assert r.returncode != 0 and "no está firmada" in r.stderr, r.stderr
    assert not (x / "opt/boveda/versiones").exists()


def test_repo_con_filtro_no_se_instala(repo_firmado, tmp_path):
    _sobre(repo_firmado["repo"], "config", "filter.x.clean", "true")
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode != 0 and "filter." in r.stderr


def test_fsmonitor_del_checkout_no_se_ejecuta(repo_firmado, tmp_path):
    marca = tmp_path / "marca"
    script = tmp_path / "fsm.sh"
    script.write_text(f"#!/bin/sh\ntouch {marca}\nexit 0\n")
    script.chmod(0o755)
    _sobre(repo_firmado["repo"], "config", "core.fsmonitor", str(script))
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert not marca.exists()


# ── Ronda 3: git sin descarga perezosa, comprobación antes de la primera orden, taller igual, importador ─────

def _git_que_registra(dirpath):
    """Un `git` de PATH que anota su entorno de descarga y sus argumentos y después ejecuta el git real."""
    real = shutil.which("git")
    log = pathlib.Path(dirpath) / "git.log"
    g = pathlib.Path(dirpath) / "bin"
    g.mkdir(exist_ok=True)
    (g / "git").write_text(f'#!/bin/sh\necho "$GIT_NO_LAZY_FETCH $GIT_ALLOW_PROTOCOL $*" >> {log}\nexec {real} "$@"\n')
    (g / "git").chmod(0o755)
    return {"PATH": f"{g}{os.pathsep}{_ENV_PY3.get('PATH', os.environ.get('PATH', ''))}"}, log


def test_las_ordenes_git_van_sin_descarga_perezosa_ni_transporte(repo_firmado, tmp_path):
    env, log = _git_que_registra(tmp_path)
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"], env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    lineas = log.read_text().splitlines()
    assert lineas
    for l in lineas:
        if " clone " in l:
            assert l.startswith("1 file "), l                 # el clon local: el único transporte
        else:
            assert l.startswith("1 none "), l                  # todo lo demás: sin transporte y sin fetch perezoso


@pytest.mark.parametrize("config,motivo", [
    ('[filter "x"]\n\tclean = true\n', "filter."),
    ("[include]\n\tpath = /tmp/otra\n", "filter./include."),
    ('[remote "origin"]\n\tpromisor = true\n', "promisor"),
    ("[extensions]\n\tpartialclone = origin\n", "promisor"),
    ('[core] [filter "x"]\n\tclean = true\n', "filter./include."),          # cabecera en la misma línea
    ("[extensions] partialclone = origin\n", "promisor"),                    # en una sola línea
    ('[remote "origin"]\n\tpromisor\n', "promisor"),                        # sin «=»
    ('[remote "origin"]\n\tpartialclonefilter = blob:none\n', "promisor"),
    ("[extensions]\n\tworktreeConfig = true\n", "promisor"),
    ('[INCLUDE]\n\tpath = /tmp/otra\n', "filter./include."),                 # mayúsculas
])
def test_configuracion_peligrosa_se_rechaza_antes_de_cualquier_orden_git(repo_firmado, tmp_path, config, motivo):
    cfg = repo_firmado["repo"] / ".git" / "config"
    cfg.write_text(cfg.read_text() + config)
    env, log = _git_que_registra(tmp_path)
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"], env=env)
    assert r.returncode != 0 and motivo in r.stderr, r.stderr
    assert not log.exists() or log.read_text() == ""          # ni una orden git sobre el checkout
    assert not (x / "opt/boveda/versiones").exists()


def test_taller_verifica_con_el_mismo_git_desarmado(repo_firmado, tmp_path):
    # Un PGP falso con el gpg.program del checkout: el taller también lo rechaza.
    mentiroso = _verificador_mentiroso(tmp_path)
    _sobre(repo_firmado["repo"], "config", "gpg.program", str(mentiroso))
    _tag_pgp_falso(repo_firmado["repo"], "v0.3.0")
    x = tmp_path / "t"
    # Con el firmante válido fijado: solo el PGP falso podría colarse, y no debe.
    r = correr("--modo", "taller", "--usuario", "--version", "v0.3.0", "--firmantes", str(_firmantes(repo_firmado)),
               "--prefijo", str(x), "--motor", "/motor", script=repo_firmado["script"])
    assert r.returncode != 0 and "no está firmada" in r.stderr, r.stderr


def test_taller_con_firmante_instala_y_fija_el_firmante(repo_firmado, tmp_path):
    x = tmp_path / "t"
    f = _firmantes(repo_firmado)
    r = correr("--modo", "taller", "--usuario", "--version", "v0.2.0", "--firmantes", str(f), "--prefijo", str(x),
               "--motor", "/motor", script=repo_firmado["script"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert (x / ".config/boveda/allowed_signers").read_text() == f.read_text()
    lanzador = (x / ".local/share/boveda/actual/bin/boveda-demo").read_text()
    assert lanzador.splitlines()[0].endswith(" -IB")


@pytest.mark.parametrize("modo,ruta_lanzador", [
    ("produccion", "opt/boveda/actual/venv/bin/boveda"),
    ("taller", ".local/share/boveda/actual/bin/boveda"),
])
def test_cli_del_importador_arranca_aislada(repo_firmado, tmp_path, modo, ruta_lanzador, prefijo_corto):
    x = prefijo_corto
    try:
        if modo == "produccion":
            args = ["--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado))]
        else:
            args = ["--modo", "taller", "--usuario", "--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)),
                    "--motor", "/motor"]
        r = correr(*args, "--prefijo", str(x), script=repo_firmado["script"])
        assert r.returncode == 0, r.stdout + r.stderr
        lanzador = x / ruta_lanzador
        assert lanzador.exists()
        sombra = x / "sombra"
        (sombra / "boveda").mkdir(parents=True)
        (sombra / "boveda/__init__.py").write_text("")
        (sombra / "boveda/cli.py").write_text("import sys\ndef entrada():\n    sys.stderr.write('SOMBRA\\n')\n    sys.exit(77)\n")
        e = {**os.environ, "PYTHONPATH": str(sombra)}
        p = subprocess.run([str(lanzador)], capture_output=True, text=True, env=e, timeout=60)
        assert p.returncode == 2, (p.returncode, p.stderr)               # sin argumentos, la CLI real: uso y 2
        assert "boveda importar" in p.stderr and "SOMBRA" not in p.stderr, p.stderr
    finally:
        shutil.rmtree(x, ignore_errors=True)


def test_taller_sin_firmante_y_sin_permitir_no_instala(repo_firmado, tmp_path):
    x = tmp_path / "t"
    r = correr("--modo", "taller", "--usuario", "--version", "v0.2.0", "--prefijo", str(x), "--motor", "/motor",
               script=repo_firmado["script"])
    assert r.returncode != 0 and "no está firmada" in r.stderr, r.stderr
    assert not (x / ".local/share/boveda/versiones").exists()


def test_taller_permitir_sin_firma_avisa_y_instala(repo_firmado, tmp_path):
    x = tmp_path / "t"
    r = correr("--modo", "taller", "--usuario", "--version", "v0.2.0", "--prefijo", str(x), "--motor", "/motor",
               "--permitir-sin-firma", script=repo_firmado["script"])
    assert r.returncode == 0 and "AVISO" in r.stdout, r.stdout + r.stderr


def test_taller_verifica_con_git_desarmado_en_el_registro(repo_firmado, tmp_path):
    # Lo que se comprueba es la ORDEN: la verificación del taller lleva los verificadores desarmados y el entorno
    # sin descarga perezosa, igual que en producción. (Un PGP falso no siempre llega a ejecutarse con git 2.53.)
    env, log = _git_que_registra(tmp_path)
    x = tmp_path / "t"
    r = correr("--modo", "taller", "--usuario", "--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)),
               "--prefijo", str(x), "--motor", "/motor", script=repo_firmado["script"], env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    verificaciones = [l for l in log.read_text().splitlines() if "verify-tag" in l]
    assert verificaciones, "el taller no verificó con git"
    for l in verificaciones:
        assert l.startswith("1 none "), l
        assert "gpg.program=/bin/false" in l and "gpg.openpgp.program=/bin/false" in l, l


def test_config_worktree_del_checkout_se_rechaza_sin_orden_git(repo_firmado, tmp_path):
    (repo_firmado["repo"] / ".git" / "config.worktree").write_text("[core]\n\tfsmonitor = /bin/false\n")
    env, log = _git_que_registra(tmp_path)
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"], env=env)
    assert r.returncode != 0 and "config.worktree" in r.stderr, r.stderr
    assert not log.exists() or log.read_text() == ""


def test_status_del_checkout_ignora_submodulos(repo_firmado, tmp_path):
    # Un submódulo sucio hace que git ejecute cosas DENTRO de él: el estado del checkout no los mira.
    env, log = _git_que_registra(tmp_path)
    x = tmp_path / "p"
    r = correr("--version", "v0.2.0", "--firmantes", str(_firmantes(repo_firmado)), "--prefijo", str(x),
               script=repo_firmado["script"], env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    # Solo el estado del CHECKOUT del operador (el de fuente/ es nuestro clon).
    estados = [l for l in log.read_text().splitlines() if " status " in l and "/fuente" not in l]
    assert estados and all("--ignore-submodules=all" in l for l in estados), estados



def test_taller_llama_a_python_con_I_y_pip_sin_configuracion_ajena(tmp_path):
    """0.2.1: también en modo taller, las llamadas a Python van con -I -B, y el pip del venv, sin pip.conf ajeno
    (PIP_CONFIG_FILE=/dev/null). Sin --prefijo (que fuerza --sin-red) es la rama con pip. Se mira lo que el
    instalador diría con --comprobar, que imprime cada orden; HOME va a una carpeta vacía, nada se toca."""
    r = correr("--modo", "taller", "--usuario", "--comprobar", "--motor", "/motor", env={"HOME": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    lineas = r.stdout.splitlines()
    assert any(l.startswith("haría: python3 -I -B -m venv ") for l in lineas)
    assert any(l.startswith("haría: env PIP_CONFIG_FILE=/dev/null ") and " -I -B -m pip install " in l for l in lineas)
    assert not [l for l in lineas if "/bin/pip " in l], "ningún pip del venv sin -I"
