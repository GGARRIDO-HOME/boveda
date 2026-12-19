"""Las ediciones del mapa y de las plantillas son de TEXTO y conservan los comentarios."""
import pytest
import yaml

from boveda import mapa_texto as MT

MAPA = """# Cabecera: media documentación vive en los comentarios.
services:
  # Comentario de litellm_master
  litellm_master:
    rotado: 2026-08-27
    rotacion: interna
    nota: 'COORDINADO — varios destinos'
    destinos:
    - ct: 118
      servicio: litellm
      var: LITELLM_MASTER_KEY
    - ct: 117
      servicio: miapp
      var: LITELLM_API_KEY  # comentario al final de línea
  vacio:
    rotacion: externa
    destinos: []
  sin_destinos:
    rotacion: externa
infrastructure:
  pem:
    rotacion: no_rotar
    destinos: []
en_base_de_datos:
  algo:
    base: x
despliegues:
  litellm:
    ct: 118
    env: /opt/litellm/.env
  # comentario de despliegues
  miapp:
    ct: 117
    env: /opt/miapp/backend/.env
"""

COMENTARIOS = ["# Cabecera", "# Comentario de litellm_master", "# comentario al final de línea",
               "# comentario de despliegues"]


def _comentarios_intactos(texto):
    for c in COMENTARIOS:
        assert c in texto, c


@pytest.mark.parametrize("nombre", ["litellm_master", "vacio", "sin_destinos", "pem"])
def test_anadir_destino_conserva_comentarios(nombre):
    d = {"ct": 999, "servicio": "nuevo", "var": "NUEVA_VAR"}
    nuevo = MT.anadir_destino(MAPA, nombre, d)
    _comentarios_intactos(nuevo)
    datos = yaml.safe_load(nuevo)
    sec = "infrastructure" if nombre == "pem" else "services"
    assert datos[sec][nombre]["destinos"][-1] == d
    viejo = yaml.safe_load(MAPA)
    viejo[sec][nombre]["destinos"] = (viejo[sec][nombre].get("destinos") or []) + [d]
    assert datos == viejo


def test_anadir_destino_repetido_no_cambia_nada():
    d = {"ct": 118, "servicio": "litellm", "var": "LITELLM_MASTER_KEY"}
    assert MT.anadir_destino(MAPA, "litellm_master", d) == MAPA


def test_anadir_y_quitar_entrada():
    e = {"rotacion": "externa", "creado": "2026-11-04", "destinos": [{"ct": 1, "servicio": "a", "var": "B"}],
         "origen": {"ct": 1, "clave": "B"}, "captura": ["1", "env_key", "/x/.env", "B", "services"]}
    nuevo = MT.anadir_entrada(MAPA, "services", "nueva", e)
    _comentarios_intactos(nuevo)
    assert yaml.safe_load(nuevo)["services"]["nueva"] == e
    quitado = MT.quitar_entrada(nuevo, "services", "nueva")
    assert yaml.safe_load(quitado) == yaml.safe_load(MAPA)
    _comentarios_intactos(quitado)


def test_quitar_entrada_con_lista_y_comentarios():
    nuevo = MT.quitar_entrada(MAPA, "services", "litellm_master")
    assert "litellm_master" not in yaml.safe_load(nuevo)["services"]
    assert "# Cabecera" in nuevo and "# comentario de despliegues" in nuevo


def test_anadir_entrada_repetida():
    with pytest.raises(MT.EdicionImposible):
        MT.anadir_entrada(MAPA, "infrastructure", "vacio", {"rotacion": "x"})


def test_valores_raros_en_campos_de_texto():
    e = {"rotacion": "externa", "nota": "dos: puntos, 'comillas' y \"dobles\" # no es comentario", "destinos": []}
    nuevo = MT.anadir_entrada(MAPA, "services", "rara", e)
    assert yaml.safe_load(nuevo)["services"]["rara"] == e


def test_anadir_despliegue_al_final_de_su_seccion():
    nuevo = MT.anadir_despliegue(MAPA, "nuevo-prog", {"ct": 230, "env": "/opt/n/.env", "mundo": "desarrollo"})
    _comentarios_intactos(nuevo)
    d = yaml.safe_load(nuevo)["despliegues"]
    assert list(d) == ["litellm", "miapp", "nuevo-prog"]
    assert d["nuevo-prog"] == {"ct": 230, "env": "/opt/n/.env", "mundo": "desarrollo"}


def test_marcar_campo():
    nuevo = MT.marcar_campo(MAPA, "litellm_master", "rotado", "2026-11-04")
    assert yaml.safe_load(nuevo)["services"]["litellm_master"]["rotado"] == "2026-11-04"
    _comentarios_intactos(nuevo)


def test_flujo_en_una_linea_con_comentario_se_niega():
    # 0.8.13: sin comentario, la lista en una línea se pasa a bloque y se edita; con él, se niega (se perdería).
    m = MAPA.replace("    destinos: []\n  sin_destinos", "    destinos: [{ct: 1, var: X}]  # ojo\n  sin_destinos")
    with pytest.raises(MT.EdicionImposible):
        MT.anadir_destino(m, "vacio", {"ct": 2, "var": "Y"})
    m = MAPA.replace("    destinos: []\n  sin_destinos", "    destinos: [{ct: 1, var: X}]\n  sin_destinos")
    nuevo = MT.anadir_destino(m, "vacio", {"ct": 2, "var": "Y"})
    assert yaml.safe_load(nuevo)["services"]["vacio"]["destinos"] == [{"ct": 1, "var": "X"}, {"ct": 2, "var": "Y"}]
    _comentarios_intactos(nuevo)


PLANTILLA = "# Plantilla\n# OTRA=${SECRET:comentada}\nA=${SECRET:a}\nB=valor de config\n"


def test_fijar_linea_sustituye_o_anade():
    t = MT.fijar_linea_plantilla(PLANTILLA, "B", "B=${SECRET:b}")
    assert t == "# Plantilla\n# OTRA=${SECRET:comentada}\nA=${SECRET:a}\nB=${SECRET:b}\n"
    t = MT.fijar_linea_plantilla(PLANTILLA, "C", "C=${SECRET:c}")
    assert t == PLANTILLA + "C=${SECRET:c}\n"
    t = MT.fijar_linea_plantilla(PLANTILLA, "OTRA", "OTRA=${SECRET:o}")
    assert t.startswith("# Plantilla\n# OTRA=${SECRET:comentada}\n") and t.endswith("OTRA=${SECRET:o}\n")


def test_variables_plantilla():
    v = MT.variables_plantilla(PLANTILLA)
    assert v == [{"var": "A", "secretos": ["a"]}, {"var": "B", "secretos": []}]


def test_plantilla_duplicada_se_niega():
    with pytest.raises(MT.EdicionImposible):
        MT.fijar_linea_plantilla("A=1\nA=2\n", "A", "A=${SECRET:x}")


# ── programas: la ficha ──────────────────────────────────────────────────────

from boveda.motor.doble import MAPA_DOBLE

MAPA_CON_COMENTARIOS = """# cabecera del mapa
services:
  # token del proveedor
  api:
    rotacion: externa
    destinos:
    - ct: 201          # dónde vive
      servicio: tienda
      var: API_TOKEN
    - ct: 202
      servicio: notas
      var: NOTAS_TOKEN
  libre:
    rotacion: interna
    destinos:
    - ct: 201
      servicio: tienda
      var: LIBRE
infrastructure:
  cert:
    rotacion: no_rotar
    destinos: []
despliegues:
  # programas
  tienda:
    ct: 201
    env: /opt/tienda/.env
  notas:
    ct: 202
    env: /opt/notas/.env
"""


def test_fijar_clave_despliegue_conserva_comentarios_y_cambia_solo_esa_clave():
    nuevo = MT.fijar_clave_despliegue(MAPA_CON_COMENTARIOS, "tienda", "unidad", "tienda-api")
    assert "# programas" in nuevo and "# dónde vive" in nuevo
    assert yaml.safe_load(nuevo)["despliegues"]["tienda"] == {"ct": 201, "env": "/opt/tienda/.env",
                                                              "unidad": "tienda-api"}


def test_fijar_clave_despliegue_sustituye_un_dict_entero_y_lo_quita():
    t = MT.fijar_clave_despliegue(MAPA_CON_COMENTARIOS, "notas", "prueba_funcional",
                                  {"tipo": "http", "url": "http://127.0.0.1:8080/x", "espera": 200})
    t2 = MT.fijar_clave_despliegue(t, "notas", "prueba_funcional",
                                   {"tipo": "http", "url": "http://127.0.0.1:9090/y", "espera": 204})
    assert yaml.safe_load(t2)["despliegues"]["notas"]["prueba_funcional"]["url"] == "http://127.0.0.1:9090/y"
    assert t2.count("prueba_funcional") == 1
    assert MT.fijar_clave_despliegue(t2, "notas", "prueba_funcional", None) == MAPA_CON_COMENTARIOS


def test_quitar_una_clave_que_no_estaba_no_cambia_el_mapa():
    assert MT.fijar_clave_despliegue(MAPA_CON_COMENTARIOS, "notas", "reinicio", None) == MAPA_CON_COMENTARIOS


def test_cambiar_ct_mueve_el_programa_y_solo_sus_destinos():
    nuevo = MT.cambiar_ct_programa(MAPA_CON_COMENTARIOS, "tienda", 205)
    m = yaml.safe_load(nuevo)
    assert m["despliegues"]["tienda"]["ct"] == 205 and m["despliegues"]["notas"]["ct"] == 202
    assert [d["ct"] for d in m["services"]["api"]["destinos"]] == [205, 202]     # el de notas no se mueve
    assert m["services"]["libre"]["destinos"][0]["ct"] == 205
    assert "# dónde vive" in nuevo and "# token del proveedor" in nuevo


def test_retirar_quita_el_programa_y_sus_destinos_y_deja_destinos_vacios_como_lista():
    nuevo = MT.retirar_programa(MAPA_CON_COMENTARIOS, "tienda")
    m = yaml.safe_load(nuevo)
    assert "tienda" not in m["despliegues"] and "notas" in m["despliegues"]
    assert m["services"]["libre"]["destinos"] == []                              # `[]`, no nulo
    assert [d["servicio"] for d in m["services"]["api"]["destinos"]] == ["notas"]
    assert "# token del proveedor" in nuevo


def test_un_destino_escrito_en_una_linea_no_se_edita_a_ciegas():
    # 0.8.13: en una línea sí se edita (test_0813_mapa_en_una_linea); con un comentario, no: se perdería.
    t = MAPA_CON_COMENTARIOS.replace("    destinos:\n    - ct: 201          # dónde vive\n      servicio: tienda\n"
                                     "      var: API_TOKEN\n    - ct: 202\n      servicio: notas\n"
                                     "      var: NOTAS_TOKEN\n", "    destinos: [{ct: 201, servicio: tienda}]  # ojo\n", 1)
    with pytest.raises(MT.EdicionImposible, match="una sola línea"):
        MT.cambiar_ct_programa(t, "tienda", 205)


def test_quitar_linea_de_plantilla_conserva_lo_demas():
    tpl = "# plantilla\nLOG=info\nAPI=${SECRET:api}\nPUERTO=8080\n"
    assert MT.quitar_linea_plantilla(tpl, "LOG") == "# plantilla\nAPI=${SECRET:api}\nPUERTO=8080\n"
    with pytest.raises(MT.EdicionImposible):
        MT.quitar_linea_plantilla(tpl, "NO_ESTA")


def test_valores_plantilla_son_las_lineas_sin_secreto():
    tpl = "# c\nLOG=info\nAPI=${SECRET:api}\n\nPUERTO=8080\n"
    assert MT.valores_plantilla(tpl) == [{"var": "LOG", "valor": "info"}, {"var": "PUERTO", "valor": "8080"}]


def test_el_mapa_de_la_demo_se_edita_y_sigue_siendo_valido():
    from boveda import despliegues as DESP
    t = MT.cambiar_ct_programa(MAPA_DOBLE, "tienda", 230)
    t = MT.fijar_clave_despliegue(t, "tienda", "reinicio", "systemd")
    t = MT.retirar_programa(t, "notas")
    m = yaml.safe_load(t)
    DESP.normalizar(m["despliegues"])
    assert m["despliegues"] == {"tienda": {"ct": 230, "env": "/opt/tienda/.env", "reinicio": "systemd"}}


# ── destinos de cualquier formato: cambiar o quitar uno por su posición (paso 5c, B1) ──
def test_cambiar_destino_por_indice_conserva_comentarios_y_el_otro_destino():
    nuevo = {"ct": 117, "servicio": "miapp", "formato": "php", "fichero": "/opt/miapp/config.php",
             "clave": "db_pass"}
    texto = MT.cambiar_destino(MAPA, "litellm_master", 1, nuevo)
    assert "# comentario al final de línea" not in texto      # era de la entrada que se cambia
    assert "- ct: 118" in texto and "# Comentario de litellm_master" in texto
    e = yaml.safe_load(texto)["services"]["litellm_master"]
    assert e["destinos"][0] == {"ct": 118, "servicio": "litellm", "var": "LITELLM_MASTER_KEY"}
    assert e["destinos"][1] == nuevo
    assert "# comentario de despliegues" in texto


def test_quitar_destino_por_indice_y_dejar_lista_vacia():
    texto = MT.cambiar_destino(MAPA, "litellm_master", 0, None)
    e = yaml.safe_load(texto)["services"]["litellm_master"]
    assert e["destinos"] == [{"ct": 117, "servicio": "miapp", "var": "LITELLM_API_KEY"}]
    solo = MT.cambiar_destino(texto, "litellm_master", 0, None)
    assert yaml.safe_load(solo)["services"]["litellm_master"]["destinos"] == []
    assert "destinos: []" in solo


def test_cambiar_destino_fuera_de_rango_o_secreto_inexistente_se_niega():
    with pytest.raises(MT.EdicionImposible):
        MT.cambiar_destino(MAPA, "litellm_master", 5, None)
    with pytest.raises(MT.EdicionImposible):
        MT.cambiar_destino(MAPA, "no_existe", 0, None)
    with pytest.raises(MT.EdicionImposible):
        MT.cambiar_destino(MAPA, "vacio", 0, None)


def test_cambiar_destino_con_valores_raros_queda_citado():
    nuevo = {"ct": 118, "servicio": "litellm", "formato": "fichero", "fichero": "/root/a b.txt",
             "modo": "0600", "dueno": "app"}
    texto = MT.cambiar_destino(MAPA, "litellm_master", 0, nuevo)
    assert yaml.safe_load(texto)["services"]["litellm_master"]["destinos"][0] == nuevo
