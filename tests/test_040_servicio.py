"""0.4 · fase 5: `boveda servicio`, la bóveda personal como servicio del usuario (systemd --user, launchd o a mano).
systemctl y launchctl son falsos: apuntan lo que se les pide."""
import os
import plistlib
import stat
import subprocess

import pytest

from boveda import servicio as SV
from boveda.cli import main as cli


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    casa = tmp_path / "casa"
    casa.mkdir()
    binarios = tmp_path / "bin"
    binarios.mkdir()
    rastro = tmp_path / "rastro"
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("PATH", f"{binarios}:/usr/bin:/bin:/mnt/c/Program Files/App")
    web = tmp_path / "venv" / "boveda-web"
    web.parent.mkdir()
    web.write_text("#!/bin/sh\n")
    web.chmod(0o755)
    monkeypatch.setattr(SV, "ejecutable", lambda: str(web))
    # Las pruebas no arrancan la web: por defecto «responde». Las de 0.5.5 cambian esto donde hace falta.
    monkeypatch.setattr(SV, "web_responde", lambda puerto, segundos=20.0: True)
    antes = {k: v for k, v in os.environ.items() if k.startswith("BOVEDA_")}
    yield casa, binarios, rastro, web
    # cargar_env_personal escribe en os.environ (es su trabajo): lo que dejó no puede llegar a otras pruebas.
    for k in [k for k in os.environ if k.startswith("BOVEDA_")]:
        if k not in antes:
            del os.environ[k]
    os.environ.update(antes)


def falso(binarios, rastro, nombre, rc=0):
    f = binarios / nombre
    f.write_text(f'#!/bin/sh\necho "{nombre} $*" >> "{rastro}"\nexit {rc}\n')
    f.chmod(0o755)


def test_systemd(entorno, monkeypatch):
    casa, binarios, rastro, web = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl")
    assert cli(["servicio", "instalar", "--url", "http://localhost:8470"]) == 0
    env = casa / ".config/boveda/boveda.env"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    texto = env.read_text()
    assert "BOVEDA_MODO=personal" in texto and "BOVEDA_URL=http://localhost:8470" in texto
    assert "Program Files" not in texto                     # el PATH de Windows (WSL) no cabe en un .env
    unidad = (casa / ".config/systemd/user/boveda.service").read_text()
    assert f"ExecStart={web}" in unidad and f"EnvironmentFile={env}" in unidad and "LimitCORE=0" in unidad
    llamadas = rastro.read_text()
    assert "systemctl --user daemon-reload" in llamadas and "systemctl --user enable --now boveda.service" in llamadas


def test_el_env_que_ya_existe_no_se_toca(entorno, monkeypatch):
    casa, binarios, rastro, _ = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl")
    env = casa / ".config/boveda/boveda.env"
    env.parent.mkdir(parents=True)
    env.write_text("BOVEDA_MODO=personal\nBOVEDA_PUERTO=9000\n")
    assert cli(["servicio", "instalar"]) == 0
    assert env.read_text() == "BOVEDA_MODO=personal\nBOVEDA_PUERTO=9000\n"


def test_comprobar_no_cambia_nada(entorno, monkeypatch):
    casa, binarios, rastro, _ = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl")
    assert cli(["servicio", "instalar", "--comprobar"]) == 0
    assert not (casa / ".config").exists()
    assert "enable" not in rastro.read_text()               # solo la pregunta de si hay systemd de usuario


def test_launchd(entorno, monkeypatch):
    casa, binarios, rastro, web = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Darwin")
    falso(binarios, rastro, "launchctl")
    assert cli(["servicio", "instalar"]) == 0
    plist = plistlib.loads((casa / "Library/LaunchAgents/org.boveda.web.plist").read_bytes())
    env = casa / ".config/boveda/boveda.env"
    assert plist["ProgramArguments"] == ["/bin/sh", "-c", 'set -a; . "$1"; exec "$2"', "sh", str(env), str(web)]
    assert plist["Label"] == "org.boveda.web" and plist["Umask"] == 0o077
    assert f"launchctl bootstrap gui/{os.getuid()}" in rastro.read_text()


def test_sin_systemd_ni_launchd_dice_como_arrancarla(entorno, monkeypatch, capsys):
    casa, binarios, rastro, web = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl", rc=1)              # «Failed to connect to bus»: WSL sin systemd
    assert cli(["servicio", "instalar"]) == 0
    out = capsys.readouterr().out
    assert "no instalo ningún servicio" in out and str(web) in out
    assert not (casa / ".config/systemd").exists()


def test_el_env_se_puede_cargar_con_sh(entorno, monkeypatch):
    casa, binarios, rastro, _ = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl")
    cli(["servicio", "instalar", "--puerto", "8471"])
    env = casa / ".config/boveda/boveda.env"
    r = subprocess.run(["sh", "-c", 'set -a; . "$1"; echo "$BOVEDA_MODO $BOVEDA_PUERTO"', "sh", str(env)],
                       capture_output=True, text=True)
    assert r.stdout.strip() == "personal 8471"


def test_quitar_deja_configuracion(entorno, monkeypatch):
    casa, binarios, rastro, _ = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl")
    cli(["servicio", "instalar"])
    assert cli(["servicio", "quitar"]) == 0
    assert not (casa / ".config/systemd/user/boveda.service").exists()
    assert (casa / ".config/boveda/boveda.env").exists()


@pytest.mark.parametrize("args", [["--puerto", "80"], ["--url", "http://10.20.30.2:8470"], ["--url", "ftp://x"]])
def test_argumentos_malos(entorno, args):
    assert cli(["servicio", "instalar", *args]) == 2


def test_la_consola_usa_la_configuracion_del_servicio(entorno, monkeypatch, capsys):
    casa, binarios, rastro, _ = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl")
    cli(["servicio", "instalar", "--puerto", "8471"])
    for k in [k for k in os.environ if k.startswith("BOVEDA_")]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("BOVEDA_ESTADO", str(casa / "estado"))      # lo del entorno manda sobre el fichero
    assert cli(["acceso", "enlace", "ana"]) == 0
    assert "http://127.0.0.1:8471/acceso/enlace?t=" in capsys.readouterr().out
    assert (casa / "estado" / "acceso.json").exists()


def test_con_boveda_modo_no_se_carga(entorno, monkeypatch):
    casa, *_ = entorno
    env = casa / ".config/boveda/boveda.env"
    env.parent.mkdir(parents=True)
    env.write_text("BOVEDA_PUERTO=9999\n")
    monkeypatch.setenv("BOVEDA_MODO", "produccion")
    monkeypatch.delenv("BOVEDA_PUERTO", raising=False)
    assert not SV.cargar_env_personal() and "BOVEDA_PUERTO" not in os.environ


# ── 0.5.5: lo que sacó la prueba en WSL (puerto 8470 ocupado por un programa de Windows) ──────────────────────
def test_si_la_web_no_responde_no_dice_hecho(entorno, monkeypatch, capsys):
    casa, binarios, rastro, _ = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl")
    pedidos = []
    monkeypatch.setattr(SV, "web_responde", lambda puerto, segundos=20.0: pedidos.append(puerto) or False)
    assert cli(["servicio", "instalar", "--puerto", "8471"]) == 1
    salida = capsys.readouterr()
    assert pedidos == [8471]
    assert "Hecho" not in salida.out and "no responde en http://127.0.0.1:8471/" in salida.err
    assert "ss -ltnp | grep 8471" in salida.err


def test_puerto_distinto_del_env_que_ya_existe_no_se_ignora(entorno, monkeypatch, capsys):
    casa, binarios, rastro, _ = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl")
    env = casa / ".config/boveda/boveda.env"
    env.parent.mkdir(parents=True)
    env.write_text("BOVEDA_MODO=personal\nBOVEDA_PUERTO=8470\nBOVEDA_URL=http://localhost:8470\n")
    assert cli(["servicio", "instalar", "--puerto", "8471", "--url", "http://localhost:8471"]) == 2
    err = capsys.readouterr().err
    assert "--puerto 8471, pero boveda.env tiene BOVEDA_PUERTO=8470" in err
    assert "--url http://localhost:8471, pero boveda.env tiene BOVEDA_URL=http://localhost:8470" in err
    assert not rastro.exists() or "enable" not in rastro.read_text()      # no se instala nada
    assert env.read_text().endswith("BOVEDA_URL=http://localhost:8470\n")


def test_mismo_puerto_que_el_env_sigue_valiendo(entorno, monkeypatch):
    casa, binarios, rastro, _ = entorno
    monkeypatch.setattr(SV.platform, "system", lambda: "Linux")
    falso(binarios, rastro, "systemctl")
    env = casa / ".config/boveda/boveda.env"
    env.parent.mkdir(parents=True)
    env.write_text("BOVEDA_MODO=personal\nBOVEDA_PUERTO=8471\n")
    assert cli(["servicio", "instalar", "--puerto", "8471"]) == 0


def test_escucha_mira_que_el_puerto_sea_del_proceso_del_servicio():
    import socket
    import sys
    # Un hijo escucha en un puerto, acepta una conexión y luego cierra la escucha (queda solo la conexión establecida).
    hijo = subprocess.Popen([sys.executable, "-c", (
        "import socket,sys\n"
        "s=socket.socket(); s.bind(('127.0.0.1',0)); s.listen()\n"
        "print(s.getsockname()[1], flush=True)\n"
        "c,_=s.accept(); sys.stdin.readline(); s.close()\n"
        "print('cerrada', flush=True); sys.stdin.readline()\n")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    propio = socket.socket()
    propio.bind(("127.0.0.1", 0))
    propio.listen()
    try:
        puerto_hijo = int(hijo.stdout.readline())
        cliente = socket.create_connection(("127.0.0.1", puerto_hijo))
        assert SV.escucha(hijo.pid, puerto_hijo) is True
        # Este proceso tiene sockets (su escucha y el cliente), pero el puerto es del hijo: no es «el servicio».
        assert SV.escucha(os.getpid(), puerto_hijo) is False
        assert SV.escucha(os.getpid(), propio.getsockname()[1]) is True
        assert SV.escucha(0, puerto_hijo) is False                              # servicio parado
        hijo.stdin.write("\n")
        hijo.stdin.flush()
        assert hijo.stdout.readline().strip() == "cerrada"
        # Al hijo le queda la conexión establecida en ese puerto, pero ya no escucha.
        assert SV.escucha(hijo.pid, puerto_hijo) is False
        cliente.close()
    finally:
        propio.close()
        hijo.kill()
        hijo.wait()
