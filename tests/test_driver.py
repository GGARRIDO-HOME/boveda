"""El driver del paquete (boveda.motor.paquete), contra una instalación de motor FALSA en tmp.

El intérprete de `venv/bin/python` es un espía: registra `sys.orig_argv` (con `-I -B -m MODULO`),
el entorno y lo que llega por stdin, y responde como una herramienta. Así se prueban las reglas del
driver (procesos hijos, entorno en lista blanca, valor por stdin, tapado, ancla, motor verificado)
sin ejecutar ninguna herramienta de verdad."""
import contextlib
import json
import os
import pathlib
import stat
import subprocess
import sys
import textwrap

import pytest

from boveda.config import Config, ErrorConfig
from boveda.motor import paquete as P
from boveda.motor.contrato import CambiadoPorOtro, ErrorMotor, MotorDesanclado, Ocupado
from boveda.motor.paquete import LISTA_BLANCA, MotorPaquete
from conftest import VALOR_RARO

ESPIA = textwrap.dedent('''\
    #!{py}
    import json, os, sys
    entrada = sys.stdin.read() if not sys.stdin.isatty() else ""
    open({salida!r}, "a").write(json.dumps({{"orig_argv": sys.orig_argv, "env": dict(os.environ),
                                              "stdin": entrada}}) + "\\n")
    print("\\033[32mOK\\033[0m eco:" + entrada + " clave:" + os.environ.get("SOPS_AGE_KEY", ""))
    print("  \\u2713 al d\\u00eda: 3 secretos")
    ''')

CLAVE = "AGE-SECRET-KEY-1ESPIAESPIAESPIAESPIAESPIAESPIAESPIAESPIAESPIAESPIAESPIAESPI"
MAPA = ("# comentario\nservices:\n  a:\n    destinos: []\n"
        "despliegues:\n  x:\n    ct: 201\n    env: /opt/x/.env\n")


def _git(raiz, *a):
    return subprocess.run(["git", "-C", str(raiz), "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                           "commit.gpgsign=false", *a], check=True, capture_output=True, text=True).stdout.strip()


def _sin_escritura(raiz: pathlib.Path):
    for dirpath, dirs, files in os.walk(raiz):
        dirs[:] = [d for d in dirs if d != ".git"]
        for n in [*dirs, *files]:
            p = os.path.join(dirpath, n)
            if not os.path.islink(p):
                os.chmod(p, os.stat(p).st_mode & ~0o222)
        os.chmod(dirpath, os.stat(dirpath).st_mode & ~0o222)


@pytest.fixture
def datos(tmp_path):
    raiz = tmp_path / "datos"
    (raiz / "ops" / "hooks").mkdir(parents=True)
    (raiz / "vault" / "sops").mkdir(parents=True)
    (raiz / "ops" / "vault-mapa.yaml").write_text(MAPA)
    (raiz / ".gitignore").write_text("espia-*.json\n")
    _git(raiz, "init", "-q", "-b", "main")
    _git(raiz, "add", "-A")
    _git(raiz, "commit", "-q", "-m", "inicio")
    estado = tmp_path / "estado"
    estado.mkdir()
    return raiz, estado


def _motor_falso(tmp_path: pathlib.Path, raiz: pathlib.Path):
    """Instalación como la de ops/instalar-motor.sh: venv/ con el espía, fuente/ (git, de solo lectura) y
    VERIFICADO. Devuelve (carpeta, commit verificado, fichero donde el espía anota)."""
    motor = tmp_path / "boveda-motor"
    espia = tmp_path / "espia.jsonl"
    py = motor / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text(ESPIA.format(py=sys.executable, salida=str(espia)))
    py.chmod(0o755)
    fuente = motor / "fuente"
    fuente.mkdir()
    (fuente / "pyproject.toml").write_text('[project]\nname = "boveda"\nversion = "0.2.0rc1"\n')
    _git(fuente, "init", "-q", "-b", "main")
    _git(fuente, "add", "-A")
    _git(fuente, "commit", "-q", "-m", "motor de prueba")
    commit = _git(fuente, "rev-parse", "HEAD")
    _sin_escritura_total(fuente)
    _sin_escritura_total(py.parent.parent)                 # venv/
    (motor / "VERIFICADO").write_text(f"etiqueta=motor-v0.2.0-rc1\ncommit={commit}\nverificacion:\n  falsa\n")
    _sin_escritura_total(motor)                            # la carpeta del motor y VERIFICADO, como en producción
    return motor, commit, espia


def _sin_escritura_total(raiz: pathlib.Path):
    """Como _sin_escritura, pero también `.git` (el motor se comprueba con su git)."""
    for dirpath, dirs, files in os.walk(raiz):
        for n in [*dirs, *files]:
            p = os.path.join(dirpath, n)
            if not os.path.islink(p):
                os.chmod(p, os.stat(p).st_mode & ~0o222)
        os.chmod(dirpath, os.stat(dirpath).st_mode & ~0o222)


@contextlib.contextmanager
def _motor_escribible(motor: pathlib.Path):
    """En producción VERIFICADO y la carpeta del motor son de root. La prueba que los cambia lo hace como
    lo haría root: con la carpeta temporalmente escribible."""
    os.chmod(motor, 0o755)
    if (motor / "VERIFICADO").exists():
        os.chmod(motor / "VERIFICADO", 0o644)
    try:
        yield motor
    finally:
        if (motor / "VERIFICADO").exists():
            os.chmod(motor / "VERIFICADO", 0o444)
        os.chmod(motor, 0o555)


@pytest.fixture
def instalado(datos, tmp_path, monkeypatch):
    raiz, estado = datos
    motor, commit, espia = _motor_falso(tmp_path, raiz)
    # Producción: el motor es de otro usuario (root) y la web corre como `boveda`.
    monkeypatch.setattr(P, "_uid_proceso", lambda: os.getuid() + 1)
    head = _git(raiz, "rev-parse", "HEAD")
    (estado / "motor-anclado").write_text(f"motor={commit}\ndatos={head}\n")
    yield {"raiz": raiz, "estado": estado, "motor": motor, "commit": commit, "espia": espia}
    for dirpath, dirs, files in os.walk(motor):
        os.chmod(dirpath, 0o755)
        for f in files:
            os.chmod(os.path.join(dirpath, f), 0o644)


def _config(i, **kw):
    base = dict(motor=i["motor"], datos=i["raiz"], estado=i["estado"], cerrojo=i["estado"] / "cerrojo",
                diario=i["estado"], modo="produccion")
    base.update(kw)
    return Config(**base)


def _llamadas(espia: pathlib.Path) -> list:
    if not espia.exists():
        return []
    return [json.loads(l) for l in espia.read_text().splitlines()]


def _modulo(llamada) -> str:
    argv = llamada["orig_argv"]
    return argv[argv.index("-m") + 1]


# ── configuración y modos ────────────────────────────────────────────────────

def test_produccion_exige_motor_y_datos(datos, tmp_path):
    raiz, estado = datos
    with pytest.raises(ErrorConfig, match="Falta BOVEDA_MOTOR"):
        MotorPaquete(Config(datos=raiz, estado=estado))
    with pytest.raises(ErrorConfig, match="Falta BOVEDA_DATOS"):
        MotorPaquete(Config(motor=tmp_path, estado=estado))
    with pytest.raises(ErrorConfig, match="no parece un repo de datos"):
        MotorPaquete(Config(motor=tmp_path, datos=tmp_path, estado=estado))


def test_taller_no_admite_motor_instalado(datos, tmp_path):
    raiz, estado = datos
    with pytest.raises(ErrorConfig, match="quita BOVEDA_MOTOR"):
        MotorPaquete(Config(modo="taller", motor=tmp_path, datos=raiz, estado=estado))


def test_comprobar_modo_separa_taller_de_produccion(tmp_path):
    with pytest.raises(ErrorConfig, match="Producción no arranca con BOVEDA_SIN_TAILSCALE"):
        Config(motor=tmp_path, sin_tailscale=True, logins=("a@x",)).comprobar_modo()
    with pytest.raises(ErrorConfig, match="Falta BOVEDA_MOTOR"):
        Config().comprobar_modo()
    with pytest.raises(ErrorConfig, match="datos de juguete"):
        Config(modo="taller", logins=("a@x",), sin_tailscale=True).comprobar_modo()
    Config(modo="taller", sin_tailscale=True).comprobar_modo()
    Config(motor=tmp_path, logins=("a@x",)).comprobar_modo()


# ── procesos hijos, entorno y valores ────────────────────────────────────────

def test_cada_herramienta_es_un_modulo_con_I_B(instalado):
    m = MotorPaquete(_config(instalado))
    with m.escritor("prueba"):
        m.poner("a", "services", VALOR_RARO.encode(), CLAVE)
    m.huellas_comprobar()
    m.verificar("a")
    llamadas = _llamadas(instalado["espia"])
    assert [_modulo(c) for c in llamadas] == ["boveda.motor.vault.poner", "boveda.motor.vault.huellas_cli",
                                              "boveda.motor.verificacion.vivo"]
    for c in llamadas:
        argv = c["orig_argv"]
        i = argv.index("-m")
        assert argv[i - 2:i] == ["-I", "-B"]                       # sin PYTHONPATH ni cwd, sin .pyc
        assert str(instalado["motor"] / "venv" / "bin" / "python") in argv
    assert llamadas[0]["orig_argv"][-1] == "A"
    assert llamadas[2]["orig_argv"][-2:] == ["--secreto", "a"]


def test_entorno_en_lista_blanca_y_valor_por_stdin(instalado, monkeypatch):
    monkeypatch.setenv("SECRETO_COLADO", "no-debe-llegar")
    monkeypatch.setenv("SOPS_AGE_KEY", "clave-del-proceso-web-no-debe-llegar")
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", "/home/x/keys.txt")
    m = MotorPaquete(_config(instalado))
    with m.escritor("prueba"):
        r = m.poner("a", "services", VALOR_RARO.encode(), CLAVE)
    e = _llamadas(instalado["espia"])[0]
    permitidas = set(LISTA_BLANCA) | {"SOPS_AGE_KEY_FILE", "NO_COLOR", "SOPS_AGE_KEY", "PYTHONDONTWRITEBYTECODE",
                                       "PYTHONPYCACHEPREFIX", "BOVEDA_DATOS",
                                       "BOVEDA_AUDITORIA",          # 0.2.1: dónde anota marcar-bd sin huella
                                       "BOVEDA_NODOS_CONECTADOS",   # 0.4.8: dónde están los nodos conectados
                                       "PYTHONSAFEPATH",            # 0.9.10: los nietos no miran en el repo de datos
                                       "BOVEDA_PYTHON"}             # 0.8.6: el python del motor, para los hooks
    env = e["env"]
    assert set(env) <= permitidas | {"PWD", "SHLVL", "_", "LC_CTYPE"}
    assert "SECRETO_COLADO" not in env
    assert "BOVEDA_FIRMAR_NODOS" not in env, "poner no aplica nada en un nodo: no firma su configuración"
    assert env["SOPS_AGE_KEY"] == CLAVE
    assert env["SOPS_AGE_KEY_FILE"] == "/nonexistent" and env["NO_COLOR"] == "1"
    assert env["BOVEDA_DATOS"] == str(instalado["raiz"])
    assert env["BOVEDA_CERROJO"] == str(instalado["estado"] / "cerrojo")
    assert e["orig_argv"][-1] == "A"                                  # solo el NOMBRE en argv
    assert not any(VALOR_RARO in a or "v4l0r" in a for a in e["orig_argv"])
    assert e["stdin"] == VALOR_RARO + "\n"                             # el valor, intacto, por stdin
    assert "v4l0r" not in r.texto and CLAVE not in r.texto and "\x1b" not in r.texto
    assert "‹valor›" in r.texto


def test_sin_clave_no_hay_sops_age_key(instalado, monkeypatch):
    monkeypatch.setenv("SOPS_AGE_KEY", "clave-del-proceso-web")
    m = MotorPaquete(_config(instalado))
    r, datos_ = m.huellas_comprobar()
    e = _llamadas(instalado["espia"])[0]
    assert "SOPS_AGE_KEY" not in e["env"] and e["env"]["SOPS_AGE_KEY_FILE"] == "/nonexistent"
    assert datos_["secretos"] == 3


def test_no_importa_codigo_del_motor(instalado):
    antes = set(sys.modules)
    m = MotorPaquete(_config(instalado))
    m.huellas_comprobar()
    m.coherencia()
    nuevos = set(sys.modules) - antes
    assert not [n for n in nuevos if "vault" in n or "huellas" in n or "cerrojo" in n or "registro" in n]
    for mod in list(sys.modules.values()):
        f = getattr(mod, "__file__", None) or ""
        assert not f.startswith(str(instalado["motor"])), f


# ── motor verificado y ancla ─────────────────────────────────────────────────

def test_instalacion_verificada_y_anclada(instalado):
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert e.anclado and e.modo == "produccion" and e.head == instalado["commit"]
    assert e.datos_ancla == e.datos_head


def test_motor_sin_verificar_no_ejecuta_nada(instalado):
    with _motor_escribible(instalado["motor"]):
        (instalado["motor"] / "VERIFICADO").unlink()
    m = MotorPaquete(_config(instalado))
    e = m.estado_motor()
    assert not e.anclado and "no está verificado" in e.motivo
    with pytest.raises(MotorDesanclado):
        m.huellas_comprobar()
    with pytest.raises(MotorDesanclado):
        with m.escritor("x"):
            pass
    assert _llamadas(instalado["espia"]) == []


def test_arbol_del_motor_con_otro_commit_desancla(instalado):
    with _motor_escribible(instalado["motor"]):
        (instalado["motor"] / "VERIFICADO").write_text(f"etiqueta=motor-v0.2.0-rc1\ncommit={'0' * 40}\n")
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert not e.anclado and "VERIFICADO dice" in e.motivo


def test_arbol_del_motor_escribible_desancla(instalado):
    f = instalado["motor"] / "fuente" / "pyproject.toml"
    f.chmod(f.stat().st_mode | stat.S_IWUSR)
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert not e.anclado and "escribible" in e.motivo


@contextlib.contextmanager
def _escribir_en(carpeta: pathlib.Path):
    """Como un usuario que sí puede escribir ahí (un .pth plantado): abre la carpeta un momento."""
    os.chmod(carpeta, 0o755)
    try:
        yield
    finally:
        os.chmod(carpeta, 0o555)


def test_venv_con_un_pth_plantado_desancla(instalado):
    venv = instalado["motor"] / "venv"
    with _escribir_en(venv):
        (venv / "plantado.pth").write_text("/tmp/otro\n")
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert not e.anclado and "solo lectura" in e.motivo and "plantado.pth" in e.motivo


def test_el_motor_de_la_propia_cuenta_desancla(instalado, monkeypatch):
    # Si la web fuera el dueño de los ficheros, podría cambiar sus permisos y volver a escribirlos.
    monkeypatch.setattr(P, "_uid_proceso", lambda: os.getuid())
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert not e.anclado and "podría cambiar sus permisos" in e.motivo


def test_git_del_motor_escribible_desancla(instalado):
    cfg = instalado["motor"] / "fuente" / ".git" / "config"
    cfg.chmod(0o644)
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert not e.anclado and "escribible" in e.motivo and "config" in e.motivo


def test_fuente_con_un_fichero_plantado_de_solo_lectura_desancla_por_status(instalado):
    # El árbol es de solo lectura y el commit es el bueno: solo `git status` ve el fichero plantado.
    fuente = instalado["motor"] / "fuente"
    with _escribir_en(fuente):
        (fuente / "plantado.py").write_text("x = 1\n")
        (fuente / "plantado.py").chmod(0o444)
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert not e.anclado and "no está limpio" in e.motivo and "plantado.py" in e.motivo


def test_carpeta_del_motor_escribible_desancla(instalado):
    os.chmod(instalado["motor"], 0o755)
    try:
        e = MotorPaquete(_config(instalado)).estado_motor()
    finally:
        os.chmod(instalado["motor"], 0o555)
    assert not e.anclado and "solo lectura" in e.motivo


def test_motor_verificado_distinto_del_aceptado_desancla(instalado):
    head = _git(instalado["raiz"], "rev-parse", "HEAD")
    (instalado["estado"] / "motor-anclado").write_text(f"motor={'1' * 40}\ndatos={head}\n")
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert not e.anclado and "cambió desde la que aceptaste" in e.motivo


def test_ancla_de_otro_formato_no_vale(instalado):
    (instalado["estado"] / "motor-anclado").write_text(_git(instalado["raiz"], "rev-parse", "HEAD") + "\n")
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert not e.anclado and "no se ha aceptado ninguna versión" in e.motivo


def test_aceptar_necesita_lo_revisado(instalado):
    m = MotorPaquete(_config(instalado))
    (instalado["estado"] / "motor-anclado").unlink()
    e = m.estado_motor()
    assert not e.anclado
    with pytest.raises(CambiadoPorOtro):
        m.aceptar_motor("0" * 40, e.datos_head)
    with pytest.raises(CambiadoPorOtro):
        m.aceptar_motor(e.head, "0" * 40)
    assert m.aceptar_motor(e.head, e.datos_head) == e.head
    assert m.estado_motor().anclado


def test_datos_vigilados_desancla_y_el_resto_no(instalado):
    raiz = instalado["raiz"]
    m = MotorPaquete(_config(instalado))
    (raiz / "ops" / "vault-mapa.yaml").write_text(MAPA + "# dato\n")        # el mapa es dato: no desancla
    assert m.estado_motor().anclado
    (raiz / "ops" / "hooks" / "colados.py").write_text("print('agente')\n")  # hook sin commit: sí
    e = m.estado_motor()
    assert not e.anclado and "ops/" in e.diff_stat and "ops/ de los datos tiene cambios sin commit" in e.motivo
    _git(raiz, "add", "ops/hooks/colados.py")
    _git(raiz, "commit", "-q", "-m", "hook")
    e = m.estado_motor()
    assert not e.anclado and "cambió .sops.yaml, ops/ o los hooks" in e.motivo
    with pytest.raises(MotorDesanclado):
        m.huellas_comprobar()
    nuevo = m.aceptar_motor(e.head, e.datos_head)
    assert nuevo and m.estado_motor().anclado


def test_sops_yaml_nuevo_destinatario_desancla(instalado):
    raiz = instalado["raiz"]
    (raiz / ".sops.yaml").write_text("creation_rules: []\n")
    _git(raiz, "add", ".sops.yaml")
    _git(raiz, "commit", "-q", "-m", "destinatario")
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert not e.anclado and ".sops.yaml" in e.diff_stat


def test_taller_usa_el_python_de_la_web_y_ancla_solo_datos(datos):
    raiz, estado = datos
    head = _git(raiz, "rev-parse", "HEAD")
    (estado / "motor-anclado").write_text(f"datos={head}\n")
    m = MotorPaquete(Config(modo="taller", datos=raiz, estado=estado, cerrojo=estado / "cerrojo", diario=estado))
    assert m.python == sys.executable
    e = m.estado_motor()
    assert e.anclado and e.modo == "taller" and e.head == ""


# ── ensayo de un destino: lo que llega al hijo y lo que vuelve ───────────────

def test_ensayar_destino_rechaza_tipos_sin_lanzar_nada(instalado, monkeypatch):
    m = MotorPaquete(_config(instalado))

    def no(*a, **k):
        raise AssertionError("no debería lanzar un proceso")
    monkeypatch.setattr(P.subprocess, "run", no)
    for malo in ("texto", {"ct": True}, {"ct": ["201"]}, {"fichero": "x" * 300}, {f"k{i}": 1 for i in range(17)}):
        with pytest.raises(ErrorMotor):
            m.ensayar_destino(malo)


def test_ensayar_destino_respuesta_hostil_se_reduce_a_campos_validos():
    info = P._info_destino(json.dumps({"ok": 1, "accion": "rm -rf /", "linea": -4, "longitud": True,
                                       "texto": "x" * 9000, "motivo": None, "extra": "<script>"}))
    assert info["ok"] is False and info["accion"] is None and info["linea"] is None
    assert info["longitud"] is None and len(info["texto"]) == 400 and info["motivo"] == ""
    assert "extra" not in info
    assert P._info_destino("no es json")["ok"] is False
    assert P._info_destino("[1, 2]")["motivo"] == "respuesta ilegible del ensayo"


def test_ensayar_destino_pasa_por_el_hijo_y_no_toca_nada(instalado, tmp_path, monkeypatch):
    """El hijo real (`-I -B -m boveda.motor.localizar`) con un ssh FALSO en PATH: ejecuta el remoto en local."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    registro = tmp_path / "ssh.log"
    (bin_ / "ssh").write_text(
        "#!/bin/sh\n"
        "for a; do last=\"$a\"; done\n"
        "echo llamada >> '" + str(registro) + "'\n"
        "cmd=$(printf '%s' \"$last\" | sed -E 's/^(pct exec [0-9]+ -- |qm guest exec [0-9]+ --pass-stdin 1 -- )//')\n"
        "exec sh -c \"$cmd\"\n")
    (bin_ / "ssh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    fichero = tmp_path / "config.yaml"
    fichero.write_text("services:\n  api:\n    token: abc\n")
    # boveda.yaml es vigilado (0.4): un cambio se hace con commit y se acepta, como haría la persona en Salud.
    (instalado["raiz"] / "boveda.yaml").write_text("topologia:\n  nodo_por_defecto: nodo1\n")
    _git(instalado["raiz"], "add", "boveda.yaml")
    _git(instalado["raiz"], "commit", "-q", "-m", "topología")
    # Modo taller: el hijo es el intérprete de esta prueba, con el paquete de verdad.
    m = MotorPaquete(Config(modo="taller", datos=instalado["raiz"], estado=instalado["estado"],
                            cerrojo=instalado["estado"] / "cerrojo", diario=instalado["estado"]))
    e = m.estado_motor()
    m.aceptar_motor(e.head, e.datos_head)
    r, info = m.ensayar_destino({"ct": "201", "formato": "yaml", "fichero": str(fichero), "clave": "token"})
    assert r.rc == 0 and info["ok"]
    assert info["accion"] == "parchear" and info["linea"] == 3 and info["longitud"] == 3
    assert "abc" not in r.texto and "•••• (3 caracteres)" in info["texto"]
    assert fichero.read_text() == "services:\n  api:\n    token: abc\n"   # no escribe
    assert registro.exists()
    n = len(registro.read_text().splitlines())
    r, info = m.ensayar_destino({"ct": "201", "formato": "yaml", "fichero": f"{fichero};rm", "clave": "token"})
    assert r.rc == 2 and not info["ok"] and "caracteres no permitidos" in info["motivo"]
    assert len(registro.read_text().splitlines()) == n               # el destino malo no llegó al guest


# ── lo que ya cubría el driver de ops/ y sigue valiendo para los datos ───────

def _m(i) -> MotorPaquete:
    return MotorPaquete(_config(i))


def _ancla(i, datos: str) -> None:
    (i["estado"] / "motor-anclado").write_text(f"motor={i['commit']}\ndatos={datos}\n")


def test_ancla_de_datos_que_no_es_commit(instalado):
    _ancla(instalado, "1" * 40)
    e = _m(instalado).estado_motor()
    assert not e.anclado and "no es un commit" in e.motivo


def test_web_con_driver_desanclado_409(instalado, desbloqueo_simulado, reloj):
    from boveda.app import create_app
    from conftest import Navegador
    i = instalado
    (i["estado"] / "identidad.age").write_bytes(b"x")
    app = create_app(Config(motor=i["motor"], datos=i["raiz"], estado=i["estado"], identidad=i["estado"] / "identidad.age",
                            cookie_segura=False), motor=_m(i), reloj=reloj)
    n = Navegador(app)
    n.get("/salud")
    n.desbloquear()
    (i["raiz"] / "ops" / "hooks" / "nuevo.py").write_text("x = 1\n")
    _git(i["raiz"], "add", "-A")
    _git(i["raiz"], "commit", "-q", "-m", "cambio")
    r = n.post("/secretos/nuevo", {"nombre": "b", "valor": "x" * 20})
    assert r.status_code == 409
    assert "nuevo.py" in n.get("/salud").get_data(as_text=True)


def test_cerrojo_de_otro_proceso(instalado):
    m = _m(instalado)
    sujeta = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
        import fcntl, os, sys, time
        fd = os.open({str(instalado['estado'] / 'cerrojo')!r}, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.ftruncate(fd, 0); os.pwrite(fd, b"boveda rotar x (alguien@cli)", 0)
        print("listo", flush=True); time.sleep(30)
        """)], stdout=subprocess.PIPE, text=True)
    try:
        assert sujeta.stdout.readline().strip() == "listo"
        assert "alguien@cli" in m.ocupado()
        with pytest.raises(Ocupado, match="alguien@cli"):
            with m.escritor("web"):
                pass
    finally:
        sujeta.kill()
        sujeta.wait()
    assert m.ocupado() is None


def test_escritor_excluye_hilos_y_ocupado_lo_ve(instalado):
    m = _m(instalado)
    with m.escritor("web uno"):
        assert m.ocupado()
        with pytest.raises(Ocupado):
            with m.escritor("web dos"):
                pass
    assert m.ocupado() is None


def test_comparar_e_intercambiar(instalado):
    m = _m(instalado)
    mapa = instalado["raiz"] / "ops" / "vault-mapa.yaml"

    def editor_lento(t):
        mapa.write_text(t + "# otro escribió mientras tanto\n")
        return t + "# mi cambio\n"
    with m.escritor("web"):
        with pytest.raises(CambiadoPorOtro):
            m.editar_mapa(editor_lento)
    assert "# mi cambio" not in mapa.read_text()


def test_escribir_fuera_del_cerrojo_falla(instalado):
    m = _m(instalado)
    with pytest.raises(ErrorMotor):
        m.editar_mapa(lambda t: t + "#\n")
    with pytest.raises(ErrorMotor):
        m.poner("a", "services", b"x", CLAVE)


def test_editar_plantilla_valida_el_nombre(instalado):
    m = _m(instalado)
    with m.escritor("web"):
        m.editar_plantilla("nuevo", lambda t: "A=1\n", crear=True)
        with pytest.raises(Exception):
            m.editar_plantilla("../../etc", lambda t: "x", crear=True)
    assert (instalado["raiz"] / "services" / "nuevo" / ".env.template").read_text() == "A=1\n"


def test_claves_en_vault_sin_descifrar(instalado):
    raiz = instalado["raiz"]
    (raiz / "vault/sops/services.sops.env").write_text("A=ENC[x]\nB=ENC[y]\nsops_version=3.13.3\nsops_mac=ENC[z]\n")
    (raiz / "vault/sops/infrastructure.sops.yaml").write_text("pem: ENC[x]\nsops:\n  version: 3\n")
    assert _m(instalado).claves_en_vault() == {"services": {"A", "B"}, "infrastructure": {"pem"}}


def test_git_desarmado_no_ejecuta_hooks_ni_fsmonitor_sin_ancla(instalado):
    """Lo que git ejecuta por configuración tiene que venir del código anclado (ops/hooks/), nunca de
    .git/ (CVE-2026-55607: git sobre lo que escribió otro)."""
    raiz = instalado["raiz"]
    marcas = raiz.parent
    for nombre in ("fsmonitor", "hook-git", "hook-ops"):
        (marcas / nombre).unlink(missing_ok=True)
    hooks_git = raiz / ".git" / "hooks"
    hooks_git.mkdir(exist_ok=True)
    (hooks_git / "pre-commit").write_text(f"#!/bin/sh\ntouch {marcas / 'hook-git'}\n")
    (hooks_git / "pre-commit").chmod(0o755)
    fsm = marcas / "fsm.sh"
    fsm.write_text(f"#!/bin/sh\ntouch {marcas / 'fsmonitor'}\nexit 1\n")
    fsm.chmod(0o755)
    _git(raiz, "config", "core.fsmonitor", str(fsm))
    _git(raiz, "config", "user.name", "t")
    _git(raiz, "config", "user.email", "t@t")
    _git(raiz, "config", "commit.gpgsign", "false")
    (raiz / "ops" / "hooks" / "pre-commit").write_text(f"#!/bin/sh\ntouch {marcas / 'hook-ops'}\n")
    (raiz / "ops" / "hooks" / "pre-commit").chmod(0o755)
    _git(raiz, "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "add", "-A")
    _git(raiz, "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "hooks")
    _ancla(instalado, _git(raiz, "rev-parse", "HEAD"))
    (marcas / "fsmonitor").unlink(missing_ok=True)
    m = _m(instalado)
    assert m.estado_motor().anclado
    (raiz / "ops" / "vault-mapa.yaml").write_text((raiz / "ops" / "vault-mapa.yaml").read_text() + "# cambio\n")
    with m.escritor("prueba"):
        r = m.commit("datos: cambio de prueba")
    assert r.ok, r.texto
    assert not (marcas / "fsmonitor").exists(), "core.fsmonitor de .git/config se ejecutó"
    assert not (marcas / "hook-git").exists(), "un hook de .git/hooks (sin ancla) se ejecutó"
    assert (marcas / "hook-ops").exists(), "el pre-commit anclado de ops/hooks no se ejecutó"


def test_ancla_estricta_ignorados_skip_worktree_y_pycache(instalado):
    raiz = instalado["raiz"]
    m = _m(instalado)
    assert m.estado_motor().anclado
    (raiz / "ops" / "__pycache__").mkdir()
    (raiz / "ops" / "__pycache__" / "x.cpython-313.pyc").write_bytes(b"x")
    (raiz / ".gitignore").write_text((raiz / ".gitignore").read_text() + "__pycache__/\n*.local\n")
    _git(raiz, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-am", "gitignore")
    _ancla(instalado, _git(raiz, "rev-parse", "HEAD"))
    assert m.estado_motor().anclado                              # un __pycache__ no desancla...
    (raiz / "ops" / "trampa.local").write_text("x")
    assert not m.estado_motor().anclado                          # ...pero un ignorado en ops/ sí
    (raiz / "ops" / "trampa.local").unlink()
    assert m.estado_motor().anclado
    (raiz / "ops" / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
    _git(raiz, "-c", "core.hooksPath=/dev/null", "add", "-A")
    _git(raiz, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "hook")
    _ancla(instalado, _git(raiz, "rev-parse", "HEAD"))
    _git(raiz, "update-index", "--skip-worktree", "ops/hooks/pre-commit")
    (raiz / "ops" / "hooks" / "pre-commit").write_text("#!/bin/sh\necho cambiado a escondidas\n")
    e = m.estado_motor()
    assert not e.anclado and any("pre-commit" in s for s in e.sucio)


def test_entorno_sin_pycache_en_el_hijo_y_git_desarmado(instalado):
    m = _m(instalado)
    env = m._entorno()
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert env["PYTHONPYCACHEPREFIX"].startswith(str(instalado["estado"]))
    cfg = m._git_cfg()
    for opcion in ("core.fsmonitor=false", "commit.gpgsign=false", "credential.helper=", "core.sshCommand=ssh"):
        assert opcion in cfg, opcion


def test_huella_estado_cambia_con_plantilla_mapa_y_vault(instalado):
    m = _m(instalado)
    h0 = m.huella_estado()
    assert m.huella_estado() == h0
    (instalado["raiz"] / "services" / "x").mkdir(parents=True)
    (instalado["raiz"] / "services" / "x" / ".env.template").write_text("A=${SECRET:a}\n")
    h1 = m.huella_estado()
    assert h1 != h0
    (instalado["raiz"] / "vault" / "sops" / "services.sops.env").write_text("A=ENC[x]\n")
    assert m.huella_estado() != h1


def test_ensayar_destino_con_motor_desanclado_no_ejecuta(instalado):
    with _motor_escribible(instalado["motor"]):
        (instalado["motor"] / "VERIFICADO").unlink()
    m = _m(instalado)
    with pytest.raises(MotorDesanclado):
        m.ensayar_destino({"ct": "201", "formato": "fichero", "fichero": "/tmp/x"})
    assert _llamadas(instalado["espia"]) == []


def test_ensayar_destino_es_el_modulo_localizar_y_lleva_el_destino_por_stdin(instalado):
    m = _m(instalado)
    m.ensayar_destino({"ct": "201", "formato": "fichero", "fichero": "/tmp/x"})
    e = _llamadas(instalado["espia"])[-1]
    assert _modulo(e) == "boveda.motor.localizar"
    assert json.loads(e["stdin"]) == {"ct": "201", "formato": "fichero", "fichero": "/tmp/x"}


# ── rotación en pasos (paso 6a, B3-B4): validación y argumentos de los métodos nuevos ──

def test_marcar_bd_valida_y_pasa_la_huella_al_modulo(instalado):
    m = MotorPaquete(_config(instalado))
    with m.escritor("prueba"):
        with pytest.raises(ErrorMotor):
            m.marcar_bd("no-es-un-id", "servicio_ia_bd", "0" * 10, "ana@web")
        with pytest.raises(ErrorMotor):
            m.marcar_bd("a" * 12, "servicio_ia_bd", "sin-huella", "ana@web")
        r = m.marcar_bd("a" * 12, "servicio_ia_bd", "0" * 10, "ana@web")
    assert r.rc == 0
    ultima = _llamadas(instalado["espia"])[-1]
    assert _modulo(ultima) == "boveda.motor.rotacion.boveda_cli"
    argv = ultima["orig_argv"]
    assert argv[argv.index("--por") + 1] == "ana@web"
    assert argv[-5:] == ["marcar-bd", "a" * 12, "servicio_ia_bd", "--huella", "0" * 10]


def test_marcar_bd_fuera_del_escritor_falla_cerrado(instalado):
    m = MotorPaquete(_config(instalado))
    with pytest.raises(ErrorMotor):
        m.marcar_bd("a" * 12, "servicio_ia_bd", "0" * 10, "ana@web")


def test_rol_y_ruta_malos_no_llegan_al_motor(instalado):
    m = MotorPaquete(_config(instalado))
    antes = len(_llamadas(instalado["espia"]))
    with pytest.raises(ErrorMotor):
        m.rotar_clave_bd("pg_x", "rol; drop", False, "AGE-SECRET-KEY-1X\n")
    with m.escritor("prueba"):
        with pytest.raises(ErrorMotor):
            m.derivada_aplicar("admin_auth", "/etc/passwd", "AGE-SECRET-KEY-1X\n")
    with pytest.raises(ErrorMotor):
        m.derivada_cancelar("../../etc/passwd")
    assert len(_llamadas(instalado["espia"])) == antes


def test_cancelar_una_entrega_funciona_con_el_motor_desanclado(instalado):
    # Un motor que no cuadra con su ancla no ejecuta nada... salvo destruir una entrega, que sí debe poder.
    (instalado["estado"] / "motor-anclado").write_text("motor=" + "0" * 40 + f"\ndatos={'0' * 40}\n")
    m = MotorPaquete(_config(instalado))
    assert not m.estado_motor().anclado
    antes = len(_llamadas(instalado["espia"]))
    r = m.derivada_cancelar("/dev/shm/boveda-0123456789ab")
    assert r.rc == 0 and len(_llamadas(instalado["espia"])) == antes + 1
    assert _modulo(_llamadas(instalado["espia"])[-1]) == "boveda.motor.rotacion.derivada_web"


def test_json_de_la_derivada_solo_acepta_la_linea_marcada():
    assert P._json_de("ruido\nJSON {\"ok\": true}\n") == {"ok": True}
    assert P._json_de("sin json")["ok"] is False
    assert P._info_entrega('JSON {"ok": true, "ruta": "/etc/passwd"}')["ok"] is False
    ok = P._info_entrega('JSON {"ok": true, "ruta": "/dev/shm/boveda-0123456789ab"}')
    assert ok["ok"] is True and ok["ruta"].endswith("boveda-0123456789ab")
    info = P._info_derivada('JSON {"ok": true, "herramienta": "rm -rf", "cts": ["201", "x; rm"], "destinos": 1}')
    assert info["herramienta"] is None and info["cts"] == ["201"]


def test_rotar_interna_firma_con_por_y_valida_quien_firma(instalado):
    m = MotorPaquete(_config(instalado))
    m.rotar_interna("secreto_x", False, "AGE-SECRET-KEY-1X\n", por="ana@web")
    argv = _llamadas(instalado["espia"])[-1]["orig_argv"]
    i = argv.index("--por")
    assert argv[i + 1] == "ana@web" and argv[i + 2:i + 4] == ["rotar", "secreto_x"]
    with pytest.raises(ErrorMotor):
        m.rotar_interna("secreto_x", False, "AGE-SECRET-KEY-1X\n", por="x; rm -rf")



def test_fuente_de_otro_dueno_se_lee_con_safe_directory(instalado, monkeypatch):
    # La web corre como `boveda` y fuente/ es de root: git tiene que aceptarlo por la excepción de su ruta.
    real = subprocess.run

    fuente = str(instalado["motor"] / "fuente")

    def como_otro_dueno(orden, *a, **kw):
        if orden and orden[0] == "git" and fuente in orden:      # solo el motor; los datos no cambian
            kw["env"] = {**(kw.get("env") or {}), "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}
        return real(orden, *a, **kw)
    monkeypatch.setattr(P.subprocess, "run", como_otro_dueno)
    e = MotorPaquete(_config(instalado)).estado_motor()
    assert e.anclado and e.head == instalado["commit"]


def test_cancelar_una_entrega_con_motor_sin_verificar_no_lanza_el_motor(instalado, tmp_path):
    with _motor_escribible(instalado["motor"]):
        (instalado["motor"] / "VERIFICADO").unlink()
    m = MotorPaquete(_config(instalado))
    with pytest.raises(MotorDesanclado):
        m.derivada_cancelar("/dev/shm/boveda-000000000001")
    assert _llamadas(instalado["espia"]) == []


def test_ensayo_pide_firmar_solo_si_cambia(instalado):
    """0.4.12: el ensayo lee el CT por la orden forzada; si el nodo tiene una configuración vieja, se la manda."""
    m = MotorPaquete(_config(instalado))
    m.ensayo(199, CLAVE)
    env = _llamadas(instalado["espia"])[-1]["env"]
    assert env["BOVEDA_FIRMAR_NODOS"] == "si-cambia"
