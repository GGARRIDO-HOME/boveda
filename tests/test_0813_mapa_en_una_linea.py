"""0.8.13: «Retirar programa» y «Mover de CT» con el mapa escrito como el de verdad: despliegues en una línea
(`  dashboard-v2:       {ct: 121, env: …}`), listas de destinos en una línea y elementos `- {ct: …}`. Antes los
tres casos acababan en EdicionImposible: al retirar el Dashboard (CT 121) hubo que editar el mapa a mano."""
import pytest
import yaml

from boveda import mapa_texto as MT

MAPA = """# cabecera
services:
  compartido:
    rotacion: interna   # se queda
    destinos:
      - {ct: 118, servicio: litellm, var: KEY}
      - {ct: 121, servicio: dash, var: LLM_KEY}
  solo_dash:
    rotacion: interna
    destinos: [{ct: 121, servicio: dash, var: JWT_SECRET}]
  dos_en_linea:
    rotacion: interna
    destinos: [{ct: 121, servicio: dash, var: A}, {ct: 142, servicio: panel, var: A}]
despliegues:
  litellm:            {ct: 118, env: /opt/litellm/.env}
  dash:               {ct: 121, env: /opt/dash/.env, unidad: dash-api}
  panel:              {ct: 142, env: /opt/panel/secretos.env}   # el panel
"""


def test_retirar_un_programa_escrito_en_una_linea():
    nuevo = MT.retirar_programa(MAPA, "dash")
    m = yaml.safe_load(nuevo)
    assert set(m["despliegues"]) == {"litellm", "panel"}
    assert m["services"]["compartido"]["destinos"] == [{"ct": 118, "servicio": "litellm", "var": "KEY"}]
    assert m["services"]["solo_dash"]["destinos"] == []
    assert m["services"]["dos_en_linea"]["destinos"] == [{"ct": 142, "servicio": "panel", "var": "A"}]
    assert "# se queda" in nuevo and "# el panel" in nuevo and "# cabecera" in nuevo
    assert "  litellm:            {ct: 118, env: /opt/litellm/.env}" in nuevo      # lo demás, tal cual


def test_mover_de_ct_un_programa_escrito_en_una_linea():
    nuevo = MT.cambiar_ct_programa(MAPA, "dash", 150)
    m = yaml.safe_load(nuevo)
    assert m["despliegues"]["dash"] == {"ct": 150, "env": "/opt/dash/.env", "unidad": "dash-api"}
    assert [d["ct"] for d in m["services"]["compartido"]["destinos"]] == [118, 150]
    assert m["services"]["solo_dash"]["destinos"] == [{"ct": 150, "servicio": "dash", "var": "JWT_SECRET"}]
    assert [d["ct"] for d in m["services"]["dos_en_linea"]["destinos"]] == [150, 142]


def test_fijar_una_clave_en_un_despliegue_de_una_linea():
    nuevo = MT.fijar_clave_despliegue(MAPA, "litellm", "unidad", "litellm")
    assert yaml.safe_load(nuevo)["despliegues"]["litellm"] == {"ct": 118, "env": "/opt/litellm/.env",
                                                               "unidad": "litellm"}


def test_anadir_y_cambiar_un_destino_de_una_lista_en_una_linea():
    t = MT.anadir_destino(MAPA, "solo_dash", {"ct": 142, "servicio": "panel", "var": "JWT_SECRET"})
    assert [d["ct"] for d in yaml.safe_load(t)["services"]["solo_dash"]["destinos"]] == [121, 142]
    t = MT.cambiar_destino(MAPA, "dos_en_linea", 0, None)
    assert yaml.safe_load(t)["services"]["dos_en_linea"]["destinos"] == [{"ct": 142, "servicio": "panel", "var": "A"}]


def test_una_linea_con_comentario_no_se_toca():
    with pytest.raises(MT.EdicionImposible):
        MT.retirar_programa(MAPA, "panel")              # su línea lleva «# el panel»
    t = MAPA.replace("destinos: [{ct: 121, servicio: dash, var: JWT_SECRET}]",
                     "destinos: [{ct: 121, servicio: dash, var: JWT_SECRET}]  # ojo")
    with pytest.raises(MT.EdicionImposible, match="una sola línea"):
        MT.retirar_programa(t, "dash")


def test_mover_un_destino_en_flujo_partido_en_dos_lineas():
    t = MAPA.replace("      - {ct: 121, servicio: dash, var: LLM_KEY}",
                     "      - {ct: 121, servicio: dash, var: URL,   # la URL entera\n"
                     "         plantilla: 'postgresql://u:{}@h/b'}")
    nuevo = MT.cambiar_ct_programa(t, "dash", 150)
    d = yaml.safe_load(nuevo)["services"]["compartido"]["destinos"][1]
    assert d == {"ct": 150, "servicio": "dash", "var": "URL", "plantilla": "postgresql://u:{}@h/b"}
    assert "# la URL entera" in nuevo
