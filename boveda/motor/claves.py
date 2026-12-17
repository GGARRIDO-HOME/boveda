"""Secretos con tipo (0.7.3): claves SSH y de WireGuard.

POR QUÉ ASÍ. El vault de `services` es un .env: un valor por línea. Una clave privada de OpenSSH tiene varias, así
que se guarda con los saltos ESCAPADOS («\\n», dos caracteres), la forma que el verificador ya tolera para los PEM
(`vivo.PorValor.coincide`). Una de WireGuard es una línea de base64 y se guarda tal cual. La parte pública no es
secreta: se deriva de la privada (no se guarda dos veces en el vault) y se apunta en el mapa (`publica`) para
enseñarla y comprobarla sin descifrar nada.

Lo que sale de aquí nunca lleva la privada en claro a un registro: `publica` y `huella` solo dan la parte pública.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re

TIPOS = ("ssh", "wireguard")
NOMBRE_TIPO = {"ssh": "clave SSH (ed25519)", "wireguard": "clave de WireGuard"}
COMENTARIO_OK = re.compile(r"^boveda:[a-z0-9_]{1,64}$")
TIPOS_SSH_PUBLICA = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521", "ssh-rsa")
CABECERA_SSH = "-----BEGIN OPENSSH PRIVATE KEY-----"
PIE_SSH = "-----END OPENSSH PRIVATE KEY-----"
MAX_PEGADO = 16384


class ClaveNoValida(ValueError):
    """El valor no es una clave de ese tipo (o no se puede usar: cifrada, de otro algoritmo…)."""


def comentario(nombre: str) -> str:
    """El comentario de la línea de `authorized_keys` que gestiona la bóveda para el secreto `nombre`."""
    c = f"boveda:{nombre}"
    if not COMENTARIO_OK.match(c):
        raise ClaveNoValida("el nombre del secreto no cabe en un comentario de authorized_keys")
    return c


# ── el escape de una línea ───────────────────────────────────────────────────

def escapar(texto: str) -> str:
    """Un PEM de varias líneas -> una línea con «\\n» de dos caracteres. Un PEM no lleva barras invertidas."""
    t = texto.replace("\r\n", "\n").strip("\n")
    if "\\" in t or "\r" in t:
        raise ClaveNoValida("la clave lleva caracteres que un PEM no tiene")
    return t.replace("\n", "\\n")


def desescapar(valor: str) -> str:
    """La inversa de `escapar`, con el salto final que espera ssh."""
    v = valor.rstrip("\n")
    if "\n" in v:
        raise ClaveNoValida("el valor del vault tiene saltos de verdad: no es una clave escapada")
    return v.replace("\\n", "\n") + "\n"


# ── SSH ──────────────────────────────────────────────────────────────────────

def _cargar_ssh(valor: str):
    from cryptography.hazmat.primitives.serialization import load_ssh_private_key
    texto = desescapar(valor)
    if not texto.startswith(CABECERA_SSH + "\n") or not texto.rstrip("\n").endswith(PIE_SSH):
        raise ClaveNoValida("no es una clave privada de OpenSSH (-----BEGIN OPENSSH PRIVATE KEY-----)")
    try:
        return load_ssh_private_key(texto.encode("ascii"), password=None)
    except TypeError:
        raise ClaveNoValida("la clave está cifrada con contraseña: la bóveda guarda claves sin cifrar "
                            "(la protege el vault). Quítasela con `ssh-keygen -p`.") from None
    except (ValueError, UnicodeEncodeError):
        raise ClaveNoValida("la clave privada no se puede leer") from None
    except Exception:                         # noqa: BLE001 - algoritmos no admitidos (UnsupportedAlgorithm…)
        raise ClaveNoValida("la clave privada no se puede leer (¿algoritmo no admitido?)") from None


def _publica_ssh(valor: str) -> str:
    from cryptography.hazmat.primitives import serialization as s
    clave = _cargar_ssh(valor)
    return clave.public_key().public_bytes(s.Encoding.OpenSSH, s.PublicFormat.OpenSSH).decode("ascii")


def _generar_ssh() -> str:
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    pem = Ed25519PrivateKey.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.OpenSSH, s.NoEncryption())
    return escapar(pem.decode("ascii"))


def huella_ssh(publica: str) -> str:
    """«SHA256:…», la de `ssh-keygen -lf`, de una línea «tipo blob [comentario]»."""
    partes = (publica or "").split()
    if len(partes) < 2:
        raise ClaveNoValida("no es una clave pública")
    try:
        blob = base64.b64decode(partes[1], validate=True)
    except (binascii.Error, ValueError):
        raise ClaveNoValida("la clave pública no es base64") from None
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def linea_publica_ok(linea: str) -> bool:
    """«tipo blob» de una clave pública admitida, y el tipo dentro del blob coincide con el de fuera."""
    partes = (linea or "").split()
    if len(partes) != 2 or partes[0] not in TIPOS_SSH_PUBLICA or not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", partes[1]):
        return False
    try:
        blob = base64.b64decode(partes[1], validate=True)
    except (binascii.Error, ValueError):
        return False
    n = int.from_bytes(blob[:4], "big") if len(blob) >= 4 else 0
    return 4 + n <= len(blob) and blob[4:4 + n] == partes[0].encode()


# ── WireGuard ────────────────────────────────────────────────────────────────

def _bytes_wg(valor: str) -> bytes:
    v = (valor or "").strip()
    try:
        crudo = base64.b64decode(v, validate=True)
    except (binascii.Error, ValueError):
        raise ClaveNoValida("una clave de WireGuard es base64 (la salida de `wg genkey`)") from None
    if len(crudo) != 32 or len(v) != 44:
        raise ClaveNoValida("una clave de WireGuard tiene 32 bytes (44 caracteres en base64)")
    return crudo


def _publica_wg(valor: str) -> str:
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    clave = X25519PrivateKey.from_private_bytes(_bytes_wg(valor))
    return base64.b64encode(clave.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode()


def _generar_wg() -> str:
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    crudo = X25519PrivateKey.generate().private_bytes(s.Encoding.Raw, s.PrivateFormat.Raw, s.NoEncryption())
    return base64.b64encode(crudo).decode()


# ── lo común ─────────────────────────────────────────────────────────────────

def _tipo(tipo: str) -> str:
    if tipo not in TIPOS:
        raise ClaveNoValida(f"tipo de clave desconocido: {tipo!r} (los hay: {', '.join(TIPOS)})")
    return tipo


def generar(tipo: str) -> str:
    """Una clave nueva, en la forma del vault (una línea)."""
    return _generar_ssh() if _tipo(tipo) == "ssh" else _generar_wg()


def normalizar(tipo: str, pegado: str) -> str:
    """Una clave pegada -> la forma del vault, comprobada. ClaveNoValida si no sirve."""
    if not pegado or len(pegado) > MAX_PEGADO or "\x00" in pegado:
        raise ClaveNoValida("la clave está vacía o es demasiado larga")
    if _tipo(tipo) == "ssh":
        valor = escapar(pegado) if "\n" in pegado.strip("\n") else pegado.strip()
        publica(tipo, valor)                                   # que se pueda leer
        return valor
    v = pegado.strip()
    _bytes_wg(v)
    return v


def publica(tipo: str, valor: str, comentario_linea: str = "") -> str:
    """La parte pública. SSH: «ssh-ed25519 AAAA… [comentario]». WireGuard: la clave pública en base64."""
    if _tipo(tipo) == "ssh":
        linea = _publica_ssh(valor)
        return f"{linea} {comentario_linea}" if comentario_linea else linea
    return _publica_wg(valor)


def huella(tipo: str, publica_texto: str) -> str:
    """Lo que se enseña para reconocer la clave: la huella SHA256 de SSH, o la pública de WireGuard (ya es corta)."""
    return huella_ssh(publica_texto) if _tipo(tipo) == "ssh" else publica_texto.strip()


def fichero_ssh(valor: str) -> str:
    """El contenido del fichero de la clave privada, comprobado (ssh exige el salto final)."""
    _cargar_ssh(valor)
    return desescapar(valor)
