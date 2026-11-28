"""Arranque: un solo proceso con hilos, purgador de sesiones y `boveda-demo`."""
import os
import pathlib
import subprocess
import sys
import time

import pytest

from boveda import servidor


def test_waitress_un_proceso_con_hilos(monkeypatch, tmp_path, desbloqueo_simulado):
    from boveda.motor.doble import MotorDoble
    llamadas = []
    monkeypatch.setattr("waitress.serve", lambda app, **kw: llamadas.append((app, kw)))
    monkeypatch.setattr("boveda.app.create_app.__defaults__", (None, MotorDoble(), None))
    monkeypatch.setenv("BOVEDA_ESTADO", str(tmp_path / "estado"))
    monkeypatch.setenv("BOVEDA_IDENTIDAD", str(tmp_path / "i.age"))
    monkeypatch.delenv("BOVEDA_LOGINS", raising=False)
    monkeypatch.setenv("BOVEDA_SIN_TAILSCALE", "1")
    monkeypatch.setenv("BOVEDA_MODO", "taller")
    monkeypatch.setenv("BOVEDA_ESCUCHA", "127.0.0.1")
    volcable = []
    monkeypatch.setattr(servidor, "no_volcable", lambda: volcable.append(1) or True)
    assert servidor.main([]) == 0
    assert volcable, "main tiene que marcar el proceso como no volcable"
    (app, kw), = llamadas
    assert kw["host"] == "127.0.0.1" and kw["threads"] >= 2
    assert "workers" not in kw and "processes" not in kw
    assert oct((tmp_path / "estado").stat().st_mode & 0o777) == "0o700"


def test_falta_identidad(monkeypatch, tmp_path):
    monkeypatch.delenv("BOVEDA_IDENTIDAD", raising=False)
    monkeypatch.delenv("BOVEDA_LOGINS", raising=False)
    monkeypatch.setenv("BOVEDA_ESTADO", str(tmp_path))
    assert servidor.main([]) == 2


def test_purgador_borra_identidades_caducadas(app, abierto, reloj):
    ses = app.extensions["boveda"]["sesiones"]
    s = ses.todas()[0]
    ident = s.identidad
    reloj.avanzar(20 * 60)
    hilo = servidor._purgador(app, cada=0.05)
    for _ in range(100):
        if s.identidad is None:
            break
        time.sleep(0.02)
    assert hilo.daemon and s.identidad is None and set(ident) == {0}


@pytest.mark.contrato
def test_boveda_demo_monta_y_dice_la_frase(tmp_path):
    raiz = pathlib.Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, "-m", "boveda.demo", "--motor", os.environ["BOVEDA_MOTOR_REAL"],
                        "--dir", str(tmp_path / "d"), "--solo-montar"], capture_output=True, text=True,
                       cwd=raiz, env={**os.environ, "PYTHONPATH": str(raiz)}, timeout=120)
    assert r.returncode == 0, r.stderr
    frase = (tmp_path / "d" / "frase-demo").read_text().strip()
    assert f"Frase de la identidad DE JUGUETE (solo demostración): {frase}" in r.stdout
    assert "127.0.0.1:8471" in r.stdout
    assert (tmp_path / "d" / "estado" / "motor-anclado").exists()


def test_no_volcable_quita_dumpable():
    # En un proceso aparte: PR_GET_DUMPABLE (3) tiene que dar 0 después.
    codigo = ("import ctypes; from boveda import servidor; assert servidor.no_volcable(); "
              "libc = ctypes.CDLL(None); print(libc.prctl(3, 0, 0, 0, 0))")
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": str(pathlib.Path(__file__).resolve().parent.parent)})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "0"


def test_demo_no_copia_lo_que_no_esta_versionado(tmp_path):
    """En la máquina del orquestador de agentes el checkout de las herramientas de antes puede tener un
    services/<svc>/.env real sin versionar: la demo no se lo lleva."""
    from boveda import demo
    motor = tmp_path / "motor"
    (motor / "ops").mkdir(parents=True)
    (motor / "services" / "x").mkdir(parents=True)
    (motor / "ops" / "vault-poner.py").write_text("print('x')\n")
    (motor / "services" / "x" / ".env.template").write_text("A=${SECRET:a}\n")
    subprocess.run(["git", "-C", str(motor), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(motor), "add", "-A"], check=True)
    (motor / "services" / "x" / ".env").write_text("A=MARCA_REAL_SIN_VERSIONAR\n")
    (motor / "ops" / "operador.key").write_text("MARCA_REAL_SIN_VERSIONAR\n")
    repo = tmp_path / "repo"
    demo._copiar_motor(motor, repo)
    assert (repo / "ops" / "vault-poner.py").exists()
    assert (repo / "services" / "x" / ".env.template").exists()
    assert not (repo / "services" / "x" / ".env").exists()
    assert not (repo / "ops" / "operador.key").exists()
    # Y sin git, con la lista de exclusión:
    import shutil
    shutil.rmtree(motor / ".git")
    repo2 = tmp_path / "repo2"
    demo._copiar_motor(motor, repo2)
    assert (repo2 / "services" / "x" / ".env.template").exists()
    assert not (repo2 / "services" / "x" / ".env").exists()
    assert not (repo2 / "ops" / "operador.key").exists()



def test_no_arranca_sin_logins_de_tailscale(monkeypatch, tmp_path, capsys):
    # Con la marca de «instalada» puesta y BOVEDA_ACCESO=tailscale: sin logins no arranca (como siempre).
    # Con BOVEDA_ACCESO=clave (el defecto sin logins desde la 0.4) sí arranca: test_040_acceso.py.
    marca = tmp_path / "instalada"
    marca.write_text("ok")
    monkeypatch.setenv("BOVEDA_ACCESO", "tailscale")
    monkeypatch.setenv("BOVEDA_MARCA_INSTALADA", str(marca))
    monkeypatch.delenv("BOVEDA_LOGINS", raising=False)
    monkeypatch.delenv("BOVEDA_SIN_TAILSCALE", raising=False)
    monkeypatch.setenv("BOVEDA_ESTADO", str(tmp_path))
    monkeypatch.setenv("BOVEDA_IDENTIDAD", str(tmp_path / "i.age"))
    llamado = []
    monkeypatch.setattr("waitress.serve", lambda *a, **k: llamado.append(1))
    assert servidor.main([]) == 2 and not llamado
    assert "BOVEDA_LOGINS" in capsys.readouterr().err


def test_sin_marca_arranca_en_modo_instalacion_sin_logins(monkeypatch, tmp_path):
    """docs/INSTALADOR-WEB.md §3: producción sin la marca arranca sin BOVEDA_LOGINS, solo para el asistente."""
    monkeypatch.setenv("BOVEDA_MARCA_INSTALADA", str(tmp_path / "no-existe"))
    monkeypatch.delenv("BOVEDA_LOGINS", raising=False)
    monkeypatch.delenv("BOVEDA_SIN_TAILSCALE", raising=False)
    monkeypatch.setenv("BOVEDA_ESTADO", str(tmp_path))
    monkeypatch.setenv("BOVEDA_IDENTIDAD", str(tmp_path / "i.age"))
    monkeypatch.setenv("BOVEDA_MOTOR", str(tmp_path / "motor"))
    llamado = []
    monkeypatch.setattr("waitress.serve", lambda *a, **k: llamado.append(1))
    assert servidor.main([]) == 0 and llamado


# ── Barrido de entregas (encargo 8, MEDIA 6) ──
def test_la_pasada_del_hilo_barre_con_contexto_de_app(monkeypatch, app):
    import flask
    import boveda.app as A
    vistos = []
    monkeypatch.setattr(A, "_barrido_seguro", lambda todas: vistos.append((todas, flask.has_app_context())))
    servidor._pasada(app)
    assert vistos == [(False, True)]


def test_cancelar_entrega_no_cierra_la_operacion_si_el_motor_no_la_destruye(app, monkeypatch):
    import boveda.app as A
    from boveda.motor import ErrorMotor
    ruta = "/dev/shm/boveda-0123456789ab"
    with app.app_context():
        diario = app.extensions["boveda"]["diario"]
        op = diario.abrir("entregar", "-", [ruta], "test")
        monkeypatch.setattr(app.extensions["boveda"]["motor"], "derivada_cancelar",
                            lambda r: (_ for _ in ()).throw(ErrorMotor("no se pudo")))
        A._cancelar_entrega({"ruta": ruta, "op": op})
        assert op in diario.abiertas()
        assert "no cancelada" in diario.abiertas()[op]["hechos"].get("barrido", "")
        monkeypatch.undo()
        A._cancelar_entrega({"ruta": ruta, "op": op})
        assert op not in diario.abiertas()
