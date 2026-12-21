"""0.9.2: las passkeys de firma (docs/DISENO-0.9.md §2).

No sirven para entrar en la web: firman lotes de órdenes que comprueba la propia máquina de destino (el receptor,
`orden_forzada.verificar_firmada`). Por eso aquí solo se guarda su parte pública, en el formato que entiende el
receptor sin librerías ({id, alg: -7, x, y} o {id, alg: -257, n, e}, más rp_id, origen y nombre), y la web da para
cada una la orden de consola que la registra en un nodo o una máquina, con su huella para comprobarla allí.

En el estado de la bóveda:

  passkeys-firma.json     {"version": 1, "passkeys": [{..., "creada", "por"}]}

Valen en cualquier modo de acceso, pero necesitan BOVEDA_URL (WebAuthn exige un origen https o localhost). No
abre conexiones.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import pathlib
import re
import secrets
import tempfile

from .conectores import orden_forzada as of

FICHERO = "passkeys-firma.json"
NOMBRE = re.compile(r"[A-Za-z0-9 ._-]{1,40}")
ALGS = (-7, -257)


class ErrorFirma(ValueError):
    pass


def cargar(estado) -> list:
    try:
        d = json.loads((pathlib.Path(estado) / FICHERO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    pks = d.get("passkeys") if isinstance(d, dict) else None
    res = []
    for p in pks if isinstance(pks, list) else []:
        if not isinstance(p, dict):
            continue
        publica = publica_de(p)
        try:
            of.validar_passkeys([publica])
        except of.ConfiguracionNoValida:
            continue
        res.append({**publica, "creada": str(p.get("creada") or "")[:40], "por": str(p.get("por") or "")[:80]})
    return res


def publica_de(p: dict) -> dict:
    """Solo lo que va a la máquina (lo que valida el receptor)."""
    campos = ("id", "alg", "x", "y", "rp_id", "origen", "nombre") if p.get("alg") == -7 else \
        ("id", "alg", "n", "e", "rp_id", "origen", "nombre")
    return {k: p.get(k) for k in campos}


def _guardar(estado, pks: list) -> None:
    ruta = pathlib.Path(estado) / FICHERO
    ruta.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "passkeys": pks}, f, indent=2, sort_keys=True)
            f.write("\n")
            os.fchmod(f.fileno(), 0o600)
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def opciones_registro(rp: tuple, existentes: list) -> tuple:
    """-> (json de opciones, reto). Solo ES256 y RS256: los que comprueba el receptor."""
    from webauthn import generate_registration_options, options_to_json
    from webauthn.helpers.cose import COSEAlgorithmIdentifier
    from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                          ResidentKeyRequirement, UserVerificationRequirement)
    from . import passkeys as PK
    op = generate_registration_options(
        rp_id=rp[0], rp_name="Bóveda (firma)", user_name="firma", user_id=secrets.token_bytes(16),
        user_display_name="Firma de la bóveda",
        supported_pub_key_algs=[COSEAlgorithmIdentifier.ECDSA_SHA_256,
                                COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.DISCOURAGED, user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=PK.de_b64u(i)) for i in existentes])
    return options_to_json(op), op.challenge


def registrar(estado, rp: tuple, respuesta: str, reto: bytes, nombre: str, por: str, ahora: float) -> dict:
    """Comprueba el registro (py_webauthn) y guarda la parte pública. -> la passkey (pública)."""
    from webauthn.helpers import decode_credential_public_key
    from . import passkeys as PK
    nombre = (nombre or "").strip() or "passkey"
    if not NOMBRE.fullmatch(nombre):
        raise ErrorFirma("el nombre: hasta 40 letras sin tildes, números, espacios, puntos, guiones")
    cred = PK.verificar_registro(rp, respuesta, reto)
    clave = decode_credential_public_key(PK.de_b64u(cred["clave"]))
    alg = int(clave.alg)
    if alg == -7 and hasattr(clave, "y"):
        p = {"id": cred["id"], "alg": -7, "x": of.b64u(clave.x), "y": of.b64u(clave.y)}
    elif alg == -257 and hasattr(clave, "n"):
        p = {"id": cred["id"], "alg": -257, "n": of.b64u(clave.n), "e": of.b64u(clave.e)}
    else:
        raise ErrorFirma("esa passkey usa un algoritmo que las máquinas no comprueban (solo ES256 y RS256)")
    p.update(rp_id=rp[0], origen=rp[1], nombre=nombre)
    try:
        of.validar_passkeys([p])
    except of.ConfiguracionNoValida as e:
        raise ErrorFirma(str(e)) from None
    pks = cargar(estado)
    if any(x["id"] == p["id"] for x in pks):
        raise ErrorFirma("esa passkey ya está")
    if len(pks) >= of.MAX_PASSKEYS:
        raise ErrorFirma(f"como mucho {of.MAX_PASSKEYS} passkeys de firma")
    pks.append({**p, "creada": _dt.datetime.fromtimestamp(ahora, _dt.timezone.utc).isoformat(timespec="seconds"),
                "por": por})
    _guardar(estado, pks)
    return p


def quitar(estado, id_: str) -> dict | None:
    pks = cargar(estado)
    quitada = next((p for p in pks if p["id"] == id_), None)
    if quitada is not None:
        _guardar(estado, [p for p in pks if p["id"] != id_])
    return quitada


def orden_consola(p: dict) -> str:
    datos = json.dumps(publica_de(p), sort_keys=True, separators=(",", ":")).encode()
    return f"python3 -I /usr/local/lib/boveda/instalar_nodo.py --passkey {of.b64u(datos)}"


def orden_quitar(p: dict) -> str:
    return f"python3 -I /usr/local/lib/boveda/instalar_nodo.py --quitar-passkey {p['id']}"


def huella(p: dict) -> str:
    return of.huella_passkey(publica_de(p))
