"""El servidor del ayudante de verdad: un socket Unix real, SO_PEERCRED, una petición por conexión, tiempo límite,
protocolo, y auditoría sin valores y antes de ejecutar."""
import contextlib
import json
import os
import socket
import threading

import pytest

from ayudante_dobles import LOGINS, Montaje
from boveda import ayudante as A
from boveda import ayudante_protocolo as P

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")


@pytest.fixture
def m(tmp_path):
    return Montaje(tmp_path)


@contextlib.contextmanager
def servidor_en_hilo(ayu: A.Ayudante, ruta):
    if len(str(ruta)) > 100:
        pytest.skip("ruta de socket demasiado larga para AF_UNIX")
    sock = A._socket_de_prueba(str(ruta))
    parar = threading.Event()
    hilo = threading.Thread(target=ayu.bucle, args=(sock, parar), daemon=True)
    hilo.start()
    try:
        yield ruta
    finally:
        parar.set()
        hilo.join(5)
        sock.close()


def hablar(ruta, datos: bytes) -> bytes:
    """Manda los bytes tal cual y lee hasta el primer salto de línea (o hasta que el servidor corte)."""
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(10)
    try:
        c.connect(str(ruta))
        c.sendall(datos)
        buf = b""
        while b"\n" not in buf:
            trozo = c.recv(4096)
            if not trozo:
                break
            buf += trozo
        return buf
    except (ConnectionResetError, BrokenPipeError):
        return b""  # el servidor cortó (con datos sin leer el kernel manda RST; o el envío llega tarde y da EPIPE)  # el servidor cortó con datos sin leer: el kernel manda RST, y eso también es «cortado»
    finally:
        c.close()


def _ruta(tmp_path):
    return tmp_path / "ay.sock"


def _auditoria(m) -> list[dict]:
    return [json.loads(l) for l in m.rutas.log.read_text().splitlines()]


def test_estado_por_el_socket(m, tmp_path):
    ayu = m.ayudante()
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        r = P.decodificar_respuesta(hablar(ruta, P.codificar_peticion("estado")))
    assert r["ok"] is True and r["resultado"]["instalada"] is False
    assert set(r["resultado"]) == {"instalada", "codigo_vigente", "boveda", "tailscale", "frente", "version"}


def test_uid_ajeno_se_corta_sin_leer_la_peticion(m, tmp_path, monkeypatch):
    ayu = m.ayudante(uids_extra=())  # el uid de esta prueba no está en la lista
    leido = []
    original = P.decodificar_peticion
    monkeypatch.setattr(A.P, "decodificar_peticion", lambda l: (leido.append(l), original(l))[1])
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        assert hablar(ruta, P.codificar_peticion("estado")) == b""
    assert leido == [], "un uid ajeno no llega a leer ni a validar"
    assert _auditoria(m)[-1]["resultado"] == "rechazada"


def test_peticion_con_verbo_desconocido_se_contesta_con_error(m, tmp_path):
    ayu = m.ayudante()
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        r = P.decodificar_respuesta(hablar(ruta, b'{"verbo":"sh","args":{}}\n'))
    assert r == {"ok": False, "error": "verbo desconocido"}
    assert _auditoria(m)[-1]["resultado"] == "malformada"


def test_una_linea_demasiado_larga_no_se_lee_entera(m, tmp_path):
    ayu = m.ayudante()
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        r = P.decodificar_respuesta(hablar(ruta, b"x" * (P.MAX_LINEA + 10)))
    assert r["ok"] is False


def test_una_peticion_por_conexion(m, tmp_path):
    """Una segunda línea en la misma conexión no se atiende: la conexión es una petición."""
    ayu = m.ayudante()
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c.settimeout(10)
        c.connect(str(ruta))
        c.sendall(P.codificar_peticion("estado") + P.codificar_peticion("estado"))
        datos = b""
        while True:
            trozo = c.recv(65536)
            if not trozo:
                break
            datos += trozo
        c.close()
    assert datos.count(b"\n") == 1


def test_sin_terminar_la_peticion_el_tiempo_corta(m, tmp_path, monkeypatch):
    monkeypatch.setattr(A, "TIEMPO_LECTURA", 0.3)
    ayu = m.ayudante()
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c.settimeout(5)
        c.connect(str(ruta))
        c.sendall(b'{"verbo":"estado"')  # nunca llega el salto de línea
        assert c.recv(10) == b""
        c.close()
    assert _auditoria(m)[-1]["resultado"] == "tiempo"


def test_el_servidor_sigue_tras_una_peticion_rota(m, tmp_path):
    ayu = m.ayudante()
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        hablar(ruta, b"basura\n")
        r = P.decodificar_respuesta(hablar(ruta, P.codificar_peticion("estado")))
    assert r["ok"] is True


def test_la_auditoria_tiene_nombres_y_nunca_valores(m, tmp_path):
    ayu = m.ayudante()
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        hablar(ruta, P.codificar_peticion("escribir_env", {"BOVEDA_LOGINS": LOGINS}))
    texto = m.rutas.log.read_text()
    assert LOGINS not in texto
    registro = _auditoria(m)[-1]
    assert registro["verbo"] == "escribir_env" and registro["args"] == ["BOVEDA_LOGINS"]
    assert registro["uid"] == os.getuid() and set(registro) == {"fecha", "verbo", "args", "uid", "resultado"}
    assert oct(m.rutas.log.stat().st_mode & 0o777) == "0o600"


def test_sin_auditoria_no_se_ejecuta_nada(m, tmp_path):
    """La constancia va ANTES de la acción: si no se puede escribir, no se reinicia nada."""
    ayu = A.Ayudante(A.Rutas(etc=m.rutas.etc, opt=m.rutas.opt, lib=m.rutas.lib,
                             log=tmp_path / "no-existe" / "registro.jsonl"),
                     prueba=True, uids_extra=(os.getuid(),), ruta_bin=m.ruta_bin)
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        r = P.decodificar_respuesta(hablar(ruta, P.codificar_peticion("reiniciar_boveda")))
    assert r["ok"] is False
    assert m.llamadas("systemctl") == []


def test_un_verbo_que_revienta_no_tumba_el_servidor(m, tmp_path, monkeypatch):
    ayu = m.ayudante()

    def roto(_args):
        raise RuntimeError("fallo a propósito")

    ayu.verbos["estado"] = roto
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        r = P.decodificar_respuesta(hablar(ruta, P.codificar_peticion("estado")))
        assert r == {"ok": False, "error": "error interno: mira el registro del sistema"}
        assert P.decodificar_respuesta(hablar(ruta, P.codificar_peticion("estado")))["ok"] is False
    assert _auditoria(m)[-1]["resultado"] == "interno"


def test_el_arranque_exige_socket_de_systemd_o_prueba(m, monkeypatch):
    monkeypatch.delenv("LISTEN_PID", raising=False)
    monkeypatch.delenv("LISTEN_FDS", raising=False)
    with pytest.raises(A.ErrorConfig, match="LISTEN_FDS"):
        A._socket_de_systemd()


def test_socket_de_systemd_solo_si_es_para_este_proceso(monkeypatch):
    monkeypatch.setenv("LISTEN_PID", str(os.getpid() + 1))
    monkeypatch.setenv("LISTEN_FDS", "1")
    with pytest.raises(A.ErrorConfig):
        A._socket_de_systemd()


def test_servidor_no_admite_socket_ni_uid_sin_prueba(capsys):
    assert A.servidor(["--socket", "/tmp/x.sock"]) == 2
    assert "solo existen en modo prueba" in capsys.readouterr().err
    assert A.servidor(["--uid", "1000"]) == 2


def test_prueba_no_corre_como_root(monkeypatch):
    monkeypatch.setattr(A.os, "geteuid", lambda: 0)
    with pytest.raises(A.ErrorConfig, match="no corre como root"):
        A._exigir_root(True)


def test_el_uid_del_llamante_lo_da_el_kernel(m, tmp_path):
    """SO_PEERCRED en un socket real: el uid que ve el servidor es el de este proceso."""
    ruta = _ruta(tmp_path)
    if len(str(ruta)) > 100:
        pytest.skip("ruta larga")
    srv = A._socket_de_prueba(str(ruta))
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.connect(str(ruta))
    conn, _ = srv.accept()
    try:
        assert A.uid_del_llamante(conn) == os.getuid()
    finally:
        conn.close()
        c.close()
        srv.close()


def test_la_respuesta_sale_antes_de_reiniciar_la_web(m, tmp_path, monkeypatch):
    """Fase D: la web espera la respuesta del ayudante. Si la web se reiniciara antes, la respuesta se perdería
    y la web daría «fallo» aunque la versión ya hubiera cambiado. Orden medido: primero se contesta."""
    ayu = m.ayudante()
    orden = []
    responder_original = ayu._responder
    reiniciar_original = ayu._reiniciar_ahora

    def responder(conn, datos):
        orden.append("respuesta")
        responder_original(conn, datos)

    def reiniciar():
        orden.append("reinicio")
        reiniciar_original()

    monkeypatch.setattr(ayu, "_responder", responder)
    monkeypatch.setattr(ayu, "_reiniciar_ahora", reiniciar)
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        r = P.decodificar_respuesta(hablar(ruta, P.codificar_peticion("reiniciar_boveda")))
    assert r["ok"] is True and r["resultado"]["reinicio"] == "tras responder"
    assert orden == ["respuesta", "reinicio"], orden
    assert m.llamadas("systemctl") == ["restart boveda.service"]


def test_un_reinicio_fallido_no_cambia_la_respuesta(m, tmp_path, capsys):
    m.escribir("systemctl.rc", "3")
    ayu = m.ayudante()
    with servidor_en_hilo(ayu, _ruta(tmp_path)) as ruta:
        r = P.decodificar_respuesta(hablar(ruta, P.codificar_peticion("reiniciar_boveda")))
    assert r["ok"] is True
    assert "no pudo reiniciar" in capsys.readouterr().err
