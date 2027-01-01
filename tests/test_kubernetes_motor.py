"""0.15.0: el motor con servicios en Kubernetes: simular, entregar, importar, rotar y volver atrás. Con sops y age de verdad; el
servidor, el de banco_kubernetes.py."""
import json
import re
import subprocess
import sys

import pytest
import yaml

import banco_kubernetes
from banco_kubernetes import AHORA, API, NOMBRE, WEB, Cluster, usa
from boveda.conectores import elegir
from boveda.conectores import operaciones as op
from boveda.motor import adopcion, datos as D, desplegador, huellas, nodos

VIEJO, OTRO = "clave-vieja-1234567890abcdef", "otra-clave-0987654321fedcba"
MAPA = {"services": {
    "db": {"rotacion": "interna", "destinos": [{"ct": NOMBRE, "servicio": "api", "var": "DB_PASSWORD"},
                                               {"ct": NOMBRE, "servicio": "api", "var": "DATABASE_URL",
                                                "plantilla": "postgres://api:{}@db/api"}]},
    "web_token": {"rotacion": "externa", "destinos": [{"ct": NOMBRE, "servicio": "web", "var": "admin-token"}]}},
    "despliegues": {"api": {"ct": NOMBRE, "env": API, "reinicio": "kubernetes"},
                    "web": {"ct": NOMBRE, "env": WEB, "reinicio": "kubernetes", "secundario": True}}}
PLANTILLAS = {"api": "# lo de la api\nDB_PASSWORD=${SECRET:db}\nDATABASE_URL=postgres://api:${SECRET:db}@db/api\nLOG=info\n",
              "web": "admin-token=${SECRET:web_token}\n"}


def correr(*cmd, cwd, entrada=None):
    return subprocess.run(cmd, cwd=cwd, input=entrada, capture_output=True, text=True, check=True).stdout


@pytest.fixture
def b(tmp_path, monkeypatch):
    """El servidor, y un repo de datos con su vault cifrado."""
    k = Cluster(tmp_path, monkeypatch)
    k.conectar(tmp_path, monkeypatch)
    k.datos = tmp_path / "datos"
    for d in ("ops", "vault/sops"):
        (k.datos / d).mkdir(parents=True)
    correr("age-keygen", "-o", str(tmp_path / "clave"), cwd=tmp_path)
    publica = correr("age-keygen", "-y", str(tmp_path / "clave"), cwd=tmp_path).strip()
    (k.datos / ".sops.yaml").write_text(f"creation_rules:\n  - age: {publica}\n")
    (k.datos / "vault/pimienta").write_bytes(b"p" * 32)
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", str(tmp_path / "clave"))
    monkeypatch.setenv("BOVEDA_DATOS", str(k.datos))
    monkeypatch.setattr(desplegador.time, "sleep", lambda s: None)
    monkeypatch.setattr(huellas, "cargar_pimienta", lambda *a, **kw: b"p" * 32)
    # Firmar la configuración es otra prueba (abajo): aquí el servidor ya tiene la suya.
    monkeypatch.setattr(elegir.OrdenFirmada, "asegurar_configuracion", lambda self, nodo: None)
    banco_kubernetes.en_este_proceso(monkeypatch)
    k.guardar = lambda mapa, plantillas, vault: _guardar(k, mapa, plantillas, vault)
    k.guardar(MAPA, PLANTILLAS, {"DB": VIEJO, "WEB_TOKEN": OTRO})
    return k


def _guardar(k, mapa, plantillas, vault):
    # La rotación edita el mapa como texto: una línea por campo, como lo escribe la web.
    (k.datos / "ops/vault-mapa.yaml").write_text(yaml.safe_dump(mapa, sort_keys=False))
    for svc, t in plantillas.items():
        (k.datos / "services" / svc).mkdir(parents=True, exist_ok=True)
        (k.datos / "services" / svc / ".env.template").write_text(t)
    (k.datos / "vault/sops/services.sops.env").write_text(correr(
        "sops", "encrypt", "--input-type", "dotenv", "--output-type", "dotenv", "--filename-override", "vault/sops/services.sops.env",
        "/dev/stdin", cwd=k.datos, entrada="".join(f"{n}={v}\n" for n, v in vault.items())))


def desplegar(capsys, *args):
    rc = desplegador.main([NOMBRE, *args])
    o = capsys.readouterr()
    return rc, o.out + o.err


def en_marcha(k):
    k.carga("Deployment", "api", usa("api-env"), 2)
    k.carga("Deployment", "web", usa("web-env"))


# ── simular y entregar ──────────────────────────────────────────────────────────────────────────────

def test_simular_no_toca_nada_y_dice_quien_lo_usa(b, capsys):
    b.secret(API, {"DB_PASSWORD": "x", "LOG": "info"})
    en_marcha(b)
    rc, texto = desplegar(capsys)
    assert rc == 0 and "NUEVO" in texto and "DIFF  DB_PASSWORD" in texto and "lo usan: deployment/api" in texto
    assert b.valores(WEB) is None and not {"patch", "create", "rollout"} & set(" ".join(b.ordenes().split('"')).split())


def test_entregar_crea_y_cambia_y_reinicia_lo_que_lo_usa(b, capsys):
    b.secret(API, {"DB_PASSWORD": "x", "DATABASE_URL": "y", "LOG": "info"})
    en_marcha(b)
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == 0, texto
    assert b.valores(API) == {"DB_PASSWORD": VIEJO.encode(), "DATABASE_URL": f"postgres://api:{VIEJO}@db/api".encode(), "LOG": b"info"}
    assert b.valores(WEB) == {"admin-token": OTRO.encode()}
    assert sorted(b.d["reinicios"]) == ["deployment/api", "deployment/web"] and texto.count("HEALTHY") == 2
    assert VIEJO not in texto and OTRO not in texto


def test_lo_que_no_cambia_ni_se_escribe_ni_se_reinicia(b, capsys):
    en_marcha(b)
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    rv, reinicios = b.d["rv"], len(b.d["reinicios"])
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == 0 and "sin cambios" in texto and b.d["rv"] == rv and len(b.d["reinicios"]) == reinicios
    b.guardar(MAPA, PLANTILLAS, {"DB": VIEJO, "WEB_TOKEN": "nuevo-token-de-la-web-1"})
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    assert b.d["reinicios"][reinicios:] == ["deployment/web"], "la api ni se entera"


def test_si_un_reinicio_se_quedo_a_medias_se_vuelve_a_intentar(b, capsys):
    """El Secret ya es el nuevo, pero los pods arrancaron antes: entregar otra vez tiene que reiniciarlos."""
    en_marcha(b)
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    with b.cambiando() as d:
        for p in d["cargas"]:
            if p["kind"] == "Pod" and p["metadata"]["name"].startswith("web"):
                p["status"]["containerStatuses"][0]["state"]["running"]["startedAt"] = "2026-01-01T00:00:00Z"
        d["reinicios"] = []
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0 and b.d["reinicios"] == ["deployment/web"]


def test_si_no_arranca_se_dice_cual_y_por_que(b, capsys):
    en_marcha(b)
    with b.cambiando() as d:
        d["arranca"] = False
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == 1 and "UNHEALTHY" in texto and "deployment/api 0/2 CrashLoopBackOff" in texto and "ROLLBACK AVAILABLE" in texto


def test_quitar_una_clave_que_un_servicio_necesita_se_dice_antes_de_tocar_nada(b, capsys):
    en_marcha(b)
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    b.carga("Deployment", "panel", usa("web-env", "admin-token"))
    rv = b.d["rv"]
    b.guardar(MAPA, {**PLANTILLAS, "web": "OTRA=1\n", "api": PLANTILLAS["api"] + "NUEVA=1\n"}, {"DB": VIEJO, "WEB_TOKEN": OTRO})
    for args in ((), ("--aplicar", "--desatendido", "--quitar", "admin-token")):
        rc, texto = desplegar(capsys, *args)
        assert rc == 1 and "deployment/panel no arranca sin admin-token" in texto
    assert b.d["rv"] == rv and "NUEVA" not in b.valores(API), "tampoco se escribe el de la api, que sí podía"


def test_lo_que_ya_estaba_caido_se_dice_y_no_frena_a_los_demas(b, capsys):
    en_marcha(b)
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    with b.cambiando() as d:                               # la api se cae sola, sin que nadie toque su Secret
        for o in d["cargas"]:
            if o["metadata"]["name"].startswith("api"):
                if o["kind"] == "Pod":
                    o["status"]["containerStatuses"] = [{"ready": False, "state": {"waiting": {"reason": "CrashLoopBackOff"}}}]
                else:
                    o["status"]["availableReplicas"] = 0
    b.guardar(MAPA, PLANTILLAS, {"DB": VIEJO, "WEB_TOKEN": "nuevo-token-de-la-web-1"})
    for args in ((), ("--aplicar", "--desatendido")):
        rc, texto = desplegar(capsys, *args)
        assert rc == 0 and "ya no estaba en marcha antes de tocar nada: deployment/api 0/2 CrashLoopBackOff" in texto, texto
    assert b.valores(WEB) == {"admin-token": b"nuevo-token-de-la-web-1"}


def test_lo_que_es_de_otro_se_dice_al_simular_y_no_se_despliega_nada(b, capsys):
    b.secret(API, {"DB_PASSWORD": "x", "LOG": "1", "DATABASE_URL": "x"}, metadata={"ownerReferences": [{"kind": "SealedSecret", "name": "x"}]})
    for args in ((), ("--previa",), ("--aplicar", "--desatendido")):
        rc, texto = desplegar(capsys, *args)
        assert rc == 1 and "SealedSecret/x" in texto
    assert b.valores(API)["DB_PASSWORD"] == b"x" and b.valores(WEB) is None


def test_una_clave_que_solo_esta_en_el_cluster_no_se_pierde_sin_confirmarlo(b, capsys):
    b.secret(API, {"DB_PASSWORD": "x", "extra-key": "1", "bin": b"\xff"})
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == desplegador.SE_PERDERIAN and "extra-key" in texto and b.valores(API)["DB_PASSWORD"] == b"x"
    assert desplegar(capsys, "--aplicar", "--desatendido", "--quitar", "extra-key")[0] == 0
    assert set(b.valores(API)) == {"DB_PASSWORD", "DATABASE_URL", "LOG", "bin"}


def test_volver_atras_devuelve_todos_los_que_cambiaron(b, capsys):
    b.secret(API, {"DB_PASSWORD": "a", "DATABASE_URL": "b", "LOG": "c"})
    b.secret(WEB, {"admin-token": "d"})
    en_marcha(b)
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == 0, texto
    sello = re.search(r"--rollback ([0-9]{8}-[0-9]{6})", texto).group(1)
    assert desplegar(capsys, "--rollback", "20200101-000000", "--aplicar")[0] == 1
    rc, texto = desplegar(capsys, "--rollback", sello, "--aplicar")
    assert rc == 0, texto
    assert b.valores(API) == {"DB_PASSWORD": b"a", "DATABASE_URL": b"b", "LOG": b"c"} and b.valores(WEB) == {"admin-token": b"d"}


def test_con_reinicio_ninguno_se_escribe_y_no_se_reinicia(b, capsys):
    mapa = json.loads(json.dumps(MAPA))
    for d in mapa["despliegues"].values():
        d["reinicio"] = "ninguno"
    b.guardar(mapa, PLANTILLAS, {"DB": VIEJO, "WEB_TOKEN": OTRO})
    en_marcha(b)
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    assert b.valores(WEB) == {"admin-token": OTRO.encode()} and "reinicios" not in b.d


# ── rotar ───────────────────────────────────────────────────────────────────────────────────────────

def test_rotar_cambia_todas_sus_claves_y_reinicia_una_vez(b, capsys, monkeypatch):
    from boveda.motor.rotacion import boveda_cli
    en_marcha(b)
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    with b.cambiando() as d:
        d["reinicios"] = []
    web = b.valores(WEB)
    monkeypatch.setattr(sys, "argv", ["boveda", "rotar", "db", "--aplicar", "--por", "prueba"])
    rc = boveda_cli.main()
    texto = capsys.readouterr().out
    assert rc == 0, texto
    v = b.valores(API)
    nuevo = v["DB_PASSWORD"].decode()
    assert nuevo != VIEJO and v["DATABASE_URL"].decode() == f"postgres://api:{nuevo}@db/api" and v["LOG"] == b"info"
    assert b.d["reinicios"] == ["deployment/api"] and b.valores(WEB) == web
    vault = correr("sops", "decrypt", "--input-type", "dotenv", "--output-type", "dotenv", "vault/sops/services.sops.env", cwd=b.datos)
    assert f"DB={nuevo}" in vault and nuevo not in texto and "SIN VERIFICAR" not in texto


def test_no_se_rota_encima_de_un_pod_que_sigue_con_lo_viejo(b, capsys, monkeypatch):
    from boveda.motor.rotacion import boveda_cli
    en_marcha(b)
    assert desplegar(capsys, "--aplicar", "--desatendido")[0] == 0
    with b.cambiando() as d:
        for p in d["cargas"]:
            if p["kind"] == "Pod":
                p["status"]["containerStatuses"][0]["state"]["running"]["startedAt"] = "2026-01-01T00:00:00Z"
    monkeypatch.setattr(sys, "argv", ["boveda", "rotar", "db", "--aplicar", "--por", "prueba"])
    assert boveda_cli.main() == 1 and "Deriva previa" in capsys.readouterr().out
    assert b.valores(API)["DB_PASSWORD"] == VIEJO.encode()


# ── importar lo que ya hay ──────────────────────────────────────────────────────────────────────────

def test_explorar_ensena_los_secret_y_solo_sus_nombres(b):
    b.secret(API, {"DB_PASSWORD": VIEJO, "tls.key": "x"})
    c = elegir.conector(D.Topologia())
    r = nodos.explorar(c, c.lugar(NOMBRE))
    assert [[f[0], f[3]] for f in r["ficheros"] if f[0].startswith("/kubernetes/")] == [[API, ["DB_PASSWORD", "tls.key"]]]
    assert VIEJO not in json.dumps(r)


def test_importar_un_secret_y_entregarlo_lo_deja_igual(b, capsys):
    pem = "-----BEGIN X-----\nabc\n-----END X-----\n"
    datos = {"DB_PASSWORD": 'con "comillas" y \\barra\\', "admin-password": "p", "tls.key": pem, "acaba": 'en"', "vacia": ""}
    b.secret(API, datos)
    en_marcha(b)
    r = adopcion.importar_env({"ct": NOMBRE, "ruta": API})
    assert r["ok"] and {v["nombre"]: v["gestionable"] for v in r["variables"]} == {
        "DB_PASSWORD": True, "admin-password": True, "tls.key": True, "acaba": True, "vacia": False}
    secretos = {"DB_PASSWORD": "s_db", "admin-password": "s_admin", "tls.key": "s_tls", "acaba": "s_acaba"}
    r = adopcion.importar_env({"ct": NOMBRE, "ruta": API, "secretos": secretos})
    assert r["ok"] and r["raras"] == [] and "comillas" not in r["plantilla"] and "abc" not in r["plantilla"]
    vault = {}
    for var, s in secretos.items():
        _, valor, _, err = adopcion.capturar_una((s, NOMBRE, "env_key", API, var, "services"))
        assert err is None and huellas.hp(valor.rstrip("\n"), b"p" * 32) == r["huellas"][var], var
        vault[s.upper()] = valor
    b.guardar({"services": {s: {"rotacion": "externa", "destinos": [{"ct": NOMBRE, "servicio": "api", "var": v}]} for v, s in secretos.items()},
               "despliegues": {"api": MAPA["despliegues"]["api"]}}, {"api": r["plantilla"]}, vault)
    rv = b.d["rv"]
    rc, texto = desplegar(capsys, "--aplicar", "--desatendido")
    assert rc == 0 and "sin cambios" in texto and b.d["rv"] == rv, texto
    assert b.valores(API) == {c: v.encode() for c, v in datos.items()}


# ── lo que no puede pasar ───────────────────────────────────────────────────────────────────────────

def test_en_modo_libre_un_secret_no_acaba_en_un_fichero(tmp_path, monkeypatch):
    k = Cluster(tmp_path, monkeypatch)
    k.conectar(tmp_path, monkeypatch, modo="libre")
    monkeypatch.setattr(op.SshLibre, "_argv", lambda *a: pytest.fail("no se manda ningún guion"))
    c = elegir.conector(D.Topologia())
    for pedir in (lambda: c.leer(c.lugar(NOMBRE), API), lambda: c.kubernetes_estado(c.lugar(NOMBRE), API),
                  lambda: c.escribir(c.lugar(NOMBRE), API, b"A=1\n", "0600", "nuevo", "20260101-000000")):
        with pytest.raises(op.NoCubierto, match="restringido"):
            pedir()


def test_la_configuracion_que_se_firma_lleva_los_secret_y_nada_mas(b):
    d = D.Datos.desde(b.datos)
    m = op.configuracion_nodo(d, NOMBRE, maquina=True)["maquina"]
    assert m["kubernetes"] == {API: "api", WEB: "web"} and m["ficheros"] == {API: "0600", WEB: "0600"}
    assert m["directorios_compose"] == [] and m["unidades"] == []


def test_un_formato_que_no_es_de_claves_no_se_escribe_en_un_secret(b):
    from boveda.motor import escritores
    b.secret(API, {"A": "1"})
    assert not escritores.escribir_resultado(NOMBRE, "fichero", API, "todo", conector=elegir.conector(D.Topologia())).ok
    assert b.valores(API) == {"A": b"1"}


def test_la_configuracion_firmada_da_de_alta_un_secret_nuevo(b, tmp_path, monkeypatch):
    """Con la firma de verdad: se declara un servicio, y el servidor empieza a aceptar su Secret; otro cualquiera, no."""
    from boveda import nodos_config as NCfg
    monkeypatch.undo()
    k = Cluster.__new__(Cluster)
    k.__dict__.update(b.__dict__)
    for m in (banco_kubernetes.of, banco_kubernetes.instalar_nodo.of):
        monkeypatch.setattr(m, "RUTA_BINARIOS_DEFECTO", f"{k.bin}:/usr/local/bin:/usr/bin:/bin")
    estado = k.conectar(tmp_path, monkeypatch)
    correr("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(estado / NCfg.CLAVE_PENDIENTE), cwd=tmp_path)
    (estado / (NCfg.CLAVE_PENDIENTE + ".pub")).unlink()
    correr("age-keygen", "-o", str(tmp_path / "rescate"), cwd=tmp_path)
    publica = NCfg.cifrar_clave_pendiente(estado, [correr("age-keygen", "-y", str(tmp_path / f), cwd=tmp_path).strip()
                                                   for f in ("clave", "rescate")])
    f = k.etc / banco_kubernetes.of.FIRMANTE_NOMBRE
    f.write_text(f"{banco_kubernetes.of.PRINCIPAL_FIRMA} {' '.join(publica.split()[:2])}\n")
    f.chmod(0o644)
    k.configurar({})
    k.secret(API, {"DB_PASSWORD": "x"})
    k.secret("/kubernetes/tienda/ajeno", {"A": "1"})
    assert k.pedir(f"leer local {API}")[0] == banco_kubernetes.of.RECHAZO
    monkeypatch.setenv("BOVEDA_DATOS", str(k.datos))
    monkeypatch.setenv("SOPS_AGE_KEY", (tmp_path / "clave").read_text())
    monkeypatch.setenv("BOVEDA_FIRMAR_NODOS", "1")
    c = elegir.conector(D.Topologia())
    assert c.leer(c.lugar(NOMBRE), API) == b"DB_PASSWORD=x\n"
    with pytest.raises(op.OrdenRechazada):
        c.leer(c.lugar(NOMBRE), "/kubernetes/tienda/ajeno")


# ── la web ──────────────────────────────────────────────────────────────────────────────────────────

ENV_SECRET = 'admin-password=una-clave-1234567890\nURL_BASE=http://x\nvacia=\n# boveda: esta clave no cabe en un .env y no se toca: bin\n'


@pytest.fixture
def web(abierto, estado, doble):
    from boveda import destinos as DS
    DS.guardar(estado, NOMBRE, host="192.0.2.30", puerto=22, usuario="root", modo="restringido", tipo="ssh-ed25519",
               blob=banco_kubernetes.ED)
    doble.env_guest[API] = ENV_SECRET
    return abierto


def test_importar_en_la_web_propone_todo_como_secreto_y_no_pregunta_que_reiniciar(web, doble):
    html = web.get(f"/maquinas/{NOMBRE}/importar?ruta={API}").get_data(as_text=True)
    assert 'name="reinicio" value="kubernetes"' in html and "docker compose" not in html
    assert 'value="api-env"' in html and html.count('<option value="secreto" selected>') == 2
    r = web.post(f"/maquinas/{NOMBRE}/importar", {
        "ruta": API, "servicio": "api", "reinicio": "kubernetes", "unidad": "", "vistas": "admin-password,URL_BASE,vacia",
        "accion_admin-password": "secreto", "nombre_admin-password": "api_admin", "modo_admin-password": "interna",
        "accion_URL_BASE": "configuracion"})
    assert r.status_code == 200, r.get_data(as_text=True)[-900:]
    m = doble.mapa()
    assert m["despliegues"]["api"] == {"ct": NOMBRE, "env": API, "reinicio": "kubernetes"}
    assert m["services"]["api_admin"]["destinos"] == [{"ct": NOMBRE, "servicio": "api", "var": "admin-password"}]
    assert doble.plantillas["api"] == "admin-password=${SECRET:api_admin}\nURL_BASE=http://x\nvacia=\n"


@pytest.mark.parametrize("reinicio, queda", [("compose", "kubernetes"), ("kubernetes", "kubernetes"), ("ninguno", "ninguno")])
def test_un_servicio_nuevo_en_un_secret(web, doble, reinicio, queda):
    r = web.post("/programas/nuevo", {"servicio": "blog", "ct": NOMBRE, "ruta": "/kubernetes/tienda/blog", "reinicio": reinicio,
                                      "v0_var": "db-password", "v0_origen": "generado"})
    assert r.status_code == 200, r.get_data(as_text=True)[-900:]
    assert doble.mapa()["despliegues"]["blog"] == {"ct": NOMBRE, "env": "/kubernetes/tienda/blog", "reinicio": queda}
    assert "db-password" in web.get("/programas/blog").get_data(as_text=True)
    assert "lo que use ese Secret de Kubernetes" in web.get("/programas/blog/editar").get_data(as_text=True)


@pytest.mark.parametrize("datos, dice", [({"ruta": "/srv/.env", "reinicio": "kubernetes"}, "/kubernetes/ESPACIO/SECRET"),
                                         ({"ruta": "/kubernetes/x", "reinicio": "kubernetes"}, "/kubernetes/ESPACIO/SECRET"),
                                         ({"ruta": "/srv/.env", "v0_var": "db-password", "v0_origen": "generado"}, "variable")])
def test_lo_que_no_cuadra_se_dice(web, doble, datos, dice):
    antes = doble.mapa_texto()
    r = web.post("/programas/nuevo", {"servicio": "blog", "ct": NOMBRE, "reinicio": "ninguno", **datos})
    assert r.status_code == 400 and dice in r.get_data(as_text=True) and doble.mapa_texto() == antes


def test_el_alta_en_la_web_lleva_los_espacios_hasta_el_programa(web, estado):
    from boveda import destinos_alta as DA, nodos_conexion as NC
    ed = "ssh-ed25519 " + banco_kubernetes.ED
    (estado / ".ssh").mkdir(exist_ok=True)
    (estado / (NC.CLAVE + ".pub")).write_text(ed + " boveda\n")
    (estado / "firma-nodos.pub").write_text(ed + " firma\n")
    datos = {"nombre": "k3s2", "host": "192.0.2.31", "puerto": "22", "modo": "restringido", "raices": "", "ip": "192.0.2.5"}
    assert web.post("/destinos/preparar", datos).status_code == 400, "sin carpetas ni Kubernetes no hay nada que hacer"
    assert web.post("/destinos/preparar", {**datos, "espacios": "kube-system"}).status_code == 400
    html = web.post("/destinos/preparar", {**datos, "espacios": "tienda, blog"}).get_data(as_text=True)
    assert 'name="espacios" value="blog,tienda"' in html
    codigo = html.split("/alta/")[1].split(" ")[0]
    programa = web.get("/alta/" + codigo).get_data(as_text=True)
    assert "KUBERNETES = 'blog,tienda'" in programa and "RAICES = []" in programa
    compile(programa, "alta", "exec")
    libre = DA.programa(nombre="x", modo="libre", ip="192.0.2.5", raices=[], clave_pub=ed, firmante_pub="", kubernetes=["tienda"])
    assert b"KUBERNETES = ''" in libre
