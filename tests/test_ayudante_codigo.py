"""El código de instalación: un solo uso, caduca, se quema tras 5 fallos, comparación en tiempo constante,
y la consola de root que lo crea (solo sha256 guardado, impreso una vez)."""
import hashlib
import hmac
import json
import os
import re

import pytest

from ayudante_dobles import Montaje, Reloj
from boveda import ayudante as A
from boveda import ayudante_protocolo as P

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")


@pytest.fixture
def m(tmp_path):
    return Montaje(tmp_path)


def _codigo(ayu: A.Ayudante) -> str:
    return ayu.crear_codigo()


def test_el_formato_y_el_alfabeto_son_los_del_protocolo():
    for _ in range(200):
        codigo = A.generar_codigo()
        assert re.fullmatch(P.RE_CODIGO, codigo), codigo
        assert set(codigo.replace("-", "")) <= set(P.ALFABETO_CODIGO)


def test_el_codigo_se_usa_una_vez(m):
    ayu = m.ayudante()
    codigo = _codigo(ayu)
    assert ayu._comprobar_codigo({"codigo": codigo}) == {"valido": True}
    assert ayu._comprobar_codigo({"codigo": codigo}) == {"valido": False}
    assert not m.rutas.codigo.exists()


def test_solo_se_guarda_el_hash_nunca_el_codigo(m):
    ayu = m.ayudante()
    codigo = _codigo(ayu)
    en_disco = m.rutas.codigo.read_text()
    assert codigo not in en_disco and codigo.replace("-", "") not in en_disco
    datos = json.loads(en_disco)
    assert datos["sha256"] == hashlib.sha256(codigo.encode()).hexdigest()
    assert datos["intentos"] == 0
    assert oct(m.rutas.codigo.stat().st_mode & 0o777) == "0o600"


def test_un_codigo_nuevo_sustituye_al_anterior(m):
    ayu = m.ayudante()
    viejo = _codigo(ayu)
    nuevo = _codigo(ayu)
    assert ayu._comprobar_codigo({"codigo": viejo}) == {"valido": False}
    assert ayu._comprobar_codigo({"codigo": nuevo}) == {"valido": True}


def test_cuatro_fallos_no_queman_el_quinto_acierto_si(m):
    ayu = m.ayudante()
    codigo = _codigo(ayu)
    otro = A.generar_codigo()
    for _ in range(4):
        assert ayu._comprobar_codigo({"codigo": otro}) == {"valido": False}
    assert ayu._comprobar_codigo({"codigo": codigo}) == {"valido": True}


def test_tras_cinco_fallos_el_codigo_se_quema_aunque_sea_el_bueno(m):
    ayu = m.ayudante()
    codigo = _codigo(ayu)
    otro = A.generar_codigo()
    for _ in range(5):
        assert ayu._comprobar_codigo({"codigo": otro}) == {"valido": False}
    assert not m.rutas.codigo.exists()
    assert ayu._comprobar_codigo({"codigo": codigo}) == {"valido": False}


def test_el_codigo_caduca_a_los_30_minutos(m):
    reloj = Reloj()
    ayu = m.ayudante(reloj=reloj)
    codigo = _codigo(ayu)
    reloj.avanzar(30 * 60 - 1)
    assert ayu._estado({})["codigo_vigente"] is True
    reloj.avanzar(1)
    assert ayu._estado({})["codigo_vigente"] is False
    assert ayu._comprobar_codigo({"codigo": codigo}) == {"valido": False}
    assert not m.rutas.codigo.exists()


def test_la_comparacion_es_en_tiempo_constante_y_se_hace_siempre(m, monkeypatch):
    """Se compara con hmac.compare_digest también cuando no hay código: el tiempo no dice si hay uno."""
    llamadas = []
    original = hmac.compare_digest

    def espia(a, b):
        llamadas.append((a, b))
        return original(a, b)

    monkeypatch.setattr(A.hmac, "compare_digest", espia)
    ayu = m.ayudante()
    assert ayu._comprobar_codigo({"codigo": A.generar_codigo()}) == {"valido": False}
    assert len(llamadas) == 1
    codigo = _codigo(ayu)
    assert ayu._comprobar_codigo({"codigo": codigo}) == {"valido": True}
    assert len(llamadas) == 2


def test_un_fichero_de_codigo_roto_se_quema(m):
    ayu = m.ayudante()
    m.rutas.codigo.write_text("no es json")
    assert ayu._comprobar_codigo({"codigo": A.generar_codigo()}) == {"valido": False}
    assert not m.rutas.codigo.exists()


def test_con_marca_no_se_crea_codigo(m):
    m.rutas.marca.write_text("instalada=ayer\n")
    with pytest.raises(A.ErrorVerbo, match="ya está marcada"):
        _codigo(m.ayudante())
    assert not m.rutas.codigo.exists()


def test_consola_imprime_el_codigo_una_vez_y_guarda_solo_el_hash(m, monkeypatch, capsys):
    for k, v in m.env_marca_y_codigo().items():
        monkeypatch.setenv(k, v)
    assert A.consola(["--prueba", "nuevo-codigo"]) == 0
    salida = capsys.readouterr().out
    codigos = re.findall(P.RE_CODIGO, salida)
    assert len(codigos) == 1
    assert codigo_guardado_es(m, codigos[0])


def codigo_guardado_es(m, codigo: str) -> bool:
    datos = json.loads(m.rutas.codigo.read_text())
    return datos["sha256"] == hashlib.sha256(codigo.encode()).hexdigest() and codigo not in m.rutas.codigo.read_text()


def test_consola_sin_root_y_sin_prueba_no_hace_nada(m, monkeypatch, capsys):
    for k, v in m.env_marca_y_codigo().items():
        monkeypatch.setenv(k, v)
    assert A.consola(["nuevo-codigo"]) == 1
    assert "solo root" in capsys.readouterr().err
    assert not m.rutas.codigo.exists()


def test_las_variables_de_ruta_se_ignoran_sin_prueba(m, monkeypatch):
    """Producción no lee BOVEDA_AYUDANTE_*: sin --prueba, las rutas son las de root."""
    for k, v in m.env_marca_y_codigo().items():
        monkeypatch.setenv(k, v)
    r = A.Rutas.de(False)
    assert r.etc == A.ETC and r.opt == A.OPT and r.lib == A.LIB and r.log == A.LOG
    assert r.marca == A.ETC / "instalada"
    assert A.Rutas.de(True).etc == m.rutas.etc


def test_reabrir_quita_la_marca(m, monkeypatch, capsys):
    for k, v in m.env_marca_y_codigo().items():
        monkeypatch.setenv(k, v)
    m.rutas.marca.write_text("instalada=ayer\n")
    assert A.consola(["--prueba", "reabrir"]) == 0
    assert not m.rutas.marca.exists()
    assert "Marca quitada" in capsys.readouterr().out
    assert A.consola(["--prueba", "reabrir"]) == 0


def test_consola_no_acepta_ordenes_libres(m, capsys):
    assert A.consola(["--prueba", "sh", "-c", "id"]) == 2
    assert A.consola(["--prueba", "nuevo-codigo", "extra"]) == 2


def test_python_m_con_orden_de_consola_va_a_la_consola(m, monkeypatch, capsys):
    """Lo que ejecuta instalar.sh al final: `python -I -B -m boveda.ayudante nuevo-codigo`."""
    for k, v in m.env_marca_y_codigo().items():
        monkeypatch.setenv(k, v)
    assert A.main(["--prueba", "nuevo-codigo"]) == 0
    assert re.search(P.RE_CODIGO, capsys.readouterr().out)
    assert m.rutas.codigo.exists()


def test_la_ultima_linea_de_la_consola_es_el_codigo(m, monkeypatch, capsys):
    """Fase B (el guion de Proxmox) toma la última línea de `boveda-ayudante nuevo-codigo` como el código."""
    for k, v in m.env_marca_y_codigo().items():
        monkeypatch.setenv(k, v)
    assert A.consola(["--prueba", "nuevo-codigo"]) == 0
    lineas = capsys.readouterr().out.rstrip("\n").splitlines()
    assert re.fullmatch(P.RE_CODIGO, lineas[-1]), lineas
    assert codigo_guardado_es(m, lineas[-1])
