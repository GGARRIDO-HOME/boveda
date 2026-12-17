"""PARIDAD DE CONTENIDO del escritor (paso 10.9): los guiones viejos y las operaciones nuevas, sobre copias
idénticas del taller, tienen que dejar los MISMOS ficheros, modos y valores al acabar.

Tres caminos, cada uno en su propia copia del juguete (`orden_fakes.Banco`):
  · `guion`:     el escritor viejo, el guion de las herramientas de antes (`tests/referencia_escritores.py`), por `Local`.
  · `ops_local`: el escritor nuevo (operaciones) por `Local`, que ejecuta los MISMOS guiones de la orden forzada.
  · `ops_orden`: el escritor nuevo por la orden forzada de verdad: `Orden` → ssh falso → envoltorio →
                 `pct` falso (que ejecuta en local) con el envoltorio leyendo su configuración.

No se mide el rastro de órdenes (las órdenes cambian a propósito). Se mide el contenido.
Ningún caso toca un nodo, un CT ni un servicio real: son binarios falsos y directorios temporales.
"""
import os
import pathlib
import re
import stat
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import referencia_escritores as ref                     # noqa: E402
from orden_fakes import Banco                           # noqa: E402

from boveda.conectores import operaciones as op         # noqa: E402
from boveda.conectores.local import Local               # noqa: E402
from boveda.motor import datos, escritores as E        # noqa: E402

VALOR_RARO = 'tk "uno" \'dos\' a=b $HOME x`y`'
PEM = "-----BEGIN PRIVATE KEY-----\nQUJD\nREVG\n-----END PRIVATE KEY-----"
TOPO = datos.Topologia(nodo_por_defecto="nodo1", nodos={}, vms=frozenset(), hosts=frozenset())

# Un fake de psql que guarda cada columna en un fichero de la base de juguete. Lo llaman `su` (el guion
# viejo) o `runuser` (el nuevo): los dos acaban en `psql`.
PSQL = r'''#!__PY__
import hashlib, os, re, sys
db = "__DB__"
args = sys.argv[1:]
sql = args[args.index("-c") + 1] if "-c" in args else (args[args.index("-tAc") + 1] if "-tAc" in args else None)
if sql is None:
    sys.exit(1)
m = re.match(r"UPDATE (\S+) SET (\w+) = pg_read_file\('([^']+)'\) WHERE (.+?)( RETURNING.*)?$", sql)
if m:
    rel, col, ruta, cond = m.group(1), m.group(2), m.group(3), m.group(4)
    cond = re.split(r" AND \(", cond)[0]          # la cuenta de filas del WHERE no forma parte de la clave
    if not os.path.isfile(ruta):
        sys.stderr.write("ERROR: no se pudo leer el fichero\n")
        sys.exit(1)
    valor = open(ruta, "rb").read()
    clave = re.sub(r"\W", "_", re.sub(r"\s+", "", rel + "." + col + "." + cond))
    open(os.path.join(db, clave), "wb").write(valor)
    if m.group(5):
        print(hashlib.sha256(valor).hexdigest())
    sys.exit(0)
m = re.match(r"SELECT (\w+) FROM (\S+) WHERE (.+)$", sql)
if m:
    clave = re.sub(r"\W", "_", re.sub(r"\s+", "", m.group(2) + "." + m.group(1) + "." + m.group(3)))
    p = os.path.join(db, clave)
    if os.path.isfile(p):
        print(open(p, "rb").read().decode())
    sys.exit(0)
sys.exit(1)
'''

SU = r'''#!__PY__
import os, sys
args = sys.argv[1:]
cmd = args[args.index("-c") + 1]
os.execvp("sh", ["sh", "-c", cmd])
'''

RUNUSER = r'''#!__PY__
import os, sys
args = sys.argv[1:]
psql = args[args.index("psql") + 0:]
os.execvp("psql", psql)
'''

CASOS = [
    dict(id="fichero", formato="fichero", ruta="opt/app/token", inicial=None, valor=VALOR_RARO),
    dict(id="fichero_existente", formato="fichero", ruta="opt/app/token", inicial=b"viejo\n", valor="nuevo"),
    dict(id="pem", formato="pem", ruta="opt/app/cert.pem", inicial=b"viejo", valor=PEM + "\n"),
    dict(id="env_linea", formato="env_linea", ruta="opt/app/.env", clave="TOKEN",
         inicial=b"A=1\nTOKEN=viejo\nB=2\n", valor="TOKEN=" + VALOR_RARO),
    dict(id="env_ml", formato="env_ml", ruta="opt/app/ml.env", clave="KEY",
         inicial=b'X=1\nKEY="viejo"\n', valor=PEM + "\n"),
    dict(id="yaml", formato="yaml", ruta="opt/app/conf.yaml", clave="password",
         inicial=b"# c\nusers:\n  name: admin\n  password: viejo   \notra: 1\n", valor="N$u'e\"vo"),
    dict(id="yaml_seccion", formato="yaml", ruta="opt/app/pve.yml", clave="token_value", seccion="nodo2",
         inicial=b"nodo1:\n  token_value: A\nnodo2:\n  token_value: B\n", valor="NUEVO"),
    dict(id="yaml_lista", formato="yaml_lista", ruta="opt/app/traefik.yml", clave="admin",
         inicial=b'http:\n  - "admin:viejo"\n  - "otro:x"\n', valor="admin:$apr1$nuevo$abc"),
    dict(id="php", formato="php", ruta="var/www/config.php", clave="dbpass",
         inicial=b"<?php\n'dbpass' => 'old',\n", valor="Nu3va"),
    dict(id="php_cfg", formato="php", ruta="var/www/config.php", clave="dbpass",
         inicial=b"<?php\n$CFG->dbpass = 'old';\n", valor="Nu3va"),
    dict(id="php_dentro", formato="php", ruta="var/www/config.php", clave="dbpass", dentro="nextcloud_app",
         inicial=b"<?php\n'dbpass' => 'old',\n", valor="Nu3va"),
    dict(id="postfix_sasl", formato="postfix_sasl", ruta="etc/postfix/sasl_passwd",
         inicial=b"[smtp.x]:587 user:viejo\n", valor="nueva"),
    dict(id="postgres_fila", formato="postgres_fila", ruta="dashboard_v2",
         clave="public.paneles.valor:id=1", inicial=None, valor="tok"),
]


def _modo_de(caso):
    """El modo que la configuración del nodo tiene para la ruta: el que fija el formato, o «-» (no lo toca)."""
    return "0600" if caso["formato"] in E.formatos.FIJA_MODO else "-"


def _preparar(banco: Banco, caso):
    """El juguete: el fichero inicial, la configuración de la orden con esa ruta, y el fake de la base."""
    ruta = banco.p(caso["ruta"])
    if caso["formato"] not in ("postgres_fila",):
        pathlib.Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        if caso["inicial"] is not None:
            pathlib.Path(ruta).write_bytes(caso["inicial"])
            pathlib.Path(ruta).chmod(0o600)  # un secreto de root: sin escritura para grupo ni otros (N4)
    cfg = banco.cfg
    if caso["formato"] == "postfix_sasl":
        cfg["nodo_ficheros"][ruta] = _modo_de(caso)
        cfg["postfix_mapa"] = ruta
    elif caso.get("dentro"):
        cfg["cts"]["201"]["contenedores"].setdefault(caso["dentro"], {})[ruta] = _modo_de(caso)
    elif caso["formato"] != "postgres_fila":
        cfg["cts"]["201"]["ficheros"][ruta] = _modo_de(caso)
    banco.escribir_config()
    # la fila de Postgres: la base de juguete, con su fila inicial
    db = banco.raiz / "db"
    db.mkdir(exist_ok=True)
    banco.db = db
    for nombre, cuerpo in (("su", SU), ("runuser", RUNUSER), ("psql", PSQL)):
        f = banco.bin / nombre
        # El envoltorio no pasa el entorno: la base del fake va escrita en el propio fake.
        f.write_text(cuerpo.replace("__PY__", sys.executable).replace("__DB__", str(db)))
        f.chmod(0o755)


def _correr(camino, banco: Banco, caso, monkeypatch):
    monkeypatch.setenv("PATH", f"{banco.bin}:{os.environ['PATH']}")
    ruta = caso["ruta"] if caso["formato"] == "postgres_fila" else banco.p(caso["ruta"])
    ct = "nodo1" if caso["formato"] == "postfix_sasl" else "201"
    if camino == "guion":
        r = ref.escribir_viejo(Local(), ct, caso["formato"], ruta, caso["valor"],
                               caso.get("clave"), caso.get("dentro"), caso.get("seccion"))
        return r.ok, r.huella, r.motivo
    if camino == "ops_local":
        conector = Local()
    else:
        conector = op.Orden({"nodo1": op.Conexion(host="nodo1", clave=banco.raiz / "clave",
                                                known_hosts=banco.raiz / "known", ssh=str(banco.ssh_falso()))},
                            TOPO)
    r = E.escribir_resultado(ct, caso["formato"], ruta, caso["valor"], caso.get("clave"),
                             caso.get("dentro"), caso.get("seccion"), conector=conector)
    return r.ok, r.huella, r.motivo


def _estado(banco: Banco, caso):
    """Lo que queda: el contenido del fichero, su modo, y en Postgres el valor de la columna."""
    if caso["formato"] == "postgres_fila":
        clave = re.sub(r"\W", "_", "public.paneles.valor.id=1")     # la misma clave que el fake de psql
        p = banco.db / clave
        return {"valor_db": p.read_bytes() if p.exists() else None}
    ruta = pathlib.Path(banco.p(caso["ruta"]))
    if not ruta.exists():
        return {"fichero": None}
    return {"fichero": ruta.read_bytes(), "modo": stat.S_IMODE(ruta.stat().st_mode)}


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c["id"])
def test_paridad_de_contenido(caso, tmp_path, monkeypatch):
    resultados = {}
    for camino in ("guion", "ops_local", "ops_orden"):
        (tmp_path / camino).mkdir(mode=0o755)               # la configuración no puede estar en un directorio ajeno
        banco = Banco(tmp_path / camino)
        _preparar(banco, caso)
        ok, huella, motivo = _correr(camino, banco, caso, monkeypatch)
        resultados[camino] = (ok, _estado(banco, caso), huella, motivo)
        assert ok, f"{camino} no escribió: {motivo}"
    # El camino nuevo deja lo mismo que el viejo, por los dos transportes.
    assert resultados["ops_local"][:2] == resultados["guion"][:2], (caso["id"], resultados)
    assert resultados["ops_orden"][:2] == resultados["guion"][:2], (caso["id"], resultados)
    # Y la huella de valor que reporta es la del valor, igual que el viejo.
    assert resultados["ops_orden"][2] == resultados["guion"][2]


# 0.7.3: los formatos de clave no tienen guion viejo con el que compararse; sus pruebas están en test_073_claves.py.
SIN_GUION_VIEJO = {"clave_ssh", "wireguard", "wireguard_par", "authorized_keys", "authorized_keys_anadir"}


def test_los_casos_cubren_todos_los_formatos():
    assert {c["formato"] for c in CASOS} == set(E.FORMATOS) - SIN_GUION_VIEJO


# ── diferencias DECLARADAS con el guion viejo (tabla de paridad del PR) ──────
# Cada caso es un fichero y un valor donde el camino nuevo hace algo distinto a propósito. El test corre el
# guion viejo y el escritor nuevo sobre la misma copia y comprueba lo que se dice en la tabla.

DIFERENCIAS = [
    dict(id="yaml_valor_que_necesita_comillas", formato="yaml", clave="k",
         inicial=b"k: viejo\n", valor="#x", viejo="k: #x\n", nuevo="k: '#x'\n"),
    dict(id="yaml_conserva_comentario", formato="yaml", clave="k",
         inicial=b"k: viejo   # de la clave\n", valor="nuevo", viejo="k: nuevo\n", nuevo="k: nuevo   # de la clave\n"),
    dict(id="yaml_conserva_comillas", formato="yaml", clave="k",
         inicial=b'k: "viejo"\n', valor="nuevo", viejo="k: nuevo\n", nuevo='k: "nuevo"\n'),
    dict(id="yaml_numero_como_cadena", formato="yaml", clave="k",
         inicial=b"k: viejo\n", valor="123", viejo="k: 123\n", nuevo="k: '123'\n"),
    dict(id="php_valor_actual_con_comilla_escapada", formato="php", clave="dbpass",
         inicial=b"'dbpass' => 'a\\'b',\n", valor="Nu3va", viejo=None, nuevo="'dbpass' => 'Nu3va',\n"),
    dict(id="postfix_linea_comentada_primera", formato="postfix_sasl",
         inicial=b"# relay:x y\n[smtp.ejemplo]:587 usuario:vieja\n", valor="nueva",
         viejo=None, nuevo="# relay:x y\n[smtp.ejemplo]:587 usuario:nueva\n"),
]


@pytest.mark.parametrize("caso", DIFERENCIAS, ids=lambda c: c["id"])
def test_diferencias_declaradas_con_el_guion_viejo(caso, tmp_path, monkeypatch):
    banco = Banco(tmp_path)
    monkeypatch.setenv("PATH", f"{banco.bin}:{os.environ['PATH']}")     # postmap y systemctl de juguete
    ruta = pathlib.Path(banco.p("opt/app/fichero"))
    ruta.write_bytes(caso["inicial"])
    ct = "nodo1" if caso["formato"] == "postfix_sasl" else "201"
    if caso.get("viejo") is not None:
        ref.escribir_viejo(Local(), ct, caso["formato"], str(ruta), caso["valor"], caso.get("clave"))
        assert ruta.read_text() == caso["viejo"], "el guion viejo hacía esto"
        ruta.write_bytes(caso["inicial"])
        ruta.chmod(0o600)
    r = E.escribir_resultado(ct, caso["formato"], str(ruta), caso["valor"], caso.get("clave"), conector=Local())
    assert r.ok, r.motivo
    assert ruta.read_text() == caso["nuevo"]
