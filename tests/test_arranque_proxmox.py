"""Pruebas de empaquetado/arranque-proxmox.sh con dobles en el PATH. Nada se ejecuta contra un nodo real.

Los dobles (pct, pvesh, pveam, tailscale, git, ssh-keygen, python3, ping, sleep, id) anotan lo que se les
pide en un diario y responden desde un estado fingido. Lo que el guion manda ejecutar DENTRO del CT
(`pct exec ... bash -c`) no se ejecuta: el doble anota la función ct_* y sus argumentos y responde como un
CT sano. Por eso estas pruebas miran la orquestación (qué se pide, en qué orden, con qué argumentos y qué
se niega); el código de dentro del CT lo vigilan shellcheck y la lectura. `python3 -I -c` (JSON) sí se
ejecuta de verdad, con el intérprete real.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import weakref

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = RAIZ / "empaquetado" / "arranque-proxmox.sh"
SHELLCHECK = shutil.which("shellcheck") or shutil.which("shellcheck", path=os.path.dirname(sys.executable))

HUELLA = "SHA256:FAKEHUELLAPRUEBA"
CODIGO = "ABCD-EFGH-JKLM-NPQR"
PUB_NODOS = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPUBNODOSPRUEBAXXXXXXXXXXXX boveda-nodos"
PUB_FIRMA = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPUBFIRMAPRUEBAXXXXXXXXXXX boveda-firma"
VERIFICADO = "/opt/boveda/actual/VERIFICADO"
MARCA = "/etc/boveda/instalada"
SOPS_SHA = "e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b"
PIMIENTA = "/var/lib/boveda/pimienta-huellas"
SSH_NODOS = "/var/lib/boveda/.ssh"
PROXY = "http://127.0.0.1:8470"
# La etiqueta por defecto del guion y la versión del paquete son la misma (tests/test_032_guion.py lo vigila).
ETIQUETA_PAQUETE = "v" + __import__("tomllib").loads((RAIZ / "pyproject.toml").read_text())["project"]["version"]

# Dobles: un único intérprete (este fichero) con el nombre del comando en argv[0].
def crear_origen(src: pathlib.Path, firmante: pathlib.Path, etiqueta: str) -> None:
    """Un repo con el instalador (copia de los ficheros reales) y la etiqueta firmada con una clave de prueba."""
    clave = src.parent / (src.name + "-clave")
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "firma-boveda", "-f", str(clave)],
                   check=True, capture_output=True)
    pub = clave.with_suffix(clave.suffix + ".pub").read_text().split()
    firmante.write_text(f"firma-boveda {pub[0]} {pub[1]}\n")
    src.mkdir(exist_ok=True)
    # Lo que el guion extrae de la etiqueta: el instalador, la orden forzada y el criterio de funnel (boveda/funnel.py).
    for rel in ("boveda/conectores/instalar_nodo.py", "boveda/conectores/orden_forzada.py", "boveda/funnel.py"):
        dst = src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes((RAIZ / rel).read_bytes())
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "prueba", "GIT_AUTHOR_EMAIL": "p@x",
           "GIT_COMMITTER_NAME": "prueba", "GIT_COMMITTER_EMAIL": "p@x"}
    git = ["git", "-C", str(src), "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main"]
    subprocess.run(["git", "-C", str(src), "init", "-q"], check=True, env=env)
    subprocess.run([*git, "add", "."], check=True, env=env)
    subprocess.run([*git, "commit", "-q", "-m", "origen de prueba"], check=True, env=env)
    subprocess.run([*git, "-c", "gpg.format=ssh", "-c", f"user.signingkey={clave}", "tag", "-s", etiqueta, "-m", "t"],
                   check=True, env=env, capture_output=True)


DOBLE = r'''
import json, os, re, sys
ruta = os.environ["BOVEDA_DOBLES"]
nombre = os.path.basename(sys.argv[0])
argv = sys.argv[1:]
VER = VERIFICADO
MARCA = MARCA
PUB_NODOS = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPUBNODOSPRUEBAXXXXXXXXXXXX boveda-nodos"
PUB_FIRMA = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPUBFIRMAPRUEBAXXXXXXXXXXX boveda-firma"
est_path = os.path.join(ruta, "estado.json")
est = json.load(open(est_path))

def log(**kw):
    with open(os.path.join(ruta, "log.jsonl"), "a") as f:
        f.write(json.dumps({"cmd": nombre, **kw}) + "\n")

def salir(rc=0, out=""):
    sys.stdout.write(out)
    # Escritura atómica: otro doble concurrente no debe leer el estado a medio escribir.
    with open(est_path + ".tmp", "w") as f:
        json.dump(est, f)
    os.replace(est_path + ".tmp", est_path)
    sys.exit(rc)

def añadir(ruta_ct):
    if ruta_ct not in est["rutas"]:
        est["rutas"].append(ruta_ct)

def exec_ct(cid, fn, args):
    # Ruido del CT (escape sequences) en la salida de las funciones que el guion no captura: lo fija test_031_nodo_guion.py.
    if fn in ("ct_ts_arrancar", "ct_ts_parar"):
        sys.stdout.write(est.get("ruido_salida", ""))
        sys.stderr.write(est.get("ruido_error", ""))
    ct = est["cts"].get(cid)
    if ct is None:
        return 1, ""
    if fn == "ct_existe":
        return (0 if args[0] in est["rutas"] else 1), ""
    if fn == "ct_instalada":
        return (0 if VER in est["rutas"] and est["etiqueta"] == args[0] else 1), ""
    if fn == "ct_marca":
        return (0 if MARCA in est["rutas"] else 1), ""
    if fn == "ct_ip":
        return 0, ct.get("ip_ct_dice", ct["ip"]) + "\n"
    if fn == "ct_pub":
        return 0, (PUB_NODOS if args[0].endswith("id_ed25519_nodos.pub") else PUB_FIRMA) + "\n"
    if fn == "ct_leer_herramienta":
        return 0, "# instalar_nodo de prueba\n"
    if fn == "ct_verificar":
        if est["firma_ok"]:
            return 0, 'Good "git" signature for firma-boveda with ED25519 key SHA256:FAKE\n'
        return 1, ""
    if fn == "ct_codigo":
        return 0, est["codigo"] + "\n"
    if fn == "ct_ts_arrancar":
        est["ts_arrancado"] = True
        est["ts_llamadas"] = 0
    if fn == "ct_ts_estado":
        if est["ts_estado"] != "Running" and est.get("ts_arrancado") and est.get("ts_aprobar_tras") is not None:
            est["ts_llamadas"] += 1
            if est["ts_llamadas"] >= est["ts_aprobar_tras"]:
                est["ts_estado"] = "Running"
        return 0, '"BackendState": "%s"\n' % est["ts_estado"]
    if fn == "ct_ts_url":
        return 0, (est["login_url"] + "\n") if est.get("ts_arrancado") else ""
    if fn == "ct_ts_tun":
        # tailscaled con TUN si el CT tiene /dev/net/tun (dev0), salvo que el escenario diga otra cosa.
        return 0, '"TUN": %s\n' % ("true" if ct.get("ts_tun", bool(ct.get("dev0"))) else "false")
    if fn == "ct_serve_json":
        if est.get("serve_json_falla"):
            return 1, ""
        return 0, json.dumps(est["serve"]) + "\n"
    if fn == "ct_serve":
        est["serve"] = est["serve_tras"]
        return 0, ""
    if fn == "ct_dns":
        return 0, est.get("dns", "boveda.tail1234.ts.net") + "\n"
    # Pasos que cambian el CT: rc del escenario y lo que dejan.
    if fn == "ct_sops":
        añadir("/usr/local/bin/sops")
        return est.get("sops_rc", 0), ""
    if fn == "ct_tailscale":
        añadir("/etc/apt/sources.list.d/tailscale.list")
    if fn == "ct_clonar":
        añadir("/opt/boveda-src/.git")
    if fn == "ct_instalar":
        añadir(VER)
        est["etiqueta"] = args[0]
    if fn == "ct_claves":
        for p in ["/var/lib/boveda/.ssh/id_ed25519_nodos", "/var/lib/boveda/.ssh/id_ed25519_nodos.pub",
                  "/var/lib/boveda/firma-nodos.pendiente", "/var/lib/boveda/firma-nodos.pendiente.pub"]:
            añadir(p)
    return 0, ""

if nombre == "pveversion":
    salir(0, est.get("pve", "pve-manager/8.4.1/2a5fa54a8503f96d (running kernel: 6.8.12-4-pve)") + "\n")

if nombre == "id":
    salir(0, "%d\n" % est.get("uid", 0)) if argv == ["-u"] else salir(1)

if nombre == "python3":
    if argv[:2] == ["-I", "-c"] or (est.get("py_real") and argv[:1] == ["-I"]):
        os.execv(os.environ["BOVEDA_PY_REAL"], [os.environ["BOVEDA_PY_REAL"], *argv])
    log(argv=argv)
    salir(est.get("py_rc", 0))

if nombre == "ssh-keygen":
    if argv[:1] == ["-Y"]:   # la verificación del NODO es real: git llama a ssh-keygen -Y verify
        os.execv(os.environ["BOVEDA_SSHKEYGEN_REAL"], [os.environ["BOVEDA_SSHKEYGEN_REAL"], *argv])
    log(argv=argv)
    salir(0, "256 %s firma-boveda (ED25519)\n" % est["huella"] if argv[:1] == ["-lf"] else "")

if nombre == "git":          # git real: el nodo clona, verifica la etiqueta y extrae el instalador de verdad
    os.execv(os.environ["BOVEDA_GIT_REAL"], [os.environ["BOVEDA_GIT_REAL"], *argv])

if nombre == "tailscale":
    log(argv=argv)
    salir(0)

if nombre == "sleep":
    salir(0)

if nombre == "ip":             # ip -4 -o route get IP_CT: la IP con la que el nodo ve al CT
    log(argv=argv)
    if est.get("ip_ruta") is None:
        salir(1)
    salir(0, "%s dev vmbr0 src %s uid 0\n" % (argv[-1], est["ip_ruta"]))

if nombre == "lxc-info":
    log(argv=argv)
    cid = argv[argv.index("-n") + 1]
    ct = est["cts"].get(cid)
    if ct is None or ct["estado"] != "running":
        salir(1)
    salir(0, "%d\n" % (100000 + int(cid)))

if nombre == "nsenter":
    log(argv=argv)
    ct = est["cts"].get(str(int(argv[argv.index("-t") + 1]) - 100000))
    if ct is None:
        salir(1)
    salir(0, "2: eth0    inet %s brd 0.0.0.0 scope global eth0\n" % ct.get("ip_nodo", ct["ip"]))

if nombre == "ping":
    log(argv=argv)
    salir(0 if argv[-1] in est["ping_ok"] else 1)

if nombre == "pveam":
    log(argv=argv)
    if argv[:1] == ["list"]:
        salir(0, "".join("local:vztmpl/%s\t200MB\n" % p for p in est["plantillas"]))
    if argv[:1] == ["available"]:
        salir(0, "".join("system\t%s\t1GB\n" % p for p in est["disponibles"]))
    if argv[:1] == ["download"]:
        est["plantillas"].append(argv[-1])
        salir(0)
    salir(0)

if nombre == "pvesh":
    log(argv=argv)
    if argv[:2] == ["get", "/cluster/resources"]:
        recursos = [{"vmid": int(i), "type": c["tipo"]} for i, c in est["cts"].items()]
        recursos += [{"vmid": int(i), "type": t} for i, t in est["vms"].items()]
        salir(0, json.dumps(recursos))
    if argv[:2] == ["get", "/cluster/backup"]:
        salir(0, json.dumps([{"id": k, "exclude-path": v} for k, v in est["copias"].items()]))
    if argv[:1] == ["set"]:
        jid = argv[1].rsplit("/", 1)[-1]
        excl = [argv[i + 1] for i, a in enumerate(argv) if a == "--exclude-path"]
        est["copias"][jid] = excl[-1:] if est.get("pvesh_pierde") else excl
        if est.get("pvesh_pierde_previas"):
            est["copias"][jid] = [x for x in excl if x in ("/var/lib/boveda/pimienta-huellas", "/var/lib/boveda/.ssh")]
        salir(0)
    salir(1)

if nombre == "pct":
    sub = argv[0]
    if sub == "exec":
        cid = argv[1]
        cmd = argv[argv.index("--") + 1:]
        script = cmd[2]
        m = re.search(r'(ct_\w+) "\$@"$', script)
        fn, args = m.group(1), cmd[4:]
        log(sub="exec", ct=cid, fn=fn, args=args)
        rc, out = exec_ct(cid, fn, args)
        salir(rc, out)
    log(argv=argv)
    if sub == "status":
        ct = est["cts"].get(argv[1])
        salir(0, "status: %s\n" % ct["estado"]) if ct else salir(2)
    if sub == "create":
        cid = argv[1]
        if cid in est["cts"]:
            salir(1)
        red = argv[argv.index("--net0") + 1]
        ip = re.search(r"ip=([^,]+)", red).group(1)
        net0 = ip
        if ip == "dhcp":
            ip = est["ip_dhcp"]
        est["cts"][cid] = {"tipo": "lxc", "estado": "stopped", "ip": ip, "unpriv": True, "net0": net0,
                           "dev0": argv[argv.index("--dev0") + 1] if "--dev0" in argv else None}
        salir(0)
    if sub == "start":
        est["cts"][argv[1]]["estado"] = "running"
        salir(0)
    if sub == "config":
        ct = est["cts"].get(argv[1], {})
        salir(0, "unprivileged: %d\nnet0: name=eth0,bridge=vmbr0,ip=%s,type=veth\n%s"
              % (1 if ct.get("unpriv") else 0, ct.get("net0", "dhcp"),
                 "dev0: %s\n" % ct["dev0"] if ct.get("dev0") else ""))
    if sub == "list":
        filas = ["VMID       Status     Lock         Name"]
        filas += ["%s  %s  -  x" % (c, d["estado"]) for c, d in est["cts"].items()]
        salir(0, "\n".join(filas) + "\n")
    salir(0)

salir(1)
'''.replace("VER = VERIFICADO", "VER = %r" % VERIFICADO).replace("MARCA = MARCA", "MARCA = %r" % MARCA)


class Entorno:
    def __init__(self, tmp_path, **estado):
        self.dir = tmp_path / "dobles"
        self.bin = tmp_path / "bin"
        self.dir.mkdir()
        self.bin.mkdir()
        self.trabajo = tmp_path / "trabajo"
        self.trabajo.mkdir()
        base = {
            "uid": 0, "huella": HUELLA, "py_rc": 0, "sops_rc": 0,
            "cts": {"101": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.101/22", "unpriv": True},
                    "102": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.102/22", "unpriv": True}},
            "vms": {"200": "qemu"},
            "plantillas": ["debian-13-standard_13.1-2_amd64.tar.zst"],
            "disponibles": ["debian-13-standard_13.1-2_amd64.tar.zst", "debian-13-standard_13.2-1_amd64.tar.zst"],
            "copias": {"backup-nodo1": [f"/ruta/vieja/{i}" for i in range(34)], "backup-sin": []},
            "ping_ok": [], "ip_dhcp": "10.20.30.150/22", "firma_ok": True,
            "codigo": CODIGO, "ts_estado": "NeedsLogin", "ts_aprobar_tras": 2,
            "login_url": "https://login.tailscale.com/a/abc123",
            # Sin «AllowFunnel» en el estado «sano». Con el criterio de boveda/funnel.py (un objeto no vacío cuenta como
            # funnel), un «AllowFunnel» con valores false también se niega: lo fija test_arranque_nodo.py.
            "serve": {}, "serve_tras": {"Web": {"boveda.tail1234.ts.net:443": {"Handlers": {"/": {"Proxy": PROXY}}}}},
            "rutas": [], "etiqueta": None,
        }
        base.update(estado)
        (self.dir / "estado.json").write_text(json.dumps(base))
        codigo = DOBLE
        for nombre in ["pct", "pvesh", "pveam", "tailscale", "git", "ssh-keygen", "python3", "ping", "sleep", "id",
                       "lxc-info", "nsenter", "ip", "pveversion"]:
            p = self.bin / nombre
            # Un solo argumento en el shebang: Linux no separa «-I -B».
            p.write_text(f"#!{sys.executable}\n" + codigo)
            p.chmod(0o755)
        # Un origen git REAL con una etiqueta firmada por una clave de prueba. Ruta corta y sin «_»: el guion
        # valida las rutas con [A-Za-z0-9._+/-].
        self.src = pathlib.Path(tempfile.mkdtemp(prefix="fuente-"))
        weakref.finalize(self, shutil.rmtree, str(self.src), True)
        self.raiz_nodo = tmp_path / "raiz-nodo"
        self.raiz_nodo.mkdir()
        if not base.get("nodo_sin_tun"):                        # un nodo Proxmox tiene /dev/net/tun (lo usa QEMU)
            (self.raiz_nodo / "dev/net").mkdir(parents=True)
            (self.raiz_nodo / "dev/net/tun").symlink_to("/dev/null")
        self.firmante = tmp_path / "allowed_signers"
        crear_origen(self.src, self.firmante, base.get("etiqueta_firmada", ETIQUETA_PAQUETE))

    def estado(self):
        return json.loads((self.dir / "estado.json").read_text())

    def log(self):
        p = self.dir / "log.jsonl"
        if not p.exists():
            return []
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]

    def borrar_log(self):
        p = self.dir / "log.jsonl"
        if p.exists():
            p.unlink()

    def ejecutar(self, *args, entrada="", si=True, firmante=True):
        env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
               "BOVEDA_DOBLES": str(self.dir), "BOVEDA_PY_REAL": sys.executable,
               "BOVEDA_GIT_REAL": shutil.which("git"), "BOVEDA_SSHKEYGEN_REAL": shutil.which("ssh-keygen"),
               "BOVEDA_RAIZ_NODO": str(self.raiz_nodo)}
        cmd = ["bash", str(SCRIPT)]
        if firmante:
            cmd += ["--firmante", str(self.firmante)]
        # Valores por defecto de prueba: el origen local (nunca la red) y un nombre de nodo válido.
        if "--fuente" not in args and "--bundle" not in args:
            cmd += ["--fuente", str(self.src)]
        if "--nodo" not in args:
            cmd += ["--nodo", "nodo-prueba"]
        cmd += list(args)
        if si:
            cmd.append("--si")
        return subprocess.run(cmd, input=entrada, capture_output=True, text=True, env=env, timeout=600,
                              cwd=self.trabajo)

    # Consultas sobre el diario
    def pct(self, fn=None, sub="exec"):
        return [e for e in self.log() if e["cmd"] == "pct" and (fn is None or e.get("fn") == fn)
                and e.get("sub", e.get("argv", [""])[0]) == sub]

    def fns(self):
        return [e["fn"] for e in self.log() if e["cmd"] == "pct" and e.get("sub") == "exec"]


@pytest.fixture
def ent(tmp_path):
    return lambda **est: Entorno(tmp_path, **est)


def test_shellcheck_limpio():
    if not SHELLCHECK:
        pytest.skip("sin shellcheck")
    r = subprocess.run([SHELLCHECK, "-x", str(SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _cuerpo(nombre):
    m = re.search(r"^" + nombre + r"\(\) \{[^\n]*\n(.*?)^\}", SCRIPT.read_text(), re.S | re.M)
    assert m, nombre
    return m.group(1)


def test_nunca_hay_funnel_en_el_guion():
    texto = SCRIPT.read_text()
    assert "tailscale funnel" not in texto
    assert "funnel" not in "\n".join(l for l in texto.splitlines() if l.startswith("ct_"))


def test_ayuda_no_toca_nada(ent):
    e = ent()
    r = e.ejecutar("--ayuda", firmante=False, si=False)
    assert r.returncode == 0
    assert "--ct-existente" in r.stdout and e.log() == []


def test_id_ocupado_por_ct_se_niega(ent):
    e = ent(cts={"140": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.140/22", "unpriv": True}})
    r = e.ejecutar()
    assert r.returncode != 0 and "ya está ocupado" in r.stderr
    assert e.pct(sub="create") == []


def test_id_ocupado_por_vm_se_niega(ent):
    e = ent(vms={"140": "qemu"})
    r = e.ejecutar()
    assert r.returncode != 0 and "ya está ocupado" in r.stderr
    assert e.pct(sub="create") == []


def test_ip_fija_en_uso_se_niega(ent):
    e = ent(ping_ok=["10.20.30.160"])
    r = e.ejecutar("--ip", "10.20.30.160/22", "--gw", "10.20.30.1")
    assert r.returncode != 0 and "ya responde" in r.stderr
    assert e.pct(sub="create") == []


def test_ip_fija_exige_gateway(ent):
    r = ent().ejecutar("--ip", "10.20.30.160/22")
    assert r.returncode != 0 and "exige --gw" in r.stderr


def test_huella_no_confirmada_para_sin_tocar_nada(ent):
    e = ent()
    r = e.ejecutar(si=False, entrada="no\n")
    assert r.returncode != 0 and "no se ha tocado nada" in r.stderr
    assert [x for x in e.log() if x["cmd"] in ("pct", "pvesh", "pveam")] == []


def test_huella_se_muestra_antes_de_pedir_confirmacion(ent):
    e = ent()
    r = e.ejecutar(si=False, entrada="si\n", firmante=True)
    assert r.returncode == 0, r.stderr
    # La huella sale antes de la frase de confirmación (read -p solo pinta el prompt en una terminal).
    assert HUELLA in r.stdout and r.stdout.index(HUELLA) < r.stdout.index("Tiene que ser la del README")


def test_firma_mala_para_antes_de_instalar(ent):
    e = ent(firma_ok=False)
    r = e.ejecutar()
    assert r.returncode != 0 and "no está firmada" in r.stderr
    assert "ct_instalar" not in e.fns()
    assert "ct_verificar" in e.fns()


def test_sops_con_version_y_sha256_fijados(ent):
    e = ent()
    e.ejecutar()
    sops = [x for x in e.log() if x.get("fn") == "ct_sops"]
    assert sops and sops[0]["args"] == ["3.13.3", SOPS_SHA]


def test_tailscale_con_repo_firmado_y_userspace(ent):
    e = ent()
    e.ejecutar()
    assert "ct_tailscale" in e.fns()


# ── 0.5.7: Tailscale con TUN, para que el canal de agentes pueda escuchar en la IP de la tailnet ──
def test_ct_nuevo_con_dev_net_tun_desde_proxmox_8_1(ent):
    e = ent()
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    crea = e.pct(sub="create")[0]["argv"]
    assert crea[crea.index("--dev0") + 1] == "/dev/net/tun"
    assert "con /dev/net/tun" in r.stdout
    assert "modo userspace" not in r.stdout, "con TUN no hay aviso"


@pytest.mark.parametrize("version", ["pve-manager/8.0.4/d258a813cfa6b390 (running kernel: 6.2.16-3-pve)",
                                     "pve-manager/7.4.17/513c62be (running kernel: 5.15.143-1-pve)", ""])
def test_proxmox_sin_dispositivos_para_ct_crea_sin_tun_y_avisa(ent, version):
    e = ent(pve=version)
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    crea = e.pct(sub="create")[0]["argv"]
    assert "--dev0" not in crea
    assert "sin /dev/net/tun" in r.stdout and "8.1" in r.stdout
    aviso = [l for l in r.stdout.splitlines() if "modo userspace" in l]
    assert len(aviso) == 2, "el aviso sale al aprobar Tailscale y otra vez al final"
    assert "canal de agentes" in aviso[0] and "BOVEDA_AGENTES_ESCUCHA" in aviso[0]
    assert "hace falta 8.1" in r.stdout.split(aviso[0], 1)[1], "y dice por qué no se arregla en este nodo"


@pytest.mark.parametrize("version", ["pve-manager/8.1.3/b46aac3b42da5d15 (running kernel: 6.5.11-4-pve)",
                                     "pve-manager/9.0.6/49c767b70aeb6648 (running kernel: 6.14.8-2-pve)"])
def test_proxmox_8_1_o_posterior_pasa_el_dispositivo(ent, version):
    e = ent(pve=version)
    assert e.ejecutar().returncode == 0
    crea = e.pct(sub="create")[0]["argv"]
    assert crea[crea.index("--dev0") + 1] == "/dev/net/tun"


def test_nodo_sin_dev_net_tun_no_se_lo_pasa_al_ct(ent):
    """Con un dispositivo que no existe en el nodo, `pct start` fallaría y el arranque se pararía."""
    e = ent(nodo_sin_tun=True)
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert "--dev0" not in e.pct(sub="create")[0]["argv"]
    assert "este nodo no tiene /dev/net/tun" in r.stdout and "modo userspace" in r.stdout


def test_ct_existente_sin_tun_no_se_toca_y_avisa_con_la_orden(ent):
    e = ent()
    r = e.ejecutar("--ct-existente", "101", "--ctid", "101")
    assert r.returncode == 0, r.stderr
    assert not [x for x in e.log() if x["cmd"] == "pct" and x.get("argv", [""])[0] in ("set", "create")], \
        "un CT existente no cambia de configuración"
    assert "modo userspace en el CT 101" in r.stdout
    assert "pct set 101 --dev0 /dev/net/tun" in r.stdout and "Tailscale con TUN" in r.stdout


def test_ct_existente_con_tun_pero_tailscale_en_userspace_dice_como_pasarlo(ent):
    cts = {"101": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.101/22", "unpriv": True,
                   "dev0": "/dev/net/tun", "ts_tun": False}}
    e = ent(cts=cts)
    r = e.ejecutar("--ct-existente", "101", "--ctid", "101")
    assert r.returncode == 0, r.stderr
    assert "El CT ya tiene /dev/net/tun" in r.stdout and "pct set" not in r.stdout


def test_tailscale_up_sin_tomar_el_dns_del_ct():
    """Con TUN, Tailscale se quedaría el /etc/resolv.conf que pone Proxmox: el primer `up` lo deja como estaba."""
    assert 'tailscale up --hostname="$1" --accept-dns=false' in _cuerpo("ct_ts_arrancar")


def test_tailscale_se_instala_con_el_modo_que_permite_el_ct():
    cuerpo = _cuerpo("ct_tailscale")
    assert "ct_ts_modo" in cuerpo and "userspace" not in cuerpo, "el modo lo decide ct_ts_modo, no se fuerza"


def test_exclusiones_de_copia_se_conservan_todas(ent):
    e = ent()
    antes = list(e.estado()["copias"]["backup-nodo1"])
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    tras = e.estado()["copias"]
    assert PIMIENTA in tras["backup-nodo1"] and SSH_NODOS in tras["backup-nodo1"]
    assert set(antes) <= set(tras["backup-nodo1"])
    assert len(tras["backup-nodo1"]) == 36
    sets = [x for x in e.log() if x["cmd"] == "pvesh" and x["argv"][:1] == ["set"]]
    assert {"backup-nodo1", "backup-sin"} == {x["argv"][1].rsplit("/", 1)[-1] for x in sets}
    nodo1 = next(x for x in sets if x["argv"][1].endswith("backup-nodo1"))
    assert set(antes) <= set(nodo1["argv"]) and PIMIENTA in nodo1["argv"] and SSH_NODOS in nodo1["argv"]


def test_si_pvesh_pierde_exclusiones_se_niega(ent):
    e = ent(pvesh_pierde=True)
    r = e.ejecutar()
    assert r.returncode != 0 and "exclusiones perdidas" in r.stderr
    assert not [x for x in e.log() if x["cmd"] == "python3" and any(a.endswith("instalar_nodo.py") for a in x["argv"])]


def test_verificacion_dentro_del_ct_con_git_desarmado():
    cuerpo = _cuerpo("ct_verificar")
    assert "GIT_CONFIG_GLOBAL=/dev/null" in cuerpo and "GIT_CONFIG_NOSYSTEM=1" in cuerpo
    assert "gpg.format=ssh" in cuerpo and "gpg.ssh.allowedSignersFile=" in cuerpo
    assert "core.hooksPath=/dev/null" in cuerpo
    assert "gpg.program=/bin/false" in cuerpo


def test_exclusiones_ya_puestas_no_se_tocan(ent):
    e = ent(copias={"backup-nodo1": [PIMIENTA, SSH_NODOS]})
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert [x for x in e.log() if x["cmd"] == "pvesh" and x["argv"][:1] == ["set"]] == []


def test_funnel_activo_antes_se_niega_sin_servir(ent):
    e = ent(serve={"AllowFunnel": {"boveda.tail1234.ts.net:443": True}, "Web": {}})
    r = e.ejecutar()
    assert r.returncode != 0 and "funnel" in r.stderr
    assert "ct_serve" not in e.fns()


def test_funnel_que_aparece_tras_servir_se_niega(ent):
    e = ent(serve_tras={"AllowFunnel": {"boveda.tail1234.ts.net:443": True},
                        "Web": {"x:443": {"Handlers": {"/": {"Proxy": PROXY}}}}})
    r = e.ejecutar()
    assert r.returncode != 0 and "funnel" in r.stderr
    assert "ct_arrancar" not in e.fns()


def test_ningun_paso_pide_el_modo_publico(ent):
    e = ent()
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert "ct_serve" in e.fns()
    assert "funnel" not in json.dumps(e.log())


def test_codigo_solo_en_la_salida_final_y_no_en_el_diario(ent):
    e = ent()
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert (r.stdout + r.stderr).count(CODIGO) == 1
    assert CODIGO.split("-")[0] in r.stdout
    assert CODIGO not in (e.dir / "log.jsonl").read_text()
    assert any("Código de un solo uso" in l and l.endswith(CODIGO) for l in r.stdout.splitlines())


def test_url_y_codigo_al_final(ent):
    r = ent().ejecutar()
    assert r.returncode == 0, r.stderr
    assert "https://boveda.tail1234.ts.net/instalar/" in r.stdout


def test_ct_existente_no_crea(ent):
    e = ent(cts={"101": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.101/22", "unpriv": True},
                 "140": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.140/22", "unpriv": True}})
    r = e.ejecutar("--ct-existente", "140")
    assert r.returncode == 0, r.stderr
    assert e.pct(sub="create") == [] and "no se crea" in r.stdout


def test_ct_existente_privilegiado_se_niega(ent):
    e = ent(cts={"140": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.140/22", "unpriv": False}})
    r = e.ejecutar("--ct-existente", "140")
    assert r.returncode != 0 and "no es no privilegiado" in r.stderr


def test_ct_existente_y_ctid_distintos_se_niegan(ent):
    r = ent().ejecutar("--ctid", "150", "--ct-existente", "140")
    assert r.returncode != 0 and "distintos" in r.stderr


def test_creacion_con_plantilla_y_ajustes(ent):
    e = ent(plantillas=[], cts={"101": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.101/22", "unpriv": True}})
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    crea = e.pct(sub="create")[0]["argv"]
    assert "local:vztmpl/debian-13-standard_13.2-1_amd64.tar.zst" in crea
    assert "--unprivileged" in crea and crea[crea.index("--unprivileged") + 1] == "1"
    assert crea[crea.index("--features") + 1] == "nesting=1"
    assert any(p == "--features" for p in crea)
    assert "ip=dhcp" in crea[crea.index("--net0") + 1]
    assert any(x["cmd"] == "pveam" and x["argv"][:1] == ["download"] for x in e.log())


def test_plantilla_presente_no_se_descarga(ent):
    e = ent()
    e.ejecutar()
    assert not [x for x in e.log() if x["cmd"] == "pveam" and x["argv"][:1] == ["download"]]


def test_segunda_ejecucion_no_repite_nada(ent):
    e = ent()
    r1 = e.ejecutar()
    assert r1.returncode == 0, r1.stderr
    e.borrar_log()
    r2 = e.ejecutar("--ct-existente", "140")
    assert r2.returncode == 0, r2.stderr
    # ct_actualizar (un fetch de etiquetas) se repite a propósito; todo lo demás se comprueba antes.
    repetidos = {"ct_sops", "ct_tailscale", "ct_clonar", "ct_instalar", "ct_claves", "ct_ts_arrancar", "ct_serve"}
    assert repetidos.isdisjoint(set(e.fns())), e.fns()
    assert e.pct(sub="create") == [] and e.pct(sub="start") == []
    assert not [x for x in e.log() if x["cmd"] == "pvesh" and x["argv"][:1] == ["set"]]
    assert not [x for x in e.log() if x["cmd"] == "pveam" and x["argv"][:1] == ["download"]]


def test_instalar_nodo_recibe_el_contrato(ent):
    e = ent()
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    llamada = [x for x in e.log() if x["cmd"] == "python3" and any(a.endswith("instalar_nodo.py") for a in x["argv"])]
    assert len(llamada) == 1
    argv = llamada[0]["argv"]
    assert argv[0] == "-I"
    assert argv[argv.index("--ip-boveda") + 1] == "10.20.30.150"
    # 0.5 (D1, D2): todos los CT y VM del nodo menos la bóveda; /opt, /srv y dos subdirectorios concretos de /etc.
    assert argv[argv.index("--ct") + 1] == "todos" and argv[argv.index("--excluir") + 1] == "140"
    assert argv[argv.index("--raices") + 1] == "/opt,/srv,/etc/postfix,/etc/ssl/private"
    assert argv[argv.index("--nodo") + 1] == "nodo-prueba"
    assert argv[argv.index("--raices-nodo") + 1] == "", "las raíces del nodo van vacías por defecto"
    assert "--clave-pub" in argv and "--firmante-pub" not in argv, "sin --firmante-nodos no se pasa firmante"
    assert argv[argv.index("--raiz") + 1] == str(e.raiz_nodo)


def test_volver_a_pegarlo_no_amplia_los_limites_del_nodo(ent):
    """0.9.10: el instalador amplía los límites y nunca los estrecha. Poner el receptor al día reponía /srv y pasaba una
    lista de dos CT a «todos»."""
    e = ent()
    limites = e.raiz_nodo / "etc/boveda/orden-forzada-limites.json"
    limites.parent.mkdir(parents=True, exist_ok=True)
    limites.write_text('{"version": 1, "cts": ["138", "150"], "raices": ["/opt", "/root/n8n-docker"]}')
    for extra, espera, cts in (((), "/opt,/root/n8n-docker", "138,150"),
                               (("--ct-existente", "140", "--raices", "/opt,/data", "--cts-nodo", "138"), "/opt,/data",
                                "138")):
        r = e.ejecutar(*extra)
        assert r.returncode == 0, r.stderr
        argv = [x for x in e.log() if x["cmd"] == "python3"
                and any(a.endswith("instalar_nodo.py") for a in x["argv"])][-1]["argv"]
        assert argv[argv.index("--raices") + 1] == espera and argv[argv.index("--ct") + 1] == cts
    limites.write_text('{"version": 1, "cts": "todos", "raices": ["/opt"]}')
    assert e.ejecutar("--ct-existente", "140").returncode == 0
    argv = [x for x in e.log() if x["cmd"] == "python3"
            and any(a.endswith("instalar_nodo.py") for a in x["argv"])][-1]["argv"]
    assert argv[argv.index("--ct") + 1] == "todos" and argv[argv.index("--raices") + 1] == "/opt"
    limites.write_text("{")
    r = e.ejecutar("--ct-existente", "140")
    assert r.returncode != 0 and "no se pudieron leer los límites" in r.stderr


def test_firmante_nodos_se_pasa_al_instalador(ent, tmp_path):
    firma = tmp_path / "firma.pub"
    firma.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFIRMAPRUEBAXXXXXXXXXXXXXXXXXXX boveda-firma\n")
    e = ent()
    r = e.ejecutar("--firmante-nodos", str(firma))
    assert r.returncode == 0, r.stderr
    llamada = [x for x in e.log() if x["cmd"] == "python3" and any(a.endswith("instalar_nodo.py") for a in x["argv"])]
    assert llamada[0]["argv"][llamada[0]["argv"].index("--firmante-pub") + 1] == str(firma)


def test_cts_del_nodo_excluyen_la_boveda(ent):
    e = ent(cts={"101": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.101/22", "unpriv": True},
                 "140": {"tipo": "lxc", "estado": "stopped", "ip": "10.20.30.140/22", "unpriv": True}})
    e.ejecutar("--ct-existente", "140")
    argv = [x for x in e.log() if x["cmd"] == "python3" and any(a.endswith("instalar_nodo.py") for a in x["argv"])][0]["argv"]
    assert argv[argv.index("--ct") + 1] == "todos" and argv[argv.index("--excluir") + 1] == "140"


def test_cts_nodo_con_la_boveda_se_niega(ent):
    r = ent().ejecutar("--cts-nodo", "101,140")
    assert r.returncode != 0 and "no puede incluir la bóveda" in r.stderr


def test_bundle_se_empuja_al_ct_y_no_se_mezcla_con_fuente(ent, tmp_path):
    bundle = tmp_path / "boveda.bundle"
    e = ent()
    subprocess.run(["git", "-C", str(e.src), "bundle", "create", str(bundle), "--all"], check=True,
                   capture_output=True)
    r = e.ejecutar("--bundle", str(bundle))
    assert r.returncode == 0, r.stderr
    push = [x for x in e.log() if x["cmd"] == "pct" and x.get("argv", [""])[0] == "push"]
    assert any(str(bundle) in x["argv"] for x in push)
    r2 = e.ejecutar("--bundle", str(bundle), "--fuente", "https://example.invalid/x.git")
    assert r2.returncode != 0 and "no van juntos" in r2.stderr


def test_sin_root_se_niega(ent):
    r = ent(uid=1000).ejecutar()
    assert r.returncode != 0 and "como root" in r.stderr


def test_sin_firmante_se_niega(ent):
    r = ent().ejecutar(firmante=False)
    assert r.returncode != 0 and "falta --firmante" in r.stderr


def test_tailscale_aprobacion_con_enlace_y_tiempo_limite(ent):
    e = ent(ts_aprobar_tras=None)
    r = e.ejecutar()
    assert r.returncode != 0 and "no se aprobó en 10 minutos" in r.stderr
    assert "https://login.tailscale.com/a/abc123" in r.stdout
    assert "ct_ts_parar" in e.fns()
    assert "ct_serve" not in e.fns()


def test_tailscale_aprobado_con_enlace_una_vez(ent):
    e = ent()
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("https://login.tailscale.com/a/abc123") == 1


def test_fallo_dice_el_paso_y_como_retomar(ent):
    r = ent(firma_ok=False).ejecutar()
    assert r.returncode != 0
    assert "se detuvo en el paso" in r.stderr and "código: etiqueta" in r.stderr
    assert "--ct-existente 140" in r.stderr


@pytest.mark.parametrize("opcion,valor", [
    ("--hostname", "boveda;id"),
    ("--hostname", "boveda$(id)"),
    ("--hostname", "bo\nid"),
    ("--hostname", "`id`"),
    ("--etiqueta", "v0.3.0;id"),
    ("--etiqueta", "v0.3.0 && id"),
    ("--fuente", "https://x.invalid/r.git;id"),
    ("--fuente", "https://x.invalid/$(id)"),
    ("--raices", "/opt;/etc"),
    ("--raices", "/opt/../etc"),
    ("--ctid", "140;1"),
    ("--ctid", "140\n"),
    ("--puente", "vmbr0 x"),
    ("--firmante", "/tmp/x;id"),
])
def test_opciones_con_inyeccion_se_rechazan(ent, opcion, valor):
    e = ent()
    r = e.ejecutar(opcion, valor)
    assert r.returncode != 0 and "arranque-proxmox:" in r.stderr
    assert e.log() == []


def test_valores_cerrados_aceptan_lo_normal(ent):
    e = ent()
    r = e.ejecutar("--ctid", "150", "--hostname", "boveda-1", "--etiqueta", ETIQUETA_PAQUETE, "--memoria", "1024")
    assert r.returncode == 0, r.stderr


def test_ni_el_codigo_ni_la_huella_van_en_argv_del_diario(ent):
    e = ent()
    e.ejecutar()
    texto = (e.dir / "log.jsonl").read_text()
    assert CODIGO not in texto
    assert '"ct_codigo"' in texto


def test_pvesh_que_pierde_una_exclusion_previa_aunque_ponga_las_nuevas_se_niega(ent):
    # Conserva las nuevas pero pierde una previa: la comprobación posterior lo tiene que ver.
    e = ent(copias={"backup-nodo1": ["/ruta/vieja/0"]}, pvesh_pierde_previas=True)
    r = e.ejecutar()
    assert r.returncode != 0 and "exclusiones perdidas" in r.stderr


# ── 030-nodo2 · N1: la IP de `from=` la mide el NODO, no el CT; N9: DNS y código se validan antes de imprimirse ──

def _instalador(e):
    """La llamada a instalar_nodo.py (doble o real), o None si el guion no llegó a ella."""
    llamadas = [x for x in e.log() if x["cmd"] == "python3" and any(a.endswith("instalar_nodo.py") for a in x["argv"])]
    return llamadas[0] if llamadas else None


def test_ip_fija_que_la_configuracion_del_ct_no_confirma_se_niega(ent):
    # El CT dice la IP pedida, pero lo que mira el nodo (`pct config`) tiene otra: no se continúa ni se llama al instalador.
    e = ent(cts={"140": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.140/22", "unpriv": True,
                         "net0": "10.20.30.141/22"}})
    r = e.ejecutar("--ct-existente", "140", "--ip", "10.20.30.140/22", "--gw", "10.20.30.1")
    assert r.returncode != 0 and "no veo desde el nodo" in r.stderr, r.stderr
    assert _instalador(e) is None


def test_ip_fija_confirmada_por_la_configuracion_va_a_from(ent):
    e = ent()
    r = e.ejecutar("--ip", "10.20.30.140/22", "--gw", "10.20.30.1")
    assert r.returncode == 0, r.stderr
    argv = _instalador(e)["argv"]
    assert argv[argv.index("--ip-boveda") + 1] == "10.20.30.140"


def test_dhcp_la_ip_que_va_a_from_es_la_que_ve_el_nodo(ent):
    e = ent(ip_dhcp="10.20.30.150/22")
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    argv = _instalador(e)["argv"]
    assert argv[argv.index("--ip-boveda") + 1] == "10.20.30.150"


def test_dhcp_si_el_nodo_ve_otra_ip_que_el_ct_se_niega(ent):
    e = ent(cts={"140": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.140/22", "unpriv": True,
                         "ip_nodo": "10.20.30.99/22"}})
    r = e.ejecutar("--ct-existente", "140")
    assert r.returncode != 0 and "el CT dice 10.20.30.140 y el nodo ve 10.20.30.99" in r.stderr, r.stderr
    assert _instalador(e) is None


def test_ip_que_devuelve_el_ct_con_comillas_o_saltos_se_niega_antes_del_instalador(ent):
    # Lo que dice el CT no entra en `from=`: si tiene más forma que IPv4/NN, se corta antes de nada del nodo.
    e = ent(cts={"140": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.140/22", "unpriv": True,
                         "ip_ct_dice": '10.20.30.140/22"\ncommand="x"'}})
    r = e.ejecutar("--ct-existente", "140")
    assert r.returncode != 0 and "no es IPv4/NN" in r.stderr, r.stderr
    assert _instalador(e) is None
    assert not [x for x in e.log() if x["cmd"] == "pvesh" and x["argv"][:1] == ["set"]]


def test_dns_con_secuencias_de_escape_no_se_imprime(ent):
    e = ent(dns="boveda.tail1234.ts.net\x1b[2J\x1b[31m")
    r = e.ejecutar()
    assert r.returncode != 0 and "no tiene forma de nombre" in r.stderr, r.stderr
    assert "\x1b" not in r.stdout + r.stderr


def test_codigo_con_escapes_o_con_caracteres_fuera_del_alfabeto_no_se_imprime(ent):
    e = ent(codigo="AB\x1b[31mCD-EFGH-JKLM-NPQR")
    r = e.ejecutar()
    assert r.returncode != 0 and "formato esperado" in r.stderr, r.stderr
    assert "\x1b" not in r.stdout


def test_codigo_fuera_del_alfabeto_no_se_imprime(ent):
    e = ent(codigo="ABCD-EFGH-JKLM-NPQ0")          # el 0 no está en el alfabeto del código
    r = e.ejecutar()
    assert r.returncode != 0 and "formato esperado" in r.stderr, r.stderr
    assert "ABCD-EFGH-JKLM-NPQ0" not in r.stdout


def test_codigo_con_el_formato_de_ayudante_protocolo_se_imprime(ent):
    e = ent(codigo="ABCD-EFGH-JKLM-NPQR")
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert "Código de un solo uso (caduca en 30 minutos): ABCD-EFGH-JKLM-NPQR" in r.stdout


# ── --solo-nodo (0.4.1): la bóveda ya está instalada dentro del CT (ruta B); el guion solo prepara el nodo ──────────
CT_BOVEDA = {"101": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.101/22", "unpriv": True},
             "102": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.102/22", "unpriv": True},
             "140": {"tipo": "lxc", "estado": "running", "ip": "10.20.30.140/22", "unpriv": True}}
TOCAN_EL_CT = {"ct_paquetes", "ct_postfix", "ct_sops", "ct_tailscale", "ct_preparar", "ct_clonar", "ct_actualizar",
               "ct_verificar", "ct_instalar", "ct_limpiar", "ct_claves", "ct_ts_arrancar", "ct_ts_parar", "ct_serve",
               "ct_url", "ct_arrancar", "ct_codigo"}


def _llamada_instalar_nodo(e):
    return [x for x in e.log() if x["cmd"] == "python3" and any(a.endswith("instalar_nodo.py") for a in x["argv"])]


def test_solo_nodo_exige_ct_existente(ent):
    e = ent(cts=CT_BOVEDA)
    r = e.ejecutar("--solo-nodo")
    assert r.returncode != 0 and "--solo-nodo va con --ct-existente" in r.stderr
    assert e.pct() == [] and _llamada_instalar_nodo(e) == []


def test_solo_nodo_no_toca_el_ct_y_prepara_el_nodo(ent):
    e = ent(cts=CT_BOVEDA, rutas=["/var/lib/boveda/.ssh/id_ed25519_nodos.pub", VERIFICADO], etiqueta=ETIQUETA_PAQUETE)
    r = e.ejecutar("--solo-nodo", "--ct-existente", "140")
    assert r.returncode == 0, r.stderr
    assert TOCAN_EL_CT.isdisjoint(e.fns()), e.fns()
    assert e.pct(sub="create") == [] and e.pct(sub="push") == []
    assert not [x for x in e.log() if x["cmd"] == "tailscale"]
    argv = _llamada_instalar_nodo(e)[0]["argv"]
    assert argv[argv.index("--ct") + 1] == "todos" and argv[argv.index("--excluir") + 1] == "140"
    assert argv[argv.index("--ip-boveda") + 1] == "10.20.30.140"
    assert any(x["cmd"] == "pvesh" and x["argv"][:1] == ["set"] for x in e.log()), "las exclusiones de copia sí"
    assert "Listo: el nodo nodo-prueba acepta a la bóveda del CT 140" in r.stdout
    assert CODIGO not in r.stdout and "Aviso" not in r.stdout


def test_solo_nodo_sin_clave_de_nodos_no_toca_el_nodo(ent):
    e = ent(cts=CT_BOVEDA)
    r = e.ejecutar("--solo-nodo", "--ct-existente", "140")
    assert r.returncode != 0 and "no tiene la clave de nodos" in r.stderr and "ruta B" in r.stderr
    assert _llamada_instalar_nodo(e) == []
    assert not [x for x in e.log() if x["cmd"] == "pvesh" and x["argv"][:1] == ["set"]]


def test_solo_nodo_avisa_si_el_ct_tiene_otra_version(ent):
    e = ent(cts=CT_BOVEDA, rutas=["/var/lib/boveda/.ssh/id_ed25519_nodos.pub", VERIFICADO], etiqueta="v0.0.1")
    r = e.ejecutar("--solo-nodo", "--ct-existente", "140")
    assert r.returncode == 0, r.stderr
    assert f"Aviso: el CT 140 no tiene instalada {ETIQUETA_PAQUETE}" in r.stdout


# ── 0.4.7: la clave pública de firma se lee sola del CT (sin el `pct exec … cat` a mano) ──────────────────────────────
FIRMA_CT = "/var/lib/boveda/firma-nodos.pub"


def test_solo_nodo_lee_del_ct_la_clave_de_firma(ent):
    e = ent(cts=CT_BOVEDA, rutas=["/var/lib/boveda/.ssh/id_ed25519_nodos.pub", FIRMA_CT, VERIFICADO],
            etiqueta=ETIQUETA_PAQUETE)
    r = e.ejecutar("--solo-nodo", "--ct-existente", "140")
    assert r.returncode == 0, r.stderr
    argv = _llamada_instalar_nodo(e)[0]["argv"]
    assert "--firmante-pub" in argv, "la clave de firma del CT llega al instalador del nodo"
    assert "leída del CT 140" in r.stdout and "Solo acepta configuraciones firmadas" in r.stdout


def test_firmante_nodos_dado_manda_sobre_el_del_ct(ent, tmp_path):
    firma = tmp_path / "firma.pub"
    firma.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFIRMAPRUEBAXXXXXXXXXXXXXXXXXXX boveda-firma\n")
    e = ent(cts=CT_BOVEDA, rutas=["/var/lib/boveda/.ssh/id_ed25519_nodos.pub", FIRMA_CT, VERIFICADO],
            etiqueta=ETIQUETA_PAQUETE)
    r = e.ejecutar("--solo-nodo", "--ct-existente", "140", "--firmante-nodos", str(firma))
    assert r.returncode == 0, r.stderr
    argv = _llamada_instalar_nodo(e)[0]["argv"]
    assert argv[argv.index("--firmante-pub") + 1] == str(firma) and "leída del CT" not in r.stdout


def test_solo_nodo_sin_clave_de_firma_en_el_ct_dice_que_falta_preparar(ent):
    e = ent(cts=CT_BOVEDA, rutas=["/var/lib/boveda/.ssh/id_ed25519_nodos.pub", VERIFICADO], etiqueta=ETIQUETA_PAQUETE)
    r = e.ejecutar("--solo-nodo", "--ct-existente", "140")
    assert r.returncode == 0, r.stderr
    assert "--firmante-pub" not in _llamada_instalar_nodo(e)[0]["argv"] and "«Preparar»" in r.stdout



# ── 0.4.9: el nodo se ofrece a la bóveda para conectarlo en la web con un botón ───────────────────────────────────────
CLAVE_SERVIDOR = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl root@nodo"


def _con_clave_de_servidor(e):
    (e.raiz_nodo / "etc/ssh").mkdir(parents=True, exist_ok=True)
    (e.raiz_nodo / "etc/ssh/ssh_host_ed25519_key.pub").write_text(CLAVE_SERVIDOR + "\n")


def test_solo_nodo_deja_su_oferta_en_el_ct(ent):
    e = ent(cts=CT_BOVEDA, rutas=["/var/lib/boveda/.ssh/id_ed25519_nodos.pub", VERIFICADO], etiqueta=ETIQUETA_PAQUETE,
            ip_ruta="10.20.30.5")
    _con_clave_de_servidor(e)
    r = e.ejecutar("--solo-nodo", "--ct-existente", "140")
    assert r.returncode == 0, r.stderr
    oferta = [x for x in e.log() if x.get("fn") == "ct_oferta"]
    assert len(oferta) == 1 and oferta[0]["ct"] == "140"
    assert oferta[0]["args"] == ["nodo-prueba", "10.20.30.5", "ssh-ed25519", CLAVE_SERVIDOR.split()[1]]
    assert "«Nodos» → «Conectar nodo-prueba» (10.20.30.5)" in r.stdout


@pytest.mark.parametrize("ip_ruta,clave", [(None, True), ("10.20.30.5", False), ("no-es-ip", True)])
def test_sin_ip_o_sin_clave_no_hay_oferta_pero_el_nodo_queda_listo(ent, ip_ruta, clave):
    e = ent(cts=CT_BOVEDA, rutas=["/var/lib/boveda/.ssh/id_ed25519_nodos.pub", VERIFICADO], etiqueta=ETIQUETA_PAQUETE,
            ip_ruta=ip_ruta)
    if clave:
        _con_clave_de_servidor(e)
    r = e.ejecutar("--solo-nodo", "--ct-existente", "140")
    assert r.returncode == 0, r.stderr
    assert not [x for x in e.log() if x.get("fn") == "ct_oferta"]
    assert "conecta el nodo a mano" in r.stdout and "Listo: el nodo" in r.stdout
