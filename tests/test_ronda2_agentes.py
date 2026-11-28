"""Ronda 2 (revisión final de 0.2.0): el hash sin oráculo (N1), el mismo trabajo en disco con y sin valor (N2),
el bloqueo que cuenta aunque el testigo calle (N6), el tope por testigo (N7), la topología sin mayúsculas ni
ceros (N8) y el detalle de la rotación sin la huella (N5)."""
import json

import pytest

from boveda import agentes as AG
from boveda import registros
from boveda.config import ErrorConfig, agentes_prohibidos
from conftest_agentes import VALORES_VAULT
from test_agentes_web import aprobar, owner  # noqa: F401  (fixtures y ayudas de la pantalla del dueño)
from test_api_agentes import BASE, _ref, almacen, api, tokens  # noqa: F401


def _cuerpo(ruta="/opt/x/.env", motivo="motivo normal"):
    return {"tipo": "programa", "motivo": motivo,
            "datos": {"servicio": "x-svc", "ct": 230, "ruta": ruta, "variables": []}}


# ── N1: el hash no reconstruye el oráculo ───────────────────────────────────
def test_n1_dos_propuestas_identicas_no_tienen_el_mismo_hash(app_pimienta, tokens):
    hashes = [api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], _cuerpo()).get_json()["hash"]
              for _ in range(2)]
    assert hashes[0] != hashes[1]


def test_n1_el_hash_lleva_el_id_de_la_propuesta(app_pimienta, tokens, almacen):
    pid = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], _cuerpo()).get_json()["id"]
    p = almacen.propuesta(pid)
    assert AG.huella_propuesta(pid, p["tipo"], p["datos"], p["motivo"], almacen._clave_ids()) == p["hash"]
    assert AG.huella_propuesta("pr_otro", p["tipo"], p["datos"], p["motivo"], almacen._clave_ids()) != p["hash"]


# ── N2: el camino con valor y el sin valor hacen las mismas escrituras ──────
def test_n2_con_valor_y_sin_valor_escriben_lo_mismo(app_pimienta, tokens, almacen, monkeypatch):
    """Mide escrituras (no tiempos): cada escritura del almacén y de la auditoría, con su tamaño. Un valor
    del vault y un candidato de la misma longitud tienen que dar la misma lista."""
    v = VALORES_VAULT[0]
    registro = []
    guardar = AG.Almacen._guardar
    anadir = registros._anadir

    def g(self, d):
        registro.append(("almacen", len(json.dumps(d, ensure_ascii=False, indent=1))))
        return guardar(self, d)

    def a(fichero, linea):
        registro.append(("audit", len(linea)))
        return anadir(fichero, linea)
    monkeypatch.setattr(AG.Almacen, "_guardar", g)
    monkeypatch.setattr(registros, "_anadir", a)

    estado_inicial = almacen.fichero.read_text(encoding="utf-8")

    def prueba(cuerpo):
        # Cada camino parte del MISMO estado en disco (el almacén crece con cada propuesta).
        almacen.fichero.write_text(estado_inicial, encoding="utf-8")
        registro.clear()
        assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], cuerpo).status_code == 201
        return list(registro)
    # Un valor en el motivo y un valor en un campo de datos: los dos caminos escriben lo mismo.
    casos = [(_cuerpo(motivo="y" * len(v)), _cuerpo(motivo=v)),
             (_cuerpo(ruta="/opt/" + "y" * len(v) + "/.env"), _cuerpo(ruta="/opt/" + v + "/.env"))]
    for sin_valor_cuerpo, con_valor_cuerpo in casos:
        sin_valor = prueba(sin_valor_cuerpo)
        con_valor = prueba(con_valor_cuerpo)
        assert sin_valor == con_valor, (sin_valor, con_valor)


# ── N6: el bloqueo cuenta aunque el testigo calle ───────────────────────────
def test_n6_testigo_con_bloqueo_no_aprueba_aunque_no_haya_hecho_otra_peticion(app_pimienta, tokens, almacen, owner):
    pid = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], _cuerpo()).get_json()["id"]
    for _ in range(3):
        assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"],
                   _cuerpo(ruta="/opt/" + VALORES_VAULT[0] + "/.env")).status_code == 201
    # El testigo no ha vuelto a llamar: aún no está revocado, pero ya no se aprueba nada suyo.
    assert next(t for t in almacen.testigos() if t["nombre"] == "orquestador-motor")["revocado"] is None
    assert aprobar(owner, pid).status_code == 409
    assert almacen.propuesta(pid)["estado"] == "pendiente"


# ── N7: el tope de pendientes es por testigo, y los aciertos cuentan también en el tope ─
def test_n7_el_tope_de_pendientes_es_por_testigo(app_pimienta, tokens, almacen):
    otro, _ = almacen.crear_testigo("otro", "proponer")
    for i in range(AG.MAX_PENDIENTES):
        almacen.crear_propuesta(otro, "rotacion", {"secreto": "api_token"}, f"m{i}", valor=False, maximo=3)
    assert api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"], _cuerpo()).status_code == 201


def test_n7_en_el_tope_los_aciertos_siguen_contando(app_pimienta, tokens, almacen):
    propio = next(t for t in almacen.testigos() if t["nombre"] == "orquestador-motor")
    for i in range(AG.MAX_PENDIENTES):
        almacen.crear_propuesta(propio, "rotacion", {"secreto": "api_token"}, f"m{i}", valor=False, maximo=3)
    r = api(app_pimienta, "POST", BASE + "/propuestas", tokens["proponer"],
            _cuerpo(ruta="/opt/" + VALORES_VAULT[0] + "/.env"))
    assert r.status_code == 400                       # el tope lo rechaza...
    propio = next(t for t in almacen.testigos() if t["nombre"] == "orquestador-motor")
    assert propio["aciertos"] == 1                    # ...pero el acierto cuenta


# ── N8: la topología se compara en minúsculas y sin ceros a la izquierda ─────
def test_n8_la_lista_fija_va_en_minusculas_y_sin_ceros():
    assert agentes_prohibidos("NODO2, 111") == frozenset({"nodo2", "111"})
    with pytest.raises(ErrorConfig):
        agentes_prohibidos("0111")


def test_n8_la_topologia_va_en_minusculas_y_con_guest_canonico(tmp_path):
    (tmp_path / "boveda.yaml").write_text("topologia:\n  nodos: {230: NODO2}\n")
    topo = AG.topologia_de(tmp_path)
    assert topo["nodos"]["230"] == "nodo2"
    assert AG.ct_prohibido(230, {"a": {"ct": 230}}, frozenset({"nodo2"}), topo)
    (tmp_path / "boveda.yaml").write_text('topologia:\n  nodos: {"0111": nodo2}\n')
    assert AG.topologia_de(tmp_path) is None          # un guest con ceros no es un guest: no legible


# ── N5: la huella del valor nuevo no sale en la página de la rotación ───────
def test_n5_la_huella_no_sale_en_la_pagina_de_la_rotacion():
    from boveda.app import _sin_huella
    h = "0123456789"
    assert h not in _sin_huella(f"escrito, huella {h} y listo")
    assert h not in _sin_huella(f"valor {h}", (h,))
    assert _sin_huella("nada que ver") == "nada que ver"
