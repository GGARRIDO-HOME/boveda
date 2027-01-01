"""0.5: la web pide a cada nodo sus CT y VM (inventario) y los enseña aunque no tengan programas; desde una máquina se
buscan sus ficheros con secretos (solo nombres) y se crea un programa con uno de ellos."""
import json

from boveda import infra as INF
from boveda import nodos_conexion as NC
from boveda.motor import nodos as MN
from test_infra import _con_topologia

BLOB = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"


def _conectado(tmp_path, estado, doble, reloj):
    nav = _con_topologia(tmp_path, estado, doble, reloj, "topologia: {}\n")
    NC.guardar(estado, "nodo5", "192.0.2.5", 22, "ssh-ed25519", BLOB)
    return nav


def test_comprobar_guarda_el_inventario_y_el_arbol_lo_ensena(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    nav = _conectado(tmp_path, estado, doble, reloj)
    # 0.8.14 (A7): sin inventario (o con uno de más de un día), abrir Infraestructura ya lo pide al nodo.
    assert "CT 205" in nav.get("/infraestructura").get_data(as_text=True)
    NC.guardar_inventario(estado, "nodo5", [], "2099-01-01T00:00:00+00:00")
    assert "CT 205" not in nav.get("/infraestructura").get_data(as_text=True)
    r = nav.post("/nodos/nodo5/comprobar", {"volver": "nodo"})
    assert r.status_code == 200 and "3 CT y 2 VM" in r.get_data(as_text=True)
    assert ("nodo", "inventario", "nodo5") in doble.llamadas
    html = nav.get("/infraestructura").get_data(as_text=True)
    assert 'href="/maquinas/205"' in html and "máquinas sin servicios" in html
    assert 'href="/maquinas/140"' not in html                       # el CT de la bóveda está excluido
    assert "VM 130" in html and "VM 100" in html and "falta el agente" in html
    assert "CT 201" in html and "tienda" in html                     # el de siempre, con su nombre


def test_actualizar_el_inventario_a_mano(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    nav = _conectado(tmp_path, estado, doble, reloj)
    r = nav.post("/nodos/nodo5/inventario", {"volver": "nodo"})
    assert r.status_code == 200 and NC.cargar_inventario(estado)["nodo5"]["guests"]


def test_una_vm_sin_agente_explica_como_conectarla(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    nav = _conectado(tmp_path, estado, doble, reloj)
    nav.post("/nodos/nodo5/inventario", {})
    html = nav.get("/maquinas/100").get_data(as_text=True)
    assert "agente de QEMU" in html and "Reinicia la VM" in html


def test_buscar_ficheros_y_crear_el_programa(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    nav = _conectado(tmp_path, estado, doble, reloj)
    nav.post("/nodos/nodo5/inventario", {})
    html = nav.get("/maquinas/205").get_data(as_text=True)
    assert "Buscar en la máquina<small>" in html and "Comparar ahora</button>" not in html
    r = nav.post("/maquinas/205/buscar", {})
    html = r.get_data(as_text=True)
    # 0.7.2: «Buscar» es «Explorar»: también los servicios y los nombres de las variables de cada .env.
    assert r.status_code == 200 and ("nodo", "explorar", "nodo5", "205") in doble.llamadas
    assert "/opt/vacio/.env" in html and "ningún valor" in html
    assert "/maquinas/205/importar?ruta=/opt/vacio/.env" in html
    assert "/programas/nuevo?ct=205&amp;ruta=/opt/vacio/docker-compose.yml" in html
    nuevo = nav.get("/programas/nuevo?ct=205&ruta=/opt/vacio/.env").get_data(as_text=True)
    assert 'value="/opt/vacio/.env"' in nuevo
    assert 'value="/opt/x;rm"' not in nav.get("/programas/nuevo?ruta=/opt/x;rm").get_data(as_text=True)


def test_buscar_descarta_lo_raro_que_devuelva_el_motor(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    nav = _conectado(tmp_path, estado, doble, reloj)
    nav.post("/nodos/nodo5/inventario", {})
    doble.ficheros_guest = [["/opt/a/.env", 1, 1], ["relativa/.env", 1, 1], ["/opt/x'$(id)", 1, 1], ["/opt/b", "x", 1]]
    html = nav.post("/maquinas/205/buscar", {}).get_data(as_text=True)
    assert "/opt/a/.env" in html and "relativa" not in html and "$(id)" not in html and "/opt/b<" not in html


def test_sin_desbloquear_no_se_busca(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    from boveda.app import create_app
    from conftest import Navegador, hacer_config
    NC.guardar(estado, "nodo5", "192.0.2.5", 22, "ssh-ed25519", BLOB)
    nav = Navegador(create_app(hacer_config(estado), motor=doble, reloj=reloj))
    nav.get("/salud")
    r = nav.post("/maquinas/201/buscar", {})
    assert r.status_code in (302, 403) and not [x for x in doble.llamadas if x[:2] in (("nodo", "buscar"),
                                                                                         ("nodo", "explorar"))]


def test_el_inventario_guardado_se_limpia(tmp_path):
    NC.guardar_inventario(tmp_path, "nodo5", [{"id": "201", "tipo": "ct", "nombre": "<b>", "estado": "running",
                                            "permitido": True},
                                           {"id": "x", "tipo": "ct", "permitido": True},
                                           {"id": "130", "tipo": "vm", "permitido": True, "agente": "raro"}], "ahora")
    g = NC.cargar_inventario(tmp_path)["nodo5"]["guests"]
    assert [x["id"] for x in g] == ["201", "130"] and g[0]["nombre"] == "" and g[1]["agente"] == "no"
    (tmp_path / NC.INVENTARIO).write_text("no json")
    assert NC.cargar_inventario(tmp_path) == {}


def test_el_arbol_usa_el_tipo_real_del_inventario():
    topo = {"nodos": {}, "defecto": None, "vms": set(), "maquinas": {}, "hosts": set()}
    inv = {"nodo5": {"guests": [{"id": "130", "tipo": "vm", "nombre": "pdm", "estado": "running", "permitido": True,
                              "agente": "responde"}]}}
    a = INF.construir({"x": {"ct": 130, "env": "/opt/x/.env"}}, topo, {"nodo5": {}}, [], {}, None, inv)
    m = a["maquinas"]["130"]
    assert m["tipo"] == "VM" and m["texto"] == "VM 130" and m["nombre"] == "pdm" and m["programas"]


def test_motor_nodos_inventario_y_buscar(monkeypatch, capsys):
    from boveda.conectores import elegir, operaciones as op

    class C(elegir.OrdenFirmada):
        def __init__(self):
            self.conexiones = {"nodo5": object()}

        def inventario_nodo(self, nodo):          # 0.9.1: con el nivel del nodo
            return {"guests": [{"id": "201", "tipo": "ct", "nombre": "a", "estado": "running", "permitido": True}],
                    "nivel": "secretos"}

        def buscar(self, lugar):
            assert lugar == op.Lugar("nodo5", "201")
            return [("/opt/a/.env", 10, 20)]

    monkeypatch.setattr(elegir, "conector", lambda topo=None: C())
    assert MN.main(["inventario", "nodo5"]) == 0
    assert json.loads(capsys.readouterr().out)["guests"][0]["id"] == "201"
    assert MN.main(["buscar", "nodo5", "201"]) == 0
    assert json.loads(capsys.readouterr().out)["ficheros"] == [["/opt/a/.env", 10, 20]]
    assert MN.main(["buscar", "nodo5", "x"]) == 2 and MN.main(["inventario", "nodo5", "1"]) == 2


def test_crear_un_programa_sin_variables_para_adoptar_su_fichero(abierto, doble):
    """«Crear un programa con este fichero»: sin variables; después el ensayo enseña las del CT y se adoptan."""
    r = abierto.post("/programas/nuevo", {"servicio": "vacio", "ct": "205", "ruta": "/opt/vacio/.env",
                                          "reinicio": "ninguno"})
    assert r.status_code in (200, 302), r.get_data(as_text=True)[-600:]
    assert doble.mapa()["despliegues"]["vacio"]["env"] == "/opt/vacio/.env"


def test_buscar_no_ofrece_las_copias_que_deja_la_boveda(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    """0.5.2, prueba en nodo5: tras entregar, «Buscar» ofrecía /opt/prueba/.env.bak-20261126-213642 para adoptar."""
    nav = _conectado(tmp_path, estado, doble, reloj)
    nav.post("/nodos/nodo5/inventario", {})
    doble.ficheros_guest = [["/opt/a/.env", 1, 1], ["/opt/a/.env.bak-20261126-213642", 1, 1], ["/opt/a/.env.bak", 1, 1]]
    html = nav.post("/maquinas/205/buscar", {}).get_data(as_text=True)
    assert ".bak-20261126-213642" not in html and "/opt/a/.env.bak" in html     # una .bak a mano sí sale
