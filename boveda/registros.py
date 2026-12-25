"""Auditoría, diario y caché de ensayos. Ninguno guarda valores.

- Auditoría (`BOVEDA_ESTADO/auditoria.jsonl`): quién hizo qué y cuándo. Accesos,
  desbloqueos, revelados y operaciones. Rechaza cualquier campo cuyo nombre
  sugiera un valor, y además cualquier línea que contenga un valor de la
  operación en curso (red de seguridad).
- Diario (`BOVEDA_DIARIO/diario.jsonl`): el MISMO fichero y formato que
  `ops/lib/diario.py` del motor (abrir/paso/cerrar). La web lo escribe como
  DATOS, sin importar código del motor, para que sus operaciones de varios pasos
  (entregar, retirar, rotar externa, adoptar) también queden abiertas si se
  cortan, y para que la CLI de rescate las vea.
- Caché de ensayos: el último ensayo de cada CT (solo nombres y veredictos),
  para enseñar la deriva sin desbloquear.
"""
import datetime
import json
import logging
import os
import pathlib
import re
import threading
import time
import uuid

CAMPOS_PROHIBIDOS = re.compile(
    r"(valor|value|secret_value|contenido|plain|contrasena|contraseña|password|frase|clave_age|identidad)", re.I)


class ValorEnRegistro(Exception):
    pass


def _ahora_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _comprobar(campos: dict) -> None:
    for k in campos:
        if CAMPOS_PROHIBIDOS.search(k):
            raise ValorEnRegistro(f"no se admite el campo «{k}»: ahí iría un valor")


def _anadir(fichero: pathlib.Path, linea: str) -> None:
    fichero.parent.mkdir(parents=True, exist_ok=True)
    pendiente = False
    if fichero.exists() and fichero.stat().st_size:
        with open(fichero, "rb") as f:
            f.seek(-1, os.SEEK_END)
            pendiente = f.read(1) != b"\n"
    fd = os.open(fichero, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(("\n" if pendiente else "") + linea + "\n")
        f.flush()
        os.fsync(f.fileno())


def _leer(fichero: pathlib.Path) -> list:
    if not fichero.exists():
        return []
    out = []
    for l in fichero.read_text(encoding="utf-8").split("\n"):
        if l.strip():
            try:
                out.append(json.loads(l))
            except ValueError:
                continue
    return out


class Rechazos:
    """Lo que se rechaza sin saber quién es se anota una vez por clase y ventana, con cuántas se callaron. Cada línea de
    la auditoría es un fsync: anotarlas todas dejaba a cualquiera de la tailnet llenar el disco (auditoría 2026-12)."""
    VENTANA = 600

    def __init__(self, auditoria, reloj=time.monotonic):
        self._auditoria, self._reloj = auditoria, reloj
        self._vistos: dict = {}
        self._lock = threading.Lock()

    def anotar(self, accion: str, quien: str, codigo: int, **campos) -> None:
        ahora, clave = self._reloj(), (accion, quien, codigo)
        with self._lock:
            desde, calladas = self._vistos.get(clave, (None, 0))
            if desde is not None and ahora - desde < self.VENTANA:
                self._vistos[clave] = (desde, calladas + 1)
                return
            self._vistos[clave] = (ahora, 0)
        if calladas:
            campos["calladas_antes"] = calladas
        self._auditoria.anotar(accion, quien, codigo=codigo, **campos)


class Auditoria:
    def __init__(self, fichero: pathlib.Path):
        self.fichero = pathlib.Path(fichero)
        self._lock = threading.Lock()
        # 0.9.0: (acción, quién, campos) tras cada línea escrita; lo pone la app con los avisos. Lo que falle en él
        # no cambia nada de la auditoría.
        self.oyente = None

    def anotar(self, accion: str, quien: str, valores=(), **campos) -> None:
        _comprobar(campos)
        linea = json.dumps({"cuando": _ahora_iso(), "accion": accion, "quien": quien, **campos},
                           ensure_ascii=False)
        from .seguridad import contiene_valor
        if contiene_valor(linea, valores):
            raise ValorEnRegistro("la línea de auditoría llevaba un valor: no se escribe")
        with self._lock:
            _anadir(self.fichero, linea)
        if self.oyente is not None:
            try:
                self.oyente(accion, quien, campos)
            except Exception:                       # noqa: BLE001 - un aviso que falla no tumba la petición
                logging.getLogger("boveda").exception("aviso de %s", accion)

    def leer(self, n: int = 300) -> list:
        return _leer(self.fichero)[-n:]


class Diario:
    """Compatible con ops/lib/diario.py (mismo fichero, mismos eventos)."""

    def __init__(self, directorio: pathlib.Path):
        self.fichero = pathlib.Path(directorio) / "diario.jsonl"
        self._lock = threading.Lock()

    def anotar(self, evento: dict) -> None:
        _comprobar(evento)
        with self._lock:
            _anadir(self.fichero, json.dumps({"cuando": _ahora_iso(), **evento}, ensure_ascii=False))

    def abrir(self, tipo: str, secreto: str, destinos: list, por: str) -> str:
        op = uuid.uuid4().hex[:12]
        self.anotar({"op": op, "evento": "abrir", "tipo": tipo, "secreto": secreto,
                     "destinos": [str(d) for d in destinos], "por": por})
        return op

    def paso(self, op: str, destino: str, estado: str, huella: str | None = None) -> None:
        self.anotar({"op": op, "evento": "paso", "destino": str(destino), "estado": estado,
                     **({"huella": huella} if huella else {})})

    def cerrar(self, op: str, resultado: str) -> None:
        self.anotar({"op": op, "evento": "cerrar", "resultado": resultado})

    def leer(self, n: int = 500) -> list:
        return _leer(self.fichero)[-n:]

    def abiertas(self) -> dict:
        ops = {}
        for e in _leer(self.fichero):
            op = e.get("op")
            if e.get("evento") == "abrir":
                ops[op] = {"tipo": e.get("tipo"), "secreto": e.get("secreto"), "destinos": e.get("destinos", []),
                           "hechos": {}, "abierta": e.get("cuando"), "por": e.get("por")}
            elif e.get("evento") == "paso" and op in ops:
                ops[op]["hechos"][e.get("destino")] = e.get("estado")
            elif e.get("evento") == "cerrar":
                ops.pop(op, None)
        return ops


class CacheEnsayos:
    def __init__(self, fichero: pathlib.Path):
        self.fichero = pathlib.Path(fichero)
        self._lock = threading.Lock()

    def leer(self) -> dict:
        try:
            return json.loads(self.fichero.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def guardar(self, ct: int, bloques: list) -> None:
        with self._lock:
            d = self.leer()
            d[str(ct)] = {"cuando": _ahora_iso(), "bloques": bloques}
            self._escribir(d)

    def marcar_entregado(self, ct) -> None:
        """0.4.15: tras una entrega que salió bien, el último ensayo ya no describe la máquina: se apunta cuándo se
        entregó para no seguir diciendo «cambios sin entregar». El siguiente ensayo lo sustituye."""
        with self._lock:
            d = self.leer()
            if str(ct) in d:
                d[str(ct)] = {**d[str(ct)], "entregado": _ahora_iso()}
                self._escribir(d)

    def _escribir(self, d: dict) -> None:
        """Con el cerrojo ya tomado."""
        self.fichero.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichero.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(d, ensure_ascii=False, indent=1))
        os.replace(tmp, self.fichero)
