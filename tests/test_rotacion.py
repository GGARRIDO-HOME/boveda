"""Ensayo de la rotación de claves (docs/ROTACION.md), con claves desechables y sin ningún nodo real.

Tres partes:

1. Clave de firma de la configuración de los nodos (`boveda/nodos_config.py` y el verbo `configurar`):
   el nodo fija un firmante; la rotación lo cambia; lo firmado con la clave vieja deja de valer; el contador
   (`serie`) no retrocede. El cambio del firmante se hace a mano en el nodo, porque `instalar_nodo.py` se niega a
   cambiar un firmante fijado: esta prueba lo confirma y ensaya el paso manual que describe ROTACION.md.

2. Firmante de las versiones: un `allowed_signers` con dos claves (principal y reserva). `instalar.sh --prefijo`
   acepta una etiqueta firmada por cualquiera de las dos, rechaza una ajena, y deja de aceptar las de la principal
   cuando se quita de ese fichero (la revocación en la consola de cada instalación).

3. Clave SSH de los nodos: `instalar_nodo.py` añade la clave nueva pero NO retira la vieja. Se fija así, con su
   prueba, para que el procedimiento de retirada sea explícito.

Valores inventados. Ningún nodo, ninguna cuenta y ninguna clave reales. Las rutas van bajo `tmp_path`.
"""
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile

import pytest

from boveda import nodos_config as NC
from boveda.conectores import instalar_nodo as IN
from boveda.conectores import orden_forzada as of

RAIZ = pathlib.Path(__file__).resolve().parent.parent
INSTALAR = RAIZ / "empaquetado" / "instalar.sh"
NODO = "nodo-a"
IP = "192.0.2.10"
DEPS = "import flask, yaml, pyrage, waitress, bcrypt"


# ── utilidades compartidas con la firma de los nodos ───────────────────────────────────────────────────

def keygen(directorio: pathlib.Path, nombre: str) -> pathlib.Path:
    ruta = directorio / nombre
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(ruta)], check=True)
    return ruta


def firmar(clave: pathlib.Path, contenido: bytes, directorio: pathlib.Path) -> bytes:
    """Firma como la bóveda: `ssh-keygen -Y sign` con el espacio de nombres de la orden."""
    fd, ruta = tempfile.mkstemp(dir=directorio, prefix="msg-")
    with os.fdopen(fd, "wb") as f:
        f.write(contenido)
    subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(clave), "-n", of.ESPACIO_FIRMA, ruta],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    return pathlib.Path(ruta + ".sig").read_bytes()


def texto(c: dict) -> bytes:
    return (json.dumps(c, indent=2, sort_keys=True) + "\n").encode("utf-8")


def envoltorio(contenido: bytes, firma: bytes) -> bytes:
    return json.dumps({"contenido": contenido.decode("utf-8"), "firma": firma.decode("utf-8")}).encode()


def linea_firmante(pub: pathlib.Path) -> str:
    """Una línea de firmante para el nodo (principal `boveda-nodos`, sin comentario de namespaces)."""
    tipo, blob = pub.read_text().split()[:2]
    return f"{of.PRINCIPAL_FIRMA} {tipo} {blob}\n"


# ── el nodo: instalado con el instalador, en un directorio temporal ───────────────────────────────────

@pytest.fixture
def nodo(tmp_path):
    raiz = tmp_path / "nodo"
    raiz.mkdir()
    (tmp_path / "r" / "app").mkdir(parents=True)
    clave_ssh = keygen(tmp_path, "ssh-boveda")
    k1 = keygen(tmp_path, "firma-1")
    pub_ssh = tmp_path / "ssh-boveda.pub"
    pub_k1 = tmp_path / "firma-1.pub"
    assert IN.main(["--raiz", str(raiz), "--nodo", NODO, "--clave-pub", str(pub_ssh),
                    "--firmante-pub", str(pub_k1), "--ip-boveda", IP, "--ct", "201",
                    "--raices", str(tmp_path / "r"), "--raices-nodo", str(tmp_path / "r")]) == 0
    cfg = raiz / "etc/boveda/orden-forzada.json"
    registro = tmp_path / "r" / "registro.log"
    cfg.write_bytes(texto({"version": 1, "serie": 0, "nodo": NODO, "registro": str(registro), "cts": {},
                           "nodo_ficheros": {}}))
    estado = tmp_path / "estado"
    estado.mkdir()
    return {"tmp": tmp_path, "raiz": raiz, "cfg": cfg, "registro": registro, "estado": estado,
            "firmante": raiz / "etc/boveda/orden-forzada-firmante", "k1": k1, "pub_k1": pub_k1,
            "pub_ssh": pub_ssh, "clave_ssh": clave_ssh}


def cfg_nueva(n, serie: int) -> bytes:
    ruta = str(n["tmp"] / "r/app/.env")
    return texto({"version": 1, "serie": serie, "nodo": NODO, "registro": str(n["registro"]),
                  "cts": {"201": {"ficheros": {ruta: "0600"}, "directorios_compose": [], "unidades": [],
                                  "contenedores": {}, "postgres": {}}}, "nodo_ficheros": {}})


def configurar(n, contenido: bytes, firma: bytes):
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": "configurar nodo"}, stdin=io.BytesIO(envoltorio(contenido, firma)),
                 stdout=out, stderr=err, argv=[str(n["cfg"])])
    return rc, err.getvalue()


# ── 1. clave de firma de la configuración de los nodos ───────────────────────────────────────────────

def test_instalar_nodo_se_niega_a_cambiar_el_firmante_fijado(nodo):
    """Hallazgo fijado: la rotación NO se puede hacer con instalar_nodo.py. Se rechaza en la misma pasada,
    sin tocar nada. El cambio del firmante es un paso manual (ver el test siguiente)."""
    k2 = keygen(nodo["tmp"], "firma-2")
    antes = nodo["firmante"].read_bytes()
    rc = IN.main(["--raiz", str(nodo["raiz"]), "--nodo", NODO, "--clave-pub", str(nodo["pub_ssh"]),
                  "--firmante-pub", str(k2.with_suffix(".pub")), "--ip-boveda", IP, "--ct", "201",
                  "--raices", str(nodo["tmp"] / "r"), "--raices-nodo", str(nodo["tmp"] / "r")])
    assert rc == 2
    assert nodo["firmante"].read_bytes() == antes


def test_rotacion_de_la_clave_de_firma_del_nodo(nodo):
    """ROTACIÓN.md, paso «cambio del firmante del nodo», ensayado: el contador sigue, lo firmado con la clave
    vieja deja de valer aunque su serie sea mayor, y lo firmado con la nueva se acepta."""
    estado = nodo["estado"]
    s1 = NC.serie_siguiente(estado, NODO)                       # la serie que ya tiene el nodo
    rc, err = configurar(nodo, cfg_nueva(nodo, s1), firmar(nodo["k1"], cfg_nueva(nodo, s1), nodo["tmp"]))
    assert rc == of.OK, err

    # El paso manual (consola del nodo, root): sustituir la línea del firmante por la de la clave nueva.
    k2 = keygen(nodo["tmp"], "firma-2")
    nodo["firmante"].write_text(linea_firmante(k2.with_suffix(".pub")))

    s_vieja = s1 + 10
    rc, err = configurar(nodo, cfg_nueva(nodo, s_vieja),
                         firmar(nodo["k1"], cfg_nueva(nodo, s_vieja), nodo["tmp"]))
    assert rc == of.RECHAZO and "firma no válida" in err, "lo firmado con la clave vieja no vale tras la rotación"

    s2 = NC.serie_siguiente(estado, NODO)                       # la bóveda sigue con su contador
    assert s2 > s1, "la serie no retrocede al rotar: el estado sigue"
    rc, err = configurar(nodo, cfg_nueva(nodo, s2), firmar(k2, cfg_nueva(nodo, s2), nodo["tmp"]))
    assert rc == of.OK, err


def test_solape_con_dos_firmantes_en_el_nodo(nodo):
    """Durante el solape, el fichero del nodo tiene las dos claves (una línea por clave, mismo principal):
    `ssh-keygen -Y verify` acepta lo firmado por cualquiera. Quitar la vieja corta su acceso."""
    k2 = keygen(nodo["tmp"], "firma-2")
    nodo["firmante"].write_text(linea_firmante(nodo["pub_k1"]) + linea_firmante(k2.with_suffix(".pub")))
    base = NC.serie_siguiente(nodo["estado"], NODO)
    rc, err = configurar(nodo, cfg_nueva(nodo, base), firmar(nodo["k1"], cfg_nueva(nodo, base), nodo["tmp"]))
    assert rc == of.OK, err
    rc, err = configurar(nodo, cfg_nueva(nodo, base + 1), firmar(k2, cfg_nueva(nodo, base + 1), nodo["tmp"]))
    assert rc == of.OK, err
    # Se quita la clave vieja del fichero del nodo (paso manual) y lo firmado con ella se rechaza.
    nodo["firmante"].write_text(linea_firmante(k2.with_suffix(".pub")))
    rc, err = configurar(nodo, cfg_nueva(nodo, base + 2), firmar(nodo["k1"], cfg_nueva(nodo, base + 2), nodo["tmp"]))
    assert rc == of.RECHAZO and "firma no válida" in err


def test_serie_del_estado_avanza_y_la_consulta_no_la_gasta(tmp_path):
    estado = tmp_path / "estado"
    a = NC.serie_siguiente(estado, NODO, ahora_ms=1_800_000_000_000)
    b = NC.serie_siguiente(estado, NODO, ahora_ms=1_700_000_000_000)   # el reloj va atrasado: sigue subiendo
    assert (a, b) == (1_800_000_000_000, 1_800_000_000_001)
    previsto = NC.serie_siguiente(estado, NODO, guardar=False, ahora_ms=1_700_000_000_000)
    assert previsto == NC.serie_siguiente(estado, NODO, guardar=False, ahora_ms=1_700_000_000_000)
    assert NC.serie_siguiente(estado, NODO, ahora_ms=1_700_000_000_000) == previsto


def test_sin_estado_con_el_reloj_bien_la_serie_sube(tmp_path):
    estado = tmp_path / "estado"
    NC.serie_siguiente(estado, NODO, ahora_ms=1_800_000_000_000)
    (estado / NC.SERIES).unlink()
    assert NC.serie_siguiente(estado, NODO, ahora_ms=1_900_000_000_000) == 1_900_000_000_000


def test_sin_estado_y_con_el_reloj_atrasado_la_serie_puede_bajar(tmp_path):
    """Hallazgo fijado. ORDEN-FORZADA.md dice que la serie «sigue creciendo» si se pierde el estado O si el reloj
    retrocede. Cada cosa por separado es cierta; las dos a la vez no. El nodo acepta solo una serie mayor que la
    instalada: esta serie quedaría rechazada hasta que el reloj pase de la última. Es un bloqueo, no una brecha."""
    estado = tmp_path / "estado"
    ultima = NC.serie_siguiente(estado, NODO, ahora_ms=1_800_000_000_000)
    (estado / NC.SERIES).unlink()
    nueva = NC.serie_siguiente(estado, NODO, ahora_ms=1_700_000_000_000)
    assert nueva < ultima


# ── 2. firmante de las versiones: dos claves en allowed_signers, con el instalador en --prefijo ─────────

def _python3_con_sistema(sitio: str) -> dict:
    carpeta = pathlib.Path(tempfile.mkdtemp(prefix="boveda-python3-"))
    (carpeta / "python3").write_text(
        "#!/bin/sh\n"
        'while [ "$1" = "-I" ] || [ "$1" = "-B" ]; do shift; done\n'
        'if [ "$1" = "-m" ] && [ "$2" = "venv" ] && [ "$3" = "--system-site-packages" ]; then\n'
        f'  "{sys.executable}" -m venv "$4" || exit 1\n'
        f'  printf "%s\\n" "{sitio}" > "$4/lib/$(ls "$4/lib")/site-packages/sistema.pth"\n'
        "  exit 0\n"
        "fi\n"
        f'exec "{sys.executable}" "$@"\n')
    (carpeta / "python3").chmod(0o755)
    return {"PATH": f"{carpeta}{os.pathsep}{os.environ.get('PATH', '')}"}


def _entorno_python() -> dict:
    """Como test_instalador.py: si el python3 del PATH es un venv, el instalador usa un python3 de prueba."""
    sonda = "import sys; assert sys.prefix == sys.base_prefix; " + DEPS
    if subprocess.run(["python3", "-c", sonda], capture_output=True).returncode == 0:
        return {}
    return _python3_con_sistema(sysconfig.get_paths()["purelib"])


ENTORNO_PY3 = _entorno_python()


def correr_instalador(*args, script, env=None):
    e = {**os.environ, **ENTORNO_PY3, **(env or {})}
    return subprocess.run(["bash", str(script), *args], capture_output=True, text=True, env=e, timeout=300)


def _clave_ssh(carpeta: pathlib.Path, nombre: str) -> pathlib.Path:
    k = carpeta / nombre
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(k)], check=True)
    return k


def _linea_allowed(pub: pathlib.Path, nombre: str) -> str:
    return f'{nombre}@prueba namespaces="git" {pub.read_text().strip()}\n'


@pytest.fixture
def repo_tres_firmantes(tmp_path):
    """Un checkout de prueba con tres etiquetas v0.2.x firmadas: la v0.2.0 por la principal (A), la v0.2.1 por la
    reserva (B) y la v0.2.2 por una clave ajena (C). Ninguna es la de la bóveda real."""
    claves = tmp_path / "claves"
    claves.mkdir()
    a = _clave_ssh(claves, "principal")
    b = _clave_ssh(claves, "reserva")
    c = _clave_ssh(claves, "ajena")
    repo = tmp_path / "repo"
    repo.mkdir()
    for nombre in ("boveda", "empaquetado", "pyproject.toml", "requirements.lock"):
        src = RAIZ / nombre
        if src.is_dir():
            shutil.copytree(src, repo / nombre, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
        else:
            shutil.copy(src, repo / nombre)
    git = ["git", "-C", str(repo), "-c", "user.name=prueba", "-c", "user.email=prueba@ejemplo.invalido"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "versión de prueba"], check=True)
    for version, clave in (("v0.2.0", a), ("v0.2.1", b), ("v0.2.2", c)):
        subprocess.run([*git, "-c", "gpg.format=ssh", "-c", f"user.signingkey={clave}.pub",
                        "tag", "-s", version, "-m", "prueba"], check=True)
    return {"repo": repo, "script": repo / "empaquetado" / "instalar.sh", "a": a, "b": b, "claves": claves}


def test_dos_claves_en_allowed_signers_aceptan_las_etiquetas_de_cualquiera(repo_tres_firmantes, tmp_path):
    r = repo_tres_firmantes
    x = tmp_path / "p"
    fijar = r["claves"] / "dos"
    fijar.write_text(_linea_allowed(r["a"].with_suffix(".pub"), "principal")
                     + _linea_allowed(r["b"].with_suffix(".pub"), "reserva"))
    ok_a = correr_instalador("--version", "v0.2.0", "--firmantes", str(fijar), "--prefijo", str(x), script=r["script"])
    assert ok_a.returncode == 0, ok_a.stdout + ok_a.stderr
    # Sin --firmantes: el instalador usa el fijado (así es en la consola de cada instalación).
    ok_b = correr_instalador("--version", "v0.2.1", "--prefijo", str(x), script=r["script"])
    assert ok_b.returncode == 0, ok_b.stdout + ok_b.stderr
    assert "Good \"git\" signature" in (x / "opt/boveda/versiones/v0.2.1/VERIFICADO").read_text()


def test_etiqueta_de_una_clave_ajena_no_pasa_con_dos_firmantes(repo_tres_firmantes, tmp_path):
    r = repo_tres_firmantes
    x = tmp_path / "p"
    fijar = r["claves"] / "dos"
    fijar.write_text(_linea_allowed(r["a"].with_suffix(".pub"), "principal")
                     + _linea_allowed(r["b"].with_suffix(".pub"), "reserva"))
    res = correr_instalador("--version", "v0.2.2", "--firmantes", str(fijar), "--prefijo", str(x), script=r["script"])
    assert res.returncode != 0 and "no está firmada por ningún firmante" in res.stderr
    assert not (x / "opt/boveda/versiones").exists()


def test_quitar_la_principal_del_fijado_revoca_sus_etiquetas(repo_tres_firmantes, tmp_path):
    """Revocación en la consola: se quita la principal de /etc/boveda/allowed_signers de la instalación. Una
    etiqueta suya ya no se instala ni se reinstala; la de la reserva sigue valiendo."""
    r = repo_tres_firmantes
    x = tmp_path / "p"
    fijar = r["claves"] / "dos"
    fijar.write_text(_linea_allowed(r["a"].with_suffix(".pub"), "principal")
                     + _linea_allowed(r["b"].with_suffix(".pub"), "reserva"))
    assert correr_instalador("--version", "v0.2.0", "--firmantes", str(fijar), "--prefijo", str(x),
                             script=r["script"]).returncode == 0
    fijado = x / "etc/boveda/allowed_signers"
    fijado.write_text(_linea_allowed(r["b"].with_suffix(".pub"), "reserva"))      # el paso manual, en la consola
    res = correr_instalador("--version", "v0.2.0", "--prefijo", str(x), script=r["script"])
    assert res.returncode != 0 and "no está firmada por ningún firmante" in res.stderr
    ok = correr_instalador("--version", "v0.2.1", "--prefijo", str(x), script=r["script"])
    assert ok.returncode == 0, ok.stdout + ok.stderr


# ── 3. clave SSH de los nodos: lo que el instalador hace y lo que no ─────────────────────────────────

def test_instalar_nodo_con_clave_ssh_nueva_no_retira_la_vieja(nodo):
    """Hallazgo fijado. Una clave SSH nueva se añade con su línea `command=` y la vieja se queda. Retirarla es
    un paso manual en el nodo (ROTACION.md). El instalador solo toca la línea de la clave que instala."""
    ssh2 = _clave_ssh(nodo["tmp"], "ssh-nueva")
    rc = IN.main(["--raiz", str(nodo["raiz"]), "--nodo", NODO, "--clave-pub", str(ssh2.with_suffix(".pub")),
                  "--ip-boveda", IP, "--ct", "201", "--raices", str(nodo["tmp"] / "r")])
    assert rc == 0
    ak = (nodo["raiz"] / "root/.ssh/authorized_keys").read_text()
    vieja = nodo["pub_ssh"].read_text().split()[1]
    nueva = ssh2.with_suffix(".pub").read_text().split()[1]
    assert vieja in ak and nueva in ak
    assert ak.count("command=") == 2
