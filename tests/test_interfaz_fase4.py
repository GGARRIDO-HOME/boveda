"""0.5.1: lo que se toma del Baúl de Claves (plan § 11). I1 buscar en todo, I2 accesos rápidos con contador, I3
«Copiar» en Revelar, I4 una lista que se lee sin abrir cada ficha, I5 el nombre propuesto sin el prefijo repetido."""
import datetime
import pathlib
import re

import pytest
import yaml

from boveda import app as A
from boveda import nodos_conexion as NC

STATIC = pathlib.Path(A.__file__).with_name("static")

MAPA = """services:
  api_token:
    rotacion: externa
    panel: https://proveedor.invalid/tokens
    rotado: 2026-10-01
    nota: La contraseña del panel de pagos
    destinos:
    - ct: 201
      servicio: tienda
      var: API_TOKEN
  tienda_db:
    rotacion: interna
    rotado: 2024-03-02
    destinos:
    - ct: 201
      servicio: tienda
      var: DB_PASSWORD
  libre_jwt:
    rotacion: interna
    destinos: []
infrastructure:
  cert_key:
    rotacion: no_rotar
    destinos: []
despliegues:
  tienda:
    ct: 201
    env: /opt/tienda/.env
"""


@pytest.fixture
def hoy(reloj):
    """El 26 nov 2026, antes de entrar (cambiar el reloj después caducaría la sesión)."""
    reloj.t = datetime.datetime(2026, 11, 26, 12, tzinfo=datetime.timezone.utc).timestamp()


@pytest.fixture
def lista(hoy, abierto, doble, estado):
    doble.texto_mapa = MAPA
    doble.vault["services"].pop("TIENDA_DB", None)                 # tienda_db: «falta en la bóveda»
    NC.guardar_inventario(estado, "nodo5", [{"id": "201", "tipo": "ct", "nombre": "webshop", "estado": "running",
                                          "permitido": True}], "2026-11-26T10:00:00+00:00")
    return abierto


def nombres(html: str) -> list:
    return re.findall(r'<tr data-buscar="[^"]*"><td>(?:<span class="punto p-[a-z]+" aria-hidden="true"></span> )?<a href="/secretos/([a-z0-9_]+)"', html)


# ── I1 ────────────────────────────────────────────────────────────────────────
def test_plano_y_casa_sin_mayusculas_ni_tildes():
    assert A.plano("Contraseña ÁRBOL") == "contrasena arbol"
    assert A.casa_busqueda("CONTRASENA pagos", "la contrasena del panel de pagos")
    assert not A.casa_busqueda("pagos nada", "la contrasena del panel de pagos")
    assert A.casa_busqueda("", "lo que sea")


@pytest.mark.parametrize("q, esperado", [
    ("tienda", ["api_token", "tienda_db"]),             # programa
    ("201", ["api_token", "tienda_db"]),                # máquina por número
    ("WEBSHOP", ["api_token", "tienda_db"]),            # máquina por el nombre del inventario
    ("contrasena", ["api_token"]),                      # nota, sin tilde
    ("proveedor.invalid", ["api_token"]),               # panel
    ("db_password", ["tienda_db"]),                     # variable
    ("cert", ["cert_key"]),                             # nombre
    ("tienda pagos", ["api_token"]),                    # todas las palabras
])
def test_buscar_mira_programa_maquina_nota_y_panel(lista, q, esperado):
    assert nombres(lista.get(f"/secretos?por=lista&q={q}").get_data(as_text=True)) == esperado


def test_buscar_nunca_mira_los_valores(lista, doble):
    valor = doble.vault["services"]["API_TOKEN"]
    html = lista.get("/secretos?por=lista").get_data(as_text=True)
    assert valor not in html and nombres(lista.get(f"/secretos?por=lista&q={valor}").get_data(as_text=True)) == []


def test_el_buscador_lleva_el_filtro_en_vivo_y_la_tecla():
    js = (STATIC / "confirmar.js").read_text()
    assert 'querySelector("input[data-filtra]")' in js and 'if (!e.altKey || e.ctrlKey || e.metaKey) { return; }' in js and 'e.code !== "KeyB"' in js
    assert "tr[hidden] { display: none !important; }" in (STATIC / "estilo.css").read_text()


# ── I2 ────────────────────────────────────────────────────────────────────────
def test_el_tipo_es_un_desplegable_con_contador(lista):
    """0.8.14 (I2): las categorías de los accesos rápidos pasan al desplegable «Tipo»; encima, las pestañas de estado."""
    html = lista.get("/secretos?por=lista").get_data(as_text=True)
    tipo = html.split('<select name="tipo">', 1)[1].split("</select>", 1)[0]
    for texto, n in [("De servicios", 3), ("De infraestructura", 1), ("Falta en la bóveda", 1),
                     ("Sin destinos", 2), ("Sin cambiar hace más de un año", 2)]:
        assert f">{texto} ({n})</option>" in tipo, texto
    assert 'class="rapidos"' not in html and '<nav class="pestanas" aria-label="Filtrar por estado">' in html
    assert re.search(r'>Todos <span class="cuenta">4</span>', html)


@pytest.mark.parametrize("args, esperado", [
    ("estado=falta", ["tienda_db"]),
    ("estado=sin_destinos", ["cert_key", "libre_jwt"]),
    ("estado=viejo", ["libre_jwt", "tienda_db"]),       # sin fecha o de hace más de 365 días; cert_key es no_rotar
    ("seccion=infrastructure", ["cert_key"]),
    ("estado=raro", ["api_token", "cert_key", "libre_jwt", "tienda_db"]),
    ("seccion=services&estado=falta", ["api_token", "libre_jwt", "tienda_db"]),   # uno u otro: manda la sección
])
def test_filtro_estado(lista, args, esperado):
    assert nombres(lista.get(f"/secretos?por=lista&{args}").get_data(as_text=True)) == esperado


def test_el_tipo_y_las_pestanas_siguen_a_la_busqueda(lista):
    html = lista.get("/secretos?por=lista&tipo=falta&q=tienda").get_data(as_text=True)
    assert '<option value="falta" selected>' in html and nombres(html) == ["tienda_db"]
    assert re.search(r'<option value="services"\s*>De servicios \(2\)</option>', html)   # cuenta lo buscado, no todo
    assert re.search(r'>Todos <span class="cuenta">1</span>', html)            # las pestañas cuentan lo del tipo
    hay_que = re.search(r'href="([^"]+)"[^>]*><span class="punto p-grave"', html).group(1)
    assert "q=tienda" in hay_que and "tipo=falta" in hay_que and "nivel=grave" in hay_que


def test_las_pestanas_de_estado_de_secretos(lista):
    """Hay que actuar: falta en el vault; por revisar: sin destinos o viejo; al día, lo demás."""
    assert nombres(lista.get("/secretos?por=lista&nivel=grave").get_data(as_text=True)) == ["tienda_db"]
    assert nombres(lista.get("/secretos?por=lista&nivel=leve").get_data(as_text=True)) == ["cert_key", "libre_jwt"]
    assert nombres(lista.get("/secretos?por=lista&nivel=ok").get_data(as_text=True)) == ["api_token"]


def test_viejo_cuenta_sin_fecha_y_mas_de_un_anio():
    hoy = datetime.date(2026, 11, 26)
    assert A.es_viejo({"rotado": ""}, hoy) and A.es_viejo({"rotado": "2025-11-25"}, hoy)
    assert not A.es_viejo({"rotado": "2025-11-27"}, hoy) and not A.es_viejo({"rotado": "2026-11-26"}, hoy)
    assert A.es_viejo({"rotado": "no es fecha"}, hoy)
    assert not A.es_viejo({"rotado": "", "modo": "no_rotar"}, hoy)     # no se cambia nunca: a propósito


# ── I4 ────────────────────────────────────────────────────────────────────────
def test_la_lista_se_lee_sin_abrir_cada_ficha(lista):
    html = lista.get("/secretos?por=lista").get_data(as_text=True)
    assert "<td>La genera la bóveda</td>" in html and "<td>Viene de fuera, la pego yo</td>" in html
    assert "<td>interna</td>" not in html and "<td>externa</td>" not in html
    assert '<span class="nota-fila">La contraseña del panel de pagos</span>' in html
    assert '<time datetime="2026-10-01">1 oct 2026</time>' in html
    assert re.search(r'<time datetime="2024-03-02">2 mar 2024</time> <span class="etiqueta ojo">hace más de un año', html)
    assert '<span class="suave">sin fecha</span>' in html


@pytest.mark.parametrize("orden, esperado", [
    ("nombre", ["api_token", "cert_key", "libre_jwt", "tienda_db"]),
    ("cambio", ["cert_key", "libre_jwt", "tienda_db", "api_token"]),     # sin fecha primero, después la más vieja
    ("vault", ["tienda_db", "api_token", "cert_key", "libre_jwt"]),      # primero lo que falta
    ("raro", ["api_token", "cert_key", "libre_jwt", "tienda_db"]),
])
def test_ordenar_la_tabla(lista, orden, esperado):
    html = lista.get(f"/secretos?por=lista&orden={orden}").get_data(as_text=True)
    assert nombres(html) == esperado
    if orden in ("cambio", "vault"):
        assert html.count('aria-sort="ascending"') == 1 and f'name="orden" value="{orden}"' in html


def test_tabla_de_secretos_vacia_sigue_teniendo_su_fila(lista):
    html = lista.get("/secretos?por=lista&q=zzzz-nada").get_data(as_text=True)
    assert "Nada con esos filtros." in html and 'id="sin-resultados"' not in html


# ── I5 ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("svc, variables, existentes, esperado", [
    ("prueba", ["PRUEBA_TOKEN"], (), {"PRUEBA_TOKEN": "prueba_token"}),
    ("prueba", ["TOKEN"], (), {"TOKEN": "prueba_token"}),
    ("prueba", ["TOKEN", "PRUEBA_TOKEN"], (), {"TOKEN": "prueba_token", "PRUEBA_TOKEN": "prueba_prueba_token"}),
    ("prueba", ["PRUEBA_TOKEN"], ("prueba_token",), {"PRUEBA_TOKEN": "prueba_prueba_token"}),
    ("prueba", ["PRUEBA"], (), {"PRUEBA": "prueba_prueba"}),
    ("prueba", ["PRUEBAS_X"], (), {"PRUEBAS_X": "prueba_pruebas_x"}),
    ("mi-app", ["MI_APP_KEY"], (), {"MI_APP_KEY": "mi_app_key"}),
    ("tienda", ["SMTP_PASS"], (), {"SMTP_PASS": "tienda_smtp_pass"}),
])
def test_nombres_propuestos(svc, variables, existentes, esperado):
    assert A.nombres_propuestos(svc, variables, existentes) == esperado


def test_asignar_sin_nombre_no_repite_el_programa(abierto, doble):
    r = abierto.post("/programas/tienda/asignar", {"var": "TIENDA_SMTP", "secreto": "__nuevo__", "nuevo_nombre": "",
                                                   "modo": "interna", "origen": "generado", "longitud": "32",
                                                   "alfabeto": "alnum"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert "tienda_smtp" in yaml.safe_load(doble.texto_mapa)["services"]
    assert "TIENDA_SMTP=${SECRET:tienda_smtp}" in doble.plantillas["tienda"]


def test_nuevo_programa_no_repite_el_programa_y_con_choque_se_queda_el_largo(abierto, doble):
    r = abierto.post("/programas/nuevo", {"servicio": "prueba", "ct": "230", "ruta": "/opt/prueba/.env",
                                          "reinicio": "compose",
                                          "v0_var": "PRUEBA_TOKEN", "v0_origen": "generado",
                                          "v1_var": "TOKEN", "v1_origen": "generado",
                                          "v2_var": "PRUEBA_CLAVE", "v2_origen": "generado"})
    assert r.status_code == 200, r.get_data(as_text=True)
    servicios = yaml.safe_load(doble.texto_mapa)["services"]
    assert {"prueba_token", "prueba_prueba_token", "prueba_clave"} <= set(servicios)
    assert servicios["prueba_token"]["destinos"][0]["var"] == "TOKEN"
    assert servicios["prueba_prueba_token"]["destinos"][0]["var"] == "PRUEBA_TOKEN"


def test_los_textos_explican_el_nombre_propuesto(abierto):
    assert "si ya empieza así, no se repite" in abierto.get("/programas/tienda/variables").get_data(as_text=True)
    assert "<code>tienda_log_level</code>" in abierto.get("/programas/tienda/variables/LOG_LEVEL").get_data(as_text=True)


# ── I3 ────────────────────────────────────────────────────────────────────────
def test_revelar_con_copiar_y_sin_el_valor_en_atributos(abierto, doble):
    from tests.conftest import FRASE, csrf_de
    valor = doble.vault["services"]["API_TOKEN"]
    token = csrf_de(abierto, "/secretos/api_token/revelar")
    r = abierto.post("/secretos/api_token/revelar", {"frase": FRASE, "_csrf": token})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "no-store" in r.headers.get("Cache-Control", "")
    assert html.count(valor) == 1
    assert f'<div class="revelado" id="valor-revelado" data-quitar="30" tabindex="0" aria-label="Valor">{valor}</div>' in html
    assert "<title>Valor de api_token" in html
    assert html.index('id="copiar-estado" role="status"') > html.index("</div>", html.index('id="copiar-caja"'))
    assert '<div class="copiar-caja" id="copiar-caja" hidden>' in html          # sin JS, sin botón
    assert "Win+V" in html and "autodestru" not in html.lower()
    assert "<script>" not in html and "onclick" not in html
    assert 'href="/secretos/api_token/revelar"' in html                         # «vuelve a Revelar»


def test_copiar_quita_el_valor_de_la_pagina_y_vacia_el_portapapeles():
    js = (STATIC / "confirmar.js").read_text()
    seccion = js.split("// 7. 0.5.1 (I3)")[1]
    assert "navigator.clipboard.writeText(caja.textContent)" in seccion
    assert "caja.remove();" in seccion and 'navigator.clipboard.writeText("")' in seccion
    assert "window.isSecureContext" in seccion


def test_el_nombre_corto_no_pisa_una_clave_huerfana_del_vault(abierto, doble):
    """Revisión de seguridad L3: `TIENDA_SMTP` en el vault sin entrada en el mapa; el corto la pisaría."""
    doble.vault["services"]["TIENDA_SMTP"] = "huerfana-de-prueba-789"
    r = abierto.post("/programas/tienda/asignar", {"var": "TIENDA_SMTP", "secreto": "__nuevo__", "nuevo_nombre": "",
                                                   "modo": "interna", "origen": "generado", "longitud": "32",
                                                   "alfabeto": "alnum"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert "tienda_tienda_smtp" in yaml.safe_load(doble.texto_mapa)["services"]
    assert doble.vault["services"]["TIENDA_SMTP"] == "huerfana-de-prueba-789"


def test_cada_fila_del_acceso_viejo_dice_por_que(lista, doble):
    doble.texto_mapa = doble.texto_mapa.replace("    rotacion: interna\n    destinos: []",
                                                "    rotacion: interna\n    rotado: 27/08/2026\n    destinos: []")
    html = lista.get("/secretos?por=lista&estado=viejo").get_data(as_text=True)
    assert '27/08/2026 <span class="etiqueta ojo">fecha no válida</span>' in html
    assert html.count('class="etiqueta ojo"') == 2                        # libre_jwt y tienda_db, cada una con su motivo


def test_el_nombre_largo_tampoco_pisa_una_clave_huerfana(abierto, doble):
    """Segunda revisión de seguridad M1: el largo (o uno escrito a mano) que ya está en el vault sin mapa."""
    doble.vault["services"]["TIENDA_SMTP_PASS"] = "huerfana-de-prueba-789"
    for nombre in ("", "tienda_smtp_pass"):
        r = abierto.post("/programas/tienda/asignar", {"var": "SMTP_PASS", "secreto": "__nuevo__",
                                                       "nuevo_nombre": nombre, "modo": "interna",
                                                       "origen": "generado", "longitud": "32", "alfabeto": "alnum"})
        assert r.status_code == 400 and "ya está en el vault sin estar en el mapa" in r.get_data(as_text=True)
    assert doble.vault["services"]["TIENDA_SMTP_PASS"] == "huerfana-de-prueba-789"
    doble.vault["services"]["TRES_TOK"] = "y" * 20
    r = abierto.post("/programas/nuevo", {"servicio": "tres", "ct": "232", "ruta": "/opt/tres/.env",
                                          "reinicio": "compose", "v0_var": "TOK", "v0_origen": "generado"})
    assert r.status_code == 400 and "ya está en el vault sin estar en el mapa" in r.get_data(as_text=True)
    assert "tres" not in doble.plantillas


def test_dos_filas_con_el_mismo_nombre_se_rechazan_antes_de_escribir(abierto, doble):
    doble.texto_mapa = doble.texto_mapa.replace("services:\n", "services:\n  prueba_x:\n    rotacion: interna\n    destinos: []\n", 1)
    r = abierto.post("/programas/nuevo", {"servicio": "prueba", "ct": "230", "ruta": "/opt/prueba/.env",
                                          "reinicio": "compose", "v0_var": "PRUEBA_X", "v0_origen": "generado",
                                          "v1_var": "PRUEBA_PRUEBA_X", "v1_origen": "generado"})
    assert r.status_code == 400 and "mismo nombre de secreto" in r.get_data(as_text=True)
    assert "prueba" not in doble.plantillas


def test_el_acceso_rapido_activo_se_pinta_y_el_js_de_revelar_cumple():
    css = (STATIC / "estilo.css").read_text()
    assert ".rapidos a[aria-current] { background" in css and '[aria-current="page"]' not in css.split("0.5.1")[1]
    js = (STATIC / "confirmar.js").read_text().split("// 7. 0.5.1 (I3)")[1]
    assert "sel.containsNode(caja, true)" in js and 'porId("mas-tiempo")' in js and "e.persisted" in js
    assert 'decir("El valor ya no se enseña.");' in js
