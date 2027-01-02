"""API de agentes: la parte sin Flask (paso 6, tarea 3).

- Testigos: un secreto aleatorio (`bvda_…`) por agente y alcance. En disco solo va
  su SHA-256. Un testigo no desbloquea la bóveda ni llega nunca a la identidad age:
  la API no lee cookies ni sesiones.
- Conexión por la red local (0.11.0): el dueño da un CÓDIGO de un solo uso, que dice a dónde llamar y con qué
  huella; el agente lo canjea por su testigo, que solo vale desde las máquinas que dijo el dueño (`desde`).
- Identificadores: opacos. Un HMAC-SHA256 del nombre con una clave de la bóveda
  (en el estado, fuera del repo de datos). Nunca se derivan del VALOR de un secreto:
  el sha256[:10] de un valor de poca entropía se saca por fuerza bruta.
- Propuestas: cada una lleva el sha256 de su contenido canónico. El dueño aprueba
  ESE hash, y la aprobación fija también la huella del estado de la bóveda. Si cambia
  cualquiera de los dos, hay que volver a aprobar. Un agente nunca aplica nada.
- Máquinas prohibidas como destino: las de BOVEDA_AGENTES_PROHIBIDOS (configuración, no código)
  más los CT de los programas con `mundo: desarrollo`. Sin la variable, falla cerrado. Se rechazan
  al proponer y otra vez al ensayar y aplicar.
- Ninguna respuesta de la API lleva un valor, una huella, una longitud ni nada
  derivado del valor. Una propuesta con un valor del vault se rechaza.
"""
import base64
import datetime
import hashlib
import hmac
import json
import os
import pathlib
import re
import secrets
import threading

import yaml

from . import mapa_texto as MT
from . import redes as R
from . import seguridad as S
from .app import (BASE_DESTINO, CLAVE_DESTINO, DUENO_DESTINO, FORMATOS_ENTERO, FORMATOS_WEB,
                  MODO_DESTINO, TRAMO_DESTINO, VALOR_PLANO, VALOR_PLANO_TEXTO, coincidencias_con_vault, comprobable, parece_clave)

ALCANCES = ("leer", "proponer")
TIPOS = ("programa", "asignacion", "destino", "rotacion", "alta", "ajuste")
TIPOS_TEXTO = "programa, asignacion, destino, rotacion, alta o ajuste"
# 0.10.0: el alta. El agente dice cómo se llama el secreto y DÓNDE está el valor; el valor lo lee la bóveda cuando el dueño
# acepta. Las formas de leerlo son las del motor (`adopcion.TIPOS_ALTA`; lo vigila tests/test_0100_altas.py).
MODOS_ALTA = ("externa", "interna", "no_rotar")
ORIGENES_CON_CLAVE = ("env_key", "entrecomillado")
ORIGENES = ORIGENES_CON_CLAVE + ("fichero", "fichero_b64")
RUTA_ORIGEN = re.compile(r"^/[A-Za-z0-9_./@+-]{1,254}$")
CLAVES_ORIGEN = {"env_key": re.compile(r"^(?=.{1,64}\Z)[A-Za-z][A-Za-z0-9_]*(?:[.-][A-Za-z0-9_]+)*\Z"),
                 "entrecomillado": re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")}
NOTA_MAX = 500
ESTADOS = ("pendiente", "aprobada", "rechazada", "aplicada", "retirada")
ABIERTAS = ("pendiente", "aprobada")           # las que aún se pueden aplicar
MAX_TESTIGOS = 20
MAX_CODIGOS = 10
VIDA_CODIGO_S = 15 * 60
MAX_PENDIENTES = 100
PETICIONES_POR_MIN = 60
MOTIVO_MAX = 300
MAX_VARIABLES = 64
# Lo que sustituye, en la propuesta guardada, a cada campo que llevaba un valor del vault.
# Lo que sustituye a un valor del vault en la propuesta guardada: un carácter que la API rechaza en la
# entrada (ver `api_agentes.proponer`), repetido tantas veces como BYTES tenía el valor. Así la propuesta
# guardada tiene el mismo tamaño con o sin valor, y el dueño ve los campos por sus marcadores.
MARCA = "\x7f"
NOMBRE_TESTIGO = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
REF_OK = re.compile(r"^[sp]_[0-9a-f]{16}$")


class NoEncontrado(Exception):
    pass


class Prohibido(Exception):
    """Destino fuera del alcance de los agentes (403)."""


class SinComprobacion(Exception):
    """Sin pimienta no se puede comprobar que una propuesta no lleva un valor (503)."""


class SinConfiguracion(Exception):
    """Falta BOVEDA_AGENTES_PROHIBIDOS: sin ella no se admiten propuestas con máquina (503)."""


class TechoAlcanzado(Exception):
    """El testigo ha hecho hoy todas las propuestas que le tocan (BOVEDA_AGENTES_TECHO_DIA): 429, con o sin valor."""


class SinTopologia(Exception):
    """La lista fija tiene nombres de nodo y no se sabe en qué nodo vive el guest: falla cerrado (503)."""


class _Persona(frozenset):
    """La lista de máquinas vetadas cuando propone una persona: ninguna. La lista protege a la bóveda de un agente que proponga guardar o
    escribir en la máquina que él controla; lo que propone una persona lo revisa otra, y la máquina la ve escrita."""


PERSONA = _Persona()
DE_PERSONA = "u:"                                # el id de quien propone, si es una persona: «u:ana»


def es_persona(p: dict) -> bool:
    return str((p.get("testigo") or {}).get("id", "")).startswith(DE_PERSONA)


MENSAJE_SIN_CONFIGURACION = ("falta BOVEDA_AGENTES_PROHIBIDOS en la configuración de la bóveda: sin ella no se "
                             "admiten propuestas de programa, asignación, destino ni altas leídas de una máquina. Pon los "
                             "guests que los agentes no pueden usar (por ejemplo 111,141), o déjala vacía si no hay ninguno fijo.")


def _ahora_iso(ahora: float) -> str:
    return datetime.datetime.fromtimestamp(ahora, datetime.timezone.utc).isoformat(timespec="seconds")


def _sha(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def huella_propuesta(pid: str, tipo: str, datos: dict, motivo: str, clave: bytes, sobre: str = "") -> str:
    """HMAC-SHA256 (con la clave de los identificadores) de la propuesta: lo que el dueño aprueba. Lleva el
    identificador aleatorio de la propuesta: dos propuestas con el mismo contenido (o con un marcador en el
    lugar de un valor) no dan el mismo hash, y el agente no puede calcularlo ni compararlo. 0.14.0: si lleva un
    valor, también entra su sobre: lo que se aprueba es ese."""
    canon = json.dumps({"id": pid, "tipo": tipo, "datos": datos, "motivo": motivo, **({"sobre": sobre} if sobre else {})},
                       sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hmac.new(clave, f"propuesta:{canon}".encode("utf-8"), hashlib.sha256).hexdigest()


def estado_publico(p: dict) -> str:
    """Lo que ve el agente: el estado de la propuesta. Una retenida es `pendiente` (no se distingue)."""
    return p["estado"]


def topologia_de(raiz) -> dict | None:
    """La topología de `boveda.yaml` de la raíz de datos, leída como DATOS (yaml), sin importar el
    motor: la web no puede importarlo. -> {"nodo_por_defecto", "nodos": {guest: nodo}} o None si no
    se puede leer (falta la raíz o el fichero, no es YAML, no tiene la forma esperada)."""
    if raiz is None:
        return None
    try:
        crudo = yaml.safe_load(pathlib.Path(raiz, "boveda.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    t = crudo.get("topologia") if isinstance(crudo, dict) else None
    if t is None:
        t = {}
    if not isinstance(t, dict) or not isinstance(t.get("nodos") or {}, dict):
        return None
    defecto = t.get("nodo_por_defecto")
    # Los nombres de nodo se comparan en minúsculas (como la lista fija, que ya se normaliza así); un guest
    # con ceros a la izquierda o no numérico no es un guest: la topología se lee como no legible.
    nodos = {}
    for g, n in (t.get("nodos") or {}).items():
        if not re.fullmatch(r"[1-9][0-9]{0,8}", str(g)):
            return None
        nodos[str(g)] = str(n).strip().lower()
    return {"nodo_por_defecto": str(defecto).strip().lower() if defecto else None, "nodos": nodos}


def maquinas_de(raiz) -> frozenset:
    """Los nombres de máquina que admite un destino (`maquinas`, `hosts`, los nodos y el de por defecto) de
    `topologia` en boveda.yaml, leídos como datos. Vacío si no se puede leer: entonces solo valen CTs."""
    if raiz is None:
        return frozenset()
    try:
        crudo = yaml.safe_load(pathlib.Path(raiz, "boveda.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return frozenset()
    t = crudo.get("topologia") if isinstance(crudo, dict) else None
    if not isinstance(t, dict):
        return frozenset()
    nombres = set()
    maquinas = t.get("maquinas")
    if isinstance(maquinas, dict):
        # Solo las bien formadas (las mismas que acepta el motor, boveda/motor/datos.py): una mal escrita no se
        # ofrece en la web para fallar después en el conector.
        nombres.update(n for n, v in maquinas.items() if isinstance(n, str) and
                       (v == "local" or isinstance(v, dict) and isinstance(v.get("ssh"), str)))
    if isinstance(t.get("nodos"), dict):
        nombres.update(map(str, t["nodos"].values()))
    if isinstance(t.get("hosts"), list):
        nombres.update(map(str, t["hosts"]))
    if t.get("nodo_por_defecto"):
        nombres.add(str(t["nodo_por_defecto"]))
    return frozenset(n for n in nombres if not n.isdigit())


def ct_prohibido(ct: int, despliegues: dict, fijos, topo: dict | None = None) -> bool:
    """Prohibido si el guest está en la lista fija (BOVEDA_AGENTES_PROHIBIDOS), si vive en un nodo de
    esa lista (la relación guest -> nodo está en `topologia` de boveda.yaml, no en el registro) o si es
    el CT de un programa con `mundo: desarrollo`. Si la lista tiene nombres de nodo y no se sabe en qué
    nodo vive el guest (sin topología legible incluida), falla cerrado con SinTopologia."""
    if fijos is PERSONA:
        return False
    if not str(ct).isdigit():
        return True               # 0.4: una máquina con nombre (fuera de Proxmox) no es destino para agentes
    fijos = fijos or frozenset()
    if str(ct) in fijos:
        return True
    nodos_fijos = {f for f in fijos if not f.isdigit()}
    if nodos_fijos:
        if topo is None:
            raise SinTopologia()
        nodo = topo["nodos"].get(str(ct), topo["nodo_por_defecto"])
        if not nodo:
            raise SinTopologia()
        if nodo in nodos_fijos:
            return True
    for d in despliegues.values():
        if isinstance(d, dict) and d.get("ct") == ct and d.get("mundo") == "desarrollo":
            return True
    return False


class Cubo:
    """Peticiones por testigo dentro de una ventana deslizante (en memoria)."""

    def __init__(self, reloj, maximo: int = PETICIONES_POR_MIN, ventana_s: int = 60):
        self._reloj, self.maximo, self.ventana = reloj, maximo, ventana_s
        self._hist: dict[str, list] = {}
        self._lock = threading.Lock()

    def permitir(self, clave: str) -> bool:
        ahora = self._reloj()
        with self._lock:
            hist = [t for t in self._hist.get(clave, []) if ahora - t < self.ventana]
            ok = len(hist) < self.maximo
            if ok:
                hist.append(ahora)
            self._hist[clave] = hist
            return ok


class Almacen:
    """Testigos y propuestas, en `estado/agentes.json` (0600). La clave de los
    identificadores va aparte, en `estado/agentes-clave`."""

    def __init__(self, estado: pathlib.Path, reloj):
        self.estado = pathlib.Path(estado)
        self.fichero = self.estado / "agentes.json"
        self.clave_fichero = self.estado / "agentes-clave"
        self._reloj = reloj
        self._lock = threading.RLock()
        self._clave: bytes | None = None
        self._origenes: tuple = (None, [])      # (mtime y tamaño del fichero, [(desde, caduca)]): ver `admite`

    # ── disco ────────────────────────────────────────────────────────────────
    def _leer(self) -> dict:
        if not self.fichero.exists():
            return {"testigos": [], "propuestas": [], "codigos": []}
        d = json.loads(self.fichero.read_text(encoding="utf-8"))
        d.setdefault("testigos", [])
        d.setdefault("propuestas", [])
        d.setdefault("codigos", [])
        return d

    def _guardar(self, d: dict) -> None:
        for p in d.get("propuestas", []):
            if p.get("estado") not in ABIERTAS:
                p.pop("sobre", None)                 # 0.14.0: cerrada, el valor que traía ya no pinta nada aquí
        self.estado.mkdir(parents=True, exist_ok=True)
        tmp = self.fichero.with_name(self.fichero.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(d, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.fichero)

    def _clave_ids(self) -> bytes:
        if self._clave is None:
            if not self.clave_fichero.exists():
                self.estado.mkdir(parents=True, exist_ok=True)
                fd = os.open(self.clave_fichero, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(secrets.token_hex(32).encode())
            self._clave = self.clave_fichero.read_bytes().strip()
        return self._clave

    def ref(self, tipo: str, nombre: str) -> str:
        """Identificador opaco de un secreto ('s_') o de un programa ('p_')."""
        pre = {"secreto": "s_", "programa": "p_"}[tipo]
        return pre + hmac.new(self._clave_ids(), f"{tipo}:{nombre}".encode(), hashlib.sha256).hexdigest()[:16]

    # ── testigos ─────────────────────────────────────────────────────────────
    def _cabe(self, d: dict, nombre: str, alcance: str) -> None:
        if not NOMBRE_TESTIGO.match(nombre or ""):
            raise S.EntradaInvalida("El nombre del testigo solo admite minúsculas, cifras, _ y - (hasta 40).")
        if alcance not in ALCANCES:
            raise S.EntradaInvalida("El alcance es «leer» o «proponer».")
        activos = [t for t in d["testigos"] if t.get("revocado") is None]
        if len(activos) >= MAX_TESTIGOS:
            raise S.EntradaInvalida(f"Ya hay {MAX_TESTIGOS} testigos activos: revoca alguno.")
        if any(t["nombre"] == nombre for t in activos):
            raise S.EntradaInvalida("Ya hay un testigo activo con ese nombre.")

    def _nuevo_testigo(self, d: dict, nombre: str, alcance: str, desde=None) -> tuple:
        """Con el cerrojo tomado; guarda quien llama."""
        self._cabe(d, nombre, alcance)
        token = "bvda_" + secrets.token_urlsafe(32)
        t = {"id": "t_" + secrets.token_hex(4), "nombre": nombre, "alcance": alcance,
             "hash": _sha(token), "creado": _ahora_iso(self._reloj()), "revocado": None}
        if desde:
            t["desde"] = list(desde)
        d["testigos"].append(t)
        return t, token

    def crear_testigo(self, nombre: str, alcance: str) -> tuple:
        with self._lock:
            d = self._leer()
            t, token = self._nuevo_testigo(d, nombre, alcance)
            self._guardar(d)
        return dict(t), token

    # ── conectar un agente (0.11.0) ──────────────────────────────────────────
    def _vivos(self, d: dict) -> list:
        return [x for x in d["codigos"] if x["caduca"] > self._reloj()]

    def crear_codigo(self, nombre: str, alcance: str, desde: list, url: str, huella: str) -> tuple:
        """-> (código guardado, texto para el agente). El texto lleva a dónde llamar, la huella del certificado y un
        secreto de un solo uso; aquí solo queda el sha256 del secreto. Otro código con el mismo nombre sustituye al que
        hubiera. `desde` vacío: es para la dirección de la web, donde no se ve la IP del agente."""
        secreto = secrets.token_urlsafe(32)
        with self._lock:
            d = self._leer()
            self._cabe(d, nombre, alcance)
            d["codigos"] = [x for x in self._vivos(d) if x["nombre"] != nombre]
            if len(d["codigos"]) >= MAX_CODIGOS:
                raise S.EntradaInvalida(f"Ya hay {MAX_CODIGOS} códigos sin usar: anula alguno o espera a que caduquen.")
            x = {"id": "c_" + secrets.token_hex(4), "nombre": nombre, "alcance": alcance, "desde": list(desde),
                 "hash": _sha(secreto), "caduca": self._reloj() + VIDA_CODIGO_S}
            d["codigos"].append(x)
            self._guardar(d)
        carga = {"v": 1, "url": url, "secreto": secreto, **({"huella": huella} if huella else {})}
        texto = "bvdc_" + base64.urlsafe_b64encode(json.dumps(carga, separators=(",", ":")).encode()).decode().rstrip("=")
        return {k: v for k, v in x.items() if k != "hash"}, texto

    def codigos(self) -> list:
        """Los que aún se pueden usar, con los minutos que les quedan."""
        with self._lock:
            ahora = self._reloj()
            return [{**{k: v for k, v in x.items() if k != "hash"}, "minutos": max(1, round((x["caduca"] - ahora) / 60))}
                    for x in self._vivos(self._leer())]

    def anular_codigo(self, cid: str) -> dict:
        with self._lock:
            d = self._leer()
            x = next((x for x in d["codigos"] if x["id"] == cid), None)
            if x is None:
                raise NoEncontrado()
            d["codigos"] = [y for y in self._vivos(d) if y["id"] != cid]
            self._guardar(d)
            return {k: v for k, v in x.items() if k != "hash"}

    def canjear(self, secreto: str, ip: str | None) -> tuple | None:
        """El testigo nuevo a cambio del código, o None sin decir por qué (no existe, caducó, ya se usó, o no llama desde
        donde se dijo). `ip`: la del canal de la red local; None por la dirección de la web. Un código de un sitio no vale
        en el otro. Quien llama desde otra máquina no lo gasta: el agente de verdad aún puede usarlo."""
        if not isinstance(secreto, str) or not 20 <= len(secreto) <= 96:
            return None
        h = _sha(secreto)
        with self._lock:
            d = self._leer()
            hallado = None
            for x in self._vivos(d):
                if hmac.compare_digest(x["hash"], h):
                    hallado = x
            if hallado is None or bool(hallado["desde"]) != (ip is not None):
                return None
            if ip is not None and not R.viene_de(ip, hallado["desde"]):
                return None
            t, token = self._nuevo_testigo(d, hallado["nombre"], hallado["alcance"], hallado["desde"])
            d["codigos"] = [x for x in self._vivos(d) if x["id"] != hallado["id"]]
            self._guardar(d)
            return {k: v for k, v in t.items() if k != "hash"}, token

    def admite(self, ip: str) -> bool:
        """¿Está esa máquina en la lista de algún testigo activo o de algún código vivo? Es lo primero que mira el canal de
        la red local, en cada conexión y antes de hablar: por eso guarda la lista mientras el fichero no cambie."""
        try:
            st = self.fichero.stat()
        except OSError:
            return False
        with self._lock:
            marca = (st.st_mtime_ns, st.st_size, st.st_ino)
            if self._origenes[0] != marca:
                try:
                    d = self._leer()
                    lista = [(t["desde"], None) for t in d["testigos"] if t.get("desde") and t.get("revocado") is None]
                    lista += [(x["desde"], x["caduca"]) for x in d["codigos"] if x["desde"]]
                except (OSError, ValueError, KeyError, TypeError):
                    return False
                self._origenes = (marca, lista)
            ahora = self._reloj()
            return any((hasta is None or hasta > ahora) and R.viene_de(ip, desde) for desde, hasta in self._origenes[1])

    def _revocar_en(self, d: dict, t: dict) -> None:
        """Revoca el testigo y pasa a «rechazada» sus propuestas no aplicadas: lo que dejó pendiente
        o aprobado ya no se puede ni aprobar ni ensayar. Hay que llamarlo con el lock tomado."""
        t["revocado"] = _ahora_iso(self._reloj())
        for p in d["propuestas"]:
            if p["testigo"]["id"] == t["id"] and p["estado"] in ("pendiente", "aprobada"):
                p["estado"] = "rechazada"

    def revocar_testigo(self, tid: str) -> dict:
        with self._lock:
            d = self._leer()
            for t in d["testigos"]:
                if t["id"] == tid:
                    if t.get("revocado") is None:
                        self._revocar_en(d, t)
                        self._guardar(d)
                    return {k: v for k, v in t.items() if k != "hash"}
            raise NoEncontrado()

    def testigo_activo(self, tid: str) -> bool:
        """Un testigo en cuarentena (tres aciertos) no tiene propuestas que aprobar: sigue vivo para el agente,
        pero nada de lo suyo se aplica hasta que el dueño decida (revocarlo, o no)."""
        with self._lock:
            return any(t["id"] == tid and t.get("revocado") is None and not t.get("cuarentena")
                       for t in self._leer()["testigos"])

    def valores_hoy(self, quien: str) -> int:
        """Cuántas veces ha mandado hoy esa persona el valor de un secreto (proponer_web.py)."""
        with self._lock:
            t = (self._leer().get("personas") or {}).get(quien) or {}
            return int(t.get("valores") or 0) if t.get("dia_valores") == self.hoy() else 0

    def contar_valor(self, quien: str) -> int:
        with self._lock:
            d = self._leer()
            t = d.setdefault("personas", {}).setdefault(quien, {})
            if t.get("dia_valores") != self.hoy():
                t["dia_valores"], t["valores"] = self.hoy(), 0
            t["valores"] += 1
            self._guardar(d)
            return t["valores"]

    def retirar(self, pid: str, quien: str) -> dict:
        """0.14.0: quien la mandó se arrepiente. Solo la suya y mientras no se haya aplicado."""
        with self._lock:
            d = self._leer()
            p = next((x for x in d["propuestas"] if x["id"] == pid and x["testigo"]["id"] == quien and x["estado"] in ABIERTAS), None)
            if p is None:
                raise NoEncontrado()
            p["estado"] = "retirada"
            self._guardar(d)
            return dict(p)

    def rechazar_lo_de(self, quien: str) -> int:
        """Lo que dejó sin aplicar una persona que ya no está: rechazado, como al revocar un testigo."""
        with self._lock:
            d = self._leer()
            suyas = [p for p in d["propuestas"] if p["testigo"]["id"] == quien and p["estado"] in ("pendiente", "aprobada")]
            for p in suyas:
                p["estado"] = "rechazada"
            if suyas:
                self._guardar(d)
            return len(suyas)

    def hoy(self) -> str:
        return _ahora_iso(self._reloj())[:10]

    def del_dia(self, tid: str) -> int:
        """Las propuestas que el testigo ha hecho HOY (UTC), con o sin valor."""
        with self._lock:
            t = next((x for x in self._leer()["testigos"] if x["id"] == tid), None)
            if t is None or t.get("dia") != self.hoy():
                return 0
            return int(t.get("del_dia") or 0)

    def testigos(self) -> list:
        with self._lock:
            return [{k: v for k, v in t.items() if k != "hash"} for t in self._leer()["testigos"]]

    def verificar(self, token: str) -> dict | None:
        """El testigo activo que tiene ese token, o None. Sin token válido no hay nada. Si el testigo
        """
        if not isinstance(token, str) or not token.startswith("bvda_") or len(token) > 96:
            return None
        h = _sha(token)
        with self._lock:
            d = self._leer()
            encontrado, cambio = None, False
            for t in d["testigos"]:
                if hmac.compare_digest(t["hash"], h) and t.get("revocado") is None:
                    encontrado = {k: v for k, v in t.items() if k != "hash"}
            if cambio:
                self._guardar(d)
            return encontrado

    # ── propuestas ───────────────────────────────────────────────────────────
    def propuestas(self, testigo_id: str | None = None) -> list:
        with self._lock:
            return [dict(p) for p in self._leer()["propuestas"]
                    if testigo_id is None or p["testigo"]["id"] == testigo_id]

    def propuesta(self, pid: str) -> dict | None:
        with self._lock:
            for p in self._leer()["propuestas"]:
                if p["id"] == pid:
                    return dict(p)
            return None

    def crear_propuesta(self, testigo: dict, tipo: str, datos: dict, motivo: str, *, valor: bool,
                        maximo: int, techo: int | None = None, sobre: str = "") -> dict:
        """Guarda una propuesta y cuenta el intento en el testigo, en UNA sola escritura, lleve o no un valor. Un
        valor cuenta como acierto; al llegar a `maximo` aciertos el testigo entra en CUARENTENA (sin revocar y sin
        cambiar ninguna respuesta): a partir de ahí, todas sus propuestas quedan retenidas. Tope de pendientes por
        testigo; el intento cuenta también cuando el tope lo rechaza.

        `techo` (propuestas del día, UTC): la comprobación está AQUÍ, dentro del cerrojo y junto con el conteo, no
        antes. Dos peticiones a la vez no pueden pasar las dos por un techo de una sola. Lo que se rechaza por techo
        no cuenta como intento.

        `sobre` (0.14.0): el valor que manda una persona, ya cifrado (boveda/valor_enviado.py)."""
        with self._lock:
            d = self._leer()
            if testigo["id"].startswith(DE_PERSONA):      # 0.13.0: una persona cuenta aparte; no es un testigo ni lo parece
                t = d.setdefault("personas", {}).setdefault(testigo["id"], {})
            else:
                t = next(x for x in d["testigos"] if x["id"] == testigo["id"])
            for k in ("intentos", "aciertos", "cuarentena", "del_dia"):
                t.setdefault(k, 0)
            hoy = self.hoy()
            if t.get("dia") != hoy:
                t["dia"], t["del_dia"] = hoy, 0
            if techo is not None and t["del_dia"] >= techo:
                raise TechoAlcanzado()
            t["del_dia"] += 1
            t["intentos"] += 1
            if valor:
                t["aciertos"] += 1
                if t["aciertos"] >= maximo and t.get("revocado") is None:
                    t["cuarentena"] = 1
            retenida = valor or bool(t["cuarentena"])
            pendientes = sum(1 for p in d["propuestas"]
                             if p["estado"] == "pendiente" and p["testigo"]["id"] == testigo["id"])
            if pendientes >= MAX_PENDIENTES:
                self._guardar(d)
                raise S.EntradaInvalida("Hay demasiadas propuestas pendientes: el dueño tiene que revisarlas.")
            pid = "pr_" + secrets.token_hex(5)
            p = {"id": pid, "tipo": tipo, "datos": datos, "motivo": motivo,
                 "testigo": {"id": testigo["id"], "nombre": testigo["nombre"]},
                 "creada": _ahora_iso(self._reloj()),
                 "hash": huella_propuesta(pid, tipo, datos, motivo, self._clave_ids(), sobre),
                 "estado": "pendiente", "retenida": 1 if retenida else 0, "aprobada": None, **({"sobre": sobre} if sobre else {})}
            d["propuestas"].append(p)
            self._guardar(d)
            return dict(p)

    def actualizar_propuesta(self, pid: str, **cambios) -> dict:
        with self._lock:
            d = self._leer()
            for p in d["propuestas"]:
                if p["id"] == pid:
                    p.update(cambios)
                    self._guardar(d)
                    return dict(p)
            raise NoEncontrado()

    def ahora_iso(self) -> str:
        return _ahora_iso(self._reloj())


# ── Identificadores ──────────────────────────────────────────────────────────
def secreto_por_ref(almacen: Almacen, mapa: dict, ref: str):
    """-> (nombre, seccion, entrada). NoEncontrado si no existe."""
    if not isinstance(ref, str) or not REF_OK.match(ref) or not ref.startswith("s_"):
        raise NoEncontrado()
    for seccion in S.SECCIONES:
        for nombre, e in (mapa.get(seccion) or {}).items():
            if hmac.compare_digest(almacen.ref("secreto", str(nombre)), ref):
                return str(nombre), seccion, e if isinstance(e, dict) else {}
    raise NoEncontrado()


def programa_por_ref(almacen: Almacen, despliegues: dict, ref: str):
    if not isinstance(ref, str) or not REF_OK.match(ref) or not ref.startswith("p_"):
        raise NoEncontrado()
    for svc, d in despliegues.items():
        if hmac.compare_digest(almacen.ref("programa", svc), ref):
            return svc, d
    raise NoEncontrado()


# ── Validación de propuestas ─────────────────────────────────────────────────
CAMPOS = {
    "programa": {"servicio", "ct", "ruta", "unidad", "mundo", "variables"},
    "asignacion": {"programa", "variable", "secreto", "nuevo"},
    "destino": {"programa", "secreto", "formato", "fichero", "clave", "seccion", "dentro", "modo", "dueno"},
    "rotacion": {"secreto"},
    "alta": {"nombre", "modo", "nota", "panel", "origen"},
    "ajuste": {"programa", "ajustes"},
}


def _texto(crudo: dict, campo: str) -> str:
    v = crudo.get(campo)
    if v is None:
        return ""
    if not isinstance(v, str):
        raise S.EntradaInvalida(f"el campo {campo} tiene que ser texto")
    return v.strip()


def marcador_de(texto: str) -> str:
    """El marcador que sustituye a `texto`: MARCA repetida por sus bytes UTF-8."""
    return MARCA * len(texto.encode("utf-8"))


def es_marcador(texto) -> bool:
    return isinstance(texto, str) and bool(texto) and set(texto) == {MARCA}


def campos_retenidos(datos: dict, motivo: str) -> list:
    """Los NOMBRES de los campos que tienen un marcador (los calcula el dueño al verlos). Sin valores."""
    out = set()

    def recorrer(v, campo):
        if isinstance(v, str):
            if MARCA in v:
                out.add(campo)
        elif isinstance(v, dict):
            for k, x in v.items():
                recorrer(x, campo if campo is not None else k)
        elif isinstance(v, list):
            for x in v:
                recorrer(x, campo)
    recorrer(datos, None)
    if MARCA in (motivo or ""):
        out.add("motivo")
    return sorted(out)


def retener_valores(datos_normalizados: dict, motivo: str) -> tuple:
    """-> (datos, motivo, retenida). Cada cadena de la propuesta YA NORMALIZADA (y el motivo) que sea un valor
    del vault se sustituye por su marcador, antes de guardar nada. Por huella: sin la pimienta no se puede
    comprobar, y entonces no se admite nada (SinComprobacion)."""
    if not comprobable():
        raise SinComprobacion()
    marcas = [False]

    def cambiar(v):
        if isinstance(v, str):
            if v and coincidencias_con_vault(v):
                marcas[0] = True
                return marcador_de(v)
            return v
        if isinstance(v, dict):
            return {k: cambiar(x) for k, x in v.items()}
        if isinstance(v, list):
            return [cambiar(x) for x in v]
        return v

    datos = cambiar(datos_normalizados)
    if motivo and coincidencias_con_vault(motivo):
        marcas[0] = True
        motivo = marcador_de(motivo)
    return datos, motivo, marcas[0]


def _linea(crudo: dict, campo: str) -> str:
    """Un texto libre del agente que acaba en el mapa: una línea, y solo lo que se ve (ni controles, ni U+2028, ni
    caracteres invisibles: el dueño tiene que poder leer lo que acepta)."""
    v = _texto(crudo, campo)
    if len(v) > NOTA_MAX or not v.isprintable():
        raise S.EntradaInvalida(f"El campo {campo} es una línea de hasta {NOTA_MAX} caracteres, sin caracteres invisibles.")
    return v


def _normalizar_alta(mapa: dict, crudo: dict, despliegues: dict, fijos, topo: dict | None) -> dict:
    """Un secreto nuevo: nombre, cómo se rota, nota y de dónde se lee. Sin `origen`, el valor lo pone el dueño."""
    nombre = S.validar_nombre(_texto(crudo, "nombre"))
    if nombre in {str(k) for s in S.SECCIONES for k in (mapa.get(s) or {})}:
        raise S.EntradaInvalida("Ya hay un secreto con ese nombre.")
    modo = _texto(crudo, "modo") or "externa"
    if modo not in MODOS_ALTA:
        raise S.EntradaInvalida("El modo de un alta es «externa», «interna» o «no_rotar».")
    out = {"nombre": nombre, "modo": modo}
    for campo in ("nota", "panel"):
        v = _linea(crudo, campo)
        if v:
            out[campo] = v
    if "origen" not in crudo:
        return out
    o = crudo["origen"]
    if not isinstance(o, dict) or set(o) - {"ct", "tipo", "fichero", "clave"}:
        raise S.EntradaInvalida("El origen lleva solo ct, tipo, fichero y clave.")
    if fijos is None:
        raise SinConfiguracion()
    ct = S.validar_ct(o.get("ct"))
    if ct_prohibido(ct, despliegues, fijos, topo):
        raise Prohibido()
    forma = _texto(o, "tipo")
    if forma not in ORIGENES:
        raise S.EntradaInvalida("El tipo del origen es env_key, entrecomillado, fichero o fichero_b64.")
    fichero = S.validar_ruta(_texto(o, "fichero"))
    if not RUTA_ORIGEN.match(fichero):
        raise S.EntradaInvalida("La ruta del origen solo admite letras, cifras y _./@+-.")
    clave = _texto(o, "clave")
    if forma in ORIGENES_CON_CLAVE:
        if not CLAVES_ORIGEN[forma].match(clave):
            raise S.EntradaInvalida("Falta la clave del origen, o no es un nombre de variable.")
    elif clave:
        raise S.EntradaInvalida("Un fichero entero no lleva clave.")
    out["origen"] = {"ct": ct, "tipo": forma, "fichero": fichero, **({"clave": clave} if clave else {})}
    return out


def _normalizar_ajustes(crudo: dict, plantilla: str | None, en_kubernetes: bool) -> list:
    """0.19.0: valores que NO son secretos, de un servicio que ya está. Van en claro en la plantilla, así que aquí solo entra lo que
    no puede ser una clave: una variable que ya rellena un secreto, o un texto con la forma de una clave, no es un ajuste."""
    lista = crudo.get("ajustes")
    if not isinstance(lista, list) or not 1 <= len(lista) <= MAX_VARIABLES:
        raise S.EntradaInvalida(f"ajustes es una lista de 1 a {MAX_VARIABLES}, cada uno con variable y valor.")
    if plantilla is None:
        raise S.EntradaInvalida("Ese servicio aún no tiene plantilla: no hay dónde guardar ajustes.")
    secretas = {v["var"] for v in MT.variables_plantilla(plantilla) if v["secretos"]}
    out: list = []
    for x in lista:
        if not isinstance(x, dict) or set(x) != {"variable", "valor"} or not isinstance(x["valor"], str):
            raise S.EntradaInvalida("Cada ajuste lleva solo variable y valor, los dos de texto.")
        var = S.validar_variable(_texto(x, "variable"), en_kubernetes)
        if var in {o["variable"] for o in out}:
            raise S.EntradaInvalida("Una variable aparece dos veces.")
        if var in secretas:
            raise S.EntradaInvalida("Una de esas variables la rellena un secreto: propón una asignación o una rotación.")
        if not VALOR_PLANO.fullmatch(x["valor"]):
            raise S.EntradaInvalida(f"El valor de un ajuste admite {VALOR_PLANO_TEXTO}.")
        if parece_clave(x["valor"]):
            raise S.EntradaInvalida("Uno de los valores tiene la forma de una clave. Un ajuste va en claro: propón guardarla como secreto.")
        out.append({"variable": var, "valor": x["valor"]})
    return out


def normalizar(almacen: Almacen, mapa: dict, tipo: str, crudo, fijos, topo: dict | None = None, plantilla=None) -> dict:
    """Valida y pasa a nombres. Refs desconocidas, campos de más, rutas malas y
    destinos prohibidos se rechazan aquí. Los mensajes no repiten lo que llegó.
    `topo` es la topología de boveda.yaml (`topologia_de`); None si no se puede leer.
    `plantilla(servicio)` da el texto de su plantilla: hace falta para un ajuste."""
    if tipo not in TIPOS:
        raise S.EntradaInvalida(f"Tipo de propuesta desconocido ({TIPOS_TEXTO}).")
    if not isinstance(crudo, dict):
        raise S.EntradaInvalida("datos tiene que ser un objeto.")
    if set(crudo) - CAMPOS[tipo]:
        raise S.EntradaInvalida("La propuesta lleva campos que este tipo no admite.")
    despliegues = {str(k): v for k, v in (mapa.get("despliegues") or {}).items() if isinstance(v, dict)}
    if tipo == "alta":
        return _normalizar_alta(mapa, crudo, despliegues, fijos, topo)
    if tipo != "rotacion" and fijos is None:
        raise SinConfiguracion()

    if tipo == "programa":
        svc = S.validar_servicio(_texto(crudo, "servicio"))
        if svc in despliegues:
            raise S.EntradaInvalida("Ya hay un programa con ese nombre.")
        ct = S.validar_ct(crudo.get("ct"))
        if ct_prohibido(ct, despliegues, fijos, topo):
            raise Prohibido()
        ruta = S.validar_ruta(_texto(crudo, "ruta"))
        unidad = S.validar_unidad(_texto(crudo, "unidad"))
        mundo = _texto(crudo, "mundo") or "produccion"
        if mundo not in ("produccion", "desarrollo"):
            raise S.EntradaInvalida("El mundo es «produccion» o «desarrollo».")
        variables = crudo.get("variables", [])
        if not isinstance(variables, list) or len(variables) > MAX_VARIABLES:
            raise S.EntradaInvalida("variables tiene que ser una lista corta de nombres.")
        vs = []
        for v in variables:
            if not isinstance(v, str):
                raise S.EntradaInvalida("Cada variable es un nombre de texto.")
            v = S.validar_variable(v)
            if v in vs:
                raise S.EntradaInvalida("Una variable aparece dos veces.")
            vs.append(v)
        out = {"servicio": svc, "ct": ct, "ruta": ruta, "mundo": mundo, "variables": vs}
        if unidad:
            out["unidad"] = unidad
        return out

    if tipo == "ajuste":
        if not isinstance(crudo.get("programa"), str):
            raise S.EntradaInvalida("Falta el programa.")
        svc, d = programa_por_ref(almacen, despliegues, crudo["programa"])
        if ct_prohibido(d["ct"], despliegues, fijos, topo):
            raise Prohibido()
        return {"programa": svc, "ajustes": _normalizar_ajustes(crudo, plantilla(svc) if plantilla else None,
                                                                str(d.get("env") or "").startswith("/kubernetes/"))}

    if tipo == "asignacion":
        if not isinstance(crudo.get("programa"), str):
            raise S.EntradaInvalida("Falta el programa.")
        svc, d = programa_por_ref(almacen, despliegues, crudo["programa"])
        if ct_prohibido(d["ct"], despliegues, fijos, topo):
            raise Prohibido()
        var = S.validar_variable(_texto(crudo, "variable"), str(d.get("env") or "").startswith("/kubernetes/"))
        tiene_sec, tiene_nuevo = "secreto" in crudo, "nuevo" in crudo
        if tiene_sec == tiene_nuevo:
            raise S.EntradaInvalida("Una asignación lleva un secreto existente o uno nuevo, no los dos.")
        if tiene_sec:
            nombre, seccion, _ = secreto_por_ref(almacen, mapa, crudo["secreto"])
            if seccion != "services":
                raise S.EntradaInvalida("Solo se asignan secretos de services (no van en un .env).")
            return {"programa": svc, "variable": var, "secreto": nombre}
        n = crudo["nuevo"]
        if not isinstance(n, dict) or set(n) - {"nombre", "modo"}:
            raise S.EntradaInvalida("Un secreto nuevo lleva solo nombre y modo.")
        nombre = S.validar_nombre(str(n.get("nombre") or ""))
        modo = str(n.get("modo") or "interna")
        if modo not in S.MODOS:
            raise S.EntradaInvalida("Modo de rotación desconocido.")
        if nombre in {str(k) for s in S.SECCIONES for k in (mapa.get(s) or {})}:
            raise S.EntradaInvalida("Ya hay un secreto con ese nombre.")
        return {"programa": svc, "variable": var, "nuevo": {"nombre": nombre, "modo": modo}}

    if tipo == "destino":
        if not isinstance(crudo.get("programa"), str):
            raise S.EntradaInvalida("Falta el programa.")
        svc, d = programa_por_ref(almacen, despliegues, crudo["programa"])
        ct = d["ct"]                 # un CT o, desde la 0.4, una máquina con nombre (que ct_prohibido rechaza)
        if ct_prohibido(ct, despliegues, fijos, topo):
            raise Prohibido()
        nombre, _, _ = secreto_por_ref(almacen, mapa, crudo.get("secreto") if isinstance(crudo.get("secreto"), str) else "")
        formato = _texto(crudo, "formato")
        if formato not in FORMATOS_WEB:
            raise S.EntradaInvalida("Formato desconocido.")
        fichero = _texto(crudo, "fichero")
        if formato == "postgres_fila":
            if not BASE_DESTINO.match(fichero):
                raise S.EntradaInvalida("En postgres_fila el fichero es el nombre de la base (letras, cifras y _).")
        else:
            fichero = S.validar_ruta(fichero)
        destino = {"ct": ct, "servicio": svc, "formato": formato, "fichero": fichero}
        for campo, patron in (("clave", CLAVE_DESTINO), ("seccion", TRAMO_DESTINO), ("dentro", TRAMO_DESTINO)):
            v = _texto(crudo, campo)
            if v:
                if not patron.match(v):
                    raise S.EntradaInvalida(f"El campo {campo} tiene un formato no admitido.")
                destino[campo] = v
        modo, dueno = _texto(crudo, "modo"), _texto(crudo, "dueno")
        if modo or dueno:
            if formato not in FORMATOS_ENTERO:
                raise S.EntradaInvalida("Modo y dueño solo se fijan en un fichero entero.")
            if modo:
                if not MODO_DESTINO.match(modo):
                    raise S.EntradaInvalida("El modo es octal de cuatro cifras, como 0600.")
                destino["modo"] = modo
            if dueno:
                if not DUENO_DESTINO.match(dueno):
                    raise S.EntradaInvalida("El dueño no tiene un formato de usuario de sistema.")
                destino["dueno"] = dueno
        return {"programa": svc, "secreto": nombre, "destino": destino}

    # rotacion
    nombre, seccion, entrada = secreto_por_ref(almacen, mapa, crudo.get("secreto") if isinstance(crudo.get("secreto"), str) else "")
    if str(entrada.get("rotacion")) not in ("interna", "externa"):
        raise S.EntradaInvalida("Ese secreto no se rota desde una propuesta (su modo no es interna ni externa).")
    return {"secreto": nombre}
