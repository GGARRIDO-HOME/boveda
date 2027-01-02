"""Capa 3: CONTRATO. Las herramientas reales del motor (BOVEDA_MOTOR_REAL) sobre
el repo de juguete de `boveda.demo`, con ssh/pct/docker falsos.

Cada intérprete de texto de `boveda/motor/interpretes.py` tiene aquí su prueba
contra la herramienta real: si las herramientas de antes cambian un `print`, falla esto.

    BOVEDA_MOTOR_REAL=paquete python -m pytest -q tests/test_contrato.py      # el motor de este repo: así las corre la CI
    BOVEDA_MOTOR_REAL=/motor python -m pytest -q tests -m contrato            # con las herramientas `ops/` de un repo de datos
"""
import html
import json
import os
import pathlib
import re
import subprocess

import pytest
import yaml

from boveda import demo, seguridad as S
from boveda.app import create_app
from boveda.config import Config
from boveda.motor.paquete import MotorPaquete
from conftest import Navegador

pytestmark = pytest.mark.contrato
_MOTOR = os.environ.get("BOVEDA_MOTOR_REAL", "/nonexistent")
MOTOR = None if _MOTOR == "paquete" else pathlib.Path(_MOTOR)
NUEVO_RARO = 'n "dobles" \'simples\' k=v $PATH con espacios ` fin'


def _config(info):
    e = info["estado"]
    return Config(modo="taller", datos=info["repo"], estado=e, identidad=info["identidad"],
                  pimienta=info["pimienta"], cerrojo=e / "cerrojo", diario=e, cookie_segura=False)


def _clave(info):
    return next(l for l in info["clave_age"].read_text().splitlines() if l.startswith("AGE-SECRET-KEY-")) + "\n"


def _preparar(tmp, monkeypatch):
    info = demo.montar(tmp / "demo", MOTOR)
    monkeypatch.setenv("PATH", f"{info['bin']}:{os.environ['PATH']}")
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", "/nonexistent")
    return info, MotorPaquete(_config(info))


@pytest.fixture(scope="module")
def juguete(tmp_path_factory):
    """Repo de juguete compartido por las pruebas que solo LEEN."""
    mp = pytest.MonkeyPatch()
    info, m = _preparar(tmp_path_factory.mktemp("contrato"), mp)
    yield info, m
    mp.undo()


@pytest.fixture
def propio(tmp_path, monkeypatch):
    """Repo de juguete nuevo para las pruebas que ESCRIBEN."""
    return _preparar(tmp_path, monkeypatch)


# ── Intérpretes, uno a uno ────────────────────────────────────────────────────
def test_contrato_ensayo_desplegar(juguete):
    info, m = juguete
    r, bloques = m.ensayo(201, _clave(info))
    assert r.ok, r.texto
    assert len(bloques) == 1
    b = bloques[0]
    assert (b["ct"], b["servicio"], b["veredicto"], b["solo_ct"]) == (201, "tienda", "PARCIAL", ["VIEJA_SOLO_CT"])
    assert b["ruta"].endswith("/cts/201/opt/tienda/.env")
    _, bloques = m.ensayo(202, _clave(info))
    assert [(x["servicio"], x["veredicto"]) for x in bloques] == [("notas", "IDENTICO")]


def test_contrato_ensayo_sin_clave_es_error(juguete):
    _, m = juguete
    r, bloques = m.ensayo(201, "")
    assert not r.ok or any(b["veredicto"] == "ERROR" for b in bloques) or not bloques


def test_contrato_huellas_comprobar(juguete):
    _, m = juguete
    r, d = m.huellas_comprobar()
    assert r.ok and d == {"ok": True, "secretos": 6, "problemas": [], "avisos": []}


def test_contrato_coherencia(juguete):
    info, m = juguete
    r, d = m.coherencia()
    assert r.ok and d["ok"] and not d["fallos"]
    assert any("registro → plantillas" in l for l in d["lineas"])
    assert not any("mapa → vault" in l for l in d["lineas"])        # sin clave no lo mira
    r, d = m.coherencia(_clave(info))
    assert r.ok and d["ok"] and any("mapa → vault" in l for l in d["lineas"])


def test_contrato_coherencia_incoherente(propio):
    info, m = propio
    with m.escritor("prueba"):
        from boveda import mapa_texto as MT
        m.editar_mapa(lambda t: MT.anadir_destino(t, "tienda_jwt", {"ct": 201, "servicio": "tienda",
                                                                     "var": "JWT"}))
        assert m.quitar_del_vault("tienda_jwt", "services", _clave(info)).ok
    r, d = m.coherencia(_clave(info))
    assert not r.ok and not d["ok"] and d["fallos"] == ["1 secretos declarados y sin capturar"]


def test_contrato_estado(juguete, tmp_path):
    info, m = juguete
    r, d = m.estado_cli()
    assert d["despliegues"] == 2 and d["ninguna"] and d["abiertas"] == []


def test_contrato_estado_con_operacion_abierta(propio):
    info, m = propio
    from boveda.registros import Diario
    op = Diario(info["estado"]).abrir("rotar", "tienda_db", ["201:/x"], "prueba")
    r, d = m.estado_cli()
    assert not d["ninguna"] and d["abiertas"] == [{"op": op, "tipo": "rotar", "secreto": "tienda_db"}]


def test_contrato_verificar_por_huellas(juguete):
    _, m = juguete
    r, filas = m.verificar()
    assert r.ok, r.texto
    assert sorted((f["ct"], f["var"], f["estado"]) for f in filas if f.get("tipo", "env") == "env") == [
        ("201", "API_TOKEN", "OK"), ("201", "DB_PASSWORD", "OK"), ("202", "NOTAS_KEY", "OK")]
    # 0.9.12: los ficheros sueltos también salen (el doble no los tiene; el juguete, uno)
    assert all(f["estado"] == "OK" for f in filas if f.get("tipo") == "fichero")
    r, filas = m.verificar("notas_clave")
    assert [(f["ct"], f["var"]) for f in filas] == [("202", "NOTAS_KEY")]


def test_contrato_verificar_detecta_distinto(propio):
    info, m = propio
    vivo = info["raiz"] / "cts" / "202" / "opt" / "notas" / ".proceso"
    vivo.write_text("NOTAS_KEY=otro-valor-que-no-es-el-del-vault\nNOTAS_PUERTO=8080\n")
    r, filas = m.verificar()
    assert not r.ok
    assert ("202", "NOTAS_KEY", "DISTINTO") in [(f["ct"], f["var"], f["estado"]) for f in filas]


def test_contrato_rotar_plan(juguete):
    info, m = juguete
    r, plan = m.rotar_interna("tienda_db", False, _clave(info))
    assert r.ok, r.texto
    assert [(p["ct"], p["servicio"], p["var"]) for p in plan["plan"]] == [(201, "tienda", "DB_PASSWORD")]
    assert "tienda@CT201" in plan["reinicios"]
    r, plan = m.rotar_interna("demo_api_token", False, _clave(info))
    assert not plan["plan"] and "externa" in plan["error"]


def test_contrato_regla_de_huellas_igual_que_el_motor(juguete):
    """La web busca secretos por huella con su propia copia de la regla."""
    info, m = juguete
    pim = info["pimienta"].read_bytes().strip()
    texto = f"commit que pega {info['valores']['TIENDA_DB']} sin querer"
    assert S.secretos_por_huellas(texto, m.huellas(), pim) == {"TIENDA_DB"}
    assert S.secretos_por_huellas("commit limpio", m.huellas(), pim) == set()


# ── vault-poner de punta a punta ─────────────────────────────────────────────
def test_contrato_vault_poner_punta_a_punta(propio):
    info, m = propio
    clave = _clave(info)
    with m.escritor("prueba"):
        r = m.poner("tienda_jwt", "services", NUEVO_RARO.encode(), clave)
        assert r.ok, r.texto
        assert "‹valor›" not in r.texto or "n \"dobles\"" not in r.texto
        pem = "-----BEGIN X-----\nlinea \"uno\" a=b $Y\n  con espacios  \n-----END X-----\n"
        r2 = m.poner("demo_cert_key", "infrastructure", pem.encode(), clave)
        assert r2.ok, r2.texto
    assert bytes(m.revelar("tienda_jwt", "services", clave)).decode() == NUEVO_RARO
    assert bytes(m.revelar("demo_cert_key", "infrastructure", clave)).decode() == pem
    for f in ("services.sops.env", "infrastructure.sops.yaml"):
        cifrado = (info["repo"] / "vault" / "sops" / f).read_text()
        assert "dobles" not in cifrado and "con espacios" not in cifrado
    from boveda.motor import interpretes as I
    assert I.poner(r.texto, r.rc)["clave"] == "TIENDA_JWT"


def test_contrato_vault_poner_rechaza_multilinea_en_services(propio):
    info, m = propio
    with m.escritor("prueba"):
        r = m.poner("tienda_jwt", "services", b"a\nb", _clave(info))
    assert not r.ok


def test_contrato_huellas_regenerar_y_comprobar(propio):
    info, m = propio
    with m.escritor("prueba"):
        assert m.poner("tienda_jwt", "services", b"otro-valor-cualquiera-123", _clave(info)).ok
        r, d = m.huellas_comprobar()
        assert not d["ok"] and any("otra versión de services" in p for p in d["problemas"])
        assert m.huellas_regenerar(_clave(info)).ok
    r, d = m.huellas_comprobar()
    assert d["ok"]


# ── Escrituras en producción (con ssh/pct/docker falsos) ─────────────────────
@pytest.mark.lento
def test_contrato_desplegar_aplicar(propio):
    info, m = propio
    with m.escritor("prueba"):
        r = m.desplegar(201, _clave(info))
        assert not r.ok and "VIEJA_SOLO_CT" in r.texto          # 0.9.9: lo que solo tiene la máquina se confirma
        r = m.desplegar(201, _clave(info), ["VIEJA_SOLO_CT"])
    assert r.ok, r.texto
    env = (info["raiz"] / "cts" / "201" / "opt" / "tienda" / ".env").read_text()
    assert "VIEJA_SOLO_CT" not in env and env.startswith("API_TOKEN=")
    assert info["valores"]["TIENDA_DB"] not in r.texto
    _, bloques = m.ensayo(201, _clave(info))
    assert bloques[0]["veredicto"] == "IDENTICO"


@pytest.mark.lento
def test_contrato_rotar_interna_aplicar(propio):
    info, m = propio
    clave = _clave(info)
    antes = bytes(m.revelar("tienda_db", "services", clave)).decode()
    with m.escritor("prueba"):
        r, plan = m.rotar_interna("tienda_db", True, clave)
        assert r.ok and plan["completada"], r.texto
        assert m.huellas_regenerar(clave).ok
    despues = bytes(m.revelar("tienda_db", "services", clave)).decode()
    assert despues != antes and despues not in r.texto
    assert f"DB_PASSWORD={despues}" in (info["raiz"] / "cts/201/opt/tienda/.env").read_text()
    assert m.verificar("tienda_db")[0].ok
    assert "rotado:" in (info["repo"] / "ops/vault-mapa.yaml").read_text()
    assert "# Los comentarios se conservan" in (info["repo"] / "ops/vault-mapa.yaml").read_text()


def test_contrato_buscar_copias(juguete):
    info, m = juguete
    r = m.buscar_copias("tienda_db", _clave(info))
    assert r.rc == 0, r.texto


# ── La web entera sobre el motor real ────────────────────────────────────────
def _web(info, m):
    app = create_app(_config(info), motor=m)
    n = Navegador(app)
    n.get("/salud")
    assert n.desbloquear(info["frase"]).status_code == 302
    return app, n


def _pendiente(texto):
    return re.search(r'name="pendiente" value="([^"]+)"', texto).group(1)


def _sin_valor_en(carpeta: pathlib.Path, valor: str, excluir=(".git",)):
    for f in carpeta.rglob("*"):
        if f.is_file() and not any(p in f.parts for p in excluir):
            assert valor.encode() not in f.read_bytes(), f


@pytest.mark.lento
def test_contrato_web_alta_asignar_entregar_revelar(propio, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    info, m = propio
    app, n = _web(info, m)
    r = n.post("/secretos/nuevo", {"nombre": "notas_token", "seccion": "services", "modo": "externa",
                                   "origen": "pegado", "valor": NUEVO_RARO})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert "dobles" not in r.get_data(as_text=True)
    r = n.post("/programas/notas/asignar", {"var": "NOTAS_TOKEN", "secreto": "notas_token"})
    assert r.status_code == 200, r.get_data(as_text=True)
    mapa = (info["repo"] / "ops/vault-mapa.yaml").read_text()
    assert "# Mapa DE JUGUETE" in mapa and "# Token de un proveedor ficticio" in mapa and "# Multilínea" in mapa
    assert "NOTAS_TOKEN=${SECRET:notas_token}" in (info["repo"] / "services/notas/.env.template").read_text()
    assert m.coherencia()[1]["ok"] and m.huellas_comprobar()[1]["ok"]
    html_ensayo = n.post("/entregar/ensayo", {"ct": "202"}).get_data(as_text=True)
    assert "NOTAS_TOKEN" in html_ensayo
    r = n.post("/entregar/aplicar", {"pendiente": _pendiente(html_ensayo)})
    assert r.status_code == 200 and "Hecho" in r.get_data(as_text=True), r.get_data(as_text=True)
    env = (info["raiz"] / "cts/202/opt/notas/.env").read_text()
    assert f"NOTAS_TOKEN={NUEVO_RARO}\n" in env                      # intacto en el destino
    r = n.post("/secretos/notas_token/revelar", {"frase": info["frase"]})
    m2 = re.search(r'<div class="revelado"[^>]*>(.*?)</div>', r.get_data(as_text=True), re.S)
    assert html.unescape(m2.group(1)) == NUEVO_RARO
    # Fuera de Revelar y del propio destino, el valor no está en ningún sitio
    _sin_valor_en(info["estado"], "dobles")
    _sin_valor_en(info["repo"], "dobles")
    assert "dobles" not in caplog.text
    for ruta in ("/salud", "/secretos/notas_token", "/programas/notas", "/actividad", "/guardar"):
        assert "dobles" not in n.get(ruta).get_data(as_text=True)


@pytest.mark.lento
def test_contrato_web_retirar(propio):
    info, m = propio
    _, n = _web(info, m)
    html_e = n.post("/secretos/tienda_jwt/retirar/ensayo").get_data(as_text=True)
    r = n.post("/secretos/tienda_jwt/retirar/aplicar", {"pendiente": _pendiente(html_e)})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert "TIENDA_JWT" not in m.claves_en_vault()["services"]
    mapa = (info["repo"] / "ops/vault-mapa.yaml").read_text()
    assert "tienda_jwt" not in yaml.safe_load(mapa)["services"] and "# Mapa DE JUGUETE" in mapa
    assert m.huellas_comprobar()[1]["ok"] and m.coherencia()[1]["ok"]


@pytest.mark.lento
def test_contrato_web_adoptar(propio):
    info, m = propio
    _, n = _web(info, m)
    n.post("/entregar/ensayo", {"ct": "201"})
    r = n.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja_solo_ct",
                                "modo_VIEJA_SOLO_CT": "externa"})
    assert r.status_code == 303, r.get_data(as_text=True)
    assert "algo-que-solo" not in r.get_data(as_text=True)
    assert "VIEJA_SOLO_CT" in m.claves_en_vault()["services"]
    assert bytes(m.revelar("vieja_solo_ct", "services", _clave(info))).decode() == "algo-que-solo-esta-en-el-ct-1234"
    assert "VIEJA_SOLO_CT=${SECRET:vieja_solo_ct}" in (info["repo"] / "services/tienda/.env.template").read_text()
    assert m.coherencia()[1]["ok"] and m.huellas_comprobar()[1]["ok"]
    _, bloques = m.ensayo(201, _clave(info))
    assert bloques[0]["solo_ct"] == []


@pytest.mark.lento
def test_contrato_web_rotar_externa(propio):
    info, m = propio
    _, n = _web(info, m)
    nuevo = "otro token externo \"nuevo\" = $Z"
    # 0.9.10: con una variable suelta en la máquina no se cambia nada, ni el vault. Aquí se quita antes.
    env = info["raiz"] / "cts/201/opt/tienda/.env"
    env.write_text("".join(l for l in env.read_text().splitlines(True) if not l.startswith("VIEJA_SOLO_CT")))
    assert "Ninguna copia" in n.post("/secretos/demo_api_token/copias").get_data(as_text=True)
    html_e = n.post("/secretos/demo_api_token/rotar/ensayo", {"origen": "pegado", "seccion": "services",
                                                             "valor": nuevo}).get_data(as_text=True)
    r = n.post("/secretos/demo_api_token/rotar/aplicar", {"pendiente": _pendiente(html_e)})
    out = r.get_data(as_text=True)
    assert "Hecho" in out, out
    assert f"API_TOKEN={nuevo}\n" in (info["raiz"] / "cts/201/opt/tienda/.env").read_text()
    assert "nuevo\"" not in out and "NO revoca" in out
    assert m.verificar("demo_api_token")[0].ok


@pytest.mark.lento
def test_contrato_web_el_valor_que_manda_quien_propone(propio):
    """0.14.0: cifrado para el vault de verdad, lo abre quien aprueba y acaba en el vault y no en otro sitio."""
    import dataclasses

    from boveda import roles as RO
    from boveda import valor_enviado as VE
    from test_0130_roles import CONTRA, Persona
    info, m = propio
    assert VE.abrir(VE.cerrar(NUEVO_RARO.encode(), m.destinatarios()), _clave(info)).decode() == NUEVO_RARO
    app = create_app(dataclasses.replace(_config(info), acceso="clave", url="https://boveda.ejemplo.org"), motor=m)
    gente = app.extensions["boveda"]["acceso"]
    gente.crear_usuario("ana", CONTRA, RO.ADMINISTRAR)
    gente.crear_usuario("pepe", CONTRA, RO.PROPONER)
    ana, pepe = Persona(app, "ana"), Persona(app, "pepe")
    r = pepe.post("/proponer/alta", nombre="pasarela_clave", modo="externa", valor=NUEVO_RARO, motivo="la da el banco")
    assert r.status_code == 302, r.get_data(as_text=True)[-800:]
    assert NUEVO_RARO not in (info["estado"] / "agentes.json").read_text()
    assert ana.abrir(info["frase"]).status_code == 302
    (p,) = app.extensions["boveda"]["agentes"].propuestas()
    r = ana.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"], seguir="1", origen="enviado")
    assert r.status_code == 200 and f"{len(NUEVO_RARO)} caracteres" in r.get_data(as_text=True), r.get_data(as_text=True)[-800:]
    r = ana.post(f"/propuestas/{p['id']}/aplicar", pendiente=_pendiente(r.get_data(as_text=True)))
    assert r.status_code == 200, r.get_data(as_text=True)[-800:]
    assert m.revelar("pasarela_clave", "services", _clave(info)).decode() == NUEVO_RARO
    assert "sobre" not in (info["estado"] / "agentes.json").read_text()


def test_contrato_web_guardar(propio):
    info, m = propio
    _, n = _web(info, m)
    n.post("/secretos/nuevo", {"nombre": "para_git", "valor": "Gq7Rk2Mz9Lp4Wx8Tn5Vb"})
    assert n.post("/guardar/commit", {"mensaje": "pega Gq7Rk2Mz9Lp4Wx8Tn5Vb"}).status_code == 400
    # Un valor del vault que NO pasó por la sesión también se caza, por huellas
    r = n.post("/guardar/commit", {"mensaje": "x " + info["valores"]["TIENDA_DB"]})
    assert r.status_code == 400
    # 0.8.14: el alta ya se guardó sola en git, con el mapa, el vault y las huellas.
    log = subprocess.run(["git", "-C", str(info["repo"]), "log", "-1", "--name-only", "--format=%s"],
                         capture_output=True, text=True).stdout
    assert "alta para_git" in log and "Gq7Rk2Mz9Lp4Wx8Tn5Vb" not in log and "vault/sops/services.sops.env" in log and "vault/huellas.json" in log
    assert m.cambios()["ficheros"] == []
    assert m.estado_motor().anclado                    # el commit de datos no desancla el motor


# ── Destinos de formato, de punta a punta con el motor real (paso 5c) ─────────
VALOR_PHP = 'php "dobles" $X = y con espacios'     # sin comillas simples: un literal PHP entre '…'


@pytest.mark.lento
def test_contrato_web_destino_php_alta_asignar_ensayo_entregar(propio):
    info, m = propio
    _, n = _web(info, m)
    n.post("/secretos/nuevo", {"nombre": "notas_php", "seccion": "services", "modo": "externa",
                               "origen": "pegado", "valor": VALOR_PHP})
    php = info["raiz"] / "cts/202/var/www/notas/config.php"
    html = n.post("/programas/notas/destinos/ensayo", {"accion": "anadir", "secreto": "notas_php",
                                                      "formato": "php", "fichero": str(php),
                                                      "clave": "db_pass"}).get_data(as_text=True)
    assert "Se puede" in html, html
    r = n.post("/programas/notas/destinos/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 200, r.get_data(as_text=True)
    html_e = n.post("/entregar/ensayo", {"ct": "202"}).get_data(as_text=True)
    assert "Se parchea" in html_e and "config.php" in html_e
    r = n.post("/entregar/aplicar", {"pendiente": _pendiente(html_e)})
    assert r.status_code == 200 and "Hecho" in r.get_data(as_text=True), r.get_data(as_text=True)
    assert f"'db_pass' => '{VALOR_PHP}'," in php.read_text()          # escrito por su escritor y releído
    assert "'nombre' => 'notas'," in php.read_text()                  # el resto del fichero, intacto
    assert "dobles" not in r.get_data(as_text=True)
    _sin_valor_en(info["estado"], "dobles")
    _sin_valor_en(info["repo"], "dobles")


@pytest.mark.lento
def test_contrato_web_adoptar_no_adopta_si_el_valor_cambio(propio):
    info, m = propio
    _, n = _web(info, m)
    n.post("/entregar/ensayo", {"ct": "201"})
    html = n.get("/adoptar/201").get_data(as_text=True)
    assert re.search(r'name="huella_VIEJA_SOLO_CT" value="[0-9a-f]{16}"', html)
    vivo = info["raiz"] / "cts" / "201" / "opt" / "tienda" / ".env"
    vivo.write_text(vivo.read_text().replace("algo-que-solo-esta-en-el-ct-1234", "otro-valor-del-ct-9999"))
    r = n.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja_solo_ct",
                                "modo_VIEJA_SOLO_CT": "externa",
                                "huella_VIEJA_SOLO_CT": re.search(r'huella_VIEJA_SOLO_CT" value="([0-9a-f]{16})"',
                                                                  html).group(1)})
    assert r.status_code == 409 and "cambió" in r.get_data(as_text=True)
    assert "VIEJA_SOLO_CT" not in m.claves_en_vault()["services"]
    assert "vieja_solo_ct" not in (info["repo"] / "ops/vault-mapa.yaml").read_text()


@pytest.mark.lento
def test_contrato_derivada_en_pasos_punta_a_punta(propio):
    """Una derivada con herramienta, con el motor real: ensayo, entrega, aplicar, y la contraseña abre el
    fichero del CT. La web lo hace igual (test siguiente); aquí, las órdenes del motor una a una."""
    info, m = propio
    clave = _clave(info)
    antes = bytes(m.revelar("demo_admin", "services", clave))
    r, ens = m.derivada_ensayo("demo_admin", clave)
    assert r.ok and ens["ok"] and ens["herramienta"] == "apr1" and ens["cts"] == ["201"], r.texto
    assert bytes(m.revelar("demo_admin", "services", clave)) == antes         # ensayar no cambia nada
    with m.escritor("prueba"):
        r, ent = m.derivada_entregar("demo_admin", clave)
        assert r.ok and ent["ok"] and ent["ruta"].startswith("/dev/shm/boveda-"), r.texto
        assert pathlib.Path(ent["ruta"]).exists()
        assert bytes(m.revelar("demo_admin", "services", clave)) == antes    # entregar: el servidor no cambia
        r = m.derivada_aplicar("demo_admin", ent["ruta"], clave)
        assert r.ok, r.texto
        assert not pathlib.Path(ent["ruta"]).exists()                       # la entrega se destruye al aplicar
        assert m.huellas_regenerar(clave).ok
    despues = bytes(m.revelar("demo_admin", "services", clave)).decode()
    linea = (info["raiz"] / "cts/201/opt/tienda/admin.htpasswd").read_text().strip()
    assert linea == despues.strip() and linea.startswith("admin:$apr1$") and despues.encode() != antes
    assert despues.strip() not in r.texto
    assert m.verificar("demo_admin")[0].ok


@pytest.mark.lento
def test_contrato_web_derivada_y_copia_en_bd_con_el_motor_real(propio):
    """La web entera: buscar copias → ensayar → entregar → aplicar, y la huella del valor nuevo viaja a la
    ficha. Sin copias en BD en la demo, no hay paso de marcar aquí: eso lo prueban las pruebas de la web."""
    info, m = propio
    _, n = _web(info, m)
    assert "Ninguna copia" in n.post("/secretos/demo_admin/copias").get_data(as_text=True)
    html = n.post("/secretos/demo_admin/rotar/ensayo").get_data(as_text=True)
    assert "Generar y entregar" in html and "apr1" in html
    html = n.post("/secretos/demo_admin/rotar/entregar", {"pendiente": _pendiente(html)}).get_data(as_text=True)
    ruta = re.search(r"<code>(/dev/shm/boveda-[0-9a-f]{12})</code>", html).group(1)
    r = n.post("/secretos/demo_admin/rotar/aplicar", {"pendiente": _pendiente(html)})
    out = r.get_data(as_text=True)
    assert r.status_code == 200 and "Hecho" in out, out
    assert not pathlib.Path(ruta).exists()
    linea = (info["raiz"] / "cts/201/opt/tienda/admin.htpasswd").read_text().strip()
    assert linea.startswith("admin:$apr1$") and linea not in out


@pytest.mark.lento
def test_contrato_web_copia_en_bd_queda_abierta_y_se_marca_con_el_motor_real(propio):
    """B4 con el motor real: rotar un secreto con copia en base deja la operación ABIERTA (rc 3 del motor);
    solo la huella del valor nuevo la cierra, y el diario lo dice."""
    info, m = propio
    _, n = _web(info, m)
    n.post("/secretos/notas_clave/copias")
    html = n.post("/secretos/notas_clave/rotar/ensayo").get_data(as_text=True)
    assert "copia_notas_bd" in html
    out = n.post("/secretos/notas_clave/rotar/aplicar", {"pendiente": _pendiente(html)}).get_data(as_text=True)
    assert "sigue ABIERTA" in out and "copia_notas_bd" in out, out
    op = re.search(r'name="op" value="([0-9a-f]{12})"', out).group(1)
    assert "Huella esperada" not in out                    # la huella no se enseña: se lee del diario, como la persona
    assert [o["op"] for o in m.estado_cli()[1]["abiertas"]] == [op]
    diario = [json.loads(l) for l in (info["estado"] / "diario.jsonl").read_text().splitlines()]
    huella = next(e["huella"] for e in diario if e.get("op") == op and e.get("destino") == "vault" and e.get("huella"))
    assert [e["por"] for e in diario if e.get("op") == op and e.get("evento") == "abrir"] == ["local@web"]
    r = n.post("/secretos/notas_clave/bd/marcar", {"op": op, "bd": "copia_notas_bd", "huella": huella})
    assert r.status_code == 200 and "cerrada" in r.get_data(as_text=True), r.get_data(as_text=True)
    assert m.estado_cli()[1]["abiertas"] == []


@pytest.mark.lento
def test_contrato_entrega_caducada_se_destruye_con_el_motor_real(propio):
    """El barrido con el motor real: una contraseña entregada que nadie aplica desaparece de /dev/shm al
    caducar la sesión, y su operación queda cerrada en el diario."""
    from conftest import Navegador, Reloj
    info, m = propio
    reloj = Reloj()
    app = create_app(_config(info), motor=m, reloj=reloj)
    n = Navegador(app)
    n.get("/salud")
    assert n.desbloquear(info["frase"]).status_code == 302
    n.post("/secretos/demo_admin/copias")
    html = n.post("/secretos/demo_admin/rotar/ensayo").get_data(as_text=True)
    html = n.post("/secretos/demo_admin/rotar/entregar", {"pendiente": _pendiente(html)}).get_data(as_text=True)
    ruta = re.search(r"<code>(/dev/shm/boveda-[0-9a-f]{12})</code>", html).group(1)
    assert pathlib.Path(ruta).exists()
    reloj.avanzar(15 * 60 + 1)                          # BOVEDA_SESION_MIN por defecto
    n.get("/salud")
    assert not pathlib.Path(ruta).exists()
    assert not [o for o in app.extensions["boveda"]["diario"].abiertas().values() if o["tipo"] == "rotar-entrega"]



# ── 0.17.0: «Comparar» y aplicar por servicio, con el motor de verdad ─────────
@pytest.mark.lento
def test_contrato_web_comparar_dice_quien_cambio(propio):
    """Un cambio en la máquina, otro en el proceso y otro en la bóveda: cada uno por su nombre, y aplicar deja todo igual."""
    info, m = propio
    _, n = _web(info, m)
    casa = info["raiz"] / "cts/202/opt/notas"
    env, proceso = (casa / ".env").read_text(), (casa / ".proceso").read_text()
    valor = next(l for l in env.splitlines() if l.startswith("NOTAS_KEY=")).partition("=")[2]
    nuevo = "rotado en la boveda".replace(" ", "-")

    def comparar():
        r = n.post("/maquinas/202/comparar")
        assert r.status_code == 302, r.get_data(as_text=True)[-800:]
        return n.get("/maquinas/202").get_data(as_text=True)
    assert "Todo coincide con la bóveda" in comparar()
    (casa / ".env").write_text(env.replace(valor, "puesto-a-mano-en-la-maquina"))
    html = comparar()
    assert "notas_clave cambió en la máquina" in html and "puesto-a-mano" not in html and valor not in html
    (casa / ".env").write_text(env)
    (casa / ".proceso").write_text(proceso.replace(valor, "el-de-antes"))
    assert "notas sigue usando el valor de antes (NOTAS_KEY)" in comparar()
    (casa / ".proceso").write_text(proceso)
    with m.escritor("prueba"):
        assert m.poner("notas_clave", "services", nuevo.encode(), _clave(info)).ok
        assert m.huellas_regenerar(_clave(info)).ok
    assert "notas tiene cambios de la bóveda sin aplicar (NOTAS_KEY)" in comparar()
    html = n.post("/entregar/ensayo", {"ct": "202", "servicio": "notas"}).get_data(as_text=True)
    r = n.post("/entregar/aplicar", {"pendiente": _pendiente(html), "servicio": "notas"})
    assert r.status_code == 200 and "Hecho" in r.get_data(as_text=True), r.get_data(as_text=True)[-1500:]
    assert f"NOTAS_KEY={nuevo}" in (casa / ".env").read_text()
    assert "Todo coincide con la bóveda" in n.get("/maquinas/202").get_data(as_text=True)
    _sin_valor_en(info["estado"], nuevo)
    _sin_valor_en(info["estado"], "puesto-a-mano")


def test_contrato_la_noche_dice_que_variable_cambio(propio):
    """0.19.0: sin la clave. Un ajuste y un secreto cambiados a mano en la máquina salen con su nombre, y «El de la máquina» guarda el ajuste."""
    info, m = propio
    _, n = _web(info, m)
    env = info["raiz"] / "cts/202/opt/notas/.env"
    antes = env.read_text()
    assert n.post("/maquinas/202/comparar").status_code == 302

    def noche():
        return json.loads(m.nocturna(["201", "202"]).texto)["env"]["202"][0]
    assert (noche()["veredicto"], noche()["diff"]) == ("EQUIVALENTE", [])
    env.write_text(antes.replace("NOTAS_PUERTO=8080", "NOTAS_PUERTO=9090"))
    b = noche()
    assert (b["servicio"], b["diff"], b["solo_ct"], b["solo_tpl"]) == ("notas", ["NOTAS_PUERTO"], [], []) and "9090" not in json.dumps(b)
    env.write_text(antes.replace("NOTAS_KEY=", "NOTAS_KEY=x"))
    assert noche()["diff"] == ["NOTAS_KEY"]
    env.write_text(antes.replace("NOTAS_PUERTO=8080", "NOTAS_PUERTO=9090"))
    assert n.post("/configuracion/avisos/nocturna").status_code == 200
    html = n.get("/maquinas/202").get_data(as_text=True)
    assert "NOTAS_PUERTO de notas se cambió a mano en la máquina" in html, html[-1500:]
    campos = dict(re.findall(r'name="(servicio|var|huella)" value="([^"]*)"', re.search(r'action="/maquinas/202/ajuste".*?</form>', html, re.S).group(0)))
    r = n.post("/maquinas/202/ajuste", campos)
    assert r.status_code == 303, r.get_data(as_text=True)[-800:]
    assert "NOTAS_PUERTO=9090\n" in (info["repo"] / "services/notas/.env.template").read_text()
    assert "Todo coincide con la bóveda" in n.get("/maquinas/202").get_data(as_text=True)
    _sin_valor_en(info["estado"], "9090")


def test_contrato_los_filtros_del_desplegador(juguete):
    info, m = juguete
    r = m.previa(202, _clave(info), "notas_clave")
    assert r.ok, r.texto
    r, filas = m.verificar(ct=202)
    assert r.ok and {f["ct"] for f in filas if f["tipo"] == "env"} == {"202"}


@pytest.mark.lento
def test_contrato_aplicar_solo_uno(propio):
    info, m = propio
    with m.escritor("prueba"):
        r = m.desplegar(202, _clave(info), solo=["tienda"])
        assert not r.ok and "no tiene el servicio tienda" in r.texto
        assert m.desplegar(202, _clave(info), solo=["notas"]).ok and m.desplegar(202, _clave(info), de="notas_clave").ok
