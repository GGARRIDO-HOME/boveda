"""Banco de la orden forzada: binarios falsos (pct, docker, systemctl, postmap, runuser/psql) y un
ssh falso que hace lo que `sshd` con `command=`: ejecuta el envoltorio con SSH_ORIGINAL_COMMAND.

POR QUÉ EXISTE (paso 2c): las pruebas no tocan ningún nodo ni ningún CT. Los binarios falsos
registran su argv en un fichero (así se comprueba que ningún valor llega jamás a argv) y el resto
actúa sobre directorios temporales con las rutas reales del envoltorio. `sh`, `cp`, `shred`,
`sha256sum`… son los de verdad: el guion se prueba tal cual.
"""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys

RAIZ = pathlib.Path(__file__).resolve().parent.parent
ENVOLTORIO = RAIZ / "boveda" / "conectores" / "orden_forzada.py"

CABECERA = """#!{py}
import hashlib, json, os, subprocess, sys
LOG = {log!r}
FAKE = {fake!r}


def registrar(nombre, argv):
    with open(LOG, "a") as f:
        f.write(json.dumps([nombre] + list(argv)) + "\\n")


def fake():
    try:
        with open(FAKE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {{}}
"""

PCT = """
registrar("pct", sys.argv[1:])
argv = sys.argv[1:]
if argv[:1] == ["list"]:
    print("VMID       Status     Lock         Name")
    for i, e in sorted(fake().get("pct_list", {"201": "running", "129": "stopped"}).items()):
        print(f"{i:<10} {e:<10}              ct{i}")
    sys.exit(0)
cmd = argv[argv.index("--") + 1:]
entrada = subprocess.DEVNULL if fake().get("vaciar_stdin") else sys.stdin
r = subprocess.run(cmd, stdin=entrada, stdout=subprocess.PIPE)
salida = r.stdout
if fake().get("mentir"):
    salida = b"sha256 " + b"e" * 64 + b"\\n"
if fake().get("mentir_formato"):
    # la forma de la respuesta de `escribir` (HUELLA MODO DUENO), con una huella que no es la del contenido
    salida = b"e" * 64 + b" 600 root:root\\n"
sys.stdout.buffer.write(salida)
sys.exit(r.returncode)
"""

# `qm`: el sobre JSON de `qm guest exec` tal como lo da PVE 9.2 (ensayo de nodo5, 2026-11-26): exitcode, exited,
# out-data, out-truncated, y err-data solo si hubo stderr. `qm_sin_terminar` imita el --timeout (solo el pid).
QM = """
registrar("qm", sys.argv[1:])
argv = sys.argv[1:]
f = fake()
if argv[:1] == ["list"]:
    print("      VMID NAME                 STATUS     MEM(MB)    BOOTDISK(GB) PID")
    for i, e in sorted(f.get("qm_list", {"130": "running"}).items()):
        print(f"{i:>10} vm{i:<19} {e:<10} 2048       32.00        1234")
    sys.exit(0)
if argv[:1] == ["agent"] and argv[2:] == ["ping"]:
    sys.exit(0 if f.get("agente_responde", True) else 2)
assert argv[:2] == ["guest", "exec"], argv
if f.get("qm_falla"):
    sys.stderr.write("QEMU guest agent is not running\\n")
    sys.exit(255)
cmd = argv[argv.index("--") + 1:]
if any(len(x) > f.get("qm_tope_argumento", 1000) for x in cmd):
    # Como el agente real (nodo5, 2026-11-26): 5.000 caracteres en un argumento fallan; 500 pasan.
    sys.stderr.write("QEMU guest agent is not running\\n")
    sys.exit(255)
con_stdin = "--pass-stdin" in argv
r = subprocess.run(cmd, stdin=sys.stdin if con_stdin else subprocess.DEVNULL, stdout=subprocess.PIPE,
                   stderr=subprocess.PIPE)
if f.get("qm_sin_terminar"):
    print(json.dumps({"pid": 4242}))
    sys.exit(0)
if f.get("qm_basura"):
    print("no soy json")
    sys.exit(0)
sobre = {"exitcode": r.returncode, "exited": 1, "out-data": r.stdout.decode("utf-8", "replace"),
         "out-truncated": 1 if f.get("qm_cortada") else 0}
if r.stderr:
    sobre["err-data"] = r.stderr.decode("utf-8", "replace")
    sobre["err-truncated"] = 0
print(json.dumps(sobre, indent=3))
sys.exit(0)
"""

DOCKER = """
registrar("docker", sys.argv[1:])
a = sys.argv[1:]
if a[:1] == ["exec"]:
    j = 1
    while a[j].startswith("-"):
        j += 1
    cmd = a[j + 1:]
    r = subprocess.run(cmd, stdin=sys.stdin)
    sys.exit(r.returncode)
if a[:1] == ["compose"]:
    if "ps" in a:
        print("abc123")
    sys.exit(0)
if a[:1] == ["inspect"]:
    print(fake().get("labels", ""))
    sys.exit(0)
sys.exit(1)
"""

SYSTEMCTL = """
registrar("systemctl", sys.argv[1:])
a = sys.argv[1:]
if "is-active" in a:
    print(fake().get("activo", "active"))
    sys.exit(0)
if "--failed" in a:
    for u in fake().get("fallidas", []):
        print(u + " loaded failed failed Desc")
    sys.exit(0)
sys.exit(1 if fake().get("fallar_systemctl") else 0)
"""

POSTMAP = """
registrar("postmap", sys.argv[1:])
sys.exit(1 if fake().get("fallar_postmap") else 0)
"""

RUNUSER = """
registrar("runuser", sys.argv[1:])
argv = sys.argv[1:]
cmd = argv[argv.index("--") + 1:]
sql = cmd[cmd.index("-c") + 1]
import re
if sql.startswith("SELECT count(*)"):
    print(fake().get("pg_estado", "1|5"))
    sys.exit(0)
m = re.search(r"pg_read_file\\('([^']+)'\\)", sql)
if not m:
    sys.exit(1)
try:
    with open(m.group(1), "rb") as f:
        valor = f.read()
except OSError:
    sys.stderr.write("ERROR: no se pudo leer el fichero\\n")
    sys.exit(1)
if fake().get("filas", 1) == 0:
    sys.exit(0)
print(hashlib.sha256(valor).hexdigest())
if "-q" not in cmd:
    print("UPDATE 1")          # psql sin -q imprime la etiqueta tras las filas de RETURNING
sys.exit(0)
"""

SSH = """
registrar("ssh", sys.argv[1:])
orden = sys.argv[-1]
modo = {modo!r}
if modo == "normal":
    env = {{"SSH_ORIGINAL_COMMAND": orden}}
    r = subprocess.run([sys.executable, {envoltorio!r}, {cfg!r}], stdin=sys.stdin, stdout=sys.stdout.buffer,
                       stderr=sys.stderr, env=env)
    sys.exit(r.returncode)
if modo == "enorme":
    sys.stdout.buffer.write(b"x" * (2 << 20))
    sys.exit(0)
if modo == "huella_mala":
    sys.stdout.buffer.write(b"sha256 zz\\n")
    sys.exit(0)
if modo == "huella_ajena":
    sys.stdout.buffer.write(b"sha256 " + b"a" * 64 + b"\\n")
    sys.exit(0)
if modo == "estado_sucio":
    sys.stdout.buffer.write(b"active; rm -rf /\\n")
    sys.exit(0)
if modo == "lista_sucia":
    sys.stdout.buffer.write(b"bien.service\\nmal name!\\n")
    sys.exit(0)
if modo == "rc99":
    sys.exit(99)
if modo == "rc255":
    sys.exit(255)
sys.exit(1)
"""


_OPS_CON_HUELLA = {"escribir": 6, "escribir_dentro": 7, "postgres_fila": 5}


def _anunciar_huella(linea, entrada):
    """Las pruebas escriben la línea sin la huella del contenido: aquí se añade la del stdin. Las pruebas que
    quieren una huella distinta la ponen ellas (la línea ya trae su huella y no se toca)."""
    partes = linea.split(" ")
    n = _OPS_CON_HUELLA.get(partes[0])
    if n is None or len(partes) != n + 1:
        return linea
    contenido = entrada if entrada is not None else b""
    return linea + " " + hashlib.sha256(contenido).hexdigest()


class Banco:
    """Un directorio temporal con binarios falsos, una configuración y un registro de llamadas."""

    def __init__(self, tmp):
        self.raiz = pathlib.Path(tmp)
        self.bin = self.raiz / "bin"
        self.bin.mkdir()
        self.log = self.raiz / "argv.log"
        self.fake_json = self.raiz / "fake.json"
        self.cfg_path = self.raiz / "orden-forzada.json"
        self.reg_path = self.raiz / "registro.log"
        self.ruta_bin = f"{self.bin}:/usr/bin:/bin"
        for d in ("opt/app", "etc/postfix", "root/secrets", "var/www"):
            (self.raiz / d).mkdir(parents=True)
        # La umask de quien corre las pruebas (0002) dejaría los directorios escribibles por grupo, y la comprobación
        # del nodo (N4) los rechazaría. En un nodo real son de root y 0755.
        for d in [self.raiz, *(self.raiz / x for x in ("opt", "opt/app", "etc", "etc/postfix", "root", "root/secrets",
                                                        "var", "var/www"))]:
            d.chmod(0o755)
        (self.raiz / "opt/app/docker-compose.yml").write_text("services: {}\n")
        # Un /etc/pve de juguete (0.5): el nodo decide por él si un guest es CT o VM.
        self.pve = self.raiz / "pve"
        for sub in ("lxc", "qemu-server"):
            (self.pve / sub).mkdir(parents=True)
        for ct in ("201", "129"):
            (self.pve / "lxc" / f"{ct}.conf").write_text(f"hostname: ct{ct}\narch: amd64\n")
        (self.pve / "qemu-server" / "130.conf").write_text("name: pdm\nagent: enabled=1\n")
        self._binarios()
        self.cfg = self._config_base()
        self.limites = {"version": 1, "nodo": "nodo-prueba", "cts": ["201", "129", "130"],
                        "raices": [str(self.raiz)], "raices_nodo": [str(self.raiz)], "pve": str(self.pve)}
        self.escribir_config()

    # ── rutas dentro del banco ──
    def p(self, rel: str) -> str:
        return str(self.raiz / rel)

    # ── binarios ──
    def _binarios(self):
        cab = CABECERA.format(py=sys.executable, log=str(self.log), fake=str(self.fake_json))
        cuerpos = {"pct": PCT, "qm": QM, "docker": DOCKER, "systemctl": SYSTEMCTL, "postmap": POSTMAP,
                   "runuser": RUNUSER}
        for nombre, cuerpo in cuerpos.items():
            ruta = self.bin / nombre
            ruta.write_text(cab + cuerpo)
            ruta.chmod(0o755)

    def fijar(self, **comportamiento):
        """Cambia lo que hacen los binarios falsos (vaciar_stdin, mentir, labels, filas…)."""
        actual = {}
        if self.fake_json.exists():
            actual = json.loads(self.fake_json.read_text())
        actual.update(comportamiento)
        self.fake_json.write_text(json.dumps(actual))

    def ejecutado(self):
        """Lo que han llamado los binarios falsos: [[nombre, argv…], …]."""
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text().splitlines()]

    # ── configuración ──
    def _config_base(self):
        app = self.p("opt/app/.env")
        return {
            "version": 1,
            "ruta_binarios": self.ruta_bin,
            "registro": str(self.reg_path),
            "nodo_ficheros": {self.p("etc/postfix/sasl_passwd"): "0600",
                              self.p("root/secrets/bot_token"): "0600"},
            "postfix_mapa": self.p("etc/postfix/sasl_passwd"),
            "cts": {
                "201": {
                    "ficheros": {app: "0600", self.p("opt/app/cert.pem"): "0640"},
                    "directorios_compose": [self.p("opt/app")],
                    "unidades": ["app-backend"],
                    "contenedores": {"nextcloud_app": {self.p("var/www/config.php"): "0640"}},
                    "postgres": {"dashboard_v2": {"public.paneles": {"columnas": ["valor"],
                                                                      "condiciones": ["id"]}}},
                },
                "129": {"ficheros": {}},
            },
        }

    def escribir_config(self):
        self.cfg_path.write_text(json.dumps(self.cfg))
        self.cfg_path.chmod(0o644)
        # Los límites del nodo, al lado de la configuración: sin ellos, `leer` y `escribir` sobre el nodo se niegan (N4).
        limites = self.cfg_path.parent / "orden-forzada-limites.json"
        limites.write_text(json.dumps(self.limites))
        limites.chmod(0o644)

    # ── invocar el envoltorio como lo hace sshd ──
    def orden(self, linea, entrada=None, config_ruta=None):
        env = {"SSH_ORIGINAL_COMMAND": linea}
        linea = _anunciar_huella(linea, entrada)
        env["SSH_ORIGINAL_COMMAND"] = linea
        # La configuración la pasa la línea de `command=` (argumento), no el entorno.
        r = subprocess.run([sys.executable, str(ENVOLTORIO), str(config_ruta or self.cfg_path)],
                           input=entrada if entrada is not None else b"",
                           capture_output=True, env=env)
        return r.returncode, r.stdout, r.stderr.decode(errors="replace")

    def ssh_falso(self, modo="normal") -> pathlib.Path:
        """Un `ssh` falso que registra su argv y ejecuta el envoltorio (modo normal) o devuelve basura."""
        ruta = self.bin.parent / f"ssh-{modo}"
        ruta.write_text(CABECERA.format(py=sys.executable, log=str(self.log), fake=str(self.fake_json))
                        + SSH.format(modo=modo, cfg=str(self.cfg_path), envoltorio=str(ENVOLTORIO)))
        ruta.chmod(0o755)
        return ruta

    def limpiar_log(self):
        if self.log.exists():
            self.log.unlink()

    def registro_texto(self) -> str:
        return self.reg_path.read_text() if self.reg_path.exists() else ""

    def copias(self, ruta: str):
        return sorted(pathlib.Path(ruta).parent.glob(pathlib.Path(ruta).name + ".bak-*"))


def borrar_arbol(ruta):
    shutil.rmtree(ruta, ignore_errors=True)
