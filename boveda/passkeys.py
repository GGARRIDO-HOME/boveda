"""Passkeys (WebAuthn) para entrar en la web, con py_webauthn.

Son otra forma de entrar, no un segundo factor: igual que en el orquestador de agentes. Para dar de alta
una passkey hay que volver a escribir la contraseña, así una sesión robada no deja una entrada permanente.

El RP ID y el origen salen de BOVEDA_URL, nunca de la cabecera Host (que manda el cliente). Sin BOVEDA_URL no hay
passkeys: la web lo dice y sigue con la contraseña. WebAuthn exige https, salvo `http://localhost`.

Los retos viven en memoria, 5 minutos, un solo uso, atados a la sesión de la cookie que los pidió.
"""
import base64
import json
import re
import secrets
import threading
import time

from webauthn import (generate_authentication_options, generate_registration_options, options_to_json,
                      verify_authentication_response, verify_registration_response)
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                      ResidentKeyRequirement, UserVerificationRequirement)

VIDA_RETO = 300
URL_RP = re.compile(r"(https?)://([A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?)(?::(\d{1,5}))?/?")
NOMBRE_RP = "Bóveda"


class ErrorPasskey(ValueError):
    """La passkey no vale. El mensaje es genérico a propósito cuando se enseña al entrar."""


def b64u(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()


def de_b64u(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def parte_rp(url: str) -> tuple | None:
    """BOVEDA_URL → (rp_id, origen), o None si no sirve para WebAuthn. Valida config.comprobar_url.
    Sin urllib a propósito (la web no importa librerías de red, tests/test_web_seguridad.py): solo esta forma."""
    m = URL_RP.fullmatch(url or "")
    if not m:
        return None
    esquema, host, puerto = m.group(1), m.group(2).lower(), m.group(3)
    if esquema == "https" and _es_ip(host) or esquema == "http" and host != "localhost":
        return None
    n = int(puerto) if puerto else None
    if n is not None and not 1 <= n <= 65535:
        return None
    por_defecto = {"https": 443, "http": 80}[esquema]
    origen = f"{esquema}://{host}" + (f":{n}" if n and n != por_defecto else "")   # como lo manda el navegador
    return host, origen


def _es_ip(host: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


class Retos:
    """Retos pendientes: clave = (sid de la sesión, propósito). Un solo uso."""

    def __init__(self, reloj=time.time):
        self.reloj = reloj
        self._d = {}
        self._cerrojo = threading.Lock()

    def guardar(self, sid: str, proposito: str, reto: bytes, usuario: str | None = None) -> None:
        with self._cerrojo:
            t = self.reloj()
            self._d = {k: v for k, v in self._d.items() if v[2] > t}
            self._d[(sid, proposito)] = (reto, usuario, t + VIDA_RETO)

    def tomar(self, sid: str, proposito: str) -> tuple | None:
        """-> (reto, usuario) y lo borra; None si no hay o caducó."""
        with self._cerrojo:
            v = self._d.pop((sid, proposito), None)
        if v is None or v[2] <= self.reloj():
            return None
        return v[0], v[1]


def opciones_registro(rp: tuple, usuario: str, existentes: list) -> tuple:
    """-> (json de opciones, reto, manija). Cada passkey lleva su propio user.id (como en el orquestador de agentes): algunos
    autenticadores sobrescriben la anterior si se repite."""
    rp_id, _ = rp
    manija = secrets.token_bytes(16)
    op = generate_registration_options(
        rp_id=rp_id, rp_name=NOMBRE_RP, user_name=usuario, user_id=manija, user_display_name=usuario,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=de_b64u(i)) for i in existentes])
    return options_to_json(op), op.challenge, b64u(manija)


def verificar_registro(rp: tuple, respuesta: str, reto: bytes) -> dict:
    rp_id, origen = rp
    try:
        v = verify_registration_response(credential=_json(respuesta), expected_challenge=reto,
                                         expected_rp_id=rp_id, expected_origin=origen,
                                         require_user_verification=True)
    except Exception as e:                        # py_webauthn lanza varios tipos; todos significan «no vale»
        raise ErrorPasskey(f"La passkey no se pudo registrar: {e}") from None
    return {"id": b64u(v.credential_id), "clave": b64u(v.credential_public_key), "contador": v.sign_count}


def opciones_entrada(rp: tuple) -> tuple:
    """-> (json, reto). Sin allowCredentials: passkeys «descubribles», el navegador ofrece las suyas."""
    rp_id, _ = rp
    op = generate_authentication_options(rp_id=rp_id, user_verification=UserVerificationRequirement.REQUIRED)
    return options_to_json(op), op.challenge


def id_de_respuesta(respuesta: str) -> str:
    d = _json(respuesta)
    id_ = d.get("id") if isinstance(d, dict) else None
    if not isinstance(id_, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,1024}", id_):
        raise ErrorPasskey("respuesta sin id válido")
    return id_


def verificar_entrada(rp: tuple, respuesta: str, reto: bytes, clave: str, contador: int) -> int:
    """-> contador nuevo. Lanza ErrorPasskey si la firma, el origen, el reto o el contador no cuadran."""
    rp_id, origen = rp
    try:
        v = verify_authentication_response(credential=_json(respuesta), expected_challenge=reto,
                                           expected_rp_id=rp_id, expected_origin=origen,
                                           credential_public_key=de_b64u(clave),
                                           credential_current_sign_count=int(contador),
                                           require_user_verification=True)
    except Exception as e:
        raise ErrorPasskey(f"passkey rechazada: {e}") from None
    return v.new_sign_count


def _json(texto: str) -> dict:
    if not isinstance(texto, str) or len(texto) > 64 * 1024:
        raise ErrorPasskey("respuesta demasiado grande")
    try:
        d = json.loads(texto)
    except ValueError:
        raise ErrorPasskey("respuesta que no es JSON") from None
    if not isinstance(d, dict):
        raise ErrorPasskey("respuesta que no es un objeto")
    return d
