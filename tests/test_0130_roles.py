"""0.13.0: cada persona tiene un papel (proponer, aprobar o administrar) y abre la bóveda con su propia frase.

Hasta la 0.12.0 no había papeles y la frase era una para todos: quien entraba y la sabía lo podía todo, y quitar a alguien obligaba a
cambiar la de los demás."""
import json
import re

import pytest
from flask import g

from boveda import acceso as AC
from boveda import agentes as AG
from boveda import llaves as LL
from boveda import roles as RO
from boveda import seguridad as S
from boveda.acceso_cli import main as cli
from boveda.app import create_app
from conftest import FRASE, IDENTIDAD_FALSA, PIMIENTA_PRUEBAS, hacer_config

CONTRA = "una contraseña larga de verdad"
SUYA = "la frase propia de beatriz, larga"
VALOR = "valor-api-de-prueba-123"                       # del vault del doble (tests/conftest_agentes.py)


@pytest.fixture(autouse=True)
def sobres_rapidos(monkeypatch):
    """scrypt tarda segundos: aquí un sobre es su frase y lo de dentro. test_con_sobres_de_verdad usa el bueno."""
    def cerrar(identidad, frase):
        return b"SOBRE " + frase.encode() + b"\n" + bytes(identidad)

    def abrir(cifrada, frase):
        esperada, _, dentro = cifrada.partition(b"\n") if cifrada.startswith(b"SOBRE ") else (b"SOBRE " + FRASE.encode(), b"", IDENTIDAD_FALSA)
        if not frase or b"SOBRE " + frase.encode() != esperada:
            raise S.ContrasenaIncorrecta()
        return bytearray(dentro)
    monkeypatch.setattr(S, "cifrar_identidad", cerrar)
    monkeypatch.setattr(S, "abrir_identidad", abrir)
    monkeypatch.setattr(S, "extraer_claves", lambda texto: bytearray(texto))


@pytest.fixture
def app(estado, doble, reloj):
    (estado / "pimienta").write_bytes(PIMIENTA_PRUEBAS)
    doble.huellas = lambda: {"version": 1, "pimienta": S.hp("pimienta", PIMIENTA_PRUEBAS)[:8], "secretos": {}, "agujas": {
        S.hp(v, PIMIENTA_PRUEBAS): k.lower() for sec in ("services", "infrastructure") for k, v in doble.vault[sec].items()}}
    return create_app(hacer_config(estado, acceso="clave", url="https://boveda.ejemplo.org", pimienta=estado / "pimienta"),
                      motor=doble, reloj=reloj)


@pytest.fixture
def gente(app):
    return app.extensions["boveda"]["acceso"]


class Persona:
    def __init__(self, app, nombre="", contrasena=CONTRA):
        self.c = app.test_client()
        if nombre:
            r = self.post("/entrar", usuario=nombre, contrasena=contrasena, desde="/entrar")
            assert r.status_code == 302, r.get_data(as_text=True)

    def get(self, ruta, **kw):
        return self.c.get(ruta, **kw)

    def ver(self, ruta) -> str:
        r = self.get(ruta)
        assert r.status_code == 200, (ruta, r.status_code)
        return r.get_data(as_text=True)

    def post(self, ruta, /, desde="/acceso", **datos):
        m = re.search(r'name="_csrf" value="([^"]+)"', self.c.get(desde).get_data(as_text=True))
        return self.c.post(ruta, data={**datos, "_csrf": m.group(1) if m else ""})

    def abrir(self, frase=FRASE):
        return self.post("/desbloquear", frase=frase)


def persona(app, gente, nombre, rol) -> Persona:
    gente.crear_usuario(nombre, CONTRA, rol)
    return Persona(app, nombre)


@pytest.fixture
def ana(app, gente) -> Persona:
    """La que administra, con la bóveda abierta (la frase de siempre)."""
    p = persona(app, gente, "ana", RO.ADMINISTRAR)
    assert p.abrir().status_code == 302
    return p


def enlace_de(r) -> str:
    assert r.status_code == 200, r.get_data(as_text=True)
    return re.search(r"https://boveda\.ejemplo\.org/acceso/enlace\?t=([A-Za-z0-9_-]+)", r.get_data(as_text=True)).group(1)


def usar(app, t, **datos):
    nueva = Persona(app)
    return nueva, nueva.post("/acceso/enlace", desde=f"/acceso/enlace?t={t}", t=t, **datos)


def invitar(app, ana, nombre="beatriz", papel="aprobar", frase=SUYA) -> Persona:
    t = enlace_de(ana.post("/miembros/invitar", nombre=nombre, papel=papel, frase=FRASE))
    suya = {"frase": frase, "frase2": frase} if papel != "proponer" else {}
    p, r = usar(app, t, contrasena=CONTRA, repetida=CONTRA, **suya)
    assert r.status_code == 302, r.get_data(as_text=True)
    return p


def acciones(app) -> list:
    return app.extensions["boveda"]["auditoria"].leer()


# ── 1. Cada ruta, con cada papel ─────────────────────────────────────────────
def test_todas_las_vistas_dicen_su_papel(app):
    vistas = {r.endpoint for r in app.url_map.iter_rules() if not r.endpoint.startswith(RO.SIN_PAPEL)}
    assert vistas == set(RO.TABLA)


@pytest.mark.parametrize("rol", RO.ROLES)
def test_nadie_llega_a_una_vista_que_no_es_de_su_papel(app, gente, rol):
    """Todas las rutas y métodos, con las vistas cambiadas por una que solo dice «dentro»."""
    p = persona(app, gente, "x", rol)
    for v in list(app.view_functions):
        if v in RO.TABLA:
            app.view_functions[v] = lambda **_k: "DENTRO " + g.sesion.csrf
    csrf = p.get("/acceso").get_data(as_text=True).split()[1]
    pasa, no_pasa = 0, 0
    with app.test_request_context():
        rutas = [(r, m) for r in app.url_map.iter_rules() for m in sorted(r.methods - {"HEAD", "OPTIONS"}) if r.endpoint in RO.TABLA]
    for regla, metodo in rutas:
        if regla.endpoint == "static":
            continue
        ruta = re.sub(r"<int:[^>]+>", "1", regla.rule)
        ruta = re.sub(r"<[^>]+>", "101", ruta)
        r = p.c.open(ruta, method=metodo, data={"_csrf": csrf} if metodo == "POST" else None)
        dentro = r.get_data(as_text=True).startswith("DENTRO ")
        assert dentro is RO.puede(rol, RO.TABLA[regla.endpoint]), (rol, metodo, ruta, r.status_code)
        if not dentro:
            assert r.status_code == 403 or (r.status_code == 302 and r.headers["Location"] == "/proponer" and ruta == "/"), ruta
        pasa, no_pasa = pasa + dentro, no_pasa + (not dentro)
    assert pasa > 15 and (rol == RO.ADMINISTRAR) is (no_pasa == 0)


def test_una_vista_que_se_olvide_es_de_quien_administra():
    assert RO.de_la_vista("otra_web.nueva") == RO.ADMINISTRAR
    for raro in (None, "", "jefe", "ADMINISTRAR"):
        assert not RO.puede(raro, RO.PROPONER)


def test_lo_que_no_se_puede_queda_apuntado(app, gente):
    p = persona(app, gente, "pepe", RO.PROPONER)
    r = p.get("/secretos/api_token/revelar")
    assert r.status_code == 403 and "tu papel es «proponer»" in r.get_data(as_text=True)
    x = acciones(app)[-1]
    assert (x["accion"], x["quien"], x["ruta"]) == ("papel-insuficiente", "pepe", "/secretos/api_token/revelar")


# ── 2. De dónde sale el papel ────────────────────────────────────────────────
def test_los_usuarios_de_antes_siguen_igual_y_los_nuevos_empiezan_por_lo_menos(gente):
    gente.crear_usuario("ana", CONTRA)
    gente.crear_enlace("beatriz")
    assert gente.ficha("ana")["rol"] == RO.ADMINISTRAR and gente.ficha("beatriz")["rol"] == RO.PROPONER
    d = json.loads(gente.ruta.read_text())
    del d["usuarios"]["ana"]["rol"]
    d["usuarios"]["beatriz"]["rol"] = "jefa"
    gente.ruta.write_text(json.dumps(d))
    assert gente.ficha("ana")["rol"] == RO.ADMINISTRAR and gente.ficha("beatriz")["rol"] == RO.PROPONER
    gente.crear_enlace("ana", rol=RO.PROPONER)                     # recuperar la contraseña no cambia el papel
    assert gente.ficha("ana")["rol"] == RO.ADMINISTRAR


def test_sin_usuarios_propios_no_hay_papeles(estado, doble, reloj):
    app = create_app(hacer_config(estado, logins=("ana@",)), motor=doble, reloj=reloj)
    c = app.test_client()
    assert c.get("/", headers={"Tailscale-User-Login": "ana@"}).status_code == 200
    assert c.get("/secretos", headers={"Tailscale-User-Login": "otra@"}).status_code == 403


# ── 3. Invitar: cada uno con su frase ────────────────────────────────────────
def test_quien_aprueba_abre_la_boveda_con_su_frase_y_no_con_la_de_siempre(app, ana, estado, gente):
    bea = invitar(app, ana)
    assert gente.ficha("beatriz")["rol"] == RO.APROBAR
    assert bea.abrir(FRASE).status_code == 403                    # la de siempre no es la suya
    assert bea.abrir(SUYA).status_code == 302
    assert "abierta" in bea.ver("/secretos")
    assert ana.abrir(SUYA).status_code == 403                     # ni la de Beatriz es la de Ana
    f = LL.sobre(estado, "beatriz")
    assert f.stat().st_mode & 0o777 == 0o600 and f.parent.stat().st_mode & 0o777 == 0o700
    assert [x.name for x in f.parent.iterdir()] == ["beatriz.age"]             # el traspaso ya no está
    assert (estado / "identidad.age").read_bytes() == b"cifrada-de-mentira"    # y el de siempre, sin tocar


def test_el_traspaso_no_se_abre_sin_el_enlace(app, ana, estado):
    t = enlace_de(ana.post("/miembros/invitar", nombre="beatriz", papel="aprobar", frase=FRASE))
    f = estado / "llaves" / "beatriz.traspaso"
    assert f.stat().st_mode & 0o777 == 0o600 and IDENTIDAD_FALSA.strip() not in f.read_bytes()
    assert LL.abrir_traspaso(estado, "beatriz", t) == IDENTIDAD_FALSA
    assert LL.abrir_traspaso(estado, "beatriz", AC.huella(t)) is None          # lo que queda guardado del enlace no sirve
    f.rename(estado / "llaves" / "carlos.traspaso")
    assert LL.abrir_traspaso(estado, "carlos", t) is None                      # ni vale para otra persona
    todo = "".join(x.read_text(errors="replace") for x in estado.rglob("*") if x.is_file())
    assert t not in todo


def test_el_enlace_vale_una_vez_y_corregir_un_dato_no_lo_gasta(app, ana, estado):
    t = enlace_de(ana.post("/miembros/invitar", nombre="beatriz", papel="aprobar", frase=FRASE))
    bien = {"contrasena": CONTRA, "repetida": CONTRA, "frase": SUYA, "frase2": SUYA}
    for cambio, motivo in (({"frase": "corta", "frase2": "corta"}, "16 caracteres"), ({"frase2": "otra"}, "no coinciden"),
                           ({"frase": CONTRA, "frase2": CONTRA}, "no puede ser tu contraseña"), ({"contrasena": "x"}, "no coinciden"),
                           ({"contrasena": "x", "repetida": "x"}, "12 caracteres"), ({"frase": "", "frase2": ""}, "16 caracteres")):
        _, r = usar(app, t, **{**bien, **cambio})
        assert r.status_code == 400 and motivo in r.get_data(as_text=True), cambio
        assert LL.sobre(estado, "beatriz") is None
    assert usar(app, t, **bien)[1].status_code == 302
    assert Persona(app).get(f"/acceso/enlace?t={t}").status_code == 404
    assert Persona(app).post("/acceso/enlace", desde="/entrar", t=t, **{**bien, "frase": "otra frase bien larga", "frase2": "otra frase bien larga"}
                             ).status_code == 404
    assert LL.sobre(estado, "beatriz").read_bytes().startswith(b"SOBRE " + SUYA.encode())


def test_un_enlace_caducado_no_da_nada_y_su_traspaso_se_barre(app, ana, estado, reloj):
    t = enlace_de(ana.post("/miembros/invitar", nombre="beatriz", papel="aprobar", frase=FRASE))
    reloj.avanzar(4 * 3600 + 1)
    assert Persona(app).get(f"/acceso/enlace?t={t}").status_code == 404
    ana.abrir()
    ana.post("/miembros/invitar", nombre="carlos", papel="proponer", frase=FRASE)
    assert not (estado / "llaves" / "beatriz.traspaso").exists()


def test_invitar_pide_la_frase_y_la_boveda_abierta(app, ana, gente, estado):
    assert ana.post("/miembros/invitar", nombre="beatriz", papel="aprobar", frase="no es").status_code == 403
    assert ana.post("/miembros/invitar", nombre="beatriz", papel="jefa", frase=FRASE).status_code == 400
    assert ana.post("/miembros/invitar", nombre="ana", papel="aprobar", frase=FRASE).status_code == 409
    ana.post("/bloquear")
    assert ana.post("/miembros/invitar", nombre="beatriz", papel="aprobar", frase=FRASE).status_code == 403
    assert gente.usuarios() == ["ana"] and not (estado / "llaves").exists()


def test_quien_solo_propone_no_recibe_ninguna_llave(app, ana, estado):
    r = ana.post("/miembros/invitar", nombre="pepe", papel="proponer", frase=FRASE)
    t = enlace_de(r)
    assert not list((estado / "llaves").glob("*")) if (estado / "llaves").exists() else True
    pagina = Persona(app).ver(f"/acceso/enlace?t={t}")
    assert 'name="frase"' not in pagina and 'name="contrasena"' in pagina


def test_quien_aprueba_sin_frase_todavia_no_prueba_contra_la_de_siempre(app, gente):
    p = persona(app, gente, "carlos", RO.APROBAR)                  # creado en la consola: sin sobre
    r = p.abrir(FRASE)
    assert r.status_code == 403 and "Todavía no tienes tu frase" in r.get_data(as_text=True)


def test_con_sobres_de_verdad(estado, monkeypatch):
    monkeypatch.undo()
    import pyrage
    identidad = str(pyrage.x25519.Identity.generate()).encode() + b"\n"
    LL.crear_traspaso(estado, "beatriz", "t" * 43, identidad)
    claves = LL.abrir_traspaso(estado, "beatriz", "t" * 43)
    LL.guardar_sobre(estado, "beatriz", LL.cerrar_sobre(claves, SUYA))
    cifrado = LL.sobre(estado, "beatriz").read_bytes()
    assert identidad.strip() not in cifrado and S.abrir_identidad(cifrado, SUYA) == identidad
    with pytest.raises(S.ContrasenaIncorrecta):
        S.abrir_identidad(cifrado, FRASE)


# ── 4. Quien aprueba no administra ───────────────────────────────────────────
def test_aprobar_no_puede_aceptar_una_version_al_desbloquear(app, ana, doble, monkeypatch):
    bea = invitar(app, ana)
    aceptados = []
    monkeypatch.setattr(doble, "aceptar_motor", lambda *a: aceptados.append(a) or "x", raising=False)
    assert bea.post("/desbloquear", frase=SUYA, aceptar="1", head="h", datos="d").status_code == 302
    assert aceptados == []
    ana.post("/desbloquear", frase=FRASE, aceptar="1", head="h", datos="d")
    assert aceptados == [("h", "d")]


def test_aprobar_ve_a_la_gente_pero_no_la_cambia(app, ana):
    bea = invitar(app, ana)
    bea.abrir(SUYA)
    pagina = bea.ver("/miembros")
    assert "beatriz" in pagina and "Invitar a una persona" not in pagina and "Conectar un agente" not in pagina
    assert bea.post("/miembros/ana/papel", papel="proponer", frase=SUYA).status_code == 403
    assert "Invitar a una persona" in ana.ver("/miembros")


# ── 5. Cambiar el papel ──────────────────────────────────────────────────────
def test_bajar_a_alguien_le_cierra_la_boveda_en_el_acto(app, ana, estado, gente):
    bea = invitar(app, ana)
    bea.abrir(SUYA)
    assert bea.get("/secretos/nuevo").status_code == 200
    abiertas = app.extensions["boveda"]["sesiones"].todas
    assert any(s.identidad for s in abiertas() if s.login.startswith("beatriz#"))
    assert ana.post("/miembros/beatriz/papel", papel="proponer", frase=FRASE).status_code == 302
    assert not any(s.login.startswith("beatriz#") for s in abiertas())
    assert bea.get("/secretos").headers["Location"].endswith("/entrar")
    assert LL.sobre(estado, "beatriz") is None
    otra_vez = Persona(app, "beatriz")
    assert otra_vez.get("/").headers["Location"] == "/proponer" and otra_vez.get("/secretos").status_code == 403


def test_subir_a_alguien_le_da_un_enlace_para_su_frase(app, ana, estado, gente):
    pepe = invitar(app, ana, "pepe", "proponer")
    t = enlace_de(ana.post("/miembros/pepe/papel", papel="aprobar", frase=FRASE))
    pagina = Persona(app).ver(f"/acceso/enlace?t={t}")
    assert 'name="frase"' in pagina and 'name="contrasena"' not in pagina
    assert usar(app, t, frase=SUYA, frase2=SUYA)[1].headers["Location"].endswith("/entrar")       # la frase no abre la puerta
    assert Persona(app, "pepe").abrir(SUYA).status_code == 302                                     # y su contraseña sigue valiendo
    assert pepe.get("/acceso").status_code == 200                                                  # ni se le cierra la sesión


def test_siempre_queda_alguien_que_administra(app, ana, gente):
    invitar(app, ana, "beatriz", "administrar")
    assert ana.post("/miembros/ana/papel", papel="proponer", frase=FRASE).status_code == 409       # a uno mismo, no
    assert ana.post("/miembros/ana/quitar", frase=FRASE).status_code == 409
    assert ana.post("/miembros/beatriz/papel", papel="aprobar", frase=FRASE).status_code == 302
    with pytest.raises(AC.ErrorAcceso, match="única persona que administra"):
        gente.poner_papel("ana", RO.APROBAR)
    with pytest.raises(AC.ErrorAcceso, match="única persona que administra"):
        gente.borrar_usuario("ana", aunque_sea_el_ultimo=False)
    gente.crear_enlace("carlos", rol=RO.ADMINISTRAR)               # invitada, pero aún no puede entrar: no cuenta
    with pytest.raises(AC.ErrorAcceso):
        gente.poner_papel("ana", RO.APROBAR)


# ── 6. Quitar a alguien ──────────────────────────────────────────────────────
def test_quitar_a_alguien_borra_su_llave_y_dice_lo_que_vio(app, ana, estado, gente):
    bea = invitar(app, ana)
    bea.abrir(SUYA)
    assert bea.post("/secretos/api_token/revelar", frase=SUYA).status_code == 200
    p = app.extensions["boveda"]["agentes"].crear_propuesta({"id": "u:beatriz", "nombre": "beatriz"}, "rotacion", {"secreto": "api_token"}, "x",
                                                            valor=False, maximo=9)
    pagina = ana.ver("/miembros/beatriz/quitar")
    assert "api_token" in pagina and "rótalos" in pagina and "jwt_clave" not in pagina
    assert ana.post("/miembros/beatriz/quitar", frase="no es").status_code == 403 and gente.ficha("beatriz")
    assert ana.post("/miembros/beatriz/quitar", frase=FRASE).status_code == 302
    assert gente.ficha("beatriz") is None and list((estado / "llaves").iterdir()) == []
    assert not any(s.login.startswith("beatriz#") for s in app.extensions["boveda"]["sesiones"].todas())
    assert app.extensions["boveda"]["agentes"].propuesta(p["id"])["estado"] == "rechazada"
    assert bea.get("/secretos").headers["Location"].endswith("/entrar")
    assert ana.abrir().status_code == 302                          # y a nadie más le cambia nada


# ── 7. Mi frase ──────────────────────────────────────────────────────────────
def test_cambiar_la_frase_propia(app, ana, estado):
    nueva = "otra frase bien larga de ana"
    assert "frase-mal" in ana.post("/acceso/frase", frase="no es", nueva=nueva, repetida=nueva).headers["Location"]
    assert "frase-no-vale" in ana.post("/acceso/frase", frase=FRASE, nueva="corta", repetida="corta").headers["Location"]
    assert LL.sobre(estado, "ana") is None
    assert "frase-cambiada" in ana.post("/acceso/frase", frase=FRASE, nueva=nueva, repetida=nueva).headers["Location"]
    assert ana.abrir(FRASE).status_code == 403 and ana.abrir(nueva).status_code == 302
    assert (estado / "identidad.age").read_bytes() == b"cifrada-de-mentira"
    assert "frase propia" in ana.ver("/miembros")


# ── 8. Proponer ──────────────────────────────────────────────────────────────
@pytest.fixture
def pepe(app, gente, ana):
    return persona(app, gente, "pepe", RO.PROPONER)


def ref(app, tipo, nombre):
    return app.extensions["boveda"]["agentes"].ref(tipo, nombre)


def test_quien_propone_ve_nombres_y_ni_un_valor(app, pepe, doble):
    assert pepe.get("/").headers["Location"] == "/proponer"
    paginas = "".join(pepe.ver(r) for r in ("/proponer", "/proponer/que-hay", "/proponer/alta", "/proponer/asignacion", "/proponer/programa",
                                            "/proponer/rotacion", "/acceso", "/ayuda"))
    assert "api_token" in paginas and "tienda" in paginas
    for seccion in doble.vault.values():
        for valor in seccion.values():
            assert str(valor) not in paginas
    assert "Desbloquear</a>" not in paginas and 'href="/secretos"' not in pepe.ver("/proponer")
    assert pepe.get("/proponer/destino").status_code == 404


@pytest.mark.parametrize("tipo,datos,guarda", [
    ("alta", {"nombre": "pasarela_clave", "modo": "externa", "forma": "env_key", "ct": "111", "fichero": "/opt/tienda/.env", "clave": "PASARELA"},
     {"nombre": "pasarela_clave", "modo": "externa", "origen": {"ct": 111, "tipo": "env_key", "fichero": "/opt/tienda/.env", "clave": "PASARELA"}}),
    ("alta", {"nombre": "pasarela_clave", "modo": "externa", "forma": "", "nota": "la da el banco"},
     {"nombre": "pasarela_clave", "modo": "externa", "nota": "la da el banco"}),
    ("programa", {"servicio": "nuevo", "ct": "205", "ruta": "/opt/nuevo/.env", "variables": "UNA, DOS"},
     {"servicio": "nuevo", "ct": 205, "ruta": "/opt/nuevo/.env", "mundo": "produccion", "variables": ["UNA", "DOS"]}),
    ("asignacion", {"variable": "PASARELA", "cual": "nuevo", "nombre": "pasarela_clave", "modo": "interna"},
     {"programa": "tienda", "variable": "PASARELA", "nuevo": {"nombre": "pasarela_clave", "modo": "interna"}}),
    ("asignacion", {"variable": "PASARELA", "cual": "uno", "secreto": "api_token"},
     {"programa": "tienda", "variable": "PASARELA", "secreto": "api_token"}),
    ("rotacion", {"secreto": "api_token"}, {"secreto": "api_token"})])
def test_proponer_cada_cosa(app, pepe, tipo, datos, guarda):
    """El CT 111 está vetado a los agentes (hacer_config): a una persona, no."""
    if tipo == "asignacion":
        datos = {**datos, "programa": ref(app, "programa", "tienda")}
    if "secreto" in datos:
        datos = {**datos, "secreto": ref(app, "secreto", datos["secreto"])}
    r = pepe.post(f"/proponer/{tipo}", **datos, motivo="hace falta")
    assert r.status_code == 302, re.findall(r'role="alert">([^<]+)', r.get_data(as_text=True))
    (p,) = app.extensions["boveda"]["agentes"].propuestas()
    assert p["datos"] == guarda and p["testigo"] == {"id": "u:pepe", "nombre": "pepe"} and p["estado"] == "pendiente"
    assert "hace falta" in pepe.ver("/proponer")
    assert any(x["accion"] == "propuesta-de-persona" and x["quien"] == "pepe" for x in acciones(app))


@pytest.mark.parametrize("tipo,datos,motivo", [
    ("alta", {"nombre": "Mal Nombre", "motivo": "x"}, ""), ("alta", {"nombre": "bien", "motivo": ""}, "Di por qué"),
    ("alta", {"nombre": "bien", "motivo": "x" * 301}, "300"), ("alta", {"nombre": "api_token", "motivo": "x"}, "Ya hay un secreto"),
    ("rotacion", {"secreto": "", "motivo": "x"}, ""), ("programa", {"servicio": "s", "ct": "abc", "ruta": "/x", "motivo": "x"}, "CT")])
def test_una_propuesta_mal_escrita_se_puede_corregir(app, pepe, tipo, datos, motivo):
    r = pepe.post(f"/proponer/{tipo}", **datos)
    assert r.status_code in (400, 409) and motivo in r.get_data(as_text=True)
    assert app.extensions["boveda"]["agentes"].propuestas() == []


def test_pegar_un_valor_se_dice_no_se_guarda_y_no_sirve_para_adivinar(app, pepe, reloj, estado):
    for van in (1, 2, 3):
        r = pepe.post("/proponer/alta", nombre="otro", motivo=VALOR)
        texto = r.get_data(as_text=True)
        assert r.status_code == 400 and "lleva el valor de un secreto" in texto and VALOR not in texto
        assert acciones(app)[-1]["accion"] == "propuesta-de-persona-rechazada" and acciones(app)[-1]["veces"] == van
    assert pepe.post("/proponer/alta", nombre="otro", motivo="sin valor").status_code == 429       # ya no comprueba nada más hoy
    assert app.extensions["boveda"]["agentes"].propuestas() == []
    assert VALOR not in (estado / "agentes.json").read_text() + (estado / "auditoria.jsonl").read_text()
    reloj.avanzar(86400)
    assert Persona(app, "pepe").post("/proponer/alta", nombre="otro", motivo="sin valor").status_code == 302


def test_lo_que_propone_una_persona_lo_aprueba_y_lo_aplica_otra(app, ana, pepe, doble):
    pepe.post("/proponer/programa", servicio="nuevo", ct="111", ruta="/opt/nuevo/.env", variables="UNA", motivo="lo estrenamos")
    (p,) = app.extensions["boveda"]["agentes"].propuestas()
    assert pepe.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"]).status_code == 403
    bea = invitar(app, ana)
    bea.abrir(SUYA)
    assert "pepe propone: añadir el servicio «nuevo»" in bea.ver("/")
    assert "la persona" in bea.ver(f"/propuestas/{p['id']}")
    r = bea.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"], seguir="1")
    assert r.status_code == 200, r.get_data(as_text=True)[-600:]
    pid = re.search(r'name="pendiente" value="([^"]+)"', r.get_data(as_text=True)).group(1)
    assert bea.post(f"/propuestas/{p['id']}/aplicar", pendiente=pid).status_code == 200
    assert "nuevo" in doble.mapa()["despliegues"]
    assert "aplicada" in pepe.ver("/proponer")


def test_un_agente_sigue_teniendo_maquinas_vetadas(app):
    alm = app.extensions["boveda"]["agentes"]
    with app.app_context(), pytest.raises(AG.Prohibido):
        AG.normalizar(alm, app.extensions["boveda"]["motor"].mapa(), "programa", {"servicio": "x", "ct": 111, "ruta": "/x", "variables": []},
                      frozenset({"111"}))


def test_una_persona_si_puede_proponer_donde_un_agente_no():
    """Las de desarrollo y las que no son de Proxmox están vetadas a un agente aunque la lista esté vacía."""
    desp = {"x": {"ct": 201, "mundo": "desarrollo"}}
    for maquina in (201, "nas"):
        assert AG.ct_prohibido(maquina, desp, frozenset()) and not AG.ct_prohibido(maquina, desp, AG.PERSONA)


def test_lo_de_quien_ya_no_esta_no_se_aprueba(app, ana, pepe, gente):
    pepe.post("/proponer/rotacion", secreto=ref(app, "secreto", "api_token"), motivo="x")
    (p,) = app.extensions["boveda"]["agentes"].propuestas()
    gente.borrar_usuario("pepe")                                   # por la consola: la propuesta queda ahí
    r = ana.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"])
    assert r.status_code == 409 and "ya no está" in r.get_data(as_text=True)


# ── 9. La consola ────────────────────────────────────────────────────────────
@pytest.fixture
def consola(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_MODO", "personal")
    monkeypatch.setenv("BOVEDA_ESTADO", str(tmp_path / "e"))

    def orden(*args):
        rc = cli(list(args))
        s = capsys.readouterr()
        return rc, s.out + s.err
    orden.estado = tmp_path / "e"
    return orden


def test_la_consola_da_y_cambia_papeles(consola):
    assert "papel: administrar" in consola("enlace", "ana")[1]
    assert "papel: proponer" in consola("enlace", "beatriz")[1]
    assert "papel: administrar" in consola("enlace", "carlos", "--papel", "administrar")[1]
    rc, salida = consola("papel", "beatriz", "aprobar")
    assert rc == 0 and "de proponer a aprobar" in salida and "Miembros" in salida
    LL.guardar_sobre(consola.estado, "beatriz", b"x")
    assert consola("olvidar-frase", "beatriz")[0] == 0 and LL.sobre(consola.estado, "beatriz") is None
    LL.guardar_sobre(consola.estado, "beatriz", b"x")
    consola("papel", "beatriz", "proponer")
    assert LL.sobre(consola.estado, "beatriz") is None
    LL.guardar_sobre(consola.estado, "carlos", b"x")
    consola("borrar", "carlos")
    assert LL.sobre(consola.estado, "carlos") is None
    assert "beatriz: proponer;" in consola("lista")[1]
