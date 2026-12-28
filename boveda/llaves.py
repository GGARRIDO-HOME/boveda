"""0.13.0: cada persona abre la bóveda con su propia frase.

La bóveda tiene UNA identidad age. Hasta ahora había un solo sobre con ella dentro (`BOVEDA_IDENTIDAD`, cifrado con una frase) y, para que
dos personas trabajaran, las dos tenían que saber la misma. Aquí cada una tiene el suyo: la misma identidad, cifrada con su frase.

    estado/llaves/<persona>.age         su sobre (formato age con scrypt, como el de siempre)
    estado/llaves/<persona>.traspaso    la identidad cifrada con el enlace de su invitación, hasta que lo usa

Cómo llega la identidad a alguien nuevo sin que nadie se diga una frase: quien invita tiene la bóveda abierta; la identidad se cifra con una
clave sacada del testigo del enlace, que no se guarda en ningún sitio (de él solo queda su sha256, que no sirve para sacarla). Al abrir el
enlace, la persona pone su frase, y el traspaso se convierte en su sobre y se borra.

Quitar a alguien es borrar su sobre: la identidad nunca salió del servidor, así que no hay que cambiar la de nadie más. Lo que sí pudo
llevarse son los valores que miró: la página de quitar los enseña para que los rotes.

El sobre de siempre sigue siendo el de quien administra, y el de rescate. No se toca.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import pathlib
import secrets

from . import acceso as AC
from . import seguridad as S

CARPETA = "llaves"
FRASE_MIN = 16


def validar_frase(frase: str, repetida: str, contrasena: str = "") -> str:
    """Vacío si vale; si no, qué le pasa."""
    if len(frase or "") < FRASE_MIN:
        return f"La frase necesita al menos {FRASE_MIN} caracteres."
    if len(frase) > 1024:
        return "La frase es demasiado larga."
    if frase != repetida:
        return "Las dos frases no coinciden."
    if contrasena and frase == contrasena:
        return "La frase no puede ser tu contraseña: son dos candados distintos."
    return ""


def _ruta(estado, usuario: str, que: str) -> pathlib.Path:
    return pathlib.Path(estado) / CARPETA / f"{AC.validar_usuario(usuario)}.{que}"


def _escribir(f: pathlib.Path, datos: bytes) -> None:
    f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = f.with_name(f".{f.name}.{secrets.token_hex(4)}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as h:
            h.write(datos)
            h.flush()
            os.fsync(h.fileno())
        os.replace(tmp, f)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


# ── El sobre de cada uno ─────────────────────────────────────────────────────
def sobre(estado, usuario: str) -> pathlib.Path | None:
    f = _ruta(estado, usuario, "age")
    return f if f.is_file() else None


def cerrar_sobre(claves, frase: str) -> bytes:
    """La identidad cifrada con esa frase. Cuesta lo que un desbloqueo (scrypt)."""
    return S.cifrar_identidad(bytes(claves), frase)


def guardar_sobre(estado, usuario: str, cifrado: bytes) -> None:
    _escribir(_ruta(estado, usuario, "age"), cifrado)
    quitar_traspaso(estado, usuario)


def quitar(estado, usuario: str) -> None:
    """Ya no abre la bóveda: ni con su frase ni con un enlace que tuviera sin usar."""
    _ruta(estado, usuario, "age").unlink(missing_ok=True)
    quitar_traspaso(estado, usuario)


# ── El traspaso, en la invitación ────────────────────────────────────────────
def _clave(usuario: str, testigo: str) -> bytes:
    # Otro uso del mismo testigo (su sha256 a secas es lo que guarda acceso.json) no da esta clave.
    return hashlib.sha256(b"boveda:traspaso:1\0" + usuario.encode() + b"\0" + testigo.encode()).digest()


def crear_traspaso(estado, usuario: str, testigo: str, claves) -> None:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = secrets.token_bytes(12)
    _escribir(_ruta(estado, usuario, "traspaso"), nonce + AESGCM(_clave(usuario, testigo)).encrypt(nonce, bytes(claves), None))


def hay_traspaso(estado, usuario: str) -> bool:
    return _ruta(estado, usuario, "traspaso").is_file()


def abrir_traspaso(estado, usuario: str, testigo: str) -> bytearray | None:
    """La identidad, o None si ese enlace no la abre."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        datos = _ruta(estado, usuario, "traspaso").read_bytes()
        return S.extraer_claves(AESGCM(_clave(usuario, testigo)).decrypt(datos[:12], datos[12:], None))
    except (OSError, InvalidTag, ValueError):
        return None


def quitar_traspaso(estado, usuario: str) -> None:
    _ruta(estado, usuario, "traspaso").unlink(missing_ok=True)


def purgar(estado, con_enlace) -> None:
    """Fuera los traspasos de quien ya no tiene un enlace vivo: sin él no los abre nadie, pero no pintan nada en el disco."""
    for f in (pathlib.Path(estado) / CARPETA).glob("*.traspaso"):
        if f.name[:-len(".traspaso")] not in con_enlace:
            f.unlink(missing_ok=True)
