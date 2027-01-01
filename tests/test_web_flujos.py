"""Pantallas y flujos de la web con el doble del motor."""
import re
import urllib.parse

import yaml

import pytest

from conftest import FRASE


def _pendiente(html):
    m = re.search(r'name="pendiente" value="([^"]+)"', html)
    assert m, html
    return m.group(1)


# ── Lectura ───────────────────────────────────────────────────────────────────
def test_lista_de_secretos_con_filtros(nav):
    html = nav.get("/secretos").get_data(as_text=True)
    assert "api_token" in html and "cert_key" in html
    html = nav.get("/secretos?seccion=infrastructure").get_data(as_text=True)
    assert "cert_key" in html and "api_token" not in html
    html = nav.get("/secretos?modo=interna").get_data(as_text=True)
    assert "tienda_db" in html and "api_token" not in html
    html = nav.get("/secretos?programa=tienda&q=api").get_data(as_text=True)
    assert "api_token" in html and "tienda_db" not in html


def test_ficha_de_secreto(nav):
    html = nav.get("/secretos/api_token").get_data(as_text=True)
    assert "API_TOKEN" in html and "sin comparar" in html
    assert "https://ejemplo.invalid/tokens" in nav.get("/secretos/api_token?ver=datos").get_data(as_text=True)
    assert nav.get("/secretos/no_existe").status_code == 404
    assert nav.get("/secretos/MAL").status_code == 404


def test_programas_y_etiqueta_agentes(nav):
    html = nav.get("/programas").get_data(as_text=True)
    assert "tienda" in html and "notas" in html
    assert html.count("visible para los agentes") == 1
    html = nav.get("/programas/notas").get_data(as_text=True)
    assert "visible para los agentes" in html


def test_ficha_de_programa_secreto_o_configuracion(nav):
    html = nav.get("/programas/tienda").get_data(as_text=True)
    assert re.search(r"API_TOKEN.*api_token", html, re.S)
    assert "LOG_LEVEL" not in html and "<code>LOG_LEVEL</code>" in nav.get("/programas/tienda?ver=configuracion").get_data(as_text=True)


def test_verificar_y_estado_en_ficha(nav, doble):
    assert nav.post("/salud/verificar").status_code == 302
    html = nav.get("/secretos/api_token").get_data(as_text=True)
    assert '<span class="ok">igual</span>' in html and "sin comparar" not in html
    assert ("verificar", None) in doble.llamadas


def test_actividad(abierto):
    abierto.post("/secretos/nuevo", {"nombre": "act", "valor": "x" * 20})
    html = abierto.get("/actividad").get_data(as_text=True)
    assert "alta" in html and "desbloqueo" in html


def test_salud_con_fallos_del_motor(nav, doble):
    doble.fallar["coherencia"] = "2 despliegues sin plantilla"
    doble.fallar["huellas_comprobar"] = "huellas.json es de otra versión de services"
    html = nav.get("/salud").get_data(as_text=True)
    assert "2 despliegues sin plantilla" in html and "otra versión" in html


# ── Alta, asignar, entregar ───────────────────────────────────────────────────
def test_asignar_existente_edita_plantilla_y_mapa_conservando_comentarios(abierto, doble):
    r = abierto.post("/programas/notas/asignar", {"var": "NOTAS_DB", "secreto": "tienda_db"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert "NOTAS_DB=${SECRET:tienda_db}" in doble.plantillas["notas"]
    assert doble.plantillas["notas"].startswith("# plantilla de notas\n")
    assert "# Mapa del doble. Este comentario" in doble.texto_mapa and "# comentario de una entrada" in doble.texto_mapa
    destinos = yaml.safe_load(doble.texto_mapa)["services"]["tienda_db"]["destinos"]
    assert {"ct": 202, "servicio": "notas", "var": "NOTAS_DB"} in destinos


def test_asignar_secreto_nuevo(abierto, doble):
    r = abierto.post("/programas/tienda/asignar", {"var": "SMTP_PASS", "secreto": "__nuevo__",
                                                   "nuevo_nombre": "smtp_pass", "modo": "externa",
                                                   "origen": "pegado", "valor": "p4ss \"x\" =$y"})
    assert r.status_code == 200
    assert doble.vault["services"]["SMTP_PASS"] == "p4ss \"x\" =$y"
    m = yaml.safe_load(doble.texto_mapa)
    assert m["services"]["smtp_pass"]["destinos"] == [{"ct": 201, "servicio": "tienda", "var": "SMTP_PASS"}]
    assert "SMTP_PASS=${SECRET:smtp_pass}" in doble.plantillas["tienda"]
    assert "Ver y aplicar</button>" in r.get_data(as_text=True) and 'name="servicio" value="tienda"' in r.get_data(as_text=True)
    assert ("huellas_regenerar",) in doble.llamadas


def test_asignar_no_admite_infrastructure(abierto):
    assert abierto.post("/programas/tienda/asignar", {"var": "X", "secreto": "cert_key"}).status_code == 400


def test_alta_que_falla_en_el_vault_deshace_el_mapa(abierto, doble):
    doble.fallar["poner"] = "No se pudo cifrar"
    antes = doble.texto_mapa
    r = abierto.post("/secretos/nuevo", {"nombre": "fallida", "valor": "x" * 20})
    assert r.status_code == 409
    assert yaml.safe_load(doble.texto_mapa) == yaml.safe_load(antes)


def test_entregar_ensayo_y_confirmacion(abierto, doble):
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    assert "VIEJA_SOLO_CT" in html and "PARCIAL" in html
    r = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html), "quitar_solo_ct": "1"})
    assert r.status_code == 200 and "Hecho" in r.get_data(as_text=True)
    assert ("desplegar-quitando", 201, "VIEJA_SOLO_CT") in doble.llamadas, "lo confirmado se pasa al desplegador"
    assert ("desplegar", 201) in doble.llamadas


def test_entrega_fallida_deja_la_operacion_abierta(abierto, doble):
    doble.fallar["desplegar"] = "UNHEALTHY"
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    r = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html), "quitar_solo_ct": "1"})
    assert "Falló" in r.get_data(as_text=True)
    assert "abierta" in abierto.get("/salud").get_data(as_text=True)


def test_ensayo_de_ct_desconocido(abierto):
    assert abierto.post("/entregar/ensayo", {"ct": "999"}).status_code == 400


def test_deriva_en_salud_tras_ensayo(abierto):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    html = abierto.get("/salud").get_data(as_text=True)
    assert "VIEJA_SOLO_CT" in html


# ── Programa nuevo ────────────────────────────────────────────────────────────
def test_programa_nuevo_solo_toma_los_nombres(abierto, doble):
    ejemplo = "# comentario\nAPI_KEY=sk-ESTO-ES-UN-SECRETO-REAL-123\nexport PUERTO=8080\nmal-nombre=1\nDB_URL=postgres://u:p@h/d\n"
    r = abierto.post("/programas/nuevo", {"servicio": "nuevo-prog", "ct": "230", "ruta": "/opt/nuevo/.env",
                                          "unidad": "nuevo.service", "mundo": "desarrollo", "env_example": ejemplo})
    assert r.status_code == 200 and "Nada ha llegado aún al CT 230" in r.get_data(as_text=True), "0.4.11: al ensayo"
    tpl = doble.plantillas["nuevo-prog"]
    assert "API_KEY=\n" in tpl and "PUERTO=\n" in tpl and "DB_URL=\n" in tpl
    assert "sk-ESTO" not in tpl and "postgres" not in tpl and "8080" not in tpl and "mal-nombre" not in tpl
    m = yaml.safe_load(doble.texto_mapa)
    assert m["despliegues"]["nuevo-prog"] == {"ct": 230, "env": "/opt/nuevo/.env", "unidad": "nuevo.service",
                                              "mundo": "desarrollo"}
    assert "# Mapa del doble" in doble.texto_mapa
    assert "visible para los agentes" in abierto.get("/programas/nuevo-prog").get_data(as_text=True)


def test_programa_nuevo_con_secretos_en_un_solo_formulario(abierto, doble):
    """0.4.11: el programa, sus secretos (generado, pegado y uno que ya existe) y la plantilla, de una vez; después
    el ensayo de la entrega, con «Entregar». El CT no se toca hasta entonces."""
    existente = next(iter(yaml.safe_load(doble.texto_mapa)["services"]))
    doble.sin_env.add(230)
    r = abierto.post("/programas/nuevo", {
        "servicio": "app-uno", "ct": "230", "ruta": "", "reinicio": "ninguno",
        "v0_var": "API_TOKEN", "v0_origen": "generado",
        "v1_var": "CLAVE_PROVEEDOR", "v1_origen": "pegado", "v1_valor": "valor-pegado-de-prueba-123",
        "v2_var": "OTRA", "v2_origen": "existente", "v2_secreto": existente})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Programa app-uno creado con 3 secreto(s)" in html and "Aplicar cambios</button>" in html
    assert "valor-pegado-de-prueba-123" not in html
    m = yaml.safe_load(doble.texto_mapa)
    assert m["despliegues"]["app-uno"] == {"ct": 230, "env": "/opt/app-uno/.env", "reinicio": "ninguno"}
    assert m["services"]["app_uno_api_token"]["rotacion"] == "interna"
    assert m["services"]["app_uno_clave_proveedor"]["rotacion"] == "externa"
    assert {"ct": 230, "servicio": "app-uno", "var": "OTRA"} in m["services"][existente]["destinos"]
    tpl = doble.plantillas["app-uno"]
    assert "API_TOKEN=${SECRET:app_uno_api_token}" in tpl and f"OTRA=${{SECRET:{existente}}}" in tpl
    assert not [x for x in doble.llamadas if x[0] in ("desplegar", "entregar_destino")], "nada llega al CT aún"


@pytest.mark.parametrize("datos,mensaje", [
    ({"v0_var": "A", "v0_origen": "generado", "v1_var": "A", "v1_origen": "generado"}, "dos veces"),
    ({"v0_var": "A", "v0_origen": "existente", "v0_secreto": "no_existe_x"}, "no es un secreto de services"),
    ({"reinicio": "ninguno", "unidad": "algo.service"}, "Sin reinicio"),
])
def test_programa_nuevo_rechaza_lo_que_no_cuadra_sin_crear_nada(abierto, doble, datos, mensaje):
    antes = doble.texto_mapa
    r = abierto.post("/programas/nuevo", {"servicio": "app-dos", "ct": "230", **datos})
    assert r.status_code == 400 and mensaje in r.get_data(as_text=True)
    assert doble.texto_mapa == antes and "app-dos" not in doble.plantillas


def test_programa_nuevo_no_pisa_un_secreto_que_ya_existe(abierto, doble):
    r = abierto.post("/programas/nuevo", {"servicio": "app-tres", "ct": "230", "v0_var": "TOK", "v0_origen": "generado"})
    assert r.status_code == 200, r.get_data(as_text=True)[-600:]
    antes = doble.texto_mapa
    r = abierto.post("/programas/nuevo", {"servicio": "app", "ct": "230", "v0_var": "TRES_TOK", "v0_origen": "generado"})
    assert r.status_code == 400 and "Ya hay un secreto app_tres_tok" in r.get_data(as_text=True)
    assert doble.texto_mapa == antes and "app" not in doble.plantillas


def test_una_fila_sin_elegir_genera_el_valor(abierto, doble):
    r = abierto.post("/programas/nuevo", {"servicio": "app-seis", "ct": "230", "v0_var": "TOK"})
    assert r.status_code == 200 and "app_seis_tok" in yaml.safe_load(doble.texto_mapa)["services"]


# ── Rotar ─────────────────────────────────────────────────────────────────────
def _copias_ok(nav, nombre):
    """El paso 2 de toda rotación: la búsqueda de copias no declaradas, sin copias fuera del mapa."""
    r = nav.post(f"/secretos/{nombre}/copias")
    assert r.status_code == 200 and "Ninguna copia" in r.get_data(as_text=True)


def test_rotar_interna(abierto, doble):
    html = abierto.get("/secretos/tienda_db/rotar").get_data(as_text=True)
    assert "Dónde se usa" in html and "DB_PASSWORD" in html and "Buscar copias" in html
    assert "Ensayar rotación" not in html               # sin copias buscadas, no hay ensayo
    _copias_ok(abierto, "tienda_db")
    html = abierto.post("/secretos/tienda_db/rotar/ensayo").get_data(as_text=True)
    assert "DB_PASSWORD" in html
    r = abierto.post("/secretos/tienda_db/rotar/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 200 and "Hecho" in r.get_data(as_text=True)
    assert "Revoca el valor viejo" in r.get_data(as_text=True)          # el paso 7 vale para todos los modos
    assert ("rotar_interna", "tienda_db", False) in doble.llamadas
    assert ("rotar_interna", "tienda_db", True) in doble.llamadas
    assert doble.llamadas.index(("rotar_interna", "tienda_db", True)) < doble.llamadas.index(("huellas_regenerar",))


def test_rotar_externa(abierto, doble):
    nuevo = 'nuevo "valor" externo = $X'
    _copias_ok(abierto, "api_token")
    html = abierto.post("/secretos/api_token/rotar/ensayo", {"origen": "pegado", "seccion": "services",
                                                             "valor": nuevo}).get_data(as_text=True)
    assert nuevo not in html and "revoca" in html.lower()
    assert doble.vault["services"]["API_TOKEN"] != nuevo                 # nada antes de confirmar
    r = abierto.post("/secretos/api_token/rotar/aplicar", {"pendiente": _pendiente(html)})
    out = r.get_data(as_text=True)
    assert r.status_code == 200 and "Hecho" in out and nuevo not in out
    assert doble.vault["services"]["API_TOKEN"] == nuevo
    orden = [x[0] for x in doble.llamadas]
    assert orden.index("poner") < orden.index("huellas_regenerar") < orden.index("desplegar") < \
        len(orden) - 1 - orden[::-1].index("verificar")
    assert "NO revoca" in out and "ejemplo.invalid/tokens" in out


# ── Rotar: un flujo para cada modo (paso 6a, B3) ──────────────────────────────
MAPA_MODOS = """\
services:
  api_token:
    rotacion: externa
    panel: https://ejemplo.invalid/tokens
    destinos:
    - ct: 201
      servicio: tienda
      var: API_TOKEN
  tienda_db:
    rotacion: interna
    destinos:
    - ct: 201
      servicio: tienda
      var: DB_PASSWORD
  clave_ia:
    rotacion: interna
    destinos:
    - ct: 201
      servicio: tienda
      var: OMNI_KEY
  pg_n8n:
    rotacion: postgres
    rol: n8n_user
    destinos:
    - ct: 201
      servicio: tienda
      var: PG_PASS
  admin_auth:
    rotacion: derivada
    herramienta: apr1
    usuario: admin
    destinos:
    - ct: 201
      formato: yaml_lista
      fichero: /opt/tienda/routers.yml
      var: admin
  sin_herramienta:
    rotacion: derivada
    destinos: []
  con_procedimiento:
    rotacion: no_rotar
    procedimiento: |
      1. Parar el servicio
      2. Cambiar la clave a mano
    destinos: []
  sello:
    rotacion: manual
    aviso_rotacion: problema sin resolver con el proveedor
    destinos: []
infrastructure:
  cert_key:
    rotacion: no_rotar
    destinos: []
en_base_de_datos:
  servicio_ia_bd:
    base: proveedor_ia
    secreto: clave_ia
    pasos: cambiar la clave de la API en la tabla de proveedores del servicio de IA
despliegues:
  tienda:
    ct: 201
    env: /opt/tienda/.env
"""


@pytest.fixture
def modos(doble):
    doble.texto_mapa = MAPA_MODOS
    return doble


def test_sin_copias_buscadas_no_hay_ensayo(abierto, modos):
    r = abierto.post("/secretos/pg_n8n/rotar/ensayo")
    assert r.status_code == 409 and "busca copias" in r.get_data(as_text=True).lower()
    assert not [x for x in modos.llamadas if x[0] == "rotar_clave_bd"]


@pytest.mark.parametrize("rc,frase", [(1, "copias fuera del mapa"), (2, "INCOMPLETA")])
def test_copias_que_no_autorizan(abierto, modos, monkeypatch, rc, frase):
    from boveda.motor.contrato import Resultado
    monkeypatch.setattr(modos, "buscar_copias", lambda nombre, clave: Resultado(rc, "salida de prueba"))
    _copias_ok_con_rc(abierto, "pg_n8n")
    r = abierto.post("/secretos/pg_n8n/rotar/ensayo")
    assert r.status_code == 409 and frase in r.get_data(as_text=True)
    assert not [x for x in modos.llamadas if x[0] == "rotar_clave_bd"]


def _copias_ok_con_rc(nav, nombre):
    nav.post(f"/secretos/{nombre}/copias")


def test_copias_invalidadas_si_el_mapa_cambia(abierto, modos):
    _copias_ok(abierto, "pg_n8n")
    modos.texto_mapa = modos.texto_mapa + "# un cambio cualquiera\n"
    r = abierto.post("/secretos/pg_n8n/rotar/ensayo")
    assert r.status_code == 409 and "cambiaron" in r.get_data(as_text=True)


def test_rotar_postgres_ensaya_conexion_y_aplica_con_el_motor(abierto, modos):
    _copias_ok(abierto, "pg_n8n")
    html = abierto.post("/secretos/pg_n8n/rotar/ensayo").get_data(as_text=True)
    assert "n8n_user" in html and "PG_PASS" in html
    assert ("rotar_clave_bd", "pg_n8n", "n8n_user", False) in modos.llamadas
    r = abierto.post("/secretos/pg_n8n/rotar/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 200 and "Hecho" in r.get_data(as_text=True)
    assert ("rotar_clave_bd", "pg_n8n", "n8n_user", True) in modos.llamadas
    assert modos.llamadas.index(("rotar_clave_bd", "pg_n8n", "n8n_user", True)) < \
        modos.llamadas.index(("huellas_regenerar",))


def test_derivada_en_pasos_la_contrasena_no_sale_y_se_destruye_al_aplicar(abierto, modos):
    antes = dict(modos.vault["services"])
    _copias_ok(abierto, "admin_auth")
    html = abierto.post("/secretos/admin_auth/rotar/ensayo").get_data(as_text=True)
    assert "Generar y entregar" in html and "apr1" in html
    assert modos.vault["services"] == antes                       # ensayar no cambia nada
    html = abierto.post("/secretos/admin_auth/rotar/entregar", {"pendiente": _pendiente(html)}).get_data(as_text=True)
    m = re.search(r"<code>(/dev/shm/boveda-[0-9a-f]{12})</code>", html)
    assert m, html
    ruta = m.group(1)
    claro = next(iter(modos.entregas.values()))[1]
    assert claro not in html and modos.vault["services"] == antes  # entregar: el servidor aún no cambia
    assert ("derivada_entregar", "admin_auth") in [x[:2] for x in modos.llamadas]
    html = abierto.post("/secretos/admin_auth/rotar/aplicar", {"pendiente": _pendiente(html)}).get_data(as_text=True)
    assert "Hecho" in html and claro not in html
    assert modos.vault["services"] != antes and ruta not in modos.entregas  # aplicado y la entrega destruida
    assert ("derivada_aplicar", "admin_auth") in [x[:2] for x in modos.llamadas]


def test_derivada_cancelada_destruye_la_entrega_y_no_cambia_nada(abierto, modos):
    antes = dict(modos.vault["services"])
    _copias_ok(abierto, "admin_auth")
    html = abierto.post("/secretos/admin_auth/rotar/ensayo").get_data(as_text=True)
    abierto.post("/secretos/admin_auth/rotar/entregar", {"pendiente": _pendiente(html)})
    assert modos.entregas
    pend = re.search(r'name="pendiente" value="([^"]+)"', html).group(1)
    r = abierto.post("/secretos/admin_auth/rotar/cancelar", {"pendiente": pend})
    assert r.status_code == 302 and not modos.entregas and modos.vault["services"] == antes


def test_derivada_sin_herramienta_no_se_rota_y_lo_dice(abierto, modos):
    _copias_ok(abierto, "sin_herramienta")
    r = abierto.post("/secretos/sin_herramienta/rotar/ensayo")
    assert r.status_code == 409 and "herramienta" in r.get_data(as_text=True)
    assert not [x for x in modos.llamadas if x[0].startswith("derivada")]      # ni llega al motor


def test_aplicar_una_derivada_sin_entregarla_da_409(abierto, modos):
    antes = dict(modos.vault["services"])
    _copias_ok(abierto, "admin_auth")
    html = abierto.post("/secretos/admin_auth/rotar/ensayo").get_data(as_text=True)
    r = abierto.post("/secretos/admin_auth/rotar/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 409 and "entregada" in r.get_data(as_text=True)
    assert not [x for x in modos.llamadas if x[0] == "derivada_aplicar"] and modos.vault["services"] == antes


def test_mapa_cambiado_entre_entrega_y_aplicar_destruye_la_entrega(abierto, modos):
    antes = dict(modos.vault["services"])
    _copias_ok(abierto, "admin_auth")
    html = abierto.post("/secretos/admin_auth/rotar/ensayo").get_data(as_text=True)
    abierto.post("/secretos/admin_auth/rotar/entregar", {"pendiente": _pendiente(html)})
    assert modos.entregas
    modos.texto_mapa = modos.texto_mapa + "# cambio\n"
    r = abierto.post("/secretos/admin_auth/rotar/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 409 and "cambiaron" in r.get_data(as_text=True)
    assert not modos.entregas and modos.vault["services"] == antes     # la contraseña no sobrevive al cambio


def test_un_nuevo_ensayo_descarta_la_entrega_anterior(abierto, modos):
    _copias_ok(abierto, "admin_auth")
    html = abierto.post("/secretos/admin_auth/rotar/ensayo").get_data(as_text=True)
    abierto.post("/secretos/admin_auth/rotar/entregar", {"pendiente": _pendiente(html)})
    assert modos.entregas
    abierto.post("/secretos/admin_auth/rotar/ensayo")
    assert not modos.entregas                                          # la contraseña entregada sin aplicar, fuera


def test_no_rotar_ensena_su_procedimiento(abierto, modos):
    html = abierto.get("/secretos/con_procedimiento/rotar").get_data(as_text=True)
    assert "Cambiar la clave a mano" in html and "Procedimiento declarado" in html
    assert abierto.post("/secretos/con_procedimiento/rotar/ensayo").status_code == 409


def test_manual_se_niega_con_su_aviso(abierto, modos):
    html = abierto.get("/secretos/sello/rotar").get_data(as_text=True)
    assert "problema sin resolver" in html
    assert abierto.post("/secretos/sello/rotar/ensayo").status_code == 409


def test_infrastructure_no_se_rota_desde_la_web(abierto, modos):
    html = abierto.get("/secretos/cert_key/rotar").get_data(as_text=True)
    assert "clave «infra»" in html or "clave &laquo;infra&raquo;" in html or "infra" in html


def test_rotar_no_rotable(abierto):
    r = abierto.post("/secretos/cert_key/rotar/ensayo")
    assert r.status_code == 409


def test_buscar_copias(abierto, doble):
    r = abierto.post("/secretos/tienda_db/copias")
    assert r.status_code == 200 and ("buscar_copias", "tienda_db") in doble.llamadas


# ── Retirar ───────────────────────────────────────────────────────────────────
def test_retirar_con_destinos_enseña_el_plan(abierto, doble):
    # 0.8.14 (A6): ya no hay lista de pasos manuales: el plan quita la variable, entrega y después lo quita.
    html = abierto.get("/secretos/tienda_db/retirar").get_data(as_text=True)
    assert "Borrar no revoca" in html and 'id="plan-retirar"' in html and "DB_PASSWORD" in html
    assert abierto.post("/secretos/tienda_db/retirar/ensayo").status_code == 200


def test_retirar_sin_destinos(abierto, doble):
    html = abierto.post("/secretos/libre_jwt/retirar/ensayo").get_data(as_text=True)
    assert "Lo quita del vault" in html
    r = abierto.post("/secretos/libre_jwt/retirar/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 200 and "revoca" in r.get_data(as_text=True).lower()
    assert "LIBRE_JWT" not in doble.vault["services"]
    assert "libre_jwt" not in yaml.safe_load(doble.texto_mapa)["services"]
    assert "# comentario de una entrada" in doble.texto_mapa


# ── Adoptar ───────────────────────────────────────────────────────────────────
def test_adoptar(abierto, doble):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    html = abierto.get("/adoptar/201").get_data(as_text=True)
    assert "VIEJA_SOLO_CT" in html
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "modo_VIEJA_SOLO_CT": "externa"})
    assert r.status_code == 303 and r.headers["Location"].endswith("/maquinas/201"), r.get_data(as_text=True)
    e = yaml.safe_load(doble.texto_mapa)["services"]["vieja"]
    assert e["captura"] == ["201", "env_key", "/opt/tienda/.env", "VIEJA_SOLO_CT", "services"]
    assert e["destinos"] == [{"ct": 201, "servicio": "tienda", "var": "VIEJA_SOLO_CT"}]
    assert "VIEJA_SOLO_CT=${SECRET:vieja}" in doble.plantillas["tienda"]
    assert ("capturar", 201, "vieja") in doble.llamadas and "VIEJA" in doble.vault["services"]


def test_adoptar_si_falla_la_captura_se_deshace(abierto, doble):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    doble.fallar["capturar"] = "FALLO NOACCESIBLE"
    antes_mapa, antes_tpl = doble.texto_mapa, doble.plantillas["tienda"]
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja"})
    assert r.status_code == 409
    assert doble.texto_mapa == antes_mapa and doble.plantillas["tienda"] == antes_tpl


def test_adoptar_solo_variables_del_ensayo(abierto, doble):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    r = abierto.post("/adoptar/201", {"accion_INVENTADA": "secreto", "nombre_INVENTADA": "inv"})
    assert "inv" not in (yaml.safe_load(doble.texto_mapa)["services"])


# ── Guardar ───────────────────────────────────────────────────────────────────
def test_guardar_lista_ficheros_y_secretos(abierto, doble):
    abierto.post("/secretos/nuevo", {"nombre": "g1", "valor": "x" * 20})
    html = abierto.get("/guardar").get_data(as_text=True)
    assert "vault/sops/services.sops.env" in html and "g1" in html
    assert abierto.post("/guardar/commit", {"mensaje": "alta g1"}).status_code == 200
    assert abierto.post("/guardar/subir").status_code == 200 and ("subir",) in doble.llamadas


def test_desbloquear_redirige_a_siguiente(nav):
    r = nav.get("/secretos/nuevo")
    assert r.status_code == 302 and "siguiente=/secretos/nuevo" in r.headers["Location"]
    r = nav.post("/desbloquear", {"frase": FRASE, "siguiente": "/secretos/nuevo"})
    assert r.headers["Location"].endswith("/secretos/nuevo")
    r = nav.post("/desbloquear", {"frase": FRASE, "siguiente": "https://malo.invalid/"})
    assert urllib.parse.urlsplit(r.headers["Location"]).path == "/"      # 0.4.15: a la portada


@pytest.mark.parametrize("siguiente", ["//3232235777", "//malo", "//0x7f000001/x", "/secretos\n"])
def test_desbloquear_no_redirige_fuera(app, siguiente):
    from conftest import Navegador
    n = Navegador(app)
    n.get("/salud")
    r = n.post("/desbloquear", {"frase": FRASE, "siguiente": siguiente})
    assert r.status_code == 302 and urllib.parse.urlsplit(r.headers["Location"]).path == "/", r.headers["Location"]



def test_entregar_se_para_si_el_estado_cambio_desde_el_ensayo(abierto, doble):
    """Lo confirmado es lo ensayado: si una plantilla (o el mapa, el vault o el
    motor) cambia entre el ensayo y el aplicar, 409 y no se despliega nada."""
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    svc = next(iter(doble.plantillas))
    doble.plantillas[svc] = doble.plantillas[svc] + "NUEVA=${SECRET:api_token}\n"
    r = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html), "quitar_solo_ct": "1"})
    assert r.status_code == 409
    assert not any(l[0] == "desplegar" for l in doble.llamadas)


# ── la ficha del programa: datos, valores, mover, retirar ─────────────────────

def _aplicar(nav, ensayo, datos, aplicar):
    r = nav.post(ensayo, datos)
    assert r.status_code == 200, r.get_data(as_text=True)[:400]
    return nav.post(aplicar, {"pendiente": _pendiente(r.get_data(as_text=True))})


def test_la_ficha_tiene_sus_secciones_y_avisa_sin_pimienta(abierto):
    """0.17.0: cada sección, en su pestaña; solo se pinta la que se mira."""
    todas = {"secretos": 'id="variables"', "configuracion": 'id="valores"', "ficheros": 'id="otros-destinos"', "ajustes": 'id="datos"'}
    for ver, ancla in todas.items():
        html = abierto.get(f"/programas/tienda?ver={ver}").get_data(as_text=True)
        assert [a for a in todas.values() if a in html] == [ancla], ver
    assert "Mover a otra máquina" in html and "Retirar…</button>" in html and "Después reinicia" in html
    assert "no se puede comprobar" in abierto.get("/programas/tienda?ver=configuracion").get_data(as_text=True)     # sin pimienta


def test_datos_ensayo_enseña_el_cambio_y_aplicar_lo_guarda_con_los_comentarios(abierto, doble):
    antes = doble.texto_mapa
    r = abierto.post("/programas/tienda/datos/ensayo", {
        "ruta": "/opt/tienda/nuevo.env", "unidad": "tienda-api", "reinicio": "systemd",
        "prueba_url": "http://127.0.0.1:8080/salud", "prueba_espera": "204"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "/opt/tienda/nuevo.env" in html and "<pre>" in html
    assert doble.texto_mapa == antes                     # ensayar no escribe
    pid = _pendiente(html)
    assert abierto.post("/programas/tienda/datos/aplicar", {"pendiente": pid}).status_code == 200
    m = yaml.safe_load(doble.texto_mapa)["despliegues"]["tienda"]
    assert m == {"ct": 201, "env": "/opt/tienda/nuevo.env", "unidad": "tienda-api", "reinicio": "systemd",
                 "prueba_funcional": {"tipo": "http", "url": "http://127.0.0.1:8080/salud", "espera": 204}}
    assert "# comentario de una entrada" in doble.texto_mapa
    assert not [c for c in doble.llamadas if c[0] == "desplegar"]   # la web no entrega nada


def test_compose_y_campos_en_blanco_vuelven_al_valor_de_siempre(abierto, doble):
    _aplicar(abierto, "/programas/tienda/datos/ensayo",
             {"ruta": "/opt/tienda/.env", "reinicio": "systemd", "unidad": "x"},
             "/programas/tienda/datos/aplicar")
    _aplicar(abierto, "/programas/tienda/datos/ensayo",
             {"ruta": "/opt/tienda/.env", "reinicio": "compose", "unidad": "", "prueba_url": ""},
             "/programas/tienda/datos/aplicar")
    assert "reinicio" not in yaml.safe_load(doble.texto_mapa)["despliegues"]["tienda"]
    assert yaml.safe_load(doble.texto_mapa)["despliegues"]["tienda"] == {"ct": 201, "env": "/opt/tienda/.env"}


def test_datos_sin_cambios_no_se_ensayan(abierto):
    r = abierto.post("/programas/tienda/datos/ensayo", {"ruta": "/opt/tienda/.env", "reinicio": "compose"})
    assert r.status_code == 400 and "No cambia nada" in r.get_data(as_text=True)


def test_prueba_fuera_de_loopback_o_con_reinicio_ninguno_no_se_ensaya(abierto, doble):
    antes = doble.texto_mapa
    r = abierto.post("/programas/tienda/datos/ensayo", {"ruta": "/opt/tienda/nuevo.env", "reinicio": "systemd",
                                                         "prueba_url": "http://ejemplo.invalid/x"})
    assert r.status_code == 400 and "127.0.0.1" in r.get_data(as_text=True)
    r = abierto.post("/programas/tienda/datos/ensayo", {"ruta": "/opt/tienda/nuevo.env", "reinicio": "ninguno",
                                                         "prueba_url": "http://127.0.0.1/x"})
    assert r.status_code == 400 and "necesita un reinicio" in r.get_data(as_text=True)
    assert doble.texto_mapa == antes


def test_mover_cambia_destinos_y_pide_confirmacion(abierto, doble, app):
    r = abierto.post("/programas/tienda/mover/ensayo", {"ct": "205"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "CT: 201 → 205" in html and "API_TOKEN" in html and "DB_PASSWORD" in html
    assert yaml.safe_load(doble.texto_mapa)["despliegues"]["tienda"]["ct"] == 201
    assert abierto.post("/programas/tienda/mover/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    m = yaml.safe_load(doble.texto_mapa)
    assert m["despliegues"]["tienda"]["ct"] == 205 and m["despliegues"]["notas"]["ct"] == 202
    assert m["services"]["api_token"]["destinos"][0]["ct"] == 205
    assert m["services"]["tienda_db"]["destinos"][0]["ct"] == 205
    assert m["services"]["libre_jwt"]["destinos"] == []
    assert app.extensions["boveda"]["diario"].abiertas() == {}     # la operación quedó cerrada


def test_mover_a_un_ct_con_otro_principal_se_niega(abierto, doble):
    antes = doble.texto_mapa
    r = abierto.post("/programas/tienda/mover/ensayo", {"ct": "202"})
    assert r.status_code == 400 and "dos servicios principales" in r.get_data(as_text=True)
    assert doble.texto_mapa == antes


def test_retirar_quita_el_programa_y_sus_destinos_y_deja_los_secretos(abierto, doble):
    r = abierto.post("/programas/tienda/retirar/ensayo", {})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Retirar tienda" in html and "sale de despliegues" in html.lower()
    assert abierto.post("/programas/tienda/retirar/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    m = yaml.safe_load(doble.texto_mapa)
    assert "tienda" not in m["despliegues"] and "notas" in m["despliegues"]
    assert m["services"]["api_token"]["destinos"] == [] and m["services"]["tienda_db"]["destinos"] == []
    assert "API_TOKEN" in doble.vault["services"] and "TIENDA_DB" in doble.vault["services"]
    assert "tienda" in doble.plantillas                            # la plantilla se queda


def test_el_cambio_desde_el_ensayo_da_409_y_no_aplica_nada(abierto, doble):
    html = abierto.post("/programas/tienda/mover/ensayo", {"ct": "205"}).get_data(as_text=True)
    doble.texto_mapa += "\n# alguien cambió el mapa después\n"
    antes = doble.texto_mapa
    r = abierto.post("/programas/tienda/mover/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 409 and doble.texto_mapa == antes


def test_aplicar_sin_ensayo_confirmable_da_409(abierto):
    r = abierto.post("/programas/tienda/retirar/aplicar", {"pendiente": "no-existe"})
    assert r.status_code == 409


def test_una_operacion_abierta_o_el_modo_solo_lectura_bloquean_la_ficha(abierto, doble, app):
    app.extensions["boveda"]["diario"].abrir("alta", "x", [], "t")
    assert abierto.post("/programas/tienda/datos/ensayo", {"ruta": "/opt/x/.env"}).status_code == 409
    app.extensions["boveda"]["diario"].cerrar(list(app.extensions["boveda"]["diario"].abiertas())[0], "cerrada")
    doble.anclado = False
    assert abierto.post("/programas/tienda/mover/ensayo", {"ct": "205"}).status_code == 409


def test_valores_fijar_quitar_y_añadir_con_pimienta(abierto_pim, doble):
    r = _aplicar(abierto_pim, "/programas/tienda/valores/ensayo",
                 {"accion": "fijar", "var": "LOG_LEVEL", "valor": "debug"}, "/programas/tienda/valores/aplicar")
    assert r.status_code == 200
    assert "LOG_LEVEL=debug" in doble.plantillas["tienda"] and "LOG_LEVEL=info" not in doble.plantillas["tienda"]
    _aplicar(abierto_pim, "/programas/tienda/valores/ensayo",
             {"accion": "fijar", "var": "NUEVA_VAR", "valor": "http://a.b/c?d=1"}, "/programas/tienda/valores/aplicar")
    assert "NUEVA_VAR=http://a.b/c?d=1" in doble.plantillas["tienda"]
    _aplicar(abierto_pim, "/programas/tienda/valores/ensayo", {"accion": "quitar", "var": "LOG_LEVEL"},
             "/programas/tienda/valores/aplicar")
    assert "LOG_LEVEL" not in doble.plantillas["tienda"]
    assert "DB_PASSWORD=${SECRET:tienda_db}" in doble.plantillas["tienda"]   # los secretos no se tocan


def test_la_ficha_no_muestra_valores_que_coinciden_con_el_vault(abierto_pim, doble):
    doble.plantillas["tienda"] += "FILTRADO=valor-api-de-prueba-123\n"
    html = abierto_pim.get("/programas/tienda?ver=configuracion").get_data(as_text=True)
    assert "valor-api-de-prueba-123" not in html and "no se muestra" in html
    assert "LOG_LEVEL" in html and "info" in html                  # los que no coinciden sí se ven
    assert "valor-api-de-prueba-123" not in abierto_pim.get("/programas/tienda/variables/FILTRADO").get_data(as_text=True)
    assert 'value="info"' in abierto_pim.get("/programas/tienda/variables/LOG_LEVEL").get_data(as_text=True)


def test_el_diff_oculta_lineas_con_valores_del_vault(abierto_pim, doble):
    doble.plantillas["tienda"] += "FILTRADO=valor-api-de-prueba-123\n"
    r = abierto_pim.post("/programas/tienda/valores/ensayo", {"accion": "quitar", "var": "LOG_LEVEL"})
    assert r.status_code == 200 and "valor-api-de-prueba-123" not in r.get_data(as_text=True)
    assert "LOG_LEVEL" in r.get_data(as_text=True)


def test_programa_inexistente_da_404(abierto):
    assert abierto.post("/programas/no-existe/datos/ensayo", {"ruta": "/x/.env"}).status_code == 404


# ── Destinos de cualquier formato desde la ficha del programa (paso 5c, B1) ───
def _php(**kw):
    return {"formato": "php", "fichero": "/opt/tienda/config.php", "clave": "API_TOKEN", **kw}


def _anadir_php(abierto, **kw):
    html = abierto.post("/programas/tienda/destinos/ensayo", {"accion": "anadir", "secreto": "api_token",
                                                             **_php(**kw)}).get_data(as_text=True)
    assert "Se puede" in html, html
    r = abierto.post("/programas/tienda/destinos/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 200, r.get_data(as_text=True)


def test_destino_de_formato_se_ensaya_se_confirma_y_se_guarda(abierto, doble):
    html = abierto.get("/programas/tienda/destinos/nuevo").get_data(as_text=True)
    assert 'name="formato"' in html and "env_ml" in html and "postgres_fila" in html
    _anadir_php(abierto)
    e = yaml.safe_load(doble.texto_mapa)["services"]["api_token"]["destinos"]
    assert {"ct": 201, "servicio": "tienda", **_php()} in e
    assert any(x[0] == "ensayar_destino" for x in doble.llamadas)
    ficha = abierto.get("/programas/tienda?ver=ficheros").get_data(as_text=True)
    assert 'id="otros-destinos"' in ficha and "/opt/tienda/config.php" in ficha and "api_token" in ficha


def test_destino_que_el_ensayo_no_deja_escribir_no_se_puede_aplicar(abierto, doble):
    antes = doble.texto_mapa
    r = abierto.post("/programas/tienda/destinos/ensayo", {"accion": "anadir", "secreto": "api_token",
                                                          **_php(clave="NO_ESTA_EN_EL_VAULT")})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "No se puede" in html and 'name="pendiente"' not in html
    assert doble.texto_mapa == antes


def test_editar_y_quitar_un_destino_por_su_posicion(abierto, doble):
    _anadir_php(abierto)
    html = abierto.get("/programas/tienda/destinos/api_token/1").get_data(as_text=True)
    assert 'value="/opt/tienda/config.php"' in html and 'name="accion" value="editar"' in html
    html = abierto.post("/programas/tienda/destinos/ensayo", {
        "accion": "editar", "secreto": "api_token", "indice": "1",
        **_php(fichero="/opt/tienda/otro.php")}).get_data(as_text=True)
    assert "Se puede" in html
    assert abierto.post("/programas/tienda/destinos/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    d = yaml.safe_load(doble.texto_mapa)["services"]["api_token"]["destinos"]
    assert d[0]["var"] == "API_TOKEN" and d[1]["fichero"] == "/opt/tienda/otro.php" and d[1]["clave"] == "API_TOKEN"
    html = abierto.post("/programas/tienda/destinos/ensayo", {"accion": "quitar", "secreto": "api_token",
                                                             "indice": "1"}).get_data(as_text=True)
    assert "Se quita el destino 1" in html and "Aplicar" in html
    assert abierto.post("/programas/tienda/destinos/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    d = yaml.safe_load(doble.texto_mapa)["services"]["api_token"]["destinos"]
    assert len(d) == 1 and d[0]["var"] == "API_TOKEN"


def test_no_se_edita_un_destino_de_otro_programa(abierto, doble):
    # api_token escribe en tienda (índice 0). Le damos otro destino para notas (índice 1).
    html = abierto.post("/programas/notas/destinos/ensayo", {
        "accion": "anadir", "secreto": "api_token", "formato": "php", "fichero": "/opt/notas/config.php",
        "clave": "API_TOKEN"}).get_data(as_text=True)
    assert "Se puede" in html
    assert abierto.post("/programas/notas/destinos/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    r = abierto.post("/programas/tienda/destinos/ensayo", {"accion": "quitar", "secreto": "api_token", "indice": "1"})
    assert r.status_code == 400 and "de este programa" in r.get_data(as_text=True)
    assert abierto.get("/programas/tienda/destinos/api_token/1").status_code == 404
    assert len(yaml.safe_load(doble.texto_mapa)["services"]["api_token"]["destinos"]) == 2


def test_si_el_mapa_cambia_entre_ensayo_y_aplicar_409(abierto, doble):
    html = abierto.post("/programas/tienda/destinos/ensayo", {"accion": "anadir", "secreto": "api_token",
                                                             **_php()}).get_data(as_text=True)
    pid = _pendiente(html)
    doble.texto_mapa = doble.texto_mapa.replace("rotacion: externa", "rotacion: externa  # cambiado")
    r = abierto.post("/programas/tienda/destinos/aplicar", {"pendiente": pid})
    assert r.status_code == 409


def test_entrega_incluye_los_destinos_de_formato_antes_del_desplegar(abierto, doble):
    _anadir_php(abierto)
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    assert "Se parchea" in html and "/opt/tienda/config.php" in html
    r = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html), "quitar_solo_ct": "1"})
    assert r.status_code == 200 and "Hecho" in r.get_data(as_text=True)
    llamadas = [x[0] for x in doble.llamadas]
    assert llamadas.index("entregar_destino") < llamadas.index("desplegar")


def test_entrega_con_destino_de_formato_que_no_puede_no_deja_entregar(abierto, doble):
    _anadir_php(abierto)
    doble.vault["services"].pop("API_TOKEN")               # el ensayo ya no encuentra la clave
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    assert "No se puede aplicar hasta que se resuelva" in html and 'name="pendiente"' not in html


def test_adoptar_muestra_la_huella_y_la_declara(abierto, doble):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    html = abierto.get("/adoptar/201").get_data(as_text=True)
    m = re.search(r'name="huella_VIEJA_SOLO_CT" value="([0-9a-f]{16})"', html)
    assert m, html
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "modo_VIEJA_SOLO_CT": "externa", "huella_VIEJA_SOLO_CT": m.group(1)})
    assert r.status_code == 303, r.get_data(as_text=True)
    assert yaml.safe_load(doble.texto_mapa)["services"]["vieja"]["origen"]["huella"] == m.group(1)


def test_adoptar_si_el_valor_cambio_desde_que_se_mostro_409(abierto, doble):
    abierto.post("/entregar/ensayo", {"ct": "201"})
    antes = doble.texto_mapa
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "huella_VIEJA_SOLO_CT": "0123456789abcdef"})
    assert r.status_code == 409 and "cambió" in r.get_data(as_text=True)
    assert doble.texto_mapa == antes


# ── B4: copias que no son ficheros ───────────────────────────────────────────
def test_copia_en_bd_deja_la_rotacion_abierta_hasta_marcarla(abierto, app, modos):
    diario = app.extensions["boveda"]["diario"]
    modos.diario = diario                    # el doble abre y cierra operaciones como boveda_cli
    _copias_ok(abierto, "clave_ia")
    html = abierto.post("/secretos/clave_ia/rotar/ensayo").get_data(as_text=True)
    assert "servicio_ia_bd" in html and "cambiar la clave" in html
    out = abierto.post("/secretos/clave_ia/rotar/aplicar", {"pendiente": _pendiente(html)}).get_data(as_text=True)
    assert "sigue ABIERTA" in out and "servicio_ia_bd" in out
    op = re.search(r'name="op" value="([0-9a-f]{12})"', out).group(1)
    # La huella NO se enseña: la persona la calcula leyendo el valor en la base. Aquí la lee el diario.
    huella = next(e["huella"] for e in diario.leer() if e.get("op") == op and e.get("destino") == "vault")
    assert "Huella esperada" not in out and huella not in out
    assert diario.abiertas()[op]["hechos"]["bd:servicio_ia_bd"] == "pendiente"
    assert diario.abiertas()[op]["por"] == "local@web"       # la rotación sale firmada por la web
    # Mientras la operación siga abierta, no se empieza otra rotación.
    assert abierto.post("/secretos/tienda_db/rotar/ensayo").status_code == 409
    # Sin huella, o con otra, no se marca nada y el motor ni se entera.
    for mala in ("", "0000000000", "no-es-hex"):
        r = abierto.post("/secretos/clave_ia/bd/marcar", {"op": op, "bd": "servicio_ia_bd", "huella": mala})
        assert r.status_code == 400
    assert not [x for x in modos.llamadas if x[0] == "marcar_bd"]
    assert diario.abiertas()[op]["hechos"]["bd:servicio_ia_bd"] == "pendiente"
    # Con la huella del valor nuevo, sí: y la operación se cierra.
    r = abierto.post("/secretos/clave_ia/bd/marcar", {"op": op, "bd": "servicio_ia_bd", "huella": huella})
    assert r.status_code == 200 and "cerrada" in r.get_data(as_text=True)
    assert diario.abiertas() == {}
    assert ("marcar_bd", op, "servicio_ia_bd") in modos.llamadas
    # Una copia que ya no está pendiente no se vuelve a marcar.
    assert abierto.post("/secretos/clave_ia/bd/marcar",
                        {"op": op, "bd": "servicio_ia_bd", "huella": huella}).status_code == 409


def test_la_ficha_muestra_las_copias_por_marcar(abierto, app, modos):
    modos.diario = app.extensions["boveda"]["diario"]
    _copias_ok(abierto, "clave_ia")
    html = abierto.post("/secretos/clave_ia/rotar/ensayo").get_data(as_text=True)
    abierto.post("/secretos/clave_ia/rotar/aplicar", {"pendiente": _pendiente(html)})
    ficha = abierto.get("/secretos/clave_ia").get_data(as_text=True)
    assert "Copias en bases de datos por marcar" in ficha and "servicio_ia_bd" in ficha


def test_marcar_una_copia_que_no_existe_da_409(abierto, modos):
    r = abierto.post("/secretos/clave_ia/bd/marcar", {"op": "0" * 12, "bd": "servicio_ia_bd", "huella": "a" * 10})
    assert r.status_code == 409


def test_ensayo_sin_bloques_ensena_el_motivo_del_motor(abierto, doble, monkeypatch):
    """0.4.12: antes salía «? ?» y un texto genérico; ahora, la última línea del motor (ya sin valores)."""
    from boveda.motor.contrato import Resultado
    monkeypatch.setattr(doble, "ensayo", lambda ct, clave: (Resultado(1, "Ensayo\nel nodo nodo5 no aceptó: ruta no permitida"), []))
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    assert "ruta no permitida" in html and "? ?" not in html


def test_retirar_el_ultimo_programa(abierto, doble):
    """0.4.13: en CT 140, retirar «preuba» (el único programa) daba 400 «el mapa no tiene sección `despliegues`»."""
    m = yaml.safe_load(doble.texto_mapa)
    for svc in [s for s in m["despliegues"] if s != "tienda"]:
        html = abierto.post(f"/programas/{svc}/retirar/ensayo", {}).get_data(as_text=True)
        assert abierto.post(f"/programas/{svc}/retirar/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    r = abierto.post("/programas/tienda/retirar/ensayo", {})
    html = r.get_data(as_text=True)
    assert r.status_code == 200, html
    assert abierto.post("/programas/tienda/retirar/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    assert not yaml.safe_load(doble.texto_mapa)["despliegues"]
    assert abierto.get("/programas").status_code == 200


def test_nuevo_programa_en_un_ct_con_otro_principal_entra_como_secundario(abierto, doble):
    """0.4.13 lo negaba (un principal por CT y el registro no cargaba con dos). 0.8.7: un CT tiene un principal y
    tantos secundarios como ficheros; el nuevo entra marcado `secundario` y el registro sigue cargando."""
    r = abierto.post("/programas/nuevo", {"servicio": "otra", "ct": "201", "ruta": "/opt/otra/.env",
                                          "reinicio": "ninguno", "v0_var": "OTRA_TOK", "v0_origen": "generado"})
    assert r.status_code == 200, r.get_data(as_text=True)
    desp = yaml.safe_load(doble.texto_mapa)["despliegues"]
    assert desp["otra"]["secundario"] is True and not desp["tienda"].get("secundario")


def test_nuevo_programa_con_el_mismo_fichero_que_otro_se_niega(abierto, doble):
    m = yaml.safe_load(doble.texto_mapa)["despliegues"]["tienda"]
    r = abierto.post("/programas/nuevo", {"servicio": "otra", "ct": str(m["ct"]), "ruta": m["env"],
                                          "v0_var": "OTRA_TOK", "v0_origen": "generado"})
    assert r.status_code == 400 and "ya escribe" in r.get_data(as_text=True)


def test_asignar_secreto_nuevo_sin_nombre_propone_uno(abierto, doble):
    """0.4.13: en CT 140 el formulario de la página del programa se quedó parado en «Nombre del secreto»."""
    r = abierto.post("/programas/tienda/asignar", {"var": "SMTP_PASS", "secreto": "__nuevo__", "nuevo_nombre": "",
                                                   "modo": "interna", "origen": "generado", "longitud": "32",
                                                   "alfabeto": "alnum"})
    assert r.status_code == 200, r.get_data(as_text=True)
    m = yaml.safe_load(doble.texto_mapa)
    assert m["services"]["tienda_smtp_pass"]["destinos"] == [{"ct": 201, "servicio": "tienda", "var": "SMTP_PASS"}]
    assert "SMTP_PASS=${SECRET:tienda_smtp_pass}" in doble.plantillas["tienda"]
