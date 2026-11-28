"""Llegar a un guest de Proxmox (o a un nodo) por ssh, como lo hacen hoy las herramientas de antes.

Dos juegos de opciones de ssh, porque hoy hay dos y la paridad compara argv:

  · OPCIONES_ESCRITOR: las de `ops/escribir-destino.py` (sin ControlMaster).
  · OPCIONES_DESPLEGADOR: las de `ops/desplegar-secretos.sh`. ControlMaster
    reutiliza UNA conexión por nodo: un despliegue abre entre 8 y 12, y cada
    handshake son 150-400 ms que no aportan nada.

Un destino es un guest (número) o una máquina a la que se entra directamente
(`ct: nodo1` o `ct: copias`: el fichero vive en el host). Quién es qué lo dice la
topología de los datos (`boveda.motor.datos`), no este fichero.

0.4: también las máquinas de `topologia.maquinas`, sin Proxmox: `ssh -p PUERTO -- usuario@máquina ORDEN`,
o, si es `local`, la orden en esta misma máquina (sin ssh ni shell intermedia).
"""
from __future__ import annotations

import os
import shlex

from ..motor import datos as _datos
from .base import Resultado, correr
from .operaciones import Guiones, Lugar, OrdenRechazada

OPCIONES_ESCRITOR = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=10")
# El socket de la conexión compartida va al directorio del usuario, no a /tmp: en /tmp otro usuario local puede
# crear antes el socket y hablar en nombre de la bóveda. Y la clave del nodo se comprueba sin aceptar claves nuevas:
# un nodo cuya clave no esté en known_hosts falla en vez de aceptarse solo.
_CONTROL = os.path.join(os.path.expanduser("~"), ".ssh", "boveda-ctl-%h-%p-%r")
OPCIONES_DESPLEGADOR = ("-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                        "-o", "ConnectTimeout=10", "-o", "ControlMaster=auto",
                        "-o", f"ControlPath={_CONTROL}", "-o", "ControlPersist=120")


ENTORNO_LOCAL = ("PATH", "HOME", "USER", "LOGNAME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "DOCKER_HOST")


def _protegidas() -> list:
    """Lo que un destino `local` no puede leer ni escribir: los datos y el estado de la bóveda (identidad, auditoría,
    acceso, pimienta) y las claves del usuario. El proceso es el de la bóveda: sin esto, un programa con destino
    local y `ruta` en el estado leería o pisaría lo que la protege."""
    casa = os.path.expanduser("~")
    rutas = [os.path.join(casa, d) for d in (".ssh", ".gnupg", ".config/sops", ".config/age",
                                              ".local/share/boveda")]
    for var in ("BOVEDA_DATOS", "BOVEDA_DIARIO", "BOVEDA_ESTADO"):
        if os.environ.get(var):
            rutas.append(os.environ[var])
    for var in ("BOVEDA_CERROJO", "BOVEDA_AUDITORIA", "BOVEDA_PIMIENTA", "HOMELAB_PIMIENTA", "BOVEDA_IDENTIDAD"):
        if os.environ.get(var):
            rutas.append(os.path.dirname(os.environ[var]))
    return [os.path.realpath(r) for r in rutas]


def _fuera_de_la_boveda(gargs: list) -> None:
    protegidas = _protegidas()
    for a in gargs:
        if isinstance(a, str) and a.startswith("/"):
            real = os.path.realpath(a)
            for p in protegidas:
                if real == p or real.startswith(p.rstrip("/") + "/"):
                    raise OrdenRechazada(f"un destino local no toca la bóveda ni las claves: {a}")


class ProxmoxSsh(Guiones):
    """El transporte de hoy: `ssh NODO "pct exec CT -- sh -c GUION _ ARGS"`. Las operaciones del motor
    (`Operaciones`) las lleva el mismo guion que la orden forzada, con los argumentos como parámetros
    posicionales; el valor va por stdin. Los métodos `script`, `orden` y `en_nodo` son los de siempre,
    para lo que aún no pasa por operaciones."""

    ssh = True

    def __init__(self, topologia: _datos.Topologia | None = None,
                 opciones: tuple = OPCIONES_ESCRITOR, ssh: str = "ssh"):
        self.topo = topologia if topologia is not None else _datos.datos().topologia
        self.opciones = tuple(opciones)
        self.ssh = ssh

    def lugar(self, ct) -> Lugar:
        if self.topo.es_host(str(ct)):
            return Lugar(_datos._nodo(str(ct), "destino"), "nodo")     # el fichero vive en la máquina
        g = _datos._guest(str(ct), "destino")
        return Lugar(self.topo.nodo_de(g), g)

    def _entrar(self, maquina: str) -> list | None:
        """El argv que lleva una orden a `maquina` por ssh, sin la orden; None si es esta misma (`local`)."""
        m = self.topo.maquinas.get(maquina)
        if m is None:
            return [self.ssh, *self.opciones, maquina]                 # como siempre: el nombre lo resuelve ssh
        if m.local:
            return None
        puerto = ["-p", str(m.puerto)] if m.puerto else []
        return [self.ssh, *self.opciones, *puerto, "--", m.ssh]

    def _local(self, lugar: Lugar) -> bool:
        m = self.topo.maquinas.get(lugar.nodo)
        return bool(m and m.local)

    def _por_ssh(self, lugar: Lugar) -> bool:
        return not self._local(lugar)

    def _entorno(self, lugar: Lugar) -> dict | None:
        """En local, la orden no hereda el entorno del motor (lleva SOPS_AGE_KEY cuando hay identidad abierta):
        solo lo que necesita un `docker compose` o un `systemctl --user`. Por ssh el entorno no viaja."""
        if not self._local(lugar):
            return None
        return {k: os.environ[k] for k in ENTORNO_LOCAL if k in os.environ} | {"LANG": "C.UTF-8"}

    def _llevar(self, maquina: str, orden: str) -> list:
        """argv para ejecutar el texto `orden` (una línea de shell) en `maquina`."""
        entrar = self._entrar(maquina)
        return ["sh", "-c", orden] if entrar is None else [*entrar, orden]

    def _argv(self, lugar: Lugar, guion: str, gargs: list, contenedor) -> list:
        """ssh a la máquina del guest, y dentro `pct exec` (o `qm guest exec`, en una VM), y el contenedor."""
        if lugar.objetivo == "nodo":
            maquina, prefijo = lugar.nodo, []
        else:
            maquina, prefijo = self._destino_lista(lugar.objetivo)
        if contenedor is not None:
            prefijo = [*prefijo, "docker", "exec", "-i", contenedor]
        entrar = self._entrar(maquina)
        if entrar is None:
            if contenedor is None:
                _fuera_de_la_boveda(gargs)
            return [*prefijo, "sh", "-c", guion, "_", *gargs]          # local: sin ssh, sin shell de más
        return [*entrar, shlex.join([*prefijo, "sh", "-c", guion, "_", *gargs])]

    def _destino_lista(self, guest) -> tuple[str, list]:
        """Como `_destino`, pero el prefijo como lista de argumentos (para `shlex.join`)."""
        g = _datos._guest(str(guest), "destino")
        if self.topo.es_vm(g):
            # --pass-stdin 1 NO es opcional: sin él `qm guest exec` no reenvía el guion ni el contenido.
            return self.topo.nodo_de(g), ["qm", "guest", "exec", g, "--pass-stdin", "1", "--"]
        return self.topo.nodo_de(g), ["pct", "exec", g, "--"]

    def _destino(self, guest) -> tuple[str, str]:
        """-> (máquina a la que se entra por ssh, prefijo de la orden allí)."""
        g = str(guest)
        if self.topo.es_host(g):
            return _datos._nodo(g, "destino"), ""
        g = _datos._guest(g, "destino")
        if self.topo.es_vm(g):
            # --pass-stdin 1 NO es opcional: sin él `qm guest exec` no reenvía
            # el script y la respuesta es éxito vacío (2026-08-28).
            return self.topo.nodo_de(g), f"qm guest exec {g} --pass-stdin 1 -- "
        return self.topo.nodo_de(g), f"pct exec {g} -- "

    def script(self, guest, script: str, timeout: int = 120) -> Resultado:
        """El guion por stdin a `sh -s` dentro del guest. Nada por argv."""
        maquina, prefijo = self._destino(guest)
        return correr(self._llevar(maquina, f"{prefijo}sh -s"), script, timeout)

    def orden(self, guest, comando: str, entrada: str | None = None, timeout: int = 120) -> Resultado:
        """`ssh NODO "pct exec CT -- <comando>"`, como el desplegador. El comando
        lo construye quien llama y no puede llevar valores: esos van por stdin."""
        maquina, prefijo = self._destino(guest)
        return correr(self._llevar(maquina, f"{prefijo}{comando}"), entrada, timeout)

    def en_nodo(self, nodo: str, comando: str, entrada: str | None = None, timeout: int = 120,
                juntar: bool = False) -> Resultado:
        """Una orden en el propio nodo: el cerrojo del desplegador vive allí, y el
        desplegador escribe él mismo su `pct exec CT -- …`."""
        return correr(self._llevar(_datos._nodo(nodo, "nodo"), comando), entrada, timeout, juntar)
