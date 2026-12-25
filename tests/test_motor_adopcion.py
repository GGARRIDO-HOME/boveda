"""Adopción y búsqueda de copias (paso 3b).

La paridad con `ops/vault-capturar.py` y `ops/buscar-copias.py` de las herramientas de antes la
mide el arnés (`ops/paridad/paridad.py`) en seco sobre el registro real; aquí se
prueba cada camino con datos de juguete y un ssh falso que responde según el
guest. Ningún test toca la red ni el repo de datos real, y ningún valor sale por pantalla:
los valores de juguete son cadenas que no se parecen a nada real.
"""
import hashlib
import json
import subprocess
import textwrap

import pytest
import yaml

from boveda.motor import adopcion as A
from boveda.motor import copias as C
from boveda.motor import datos as D

VALOR = "tok-de-juguete-no-real-0123456789"
PRIVADO = "copia-de-juguete-en-otro-sitio-9876543210"
ESPERADA = hashlib.sha256(VALOR.encode()).hexdigest()[:10]

MAPA = textwrap.dedent(f"""\
    services:
      scraper_token:
        captura: ["917", "env_key", "/opt/app/.env", "SCRAPER_TOKEN", "services"]
        rotacion: interna
        origen: {{ct: 917, fichero_real: /opt/app/.env, clave: SCRAPER_TOKEN, huella: {ESPERADA}}}
        destinos: [{{ct: 917, fichero: /opt/app/.env, var: SCRAPER_TOKEN}}]
      sin_huella:
        captura: ["918", "env_key", "/opt/otra/.env", "OTRA", "services"]
        rotacion: interna
        destinos: [{{ct: 918, fichero: /opt/otra/.env, var: OTRA}}]
      corto:
        rotacion: interna
        destinos: [{{ct: 917, fichero: /opt/app/.env, var: CORTO}}]
    infrastructure:
      cert_key:
        captura: ["111", "fichero", "/etc/ssl/k.pem", "infrastructure"]
        rotacion: no_rotar
        origen: {{ct: 111, clave: "-"}}
    despliegues:
      app: {{ct: 917, env: /opt/app/.env}}
    """)

TOPOLOGIA = textwrap.dedent("""\
    topologia:
      nodo_por_defecto: nodo1
      nodos: {111: nodo2}
      vms: [111, 130]
      hosts: [copias]
    """)


@pytest.fixture
def juguete(tmp_path, monkeypatch):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops/vault-mapa.yaml").write_text(MAPA)
    (tmp_path / "boveda.yaml").write_text(TOPOLOGIA)
    (tmp_path / "vault/sops").mkdir(parents=True)
    (tmp_path / "vault/sops/services.sops.env").write_text("# juguete\n")
    (tmp_path / "vault/sops/infrastructure.sops.yaml").write_text("{}\n")
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    return tmp_path


class Ssh:
    """Un ssh falso: anota (nodo, orden, entrada) y responde por guest o por orden."""

    def __init__(self, respuestas=None):
        self.llamadas = []
        self.respuestas = respuestas or {}

    def __call__(self, nodo, orden, entrada, tiempo):
        self.llamadas.append((nodo, orden, entrada))
        for clave, r in self.respuestas.items():
            if clave in orden:
                if isinstance(r, Exception):
                    raise r
                return subprocess.CompletedProcess([], 0, r, "")
        return subprocess.CompletedProcess([], 0, "NOENCONTRADO\n", "")


def _con_ssh(monkeypatch, ssh):
    monkeypatch.setattr(A, "_ssh", ssh)
    return ssh


# ── adopción ─────────────────────────────────────────────────────────────────

def test_informe_captura_la_huella_declarada_y_no_escribe(juguete, monkeypatch, capsys):
    ssh = _con_ssh(monkeypatch, Ssh({"pct exec 917": VALOR + "\n"}))
    monkeypatch.setattr(A, "fusionar_y_cifrar", lambda *a: pytest.fail("el informe no escribe"))
    A.main(["--ct", "917", "--secreto", "scraper_token"])
    salida = capsys.readouterr().out
    assert "OK      " in salida and "capturados: 1 · fallos: 0" in salida
    assert "Informe únicamente" in salida
    assert VALOR not in salida, "ningún valor sale por pantalla"
    assert [(n, o) for n, o, _ in ssh.llamadas] == [("nodo1", "pct exec 917 -- sh -s")]


def test_ct_que_no_responde_no_da_ok(juguete, monkeypatch, capsys):
    _con_ssh(monkeypatch, Ssh({"pct exec 917": subprocess.TimeoutExpired("ssh", 90)}))
    A.main(["--ct", "917", "--secreto", "scraper_token"])
    salida = capsys.readouterr().out
    assert "OK      " not in salida, "un CT que no responde no puede dar OK"
    assert "capturados: 0 · fallos: 1" in salida


def test_un_guest_que_no_responde_con_huella_declarada_es_fallo(juguete, monkeypatch, capsys):
    _con_ssh(monkeypatch, Ssh({"pct exec 917": "NOENCONTRADO\n"}))
    A.main(["--ct", "917", "--secreto", "scraper_token"])
    salida = capsys.readouterr().out
    assert "FALLO" in salida and "NOENCONTRADO" in salida
    assert "fallos: 1" in salida


def test_sin_huella_un_timeout_no_se_da_por_capturado(juguete, monkeypatch, capsys):
    _con_ssh(monkeypatch, Ssh({"pct exec 918": subprocess.TimeoutExpired("ssh", 90)}))
    A.main(["--ct", "918", "--secreto", "sin_huella"])
    assert "capturados: 0" in capsys.readouterr().out


def test_el_vm_va_por_qm_guest_exec_y_el_ct_por_pct(juguete, monkeypatch):
    ssh = _con_ssh(monkeypatch, Ssh({"sh -s": "contenido\n"}))
    A.ejecutar_script("111", "cat x")
    A.ejecutar_script("917", "cat x")
    assert ssh.llamadas[0][:2] == ("nodo2", "qm guest exec 111 --pass-stdin 1 -- sh -s")
    assert ssh.llamadas[1][:2] == ("nodo1", "pct exec 917 -- sh -s")
    assert ssh.llamadas[0][2] == "cat x", "el guion va por stdin, no en la orden"


def test_la_salida_json_de_una_vm_se_desenvuelve_solo_en_las_vm(juguete, monkeypatch):
    respuesta = json.dumps({"exitcode": 0, "out-data": "dentro\n"})
    _con_ssh(monkeypatch, Ssh({"qm guest exec": respuesta}))
    assert A.ejecutar_script("111", "x") == "dentro\n"
    _con_ssh(monkeypatch, Ssh({"pct exec": respuesta}))
    assert A.ejecutar_script("917", "x") == respuesta


def test_timeout_de_ssh_es_un_error_y_no_un_valor(juguete, monkeypatch):
    # Antes devolvía el texto «TIMEOUT» como si fuera el valor del secreto.
    _con_ssh(monkeypatch, Ssh({"pct exec 917": subprocess.TimeoutExpired("ssh", 90)}))
    with pytest.raises(A.ErrorRemoto):
        A.ejecutar_script("917", "x")


def test_sin_vault_sale_con_el_mensaje_de_siempre(juguete, monkeypatch):
    import shutil
    shutil.rmtree(juguete / "vault")
    with pytest.raises(SystemExit) as e:
        A.main([])
    assert str(e.value).startswith("No existe ") and "¿Clon incompleto?" in str(e.value)


def test_guest_sin_nodo_declarado_falla_en_vez_de_suponer_nodo1(juguete, monkeypatch):
    (juguete / "boveda.yaml").write_text("topologia:\n  nodos: {}\n")
    with pytest.raises(D.ErrorDatos):
        A._orden("917")


def test_validar_y_serializar_no_dejan_multilinea_en_services():
    assert A._validar({"A": "uno", "PEM": "a\nb"}, "services") == ["PEM"]
    assert A._validar({"A": "uno\n"}, "services") == [], "el salto final no cuenta"
    assert A._validar({"PEM": "a\nb"}, "infrastructure") == []
    texto = A._serializar({"clave": "a", "CLAVE": "b"}, "services")
    assert texto.count("CLAVE=") == 1, "una clave, una línea"
    vuelta = yaml.safe_load(A._serializar({"pem": "a\nb"}, "infrastructure"))
    assert vuelta == {"pem": "a\nb"}


def test_fusionar_sin_cifrado_real_no_da_por_bueno_el_fichero(juguete, monkeypatch):
    destino = juguete / "vault/sops/services.sops.env"
    antes = destino.read_bytes() if destino.exists() else None

    def sops_falso(orden, input=None, **kw):
        if orden[:2] == ["sops", "encrypt"]:
            return subprocess.CompletedProcess(orden, 0, input, b"")   # dice que sí, pero no cifra
        return subprocess.CompletedProcess(orden, 0, "", "")

    monkeypatch.setattr(subprocess, "run", sops_falso)
    assert A.fusionar_y_cifrar(destino, {"NUEVO": VALOR}, "services") is False
    assert (destino.read_bytes() if destino.exists() else None) == antes


def test_escribir_con_fallos_pendientes_no_toca_sops(juguete, monkeypatch, capsys):
    _con_ssh(monkeypatch, Ssh({"pct exec 917": "NOENCONTRADO\n"}))
    monkeypatch.setattr(A, "fusionar_y_cifrar", lambda *a: pytest.fail("no se escribe con fallos"))
    A.main(["--escribir", "--ct", "917"])
    assert "No se escribe nada con fallos pendientes." in capsys.readouterr().out


# ── búsqueda de copias ───────────────────────────────────────────────────────

def _vault_de_juguete(monkeypatch, valores):
    monkeypatch.setattr(C, "vault", lambda: dict(valores))


def test_nodos_salen_de_la_topologia_en_el_orden_de_siempre(juguete):
    assert C.nodos() == ["nodo1", "nodo2", "copias"]


def test_cosechar_ct_que_no_responde_deja_el_veredicto_incompleto(juguete):
    def correr(nodo, orden, entrada, tiempo):
        if orden == "sh -s":
            cts = {"nodo1": "917 918", "nodo2": "", "copias": ""}[nodo]
            return subprocess.CompletedProcess([], 0, f"##CTS {cts}\n", "")
        if "pct exec 918" in orden:
            raise subprocess.TimeoutExpired(orden, tiempo)
        return subprocess.CompletedProcess([], 0, f"#F:/opt/app/.env\n{VALOR}\n", "")
    cosecha, sin_mirar = C.cosechar(correr, tiempo_ct=5)
    assert sin_mirar == ["CT918"], sin_mirar
    assert "CT917" in [u for u, _ in cosecha]


def test_cosechar_ct_con_124_tambien_cuenta_como_no_mirado(juguete):
    def correr(nodo, orden, entrada, tiempo):
        if orden == "sh -s":
            return subprocess.CompletedProcess([], 0, "##CTS 917\n" if nodo == "nodo1" else "##CTS\n", "")
        return subprocess.CompletedProcess([], 124, "", "")
    _, sin_mirar = C.cosechar(correr, tiempo_ct=5)
    assert sin_mirar == ["CT917"]


def test_veredicto_incompleto_sale_2_y_no_imprime_valores(juguete, monkeypatch, capsys):
    _vault_de_juguete(monkeypatch, {"SCRAPER_TOKEN": VALOR})
    def correr(nodo, orden, entrada, tiempo):
        if orden == "sh -s":
            return subprocess.CompletedProcess([], 0, "##CTS 917\n" if nodo == "nodo1" else "##CTS\n", "")
        raise subprocess.TimeoutExpired(orden, tiempo)
    monkeypatch.setattr(C, "_ssh", correr)
    assert C.main(["--secreto", "SCRAPER_TOKEN", "--ct", "917"]) == 2
    salida = capsys.readouterr().out
    assert "INCOMPLETO" in salida and VALOR not in salida


def test_copia_fuera_del_registro_sale_1_y_no_imprime_el_valor(juguete, monkeypatch, capsys):
    _vault_de_juguete(monkeypatch, {"SCRAPER_TOKEN": VALOR})
    def correr(nodo, orden, entrada, tiempo):
        if orden == "sh -s":
            texto = f"#F:/root/.pgpass\n{VALOR}\n" if nodo == "copias" else "##CTS\n"
            return subprocess.CompletedProcess([], 0, texto, "")
        return subprocess.CompletedProcess([], 0, "", "")
    monkeypatch.setattr(C, "_ssh", correr)
    assert C.main(["--secreto", "SCRAPER_TOKEN"]) == 1
    salida = capsys.readouterr().out
    assert "NO DECLARADO" in salida and "en copias (ficheros del nodo)" in salida
    assert VALOR not in salida


def test_copia_declarada_y_nada_mas_sale_0(juguete, monkeypatch, capsys):
    _vault_de_juguete(monkeypatch, {"SCRAPER_TOKEN": VALOR})
    def correr(nodo, orden, entrada, tiempo):
        if orden == "sh -s":
            return subprocess.CompletedProcess([], 0, "##CTS 917\n" if nodo == "nodo1" else "##CTS\n", "")
        return subprocess.CompletedProcess([], 0, f"#F:/opt/app/.env\nSCRAPER_TOKEN={VALOR}\n", "")
    monkeypatch.setattr(C, "_ssh", correr)
    assert C.main(["--secreto", "SCRAPER_TOKEN", "--ct", "917"]) == 0
    assert "Ninguna copia fuera de lo declarado." in capsys.readouterr().out


def test_secreto_que_no_esta_en_el_vault_sale_1(juguete, monkeypatch, capsys):
    _vault_de_juguete(monkeypatch, {"OTRO": VALOR})
    assert C.main(["--secreto", "NO_EXISTE"]) == 1
    assert "no esta en services.sops.env" in capsys.readouterr().out


def test_los_secretos_cortos_no_entran_en_la_busqueda(juguete, monkeypatch):
    class Sops:
        @staticmethod
        def run(orden, **kw):
            return subprocess.CompletedProcess(orden, 0, f"PUERTO=8080\nOTRO={VALOR}\n", "")
    monkeypatch.setattr(C, "subprocess", Sops)
    assert set(C.vault()) == {"OTRO"}


def test_un_ct_cuyo_ssh_falla_no_cuenta_como_mirado(juguete):
    def correr(nodo, orden, entrada, tiempo):
        if orden == "sh -s":
            return subprocess.CompletedProcess([], 0, "##CTS 917\n" if nodo == "nodo1" else "##CTS\n", "")
        return subprocess.CompletedProcess([], 255, "", "ssh: connection reset")
    _, sin_mirar = C.cosechar(correr, tiempo_ct=5)
    assert sin_mirar == ["CT917"]


# ── 3d-i: heredados de adopción y de copias arreglados en los dos motores ───

def test_sin_huella_con_escribir_no_entra_nada_en_el_vault(juguete, monkeypatch, capsys):
    # Sin origen.huella no hay forma de saber que lo capturado es el secreto: con --escribir
    # sale con 1 y no llega ni a fusionar.
    _con_ssh(monkeypatch, Ssh({"pct exec 918": VALOR + "\n"}))
    llamadas = []
    monkeypatch.setattr(A, "fusionar_y_cifrar", lambda *a, **k: llamadas.append(a) or True)
    codigo = A.main(["--ct", "918", "--secreto", "sin_huella", "--escribir"])
    salida = capsys.readouterr().out
    assert codigo == 1
    assert "SIN HUELLA" in salida and "no se escribe" in salida
    assert llamadas == [] and VALOR not in salida


def test_sin_huella_en_informe_sigue_siendo_informativo(juguete, monkeypatch, capsys):
    _con_ssh(monkeypatch, Ssh({"pct exec 918": VALOR + "\n"}))
    assert A.main(["--ct", "918", "--secreto", "sin_huella"]) == 0
    assert "SIN ESP" in capsys.readouterr().out


def test_informe_con_un_ct_caido_sale_con_1(juguete, monkeypatch, capsys):
    _con_ssh(monkeypatch, Ssh({"pct exec 917": subprocess.TimeoutExpired("ssh", 90)}))
    assert A.main(["--ct", "917", "--secreto", "scraper_token"]) == 1


def test_informe_limpio_sale_con_0(juguete, monkeypatch, capsys):
    _con_ssh(monkeypatch, Ssh({"pct exec 917": VALOR + "\n"}))
    assert A.main(["--ct", "917", "--secreto", "scraper_token"]) == 0


def test_error_de_ssh_con_texto_no_es_el_valor(juguete, monkeypatch, capsys):
    # El texto de error de ssh (stderr) se guardaba como si fuera el secreto cuando el guion no
    # escribía nada. Ahora es un FALLO con su motivo, y no hay valor.
    def ssh(nodo, orden, entrada, tiempo):
        return subprocess.CompletedProcess([], 255, "", "ssh: connect to host nodo1 port 22: Connection refused\n")
    _con_ssh(monkeypatch, ssh)
    assert A.main(["--ct", "917", "--secreto", "scraper_token"]) == 1
    salida = capsys.readouterr().out
    assert "Connection refused" in salida and "capturados: 0" in salida


def test_qm_guest_exec_con_exitcode_distinto_de_cero_es_error(juguete, monkeypatch):
    sobre = json.dumps({"exitcode": 2, "exited": 1, "out-data": "basura"})
    _con_ssh(monkeypatch, Ssh({"qm guest exec": sobre}))
    with pytest.raises(A.ErrorRemoto):
        A.ejecutar_script("111", "x")


def test_qm_guest_exec_sin_out_data_no_devuelve_el_sobre(juguete, monkeypatch):
    # Antes devolvía str(sobre) como si fuera el valor: el envoltorio guardado en el vault.
    _con_ssh(monkeypatch, Ssh({"qm guest exec": json.dumps({"exitcode": 0, "exited": 1})}))
    with pytest.raises(A.ErrorRemoto):
        A.ejecutar_script("111", "x")


def test_la_ruta_con_comilla_y_sustitucion_no_se_ejecuta(tmp_path):
    # Se corre el guion REAL con sh. Una comilla simple en la ruta antes cerraba el guion a
    # medias, y el $(…) del nombre de fichero se habría ejecutado dentro.
    ruta = tmp_path / "a'b$(touch no-se-crea).env"
    ruta.write_text("VALOR\n")
    r = subprocess.run(["sh"], input=A.script_fichero(str(ruta)), capture_output=True, text=True, cwd=tmp_path)
    assert r.stdout == "VALOR\n"
    assert not (tmp_path / "no-se-crea").exists()


def test_la_variable_de_env_con_comilla_se_lee_con_sh(tmp_path):
    ruta = tmp_path / "x'y.env"
    ruta.write_text("OTRA=1\nSCRAPER_TOKEN=valor-con-comilla\n")
    r = subprocess.run(["sh"], input=A.script_env_key(str(ruta), "SCRAPER_TOKEN"),
                       capture_output=True, text=True, cwd=tmp_path)
    assert r.stdout.strip() == "valor-con-comilla"


def test_un_nodo_que_falla_a_mitad_no_se_da_por_mirado():
    # Antes: si el nodo fallaba pero había lista de CT, el nodo no se marcaba como no mirado.
    def correr(nodo, orden, entrada, tiempo):
        if orden == "sh -s":
            return subprocess.CompletedProcess([], 255, "##CTS 917\n", "ssh: connection reset")
        return subprocess.CompletedProcess([], 0, "", "")
    _, sin_mirar = C.cosechar(correr, tiempo_ct=5, lista_nodos=["nodo1"])
    assert "nodo1 (nodo entero: ssh falló)" in sin_mirar


def test_un_id_de_ct_que_no_es_numero_no_se_ejecuta():
    # El id sale de la salida del nodo: `917;reboot` no llega a ninguna orden remota.
    ejecutados = []
    def correr(nodo, orden, entrada, tiempo):
        if orden == "sh -s":
            return subprocess.CompletedProcess([], 0, "##CTS 917;reboot\n" if nodo == "nodo1" else "##CTS\n", "")
        ejecutados.append(orden)
        return subprocess.CompletedProcess([], 0, "", "")
    _, sin_mirar = C.cosechar(correr, tiempo_ct=5, lista_nodos=["nodo1"])
    assert sin_mirar == ["CT917;reboot"]
    assert not any("reboot" in o for o in ejecutados)


def test_el_guion_de_copias_de_ct_termina_con_codigo_cero():
    # Sin el `exit 0`, un último `cat` ilegible daría código distinto de 0 con toda la salida buena.
    assert C.SCRIPT_CT.rstrip().splitlines()[-1] == "exit 0"


@pytest.mark.filterwarnings("ignore:.boveda.motor.adopcion.:RuntimeWarning")
def test_el_codigo_de_salida_llega_al_sistema(juguete, monkeypatch, capsys):
    # Por el camino de `python -m`: el código de main() tiene que llegar a sys.exit. Antes
    # `main()` sin sys.exit salía con 0 aunque hubiera un fallo.
    import runpy
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 255, "", "ssh: no"))
    monkeypatch.setattr("sys.argv", ["vault-capturar", "--ct", "917", "--secreto", "scraper_token"])
    with pytest.raises(SystemExit) as e:
        runpy.run_module("boveda.motor.adopcion", run_name="__main__")
    assert e.value.code == 1


def test_una_huella_distinta_es_fallo_y_no_se_escribe(juguete, monkeypatch, capsys):
    # El valor capturado no es el que declara el mapa: HUELLA≠, fallo, y no se toca el vault.
    _con_ssh(monkeypatch, Ssh({"pct exec 917": "otro-valor-que-no-es-el-declarado\n"}))
    llamadas = []
    monkeypatch.setattr(A, "fusionar_y_cifrar", lambda *a, **k: llamadas.append(a) or True)
    codigo = A.main(["--ct", "917", "--secreto", "scraper_token", "--escribir"])
    salida = capsys.readouterr().out
    assert codigo == 1 and "HUELLA≠" in salida and llamadas == []


# ── huella con pimienta (paso 5c): la web la declara; la captura la comprueba; sin pimienta, no ──
PIMIENTA = b"pimienta-de-juguete-para-las-pruebas-0123456789"


def test_huella_hmac_se_comprueba_solo_con_pimienta():
    from boveda.motor import huellas as H
    h16 = H.hp(VALOR, PIMIENTA)
    assert len(h16) == 16
    assert A.coincide_huella(h16, VALOR, PIMIENTA) == (True, "hmac")
    assert A.coincide_huella(h16, VALOR + "x", PIMIENTA) == (False, "hmac")
    # Sin pimienta, una huella de 16 no se puede comprobar: no coincide, nunca «ok por defecto»
    assert A.coincide_huella(h16, VALOR, None) == (False, "hmac-sin-pimienta")
    # La forma antigua (sha256 de 10) sigue igual
    assert A.coincide_huella(ESPERADA, VALOR, PIMIENTA) == (True, "sha")


def test_captura_con_huella_hmac_distinta_no_escribe(juguete, monkeypatch, capsys):
    from boveda.motor import huellas as H
    pim = juguete / "pimienta"
    pim.write_bytes(PIMIENTA)
    monkeypatch.setenv("BOVEDA_PIMIENTA", str(pim))
    mapa = yaml.safe_load((juguete / "ops/vault-mapa.yaml").read_text())
    mapa["services"]["scraper_token"]["origen"]["huella"] = "0" * 16       # no es la del valor
    (juguete / "ops/vault-mapa.yaml").write_text(yaml.safe_dump(mapa))
    _con_ssh(monkeypatch, Ssh({"pct exec 917": VALOR + "\n"}))
    monkeypatch.setattr(A, "fusionar_y_cifrar", lambda *a: pytest.fail("no debía escribir"))
    rc = A.main(["--escribir", "--ct", "917"])
    out = capsys.readouterr().out
    assert rc == 1 and "HUELLA" in out and VALOR not in out


def test_captura_con_huella_hmac_sin_pimienta_no_escribe(juguete, monkeypatch, capsys):
    from boveda.motor import huellas as H
    mapa = yaml.safe_load((juguete / "ops/vault-mapa.yaml").read_text())
    mapa["services"]["scraper_token"]["origen"]["huella"] = H.hp(VALOR, PIMIENTA)
    (juguete / "ops/vault-mapa.yaml").write_text(yaml.safe_dump(mapa))
    monkeypatch.delenv("BOVEDA_PIMIENTA", raising=False)
    monkeypatch.setattr(H, "ruta_pimienta", lambda: juguete / "no-existe")
    _con_ssh(monkeypatch, Ssh({"pct exec 917": VALOR + "\n"}))
    monkeypatch.setattr(A, "fusionar_y_cifrar", lambda *a: pytest.fail("no debía escribir"))
    rc = A.main(["--escribir", "--ct", "917"])
    assert rc == 1 and "sin pimienta" in capsys.readouterr().out


def test_huella_de_captura_devuelve_la_huella_y_nunca_el_valor(juguete, monkeypatch, capsys):
    from boveda.motor import huellas as H
    pim = juguete / "pimienta"
    pim.write_bytes(PIMIENTA)
    monkeypatch.setenv("BOVEDA_PIMIENTA", str(pim))
    _con_ssh(monkeypatch, Ssh({"pct exec 917": VALOR + "\n"}))
    r = A.huella_de_captura("917", "/opt/app/.env", "SCRAPER_TOKEN", "services")
    assert r == {"ok": True, "huella": H.hp(VALOR, PIMIENTA), "longitud": len(VALOR)}
    assert VALOR not in json.dumps(r)


@pytest.mark.parametrize("ct,ruta,var", [
    ("917; rm -rf /", "/opt/app/.env", "X"),
    ("917", "/opt/app/.env'; id; '", "X"),
    ("917", "relativa/.env", "X"),
    ("917", "/opt/app/.env", "minusc-con-guion"),
    ("917", "/opt/app $(id)/.env", "X"),
])
def test_huella_de_captura_rechaza_entradas_hostiles_sin_llegar_al_guest(juguete, monkeypatch, ct, ruta, var):
    ssh = _con_ssh(monkeypatch, Ssh({}))
    r = A.huella_de_captura(ct, ruta, var, "services")
    assert r["ok"] is False and not ssh.llamadas
