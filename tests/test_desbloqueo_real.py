"""Capa 2: desbloqueo REAL (age-keygen, identidad scrypt con pyrage, `age -d`
de verdad por un pty y `sops` descifrando con SOPS_AGE_KEY). Sin motor real."""
import io
import os
import pathlib
import pty
import select
import shutil
import subprocess
import sys

import pytest

from boveda import crear_identidad, seguridad as S
from boveda.app import create_app
from boveda.config import Config
from boveda.motor.paquete import MotorPaquete
from conftest import VALOR_RARO, Navegador

FRASE_REAL = "una frase real de pruebas, larga"


def revelado(pagina: str) -> str:
    import html
    import re
    m = re.search(r'<div class="revelado"[^>]*>(.*?)</div>', pagina, re.S)
    assert m, "la página no tiene el bloque revelado"
    return html.unescape(m.group(1))
pytestmark = pytest.mark.skipif(not (shutil.which("age") and shutil.which("sops") and shutil.which("age-keygen")),
                                reason="faltan age/sops")


def _age_d(fichero: pathlib.Path, frase: str) -> str:
    """`age -d` pide la frase por la terminal: se le da una (pty)."""
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp("age", ["age", "-d", str(fichero)])
    salida, enviada = b"", False
    while True:
        r, _, _ = select.select([fd], [], [], 20)
        if not r:
            break
        try:
            trozo = os.read(fd, 4096)
        except OSError:
            break
        if not trozo:
            break
        salida += trozo
        if not enviada and b"passphrase" in salida.lower():
            os.write(fd, frase.encode() + b"\n")
            enviada = True
    os.waitpid(pid, 0)
    return salida.decode(errors="replace")


@pytest.fixture(scope="module")
def clave_age(tmp_path_factory):
    d = tmp_path_factory.mktemp("age")
    subprocess.run(["age-keygen", "-o", str(d / "k.txt")], check=True, capture_output=True)
    texto = (d / "k.txt").read_text()
    publica = next(l.split(":", 1)[1].strip() for l in texto.splitlines() if l.startswith("# public key:"))
    return texto, publica


@pytest.fixture(scope="module")
def identidad_cifrada(tmp_path_factory, clave_age):
    destino = tmp_path_factory.mktemp("ident") / "humano.age"
    destino.write_bytes(S.cifrar_identidad(clave_age[0].encode(), FRASE_REAL))
    return destino


def test_crear_identidad_se_abre_con_age(tmp_path, clave_age, monkeypatch, capsys):
    destino = tmp_path / "humano.age"
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(clave_age[0].encode())))
    frases = iter([FRASE_REAL, FRASE_REAL])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(frases))
    assert crear_identidad.main([str(destino)]) == 0
    assert oct(destino.stat().st_mode & 0o777) == "0o600"
    assert destino.read_bytes().startswith(b"age-encryption.org/v1\n-> scrypt ")
    assert FRASE_REAL not in capsys.readouterr().out
    claro = _age_d(destino, FRASE_REAL)
    clave = next(l for l in clave_age[0].splitlines() if l.startswith("AGE-SECRET-KEY-"))
    assert clave in claro
    assert crear_identidad.main([str(destino)]) == 1                 # no pisa


def test_crear_identidad_rechaza_basura(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"esto no es una clave\n")))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": FRASE_REAL)
    assert crear_identidad.main([str(tmp_path / "x.age")]) == 1
    assert not (tmp_path / "x.age").exists()


def test_frases_que_no_coinciden(tmp_path, clave_age, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(clave_age[0].encode())))
    frases = iter([FRASE_REAL, FRASE_REAL + "x"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(frases))
    assert crear_identidad.main([str(tmp_path / "y.age")]) == 1


def test_abrir_identidad_real(identidad_cifrada, clave_age):
    ident = S.abrir_identidad(identidad_cifrada.read_bytes(), FRASE_REAL)
    assert isinstance(ident, bytearray) and bytes(ident).startswith(b"AGE-SECRET-KEY-")
    assert b"# public key" not in ident                                # solo la línea de la clave
    with pytest.raises(S.ContrasenaIncorrecta):
        S.abrir_identidad(identidad_cifrada.read_bytes(), "otra")


@pytest.fixture
def checkout_sops(tmp_path, clave_age):
    """Un checkout mínimo con un vault cifrado de verdad para la clave de juguete."""
    raiz = tmp_path / "repo"
    (raiz / "ops").mkdir(parents=True)
    (raiz / "vault" / "sops").mkdir(parents=True)
    (raiz / "ops" / "vault-mapa.yaml").write_text("services:\n  raro:\n    rotacion: externa\n    destinos: []\n"
                                                  "infrastructure:\n  pem:\n    destinos: []\ndespliegues: {}\n")
    (raiz / ".sops.yaml").write_text(f"creation_rules:\n  - path_regex: vault/sops/.*\n    age: {clave_age[1]}\n")
    f = raiz / "vault" / "sops" / "services.sops.env"
    f.write_text(f"RARO={VALOR_RARO}\n")
    subprocess.run(["sops", "-e", "-i", str(f)], cwd=raiz, check=True, capture_output=True)
    assert "v4l0r" not in f.read_text()
    git = ["git", "-C", str(raiz), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-q", "-m", "x"], check=True)
    head = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    estado = tmp_path / "estado"
    estado.mkdir()
    (estado / "motor-anclado").write_text(f"datos={head}\n")
    return raiz, estado


def test_web_desbloqueo_real_y_revelar_con_sops(checkout_sops, identidad_cifrada, monkeypatch):
    raiz, estado = checkout_sops
    # Ni la clave del proceso ni un fichero de claves por defecto: solo la sesión.
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", "/no/existe")
    cfg = Config(modo="taller", datos=raiz, estado=estado, identidad=identidad_cifrada, cookie_segura=False)
    app = create_app(cfg, motor=MotorPaquete(cfg))
    n = Navegador(app)
    n.get("/salud")
    assert n.desbloquear("mala").status_code == 403
    assert n.desbloquear(FRASE_REAL).status_code == 302
    s = app.extensions["boveda"]["sesiones"].todas()[0]
    assert bytes(s.identidad).startswith(b"AGE-SECRET-KEY-")
    r = n.post("/secretos/raro/revelar", {"frase": FRASE_REAL})
    assert r.status_code == 200
    assert revelado(r.get_data(as_text=True)) == VALOR_RARO          # intacto, byte a byte
    aud = (estado / "auditoria.jsonl").read_text()
    assert "v4l0r" not in aud and '"accion": "revelar"' in aud
    ident = s.identidad
    n.post("/bloquear")
    assert s.identidad is None and set(ident) == {0}
    assert n.post("/secretos/raro/revelar", {"frase": FRASE_REAL}).status_code == 403


def test_sin_sesion_sops_no_descifra(checkout_sops):
    """Lo que hace posible lo anterior es SOPS_AGE_KEY: sin ella, el hijo no abre nada."""
    raiz, estado = checkout_sops
    m = MotorPaquete(Config(modo="taller", datos=raiz, estado=estado))
    with pytest.raises(Exception):
        m.revelar("raro", "services", "")
