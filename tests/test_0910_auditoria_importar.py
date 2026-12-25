"""0.9.10 · Auditoría de 2026-12: lo que llega de una máquina no puede pedir ni pisar secretos de la bóveda."""
import subprocess

import pytest

from boveda.motor import adopcion as AD
from boveda.motor import datos as D
from boveda.motor import render as R
from boveda.motor.desplegador import claves_env, comparar
from boveda.motor.lineas import SEPARADORES_RAROS, lineas, tiene_separador_raro
from boveda.motor.vault import poner as P
from test_072_explorar import con_destino, vistas  # noqa: F401 - accesorios

REFERENCIAS = {"directa": "LOG=${SECRET:tienda_db}\n", "repetida": "LOG=${SECRET:tienda_db}\nLOG=info\n",
               "sin-igual": "${SECRET:tienda_db}\n", "comentario": "# nota ${SECRET:tienda_db}\n",
               "comentario-con-espacio": " # nota ${SECRET:tienda_db}\n", "minusculas": "LOG=${secret:tienda_db}\n",
               "dentro": "URL=http://x/${SECRET:tienda_db}/y\n"}


@pytest.mark.parametrize("texto", REFERENCIAS.values(), ids=REFERENCIAS)
def test_un_env_de_una_maquina_no_puede_pedir_secretos(texto, monkeypatch):
    env = "API_KEY=abc\n" + texto
    with pytest.raises(AD.NoSeImporta, match="línea 2 lleva una referencia"):
        AD.variables_de_env(env)
    with pytest.raises(AD.NoSeImporta, match="línea 2 lleva una referencia"):
        AD.plantilla_importada(env, {"API_KEY": "app_api_key"})
    monkeypatch.setattr(AD, "_leer_env_entero", lambda ct, ruta: env)
    r = AD.importar_env({"ct": "201", "ruta": "/opt/x/.env"})
    assert not r["ok"] and "tienda_db" not in r["motivo"].replace("${SECRET:…}", "")


def test_la_web_dice_por_que_no_importa_un_env_con_referencias(con_destino, doble):  # noqa: F811
    doble.env_guest["/srv/app/.env"] = "API_KEY=abc\nLOG=${SECRET:tienda_db}\nLOG=info\n"
    r = con_destino.get("/maquinas/vps-web/importar?ruta=/srv/app/.env")
    assert r.status_code == 502 and "referencia a un secreto" in r.get_data(as_text=True)


@pytest.mark.parametrize("sep", SEPARADORES_RAROS, ids=lambda c: f"U+{ord(c):04X}")
def test_un_separador_raro_no_entra_ni_parte_una_linea(sep, monkeypatch, tmp_path):
    valor = f"token{sep}A_SECRETO=elegido"
    assert tiene_separador_raro(valor) and lineas(f"X={valor}\nY=2\n") == [f"X={valor}", "Y=2"]
    assert AD._validar({"X": valor}, "services") == ["X"]
    assert AD._parsear(f"A_SECRETO=bueno\nX={valor}\n", "services") == {"A_SECRETO": "bueno", "X": valor}
    with pytest.raises(AD.NoSeImporta, match="saltos de línea"):
        AD.variables_de_env(f"X={valor}\n")
    for nombre in ("services", "infra"):
        (tmp_path / nombre).write_text("x")
    salida = subprocess.CompletedProcess([], 0, f"A_SECRETO=bueno\nX={valor}\n", "")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: salida)
    d = type("d", (), {"servicios": tmp_path / "services", "infra": tmp_path / "no-hay"})
    assert R.cargar_secrets(d, [])["A_SECRETO"] == "bueno"
    monkeypatch.setattr(P, "_infra", lambda: tmp_path / "infra")
    assert P.descifrar(tmp_path / "services")["A_SECRETO"] == "bueno"


def test_un_fichero_de_windows_se_importa_igual():
    assert not tiene_separador_raro("A=1\r\nB=2\r\n")
    plantilla, valores = AD.plantilla_importada("A=uno\r\nB=2\r\n", {"A": "app_a"})
    assert plantilla == "A=${SECRET:app_a}\nB=2\n" and valores == {"A": "uno"}
    assert AD._validar({"T": "token\r\n"}, "services") == []


def test_los_comentarios_de_la_maquina_no_llegan_a_la_plantilla():
    plantilla, _ = AD.plantilla_importada("# CLAVE_VIEJA=en-claro\n  # OTRA=en-claro\nA=1\nB=2\n", {"A": "app_a"})
    assert plantilla == "A=${SECRET:app_a}\nB=2\n"


def test_las_lineas_que_no_se_entienden_se_cuentan():
    assert AD.lineas_raras("# c\n\nA=1\nexport B=2\n CON_ESPACIO=x\nCON-GUION=x\nsuelta\n") == [5, 6, 7]


def _post(nav, env, doble, **kw):
    doble.env_guest["/srv/app/.env"] = env
    datos = {"ruta": "/srv/app/.env", "servicio": "app", "reinicio": "ninguno", "accion_API_KEY": "secreto",
             "nombre_API_KEY": "app_api_key", "modo_API_KEY": "externa", **kw}
    datos.setdefault("vistas", vistas(nav, "vps-web", "/srv/app/.env"))
    return nav.post("/maquinas/vps-web/importar", datos)


@pytest.mark.parametrize("env,mensaje", [
    ("API_KEY=abc\n CLAVE_CON_ESPACIO=x\n", "línea(s) 2"), ("API_KEY=abc\nCLAVE-GUION=x\n", "línea(s) 2"),
    ("API_KEY=abc\nexport SMTP_PASSWORD=x\n", "SMTP_PASSWORD parece un secreto"),
    ("API_KEY=abc\ndb_password=x\n", "db_password parece un secreto")])
def test_nada_que_parezca_secreto_se_guarda_en_claro_sin_decirlo(con_destino, doble, env, mensaje):  # noqa: F811
    antes = doble.texto_mapa
    r = _post(con_destino, env, doble)
    assert r.status_code == 400 and mensaje in r.get_data(as_text=True)
    assert "app" not in doble.plantillas and doble.texto_mapa == antes


def test_una_variable_que_aparece_despues_de_mirar_para_la_importacion(con_destino, doble):  # noqa: F811
    r = _post(con_destino, "API_KEY=abc\nNUEVA_PASSWORD=x\n", doble, vistas="API_KEY")
    assert r.status_code == 409 and "no son las que viste" in r.get_data(as_text=True)
    assert "app" not in doble.plantillas
    r = _post(con_destino, "API_KEY=abc\nPUERTO=80\n", doble)
    assert r.status_code == 200, r.get_data(as_text=True)[-500:]


# ── la simulación cuenta todo lo que cambiaría ──────────────────────────────────────────────────────

def test_una_variable_repetida_o_una_linea_suelta_no_son_equivalentes():
    assert "EQUIVALENTE" in comparar("A=1\nB=2\n", "# c\nB=2\nA='1'\n")[-1]
    for local, remoto in (("LOG=otro\nLOG=info\n", "LOG=info\n"), ("A=1\nsuelta\n", "A=1\n"),
                          ("A=1\nsuelta\n", "A=1\notra\n")):
        assert "EQUIVALENTE" not in "\n".join(comparar(local, remoto)), (local, remoto)
    assert claves_env("  # VIEJA=1\nA=1\n") == ["A"]


def test_una_plantilla_ilegible_dice_por_que(tmp_path):
    (tmp_path / "services").mkdir()
    (tmp_path / "services/x").symlink_to(tmp_path)
    r = R.renderizar("x", D.Datos.desde(tmp_path), {"A": "1"})
    assert r.rc == 1 and "enlace simbólico" in r.avisos[0]
