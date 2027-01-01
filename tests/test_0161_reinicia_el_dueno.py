"""0.16.1: rotar la clave de un servicio con `reinicio: ninguno` («lo reinicio yo»). Se escribía el valor, se pedía un reinicio al
que el desplegador se niega, y la rotación acababa en «no arrancó bien», abierta. Ahora termina, y dice lo que falta."""
import functools
import json
import re
import sys

import pytest

from boveda.motor import diario, interpretes, registro
from boveda.motor.contrato import NO_PASA, SIN_COMPARAR, Resultado
from boveda.motor.rotacion import boveda_cli
from boveda.motor.rotacion import rotar as rot

import test_kubernetes_motor as K
import test_motor_rotacion as R
import test_motor_verificacion as V
from test_web_flujos import _copias_ok, _pendiente

NUEVO, SUYO = V.VALOR_APP, "reinicio: ninguno"
MAPA_VIVO = V.MAPA_MANUAL.replace("unidad: app-backend", SUYO)
assert MAPA_VIVO != V.MAPA_MANUAL
MAPA_ROTAR = R.MAPA.replace("env: /opt/web/.env, unidad: web-backend", f"env: /opt/web/.env, {SUYO}")
assert MAPA_ROTAR != R.MAPA
MAPA_TODOS = MAPA_ROTAR.replace("env: /opt/app/.env, unidad: app-backend", f"env: /opt/app/.env, {SUYO}")
assert MAPA_TODOS != MAPA_ROTAR

b = K.b                       # el servidor de Kubernetes, con sops y age de verdad
toy, entorno = R.toy, R.entorno
ssh = V.ssh


# ── lo que mira la comprobación ─────────────────────────────────────────────

@pytest.fixture
def mundo(tmp_path, monkeypatch, ssh, capsys):
    """El fichero ya tiene el valor nuevo y el proceso sigue con el anterior."""
    for d in ("ops", "vault/sops"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "ops/vault-mapa.yaml").write_text(MAPA_VIVO)
    (tmp_path / "boveda.yaml").write_text(V.BOVEDA_YAML)
    (tmp_path / "vault/sops/services.sops.env").write_text("# cifrado de juguete\n")
    (tmp_path / "vault/sops/infrastructure.sops.yaml").write_text(V.INFRA)
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    monkeypatch.setenv("BOVEDA_PIMIENTA", str(tmp_path / "sin-pimienta"))

    def mirar(fichero, *args):
        ssh(cts={"201": {"TOKEN": "el-de-antes"}}, ficheros={"/opt/app/.env": f"TOKEN={fichero}\n"} if fichero else {})
        return V._vivo(capsys, monkeypatch, "--secreto", "app_token", *args)
    return mirar


def test_recien_cambiado_el_proceso_viejo_es_lo_que_toca(mundo):
    rc, out = mundo(NUEVO, "--recien-cambiado")
    assert rc == SIN_COMPARAR and "app@CT201 sigue con el valor anterior hasta que lo reinicies" in out
    assert {"ct": "201", "var": "TOKEN", "estado": "PENDIENTE", "tipo": "env"} in interpretes.verificar(out)
    assert NUEVO not in out


def test_la_comprobacion_de_cada_dia_si_dice_que_corre_con_lo_viejo(mundo):
    rc, out = mundo(NUEVO)
    assert rc == 1 and "DISTINTO" in out and "PENDIENTE" not in out


def test_si_el_valor_no_llego_al_fichero_es_un_fallo(mundo):
    rc, out = mundo("otro-que-no-es", "--recien-cambiado")
    assert rc == 1 and "el fichero /opt/app/.env tiene otro valor" in out


def test_si_no_se_puede_leer_el_fichero_no_dice_que_este_escrito(mundo):
    rc, out = mundo("", "--recien-cambiado")
    assert rc == SIN_COMPARAR and "no se ha podido leer el fichero" in out and "escrito" not in out


# ── rotar ───────────────────────────────────────────────────────────────────

@pytest.fixture
def datos(toy, entorno):
    """app se reinicia sola; web, la reinicia su dueño."""
    (toy / "ops/vault-mapa.yaml").write_text(MAPA_ROTAR)
    return toy


def _vistas(monkeypatch, tras, sirve=True):
    """Lo que se pregunta al proceso vivo, y qué prueba funcional se hace. `sirve`: si el valor nuevo la pasa."""
    vivo, pruebas = [], []
    monkeypatch.setattr(rot, "verificar_vivo", lambda ct=None, secreto=None, recien=False: vivo.append((ct, recien)) or (tras if recien else True))
    monkeypatch.setattr(rot, "prueba_funcional", lambda ent, valor, etiqueta="": pruebas.append(etiqueta) or sirve or "ACTUAL" in etiqueta)
    monkeypatch.setattr(boveda_cli, "funciona_tras_arrancar", functools.partial(boveda_cli.funciona_tras_arrancar, espera=(2, 0)))
    return vivo, pruebas


def test_rotar_reinicia_solo_los_que_le_tocan_y_termina(datos, monkeypatch, capsys):
    vivo, pruebas = _vistas(monkeypatch, tras=None)
    anotados = R._escritor_falso(monkeypatch)
    reinicios = []
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: reinicios.append((str(ct), svc)) or True)
    assert registro.reinicia_el_dueno() == {("202", "web")}
    assert boveda_cli.rotar("app_token", True, "prueba") == 0
    out = R.sin_color(capsys.readouterr().out)
    assert reinicios == [("201", "app")] and len(anotados) == 2
    assert "Reinicios: app@CT201 · lo reinicias tú: web@CT202" in out
    assert "FALTA QUE REINICIES: web@CT202" in out and "ningún lector" not in out
    assert "Hazlo ya: los demás ya usan el nuevo" in out and NO_PASA not in out
    assert vivo == [(None, False), (None, True)]
    assert pruebas == ["con el valor ACTUAL", "con el valor NUEVO (intento 1)"]            # app ya usa el nuevo
    assert diario.abiertas() == {} and diario.leer()[-1]["resultado"] == "completada"
    assert next(e["estado"] for e in diario.leer() if e.get("destino") == "verificado") == boveda_cli.SIN_VERIFICAR


def test_si_el_valor_nuevo_no_sirve_a_los_demas_lo_dice_y_no_queda_abierta(datos, monkeypatch, capsys):
    """La clave maestra de LiteLLM: la usan LiteLLM, que la bóveda reinicia, y el Panel, que no."""
    _, pruebas = _vistas(monkeypatch, tras=None, sirve=False)
    R._escritor_falso(monkeypatch)
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: True)
    assert boveda_cli.rotar("app_token", True, "prueba") == 0
    assert pruebas[1:] == ["con el valor NUEVO (intento 1)", "con el valor NUEVO (intento 2)"]
    assert NO_PASA in R.sin_color(capsys.readouterr().out) and diario.abiertas() == {}


@pytest.mark.parametrize("quien", ["boveda", "rotar.py"])
def test_si_todos_esperan_a_su_dueno_no_se_prueba_el_proceso_viejo(datos, monkeypatch, capsys, quien):
    (datos / "ops/vault-mapa.yaml").write_text(MAPA_TODOS)
    _, pruebas = _vistas(monkeypatch, tras=None, sirve=False)
    R._escritor_falso(monkeypatch)
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: pytest.fail("no le toca"))
    assert (boveda_cli.rotar("app_token", True, "prueba") if quien == "boveda" else rot.rotar("app_token", True)) == 0
    out = R.sin_color(capsys.readouterr().out)
    assert pruebas == ["con el valor ACTUAL"]
    assert "app@CT201, web@CT202" in out and "el nuevo está sin probar" in out and NO_PASA not in out and "Hazlo ya" not in out


def test_si_a_un_servicio_que_reinicia_su_dueno_no_le_llega_el_valor_queda_abierta(datos, monkeypatch, capsys):
    _vistas(monkeypatch, tras=False)
    R._escritor_falso(monkeypatch)
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: True)
    assert boveda_cli.rotar("app_token", True, "prueba") == 1 and len(diario.abiertas()) == 1


@pytest.mark.parametrize("sirve", [True, False])
def test_rotar_py_tampoco_lo_deshace(datos, monkeypatch, capsys, sirve):
    vivo, pruebas = _vistas(monkeypatch, tras=None, sirve=sirve)
    ordenes = []
    real = rot.correr

    def correr(cmd, entrada_txt=None, t=400):
        ordenes.append(" ".join(map(str, cmd)))
        if "boveda.motor.desplegador" in ordenes[-1]:
            return R.subprocess.CompletedProcess(cmd, 0, "reinicio: ninguno en web. El servicio sigue con el .env anterior\n", "")
        return real(cmd, entrada_txt, t)
    monkeypatch.setattr(rot, "correr", correr)
    viejo = R.claro_del_vault(datos)["APP_TOKEN"]
    assert rot.rotar("app_token", True) == 0
    out = R.sin_color(capsys.readouterr().out)
    assert R.claro_del_vault(datos)["APP_TOKEN"] != viejo and "Revirtiendo" not in out
    assert "FALTA QUE REINICIES: web@CT202" in out and "reinicio: ninguno en web" in out
    assert {r for _, r in vivo} == {False, True} and "con el valor NUEVO" in pruebas
    assert (NO_PASA in out) is not sirve


@pytest.mark.parametrize("sirve", [True, False])
def test_una_contrasena_derivada_tampoco_se_deshace(sirve, monkeypatch, capsys):
    """_aplicar_derivada, con lo que toca fuera sustituido: un destino lo reinicia la bóveda y otro su dueño."""
    ent = {"destinos": [{"ct": 201, "servicio": "app"}, {"ct": 202, "servicio": "web"}]}
    monkeypatch.setattr(registro, "reinicia_el_dueno", lambda mapa=None: {("202", "web")})
    monkeypatch.setattr(rot, "escribir_vault", lambda v: True)
    monkeypatch.setattr(rot, "_sops", lambda: type("S", (), {"read_bytes": lambda s: b"", "relative_to": lambda s, r: "x"})())
    monkeypatch.setattr(rot, "_d", lambda: type("D", (), {"raiz": "/"})())
    monkeypatch.setattr(rot.enlaces, "escribir", lambda *a: pytest.fail("se ha deshecho"))
    monkeypatch.setattr(rot, "correr", lambda *a, **k: R.subprocess.CompletedProcess([], 0, "", ""))
    _vistas(monkeypatch, tras=None, sirve=sirve)
    assert rot._aplicar_derivada("admin", ent, {}, "viejo", "linea", "claro", ent["destinos"], ["201", "202"]) == 0
    out = R.sin_color(capsys.readouterr().out)
    assert "FALTA QUE REINICIES: web@CT202" in out and (NO_PASA in out) is not sirve


def test_de_punta_a_punta_en_un_secret_de_kubernetes(b, capsys, monkeypatch):
    K.en_marcha(b)
    assert K.desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    mapa = json.loads(json.dumps(K.MAPA))
    mapa["despliegues"]["api"]["reinicio"] = "ninguno"
    b.guardar(mapa, K.PLANTILLAS, {"DB": K.VIEJO, "WEB_TOKEN": K.OTRO})
    with b.cambiando() as d:
        d["reinicios"] = []

    def rotar():
        monkeypatch.setattr(sys, "argv", ["boveda", "rotar", "db", "--aplicar", "--por", "prueba"])
        return boveda_cli.main(), R.sin_color(capsys.readouterr().out)
    rc, out = rotar()
    nuevo = b.valores(K.API)["DB_PASSWORD"].decode()
    assert rc == 0 and nuevo != K.VIEJO and b.d["reinicios"] == [], out
    assert f"FALTA QUE REINICIES: api@CT{K.NOMBRE}" in out and "no arrancó bien" not in out and nuevo not in out
    assert diario.abiertas() == {}
    # Sin reiniciarlo, otra rotación no se hace encima: dice qué falta.
    with b.cambiando() as d:
        for p in d["cargas"]:
            if p["kind"] == "Pod":
                p["status"]["containerStatuses"][0]["state"]["running"]["startedAt"] = "2026-01-01T00:00:00Z"
    rc, out = rotar()
    assert rc == 1 and f"Reinicia antes: api@CT{K.NOMBRE}" in out and b.valores(K.API)["DB_PASSWORD"].decode() == nuevo


# ── la web ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("secreto,cuerpo,dice,calla", [
    ("tienda_db", {}, "sigue con el anterior", "No lo revoques antes"),
    ("api_token", {"origen": "pegado", "seccion": "services", "valor": "valor-nuevo-de-juguete-1"}, "No lo revoques antes", "Hazlo ya"),
])
def test_la_web_dice_que_falta_reiniciar(abierto, doble, secreto, cuerpo, dice, calla):
    with doble.escritor("prueba"):
        doble.editar_mapa(lambda t: re.sub(r"(?m)^(  tienda:\n)", r"\1    reinicio: ninguno\n", t))
    assert doble.mapa()["despliegues"]["tienda"]["reinicio"] == "ninguno"
    _copias_ok(abierto, secreto)
    html = abierto.post(f"/secretos/{secreto}/rotar/ensayo", cuerpo).get_data(as_text=True)
    out = abierto.post(f"/secretos/{secreto}/rotar/aplicar", {"pendiente": _pendiente(html)}).get_data(as_text=True)
    assert "FALTA QUE REINICIES: tienda en 201" in out and dice in out and calla not in out
    assert "Hecho" in out and "PENDIENTE" in out and "no sabe leer ninguno" not in out


def _rotar_en_la_web(abierto, doble, secreto):
    _copias_ok(abierto, secreto)
    html = abierto.post(f"/secretos/{secreto}/rotar/ensayo", {}).get_data(as_text=True)
    return abierto.post(f"/secretos/{secreto}/rotar/aplicar", {"pendiente": _pendiente(html)}).get_data(as_text=True)


def _compartida(doble, reinicio):
    """tienda_db la usa también «notas», que se queda con `reinicio`."""
    with doble.escritor("prueba"):
        doble.editar_mapa(lambda t: re.sub(r"(?m)^(  notas:\n)", rf"\1    reinicio: {reinicio}\n", t).replace(
            "      var: DB_PASSWORD\n", "      var: DB_PASSWORD\n    - ct: 202\n      servicio: notas\n      var: DB_PASSWORD\n"))


def test_la_web_pide_reiniciar_ya_si_los_demas_usan_el_nuevo(abierto, doble):
    _compartida(doble, "ninguno")
    out = _rotar_en_la_web(abierto, doble, "tienda_db")
    assert "FALTA QUE REINICIES: notas en 202" in out and "Hazlo ya: los demás ya usan el nuevo" in out and "Hecho" in out


def test_la_web_lo_dice_tambien_si_el_fichero_se_ha_podido_comparar(abierto, doble, monkeypatch):
    """Un fichero de otro formato coincide, y su servicio sigue sin reiniciar."""
    _compartida(doble, "ninguno")
    monkeypatch.setattr(doble, "verificar", lambda secreto=None, recien=False: (Resultado(0, "Todo coincide"), []))
    assert "FALTA QUE REINICIES: notas en 202" in _rotar_en_la_web(abierto, doble, "tienda_db")


@pytest.mark.parametrize("copias", [False, True])
def test_si_no_pasa_la_prueba_la_web_no_dice_hecho(abierto, doble, monkeypatch, copias):
    _compartida(doble, "ninguno")
    real = doble.rotar_interna

    def rotar(nombre, aplicar, clave, por=""):
        r, plan = real(nombre, aplicar, clave, por)
        return (Resultado(3 if copias else 0, f"{NO_PASA}. Reinicia lo que falta"), plan) if aplicar else (r, plan)
    monkeypatch.setattr(doble, "rotar_interna", rotar)
    out = _rotar_en_la_web(abierto, doble, "tienda_db")
    assert "Falló" in out and "Hecho" not in out and "no pasa su prueba" in out and "revisa la operación" not in out
