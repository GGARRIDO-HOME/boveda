"""0.5: con nodos conectados, adoptar y buscar copias van por la orden forzada (leer_adoptar, inventario,
huellas_copias), no por `pct exec … sh -s`, que el nodo rechaza. Aquí con un transporte de juguete; la orden de
verdad la prueban tests/test_050_orden_vm.py."""
import hashlib

import pytest

from boveda.conectores import operaciones as op
from boveda.motor import adopcion as AD
from boveda.motor import copias as CO


class Falso:
    def __init__(self, ficheros=None, guests=None, casan=None, incompleto=()):
        self.ficheros = ficheros or {}
        self.guests = guests or []
        self.casan = casan or {}
        self.incompleto = set(incompleto)
        self.conexiones = {"nodo5": object()}
        self.pedidos = []

    def lugar(self, ct):
        return op.Lugar("nodo5", str(ct))

    def lugar_nodo(self, n):
        return op.Lugar(n, "nodo")

    def leer_adoptar(self, lugar, ruta):
        if ruta not in self.ficheros:
            raise op.NoExiste("no")
        return self.ficheros[ruta].encode()

    def inventario_nodo(self, nodo):
        return {"guests": self.guests, "nivel": "", "fallos": []}

    def huellas_copias(self, lugar, huellas):
        self.pedidos.append(lugar.objetivo)
        res = [(h, d) for h, d in self.casan.get(lugar.objetivo, []) if h in huellas]
        return res, lugar.objetivo not in self.incompleto


def sha(v):
    return hashlib.sha256(v.encode()).hexdigest()


@pytest.mark.parametrize("texto, esperado", [
    ('A=1\nAPI_TOKEN="abc def"\n', "abc def"), ("# API_TOKEN=no\nAPI_TOKEN='x'\n", "x"),
    ("API_TOKEN=v=con=iguales\n", "v=con=iguales"), ("OTRA=1\n", None)])
def test_valor_env_como_el_guion(texto, esperado):
    assert AD.valor_env(texto, "API_TOKEN") == esperado


def test_otros_extractores():
    assert AD.valor_php("  'secret' => 'abc',\n", "secret") == "abc"
    assert AD.valor_yaml_seccion("nodo1:\n  token: a\nnodo2:\n  token: b\n", "nodo2", "token") == "b"
    assert AD.valor_yaml_pw("user: x\npassword: \"p4ss\"\n") == "p4ss"
    assert AD.valor_yaml_apr1('basic:\n  - "admin:$2y$hash"\n') == "admin:$2y$hash"


def test_adoptar_por_la_orden(monkeypatch):
    t = Falso(ficheros={"/opt/app/.env": "API_TOKEN=valor-adoptado\n"})
    monkeypatch.setattr(AD, "_transporte_orden", lambda: t)
    assert AD.capturar_una(("api", "199", "env_key", "/opt/app/.env", "API_TOKEN", "services")) == \
        ("api", "valor-adoptado", "services", None)
    assert AD.capturar_una(("api", "199", "env_key", "/opt/otro/.env", "API_TOKEN", "services"))[3] == "NOACCESIBLE"
    assert AD.capturar_una(("api", "199", "env_key", "/opt/app/.env", "NO_ESTA", "services"))[3] == "NOENCONTRADO"
    r = AD.capturar_una(("x", "199", "docker_json", "app", "/c.json", "k", "services"))
    assert r[1] is None and "orden forzada" in r[3]


def test_buscar_copias_por_la_orden():
    guests = [{"id": "199", "tipo": "ct", "estado": "running", "permitido": True},
              {"id": "140", "tipo": "ct", "estado": "running", "permitido": False},
              {"id": "200", "tipo": "ct", "estado": "stopped", "permitido": True},
              {"id": "130", "tipo": "vm", "estado": "running", "permitido": True, "agente": "responde"},
              {"id": "100", "tipo": "vm", "estado": "running", "permitido": True, "agente": "activado"}]
    t = Falso(guests=guests, casan={"199": [(sha("secreto-uno"), "/opt/a/.env")],
                                    "nodo": [(sha("secreto-dos"), "/etc/postfix/sasl_passwd")]},
              incompleto={"130"})
    hall, sin = CO.buscar_por_orden(t, {"UNO": "secreto-uno", "DOS": "secreto-dos"})
    assert ("UNO", "CT199:/opt/a/.env") in hall and ("DOS", "nodo5 (ficheros del nodo):/etc/postfix/sasl_passwd") in hall
    assert t.pedidos == ["nodo", "199", "130"]                       # ni excluidos ni parados
    assert any("VM100" in s for s in sin) and any("VM130" in s for s in sin)
    assert not any("CT130" in s for s in sin), "una VM no se llama CT"
