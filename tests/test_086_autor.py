"""0.8.6: «Publicar» en un repo de datos sin autor (un clon, y el usuario del servicio sin configuración global).

En producción git se negó: «Author identity unknown». La bóveda firma entonces como ella (boveda/motor/paquete.py
`_autor`); si el repo ya tiene autor, se respeta. Con git de verdad. Mutantes en tests/mutantes.d/086-autor.py."""
import subprocess

import pytest

from boveda.motor import paquete as P


def _git(raiz, *a):
    return subprocess.run(["git", "-C", str(raiz), *a], capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # Sin configuración global ni de sistema: como el usuario boveda del CT 140.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HOME", str(tmp_path / "casa"))
    monkeypatch.delenv("GIT_AUTHOR_NAME", raising=False)
    monkeypatch.delenv("GIT_COMMITTER_NAME", raising=False)
    monkeypatch.delenv("EMAIL", raising=False)
    raiz = tmp_path / "datos"
    (raiz / "vault").mkdir(parents=True)
    (raiz / "ops").mkdir()
    (raiz / "ops" / "vault-mapa.yaml").write_text("services: {}\ninfrastructure: {}\n")
    (raiz / "vault" / "huellas.json").write_text("{}\n")
    _git(raiz, "init", "-q", "-b", "main")
    _git(raiz, "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    _git(raiz, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "x")
    m = P.MotorPaquete.__new__(P.MotorPaquete)
    m.raiz = raiz
    m.cfg = type("C", (), {"diario": tmp_path / "diario.jsonl", "estado": tmp_path, "cerrojo": tmp_path / "c"})()
    m._exigir_escritor = lambda: None
    m._entorno = lambda clave=None, firmar=False: None          # el entorno del proceso de la prueba
    m._correr = lambda args, **kw: P.Resultado(*(lambda r: (r.returncode, r.stdout + r.stderr))(
        subprocess.run(args, cwd=raiz, capture_output=True, text=True)))
    (raiz / "vault" / "huellas.json").write_text('{"cambia": 1}\n')
    return m, raiz


def test_sin_autor_firma_como_la_boveda(repo):
    m, raiz = repo
    r = m.commit("publicar sin autor")
    assert r.ok, r.texto
    assert _git(raiz, "log", "-1", "--format=%an <%ae>").stdout.strip() == "boveda <boveda@localhost>"


def test_con_autor_se_respeta(repo):
    m, raiz = repo
    _git(raiz, "config", "user.name", "Quien Sea")
    _git(raiz, "config", "user.email", "quien@ejemplo.invalid")
    assert m.commit("publicar con autor").ok
    assert _git(raiz, "log", "-1", "--format=%an <%ae>").stdout.strip() == "Quien Sea <quien@ejemplo.invalid>"


def test_los_hooks_reciben_el_interprete_del_motor(tmp_path):
    """El pre-commit de homelab-ops llama al motor por ops/lib/envoltorio.py, que respeta BOVEDA_PYTHON. En
    producción no lo tenía y buscaba un motor viejo en $HOME: «Publicar» se paraba en el hook."""
    m = P.MotorPaquete.__new__(P.MotorPaquete)
    m.raiz = tmp_path
    m.python = "/opt/boveda/actual/venv/bin/python"
    m.cfg = type("C", (), {"diario": tmp_path / "d", "estado": tmp_path, "cerrojo": tmp_path / "c",
                           "auditoria": tmp_path / "a", "pimienta": None})()
    assert m._entorno()["BOVEDA_PYTHON"] == "/opt/boveda/actual/venv/bin/python"


def test_un_hook_que_usa_el_motor_deja_publicar(repo, tmp_path):
    """De punta a punta con git: un pre-commit como el de homelab-ops (sale con 3 si no hay motor)."""
    import sys
    m, raiz = repo
    m.python = sys.executable
    m.cfg.auditoria, m.cfg.pimienta = tmp_path / "a", None
    hooks = raiz / "ops" / "hooks"
    hooks.mkdir()
    (hooks / "pre-commit").write_text('#!/bin/sh\n[ -x "$BOVEDA_PYTHON" ] || exit 3\n'
                                      '"$BOVEDA_PYTHON" -I -c "import boveda.motor.huellas" || exit 3\n')
    (hooks / "pre-commit").chmod(0o755)
    del m._entorno                                             # el de verdad
    m._correr = lambda args, **kw: P.Resultado(*(lambda r: (r.returncode, r.stdout + r.stderr))(
        subprocess.run(args, cwd=raiz, capture_output=True, text=True, env=m._entorno())))
    r = m.commit("publicar con el hook")
    assert r.ok, r.texto
