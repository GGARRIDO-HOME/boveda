"""0.4.5: el asistente en cuatro etapas (boveda/instalacion_etapas.py). Por dentro, los diez pasos de siempre; aquí se
mira lo que ve y hace quien instala: a dónde lleva el código, qué pide cada etapa, que «Preparar» hace seguido lo que
no pide nada y para en lo que falla, y que «Tu kit» termina la instalación sola. Ayudante FALSO; age y sops de verdad."""
import pytest

from boveda import instalacion as INS
from boveda import instalacion_etapas as ET
from test_instalacion import CODIGO, LOGIN, csrf_de, pedir
from test_instalacion_pasos import FRASE, app, ayudante, base, cfg  # noqa: F401  (fixtures)
from test_pasos_recuperacion import descargar


def _get(c, ruta):
    return pedir(c, "get", ruta, LOGIN)


def _post(c, etapa, **datos):
    csrf = csrf_de(_get(c, f"/instalar/etapa/{etapa}").get_data(as_text=True))
    return pedir(c, "post", f"/instalar/etapa/{etapa}", LOGIN, data={"_csrf": csrf, **datos})


def _entrar(app, ayudante):
    ayudante.emitir_codigo(CODIGO)
    c = app.test_client()
    csrf = csrf_de(_get(c, "/instalar/").get_data(as_text=True))
    r = pedir(c, "post", "/instalar/codigo", LOGIN, data={"_csrf": csrf, "codigo": CODIGO})
    return c, r


def _hecho(cfg, nombre):
    return INS.paso_por_nombre(nombre).comprobar(INS.Ctx(cfg, LOGIN))


@pytest.fixture
def con_pimienta(cfg):
    cfg.pimienta = cfg.estado.parent / "pimienta-huellas"    # la app lee esta misma configuración
    return cfg


def _hasta_datos(app, ayudante):
    c, _ = _entrar(app, ayudante)
    assert _post(c, "identidad", logins=LOGIN).status_code == 200            # quién entra (modo tailscale)
    r = _post(c, "identidad", frase=FRASE, frase2=FRASE)
    assert r.status_code == 200, r.get_data(as_text=True)[:400]
    assert _post(c, "datos", modo="nueva").status_code == 200
    return c


def test_tras_el_codigo_se_va_a_la_primera_etapa(app, ayudante):
    c, r = _entrar(app, ayudante)
    assert r.status_code == 302 and r.headers["Location"].endswith("/instalar/etapas")
    r = _get(c, "/instalar/etapas")
    assert r.status_code == 302 and r.headers["Location"].endswith("/instalar/etapa/identidad")
    html = _get(c, "/instalar/etapa/identidad").get_data(as_text=True)
    assert "Paso 1 de 4" in html and "Tu identidad" in html and "Qué hace:" in html
    assert all(e.titulo in html for e in ET.ETAPAS), "arriba se ven las cuatro etapas"


def test_identidad_enseña_el_rescate_una_vez_y_lleva_a_datos(app, ayudante, cfg):
    c, _ = _entrar(app, ayudante)
    _post(c, "identidad", logins=LOGIN)
    r = _post(c, "identidad", frase=FRASE, frase2=FRASE)
    html = r.get_data(as_text=True)
    assert "AGE-SECRET-KEY-" in html and "Tu clave de rescate" in html
    assert "Siguiente: Tus datos" in html
    assert "AGE-SECRET-KEY-" not in _get(c, "/instalar/etapa/identidad").get_data(as_text=True)


def test_comprobaciones_que_fallan_se_ven_y_paran(app, ayudante):
    ayudante.funnel = True
    c, _ = _entrar(app, ayudante)
    html = _get(c, "/instalar/etapa/identidad").get_data(as_text=True)
    assert "funnel" in html and "Comprobar otra vez" in html and 'name="frase2"' not in html


def test_no_se_salta_una_etapa(app, ayudante, cfg):
    c, _ = _entrar(app, ayudante)
    r = _post(c, "preparar", frase=FRASE, nodos="si")
    assert r.status_code == 409 and not _hecho(cfg, "pimienta")
    assert "espera a las anteriores" in _get(c, "/instalar/etapa/preparar").get_data(as_text=True)


def test_preparar_hace_todo_seguido_y_con_frase_mala_para_en_las_huellas(app, ayudante, con_pimienta):
    cfg = con_pimienta
    c = _hasta_datos(app, ayudante)
    r = _post(c, "preparar", frase="esta no es la frase buena", nodos="si")
    html = r.get_data(as_text=True)
    assert r.status_code == 400
    assert _hecho(cfg, "pimienta") and _hecho(cfg, "claves_nodos") and not _hecho(cfg, "huellas")
    assert "✗" in html and "Huellas" in html
    r = _post(c, "preparar", frase=FRASE, nodos="si")             # sigue desde el que falta
    assert r.status_code == 200, r.get_data(as_text=True)[:400]
    assert _hecho(cfg, "huellas") and "Siguiente: Tu kit" in r.get_data(as_text=True)


def test_preparar_sin_nodos_lo_deja_para_despues(app, ayudante, con_pimienta):
    cfg = con_pimienta
    c = _hasta_datos(app, ayudante)
    assert _post(c, "preparar", frase=FRASE).status_code == 200    # casilla sin marcar
    vista = INS.paso_por_nombre("claves_nodos").vista(INS.Ctx(cfg, LOGIN))
    assert vista["pospuesto"] and not vista["cifrada"]


def test_kit_pide_descargarlo_y_al_confirmar_termina_solo(app, ayudante, con_pimienta):
    cfg = con_pimienta
    c = _hasta_datos(app, ayudante)
    assert _post(c, "preparar", frase=FRASE, nodos="si").status_code == 200
    r = _post(c, "kit", confirmo="si")
    assert r.status_code == 400 and "descarga el kit" in r.get_data(as_text=True)
    assert descargar(c).status_code == 200
    r = _post(c, "kit")                                            # sin marcar la casilla
    assert r.status_code == 400 and not cfg.marca.exists()
    r = _post(c, "kit", confirmo="si")
    assert r.status_code == 200, r.get_data(as_text=True)[:400]
    assert _hecho(cfg, "kit") and _hecho(cfg, "anclar") and cfg.marca.exists()
    assert ayudante.reinicios == 1
    assert "La bóveda está instalada" in r.get_data(as_text=True)
    # Tras pedir el reinicio, la web no vuelve a llamar al ayudante: el real está a punto de reiniciarla y la
    # llamada se quedaba esperando a su propia muerte (502 en la instalación real de la 0.4.5).
    assert ayudante.llamadas[-1][0] == "reiniciar_boveda", ayudante.llamadas[-3:]


def test_etapa_que_no_existe(app, ayudante):
    c, _ = _entrar(app, ayudante)
    assert _get(c, "/instalar/etapa/nada").status_code == 404
