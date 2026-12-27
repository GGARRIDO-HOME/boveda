"""Una variable declarada sin valor no se pega a la anterior.

Compose apunta en `.Config.Env` solo el nombre, sin «=», de las variables que declara y nadie define. El guion leía la
lista por líneas, el nombre acababa dentro del valor anterior y «Comprobar los destinos» daba DISTINTO sobre un proceso
correcto."""
import base64
import json
import os
import subprocess

from boveda.motor.verificacion import vivo

ENTORNO = ["TOKEN=valor-sintetico", "SIN_DEFINIR", "VACIA=", "PEM=linea1\nlinea2", "CON_IGUAL=a=b"]


def _entorno_del_guion(tmp_path):
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\n"
                      'case "$*" in\n'
                      "  ps*) echo app;;\n"
                      f"  *json*Config.Env*) cat {tmp_path}/env.json;;\n"
                      f"  *Config.Env*) cat {tmp_path}/env.txt;;\n"
                      "  *) echo;;\n"
                      "esac\n")
    docker.chmod(0o755)
    (tmp_path / "env.json").write_text(json.dumps(ENTORNO) + "\n")
    (tmp_path / "env.txt").write_text("\n".join(ENTORNO) + "\n\n")
    r = subprocess.run(["sh"], input=vivo.SCRIPT, capture_output=True, text=True, timeout=30,
                       env=dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}"))
    bloque = r.stdout.split("###ENV\n", 1)[1].split("###", 1)[0]
    filas = [linea.split("\t") for linea in bloque.splitlines()]
    return {k: base64.b64decode(v).decode() for _c, k, v in filas}


def test_una_variable_sin_valor_no_se_pega_a_la_anterior(tmp_path):
    assert _entorno_del_guion(tmp_path) == {"TOKEN": "valor-sintetico", "VACIA": "", "PEM": "linea1\nlinea2",
                                            "CON_IGUAL": "a=b"}
