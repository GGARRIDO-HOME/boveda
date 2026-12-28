"""0.4 · acceso con usuario, contraseña y passkeys (BOVEDA_ACCESO=clave). Tailscale pasa a ser opcional.

Las passkeys se prueban de verdad con un autenticador por software (P-256, attestation «none"): py_webauthn
verifica la firma, el reto, el origen y el contador igual que con un navegador.
"""
import hashlib
import json
import os
import re
import stat

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from boveda import acceso as AC
from boveda import passkeys as PK
from boveda.acceso_cli import main as cli_acceso
from boveda.app import create_app
from boveda.config import Config, ErrorConfig
from conftest import FRASE, hacer_config

URL = "https://boveda.ejemplo.ts.net"
CONTRA = "una contraseña larga de verdad"


# ── Ayudas ────────────────────────────────────────────────────────────────────
def web(estado, doble, reloj, **kw):
    kw.setdefault("acceso", "clave")
    kw.setdefault("url", URL)
    return create_app(hacer_config(estado, **kw), motor=doble, reloj=reloj)


class Cliente:
    def __init__(self, app, **environ):
        self.app = app
        self.c = app.test_client()
        self.environ = environ

    def get(self, ruta, **kw):
        return self.c.get(ruta, environ_base=self.environ, **kw)

    def csrf(self, ruta="/entrar"):
        html = self.get(ruta).get_data(as_text=True)
        m = re.search(r'(?:name="_csrf" value|data-csrf)="([^"]+)"', html)
        assert m, f"sin CSRF en {ruta}"
        return m.group(1)

    def post(self, ruta, datos=None, desde="/entrar", **kw):
        datos = dict(datos or {})
        datos.setdefault("_csrf", self.csrf(desde))
        return self.c.post(ruta, data=datos, environ_base=self.environ, **kw)

    def entrar(self, usuario="ana", contrasena=CONTRA):
        return self.post("/entrar", {"usuario": usuario, "contrasena": contrasena})


@pytest.fixture
def app_clave(estado, doble, reloj, desbloqueo_simulado):
    a = web(estado, doble, reloj)
    a.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    return a


@pytest.fixture
def dentro(app_clave):
    c = Cliente(app_clave)
    r = c.entrar()
    assert r.status_code == 302, r.get_data(as_text=True)
    return c


class Autenticador:
    """Un autenticador de plataforma mínimo: P-256, attestation «none», UP y UV."""

    def __init__(self, rp_id=URL.split("//")[1], origen=URL):
        self.rp_id, self.origen = rp_id, origen
        self.clave = ec.generate_private_key(ec.SECP256R1())
        self.id = os.urandom(16)
        self.contador = 0
        self.manija = None

    def _cliente(self, tipo, reto):
        return json.dumps({"type": tipo, "challenge": reto, "origin": self.origen}).encode()

    def crear(self, opciones: dict) -> str:
        assert opciones["rp"]["id"] == self.rp_id
        self.manija = opciones["user"]["id"]
        n = self.clave.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})
        datos = (hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x45]) + self.contador.to_bytes(4, "big")
                 + bytes(16) + len(self.id).to_bytes(2, "big") + self.id + cose)
        cd = self._cliente("webauthn.create", opciones["challenge"])
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": datos})
        return json.dumps({"id": PK.b64u(self.id), "rawId": PK.b64u(self.id), "type": "public-key",
                           "response": {"clientDataJSON": PK.b64u(cd), "attestationObject": PK.b64u(att)},
                           "clientExtensionResults": {}})

    def firmar(self, opciones: dict, origen=None, contador=None) -> str:
        self.contador = self.contador + 1 if contador is None else contador
        datos = hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x05]) + self.contador.to_bytes(4, "big")
        cd = json.dumps({"type": "webauthn.get", "challenge": opciones["challenge"],
                         "origin": origen or self.origen}).encode()
        firma = self.clave.sign(datos + hashlib.sha256(cd).digest(), ec.ECDSA(hashes.SHA256()))
        return json.dumps({"id": PK.b64u(self.id), "rawId": PK.b64u(self.id), "type": "public-key",
                           "response": {"clientDataJSON": PK.b64u(cd), "authenticatorData": PK.b64u(datos),
                                        "signature": PK.b64u(firma), "userHandle": self.manija},
                           "clientExtensionResults": {}})


def registrar_passkey(c: Cliente, aut: Autenticador, nombre="portátil"):
    r = c.post("/acceso/passkeys/opciones-registro", {"actual": CONTRA}, desde="/acceso")
    assert r.status_code == 200, r.get_data(as_text=True)
    r = c.post("/acceso/passkeys/registrar", {"respuesta": aut.crear(r.get_json()), "nombre": nombre},
               desde="/acceso")
    assert r.status_code == 200, r.get_data(as_text=True)
    return r


def entrar_con_passkey(c: Cliente, aut: Autenticador, **kw):
    r = c.post("/acceso/passkeys/opciones-entrada")
    assert r.status_code == 200
    return c.post("/acceso/passkeys/entrar", {"respuesta": aut.firmar(r.get_json(), **kw)})


# ── Almacén ───────────────────────────────────────────────────────────────────
def test_contrasena_buena_mala_y_usuario_inexistente(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    alm.crear_usuario("Ana", CONTRA)
    assert alm.usuarios() == ["ana"]
    assert alm.comprobar_contrasena("ana", CONTRA)
    assert not alm.comprobar_contrasena("ana", CONTRA + "x")
    assert not alm.comprobar_contrasena("nadie", CONTRA)
    assert not alm.comprobar_contrasena("../ana", CONTRA)


def test_bcrypt_cuenta_mas_alla_de_72_bytes(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    larga = "x" * 80
    alm.crear_usuario("ana", larga)
    assert not alm.comprobar_contrasena("ana", "x" * 72 + "y" * 8)


def test_contrasena_corta_y_nombre_raro_se_rechazan(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    with pytest.raises(AC.ErrorAcceso):
        alm.crear_usuario("ana", "corta")
    with pytest.raises(AC.ErrorAcceso):
        alm.crear_usuario("ana mala", CONTRA)
    assert alm.usuarios() == []


def test_el_fichero_es_0600_y_no_guarda_testigos_en_claro(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    alm.crear_usuario("ana", CONTRA)
    testigo = alm.nueva_sesion("ana", "clave")
    enlace = alm.crear_enlace("ana")
    texto = (tmp_path / AC.FICHERO).read_text()
    assert stat.S_IMODE((tmp_path / AC.FICHERO).stat().st_mode) == 0o600
    assert testigo not in texto and enlace not in texto and CONTRA not in texto


def test_la_sesion_caduca_sin_uso_y_se_renueva_con_uso(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj, dias_sesion=1)
    alm.crear_usuario("ana", CONTRA)
    t = alm.nueva_sesion("ana", "clave")
    reloj.avanzar(80000)
    assert alm.sesion(t)["usuario"] == "ana"          # la usa: se renueva
    reloj.avanzar(80000)
    assert alm.sesion(t) is not None
    reloj.avanzar(86401)
    assert alm.sesion(t) is None


def test_el_enlace_es_de_un_solo_uso_y_caduca(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    t = alm.crear_enlace("ana", minutos=15)
    assert alm.ver_enlace(t) == "ana"
    with pytest.raises(AC.ErrorAcceso):
        alm.usar_enlace(t, "corta")                    # una contraseña mala no gasta el enlace
    assert alm.usar_enlace(t, CONTRA) == "ana"
    assert alm.usar_enlace(t, CONTRA) is None
    t2 = alm.crear_enlace("ana", minutos=15)
    reloj.avanzar(15 * 60 + 1)
    assert alm.ver_enlace(t2) is None and alm.usar_enlace(t2, CONTRA) is None


def test_un_enlace_nuevo_anula_el_anterior_y_cierra_sesiones_al_usarse(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    alm.crear_usuario("ana", CONTRA)
    vieja = alm.nueva_sesion("ana", "clave")
    t1 = alm.crear_enlace("ana")
    t2 = alm.crear_enlace("ana")
    assert alm.ver_enlace(t1) is None
    alm.usar_enlace(t2, CONTRA + "2")
    assert alm.sesion(vieja) is None
    assert alm.comprobar_contrasena("ana", CONTRA + "2")


def test_cambiar_contrasena_cierra_las_demas_sesiones(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    alm.crear_usuario("ana", CONTRA)
    a, b = alm.nueva_sesion("ana", "clave"), alm.nueva_sesion("ana", "clave")
    alm.poner_contrasena("ana", CONTRA + "2", salvo_sesion=a)
    assert alm.sesion(a) is not None and alm.sesion(b) is None


def test_borrar_usuario_invalida_sus_sesiones(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    alm.crear_usuario("ana", CONTRA)
    t = alm.nueva_sesion("ana", "clave")
    alm.borrar_usuario("ana")
    assert alm.sesion(t) is None


# ── Configuración ─────────────────────────────────────────────────────────────
def _entorno(monkeypatch, **vars_):
    for k in ("BOVEDA_ACCESO", "BOVEDA_LOGINS", "BOVEDA_SIN_TAILSCALE", "BOVEDA_URL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in vars_.items():
        monkeypatch.setenv(k, v)
    return Config.desde_entorno()


def test_por_defecto_clave_y_tailscale_si_hay_logins_o_es_taller(monkeypatch):
    assert _entorno(monkeypatch).acceso == "clave"
    assert _entorno(monkeypatch, BOVEDA_LOGINS="yo@x").acceso == "tailscale"
    assert _entorno(monkeypatch, BOVEDA_SIN_TAILSCALE="1").acceso == "tailscale"
    assert _entorno(monkeypatch, BOVEDA_LOGINS="yo@x", BOVEDA_ACCESO="clave").acceso == "clave"


def test_con_clave_no_hace_falta_boveda_logins(tmp_path):
    Config(estado=tmp_path, acceso="clave").comprobar_logins()
    with pytest.raises(ErrorConfig):
        Config(estado=tmp_path, acceso="tailscale").comprobar_logins()


@pytest.mark.parametrize("url", ["http://boveda.x.net", "https://10.20.30.5", "https://b.x.net/ruta",
                                 "ftp://b.x.net", "https://u@b.x.net"])
def test_boveda_url_que_no_sirve_para_webauthn(tmp_path, url):
    with pytest.raises(ErrorConfig):
        Config(estado=tmp_path, acceso="clave", url=url).comprobar_acceso()


@pytest.mark.parametrize("url", [URL, "https://b.x.net:8443", "http://localhost:8470"])
def test_boveda_url_buena(tmp_path, url):
    Config(estado=tmp_path, acceso="clave", url=url).comprobar_acceso()


def test_acceso_desconocido(tmp_path):
    with pytest.raises(ErrorConfig):
        Config(estado=tmp_path, acceso="abierto").comprobar_acceso()


# ── La puerta en la web ───────────────────────────────────────────────────────
def test_sin_sesion_todo_lleva_a_entrar_y_los_post_son_403(app_clave):
    c = Cliente(app_clave)
    r = c.get("/salud")
    assert r.status_code == 302 and r.headers["Location"].endswith("/entrar")
    assert c.get("/secretos").status_code == 302
    assert c.c.post("/desbloquear", data={"frase": FRASE}).status_code == 403
    assert c.get("/entrar").status_code == 200


def test_la_cabecera_de_tailscale_sola_no_abre_nada(app_clave):
    c = Cliente(app_clave, HTTP_TAILSCALE_USER_LOGIN="ana")
    assert c.get("/salud").status_code == 302


def test_entrar_con_contrasena(dentro):
    r = dentro.get("/salud")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Usuario: ana" in html and "Salir" in html


def test_contrasena_mala_es_403_y_no_da_cookie(app_clave):
    c = Cliente(app_clave)
    r = c.entrar(contrasena="mala mala mala mala")
    assert r.status_code == 403
    assert "boveda_acceso" not in r.headers.get("Set-Cookie", "")
    assert c.get("/salud").status_code == 302


def test_la_cookie_de_acceso_es_httponly_y_strict(app_clave):
    r = Cliente(app_clave).entrar()
    cookie = [v for k, v in r.headers.items() if k == "Set-Cookie" and v.startswith("boveda_acceso=")][0]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Max-Age=" in cookie


def test_limite_de_intentos_por_usuario(app_clave):
    c = Cliente(app_clave)
    for _ in range(5):
        assert c.entrar(contrasena="mala mala mala mala").status_code == 403
    assert c.entrar().status_code == 429                 # ni con la buena, hasta que pase la ventana


def test_sin_usuarios_la_pagina_explica_como_crear_el_primero(estado, doble, reloj, desbloqueo_simulado):
    html = Cliente(web(estado, doble, reloj)).get("/entrar").get_data(as_text=True)
    assert "boveda acceso enlace" in html and 'name="contrasena"' not in html


def test_salir_cierra_la_sesion_y_bloquea_la_frase(dentro):
    assert dentro.post("/desbloquear", {"frase": FRASE}, desde="/salud").status_code == 302
    assert "etiqueta ok\">abierta" in dentro.get("/salud").get_data(as_text=True)
    assert dentro.post("/salir", desde="/salud").status_code == 302
    assert dentro.get("/salud").status_code == 302
    dentro.entrar()
    assert "etiqueta ok\">abierta" not in dentro.get("/salud").get_data(as_text=True)   # la frase no se hereda


def test_una_sesion_cerrada_desde_la_consola_deja_de_valer(app_clave, dentro):
    app_clave.extensions["boveda"]["acceso"].cerrar_sesiones("ana")
    assert dentro.get("/salud").status_code == 302


def test_con_boveda_logins_hace_falta_tambien_la_cabecera(estado, doble, reloj, desbloqueo_simulado):
    a = web(estado, doble, reloj, logins=("ana@ts",))
    a.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    assert Cliente(a).get("/entrar").status_code == 403
    c = Cliente(a, HTTP_TAILSCALE_USER_LOGIN="ana@ts")
    assert c.entrar().status_code == 302 and c.get("/salud").status_code == 200


def test_el_modo_tailscale_sigue_como_antes(estado, doble, reloj, desbloqueo_simulado):
    a = create_app(hacer_config(estado, logins=("ana@ts",)), motor=doble, reloj=reloj)
    assert a.test_client().get("/salud", headers={"Tailscale-User-Login": "ana@ts"}).status_code == 200
    assert a.test_client().get("/entrar").status_code == 403


# ── Enlace de un solo uso ─────────────────────────────────────────────────────
def test_enlace_pone_contrasena_entra_y_se_gasta(estado, doble, reloj, desbloqueo_simulado):
    a = web(estado, doble, reloj)
    t = a.extensions["boveda"]["acceso"].crear_enlace("bea")
    c = Cliente(a)
    assert c.get(f"/acceso/enlace?t={t}").status_code == 200
    r = c.post("/acceso/enlace", {"t": t, "contrasena": CONTRA, "repetida": CONTRA}, desde=f"/acceso/enlace?t={t}")
    assert r.status_code == 302 and r.headers["Location"].endswith("/acceso")
    assert c.get("/salud").status_code == 200
    assert Cliente(a).get(f"/acceso/enlace?t={t}").status_code == 404
    assert Cliente(a).entrar("bea").status_code == 302


def test_enlace_con_contrasenas_distintas_no_se_gasta(estado, doble, reloj, desbloqueo_simulado):
    a = web(estado, doble, reloj)
    t = a.extensions["boveda"]["acceso"].crear_enlace("bea")
    c = Cliente(a)
    r = c.post("/acceso/enlace", {"t": t, "contrasena": CONTRA, "repetida": CONTRA + "x"},
               desde=f"/acceso/enlace?t={t}")
    assert r.status_code == 400
    assert a.extensions["boveda"]["acceso"].ver_enlace(t) == "bea"


# ── Mi acceso ─────────────────────────────────────────────────────────────────
def test_cambiar_contrasena_pide_la_actual(dentro, app_clave):
    r = dentro.post("/acceso/contrasena", {"actual": "mala mala mala mala", "nueva": CONTRA + "2",
                                           "repetida": CONTRA + "2"}, desde="/acceso")
    assert "no es correcta" in dentro.get(r.headers["Location"]).get_data(as_text=True)
    dentro.post("/acceso/contrasena", {"actual": CONTRA, "nueva": CONTRA + "2", "repetida": CONTRA + "2"},
                desde="/acceso")
    assert app_clave.extensions["boveda"]["acceso"].comprobar_contrasena("ana", CONTRA + "2")
    assert dentro.get("/salud").status_code == 200       # la sesión actual se queda


# ── Passkeys ──────────────────────────────────────────────────────────────────
def test_registrar_y_entrar_con_passkey(app_clave, dentro):
    aut = Autenticador()
    registrar_passkey(dentro, aut)
    ficha = app_clave.extensions["boveda"]["acceso"].ficha("ana")
    assert [p["nombre"] for p in ficha["passkeys"]] == ["portátil"]
    otro = Cliente(app_clave)
    r = entrar_con_passkey(otro, aut)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["ir"] == "/"
    assert otro.get("/salud").status_code == 200


def test_registrar_passkey_exige_la_contrasena(dentro):
    r = dentro.post("/acceso/passkeys/opciones-registro", {"actual": "mala mala mala mala"}, desde="/acceso")
    assert r.status_code == 403


def test_passkey_con_otro_origen_no_entra(app_clave, dentro):
    aut = Autenticador()
    registrar_passkey(dentro, aut)
    r = entrar_con_passkey(Cliente(app_clave), aut, origen="https://malo.ejemplo")
    assert r.status_code == 401 and "no vale" in r.get_json()["error"]


def test_el_reto_es_de_un_solo_uso(app_clave, dentro):
    aut = Autenticador()
    registrar_passkey(dentro, aut)
    c = Cliente(app_clave)
    op = c.post("/acceso/passkeys/opciones-entrada").get_json()
    assert c.post("/acceso/passkeys/entrar", {"respuesta": aut.firmar(op)}).status_code == 200
    c2 = Cliente(app_clave)
    c2.post("/acceso/passkeys/opciones-entrada")
    assert c2.post("/acceso/passkeys/entrar", {"respuesta": aut.firmar(op)}).status_code == 401


def test_contador_que_retrocede_es_un_clon(app_clave, dentro):
    aut = Autenticador()
    registrar_passkey(dentro, aut)
    assert entrar_con_passkey(Cliente(app_clave), aut, contador=5).status_code == 200
    assert entrar_con_passkey(Cliente(app_clave), aut, contador=3).status_code == 401


def test_passkey_desconocida_no_entra(app_clave):
    assert entrar_con_passkey(Cliente(app_clave), Autenticador()).status_code == 401


def test_borrar_passkey_cierra_sus_sesiones(app_clave, dentro):
    aut = Autenticador()
    registrar_passkey(dentro, aut)
    otro = Cliente(app_clave)
    assert entrar_con_passkey(otro, aut).status_code == 200
    pk_id = app_clave.extensions["boveda"]["acceso"].ficha("ana")["passkeys"][0]["id"]
    dentro.post("/acceso/passkeys/borrar", {"id": pk_id}, desde="/acceso")
    assert otro.get("/salud").status_code == 302
    assert dentro.get("/salud").status_code == 200       # la de contraseña sigue


def test_sin_boveda_url_no_hay_passkeys(estado, doble, reloj, desbloqueo_simulado):
    a = web(estado, doble, reloj, url="")
    a.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    c = Cliente(a)
    assert "Entrar con passkey" not in c.get("/entrar").get_data(as_text=True)
    assert c.post("/acceso/passkeys/opciones-entrada").status_code == 404


# ── Consola ───────────────────────────────────────────────────────────────────
def test_cli_enlace_y_lista(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_ESTADO", str(tmp_path))
    monkeypatch.setenv("BOVEDA_URL", URL)
    monkeypatch.delenv("BOVEDA_LOGINS", raising=False)
    monkeypatch.delenv("BOVEDA_SIN_TAILSCALE", raising=False)
    monkeypatch.delenv("BOVEDA_ACCESO", raising=False)
    assert cli_acceso(["enlace", "Ana"]) == 0
    salida = capsys.readouterr().out
    t = re.search(rf"{re.escape(URL)}/acceso/enlace\?t=(\S+)", salida).group(1)
    assert AC.Almacen(tmp_path).ver_enlace(t) == "ana"
    assert cli_acceso(["lista"]) == 0
    assert "ana: administrar; PENDIENTE" in capsys.readouterr().out


def test_cli_usuario_pide_la_contrasena_dos_veces(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_ESTADO", str(tmp_path))
    respuestas = iter([CONTRA, CONTRA])
    monkeypatch.setattr("getpass.getpass", lambda *_a: next(respuestas))
    assert cli_acceso(["usuario", "ana"]) == 0
    assert AC.Almacen(tmp_path).comprobar_contrasena("ana", CONTRA)
    respuestas = iter([CONTRA, "otra distinta y larga"])
    assert cli_acceso(["usuario", "ana"]) == 1


# ── Modo instalación ──────────────────────────────────────────────────────────
def test_modo_instalacion_con_clave_pide_entrar_antes_del_asistente(estado, doble, reloj, desbloqueo_simulado,
                                                                      tmp_path):
    cfg = hacer_config(estado, acceso="clave", url=URL, modo="produccion", marca=tmp_path / "no-existe")
    a = create_app(cfg, motor=doble, reloj=reloj)
    a.extensions["boveda"]["acceso"].crear_usuario("ana", CONTRA)
    c = Cliente(a)
    r = c.get("/instalar/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/entrar")
    assert c.entrar().status_code == 302
    r = c.get("/instalar/")
    assert r.status_code == 200 and "código" in r.get_data(as_text=True).lower()


# ── Correcciones de la revisión de seguridad ─────────────────────────────────
def test_un_aluvion_anonimo_no_expulsa_a_quien_esta_dentro(app_clave, dentro):
    app_clave.extensions["boveda"]["sesiones_anon"].MAX = 20
    app_clave.extensions["boveda"]["sesiones"].MAX = 20
    token = dentro.csrf("/salud")                        # el formulario que ya tiene abierto
    for _ in range(60):
        Cliente(app_clave).get("/entrar")
    assert dentro.c.post("/desbloquear", data={"frase": FRASE, "_csrf": token}).status_code == 302


def test_detras_de_un_proxy_un_anonimo_no_bloquea_a_otro_usuario(app_clave):
    app_clave.extensions["boveda"]["acceso"].crear_usuario("bea", CONTRA)
    c = Cliente(app_clave)
    for _ in range(8):
        c.entrar("ana", "mala mala mala mala")
    assert Cliente(app_clave).entrar("bea").status_code == 302


def test_el_limite_por_ip_cuenta_si_la_ip_no_es_loopback(app_clave):
    c = Cliente(app_clave, REMOTE_ADDR="10.1.2.3")
    for i in range(5):
        c.entrar(f"nadie{i}", "mala mala mala mala")
    assert c.entrar().status_code == 429


def test_la_contrasena_pegada_en_usuario_no_va_a_la_auditoria(app_clave, estado):
    Cliente(app_clave).entrar("Mi Contraseña Secreta 123", "x" * 12)
    assert "secreta" not in (estado / "auditoria.jsonl").read_text().lower()


def test_los_get_anonimos_no_llenan_la_auditoria(app_clave, estado):
    for _ in range(5):
        Cliente(app_clave).get("/entrar")
    ruta = estado / "auditoria.jsonl"
    assert not ruta.exists() or '"acceso"' not in ruta.read_text()


def test_id_de_passkey_no_ascii_es_401_y_no_500(app_clave, dentro):
    registrar_passkey(dentro, Autenticador())
    c = Cliente(app_clave)
    c.post("/acceso/passkeys/opciones-entrada")
    r = c.post("/acceso/passkeys/entrar", {"respuesta": json.dumps({"id": "ñandú", "response": {}})})
    assert r.status_code == 401


def test_la_sesion_tiene_vida_maxima_aunque_se_use(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    alm.crear_usuario("ana", CONTRA)
    t = alm.nueva_sesion("ana", "clave")
    for _ in range(AC.DIAS_MAXIMOS):
        reloj.avanzar(86400)
        alm.sesion(t)
    reloj.avanzar(3600)
    assert alm.sesion(t) is None


def test_el_aviso_no_refleja_texto_de_la_url(dentro):
    html = dentro.get("/acceso?aviso=Llama+al+soporte+al+600000000").get_data(as_text=True)
    assert "soporte" not in html


def test_cerrar_las_demas_bloquea_la_frase_de_esas_sesiones(app_clave, dentro):
    otro = Cliente(app_clave)
    otro.entrar()
    assert otro.post("/desbloquear", {"frase": FRASE}, desde="/salud").status_code == 302
    abiertas = [s for s in app_clave.extensions["boveda"]["sesiones"].todas() if s.identidad is not None]
    assert len(abiertas) == 1
    dentro.post("/acceso/sesiones/cerrar", desde="/acceso")
    assert all(s.identidad is None for s in app_clave.extensions["boveda"]["sesiones"].todas())


def test_dos_firmas_con_el_mismo_contador_no_pasan_las_dos(tmp_path, reloj):
    alm = AC.Almacen(tmp_path, reloj)
    alm.crear_usuario("ana", CONTRA)
    alm.anadir_passkey("ana", id_="abc", clave="k", contador=0, nombre="x", manija="m")
    assert alm.passkey_usada("abc", 1, 0)
    assert not alm.passkey_usada("abc", 1, 0)


@pytest.mark.parametrize("url,origen", [("https://b.x.net:443", "https://b.x.net"),
                                        ("https://b.x.net:8443", "https://b.x.net:8443")])
def test_el_origen_se_normaliza_como_el_navegador(url, origen):
    assert PK.parte_rp(url) == ("b.x.net", origen)


def test_puerto_invalido_en_boveda_url_es_error_de_configuracion(tmp_path):
    with pytest.raises(ErrorConfig):
        Config(estado=tmp_path, acceso="clave", url="https://b.x.net:99999").comprobar_acceso()


def test_si_la_consola_cierra_la_sesion_la_frase_no_se_hereda_al_volver(app_clave, dentro):
    assert dentro.post("/desbloquear", {"frase": FRASE}, desde="/salud").status_code == 302
    app_clave.extensions["boveda"]["acceso"].cerrar_sesiones("ana")      # desde `boveda acceso cerrar-sesiones`
    assert dentro.entrar().status_code == 302
    assert "etiqueta ok\">abierta" not in dentro.get("/salud").get_data(as_text=True)


def test_un_reto_se_toma_una_sola_vez(reloj):
    r = PK.Retos(reloj)
    r.guardar("sid", "entrada", b"reto")
    assert r.tomar("sid", "entrada") == (b"reto", None)
    assert r.tomar("sid", "entrada") is None
    r.guardar("sid", "entrada", b"otro")
    reloj.avanzar(PK.VIDA_RETO + 1)
    assert r.tomar("sid", "entrada") is None


@pytest.mark.parametrize("id_", ["ñandú", "a b", "a" * 1025, "", "a/b+c="])
def test_id_de_passkey_solo_base64url(id_):
    with pytest.raises(PK.ErrorPasskey):
        PK.id_de_respuesta(json.dumps({"id": id_}))
