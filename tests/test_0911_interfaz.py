"""0.9.11: lo que salió al repasar la bóveda de verdad tras la 0.9.10.

- Un secreto que el vault guarda partido (pdm_tokens → pdm_tokens__n5, …) salía «falta en el vault» y contaba como
  «actuar» en el Resumen.
- Dos destinos de nextcloud apuntaban a un config.php sin `formato: php`: la página del servicio no los enseñaba, así
  que no había «Editar» para corregirlos.
- La página «Secretos que cambiaron en la máquina» no tenía cómo volver.
- El informe técnico estaba escondido en una frase de Ayuda, y el glosario no ayudaba a hacer nada: ahora Ayuda abre
  con el informe y los tutoriales por pestaña, y las explicaciones de cada «i» van plegadas al final.
"""
import re

import yaml

from boveda import ayudas as AY
from tests.test_web_flujos import _pendiente

PARTIDO = "  pdm_tokens:\n    rotacion: externa\n    destinos: []\n"
SIN_FORMATO = ("    - ct: 201\n      servicio: tienda\n      var: secret\n"
               "      fichero: /var/www/html/config/config.php\n")


def _partido(doble):
    doble.texto_mapa = doble.texto_mapa.replace("infrastructure:\n", "infrastructure:\n" + PARTIDO, 1)
    doble.vault["infrastructure"].update({"pdm_tokens__n5": "a", "pdm_tokens__ser6": "b"})


def test_un_secreto_partido_esta_en_el_vault(abierto, doble):
    _partido(doble)
    ficha = abierto.get("/secretos/pdm_tokens?ver=datos").get_data(as_text=True)
    assert re.search(r"Guardado en la bóveda.*?<dd>sí</dd>", ficha, re.S), ficha
    lista = abierto.get("/secretos?por=lista").get_data(as_text=True)
    fila = re.search(r"pdm_tokens</a>.*?</tr>", lista, re.S).group(0)
    assert "falta" not in fila
    # y no cuenta como «actuar»: el único sin vault del doble sigue siendo ninguno
    inicio = abierto.get("/").get_data(as_text=True)
    assert "actuar" not in re.search(r"Secretos.*?</a>", inicio, re.S).group(0)


def test_un_prefijo_no_basta(abierto, doble):
    """pdm_tokensX__n5 no es una subclave de pdm_tokens."""
    doble.texto_mapa = doble.texto_mapa.replace("infrastructure:\n", "infrastructure:\n" + PARTIDO, 1)
    doble.vault["infrastructure"]["pdm_tokensx__n5"] = "a"
    ficha = abierto.get("/secretos/pdm_tokens?ver=datos").get_data(as_text=True)
    assert re.search(r"Guardado en la bóveda.*?<dd>no</dd>", ficha, re.S)


def test_retirar_uno_partido_no_borra_del_vault(abierto, doble):
    _partido(doble)
    html = abierto.post("/secretos/pdm_tokens/retirar/ensayo").get_data(as_text=True)
    assert "esas se quitan desde la consola" in html
    r = abierto.post("/secretos/pdm_tokens/retirar/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert "pdm_tokens" not in (yaml.safe_load(doble.texto_mapa)["infrastructure"] or {})
    assert not any(x[0] == "quitar_del_vault" for x in doble.llamadas)
    assert {"pdm_tokens__n5", "pdm_tokens__ser6"} <= set(doble.vault["infrastructure"])


def _sin_formato(doble):
    doble.texto_mapa = doble.texto_mapa.replace(
        "      var: API_TOKEN\n", "      var: API_TOKEN\n" + SIN_FORMATO, 1)


def test_un_destino_sin_formato_sale_y_se_puede_editar(abierto, doble):
    _sin_formato(doble)
    ficha = abierto.get("/programas/tienda?ver=ficheros").get_data(as_text=True)
    otros = ficha[ficha.index('id="otros-destinos"'):]
    assert "/var/www/html/config/config.php" in otros and "sin formato" in otros
    assert "/programas/tienda/destinos/api_token/1" in otros
    form = abierto.get("/programas/tienda/destinos/api_token/1").get_data(as_text=True)
    assert 'id="sin-formato"' in form and '<option value="" selected disabled>' in form
    html = abierto.post("/programas/tienda/destinos/ensayo", {
        "accion": "editar", "secreto": "api_token", "indice": "1", "formato": "php",
        "fichero": "/var/www/html/config/config.php", "clave": "API_TOKEN",
        "dentro": "nextcloud_app"}).get_data(as_text=True)
    assert "Se puede" in html, html
    assert abierto.post("/programas/tienda/destinos/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    d = yaml.safe_load(doble.texto_mapa)["services"]["api_token"]["destinos"][1]
    assert d["formato"] == "php" and d["dentro"] == "nextcloud_app"


def test_un_env_sin_formato_no_sale_entre_los_otros(abierto, doble):
    doble.texto_mapa = doble.texto_mapa.replace(
        "      var: API_TOKEN\n", "      var: API_TOKEN\n      fichero: /opt/tienda/.env\n", 1)
    ficha = abierto.get("/programas/tienda?ver=ficheros").get_data(as_text=True)
    otros = ficha[ficha.index('id="otros-destinos"'):]
    assert "/opt/tienda/.env" not in otros.split("</section>")[0]


def test_secretos_que_cambiaron_tiene_volver(abierto, doble):
    html = abierto.get("/maquinas/201/cambiados").get_data(as_text=True)
    assert 'id="cambiados-volver"' in html and 'href="/maquinas/201"' in html


def test_ayuda_abre_con_el_informe_y_los_tutoriales(nav):
    html = nav.get("/ayuda").get_data(as_text=True)
    assert html.index('id="informe"') < html.index('id="explicaciones"')
    assert 'href="/salud"' in html and "Ver el informe técnico" in html
    for p in AY.tutoriales():
        assert f'id="tut-{p["pestana"]}"' in html
        for x in p["acciones"]:
            assert f'id="tut-{x["id"]}"' in html
    # las explicaciones de cada «i» siguen ahí (el botón lleva a ellas sin JavaScript), plegadas
    assert re.search(r'<details id="explicaciones">', html)
    assert 'Ayuda</a></nav>' in nav.get("/salud").get_data(as_text=True)


def test_los_tutoriales_cubren_el_menu_y_tienen_forma():
    crudo = yaml.safe_load(AY.TUTORIALES.read_text(encoding="utf-8"))
    assert [p["pestana"] for p in crudo] == ["resumen", "infraestructura", "servicios", "secretos", "claves-ssh",
                                            "actividad", "miembros", "configuracion"]
    ids = [x["id"] for p in crudo for x in p["acciones"]]
    assert len(ids) == len(set(ids)), "ids repetidos"
    assert all(re.fullmatch(r"[a-z0-9-]+", i) for i in ids)
    for p in crudo:
        assert p["que_es"] and p["acciones"], p["pestana"]
        for x in p["acciones"]:
            assert x["titulo"] and len(x["pasos"]) >= 1, x["id"]
    texto = AY.TUTORIALES.read_text(encoding="utf-8")
    assert "<" not in texto, "sin HTML: se escapa igualmente"
    assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", texto), "sin IPs"
