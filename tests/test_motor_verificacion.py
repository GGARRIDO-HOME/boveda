"""Verificación (paso 3a): `vivo`, `coherencia` y `ensayo`, trasladados de las herramientas de antes `ops/`.

La paridad con las herramientas viejas (en seco sobre el registro real y escribiendo en el juguete)
la mide el arnés `ops/paridad/paridad.py` de las herramientas de antes; el resultado está en el PR. Aquí no hay
red ni datos reales: datos de juguete y un `ssh` y un `sops` falsos que responden según el script que
llega por stdin, igual que el nodo real.

Los `xfail(strict=True)` son fallos HEREDADOS del código viejo, que el traslado no arregla (plan
§4, paso 3a: «para el 3d»). Son estrictos: cuando alguien los arregle, el XPASS obliga a quitar la
marca, para que el fallo no vuelva sin que nadie lo vea.
"""
import base64
import json
import pathlib
import re
import subprocess
import sys
import textwrap

import pytest

from boveda.motor import datos as _datos
from boveda.motor import huellas
from boveda.motor.verificacion import coherencia, ensayo, vivo

VALOR_APP = "valor-del-vault-de-juguete-1234"
OTRO_VALOR = "otro-valor-de-juguete-abcdef"
PHP_VALOR = "clave-php-de-juguete-998877"
TLS = "clave-tls-de-juguete-1234567890"

# Lo que el `sops -d` del juguete devuelve (el cifrado no se toca: se finge el descifrado).
SERVICES = f"APP_TOKEN={VALOR_APP}\nOTRO={OTRO_VALOR}\nPHP_PASS={PHP_VALOR}\n"
INFRA = f"tls_key: {TLS}\n"

BOVEDA_YAML = textwrap.dedent("""\
    topologia:
      nodo_por_defecto: nodo1
      nodos: {111: nodo2}
      vms: [130]
      hosts: [copias]
    """)

MAPA = textwrap.dedent("""\
    esquema: 1
    services:
      app_token:
        origen: {clave: APP_TOKEN}
        captura: "extraer de app"
        rotacion: interna
        destinos:
          - {ct: 201, var: TOKEN, fichero: /opt/app/.env, servicio: app}
      otro:
        origen: {clave: OTRO}
        captura: "extraer de app"
        rotacion: interna
        destinos:
          - {ct: 201, var: OTRO, fichero: /opt/app/.env, servicio: app}
      php_pass:
        origen: {clave: PHP_PASS}
        captura: "extraer de web"
        rotacion: interna
        destinos:
          - {ct: 202, var: dbpassword, fichero: /var/www/config.php, formato: php}
    infrastructure:
      tls_key:
        origen: {clave: tls_key}
        captura: "extraer de app"
        destinos:
          - {ct: 201, fichero: /etc/app/key.pem, formato: pem}
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
      vmapp: {ct: 130, env: /opt/vmapp/.env}
    """)

# Solo destinos de variable, en un único CT: para ver el veredicto sin ficheros sueltos.
MAPA_SOLO_VARIABLES = textwrap.dedent("""\
    esquema: 1
    services:
      app_token:
        origen: {clave: APP_TOKEN}
        captura: "extraer de app"
        destinos:
          - {ct: 201, var: TOKEN, fichero: /opt/app/.env, servicio: app}
      otro:
        origen: {clave: OTRO}
        captura: "extraer de app"
        destinos:
          - {ct: 201, var: OTRO, fichero: /opt/app/.env, servicio: app}
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
    """)

# Un destino sin variable, con un formato que la herramienta no sabe leer (`php`).
MAPA_PHP_SIN_VARIABLE = textwrap.dedent("""\
    esquema: 1
    services:
      php_pass:
        origen: {clave: PHP_PASS}
        captura: "extraer de web"
        destinos:
          - {ct: 202, fichero: /var/www/config.php, formato: php, clave: dbpassword}
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
    """)

# Un destino de escritura manual (occ): no se comprueba, y no es un fallo.
MAPA_MANUAL = textwrap.dedent("""\
    esquema: 1
    services:
      app_token:
        origen: {clave: APP_TOKEN}
        captura: "extraer de app"
        destinos:
          - {ct: 201, var: TOKEN, fichero: /opt/app/.env, servicio: app}
    infrastructure:
      tls_key:
        origen: {clave: tls_key}
        captura: "extraer de app"
        destinos:
          - {ct: 201, fichero: config.php (clave mail), escritura: manual_occ, nota: "occ"}
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
    """)


class Mundo:
    """El juguete y un `ssh`/`sops` falsos. `sops -d` descifra los ficheros de juguete; `ssh` responde
    según el script que recibe por stdin (el mismo que mandan las herramientas), y el registro de
    lo que ha ejecutado queda en `ordenes`, sin valores."""

    def __init__(self, sops=None, cts=None, ficheros=None, arrancados=(), caidos=(), generica=""):
        self.sops = {"services.sops.env": SERVICES, "infrastructure.sops.yaml": INFRA} if sops is None else sops
        self.cts = cts if cts is not None else {"201": {"TOKEN": VALOR_APP, "OTRO": OTRO_VALOR}}
        self.ficheros = ficheros if ficheros is not None else {"/etc/app/key.pem": TLS + "\n"}
        self.arrancados = list(arrancados)      # unidades que arrancaron antes del último cambio
        self.caidos = set(caidos)               # guests que no contestan
        self.generica = generica                # lo que devuelve un script que no reconoce
        self.ordenes = []                       # (nodo, comando remoto)

    def run(self, orden, input=None, **_):
        if orden[0] == "sops":
            nombre = pathlib.Path(orden[-1]).name
            if nombre in self.sops:
                return subprocess.CompletedProcess(orden, 0, self.sops[nombre], "")
            return subprocess.CompletedProcess(orden, 1, "", "no se puede descifrar")
        if orden[0] != "ssh":
            raise AssertionError(f"orden no prevista: {orden[0]}")
        cmd = orden[-1]
        self.ordenes.append((orden[-2], cmd))
        m = re.search(r"(?:pct exec|qm guest exec) (\d+)", cmd)
        guest = m.group(1) if m else None
        if guest in self.caidos:
            return subprocess.CompletedProcess(orden, 255, "", "ssh: no contesta")
        salida = self._responde(guest, input or "")
        if cmd.startswith("qm guest exec"):
            # `qm guest exec` no devuelve la salida: devuelve un sobre JSON con `out-data`.
            salida = json.dumps({"exitcode": 0, "exited": 1, "out-data": salida})
        return subprocess.CompletedProcess(orden, 0, salida, "")

    def _responde(self, guest, script):
        if "###ENV" in script:
            lineas = ["###ENV"]
            for k, v in (self.cts.get(guest) or {}).items():
                lineas.append("app\t%s\t%s" % (k, base64.b64encode(v.encode()).decode()))
            return "\n".join(lineas + ["###FRESCURA", "###UNIDADES", "###FICHEROS", ""])
        if "systemctl list-units" in script:
            return "".join(u + "\n" for u in self.arrancados)
        if "##F:" in script:
            salida = []
            # El motor escribe el marcador con printf y la ruta entre comillas simples (comillas()).
            for ruta in re.findall(r"'##F:([^']*)'", script):
                if ruta in self.ficheros:
                    salida.append(f"##F:{ruta}\n{self.ficheros[ruta]}\n")
                else:
                    salida.append(f"##F:{ruta}\n##NOEXISTE\n")
            return "".join(salida)
        if "grep -m1" in script:
            ruta = re.search(r"F='([^']*)'", script).group(1)
            var = re.search(r"V='([^']*)'", script).group(1)
            for linea in self.ficheros.get(ruta, "").splitlines():
                if linea.startswith(var + "="):
                    return linea + "\n"
            return ""
        if "NOACCESIBLE" in script:
            ruta = re.search(r"cat '([^']*)'", script).group(1)
            return self.ficheros[ruta] if ruta in self.ficheros else "NOACCESIBLE\n"
        return self.generica


@pytest.fixture
def toy(tmp_path, monkeypatch):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops/vault-mapa.yaml").write_text(MAPA)
    (tmp_path / "boveda.yaml").write_text(BOVEDA_YAML)
    (tmp_path / "vault/sops").mkdir(parents=True)
    (tmp_path / "vault/sops/services.sops.env").write_text("# cifrado de juguete\n")
    (tmp_path / "vault/sops/infrastructure.sops.yaml").write_text(INFRA)
    for svc in ("app", "vmapp"):
        (tmp_path / "services" / svc).mkdir(parents=True)
        (tmp_path / "services" / svc / ".env.template").write_text("TOKEN=${SECRET:app_token}\n")
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    monkeypatch.setenv("BOVEDA_PIMIENTA", str(tmp_path / "sin-pimienta"))
    monkeypatch.setattr(sys, "argv", ["herramienta"])
    return tmp_path


@pytest.fixture
def ssh(monkeypatch):
    def montar(**kw):
        m = Mundo(**kw)
        monkeypatch.setattr(subprocess, "run", m.run)
        return m
    return montar


def _escribir(toy, texto):
    (toy / "ops/vault-mapa.yaml").write_text(texto)


def _vivo(capsys, monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["verificar-vivo", *argv])
    codigo = vivo.main()
    return codigo, capsys.readouterr().out


# ── verificar-vivo: los veredictos ──────────────────────────────────────────

def test_vivo_coincide_cuando_el_proceso_tiene_lo_del_vault(toy, ssh, capsys, monkeypatch):
    ssh()
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert codigo == 0
    assert "variables de .env: coinciden 2 · DISTINTOS 0 · no aplicables 0  (de 2)" in out
    assert "Todo coincide" in out


def test_vivo_no_imprime_ningun_valor(toy, ssh, capsys, monkeypatch):
    ssh(cts={"201": {"TOKEN": "otro", "OTRO": OTRO_VALOR}})
    _, out = _vivo(capsys, monkeypatch)
    for valor in (VALOR_APP, OTRO_VALOR, TLS, PHP_VALOR):
        assert valor not in out


def test_vivo_no_coincide_manda_recrear_y_da_1(toy, ssh, capsys, monkeypatch):
    ssh(cts={"201": {"TOKEN": "valor-viejo-de-juguete-0000", "OTRO": OTRO_VALOR}})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert codigo == 1
    assert "DISTINTO" in out and "Recrea el contenedor: docker compose up -d" in out


def test_vivo_ct_que_no_responde_se_cuenta_y_se_dice(toy, ssh, capsys, monkeypatch):
    ssh(caidos={"201"})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert "201: SIN RESPUESTA" in out
    assert "no aplicables 2  (de 2)" in out
    # Además, el fichero suelto de ese CT no se puede leer: ahí sí da 1.
    assert codigo == 1


def test_vivo_ct_sin_respuesta_con_solo_variables_no_da_todo_coincide(toy, ssh, capsys, monkeypatch):
    _escribir(toy, MAPA_SOLO_VARIABLES)
    ssh(caidos={"201"})
    codigo, out = _vivo(capsys, monkeypatch)
    assert codigo == 1
    assert "Todo coincide" not in out
    assert "SIN COMPROBAR: su guest no respondió" in out


def test_vivo_destino_que_no_sabe_leer_se_cuenta_como_no_aplicable(toy, ssh, capsys, monkeypatch):
    # `php` con variable, sin la variable en el proceso ni un fichero legible: n/d, y se cuenta.
    ssh(cts={"202": {}})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "202")
    assert "formato 'php' sin comprobador" in out
    assert "no aplicables 1  (de 1)" in out
    assert codigo == 0


def test_vivo_destino_php_sin_variable_se_cuenta_y_se_dice(toy, ssh, capsys, monkeypatch):
    _escribir(toy, MAPA_PHP_SIN_VARIABLE)
    ssh(cts={"202": {}})
    _, out = _vivo(capsys, monkeypatch)
    assert "config.php" in out


def test_vivo_escritura_manual_no_es_fallo_y_se_enumera(toy, ssh, capsys, monkeypatch):
    _escribir(toy, MAPA_MANUAL)
    ssh(ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\n"}, cts={"201": {"TOKEN": VALOR_APP}})
    codigo, out = _vivo(capsys, monkeypatch)
    assert "Destinos de escritura manual" in out
    assert "1 de escritura manual, sin comprobar" in out
    assert codigo == 0


# ── verificar-vivo: el proceso rancio y los ficheros sueltos ────────────────

def test_vivo_fichero_bien_pero_proceso_que_arranco_antes_es_rancio(toy, ssh, capsys, monkeypatch):
    ssh(cts={"201": {}}, ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\nOTRO={OTRO_VALOR}\n",
                                   "/etc/app/key.pem": TLS + "\n"},
        arrancados=["app-backend.service"])
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert "RANCIO" in out and "'app-backend.service' arrancó antes" in out
    assert codigo == 1


def test_vivo_fichero_bien_y_proceso_fresco_es_ok(toy, ssh, capsys, monkeypatch):
    ssh(cts={"201": {}}, ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\nOTRO={OTRO_VALOR}\n",
                                   "/etc/app/key.pem": TLS + "\n"})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert "RANCIO" not in out
    assert "(en /opt/app/.env)" in out
    assert codigo == 0


def test_vivo_una_unidad_de_nombre_parecido_no_es_el_servicio(toy, ssh, capsys, monkeypatch):
    # El 2026-09-05 un prefijo marcó como rancio al servicio equivocado: solo cuenta el nombre exacto.
    ssh(cts={"201": {}}, ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\nOTRO={OTRO_VALOR}\n",
                                   "/etc/app/key.pem": TLS + "\n"},
        arrancados=["app-scraper.service"])
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert "RANCIO" not in out
    assert codigo == 0


def test_vivo_las_unidades_del_runner_de_ci_no_cuentan(toy, ssh):
    ssh(cts={"201": {}}, arrancados=["actions.runner.ana.ct201-app.service"])
    assert vivo.proceso_mas_viejo_que(201, "/opt/app/.env", "app") is None


def test_vivo_servicio_fuera_del_registro_solo_por_nombre_exacto(toy, ssh):
    # Antes esta prueba estaba en xfail y pedía que «miapp» vigilara «miapp-scraper»
    # por prefijo: es el falso positivo del 2026-09-05. Un servicio se vigila por su unidad
    # EXACTA; el prefijo no cuenta.
    ssh(cts={"201": {}}, arrancados=["miapp-scraper.service"])
    assert vivo.proceso_mas_viejo_que(201, "/opt/miapp/.env", "miapp") is None
    assert vivo.proceso_mas_viejo_que(201, "/opt/miapp/.env", "miapp-scraper") is not None


def test_vivo_escritura_de_ficheros_sueltos_con_distinto_y_con_no_existe(toy, ssh, capsys, monkeypatch):
    ssh(ficheros={"/etc/app/key.pem": "otra-clave-que-no-es-la-del-vault\n", "/opt/app/.env": ""},
        cts={"201": {"TOKEN": VALOR_APP, "OTRO": OTRO_VALOR}})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert "Escribelo:  python3 ops/escribir-destino.py --formato fichero" in out
    assert codigo == 1


def test_vivo_fichero_suelto_que_no_existe_cuenta_como_falta(toy, ssh, capsys, monkeypatch):
    ssh(ficheros={}, cts={"201": {"TOKEN": VALOR_APP, "OTRO": OTRO_VALOR}})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert "NO EXISTE" in out
    assert codigo == 1


def test_vivo_sin_la_clave_infra_se_bloquea_y_no_dice_que_todo_coincide(toy, ssh, capsys, monkeypatch):
    ssh(sops={"services.sops.env": SERVICES})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert "BLOQUEADO" in out
    assert "NO se han mirado los destinos de 'infrastructure'" in out
    assert codigo == 0


# ── verificar-vivo: la fuente del vault y el sobre de `qm guest exec` ───────

def test_vivo_sin_clave_y_sin_huellas_para_y_no_da_por_bueno_nada(toy, ssh):
    ssh(sops={})
    with pytest.raises(SystemExit) as e:
        vivo.fuente()
    assert "Sin la clave del vault y sin huellas al día" in str(e.value)


def test_vivo_con_clave_compara_por_valor(toy, ssh):
    ssh()
    fuente, infra = vivo.fuente()
    assert isinstance(fuente, vivo.PorValor) and infra is True


def test_vivo_remoto_de_una_vm_devuelve_la_salida_y_no_el_sobre(toy, ssh):
    m = ssh(generica="hola\n")
    assert vivo.remoto(130, "x") == "hola\n"
    assert m.ordenes[-1] == ("nodo1", "qm guest exec 130 --pass-stdin 1 -- sh -s")


def test_vivo_remoto_de_una_vm_sin_salida_no_inventa_nada(toy, ssh):
    # Antes, el sobre `{'exitcode': 0, 'exited': 1}` acababa como valor: 2026-08-28.
    ssh(generica="")
    assert vivo.remoto(130, "x") == ""


def test_vivo_remoto_de_un_ct_usa_pct_y_de_un_nodo_sh(toy, ssh):
    m = ssh(generica="eco\n")
    assert vivo.remoto(201, "x") == "eco\n"
    assert vivo.remoto("copias", "x") == "eco\n"
    assert m.ordenes[-2:] == [("nodo1", "pct exec 201 -- sh -s"), ("copias", "sh -s")]


@pytest.mark.parametrize("linea, esperado", [
    ("TOKEN=abc", "abc"),
    ("TOKEN=\"con comillas\"", "con comillas"),
    ("  'dbpassword' => 'valor',", "valor"),
    ("$CFG->dbpass = 'secreto';", "secreto"),
])
def test_vivo_saca_el_valor_de_la_linea_del_fichero(toy, monkeypatch, linea, esperado):
    monkeypatch.setattr(vivo, "remoto", lambda guest, script: linea + "\n")
    assert vivo.leer_var_fichero(201, "/opt/app/.env", "TOKEN") == esperado


def test_vivo_sin_linea_no_hay_valor(toy, monkeypatch):
    monkeypatch.setattr(vivo, "remoto", lambda guest, script: "")
    assert vivo.leer_var_fichero(201, "/opt/app/.env", "TOKEN") is None


def test_vivo_orden_de_los_destinos_numeros_antes_que_nodos(toy):
    assert sorted(["copias", "99", "nodo1", "101"], key=vivo._orden_destino) == ["99", "101", "copias", "nodo1"]


def test_vivo_la_comparacion_por_valor_tolera_el_salto_final_y_el_pem(toy):
    pem = "-----BEGIN KEY-----\\nQUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo=\\n-----END KEY-----"
    por_valor = vivo.PorValor({"PEM": pem, "PG": VALOR_APP})
    assert por_valor.coincide("PEM", pem.replace("\\n", "\n"))
    assert por_valor.coincide("PEM", pem + "\n")
    assert por_valor.coincide("PG", VALOR_APP + "\n")
    assert not por_valor.coincide("PG", "otra-cosa-distinta-123")
    assert not por_valor.coincide("PG", VALOR_APP + "\n", tolerante=False)


def test_vivo_por_huella_decide_igual_que_por_valor(toy):
    pimienta = b"p" * 40
    ind = huellas.indice_desde_valores({"PG": VALOR_APP}, pimienta)
    por_huella = vivo.PorHuella(ind)
    assert por_huella.coincide("PG", VALOR_APP)
    assert por_huella.coincide("PG", VALOR_APP + "\n")
    assert not por_huella.coincide("PG", "otra-cosa-distinta-123")
    assert por_huella.coincide("PG", "postgres://app:" + VALOR_APP + "@db/x", "postgres://app:{}@db/x")


# ── coherencia: las cuatro listas ───────────────────────────────────────────

MAPA_COHERENTE = textwrap.dedent("""\
    services:
      app_token:
        origen: {clave: APP_TOKEN, ct: 201}
        captura: "extraer de app"
        destinos:
          - {ct: 201, var: TOKEN, fichero: /opt/app/.env, servicio: app}
      otro:
        origen: {clave: OTRO}
        captura: "extraer de app"
        destinos:
          - {ct: 201, var: OTRO, fichero: /opt/app/.env, servicio: app}
    infrastructure:
      tls_key:
        origen: {clave: tls_key}
        captura: "extraer de app"
        destinos:
          - {ct: 201, fichero: /etc/app/key.pem, formato: pem}
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
    """)


def _coherencia(capsys, ssh_):
    ssh_()
    codigo = coherencia.main()
    return codigo, capsys.readouterr().out


# Variantes completas del mapa de coherencia (YAML: la sangría importa, así que no se parchea por texto).
MAPA_COHERENTE_SIN_EXTRACTOR_OTRO = """\
services:
  app_token:
    origen: {clave: APP_TOKEN, ct: 201}
    captura: "extraer de app"
    destinos:
      - {ct: 201, var: TOKEN, fichero: /opt/app/.env, servicio: app}
  otro:
    origen: {clave: OTRO}
    destinos:
      - {ct: 201, var: OTRO, fichero: /opt/app/.env, servicio: app}
infrastructure:
  tls_key:
    origen: {clave: tls_key}
    captura: "extraer de app"
    destinos:
      - {ct: 201, fichero: /etc/app/key.pem, formato: pem}
despliegues:
  app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
"""

MAPA_COHERENTE_CON_NUEVO = MAPA_COHERENTE.replace("infrastructure:", """\
  nuevo_secreto:
    origen: {clave: NUEVO_SECRETO}
    captura: "extraer de app"
    destinos:
      - {ct: 201, var: NUEVO, fichero: /opt/app/.env, servicio: app}
infrastructure:""")

MAPA_COHERENTE_CON_CLAVE_INFRA = MAPA_COHERENTE.replace("infrastructure:", """\
  clave_infra_x:
    origen: {clave: CLAVE_INFRA_X}
    captura: "extraer de app"
    requiere_clave_infra: true
    destinos:
      - {ct: 201, var: CLAVE_INFRA_X, fichero: /opt/app/.env, servicio: app}
infrastructure:""")

MAPA_COHERENTE_PREFIJO = MAPA_COHERENTE.replace("  app_token:\n    origen: {clave: APP_TOKEN, ct: 201}",
                                               "  app:\n    origen: {clave: APP, ct: 201}")


def test_coherencia_las_listas_cuadran(toy, ssh, capsys):
    _escribir(toy, MAPA_COHERENTE)
    (toy / "services/vmapp/.env.template").unlink()
    codigo, out = _coherencia(capsys, ssh)
    assert codigo == 0
    assert "Las listas cuadran" in out


def test_coherencia_secreto_sin_extractor_es_incoherente(toy, ssh, capsys):
    _escribir(toy, MAPA_COHERENTE_SIN_EXTRACTOR_OTRO)
    (toy / "services/vmapp/.env.template").unlink()
    codigo, out = _coherencia(capsys, ssh)
    assert codigo == 1
    assert "secretos del mapa sin método de extracción" in out


def test_coherencia_secreto_declarado_y_ausente_del_vault_es_incoherente(toy, ssh, capsys):
    _escribir(toy, MAPA_COHERENTE_CON_NUEVO)
    (toy / "services/vmapp/.env.template").unlink()
    codigo, out = _coherencia(capsys, ssh)
    assert codigo == 1
    assert "declarados y sin capturar" in out and "services.nuevo_secreto" in out


def test_coherencia_lo_de_clave_infra_se_informa_sin_fallar(toy, ssh, capsys):
    _escribir(toy, MAPA_COHERENTE_CON_CLAVE_INFRA)
    (toy / "services/vmapp/.env.template").unlink()
    codigo, out = _coherencia(capsys, ssh)
    assert "Registrados y pendientes de capturar con la clave 'infra'" in out
    assert codigo == 0


def test_coherencia_despliegue_sin_plantilla_es_incoherente(toy, ssh, capsys):
    _escribir(toy, MAPA_COHERENTE)
    (toy / "services/app/.env.template").unlink()
    (toy / "services/vmapp/.env.template").unlink()
    codigo, out = _coherencia(capsys, ssh)
    assert codigo == 1
    assert "despliegues sin plantilla" in out


def test_coherencia_registro_invalido_es_un_fallo(toy, ssh, capsys):
    _escribir(toy, MAPA_COHERENTE.replace("app: {ct: 201,", "app: {ct: texto,"))
    codigo, out = _coherencia(capsys, ssh)
    assert codigo == 1
    assert "El registro de despliegues no es válido" in out


def test_coherencia_maquina_con_nombre_declarada_vale(toy, ssh, capsys):
    """0.4.15: un programa en una máquina con nombre de `topologia.maquinas` es un registro válido."""
    _escribir(toy, MAPA_COHERENTE.replace("app: {ct: 201,", "app: {ct: texto,"))
    (toy / "boveda.yaml").write_text((toy / "boveda.yaml").read_text() + "  maquinas:\n    texto: local\n")
    codigo, out = _coherencia(capsys, ssh)
    assert "El registro de despliegues no es válido" not in out


def test_coherencia_las_plantillas_siguen_la_disposicion(toy):
    (toy / "boveda.yaml").write_text(BOVEDA_YAML + "disposicion:\n  plantillas: tpl/{servicio}.env\n")
    (toy / "tpl").mkdir()
    (toy / "tpl/app.env").write_text("TOKEN=${SECRET:app_token}\n")
    assert coherencia.plantillas_existentes(_datos.Datos.desde(toy)) == {"app"}


def test_coherencia_plantillas_por_defecto(toy):
    assert coherencia.plantillas_existentes(_datos.Datos.desde(toy)) == {"app", "vmapp"}


def test_coherencia_un_secreto_no_se_da_por_capturado_por_prefijo(toy, ssh, capsys):
    _escribir(toy, MAPA_COHERENTE_PREFIJO)
    (toy / "services/vmapp/.env.template").unlink()
    codigo, _ = _coherencia(capsys, ssh)
    assert codigo == 1


# ── ensayo: el .env renderado frente al vivo ────────────────────────────────

def test_ensayo_render_sustituye_el_secreto_y_quita_comentarios(toy, ssh):
    ssh()
    assert ensayo.render_env("app", {"APP_TOKEN": VALOR_APP}) == f"TOKEN={VALOR_APP}\n"
    assert ensayo.render_env("noexiste", {}) is None


def test_ensayo_identico_byte_a_byte(toy, ssh, capsys, monkeypatch):
    ssh(ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\n"})
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "201"])
    ensayo.main()
    out = capsys.readouterr().out
    assert "IDÉNTICO" in out and "byte a byte" in out
    assert VALOR_APP not in out


def test_ensayo_diff_dice_la_clave_y_las_huellas(toy, ssh, capsys, monkeypatch):
    ssh(ficheros={"/opt/app/.env": "TOKEN=otro-valor-distinto-en-el-proceso\n"})
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "201"])
    ensayo.main()
    out = capsys.readouterr().out
    assert "DIFF" in out and "TOKEN: render=" in out
    assert "IDÉNTICO" not in out
    assert VALOR_APP not in out


def test_ensayo_mismo_contenido_con_comentarios_es_equivalente(toy, ssh, capsys, monkeypatch):
    ssh(ficheros={"/opt/app/.env": f"# cabecera\nTOKEN={VALOR_APP}\n"})
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "201"])
    ensayo.main()
    out = capsys.readouterr().out
    assert "EQUIVAL" in out and "comentarios" in out


def test_ensayo_fichero_no_accesible_se_cuenta_como_fallo(toy, ssh, capsys, monkeypatch):
    ssh(ficheros={})
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "201"])
    ensayo.main()
    out = capsys.readouterr().out
    assert "NO ACCES" in out and "fallos: 1" in out


def test_ensayo_plantilla_que_falta_se_cuenta_como_fallo(toy, ssh, capsys, monkeypatch):
    (toy / "services/app/.env.template").unlink()
    ssh(ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\n"})
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "201"])
    ensayo.main()
    assert "SIN TPL" in capsys.readouterr().out


def test_ensayo_una_vm_se_lee_con_qm_guest_exec(toy, ssh, capsys, monkeypatch):
    m = ssh(ficheros={"/opt/vmapp/.env": f"TOKEN={VALOR_APP}\n"})
    (toy / "services/vmapp/.env.template").write_text("TOKEN=${SECRET:app_token}\n")
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "130"])
    ensayo.main()
    out = capsys.readouterr().out
    assert any(c == "qm guest exec 130 --pass-stdin 1 -- sh -s" for _, c in m.ordenes)
    assert "IDÉNTICO" in out


def test_ensayo_parse_env_quita_comillas_y_comentarios(toy):
    assert ensayo.parse_env('A="x y"\n# c\nB=\'z\'\n') == {"A": "x y", "B": "z"}


def test_ensayo_con_diff_sale_distinto_de_cero(toy, ssh, capsys, monkeypatch):
    ssh(ficheros={"/opt/app/.env": "TOKEN=otro-valor-distinto-en-el-proceso\n"})
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "201"])
    assert ensayo.main() == 1


# ── 3d-i: heredados de verificación arreglados en los dos motores ───────────

def test_comillas_llega_intacto_a_sh():
    # El helper que mete datos del registro en los guiones: lo que entra es lo que sale.
    from boveda.motor.entorno import comillas
    for valor in ["simple", "con'comilla", "$(touch no-se-crea)", "dos  espacios", "barra\\n"]:
        r = subprocess.run(["sh", "-c", f"printf %s {comillas(valor)}"], capture_output=True, text=True)
        assert r.stdout == valor, valor


def _sh_local(monkeypatch):
    """Ejecuta el guion REAL con sh en esta máquina, en vez de mandarlo a un guest."""
    monkeypatch.setattr(vivo, "remoto", lambda guest, script: subprocess.run(
        ["sh"], input=script, capture_output=True, text=True).stdout)


def test_vivo_lee_yaml_con_seccion_de_ruta_con_comilla(toy, monkeypatch, tmp_path):
    # Antes: awk -v s=%r y la ruta sin comillas. Con un ' en el nombre el guion no se
    # ejecutaba y el destino salía como «no aplicable».
    f = tmp_path / "pve'con-comilla.yml"
    f.write_text("pve:\n  token_value: abc123\notro:\n  token_value: nope\n")
    _sh_local(monkeypatch)
    assert vivo.valor_por_formato("201", "yaml", str(f), "token_value", "pve") == "abc123"


def test_vivo_lee_yaml_sin_seccion_y_yaml_lista_con_comilla(toy, monkeypatch, tmp_path):
    f = tmp_path / "x'y.yml"
    f.write_text("pve:\n  token_value: abc123\nlista:\n  - \"TOKEN:bcrypt$2y\"\n")
    _sh_local(monkeypatch)
    assert vivo.valor_por_formato("201", "yaml", str(f), "token_value", "") == "abc123"
    assert vivo.valor_por_formato("201", "yaml_lista", str(f), "TOKEN", "") == "TOKEN:bcrypt$2y"


def test_vivo_lee_variable_de_fichero_con_comilla_en_la_ruta(toy, monkeypatch, tmp_path):
    f = tmp_path / "app'.env"
    f.write_text("TOKEN=valor-leido\n")
    _sh_local(monkeypatch)
    assert vivo.leer_var_fichero("201", str(f), "TOKEN") == "valor-leido"


def test_vivo_un_formato_sin_lector_sin_variable_se_dice_en_los_ficheros(toy, ssh, capsys, monkeypatch):
    # El `env_ml` sin variable se saltaba en silencio; ahora sale como n/d y se cuenta.
    _escribir(toy, MAPA_PHP_SIN_VARIABLE.replace("formato: php", "formato: env_ml"))
    ssh(cts={"202": {}})
    codigo, out = _vivo(capsys, monkeypatch)
    assert "formato 'env_ml' sin comprobador" in out
    assert "ficheros sin comprobador (formato que este código no sabe leer): 1" in out


def test_ensayo_fallo_de_ssh_no_se_compara_como_el_env(toy, ssh, capsys, monkeypatch):
    # El texto de error de ssh se comparaba como si fuera el .env (y salía PARCIAL o DIFF).
    m = ssh(ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\n"})

    def run(orden, input=None, **kw):
        if orden[0] == "ssh":
            return subprocess.CompletedProcess(orden, 255, "", "ssh: connect to host nodo1: Connection refused\n")
        return m.run(orden, input=input, **kw)
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "201"])
    assert ensayo.main() == 1
    out = capsys.readouterr().out
    assert "NO ACCES" in out and "Connection refused" not in out


def test_ensayo_sale_con_0_solo_si_todo_es_identico(toy, ssh, capsys, monkeypatch):
    ssh(ficheros={"/opt/app/.env": f"TOKEN={VALOR_APP}\n"})
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "201"])
    assert ensayo.main() == 0


def test_ensayo_sin_nada_que_comparar_sale_con_1(toy, ssh, capsys, monkeypatch):
    ssh()
    monkeypatch.setattr(sys, "argv", ["vault-ensayo", "--ct", "999"])
    assert ensayo.main() == 1
    assert "No se ha comparado ningún servicio" in capsys.readouterr().out


def test_coherencia_una_subclave_cuenta_como_capturada(toy, ssh, capsys):
    # `nombre__base` (el formato de valor_para) SÍ es el secreto que se busca; el prefijo suelto no.
    # El vault trae `app_token__runner`: el secreto `app_token` está capturado.
    _escribir(toy, MAPA_COHERENTE)
    (toy / "services/vmapp/.env.template").unlink()
    ssh(sops={"services.sops.env": f"APP_TOKEN__RUNNER={VALOR_APP}\nOTRO={OTRO_VALOR}\n", "infrastructure.sops.yaml": INFRA})
    codigo, out = _coherencia(capsys, lambda: None)
    assert codigo == 0, out


# ── 0.7.2: por las operaciones (nodo conectado o destino), sin `ssh … pct exec … sh -s` ─────────────────────────────
# Ensayo real de la 0.7.2: con un destino, «¿usa el proceso vivo lo del vault?» daba SIN RESPUESTA (la orden forzada
# no acepta un guion libre) y la rotación paraba en «Deriva previa». Lo mismo pasaba con un nodo conectado.

class _Orden:
    """Un conector con la forma de OrdenFirmada: `vivo`, `leer` y `leer_dentro` por las operaciones."""

    def __init__(self, entorno=None, ficheros=None, unidades=None, mtimes=None, caido=False):
        from boveda.conectores import operaciones as op
        self.op = op
        self.conexiones = {"nodo1": object()}
        self.entorno = {"201": {"TOKEN": VALOR_APP, "OTRO": OTRO_VALOR}} if entorno is None else entorno
        self.ficheros = ficheros or {}
        self.unidades, self.mtimes, self.caido = unidades or {}, mtimes or {}, caido
        self.pedidos = []

    def es_destino(self, n):
        return False

    def lugar(self, ct):
        return self.op.Lugar("nodo1", str(ct))

    def lugar_nodo(self, n):
        return self.op.Lugar(n, "nodo")

    def vivo(self, lugar, variables, unidades=(), ficheros=()):
        self.pedidos.append(("vivo", lugar.objetivo, sorted(variables), list(unidades), list(ficheros)))
        if self.caido:
            raise self.op.ErrorConexion("no contesta")
        env = {k: v for k, v in self.entorno.get(lugar.objetivo, {}).items() if k in variables}
        return {"contenedores": [{"nombre": "app-1", "entorno": env}] if env else [],
                "unidades": self.unidades, "ficheros": self.mtimes}

    def leer(self, lugar, ruta):
        self.pedidos.append(("leer", lugar.objetivo, ruta))
        if ruta not in self.ficheros:
            raise self.op.NoExiste("no existe")
        return self.ficheros[ruta].encode()

    def leer_dentro(self, lugar, contenedor, ruta):
        return self.leer(lugar, ruta)


@pytest.fixture
def por_orden(monkeypatch):
    def montar(**kw):
        t = _Orden(**kw)
        monkeypatch.setattr(vivo, "_transporte", lambda: t)
        vivo._VIVO.clear()
        return t
    return montar


def test_vivo_por_orden_coincide_sin_ssh(toy, ssh, por_orden, capsys, monkeypatch):
    _escribir(toy, MAPA_SOLO_VARIABLES)
    m = ssh()
    t = por_orden()
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert codigo == 0, out
    assert "coinciden 2 · DISTINTOS 0" in out
    assert not m.ordenes, "por las operaciones no hay ssh con un guion libre"
    vivo_pedido = [p for p in t.pedidos if p[0] == "vivo"][0]
    assert vivo_pedido[2] == ["OTRO", "TOKEN"], "solo las variables del mapa"
    assert "app-backend" in vivo_pedido[3] and "/opt/app/.env" in vivo_pedido[4]
    for valor in (VALOR_APP, OTRO_VALOR):
        assert valor not in out


def test_vivo_por_orden_distinto_da_1(toy, ssh, por_orden, capsys, monkeypatch):
    _escribir(toy, MAPA_SOLO_VARIABLES)
    ssh()
    por_orden(entorno={"201": {"TOKEN": "otro-valor", "OTRO": OTRO_VALOR}})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert codigo == 1 and "DISTINTO" in out


def test_vivo_por_orden_sin_respuesta_no_es_verde(toy, ssh, por_orden, capsys, monkeypatch):
    _escribir(toy, MAPA_SOLO_VARIABLES)
    ssh()
    por_orden(caido=True)
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert codigo == 1 and "SIN RESPUESTA" in out


@pytest.mark.parametrize("arranque, veredicto", [(100, "RANCIO"), (300, "OK")])
def test_vivo_por_orden_lee_el_fichero_y_mira_si_el_proceso_es_rancio(toy, ssh, por_orden, capsys, monkeypatch,
                                                                        arranque, veredicto):
    _escribir(toy, MAPA_SOLO_VARIABLES)
    ssh()
    t = por_orden(entorno={}, ficheros={"/opt/app/.env": f"# c\nTOKEN={VALOR_APP}\nOTRO='{OTRO_VALOR}'\n"},
                  unidades={"app-backend": arranque}, mtimes={"/opt/app/.env": 200})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    assert veredicto in out, out
    assert codigo == (1 if veredicto == "RANCIO" else 0)
    assert ("leer", "201", "/opt/app/.env") in t.pedidos


def test_vivo_por_orden_ficheros_sueltos(toy, ssh, por_orden, capsys, monkeypatch):
    m = ssh()
    por_orden(ficheros={"/etc/app/key.pem": TLS + "\n"})
    codigo, out = _vivo(capsys, monkeypatch, "--ct", "201")
    limpio = re.sub(r"\x1b\[[0-9;]*m", "", out)
    assert re.search(r"OK +tls_key", limpio), limpio
    assert re.search(r"ficheros: 1 coinciden · 0 DISTINTOS · 0 no existen", limpio), limpio
    assert not [o for o in m.ordenes if "201" in o[1]], "el CT 201 va por las operaciones"


@pytest.mark.parametrize("fmt, texto, var, seccion, esperado", [
    ("yaml", "a:\n  token_value: uno\nb:\n  token_value: dos\n", "token_value", "b", "dos"),
    ("yaml", "a:\n  token_value: uno\nc: 1\n  token_value: x\n", "token_value", "a", "uno"),
    ("yaml", "a:\n  otra: 1\nc: 1\n  token_value: x\n", "token_value", "a", None),
    ("yaml", "- clave: valor\n", "clave", None, "valor"),
    ("yaml_lista", 'users:\n  - "admin:$apr1$x"\n', "admin", None, "admin:$apr1$x"),
    ("postfix_sasl", "[smtp.x]:587 usuario:la-clave\n", None, None, "la-clave"),
    ("php", "x", "y", None, None)])
def test_valor_de_texto_como_los_guiones(fmt, texto, var, seccion, esperado):
    assert vivo.valor_de_texto(fmt, texto, var, seccion) == esperado


def test_linea_de_variable_en_el_orden_de_los_grep():
    texto = "#TOKEN=no\nX='TOKEN' => 'php',\nTOKEN=env\n$CFG->TOKEN = 'moodle';\n"
    assert vivo.linea_de_variable(texto, "TOKEN") == "TOKEN=env"
    assert vivo.valor_de_linea(vivo.linea_de_variable("'dbpassword' => 'p',\n", "dbpassword")) == "p"
    assert vivo.valor_de_linea(vivo.linea_de_variable("$CFG->dbpass = 'm';\n", "dbpass")) == "m"
    assert vivo.linea_de_variable("OTRA=1\n", "TOKEN") is None
