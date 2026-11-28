"""Núcleo del motor (paso 2a): datos, entorno, registro, diario, cerrojo y
parche_env. Portadas de las herramientas de antes `ops/tests/test_vault.py`; las que hablaban
del registro real usan aquí uno de juguete.

Las de huellas están en test_motor_huellas.py.
"""
import ast
import pathlib
import subprocess
import sys
import textwrap

import pytest

from boveda.motor import cerrojo, datos, diario, entorno, parche_env, registro

RAIZ = pathlib.Path(__file__).resolve().parent.parent

REGISTRO = textwrap.dedent("""\
    services:
      app_token:
        rotacion: interna
        origen: {generado: true}
        destinos:
          - {ct: 201, servicio: app, var: APP_TOKEN}
      pg_app:
        rotacion: postgres
        rol: app
        destinos:
          - {ct: 201, servicio: app, var: DB_URL, plantilla: "postgres://app:{}@db/app"}
          - {ct: 129, formato: postgres_fila, fichero: panel, var: "tabla.col:id=1"}
      smtp:
        rotacion: externa
        destinos:
          - {ct: nodo1, fichero: /etc/postfix/sasl_passwd, formato: postfix_sasl}
          - {ct: 128, fichero: "config.php (clave smtp)", escritura: manual_occ}
    infrastructure:
      tls_key:
        rotacion: derivada
        destinos:
          - {ct: 201, fichero: /etc/app/tls.key, formato: pem, modo: "0600"}
    en_base_de_datos:
      credenciales_app: {base: app, contenido: tokens, riesgo: medio}
    por_revocar: []
    fuera_de_alcance: []
    falsos_positivos: []
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
      app-worker: {ct: 201, env: /opt/app/worker.env, secundario: true}
      otra: {ct: 202, env: /opt/otra/.env}
    """)

TOPOLOGIA = textwrap.dedent("""\
    topologia:
      nodo_por_defecto: nodo1
      nodos: {111: nodo2}
      vms: [100, 111]
    """)


@pytest.fixture
def raiz_datos(tmp_path, monkeypatch):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops/vault-mapa.yaml").write_text(REGISTRO)
    (tmp_path / "boveda.yaml").write_text(TOPOLOGIA)
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    return tmp_path


# ── datos ────────────────────────────────────────────────────────────────────

def test_datos_sin_boveda_datos_lo_dice(monkeypatch):
    monkeypatch.delenv("BOVEDA_DATOS", raising=False)
    with pytest.raises(datos.ErrorDatos, match="BOVEDA_DATOS"):
        datos.datos()


def test_datos_disposicion_por_defecto_es_la_de_las_herramientas_de_antes(raiz_datos):
    d = datos.datos()
    assert d.mapa == raiz_datos / "ops/vault-mapa.yaml"
    assert d.servicios == raiz_datos / "vault/sops/services.sops.env"
    assert d.plantilla("app") == raiz_datos / "services/app/.env.template"


def test_datos_la_disposicion_se_puede_cambiar(raiz_datos):
    (raiz_datos / "boveda.yaml").write_text("disposicion:\n  mapa: registro.yaml\n"
                                            "  plantillas: plantillas/{servicio}.env\n")
    d = datos.datos()
    assert d.mapa == raiz_datos / "registro.yaml"
    assert d.plantilla("app") == raiz_datos / "plantillas/app.env"


@pytest.mark.parametrize("ruta", ["/etc/shadow", "../fuera.yaml", "a/../../fuera", "a\\b", ""])
def test_datos_ninguna_ruta_sale_de_la_raiz(raiz_datos, ruta):
    (raiz_datos / "boveda.yaml").write_text(f"disposicion:\n  servicios: {ruta!r}\n")
    with pytest.raises(datos.ErrorDatos):
        datos.datos()


def test_datos_rechaza_lo_que_no_conoce(raiz_datos):
    for texto in ("disposicion:\n  otra: x\n", "cosa: 1\n", "topologia:\n  nodos: {abc: nodo1}\n",
                  "topologia:\n  vms: ['100; rm']\n", "topologia:\n  nodo_por_defecto: 'nodo1 x'\n",
                  "disposicion:\n  plantillas: plantillas/fijo.env\n"):
        (raiz_datos / "boveda.yaml").write_text(texto)
        with pytest.raises(datos.ErrorDatos):
            datos.datos()


def test_datos_un_servicio_con_ruta_no_vale_para_la_plantilla(raiz_datos):
    with pytest.raises(datos.ErrorDatos):
        datos.datos().plantilla("../../etc")


# ── entorno: el parser (tal cual) ────────────────────────────────────────────

def test_las_claves_siempre_se_recortan():
    assert entorno.parsear_env("  CLAVE  =valor\n") == {"CLAVE": "valor"}


def test_los_valores_se_conservan_tal_cual_por_defecto():
    """Recortar por defecto destruiría un secreto que acabe en espacio."""
    assert entorno.parsear_env("K= con espacios \n")["K"] == " con espacios "


def test_recortar_valores_quita_los_espacios_de_fuera_no_los_de_dentro():
    assert entorno.parsear_env('K= " con bordes " \n', True)["K"] == " con bordes "
    assert entorno.parsear_env("K=  sin comillas  \n", True)["K"] == "sin comillas"


def test_clave_duplicada_gana_la_ultima():
    assert entorno.parsear_env("K=primero\nK=ultimo\n")["K"] == "ultimo"


def test_se_ignoran_comentarios_vacias_y_lineas_sin_igual():
    assert entorno.parsear_env("# comentario\n\nsuelta\nK=v\n") == {"K": "v"}


def test_el_valor_puede_llevar_signos_igual():
    assert entorno.parsear_env("K=a=b=c\n")["K"] == "a=b=c"


def test_claves_en_orden_conserva_duplicados():
    assert entorno.claves_en_orden("A=1\nB=2\nA=3\n") == ["A", "B", "A"]


def test_la_huella_de_entorno_es_la_de_huellas():
    from boveda.motor import huellas
    assert entorno.huella("x" * 20) == huellas.h("x" * 20) and len(entorno.huella("x")) == 10


# ── entorno: la topología sale de los datos ──────────────────────────────────

def test_la_vm_111_vive_en_nodo2_no_en_nodo1(raiz_datos):
    """Se dio por muerta una vez por consultar solo nodo1."""
    assert entorno.nodo_de(111) == "nodo2"
    assert entorno.nodo_de("111") == "nodo2"
    assert entorno.nodo_de(118) == "nodo1"


def test_las_vms_usan_qm_con_pass_stdin_y_los_contenedores_pct(raiz_datos):
    assert entorno.orden_ejecucion(111) == "qm guest exec 111 --pass-stdin 1 -- sh -s"
    assert entorno.orden_ejecucion(118) == "pct exec 118 -- sh -s"


def test_sin_topologia_no_se_supone_un_nodo(raiz_datos):
    (raiz_datos / "boveda.yaml").unlink()
    with pytest.raises(datos.ErrorDatos, match="topologia"):
        entorno.nodo_de(118)


def test_un_guest_que_no_es_un_numero_no_llega_a_la_orden(raiz_datos):
    for malo in ("118; rm -rf /", "$(id)", "-1", ""):
        with pytest.raises(datos.ErrorDatos):
            entorno.orden_ejecucion(malo)


# ── registro: despliegues (tal cual) ─────────────────────────────────────────

@pytest.mark.parametrize("texto", [
    "services: {}\n",
    "despliegues:\n  a: {ct: 1, env: opt/a/.env}\n",
    "despliegues:\n  a: {ct: 1, env: \"/opt/a'b/.env\"}\n",
    "despliegues:\n  a: {ct: 1, env: /a/.env}\n  b: {ct: 1, env: /b/.env}\n",
    "despliegues:\n  a: {ct: 2, env: /a/.env, secundario: true}\n",
    "despliegues:\n  a: {ct: '1', env: /a/.env}\n",
    "despliegues:\n  a: {ct: true, env: /a/.env}\n",
    "despliegues:\n  A: {ct: 1, env: /a/.env}\n",
])
def test_registro_rechaza_lo_que_desplegaria_mal(tmp_path, texto):
    f = tmp_path / "mapa.yaml"
    f.write_text(texto)
    with pytest.raises(registro.ErrorRegistro):
        registro.despliegues(f)


@pytest.mark.parametrize("unidad,valida", [("--help", False), ("-x", False), ("miapp-api.service", True)])
def test_registro_rechaza_una_unidad_que_empieza_por_guion(tmp_path, unidad, valida):
    mapa = tmp_path / "mapa.yaml"
    mapa.write_text(f"despliegues:\n  x:\n    ct: 201\n    env: /opt/x/.env\n    unidad: \"{unidad}\"\n")
    if valida:
        assert registro.despliegues(mapa)["x"]["unidad"] == unidad
    else:
        with pytest.raises(registro.ErrorRegistro):
            registro.despliegues(mapa)


def test_registro_el_deployer_carga_en_bash_las_tablas_que_dice_el_registro(raiz_datos):
    t = registro.tablas_deployer()
    volcar = ('for t in CT_SVC CT_RUTA CT_SVC2 CT_RUTA2 UNIDAD; do declare -n r=$t; '
              'for k in "${!r[@]}"; do printf "%s\\t%s\\t%s\\n" "$t" "$k" "${r[$k]}"; done; unset -n r; done')
    out = subprocess.run(["bash", "-c", registro.bash() + "\n" + volcar],
                         capture_output=True, text=True, check=True).stdout
    cargado = {k: {} for k in t}
    for linea in out.splitlines():
        a, b, c = linea.split("\t")
        cargado[a][b] = c
    assert cargado == t
    assert cargado["UNIDAD"]["app"] == "app-backend"
    assert cargado["CT_SVC2"]["201"] == "app-worker"


def test_registro_la_orden_sale_con_1_y_sin_stdout_si_el_registro_esta_mal(raiz_datos):
    (raiz_datos / "ops/vault-mapa.yaml").write_text("despliegues:\n  a: {ct: 1, env: relativa}\n")
    r = subprocess.run([sys.executable, "-m", "boveda.motor.registro", "--bash"], cwd=RAIZ,
                       capture_output=True, text=True)
    assert r.returncode == 1 and r.stdout == "" and "registro:" in r.stderr


# ── registro: esquema 1 ──────────────────────────────────────────────────────

def test_el_registro_de_juguete_cumple_el_esquema_1(raiz_datos):
    assert registro.validar(registro._leer(None)) == []
    assert registro.cargar()["services"]["app_token"]["rotacion"] == "interna"


@pytest.mark.parametrize("cambio,trozo", [
    ({"esquema": 2}, "esquema 2"),
    ({"secretos": {}}, "sección desconocida"),
    ({"services": {"App-Token": {"rotacion": "interna"}}}, "nombre de secreto inválido"),
    ({"services": {"x": {"rotacion": "a_veces"}}}, "`rotacion`"),
    ({"services": {"x": {"rotacion": "interna", "destinos": {"ct": 1}}}}, "lista"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "var": "A", "formato": "toml"}]}}},
     "formato desconocido"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": "nodo1; rm", "var": "A"}]}}}, "`ct`"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "fichero": "etc/x", "formato": "pem"}]}}},
     "ruta absoluta"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "formato": "postgres_fila",
                                                               "fichero": "/no/es/una/base", "var": "t.c:id=1"}]}}},
     "nombre de la base"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "var": "A B"}]}}}, "`var`"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "var": "A'$(id)"}]}}}, "`var`"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "fichero": "/opt/a'; id; '", "formato": "fichero"}]}}},
     "ruta absoluta sin comillas"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "fichero": "/opt/../etc/shadow", "formato": "pem"}]}}},
     "`..`"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "fichero": "/x.yml", "formato": "yaml",
                                                               "clave": "a\"b", "seccion": "s"}]}}}, "`clave`"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "fichero": "/x.yml", "formato": "yaml",
                                                               "clave": "k", "seccion": "s$x"}]}}}, "`seccion`"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "var": "A", "servicio": "app;id"}]}}}, "`servicio`"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "var": "A", "modo": 600}]}}}, "`modo`"),
    ({"services": {"x": {"rotacion": "interna", "destinos": [{"ct": 1, "servicio": "app"}]}}}, "necesita `var`"),
    ({"services": {"x": {"rotacion": "interna"}}, "infrastructure": {"x": {"rotacion": "interna"}}},
     "está en services y en infrastructure"),
    ({"en_base_de_datos": {"y": {"contenido": "z"}}}, "`base`"),
    ({"por_revocar": {"a": 1}}, "lista de diccionarios"),
    ({"despliegues": {"a": {"ct": 1, "env": "relativa"}}}, "despliegues:"),
])
def test_el_esquema_1_dice_que_incumple(cambio, trozo):
    import yaml
    base = yaml.safe_load(REGISTRO)
    base.update(cambio)
    problemas = registro.validar(base)
    assert any(trozo in p for p in problemas), problemas


def test_un_registro_que_no_cumple_no_se_carga(raiz_datos):
    (raiz_datos / "ops/vault-mapa.yaml").write_text("esquema: 7\n")
    with pytest.raises(registro.ErrorRegistro, match="esquema"):
        registro.cargar()


# ── parche_env (tal cual) ────────────────────────────────────────────────────

def test_parche_env_renderiza_solo_las_lineas_del_secreto_igual_que_el_render():
    plantilla = ("# cabecera\nA=fijo\nDB=postgresql+asyncpg://u:${SECRET:pg_app}@h/db\n"
                 "OTRO=${SECRET:jwt}\nPG_PASS=${SECRET:pg_app}\n")
    lineas = parche_env.lineas_para(plantilla, "pg_app", "N3wV4l")
    assert lineas == {"DB": "DB=postgresql+asyncpg://u:N3wV4l@h/db", "PG_PASS": "PG_PASS=N3wV4l"}
    completo = {}
    for l in plantilla.splitlines():
        if l and not l.startswith("#"):
            r = parche_env.P_SECRET.sub(lambda m: {"pg_app": "N3wV4l", "jwt": "J"}[m.group(1)], l)
            completo[r.split("=", 1)[0]] = r
    for var, linea in lineas.items():
        assert completo[var] == linea


def test_parche_env_se_niega_si_una_linea_mezcla_dos_secretos_o_el_valor_es_multilinea():
    with pytest.raises(parche_env.NoSePuedeParchear):
        parche_env.lineas_para("URL=postgres://${SECRET:pg_user}:${SECRET:pg_app}@h/db\n", "pg_app", "x")
    with pytest.raises(parche_env.NoSePuedeParchear):
        parche_env.lineas_para("K=${SECRET:a}\n", "a", "linea1\nlinea2")


def test_parche_env_un_valor_con_barras_no_se_interpreta_como_grupo():
    # re.sub con una cadena interpretaría \1 o \g<0>: por eso va una lambda.
    assert parche_env.lineas_para("K=${SECRET:a}\n", "a", r"x\1\g<0>y") == {"K": r"K=x\1\g<0>y"}


# ── diario y cerrojo (tal cual) ──────────────────────────────────────────────

def test_diario_ve_una_operacion_cortada_y_no_admite_valores(tmp_path):
    f = tmp_path / "diario.jsonl"
    op = diario.abrir("rotar", "pg_app", ["118:/opt/a/.env", "117:/opt/b/.env"], "prueba", f)
    diario.paso(op, "118:/opt/a/.env", "aplicado", "abc1234567", f)
    with open(f, "a") as h:
        h.write('{"op": "' + op + '", "evento": "paso", "dest')   # línea cortada por una caída
    abiertas = diario.abiertas(f)
    assert list(abiertas) == [op]
    assert abiertas[op]["hechos"] == {"118:/opt/a/.env": "aplicado"}
    diario.cerrar(op, "completada", f)
    assert diario.abiertas(f) == {}
    for campo in ("valor", "value", "secret_value", "contenido", "Plain"):
        with pytest.raises(diario.ValorEnElDiario):
            diario.anotar({"op": "x", campo: "secreto"}, f)
    assert (f.stat().st_mode & 0o777) == 0o600


def test_diario_la_ruta_se_lee_al_llamar(tmp_path, monkeypatch):
    monkeypatch.setenv("BOVEDA_DIARIO", str(tmp_path))
    diario.cerrar("op1", "x")
    assert (tmp_path / "diario.jsonl").exists()


def test_cerrojo_un_solo_escritor_y_sin_pisar_cambios_ajenos(tmp_path):
    c = tmp_path / "cerrojo"
    with cerrojo.escritor("prueba-1", c):
        r = subprocess.run([sys.executable, "-c",
            "import pathlib\nfrom boveda.motor import cerrojo\n"
            "try:\n"
            "    with cerrojo.escritor('prueba-2', pathlib.Path(%r)): print('ENTRO')\n"
            "except cerrojo.Ocupado as e: print('OCUPADO', e)" % str(c)],
            capture_output=True, text=True, cwd=RAIZ)
        assert r.stdout.startswith("OCUPADO") and "prueba-1" in r.stdout, r.stdout + r.stderr
    with cerrojo.escritor("prueba-3", c):
        pass
    m = tmp_path / "mapa.yaml"
    m.write_text("a: 1\n")
    leida = cerrojo.huella(m)
    m.write_text("a: 2\n")
    with pytest.raises(cerrojo.CambiadoPorOtro):
        cerrojo.escribir_si_no_cambio(m, leida, "a: 3\n")
    assert m.read_text() == "a: 2\n"
    cerrojo.escribir_si_no_cambio(m, cerrojo.huella(m), "a: 3\n")
    assert m.read_text() == "a: 3\n"


def test_cerrojo_la_huella_por_defecto_es_la_del_mapa_de_los_datos(raiz_datos):
    assert cerrojo.huella() == cerrojo.huella(raiz_datos / "ops/vault-mapa.yaml")


def test_cerrojo_la_ruta_se_lee_al_llamar(tmp_path, monkeypatch):
    monkeypatch.setenv("BOVEDA_CERROJO", str(tmp_path / "c"))
    with cerrojo.escritor("x"):
        assert (tmp_path / "c").exists()


# ── el motor no entra en el proceso de la web ────────────────────────────────

MOTOR = {"datos", "entorno", "registro", "huellas", "cerrojo", "diario", "parche_env",
         "escritores", "conectores", "proxmox", "local", "localizar", "desplegador", "adopcion", "copias",
         "rotacion", "verificacion", "render", "vault"}
WEB = ["boveda/app.py", "boveda/config.py", "boveda/seguridad.py", "boveda/servidor.py",
       "boveda/registros.py", "boveda/mapa_texto.py", "boveda/crear_identidad.py",
       "boveda/nodos_web.py", "boveda/nodos_conexion.py",
       "boveda/motor/__init__.py", "boveda/motor/contrato.py", "boveda/motor/paquete.py",
       "boveda/motor/interpretes.py"]


def _importa(fichero: pathlib.Path) -> set:
    nombres = set()
    for nodo in ast.walk(ast.parse(fichero.read_text())):
        if isinstance(nodo, ast.ImportFrom):
            mod = "." * nodo.level + (nodo.module or "")
            nombres |= {f"{mod.rstrip('.')}.{a.name}" if nodo.module else f"{mod}{a.name}"
                        for a in nodo.names} | {mod}
        elif isinstance(nodo, ast.Import):
            nombres |= {a.name for a in nodo.names}
    return nombres


def test_la_web_no_importa_el_motor():
    """Decisión A del plan: el motor corre como proceso hijo. La identidad solo
    llega al hijo; si la web importase el motor, el código del motor correría
    en el proceso que tiene la sesión desbloqueada."""
    for rel in WEB:
        for nombre in _importa(RAIZ / rel):
            partes = set(nombre.strip(".").split("."))
            assert not (partes & MOTOR and ("motor" in nombre or nombre.startswith("."))), (rel, nombre)


@pytest.mark.parametrize("linea", ["from . import registro", "from .registro import despliegues",
                                   "from boveda.motor import huellas", "import boveda.motor.diario",
                                   "from ..motor.cerrojo import escritor"])
def test_la_prueba_de_aislamiento_ve_cada_forma_de_importar(tmp_path, linea):
    f = tmp_path / "x.py"
    f.write_text(linea + "\n")
    assert any(set(n.strip(".").split(".")) & MOTOR for n in _importa(f)), _importa(f)
