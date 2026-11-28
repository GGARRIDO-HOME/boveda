"""031-nodo (N-C5): lo que el guion del nodo imprime desde el CT.

- El enlace de aprobación de Tailscale viene del CT. Solo se imprime si tiene la forma exacta de un enlace de
  aprobación (https://login.tailscale.com/a/ + alfanumérico). Lo demás no se enseña y se vuelve a pedir.
- La salida de `en_ct` que no se captura (arrancar y parar Tailscale) y la de error pasan por `sin_control`: por la
  terminal del nodo solo sale TAB, salto de línea y ASCII imprimible. Ni ESC, ni CR, ni BEL.

Los dobles de `pct` y compañía son los de test_arranque_proxmox.py (ningún CT real).
"""
import os
import re
import subprocess

import pytest

from test_arranque_proxmox import SCRIPT, Entorno

ESC = "\x1b"
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0d\x0e-\x1f\x7f]")


@pytest.fixture
def ent(tmp_path):
    return lambda **est: Entorno(tmp_path, **est)


def _sin_control(entrada: bytes) -> bytes:
    """Ejecuta la función `sin_control` del guion real (no una copia)."""
    texto = SCRIPT.read_text()
    linea = next(l for l in texto.splitlines() if l.startswith("sin_control() {"))
    r = subprocess.run(["bash", "-c", linea + "\nsin_control"], input=entrada, capture_output=True, env={
        **os.environ, "LC_ALL": "en_US.UTF-8"})
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_sin_control_quita_escapes_retornos_y_bel_y_deja_el_texto():
    salida = _sin_control(b"\x1b[31mROJO\x1b[0m\tfin\r\n\x07campana\n\xc3\xb1\n")
    assert ESC.encode() not in salida and b"\r" not in salida and b"\x07" not in salida
    assert b"\tfin\n" in salida and b"campana\n" in salida
    assert b"ROJO" in salida


def test_enlace_con_escapes_no_se_imprime(ent):
    e = ent(login_url="https://login.tailscale.com/a/abc\x1b[2J")
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert "Abre este enlace" not in r.stdout
    assert ESC not in r.stdout and ESC not in r.stderr


def test_enlace_de_otro_dominio_no_se_imprime(ent):
    e = ent(login_url="https://evil.example/a/abc123")
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert "evil.example" not in r.stdout and "Abre este enlace" not in r.stdout


def test_enlace_valido_se_imprime_una_vez(ent):
    r = ent().ejecutar()
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("Abre este enlace y aprueba el equipo: https://login.tailscale.com/a/abc123") == 1


def test_salida_sin_captura_del_ct_va_sin_secuencias(ent):
    e = ent(ruido_salida="\x1b[31mROJO\x1b[0m\r\nlinea dos\x07\n",
            ruido_error="\x1b]0;titulo\x07aviso del CT\n")
    r = e.ejecutar()
    assert r.returncode == 0, r.stderr
    assert "ROJO" in r.stdout and "linea dos" in r.stdout
    assert "aviso del CT" in r.stderr
    for flujo in (r.stdout, r.stderr):
        assert ESC not in flujo and "\x07" not in flujo and "\r" not in flujo
