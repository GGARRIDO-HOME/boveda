"""Confirmación por lectura (4eb58b1): descarga perezosa de objetos (N2), orden de lectura de la identidad (N3)
y re-ejecución con -I -B (N4)."""
import os
import subprocess
import sys

import pytest

from banco_repos import fuente, git, identidad_nueva
from boveda import importar as I
from boveda import nuevo as N
from test_importar import _importa, v1, vieja  # noqa: F401


# ── N2: un origen con objetos perezosos o un remoto promisor no se importa; git no descarga nada ──
def test_n2_un_clon_parcial_se_niega(tmp_path, vieja, v1):
    git(v1, "config", "extensions.partialclone", "origin")
    _, pub = identidad_nueva()
    with pytest.raises(I.ErrorImportar, match="clon parcial"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")
    assert not (tmp_path / "d").exists()


def test_n2_un_remoto_promisor_se_niega(tmp_path, vieja, v1):
    git(v1, "config", "remote.origin.promisor", "true")
    _, pub = identidad_nueva()
    with pytest.raises(I.ErrorImportar, match="promisor"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")


def test_n2_un_include_en_la_config_se_niega(tmp_path, vieja, v1):
    with open(v1 / ".git/config", "a") as f:
        f.write('[include]\n\tpath = /etc/algo\n')
    _, pub = identidad_nueva()
    with pytest.raises(I.ErrorImportar, match="incluye"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")


def test_n2_git_del_origen_va_sin_descarga_perezosa_ni_protocolos(monkeypatch, vieja, v1):
    llamadas = []
    real = subprocess.run

    def espia(args, **kw):
        llamadas.append(kw)
        return real(args, **kw)
    monkeypatch.setattr(N.subprocess, "run", espia)
    I._versionados(v1)
    assert llamadas
    for kw in llamadas:
        assert kw["env"].get("GIT_NO_LAZY_FETCH") == "1", kw
        assert kw["env"].get("GIT_ALLOW_PROTOCOL") == "none", kw


# ── N3: el descriptor con la identidad se cierra ANTES de la primera orden git ──
def test_n3_el_descriptor_se_cierra_antes_de_la_primera_orden_git(tmp_path, monkeypatch):
    ident, pub_v = identidad_nueva()
    _, pub = identidad_nueva()
    origen = fuente(tmp_path / "repo-de-datos", pub_v)
    r, w = os.pipe()
    os.write(w, ident.encode())
    os.close(w)
    monkeypatch.setenv("BOVEDA_CLAVE_FD", str(r))
    visto = {}
    real = N.git_origen

    def espia(origen_, *args):
        if "primera" not in visto:
            try:
                os.fstat(r)
                visto["primera"] = "abierto"
            except OSError:
                visto["primera"] = "cerrado"
        return real(origen_, *args)
    monkeypatch.setattr(N, "git_origen", espia)
    I.importar(origen, tmp_path / "d", [pub], diario=tmp_path / "e")
    assert visto["primera"] == "cerrado"


# ── N4: la re-ejecución va con -I -B y con el código de este paquete ──
def test_n4_la_reejecucion_va_con_I_B(monkeypatch, vieja):
    from boveda import importar as I2
    capturado = {}

    def falso_execve(ejecutable, argv, env):
        capturado.update(argv=argv, env=dict(env))
        raise SystemExit(0)
    monkeypatch.setattr(I2.os, "execve", falso_execve)
    with pytest.raises(SystemExit):
        I2.ceder_identidad(["importar", "--desde", "x", "y"])
    os.close(int(capturado["env"]["BOVEDA_CLAVE_FD"]))
    argv = capturado["argv"]
    assert argv[0] == sys.executable
    assert argv[1:3] == ["-I", "-B"]
    assert argv[3] == "-c" and "boveda.cli" in argv[4]
    assert repr(str(I2.pathlib.Path(I2.__file__).resolve().parent.parent)) in argv[4]


def test_n4_la_cli_real_se_ejecuta_con_I_B_y_funciona(tmp_path, vieja, v1):
    """La CLI real (con la identidad en el entorno) termina bien en el proceso re-ejecutado."""
    ident, _ = vieja
    _, pub = identidad_nueva()
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "SOPS_AGE_KEY": ident,
           "BOVEDA_ESTADO": str(tmp_path / "est"), "BOVEDA_DIARIO": str(tmp_path / "est")}
    r = subprocess.run([sys.executable, "-m", "boveda.cli", "importar", "--desde", str(v1),
                        "--destinatarios", pub, str(tmp_path / "dest")], env=env, capture_output=True, text=True,
                       cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr


# ── Ronda: formas que el texto de antes no veía (cabecera en la misma línea, sin «=», mayúsculas, worktree) ──
@pytest.mark.parametrize("texto,motivo", [
    ('[core] [filter "x"]\n\tclean = true\n', "filtros"),
    ('[remote "origin"]\n\tpromisor\n', "clon parcial"),
    ('[remote "origin"]\n\tpromisor = 2\n', "clon parcial"),
    ('[remote "origin"]\n\tpromisor = "true"\n', "clon parcial"),
    ('[remote "origin"]\n\tpartialclonefilter = blob:none\n', "clon parcial"),
    ("[extensions] # comentario\n\tpartialclone = origin\n", "clon parcial"),
    ("[INCLUDE]\n\tpath = /etc/algo\n", "incluye"),
])
def test_formas_de_config_que_el_texto_antiguo_no_veia_se_niegan(tmp_path, vieja, v1, texto, motivo):
    with open(v1 / ".git/config", "a") as f:
        f.write(texto)
    _, pub = identidad_nueva()
    with pytest.raises(I.ErrorImportar, match=motivo):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")


@pytest.mark.parametrize("fichero", ["config.worktree", "commondir"])
def test_worktree_del_origen_se_niega(tmp_path, vieja, v1, fichero):
    (v1 / ".git" / fichero).write_text("../x\n" if fichero == "commondir" else "[core]\n")
    _, pub = identidad_nueva()
    with pytest.raises(I.ErrorImportar, match="worktree"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")

