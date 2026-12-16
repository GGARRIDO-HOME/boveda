"""0.7.0: `instalar.sh --frente proxy|local` deja la web lista sin Tailscale (BOVEDA_FRENTE, BOVEDA_URL y la puerta de
usuario y contraseña). Con --prefijo y sin ningún `tailscale` en el PATH: si el instalador lo llamara, fallaría."""
import pathlib

import pytest

from test_ayudante_instalar import repo_firmado  # noqa: F401  (fixture: checkout con v0.3.0 firmada)
from test_instalador import correr


def _instalar(repo, x, *extra):
    return correr("--version", "v0.3.0", "--firmantes", str(repo["fijar"]), "--prefijo", str(x), *extra,
                  script=repo["script"])


def _lineas(x: pathlib.Path, nombre: str) -> list:
    return [l for l in (x / "etc/boveda/boveda.env").read_text().splitlines() if l.startswith(nombre + "=")]


def test_proxy_escribe_frente_url_y_acceso(repo_firmado, tmp_path):
    x = tmp_path / "p"
    r = _instalar(repo_firmado, x, "--frente", "proxy", "--url", "https://boveda.ejemplo.org")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _lineas(x, "BOVEDA_FRENTE") == ["BOVEDA_FRENTE=proxy"]
    assert _lineas(x, "BOVEDA_URL") == ["BOVEDA_URL=https://boveda.ejemplo.org"]
    assert _lineas(x, "BOVEDA_ACCESO") == ["BOVEDA_ACCESO=clave"]


def test_repetir_no_duplica_y_cambia_la_url(repo_firmado, tmp_path):
    x = tmp_path / "p"
    assert _instalar(repo_firmado, x, "--frente", "proxy", "--url", "https://boveda.ejemplo.org").returncode == 0
    r = _instalar(repo_firmado, x, "--frente", "proxy", "--url", "https://otra.ejemplo.org")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _lineas(x, "BOVEDA_URL") == ["BOVEDA_URL=https://otra.ejemplo.org"]
    assert len(_lineas(x, "BOVEDA_FRENTE")) == 1 and len(_lineas(x, "BOVEDA_ACCESO")) == 1


def test_local_pone_localhost_por_defecto(repo_firmado, tmp_path):
    x = tmp_path / "p"
    r = _instalar(repo_firmado, x, "--frente", "local")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _lineas(x, "BOVEDA_URL") == ["BOVEDA_URL=http://localhost:8470"]
    assert _lineas(x, "BOVEDA_FRENTE") == ["BOVEDA_FRENTE=local"]


@pytest.mark.parametrize("extra,motivo", [
    (["--frente", "proxy"], "--url https://"),
    (["--frente", "proxy", "--url", "http://boveda.ejemplo.org"], "--url https://"),
    (["--frente", "proxy", "--url", "https://10.0.0.1"], "sin ruta ni IP"),
    (["--frente", "proxy", "--url", "https://boveda.ejemplo.org/web"], "sin ruta ni IP"),
    (["--frente", "proxy", "--url", "https://x.org\nBOVEDA_ACCESO=tailscale"], "sin ruta ni IP"),
    (["--frente", "local", "--url", "https://boveda.ejemplo.org"], "localhost"),
    (["--frente", "internet"], "tailscale, proxy o local"),
    (["--frente", "proxy", "--url", "https://boveda.ejemplo.org", "--tailscale"], "no va con"),
    (["--url", "https://boveda.ejemplo.org"], "solo va con"),
])
def test_opciones_que_no_valen(repo_firmado, tmp_path, extra, motivo):
    x = tmp_path / "p"
    r = _instalar(repo_firmado, x, *extra)
    assert r.returncode != 0 and motivo in r.stderr, r.stderr
    assert not (x / "etc/boveda/boveda.env").exists(), "falla antes de tocar nada"


def test_comprobar_no_escribe(repo_firmado, tmp_path):
    x = tmp_path / "p"
    r = _instalar(repo_firmado, x, "--frente", "local", "--comprobar")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "haría: BOVEDA_FRENTE=local" in r.stdout
