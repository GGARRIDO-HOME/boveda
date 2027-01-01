"""0.9.3: el catálogo de root (docs/DISENO-0.9.md §3). Cada operación solo con el nivel `root` y dentro de `firmada`;
lo que ni root toca (límites, receptor, authorized_keys enteros, la línea de la bóveda). Usuarios, `id`, `runuser`,
`useradd` y `systemctl` son falsos: nunca se toca una casa de verdad. Las claves de prueba se generan en tmp."""
import base64
import hashlib
import json
import os

import pytest

from orden_fakes import Banco
from test_092_firma import Llave, _sobre
from boveda.conectores import orden_forzada as of


def _publica(semilla: bytes = b"") -> str:
    cuerpo = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + (hashlib.sha256(semilla).digest() if semilla
                                                                else os.urandom(32))
    return "ssh-ed25519 " + base64.b64encode(cuerpo).decode()


@pytest.fixture(scope="module")
def llave():
    return Llave(nombre="dedo")


@pytest.fixture
def banco(tmp_path, llave):
    b = Banco(tmp_path)
    casas = {"git": tmp_path / "casas" / "git", "root": tmp_path / "casas" / "root"}
    for c in casas.values():
        (c / ".ssh").mkdir(parents=True)
    b.propia = _publica(b"la-de-la-boveda")
    (casas["git"] / ".ssh" / "authorized_keys").write_text(
        f'restrict,command="/usr/bin/python3 -I /usr/local/lib/boveda/orden_forzada.py" {b.propia} boveda\n'
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOTRAOTRAOTRAOTRAOTRAOTRAOTRAOTRAOTRAOTRAOTR yo@portatil\n")
    falsos = {
        "getent": "#!/bin/sh\ncase \"$2\" in git) echo \"git:x:1500:1500::%s:/bin/sh\" ;; root) echo \"root:x:0:0::%s:/bin/sh\" ;;"
                  " *) exit 2 ;; esac\n" % (casas["git"], casas["root"]),
        "id": "#!/bin/sh\n[ \"$1\" = -u ] && shift\n[ \"$1\" = root ] && echo 0 || echo 1500\n",
        "runuser": "#!/bin/sh\necho \"runuser $*\" >> %s\n[ \"$1\" = -u ] || exit 99\nshift 2\n[ \"$1\" = -- ] && shift\n"
                   "exec \"$@\"\n" % (tmp_path / "runuser.log"),
        "useradd": "#!/bin/sh\necho \"useradd $*\" >> %s\n" % (tmp_path / "usuarios.log"),
        "usermod": "#!/bin/sh\necho \"usermod $*\" >> %s\n" % (tmp_path / "usuarios.log"),
    }
    for nombre, cuerpo in falsos.items():
        (b.bin / nombre).write_text(cuerpo)
        (b.bin / nombre).chmod(0o755)
    b.limites["passkeys"] = [llave.pk]
    b.limites["niveles"] = {"201": "root", "nodo": "root"}
    b.escribir_config()
    b.casas = casas
    return b


def _root(banco, llave, objetivo, op, args, contenido=b""):
    sobre = _sobre(llave, [("nodo-prueba", op, [objetivo, *args], contenido)], contenido)
    rc, out, err = banco.orden(f"firmada {objetivo} 0", entrada=sobre)
    return rc, out.decode(), err


def _ak(banco, quien="git"):
    return (banco.casas[quien] / ".ssh" / "authorized_keys").read_text()


# ── las reglas: nivel y firma ────────────────────────────────────────────────

def test_root_solo_firmado_y_con_nivel_root(banco, llave):
    rc, _o, err = banco.orden("root_servicio 201 nginx.service reiniciar")
    assert rc == of.FIRMA and "firma de tu passkey" in err
    banco.limites["niveles"] = {"201": "secretos"}
    banco.escribir_config()
    rc, _o, err = _root(banco, llave, "201", "root_servicio", ["nginx.service", "reiniciar"])
    assert rc == of.RECHAZO and "nivel «root»" in err
    assert not any(c[0] == "systemctl" for c in banco.ejecutado())
    # La configuración firmada puede bajarlo (la bóveda renuncia), y entonces tampoco.
    banco.limites["niveles"] = {"201": "root"}
    banco.cfg["niveles"] = {"201": "lectura"}
    banco.escribir_config()
    rc, _o, err = _root(banco, llave, "201", "root_servicio", ["nginx.service", "reiniciar"])
    assert rc == of.RECHAZO and "nivel «root»" in err


def test_todas_las_del_catalogo_piden_root_y_firma():
    assert of.OPERACIONES_DE_ROOT == {op for op in of.OPERACIONES if op.startswith("root_")}
    for op in of.OPERACIONES_DE_ROOT:
        assert of.nivel_necesario(op) == "root" and of.necesita_firma(op, ["201"], {})


# ── claves ───────────────────────────────────────────────────────────────────

def test_generar_una_clave_deja_la_privada_alli(banco, llave):
    rc, out, err = _root(banco, llave, "201", "root_clave_generar", ["git", "id_ed25519_copias"])
    assert rc == 0, err
    privada = banco.casas["git"] / ".ssh" / "id_ed25519_copias"
    assert privada.exists() and oct(privada.stat().st_mode)[-3:] == "600"
    assert out.startswith("ssh-ed25519 ") and len(out.split()) == 2 and "PRIVATE" not in out
    assert of.linea_autorizable(out.strip().encode())
    assert (banco.casas["git"] / ".ssh" / "id_ed25519_copias.pub").read_text().split()[:2] == out.split()
    assert "runuser -u git" in (banco.raiz / "runuser.log").read_text(), "como el usuario, no como root"
    assert "firmada por la passkey «dedo»" in banco.registro_texto()
    # No se pisa una que ya está.
    rc, _o, err = _root(banco, llave, "201", "root_clave_generar", ["git", "id_ed25519_copias"])
    assert rc == of.CAMBIO and "no se pisa" in err
    rc, out, err = _root(banco, llave, "201", "root_clave_borrar", ["git", "id_ed25519_copias"])
    assert rc == 0 and not privada.exists() and not privada.with_suffix(".pub").exists(), err
    rc, _o, _e = _root(banco, llave, "201", "root_clave_borrar", ["git", "id_ed25519_copias"])
    assert rc == of.NO_EXISTE


def test_generar_no_sigue_un_ssh_enlazado(banco, llave, tmp_path):
    ssh = banco.casas["git"] / ".ssh"
    (ssh / "authorized_keys").unlink()
    ssh.rmdir()
    otro = tmp_path / "otro"
    otro.mkdir()
    ssh.symlink_to(otro)
    rc, _o, err = _root(banco, llave, "201", "root_clave_generar", ["git", "k"])
    assert rc == of.RECHAZO and not list(otro.iterdir()), err


def test_generar_no_da_por_buena_cualquier_salida(banco, llave):
    (banco.bin / "ssh-keygen").write_text('#!/bin/sh\nwhile [ "$1" != -f ]; do shift; done\necho basura > "$2.pub"; : > "$2"\n')
    (banco.bin / "ssh-keygen").chmod(0o755)
    rc, out, err = _root(banco, llave, "201", "root_clave_generar", ["git", "k"])
    assert rc == of.FALLO and not out and "forma esperada" in err


@pytest.mark.parametrize("args", [["git", "../x"], ["git", ".oculta"], ["Git", "k"], ["git", "a/b"]])
def test_generar_valida_los_nombres(banco, llave, args):
    rc, _o, _e = _root(banco, llave, "201", "root_clave_generar", args)
    assert rc != 0


# ── authorized_keys ──────────────────────────────────────────────────────────

def test_autorizar_anade_con_sus_restricciones(banco, llave):
    k = _publica()
    datos = {"clave": k, "from": "192.168.1.10,10.0.0.0/8", "command": "/usr/local/bin/copias", "restrict": True,
             "comentario": "boveda:copias"}
    rc, out, err = _root(banco, llave, "201", "root_autorizar", ["git", "anadir"], json.dumps(datos).encode())
    assert rc == 0 and out.strip() == "hecho", err
    assert _ak(banco).endswith(f'restrict,from="192.168.1.10,10.0.0.0/8",command="/usr/local/bin/copias" {k} '
                               "boveda:copias\n")
    assert oct((banco.casas["git"] / ".ssh" / "authorized_keys").stat().st_mode)[-3:] == "600"
    antes = _ak(banco)
    rc, out, _e = _root(banco, llave, "201", "root_autorizar", ["git", "anadir"], json.dumps(datos).encode())
    assert rc == 0 and out.strip() == "ya" and _ak(banco) == antes
    rc, out, err = _root(banco, llave, "201", "root_autorizar", ["git", "quitar"], k.encode())
    assert rc == 0 and k.split()[1] not in _ak(banco), err
    assert "yo@portatil" in _ak(banco) and banco.propia in _ak(banco), "las demás líneas se quedan"


def test_autorizar_no_toca_la_linea_de_la_boveda(banco, llave):
    antes = _ak(banco)
    rc, _o, err = _root(banco, llave, "201", "root_autorizar", ["git", "quitar"], banco.propia.encode())
    assert rc == of.RECHAZO and "rotación" in err and _ak(banco) == antes
    rc, _o, err = _root(banco, llave, "201", "root_autorizar", ["git", "anadir"],
                        json.dumps({"clave": banco.propia}).encode())
    assert rc == of.RECHAZO and _ak(banco) == antes, "su clave sin el command= sería una puerta trasera"


def test_quitar_compara_la_clave_entera(banco, llave):
    """Una clave que es el principio de otra (y vale como clave) no se lleva por delante la de la persona."""
    persona = _publica(b"persona")
    (banco.casas["git"] / ".ssh" / "authorized_keys").write_text(f"{persona} yo@casa\n")
    blob = persona.split()[1]
    corta = "ssh-ed25519 " + blob[:48]
    assert of.linea_autorizable(corta.encode())
    rc, _o, _e = _root(banco, llave, "201", "root_autorizar", ["git", "quitar"], corta.encode())
    assert rc == of.NO_EXISTE and persona in _ak(banco)
    # Con las dos, quitar la corta deja la de la persona.
    (banco.casas["git"] / ".ssh" / "authorized_keys").write_text(f"{corta} otra\n{persona} yo@casa\n")
    rc, _o, err = _root(banco, llave, "201", "root_autorizar", ["git", "quitar"], corta.encode())
    assert rc == 0 and _ak(banco) == f"{persona} yo@casa\n", err


def test_autorizar_en_root_de_proxmox_sigue_solo_su_enlace(banco, llave, tmp_path):
    ak = banco.casas["root"] / ".ssh" / "authorized_keys"
    otro = tmp_path / "cualquiera"
    otro.write_text("")
    ak.symlink_to(otro)
    rc, _o, err = _root(banco, llave, "201", "root_autorizar", ["root", "anadir"],
                        json.dumps({"clave": _publica()}).encode())
    assert rc == of.RECHAZO and otro.read_text() == "", err


@pytest.mark.parametrize("datos,motivo", [
    ({"clave": "ssh-ed25519 AAAA"}, "tipo blob"),
    ({"clave": None, "from": "x"}, "tipo blob"),
    ({"clave": "K", "from": '1.2.3.4" ,command="sh'}, "from no válido"),
    ({"clave": "K", "command": 'sh -c "x"'}, "command no válido"),
    ({"clave": "K", "command": "/usr/bin/python3 /usr/local/lib/boveda/orden_forzada.py"}, "command no válido"),
    ({"clave": "K", "comentario": "libre"}, "boveda:NOMBRE"),
    ({"clave": "K", "otra": 1}, "campos"),
])
def test_la_linea_de_autorizar_se_arma_validada(datos, motivo):
    datos = {k: (_publica() if v == "K" else v) for k, v in datos.items()}
    with pytest.raises(of.Parada, match=motivo):
        of.linea_root_autorizar(json.dumps(datos).encode())
    with pytest.raises(of.Parada, match="JSON"):
        of.linea_root_autorizar(b"\xff")
    k = _publica()
    assert of.linea_root_autorizar(json.dumps({"clave": k + " comentario-suelto"}).encode()) == k.encode()


# ── ficheros ─────────────────────────────────────────────────────────────────

def test_leer_y_escribir_fuera_de_las_raices(banco, llave, tmp_path):
    fuera = tmp_path / "sistema" / "etc"
    fuera.mkdir(parents=True)
    ruta = str(fuera / "nginx.conf")
    contenido = b"worker_processes 2;\n"
    args = [ruta, "0644", "nuevo", "-", "20261221-120000", hashlib.sha256(contenido).hexdigest()]
    rc, out, err = _root(banco, llave, "201", "root_fichero_escribir", args, contenido)
    assert rc == 0 and out.startswith("sha256 " + hashlib.sha256(contenido).hexdigest()), err
    assert open(ruta, "rb").read() == contenido
    rc, out, err = _root(banco, llave, "201", "root_fichero_leer", [ruta])
    assert rc == 0 and out.encode() == contenido, err
    # Sustituirlo pide la huella de lo que hay (y deja copia).
    nuevo = b"worker_processes 4;\n"
    rc, _o, _e = _root(banco, llave, "201", "root_fichero_escribir",
                       [ruta, "-", "nuevo", "-", "20261221-120001", hashlib.sha256(nuevo).hexdigest()], nuevo)
    assert rc == of.CAMBIO
    rc, _o, err = _root(banco, llave, "201", "root_fichero_escribir",
                        [ruta, "-", hashlib.sha256(contenido).hexdigest(), "-", "20261221-120002",
                         hashlib.sha256(nuevo).hexdigest()], nuevo)
    assert rc == 0 and open(ruta, "rb").read() == nuevo and os.path.exists(ruta + ".bak-20261221-120002"), err
    # Lo firmado es este contenido, pero la huella anunciada en la orden es otra: no se empieza a escribir.
    otro = str(fuera / "otro.conf")
    rc, _o, err = _root(banco, llave, "201", "root_fichero_escribir",
                        [otro, "-", "nuevo", "-", "20261221-120003", hashlib.sha256(b"distinto").hexdigest()], nuevo)
    assert rc == of.RECHAZO and "no es el anunciado" in err and not os.path.exists(otro)
    assert not [f for f in os.listdir(fuera) if f.startswith(".boveda-")]


@pytest.mark.parametrize("ruta", ["/etc/boveda/orden-forzada-limites.json", "/usr/local/lib/boveda/orden_forzada.py",
                                  "/var/lib/boveda/firmas-usadas.json", "/etc/pve/priv/authorized_keys",
                                  "/root/.ssh/authorized_keys", "/home/git/.ssh/authorized_keys2"])
def test_lo_protegido_no_se_toca(banco, llave, ruta):
    assert of.ruta_protegida(ruta)
    rc, _o, err = _root(banco, llave, "201", "root_fichero_leer", [ruta])
    assert rc == of.RECHAZO and "ni el root" in err
    c = b"x\n"
    rc, _o, _e = _root(banco, llave, "201", "root_fichero_escribir",
                       [ruta, "-", "nuevo", "-", "20261221-120000", hashlib.sha256(c).hexdigest()], c)
    assert rc == of.RECHAZO


def test_un_enlace_hacia_lo_protegido_se_mira_en_la_maquina(banco, llave, tmp_path):
    """Por la ruta no se ve: el enlace se resuelve en la máquina (GUION_ROOT_GUARDA)."""
    (tmp_path / "atajo").symlink_to("/usr/local/lib/boveda")
    (tmp_path / "ak").symlink_to(banco.casas["git"] / ".ssh" / "authorized_keys")
    for ruta in (str(tmp_path / "atajo" / "orden_forzada.py"), str(tmp_path / "ak")):
        assert not of.ruta_protegida(ruta)
        rc, _o, err = _root(banco, llave, "201", "root_fichero_leer", [ruta])
        assert rc == of.RECHAZO and "ni el root" in err, (ruta, err)
    antes = _ak(banco)
    c = b"ssh-ed25519 AAAA x\n"
    rc, _o, _e = _root(banco, llave, "201", "root_fichero_escribir",
                       [str(tmp_path / "ak"), "-", hashlib.sha256(antes.encode()).hexdigest(), "-",
                        "20261221-120000", hashlib.sha256(c).hexdigest()], c)
    assert rc == of.RECHAZO and _ak(banco) == antes


# ── servicios y usuarios ─────────────────────────────────────────────────────

def test_servicios(banco, llave):
    rc, out, err = _root(banco, llave, "201", "root_servicio", ["nginx.service", "reiniciar"])
    assert rc == 0 and out.strip() == "active", err
    assert ["systemctl", "restart", "--", "nginx.service"] in banco.ejecutado()
    for unidad in ("ssh", "sshd.service", "pveproxy"):
        rc, _o, err = _root(banco, llave, "nodo", "root_servicio", [unidad, "parar"])
        assert rc == of.RECHAZO and "sin entrar" in err
    rc, _o, err = _root(banco, llave, "nodo", "root_servicio", ["sshd", "reiniciar"])
    assert rc == 0, err


def test_usuarios(banco, llave):
    rc, _o, err = _root(banco, llave, "201", "root_usuario", ["root", "bloquear"])
    assert rc == of.RECHAZO and "root no se" in err
    rc, _o, _e = _root(banco, llave, "201", "root_usuario", ["git", "crear"])
    assert rc == of.CAMBIO, "ya existe"
    rc, out, err = _root(banco, llave, "201", "root_usuario", ["git", "bloquear"])
    assert rc == 0 and out.strip() == "hecho", err
    rc, _o, err = _root(banco, llave, "201", "root_usuario", ["nadie", "desbloquear"])
    assert rc == of.NO_EXISTE
    log = (banco.raiz / "usuarios.log").read_text()
    assert "usermod --lock --expiredate 1 -- git" in log and "useradd" not in log


def test_un_ct_fuera_de_los_limites_tampoco(banco, llave):
    banco.limites["excluidos"] = ["201"]
    banco.escribir_config()
    rc, _o, _e = _root(banco, llave, "201", "root_servicio", ["nginx.service", "reiniciar"])
    assert rc == of.RECHAZO


# ── la bóveda: el motor (motor/root.py) ──────────────────────────────────────

from boveda.conectores import operaciones as op                      # noqa: E402
from boveda.motor import root as MR                                   # noqa: E402


class _Conector:
    """Lo justo de elegir.OrdenFirmada: un nodo «nodo5» con el CT 205, un destino restringido y uno libre."""

    def __init__(self):
        self.conexiones = {"nodo5": object(), "vps": object()}
        self.libres = type("L", (), {"conexiones": {"suelto": object()}})()
        self.mandadas = []

    def lugar(self, ct):
        return op.Lugar("vps", "local") if ct == "vps" else op.Lugar("nodo5" if ct.isdigit() else ct, ct)

    def lugar_nodo(self, nodo):
        return op.Lugar(nodo, "nodo")

    def firmada(self, lugar, firmado, contenido):
        self.mandadas.append((lugar, firmado, contenido))
        return b"hecho\n"


def _pedido(**kw):
    return {"sitio": {"clase": "maquina", "nombre": "205"}, "op": "root_servicio", "args": ["nginx", "reiniciar"],
            "contenido": "", **kw}


def test_el_motor_arma_y_manda_solo_lo_firmado():
    c = _Conector()
    p = MR.preparar(c, _pedido(), ahora=1_000)
    lote = base64.b64decode(p["lote"])
    assert p["nodo"] == "nodo5" and p["objetivo"] == "205"
    assert json.loads(lote)["ordenes"] == [{"nodo": "nodo5", "op": "root_servicio", "args": ["205", "nginx", "reiniciar"],
                                           "contenido": hashlib.sha256(b"").hexdigest()}]
    firma = {"id": "x"}
    assert MR.enviar(c, {**_pedido(), "lote": p["lote"], "firma": firma}) == {"ok": True, "salida": "hecho\n"}
    (lugar, (l, f, i), contenido), = c.mandadas
    assert lugar == op.Lugar("nodo5", "205") and l == lote and f == firma and i == 0 and contenido is None
    # Otra orden con ese lote: no se manda.
    with pytest.raises(MR.ErrorRoot, match="no es esta orden"):
        MR.enviar(c, {**_pedido(args=["nginx", "parar"]), "lote": p["lote"], "firma": firma})
    with pytest.raises(MR.ErrorRoot, match="no es esta orden"):
        MR.enviar(c, {**_pedido(sitio={"clase": "maquina", "nombre": "vps"}), "lote": p["lote"], "firma": firma})
    assert len(c.mandadas) == 1


def test_el_motor_valida_antes_de_armar():
    c = _Conector()
    for malo, motivo in [(_pedido(op="leer"), "no válida"), (_pedido(args=["nginx"]), "espera"),
                         (_pedido(sitio={"clase": "maquina", "nombre": "suelto"}), "libre"),
                         (_pedido(sitio={"clase": "maquina", "nombre": "otro"}), "receptor"),
                         (_pedido(op="root_autorizar", args=["git", "anadir"]), "lleva contenido"),
                         (_pedido(contenido="no base64!"), "contenido")]:
        with pytest.raises(MR.ErrorRoot, match=motivo):
            MR.preparar(c, malo)
    p = MR.preparar(c, _pedido(sitio={"clase": "nodo", "nombre": "nodo5"}))
    assert json.loads(base64.b64decode(p["lote"]))["ordenes"][0]["args"][0] == "nodo"


# ── la web: «Root (firmado)», el resultado y renunciar a un nivel ────────────

from conftest import Navegador, hacer_config                          # noqa: E402
from test_050_web_inventario import BLOB                              # noqa: E402
from test_092_firma import ORIGEN, RP_ID, _alta, _assertion          # noqa: E402
from boveda import app as APP                                         # noqa: E402
from boveda import claves_fuera as CF                                 # noqa: E402
from boveda import niveles as NV                                      # noqa: E402
from boveda import nodos_conexion as NC                               # noqa: E402
from boveda.app import create_app                                     # noqa: E402


@pytest.fixture
def web(tmp_path, estado, doble, reloj, desbloqueo_simulado, monkeypatch, llave):
    datos = tmp_path / "datos"
    datos.mkdir()
    (datos / "boveda.yaml").write_text("topologia: {}\n")
    nav = Navegador(create_app(hacer_config(estado, datos=datos, url=ORIGEN), motor=doble, reloj=reloj),
                    HTTP_HOST=RP_ID, wsgi_url_scheme="https")
    nav.get("/")
    assert nav.desbloquear().status_code == 302
    NC.guardar(estado, "nodo5", "192.0.2.5", 22, "ssh-ed25519", BLOB)
    monkeypatch.setattr(type(doble), "inventario_nodo",
                        [{**g, "nivel": "root" if g["id"] == "205" else "secretos"} for g in doble.inventario_nodo])
    nav.post("/nodos/nodo5/inventario", {})
    assert NV.nivel(estado, "205") == "root"
    _alta(estado, llave)
    monkeypatch.setattr(APP, "_hay_canal", lambda: True)
    return nav


def _firmar(web, llave):
    reto = base64.urlsafe_b64decode(json.loads(web.post("/firmar/opciones", {}).get_data())["challenge"] + "=")
    r = web.post("/firmar/enviar", {"respuesta": _assertion(llave, reto)})
    assert r.status_code == 200, r.get_data(as_text=True)
    return web.get(json.loads(r.get_data())["ir"])


def test_generar_una_clave_desde_la_web(web, estado, doble, llave):
    html = web.get("/maquinas/205?ver=acceso").get_data(as_text=True)
    assert 'id="root-firmado"' in html and 'id="root-sin-canal"' not in html
    r = web.post("/root/maquina/205", {"op": "root_clave_generar", "usuario": "www-data", "nombre": "id_ed25519_copias"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/firmar")
    assert "Con root en 205: generar la clave ~www-data/.ssh/id_ed25519_copias." in web.get("/firmar").get_data(as_text=True)
    assert not doble.root_enviados, "sin firma no sale nada"
    html = _firmar(web, llave).get_data(as_text=True)
    (p,) = doble.root_enviados
    lote = base64.b64decode(p["lote"])
    assert of.firma_webauthn_valida(llave.pk, hashlib.sha256(lote).digest(), p["firma"]) == ""
    assert json.loads(lote)["ordenes"][0] == {"nodo": "nodo5", "op": "root_clave_generar",
                                              "args": ["205", "www-data", "id_ed25519_copias"],
                                              "contenido": hashlib.sha256(b"").hexdigest()}
    assert 'id="root-publica"' in html and "privada no ha salido" in html
    (c,) = CF.cargar(estado)
    assert (c["lugar"], c["usuario"], c["nombre"]) == ("205", "www-data", "id_ed25519_copias")
    assert "Hecho con root en 205" in (estado / "avisos.jsonl").read_text()
    html = web.get("/claves-ssh?ver=servicios").get_data(as_text=True)
    assert 'id="claves-fuera"' in html and c["huella"] in html
    assert web.get("/root/resultado").status_code == 404, "el resultado se enseña una vez"
    # Borrarla la quita de las claves de fuera.
    web.post("/root/maquina/205", {"op": "root_clave_borrar", "usuario": "www-data", "nombre": "id_ed25519_copias"})
    _firmar(web, llave)
    assert CF.cargar(estado) == []


def test_escribir_un_fichero_lleva_su_contenido_firmado(web, doble, llave):
    texto = "worker_processes 2;\r\n"
    web.post("/root/maquina/205", {"op": "root_fichero_escribir", "ruta": "/etc/nginx/nginx.conf", "contenido": texto})
    _firmar(web, llave)
    (p,) = doble.root_enviados
    contenido = base64.b64decode(p["contenido"])
    assert contenido == b"worker_processes 2;\n"
    orden = json.loads(base64.b64decode(p["lote"]))["ordenes"][0]
    assert orden["contenido"] == hashlib.sha256(contenido).hexdigest() == orden["args"][-1]
    assert orden["args"][1:5] == ["/etc/nginx/nginx.conf", "-", "nuevo", "-"]


def test_leer_un_fichero_se_ensena_y_no_se_guarda(web, estado, doble, llave):
    doble.respuesta_root = {"ok": True, "salida": "user www-data;\n"}
    web.post("/root/maquina/205", {"op": "root_fichero_leer", "ruta": "/etc/nginx/nginx.conf"})
    html = _firmar(web, llave).get_data(as_text=True)
    assert 'id="root-leido"' in html and hashlib.sha256(b"user www-data;\n").hexdigest() in html
    assert "www-data;" not in (estado / "avisos.jsonl").read_text()


def test_lo_que_falla_se_dice_y_se_avisa(web, estado, doble, llave):
    doble.respuesta_root = {"error": "root_servicio: no existe", "codigo": "NoExiste"}
    web.post("/root/maquina/205", {"op": "root_servicio", "unidad": "nginx.service", "accion": "reiniciar"})
    html = _firmar(web, llave).get_data(as_text=True)
    assert "No se pudo" in html and "no existe" in html
    assert "No se pudo con root en 205" in (estado / "avisos.jsonl").read_text()


@pytest.mark.parametrize("form,motivo", [
    ({"op": "root_fichero_leer", "ruta": "/etc/boveda/orden-forzada-limites.json"}, "ni el root"),
    ({"op": "root_fichero_leer", "ruta": "/root/.ssh/authorized_keys"}, "ni el root"),
    ({"op": "root_servicio", "unidad": "sshd", "accion": "parar"}, "sin entrar"),
    ({"op": "root_usuario", "usuario": "root", "accion": "bloquear"}, "root no se"),
    ({"op": "root_autorizar", "usuario": "git", "accion": "anadir", "clave": "ssh-ed25519 AAAA"}, "tipo blob"),
    ({"op": "ejecutar", "usuario": "git"}, "no existe"),
    ({"op": "root_clave_generar", "usuario": "git", "nombre": "../x"}, "no válido"),
])
def test_la_web_no_pide_firmar_lo_que_no_vale(web, doble, form, motivo):
    r = web.post("/root/maquina/205", form)
    assert r.status_code == 400 and motivo in r.get_data(as_text=True)
    assert web.post("/firmar/opciones", {}).status_code == 409 and not doble.root_enviados


def test_sin_canal_no_hay_root(web, monkeypatch):
    monkeypatch.setattr(APP, "_hay_canal", lambda: False)
    html = web.get("/maquinas/205?ver=acceso").get_data(as_text=True)
    assert 'id="root-sin-canal"' in html and "<fieldset disabled>" in html
    r = web.post("/root/maquina/205", {"op": "root_servicio", "unidad": "nginx", "accion": "reiniciar"})
    assert r.status_code == 409


def test_sin_nivel_root_no_se_ofrece(web, estado):
    NV.anotar(estado, {"205": "secretos"})
    assert 'id="root-firmado"' not in web.get("/maquinas/205?ver=acceso").get_data(as_text=True)


def test_root_pide_la_sesion(nav):
    assert nav.post("/root/maquina/205", {}).status_code == 403
    assert nav.post("/niveles/renunciar", {}).status_code == 403


def test_renunciar_a_un_nivel(web, estado, doble):
    html = web.get("/maquinas/205?ver=acceso").get_data(as_text=True)
    assert 'id="renuncia"' in html and 'value="secretos"' in html
    r = web.post("/niveles/renunciar", {"clase": "maquina", "nombre": "205", "nivel": "secretos"})
    assert r.status_code == 302, r.get_data(as_text=True)
    assert NV.renuncias(estado) == {"nodo5": {"205": "secretos"}}
    assert ("nodo", "configurar", "nodo5") in doble.llamadas
    assert "renuncia en 205" in (estado / "avisos.jsonl").read_text()
    # Más de lo que tiene, no (el receptor rechazaría la configuración entera).
    NV.anotar(estado, {"205": "secretos"})
    r = web.post("/niveles/renunciar", {"clase": "maquina", "nombre": "205", "nivel": "secretos"})
    assert r.status_code == 400
    assert 'Volver al nivel de la consola' in web.get("/maquinas/205?ver=acceso").get_data(as_text=True)
    r = web.post("/niveles/renunciar", {"clase": "maquina", "nombre": "205", "nivel": ""})
    assert r.status_code == 302 and NV.renuncias(estado) == {}
    r = web.post("/niveles/renunciar", {"clase": "nodo", "nombre": "nodo5", "nivel": "lectura"})
    assert r.status_code == 302 and NV.renuncias(estado) == {"nodo5": {"nodo": "lectura"}}


def test_la_renuncia_va_en_la_configuracion_firmada(tmp_path, monkeypatch):
    from boveda import nodos_config as NCfg
    from boveda.conectores import elegir
    monkeypatch.setattr(op, "configuracion_nodo", lambda d, nodo, maquina=False: {"cts": {}})
    con = json.loads(NCfg.generar(None, "nodo5", 7, niveles={"205": "secretos"}))
    assert con["niveles"] == {"205": "secretos"} and con["serie"] == 7
    assert "niveles" not in json.loads(NCfg.generar(None, "nodo5", 8))
    assert elegir.huella_registro(None, "nodo5") != elegir.huella_registro(None, "nodo5", False, {"205": "secretos"})
    # El receptor solo la acepta si baja el nivel.
    limites = of.validar_limites({"version": 1, "nodo": "nodo5", "cts": ["205"], "raices": ["/opt"], "raices_nodo": [],
                                  "niveles": {"205": "lectura"}})
    with pytest.raises(of.ConfiguracionNoValida, match="solo se sube desde la consola"):
        of.comprobar_limites(con, limites)
    assert NV.renunciar(tmp_path, "nodo5", "205", "lectura") == {"205": "lectura"}
    for malo in (("nodo5", "205", "root"), ("nodo 5", "205", "lectura"), ("nodo5", "x", "lectura")):
        with pytest.raises(ValueError):
            NV.renunciar(tmp_path, *malo)


def test_quien_entra_sabe_las_claves_de_fuera():
    from boveda import quien_entra as QE
    h = "SHA256:" + "A" * 43
    lugares = {"vps": {"ok": True, "privadas": [], "autorizadas": [{"usuario": "git", "huella": h, "desde": "",
                                                                      "command": False, "comentario": ""}]}}
    (c,) = QE.cruzar(lugares, {}, set())["claves"]
    assert c["sin_origen"]
    (c,) = QE.cruzar(lugares, {}, set(), fuera={h: [{"lugar": "205", "usuario": "www-data", "nombre": "k"}]})["claves"]
    assert not c["sin_origen"] and c["fuera"] == [{"lugar": "205", "texto": "205", "usuario": "www-data", "nombre": "k"}]


def test_al_mandar_la_configuracion_va_la_renuncia(tmp_path, monkeypatch):
    """El camino de verdad (elegir.asegurar_configuracion): con una renuncia apuntada, la configuración la lleva y su
    huella es otra (si no, «si cambia» no la mandaría)."""
    from test_071_destinos import _con_destinos
    from boveda import nodos_config as NCfg
    from boveda.conectores import elegir
    from boveda.motor import datos as D
    import boveda.seguridad as S
    estado = _con_destinos(tmp_path, monkeypatch, {})
    NV.renunciar(estado, "vps-web", "local", "lectura")
    monkeypatch.setenv("BOVEDA_FIRMAR_NODOS", "1")
    monkeypatch.setenv("SOPS_AGE_KEY", "AGE-SECRET-KEY-1" + "Q" * 58)
    monkeypatch.setattr(D, "datos", lambda: D.Datos(raiz=tmp_path))
    pedidas = []
    monkeypatch.setattr(elegir, "huella_registro", lambda d, nodo, maquina=False, niveles=None:
                        pedidas.append(("huella", niveles)) or "h")
    monkeypatch.setattr(NCfg, "generar", lambda d, nodo, serie, maquina=False, niveles=None:
                        pedidas.append(("gen", niveles)) or b"{}")
    monkeypatch.setattr(NCfg, "firmar_y_enviar", lambda *a: "serie 1 huella 0123456789abcdef")
    monkeypatch.setattr(S, "extraer_claves", lambda b: bytearray(b"x"))
    monkeypatch.setattr(op.Orden, "_correr", lambda self, lugar, o, args, entrada, tope: b"A=1\n")
    c = elegir.conector(D.Topologia())
    c.leer(c.lugar("vps-web"), "/srv/app/.env")
    assert pedidas == [("huella", {"local": "lectura"}), ("gen", {"local": "lectura"})]
