"""El destino es esta misma máquina: el taller, las pruebas y los guiones que
el motor ejecuta sobre ficheros locales. Mismo contrato que `ProxmoxSsh`: las operaciones
del motor las ejecuta el mismo guion de la orden forzada, con `sh -c` y, si hay contenedor,
`docker exec` delante."""
from __future__ import annotations

from .base import correr
from .operaciones import Guiones, Lugar


class Local(Guiones):
    def __init__(self, shell: str = "sh"):
        self.shell = shell

    def lugar(self, ct) -> Lugar:
        return Lugar("local", str(ct))

    def _argv(self, lugar: Lugar, guion: str, gargs: list, contenedor) -> list:
        prefijo = ["docker", "exec", "-i", contenedor] if contenedor is not None else []
        return [*prefijo, self.shell, "-c", guion, "_", *gargs]

    def script(self, guest, script: str, timeout: int = 120):
        return correr([self.shell, "-s"], script, timeout)

    def orden(self, guest, comando: str, entrada: str | None = None, timeout: int = 120):
        return correr([self.shell, "-c", comando], entrada, timeout)
