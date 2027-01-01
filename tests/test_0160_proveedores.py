"""0.16.0: «Proveedores»: de quién es cada clave y qué servicios la usan."""
import html as H
import re

import pytest
import yaml

from boveda import app as A
from boveda import mapa_texto as MT
from boveda import proveedores as P
from boveda import roles as RO
from boveda.motor import registro as REG

MAPA = """# comentario que se conserva
services:
  # la llave maestra
  litellm_master:
    rotacion: interna
    prueba_funcional: {tipo: http, url: 'http://192.0.2.18:4000/v1/models', espera: 200}
    destinos:
    - {ct: 201, servicio: litellm, var: LITELLM_MASTER_KEY}
    - {ct: 202, servicio: tienda, var: LITELLM_API_KEY}
    - {ct: 202, servicio: tienda, var: OTRA_VEZ_LA_MISMA}
    - {ct: 203, servicio: notas, var: LLM_API_KEY}
  notas_informes_litellm:
    rotacion: externa
    destinos:
    - {ct: 203, servicio: notas, var: INFORMES_CLAVE}
  editor_key:
    rotacion: interna
    prueba_funcional: {tipo: http, url: 'http://192.0.2.18:4000/v1/models'}
    destinos: []
  modelos_token:
    rotacion: externa
    panel: 'https://openrouter.ai/keys · borra la vieja'
    destinos:
    - {ct: 201, servicio: litellm, var: OPENROUTER_API_KEY}
  avisos_bot:
    rotacion: externa
    panel: '@BotFather'
    prueba_funcional: {tipo: http, url: 'https://api.telegram.org/bot{}/getMe'}
    destinos:
    - {ct: 204, formato: fichero, fichero: /etc/avisos/token}
  pagos_clave:
    rotacion: externa
    panel: https://panel.pagos.co.uk/claves
    destinos:
    - {ct: 202, servicio: tienda, var: PAGOS_KEY}
  tienda_clave:
    rotacion: interna
    destinos:
    - {ct: 202, servicio: tienda, var: SECRET_KEY}
  tienda_pruebas_cron:
    rotacion: externa
    destinos:
    - {ct: 202, servicio: tienda-pruebas, var: CRON}
  mi_correo_token:
    rotacion: externa
    destinos:
    - {ct: 202, servicio: tienda, var: MAIL_TOKEN}
  notas_web_admin:
    rotacion: externa
    panel: https://notas.internal/perfil
    destinos: []
  pg_openai:
    rotacion: postgres
    rol: x
    destinos:
    - {ct: 202, servicio: tienda, var: DB}
  cloudflare_cuenta:
    rotacion: externa
    es_secreto: false
    destinos:
    - {ct: 202, servicio: tienda, var: CF_ACCOUNT}
  raro_uno:
    rotacion: externa
    destinos:
    - {ct: 202, servicio: tienda, var: RARO}
infrastructure: {}
despliegues:
  litellm: {ct: 201, env: /opt/litellm/.env}
  tienda: {ct: 202, env: /opt/tienda/.env}
  tienda-pruebas: {ct: 202, env: /opt/pruebas/.env}
  notas: {ct: 203, env: /opt/notas/.env}
  mi-correo: {ct: 203, env: /opt/correo/.env}
"""


def fichas(texto=MAPA) -> tuple:
    m = yaml.safe_load(texto)
    return [A.ficha(n, "services", e, {}) for n, e in m["services"].items()], A.despliegues(m)


def cada(texto=MAPA) -> dict:
    return {k: v and (v["nombre"], v["como"]) for k, v in P.deducir(*fichas(texto)).items()}


def claves(texto=MAPA) -> dict:
    return {c["secreto"]: c for t in P.construir(*fichas(texto))["temas"] for p in t["proveedores"] for c in p["claves"]}


# ── 1. De quién es ───────────────────────────────────────────────────────────
def test_de_donde_sale_el_proveedor():
    d = cada()
    assert d["modelos_token"] == ("OpenRouter", "direccion") and d["avisos_bot"] == ("Telegram", "direccion")
    assert d["litellm_master"] == ("LiteLLM", "nombre") and d["notas_informes_litellm"] == ("LiteLLM", "nombre")
    assert d["editor_key"] == ("LiteLLM", "otra")                       # se prueba donde la maestra
    assert d["mi_correo_token"] == ("mi-correo", "nombre")              # un servicio de aquí
    assert d["pagos_clave"] == ("pagos.co.uk", "direccion")


def test_lo_que_no_es_de_un_proveedor_no_sale():
    d = cada()
    for n in ("tienda_clave", "tienda_pruebas_cron", "pg_openai", "cloudflare_cuenta", "raro_uno", "notas_web_admin"):
        assert n not in claves(), n
    assert d["tienda_clave"] is None and d["pg_openai"] is None and d["cloudflare_cuenta"] is None
    # de fuera y sin saber de quién: se dice, no se calla. Lo que la bóveda genera no es de fuera.
    assert P.construir(*fichas())["sin"] == ["raro_uno", "tienda_pruebas_cron"]


@pytest.mark.parametrize("url,esperado", [
    ("https://api.openai.com.malo.example/v1", "malo.example"), ("https://noopenai.com/x", "noopenai.com"),
    ("https://api.openai.com/v1", "OpenAI"), ("http://10.0.0.9/x", None), ("http://[fd00::9]:80/x", None),
    ("https://api.openai.com@malo.example/v1", "malo.example"), ("https://yo:x@api.openai.com:443/v1", "OpenAI"),
    ("mira https://API.OpenAI.com, y ya", "OpenAI"), ("https://api.telegram.org/bot{}/getMe", "Telegram"),
    ("https://caja.internal:8006/x", "caja"), ("http://caja:80/", "caja"), ("https://[roto/x", None), ("no hay dirección", None)])
def test_la_direccion_se_mira_entera(url, esperado):
    s = [A.ficha("algo_x", "services", {"rotacion": "externa", "panel": url,
                                        "destinos": [{"ct": 202, "servicio": "tienda", "var": "X"}]}, {})]
    r = P.deducir(s, ["tienda"])["algo_x"]
    assert (r and r["nombre"]) == esperado


def test_la_ficha_manda():
    con = lambda v: cada(MAPA.replace("  raro_uno:\n", f"  raro_uno:\n    proveedor: {v}\n"))["raro_uno"]       # noqa: E731
    assert con("litellm") == ("LiteLLM", "ficha") and con("open router") == ("OpenRouter", "ficha")
    assert con("Mi Correo") == ("mi-correo", "ficha") and con("Banco Ñu") == ("Banco Ñu", "ficha")
    assert con("Ninguno") is None
    fuera = MAPA.replace("  modelos_token:\n", "  modelos_token:\n    proveedor: ninguno\n")
    assert "modelos_token" not in claves(fuera) and "modelos_token" not in P.construir(*fichas(fuera))["sin"]


# ── 2. Quién la usa ──────────────────────────────────────────────────────────
def test_quien_la_usa_y_si_la_comparten():
    c = claves()
    assert [x["svc"] for x in c["litellm_master"]["usan"]] == ["tienda", "notas"]          # una vez cada uno, y sin LiteLLM
    assert c["litellm_master"]["compartida"] and c["litellm_master"]["propia"]
    assert not c["notas_informes_litellm"]["compartida"] and not c["notas_informes_litellm"]["propia"]
    assert c["editor_key"]["usan"] == [] and c["avisos_bot"]["usan"] == [{"svc": "", "ct": "204"}]
    r = P.construir(*fichas())
    assert r["compartidas"] == 1 and r["n_claves"] == 7 and r["n_proveedores"] == 5
    assert [t["titulo"] for t in r["temas"]] == ["Modelos de IA", "Otros proveedores", "Servicios propios"]
    por = {s["svc"]: [c["secreto"] for c in s["claves"]] for s in r["servicios"]}
    assert list(por) == ["litellm", "notas", "tienda", ""]                 # lo que no es de un servicio, al final
    assert por["notas"] == ["litellm_master", "notas_informes_litellm"] and por["litellm"] == ["modelos_token"]


def test_la_que_da_un_proveedor_no_es_su_clave_propia():
    """La que emite el propio servicio y también usa él no es la de administrarlo."""
    externa = MAPA.replace("  litellm_master:\n    rotacion: interna", "  litellm_master:\n    rotacion: externa")
    assert not claves(externa)["litellm_master"]["propia"]


# ── 3. La página ─────────────────────────────────────────────────────────────
def _plano(html):
    return re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", html.split("<main")[1].split("</main>")[0])))


def test_la_lista_por_proveedor(nav, doble):
    """0.18.0: ya no es otra página: es la lista de Secretos agrupada por quien da cada clave."""
    doble.texto_mapa = MAPA
    r = nav.get("/proveedores")
    assert r.status_code == 302 and r.headers["Location"].endswith("/secretos?por=proveedor")
    assert nav.get("/proveedores?vista=servicio").headers["Location"].endswith("/secretos")
    t = nav.get("/secretos?por=proveedor").get_data(as_text=True)
    plano = _plano(t)
    assert "litellm_master La usan: tienda, notas es la clave propia de LiteLLM la comparten 2" in plano
    assert "editor_key Ningún servicio de la bóveda la usa" in plano and "Sin proveedor conocido 2" in plano
    assert re.findall(r'class="tema" data-tema="[^"]+">([^<]+)<', t) == ["Modelos de IA", "Otros proveedores", "Servicios propios", "Por apuntar"]
    assert 'href="/programas/litellm">Abrir el servicio' in t


def test_sin_claves_lo_dice(nav, doble):
    doble.texto_mapa = "services: {}\ninfrastructure: {}\ndespliegues: {}\n"
    assert "Ninguna clave de un proveedor todavía" in nav.get("/secretos?por=proveedor").get_data(as_text=True)
    assert "Todavía no hay ninguno" in nav.get("/secretos").get_data(as_text=True)


# ── 4. Cambiarlo desde la ficha ──────────────────────────────────────────────
def test_poner_y_quitar_el_proveedor(abierto, doble):
    doble.texto_mapa = MAPA
    assert "(lo deduce la bóveda por su nombre)" in abierto.get("/secretos/litellm_master?ver=datos").get_data(as_text=True)
    r = abierto.post("/secretos/raro_uno/proveedor", {"proveedor": "  Banco Ñu "})
    assert r.status_code == 302 and "# la llave maestra" in doble.texto_mapa
    assert yaml.safe_load(doble.texto_mapa)["services"]["raro_uno"]["proveedor"] == "Banco Ñu"
    ficha = abierto.get("/secretos/raro_uno?ver=datos").get_data(as_text=True)
    assert "Banco Ñu" in ficha and "(lo deduce la bóveda" not in ficha
    assert 'value="Banco Ñu"' in abierto.get("/secretos/raro_uno/datos").get_data(as_text=True)
    abierto.post("/secretos/raro_uno/proveedor", {"proveedor": ""})
    assert doble.texto_mapa == MAPA


@pytest.mark.parametrize("malo", ["x" * 61, "uno\ndos", "<b>", "a: b", "-x"])
def test_un_nombre_que_no_vale_no_se_escribe(abierto, doble, malo):
    doble.texto_mapa = MAPA
    assert abierto.post("/secretos/raro_uno/proveedor", {"proveedor": malo}).status_code == 400
    assert doble.texto_mapa == MAPA


def test_si_no_cambia_no_se_escribe(abierto, doble, monkeypatch):
    doble.texto_mapa = MAPA
    monkeypatch.setattr(doble, "editar_mapa", lambda f: pytest.fail("ha escrito"))
    assert abierto.post("/secretos/raro_uno/proveedor", {"proveedor": " "}).status_code == 302


def test_cerrada_no_se_cambia(nav, doble):
    doble.texto_mapa = MAPA
    assert "Cambiar el proveedor" not in nav.get("/secretos/raro_uno").get_data(as_text=True)
    assert nav.post("/secretos/raro_uno/proveedor", {"proveedor": "X"}).status_code != 200 and doble.texto_mapa == MAPA


def test_quien_solo_propone_no_la_abre():
    """El papel se mira en un solo sitio (roles.py); test_0130_roles recorre todas las rutas."""
    assert RO.TABLA["proveedores_web.pagina"] == RO.TABLA["proveedores_web.poner"] == RO.APROBAR


def test_el_alta_lo_guarda(abierto, doble):
    assert '<option value="OpenRouter">' in abierto.get("/secretos/nuevo").get_data(as_text=True)
    datos = {"nombre": "clave_nueva", "seccion": "services", "modo": "externa", "proveedor": "Mistral", "origen": "pegar",
             "valor": "abc-123-def-456"}
    r = abierto.post("/secretos/nuevo", datos)
    assert r.status_code == 200, r.get_data(as_text=True)[-600:]
    assert yaml.safe_load(doble.texto_mapa)["services"]["clave_nueva"]["proveedor"] == "Mistral"


# ── 5. El registro ───────────────────────────────────────────────────────────
def test_el_registro_lo_admite_solo_como_texto():
    m = yaml.safe_load(MAPA)
    m["services"]["raro_uno"]["proveedor"] = "X"
    assert not [p for p in REG.validar(m) if "proveedor" in p]
    m["services"]["raro_uno"]["proveedor"] = ["X"]
    assert [p for p in REG.validar(m) if "`proveedor` tiene que ser texto" in p]


def test_quitar_campo_solo_quita_ese():
    con = MT.marcar_campo(MAPA, "raro_uno", "proveedor", "X")
    assert MT.quitar_campo(con, "raro_uno", "proveedor") == MAPA == MT.quitar_campo(MAPA, "raro_uno", "proveedor")
    otro = MT.marcar_campo(con, "tienda_clave", "proveedor", "Y")
    assert yaml.safe_load(MT.quitar_campo(otro, "raro_uno", "proveedor"))["services"]["tienda_clave"]["proveedor"] == "Y"
    with pytest.raises(MT.EdicionImposible):
        MT.quitar_campo(MAPA, "no_esta", "proveedor")
