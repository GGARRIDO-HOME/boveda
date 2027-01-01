"""0.17.0: un solo «Comparar» y aplicar por servicio, en la web.

Había cuatro botones para preguntar lo mismo, y «Aplicar» reiniciaba todos los servicios de la máquina. Ahora comparar mira el
fichero, lo que usa el proceso y los ficheros sueltos, dice QUIÉN cambió, y se aplica solo lo que se marca."""
import json
import re

import pytest
import yaml

from boveda import comparar as CMP
from boveda import mapa_texto as MT
from boveda import seguridad as S
from boveda.motor.contrato import Resultado

PIM = b"pimienta-de-las-pruebas"
ENV = "/opt/tienda/.env"


def _html(r):
    return r.get_data(as_text=True)


def _pendiente(html):
    return re.search(r'name="pendiente" value="([^"]+)"', html).group(1)


def _h(valor):
    return S.hp(valor, PIM)


@pytest.fixture
def maquina(abierto, doble, monkeypatch):
    """La 201 con dos servicios, tienda y caja. `m.bloques` es lo que dice el ensayo de cada uno y `m.filas`, lo vivo."""
    doble.texto_mapa = doble.texto_mapa.replace("  notas:\n    ct: 202\n", "  caja:\n    ct: 201\n    env: /opt/caja/.env\n    secundario: true\n  notas:\n    ct: 202\n", 1)
    doble.plantillas["caja"] = "CAJA_TOKEN=${SECRET:libre_jwt}\n"
    doble.texto_mapa = MT.anadir_destino(doble.texto_mapa, "libre_jwt", {"ct": 201, "servicio": "caja", "var": "CAJA_TOKEN"})
    monkeypatch.setattr(doble, "huellas", lambda: {"version": 1, "secretos": {
        k: {"seccion": s, "huella": _h(v)} for s, d in doble.vault.items() for k, v in d.items()}, "agujas": {}})

    class M:
        bloques: dict = {}
        filas: list = []
        suya: dict = {}              # (ruta, variable) -> el valor que hay en la máquina
    real = doble.ensayo

    def ensayo(ct, clave):
        r, bl = real(ct, clave)
        for b in bl:
            b.update(veredicto="IDENTICO", solo_ct=[])
            b.update(M.bloques.get(b["servicio"], {}))
        return r, bl

    def verificar(secreto=None, recien=False, ct=None):
        doble._anotar("verificar", secreto, *([ct] if ct is not None else []))
        return Resultado(0, ""), [f for f in M.filas if ct is None or f["ct"] == str(ct)]
    monkeypatch.setattr(doble, "ensayo", ensayo)
    monkeypatch.setattr(doble, "verificar", verificar)
    monkeypatch.setattr(doble, "huella_captura", lambda ct, ruta, var, sec, tipo="env_key": (
        doble._anotar("huella_captura", var or ruta), (Resultado(0, ""), {"ok": True, "huella": _h(M.suya[(ruta, var)])} if (ruta, var) in M.suya
                                                       else {"ok": False, "huella": None, "motivo": "no se pudo"}))[1])
    M.nav, M.doble = abierto, doble
    M.comparar = lambda: abierto.post("/maquinas/201/comparar", {})
    M.ficha = lambda ver="": _html(abierto.get("/maquinas/201" + (f"?ver={ver}" if ver else "")))
    M.cosas = lambda: re.findall(r'<li data-tipo="(\w+)">.*?<strong>(.*?)</strong>', M.ficha(), re.S)
    M.desplegado = lambda: [c for c in doble.llamadas if c[0].startswith("desplegar") or c[0] == "entregar_destino"]
    M.bloques, M.filas, M.suya = {}, [], {}
    return M


DIFF = {"veredicto": "DIFF", "diff": ["API_TOKEN"]}


# ── quién cambió ──────────────────────────────────────────────────────────────

def _coinciden_y_luego(m, en_la_maquina=None, en_la_boveda=None):
    """Se comparan estando iguales, y después cambia uno (o los dos)."""
    antes = m.doble.vault["services"]["API_TOKEN"]
    assert m.comparar().status_code == 302 and m.cosas() == []
    m.bloques["tienda"] = DIFF
    m.suya[(ENV, "API_TOKEN")] = en_la_maquina or antes
    if en_la_boveda:
        m.doble.vault["services"]["API_TOKEN"] = en_la_boveda
    m.comparar()
    return m.cosas()


def test_si_cambio_la_maquina_pregunta_cual_es_el_bueno(maquina):
    assert _coinciden_y_luego(maquina, en_la_maquina="otro-valor-puesto-a-mano") == [("maquina", "api_token cambió en la máquina")]
    html = maquina.ficha()
    assert "¿Cuál es el bueno? No se ve ningún valor." in html and "El de la bóveda</button>" in html
    assert "otro-valor-puesto-a-mano" not in html and maquina.doble.vault["services"]["API_TOKEN"] not in html


def test_si_cambio_la_boveda_falta_aplicarlo(maquina):
    """Tras rotar desde la bóveda, «Comprobar si alguno cambió» decía que había cambiado la máquina."""
    assert _coinciden_y_luego(maquina, en_la_boveda="rotado-desde-la-boveda") == [
        ("aplicar", "tienda tiene cambios de la bóveda sin aplicar (API_TOKEN)")]


def test_si_cambiaron_los_dos_lo_dice(maquina):
    assert _coinciden_y_luego(maquina, "uno", "otro") == [("maquina", "api_token cambió en la máquina y también en la bóveda")]


def test_sin_haberlas_visto_iguales_no_se_inventa_quien_cambio(maquina):
    maquina.bloques["tienda"], maquina.suya[(ENV, "API_TOKEN")] = DIFF, "otro"
    maquina.comparar()
    assert [t for t, _ in maquina.cosas()] == ["aplicar"]
    assert CMP.Comparaciones(maquina.nav.c.application.extensions["boveda"]["verificacion"].fichero).lugar(201)["quien"][
        "tienda:API_TOKEN"]["quien"] == "no_se_sabe"


def test_el_dia_en_que_se_importo_tambien_cuenta(maquina):
    """La primera vez aún no se ha visto coincidir: sirve la huella que se guardó al importarlo de esa máquina."""
    doble = maquina.doble
    antes = doble.vault["services"]["API_TOKEN"]
    doble.texto_mapa = doble.texto_mapa.replace(
        "    panel: https://ejemplo.invalid/tokens\n", "    panel: https://ejemplo.invalid/tokens\n"
        f"    origen: {{ct: 201, clave: API_TOKEN, huella: {_h(antes)}}}\n"
        f'    captura: ["201", "env_key", "{ENV}", "API_TOKEN", "services"]\n', 1)
    maquina.bloques["tienda"], maquina.suya[(ENV, "API_TOKEN")] = DIFF, "puesto-a-mano"
    maquina.comparar()
    html = maquina.ficha()
    assert [t for t, _ in maquina.cosas()] == ["maquina"]
    assert f'name="huella_api_token" value="{_h("puesto-a-mano")}"' in html and "El de la máquina</button>" in html
    r = maquina.nav.post("/maquinas/201/cambiados", {"quedarse": "api_token", "huella_api_token": _h("puesto-a-mano")})
    assert r.status_code == 303 and ("capturar", 201, "api_token") in doble.llamadas


def test_uno_que_la_boveda_no_lee_de_ahi_no_ofrece_quedarselo(maquina):
    _coinciden_y_luego(maquina, en_la_maquina="a-mano")
    html = maquina.ficha()
    assert "El de la máquina</button>" not in html and "pégalo en" in html


def test_un_fichero_suelto_tambien_dice_quien_cambio(maquina):
    doble = maquina.doble
    doble.texto_mapa = doble.texto_mapa.replace("    panel: https://ejemplo.invalid/tokens\n", "    panel: https://ejemplo.invalid/tokens\n"
                                                '    captura: ["201", "fichero", "/opt/ci/token", "services"]\n', 1)
    fila = {"ct": "201", "var": "api_token", "tipo": "fichero", "estado": "OK"}
    maquina.filas = [fila]
    maquina.comparar()
    fila["estado"], maquina.suya[("/opt/ci/token", "")] = "DISTINTO", "lo-cambio-el-proyecto"
    maquina.comparar()
    assert maquina.cosas() == [("maquina", "api_token cambió en la máquina")] and "El de la máquina</button>" in maquina.ficha()
    fila["estado"] = "NO EXISTE"
    del maquina.suya[("/opt/ci/token", "")]
    maquina.comparar()
    assert maquina.cosas() == [("fichero", "Falta el fichero de api_token")]


# ── lo que usa el proceso ─────────────────────────────────────────────────────

def _vivo(m, estado):
    m.filas = [{"ct": "201", "var": "API_TOKEN", "tipo": "env", "estado": estado}]


@pytest.mark.parametrize("fila", ["RANCIO", "DISTINTO"])
def test_con_el_fichero_bien_y_el_proceso_con_lo_de_antes_falta_reiniciar(maquina, fila):
    _vivo(maquina, fila)
    maquina.comparar()
    assert maquina.cosas() == [("reiniciar", "tienda sigue usando el valor de antes (API_TOKEN)")]
    assert "Reiniciarlo</button>" in maquina.ficha() and "falta reiniciarlo" in maquina.ficha()


def test_si_lo_reinicia_su_dueno_no_hay_boton(maquina):
    maquina.doble.texto_mapa = maquina.doble.texto_mapa.replace(f"    env: {ENV}\n", f"    env: {ENV}\n    reinicio: ninguno\n", 1)
    _vivo(maquina, "RANCIO")
    maquina.comparar()
    assert "este servicio lo reinicias tú" in maquina.ficha() and "Reiniciarlo</button>" not in maquina.ficha()


def test_si_el_fichero_no_coincide_lo_que_toca_es_aplicar(maquina):
    _vivo(maquina, "DISTINTO")
    maquina.bloques["tienda"] = DIFF
    maquina.comparar()
    assert [t for t, _ in maquina.cosas()] == ["aplicar"]


def test_un_destino_que_no_va_en_el_env_se_arregla_aplicando(maquina):
    """Un YAML con otro valor no se arregla reiniciando: hay que escribirlo. Y dos que se llaman igual no se dan por buenos por uno."""
    _con_ficheros(maquina, {"ct": 201, "servicio": "caja", "formato": "yaml", "fichero": "/opt/caja/a.yml", "clave": "API_TOKEN"})
    maquina.filas = [{"ct": "201", "var": "API_TOKEN", "tipo": "env", "estado": e} for e in ("DISTINTO", "OK")]
    maquina.comparar()
    assert ("aplicar", "caja tiene cambios de la bóveda sin aplicar (API_TOKEN)") in maquina.cosas()
    html, casillas = _plan(maquina)
    assert casillas["caja"] and "/opt/caja/a.yml" in html


def test_lo_comparado_no_se_pierde_al_reiniciar_la_boveda(maquina, estado):
    _vivo(maquina, "RANCIO")
    maquina.comparar()
    guardado = CMP.Comparaciones(estado / CMP.FICHERO)
    assert guardado.lugar("201")["filas"][0]["estado"] == "RANCIO"
    assert (estado / CMP.FICHERO).stat().st_mode & 0o777 == 0o600
    texto = (estado / CMP.FICHERO).read_text()
    assert not any(v in texto for d in maquina.doble.vault.values() for v in d.values())
    (estado / CMP.FICHERO).write_text("{roto")
    assert guardado.lugar("201") == {} and guardado.get("todo") is None
    assert maquina.nav.get("/maquinas/201").status_code == 200


def test_comparar_una_no_borra_lo_de_las_demas(maquina):
    maquina.filas = [{"ct": "202", "var": "X", "tipo": "env", "estado": "RANCIO"}, {"ct": "201", "var": "API_TOKEN", "tipo": "env", "estado": "OK"}]
    maquina.nav.post("/comparar", {})
    maquina.comparar()
    v = maquina.nav.c.application.extensions["boveda"]["verificacion"]
    assert v.lugar(202)["filas"][0]["estado"] == "RANCIO" and len(v.get("todo")["filas"]) == 2


def test_todas_empieza_por_una_de_cada_nodo(maquina, monkeypatch):
    """La primera de cada nodo va sola: es la que le manda su configuración si la tiene vieja. Las demás, después y a la vez."""
    from boveda import app as A
    monkeypatch.setattr(A, "nodos_conectados", lambda: {"n5": {"host": "192.0.2.5", "puerto": 22}})
    maquina.doble.llamadas.clear()
    maquina.nav.post("/comparar", {})
    orden = [c for c in maquina.doble.llamadas if c[0] in ("ensayo", "verificar")]
    assert orden[0] == ("ensayo", 201) and sorted(orden[1:], key=str) == [("ensayo", 202), ("verificar", None)]
    ensayos = maquina.nav.c.application.extensions["boveda"]["ensayos"].leer()
    assert set(ensayos) == {"201", "202"}


# ── aplicar por servicio ──────────────────────────────────────────────────────

def _plan(m, **datos):
    m.doble.llamadas.clear()
    html = _html(m.nav.post("/entregar/ensayo", {"ct": "201", **datos}))
    casillas = dict(re.findall(r'<input type="checkbox" name="servicio" value="(\w+)"( checked)?>', html))
    return html, {k: bool(v) for k, v in casillas.items()}


def test_salen_marcados_los_que_cambian_y_solo_esos_se_aplican(maquina):
    maquina.bloques["caja"] = {"veredicto": "DIFF", "diff": ["CAJA_TOKEN"]}
    html, casillas = _plan(maquina)
    assert casillas == {"tienda": False, "caja": True} and "Aplicar lo marcado</button>" in html
    r = maquina.nav.post("/entregar/aplicar", {"pendiente": _pendiente(html), "servicio": ["caja"]})
    assert r.status_code == 200 and maquina.desplegado() == [("desplegar", 201), ("desplegar-solo", 201, "caja")]


def test_el_resultado_solo_habla_de_lo_que_se_aplico(maquina):
    maquina.bloques["tienda"] = DIFF
    html, _ = _plan(maquina, servicio="caja", repetir="1")
    html = _html(maquina.nav.post("/entregar/aplicar", {"pendiente": _pendiente(html), "servicio": ["caja"]}))
    trozo = html.split('id="comprobacion"')[1].split("</ul>")[0]
    assert "CT 201" in trozo and "Idéntica" in trozo and "tienda" not in trozo


def test_sin_marcar_ninguno_no_se_aplica_nada(maquina):
    """Con varios servicios, un formulario sin casillas no puede querer decir «todos»."""
    html, _ = _plan(maquina)
    r = maquina.nav.post("/entregar/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 400 and "No has marcado ningún servicio" in _html(r) and maquina.desplegado() == []
    assert maquina.nav.post("/entregar/aplicar", {"pendiente": _pendiente(html), "servicio": ["tienda"]}).status_code == 200, "la simulación sigue valiendo"


def test_un_servicio_que_no_estaba_en_la_simulacion_no_vale(maquina):
    html, _ = _plan(maquina, servicio="caja")
    r = maquina.nav.post("/entregar/aplicar", {"pendiente": _pendiente(html), "servicio": ["caja", "tienda"]})
    assert r.status_code == 400 and maquina.desplegado() == []
    assert maquina.nav.post("/entregar/ensayo", {"ct": "201", "servicio": "notas"}).status_code == 400


def test_lo_que_se_perderia_solo_cuenta_si_se_aplica_ese(maquina):
    maquina.bloques.update(tienda={"veredicto": "PARCIAL", "solo_ct": ["SUELTA"]}, caja={"veredicto": "DIFF", "diff": ["CAJA_TOKEN"]})
    html, _ = _plan(maquina)
    assert 'id="se-perderian"' in html
    pid = _pendiente(html)
    assert maquina.nav.post("/entregar/aplicar", {"pendiente": pid, "servicio": ["tienda", "caja"]}).status_code == 400
    assert maquina.nav.post("/entregar/aplicar", {"pendiente": pid, "servicio": ["caja"]}).status_code == 200
    assert not [c for c in maquina.doble.llamadas if c[0] == "desplegar-quitando"]


def _con_ficheros(m, *destinos):
    for d in destinos:
        m.doble.texto_mapa = MT.anadir_destino(m.doble.texto_mapa, "api_token", d)
        m.doble.en_disco[d["fichero"]] = "x"


def test_los_ficheros_van_con_su_servicio_y_los_sueltos_con_la_maquina(maquina):
    _con_ficheros(maquina, {"ct": 201, "servicio": "caja", "formato": "fichero", "fichero": "/opt/caja/clave"},
                  {"ct": 201, "formato": "fichero", "fichero": "/opt/suelto"})
    html, _ = _plan(maquina, servicio="tienda")
    assert "/opt/suelto" not in html and "/opt/caja/clave" not in html, "aplicar un servicio no escribe lo de otros"
    html, casillas = _plan(maquina)
    assert casillas == {"tienda": False, "caja": True} and 'id="sueltos"' in html and "no sabe qué servicio los usa" in html
    maquina.nav.post("/entregar/aplicar", {"pendiente": _pendiente(html), "servicio": ["tienda"]})
    assert [c for c in maquina.desplegado() if c[0] == "entregar_destino"] == [("entregar_destino", "api_token", 2)]
    html, _ = _plan(maquina)
    assert maquina.nav.post("/entregar/aplicar", {"pendiente": _pendiente(html)}).status_code == 200, "solo el suelto"
    assert maquina.desplegado() == [("entregar_destino", "api_token", 2)], "sin reiniciar nada"


def test_un_fichero_que_ya_esta_bien_no_se_vuelve_a_escribir(maquina):
    _con_ficheros(maquina, {"ct": 201, "servicio": "caja", "formato": "fichero", "fichero": "/opt/caja/clave"})
    maquina.filas = [{"ct": "201", "var": "api_token", "tipo": "fichero", "estado": "OK"}]
    html, casillas = _plan(maquina)
    assert "/opt/caja/clave" not in html and casillas == {"tienda": False, "caja": False} and 'id="nada-que-aplicar"' in html


def test_reiniciar_uno_que_ya_esta_igual(maquina):
    html, _ = _plan(maquina, servicio="tienda", repetir="1")
    assert "Reiniciar igualmente</button>" in html
    maquina.nav.post("/entregar/aplicar", {"pendiente": _pendiente(html), "servicio": ["tienda"]})
    assert maquina.desplegado() == [("desplegar", 201), ("desplegar-solo", 201, "tienda")]


def test_cambiar_un_valor_solo_toca_los_servicios_que_lo_usan(maquina):
    html = _html(maquina.nav.post("/secretos/api_token/valor/ensayo", {"origen": "pegado", "valor": "nuevo-valor-1234567890"}))
    maquina.doble.llamadas.clear()
    assert maquina.nav.post("/secretos/api_token/valor/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    assert ("desplegar-de", 201, "api_token") in maquina.doble.llamadas


# ── las pantallas ─────────────────────────────────────────────────────────────

def test_el_resumen_dice_una_cosa_por_maquina_con_su_boton(maquina):
    maquina.bloques["tienda"] = DIFF
    maquina.nav.post("/comparar", {})
    html = _html(maquina.nav.get("/"))
    trozo = html.split('data-clave="diferencias"')[1].split("</li>")[0]
    assert "CT 201: tienda tiene cambios de la bóveda sin aplicar (API_TOKEN)" in trozo and "Ver y aplicar</button>" in trozo
    assert 'name="servicio" value="tienda"' in trozo and "1 máquina con algo por decidir" in html
    maquina.bloques["caja"] = {"veredicto": "PARCIAL", "solo_ct": ["UNA"]}
    maquina.nav.post("/comparar", {})
    trozo = _html(maquina.nav.get("/")).split('data-clave="diferencias"')[1].split("</li>")[0]
    assert "CT 201: 2 cosas por decidir" in trozo and "una variable que la bóveda no conoce (UNA)" in trozo and "Ver y aplicar" not in trozo


def test_los_secretos_de_la_maquina_se_abren_desde_ella(maquina):
    maquina.bloques["tienda"] = DIFF
    maquina.comparar()
    filas = dict(re.findall(r'<a href="/secretos/(\w+)">.*?<span class="estado-fila"><span class="\w*">(.*?)</span>', maquina.ficha("secretos"), re.S))
    assert filas["api_token"] == "sin aplicar" and filas["tienda_db"] == "igual"


def test_la_ficha_del_servicio_solo_cuenta_lo_suyo(maquina):
    maquina.bloques["caja"] = {"veredicto": "DIFF", "diff": ["CAJA_TOKEN"]}
    r = maquina.nav.post("/maquinas/201/comparar", {"volver": "tienda"})
    assert r.headers["Location"].endswith("/programas/tienda") and "Igual que en la máquina" in _html(maquina.nav.get("/programas/tienda"))
    assert "1 cosa por decidir" in _html(maquina.nav.get("/programas/caja"))


def test_cada_variable_se_cambia_en_su_hoja(maquina):
    html = _html(maquina.nav.get("/programas/tienda"))
    assert "<select" not in html.split("<main")[1].split("</main>")[0], "antes, un desplegable con todos los secretos en cada fila"
    assert re.search(r'href="/programas/tienda/variables/API_TOKEN" data-hoja', html)
    hoja = _html(maquina.nav.get("/programas/tienda/variables/API_TOKEN"))
    assert "Ahora la rellena" in hoja and '/secretos/api_token/valor"' in hoja and 'class="aviso">Esta variable es un texto' not in hoja
    maquina.doble.plantillas["tienda"] += "URL=postgres://u:${SECRET:tienda_db}@h/b\n"
    assert "la línea entera pasa a ser solo ese secreto" in _html(maquina.nav.get("/programas/tienda/variables/URL"))
    for malo in ("NO_ESTA", "%3Cb%3E"):
        assert maquina.nav.get(f"/programas/tienda/variables/{malo}").status_code == 404


def test_las_hojas_piden_la_sesion(nav):
    for ruta in ("/programas/tienda/variables", "/programas/tienda/variables/API_TOKEN", "/programas/tienda/editar", "/programas/tienda/mover",
                 "/secretos/api_token/datos"):
        assert nav.get(ruta).status_code in (302, 403), ruta
    assert nav.post("/maquinas/201/comparar", {}).status_code == 403


def test_la_ficha_de_un_secreto_guarda_panel_y_nota_pero_no_un_valor(abierto_pim, doble):
    r = abierto_pim.post("/secretos/api_token/proveedor", {"proveedor": "", "panel": "https://x.invalid/a", "nota": "la  del\tcurso"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/secretos/api_token?ver=datos")
    e = yaml.safe_load(doble.texto_mapa)["services"]["api_token"]
    assert e["panel"] == "https://x.invalid/a" and e["nota"] == "la del curso" and "# comentario de una entrada" in doble.texto_mapa
    antes = doble.texto_mapa
    r = abierto_pim.post("/secretos/api_token/proveedor", {"nota": "es " + doble.vault["services"]["API_TOKEN"]})
    assert r.status_code == 400 and doble.vault["services"]["API_TOKEN"] not in _html(r) and doble.texto_mapa == antes
    assert abierto_pim.post("/secretos/api_token/proveedor", {"nota": "x" * 301}).status_code == 400
    abierto_pim.post("/secretos/api_token/proveedor", {"nota": ""})
    assert "nota" not in yaml.safe_load(doble.texto_mapa)["services"]["api_token"]


def test_el_registro_se_analiza_una_vez_y_nadie_cambia_el_de_otro():
    from boveda.motor import contrato as C
    a, b = C.leer_mapa("services: {x: {destinos: []}}"), C.leer_mapa("services: {x: {destinos: []}}")
    a["services"]["x"]["destinos"].append(1)
    assert b["services"]["x"]["destinos"] == [] == C.leer_mapa("services: {x: {destinos: []}}")["services"]["x"]["destinos"]
    assert C.leer_mapa("") == {}


def test_comparar_en_el_motor_usa_lo_que_la_boveda_guarda_ahora(tmp_path, monkeypatch):
    """Tras rotar y aplicar, la máquina tiene el valor de la bóveda: no «cambió»."""
    from types import SimpleNamespace
    from boveda.motor import adopcion as A
    monkeypatch.setattr(A._huellas, "cargar_pimienta", lambda: PIM)
    monkeypatch.setattr(A, "_mapa", lambda: {"services": {"tok": {"origen": {"huella": _h("al-importar")}}}})
    monkeypatch.setattr(A, "_capturas_del_mapa", lambda mapa: [["tok", "201", "env_key", ENV, "TOK", "services"]])
    vault = SimpleNamespace(util=True, problemas=[], secretos={"TOK": {"huella": _h("rotado")}})
    monkeypatch.setattr(A._huellas, "cargar_huellas", lambda **k: vault)

    def estado(valor):
        monkeypatch.setattr(A, "capturar_una", lambda c: ("tok", valor, None, None))
        s = A.comparar_ct("201")["secretos"][0]
        return s["estado"], s["huella_nueva"]
    assert estado("rotado") == ("igual", "") and estado("al-importar") == ("sin_aplicar", "")
    assert estado("a-mano") == ("distinta", _h("a-mano"))
    vault.problemas = ["huellas.json es de otra versión de services"]
    assert estado("al-importar") == ("igual", ""), "con unas huellas viejas, como antes: la de la importación"
    assert json.dumps(A.comparar_ct("201"))
