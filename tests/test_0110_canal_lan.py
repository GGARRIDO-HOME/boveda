"""0.11.0: un agente se conecta por la red local, sin Tailscale.

Lo que faltaba: el canal de agentes solo aceptaba una IP de Tailscale, y por la dirección de la web la puerta de usuario y
contraseña (la de Docker y la de un proxy) contestaba 403 a la API aunque el testigo fuera bueno. Sin Tailscale no entraba
ningún agente. Aquí el canal se abre de verdad: TLS, sockets y dos «máquinas» (127.0.0.1 y 127.0.0.2, que en Linux son
direcciones de origen distintas)."""
import base64
import hashlib
import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time

import pytest

from boveda import agentes as AG
from boveda import canal_lan as CL
from boveda import redes as R
from boveda.app import create_app
from boveda.config import Config, ErrorConfig
from boveda.seguridad import EntradaInvalida
from conftest import Navegador, hacer_config

API = "/api/agente/v1"
UNA, OTRA = "127.0.0.1", "127.0.0.2"


@pytest.fixture
def lan(monkeypatch):
    """Las direcciones de loopback, como si fueran la red local."""
    monkeypatch.setattr(R, "REDES_LOCALES", (*R.REDES_LOCALES, ipaddress.ip_network("127.0.0.0/8")))


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind((UNA, 0))
        return s.getsockname()[1]


@pytest.fixture
def gestor(app_pimienta, lan):
    g = app_pimienta.extensions["boveda"]["canal_lan"]
    yield g
    g.parar()


@pytest.fixture
def abierto(gestor):
    gestor.abrir(f"{UNA}:{_puerto_libre()}")
    return gestor


@pytest.fixture
def almacen(app_pimienta):
    return app_pimienta.extensions["boveda"]["agentes"]


def _direccion(gestor) -> tuple:
    host, _, puerto = gestor.estado()["direccion"].rpartition(":")
    return host, int(puerto)


def pedir(gestor, metodo, ruta, *, token=None, cuerpo=None, desde=UNA, cabeceras=None, huella=None):
    """Una petición como la de un agente: TLS, la huella comprobada y desde la IP que se diga. -> (código, json)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    c = http.client.HTTPSConnection(*_direccion(gestor), context=ctx, timeout=10, source_address=(desde, 0))
    try:
        c.connect()
        assert hashlib.sha256(c.sock.getpeercert(binary_form=True)).hexdigest() == (huella or gestor.estado()["huella"])
        cab = {**({"Authorization": f"Bearer {token}"} if token else {}), **(cabeceras or {})}
        datos = None if cuerpo is None else json.dumps(cuerpo)
        c.request(metodo, ruta, body=datos, headers={**cab, **({"Content-Type": "application/json"} if datos else {})})
        r = c.getresponse()
        texto = r.read()
        return r.status, (json.loads(texto) if texto[:1] in (b"{", b"[") else texto)
    finally:
        c.close()


def leer_codigo(texto) -> dict:
    assert texto.startswith("bvdc_")
    crudo = texto[5:]
    return json.loads(base64.urlsafe_b64decode(crudo + "=" * (-len(crudo) % 4)))


def conectar(gestor, almacen, desde=(UNA,), nombre="agente-lan", alcance="proponer") -> str:
    e = gestor.estado()
    _, texto = almacen.crear_codigo(nombre, alcance, list(desde), "https://" + e["direccion"], e["huella"])
    d = leer_codigo(texto)
    codigo, r = pedir(gestor, "POST", f"{API}/conectar", cuerpo={"secreto": d["secreto"]}, huella=d["huella"])
    assert codigo == 201, r
    return r["testigo"]


# ── 1. De punta a punta ──────────────────────────────────────────────────────
def test_un_agente_se_conecta_y_propone_por_la_red_local(app_pimienta, abierto, almacen):
    token = conectar(abierto, almacen)
    assert pedir(abierto, "GET", f"{API}/salud", token=token)[0] == 200
    codigo, p = pedir(abierto, "POST", f"{API}/propuestas", token=token,
                      cuerpo={"tipo": "alta", "datos": {"nombre": "clave_nueva"}, "motivo": "hace falta"})
    assert codigo == 201 and p["estado"] == "pendiente"
    lineas = app_pimienta.extensions["boveda"]["auditoria"].leer()
    alta = next(x for x in lineas if x["accion"] == "agente-conectado")
    assert alta["maquina"] == UNA and alta["nombre"] == "agente-lan"
    assert any(x["accion"] == "api-agente" and x.get("maquina") == UNA and x["codigo"] == 201 for x in lineas)
    todo = json.dumps(lineas) + almacen.fichero.read_text()
    assert token not in todo                              # ni el registro ni el estado tienen el testigo


def test_la_web_de_las_personas_no_esta_en_el_canal(abierto, almacen):
    token = conectar(abierto, almacen)
    for ruta in ("/", "/agentes", "/entrar", "/desbloquear", "/static/estilo.css"):
        assert pedir(abierto, "GET", ruta, token=token)[0] == 404, ruta
    for ruta in ("/api/agente/../desbloquear", "/api/agente/%2e%2e/salud", "/api/agente//x", "https://otro/salud"):
        assert pedir(abierto, "GET", ruta, token=token)[0] == 404, ruta


def test_el_envoltorio_solo_deja_pasar_la_api_y_pone_el_la_marca():
    """Sin la segunda barrera de la aplicación: el filtro del propio canal."""
    visto = []

    def app(environ, start_response):
        visto.append((environ["PATH_INFO"], environ["boveda.canal"], environ["boveda.lan"]))
        start_response("200 OK", [])
        return [b""]
    codigos = []
    for ruta in ("/", "/agentes", "/api/agente", "/api/otra", f"{API}/salud"):
        CL.CanalLan(app)({"PATH_INFO": ruta, "REMOTE_ADDR": UNA}, lambda estado, _c: codigos.append(estado[:3]))
    assert codigos == ["404"] * 4 + ["200"] and visto == [(f"{API}/salud", "agentes", UNA)]


def test_sin_testigo_o_con_cabeceras_inventadas_no_entra(abierto, almacen):
    conectar(abierto, almacen)
    assert pedir(abierto, "GET", f"{API}/salud")[0] == 401
    cab = {"Tailscale-User-Login": "ana@", "boveda.lan": UNA, "X-Forwarded-For": UNA}
    assert pedir(abierto, "GET", f"{API}/salud", cabeceras=cab)[0] == 401


# ── 2. Quién puede llamar ────────────────────────────────────────────────────
def test_a_quien_no_esta_en_la_lista_no_se_le_contesta(abierto, almacen):
    with pytest.raises((OSError, http.client.HTTPException)):         # sin agentes: a nadie
        pedir(abierto, "GET", f"{API}/salud")
    token = conectar(abierto, almacen)
    with pytest.raises((OSError, http.client.HTTPException)):         # la otra máquina, ni con el testigo bueno
        pedir(abierto, "GET", f"{API}/salud", token=token, desde=OTRA)
    assert OTRA in [x["ip"] for x in abierto.estado()["fuera"]]       # y la página lo enseña
    assert pedir(abierto, "GET", f"{API}/salud", token=token)[0] == 200


def test_el_testigo_de_una_maquina_no_vale_en_otra_que_tambien_entra(app_pimienta, abierto, almacen):
    de_una = conectar(abierto, almacen, nombre="una")
    e = abierto.estado()
    _, texto = almacen.crear_codigo("otra", "leer", [OTRA], "https://" + e["direccion"], e["huella"])
    _, r = pedir(abierto, "POST", f"{API}/conectar", cuerpo={"secreto": leer_codigo(texto)["secreto"]}, desde=OTRA)
    assert pedir(abierto, "GET", f"{API}/salud", token=r["testigo"], desde=OTRA)[0] == 200
    assert pedir(abierto, "GET", f"{API}/salud", token=de_una, desde=OTRA)[0] == 403
    lineas = app_pimienta.extensions["boveda"]["auditoria"].leer()
    assert any(x["accion"] == "api-agente" and x["codigo"] == 403 and x["quien"] == "agente:una" and x["maquina"] == OTRA
               for x in lineas)                                       # se sabe qué testigo y desde dónde


def test_el_testigo_de_la_red_local_no_vale_por_otro_camino(app_pimienta, abierto, almacen):
    token = conectar(abierto, almacen)
    cab = {"Authorization": f"Bearer {token}"}
    c = app_pimienta.test_client()
    assert c.get(f"{API}/salud", headers=cab).status_code == 403                                       # la web
    assert c.get(f"{API}/salud", headers=cab, environ_overrides={"boveda.canal": "agentes", "boveda.nodo": "x"}
                 ).status_code == 403                                                                   # Tailscale
    _, suelto = almacen.crear_testigo("a-mano", "leer")
    assert pedir(abierto, "GET", f"{API}/salud", token=suelto)[0] == 403         # y uno sin lista no entra por la red local
    assert c.get(f"{API}/salud", headers={"Authorization": f"Bearer {suelto}"}).status_code == 200


def test_revocar_cierra_la_puerta_en_el_acto(abierto, almacen):
    token = conectar(abierto, almacen)
    assert almacen.admite(UNA)
    almacen.revocar_testigo(almacen.testigos()[0]["id"])
    assert not almacen.admite(UNA)
    with pytest.raises((OSError, http.client.HTTPException)):
        pedir(abierto, "GET", f"{API}/salud", token=token)


# ── 3. El código ─────────────────────────────────────────────────────────────
def test_el_codigo_vale_una_vez(abierto, almacen):
    e = abierto.estado()
    _, texto = almacen.crear_codigo("uno", "leer", [UNA], "https://" + e["direccion"], e["huella"])
    d = leer_codigo(texto)
    assert d["url"] == "https://" + e["direccion"] and d["huella"] == e["huella"]
    assert d["secreto"] not in almacen.fichero.read_text()
    assert pedir(abierto, "POST", f"{API}/conectar", cuerpo={"secreto": d["secreto"]})[0] == 201
    assert pedir(abierto, "POST", f"{API}/conectar", cuerpo={"secreto": d["secreto"]})[0] == 401
    assert [t["nombre"] for t in almacen.testigos()] == ["uno"] and almacen.codigos() == []


def test_el_codigo_caduca_y_con_el_la_maquina(almacen, lan, reloj):
    _, texto = almacen.crear_codigo("uno", "leer", [UNA], "https://x:1", "h")
    assert almacen.admite(UNA) and almacen.codigos()[0]["minutos"] == 15
    reloj.avanzar(AG.VIDA_CODIGO_S)
    assert not almacen.admite(UNA) and almacen.codigos() == []
    assert almacen.canjear(leer_codigo(texto)["secreto"], UNA) is None


def test_desde_otra_maquina_el_codigo_ni_vale_ni_se_gasta(almacen, lan):
    s = leer_codigo(almacen.crear_codigo("uno", "leer", [UNA], "https://x:1", "h")[1])["secreto"]
    assert almacen.canjear(s, OTRA) is None
    assert almacen.canjear(s, None) is None                          # el de la red local no vale por la web
    assert almacen.canjear("x" * 43, UNA) is None
    assert almacen.canjear(s, UNA)[0]["desde"] == [UNA]
    w = leer_codigo(almacen.crear_codigo("dos", "leer", [], "https://x", "")[1])
    assert "huella" not in w
    assert almacen.canjear(w["secreto"], UNA) is None                # ni al revés
    assert "desde" not in almacen.canjear(w["secreto"], None)[0]


def test_dos_canjes_a_la_vez_dan_un_solo_testigo(almacen, lan):
    s = leer_codigo(almacen.crear_codigo("uno", "leer", [UNA], "https://x:1", "h")[1])["secreto"]
    salida, listos = [], threading.Barrier(6)

    def uno():
        listos.wait()
        salida.append(almacen.canjear(s, UNA))
    hilos = [threading.Thread(target=uno) for _ in range(6)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert len([x for x in salida if x]) == 1 and len(almacen.testigos()) == 1


def test_un_codigo_nuevo_sustituye_al_del_mismo_nombre_y_se_puede_anular(almacen, lan):
    viejo = leer_codigo(almacen.crear_codigo("uno", "leer", [UNA], "https://x:1", "h")[1])["secreto"]
    x, texto = almacen.crear_codigo("uno", "leer", [UNA], "https://x:1", "h")
    assert almacen.canjear(viejo, UNA) is None and len(almacen.codigos()) == 1
    almacen.anular_codigo(x["id"])
    assert almacen.canjear(leer_codigo(texto)["secreto"], UNA) is None and not almacen.admite(UNA)
    with pytest.raises(AG.NoEncontrado):
        almacen.anular_codigo(x["id"])


def test_limites_del_codigo(almacen, lan):
    almacen.crear_testigo("ya-esta", "leer")
    for nombre, alcance in (("ya-esta", "leer"), ("Mal Nombre", "leer"), ("bien", "todo")):
        with pytest.raises(EntradaInvalida):
            almacen.crear_codigo(nombre, alcance, [UNA], "https://x:1", "h")
    for i in range(AG.MAX_CODIGOS):
        almacen.crear_codigo(f"n{i}", "leer", [UNA], "https://x:1", "h")
    with pytest.raises(EntradaInvalida, match="códigos sin usar"):
        almacen.crear_codigo("uno-mas", "leer", [UNA], "https://x:1", "h")


@pytest.mark.parametrize("cuerpo", [None, {}, {"secreto": 3}, {"secreto": "corto"}, {"secreto": "x" * 43, "mas": 1}, ["x"]])
def test_conectar_mal_pedido(app_pimienta, almacen, cuerpo):
    r = app_pimienta.test_client().post(f"{API}/conectar", json=cuerpo)
    assert r.status_code in (400, 401) and "error" in r.get_json() and almacen.testigos() == []


def test_conectar_tiene_tope_de_intentos(app_pimienta):
    c = app_pimienta.test_client()
    codigos = [c.post(f"{API}/conectar", json={"secreto": "x" * 43}).status_code for _ in range(AG.PETICIONES_POR_MIN + 1)]
    assert set(codigos[:-1]) == {401} and codigos[-1] == 429


# ── 4. Sin Tailscale: Docker y un proxy (acceso por contraseña) ──────────────
@pytest.fixture
def con_clave(estado, doble, reloj, desbloqueo_simulado):
    return create_app(hacer_config(estado, acceso="clave", frente="proxy", url="https://boveda.ejemplo.org"),
                      motor=doble, reloj=reloj)


def test_con_acceso_por_contrasena_un_agente_entra_con_su_testigo(con_clave):
    """El fallo: hasta la 0.10.0, 403 aunque el testigo fuera bueno."""
    almacen, c = con_clave.extensions["boveda"]["agentes"], con_clave.test_client()
    secreto = leer_codigo(almacen.crear_codigo("de-fuera", "leer", [], "https://boveda.ejemplo.org", "")[1])["secreto"]
    r = c.post(f"{API}/conectar", json={"secreto": secreto})
    assert r.status_code == 201
    cab = {"Authorization": f"Bearer {r.get_json()['testigo']}"}
    assert c.get(f"{API}/salud", headers=cab).status_code == 200
    assert c.get(f"{API}/salud").status_code == 401
    assert not r.headers.getlist("Set-Cookie")


@pytest.mark.parametrize("ruta", ["/agentes", "/secretos", "/api/agente/../agentes", "/api/agente/v1/no-existe", "/sesion/estado"])
def test_con_acceso_por_contrasena_el_testigo_no_abre_nada_mas(con_clave, ruta):
    _, token = con_clave.extensions["boveda"]["agentes"].crear_testigo("x", "proponer")
    r = con_clave.test_client().get(ruta, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code in (302, 403)
    if r.status_code == 302:
        assert r.headers["Location"].endswith("/entrar")


def test_si_ademas_se_exige_login_de_tailscale_la_api_tambien(estado, doble, reloj, desbloqueo_simulado):
    app = create_app(hacer_config(estado, acceso="clave", logins=("ana@",)), motor=doble, reloj=reloj)
    _, token = app.extensions["boveda"]["agentes"].crear_testigo("x", "leer")
    cab = {"Authorization": f"Bearer {token}"}
    assert app.test_client().get(f"{API}/salud", headers=cab).status_code == 403
    assert app.test_client().get(f"{API}/salud", headers={**cab, "Tailscale-User-Login": "ana@"}).status_code == 200


# ── 5. El servidor aguanta ───────────────────────────────────────────────────
def _tcp(gestor, desde=UNA):
    return socket.create_connection(_direccion(gestor), timeout=10, source_address=(desde, 0))


def test_quien_conecta_y_calla_no_para_a_los_demas(abierto, almacen):
    token = conectar(abierto, almacen)
    mudos = [_tcp(abierto) for _ in range(3)]                        # abren y no saludan
    try:
        antes = time.monotonic()
        assert pedir(abierto, "GET", f"{API}/salud", token=token)[0] == 200
        assert time.monotonic() - antes < 5
    finally:
        [m.close() for m in mudos]


def test_hay_tope_por_maquina_y_se_recupera(abierto, almacen, monkeypatch):
    monkeypatch.setattr(CL, "MAX_POR_MAQUINA", 2)
    token = conectar(abierto, almacen, desde=[UNA, OTRA])
    mudos = [_tcp(abierto) for _ in range(2)]
    time.sleep(0.2)
    with pytest.raises((OSError, http.client.HTTPException)):
        pedir(abierto, "GET", f"{API}/salud", token=token)
    assert pedir(abierto, "GET", f"{API}/salud", token=token, desde=OTRA)[0] == 200        # a la otra no le afecta
    [m.close() for m in mudos]
    for _ in range(50):
        try:
            assert pedir(abierto, "GET", f"{API}/salud", token=token)[0] == 200
            break
        except (OSError, http.client.HTTPException):
            time.sleep(0.1)
    else:
        pytest.fail("no se recuperó")


def test_una_conexion_a_gotas_se_cuelga_a_su_plazo(gestor, almacen, monkeypatch):
    monkeypatch.setattr(CL, "PLAZO_S", 0.6)
    monkeypatch.setattr(CL, "VUELTA_S", 0.1)
    gestor.abrir(f"{UNA}:{_puerto_libre()}")
    almacen.crear_codigo("uno", "leer", [UNA], "https://x:1", "h")
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    with ctx.wrap_socket(_tcp(gestor)) as s:
        antes, colgada = time.monotonic(), False
        while time.monotonic() - antes < 8:
            try:
                s.sendall(b"G")                                      # siempre manda algo: el plazo sin datos no salta
                time.sleep(0.1)
            except OSError:
                colgada = True
                break
        assert colgada


def test_solo_habla_tls_13_y_no_repite_nada_del_proceso(abierto, almacen, monkeypatch):
    monkeypatch.setenv("HTTP_AUTHORIZATION", "Bearer colado")
    conectar(abierto, almacen)
    with _tcp(abierto) as s:                                         # en claro no contesta
        s.sendall(f"GET {API}/salud HTTP/1.0\r\n\r\n".encode())
        assert b"HTTP" not in s.recv(200)
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    with pytest.raises(OSError):
        with _tcp(abierto) as s:
            ctx.wrap_socket(s)
    assert CL._Respuesta.os_environ == {}


# ── 6. Abrir y cerrar ────────────────────────────────────────────────────────
def test_el_certificado_no_cambia_y_nadie_mas_lo_lee(estado):
    f, huella = CL.identidad_tls(estado)
    assert f.stat().st_mode & 0o777 == 0o600 and CL.identidad_tls(estado) == (f, huella) and len(huella) == 64


def test_cerrado_por_defecto_y_se_recuerda(app_pimienta, gestor, almacen, estado, doble, reloj):
    assert gestor.estado()["querido"] is False and not (estado / "canal-lan.pem").exists()
    gestor.arrancar()
    assert gestor._hilo is None
    gestor.abrir(f"{UNA}:{_puerto_libre()}")
    token = conectar(gestor, almacen)
    huella = gestor.estado()["huella"]
    gestor.parar()                                                   # la web se reinicia
    otra = create_app(app_pimienta.config["BOVEDA"], motor=doble, reloj=reloj).extensions["boveda"]["canal_lan"]
    try:
        otra.arrancar()
        for _ in range(50):
            if otra.estado()["abierto"]:
                break
            time.sleep(0.05)
        assert pedir(otra, "GET", f"{API}/salud", token=token, huella=huella)[0] == 200
        donde = _direccion(otra)
        otra.cerrar()
        assert otra.estado()["querido"] is False and not (estado / "canal-lan.json").exists()
        with pytest.raises(OSError):
            socket.create_connection(donde, timeout=2)
    finally:
        otra.parar()


def test_si_no_puede_escuchar_lo_dice_y_no_lo_deja_escrito(gestor, estado):
    with socket.socket() as s:
        s.bind((UNA, 0))
        s.listen()
        with pytest.raises(EntradaInvalida, match="ya lo usa otro programa"):
            gestor.abrir(f"{UNA}:{s.getsockname()[1]}")
    with pytest.raises(EntradaInvalida, match="no es de esta máquina"):
        gestor.abrir("10.255.254.253:8472")
    assert not (estado / "canal-lan.json").exists() and gestor.estado()["abierto"] is False


def test_abrir_en_otro_sitio_que_falla_deja_el_de_antes(abierto, almacen):
    antes = abierto.estado()["direccion"]
    with pytest.raises(EntradaInvalida):
        abierto.abrir("10.255.254.253:8472")
    for _ in range(50):
        if abierto.estado()["abierto"]:
            break
        time.sleep(0.05)
    assert abierto.estado()["direccion"] == antes and conectar(abierto, almacen)


def test_al_arrancar_sin_la_ip_reintenta_y_abre_solo(app_pimienta, gestor, estado, monkeypatch, caplog):
    monkeypatch.setattr(CL, "PAUSAS", (0.05,))
    with socket.socket() as s:
        s.bind((UNA, 0))
        s.listen()
        puerto = s.getsockname()[1]
        (estado / "canal-lan.json").write_text(json.dumps({"escucha": f"{UNA}:{puerto}"}))
        gestor.arrancar()
        time.sleep(0.4)
        e = gestor.estado()
        assert e["querido"] and not e["abierto"] and "ya lo usa" in e["motivo"]
    for _ in range(100):
        if gestor.estado()["abierto"]:
            break
        time.sleep(0.05)
    assert gestor.estado()["abierto"] and gestor.estado()["motivo"] == ""
    assert len([r for r in caplog.records if "CERRADO" in r.message]) == 1        # un ERROR, no uno por intento


@pytest.mark.parametrize("contenido", ["", "{}", "[]", '{"escucha": "0.0.0.0:8472"}', '{"escucha": "8.8.8.8:8472"}', "\xff"])
def test_un_ajuste_estropeado_es_cerrado(gestor, estado, contenido):
    (estado / "canal-lan.json").write_bytes(contenido.encode("latin-1"))
    assert gestor.ajuste() is None and gestor.estado()["abierto"] is False


# ── 7. Qué es la red local ───────────────────────────────────────────────────
@pytest.mark.parametrize("escucha,motivo", [
    ("0.0.0.0:8472", "todas las redes"), ("[::]:8472", "todas las redes"), ("8.8.8.8:8472", "Internet"),
    ("127.0.0.1:8472", "Internet"), ("100.98.1.2:8472", "Tailscale"), ("[fd7a:115c:a1e0::5]:8472", "Tailscale"),
    ("192.168.1.10:8470", "el de la web"), ("192.168.1.10:443", "1024"), ("192.168.1.10", "dirección:puerto"),
    ("boveda.lan:8472", "no en un nombre"), ("192.168.1.10:99999", "dirección:puerto"), ("", "dirección:puerto"),
    ("192.168.1.10:٨٤٧٢", "dirección:puerto")])
def test_donde_no_escucha(escucha, motivo):
    with pytest.raises(EntradaInvalida, match=motivo):
        R.validar_escucha(escucha, web=8470)


def test_donde_si_escucha():
    assert R.validar_escucha("192.168.1.10:8472", web=8470) == ("192.168.1.10", 8472)
    assert R.validar_escucha("[fd12::5]:8472") == ("fd12::5", 8472)
    assert R.validar_escucha("0.0.0.0:8472", contenedor=True) == ("0.0.0.0", 8472)


@pytest.mark.parametrize("texto", ["", " , ", "0.0.0.0/0", "8.8.8.8", "192.168.0.0/8", "10.0.0.5/16", "portatil", "::/0",
                                   " ".join(f"10.0.0.{i}" for i in range(17)), "100.64.0.1", "127.0.0.1"])
def test_origenes_que_no_valen(texto):
    with pytest.raises(EntradaInvalida):
        R.validar_origenes(texto)


def test_origenes():
    assert R.validar_origenes("192.168.1.41, 10.42.0.0/16 192.168.1.41/32") == ["192.168.1.41", "10.42.0.0/16"]
    assert R.viene_de("::ffff:192.168.1.41", ["192.168.1.41"]) and R.viene_de("10.42.3.4", ["10.42.0.0/16"])
    for ip in ("192.168.1.42", "no-es-ip", "", "fd12::5"):
        assert not R.viene_de(ip, ["192.168.1.41", "10.42.0.0/16", "basura"])
    assert not R.viene_de("192.168.1.41", None)


@pytest.mark.parametrize("kw,motivo", [
    ({"agentes_lan": "0.0.0.0:8472"}, "todas las redes"),
    ({"agentes_lan": "0.0.0.0:8472", "modo": "personal", "empaquetado": "docker"}, "BOVEDA_AGENTES_LAN_DIRECCION"),
    ({"agentes_lan": "192.168.1.10:8472", "agentes_lan_direccion": "8.8.8.8:8472"}, "red local o un nombre"),
    ({"agentes_lan": "192.168.1.10:8472", "agentes_lan_direccion": "mal nombre:1"}, "nombre válido"),
    ({"agentes_lan_direccion": "192.168.1.10:8472"}, "sin BOVEDA_AGENTES_LAN"),
    ({"agentes_lan": "192.168.1.10:8472", "modo": "taller", "sin_tailscale": True}, "taller")])
def test_configuracion_que_no_arranca(kw, motivo):
    with pytest.raises(ErrorConfig, match=motivo):
        Config(**kw).comprobar_agentes()


def test_en_un_contenedor_lo_dice_la_configuracion(estado, doble, reloj, monkeypatch, desbloqueo_simulado):
    monkeypatch.setenv("BOVEDA_AGENTES_LAN", "0.0.0.0:8472")
    monkeypatch.setenv("BOVEDA_AGENTES_LAN_DIRECCION", "Boveda.boveda.svc:8472")
    c = Config.desde_entorno()
    assert (c.agentes_lan, c.agentes_lan_direccion) == ("0.0.0.0:8472", "Boveda.boveda.svc:8472")
    cfg = hacer_config(estado, modo="personal", empaquetado="docker", acceso="clave", agentes_lan=c.agentes_lan,
                       agentes_lan_direccion=c.agentes_lan_direccion)
    cfg.comprobar_agentes()
    g = create_app(cfg, motor=doble, reloj=reloj).extensions["boveda"]["canal_lan"]
    assert g.ajuste() == {"ip": "0.0.0.0", "puerto": 8472, "direccion": "boveda.boveda.svc:8472"}
    with pytest.raises(EntradaInvalida):
        g.abrir("192.168.1.10:8472")
    with pytest.raises(EntradaInvalida, match="BOVEDA_AGENTES_LAN"):
        g.cerrar()


def test_en_el_taller_no_hay_canal(estado, doble, reloj, lan):
    g = create_app(hacer_config(estado, modo="taller", sin_tailscale=True), motor=doble,
                   reloj=reloj).extensions["boveda"]["canal_lan"]
    (estado / "canal-lan.json").write_text(json.dumps({"escucha": f"{UNA}:8472"}))
    assert g.ajuste() is None
    with pytest.raises(EntradaInvalida):
        g.abrir(f"{UNA}:{_puerto_libre()}")


# ── 8. Las pantallas ─────────────────────────────────────────────────────────
@pytest.fixture
def web(app_pimienta):
    n = Navegador(app_pimienta)
    n.get("/")
    n.desbloquear()
    return n


def test_abrir_dar_el_codigo_y_cerrar_desde_la_web(app_pimienta, web, gestor, almacen, monkeypatch):
    monkeypatch.setattr(CL, "ips_de_esta_maquina", lambda: [UNA])
    pagina = web.get("/agentes/conectar").get_data(as_text=True)
    assert "cerrado" in pagina and f'value="{UNA}"' in pagina and "Crear el código" not in pagina
    assert web.post("/agentes/canal/abrir", {"ip": UNA, "puerto": str(_puerto_libre())}).status_code == 302
    pagina = web.get("/agentes/conectar").get_data(as_text=True)
    assert "Crear el código" in pagina and gestor.estado()["direccion"] in pagina
    r = web.post("/agentes/conectar", {"nombre": "portatil", "alcance": "proponer", "via": "lan", "desde": UNA})
    texto = r.get_data(as_text=True)
    codigo = texto.split('aria-label="Código de conexión">')[1].split("<")[0]
    assert r.headers["Cache-Control"] == "no-store"
    codigo_http, dado = pedir(gestor, "POST", f"{API}/conectar", cuerpo={"secreto": leer_codigo(codigo)["secreto"]})
    assert codigo_http == 201
    lista = web.get("/miembros?ver=agentes").get_data(as_text=True)
    assert "portatil" in lista and UNA in lista and dado["testigo"] not in lista
    assert web.post("/agentes/canal/cerrar").status_code == 302
    assert not gestor.estado()["abierto"]
    acciones = [x["accion"] for x in app_pimienta.extensions["boveda"]["auditoria"].leer()]
    for a in ("canal-lan-abrir", "agente-codigo", "agente-conectado", "canal-lan-cerrar"):
        assert a in acciones, a


@pytest.mark.parametrize("ruta", ["/agentes/canal/abrir", "/agentes/canal/cerrar", "/agentes/conectar", "/agentes/codigos/c_1/anular"])
def test_todo_pide_desbloquear_y_csrf(app_pimienta, web, gestor, ruta):
    assert web.post(ruta, {"_csrf": "x"}, csrf=False).status_code == 403
    cerrada = Navegador(app_pimienta)
    cerrada.get("/")
    assert cerrada.post(ruta, {"ip": UNA, "puerto": "8472"}).status_code == 403
    assert gestor.estado()["querido"] is False


def test_sin_canal_no_hay_codigo_de_la_red_local(web, almacen):
    r = web.post("/agentes/conectar", {"nombre": "x", "alcance": "leer", "via": "lan", "desde": "192.168.1.2"})
    assert r.status_code == 409 and almacen.codigos() == []
    r = web.post("/agentes/conectar", {"nombre": "x", "alcance": "leer", "via": "web"})
    assert r.status_code == 400 and almacen.codigos() == []


def test_por_la_direccion_de_la_web_solo_cuando_un_agente_puede_entrar(con_clave):
    from boveda import agentes_web as AW
    c = con_clave.config["BOVEDA"]
    with con_clave.app_context():
        assert AW._por_la_web() == "https://boveda.ejemplo.org"
        for campo, valor in (("logins", ("ana@",)), ("acceso", "tailscale"), ("url", "http://localhost:8470")):
            antes = getattr(c, campo)
            setattr(c, campo, valor)
            assert AW._por_la_web() == "", campo
            setattr(c, campo, antes)


def test_al_arrancar_la_web_se_abre_si_estaba_abierto(monkeypatch, estado):
    import types

    import waitress

    from boveda import servidor
    hecho = []
    gestor = types.SimpleNamespace(arrancar=lambda: hecho.append("canal"))
    app = types.SimpleNamespace(extensions={"boveda": {"canal_lan": gestor}})
    monkeypatch.setattr(servidor.Config, "desde_entorno", classmethod(lambda cls: hacer_config(estado)))
    for nombre in ("comprobar", "_purgador", "no_volcable"):
        monkeypatch.setattr(servidor, nombre, lambda *a: True)
    monkeypatch.setattr("boveda.app.create_app", lambda c: app)
    monkeypatch.setattr(waitress, "serve", lambda *a, **k: hecho.append("web"))
    assert servidor.main([]) == 0 and hecho == ["canal", "web"]       # antes de servir: waitress.serve no vuelve


def test_los_patrones_de_los_formularios_valen_en_el_navegador():
    """Los navegadores leen `pattern` con la opción «v»: un guion suelto al final de [...] invalida el patrón entero, y el campo
    se queda sin validar. Se escribe \\-."""
    import pathlib
    import re
    plantillas = pathlib.Path(CL.__file__).parent / "templates"
    malos = [(f.name, p) for f in plantillas.rglob("*.html") for p in re.findall(r'pattern="([^"]*)"', f.read_text())
             if re.search(r"(?<!\\)-\]", p)]
    assert malos == []


def test_la_pagina_ensena_a_quien_llamo_y_no_se_conocia(web, abierto, almacen):
    conectar(abierto, almacen)
    with pytest.raises((OSError, http.client.HTTPException)):
        pedir(abierto, "GET", f"{API}/salud", desde=OTRA)
    pagina = web.get("/agentes/conectar").get_data(as_text=True)
    assert "no están en la lista" in pagina and f'value="{OTRA}"' in pagina
