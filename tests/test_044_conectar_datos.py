"""0.4.4: empaquetado/conectar-datos.sh conecta la bóveda con su repo de datos de GitHub en una orden. Con dobles de
`gh`, `git` e `id` en el PATH y BOVEDA_RAIZ_PRUEBA (rutas bajo una carpeta temporal): nada toca GitHub."""
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
GUION = RAIZ / "empaquetado" / "conectar-datos.sh"
REPO = "cuenta/boveda-datos"
GITHUB = "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"

DOBLE = r'''
import os, pathlib, sys
d = pathlib.Path(os.environ["DOBLES"])
n = pathlib.Path(sys.argv[0]).name
a = sys.argv[1:]
with open(d / "diario", "a") as f:
    f.write(n + " " + " ".join(a) + "\n")
if n == "id":
    print(0); sys.exit(0)
if n == "git":                      # git clone -q URL DEST
    pathlib.Path(a[-1], ".git").mkdir(parents=True, exist_ok=True); sys.exit(0)
dentro = d / "dentro"
if a[:2] == ["auth", "status"]:
    sys.exit(0 if dentro.exists() else 1)
if a[:2] == ["auth", "login"]:
    dentro.touch(); sys.exit(0)
if a[:2] == ["auth", "logout"]:
    dentro.unlink(missing_ok=True); sys.exit(0)
if a[:2] == ["repo", "view"]:
    sys.exit(0 if a[2] == os.environ["REPO_VISIBLE"] else 1)
claves = d / "claves"
if a[:1] == ["api"]:
    print(claves.read_text() if claves.exists() else "", end=""); sys.exit(0)
if a[:3] == ["repo", "deploy-key", "add"]:
    pub = " ".join(pathlib.Path(a[3]).read_text().split()[:2])
    with open(claves, "a") as f:
        f.write(pub + "\n")
    sys.exit(0)
sys.exit(9)
'''


@pytest.fixture
def ent(tmp_path):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for n in ("gh", "git", "id"):
        (bin_ / n).write_text(f"#!{sys.executable}\n" + DOBLE)
        (bin_ / n).chmod(0o755)
    raiz = tmp_path / "raiz"
    (raiz / "etc/boveda").mkdir(parents=True)
    (raiz / "etc/boveda/boveda.env").write_text("BOVEDA_DATOS=/srv/boveda/datos\n")
    (raiz / "var/lib/boveda").mkdir(parents=True)
    dobles = tmp_path / "dobles"
    dobles.mkdir()

    class E:
        pass
    e = E()
    e.raiz, e.dobles = raiz, dobles
    e.datos = raiz / "srv/boveda/datos"
    e.ssh = raiz / "var/lib/boveda/.ssh"
    e.env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "BOVEDA_RAIZ_PRUEBA": str(raiz),
             "DOBLES": str(dobles), "REPO_VISIBLE": REPO}

    def correr(*args):
        return subprocess.run(["bash", str(GUION), *args], capture_output=True, text=True, env=e.env, timeout=60)

    def diario():
        f = dobles / "diario"
        return f.read_text().splitlines() if f.exists() else []
    e.correr, e.diario = correr, diario
    return e


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="sin ssh-keygen")
def test_de_cero_entra_registra_con_escritura_configura_clona_y_sale(ent):
    r = ent.correr(REPO)
    assert r.returncode == 0, r.stdout + r.stderr
    d = ent.diario()
    assert "gh auth login --hostname github.com --git-protocol https --web" in d
    add = [l for l in d if l.startswith("gh repo deploy-key add")]
    assert len(add) == 1 and f"--repo {REPO}" in add[0] and "--allow-write" in add[0]
    assert f"git clone -q git@github.com:{REPO}.git {ent.datos}" in d
    assert d[-1].startswith("gh auth logout"), "la sesión de gh se cierra al acabar"
    conf = (ent.ssh / "config").read_text()
    assert "Host github.com" in conf and "IdentityFile /var/lib/boveda/.ssh/datos" in conf
    assert "IdentitiesOnly yes" in conf and "StrictHostKeyChecking yes" in conf
    assert (ent.ssh / "known_hosts_github").read_text().strip() == GITHUB
    assert (ent.ssh / "datos").exists() and (ent.datos / ".git").is_dir()
    assert "Comprobar acceso" in r.stdout


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="sin ssh-keygen")
def test_con_sesion_ya_abierta_no_entra_otra_vez_pero_la_cierra(ent):
    (ent.dobles / "dentro").touch()
    r = ent.correr(REPO)
    assert r.returncode == 0, r.stdout + r.stderr
    d = ent.diario()
    assert not [l for l in d if l.startswith("gh auth login")]
    assert d[-1].startswith("gh auth logout") and not (ent.dobles / "dentro").exists()
    assert "Sesión de GitHub cerrada" in r.stdout


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="sin ssh-keygen")
def test_repetir_no_duplica_la_clave_ni_la_configuracion(ent):
    assert ent.correr(REPO).returncode == 0
    shutil.rmtree(ent.datos)              # como si el clon se hubiera perdido
    r = ent.correr(REPO)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len([l for l in ent.diario() if l.startswith("gh repo deploy-key add")]) == 1
    assert (ent.ssh / "config").read_text().count("Host github.com") == 1
    assert "ya estaba registrada" in r.stdout


def test_con_el_repo_ya_clonado_no_hace_nada(ent):
    (ent.datos / ".git").mkdir(parents=True)
    (ent.dobles / "dentro").touch()
    r = ent.correr(REPO)
    assert r.returncode == 0 and "no hay nada que hacer" in r.stdout
    d = ent.diario()
    assert not [l for l in d if l.startswith(("gh repo", "gh api", "gh auth login", "git "))]
    assert d[-1].startswith("gh auth logout"), "también sin nada que hacer, la sesión se cierra"


def test_carpeta_con_otra_cosa_se_niega_sin_tocar_github(ent):
    ent.datos.mkdir(parents=True)
    (ent.datos / "algo").write_text("x")
    r = ent.correr(REPO)
    assert r.returncode != 0 and "no está vacía" in r.stderr
    assert not [l for l in ent.diario() if l.startswith(("gh repo", "gh api", "gh auth login"))]


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="sin ssh-keygen")
def test_repo_que_no_se_ve_para_y_cierra_la_sesion(ent):
    ent.env["REPO_VISIBLE"] = "otra/cosa"
    r = ent.correr(REPO)
    assert r.returncode != 0 and "no veo" in r.stderr
    d = ent.diario()
    assert not [l for l in d if l.startswith(("gh repo deploy-key", "git clone"))]
    assert d[-1].startswith("gh auth logout")


@pytest.mark.parametrize("repo", ["", "sin-barra", "a/b/c", "cuenta/repo;rm", "../x"])
def test_repo_mal_escrito_se_niega(ent, repo):
    r = ent.correr(repo)
    assert r.returncode != 0 and "uso:" in r.stderr
    assert ent.diario() == [] or all(l.startswith("id ") for l in ent.diario())


def test_shellcheck():
    sc = shutil.which("shellcheck")
    if not sc:
        pytest.skip("sin shellcheck")
    r = subprocess.run([sc, "-x", str(GUION)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
