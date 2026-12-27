"""0.10.0: un agente propone dar de alta un secreto que ya está en una máquina.

Hasta ahora, guardar una clave que vivía en un fichero (la de cifrado de un servicio, el almacén de firma de una app)
obligaba al dueño a sacarla por un terminal y pegarla en la web. Ahora el agente dice dónde está, el dueño lo revisa y la
bóveda lee el valor: ni el agente, ni la página, ni la respuesta de la API lo ven.
"""
import base64
import re

import pytest
import yaml

from boveda import agentes as AG
from boveda.conectores import operaciones as op
from boveda.motor import adopcion as AD
from boveda.motor import huellas as H
from conftest import Navegador
from tests.test_motor_adopcion import Ssh, _con_ssh, juguete  # noqa: F401 - fixture

BASE = "/api/agente/v1"
PIM = b"pimienta-de-juguete"
VALOR = "v4lor-que-no-sale-nunca"
BINARIO = bytes(range(256)) * 4
ORIGEN = {"ct": 201, "tipo": "env_key", "fichero": "/opt/tienda/server.env", "clave": "STORAGE_KEY"}
ALTA = {"nombre": "tienda_storage_key", "modo": "no_rotar", "nota": "Cifra la base. No cambiar.", "origen": ORIGEN}


# ── el motor: leer sin enseñar ───────────────────────────────────────────────
class Nodo:
    """La orden forzada, de juguete: solo `leer_adoptar`."""

    def __init__(self, ficheros):
        self.ficheros = ficheros

    def lugar(self, ct):
        return op.Lugar("nodo5", str(ct))

    def leer_adoptar(self, lugar, ruta):
        if ruta not in self.ficheros:
            raise op.NoExiste("no")
        return self.ficheros[ruta]


@pytest.fixture
def nodo(monkeypatch):
    n = Nodo({"/a.env": f"X=1\nK={VALOR}\n".encode(), "/bin.ks": BINARIO, "/tok": f"{VALOR}\n".encode(),
              "/varias": b"uno\ndos\n", "/vacio": b"", "/ref": b"${SECRET:otro}\n",
              "/b.gradle": f"android {{\n  storePassword '{VALOR}'\n}}\n".encode()})
    monkeypatch.setattr(AD, "_transporte_orden", lambda: n)
    monkeypatch.setattr(H, "cargar_pimienta", lambda ruta=None: PIM)
    return n


@pytest.mark.parametrize("tipo, ruta, clave, valor", [
    ("env_key", "/a.env", "K", VALOR), ("entrecomillado", "/b.gradle", "storePassword", VALOR),
    ("fichero", "/tok", "", VALOR), ("fichero_b64", "/bin.ks", "", base64.b64encode(BINARIO).decode())])
def test_la_huella_es_la_del_valor_y_el_valor_no_sale(nodo, tipo, ruta, clave, valor):
    r = AD.huella_de_captura("201", ruta, clave, "services", tipo)
    assert r == {"ok": True, "huella": H.hp(valor, PIM), "longitud": len(valor)}


@pytest.mark.parametrize("tipo, ruta, clave, motivo", [
    ("fichero", "/varias", "", "varias líneas"), ("fichero", "/bin.ks", "", "no es texto"),
    ("fichero", "/ref", "", "referencia"), ("fichero_b64", "/vacio", "", "vacío"),
    ("fichero", "/no-esta", "", "NOACCESIBLE"), ("entrecomillado", "/b.gradle", "keyPassword", "NOENCONTRADO"),
    ("entrecomillado", "/b.gradle", "x y", "no válidos"), ("env_key", "/a.env", "", "no válidos"),
    ("docker_json", "/a.env", "K", "desconocida")])
def test_lo_que_no_se_puede_guardar_se_dice_sin_el_valor(nodo, tipo, ruta, clave, motivo):
    r = AD.huella_de_captura("201", ruta, clave, "services", tipo)
    assert not r["ok"] and motivo in r["motivo"] and "huella" not in r
    assert VALOR not in str(r)


def test_un_fichero_grande_no_entra(nodo):
    nodo.ficheros["/bin.ks"] = b"x" * (AD.MAX_BINARIO + 1)
    assert "KiB" in AD.huella_de_captura("201", "/bin.ks", "", "services", "fichero_b64")["motivo"]


@pytest.mark.parametrize("texto, valor, error", [
    ("storePassword 'abc'", "abc", None), ('storePassword = "abc"', "abc", None), ('{"storePassword": "abc"}', "abc", None),
    ("storePassword 'abc'\n  storePassword 'abc'", "abc", None),            # dos veces el mismo: no hay duda
    ("storePassword 'abc'\nstorePassword 'xyz'", None, "distintos"),        # no se elige uno
    ("// storePassword 'viejo'\nstorePassword 'abc'", "abc", None),         # el comentado no cuenta
    ('storePassword "${props.pass}"', None, "tal cual"), (r'storePassword "a\"b"', None, "tal cual"),
    ("miStorePassword 'no'", None, "NOENCONTRADO"), ("storePassword ''", None, "NOENCONTRADO")])
def test_el_valor_entre_comillas_no_se_adivina(texto, valor, error):
    v, e = AD.valor_entrecomillado(texto, "storePassword")
    assert v == valor and (e is None if error is None else error in e)


def test_por_ssh_lee_lo_mismo(juguete, monkeypatch):  # noqa: F811
    ssh = _con_ssh(monkeypatch, Ssh({"pct exec 917": base64.b64encode(BINARIO).decode() + "\n"}))
    r = AD.capturar_una(("ks", "917", "fichero_b64", "/opt/app/k.keystore", "services"))
    assert r == ("ks", base64.b64encode(BINARIO).decode(), "services", None)
    assert f"head -c {AD.MAX_BINARIO + 1} " in ssh.llamadas[0][2], "no se lee un fichero enorme entero"
    _con_ssh(monkeypatch, Ssh({"pct exec 917": "aviso del sistema\n"}))
    assert "base64" in AD.capturar_una(("ks", "917", "fichero_b64", "/k", "services"))[3]
    _con_ssh(monkeypatch, Ssh({"pct exec 917": f"storePassword '{VALOR}'\n"}))
    assert AD.capturar_una(("p", "917", "entrecomillado", "/b.gradle", "storePassword", "services"))[1] == VALOR


def test_las_formas_de_leer_son_las_mismas_en_la_web_y_en_el_motor():
    assert AG.ORIGENES == AD.TIPOS_ALTA and AG.ORIGENES_CON_CLAVE == AD.TIPOS_CON_CLAVE
    assert AG.CLAVES_ORIGEN["env_key"].pattern == AD.VAR_OK.pattern
    assert AG.CLAVES_ORIGEN["entrecomillado"].pattern == AD.CLAVE_COMILLAS_OK.pattern


# ── la API: el agente propone ────────────────────────────────────────────────
@pytest.fixture
def owner(app_pimienta):
    n = Navegador(app_pimienta)
    n.get("/salud")
    assert n.desbloquear().status_code == 302
    return n


@pytest.fixture
def tok(app_pimienta):
    return app_pimienta.extensions["boveda"]["agentes"].crear_testigo("orquestador", "proponer")[1]


def pedir(app, tok, datos, tipo="alta"):
    return app.test_client().post(f"{BASE}/propuestas", json={"tipo": tipo, "motivo": "respaldo", "datos": datos},
                                  headers={"Authorization": f"Bearer {tok}"})


def test_proponer_no_lee_la_maquina(app_pimienta, tok, doble):
    r = pedir(app_pimienta, tok, ALTA)
    assert r.status_code == 201 and set(r.get_json()) == {"id", "tipo", "estado", "hash"}
    assert not [x for x in doble.llamadas if x[0] in ("huella_captura", "capturar")], "la API sería un oráculo de ficheros"


@pytest.mark.parametrize("cambio", [
    {"nombre": "Con Espacios"}, {"nombre": "api_token"}, {"modo": "postgres"}, {"valor": "x"}, {"nota": "dos\nlíneas"},
    {"nota": "oculto\u200b"}, {"nota": "x" * 501}, {"origen": []}, {"origen": {**ORIGEN, "valor": "x"}},
    {"origen": {**ORIGEN, "tipo": "docker_json"}}, {"origen": {**ORIGEN, "fichero": "/opt/../etc/shadow"}},
    {"origen": {**ORIGEN, "fichero": "/opt/ñ"}}, {"origen": {**ORIGEN, "clave": ""}}, {"origen": {**ORIGEN, "ct": "n5"}},
    {"origen": {"ct": 201, "tipo": "fichero", "fichero": "/x", "clave": "SOBRA"}}])
def test_un_alta_mal_formada_se_rechaza(app_pimienta, tok, cambio):
    assert pedir(app_pimienta, tok, {**ALTA, **cambio}).status_code == 400


def test_una_maquina_prohibida_no_es_un_origen(app_pimienta, tok):
    """Un agente que escribe en su máquina no propone guardar lo que él mismo escribe."""
    app_pimienta.config["BOVEDA"].agentes_prohibidos = frozenset({"201"})
    assert pedir(app_pimienta, tok, ALTA).status_code == 403
    app_pimienta.config["BOVEDA"].agentes_prohibidos = None
    assert pedir(app_pimienta, tok, ALTA).status_code == 503
    sin = {k: v for k, v in ALTA.items() if k != "origen"}
    assert pedir(app_pimienta, tok, sin).status_code == 201, "sin origen no hay máquina que mirar"


# ── la web: el dueño decide ──────────────────────────────────────────────────
def abrir(owner, pid):
    html = owner.get(f"/propuestas/{pid}").get_data(as_text=True)
    return html, re.search(r'name="hash" value="([0-9a-f]{64})"', html).group(1)


def aprobar(owner, pid, **campos):
    html, h = abrir(owner, pid)
    assert "Aprobar y ver qué cambia" in html
    return owner.post(f"/propuestas/{pid}/aprobar", {"hash": h, "seguir": "1", **campos})


def confirmar(owner, pid, html):
    return owner.post(f"/propuestas/{pid}/aplicar",
                      {"pendiente": re.search(r'name="pendiente" value="([^"]+)"', html).group(1)})


def test_de_punta_a_punta_sin_que_nadie_vea_el_valor(owner, app_pimienta, tok, doble):
    pid = pedir(app_pimienta, tok, ALTA).get_json()["id"]
    inicio = owner.get("/").get_data(as_text=True)
    assert "orquestador propone: guardar el secreto «tienda_storage_key»" in inicio
    html, _ = abrir(owner, pid)
    assert "la variable STORAGE_KEY de /opt/tienda/server.env (CT 201)" in html
    antes = doble.texto_mapa
    r = aprobar(owner, pid)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "ya lo ha encontrado" in html and doble.texto_mapa == antes, html[-500:]
    r = confirmar(owner, pid, html)
    assert r.status_code == 200 and "guardado en el vault" in r.get_data(as_text=True)
    e = yaml.safe_load(doble.texto_mapa)["services"]["tienda_storage_key"]
    assert e["captura"] == ["201", "env_key", "/opt/tienda/server.env", "STORAGE_KEY", "services"]
    assert e["origen"]["huella"] and e["rotacion"] == "no_rotar" and e["destinos"] == [] and e["nota"] == ALTA["nota"]
    assert ("capturar", 201, "tienda_storage_key") in doble.llamadas and "TIENDA_STORAGE_KEY" in doble.vault["services"]
    assert app_pimienta.extensions["boveda"]["agentes"].propuesta(pid)["estado"] == "aplicada"


def test_un_fichero_en_base64_no_lleva_clave_y_dice_como_recuperarlo(owner, app_pimienta, tok, doble):
    datos = {"nombre": "tienda_keystore", "origen": {"ct": 201, "tipo": "fichero_b64", "fichero": "/opt/tienda/k.ks"}}
    pid = pedir(app_pimienta, tok, datos).get_json()["id"]
    html = aprobar(owner, pid).get_data(as_text=True)
    assert "base64 -d" in html
    confirmar(owner, pid, html)
    e = yaml.safe_load(doble.texto_mapa)["services"]["tienda_keystore"]
    assert e["captura"] == ["201", "fichero_b64", "/opt/tienda/k.ks", "services"] and e["rotacion"] == "externa"


def test_si_la_captura_falla_no_queda_nada_a_medias(owner, app_pimienta, tok, doble):
    pid = pedir(app_pimienta, tok, ALTA).get_json()["id"]
    html = aprobar(owner, pid).get_data(as_text=True)
    antes = doble.texto_mapa
    doble.fallar["capturar"] = "HUELLA≠ tienda_storage_key"
    assert confirmar(owner, pid, html).status_code >= 400
    assert yaml.safe_load(doble.texto_mapa) == yaml.safe_load(antes)
    assert app_pimienta.extensions["boveda"]["agentes"].propuesta(pid)["estado"] == "aprobada"


def test_si_no_se_puede_leer_se_dice_y_no_se_ofrece_aplicar(owner, app_pimienta, tok, doble):
    pid = pedir(app_pimienta, tok, ALTA).get_json()["id"]
    doble.fallar["huella_captura"] = "fuera de las carpetas permitidas"
    r = aprobar(owner, pid)
    html = r.get_data(as_text=True)
    assert r.status_code == 409 and "carpetas permitidas" in html and 'name="pendiente"' not in html


def test_un_fichero_que_no_existe_se_dice_en_claro(owner, app_pimienta, tok, doble):
    pid = pedir(app_pimienta, tok, ALTA).get_json()["id"]
    doble.fallar["huella_captura"] = "NOACCESIBLE"
    html = aprobar(owner, pid).get_data(as_text=True)
    assert "no existe o no se puede leer" in html and "NOACCESIBLE" not in html


def test_avisa_si_ese_valor_ya_esta_guardado(owner, app_pimienta, tok, doble):
    pid = pedir(app_pimienta, tok, ALTA).get_json()["id"]
    huellas = doble.huellas()
    repetida = next(iter(huellas["agujas"]))
    doble.huellas_guest = {("201", ORIGEN["fichero"], ORIGEN["clave"]): repetida}
    html = aprobar(owner, pid).get_data(as_text=True)
    assert f"ya está guardado en {huellas['agujas'][repetida]}" in html


def test_sin_origen_el_valor_lo_pone_el_dueno(owner, app_pimienta, tok, doble):
    pid = pedir(app_pimienta, tok, {k: v for k, v in ALTA.items() if k != "origen"}).get_json()["id"]
    html, _ = abrir(owner, pid)
    assert "lo pones tú al aceptarla" in html and 'name="valor"' in html
    html = aprobar(owner, pid, origen="pegado", valor=VALOR).get_data(as_text=True)
    assert VALOR not in html
    assert confirmar(owner, pid, html).status_code == 200
    assert doble.vault["services"]["TIENDA_STORAGE_KEY"] == VALOR
    assert "captura" not in yaml.safe_load(doble.texto_mapa)["services"]["tienda_storage_key"]


def test_si_la_maquina_pasa_a_estar_prohibida_no_se_aplica(owner, app_pimienta, tok, doble):
    pid = pedir(app_pimienta, tok, ALTA).get_json()["id"]
    html = aprobar(owner, pid).get_data(as_text=True)
    app_pimienta.config["BOVEDA"].agentes_prohibidos = frozenset({"201"})
    assert confirmar(owner, pid, html).status_code == 403
    assert not [x for x in doble.llamadas if x[0] == "capturar"]


def test_una_propuesta_con_un_valor_del_vault_sale_en_rojo(owner, app_pimienta, tok, doble):
    valor = doble.vault["services"]["API_TOKEN"]
    pid = pedir(app_pimienta, tok, {**ALTA, "nota": f"era {valor}"}).get_json()["id"]
    inicio = owner.get("/").get_data(as_text=True)
    assert "Sospechosa" in inicio and valor not in inicio
    html, = [owner.get(f"/propuestas/{pid}").get_data(as_text=True)]
    assert "Aprobar" not in html.split("Huella de lo que apruebas")[1].split("Rechazar")[0].split("<form")[-1] and valor not in html


# ── quedarse con el valor de la máquina, también en un fichero suelto ────────
def _suelto(doble, seccion="services"):
    doble.texto_mapa = doble.texto_mapa.replace(
        "    panel: https://ejemplo.invalid/tokens\n", "    panel: https://ejemplo.invalid/tokens\n"
        "    origen: {ct: 201, fichero_real: /opt/ci/token, clave: '-', huella: abcdef0123}\n"
        f'    captura: ["201", "fichero", "/opt/ci/token", "{seccion}"]\n', 1)
    doble.cambiados = {"201": {"api_token": "f" * 16}}
    doble.huellas_guest = {("201", "/opt/ci/token", ""): "f" * 16}


def test_un_token_en_un_fichero_suelto_se_puede_elegir(abierto, doble):
    _suelto(doble)
    html = abierto.get("/maquinas/201/cambiados").get_data(as_text=True)
    assert 'name="quedarse" value="api_token"' in html and "/opt/ci/token" in html
    r = abierto.post("/maquinas/201/cambiados", {"quedarse": "api_token", "huella_api_token": "f" * 16})
    assert r.status_code == 303, r.get_data(as_text=True)[-400:]
    assert yaml.safe_load(doble.texto_mapa)["services"]["api_token"]["origen"]["huella"] == "f" * 16


def test_uno_de_infrastructure_sigue_yendo_por_la_consola(abierto, doble, monkeypatch):
    _suelto(doble, "infrastructure")
    comparar = doble.comparar_maquina

    def de_infra(ct):
        r, info = comparar(ct)
        for s in info["secretos"]:
            s["seccion"] = "infrastructure"
        return r, info
    monkeypatch.setattr(doble, "comparar_maquina", de_infra)
    html = abierto.get("/maquinas/201/cambiados").get_data(as_text=True)
    assert 'name="quedarse"' not in html and "desde la consola" in html
    r = abierto.post("/maquinas/201/cambiados", {"quedarse": "api_token", "huella_api_token": "f" * 16})
    assert r.status_code == 400


# ── el proceso hijo recibe la forma de leer ──────────────────────────────────
def test_la_forma_de_leer_llega_al_hijo(nodo, monkeypatch, capsys):
    import io
    import json
    import types

    from boveda.motor.paquete import MotorPaquete
    pedidos = []
    m = types.SimpleNamespace(_mod=lambda *a: list(a), _correr=lambda args, entrada, tiempo: (
        pedidos.append(entrada), types.SimpleNamespace(texto="{}"))[1])
    MotorPaquete.huella_captura(m, 201, "/bin.ks", "", "services", "fichero_b64")
    monkeypatch.setattr("sys.stdin", io.StringIO(pedidos[0].decode()))
    assert AD.main(["--huella"]) == 0
    assert json.loads(capsys.readouterr().out)["huella"] == H.hp(base64.b64encode(BINARIO).decode(), PIM)


def test_comparar_da_la_ruta_de_un_fichero_suelto(nodo, juguete, monkeypatch):  # noqa: F811
    monkeypatch.setattr(AD, "_mapa", lambda: {"services": {
        "suelto": {"origen": {"huella": "0" * 16}, "captura": ["201", "fichero", "/tok", "services"]},
        "ks": {"origen": {"huella": H.hp(base64.b64encode(BINARIO).decode(), PIM)},
               "captura": ["201", "fichero_b64", "/bin.ks", "services"]}}})
    s = {x["nombre"]: x for x in AD.comparar_ct("201")["secretos"]}
    assert (s["suelto"]["ruta"], s["suelto"]["estado"], s["suelto"]["huella_nueva"]) == ("/tok", "distinta", H.hp(VALOR, PIM))
    assert (s["ks"]["ruta"], s["ks"]["estado"]) == ("/bin.ks", "igual")
