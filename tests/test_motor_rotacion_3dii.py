"""Modos nuevos de la rotación (paso 3d-ii del plan de la bóveda completa). Solo en `boveda`:
no tienen paridad con las herramientas de antes, y las diferencias que causan están listadas en
`ops/paridad/diferencias-esperadas.yaml` del repo de datos.

  · `derivada` con herramienta (apr1 y bcrypt): la contraseña se ENTREGA antes de cambiar nada.
  · Rotación línea a línea de destinos de cualquier formato, con el escritor de cada uno.
  · Copias en bases de datos: un paso manual que bloquea el cierre hasta que una persona lo marca.
  · `no_rotar` enseña su procedimiento.

Las herramientas externas (openssl, shred, sops, ssh) se sustituyen en su frontera, como en
test_motor_rotacion.py. Ninguna prueba deja un valor en argv, en la salida o en el diario.
"""
import os
import stat
import subprocess

import pytest

from boveda.motor import cerrojo, diario, escritores, registro
from boveda.motor.rotacion import boveda_cli
from boveda.motor.rotacion import derivada as der
from boveda.motor.rotacion import rotar as rot

from test_motor_rotacion import (CLARO, MAPA, PLANTILLA_APP, VIEJO_T, cifrar, claro_del_vault,  # noqa: F401
                                  entorno, toy)

ADMIN_VIEJO = "admin:$2y$12$" + "a" * 53          # hash de juguete, con la forma de bcrypt
EXTRA_SERVICIOS = """\
  admin_auth:
    rotacion: derivada
    herramienta: apr1
    usuario: admin
    origen: {clave: ADMIN_AUTH}
    destinos:
      - {ct: 202, formato: yaml_lista, fichero: /opt/web/routers.yml, var: admin}
  formato_interna:
    rotacion: interna
    origen: {clave: FORMATO_INTERNA}
    destinos:
      - {ct: 203, formato: yaml_lista, fichero: /opt/web/routers.yml, var: token}
      - {ct: 204, formato: fichero, fichero: /etc/app/token.txt}
"""
MAPA_3DII = MAPA.replace("  externo:\n", EXTRA_SERVICIOS + "  externo:\n").replace(
    "despliegues:\n", "en_base_de_datos:\n  copia_de_juguete:\n    base: juguete_db\n"
                      "    secreto: otro\n    pasos: \"cambiar la clave en la base\"\ndespliegues:\n")
assert "admin_auth" in MAPA_3DII and "copia_de_juguete" in MAPA_3DII


_RUN_REAL = subprocess.run          # antes de que el `entorno` lo sustituya


@pytest.fixture
def toy3(toy, entorno, monkeypatch):
    """El juguete con el mapa de 3d-ii y un ADMIN_AUTH en el vault. El hash apr1 es un
    doble determinista: el real (openssl) lo prueba test_el_hash_de_cada_herramienta_*."""
    monkeypatch.setattr(der, "hash_apr1",
                        lambda claro, sal=None: f"$apr1${sal or 'SALSAFIJ'}$" + "x" * 22)
    # `shred` es real: destruye el fichero de entrega de verdad. El resto, al `entorno`.
    ejecutar_falso = entorno.run

    def ejecutar(orden, input=None, **kw):
        if orden[0] == "shred":
            return _RUN_REAL(orden, input=input, **kw)
        return ejecutar_falso(orden, input=input, **kw)
    monkeypatch.setattr(subprocess, "run", ejecutar)
    (toy / "ops/vault-mapa.yaml").write_text(MAPA_3DII)
    (toy / "vault/sops/services.sops.env").write_text(
        cifrar(CLARO + f"ADMIN_AUTH={ADMIN_VIEJO}\nFORMATO_INTERNA=valor-viejo-de-formato-1234\n"))
    monkeypatch.setenv("BOVEDA_ENTREGA", str(toy))
    return toy


def _sin_vivo(monkeypatch, funcional=None):
    monkeypatch.setattr(rot, "verificar_vivo", lambda ct=None, secreto=None, recien=False: True)
    monkeypatch.setattr(rot, "prueba_funcional", lambda ent, valor, etiqueta="": funcional)
    monkeypatch.setattr(boveda_cli.rot, "verificar_vivo", lambda ct=None, secreto=None, recien=False: True)


def _argvs_con(entorno, texto):
    return [a for a in entorno.argvs if any(texto in str(x) for x in a)]


# ── derivada: el hash y la entrega ──────────────────────────────────────────

@pytest.mark.parametrize("herramienta", ["apr1", "bcrypt"])
def test_el_hash_de_cada_herramienta_comprueba_su_contrasena(herramienta):
    claro = der.generar_claro()
    linea = der.linea_htpasswd(herramienta, "admin", claro)
    assert linea.startswith("admin:$")
    h = linea.split(":", 1)[1]
    assert der.comprobar(herramienta, claro, h)
    assert not der.comprobar(herramienta, claro + "x", h)


def test_apr1_y_bcrypt_tienen_el_prefijo_que_espera_htpasswd_y_traefik():
    assert der.linea_htpasswd("apr1", "u", "Clave12345abcd").split(":")[1].startswith("$apr1$")
    assert der.linea_htpasswd("bcrypt", "u", "Clave12345abcd").split(":")[1].startswith("$2y$12$")


def test_usuario_con_dos_puntos_o_vacio_no_se_escribe():
    with pytest.raises(der.ErrorDerivada):
        der.linea_htpasswd("apr1", "ad:min", "Clave12345abcd")
    with pytest.raises(der.ErrorDerivada):
        der.linea_htpasswd("apr1", "", "Clave12345abcd")


def test_la_contrasena_va_por_stdin_y_nunca_en_argv(monkeypatch):
    claro = "ClaveDeJuguete987xyz"
    orden_vista = []
    real = subprocess.run

    def espiar(orden, *a, **kw):
        orden_vista.append((list(orden), kw.get("input")))
        return real(orden, *a, **kw)
    monkeypatch.setattr(subprocess, "run", espiar)
    der.hash_apr1(claro)
    assert orden_vista and all(claro not in " ".join(map(str, o)) for o, _ in orden_vista)
    assert any(entrada == claro for _, entrada in orden_vista)


def test_entregar_deja_un_fichero_0600_y_lo_destruye_al_salir(toy, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_ENTREGA", str(toy))
    vistos = {}

    def confirmar(_):
        ruta = next(p for p in toy.iterdir() if p.name.startswith("boveda-"))
        vistos["modo"] = stat.S_IMODE(ruta.stat().st_mode)
        vistos["ruta"] = ruta
        vistos["contenido"] = ruta.read_text()
        return ""
    claro = "ClaveDeEntrega4567abc"
    with der.entregar(claro, confirmar=confirmar):
        pass
    assert vistos["modo"] == 0o600
    assert vistos["contenido"] == claro + "\n"
    assert not vistos["ruta"].exists()
    assert claro not in capsys.readouterr().out      # la ruta sí se imprime; el valor, no


def test_entregar_cancelado_no_deja_seguir_y_destruye(toy, monkeypatch):
    monkeypatch.setenv("BOVEDA_ENTREGA", str(toy))

    def cancelar(_):
        raise EOFError
    with pytest.raises(der.ErrorDerivada):
        with der.entregar("ClaveCancelada123456", confirmar=cancelar):
            raise AssertionError("no debe entrar en el bloque si no se confirma")
    assert not [p for p in toy.iterdir() if p.name.startswith("boveda-")]


def test_entregar_sin_carpeta_falla_cerrado(toy, monkeypatch):
    monkeypatch.setenv("BOVEDA_ENTREGA", str(toy / "no-existe"))
    with pytest.raises(der.ErrorDerivada):
        with der.entregar("x" * 20, confirmar=lambda _: ""):
            pass


# ── derivada: la rotación ───────────────────────────────────────────────────

def test_derivada_cancelada_no_cambia_el_vault_ni_los_destinos(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch)
    antes = (toy3 / "vault/sops/services.sops.env").read_bytes()
    monkeypatch.setattr("builtins.input", lambda _: (_ for _ in ()).throw(EOFError()))
    assert rot.rotar("admin_auth", True) == 1
    assert (toy3 / "vault/sops/services.sops.env").read_bytes() == antes
    assert not [a for a in entorno.argvs if a[1:5] == ["-I", "-B", "-m", "boveda.motor.escritores"]]
    assert "no se ha cambiado nada" in capsys.readouterr().out


def test_derivada_aplicada_escribe_el_hash_y_prueba_con_la_contrasena(toy3, entorno, monkeypatch, capsys):
    pruebas = []
    _sin_vivo(monkeypatch, funcional=True)
    monkeypatch.setattr(rot, "prueba_funcional",
                        lambda ent, valor, etiqueta="": pruebas.append(valor) or True)
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert rot.rotar("admin_auth", True) == 0
    nueva = claro_del_vault(toy3)["ADMIN_AUTH"]
    assert nueva.startswith("admin:$apr1$") and nueva != ADMIN_VIEJO
    # El destino recibe la línea usuario:hash entera, con su clave en argv (el nombre, no el valor).
    escritos = [(r, v) for r, v in entorno.escritos]
    assert escritos == [("/opt/web/routers.yml", nueva)]
    assert _argvs_con(entorno, "--clave")
    # La prueba funcional recibe la CONTRASEÑA, no el hash: es lo que la persona usa.
    assert len(pruebas) == 1 and pruebas[0] != nueva and ":" not in pruebas[0]
    salida = capsys.readouterr().out
    assert pruebas[0] not in salida and nueva not in salida


def test_derivada_que_no_abre_la_prueba_revierte_al_hash_anterior(toy3, entorno, monkeypatch):
    _sin_vivo(monkeypatch)
    monkeypatch.setattr(rot, "prueba_funcional", lambda ent, valor, etiqueta="": False)
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert rot.rotar("admin_auth", True) == 1
    assert claro_del_vault(toy3)["ADMIN_AUTH"] == ADMIN_VIEJO
    # El destino vuelve a escribirse con la línea anterior
    assert entorno.escritos[-1] == ("/opt/web/routers.yml", ADMIN_VIEJO)


def test_derivada_sin_herramienta_da_pasos_y_pista_sin_generar_nada(toy, entorno, monkeypatch, capsys):
    (toy / "ops/vault-mapa.yaml").write_text(MAPA_3DII.replace("    herramienta: apr1\n    usuario: admin\n", ""))
    assert rot.rotar("admin_auth", True) == 2
    salida = capsys.readouterr().out
    assert "herramienta:" in salida and "usuario:" in salida
    assert not entorno.escritos


def test_derivada_con_herramienta_y_destino_env_no_pasa_el_registro():
    mapa = {"esquema": 1, "services": {"x_auth": {
        "rotacion": "derivada", "herramienta": "bcrypt", "usuario": "admin",
        "destinos": [{"ct": 201, "var": "X", "fichero": "/opt/app/.env", "servicio": "app"}]}},
        "despliegues": {"app": {"ct": 201, "env": "/opt/app/.env"}}}
    assert any("solo va a yaml_lista o fichero" in p for p in registro.validar(mapa))


@pytest.mark.parametrize("extra,mensaje", [
    ({"rotacion": "interna", "herramienta": "bcrypt", "usuario": "a"}, "solo van en una `derivada`"),
    ({"rotacion": "derivada", "herramienta": "md5", "usuario": "a"}, "`herramienta` tiene que ser"),
    ({"rotacion": "derivada", "herramienta": "bcrypt", "usuario": "a:b"}, "`usuario` es obligatorio"),
    ({"rotacion": "derivada", "herramienta": "bcrypt"}, "`usuario` es obligatorio"),
])
def test_el_registro_rechaza_herramientas_y_usuarios_malos(extra, mensaje):
    mapa = {"esquema": 1, "services": {"x": dict(extra, destinos=[])}}
    assert any(mensaje in p for p in registro.validar(mapa)), registro.validar(mapa)


def test_derivada_sin_herramienta_sigue_siendo_valida_para_el_mapa_actual():
    mapa = {"esquema": 1, "services": {"x": {"rotacion": "derivada", "destinos": []}}}
    assert registro.validar(mapa) == []


# ── boveda_cli: destinos de cualquier formato ───────────────────────────────

def _escritor_falso(monkeypatch, fallar_en=()):
    anotados = []

    def escribir(ct, formato, ruta, valor, clave=None, dentro=None, seccion=None, conector=None):
        anotados.append((str(ct), formato, ruta, clave, valor))
        return str(ct) not in fallar_en
    monkeypatch.setattr(escritores, "escribir", escribir)
    return anotados


def test_rotar_con_formatos_usa_el_escritor_de_cada_uno(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch)
    anotados = _escritor_falso(monkeypatch)
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: True)
    assert boveda_cli.rotar("formato_interna", True, "prueba") == 0
    nuevo = claro_del_vault(toy3)["FORMATO_INTERNA"]
    por_formato = {f: (c, r, k, v) for c, f, r, k, v in anotados}
    assert por_formato["yaml_lista"] == ("203", "/opt/web/routers.yml", "token", nuevo)
    assert por_formato["fichero"] == ("204", "/etc/app/token.txt", None, nuevo)
    assert ("202", "yaml_lista") not in por_formato
    assert nuevo not in capsys.readouterr().out


def test_un_destino_de_formato_que_falla_deja_la_operacion_abierta(toy3, entorno, monkeypatch):
    _sin_vivo(monkeypatch)
    _escritor_falso(monkeypatch, fallar_en=("203",))
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: True)
    assert boveda_cli.rotar("formato_interna", True, "prueba") == 1
    abiertas = diario.abiertas()
    assert len(abiertas) == 1 and "reanudar" not in str(abiertas)


def test_destino_manual_no_se_rota_por_la_boveda(toy3):
    texto = (toy3 / "ops/vault-mapa.yaml").read_text().replace(
        "      - {ct: 204, formato: fichero, fichero: /etc/app/token.txt}",
        "      - {ct: 204, formato: fichero, fichero: /etc/app/token.txt, escritura: manual}")
    (toy3 / "ops/vault-mapa.yaml").write_text(texto)
    with pytest.raises(boveda_cli.NoRotable, match="escritura: manual"):
        boveda_cli.planificar("formato_interna", "x")


# ── copias en bases de datos ────────────────────────────────────────────────

def test_una_copia_en_base_bloquea_el_cierre_hasta_marcarla(toy3, entorno, monkeypatch, capsys):
    _sin_vivo(monkeypatch)
    _escritor_falso(monkeypatch)
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: True)
    monkeypatch.setattr(boveda_cli, "funciona_tras_arrancar", lambda *a, **k: True)
    assert boveda_cli.rotar("otro", True, "prueba") == 3          # rotado, falta la copia
    abiertas = diario.abiertas()
    assert len(abiertas) == 1
    op, o = next(iter(abiertas.items()))
    assert o["hechos"]["bd:copia_de_juguete"] == "pendiente" and o["hechos"]["verificado"] == "ok"
    assert "copia_de_juguete" in capsys.readouterr().out
    # Una huella que no es la del valor nuevo no marca nada
    assert boveda_cli.marcar_bd(op, "copia_de_juguete", "0000000000") == 1
    assert diario.abiertas()[op]["hechos"]["bd:copia_de_juguete"] == "pendiente"
    # La huella correcta es la que quedó en el diario al escribir el vault
    huella = next(e["huella"] for e in diario.leer() if e.get("destino") == "vault")
    assert boveda_cli.marcar_bd(op, "copia_de_juguete", huella) == 0
    assert diario.abiertas() == {}
    assert "rotado:" in (toy3 / "ops/vault-mapa.yaml").read_text()


def test_marcar_una_copia_sin_rotacion_verificada_no_cierra(toy3, monkeypatch):
    op = diario.abrir("rotar", "otro", ["bd:copia_de_juguete"], "prueba")
    diario.paso(op, "bd:copia_de_juguete", "pendiente")
    assert boveda_cli.marcar_bd(op, "copia_de_juguete", sin_huella="rotación sin verificar todavía") == 1
    assert op in diario.abiertas()


# ── decisión 6 (2026-11-16): marcar-bd exige --huella, o --sin-huella con un motivo ─────────

def _copia_pendiente(toy3, monkeypatch, capsys):
    """Una rotación que se queda rotada con la copia en base pendiente. -> (op, huella del valor nuevo)."""
    _sin_vivo(monkeypatch)
    _escritor_falso(monkeypatch)
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: True)
    monkeypatch.setattr(boveda_cli, "funciona_tras_arrancar", lambda *a, **k: True)
    assert boveda_cli.rotar("otro", True, "prueba") == 3
    op = next(iter(diario.abiertas()))
    huella = next(e["huella"] for e in diario.leer() if e.get("destino") == "vault")
    capsys.readouterr()
    return op, huella


def test_marcar_sin_huella_ni_motivo_es_error_de_uso(toy3, monkeypatch, capsys):
    op, _ = _copia_pendiente(toy3, monkeypatch, capsys)
    assert boveda_cli.marcar_bd(op, "copia_de_juguete") == 2
    assert diario.abiertas()[op]["hechos"]["bd:copia_de_juguete"] == "pendiente"


def test_marcar_con_huella_y_con_motivo_a_la_vez_es_error_de_uso(toy3, monkeypatch, capsys):
    op, huella = _copia_pendiente(toy3, monkeypatch, capsys)
    assert boveda_cli.marcar_bd(op, "copia_de_juguete", huella, "motivo que sobra aquí") == 2
    assert diario.abiertas()[op]["hechos"]["bd:copia_de_juguete"] == "pendiente"


@pytest.mark.parametrize("motivo", ["corto", "   ", "dos\nlíneas en el motivo", "x" * 201])
def test_motivo_de_sin_huella_fuera_de_rango_no_marca(toy3, monkeypatch, capsys, motivo):
    op, _ = _copia_pendiente(toy3, monkeypatch, capsys)
    assert boveda_cli.marcar_bd(op, "copia_de_juguete", None, motivo) == 2
    assert diario.abiertas()[op]["hechos"]["bd:copia_de_juguete"] == "pendiente"


def test_sin_huella_con_motivo_marca_queda_en_el_diario_y_en_la_auditoria(toy3, monkeypatch, capsys, tmp_path):
    aud = tmp_path / "auditoria.jsonl"
    monkeypatch.setenv("BOVEDA_AUDITORIA", str(aud))
    op, _ = _copia_pendiente(toy3, monkeypatch, capsys)
    motivo = "la copia la cambió el DBA a mano el 16-11"
    assert boveda_cli.marcar_bd(op, "copia_de_juguete", None, motivo, por="ana@cli") == 0
    assert diario.abiertas() == {}
    paso = [e for e in diario.leer() if e.get("evento") == "paso" and e.get("destino") == "bd:copia_de_juguete"][-1]
    assert paso["estado"] == "hecho" and paso["motivo"] == motivo and "huella" not in paso
    import json
    lineas = [json.loads(l) for l in aud.read_text().splitlines()]
    anot = next(x for x in lineas if x["accion"] == "marcar-bd-sin-huella")
    assert anot["quien"] == "ana@cli" and anot["motivo"] == motivo
    assert anot["operacion"] == op and anot["copia"] == "copia_de_juguete"
    assert "Sin huella" in capsys.readouterr().out


def test_con_huella_no_hay_motivo_en_el_diario_ni_auditoria(toy3, monkeypatch, capsys, tmp_path):
    aud = tmp_path / "auditoria.jsonl"
    monkeypatch.setenv("BOVEDA_AUDITORIA", str(aud))
    op, huella = _copia_pendiente(toy3, monkeypatch, capsys)
    assert boveda_cli.marcar_bd(op, "copia_de_juguete", huella) == 0
    paso = [e for e in diario.leer() if e.get("evento") == "paso" and e.get("destino") == "bd:copia_de_juguete"][-1]
    assert paso.get("huella") == huella and "motivo" not in paso
    assert not aud.exists()


@pytest.mark.parametrize("argv,rc", [
    (["boveda", "marcar-bd", "a" * 12, "copia_de_juguete"], 2),                       # ni lo uno ni lo otro
    (["boveda", "marcar-bd", "a" * 12, "copia_de_juguete", "--huella"], 2),           # --huella sin valor
    (["boveda", "marcar-bd", "a" * 12, "copia_de_juguete", "--huella", "--otro"], 2),         # --huella sin valor
])
def test_cli_marcar_bd_valida_los_argumentos(toy3, monkeypatch, capsys, argv, rc):
    monkeypatch.setattr("sys.argv", argv)
    assert boveda_cli.main() == rc


def test_estado_enseña_la_copia_pendiente(toy3, capsys):
    op = diario.abrir("rotar", "otro", ["bd:copia_de_juguete"], "prueba")
    diario.paso(op, "bd:copia_de_juguete", "pendiente")
    assert boveda_cli.estado() == 1
    assert "copia en base pendiente: copia_de_juguete" in capsys.readouterr().out


def test_el_registro_exige_que_la_copia_apunte_a_un_secreto_real():
    mapa = {"esquema": 1, "services": {"x": {"rotacion": "interna", "destinos": []}},
            "en_base_de_datos": {"c": {"base": "b", "secreto": "no_existe"}}}
    assert any("`secreto` tiene que ser" in p for p in registro.validar(mapa))


# ── no_rotar enseña su procedimiento ────────────────────────────────────────

def test_no_rotar_con_procedimiento_lo_muestra(toy3, monkeypatch, capsys):
    texto = (toy3 / "ops/vault-mapa.yaml").read_text().replace(
        "    rotacion: derivada\n    herramienta: apr1\n    usuario: admin\n",
        "    rotacion: no_rotar\n    procedimiento: |\n      Primero parar el contenedor.\n      Luego borrar la fila.\n")
    (toy3 / "ops/vault-mapa.yaml").write_text(texto)
    assert rot.rotar("admin_auth", True) == 2
    salida = capsys.readouterr().out
    assert "Procedimiento:" in salida and "Primero parar el contenedor." in salida
    assert "Sin procedimiento declarado" not in salida


def test_no_rotar_sin_procedimiento_lo_dice(toy3, capsys):
    texto = (toy3 / "ops/vault-mapa.yaml").read_text().replace("    rotacion: derivada\n    herramienta: apr1\n    usuario: admin\n",
                                                             "    rotacion: no_rotar\n")
    (toy3 / "ops/vault-mapa.yaml").write_text(texto)
    assert rot.rotar("admin_auth", True) == 2
    assert "Sin procedimiento declarado" in capsys.readouterr().out


def test_un_hash_que_no_comprueba_no_se_escribe(monkeypatch):
    monkeypatch.setattr(der, "hash_de", lambda herramienta, claro: "$2y$12$" + "b" * 53)
    with pytest.raises(der.ErrorDerivada, match="no comprueba"):
        der.linea_htpasswd("bcrypt", "admin", "ClaveDeJuguete123456")
