"""0.15.0: lo de test_kubernetes.py contra un Kubernetes de verdad, con pods que arrancan. Solo con BOVEDA_KUBECONFIG_REAL (el
kubeconfig de un clúster de usar y tirar): la CI levanta un k3s. Crea un espacio de nombres propio y lo borra al acabar.

    BOVEDA_KUBECONFIG_REAL=/etc/rancher/k3s/k3s.yaml python -m pytest -q tests/test_kubernetes_real.py
"""
import json
import os
import secrets
import shutil
import subprocess

import pytest

from banco_kubernetes import NOMBRE, Cluster
from boveda.conectores import elegir
from boveda.conectores import orden_forzada as of
from boveda.motor import datos as D
from boveda.motor import desplegador, render

KC = os.environ.get("BOVEDA_KUBECONFIG_REAL", "")
IMAGEN = os.environ.get("BOVEDA_IMAGEN_REAL", "rancher/mirrored-library-busybox:1.37.0")
pytestmark = pytest.mark.skipif(not KC, reason="sin BOVEDA_KUBECONFIG_REAL")


def kubectl(*args, entrada=None) -> str:
    programa = ["kubectl"] if shutil.which("kubectl") else ["k3s", "kubectl"]
    r = subprocess.run([*programa, "--kubeconfig", KC, *args], input=entrada, capture_output=True, text=True)
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout


@pytest.fixture
def real(tmp_path, monkeypatch):
    """Un receptor con el kubectl de esta máquina, y un servicio que dice la huella de la clave con la que arrancó."""
    monkeypatch.setenv("KUBECONFIG", KC)
    ns = "boveda-" + secrets.token_hex(4)
    kubectl("create", "namespace", ns)
    ruta = f"/kubernetes/{ns}/api-env"
    k = Cluster(tmp_path, monkeypatch, espacios=(ns,), programas={ruta: "api"})
    (k.bin / "kubectl").unlink()                    # el de verdad
    if shutil.which("kubectl"):
        (k.bin / "kubectl").symlink_to(shutil.which("kubectl"))
    k.limites({"espacios": [ns], "kubeconfig": KC})
    k.ns, k.ruta = ns, ruta
    k.conectar(tmp_path, monkeypatch)
    datos = tmp_path / "datos"
    (datos / "ops").mkdir(parents=True)
    (datos / "ops/vault-mapa.yaml").write_text(json.dumps({
        "services": {"db": {"rotacion": "externa", "destinos": [{"ct": NOMBRE, "servicio": "api", "var": "CLAVE"}]}},
        "despliegues": {"api": {"ct": NOMBRE, "env": ruta, "reinicio": "kubernetes"}}}))
    (datos / "services/api").mkdir(parents=True)
    (datos / "services/api/.env.template").write_text("CLAVE=${SECRET:db}\nURL=http://x/${SECRET:db}\n")
    monkeypatch.setenv("BOVEDA_DATOS", str(datos))
    k.vault = {}
    monkeypatch.setattr(render, "cargar_secrets", lambda d=None, avisos=None: dict(k.vault))
    monkeypatch.setattr(elegir.OrdenFirmada, "asegurar_configuracion", lambda self, nodo: None)
    yield k
    kubectl("delete", "namespace", ns, "--wait=false")


def carga(k, nombre, env, tipo="Deployment", orden=None):
    pod = {"terminationGracePeriodSeconds": 1, "containers": [{
        "name": "c", "image": IMAGEN, **env,
        "command": ["sh", "-c", orden or 'echo "huella $(printf %s "$CLAVE" | sha256sum | cut -c1-12)"; exec sleep 3600']}]}
    kubectl("-n", k.ns, "create", "-f", "-", entrada=json.dumps({
        "apiVersion": "apps/v1", "kind": tipo, "metadata": {"name": nombre},
        "spec": {"selector": {"matchLabels": {"app": nombre}}, "template": {"metadata": {"labels": {"app": nombre}}, "spec": pod},
                 **({"serviceName": nombre} if tipo == "StatefulSet" else {})}}))


def desplegar(capsys, *args):
    rc = desplegador.main([NOMBRE, *args])
    o = capsys.readouterr()
    return rc, o.out + o.err


def huella(k, nombre) -> str:
    return kubectl("-n", k.ns, "logs", "-l", f"app={nombre}", "--tail=1").split()[-1]


def corta(v) -> str:
    return of.hashlib.sha256(v.encode()).hexdigest()[:12]


DE_ENV = {"envFrom": [{"secretRef": {"name": "api-env"}}]}


def test_una_clave_nueva_llega_al_proceso_y_solo_a_quien_la_usa(real, capsys):
    k = real
    k.vault["DB"] = "la-primera-1234567890"
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == 0 and "nadie lo usa todavía" in texto, texto
    carga(k, "api", DE_ENV)
    carga(k, "db", {"env": [{"name": "CLAVE", "valueFrom": {"secretKeyRef": {"name": "api-env", "key": "CLAVE"}}}]}, "StatefulSet")
    carga(k, "ajena", {})
    for r in ("deployment/api", "statefulset/db", "deployment/ajena"):
        kubectl("-n", k.ns, "rollout", "status", r, "--timeout=150s")
    ajena = kubectl("-n", k.ns, "get", "pods", "-l", "app=ajena", "-o", "name")
    assert huella(k, "api") == huella(k, "db") == corta("la-primera-1234567890")

    k.vault["DB"] = "la-segunda-0987654321"
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == 0 and "HEALTHY" in texto, texto
    assert huella(k, "api") == huella(k, "db") == corta("la-segunda-0987654321")
    assert kubectl("-n", k.ns, "get", "pods", "-l", "app=ajena", "-o", "name") == ajena

    rv = kubectl("-n", k.ns, "get", "secret", "api-env", "-o", "jsonpath={.metadata.resourceVersion}")
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == 0 and "sin cambios" in texto
    assert kubectl("-n", k.ns, "get", "secret", "api-env", "-o", "jsonpath={.metadata.resourceVersion}") == rv


def test_si_el_servicio_muere_con_la_clave_nueva_se_ve_y_se_puede_volver(real, capsys, monkeypatch):
    k = real
    k.vault["DB"] = "buena-1234567890"
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    carga(k, "api", DE_ENV, orden='case "$CLAVE" in buena*) exec sleep 3600;; *) exit 1;; esac')
    kubectl("-n", k.ns, "rollout", "status", "deployment/api", "--timeout=150s")
    monkeypatch.setattr(desplegador, "ESPERA_KUBERNETES", 15)
    k.vault["DB"] = "mala-0987654321"
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == 1 and "UNHEALTHY" in texto and "deployment/api" in texto, texto
    sello = of.re.search(r"--rollback ([0-9]{8}-[0-9]{6})", texto).group(1)
    monkeypatch.setattr(desplegador, "ESPERA_KUBERNETES", 60)
    rc, texto = desplegar(capsys, "--rollback", sello, "--aplicar")
    assert rc == 0 and "Rollback completo" in texto, texto


def test_la_api_rechaza_un_parche_sobre_algo_que_ya_cambio(real, monkeypatch):
    k = real
    kubectl("-n", k.ns, "create", "secret", "generic", "api-env", "--from-literal=CLAVE=uno")
    antes = k.pedir(f"leer local {k.ruta}")[1]
    copia = of._guardar_copia

    def otro_en_medio(*a):
        copia(*a)
        kubectl("-n", k.ns, "patch", "secret", "api-env", "-p", '{"stringData": {"CLAVE": "de-otro"}}')
    monkeypatch.setattr(of, "_guardar_copia", otro_en_medio)
    sha = lambda b: of.hashlib.sha256(b).hexdigest()                                                      # noqa: E731
    rc, _, err = k.pedir(f"escribir local {k.ruta} 0600 {sha(antes)} - 20260101-000000 {sha(b'CLAVE=dos')}", b"CLAVE=dos")
    assert rc == of.CAMBIO, err
    assert k.pedir(f"leer local {k.ruta}")[1] == b"CLAVE=de-otro\n"
