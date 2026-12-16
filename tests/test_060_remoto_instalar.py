"""0.6.0: en el asistente de instalación, «Ya tengo un repo de datos en otro sitio» se hace desde la web (antes, un
guion de consola solo para GitHub). Con un remoto en carpeta: sin red."""
import subprocess

from boveda import instalacion as INS
from boveda import nuevo as N
from boveda import remoto as REM
from test_instalacion_pasos import (FRASE, LOGIN, _con_identidad, app, ayudante, base, cfg, paso)  # noqa: F401
from banco_repos import identidad_nueva


def _publicado(tmp_path, publicas, nombre="remoto.git"):
    """Un repo de datos de otra instalación, ya subido a su copia remota (una carpeta «bare»)."""
    origen = tmp_path / "otra-instalacion"
    N.preparar(origen, publicas)
    N.cifrar_vacios(origen)
    diario = tmp_path / "diario-otra"
    diario.mkdir()
    N.confirmar(origen, "datos de otra instalación", diario=diario, por="otra", creacion=True)
    remoto = tmp_path / nombre
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remoto)], check=True)
    subprocess.run(["git", "-C", str(origen), "push", "-q", str(remoto), "HEAD:main"], check=True)
    return origen, remoto


def test_traer_el_repo_desde_su_copia_remota_deja_el_paso_hecho(app, ayudante, cfg, tmp_path):
    c = _con_identidad(app, ayudante)
    pub = INS.leer_claves(cfg)
    _, remoto = _publicado(tmp_path, [pub["humana"]])
    r = paso(c, "datos", modo="remoto-ver", url=str(remoto))
    assert "Traer el repo" in r.get_data(as_text=True)
    r = paso(c, "datos", modo="remoto-clonar", url=str(remoto))
    assert r.status_code == 200, r.get_data(as_text=True)[-600:]
    assert INS._comprobar_datos(INS.Ctx(cfg, LOGIN))
    assert REM.url_actual(cfg, cfg.datos) == str(remoto), "la copia remota queda elegida"


def test_un_repo_que_la_identidad_no_abre_enseña_como_dar_acceso_y_luego_lo_trae_solo(app, ayudante, cfg, tmp_path):
    c = _con_identidad(app, ayudante)
    _, otra_publica = identidad_nueva()
    origen, remoto = _publicado(tmp_path, [otra_publica])
    r = paso(c, "datos", modo="remoto-clonar", url=str(remoto))
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "sops updatekeys" in html and INS.leer_claves(cfg)["humana"] in html
    assert "runuser" not in html, "ya no se manda a la consola"
    # Quien tiene acceso vuelve a cifrar para la identidad nueva y lo sube; «Comprobar acceso» lo trae solo.
    pub = INS.leer_claves(cfg)
    nuevo = tmp_path / "rehecho"
    N.preparar(nuevo, [otra_publica, pub["humana"]])
    N.cifrar_vacios(nuevo)
    for f in (N.RUTAS_POR_DEFECTO["servicios"], N.RUTAS_POR_DEFECTO["infra"], ".sops.yaml"):
        (origen / f).write_bytes((nuevo / f).read_bytes())
    subprocess.run(["git", "-C", str(origen), "-c", "user.name=o", "-c", "user.email=o@e", "commit", "-qam", "acceso"],
                   check=True)
    subprocess.run(["git", "-C", str(origen), "push", "-q", str(remoto), "HEAD:main"], check=True)
    r = paso(c, "datos", modo="conectar")
    assert r.status_code == 200, r.get_data(as_text=True)[-600:]
    assert INS._comprobar_datos(INS.Ctx(cfg, LOGIN))


def test_direccion_https_no_se_acepta_en_el_asistente(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    r = paso(c, "datos", modo="remoto-ver", url="https://github.com/c/r.git")
    assert r.status_code == 400 and "SSH" in r.get_data(as_text=True)
    assert not cfg.datos.exists() or not any(cfg.datos.iterdir())
