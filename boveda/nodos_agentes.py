"""Identidad de los nodos de agente: `tailscale whois` sobre la IP que llama al canal de agentes.

POR QUÉ `whois` Y NO UNA CABECERA. Detrás de `tailscale serve`, la web ve todas las peticiones desde
127.0.0.1 y lo único que sabe del cliente son cabeceras. Un nodo etiquetado no tiene login de persona,
así que la cabecera `Tailscale-User-Login` no le sirve de identidad. El canal de agentes escucha
directamente en una IP de la tailnet (sin `serve`): la IP del que llama es la del nodo, y `tailscale
whois` la resuelve con las claves de la tailnet. Nada de lo que mande el cliente cuenta.

Falla cerrado: si whois no responde, no devuelve un nodo o el nodo no tiene una de las etiquetas
configuradas, la petición se rechaza. Solo se guardan en caché los aciertos, un minuto.
"""
import ipaddress
import json
import subprocess

TTL_S = 60
ORDEN_WHOIS = ["tailscale", "whois", "--json"]


def _whois_tailscale(ip: str) -> dict:
    """La respuesta de `tailscale whois --json IP`. Cualquier fallo lanza excepción."""
    r = subprocess.run([*ORDEN_WHOIS, ip], capture_output=True, text=True, timeout=5,
                       env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"})
    if r.returncode != 0:
        raise RuntimeError("tailscale whois falló")
    return json.loads(r.stdout)


class Nodos:
    def __init__(self, etiquetas, reloj, whois=None):
        self.etiquetas = frozenset(etiquetas)
        self._whois = whois or _whois_tailscale
        self._reloj = reloj
        self._cache: dict = {}

    def comprobar(self, ip: str) -> tuple:
        """-> (admitido, nombre del nodo si lo es; motivo si no)."""
        try:
            direccion = ipaddress.ip_address(ip)
        except ValueError:
            return False, "dirección no válida"
        if direccion.is_loopback or direccion.is_unspecified:
            return False, "no viene de la tailnet"
        ahora = self._reloj()
        hit = self._cache.get(str(direccion))
        if hit and hit[0] > ahora:
            return True, hit[1]
        try:
            nodo = (self._whois(str(direccion)) or {}).get("Node") or {}
        except Exception:  # noqa: BLE001 - cualquier fallo de whois es «no sé quién es»
            return False, "no se pudo identificar el nodo"
        etiquetas = nodo.get("Tags") or []
        if not isinstance(etiquetas, list) or not self.etiquetas.intersection(etiquetas):
            return False, "el nodo no tiene una etiqueta de agente"
        nombre = str(nodo.get("Name") or "")
        self._cache[str(direccion)] = (ahora + TTL_S, nombre)
        return True, nombre
