"""Rotación (paso 3c del plan de la bóveda completa): `rotar`, `rotar_clave_bd`, `boveda_cli`,
`menu`, `pendientes` y `vault.{poner,sacar,huellas_cli}`, trasladados de las herramientas de antes `ops/`.

La paridad con las herramientas viejas la mide el arnés de las herramientas de antes (`ops/paridad/paridad.py`),
en seco sobre el registro real y escribiendo en el taller. Aquí no hay red ni datos reales: datos de juguete,
un `sops` falso que guarda el claro cifrado en un fichero de juguete, un `ssh` que no contesta, y las
piezas que escriben en los CT sustituidas en su frontera (`escritores.escribir`, `_reiniciar`,
`verificar_vivo`, `correr`). Lo que NO se sustituye es lo que se quiere probar: el orden de las
operaciones, el diario, el cerrojo y el fichero del vault.

Ninguna prueba imprime ni deja en argv un valor: se comprueba con el `sops`, el `ssh` y el `correr`
falsos, que apuntan cada orden.

Los `xfail(strict=True)` son fallos HEREDADOS del código viejo: el traslado no los arregla (plan §4,
paso 3d). Son estrictos: cuando alguien los arregle, el XPASS obliga a quitar la marca.
"""
import base64
import contextlib
import io
import json
import pathlib
import re
import subprocess
import sys
import textwrap

import pytest

from boveda.motor import cerrojo, diario, escritores
from boveda.motor.rotacion import _orden, boveda_cli, menu, pendientes
from boveda.motor.rotacion import rotar as rot
from boveda.motor.rotacion import rotar_clave_bd as bd
from boveda.motor.vault import huellas_cli, poner, sacar

VIEJO_T = "valor-viejo-de-juguete-token-1111"
VIEJO_O = "valor-viejo-de-juguete-otro-2222"
PG = "clave-pg-de-juguete-nextcloud-3333"
EXTERNO = "valor-externo-de-juguete-4444"
PREFIJO = "ENC[FAKE,"

MOODLE = "clave-moodle-de-juguete-5555"

CLARO = (f"APP_TOKEN={VIEJO_T}\nOTRO={VIEJO_O}\nPG_NEXTCLOUD={PG}\n"
         f"EXTERNO={EXTERNO}\nMOODLE_DB={MOODLE}\n")

BOVEDA_YAML = textwrap.dedent("""\
    topologia:
      nodo_por_defecto: nodo1
      nodos: {129: nodo2, 201: nodo1}
      vms: []
      hosts: [copias]
    bases_de_datos:
      postgres_ct: 129
      postgres:
        nextcloud: {clave: PG_NEXTCLOUD, ct: 128, base: nextcloud}
      mysql:
        moodle: {clave: MOODLE_DB, ct: 902, base: moodle, host: localhost}
    """)

MAPA = textwrap.dedent("""\
    esquema: 1
    services:
      app_token:
        rotacion: interna
        origen: {clave: APP_TOKEN}
        destinos:
          - {ct: 201, var: TOKEN, fichero: /opt/app/.env, servicio: app}
          - {ct: 202, var: TOKEN, fichero: /opt/web/.env, servicio: web}
      otro:
        rotacion: interna
        origen: {clave: OTRO}
        destinos:
          - {ct: 201, var: OTRO, fichero: /opt/app/.env, servicio: app}
      externo:
        rotacion: externa
        origen: {clave: EXTERNO}
        panel: "panel de juguete"
        destinos:
          - {ct: 201, var: X, fichero: /opt/app/.env, servicio: app}
      pg_nextcloud:
        rotacion: postgres
        rol: nextcloud
        origen: {clave: PG_NEXTCLOUD}
        destinos:
          - {ct: 128, servicio: nextcloud, var: DB_PASSWORD}
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
      web: {ct: 202, env: /opt/web/.env, unidad: web-backend}
    """)

# Un destino de formato (pem) más en el mismo secreto: para lo que se deshace al fallar.
_DESTINO_WEB = "      - {ct: 202, var: TOKEN, fichero: /opt/web/.env, servicio: web}\n"
MAPA_CON_FORMATO = MAPA.replace(
    _DESTINO_WEB,
    _DESTINO_WEB
    + "      - {ct: 203, fichero: /etc/app/token.pem, formato: pem}\n"
    + "      - {ct: 204, fichero: /etc/app/token2.pem, formato: pem}\n")
assert MAPA_CON_FORMATO != MAPA, "la sustitución del mapa de formatos no se ha aplicado"

PLANTILLA_APP = "TOKEN=${SECRET:app_token}\nOTRO=${SECRET:otro}\n"
PLANTILLA_WEB = "TOKEN=${SECRET:app_token}\n"


def sin_color(texto: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", texto)


def cifrar(texto: str) -> str:
    """El «cifrado» de juguete: el claro en base64, con la forma de un fichero de sops."""
    return PREFIJO + base64.b64encode(texto.encode()).decode() + "]\n"


def claro_del_vault(toy) -> dict:
    """El contenido del vault de servicios, descifrado con el mismo falso."""
    t = (toy / "vault/sops/services.sops.env").read_text()
    texto = base64.b64decode(t[len(PREFIJO):].strip()[:-1]).decode()
    return {l.split("=", 1)[0]: l.split("=", 1)[1] for l in texto.splitlines() if "=" in l}


class Entorno:
    """El `sops`, el `ssh`, el `git` y el vault-poner de los que dependen las herramientas, falsos.
    Guarda todo argv que se ejecuta: una prueba busca ahí un valor y no lo encuentra."""

    def __init__(self):
        self.argvs = []
        self.ssh = []             # (máquina, comando remoto, script por stdin)
        self.fallar_cifrar = False
        self.respuesta_ssh = lambda script: (255, "")     # el nodo no contesta, por defecto
        self.escritos = []        # (ruta, valor) de cada escritor de formato que se ejecuta

    def run(self, orden, input=None, **_):
        self.argvs.append(list(orden))
        if orden[0] == "sops":
            return self._sops(orden, input)
        if orden[0] == "git":
            return subprocess.CompletedProcess(orden, 0, "", "")
        if orden[0] == "ssh":
            self.ssh.append((orden[-2], orden[-1], input or ""))
            rc, salida = self.respuesta_ssh(input or "")
            return subprocess.CompletedProcess(orden, rc, salida, "" if rc == 0 else "ssh: no contesta")
        if orden[1:5] == ["-I", "-B", "-m", "boveda.motor.escritores"]:
            self.escritos.append((orden[orden.index("--ruta") + 1], input or ""))
            return subprocess.CompletedProcess(orden, 0, "", "")
        if orden[1:5] == ["-I", "-B", "-m", "boveda.motor.desplegador"]:
            return subprocess.CompletedProcess(orden, 0, "", "")
        if orden[1:5] == ["-I", "-B", "-m", "boveda.motor.vault.poner"]:
            return self._poner(orden, input or "")
        raise AssertionError(f"orden no prevista: {orden}")

    def _sops(self, orden, entrada=None):
        if orden[1] == "-d":
            t = pathlib.Path(orden[2]).read_text()
            if not t.startswith(PREFIJO):
                return subprocess.CompletedProcess(orden, 1, "", "no se puede descifrar")
            claro = base64.b64decode(t[len(PREFIJO):].strip()[:-1]).decode()
            return subprocess.CompletedProcess(orden, 0, claro, "")
        # Solo por stdin (0.9.10): un cifrado «en el sitio» obligaría a dejar antes el vault en claro en el disco.
        assert orden[1:3] == ["encrypt", "--filename-override"], f"orden de sops no prevista: {orden}"
        if self.fallar_cifrar:
            return subprocess.CompletedProcess(orden, 1, b"", b"fallo simulado al cifrar")
        return subprocess.CompletedProcess(orden, 0, cifrar(entrada.decode()).encode(), b"")

    def _poner(self, orden, entrada):
        """El vault-poner real, en proceso, con la entrada por stdin como lo haría el pipe."""
        viejo_argv, viejo_stdin = sys.argv, sys.stdin
        sys.argv, sys.stdin = ["vault-poner", orden[-1]], io.StringIO(entrada)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                try:
                    rc = poner.main()
                except SystemExit as e:
                    rc = e.code if isinstance(e.code, int) else 1
                    if e.code and not isinstance(e.code, int):
                        buf.write(str(e.code))
        finally:
            sys.argv, sys.stdin = viejo_argv, viejo_stdin
        return subprocess.CompletedProcess(orden, rc, buf.getvalue(), "")


@pytest.fixture
def toy(tmp_path, monkeypatch):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops/vault-mapa.yaml").write_text(MAPA)
    (tmp_path / "boveda.yaml").write_text(BOVEDA_YAML)
    (tmp_path / "vault/sops").mkdir(parents=True)
    (tmp_path / "vault/sops/services.sops.env").write_text(cifrar(CLARO))
    (tmp_path / "services/app").mkdir(parents=True)
    (tmp_path / "services/app/.env.template").write_text(PLANTILLA_APP)
    (tmp_path / "services/web").mkdir(parents=True)
    (tmp_path / "services/web/.env.template").write_text(PLANTILLA_WEB)
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    monkeypatch.setenv("BOVEDA_CERROJO", str(tmp_path / "estado/cerrojo"))
    monkeypatch.setenv("BOVEDA_DIARIO", str(tmp_path / "estado"))
    monkeypatch.setenv("BOVEDA_PIMIENTA", str(tmp_path / "sin-pimienta"))
    monkeypatch.setattr(sys, "argv", ["herramienta"])
    return tmp_path


@pytest.fixture
def entorno(toy, monkeypatch):
    e = Entorno()
    monkeypatch.setattr(subprocess, "run", e.run)
    # 0.7.2: las operaciones del transporte (rotar_clave_bd) no salen a la red: ssh «no contesta» (255), salvo que la
    # prueba use `receptor`, que lo sustituye por sus respuestas.
    from boveda.conectores import orden_forzada as of
    monkeypatch.setattr(of, "correr_con_tope", lambda argv, entrada, tope, tiempo=None, env=None: (255, b"", b"", False))
    from boveda.motor.rotacion import rotar_clave_bd as _bd
    _bd._CONECTOR.clear()
    monkeypatch.setattr(_bd, "PAUSA", 0)
    # 0.9.10: los hijos de una rotación van por `_orden.correr` (grupo propio y sin TimeoutExpired), no por `run`.
    monkeypatch.setattr(_orden, "correr", lambda cmd, cwd, entrada=None, tiempo=400: e.run(cmd, input=entrada))
    return e


def _sin_comprobaciones_en_vivo(monkeypatch, vivo=True, funcional=None):
    """Sustituye lo que toca a un CT: el proceso vivo, la prueba funcional y el reinicio."""
    monkeypatch.setattr(rot, "verificar_vivo", lambda ct=None, secreto=None, recien=False: vivo)
    monkeypatch.setattr(rot, "prueba_funcional", lambda ent, valor, etiqueta="": funcional)


# ── rotar: el guion de un secreto entero ────────────────────────────────────

def test_lista_muestra_modos_y_ningun_valor(toy, entorno, capsys):
    assert rot.listar() is None
    salida = sin_color(capsys.readouterr().out)
    assert "INTERNA (2)" in salida and "app_token" in salida
    assert "EXTERNA" in salida and "externo" in salida
    assert VIEJO_T not in salida and EXTERNO not in salida


def test_el_mysql_delega_con_el_modulo_del_paquete_y_su_rol_lleva_valor(toy):
    orden = rot.orden_mysql("moodle", True)
    assert orden[1:6] == ["-I", "-B", "-m", "boveda.motor.rotacion.rotar_clave_bd", "--rol"] and orden[6] == "moodle"
    assert orden[-1] == "--aplicar"


def test_el_argparse_de_rotar_clave_bd_acepta_la_orden_que_manda_rotar(toy, entorno, monkeypatch, capsys):
    # El fallo de 2026-11-14: `--rol` sin valor, y argparse rechazaba la orden con código 2.
    monkeypatch.setattr(sys, "argv", ["rotar-clave-bd", "--rol", "moodle"])
    rc = bd.main()
    assert rc == 1                       # ensayo: el ssh falso no conecta
    assert "no conecta" in capsys.readouterr().out


def test_verificar_vivo_llama_al_modulo_del_paquete(toy, monkeypatch):
    llamadas = []
    monkeypatch.setattr(rot, "correr", lambda cmd, entrada_txt=None, t=400: llamadas.append(cmd) or
                        subprocess.CompletedProcess(cmd, 0, "", ""))
    assert rot.verificar_vivo(201, "app_token") is True
    assert llamadas[0][1:5] == ["-I", "-B", "-m", "boveda.motor.verificacion.vivo"]
    assert llamadas[0][-2:] == ["--secreto", "app_token"]


def test_rotar_un_externo_no_escribe_nada(toy, entorno, capsys):
    antes = (toy / "vault/sops/services.sops.env").read_text()
    assert rot.rotar("externo", True) == 2
    assert (toy / "vault/sops/services.sops.env").read_text() == antes
    assert "una persona" in capsys.readouterr().out


def test_escribir_vault_si_falla_el_cifrado_deja_el_fichero_como_estaba(toy, entorno):
    antes = (toy / "vault/sops/services.sops.env").read_bytes()
    entorno.fallar_cifrar = True
    assert rot.escribir_vault({"APP_TOKEN": "nuevo"}) is False
    assert (toy / "vault/sops/services.sops.env").read_bytes() == antes


def test_revertir_deshace_tambien_los_destinos_con_formato(toy, entorno, monkeypatch):
    (toy / "ops/vault-mapa.yaml").write_text(MAPA_CON_FORMATO)
    _sin_comprobaciones_en_vivo(monkeypatch)
    escritos, desplegados = [], []

    def correr(cmd, entrada_txt=None, t=400):
        if cmd[1:5] == ["-I", "-B", "-m", "boveda.motor.escritores"]:
            ruta = cmd[cmd.index("--ruta") + 1]
            if ruta == "/etc/app/token2.pem":
                return subprocess.CompletedProcess(cmd, 1, "", "fallo simulado")
            escritos.append((ruta, entrada_txt))
        if cmd[1:5] == ["-I", "-B", "-m", "boveda.motor.desplegador"] and "--aplicar" in cmd:
            desplegados.append(cmd[5])     # el CT redesplegado
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(rot, "correr", correr)
    assert rot.rotar("app_token", True) == 1
    # tras la vuelta atrás, los CT con .env se redespliegan (con el vault ya restaurado)
    assert {"201", "202"} <= set(desplegados), desplegados
    ultimo = {ruta: valor for ruta, valor in escritos}
    assert ultimo["/etc/app/token.pem"] == VIEJO_T
    assert claro_del_vault(toy)["APP_TOKEN"] == VIEJO_T, "el vault quedó con el valor NUEVO"


def test_el_valor_nuevo_no_sale_por_argv_ni_por_pantalla(toy, entorno, monkeypatch, capsys):
    (toy / "ops/vault-mapa.yaml").write_text(MAPA)
    _sin_comprobaciones_en_vivo(monkeypatch)
    monkeypatch.setattr(rot, "correr", lambda cmd, entrada_txt=None, t=400:
                        subprocess.CompletedProcess(cmd, 0, "", ""))
    assert rot.rotar("app_token", True) == 0
    nuevo = claro_del_vault(toy)["APP_TOKEN"]
    assert nuevo != VIEJO_T
    assert all(nuevo not in " ".join(a) for a in entorno.argvs)
    assert nuevo not in capsys.readouterr().out


# ── boveda_cli: rotación línea a línea, con cerrojo, diario y reanudar ─────

def _escritor_falso(monkeypatch, fallar_en=()):
    """`escritores.escribir` sustituido: anota (ct, ruta, valor) y falla en los destinos pedidos."""
    anotados = []

    def escribir(ct, formato, ruta, valor, clave=None, dentro=None, seccion=None, conector=None):
        anotados.append((str(ct), ruta, valor))
        return str(ct) not in fallar_en
    monkeypatch.setattr(escritores, "escribir", escribir)
    return anotados


def test_rotar_interna_linea_a_linea_completa_y_marca_el_diario(toy, entorno, monkeypatch, capsys):
    _sin_comprobaciones_en_vivo(monkeypatch)
    anotados = _escritor_falso(monkeypatch)
    reinicios = []
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: reinicios.append((ct, svc)) or True)
    assert boveda_cli.rotar("app_token", True, "prueba") == 0
    nuevo = claro_del_vault(toy)["APP_TOKEN"]
    assert nuevo != VIEJO_T
    assert [(ct, r) for ct, r, _ in anotados] == [("201", "/opt/app/.env"), ("202", "/opt/web/.env")]
    assert all(v == f"TOKEN={nuevo}" for _, _, v in anotados)   # cada línea, con su variable
    assert sorted((str(c), s) for c, s in reinicios) == [("201", "app"), ("202", "web")]
    eventos = diario.leer()
    assert eventos[-1]["resultado"] == "completada" and diario.abiertas() == {}
    assert "rotado:" in (toy / "ops/vault-mapa.yaml").read_text()
    assert nuevo not in capsys.readouterr().out


def test_rotacion_cortada_queda_abierta_y_reanudar_completa_con_otro_valor(toy, entorno, monkeypatch):
    _sin_comprobaciones_en_vivo(monkeypatch)
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: True)
    anotados = _escritor_falso(monkeypatch, fallar_en=("202",))
    assert boveda_cli.rotar("app_token", True, "prueba") == 1
    primero = claro_del_vault(toy)["APP_TOKEN"]
    abiertas = diario.abiertas()
    assert len(abiertas) == 1
    (op,) = abiertas
    assert abiertas[op]["hechos"]["201:/opt/app/.env"] == "aplicado"
    assert "202:/opt/web/.env" not in abiertas[op]["hechos"]

    anotados.clear()
    _escritor_falso(monkeypatch)          # ya no falla
    assert boveda_cli.reanudar("prueba") == 0
    segundo = claro_del_vault(toy)["APP_TOKEN"]
    assert segundo != primero             # la reanudación genera OTRO valor, no el que se quedó a medias
    assert diario.abiertas() == {}
    cierres = [e for e in diario.leer() if e.get("op") == op and e.get("evento") == "cerrar"]
    assert cierres and cierres[-1]["resultado"].startswith("sustituida-por-")
    assert all(v == f"TOKEN={segundo}" for _, _, v in anotados)


def test_no_rota_encima_de_una_deriva_previa(toy, entorno, monkeypatch, capsys):
    _sin_comprobaciones_en_vivo(monkeypatch, vivo=False)
    anotados = _escritor_falso(monkeypatch)
    antes = (toy / "vault/sops/services.sops.env").read_bytes()
    assert boveda_cli.rotar("app_token", True, "prueba") == 1
    assert anotados == []
    assert (toy / "vault/sops/services.sops.env").read_bytes() == antes
    assert "Deriva previa" in capsys.readouterr().out


def test_el_cerrojo_ocupado_no_escribe_nada(toy, entorno, monkeypatch):
    _sin_comprobaciones_en_vivo(monkeypatch)
    anotados = _escritor_falso(monkeypatch)
    antes = (toy / "vault/sops/services.sops.env").read_bytes()
    with cerrojo.escritor("otro proceso", cerrojo.ruta_cerrojo()):
        with pytest.raises(cerrojo.Ocupado):
            boveda_cli.rotar("app_token", True, "prueba")
    assert anotados == [] and (toy / "vault/sops/services.sops.env").read_bytes() == antes


def test_un_secreto_no_interna_no_se_rota_por_esta_orden(toy, entorno, monkeypatch, capsys):
    assert boveda_cli.rotar("otro_inexistente", True, "prueba") == 1
    with pytest.raises(boveda_cli.NoRotable):
        boveda_cli.planificar("externo", "x")


def test_estado_sin_operaciones_abiertas(toy, entorno, capsys):
    assert boveda_cli.estado() == 0
    assert "Ninguna operación abierta" in capsys.readouterr().out


# ── vault-poner: el valor entra por stdin, y el fichero vuelve tal cual si algo falla ──

def test_poner_escribe_relee_y_no_imprime_el_valor(toy, entorno, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["vault-poner", "OTRO"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("valor-nuevo-de-prueba-9999\n"))
    assert poner.main() == 0
    assert claro_del_vault(toy)["OTRO"] == "valor-nuevo-de-prueba-9999"
    salida = capsys.readouterr().out
    assert "valor-nuevo-de-prueba-9999" not in salida and "OK" in salida
    assert "valor-nuevo-de-prueba-9999" not in " ".join(" ".join(a) for a in entorno.argvs)


def test_poner_si_falla_el_cifrado_deja_el_fichero_byte_a_byte(toy, entorno, monkeypatch):
    antes = (toy / "vault/sops/services.sops.env").read_bytes()
    entorno.fallar_cifrar = True
    monkeypatch.setattr(sys, "argv", ["vault-poner", "OTRO"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("valor-nuevo-de-prueba-9999\n"))
    assert poner.main() == 1
    assert (toy / "vault/sops/services.sops.env").read_bytes() == antes


def test_poner_no_admite_un_valor_multilinea_en_services(toy, entorno, monkeypatch):
    antes = (toy / "vault/sops/services.sops.env").read_bytes()
    monkeypatch.setattr(sys, "argv", ["vault-poner", "OTRO"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("uno\ndos\n"))
    with pytest.raises(SystemExit):
        poner.main()
    assert (toy / "vault/sops/services.sops.env").read_bytes() == antes


# ── vault-sacar y vault-huellas ────────────────────────────────────────────

def test_sacar_sin_tuberia_solo_da_la_huella(toy, entorno, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["vault-sacar", "APP_TOKEN"])
    assert sacar.main() == 0
    salida = capsys.readouterr().out
    assert VIEJO_T not in salida and "car." in salida


def test_sacar_con_tuberia_emite_el_valor_crudo(toy, entorno, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["vault-sacar", "APP_TOKEN", "--tuberia"])
    assert sacar.main() == 0
    assert capsys.readouterr().out == VIEJO_T


def test_sacar_si_no_se_puede_descifrar_no_dice_que_no_esta(toy, entorno, monkeypatch):
    """El fichero de infrastructure no se abre (falta la clave 'infra'): «no está en el
    vault» sería mentira, porque el secreto puede estar ahí."""
    (toy / "vault/sops/infrastructure.sops.yaml").write_text("sin cifrar: nada\n")
    monkeypatch.setattr(sys, "argv", ["vault-sacar", "clave_que_no_existe"])
    with pytest.raises(SystemExit) as e:
        sacar.main()
    salida = sin_color(str(e.value.code))
    assert "no se puede descifrar" in salida and "infrastructure" in salida
    assert "no esta en el vault" not in salida


def test_crear_pimienta_la_deja_0600_y_no_la_pisa(toy, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_PIMIENTA", str(toy / "pim/pimienta"))
    monkeypatch.setattr(sys, "argv", ["vault-huellas", "--crear-pimienta"])
    assert huellas_cli.main() == 0
    assert (toy / "pim/pimienta").stat().st_mode & 0o777 == 0o600
    assert huellas_cli.main() == 1
    assert (toy / "pim/pimienta").read_text().strip() not in capsys.readouterr().out


# ── rotar-clave-bd: el nodo sale de la topología y la contraseña nunca va por argv ──

@pytest.fixture
def receptor(monkeypatch):
    """0.7.2: los pasos remotos de rotar_clave_bd van por las operaciones del transporte (sin nodos conectados, el
    ssh de siempre con `pct exec`). Se finge en su frontera, `correr_con_tope`: se apunta cada argv y lo que va por
    stdin, y `responder(orden, entrada)` dice qué contesta el CT (por defecto, ssh no llega)."""
    from boveda.conectores import orden_forzada as of
    llamadas = []
    respuesta = {"f": lambda orden, entrada: (255, b"")}

    def correr(argv, entrada, tope, tiempo=None, env=None):
        llamadas.append((list(argv), entrada or b""))
        rc, salida = respuesta["f"](" ".join(argv), entrada or b"")
        return rc, salida, b"", False

    monkeypatch.setattr(of, "correr_con_tope", correr)
    bd._CONECTOR.clear()
    yield llamadas, respuesta
    bd._CONECTOR.clear()


def test_clave_bd_llega_al_nodo_de_la_topologia_no_a_nodo1_escrito(toy, entorno, receptor):
    assert bd._conector().lugar("129").nodo == "nodo2"          # la topología de este juguete pone el 129 en nodo2
    (toy / "boveda.yaml").write_text(BOVEDA_YAML.replace("nodos: {129: nodo2, 201: nodo1}", "nodos: {}"))
    bd._CONECTOR.clear()
    assert bd._conector().lugar("129").nodo == "nodo1"          # sin nodos declarados, manda nodo_por_defecto


def test_clave_bd_pasa_la_contrasena_por_stdin_y_nunca_por_argv(toy, entorno, receptor, monkeypatch, capsys):
    llamadas, _ = receptor
    monkeypatch.setattr(sys, "argv", ["rotar-clave-bd", "--rol", "nextcloud"])
    assert bd.main() == 1
    assert "no conecta" in capsys.readouterr().out
    assert llamadas, "debía haber intentado conectar"
    assert all(PG not in " ".join(a) for a, _ in llamadas) and all(PG not in " ".join(a) for a in entorno.argvs)
    assert any(PG.encode() in entrada for _, entrada in llamadas)
    assert any("pct exec 129" in " ".join(a) and "select 1" in " ".join(a) for a, _ in llamadas)
    assert all("nodo2" in a for a, _ in llamadas)              # el nodo del 129 en la topología, no uno fijo


def test_clave_bd_revertir_deshace_tambien_los_destinos_con_formato(toy, entorno, receptor, monkeypatch):
    nuevo_mapa = MAPA.replace("      - {ct: 128, servicio: nextcloud, var: DB_PASSWORD}\n",
                              "      - {ct: 128, servicio: nextcloud, var: DB_PASSWORD}\n"
                              "      - {ct: 128, fichero: /var/www/config.php, formato: php, var: dbpassword}\n")
    assert nuevo_mapa != MAPA
    (toy / "ops/vault-mapa.yaml").write_text(nuevo_mapa)
    conexiones = []

    def responder(orden, entrada):
        if "select 1" in orden:
            conexiones.append(1)
            return (0, b"CONECTA\n") if len(conexiones) == 1 else (4, b"")   # la primera conecta; la nueva, no
        return (0, b"CAMBIADO\n")                                           # ALTER ROLE, ida y vuelta
    receptor[1]["f"] = responder
    monkeypatch.setattr(sys, "argv", ["rotar-clave-bd", "--rol", "nextcloud", "--aplicar"])
    assert bd.main() == 1
    php = [valor for ruta, valor in entorno.escritos if ruta == "/var/www/config.php"]
    assert php and php[-1].strip() == PG


def test_clave_bd_si_no_puede_devolver_la_clave_no_revierte_el_vault(toy, entorno, receptor, monkeypatch, capsys):
    """Si el ALTER ROLE de vuelta falla, el servidor tiene la clave NUEVA. Revertir el
    vault dejaría al servidor y al vault en desacuerdo: se deja todo con la nueva."""
    (toy / "ops/vault-mapa.yaml").write_text(MAPA)
    _sin_comprobaciones_en_vivo(monkeypatch)
    conexiones, alter = [], []

    def responder(orden, entrada):
        if "select 1" in orden:
            conexiones.append(1)
            return (0, b"CONECTA\n") if len(conexiones) == 1 else (4, b"")   # la nueva no conecta
        if "ALTER ROLE" in orden:
            alter.append(1)
            return (0, b"CAMBIADO\n") if len(alter) == 1 else (4, b"")      # la vuelta falla
        return (0, b"")
    receptor[1]["f"] = responder
    monkeypatch.setattr(sys, "argv", ["rotar-clave-bd", "--rol", "nextcloud", "--aplicar"])
    assert bd.main() == 1
    assert "NO SE PUDO devolver la contraseña anterior" in sin_color(capsys.readouterr().out)
    assert claro_del_vault(toy)["PG_NEXTCLOUD"] != PG, "el vault volvió a la clave anterior"


def test_clave_bd_escribir_vault_si_falla_el_cifrado_deja_el_fichero_como_estaba(toy, entorno):
    antes = (toy / "vault/sops/services.sops.env").read_bytes()
    entorno.fallar_cifrar = True
    assert bd.escribir_vault({"PG_NEXTCLOUD": "nuevo"}) is False
    assert (toy / "vault/sops/services.sops.env").read_bytes() == antes


# ── pendientes y menú: lectura, sin valores ──────────────────────────────────

def test_pendientes_se_deriva_del_mapa_y_no_enseña_valores(toy, entorno, capsys):
    assert pendientes.main() == 0
    salida = capsys.readouterr().out
    assert "app_token" in salida and "externo" in salida
    assert VIEJO_T not in salida and EXTERNO not in salida


def test_menu_sin_entrada_lista_y_sale_sin_tocar_nada(toy, entorno, monkeypatch, capsys):
    antes = (toy / "vault/sops/services.sops.env").read_bytes()

    def sin_entrada(_=""):
        raise EOFError
    monkeypatch.setattr("builtins.input", sin_entrada)
    assert menu.main() == 0
    salida = capsys.readouterr().out
    assert "externo" in salida and EXTERNO not in salida and VIEJO_T not in salida
    assert (toy / "vault/sops/services.sops.env").read_bytes() == antes


def test_rotar_py_no_rota_encima_de_una_deriva_previa(toy, entorno, monkeypatch, capsys):
    _sin_comprobaciones_en_vivo(monkeypatch, vivo=False)
    llamadas = []
    monkeypatch.setattr(rot, "correr", lambda cmd, entrada_txt=None, t=400: llamadas.append(cmd) or
                        subprocess.CompletedProcess(cmd, 0, "", ""))
    antes = (toy / "vault/sops/services.sops.env").read_bytes()
    assert rot.rotar("app_token", True) == 1
    assert (toy / "vault/sops/services.sops.env").read_bytes() == antes
    assert not any("boveda.motor.escritores" in " ".join(c) for c in llamadas)
    assert "NO usa lo que dice el vault" in capsys.readouterr().out
