"""030-nodo: el lado NODO del guion de arranque, con el instalador y la orden forzada REALES.

Lo que vigilan estas pruebas, y que los dobles de test_arranque_proxmox.py no veían:
  - el nodo no ejecuta nada leído del CT: el instalador viene de la etiqueta verificada EN EL NODO;
  - una etiqueta que no firma el firmante del nodo no toca el nodo;
  - la copia que el guion instala importa de verdad (instalar_nodo.py + orden_forzada.py, sin ModuleNotFoundError).

Los dobles de pct, pvesh, pveam, tailscale, ping, sleep e id siguen igual; git, ssh-keygen -Y, tar y python3 -I de
instalar_nodo.py son los reales, y la raíz del nodo es un directorio temporal (BOVEDA_RAIZ_NODO). Valores inventados.
"""
import hashlib
import os
import pathlib
import subprocess

import pytest

from test_arranque_proxmox import ent, ETIQUETA_PAQUETE, PIMIENTA, SSH_NODOS  # noqa: F401  (fixture y constantes)

RAIZ = pathlib.Path(__file__).resolve().parent.parent


def _sha(ruta):
    return hashlib.sha256(pathlib.Path(ruta).read_bytes()).hexdigest()


def _llamadas_instalador(e):
    return [x for x in e.log() if x["cmd"] == "python3" and any(a.endswith("instalar_nodo.py") for a in x["argv"])]


def test_el_instalador_del_nodo_viene_de_la_etiqueta_verificada_no_del_ct(ent):
    # El guion ya no lee nada del CT para el nodo: ni instalar_nodo.py ni orden_forzada.py.
    e = ent()
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert "ct_leer_herramienta" not in e.fns()
    llamada = _llamadas_instalador(e)
    assert len(llamada) == 1
    ruta = llamada[0]["argv"][1]
    assert ruta.endswith("/nodo/boveda/conectores/instalar_nodo.py"), ruta
    # El fichero de la copia verificada se borra al salir del guion: lo que cuenta es lo que instala la prueba real.


def test_etiqueta_que_no_firma_el_firmante_del_nodo_no_toca_el_nodo(ent, tmp_path):
    e = ent()
    # Otro firmante: la etiqueta está firmada, pero no por la clave que confirmó el usuario.
    otra = tmp_path / "otra-clave"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "otra", "-f", str(otra)], check=True,
                   capture_output=True)
    pub = otra.with_suffix(".pub").read_text().split()
    e.firmante.write_text(f"firma-boveda {pub[0]} {pub[1]}\n")
    antes = sorted(e.raiz_nodo.rglob("*"))                     # lo que trae un nodo (0.5.7: /dev/net/tun)
    r = e.ejecutar()
    assert r.returncode != 0 and "no se instala nada en el nodo" in r.stderr
    assert _llamadas_instalador(e) == []
    assert [x for x in e.log() if x["cmd"] == "pvesh" and x["argv"][:1] == ["set"]] == [], "sin exclusiones nuevas"
    assert sorted(e.raiz_nodo.rglob("*")) == antes, "la raíz del nodo sigue como estaba"


def test_la_copia_que_instala_el_guion_importa_de_verdad(ent):
    # Antes: el guion copiaba instalar_nodo.py sin orden_forzada.py y la importación fallaba. Aquí se ejecuta todo.
    e = ent(py_real=True)
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert "ModuleNotFoundError" not in r.stderr
    instalada = e.raiz_nodo / "usr/local/lib/boveda/orden_forzada.py"
    assert instalada.is_file()
    assert _sha(instalada) == _sha(RAIZ / "boveda/conectores/orden_forzada.py")
    # La orden forzada instalada se carga y rechaza una orden ajena a su configuración (rc 2), sin importar nada roto.
    cfg = e.raiz_nodo / "etc/boveda/orden-forzada.json"
    assert cfg.is_file()
    env = {**os.environ, "SSH_ORIGINAL_COMMAND": "leer 999 /etc/hostname"}
    p = subprocess.run(["python3", "-I", str(instalada), str(cfg)], env=env, capture_output=True, text=True)
    assert p.returncode == 2, p.stderr
    assert "ModuleNotFoundError" not in p.stderr


def test_el_guion_sin_firmante_deja_el_nodo_sin_configuraciones_firmadas(ent):
    e = ent(py_real=True)
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert not (e.raiz_nodo / "etc/boveda/orden-forzada-firmante").exists()
    assert "falta el firmante" in r.stdout
    assert (e.raiz_nodo / "etc/boveda/orden-forzada-limites.json").is_file()


def test_guion_con_firmante_nodos_instala_el_firmante(ent, tmp_path):
    e = ent(py_real=True)
    pub = tmp_path / "firmante-nodos.pub"
    clave = tmp_path / "fn"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "boveda-nodos", "-f", str(clave)],
                   check=True, capture_output=True)
    pub.write_bytes(clave.with_suffix(".pub").read_bytes())
    r = e.ejecutar("--firmante-nodos", str(pub))
    assert r.returncode == 0, r.stderr
    firmante = (e.raiz_nodo / "etc/boveda/orden-forzada-firmante").read_text()
    assert firmante.startswith("boveda-nodos ssh-ed25519 ")
    # Y segunda pasada: idempotente, el firmante no cambia ni se duplica nada.
    r2 = e.ejecutar("--ct-existente", "140", "--firmante-nodos", str(pub))
    assert r2.returncode == 0, r2.stderr
    assert (e.raiz_nodo / "etc/boveda/orden-forzada-firmante").read_text() == firmante


# ── funnel en todo el estado, lectura del estado que falla, y la etiqueta con su nombre ───────────────

def test_funnel_anidado_en_el_estado_de_serve_se_niega(ent):
    # El funnel no está en el primer nivel: el guion lo busca en TODO el JSON.
    e = ent(serve={"Web": {"boveda.tail1234.ts.net:443": {"Handlers": {}}},
                   "Servicios": {"otro": {"AllowFunnel": {"boveda.tail1234.ts.net:443": True}}}})
    r = e.ejecutar()
    assert r.returncode != 0 and "funnel" in r.stderr
    assert _llamadas_instalador(e) == []


def test_estado_de_serve_ilegible_se_corta_sin_asumir_nada(ent):
    # Antes `|| echo '{}'` ocultaba el fallo y el guion seguía como si no hubiera funnel.
    e = ent(serve_json_falla=True)
    r = e.ejecutar()
    assert r.returncode != 0 and "no se pudo leer el estado de tailscale serve" in r.stderr
    assert "ct_serve" not in e.fns()
    assert _llamadas_instalador(e) == []


def _mover_etiqueta(e, nombre_del_objeto: str, nombre_de_la_referencia: str) -> None:
    """La referencia de `nombre_de_la_referencia` apunta a un objeto firmado con OTRO nombre (etiqueta movida)."""
    clave = e.src.parent / (e.src.name + "-clave")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "p", "GIT_AUTHOR_EMAIL": "p@x",
           "GIT_COMMITTER_NAME": "p", "GIT_COMMITTER_EMAIL": "p@x"}
    git = ["git", "-C", str(e.src), "-c", "gpg.format=ssh", "-c", f"user.signingkey={clave}"]
    subprocess.run([*git, "tag", "-s", nombre_del_objeto, "-m", "t"], check=True, env=env, capture_output=True)
    obj = subprocess.run(["git", "-C", str(e.src), "rev-parse", f"refs/tags/{nombre_del_objeto}"], check=True,
                         capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "-C", str(e.src), "tag", "-d", nombre_de_la_referencia], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(e.src), "update-ref", f"refs/tags/{nombre_de_la_referencia}", obj], check=True)


def test_etiqueta_movida_con_firma_de_otro_nombre_no_se_instala_en_el_nodo(ent):
    e = ent()
    _mover_etiqueta(e, "v0.2.0", ETIQUETA_PAQUETE)
    r = e.ejecutar()
    assert r.returncode != 0 and "no está firmada por el firmante" in r.stderr
    assert _llamadas_instalador(e) == []


def test_ct_verificar_exige_el_nombre_pedido_en_el_objeto(ent, tmp_path):
    # La función real del guion, contra un repo local: con la etiqueta movida debe fallar; con la buena, pasar.
    import re
    e = ent()
    _mover_etiqueta(e, "v0.2.0", ETIQUETA_PAQUETE)
    texto = (RAIZ / "empaquetado/arranque-proxmox.sh").read_text()
    m = re.search(r"^ct_verificar\(\) \{.*?^\}\n", texto, re.S | re.M)
    assert m, "ct_verificar"
    cuerpo = m.group(0).replace("/opt/boveda-src", str(e.src))
    script = tmp_path / "verif.sh"
    script.write_text(cuerpo + f'\nct_verificar "$1" "$2"\n')
    antes = subprocess.run(["bash", str(script), ETIQUETA_PAQUETE, str(e.firmante)], capture_output=True, text=True)
    assert antes.returncode != 0, "etiqueta movida: el objeto dice v0.2.0"
    bien = subprocess.run(["bash", str(script), "v0.2.0", str(e.firmante)], capture_output=True, text=True)
    assert bien.returncode == 0, bien.stderr


# ── 030-nodo2 · N1 (from= con el instalador real) y N10 (el criterio de funnel, en el guion) ───────────────

def test_from_de_authorized_keys_es_la_ip_que_ve_el_nodo_con_el_instalador_real(ent):
    e = ent(py_real=True, ip_dhcp="10.20.30.150/22")
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    ak = (e.raiz_nodo / "root/.ssh/authorized_keys").read_text()
    assert ak.count('from="10.20.30.150"') == 1 and ak.count("\n") == 1, ak


WEB_SANO = {"boveda.tail1234.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8470"}}}}


@pytest.mark.parametrize("extra, pasa", [
    ({}, True),                                                    # sin funnel
    ({"AllowFunnel": []}, True),                                   # lista vacía
    ({"AllowFunnel": {"boveda.tail1234.ts.net:443": False}}, True),  # mapa con todos los valores false: no es funnel
    ({"AllowFunnel": {"boveda.tail1234.ts.net:443": True}}, False),
    ({"AllowFunnel": True}, False),
    ({"Otro": {"FunnelActivo": [{"h:443": True}]}}, False),         # true dentro de una lista, a cualquier nivel
])
def test_criterio_de_funnel_del_guion(ent, extra, pasa):
    e = ent(serve={"Web": WEB_SANO, **extra})
    r = e.ejecutar()
    if pasa:
        assert r.returncode == 0, r.stderr
        assert "funnel" not in r.stderr
    else:
        assert r.returncode != 0 and "funnel" in r.stderr, r.stderr
        assert _llamadas_instalador(e) == []


def test_estado_de_serve_que_no_es_json_falla_cerrado(ent):
    # Un estado que no es un objeto JSON: el guion se corta (código 3), nunca sigue como «sin funnel».
    e = ent(serve="no es json")
    r = e.ejecutar()
    assert r.returncode != 0 and "código 3" in r.stderr, r.stderr
    assert "ct_serve" not in e.fns()
    assert _llamadas_instalador(e) == []
