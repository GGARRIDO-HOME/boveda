"""0.8.11: «Comprobar los destinos» con varios programas por CT y con PEM en un .env.

- Una variable de un programa secundario que el proceso no tiene en su entorno se busca en el .env de SU programa, no
  en el del principal (salía n/d: CRON_SECRET y SUPABASE_ACCESS_TOKEN del CT 139).
- Un PEM en un .env (formato env_ml, saltos escapados) es el mismo valor que el del vault con saltos de verdad (salía
  DISTINTO: los JWT del CT 121)."""
import textwrap

from boveda.motor.verificacion import vivo

from test_motor_verificacion import _escribir, _vivo, por_orden, ssh, toy, VALOR_APP  # noqa: F401  (fixtures)

PEM = "-----BEGIN PUBLIC KEY-----\nMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA\n-----END PUBLIC KEY-----"

MAPA = textwrap.dedent("""\
    esquema: 1
    services:
      app_token:
        origen: {clave: APP_TOKEN}
        captura: "extraer de app"
        destinos:
          - {ct: 201, var: TOKEN, servicio: app}
      otro:
        origen: {clave: OTRO}
        captura: "extraer de cron"
        destinos:
          - {ct: 201, var: OTRO, servicio: cron}
      jwt_pub:
        origen: {clave: JWT_PUB}
        captura: "extraer de app"
        destinos:
          - {ct: 201, var: JWT_PUBLIC_KEY_PEM, servicio: app, fichero: /opt/app/.env, multilinea: true, formato: env_ml}
    despliegues:
      app: {ct: 201, env: /opt/app/.env}
      cron: {ct: 201, env: /opt/app/cron.env, secundario: true}
    """)


def _sops():
    from test_motor_verificacion import INFRA, OTRO_VALOR, VALOR_APP
    import json
    return {"services.sops.env": f"APP_TOKEN={VALOR_APP}\nOTRO={OTRO_VALOR}\nJWT_PUB={json.dumps(PEM)[1:-1]}\n",
            "infrastructure.sops.yaml": INFRA}


def test_la_variable_de_un_secundario_se_busca_en_su_fichero(toy, ssh, capsys, monkeypatch):
    from test_motor_verificacion import OTRO_VALOR, VALOR_APP
    _escribir(toy, MAPA)
    escapado = PEM.replace("\n", "\\n")
    ssh(sops=_sops(), cts={"201": {}}, ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\nJWT_PUBLIC_KEY_PEM=\"{escapado}\"\n",
                                                  "/opt/app/cron.env": f"OTRO={OTRO_VALOR}\n"})
    monkeypatch.setattr(vivo, "proceso_mas_viejo_que", lambda *a, **k: None)
    _, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert "(en /opt/app/cron.env)" in out and "ni en el entorno ni en un fichero conocido" not in out


def test_un_pem_escapado_en_un_env_es_el_mismo_valor(toy, ssh, capsys, monkeypatch):
    from test_motor_verificacion import OTRO_VALOR, VALOR_APP
    _escribir(toy, MAPA)
    escapado = PEM.replace("\n", "\\n") + "\\n"         # como en el CT 121: con el salto final, escapado
    ssh(sops=_sops(), cts={"201": {}}, ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\nJWT_PUBLIC_KEY_PEM=\"{escapado}\"\n",
                                                  "/opt/app/cron.env": f"OTRO={OTRO_VALOR}\n"})
    monkeypatch.setattr(vivo, "proceso_mas_viejo_que", lambda *a, **k: None)
    _, out = _vivo(capsys, monkeypatch, "--ct", "201")
    linea = next(l for l in out.splitlines() if "JWT_PUBLIC_KEY_PEM" in l and ("OK" in l or "DISTINTO" in l))
    assert "OK" in linea, out


def test_la_ruta_de_cada_programa():
    rutas = {"201": "/a/.env", ("201", "app"): "/a/.env", ("201", "cron"): "/a/cron.env"}
    assert vivo._ruta(rutas, 201, "cron", None) == "/a/cron.env"
    assert vivo._ruta(rutas, 201, "", None) == "/a/.env"
    assert vivo._ruta(rutas, 201, "cron", "/x") == "/x"


# ── 0.8.12: el nodo mismo ─────────────────────────────────────────────────────────────────────────────────────────

MAPA_NODO = textwrap.dedent("""\
    esquema: 1
    services:
      app_token:
        origen: {clave: APP_TOKEN}
        captura: "extraer de app"
        destinos:
          - {ct: nodo1, fichero: /etc/postfix/sasl_passwd, formato: postfix_sasl}
    despliegues: {}
    """)


def test_el_sasl_passwd_del_nodo_se_lee_sin_pedir_vivo(toy, ssh, por_orden, capsys, monkeypatch):
    _escribir(toy, MAPA_NODO)
    ssh()
    t = por_orden(ficheros={"/etc/postfix/sasl_passwd": f"[smtp.ejemplo.org]:587 avisos@ejemplo.org:{VALOR_APP}\n"})
    real_vivo = t.vivo

    def vivo_como_el_nodo(lugar, *a, **k):          # la orden forzada de verdad: `vivo` solo va a un CT
        if lugar.objetivo == "nodo":
            raise t.op.OrdenRechazada("esa operación solo va a un CT")
        return real_vivo(lugar, *a, **k)
    t.vivo = vivo_como_el_nodo
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "nodo1")
    assert "SIN RESPUESTA" not in out and "coinciden 1 · DISTINTOS 0" in out, out
    assert ("leer", "nodo", "/etc/postfix/sasl_passwd") in t.pedidos
    assert VALOR_APP not in out
