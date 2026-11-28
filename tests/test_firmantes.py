"""La clave de firma publicada (empaquetado/allowed_signers) y su huella en el README tienen que coincidir.

Quien instala compara la huella que enseña `git verify-tag` con la del README (docs/instalar/*.md)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
FIRMANTES = RAIZ / "empaquetado" / "allowed_signers"


def _lineas():
    return [l for l in FIRMANTES.read_text().splitlines() if l.strip() and not l.lstrip().startswith("#")]


def test_hay_una_sola_clave_y_es_ssh_para_git():
    lineas = _lineas()
    assert len(lineas) == 1
    nombre, opciones, tipo, clave, *_ = lineas[0].split()
    assert nombre == "firma-boveda" and "@" not in nombre      # una etiqueta, nunca un correo
    assert opciones == 'namespaces="git"'
    assert tipo.startswith(("ssh-ed25519", "sk-ssh-ed25519"))
    assert re.fullmatch(r"[A-Za-z0-9+/=]+", clave)


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="sin ssh-keygen")
def test_la_huella_del_readme_es_la_del_fichero(tmp_path):
    _, _, tipo, clave, *_ = _lineas()[0].split()
    pub = tmp_path / "firma.pub"
    pub.write_text(f"{tipo} {clave}\n")
    salida = subprocess.run(["ssh-keygen", "-lf", str(pub)], capture_output=True, text=True, check=True).stdout
    huella = re.search(r"SHA256:[A-Za-z0-9+/]+", salida).group(0)
    readme = (RAIZ / "README.md").read_text()
    seccion = readme.split("## La firma de las versiones", 1)[1].split("\n## ", 1)[0]
    assert huella in seccion
    for guia in ("ordenador", "servidor", "proxmox"):
        assert huella in (RAIZ / "docs" / "instalar" / f"{guia}.md").read_text(), guia
