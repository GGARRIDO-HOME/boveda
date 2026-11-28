"""`boveda importar`: un commit, claves nuevas que abren, la vieja no, ningún claro en disco."""
import os
import pathlib
import re
import shutil
import subprocess

import pytest
import yaml

from banco_repos import (MAPA_V1, SENTINELA, clave_de_datos, descifrar, fuente, git, identidad_nueva)
from boveda import cli
from boveda import importar as I
from boveda import nuevo as N
from boveda import propio as PR
from boveda.motor import registro as R


@pytest.fixture
def vieja(tmp_path, monkeypatch):
    ident, pub = identidad_nueva()
    monkeypatch.setenv("SOPS_AGE_KEY", ident)
    monkeypatch.delenv("SOPS_AGE_KEY_FILE", raising=False)
    return ident, pub


@pytest.fixture
def v1(tmp_path, vieja):
    ident, pub = vieja
    return fuente(tmp_path / "repo-de-datos", pub, extra={"services/app/.env.template": "APP_TOKEN={}\nOTRA=fija\n"})


def _importa(origen, destino, pub_nueva, diario, **kw):
    return I.importar(origen, destino, [pub_nueva], diario=diario, **kw)


def test_un_solo_commit_y_las_claves_nuevas_abren(tmp_path, vieja, v1):
    ident_vieja, _ = vieja
    ident_nueva, pub_nueva = identidad_nueva()
    dest = tmp_path / "boveda-datos"
    diario = tmp_path / "estado"
    r = _importa(v1, dest, pub_nueva, diario)
    assert git(dest, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    assert r["head"] == git(dest, "rev-parse", "HEAD").stdout.strip()
    for rel in ("vault/sops/services.sops.env", "vault/sops/infrastructure.sops.yaml"):
        # Mismo contenido en claro que el origen, con la identidad NUEVA.
        assert descifrar(dest / rel, ident_nueva) == descifrar(v1 / rel, ident_vieja), rel
        assert N.destinatarios_de(dest / rel) == {pub_nueva}
    assert yaml.safe_load((dest / "boveda.yaml").read_text())["origen"] == "boveda"
    assert R.validar(yaml.safe_load((dest / "ops/vault-mapa.yaml").read_text())) == []
    assert (dest / "services/app/.env.template").read_text() == "APP_TOKEN={}\nOTRA=fija\n"
    assert (dest / "vault/huellas.json").read_text() == (v1 / "vault/huellas.json").read_text()


def test_la_identidad_vieja_no_abre_nada(tmp_path, vieja, v1):
    ident_vieja, _ = vieja
    _, pub_nueva = identidad_nueva()
    dest = tmp_path / "d"
    r = _importa(v1, dest, pub_nueva, tmp_path / "e")
    assert r["vieja_no_abre"] is True
    from banco_repos import sops
    for rel in ("vault/sops/services.sops.env", "vault/sops/infrastructure.sops.yaml"):
        p = sops(dest, ["--decrypt", rel], ident_vieja)
        assert p.returncode != 0
        # El texto de sops cambia con el entorno (en el runner propio lo abrevia): se exige el grupo fallido,
        # y el motivo lo fija la importación con su propio criterio (mensaje_vieja, abajo).
        assert b"Group 0: FAILED" in p.stderr, p.stderr[:300]
    assert re.match(r"no identity matched|identity did not match", r["mensaje_vieja"]), r["mensaje_vieja"]


def test_la_rotacion_cambia_la_clave_de_datos(tmp_path, vieja, v1):
    ident_vieja, _ = vieja
    ident_nueva, pub_nueva = identidad_nueva()
    f_vieja = tmp_path / "vieja.txt"
    f_vieja.write_text(ident_vieja + "\n")
    f_nueva = tmp_path / "nueva.txt"
    f_nueva.write_text(ident_nueva + "\n")
    antes = clave_de_datos(v1 / "vault/sops/services.sops.env", f_vieja)
    dest = tmp_path / "d"
    _importa(v1, dest, pub_nueva, tmp_path / "e")
    despues = clave_de_datos(dest / "vault/sops/services.sops.env", f_nueva)
    assert len(antes) == len(despues) == 32 and antes != despues


def test_ningun_claro_queda_en_disco(tmp_path, vieja, v1):
    _, pub_nueva = identidad_nueva()
    dest = tmp_path / "d"
    _importa(v1, dest, pub_nueva, tmp_path / "e")
    for raiz in (dest, tmp_path / "e"):
        for f in raiz.rglob("*"):
            if f.is_file():
                assert SENTINELA.encode() not in f.read_bytes(), f


def test_destino_no_vacio_se_niega_y_no_se_toca(tmp_path, vieja, v1):
    _, pub_nueva = identidad_nueva()
    dest = tmp_path / "d"
    dest.mkdir()
    (dest / "importante.txt").write_text("no me pises")
    with pytest.raises(N.ErrorNuevo, match="no se pisa"):
        _importa(v1, dest, pub_nueva, tmp_path / "e")
    assert (dest / "importante.txt").read_text() == "no me pises"
    assert sorted(p.name for p in dest.iterdir()) == ["importante.txt"]


def test_la_identidad_vieja_entre_los_destinatarios_se_niega(tmp_path, vieja, v1):
    _, pub_vieja = vieja
    with pytest.raises(I.ErrorImportar, match="entre los destinatarios"):
        _importa(v1, tmp_path / "d", pub_vieja, tmp_path / "e")
    assert not (tmp_path / "d").exists()


def test_sin_identidad_en_el_entorno_no_hace_nada(tmp_path, monkeypatch, v1):
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    monkeypatch.delenv("SOPS_AGE_KEY_FILE", raising=False)
    _, pub = identidad_nueva()
    with pytest.raises(I.ErrorImportar, match="SOPS_AGE_KEY_FILE"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")
    assert not (tmp_path / "d").exists()


def test_identidad_por_argv_se_rechaza_sin_repetirla(tmp_path, vieja, v1, capsys):
    ident_vieja, pub = vieja
    _, pub_nueva = identidad_nueva()
    rc = cli.main(["importar", "--desde", str(v1), "--destinatarios", pub_nueva,
                   "--identidad", ident_vieja, str(tmp_path / "d")])
    salida = capsys.readouterr()
    assert rc == 2
    assert ident_vieja not in salida.out + salida.err
    assert not (tmp_path / "d").exists()


def test_fallo_a_mitad_deja_el_destino_como_estaba(tmp_path, vieja, v1, monkeypatch):
    _, pub_nueva = identidad_nueva()
    from boveda.motor import registro as Rg
    monkeypatch.setattr(Rg, "validar", lambda m: ["forzado por la prueba"])
    with pytest.raises(I.ErrorImportar, match="forzado"):
        _importa(v1, tmp_path / "d", pub_nueva, tmp_path / "e")
    assert not (tmp_path / "d").exists()


def test_el_repo_importado_es_propio_y_su_head_esta_en_el_diario(tmp_path, vieja, v1):
    _, pub_nueva = identidad_nueva()
    dest = tmp_path / "d"
    diario = tmp_path / "e"
    r = _importa(v1, dest, pub_nueva, diario)
    assert PR.es_propio(diario, dest)
    assert PR.heads_escritos(diario, dest) == {r["head"]}


def test_el_origen_no_se_toca(tmp_path, vieja, v1):
    antes = git(v1, "rev-parse", "HEAD").stdout
    _, pub_nueva = identidad_nueva()
    _importa(v1, tmp_path / "d", pub_nueva, tmp_path / "e")
    assert git(v1, "rev-parse", "HEAD").stdout == antes
    assert git(v1, "status", "--porcelain").stdout == ""


def test_el_cli_importa_con_la_identidad_del_entorno(tmp_path, vieja, v1, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_DIARIO", str(tmp_path / "e"))
    _, pub_nueva = identidad_nueva()
    rc = cli.main(["importar", "--desde", str(v1), "--destinatarios", pub_nueva, str(tmp_path / "d")])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "un commit" in out and "no abre nada" in out


# ── Origen: lo que HEAD confirma, sin enlaces, sin cambios y sin git del origen (encargo 8, MEDIA 3-4, ALTA 7) ──
def _confirmar(raiz, mensaje="cambio"):
    git(raiz, "add", "-A")
    git(raiz, "commit", "-q", "-m", mensaje)


def test_enlace_simbolico_confirmado_se_niega_y_no_se_copia_el_secreto(tmp_path, vieja, v1):
    """La plantilla versionada como enlace a un fichero con claves: ni se sigue ni acaba en el commit."""
    secreto = tmp_path / "keys.txt"
    secreto.write_text("AGE-SECRET-KEY-1FALSA-DE-PRUEBA\n")
    (v1 / "services/app/.env.template").unlink()
    os.symlink(secreto, v1 / "services/app/.env.template")
    _confirmar(v1, "plantilla como enlace")
    _, pub = identidad_nueva()
    dest = tmp_path / "d"
    with pytest.raises(I.ErrorImportar, match="enlace simbólico"):
        _importa(v1, dest, pub, tmp_path / "e")
    assert not dest.exists()


def test_directorio_de_servicio_que_es_enlace_se_niega(tmp_path, vieja, v1):
    otro = tmp_path / "otro"
    (otro).mkdir()
    (otro / ".env.template").write_text("X={}\n")
    shutil.rmtree(v1 / "services/app")
    os.symlink(otro, v1 / "services/app")
    _confirmar(v1, "directorio como enlace")
    _, pub = identidad_nueva()
    with pytest.raises(I.ErrorImportar, match="enlace"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")


def test_cambios_sin_confirmar_en_el_origen_no_entran(tmp_path, vieja, v1):
    """El importador copia lo confirmado en HEAD: un registro editado y sin commit NO entra (no se lee el disco)."""
    original = (v1 / "ops/vault-mapa.yaml").read_text()
    with (v1 / "ops/vault-mapa.yaml").open("a", encoding="utf-8") as f:
        f.write("# cambio sin confirmar\n")
    _, pub = identidad_nueva()
    dest = tmp_path / "d"
    _importa(v1, dest, pub, tmp_path / "e")
    assert (dest / "ops/vault-mapa.yaml").read_text().endswith(original)
    assert "sin confirmar" not in (dest / "ops/vault-mapa.yaml").read_text()


def test_origen_sin_git_se_niega(tmp_path, vieja, v1):
    shutil.rmtree(v1 / ".git")
    _, pub = identidad_nueva()
    with pytest.raises(I.ErrorImportar, match="no es un repo git"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")


@pytest.mark.parametrize("contenido", ["{no es json", '{"version": 1}', '{"version": 2, "pimienta": "zz", '
                                       '"agujas": [], "secretos": {}}'])
def test_huellas_que_no_son_huellas_se_niegan(tmp_path, vieja, v1, contenido):
    (v1 / "vault/huellas.json").write_text(contenido + "\n", encoding="utf-8")
    _confirmar(v1, "huellas malas")
    _, pub = identidad_nueva()
    with pytest.raises(I.ErrorImportar, match="huellas"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")


def test_fallo_de_sops_que_no_es_de_identidad_no_da_la_vieja_por_buena(tmp_path, vieja, v1, monkeypatch):
    _, pub = identidad_nueva()
    real = N._sops

    def sops_roto(destino, args, env=None, pass_fds=()):
        if "--decrypt" in args:
            return subprocess.CompletedProcess(args, 1, "", "error de disco simulado")
        return real(destino, args, env=env, pass_fds=pass_fds)
    monkeypatch.setattr(N, "_sops", sops_roto)
    with pytest.raises(I.ErrorImportar, match="por otra causa"):
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")


def test_la_identidad_vieja_sale_del_entorno_del_proceso(vieja):
    I._identidad_vieja()
    assert "SOPS_AGE_KEY" not in os.environ and "SOPS_AGE_KEY_FILE" not in os.environ


def test_git_del_origen_va_con_entorno_en_lista_blanca_y_desarmado(monkeypatch, vieja, v1):
    llamadas = []
    real = subprocess.run

    def espia(args, **kw):
        llamadas.append((list(args), kw))
        return real(args, **kw)
    monkeypatch.setattr(N.subprocess, "run", espia)
    I._versionados(v1)
    assert llamadas
    for args, kw in llamadas:
        assert "env" in kw, args                       # nunca el entorno heredado del proceso
        assert not [k for k in kw["env"] if k.startswith("SOPS_")], args
        assert "core.fsmonitor=false" in args and "core.hooksPath=" + os.devnull in args, args


def test_fsmonitor_del_origen_no_ejecuta_nada(tmp_path, vieja, v1):
    """Un `core.fsmonitor` en el .git del origen ejecutaría un comando con el entorno del proceso."""
    marca, gancho = tmp_path / "marca", tmp_path / "gancho.sh"
    gancho.write_text(f"#!/bin/sh\nprintf '%s' \"$SOPS_AGE_KEY\" > {marca}\nprintf ''\n", encoding="utf-8")
    gancho.chmod(0o755)
    git(v1, "config", "core.fsmonitor", str(gancho))
    _, pub = identidad_nueva()
    try:
        _importa(v1, tmp_path / "d", pub, tmp_path / "e")
    except I.ErrorImportar:
        pass
    assert not marca.exists()
