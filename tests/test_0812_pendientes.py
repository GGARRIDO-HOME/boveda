"""0.8.12: lo que Diagnóstico daba por pendiente sin serlo, y el PEM de un .env que «Aplicar» quitaba.

- Las subclaves `base__algo` de un secreto del mapa no son «valores sin secreto» (pdm_tokens__n5…).
- «Simular los pendientes» repite también las simulaciones que no salieron alineadas (una vieja, de antes de adoptar o
  de entregar), y «Volver a simular todas» las repite todas.
- El render de un programa lleva sus variables multilínea (destino env_ml) escapadas como las escribe la entrega:
  antes la plantilla las tenía como comentario y el .env entregado salía sin ellas (CT 121).
"""
import re

from boveda import app as A
from boveda.motor import render
from boveda.motor.escritores import formatos

PEM = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\nAbCdEf==\n-----END PRIVATE KEY-----"


# ── Sobrantes: las subclaves ───────────────────────────────────────────────────────────────────────────────────────

def test_una_subclave_de_un_secreto_del_mapa_no_sobra(abierto, doble):
    doble.vault["infrastructure"]["cert_key__dos"] = "x"
    doble.vault["infrastructure"]["suelta__dos"] = "y"
    doble.vault["services"]["API_TOKEN__VIEJO"] = "z"
    html = abierto.get("/vault/sobrantes").get_data(as_text=True)
    filas = set(re.findall(r"<tr><td><code>([A-Za-z_]+)</code></td>", html))
    assert "cert_key__dos" not in filas and "API_TOKEN__VIEJO" not in filas
    assert "suelta__dos" in filas                     # su base no está en el mapa: esa sí sobra


# ── Simular los pendientes ─────────────────────────────────────────────────────────────────────────────────────────

def test_simular_los_pendientes_repite_las_que_no_salieron_alineadas(abierto, doble):
    doble.solo_ct[201] = ["SOLO_AQUI"]
    abierto.post("/entregar/ensayo", {"ct": "201"})
    abierto.post("/entregar/ensayo", {"ct": "202"})
    html = abierto.get("/infraestructura").get_data(as_text=True)
    assert 'data-clave="diferencias"' in abierto.get("/").get_data(as_text=True)   # 201 salió PARCIAL
    antes201, antes202 = doble.llamadas.count(("ensayo", 201)), doble.llamadas.count(("ensayo", 202))
    abierto.post("/salud/simular", {})
    assert doble.llamadas.count(("ensayo", 201)) == antes201 + 1
    assert doble.llamadas.count(("ensayo", 202)) == antes202   # 202 salió IDENTICO: no se repite


def test_volver_a_simular_todas(abierto, doble):
    doble.solo_ct = {}
    abierto.post("/entregar/ensayo", {"ct": "201"})
    abierto.post("/entregar/ensayo", {"ct": "202"})
    html = abierto.get("/infraestructura").get_data(as_text=True)          # 0.8.14: en Infraestructura
    assert 'name="todo" value="1"' in html and "Simular los pendientes</button>" not in html
    antes = doble.llamadas.count(("ensayo", 202))
    abierto.post("/salud/simular", {"todo": "1"})
    assert doble.llamadas.count(("ensayo", 202)) == antes + 1


def test_una_entrega_posterior_se_dice_en_la_tabla(abierto, doble):
    doble.solo_ct[201] = ["SOLO_AQUI"]
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    pendiente = re.search(r'name="pendiente" value="([^"]+)"', html).group(1)
    assert abierto.post("/entregar/aplicar", {"pendiente": pendiente, "quitar_solo_ct": "1"}).status_code == 200
    html = abierto.get("/salud").get_data(as_text=True)
    # 0.8.14 (A2): la entrega ya vuelve a simular: no queda un «vuelve a simular para confirmarlo».
    assert "vuelve a simular para confirmarlo" not in html and "SOLO_AQUI" in html


# ── Render: las variables env_ml ───────────────────────────────────────────────────────────────────────────────────

MAPA_ML = """services:
  app_token:
    destinos: [{ct: 201, servicio: app, var: TOKEN}]
  app_jwt:
    destinos: [{ct: 201, servicio: app, var: JWT_KEY, multilinea: true, formato: env_ml}]
despliegues:
  app: {ct: 201, env: /opt/app/.env}
"""


def _datos(tmp_path, monkeypatch, plantilla):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops/vault-mapa.yaml").write_text(MAPA_ML)
    (tmp_path / "boveda.yaml").write_text("topologia:\n  nodo_por_defecto: nodo1\n")
    (tmp_path / "services/app").mkdir(parents=True)
    (tmp_path / "services/app/.env.template").write_text(plantilla)
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))


def _como_la_entrega(var, valor):
    return formatos._aplicar_env_ml("env_ml", f"{var}=viejo\n", var, None, valor).rstrip("\n")


def test_el_render_lleva_el_pem_en_su_hueco_como_lo_escribe_la_entrega(tmp_path, monkeypatch):
    _datos(tmp_path, monkeypatch, "A=1\n# JWT_KEY — multilínea (PEM)\n# JWT_KEY=...\nTOKEN=${SECRET:app_token}\n")
    sops = PEM.replace("\n", "\\n")                                  # así sale de `sops -d` en un .env
    r = render.renderizar("app", secrets={"APP_TOKEN": "t0k3n", "APP_JWT": sops})
    assert r.rc == 0, r.avisos
    lineas = r.texto.splitlines()
    assert lineas == ["A=1", _como_la_entrega("JWT_KEY", PEM), "TOKEN=t0k3n"]
    assert lineas[1].endswith('-----END PRIVATE KEY-----\\n"') and "\n" not in lineas[1]


def test_sin_hueco_va_al_final_y_si_la_plantilla_la_trae_manda_la_plantilla(tmp_path, monkeypatch):
    _datos(tmp_path, monkeypatch, "TOKEN=${SECRET:app_token}\n")
    r = render.renderizar("app", secrets={"APP_TOKEN": "t", "APP_JWT": PEM})
    assert r.rc == 0 and r.texto.splitlines()[-1] == _como_la_entrega("JWT_KEY", PEM)
    (tmp_path / "services/app/.env.template").write_text("TOKEN=${SECRET:app_token}\nJWT_KEY=fijo\n")
    r = render.renderizar("app", secrets={"APP_TOKEN": "t", "APP_JWT": PEM})
    assert r.rc == 0 and r.texto == "TOKEN=t\nJWT_KEY=fijo\n"


def test_si_no_se_puede_leer_el_pem_no_se_renderiza(tmp_path, monkeypatch):
    _datos(tmp_path, monkeypatch, "TOKEN=${SECRET:app_token}\n# JWT_KEY=...\n")
    r = render.renderizar("app", secrets={"APP_TOKEN": "t"})
    assert r.rc == 1 and "Faltan secretos: APP_JWT" in r.avisos[-1]   # antes: un .env sin la línea
