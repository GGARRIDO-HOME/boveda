"""0.8.1: la imagen Docker (Dockerfile, empaquetado/docker/, docs/DOCKER.md).

Lo que se comprueba sin Docker: que la imagen y los compose dicen lo que prometen (base y sops fijados, dependencias
con hashes, usuario sin root, modo personal, solo loopback, endurecido, ningún puerto de la bóveda publicado), y los
dos cambios de código que trae: la versión leída del pyproject.toml que va junto al código y BOVEDA_EMPAQUETADO.
Cada prueba tiene su mutante en tests/mutantes.d/081-docker.py. La imagen de verdad se prueba con
tests/docker-humo.sh (fuera de la batería: necesita Docker).
"""
import json
import pathlib
import re
import tomllib

import pytest
import yaml

from boveda import app as A
from boveda import versiones_web as V
from boveda.config import Config, ErrorConfig
from boveda.app import create_app

from conftest import Navegador, hacer_config

RAIZ = pathlib.Path(__file__).resolve().parent.parent
DOCKERFILE = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
DOCKER = RAIZ / "empaquetado" / "docker"
COMPOSES = {n: yaml.safe_load((DOCKER / n).read_text(encoding="utf-8"))
            for n in ("compose.yaml", "compose.proxy.yaml", "compose.local.yaml")}
PYPROJECT = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))


def _instrucciones(nombre: str) -> list:
    """Las líneas del Dockerfile que empiezan por esa instrucción (sin comentarios)."""
    return [x for x in DOCKERFILE.splitlines() if x.startswith(nombre + " ")]


# ── La imagen ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_la_base_va_fijada_por_digest():
    (desde,) = _instrucciones("FROM")
    assert re.fullmatch(r"FROM python:3\.\d+-slim-trixie@sha256:[0-9a-f]{64}", desde), desde


def test_sops_va_fijado_con_el_mismo_sha256_del_ci():
    ci = (RAIZ / ".github/workflows/pruebas.yml").read_text(encoding="utf-8")
    version = re.search(r'SOPS_VERSION: "([^"]+)"', ci).group(1)
    suma = re.search(r'SOPS_SHA256: "([0-9a-f]{64})"', ci).group(1)
    assert f"ARG SOPS_VERSION={version}" in DOCKERFILE
    assert f"ARG SOPS_SHA256_AMD64={suma}" in DOCKERFILE
    assert 'sha256sum -c -' in DOCKERFILE
    # Una arquitectura sin suma fijada no se instala «a ver qué pasa».
    assert re.search(r"\*\) echo .*exit 1 ;;", DOCKERFILE)


def test_las_dependencias_van_con_hashes_y_solo_en_ruedas():
    pip = [x for x in DOCKERFILE.splitlines() if "pip install" in x or "--require-hashes" in x]
    texto = " ".join(pip)
    assert "--require-hashes" in texto and "--no-deps" in texto and "--only-binary=:all:" in texto
    assert "PIP_CONFIG_FILE=/dev/null" in texto
    # La bóveda no se instala con pip (se construiría con un setuptools sin verificar): va por un .pth a fuente/.
    assert "pip install --no-cache-dir --no-deps --no-build-isolation" not in DOCKERFILE
    assert "boveda-fuente.pth" in DOCKERFILE


def test_los_lanzadores_son_los_del_paquete_con_menos_i_b():
    scripts = PYPROJECT["project"]["scripts"]
    lista = re.search(r"for par in ([^;]+); do", DOCKERFILE).group(1).split()
    for par in lista:
        nombre, modulo, funcion = par.split(":")
        assert scripts[nombre] == f"{modulo}:{funcion}", par
    assert {p.split(":")[0] for p in lista} >= {"boveda-web", "boveda"}
    # El ayudante es root y de producción: no va en la imagen.
    assert "boveda-ayudante" not in " ".join(lista)
    assert "#!/opt/boveda/venv/bin/python -IB" in DOCKERFILE


def test_el_codigo_queda_de_solo_lectura_y_la_web_sin_root():
    assert "chmod -R a+rX,a-w /opt/boveda" in DOCKERFILE
    (usuario,) = _instrucciones("USER")
    assert usuario == "USER boveda:boveda"
    assert "--uid 10001" in DOCKERFILE and "--shell /usr/sbin/nologin" in DOCKERFILE


def test_corre_en_personal_solo_en_loopback_y_con_el_estado_en_el_volumen():
    env = dict(re.findall(r"(BOVEDA_[A-Z_]+)=(\S+)", "\n".join(
        x for x in DOCKERFILE.splitlines() if not x.lstrip().startswith("#"))))
    assert env["BOVEDA_MODO"] == "personal"
    assert env["BOVEDA_ESCUCHA"] == "127.0.0.1"
    assert env["BOVEDA_ESTADO"] == "/var/lib/boveda"
    assert env["BOVEDA_EMPAQUETADO"] == "docker"
    assert 'VOLUME ["/var/lib/boveda"]' in DOCKERFILE
    # Lo que la config pide para personal: sin motor ni BOVEDA_SIN_TAILSCALE.
    assert "BOVEDA_MOTOR" not in env and "BOVEDA_SIN_TAILSCALE" not in env
    (cmd,) = _instrucciones("CMD")
    assert cmd == 'CMD ["boveda-web"]'


def test_el_contexto_no_manda_ni_git_ni_estado_local():
    ignorado = (RAIZ / ".dockerignore").read_text(encoding="utf-8").split()
    for x in (".git", ".asork", ".orca", ".playwright-mcp", "tests"):
        assert x in ignorado, x


# ── Los compose ────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("nombre", sorted(COMPOSES))
def test_la_boveda_va_endurecida_en_cada_compose(nombre):
    b = COMPOSES[nombre]["services"]["boveda"]
    assert b["read_only"] is True
    assert b["cap_drop"] == ["ALL"] and "cap_add" not in b
    assert "no-new-privileges:true" in b["security_opt"]
    assert b["ulimits"]["core"] == 0
    assert b["mem_limit"] == b["memswap_limit"]                   # sin swap, como MemorySwapMax=0
    # scrypt de age pide 1-2 GB en una CPU rápida: con 512m el núcleo mató la web al crear la identidad (CT 199).
    assert b["mem_limit"] == "2g", b["mem_limit"]
    assert "boveda:/var/lib/boveda" in b["volumes"]
    # Una sola entrada: sin comillas, la coma de las opciones parte la lista en dos y Docker no arranca.
    assert b["tmpfs"] == ["/tmp:mode=1777,size=64m"], b["tmpfs"]
    # La web sigue en loopback: ningún compose cambia la escucha ni el modo.
    for x in ("BOVEDA_ESCUCHA", "BOVEDA_MODO", "BOVEDA_SIN_TAILSCALE", "BOVEDA_MOTOR"):
        assert x not in b["environment"], (nombre, x)


@pytest.mark.parametrize("nombre", sorted(COMPOSES))
def test_las_imagenes_de_terceros_van_fijadas_por_digest(nombre):
    for s, d in COMPOSES[nombre]["services"].items():
        if "build" in d:
            continue
        assert re.fullmatch(r"[a-z/]+:[\w.-]+@sha256:[0-9a-f]{64}", d["image"]), (nombre, s, d["image"])


def test_con_tailscale_no_se_publica_ningun_puerto_y_nunca_hay_funnel():
    c = COMPOSES["compose.yaml"]["services"]
    assert all("ports" not in d for d in c.values())
    assert c["boveda"]["network_mode"] == "service:tailscale"
    assert c["boveda"]["environment"]["BOVEDA_FRENTE"] == "tailscale"
    assert c["tailscale"]["environment"]["TS_USERSPACE"] == "true" and c["tailscale"]["cap_drop"] == ["ALL"]
    serve = json.loads((DOCKER / "serve.json").read_text(encoding="utf-8"))
    (dominio,) = serve["Web"]
    assert serve["Web"][dominio]["Handlers"]["/"]["Proxy"] == "http://127.0.0.1:8470"
    assert serve["AllowFunnel"] == {dominio: False}


def test_con_proxy_caddy_le_habla_a_su_loopback_y_exige_https():
    c = COMPOSES["compose.proxy.yaml"]["services"]
    assert c["caddy"]["network_mode"] == "service:boveda"
    assert c["boveda"]["environment"]["BOVEDA_FRENTE"] == "proxy"
    assert c["boveda"]["environment"]["BOVEDA_URL"].startswith("https://")
    assert set(c["boveda"]["ports"]) == {"80:80", "443:443", "443:443/udp"}         # los de Caddy, no el 8470
    assert c["caddy"]["cap_drop"] == ["ALL"] and c["caddy"]["cap_add"] == ["NET_BIND_SERVICE"]
    assert "reverse_proxy 127.0.0.1:8470" in (DOCKER / "Caddyfile").read_text(encoding="utf-8")


def test_en_local_usa_la_red_del_anfitrion_y_la_url_de_localhost():
    b = COMPOSES["compose.local.yaml"]["services"]["boveda"]
    assert b["network_mode"] == "host" and "ports" not in b
    assert b["environment"]["BOVEDA_FRENTE"] == "local"
    assert b["environment"]["BOVEDA_URL"].startswith("http://localhost:")


def test_el_env_con_la_clave_de_tailscale_no_se_sube():
    assert (DOCKER / ".gitignore").read_text(encoding="utf-8").split() == [".env"]
    ejemplo = (DOCKER / ".env.ejemplo").read_text(encoding="utf-8")
    assert re.search(r"(?m)^TS_AUTHKEY=$", ejemplo)                  # vacío en el ejemplo


# ── BOVEDA_EMPAQUETADO ─────────────────────────────────────────────────────────────────────────────────────────────

def _config(monkeypatch, **env):
    for k in ("BOVEDA_MOTOR", "BOVEDA_SIN_TAILSCALE", "BOVEDA_LOGINS", "BOVEDA_FRENTE", "BOVEDA_URL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return Config.desde_entorno()


def test_docker_se_lee_del_entorno_y_vale_en_personal(monkeypatch, tmp_path):
    c = _config(monkeypatch, BOVEDA_MODO="personal", BOVEDA_ESTADO=str(tmp_path), BOVEDA_EMPAQUETADO=" Docker ")
    assert c.empaquetado == "docker"
    c.comprobar_modo()


def test_docker_fuera_de_personal_no_arranca(monkeypatch, tmp_path):
    c = _config(monkeypatch, BOVEDA_MODO="produccion", BOVEDA_MOTOR=str(tmp_path), BOVEDA_EMPAQUETADO="docker")
    with pytest.raises(ErrorConfig, match="modo personal"):
        c.comprobar_modo()


def test_un_empaquetado_desconocido_no_arranca(monkeypatch, tmp_path):
    c = _config(monkeypatch, BOVEDA_MODO="personal", BOVEDA_ESTADO=str(tmp_path), BOVEDA_EMPAQUETADO="snap")
    with pytest.raises(ErrorConfig, match="BOVEDA_EMPAQUETADO"):
        c.comprobar_modo()


def test_como_se_actualiza_cada_modo(tmp_path):
    assert "docker build" in V.como_se_actualiza(Config(estado=tmp_path, modo="personal", empaquetado="docker"))
    assert "pipx install --force" in V.como_se_actualiza(Config(estado=tmp_path, modo="personal"))
    assert V.como_se_actualiza(Config(estado=tmp_path, modo="taller")) == ""


def test_la_pagina_versiones_en_docker_dice_como_se_actualiza(estado, doble, reloj, desbloqueo_simulado):
    app = create_app(hacer_config(estado, modo="personal", empaquetado="docker"), motor=doble, reloj=reloj)
    n = Navegador(app)
    n.get("/salud")
    assert n.desbloquear().status_code == 302
    html = n.get("/versiones").get_data(as_text=True)
    assert "docker compose up -d" in html and "Modo taller" not in html
    assert f"<code>{A.VERSION}</code> (modo personal)" in html


# ── La versión que se enseña ───────────────────────────────────────────────────────────────────────────────────────

def test_la_version_sale_del_pyproject_junto_al_codigo():
    assert A.VERSION == PYPROJECT["project"]["version"]


def test_sin_pyproject_se_usa_la_de_los_metadatos(tmp_path, monkeypatch):
    import importlib.metadata as M
    monkeypatch.setattr(M, "version", lambda nombre: "9.9.9" if nombre == "boveda" else "")
    assert A._version(tmp_path) == "9.9.9"


def test_un_pyproject_raro_no_se_cuela_en_la_pagina(tmp_path, monkeypatch):
    import importlib.metadata as M
    monkeypatch.setattr(M, "version", lambda nombre: "1.0.0")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "<script>"\n', encoding="utf-8")
    assert A._version(tmp_path) == "1.0.0"
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "2.3.4"\n', encoding="utf-8")
    assert A._version(tmp_path) == "2.3.4"


def test_el_canal_de_agentes_se_publica_solo_en_la_ip_que_se_diga():
    """0.11.0: compose.agentes.yaml. Lo que dice arranca con la imagen, y el puerto no sale en todas las redes."""
    from boveda.config import Config
    c = yaml.safe_load((DOCKER / "compose.agentes.yaml").read_text(encoding="utf-8"))["services"]
    assert set(c) == {"boveda"} and set(c["boveda"]) == {"ports", "environment"}
    (puerto,) = c["boveda"]["ports"]
    assert puerto.startswith("${BOVEDA_AGENTES_DIRECCION:?") and puerto.endswith("}:8472:8472")
    e = c["boveda"]["environment"]
    direccion = e["BOVEDA_AGENTES_LAN_DIRECCION"].replace("${BOVEDA_AGENTES_DIRECCION}", "192.168.1.10")
    Config(modo="personal", empaquetado="docker", acceso="clave", agentes_lan=e["BOVEDA_AGENTES_LAN"],
           agentes_lan_direccion=direccion).comprobar_agentes()
    assert "BOVEDA_AGENTES_DIRECCION=" in (DOCKER / ".env.ejemplo").read_text(encoding="utf-8")
