"""0.9.10 · Auditoría de 2026-12: una rotación, o una búsqueda, que falla a medias no miente ni pierde nada.

sops y age son los de verdad. Lo que no está en esta máquina (los CT, las bases, los nodos) se finge en su frontera."""
import contextlib
import http.server
import io
import os
import pathlib
import re
import subprocess
import sys
import threading
import time

import banco_repos as B
import pytest
import yaml
import test_motor_verificacion as TV
from dobles import Destino
from orden_fakes import Banco

from boveda import quien_entra as QW
from boveda.conectores import operaciones as op
from boveda.config import Config
from boveda.motor import adopcion, copias, diario, escritores, quien_entra
from boveda.motor import datos as DA
from boveda.motor import desplegador as D
from boveda.motor.contrato import Resultado
from boveda.motor.paquete import MotorPaquete
from boveda.motor.rotacion import _orden, boveda_cli
from boveda.motor.rotacion import rotar as rot
from boveda.motor.rotacion import rotar_clave_bd as bd
from boveda.motor.vault import cifrar, poner

RAIZ = pathlib.Path(__file__).resolve().parents[1]
VIEJO = "valor-de-antes-" + B.SENTINELA
NUEVO = "valor-de-despues-" + B.SENTINELA
MAPA = """\
services:
  app_token:
    rotacion: interna
    destinos: [{ct: 201, servicio: app, var: TOKEN}]
  pg_app:
    rotacion: postgres
    rol: app
    destinos: [{ct: 201, servicio: app, var: DB}, {ct: 201, fichero: /srv/config.php, formato: php, var: dbpassword}]
  my_curso:
    rotacion: mysql
    rol: curso
    destinos: [{ct: 202, fichero: /srv/moodle.php, formato: php, var: dbpass}]
  panel_auth:
    rotacion: derivada
    herramienta: apr1
    usuario: admin
    destinos: [{ct: 202, fichero: /srv/panel.htpasswd, formato: fichero}]
infrastructure:
  tls_key:
    rotacion: externa
    destinos: [{ct: 201, fichero: /etc/app/tls.key, formato: pem}]
despliegues:
  app: {ct: 201, env: /opt/app/.env, unidad: app}
"""
BOVEDA_YAML = """\
topologia: {nodo_por_defecto: nodo1}
bases_de_datos:
  postgres_ct: 129
  postgres: {app: {clave: PG_APP, ct: 201, base: app}}
  mysql: {curso: {clave: MY_CURSO, ct: 202, base: curso, host: localhost}}
"""


class Datos:
    """Un repo de datos con sus dos vaults cifrados de verdad, cada uno para su destinatario."""

    def __init__(self, base, monkeypatch):
        self.raiz, self.estado, self.bin = base / "datos", base / "estado", base / "bin"
        self.estado.mkdir()
        self.bin.mkdir()
        self.identidad, publica = B.identidad_nueva()
        self.identidad_infra, publica_infra = B.identidad_nueva()
        self.publicas = {"services.sops.env": publica, "infrastructure.sops.yaml": publica_infra}
        (self.raiz / "ops").mkdir(parents=True)
        (self.raiz / "ops/vault-mapa.yaml").write_text(MAPA)
        (self.raiz / "boveda.yaml").write_text(BOVEDA_YAML)
        (self.raiz / "services/app").mkdir(parents=True)
        (self.raiz / "services/app/.env.template").write_text("TOKEN=${SECRET:app_token}\nDB=${SECRET:pg_app}\n")
        (self.raiz / ".sops.yaml").write_text(
            f"creation_rules:\n  - path_regex: vault/sops/infrastructure.*\n    age: {publica_infra}\n"
            f"  - path_regex: vault/sops/.*\n    age: {publica}\n")
        B.cifrar(self.raiz, "vault/sops/services.sops.env", "dotenv",
                 f"APP_TOKEN={VIEJO}\nOTRO=o-{B.SENTINELA}\nPG_APP={VIEJO}\nMY_CURSO={VIEJO}\n"
                 f"PANEL_AUTH=admin:{VIEJO}\n")
        B.cifrar(self.raiz, "vault/sops/infrastructure.sops.yaml", "yaml", f"tls_key: i-{B.SENTINELA}\n")
        B.git(self.raiz, "init", "-q", "-b", "main")
        self.confirmar("inicio")
        for k, v in {"BOVEDA_DATOS": str(self.raiz), "BOVEDA_CERROJO": str(self.estado / "cerrojo"),
                     "BOVEDA_DIARIO": str(self.estado), "BOVEDA_PIMIENTA": str(self.estado / "pimienta"),
                     "SOPS_AGE_KEY": f"{self.identidad}\n{self.identidad_infra}", "SOPS_AGE_KEY_FILE": "/nonexistent",
                     "PATH": f"{self.bin}:{os.environ['PATH']}"}.items():
            monkeypatch.setenv(k, v)

    def confirmar(self, mensaje):
        B.git(self.raiz, "add", "-A")
        B.git(self.raiz, "commit", "-q", "-m", mensaje)

    def fichero(self, nombre="services.sops.env"):
        return self.raiz / "vault/sops" / nombre

    def claro(self, nombre="services.sops.env") -> str:
        return B.descifrar(self.fichero(nombre), f"{self.identidad}\n{self.identidad_infra}").decode()

    def valor(self, clave) -> str:
        return dict(l.split("=", 1) for l in self.claro().splitlines() if "=" in l)[clave]

    def en_claro_en_disco(self) -> list:
        return [str(f.relative_to(self.raiz)) for f in self.raiz.rglob("*")
                if f.is_file() and ".git" not in f.parts and B.SENTINELA.encode() in f.read_bytes()]

    def programa(self, nombre, guion):
        f = self.bin / nombre
        f.write_text(guion)
        f.chmod(0o755)

    def sops_que_al_cifrar(self, guion):
        """El sops de verdad, salvo al cifrar (de cualquiera de las maneras): entonces corre `guion`."""
        real = subprocess.run(["which", "sops"], capture_output=True, text=True).stdout.strip()
        self.programa("sops", f'#!/bin/sh\ncase "$1" in -e|--encrypt|encrypt) {guion};; esac\nexec {real} "$@"\n')

    def motor(self):
        m = MotorPaquete(Config(modo="taller", datos=self.raiz, estado=self.estado, cerrojo=self.estado / "cerrojo",
                                diario=self.estado))
        m.cfg.ancla.write_text(f"motor=\ndatos={B.git(self.raiz, 'rev-parse', 'HEAD').stdout.strip()}\n")
        return m


@pytest.fixture
def datos(tmp_path, monkeypatch):
    return Datos(tmp_path, monkeypatch)


# ── S3a-02 · el vault no pasa en claro por el disco ─────────────────────────
ESCRITORES = {
    "poner": "import io, sys; from boveda.motor.vault import poner; sys.argv = ['poner', 'APP_TOKEN']; "
             "sys.stdin = io.StringIO({v!r}); sys.exit(poner.main())",
    "adopcion": "import sys; from boveda.motor import adopcion as A, datos as D; "
                "sys.exit(not A.fusionar_y_cifrar(D.datos().servicios, dict(app_token={v!r}), 'services'))",
    "rotar": "import sys; from boveda.motor.rotacion import rotar as R; "
             "sys.exit(not R.escribir_vault({{**R.leer_vault(), 'APP_TOKEN': {v!r}}}))",
    "rotar_clave_bd": "import sys; from boveda.motor.rotacion import rotar_clave_bd as R; "
                      "sys.exit(not R.escribir_vault({{**R.leer_vault(), 'APP_TOKEN': {v!r}}}))",
}


def _escritor(cual):
    return subprocess.run([sys.executable, "-c", ESCRITORES[cual].format(v=NUEVO)], cwd=RAIZ, capture_output=True,
                          text=True, timeout=60, env={**os.environ, "PYTHONPATH": str(RAIZ)})


@pytest.mark.parametrize("cual", ESCRITORES)
def test_si_la_boveda_muere_al_cifrar_el_vault_no_queda_en_claro(datos, cual):
    antes = datos.fichero().read_bytes()
    datos.sops_que_al_cifrar("kill -9 $PPID; exit 1")
    r = _escritor(cual)
    assert r.returncode == -9, "la prueba no ha matado al escritor: " + r.stdout + r.stderr
    assert datos.en_claro_en_disco() == []
    assert datos.fichero().read_bytes() == antes


@pytest.mark.parametrize("cual", ESCRITORES)
def test_los_cuatro_escritores_guardan_cifrado_y_para_quien_toca(datos, cual):
    r = _escritor(cual)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"APP_TOKEN={NUEVO}\n" in datos.claro() and f"OTRO=o-{B.SENTINELA}\n" in datos.claro()
    assert datos.en_claro_en_disco() == []
    assert f"recipient={datos.publicas['services.sops.env']}" in datos.fichero().read_text()
    assert datos.fichero().stat().st_mode & 0o777 == 0o600


def test_infrastructure_se_cifra_como_yaml_y_con_su_propia_regla(datos, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["poner", "tls_key"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"-----BEGIN-----\n{NUEVO}\n-----END-----\n"))
    assert poner.main() == 0
    f = "infrastructure.sops.yaml"
    assert NUEVO in datos.claro(f) and datos.en_claro_en_disco() == []
    assert datos.publicas[f] in datos.fichero(f).read_text()
    assert datos.publicas["services.sops.env"] not in datos.fichero(f).read_text()


@pytest.mark.parametrize("guion", ["sleep 30", "exit 1", "cat", "echo"])
def test_un_sops_que_no_cifra_no_cambia_el_fichero_y_no_lanza(datos, monkeypatch, guion):
    """No acaba, sale con error, devuelve el claro o no devuelve nada: siempre False y el fichero de antes."""
    monkeypatch.setattr(cifrar, "ESPERA", 1, raising=False)
    antes = datos.fichero().read_bytes()
    claves = {**rot.leer_vault(), "APP_TOKEN": NUEVO}
    datos.sops_que_al_cifrar(f"{guion}; exit $?")
    assert rot.escribir_vault(claves) is False and bd.escribir_vault(claves) is False
    assert adopcion.fusionar_y_cifrar(datos.fichero(), {"app_token": NUEVO}, "services") is False
    assert datos.fichero().read_bytes() == antes and datos.en_claro_en_disco() == []
    assert [f.name for f in datos.fichero().parent.iterdir() if "sops" not in f.name] == []


def test_publicar_se_niega_si_un_vault_esta_en_claro(datos):
    m, cabeza = datos.motor(), B.git(datos.raiz, "rev-parse", "HEAD").stdout
    cifrado = datos.fichero().read_bytes()
    datos.fichero().write_text(f"APP_TOKEN={VIEJO}\n")
    with m.escritor("prueba"):
        r = m.commit("prueba")
    assert not r.ok and "vault/sops/services.sops.env no está cifrado" in r.texto
    assert B.git(datos.raiz, "rev-parse", "HEAD").stdout == cabeza
    datos.fichero().write_bytes(cifrado)
    assert rot.escribir_vault({"APP_TOKEN": NUEVO})
    with m.escritor("prueba"):
        assert m.commit("prueba").ok


# ── S4b-05 · un tiempo agotado deshace como cualquier otro fallo ────────────
HERRAMIENTAS = """\
#!/bin/sh
# Hace de `python -m boveda.motor.…`: apunta qué se le pide y lo que entra por stdin, y hace lo que diga su fichero.
for a in "$@"; do case "$a" in boveda.motor.*) M=${a#boveda.motor.};; esac; done
case "$*" in *--previa*) exit 0;; esac          # solo mira
[ -f DIR/$M.sh ] || exit 0
printf '%s\\n' "$M $*" >> DIR/llamadas
. DIR/$M.sh
"""


class Servidor:
    """El conector con una base detrás. `al_cambiar` y `al_probar` son lo que hace, además, en cada llamada."""

    def __init__(self, clave=VIEJO):
        self.clave, self.cambios = clave, []
        self.al_cambiar = self.al_probar = lambda n: None

    def lugar(self, ct):
        return ct

    def _cambiar(self, clave):
        self.clave = clave.decode()
        self.cambios.append(self.clave)
        self.al_cambiar(len(self.cambios))

    def _probar(self, clave):
        r = self.al_probar(clave.decode())
        return clave.decode() == self.clave if r is None else r

    def postgres_rol(self, lugar, contenedor, rol, clave):
        self._cambiar(clave)

    def mysql_usuario(self, lugar, rol, host, clave):
        self._cambiar(clave)

    def postgres_probar(self, lugar, contenedor, base, rol, clave):
        return self._probar(clave)

    def mysql_probar(self, lugar, base, rol, clave):
        return self._probar(clave)


class Rotacion:
    """rotar_clave_bd y rotar con el vault de verdad, la base de `Servidor` y las herramientas de HERRAMIENTAS."""

    def __init__(self, datos, monkeypatch, capsys):
        self.d, self.mp, self.capsys, self.servidor = datos, monkeypatch, capsys, Servidor()
        self.dir = datos.estado / "herramientas"
        self.dir.mkdir()
        for m in ("desplegador", "escritores", "verificacion.vivo"):
            self.cuando(m, "exit 0")
        datos.programa("herramientas", HERRAMIENTAS.replace("DIR", str(self.dir)))
        monkeypatch.setattr(_orden, "PYTHON", (str(datos.bin / "herramientas"),))
        monkeypatch.setattr(bd, "_conector", lambda: self.servidor)
        monkeypatch.setattr(bd, "PAUSA", 0, raising=False)

    def cuando(self, modulo, guion):
        (self.dir / f"{modulo}.sh").write_text(guion + "\n")

    def con_prisa(self, segundos):
        """Los topes de verdad son de minutos: aquí, de segundos (salvo para sops)."""
        run, correr = subprocess.run, getattr(_orden, "correr", None)
        self.mp.setattr(subprocess, "run", lambda cmd, **k: run(
            cmd, **(k if cmd[0] == "sops" else {**k, "timeout": segundos})))
        self.mp.setattr(_orden, "correr", lambda cmd, cwd, entrada=None, tiempo=400: correr(
            cmd, cwd, entrada, segundos), raising=False)

    def con_desplegador(self) -> Destino:
        """El desplegador de verdad, en este proceso, contra un CT en memoria que ya tiene lo del vault."""
        ct = Destino({"/opt/app/.env": f"TOKEN={VIEJO}\nDB={VIEJO}\n".encode()})
        ct.unidades = {"app": "active"}
        self.mp.setattr(D.proxmox, "ProxmoxSsh", lambda *a, **k: ct)
        self.mp.setattr(D.time, "sleep", lambda s: None)
        run, correr = subprocess.run, getattr(_orden, "correr", None)

        def en_proceso(cmd):
            o, e = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
                rc = D.main(list(cmd[cmd.index("boveda.motor.desplegador") + 1:]))
            return subprocess.CompletedProcess(cmd, rc, o.getvalue(), e.getvalue())
        self.mp.setattr(subprocess, "run", lambda cmd, **k: en_proceso(cmd) if "boveda.motor.desplegador" in cmd
                        else run(cmd, **k))
        self.mp.setattr(_orden, "correr", lambda cmd, cwd, entrada=None, tiempo=400: en_proceso(cmd)
                        if "boveda.motor.desplegador" in cmd else correr(cmd, cwd, entrada, tiempo), raising=False)
        return ct

    def llamadas(self, modulo="") -> list:
        f = self.dir / "llamadas"
        return [l for l in (f.read_text().splitlines() if f.exists() else []) if l.startswith(modulo)]

    def bd(self, rol="app", ensayo=False):
        self.mp.setattr(sys, "argv", ["rotar-clave-bd", "--rol", rol, *([] if ensayo else ["--aplicar"])])
        rc = bd.main()
        return rc, re.sub(r"\x1b\[[0-9;]*m", "", self.capsys.readouterr().out)


@pytest.fixture
def rotacion(datos, monkeypatch, capsys):
    return Rotacion(datos, monkeypatch, capsys)


def test_correr_para_el_grupo_entero_y_deja_soltar_el_cerrojo(tmp_path, monkeypatch):
    """El nieto (el ssh que lanzó la herramienta) no sigue escribiendo después, y quien captura la interrupción, como
    el desplegador con el cerrojo del nodo, tiene tiempo de recoger."""
    guion = ("import subprocess, sys, time\n"
             f"p = subprocess.Popen(['sh', '-c', 'trap \"\" INT; echo $$ > {tmp_path}/nieto; sleep 60'])\n"
             "print('empezado', flush=True)\n"
             "try:\n    time.sleep(30)\n"
             f"finally:\n    open('{tmp_path}/soltado', 'w').close()\n")
    r = _orden.correr([sys.executable, "-c", guion], tmp_path, tiempo=3)
    assert r.returncode == _orden.AGOTADO and "empezado" in r.stdout and "tiempo agotado" in r.stderr
    assert (tmp_path / "soltado").exists()
    estado = pathlib.Path("/proc") / (tmp_path / "nieto").read_text().strip() / "stat"
    for _ in range(50):                                # al nieto lo recoge init: puede tardar un momento en irse
        if not estado.exists() or estado.read_text().rsplit(")", 1)[1].split()[0] == "Z":
            break
        time.sleep(0.1)
    else:
        raise AssertionError("el nieto siguió vivo")
    monkeypatch.setattr(_orden, "GRACIA", 1)
    antes = time.time()
    r = _orden.correr(["sh", "-c", "trap '' INT; while :; do sleep 1; done"], tmp_path, tiempo=1)
    assert r.returncode == _orden.AGOTADO and time.time() - antes < 10
    assert _orden.correr([str(tmp_path / "no-existe")], tmp_path).returncode == 127


def test_un_ctrl_c_deja_soltar_el_cerrojo(tmp_path, monkeypatch):
    guion = f"import time\ntry:\n    time.sleep(30)\nfinally:\n    open('{tmp_path}/soltado', 'w').close()\n"
    real = subprocess.Popen.communicate

    def interrumpido(self, *a, **k):
        time.sleep(1)
        monkeypatch.setattr(subprocess.Popen, "communicate", real)
        raise KeyboardInterrupt
    monkeypatch.setattr(subprocess.Popen, "communicate", interrumpido)
    with pytest.raises(KeyboardInterrupt):
        _orden.correr([sys.executable, "-c", guion], tmp_path)
    assert (tmp_path / "soltado").exists()


def test_un_despliegue_que_no_acaba_devuelve_la_contrasena_anterior(rotacion):
    rotacion.con_prisa(3)
    rotacion.cuando("desplegador", f"[ -f {rotacion.dir}/ya ] && exit 0; touch {rotacion.dir}/ya; sleep 60")
    rc, salida = rotacion.bd()
    assert rc == 1 and "Revirtiendo" in salida
    assert rotacion.servidor.clave == VIEJO and len(rotacion.servidor.cambios) == 2
    assert rotacion.d.valor("PG_APP") == VIEJO
    assert len(rotacion.llamadas("desplegador")) == 2, "el .env no se volvió a desplegar con la anterior"
    assert "NO DESHECHO" not in salida


def test_una_derivada_que_no_acaba_de_verificar_vuelve_al_hash_anterior(rotacion):
    rotacion.con_prisa(3)
    rotacion.cuando("escritores", f"cat > {rotacion.dir}/escrito")
    rotacion.cuando("verificacion.vivo", "sleep 60")
    ent = rot.entrada("panel_auth")[1]
    viejo = f"admin:{VIEJO}"
    assert rot._aplicar_derivada("panel_auth", ent, rot.leer_vault(), viejo, "admin:$apr1$nuevo", "claro",
                                 ent["destinos"], ["202"]) == 1
    assert rotacion.d.valor("PANEL_AUTH") == viejo
    assert (rotacion.dir / "escrito").read_text() == viejo


def test_una_lista_yaml_con_miles_de_espacios_no_tarda():
    from boveda.motor.verificacion import vivo
    antes = time.time()
    vivo.valor_de_texto("yaml_lista", "- token:" + " " * 60000 + 'x""y"', "token")
    assert time.time() - antes < 2
    assert vivo.valor_de_texto("yaml_lista", '  - "token:abc"  \n', "token") == "token:abc"


# ── S4b-01 · un error del ALTER no dice si se hizo: se pregunta a la base ───
BASES = {"app": "PG_APP", "curso": "MY_CURSO"}


def _se_cae(*veces):
    """La base hace el cambio y la conexión se cae antes de contestar, en las llamadas que se digan."""
    def al_cambiar(n):
        if n in veces:
            raise op.ErrorConexion("ssh a nodo1 falló")
    return al_cambiar


def _sin_conexion(clave):
    raise op.ErrorConexion("ssh a nodo1 falló")


@pytest.mark.parametrize("rol", BASES)
def test_si_el_cambio_se_hizo_aunque_diera_error_la_rotacion_sigue(rotacion, rol):
    rotacion.servidor.al_cambiar = _se_cae(1)
    rc, salida = rotacion.bd(rol)
    assert rc == 0 and "Rotado" in salida and "Nada ha cambiado" not in salida
    assert rotacion.servidor.clave == rotacion.d.valor(BASES[rol]) != VIEJO
    assert diario.abiertas() == {}


@pytest.mark.parametrize("rol", BASES)
def test_si_el_cambio_no_se_hizo_se_deshace(rotacion, rol):
    def rechaza(n):
        rotacion.servidor.clave = VIEJO
        raise op.ComprobacionFallida("no cambió")
    rotacion.servidor.al_cambiar = rechaza
    antes = rotacion.d.fichero().read_bytes()
    rc, salida = rotacion.bd(rol)
    assert rc == 1 and "Nada ha cambiado" in salida
    assert rotacion.d.fichero().read_bytes() == antes and rotacion.llamadas() == []
    assert diario.abiertas() == {} and diario.leer()[-1]["resultado"] == "deshecha"


@pytest.mark.parametrize("rol", BASES)
@pytest.mark.parametrize("motivo", ["sin conexión", "acepta cualquiera"])
def test_si_no_se_puede_saber_la_nueva_se_queda_y_la_operacion_abierta(rotacion, rol, motivo):
    def al_cambiar(n):
        rotacion.servidor.al_probar = _sin_conexion if motivo == "sin conexión" else (lambda clave: True)
        raise op.ErrorConexion("ssh a nodo1 falló")
    rotacion.servidor.al_cambiar = al_cambiar
    rc, salida = rotacion.bd(rol)
    assert rc == 1 and "Nada ha cambiado" not in salida and "Rotado" not in salida
    assert "NO SE SABE cuál de las dos" in salida and "La NUEVA se queda en el vault" in salida
    assert rotacion.d.valor(BASES[rol]) == rotacion.servidor.clave != VIEJO, "se perdió la única que entra"
    assert rotacion.llamadas() == [], "no se escribe en ningún destino una contraseña que no se sabe si vale"
    (o,) = diario.abiertas().values()
    assert (o["tipo"], o["secreto"]) == ("rotar-bd", BASES[rol].lower()) and "no se sabe" in o["hechos"]["base"]
    assert VIEJO not in salida and rotacion.servidor.clave not in salida + diario.ruta_diario().read_text()


def test_no_poder_ni_lanzar_ssh_tampoco_mata_la_rotacion(rotacion):
    def al_cambiar(n):
        if n == 1:
            raise OSError(12, "Cannot allocate memory")
    rotacion.servidor.al_cambiar = al_cambiar
    rc, salida = rotacion.bd()
    assert rc == 0 and "Cannot allocate memory" in salida
    assert rotacion.servidor.clave == rotacion.d.valor("PG_APP") != VIEJO and diario.abiertas() == {}


def test_una_conexion_que_vuelve_basta_para_saberlo(rotacion):
    caidas = []

    def al_probar(clave):
        if rotacion.servidor.cambios and len(caidas) < 3:
            caidas.append(1)
            raise op.ErrorConexion("ssh a nodo1 falló")
    rotacion.servidor.al_cambiar, rotacion.servidor.al_probar = _se_cae(1), al_probar
    assert rotacion.bd()[0] == 0 and len(caidas) == 3


def test_la_vuelta_atras_tampoco_supone_que_un_error_es_que_no_se_hizo(rotacion):
    """Falla un destino, la anterior vuelve a la base y ese cambio también da error: la base ya la tiene."""
    rotacion.servidor.al_cambiar = _se_cae(2)
    rotacion.cuando("escritores", f"V=$(cat); [ \"$V\" = {VIEJO} ]")
    rc, salida = rotacion.bd()
    assert rc == 1 and "contraseña anterior restaurada en PostgreSQL" in salida
    assert rotacion.servidor.clave == rotacion.d.valor("PG_APP") == VIEJO and diario.abiertas() == {}


def test_una_base_que_acepta_cualquiera_se_dice_en_el_ensayo(rotacion):
    assert "la actual conecta" in rotacion.bd(ensayo=True)[1]
    rotacion.servidor.al_probar = lambda clave: True
    rc, salida = rotacion.bd(ensayo=True)
    assert rc == 0 and "cualquier contraseña" in salida and "SIN COMPROBAR" in salida and "verificado" not in salida
    assert diario.leer() == [], "un ensayo no abre ninguna operación"


# ── R2-02 · el freno del desplegador se mira antes de tocar nada ────────────
ENV = "/opt/app/.env"


def test_una_variable_suelta_para_la_rotacion_antes_de_tocar_la_base(rotacion):
    ct = rotacion.con_desplegador()
    ct.ficheros[ENV] += b"SUELTA=1\n"
    antes, env = rotacion.d.fichero().read_bytes(), ct.ficheros[ENV]
    for ensayo in (True, False):
        rc, salida = rotacion.bd(ensayo=ensayo)
        assert rc == 1 and "No se ha tocado nada" in salida and f"{ENV}: SUELTA" in salida
    assert rotacion.servidor.cambios == [] and rotacion.d.fichero().read_bytes() == antes
    assert ct.ficheros[ENV] == env and diario.leer() == [] and ct.cerrojo is None


def test_una_variable_suelta_para_la_rotacion_interna_antes_del_vault(rotacion):
    ct = rotacion.con_desplegador()
    ct.ficheros[ENV] += b"SUELTA=1\n"
    antes = rotacion.d.fichero().read_bytes()
    assert rot.rotar("app_token", True) == 1
    salida = rotacion.capsys.readouterr().out
    assert "No se ha tocado nada" in salida and "SUELTA" in salida and "Revirtiendo" not in salida
    assert rotacion.d.fichero().read_bytes() == antes and "escribir" not in ct.operaciones()


def test_si_se_niega_despues_no_dice_que_el_env_tiene_la_nueva(rotacion):
    """La variable aparece entre la comprobación y el despliegue: se deshace todo, y el .env nunca se escribió."""
    ct = rotacion.con_desplegador()

    def aparece(n):
        if n == 1:
            ct.ficheros[ENV] += b"SUELTA=1\n"
    rotacion.servidor.al_cambiar = aparece
    rc, salida = rotacion.bd()
    assert rc == 1 and "NO SE DESPLIEGA" in salida and f"{ENV}: SUELTA" in salida
    assert "no se llegó a tocar" in salida and "NO DESHECHO" not in salida and "la NUEVA" not in salida
    assert rotacion.servidor.clave == rotacion.d.valor("PG_APP") == VIEJO and diario.abiertas() == {}
    assert ct.ficheros[ENV] == f"TOKEN={VIEJO}\nDB={VIEJO}\nSUELTA=1\n".encode()


def test_si_ni_se_despliega_ni_vuelve_la_base_dice_que_el_env_sigue_con_la_anterior(rotacion):
    """Revisión de la 0.9.10: decía que «los destinos ya llevan la nueva», y el .env no se había escrito."""
    ct = rotacion.con_desplegador()

    def al_cambiar(n):
        if n == 1:
            ct.ficheros[ENV] += b"SUELTA=1\n"
        else:
            rotacion.servidor.clave = rotacion.servidor.cambios[0]          # la vuelta atrás no se hace
            raise op.ErrorOrden("la base no contesta")
    rotacion.servidor.al_cambiar = al_cambiar
    rc, salida = rotacion.bd()
    assert rc == 1 and "NO SE PUDO devolver" in salida and "CT201 puede seguir con la ANTERIOR" in salida
    assert "destinos ya la llevan" not in salida and len(diario.abiertas()) == 1
    assert rotacion.servidor.clave == rotacion.d.valor("PG_APP") != VIEJO


def test_si_no_se_puede_volver_a_desplegar_dice_por_que_y_queda_abierta(rotacion):
    ct = rotacion.con_desplegador()

    def al_cambiar(n):
        if n == 2:
            ct.fallos["leer"] = op.ErrorOrden("CT parado")
    rotacion.servidor.al_cambiar = al_cambiar
    rotacion.cuando("escritores", f"V=$(cat); [ \"$V\" = {VIEJO} ]")
    rc, salida = rotacion.bd()
    assert rc == 1 and "NO DESHECHO" in salida and "su .env puede tener la NUEVA" in salida
    assert "no se pudo leer /opt/app/.env" in salida, "no dice por qué"
    assert [o["tipo"] for o in diario.abiertas().values()] == ["rotar-bd"]


def test_cambiar_el_valor_no_toca_el_vault_si_no_se_podria_desplegar(abierto, doble, app, monkeypatch):
    monkeypatch.setattr(doble, "previa", lambda ct, clave, de="": Resultado(3, "NO SE DESPLIEGA: /opt/x/.env: VIEJA_SOLO_CT"))
    antes = dict(doble.vault["services"])
    html = abierto.post("/secretos/api_token/valor/ensayo", {"valor": "valor-nuevo-de-juguete-1",
                                                              "accion": "pegar"}).get_data(as_text=True)
    pendiente = re.search(r'name="pendiente" value="([^"]+)"', html).group(1)
    r = abierto.post("/secretos/api_token/valor/aplicar", {"pendiente": pendiente})
    texto = r.get_data(as_text=True)
    assert r.status_code == 409 and "ni siquiera el vault" in texto and "VIEJA_SOLO_CT" in texto
    assert doble.vault["services"] == antes and app.extensions["boveda"]["diario"].abiertas() == {}


# ── S4b-04 · «Verificar» sin haber comparado nada no es «Todo coincide» ─────
toy, ssh = TV.toy, TV.ssh                                  # el mapa y el ssh de juguete de las pruebas del verificador


@pytest.mark.parametrize("caso,argumentos,esperado", [
    ("sin lector", ("--secreto", "db_pass"), 4), ("no existe", ("--secreto", "no_existe"), 4),
    ("sin lector, la pasada general", (), 0), ("comparado", ("--secreto", "app_token"), 0)])
def test_verificar_un_secreto_sin_comparar_nada_no_dice_que_coincide(toy, ssh, capsys, monkeypatch, caso, argumentos,
                                                                     esperado):
    TV._escribir(toy, "services:\n  app_token:\n    destinos: [{ct: 201, servicio: app, var: TOKEN}]\n"
                      "  db_pass:\n    destinos: [{ct: 202, fichero: /srv/config.php, formato: php, var: dbpass}]\n"
                      "despliegues:\n  app: {ct: 201, env: /opt/app/.env}\n")
    ssh(cts={"201": {"TOKEN": TV.VALOR_APP}, "202": {}})
    rc, out = TV._vivo(capsys, monkeypatch, *argumentos)
    assert rc == esperado, out
    assert ("Todo coincide" in out) == (esperado == 0) and ("SIN VERIFICAR" in out) == (esperado == 4)


@pytest.mark.parametrize("vivo,rc,dice", [(0, 0, "el proceso usa el valor nuevo"), (4, 0, "SIN VERIFICAR en CT201"),
                                          (1, 1, "")])
def test_la_interna_sin_lector_se_rota_y_se_dice_sin_verificar(rotacion, vivo, rc, dice):
    rotacion.cuando("verificacion.vivo", f"exit {vivo}")
    assert rot.rotar("app_token", True) == rc
    salida = rotacion.capsys.readouterr().out
    assert dice in salida and ("usa el valor nuevo" in salida) == (vivo == 0)
    assert (rotacion.d.valor("APP_TOKEN") == VIEJO) == (rc != 0)


@pytest.mark.parametrize("vivo,rc,anotado", [(0, 0, "ok"), (4, 0, "sin-verificar"), (1, 1, None)])
def test_el_diario_no_anota_verificado_ok_si_no_se_comparo_nada(rotacion, monkeypatch, vivo, rc, anotado):
    rotacion.cuando("verificacion.vivo", f"[ -f {rotacion.dir}/partida ] && exit {vivo}; touch {rotacion.dir}/partida; "
                                         f"exit {vivo if vivo != 1 else 0}")
    monkeypatch.setattr(escritores, "escribir", lambda *a, **k: True)
    assert boveda_cli.rotar("app_token", True, "prueba") == rc
    salida = rotacion.capsys.readouterr().out
    assert ("SIN VERIFICAR" in salida) == (vivo == 4)
    assert next((e["estado"] for e in diario.leer() if e.get("destino") == "verificado"), None) == anotado
    assert (diario.abiertas() == {}) == (rc == 0)


@pytest.mark.parametrize("vivo,rc", [(0, 0), (4, 4), (1, 1)])
def test_verificar_desde_la_consola_no_autoriza_a_revocar_sin_haber_mirado(rotacion, vivo, rc):
    rotacion.cuando("verificacion.vivo", f"exit {vivo}")
    assert rot.verificar_secreto("app_token") == rc
    salida = rotacion.capsys.readouterr().out
    assert ("Ya puedes revocar" in salida) == (vivo == 0) and ("SIN VERIFICAR" in salida) == (vivo == 4)


def test_la_web_dice_sin_verificar_y_no_que_fallo(abierto, doble, monkeypatch):
    monkeypatch.setattr(doble, "verificar", lambda secreto=None, recien=False: (Resultado(4, "SIN VERIFICAR"), []))
    html = abierto.post("/secretos/api_token/valor/ensayo", {"valor": "valor-nuevo-de-juguete-1",
                                                             "accion": "pegar"}).get_data(as_text=True)
    pendiente = re.search(r'name="pendiente" value="([^"]+)"', html).group(1)
    html = abierto.post("/secretos/api_token/valor/aplicar", {"pendiente": pendiente}).get_data(as_text=True)
    assert "SIN VERIFICAR" in html and "Hecho" in html and "algún destino falló" not in html


# ── R1-01 · lo que no se ha mirado no es un verde ───────────────────────────
class Nodo:
    """El receptor de verdad en un nodo de juguete, con el CT 201 en marcha y una copia del secreto dentro."""

    def __init__(self, base, monkeypatch, capsys):
        base.mkdir()
        self.b, self.capsys = Banco(base), capsys
        (self.b.pve / "qemu-server/130.conf").unlink()        # en el banco, la VM comparte disco con el CT
        self.env = pathlib.Path(self.b.p("opt/app/.env"))
        self.env.write_text(f"TOKEN={VIEJO}\n")
        con = {"nodo1": op.Conexion(host="nodo1", clave=self.b.raiz / "clave", known_hosts=self.b.raiz / "kh",
                                    ssh=str(self.b.ssh_falso()))}
        self.orden = op.Orden(con, DA.Topologia(nodo_por_defecto="nodo1"))
        self.mapa = base / "mapa.yaml"
        self.mapa.write_text("services: {token: {destinos: []}}\n")
        monkeypatch.setattr(copias, "_transporte_orden", lambda: self.orden)
        monkeypatch.setattr(copias, "vault", lambda: {"TOKEN": VIEJO})
        monkeypatch.setattr(copias._datos, "datos", lambda: type("D", (), {"mapa": self.mapa})())

    def romper(self, orden, guion):
        """Solo falla `<orden> list`: `exec` sigue yendo, como en el nodo de verdad."""
        f = self.b.bin / orden
        real = f.rename(f.with_name(orden + ".real"))
        f.write_text(f'#!/bin/sh\n[ "$1" = list ] && {{ {guion}; }}\nexec {real} "$@"\n')
        f.chmod(0o755)

    def buscar(self):
        rc = copias.main(["--secreto", "TOKEN"])
        return rc, re.sub(r"\x1b\[[0-9;]*m", "", self.capsys.readouterr().out)


@pytest.fixture
def nodo(tmp_path, monkeypatch, capsys):
    return Nodo(tmp_path / "nodo", monkeypatch, capsys)


def test_con_todo_en_marcha_la_copia_se_ve_y_sin_copia_es_verde(nodo):
    rc, salida = nodo.buscar()
    assert rc == 1 and "NO DECLARADO" in salida
    nodo.env.write_text("OTRA=1\n")
    rc, salida = nodo.buscar()
    assert rc == 0 and "Ninguna copia fuera de lo declarado" in salida


@pytest.mark.parametrize("fallo,motivo", [("exit 1", "código 1"), ("kill -9 $$", "no acabó")])
def test_si_pct_list_falla_la_busqueda_no_sale_en_verde(nodo, fallo, motivo):
    nodo.romper("pct", fallo)
    rc, salida = nodo.buscar()
    assert rc == 2 and "Ninguna copia fuera de lo declarado" not in salida
    assert f"pct list: {motivo}" in salida and "CT201 (estado: desconocido)" in salida


def test_si_qm_list_falla_la_vm_cuenta_como_no_mirada(nodo):
    nodo.env.write_text("OTRA=1\n")
    (nodo.b.pve / "qemu-server/130.conf").write_text("name: pdm\nagent: enabled=1\n")
    assert nodo.buscar()[0] == 0
    nodo.romper("qm", "exit 1")
    rc, salida = nodo.buscar()
    assert rc == 2 and "VM130 (estado: desconocido)" in salida and "qm list: código 1" in salida


def test_un_etc_pve_que_no_se_lee_no_es_un_nodo_sin_maquinas(nodo):
    (nodo.b.pve / "lxc").rename(nodo.b.pve / "lxc-x")
    rc, salida = nodo.buscar()
    assert rc == 2 and "no se pudo leer" in salida


def test_un_host_sin_proxmox_no_tiene_nada_que_mirar(nodo):
    import shutil
    shutil.rmtree(nodo.b.pve)
    for x in ("pct", "qm"):
        (nodo.b.bin / x).unlink()
    assert nodo.orden.inventario_nodo("nodo1")["fallos"] == [] and nodo.buscar()[0] == 0


def test_un_receptor_antiguo_que_no_dice_ninguna_maquina_no_es_un_verde(nodo, monkeypatch):
    monkeypatch.setattr(nodo.orden, "inventario_nodo", lambda n: {"guests": [], "nivel": "", "fallos": None})
    rc, salida = nodo.buscar()
    assert rc == 2 and "vuelve a pegar su orden de alta" in salida


def test_quien_entra_donde_dice_lo_que_no_ha_mirado(nodo):
    nodo.romper("pct", "exit 1")
    lugares = QW.limpiar(quien_entra.mirar(nodo.orden)["lugares"])
    assert lugares["201"]["ok"] is False and "no se ha mirado" in lugares["201"]["motivo"]
    fallos = {f["lugar"]: f["motivo"] for f in QW.cruzar(lugares, {}, set())["fallos"]}
    assert "pct list: código 1" in fallos["nodo:nodo1"] and "201" in fallos


@pytest.mark.parametrize("pct,no_mirado", [("exit 1", True), ("echo VMID; echo '201 running x'", False), (None, False)])
def test_por_ssh_un_pct_list_que_falla_tampoco_pasa_por_no_tener_ninguno(tmp_path, pct, no_mirado):
    if pct:
        (tmp_path / "pct").write_text(f"#!/bin/sh\n{pct}\n")
        (tmp_path / "pct").chmod(0o755)

    def correr(n, orden, entrada, tiempo):
        if orden != "sh -s":
            return subprocess.CompletedProcess([], 0, "", "")
        return subprocess.run(["sh", "-s"], input=entrada, capture_output=True, text=True,
                              env={"PATH": f"{tmp_path}:/usr/bin:/bin"})
    cosecha, sin_mirar = copias.cosechar(correr, tiempo_ct=5, lista_nodos=["nodo1"])
    assert any("pct list falló" in s for s in sin_mirar) == no_mirado
    assert ("CT201" in [u for u, _ in cosecha]) == (pct is not None and not no_mirado)


# ── S4a-03 · se compara la ruta declarada, no solo la máquina ───────────────
def _con_destino(nodo, destino, resto=""):
    nodo.mapa.write_text(f"services:\n  token:\n    destinos: [{destino}]\n{resto}")


def _copia(nodo, rel):
    f = pathlib.Path(nodo.b.p(rel))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"TOKEN={VIEJO}\n")
    return f


def test_una_copia_en_otro_fichero_de_la_misma_maquina_no_esta_declarada(nodo):
    _con_destino(nodo, f"{{ct: 201, var: TOKEN, fichero: {nodo.env}}}")
    assert nodo.buscar()[0] == 0
    otra = _copia(nodo, "opt/otro/.env")
    rc, salida = nodo.buscar()
    assert rc == 1 and salida.count("NO DECLARADO") == 1 and f"CT201:{otra}" in salida
    assert f"el mapa declara: 201:{nodo.env}" in salida


def test_las_copias_que_deja_la_boveda_no_ponen_la_busqueda_en_rojo(nodo):
    _con_destino(nodo, f"{{ct: 201, var: TOKEN, fichero: {nodo.env}}}")
    _copia(nodo, "opt/app/.env.bak-20261224-101010")
    assert nodo.buscar()[0] == 0
    _copia(nodo, "opt/app/.env.bak-a-mano")
    rc, salida = nodo.buscar()
    assert rc == 1 and ".env.bak-a-mano" in salida and "101010" not in salida


def test_un_destino_sin_fichero_es_el_env_de_su_programa(nodo):
    otra = _copia(nodo, "opt/otro/.env")
    programas = ("despliegues:\n  otro: {ct: 201, secundario: true, env: %s}\n  app: {ct: 201, env: %s}\n"
                 % (otra, nodo.env))
    _con_destino(nodo, "{ct: 201, var: TOKEN, servicio: app}, {ct: 201, var: TOKEN, servicio: otro}", programas)
    assert nodo.buscar()[0] == 0
    for destino, falta in (("{ct: 201, var: TOKEN, servicio: otro}", nodo.env), ("{ct: 201, var: TOKEN}", otra)):
        _con_destino(nodo, destino, programas)                 # sin servicio: el del principal
        rc, salida = nodo.buscar()
        assert rc == 1 and salida.count("NO DECLARADO") == 1 and f"CT201:{falta}" in salida


def test_el_origen_no_es_un_destino(nodo):
    nodo.mapa.write_text("services: {token: {origen: {ct: 201, clave: TOKEN}, destinos: []}}\n")
    rc, salida = nodo.buscar()
    assert rc == 1 and "el mapa declara: nada" in salida


@pytest.mark.parametrize("donde,destino,por", [
    ("docker:abc123", {"ruta": "/opt/app/.env", "var": True}, "contenedor"),
    ("docker:abc123", {"ruta": "/opt/app/clave.pem", "var": False}, ""),
    ("/opt/nc/html/config/config.php", {"ruta": "/var/www/html/config/config.php"}, "volumen"),
    ("/opt/nc/conf/config.php", {"ruta": "/var/www/html/config/config.php"}, ""),
    ("/opt/nc/conf/config.php", {"ruta": "/var/www/html/config/config.php", "dentro": True}, "volumen"),
    ("/opt/nc/html/config/config.php", {"ruta": "config.php (clave mail_smtppassword)"}, "manual"),
    ("/opt/nc/otro.php", {"ruta": "config.php (clave mail_smtppassword)"}, ""),
    ("/opt/x/.env", {"ruta": ""}, "")])
def test_que_cuenta_como_el_sitio_declarado(donde, destino, por):
    d = {"var": False, "dentro": False, **destino}
    assert copias.destino_de(donde, [d], {donde}) == por
    assert copias.destino_de(donde, [], {donde}) == ""


def test_con_la_ruta_declarada_a_la_vista_otra_igual_en_otra_carpeta_es_una_copia():
    d = {"ruta": "/opt/app/.env", "var": True, "dentro": False}
    assert copias.destino_de("/srv/app/.env", [d], {"/srv/app/.env"}) == "volumen"
    assert copias.destino_de("/srv/app/.env", [d], {"/srv/app/.env", "/opt/app/.env"}) == ""


def test_por_ssh_tambien_se_mira_en_que_fichero_esta(nodo, monkeypatch):
    _con_destino(nodo, "{ct: 201, var: TOKEN, fichero: /opt/app/.env}")
    ficheros = [f"TOKEN={VIEJO}\n#F:/opt/app/.env\nTOKEN={VIEJO}"]

    def correr(n, orden, entrada, tiempo):
        return subprocess.CompletedProcess([], 0, "##CTS 201\n" if orden == "sh -s" else "\n".join(ficheros) + "\n", "")
    monkeypatch.setattr(copias, "_transporte_orden", lambda: None)
    monkeypatch.setattr(copias, "nodos", lambda d: ["nodo1"])
    monkeypatch.setattr(copias, "_ssh", correr)
    assert nodo.buscar()[0] == 0
    ficheros.append(f"#F:/opt/otro/.env\nTOKEN={VIEJO}")
    rc, salida = nodo.buscar()
    assert rc == 1 and "CT201:/opt/otro/.env" in salida and salida.count("NO DECLARADO") == 1


# ── S4b-06 · la prueba funcional no manda el valor a cualquier sitio ────────
@pytest.fixture
def servicio():
    """Un servidor HTTP que apunta lo que recibe. -> ("127.0.0.1:puerto", [(ruta, cabeceras)])."""
    vistos = []

    class Recibe(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            vistos.append((self.path, dict(self.headers)))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    s = http.server.HTTPServer(("127.0.0.1", 0), Recibe)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{s.server_port}", vistos
    s.shutdown()


def _prueba(**campos):
    return {"prueba_funcional": {"tipo": "http", "espera": 200, **campos}}


def test_la_prueba_buena_llega_y_dice_a_que_maquina(datos, servicio, capsys):
    donde, vistos = servicio
    assert rot.prueba_funcional(_prueba(url=f"http://{donde}/v1?k={{}}", cabecera="X-Clave: {}"), "un-valor") is True
    assert vistos == [("/v1?k=un-valor", vistos[0][1])] and vistos[0][1]["X-Clave"] == "un-valor"
    assert f"en http://{donde}" in capsys.readouterr().out


@pytest.mark.parametrize("campos", [
    {"url": "file:///etc/hostname"}, {"url": "ftp://DONDE/{}"}, {"url": "gopher://DONDE/{}"}, {"url": "DONDE/{}"},
    {"url": ""}, {"url": "http:///sin-maquina"}, {"url": "http://api.ejemplo.org@DONDE/{}"},
    {"url": "http://{}.DONDE/"}, {"url": "http://DONDE\\@api.ejemplo.org/{}"}, {"url": "http://DONDE /{}"},
    {"url": "http://DONDE/", "cabecera": "@FICHERO"}, {"url": "http://DONDE/", "cabeceras_extra": ["@FICHERO"]},
    {"url": "http://DONDE/", "cabecera": "{}"}])
def test_una_prueba_rara_no_manda_nada(datos, servicio, tmp_path, capsys, campos):
    donde, vistos = servicio
    f = tmp_path / "de-esta-maquina"
    f.write_text("X-Local: contenido-de-un-fichero\n")

    def poner(v):
        return [poner(x) for x in v] if isinstance(v, list) else v.replace("DONDE", donde).replace("FICHERO", str(f))
    assert rot.prueba_funcional(_prueba(**{k: poner(v) for k, v in campos.items()}), f"@{f}") is False
    assert vistos == [] and "contenido-de-un-fichero" not in capsys.readouterr().out


def test_las_llaves_de_la_url_no_la_multiplican(datos, servicio):
    donde, vistos = servicio
    assert rot.prueba_funcional(_prueba(url=f"http://{donde}/{{uno,dos}}?k={{}}"), "v{1,2}[3-4]") is True
    assert [r for r, _ in vistos] == ["/{uno,dos}?k=v{1,2}[3-4]"]


def test_el_ensayo_dice_a_donde_va_el_valor_y_se_niega_si_no_puede_ser(rotacion):
    d = rotacion.d
    mapa = (d.raiz / "ops/vault-mapa.yaml").read_text()

    def con(url):
        (d.raiz / "ops/vault-mapa.yaml").write_text(mapa.replace(
            "  app_token:\n", f"  app_token:\n    prueba_funcional: {{tipo: http, url: '{url}', espera: 200}}\n", 1))
        rc = boveda_cli.rotar("app_token", False, "prueba")
        return rc, rotacion.capsys.readouterr().out
    rc, salida = con("https://api.ejemplo.org/v1?k={}")
    assert rc == 0 and "se manda el valor de ahora y el nuevo a https://api.ejemplo.org/v1" in salida
    rc, salida = con("file:///etc/{}")
    assert rc == 1 and "http:// o https://" in salida


def test_la_web_ensena_a_donde_va_el_valor_antes_de_simular_y_de_rotar(abierto, doble):
    url = "https://api.ejemplo.org/v1?k={}"
    mapa = yaml.safe_load(doble.texto_mapa)
    nombre = next(n for n, e in mapa["services"].items() if e.get("rotacion") == "interna")
    mapa["services"][nombre]["prueba_funcional"] = {"tipo": "http", "url": url, "espera": 200}
    doble.texto_mapa = yaml.safe_dump(mapa, allow_unicode=True, sort_keys=False)
    assert url in abierto.get(f"/secretos/{nombre}/rotar").get_data(as_text=True)
    abierto.post(f"/secretos/{nombre}/copias")
    html = abierto.post(f"/secretos/{nombre}/rotar/ensayo").get_data(as_text=True)
    assert "Rotar de verdad" in html and url in html
