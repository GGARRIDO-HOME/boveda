"""Entrega de UN destino con formato (paso 5c): `boveda.motor.entrega`.

Con un vault de juguete CIFRADO de verdad (age + sops) y el conector local: el «CT» es una carpeta.
Ninguna prueba toca un guest ni la red. Los valores son de juguete y no salen por pantalla.
"""
import re
import getpass
import os
import pathlib
import shutil
import subprocess
import textwrap

import pytest
import yaml

from boveda.motor import entrega as E
from boveda.motor import registro as R
from boveda.conectores import operaciones as _op
from boveda.conectores.local import Local

pytestmark = pytest.mark.skipif(not (shutil.which("age") and shutil.which("sops") and shutil.which("age-keygen")),
                                reason="faltan age/sops")

VALOR_NUEVO = 'nuevo "valor" con $comillas = y espacios'
VALOR_PEM = "-----BEGIN PRIVATE KEY-----\nMIIBVQIBADANBgkqhkiG9w0BAQEFAASC\n-----END PRIVATE KEY-----"


def _sops(args, env, cwd):
    return subprocess.run(["sops", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=60)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """Repo de datos con un vault cifrado para una identidad de juguete. Devuelve (raiz, rutas)."""
    raiz = tmp_path / "datos"
    (raiz / "ops").mkdir(parents=True)
    (raiz / "vault/sops").mkdir(parents=True)
    clave = tmp_path / "age.txt"
    subprocess.run(["age-keygen", "-o", str(clave)], check=True, capture_output=True)
    publica = next(l.split(":", 1)[1].strip() for l in clave.read_text().splitlines() if l.startswith("# public key:"))
    (raiz / ".sops.yaml").write_text(f"creation_rules:\n  - path_regex: vault/sops/.*\n    age: {publica}\n")
    env = {**os.environ, "HOME": str(tmp_path)}
    env.pop("SOPS_AGE_KEY", None)
    servicios = raiz / "vault/sops/services.sops.env"
    servicios.write_text("PHP_DB=" + VALOR_NUEVO + "\n")
    infra = raiz / "vault/sops/infrastructure.sops.yaml"
    infra.write_text(yaml.safe_dump({"cert_key": VALOR_PEM + "\n"}))
    for f in (servicios, infra):
        r = _sops(["-e", "-i", str(f)], env, raiz)
        assert r.returncode == 0, r.stderr
    # La identidad llega como en producción: solo por SOPS_AGE_KEY en el hijo.
    monkeypatch.setenv("BOVEDA_DATOS", str(raiz))
    monkeypatch.setenv("SOPS_AGE_KEY", clave.read_text().strip().splitlines()[-1])
    return raiz, tmp_path


def _mapa(raiz, texto):
    (raiz / "ops/vault-mapa.yaml").write_text(textwrap.dedent(texto))


def _php(tmp):
    p = tmp / "config.php"
    p.write_text("<?php\n$cfg = [\n    'db_pass' => 'antigua',\n    'nombre' => 'x',\n];\n")
    return p


def test_entrega_php_escribe_y_relee_sin_enseñar_el_valor(vault, capsys):
    raiz, tmp = vault
    php = _php(tmp)
    _mapa(raiz, f"""\
        services:
          php_db:
            rotacion: interna
            destinos:
            - ct: 202
              servicio: notas
              formato: php
              fichero: {php}
              clave: db_pass
        """)
    e = E.entregar("php_db", 0, aplicar=True, conector=Local())
    assert e.ok, e.lineas
    assert f"'db_pass' => '{VALOR_NUEVO}'," in php.read_text()        # escrito y releído por su escritor
    assert "'nombre' => 'x'," in php.read_text()                       # el resto del fichero, intacto
    assert VALOR_NUEVO not in "\n".join(e.lineas)
    assert "huella" in e.lineas[0]


def test_sin_aplicar_no_lee_ni_escribe_nada(vault):
    raiz, tmp = vault
    php = _php(tmp)
    antes = php.read_text()
    _mapa(raiz, f"""\
        services:
          php_db:
            rotacion: interna
            destinos:
            - {{ct: 202, servicio: notas, formato: php, fichero: {php}, clave: db_pass}}
        """)
    e = E.entregar("php_db", 0, aplicar=False, conector=Local())
    assert e.ok and "Sin --aplicar no se escribe nada." in e.lineas
    assert php.read_text() == antes


def test_pem_con_modo_y_dueno_se_aplican_y_se_releen(vault):
    raiz, tmp = vault
    pem = tmp / "clave.pem"
    pem.write_text("viejo\n")
    pem.chmod(0o644)
    usuario = getpass.getuser()
    _mapa(raiz, f"""\
        infrastructure:
          cert_key:
            rotacion: no_rotar
            destinos:
            - {{ct: 202, formato: pem, fichero: {pem}, modo: '0400', dueno: {usuario}}}
        """)
    e = E.entregar("cert_key", 0, aplicar=True, conector=Local())
    assert e.ok, e.lineas
    assert os.stat(pem).st_mode & 0o777 == 0o400
    assert "BEGIN PRIVATE KEY" in pem.read_text()


def test_modo_que_no_queda_se_dice_como_fallo(vault, monkeypatch):
    raiz, tmp = vault
    pem = tmp / "clave.pem"
    pem.write_text("viejo\n")
    _mapa(raiz, f"""\
        infrastructure:
          cert_key:
            rotacion: no_rotar
            destinos:
            - {{ct: 202, formato: pem, fichero: {pem}, modo: '0400'}}
        """)
    # Un guest que no deja fijar el modo: lo que confirma tras escribir no es lo pedido, y el fallo se dice.
    class SinModo(Local):
        def _correr(self, lugar, opn, args, entrada, tope):
            salida = super()._correr(lugar, opn, args, entrada, tope)
            return re.sub(rb" [0-7]{3} ", b" 644 ", salida) if opn == "escribir" else salida
    e = E.entregar("cert_key", 0, aplicar=True, conector=SinModo())
    assert not e.ok and "modo 644 tras escribir; se esperaba 0400" in e.lineas[0]


def test_destino_de_escritura_manual_no_se_escribe(vault):
    raiz, tmp = vault
    php = _php(tmp)
    antes = php.read_text()
    _mapa(raiz, f"""\
        services:
          php_db:
            rotacion: manual
            destinos:
            - {{ct: 202, formato: php, fichero: {php}, clave: db_pass, escritura: manual-web}}
        """)
    with pytest.raises(E.Negado, match="manual"):
        E.entregar("php_db", 0, aplicar=True, conector=Local())
    assert php.read_text() == antes


def test_un_destino_con_formato_sin_clave_o_con_formato_env_se_niega(vault):
    raiz, tmp = vault
    php = _php(tmp)
    _mapa(raiz, f"""\
        services:
          php_db:
            rotacion: interna
            destinos:
            - {{ct: 202, formato: php, fichero: {php}}}
            - {{ct: 202, servicio: notas, var: PHP_DB}}
        """)
    with pytest.raises(E.Negado, match="necesita clave"):
        E.entregar("php_db", 0, aplicar=False, conector=Local())
    with pytest.raises(E.Negado, match="desplegador"):
        E.entregar("php_db", 1, aplicar=False, conector=Local())


def test_un_destino_que_no_existe_o_una_entrada_hostil_no_toca_nada(vault):
    raiz, tmp = vault
    php = _php(tmp)
    antes = php.read_text()
    _mapa(raiz, f"""\
        services:
          php_db:
            rotacion: interna
            destinos:
            - {{ct: 202, formato: php, fichero: "{php}; rm -rf /", clave: db_pass}}
        """)
    with pytest.raises((E.Negado, R.ErrorRegistro)):      # el registro ya rechaza la ruta con «;»
        E.entregar("php_db", 0, aplicar=True, conector=Local())
    assert php.read_text() == antes


def test_indice_y_secreto_que_no_existen_se_dicen(vault):
    raiz, tmp = vault
    php = _php(tmp)
    _mapa(raiz, f"""\
        services:
          php_db:
            rotacion: interna
            destinos:
            - {{ct: 202, formato: php, fichero: {php}, clave: db_pass}}
        """)
    with pytest.raises(E.Negado, match="no tiene el destino"):
        E.entregar("php_db", 9, aplicar=True, conector=Local())
    with pytest.raises(E.Negado, match="no está en el registro"):
        E.entregar("no_existe", 0, aplicar=True, conector=Local())


def test_el_valor_no_sale_si_el_guest_lo_repite_en_un_error(vault):
    raiz, tmp = vault
    php = _php(tmp)
    _mapa(raiz, f"""\
        services:
          php_db:
            rotacion: interna
            destinos:
            - {{ct: 202, formato: php, fichero: {php}, clave: db_pass}}
        """)

    class Eco(Local):
        def _correr(self, lugar, opn, args, entrada, tope):
            raise _op.FalloComando("fallo, y el guion decía: " + VALOR_NUEVO)

    e = E.entregar("php_db", 0, aplicar=True, conector=Eco())
    assert not e.ok and VALOR_NUEVO not in "\n".join(e.lineas) and "••••" in "\n".join(e.lineas)


def test_el_cli_codigos_y_mensajes(vault, capsys):
    raiz, tmp = vault
    php = _php(tmp)
    _mapa(raiz, f"""\
        services:
          php_db:
            rotacion: interna
            destinos:
            - {{ct: 202, formato: php, fichero: {php}, clave: db_pass}}
        """)
    assert E.main(["php_db"]) == 2                          # faltan argumentos
    assert E.main(["PHP DB", "0"]) == 2                     # un nombre que no es de la bóveda
    capsys.readouterr()
    assert E.main(["php_db", "0"]) == 0                     # sin --aplicar: ensayo, no escribe
    assert "ensayo" in capsys.readouterr().out
    assert E.main(["no_existe", "0", "--aplicar"]) == 1


def test_un_registro_que_no_cumple_el_esquema_no_se_entrega(vault):
    raiz, tmp = vault
    php = _php(tmp)
    _mapa(raiz, f"""\
        services:
          php_db:
            rotacion: interna
            destinos:
            - {{ct: 202, formato: yaml, fichero: {php}, clave: db_pass, dueno: root}}
        """)
    with pytest.raises(R.ErrorRegistro):
        E.entregar("php_db", 0, aplicar=True, conector=Local())


def test_dueno_solo_en_fichero_entero_en_el_registro():
    base = {"rotacion": "interna", "destinos": [{"ct": 202, "formato": "php", "fichero": "/x/y.php",
                                                 "clave": "db_pass", "dueno": "app"}]}
    probs = R.validar({"esquema": 1, "services": {"php_db": base}})
    assert any("dueno" in p and "fichero entero" in p for p in probs)
    base["destinos"][0] = {"ct": 202, "formato": "fichero", "fichero": "/x/y.env", "dueno": "app", "modo": "0400"}
    assert not [p for p in R.validar({"esquema": 1, "services": {"x": {"rotacion": "interna", "destinos": [
        base["destinos"][0]]}}}) if "dueno" in p]
    base["destinos"][0]["dueno"] = "Root Malo"
    assert any("dueno" in p for p in R.validar({"esquema": 1, "services": {"x": {"rotacion": "interna",
                                                                                 "destinos": [base["destinos"][0]]}}}))
