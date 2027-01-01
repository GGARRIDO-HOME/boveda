"""0.9.12: qué dice de verdad la comprobación de los destinos.

En la bóveda de verdad, el Resumen decía «encontró diferencias: 85 de 99 bien» y marcaba seis máquinas «revisar»,
cuando las 14 filas que no eran «OK» eran destinos que no se pueden comprobar desde aquí (n/d) o máquinas apagadas.
Y la única diferencia de verdad, un fichero suelto (el token del CI, cambiado en su máquina), no salía: la web no
leía esa parte de la salida.
"""
import re

import pytest

from boveda import app as A
from boveda.motor import interpretes as I
from boveda.motor.contrato import Resultado

SALIDA = """\
  comparando por huella HMAC, sin clave
  ── CT201
    OK      API_TOKEN                  3f2a…
    n/d     ADMIN                      'admin_apr1' no está en el vault (¿falta la clave 'infra'?)
    n/d     tabla.columna:id=2 formato 'postgres_fila' sin comprobador
  \x1b[31m203: SIN RESPUESTA\x1b[0m — 1 destino(s) sin comprobar
────────────────────────────────────────────────────────────────────────
  variables de .env: coinciden 1 · DISTINTOS 0 · no aplicables 2  (de 3)
────────────────────────────────────────────────────────────────────────
  Destinos que son un fichero suelto
────────────────────────────────────────────────────────────────────────
  ── 201
    BLOQUEADO  cert_key                 falta clave 'infra'  /opt/tienda/cert.key
    OK        notas_token                abcd  /opt/notas/token
  ── 202
    DISTINTO  ci_token                   fichero=aaaa vault=bbbb
              /opt/notas/gh-token
  ── nodo1
    SIN RESPUESTA no se pudo leer el guest copias
────────────────────────────────────────────────────────────────────────
  Destinos de escritura manual — este sistema no los comprueba
────────────────────────────────────────────────────────────────────────
    MANUAL    smtp_clave                 ct 202 · manual_occ
              config.php (clave mail_smtppassword)
  ficheros: 1 coinciden · 1 DISTINTOS · 0 no existen · 1 sin clave para comprobar · 1 de escritura manual
"""


def test_el_interprete_lee_los_ficheros_sueltos_y_los_manuales():
    filas = {(f["ct"], f["var"], f["estado"], f["tipo"]) for f in I.verificar(SALIDA)}
    assert filas == {
        ("201", "API_TOKEN", "OK", "env"), ("201", "ADMIN", "n/d", "env"),
        ("201", "tabla.columna:id=2", "n/d", "env"), ("203", "—", "SIN RESPUESTA", "env"),
        ("201", "cert_key", "BLOQUEADO", "fichero"), ("201", "notas_token", "OK", "fichero"),
        ("202", "ci_token", "DISTINTO", "fichero"), ("copias", "—", "SIN RESPUESTA", "fichero"),
        ("202", "smtp_clave", "MANUAL", "manual")}


def test_el_veredicto_separa_diferencias_de_lo_que_no_se_puede_mirar():
    v = A.veredicto_verificacion(False, I.verificar(SALIDA))
    assert [f["var"] for f in v["graves"]] == ["ci_token"]
    assert {f["ct"] for f in v["sin_respuesta"]} == {"203", "copias"}
    assert v["no_comprobables"] == 4 and v["bien"] == 2 and not v["rara"] and not v["cuadra"]
    solo_nd = [f for f in I.verificar(SALIDA) if f["estado"] in ("OK", "n/d", "BLOQUEADO", "MANUAL")]
    assert A.veredicto_verificacion(True, solo_nd)["cuadra"]
    rara = A.veredicto_verificacion(False, solo_nd)
    assert rara["rara"] and not rara["cuadra"], "salió mal sin decir dónde: no se da por buena"


def _veredicto(html, clase=None):
    """La línea de estado del Resumen y su detalle."""
    m = re.search(r'<div class="caja linea-estado est-([a-z]+)" id="estado">(.*?)</strong>', html, re.S)
    assert m, "sin la línea de estado"
    assert clase is None or m.group(1) == clase, m.group(1)
    d = re.search(r'id="comparado-detalle">(.*?)</p>', html, re.S)
    return re.sub(r"<[^>]+>", "", m.group(2) + (d.group(1) if d else ""))


def _con(doble, monkeypatch, ok, filas):
    monkeypatch.setattr(doble, "verificar", lambda secreto=None, recien=False, ct=None: (
        Resultado(0 if ok else 1, ""), [f for f in filas if ct is None or f["ct"] == str(ct)]))


ND = [{"ct": "201", "var": "API_TOKEN", "estado": "OK", "tipo": "env"},
      {"ct": "201", "var": "DB_PASSWORD", "estado": "n/d", "tipo": "env"},
      {"ct": "202", "var": "cert_key", "estado": "BLOQUEADO", "tipo": "fichero"}]


def test_lo_que_no_se_puede_comprobar_no_es_una_diferencia(abierto, doble, monkeypatch):
    _con(doble, monkeypatch, True, ND)
    doble.solo_ct = {}
    abierto.post("/salud/verificar")
    html = abierto.get("/").get_data(as_text=True)
    assert "por decidir" not in html and "tiene otro valor" not in html
    p = _veredicto(html, "ok")
    assert "tienen lo que dice la bóveda" in p and "1 de 3 destinos, bien" in p and "2 no se pueden mirar desde aquí" in p
    assert 'data-ayuda="ayuda-inicio-no-comprobables"' in html
    assert "revisar" not in re.search(r"Equipos.*?</a>", html, re.S).group(0), "ninguna máquina pasa a «revisar» por lo que no se puede comprobar"


def test_un_fichero_distinto_sale_en_el_resumen(abierto, doble, monkeypatch):
    _con(doble, monkeypatch, False, ND + [{"ct": "202", "var": "ci_token", "estado": "DISTINTO", "tipo": "fichero"}])
    doble.solo_ct = {}
    abierto.post("/salud/verificar")
    html = abierto.get("/").get_data(as_text=True)
    assert "CT 202: el fichero de ci_token tiene otro valor" in html and "cert_key" not in html
    assert "1 máquina con algo por decidir" in _veredicto(html, "grave")
    assert "El fichero de ci_token tiene otro valor" in abierto.get("/maquinas/202").get_data(as_text=True)


def test_una_maquina_que_no_responde_es_un_aviso_leve(abierto, doble, monkeypatch):
    _con(doble, monkeypatch, False, ND + [{"ct": "202", "var": "—", "estado": "SIN RESPUESTA", "tipo": "env"}])
    abierto.post("/salud/verificar")
    html = abierto.get("/").get_data(as_text=True)
    assert "CT 202: no contestó al mirar lo que usan sus servicios" in html
    assert "1 sin respuesta de su máquina" in _veredicto(html, "leve")


def test_si_sale_mal_sin_decir_donde_no_se_da_por_buena(abierto, doble, monkeypatch):
    _con(doble, monkeypatch, False, ND)
    abierto.post("/salud/verificar")
    html = abierto.get("/").get_data(as_text=True)
    assert "La última comparación no terminó bien" in _veredicto(html, "leve") and 'data-clave="comparacion_rara"' in html


def test_poner_al_dia_cuenta_cada_cosa_por_su_nombre(abierto, doble, monkeypatch):
    _con(doble, monkeypatch, False, ND + [{"ct": "202", "var": "—", "estado": "SIN RESPUESTA", "tipo": "env"}])
    html = abierto.post("/poner-al-dia").get_data(as_text=True)
    assert "2 máquina(s): 2 con algo por decidir (en el Resumen); 2 destino(s) no se pueden mirar desde aquí." in html


def test_el_informe_tecnico_no_llama_diferencias_a_lo_no_comprobable(abierto, doble, monkeypatch):
    _con(doble, monkeypatch, True, ND)
    abierto.post("/salud/verificar")
    html = abierto.get("/salud").get_data(as_text=True)
    assert "La última comprobación de los destinos encontró diferencias" not in html
    assert "Comprobación de los destinos: cuadró (3 filas, 1 bien, 2 no comprobables)" in html
    # con una máquina apagada la herramienta sale con error, y eso tampoco es una diferencia
    _con(doble, monkeypatch, False, ND + [{"ct": "202", "var": "—", "estado": "SIN RESPUESTA", "tipo": "env"}])
    abierto.post("/salud/verificar")
    html = abierto.get("/salud").get_data(as_text=True)
    assert "La última comprobación de los destinos encontró diferencias" not in html
    assert "Comprobación de los destinos: sin respuesta de 1 (4 filas, 1 bien, 2 no comprobables)" in html


@pytest.mark.parametrize("texto", ["revísalo y acéptalo en el Resumen, «Revisar y aceptar»"])
def test_el_aviso_de_solo_lectura_dice_donde_se_acepta(texto):
    import pathlib
    fuente = pathlib.Path(A.__file__).with_name("motor").joinpath("paquete.py").read_text(encoding="utf-8")
    assert fuente.count(texto) == 2 and "acéptalo en Salud" not in fuente
