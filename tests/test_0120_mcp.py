"""0.12.0: el servidor MCP para los agentes va en este repositorio (boveda/cliente/boveda_mcp.py).

Hasta la 0.11.0 la bóveda tenía el canal y el código, pero el programa que los usa estaba en otro proyecto, privado: quien la
descargara no podía conectar ningún agente. Aquí se ejecuta el programa de verdad, en otro proceso, contra el canal abierto."""
import ast
import hashlib
import json
import os
import pathlib
import subprocess
import sys

import pytest

from boveda import agentes as AG
from boveda import app as A
from boveda import canal_lan as CL
from boveda.app import create_app
from boveda.cliente import boveda_mcp as M
from conftest import Navegador, hacer_config
from test_0110_canal_lan import UNA, _puerto_libre, abierto, almacen, gestor, lan, leer_codigo, web  # noqa: F401

FICHERO = pathlib.Path(M.__file__)
META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}


@pytest.fixture
def casa(tmp_path):
    d = tmp_path / "agente"
    d.mkdir()
    return d


def programa(casa, *args, entrada="", **entorno):
    """El fichero, copiado como lo tendría un agente: con su nombre de descarga y sin nada de este repositorio a mano."""
    copia = casa / "boveda-mcp.py"
    copia.write_bytes(FICHERO.read_bytes())
    env = {"PATH": os.environ["PATH"], "HOME": str(casa), "LANG": "C.UTF-8", **entorno}
    return subprocess.run([sys.executable, "-I", "-B", str(copia), *args], input=entrada, capture_output=True, text=True, timeout=40,
                          env=env, cwd=casa)


def codigo_para(gestor, almacen, nombre="agente", alcance="proponer", desde=(UNA,)):
    e = gestor.estado()
    return almacen.crear_codigo(nombre, alcance, list(desde), "https://" + e["direccion"], e["huella"])[1]


def guardada(casa) -> pathlib.Path:
    return casa / ".config" / "boveda-mcp" / "conexion.json"


def sesion(casa, *mensajes, **entorno) -> list:
    lineas = "".join((m if isinstance(m, str) else json.dumps(m)) + "\n" for m in mensajes)
    r = programa(casa, entrada=lineas, **entorno)
    assert r.returncode == 0, r.stderr
    return [json.loads(x) for x in r.stdout.splitlines()]


def moderno(i, metodo, **params):
    return {"jsonrpc": "2.0", "id": i, "method": metodo, "params": {**params, "_meta": META}}


def antiguo(i, metodo, **params):
    return {"jsonrpc": "2.0", "id": i, "method": metodo, "params": params}


# ── 1. De punta a punta ──────────────────────────────────────────────────────
def test_conectar_comprobar_y_proponer(abierto, almacen, casa):
    codigo = codigo_para(abierto, almacen)
    r = programa(casa, "conectar", entrada=codigo + "\n")
    assert r.returncode == 0, r.stderr
    assert "como «agente» (leer y proponer)" in r.stdout
    assert f"claude mcp add --scope user boveda -- {sys.executable} {casa}/boveda-mcp.py" in r.stdout and "codex mcp add boveda" in r.stdout
    f = guardada(casa)
    assert f.stat().st_mode & 0o777 == 0o600 and f.parent.stat().st_mode & 0o777 == 0o700
    assert [x.name for x in f.parent.iterdir()] == ["conexion.json"]
    testigo = json.loads(f.read_text())["testigo"]
    assert testigo not in r.stdout + r.stderr and leer_codigo(codigo)["secreto"] not in r.stdout + r.stderr
    assert "La bóveda contesta en https://127.0.0.1" in programa(casa, "comprobar").stdout

    salida = sesion(casa, moderno(1, "tools/call", name="secretos"),
                    moderno(2, "tools/call", name="proponer_alta", arguments={
                        "nombre": "clave_de_cifrado", "motivo": "solo está en el CT 201",
                        "origen": {"ct": 201, "tipo": "env_key", "fichero": "/opt/tienda/.env", "clave": "CLAVE"}}),
                    moderno(3, "tools/call", name="estado_propuesta"))
    assert [x["id"] for x in salida] == [1, 2, 3] and not any(x["result"]["isError"] for x in salida)
    assert "api_token" in salida[0]["result"]["content"][0]["text"]
    (p,) = almacen.propuestas()
    assert p["tipo"] == "alta" and p["datos"]["origen"]["ct"] == 201 and p["motivo"] == "solo está en el CT 201"
    assert p["id"] in salida[1]["result"]["content"][0]["text"] and p["id"] in salida[2]["result"]["content"][0]["text"]
    assert testigo not in json.dumps(salida)


def test_un_codigo_malo_o_gastado_no_estropea_la_conexion_buena(abierto, almacen, casa):
    codigo = codigo_para(abierto, almacen)
    assert programa(casa, "conectar", entrada=codigo).returncode == 0
    antes = guardada(casa).read_bytes()
    r = programa(casa, "conectar", entrada=codigo)
    assert r.returncode == 1 and "caducó, ya se usó" in r.stderr
    for malo in ("", "hola\n", "bvdc_" + "A" * 80, codigo[:-30]):
        r = programa(casa, "conectar", entrada=malo)
        assert r.returncode == 1 and "no es un código" in r.stderr, malo
    assert guardada(casa).read_bytes() == antes and len(list(guardada(casa).parent.iterdir())) == 1


def test_un_codigo_partido_por_la_terminal_vale(abierto, almacen):
    codigo = codigo_para(abierto, almacen)
    assert M.leer_codigo(f"  {codigo[:80]} {codigo[80:]}\n")[2] == leer_codigo(codigo)["secreto"]


def test_a_quien_suplanta_a_la_boveda_no_se_le_manda_nada(abierto, almacen, casa, tmp_path, doble, reloj):
    codigo = codigo_para(abierto, almacen)
    assert programa(casa, "conectar", entrada=codigo).returncode == 0
    (tmp_path / "otra").mkdir()
    (tmp_path / "otra" / "identidad.age").write_bytes(b"x")
    falsa = create_app(hacer_config(tmp_path / "otra"), motor=doble, reloj=reloj).extensions["boveda"]
    falsa["canal_lan"].abrir(f"{UNA}:{_puerto_libre()}")
    falsa["agentes"].crear_codigo("x", "leer", [UNA], "https://x:1", "h")      # para que el canal falso conteste a esta máquina
    try:
        d = json.loads(guardada(casa).read_text())
        d["url"] = "https://" + falsa["canal_lan"].estado()["direccion"]
        guardada(casa).write_text(json.dumps(d))
        r = programa(casa, "comprobar")
        assert r.returncode == 1 and "NO es tu bóveda" in r.stderr
        otro = leer_codigo(codigo_para(abierto, almacen, "dos"))
        otro["url"] = d["url"]
        import base64
        texto = "bvdc_" + base64.urlsafe_b64encode(json.dumps(otro).encode()).decode().rstrip("=")
        r = programa(casa, "conectar", entrada=texto)
        assert r.returncode == 1 and "NO es tu bóveda" in r.stderr
        assert falsa["auditoria"].leer() == []                                  # ni una petición
        assert "dos" in [c["nombre"] for c in almacen.codigos()]                # y el código no se ha gastado
    finally:
        falsa["canal_lan"].parar()


def test_si_no_puede_guardar_no_gasta_el_codigo(abierto, almacen, casa):
    codigo = codigo_para(abierto, almacen)
    (casa / ".config").write_text("un fichero donde iría la carpeta")
    r = programa(casa, "conectar", entrada=codigo)
    assert r.returncode == 1 and "no se puede guardar" in r.stderr and len(almacen.codigos()) == 1 and almacen.testigos() == []


# ── 2. El testigo ────────────────────────────────────────────────────────────
T = "bvda_" + "t" * 43


def test_una_conexion_que_puede_leer_otro_no_se_usa(casa):
    guardada(casa).parent.mkdir(parents=True)
    guardada(casa).write_text(json.dumps({"url": "https://127.0.0.1:1", "testigo": T}))
    guardada(casa).chmod(0o644)
    r = programa(casa, "comprobar")
    assert r.returncode == 1 and "chmod 600" in r.stderr and T not in r.stderr and str(casa) not in r.stderr


@pytest.mark.parametrize("contenido", ["", "{}", "[]", '{"url": "http://127.0.0.1:1", "testigo": "%s"}' % T,
                                       '{"url": "https://x", "testigo": "corto"}', '{"url": "https://x", "testigo": "%s", "huella": "a"}' % T])
def test_una_conexion_estropeada_se_dice(casa, contenido):
    guardada(casa).parent.mkdir(parents=True)
    guardada(casa).write_text(contenido)
    guardada(casa).chmod(0o600)
    r = programa(casa, "comprobar")
    assert r.returncode == 1 and "vuelve a conectar" in r.stderr and T not in r.stderr


@pytest.mark.parametrize("url,motivo", [
    ("http://192.168.1.10:8472", "sin cifrar"), ("http://boveda.lan", "sin cifrar"), ("http://100.64.0.9:8472", "sin cifrar"),
    ("ftp://x", "https://"), ("https://x/otra", "https://"), ("https://a:b@x", "https://"), ("https://x:99999", "https://"), ("nada", "https://")])
def test_a_donde_no_se_manda_el_testigo(casa, url, motivo):
    r = programa(casa, "comprobar", BOVEDA_URL=url, BOVEDA_TESTIGO=T)
    assert r.returncode == 1 and motivo in r.stderr and T not in r.stderr


def test_a_tailscale_en_claro_solo_si_se_sale_por_su_tunel(monkeypatch):
    class Zocalo:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def connect(self, _): pass
        def getsockname(self): return ("100.70.0.9", 1)
    monkeypatch.setattr(M.socket, "socket", lambda *a: Zocalo())
    for salida, vale in (("100.70.0.9\nfd7a:115c:a1e0::1\n", True), ("100.88.0.1\n", False), ("", False)):
        monkeypatch.setattr(M.subprocess, "run", lambda *a, _s=salida, **k: subprocess.CompletedProcess(a, 0, _s, ""))
        assert M._no_sale_en_claro("100.64.0.9") is vale, salida
    def no_esta(*a, **k):
        raise FileNotFoundError
    monkeypatch.setattr(M.subprocess, "run", no_esta)
    assert M._no_sale_en_claro("100.64.0.9") is False


def test_el_entorno_manda_y_no_se_mezcla_con_lo_guardado(abierto, almacen, casa):
    assert programa(casa, "conectar", entrada=codigo_para(abierto, almacen)).returncode == 0
    d = json.loads(guardada(casa).read_text())
    assert "falta el testigo" in programa(casa, "comprobar", BOVEDA_URL="https://otra.example").stderr
    assert "falta BOVEDA_URL" in programa(casa, "comprobar", BOVEDA_TESTIGO=T).stderr
    assert programa(casa, "comprobar", BOVEDA_URL="${BOVEDA_URL}").returncode == 0          # una referencia sin expandir no cuenta
    guardada(casa).unlink()
    secreto = casa / "testigo"
    secreto.write_text(d["testigo"] + "\n")
    secreto.chmod(0o600)
    r = programa(casa, "comprobar", BOVEDA_URL=d["url"], BOVEDA_TESTIGO_FILE=str(secreto), BOVEDA_HUELLA=d["huella"])
    assert r.returncode == 0, r.stderr
    r = programa(casa, "comprobar", BOVEDA_URL=d["url"], BOVEDA_TESTIGO_FILE=str(secreto))  # sin huella, un certificado propio no vale
    assert r.returncode == 1 and "certificado no vale" in r.stderr


@pytest.mark.parametrize("codigo,datos", [
    (200, [{"nombre": f"eco {T}", "otro": "bvdc_" + "x" * 90}]),          # en una respuesta buena
    (502, {"error": f"eco: Bearer {T}"}),
    (502, {"error": "e" * 580 + T})])                                     # y si al recortar el error quedara medio testigo
def test_lo_que_repita_quien_contesta_sale_tapado(monkeypatch, codigo, datos):
    monkeypatch.setattr(M, "acceso", lambda: M.Acceso("https://x", T))
    monkeypatch.setattr(M, "pedir", lambda *a: (codigo, datos))
    texto = M.Servidor().atender(moderno(1, "tools/call", name="secretos"))["result"]["content"][0]["text"]
    assert "bvda_…" in texto and "tttt" not in texto and "xxxx" not in texto


# ── 3. El protocolo ──────────────────────────────────────────────────────────
def test_habla_el_protocolo_de_ahora_sin_saludo(casa):
    lista, descubre, llama, ping = sesion(casa, moderno(1, "tools/list"), moderno("d", "server/discover"),
                                          moderno(2, "tools/call", name="salud"), moderno(3, "ping"))
    for r in (lista, descubre, llama):
        assert r["result"]["resultType"] == "complete"
        assert r["result"]["_meta"]["io.modelcontextprotocol/serverInfo"] == {"name": "boveda", "version": M.VERSION}
    assert len(lista["result"]["tools"]) == 10 and lista["result"]["ttlMs"] > 0 and lista["result"]["cacheScope"] == "public"
    assert descubre["id"] == "d" and "2026-07-28" in descubre["result"]["supportedVersions"] and descubre["result"]["capabilities"] == {"tools": {}}
    assert llama["result"]["isError"] and "no está conectada" in llama["result"]["content"][0]["text"] and "ttlMs" not in llama["result"]
    assert ping["error"]["code"] == -32601                            # quitado en esa versión


@pytest.mark.parametrize("pedida,dada", [("2025-06-18", "2025-06-18"), ("2025-11-25", "2025-11-25"), ("1999-01-01", "2025-11-25"),
                                         ("2026-07-28", "2025-11-25")])
def test_habla_el_de_antes_con_saludo(casa, pedida, dada):
    r = sesion(casa, antiguo(1, "initialize", protocolVersion=pedida, capabilities={}, clientInfo={"name": "x", "version": "1"}),
               {"jsonrpc": "2.0", "method": "notifications/initialized"}, antiguo(2, "ping"), antiguo(3, "tools/list"),
               antiguo(4, "server/discover"))
    assert [x["id"] for x in r] == [1, 2, 3, 4]                        # la notificación no se contesta
    assert r[0]["result"]["protocolVersion"] == dada and "no puedes ver valores" in r[0]["result"]["instructions"].lower()
    assert r[1]["result"] == {} and set(r[2]["result"]) == {"tools"} and r[3]["error"]["code"] == -32601


def test_lo_que_no_es_una_peticion_buena(casa):
    otra = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": {**META, "io.modelcontextprotocol/protocolVersion": "1900-01-01"}}}
    sin = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}}
    r = sesion(casa, otra, sin, antiguo(3, "tools/list"), "esto no es json", [moderno(4, "tools/list")], {"jsonrpc": "2.0", "id": None, "method": "ping"},
               {"jsonrpc": "2.0", "id": True, "method": "ping"}, {"jsonrpc": "2.0", "id": 5, "result": {}}, moderno(6, "tools/call", name="revelar"),
               '{"a": "' + "x" * (M.TOPE_LINEA + 10) + '"}', moderno(7, "tools/list"))
    assert [(x["id"], x.get("error", {}).get("code")) for x in r] == [
        (1, -32022), (2, -32602), (3, -32602), (None, -32700), (None, -32600), (None, -32600), (None, -32600), (6, -32602), (None, -32600), (7, None)]
    assert r[0]["error"]["data"]["requested"] == "1900-01-01" and r[0]["error"]["data"]["supported"][0] == "2026-07-28"


@pytest.mark.parametrize("nombre,args,motivo", [
    ("secretos", {"ref": "s_../../x"}, "referencia"), ("secretos", {"otra": 1}, "no es un argumento"), ("donde_se_usa", {}, "falta «ref»"),
    ("proponer_rotacion", {"secreto": "s_0000000000000000"}, "falta «motivo»"), ("proponer_programa", {"servicio": "a", "ct": True, "ruta": "/x", "motivo": "m"}, "entero"),
    ("proponer_programa", {"servicio": "a", "ct": 1, "ruta": "/x", "motivo": "m", "mundo": "otro"}, "uno de"),
    ("proponer_programa", {"servicio": "a", "ct": 1, "ruta": "/x", "motivo": "m", "variables": ["A"] * 65}, "lista de 64"),
    ("proponer_alta", {"nombre": "a", "motivo": "m", "valor": "s3creto"}, "no es un argumento"), ("salud", [], "objeto"), ("salud", {"motivo": "x"}, "no es un argumento")])
def test_los_argumentos_se_miran_antes_de_llamar(monkeypatch, nombre, args, motivo):
    monkeypatch.setattr(M, "api", lambda *a: pytest.fail("no tenía que llamar"))
    if args == []:
        args = [1]
    r = M.Servidor().atender(moderno(1, "tools/call", name=nombre, arguments=args))["result"]
    assert r["isError"] and motivo in r["content"][0]["text"] and "s3creto" not in r["content"][0]["text"]


# ── 4. Lo mismo que la API, y nada más ───────────────────────────────────────
def test_las_herramientas_son_las_de_la_api():
    """Si la API gana un tipo o un campo, el programa tiene que ganarlo también."""
    propone = {n[len("proponer_"):]: e for n, _, lee, e, _, _ in M.HERRAMIENTAS if not lee}
    assert set(propone) == set(AG.TIPOS)
    for tipo, esquema in propone.items():
        assert set(esquema["properties"]) == set(AG.CAMPOS[tipo]) | {"motivo"}, tipo
    origen = propone["alta"]["properties"]["origen"]["properties"]
    assert tuple(origen["tipo"]["enum"]) == AG.ORIGENES and tuple(propone["alta"]["properties"]["modo"]["enum"]) == AG.MODOS_ALTA
    for nombre, *_ in M.HERRAMIENTAS:
        assert not any(x in nombre for x in ("revel", "aplic", "aprob", "valor", "rechaz"))


def test_es_un_fichero_suelto_que_vale_en_python_39():
    arbol = ast.parse(FICHERO.read_text(encoding="utf-8"), feature_version=(3, 9))
    modulos = {a.name.split(".")[0] for n in ast.walk(arbol) if isinstance(n, ast.Import) for a in n.names}
    modulos |= {n.module.split(".")[0] for n in ast.walk(arbol) if isinstance(n, ast.ImportFrom)}
    assert not any(n.level for n in ast.walk(arbol) if isinstance(n, ast.ImportFrom))
    assert modulos <= set(sys.stdlib_module_names)
    assert M.VERSION == A.VERSION                                      # el que se descarga es el de esta versión


def test_la_web_no_ejecuta_el_programa_del_agente():
    raiz = FICHERO.parent.parent
    for f in raiz.rglob("*.py"):
        if f.parent == FICHERO.parent:
            continue
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            nombres = [a.name for a in n.names] if isinstance(n, (ast.Import, ast.ImportFrom)) else []
            assert "boveda_mcp" not in nombres and "cliente" not in (getattr(n, "module", None) or "").split("."), f.name


def test_sin_argumentos_en_una_terminal_o_con_uno_raro_se_explica(casa):
    r = programa(casa, "aplicar")
    assert r.returncode == 2 and "conectar" in r.stderr and r.stdout == ""
    assert programa(casa, "--version").stdout.strip() == f"boveda-mcp {M.VERSION}"


# ── 5. La web lo ofrece ──────────────────────────────────────────────────────
def test_se_descarga_de_la_web_y_la_pagina_da_su_huella(web, abierto):
    r = web.get("/agentes/cliente")
    assert r.data == FICHERO.read_bytes() and "boveda-mcp.py" in r.headers["Content-Disposition"]
    pagina = web.get("/agentes/conectar").get_data(as_text=True)
    assert hashlib.sha256(FICHERO.read_bytes()).hexdigest() in pagina
    assert f"https://raw.githubusercontent.com/GGARRIDO-HOME/boveda/v{A.VERSION}/boveda/cliente/boveda_mcp.py" in pagina


@pytest.mark.parametrize("origen", ["https://git.empresa.es/x/boveda.git", "https://github.com.malo.es/a/b.git", "/srv/boveda.git", ""])
def test_si_el_origen_no_es_github_solo_se_descarga_de_aqui(web, abierto, app_pimienta, origen):
    app_pimienta.config["BOVEDA"].origen_repo = origen
    pagina = web.get("/agentes/conectar").get_data(as_text=True)
    assert "raw.githubusercontent.com" not in pagina and "Descargarlo de aquí" in pagina


def test_descargarlo_pide_entrar(estado, doble, reloj, desbloqueo_simulado):
    app = create_app(hacer_config(estado, acceso="clave", frente="proxy", url="https://boveda.ejemplo.org"), motor=doble, reloj=reloj)
    n = Navegador(app)
    assert n.get("/agentes/cliente").status_code == 302
