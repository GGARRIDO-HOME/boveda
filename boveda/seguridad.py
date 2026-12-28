"""Piezas de seguridad de la web: identidad, sesiones, límite de intentos y
validación de entradas.

LA IDENTIDAD DESCIFRADA vive solo aquí, en un bytearray dentro de la sesión del
servidor. No va a la cookie (la cookie es un identificador aleatorio), no va a
disco, no va a argv ni a un log. Se entrega a los procesos hijos por la variable
SOPS_AGE_KEY y se sobrescribe con ceros al bloquear o caducar. Python crea
copias inmutables al convertirla en str para el entorno del hijo: eso no se
puede evitar en Python puro y queda escrito en el README («lo mejor que permita
Python»).
"""
import hmac
import re
import secrets
import threading
import time
from dataclasses import dataclass, field

import pyrage

# ── Validación de entradas (I11) ──────────────────────────────────────────────
NOMBRE_OK = re.compile(r"^[a-z0-9_]+$")
VARIABLE_OK = re.compile(r"^[A-Z][A-Z0-9_]*$")
SERVICIO_OK = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MODOS = ("interna", "externa", "derivada", "no_rotar", "postgres", "mysql")
SECCIONES = ("services", "infrastructure")
ALFABETOS = {
    "alnum": "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789",
    "hex": "0123456789abcdef",
    "urlsafe": "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_",
    # Sin $ ` ' " \ ni espacio: un valor GENERADO no debe necesitar comillas en un .env.
    "simbolos": "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789!#%+,-.:=@^_~",
    # 0.7.3: una contraseña de Wi-Fi se teclea en un móvil o una tele: sin 0/O, 1/l/I, ni símbolos. WPA admite de 8
    # a 63 caracteres (más es una clave en hexadecimal, no una frase).
    "wifi": "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789",
}
MAX_ALFABETO = {"wifi": 63}
LONGITUD_MIN, LONGITUD_MAX = 16, 256


class EntradaInvalida(ValueError):
    pass


def validar_nombre(nombre: str) -> str:
    nombre = (nombre or "").strip()
    if not NOMBRE_OK.match(nombre) or len(nombre) > 64:
        raise EntradaInvalida("El nombre solo admite minúsculas, cifras y guion bajo (^[a-z0-9_]+$), hasta 64.")
    return nombre


def validar_variable(var: str, secret: bool = False) -> str:
    """`secret` (0.15.0): la clave de un Secret de Kubernetes, que puede ir en minúsculas y con puntos o guiones."""
    var = (var or "").strip()
    if secret:
        if not VARIABLE_ENV.fullmatch(var) or len(var) > 64:
            raise EntradaInvalida("La clave de un Secret: letras, cifras, _, puntos y guiones, empezando por letra.")
        return var
    if not VARIABLE_OK.match(var) or len(var) > 64:
        raise EntradaInvalida("La variable tiene que cumplir [A-Z][A-Z0-9_]*.")
    return var


def validar_ruta(ruta: str) -> str:
    """Ruta de destino: absoluta, sin `..`, sin comillas ni nada que un shell
    interprete (regla I11 del plan: «una ruta con ' o con .. se rechaza»)."""
    ruta = (ruta or "").strip()
    if not ruta.startswith("/") or ".." in ruta or len(ruta) > 255:
        raise EntradaInvalida("La ruta tiene que ser absoluta y sin «..».")
    if any(c in ruta for c in "'\"`$\\ *?[]{};&|<>\n\r\t"):
        raise EntradaInvalida("La ruta no puede llevar comillas, espacios ni caracteres de shell.")
    return ruta


# Sin guion inicial: el deployer la usa sin comillas (`systemctl restart $unidad`),
# y `--help` pasaría por una unidad. La misma regla que ops/lib/registro.py.
UNIDAD_OK = re.compile(r"^[A-Za-z0-9@_][A-Za-z0-9@_.-]*$")
UNIDAD_WEB = re.compile(r"[A-Za-z0-9@_][A-Za-z0-9@_.-]{0,127}")
# 0.7.2: el nombre de una variable tal como puede estar en un .env ajeno (Explorar); la bóveda solo gestiona como
# secreto las que cumplen VARIABLE_OK.
VARIABLE_ENV = re.compile(r"(?=.{1,128}\Z)[A-Za-z_][A-Za-z0-9_]*(?:[.-][A-Za-z0-9_]+)*")
PALABRAS_SECRETAS = ("PASSWORD", "PASSWD", "PASS", "PWD", "SECRET", "TOKEN", "KEY", "PRIVATE", "CREDENTIAL", "SALT",
                     "CLAVE", "CONTRASENA", "AUTH", "DSN", "DATABASE_URL", "WEBHOOK", "KEYS", "HASH", "SESSION",
                     "SIGNING", "COOKIE", "CERT")


def parece_secreto(nombre: str) -> bool:
    """¿El nombre de la variable suena a secreto? Solo propone: la persona decide al importar."""
    partes = re.split(r"[_\W]+", nombre.upper())
    return any(p in partes for p in PALABRAS_SECRETAS) or any(w in nombre.upper() for w in
                                                              ("PASSWORD", "SECRET", "TOKEN", "APIKEY", "DATABASE_URL"))


def validar_servicio(svc: str) -> str:
    svc = (svc or "").strip()
    if not SERVICIO_OK.match(svc) or len(svc) > 64:
        raise EntradaInvalida("El servicio solo admite minúsculas, cifras y guiones (^[a-z0-9][a-z0-9-]*$).")
    return svc


def validar_ct(ct) -> int:
    s = str(ct or "").strip()
    if not s.isdigit() or not (100 <= int(s) <= 999999):
        raise EntradaInvalida("El CT tiene que ser un número (100 o más).")
    return int(s)


MAQUINA = re.compile(r"[a-z][a-z0-9.-]{0,62}")


def validar_destino(ct, maquinas=frozenset()) -> int | str:
    """0.4: un destino es un CT (número, 100 o más) o una máquina declarada en `topologia` de boveda.yaml
    (`maquinas`, `hosts` o un nodo). Una máquina que no está declarada no vale: la web no inventa a dónde va
    un valor."""
    s = str(ct or "").strip()
    if s.isdigit():
        return validar_ct(s)
    if not MAQUINA.fullmatch(s):
        raise EntradaInvalida("El destino es un CT (número) o el nombre de una máquina de boveda.yaml.")
    if s not in maquinas:
        raise EntradaInvalida(f"La máquina «{s}» no está en `topologia` de boveda.yaml.")
    return s


def validar_unidad(u: str) -> str:
    u = (u or "").strip()
    if u and (not UNIDAD_OK.match(u) or len(u) > 128):
        raise EntradaInvalida("La unidad solo admite letras, cifras y @_.-")
    return u


def nombres_de_env_example(texto: str) -> list:
    """De un .env.example pegado se toman SOLO los nombres: los valores se
    descartan sin mirarlos, porque pueden ser secretos de verdad."""
    nombres = []
    for linea in (texto or "").splitlines():
        l = linea.strip()
        if not l or l.startswith("#") or "=" not in l:
            continue
        nombre = l.split("=", 1)[0].strip()
        if nombre.startswith("export "):
            nombre = nombre[len("export "):].strip()
        if VARIABLE_OK.match(nombre) and nombre not in nombres:
            nombres.append(nombre)
    return nombres


def generar_valor(longitud: int, alfabeto: str) -> bytearray:
    if alfabeto not in ALFABETOS:
        raise EntradaInvalida("Alfabeto desconocido.")
    maximo = MAX_ALFABETO.get(alfabeto, LONGITUD_MAX)
    if not (LONGITUD_MIN <= longitud <= maximo):
        raise EntradaInvalida(f"La longitud va de {LONGITUD_MIN} a {maximo}.")
    a = ALFABETOS[alfabeto]
    return bytearray("".join(secrets.choice(a) for _ in range(longitud)).encode())


def validar_valor_pegado(valor: str, seccion: str) -> None:
    """Comillas, `=`, `$`, `#` y espacios valen: el motor los guarda tal cual.
    Un salto de línea no cabe en services (es un .env): va en infrastructure."""
    if not valor:
        raise EntradaInvalida("El valor está vacío.")
    if len(valor) > 16384:
        raise EntradaInvalida("El valor es demasiado largo.")
    if "\x00" in valor:
        raise EntradaInvalida("El valor tiene un carácter nulo.")
    if ("\n" in valor.rstrip("\n") or "\r" in valor) and seccion == "services":
        raise EntradaInvalida("Un valor con saltos de línea no cabe en services (.env): usa la sección infrastructure.")


def borrar(buf) -> None:
    """Sobrescribe con ceros un bytearray (lo mejor que permite Python)."""
    if isinstance(buf, bytearray):
        for i in range(len(buf)):
            buf[i] = 0


def tapar(texto: str, valores) -> str:
    """Sustituye cualquier valor conocido de la operación por ‹valor›. Red de
    seguridad para la salida de los hijos: el motor no imprime valores, pero
    esto no depende de que lo haga bien."""
    texto = texto or ""
    for v in valores:
        if isinstance(v, (bytes, bytearray)):
            v = bytes(v).decode(errors="replace")
        if v and len(v) >= 4:
            texto = texto.replace(v, "‹valor›")
            # Algunas herramientas muestran el valor sin bordes
            if v.strip() and v.strip() != v and len(v.strip()) >= 4:
                texto = texto.replace(v.strip(), "‹valor›")
    return texto


def contiene_valor(texto: str, valores) -> bool:
    for v in valores:
        if isinstance(v, (bytes, bytearray)):
            v = bytes(v).decode(errors="replace")
        if v and len(v) >= 4 and (v in texto or (v.strip() and len(v.strip()) >= 4 and v.strip() in texto)):
            return True
    return False


# Búsqueda SIN valores por huellas HMAC (vault/huellas.json + pimienta). Es la
# misma regla que ops/lib/huellas.py (trozos entre separadores, HMAC-SHA256
# recortado a 16), reescrita aquí porque la web no importa código del motor:
# solo lee sus DATOS. Si el motor cambia la regla, la prueba de contrato
# `test_contrato_huellas_detecta` lo caza.
_SEPARADORES = r"\s\"'`=:,;()\[\]{}<>|\\/@?&#"
_TROZO = re.compile(f"[^{_SEPARADORES}]+")
MINIMO_HUELLA = 8


def hp(valor: str, pimienta: bytes) -> str:
    return hmac.new(pimienta, valor.encode(), "sha256").hexdigest()[:16]


def secretos_por_huellas(texto: str, huellas: dict, pimienta: bytes) -> set:
    """Nombres de secretos del vault que aparecen en `texto`, sin conocer valores."""
    if not texto or not pimienta or not isinstance(huellas, dict):
        return set()
    if huellas.get("pimienta") != hp("pimienta", pimienta)[:8]:
        return set()
    agujas = huellas.get("agujas") or {}
    fuera = set()
    for m in _TROZO.finditer(texto):
        t = m.group(0)
        if len(t) >= MINIMO_HUELLA and hp(t, pimienta) in agujas:
            fuera.add(agujas[hp(t, pimienta)])
    return fuera


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")


def sin_ansi(texto: str) -> str:
    return ANSI.sub("", texto or "")


# Los que no se ven o mueven el texto de sitio: controles (menos tabulador y salto), dirección del texto (U+202E…), ancho
# cero y los separadores que otro programa toma por un salto de línea.
NO_SE_VE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")


def a_la_vista(texto: str) -> str:
    """El texto de otro, para que una persona lo revise: lo que no se ve se escribe con su código. Un «\\r» en medio de una
    línea la partía en dos al enseñarla, y el segundo trozo parecía no haber cambiado (auditoría 2026-12)."""
    return NO_SE_VE.sub(lambda m: f"⟨U+{ord(m.group(0)):04X}⟩", texto or "")


# ── Identidad age cifrada con frase ───────────────────────────────────────────
class ContrasenaIncorrecta(Exception):
    pass


def cifrar_identidad(identidad: bytes, frase: str) -> bytes:
    """Formato age con receptor scrypt: se abre igual con `age -d`."""
    claves = extraer_claves(identidad)
    try:
        return pyrage.passphrase.encrypt(bytes(identidad), frase)
    finally:
        borrar(claves)


def extraer_claves(texto: bytes) -> bytearray:
    """Solo las líneas AGE-SECRET-KEY-…, validadas. Lanza ValueError si no hay."""
    salida = bytearray()
    for linea in bytes(texto).splitlines():
        linea = linea.strip()
        if linea.startswith(b"AGE-SECRET-KEY-"):
            try:
                pyrage.x25519.Identity.from_str(linea.decode())
            except Exception as e:  # noqa: BLE001 - no se propaga el texto
                raise ValueError("una línea AGE-SECRET-KEY no es válida") from None
            salida += linea + b"\n"
    if not salida:
        raise ValueError("no hay ninguna identidad AGE-SECRET-KEY")
    return salida


def abrir_identidad(cifrada: bytes, contrasena: str) -> bytearray:
    if not contrasena:
        raise ContrasenaIncorrecta()
    try:
        claro = pyrage.passphrase.decrypt(cifrada, contrasena)
    except Exception:  # noqa: BLE001
        raise ContrasenaIncorrecta() from None
    try:
        return extraer_claves(claro)
    except ValueError:
        raise ContrasenaIncorrecta() from None


# ── Sesiones del servidor ─────────────────────────────────────────────────────
@dataclass
class Pendiente:
    """Una operación planificada (ya ensayada) que espera confirmación."""
    id: str
    tipo: str
    datos: dict
    valor: bytearray | None = None
    creada: float = 0.0


@dataclass
class Sesion:
    sid: str
    csrf: str
    creada: float
    usada: float
    login: str = ""
    identidad: bytearray | None = None
    expira: float = 0.0
    # 0.7.5: cuándo se desbloqueó. El uso alarga `expira`, pero nunca más allá de abierta + el tope de horas.
    abierta: float = 0.0
    pendientes: dict = field(default_factory=dict)
    # Valores que han pasado por esta sesión (pegados, generados, revelados).
    # Sirven para rechazar un mensaje de commit que los lleve; se borran al bloquear.
    valores: list = field(default_factory=list)

    def desbloqueada(self, ahora: float) -> bool:
        return self.identidad is not None and ahora < self.expira

    def alargar(self, ahora: float, minutos: float, horas_max: float) -> None:
        """Hay uso: la sesión sigue `minutos` más, sin pasar del tope desde que se desbloqueó (0 = sin tope)."""
        fin = ahora + minutos * 60
        if horas_max > 0:
            fin = min(fin, self.abierta + horas_max * 3600)
        self.expira = fin

    def en_el_tope(self, horas_max: float) -> bool:
        """El tope de horas es lo que manda: seguir usándola ya no la alarga."""
        return horas_max > 0 and self.expira >= self.abierta + horas_max * 3600

    def clave(self) -> str:
        """La identidad como str para SOPS_AGE_KEY. Copia efímera e inevitable."""
        return bytes(self.identidad).decode() if self.identidad is not None else ""

    def recordar(self, valor) -> None:
        if valor:
            self.valores.append(bytearray(valor))

    def bloquear(self) -> None:
        borrar(self.identidad)
        self.identidad = None
        self.expira = 0.0
        self.abierta = 0.0
        for p in self.pendientes.values():
            borrar(p.valor)
            p.valor = None
        self.pendientes.clear()
        for v in self.valores:
            borrar(v)
        self.valores.clear()


class Sesiones:
    MAX = 500
    ANONIMA_HORAS = 12

    def __init__(self, reloj, maximo: int | None = None, horas_anonima: float | None = None):
        self._reloj = reloj
        if maximo is not None:
            self.MAX = maximo
        if horas_anonima is not None:
            self.ANONIMA_HORAS = horas_anonima
        self._s: dict[str, Sesion] = {}
        self._lock = threading.Lock()

    def nueva(self, login: str = "") -> Sesion:
        ahora = self._reloj()
        with self._lock:
            self._purgar(ahora)
            if len(self._s) >= self.MAX:
                # La más antigua sin desbloquear fuera: un aluvión de peticiones
                # anónimas no puede llenar la memoria.
                viejas = sorted((s for s in self._s.values() if s.identidad is None), key=lambda s: s.usada)
                for s in viejas[: len(self._s) - self.MAX + 1]:
                    self._s.pop(s.sid, None)
            s = Sesion(sid=secrets.token_urlsafe(32), csrf=secrets.token_urlsafe(32),
                       creada=ahora, usada=ahora, login=login)
            self._s[s.sid] = s
            return s

    def obtener(self, sid: str | None) -> Sesion | None:
        if not sid:
            return None
        ahora = self._reloj()
        with self._lock:
            self._purgar(ahora)
            s = self._s.get(sid)
            if s:
                s.usada = ahora
            return s

    def rotar(self, s: Sesion) -> None:
        """Identificador y CSRF nuevos al cambiar de privilegio (desbloquear):
        una cookie fijada antes por otro no sirve después."""
        with self._lock:
            self._s.pop(s.sid, None)
            s.sid, s.csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self._s[s.sid] = s

    def eliminar(self, sid: str) -> None:
        with self._lock:
            s = self._s.pop(sid, None)
            if s:
                s.bloquear()

    def purgar(self) -> None:
        """Lo llama un hilo cada pocos segundos: una sesión caducada pierde la
        identidad aunque nadie vuelva a hacer una petición."""
        with self._lock:
            self._purgar(self._reloj())

    def _purgar(self, ahora: float) -> None:
        for sid, s in list(self._s.items()):
            if s.identidad is not None and ahora >= s.expira:
                s.bloquear()               # caducó: la identidad se borra YA
            if s.identidad is None and ahora - s.usada > self.ANONIMA_HORAS * 3600:
                self._s.pop(sid, None)

    def todas(self):
        with self._lock:
            return list(self._s.values())


def csrf_valido(sesion: Sesion | None, token: str | None) -> bool:
    return bool(sesion and token and hmac.compare_digest(sesion.csrf, token))


class Limitador:
    """Fallos de contraseña por origen dentro de una ventana deslizante."""

    def __init__(self, reloj, maximo: int, ventana_s: int):
        self._reloj, self.maximo, self.ventana = reloj, maximo, ventana_s
        self._fallos: dict[str, list] = {}
        self._lock = threading.Lock()

    def _vivos(self, origen: str) -> list:
        ahora = self._reloj()
        l = [t for t in self._fallos.get(origen, []) if ahora - t < self.ventana]
        self._fallos[origen] = l
        return l

    def reservar(self, origen: str) -> int:
        """Reserva un intento ANTES de descifrar, todo bajo el mismo cerrojo: 0 si cabe (y ya cuenta), o los
        segundos que faltan. Así ocho peticiones a la vez no pasan todas el control antes de que ninguna falle."""
        with self._lock:
            l = self._vivos(origen)
            if len(l) >= self.maximo:
                return max(1, int(self.ventana - (self._reloj() - l[0])))
            l.append(self._reloj())
            return 0

    def anular(self, origen: str) -> None:
        """Quita la reserva de un intento que no fue una contraseña mala (un error del fichero, p. ej.)."""
        with self._lock:
            l = self._fallos.get(origen)
            if l:
                l.pop()

    def exito(self, origen: str) -> None:
        with self._lock:
            self._fallos.pop(origen, None)


def ahora() -> float:
    return time.time()
