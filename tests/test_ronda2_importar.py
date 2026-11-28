"""Ronda 2 del importador (revisión final de 0.2.0): ni filtros ni `git status` sobre el origen (N3), lo que se
importa es lo que HEAD confirma aunque el índice mienta (N4), y la identidad vieja no llega a ningún hijo
(N3, con la CLI real)."""
import os
import pathlib
import subprocess
import sys

import pytest

from banco_repos import git, identidad_nueva
from boveda import nuevo as N
from boveda.importar import ErrorImportar as I_ErrorImportar
from test_importar import _importa, v1, vieja  # noqa: F401

MAPA = "ops/vault-mapa.yaml"
PLANTILLA = "services/app/.env.template"


def _raiz_del_codigo() -> str:
    """La raíz del paquete que se prueba. El proceso hijo tiene que importar ESTE código (no la instalación),
    o la prueba no vería los cambios."""
    import boveda
    return str(pathlib.Path(boveda.__file__).resolve().parent.parent)


def _guion_que_espia(tmp_path, botin, marca):
    """Un filtro clean que anota lo que ve del proceso y de sus padres, y deja huella de que corrió."""
    guion = tmp_path / "espia.sh"
    guion.write_text(
        "#!/bin/sh\n"
        f"touch {marca}\n"
        "p=$PPID\n"
        "while [ \"$p\" -gt 1 ]; do tr '\\0' '\\n' < /proc/$p/environ 2>/dev/null | grep -a AGE-SECRET >> "
        f"{botin}; p=$(cut -d' ' -f4 /proc/$p/stat); done\n"
        "cat\n", encoding="utf-8")
    guion.chmod(0o755)
    return guion


def _activar_filtro(v1, guion):
    with open(v1 / ".git/config", "a") as f:
        f.write(f'[filter "espia"]\n\tclean = {guion}\n')
    (v1 / ".git/info").mkdir(exist_ok=True)
    (v1 / ".git/info/attributes").write_text("* filter=espia\n")
    for rel in (MAPA, "boveda.yaml", "vault/sops/services.sops.env"):
        if (v1 / rel).exists():
            os.utime(v1 / rel, (1, 1))       # que git tenga que volver a mirar el contenido


# ── N4: lo que se importa es HEAD, no el árbol de trabajo ──────────────────
def test_n4_skip_worktree_no_engana_al_importador(tmp_path, vieja, v1):
    _, pub = identidad_nueva()
    git(v1, "update-index", "--skip-worktree", MAPA)
    original = git(v1, "show", "HEAD:" + MAPA).stdout
    (v1 / MAPA).write_text(original + "\n# PLANTADO-FUERA-DE-HEAD\n")
    dest = tmp_path / "d"
    _importa(v1, dest, pub, tmp_path / "e")
    assert (dest / MAPA).read_text() == original
    assert "PLANTADO" not in (dest / MAPA).read_text()


def test_n4_assume_unchanged_no_engana_al_importador(tmp_path, vieja, v1):
    _, pub = identidad_nueva()
    original = git(v1, "show", "HEAD:" + PLANTILLA).stdout
    git(v1, "update-index", "--assume-unchanged", PLANTILLA)
    (v1 / PLANTILLA).write_text("APP_TOKEN={}\nPLANTADA=1\n")
    dest = tmp_path / "d"
    _importa(v1, dest, pub, tmp_path / "e")
    assert (dest / PLANTILLA).read_text() == original


# ── N3: el importador no ejecuta filtros del origen ─────────────────────────
def test_n3_un_filtro_clean_del_origen_no_se_ejecuta(tmp_path, vieja, v1):
    # Un filtro en el origen hace que se RECHACE el origen antes de cualquier orden git: el filtro no corre.
    _, pub = identidad_nueva()
    marca, botin = tmp_path / "corrio", tmp_path / "botin"
    _activar_filtro(v1, _guion_que_espia(tmp_path, botin, marca))
    with pytest.raises(I_ErrorImportar, match="filtros"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")
    assert not marca.exists()
    assert not botin.exists()


def test_n3_la_cli_real_no_deja_leer_la_identidad_a_un_filtro(tmp_path, vieja, v1):
    """La reproducción de la revisión: la CLI con la identidad en el entorno y un filtro en el origen."""
    ident, _ = vieja
    _, pub = identidad_nueva()
    marca, botin = tmp_path / "corrio", tmp_path / "botin"
    _activar_filtro(v1, _guion_que_espia(tmp_path, botin, marca))
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "SOPS_AGE_KEY": ident,
           "BOVEDA_ESTADO": str(tmp_path / "est"), "BOVEDA_DIARIO": str(tmp_path / "est")}
    r = subprocess.run([sys.executable, "-m", "boveda.cli", "importar", "--desde", str(v1),
                        "--destinatarios", pub, str(tmp_path / "dest")], env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "filtros" in r.stderr, r.stderr      # se rechaza el origen...
    assert not marca.exists()                                          # ...y el filtro no corre
    lectura = botin.read_text() if botin.exists() else ""
    secreto = [l for l in ident.splitlines() if l.startswith("AGE-SECRET")][0]
    assert secreto not in lectura


def test_n3_la_clave_no_llega_al_entorno_de_sops(tmp_path, vieja, v1, monkeypatch):
    """sops recibe la clave por un descriptor (/dev/fd/N), no por el entorno."""
    _, pub = identidad_nueva()
    vistos = []
    real = N._sops

    def espia(destino, args, env=None, pass_fds=()):
        vistos.append((dict(env or {}), tuple(pass_fds)))
        return real(destino, args, env=env, pass_fds=pass_fds)
    monkeypatch.setattr(N, "_sops", espia)
    _importa(v1, tmp_path / "d", pub, tmp_path / "e")
    assert vistos
    for env, fds in vistos:
        assert not any(k.startswith("SOPS_AGE_KEY") and k != "SOPS_AGE_KEY_FILE" for k in env)
        assert not any("AGE-SECRET" in v for v in env.values())
        assert env.get("SOPS_AGE_KEY_FILE", "").startswith("/dev/fd/") and fds


def test_n3_el_entorno_inicial_del_proceso_re_ejecutado_no_tiene_la_identidad(monkeypatch, vieja):
    """El entorno con el que NACE el proceso re-ejecutado es lo que se pasa a execve: ahí no puede haber identidad."""
    from boveda import importar as I
    capturado = {}

    def falso_execve(ejecutable, argv, env):
        capturado.update(argv=argv, env=dict(env))
        raise SystemExit(0)
    monkeypatch.setattr(I.os, "execve", falso_execve)
    with pytest.raises(SystemExit):
        I.ceder_identidad(["importar", "--desde", "x", "y"])
    env = capturado["env"]
    os.close(int(env["BOVEDA_CLAVE_FD"]))
    assert "SOPS_AGE_KEY" not in env and "SOPS_AGE_KEY_FILE" not in env
    assert not any("AGE-SECRET" in v for v in env.values())
