"""Reglas de `despliegues` (boveda/despliegues.py): los campos opcionales `reinicio`
y `prueba_funcional`, y que sin ellos todo queda como estaba."""
import pytest

from boveda import despliegues as DESP
from boveda.motor import registro


def base(**extra):
    e = {"ct": 201, "env": "/opt/app/.env"}
    e.update(extra)
    return {"app": e}


def test_sin_campos_nuevos_los_valores_son_los_de_siempre():
    d = DESP.normalizar(base())["app"]
    assert d["reinicio"] == "compose" and d["prueba"] is None and d["unidad"] is None


@pytest.mark.parametrize("modo", ["compose", "systemd", "ninguno"])
def test_reinicio_admite_los_tres_modos(modo):
    assert DESP.normalizar(base(reinicio=modo))["app"]["reinicio"] == modo


@pytest.mark.parametrize("valor", ["otra", "", "SYSTEMD", None, 1])
def test_reinicio_desconocido_se_rechaza(valor):
    with pytest.raises(DESP.ErrorDespliegues, match="reinicio"):
        DESP.normalizar(base(reinicio=valor))


def test_ninguno_no_admite_unidad_ni_prueba():
    with pytest.raises(DESP.ErrorDespliegues, match="unidad"):
        DESP.normalizar(base(reinicio="ninguno", unidad="app"))
    with pytest.raises(DESP.ErrorDespliegues, match="necesita un reinicio"):
        DESP.normalizar(base(reinicio="ninguno", prueba_funcional={"tipo": "http", "url": "http://127.0.0.1/x"}))


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://127.0.0.1:8080/salud", "http://localhost:3000/api/v1/ping", "http://localhost",
    "http://127.0.0.1:8080/a_b-c.d~e%20f/",
])
def test_prueba_solo_loopback_con_puerto_y_ruta(url):
    pf = DESP.normalizar(base(reinicio="systemd", prueba_funcional={"tipo": "http", "url": url}))["app"]["prueba"]
    assert pf == {"tipo": "http", "url": url, "espera": 200, "timeout": 15}


@pytest.mark.parametrize("url", [
    "http://ejemplo.invalid/x", "http://10.0.0.5:8080/", "http://0.0.0.0/", "https://127.0.0.1/",
    "http://127.0.0.1.nip.io/", "http://user@127.0.0.1/", "http://127.0.0.1/x;rm -rf /", "http://127.0.0.1/$(id)",
    "http://127.0.0.1/a'b", 'http://127.0.0.1/a"b', "http://127.0.0.1/a b", "http://127.0.0.1:99999/",
    "http://127.0.0.1/?a=b", "http://[::1]/", "127.0.0.1/x", "",
])
def test_prueba_url_fuera_de_loopback_o_con_caracteres_raros_no_pasa(url):
    with pytest.raises(DESP.ErrorDespliegues):
        DESP.normalizar(base(reinicio="systemd", prueba_funcional={"tipo": "http", "url": url}))


@pytest.mark.parametrize("extra", [
    {"cabecera": "Authorization: x"}, {"usuario": "u"}, {"metodo": "POST"}, {"cuerpo": "x"},
    {"cabeceras_extra": ["X: y"]},
])
def test_prueba_no_admite_lo_que_inyecta_cabeceras(extra):
    pf = {"tipo": "http", "url": "http://127.0.0.1/x", **extra}
    with pytest.raises(DESP.ErrorDespliegues, match="no admite"):
        DESP.normalizar(base(prueba_funcional=pf))


@pytest.mark.parametrize("pf", [
    {"tipo": "tcp", "url": "http://127.0.0.1/x"},
    {"url": "http://127.0.0.1/x"},
    {"tipo": "http", "url": "http://127.0.0.1/x", "espera": 42},
    {"tipo": "http", "url": "http://127.0.0.1/x", "espera": "200"},
    {"tipo": "http", "url": "http://127.0.0.1/x", "espera": True},
    {"tipo": "http", "url": "http://127.0.0.1/x", "timeout": 0},
    {"tipo": "http", "url": "http://127.0.0.1/x", "timeout": 61},
    "http://127.0.0.1/x",
])
def test_prueba_mal_formada_se_rechaza(pf):
    with pytest.raises(DESP.ErrorDespliegues):
        DESP.normalizar(base(prueba_funcional=pf))


def test_las_reglas_viejas_siguen_igual():
    with pytest.raises(DESP.ErrorDespliegues, match="ct"):
        DESP.normalizar({"a": {"ct": "201", "env": "/a/.env"}})
    with pytest.raises(DESP.ErrorDespliegues, match="principales"):
        DESP.normalizar({"a": {"ct": 1, "env": "/a/.env"}, "b": {"ct": 1, "env": "/b/.env"}})
    with pytest.raises(DESP.ErrorDespliegues, match="sección"):
        DESP.normalizar(None)


def test_despliegues_vacio_es_un_registro_sin_programas():
    """0.4.13: retirar el último programa deja `despliegues: {}`."""
    assert DESP.normalizar({}) == {}
    with pytest.raises(DESP.ErrorDespliegues, match="sección"):
        DESP.normalizar([])


def test_el_registro_convierte_el_error_y_lo_dice_con_el_mismo_texto():
    datos = {"despliegues": {"app": {"ct": 201, "env": "/a/.env", "reinicio": "otra"}}}
    with pytest.raises(registro.ErrorRegistro, match="reinicio"):
        registro._despliegues(datos)
    assert any("reinicio" in p for p in registro.validar(datos))


def test_el_registro_sin_campos_nuevos_da_lo_mismo_que_antes():
    d = registro._despliegues({"despliegues": {"app": {"ct": 201, "env": "/a/.env", "unidad": "app"}}})
    assert d == {"app": {"ct": 201, "env": "/a/.env", "secundario": False, "unidad": "app",
                         "reinicio": "compose", "prueba": None}}


def test_un_programa_puede_vivir_en_una_maquina_con_nombre():
    """0.4.15: `ct: web1` (docs/MAQUINAS.md) lo escribía la web y el registro no lo cargaba."""
    d = DESP.normalizar({"web": {"ct": "web1", "env": "/srv/web/.env"}, "app": {"ct": 201, "env": "/a/.env"}})
    assert d["web"]["ct"] == "web1" and d["app"]["ct"] == 201
    with pytest.raises(DESP.ErrorDespliegues, match="principales"):
        DESP.normalizar({"a": {"ct": "web1", "env": "/a/.env"}, "b": {"ct": "web1", "env": "/b/.env"}})


@pytest.mark.parametrize("malo", ["201", "Web1", "-x", "a b", "", True, 0, -3, 1.5, None, ["web1"]])
def test_un_destino_mal_escrito_no_pasa(malo):
    with pytest.raises(DESP.ErrorDespliegues, match="ct"):
        DESP.normalizar({"a": {"ct": malo, "env": "/a/.env"}})
