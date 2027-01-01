"""0.7.3: claves SSH y de WireGuard como secreto (docs/DISENO-0.7.md, «Claves SSH como secreto»).

  · `boveda/motor/claves.py`: generar, pegar, la parte pública y su huella (comparadas con ssh-keygen y con el vector
    de la RFC 7748).
  · Los formatos del escritor: clave_ssh, wireguard, wireguard_par y authorized_keys (este, por la operación nueva
    `autorizar` de la receptora, que solo toca las líneas `boveda:<secreto>` de los usuarios que dejan los límites).
  · El mapa (`tipo`, `publica`), la configuración firmada (`autorizadas`), la rotación sin dejar a nadie fuera, el
    verificador y la web.
Ningún valor privado sale en una salida, un argv o un registro.
"""
import base64
import io
import json
import os
import pathlib
import shutil
import subprocess

import pytest
import yaml

from boveda import destinos as DS
from boveda import destinos_alta as DA
from boveda import seguridad as S
from boveda.conectores import instalar_nodo as IN
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.motor import claves as C
from boveda.motor import entrega as EN
from boveda.motor import localizar as LO
from boveda.motor import registro as R
from boveda.motor import escritores as E
from boveda.motor.escritores import formatos as F

SSH_KEYGEN = shutil.which("ssh-keygen")


def _linea(valor):
    return " ".join(C.publica("ssh", valor).split()[:2])


# ── claves.py ──────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")
def test_la_clave_generada_es_la_que_lee_ssh_keygen(tmp_path):
    v = C.generar("ssh")
    assert "\n" not in v and v.startswith(C.CABECERA_SSH + "\\n"), "una línea, para el .env del vault"
    f = tmp_path / "k"
    f.write_text(C.fichero_ssh(v))
    f.chmod(0o600)
    r = subprocess.run([SSH_KEYGEN, "-y", "-f", str(f)], capture_output=True, text=True, check=True)
    assert r.stdout.split()[:2] == C.publica("ssh", v).split()
    r = subprocess.run([SSH_KEYGEN, "-lf", str(f)], capture_output=True, text=True, check=True)
    assert r.stdout.split()[1] == C.huella("ssh", C.publica("ssh", v))
    assert C.publica("ssh", v, "boveda:x").endswith(" boveda:x")
    assert C.generar("ssh") != v


@pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")
def test_una_clave_pegada_se_guarda_en_una_linea_y_una_cifrada_no(tmp_path):
    subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "yo", "-f", str(tmp_path / "a")], check=True)
    pegada = (tmp_path / "a").read_text()
    v = C.normalizar("ssh", pegada.replace("\n", "\r\n"))
    assert "\n" not in v and C.fichero_ssh(v) == pegada.replace("\r\n", "\n")
    assert C.publica("ssh", v).split()[1] == (tmp_path / "a.pub").read_text().split()[1]
    assert C.normalizar("ssh", v) == v, "la forma del vault también vale"
    subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "frase-x", "-f", str(tmp_path / "b")], check=True)
    with pytest.raises(C.ClaveNoValida, match="cifrada"):
        C.normalizar("ssh", (tmp_path / "b").read_text())


@pytest.mark.parametrize("pegado", ["", "hola", "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY-----",
                                    "-----BEGIN RSA PRIVATE KEY-----\nAAAA\n-----END RSA PRIVATE KEY-----",
                                    "x" * (C.MAX_PEGADO + 1), "a\\b\n"])
def test_lo_que_no_es_una_clave_ssh_se_rechaza(pegado):
    with pytest.raises(C.ClaveNoValida):
        C.normalizar("ssh", pegado)


def test_wireguard_con_el_vector_de_la_rfc_7748():
    """RFC 7748, 6.1: la privada de Alice y su pública (X25519, el algoritmo de WireGuard)."""
    privada = base64.b64encode(bytes.fromhex(
        "77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")).decode()
    publica = base64.b64encode(bytes.fromhex(
        "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a")).decode()
    assert C.publica("wireguard", privada) == publica
    assert C.huella("wireguard", publica) == publica
    v = C.generar("wireguard")
    assert len(v) == 44 and len(base64.b64decode(v)) == 32 and C.normalizar("wireguard", f" {v}\n") == v


@pytest.mark.parametrize("pegado", ["", "no-es-base64!", base64.b64encode(b"x" * 31).decode(),
                                    base64.b64encode(b"x" * 33).decode()])
def test_lo_que_no_es_una_clave_de_wireguard_se_rechaza(pegado):
    with pytest.raises(C.ClaveNoValida):
        C.normalizar("wireguard", pegado)


def test_escapar_y_desescapar():
    assert C.escapar("a\nb\n") == "a\\nb" and C.desescapar("a\\nb") == "a\nb\n"
    with pytest.raises(C.ClaveNoValida):
        C.desescapar("a\nb")
    with pytest.raises(C.ClaveNoValida):
        C.escapar("a\\b")
    with pytest.raises(C.ClaveNoValida):
        C.publica("otra", "x")
    assert C.comentario("deploy_key") == "boveda:deploy_key"
    with pytest.raises(C.ClaveNoValida):
        C.comentario("Mal-nombre")


def test_linea_publica_ok():
    linea = _linea(C.generar("ssh"))
    assert C.linea_publica_ok(linea) and of.linea_autorizable(linea.encode())
    tipo, blob = linea.split()
    otra = base64.b64encode(b"\x00\x00\x00\x07ssh-rsa" + b"x" * 20).decode()
    for mala in (f"ssh-ed25519 {otra}", f"{tipo} {blob} extra", f'command="x" {tipo} {blob}', f"ssh-dss {blob}",
                 f"{tipo} {blob}$", ""):
        assert not C.linea_publica_ok(mala) and not of.linea_autorizable(mala.encode()), mala


def test_wifi_genera_hasta_63_sin_caracteres_que_se_confunden():
    v = S.generar_valor(63, "wifi").decode()
    assert len(v) == 63 and not set(v) & set("0O1lI")
    with pytest.raises(S.EntradaInvalida, match="63"):
        S.generar_valor(64, "wifi")


# ── los formatos del escritor ──────────────────────────────────────────────────────────────────────

CONF_WG = """[Interface]
Address = 10.0.0.1/24
PrivateKey = vieja
ListenPort = 51820

[Peer]
# boveda: movil
PublicKey = vieja
AllowedIPs = 10.0.0.2/32

[Peer]
# boveda: portatil
AllowedIPs = 10.0.0.3/32
"""


def test_wireguard_cambia_solo_su_linea():
    k = C.generar("wireguard")
    nuevo = F.aplicar("wireguard", CONF_WG, None, None, k)
    assert f"PrivateKey = {k}\n" in nuevo and nuevo.count("PublicKey = vieja") == 1
    assert nuevo.replace(f"PrivateKey = {k}", "PrivateKey = vieja") == CONF_WG
    assert F.valor_en("wireguard", nuevo, None, None) == F.esperado("wireguard", k) == k


def test_wireguard_par_pone_la_publica_en_su_peer():
    k = C.generar("wireguard")
    pub = C.publica("wireguard", k)
    nuevo = F.aplicar("wireguard_par", CONF_WG, "movil", None, k)
    assert f"# boveda: movil\nPublicKey = {pub}\n" in nuevo and k not in nuevo, "la privada nunca va al par"
    assert F.valor_en("wireguard_par", nuevo, "movil", None) == F.esperado("wireguard_par", k) == pub
    otro = F.aplicar("wireguard_par", CONF_WG, "portatil", None, k)
    assert f"# boveda: portatil\nPublicKey = {pub}\nAllowedIPs = 10.0.0.3/32" in otro, "si falta, va tras la marca"


@pytest.mark.parametrize("texto,formato,clave,motivo", [
    ("[Peer]\nPublicKey = x\n", "wireguard", None, "Interface"),
    ("[Interface]\nPrivateKey = a\n[Interface]\nPrivateKey = b\n", "wireguard", None, "2 veces"),
    ("[Interface]\nPrivateKey = a\nprivatekey = b\n", "wireguard", None, "2 veces"),
    (CONF_WG, "wireguard_par", "nadie", "boveda: nadie"),
    (CONF_WG.replace("# boveda: portatil", "# boveda: movil"), "wireguard_par", "movil", "2 veces"),
])
def test_wireguard_no_adivina(texto, formato, clave, motivo):
    with pytest.raises(F.Rechazado, match=motivo):
        F.aplicar(formato, texto, clave, None, C.generar("wireguard"))


def test_wireguard_no_escribe_lo_que_no_es_una_clave():
    with pytest.raises(F.Rechazado, match="wireguard"):
        F.aplicar("wireguard", CONF_WG, None, None, "vieja\nPostUp = rm -rf /")


def test_clave_ssh_escribe_el_fichero_con_sus_saltos():
    v = C.generar("ssh")
    texto = F.aplicar("clave_ssh", None, None, None, v)
    assert texto.startswith(C.CABECERA_SSH + "\n") and texto.endswith(C.PIE_SSH + "\n") and "\\n" not in texto
    assert F.valor_en("clave_ssh", texto, None, None) == F.esperado("clave_ssh", v) == v
    with pytest.raises(F.Rechazado):
        F.aplicar("clave_ssh", None, None, None, "no-es-una-clave")


def test_lo_que_admite_cada_formato_nuevo():
    F.comprobar("clave_ssh", None, "contenedor", None)
    F.comprobar("wireguard_par", "movil", None, None)
    for formato, clave, dentro in (("wireguard", "PrivateKey", None), ("wireguard_par", None, None),
                                   ("wireguard_par", "con espacio", None), ("authorized_keys", "git", None),
                                   ("authorized_keys", None, "web"), ("wireguard", None, "web")):
        with pytest.raises(F.Rechazado):
            F.comprobar(formato, clave, dentro, None)
    with pytest.raises(F.Rechazado, match="autorizar"):
        F.aplicar("authorized_keys", "", None, None, "x")
    assert F.valor_en("authorized_keys", "x", None, None) is None
    assert F.diagnostico("wireguard_par", CONF_WG, "portatil", None) == {"ESTADO": "anadir"}
    assert F.diagnostico("wireguard", CONF_WG, None, None)["LINEA"] == 3


# ── la receptora: authorized_keys ──────────────────────────────────────────────────────────────────

@pytest.fixture
def receptora(tmp_path):
    """Una máquina con la receptora, un usuario `git` (getent, id y runuser falsos: nunca la casa de verdad) y su
    authorized_keys con la línea restringida de la propia bóveda."""
    etc, srv, bin_, casa = tmp_path / "etc", tmp_path / "srv", tmp_path / "bin", tmp_path / "home" / "git"
    for d in (etc, srv, bin_, casa / ".ssh"):
        d.mkdir(parents=True)
    for d in (tmp_path, etc, srv, tmp_path / "home"):
        os.chmod(d, 0o755)
    propia = _linea(C.generar("ssh"))
    (casa / ".ssh" / "authorized_keys").write_text(
        f'restrict,command="/usr/bin/python3 -I /usr/local/lib/boveda/orden_forzada.py" {propia} boveda\n'
        "# una línea de la persona\nssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOTRAOTRAOTRAOTRAOTRAOTRAOTRAOTRAOTRAOTRAOTR yo@portatil\n")
    lim = {"version": 1, "modo": "maquina", "nodo": "vps-web", "raices": [str(srv)], "ssh_usuarios": ["git"]}
    (etc / of.LIMITES_NOMBRE).write_text(json.dumps(lim))
    cfg = {"version": 1, "serie": 1, "nodo": "vps-web", "registro": str(srv / "registro.log"),
           "ruta_binarios": f"{bin_}:/usr/bin:/bin",
           "maquina": {"ficheros": {}, "directorios_compose": [], "unidades": [], "contenedores": {}, "postgres": {},
                       "autorizadas": {"git": ["boveda:deploy"]}}}
    (etc / "orden-forzada.json").write_text(json.dumps(cfg))
    (bin_ / "getent").write_text(f'#!/bin/sh\n[ "$2" = git ] && echo "git:x:1500:1500::{casa}:/bin/sh"\n')
    (bin_ / "id").write_text('#!/bin/sh\necho 1500\n')
    (bin_ / "runuser").write_text('#!/bin/sh\n[ "$1 $2 $3" = "-u git --" ] || exit 99\nshift 3\nexec "$@"\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    for f in etc.iterdir():
        f.chmod(0o644)
    return {"cfg": etc / "orden-forzada.json", "ak": casa / ".ssh" / "authorized_keys", "propia": propia,
            "limites": etc / of.LIMITES_NOMBRE}


def _orden(m, linea, entrada=b""):
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": linea}, stdin=io.BytesIO(entrada), stdout=out, stderr=err,
                 argv=[str(m["cfg"])])
    return rc, out.getvalue().decode(), err.getvalue()


def test_autorizar_pone_su_linea_y_no_toca_las_demas(receptora):
    antes = receptora["ak"].read_text()
    k1, k2 = _linea(C.generar("ssh")), _linea(C.generar("ssh"))
    rc, out, err = _orden(receptora, "autorizar local git boveda:deploy poner", k1.encode() + b"\n")
    assert rc == 0, err
    assert out == f"{k1} boveda:deploy\n"
    assert receptora["ak"].read_text() == antes + f"{k1} boveda:deploy\n"
    assert oct(receptora["ak"].stat().st_mode)[-3:] == "600"
    # La rotación: añadir la nueva sin quitar la vieja, y después dejar solo la nueva, en el mismo sitio.
    rc, out, _ = _orden(receptora, "autorizar local git boveda:deploy anadir", k2.encode())
    assert rc == 0 and out == f"{k1} boveda:deploy\n{k2} boveda:deploy\n"
    rc, out, _ = _orden(receptora, "autorizar local git boveda:deploy poner", k2.encode())
    assert rc == 0 and out == f"{k2} boveda:deploy\n"
    assert receptora["ak"].read_text() == antes + f"{k2} boveda:deploy\n"
    rc, out, _ = _orden(receptora, "autorizadas local git")
    assert rc == 0 and out == f"{k2} boveda:deploy\n"


def test_autorizar_no_cambia_una_linea_ajena(receptora):
    """La clave de la propia bóveda (con su command=) o una de la persona no se reescriben como libres."""
    antes = receptora["ak"].read_text()
    rc, out, _ = _orden(receptora, "autorizar local git boveda:deploy poner", receptora["propia"].encode())
    assert rc == of.RECHAZO and not out and receptora["ak"].read_text() == antes


@pytest.mark.parametrize("linea,entrada", [
    ("autorizar local root boveda:deploy poner", None),             # root no está en los límites
    ("autorizar local git boveda:otra poner", None),                 # ese secreto no está en la configuración
    ("autorizar local git boveda-libre poner", None),                # el comentario no es de un secreto
    ("autorizar local git boveda:deploy borrar", None),
    ("autorizar nodo git boveda:deploy poner", None),
    ("autorizar local git boveda:deploy poner", b'command="sh" ssh-ed25519 AAAA'),
    ("autorizar local git boveda:deploy poner", b""),
    ("autorizadas local root", b""),
])
def test_autorizar_se_niega(receptora, linea, entrada):
    antes = receptora["ak"].read_text()
    rc, out, _ = _orden(receptora, linea, _linea(C.generar("ssh")).encode() if entrada is None else entrada)
    assert rc != 0 and not out and receptora["ak"].read_text() == antes


def test_autorizar_sin_el_usuario_en_los_limites_se_niega(receptora):
    lim = json.loads(receptora["limites"].read_text())
    del lim["ssh_usuarios"]
    receptora["limites"].write_text(json.dumps(lim))
    rc, out, err = _orden(receptora, "autorizar local git boveda:deploy poner", _linea(C.generar("ssh")).encode())
    assert rc == of.RECHAZO and "límites" in err


def test_autorizar_no_sigue_un_enlace(receptora, tmp_path):
    otro = tmp_path / "root-ak"
    otro.write_text("")
    receptora["ak"].unlink()
    receptora["ak"].symlink_to(otro)
    rc, _, err = _orden(receptora, "autorizar local git boveda:deploy poner", _linea(C.generar("ssh")).encode())
    assert rc == of.RECHAZO and "enlace" in err and otro.read_text() == ""


def test_autorizar_crea_ssh_si_no_esta(receptora):
    ssh = receptora["ak"].parent
    shutil.rmtree(ssh)
    k = _linea(C.generar("ssh"))
    rc, out, _ = _orden(receptora, "autorizar local git boveda:deploy poner", k.encode())
    assert rc == 0 and receptora["ak"].read_text() == f"{k} boveda:deploy\n"
    assert oct(ssh.stat().st_mode)[-3:] == "700"


def test_autorizar_corre_como_el_usuario(receptora):
    """Sin runuser ni setpriv no se escribe como root en la casa de otro (un usuario podría cambiar su .ssh por un
    enlace entre la comprobación y el mv)."""
    bin_ = pathlib.Path(json.loads(receptora["cfg"].read_text())["ruta_binarios"].split(":")[0])
    (bin_ / "runuser").unlink()
    cfg = json.loads(receptora["cfg"].read_text())
    cfg["ruta_binarios"] = f"{bin_}"
    for b in ("sh", "cut", "head", "awk", "mktemp", "chmod", "mv", "rm", "mkdir", "cat"):
        (bin_ / b).symlink_to(shutil.which(b))
    receptora["cfg"].write_text(json.dumps(cfg))
    rc, _, err = _orden(receptora, "autorizar local git boveda:deploy poner", _linea(C.generar("ssh")).encode())
    assert rc == of.FALLO and "runuser" in err


def test_los_limites_y_la_configuracion_de_autorizadas():
    base = {"version": 1, "modo": "maquina", "nodo": "m", "raices": ["/srv"]}
    of.validar_limites({**base, "ssh_usuarios": ["git", "deploy"]})
    for malo in (["Git"], ["git", "git"], "git", [1]):
        with pytest.raises(of.ConfiguracionNoValida):
            of.validar_limites({**base, "ssh_usuarios": malo})
    nodo = {"version": 1, "nodo": "n", "cts": ["200"], "raices": ["/srv"], "raices_nodo": [], "ssh_usuarios": ["git"]}
    of.validar_limites(nodo)
    vacia = {"ficheros": {}, "directorios_compose": [], "unidades": [], "contenedores": {}, "postgres": {}}
    cfg = {"version": 1, "serie": 1, "nodo": "m", "maquina": {**vacia, "autorizadas": {"git": ["boveda:deploy"]}}}
    of.validar_configuracion(cfg)
    of.comprobar_limites(cfg, {**base, "ssh_usuarios": ["git"]})
    with pytest.raises(of.ConfiguracionNoValida, match="git"):
        of.comprobar_limites(cfg, base)
    for mala in ({"git": []}, {"git": ["boveda"]}, {"Git": ["boveda:x"]}, {"git": "boveda:x"}):
        with pytest.raises(of.ConfiguracionNoValida):
            of.validar_configuracion({**cfg, "maquina": {**vacia, "autorizadas": mala}})
    cts = {"version": 1, "serie": 1, "nodo": "n", "cts": {"200": {**vacia, "autorizadas": {"git": ["boveda:x"]}}}}
    of.comprobar_limites(cts, nodo)
    with pytest.raises(of.ConfiguracionNoValida, match="CT 200"):
        of.comprobar_limites(cts, {**nodo, "ssh_usuarios": []})


def test_lineas_autorizadas_no_se_cree_lo_que_llega():
    k = _linea(C.generar("ssh"))
    assert of.lineas_autorizadas(f"{k} boveda:x\n".encode(), k.encode() + b"\n") == f"{k} boveda:x\n".encode()
    for salida in (f"{k} yo@portatil\n", f"command=x {k} boveda:x\n", "basura\n"):
        with pytest.raises(of.Parada):
            of.lineas_autorizadas(salida.encode())
    with pytest.raises(of.Parada, match="no quedó"):
        of.lineas_autorizadas(b"", k.encode())


# ── el transporte y el escritor ────────────────────────────────────────────────────────────────────

class _Conector:
    """Un transporte que guarda las líneas de authorized_keys como lo haría la receptora."""

    def __init__(self):
        self.lineas, self.llamadas = [], []

    def lugar_maquina(self, n):
        return op.Lugar(n, "local")

    def lugar(self, ct):
        return op.Lugar("nodo1", str(ct))

    def autorizar(self, lugar, usuario, comentario, linea, anadir=False):
        self.llamadas.append((lugar.objetivo, usuario, comentario, linea, anadir))
        mias = [l for l in self.lineas if l.endswith(" " + comentario)]
        if anadir:
            self.lineas = [l for l in self.lineas if l != f"{linea} {comentario}"] + [f"{linea} {comentario}"]
        else:
            self.lineas = [l for l in self.lineas if l not in mias] + [f"{linea} {comentario}"]
        return [l for l in self.lineas if l.endswith(" " + comentario)]

    def autorizadas(self, lugar, usuario):
        return list(self.lineas)


def test_el_escritor_pone_la_publica_que_sale_de_la_privada(capsys):
    c, v, v2 = _Conector(), C.generar("ssh"), C.generar("ssh")
    assert E.escribir("vps-web", "authorized_keys", "git", v, conector=c, secreto="deploy")
    assert c.llamadas == [("local", "git", "boveda:deploy", _linea(v), False)]
    assert E.escribir("vps-web", "authorized_keys_anadir", "git", v2, conector=c, secreto="deploy")
    assert c.lineas == [f"{_linea(v)} boveda:deploy", f"{_linea(v2)} boveda:deploy"]
    assert E.escribir("220", "authorized_keys", "git", v2, conector=c, secreto="deploy")
    assert c.llamadas[-1][0] == "220" and c.lineas == [f"{_linea(v2)} boveda:deploy"]
    out = capsys.readouterr().out
    assert "PRIVATE" not in out and v.split("\\n")[1] not in out


def test_el_escritor_de_authorized_keys_no_se_fia_de_lo_que_devuelve():
    c = _Conector()
    c.autorizar = lambda *a, **k: []
    assert not E.escribir("vps-web", "authorized_keys", "git", C.generar("ssh"), conector=c, secreto="deploy")
    for usuario, secreto in (("root;", "deploy"), ("git", None), ("git", "Mal")):
        assert not E.escribir("vps-web", "authorized_keys", usuario, C.generar("ssh"), conector=_Conector(),
                              secreto=secreto)
    assert not E.escribir("vps-web", "authorized_keys", "git", "no-es-clave", conector=_Conector(), secreto="d")


def test_orden_autorizar_valida_antes_de_enviar(monkeypatch):
    o = op.Orden({}, None)
    enviado = []
    monkeypatch.setattr(o, "_correr", lambda lugar, op_, args, entrada, tope: enviado.append((op_, args, entrada))
                        or entrada.replace(b"\n", b" boveda:deploy\n"))
    k = _linea(C.generar("ssh"))
    assert o.autorizar(op.Lugar("m", "local"), "git", "boveda:deploy", k + " comentario-que-se-quita") == \
        [f"{k} boveda:deploy"]
    assert enviado == [("autorizar", ["git", "boveda:deploy", "poner"], k.encode() + b"\n")]
    for args in (("Git", "boveda:deploy", k), ("git", "boveda", k), ("git", "boveda:deploy", "ssh-ed25519 x")):
        with pytest.raises(op.OrdenRechazada):
            o.autorizar(op.Lugar("m", "local"), *args)


# ── el mapa, la entrega y el ensayo ────────────────────────────────────────────────────────────────

def _entrada(tipo="ssh", **extra):
    v = C.generar(tipo)
    e = {"rotacion": "interna", "tipo": tipo, "publica": " ".join(C.publica(tipo, v).split()[:2]), "destinos": []}
    e.update(extra)
    return e


def test_el_registro_acepta_una_clave_con_su_publica():
    assert R._entrada("services", "deploy", _entrada(destinos=[
        {"ct": "vps-web", "formato": "authorized_keys", "fichero": "git"},
        {"ct": 220, "formato": "clave_ssh", "fichero": "/opt/ci/deploy_key", "modo": "0600", "dueno": "ci"}])) == []
    assert R._entrada("services", "wg", _entrada("wireguard", destinos=[
        {"ct": "vpn", "formato": "wireguard", "fichero": "/etc/wireguard/wg0.conf"},
        {"ct": "otro", "formato": "wireguard_par", "fichero": "/etc/wireguard/wg0.conf", "clave": "vpn"}])) == []


@pytest.mark.parametrize("entrada,motivo", [
    ({"rotacion": "interna", "tipo": "rsa", "publica": "x"}, "tipo"),
    ({"rotacion": "interna", "tipo": "ssh"}, "publica"),
    ({"rotacion": "interna", "publica": "ssh-ed25519 AAAA"}, "solo va"),
    ({"rotacion": "interna", "destinos": [{"ct": 1, "formato": "clave_ssh", "fichero": "/k"}]}, "tipo ssh"),
    (_entrada("wireguard", destinos=[{"ct": 1, "formato": "authorized_keys", "fichero": "git"}]), "tipo ssh"),
    (_entrada(destinos=[{"ct": 1, "formato": "authorized_keys", "fichero": "/home/git"}]), "usuario"),
    (_entrada(destinos=[{"ct": 1, "formato": "authorized_keys", "fichero": "git", "clave": "x"}]), "no lleva"),
    (_entrada(destinos=[{"ct": 1, "formato": "authorized_keys", "fichero": "git", "dentro": "web"}]), "contenedor"),
    (_entrada("wireguard", destinos=[{"ct": 1, "formato": "wireguard_par", "fichero": "/w.conf"}]), "marca"),
    (_entrada(destinos=[{"ct": 1, "formato": "authorized_keys"}]), "necesita"),
])
def test_el_registro_rechaza(entrada, motivo):
    assert any(motivo in p for p in R._entrada("services", "deploy", entrada)), R._entrada("services", "d", entrada)


def test_una_clave_va_en_services():
    assert any("services" in p for p in R._entrada("infrastructure", "deploy", _entrada()))


def test_la_entrega_de_authorized_keys(monkeypatch):
    p = EN.plan({"ct": "vps-web", "formato": "authorized_keys", "fichero": "git"})
    assert p["ruta"] == "git" and p["clave"] is None and p["modo"] is None
    for malo in ({"ct": "vps-web", "formato": "authorized_keys", "fichero": "git;id"},
                 {"ct": "vps-web", "formato": "authorized_keys", "fichero": "git", "clave": "x"},
                 {"ct": "vps-web", "formato": "wireguard_par", "fichero": "/etc/wireguard/wg0.conf"}):
        with pytest.raises(EN.Negado):
            EN.plan(malo)
    p = EN.plan({"ct": 220, "formato": "clave_ssh", "fichero": "/opt/k", "modo": "0400", "dueno": "ci"})
    assert (p["modo"], p["dueno"]) == ("0400", "ci")


def test_el_ensayo_de_authorized_keys_no_lee_el_fichero():
    c = _Conector()
    c.lineas = ["ssh-ed25519 AAAA boveda:otro"]
    c.leer = lambda *a, **k: pytest.fail("no se lee un .ssh")
    r = LO.ensayar({"ct": "vps-web", "formato": "authorized_keys", "fichero": "git"}, conector=c)
    assert r["ok"] and r["accion"] == "autorizar" and "1 línea" in r["texto"]
    with pytest.raises(LO.Rechazado):
        LO.validar({"ct": "vps-web", "formato": "authorized_keys", "fichero": "git", "clave": "x"})


def test_la_configuracion_firmada_lleva_las_autorizadas(tmp_path):
    from boveda.motor import datos as D
    (tmp_path / "boveda.yaml").write_text("topologia: {nodo_por_defecto: nodo5}\n")
    (tmp_path / "ops").mkdir()
    mapa = tmp_path / "ops" / "vault-mapa.yaml"
    mapa.write_text(yaml.safe_dump({"services": {
        "deploy": _entrada(destinos=[{"ct": "vps-web", "formato": "authorized_keys", "fichero": "git"},
                                     {"ct": "vps-web", "formato": "clave_ssh", "fichero": "/srv/ci/key"}]),
        "otra": _entrada(destinos=[{"ct": "vps-web", "formato": "authorized_keys", "fichero": "git"},
                                   {"ct": "web2", "formato": "authorized_keys", "fichero": "deploy"}])}}))
    datos = D.Datos.desde(tmp_path)
    cfg = op.construir(datos, "vps-web", maquina=True).configuracion
    assert cfg["maquina"]["autorizadas"] == {"git": ["boveda:deploy", "boveda:otra"]}
    assert cfg["maquina"]["ficheros"] == {"/srv/ci/key": "0600"}


# ── la rotación ────────────────────────────────────────────────────────────────────────────────────

def test_rotar_una_clave_ssh_no_deja_a_nadie_fuera(monkeypatch, tmp_path, capsys):
    """Primero se añade la pública nueva, luego van las privadas, y al final se quita la vieja; el mapa apunta la
    pública nueva antes de verificar."""
    from boveda.motor import cerrojo, diario
    from boveda.motor.rotacion import boveda_cli as BC
    viejo = C.generar("ssh")
    mapa = {"services": {"deploy": _entrada(destinos=[
        {"ct": "vps-web", "formato": "authorized_keys", "fichero": "git"},
        {"ct": 220, "formato": "clave_ssh", "fichero": "/opt/ci/deploy_key"}])}}
    ruta_mapa = tmp_path / "mapa.yaml"
    ruta_mapa.write_text("services:\n  deploy:\n" + "".join(
        f"    {l}\n" for l in yaml.safe_dump(mapa["services"]["deploy"]).splitlines()))
    orden = []
    monkeypatch.setattr(BC, "_mapa", lambda m=None: yaml.safe_load(ruta_mapa.read_text()))
    monkeypatch.setattr(BC, "planificar", lambda nombre, valor, mapa=None: [])
    monkeypatch.setattr(BC, "pasos_bd", lambda nombre, mapa=None: [])
    monkeypatch.setattr(BC, "apuntar_publica",
                        lambda n, p: (orden.append(("publica", p)), ruta_mapa.write_text(
                            BC.con_publica(ruta_mapa.read_text(), n, p))))
    monkeypatch.setattr(BC.rot, "verificar_vivo", lambda ct=None, secreto=None, recien=False: orden.append(("verificar",)) or True)
    monkeypatch.setattr(BC.rot, "prueba_funcional", lambda *a, **k: None)
    monkeypatch.setattr(BC.rot, "valor_del_vault", lambda n: (viejo, "services"))
    monkeypatch.setattr(BC.rot, "entrada", lambda n: ("services", mapa["services"]["deploy"]))
    monkeypatch.setattr(BC.registro, "despliegues", lambda mapa=None: {})
    monkeypatch.setattr(BC, "_reiniciar", lambda ct, svc: orden.append(("reiniciar", ct)) or True)
    monkeypatch.setattr(BC, "_cerrar_si_listo", lambda op_, n: 0)
    monkeypatch.setattr(cerrojo, "escritor", lambda quien: __import__("contextlib").nullcontext())
    monkeypatch.setattr(diario, "abrir", lambda *a, **k: "op1")
    monkeypatch.setattr(diario, "paso", lambda *a, **k: None)
    monkeypatch.setattr(BC._orden, "correr", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))

    def escribir(ct, formato, ruta, valor, clave=None, dentro=None, seccion=None, conector=None, secreto=None):
        orden.append((formato, str(ct), ruta, secreto, valor))
        return True
    monkeypatch.setattr(E, "escribir", escribir)
    assert BC.rotar("deploy", True, "prueba") == 0
    pasos = [x[0] for x in orden]
    assert pasos == ["verificar", "publica", "authorized_keys_anadir", "clave_ssh", "authorized_keys", "verificar"], \
        pasos                                                   # la primera, la de antes de tocar nada
    orden = orden[1:]
    nuevo = orden[1][4]
    assert nuevo != viejo and C.publica("ssh", nuevo).split()[:2] == orden[0][1].split()
    assert all(x[4] == nuevo for x in orden[1:4]) and orden[1][3] == orden[3][3] == "deploy"
    assert yaml.safe_load(ruta_mapa.read_text())["services"]["deploy"]["publica"] == _linea(nuevo)
    assert "PRIVATE" not in capsys.readouterr().out


def test_con_publica_solo_admite_una_publica():
    from boveda.motor.rotacion import boveda_cli as BC
    texto = "services:\n  deploy:\n    rotacion: interna\n    publica: \"vieja\"\n"
    assert 'publica: "ssh-ed25519 AAAAxxxxxxxxxxxxxxxx"' in BC.con_publica(texto, "deploy", "ssh-ed25519 AAAAxxxxxxxxxxxxxxxx")
    for mala in ('a"b', "x\ny: 1", "corta"):
        with pytest.raises(BC.NoRotable):
            BC.con_publica(texto, "deploy", mala)


def test_una_clave_se_genera_con_su_algoritmo_al_rotar(monkeypatch):
    from boveda.motor.rotacion import boveda_cli as BC
    monkeypatch.setattr(BC, "_mapa", lambda m=None: {"services": {"wg": {"tipo": "wireguard"}, "t": {}}})
    monkeypatch.setattr(BC.rot, "valor_del_vault", lambda n: pytest.fail("una clave no se mide: se genera"))
    assert len(base64.b64decode(BC.generar_como(BC.rot, "wg"))) == 32
    assert BC.tipo_de("t") is None


def test_authorized_keys_no_reinicia_el_programa(monkeypatch):
    from boveda.motor.rotacion import boveda_cli as BC
    monkeypatch.setattr(BC.registro, "despliegues", lambda: {"app": {"ct": 220}})
    assert BC._reinicios_formato([{"ct": 220, "servicio": "app", "formato": "authorized_keys"},
                                  {"ct": 220, "servicio": "app", "formato": "clave_ssh"}]) == {(220, "app")}


# ── el verificador ─────────────────────────────────────────────────────────────────────────────────

class _Vault:
    def __init__(self, valores):
        self.valores = valores

    def tiene(self, k):
        return k in self.valores

    def coincide(self, k, vivo, plantilla=None, tolerante=True):
        return self.valores[k] == vivo

    def muestra(self, k):
        return "huella"


def test_el_verificador_compara_las_claves(monkeypatch, capsys):
    from boveda.motor.verificacion import vivo as V
    k_wg, k_ssh = C.generar("wireguard"), C.generar("ssh")
    pub_wg, pub_ssh = C.publica("wireguard", k_wg), _linea(k_ssh)
    ficheros = {"/etc/wireguard/wg0.conf": F.aplicar("wireguard", CONF_WG, None, None, k_wg),
                "/etc/wireguard/par.conf": F.aplicar("wireguard_par", CONF_WG, "movil", None, k_wg)}
    lineas = {"git": [f"{pub_ssh} boveda:deploy"], "dos": [f"{pub_ssh} boveda:deploy", "ssh-ed25519 AAAAotra boveda:deploy"]}
    monkeypatch.setattr(V, "leer_fichero_de", lambda g, r: ficheros.get(r))
    monkeypatch.setattr(V, "autorizadas_de", lambda g, u: lineas.get(u, []))
    e_wg = {"tipo": "wireguard", "publica": pub_wg}
    e_ssh = {"tipo": "ssh", "publica": pub_ssh}
    entradas = [("wg", e_wg, {"ct": "vpn", "formato": "wireguard", "fichero": "/etc/wireguard/wg0.conf"}, "services"),
                ("wg", e_wg, {"ct": "par", "formato": "wireguard_par", "fichero": "/etc/wireguard/par.conf",
                              "clave": "movil"}, "services"),
                ("deploy", e_ssh, {"ct": "m", "formato": "authorized_keys", "fichero": "git"}, "services")]
    assert V.comprobar_claves(entradas, _Vault({"WG": k_wg}), None) == (3, 0, 0)
    malas = [("wg", e_wg, {**entradas[0][2], "fichero": "/etc/wireguard/par.conf"}, "services"),       # otra clave
             ("deploy", e_ssh, {"ct": "m", "formato": "authorized_keys", "fichero": "dos"}, "services"),   # a medias
             ("deploy", e_ssh, {"ct": "m", "formato": "authorized_keys", "fichero": "nadie"}, "services"),
             ("wg", e_wg, {**entradas[0][2], "fichero": "/no/esta"}, "services"),
             ("wg", {**e_wg, "publica": C.publica("wireguard", C.generar("wireguard"))}, entradas[1][2], "services")]
    assert V.comprobar_claves(malas, _Vault({"WG": k_wg}), None) == (0, 3, 2)
    out = capsys.readouterr().out
    assert "rotación a medias" in out and k_wg not in out


# ── la instalación y el alta ───────────────────────────────────────────────────────────────────────

def _pub(tmp_path, nombre):
    f = tmp_path / nombre
    f.write_text(_linea(C.generar("ssh")) + "\n")
    return str(f)


def test_instalar_con_usuarios_ssh_los_suma(tmp_path):
    raiz = tmp_path / "raiz"
    (raiz / "root").mkdir(parents=True)
    clave, firmante = _pub(tmp_path, "c.pub"), _pub(tmp_path, "f.pub")
    IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/srv"], nombre="m", firmante_pub=firmante,
                        ssh_usuarios=["git"])
    lim = raiz / "etc/boveda" / of.LIMITES_NOMBRE
    assert json.loads(lim.read_text())["ssh_usuarios"] == ["git"]
    IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/srv"], nombre="m", firmante_pub=firmante,
                        ssh_usuarios=["deploy"])
    assert json.loads(lim.read_text())["ssh_usuarios"] == ["deploy", "git"], "se suman, como las raíces"
    IN.instalar_maquina(str(raiz), clave, "192.0.2.5", ["/srv"], nombre="m", firmante_pub=firmante)
    assert json.loads(lim.read_text())["ssh_usuarios"] == ["deploy", "git"]


def test_instalar_sin_usuarios_ssh_no_los_pone(tmp_path):
    raiz = tmp_path / "raiz"
    (raiz / "root").mkdir(parents=True)
    IN.instalar_maquina(str(raiz), _pub(tmp_path, "c.pub"), "192.0.2.5", ["/srv"], nombre="m",
                        firmante_pub=_pub(tmp_path, "f.pub"))
    assert "ssh_usuarios" not in json.loads((raiz / "etc/boveda" / of.LIMITES_NOMBRE).read_text())


def test_la_orden_de_instalar_valida_los_usuarios(tmp_path, capsys):
    raiz = tmp_path / "raiz"
    (raiz / "root").mkdir(parents=True)
    base = ["--maquina", "m", "--clave-pub", _pub(tmp_path, "c.pub"), "--firmante-pub", _pub(tmp_path, "f.pub"),
            "--ip-boveda", "192.0.2.5", "--raices", "/srv", "--raiz", str(raiz)]
    assert IN.main(base + ["--ssh-usuario", "git;id"]) == 2
    assert IN.main(["--libre", "--clave-pub", _pub(tmp_path, "c.pub"), "--ip-boveda", "192.0.2.5",
                    "--ssh-usuario", "git", "--raiz", str(raiz)]) == 2
    assert IN.main(base + ["--ssh-usuario", "git,deploy"]) == 0
    assert json.loads((raiz / "etc/boveda" / of.LIMITES_NOMBRE).read_text())["ssh_usuarios"] == ["deploy", "git"]


def test_el_programa_de_alta_pasa_los_usuarios(tmp_path):
    pub, firma = _linea(C.generar("ssh")), _linea(C.generar("ssh"))
    texto = DA.programa(nombre="m", modo="restringido", ip="192.0.2.5", raices=["/srv"], clave_pub=pub,
                        firmante_pub=firma, ssh_usuarios=["git"]).decode()
    assert "SSH_USUARIOS = ['git']" in texto and "authorized_keys de: git" in texto
    sin = DA.programa(nombre="m", modo="restringido", ip="192.0.2.5", raices=["/srv"], clave_pub=pub,
                      firmante_pub=firma).decode()
    assert "SSH_USUARIOS = []" in sin
    libre = DA.programa(nombre="m", modo="libre", ip="192.0.2.5", raices=[], clave_pub=pub, firmante_pub="",
                        ssh_usuarios=["git"]).decode()
    assert "SSH_USUARIOS = []" in libre
    with pytest.raises(DA.ErrorAlta):
        DA.programa(nombre="m", modo="restringido", ip="192.0.2.5", raices=["/srv"], clave_pub=pub,
                    firmante_pub=firma, ssh_usuarios=["git id"])


def test_el_programa_de_alta_instala_los_usuarios(tmp_path, monkeypatch):
    """El fichero que se pega en la máquina llama al instalador con --ssh-usuario."""
    pub, firma = _linea(C.generar("ssh")), _linea(C.generar("ssh"))
    alta = tmp_path / "alta"
    alta.write_bytes(DA.programa(nombre="m", modo="restringido", ip="192.0.2.5", raices=["/srv"], clave_pub=pub,
                                 firmante_pub=firma, ssh_usuarios=["git"]))
    raiz = tmp_path / "raiz"
    (raiz / "root").mkdir(parents=True)
    # El programa no tiene --raiz: se le cambia el main del instalador por uno que la añade.
    texto = alta.read_text().replace("rc = instalar_nodo.main(args)",
                                     f"rc = instalar_nodo.main(args + ['--raiz', {str(raiz)!r}])")
    texto = texto.replace('if MODO == "restringido" and os.geteuid() != 0:', "if False:")
    alta.write_text(texto)
    r = subprocess.run(["python3", "-I", str(alta)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads((raiz / "etc/boveda" / of.LIMITES_NOMBRE).read_text())["ssh_usuarios"] == ["git"]


def test_validar_ssh_usuarios_de_destinos():
    assert DS.validar_ssh_usuarios("git, deploy git") == ["deploy", "git"] and DS.validar_ssh_usuarios("") == []
    with pytest.raises(DS.ErrorDestinos):
        DS.validar_ssh_usuarios("git;id")


# ── la web ─────────────────────────────────────────────────────────────────────────────────────────

def test_alta_de_una_clave_ssh_generada(abierto, doble):
    r = abierto.post("/secretos/nuevo", {"nombre": "deploy", "seccion": "services", "modo": "interna",
                                         "tipo": "ssh", "origen": "generado"})
    assert r.status_code == 200, r.get_data(as_text=True)
    e = yaml.safe_load(doble.texto_mapa)["services"]["deploy"]
    v = doble.vault["services"]["DEPLOY"]
    assert e["tipo"] == "ssh" and e["publica"] == C.publica("ssh", v) and "\n" not in v
    html = abierto.get("/secretos/deploy?ver=datos").get_data(as_text=True)
    assert C.huella("ssh", e["publica"]) in html and e["publica"].split()[1] in html and "PRIVATE" not in html


def test_alta_de_una_clave_de_wireguard_pegada(abierto, doble):
    k = C.generar("wireguard")
    r = abierto.post("/secretos/nuevo", {"nombre": "wg_vpn", "seccion": "services", "modo": "interna",
                                         "tipo": "wireguard", "origen": "pegado", "valor": k + "\n"})
    assert r.status_code == 200
    assert yaml.safe_load(doble.texto_mapa)["services"]["wg_vpn"]["publica"] == C.publica("wireguard", k)
    assert doble.vault["services"]["WG_VPN"] == k


@pytest.mark.parametrize("campos,motivo", [
    ({"tipo": "rsa", "origen": "generado"}, "Tipo"),
    ({"tipo": "ssh", "origen": "pegado", "valor": "no es una clave"}, "clave SSH"),
    ({"tipo": "wireguard", "origen": "generado", "seccion": "infrastructure"}, "services"),
])
def test_alta_de_una_clave_que_no_vale(abierto, doble, campos, motivo):
    r = abierto.post("/secretos/nuevo", {"nombre": "mala", "seccion": "services", "modo": "interna", **campos})
    assert r.status_code == 400 and motivo in r.get_data(as_text=True)
    assert "mala" not in doble.texto_mapa


def test_cambiar_el_valor_de_una_clave_apunta_su_publica(abierto, doble):
    abierto.post("/secretos/nuevo", {"nombre": "deploy", "seccion": "services", "modo": "externa",
                                     "tipo": "ssh", "origen": "generado"})
    antes = yaml.safe_load(doble.texto_mapa)["services"]["deploy"]["publica"]
    html = abierto.post("/secretos/deploy/valor/ensayo", {"origen": "generado"}).get_data(as_text=True)
    import re
    pendiente = re.search(r'name="pendiente" value="([^"]+)"', html).group(1)
    r = abierto.post("/secretos/deploy/valor/aplicar", {"pendiente": pendiente})
    assert r.status_code == 200
    despues = yaml.safe_load(doble.texto_mapa)["services"]["deploy"]["publica"]
    assert despues != antes and despues == C.publica("ssh", doble.vault["services"]["DEPLOY"])


def test_el_formulario_de_destino_admite_authorized_keys(abierto, doble):
    html = abierto.get("/programas/tienda/destinos/nuevo").get_data(as_text=True)
    for f in ("clave_ssh", "authorized_keys", "wireguard", "wireguard_par"):
        assert f'<option value="{f}"' in html
    r = abierto.post("/programas/tienda/destinos/ensayo", {"accion": "anadir", "secreto": "api_token", "formato": "authorized_keys",
                                                          "fichero": "/home/git"})
    assert r.status_code == 400 and "el USUARIO" in r.get_data(as_text=True), r.get_data(as_text=True)[-1500:]


def test_el_alta_de_un_destino_con_usuarios_ssh(abierto, estado, doble, monkeypatch):
    from boveda import nodos_conexion as NC
    (estado / ".ssh").mkdir(exist_ok=True)
    (estado / NC.CLAVE).with_suffix(".pub").write_text(_linea(C.generar("ssh")) + " boveda\n")
    from boveda import destinos_web as DW
    (estado / DW.FIRMA_PUB).parent.mkdir(parents=True, exist_ok=True)
    (estado / DW.FIRMA_PUB).write_text(_linea(C.generar("ssh")) + " firma\n")
    r = abierto.post("/destinos/descargar", {"modo": "restringido", "nombre": "vps-web", "host": "192.0.2.30",
                                             "puerto": "22", "usuario": "root", "raices": "/srv", "ip": "192.0.2.5",
                                             "ssh_usuarios": "git"})
    assert r.status_code == 200, r.get_data(as_text=True)[:500]
    assert "SSH_USUARIOS = ['git']" in r.get_data(as_text=True)
    r = abierto.post("/destinos/descargar", {"modo": "restringido", "nombre": "vps-web", "host": "192.0.2.30",
                                             "puerto": "22", "usuario": "root", "raices": "/srv", "ip": "192.0.2.5",
                                             "ssh_usuarios": "git;id"})
    assert r.status_code == 400


# ── rotar la clave de entrada de la bóveda ─────────────────────────────────────────────────────────

@pytest.fixture
def maquina(tmp_path):
    """Una máquina con la receptora en otra raíz: su authorized_keys de root es <raíz>/root/.ssh/authorized_keys."""
    raiz = tmp_path / "raiz"
    etc, ssh, srv = raiz / "etc" / "boveda", raiz / "root" / ".ssh", raiz / "srv"
    for d in (etc, ssh, srv):
        d.mkdir(parents=True)
    for d in (tmp_path, raiz, raiz / "etc", etc, raiz / "root", srv):
        os.chmod(d, 0o755)
    ssh.chmod(0o700)
    ruta_cfg = etc / "orden-forzada.json"
    actual, persona = _linea(C.generar("ssh")), _linea(C.generar("ssh"))
    orden = f'command="python3 -I {of.PROGRAMA_REAL} {ruta_cfg}",restrict,from="192.0.2.5"'
    (ssh / "authorized_keys").write_text(f"# de la persona\n{orden} {actual} boveda\n{persona} yo@portatil\n")
    (ssh / "authorized_keys").chmod(0o600)
    (etc / of.LIMITES_NOMBRE).write_text(json.dumps({"version": 1, "modo": "maquina", "nodo": "vps-web",
                                                     "raices": [str(srv)]}))
    ruta_cfg.write_text(json.dumps({"version": 1, "serie": 1, "nodo": "vps-web", "registro": str(srv / "r.log"),
                                    "maquina": {"ficheros": {}, "directorios_compose": [], "unidades": [],
                                                "contenedores": {}, "postgres": {}}}))
    for f in etc.iterdir():
        f.chmod(0o644)
    return {"cfg": ruta_cfg, "ak": ssh / "authorized_keys", "actual": actual, "orden": orden, "persona": persona}


def test_entrada_anade_la_nueva_con_las_mismas_restricciones(maquina):
    nueva = _linea(C.generar("ssh"))
    rc, out, err = _orden(maquina, "entrada local leer")
    assert rc == 0 and out == maquina["actual"] + "\n", err
    rc, out, err = _orden(maquina, "entrada local anadir", nueva.encode() + b"\n")
    assert rc == 0 and out == f"{maquina['actual']}\n{nueva}\n", err
    texto = maquina["ak"].read_text()
    assert f'{maquina["orden"]} {nueva} boveda\n' in texto and "yo@portatil" in texto and "# de la persona" in texto
    assert _orden(maquina, "entrada local anadir", nueva.encode())[:2] == (0, f"{maquina['actual']}\n{nueva}\n")
    tercera = _linea(C.generar("ssh"))
    assert _orden(maquina, "entrada local anadir", tercera.encode())[0] == of.RECHAZO, "nunca más de dos"
    rc, out, _ = _orden(maquina, "entrada local dejar", nueva.encode())
    assert rc == 0 and out == nueva + "\n"
    assert maquina["actual"] not in maquina["ak"].read_text() and "yo@portatil" in maquina["ak"].read_text()
    assert oct(maquina["ak"].stat().st_mode)[-3:] == "600"


@pytest.mark.parametrize("linea,entrada", [
    ("entrada local dejar", "otra"),                    # una clave que no es de la bóveda: no se deja sola
    ("entrada local anadir", "persona"),                # la de la persona, sin restricciones: no se vuelve de la bóveda
    ("entrada local anadir", 'command="sh" ssh-ed25519 AAAA'),
    ("entrada nodo leer", ""),
    ("entrada local borrar", ""),
])
def test_entrada_se_niega(maquina, linea, entrada):
    antes = maquina["ak"].read_text()
    datos = {"otra": _linea(C.generar("ssh")), "persona": maquina["persona"]}.get(entrada, entrada)
    rc, out, _ = _orden(maquina, linea, datos.encode())
    assert rc != 0 and not out and maquina["ak"].read_text() == antes


def test_entrada_no_toca_un_enlace(maquina, tmp_path):
    otro = tmp_path / "otro"
    otro.write_text(maquina["ak"].read_text())
    maquina["ak"].unlink()
    maquina["ak"].symlink_to(otro)
    rc, _, err = _orden(maquina, "entrada local anadir", _linea(C.generar("ssh")).encode())
    assert rc == of.RECHAZO and "es un enlace" in err and otro.read_text().count("boveda\n") == 1


def test_entrada_solo_en_una_maquina(maquina):
    lim = maquina["cfg"].parent / of.LIMITES_NOMBRE
    lim.write_text(json.dumps({"version": 1, "nodo": "n", "cts": ["200"], "raices": ["/srv"], "raices_nodo": []}))
    rc, _, err = _orden(maquina, "entrada local leer")
    assert rc == of.RECHAZO


def _como_nodo(maquina, enlace=of.AK_PROXMOX):
    """La misma raíz como un nodo de Proxmox: límites de nodo y authorized_keys de root como enlace a pmxcfs."""
    etc = maquina["cfg"].parent
    raiz = etc.parent.parent
    (etc / of.LIMITES_NOMBRE).write_text(json.dumps({"version": 1, "nodo": "nodo5", "cts": ["200"],
                                                     "raices": ["/srv"], "raices_nodo": []}))
    maquina["cfg"].write_text(json.dumps({"version": 1, "serie": 1, "nodo": "nodo5",
                                          "registro": str(raiz / "srv" / "r.log"), "cts": {}}))
    priv = raiz / "etc" / "pve" / "priv"
    priv.mkdir(parents=True)
    os.chmod(raiz / "etc" / "pve", 0o755)
    priv.chmod(0o700)
    real = priv / "authorized_keys"
    real.write_text(maquina["ak"].read_text())
    real.chmod(0o600)
    maquina["ak"].unlink()
    maquina["ak"].symlink_to(enlace)
    return real


def test_090_entrada_en_un_nodo_por_el_enlace_de_proxmox(maquina):
    real = _como_nodo(maquina)
    nueva = _linea(C.generar("ssh"))
    assert _orden(maquina, "entrada local leer")[0] == of.RECHAZO, "en un nodo es «entrada nodo»"
    rc, out, err = _orden(maquina, "entrada nodo anadir", nueva.encode())
    assert rc == 0 and out == f"{maquina['actual']}\n{nueva}\n", err
    assert f'{maquina["orden"]} {nueva} boveda\n' in real.read_text() and "yo@portatil" in real.read_text()
    assert os.readlink(maquina["ak"]) == of.AK_PROXMOX, "el enlace se queda como estaba"
    assert _orden(maquina, "entrada nodo anadir", _linea(C.generar("ssh")).encode())[0] == of.RECHAZO
    rc, out, _ = _orden(maquina, "entrada nodo dejar", nueva.encode())
    assert rc == 0 and out == nueva + "\n" and maquina["actual"] not in real.read_text()
    registro = (real.parents[3] / "srv" / "r.log").read_text()
    huella = of.huella_de_entrada(nueva.encode())
    assert huella.startswith("SHA256:") and f"op=entrada objetivo=nodo args=dejar resultado=ok clave {huella}" in registro
    assert nueva.split()[1] not in registro, "en el registro va la huella, nunca la clave"


def test_090_entrada_en_un_nodo_no_sigue_otro_enlace(maquina, tmp_path):
    otro = tmp_path / "otro"
    real = _como_nodo(maquina, enlace=str(otro))
    otro.write_text(real.read_text())
    rc, _, err = _orden(maquina, "entrada nodo anadir", _linea(C.generar("ssh")).encode())
    assert rc == of.RECHAZO and "enlace a otro sitio" in err and otro.read_text() == real.read_text()


def test_la_orden_de_instalar_es_la_que_reconoce_entrada():
    assert IN.CMD_REAL == f"python3 -I {of.PROGRAMA_REAL} {of.CONFIG_DEFECTO}"
    linea = f'command="{IN.CMD_REAL}",restrict,from="192.0.2.5" {_linea(C.generar("ssh"))} boveda'
    assert IN.LINEA_AK.fullmatch(linea + "\n") and of._linea_de_entrada(of.CONFIG_DEFECTO).fullmatch(linea)


def test_entrada_en_modo_libre(tmp_path):
    casa = tmp_path / "casa"
    (casa / ".ssh").mkdir(parents=True)
    ak = casa / ".ssh" / "authorized_keys"
    a, b, c = (_linea(C.generar("ssh")) for _ in range(3))
    persona = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOTRAOTRAOTRAOTRAOTRA"
    ak.write_text(f'# x\n{persona} yo\nrestrict,from="10.0.0.5" {a} boveda-libre\n')

    def g(accion, linea=""):
        r = subprocess.run(["sh", "-c", op.GUION_ENTRADA_LIBRE, "_", accion],
                           input=(linea + "\n").encode() if linea else b"", capture_output=True, timeout=20,
                           env={"HOME": str(casa), "PATH": "/usr/bin:/bin"})
        return r.returncode, r.stdout.decode()
    assert g("leer") == (0, a + "\n")
    assert g("anadir", b) == (0, f"{a}\n{b}\n") == g("anadir", b)
    assert f'restrict,from="10.0.0.5" {b} boveda-libre' in ak.read_text()
    assert g("anadir", c)[0] == 8 and g("dejar", c)[0] == 2 and g("anadir", persona)[0] == 7
    assert g("dejar", b) == (0, b + "\n")
    assert a not in ak.read_text() and f"{persona} yo" in ak.read_text() and "# x" in ak.read_text()
    assert oct(ak.stat().st_mode)[-3:] == "600"
    ak.unlink()
    ak.symlink_to(tmp_path / "otro")
    assert g("leer")[0] == 9


def test_la_conexion_ofrece_la_vieja_mientras_dura_la_rotacion(tmp_path):
    clave = tmp_path / "id_ed25519_nodos"
    clave.write_text("x")
    c = op.Conexion(host="192.0.2.5", clave=clave, known_hosts=tmp_path / "kh")
    assert str(op.clave_vieja(clave)) not in op._opciones_ssh(c)
    op.clave_vieja(clave).write_text("y")
    o = op._opciones_ssh(c)
    assert o[o.index(str(clave)) + 1:o.index(str(clave)) + 3] == ["-i", str(op.clave_vieja(clave))]
    import dataclasses
    assert str(op.clave_vieja(clave)) not in op._opciones_ssh(dataclasses.replace(c, con_vieja=False))


def test_claves_de_entrada_ok_no_se_fia_de_lo_que_llega():
    a, b = _linea(C.generar("ssh")), _linea(C.generar("ssh"))
    assert op.claves_de_entrada_ok(f"{a}\n{b}\n".encode(), "anadir", b) == [a, b]
    for salida, accion, linea in ((f"{a}\n".encode(), "anadir", b), (f"{a}\n{b}\n".encode(), "dejar", b),
                                  (f"{a} boveda\n".encode(), "leer", ""), (f"{a}\n{a}\n{b}\n".encode(), "leer", "")):
        with pytest.raises(op.ComprobacionFallida):
            op.claves_de_entrada_ok(salida, accion, linea)


class _Sitios:
    """Un conector con destinos que guardan sus claves de entrada; uno puede no contestar."""

    def __init__(self, restringidos=("vps-web",), libres=("pi",), nodos=("nodo5",), caidos=(), viejos=()):
        cx = lambda n: op.Conexion(host="192.0.2.5", clave=pathlib.Path("/x"), known_hosts=pathlib.Path("/kh"))
        self.maquinas = set(restringidos)
        self.conexiones = {n: cx(n) for n in (*restringidos, *nodos)}
        self.libres = type("L", (), {"conexiones": {n: cx(n) for n in libres}})()
        self.claves = {n: [] for n in (*restringidos, *libres, *nodos)}
        self.caidos = set(caidos)
        self.viejos = set(viejos)            # nodos con un receptor anterior a la 0.9.0: rechazan `entrada nodo`
        self.nodos_con_nueva: set = set()
        self.solo_nueva = False

    def lugar(self, n):
        return op.Lugar(n, "local")

    def lugar_nodo(self, n):
        return op.Lugar(n, "nodo")

    def _ofrece_la_vieja(self, nombre):
        tabla = self.libres.conexiones if nombre in self.libres.conexiones else self.conexiones
        return tabla[nombre].con_vieja

    def entrada(self, lugar, accion, linea=None):
        if lugar.nodo in self.caidos:
            raise op.ErrorConexion("ssh falló")
        if lugar.nodo in self.viejos:
            raise op.OrdenRechazada("entrada en nodo5/nodo: código 2 (la clave de entrada de un nodo de Proxmox se "
                                    "cambia desde su consola)")
        if accion == "dejar" and self._ofrece_la_vieja(lugar.nodo) and linea != self.claves[lugar.nodo][0]:
            raise op.ErrorConexion("se probó con la vieja: no se sabe si la nueva entra sola")
        k = self.claves[lugar.nodo]
        if accion == "dejar" and linea not in k:          # como el receptor: no deja sola una que no tiene
            raise op.OrdenRechazada("esa clave no es una de las de la bóveda aquí")
        if accion == "anadir" and linea not in k:
            k.append(linea)
        if accion == "dejar":
            k[:] = [linea]
        return list(k)

    def cerrojo_leer(self, lugar):
        if lugar.nodo not in self.nodos_con_nueva or self._ofrece_la_vieja(lugar.nodo):
            raise op.ErrorConexion("permiso denegado")


def _estado_con_clave(tmp_path):
    from boveda import nodos_conexion as NC
    from boveda.motor import clave_entrada as CE
    estado = tmp_path / "estado"
    (estado / ".ssh").mkdir(parents=True)
    CE._generar(estado / NC.CLAVE)
    return estado, CE, NC


@pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")
def test_rotar_la_clave_de_entrada_de_principio_a_fin(tmp_path):
    """Con un nodo de receptor anterior a la 0.9.0: su clave va por su consola, como hasta la 0.8.14."""
    estado, CE, NC = _estado_con_clave(tmp_path)
    antes = CE.publica(estado / NC.CLAVE)
    sitios = _Sitios(caidos={"pi"}, viejos={"nodo5"})
    for n in sitios.claves:
        sitios.claves[n].append(antes)
    rc, out = CE.ejecutar("empezar", estado, conector=lambda: sitios)
    assert rc == 1 and out["fase"] == "anadiendo" and out["actual"] == CE.huella(antes)
    nueva = CE.publica(CE.rutas(estado)["nueva"])
    assert sitios.claves["vps-web"] == [antes, nueva] and sitios.claves["pi"] == [antes]
    assert {s["nombre"]: s["estado"] for s in out["sitios"]} == {"vps-web": "hecho", "pi": "error", "nodo5": "a mano"}
    with pytest.raises(CE.ErrorClave, match="a medias"):
        CE.ejecutar("empezar", estado, conector=lambda: sitios)
    # Vuelve pi: la nueva pasa a ser la de entrar; nodo5 aún no la tiene, así que la vieja se queda.
    sitios.caidos.clear()
    rc, out = CE.ejecutar("seguir", estado, conector=lambda: sitios)
    assert rc == 1 and out["fase"] == "retirando" and CE.publica(estado / NC.CLAVE) == nueva
    assert sitios.claves == {"vps-web": [nueva], "pi": [nueva], "nodo5": [antes]}
    assert out["vieja"] == CE.huella(antes) and CE.huella(antes) in out["retirar_en_nodos"]
    assert [s["estado"] for s in out["sitios"] if s["nombre"] == "nodo5"] == ["pendiente"]
    sitios.nodos_con_nueva.add("nodo5")
    rc, out = CE.ejecutar("seguir", estado, conector=lambda: sitios)
    assert rc == 0 and out["fase"] == "ninguna" and not op.clave_vieja(estado / NC.CLAVE).exists()
    assert "--retirar-clave-ssh " + CE.huella(antes) in out["retirar_en_nodos"]
    assert "PRIVATE" not in json.dumps(out)


@pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")
def test_090_el_nodo_rota_su_clave_por_la_conexion(tmp_path):
    """0.9.0: un nodo con el receptor nuevo hace como una máquina: añadir, promover y dejar solo la nueva, sin
    consola y sin orden de `--retirar-clave-ssh`."""
    estado, CE, NC = _estado_con_clave(tmp_path)
    antes = CE.publica(estado / NC.CLAVE)
    sitios = _Sitios(libres=(), restringidos=(), nodos=("nodo5", "ser6"))
    for n in sitios.claves:
        sitios.claves[n].append(antes)
    rc, out = CE.ejecutar("empezar", estado, conector=lambda: sitios)
    assert rc == 0 and out["fase"] == "ninguna", out
    nueva = CE.publica(estado / NC.CLAVE)
    assert nueva != antes and sitios.claves == {"nodo5": [nueva], "ser6": [nueva]}
    assert {s["estado"] for s in out["sitios"]} == {"hecho"} and "retirar_en_nodos" not in out
    assert not op.clave_vieja(estado / NC.CLAVE).exists()


@pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")
def test_090_un_nodo_caido_para_la_rotacion_y_cancelar_lo_limpia(tmp_path):
    estado, CE, NC = _estado_con_clave(tmp_path)
    antes = CE.publica(estado / NC.CLAVE)
    sitios = _Sitios(libres=(), restringidos=(), nodos=("nodo5", "ser6"), caidos={"ser6"})
    for n in sitios.claves:
        sitios.claves[n].append(antes)
    rc, out = CE.ejecutar("empezar", estado, conector=lambda: sitios)
    assert rc == 1 and out["fase"] == "anadiendo" and len(sitios.claves["nodo5"]) == 2
    assert {s["nombre"]: s["estado"] for s in out["sitios"]} == {"nodo5": "hecho", "ser6": "error"}
    sitios.caidos.clear()
    rc, out = CE.ejecutar("cancelar", estado, conector=lambda: sitios)
    assert rc == 0 and sitios.claves == {"nodo5": [antes], "ser6": [antes]}


@pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")
def test_090_otro_rechazo_del_nodo_no_es_un_receptor_viejo(tmp_path):
    estado, CE, NC = _estado_con_clave(tmp_path)
    sitios = _Sitios(libres=(), restringidos=(), nodos=("nodo5",))

    def entrada(lugar, accion, linea=None):
        raise op.OrdenRechazada("entrada en nodo5/nodo: código 2 (ya hay 2 claves de la bóveda)")
    sitios.entrada = entrada
    rc, out = CE.ejecutar("empezar", estado, conector=lambda: sitios)
    assert rc == 1 and out["sitios"][0]["estado"] == "error" and "dos" not in out["sitios"][0]["estado"]


@pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")
def test_cancelar_la_rotacion_quita_la_nueva(tmp_path):
    estado, CE, NC = _estado_con_clave(tmp_path)
    antes = CE.publica(estado / NC.CLAVE)
    sitios = _Sitios(nodos=(), caidos={"pi"})
    for n in sitios.claves:
        sitios.claves[n].append(antes)
    CE.ejecutar("empezar", estado, conector=lambda: sitios)
    sitios.caidos.clear()
    rc, out = CE.ejecutar("cancelar", estado, conector=lambda: sitios)
    assert rc == 0 and out["fase"] == "ninguna" and sitios.claves == {"vps-web": [antes], "pi": [antes]}
    assert CE.publica(estado / NC.CLAVE) == antes and not CE.rutas(estado)["nueva"].exists()
    with pytest.raises(CE.ErrorClave):
        CE.ejecutar("cancelar", estado, conector=lambda: sitios)


@pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")
def test_un_corte_al_promover_se_termina(tmp_path):
    estado, CE, NC = _estado_con_clave(tmp_path)
    r = CE.rutas(estado)
    CE._generar(r["nueva"])
    CE._mover(r["actual"], r["vieja"])                 # se cortó aquí: sin clave de ahora
    assert CE.fase(estado) == "retirando" and r["actual"].is_file() and not r["nueva"].exists()
    CE._generar(r["nueva"])
    with pytest.raises(CE.ErrorClave, match="a mano"):
        CE.fase(estado)


def test_la_web_rota_la_clave_de_entrada(abierto, doble, estado):
    from boveda import nodos_conexion as NC
    (estado / ".ssh").mkdir(exist_ok=True)
    (estado / NC.CLAVE).with_suffix(".pub").write_text(_linea(C.generar("ssh")) + " boveda\n")
    html = abierto.get("/claves-ssh/entrada").get_data(as_text=True)        # 0.8.14: bajo Claves SSH
    assert "Rotar la clave de entrada" in html and 'action="/destinos/clave-entrada/empezar"' in html
    assert 'href="/claves-ssh/entrada"' in abierto.get("/claves-ssh?ver=boveda").get_data(as_text=True)
    assert 'action="/destinos/clave-entrada/empezar"' not in abierto.get("/destinos").get_data(as_text=True)
    doble.sitios_clave = [{"nombre": "vps-web", "clase": "restringido", "estado": "error", "motivo": "no contesta"}]
    r = abierto.post("/destinos/clave-entrada/empezar", {})
    assert r.status_code == 502 and "no contesta" in r.get_data(as_text=True)
    assert doble.fase_clave == "anadiendo"
    doble.sitios_clave = [{"nombre": "vps-web", "clase": "restringido", "estado": "hecho"}]
    r = abierto.post("/destinos/clave-entrada/seguir", {})
    assert r.status_code == 200 and "rotada" in r.get_data(as_text=True)
    assert abierto.post("/destinos/clave-entrada/borrar", {}).status_code == 404
    assert ("clave_entrada", "seguir") in doble.llamadas


@pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")
def test_rotar_la_clave_de_entrada_sin_nodos_ni_destinos(tmp_path, monkeypatch):
    from boveda.conectores import elegir
    from boveda.motor import datos as D
    estado, CE, NC = _estado_con_clave(tmp_path)
    antes = CE.publica(estado / NC.CLAVE)
    monkeypatch.setenv(elegir.VARIABLE, str(estado / NC.FICHERO))
    monkeypatch.setattr(D, "datos", lambda: (_ for _ in ()).throw(D.ErrorDatos("sin datos")))
    rc, out = CE.ejecutar("empezar", estado)
    assert rc == 0 and out["fase"] == "ninguna" and out["sitios"] == [] and CE.publica(estado / NC.CLAVE) != antes
    assert "retirar_en_nodos" not in out
