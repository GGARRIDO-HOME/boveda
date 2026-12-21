"""0.9.0: la forma de un canal de aviso (correo, Telegram, webhook) y de lo que se manda por él. Sin red: lo usan la
web (al dar de alta un canal) y el hijo que envía (`boveda/motor/avisos.py`), con la misma regla."""
from __future__ import annotations

import re

TOPE_TEXTO = 3500                  # Telegram corta en 4096; el correo y el webhook, igual, para que digan lo mismo
HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
CORREO = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}")
CHAT = re.compile(r"-?[0-9]{1,20}|@[A-Za-z][A-Za-z0-9_]{4,31}")
TOKEN_TELEGRAM = re.compile(r"[0-9]{3,20}:[A-Za-z0-9_-]{30,64}")
URL = re.compile(r"https?://[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]{0,1500})?")
CABECERA = re.compile(r"[A-Za-z0-9-]{1,64}")
VALOR_CABECERA = re.compile(r"[\x20-\x7e]{1,1000}")
USUARIO = re.compile(r"[\x21-\x7e]{1,254}")
SEGURIDAD = ("ssl", "starttls")


class Invalido(Exception):
    pass


def _campo(d: dict, k: str, patron, obligatorio: bool = True) -> str:
    v = d.get(k, "")
    if not isinstance(v, str) or (v == "" and obligatorio) or (v and not patron.fullmatch(v)):
        raise Invalido(f"campo «{k}» no válido")
    return v


def _puerto(d: dict) -> int:
    v = d.get("puerto")
    if not isinstance(v, str) or not re.fullmatch(r"[0-9]{1,5}", v) or not 1 <= int(v) <= 65535:
        raise Invalido("campo «puerto» no válido")
    return int(v)


def validar(p) -> dict:
    """La petición, campo a campo, con la forma cerrada de cada canal. Lo que sobra o falta: Invalido."""
    if not isinstance(p, dict) or p.get("tipo") not in ("correo", "telegram", "webhook"):
        raise Invalido("tipo de canal no válido")
    d, s = p.get("datos"), p.get("secretos")
    if not isinstance(d, dict) or not isinstance(s, dict):
        raise Invalido("faltan los datos del canal")
    asunto, texto = p.get("asunto", ""), p.get("texto", "")
    if not isinstance(asunto, str) or not isinstance(texto, str) or not texto or len(asunto) > 200:
        raise Invalido("asunto o texto no válidos")
    if any(c in asunto for c in "\r\n"):
        raise Invalido("el asunto no puede tener saltos de línea")
    v = {"tipo": p["tipo"], "asunto": asunto or "Aviso de la bóveda", "texto": texto[:TOPE_TEXTO],
         "evento": p.get("evento") if isinstance(p.get("evento"), str) and re.fullmatch(r"[a-z0-9-]{1,40}",
                                                                                         p.get("evento")) else "aviso"}
    if p["tipo"] == "correo":
        v.update(servidor=_campo(d, "servidor", HOST), puerto=_puerto(d), usuario=_campo(d, "usuario", USUARIO, False),
                 remitente=_campo(d, "remitente", CORREO), destinatario=_campo(d, "destinatario", CORREO),
                 contrasena=_campo(s, "contrasena", re.compile(r"[\x20-\x7e]{1,500}"), False))
        if d.get("seguridad") not in SEGURIDAD:
            raise Invalido("campo «seguridad» no válido")
        v["seguridad"] = d["seguridad"]
        if bool(v["usuario"]) != bool(v["contrasena"]):
            raise Invalido("usuario y contraseña van juntos")
    elif p["tipo"] == "telegram":
        v.update(chat=_campo(d, "chat", CHAT), token=_campo(s, "token", TOKEN_TELEGRAM))
    else:
        v.update(url=_campo(s, "url", URL), cabecera=_campo(d, "cabecera", CABECERA, False),
                 valor_cabecera=_campo(s, "valor_cabecera", VALOR_CABECERA, False))
        if bool(v["cabecera"]) != bool(v["valor_cabecera"]):
            raise Invalido("la cabecera y su valor van juntos")
    return v
