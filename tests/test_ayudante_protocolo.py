"""El protocolo web ↔ ayudante: lista cerrada de verbos, argumentos validados enteros, una línea por mensaje."""
import json

import pytest

from boveda import ayudante_protocolo as P

CODIGO = "ABCD-EFGH-JKLM-NP23"


def test_ida_y_vuelta_de_una_peticion_valida():
    linea = P.codificar_peticion("comprobar_codigo", {"codigo": CODIGO})
    assert linea.endswith(b"\n") and linea.count(b"\n") == 1
    assert P.decodificar_peticion(linea) == ("comprobar_codigo", {"codigo": CODIGO})


def test_verbo_desconocido_se_rechaza():
    with pytest.raises(P.ErrorProtocolo):
        P.codificar_peticion("ejecutar", {})
    with pytest.raises(P.ErrorProtocolo):
        P.decodificar_peticion(b'{"verbo":"ejecutar","args":{}}\n')


@pytest.mark.parametrize("prohibido", ["funnel", "tailscale_funnel", "firmante", "orden", "shell", "sh"])
def test_no_existe_ningun_verbo_peligroso(prohibido):
    assert not any(prohibido in v for v in P.VERBOS)


def test_argumento_que_sobra_se_rechaza():
    with pytest.raises(P.ErrorProtocolo, match="no admitidos"):
        P.codificar_peticion("estado", {"x": "1"})


def test_falta_un_argumento_obligatorio():
    with pytest.raises(P.ErrorProtocolo, match="faltan"):
        P.codificar_peticion("instalar_version", {})


def test_escribir_env_admite_uno_o_varios_pero_no_ninguno():
    P.codificar_peticion("escribir_env", {"BOVEDA_LOGINS": "dueno@github"})
    P.codificar_peticion("escribir_env", {"BOVEDA_LOGINS": "a@b.c,d@e.f", "BOVEDA_AGENTES_PROHIBIDOS": "111,141"})
    P.codificar_peticion("escribir_env", {"BOVEDA_AGENTES_PROHIBIDOS": ""})
    with pytest.raises(P.ErrorProtocolo, match="al menos"):
        P.codificar_peticion("escribir_env", {})
    with pytest.raises(P.ErrorProtocolo):
        P.codificar_peticion("escribir_env", {"BOVEDA_MOTOR": "/tmp/otro"})


@pytest.mark.parametrize("valor", [
    "a@b.c\nBOVEDA_MOTOR=/tmp/x",   # salto de línea: otra variable colada
    "a@b.c;rm -rf /",
    "$(id)@b.c",
    "a@b.c,",
    "",
    "a b@c.d",
])
def test_logins_mal_formados_se_rechazan(valor):
    with pytest.raises(P.ErrorProtocolo):
        P.codificar_peticion("escribir_env", {"BOVEDA_LOGINS": valor})


@pytest.mark.parametrize("valor", ["0", "011", "1,", ",1", "1234567", "1 2", "a"])
def test_guests_mal_formados_se_rechazan(valor):
    with pytest.raises(P.ErrorProtocolo):
        P.codificar_peticion("escribir_env", {"BOVEDA_AGENTES_PROHIBIDOS": valor})


@pytest.mark.parametrize("valor", ["v0.3.0", "v10.2.33"])
def test_etiquetas_validas(valor):
    P.codificar_peticion("instalar_version", {"etiqueta": valor})


@pytest.mark.parametrize("valor", ["0.3.0", "v0.3", "v0.3.0;x", "v0.3.0\n", "main", "v0.3.0-beta", "--upload-pack=x", "v1.0.0-rc2"])
def test_etiquetas_no_validas(valor):
    with pytest.raises(P.ErrorProtocolo):
        P.codificar_peticion("volver_version", {"etiqueta": valor})


@pytest.mark.parametrize("valor", ["abcd-efgh-jkmn-pq23", "ABCD-EFGH-JKLM-NP2", "ABCD-EFGH-JKLM-NP20", "ABCI-EFGH-JKLM-NP23",
                                   "ABCDEFGHJKLMNP23", "ABCD-EFGH-JKLM-NP23-ABCD"])
def test_codigos_mal_formados(valor):
    with pytest.raises(P.ErrorProtocolo):
        P.codificar_peticion("comprobar_codigo", {"codigo": valor})


def test_el_alfabeto_del_codigo_no_tiene_simbolos_ambiguos():
    assert not set("01IO") & set(P.ALFABETO_CODIGO)
    assert len(set(P.ALFABETO_CODIGO)) == 32


def test_valores_que_no_son_texto_se_rechazan():
    with pytest.raises(P.ErrorProtocolo):
        P.decodificar_peticion(b'{"verbo":"instalar_version","args":{"etiqueta":1}}\n')


@pytest.mark.parametrize("linea", [
    b'{"verbo":"estado","args":{}}',                       # sin salto de línea
    b'{"verbo":"estado",\n"args":{}}\n',                   # dos líneas
    b'["estado"]\n',
    b'{"verbo":"estado","args":{},"extra":1}\n',
    b'no es json\n',
    b'{"verbo":"estado","args":{}}\n' + b" " * P.MAX_LINEA,  # demasiado larga
])
def test_lineas_mal_formadas(linea):
    with pytest.raises(P.ErrorProtocolo):
        P.decodificar_peticion(linea)


def test_respuestas():
    ok = P.codificar_respuesta(True, {"instalada": False})
    assert P.decodificar_respuesta(ok) == {"ok": True, "resultado": {"instalada": False}}
    mal = P.codificar_respuesta(False, error="no")
    assert P.decodificar_respuesta(mal) == {"ok": False, "error": "no"}
    with pytest.raises(P.ErrorProtocolo):
        P.decodificar_respuesta(b'{"ok":true}\n')
    with pytest.raises(P.ErrorProtocolo):
        P.decodificar_respuesta(b'{"ok":false,"error":"x","resultado":{}}\n')


def test_el_error_no_repite_el_valor():
    secreto = "ZZZZ-ZZZZ-ZZZZ-ZZZ0"
    with pytest.raises(P.ErrorProtocolo) as e:
        P.codificar_peticion("comprobar_codigo", {"codigo": secreto})
    assert secreto not in str(e.value)


def test_la_peticion_es_ascii_puro():
    linea = P.codificar_peticion("escribir_env", {"BOVEDA_LOGINS": "dueno@github"})
    linea.decode("ascii")
    assert json.loads(linea)["args"] == {"BOVEDA_LOGINS": "dueno@github"}


def test_linea_demasiado_larga_aunque_sea_valida():
    relleno = b'{"verbo":"estado",' + b" " * P.MAX_LINEA + b'"args":{}}\n'
    with pytest.raises(P.ErrorProtocolo, match="largo"):
        P.decodificar_peticion(relleno)
    assert P.decodificar_peticion(b'{"verbo":"estado", "args":{}}\n') == ("estado", {})
