"""0.6.0: el repositorio remoto del repo de datos, gestionado desde la bóveda (boveda/remoto.py y «Repositorio»).

Con git de verdad y remotos en carpetas (repos «bare»): lo de SSH se prueba en su forma (la orden de ssh, la clave
del servidor fijada) sin red."""
import os
import pathlib
import subprocess

import pytest

from boveda import remoto as REM
from boveda.app import create_app
from conftest import Navegador, hacer_config


def git(raiz, *args, check=True):
    return subprocess.run(["git", "-C", str(raiz), "-c", "user.name=p", "-c", "user.email=p@e", "-c",
                           "commit.gpgsign=false", *args], capture_output=True, text=True, check=check)


def repo(ruta: pathlib.Path) -> pathlib.Path:
    ruta.mkdir(parents=True)
    git(ruta, "init", "-q", "-b", "main")
    (ruta / "a.txt").write_text("uno\n")
    git(ruta, "add", "a.txt")
    git(ruta, "commit", "-q", "-m", "primero")
    return ruta


def bare(ruta: pathlib.Path) -> pathlib.Path:
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(ruta)], check=True)
    return ruta


def commit(raiz, nombre, texto):
    (raiz / nombre).write_text(texto)
    git(raiz, "add", nombre)
    git(raiz, "commit", "-q", "-m", f"cambia {nombre}")


class Cfg:
    def __init__(self, estado):
        self.estado = estado


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "estado").mkdir()
    return Cfg(tmp_path / "estado")


# ── la dirección ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto,tipo,host,puerto", [
    ("git@github.com:cuenta/datos.git", "ssh", "github.com", 22),
    ("git@gitlab.example.org:grupo/sub/datos.git", "ssh", "gitlab.example.org", 22),
    ("ssh://git@codeberg.org/cuenta/datos.git", "ssh", "codeberg.org", 22),
    ("ssh://git@mi-servidor.net:2222/srv/git/datos.git", "ssh", "mi-servidor.net", 2222),
    ("/mnt/disco/boveda-datos.git", "local", "", 22),
])
def test_direcciones_validas(texto, tipo, host, puerto):
    u = REM.analizar(texto)
    assert (u.tipo, u.host, u.puerto) == (tipo, host, puerto)


@pytest.mark.parametrize("texto", [
    "https://github.com/cuenta/datos.git",          # pediría guardar un token
    "ext::sh -c touch% /tmp/x",                       # git ejecutaría una orden
    "file:///etc", "-oProxyCommand=touch /tmp/x", "git@-oProxyCommand=x:r",
    "git@servidor:../../etc", "/srv/../etc", "git@servidor:a//b", "", "relativa/datos",
    "ssh://git@servidor:99999/r",
])
def test_direcciones_que_no_se_admiten(texto):
    with pytest.raises(REM.ErrorRemoto):
        REM.analizar(texto)


def test_https_dice_que_use_ssh():
    with pytest.raises(REM.ErrorRemoto, match="SSH"):
        REM.analizar("https://gitlab.com/cuenta/datos.git")


# ── la clave y ssh ──────────────────────────────────────────────────────────────────────────────────────────

def test_sin_clave_propia_usa_el_ssh_del_sistema(cfg):
    assert "GIT_SSH_COMMAND" not in REM._entorno(cfg)


def test_con_clave_propia_no_usa_nada_del_sistema(cfg):
    pub = REM.asegurar_clave(cfg)
    assert pub.startswith("ssh-ed25519 ")
    assert oct(REM.ruta_clave(cfg).stat().st_mode & 0o777) == "0o600"
    assert oct((cfg.estado / REM.DIR).stat().st_mode & 0o777) == "0o700"
    ssh = REM._entorno(cfg)["GIT_SSH_COMMAND"]
    for trozo in ("-F /dev/null", "IdentitiesOnly=yes", "IdentityAgent=none", "StrictHostKeyChecking=yes",
                  "GlobalKnownHostsFile=/dev/null", f"UserKnownHostsFile={REM.ruta_conocidos(cfg)}",
                  f"-i {REM.ruta_clave(cfg)}"):
        assert trozo in ssh


def test_la_clave_no_se_cambia_una_vez_creada(cfg):
    assert REM.asegurar_clave(cfg) == REM.asegurar_clave(cfg)


LINEA_A = "servidor.ejemplo ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"


def _claves_falsas(huella, publicada=None, linea=LINEA_A):
    return lambda url: [{"tipo": "ssh-ed25519", "huella": huella, "linea": linea, "publicada": publicada}]


def test_solo_se_fija_la_clave_confirmada_y_vuelta_a_leer(cfg, monkeypatch):
    url = REM.analizar("git@servidor.ejemplo:c/r.git")
    h = "SHA256:" + "A" * 43
    monkeypatch.setattr(REM, "escanear", _claves_falsas(h))
    REM.fijar_servidor(cfg, url, h)
    assert REM.ruta_conocidos(cfg).read_text() == LINEA_A + "\n"
    assert oct(REM.ruta_conocidos(cfg).stat().st_mode & 0o777) == "0o600"


def test_si_el_servidor_cambia_de_clave_entre_ver_y_confirmar_no_se_fija(cfg, monkeypatch):
    url = REM.analizar("git@servidor.ejemplo:c/r.git")
    monkeypatch.setattr(REM, "escanear", _claves_falsas("SHA256:" + "B" * 43))
    with pytest.raises(REM.ErrorRemoto, match="ya no enseña"):
        REM.fijar_servidor(cfg, url, "SHA256:" + "A" * 43)
    assert not REM.ruta_conocidos(cfg).exists()


def test_una_clave_distinta_de_la_publicada_no_se_acepta(cfg, monkeypatch):
    url = REM.analizar("git@github.com:c/r.git")
    h = "SHA256:" + "C" * 43
    monkeypatch.setattr(REM, "escanear", _claves_falsas(h, publicada=False, linea="github.com ssh-ed25519 AAAA"))
    with pytest.raises(REM.ErrorRemoto, match="no es ninguna"):
        REM.fijar_servidor(cfg, url, h)


def test_fijar_otra_vez_sustituye_la_del_mismo_servidor_y_deja_las_demas(cfg, monkeypatch):
    REM.ruta_conocidos(cfg).parent.mkdir(parents=True)
    REM.ruta_conocidos(cfg).write_text("otro.ejemplo ssh-ed25519 AAAAotra\nservidor.ejemplo ssh-ed25519 AAAAvieja\n")
    h = "SHA256:" + "A" * 43
    monkeypatch.setattr(REM, "escanear", _claves_falsas(h))
    REM.fijar_servidor(cfg, REM.analizar("git@servidor.ejemplo:c/r.git"), h)
    assert REM.ruta_conocidos(cfg).read_text().splitlines() == ["otro.ejemplo ssh-ed25519 AAAAotra", LINEA_A]


def test_escanear_solo_admite_lineas_del_servidor_pedido(monkeypatch):
    real = subprocess.run

    def falso(args, **kw):
        if args[0] == "ssh-keyscan":
            otra = LINEA_A.replace("servidor.ejemplo", "otro.host", 1)
            return subprocess.CompletedProcess(args, 0, "# comentario\n" + otra + "\n" + LINEA_A + "\n", "")
        return real(args, **kw)
    monkeypatch.setattr(REM.subprocess, "run", falso)
    claves = REM.escanear(REM.analizar("git@servidor.ejemplo:c/r.git"))
    assert [c["linea"] for c in claves] == [LINEA_A]
    assert claves[0]["huella"] == "SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU"
    assert claves[0]["publicada"] is None


# ── conectar, subir y traer (remotos en carpetas) ───────────────────────────────────────────────────────────

def test_conectar_subir_y_traer_de_punta_a_punta(cfg, tmp_path):
    datos, remoto = repo(tmp_path / "datos"), bare(tmp_path / "remoto.git")
    r = REM.conectar(cfg, datos, str(remoto))
    assert r.ok and r.datos["vacio"], r.texto
    assert REM.subir(cfg, datos).ok
    assert git(remoto, "log", "--oneline").stdout.count("\n") == 1

    otra = tmp_path / "otra"
    subprocess.run(["git", "clone", "-q", str(remoto), str(otra)], check=True)
    commit(otra, "b.txt", "dos\n")
    git(otra, "push", "-q", "origin", "main")

    commit(datos, "c.txt", "tres\n")
    r = REM.subir(cfg, datos)
    assert not r.ok and "Traer" in r.texto
    r = REM.traer(cfg, datos)
    assert not r.ok and "separado" in r.texto, "dos copias separadas no se mezclan solas"


def test_traer_avanza_aunque_haya_cambios_sin_guardar_en_otros_ficheros(cfg, tmp_path):
    datos, remoto = repo(tmp_path / "datos"), bare(tmp_path / "remoto.git")
    assert REM.conectar(cfg, datos, str(remoto)).ok and REM.subir(cfg, datos).ok
    otra = tmp_path / "otra"
    subprocess.run(["git", "clone", "-q", str(remoto), str(otra)], check=True)
    commit(otra, "b.txt", "dos\n")
    git(otra, "push", "-q", "origin", "main")
    (datos / "a.txt").write_text("sin guardar\n")
    r = REM.traer(cfg, datos)
    assert r.ok and r.datos["traidos"] == 1, r.texto
    assert (datos / "b.txt").exists() and (datos / "a.txt").read_text() == "sin guardar\n"
    assert REM.traer(cfg, datos).texto.startswith("Ya estaba al día")
    assert REM.estado(cfg, datos)["cuentas"] == (0, 0)


def test_traer_no_pisa_cambios_sin_guardar_del_mismo_fichero(cfg, tmp_path):
    datos, remoto = repo(tmp_path / "datos"), bare(tmp_path / "remoto.git")
    assert REM.conectar(cfg, datos, str(remoto)).ok and REM.subir(cfg, datos).ok
    otra = tmp_path / "otra"
    subprocess.run(["git", "clone", "-q", str(remoto), str(otra)], check=True)
    commit(otra, "a.txt", "del remoto\n")
    git(otra, "push", "-q", "origin", "main")
    (datos / "a.txt").write_text("sin guardar\n")
    assert not REM.traer(cfg, datos).ok
    assert (datos / "a.txt").read_text() == "sin guardar\n"


def test_remoto_vacio_no_es_un_fallo_al_traer(cfg, tmp_path):
    datos, remoto = repo(tmp_path / "datos"), bare(tmp_path / "remoto.git")
    assert REM.conectar(cfg, datos, str(remoto)).ok
    r = REM.traer(cfg, datos)
    assert r.ok and "vacío" in r.texto


def test_sin_remoto_subir_y_traer_lo_dicen(cfg, tmp_path):
    datos = repo(tmp_path / "datos")
    assert "Repositorio" in REM.subir(cfg, datos).texto
    assert "Repositorio" in REM.traer(cfg, datos).texto


def test_una_carpeta_que_no_es_repo_no_se_conecta(cfg, tmp_path):
    datos = repo(tmp_path / "datos")
    (tmp_path / "vacia").mkdir()
    r = REM.conectar(cfg, datos, str(tmp_path / "vacia"))
    assert not r.ok and "git init --bare" in r.texto
    assert REM.url_actual(cfg, datos) is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root escribe aunque no tenga permiso")
def test_una_carpeta_donde_no_se_puede_escribir_no_se_conecta(cfg, tmp_path):
    """0.7.0 (ensayo real): con ProtectSystem=strict la carpeta existía y se leía, «Conectar» decía que sí y «Subir»
    fallaba con «unable to create temporary object directory». Ahora se prueba a escribir antes de guardar el remoto."""
    datos, remoto = repo(tmp_path / "datos"), bare(tmp_path / "remoto.git")
    (remoto / "objects").chmod(0o555)
    try:
        r = REM.conectar(cfg, datos, str(remoto))
    finally:
        (remoto / "objects").chmod(0o755)
    assert not r.ok and "no puede escribir" in r.texto and "chown" in r.texto
    assert REM.url_actual(cfg, datos) is None
    assert not list((remoto / "objects").glob(".boveda-prueba-*")), "la prueba de escritura no deja restos"


def test_una_carpeta_de_solo_lectura_del_sistema_explica_readwritepaths(cfg, tmp_path, monkeypatch):
    import errno
    import tempfile
    datos, remoto = repo(tmp_path / "datos"), bare(tmp_path / "remoto.git")

    def solo_lectura(*a, **k):
        raise OSError(errno.EROFS, "Read-only file system")
    monkeypatch.setattr(tempfile, "mkstemp", solo_lectura)
    r = REM.conectar(cfg, datos, str(remoto))
    assert not r.ok and f"ReadWritePaths={remoto}" in r.texto


def test_cambiar_y_quitar_el_remoto(cfg, tmp_path):
    datos = repo(tmp_path / "datos")
    a, b = bare(tmp_path / "a.git"), bare(tmp_path / "b.git")
    assert REM.conectar(cfg, datos, str(a)).ok
    assert REM.conectar(cfg, datos, str(b)).ok
    assert REM.url_actual(cfg, datos) == str(b)
    assert REM.quitar(cfg, datos).ok and REM.url_actual(cfg, datos) is None
    assert (datos / "a.txt").exists(), "quitar no borra nada"


def test_los_hooks_del_repo_no_se_ejecutan_si_no_son_los_vigilados(cfg, tmp_path):
    datos, remoto = repo(tmp_path / "datos"), bare(tmp_path / "remoto.git")
    marca = tmp_path / "ejecutado"
    gancho = datos / ".git" / "hooks" / "pre-push"
    gancho.write_text(f"#!/bin/sh\ntouch {marca}\n")
    gancho.chmod(0o755)
    assert REM.conectar(cfg, datos, str(remoto)).ok and REM.subir(cfg, datos).ok
    assert not marca.exists()


def test_clonar_trae_un_repo_a_una_carpeta_vacia_y_no_pisa_una_llena(cfg, tmp_path):
    origen, remoto = repo(tmp_path / "origen"), bare(tmp_path / "remoto.git")
    git(origen, "push", "-q", str(remoto), "main")
    destino = tmp_path / "datos"
    destino.mkdir()
    r = REM.clonar(cfg, destino, str(remoto))
    assert r.ok, r.texto
    assert (destino / "a.txt").read_text() == "uno\n" and REM.url_actual(cfg, destino) == str(remoto)
    r = REM.clonar(cfg, destino, str(remoto))
    assert not r.ok and "no está vacía" in r.texto
    assert (destino / "a.txt").read_text() == "uno\n", "una carpeta llena no se toca"


def test_clonar_que_falla_deja_la_carpeta_vacia(cfg, tmp_path):
    destino = tmp_path / "datos"
    destino.mkdir()
    (tmp_path / "no-es-repo").mkdir()
    assert not REM.clonar(cfg, destino, str(tmp_path / "no-es-repo")).ok
    assert list(destino.iterdir()) == []


# ── la página ───────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def web(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    datos = repo(tmp_path / "datos-web")
    app = create_app(hacer_config(estado, datos=datos), motor=doble, reloj=reloj)
    n = Navegador(app)
    n.get("/salud")
    return n, datos, tmp_path


def test_repositorio_pide_la_sesion_desbloqueada(web):
    n, _, _ = web
    r = n.get("/repositorio")
    assert r.status_code == 302 and "desbloquear" in r.headers["Location"]


@pytest.mark.parametrize("ruta", ["/repositorio/clave", "/repositorio/escanear", "/repositorio/conectar",
                                  "/repositorio/probar", "/repositorio/quitar", "/repositorio/traer"])
def test_repositorio_sin_csrf_403(web, ruta):
    n, _, _ = web
    assert n.desbloquear().status_code == 302
    assert n.post(ruta, {"url": "/x"}, csrf=False).status_code == 403


def test_repositorio_elegir_una_carpeta_y_conectarla(web):
    n, datos, tmp = web
    assert n.desbloquear().status_code == 302
    html = n.get("/repositorio").get_data(as_text=True)
    assert "No hay copia remota" in html
    remoto = bare(tmp / "copia.git")
    html = n.post("/repositorio/escanear", {"url": str(remoto)}).get_data(as_text=True)
    assert "Confirmar la copia remota" in html and "git init --bare" in html
    r = n.post("/repositorio/conectar", {"url": str(remoto)})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert f"Se sube a <code>{remoto}</code>" in n.get("/repositorio").get_data(as_text=True)
    assert git(datos, "remote", "get-url", "origin").stdout.strip() == str(remoto)


def test_repositorio_rechaza_https_y_lo_explica(web):
    n, _, _ = web
    assert n.desbloquear().status_code == 302
    r = n.post("/repositorio/escanear", {"url": "https://github.com/c/r.git"})
    assert r.status_code == 400 and "SSH" in r.get_data(as_text=True)


def test_configuracion_lleva_a_repositorio(web):
    # En la 0.8 el repositorio cuelga de Configuración, y el menú la marca al estar en él.
    n, _, _ = web
    assert n.desbloquear().status_code == 302
    assert 'href="/repositorio"' in n.get("/configuracion").get_data(as_text=True)
    assert 'href="/configuracion" aria-current="page"' in n.get("/repositorio").get_data(as_text=True)
