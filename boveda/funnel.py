"""Criterio único de «hay funnel» para el estado de `tailscale serve` (`tailscale serve status --json`).

Lo usan el guion del nodo (`empaquetado/arranque-proxmox.sh`, que lo carga de la copia verificada en el propio
nodo, no del CT) y el ayudante del CT. Solo biblioteca estándar: el guion lo importa con `python3 -I`.

Regla: hay funnel si, bajo CUALQUIER clave que contiene «Funnel» y a CUALQUIER profundidad, hay un valor booleano
`true` (dentro de objetos y listas). El formato real es un mapa de «host:puerto» a bool, p. ej.
`"AllowFunnel": {"h:443": true}`. Un mapa o una lista sin ningún `true` no cuentan: `{"h:443": false}` no es funnel.

Falla cerrado: si el estado no se puede leer como un objeto JSON, `leer_estado` lanza ValueError, y quien lo llama
no sigue como si no hubiera funnel.
"""
import json


def leer_estado(crudo: str) -> dict:
    """El texto de `tailscale serve status --json` -> dict. ValueError si no es JSON o no es un objeto."""
    try:
        estado = json.loads(crudo)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("el estado de tailscale serve no es JSON")
    if not isinstance(estado, dict):
        raise ValueError("el estado de tailscale serve no es un objeto JSON")
    return estado


def _hay_true(valor) -> bool:
    """¿Hay un `true` booleano en `valor`, a cualquier profundidad (objetos y listas)?"""
    if valor is True:
        return True
    if isinstance(valor, dict):
        return any(_hay_true(v) for v in valor.values())
    if isinstance(valor, list):
        return any(_hay_true(v) for v in valor)
    return False


def hay_funnel(estado) -> bool:
    """¿Hay funnel en `estado` (el JSON ya leído)? Recorre todos los niveles, también las listas."""
    if isinstance(estado, dict):
        for clave, valor in estado.items():
            if isinstance(clave, str) and "Funnel" in clave and _hay_true(valor):
                return True
            if hay_funnel(valor):
                return True
    elif isinstance(estado, list):
        return any(hay_funnel(v) for v in estado)
    return False
