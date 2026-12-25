"""0.8.7: varios programas en un CT. Un principal (el del healthcheck y el --rollback) y tantos secundarios como
ficheros; antes, uno de cada. Lo que sigue sin valer: dos programas en el mismo fichero, dos principales y un
secundario sin principal."""
import io
import sys
import textwrap

import pytest
import yaml

from boveda import despliegues as DESP
from boveda.motor import desplegador as D
from boveda.motor import registro, render
from dobles import Destino

import test_072_explorar as EX
from test_072_explorar import con_destino  # noqa: F401  (fixture)
from test_motor_desplegador import SECRETO, sin_fallos_al_arrancar


# ── el registro ────────────────────────────────────────────────────────────────────────────────

def test_un_ct_admite_un_principal_y_varios_secundarios():
    d = DESP.normalizar({"app": {"ct": 139, "env": "/a/backend.env"},
                         "cron": {"ct": 139, "env": "/a/secretos.env", "secundario": True},
                         "pat": {"ct": 139, "env": "/a/supabase-pat.env", "secundario": True}})
    assert [n for n, e in d.items() if e["secundario"]] == ["cron", "pat"]


def test_dos_programas_en_el_mismo_fichero_no():
    with pytest.raises(DESP.ErrorDespliegues, match="mismo fichero"):
        DESP.normalizar({"app": {"ct": 139, "env": "/a/.env"},
                         "otro": {"ct": 139, "env": "/a/.env", "secundario": True}})
    # El mismo fichero en otro CT es otro fichero.
    assert len(DESP.normalizar({"a": {"ct": 1, "env": "/a/.env"}, "b": {"ct": 2, "env": "/a/.env"}})) == 2


def test_siguen_sin_valer_dos_principales_ni_secundarios_sueltos():
    with pytest.raises(DESP.ErrorDespliegues, match="principales"):
        DESP.normalizar({"a": {"ct": 1, "env": "/a/.env"}, "b": {"ct": 1, "env": "/b/.env"}})
    with pytest.raises(DESP.ErrorDespliegues, match="no tiene servicio principal"):
        DESP.normalizar({"a": {"ct": 1, "env": "/a/.env", "secundario": True},
                         "b": {"ct": 1, "env": "/b/.env", "secundario": True}})


def test_las_tablas_del_desplegador_con_varios_secundarios(tmp_path):
    f = tmp_path / "mapa.yaml"
    f.write_text(textwrap.dedent("""\
        despliegues:
          app: {ct: 201, env: /opt/app/.env}
          w1: {ct: 201, env: /opt/app/w1.env, secundario: true}
          w2: {ct: 201, env: /opt/app/w2.env, secundario: true}
        """))
    assert registro.secundarios_por_ct(f) == {"201": [("w1", "/opt/app/w1.env"), ("w2", "/opt/app/w2.env")]}
    t = registro.tablas_deployer(f)
    assert t["CT_SVC"] == {"201": "app"} and t["CT_SVC2"] == {"201": "w1"} and t["CT_RUTA2"] == {"201": "/opt/app/w1.env"}


# ── el desplegador ─────────────────────────────────────────────────────────────────────────────

REGISTRO = textwrap.dedent("""\
    services:
      app_token: {rotacion: interna, destinos: [{ct: 201, servicio: app, var: TOKEN}, {ct: 201, servicio: w1, var: TOKEN},
                                                {ct: 201, servicio: w2, var: TOKEN}]}
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
      w1: {ct: 201, env: /opt/app/w1.env, secundario: true}
      w2: {ct: 201, env: /opt/app/w2.env, secundario: true}
    """)


@pytest.fixture
def datos(tmp_path, monkeypatch):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops/vault-mapa.yaml").write_text(REGISTRO)
    (tmp_path / "boveda.yaml").write_text("topologia:\n  nodo_por_defecto: nodo1\n")
    for svc in ("app", "w1", "w2"):
        (tmp_path / "services" / svc).mkdir(parents=True)
        (tmp_path / "services" / svc / ".env.template").write_text("TOKEN=${SECRET:app_token}\n")
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    monkeypatch.setattr(render, "cargar_secrets", lambda d=None, avisos=None: {"APP_TOKEN": SECRETO})
    return tmp_path


def _destino():
    d = sin_fallos_al_arrancar(Destino())
    d.unidades.update({"w1": "active", "w2": "active"})
    return d


def correr(argv, destino, monkeypatch):
    monkeypatch.setattr(D.proxmox, "ProxmoxSsh", lambda *a, **k: destino)
    monkeypatch.setattr(D.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    return D.main(argv)


def test_se_comparan_escriben_y_reinician_todos(datos, monkeypatch):
    d = _destino()
    # 0.9.9: LOG está en la máquina y no en la plantilla: hay que confirmar que se quita.
    assert correr(["201", "--aplicar", "--desatendido", "--quitar", "LOG"], d, monkeypatch) == 0
    ops = d.operaciones()
    assert ops.count("leer") == 3 and ops.count("escribir") == 3
    assert ops.index("escribir") > max(i for i, o in enumerate(ops) if o == "leer"), "se compara todo antes"
    assert [a for o, a, _ in d.llamadas if o == "reiniciar"] == [["w1"], ["w2"], ["app-backend"]]


def test_si_falla_el_ultimo_no_se_escribe_ninguno(datos, monkeypatch):
    (datos / "services/w2/.env.template").write_text("A=${SECRET:no_hay}\n")
    d = _destino()
    assert correr(["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "escribir" not in d.operaciones() and d.cerrojo is None


def test_reiniciar_uno_de_los_secundarios(datos, monkeypatch):
    d = _destino()
    assert correr(["201", "--reiniciar", "--servicio", "w2", "--aplicar"], d, monkeypatch) == 0
    assert [a for o, a, _ in d.llamadas if o == "reiniciar"] == [["w2"]]


# ── la web ─────────────────────────────────────────────────────────────────────────────────────

def _nuevo(abierto, svc, ruta):
    return abierto.post("/programas/nuevo", {"servicio": svc, "ct": "201", "ruta": ruta, "reinicio": "ninguno",
                                             "v0_var": f"{svc.upper()}_TOK", "v0_origen": "generado"})


def test_varios_programas_nuevos_en_un_ct(abierto, doble):
    assert _nuevo(abierto, "uno", "/opt/uno/.env").status_code == 200
    assert _nuevo(abierto, "dos", "/opt/dos/.env").status_code == 200
    desp = yaml.safe_load(doble.texto_mapa)["despliegues"]
    assert desp["uno"]["secundario"] is True and desp["dos"]["secundario"] is True
    DESP.normalizar(desp)


def test_retirar_el_principal_asciende_al_primer_secundario(abierto, doble):
    from test_web_flujos import _pendiente
    assert _nuevo(abierto, "uno", "/opt/uno/.env").status_code == 200
    assert _nuevo(abierto, "dos", "/opt/dos/.env").status_code == 200
    html = abierto.post("/programas/tienda/retirar/ensayo", {}).get_data(as_text=True)
    assert abierto.post("/programas/tienda/retirar/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    desp = yaml.safe_load(doble.texto_mapa)["despliegues"]
    assert "tienda" not in desp and not desp["uno"].get("secundario") and desp["dos"]["secundario"] is True


def test_retirar_un_secundario_no_toca_al_principal(abierto, doble):
    from test_web_flujos import _pendiente
    assert _nuevo(abierto, "uno", "/opt/uno/.env").status_code == 200
    html = abierto.post("/programas/uno/retirar/ensayo", {}).get_data(as_text=True)
    assert abierto.post("/programas/uno/retirar/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    desp = yaml.safe_load(doble.texto_mapa)["despliegues"]
    assert "uno" not in desp and not desp["tienda"].get("secundario")


def test_importar_un_segundo_fichero_de_la_misma_carpeta(con_destino, doble):  # noqa: F811
    assert EX._importar(con_destino).status_code == 200
    doble.env_guest["/srv/app/secretos.env"] = "CRON_SECRET=x\n"
    html = con_destino.get("/maquinas/vps-web/importar?ruta=/srv/app/secretos.env").get_data(as_text=True)
    assert 'value="app-secretos"' in html, "con «app» ya tomado, propone el nombre del fichero"
    r = con_destino.post("/maquinas/vps-web/importar", {"ruta": "/srv/app/secretos.env", "servicio": "app-secretos", "vistas": "CRON_SECRET",
                                                        "reinicio": "ninguno", "accion_CRON_SECRET": "secreto",
                                                        "nombre_CRON_SECRET": "app_cron_secret"})
    assert r.status_code == 200, r.get_data(as_text=True)[-600:]
    desp = doble.mapa()["despliegues"]
    assert desp["app-secretos"] == {"ct": "vps-web", "env": "/srv/app/secretos.env", "reinicio": "ninguno",
                                    "secundario": True}
    assert not desp["app"].get("secundario")
