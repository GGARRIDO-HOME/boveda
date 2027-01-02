"""0.19.0: la comprobación nocturna dice QUÉ cambió en cada máquina, y sale en el Resumen como si se hubiera pulsado «Comparar».

Hasta la 0.18.0 miraba la fecha de cada fichero: avisaba de uno que se había vuelto a guardar igual y, si había cambiado algo, no decía
qué. Y quien cambiaba un ajuste a mano en la máquina veía en la bóveda «cambios sin aplicar»: al aplicarlos, lo deshacía."""
import datetime as dt
import json
import re
import types

import pytest

from boveda import comparar as CMP
from boveda import seguridad as S
from boveda.conectores import operaciones as op
from boveda.motor import huellas as H
from boveda.motor import nocturna as MN
from boveda.motor import sin_clave as SC
from boveda.motor.contrato import Resultado
from boveda.motor.render import Render
from conftest import PIMIENTA_PRUEBAS as PIM
from conftest_agentes import VALORES_VAULT

ENV = "/opt/tienda/.env"
LUEGO = 4102444800                       # 2100: cualquier fichero «cambió» después de la última vez que se miró


def _html(r):
    return r.get_data(as_text=True)


def _bloque(veredicto="EQUIVALENTE", svc="tienda", ruta=ENV, **k):
    return {"servicio": svc, "ruta": ruta, "veredicto": veredicto, "diff": [], "solo_ct": [], "solo_tpl": [], "error": "", **k}


@pytest.fixture
def noche(abierto_pim, doble, app_pimienta, monkeypatch):
    """La 201, que ya se comparó y estaba bien. `n.pasa(bloque…)` hace la comprobación de noche con eso en la máquina."""
    monkeypatch.setattr(doble, "huellas", lambda: {
        "version": 1, "pimienta": S.hp("pimienta", PIM)[:8], "agujas": {S.hp(v, PIM): k.lower() for d in doble.vault.values() for k, v in d.items()},
        "secretos": {k: {"seccion": s, "huella": S.hp(v, PIM)} for s, d in doble.vault.items() for k, v in d.items()}})

    class N:
        suya: dict = {}                  # variable -> lo que hay en la máquina
        filas: list = []
        ficheros: dict = {ENV: LUEGO}
    real = doble.ensayo

    def ensayo(ct, clave):
        r, bl = real(ct, clave)
        for b in bl:
            b.update(veredicto="IDENTICO", solo_ct=[], diff=[], solo_tpl=[])
        return r, bl
    monkeypatch.setattr(doble, "ensayo", ensayo)
    monkeypatch.setattr(doble, "verificar", lambda secreto=None, recien=False, ct=None: (
        doble._anotar("verificar"), (Resultado(0, ""), [f for f in N.filas if ct is None or f["ct"] == str(ct)]))[1])
    monkeypatch.setattr(doble, "huella_captura", lambda ct, ruta, var, sec, tipo="env_key": (
        (Resultado(0, ""), {"ok": True, "huella": S.hp(N.suya[var], PIM)}) if var in N.suya else (Resultado(1, ""), {"ok": False, "huella": None, "motivo": "no"})))

    def pasa(*bloques, lugar="201", **mas):
        doble.respuesta_nocturna = {"nodos": {}, "destinos": {}, "ficheros": {lugar: {"ok": True, "ficheros": N.ficheros}}, "env": {lugar: list(bloques)}, **mas}
        r = abierto_pim.post("/configuracion/avisos/nocturna", {})
        assert r.status_code == 200, _html(r)
        return app_pimienta.extensions["boveda"]["avisos"].leer()["nocturna"]["hallazgos"]
    N.nav, N.doble, N.pasa, N.app = abierto_pim, doble, pasa, app_pimienta
    N.ext = app_pimienta.extensions["boveda"]
    N.cosas = lambda: re.findall(r'<li data-tipo="(\w+)">.*?<strong>(.*?)</strong>', _html(abierto_pim.get("/maquinas/201")), re.S)
    N.suya, N.filas, N.ficheros = {}, [], {ENV: LUEGO}
    assert abierto_pim.post("/maquinas/201/comparar", {}).status_code == 302 and N.cosas() == []
    N.ext["ensayos"]._escribir({"201": {**N.ext["ensayos"].leer()["201"], "cuando": "2026-12-01T00:00:00+00:00"}})
    return N


# ── qué cambió ───────────────────────────────────────────────────────────────
def test_un_ajuste_cambiado_a_mano_sale_con_su_nombre(noche):
    noche.suya["LOG_LEVEL"] = "debug"
    assert noche.pasa(_bloque("DIFF", diff=["LOG_LEVEL"])) == ["201: LOG_LEVEL de tienda se cambió a mano en la máquina."]
    assert noche.cosas() == [("ajuste", "LOG_LEVEL de tienda se cambió a mano en la máquina")]
    assert ": LOG_LEVEL de tienda se cambió a mano en la máquina" in _html(noche.nav.get("/")), "y no «lOG_LEVEL»"
    assert "debug" not in (noche.ext["verificacion"].fichero.read_text())
    assert "cambió en la máquina" in _html(noche.nav.get("/programas/tienda?ver=configuracion"))


def test_un_secreto_y_una_variable_de_mas_tambien(noche):
    noche.suya["API_TOKEN"] = "puesto-a-mano"
    hay = noche.pasa(_bloque("DIFF", diff=["API_TOKEN"], solo_ct=["VALIDATOR_MEMORY"]))
    assert "201: api_token cambió en la máquina." in hay and "201: tienda tiene una variable que la bóveda no conoce (VALIDATOR_MEMORY)." in hay
    html = _html(noche.nav.get("/adoptar/201"))
    assert "VALIDATOR_MEMORY" in html, "lo que vio de noche se puede guardar sin comparar otra vez"


def test_si_el_fichero_dice_lo_mismo_su_fecha_no_importa(noche):
    assert noche.pasa(_bloque()) == [] and noche.cosas() == []


def test_lo_que_falta_por_aplicar_no_es_una_novedad_de_la_noche(noche):
    """Lo cambió la bóveda: sale en el Resumen, pero no hay que avisar a nadie a las tres de la mañana."""
    noche.suya["LOG_LEVEL"] = "info"
    noche.doble.plantillas["tienda"] = noche.doble.plantillas["tienda"].replace("LOG_LEVEL=info", "LOG_LEVEL=warning") + "NUEVA=1\n"
    assert noche.pasa(_bloque("DIFF", diff=["LOG_LEVEL"], solo_tpl=["NUEVA"])) == []
    assert noche.cosas() == [("aplicar", "tienda tiene cambios de la bóveda sin aplicar (LOG_LEVEL, NUEVA)")]


def test_una_variable_que_alguien_quito_de_la_maquina_si_se_avisa(noche):
    hay = noche.pasa(_bloque("PARCIAL", solo_tpl=["LOG_LEVEL"]))
    assert len(hay) == 1 and "LOG_LEVEL" in hay[0]


def test_cambiaron_los_dos(noche):
    noche.suya["LOG_LEVEL"] = "debug"
    noche.doble.plantillas["tienda"] = noche.doble.plantillas["tienda"].replace("LOG_LEVEL=info", "LOG_LEVEL=warning")
    assert noche.pasa(_bloque("DIFF", diff=["LOG_LEVEL"])) == ["201: LOG_LEVEL de tienda se cambió a mano en la máquina y también en la bóveda."]


def test_el_proceso_con_lo_de_antes_tambien_se_mira(noche):
    noche.filas = [{"ct": "201", "var": "API_TOKEN", "estado": "RANCIO", "tipo": "env"}]
    assert noche.pasa(_bloque()) == ["201: tienda sigue usando el valor de antes (API_TOKEN)."]


# ── los ficheros sueltos ─────────────────────────────────────────────────────
SUELTO = "/opt/proxy/rutas.yml"


def test_un_fichero_suelto_solo_cuenta_si_lo_de_la_boveda_ha_cambiado(noche):
    from boveda import mapa_texto as MT
    noche.ficheros[SUELTO] = LUEGO
    viejo = f"{SUELTO} cambió fuera de la bóveda"
    assert any(viejo in x for x in noche.pasa(_bloque())), "no se sabe qué lleva: queda la fecha"
    noche.doble.texto_mapa = MT.anadir_destino(noche.doble.texto_mapa, "libre_jwt", {
        "ct": 201, "servicio": "tienda", "formato": "yaml_lista", "fichero": SUELTO, "clave": "admin"})
    assert any(viejo in x for x in noche.pasa(_bloque())), "nadie lo ha podido mirar: queda la fecha"
    noche.filas = [{"ct": "201", "var": "admin", "estado": "n/d", "tipo": "env"}]
    assert any(viejo in x for x in noche.pasa(_bloque()))
    noche.filas = [{"ct": "202", "var": "admin", "estado": "OK", "tipo": "env"}]
    assert any(viejo in x for x in noche.pasa(_bloque())), "el de otra máquina no cuenta"
    noche.filas = [{"ct": "201", "var": "admin", "estado": "OK", "tipo": "env"}]
    assert noche.pasa(_bloque()) == [], "cambiaron las rutas del proxy, no la clave"


# ── lo que no se pudo mirar ──────────────────────────────────────────────────
def test_lo_que_no_se_pudo_leer_no_borra_lo_que_se_sabia(noche):
    hay = noche.pasa(_bloque("ERROR", error="no se pudo leer el fichero (ErrorConexion)"))
    assert noche.cosas() == [] and hay and ENV in hay[0], "queda la fecha"
    assert "noche" not in noche.ext["verificacion"].lugar("201")


def test_sin_la_fecha_pero_comparado_no_es_un_fallo(noche):
    noche.suya["LOG_LEVEL"] = "debug"
    malas = {"ficheros": {"201": {"ok": False, "motivo": "AttributeError"}}}
    assert noche.pasa(_bloque("DIFF", diff=["LOG_LEVEL"]), **malas) == ["201: LOG_LEVEL de tienda se cambió a mano en la máquina."]
    assert any("no se pudieron mirar sus ficheros" in x for x in noche.pasa(**malas))


def test_un_motor_que_no_contesta_no_toca_lo_guardado(noche):
    noche.doble.fallar["nocturna"] = "sin ssh"
    antes = noche.ext["verificacion"].leer()
    assert "No se pudo hacer la comprobación" in noche.pasa(_bloque("DIFF", diff=["LOG_LEVEL"]))[0]
    assert noche.ext["verificacion"].leer() == antes


def test_si_no_se_puede_mirar_lo_que_usan_los_servicios_no_se_borra_lo_de_antes(noche, monkeypatch):
    noche.filas = [{"ct": "201", "var": "API_TOKEN", "estado": "RANCIO", "tipo": "env"}]
    noche.pasa(_bloque())
    antes = noche.ext["verificacion"].lugar("201")["filas"]
    monkeypatch.setattr(noche.doble, "verificar", lambda *a, **k: (Resultado(1, "sin la pimienta"), []))
    hay = noche.pasa(_bloque())
    assert any("No se pudo mirar lo que usa cada servicio" in x for x in hay) and noche.ext["verificacion"].lugar("201")["filas"] == antes


# ── lo de la noche vale hasta que se vuelve a mirar ─────────────────────────
def test_comparar_o_aplicar_despues_manda_sobre_lo_de_la_noche(noche):
    noche.suya["LOG_LEVEL"] = "debug"
    noche.pasa(_bloque("DIFF", diff=["LOG_LEVEL"]))
    assert noche.cosas()
    noche.nav.post("/maquinas/201/comparar", {})
    assert noche.cosas() == []


@pytest.mark.parametrize("ensayo, gana", [({"cuando": "2026-12-31T00:00:00+00:00"}, "noche"), ({"cuando": "2027-01-02T00:00:00+00:00"}, "ensayo"),
                                          ({"cuando": "2026-12-31T00:00:00+00:00", "entregado": "2027-01-02T00:00:00+00:00"}, "ensayo"), ({}, "noche")])
def test_ultimo(ensayo, gana):
    lugar = {"noche": {"cuando": "2027-01-01T03:30:00+00:00", "bloques": [_bloque("DIFF")]}}
    ensayo = {"bloques": [_bloque("IDENTICO"), _bloque("IDENTICO", svc="otro"), _bloque("ERROR", svc="roto")], **ensayo}
    u = CMP.ultimo(ensayo, lugar)
    assert [(b["servicio"], b["veredicto"]) for b in u["bloques"]] == (
        [("tienda", "DIFF"), ("otro", "IDENTICO")] if gana == "noche" else [("tienda", "IDENTICO"), ("otro", "IDENTICO"), ("roto", "ERROR")])
    assert CMP.ultimo(ensayo, {}) is ensayo


# ── «El de la máquina» ───────────────────────────────────────────────────────
def _boton(noche):
    html = _html(noche.nav.get("/maquinas/201"))
    f = re.search(r'<form method="post" action="(/maquinas/201/ajuste)".*?</form>', html, re.S)
    return f.group(1), dict(re.findall(r'name="(servicio|var|huella)" value="([^"]*)"', f.group(0)))


@pytest.fixture
def cambiado(noche):
    noche.suya["LOG_LEVEL"] = "debug"
    noche.doble.env_guest = {ENV: f"API_TOKEN={VALORES_VAULT[0]}\nLOG_LEVEL=debug\n"}
    noche.pasa(_bloque("DIFF", diff=["LOG_LEVEL"]))
    return noche


def test_quedarse_con_el_de_la_maquina(cambiado):
    url, campos = _boton(cambiado)
    assert campos == {"servicio": "tienda", "var": "LOG_LEVEL", "huella": S.hp("debug", PIM)}
    r = cambiado.nav.post(url, campos)
    assert r.status_code == 303, _html(r)
    assert "LOG_LEVEL=debug\n" in cambiado.doble.plantillas["tienda"] and VALORES_VAULT[0] not in cambiado.doble.plantillas["tienda"]
    assert cambiado.cosas() == [], "se vuelve a comparar"
    assert "debug" not in str(cambiado.ext["auditoria"].leer())


@pytest.mark.parametrize("hay, dice, codigo", [
    ("LOG_LEVEL=otra-vez", "cambió otra vez", 409),
    (f"LOG_LEVEL={VALORES_VAULT[0]}", "es un secreto del vault", 400),
    ("LOG_LEVEL=ghp_" + "A1b2C3d4E5" * 3 + "F6g7H8", "parece una clave", 400)])
def test_solo_se_guarda_lo_que_se_vio_y_no_es_un_secreto(cambiado, hay, dice, codigo):
    url, campos = _boton(cambiado)
    cambiado.doble.env_guest = {ENV: f"API_TOKEN=x\n{hay}\n"}
    if codigo == 400:
        campos["huella"] = S.hp(hay.partition("=")[2], PIM)
    r = cambiado.nav.post(url, campos)
    assert r.status_code == codigo and dice in _html(r) and "LOG_LEVEL=info\n" in cambiado.doble.plantillas["tienda"]


def test_solo_un_ajuste_de_un_servicio_de_esa_maquina(cambiado):
    url, campos = _boton(cambiado)
    assert cambiado.nav.post(url, {**campos, "servicio": "notas"}).status_code == 404
    assert cambiado.nav.post(url, {**campos, "servicio": "nadie"}).status_code == 404
    assert cambiado.nav.post("/maquinas/999/ajuste", campos).status_code == 404
    # Ni la de un secreto (dejaría su valor en claro en la plantilla) ni una que la bóveda no conoce, aunque estén en la máquina.
    cambiado.doble.env_guest = {ENV: "API_TOKEN=puesto-a-mano\nDE_MAS=puesto-a-mano\nLOG_LEVEL=debug\n"}
    antes = cambiado.doble.plantillas["tienda"]
    for var in ("API_TOKEN", "DE_MAS"):
        r = cambiado.nav.post(url, {**campos, "var": var, "huella": S.hp("puesto-a-mano", PIM)})
        assert r.status_code == 400 and "no es un ajuste" in _html(r) and cambiado.doble.plantillas["tienda"] == antes


def test_sin_desbloquear_no_hay_boton_ni_se_puede(cambiado):
    url, campos = _boton(cambiado)
    cambiado.nav.post("/bloquear", {})
    assert "El de la máquina" not in _html(cambiado.nav.get("/maquinas/201"))
    assert cambiado.nav.post(url, campos).status_code in (302, 403) and "LOG_LEVEL=info\n" in cambiado.doble.plantillas["tienda"]


# ── sin canal ────────────────────────────────────────────────────────────────
def test_si_encuentra_algo_y_no_hay_canal_se_dice(noche, monkeypatch):
    titulo = "No tienes ningún canal de aviso"
    noche.pasa(_bloque())
    assert titulo not in _html(noche.nav.get("/"))
    noche.pasa(_bloque("PARCIAL", solo_ct=["VALIDATOR_MEMORY"]))
    assert titulo in _html(noche.nav.get("/"))
    monkeypatch.setattr(noche.ext["avisos"], "canales", lambda: [{"id": "c1"}])
    assert titulo not in _html(noche.nav.get("/"))


# ── el motor: comparar sin la clave ──────────────────────────────────────────
INDICE = types.SimpleNamespace(pimienta=PIM, problemas=[], util=True, secretos={
    n: {"seccion": "services", "huella": H.hp(v, PIM)} for n, v in {"CLAVE": "se:cre@to", "OTRA": "dos", "COMILLAS": '"con comillas"'}.items()})


def _hueco(texto):
    return re.sub(r"<(\w+)>", lambda m: f"{SC.INI}{m.group(1)}{SC.FIN}", texto)


@pytest.mark.parametrize("espera, hay, igual", [
    ("info", "info", True), ("info", "debug", False),
    ("<CLAVE>", "se:cre@to", True), ("<CLAVE>", "otro", False), ("<CLAVE>", "", False),
    ("pg://u:<CLAVE>@h/b", "pg://u:se:cre@to@h/b", True), ("pg://u:<CLAVE>@h/b", "pg://u:se:cre@to@otro/b", False),
    ("pg://u:<CLAVE>@h/b", "pg://u:se:cre@to@x/b", False), ("pg://u:<CLAVE>@h/b", "pg://x:se:cre@to@h/b", False), ("pg://u:<CLAVE>@h/b", "pg://u:se:cre@to@h/bb", False),
    ("<CLAVE>:<OTRA>", "se:cre@to:dos", True), ("<CLAVE>:<OTRA>", "se:cre@to:tres", False), ("<CLAVE><OTRA>", "se:cre@todos", True),
    ("<NO_ESTA>", "se:cre@to", False), ("<CLAVE>", "a" * (SC.TOPE_VALOR + 1), False)])
def test_un_secreto_se_reconoce_por_su_huella_tambien_dentro_de_un_texto(espera, hay, igual):
    assert SC.coincide(_hueco(espera), hay, INDICE) is igual


@pytest.fixture
def motor(monkeypatch):
    """`motor(plantilla, fichero de la máquina)` -> el bloque que sale. El render es el de verdad en lo que importa: los huecos."""
    def ver(plantilla, real, indice=INDICE, varias=(), rc=0):
        monkeypatch.setattr(SC.render, "renderizar", lambda svc, d, secretos: Render(rc, re.sub(r"<(\w+)>", lambda m: secretos[m.group(1)], plantilla)))
        monkeypatch.setattr(SC.render, "lineas_env_ml", lambda *a: dict.fromkeys(varias, ""))
        return SC.bloque("tienda", ENV, real, None, indice)
    return ver


def test_el_motor_dice_nombres_y_nunca_valores(motor):
    b = motor("A=1\nB=<CLAVE>\nC=x\nD='y'\n", "A=2\nB=se:cre@to\nD=y\nZ=3\n# nota=1\n")
    assert (b["veredicto"], b["diff"], b["solo_tpl"], b["solo_ct"]) == ("DIFF", ["A"], ["C"], ["Z"])
    assert motor("A=1\n", "\n# otra nota\nA=1\n")["veredicto"] == "EQUIVALENTE"
    assert motor("A=1\n", "A=1\nB=2\n")["veredicto"] == "PARCIAL"
    assert motor("A=1\n", None)["veredicto"] == "NUEVO"
    assert motor("A=1\n", "A=1\n", rc=1)["veredicto"] == "ERROR"
    raro = motor("A=1\n", "A=1\n<script>x</script>=2\nB=1\nB=2\n")
    assert "<script>" not in json.dumps(raro) and SC.RARA in raro["solo_ct"] and "B" in raro["solo_ct"]


def test_el_motor_con_comillas_varias_lineas_y_huellas_viejas(motor):
    assert motor('A=<COMILLAS>\n', 'A="con comillas"\n')["diff"] == [], "las comillas son del secreto"
    assert motor('A=<COMILLAS>\n', 'A=otra\nA="con comillas"\n')["diff"] == ["A"], "está dos veces: no es lo mismo"
    assert motor("PEM=<CLAVE>\n", 'PEM="una\\ndos"\n', varias=("PEM",))["diff"] == [], "ese lo mira la verificación de lo vivo"
    viejas = types.SimpleNamespace(**{**vars(INDICE), "problemas": ["huellas.json es de otra versión de services: regenerar"]})
    b = motor("A=1\nB=<CLAVE>\n", "A=2\nB=rotada\n", viejas)
    assert b["diff"] == ["A"], "sin huellas al día no se acusa a ningún secreto"


def test_el_motor_recorre_los_servicios_de_las_maquinas_pedidas(monkeypatch, motor):
    motor("A=1\n", "")
    desp = {"tienda": {"ct": 201, "env": ENV}, "caida": {"ct": 202, "env": "/opt/c/.env"}, "nueva": {"ct": 203, "env": "/opt/n/.env"},
            "pod": {"ct": 203, "env": "/kubernetes/x/y"}, "aparte": {"ct": 999, "env": "/opt/a/.env"}}
    monkeypatch.setattr(SC.registro, "despliegues", lambda: desp)
    monkeypatch.setattr(SC._datos, "datos", lambda: None)
    monkeypatch.setattr(SC._huellas, "cargar_huellas", lambda: INDICE)

    class C:
        def lugar(self, ct):
            return ct

        def leer(self, lugar, ruta):
            if lugar == "202":
                raise op.ErrorConexion("la 202 no contesta: secreto=1")
            if lugar == "203":
                raise op.NoExiste("no")
            return b"A=5\n"
    d = SC.comparar(C(), ["201", "202", "203"])
    assert {ct: [(b["servicio"], b["veredicto"]) for b in bs] for ct, bs in d.items()} == {
        "201": [("tienda", "DIFF")], "202": [("caida", "ERROR")], "203": [("nueva", "NUEVO")]}
    assert "secreto=1" not in json.dumps(d)
    monkeypatch.setattr(SC._huellas, "cargar_huellas", lambda: types.SimpleNamespace(**{**vars(INDICE), "pimienta": b"", "problemas": ["sin pimienta"]}))
    with pytest.raises(ValueError):
        SC.comparar(C(), ["201"])


def test_si_comparar_falla_la_noche_sigue_con_las_fechas(monkeypatch, capsys):
    monkeypatch.setattr(MN._datos, "datos", lambda: types.SimpleNamespace(topologia=None))
    monkeypatch.setattr(MN.elegir, "conector", lambda topo: None)
    monkeypatch.setattr(MN, "mirar", lambda c, cts: {"nodos": {}, "destinos": {}, "ficheros": {"201": {"ok": True, "ficheros": {}}}})
    monkeypatch.setattr(MN.sin_clave, "comparar", lambda c, cts: 1 / 0)
    assert MN.main(["201"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["env"] == {} and "ZeroDivisionError" in d["motivo_env"] and d["ficheros"]["201"]["ok"]


def test_la_hora_de_la_noche_se_entiende():
    assert CMP._momento("no es una fecha") == 0.0 and CMP._momento(None) == 0.0
    assert CMP._momento("2027-01-01T00:00:00+00:00") == dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc).timestamp()
