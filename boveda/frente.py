"""Cómo se llega a la web (0.7.0): qué hay delante de 127.0.0.1:8470. `BOVEDA_FRENTE` en boveda.env.

  tailscale   `tailscale serve` (nunca funnel). Lo de siempre, y lo que vale si no se dice nada.
  proxy       Un proxy HTTPS propio (Caddy, nginx, Traefik…) con `BOVEDA_URL=https://nombre`. Puede dar a Internet:
              por eso exige la puerta de usuario y contraseña (`BOVEDA_ACCESO=clave`, passkeys opcionales).
  local       Solo esta máquina o un túnel SSH (`ssh -L 8470:127.0.0.1:8470`), con `BOVEDA_URL=http://localhost:PUERTO`.
              También con usuario y contraseña: cualquier proceso de la máquina llega a la web.

Lo usan el ayudante (al marcar la instalación como terminada y en su `estado`) y config.py. Un solo criterio, sin
nada de red ni del motor: recibe lo que ya se sabe y devuelve los fallos, en textos para la persona.
"""
from __future__ import annotations

import ipaddress
import re

FRENTES = ("tailscale", "proxy", "local")
POR_DEFECTO = "tailscale"


# La forma de BOVEDA_URL que acepta passkeys.parte_rp, sin importar webauthn (el ayudante corre como root y no carga
# eso). tests/test_070_frente.py comprueba que las dos dicen lo mismo.
_URL = re.compile(r"(https?)://([A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?)(?::(\d{1,5}))?/?")


def url_valida(url: str) -> bool:
    m = _URL.fullmatch(url or "")
    if not m:
        return False
    esquema, host, puerto = m.group(1), m.group(2).lower(), m.group(3)
    try:
        ipaddress.ip_address(host)
        es_ip = True
    except ValueError:
        es_ip = False
    if esquema == "https" and es_ip or esquema == "http" and host != "localhost":
        return False
    return puerto is None or 1 <= int(puerto) <= 65535


def modo(valor: str | None) -> str:
    """El modo de `BOVEDA_FRENTE`: sin decir nada, tailscale (las instalaciones de antes de la 0.7)."""
    return (valor or "").strip().lower() or POR_DEFECTO


def acceso_de(env: dict) -> str:
    """El modo de acceso como lo decide config.py: BOVEDA_ACCESO, o «tailscale» si hay BOVEDA_LOGINS, o «clave»."""
    logins = (env.get("BOVEDA_LOGINS") or "").strip()
    return (env.get("BOVEDA_ACCESO") or "").strip().lower() or ("tailscale" if logins else "clave")


def fallos(frente: str, *, url: str, acceso: str, serve: bool | None = None, funnel: bool | None = None) -> list:
    """Lo que falta para que la web quede bien servida con ese frente. `serve` y `funnel` son los de Tailscale
    (None: no hay Tailscale o no se ha podido mirar). Lista vacía = todo en orden."""
    if frente not in FRENTES:
        return [f"BOVEDA_FRENTE tiene que ser {', '.join(FRENTES)} (no «{frente}»)"]
    if frente == "tailscale":
        out = []
        if serve is not True:
            out.append("«tailscale serve» no está activo: no hay HTTPS delante de la web")
        if funnel is not False:
            out.append("hay «tailscale funnel» activo (la web sería pública): no sigo hasta que se quite")
        return out
    out = []
    if acceso != "clave":
        out.append(f"con BOVEDA_FRENTE={frente} la puerta es usuario y contraseña: pon BOVEDA_ACCESO=clave")
    ok = url_valida(url)
    if frente == "proxy" and (not ok or not url.startswith("https://")):
        out.append("con un proxy, BOVEDA_URL tiene que ser la dirección https://nombre con la que abres la web")
    if frente == "local" and (not ok or not url.startswith("http://localhost")):
        out.append("en local, BOVEDA_URL tiene que ser http://localhost:PUERTO")
    if frente == "local" and funnel is True:
        out.append("hay «tailscale funnel» activo: la web no sería solo local. Quítalo con «tailscale funnel reset»")
    return out


def resumen(frente: str) -> str:
    """La frase de «todo en orden» de cada frente."""
    return {"tailscale": "serve activo, sin funnel",
            "proxy": "proxy HTTPS con usuario y contraseña",
            "local": "solo local, con usuario y contraseña"}.get(frente, frente)
