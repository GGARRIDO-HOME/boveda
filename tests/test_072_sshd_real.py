"""0.7.2: el receptor contra un `sshd` de verdad (docs/DISENO-0.7.md: «Las pruebas del receptor en modo `maquina` corren
contra un `sshd` de verdad en un contenedor de la CI»).

Solo con BOVEDA_SSHD_REAL=1, en una máquina de usar y tirar con `sudo` sin contraseña y `sshd` escuchando en
127.0.0.1:22 (el runner de GitHub: ver .github/workflows/pruebas.yml). Instala el receptor COMO ROOT con el programa
de alta de verdad (el mismo fichero que se pega en un destino), manda una configuración firmada y prueba Explorar,
importar y entregar por ssh. En cualquier otra máquina se salta: toca /etc/boveda, /usr/local/lib/boveda y
/root/.ssh/authorized_keys.
"""
import json
import os
import subprocess

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("BOVEDA_SSHD_REAL") != "1",
                                reason="solo en la CI, con sshd y sudo (BOVEDA_SSHD_REAL=1)")

NOMBRE = "ci-destino"
RAIZ = "/srv/prueba-boveda"
ENV = f"{RAIZ}/app/.env"
USUARIO = "boveda-ci"                   # 0.7.3: el usuario cuyo authorized_keys gestiona la bóveda


def _correr(*argv, entrada=None):
    return subprocess.run(list(argv), input=entrada, capture_output=True, timeout=120)


@pytest.fixture(scope="module")
def destino(tmp_path_factory):
    from boveda import destinos as DS
    from boveda import destinos_alta as DA
    from boveda import nodos_conexion as NC
    from boveda.conectores import orden_forzada as of

    d = tmp_path_factory.mktemp("sshd")
    estado = d / "estado"
    (estado / ".ssh").mkdir(parents=True)
    clave = estado / NC.CLAVE
    assert _correr("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "boveda", "-f", str(clave)).returncode == 0
    firma = d / "firma"
    assert _correr("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "firma", "-f", str(firma)).returncode == 0
    pub = clave.with_suffix(".pub").read_text().split()
    fpub = (d / "firma.pub").read_text().split()

    # El servicio de la máquina: su .env, de root, en una carpeta de root.
    assert _correr("sudo", "mkdir", "-p", f"{RAIZ}/app").returncode == 0
    assert _correr("sudo", "tee", ENV, entrada=b"# app\nAPI=viejo\nDB_PASSWORD=supersecreto\nPUERTO=8080\n").returncode == 0
    assert _correr("sudo", "chmod", "600", ENV).returncode == 0

    # 0.7.3: un usuario de la máquina (sin contraseña, pero no bloqueado: sshd lo deja entrar con su clave).
    _correr("sudo", "useradd", "-m", "-s", "/bin/sh", USUARIO)
    assert _correr("sudo", "usermod", "-p", "*", USUARIO).returncode == 0

    # El alta, como la pega una persona: el programa de un fichero, como root.
    alta = d / "alta"
    alta.write_bytes(DA.programa(nombre=NOMBRE, modo="restringido", ip="127.0.0.1", raices=[RAIZ],
                                 clave_pub=" ".join(pub[:2]), firmante_pub=" ".join(fpub[:2]),
                                 ssh_usuarios=[USUARIO]))
    r = _correr("sudo", "python3", "-I", str(alta))
    assert r.returncode == 0, (r.stdout + r.stderr).decode()[-2000:]

    salida = _correr("ssh-keyscan", "-t", "ed25519", "127.0.0.1").stdout.decode()
    linea = next(l for l in salida.splitlines() if l and not l.startswith("#")).split()
    assert linea[1] == "ssh-ed25519"
    DS.guardar(estado, NOMBRE, host="127.0.0.1", puerto=22, usuario="root", modo="restringido", tipo=linea[1],
               blob=linea[2])

    # La configuración firmada: lo que la bóveda puede tocar en la máquina.
    cfg = {"version": 1, "serie": 1, "nodo": NOMBRE,
           "maquina": {"ficheros": {ENV: "0600"}, "directorios_compose": [], "unidades": [], "contenedores": {},
                       "postgres": {}, "autorizadas": {USUARIO: ["boveda:deploy"]}}}
    contenido = json.dumps(cfg, sort_keys=True).encode()
    (d / "cfg").write_bytes(contenido)
    assert _correr("ssh-keygen", "-Y", "sign", "-f", str(firma), "-n", of.ESPACIO_FIRMA, str(d / "cfg")).returncode == 0
    from boveda import nodos_config as NCfg
    from boveda.conectores import operaciones as op
    conexion = op.Conexion(host="127.0.0.1", clave=clave, known_hosts=estado / DS.KNOWN_HOSTS)
    confirmacion = op.Orden({NOMBRE: conexion}, topologia=None).configurar_nodo(
        NOMBRE, NCfg.envolver(contenido, (d / "cfg.sig").read_bytes()))
    assert confirmacion.startswith("serie 1 ")
    yield {"estado": estado, "clave": clave, "dir": d}
    _correr("sudo", "rm", "-rf", RAIZ)
    _correr("sudo", "userdel", "-r", USUARIO)


@pytest.fixture
def conector(destino, monkeypatch):
    from boveda.conectores import elegir
    from boveda.motor import datos as D
    monkeypatch.setenv(elegir.VARIABLE, str(destino["estado"] / "nodos-conectados.json"))
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    monkeypatch.delenv("BOVEDA_FIRMAR_NODOS", raising=False)
    return elegir.conector(D.Topologia())


def test_el_receptor_contesta_con_su_version(conector):
    from boveda.conectores import orden_forzada as of
    inv = conector.inventario_maquina(NOMBRE)
    assert inv["receptor"] == of.VERSION_RECEPTOR


def test_explorar_por_ssh_trae_nombres_y_ningun_valor(conector):
    from boveda.motor import nodos as MN
    d = MN.explorar(conector, conector.lugar(NOMBRE))
    assert [ENV, ["API", "DB_PASSWORD", "PUERTO"]] in [[f[0], f[3]] for f in d["ficheros"]]
    assert "supersecreto" not in json.dumps(d)
    assert any(u.startswith("ssh") for u in d["servicios"]["systemd"])


def test_importar_lee_el_fichero_y_declara_huellas(conector, monkeypatch):
    from boveda.motor import adopcion as AD
    from boveda.motor import huellas as H
    monkeypatch.setattr(AD, "_transporte_orden", lambda: conector)
    monkeypatch.setattr(H, "cargar_pimienta", lambda: b"pimienta-ci")
    r = AD.importar_env({"ct": NOMBRE, "ruta": ENV, "secretos": {"DB_PASSWORD": "app_db_password"}})
    assert r["ok"], r
    assert "DB_PASSWORD=${SECRET:app_db_password}" in r["plantilla"] and "supersecreto" not in r["plantilla"]
    assert r["huellas"]["DB_PASSWORD"] == H.hp("supersecreto", b"pimienta-ci")


def test_entregar_por_ssh_cambia_solo_su_linea(conector):
    from boveda.motor import escritores
    assert escritores.escribir(NOMBRE, "env_linea", ENV, "API=nuevo", clave="API", conector=conector)
    texto = conector.leer(conector.lugar(NOMBRE), ENV).decode()
    assert "API=nuevo" in texto and "DB_PASSWORD=supersecreto" in texto


def test_vivo_por_ssh_lee_lo_vivo_y_el_fichero(conector):
    """Lo que usa el verificador antes de rotar: por la orden forzada, no con un guion libre."""
    from boveda.motor.verificacion import vivo as V
    d = conector.vivo(conector.lugar(NOMBRE), ["API"])
    assert isinstance(d["ficheros"].get(ENV), int)
    texto = conector.leer(conector.lugar(NOMBRE), ENV).decode()
    assert V.valor_de_linea(V.linea_de_variable(texto, "DB_PASSWORD")) == "supersecreto"


def test_buscar_copias_por_ssh_en_el_destino(conector):
    import hashlib
    res, completo = conector.huellas_copias(conector.lugar(NOMBRE), [hashlib.sha256(b"supersecreto").hexdigest()])
    assert (hashlib.sha256(b"supersecreto").hexdigest(), ENV) in res


def test_fuera_de_lo_firmado_no_se_escribe(conector):
    from boveda.conectores import operaciones as op
    contenido = b"X=1\n"
    with pytest.raises(op.ErrorOrden):
        conector.escribir(conector.lugar(NOMBRE), f"{RAIZ}/app/otro.env", contenido, "0600", "nuevo")


def test_la_clave_no_da_una_shell(destino):
    """Con la clave de la bóveda, `ssh root@máquina id` no ejecuta nada: el receptor rechaza lo que no es suyo."""
    from boveda import destinos as DS
    r = _correr("ssh", "-i", str(destino["clave"]), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                "-o", f"UserKnownHostsFile={destino['estado'] / DS.KNOWN_HOSTS}", "-o", "StrictHostKeyChecking=yes",
                "root@127.0.0.1", "id")
    assert r.returncode != 0 and b"uid=" not in r.stdout


def test_leer_para_adoptar_no_sale_de_las_raices(conector):
    from boveda.conectores import operaciones as op
    with pytest.raises(op.ErrorOrden):
        conector.leer_adoptar(conector.lugar(NOMBRE), "/root/.ssh/authorized_keys")
    with pytest.raises(op.ErrorOrden):
        conector.leer_adoptar(conector.lugar(NOMBRE), "/etc/shadow")


# ── 0.7.3: authorized_keys de un usuario de la máquina ─────────────────────────────────────────────

def _entrar(destino, privada, usuario=USUARIO):
    from boveda import destinos as DS
    from boveda.motor import claves as C
    f = destino["dir"] / "entrar"
    f.write_text(C.fichero_ssh(privada))
    f.chmod(0o600)
    return _correr("ssh", "-i", str(f), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                   "-o", f"UserKnownHostsFile={destino['estado'] / DS.KNOWN_HOSTS}", "-o", "StrictHostKeyChecking=yes",
                   f"{usuario}@127.0.0.1", "id", "-un")


def test_la_clave_entregada_en_authorized_keys_abre_sesion(destino, conector):
    from boveda.motor import claves as C
    from boveda.motor import escritores
    vieja, nueva = C.generar("ssh"), C.generar("ssh")
    assert _entrar(destino, vieja).returncode != 0
    assert escritores.escribir(NOMBRE, "authorized_keys", USUARIO, vieja, conector=conector, secreto="deploy")
    r = _entrar(destino, vieja)
    assert r.returncode == 0 and r.stdout.decode().strip() == USUARIO, r.stderr.decode()[-500:]
    # La rotación: primero las dos valen; al final, solo la nueva.
    assert escritores.escribir(NOMBRE, "authorized_keys_anadir", USUARIO, nueva, conector=conector, secreto="deploy")
    assert _entrar(destino, vieja).returncode == 0 and _entrar(destino, nueva).returncode == 0
    assert escritores.escribir(NOMBRE, "authorized_keys", USUARIO, nueva, conector=conector, secreto="deploy")
    assert _entrar(destino, vieja).returncode != 0 and _entrar(destino, nueva).returncode == 0
    lineas = conector.autorizadas(conector.lugar(NOMBRE), USUARIO)
    assert lineas == [" ".join(C.publica("ssh", nueva).split()[:2]) + " boveda:deploy"]
    r = _correr("sudo", "stat", "-c", "%U %a", f"/home/{USUARIO}/.ssh/authorized_keys")
    assert r.stdout.decode().split() == [USUARIO, "600"], "lo escribe el usuario, no root"


def test_authorized_keys_de_root_no_se_toca(conector):
    from boveda.conectores import operaciones as op
    from boveda.motor import claves as C
    with pytest.raises(op.ErrorOrden):
        conector.autorizar(conector.lugar(NOMBRE), "root", "boveda:deploy",
                           " ".join(C.publica("ssh", C.generar("ssh")).split()[:2]))
    with pytest.raises(op.ErrorOrden):
        conector.autorizar(conector.lugar(NOMBRE), USUARIO, "boveda:otra",
                           " ".join(C.publica("ssh", C.generar("ssh")).split()[:2]))


def test_la_clave_de_la_boveda_no_se_reescribe_como_libre(destino, conector):
    """Si la pública de la bóveda (la de root, restringida) se pidiera para otro usuario, se rechaza igual que
    cualquier línea que ya esté sin la marca: aquí, la ponemos a mano en el usuario y se pide autorizarla."""
    from boveda.conectores import operaciones as op
    propia = " ".join(destino["clave"].with_suffix(".pub").read_text().split()[:2])
    ak = f"/home/{USUARIO}/.ssh/authorized_keys"
    previo = _correr("sudo", "cat", ak).stdout
    assert _correr("sudo", "-u", USUARIO, "sh", "-c", f"printf '%s\\n' '{propia} a-mano' >> {ak}").returncode == 0
    try:
        with pytest.raises(op.ErrorOrden):
            conector.autorizar(conector.lugar(NOMBRE), USUARIO, "boveda:deploy", propia)
    finally:
        _correr("sudo", "-u", USUARIO, "tee", ak, entrada=previo)


def test_rotar_la_clave_de_entrada_por_ssh(destino, conector):
    """0.7.3: la clave nueva se suma por la conexión de ahora, entra sola y deja fuera a la vieja; luego se deshace."""
    from boveda import destinos as DS
    from boveda.conectores import operaciones as op
    vieja = " ".join(destino["clave"].with_suffix(".pub").read_text().split()[:2])
    nueva_f = destino["dir"] / "nueva"
    assert _correr("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "boveda-nodos", "-f", str(nueva_f)).returncode == 0
    nueva = " ".join((destino["dir"] / "nueva.pub").read_text().split()[:2])

    def con(clave):
        cx = op.Conexion(host="127.0.0.1", clave=clave, known_hosts=destino["estado"] / DS.KNOWN_HOSTS, con_vieja=False)
        return op.Orden({NOMBRE: cx}, topologia=None)
    lugar = op.Lugar(NOMBRE, op.of.OBJETIVO_LOCAL)
    assert con(destino["clave"]).entrada(lugar, "leer") == [vieja]
    with pytest.raises(op.ErrorConexion):
        con(nueva_f).entrada(lugar, "leer")
    assert conector.entrada(lugar, "anadir", nueva) == [vieja, nueva]
    assert con(nueva_f).entrada(lugar, "dejar", nueva) == [nueva]
    with pytest.raises(op.ErrorConexion):
        con(destino["clave"]).entrada(lugar, "leer")
    r = _correr("sudo", "grep", "-c", "restrict", "/root/.ssh/authorized_keys")
    assert r.stdout.decode().strip() == "1"
    # Deshacer, para que el resto siga con la clave de siempre.
    assert con(nueva_f).entrada(lugar, "anadir", vieja) == [nueva, vieja]
    assert con(destino["clave"]).entrada(lugar, "dejar", vieja) == [vieja]
