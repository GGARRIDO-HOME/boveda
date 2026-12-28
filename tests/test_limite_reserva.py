"""El límite de intentos reserva el intento ANTES de descifrar (paso 8, arreglo B3): con hilos a la vez, no caben
más intentos que el máximo. Prueba el flujo real de la web (comprobar_frase), con un descifrado lento."""
import threading
import time

import pytest

from boveda import seguridad as S
from boveda.app import comprobar_frase


def test_hilos_a_la_vez_no_pasan_del_maximo(app, monkeypatch):
    ext_maximo = app.extensions["boveda"]["limitador"].maximo
    llamadas = []
    cerrojo = threading.Lock()

    def descifrado_lento(cifrada, frase):
        with cerrojo:
            llamadas.append(frase)
        time.sleep(0.05)                       # ventana para que los demás hilos miren el límite
        raise S.ContrasenaIncorrecta()
    monkeypatch.setattr(S, "abrir_identidad", descifrado_lento)
    barrera = threading.Barrier(8)
    resultados = []

    def intento(i):
        barrera.wait()
        with app.test_request_context("/desbloquear", method="POST", data={"frase": f"intento-{i}"}):
            from flask import g
            g.quien, g.rol = "prueba", "administrar"      # lo que pone antes(): sin papel, comprobar_frase se niega
            _, resp = comprobar_frase()
            resultados.append(resp[1] if resp is not None else 200)
    hilos = [threading.Thread(target=intento, args=(i,)) for i in range(8)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert len(llamadas) == ext_maximo
    assert resultados.count(429) == 8 - ext_maximo


def test_una_contrasena_buena_resetea_y_un_error_del_fichero_no_cuenta(app, monkeypatch):
    lim = app.extensions["boveda"]["limitador"]
    with app.test_request_context("/desbloquear", method="POST", data={"frase": "x"}):
        from flask import g
        g.quien, g.rol = "prueba", "administrar"      # lo que pone antes(): sin papel, comprobar_frase se niega
        monkeypatch.setattr(S, "abrir_identidad", lambda c, f: "identidad-de-prueba")
        ident, resp = comprobar_frase()
        assert ident == "identidad-de-prueba" and resp is None
    assert not any(lim._fallos.values())
    monkeypatch.setattr(S, "abrir_identidad", lambda c, f: (_ for _ in ()).throw(OSError("disco")))
    with app.test_request_context("/desbloquear", method="POST", data={"frase": "x"}):
        from flask import g
        g.quien, g.rol = "prueba", "administrar"      # lo que pone antes(): sin papel, comprobar_frase se niega
        with pytest.raises(OSError):
            comprobar_frase()
    assert not any(lim._fallos.values())                 # la reserva se anula
