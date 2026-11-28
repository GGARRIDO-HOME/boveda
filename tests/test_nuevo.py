"""La pieza común para crear un repo de datos nuevo (boveda/nuevo.py)."""
import json
import pathlib
import subprocess

import pytest
import yaml

from banco_repos import descifrar, git, identidad_nueva
from boveda import nuevo as N
from boveda import propio as PR
from boveda.motor import datos as D
from boveda.motor import registro as R


def test_las_rutas_por_defecto_son_las_del_motor():
    for k, v in N.RUTAS_POR_DEFECTO.items():
        assert D.DISPOSICION[k] == v, k


def test_repo_nuevo_es_valido_para_el_motor(tmp_path):
    ident, pub = identidad_nueva()
    diario = tmp_path / "estado"
    repo = tmp_path / "datos"
    N.preparar(repo, [pub])
    N.cifrar_vacios(repo)
    head = N.confirmar(repo, "bóveda: repo de datos nuevo", diario=diario, por="prueba", creacion=True)
    d = D.Datos.desde(repo)                                   # lee la disposición sin más
    assert d.disposicion == D.DISPOSICION
    assert R.validar(yaml.safe_load(d.mapa.read_text())) == []
    assert yaml.safe_load((repo / "boveda.yaml").read_text())["origen"] == "boveda"
    assert N.destinatarios_de(repo / N.RUTAS_POR_DEFECTO["servicios"]) == {pub}
    assert N.destinatarios_de(repo / N.RUTAS_POR_DEFECTO["infra"]) == {pub}
    assert descifrar(repo / N.RUTAS_POR_DEFECTO["servicios"], ident) == b""
    assert descifrar(repo / N.RUTAS_POR_DEFECTO["infra"], ident).strip() == b"{}"
    assert git(repo, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == head
    # Lo que el diario sabe de él: es propio y su HEAD es de la bóveda.
    assert PR.creado(diario, repo) and PR.heads_escritos(diario, repo) == {head}


def test_la_bitacora_del_repo_nuevo_se_hace_con_el_commit_inicial(tmp_path):
    _, pub = identidad_nueva()
    repo = tmp_path / "datos"
    N.preparar(repo, [pub])
    N.cifrar_vacios(repo)
    N.confirmar(repo, "x", diario=tmp_path / "e", por="prueba", creacion=True)
    cfg = subprocess.run(["git", "-C", str(repo), "config", "user.name"], capture_output=True, text=True)
    assert cfg.stdout.strip() == "boveda"


def test_destinatarios_se_validan(tmp_path):
    ident, pub = identidad_nueva()
    assert N.destinatarios_validos([pub, pub, " "]) == [pub]
    with pytest.raises(N.ErrorNuevo, match="SECRETA"):
        N.destinatarios_validos([ident])
    with pytest.raises(N.ErrorNuevo, match="no es una clave pública"):
        N.destinatarios_validos(["age1nadavalido"])
    with pytest.raises(N.ErrorNuevo, match="al menos un"):
        N.destinatarios_validos([])


def test_destino_no_vacio_se_niega(tmp_path):
    _, pub = identidad_nueva()
    (tmp_path / "ocupado").mkdir()
    (tmp_path / "ocupado" / "algo").write_text("x")
    with pytest.raises(N.ErrorNuevo, match="no se pisa"):
        N.preparar(tmp_path / "ocupado", [pub])
    assert (tmp_path / "ocupado" / "algo").read_text() == "x"


def test_destino_vacio_existente_vale(tmp_path):
    _, pub = identidad_nueva()
    (tmp_path / "vacio").mkdir()
    N.preparar(tmp_path / "vacio", [pub])
    assert (tmp_path / "vacio" / ".sops.yaml").exists()


def test_rutas_fuera_de_la_raiz_no_valen(tmp_path):
    _, pub = identidad_nueva()
    with pytest.raises(N.ErrorNuevo):
        N.preparar(tmp_path / "x", [pub], rutas={"mapa": "../fuera.yaml"})
    with pytest.raises(N.ErrorNuevo):
        N.preparar(tmp_path / "y", [pub], rutas={"nueva": "a.yaml"})


def test_el_origen_sale_en_boveda_yaml_y_el_resto_del_bloque(tmp_path):
    _, pub = identidad_nueva()
    N.preparar(tmp_path / "r", [pub], bloque={"topologia": {"nodo_por_defecto": "nodo1"}})
    cfg = yaml.safe_load((tmp_path / "r" / "boveda.yaml").read_text())
    assert cfg == {"origen": "boveda", "topologia": {"nodo_por_defecto": "nodo1"}}
    D.Datos.desde(tmp_path / "r")          # y el motor lo acepta
