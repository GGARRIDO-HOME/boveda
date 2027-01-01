"""0.7.2, «Explorar» e «Importar»: la operación `servicios` del receptor (boveda/conectores/orden_forzada.py), su
lectura en el transporte (operaciones.Orden.servicios, SshLibre), `explorar` del motor (boveda/motor/nodos.py), la
importación de un .env (boveda/motor/adopcion.py, `--importar`) y las páginas (boveda/app.py: Explorar, Importar,
Adoptar en un destino con nombre). Sin red: el receptor corre con `sh` en rutas temporales y la web con el doble."""
import io
import json
import os
import pathlib

import pytest

from boveda import destinos as DS
from boveda import infra as INF
from boveda.conectores import elegir
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.motor import adopcion as AD
from boveda.motor import huellas as H
from boveda.motor import nodos as MN

ED = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"


# ── el receptor: `servicios` ────────────────────────────────────────────────────────────────────────

def _salida(*lineas):
    return ("\n".join(lineas) + "\n").encode()


def test_servicios_de_valida_cada_campo():
    salida = _salida(
        "D\tweb\t/srv/web\t/srv/web/compose.yml\tweb-app-1",
        "D\tweb\t/srv/web\t/srv/web/compose.yml\tweb-db-1",
        "D\t\t\t\tsuelto",                                       # un contenedor sin compose
        "D\tMAL\t/srv/x\t/srv/x/compose.yml\tx",                # proyecto que no vale
        "D\tfuera\t/var/lib/fuera\t/var/lib/fuera/compose.yml\tf-1",
        "D\tclaves\t/home/ana/.ssh\t/home/ana/.ssh/compose.yml\tc-1",   # lista negra de una máquina
        "D\tclaves2\t/home/ana/.ssh\t/srv/c/compose.yml\tc-2",          # la carpeta vetada, el fichero no
        "D\trel\trelativa\trelativa/compose.yml\tr-1",
        "S\tcron.service",
        "S\tnginx.service",
        "S\t$(id).service",
        "S\tsocket.socket",
        "basura sin tabuladores")
    d = json.loads(of.servicios_de(salida, ["/srv"], maquina=True))
    assert [p["proyecto"] for p in d["compose"]] == ["fuera", "web"]
    web = d["compose"][1]
    assert web == {"proyecto": "web", "dir": "/srv/web", "ficheros": ["/srv/web/compose.yml"],
                   "contenedores": ["web-app-1", "web-db-1"], "dentro": True}
    assert d["compose"][0]["dentro"] is False
    assert d["systemd"] == ["cron.service", "nginx.service"]


def test_servicios_tiene_tope():
    lineas = [f"S\tu{i}.service" for i in range(of.MAX_SERVICIOS + 50)]
    assert len(json.loads(of.servicios_de(_salida(*lineas), ["/srv"]))["systemd"]) == of.MAX_SERVICIOS


@pytest.fixture
def maquina(tmp_path):
    """Una máquina con el receptor y un docker y un systemctl falsos en su PATH."""
    etc, srv, bin_ = tmp_path / "etc", tmp_path / "srv", tmp_path / "bin"
    for d in (etc, srv / "app", bin_):
        d.mkdir(parents=True)
    for d in (tmp_path, etc, srv, srv / "app"):
        os.chmod(d, 0o755)
    lim = {"version": 1, "modo": "maquina", "nodo": "vps-web", "raices": [str(srv)]}
    (etc / of.LIMITES_NOMBRE).write_text(json.dumps(lim))
    cfg = {"version": 1, "serie": 1, "nodo": "vps-web", "registro": str(srv / "registro.log"),
           "ruta_binarios": f"{bin_}:/usr/bin:/bin",
           "maquina": {"ficheros": {}, "directorios_compose": [], "unidades": [], "contenedores": {}, "postgres": {}}}
    (etc / "orden-forzada.json").write_text(json.dumps(cfg))
    (bin_ / "docker").write_text(f"#!/bin/sh\nprintf 'app\\t{srv}/app\\t{srv}/app/compose.yml\\tapp-web-1\\n'\n")
    (bin_ / "systemctl").write_text("#!/bin/sh\nprintf 'cron.service loaded active running Cron\\n'\n")
    for f in bin_.iterdir():
        f.chmod(0o755)
    for f in etc.iterdir():
        f.chmod(0o644)
    return {"srv": srv, "cfg": etc / "orden-forzada.json"}


def _orden(m, linea):
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": linea}, stdin=io.BytesIO(b""), stdout=out, stderr=err,
                 argv=[str(m["cfg"])])
    return rc, out.getvalue(), err.getvalue()


def test_el_receptor_lista_sus_servicios(maquina):
    rc, out, err = _orden(maquina, "servicios local")
    assert rc == 0, err
    d = json.loads(out)
    assert d["compose"][0]["proyecto"] == "app" and d["compose"][0]["dentro"] is True
    assert d["systemd"] == ["cron.service"]


def test_servicios_no_va_al_nodo_de_una_maquina(maquina):
    assert _orden(maquina, "servicios nodo")[0] != 0


def test_servicios_no_lleva_argumentos(maquina):
    assert _orden(maquina, "servicios local /etc")[0] != 0


def test_la_version_del_receptor_es_la_de_hoy():
    # 0.15.0: Kubernetes. Las máquinas que no lo usan siguen al día con la 0.9.10 (avisos_web.py).
    assert (of.VERSION_RECEPTOR, of.RECEPTOR_AL_DIA) == ("0.15.0", "0.9.10")     # 0.9.10: inventario con `fallos`, dar_acceso firmada; 0.9.3: catálogo de root; 0.9.2: firmada; 0.9.1: niveles y claves_listar; 0.9.0: entrada en un nodo (0.7.4: dar_acceso; 0.7.3: autorizar…)


# ── el transporte ───────────────────────────────────────────────────────────────────────────────────

def test_orden_servicios_vuelve_a_validar(monkeypatch):
    o = op.Orden({}, None)
    respuesta = {"compose": [{"proyecto": "web", "dir": "/srv/web", "ficheros": ["/srv/web/c.yml", "rel"],
                              "contenedores": ["web-1", "$(x)"], "dentro": True},
                             {"proyecto": "MAL", "dir": "/srv", "ficheros": [], "contenedores": [], "dentro": True},
                             {"proyecto": "otro", "dir": "/srv/o", "ficheros": [], "contenedores": [], "dentro": "si"}],
                 "systemd": ["cron.service", "x;rm"]}
    monkeypatch.setattr(o, "_correr", lambda *a: json.dumps(respuesta).encode())
    d = o.servicios(op.Lugar("vps-web", "local"))
    assert d == {"compose": [{"proyecto": "web", "dir": "/srv/web", "ficheros": ["/srv/web/c.yml"],
                              "contenedores": ["web-1"], "dentro": True}], "systemd": ["cron.service"]}
    monkeypatch.setattr(o, "_correr", lambda *a: b"no json")
    with pytest.raises(op.ComprobacionFallida):
        o.servicios(op.Lugar("vps-web", "local"))


def _libre(monkeypatch, respuesta=b"", rc=0):
    lanzado = []

    def correr(argv, entrada, tope, env=None, tiempo=None):
        lanzado.append(argv)
        return rc, respuesta, b"", False

    monkeypatch.setattr(of, "correr_con_tope", correr)
    c = op.Conexion(host="192.0.2.30", puerto=22, usuario="deploy", clave=pathlib.Path("/x/id"),
                    known_hosts=pathlib.Path("/x/kh"))
    return op.SshLibre({"libre": c}), lanzado


def test_explorar_en_modo_libre_usa_sus_raices_y_la_lista_negra(monkeypatch):
    libre, lanzado = _libre(monkeypatch, b"10 20 /srv/app/.env\n5 6 /home/ana/.ssh/id.key\n7 8 /etc/x.conf\n")
    assert libre.buscar(libre.lugar("libre")) == [("/srv/app/.env", 10, 20)]
    assert "/root" in lanzado[0][-1] and "/var/www" in lanzado[0][-1]
    with pytest.raises(op.OrdenRechazada):
        libre.leer_adoptar(libre.lugar("libre"), "/home/ana/.ssh/id_ed25519")
    with pytest.raises(op.OrdenRechazada):
        libre.leer_adoptar(libre.lugar("libre"), "/etc/shadow")
    with pytest.raises(op.OrdenRechazada):
        libre.leer_adoptar(libre.lugar("libre"), "/var/lib/app/.env")          # fuera de las raíces, no vetada
    libre, _ = _libre(monkeypatch, b"A=1\n")
    assert libre.leer_adoptar(libre.lugar("libre"), "/srv/app/.env") == b"A=1\n"


def test_servicios_en_modo_libre(monkeypatch):
    libre, _ = _libre(monkeypatch, b"D\tapp\t/srv/app\t/srv/app/compose.yml\tapp-1\nS\tcron.service\n")
    d = libre.servicios(libre.lugar("libre"))
    assert d["compose"][0]["proyecto"] == "app" and d["systemd"] == ["cron.service"]


# ── el motor: `explorar` ────────────────────────────────────────────────────────────────────────────

def test_nombres_de_env():
    texto = "# A=no\nDB_PASSWORD=x\nexport TOKEN=y\n  PUERTO = 80\nsin igual\nDB_PASSWORD=otra\nlower_case=1\n"
    assert MN.nombres_de_env(texto) == ["DB_PASSWORD", "TOKEN", "PUERTO", "lower_case"]
    assert MN.es_env("/srv/a/.env") and MN.es_env("/srv/a/prod.env") and MN.es_env("/srv/a/.env.prod")
    assert not MN.es_env("/srv/a/compose.yml") and not MN.es_env("/srv/a/environment")


class _Falso:
    def __init__(self, ficheros, contenidos, servicios=None):
        self.ficheros, self.contenidos, self._servicios = ficheros, contenidos, servicios
        self.leidos = []

    def servicios(self, lugar):
        if self._servicios is None:
            raise op.OrdenRechazada("operación desconocida")
        return self._servicios

    def buscar(self, lugar):
        return self.ficheros

    def leer_adoptar(self, lugar, ruta):
        self.leidos.append(ruta)
        if ruta not in self.contenidos:
            raise op.NoExiste(ruta)
        return self.contenidos[ruta]


def test_explorar_saca_nombres_y_nunca_valores():
    c = _Falso([("/srv/a/.env", 1, 2), ("/srv/a/compose.yml", 3, 4), ("/srv/b/.env", 5, 6)],
               {"/srv/a/.env": b"CLAVE=supersecreto\nPUERTO=80\n"},
               {"compose": [], "systemd": ["cron.service"]})
    d = MN.explorar(c, op.Lugar("vps-web", "local"))
    assert d["ficheros"] == [["/srv/a/.env", 1, 2, ["CLAVE", "PUERTO"]], ["/srv/a/compose.yml", 3, 4, None],
                             ["/srv/b/.env", 5, 6, None]]
    assert "supersecreto" not in json.dumps(d) and c.leidos == ["/srv/a/.env", "/srv/b/.env"]
    assert d["avisos"] == []


def test_explorar_con_un_receptor_viejo_avisa_y_sigue():
    c = _Falso([("/srv/a/.env", 1, 2)], {"/srv/a/.env": b"A=1\n"})
    d = MN.explorar(c, op.Lugar("vps-web", "local"))
    assert d["servicios"] == {"compose": [], "systemd": []} and "0.7.2" in d["avisos"][0]
    assert d["ficheros"][0][3] == ["A"]


def test_explorar_lee_un_numero_limitado_de_env():
    ficheros = [(f"/srv/a{i}/.env", 1, 1) for i in range(MN.MAX_ENV_LEIDOS + 5)]
    c = _Falso(ficheros, {f: b"A=1\n" for f, _, _ in ficheros}, {"compose": [], "systemd": []})
    MN.explorar(c, op.Lugar("vps-web", "local"))
    assert len(c.leidos) == MN.MAX_ENV_LEIDOS


def test_motor_explorar_en_destino_y_en_guest(monkeypatch, capsys):
    vistos = []

    class C(elegir.OrdenFirmada):
        def __init__(self):
            self.conexiones = {"nodo5": object(), "vps-web": object()}
            self.maquinas = {"vps-web"}
            self.libres = op.SshLibre({})

        def servicios(self, lugar):
            vistos.append(lugar)
            return {"compose": [], "systemd": []}

        def buscar(self, lugar):
            return []

    monkeypatch.setattr(elegir, "conector", lambda topo=None: C())
    assert MN.main(["explorar", "vps-web"]) == 0
    assert json.loads(capsys.readouterr().out)["ficheros"] == []
    assert MN.main(["explorar", "nodo5", "201"]) == 0
    capsys.readouterr()
    assert vistos == [op.Lugar("vps-web", "local"), op.Lugar("nodo5", "201")]
    assert MN.main(["explorar", "nodo5"]) == 2                  # en un nodo se explora un guest
    assert MN.main(["explorar", "vps-web", "201"]) == 2          # un destino no tiene guests
    assert MN.main(["buscar", "vps-web"]) == 2


# ── el motor: importar un .env ──────────────────────────────────────────────────────────────────────

ENV = ("# comentario\n\nDB_PASSWORD=\"uno dos\"\nPUERTO=8080\nAPI_TOKEN='tok'\nexport RARA=1\nVACIA=\n"
       "DOBLE=1\nDOBLE=2\nminus=1\nURL=http://x/?a=b\n")


def test_variables_de_env():
    vs = {v["nombre"]: v for v in AD.variables_de_env(ENV)}
    assert list(vs) == ["DB_PASSWORD", "PUERTO", "API_TOKEN", "RARA", "VACIA", "DOBLE", "minus", "URL"]
    assert vs["DB_PASSWORD"]["gestionable"] and vs["URL"]["gestionable"]
    assert not vs["RARA"]["gestionable"] and "export" in vs["RARA"]["motivo"]
    assert not vs["VACIA"]["gestionable"] and not vs["DOBLE"]["gestionable"] and not vs["minus"]["gestionable"]


def test_plantilla_importada_respeta_el_fichero():
    plantilla, valores = AD.plantilla_importada(ENV, {"DB_PASSWORD": "app_db_password", "API_TOKEN": "app_api_token"})
    assert plantilla == ENV.replace('DB_PASSWORD="uno dos"', 'DB_PASSWORD="${SECRET:app_db_password}"') \
        .replace("API_TOKEN='tok'", "API_TOKEN='${SECRET:app_api_token}'").replace("# comentario\n", "")
    assert valores == {"DB_PASSWORD": "uno dos", "API_TOKEN": "tok"}
    assert "uno dos" not in plantilla and "tok'" not in plantilla


@pytest.mark.parametrize("secretos", [{"RARA": "x"}, {"DOBLE": "x"}, {"VACIA": "x"}, {"NO_ESTA": "x"},
                                      {"PUERTO": "Mal-Nombre"}])
def test_plantilla_importada_se_niega(secretos):
    with pytest.raises(AD.NoSeImporta):
        AD.plantilla_importada(ENV, secretos)


def test_importar_declara_la_huella_que_la_captura_comprueba(monkeypatch):
    pim = b"pimienta"
    monkeypatch.setattr(H, "cargar_pimienta", lambda: pim)
    monkeypatch.setattr(AD, "_leer_env_entero", lambda ct, ruta: ENV)
    r = AD.importar_env({"ct": "vps-web", "ruta": "/srv/app/.env", "secretos": {"DB_PASSWORD": "db"}})
    assert r["ok"] and "uno dos" not in json.dumps(r)
    ok, forma = AD.coincide_huella(r["huellas"]["DB_PASSWORD"], AD.valor_env(ENV, "DB_PASSWORD"), pim)
    assert ok and forma == "hmac"
    sin = AD.importar_env({"ct": "vps-web", "ruta": "/srv/app/.env"})
    assert sin["ok"] and [v["nombre"] for v in sin["variables"]][:2] == ["DB_PASSWORD", "PUERTO"]
    assert "plantilla" not in sin


@pytest.mark.parametrize("pedido", [None, [], {"ct": "Mal", "ruta": "/srv/.env"}, {"ct": "1", "ruta": "rel"},
                                    {"ct": "1", "ruta": "/srv/.env", "secretos": {}},
                                    {"ct": "1", "ruta": "/srv/.env", "secretos": ["A"]}])
def test_importar_valida_la_peticion(pedido, monkeypatch):
    monkeypatch.setattr(AD, "_leer_env_entero", lambda ct, ruta: pytest.fail("no se lee nada"))
    assert AD.importar_env(pedido)["ok"] is False


def test_importar_sin_pimienta_no_declara_nada(monkeypatch):
    monkeypatch.setattr(H, "cargar_pimienta", lambda: None)
    monkeypatch.setattr(AD, "_leer_env_entero", lambda ct, ruta: ENV)
    r = AD.importar_env({"ct": "1", "ruta": "/srv/.env", "secretos": {"DB_PASSWORD": "db"}})
    assert r["ok"] is False and "pimienta" in r["motivo"]


def test_la_huella_de_captura_vale_para_un_destino_con_nombre(monkeypatch):
    monkeypatch.setattr(H, "cargar_pimienta", lambda: b"p")
    monkeypatch.setattr(AD, "capturar_una", lambda c: (c[0], "valor", c[-1], None))
    assert AD.huella_de_captura("vps-web", "/srv/a/.env", "A", "services")["ok"]
    assert not AD.huella_de_captura("Mal;x", "/srv/a/.env", "A", "services")["ok"]


# ── el árbol y la web ───────────────────────────────────────────────────────────────────────────────

def test_un_destino_sin_programas_esta_en_el_arbol():
    topo = {"nodos": {}, "defecto": None, "vms": set(), "maquinas": {}, "hosts": set()}
    a = INF.construir({}, topo, {}, [], {}, None, None,
                      {"vps-web": {"host": "192.0.2.20", "puerto": 22, "usuario": "root", "modo": "libre"}})
    m = a["maquinas"]["vps-web"]
    assert m["tipo"] == "Destino" and m["modo"] == "libre" and m["nodo"] is None and m in a["otras"]


def _destino(estado, nombre="vps-web", modo="restringido"):
    DS.guardar(estado, nombre, host="192.0.2.20", puerto=22, usuario="root", modo=modo, tipo="ssh-ed25519", blob=ED)


@pytest.fixture
def con_destino(abierto, estado, doble):
    _destino(estado)
    doble.ficheros_guest = [["/srv/app/.env", 120, 1764000000], ["/srv/app/compose.yml", 400, 1764000000]]
    doble.variables_guest = {"/srv/app/.env": ["DB_PASSWORD", "PUERTO", "API_TOKEN", "RARA"]}
    doble.env_guest = {"/srv/app/.env": "# de la app\nDB_PASSWORD=\"uno dos\"\nPUERTO=8080\nAPI_TOKEN='tok'\n"
                                        "export RARA=1\n"}
    return abierto


def test_explorar_un_destino(con_destino, doble):
    html = con_destino.get("/maquinas/vps-web").get_data(as_text=True)
    assert "Buscar en la máquina<small>" in html and "Máquina por SSH" in html
    r = con_destino.post("/maquinas/vps-web/explorar", {})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and ("nodo", "explorar", "vps-web") in doble.llamadas
    assert "vacio-web-1" in html and "cron.service" in html
    assert "/maquinas/vps-web/importar?ruta=/srv/app/.env" in html and "<code>DB_PASSWORD</code>" in html
    assert "/programas/nuevo?ct=vps-web&amp;ruta=/srv/app/compose.yml" in html


def test_explorar_descarta_nombres_raros(con_destino, doble):
    doble.variables_guest = {"/srv/app/.env": ["BIEN_TOKEN", "<script>", "x;rm"]}
    html = con_destino.post("/maquinas/vps-web/explorar", {}).get_data(as_text=True)
    assert "<code>BIEN_TOKEN</code>" in html and "&lt;script&gt;" not in html and "x;rm" not in html
    assert "1: <code>BIEN_TOKEN</code>" in html, "los nombres raros ni se cuentan"


def test_explorar_un_receptor_viejo_lo_dice(con_destino, doble):
    doble.avisos_exploracion = ["su receptor es anterior a la 0.7.2"]
    assert "anterior a la 0.7.2" in con_destino.post("/maquinas/vps-web/explorar", {}).get_data(as_text=True)


def test_explorar_lo_que_no_es_explorable_da_404(con_destino):
    assert con_destino.post("/maquinas/no-esta/explorar", {}).status_code == 404
    assert con_destino.post("/maquinas/Mal;x/explorar", {}).status_code == 404
    assert con_destino.post("/maquinas/201/explorar", {}).status_code == 404, "un CT sin nodo conectado no se explora"


def test_explorar_sin_desbloquear_no_llama_al_motor(nav, estado, doble):
    _destino(estado)
    nav.get("/salud")
    r = nav.post("/maquinas/vps-web/explorar", {})
    assert r.status_code in (302, 403) and not [x for x in doble.llamadas if x[:2] == ("nodo", "explorar")]


def test_la_pagina_de_importar_propone(con_destino, doble):
    html = con_destino.get("/maquinas/vps-web/importar?ruta=/srv/app/.env").get_data(as_text=True)
    assert 'value="app"' in html                                           # el servicio, por su carpeta
    assert '<option value="secreto" selected>secreto</option>' in html      # DB_PASSWORD y API_TOKEN
    assert 'name="accion_PUERTO"' in html and 'name="nombre_DB_PASSWORD" value="app_db_password"' in html
    assert "lleva «export»" in html and 'name="accion_RARA"' not in html
    assert "uno dos" not in html and "'tok'" not in html and "8080" not in html
    assert ("importar_env", "vps-web", "/srv/app/.env") in doble.llamadas


def vistas(nav, destino, ruta):
    """Las variables que enseñó la página de importar: el formulario las devuelve y se comprueba que son las mismas."""
    import re as _re
    html = nav.get(f"/maquinas/{destino}/importar?ruta={ruta}").get_data(as_text=True)
    m = _re.search(r'name="vistas" value="([^"]*)"', html)
    return m.group(1) if m else ""


def _importar(nav, **kw):
    datos = {"ruta": "/srv/app/.env", "servicio": "app", "reinicio": "compose", "unidad": "",
             "accion_DB_PASSWORD": "secreto", "nombre_DB_PASSWORD": "app_db_password", "modo_DB_PASSWORD": "externa",
             "accion_API_TOKEN": "secreto", "nombre_API_TOKEN": "app_api_token", "modo_API_TOKEN": "interna",
             "accion_PUERTO": "configuracion", **kw}
    datos.setdefault("vistas", vistas(nav, "vps-web", datos["ruta"]))
    return nav.post("/maquinas/vps-web/importar", datos)


def test_importar_un_env_de_punta_a_punta(con_destino, doble):
    r = _importar(con_destino)
    html = r.get_data(as_text=True)
    assert r.status_code == 200, html[-800:]
    mapa = doble.mapa()
    assert mapa["despliegues"]["app"] == {"ct": "vps-web", "env": "/srv/app/.env"}
    e = mapa["services"]["app_db_password"]
    assert e["rotacion"] == "externa" and e["captura"] == ["vps-web", "env_key", "/srv/app/.env", "DB_PASSWORD",
                                                           "services"]
    assert e["origen"]["ct"] == "vps-web" and len(e["origen"]["huella"]) == 16
    assert e["destinos"] == [{"ct": "vps-web", "servicio": "app", "var": "DB_PASSWORD"}]
    assert mapa["services"]["app_api_token"]["rotacion"] == "interna"
    tpl = doble.plantillas["app"]
    assert 'DB_PASSWORD="${SECRET:app_db_password}"' in tpl and "API_TOKEN='${SECRET:app_api_token}'" in tpl
    assert "PUERTO=8080" in tpl and "export RARA=1" in tpl and "uno dos" not in tpl
    assert ("capturar", "vps-web") in doble.llamadas
    assert "importado" in html and "Nada ha cambiado en la máquina" in html


def test_importar_si_la_captura_falla_no_queda_nada(con_destino, doble):
    antes = doble.mapa_texto()
    doble.fallar["capturar"] = "la huella no coincide"
    r = _importar(con_destino)
    assert r.status_code >= 400
    assert doble.mapa_texto() == antes and "app" not in doble.plantillas


@pytest.mark.parametrize("cambio, texto", [
    ({"accion_DB_PASSWORD": "configuracion", "accion_API_TOKEN": "configuracion"}, "al menos una"),
    ({"nombre_API_TOKEN": "app_db_password"}, "Dos variables"),
    ({"reinicio": ""}, "reiniciar"),
    ({"modo_DB_PASSWORD": "postgres"}, "Modo desconocido"),
    ({"servicio": "Mal"}, ""),
])
def test_importar_se_niega_antes_de_escribir(con_destino, doble, cambio, texto):
    antes = doble.mapa_texto()
    r = _importar(con_destino, **cambio)
    assert r.status_code >= 400 and texto in r.get_data(as_text=True)
    assert doble.mapa_texto() == antes and "app" not in doble.plantillas


def test_importar_una_variable_no_gestionable_como_secreto_se_niega(con_destino, doble):
    r = _importar(con_destino, accion_RARA="secreto", nombre_RARA="app_rara")
    assert r.status_code == 400 and "export" in r.get_data(as_text=True)


def test_importar_dos_veces_el_mismo_fichero_se_niega(con_destino, doble):
    assert _importar(con_destino).status_code == 200
    r = con_destino.get("/maquinas/vps-web/importar?ruta=/srv/app/.env")
    assert r.status_code == 400 and "ya es de un programa" in r.get_data(as_text=True)


def test_importar_un_nombre_que_ya_existe_se_niega(con_destino, doble):
    assert _importar(con_destino).status_code == 200
    doble.env_guest["/srv/otra/.env"] = "DB_PASSWORD=x\n"
    r = con_destino.post("/maquinas/vps-web/importar", {"ruta": "/srv/otra/.env", "servicio": "otra", "vistas": "DB_PASSWORD",
                                                        "reinicio": "ninguno", "accion_DB_PASSWORD": "secreto",
                                                        "nombre_DB_PASSWORD": "app_db_password"})
    assert r.status_code == 400 and "Ya hay un secreto" in r.get_data(as_text=True)


def test_adoptar_en_un_destino_con_nombre(con_destino, doble):
    assert _importar(con_destino).status_code == 200
    r = con_destino.get("/adoptar/vps-web")
    assert r.status_code == 200 and "Importar secretos detectados en vps-web" in r.get_data(as_text=True)
    assert con_destino.get("/adoptar/otra-maquina").status_code == 404
    assert "vps-web" in con_destino.get("/adoptar").get_data(as_text=True)


# ── `destino:` en el mapa: descartado, y se dice ────────────────────────────────────────────────────

def test_destino_en_el_mapa_se_rechaza_con_el_motivo():
    from boveda.motor import registro as R
    mapa = {"version": 1, "services": {"a": {"rotacion": "externa", "destinos": [
        {"destino": "vps-web", "servicio": "web", "var": "A"}]}}}
    problemas = R.validar(mapa)
    assert any("`destino:` no existe" in p and "`ct:`" in p for p in problemas)


# ── el aviso de las máquinas por migrar, en todas las páginas ───────────────────────────────────────

def test_el_aviso_de_por_migrar_sale_fuera_de_destinos(estado, doble, reloj, desbloqueo_simulado, tmp_path):
    from boveda.app import create_app
    from conftest import Navegador, hacer_config
    raiz = tmp_path / "datos"
    raiz.mkdir()
    (raiz / "boveda.yaml").write_text("topologia:\n  maquinas:\n    web1: {ssh: deploy@web1.ejemplo.org}\n"
                                      "    web2: {ssh: deploy@web2.ejemplo.org}\n    portatil: local\n")
    n = Navegador(create_app(hacer_config(estado, datos=raiz), motor=doble, reloj=reloj))
    n.get("/salud")
    assert "todavía por el SSH del sistema" not in n.get("/salud").get_data(as_text=True)    # sin desbloquear, nada
    n.desbloquear()
    html = n.get("/salud").get_data(as_text=True)
    assert "2 máquinas de boveda.yaml van todavía por el SSH del sistema" in html and "#por-migrar" in html
    assert "todavía por el SSH del sistema" not in n.get("/destinos").get_data(as_text=True)  # allí ya está la lista
    _destino(estado, "web1")
    assert "1 máquina de boveda.yaml va todavía" in n.get("/salud").get_data(as_text=True)
    _destino(estado, "web2")
    assert "todavía por el SSH del sistema" not in n.get("/salud").get_data(as_text=True)


# ── Ensayo real de la 0.7.2: buscar copias antes de rotar, en un destino ─────────────────────────────────────────

def _sha(v: str) -> str:
    import hashlib
    return hashlib.sha256(v.encode()).hexdigest()


class _TransporteConDestinos:
    """Como OrdenFirmada: un nodo y un destino restringido en `conexiones`, `maquinas` dice cuál es destino, y uno
    libre aparte. El inventario de un destino no existe (en la web salía «el inventario del nodo no tiene la forma
    esperada» y la rotación quedaba bloqueada)."""

    def __init__(self, casan):
        self.conexiones = {"nodo5": object(), "vps-web": object()}
        self.maquinas = {"vps-web"}
        self.libres = type("L", (), {"conexiones": {"libre": object()}})()
        self.casan, self.pedidos = casan, []

    def lugar(self, ct):
        s = str(ct)
        return op.Lugar(s, of.OBJETIVO_LOCAL) if s in ("vps-web", "libre") else op.Lugar("nodo5", s)

    def lugar_nodo(self, n):
        return op.Lugar(n, "nodo")

    def inventario_nodo(self, nodo):
        assert nodo == "nodo5", f"inventario pedido a un destino ({nodo})"
        return {"guests": [], "nivel": "", "fallos": []}

    def huellas_copias(self, lugar, huellas):
        assert lugar.nodo == "nodo5" or lugar.objetivo == of.OBJETIVO_LOCAL, lugar
        self.pedidos.append((lugar.nodo, lugar.objetivo))
        return [(h, d) for h, d in self.casan.get(lugar.nodo, []) if h in huellas], True


def test_buscar_copias_mira_los_destinos_como_maquinas():
    from boveda.motor import copias as CO
    t = _TransporteConDestinos({"vps-web": [(_sha("secreto-uno"), "/srv/app/.env")],
                                "libre": [(_sha("secreto-dos"), "/opt/x/.env")]})
    hall, sin = CO.buscar_por_orden(t, {"UNO": "secreto-uno", "DOS": "secreto-dos"})
    assert not sin, sin
    assert ("UNO", "vps-web:/srv/app/.env") in hall and ("DOS", "libre:/opt/x/.env") in hall
    assert ("vps-web", "local") in t.pedidos and ("libre", "local") in t.pedidos
    assert ("vps-web", "nodo") not in t.pedidos, "un destino no tiene «ficheros del nodo»"
    assert ("nodo5", "nodo") in t.pedidos


def test_una_copia_en_el_destino_declarado_no_es_sospechosa():
    from boveda.motor import copias as CO
    mapa = {"services": {"web_api": {"destinos": [{"ct": "vps-web", "fichero": "/srv/app/.env"}]}}}
    ok = CO.declarados(mapa, "WEB_API")
    ubic = "vps-web:/srv/app/.env"
    assert ubic.split(":")[0].replace("CT", "").replace("VM", "").split(" ")[0] in ok


def test_buscar_copias_en_modo_libre_compara_en_la_boveda(monkeypatch):
    import base64
    cosecha = (b"#F:/srv/app/.env\n" + base64.b64encode(b"API=secreto-largo-1\n") + b"\n"
               b"#F:/root/.ssh/.env\n" + base64.b64encode(b"secreto-largo-1\n") + b"\n"
               b"#F:/srv/otra/.env\n" + base64.b64encode(b"NADA=x\n") + b"\n")
    libre, lanzado = _libre(monkeypatch, cosecha)
    res, completo = libre.huellas_copias(libre.lugar("libre"), [_sha("secreto-largo-1")])
    assert res == [(_sha("secreto-largo-1"), "/srv/app/.env")] and completo
    orden = lanzado[0][-1]
    assert "#F:" in orden and "/root" in orden and "/var/www" in orden       # el guion de la cosecha, sus raíces


def test_el_receptor_de_una_maquina_no_mira_lo_vetado(maquina):
    srv = maquina["srv"]
    (srv / "app" / ".env").write_text("API=secreto-largo-1\n")
    vetada = srv / "u" / ".ssh"
    vetada.mkdir(parents=True)
    (vetada / ".env").write_text("API=secreto-largo-1\n")
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": "huellas_copias local"},
                 stdin=io.BytesIO((_sha("secreto-largo-1") + "\n").encode()), stdout=out, stderr=err,
                 argv=[str(maquina["cfg"])])
    assert rc == 0, err.getvalue()
    lineas = out.getvalue().decode().splitlines()
    assert f"{_sha('secreto-largo-1')} {srv}/app/.env" in lineas
    assert not any(".ssh" in l for l in lineas), lineas


# ── 0.7.2: `vivo`, lo que el verificador necesita, solo de lo que dice la configuración firmada ─────────────────────

@pytest.fixture
def maquina_viva(maquina):
    srv = maquina["srv"]
    (srv / "app" / ".env").write_text("API=1\n")
    cfg = json.loads(maquina["cfg"].read_text())
    cfg["maquina"].update({"ficheros": {f"{srv}/app/.env": "0600"}, "directorios_compose": [f"{srv}/app"],
                           "unidades": ["app", "parada"]})
    maquina["cfg"].write_text(json.dumps(cfg))
    bin_ = pathlib.Path(cfg["ruta_binarios"].split(":")[0])
    (bin_ / "docker").write_text(f"""#!/bin/sh
case "$1 $2" in
  "ps -q") printf 'aaa111\\nbbb222\\n' ;;
  "inspect --format")
    case "$4" in
      aaa111) printf '%s\\n' '{{"n":"/app-web-1","d":"{srv}/app","e":["API=valor-vivo","OTRA=no-pedida","PATH=/bin"]}}' ;;
      bbb222) printf '%s\\n' '{{"n":"/ajeno-1","d":"/opt/ajeno","e":["API=de-otro"]}}' ;;
    esac ;;
esac
""")
    (bin_ / "systemctl").write_text("""#!/bin/sh
case "$1" in
  is-active) [ "$3" = "app" ] ;;
  show) printf 'Thu 2026-12-17 10:00:00 UTC\\n' ;;
esac
""")
    for f in bin_.iterdir():
        f.chmod(0o755)
    return maquina


def _orden_con(m, linea, entrada):
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": linea}, stdin=io.BytesIO(entrada), stdout=out, stderr=err,
                 argv=[str(m["cfg"])])
    return rc, out.getvalue(), err.getvalue()


def test_vivo_da_solo_lo_de_la_configuracion_y_lo_pedido(maquina_viva):
    rc, out, err = _orden_con(maquina_viva, "vivo local", b"API\nNO_ESTA\n")
    assert rc == 0, err
    d = op.vivo_valido(out, {"API", "NO_ESTA"})
    assert d["contenedores"] == [{"nombre": "app-web-1", "entorno": {"API": "valor-vivo"}}], "ni lo ajeno ni lo no pedido"
    crudo = json.loads(out)
    assert [set(c["entorno"]) for c in crudo["contenedores"]] == [{"API"}], "lo no pedido no sale del receptor"
    assert isinstance(d["unidades"]["app"], int) and d["unidades"]["parada"] is None, "una unidad parada no cuenta"
    assert isinstance(d["ficheros"][f"{maquina_viva['srv']}/app/.env"], int)


@pytest.mark.parametrize("entrada", [b"", b"API;rm\n", b"A\n" * 600])
def test_vivo_sin_nombres_validos_se_rechaza(maquina_viva, entrada):
    rc, out, _ = _orden_con(maquina_viva, "vivo local", entrada)
    assert rc != 0 and not out


def test_vivo_necesita_la_configuracion_firmada(maquina):
    cfg = json.loads(maquina["cfg"].read_text())
    del cfg["maquina"]
    maquina["cfg"].write_text(json.dumps(cfg))
    rc, out, _ = _orden_con(maquina, "vivo local", b"API\n")
    assert rc != 0 and not out


def test_vivo_valido_no_se_cree_lo_que_llega():
    raro = json.dumps({"contenedores": [{"nombre": "x;y", "entorno": {"API": "dg=="}},
                                        {"nombre": "ok", "entorno": {"API": "no-base64!", "OTRA": "dg=="}}],
                       "unidades": {"bien": 5, "mal;": 1, "neg": -1}, "ficheros": {"relativa": 1, "/a/b": None}})
    d = op.vivo_valido(raro.encode(), {"API"})
    assert d["contenedores"] == [{"nombre": "ok", "entorno": {}}]
    assert d["unidades"] == {"bien": 5} and d["ficheros"] == {"/a/b": None}
    with pytest.raises(op.ComprobacionFallida):
        op.vivo_valido(b"no es json", {"API"})


def test_vivo_en_modo_libre_mira_todo_y_lo_que_pide_el_cliente(monkeypatch):
    linea = '{"n":"/x-1","d":"/srv/x","e":["API=v","OTRA=o"]}'
    libre, lanzado = _libre(monkeypatch, f"C\t{linea}\nU\tapp\t100\nF\t/srv/x/.env\t200\n".encode())
    d = libre.vivo(libre.lugar("libre"), ["API"], ["app", "mal;"], ["/srv/x/.env", "/root/.ssh/id"])
    assert d == {"contenedores": [{"nombre": "x-1", "entorno": {"API": "v"}}], "unidades": {"app": 100},
                 "ficheros": {"/srv/x/.env": 200}}
    orden = lanzado[0][-1]
    assert "mal;" not in orden and "/root/.ssh/id" not in orden


def test_orden_firmada_manda_vivo_de_un_libre_por_ssh(monkeypatch):
    t = elegir.OrdenFirmada.__new__(elegir.OrdenFirmada)
    llamado = []
    t.libres = type("L", (), {"conexiones": {"libre": object()},
                              "vivo": lambda self, *a: llamado.append(a) or {"ok": 1}})()
    assert t.vivo(op.Lugar("libre", "local"), ["API"], ["u"], ["/f"]) == {"ok": 1}
    assert llamado == [(op.Lugar("libre", "local"), ["API"], ["u"], ["/f"])]


def test_orden_firmada_no_tapa_la_operacion_estado(tmp_path, monkeypatch):
    """Ensayo real de la 0.7.2: `self.estado` (la carpeta) tapaba `estado(lugar, unidad)`, y el healthcheck de un
    servicio de systemd por la orden forzada reventaba con «'PosixPath' object is not callable». Desde la 0.5."""
    from boveda.motor import datos as D
    t = elegir.OrdenFirmada({}, D.Topologia(), tmp_path)
    assert t.ruta_estado == tmp_path
    llamado = []
    monkeypatch.setattr(op.Orden, "_correr", lambda self, lugar, o, args, e, tope: llamado.append((o, args)) or b"active\n")
    assert t.estado(op.Lugar("nodo5", "201"), "app") == "active"
    assert llamado == [("estado", ["app"])]
