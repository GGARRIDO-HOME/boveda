"""Un servidor con Kubernetes para las pruebas: el receptor de verdad con un `kubectl` de mentira (kubectl_doble.py), y la
bóveda entrando en él por «Destinos», con su configuración firmada. Solo es falso el ssh: hace lo que sshd con `command=`."""
import base64
import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys

from boveda import destinos as DS
from boveda.conectores import elegir, instalar_nodo
from boveda.conectores import orden_forzada as of

ED = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
NOMBRE = "k3s1"
API, WEB = "/kubernetes/tienda/api-env", "/kubernetes/tienda/web-env"
AHORA = 1_800_000_000
_correr = of.correr_con_tope


def b64(v) -> str:
    return base64.b64encode(v if isinstance(v, bytes) else v.encode()).decode()


def usa(secret, clave=None):
    """El contenedor de un pod que usa el Secret: entero (envFrom) o una clave."""
    return {"envFrom": [{"secretRef": {"name": secret}}]} if clave is None else \
        {"env": [{"name": "X", "valueFrom": {"secretKeyRef": {"name": secret, "key": clave}}}]}


class Cluster:
    def __init__(self, tmp: pathlib.Path, monkeypatch, espacios=("tienda",), programas=None):
        self.etc, self.bin = tmp / "etc-boveda", tmp / "bin"
        self.etc.mkdir(mode=0o755)
        self.bin.mkdir()
        os.chmod(tmp, 0o755)
        shutil.copy(pathlib.Path(__file__).with_name("kubectl_doble.py"), self.bin / "kubectl")
        (self.bin / "kubectl").chmod(0o755)
        self.kc = tmp / "kubeconfig"
        self.kc.write_text(json.dumps({"rv": 1, "reloj": AHORA, "secrets": {}, "cargas": [], "arranca": True, "error": ""}))
        self.limites({"espacios": list(espacios), "kubeconfig": str(self.kc)})
        self.cfg = self.etc / "orden-forzada.json"
        self.configurar(programas or {API: "api", WEB: "web"})
        # Los binarios del sistema los fija el receptor: aquí, delante, el de mentira.
        for m in (of, instalar_nodo.of):         # el instalador importa el receptor como fichero suelto
            monkeypatch.setattr(m, "RUTA_BINARIOS_DEFECTO", f"{self.bin}:/usr/local/bin:/usr/bin:/bin")

    def limites(self, kubernetes):
        self._poner(of.LIMITES_NOMBRE, {"version": 1, "modo": "maquina", "nodo": NOMBRE, "raices": ["/srv"],
                                        **({"kubernetes": kubernetes} if kubernetes else {})})

    def configurar(self, programas, **mas):
        self._poner("orden-forzada.json", {
            "version": 1, "serie": 1, "nodo": NOMBRE, "registro": str(self.etc / "registro.log"),
            "cerrojo": str(self.etc / "boveda.lock"), **mas,
            "maquina": {"ficheros": {r: "0600" for r in programas}, "directorios_compose": [], "unidades": [],
                        "contenedores": {}, "postgres": {}, **({"kubernetes": programas} if programas else {})}})

    def _poner(self, nombre, d):
        (self.etc / nombre).write_text(json.dumps(d))
        (self.etc / nombre).chmod(0o644)

    # ── el clúster ──────────────────────────────────────────────────────────
    @property
    def d(self) -> dict:
        return json.loads(self.kc.read_text())

    @contextlib.contextmanager
    def cambiando(self):
        d = self.d
        yield d
        self.kc.write_text(json.dumps(d))

    def secret(self, ruta, datos, **mas):
        espacio, nombre = ruta.split("/")[2:]
        with self.cambiando() as d:
            d["rv"] += 1
            meta = {"name": nombre, "namespace": espacio, "resourceVersion": str(d["rv"]), "creationTimestamp": "2026-01-01T00:00:00Z",
                    **mas.pop("metadata", {})}
            d["secrets"][f"{espacio}/{nombre}"] = {"kind": "Secret", "type": "Opaque", "metadata": meta,
                                                   "data": {k: b64(v) for k, v in datos.items()}, **mas}

    def carga(self, tipo, nombre, contenedor, replicas=1, espacio="tienda", spec=None):
        import kubectl_doble
        o = {"kind": tipo, "metadata": {"name": nombre, "namespace": espacio, "generation": 1},
             "spec": {"replicas": replicas, "template": {"spec": {"containers": [contenedor]}}, **(spec or {})}}
        with self.cambiando() as d:
            d["cargas"].append(o)
            kubectl_doble.pods_de(d, o, AHORA - 500)

    def valores(self, ruta) -> dict:
        o = self.d["secrets"].get(ruta[len("/kubernetes/"):])
        return None if o is None else {k: base64.b64decode(v) for k, v in o["data"].items()}

    def ordenes(self) -> str:
        f = pathlib.Path(str(self.kc) + ".ordenes")
        return f.read_text() if f.exists() else ""

    # ── el receptor ─────────────────────────────────────────────────────────
    def pedir(self, linea: str, entrada: bytes = b""):
        out, err = io.BytesIO(), io.StringIO()
        rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": linea}, stdin=io.BytesIO(entrada), stdout=out, stderr=err, argv=[str(self.cfg)])
        return rc, out.getvalue(), err.getvalue()

    def conectar(self, tmp: pathlib.Path, monkeypatch, modo="restringido") -> pathlib.Path:
        """La bóveda conoce esta máquina: su estado, con el destino dado de alta, y un ssh que acaba en `pedir`."""
        estado = tmp / "estado"
        estado.mkdir(exist_ok=True)
        DS.guardar(estado, NOMBRE, host="192.0.2.30", puerto=22, usuario="root", modo=modo, tipo="ssh-ed25519", blob=ED)
        monkeypatch.setenv(elegir.VARIABLE, str(estado / "nodos-conectados.json"))
        monkeypatch.setenv("BOVEDA_DIARIO", str(tmp / "diario"))       # si no, el de quien lanza las pruebas

        def correr(argv, entrada, tope, tiempo=of.TIEMPO, env=None):
            if argv[0] != "ssh":
                return _correr(argv, entrada, tope, tiempo, env)
            rc, salida, error = self.pedir(argv[-1], entrada or b"")
            return rc, salida, error.encode(), len(salida) > tope
        monkeypatch.setattr(of, "correr_con_tope", correr)
        return estado


def en_este_proceso(monkeypatch):
    """Los pasos que una rotación lanza como procesos hijos, aquí mismo: un hijo no vería el ssh de mentira. Cada uno empieza
    sin nada en memoria, como un proceso nuevo: `vivo` recuerda con quién habló, y si lo hizo otra prueba ya no es este servidor."""
    import importlib
    from unittest import mock

    from boveda.motor.rotacion import _orden
    from boveda.motor.verificacion import vivo

    def correr(cmd, cwd, entrada=None, tiempo=400):
        modulo = cmd[cmd.index("-m") + 1]
        out, err, antes = io.StringIO(), io.StringIO(), (sys.argv, sys.stdin)
        sys.argv, sys.stdin = [modulo, *cmd[cmd.index("-m") + 2:]], io.StringIO(entrada or "")
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                    mock.patch.multiple(vivo, _TRANSPORTE=[], _VIVO={}):
                try:
                    m = importlib.import_module(modulo)
                    rc = m.main(sys.argv[1:]) if m.main.__code__.co_argcount else m.main()
                except SystemExit as e:
                    rc = e.code
        finally:
            sys.argv, sys.stdin = antes
        return subprocess.CompletedProcess(cmd, rc or 0, out.getvalue(), err.getvalue())
    monkeypatch.setattr(_orden, "correr", correr)
