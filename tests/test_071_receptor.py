"""0.7.1: la orden forzada en modo `maquina` (el receptor de un destino sin Proxmox) y su instalador (`--maquina`,
`--libre`). Sin root ni red: rutas temporales, y el guion de verdad con `sh`."""
import hashlib
import io
import json
import os
import pathlib

import pytest

from boveda.conectores import instalar_nodo as IN
from boveda.conectores import orden_forzada as of

NOMBRE = "vps-web"
SELLO = "20260101-000000"
ED = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
FIRMA = "AAAAC3NzaC1lZDI1NTE5AAAAIBXdL1SvHtsmA0rKk6x0uYHk1Cw2uZ0Vb0Gz0s0dK9yA"


def _fijar_modos(*dirs):
    for d in dirs:
        os.chmod(d, 0o755)


@pytest.fixture
def maquina(tmp_path):
    """Una máquina con el receptor: límites de máquina, su configuración y una carpeta de servicios."""
    etc, srv = tmp_path / "etc", tmp_path / "srv"
    (srv / "app").mkdir(parents=True)
    etc.mkdir()
    _fijar_modos(tmp_path, etc, srv, srv / "app")
    lim = {"version": 1, "modo": "maquina", "nodo": NOMBRE, "raices": [str(srv)]}
    (etc / of.LIMITES_NOMBRE).write_text(json.dumps(lim))
    cfg = {"version": 1, "serie": 1, "nodo": NOMBRE, "registro": str(srv / "registro.log"),
           "cerrojo": str(srv / "boveda.lock"),
           "maquina": {"ficheros": {str(srv / "app" / ".env"): "0600"}, "directorios_compose": [str(srv / "app")],
                       "unidades": ["app"], "contenedores": {}, "postgres": {}}}
    (etc / "orden-forzada.json").write_text(json.dumps(cfg))
    for f in etc.iterdir():
        os.chmod(f, 0o644)
    return {"tmp": tmp_path, "srv": srv, "cfg": etc / "orden-forzada.json", "lim": etc / of.LIMITES_NOMBRE}


def orden(m, linea: str, entrada: bytes = b""):
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": linea}, stdin=io.BytesIO(entrada), stdout=out, stderr=err,
                 argv=[str(m["cfg"])])
    return rc, out.getvalue(), err.getvalue()


def escribir(m, ruta, contenido: bytes, objetivo="local", previo="nuevo"):
    h = hashlib.sha256(contenido).hexdigest()
    return orden(m, f"escribir {objetivo} {ruta} 0600 {previo} - {SELLO} {h}", contenido)


# ── el receptor ─────────────────────────────────────────────────────────────────────────────────────

def test_escribe_y_lee_en_local_dentro_de_sus_raices(maquina):
    env = maquina["srv"] / "app" / ".env"
    rc, out, err = escribir(maquina, env, b"A=1\n")
    assert rc == of.OK, err
    assert env.read_bytes() == b"A=1\n" and out.startswith(b"sha256 ")
    rc, out, err = orden(maquina, f"leer local {env}")
    assert rc == of.OK and out == b"A=1\n", err
    assert "op=escribir objetivo=local" in (maquina["srv"] / "registro.log").read_text()


def test_una_maquina_no_tiene_ct_ni_vm(maquina):
    rc, _, err = orden(maquina, f"leer 140 {maquina['srv']}/app/.env")
    assert rc == of.RECHAZO and "no es un nodo de Proxmox" in err


def test_en_una_maquina_los_ficheros_van_a_local_no_a_nodo(maquina):
    rc, _, err = orden(maquina, f"leer nodo {maquina['srv']}/app/.env")
    assert rc == of.RECHAZO and "local" in err


def test_local_no_vale_en_un_nodo_de_proxmox(maquina):
    maquina["lim"].write_text(json.dumps({"version": 1, "nodo": NOMBRE, "cts": ["101"],
                                          "raices": [str(maquina["srv"])], "raices_nodo": []}))
    rc, _, err = orden(maquina, f"leer local {maquina['srv']}/app/.env")
    assert rc == of.RECHAZO and "solo vale en una máquina" in err


def test_una_ruta_que_no_esta_en_la_configuracion_se_niega(maquina):
    otra = maquina["srv"] / "app" / "otra"
    rc, _, _ = escribir(maquina, otra, b"x\n")
    assert rc == of.RECHAZO and not otra.exists()


def test_un_directorio_cambiado_por_un_enlace_no_lleva_la_escritura_fuera(maquina):
    fuera = maquina["tmp"] / "fuera"
    fuera.mkdir()
    app = maquina["srv"] / "app"
    app.rmdir()
    app.symlink_to(fuera)
    rc, _, err = escribir(maquina, app / ".env", b"x\n")
    assert rc == of.RECHAZO and "enlace" in err and not (fuera / ".env").exists()


def test_el_fichero_del_servicio_puede_ser_de_otro_pero_sus_carpetas_no(maquina):
    env = maquina["srv"] / "app" / ".env"
    env.write_bytes(b"A=0\n")
    env.chmod(0o666)                      # como si fuera de otro usuario: el fichero se sustituye, no se sigue
    of.comprobar_fichero_nodo(str(env), [str(maquina["srv"])], maquina=True)
    with pytest.raises(of.Parada):
        of.comprobar_fichero_nodo(str(env), [str(maquina["srv"])])       # en un nodo, no
    os.chmod(maquina["srv"] / "app", 0o777)
    with pytest.raises(of.Parada, match="escribible por otros"):
        of.comprobar_fichero_nodo(str(env), [str(maquina["srv"])], maquina=True)


def test_el_cerrojo_de_una_maquina_es_el_de_la_bóveda(maquina):
    rc, _, err = orden(maquina, "cerrojo_tomar nodo yo@web")
    assert rc == of.OK, err
    assert (maquina["srv"] / "boveda.lock").read_text() == "yo@web\n"
    cfg = json.loads(maquina["cfg"].read_text())
    del cfg["cerrojo"]
    assert of.CERROJO_MAQUINA == "/run/lock/boveda.lock"


def test_operaciones_de_servicio_van_a_local(maquina):
    rc, _, err = orden(maquina, "en_fallo local")
    assert rc == of.OK, err
    rc, _, err = orden(maquina, "reiniciar local otra")
    assert rc == of.RECHAZO and "unidad no permitida" in err


def test_inventario_de_una_maquina(maquina):
    rc, out, err = orden(maquina, "inventario nodo")
    assert rc == of.OK, err
    d = json.loads(out)
    assert d["modo"] == "maquina" and d["nodo"] == NOMBRE and d["receptor"] == of.VERSION_RECEPTOR
    assert isinstance(d["docker"], bool) and isinstance(d["contenedores"], list)


def test_buscar_en_una_maquina(maquina):
    (maquina["srv"] / "app" / ".env").write_text("A=1\n")
    rc, out, err = orden(maquina, "buscar local")
    assert rc == of.OK, err
    assert str(maquina["srv"] / "app" / ".env") in out.decode()


@pytest.mark.parametrize("raiz,vale", [("/srv", True), ("/opt/app", True), ("/root/app", True), ("/home", True),
                                       ("/etc", False), ("/root", False), ("/", False), ("/etc/boveda", False),
                                       ("/usr/local/lib/boveda", False), ("/home/ana/.ssh", False),
                                       ("/proc/x", False), ("/run/app", False), ("/boot/x", False)])
def test_raices_de_una_maquina(raiz, vale):
    assert of.raiz_valida_maquina(raiz) is vale


@pytest.mark.parametrize("cambio", [{"cts": ["1"]}, {"raices_nodo": []}, {"raices": []}, {"raices": ["/etc"]},
                                    {"nodo": "Mal"}, {"version": 2}])
def test_limites_de_maquina_que_no_valen(cambio):
    lim = {"version": 1, "modo": "maquina", "nodo": NOMBRE, "raices": ["/srv"], **cambio}
    with pytest.raises(of.ConfiguracionNoValida):
        of.validar_limites(lim)


def test_la_configuracion_de_una_maquina_cabe_en_sus_limites(maquina):
    lim = of.cargar_limites(str(maquina["lim"]))
    cfg = of.cargar_configuracion(str(maquina["cfg"]))
    of.comprobar_limites(cfg, lim)
    for malo in ({**cfg, "cts": {"101": {}}}, {**cfg, "nodo_ficheros": {"/srv/x": "0600"}},
                 {**cfg, "maquina": {"ficheros": {"/opt/fuera/.env": "0600"}}},
                 {**cfg, "maquina": {"ficheros": {str(maquina["srv"]) + "/.ssh/x": "0600"}}}):
        with pytest.raises(of.ConfiguracionNoValida):
            of.comprobar_limites(malo, lim)


def test_un_enlace_en_la_configuracion_que_sale_de_las_raices_no_cabe(maquina):
    fuera = maquina["tmp"] / "fuera"
    fuera.mkdir()
    (maquina["srv"] / "enlace").symlink_to(fuera)
    lim = of.cargar_limites(str(maquina["lim"]))
    cfg = {"version": 1, "maquina": {"ficheros": {str(maquina["srv"] / "enlace" / ".env"): "0600"}}}
    with pytest.raises(of.ConfiguracionNoValida, match="sale"):
        of.comprobar_limites(cfg, lim)


def test_un_enlace_dentro_de_las_raices_hacia_un_ssh_no_cabe(maquina):
    """La ruta dada no tiene `.ssh`, pero resuelve a uno que también está dentro de las raíces."""
    claves = maquina["srv"] / "deploy" / ".ssh"
    claves.mkdir(parents=True)
    (maquina["srv"] / "conf").symlink_to(claves)
    lim = of.cargar_limites(str(maquina["lim"]))
    cfg = {"version": 1, "maquina": {"ficheros": {str(maquina["srv"] / "conf" / "authorized_keys"): "0600"}}}
    with pytest.raises(of.ConfiguracionNoValida, match="bloqueada"):
        of.comprobar_limites(cfg, lim)


def test_contenedor_en_local_va_con_docker_exec_sin_pct():
    assert of.argv_de("local", "local", "G", ["a"], contenedor="web") == ["docker", "exec", "-i", "web", "sh", "-c",
                                                                         "G", "_", "a"]
    assert of.argv_de("local", None, "G", []) == ["sh", "-c", "G", "_"]


# ── el instalador ───────────────────────────────────────────────────────────────────────────────────

def _claves(tmp_path):
    clave, firma = tmp_path / "clave.pub", tmp_path / "firma.pub"
    clave.write_text(f"ssh-ed25519 {ED} boveda\n")
    firma.write_text(f"ssh-ed25519 {FIRMA} firma\n")
    return str(clave), str(firma)


def test_instalar_maquina(tmp_path):
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    clave, firma = _claves(tmp_path)
    cambios = IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/srv"], nombre=NOMBRE, firmante_pub=firma)
    assert set(cambios) == {"orden_forzada.py", "instalar_nodo.py", "firmante", "límites",
                            "configuración inicial (serie 0)", "authorized_keys"}
    lim = json.loads((raiz / "etc/boveda" / of.LIMITES_NOMBRE).read_text())
    assert lim == {"version": 1, "modo": "maquina", "nodo": NOMBRE, "raices": ["/srv"]}
    cfg = json.loads((raiz / "etc/boveda/orden-forzada.json").read_text())
    assert cfg == {"version": 1, "serie": 0, "nodo": NOMBRE, "maquina": {}}
    ak = (raiz / "root/.ssh/authorized_keys").read_text()
    assert ak == f'command="{IN.CMD_REAL}",restrict,from="192.0.2.5" ssh-ed25519 {ED} boveda\n'
    assert (raiz / "usr/local/lib/boveda/instalar_nodo.py").read_bytes() == pathlib.Path(IN.__file__).read_bytes()
    assert (raiz / "etc/boveda" / of.FIRMANTE_NOMBRE).read_text() == f"{of.PRINCIPAL_FIRMA} ssh-ed25519 {FIRMA}\n"
    assert IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/srv"], nombre=NOMBRE, firmante_pub=firma) == []
    # Las raíces se amplían, no se reducen.
    IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/opt/app"], nombre=NOMBRE, firmante_pub=firma)
    lim = json.loads((raiz / "etc/boveda" / of.LIMITES_NOMBRE).read_text())
    assert lim["raices"] == ["/opt/app", "/srv"]


def test_instalar_maquina_se_niega_en_un_nodo_y_con_otro_nombre(tmp_path):
    raiz = tmp_path / "raiz"
    (raiz / "etc/boveda").mkdir(parents=True)
    clave, firma = _claves(tmp_path)
    lim = raiz / "etc/boveda" / of.LIMITES_NOMBRE
    lim.write_text(json.dumps({"version": 1, "nodo": "pve", "cts": "todos", "excluidos": ["140"], "raices": ["/opt"],
                               "raices_nodo": []}))
    with pytest.raises(IN.ErrorInstalacion, match="Nodos"):
        IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/srv"], nombre=NOMBRE, firmante_pub=firma)
    lim.write_text(json.dumps({"version": 1, "modo": "maquina", "nodo": "otra", "raices": ["/srv"]}))
    with pytest.raises(IN.ErrorInstalacion, match="otro nombre"):
        IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/srv"], nombre=NOMBRE, firmante_pub=firma)


def test_instalar_libre_solo_deja_la_clave_sin_command(tmp_path):
    raiz = tmp_path / "raiz"
    (raiz / "home/ana/.ssh").mkdir(parents=True)
    ak = raiz / "home/ana/.ssh/authorized_keys"
    ak.write_text(f"ssh-ed25519 {ED} vieja\nssh-ed25519 OTRAOTRAOTRAOTRAOTRA otra\n")
    clave, _ = _claves(tmp_path)
    assert IN.instalar_libre(str(raiz), clave, "192.0.2.5", "/home/ana") == ["authorized_keys"]
    lineas = ak.read_text().splitlines()
    assert lineas == [f'restrict,from="192.0.2.5" ssh-ed25519 {ED} boveda-libre', "ssh-ed25519 OTRAOTRAOTRAOTRAOTRA otra"]
    assert IN.instalar_libre(str(raiz), clave, "192.0.2.5", "/home/ana") == []
    assert not (raiz / "etc").exists() and not (raiz / "usr").exists()


def test_el_main_de_maquina_valida_lo_que_le_llega(tmp_path, capsys):
    clave, firma = _claves(tmp_path)
    raiz = str(tmp_path / "raiz")
    assert IN.main(["--maquina", NOMBRE, "--libre", "--clave-pub", clave, "--ip-boveda", "192.0.2.5",
                    "--raiz", raiz]) == 2
    assert IN.main(["--maquina", NOMBRE, "--ct", "101", "--raiz", raiz]) == 2
    assert IN.main(["--maquina", NOMBRE, "--clave-pub", clave, "--ip-boveda", "192.0.2.5", "--raiz", raiz]) == 2
    assert "faltan" in capsys.readouterr().err
    assert IN.main(["--maquina", NOMBRE, "--clave-pub", clave, "--firmante-pub", firma, "--ip-boveda", "192.0.2.5",
                    "--raices", "/etc", "--raiz", raiz]) == 2
    assert IN.main(["--maquina", NOMBRE, "--clave-pub", clave, "--firmante-pub", firma, "--ip-boveda", "192.0.2.5",
                    "--raices", "/srv", "--raiz", raiz]) == 0
    assert IN.main(["--libre", "--clave-pub", clave, "--ip-boveda", "192.0.2.5", "--raices", "/srv",
                    "--raiz", raiz]) == 2


def test_retirar_la_clave_de_una_maquina(tmp_path):
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    clave, firma = _claves(tmp_path)
    ak = raiz / "root/.ssh/authorized_keys"
    ak.parent.mkdir(parents=True)
    ak.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPERSONAPERSONAPERSONAPERSONAPERSONAPERSONAx yo\n")
    IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/srv"], nombre=NOMBRE, firmante_pub=firma)
    assert IN.retirar_clave_ssh(str(raiz), IN._huella(ED)) == 1
    assert "boveda" not in ak.read_text()


# ── de punta a punta: entrega → elegir → ssh → receptor ─────────────────────────────────────────────

def test_una_entrega_llega_al_fichero_de_la_maquina_por_su_receptor(maquina, tmp_path, monkeypatch):
    """El escritor del motor, el transporte de «Destinos» y la orden forzada de verdad (un ssh falso hace lo que sshd
    con `command=`: pasa la orden en SSH_ORIGINAL_COMMAND)."""
    import dataclasses
    import sys

    from boveda import destinos as DS
    from boveda.conectores import elegir
    from boveda.motor import datos as D
    from boveda.motor import escritores

    ssh = tmp_path / "ssh-falso"
    ssh.write_text(f"#!{sys.executable}\nimport os, subprocess, sys\n"
                   f"r = subprocess.run([sys.executable, {str(pathlib.Path(of.__file__))!r}, {str(maquina['cfg'])!r}],"
                   " env={'SSH_ORIGINAL_COMMAND': sys.argv[-1], 'PATH': '/usr/bin:/bin'})\nsys.exit(r.returncode)\n")
    ssh.chmod(0o755)
    estado = tmp_path / "estado"
    estado.mkdir()
    DS.guardar(estado, NOMBRE, host="192.0.2.20", puerto=22, usuario="root", modo="restringido", tipo="ssh-ed25519",
               blob=ED)
    monkeypatch.setenv(elegir.VARIABLE, str(estado / "nodos-conectados.json"))
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    original = elegir.conexiones_destinos
    monkeypatch.setattr(elegir, "conexiones_destinos", lambda e: tuple(
        {n: dataclasses.replace(c, ssh=str(ssh)) for n, c in parte.items()} for parte in original(e)))
    env = maquina["srv"] / "app" / ".env"
    env.write_text("OTRA=1\nAPI=viejo\n")
    c = elegir.conector(D.Topologia())
    assert escritores.escribir(NOMBRE, "env_linea", str(env), "API=nuevo", clave="API", conector=c)
    assert env.read_text() == "OTRA=1\nAPI=nuevo\n"
    assert "objetivo=local" in (maquina["srv"] / "registro.log").read_text()


def test_en_una_maquina_se_puede_retirar_la_unica_clave(tmp_path):
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    clave, firma = _claves(tmp_path)
    IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/srv"], nombre=NOMBRE, firmante_pub=firma)
    assert IN.retirar_clave_ssh(str(raiz), IN._huella(ED)) == 1
    assert (raiz / "root/.ssh/authorized_keys").read_text() == ""


def test_en_un_nodo_no_se_deja_authorized_keys_vacio(tmp_path):
    raiz = tmp_path / "raiz"
    (raiz / "etc/boveda").mkdir(parents=True)
    (raiz / "etc/boveda" / of.LIMITES_NOMBRE).write_text(json.dumps(
        {"version": 1, "nodo": "pve", "cts": ["101"], "raices": ["/opt"], "raices_nodo": []}))
    ak = raiz / "root/.ssh/authorized_keys"
    ak.parent.mkdir(parents=True)
    ak.write_text(f'command="{IN.CMD_REAL}",restrict,from="192.0.2.5" ssh-ed25519 {ED} boveda\n')
    with pytest.raises(IN.ErrorInstalacion, match="sin ninguna clave"):
        IN.retirar_clave_ssh(str(raiz), IN._huella(ED))
