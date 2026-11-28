"""Repos de juguete para las pruebas del importador, del repo propio y del asistente.

Todo sale de identidades age generadas aquí mismo. Los valores de juguete llevan un centinela
(SENTINELA) que las pruebas buscan en claro: no debe aparecer en ningún fichero del repo nuevo.
"""
import os
import pathlib
import shutil
import subprocess

import pyrage
import yaml

SENTINELA = "centinela-de-juguete-7f3a9c"
VALOR_SECCION_INFRA = "clave-infra-de-juguete-" + SENTINELA
MAPA_V1 = """\
esquema: 1
services:
  app_token:
    rotacion: interna
    destinos:
      - {ct: 201, servicio: app, var: APP_TOKEN}
infrastructure:
  tls_key:
    rotacion: derivada
    destinos:
      - {ct: 201, fichero: /etc/app/tls.key, formato: pem, modo: "0600"}
despliegues:
  app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
"""


def identidad_nueva():
    """-> (texto de la identidad secreta, pública age1…)."""
    ident = pyrage.x25519.Identity.generate()
    return str(ident), str(ident.to_public())


def env_con(identidad: str) -> dict:
    return {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), "LANG": "C.UTF-8",
            "SOPS_AGE_KEY": identidad, "SOPS_AGE_KEY_FILE": "/nonexistent", "NO_COLOR": "1"}


def sops(cwd, args, identidad=None, entrada=None):
    env = env_con(identidad) if identidad else {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"),
                                                "SOPS_AGE_KEY_FILE": "/nonexistent", "NO_COLOR": "1"}
    return subprocess.run(["sops", *args], cwd=str(cwd), env=env, input=entrada, capture_output=True, timeout=300)


def descifrar(ruta, identidad) -> bytes:
    """El contenido en claro, en memoria. Solo para comparar en las pruebas."""
    r = sops(pathlib.Path(ruta).parent, ["--decrypt", str(ruta)], identidad)
    assert r.returncode == 0, r.stderr[:200]
    return r.stdout


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=prueba", "-c", "user.email=p@p.invalid",
                           "-c", "commit.gpgsign=false", *args], capture_output=True, text=True, timeout=120)


def fuente(raiz: pathlib.Path, publica_vieja: str, *, con_infra=True, extra=None) -> pathlib.Path:
    """Un checkout de las herramientas de antes (v1): registro, dos secciones cifradas para la identidad vieja,
    una plantilla y huellas. Versionado en git. Sin valores en claro en disco al acabar."""
    raiz.mkdir(parents=True)
    (raiz / "ops").mkdir()
    (raiz / "ops/vault-mapa.yaml").write_text(MAPA_V1, encoding="utf-8")
    (raiz / "services/app").mkdir(parents=True)
    (raiz / "services/app/.env.template").write_text("APP_TOKEN={}\nOTRA=fija\n", encoding="utf-8")
    (raiz / "vault/huellas.json").parent.mkdir(parents=True, exist_ok=True)
    (raiz / "vault/huellas.json").write_text('{"version": 1, "pimienta": "00000000", "secretos": {}, "agujas": {}}\n',
                                            encoding="utf-8")
    (raiz / ".sops.yaml").write_text(f"creation_rules:\n  - age: {publica_vieja}\n", encoding="utf-8")
    cifrar(raiz, "vault/sops/services.sops.env", "dotenv", f"APP_TOKEN={SENTINELA}\nOTRA_CLAVE=otro-{SENTINELA}\n")
    if con_infra:
        cifrar(raiz, "vault/sops/infrastructure.sops.yaml", "yaml", f"tls_key: {VALOR_SECCION_INFRA}\n")
    for rel, texto in (extra or {}).items():
        (raiz / rel).parent.mkdir(parents=True, exist_ok=True)
        (raiz / rel).write_text(texto, encoding="utf-8")
    git(raiz, "init", "-q", "-b", "main")
    git(raiz, "add", "-A")
    git(raiz, "commit", "-q", "-m", "v1: datos de juguete")
    return raiz


def cifrar(raiz: pathlib.Path, rel: str, tipo: str, texto: str) -> None:
    """Cifra un texto de juguete. El claro entra por stdin de sops: nunca toca el disco."""
    ruta = raiz / rel
    ruta.parent.mkdir(parents=True, exist_ok=True)
    r = sops(raiz, ["--encrypt", "--input-type", tipo, "--output-type", tipo, "--filename-override", rel,
                    "/dev/stdin"], entrada=texto.encode())
    assert r.returncode == 0, r.stderr[:200]
    ruta.write_bytes(r.stdout)


def clave_de_datos(ruta: pathlib.Path, identidad_archivo: pathlib.Path) -> bytes:
    """La clave de datos de un fichero cifrado, descifrada con una identidad (age), para ver si cambió.
    Solo sirve para dotenv (la entrada del primer destinatario)."""
    t = ruta.read_text(encoding="utf-8")
    enc = next(l.split("=", 1)[1] for l in t.splitlines() if l.startswith("sops_age__list_0__map_enc="))
    r = subprocess.run(["age", "-d", "-i", str(identidad_archivo)], input=enc.replace("\\n", "\n").encode(),
                       capture_output=True, timeout=60)
    assert r.returncode == 0
    return r.stdout
