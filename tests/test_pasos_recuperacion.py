"""Los pasos de recuperación del asistente (fase C, docs/INSTALADOR-WEB.md §5): pimienta, clave de firma de los nodos,
huellas (repo propio y repo conectado), kit de recuperación (una sola descarga, reapertura por consola) y anclaje.
Ayudante FALSO; sops, age y ssh-keygen son los de verdad. Los valores de estas pruebas son inventados."""
import dataclasses
import io
import json
import logging
import os
import stat
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pyrage
import pytest

from ayudante_falso import AyudanteFalso
from banco_repos import fuente, git, identidad_nueva
from boveda import instalacion as INS
from boveda import nodos_config
from boveda import pasos_recuperacion as PR
from boveda import propio
from boveda import seguridad as S
from boveda.app import create_app
from boveda.config import Config
from test_instalacion import HOST, LOGIN, Reloj, csrf_de, entrar, pedir
from test_instalacion_pasos import FRASE, RESCATE_RE, diario_texto, paso

ORDEN_ESPERADO = ["comprobaciones", "quien_entra", "identidad", "datos", "pimienta", "claves_nodos", "huellas",
                  "kit", "anclar", "terminar"]


@pytest.fixture
def base(tmp_path):
    b = tmp_path / "b"
    (b / "estado").mkdir(parents=True)
    return b


@pytest.fixture
def ayudante(base):
    with AyudanteFalso(base / "ayudante.sock", marca=base / "instalada") as fake:
        yield fake


@pytest.fixture
def cfg(base, ayudante):
    return Config(modo="produccion", motor=base / "motor", estado=base / "estado", identidad=base / "humano.age",
                  datos=base / "datos", marca=base / "instalada", ayudante_socket=ayudante.ruta, cookie_segura=True,
                  escucha="127.0.0.1", pimienta=base / "pimienta-huellas")


@pytest.fixture
def app(cfg):
    return create_app(cfg, reloj=Reloj())


# ── ayudantes de las pruebas ─────────────────────────────────────────────────
def pendiente(cfg) -> bytes:
    """Deja `firma-nodos.pendiente` como la fase B (ed25519, sin frase, 0600). -> su contenido, para comparar."""
    ruta = cfg.estado / nodos_config.CLAVE_PENDIENTE
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "prueba", "-f", str(ruta)], check=True,
                   capture_output=True)
    return ruta.read_bytes()


def hasta_datos(app, ayudante):
    """Comprobaciones, quién entra, identidad (con su rescate) y repo propio. -> (cliente, clave de rescate)."""
    c = entrar(app, ayudante)
    assert paso(c, "comprobaciones").status_code == 200
    assert paso(c, "quien_entra", logins=LOGIN).status_code == 200
    r = paso(c, "identidad", frase=FRASE, frase2=FRASE)
    assert r.status_code == 200
    rescate = RESCATE_RE.search(r.get_data(as_text=True)).group(0)
    assert paso(c, "datos", modo="nueva").status_code == 200
    return c, rescate


def hasta_kit(app, ayudante, cfg):
    pendiente(cfg)
    c, rescate = hasta_datos(app, ayudante)
    assert paso(c, "pimienta").status_code == 200
    assert paso(c, "claves_nodos").status_code == 200
    assert paso(c, "huellas", frase=FRASE).status_code == 200
    return c, rescate


def hasta_huellas(app, ayudante, cfg):
    """Hasta el paso de huellas (pimienta y clave de firma ya hechas). -> (cliente, clave de rescate)."""
    pendiente(cfg)
    c, rescate = hasta_datos(app, ayudante)
    assert paso(c, "pimienta").status_code == 200
    assert paso(c, "claves_nodos").status_code == 200
    return c, rescate


def descargar(c):
    csrf = csrf_de(pedir(c, "get", "/instalar/pasos/kit").get_data(as_text=True))
    return pedir(c, "post", "/instalar/kit/descargar", data={"_csrf": csrf})


def miembros(cuerpo: bytes) -> dict:
    with tarfile.open(fileobj=io.BytesIO(cuerpo)) as t:
        return {m.name.split("/", 1)[1]: t.extractfile(m).read() for m in t.getmembers()}


def identidades_de(texto: bytes) -> list:
    return [pyrage.x25519.Identity.from_str(linea) for linea in bytes(texto).decode().splitlines()
            if linea.startswith("AGE-SECRET-KEY-")]


def identidad_humana(cfg) -> list:
    claves = S.abrir_identidad(cfg.identidad.read_bytes(), FRASE)
    try:
        return identidades_de(claves)
    finally:
        S.borrar(claves)


def ctx(cfg, **form):
    return INS.Ctx(cfg, LOGIN, form=form)


# ── Orden ─────────────────────────────────────────────────────────────────────
def test_el_orden_de_los_pasos_pone_terminar_el_ultimo(app):
    assert [p.nombre for p in INS.PASOS] == ORDEN_ESPERADO


def test_terminar_no_se_hace_sin_confirmar_el_kit(app, ayudante, cfg):
    c, _ = hasta_kit(app, ayudante, cfg)
    assert descargar(c).status_code == 200
    assert INS.paso_por_nombre("kit").comprobar(ctx(cfg)) is False     # descargado no es confirmado
    assert paso(c, "terminar").status_code == 409
    assert not cfg.marca.exists()
    assert ayudante.reinicios == 0


# ── 1. Pimienta ───────────────────────────────────────────────────────────────
def test_pimienta_se_crea_0600_y_no_se_ensena(app, ayudante, cfg):
    c, _ = hasta_datos(app, ayudante)
    r = paso(c, "pimienta")
    assert r.status_code == 200
    assert stat.S_IMODE(os.stat(cfg.pimienta).st_mode) == 0o600
    pim = cfg.pimienta.read_bytes().strip()
    assert len(pim) >= 32
    assert pim not in r.data


def test_pimienta_existente_no_se_pisa(app, ayudante, cfg):
    cfg.pimienta.write_bytes(b"0123456789abcdef" * 3 + b"\n")
    os.chmod(cfg.pimienta, 0o600)
    antes = cfg.pimienta.read_bytes()
    c, _ = hasta_datos(app, ayudante)
    r = paso(c, "pimienta")                              # ya está hecha: el paso no se ejecuta
    assert r.status_code == 200 and "ya estaba" in r.get_data(as_text=True)
    res = INS.paso_por_nombre("pimienta").hacer(ctx(cfg))  # y ejecutarlo a mano tampoco la pisa
    assert res.ok is False
    assert cfg.pimienta.read_bytes() == antes


def test_pimienta_sin_ruta_falla(cfg):
    sin_ruta = dataclasses.replace(cfg, pimienta=None)
    assert INS.paso_por_nombre("pimienta").hacer(ctx(sin_ruta)).ok is False


# ── 2. Claves de los nodos ────────────────────────────────────────────────────
def test_firma_pendiente_se_cifra_y_desaparece(app, ayudante, cfg):
    original = pendiente(cfg)
    c, _ = hasta_datos(app, ayudante)
    assert paso(c, "pimienta").status_code == 200
    assert paso(c, "claves_nodos").status_code == 200
    assert not (cfg.estado / nodos_config.CLAVE_PENDIENTE).exists()
    cifrada = (cfg.estado / nodos_config.CLAVE_AGE).read_bytes()
    assert pyrage.decrypt(cifrada, identidad_humana(cfg)) == original


def test_pendiente_que_no_desaparece_no_da_el_paso(app, ayudante, cfg, monkeypatch):
    pendiente(cfg)
    c, _ = hasta_datos(app, ayudante)
    assert paso(c, "pimienta").status_code == 200
    monkeypatch.setattr(nodos_config, "_borrar", lambda ruta: None)
    assert paso(c, "claves_nodos").status_code == 400
    assert not INS.hecho_en_diario(cfg, "claves_nodos")


def test_sin_clave_se_crea_cifrada_y_nunca_queda_en_claro(app, ayudante, cfg):
    """Instalación a mano (sin guion de Proxmox): no hay pendiente. El paso crea la clave ya cifrada."""
    antes_shm = set(Path("/dev/shm").glob("boveda-clave-*"))
    c, rescate = hasta_datos(app, ayudante)
    assert paso(c, "pimienta").status_code == 200
    assert not (cfg.estado / nodos_config.CLAVE_PENDIENTE).exists()
    r = paso(c, "claves_nodos")
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    publica = (cfg.estado / nodos_config.CLAVE_PUB).read_text(encoding="ascii").strip()
    assert publica.startswith("ssh-ed25519 ")
    html = r.get_data(as_text=True)
    assert publica in html and "instalar_nodo.py" in html      # la clave pública y la orden para fijarla
    cifrada = (cfg.estado / nodos_config.CLAVE_AGE).read_bytes()
    clave = pyrage.decrypt(cifrada, identidad_humana(cfg))
    assert clave.startswith(b"-----BEGIN OPENSSH PRIVATE KEY-----")
    assert pyrage.decrypt(cifrada, [pyrage.x25519.Identity.from_str(rescate)]) == clave
    for raiz in (cfg.estado, cfg.datos):
        for f in raiz.rglob("*"):
            if f.is_file() and ".git" not in f.parts:
                assert b"OPENSSH PRIVATE KEY" not in f.read_bytes(), f
    assert set(Path("/dev/shm").glob("boveda-clave-*")) <= antes_shm   # ni residuos nuevos en la RAM


def test_sin_nodos_por_ahora_queda_anotado_y_la_instalacion_termina(app, ayudante, cfg):
    c, _ = hasta_datos(app, ayudante)
    assert paso(c, "pimienta").status_code == 200
    assert paso(c, "claves_nodos", accion="posponer").status_code == 200
    assert PR._pospuesto(cfg)
    assert not (cfg.estado / nodos_config.CLAVE_AGE).exists()
    assert paso(c, "huellas", frase=FRASE).status_code == 200
    assert descargar(c).status_code == 200
    assert paso(c, "kit", confirmo="si").status_code == 200
    assert paso(c, "anclar").status_code == 200
    assert paso(c, "terminar").status_code == 200
    assert cfg.marca.exists()


def test_retomar_nodos_genera_la_clave_despues(app, ayudante, cfg, monkeypatch):
    c, _ = hasta_datos(app, ayudante)
    assert paso(c, "pimienta").status_code == 200
    assert paso(c, "claves_nodos", accion="posponer").status_code == 200
    monkeypatch.setenv("BOVEDA_ESTADO", str(cfg.estado))
    monkeypatch.setenv("BOVEDA_MARCA_INSTALADA", str(cfg.marca))
    assert PR.main(["retomar", "nodos"]) == 0
    assert (cfg.estado / nodos_config.CLAVE_AGE).exists()
    assert not PR._pospuesto(cfg)
    assert PR.main(["retomar", "nodos"]) == 1                 # ya hay una: no se pisa


# ── 3. Huellas ────────────────────────────────────────────────────────────────
def test_huellas_repo_propio_sello_de_la_pimienta_nueva(app, ayudante, cfg):
    c, _ = hasta_huellas(app, ayudante, cfg)
    head_antes = git(cfg.datos, "rev-parse", "HEAD").stdout.strip()
    r = paso(c, "huellas", frase=FRASE)
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    pim = cfg.pimienta.read_bytes().strip()
    h = json.loads((cfg.datos / "vault/huellas.json").read_text(encoding="utf-8"))
    assert h["pimienta"] == S.hp("pimienta", pim)[:8]        # lo que mira app.py (h["pimienta"])
    head_nuevo = git(cfg.datos, "rev-parse", "HEAD").stdout.strip()
    assert head_nuevo != head_antes
    assert head_nuevo in propio.heads_escritos(cfg.diario, cfg.datos)
    assert pim.decode() not in r.get_data(as_text=True)


def test_huellas_con_sello_de_otra_pimienta_no_da_el_paso(app, ayudante, cfg):
    c, _ = hasta_huellas(app, ayudante, cfg)
    (cfg.datos / "vault/huellas.json").write_text(json.dumps({"pimienta": "deadbeef"}), encoding="utf-8")
    assert INS.paso_por_nombre("huellas").comprobar(ctx(cfg)) is False
    assert paso(c, "huellas", frase=FRASE).status_code == 200                 # y lo rehace con la pimienta nueva
    assert INS.paso_por_nombre("huellas").comprobar(ctx(cfg)) is True


def test_huellas_con_frase_mala_no_escribe_nada(app, ayudante, cfg):
    c, _ = hasta_huellas(app, ayudante, cfg)
    head_antes = git(cfg.datos, "rev-parse", "HEAD").stdout.strip()
    assert paso(c, "huellas", frase="frase equivocada de prueba larga").status_code == 400
    assert git(cfg.datos, "rev-parse", "HEAD").stdout.strip() == head_antes


def test_huellas_repo_conectado_no_escribe_nada(app, cfg, tmp_path):
    _, publica = identidad_nueva()
    raiz = tmp_path / "repo-de-datos"
    fuente(raiz, publica)
    conectado = dataclasses.replace(cfg, datos=raiz)
    assert INS.paso_por_nombre("pimienta").hacer(ctx(conectado)).ok is True
    assert propio.es_propio(conectado.diario, raiz) is False
    antes_huellas = (raiz / "vault/huellas.json").read_bytes()
    head_antes = git(raiz, "rev-parse", "HEAD").stdout.strip()
    res = INS.paso_por_nombre("huellas").hacer(ctx(conectado, frase=FRASE))
    assert res.ok is True and "no escribo nada" in res.mensaje
    assert git(raiz, "rev-parse", "HEAD").stdout.strip() == head_antes
    assert (raiz / "vault/huellas.json").read_bytes() == antes_huellas
    assert INS.paso_por_nombre("huellas").comprobar(ctx(conectado)) is True


# ── 4. Kit de recuperación ────────────────────────────────────────────────────
def test_kit_se_descarga_una_vez_con_no_store_y_adjunto(app, ayudante, cfg):
    c, _ = hasta_kit(app, ayudante, cfg)
    r = descargar(c)
    assert r.status_code == 200
    assert r.headers["Content-Disposition"].startswith("attachment") and ".tar" in r.headers["Content-Disposition"]
    assert "no-store" in r.headers["Cache-Control"]
    assert "humano.age" in miembros(r.data)
    r2 = descargar(c)
    assert r2.status_code == 409
    assert "attachment" not in r2.headers.get("Content-Disposition", "")


def test_pimienta_del_kit_va_cifrada_y_la_abren_identidad_y_rescate(app, ayudante, cfg):
    c, rescate = hasta_kit(app, ayudante, cfg)
    cuerpo = descargar(c).data
    m = miembros(cuerpo)
    pim = cfg.pimienta.read_bytes().strip()
    assert pim not in cuerpo                                  # ni en claro en el tar
    assert pyrage.decrypt(m["pimienta-huellas.age"], identidad_humana(cfg)).strip() == pim
    assert pyrage.decrypt(m["pimienta-huellas.age"], [pyrage.x25519.Identity.from_str(rescate)]).strip() == pim
    assert m["humano.age"] == cfg.identidad.read_bytes()
    assert "Cómo restaurar".encode() in m["LEEME.txt"]


def test_generar_huellas_lleva_el_sello_de_la_pimienta(app, ayudante, cfg, monkeypatch):
    """En proceso (no en subproceso): el generador de la bóveda pone «pimienta» = sello que mira app.py."""
    from boveda.motor import datos as D
    from boveda.motor import huellas as H
    c, _ = hasta_huellas(app, ayudante, cfg)
    claves = S.abrir_identidad(cfg.identidad.read_bytes(), FRASE)
    monkeypatch.setenv("SOPS_AGE_KEY", bytes(claves).decode("ascii"))
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", "/nonexistent")
    S.borrar(claves)
    pim = cfg.pimienta.read_bytes().strip()
    datos = H.generar(pim, None, D.Datos.desde(cfg.datos))
    assert datos["pimienta"] == S.hp("pimienta", pim)[:8]


def test_firma_nodos_del_kit_abre_con_la_identidad(app, ayudante, cfg):
    original = pendiente(cfg)
    c, _ = hasta_datos(app, ayudante)
    assert paso(c, "pimienta").status_code == 200
    assert paso(c, "claves_nodos").status_code == 200
    assert paso(c, "huellas", frase=FRASE).status_code == 200
    m = miembros(descargar(c).data)
    assert m["firma-nodos.age"] == (cfg.estado / nodos_config.CLAVE_AGE).read_bytes()
    assert pyrage.decrypt(m["firma-nodos.age"], identidad_humana(cfg)) == original


def test_kit_sin_casilla_ni_descarga_no_cuenta(app, ayudante, cfg):
    c, _ = hasta_kit(app, ayudante, cfg)
    assert paso(c, "kit", confirmo="si").status_code == 400      # antes de descargar, no
    assert not INS.hecho_en_diario(cfg, "kit")
    assert descargar(c).status_code == 200
    assert paso(c, "kit").status_code == 400                     # descargado, pero sin la casilla
    assert not INS.hecho_en_diario(cfg, "kit")
    assert paso(c, "kit", confirmo="si").status_code == 200
    assert INS.hecho_en_diario(cfg, "kit")


def test_reabrir_kit_desde_la_consola_permite_otra_descarga(app, ayudante, cfg, monkeypatch):
    c, _ = hasta_kit(app, ayudante, cfg)
    assert descargar(c).status_code == 200
    assert paso(c, "kit", confirmo="si").status_code == 200
    monkeypatch.setenv("BOVEDA_ESTADO", str(cfg.estado))
    monkeypatch.setenv("BOVEDA_MARCA_INSTALADA", str(cfg.marca))   # sin instalar
    assert PR.main(["reabrir", "kit"]) == 0
    assert not INS.hecho_en_diario(cfg, "kit")
    assert descargar(c).status_code == 200                       # otra vez, y hay que confirmar de nuevo
    assert not INS.hecho_en_diario(cfg, "kit")


def test_reabrir_no_sirve_con_la_bóveda_instalada_ni_con_otro_paso(cfg):
    with pytest.raises(PR.ErrorRecuperacion):
        PR.reabrir(cfg, "pimienta")
    cfg.marca.parent.mkdir(parents=True, exist_ok=True)
    cfg.marca.write_text("instalada\n", encoding="utf-8")
    with pytest.raises(PR.ErrorRecuperacion):
        PR.reabrir(cfg, "kit")


# ── 5. Anclar ─────────────────────────────────────────────────────────────────
class MotorFalso:
    """Un motor de mentira con la forma que mira `arranque.anclar_recien_creada`."""
    aceptados: list = []

    def __init__(self, config):
        self.cfg = config

    def estado_motor(self):
        return SimpleNamespace(anclado=False, motivo="no hay ancla del motor: revisa la versión y acéptala en Salud",
                               head="a" * 40, datos_head=git(self.cfg.datos, "rev-parse", "HEAD").stdout.strip())

    def aceptar_motor(self, esperado, datos_esperado=None):
        MotorFalso.aceptados.append((esperado, datos_esperado))
        return esperado


def test_anclar_repo_propio_acepta_el_head_que_escribio_la_bóveda(app, ayudante, cfg, monkeypatch):
    import boveda.motor.paquete as PAQ
    monkeypatch.setattr(PAQ, "MotorPaquete", MotorFalso)
    MotorFalso.aceptados = []
    c, _ = hasta_datos(app, ayudante)
    res = INS.paso_por_nombre("anclar").hacer(ctx(cfg))
    assert res.ok is True and "anclada" in res.mensaje
    assert MotorFalso.aceptados == [("a" * 40, git(cfg.datos, "rev-parse", "HEAD").stdout.strip())]


def test_anclar_repo_conectado_no_ancla_nada(cfg, tmp_path, monkeypatch):
    import boveda.motor.paquete as PAQ
    monkeypatch.setattr(PAQ, "MotorPaquete", MotorFalso)
    MotorFalso.aceptados = []
    _, publica = identidad_nueva()
    raiz = tmp_path / "repo-de-datos"
    fuente(raiz, publica)
    conectado = dataclasses.replace(cfg, datos=raiz)
    res = INS.paso_por_nombre("anclar").hacer(ctx(conectado))
    assert res.ok is True and "No la he anclado" in res.mensaje
    assert MotorFalso.aceptados == []                          # la regla del HEAD propio: nada que aceptar


# ── Ningún valor fuera de la respuesta que lo pide ────────────────────────────
def test_la_pimienta_no_aparece_en_diario_auditoria_logs_ni_html(app, ayudante, cfg, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    import boveda.motor.paquete as PAQ
    monkeypatch.setattr(PAQ, "MotorPaquete", MotorFalso)
    pendiente(cfg)
    respuestas = []
    c = entrar(app, ayudante)
    respuestas.append(paso(c, "comprobaciones"))
    respuestas.append(paso(c, "quien_entra", logins=LOGIN))
    respuestas.append(paso(c, "identidad", frase=FRASE, frase2=FRASE))
    respuestas.append(paso(c, "datos", modo="nueva"))
    respuestas.append(paso(c, "pimienta"))
    respuestas.append(paso(c, "claves_nodos"))
    respuestas.append(paso(c, "huellas", frase=FRASE))
    respuestas.append(descargar(c))
    respuestas.append(paso(c, "kit", confirmo="si"))
    respuestas.append(paso(c, "anclar"))
    respuestas.append(paso(c, "terminar"))
    pim = cfg.pimienta.read_bytes().strip()
    for r in respuestas:
        assert pim not in r.data, r.status_code
    assert pim.decode() not in diario_texto(cfg)
    assert pim.decode() not in cfg.auditoria.read_text(encoding="utf-8")
    assert pim.decode() not in caplog.text
    for raiz in (cfg.estado, cfg.datos):
        for f in raiz.rglob("*"):
            if f.is_file() and ".git" not in f.parts:
                assert pim not in f.read_bytes(), f
