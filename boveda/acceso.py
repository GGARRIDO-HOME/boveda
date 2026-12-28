"""Quién entra en la web (0.4): usuarios con contraseña y passkeys, sin depender de Tailscale.

Es la PRIMERA puerta: decide quién ve la web. La segunda sigue siendo la frase de la identidad age
(«Desbloquear»), que es la única que descifra. Una sesión de acceso no descifra nada.

Todo vive en `BOVEDA_ESTADO/acceso.json` (0600), que leen la web y la consola (`boveda acceso …`):

    usuarios   nombre → hash bcrypt de la contraseña, su papel (boveda/roles.py) y sus passkeys (clave pública COSE, contador)
    sesiones   sha256 del testigo de la cookie → usuario, cómo entró y cuándo la usó por última vez
    enlaces    sha256 del testigo de un enlace de un solo uso → usuario y caducidad

Nunca se guarda un testigo en claro: solo su sha256, como en el orquestador de agentes. Cada operación
relee el fichero con un cerrojo (`fcntl`), así que la consola y la web no se pisan.
"""
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import pathlib
import re
import secrets
import tempfile
import threading
import time

import bcrypt

from . import roles as RO

FICHERO = "acceso.json"
NOMBRE = re.compile(r"^[a-z0-9][a-z0-9._@-]{0,63}$")
MIN_CONTRASENA = 12
MAX_CONTRASENA = 256                 # bcrypt solo mira 72 bytes; más allá se hace sha256 antes (ver _preparar)
DIAS_SESION = 30                     # sin uso
DIAS_MAXIMOS = 90                    # desde que se abrió, se use o no: una cookie robada no vale para siempre
MAX_SESIONES = 50                    # por fichero: las más viejas salen primero
MIN_ENLACE = 15
TOQUE_S = 3600                       # «usada» se escribe como mucho una vez por hora y sesión
_HASH_FALSO = bcrypt.hashpw(b"nadie", bcrypt.gensalt(rounds=12))   # para que un usuario inexistente tarde igual


class ErrorAcceso(ValueError):
    """Un dato que no vale (nombre, contraseña corta…). El mensaje se puede enseñar."""


def validar_usuario(nombre: str) -> str:
    nombre = (nombre or "").strip().lower()
    if not NOMBRE.match(nombre):
        raise ErrorAcceso("El usuario: minúsculas, números y . _ @ - (hasta 64), empezando por letra o número.")
    return nombre


def validar_contrasena(contrasena: str) -> str:
    if not isinstance(contrasena, str) or len(contrasena) < MIN_CONTRASENA:
        raise ErrorAcceso(f"La contraseña necesita al menos {MIN_CONTRASENA} caracteres.")
    if len(contrasena) > MAX_CONTRASENA:
        raise ErrorAcceso(f"La contraseña no puede pasar de {MAX_CONTRASENA} caracteres.")
    return contrasena


def _preparar(contrasena: str) -> bytes:
    """bcrypt corta en 72 bytes: dos contraseñas largas con el mismo principio valdrían igual. Se pasa por sha256
    (en base64, sin bytes nulos) para que cuente toda."""
    import base64
    return base64.b64encode(hashlib.sha256(contrasena.encode("utf-8")).digest())


def huella(testigo: str) -> str:
    return hashlib.sha256(testigo.encode("utf-8")).hexdigest()


def papel_de(u: dict) -> str:
    """El papel de un usuario. Los de antes de la 0.13.0 no lo llevan: podían todo y siguen igual. Uno que no se entiende es el menor."""
    rol = u.get("rol", RO.ADMINISTRAR)
    return rol if rol in RO.ROLES else RO.PROPONER


def _entra(u: dict) -> bool:
    return bool(u.get("hash") or u.get("passkeys"))


def _vacio() -> dict:
    return {"version": 1, "usuarios": {}, "sesiones": {}, "enlaces": {}}


class Almacen:
    """El fichero de acceso. Sin estado en memoria: cada método lee, cambia y escribe bajo el cerrojo."""

    def __init__(self, estado: pathlib.Path, reloj=time.time, dias_sesion: int = DIAS_SESION):
        self.ruta = pathlib.Path(estado) / FICHERO
        self.reloj = reloj
        self.vida = dias_sesion * 86400
        self._hilo = threading.Lock()

    # ── Fichero ──────────────────────────────────────────────────────────────
    @contextlib.contextmanager
    def _abierto(self, escribir: bool):
        with self._hilo:
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            cerrojo = os.open(str(self.ruta) + ".cerrojo", os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(cerrojo, fcntl.LOCK_EX if escribir else fcntl.LOCK_SH)
                datos = self._leer()
                yield datos
                if escribir:
                    self._escribir(datos)
            finally:
                os.close(cerrojo)

    def _leer(self) -> dict:
        try:
            texto = self.ruta.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _vacio()
        datos = json.loads(texto)
        if not isinstance(datos, dict) or datos.get("version") != 1:
            raise ErrorAcceso(f"{self.ruta} no tiene el formato esperado (version 1).")
        for k in ("usuarios", "sesiones", "enlaces"):
            datos.setdefault(k, {})
        return datos

    def _escribir(self, datos: dict) -> None:
        fd, tmp = tempfile.mkstemp(prefix=".acceso.", dir=str(self.ruta.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(datos, f, indent=1, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.ruta)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            raise

    # ── Usuarios ─────────────────────────────────────────────────────────────
    def usuarios(self) -> list:
        with self._abierto(False) as d:
            return sorted(d["usuarios"])

    def cuentas_y_passkeys(self) -> dict:
        """0.9.0 (A10): {usuario: nº de passkeys}, para avisar de lo nuevo aunque se diera de alta en la consola."""
        with self._abierto(False) as d:
            return {u: len(v.get("passkeys", [])) for u, v in d["usuarios"].items()}

    def hay_usuarios(self) -> bool:
        return bool(self.usuarios())

    def ficha(self, usuario: str) -> dict | None:
        with self._abierto(False) as d:
            u = d["usuarios"].get(usuario)
            if u is None:
                return None
            return {"nombre": usuario, "tiene_contrasena": bool(u.get("hash")), "rol": papel_de(u),
                    "passkeys": [dict(p) for p in u.get("passkeys", [])],
                    "sesiones": sum(1 for s in d["sesiones"].values() if s.get("usuario") == usuario)}

    def _alta(self, d: dict, nombre: str, hash_: str | None, rol: str | None) -> None:
        """El primero administra (es quien monta la bóveda). Los siguientes, si no se dice otra cosa, solo proponen."""
        if rol is not None and rol not in RO.ROLES:
            raise ErrorAcceso(f"El papel es {', '.join(RO.ROLES)}.")
        rol = rol or (RO.PROPONER if d["usuarios"] else RO.ADMINISTRAR)
        d["usuarios"][nombre] = {"hash": hash_, "creado": self._iso(), "passkeys": [], "rol": rol}

    def crear_usuario(self, nombre: str, contrasena: str | None = None, rol: str | None = None) -> str:
        """Crea un usuario. Sin contraseña queda pendiente: solo entra con un enlace de un solo uso."""
        nombre = validar_usuario(nombre)
        hash_ = None if contrasena is None else self._hash(contrasena)
        with self._abierto(True) as d:
            if nombre in d["usuarios"]:
                raise ErrorAcceso(f"El usuario «{nombre}» ya existe.")
            self._alta(d, nombre, hash_, rol)
        return nombre

    @staticmethod
    def _otro_administra(d: dict, usuario: str) -> bool:
        return any(u != usuario and papel_de(v) == RO.ADMINISTRAR and _entra(v) for u, v in d["usuarios"].items())

    def poner_papel(self, usuario: str, rol: str) -> str:
        """Cambia el papel y cierra las sesiones de esa persona si baja. -> el papel que tenía. Siempre queda alguien que administre
        y pueda entrar: si no, nadie podría arreglarlo desde la web."""
        if rol not in RO.ROLES:
            raise ErrorAcceso(f"El papel es {', '.join(RO.ROLES)}.")
        with self._abierto(True) as d:
            u = d["usuarios"].get(usuario)
            if u is None:
                raise ErrorAcceso(f"No existe el usuario «{usuario}».")
            antes = papel_de(u)
            if antes == RO.ADMINISTRAR != rol and not self._otro_administra(d, usuario):
                raise ErrorAcceso("Es la única persona que administra: da antes ese papel a otra que ya pueda entrar.")
            u["rol"] = rol
            if RO.ROLES.index(rol) < RO.ROLES.index(antes):
                self._cerrar(d, usuario)
            return antes

    def poner_contrasena(self, usuario: str, contrasena: str, salvo_sesion: str | None = None) -> None:
        """Cambia la contraseña y cierra las demás sesiones del usuario (la actual, si se dice, se queda)."""
        hash_ = self._hash(contrasena)
        with self._abierto(True) as d:
            u = d["usuarios"].get(usuario)
            if u is None:
                raise ErrorAcceso(f"No existe el usuario «{usuario}».")
            u["hash"] = hash_
            self._cerrar(d, usuario, salvo=salvo_sesion)

    def borrar_usuario(self, usuario: str, *, aunque_sea_el_ultimo: bool = True) -> None:
        with self._abierto(True) as d:
            u = d["usuarios"].get(usuario)
            if u is None:
                raise ErrorAcceso(f"No existe el usuario «{usuario}».")
            if not aunque_sea_el_ultimo and papel_de(u) == RO.ADMINISTRAR and not self._otro_administra(d, usuario):
                raise ErrorAcceso("Es la única persona que administra: da antes ese papel a otra que ya pueda entrar.")
            del d["usuarios"][usuario]
            self._cerrar(d, usuario)
            d["enlaces"] = {k: v for k, v in d["enlaces"].items() if v.get("usuario") != usuario}

    def comprobar_contrasena(self, usuario: str, contrasena: str) -> bool:
        """Tiempo parecido exista o no el usuario: siempre hay un bcrypt."""
        try:
            usuario = validar_usuario(usuario)
        except ErrorAcceso:
            usuario = ""
        with self._abierto(False) as d:
            u = d["usuarios"].get(usuario) if usuario else None
            hash_ = (u or {}).get("hash")
        if not isinstance(contrasena, str) or len(contrasena) > MAX_CONTRASENA:
            contrasena = ""
        bueno = bcrypt.checkpw(_preparar(contrasena), (hash_ or _HASH_FALSO.decode()).encode())
        return bool(hash_) and bueno

    def _hash(self, contrasena: str) -> str:
        return bcrypt.hashpw(_preparar(validar_contrasena(contrasena)), bcrypt.gensalt(rounds=12)).decode()

    # ── Sesiones ─────────────────────────────────────────────────────────────
    def nueva_sesion(self, usuario: str, via: str, passkey: str | None = None) -> str:
        testigo = secrets.token_urlsafe(32)
        t = self.reloj()
        with self._abierto(True) as d:
            if usuario not in d["usuarios"]:
                raise ErrorAcceso(f"No existe el usuario «{usuario}».")
            self._purgar(d, t)
            d["sesiones"][huella(testigo)] = {"usuario": usuario, "via": via, "passkey": passkey,
                                              "creada": t, "usada": t}
            if len(d["sesiones"]) > MAX_SESIONES:
                viejas = sorted(d["sesiones"].items(), key=lambda kv: kv[1].get("usada", 0))
                for k, _ in viejas[:len(d["sesiones"]) - MAX_SESIONES]:
                    del d["sesiones"][k]
        return testigo

    def sesion(self, testigo: str | None) -> dict | None:
        """-> {usuario, via, passkey, id} o None. Renueva «usada» como mucho una vez por hora."""
        if not testigo or len(testigo) > 128:
            return None
        clave = huella(testigo)
        t = self.reloj()
        with self._abierto(False) as d:
            s = d["sesiones"].get(clave)
            vigente = (s is not None and t - s.get("usada", 0) <= self.vida
                       and t - s.get("creada", 0) <= DIAS_MAXIMOS * 86400
                       and s.get("usuario") in d["usuarios"])
            rol = papel_de(d["usuarios"][s["usuario"]]) if vigente else ""        # en cada petición: un cambio vale ya
        if not vigente:
            return None
        if t - s.get("usada", 0) > TOQUE_S:
            with self._abierto(True) as d:
                if clave in d["sesiones"]:
                    d["sesiones"][clave]["usada"] = t
        return {"usuario": s["usuario"], "via": s.get("via"), "passkey": s.get("passkey"), "id": clave[:12], "rol": rol}

    def ids_sesiones(self, usuario: str) -> set:
        """Los ids cortos (los que lleva la sesión de la frase) de las sesiones de acceso vivas del usuario."""
        with self._abierto(False) as d:
            return {k[:12] for k, s in d["sesiones"].items() if s.get("usuario") == usuario}

    def cerrar_sesion(self, testigo: str | None) -> None:
        if not testigo:
            return
        with self._abierto(True) as d:
            d["sesiones"].pop(huella(testigo), None)

    def cerrar_sesiones(self, usuario: str | None = None, salvo: str | None = None) -> int:
        with self._abierto(True) as d:
            return self._cerrar(d, usuario, salvo=salvo)

    def _cerrar(self, d: dict, usuario: str | None, salvo: str | None = None, passkey: str | None = None) -> int:
        quedan, salvo_h = {}, huella(salvo) if salvo else None
        for k, s in d["sesiones"].items():
            del_usuario = usuario is None or s.get("usuario") == usuario
            de_la_passkey = passkey is None or s.get("passkey") == passkey
            if del_usuario and de_la_passkey and k != salvo_h:
                continue
            quedan[k] = s
        cerradas = len(d["sesiones"]) - len(quedan)
        d["sesiones"] = quedan
        return cerradas

    def _purgar(self, d: dict, t: float) -> None:
        d["sesiones"] = {k: s for k, s in d["sesiones"].items()
                         if t - s.get("usada", 0) <= self.vida and t - s.get("creada", 0) <= DIAS_MAXIMOS * 86400}
        d["enlaces"] = {k: e for k, e in d["enlaces"].items() if e.get("caduca", 0) > t}

    # ── Enlaces de un solo uso (primer acceso y recuperación) ───────────────
    def crear_enlace(self, usuario: str, minutos: int = MIN_ENLACE, rol: str | None = None, solo_frase: bool = False) -> str:
        """Un testigo para poner contraseña desde el navegador. Crea el usuario si no existe, con ese papel (a uno que ya existe no
        se lo cambia). `solo_frase`: la persona ya tiene contraseña y solo le falta su frase (boveda/llaves.py)."""
        usuario = validar_usuario(usuario)
        testigo = secrets.token_urlsafe(32)
        t = self.reloj()
        with self._abierto(True) as d:
            self._purgar(d, t)
            if usuario not in d["usuarios"]:
                self._alta(d, usuario, None, rol)
            d["enlaces"] = {k: e for k, e in d["enlaces"].items() if e.get("usuario") != usuario}
            d["enlaces"][huella(testigo)] = {"usuario": usuario, "caduca": t + minutos * 60,
                                             **({"solo_frase": True} if solo_frase else {})}
        return testigo

    def con_enlace(self) -> set:
        """Las personas con un enlace que todavía vale."""
        with self._abierto(False) as d:
            return {e.get("usuario") for e in d["enlaces"].values() if e.get("caduca", 0) > self.reloj()}

    def es_solo_frase(self, testigo: str) -> bool:
        with self._abierto(False) as d:
            return bool(d["enlaces"].get(huella(testigo), {}).get("solo_frase"))

    def ver_enlace(self, testigo: str | None) -> str | None:
        """El usuario del enlace, SIN gastarlo (para enseñar el formulario)."""
        if not testigo or len(testigo) > 128:
            return None
        with self._abierto(False) as d:
            e = d["enlaces"].get(huella(testigo))
            if e is None or e.get("caduca", 0) <= self.reloj() or e.get("usuario") not in d["usuarios"]:
                return None
            return e["usuario"]

    def usar_enlace(self, testigo: str | None, contrasena: str | None) -> str | None:
        """Gasta el enlace y pone la contraseña en una sola escritura. Cierra las sesiones viejas del usuario
        (si alguien perdió el acceso, las que hubiera ya no valen). Uno de `solo_frase` no toca la contraseña ni las sesiones.
        -> usuario, o None si no vale."""
        if not testigo or len(testigo) > 128:
            return None
        hash_ = None if contrasena is None else self._hash(contrasena)       # antes del cerrojo: una corta no gasta el enlace
        with self._abierto(True) as d:
            e = d["enlaces"].pop(huella(testigo), None)
            if e is None or e.get("caduca", 0) <= self.reloj() or e.get("usuario") not in d["usuarios"]:
                return None
            if bool(e.get("solo_frase")) != (contrasena is None):
                return None
            if hash_ is not None:
                d["usuarios"][e["usuario"]]["hash"] = hash_
                self._cerrar(d, e["usuario"])
            return e["usuario"]

    # ── Passkeys ─────────────────────────────────────────────────────────────
    def anadir_passkey(self, usuario: str, *, id_: str, clave: str, contador: int, nombre: str,
                       manija: str) -> None:
        nombre = (nombre or "").strip()[:60] or "passkey"
        with self._abierto(True) as d:
            u = d["usuarios"].get(usuario)
            if u is None:
                raise ErrorAcceso(f"No existe el usuario «{usuario}».")
            if any(p["id"] == id_ for v in d["usuarios"].values() for p in v.get("passkeys", [])):
                raise ErrorAcceso("Esa passkey ya está registrada.")
            u.setdefault("passkeys", []).append({"id": id_, "clave": clave, "contador": int(contador),
                                                 "nombre": nombre, "manija": manija,
                                                 "creada": self._iso(), "usada": None})

    def passkey(self, id_: str) -> tuple | None:
        """-> (usuario, passkey) por el id de la credencial."""
        with self._abierto(False) as d:
            for usuario, u in d["usuarios"].items():
                for p in u.get("passkeys", []):
                    if hmac.compare_digest(p["id"].encode(), id_.encode()):
                        return usuario, dict(p)
        return None

    def ids_passkeys(self, usuario: str) -> list:
        with self._abierto(False) as d:
            return [p["id"] for p in d["usuarios"].get(usuario, {}).get("passkeys", [])]

    def passkey_usada(self, id_: str, contador: int, visto: int) -> bool:
        """Apunta el contador nuevo SOLO si sigue siendo el que se vio al verificar (comparar e intercambiar):
        dos firmas simultáneas con el mismo contador no pasan las dos. -> False si otra llegó antes."""
        with self._abierto(True) as d:
            for u in d["usuarios"].values():
                for p in u.get("passkeys", []):
                    if p["id"] == id_:
                        if int(p.get("contador", 0)) != int(visto) or (contador and contador <= visto):
                            return False
                        p["contador"] = int(contador)
                        p["usada"] = self._iso()
                        return True
        return False

    def borrar_passkey(self, usuario: str, id_: str) -> bool:
        """Borra la passkey y cierra las sesiones que abrió."""
        with self._abierto(True) as d:
            u = d["usuarios"].get(usuario)
            if u is None:
                return False
            antes = len(u.get("passkeys", []))
            u["passkeys"] = [p for p in u.get("passkeys", []) if p["id"] != id_]
            if len(u["passkeys"]) == antes:
                return False
            self._cerrar(d, usuario, passkey=id_)
            return True

    def _iso(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.reloj()))
