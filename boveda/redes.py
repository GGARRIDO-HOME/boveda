"""0.11.0: qué es «la red local» para el canal de agentes (boveda/canal_lan.py). Sin red ni estado: solo mira direcciones.

Tres preguntas, cada una con una sola respuesta para toda la bóveda:
  - ¿Dónde puede escuchar el canal? En una IP privada de esta máquina. Nunca en una pública, ni en «todas» (0.0.0.0) salvo
    dentro de un contenedor, donde el puerto lo publica quien lo arranca y la IP de dentro no la elige nadie.
  - ¿Desde dónde se puede conectar un agente? Desde IP o redes privadas dichas una a una. No hay «desde cualquier sitio».
  - ¿Qué dirección se le da al agente? La de escucha, o la que se diga si es otra (contenedor, nombre de un Service).
"""
from __future__ import annotations

import ipaddress
import re

from .seguridad import EntradaInvalida

PUERTO = 8472
REDES_LOCALES = tuple(ipaddress.ip_network(r) for r in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
RANGOS_TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
MAX_ORIGENES = 16
_NOMBRE = re.compile(r"(?=.{1,253}\Z)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")


def ip_de(texto: str):
    """La IP que llama, como objeto. Una IPv4 que llega por un socket IPv6 (::ffff:a.b.c.d) es esa IPv4. None si no lo es."""
    try:
        ip = ipaddress.ip_address(str(texto).partition("%")[0])
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


def _dentro(ip, redes) -> bool:
    return any(ip.version == r.version and ip in r for r in redes)


def _partir(texto: str, que: str) -> tuple[str, int]:
    host, dos, puerto = str(texto or "").strip().rpartition(":")
    if not dos or not puerto.isascii() or not puerto.isdigit() or not 1 <= int(puerto) <= 65535 or not host:
        raise EntradaInvalida(f"{que} tiene que ser dirección:puerto (por ejemplo 192.168.1.10:{PUERTO}).")
    return host, int(puerto)


def con_puerto(host: str, puerto: int) -> str:
    return f"[{host}]:{puerto}" if ":" in host else f"{host}:{puerto}"


def validar_escucha(texto: str, *, contenedor: bool = False, web: int | None = None) -> tuple[str, int]:
    """(IP, puerto) donde puede escuchar el canal, o EntradaInvalida con el porqué."""
    host, puerto = _partir(texto, "La dirección del canal")
    ip = ip_de(host.strip("[]"))
    if ip is None:
        raise EntradaInvalida("El canal escucha en una IP de esta máquina, no en un nombre.")
    if ip.is_unspecified:
        if not contenedor:
            raise EntradaInvalida("El canal no escucha en todas las redes a la vez: di la IP de esta máquina en la red local.")
    elif _dentro(ip, RANGOS_TAILNET):
        raise EntradaInvalida("Esa IP es de Tailscale: para ese canal están BOVEDA_AGENTES_NODOS y BOVEDA_AGENTES_ESCUCHA.")
    elif not _dentro(ip, REDES_LOCALES):
        raise EntradaInvalida("Esa IP no es de una red local (10.x, 172.16-31.x, 192.168.x o fc00::/7): el canal no sale a Internet.")
    if puerto < 1024 or puerto == web:
        raise EntradaInvalida("El puerto del canal va de 1024 a 65535 y no puede ser el de la web.")
    return str(ip), puerto


def validar_direccion(texto: str) -> str:
    """La dirección que se le da al agente (IP o nombre, con puerto): va en su código de conexión."""
    host, puerto = _partir(texto, "La dirección para los agentes")
    ip = ip_de(host.strip("[]"))
    if ip is not None:
        if ip.is_unspecified or not _dentro(ip, REDES_LOCALES):
            raise EntradaInvalida("La dirección para los agentes tiene que ser una IP de la red local o un nombre.")
        return con_puerto(str(ip), puerto)
    if not _NOMBRE.fullmatch(host.lower()) or host.replace(".", "").isdigit():
        raise EntradaInvalida("La dirección para los agentes no es una IP ni un nombre válido.")
    return con_puerto(host.lower(), puerto)


def validar_origenes(texto: str) -> list[str]:
    """Las máquinas desde las que se podrá usar un token: IP o redes privadas, separadas por comas o espacios."""
    partes = [p for p in re.split(r"[\s,;]+", str(texto or "").strip()) if p]
    if not partes:
        raise EntradaInvalida("Di desde qué máquina se va a conectar: su IP en la red local (por ejemplo 192.168.1.20).")
    if len(partes) > MAX_ORIGENES:
        raise EntradaInvalida(f"Como mucho {MAX_ORIGENES} máquinas o redes por agente.")
    out = []
    for p in partes:
        try:
            red = ipaddress.ip_network(p)
        except ValueError:
            raise EntradaInvalida(f"«{p[:60]}» no es una IP ni una red (una red se escribe como 10.42.0.0/16).") from None
        if not any(red.version == r.version and red.subnet_of(r) for r in REDES_LOCALES):
            raise EntradaInvalida(f"«{p[:60]}» no es de una red local: por este canal no entra nadie de fuera.")
        t = str(red.network_address) if red.prefixlen == red.max_prefixlen else str(red)
        if t not in out:
            out.append(t)
    return out


def viene_de(ip: str, origenes) -> bool:
    """¿Está `ip` en alguna de esas máquinas o redes? Lo que no se entiende no cuenta."""
    d = ip_de(ip)
    if d is None:
        return False
    for o in origenes or ():
        try:
            red = ipaddress.ip_network(o)
        except ValueError:
            continue
        if red.version == d.version and d in red:
            return True
    return False
