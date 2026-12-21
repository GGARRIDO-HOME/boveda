"""0.8.8: Diagnóstico dice lo que de verdad falta. Infrastructure sin cubrir es un aviso (la bóveda no tiene la clave
«infra»), las huellas se regeneran con un botón, el ensayo de un programa retirado no cuenta y los programas que nunca
se simularon salen como pendientes."""
import io
from contextlib import redirect_stdout

from boveda.motor import interpretes as I
from boveda.motor.vault import huellas_cli


class _Ind:
    def __init__(self, problemas):
        self.problemas, self.secretos, self.agujas = problemas, {"a": {}}, {}


def _comprobar(monkeypatch, problemas):
    monkeypatch.setattr(huellas_cli.huellas, "cargar_huellas", lambda: _Ind(problemas))
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = huellas_cli.comprobar()
    return rc, buf.getvalue()


def test_infrastructure_sin_cubrir_es_un_aviso(monkeypatch):
    rc, texto = _comprobar(monkeypatch, ["huellas.json no cubre infrastructure"])
    r = I.huellas_comprobar(texto, rc)
    assert rc == 0 and r["ok"] and r["secretos"] == 1 and r["problemas"] == []
    assert len(r["avisos"]) == 1 and "clave «infra»" in r["avisos"][0]


def test_otra_version_de_services_sigue_siendo_un_fallo(monkeypatch):
    rc, texto = _comprobar(monkeypatch, ["huellas.json es de otra versión de services: regenerar",
                                         "huellas.json no cubre infrastructure"])
    r = I.huellas_comprobar(texto, rc)
    assert rc == 1 and not r["ok"] and r["problemas"] == ["huellas.json es de otra versión de services: regenerar"]
    assert len(r["avisos"]) == 1


def test_services_sin_cubrir_no_es_un_aviso(monkeypatch):
    rc, _ = _comprobar(monkeypatch, ["huellas.json no cubre services"])
    assert rc == 1


def test_el_aviso_sale_en_diagnostico_sin_ponerlo_en_rojo(abierto, doble, monkeypatch):
    monkeypatch.setattr(doble, "huellas_comprobar", lambda: (None, {"ok": True, "secretos": 3, "problemas": [],
                                                                    "avisos": ["huellas.json no cubre infrastructure"]}))
    html = abierto.get("/salud").get_data(as_text=True)
    assert "no cubre infrastructure" in html and "Las huellas no están al día" not in html


def test_huellas_viejas_ofrecen_regenerarlas(abierto, doble):
    doble.fallar["huellas_comprobar"] = "huellas.json es de otra versión de services"
    html = abierto.get("/").get_data(as_text=True)                    # 0.8.14: en el Resumen, en Pendiente
    item = html.split('data-clave="huellas"', 1)[1].split("</li>", 1)[0]
    assert 'action="/salud/huellas"' in item and "Regenerar las huellas</button>" in item
    r = abierto.post("/salud/huellas", {})
    assert r.status_code == 302 and ("huellas_regenerar",) in doble.llamadas


def test_regenerar_huellas_que_falla_lo_dice(abierto, doble):
    doble.fallar["huellas_regenerar"] = "falta la pimienta"
    r = abierto.post("/salud/huellas", {})
    assert r.status_code == 409 and "falta la pimienta" in r.get_data(as_text=True)


def test_regenerar_huellas_sin_desbloquear_no_llama_al_motor(nav, doble):
    nav.get("/salud")
    r = nav.post("/salud/huellas", {})
    assert r.status_code in (302, 403) and ("huellas_regenerar",) not in doble.llamadas


def test_el_ensayo_de_un_programa_retirado_no_cuenta(abierto, app):
    ens = app.extensions["boveda"]["ensayos"]
    ens.guardar(199, [{"ct": 199, "servicio": "preuba", "ruta": "/opt/prueba/.env", "veredicto": "PARCIAL",
                       "diff": [], "solo_ct": ["X"], "solo_tpl": [], "error": ""}])
    html = abierto.get("/salud").get_data(as_text=True)
    assert "preuba" not in html and "con cambios sin entregar" not in html


def test_los_programas_sin_simular_salen_como_pendientes(abierto):
    html = abierto.get("/").get_data(as_text=True)
    assert "2 servicio(s) sin simular nunca" in html and "tienda (201)" in html and "notas (202)" in html
    abierto.post("/entregar/ensayo", {"ct": "201"})
    abierto.post("/entregar/ensayo", {"ct": "202"})
    html = abierto.get("/").get_data(as_text=True)
    assert "sin simular nunca" not in html


# ── 0.8.10 ─────────────────────────────────────────────────────────────────────────────────────

def test_simular_los_pendientes_de_una_vez(abierto, doble):
    html = abierto.get("/").get_data(as_text=True)
    assert "Simular los pendientes</button>" in html
    r = abierto.post("/salud/simular", {})
    assert r.status_code == 302 and r.headers["Location"].endswith("/#pendiente")
    assert ("ensayo", 201) in doble.llamadas and ("ensayo", 202) in doble.llamadas
    assert "sin simular nunca" not in abierto.get("/").get_data(as_text=True)


def test_simular_los_pendientes_no_repite_los_ya_simulados(abierto, doble):
    doble.solo_ct = {}                   # 0.8.12: uno que no salió alineado sí se repite (test_0812_pendientes)
    abierto.post("/entregar/ensayo", {"ct": "201"})
    antes = doble.llamadas.count(("ensayo", 201))
    abierto.post("/salud/simular", {})
    assert doble.llamadas.count(("ensayo", 201)) == antes and ("ensayo", 202) in doble.llamadas


def test_simular_los_pendientes_sin_desbloquear_no_llama_al_motor(nav, doble):
    nav.get("/salud")
    r = nav.post("/salud/simular", {})
    assert r.status_code in (302, 403) and not [x for x in doble.llamadas if x[0] == "ensayo"]


def test_el_nodo_tiene_el_boton_del_inventario(abierto, estado, doble):
    from boveda import nodos_conexion as NC
    NC.guardar(estado, "pve", "192.0.2.10", 22, "ssh-ed25519", "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl")
    html = abierto.get("/nodos/pve").get_data(as_text=True)
    assert 'action="/nodos/pve/inventario"' in html and "Actualizar la lista de CT y VM</button>" in html
