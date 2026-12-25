"""Una sola regla para partir en líneas lo que la bóveda guarda o entrega: solo el salto «\\n».

POR QUÉ EXISTE (auditoría 2026-12): `str.splitlines()` también corta por \\x0b, \\x0c, \\x1c-\\x1e, \\x85, U+2028 y
U+2029. Un valor «token<U+2028>OTRO=x» se guardaba como UNA línea y se leía como DOS variables: el contenido de una
máquina podía cambiar el valor de otro secreto. Hacen falta las dos mitades: no dejar entrar esos caracteres
(`tiene_separador_raro`) y no partir por ellos al leer (`lineas`).
"""
from __future__ import annotations

# Lo que corta `str.splitlines()` además de «\n» (con «\r», que en un valor tampoco tiene sentido).
SEPARADORES_RAROS = "\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"


def lineas(texto: str) -> list:
    """Como `splitlines()`, pero solo por «\\n»."""
    partes = (texto or "").split("\n")
    if partes and partes[-1] == "":
        partes.pop()
    return partes


def tiene_separador_raro(texto: str) -> bool:
    """¿Lleva algún carácter que otro lector podría tomar por un salto de línea? «\\r\\n» al final de línea no cuenta:
    es un fichero de Windows."""
    return any(c in SEPARADORES_RAROS for c in (texto or "").replace("\r\n", "\n"))
