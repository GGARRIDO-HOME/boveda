"""Huellas (paso 2a): buscar y tapar secretos sin enseñar valores, con la clave
(por valor) y sin ella (HMAC con pimienta). Portadas tal cual de las herramientas de antes
`ops/tests/test_vault.py`; las que miraban el repo real usan datos de juguete.
"""
import json
import pathlib

import pytest

from boveda.motor import huellas


def _indice_falso():
    ind = huellas.Indice()
    huellas.anadir(ind, "PG_FALSO", "Zq8vR2kLm4Np7Xw1Tt")
    huellas.anadir(ind, "TOKEN_FALSO", "tok_9f8e7d6c5b4a3f2e1d0c")
    huellas.anadir(ind, "CORTO", "abc12")
    return ind


def test_huellas_encuentra_un_token_suelto_en_un_parrafo():
    golpes = huellas.buscar("el token es tok_9f8e7d6c5b4a3f2e1d0c y funciona", _indice_falso())
    assert [g[0] for g in golpes] == ["TOKEN_FALSO"]


def test_huellas_encuentra_un_valor_dentro_de_una_url():
    url = "postgresql+asyncpg://app:Zq8vR2kLm4Np7Xw1Tt@10.0.0.5:5432/db"
    assert [g[0] for g in huellas.buscar(url, _indice_falso())] == ["PG_FALSO"]


def test_huellas_encuentra_las_formas_codificadas():
    import base64, urllib.parse
    ind = huellas.Indice()
    huellas.anadir(ind, "RARO", "a/b+c@d:e=f?g&h")
    assert huellas.buscar(urllib.parse.quote("a/b+c@d:e=f?g&h", safe=""), ind)
    assert huellas.buscar(base64.b64encode(b"a/b+c@d:e=f?g&h").decode(), ind)


def test_huellas_no_busca_valores_demasiado_cortos():
    # Cinco caracteres aparecen por casualidad en cualquier texto.
    assert huellas.buscar("xx abc12 yy", _indice_falso()) == []


def test_huellas_tapar_quita_el_valor_y_deja_el_nombre():
    limpio = huellas.tapar("PG=Zq8vR2kLm4Np7Xw1Tt", _indice_falso())
    assert "Zq8vR2kLm4Np7Xw1Tt" not in limpio
    assert limpio == "PG=‹secreto:PG_FALSO›"


def test_huellas_la_aguja_mas_larga_gana():
    ind = huellas.Indice()
    huellas.anadir(ind, "CORTA", "AAAABBBBCCCC")
    huellas.anadir(ind, "LARGA", "AAAABBBBCCCCDDDD")
    assert huellas.tapar("x AAAABBBBCCCCDDDD x", ind) == "x ‹secreto:LARGA› x"


def test_huellas_una_linea_suelta_de_un_pem_se_detecta():
    cuerpo = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7" + "x" * 12
    pem = f"-----BEGIN PRIVATE KEY-----\n{cuerpo}\n-----END PRIVATE KEY-----\n"
    ind = huellas.Indice()
    huellas.anadir(ind, "CLAVE_PEM", pem)
    assert [g[0] for g in huellas.buscar(f"vi esto: {cuerpo} en un log", ind)] == ["CLAVE_PEM"]


# ── Huellas HMAC: buscar sin la clave (2026-11-04, F0 de la bóveda) ─────────

_PIMIENTA = b"0123456789abcdef0123456789abcdef"
_SLACK = "https://hooks.slack.com/services/T0AB12CD/B0XY34ZW/abcdEFGH1234ijklMNOP"


def _indice_huellas():
    return huellas.indice_desde_valores({
        "PG_FALSO": "Zq8vR2kLm4Np7Xw1Tt",
        "TOKEN_FALSO": "tok_9f8e7d6c5b4a3f2e1d0c",
        "PARTIDA": "Ab3/xY9k+Qw2/Lm7Np4=Zr8Tq",
        "SLACK": _SLACK,
    }, _PIMIENTA)


def _nombres(golpes):
    return [g[0] for g in golpes]


def test_huellas_sin_clave_encuentran_un_token_suelto_en_un_parrafo():
    golpes = huellas.buscar_por_huellas("el token es tok_9f8e7d6c5b4a3f2e1d0c y funciona", _indice_huellas())
    assert _nombres(golpes) == ["TOKEN_FALSO"]


def test_huellas_sin_clave_encuentran_un_valor_dentro_de_una_url():
    url = "postgresql+asyncpg://app:Zq8vR2kLm4Np7Xw1Tt@10.0.0.5:5432/db"
    assert _nombres(huellas.buscar_por_huellas(url, _indice_huellas())) == ["PG_FALSO"]


def test_huellas_sin_clave_encuentran_comillas_json_y_base64():
    import base64
    ind = _indice_huellas()
    assert _nombres(huellas.buscar_por_huellas('{"pass": "Zq8vR2kLm4Np7Xw1Tt"}', ind)) == ["PG_FALSO"]
    b64 = base64.b64encode(b"Zq8vR2kLm4Np7Xw1Tt").decode()
    assert _nombres(huellas.buscar_por_huellas(f"cabecera {b64} fin", ind)) == ["PG_FALSO"]


def test_huellas_sin_clave_un_valor_partido_por_barras_se_ve_por_sus_trozos():
    golpes = huellas.buscar_por_huellas("la clave Ab3/xY9k+Qw2/Lm7Np4=Zr8Tq va aquí", _indice_huellas())
    assert set(_nombres(golpes)) == {"PARTIDA"}


def test_huellas_sin_clave_una_contrasena_de_palabras_se_ve_entera():
    # Un valor de un solo trozo entra siempre, aunque sean solo minúsculas.
    ind = huellas.indice_desde_valores({"FRASE": "correcthorsebatterystaple"}, _PIMIENTA)
    assert _nombres(huellas.buscar_por_huellas("pass=correcthorsebatterystaple", ind)) == ["FRASE"]


def test_huellas_sin_clave_no_hacen_aguja_de_un_dominio():
    # La URL secreta entera sí; nombrar el servicio, no.
    ind = _indice_huellas()
    assert "SLACK" in _nombres(huellas.buscar_por_huellas(f"webhook: {_SLACK}", ind))
    assert huellas.buscar_por_huellas("los avisos van a hooks.slack.com y a services", ind) == []


def test_huellas_sin_clave_no_ven_un_valor_pegado_a_otro_texto():
    # La pérdida asumida frente a la búsqueda por valor: queda escrita.
    pegado = "xxZq8vR2kLm4Np7Xw1Ttyy"
    assert huellas.buscar_por_huellas(pegado, _indice_huellas()) == []
    assert _nombres(huellas.buscar(pegado, _indice_falso())) == ["PG_FALSO"]


def test_huellas_sin_clave_con_otra_pimienta_no_sirven(tmp_path):
    datos = {"version": 1, "pimienta": huellas.hp("pimienta", _PIMIENTA)[:8], "origen": {},
             "cubre": {"services": True, "infrastructure": True},
             "secretos": {}, "agujas": _indice_huellas().agujas}
    f = tmp_path / "huellas.json"
    f.write_text(json.dumps(datos))
    ind = huellas.cargar_huellas(f, pimienta=b"x" * 32)
    assert not ind.util
    assert any("pimienta" in p for p in ind.problemas)


def test_huellas_sin_clave_dicen_si_son_de_otra_version_del_vault(tmp_path, monkeypatch):
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    datos = {"version": 1, "pimienta": huellas.hp("pimienta", _PIMIENTA)[:8],
             "origen": {"services": "0000000000000000", "infrastructure": "0000000000000000"},
             "cubre": {"services": True, "infrastructure": False},
             "secretos": {}, "agujas": _indice_huellas().agujas}
    f = tmp_path / "huellas.json"
    f.write_text(json.dumps(datos))
    ind = huellas.cargar_huellas(f, pimienta=_PIMIENTA)
    assert ind.util  # se sigue buscando con lo que hay…
    assert any("otra versión de services" in p for p in ind.problemas)  # …pero se dice
    assert any("no cubre infrastructure" in p for p in ind.problemas)


def test_huellas_formatos_reconoce_credenciales_que_no_estan_en_el_vault():
    import random, string
    r = random.Random(7)
    hexa = lambda n: "".join(r.choice("0123456789abcdef") for _ in range(n))
    alnum = lambda n: "".join(r.choice(string.ascii_letters + string.digits) for _ in range(n))
    casos = {
        "context7": f"ctx7sk-{hexa(8)}-{hexa(4)}-{hexa(4)}-{hexa(4)}-{hexa(12)}",
        "github_pat": "github_pat_" + alnum(70),
        "google_api": "AIza" + alnum(35),
        "telegram_bot": "123456789:AA" + alnum(33),
    }
    for nombre, valor in casos.items():
        golpes = huellas.buscar_formatos(f"la clave es {valor} y ya")
        assert [g[0] for g in golpes] == [nombre], (nombre, golpes)
        assert valor not in huellas.tapar_formatos(f"x {valor} x")


def test_huellas_formatos_no_salta_con_ejemplos_truncados():
    # Así aparecen en la documentación, y no son credenciales.
    for texto in ("GITHUB_PERSONAL_ACCESS_TOKEN=github_pat_...",
                  "N8N_API_KEY=eyJhbGciOiJIUzI1NiIs...",
                  "OPENAI_API_KEY=sk-...", "ctx7sk-xxxxxxxx", "AIza...EJEMPLO",
                  "JWT_PRIVATE_KEY_PEM=-----BEGIN PRIVATE KEY-----\\n...\\n-----END PRIVATE KEY-----"):
        assert huellas.buscar_formatos(texto) == [], texto


def test_huellas_indice_vacio_no_encuentra_nada_ni_cambia_el_texto():
    ind = huellas.Indice()
    assert huellas.buscar("cualquier cosa", ind) == []
    assert huellas.tapar("cualquier cosa", ind) == "cualquier cosa"



def test_huellas_no_secretos_lee_el_campo_del_mapa(tmp_path):
    f = tmp_path / "mapa.yaml"
    f.write_text("services:\n  cuenta_id: {es_secreto: false}\n  clave_api: {rotacion: interna}\n"
                 "infrastructure:\n  id_infra: {es_secreto: false}\n")
    assert huellas.no_secretos(f) == {"cuenta_id", "CUENTA_ID", "id_infra", "ID_INFRA"}


def test_huellas_sin_boveda_datos_y_sin_fichero_lo_dicen(monkeypatch):
    monkeypatch.delenv("BOVEDA_DATOS", raising=False)
    ind = huellas.cargar_huellas(pimienta=_PIMIENTA)
    assert not ind.util and any("BOVEDA_DATOS" in p for p in ind.problemas)


def test_huellas_con_fichero_pero_sin_datos_buscan_y_dicen_que_no_saben_la_version(tmp_path, monkeypatch):
    monkeypatch.delenv("BOVEDA_DATOS", raising=False)
    f = tmp_path / "huellas.json"
    f.write_text(json.dumps({"version": 1, "pimienta": huellas.hp("pimienta", _PIMIENTA)[:8],
                             "origen": {}, "cubre": {}, "secretos": {}, "agujas": _indice_huellas().agujas}))
    ind = huellas.cargar_huellas(f, pimienta=_PIMIENTA)
    assert ind.util and any("versión" in p for p in ind.problemas)


def test_huellas_la_pimienta_se_lee_al_llamar(tmp_path, monkeypatch):
    p = tmp_path / "pimienta"
    p.write_bytes(_PIMIENTA + b"\n")
    monkeypatch.setenv("BOVEDA_PIMIENTA", str(p))
    assert huellas.cargar_pimienta() == _PIMIENTA
    p.write_bytes(b"corta")
    assert huellas.cargar_pimienta() is None, "una pimienta de menos de 32 bytes no vale"


def test_huellas_el_nombre_de_antes_de_la_pimienta_sigue_valiendo(tmp_path, monkeypatch):
    """BOVEDA_PIMIENTA es el nombre nuevo; HOMELAB_PIMIENTA, el de antes de la 0.4, sigue leyéndose."""
    p = tmp_path / "pimienta"
    p.write_bytes(_PIMIENTA + b"\n")
    monkeypatch.delenv("BOVEDA_PIMIENTA", raising=False)
    monkeypatch.setenv("HOMELAB_PIMIENTA", str(p))
    assert huellas.cargar_pimienta() == _PIMIENTA


def test_huellas_generar_desde_el_vault_de_los_datos(tmp_path, monkeypatch):
    """generar() descifra con sops lo que dicen los datos; sin sops ni clave falla
    diciendo por qué, y con el vault de juguete produce solo huellas."""
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops/vault-mapa.yaml").write_text("services:\n  cuenta_id: {es_secreto: false}\n")
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    textos = {str(tmp_path / "vault/sops/services.sops.env"):
              "PG_FALSO=Zq8vR2kLm4Np7Xw1Tt\nCUENTA_ID=1234567890abcdef\n"}
    monkeypatch.setattr(huellas, "_sops", lambda f: textos.get(str(f)))
    salida = huellas.generar(_PIMIENTA)
    assert salida["cubre"] == {"services": True, "infrastructure": False}
    assert set(salida["secretos"]) == {"PG_FALSO", "CUENTA_ID"}
    assert set(salida["agujas"].values()) == {"PG_FALSO"}, "un identificador no es aguja"
    texto = json.dumps(salida)
    assert "Zq8vR2kLm4Np7Xw1Tt" not in texto and "1234567890abcdef" not in texto
    monkeypatch.setattr(huellas, "_sops", lambda f: None)
    with pytest.raises(RuntimeError, match="clave"):
        huellas.generar(_PIMIENTA)
