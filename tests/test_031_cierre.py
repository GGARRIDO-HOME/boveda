"""Cierre de la 0.3.1 (revisión de la 0.3.1, ronda 4):

- M3: la regla de la versión mínima no se salta con una errata (tests/regla_version_minima.py).
- M2: `rotar-firma`, `huellas regenerar` y `kit --salida` se niegan si no los lanza el dueño del estado.
- M1: `huellas regenerar` no confirma un HEAD que la bóveda no escribió, no ejecuta hooks, no usa la configuración
  global ni la del sistema, y no pisa a otro escritor (el cerrojo del motor).
- La salida de `rotar-firma` trae la huella de la clave nueva (ROTACION §2.2, paso 4 la compara).

Las pruebas de B2 (`--retirar-clave-ssh`, `--reemplazar-firmante`) están en test_031_nodo_rotacion.py.
Valores de juguete. Ninguna máquina real.
"""
import fcntl
import os
import pathlib
import shutil
import subprocess

import pytest

import regla_version_minima as RVM
from test_031_consola import (base, cfg, salida, _claves, _con_datos, _git, _hijo_de_prueba,  # noqa: F401
                              _repo_de_datos)
from boveda import nodos_config as N
from boveda import nuevo
from boveda import pasos_recuperacion as PR
from boveda.config import ErrorConfig

SSH_KEYGEN = shutil.which("ssh-keygen")
needs_ssh = pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")


def _arbol(tmp_path, *, version="0.3.1", minima="v0.3.1", changelog=None):
    r = tmp_path / "arbol"
    (r / "empaquetado").mkdir(parents=True)
    (r / "pyproject.toml").write_text(f'[project]\nname = "boveda"\nversion = "{version}"\n')
    if minima is not None:
        (r / "empaquetado" / "version-minima").write_text(minima + "\n")
    (r / "CHANGELOG.md").write_text(changelog if changelog is not None else f"# Cambios\n\n## {version}\nSeguridad: no\n")
    return r


# ── M3: la regla no se salta con una errata ───────────────────────────────────────────────────────────

ERRATAS = [
    "- Seguridad: sí",           # en viñeta
    "* Seguridad: no",           # en viñeta, con el otro valor
    "**Seguridad: sí**",         # en negrita
    "- **Seguridad:** sí",       # la negrita partida
    "Seguridad: si",             # sin tilde
    "Seguridad: SÍ",             # en mayúsculas
    "seguridad: sí",             # en minúsculas
    "Seguridad sí",              # sin dos puntos
    "Seguridad: parcial",        # otro valor
    "Seguridad: sí ",            # con un espacio al final
    " Seguridad: sí",            # con sangría
]


@pytest.mark.parametrize("errata", ERRATAS)
def test_una_errata_en_la_linea_de_seguridad_no_cumple(tmp_path, errata):
    # Una línea que empieza por «Seguridad» (con lo que sea delante) se mira como línea de seguridad: no exacta, no cumple.
    r = _arbol(tmp_path, changelog=f"# Cambios\n\n## 0.3.1\n{errata}\n- algo\n")
    problemas = RVM.problemas(r)
    assert any(f"CHANGELOG.md, línea 4: «{errata.strip()}»" in p for p in problemas), problemas


def test_un_titulo_con_seguridad_no_da_la_marca_y_la_version_no_cumple(tmp_path):
    r = _arbol(tmp_path, changelog="# Cambios\n\n## 0.3.1\n### Seguridad: sí\n- algo\n")
    assert RVM.problemas(r) == ["0.3.1 es posterior a la 0.3.0 y no lleva «Seguridad: sí» ni «Seguridad: no»"]


def test_la_linea_exacta_con_una_errata_en_otra_linea_de_la_seccion_no_cumple(tmp_path):
    r = _arbol(tmp_path, changelog="# Cambios\n\n## 0.3.1\nSeguridad: no\n- Seguridad: sí\n")
    assert any("CHANGELOG.md, línea 5" in p for p in RVM.problemas(r))


def test_una_errata_en_una_version_anterior_tambien_cuenta(tmp_path):
    # «Cualquier línea que empiece por Seguridad»: no solo la de las versiones nuevas.
    r = _arbol(tmp_path, changelog="# Cambios\n\n## 0.3.1\nSeguridad: no\n\n## 0.2.1\n- Seguridad: sí\n")
    assert any("CHANGELOG.md, línea 7" in p for p in RVM.problemas(r))


def test_una_version_posterior_a_la_0_3_0_sin_linea_no_cumple(tmp_path):
    r = _arbol(tmp_path, changelog="# Cambios\n\n## 0.3.1\n- algo\n")
    assert RVM.problemas(r) == ["0.3.1 es posterior a la 0.3.0 y no lleva «Seguridad: sí» ni «Seguridad: no»"]


def test_una_seccion_posterior_a_la_version_sin_linea_tampoco_cumple(tmp_path):
    r = _arbol(tmp_path, changelog="# Cambios\n\n## 0.3.1\nSeguridad: no\n\n## 0.3.2\n- nada\n")
    assert RVM.problemas(r) == ["0.3.2 es posterior a la 0.3.0 y no lleva «Seguridad: sí» ni «Seguridad: no»"]


def test_la_0_3_0_sin_linea_no_obliga(tmp_path):
    r = _arbol(tmp_path, version="0.3.0", minima="v0.3.0", changelog="# Cambios\n\n## 0.3.0\n- algo\n")
    assert RVM.problemas(r) == []


def test_con_seguridad_si_y_la_minima_en_0_3_0_no_cumple(tmp_path):
    # La comprobación pedida: la mínima se queda en v0.3.0 y la 0.3.1 dice «Seguridad: sí».
    r = _arbol(tmp_path, version="0.3.1", minima="v0.3.0", changelog="# Cambios\n\n## 0.3.1\nSeguridad: sí\n")
    assert RVM.problemas(r) == ["0.3.1 arregla algo de seguridad (Seguridad: sí) y la mínima es v0.3.0: tiene que ser v0.3.1"]


def test_con_seguridad_si_y_la_minima_propia_cumple(tmp_path):
    r = _arbol(tmp_path, version="0.3.1", minima="v0.3.1", changelog="# Cambios\n\n## 0.3.1\nSeguridad: sí\n")
    assert RVM.problemas(r) == []


def test_dos_marcas_exactas_en_la_seccion_no_cumplen(tmp_path):
    r = _arbol(tmp_path, changelog="# Cambios\n\n## 0.3.1\nSeguridad: sí\nSeguridad: no\n")
    assert any("líneas «Seguridad:»" in p for p in RVM.problemas(r))


# ── M2: el dueño del estado ───────────────────────────────────────────────────────────────────────────

def _otro_usuario(monkeypatch, estado):
    """Hace que el euid sea otro que el dueño de `estado` (como si la orden la lanzara root u otro uid)."""
    monkeypatch.setattr(os, "geteuid", lambda: os.stat(estado).st_uid + 1)


def test_rotar_firma_se_niega_si_no_es_el_dueno_y_no_escribe(tmp_path, monkeypatch, capsys):
    estado = tmp_path / "estado"
    estado.mkdir()
    monkeypatch.setenv("BOVEDA_ESTADO", str(estado))
    _otro_usuario(monkeypatch, estado)
    rc = N.main(["rotar-firma", "--destinatario", "age1prueba"])
    assert rc == 1
    assert "runuser -u " in capsys.readouterr().err
    assert not any(estado.iterdir())


def test_kit_y_huellas_se_niegan_como_otro_usuario(cfg, base, salida, monkeypatch):
    repo = _repo_de_datos(base, propio_=True)
    cfg = _con_datos(cfg, repo)
    antes = (repo / "vault" / "huellas.json").read_bytes()
    _otro_usuario(monkeypatch, cfg.estado)
    with pytest.raises(ErrorConfig, match="runuser -u "):
        PR.kit_consola(cfg, _claves(base), salida)
    with pytest.raises(ErrorConfig, match="runuser -u "):
        PR.regenerar_huellas_consola(cfg, _claves(base))
    assert not any(salida.iterdir())
    assert (repo / "vault" / "huellas.json").read_bytes() == antes


def test_kit_y_huellas_no_piden_la_frase_si_no_son_el_dueno(cfg, base, salida, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_ESTADO", str(cfg.estado))
    monkeypatch.setenv("BOVEDA_IDENTIDAD", str(cfg.identidad))
    _otro_usuario(monkeypatch, cfg.estado)
    monkeypatch.setattr(PR, "identidad_de_consola", lambda c: pytest.fail("pidió la identidad antes de la guarda"))
    assert PR.main(["kit", "--salida", str(salida)]) == 1
    assert PR.main(["huellas", "regenerar"]) == 1
    assert capsys.readouterr().err.count("runuser -u ") == 2


# ── M1: huellas regenerar ─────────────────────────────────────────────────────────────────────────────

def _no_debe_regenerar(monkeypatch):
    monkeypatch.setattr(PR, "_regenerar_huellas", lambda c, k: pytest.fail("regeneró con un repo que no debía"))


def test_un_head_que_la_boveda_no_escribio_se_niega(cfg, base, monkeypatch):
    repo = _repo_de_datos(base, propio_=True)
    (repo / "ajeno.txt").write_text("commit de otro\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=ajeno", "-c", "user.email=ajeno@ejemplo.invalido", "commit", "-q", "-m", "ajeno")
    antes = _git(repo, "rev-parse", "HEAD").stdout
    cfg = _con_datos(cfg, repo)
    _no_debe_regenerar(monkeypatch)
    with pytest.raises(PR.ErrorRecuperacion, match="no lo escribió la bóveda"):
        PR.regenerar_huellas_consola(cfg, _claves(base))
    assert _git(repo, "rev-parse", "HEAD").stdout == antes


def test_una_marca_de_boveda_yaml_sin_registro_no_basta(cfg, base, monkeypatch):
    repo = _repo_de_datos(base, propio_=False)
    (repo / "boveda.yaml").write_text("origen: boveda\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=ajeno", "-c", "user.email=ajeno@ejemplo.invalido", "commit", "-q", "-m", "marca")
    cfg = _con_datos(cfg, repo)
    _no_debe_regenerar(monkeypatch)
    with pytest.raises(PR.ErrorRecuperacion, match="no es propio"):
        PR.regenerar_huellas_consola(cfg, _claves(base))


def test_los_hooks_del_repo_no_se_ejecutan_al_confirmar(cfg, base, monkeypatch, tmp_path):
    repo = _repo_de_datos(base, propio_=True)
    marca = tmp_path / "ejecutado"
    # Un hook que, si corre, deja rastro y ABORTA el commit. Uno en .git/hooks y otro en un core.hooksPath del repo.
    for dir_hooks in (repo / ".git" / "hooks", repo / "hooks-del-repo"):
        dir_hooks.mkdir(parents=True, exist_ok=True)
        for nombre in ("pre-commit", "commit-msg", "post-commit"):
            h = dir_hooks / nombre
            h.write_text(f"#!/bin/sh\necho {nombre} >> '{marca}'\nexit 1\n")
            h.chmod(0o755)
    _git(repo, "config", "core.hooksPath", str(repo / "hooks-del-repo"))
    _hijo_de_prueba(monkeypatch, {"agujas": {"x": 1}, "version": 2})
    cfg = _con_datos(cfg, repo)
    texto = PR.regenerar_huellas_consola(cfg, _claves(base))
    assert "commit" in texto
    assert not marca.exists()


def test_el_git_desarmado_no_lee_la_configuracion_global(tmp_path, monkeypatch):
    home = tmp_path / "casa"
    home.mkdir()
    (home / ".gitconfig").write_text("[marca]\n\tvalor = global\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    salida = nuevo.git_desarmado(repo, "config", "--list").stdout
    assert "marca.valor" not in salida
    assert "core.hookspath=/dev/null" in salida.lower()


def test_dos_escritores_no_se_pisan(cfg, base, monkeypatch):
    repo = _repo_de_datos(base, propio_=True)
    cfg = _con_datos(cfg, repo)
    _no_debe_regenerar(monkeypatch)
    ruta = pathlib.Path(cfg.cerrojo)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tenedor = os.open(ruta, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(tenedor, fcntl.LOCK_EX)
        os.pwrite(tenedor, b"la web, desde 12:00:00 (pid 1)", 0)
        with pytest.raises(PR.ErrorRecuperacion, match="ocupada por: la web"):
            PR.regenerar_huellas_consola(cfg, _claves(base))
        assert os.pread(tenedor, 200, 0) == b"la web, desde 12:00:00 (pid 1)"   # no se le borra el marcado
    finally:
        fcntl.flock(tenedor, fcntl.LOCK_UN)
        os.close(tenedor)
    # Y con el cerrojo libre sí se regenera, y al acabar lo suelta.
    _hijo_de_prueba(monkeypatch, {"agujas": {"x": 1}, "version": 3})
    assert "commit" in PR.regenerar_huellas_consola(cfg, _claves(base))
    otro = os.open(ruta, os.O_RDWR)
    try:
        fcntl.flock(otro, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(otro)


# ── huella de la clave nueva (rotar-firma) ────────────────────────────────────────────────────────────

@needs_ssh
def test_rotar_firma_imprime_la_huella_de_la_clave_nueva(tmp_path, monkeypatch, capsys):
    estado = tmp_path / "estado"
    estado.mkdir()
    monkeypatch.setenv("BOVEDA_ESTADO", str(estado))
    clave = tmp_path / "nueva"
    subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "prueba", "-f", str(clave)], check=True)
    publica = (tmp_path / "nueva.pub").read_text().strip()
    monkeypatch.setattr(N, "rotar_clave_firma", lambda est, dest, **k: publica)   # sin tocar el tmpfs real
    monkeypatch.setattr(N, "claves_de_la_instalacion", lambda datos: frozenset({"age1prueba"}))
    assert N.main(["rotar-firma", "--datos", str(tmp_path), "--destinatario", "age1prueba"]) == 0
    huella = subprocess.run([SSH_KEYGEN, "-lf", str(tmp_path / "nueva.pub")], capture_output=True, text=True,
                            check=True).stdout.split()[1]
    assert N.huella_de_publica(publica) == huella
    assert f"huella de la clave nueva: {huella}" in capsys.readouterr().out
