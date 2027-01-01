"""Seguridad de la web (encargo 8, puntos 1-11) con el doble del motor.
Cada prueba tiene que FALLAR si se rompe el punto que vigila."""
import logging
import re

import pytest

from boveda import seguridad as S
from boveda.config import Config, ErrorConfig
from conftest import FRASE, VALOR_RARO, Navegador, hacer_config
from boveda.app import CSP, create_app
from boveda.motor.doble import MotorDoble
from boveda.registros import Diario


# ── 2. CSRF y cookies ─────────────────────────────────────────────────────────
RUTAS_POST = ["/desbloquear", "/bloquear", "/salud/verificar", "/secretos/nuevo", "/programas/tienda/asignar",
              "/entregar/ensayo", "/entregar/aplicar", "/programas/nuevo", "/secretos/api_token/rotar/ensayo",
              "/secretos/api_token/rotar/aplicar", "/secretos/libre_jwt/retirar/ensayo",
              "/secretos/libre_jwt/retirar/aplicar", "/secretos/api_token/revelar", "/adoptar/201",
              "/guardar/commit", "/guardar/subir", "/motor/aceptar", "/operaciones/reanudar",
              "/secretos/api_token/copias", "/secretos/api_token/rotar/entregar", "/secretos/api_token/rotar/cancelar",
              "/secretos/servicio_ia_bd/bd/marcar", "/programas/tienda/datos/ensayo", "/programas/tienda/datos/aplicar",
              "/programas/tienda/valores/ensayo", "/programas/tienda/valores/aplicar",
              "/programas/tienda/mover/ensayo", "/programas/tienda/mover/aplicar",
              "/programas/tienda/retirar/ensayo", "/programas/tienda/retirar/aplicar",
              "/programas/tienda/destinos/ensayo", "/programas/tienda/destinos/aplicar"]


@pytest.mark.parametrize("ruta", RUTAS_POST)
def test_post_sin_csrf_403(abierto, ruta):
    assert abierto.post(ruta, {"frase": FRASE}, csrf=False).status_code == 403


@pytest.mark.parametrize("ruta", ["/desbloquear", "/secretos/nuevo", "/guardar/commit"])
def test_post_con_csrf_falso_403(abierto, ruta):
    r = abierto.c.post(ruta, data={"_csrf": "inventado", "frase": FRASE})
    assert r.status_code == 403


def test_post_sin_cookie_403(app):
    c = app.test_client()
    assert c.post("/desbloquear", data={"frase": FRASE, "_csrf": "x"}).status_code == 403


def test_cookie_httponly_samesite_y_secure_segun_config(estado, doble, reloj, desbloqueo_simulado):
    for segura in (True, False):
        app = create_app(hacer_config(estado, cookie_segura=segura), motor=doble, reloj=reloj)
        cab = app.test_client().get("/salud").headers.get("Set-Cookie")
        assert "HttpOnly" in cab and "SameSite=Strict" in cab
        assert ("Secure" in cab) is segura


def test_desbloquear_cambia_la_cookie(nav):
    antes = nav.c.get_cookie("boveda_sid").value
    nav.desbloquear()
    assert nav.c.get_cookie("boveda_sid").value != antes


# ── 8. Cabeceras ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("ruta", ["/salud", "/secretos", "/desbloquear", "/static/estilo.css", "/no-existe"])
def test_cabeceras(nav, ruta):
    r = nav.get(ruta)
    assert r.headers["Content-Security-Policy"] == CSP == \
        "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert r.headers["Cache-Control"] == "no-store"


def test_sin_js_de_terceros_ni_estilos_en_linea(abierto):
    for ruta in ("/salud", "/secretos", "/programas/tienda", "/secretos/nuevo", "/secretos/api_token/rotar"):
        html = abierto.get(ruta).get_data(as_text=True)
        assert not re.search(r"<script(?![^>]*src=\"/static/)", html), ruta
        assert "http://" not in re.sub(r'href="https?://[^"]*"', "", html).replace("ejemplo.invalid", "")
        assert " style=" not in html and "onclick" not in html, ruta


# ── 3. Límite de intentos por IP ──────────────────────────────────────────────
def test_limite_de_intentos_por_ip(app):
    a = Navegador(app, REMOTE_ADDR="10.0.0.1")
    for _ in range(5):
        assert a.desbloquear("mal").status_code == 403
    assert a.desbloquear(FRASE).status_code == 429          # ni con la buena
    b = Navegador(app, REMOTE_ADDR="10.0.0.2")
    assert b.desbloquear(FRASE).status_code == 302           # otra IP, sí


def test_limite_por_login_detras_de_tailscale_serve(estado, doble, reloj, desbloqueo_simulado):
    # Detrás de `tailscale serve` todo llega desde 127.0.0.1: el límite cuenta por
    # login, no por IP, y los fallos de uno no bloquean al otro.
    app = create_app(hacer_config(estado, logins=("a@x", "b@x")), motor=doble, reloj=reloj)
    a = Navegador(app, REMOTE_ADDR="127.0.0.1", HTTP_TAILSCALE_USER_LOGIN="a@x")
    for _ in range(5):
        assert a.desbloquear("mal").status_code == 403
    assert a.desbloquear(FRASE).status_code == 429
    b = Navegador(app, REMOTE_ADDR="127.0.0.1", HTTP_TAILSCALE_USER_LOGIN="b@x")
    assert b.desbloquear(FRASE).status_code == 302


def test_limite_se_recupera_con_el_tiempo(app, reloj):
    a = Navegador(app, REMOTE_ADDR="10.0.0.3")
    for _ in range(5):
        a.desbloquear("mal")
    reloj.avanzar(16 * 60)
    assert a.desbloquear(FRASE).status_code == 302


# ── 4. Tailscale ──────────────────────────────────────────────────────────────
@pytest.fixture
def app_ts(estado, doble, reloj, desbloqueo_simulado):
    return create_app(hacer_config(estado, logins=("dueno@github",)), motor=doble, reloj=reloj)


def test_tailscale_login_fuera_de_la_lista_403(app_ts):
    c = app_ts.test_client()
    assert c.get("/salud").status_code == 403
    assert c.get("/salud", headers={"Tailscale-User-Login": "otro@github"}).status_code == 403
    assert c.get("/salud", headers={"Tailscale-User-Login": "dueno@github"}).status_code == 200


def test_cookie_de_otro_login_no_vale(app_ts):
    c = app_ts.test_client()
    h = {"Tailscale-User-Login": "dueno@github"}
    html = c.get("/", headers=h).get_data(as_text=True)
    tok = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
    assert c.post("/desbloquear", data={"_csrf": tok, "frase": FRASE}, headers=h).status_code == 302


@pytest.mark.parametrize("escucha", ["0.0.0.0", "10.20.30.50", "::"])
def test_no_arranca_fuera_de_loopback_con_logins(escucha):
    with pytest.raises(ErrorConfig):
        Config(logins=("a@b",), escucha=escucha).comprobar_escucha()


@pytest.mark.parametrize("escucha", ["0.0.0.0", "10.20.30.50", "::"])
def test_no_arranca_fuera_de_loopback_ni_sin_logins(escucha):
    # Sin BOVEDA_LOGINS no hay ningún control de quién llega: tampoco en la LAN.
    with pytest.raises(ErrorConfig):
        Config(escucha=escucha).comprobar_escucha()


@pytest.mark.parametrize("escucha", ["127.0.0.1", "::1"])
def test_arranca_en_loopback_con_logins(escucha):
    Config(logins=("a@b",), escucha=escucha).comprobar_escucha()


def test_servidor_main_se_niega(monkeypatch, tmp_path, capsys):
    from boveda import servidor
    monkeypatch.setenv("BOVEDA_LOGINS", "dueno@github")
    monkeypatch.setenv("BOVEDA_ESCUCHA", "0.0.0.0")
    monkeypatch.setenv("BOVEDA_ESTADO", str(tmp_path))
    monkeypatch.setenv("BOVEDA_IDENTIDAD", str(tmp_path / "i.age"))
    llamado = []
    monkeypatch.setattr("waitress.serve", lambda *a, **k: llamado.append(1))
    assert servidor.main([]) == 2
    assert not llamado
    assert "127.0.0.1" in capsys.readouterr().err


# ── 9. Sesión, caducidad y revelar ───────────────────────────────────────────
def test_la_sesion_caduca_y_borra_la_identidad(abierto, app, reloj):
    sesion = app.extensions["boveda"]["sesiones"].todas()[0]
    ident = sesion.identidad
    assert ident and bytes(ident).startswith(b"AGE-SECRET-KEY")
    reloj.avanzar(14 * 60)
    assert abierto.get("/secretos/nuevo").status_code == 200       # el uso renueva
    reloj.avanzar(16 * 60)
    r = abierto.get("/secretos/nuevo")
    assert r.status_code == 302 and "/desbloquear" in r.headers["Location"]
    assert sesion.identidad is None and set(ident) == {0}           # borrada con ceros
    assert abierto.post("/secretos/nuevo", {"nombre": "x", "valor": "y" * 20}).status_code == 403


def test_sesion_desbloqueada_respeta_la_caducidad():
    s = S.Sesion(sid="a", csrf="b", creada=0, usada=0, identidad=bytearray(b"AGE-SECRET-KEY-X"), expira=100.0)
    assert s.desbloqueada(99.9)
    assert not s.desbloqueada(100.0)
    s.bloquear()
    assert not s.desbloqueada(0)


def test_el_purgador_borra_sin_peticiones(abierto, app, reloj):
    ses = app.extensions["boveda"]["sesiones"]
    s = ses.todas()[0]
    ident = s.identidad
    reloj.avanzar(16 * 60)
    ses.purgar()
    assert s.identidad is None and set(ident) == {0}


def test_bloquear_borra(abierto, app):
    s = app.extensions["boveda"]["sesiones"].todas()[0]
    ident = s.identidad
    abierto.post("/bloquear")
    assert s.identidad is None and set(ident) == {0}


def test_revelar_sin_volver_a_pedir_la_frase_403(abierto):
    assert abierto.post("/secretos/api_token/revelar").status_code == 403
    assert abierto.post("/secretos/api_token/revelar", {"frase": "mala"}).status_code == 403


def test_revelar_bloqueado_403(nav):
    assert nav.post("/secretos/api_token/revelar", {"frase": FRASE}).status_code == 403


def test_revelar_ensena_una_vez_y_audita_sin_valor(abierto, estado, doble):
    r = abierto.post("/secretos/api_token/revelar", {"frase": FRASE})
    assert r.status_code == 200
    assert doble.vault["services"]["API_TOKEN"] in r.get_data(as_text=True)
    assert r.headers["Cache-Control"] == "no-store"
    aud = (estado / "auditoria.jsonl").read_text()
    assert '"accion": "revelar"' in aud and '"secreto": "api_token"' in aud
    assert doble.vault["services"]["API_TOKEN"] not in aud


# ── 1 y 10. Ningún valor fuera de Revelar ────────────────────────────────────
def test_ningun_valor_en_html_log_diario_ni_auditoria(abierto, estado, doble, caplog):
    caplog.set_level(logging.DEBUG)
    r = abierto.post("/secretos/nuevo", {"nombre": "nuevo_raro", "seccion": "services", "modo": "externa",
                                         "origen": "pegado", "valor": VALOR_RARO})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert doble.vault["services"]["NUEVO_RARO"] == VALOR_RARO          # llega intacto al motor
    vistas = [r.get_data(as_text=True)]
    for ruta in ("/salud", "/secretos", "/secretos/nuevo_raro", "/programas", "/programas/tienda", "/actividad",
                 "/guardar", "/secretos/nuevo_raro/rotar", "/secretos/nuevo_raro/retirar", "/adoptar"):
        vistas.append(abierto.get(ruta).get_data(as_text=True))
    import html as H
    for v in vistas:
        assert VALOR_RARO not in v and H.escape(VALOR_RARO) not in v and "v4l0r" not in v
    assert "v4l0r" not in caplog.text
    for f in ("auditoria.jsonl", "diario.jsonl"):
        assert "v4l0r" not in (estado / f).read_text()
    assert '"accion": "alta"' in (estado / "auditoria.jsonl").read_text()


def test_valor_generado_no_se_ensena(abierto, doble):
    r = abierto.post("/secretos/nuevo", {"nombre": "gen", "seccion": "services", "modo": "interna",
                                         "origen": "generado", "longitud": "40", "alfabeto": "alnum"})
    v = doble.vault["services"]["GEN"]
    assert len(v) == 40 and v not in r.get_data(as_text=True)


def test_error_no_devuelve_el_valor(abierto):
    r = abierto.post("/secretos/nuevo", {"nombre": "MAL-NOMBRE", "seccion": "services", "valor": VALOR_RARO})
    assert r.status_code == 400 and "v4l0r" not in r.get_data(as_text=True)


def test_la_auditoria_rechaza_un_valor(estado):
    from boveda.registros import Auditoria, ValorEnRegistro
    a = Auditoria(estado / "a.jsonl")
    with pytest.raises(ValorEnRegistro):
        a.anotar("x", "yo", valor="algo")
    with pytest.raises(ValorEnRegistro):
        a.anotar("x", "yo", valores=[b"secreto-largo"], nota="aqui va secreto-largo")


# ── 5. Validación ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("ruta", ["/opt/../etc/x.env", "relativa/.env", "/opt/a'b/.env", '/opt/a"b', "/opt/$x/.env",
                                  "/opt/a b/.env", "/opt/x/..", "/opt/`id`"])
def test_rutas_malas_se_rechazan(abierto, ruta, doble):
    antes = doble.texto_mapa
    r = abierto.post("/programas/nuevo", {"servicio": "nuevo", "ct": "230", "ruta": ruta})
    assert r.status_code == 400
    assert doble.texto_mapa == antes


@pytest.mark.parametrize("nombre", ["Mayus", "con-guion", "con espacio", "", "a;b", "../x"])
def test_nombres_malos(abierto, nombre):
    r = abierto.post("/secretos/nuevo", {"nombre": nombre, "seccion": "services", "valor": "x" * 20})
    assert r.status_code == 400


@pytest.mark.parametrize("var", ["minus", "1EMPIEZA", "CON-GUION", "CON ESPACIO", ""])
def test_variables_malas(abierto, var):
    r = abierto.post("/programas/tienda/asignar", {"var": var, "secreto": "tienda_db"})
    assert r.status_code == 400


def test_valor_multilinea_no_cabe_en_services(abierto):
    r = abierto.post("/secretos/nuevo", {"nombre": "ml", "seccion": "services", "valor": "a\nb"})
    assert r.status_code == 400


def test_valor_multilinea_va_en_infrastructure(abierto, doble):
    r = abierto.post("/secretos/nuevo", {"nombre": "pem_x", "seccion": "infrastructure", "modo": "no_rotar",
                                         "valor": "-----BEGIN-----\nAB=C$ \"x\"\n-----END-----\n"})
    assert r.status_code == 200
    assert doble.vault["infrastructure"]["pem_x"] == "-----BEGIN-----\nAB=C$ \"x\"\n-----END-----\n"


# ── 6. Ensayo y confirmación ──────────────────────────────────────────────────
@pytest.mark.parametrize("ruta", ["/entregar/aplicar", "/secretos/tienda_db/rotar/aplicar",
                                  "/secretos/libre_jwt/retirar/aplicar"])
def test_aplicar_sin_ensayo_409(abierto, doble, ruta):
    assert abierto.post(ruta, {"pendiente": "inventado"}).status_code == 409
    assert not [x for x in doble.llamadas if x[0] in ("desplegar", "quitar_del_vault")]


def test_el_ensayo_se_usa_una_vez(abierto, doble):
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    pid = re.search(r'name="pendiente" value="([^"]+)"', html).group(1)
    assert abierto.post("/entregar/aplicar", {"pendiente": pid, "quitar_solo_ct": "1"}).status_code == 200
    assert abierto.post("/entregar/aplicar", {"pendiente": pid, "quitar_solo_ct": "1"}).status_code == 409
    assert [x for x in doble.llamadas if x[0] == "desplegar"] == [("desplegar", 201)]


def test_el_ensayo_caduca(abierto, reloj):
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    pid = re.search(r'name="pendiente" value="([^"]+)"', html).group(1)
    reloj.avanzar(11 * 60)
    abierto.get("/salud")
    assert abierto.post("/entregar/aplicar", {"pendiente": pid}).status_code == 409


def test_ensayo_con_error_no_deja_entregar(abierto, doble):
    doble.fallar["ensayo"] = "no se pudo leer el CT"
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    assert 'name="pendiente"' not in html


# ── 7. Un solo escritor ───────────────────────────────────────────────────────
def test_cerrojo_ocupado_409(abierto, doble):
    doble.ocupado_por = "boveda rotar x (alguien@cli)"
    r = abierto.post("/secretos/nuevo", {"nombre": "x1", "valor": "y" * 20})
    assert r.status_code == 409 and "ocupada" in r.get_data(as_text=True)
    assert "boveda rotar x" in abierto.get("/salud").get_data(as_text=True)


def test_operacion_abierta_409(abierto, estado):
    from boveda.registros import Diario
    Diario(estado).abrir("rotar", "tienda_db", ["201"], "cli")
    r = abierto.post("/secretos/nuevo", {"nombre": "x2", "valor": "y" * 20})
    assert r.status_code == 409
    assert "operación(es) abierta(s)" in abierto.get("/salud").get_data(as_text=True)


def test_marcar_resuelta_libera(abierto, estado):
    from boveda.registros import Diario
    op = Diario(estado).abrir("rotar", "tienda_db", ["201"], "cli")
    assert abierto.post(f"/operaciones/{op}/cerrar").status_code == 302
    assert abierto.post("/secretos/nuevo", {"nombre": "x3", "valor": "y" * 20}).status_code == 200


# ── 11. Motor anclado ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("ruta,datos", [
    ("/secretos/nuevo", {"nombre": "x4", "valor": "y" * 20}),
    ("/programas/tienda/asignar", {"var": "NUEVA", "secreto": "tienda_db"}),
    ("/programas/nuevo", {"servicio": "otro", "ct": "240", "ruta": "/opt/otro/.env"}),
    ("/secretos/tienda_db/rotar/ensayo", {}),
    ("/secretos/libre_jwt/retirar/ensayo", {}),
    ("/guardar/commit", {"mensaje": "algo"}),
    ("/entregar/ensayo", {"ct": "201"}),
    ("/salud/verificar", {}),
])
def test_motor_desanclado_409(abierto, doble, ruta, datos):
    doble.anclado = False
    antes = doble.texto_mapa
    assert abierto.post(ruta, datos).status_code == 409
    assert doble.texto_mapa == antes


def test_aceptar_ensena_el_diff_y_mueve_el_ancla(abierto, doble, estado):
    doble.anclado = False
    html = abierto.get("/aceptar").get_data(as_text=True)               # 0.8.14: su página, antes en Salud
    assert "ops/rotar.py" in html and "Aceptar esta versión y estos datos" in html
    assert "diff --git a/ops/rotar.py" in html, "el parche completo se enseña, no solo el --stat"
    head = doble.estado_motor().head
    assert f'name="head" value="{head}"' in html
    assert abierto.post("/motor/aceptar", {"frase": "mala", "head": head}).status_code == 403
    assert not doble.anclado
    # Un HEAD distinto del que se enseñó (un pull entre la revisión y el clic): 409, no se ancla.
    assert abierto.post("/motor/aceptar", {"frase": FRASE, "head": "c" * 40}).status_code == 409
    assert not doble.anclado
    assert abierto.post("/motor/aceptar", {"frase": FRASE, "head": head}).status_code == 302
    assert doble.anclado
    assert "aceptar-motor" in (estado / "auditoria.jsonl").read_text()


def test_contrato_distinto_solo_lectura(abierto, doble):
    doble.contrato = 99
    assert abierto.post("/secretos/nuevo", {"nombre": "x5", "valor": "y" * 20}).status_code == 409


# ── Guardar: el mensaje no puede llevar valores ──────────────────────────────
def test_commit_rechaza_un_valor_de_la_sesion(abierto, doble):
    abierto.post("/secretos/nuevo", {"nombre": "para_commit", "valor": "Zq8vN3pLk2Jd7Hs1Wm"})
    r = abierto.post("/guardar/commit", {"mensaje": "alta de Zq8vN3pLk2Jd7Hs1Wm por fin"})
    assert r.status_code == 400 and "Zq8vN3pLk2Jd7Hs1Wm" not in r.get_data(as_text=True)
    assert doble.commits == []
    r = abierto.post("/guardar/commit", {"mensaje": "alta de para_commit"})
    assert r.status_code == 200 and doble.commits[0][0] == "alta de para_commit"


def test_commit_rechaza_un_valor_revelado(abierto, doble):
    abierto.post("/secretos/api_token/revelar", {"frase": FRASE})
    doble.sucios.add("ops/vault-mapa.yaml")
    r = abierto.post("/guardar/commit", {"mensaje": "ver " + doble.vault["services"]["API_TOKEN"]})
    assert r.status_code == 400 and doble.commits == []


def test_seguridad_valida_ruta_unitaria():
    with pytest.raises(S.EntradaInvalida):
        S.validar_ruta("/opt/../x")
    assert S.validar_ruta("/opt/x/.env") == "/opt/x/.env"



@pytest.mark.parametrize("unidad", ["--help", "-x", "--no-block"])
def test_unidad_no_empieza_por_guion(unidad):
    with pytest.raises(S.EntradaInvalida):
        S.validar_unidad(unidad)
    assert S.validar_unidad("miapp-api.service") == "miapp-api.service"


# ── la ficha del programa: entradas hostiles y valores que no son configuración ──

HOSTILES = [
    # (ruta, formulario, pistas de por qué no)
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x'; rm -rf /; '.env"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "relativa/.env"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/../../etc/.env"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x $(id)/.env"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/.env", "unidad": "-h"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/.env", "unidad": "a;b"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/.env", "reinicio": "bash"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/.env", "reinicio": "systemd", "prueba_url": "http://127.0.0.1/$(id)"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/.env", "reinicio": "systemd", "prueba_url": "http://127.0.0.1/a b"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/.env", "reinicio": "systemd", "prueba_url": "http://ejemplo.invalid/"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/.env", "reinicio": "systemd", "prueba_url": "http://127.0.0.1/", "prueba_espera": "2x0"}),
    ("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/.env", "reinicio": "systemd", "prueba_url": "http://127.0.0.1/", "prueba_espera": "42"}),
    ("/programas/tienda/mover/ensayo", {"ct": "abc"}),
    ("/programas/tienda/mover/ensayo", {"ct": "50"}),
    ("/programas/tienda/mover/ensayo", {"ct": ""}),
    ("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "minuscula", "valor": "x"}),
    ("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "NUEVA", "valor": "x\ny"}),
    ("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "NUEVA", "valor": "${SECRET:api_token}"}),
    ("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "NUEVA", "valor": "a b"}),
    ("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "NUEVA", "valor": "a'b"}),
    ("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "API_TOKEN", "valor": "x"}),
    ("/programas/tienda/valores/ensayo", {"accion": "quitar", "var": "NO_ESTA"}),
    ("/programas/tienda/valores/ensayo", {"accion": "quitar", "var": "API_TOKEN"}),
    ("/programas/tienda/valores/ensayo", {"accion": "otra", "var": "LOG_LEVEL"}),
]


@pytest.mark.parametrize("ruta,datos", HOSTILES)
def test_entradas_hostiles_en_cada_campo_nuevo_no_cambian_nada(abierto_pim, doble, ruta, datos):
    antes = (doble.texto_mapa, dict(doble.plantillas))
    r = abierto_pim.post(ruta, datos)
    assert r.status_code in (400, 404), (datos, r.status_code)
    assert (doble.texto_mapa, dict(doble.plantillas)) == antes


def test_un_valor_que_es_un_secreto_se_niega_y_no_se_ve(abierto_pim):
    r = abierto_pim.post("/programas/tienda/valores/ensayo",
                         {"accion": "fijar", "var": "NUEVA", "valor": "valor-api-de-prueba-123"})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "api_token" in html        # se dice el NOMBRE del secreto
    assert "valor-api-de-prueba-123" not in html


def test_sin_pimienta_no_se_guarda_ni_se_muestra_un_valor(abierto, doble):
    antes = dict(doble.plantillas)
    r = abierto.post("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "NUEVA", "valor": "x1"})
    assert r.status_code == 400 and "pimienta" in r.get_data(as_text=True)
    assert dict(doble.plantillas) == antes
    seccion = abierto.get("/programas/tienda?ver=configuracion").get_data(as_text=True).split('id="valores"')[1].split("</section>")[0]
    assert "••• (no se muestra)" in seccion and ">info<" not in seccion


def test_auditoria_y_actividad_sin_valores_de_configuracion(abierto_pim, doble):
    # El valor es configuración (no es secreto): sale en el ensayo y en la plantilla, pero
    # NUNCA en la auditoría ni en la actividad.
    valor = "CLAVE-VALOR-UNICO-7"
    r = abierto_pim.post("/programas/tienda/valores/ensayo", {"accion": "fijar", "var": "LOG_LEVEL", "valor": valor})
    pid = re.search(r'name="pendiente" value="([^"]+)"', r.get_data(as_text=True)).group(1)
    assert valor not in abierto_pim.post("/programas/tienda/valores/aplicar", {"pendiente": pid}).get_data(as_text=True)
    assert valor in doble.plantillas["tienda"]
    actividad = abierto_pim.get("/actividad").get_data(as_text=True)
    assert valor not in actividad and "programa-valor" in actividad and "LOG_LEVEL" in actividad


# Los únicos módulos de la web que abren un socket: el ayudante con root (boveda/ayudante.py, lado servidor) y su
# cliente (boveda/ayudante_cliente.py, lado web). Hablan SOLO con el socket Unix local (AF_UNIX), nunca de red.
SOCKET_PERMITIDO = {"ayudante.py", "ayudante_cliente.py"}
# 0.11.0: el canal de agentes en la red local ESCUCHA en una IP privada (boveda/canal_lan.py). No llama a nadie.
SOCKET_DE_ESCUCHA = {"canal_lan.py"}


def test_la_web_no_hace_peticiones_http_ni_importa_librerias_de_red():
    """La prueba funcional se hace en el CT (el desplegador), no desde la web.

    Excepción común (0.3.0): `socket` solo lo importan `SOCKET_PERMITIDO`, y en esos dos módulos solo se usa
    AF_UNIX. Ningún otro módulo abre sockets, y las librerías HTTP no las importa nadie. El canal de la red local
    (0.11.0) escucha con el suyo, y no tiene ninguna de las llamadas con las que se sale hacia otro equipo.
    """
    import ast
    import pathlib
    raiz = pathlib.Path(__file__).resolve().parent.parent / "boveda"
    prohibidos_siempre = ("urllib", "requests", "http", "httpx", "aiohttp")
    vistos = set()
    for fichero in list(raiz.glob("*.py")):
        texto = fichero.read_text()
        prohibidos = prohibidos_siempre if fichero.name in SOCKET_PERMITIDO | SOCKET_DE_ESCUCHA else prohibidos_siempre + ("socket",)
        for nodo in ast.walk(ast.parse(texto)):
            nombres = []
            if isinstance(nodo, ast.Import):
                nombres = [a.name for a in nodo.names]
            elif isinstance(nodo, ast.ImportFrom) and nodo.module:
                nombres = [nodo.module]
            for n in nombres:
                assert n.split(".")[0] not in prohibidos, (fichero.name, n)
                if n.split(".")[0] == "socket":
                    vistos.add(fichero.name)
        if fichero.name in SOCKET_PERMITIDO:
            assert "AF_UNIX" in texto, (fichero.name, "sin AF_UNIX")
            assert "AF_INET" not in texto and "AF_INET6" not in texto, (fichero.name, "otra familia de sockets")
        if fichero.name in SOCKET_DE_ESCUCHA:
            llamadas = {n.attr for n in ast.walk(ast.parse(texto)) if isinstance(n, ast.Attribute)}
            assert not llamadas & {"connect", "connect_ex", "create_connection", "sendto", "getaddrinfo"}, fichero.name
    assert vistos <= SOCKET_PERMITIDO | SOCKET_DE_ESCUCHA, vistos


# ── destinos de cualquier formato (paso 5c, B1): cada campo, hostil, no cambia nada ──
_BASE = {"accion": "anadir", "secreto": "api_token", "formato": "php", "fichero": "/opt/tienda/config.php",
         "clave": "API_TOKEN"}
HOSTILES_DESTINO = [
    {"fichero": "/opt/x'; rm -rf /; '.php"},
    {"fichero": "relativa/config.php"},
    {"fichero": "/opt/x/../y.php"},
    {"fichero": "/opt/x $(id).php"},
    {"fichero": "/opt/x`id`.php"},
    {"formato": "bash"},
    {"formato": ""},
    {"clave": "A;B"},
    {"clave": "a b"},
    {"clave": "$(id)"},
    {"clave": "x" * 129},
    {"seccion": "x y"},
    {"seccion": "x;y"},
    {"dentro": "a;b"},
    {"modo": "0800"},
    {"modo": "0x77", "formato": "fichero", "clave": ""},
    {"modo": "0600"},                                   # php no es un fichero entero
    {"dueno": "Root Malo", "formato": "fichero", "clave": ""},
    {"dueno": "root", "formato": "php"},                 # dueño solo en fichero o pem
    {"accion": "otra"},
    {"secreto": "MAL"},
    {"secreto": "no_existe"},
    {"formato": "postgres_fila", "fichero": "base;drop", "clave": "t.c:id=1"},
    {"formato": "postgres_fila", "fichero": "dashboard", "clave": "tabla.col:id=1 ; id"},
]


@pytest.mark.parametrize("cambio", HOSTILES_DESTINO)
def test_destino_hostil_no_llega_al_motor_ni_cambia_nada(abierto_pim, doble, cambio):
    antes = (doble.texto_mapa, dict(doble.plantillas))
    datos = {**_BASE, **cambio}
    r = abierto_pim.post("/programas/tienda/destinos/ensayo", datos)
    assert r.status_code in (400, 404), (cambio, r.status_code)
    assert (doble.texto_mapa, dict(doble.plantillas)) == antes
    assert not any(x[0] == "ensayar_destino" for x in doble.llamadas)   # se corta antes del hijo


@pytest.mark.parametrize("indice", ["abc", "99", "-1", "1.5", ""])
def test_indice_de_destino_hostil(abierto_pim, doble, indice):
    antes = doble.texto_mapa
    r = abierto_pim.post("/programas/tienda/destinos/ensayo", {"accion": "quitar", "secreto": "api_token",
                                                              "indice": indice})
    assert r.status_code == 400 and doble.texto_mapa == antes


def test_aplicar_un_destino_sin_ensayo_da_409(abierto_pim, doble):
    antes = doble.texto_mapa
    assert abierto_pim.post("/programas/tienda/destinos/aplicar", {"pendiente": "inventado"}).status_code == 409
    assert doble.texto_mapa == antes


# ── Rotación en pasos (paso 6a, B3-B4) ───────────────────────────────────────
def test_marcar_copia_en_solo_lectura_409(abierto, doble):
    doble.anclado = False
    r = abierto.post("/secretos/tienda_db/bd/marcar", {"op": "a" * 12, "bd": "x", "huella": "a" * 10})
    # La guarda corta antes de mirar las copias: la respuesta no es «no está pendiente» (el banner de solo
    # lectura sale en cualquier página con el motor desanclado, así que no sirve de prueba).
    assert r.status_code == 409 and "no está pendiente" not in r.get_data(as_text=True)
    assert not [x for x in doble.llamadas if x[0] == "marcar_bd"]


def test_la_auditoria_de_una_derivada_no_lleva_valores(app, abierto, doble, tmp_path):
    from test_web_flujos import MAPA_MODOS, _copias_ok, _pendiente
    doble.texto_mapa = MAPA_MODOS
    _copias_ok(abierto, "admin_auth")
    html = abierto.post("/secretos/admin_auth/rotar/ensayo").get_data(as_text=True)
    html = abierto.post("/secretos/admin_auth/rotar/entregar", {"pendiente": _pendiente(html)}).get_data(as_text=True)
    claro = next(iter(doble.entregas.values()))[1]
    abierto.post("/secretos/admin_auth/rotar/aplicar", {"pendiente": _pendiente(html)})
    auditoria = app.extensions["boveda"]["auditoria"].fichero.read_text()
    assert "rotar-entregada" in auditoria and "rotar" in auditoria
    assert claro not in auditoria and claro not in html


# ── Entregas de derivada que nadie aplica: el barrido (paso 6a, B3) ──────────
def _entregar_derivada(nav, doble):
    from test_web_flujos import MAPA_MODOS, _copias_ok, _pendiente
    doble.texto_mapa = MAPA_MODOS
    _copias_ok(nav, "admin_auth")
    html = nav.post("/secretos/admin_auth/rotar/ensayo").get_data(as_text=True)
    nav.post("/secretos/admin_auth/rotar/entregar", {"pendiente": _pendiente(html)})
    return next(iter(doble.entregas))


def _abiertas_de_entrega(app):
    return [op for op, o in app.extensions["boveda"]["diario"].abiertas().items() if o["tipo"] == "rotar-entrega"]


def test_entrega_caducada_se_destruye_y_su_operacion_se_cierra(abierto, app, doble, reloj):
    ruta = _entregar_derivada(abierto, doble)
    ops = _abiertas_de_entrega(app)
    assert len(ops) == 1
    reloj.avanzar(app.config["BOVEDA"].sesion_min * 60 + 1)
    abierto.get("/salud")
    assert ruta not in doble.entregas and not _abiertas_de_entrega(app)
    cierres = [e for e in app.extensions["boveda"]["diario"].leer()
               if e.get("op") == ops[0] and e.get("evento") == "cerrar"]
    assert cierres and cierres[-1]["resultado"] == "caducada"


def test_entrega_vigente_no_se_toca(abierto, app, doble, reloj):
    ruta = _entregar_derivada(abierto, doble)
    reloj.avanzar(60)
    abierto.get("/salud")
    assert ruta in doble.entregas and len(_abiertas_de_entrega(app)) == 1


def test_bloquear_destruye_las_entregas_pendientes(abierto, app, doble):
    ruta = _entregar_derivada(abierto, doble)
    abierto.post("/bloquear")
    assert ruta not in doble.entregas and not _abiertas_de_entrega(app)


def test_al_arrancar_se_barre_lo_caducado(estado, reloj, desbloqueo_simulado):
    from conftest import hacer_config
    d = Diario(estado)
    op = d.abrir("rotar-entrega", "admin_auth", ["/dev/shm/boveda-0123456789ab"], "x")
    d.paso(op, "caduca", str(int(reloj() - 1)))
    create_app(hacer_config(estado, diario=estado), motor=MotorDoble(), reloj=reloj)
    assert op not in Diario(estado).abiertas()


def test_una_operacion_con_ruta_ajena_no_toca_nada(abierto, app, doble, reloj):
    d = app.extensions["boveda"]["diario"]
    op = d.abrir("rotar-entrega", "admin_auth", ["/dev/shm/notas-del-usuario"], "x")
    d.paso(op, "caduca", "0")
    doble.entregas["/dev/shm/notas-del-usuario"] = ("admin_auth", "ajena")
    reloj.avanzar(10)                                   # el barrido corre como mucho cada BARRIDO_CADA s
    abierto.get("/salud")
    assert op in d.abiertas() and "no se toca" in d.abiertas()[op]["hechos"]["barrido"]
    assert doble.entregas == {"/dev/shm/notas-del-usuario": ("admin_auth", "ajena")}

