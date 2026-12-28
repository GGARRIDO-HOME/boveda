"""0.15.0: un Secret de Kubernetes es el .env de un servicio (docs/KUBERNETES.md).

El receptor es el de verdad y el `kubectl`, de mentira (kubectl_doble.py). Contra un k3s: tests/test_kubernetes_real.py."""
import hashlib
import json
import random
import re

import pytest

from banco_kubernetes import AHORA, API, NOMBRE, WEB, Cluster, usa
from boveda import despliegues as DESP
from boveda.conectores import instalar_nodo as IN
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of

SELLO = "20261228-100000"


@pytest.fixture
def k(tmp_path, monkeypatch):
    return Cluster(tmp_path, monkeypatch)


def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode()).hexdigest()


def leer(k, ruta=API):
    rc, out, err = k.pedir(f"leer local {ruta}")
    assert rc == 0, err
    return out.decode()


def escribir(k, texto, previo=None, ruta=API, sello=SELLO):
    """`previo`: el texto que se leyó antes; sin él, el Secret es nuevo."""
    p = "nuevo" if previo is None else sha(previo)
    return k.pedir(f"escribir local {ruta} 0600 {p} - {sello} {sha(texto)}", texto.encode())


# ── lo que se lee es lo que hay ─────────────────────────────────────────────────────────────────────

def test_cualquier_valor_va_y_vuelve_igual():
    azar = random.Random(1)
    for _ in range(20000):
        v = "".join(azar.choice("ab\"'\\n \n\t=#ñ") for _ in range(azar.randint(0, 8))).encode()
        s = of._como_env(v)
        assert "\n" not in s and of._de_env(s) == v, v


def test_lo_que_no_cabe_en_un_env_se_dice_y_no_se_toca(k):
    k.secret(API, {"CLAVE": "uno", "tls.crt": "-----B\nx\n", "admin-password": "z", "bin": b"\xff\x00", "0x": "y", "cr": "a\rb"})
    texto = leer(k)
    assert texto.split("\n")[:3] == ["CLAVE=uno", "admin-password=z", 'tls.crt="-----B\\nx\\n"']
    assert [l.rsplit(" ", 1)[1] for l in texto.split("\n") if l.startswith(of.MARCA_FUERA)] == ["0x", "bin", "cr"]
    rc, _, err = escribir(k, texto.replace("=uno", "=dos"), texto)
    assert rc == 0, err
    assert k.valores(API) == {"CLAVE": b"dos", "tls.crt": b"-----B\nx\n", "admin-password": b"z", "bin": b"\xff\x00", "0x": b"y",
                              "cr": b"a\rb"}
    texto = leer(k)
    assert escribir(k, texto + "bin=1\n", texto)[0] == of.RECHAZO and k.valores(API)["bin"] == b"\xff\x00"


# ── escribir ────────────────────────────────────────────────────────────────────────────────────────

def test_crear_cambiar_y_quitar(k):
    assert k.pedir(f"leer local {API}")[0] == of.NO_EXISTE
    rc, out, err = escribir(k, "# comentario\nA=1\nURL=postgres://u:p@h/d?x=y\n")
    assert rc == 0 and out.startswith(b"sha256 "), err
    assert k.valores(API) == {"A": b"1", "URL": b"postgres://u:p@h/d?x=y"}
    antes = leer(k)
    assert escribir(k, "A=2\nB=3\n", antes)[0] == 0
    assert k.valores(API) == {"A": b"2", "B": b"3"}
    assert k.pedir(f"leer local {API}.bak-{SELLO}")[1].decode() == antes, "queda la copia de antes"
    copia = k.etc / of.COPIAS_KUBERNETES / "tienda" / f"api-env.bak-{SELLO}"
    assert copia.stat().st_mode & 0o777 == 0o600 and copia.parent.stat().st_mode & 0o777 == 0o700
    for n in range(1, 5):
        assert escribir(k, f"A={n}x\n", leer(k), sello=f"20261228-10000{n}")[0] == 0
    assert len(list(copia.parent.iterdir())) == 2


def test_dos_escrituras_de_la_misma_operacion_dejan_la_copia_de_antes_de_la_primera(k):
    k.secret(API, {"A": "1", "B": "1"})
    antes = leer(k)
    assert escribir(k, "A=2\nB=1\n", antes)[0] == 0 and escribir(k, "A=2\nB=2\n", leer(k))[0] == 0
    assert k.pedir(f"leer local {API}.bak-{SELLO}")[1].decode() == antes


def test_si_alguien_lo_cambia_entre_medias_no_se_pisa(k, monkeypatch):
    k.secret(API, {"A": "1"})
    antes = leer(k)
    assert escribir(k, "A=2\n")[0] == of.CAMBIO, "«nuevo», y ya existe"
    k.secret(API, {"A": "de-otro"})
    assert escribir(k, "A=2\n", antes)[0] == of.CAMBIO
    # Cambia justo entre nuestra lectura y nuestro parche: lo ve la API, por la versión que lleva el parche.
    guardar = of._guardar_copia
    monkeypatch.setattr(of, "_guardar_copia", lambda *a: (guardar(*a), k.secret(API, {"A": "de-un-tercero"})))
    assert escribir(k, "A=2\n", leer(k))[0] == of.CAMBIO
    assert k.valores(API) == {"A": b"de-un-tercero"}


@pytest.mark.parametrize("mas, dice", [
    ({"immutable": True}, "inmutable"),
    ({"metadata": {"ownerReferences": [{"kind": "ExternalSecret", "name": "x"}]}}, "ExternalSecret/x"),
    ({"type": "kubernetes.io/service-account-token"}, "del propio clúster")])
def test_lo_que_es_de_otro_no_se_escribe(k, mas, dice):
    k.secret(API, {"A": "1"}, **mas)
    rc, _, err = escribir(k, "A=2\n", leer(k))
    assert rc == of.RECHAZO and dice in err and k.valores(API) == {"A": b"1"}


def test_no_se_quita_una_clave_sin_la_que_un_pod_no_arranca(k):
    k.secret(API, {"A": "1", "B": "2"})
    k.carga("StatefulSet", "db", usa("api-env", "A"))
    antes = leer(k)
    rc, _, err = escribir(k, "B=2\n", antes)
    assert rc == of.RECHAZO and "sin A" in err and k.valores(API) == {"A": b"1", "B": b"2"}
    assert escribir(k, "A=1\n", antes)[0] == 0


@pytest.mark.parametrize("texto", ["sin igual\n", "A=1\nA=2\n", "1A=x\n", "A B=x\n"])
def test_una_linea_que_no_se_entiende_no_se_escribe(k, texto):
    assert escribir(k, texto)[0] == of.RECHAZO and k.valores(API) is None


def test_el_valor_no_sale_en_ordenes_ni_en_el_registro_ni_en_un_error(k):
    v = "valor-que-no-sale-1234567890"
    escribir(k, f"A={v}\n")
    escribir(k, f"A={v}2\n", leer(k))
    k.pedir(f"kubernetes_estado local {API}")
    with k.cambiando() as d:
        d["error"] = f"Error from server: {v}"
    rc, out, err = k.pedir(f"leer local {API}")
    assert rc == of.FALLO and v not in err and v.encode() not in out
    todo = k.ordenes() + (k.etc / "registro.log").read_text()
    assert v not in todo and of.base64.b64encode(v.encode()).decode()[:20] not in todo and "patch" in todo


# ── hasta dónde llega ───────────────────────────────────────────────────────────────────────────────

def test_solo_los_secret_de_la_configuracion_y_de_los_espacios_de_los_limites(k):
    otro = "/kubernetes/otra/api-env"
    k.secret(otro, {"A": "1"})
    k.secret(API, {"A": "1"})
    k.secret("/kubernetes/tienda/no-esta", {"A": "1"})
    for op_ in ("leer", "kubernetes_estado", "kubernetes_reiniciar"):
        assert k.pedir(f"{op_} local /kubernetes/tienda/no-esta")[0] == of.RECHAZO, "no está en la configuración"
    k.configurar({otro: "x"})
    for linea in (f"leer local {otro}", f"kubernetes_estado local {otro}", f"kubernetes_reiniciar local {otro}", f"leer_adoptar local {otro}"):
        assert k.pedir(linea)[0] == of.RECHAZO, linea
    assert k.pedir(f"leer_adoptar local {API}")[1] == b"A=1\n", "para importar basta con los límites"
    assert not re.search(r'"otra"', k.ordenes()), "ni se le pregunta al clúster"


def test_sin_dar_kubernetes_en_el_alta_no_hay_nada(k):
    k.limites(None)
    assert k.pedir(f"leer local {API}")[0] == of.RECHAZO and k.pedir(f"leer_adoptar local {API}")[0] == of.RECHAZO
    assert k.ordenes() == ""


def test_los_espacios_del_sistema_no_se_dan_ni_con_todos(k):
    with pytest.raises(of.ConfiguracionNoValida):
        of.validar_limites_kubernetes({"espacios": ["kube-system"], "kubeconfig": "/x"})
    k.limites({"espacios": "todos", "kubeconfig": str(k.kc)})
    k.secret("/kubernetes/kube-system/s", {"A": "1"})
    k.secret("/kubernetes/otra/s", {"A": "1"})
    assert k.pedir("leer_adoptar local /kubernetes/kube-system/s")[0] == of.RECHAZO
    assert [l.split()[2] for l in k.pedir("buscar local")[1].decode().splitlines()] == ["/kubernetes/otra/s"]


@pytest.mark.parametrize("ruta", ["/kubernetes/tienda", "/kubernetes/tienda/a/b", "/kubernetes/Tienda/x", "/kubernetes/tienda/-x",
                                  "/kubernetes/../etc/x", "/kubernetes/tienda/.."])
def test_una_ruta_rara_no_vale_en_la_configuracion_ni_en_el_mapa(k, ruta):
    limites = json.loads((k.etc / of.LIMITES_NOMBRE).read_text())
    with pytest.raises(of.ConfiguracionNoValida):
        of.comprobar_limites({"version": 1, "maquina": {"ficheros": {ruta: "0600"}}}, limites)
    with pytest.raises(DESP.ErrorDespliegues):
        DESP.normalizar({"api": {"ct": NOMBRE, "env": ruta, "reinicio": "kubernetes"}})


def test_la_configuracion_tiene_que_caber_en_los_limites(k):
    limites = json.loads((k.etc / of.LIMITES_NOMBRE).read_text())
    fuera = "/kubernetes/otra/x"
    with pytest.raises(of.ConfiguracionNoValida, match="espacio de nombres"):
        of.comprobar_limites({"version": 1, "maquina": {"ficheros": {fuera: "0600"}, "kubernetes": {fuera: "x"}}}, limites)
    of.comprobar_limites({"version": 1, "maquina": {"ficheros": {API: "0600"}, "kubernetes": {API: "api"}}}, limites)
    with pytest.raises(of.ConfiguracionNoValida):
        of.validar_configuracion({"version": 1, "maquina": {"kubernetes": {API: "api"}}})


# ── quién lo usa, y reiniciar solo eso ──────────────────────────────────────────────────────────────

def estado(k, ruta=API):
    rc, out, err = k.pedir(f"kubernetes_estado local {ruta}")
    assert rc == 0, err
    return op.kubernetes_valido(out)


def test_encuentra_lo_que_usa_el_secret_y_reinicia_solo_eso(k):
    k.secret(API, {"A": "1"})
    k.carga("Deployment", "api", usa("api-env"), 2)
    k.carga("StatefulSet", "db", usa("api-env", "A"))
    k.carga("DaemonSet", "agente", {}, spec={"template": {"spec": {"containers": [{}], "volumes": [{"secret": {"secretName": "api-env"}}]}}})
    k.carga("Deployment", "web", usa("web-env"))
    k.carga("Deployment", "pausada", usa("api-env"), spec={"paused": True})
    e = estado(k)
    assert {c["carga"]: c["reinicia"] for c in e["usan"]} == {
        "deployment/api": True, "statefulset/db": True, "daemonset/agente": True, "deployment/pausada": False}
    assert e["existe"] and e["claves"] == ["A"] and all(c["lista"] for c in e["usan"])
    rc, out, _ = k.pedir(f"kubernetes_reiniciar local {API}")
    assert rc == 0 and json.loads(out)["reiniciadas"] == ["daemonset/agente", "deployment/api", "statefulset/db"] == sorted(k.d["reinicios"])


@pytest.mark.parametrize("contenedor, motivo", [
    ({"ready": False, "state": {"waiting": {"reason": "ImagePullBackOff"}}}, "ImagePullBackOff"),
    ({"ready": False, "state": {"terminated": {"reason": "OOMKilled"}}}, "OOMKilled"),
    ({"ready": False, "state": {"running": {}}, "lastState": {"terminated": {"reason": "Error"}}}, "Error"),
    ({"ready": True, "state": {"running": {}}, "lastState": {"terminated": {"reason": "Error"}}}, ""),
    ({"ready": False, "state": {"waiting": {"reason": "ContainerCreating"}}}, "")])
def test_el_motivo_de_que_no_arranque_se_ve_tambien_entre_dos_caidas(k, contenedor, motivo):
    k.secret(API, {"A": "1"})
    k.carga("Deployment", "api", usa("api-env"))
    with k.cambiando() as d:
        next(o for o in d["cargas"] if o["kind"] == "Pod")["status"]["containerStatuses"] = [contenedor]
    assert estado(k)["usan"][0]["motivo"] == motivo


def test_dice_quien_puede_reponer_el_valor(k):
    for meta, quien in (({"annotations": {"meta.helm.sh/release-name": "web"}}, "Helm (web)"),
                        ({"labels": {"kustomize.toolkit.fluxcd.io/name": "infra"}}, "Flux (infra)"),
                        ({"annotations": {"argocd.argoproj.io/tracking-id": "x"}}, "Argo CD (x)"),
                        ({"annotations": {"kubectl.kubernetes.io/last-applied-configuration": "{}"}}, "kubectl apply"), ({}, "")):
        k.secret(API, {"A": "1"}, metadata=meta)
        assert estado(k)["repone"] == quien


def test_vivo_compara_cuando_cambio_el_secret_con_cuando_arranco_lo_que_lo_usa(k):
    k.secret(API, {"A": "1"})
    k.carga("Deployment", "api", usa("api-env"))
    escribir(k, "A=2\n", leer(k))
    v = json.loads(k.pedir("vivo local", b"A\n")[1])
    assert v["ficheros"][API] == AHORA > v["unidades"]["api"], "sigue con el de antes"
    k.pedir(f"kubernetes_reiniciar local {API}")
    v = json.loads(k.pedir("vivo local", b"A\n")[1])
    assert v["unidades"]["api"] == AHORA


def test_buscar_copias_mira_tambien_los_secret(k):
    v = "un-valor-repetido-123456"
    k.secret(API, {"A": v})
    k.secret("/kubernetes/tienda/olvidado", {"B": v})
    out = k.pedir("huellas_copias local", sha(v).encode())[1].decode()
    assert f"{sha(v)} {API}" in out and f"{sha(v)} /kubernetes/tienda/olvidado" in out and v not in out


@pytest.mark.parametrize("cambio", [{"usan": [{"carga": "x"}]},
    {"usan": [{"carga": "deployment/a", "reinicia": True, "listos": 1, "quiere": 1, "lista": True, "motivo": "", "desde": 1, "exige": ["<b>"]}]}, {"claves": ["a b"]}, {"cambiado": "ayer"}, {"impide": "<b>"}])
def test_una_respuesta_rara_del_servidor_no_llega_a_la_web(cambio):
    bien = {"existe": True, "impide": "", "repone": "", "cambiado": 1, "claves": [], "fuera": [], "usan": []}
    assert op.kubernetes_valido(json.dumps(bien).encode()) == bien
    with pytest.raises(op.ComprobacionFallida):
        op.kubernetes_valido(json.dumps({**bien, **cambio}).encode())


# ── el alta ─────────────────────────────────────────────────────────────────────────────────────────

def alta(tmp_path, *mas):
    ed = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl x\n"
    (tmp_path / "c.pub").write_text(ed)
    raiz = tmp_path / "raiz"
    raiz.mkdir(exist_ok=True)
    rc = IN.main(["--maquina", NOMBRE, "--clave-pub", str(tmp_path / "c.pub"), "--firmante-pub", str(tmp_path / "c.pub"),
                  "--ip-boveda", "192.0.2.5", "--raiz", str(raiz), *mas])
    f = raiz / "etc/boveda" / of.LIMITES_NOMBRE
    return rc, json.loads(f.read_text()).get("kubernetes") if f.exists() else None


def test_el_alta_fija_los_espacios_y_los_suma(k, tmp_path):
    assert alta(tmp_path, "--kubernetes", "tienda", "--kubeconfig", str(k.kc)) == (0, {"espacios": ["tienda"], "kubeconfig": str(k.kc)}), \
        "sin --raices: no hacen falta si solo hay Kubernetes"
    assert alta(tmp_path, "--kubernetes", "blog", "--kubeconfig", str(k.kc))[1]["espacios"] == ["blog", "tienda"]
    assert alta(tmp_path, "--raices", "/srv")[1]["espacios"] == ["blog", "tienda"], "otra alta no los quita"
    assert alta(tmp_path, "--kubernetes", "todos", "--kubeconfig", str(k.kc))[1]["espacios"] == "todos"


def test_el_alta_no_sigue_si_el_cluster_no_contesta_o_el_espacio_es_del_sistema(k, tmp_path, capsys):
    assert alta(tmp_path, "--kubernetes", "kube-system", "--kubeconfig", str(k.kc)) == (2, None)
    assert alta(tmp_path, "--kubernetes", "tienda", "--kubeconfig", "/no/existe") == (2, None)
    with k.cambiando() as d:
        d["error"] = "connection refused"
    assert alta(tmp_path, "--kubernetes", "tienda", "--kubeconfig", str(k.kc)) == (2, None)
    assert "Kubernetes" in capsys.readouterr().err


# ── el mapa ─────────────────────────────────────────────────────────────────────────────────────────

def test_la_ruta_de_un_secret_es_la_misma_en_el_mapa_y_en_el_receptor():
    assert DESP.SECRET_OK.pattern == of.RUTA_KUBERNETES.pattern.replace("/kubernetes/(", "/kubernetes/", 1).replace(
        ")/(", "/", 1)[:-1] and DESP.RAIZ_KUBERNETES == of.KUBERNETES


@pytest.mark.parametrize("cambio, dice", [({"reinicio": "compose"}, "reinicio: kubernetes"), ({"ct": 201}, "máquina"),
                                          ({"unidad": "x"}, "unidad"), ({"env": "/srv/.env"}, "ESPACIO/SECRET")])
def test_un_servicio_de_kubernetes_mal_declarado(cambio, dice):
    bien = {"ct": NOMBRE, "env": API, "reinicio": "kubernetes"}
    assert DESP.normalizar({"api": bien})["api"]["reinicio"] == "kubernetes"
    assert DESP.normalizar({"api": {**bien, "reinicio": "ninguno"}})
    with pytest.raises(DESP.ErrorDespliegues, match=dice):
        DESP.normalizar({"api": {**bien, **cambio}})
