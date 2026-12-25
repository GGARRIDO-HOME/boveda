"""Dónde están los datos de la bóveda y cómo es el sitio que describen.

POR QUÉ EXISTE (paso 2a del plan de la bóveda completa, 2026-11-14): en
las herramientas de antes calculaban cada una sus rutas desde la raíz del repo
(`RAIZ / "ops/vault-mapa.yaml"`), y la topología —qué guest es una VM y en qué
nodo vive— estaba escrita en el código (`NODOS_VM`, `VMS`). Un motor que vive
en un paquete y sirve a cualquier sitio no puede saber ninguna de las dos cosas:
las lee de aquí.

    BOVEDA_DATOS   raíz del repo de datos (obligatoria)

En esa raíz, `boveda.yaml` (opcional) declara:

    disposicion:            # rutas relativas a la raíz; por defecto, las de las herramientas de antes
      mapa: ops/vault-mapa.yaml
      servicios: vault/sops/services.sops.env
      infra: vault/sops/infrastructure.sops.yaml
      huellas: vault/huellas.json
      plantillas: services/{servicio}/.env.template
    topologia:
      nodo_por_defecto: nodo1  # dónde vive un guest que no está en `nodos`
      nodos: {111: nodo2}    # guest -> nodo
      vms: [100, 111, 130]  # los guest que son VM (qm), no contenedor (pct)
      hosts: [copias]          # máquinas a las que se entra por ssh directamente
                            # (un destino con `ct: copias`); los nodos ya lo son
      maquinas:             # 0.4: cualquier máquina, sin Proxmox (un destino con `ct: web1`)
        web1: {ssh: despliegue@web1.ejemplo.org, puerto: 2222}
        portatil: local     # esta misma máquina, sin ssh

Sin `topologia`, nada que necesite llegar a un guest funciona: se dice, no se
supone un nodo.

    origen: boveda          # lo pone la bóveda al crear el repo (boveda/propio.py): su HEAD se vigila
    bases_de_datos:         # 0.4: lo que rota «Rotar» en modo postgres/mysql (antes, una tabla en el código)
      postgres_ct: 129      # el CT del clúster de PostgreSQL compartido
      postgres:
        app: {clave: PG_APP, ct: 118, base: app}            # rol -> clave del vault, CT del servicio, base
        fotos: {clave: PG_FOTOS, ct: 126, base: fotos, ct_bd: 126, contenedor: fotos_postgres, rol: postgres}
      mysql:
        aula: {clave: AULA_DB, ct: 902, base: aula, host: localhost}

Ninguna ruta de `disposicion` puede salir de la raíz: el fichero lo escribe
quien escribe los datos, y la bóveda descifra lo que esas rutas señalan.
"""
from __future__ import annotations

import os
import pathlib
import re
from dataclasses import dataclass, field

from . import enlaces

DISPOSICION = {
    "mapa": "ops/vault-mapa.yaml",
    "servicios": "vault/sops/services.sops.env",
    "infra": "vault/sops/infrastructure.sops.yaml",
    "huellas": "vault/huellas.json",
    "plantillas": "services/{servicio}/.env.template",
}
CONFIG = "boveda.yaml"
GUEST_OK = re.compile(r"^[0-9]{1,9}\Z")
# 0.7.2: dónde vive una base (`bases_de_datos`): un CT o un destino con nombre.
DONDE_BD = re.compile(r"^([0-9]{1,9}|[a-z][a-z0-9.-]{0,62})\Z")
# Un destino de ssh: [usuario@]máquina. Ni espacios ni un guion delante (ssh lo leería como opción).
SSH_OK = re.compile(r"^(?:[a-z_][a-z0-9_.-]{0,31}@)?[A-Za-z0-9][A-Za-z0-9.-]{0,252}\Z")
LOCAL = "local"
MAQUINA_OK = re.compile(r"^[a-z][a-z0-9.-]{0,62}\Z")      # el mismo nombre que admite la web (seguridad.MAQUINA)
NODO_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,62}\Z")


class ErrorDatos(Exception):
    pass


@dataclass(frozen=True)
class Topologia:
    nodo_por_defecto: str | None = None
    nodos: dict = field(default_factory=dict)      # "111" -> "nodo2"
    vms: frozenset = frozenset()                    # {"100", "111"}
    hosts: frozenset = frozenset()                  # {"copias"}: además de los nodos
    maquinas: dict = field(default_factory=dict)    # "web1" -> Maquina(ssh, puerto) o Maquina(local=True)

    def es_host(self, nombre) -> bool:
        """Si un destino `ct: <nombre>` es una máquina (un nodo, un host o una máquina declarada), no un guest."""
        n = str(nombre)
        return (n in self.hosts or n in self.maquinas or n in set(self.nodos.values())
                or n == self.nodo_por_defecto)

    def nodo_de(self, guest) -> str:
        g = str(guest)
        if g in self.maquinas:
            return g                                # una máquina es su propio «nodo»: su cerrojo vive en ella
        if g in self.nodos:
            return self.nodos[g]
        if not self.nodo_por_defecto:
            raise ErrorDatos(f"no se sabe en qué nodo vive el guest {g}: falta `topologia` en {CONFIG}")
        return self.nodo_por_defecto

    def es_vm(self, guest) -> bool:
        return str(guest) in self.vms


@dataclass(frozen=True)
class Maquina:
    """Cómo se llega a una máquina declarada en `topologia.maquinas`: por ssh (`ssh`, `puerto`) o sin ssh (`local`).
    0.7.1: `destino` («restringido» o «libre») si viene de la página «Destinos» y no de boveda.yaml: entonces el
    transporte es el de elegir.OrdenFirmada, con la clave de la bóveda, y no el ssh del sistema."""
    ssh: str = ""
    puerto: int | None = None
    local: bool = False
    destino: str = ""


def _maquina(nombre, crudo) -> Maquina:
    donde = f"topologia.maquinas.{nombre}"
    if crudo == LOCAL:
        return Maquina(local=True)
    if not isinstance(crudo, dict) or set(crudo) - {"ssh", "puerto"} or "ssh" not in crudo:
        raise ErrorDatos(f"{donde}: tiene que ser «local» o {{ssh: usuario@máquina, puerto: N}}")
    ssh, puerto = crudo["ssh"], crudo.get("puerto")
    if not isinstance(ssh, str) or not SSH_OK.match(ssh):
        raise ErrorDatos(f"{donde}.ssh: [usuario@]máquina, sin espacios ni guion delante: {ssh!r}")
    if puerto is not None and (isinstance(puerto, bool) or not isinstance(puerto, int) or not 1 <= puerto <= 65535):
        raise ErrorDatos(f"{donde}.puerto: un número de 1 a 65535: {puerto!r}")
    return Maquina(ssh=ssh, puerto=puerto)


@dataclass(frozen=True)
class Bases:
    """`bases_de_datos` de boveda.yaml. `postgres`: rol -> (clave, ct, base[, ct_bd, contenedor, rol_real]);
    `mysql`: rol -> (clave, ct, base, host). La misma forma que tenían las tablas del código."""
    postgres_ct: str | None = None
    postgres: dict = field(default_factory=dict)
    mysql: dict = field(default_factory=dict)


IDENT_BD = re.compile(r"^[a-z_][a-z0-9_]{0,62}\Z")
CLAVE_VAULT = re.compile(r"^[A-Z][A-Z0-9_]{0,63}\Z")
CONTENEDOR = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\Z")


def _bases(crudo) -> Bases:
    if crudo is None:
        return Bases()
    if not isinstance(crudo, dict) or set(crudo) - {"postgres_ct", "postgres", "mysql"}:
        raise ErrorDatos("`bases_de_datos` lleva postgres_ct, postgres y mysql")

    def campo(donde, d, k, regla, obligatorio=True):
        v = d.get(k)
        if v is None and not obligatorio:
            return None
        v = str(v) if isinstance(v, int) and not isinstance(v, bool) else v
        if not isinstance(v, str) or not regla.match(v):
            raise ErrorDatos(f"{donde}.{k} no vale: {v!r}")
        return v

    pg = {}
    for rol, d in (crudo.get("postgres") or {}).items():
        donde = f"bases_de_datos.postgres.{rol}"
        if not isinstance(rol, str) or not IDENT_BD.match(rol) or not isinstance(d, dict) or \
                set(d) - {"clave", "ct", "base", "ct_bd", "contenedor", "rol"}:
            raise ErrorDatos(f"{donde}: rol en minúsculas y {{clave, ct, base[, ct_bd, contenedor, rol]}}")
        spec = (campo(donde, d, "clave", CLAVE_VAULT), campo(donde, d, "ct", DONDE_BD), campo(donde, d, "base", IDENT_BD))
        extra = (campo(donde, d, "ct_bd", DONDE_BD, False), campo(donde, d, "contenedor", CONTENEDOR, False),
                 campo(donde, d, "rol", IDENT_BD, False))
        pg[rol] = spec + extra if any(extra) else spec
    my = {}
    for rol, d in (crudo.get("mysql") or {}).items():
        donde = f"bases_de_datos.mysql.{rol}"
        if not isinstance(rol, str) or not IDENT_BD.match(rol) or not isinstance(d, dict) or \
                set(d) - {"clave", "ct", "base", "host"}:
            raise ErrorDatos(f"{donde}: rol en minúsculas y {{clave, ct, base, host}}")
        my[rol] = (campo(donde, d, "clave", CLAVE_VAULT), campo(donde, d, "ct", DONDE_BD), campo(donde, d, "base", IDENT_BD),
                   campo(donde, d, "host", NODO_OK, False) or "localhost")
    ct = crudo.get("postgres_ct")
    if ct is not None and not DONDE_BD.match(str(ct)):
        raise ErrorDatos(f"bases_de_datos.postgres_ct: guest o destino inválido {ct!r}")
    return Bases(postgres_ct=str(ct) if ct is not None else None, postgres=pg, mysql=my)


def _relativa(nombre: str, valor) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ErrorDatos(f"disposicion.{nombre} tiene que ser una ruta")
    partes = pathlib.PurePosixPath(valor).parts
    if valor.startswith("/") or ".." in partes or "\\" in valor or "\0" in valor:
        raise ErrorDatos(f"disposicion.{nombre} tiene que ser relativa y quedarse dentro de la raíz: {valor!r}")
    return valor


def _guest(valor, donde: str) -> str:
    g = str(valor)
    if not GUEST_OK.match(g):
        raise ErrorDatos(f"{donde}: guest inválido {valor!r}")
    return g


def _nodo(valor, donde: str) -> str:
    if not isinstance(valor, str) or not NODO_OK.match(valor):
        raise ErrorDatos(f"{donde}: nodo inválido {valor!r}")
    return valor


def _topologia(crudo) -> Topologia:
    if crudo is None:
        return Topologia()
    if not isinstance(crudo, dict):
        raise ErrorDatos("`topologia` tiene que ser un diccionario")
    desconocidas = set(crudo) - {"nodo_por_defecto", "nodos", "vms", "hosts", "maquinas"}
    if desconocidas:
        raise ErrorDatos(f"`topologia` no conoce: {', '.join(sorted(map(str, desconocidas)))}")
    defecto = crudo.get("nodo_por_defecto")
    nodos = crudo.get("nodos") or {}
    vms = crudo.get("vms") or []
    hosts = crudo.get("hosts") or []
    maquinas = crudo.get("maquinas") or {}
    if (not isinstance(nodos, dict) or not isinstance(vms, list) or not isinstance(hosts, list)
            or not isinstance(maquinas, dict)):
        raise ErrorDatos("`topologia.nodos` y `topologia.maquinas` son diccionarios; `vms` y `hosts`, listas")
    ocupados = {str(n) for n in nodos.values()} | {str(h) for h in hosts} | ({str(defecto)} if defecto else set())
    for nombre in maquinas:
        if GUEST_OK.match(str(nombre)):
            raise ErrorDatos(f"topologia.maquinas: «{nombre}» es un número (se confundiría con un guest)")
        if not isinstance(nombre, str) or not MAQUINA_OK.match(nombre):
            raise ErrorDatos(f"topologia.maquinas: «{nombre}» (minúsculas, cifras, punto y guion; empieza por letra)")
        if nombre in ocupados:
            # Si no, los `pct exec` de los guests de ese nodo irían a la máquina declarada (o a local).
            raise ErrorDatos(f"topologia.maquinas: «{nombre}» ya es un nodo o un host")
    return Topologia(
        maquinas={str(n): _maquina(n, c) for n, c in maquinas.items()},
        nodo_por_defecto=_nodo(defecto, "topologia.nodo_por_defecto") if defecto is not None else None,
        nodos={_guest(g, "topologia.nodos"): _nodo(n, f"topologia.nodos.{g}") for g, n in nodos.items()},
        vms=frozenset(_guest(g, "topologia.vms") for g in vms),
        hosts=frozenset(_nodo(h, "topologia.hosts") for h in hosts))


@dataclass(frozen=True)
class Datos:
    raiz: pathlib.Path
    disposicion: dict = field(default_factory=lambda: dict(DISPOSICION))
    topologia: Topologia = field(default_factory=Topologia)
    bases: "Bases" = field(default_factory=lambda: Bases())

    def _ruta(self, nombre: str) -> pathlib.Path:
        return self.raiz / self.disposicion[nombre]

    @property
    def mapa(self) -> pathlib.Path:
        return self._ruta("mapa")

    @property
    def servicios(self) -> pathlib.Path:
        return self._ruta("servicios")

    @property
    def infra(self) -> pathlib.Path:
        return self._ruta("infra")

    @property
    def huellas(self) -> pathlib.Path:
        return self._ruta("huellas")

    def plantilla(self, servicio: str) -> pathlib.Path:
        if not re.match(r"^[a-z0-9][a-z0-9-]*$", servicio):
            raise ErrorDatos(f"nombre de servicio inválido: {servicio!r}")
        ruta = self.raiz / self.disposicion["plantillas"].format(servicio=servicio)
        try:
            enlaces.exigir_sin_enlaces(self.raiz, ruta)
        except enlaces.EsEnlace as e:
            raise ErrorDatos(str(e)) from None
        return ruta

    def relativa(self, ruta: pathlib.Path) -> str:
        return str(pathlib.Path(ruta).relative_to(self.raiz))

    @classmethod
    def desde(cls, raiz) -> "Datos":
        raiz = pathlib.Path(raiz).resolve()
        if not raiz.is_dir():
            raise ErrorDatos(f"{raiz} no es un directorio")
        disposicion, topologia, bases = dict(DISPOSICION), Topologia(), Bases()
        config = raiz / CONFIG
        if config.exists():
            import yaml
            try:
                crudo = yaml.safe_load(config.read_text()) or {}
            except yaml.YAMLError as e:
                raise ErrorDatos(f"{CONFIG} no es YAML válido: {e}") from None
            if not isinstance(crudo, dict):
                raise ErrorDatos(f"{CONFIG} tiene que ser un diccionario")
            desconocidas = set(crudo) - {"disposicion", "topologia", "origen", "bases_de_datos"}
            if desconocidas:
                raise ErrorDatos(f"{CONFIG} no conoce: {', '.join(sorted(map(str, desconocidas)))}")
            if "origen" in crudo and crudo["origen"] != "boveda":
                raise ErrorDatos(f"{CONFIG}: origen tiene que ser «boveda» (o no ir), no {crudo['origen']!r}")
            propia = crudo.get("disposicion") or {}
            if not isinstance(propia, dict):
                raise ErrorDatos("`disposicion` tiene que ser un diccionario")
            for nombre, valor in propia.items():
                if nombre not in DISPOSICION:
                    raise ErrorDatos(f"`disposicion` no conoce «{nombre}»")
                disposicion[nombre] = _relativa(nombre, valor)
            if "{servicio}" not in disposicion["plantillas"]:
                raise ErrorDatos("disposicion.plantillas tiene que llevar {servicio}")
            topologia = _topologia(crudo.get("topologia"))
            bases = _bases(crudo.get("bases_de_datos"))
        return cls(raiz=raiz, disposicion=disposicion, topologia=topologia, bases=bases)


def datos() -> Datos:
    """Los datos que señala BOVEDA_DATOS. Se leen en cada llamada: las pruebas y
    los envoltorios cambian la variable entre una herramienta y otra."""
    raiz = os.environ.get("BOVEDA_DATOS", "").strip()
    if not raiz:
        raise ErrorDatos("falta BOVEDA_DATOS: la raíz del repo de datos de la bóveda")
    return con_destinos(con_nodo_conectado(Datos.desde(raiz)))


def con_destinos(d: Datos) -> Datos:
    """0.7.1: los destinos de la página «Destinos» (boveda/destinos.py, junto a los nodos conectados) son máquinas de la
    topología, como las de `topologia.maquinas`: así un `ct: vps-web` del mapa vale sin tocar boveda.yaml. Un destino
    gana a una máquina de boveda.yaml con el mismo nombre (así se migra). Un nombre que ya es de un nodo o de un host
    no entra: sus guests irían a otro sitio. Un fichero que no se puede leer no cambia nada: el transporte ya falla
    cerrado con él."""
    f = os.environ.get("BOVEDA_NODOS_CONECTADOS", "").strip()
    if not f:
        return d
    from .. import destinos as DS
    try:
        destinos = DS.cargar(pathlib.Path(f).parent)
    except DS.ErrorDestinos:
        return d
    if not destinos:
        return d
    t = d.topologia
    ocupados = set(t.nodos.values()) | set(t.hosts) | ({t.nodo_por_defecto} if t.nodo_por_defecto else set())
    nuevas = {n: Maquina(ssh=f"{x['usuario']}@{x['host']}", puerto=x["puerto"], destino=x["modo"])
              for n, x in destinos.items() if n not in ocupados}
    import dataclasses
    return dataclasses.replace(d, topologia=dataclasses.replace(t, maquinas={**t.maquinas, **nuevas}))


def con_nodo_conectado(d: Datos) -> Datos:
    """0.5: si `boveda.yaml` no dice en qué nodo viven los guests y hay UN solo nodo conectado desde la web
    (boveda/nodos_conexion.py, por BOVEDA_NODOS_CONECTADOS), ese es el nodo por defecto. Con dos o más, o con la
    topología escrita, no se toca nada. Un fichero de nodos que no se puede leer no cambia la topología: el
    transporte (boveda/conectores/elegir.py) ya falla cerrado con él."""
    f = os.environ.get("BOVEDA_NODOS_CONECTADOS", "").strip()
    if not f or d.topologia.nodo_por_defecto:
        return d
    from .. import nodos_conexion as NC
    try:
        nodos = NC.cargar(pathlib.Path(f).parent)
    except NC.ErrorNodos:
        return d
    if len(nodos) != 1:
        return d
    import dataclasses
    return dataclasses.replace(d, topologia=dataclasses.replace(d.topologia, nodo_por_defecto=next(iter(nodos))))
