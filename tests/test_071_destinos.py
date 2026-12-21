"""0.7.1, «Destinos»: lo guardado (boveda/destinos.py), el programa de alta (boveda/destinos_alta.py), el transporte
(boveda/conectores/elegir.py, operaciones.SshLibre), la configuración de una máquina (operaciones.construir), la
topología (datos.con_destinos), la herramienta del motor (motor/nodos.py) y la página (boveda/destinos_web.py).
Sin red: ssh-keyscan y ssh son dobles."""
import base64
import hashlib
import json
import pathlib
import re

import pytest

from boveda import destinos as DS
from boveda import destinos_alta as DA
from boveda import nodos_conexion as NC
from boveda.conectores import elegir
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.motor import datos as D
from boveda.motor import nodos as MN

ED = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
OTRA = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))).decode()
FIRMA = f"ssh-ed25519 {OTRA}"
CLAVE = f"ssh-ed25519 {ED}"


def _alta(estado, nombre="vps-web", modo="restringido", usuario="root", host="192.0.2.20", puerto=22, blob=ED):
    DS.guardar(estado, nombre, host=host, puerto=puerto, usuario=usuario, modo=modo, tipo="ssh-ed25519", blob=blob)


# ── lo guardado ─────────────────────────────────────────────────────────────────────────────────────

def test_guardar_cargar_y_quitar(tmp_path):
    _alta(tmp_path)
    _alta(tmp_path, "otra", modo="libre", usuario="deploy", host="192.0.2.21", puerto=2222, blob=OTRA)
    assert DS.cargar(tmp_path) == {
        "vps-web": {"host": "192.0.2.20", "puerto": 22, "usuario": "root", "modo": "restringido"},
        "otra": {"host": "192.0.2.21", "puerto": 2222, "usuario": "deploy", "modo": "libre"}}
    kh = (tmp_path / DS.KNOWN_HOSTS).read_text().splitlines()
    assert f"192.0.2.20 ssh-ed25519 {ED}" in kh and f"[192.0.2.21]:2222 ssh-ed25519 {OTRA}" in kh
    assert DS.quitar(tmp_path, "vps-web")["host"] == "192.0.2.20"
    assert list(DS.cargar(tmp_path)) == ["otra"] and all("192.0.2.20" not in x for x in
                                                        (tmp_path / DS.KNOWN_HOSTS).read_text().splitlines())
    assert DS.quitar(tmp_path, "nada") is None


@pytest.mark.parametrize("kw", [{"nombre": "Mal"}, {"nombre": "local"}, {"nombre": "a.b"}, {"host": "-oProxy=x"},
                                {"puerto": 0}, {"usuario": "deploy"}, {"modo": "otro"}])
def test_lo_que_no_vale_no_se_guarda(tmp_path, kw):
    with pytest.raises(DS.ErrorDestinos):
        _alta(tmp_path, **kw)
    assert not (tmp_path / DS.FICHERO).exists()


@pytest.mark.parametrize("contenido", ["no json", '{"version": 2, "destinos": {}}',
                                       '{"version": 1, "destinos": {"a": {"host": "h", "puerto": 22}}}',
                                       '{"version": 1, "destinos": {"a": {"host": "h", "puerto": 22, "usuario": "x",'
                                       ' "modo": "restringido"}}}'])
def test_un_fichero_raro_falla_cerrado(tmp_path, contenido):
    (tmp_path / DS.FICHERO).write_text(contenido)
    with pytest.raises(DS.ErrorDestinos):
        DS.cargar(tmp_path)
    assert DS.cargar_seguro(tmp_path) == {}


def test_raices(tmp_path):
    assert DS.validar_raices("/srv, /opt/app /srv/") == ["/opt/app", "/srv"]
    for malo in ("", "/etc", "/root", "srv", "/home/ana/.ssh"):
        with pytest.raises(DS.ErrorDestinos):
            DS.validar_raices(malo)


def test_ip_hacia_sin_abrir_sockets(monkeypatch):
    import subprocess
    pedidas = []

    def correr(argv, **kw):
        pedidas.append(argv)
        salidas = {"getent": "192.0.2.9      STREAM vps.ejemplo\n",
                   "ip": "192.0.2.9 via 192.0.2.1 dev eth0 src 192.0.2.50 uid 1000 \\    cache\n"}
        return subprocess.CompletedProcess(argv, 0, salidas[argv[0]], "")
    monkeypatch.setattr(subprocess, "run", correr)
    assert DS.ip_hacia("vps.ejemplo") == "192.0.2.50"
    assert pedidas == [["getent", "ahosts", "--", "vps.ejemplo"], ["ip", "-o", "route", "get", "192.0.2.9"]]
    pedidas.clear()
    assert DS.ip_hacia("192.0.2.9") == "192.0.2.50" and pedidas[0][0] == "ip", "una IP no se resuelve"
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 2, "", ""))
    assert DS.ip_hacia("nadie.ejemplo") == ""
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "x src 1;id\n", ""))
    assert DS.ip_hacia("192.0.2.9") == "", "lo que no es una IP no se devuelve"


def test_un_alta_vale_una_vez_y_caduca(tmp_path):
    datos = dict(nombre="vps-web", host="192.0.2.20", puerto=22, usuario="root", modo="restringido",
                 raices=["/srv"], ip="192.0.2.5", sha="a" * 64)
    codigo = DS.preparar_alta(tmp_path, 1000.0, **datos)
    assert codigo not in (tmp_path / DS.ALTAS).read_text(), "se guarda la huella del código, no el código"
    assert DS.tomar_alta(tmp_path, codigo, 1001.0)["sha"] == "a" * 64
    assert DS.tomar_alta(tmp_path, codigo, 1001.0) is None, "un solo uso"
    codigo = DS.preparar_alta(tmp_path, 1000.0, **datos)
    assert DS.tomar_alta(tmp_path, codigo, 1000.0 + DS.VIDA_ALTA + 1) is None, "caduca"
    assert DS.tomar_alta(tmp_path, "no/vale", 1000.0) is None


def test_una_nueva_alta_del_mismo_destino_sustituye_a_la_anterior(tmp_path):
    datos = dict(nombre="vps-web", host="h", puerto=22, usuario="root", modo="restringido", raices=["/srv"],
                 ip="192.0.2.5", sha="a" * 64)
    viejo = DS.preparar_alta(tmp_path, 1000.0, **datos)
    nuevo = DS.preparar_alta(tmp_path, 1000.0, **datos)
    assert DS.tomar_alta(tmp_path, viejo, 1000.0) is None and DS.tomar_alta(tmp_path, nuevo, 1000.0)


def test_tope_de_altas(tmp_path):
    for i in range(DS.TOPE_ALTAS):
        DS.preparar_alta(tmp_path, 1000.0, nombre=f"d{i}", host="h", puerto=22, usuario="root", modo="libre",
                         raices=[], ip="192.0.2.5", sha="a" * 64)
    with pytest.raises(DS.ErrorDestinos, match="demasiadas"):
        DS.preparar_alta(tmp_path, 1000.0, nombre="otra", host="h", puerto=22, usuario="root", modo="libre",
                         raices=[], ip="192.0.2.5", sha="a" * 64)


# ── el programa de alta ─────────────────────────────────────────────────────────────────────────────

def _programa(**kw):
    base = dict(nombre="vps-web", modo="restringido", ip="192.0.2.5", raices=["/srv"], clave_pub=CLAVE,
                firmante_pub=FIRMA)
    return DA.programa(**{**base, **kw})


def test_el_programa_es_determinista_y_lleva_las_fuentes_de_esta_version():
    p = _programa()
    assert p == _programa() and DA.huella(p) == hashlib.sha256(p).hexdigest()
    espacio: dict = {}
    exec(compile(p, "boveda-alta", "exec"), espacio)            # solo define; no ejecuta main
    for nombre in DA.FUENTES:
        assert base64.b64decode(espacio["FUENTES"][nombre]) == (pathlib.Path(of.__file__).parent / nombre).read_bytes()
    assert espacio["NOMBRE"] == "vps-web" and espacio["RAICES"] == ["/srv"] and espacio["CLAVE_BOVEDA"] == CLAVE
    assert b"PRIVATE" not in p and b"AGE-SECRET" not in p
    assert _programa(raices=["/opt"]) != p


@pytest.mark.parametrize("kw", [{"nombre": "Mal"}, {"modo": "x"}, {"ip": "1.2.3.4; rm"}, {"raices": []},
                                {"raices": ["/etc"]}, {"clave_pub": "ssh-ed25519 x\ny"}, {"firmante_pub": ""}])
def test_el_programa_valida_lo_que_lleva(kw):
    with pytest.raises(DA.ErrorAlta):
        _programa(**kw)


def test_el_programa_libre_no_lleva_raices():
    assert _programa(modo="libre", raices=[]).count(b"RAICES = []") == 1


def test_en_restringido_sin_root_se_niega(tmp_path):
    import subprocess
    import sys
    f = tmp_path / "alta"
    f.write_bytes(_programa())
    r = subprocess.run([sys.executable, "-I", str(f)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "como root" in r.stderr


def test_la_linea_comprueba_la_huella_antes_de_ejecutar():
    sha = "b" * 64
    linea = DA.linea("https://boveda.ejemplo.org/", "c" * 32, sha)
    assert linea.startswith("T=$(mktemp -d) && curl -fsS https://boveda.ejemplo.org/alta/" + "c" * 32)
    assert f'echo "{sha}  $T/alta" | sha256sum -c - && python3 -I "$T/alta"' in linea and linea.endswith('rm -rf "$T"')
    assert linea.index("sha256sum") < linea.index("python3")
    for malo in (("https://x/;rm", "c" * 32, sha), ("https://x", "c" * 5, sha), ("https://x", "c" * 32, "z")):
        with pytest.raises(DA.ErrorAlta):
            DA.linea(*malo)
    assert DA.linea_descargado(sha) == f'echo "{sha}  boveda-alta" | sha256sum -c - && python3 -I boveda-alta'


# ── el transporte ───────────────────────────────────────────────────────────────────────────────────

def _con_destinos(tmp_path, monkeypatch, *altas):
    estado = tmp_path / "estado"
    estado.mkdir()
    for a in altas:
        _alta(estado, **a)
    monkeypatch.setenv(elegir.VARIABLE, str(estado / NC.FICHERO))
    return estado


def test_solo_con_destinos_ya_va_por_la_orden_forzada(tmp_path, monkeypatch):
    _con_destinos(tmp_path, monkeypatch, {})
    c = elegir.conector(D.Topologia())
    assert isinstance(c, elegir.OrdenFirmada) and c.es_destino("vps-web") and not c.es_destino("otra")
    assert c.lugar("vps-web") == op.Lugar("vps-web", "local")


def test_un_destino_restringido_va_por_ssh_a_su_receptor(tmp_path, monkeypatch):
    estado = _con_destinos(tmp_path, monkeypatch, {})
    c = elegir.conector(D.Topologia())
    llamadas = []
    monkeypatch.setattr(of, "correr_con_tope", lambda argv, entrada, tope, env=None, **kw:
                        llamadas.append(argv) or (0, b"A=1\n", b"", False))
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    assert c.leer(c.lugar("vps-web"), "/srv/app/.env") == b"A=1\n"
    argv = llamadas[0]
    assert argv[0] == "ssh" and argv[-1] == "leer local /srv/app/.env" and argv[-2] == "192.0.2.20"
    assert f"UserKnownHostsFile={estado / DS.KNOWN_HOSTS}" in argv and argv[argv.index("-l") + 1] == "root"
    assert str(estado / NC.CLAVE) == argv[argv.index("-i") + 1]


def test_un_destino_libre_va_por_ssh_directo_con_el_guion(tmp_path, monkeypatch):
    estado = _con_destinos(tmp_path, monkeypatch, {"modo": "libre", "usuario": "deploy", "puerto": 2222})
    c = elegir.conector(D.Topologia())
    llamadas = []
    monkeypatch.setattr(of, "correr_con_tope", lambda argv, entrada, tope, env=None, **kw:
                        llamadas.append(argv) or (3, b"", b"", False))
    with pytest.raises(op.NoExiste):
        c.cerrojo_leer(c.lugar_nodo("vps-web"))
    argv = llamadas[0]
    assert argv[argv.index("-l") + 1] == "deploy" and argv[argv.index("-p") + 1] == "2222"
    assert f"UserKnownHostsFile={estado / DS.KNOWN_HOSTS}" in argv
    assert argv[-1].startswith("sh -c ") and argv[-1].endswith(of.CERROJO_MAQUINA), "el cerrojo de una máquina"


def test_un_destino_libre_no_recibe_configuracion(tmp_path, monkeypatch):
    _con_destinos(tmp_path, monkeypatch, {"modo": "libre", "usuario": "deploy"})
    monkeypatch.setattr(D, "datos", lambda: D.Datos(raiz=tmp_path))
    llamadas = []
    monkeypatch.setattr(of, "correr_con_tope", lambda argv, *a, **kw: llamadas.append(argv) or (0, b"", b"", False))
    assert MN.main(["configurar", "vps-web"]) == 0 and llamadas == []


def test_destinos_rotos_no_caen_al_transporte_de_antes(tmp_path, monkeypatch):
    estado = _con_destinos(tmp_path, monkeypatch)
    (estado / DS.FICHERO).write_text("roto")
    with pytest.raises(op.ErrorConexion, match="destinos"):
        elegir.conector(D.Topologia())


def test_antes_de_operar_en_un_destino_le_manda_su_configuracion_de_maquina(tmp_path, monkeypatch):
    _con_destinos(tmp_path, monkeypatch, {})
    from boveda import nodos_config as NCfg
    monkeypatch.setenv("BOVEDA_FIRMAR_NODOS", "1")
    monkeypatch.setenv("SOPS_AGE_KEY", "AGE-SECRET-KEY-1" + "Q" * 58)
    monkeypatch.setattr(D, "datos", lambda: D.Datos(raiz=tmp_path))
    pedidas = []
    monkeypatch.setattr(elegir, "huella_registro", lambda d, nodo, maquina=False: pedidas.append(maquina) or "h")
    monkeypatch.setattr(NCfg, "generar", lambda d, nodo, serie, maquina=False: pedidas.append(("gen", maquina)) or b"{}")
    monkeypatch.setattr(NCfg, "firmar_y_enviar", lambda *a: "serie 1 huella 0123456789abcdef")
    import boveda.seguridad as S
    monkeypatch.setattr(S, "extraer_claves", lambda b: bytearray(b"x"))
    monkeypatch.setattr(op.Orden, "_correr", lambda self, lugar, o, args, entrada, tope: b"A=1\n")
    c = elegir.conector(D.Topologia())
    c.leer(c.lugar("vps-web"), "/srv/app/.env")
    assert pedidas == [True, ("gen", True)]


# ── la configuración de una máquina, desde el registro ──────────────────────────────────────────────

def _datos_con_mapa(tmp_path, mapa: dict) -> D.Datos:
    import yaml
    raiz = tmp_path / "datos"
    (raiz / "ops").mkdir(parents=True)
    (raiz / "ops" / "vault-mapa.yaml").write_text(yaml.safe_dump(mapa))
    topo = D.Topologia(maquinas={"vps-web": D.Maquina(ssh="root@h", destino="restringido")},
                       nodo_por_defecto="pve")
    return D.Datos(raiz=raiz, topologia=topo)


def test_la_configuracion_de_una_maquina_lleva_solo_lo_suyo(tmp_path):
    mapa = {"services": {
        "api_key": {"rotacion": "interna", "destinos": [{"ct": "vps-web", "fichero": "/srv/app/.env", "var": "API"},
                                 {"ct": "vps-web", "dentro": "web", "fichero": "/run/clave", "formato": "fichero"},
                                 {"ct": 140, "fichero": "/opt/x/.env", "var": "API"},
                                 {"ct": "otra", "fichero": "/srv/otra/.env", "var": "API"}]}},
        "infrastructure": {}}
    d = _datos_con_mapa(tmp_path, mapa)
    cfg = op.configuracion_nodo(d, "vps-web", maquina=True)
    assert cfg["cts"] == {} and "nodo_ficheros" not in cfg
    assert cfg["maquina"]["ficheros"] == {"/srv/app/.env": "-"}
    assert cfg["maquina"]["contenedores"] == {"web": {"/run/clave": "0600"}}
    of.validar_configuracion(cfg)
    # La del nodo no se lleva lo de la máquina.
    assert op.configuracion_nodo(d, "pve", ignorar_no_cubiertos=True)["cts"].keys() == {"140"}


def test_una_maquina_sin_nada_tiene_su_entrada_vacia(tmp_path):
    d = _datos_con_mapa(tmp_path, {"services": {}, "infrastructure": {}})
    assert op.configuracion_nodo(d, "vps-web", maquina=True)["maquina"] == {
        "ficheros": {}, "directorios_compose": [], "unidades": [], "contenedores": {}, "postgres": {}}


# ── la topología ────────────────────────────────────────────────────────────────────────────────────

def test_los_destinos_son_maquinas_de_la_topologia(tmp_path, monkeypatch):
    estado = _con_destinos(tmp_path, monkeypatch, {}, {"nombre": "pve", "host": "192.0.2.30", "blob": OTRA})
    raiz = tmp_path / "datos"
    raiz.mkdir()
    (raiz / "boveda.yaml").write_text("topologia:\n  nodo_por_defecto: pve\n  maquinas:\n"
                                      "    vps-web: {ssh: viejo@h}\n    portatil: local\n")
    monkeypatch.setenv("BOVEDA_DATOS", str(raiz))
    t = D.datos().topologia
    assert t.maquinas["vps-web"] == D.Maquina(ssh="root@192.0.2.20", puerto=22, destino="restringido"), "gana el destino"
    assert t.maquinas["portatil"].local and "pve" not in t.maquinas, "un nombre de nodo no entra"
    assert t.es_host("vps-web") and t.nodo_de("vps-web") == "vps-web"
    (estado / DS.FICHERO).write_text("roto")
    assert D.datos().topologia.maquinas["vps-web"].ssh == "viejo@h"


# ── la herramienta del motor ────────────────────────────────────────────────────────────────────────

def test_motor_comprueba_e_inventaria_un_destino(tmp_path, monkeypatch, capsys):
    _con_destinos(tmp_path, monkeypatch, {})
    monkeypatch.setattr(D, "datos", lambda: D.Datos(raiz=tmp_path))
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    inv = {"nodo": "vps-web", "modo": "maquina", "receptor": "0.7.1", "docker": True,
           "contenedores": [{"nombre": "web", "estado": "running"}, {"nombre": "-mal", "estado": "running"}]}
    pedidas = []
    monkeypatch.setattr(op.Orden, "_correr", lambda self, lugar, o, args, entrada, tope:
                        pedidas.append((lugar, o)) or json.dumps(inv).encode())
    assert MN.main(["comprobar", "vps-web"]) == 0 and "receptor (versión 0.7.1)" in capsys.readouterr().out
    assert MN.main(["inventario", "vps-web"]) == 0
    assert json.loads(capsys.readouterr().out)["maquina"]["contenedores"] == [{"nombre": "web", "estado": "running"}]
    assert pedidas[0] == (op.Lugar("vps-web", "nodo"), "inventario")
    assert MN.main(["configurar", "vps-web"]) == 1 and "desbloqueada" in capsys.readouterr().out


def test_un_nodo_de_proxmox_no_contesta_como_destino(tmp_path, monkeypatch, capsys):
    _con_destinos(tmp_path, monkeypatch, {})
    monkeypatch.setattr(D, "datos", lambda: D.Datos(raiz=tmp_path))
    monkeypatch.setattr(op.Orden, "_correr", lambda *a: json.dumps({"nodo": "vps-web", "guests": []}).encode())
    assert MN.main(["comprobar", "vps-web"]) == 1 and "Proxmox" in capsys.readouterr().out


def test_un_destino_que_no_contesta_habla_del_alta(tmp_path, monkeypatch, capsys):
    _con_destinos(tmp_path, monkeypatch, {})
    monkeypatch.setattr(D, "datos", lambda: D.Datos(raiz=tmp_path))

    def caido(*a):
        raise op.ErrorConexion("ssh a vps-web falló")
    monkeypatch.setattr(op.Orden, "_correr", caido)
    assert MN.main(["comprobar", "vps-web"]) == 1
    salida = capsys.readouterr().out
    assert "no llego al destino vps-web" in salida and "línea del alta" in salida and "Shell" not in salida


def test_motor_sin_destino_lo_dice(tmp_path, monkeypatch, capsys):
    _con_destinos(tmp_path, monkeypatch, {})
    monkeypatch.setattr(D, "datos", lambda: D.Datos(raiz=tmp_path))
    assert MN.main(["comprobar", "otra"]) == 1 and "Destinos" in capsys.readouterr().out


# ── la página ───────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def con_claves(estado):
    (estado / ".ssh").mkdir(exist_ok=True)
    (estado / (NC.CLAVE + ".pub")).write_text(CLAVE + " boveda\n")
    (estado / "firma-nodos.pub").write_text(FIRMA + " boveda-firma-nodos\n")
    return estado


def _preparar(abierto, **kw):
    datos = {"nombre": "vps-web", "host": "192.0.2.20", "puerto": "22", "modo": "restringido", "raices": "/srv",
             "ip": "192.0.2.5", **kw}
    return abierto.post("/destinos/preparar", datos)


def test_la_pagina_pide_desbloquear(nav):
    r = nav.get("/destinos")
    assert r.status_code in (302, 403) and "Añadir un destino" not in r.get_data(as_text=True)


def test_preparar_enseña_la_linea_y_el_destino_se_la_descarga_una_vez(abierto, con_claves, app):
    r = _preparar(abierto)
    html = r.get_data(as_text=True)
    assert r.status_code == 200, html
    m = re.search(r"curl -fsS (http://localhost/alta/([A-Za-z0-9_-]+)) -o .*?echo &#34;([0-9a-f]{64})", html)
    assert m, html
    url, codigo, sha = m.groups()
    assert f'curl -kfsS {url} -o &#34;$T/alta&#34; &amp;&amp; echo &#34;{sha}' in html, "la variante para una CA propia"
    anon = app.test_client()                           # el destino: sin cookie ni sesión
    r = anon.get(f"/alta/{codigo}")
    assert r.status_code == 200 and hashlib.sha256(r.data).hexdigest() == sha
    assert b"instalar_nodo" in r.data and "set-cookie" not in {k.lower() for k in r.headers.keys()}
    assert anon.get(f"/alta/{codigo}").status_code == 404, "un solo uso"


def test_si_la_bóveda_cambia_el_alta_falla_cerrada(abierto, con_claves, app):
    html = _preparar(abierto).get_data(as_text=True)
    codigo = re.search(r"/alta/([A-Za-z0-9_-]+)", html).group(1)
    (con_claves / "firma-nodos.pub").write_text(f"ssh-ed25519 {ED} otra-firma\n")
    assert app.test_client().get(f"/alta/{codigo}").status_code == 410


def test_el_alta_se_sirve_tambien_con_acceso_por_clave(estado, doble, reloj, desbloqueo_simulado, con_claves):
    from boveda.app import create_app
    from conftest import hacer_config
    app = create_app(hacer_config(estado, acceso="clave"), motor=doble, reloj=reloj)
    datos = dict(nombre="vps-web", host="h", puerto=22, usuario="root", modo="restringido", raices=["/srv"],
                 ip="192.0.2.5")
    contenido = DA.programa(nombre="vps-web", modo="restringido", ip="192.0.2.5", raices=["/srv"], clave_pub=CLAVE,
                            firmante_pub=FIRMA)
    codigo = DS.preparar_alta(estado, reloj(), sha=DA.huella(contenido), **datos)
    c = app.test_client()
    for pagina in ("/destinos", "/", "/alta"):
        r = c.get(pagina)
        assert r.status_code == 302 and r.headers["Location"].endswith("/entrar"), ("lo demás sigue pidiendo entrar", pagina)
    r = c.get(f"/alta/{codigo}")
    assert r.status_code == 200 and r.data == contenido


def test_preparar_sin_clave_de_firma_lo_explica(abierto, estado):
    (estado / ".ssh").mkdir(exist_ok=True)
    (estado / (NC.CLAVE + ".pub")).write_text(CLAVE + "\n")
    r = _preparar(abierto)
    assert r.status_code == 400 and "firma" in r.get_data(as_text=True)


def test_sin_clave_de_firma_se_crea_desde_destinos(abierto, estado, monkeypatch):
    """Ensayo real: quien instala sin Proxmox desmarca «nodos» en el asistente y la clave queda pospuesta."""
    from boveda import pasos_recuperacion as PR
    (estado / ".ssh").mkdir(exist_ok=True)
    (estado / (NC.CLAVE + ".pub")).write_text(CLAVE + "\n")
    assert "Crear la clave de firma" in abierto.get("/destinos").get_data(as_text=True)
    assert "Crear la clave de firma" in _preparar(abierto).get_data(as_text=True), "el aviso lleva al botón"
    llamadas = []

    def retomar(cfg):
        llamadas.append(cfg.estado)
        (cfg.estado / "firma-nodos.pub").write_text(FIRMA + " boveda-firma-nodos\n")
        return "creada"
    monkeypatch.setattr(PR, "retomar_nodos", retomar)
    r = abierto.post("/destinos/clave-firma", {})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Clave de firma creada" in html and "Crear la clave de firma" not in html
    assert llamadas == [estado]
    assert _preparar(abierto).status_code == 200

    def ya(cfg):
        raise PR.ErrorRecuperacion("ya hay una clave de firma: no se pisa")
    monkeypatch.setattr(PR, "retomar_nodos", ya)
    r = abierto.post("/destinos/clave-firma", {})
    assert r.status_code == 400 and "no se pisa" in r.get_data(as_text=True)


def test_un_destino_libre_no_necesita_la_clave_de_firma(abierto, estado):
    (estado / ".ssh").mkdir(exist_ok=True)
    (estado / (NC.CLAVE + ".pub")).write_text(CLAVE + "\n")
    r = _preparar(abierto, modo="libre", usuario="deploy", raices="")
    assert r.status_code == 200 and "mktemp" in r.get_data(as_text=True)
    assert _programa(modo="libre", raices=[], firmante_pub="").count(b"FIRMANTE = ''") == 1
    assert b"AAAA" not in _programa(modo="libre", raices=[]).split(b"FIRMANTE = ")[1][:8], "libre no lleva la de firma"


@pytest.mark.parametrize("kw,texto", [({"raices": "/etc"}, "carpetas"), ({"nombre": "Mal"}, "nombre"),
                                      ({"ip": "uno"}, "IP"), ({"modo": "libre", "usuario": "-x"}, "usuario")])
def test_preparar_valida(abierto, con_claves, kw, texto):
    r = _preparar(abierto, **kw)
    assert r.status_code == 400 and texto in r.get_data(as_text=True)
    assert not (con_claves / DS.ALTAS).exists()


def test_un_nombre_de_nodo_conectado_no_vale(abierto, con_claves):
    NC.guardar(con_claves, "vps-web", "192.0.2.10", 22, "ssh-ed25519", ED)
    r = _preparar(abierto)
    assert r.status_code == 400 and "nodo conectado" in r.get_data(as_text=True)


def test_libre_avisa_en_rojo(abierto, con_claves):
    html = _preparar(abierto, modo="libre", usuario="deploy", raices="").get_data(as_text=True)
    assert "shell" in html and "deploy" in html and "aviso grave" in html


def test_descargar_el_programa(abierto, con_claves):
    r = abierto.post("/destinos/descargar", {"nombre": "vps-web", "host": "h", "modo": "restringido",
                                             "raices": "/srv", "ip": "192.0.2.5"})
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    assert r.data == DA.programa(nombre="vps-web", modo="restringido", ip="192.0.2.5", raices=["/srv"],
                                 clave_pub=CLAVE, firmante_pub=FIRMA)


def test_confirmar_guarda_comprueba_y_configura(abierto, con_claves, doble, monkeypatch):
    monkeypatch.setattr(NC, "escanear", lambda host, puerto=22: [("ssh-ed25519", ED, NC.huella(ED))])
    campos = {"nombre": "vps-web", "host": "192.0.2.20", "puerto": "22", "modo": "restringido", "raices": "/srv"}
    r = abierto.post("/destinos/escanear", campos)
    assert r.status_code == 200 and NC.huella(ED) in r.get_data(as_text=True)
    assert not (con_claves / DS.FICHERO).exists(), "escanear no guarda nada"
    datos = {**campos, "tipo": "ssh-ed25519", "blob": ED}
    r = abierto.post("/destinos/confirmar", {**datos, "huella_destino": NC.huella(OTRA)})
    assert r.status_code == 400 and not (con_claves / DS.FICHERO).exists()
    r = abierto.post("/destinos/confirmar", {**datos, "huella_destino": f"SHA256:x {NC.huella(ED)} (ED25519)"})
    assert r.status_code == 200 and "listo" in r.get_data(as_text=True), r.get_data(as_text=True)
    assert DS.cargar(con_claves)["vps-web"]["modo"] == "restringido"
    hechas = [x for x in doble.llamadas if x[0] == "nodo"]
    assert ("nodo", "comprobar", "vps-web") in hechas and ("nodo", "configurar", "vps-web") in hechas


def test_comprobar_y_quitar(abierto, con_claves, doble):
    _alta(con_claves)
    doble.inventario_nodo = []
    r = abierto.post("/destinos/vps-web/comprobar")
    assert r.status_code == 200
    r = abierto.post("/destinos/vps-web/quitar")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "--retirar-clave-ssh " + NC.huella(ED) in html and DS.cargar(con_claves) == {}
    assert abierto.post("/destinos/vps-web/quitar").status_code == 400


def test_las_maquinas_de_la_04_salen_por_migrar(estado, doble, reloj, desbloqueo_simulado, tmp_path):
    from boveda.app import create_app
    from conftest import Navegador, hacer_config
    raiz = tmp_path / "datos"
    raiz.mkdir()
    (raiz / "boveda.yaml").write_text("topologia:\n  maquinas:\n    web1: {ssh: deploy@web1.ejemplo.org, puerto: 2222}\n"
                                      "    portatil: local\n")
    app = create_app(hacer_config(estado, datos=raiz), motor=doble, reloj=reloj)
    n = Navegador(app)
    n.get("/salud")
    n.desbloquear()
    html = n.get("/destinos").get_data(as_text=True)
    assert "Por migrar" in html and "deploy@web1.ejemplo.org" in html and "portatil" not in html
    with app.test_request_context("/"):
        from boveda import app as APP
        assert "web1" in APP.maquinas()
    _alta(estado, "web1", host="web1.ejemplo.org")
    assert "Por migrar" not in n.get("/destinos").get_data(as_text=True)
    with app.test_request_context("/"):
        assert "web1" in APP.maquinas()


def test_el_menu_lleva_a_destinos(abierto):
    assert 'href="/destinos#anadir"' in abierto.get("/conectar").get_data(as_text=True)   # 0.8.14: «Conectar equipo»


def test_dos_destinos_en_la_misma_maquina_comparten_su_clave_de_servidor(tmp_path):
    _alta(tmp_path)
    _alta(tmp_path, "vps-libre", modo="libre", usuario="deploy")
    assert (tmp_path / DS.KNOWN_HOSTS).read_text().splitlines() == [f"192.0.2.20 ssh-ed25519 {ED}"]
    DS.quitar(tmp_path, "vps-web")
    assert (tmp_path / DS.KNOWN_HOSTS).read_text().splitlines() == [f"192.0.2.20 ssh-ed25519 {ED}"], \
        "el otro destino la sigue usando"
    _alta(tmp_path, "vps-libre", modo="libre", usuario="deploy", host="192.0.2.99")
    assert (tmp_path / DS.KNOWN_HOSTS).read_text().splitlines() == [f"192.0.2.99 ssh-ed25519 {ED}"]
    DS.quitar(tmp_path, "vps-libre")
    assert (tmp_path / DS.KNOWN_HOSTS).read_text() == ""


# ── la web lee el ensayo y el plan de una máquina con nombre (ensayo real de la 0.7.1) ──────────────

def test_el_ensayo_de_una_maquina_con_nombre_se_entiende():
    from boveda.motor import interpretes as I
    b = I.ensayo("═══ CTvps-web · app · /srv/app/.env\nNUEVO: el fichero no existe\n═══ CT201 · otra · /opt/o/.env\nIDENTICO")
    assert [(x["ct"], x["servicio"], x["veredicto"]) for x in b] == [("vps-web", "app", "NUEVO"), (201, "otra", "IDENTICO")]
    assert I.ensayo("═══ CTMal; · app · /x\nNUEVO") == [], "lo que no es un nombre de máquina no cuenta"
    plan = I.rotar_plan("  CTvps-web app                /srv/app/.env  API  → huella de la línea x\n")["plan"]
    assert plan == [{"ct": "vps-web", "servicio": "app", "ruta": "/srv/app/.env", "var": "API"}]


def test_la_misma_clave_no_es_restringida_y_libre_para_el_mismo_usuario(abierto, con_claves):
    """Ensayo real de la 0.7.2: sshd aplica una sola línea por clave en un authorized_keys. Un «libre» como root en la
    máquina de un «restringido» lo convertía en una shell (o el restringido dejaba sin servicio al libre)."""
    _alta(con_claves, "vps-web")
    r = _preparar(abierto, nombre="vps-libre", modo="libre", usuario="root", raices="")
    assert r.status_code == 400 and "vps-web" in r.get_data(as_text=True)
    with pytest.raises(DS.ErrorDestinos, match="vps-web"):
        _alta(con_claves, "vps-libre", modo="libre", usuario="root")
    _alta(con_claves, "vps-deploy", modo="libre", usuario="deploy")          # otro usuario, otro authorized_keys
    _alta(con_claves, "vps-web2", modo="restringido", usuario="root")        # mismo modo: misma línea
    assert set(DS.cargar(con_claves)) == {"vps-web", "vps-deploy", "vps-web2"}
