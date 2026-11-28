"""Ensayo de un destino (boveda.motor.localizar), por operaciones de solo lectura. El destino es un doble
(`Lector`) que sirve los ficheros de mentira del disco, las consultas de Postgres y los fallos que se le pidan,
y anota cada llamada. Ningún caso llega a ssh: los hostiles se rechazan antes de tocar el destino."""
import json
import os
import subprocess
import sys

import pytest

import pathlib

from boveda.conectores import operaciones as op
from boveda.motor import localizar as L

SECRETO = "SUPERSECRETO-de-prueba-9123"


def _sh(script):
    return subprocess.run(["sh", "-s"], input=script, capture_output=True, text=True)


class Lector(op.Operaciones):
    """El destino de mentira: `leer` sirve ficheros del disco; `postgres_estado` devuelve `pg`; cada llamada
    queda anotada. `fallar` = operación -> excepción que lanza."""

    def __init__(self, pg=(0, 0), dentro=None, fallar=None, respuesta_pg=None):
        self.llamadas = []
        self.pg = pg
        self.dentro = dentro or {}
        self.fallar = fallar or {}
        self.respuesta_pg = respuesta_pg

    def lugar(self, ct):
        return op.Lugar("nodo1", str(ct))

    def _correr(self, lugar, opn, args, entrada, tope):
        self.llamadas.append((opn, list(args)))
        if opn in self.fallar:
            raise self.fallar[opn]
        if opn == "leer":
            ruta = pathlib.Path(args[0])
            if not ruta.is_file():
                raise op.NoExiste("no existe")
            return ruta.read_bytes()
        if opn == "leer_dentro":
            if (args[0], args[1]) not in self.dentro:
                raise op.NoExiste("no existe dentro")
            return self.dentro[(args[0], args[1])]
        if opn == "postgres_estado":
            if self.respuesta_pg is not None:
                return self.respuesta_pg
            return f"{self.pg[0]}|{self.pg[1]}\n".encode()
        raise AssertionError(f"operación no prevista: {opn}")

    def postgres_estado(self, lugar, base, relacion, columna, condicion):
        return op.Operaciones.postgres_estado(self, lugar, base, relacion, columna, condicion)


LocalTodo = Lector


@pytest.fixture
def fich(tmp_path):
    f = {}
    f["env"] = tmp_path / "app.env"
    f["env"].write_text(f"DB_PASSWORD={SECRETO}\nOTRO=1\n")
    f["yaml"] = tmp_path / "pve.yml"
    f["yaml"].write_text("services:\n  api:\n    token: abc123\nweb:\n  token: zz\n")
    f["lista"] = tmp_path / "lista.yml"
    f["lista"].write_text("valores:\n  - \"token: viejo\"\n  - otro: 1\n")
    f["php"] = tmp_path / "config.php"
    f["php"].write_text("<?php\n$cfg = [\n  'dbpass' => 'clave-php-larga',\n];\n$CFG->pw = 'otra';\n")
    f["ml"] = tmp_path / "jwt.env"
    f["ml"].write_text("DB=1\nJWT_KEY=\"-----BEGIN\\nAAA\\n-----\"\n")
    f["pem"] = tmp_path / "clave.pem"
    f["pem"].write_text("-----BEGIN-----\nAAAA\n-----END-----\n")
    f["sasl"] = tmp_path / "sasl_passwd"
    f["sasl"].write_text("[smtp.ejemplo]:587 usuario:contrasena-vieja\n")
    return f


def _ensayo(d, conector=None):
    return L.ensayar(d, conector or LocalTodo())


# ── un caso por formato ──────────────────────────────────────────────────────

def test_fichero_entero_existente_y_nuevo(fich, tmp_path):
    r = _ensayo({"ct": "201", "formato": "fichero", "fichero": str(fich["pem"])})
    assert r["ok"] and r["accion"] == "reemplazar" and r["unidad"] == "bytes"
    assert r["longitud"] == len(fich["pem"].read_bytes())
    r = _ensayo({"ct": "201", "formato": "fichero", "fichero": str(tmp_path / "nuevo.txt")})
    assert r["ok"] and r["accion"] == "crear" and "se crea" in r["texto"]


def test_pem_reemplaza_entero(fich):
    r = _ensayo({"ct": "201", "formato": "pem", "fichero": str(fich["pem"])})
    assert r["ok"] and r["accion"] == "reemplazar"
    assert fich["pem"].read_text().startswith("-----BEGIN")          # no escribe


def test_env_linea_de_un_servicio(fich, tmp_path, monkeypatch):
    datos = tmp_path / "datos"
    (datos / "ops").mkdir(parents=True)
    (datos / "ops" / "vault-mapa.yaml").write_text(
        f"despliegues:\n  app:\n    ct: 201\n    env: {fich['env']}\n")
    monkeypatch.setenv("BOVEDA_DATOS", str(datos))
    r = _ensayo({"ct": "201", "servicio": "app", "var": "DB_PASSWORD"})
    assert r["ok"] and r["accion"] == "parchear" and r["linea"] == 1
    assert r["longitud"] == len(SECRETO) and r["clave"] == "DB_PASSWORD"
    assert "DB_PASSWORD=•••• (%d caracteres)" % len(SECRETO) in r["texto"]
    r = _ensayo({"ct": "201", "servicio": "app", "var": "NUEVA"})
    assert r["ok"] and r["accion"] == "anadir"
    with pytest.raises(L.Rechazado, match="vive en el CT 201"):
        _ensayo({"ct": "202", "servicio": "app", "var": "OTRO"})


def test_yaml_con_seccion(fich):
    r = _ensayo({"ct": "201", "formato": "yaml", "fichero": str(fich["yaml"]), "clave": "token",
                 "seccion": "web"})
    assert r["ok"] and r["accion"] == "parchear" and r["linea"] == 5 and r["longitud"] == 2
    r = _ensayo({"ct": "201", "formato": "yaml", "fichero": str(fich["yaml"]), "clave": "token",
                 "seccion": "services"})
    assert r["ok"] and r["linea"] == 3 and r["longitud"] == 6          # dentro de la sección, no la otra
    r = _ensayo({"ct": "201", "formato": "yaml", "fichero": str(fich["yaml"]), "clave": "token",
                 "seccion": "nada"})
    assert not r["ok"] and r["motivo"].startswith("no hay la sección nada")
    r = _ensayo({"ct": "201", "formato": "yaml", "fichero": str(fich["yaml"]), "clave": "falta"})
    assert not r["ok"] and "no hay la clave falta" in r["motivo"]


def test_yaml_lista_php_env_ml_postfix(fich):
    r = _ensayo({"ct": "201", "formato": "yaml_lista", "fichero": str(fich["lista"]), "clave": "token"})
    assert r["ok"] and r["linea"] == 2 and r["longitud"] == 5
    r = _ensayo({"ct": "201", "formato": "php", "fichero": str(fich["php"]), "clave": "dbpass"})
    assert r["ok"] and r["accion"] == "parchear" and r["longitud"] == len("clave-php-larga")
    r = _ensayo({"ct": "201", "formato": "php", "fichero": str(fich["php"]), "clave": "pw"})
    assert r["ok"] and r["linea"] == 5 and r["longitud"] == 4
    r = _ensayo({"ct": "201", "formato": "env_ml", "fichero": str(fich["ml"]), "clave": "JWT_KEY"})
    assert r["ok"] and r["linea"] == 2 and r["longitud"] == len("-----BEGIN\nAAA\n-----")
    r = _ensayo({"ct": "nodo1", "formato": "postfix_sasl", "fichero": str(fich["sasl"])})
    assert r["ok"] and r["accion"] == "parchear" and r["longitud"] == len("contrasena-vieja")
    r = _ensayo({"ct": "nodo1", "formato": "postfix_sasl", "fichero": str(fich["env"])})
    assert not r["ok"] and "formato" in r["motivo"]


def test_nada_del_valor_sale_en_la_respuesta(fich):
    r = _ensayo({"ct": "201", "formato": "yaml", "fichero": str(fich["yaml"]), "clave": "token"})
    assert "abc123" not in json.dumps(r)
    r = _ensayo({"ct": "201", "formato": "fichero", "fichero": str(fich["env"])})
    assert SECRETO not in json.dumps(r)            # ni siquiera el tamaño va con el contenido


def test_postgres_fila_consulta_solo_filas_y_longitud():
    g = Lector(pg=(1, 12))
    r = L.ensayar({"ct": "201", "formato": "postgres_fila", "fichero": "dashboard_v2",
                   "clave": "tabla.col:id=2"}, g)
    assert r["ok"] and r["accion"] == "fila" and r["filas"] == 1 and r["longitud"] == 12
    assert g.llamadas == [("postgres_estado", ["dashboard_v2", "tabla", "col", "id=2"])]
    g = Lector(pg=(0, 0))
    r = L.ensayar({"ct": "201", "formato": "postgres_fila", "fichero": "x", "clave": "tabla.col:id=9"}, g)
    assert not r["ok"] and "ninguna fila" in r["motivo"]
    g = Lector(pg=(3, 4))
    r = L.ensayar({"ct": "201", "formato": "postgres_fila", "fichero": "x", "clave": "tabla.col:id=9"}, g)
    assert r["ok"] and "ATENCIÓN: 3 filas" in r["texto"]


def test_dentro_de_un_contenedor_solo_lee():
    g = Lector(dentro={("app_web", "/etc/x.key"): b"clave"})
    r = L.ensayar({"ct": "201", "formato": "fichero", "fichero": "/etc/x.key", "dentro": "app_web"}, g)
    assert g.llamadas == [("leer_dentro", ["app_web", "/etc/x.key"])]         # ninguna operación escribe
    assert r["ok"] and r["accion"] == "reemplazar" and r["longitud"] == 5


def test_destino_caido_no_es_que_el_fichero_no_exista():
    g = Lector(fallar={"leer_dentro": op.FalloComando("docker caído")})
    r = L.ensayar({"ct": "201", "formato": "fichero", "fichero": "/x/y", "dentro": "app_web"}, g)
    assert not r["ok"] and "no respondió" in r["motivo"]


# ── entradas hostiles: no llegan al conector ─────────────────────────────────

HOSTILES = [
    {"ct": "201; rm -rf /", "formato": "fichero", "fichero": "/tmp/x"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/x;id"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/$(id)"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/a b"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/'x'"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/`id`"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/../../etc/shadow"},
    {"ct": "201", "formato": "fichero", "fichero": "relativa"},
    {"ct": "201", "formato": "yaml", "fichero": "/tmp/y.yml", "clave": "a'b"},
    {"ct": "201", "formato": "yaml", "fichero": "/tmp/y.yml", "clave": "a\"b"},
    {"ct": "201", "formato": "yaml", "fichero": "/tmp/y.yml", "clave": "a", "seccion": "../x"},
    {"ct": "201", "formato": "yaml", "fichero": "/tmp/y.yml", "clave": "a", "seccion": "x y"},
    {"ct": "201", "formato": "postgres_fila", "fichero": "dashboard_v2", "clave": "t.c:id=2 OR 1=1"},
    {"ct": "201", "formato": "postgres_fila", "fichero": "dashboard_v2", "clave": "t.c:id=2--"},
    {"ct": "201", "formato": "postgres_fila", "fichero": "db;drop", "clave": "t.c:id=2"},
    {"ct": "201", "formato": "bogus", "fichero": "/tmp/x"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/x", "extra": "x"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/x", "modo": "0999"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/x", "modo": 600},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/x", "dentro": "a b"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/x", "clave": "algo"},
    {"ct": "201", "formato": "yaml", "fichero": "/tmp/y", "clave": "a", "seccion": "s", "var": "b"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/x" + "a" * 300},
    {"ct": True, "formato": "fichero", "fichero": "/tmp/x"},
    {"ct": ["201"], "formato": "fichero", "fichero": "/tmp/x"},
    {"ct": "201", "formato": "fichero", "fichero": "/tmp/x", "seccion": "s"},
    {"ct": "201", "var": "A", "fichero": "/tmp/x"},
    {"ct": "201", "servicio": "app", "var": "A", "fichero": "/tmp/x"},
    {"ct": "201", "servicio": "../app", "var": "A"},
    "no es un objeto",
    None,
]


@pytest.mark.parametrize("destino", HOSTILES, ids=lambda d: repr(d)[:50])
def test_entrada_hostil_se_rechaza_sin_llegar_al_destino(destino):
    c = LocalTodo()
    with pytest.raises(L.Rechazado):
        L.ensayar(destino, c)
    assert c.llamadas == []


def test_el_cli_rechaza_sin_ssh_y_con_codigo_2(tmp_path):
    env = {**os.environ, "BOVEDA_DATOS": str(tmp_path)}
    for entrada in ("no json", '{"ct": "201; id", "formato": "fichero", "fichero": "/x"}', "[]"):
        r = subprocess.run([sys.executable, "-I", "-B", "-m", "boveda.motor.localizar"], input=entrada,
                           capture_output=True, text=True, env=env, cwd=tmp_path)
        assert r.returncode == 2, r.stdout + r.stderr
        assert json.loads(r.stdout)["ok"] is False


# ── lo que vuelve del destino es entrada no confiable ────────────────────────

@pytest.mark.parametrize("salida", [
    b"1|x\n", b"rm -rf /\n", b"1|2|3\n", b"-1|2\n", b"",
], ids=lambda s: repr(s)[:30])
def test_consulta_de_postgres_mal_formada_no_da_por_buena(salida):
    r = L.ensayar({"ct": "201", "formato": "postgres_fila", "fichero": "dashboard_v2", "clave": "t.c:id=2"},
                  Lector(respuesta_pg=salida))
    assert not r["ok"] and r["accion"] is None and r["motivo"]


def test_el_fallo_de_conexion_no_lleva_el_texto_del_destino():
    r = L.ensayar({"ct": "201", "formato": "fichero", "fichero": "/tmp/x"},
                  Lector(fallar={"leer": op.ErrorConexion("ssh a nodo1 falló")}))
    assert not r["ok"] and "ssh a nodo1 falló" in r["motivo"]
    assert "secreto.internal" not in json.dumps(r)


def test_formato_none_necesita_servicio_y_registro(tmp_path, monkeypatch):
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))          # sin mapa: no hay registro
    with pytest.raises(L.Rechazado, match="no se pudo leer el registro"):
        L.ensayar({"ct": "201", "servicio": "app", "var": "A"}, LocalTodo())


def test_dueno_solo_en_fichero_entero_y_con_nombre_de_sistema():
    with pytest.raises(L.Rechazado, match="dueno solo vale"):
        L.validar({"ct": "202", "formato": "php", "fichero": "/x/y.php", "clave": "db_pass", "dueno": "app"})
    with pytest.raises(L.Rechazado, match="dueno: un usuario"):
        L.validar({"ct": "202", "formato": "fichero", "fichero": "/x/y.env", "dueno": "Root;id"})
    d = L.validar({"ct": "202", "formato": "pem", "fichero": "/x/k.pem", "dueno": "app", "modo": "0400"})
    assert d.dueno == "app" and d.modo == "0400"
