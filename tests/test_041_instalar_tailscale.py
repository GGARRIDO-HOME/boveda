"""0.4.1: `instalar.sh --tailscale` (la ruta B de docs/INSTALAR.md sin órdenes de Tailscale a mano) y la clave SSH de
nodos que el instalador genera si falta. Con --prefijo y un `tailscale` de prueba en el PATH: nada toca la red."""
import json
import os
import pathlib

import pytest

from test_ayudante_instalar import repo_firmado  # noqa: F401  (fixture: checkout con v0.3.0 firmada)
from test_instalador import _ENV_PY3, correr

DNS = "boveda.prueba.ts.net"
PROXY = "http://127.0.0.1:8470"


def _tailscale(carpeta: pathlib.Path, *, aprobado=False, serve=False, funnel=False, up_falla=False,
              dns=DNS, tun=True) -> pathlib.Path:
    """Un `tailscale` de prueba con estado en ficheros: `up` lo pone en Running y `serve` apunta la web."""
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "estado").write_text("Running" if aprobado else "NeedsLogin")
    web = {"Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": PROXY}}}}}
    (carpeta / "serve.json").write_text(json.dumps(web if serve else {}))
    (carpeta / "funnel.json").write_text(json.dumps({"AllowFunnel": {f"{DNS}:443": True}} if funnel else {}))
    guion = carpeta / "tailscale"
    guion.write_text(f"""#!/bin/sh
d="{carpeta}"
echo "$*" >> "$d/diario"
case "$*" in
  "status --json") printf '{{"BackendState": "%s", "TUN": {"true" if tun else "false"}, "Self": {{"DNSName": "{dns}."}}}}' "$(cat "$d/estado")" ;;
  "serve status --json") cat "$d/serve.json" ;;
  "funnel status --json") cat "$d/funnel.json" ;;
  "serve --bg --https=443 {PROXY}") printf '%s' '{json.dumps(web)}' > "$d/serve.json" ;;
  up\\ *) echo "To authenticate, visit: https://login.tailscale.com/a/prueba" >&2
         {"exit 1" if up_falla else 'echo Running > "$d/estado"'} ;;
  *) echo "tailscale de prueba: $*" >&2; exit 9 ;;
esac
""")
    guion.chmod(0o755)
    return carpeta


def _instalar(repo, x, ts=None, *extra):
    env = {"PATH": f"{ts}:{_ENV_PY3.get('PATH', os.environ['PATH'])}"} if ts else None
    return correr("--version", "v0.3.0", "--firmantes", str(repo["fijar"]), "--prefijo", str(x), *extra,
                  env=env, script=repo["script"])


def _diario(ts: pathlib.Path) -> list:
    d = ts / "diario"
    return d.read_text().splitlines() if d.exists() else []


def _env(x: pathlib.Path) -> str:
    return (x / "etc/boveda/boveda.env").read_text()


def test_tailscale_aprueba_sirve_y_escribe_la_url(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts")
    x = tmp_path / "p"
    r = _instalar(repo_firmado, x, ts, "--tailscale")
    assert r.returncode == 0, r.stdout + r.stderr
    diario = _diario(ts)
    assert "up --hostname=boveda --accept-dns=false --timeout=10m" in diario, "el DNS del equipo se queda como estaba"
    assert f"serve --bg --https=443 {PROXY}" in diario
    assert not any("funnel" in l and "status" not in l for l in diario), "nunca se pide funnel"
    assert f"BOVEDA_URL=https://{DNS}\n" in _env(x)
    assert "Tailscale aprobado." in r.stdout and "sin funnel" in r.stdout
    assert "login.tailscale.com/a/prueba" in r.stdout + r.stderr, "el enlace de aprobación llega a la terminal"


def test_tailscale_ya_hecho_no_repite_nada_ni_duplica_la_url(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts", aprobado=True, serve=True)
    x = tmp_path / "p"
    assert _instalar(repo_firmado, x, ts, "--tailscale").returncode == 0
    r = _instalar(repo_firmado, x, ts, "--tailscale")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [l for l in _diario(ts) if l.startswith(("up ", "serve --bg"))]
    assert [l for l in _env(x).splitlines() if l.startswith("BOVEDA_URL=")] == [f"BOVEDA_URL=https://{DNS}"]
    assert "Tailscale ya estaba aprobado." in r.stdout


def test_una_url_que_ya_existe_no_se_cambia(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts", aprobado=True, serve=True)
    x = tmp_path / "p"
    assert _instalar(repo_firmado, x).returncode == 0
    env = x / "etc/boveda/boveda.env"
    env.write_text(env.read_text() + "BOVEDA_URL=https://mi-nombre.ejemplo.invalido\n")
    assert _instalar(repo_firmado, x, ts, "--tailscale").returncode == 0
    assert "BOVEDA_URL=https://mi-nombre.ejemplo.invalido" in _env(x) and DNS not in _env(x)


def test_hostname_propio(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts")
    r = _instalar(repo_firmado, tmp_path / "p", ts, "--tailscale", "--hostname", "secretos-casa")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "up --hostname=secretos-casa --accept-dns=false --timeout=10m" in _diario(ts)


@pytest.mark.parametrize("nombre", ["Boveda", "-boveda", "bóveda", "a b", "x" * 64, ""])
def test_hostname_raro_se_niega_sin_tocar_nada(repo_firmado, tmp_path, nombre):
    x = tmp_path / "p"
    r = _instalar(repo_firmado, x, None, "--tailscale", "--hostname", nombre)
    assert r.returncode != 0 and "--hostname" in r.stderr
    assert not (x / "opt").exists()


def test_funnel_activo_para_sin_escribir_la_url(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts", aprobado=True, serve=True, funnel=True)
    x = tmp_path / "p"
    r = _instalar(repo_firmado, x, ts, "--tailscale")
    assert r.returncode != 0 and "funnel activo" in r.stderr
    assert not [l for l in _env(x).splitlines() if l.startswith("BOVEDA_URL=")]


def test_aprobacion_fallida_dice_que_se_repita(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts", up_falla=True)
    x = tmp_path / "p"
    r = _instalar(repo_firmado, x, ts, "--tailscale")
    assert r.returncode != 0 and "Repite esta misma orden" in r.stderr
    assert not [l for l in _env(x).splitlines() if l.startswith("BOVEDA_URL=")]
    assert not [l for l in _diario(ts) if l.startswith("serve --bg")]


def test_tailscale_solo_en_produccion_y_desde_la_consola(repo_firmado, tmp_path):
    r = correr("--modo", "taller", "--usuario", "--tailscale", "--prefijo", str(tmp_path / "t"),
               script=repo_firmado["script"])
    assert r.returncode != 0 and "solo vale en producción" in r.stderr
    r = correr("--version", "v0.3.0", "--origen", str(repo_firmado["origen"]), "--firmantes",
               str(repo_firmado["fijar"]), "--prefijo", str(tmp_path / "o"), "--tailscale", script=repo_firmado["script"])
    assert r.returncode != 0 and "no va con --origen" in r.stderr


def test_comprobar_no_llama_a_tailscale(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts")
    r = _instalar(repo_firmado, tmp_path / "p", ts, "--tailscale", "--comprobar")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _diario(ts) == [] and "haría: instalar Tailscale" in r.stdout


def test_sin_la_opcion_no_se_toca_tailscale(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts")
    r = _instalar(repo_firmado, tmp_path / "p", ts)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _diario(ts) == []


def test_clave_de_nodos_se_crea_una_vez(repo_firmado, tmp_path):
    x = tmp_path / "p"
    assert _instalar(repo_firmado, x).returncode == 0
    clave = x / "var/lib/boveda/.ssh/id_ed25519_nodos"
    pub = clave.with_suffix(".pub")
    assert clave.is_file() and pub.read_text().startswith("ssh-ed25519 ") and "boveda-nodos" in pub.read_text()
    assert (clave.stat().st_mode & 0o777) == 0o600 and (clave.parent.stat().st_mode & 0o777) == 0o700
    antes = pub.read_text()
    r = _instalar(repo_firmado, x)
    assert r.returncode == 0 and pub.read_text() == antes and "Clave SSH de nodos creada" not in r.stdout


def test_desde_el_ayudante_no_se_crea_la_clave(repo_firmado, tmp_path):
    x = tmp_path / "p"
    r = correr("--version", "v0.3.0", "--origen", str(repo_firmado["origen"]), "--firmantes",
               str(repo_firmado["fijar"]), "--prefijo", str(x), script=repo_firmado["script"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (x / "var/lib/boveda/.ssh/id_ed25519_nodos").exists()


def test_un_nombre_dns_raro_no_se_escribe(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts", aprobado=True, serve=True, dns="mal_nombre.ts.net")
    x = tmp_path / "p"
    r = _instalar(repo_firmado, x, ts, "--tailscale")
    assert r.returncode != 0 and "no sé el nombre de este equipo" in r.stderr
    assert not [l for l in _env(x).splitlines() if l.startswith("BOVEDA_URL=")]


# ── 0.5.7: en espacio de usuario el canal de agentes no puede abrir: el instalador lo dice ──
def test_tailscale_en_userspace_avisa_del_canal_de_agentes(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts", tun=False)
    r = _instalar(repo_firmado, tmp_path / "p", ts, "--tailscale")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "modo userspace" in r.stdout and "canal de agentes" in r.stdout and "Tailscale con TUN" in r.stdout
    assert "NO abrirá" not in r.stdout, "sin canal configurado, el aviso es solo informativo"


def test_tailscale_en_userspace_con_canal_configurado_lo_dice_claro(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts", tun=False)
    x = tmp_path / "p"
    assert _instalar(repo_firmado, x).returncode == 0
    env = x / "etc/boveda/boveda.env"
    env.write_text(env.read_text() + "BOVEDA_AGENTES_NODOS=tag:agentes\nBOVEDA_AGENTES_ESCUCHA=100.64.1.2:8472\n")
    r = _instalar(repo_firmado, x, ts, "--tailscale")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "BOVEDA_AGENTES_ESCUCHA" in r.stdout and "NO abrirá" in r.stdout


def test_tailscale_con_tun_no_avisa(repo_firmado, tmp_path):
    ts = _tailscale(tmp_path / "ts", tun=True)
    r = _instalar(repo_firmado, tmp_path / "p", ts, "--tailscale")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "userspace" not in r.stdout + r.stderr
