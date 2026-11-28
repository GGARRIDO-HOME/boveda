"""La página «Versiones» (fase D, docs/INSTALADOR-WEB.md §6): listado, instalar, volver y actualizar desde el origen.

Todo local: un repo de origen con etiquetas firmadas con claves SSH de prueba (ssh-keygen real), un clon de
descargas en un directorio temporal, un `file://` (solo en modo taller, que es el de prueba) y el ayudante FALSO
(tests/ayudante_falso.py) en un socket temporal. Ni GitHub ni la red ni root.
"""
import json
import pathlib
import re
import subprocess
import types

import pytest

from ayudante_falso import AyudanteFalso
from boveda import ayudante_cliente as AY
from boveda import ayudante_protocolo as P
from boveda import versiones_web as V
from boveda.app import create_app
from conftest import Navegador, hacer_config

ETIQUETAS_ALLOWED = ("v0.2.0", "v0.3.0", "v0.3.2")   # firmadas por la clave permitida
CAMPOS_AUDITORIA = {"cuando", "accion", "quien", "etiqueta", "resultado", "motivo"}


def git(cwd, *args, **kw):
    return subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
                           "-c", "user.name=prueba", "-c", "user.email=prueba@ejemplo.invalid", *args],
                          cwd=cwd, check=True, capture_output=True, text=True, **kw)


def clave(directorio: pathlib.Path, nombre: str) -> pathlib.Path:
    ruta = directorio / nombre
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(ruta)], check=True)
    return ruta


def firmar(directorio, repo, etiqueta, llave):
    git(repo, "-c", "gpg.format=ssh", "-c", f"user.signingkey={llave}", "tag", "-s", etiqueta, "-m", etiqueta)


def repo_con_etiquetas(tmp: pathlib.Path, nombre: str, *, permitida, otra, sin_firma=()) -> pathlib.Path:
    """Un repo con etiquetas: las de `permitida` firmadas, `otra` (clave no fijada) para v0.4.0 y `sin_firma` anotadas."""
    src = tmp / f"{nombre}-src"
    src.mkdir()
    git(src, "init", "-q", "-b", "main")
    git(src, "commit", "-q", "--allow-empty", "-m", "primera")
    for e in ETIQUETAS_ALLOWED:
        firmar(tmp, src, e, permitida)
    firmar(tmp, src, "motor-v0.2.0-rc1", permitida)
    if otra is not None:
        firmar(tmp, src, "v0.4.0", otra)
    for e in sin_firma:
        git(src, "tag", "-a", e, "-m", e)
    bare = tmp / f"{nombre}.git"
    git(tmp, "clone", "-q", "--bare", str(src), str(bare))
    return bare


def etiquetas_en(ruta: pathlib.Path) -> set:
    r = subprocess.run(["git", "--git-dir", str(ruta), "for-each-ref", "--format=%(refname:short)", "refs/tags/"],
                       check=True, capture_output=True, text=True)
    return set(r.stdout.split())


# ── Entorno: origen, firmante, instalación y la app ───────────────────────────
class Ayudante(AyudanteFalso):
    """El ayudante falso con los dos verbos de la fase D. Registra los nombres de argumentos, como el de verdad."""

    def __init__(self, ruta, marca=None):
        super().__init__(ruta, marca)
        self.error_version = None

    def _despachar(self, verbo, args):
        if verbo in ("instalar_version", "volver_version"):
            if self.error_version is not None:
                return P.codificar_respuesta(False, error=self.error_version)
            return P.codificar_respuesta(True, {})
        return super()._despachar(verbo, args)


@pytest.fixture(autouse=True)
def sin_descarga_de_ruedas(monkeypatch):
    """Estas pruebas miran la página y el ayudante, no pip: las ruedas tienen sus pruebas en test_fase_030_ayudante2."""
    monkeypatch.setattr(V, "descargar_paquetes", lambda *a, **k: "ya")


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    """Origen con etiquetas, firmante fijado (solo la clave `permitida`), una instalación activa (v0.3.0) con v0.2.0
    instalada detrás, y las variables de la fase D apuntando aquí."""
    claves = tmp_path / "claves"
    claves.mkdir()
    permitida = clave(claves, "ana")
    otra = clave(claves, "otro")
    origen = repo_con_etiquetas(tmp_path, "origen", permitida=permitida, otra=otra, sin_firma=("v0.3.1",))
    firmantes = tmp_path / "allowed_signers"
    firmantes.write_text(f"ana@prueba {(permitida.with_suffix('.pub')).read_text().strip()}\n")
    base = tmp_path / "opt"
    for etiqueta, activa in (("v0.2.0", False), ("v0.3.0", True)):
        d = base / "versiones" / etiqueta
        d.mkdir(parents=True)
        (d / ".instalada").touch()
        (d / "VERIFICADO").write_text(f"etiqueta={etiqueta}\ncommit={'a' * 40}\nfirmante={firmantes}\n"
                                      "verificacion:\n  Good \"git\" signature\n")
        if activa:
            (base / "actual").symlink_to(d)
    (tmp_path / "descargas").mkdir()
    return types.SimpleNamespace(tmp=tmp_path, origen=origen, firmantes=firmantes, permitida=permitida,
                                 otra=otra, base=base, motor=base / "actual",
                                 descargas=tmp_path / "descargas" / "boveda.git",
                                 origen_repo="file://" + str(origen))


@pytest.fixture
def ayudante(tmp_path):
    with Ayudante(tmp_path / "ayudante.sock") as fake:
        yield fake


def crear_app(entorno, estado, doble, reloj, ayudante, modo="taller", **kw):
    cfg = hacer_config(estado, modo=modo, motor=entorno.motor, ayudante_socket=ayudante.ruta,
                       origen_repo=entorno.origen_repo, descargas=entorno.descargas, firmantes=entorno.firmantes,
                       **({"sin_tailscale": True} if modo == "taller" else {}), **kw)
    return create_app(cfg, motor=doble, reloj=reloj)


@pytest.fixture
def app_v(entorno, estado, doble, reloj, desbloqueo_simulado, ayudante):
    # Modo taller: el de prueba (datos de juguete). create_app no comprueba las reglas de modo (eso lo hace el
    # servidor al arrancar), así que el taller lleva también la ruta del motor para tener una instalación que cambiar.
    return crear_app(entorno, estado, doble, reloj, ayudante)


@pytest.fixture
def nav(app_v):
    n = Navegador(app_v)
    n.get("/salud")
    assert n.desbloquear().status_code == 302
    return n


@pytest.fixture
def espia(monkeypatch):
    """Cuenta cada llamada que la web intenta hacer al ayudante, aunque el cliente la rechazara después."""
    llamadas = []
    original = AY.llamar

    def espiar(verbo, args=None, **kw):
        llamadas.append((verbo, dict(args or {})))
        return original(verbo, args, **kw)

    monkeypatch.setattr(AY, "llamar", espiar)
    return llamadas


def auditoria(estado):
    lineas = (estado / "auditoria.jsonl").read_text().splitlines()
    return [json.loads(x) for x in lineas]


def fila(html: str, etiqueta: str) -> str:
    for bloque in html.split("<tr>"):
        if f"<td><code>{etiqueta}</code></td>" in bloque:
            return bloque
    raise AssertionError(f"no hay fila para {etiqueta}")


# ── Acceso: desbloqueo, CSRF, confirmación, forma de la etiqueta ──────────────
def test_la_pagina_pide_desbloqueo(app_v):
    n = Navegador(app_v)
    n.get("/salud")
    r = n.get("/versiones")
    assert r.status_code == 302 and "/desbloquear" in r.headers["Location"]


def test_sin_desbloquear_no_se_descarga_ni_se_instala(app_v, entorno, espia, ayudante):
    n = Navegador(app_v)
    n.get("/salud")
    assert n.post("/versiones/actualizar").status_code == 403
    assert n.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "v0.3.2"}).status_code == 403
    assert n.post("/versiones/volver", {"etiqueta": "v0.2.0", "confirmar": "v0.2.0"}).status_code == 403
    assert espia == [] and ayudante.llamadas == []
    assert not entorno.descargas.exists()          # ni siquiera se creó el clon: no hubo fetch


def test_sin_csrf_403(nav, espia, ayudante):
    nav.post("/versiones/actualizar")
    r = nav.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "v0.3.2"}, csrf=False)
    assert r.status_code == 403
    assert espia == [] and ayudante.llamadas == []


def test_sin_confirmacion_escrita_no_se_llama_al_ayudante(nav, espia, ayudante):
    nav.post("/versiones/actualizar")
    assert nav.post("/versiones/instalar", {"etiqueta": "v0.3.2"}).status_code == 400
    assert nav.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "v0.3"}).status_code == 400
    assert nav.post("/versiones/volver", {"etiqueta": "v0.2.0", "confirmar": "v0.2"}).status_code == 400
    assert espia == [] and ayudante.llamadas == []


def test_etiqueta_fuera_de_re_etiqueta_no_llega_al_ayudante(nav, entorno, espia, ayudante):
    nav.post("/versiones/actualizar")
    # motor-v0.2.0-rc1 EXISTE en el clon: lo que la separa es la forma, no la falta de la etiqueta.
    assert "motor-v0.2.0-rc1" in etiquetas_en(entorno.descargas)
    for mala in ("motor-v0.2.0-rc1", "v0.3.0;rm", "../v0.3.0", "latest"):
        r = nav.post("/versiones/instalar", {"etiqueta": mala, "confirmar": mala})
        assert r.status_code == 400, mala
    assert espia == [] and ayudante.llamadas == []


def test_el_rechazo_se_audita_sin_el_texto_enviado(nav, estado):
    nav.post("/versiones/actualizar")
    nav.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "otra cosa"})
    nav.post("/versiones/instalar", {"etiqueta": "x;y", "confirmar": "x;y"})
    rechazos = [a for a in auditoria(estado) if a["accion"] == "versiones-instalar"]
    assert [a["motivo"] for a in rechazos] == ["confirmacion", "etiqueta"]
    assert "x;y" not in json.dumps(rechazos)


# ── Origen y descarga ─────────────────────────────────────────────────────────
def test_actualizar_trae_las_etiquetas_del_origen_fijado(nav, entorno):
    r = nav.post("/versiones/actualizar")
    assert r.status_code == 200
    assert {"v0.2.0", "v0.3.0", "v0.3.1", "v0.3.2", "v0.4.0", "motor-v0.2.0-rc1"} <= etiquetas_en(entorno.descargas)


def test_el_origen_no_se_elige_desde_la_peticion(nav, entorno):
    # Un repo ajeno con una etiqueta que no debe llegar. Se pasa por la petición como «origen», «url» y «repo».
    evil = repo_con_etiquetas(entorno.tmp, "evil", permitida=entorno.permitida, otra=None)
    git(entorno.tmp, "--git-dir", str(evil), "tag", "-a", "v9.9.9", "-m", "x", "HEAD")
    r = nav.post("/versiones/actualizar", {"origen": "file://" + str(evil), "url": "file://" + str(evil),
                                           "repo": "file://" + str(evil)})
    assert r.status_code == 200
    assert "v9.9.9" not in etiquetas_en(entorno.descargas)
    assert "v0.3.0" in etiquetas_en(entorno.descargas)


def test_file_no_se_admite_en_produccion(entorno, estado, doble, reloj, desbloqueo_simulado, ayudante):
    app = crear_app(entorno, estado, doble, reloj, ayudante, modo="produccion")
    n = Navegador(app)
    n.get("/salud")
    assert n.desbloquear().status_code == 302
    r = n.post("/versiones/actualizar")
    assert r.status_code == 500
    assert "no es https" in r.get_data(as_text=True)
    assert not entorno.descargas.exists()          # ni siquiera se creó el clon


def test_origen_inaccesible_da_un_error_y_se_audita(app_v, nav, estado):
    import dataclasses
    app_v.config["BOVEDA"] = dataclasses.replace(app_v.config["BOVEDA"], origen_repo="file:///no/existe/boveda.git")
    r = nav.post("/versiones/actualizar")
    assert r.status_code == 502
    assert "no se pudieron traer" in r.get_data(as_text=True)
    resultados = [a["resultado"] for a in auditoria(estado) if a["accion"] == "versiones-actualizar"]
    assert resultados == ["fallo"]


def test_git_va_desarmado_con_tiempo_y_tamano_limite(nav, entorno, monkeypatch):
    registro = []
    real = subprocess.run

    def espia(orden, **kw):
        registro.append((orden, kw))
        return real(orden, **kw)

    monkeypatch.setattr(V.subprocess, "run", espia)
    nav.post("/versiones/actualizar")
    orden, kw = next((o, k) for o, k in registro if "fetch" in o)
    texto = " ".join(orden)
    for par in ("core.hooksPath=/dev/null", "core.fsmonitor=false", "gpg.program=/bin/false",
                "uploadpack.packObjectsHook=/bin/false"):
        assert par in texto, par
    assert "ulimit -f" in texto
    assert kw["timeout"] == V.TIEMPO_RED
    env = kw["env"]
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null" and env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_NO_LAZY_FETCH"] == "1" and env["GIT_ALLOW_PROTOCOL"] == "file"
    assert env["HOME"] == "/nonexistent"
    assert V._entorno("https")["GIT_ALLOW_PROTOCOL"] == "https"


def test_hook_plantado_en_el_clon_no_se_ejecuta(nav, entorno):
    nav.post("/versiones/actualizar")                   # crea el clon y trae las etiquetas
    marca = entorno.tmp / "HOOK_RAN"
    for e in etiquetas_en(entorno.descargas):
        subprocess.run(["git", "--git-dir", str(entorno.descargas), "update-ref", "-d", f"refs/tags/{e}"], check=True)
    hook = entorno.descargas / "hooks" / "reference-transaction"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\necho ran >> '{marca}'\n")
    hook.chmod(0o755)
    assert nav.post("/versiones/actualizar").status_code == 200
    assert etiquetas_en(entorno.descargas)              # el fetch sí escribió refs: el hook habría corrido
    assert not marca.exists()


def test_fsmonitor_plantado_no_se_ejecuta(entorno):
    clon = entorno.tmp / "clon"
    git(entorno.tmp, "clone", "-q", str(entorno.origen), str(clon))
    marca = entorno.tmp / "FS_RAN"
    script = entorno.tmp / "fsmon.sh"
    script.write_text(f"#!/bin/sh\necho ran >> '{marca}'\necho\n")
    script.chmod(0o755)
    git(clon, "config", "core.fsmonitor", str(script))
    V._git(["status", "--porcelain"], cwd=clon)
    assert not marca.exists()


# ── Listado ───────────────────────────────────────────────────────────────────
def test_listado_solo_vxyz_y_firma_informativa(nav, entorno):
    nav.post("/versiones/actualizar")
    html = nav.get("/versiones").get_data(as_text=True)
    assert "motor-v0.2.0-rc1" not in html
    assert "válida" in fila(html, "v0.3.0") and "no válida" not in fila(html, "v0.3.0")
    assert "sin firma" in fila(html, "v0.3.1")
    assert "no válida" in fila(html, "v0.4.0")
    assert "instalada" in fila(html, "v0.2.0") and "actual" in fila(html, "v0.3.0")


def test_firmante_solo_lectura_con_su_huella(nav, entorno):
    nav.post("/versiones/actualizar")
    html = nav.get("/versiones").get_data(as_text=True)
    salida = subprocess.run(["ssh-keygen", "-lf", str(entorno.permitida.with_suffix(".pub"))], check=True,
                            capture_output=True, text=True).stdout
    huella = re.search(r"SHA256:\S+", salida).group(0)
    assert huella in html
    assert 'name="firmante"' not in html and 'name="allowed_signers"' not in html
    assert not any("firmante" in r.rule or "signers" in r.rule for r in nav.c.application.url_map.iter_rules())


def test_sin_firmante_legible_no_se_inventa_nada(nav, entorno):
    entorno.firmantes.unlink()
    html = nav.get("/versiones").get_data(as_text=True)
    assert "No hay firmante fijado legible" in html


# ── Instalar y volver ─────────────────────────────────────────────────────────
def test_instalar_llama_al_ayudante_con_la_etiqueta_y_audita(nav, espia, ayudante, estado):
    nav.post("/versiones/actualizar")
    r = nav.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "v0.3.2"})
    assert r.status_code == 200
    assert ayudante.llamadas == [("instalar_version", ["etiqueta"])]
    assert espia == [("instalar_version", {"etiqueta": "v0.3.2"})]
    html = r.get_data(as_text=True)
    assert "reinicia" in html.lower() and "boveda.service" in html
    acciones = [(a["accion"], a["resultado"]) for a in auditoria(estado) if a["accion"] == "versiones-instalar"]
    assert acciones == [("versiones-instalar", "pedido"), ("versiones-instalar", "ok")]


def test_instalar_apunta_la_version_elegida_para_aceptarla_sin_frase(nav, ayudante, estado):
    """0.5.3: tras el reinicio, la versión que eligió el dueño queda aceptada (motor/paquete.py)."""
    from boveda.motor.paquete import MARCA_VERSION_ELEGIDA
    nav.post("/versiones/actualizar")
    r = nav.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "v0.3.2"})
    assert r.status_code == 200 and "no hace falta aceptarla otra vez" in r.get_data(as_text=True)
    marca = estado / MARCA_VERSION_ELEGIDA
    lineas = dict(l.split("=", 1) for l in marca.read_text().splitlines())
    assert lineas["etiqueta"] == "v0.3.2" and len(lineas["commit"]) == 40
    assert marca.stat().st_mode & 0o777 == 0o600


def test_si_el_ayudante_falla_no_queda_marca(nav, ayudante, estado):
    from boveda.motor.paquete import MARCA_VERSION_ELEGIDA
    nav.post("/versiones/actualizar")
    ayudante.error_version = "la firma no es la del firmante fijado"
    nav.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "v0.3.2"})
    assert not (estado / MARCA_VERSION_ELEGIDA).exists()


def test_la_auditoria_solo_tiene_campos_sin_valores(nav, estado):
    nav.post("/versiones/actualizar")
    nav.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "v0.3.2"})
    nav.post("/versiones/volver", {"etiqueta": "v0.2.0", "confirmar": "v0.2.0"})
    lineas = [a for a in auditoria(estado) if str(a["accion"]).startswith("versiones-")]
    assert lineas
    for a in lineas:
        assert set(a) <= CAMPOS_AUDITORIA, a
    texto = (estado / "auditoria.jsonl").read_text()
    assert "_csrf" not in texto


def test_el_ayudante_que_rechaza_se_muestra_y_se_audita(nav, ayudante, estado):
    nav.post("/versiones/actualizar")
    ayudante.error_version = "la firma no es la del firmante fijado"
    r = nav.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "v0.3.2"})
    assert r.status_code == 502
    assert "la firma no es la del firmante fijado" in r.get_data(as_text=True)
    resultados = [a["resultado"] for a in auditoria(estado) if a["accion"] == "versiones-instalar"]
    assert resultados == ["pedido", "fallo"]


def test_instalar_rechaza_la_actual_y_las_ya_instaladas(nav, espia, ayudante):
    nav.post("/versiones/actualizar")
    assert nav.post("/versiones/instalar", {"etiqueta": "v0.3.0", "confirmar": "v0.3.0"}).status_code == 409
    assert nav.post("/versiones/instalar", {"etiqueta": "v0.2.0", "confirmar": "v0.2.0"}).status_code == 409
    assert espia == [] and ayudante.llamadas == []


def test_volver_solo_a_una_ya_instalada(nav, espia, ayudante):
    nav.post("/versiones/actualizar")
    assert nav.post("/versiones/volver", {"etiqueta": "v0.3.2", "confirmar": "v0.3.2"}).status_code == 400
    assert nav.post("/versiones/volver", {"etiqueta": "v0.3.0", "confirmar": "v0.3.0"}).status_code == 409
    assert espia == [] and ayudante.llamadas == []
    r = nav.post("/versiones/volver", {"etiqueta": "v0.2.0", "confirmar": "v0.2.0"})
    assert r.status_code == 200
    assert ayudante.llamadas == [("volver_version", ["etiqueta"])]


def test_una_etiqueta_que_no_esta_en_el_clon_no_se_instala(nav, espia, ayudante):
    nav.post("/versiones/actualizar")
    r = nav.post("/versiones/instalar", {"etiqueta": "v7.7.7", "confirmar": "v7.7.7"})
    assert r.status_code == 404
    assert espia == [] and ayudante.llamadas == []


def test_con_una_operacion_abierta_no_se_cambia_de_version(nav, app_v, espia, ayudante):
    nav.post("/versiones/actualizar")
    app_v.extensions["boveda"]["diario"].abrir("rotar", "secreto-de-prueba", [], "prueba")
    r = nav.post("/versiones/instalar", {"etiqueta": "v0.3.2", "confirmar": "v0.3.2"})
    assert r.status_code == 409
    assert espia == [] and ayudante.llamadas == []


# ── Firmante y modo instalación ───────────────────────────────────────────────
def test_en_modo_instalacion_la_pagina_no_existe(entorno, estado, doble, reloj, ayudante):
    app = crear_app(entorno, estado, doble, reloj, ayudante, modo="produccion",
                    marca=estado / "instalada")
    assert "versiones_web.pagina" not in app.view_functions
    assert "versiones_web.instalar" not in app.view_functions
    r = Navegador(app).get("/versiones")
    assert r.status_code != 200


def test_la_pagina_existe_con_la_marca_puesta(entorno, estado, doble, reloj, ayudante):
    marca = estado / "instalada"
    marca.write_text("instalada\n")
    app = crear_app(entorno, estado, doble, reloj, ayudante, modo="produccion", marca=marca)
    assert "versiones_web.pagina" in app.view_functions


def test_las_etiquetas_se_leen_con_la_configuracion_del_arranque(entorno, monkeypatch):
    from boveda.config import Config
    monkeypatch.setenv("BOVEDA_REPO_ORIGEN", "https://ejemplo.invalid/otro.git")
    ajustes = V.Ajustes(origen=Config.desde_entorno().origen_repo, descargas=Config.desde_entorno().descargas,
                        firmantes=Config.desde_entorno().firmantes)
    assert ajustes.origen == "https://ejemplo.invalid/otro.git"
    assert V.protocolo_de(ajustes.origen, "produccion") == "https"
    with pytest.raises(V.ErrorVersiones):
        V.protocolo_de("file:///tmp/x", "produccion")
    with pytest.raises(V.ErrorVersiones):
        V.protocolo_de("ssh://ejemplo.invalid/x.git", "taller")


def test_huella_del_firmante_igual_que_ssh_keygen(entorno):
    salida = subprocess.run(["ssh-keygen", "-lf", str(entorno.permitida.with_suffix(".pub"))], check=True,
                            capture_output=True, text=True).stdout
    assert V.huellas_firmantes(entorno.firmantes) == [re.search(r"SHA256:\S+", salida).group(0)]
