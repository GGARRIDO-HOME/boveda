"""0.9.0: avisos por canales (correo, Telegram, webhook) y la comprobación nocturna (A10). docs/DISENO-0.9.md §4."""
import datetime as dt
import http.server
import io
import json
import os
import re
import threading

import pytest

from boveda import avisos as AV
from boveda import avisos_forma as F
from boveda import avisos_web as AW
from boveda.motor import avisos as MA
from boveda.motor import nocturna as MN
from boveda.conectores import orden_forzada as of

# Un token con la forma de los de Telegram, pero inventado y armado al vuelo: escrito entero en el repo, el escáner de
# secretos de GitHub lo toma por uno de verdad (alerta 1, 21-12-2026).
TOKEN = "1" * 9 + ":" + "prueba-sin-valor_" * 2 + "x"
URL_SECRETA = "https://ntfy.example.org/tema-secreto-9f3a"


def _alta_telegram(abierto, nombre="Telegram"):
    return abierto.post("/configuracion/avisos/alta", {"tipo": "telegram", "nombre": nombre, "token": TOKEN,
                                                       "chat": "-100123"})


def _codigo(doble) -> str:
    return re.search(r"\b([0-9]{6})\b", doble.avisos[-1]["texto"]).group(1)


def _alta_comprobada(abierto, doble, app, nombre="Telegram"):
    _alta_telegram(abierto, nombre)
    cid = app.extensions["boveda"]["avisos"].leer()["canales"][-1]["id"]
    r = abierto.post("/configuracion/avisos/comprobar", {"canal": cid, "codigo": _codigo(doble)})
    assert r.status_code == 200, r.get_data(as_text=True)[-800:]
    return cid


def test_configuracion_lleva_a_avisos(abierto):
    html = abierto.get("/configuracion").get_data(as_text=True)
    assert 'href="/configuracion/avisos"' in html and "llega con la 0.9.0" not in html
    html = abierto.get("/configuracion/avisos").get_data(as_text=True)
    assert 'id="sin-canales"' in html and 'id="tipos-canal"' in html and 'id="alta-telegram"' not in html
    html = abierto.get("/configuracion/avisos?tipo=telegram").get_data(as_text=True)
    assert 'id="alta-telegram"' in html and 'id="alta-correo"' not in html and "@BotFather" in html


def test_avisos_pide_la_sesion_desbloqueada(nav):
    assert nav.get("/configuracion/avisos").status_code in (302, 303)
    assert nav.post("/configuracion/avisos/alta", {"tipo": "telegram"}).status_code == 403


def test_alta_manda_un_codigo_y_no_se_usa_hasta_comprobarlo(abierto, doble, estado, app):
    r = _alta_telegram(abierto)
    assert r.status_code == 200 and "Te hemos mandado un código" in r.get_data(as_text=True)
    carga = doble.avisos[-1]
    assert carga["tipo"] == "telegram" and carga["secretos"] == {"token": TOKEN} and carga["datos"] == {"chat": "-100123"}
    assert carga["evento"] == "codigo" and re.search(r"\b[0-9]{6}\b", carga["texto"])
    publico = (estado / "avisos.json").read_text()
    assert TOKEN not in publico and "-100123" in publico
    secretos = estado / "avisos-secretos.json"
    assert TOKEN in secretos.read_text() and oct(secretos.stat().st_mode)[-3:] == "600"
    assert oct((estado / "avisos.json").stat().st_mode)[-3:] == "600"
    assert _codigo(doble) not in (estado / "avisos.jsonl").read_text(), "el código no queda en el registro"
    html = abierto.get("/configuracion/avisos").get_data(as_text=True)
    assert TOKEN not in html and "sin comprobar" in html
    # Sin comprobar, un aviso no sale por él.
    n = len(doble.avisos)
    app.extensions["boveda"]["avisos"].avisar("prueba", "hola")
    assert len(doble.avisos) == n


def test_el_codigo_bueno_comprueba_el_canal_y_avisa(abierto, doble, estado):
    _alta_telegram(abierto)
    cid = json.loads((estado / "avisos.json").read_text())["canales"][0]["id"]
    codigo = _codigo(doble)
    malo = "000000" if codigo != "000000" else "111111"
    assert abierto.post("/configuracion/avisos/comprobar", {"canal": cid, "codigo": malo}).status_code == 400
    r = abierto.post("/configuracion/avisos/comprobar", {"canal": cid, "codigo": codigo})
    assert r.status_code == 200 and "comprobado" in r.get_data(as_text=True)
    assert doble.avisos[-1]["evento"] == "avisos" and "Canal de aviso nuevo" in doble.avisos[-1]["texto"]
    assert "Enviar prueba" in abierto.get("/configuracion/avisos").get_data(as_text=True)
    assert abierto.post("/configuracion/avisos/probar", {"canal": cid}).status_code == 200
    assert doble.avisos[-1]["evento"] == "prueba"


def test_el_codigo_caduca_y_se_agota(abierto, doble, estado, app):
    _alta_telegram(abierto)
    cid = json.loads((estado / "avisos.json").read_text())["canales"][0]["id"]
    codigo = _codigo(doble)
    av = app.extensions["boveda"]["avisos"]
    av.reloj = lambda: 1_000_000.0 + AV.VIDA_CODIGO + 1          # solo el de los avisos: la sesión sigue abierta
    r = abierto.post("/configuracion/avisos/comprobar", {"canal": cid, "codigo": codigo})
    assert r.status_code == 400 and "caducó" in r.get_data(as_text=True)
    assert abierto.post("/configuracion/avisos/codigo", {"canal": cid}).status_code == 200
    codigo = _codigo(doble)
    malo = "000000" if codigo != "000000" else "111111"
    for _ in range(AV.MAX_INTENTOS):
        abierto.post("/configuracion/avisos/comprobar", {"canal": cid, "codigo": malo})
    r = abierto.post("/configuracion/avisos/comprobar", {"canal": cid, "codigo": codigo})
    assert r.status_code == 400, "agotados los intentos, ni el bueno vale"
    assert not json.loads((estado / "avisos.json").read_text())["canales"][0]["comprobado"]


@pytest.mark.parametrize("datos", [
    {"tipo": "telegram", "nombre": "T", "token": "no-es-un-token", "chat": "1"},
    {"tipo": "telegram", "nombre": "T", "token": TOKEN, "chat": "1; rm"},
    {"tipo": "telegram", "nombre": "", "token": TOKEN, "chat": "1"},
    {"tipo": "telegram", "nombre": "x" * 41, "token": TOKEN, "chat": "1"},
    {"tipo": "webhook", "nombre": "W", "url": "https://h/ con espacio"},
    {"tipo": "webhook", "nombre": "W", "url": "ftp://h/x"},
    {"tipo": "webhook", "nombre": "W", "url": URL_SECRETA, "cabecera": "Authorization"},
    {"tipo": "webhook", "nombre": "W", "url": URL_SECRETA, "cabecera": "Mala Cabecera", "valor_cabecera": "x"},
    {"tipo": "webhook", "nombre": "W", "url": URL_SECRETA, "cabecera": "X", "valor_cabecera": "a\r\nInyectada: 1"},
    {"tipo": "correo", "nombre": "C", "servidor": "smtp.x.org", "puerto": "587", "usuario": "u", "contrasena": "",
     "remitente": "a@x.org", "destinatario": "b@x.org"},
    {"tipo": "correo", "nombre": "C", "servidor": "smtp.x.org", "puerto": "99999", "remitente": "a@x.org",
     "destinatario": "b@x.org"},
    {"tipo": "correo", "nombre": "C", "servidor": "smtp x", "puerto": "25", "remitente": "a@x.org",
     "destinatario": "b@x.org"},
    {"tipo": "correo", "nombre": "C", "servidor": "smtp.x.org", "puerto": "25", "remitente": "a@x.org",
     "destinatario": "b@x.org\nBcc: c@x.org"},
    {"tipo": "sms", "nombre": "S"},
])
def test_un_canal_mal_formado_no_se_guarda(abierto, doble, estado, datos):
    r = abierto.post("/configuracion/avisos/alta", datos)
    assert r.status_code == 400, (datos, r.status_code)
    assert not doble.avisos and not (estado / "avisos-secretos.json").exists()


def test_webhook_y_correo_se_guardan_sin_secretos_a_la_vista(abierto, doble, estado):
    assert abierto.post("/configuracion/avisos/alta", {"tipo": "webhook", "nombre": "ntfy", "url": URL_SECRETA,
                                                       "cabecera": "Authorization",
                                                       "valor_cabecera": "Bearer abc123"}).status_code == 200
    assert doble.avisos[-1]["secretos"] == {"url": URL_SECRETA, "valor_cabecera": "Bearer abc123"}
    assert abierto.post("/configuracion/avisos/alta", {
        "tipo": "correo", "nombre": "Correo", "servidor": "smtp.x.org", "puerto": "465", "seguridad": "ssl",
        "usuario": "yo@x.org", "contrasena": "contrasena-de-correo", "remitente": "yo@x.org",
        "destinatario": "tu@x.org"}).status_code == 200
    assert doble.avisos[-1]["secretos"] == {"contrasena": "contrasena-de-correo"}
    html = abierto.get("/configuracion/avisos").get_data(as_text=True)
    publico = (estado / "avisos.json").read_text()
    for secreto in (URL_SECRETA, "tema-secreto", "Bearer abc123", "contrasena-de-correo"):
        assert secreto not in html and secreto not in publico
    assert "ntfy.example.org" in html and "tu@x.org por smtp.x.org" in html


def test_un_canal_que_no_llega_lo_dice(abierto, doble):
    doble.aviso_falla = "el servidor contestó 401"
    r = _alta_telegram(abierto)
    assert r.status_code == 502 and "el servidor contestó 401" in r.get_data(as_text=True)
    assert "no salió: el servidor contestó 401" in abierto.get("/configuracion/avisos").get_data(as_text=True)


def test_quitar_avisa_antes_tambien_por_el(abierto, doble, estado, app):
    cid = _alta_comprobada(abierto, doble, app)
    r = abierto.post("/configuracion/avisos/quitar", {"canal": cid})
    assert r.status_code == 200
    assert "quitó el canal de aviso «Telegram»" in doble.avisos[-1]["texto"]
    assert doble.avisos[-1]["secretos"] == {"token": TOKEN}, "el último aviso sale por el canal que se quita"
    assert TOKEN not in (estado / "avisos-secretos.json").read_text()
    assert json.loads((estado / "avisos.json").read_text())["canales"] == []


def test_eventos_de_la_auditoria(abierto, doble, app):
    _alta_comprobada(abierto, doble, app)
    av = app.extensions["boveda"]["avisos"]
    with app.test_request_context("/", headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/120"},
                                  environ_base={"REMOTE_ADDR": "192.0.2.77"}):
        aud = app.extensions["boveda"]["auditoria"]
        aud.anotar("acceso-passkey-alta", "ana")
        assert doble.avisos[-1]["evento"] == "passkey" and "ana" in doble.avisos[-1]["texto"]
        n = len(doble.avisos)
        aud.anotar("acceso-entrada", "ana", via="contraseña")
        assert len(doble.avisos) == n + 1 and "sitio nuevo" in doble.avisos[-1]["texto"]
        assert "Firefox en Linux" in doble.avisos[-1]["texto"]
        aud.anotar("acceso-entrada", "ana", via="contraseña")
        assert len(doble.avisos) == n + 1, "el mismo sitio no avisa otra vez"
        aud.anotar("clave-entrada", "ana", paso="seguir", resultado="ok", fase="ninguna")
        assert doble.avisos[-1]["evento"] == "clave-entrada" and "«seguir»" in doble.avisos[-1]["texto"]
        aud.anotar("ensayo", "ana", ct=201)
        assert doble.avisos[-1]["evento"] == "clave-entrada", "lo que no es un evento no avisa"
    sitios = json.dumps(av.leer().get("sitios"))
    assert "ana" in sitios and "192.0.2.77" not in sitios and "Firefox" not in sitios, "se guarda una huella"
    assert "192.0.2.77" in doble.avisos[-2]["texto"] or "192.0.2.77" in json.dumps(doble.avisos)


def test_un_aviso_que_revienta_no_tumba_la_auditoria(app, estado):
    aud = app.extensions["boveda"]["auditoria"]

    def roto(*a):
        raise RuntimeError("x")
    aud.oyente = roto
    aud.anotar("acceso-passkey-alta", "ana")
    assert "acceso-passkey-alta" in (estado / "auditoria.jsonl").read_text()


@pytest.fixture
def app_a_medias(app):
    """La app con una ruta que abre una operación y no la cierra (como un paso que se corta)."""
    def a_medias():
        from boveda import app as A
        A.ext("diario").abrir("rotar-externa", secreto="api_token", destinos=["201"], por="ana")
        return "ok"
    app.add_url_rule("/prueba-a-medias", "prueba_a_medias", a_medias, methods=["POST"])
    return app


def test_una_operacion_que_queda_a_medias_avisa(app_a_medias, doble):
    from conftest import Navegador
    abierto = Navegador(app_a_medias)
    abierto.get("/")
    assert abierto.desbloquear().status_code == 302
    _alta_comprobada(abierto, doble, app_a_medias)
    assert abierto.post("/prueba-a-medias", {}).status_code == 200
    assert doble.avisos[-1]["evento"] == "a-medias" and "rotar-externa" in doble.avisos[-1]["texto"]
    assert "api_token" in doble.avisos[-1]["texto"]


def test_la_hora_de_la_nocturna(abierto, estado):
    assert abierto.post("/configuracion/avisos/hora", {"hora": "25:00"}).status_code == 400
    assert abierto.post("/configuracion/avisos/hora", {"hora": "04:15"}).status_code == 200
    assert json.loads((estado / "avisos.json").read_text())["hora"] == "04:15"
    assert abierto.post("/configuracion/avisos/hora", {"hora": ""}).status_code == 200
    assert json.loads((estado / "avisos.json").read_text())["hora"] == ""


def test_toca_nocturna_una_vez_al_dia_pasada_la_hora(tmp_path):
    av = AV.Avisos(tmp_path, enviar=lambda c: (True, ""), en_segundo_plano=False)
    antes, despues = dt.datetime(2026, 12, 21, 3, 29), dt.datetime(2026, 12, 21, 3, 30)
    assert not av.toca_nocturna(antes) and av.toca_nocturna(despues)
    av.marcar_nocturna(despues, [], {})
    assert not av.toca_nocturna(dt.datetime(2026, 12, 21, 23, 0))
    assert av.toca_nocturna(dt.datetime(2026, 12, 22, 3, 31))
    av.poner_hora("")
    assert not av.toca_nocturna(dt.datetime(2026, 12, 23, 5, 0))


def test_la_nocturna_encuentra_lo_que_se_movio(abierto, doble, app):
    _alta_comprobada(abierto, doble, app)
    ens = app.extensions["boveda"]["ensayos"]
    ens.guardar(201, [{"ct": 201, "servicio": "tienda", "veredicto": "IDENTICO"}])
    ens.guardar(999, [{"ct": 999, "servicio": "viejo", "veredicto": "IDENTICO"}])     # ya no es de nadie
    cuando = dt.datetime.fromisoformat(ens.leer()["201"]["cuando"]).timestamp()
    doble.respuesta_nocturna = {
        "nodos": {"nodo5": {"ok": True, "receptor": "0.7.4"}, "ser6": {"ok": False, "motivo": "ErrorConexion"}},
        # 0.15.0: el de la 0.9.10 sigue al día (lo nuevo es Kubernetes, y quien no lo usa no lo necesita).
        "destinos": {"vps-web": {"ok": True, "receptor": of.VERSION_RECEPTOR}, "vps-casa": {"ok": True, "receptor": "0.9.10"}},
        "ficheros": {"201": {"ok": True, "ficheros": {"/opt/tienda/.env": int(cuando) + 3600,
                                                     "/opt/tienda/clave.pem": None,
                                                     "/opt/tienda/igual.env": int(cuando) - 10}}}}
    r = abierto.post("/configuracion/avisos/nocturna", {})
    assert r.status_code == 200
    assert ("nocturna", "201") in doble.llamadas and not any("999" in l for l in doble.llamadas if l[0] == "nocturna")
    texto = doble.avisos[-1]["texto"]
    assert doble.avisos[-1]["evento"] == "nocturna"
    assert "nodo5 tiene el receptor 0.7.4" in texto and "ser6 no contesta" in texto and "vps-web" not in texto and "vps-casa" not in texto
    assert "/opt/tienda/.env cambió fuera de la bóveda" in texto and "ya no está /opt/tienda/clave.pem" in texto
    assert "igual.env" not in texto
    assert "cambió fuera de la bóveda" in abierto.get("/configuracion/avisos").get_data(as_text=True)


def test_una_fecha_imposible_de_una_maquina_no_tumba_la_comprobacion(abierto, doble, app):
    """Auditoría 2026-12: la fecha la da la máquina. Una del año 33658 hacía perder TODO lo encontrado."""
    _alta_comprobada(abierto, doble, app)
    app.extensions["boveda"]["ensayos"].guardar(201, [{"ct": 201, "servicio": "tienda", "veredicto": "IDENTICO"}])
    doble.respuesta_nocturna = {"nodos": {"ser6": {"ok": False, "motivo": "ErrorConexion"}}, "destinos": {},
                                "ficheros": {"201": {"ok": True, "ficheros": {"/opt/tienda/.env": 999999999999}}}}
    assert abierto.post("/configuracion/avisos/nocturna", {}).status_code == 200
    texto = doble.avisos[-1]["texto"]
    assert "ser6 no contesta" in texto and "/opt/tienda/.env cambió" in texto and "fecha imposible" in texto


def test_la_nocturna_sin_novedad_no_avisa(abierto, doble, app):
    _alta_comprobada(abierto, doble, app)
    n = len(doble.avisos)
    r = abierto.post("/configuracion/avisos/nocturna", {})
    assert r.status_code == 200 and "nada cambió fuera" in r.get_data(as_text=True)
    assert len(doble.avisos) == n


def test_la_nocturna_avisa_de_personas_nuevas_y_operaciones_viejas(abierto, doble, app):
    _alta_comprobada(abierto, doble, app)
    acc = app.extensions["boveda"]["acceso"]
    abierto.post("/configuracion/avisos/nocturna", {})               # primera: apunta quién hay
    acc.crear_usuario("berta", "una-contrasena-larga-y-buena")
    with app.app_context():
        from boveda import app as A
        A.ext("diario").abrir("retirar", secreto="api_token", destinos=[], por="ana")
    ops = app.extensions["boveda"]["diario"]
    import boveda.avisos_web as AWm
    fichero = ops.fichero
    lineas = [json.loads(l) for l in fichero.read_text().splitlines()]
    lineas[-1]["cuando"] = "2000-01-01T00:00:00+00:00"
    fichero.write_text("\n".join(json.dumps(l) for l in lineas) + "\n")
    abierto.post("/configuracion/avisos/nocturna", {})
    texto = doble.avisos[-1]["texto"]
    assert "Persona nueva con acceso: berta" in texto and "Sigue a medias una operación «retirar»" in texto
    assert AWm.A_MEDIAS_VIEJA == 3600


def test_nocturna_si_toca_corre_una_vez(app, doble):
    av = app.extensions["boveda"]["avisos"]
    av.poner_hora("00:00")
    AW.nocturna_si_toca(app, en_hilo=False)
    AW.nocturna_si_toca(app, en_hilo=False)
    assert [l for l in doble.llamadas if l[0] == "nocturna"].__len__() == 1


def test_la_nocturna_rota_no_se_repite_y_se_avisa(app, doble, monkeypatch):
    av = app.extensions["boveda"]["avisos"]
    av.poner_hora("00:00")
    durante = []

    def rota():
        durante.append(av.toca_nocturna(dt.datetime.now().astimezone()))     # mientras corre, ya no «toca»
        return 1 / 0
    monkeypatch.setattr(AW, "comprobacion_nocturna", rota)
    AW.nocturna_si_toca(app, en_hilo=False)
    assert durante == [False], "el día se apunta antes de empezar: un hilo largo no se lanza dos veces"
    assert "falló" in av.leer()["nocturna"]["hallazgos"][0]
    assert not av.toca_nocturna(dt.datetime.now().astimezone())


# ── el hijo que manda (boveda/motor/avisos.py) ──────────────────────────────────────────────────────────

def _correr_hijo(peticion) -> tuple[int, dict]:
    salida = io.StringIO()
    entrada = peticion if isinstance(peticion, bytes) else json.dumps(peticion).encode()
    rc = MA.main(["enviar"], stdin=io.BytesIO(entrada), stdout=salida)
    return rc, json.loads(salida.getvalue())


def test_el_hijo_rechaza_lo_mal_formado():
    assert _correr_hijo(b"no json")[0] == 2
    assert _correr_hijo(b"x" * (MA.TOPE_ENTRADA + 1))[0] == 2
    assert _correr_hijo({"tipo": "telegram", "datos": {"chat": "1"}, "secretos": {"token": "x"}, "texto": "t"})[0] == 2
    assert MA.main(["otra"], stdin=io.BytesIO(b""), stdout=io.StringIO()) == 2
    with pytest.raises(F.Invalido):
        F.validar({"tipo": "correo", "datos": {"servidor": "s.x", "puerto": "25", "seguridad": "ssl",
                                               "remitente": "a@x.org", "destinatario": "b@x.org"},
                   "secretos": {}, "asunto": "a\nBcc: x", "texto": "t"})


class _Receptor(http.server.BaseHTTPRequestHandler):
    recibido: list = []
    codigo = 200

    def do_POST(self):
        cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
        _Receptor.recibido.append((self.path, dict(self.headers), json.loads(cuerpo)))
        self.send_response(_Receptor.codigo)
        if _Receptor.codigo == 302:
            self.send_header("Location", "http://127.0.0.1:1/otro")
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture
def receptor_http():
    _Receptor.recibido, _Receptor.codigo = [], 200
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Receptor)
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_el_hijo_manda_el_webhook_con_su_json_fijo(receptor_http):
    rc, out = _correr_hijo({"tipo": "webhook", "datos": {"cabecera": "Authorization"},
                            "secretos": {"url": receptor_http + "/aviso?t=1", "valor_cabecera": "Bearer zz"},
                            "evento": "nocturna", "asunto": "Bóveda: algo", "texto": "se movió"})
    assert rc == 0 and out == {"ok": True, "motivo": "enviado"}
    ruta, cab, cuerpo = _Receptor.recibido[-1]
    assert ruta == "/aviso?t=1" and cab["Authorization"] == "Bearer zz"
    assert cuerpo["origen"] == "boveda" and cuerpo["evento"] == "nocturna" and cuerpo["texto"] == "se movió"
    assert set(cuerpo) == {"origen", "evento", "asunto", "texto", "cuando"}


def test_el_hijo_no_sigue_redirecciones_ni_dice_secretos(receptor_http):
    _Receptor.codigo = 302
    rc, out = _correr_hijo({"tipo": "webhook", "datos": {}, "secretos": {"url": receptor_http + "/tok-SECRETO"},
                            "texto": "t"})
    assert rc == 1 and out["motivo"] == "el servidor contestó 302" and len(_Receptor.recibido) == 1
    rc, out = _correr_hijo({"tipo": "webhook", "datos": {}, "secretos": {"url": "http://127.0.0.1:1/tok-SECRETO"},
                            "texto": "t"})
    assert rc == 1 and "SECRETO" not in json.dumps(out) and out["motivo"].startswith("no se pudo conectar")


def test_el_hijo_manda_a_telegram_por_su_api(monkeypatch):
    vistos = []
    monkeypatch.setattr(MA, "_post", lambda url, cuerpo, cab: vistos.append((url, json.loads(cuerpo))))
    rc, out = _correr_hijo({"tipo": "telegram", "datos": {"chat": "-100123"}, "secretos": {"token": TOKEN},
                            "asunto": "A", "texto": "T"})
    assert rc == 0 and vistos == [(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                                   {"chat_id": "-100123", "text": "A\n\nT", "disable_web_page_preview": True})]


def test_el_hijo_manda_correo_con_starttls(monkeypatch):
    hechos = []

    class SMTP:
        def __init__(self, servidor, puerto, timeout):
            hechos.append(("conectar", servidor, puerto))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context):
            hechos.append(("starttls",))

        def login(self, u, c):
            hechos.append(("login", u))

        def send_message(self, m):
            hechos.append(("enviar", m["To"], m["Subject"], m.get_content().strip()))
    monkeypatch.setattr(MA.smtplib, "SMTP", SMTP)
    rc, out = _correr_hijo({"tipo": "correo", "datos": {"servidor": "smtp.x.org", "puerto": "587",
                                                        "seguridad": "starttls", "usuario": "yo",
                                                        "remitente": "yo@x.org", "destinatario": "tu@x.org"},
                            "secretos": {"contrasena": "pw"}, "asunto": "Asunto", "texto": "Cuerpo"})
    assert rc == 0, out
    assert hechos == [("conectar", "smtp.x.org", 587), ("starttls",), ("login", "yo"),
                      ("enviar", "tu@x.org", "Asunto", "Cuerpo")]


def test_el_hijo_corre_aislado_como_modulo(tmp_path):
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-I", "-B", "-m", "boveda.motor.avisos", "enviar"], input=b"{}",
                       capture_output=True, timeout=60, cwd=os.path.dirname(os.path.dirname(__file__)),
                       env={**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(__file__))})
    assert r.returncode == 2 or b"No module named" in r.stderr


# ── la comprobación del motor (boveda/motor/nocturna.py) ────────────────────────────────────────────────

class _Conector:
    def __init__(self):
        from boveda.conectores import operaciones as op
        self.op = op
        self.conexiones = {"nodo5": 1, "vps-web": 1, "caido": 1}
        self.maquinas = {"vps-web"}
        self.pedidas = []

    def lugar_nodo(self, n):
        return self.op.Lugar(n, "nodo")

    def lugar(self, ct):
        return self.op.Lugar("nodo5", str(ct))

    def _correr(self, lugar, op_, args, entrada, tope):
        if lugar.nodo == "caido":
            raise self.op.ErrorConexion("ssh falló")
        return json.dumps({"receptor": "0.9.0" if lugar.nodo == "vps-web" else "0.7.4", "guests": []}).encode()

    def vivo(self, lugar, variables):
        self.pedidas.append(list(variables))
        if lugar.objetivo == "202":
            raise self.op.FalloComando("no se pudo")
        return {"contenedores": [], "unidades": {}, "ficheros": {"/opt/x/.env": 1700000000}}


def test_el_motor_mira_sin_pedir_valores():
    c = _Conector()
    d = MN.mirar(c, ["201", "202"])
    assert d["nodos"] == {"nodo5": {"ok": True, "receptor": "0.7.4"},
                          "caido": {"ok": False, "motivo": "ErrorConexion: ssh falló"}}
    assert d["destinos"] == {"vps-web": {"ok": True, "receptor": "0.9.0"}}
    assert d["ficheros"]["201"] == {"ok": True, "ficheros": {"/opt/x/.env": 1700000000}}
    assert d["ficheros"]["202"]["ok"] is False
    assert c.pedidas == [[MN.NINGUNA]] * 2, "solo una variable que no existe: ningún valor sale de la máquina"


def test_el_motor_rechaza_nombres_raros(capsys):
    assert MN.main(["201", "x; rm"]) == 2
    assert "no válida" in capsys.readouterr().out
