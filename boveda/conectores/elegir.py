"""Qué transporte usa el motor para llegar a un CT (0.5).

  · Con nodos conectados desde la web («Nodos», `boveda/nodos_conexion.py`): la ORDEN FORZADA de cada nodo
    (`operaciones.Orden`), con la clave de la bóveda y la huella de servidor que confirmó la persona. Es lo que
    acepta un nodo preparado con `arranque-proxmox.sh --solo-nodo`: ni shell ni `pct exec` libre.
  · Sin nodos conectados: el ssh + `pct exec` de las herramientas de antes (`proxmox.ProxmoxSsh`), para quien aún
    entra en sus nodos así.

El motor sabe dónde están los nodos conectados por `BOVEDA_NODOS_CONECTADOS` (el fichero del estado), que le pone
`boveda/motor/paquete.py`. Si la topología del repo de datos no dice en qué nodo vive un CT y hay UN solo nodo
conectado, es ese: así una bóveda de un solo nodo no necesita `boveda.yaml`.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import pathlib

from .. import nodos_conexion as NC
from ..motor import datos as _datos
from ..motor import registro as _registro
from . import operaciones as op
from . import proxmox

VARIABLE = "BOVEDA_NODOS_CONECTADOS"


def _estado_de_nodos() -> pathlib.Path | None:
    f = os.environ.get(VARIABLE, "").strip()
    return pathlib.Path(f).parent if f else None


def conexiones(estado: pathlib.Path) -> dict:
    """{nodo: operaciones.Conexion} de los nodos conectados. Falla cerrado si el fichero no vale."""
    clave = estado / NC.CLAVE
    kh = estado / NC.KNOWN_HOSTS
    return {n: op.Conexion(host=d["host"], clave=clave, known_hosts=kh, puerto=d["puerto"])
            for n, d in NC.cargar(estado).items()}


def topologia_con_nodos(topo: _datos.Topologia, nodos: dict) -> _datos.Topologia:
    if topo.nodo_por_defecto or len(nodos) != 1:
        return topo
    return dataclasses.replace(topo, nodo_por_defecto=next(iter(nodos)))


def conector(topologia: _datos.Topologia | None = None, opciones: tuple = proxmox.OPCIONES_ESCRITOR):
    """El transporte para esta ejecución del motor (ver el docstring del módulo)."""
    topo = topologia if topologia is not None else _datos.datos().topologia
    estado = _estado_de_nodos()
    if estado is not None:
        try:
            nodos = conexiones(estado)
        except NC.ErrorNodos as e:
            raise op.ErrorConexion(f"los nodos conectados no se pueden leer: {e}") from None
        if nodos:
            return OrdenFirmada(nodos, topologia_con_nodos(topo, nodos), estado)
    return proxmox.ProxmoxSsh(topo, opciones=opciones)


# ── lo último que se mandó a cada nodo (sin la serie): para saber si un ensayo tiene que mandar algo ─────
MODO_SI_CAMBIA = "si-cambia"
ENVIADAS = "nodos-config-enviada.json"


def huella_registro(d: _datos.Datos, nodo: str) -> str:
    """La huella de la configuración de `nodo` que sale del registro de ahora, sin serie (la serie cambia siempre)."""
    return hashlib.sha256(op.serializar(op.configuracion_nodo(d, nodo)).encode("utf-8")).hexdigest()


def enviadas(estado: pathlib.Path) -> dict:
    try:
        v = json.loads((estado / ENVIADAS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}                      # sin fichero o roto: el ensayo vuelve a mandar, que es lo seguro
    return v if isinstance(v, dict) else {}


def apuntar_enviada(estado: pathlib.Path, nodo: str, huella: str) -> None:
    datos = {**enviadas(estado), nodo: huella}
    ruta = estado / ENVIADAS
    tmp = ruta.with_name(f".tmp-{ENVIADAS}")
    try:
        tmp.write_text(json.dumps(datos, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.chmod(0o600)
        os.replace(tmp, ruta)
    except OSError:
        pass                           # no apuntarlo solo hace que el próximo ensayo vuelva a mandar


# ── la configuración firmada, al día antes de operar en un nodo ─────────────────────────────────────

class OrdenFirmada(op.Orden):
    """La orden forzada que, antes de la PRIMERA operación en cada nodo de esta ejecución, le manda la configuración
    firmada que sale del registro de ahora (`boveda/nodos_config.py`). Así un programa declarado en la web llega al
    nodo sin un paso a mano. Firmar necesita la identidad: solo se hace si el motor la tiene (`SOPS_AGE_KEY`, con la
    bóveda desbloqueada). Sin ella, la operación sigue con la configuración que ya tenga el nodo."""

    def __init__(self, conexiones_: dict, topologia, estado: pathlib.Path):
        super().__init__(conexiones_, topologia)
        self.estado = estado
        self._al_dia: set = set()
        # 0.5: un destino que no es un guest de un nodo conectado (una máquina con nombre, un host) va por ssh o en
        # local, como sin nodos (docs/MAQUINAS.md). Antes fallaba: la orden forzada solo sirve guest de sus nodos.
        self._directo = proxmox.ProxmoxSsh(topologia)

    def lugar(self, ct) -> op.Lugar:
        s = str(ct)
        if not s.isdigit() and self.topologia.es_host(s) and s not in self.conexiones:
            return self._directo.lugar(s)
        return super().lugar(ct)

    def _por_directo(self, lugar: op.Lugar) -> bool:
        return lugar.objetivo == "nodo" and lugar.nodo not in self.conexiones

    def asegurar_configuracion(self, nodo: str) -> str | None:
        """Manda la configuración de `nodo` si aún no se mandó en esta ejecución. -> la confirmación del nodo, o None."""
        if nodo in self._al_dia or nodo not in self.conexiones:
            return None
        # Lo pone boveda/motor/paquete.py: «1» al aplicar (siempre firma) y «si-cambia» en un ensayo (0.4.12), que
        # solo firma si el registro ya no es lo que tiene el nodo. Sin eso el nodo no deja leer la ruta de un programa
        # recién creado y el ensayo falla. Lo que se manda es lo mismo que mandaría «Entregar»: nada nuevo.
        modo = os.environ.get("BOVEDA_FIRMAR_NODOS")
        if modo not in ("1", MODO_SI_CAMBIA) or not os.environ.get("SOPS_AGE_KEY"):
            return None
        from .. import nodos_config as NCfg
        from .. import registros
        from .. import seguridad as S
        d = _datos.datos()
        d = dataclasses.replace(d, topologia=self.topologia)
        try:
            huella_reg = huella_registro(d, nodo)
        except (op.ErrorOrden, _datos.ErrorDatos, _registro.ErrorRegistro) as e:
            raise op.ConfiguracionNoValida(f"no pude preparar la configuración de {nodo}: {e}") from None
        if modo == MODO_SI_CAMBIA and enviadas(self.estado).get(nodo) == huella_reg:
            self._al_dia.add(nodo)
            return None
        # No se quita SOPS_AGE_KEY del entorno: sops la necesita después en este mismo proceso para leer los valores.
        try:
            identidad = S.extraer_claves(os.environ["SOPS_AGE_KEY"].encode("utf-8"))
        except ValueError:
            raise op.ConfiguracionNoValida("la identidad del motor no es válida: no se firma") from None
        try:
            serie = NCfg.serie_siguiente(self.estado, nodo)
            contenido = NCfg.generar(d, nodo, serie)
            confirmacion = NCfg.firmar_y_enviar(self.estado, nodo, contenido, identidad, self.conexiones[nodo])
        except (NCfg.ErrorNodos, op.ErrorOrden, _datos.ErrorDatos, _registro.ErrorRegistro) as e:
            raise op.ConfiguracionNoValida(f"no pude mandar la configuración firmada a {nodo}: {e}") from None
        finally:
            S.borrar(identidad)
        self._al_dia.add(nodo)
        apuntar_enviada(self.estado, nodo, huella_reg)
        auditoria = os.environ.get("BOVEDA_AUDITORIA", "").strip()
        if auditoria:
            registros.Auditoria(pathlib.Path(auditoria)).anotar(
                "nodo-configuracion", "motor", nodo=nodo, confirmacion=confirmacion,
                huella_config=hashlib.sha256(contenido).hexdigest()[:16])
        return confirmacion

    def _correr(self, lugar, op_, args, entrada, tope):
        if self._por_directo(lugar):
            return self._directo._correr(lugar, op_, args, entrada, tope)
        if op_ != op.of.OPERACION_CONFIGURAR:
            self.asegurar_configuracion(lugar.nodo)
        return super()._correr(lugar, op_, args, entrada, tope)
