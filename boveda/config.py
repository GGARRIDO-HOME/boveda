"""Configuración de la bóveda, SOLO desde variables de entorno y SOLO rutas.

Ninguna variable lleva un secreto: la identidad va cifrada con frase en un
fichero, la frase la escribe la persona en el navegador, y la pimienta de las
huellas es una ruta.

    BOVEDA_MODO           produccion (por defecto), personal (una persona en su máquina, sin root ni ayudante:
                          docs/PERSONAL.md) o taller (código sin firmar, datos de juguete)
    BOVEDA_MOTOR          instalación VERIFICADA del motor (venv/, fuente/, VERIFICADO), la de
                          empaquetado/instalar.sh. Solo en producción; en taller el motor es este código
    BOVEDA_DATOS          raíz del repo de datos (en la v1, un checkout de las herramientas de antes; en personal, BOVEDA_ESTADO/datos)
    BOVEDA_ESTADO         auditoría, diario, cerrojo, ancla (por defecto ~/.local/share/boveda)
    BOVEDA_IDENTIDAD      identidad age cifrada con frase (scrypt; en personal, BOVEDA_ESTADO/identidad.age)
    BOVEDA_ESCUCHA        dirección de escucha (127.0.0.1)
    BOVEDA_PUERTO         puerto (8470)
    BOVEDA_ACCESO         clave (usuario, contraseña y passkeys; por defecto sin BOVEDA_LOGINS) o tailscale
                          (solo la cabecera de Tailscale; por defecto con BOVEDA_LOGINS, como antes de la 0.4)
    BOVEDA_URL            URL pública de la web (https://…, o http://localhost:puerto). Fija el origen y el RP
                          ID de las passkeys y los enlaces de `boveda acceso enlace`. Sin ella, no hay passkeys
    BOVEDA_FRENTE         0.7.0: qué hay delante de la web. tailscale (por defecto: `tailscale serve`), proxy (un
                          proxy HTTPS propio, con BOVEDA_URL=https://…) o local (http://localhost:puerto). Con
                          proxy y local, BOVEDA_ACCESO tiene que ser clave (boveda/frente.py)
    BOVEDA_ACCESO_DIAS    días sin uso que dura una sesión de acceso (30)
    BOVEDA_LOGINS         logins de Tailscale permitidos, separados por comas. Obligatorio con
                          BOVEDA_ACCESO=tailscale; con clave es opcional y se exige ADEMÁS de la contraseña
    BOVEDA_AGENTES_PROHIBIDOS  guests y nodos que los agentes NO pueden usar como destino (coma).
                          Sin definir: la API de agentes no admite propuestas de programa, asignación
                          ni destino. Definida y vacía: ninguna fija (siguen las de mundo desarrollo).
    BOVEDA_AGENTES_ACIERTOS  propuestas con un valor del vault que meten al testigo en cuarentena (3): no se
                          revoca ni cambia ninguna respuesta; sus propuestas quedan retenidas y el dueño decide.
    BOVEDA_AGENTES_TECHO_DIA  propuestas por testigo y día (UTC, 200), con o sin valor: 429 al llegar.
    BOVEDA_AGENTES_NODOS    etiquetas de Tailscale de los nodos de agente (coma, p. ej. tag:agentes).
                          Sin definir, el canal de agentes NO se abre (por defecto apagado).
    BOVEDA_AGENTES_ESCUCHA  IP de la tailnet y puerto del canal de agentes (p. ej. 100.64.1.2:8472).
                          Solo con BOVEDA_AGENTES_NODOS; solo producción. Ver docs/API-AGENTES.md.
    BOVEDA_AGENTES_LAN      IP:puerto del canal de agentes en la red local, con TLS propio (boveda/canal_lan.py). Sin
                          definir, se abre y se cierra desde la web. En la imagen Docker, 0.0.0.0:8472.
    BOVEDA_AGENTES_LAN_DIRECCION  la dirección:puerto que se da a los agentes si no es la de escucha (contenedor).
    BOVEDA_MARCA_INSTALADA  fichero que dice «instalada» (por defecto /etc/boveda/instalada en producción).
                          Mientras no existe, la web arranca en modo instalación (docs/INSTALADOR-WEB.md §3).
                          Solo producción: en personal no hay ayudante ni asistente /instalar
    BOVEDA_AYUDANTE_SOCKET  socket del ayudante de root (por defecto /run/boveda/ayudante.sock)
    BOVEDA_REPO_ORIGEN    origen de las etiquetas de la página Versiones (por defecto el repo público, https).
                          Solo https en producción; file:// solo en el taller. No se cambia desde la web.
    BOVEDA_DESCARGAS      clon de descargas de la página Versiones (por defecto /var/lib/boveda/descargas/boveda.git).
                          Las ruedas van a su hermano `paquetes/<etiqueta>`.
    BOVEDA_FIRMANTES      firmante fijado de las etiquetas (por defecto /etc/boveda/allowed_signers). Solo lectura.
    BOVEDA_SIN_TAILSCALE  1 = arrancar sin BOVEDA_LOGINS (solo taller y demo)
    BOVEDA_EMPAQUETADO    «docker» en la imagen (Dockerfile): solo cambia cómo se dice que se actualiza. Exige personal
    BOVEDA_COOKIE_SEGURA  1 = cookie Secure (por defecto 1)
    BOVEDA_SESION_MIN     minutos sin uso hasta bloquear (15)
    BOVEDA_PUBLICAR_SOLO  guardar y subir solo cada cambio aplicado (1); 0 = con el botón «Publicar»
    BOVEDA_INTENTOS       fallos de frase por login de Tailscale (o IP) y ventana (5)
    BOVEDA_VENTANA_MIN    ventana del límite de intentos (15)
    BOVEDA_PIMIENTA       pimienta de las huellas (HOMELAB_PIMIENTA, su nombre de antes de la 0.4, sigue valiendo;
                          en personal, BOVEDA_ESTADO/pimienta-huellas)
    BOVEDA_PIMIENTA, BOVEDA_CERROJO, BOVEDA_DIARIO   se pasan a los hijos
"""
import ipaddress
import os
import pathlib
import pwd
import re
from dataclasses import dataclass, field

from .ayudante_protocolo import SOCKET as SOCKET_AYUDANTE


class ErrorConfig(Exception):
    pass


def exigir_dueno_del_estado(estado) -> None:
    """Las órdenes de consola que escriben en el estado las lanza el usuario de la bóveda, el dueño de BOVEDA_ESTADO.
    Como root dejarían ficheros de root que la web no puede leer ni escribir (`firma-nodos.age`, `vault/huellas.json`,
    el kit). Por eso se niegan si el euid no es el dueño, y el mensaje dice cómo lanzarlas (docs/ROTACION.md, §0)."""
    if estado is None:
        return
    try:
        dueno = os.stat(estado).st_uid
    except OSError as e:
        raise ErrorConfig(f"no puedo ver el estado ({e.strerror or type(e).__name__})") from None
    if os.geteuid() == dueno:
        return
    try:
        nombre = pwd.getpwuid(dueno).pw_name
    except KeyError:
        nombre = str(dueno)
    raise ErrorConfig(f"esta orden la lanza el usuario de la bóveda ({nombre}), no tu usuario (uid {os.geteuid()}). "
                      f"Úsala con `runuser -u {nombre} -m -- …` (docs/ROTACION.md)")


ORIGEN_REPO_POR_DEFECTO = "https://github.com/GGARRIDO-HOME/boveda.git"
DESCARGAS_POR_DEFECTO = pathlib.Path("/var/lib/boveda/descargas/boveda.git")
FIRMANTES_POR_DEFECTO = pathlib.Path("/etc/boveda/allowed_signers")


def _existe_marca(ruta: pathlib.Path) -> bool:
    """¿Está la marca de «instalada»? SOLO un ENOENT significa «no está». Cualquier otro error (EACCES, ENOTDIR…)
    se propaga: la web no arranca, en vez de creer que no hay marca y pedir el código otra vez."""
    try:
        os.stat(ruta)
    except FileNotFoundError:
        return False
    return True


MODOS = ("produccion", "personal", "taller")
EMPAQUETADOS = ("", "docker")
ACCESOS = ("clave", "tailscale")


def _bool(nombre: str, defecto: bool) -> bool:
    v = os.environ.get(nombre)
    if v is None or not v.strip():
        return defecto
    return v.strip().lower() in ("1", "si", "sí", "true", "yes", "on")


def _int(nombre: str, defecto: int) -> int:
    v = os.environ.get(nombre)
    try:
        return int(v) if v and v.strip() else defecto
    except ValueError:
        raise ErrorConfig(f"{nombre} tiene que ser un número") from None


def _ruta(nombre: str, defecto=None):
    v = os.environ.get(nombre)
    return pathlib.Path(v) if v and v.strip() else defecto


LOOPBACK = ("127.0.0.1", "::1", "localhost")
# Un guest numérico (1 a 6 cifras) o un nombre de nodo, con el juego de caracteres de siempre.
TOKEN_PROHIBIDO = re.compile(r"^(?:[1-9][0-9]{0,5}|[a-z][a-z0-9-]{0,31})$")


def agentes_prohibidos(crudo):
    """`None` si la variable no está definida; un frozenset (quizá vacío) si lo está.
    Un token que no sea guest numérico ni nombre de nodo es un error de arranque."""
    if crudo is None:
        return None
    # En minúsculas (un nodo «NODO2» es «nodo2») y sin ceros a la izquierda («0111» no es el guest 111).
    tokens = [t.strip().lower() for t in crudo.split(",") if t.strip()]
    for t in tokens:
        if not TOKEN_PROHIBIDO.match(t):
            raise ErrorConfig(f"BOVEDA_AGENTES_PROHIBIDOS: «{t}» no es un guest numérico (sin ceros a la izquierda) "
                              "ni un nombre de nodo (minúsculas, cifras y guion).")
    return frozenset(tokens)


# Un nodo de agente se reconoce por su etiqueta de Tailscale (tag:nombre), nunca por un nombre libre.
TAG_NODO = re.compile(r"^tag:[a-z][a-z0-9-]{0,39}$")
# La IP de este canal tiene que ser de la tailnet (CGNAT de Tailscale o su rango IPv6), nunca de la LAN
# ni de loopback: el canal escucha en la tailnet, y `tailscale whois` es lo que identifica al que llama.
RANGOS_TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


def etiquetas_nodo(crudo: str) -> tuple:
    """BOVEDA_AGENTES_NODOS: etiquetas separadas por coma. Una mal formada es un error de arranque."""
    tags = tuple(t.strip() for t in (crudo or "").split(",") if t.strip())
    for t in tags:
        if not TAG_NODO.match(t):
            raise ErrorConfig(f"BOVEDA_AGENTES_NODOS: «{t}» no es una etiqueta de Tailscale (tag:nombre).")
    return tags


@dataclass
class Config:
    motor: pathlib.Path | None = None
    datos: pathlib.Path | None = None
    modo: str = "produccion"
    estado: pathlib.Path = field(default_factory=lambda: pathlib.Path.home() / ".local/share/boveda")
    identidad: pathlib.Path | None = None
    escucha: str = "127.0.0.1"
    puerto: int = 8470
    logins: tuple = ()
    # «tailscale» por defecto en el dataclass: es lo de antes de la 0.4 y lo que esperan las pruebas viejas.
    # desde_entorno() elige «clave» cuando no hay BOVEDA_LOGINS.
    acceso: str = "tailscale"
    url: str = ""
    # 0.7.0: qué hay delante de la web (boveda/frente.py). Vacío = tailscale, lo de antes.
    frente: str = ""
    acceso_dias: int = 30
    sin_tailscale: bool = False
    cookie_segura: bool = True
    sesion_min: int = 15
    # 0.8.14 (A3): cada cambio aplicado se guarda y se sube solo; «Publicar» solo sale si eso falla.
    publicar_solo: bool = True
    # 0.9.0: cada aviso sale en un hilo aparte (boveda/avisos.py). Las pruebas lo apagan para ver el envío en el acto.
    avisos_en_segundo_plano: bool = True
    # 0.7.5: horas como mucho desde que se desbloqueó, se use o no (0 = sin tope).
    sesion_max_horas: int = 12
    intentos: int = 5
    ventana_min: int = 15
    pimienta: pathlib.Path | None = None
    cerrojo: pathlib.Path | None = None
    diario: pathlib.Path | None = None
    agentes_prohibidos: frozenset | None = None
    agentes_aciertos: int = 3
    agentes_techo_dia: int = 200
    agentes_nodos: tuple = ()
    agentes_escucha: str = ""
    # 0.11.0: el canal de agentes en la red local, fijado por la configuración (un contenedor). Vacío: se abre desde la web.
    agentes_lan: str = ""
    agentes_lan_direccion: str = ""
    # None = sin marca de instalación: la web se comporta como siempre (BOVEDA_LOGINS obligatorio). Solo
    # desde_entorno() pone la ruta por defecto, así que el modo instalación es de producción real.
    marca: pathlib.Path | None = None
    ayudante_socket: str = SOCKET_AYUDANTE
    # La página Versiones (docs/INSTALADOR-WEB.md §6): origen, clon de descargas y firmante. Vienen del entorno.
    origen_repo: str = ORIGEN_REPO_POR_DEFECTO
    descargas: pathlib.Path = DESCARGAS_POR_DEFECTO
    firmantes: pathlib.Path = FIRMANTES_POR_DEFECTO
    # Cómo se instaló, cuando no es lo de siempre: «docker» = la imagen (Dockerfile, docs/DOCKER.md). Solo cambia lo
    # que se le dice a la persona (cómo se actualiza); la imagen corre en modo personal.
    empaquetado: str = ""

    def __post_init__(self):
        self.estado = pathlib.Path(self.estado)
        if self.cerrojo is None:
            self.cerrojo = self.estado / "cerrojo"
        if self.diario is None:
            self.diario = self.estado

    @property
    def auditoria(self) -> pathlib.Path:
        return self.estado / "auditoria.jsonl"

    @property
    def instalacion(self) -> bool:
        """Producción sin la marca de «instalada»: la web solo sirve el asistente /instalar (docs §3)."""
        return self.modo == "produccion" and self.marca is not None and not _existe_marca(self.marca)

    def comprobar_marca(self) -> None:
        """Al arrancar: si la marca no se puede mirar (permisos, una ruta rota), la web NO arranca. Sin esto, un
        EACCES en /etc/boveda se leería como «sin marca» y la web entraría en el asistente."""
        if self.marca is None:
            return
        try:
            _existe_marca(self.marca)
        except OSError as e:
            raise ErrorConfig(f"no se puede mirar la marca de instalada ({self.marca}): {e.strerror or e}. "
                              "No arranco.") from None

    @property
    def ancla(self) -> pathlib.Path:
        return self.estado / "motor-anclado"

    @classmethod
    def desde_entorno(cls) -> "Config":
        logins = tuple(x.strip() for x in os.environ.get("BOVEDA_LOGINS", "").split(",") if x.strip())
        modo = os.environ.get("BOVEDA_MODO", "").strip().lower() or "produccion"
        estado = _ruta("BOVEDA_ESTADO", pathlib.Path.home() / ".local/share/boveda")
        # Personal: todo bajo el estado salvo que se diga otra cosa, para arrancar sin configurar nada. No hay
        # marca de instalada: sin ayudante de root no hay asistente /instalar, y la bóveda se crea en /arranque.
        personal = modo == "personal"
        return cls(
            motor=_ruta("BOVEDA_MOTOR"),
            datos=_ruta("BOVEDA_DATOS", estado / "datos" if personal else None),
            modo=modo,
            estado=estado,
            identidad=_ruta("BOVEDA_IDENTIDAD", estado / "identidad.age" if personal else None),
            escucha=os.environ.get("BOVEDA_ESCUCHA", "127.0.0.1").strip() or "127.0.0.1",
            puerto=_int("BOVEDA_PUERTO", 8470),
            logins=logins,
            # Sin decir nada: «tailscale» si hay BOVEDA_LOGINS (instalaciones de antes) o BOVEDA_SIN_TAILSCALE
            # (taller y demo, sin puerta como siempre); si no, «clave».
            acceso=(os.environ.get("BOVEDA_ACCESO", "").strip().lower()
                    or ("tailscale" if logins or _bool("BOVEDA_SIN_TAILSCALE", False) else "clave")),
            url=os.environ.get("BOVEDA_URL", "").strip().rstrip("/"),
            frente=os.environ.get("BOVEDA_FRENTE", "").strip().lower(),
            acceso_dias=_int("BOVEDA_ACCESO_DIAS", 30),
            sin_tailscale=_bool("BOVEDA_SIN_TAILSCALE", False),
            cookie_segura=_bool("BOVEDA_COOKIE_SEGURA", True),
            sesion_min=_int("BOVEDA_SESION_MIN", 15),
            publicar_solo=_bool("BOVEDA_PUBLICAR_SOLO", True),
            sesion_max_horas=_int("BOVEDA_SESION_MAX_HORAS", 12),
            intentos=_int("BOVEDA_INTENTOS", 5),
            ventana_min=_int("BOVEDA_VENTANA_MIN", 15),
            pimienta=(_ruta("BOVEDA_PIMIENTA") or _ruta("HOMELAB_PIMIENTA")       # el nombre de antes de la 0.4
                      or (estado / "pimienta-huellas" if personal else None)),          # 0.5.5: junto a la identidad
            cerrojo=_ruta("BOVEDA_CERROJO"),
            diario=_ruta("BOVEDA_DIARIO"),
            agentes_prohibidos=agentes_prohibidos(os.environ.get("BOVEDA_AGENTES_PROHIBIDOS")),
            agentes_aciertos=_int("BOVEDA_AGENTES_ACIERTOS", 3),
            agentes_techo_dia=_int("BOVEDA_AGENTES_TECHO_DIA", 200),
            agentes_nodos=etiquetas_nodo(os.environ.get("BOVEDA_AGENTES_NODOS", "")),
            agentes_escucha=os.environ.get("BOVEDA_AGENTES_ESCUCHA", "").strip(),
            agentes_lan=os.environ.get("BOVEDA_AGENTES_LAN", "").strip(),
            agentes_lan_direccion=os.environ.get("BOVEDA_AGENTES_LAN_DIRECCION", "").strip(),
            marca=None if personal else _ruta("BOVEDA_MARCA_INSTALADA", pathlib.Path("/etc/boveda/instalada")),
            ayudante_socket=os.environ.get("BOVEDA_AYUDANTE_SOCKET", "").strip() or SOCKET_AYUDANTE,
            origen_repo=os.environ.get("BOVEDA_REPO_ORIGEN", "").strip() or ORIGEN_REPO_POR_DEFECTO,
            descargas=_ruta("BOVEDA_DESCARGAS", DESCARGAS_POR_DEFECTO),
            firmantes=_ruta("BOVEDA_FIRMANTES", FIRMANTES_POR_DEFECTO),
            empaquetado=os.environ.get("BOVEDA_EMPAQUETADO", "").strip().lower(),
        )

    def escucha_agentes(self) -> tuple:
        """(IP, puerto) del canal de agentes. Solo válido tras `comprobar_agentes`."""
        host, _, puerto = self.agentes_escucha.rpartition(":")
        return host.strip("[]"), int(puerto)

    def comprobar_agentes(self) -> None:
        """Canal de agentes, APAGADO por defecto y que falla cerrado. Con BOVEDA_AGENTES_NODOS se abre un
        segundo listener, solo para la API, en una IP de la tailnet. Sin las dos variables completas, no.
        El de la red local (0.11.0) es otro listener, con TLS propio: boveda/canal_lan.py."""
        self._comprobar_canal_lan()
        if not self.agentes_nodos:
            if self.agentes_escucha:
                raise ErrorConfig("BOVEDA_AGENTES_ESCUCHA sin BOVEDA_AGENTES_NODOS: el canal de agentes va con las dos.")
            return
        if self.instalacion:
            raise ErrorConfig("El canal de agentes se abre con la bóveda instalada (falta la marca).")
        if self.modo != "produccion":
            raise ErrorConfig(f"El canal de agentes es de producción: en modo {self.modo} no se abre.")
        if not self.agentes_escucha:
            raise ErrorConfig("Falta BOVEDA_AGENTES_ESCUCHA (IP de la tailnet y puerto del canal de agentes).")
        host, _, puerto = self.agentes_escucha.rpartition(":")
        try:
            ip = ipaddress.ip_address(host.strip("[]"))
            puerto_n = int(puerto)
        except ValueError:
            raise ErrorConfig(f"BOVEDA_AGENTES_ESCUCHA tiene que ser IP:puerto, no {self.agentes_escucha!r}.") from None
        if not any(ip in r for r in RANGOS_TAILNET):
            raise ErrorConfig(f"BOVEDA_AGENTES_ESCUCHA ({ip}) no es una IP de la tailnet. Ese canal va sin TLS, dentro del "
                              "túnel de Tailscale; para la red local está el otro, que se abre en Miembros › Conectar un agente.")
        if not 1 <= puerto_n <= 65535 or puerto_n == self.puerto:
            raise ErrorConfig("BOVEDA_AGENTES_ESCUCHA: el puerto tiene que estar libre y no ser el de la web.")

    def _comprobar_canal_lan(self) -> None:
        """BOVEDA_AGENTES_LAN (y su dirección para los agentes). Lo que esté mal no arranca, y dice el porqué."""
        from . import redes
        if not self.agentes_lan:
            if self.agentes_lan_direccion:
                raise ErrorConfig("BOVEDA_AGENTES_LAN_DIRECCION sin BOVEDA_AGENTES_LAN: falta decir dónde escucha el canal.")
            return
        if self.modo == "taller":
            raise ErrorConfig("El canal de agentes no se abre en modo taller: sus datos son de juguete y solo sirve en loopback.")
        try:
            ip, _ = redes.validar_escucha(self.agentes_lan, contenedor=self.empaquetado == "docker", web=self.puerto)
            if self.agentes_lan_direccion:
                self.agentes_lan_direccion = redes.validar_direccion(self.agentes_lan_direccion)
        except redes.EntradaInvalida as e:
            raise ErrorConfig(f"BOVEDA_AGENTES_LAN: {e}") from None
        if ip in ("0.0.0.0", "::") and not self.agentes_lan_direccion:
            raise ErrorConfig("Con BOVEDA_AGENTES_LAN en todas las redes del contenedor hace falta BOVEDA_AGENTES_LAN_DIRECCION: "
                              "la IP y el puerto (o el nombre) con los que los agentes llegan desde fuera de él.")

    def comprobar_modo(self) -> None:
        """El taller y la producción no se mezclan. El taller ejecuta código SIN firmar y solo sirve
        con datos de juguete en loopback; producción solo ejecuta una instalación verificada."""
        if self.modo not in MODOS:
            raise ErrorConfig(f"BOVEDA_MODO tiene que ser {' o '.join(MODOS)}, no {self.modo!r}")
        if self.empaquetado not in EMPAQUETADOS:
            raise ErrorConfig(f"BOVEDA_EMPAQUETADO tiene que ser «docker» o nada, no {self.empaquetado!r}")
        if self.empaquetado == "docker" and self.modo != "personal":
            raise ErrorConfig("La imagen Docker corre en modo personal (sin root ni ayudante): BOVEDA_MODO=personal.")
        if self.modo == "taller":
            if self.motor:
                raise ErrorConfig("En modo taller el motor es el código de este checkout: quita BOVEDA_MOTOR "
                                  "(la instalación verificada es solo de producción).")
            if self.acceso == "tailscale" and (not self.sin_tailscale or self.logins):
                raise ErrorConfig("El modo taller es de datos de juguete y loopback: BOVEDA_SIN_TAILSCALE=1 "
                                  "y sin BOVEDA_LOGINS.")
        elif self.modo == "personal":
            # Una persona en su máquina: el motor es el paquete instalado, del mismo usuario que la web. No hay
            # separación de usuarios que verificar (docs/PERSONAL.md, «Qué protege y qué no»).
            if self.motor:
                raise ErrorConfig("En modo personal el motor es el paquete instalado: quita BOVEDA_MOTOR "
                                  "(la instalación verificada de solo lectura es de producción).")
            if self.sin_tailscale:
                raise ErrorConfig("El modo personal guarda datos de verdad: no arranca con BOVEDA_SIN_TAILSCALE.")
            if self.acceso == "tailscale" and not self.logins:
                raise ErrorConfig("Modo personal con BOVEDA_ACCESO=tailscale sin BOVEDA_LOGINS: nadie controla "
                                  "quién entra. Usa BOVEDA_ACCESO=clave o pon tus logins.")
        else:
            if self.sin_tailscale:
                raise ErrorConfig("Producción no arranca con BOVEDA_SIN_TAILSCALE: ese modo es del taller.")
            if not self.motor:
                raise ErrorConfig("Falta BOVEDA_MOTOR: la instalación verificada del motor (empaquetado/instalar.sh). "
                                  "Sin ella, producción no ejecuta nada.")

    def comprobar_acceso(self) -> None:
        """0.4: con «clave» entra quien tiene usuario y contraseña (o passkey); Tailscale es opcional."""
        if self.acceso not in ACCESOS:
            raise ErrorConfig(f"BOVEDA_ACCESO tiene que ser {' o '.join(ACCESOS)}, no {self.acceso!r}")
        if self.url:
            from .passkeys import parte_rp
            if parte_rp(self.url) is None:
                raise ErrorConfig(f"BOVEDA_URL tiene que ser https://nombre (sin ruta ni IP) o http://localhost:puerto, "
                                  f"no {self.url!r}.")
        if not 1 <= self.acceso_dias <= 365:
            raise ErrorConfig("BOVEDA_ACCESO_DIAS va de 1 a 365.")
        # 0.7.0: detrás de un proxy propio (que puede dar a Internet) la cabecera de Tailscale la podría poner
        # cualquiera: ahí, y en local, la puerta solo puede ser usuario y contraseña. No se arranca de otra forma.
        from . import frente as FR
        modo = FR.modo(self.frente)
        fallos = [] if modo == "tailscale" else FR.fallos(modo, url=self.url, acceso=self.acceso)
        if fallos:
            raise ErrorConfig("; ".join(fallos) + ".")

    def comprobar_logins(self) -> None:
        """Sin BOVEDA_LOGINS, cualquier equipo de la tailnet que llegue a `tailscale
        serve` vería nombres, destinos y auditoría e intentaría la frase. Solo el
        taller y la demo (datos de juguete) arrancan sin él, y lo dicen."""
        if self.acceso == "clave":
            return                                    # la puerta es la contraseña; BOVEDA_LOGINS, si está, se suma
        if not self.logins and not self.sin_tailscale and not self.instalacion:
            raise ErrorConfig("Falta BOVEDA_LOGINS (tu login de Tailscale): sin él no hay control de quién entra. "
                              "Solo para el taller o la demo: BOVEDA_SIN_TAILSCALE=1.")

    def comprobar_escucha(self) -> None:
        """Seguridad 4: la web solo escucha en loopback, SIEMPRE. Con BOVEDA_LOGINS,
        porque la cabecera Tailscale-User-Login solo es fiable si nadie más que
        `tailscale serve` habla con la web; sin él, porque entonces no hay ningún
        control de quién llega y la LAN entera vería la pantalla de desbloqueo
        (plan D7: «solo por Tailscale»)."""
        if self.escucha not in LOOPBACK:
            raise ErrorConfig(f"La bóveda solo escucha en 127.0.0.1 o ::1 (se pidió {self.escucha!r}); "
                              "se publica con `tailscale serve`, un proxy HTTPS o un túnel SSH (docs/ACCESO.md). No arranco.")
