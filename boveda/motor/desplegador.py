"""Desplegador de secretos: lleva el .env renderado desde SOPS a un CT.

Reescritura en Python de las herramientas de antes (`ops/desplegar-secretos.sh`, paso 2d del plan de la bóveda completa).
Hace lo mismo, en el mismo orden, con los mismos mensajes. Lo que cambia (paso 10.9):

  · Cada paso remoto es una OPERACIÓN del motor (`boveda.conectores.operaciones`): leer, escribir con la
    huella previa, recrear, reiniciar, estado, contenedores, prueba HTTP, cerrojo. El transporte lo decide el
    conector: la orden forzada en producción, o el ssh+pct de hoy para las herramientas de antes (hasta el paso 13).
  · El .env se parchea en memoria: se lee, y lo que se escribe es el render completo. La escritura lleva la
    huella de lo leído: si el fichero cambió entre la comparación y el despliegue, no se escribe.
  · La copia previa (.bak-<sello>, retención 2) la hace la propia escritura, con el sello de este
    despliegue. Así `--rollback <sello>` encuentra la copia que dice el mensaje final.
  · El cerrojo vive en el nodo, como operación (`cerrojo_*`), con el mismo fichero de siempre.

Flujo: cerrojo en el nodo → lectura y comparación → escritura con copia previa → reinicio → healthcheck →
prueba funcional → soltar el cerrojo. Por defecto es ensayo: compara sin tocar nada.

Dos campos OPCIONALES del despliegue en el registro (docs/ESQUEMA.md): `reinicio` (compose por defecto,
systemd o ninguno) y `prueba_funcional`. Sin ellos no se pide nada nuevo: compose es lo de siempre, y la
prueba no existe. `ninguno` salta el reinicio y el healthcheck; la prueba no admite `ninguno`.

    python -m boveda.motor.desplegador 118              # ensayo
    python -m boveda.motor.desplegador 118 --previa     # ensayo que además sale con 3 si --aplicar se negaría
    python -m boveda.motor.desplegador 118 --aplicar    # despliega
    python -m boveda.motor.desplegador 118 --rollback 20260822-153000 --aplicar
    python -m boveda.motor.desplegador 118 --reiniciar [--servicio X] --aplicar
    python -m boveda.motor.desplegador 118 --ct-destino 121 --aplicar   # el programa de 118, en el CT 121
    python -m boveda.motor.desplegador 917 --solo scraper --aplicar     # de ese CT, solo ese programa (se puede repetir)
    python -m boveda.motor.desplegador 917 --de app_token --aplicar     # de ese CT, solo los que usan ese secreto

`--solo` y `--de` (0.17.0): sin ellos se escriben y reinician TODOS los programas del CT, aunque solo cambie uno. Los que
no se eligen ni se leen: lo que les pase no para a los demás.

`--ct-destino N` (2026-11-16, para redesplegar un .env en un CT restaurado con otro ID): despliega el programa
del CT de origen en el CT N. Solo con `--aplicar`, nunca con --rollback ni --reiniciar. N tiene que ser un guest
válido y no estar en la lista fija de prohibidos (BOVEDA_AGENTES_PROHIBIDOS, si está definida). El diario anota
el origen y el destino. Sin la opción, nada cambia.
"""
from __future__ import annotations

import hashlib
import os
import re
import socket
import sys
import time

from . import datos as _datos
from . import diario as _diario
from . import registro, render
from .contrato import SE_PERDERIAN
from ..conectores import operaciones as _op
from ..conectores import orden_forzada as _of
from ..conectores import elegir, proxmox

VERDE, ROJO, AMAR, GRIS, FIN = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"
LOCK = _of.CERROJO                  # el cerrojo del desplegador vive en el nodo: lo define la orden forzada
SELLO = re.compile(r"^[0-9]{8}-[0-9]{6}\Z")
TRANSITORIO = re.compile(r"starting|Restarting|activating|deactivating|Created|Exited|^inactive$", re.I | re.M)
TIEMPO = 1800          # el .sh no ponía límite; esto solo evita colgarse para siempre
CT_DESTINO = re.compile(r"[1-9][0-9]{0,5}")       # el mismo guest que admite la web (BOVEDA_AGENTES_PROHIBIDOS)


class Salir(Exception):
    def __init__(self, codigo: int):
        self.codigo = codigo


def out(texto: str = "") -> None:
    print(texto, flush=True)


def err(texto: str = "") -> None:
    print(texto, file=sys.stderr, flush=True)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# 0.15.0: Kubernetes. Un Secret es la ruta /kubernetes/ESPACIO/SECRET de la máquina que tiene kubectl.
ESPERA_KUBERNETES = 45               # miradas, de 3 segundos y lo que tarde la respuesta: unos 3 minutos

_k8s = _of.de_kubernetes


def _corre_con_lo_viejo(e: dict) -> bool:
    """¿Hay algo en marcha desde antes del último cambio del Secret? (El entorno se lee al arrancar.)"""
    return any(c["reinicia"] and c["desde"] is not None and e["cambiado"] is not None and c["desde"] < e["cambiado"]
               for c in e["usan"])


def _caidas(e: dict) -> list:
    """Lo que no está en marcha, con cuántos pods y por qué: «deployment/api 0/2 CrashLoopBackOff»."""
    return [f"{c['carga']} {c['listos']}/{c['quiere']} {c['motivo']}".rstrip() for c in e["usan"]
            if c["reinicia"] and (not c["lista"] or c["motivo"])]


def _sano(e) -> bool:
    return e is not None and not _corre_con_lo_viejo(e) and not _caidas(e)


# Lo que se puede confirmar con --quitar. Con punto o guion también (`FOO.BAR`): son nombres que una máquina puede tener, y
# sin poder confirmarlos el despliegue quedaba bloqueado para siempre (auditoría 2026-12). `SERVICIO:VAR` vale solo para
# el .env de ese programa.
VAR_ENV = re.compile(r"(?:[a-z0-9][a-z0-9-]{0,63}:)?(?=.{1,128}\Z)[A-Za-z_][A-Za-z0-9_]*(?:[.-][A-Za-z0-9_]+)*")
AJENO = re.compile(r"[a-z0-9][a-z0-9-]{0,63}:[A-Z0-9_]{1,64}")
PROGRAMA = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
SECRETO = re.compile(r"[a-z0-9_]{1,64}")
EXPORT = re.compile(r"\Aexport[ \t]+")


class Desplegador:
    def __init__(self, ct: str, programa: str = "desplegar", conector=None, esperar=None):
        self.ct = ct
        self.programa = programa
        self.esperar = esperar or (lambda s: time.sleep(s))
        self.d = _datos.datos()
        self.c = conector or elegir.conector(self.d.topologia, opciones=proxmox.OPCIONES_DESPLEGADOR)
        self.nodo = ""
        self.ts = time.strftime("%Y%m%d-%H%M%S")
        self.lock_tomado = False
        self.quien = ""                # quién tomó el cerrojo: solo quien lo tomó puede soltarlo (B10)
        self.fallos_previos: list = []
        self.reinicios: dict = {}      # servicio -> compose | systemd | ninguno (ausente: compose)
        self.pruebas: dict = {}        # servicio -> prueba_funcional normalizada, si la declara
        self.leido: dict = {}          # ruta -> bytes leídos al comparar (None si no existía): base de la huella previa
        self.secundarios: list = []    # 0.8.7: [(servicio, ruta)] de los demás programas del CT, en orden del mapa
        self.origen: str = ""          # con --ct-destino: el CT del que sale el programa (self.ct es el destino)
        self.solo_ct: dict = {}        # 0.9.9: ruta -> variables que tiene la máquina y no la plantilla
        self.ajenos: dict = {}         # 0.9.10: programa -> secretos que pide su plantilla y el mapa no le destina
        self.ajenos_si: set = set()    # 0.9.10: los que la persona ha confirmado (--ajeno PROGRAMA:SECRETO)
        self.cambia: dict = {}         # 0.15.0, Kubernetes: ruta -> ¿es distinto lo que se escribiría?
        self.viejas: dict = {}         # ruta -> ¿hay pods que siguen con el Secret de antes?
        self.por_mirar: list = []      # [(servicio, ruta)] de lo reiniciado, para la salud
        self.quitar: set = set()       # 0.9.9: las de esas que la persona ha confirmado que sobran (--quitar VAR)
        self.solo: set = set()         # 0.17.0: los únicos programas que se tocan (--solo, --de); vacío, todos

    # ── lugares ──────────────────────────────────────────────────────────────
    def _ct(self):
        return self.c.lugar(self.ct)

    def _nodo(self):
        return self.c.lugar_nodo(self.nodo)

    def modo_de(self, svc: str) -> str:
        return self.reinicios.get(svc, "compose")

    def elegidos(self) -> list:
        """[(programa, ruta)] de lo que se toca: el principal del CT y sus secundarios, o los de --solo y --de."""
        return [(s, r) for s, r in [(self.svc, self.ruta), *self.secundarios] if not self.solo or s in self.solo]

    def sanos(self, servicios: list) -> bool:
        """La salud después de reiniciar. Con docker, mirar uno ya mira todos los contenedores del CT; una unidad de systemd hay que
        mirarla por su nombre (0.17.0: antes solo se miraba el principal, y otro que no arrancaba pasaba por bueno)."""
        mirar = [s for s in servicios if self.modo_de(s) not in ("ninguno", "kubernetes")]
        return all(self.healthcheck(self.ct, s) for i, s in enumerate(mirar or servicios[:1])
                   if not i or self.modo_de(s) == "systemd") and (not self.por_mirar or self.salud_kubernetes())

    # ── cerrojo ──────────────────────────────────────────────────────────────
    # El cerrojo es un fichero creado con noclobber en el nodo: atómico, y se sostiene hasta que el despliegue
    # termina. Un cerrojo de 0 bytes no identifica a nadie (lo dejó una implementación antigua): se retira.
    def tomar_lock(self) -> bool:
        quien = f"{os.getpid()}@{socket.gethostname()}:{int(time.time())}"
        self.quien = quien
        lugar = self._nodo()
        try:
            self.c.cerrojo_tomar(lugar, quien)
            self.lock_tomado = True
            return True
        except _op.CerrojoOcupado:
            pass
        except _op.ErrorOrden as e:
            err(f"{ROJO}No se pudo tomar el lock: {e}{FIN}")
            return False
        try:
            tamano, texto = self.c.cerrojo_leer(lugar)
        except _op.NoExiste:
            tamano, texto = 0, b""
        except _op.ErrorOrden as e:
            err(f"{ROJO}No se pudo leer el lock: {e}{FIN}")
            return False
        if tamano == 0:
            out(f"{AMAR}Lock huerfano (0 bytes): no identifica a ningun proceso.")
            out("Lo dejo la implementacion antigua, que creaba el fichero sin escribir dentro.")
            out(f"Se retira y se continua.{FIN}")
            try:
                self.c.cerrojo_soltar(lugar, self.quien)
                self.quien = f"{os.getpid()}@{socket.gethostname()}:{int(time.time())}"
                self.c.cerrojo_tomar(lugar, self.quien)
                self.lock_tomado = True
                return True
            except _op.ErrorOrden:
                out(f"{ROJO}Aun asi no se pudo tomar: alguien lo cogio en el intervalo.{FIN}")
                return False
        out(f"{ROJO}No se pudo tomar el lock. Lo tiene:{FIN}")
        out("\n".join("  " + l for l in texto.decode("utf-8", errors="replace").split("\n")))
        out(f"{AMAR}Si estas seguro de que no hay otro despliegue en curso:{FIN}")
        out(f"  ssh {self.nodo} rm -f {LOCK}")
        return False

    def soltar_lock(self) -> None:
        try:
            self.c.cerrojo_soltar(self._nodo(), self.quien)
        except _op.ErrorOrden:
            err(f"{AMAR}AVISO: no se pudo soltar el lock. Borralo a mano: ssh {self.nodo} rm -f {LOCK}{FIN}")

    # ── piezas ───────────────────────────────────────────────────────────────
    def render_env(self, svc: str) -> str | None:
        """El .env de `svc` en memoria. El motivo de un fallo del render sale a quien despliega."""
        try:
            r = render.renderizar(svc, self.d)
        except Exception as e:                                   # el .sh enseñaba la traza
            r = render.Render(1, avisos=[f"{type(e).__name__}: {e}"])
        if r.rc != 0:
            err(f"{ROJO}Error renderando {svc}:{FIN}")
            for linea in "\n".join(r.avisos).splitlines():
                err("    " + linea)
            return None
        self.ajenos[svc] = [n for n in r.ajenos if f"{svc}:{n}" not in self.ajenos_si]
        for linea in (l for l in r.avisos if "OJO:" in l):
            err("    " + linea.strip())
        if not r.texto:
            err(f"{ROJO}El render de {svc} salio VACIO. No se despliega.{FIN}")
            return None
        return r.texto

    def diff_envs(self, local: str, ct: str, ruta: str) -> bool:
        """Compara el .env renderado con el remoto, y guarda lo leído: es la huella previa del despliegue.
        Un CT inaccesible no es un .env vacío."""
        try:
            remoto_b = self.c.leer(self._ct(), ruta)
        except _op.NoExiste:
            self.leido[ruta] = None
            out(f"  {AMAR}NUEVO{FIN}  {ruta} no existe en CT{ct} (se creara)")
            return True
        except _op.ErrorOrden:
            out(f"  {ROJO}ERROR{FIN} no se pudo leer {ruta} en CT{ct} (¿CT parado o SSH caido?)")
            return False
        self.leido[ruta] = remoto_b
        remoto = remoto_b.decode("utf-8", errors="replace")
        remoto = "\n".join(l for l in remoto.split("\n") if not l.startswith("# ")) if _k8s(ruta) else remoto
        if not remoto and not _k8s(ruta):
            out(f"  {ROJO}ERROR{FIN} respuesta vacia del CT{ct} — no es lo mismo que un .env vacio")
            return False
        for linea in comparar(local, remoto):
            out(linea)
        self.solo_ct[ruta] = sorted(set(claves_env(remoto)) - set(claves_env(local)))
        return True

    def se_perderian(self) -> dict:
        """0.9.9: ruta -> variables de la máquina que el despliegue quitaría y nadie confirmó que sobran."""
        de = {self.ruta: self.svc, **{r: s for s, r in self.secundarios}}
        faltan = {r: [v for v in vs if v not in self.quitar and f"{de.get(r)}:{v}" not in self.quitar]
                  for r, vs in self.solo_ct.items()}
        return {r: vs for r, vs in faltan.items() if vs}

    def escribir_env(self, ct: str, ruta: str, texto: str) -> bool:
        """El .env entero, parcheado en memoria: se escribe con la huella de lo que se leyó al comparar.
        La copia previa .bak-<sello> la hace la escritura, si había algo que copiar."""
        previo_b = self.leido.get(ruta)
        previo = "nuevo" if previo_b is None else _sha(previo_b)
        if previo_b is not None:
            out(f"  {GRIS}backup: {ruta}.bak-{self.ts}{FIN}")
        try:
            self.c.escribir(self._ct(), ruta, texto.encode("utf-8"), "0600", previo, self.ts)
        except _op.ErrorOrden as e:
            err(f"  {ROJO}ERROR desplegando {ruta} en CT{ct}: {e}{FIN}")
            err(f"  {AMAR}Restaura con: {self.programa} {ct} --rollback {self.ts} --aplicar{FIN}")
            return False
        return True

    # ── 0.15.0: Kubernetes ───────────────────────────────────────────────────
    def mirar_kubernetes(self, svc: str, ruta: str, texto: str) -> bool:
        """Antes de escribir: si el Secret se puede escribir, si cambia algo y quién lo usa. False si se negaría."""
        try:
            quiere = {k: v for k, v in _of.datos_de_env(texto).items()}
        except _of.Parada as e:
            out(f"  {ROJO}ERROR{FIN} la plantilla de {svc}: {e}")
            return False
        try:
            e = self.c.kubernetes_estado(self._ct(), ruta)
        except _op.ErrorOrden as x:
            out(f"  {ROJO}ERROR{FIN} no se pudo mirar {ruta}: {x}")
            return False
        if e["impide"]:
            out(f"  {ROJO}NO SE DESPLIEGA{FIN} {ruta}: {e['impide']}")
            return False
        for c in e["usan"]:
            # La receptora también se niega, pero al escribir: aquí, antes de tocar ninguno.
            faltan = sorted(set(c["exige"]) & set(e["claves"]) - set(quiere))
            if faltan:
                out(f"  {ROJO}NO SE DESPLIEGA{FIN} {ruta}: {c['carga']} no arranca sin {', '.join(faltan)}. Quítalo antes de su despliegue")
                return False
        leido = self.leido.get(ruta)
        self.cambia[ruta] = leido is None or _of.datos_de_env(leido.decode("utf-8", errors="replace")) != quiere
        if e["repone"]:
            out(f"  {AMAR}OJO{FIN} ese Secret lo puso {e['repone']}: la próxima vez que despliegue puede volver el valor de antes")
        if e["fuera"]:
            out(f"  {GRIS}no se tocan (no caben en un .env): {', '.join(e['fuera'])}{FIN}")
        if self.modo_de(svc) != "ninguno":
            solas = [c["carga"] for c in e["usan"] if not c["reinicia"]]
            self.viejas[ruta] = _corre_con_lo_viejo(e)
            out(f"  {GRIS}lo usan: {', '.join(c['carga'] for c in e['usan']) or 'nadie todavía'}{FIN}")
            caidas = _caidas(e)
            if caidas:
                # Ya estaba así: no es cosa de esta entrega (que puede ser de otro servicio), pero callarlo sería decir que va bien.
                out(f"  {AMAR}OJO{FIN} ya no estaba en marcha antes de tocar nada: {', '.join(caidas)}")
            if solas:
                out(f"  {AMAR}OJO{FIN} no los reinicia la bóveda, hazlo tú: {', '.join(solas)}")
        return True

    def toca(self, ruta: str) -> bool:
        """En Kubernetes, un Secret que no cambia ni se escribe ni reinicia nada: en un clúster hay muchos. Un .env, siempre."""
        return not _k8s(ruta) or self.cambia.get(ruta, True)

    def _reiniciar_kubernetes(self, svc: str, ruta: str, forzar: bool) -> bool:
        if not (forzar or self.toca(ruta) or self.viejas.get(ruta)):
            out(f"  {GRIS}{svc}: sin cambios, no se reinicia nada{FIN}")
            return True
        try:
            cargas = self.c.kubernetes_reiniciar(self._ct(), ruta)
        except _op.ErrorOrden as e:
            err(f"  {ROJO}ERROR: no se reinició lo que usa {ruta} ({e}).{FIN}")
            return False
        self.por_mirar.append((svc, ruta))
        out(f"  {GRIS}kubernetes: {', '.join(cargas) or 'nadie lo usa todavía'}{' reiniciado' if cargas else ''}{FIN}")
        return True

    def salud_kubernetes(self) -> bool:
        """Espera a que lo reiniciado corra con el Secret de ahora: hasta 3 minutos, para todos a la vez. Tienen que salir dos
        miradas buenas seguidas: un pod puede arrancar y morir después."""
        estados, buenas = {}, 0
        for _ in range(ESPERA_KUBERNETES):
            for svc, ruta in self.por_mirar:
                try:
                    estados[svc] = self.c.kubernetes_estado(self._ct(), ruta)
                except _op.ErrorOrden:
                    estados[svc] = None
            buenas = buenas + 1 if all(_sano(e) for e in estados.values()) else 0
            if buenas == 2:
                for svc, e in estados.items():
                    out(f"  {VERDE}HEALTHY{FIN} {svc}: {len(e['usan'])} en marcha con el Secret de ahora")
                return True
            self.esperar(8 if buenas else 3)
        for svc, e in estados.items():
            if e is None:
                out(f"  {ROJO}UNHEALTHY{FIN} {svc}: el clúster no contesta")
            elif not _sano(e):
                out(f"  {ROJO}UNHEALTHY{FIN} {svc}: {', '.join(_caidas(e)) or 'sigue con el Secret de antes'}")
        return False

    def restart_service(self, ct: str, svc: str, ruta: str, forzar: bool = False) -> bool:
        """Recrear con compose (restart no relee el .env), o reiniciar la unidad de systemd."""
        modo = self.modo_de(svc)
        if modo == "ninguno":
            out(f"  {GRIS}reinicio: ninguno en {svc}. El servicio sigue con el .env anterior hasta que se reinicie a mano{FIN}")
            return True
        if modo == "kubernetes":
            return self._reiniciar_kubernetes(svc, ruta, forzar)
        unidad = self.unidades.get(svc, svc)
        lugar = self._ct()
        try:
            if modo == "systemd":
                self.c.reiniciar(lugar, unidad)
            else:
                try:
                    self.c.recrear(lugar, os.path.dirname(ruta))
                except _op.NoExiste:
                    # Sin fichero de compose en el directorio, lo de siempre era reiniciar la unidad.
                    self.c.reiniciar(lugar, unidad)
        except _op.ErrorOrden as e:
            err(f"  {ROJO}ERROR: el servicio no se reinicio ({e}).{FIN}")
            return False
        out(f"  {GRIS}{modo}: {unidad} recreado/reiniciado{FIN}")
        return True

    def tomar_referencia(self, ct: str) -> None:
        """Foto de lo que YA estaba roto: la pregunta no es «está todo perfecto»
        sino «lo he roto yo»."""
        if all(self.modo_de(s) == "kubernetes" for s, _ in self.elegidos()):
            return
        try:
            self.fallos_previos = [u for u in self.c.en_fallo(self._ct()) if u]
        except _op.ErrorOrden:
            raise Salir(1)
        if self.fallos_previos:
            out(f"  {GRIS}ya estaban en fallo antes: {' '.join(self.fallos_previos)}{FIN}")

    def prueba(self, ct: str, svc: str) -> bool:
        """La prueba funcional declarada del servicio, tras reiniciarlo. Sin declarar no hace nada.
        El código tiene que ser el esperado: una prueba que no responde (000) también falla."""
        pf = self.pruebas.get(svc)
        if not pf:
            return True
        try:
            codigo = self.c.prueba_http(self._ct(), pf["url"], int(pf["timeout"]))
        except _op.ErrorOrden:
            codigo = ""
        esperado = str(pf["espera"])
        if codigo == esperado:
            out(f"  {VERDE}✓{FIN} prueba funcional {svc}: HTTP {codigo}")
            return True
        out(f"  {ROJO}✗{FIN} prueba funcional {svc}: HTTP {codigo or 'sin respuesta'} (se esperaba {esperado})")
        return False

    def _estado(self, svc: str) -> str:
        """Las líneas de estado del servicio, como el healthcheck las lee: `nombre<TAB>estado` por contenedor,
        o `unidad active|activating|…|FALLIDA`. «» si no hay respuesta."""
        unidad = self.unidades.get(svc, svc)
        lugar = self._ct()
        try:
            if self.modo_de(svc) == "systemd":
                return self._unidad(lugar, unidad)
            cont = self.c.contenedores(lugar)
            if cont.docker:
                return "\n".join(f"{n}\t{s}" for n, s in cont.estados)
            fallidas = [f"{u} FALLIDA" for u in self.c.en_fallo(lugar)]
            return "\n".join([self._unidad(lugar, unidad), *fallidas])
        except _op.ErrorOrden:
            return ""

    def _unidad(self, lugar, unidad: str) -> str:
        s = self.c.estado(lugar, unidad)
        if s == "active":
            return f"{unidad} active"
        if s in ("activating", "deactivating", "reloading"):
            return f"{unidad} {s}"
        return f"{unidad} FALLIDA"

    def healthcheck(self, ct: str, svc: str) -> bool:
        """Sondea hasta 90 s y sale en cuanto nada está en estado transitorio
        (Created, Exited un instante al recrear, activating…). Contar 'Exited'
        como fallo desde el primer vistazo revirtió dos veces una rotación
        buena; rendirse a los 30 s, tres (el de fotos tarda más de 40)."""
        if self.modo_de(svc) == "ninguno":
            out(f"  {GRIS}sin healthcheck: reinicio ninguno en {svc}{FIN}")
            return True
        if self.modo_de(svc) == "kubernetes":
            return True                     # lo mira salud_kubernetes, de una vez para todos
        estado = ""
        for _ in range(30):
            estado = self._estado(svc)
            if estado and not TRANSITORIO.search(estado):
                break
            self.esperar(3)
        if not estado:
            out(f"  {ROJO}SIN RESPUESTA{FIN} no se pudo consultar el estado del CT{ct}")
            return False

        # Descontar lo que ya estaba roto de antes: solo importan los fallos NUEVOS.
        if self.fallos_previos:
            viejos = {f"{u} FALLIDA" for u in self.fallos_previos}
            estado = "\n".join(l for l in estado.split("\n") if l not in viejos)

        lineas = estado.split("\n")
        enfermos = sum(1 for l in lineas if re.search("unhealthy", l, re.I))
        parados = sum(1 for l in lineas if re.search(r"Exited|Restarting|Created|Dead|^inactive$|FALLIDA", l))
        total = sum(1 for l in lineas if l)
        if enfermos > 0 or parados > 0:
            out(f"  {ROJO}UNHEALTHY{FIN} {enfermos} enfermo(s), {parados} parado(s) de {total}")
            for l in lineas:
                if re.search(r"unhealthy|Exited|Restarting|Created|Dead|^inactive$|FALLIDA", l, re.I):
                    out("    " + l)
            return False

        # El contador de reinicios de Docker no admite interpretación: si sube en
        # una ventana de reposo, el contenedor se está muriendo aunque diga "Up".
        antes = self._reinicios()
        self.esperar(8)
        despues = self._reinicios()
        if antes and antes != despues:
            out(f"  {ROJO}UNHEALTHY{FIN} algun contenedor se esta reiniciando en bucle:")
            for nombre, cuenta in despues.items():
                if antes.get(nombre) != cuenta:
                    out(f"    ahora: {nombre} {cuenta}")
            out(f'  {AMAR}Mira los logs: ssh {self.nodo} "pct exec {ct} -- docker logs <nombre> --tail 30"{FIN}')
            return False
        out(f"  {VERDE}HEALTHY{FIN} {total} contenedor(es)/unidad(es), ninguno enfermo ni parado")
        return True

    def _reinicios(self) -> dict:
        try:
            return self.c.contenedores(self._ct()).reinicios
        except _op.ErrorOrden:
            return {}

    # ── los modos ────────────────────────────────────────────────────────────
    def rollback(self, sello: str, aplicar: bool) -> int:
        out(f"{AMAR}ROLLBACK CT{self.ct} desde .bak-{sello}{FIN}")
        if not aplicar:
            out("Dry-run. Anade --aplicar para restaurar.")
            return 0
        if not SELLO.match(sello):
            err(f"{ROJO}--rollback espera un sello AAAAMMDD-HHMMSS: {sello!r}{FIN}")
            return 1
        if not self.tomar_lock():
            return 1
        lugar = self._ct()
        # ANTES el código de salida no se miraba y con el CT caído se imprimía
        # «Rollback completo». Mentir en un rollback es lo peor que puede hacer.
        # 0.15.0: en Kubernetes cada Secret que cambió aquel despliegue tiene su copia, y vuelven todos. 0.17.0: los .env
        # también: un despliegue puede haber escrito solo el de un secundario (--solo), o los de todos.
        copias = []
        for svc, ruta in self.elegidos():
            try:
                copias.append((svc, ruta, self.c.leer(lugar, ruta + ".bak-" + sello)))
            except _op.NoExiste:
                pass
            except _op.ErrorOrden:
                err(f"{ROJO}ROLLBACK FALLIDO. NADA se ha restaurado.{FIN}")
                return 1
        if not copias:
            err(f"No existe .bak-{sello}")
            err(f"{ROJO}ROLLBACK FALLIDO. NADA se ha restaurado.{FIN}")
            return 1
        for n, (svc, ruta, copia) in enumerate(copias):
            try:
                previo = _sha(self.c.leer(lugar, ruta))
            except _op.NoExiste:
                previo = "nuevo"
            try:
                self.c.escribir(lugar, ruta, copia, "0600", previo, self.ts)
            except _op.ErrorOrden as e:
                hecho = ", ".join(r for _, r, _ in copias[:n])
                err(f"{ROJO}ROLLBACK FALLIDO. {'Restaurado solo ' + hecho if hecho else 'NADA se ha restaurado'}: {e}{FIN}")
                if not _k8s(ruta):
                    err(f'{AMAR}Comprueba a mano:  ssh {self.nodo} "pct exec {self.ct} -- ls -l {ruta}*"{FIN}')
                return 1
        out("  Restaurado. Reiniciando...")
        for svc, ruta, _ in copias:
            if not self.restart_service(self.ct, svc, ruta, forzar=True):
                err(f"{ROJO}El .env se restauro pero el servicio NO reinicio.{FIN}")
                return 1
        if not self.sanos([svc for svc, _, _ in copias]):
            err(f"{ROJO}Restaurado y reiniciado, pero el healthcheck falla.{FIN}")
            return 1
        out(f"{VERDE}Rollback completo. Estado anterior en .bak-{self.ts}{FIN}")
        return 0

    def reiniciar(self, solo: str, aplicar: bool) -> int:
        """Tras parchear UNA línea de un .env (escritor env_linea): recrear sin
        volver a generar el fichero. Mismo reinicio, healthcheck y cerrojo."""
        pares = [(self.svc, self.ruta)] + list(self.secundarios)
        elegidos = [(s, r) for s, r in pares if not solo or s == solo]
        if not elegidos:
            err(f"ERROR: el CT {self.ct} no tiene el servicio '{solo}'")
            return 1
        if any(self.modo_de(s) == "ninguno" for s, _ in elegidos):
            err(f"ERROR: {', '.join(s for s, _ in elegidos if self.modo_de(s) == 'ninguno')} tiene reinicio: ninguno; "
                f"no se reinicia desde aquí")
            return 1
        if not aplicar:
            for s, r in elegidos:
                out(f"Ensayo: reiniciaría {s} en CT{self.ct} (sin tocar {r})")
            return 0
        if not self.tomar_lock():
            return 1
        self.tomar_referencia(self.ct)
        for s, r in elegidos:
            out(f"\n{GRIS}Reiniciando {s}...{FIN}")
            if not self.restart_service(self.ct, s, r, forzar=True):
                err(f"{ROJO}{s} NO reinició.{FIN}")
                return 1
        out(f"\n{GRIS}Healthcheck...{FIN}")
        if not self.sanos([s for s, _ in elegidos]):
            err(f"{ROJO}Reiniciado, pero el healthcheck falla.{FIN}")
            return 1
        out(f"\n{VERDE}✓ Reiniciado sin tocar el .env{FIN}")
        return 0

    def desplegar(self, aplicar: bool, desatendido: bool, previa: bool = False) -> int:
        """`previa` (0.9.10): quien va a cambiar algo ANTES de desplegar (el vault, la contraseña de una base) pregunta
        con ella si el despliegue se negaría. Es la misma comprobación, no otra: por eso vive aquí."""
        if aplicar and not self.tomar_lock():
            return 1
        if aplicar and self.origen:
            _diario.anotar({"evento": "redespliegue", "origen": self.origen, "destino": self.ct,
                            "programa": self.svc})
        pares, textos = self.elegidos(), {}
        for n, (svc, ruta) in enumerate(pares):    # 0.8.7: todos se comparan antes de escribir ninguno
            out(f"\n{VERDE}═══ CT{self.ct} · {svc} · {ruta}{FIN}")
            if self.origen and not n:
                out(f"{GRIS}Programa de CT{self.origen}, desplegado en CT{self.ct} (--ct-destino){FIN}")
            textos[svc] = self.render_env(svc)
            if textos[svc] is None:
                return 1
            if not n:
                out(f"\n{GRIS}Comparación con producción:{FIN}")
            if not self.diff_envs(textos[svc], self.ct, ruta) or _k8s(ruta) and not self.mirar_kubernetes(svc, ruta, textos[svc]):
                return 1                                             # set -e
        if not aplicar and not previa:
            out(f"\n{GRIS}Dry-run. Añade --aplicar para desplegar.{FIN}")
            return 0
        # 0.9.9: el .env se escribe entero, así que lo que solo tiene la máquina desaparecería. En el CT 917 se
        # perdieron así SCRAPING_PROXY_URL y SCRAPING_PROXY_SITES sin que nadie lo pidiera. Ahora no se escribe nada
        # mientras quede alguna sin confirmar (--quitar VAR); vale para todo lo que despliega: entregar, rotar,
        # cambiar un valor, retirar.
        # 0.9.10 (auditoría): un secreto que el mapa no destina a ese programa no se entrega sin que alguien lo confirme.
        # Aquí y no en la web: rotar, cambiar un valor o retirar escriben el mismo .env entero.
        ajenos = {s: ns for s, ns in self.ajenos.items() if ns}
        if ajenos:
            err(f"\n{ROJO}NO SE DESPLIEGA: la plantilla pide secretos que el mapa no destina a ese programa:{FIN}")
            for s, ns in ajenos.items():
                err(f"  {s}: {', '.join(ns)}")
            err(f"  {AMAR}Mira quién lo puso. Si es a propósito, declara el destino en el mapa o confírmalo al simular "
                f"(--ajeno PROGRAMA:SECRETO). No se ha tocado nada.{FIN}")
            return SE_PERDERIAN
        perdidas = self.se_perderian()
        if perdidas:
            err(f"\n{ROJO}NO SE DESPLIEGA: la máquina tiene variables que la plantilla no tiene y se perderían:{FIN}")
            for r, vs in perdidas.items():
                err(f"  {r}: {', '.join(vs)}")
            err(f"  {AMAR}Impórtalas en la bóveda, o confirma que sobran (--quitar VAR). No se ha tocado nada.{FIN}")
            return SE_PERDERIAN
        if not aplicar:
            return 0
        if not desatendido:
            out("")
            try:
                if sys.stdin.isatty():
                    sys.stderr.write(f"Desplegar a CT{self.ct}? [y/N] ")
                    sys.stderr.flush()
                linea = sys.stdin.readline()
            except (OSError, ValueError):
                linea = ""
            if not linea.endswith("\n"):
                return 1                                 # set -e: `read` llega al final sin salto
            if linea.rstrip("\n") != "y":
                out("Abortado.")
                return 0

        out(f"\n{AMAR}Desplegando...{FIN}")
        self.tomar_referencia(self.ct)
        principal = pares[0]                       # el del CT, o el primero de los elegidos: se escribe antes y se reinicia el último
        if self.toca(principal[1]):
            if not self.escribir_env(self.ct, principal[1], textos[principal[0]]):
                return 1                                             # set -e
            out(f"  {VERDE}desplegado{FIN} {principal[1]}")

        for svc2, ruta2 in pares[1:]:
            # ANTES, si el render fallaba aquí, se desplegaba un .env VACÍO al
            # segundo servicio del contenedor.
            texto2 = self.render_env(svc2)
            if texto2 is None or self.toca(ruta2) and not self.escribir_env(self.ct, ruta2, texto2):
                return 1
            out(f"  {VERDE}desplegado{FIN} {ruta2}" if self.toca(ruta2) else f"  {GRIS}sin cambios: {ruta2}{FIN}")
            # EL SECUNDARIO TAMBIÉN SE REINICIA: al rotar SCRAPER_TOKEN el
            # 2026-08-23, miapp-scraper siguió doce horas con el viejo.
            out(f"\n{GRIS}Reiniciando {svc2}...{FIN}")
            if not self.restart_service(self.ct, svc2, ruta2):
                err(f"  {ROJO}El .env de {svc2} se desplego pero el servicio NO reinicio.{FIN}")
                return 1

        out(f"\n{GRIS}Reiniciando {principal[0]}...{FIN}")
        if not self.restart_service(self.ct, *principal):
            return 1                                                 # set -e
        out(f"\n{GRIS}Healthcheck...{FIN}")
        nombres = [s for s, _ in pares]
        if self.sanos(nombres) and all(self.prueba(self.ct, s) for s in nombres):
            if self.origen:
                out(f"\n{VERDE}✓ Despliegue completo en CT{self.ct}. Sin --rollback para un destino: la copia previa "
                    f"es {principal[1]}.bak-{self.ts} en CT{self.ct}.{FIN}")
            else:
                out(f"\n{VERDE}✓ Despliegue completo. Rollback: {self.programa} {self.ct} --rollback {self.ts}{FIN}")
            return 0
        out(f"\n{ROJO}✗ FAILED — ROLLBACK AVAILABLE{FIN}")
        if self.origen:
            out(f"  {AMAR}copia previa: {principal[1]}.bak-{self.ts} en CT{self.ct} (--rollback no admite un destino){FIN}")
        else:
            out(f"  {AMAR}{self.programa} {self.ct} --rollback {self.ts}{FIN}")
        return 1


def _nombre(linea: str) -> str:
    """El nombre de la variable de una línea `X=…`. `export X=…` es la misma variable."""
    return EXPORT.sub("", linea.split("=", 1)[0].strip())


def claves_env(texto: str) -> list[str]:
    """Los nombres de las variables de un .env, como los cuenta `comparar`."""
    return [_nombre(l) for l in texto.splitlines()
            if "=" in l and not l.lstrip().startswith("#") and l.strip()]


def desglosar(t: str) -> dict:
    """{VAR: su valor} de un .env, sin las comillas de los bordes. Lo usan `comparar` y la comprobación nocturna (motor/sin_clave.py)."""
    # Todo lo que cambiaría cuenta (auditoría 2026-12): antes, de una variable repetida solo se miraba la última y
    # una línea sin «=» no se miraba, así que la simulación decía EQUIVALENTE con algo distinto delante.
    d, sueltas = {}, []
    for l in t.splitlines():
        if not l.strip() or l.lstrip().startswith('#'):
            continue
        if '=' not in l:
            sueltas.append(l.strip())
            continue
        # Con `export` y sin él es la misma variable, pero no la misma línea: quien carga el fichero con `. ./.env`
        # deja de verla sin él. Cuenta como un cambio.
        marca = 'export ' if EXPORT.match(l.strip()) else ''
        d.setdefault(_nombre(l), []).append(marca + l.split('=', 1)[1].strip().strip('"').strip("'"))
    d = {k: "\0".join(vs) for k, vs in d.items()}
    if sueltas:
        d['LINEAS_SIN_IGUAL'] = "\0".join(sueltas)
    return d


def comparar(local: str, remoto: str) -> list[str]:
    """En dos niveles: primero byte a byte, y solo si difieren se desglosa por
    clave, con huellas, para explicar en qué. Igual que el bloque del .sh."""
    def hh(x):
        return hashlib.sha256(x.encode()).hexdigest()[:10]

    if local == remoto:
        return ['  IDENTICO  byte a byte']
    salida = []
    rl, rr = desglosar(local), desglosar(remoto)
    kl, kr = set(rl), set(rr)
    ok = diff = 0
    for k in sorted(kl & kr):
        if hh(rl[k]) == hh(rr[k]):
            ok += 1
        else:
            diff += 1
            salida.append(f'  DIFF  {k}: render={hh(rl[k])} real={hh(rr[k])}')
    multi = [k for k in kl & kr if chr(10) in rl[k] or chr(10) in rr[k]]
    if multi:
        salida.append(f'  OJO  multilinea, comparacion por clave NO fiable: {multi}')
    solo_l, solo_r = kl - kr, kr - kl
    if solo_l:
        salida.append(f'  SOLO TPL: {sorted(solo_l)}')
    if solo_r:
        salida.append(f'  SOLO CT:  {sorted(solo_r)}')
    if diff == 0 and not solo_l and not solo_r:
        salida.append(f'  EQUIVALENTE  {ok} claves coinciden, pero los bytes diferen')
    elif diff == 0:
        salida.append(f'  PARCIAL  {ok} OK, +{len(solo_l)} tpl, +{len(solo_r)} CT')
    else:
        salida.append(f'  DIFF  {ok} OK, {diff} diff')
    return salida


def _motivo_no_destino(ct: str, nodo: str) -> str:
    """Por qué un CT no puede ser destino de `--ct-destino`, o "" si puede. Lo que aplica aquí es la lista fija
    de la configuración (BOVEDA_AGENTES_PROHIBIDOS): sin ella definida, no hay lista que mirar. Guest o nombre de
    nodo, como en la web; `nodo` es el que la topología da al CT."""
    crudo = os.environ.get("BOVEDA_AGENTES_PROHIBIDOS")
    if crudo is None:
        return ""
    fijos = {t.strip().lower() for t in crudo.split(",") if t.strip()}
    if ct in fijos:
        return "está en BOVEDA_AGENTES_PROHIBIDOS"
    if nodo in fijos:
        return f"vive en el nodo {nodo}, que está en BOVEDA_AGENTES_PROHIBIDOS"
    return ""


def _argumentos(argv: list[str]) -> dict:
    a = {"ct": argv[0] if argv else "", "aplicar": False, "rollback": "", "desatendido": False,
         "reiniciar": False, "servicio": "", "ct_destino": "", "quitar": set(), "ajenos": set(), "previa": False, "solo": set(), "de": ""}
    resto = argv[1:]
    i = 0
    while i < len(resto):
        x = resto[i]
        if x == "--aplicar":
            a["aplicar"] = True
        elif x == "--ajeno":
            if i + 1 >= len(resto) or not AJENO.fullmatch(resto[i + 1]):
                err("desplegar: --ajeno: hace falta PROGRAMA:SECRETO")
                raise Salir(2)
            a["ajenos"].add(resto[i + 1])
            i += 1
        elif x == "--previa":
            a["previa"] = True
        elif x in ("--solo", "--de"):
            # Un filtro que no se entiende NO se ignora: sin él se tocaría todo el CT.
            if i + 1 >= len(resto) or not (PROGRAMA if x == "--solo" else SECRETO).fullmatch(resto[i + 1]):
                err(f"desplegar: {x}: hace falta el nombre de {'un programa' if x == '--solo' else 'un secreto'}")
                raise Salir(2)
            if x == "--solo":
                a["solo"].add(resto[i + 1])
            else:
                a["de"] = resto[i + 1]
            i += 1
        elif x == "--desatendido":
            a["desatendido"] = True
        elif x in ("--rollback", "--servicio"):
            if i + 1 >= len(resto):
                err(f"desplegar: {x}: falta el valor")
                raise Salir(1)
            a["rollback" if x == "--rollback" else "servicio"] = resto[i + 1]
            i += 1
        elif x.startswith("--rollback="):
            a["rollback"] = x[len("--rollback="):]
        elif x == "--reiniciar":
            a["reiniciar"] = True
        elif x == "--quitar":
            if i + 1 >= len(resto) or not VAR_ENV.fullmatch(resto[i + 1]):
                err("desplegar: --quitar: falta el nombre de la variable o no es un nombre válido")
                raise Salir(2)
            a["quitar"].add(resto[i + 1])
            i += 1
        elif x in ("--ct-destino",):
            if i + 1 >= len(resto):
                err(f"desplegar: {x}: falta el valor")
                raise Salir(2)
            a["ct_destino"] = resto[i + 1]
            i += 1
        elif x.startswith("--ct-destino="):
            a["ct_destino"] = x[len("--ct-destino="):]
        else:
            out(f"Argumento no reconocido: {x}")
        i += 1
    return a


def _con_destino(a: dict, dep: "Desplegador", origen: str, programa: str) -> int:
    """`--ct-destino N`: el programa de `origen` (ya leído del registro) en el CT N. Valida N antes de tocar nada.
    Lo que se escribe o se reinicia es del CT N; el cerrojo es el del nodo de N, y se suelta al acabar."""
    destino = a["ct_destino"]
    if a["rollback"] or a["reiniciar"]:
        err("desplegar: --ct-destino solo vale para desplegar (no con --rollback ni --reiniciar)")
        return 2
    if not CT_DESTINO.fullmatch(destino):
        err(f"desplegar: --ct-destino {destino!r}: tiene que ser un guest (de 1 a 6 cifras, sin ceros delante)")
        return 2
    try:
        nodo = dep.d.topologia.nodo_de(destino)
    except _datos.ErrorDatos as e:
        err(f"desplegar: --ct-destino {destino}: {e}")
        return 2
    if destino == origen:
        err(f"desplegar: --ct-destino {destino} es el mismo CT de origen: sin la opción")
        return 2
    motivo = _motivo_no_destino(destino, nodo)
    if motivo:
        err(f"desplegar: CT{destino} no puede ser destino: {motivo}")
        return 1
    nuevo = Desplegador(destino, programa)
    nuevo.nodo = nodo
    nuevo.svc, nuevo.ruta, nuevo.secundarios = dep.svc, dep.ruta, list(dep.secundarios)
    nuevo.unidades, nuevo.reinicios, nuevo.pruebas = dep.unidades, dep.reinicios, dep.pruebas
    nuevo.origen, nuevo.solo = origen, set(dep.solo)
    nuevo.quitar, nuevo.ajenos_si = set(a["quitar"]), set(a["ajenos"])
    try:
        return nuevo.desplegar(a["aplicar"], a["desatendido"])
    finally:
        if nuevo.lock_tomado:
            nuevo.soltar_lock()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    programa = os.environ.get("BOVEDA_PROGRAMA", "python -m boveda.motor.desplegador")
    dep = None
    try:
        a = _argumentos(argv)
        if not a["ct"]:
            out(f"Uso: {programa} <CT> [--aplicar] [--rollback <ts>] [--desatendido] [--quitar VAR]... [--solo PROGRAMA]... [--de SECRETO]")
            return 1
        # Las tablas salen del registro y fallan CERRADO: una tabla a medias
        # desplegaría a medias.
        try:
            tablas = registro.tablas_deployer()
            secundarios = registro.secundarios_por_ct()
        except (registro.ErrorRegistro, _datos.ErrorDatos, OSError):
            err("ERROR: no se pudo leer el registro de despliegues (ops/vault-mapa.yaml, sección despliegues).")
            err("       No se despliega nada.")
            return 1
        ct = a["ct"]
        svc = tablas["CT_SVC"].get(ct, "")
        if not svc:
            out(f"No hay entrada para CT {ct}")
            return 1
        dep = Desplegador(ct, programa)
        try:
            dep.nodo = dep.d.topologia.nodo_de(ct)
        except _datos.ErrorDatos:
            out(f"No se pudo determinar el nodo del CT {ct}")
            return 1
        if not dep.nodo:
            out(f"Nodo vacio para el CT {ct}")
            return 1
        dep.svc, dep.ruta = svc, tablas["CT_RUTA"][ct]
        dep.secundarios = list(secundarios.get(ct, []))
        dep.unidades = tablas["UNIDAD"]
        # Campos opcionales por servicio (ausentes = lo de siempre). La misma lectura
        # del registro: si falla, ya se ha cortado arriba.
        for nombre, e in registro.despliegues().items():
            dep.reinicios[nombre] = e["reinicio"]
            if e["prueba"]:
                dep.pruebas[nombre] = e["prueba"]
        nombres = [dep.svc, *(s for s, _ in dep.secundarios)]
        if a["solo"] - set(nombres):
            err(f"ERROR: el CT {ct} no tiene el servicio {', '.join(sorted(a['solo'] - set(nombres)))}")
            return 1
        dep.solo = a["solo"] or (render.lo_usan(a["de"], nombres, ct, dep.d) if a["de"] else set())
        if a["ct_destino"]:
            return _con_destino(a, dep, ct, programa)
        if a["rollback"]:
            return dep.rollback(a["rollback"], a["aplicar"])
        if a["reiniciar"]:
            return dep.reiniciar(a["servicio"], a["aplicar"])
        dep.quitar, dep.ajenos_si = set(a["quitar"]), set(a["ajenos"])
        return dep.desplegar(a["aplicar"], a["desatendido"], a["previa"])
    except Salir as s:
        return s.codigo
    except KeyboardInterrupt:
        return 130
    finally:
        # Pase lo que pase, el cerrojo se suelta (el trap EXIT del .sh).
        if dep is not None and dep.lock_tomado:
            dep.soltar_lock()


if __name__ == "__main__":
    sys.exit(main())
