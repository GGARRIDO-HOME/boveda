"""0.7.4: «Darle acceso directo» a un CT por su nodo (docs/DISENO-0.7.md, «El modelo: tres tipos de destino»).

El nodo instala en su CT el receptor de una máquina con lo que el propio nodo ya permite (las raíces de sus CT, su
firmante y el `from=` de la línea de la bóveda) y la clave de stdin, y devuelve la clave de servidor del CT. La bóveda
lo da de alta en «Destinos» con esa clave: no se fía de la primera conexión.

En las pruebas, `pct` es falso: corre el guion en el propio equipo, con la instalación en otra raíz (`--raiz`), nunca
en / ni en el `~/.ssh` de verdad.
"""
import io
import json
import os
import pathlib
import subprocess
import sys

import pytest

from boveda import destinos as DS
from boveda.conectores import instalar_nodo as IN
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.motor import claves as C
from test_050_web_inventario import _conectado

PCT_FALSO = r'''#!PYTHON
import os, subprocess, sys
# pct exec CT -- sh -c GUION _ ARG...
ct, guion, resto = sys.argv[2], sys.argv[6], sys.argv[7:]
raiz = os.environ.get("RAIZ_CT") or open(os.path.join(os.path.dirname(__file__), "raiz-ct")).read().strip()
guion = guion.replace('python3 -I "$d/instalar_nodo.py"', f'PYTHON -I "$d/instalar_nodo.py" --raiz {raiz}')
guion = guion.replace("k=/etc/ssh/", f"k={raiz}/etc/ssh/")
if os.path.exists(os.path.join(os.path.dirname(__file__), "falta-python")):
    guion = guion.replace("command -v python3", "command -v python3-que-no-hay")
sys.exit(subprocess.run(["sh", "-c", guion, *resto]).returncode)
'''


def _linea():
    return " ".join(C.publica("ssh", C.generar("ssh")).split()[:2])


@pytest.fixture
def nodo(tmp_path, monkeypatch):
    """Un nodo con la receptora (límites de nodo, firmante, la línea de la bóveda en su authorized_keys) y un CT 151
    cuya raíz es tmp/ct (con su clave de servidor)."""
    raiz = tmp_path / "nodo"
    etc, ssh, pve, bin_ = raiz / "etc" / "boveda", raiz / "root" / ".ssh", raiz / "pve", tmp_path / "bin"
    ct = tmp_path / "ct"
    for d in (etc, ssh, pve / "lxc", pve / "qemu-server", bin_, ct / "root", ct / "etc" / "ssh", ct / "srv"):
        d.mkdir(parents=True, exist_ok=True)
    for d in (tmp_path, raiz, raiz / "etc", etc, raiz / "root", bin_):
        os.chmod(d, 0o755)
    ssh.chmod(0o700)
    (pve / "lxc" / "151.conf").write_text("")
    (pve / "qemu-server" / "152.conf").write_text("")
    ruta_cfg = etc / "orden-forzada.json"
    orden = f'command="python3 -I {of.PROGRAMA_REAL} {ruta_cfg}",restrict,from="192.0.2.40"'
    (ssh / "authorized_keys").write_text(f"{orden} {_linea()} boveda\n")
    (ssh / "authorized_keys").chmod(0o600)
    firmante = _linea()
    (etc / of.FIRMANTE_NOMBRE).write_text(f"{of.PRINCIPAL_FIRMA} {firmante}\n")
    (etc / of.LIMITES_NOMBRE).write_text(json.dumps({"version": 1, "nodo": "nodo5", "cts": ["151", "152"],
                                                     "raices": ["/srv"], "raices_nodo": [], "pve": str(pve)}))
    ruta_cfg.write_text(json.dumps({"version": 1, "serie": 1, "nodo": "nodo5", "registro": str(tmp_path / "r.log"),
                                    "ruta_binarios": f"{bin_}:/usr/bin:/bin", "cts": {}, "nodo_ficheros": {}}))
    for f in etc.iterdir():
        f.chmod(0o644)
    (bin_ / "pct").write_text(PCT_FALSO.replace("PYTHON", sys.executable))
    (bin_ / "sshd").write_text("#!/bin/sh\nexit 0\n")
    for f in bin_.iterdir():
        f.chmod(0o755)
    (bin_ / "raiz-ct").write_text(str(ct))
    # El receptor y el instalador, como en el nodo: 0644 en una carpeta que solo escribe su dueño.
    lib = tmp_path / "lib"
    lib.mkdir()
    os.chmod(lib, 0o755)
    for f in ("orden_forzada.py", "instalar_nodo.py"):
        (lib / f).write_bytes(pathlib.Path(of.__file__).with_name(f).read_bytes())
        (lib / f).chmod(0o644)
    monkeypatch.setattr(of, "__file__", str(lib / "orden_forzada.py"))
    servidor = _linea()
    (ct / "etc" / "ssh" / "ssh_host_ed25519_key.pub").write_text(f"{servidor} root@ct151\n")
    return {"cfg": ruta_cfg, "ct": ct, "firmante": firmante, "servidor": servidor, "bin": bin_}


def _orden(m, linea, entrada=b""):
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": linea}, stdin=io.BytesIO(entrada), stdout=out, stderr=err,
                 argv=[str(m["cfg"])])
    return rc, out.getvalue().decode(), err.getvalue()


def test_dar_acceso_instala_el_receptor_con_lo_que_el_nodo_permite(nodo):
    clave = _linea()
    rc, out, err = _orden(nodo, "dar_acceso 151 web-ct151", clave.encode() + b"\n")
    assert rc == 0, err
    assert json.loads(out) == {"receptor": of.VERSION_RECEPTOR, "clave_servidor": nodo["servidor"]}
    ct = nodo["ct"]
    lim = json.loads((ct / "etc/boveda" / of.LIMITES_NOMBRE).read_text())
    assert lim == {"version": 1, "modo": "maquina", "nodo": "web-ct151", "raices": ["/srv"]}
    assert (ct / "etc/boveda" / of.FIRMANTE_NOMBRE).read_text() == f"{of.PRINCIPAL_FIRMA} {nodo['firmante']}\n"
    ak = (ct / "root/.ssh/authorized_keys").read_text()
    assert ak == f'command="{IN.CMD_REAL}",restrict,from="192.0.2.40" {clave} boveda\n', "el mismo from= que el nodo"
    for f in ("orden_forzada.py", "instalar_nodo.py"):
        assert (ct / "usr/local/lib/boveda" / f).read_bytes() == pathlib.Path(IN.__file__).with_name(f).read_bytes()


@pytest.mark.parametrize("linea,entrada,motivo", [
    ("dar_acceso 152 web", "clave", "VM"),                       # una VM: con la línea de «Destinos»
    ("dar_acceso 153 web", "clave", "no permitido"),             # fuera de los límites
    ("dar_acceso 151 web", 'command="sh" ssh-ed25519 AAAA', "clave pública"),
    ("dar_acceso 151 local", "clave", ""),
    ("dar_acceso 151 Web", "clave", ""),
])
def test_dar_acceso_se_niega(nodo, linea, entrada, motivo):
    rc, out, err = _orden(nodo, linea, (_linea() if entrada == "clave" else entrada).encode())
    assert rc == of.RECHAZO and not out and motivo in err
    assert not (nodo["ct"] / "etc/boveda").exists()


def test_dar_acceso_dice_lo_que_le_falta_al_ct(nodo):
    (nodo["bin"] / "falta-python").write_text("")
    rc, _, err = _orden(nodo, "dar_acceso 151 web", _linea().encode())
    assert rc == of.NO_EXISTE and "python3" in err
    (nodo["bin"] / "falta-python").unlink()
    (nodo["ct"] / "etc/ssh/ssh_host_ed25519_key.pub").unlink()
    rc, _, err = _orden(nodo, "dar_acceso 151 web", _linea().encode())
    assert rc == of.NO_EXISTE and "clave de servidor" in err


def test_dar_acceso_no_se_fia_de_la_clave_de_servidor_que_da_el_ct(nodo):
    (nodo["ct"] / "etc/ssh/ssh_host_ed25519_key.pub").write_text("ssh-rsa AAAAB3NzaC1yc2E root@ct\n")
    rc, out, err = _orden(nodo, "dar_acceso 151 web", _linea().encode())
    assert rc == of.COMPROBACION and not out


def test_dar_acceso_sin_la_linea_de_la_boveda_en_el_nodo(nodo):
    ak = nodo["cfg"].parent.parent.parent / "root/.ssh/authorized_keys"
    ak.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOTRA otra\n")
    rc, _, err = _orden(nodo, "dar_acceso 151 web", _linea().encode())
    assert rc == of.NO_EXISTE and "línea de la bóveda" in err and not (nodo["ct"] / "etc/boveda").exists()


def test_dar_acceso_sin_el_instalador_al_lado(nodo, tmp_path, monkeypatch):
    sola = tmp_path / "sola"
    sola.mkdir()
    os.chmod(sola, 0o755)
    (sola / "orden_forzada.py").write_bytes(pathlib.Path(IN.__file__).with_name("orden_forzada.py").read_bytes())
    monkeypatch.setattr(of, "__file__", str(sola / "orden_forzada.py"))
    rc, _, err = _orden(nodo, "dar_acceso 151 web", _linea().encode())
    assert rc == of.NO_EXISTE and "«Nodos»" in err


def test_dar_acceso_en_una_maquina_se_niega(nodo):
    lim = nodo["cfg"].parent / of.LIMITES_NOMBRE
    lim.write_text(json.dumps({"version": 1, "modo": "maquina", "nodo": "m", "raices": ["/srv"]}))
    cfg = json.loads(nodo["cfg"].read_text())
    cfg.pop("cts"), cfg.pop("nodo_ficheros")
    cfg.update(nodo="m", maquina={"ficheros": {}, "directorios_compose": [], "unidades": [], "contenedores": {},
                                  "postgres": {}})
    nodo["cfg"].write_text(json.dumps(cfg))
    rc, _, err = _orden(nodo, "dar_acceso local web", _linea().encode())
    assert rc == of.RECHAZO


def test_la_instalacion_del_nodo_deja_el_instalador(tmp_path):
    raiz = tmp_path / "raiz"
    (raiz / "root").mkdir(parents=True)
    pub = tmp_path / "c.pub"
    pub.write_text(_linea() + "\n")
    IN.instalar(str(raiz), str(pub), "192.0.2.40", ["151"], ["/srv"], nodo="nodo5")
    assert (raiz / "usr/local/lib/boveda/instalar_nodo.py").read_bytes() == pathlib.Path(IN.__file__).read_bytes()


def test_el_cliente_comprueba_lo_que_devuelve_dar_acceso(monkeypatch):
    o = op.Orden({}, None)
    servidor = _linea()
    respuesta = [json.dumps({"receptor": "0.7.4", "clave_servidor": servidor}).encode()]
    enviado = []
    monkeypatch.setattr(o, "_correr", lambda lugar, op_, args, entrada, tope: enviado.append((op_, args, entrada))
                        or respuesta[0])
    clave = _linea()
    assert o.dar_acceso(op.Lugar("nodo5", "151"), "web", clave + " comentario") == {"receptor": "0.7.4",
                                                                                  "clave_servidor": servidor}
    assert enviado == [("dar_acceso", ["web"], clave.encode() + b"\n")]
    for mala in (b"no json", json.dumps({"receptor": "0.7.4", "clave_servidor": "ssh-rsa AAAA"}).encode(),
                 json.dumps({"receptor": "x;y", "clave_servidor": servidor}).encode()):
        respuesta[0] = mala
        with pytest.raises(op.ComprobacionFallida):
            o.dar_acceso(op.Lugar("nodo5", "151"), "web", clave)
    for lugar, nombre in ((op.Lugar("nodo5", "nodo"), "web"), (op.Lugar("m", "local"), "web"),
                          (op.Lugar("nodo5", "151"), "local"), (op.Lugar("nodo5", "151"), "Web")):
        with pytest.raises(op.OrdenRechazada):
            o.dar_acceso(lugar, nombre, clave)


def test_el_motor_valida_la_peticion(capsys):
    from boveda.motor import nodos as MN
    for args in (["acceso", "nodo5", "151"], ["acceso", "nodo5", "0151", "web"], ["acceso", "nodo5", "151", "local"],
                 ["acceso", "n;x", "151", "web"]):
        assert MN.main(args) == 2


# ── la web ─────────────────────────────────────────────────────────────────────────────────────────

def test_la_web_da_acceso_directo_y_lo_da_de_alta(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    nav = _conectado(tmp_path, estado, doble, reloj)
    nav.post("/nodos/nodo5/inventario", {})
    html = nav.get("/maquinas/205").get_data(as_text=True)
    assert "Darle acceso directo" in html and 'name="guest" value="205"' in html
    r = nav.post("/destinos/acceso-directo", {"guest": "205", "nombre": "web-ct205", "host": "192.0.2.205",
                                              "puerto": "22"})
    texto = r.get_data(as_text=True)
    assert r.status_code == 200, texto[-800:]
    assert ("dar_acceso", "nodo5", "205", "web-ct205") in doble.llamadas
    d = DS.cargar(estado)["web-ct205"]
    assert d == {"host": "192.0.2.205", "puerto": 22, "usuario": "root", "modo": "restringido"}
    assert doble.clave_servidor_guest.split()[1] in (estado / DS.KNOWN_HOSTS).read_text()
    assert ("nodo", "configurar", "web-ct205") in doble.llamadas and "«ct: web-ct205»" in texto


@pytest.mark.parametrize("campos,codigo", [
    ({"guest": "205", "nombre": "nodo5", "host": "192.0.2.205"}, 400),         # ya es un nodo
    ({"guest": "100", "nombre": "web", "host": "192.0.2.205"}, 400),           # una VM
    ({"guest": "999", "nombre": "web", "host": "192.0.2.205"}, 400),
    ({"guest": "205", "nombre": "Web;x", "host": "192.0.2.205"}, 400),
    ({"guest": "205", "nombre": "web", "host": "a b"}, 400),
])
def test_la_web_no_da_acceso_a_lo_que_no_vale(tmp_path, estado, doble, reloj, desbloqueo_simulado, campos, codigo):
    nav = _conectado(tmp_path, estado, doble, reloj)
    nav.post("/nodos/nodo5/inventario", {})
    assert nav.post("/destinos/acceso-directo", campos).status_code == codigo
    assert not any(l[0] == "dar_acceso" for l in doble.llamadas) and not DS.cargar(estado)


def test_si_el_nodo_no_da_acceso_no_se_da_de_alta(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    nav = _conectado(tmp_path, estado, doble, reloj)
    nav.post("/nodos/nodo5/inventario", {})
    doble.fallar["dar_acceso"] = "el nodo nodo5 no dio acceso directo al CT 205: el CT no tiene python3"
    r = nav.post("/destinos/acceso-directo", {"guest": "205", "nombre": "web", "host": "192.0.2.205"})
    assert r.status_code == 502 and "python3" in r.get_data(as_text=True) and not DS.cargar(estado)
