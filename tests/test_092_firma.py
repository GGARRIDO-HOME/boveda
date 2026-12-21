"""0.9.2: passkeys registradas en la máquina y la orden firmada por la passkey, comprobada por el receptor.
docs/DISENO-0.9.md §2. Las firmas se hacen aquí con `cryptography` (como haría la passkey); el receptor las comprueba
sin librerías."""
import base64
import hashlib
import json
import os

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from conftest import Navegador, hacer_config
from orden_fakes import Banco
from boveda import passkeys as PK
from boveda import passkeys_firma as PF
from boveda.app import create_app
from boveda.conectores import instalar_nodo as IN
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.motor import clave_entrada as CE

RP_ID, ORIGEN = "boveda.example", "https://boveda.example"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Llave:
    """Una passkey de juguete: la parte pública como la guarda la bóveda y firma como un autenticador."""

    def __init__(self, nombre="llave", rsa_=False, id_=None):
        self.rsa = rsa_
        self.k = rsa.generate_private_key(65537, 2048) if rsa_ else ec.generate_private_key(ec.SECP256R1())
        n = self.k.public_key().public_numbers()
        self.id = id_ or b64u(os.urandom(16))
        if rsa_:
            self.pk = {"id": self.id, "alg": -257, "n": b64u(n.n.to_bytes(256, "big")), "e": b64u(n.e.to_bytes(3, "big"))}
        else:
            self.pk = {"id": self.id, "alg": -7, "x": b64u(n.x.to_bytes(32, "big")), "y": b64u(n.y.to_bytes(32, "big"))}
        self.pk.update(rp_id=RP_ID, origen=ORIGEN, nombre=nombre)

    def firmar(self, reto: bytes, *, origen=ORIGEN, rp_id=RP_ID, flags=0x05, tipo="webauthn.get") -> dict:
        datos = hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + (7).to_bytes(4, "big")
        cliente = json.dumps({"type": tipo, "challenge": b64u(reto), "origin": origen}).encode()
        mensaje = datos + hashlib.sha256(cliente).digest()
        sig = self.k.sign(mensaje, padding.PKCS1v15(), hashes.SHA256()) if self.rsa else \
            self.k.sign(mensaje, ec.ECDSA(hashes.SHA256()))
        return {"id": self.id, "authenticatorData": b64u(datos), "clientDataJSON": b64u(cliente),
                "signature": b64u(sig)}


@pytest.fixture(scope="module")
def llave():
    return Llave()


# ── la criptografía del receptor, contra cryptography ───────────────────────

def test_es256_y_rs256_sin_librerias():
    for _ in range(10):
        k = ec.generate_private_key(ec.SECP256R1())
        n = k.public_key().public_numbers()
        m = os.urandom(40)
        s = k.sign(m, ec.ECDSA(hashes.SHA256()))
        assert of.es256_valida(n.x, n.y, m, s)
        assert not of.es256_valida(n.x, n.y, m + b"x", s)
        assert not of.es256_valida(n.x, (n.y + 1) % of._P, m, s), "un punto fuera de la curva no vale"
        malo = bytearray(s)
        malo[-1] ^= 1
        assert not of.es256_valida(n.x, n.y, m, bytes(malo))
    k = rsa.generate_private_key(65537, 2048)
    n = k.public_key().public_numbers()
    s = k.sign(b"hola", padding.PKCS1v15(), hashes.SHA256())
    assert of.rs256_valida(n.n, n.e, b"hola", s) and not of.rs256_valida(n.n, n.e, b"hol4", s)
    assert not of.rs256_valida(n.n, n.e, b"hola", s[:-1])
    # El hash bueno con otro relleno (tipo 2 en vez de 1) no vale: se compara el bloque entero.
    d = k.private_numbers().d
    malo = b"\x00\x02" + b"\xff" * (256 - 3 - 19 - 32) + b"\x00" + of._DIGEST_SHA256 + hashlib.sha256(b"hola").digest()
    falsa = pow(int.from_bytes(malo, "big"), d, n.n).to_bytes(256, "big")
    assert not of.rs256_valida(n.n, n.e, b"hola", falsa)
    # r o s a cero (o del tamaño del orden) no valen y no rompen nada.
    k2 = ec.generate_private_key(ec.SECP256R1()).public_key().public_numbers()
    for der in ("3006020100020101", "3006020101020100"):
        assert not of.es256_valida(k2.x, k2.y, b"m", bytes.fromhex(der))
    orden = of._N.to_bytes(32, "big")
    assert not of.es256_valida(k2.x, k2.y, b"m", bytes.fromhex("3026022100") + orden + bytes.fromhex("020101"))


def test_la_firma_der_es_estricta():
    assert of._der_firma(bytes.fromhex("3006020101020101")) == (1, 1)
    for malo in ("3007020101020101", "3006020101020181", "300702020001020101", "3006030101020101",
                 "30060201010201010000", "30080201010201010000"):
        assert of._der_firma(bytes.fromhex(malo)) is None, malo


def test_las_passkeys_de_los_limites(llave):
    of.validar_passkeys([llave.pk, Llave(rsa_=True).pk])
    for malo in ({**llave.pk, "alg": -8}, {**llave.pk, "x": llave.pk["y"][:-2] + "AA"}, {**llave.pk, "origen": "http://x"},
                 {**llave.pk, "nombre": "<b>"}, {**llave.pk, "otra": 1}, {**llave.pk, "rp_id": "UPPER..x"}):
        with pytest.raises(of.ConfiguracionNoValida):
            of.validar_passkeys([malo])
    with pytest.raises(of.ConfiguracionNoValida, match="repetida"):
        of.validar_passkeys([llave.pk, llave.pk])


def test_la_asercion_webauthn(llave):
    reto = os.urandom(32)
    assert of.firma_webauthn_valida(llave.pk, reto, llave.firmar(reto)) == ""
    assert "otro lote" in of.firma_webauthn_valida(llave.pk, os.urandom(32), llave.firmar(reto))
    assert "origen" in of.firma_webauthn_valida(llave.pk, reto, llave.firmar(reto, origen="https://malo.example"))
    assert "rpId" in of.firma_webauthn_valida(llave.pk, reto, llave.firmar(reto, rp_id="malo.example"))
    assert "UP y UV" in of.firma_webauthn_valida(llave.pk, reto, llave.firmar(reto, flags=0x01))
    assert "webauthn.get" in of.firma_webauthn_valida(llave.pk, reto, llave.firmar(reto, tipo="webauthn.create"))
    otra = Llave()
    assert "no es de esa passkey" in of.firma_webauthn_valida(llave.pk, reto, {**otra.firmar(reto), "id": llave.id})
    r = Llave(rsa_=True)
    assert of.firma_webauthn_valida(r.pk, reto, r.firmar(reto)) == ""


# ── el receptor: `firmada` ───────────────────────────────────────────────────

@pytest.fixture
def banco(tmp_path, llave):
    b = Banco(tmp_path)
    b.limites["passkeys"] = [llave.pk]
    b.escribir_config()
    return b


def _sobre(llave, ordenes, contenido=b"", ahora=None, vida=300, **firma):
    lote = op.armar_lote(ordenes, int(ahora if ahora is not None else __import__("time").time()), vida)
    return json.dumps({"lote": base64.b64encode(lote).decode(), "firma": llave.firmar(hashlib.sha256(lote).digest(),
                                                                                      **firma),
                       "contenido": base64.b64encode(contenido).decode()}).encode()


def test_una_orden_firmada_se_hace(banco, llave):
    ruta = banco.p("opt/app/.env")
    assert banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")[0] == 0
    sobre = _sobre(llave, [("nodo-prueba", "leer", ["201", ruta], b"")])
    rc, out, err = banco.orden("firmada 201 0", entrada=sobre)
    assert rc == 0 and out == b"A=1\n", err
    assert "firmada por la passkey «llave»" in banco.registro_texto()
    # La misma, otra vez: no.
    rc, _o, err = banco.orden("firmada 201 0", entrada=sobre)
    assert rc == of.FIRMA and "ya se usó" in err


def test_la_firma_se_comprueba_entera(banco, llave):
    ruta = banco.p("opt/app/.env")
    leer = [("nodo-prueba", "leer", ["201", ruta], b"")]
    casos = [
        (_sobre(llave, [("otro-nodo", "leer", ["201", ruta], b"")]), "otra máquina"),
        (_sobre(llave, leer, origen="https://malo.example"), "otro origen"),
        (_sobre(llave, leer, flags=0x01), "UP y UV"),
        (_sobre(Llave(), leer), "no tiene registrada"),
        (_sobre(llave, leer, ahora=1_000_000), "caducó"),
        (_sobre(llave, [("nodo-prueba", "firmada", ["201", "0"], b"")]), "no es una operación que se pueda firmar"),
        (_sobre(llave, [("nodo-prueba", "leer", ["129", ruta], b"")]), "otro objetivo"),
        (b"no es json", "forma esperada"),
    ]
    for sobre, motivo in casos:
        rc, _o, err = banco.orden("firmada 201 0", entrada=sobre)
        assert rc == of.FIRMA and motivo in err, (motivo, err)
    rc, _o, err = banco.orden("firmada 201 1", entrada=_sobre(llave, leer))
    assert rc == of.FIRMA and "no tiene esa orden" in err
    # Un lote que dura más de lo permitido no vale aunque la firma sí.
    lote = json.loads(op.armar_lote(leer, 10**9)).copy()
    lote["caduca"] = lote["emitido"] + of.MAX_VIDA_LOTE + 1
    crudo = json.dumps(lote).encode()
    sobre = json.dumps({"lote": base64.b64encode(crudo).decode(), "contenido": "",
                        "firma": llave.firmar(hashlib.sha256(crudo).digest())}).encode()
    rc, _o, err = banco.orden("firmada 201 0", entrada=sobre)
    assert rc == of.FIRMA and "fechas" in err


def test_el_contenido_tiene_que_ser_el_firmado(banco, llave):
    ruta = banco.p("opt/app/.env")
    lote = op.armar_lote([("nodo-prueba", "escribir", ["201", ruta, "0600", "nuevo", "-", "20260101-010101",
                                                       hashlib.sha256(b"A=1\n").hexdigest()], b"A=1\n")],
                         int(__import__("time").time()))
    firma = llave.firmar(hashlib.sha256(lote).digest())
    sobre = lambda c: json.dumps({"lote": base64.b64encode(lote).decode(), "firma": firma,  # noqa: E731
                                  "contenido": base64.b64encode(c).decode()}).encode()
    rc, _o, err = banco.orden("firmada 201 0", entrada=sobre(b"A=2\n"))
    assert rc == of.FIRMA and "no es el firmado" in err and not os.path.exists(ruta)
    rc, _o, err = banco.orden("firmada 201 0", entrada=sobre(b"A=1\n"))
    assert rc == 0, err
    assert open(ruta, "rb").read() == b"A=1\n"


def test_con_passkeys_la_clave_de_entrada_pide_firma(banco, llave):
    linea = "ssh-ed25519 " + base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(32)).decode()
    rc, _o, err = banco.orden("entrada nodo anadir", entrada=(linea + "\n").encode())
    assert rc == of.FIRMA and "firma de tu passkey" in err
    assert banco.orden("entrada nodo leer")[0] != of.FIRMA, "leer no pide firma"
    rc, _o, err = banco.orden("firmada nodo 0", entrada=_sobre(llave, [("nodo-prueba", "entrada", ["nodo", "anadir"],
                                                                         (linea + "\n").encode())],
                                                               (linea + "\n").encode()))
    assert rc != of.FIRMA, err                  # pasó la firma; lo de después (authorized_keys del banco) es otra cosa
    # Sin passkeys, como antes.
    banco.limites.pop("passkeys")
    banco.escribir_config()
    assert banco.orden("entrada nodo anadir", entrada=(linea + "\n").encode())[0] != of.FIRMA


def test_el_inventario_dice_las_passkeys(banco, llave):
    rc, out, _e = banco.orden("inventario nodo")
    assert rc == 0 and json.loads(out)["passkeys"] == [{"id": llave.id, "nombre": "llave"}]


def test_el_cliente_traduce_el_codigo_de_firma():
    assert op.MAPA_CODIGOS[of.FIRMA] is op.NecesitaFirma and issubclass(op.NecesitaFirma, op.OrdenRechazada)


# ── la consola ──────────────────────────────────────────────────────────────

def _limites_en(raiz, lim):
    ruta = raiz / "etc/boveda" / of.LIMITES_NOMBRE
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(lim))
    return ruta


def test_passkey_desde_la_consola(tmp_path, llave):
    ruta = _limites_en(tmp_path, {"version": 1, "nodo": "n5", "cts": ["201"], "raices": ["/opt"], "raices_nodo": []})
    orden = PF.orden_consola({**llave.pk, "creada": "x", "por": "y"})
    dato = orden.split("--passkey ")[1]
    vistos = []
    cambios = IN.cambiar_passkeys(str(tmp_path), [dato], [], registrar=vistos.append)
    assert cambios == [f"añadida «llave» {PF.huella(llave.pk)}"] and vistos
    assert json.loads(ruta.read_text())["passkeys"] == [llave.pk]
    assert IN.cambiar_passkeys(str(tmp_path), [dato], []) == []
    with pytest.raises(IN.ErrorInstalacion, match="cópiala entera"):
        IN.cambiar_passkeys(str(tmp_path), [dato[:-4]], [])
    with pytest.raises(IN.ErrorInstalacion, match="no tiene la passkey"):
        IN.cambiar_passkeys(str(tmp_path), [], ["otra"])
    assert IN.cambiar_passkeys(str(tmp_path), [], [llave.id]) == ["quitada «llave»"]
    assert "passkeys" not in json.loads(ruta.read_text())
    assert IN.main(["--passkey", dato, "--nodo", "n5", "--raiz", str(tmp_path)]) == 2
    assert IN.main(["--passkey", dato, "--raiz", str(tmp_path)]) == 0
    assert json.loads(ruta.read_text())["passkeys"] == [llave.pk]


# ── el motor de la clave de entrada, con firma ──────────────────────────────

class _Con:
    """Un nodo que pide firma para cambiar su clave de entrada, y apunta lo que le llega firmado."""

    def __init__(self):
        self.conexiones, self.maquinas = {"n5": object()}, set()
        self.libres = type("L", (), {"conexiones": {}})()
        self.firmados, self.llamadas = [], []

    def lugar_nodo(self, n):
        return op.Lugar(n, "nodo")

    def entrada(self, lugar, accion, linea, firmado=None):
        self.llamadas.append((lugar.nodo, accion, firmado is not None))
        if firmado is None:
            raise op.NecesitaFirma("entrada: código 10")
        self.firmados.append(firmado)
        return [linea]

    def cerrojo_leer(self, lugar):
        raise op.NoExiste("no")


def test_el_motor_pide_firma_y_la_usa(tmp_path, monkeypatch):
    estado = tmp_path
    (estado / ".ssh").mkdir()

    def keygen(destino):
        destino.write_text("privada")
        blob = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + os.urandom(32)
        (destino.parent / (destino.name + ".pub")).write_text("ssh-ed25519 " + base64.b64encode(blob).decode() + " x\n")
    monkeypatch.setattr(CE, "_generar", lambda d, k="": keygen(d))
    keygen(estado / ".ssh/id_ed25519_nodos")
    monkeypatch.setattr(CE, "_solo_la_de_ahora", lambda c: None)
    c = _Con()
    rc, out = CE.ejecutar("empezar", estado, conector=lambda: c)
    assert rc == 1 and out["firma"] and out["sitios"][0]["estado"] == CE.FIRMA
    rc, prep = CE.ejecutar("preparar", estado, conector=lambda: c, ahora=1000)
    lote = json.loads(base64.b64decode(prep["lote"]))
    assert [(o["nodo"], o["args"]) for o in lote["ordenes"]] == [("n5", ["nodo", "anadir"]), ("n5", ["nodo", "dejar"]),
                                                                ("n5", ["nodo", "dejar"])]
    assert [o["accion"] for o in prep["ordenes"]] == ["anadir", "dejar", "dejar"]
    rc, out = CE.ejecutar("seguir", estado, conector=lambda: c,
                          firmado={"lote": prep["lote"], "firma": {"id": "x"}})
    assert rc == 0, out
    assert [f[2] for f in c.firmados] == [0, 1], "añadir con la orden 0 y dejar sola la nueva con la 1"
    assert out["fase"] == "ninguna"


def test_sin_lote_firmado_el_motor_no_sigue(tmp_path):
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh/id_ed25519_nodos").write_text("x")
    with pytest.raises(CE.ErrorClave, match="forma esperada"):
        CE.ejecutar("estado", tmp_path, firmado={"lote": "no-base64!"})


# ── la web: Configuración › Firma y firmar un lote ──────────────────────────

@pytest.fixture
def app_url(estado, doble, reloj, desbloqueo_simulado):
    return create_app(hacer_config(estado, url=ORIGEN), motor=doble, reloj=reloj)


@pytest.fixture
def con_url(app_url):
    n = Navegador(app_url, HTTP_HOST=RP_ID, wsgi_url_scheme="https")
    n.get("/")
    assert n.desbloquear().status_code == 302
    return n


def _alta(estado, llave):
    PF._guardar(estado, [{**llave.pk, "creada": "2026-12-21T00:00:00+00:00", "por": "ana@web"}])


def test_configuracion_lleva_a_firma(abierto):
    assert 'href="/configuracion/firma"' in abierto.get("/configuracion").get_data(as_text=True)
    html = abierto.get("/configuracion/firma").get_data(as_text=True)
    assert 'id="sin-url"' in html and "BOVEDA_URL" in html


def test_la_pagina_da_la_orden_de_consola(con_url, estado, llave):
    _alta(estado, llave)
    html = con_url.get("/configuracion/firma").get_data(as_text=True)
    assert 'id="alta-firma"' in html and PF.huella(llave.pk) in html and "--passkey " in html
    assert "privada" not in json.dumps(PF.cargar(estado))
    r = con_url.post("/configuracion/firma/quitar", {"id": llave.id})
    assert r.status_code == 200 and "--quitar-passkey " + llave.id in r.get_data(as_text=True)
    assert PF.cargar(estado) == []
    # Una guardada que no vale (otro algoritmo, un punto que no es de la curva) no se carga ni se ofrece.
    PF._guardar(estado, [{**llave.pk, "alg": -8}, {**llave.pk, "id": b64u(b"otra" * 4), "y": llave.pk["x"]}])
    assert PF.cargar(estado) == []


def test_registrar_una_passkey_de_firma(con_url, estado, monkeypatch, llave):
    import cbor2
    cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: base64.urlsafe_b64decode(llave.pk["x"] + "="),
                        -3: base64.urlsafe_b64decode(llave.pk["y"] + "=")})
    monkeypatch.setattr(PK, "verificar_registro", lambda rp, resp, reto: {"id": llave.id, "clave": b64u(cose),
                                                                          "contador": 0})
    r = con_url.post("/configuracion/firma/opciones-registro", {})
    assert r.status_code == 200 and json.loads(r.get_data())["pubKeyCredParams"]
    assert {p["alg"] for p in json.loads(r.get_data())["pubKeyCredParams"]} == {-7, -257}
    r = con_url.post("/configuracion/firma/registrar", {"respuesta": "{}", "nombre": "llave USB"})
    assert r.status_code == 200, r.get_data(as_text=True)
    (p,) = PF.cargar(estado)
    assert PF.publica_de(p) == {**llave.pk, "nombre": "llave USB"}
    assert "passkey de firma «llave USB»" in (estado / "avisos.jsonl").read_text()
    # Sin reto (ya usado), no.
    assert con_url.post("/configuracion/firma/registrar", {"respuesta": "{}"}).status_code == 409


def _assertion(llave, reto):
    f = llave.firmar(reto)
    return json.dumps({"id": f["id"], "rawId": f["id"], "type": "public-key",
                       "response": {k: f[k] for k in ("authenticatorData", "clientDataJSON", "signature")}})


def test_firmar_la_rotacion_desde_la_web(con_url, estado, doble, llave):
    _alta(estado, llave)
    from test_050_web_inventario import BLOB
    (estado / ".ssh").mkdir(exist_ok=True)
    (estado / ".ssh/id_ed25519_nodos.pub").write_text(f"ssh-ed25519 {BLOB} boveda\n")
    doble.fase_clave = "anadiendo"
    doble.sitios_clave = [{"nombre": "n5", "clase": "nodo", "estado": "firma", "motivo": "hace falta la firma"}]
    html = con_url.post("/destinos/clave-entrada/seguir", {}).get_data(as_text=True)
    assert 'id="falta-firma"' in html
    r = con_url.post("/destinos/clave-entrada/firmar", {"para": "seguir"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/firmar")
    html = con_url.get("/firmar").get_data(as_text=True)
    assert "En n5: añadir la clave" in html and "data-firma-lote" in html
    op_ = json.loads(con_url.post("/firmar/opciones", {}).get_data())
    assert op_["rpId"] == RP_ID and op_["allowCredentials"] == [{"type": "public-key", "id": llave.id}]
    reto = base64.urlsafe_b64decode(op_["challenge"] + "=")
    # Una firma mala no llega al motor.
    r = con_url.post("/firmar/enviar", {"respuesta": _assertion(Llave(id_=llave.id), reto)})
    assert r.status_code == 400 and not doble.firmados
    assert "no valió" in (estado / "avisos.jsonl").read_text()
    assert con_url.post("/firmar/opciones", {}).status_code == 409, "un intento gasta la pendiente"
    # La pendiente se gastó: hay que volver a pedirla.
    con_url.post("/destinos/clave-entrada/firmar", {"para": "seguir"})
    reto = base64.urlsafe_b64decode(json.loads(con_url.post("/firmar/opciones", {}).get_data())["challenge"] + "=")
    r = con_url.post("/firmar/enviar", {"respuesta": _assertion(llave, reto)})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert ("clave_entrada", "seguir", "--firmado") in doble.llamadas
    (f,) = doble.firmados
    lote = base64.b64decode(f["lote"])
    assert of.firma_webauthn_valida(llave.pk, hashlib.sha256(lote).digest(), f["firma"]) == ""
    html = con_url.get(json.loads(r.get_data())["ir"]).get_data(as_text=True)
    assert "rotada" in html


def test_firmar_sin_nada_pendiente(con_url):
    assert "No hay nada esperando" in con_url.get("/firmar").get_data(as_text=True)
    assert con_url.post("/firmar/opciones", {}).status_code == 409
    assert con_url.post("/firmar/enviar", {"respuesta": "{}"}).status_code == 409


def test_firmar_pide_la_sesion(nav):
    assert nav.post("/firmar/enviar", {}).status_code == 403
    assert nav.post("/configuracion/firma/registrar", {}).status_code == 403


def test_el_cliente_arma_el_sobre_de_firmada():
    o = op.Orden({}, None)
    linea = "ssh-ed25519 " + base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(32)).decode()
    pedidos = []

    def correr(lugar, op_, args, entrada, tope):
        pedidos.append((op_, args, json.loads(entrada)))
        return (linea + "\n").encode()
    o._correr = correr
    lote = op.armar_lote([("n5", "entrada", ["nodo", "anadir"], (linea + "\n").encode())], 1000)
    assert o.entrada(op.Lugar("n5", "nodo"), "anadir", linea, firmado=(lote, {"id": "x"}, 0)) == [linea]
    ((op_, args, sobre),) = pedidos
    assert op_ == "firmada" and args == ["0"] and base64.b64decode(sobre["lote"]) == lote
    assert base64.b64decode(sobre["contenido"]) == (linea + "\n").encode() and sobre["firma"] == {"id": "x"}
    d = json.loads(lote)
    assert d["ordenes"][0]["contenido"] == hashlib.sha256((linea + "\n").encode()).hexdigest()
    assert d["caduca"] - d["emitido"] == 300 and len(d["nonce"]) == 32
    with pytest.raises(op.OrdenRechazada):
        op.armar_lote([], 1000)
    with pytest.raises(op.OrdenRechazada):
        o.firmada(op.Lugar("n5", "nodo"), ("no bytes", {}, 0), b"")
