"""0.14.0: el valor que manda quien propone, dentro de su propuesta.

POR QUÉ EXISTE. Con la 0.13.0, quien consigue una clave nueva (la da un proveedor, la crea en un panel) proponía guardarla, pero el valor
tenía que llegarle a quien aprueba por otro sitio: un correo o un chat, que es justo lo que la bóveda quiere evitar.

Cómo va:
  - Llega por la misma web que el resto y se cifra en el acto, antes de guardar nada, con las claves públicas del vault de servicios
    (`Motor.destinatarios`). En `estado/agentes.json` solo queda el sobre.
  - Con las públicas no se abre: hace falta la identidad, que solo tiene la sesión de quien aprueba. Ni quien lo mandó puede volver a verlo.
  - El sobre se borra en cuanto la propuesta se aplica, se rechaza o se retira (`Almacen._guardar`, el único sitio que escribe).
  - A quien lo manda no se le dice nada de él, tampoco si ya está en la bóveda: sería una manera de adivinar valores. Eso se le dice a quien
    aprueba.

Los agentes no tienen este camino, a propósito: un agente dice dónde está el valor y no lo toca (boveda/api_agentes.py)."""
from __future__ import annotations

import base64

import pyrage

from . import seguridad as S

LARGO_QUE_SE_BUSCA = 8          # un valor más corto sale por casualidad en cualquier frase


class NoSePuedeCifrar(Exception):
    """No se sabe para quién cifrarlo: no se admite el valor."""


def leer(texto: str) -> bytearray | None:
    """Lo escrito en el formulario; None si no hay nada. El salto de línea del final es de copiar y pegar, no del valor."""
    texto = (texto or "").rstrip("\r\n")
    if not texto:
        return None
    if "\n" in texto or "\r" in texto:
        raise S.EntradaInvalida("El valor tiene varias líneas y así no se puede mandar. Si es un fichero, di en qué máquina está y la bóveda lo "
                                "leerá de ahí.")
    S.validar_valor_pegado(texto, "services")
    return bytearray(texto.encode())


def tambien_en(valor, datos) -> bool:
    """¿Está el valor también en otro campo (el motivo, la nota, el nombre)? Esos se guardan y se enseñan en claro."""
    v = bytes(valor).decode().strip()
    if len(v) < LARGO_QUE_SE_BUSCA:
        return False
    if isinstance(datos, dict):
        return any(tambien_en(valor, x) for x in datos.values())
    if isinstance(datos, (list, tuple)):
        return any(tambien_en(valor, x) for x in datos)
    return isinstance(datos, str) and v in datos


def cerrar(valor, publicas) -> str:
    try:
        receptores = [pyrage.x25519.Recipient.from_str(p) for p in publicas]
    except Exception:                                   # noqa: BLE001 - una clave rara es no saber para quién
        receptores = []
    if not receptores:
        raise NoSePuedeCifrar()
    return base64.b64encode(pyrage.encrypt(bytes(valor), receptores)).decode()


def abrir(sobre: str, identidad: str) -> bytearray | None:
    """El valor, o None si esa identidad no lo abre (se cambió la clave de la bóveda después de mandarlo)."""
    try:
        claves = [pyrage.x25519.Identity.from_str(x.strip()) for x in identidad.splitlines() if x.strip().startswith("AGE-SECRET-KEY-")]
        return bytearray(pyrage.decrypt(base64.b64decode(sobre, validate=True), claves)) if claves else None
    except (ValueError, pyrage.DecryptError, pyrage.IdentityError):
        return None


def describir(valor) -> str:
    """Lo que ayuda a ver si se pegó mal, sin enseñarlo."""
    v = bytes(valor).decode(errors="replace")
    return f"{len(v)} caracteres" + (". Ojo: empieza o acaba con un espacio" if v != v.strip() else "")
