#!/usr/bin/env python3
"""Instala en un nodo Proxmox lo que la orden forzada necesita para aceptar configuraciones firmadas, y hace las
operaciones de rotación que solo se hacen desde la consola del nodo.

Se ejecuta como root EN EL NODO, desde una copia de la fuente que el propio nodo ha verificado (el guion
`empaquetado/arranque-proxmox.sh` la obtiene y la verifica con `git verify-tag` antes de llegar aquí; nunca
se ejecuta nada leído del CT):

    python3 -I <fuente>/boveda/conectores/instalar_nodo.py --nodo <nombre> --clave-pub <fichero> \\
        --ip-boveda <IP> --ct <id>[,<id>…] --raices <ruta>[,<ruta>…] [--raices-nodo <ruta>[,…]] \\
        [--firmante-pub <fichero>]

Instalación (todo de root, 0644 salvo el de authorized_keys, 0600):
  - orden_forzada.py en /usr/local/lib/boveda/ (copia del que está al lado de este fichero);
  - los límites duros, /etc/boveda/orden-forzada-limites.json: el nombre del nodo (fijado; no se cambia), los CT
    y las raíces (de los CT y del nodo) se AMPLÍAN (unión), nunca se reducen desde aquí. Las raíces del nodo van
    vacías salvo que se pidan. Una raíz que cae en la lista negra del nodo se niega;
  - el firmante, /etc/boveda/orden-forzada-firmante, solo si se da `--firmante-pub`. Es el ancla: si ya hay otro
    firmante fijado, NO se cambia en la instalación. Sin firmante, el nodo acepta SSH y límites, pero ninguna
    configuración firmada hasta que se añada;
  - una configuración inicial vacía y válida (serie 0), solo si no hay ninguna;
  - la línea de authorized_keys de root con command=, restrict y from=. Cualquier línea de clave con el MISMO
    blob se sustituye (no puede quedar una sin command=). Si authorized_keys es un enlace, solo se sigue si apunta
    a un destino conocido (DESTINOS_AK); se escribe en ese destino, por renombrado.

Rotación (solo desde la consola del nodo; ninguna orden forzada llega aquí):
  - `--anadir-firmante F`: la clave de F se suma al firmante fijado (si ya está, no cambia nada).
  - `--reemplazar-firmante F`: el firmante fijado pasa a ser SOLO la clave de F. Exige que F ya esté en el firmante
    (se añadió con `--anadir-firmante`, con solape): si no, se niega.
  - `--retirar-clave-ssh HUELLA`: quita de authorized_keys de root las líneas de la ORDEN FORZADA DE LA BÓVEDA
    (`command=` exacto) cuya primera clave tiene esa huella (SHA256:…, la de `ssh-keygen -lf`). Una clave ajena, una
    línea sin ese `command=` o un comentario que cite la clave no cuentan. No deja authorized_keys sin claves.
  Estas tres no tocan los límites, la configuración ni su serie, y no escriben nada si no cambia algo. Lo que cambian
  queda en syslog (auth), con huellas y sin contenido.
  - `--nivel OBJ=NIVEL` (0.9.1, una o varias veces, sola): el nivel de la bóveda en cada objetivo (`nodo`, un CT o VM;
    en una máquina, `local`): `lectura` (ver, sin escribir nada), `secretos` (lo de siempre, el valor si no se dice) o
    `root` (el catálogo de root, cada operación firmada por la passkey). Cambia solo eso en los límites; la bóveda no
    puede subírselo (una configuración firmada que pida más se rechaza). Queda en syslog. Una instalación nueva
    conserva los niveles que hubiera.
  - `--passkey DATOS` y `--quitar-passkey ID` (0.9.2, solas): las passkeys cuya firma acepta esta máquina (la parte
    pública; DATOS es la orden que da la web, con su huella para comprobarla). Con alguna registrada, cambiar la clave
    de entrada de la bóveda exige su firma; el catálogo de root (0.9.3), siempre. Si se pierden todas, se registra
    otra desde aquí. Una instalación nueva las conserva.

0.7.1, una máquina cualquiera (docs/DESTINOS.md). Lo lanza el programa de alta que se descarga con la línea de la
página «Destinos» (boveda/destinos_alta.py), nunca a mano:
  - `--maquina NOMBRE --clave-pub F --firmante-pub F --ip-boveda IP --raices R[,R…]`: lo mismo que en un nodo, con
    límites de máquina (`"modo": "maquina"`, sin CT) y una configuración inicial con `maquina` vacía. Además deja este
    instalador junto a la orden forzada, para poder retirar la clave después (`--retirar-clave-ssh`). Como root.
  - `--ssh-usuario U[,U…]` (0.7.3, con `--nodo` o `--maquina`): los usuarios en cuyo authorized_keys la bóveda puede
    poner y quitar SUS claves (las líneas `tipo blob boveda:<secreto>`, operación `autorizar`); el resto del fichero no
    lo toca nunca. Se suman a los que ya hubiera, como las raíces.
  - `--libre --clave-pub F --ip-boveda IP`: el modo libre. Solo la línea de la clave en authorized_keys DEL USUARIO
    QUE LO EJECUTA, con `from=` y `restrict` pero sin `command=`: quien tenga la clave tiene una shell de ese usuario.
    No instala nada más.

Es idempotente: ejecutarlo dos veces deja el mismo estado y no duplica la línea. Solo biblioteca estándar y
el módulo orden_forzada de al lado. `--raiz` cambia el prefijo de todas las rutas: solo para pruebas (sin él
hay que ser root).
"""
import argparse
import base64
import binascii
import hashlib
import ipaddress
import json
import os
import re
import sys
import syslog
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import orden_forzada as of  # noqa: E402  (al lado de este fichero; `python3 -I` no añade el directorio)

CONFIG_REAL = "/etc/boveda/orden-forzada.json"
CMD_REAL = f"python3 -I {of.PROGRAMA_REAL} {CONFIG_REAL}"     # la que reconoce `entrada` del receptor (0.7.3)
TIPOS_CLAVE = ("ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521")
BLOB = re.compile(r"[A-Za-z0-9+/=]{16,}")
CT = re.compile(r"[0-9]{1,9}")
# Destinos a los que authorized_keys de root puede ser un enlace. En Proxmox, /root/.ssh/authorized_keys apunta a
# /etc/pve/priv/authorized_keys. Solo estos, escritos LITERALMENTE: cualquier otro enlace se niega.
DESTINOS_AK = ("/etc/pve/priv/authorized_keys",)
# La IP de `from=` va entre comillas en authorized_keys: solo caracteres de una IP. Sin `%` (identificador de zona),
# sin comillas, sin espacios ni saltos de línea.
IP_FORMA = re.compile(r"[0-9A-Fa-f:.]{2,45}")
# La línea de authorized_keys, completa, con una expresión cerrada: el comando exacto, `restrict`, `from="IP"` (IPv4 o
# IPv6 sin zona), el tipo de clave, el blob y el comentario `boveda`. Nada más pasa.
LINEA_AK = re.compile(
    r'command="' + re.escape(CMD_REAL) + r'",restrict,from="(?:[0-9]{1,3}(?:\.[0-9]{1,3}){3}|[0-9A-Fa-f:]{2,39})" '
    + "(?:" + "|".join(re.escape(t) for t in TIPOS_CLAVE) + r") [A-Za-z0-9+/=]{16,} boveda\n")
# Una clave dentro de una línea de authorized_keys (con o sin opciones delante). El blob va seguido de espacio o fin.
CLAVE_EN_LINEA = re.compile(r'(?:^|[\s"])(' + "|".join(re.escape(t) for t in TIPOS_CLAVE) + r') ([A-Za-z0-9+/=]{16,})(?=\s|$)')
# 0.7.1, modo libre: la clave sin `command=` (una shell del usuario), con `from=` y `restrict`, y su comentario propio.
COMENTARIO_LIBRE = "boveda-libre"
LINEA_AK_LIBRE = re.compile(
    r'restrict,from="(?:[0-9]{1,3}(?:\.[0-9]{1,3}){3}|[0-9A-Fa-f:]{2,39})" '
    + "(?:" + "|".join(re.escape(t) for t in TIPOS_CLAVE) + r") [A-Za-z0-9+/=]{16,} " + COMENTARIO_LIBRE + "\n")
# La huella de `ssh-keygen -lf`: SHA256 en base64 sin relleno.
HUELLA_SHA256 = re.compile(r"SHA256:[A-Za-z0-9+/]{43}")


class ErrorInstalacion(Exception):
    pass


def _quien() -> str:
    """Quién lo ejecuta, para el rastro: el usuario que llamó a sudo, o el real."""
    return os.environ.get("SUDO_USER") or str(os.getuid())


def _registrar_syslog(mensaje: str) -> None:
    """Rastro de los cambios de firmante y de clave, en auth. Solo huellas y nombres: nunca el contenido de una clave."""
    syslog.openlog("instalar_nodo", 0, syslog.LOG_AUTH)
    syslog.syslog(syslog.LOG_NOTICE, mensaje)


def _ip_valida(ip) -> str:
    """Una IPv4, o una IPv6 sin identificador de zona, en su forma canónica. Cualquier otra cosa se niega antes de
    escribir nada: la IP acaba entre comillas en authorized_keys de root."""
    if not isinstance(ip, str) or not IP_FORMA.fullmatch(ip):
        raise ErrorInstalacion(f"--ip-boveda no es una IP: {ip!r}")
    try:
        valida = ipaddress.ip_address(ip)
    except ValueError:
        raise ErrorInstalacion(f"--ip-boveda no es una IP: {ip!r}")
    if str(valida) != ip:
        raise ErrorInstalacion(f"--ip-boveda no está en su forma canónica: {ip!r}")
    return ip


def _huella(blob: str):
    """La huella SHA256 de una clave pública (la de `ssh-keygen -lf`), o None si el blob no es base64."""
    import binascii
    try:
        digest = hashlib.sha256(base64.b64decode(blob, validate=True)).digest()
    except (binascii.Error, ValueError):
        return None
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _clave_publica(ruta: str, que: str):
    """Una línea «TIPO BLOB [comentario]» de una clave pública -> (tipo, blob). Nada más de una línea."""
    try:
        with open(ruta, "r", encoding="ascii") as f:
            lineas = [l for l in f.read(4096).splitlines() if l.strip()]
    except (OSError, UnicodeDecodeError):
        raise ErrorInstalacion(f"no puedo leer {que} ({ruta})")
    if len(lineas) != 1:
        raise ErrorInstalacion(f"{que}: tiene que tener exactamente una línea")
    partes = lineas[0].split()
    if len(partes) < 2 or partes[0] not in TIPOS_CLAVE or not BLOB.fullmatch(partes[1]):
        raise ErrorInstalacion(f"{que}: no es una clave pública SSH de un tipo admitido")
    return partes[0], partes[1]


def _lista(texto: str, que: str, validar, vacia_ok: bool = False) -> list:
    partes = [p.strip() for p in texto.split(",") if p.strip()]
    if not partes and not vacia_ok:
        raise ErrorInstalacion(f"{que}: hace falta al menos uno")
    for p in partes:
        if not validar(p):
            raise ErrorInstalacion(f"{que}: valor no válido ({p!r})")
    return partes


def _leer_json(ruta: str, que: str):
    try:
        with open(ruta, "rb") as f:
            return json.loads(f.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        raise ErrorInstalacion(f"{que} existe y no se puede leer como JSON: no la toco")


def _error_escritura(ruta: str, e: OSError, sin_deshacer: list) -> ErrorInstalacion:
    """El mensaje de un fallo al escribir: claro, sin traza. Si el destino está en /etc/pve (pmxcfs), dice lo que
    suele pasar: sin quórum el clúster no admite escrituras, y el fallo se para aquí (fallo cerrado)."""
    motivo = e.strerror or type(e).__name__
    pista = ""
    if "/etc/pve/" in ruta:
        pista = (" /etc/pve es el sistema de ficheros del clúster (pmxcfs): sin quórum no admite escrituras"
                 " (comprueba `pvecm status`).")
    deshecho = ("" if not sin_deshacer else
                " No se pudo deshacer del todo, revísalo a mano: " + ", ".join(sin_deshacer) + ".")
    return ErrorInstalacion(f"no se pudo escribir {ruta} ({motivo}).{pista} Lo que este programa había escrito "
                            f"antes se deshace.{deshecho}")


class _Cambios:
    """Las escrituras de una ejecución. Si una falla, se deshacen las anteriores de ESTA ejecución: o queda todo como
    estaba, o queda todo escrito. Así un fallo al escribir authorized_keys (pmxcfs, sin quórum) no deja los límites o
    el firmante a medias (N7)."""

    def __init__(self):
        self.hechos = []        # (ruta, contenido previo o None, modo previo)

    def _previo(self, ruta: str):
        if os.path.islink(ruta):
            raise ErrorInstalacion(f"{ruta} es un enlace simbólico: no se escribe a través de él")
        if not os.path.isfile(ruta):
            return None, None
        try:
            with open(ruta, "rb") as f:
                contenido = f.read()
            return contenido, os.stat(ruta).st_mode & 0o777
        except OSError as e:
            raise ErrorInstalacion(f"no puedo leer {ruta} ({e.strerror or type(e).__name__})")

    def escribir(self, ruta: str, datos: bytes, modo: int, dir_modo: int = 0o755) -> bool:
        """Escribe de forma atómica solo si el contenido cambia. -> True si escribió."""
        previo, modo_previo = self._previo(ruta)
        if previo == datos:
            return False
        self.hechos.append((ruta, previo, modo_previo))
        try:
            os.makedirs(os.path.dirname(ruta), mode=dir_modo, exist_ok=True)
            of._escribir_atomico(ruta, datos, modo)
        except OSError as e:
            sin_deshacer = self.deshacer()
            raise _error_escritura(ruta, e, sin_deshacer)
        return True

    def deshacer(self) -> list:
        """Vuelve atrás lo escrito en esta ejecución, en orden inverso. -> las rutas que no se pudieron restaurar."""
        pendientes = []
        for ruta, previo, modo_previo in reversed(self.hechos):
            try:
                if previo is None:
                    if os.path.lexists(ruta):
                        os.unlink(ruta)
                else:
                    of._escribir_atomico(ruta, previo, modo_previo)
            except OSError:
                pendientes.append(ruta)
        self.hechos = []
        return pendientes


def _ruta_ak_real(raiz: str, ruta: str) -> str:
    """El fichero que hay que escribir para authorized_keys de root. Un enlace solo se sigue si apunta, literalmente,
    a un destino conocido (DESTINOS_AK); ese destino se resuelve dentro de `raiz` y es donde se escribe (el enlace
    queda como está). Cualquier otro enlace se niega: no se sigue a ciegas."""
    if not os.path.islink(ruta):
        return ruta
    destino = os.readlink(ruta)
    if destino not in DESTINOS_AK:
        raise ErrorInstalacion(f"{ruta} es un enlace a {destino!r}, que no es un destino conocido: no se sigue")
    real = os.path.join(raiz, destino.lstrip("/"))
    if os.path.islink(real):
        raise ErrorInstalacion(f"el destino {destino} es a su vez un enlace: no se escribe a través de él")
    return real


def _leer_ak(ruta: str) -> list:
    """Las líneas de authorized_keys (con sus saltos), [] si no existe. Un fallo de lectura para aquí, con mensaje."""
    if not os.path.exists(ruta):
        return []
    try:
        with open(ruta, "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
            return f.read().splitlines(keepends=True)
    except OSError as e:
        raise ErrorInstalacion(f"no puedo leer {ruta} ({e.strerror or type(e).__name__}): no la toco")


def _cambios_authorized_keys(ruta: str, ip: str, tipo: str, blob: str, libre: bool = False):
    """-> contenido nuevo o None si no cambia. Cualquier línea de CLAVE (no comentario) que use este blob se
    sustituye por la línea restringida, esté como esté: sshd usa la primera coincidencia, y una línea previa sin
    `command=` daría la shell que esta orden quiere quitar. Las demás líneas, tal cual y en su sitio.
    0.7.1, `libre`: la línea del modo libre (sin `command=`), con la misma regla de sustitución."""
    if libre:
        nueva = f'restrict,from="{ip}" {tipo} {blob} {COMENTARIO_LIBRE}\n'
    else:
        nueva = f'command="{CMD_REAL}",restrict,from="{ip}" {tipo} {blob} boveda\n'
    if not (LINEA_AK_LIBRE if libre else LINEA_AK).fullmatch(nueva):
        # Segunda barrera, aunque `_ip_valida` ya haya mirado la IP: la línea entera tiene que tener esta forma exacta.
        raise ErrorInstalacion("la línea de authorized_keys no tiene la forma esperada: no se escribe")
    lineas = _leer_ak(ruta)
    usa = re.compile(r"(^|\s)" + re.escape(blob) + r"(\s|$)")
    salida, hecho = [], False
    for linea in lineas:
        if not linea.lstrip().startswith("#") and usa.search(linea):
            if not hecho:
                salida.append(nueva)     # sustituye la primera; las repetidas se quitan
                hecho = True
            continue
        salida.append(linea)
    if not hecho:
        if salida and not salida[-1].endswith("\n"):
            salida[-1] += "\n"
        salida.append(nueva)
    if salida == lineas:
        return None
    return "".join(salida).encode("utf-8", "surrogateescape")


def _lineas_firmante(ruta: str) -> list:
    """Las líneas del firmante fijado, [] si no existe. Cada una tiene que ser «boveda-nodos TIPO BLOB»: si hay otra
    cosa, no se toca."""
    if os.path.islink(ruta):
        raise ErrorInstalacion(f"{ruta} es un enlace simbólico: no se toca")
    if not os.path.exists(ruta):
        return []
    try:
        with open(ruta, "r", encoding="ascii") as f:
            texto = f.read(64 << 10)
    except (OSError, UnicodeDecodeError):
        raise ErrorInstalacion(f"no puedo leer el firmante fijado ({ruta}): no lo toco")
    lineas = [entrada.strip() for entrada in texto.splitlines() if entrada.strip()]
    for entrada in lineas:
        partes = entrada.split()
        if len(partes) != 3 or partes[0] != of.PRINCIPAL_FIRMA or partes[1] not in TIPOS_CLAVE \
                or not BLOB.fullmatch(partes[2]):
            raise ErrorInstalacion("el firmante fijado tiene una línea que no reconozco: no lo toco")
    return lineas


def _linea_de_la_boveda(linea: str) -> bool:
    """Una línea de authorized_keys con la orden forzada de la bóveda: su `command=` es exactamente el de CMD_REAL."""
    return linea.lstrip().startswith('command="' + CMD_REAL + '"')


def _primera_clave(linea: str):
    """(tipo, blob) de la PRIMERA clave de la línea, detrás de sus opciones (lo que sshd usa). None si no hay."""
    m = CLAVE_EN_LINEA.search(linea.lstrip())   # la orden tiene `command=` exacto: no hay clave dentro de ella
    return (m.group(1), m.group(2)) if m else None


def _es_clave(linea: str) -> bool:
    return bool(linea.strip()) and not linea.lstrip().startswith("#")


def _huella_de_linea_firmante(linea: str) -> str:
    return _huella(linea.split()[2]) or "?"


def _huella_o_interrogante(blob: str) -> str:
    return _huella(blob) or "?"


def cambiar_firmante(raiz: str, clave_pub: str, modo: str, *, registrar=None) -> list:
    """`modo` es «reemplazar» (el firmante pasa a ser SOLO esta clave) o «anadir» (se suma a las que hay; si ya está,
    no cambia nada). No toca los límites, la configuración ni su serie, ni authorized_keys, ni la orden forzada.
    -> lo que cambió: [] si no había nada que cambiar."""
    tipo, blob = _clave_publica(clave_pub, f"--{modo}-firmante")
    nueva = f"{of.PRINCIPAL_FIRMA} {tipo} {blob}"
    ruta = os.path.join(raiz, "etc/boveda", of.FIRMANTE_NOMBRE)
    actuales = _lineas_firmante(ruta)
    if modo == "reemplazar":
        if nueva not in actuales:
            raise ErrorInstalacion("--reemplazar-firmante: la clave nueva no está en el firmante fijado. Añádela antes "
                                   "con --anadir-firmante (el solape de ROTACION §2.2, paso 4)")
        quedan = [nueva]
    else:
        quedan = actuales if nueva in actuales else actuales + [nueva]
    if quedan == actuales:
        return []
    quitadas = [l for l in actuales if l not in quedan]
    cambios = _Cambios()
    cambios.escribir(ruta, ("\n".join(quedan) + "\n").encode("ascii"), 0o644)
    if registrar is not None:
        resumen = f"firmante de configuraciones ({modo}) por {_quien()}: añadido {_huella_o_interrogante(blob)}"
        if quitadas:
            resumen += "; quitado " + ", ".join(_huella_de_linea_firmante(l) for l in quitadas)
        registrar(resumen)
    return ["firmante"]


def _claves_de_linea(linea: str) -> list:
    return [(m.group(1), m.group(2)) for m in CLAVE_EN_LINEA.finditer(linea)]


def _es_maquina(raiz: str) -> bool:
    """¿Tiene esta máquina los límites de un destino (modo `maquina`, 0.7.1)?"""
    try:
        with open(os.path.join(raiz, "etc/boveda", of.LIMITES_NOMBRE), "rb") as f:
            return of.es_maquina(json.loads(f.read().decode("utf-8")))
    except (OSError, UnicodeDecodeError, ValueError):
        return False


def retirar_clave_ssh(raiz: str, huella: str, *, registrar=None) -> int:
    """Quita de authorized_keys de root SOLO las líneas de la orden forzada de la bóveda (`command=` exacto) cuya
    PRIMERA clave tiene esa huella. Una clave ajena, una línea sin ese `command=` y un comentario que cite la clave no
    cuentan. No deja authorized_keys sin ninguna clave: si quitar las líneas lo dejaría así, se niega sin escribir.
    -> número de líneas quitadas (siempre ≥ 1)."""
    if not isinstance(huella, str) or not HUELLA_SHA256.fullmatch(huella):
        raise ErrorInstalacion("--retirar-clave-ssh: hace falta la huella SHA256:… (la de ssh-keygen -lf)")
    ruta = _ruta_ak_real(raiz, os.path.join(raiz, "root/.ssh/authorized_keys"))
    lineas = _leer_ak(ruta)
    nuevas, quitadas = [], []
    for ln in lineas:
        clave = _primera_clave(ln) if _linea_de_la_boveda(ln) else None
        if clave is not None and _huella(clave[1]) == huella:
            quitadas.append(ln)
        else:
            nuevas.append(ln)
    if not quitadas:
        raise ErrorInstalacion(f"ninguna línea de la orden forzada de la bóveda tiene la huella {huella}: no se toca nada")
    if not any(_es_clave(ln) for ln in nuevas) and not _es_maquina(raiz):
        # En un nodo de Proxmox, no. En una máquina de «Destinos» (0.7.1) la de la bóveda puede ser la única clave de
        # root (se entraba con contraseña o por consola): quitarla no deja a nadie fuera.
        raise ErrorInstalacion("quitar esa línea dejaría authorized_keys sin ninguna clave: no se escribe")
    cambios = _Cambios()
    cambios.escribir(ruta, "".join(nuevas).encode("utf-8", "surrogateescape"), 0o600, dir_modo=0o700)
    if registrar is not None:
        registrar(f"clave SSH retirada de authorized_keys de root por {_quien()}: {huella} "
                  f"({len(quitadas)} línea(s))")
    return len(quitadas)


NIVEL_ARG = re.compile(r"(nodo|local|[1-9][0-9]{0,8})=(lectura|secretos|root)")


def cambiar_niveles(raiz: str, pares: list, *, registrar=None) -> list:
    """0.9.1: `--nivel OBJ=NIVEL` (una o varias veces), solo desde la consola: el nivel de cada objetivo en los límites
    (lectura, secretos o root). `secretos` es lo de siempre y no se escribe. Sube o baja: aquí manda la persona. No
    toca nada más. -> [«OBJ: antes -> ahora»] de lo que cambió."""
    ruta_lim = os.path.join(raiz, "etc/boveda", of.LIMITES_NOMBRE)
    if not os.path.exists(ruta_lim):
        raise ErrorInstalacion("aún no hay límites aquí: instala antes el receptor (la orden de «Nodos» o «Destinos»)")
    lim = _leer_json(ruta_lim, "los límites")
    try:
        of.validar_limites(lim)
    except of.ConfiguracionNoValida as e:
        raise ErrorInstalacion(f"los límites instalados no son válidos: {e}")
    maquina = of.es_maquina(lim)
    niveles = dict(lim.get("niveles") or {})
    cambios = []
    for p in pares:
        m = NIVEL_ARG.fullmatch(p or "")
        if not m:
            raise ErrorInstalacion(f"--nivel: {p!r} no es OBJ=NIVEL (OBJ: nodo, local o un CT; NIVEL: lectura, "
                                   "secretos o root)")
        obj, nivel = m.groups()
        if maquina and obj not in ("local", "nodo") or not maquina and obj == "local":
            raise ErrorInstalacion(f"--nivel: {obj} no es un objetivo de esta máquina "
                                   + ("(local o nodo)" if maquina else "(nodo o un CT o VM)"))
        antes = niveles.get(obj, of.NIVEL_DEFECTO)
        if nivel == of.NIVEL_DEFECTO:
            niveles.pop(obj, None)
        else:
            niveles[obj] = nivel
        if antes != nivel:
            cambios.append(f"{obj}: {antes} -> {nivel}")
    if not cambios:
        return []
    nuevo = {k: v for k, v in lim.items() if k != "niveles"}
    if niveles:
        nuevo["niveles"] = niveles
    try:
        of.validar_limites(nuevo)
    except of.ConfiguracionNoValida as e:
        raise ErrorInstalacion(str(e))
    _Cambios().escribir(ruta_lim, (json.dumps(nuevo, indent=2, sort_keys=True) + "\n").encode(), 0o644)
    if registrar is not None:
        registrar(f"niveles de la bóveda cambiados por {_quien()}: {'; '.join(cambios)}")
    return cambios


def cambiar_passkeys(raiz: str, anadir: list, quitar: list, *, registrar=None) -> list:
    """0.9.2: `--passkey DATOS` (la orden que da la web en Configuración › Firma) y `--quitar-passkey ID`, solo desde la
    consola: las passkeys cuya firma acepta esta máquina para lo que la necesita (orden_forzada.necesita_firma). DATOS
    es el JSON de su parte pública en base64url. -> [«añadida NOMBRE HUELLA» | «quitada NOMBRE»]."""
    ruta_lim = os.path.join(raiz, "etc/boveda", of.LIMITES_NOMBRE)
    if not os.path.exists(ruta_lim):
        raise ErrorInstalacion("aún no hay límites aquí: instala antes el receptor (la orden de «Nodos» o «Destinos»)")
    lim = _leer_json(ruta_lim, "los límites")
    try:
        of.validar_limites(lim)
    except of.ConfiguracionNoValida as e:
        raise ErrorInstalacion(f"los límites instalados no son válidos: {e}")
    pks = list(lim.get("passkeys") or [])
    cambios = []
    for q in quitar:
        if not any(pk["id"] == q for pk in pks):
            raise ErrorInstalacion(f"--quitar-passkey: esta máquina no tiene la passkey {q[:16]}…")
        cambios += [f"quitada «{pk['nombre']}»" for pk in pks if pk["id"] == q]
        pks = [pk for pk in pks if pk["id"] != q]
    for dato in anadir:
        try:
            pk = json.loads(of._de_b64u(dato).decode("utf-8"))
            of.validar_passkeys([pk])
        except (ValueError, UnicodeDecodeError, of.ConfiguracionNoValida, binascii.Error):
            raise ErrorInstalacion("--passkey: eso no es la orden que da la web (cópiala entera)")
        if any(x["id"] == pk["id"] for x in pks):
            continue
        pks.append(pk)
        cambios.append(f"añadida «{pk['nombre']}» {of.huella_passkey(pk)}")
    if not cambios:
        return []
    nuevo = {k: v for k, v in lim.items() if k != "passkeys"}
    if pks:
        nuevo["passkeys"] = pks
    try:
        of.validar_limites(nuevo)
    except of.ConfiguracionNoValida as e:
        raise ErrorInstalacion(str(e))
    _Cambios().escribir(ruta_lim, (json.dumps(nuevo, indent=2, sort_keys=True) + "\n").encode(), 0o644)
    if registrar is not None:
        registrar(f"passkeys de la bóveda cambiadas por {_quien()}: {'; '.join(cambios)}")
    return cambios


def _ssh_usuarios(previos: dict, nuevos) -> dict:
    """0.7.3: los usuarios cuyo authorized_keys puede tocar la bóveda (solo sus líneas `boveda:*`). Como las raíces,
    solo se amplían desde aquí; sin ninguno, la clave no aparece en los límites."""
    u = sorted(set(previos.get("ssh_usuarios", [])) | set(nuevos))
    return {"ssh_usuarios": u} if u else {}


def _kubernetes(previos: dict, nuevo) -> dict:
    """0.15.0: los espacios de nombres se suman a los que ya había, como las raíces. Para quitar uno se edita el fichero."""
    antes = previos.get("kubernetes")
    if not nuevo:
        return {"kubernetes": antes} if antes else {}
    if antes and "todos" not in (antes["espacios"], nuevo["espacios"]):
        nuevo = {**nuevo, "espacios": sorted({*antes["espacios"], *nuevo["espacios"]})}
    elif antes:
        nuevo = {**nuevo, "espacios": "todos"}
    return {"kubernetes": nuevo}


def _pedido_kubernetes(a) -> dict | None:
    """--kubernetes y --kubeconfig, comprobados en esta máquina: que haya kubectl y que el clúster conteste."""
    if not a.kubernetes:
        if a.kubeconfig:
            raise ErrorInstalacion("--kubeconfig va con --kubernetes")
        return None
    espacios = "todos" if a.kubernetes == "todos" else _lista(
        a.kubernetes, "--kubernetes", lambda e: bool(of.ESPACIO_KUBERNETES.fullmatch(e)) and not of.espacio_vetado(e))
    kc = a.kubeconfig or next((r for r in of.KUBECONFIGS if os.path.isfile(r)), None)
    if kc is None or not of.ruta_ok(kc) or not os.path.isfile(kc):
        raise ErrorInstalacion("no encuentro el kubeconfig de esta máquina: dilo con --kubeconfig RUTA")
    pedido = {"espacios": espacios if espacios == "todos" else sorted(set(espacios)), "kubeconfig": kc}
    try:
        with tempfile.TemporaryDirectory(prefix="boveda-kubectl-") as d:
            of.Kubectl({}, {"kubernetes": pedido}, os.path.join(d, "x")).correr("get", "--raw", "/version", tiempo=40)
    except of.Parada as e:
        raise ErrorInstalacion(f"Kubernetes: {e}")
    return pedido


def instalar(raiz: str, clave_pub: str, ip: str, cts, raices: list, *, nodo: str,
             firmante_pub: str = None, raices_nodo: list = (), registrar=None, excluidos: list = (),
             ssh_usuarios: list = ()) -> list:
    """Hace la instalación. -> lista de lo que cambió (vacía si ya estaba todo)."""
    def en(*partes):
        return os.path.join(raiz, *partes)

    _ip_valida(ip)
    if not of.NODO.fullmatch(nodo):
        raise ErrorInstalacion(f"--nodo: nombre no válido ({nodo!r})")
    tipo_clave, blob_clave = _clave_publica(clave_pub, "--clave-pub")
    firmante_nuevo = None
    if firmante_pub is not None:
        tipo_firma, blob_firma = _clave_publica(firmante_pub, "--firmante-pub")
        firmante_nuevo = f"{of.PRINCIPAL_FIRMA} {tipo_firma} {blob_firma}\n".encode("ascii")
    cambios = []

    # 1. Todo se valida antes de escribir nada.
    ruta_lim, ruta_firmante = en("etc/boveda", of.LIMITES_NOMBRE), en("etc/boveda", of.FIRMANTE_NOMBRE)
    ruta_cfg = en(CONFIG_REAL.lstrip("/"))
    lim_actual = _leer_json(ruta_lim, "los límites") if os.path.exists(ruta_lim) else None
    if lim_actual is not None and not isinstance(lim_actual, dict):
        raise ErrorInstalacion("los límites instalados no son válidos: no los toco")
    if lim_actual is not None and lim_actual.get("nodo", nodo) != nodo:
        raise ErrorInstalacion(f"este nodo ya tiene otro nombre fijado ({lim_actual.get('nodo')!r}): "
                               "no se cambia desde aquí")
    previos = lim_actual or {}
    # 0.5 (D1): «todos» = cualquier CT o VM de este nodo menos los excluidos (la propia bóveda). Los límites solo se
    # amplían desde aquí: una lista pasa a «todos», «todos» no vuelve a lista. Los excluidos se suman.
    if cts == "todos" or previos.get("cts") == "todos":
        cts_lim = "todos"
    else:
        cts_lim = sorted(set(previos.get("cts", [])) | set(cts), key=int)
    excl = sorted(set(previos.get("excluidos", [])) | set(excluidos), key=int)
    try:
        limites = of.validar_limites({
            "version": 1,
            "nodo": nodo,
            "cts": cts_lim,
            **({"excluidos": excl} if excl else {}),
            "raices": sorted(set(previos.get("raices", [])) | set(raices)),
            "raices_nodo": sorted(set(previos.get("raices_nodo", [])) | set(raices_nodo)),
            **_ssh_usuarios(previos, ssh_usuarios),
            **({"niveles": previos["niveles"]} if previos.get("niveles") else {}),     # 0.9.1: se conservan
            **({"passkeys": previos["passkeys"]} if previos.get("passkeys") else {}),  # 0.9.2: también
        })
    except of.ConfiguracionNoValida as e:
        raise ErrorInstalacion(str(e))
    if firmante_nuevo is not None and os.path.exists(ruta_firmante):
        with open(ruta_firmante, "rb") as f:
            if f.read() != firmante_nuevo:
                raise ErrorInstalacion("ya hay otro firmante fijado en este nodo: no se cambia desde aquí")
    cfg_inicial = None
    if os.path.exists(ruta_cfg):
        cfg_actual = _leer_json(ruta_cfg, "la configuración instalada")
        try:
            of.validar_configuracion(cfg_actual)
            of.comprobar_limites(cfg_actual, limites)
        except of.ConfiguracionNoValida as e:
            raise ErrorInstalacion(f"la configuración instalada no cabe en los límites nuevos: {e}")
    else:
        cfg_inicial = {"version": 1, "serie": 0, "nodo": nodo, "cts": {}, "nodo_ficheros": {}}
    ruta_ak = _ruta_ak_real(raiz, en("root/.ssh/authorized_keys"))
    nueva_ak = _cambios_authorized_keys(ruta_ak, ip, tipo_clave, blob_clave)

    # 2. Escritura, con deshacer: si una falla (N7: pmxcfs sin quórum), no queda nada a medias. Cada paso es idempotente.
    tx = _Cambios()
    # 0.7.4: el instalador también se queda en el nodo: «Darle acceso directo» lo lleva desde aquí a un CT.
    for nombre_f, origen in (("orden_forzada.py", of.__file__), ("instalar_nodo.py", os.path.abspath(__file__))):
        with open(origen, "rb") as f:
            if tx.escribir(en("usr/local/lib/boveda", nombre_f), f.read(), 0o644):
                cambios.append(nombre_f)
    if firmante_nuevo is not None and tx.escribir(ruta_firmante, firmante_nuevo, 0o644):
        cambios.append("firmante")
        if registrar is not None:
            registrar(f"firmante de configuraciones fijado en la instalación por {_quien()}: "
                      f"{_huella_o_interrogante(blob_firma)}")
    if tx.escribir(ruta_lim, (json.dumps(limites, indent=2, sort_keys=True) + "\n").encode(), 0o644):
        cambios.append("límites")
    if cfg_inicial is not None and tx.escribir(
            ruta_cfg, (json.dumps(cfg_inicial, indent=2, sort_keys=True) + "\n").encode(), 0o644):
        cambios.append("configuración inicial (serie 0)")
    if nueva_ak is not None:
        tx.escribir(ruta_ak, nueva_ak, 0o600, dir_modo=0o700)
        cambios.append("authorized_keys")
    return cambios


def instalar_maquina(raiz: str, clave_pub: str, ip: str, raices: list, *, nombre: str, firmante_pub: str,
                     registrar=None, ssh_usuarios: list = (), kubernetes: dict | None = None) -> list:
    """0.7.1: el receptor en una máquina sin Proxmox. Como `instalar`, con límites de máquina (sus raíces se AMPLÍAN,
    el nombre queda fijado), una configuración inicial con `maquina` vacía y este instalador al lado de la orden
    forzada (para `--retirar-clave-ssh`). Se niega en un nodo de Proxmox ya preparado: ahí se usa «Nodos».
    -> lo que cambió."""
    def en(*partes):
        return os.path.join(raiz, *partes)

    _ip_valida(ip)
    if not of.NODO.fullmatch(nombre or ""):
        raise ErrorInstalacion(f"--maquina: nombre no válido ({nombre!r}): minúsculas, cifras y guion")
    tipo_clave, blob_clave = _clave_publica(clave_pub, "--clave-pub")
    tipo_firma, blob_firma = _clave_publica(firmante_pub, "--firmante-pub")
    firmante_nuevo = f"{of.PRINCIPAL_FIRMA} {tipo_firma} {blob_firma}\n".encode("ascii")
    ruta_lim, ruta_firmante = en("etc/boveda", of.LIMITES_NOMBRE), en("etc/boveda", of.FIRMANTE_NOMBRE)
    ruta_cfg = en(CONFIG_REAL.lstrip("/"))
    lim_actual = _leer_json(ruta_lim, "los límites") if os.path.exists(ruta_lim) else None
    if lim_actual is not None and not of.es_maquina(lim_actual):
        raise ErrorInstalacion("esta máquina ya es un nodo de Proxmox preparado para la bóveda: conéctala en «Nodos», "
                               "no en «Destinos»")
    if lim_actual is not None and lim_actual.get("nodo") != nombre:
        raise ErrorInstalacion(f"esta máquina ya tiene otro nombre fijado ({lim_actual.get('nodo')!r}): "
                               "no se cambia desde aquí")
    try:
        limites = of.validar_limites({"version": 1, "modo": of.MODO_MAQUINA, "nodo": nombre,
                                      "raices": sorted(set((lim_actual or {}).get("raices", [])) | set(raices)),
                                      **_ssh_usuarios(lim_actual or {}, ssh_usuarios),
                                      **_kubernetes(lim_actual or {}, kubernetes),
                                      **({"niveles": lim_actual["niveles"]} if (lim_actual or {}).get("niveles")
                                         else {}),
                                      **({"passkeys": lim_actual["passkeys"]} if (lim_actual or {}).get("passkeys")
                                         else {})})
    except of.ConfiguracionNoValida as e:
        raise ErrorInstalacion(str(e))
    if os.path.exists(ruta_firmante):
        with open(ruta_firmante, "rb") as f:
            if f.read() != firmante_nuevo:
                raise ErrorInstalacion("ya hay otro firmante fijado en esta máquina: no se cambia desde aquí")
    cfg_inicial = None
    if os.path.exists(ruta_cfg):
        cfg_actual = _leer_json(ruta_cfg, "la configuración instalada")
        try:
            of.validar_configuracion(cfg_actual)
            of.comprobar_limites(cfg_actual, limites)
        except of.ConfiguracionNoValida as e:
            raise ErrorInstalacion(f"la configuración instalada no cabe en los límites nuevos: {e}")
    else:
        cfg_inicial = {"version": 1, "serie": 0, "nodo": nombre, "maquina": {}}
    ruta_ak = _ruta_ak_real(raiz, en("root/.ssh/authorized_keys"))
    nueva_ak = _cambios_authorized_keys(ruta_ak, ip, tipo_clave, blob_clave)

    cambios = []
    tx = _Cambios()
    for nombre_f, origen in (("orden_forzada.py", of.__file__), ("instalar_nodo.py", os.path.abspath(__file__))):
        with open(origen, "rb") as f:
            if tx.escribir(en("usr/local/lib/boveda", nombre_f), f.read(), 0o644):
                cambios.append(nombre_f)
    if tx.escribir(ruta_firmante, firmante_nuevo, 0o644):
        cambios.append("firmante")
        if registrar is not None:
            registrar(f"firmante de configuraciones fijado en la instalación por {_quien()}: "
                      f"{_huella_o_interrogante(blob_firma)}")
    if tx.escribir(ruta_lim, (json.dumps(limites, indent=2, sort_keys=True) + "\n").encode(), 0o644):
        cambios.append("límites")
    if cfg_inicial is not None and tx.escribir(
            ruta_cfg, (json.dumps(cfg_inicial, indent=2, sort_keys=True) + "\n").encode(), 0o644):
        cambios.append("configuración inicial (serie 0)")
    if nueva_ak is not None:
        tx.escribir(ruta_ak, nueva_ak, 0o600, dir_modo=0o700)
        cambios.append("authorized_keys")
    return cambios


def instalar_libre(raiz: str, clave_pub: str, ip: str, casa: str) -> list:
    """0.7.1, modo libre: solo la línea de la clave (sin `command=`) en `casa`/.ssh/authorized_keys. -> lo que cambió."""
    _ip_valida(ip)
    tipo_clave, blob_clave = _clave_publica(clave_pub, "--clave-pub")
    if not isinstance(casa, str) or not casa.startswith("/") or not of.ruta_ok(casa.rstrip("/") or "/x"):
        raise ErrorInstalacion(f"la carpeta de este usuario no es válida: {casa!r}")
    ruta_ak = os.path.join(raiz, casa.strip("/"), ".ssh", "authorized_keys")
    if os.path.islink(ruta_ak):
        raise ErrorInstalacion(f"{ruta_ak} es un enlace simbólico: no se escribe a través de él")
    nueva = _cambios_authorized_keys(ruta_ak, ip, tipo_clave, blob_clave, libre=True)
    if nueva is None:
        return []
    _Cambios().escribir(ruta_ak, nueva, 0o600, dir_modo=0o700)
    return ["authorized_keys"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="instalar_nodo.py", description=__doc__.split("\n", 1)[0])
    ap.add_argument("--nodo", help="nombre con el que la bóveda configura este nodo (configurar NODO)")
    ap.add_argument("--clave-pub", help="clave pública de la bóveda para el nodo (una línea)")
    ap.add_argument("--firmante-pub", default=None,
                    help="clave pública de firma de configuraciones (una línea). Opcional: se puede añadir después")
    ap.add_argument("--ip-boveda", help="IP desde la que se acepta la clave (from=)")
    ap.add_argument("--ct", help="CT de este nodo que la bóveda puede tocar (separados por coma), o «todos» (0.5: "
                                 "cualquier CT o VM del nodo menos los de --excluir)")
    ap.add_argument("--excluir", default="", help="CT o VM a los que la bóveda NO llega (separados por coma)")
    ap.add_argument("--raices", help="raíces de ruta de los CT (separadas por coma)")
    ap.add_argument("--raices-nodo", default="",
                    help="raíces de ruta del propio nodo (separadas por coma; vacío por defecto)")
    ap.add_argument("--reemplazar-firmante", metavar="FICHERO", default=None,
                    help="rotación: el firmante fijado pasa a ser SOLO la clave pública de FICHERO")
    ap.add_argument("--anadir-firmante", metavar="FICHERO", default=None,
                    help="rotación: la clave pública de FICHERO se suma al firmante fijado")
    ap.add_argument("--retirar-clave-ssh", metavar="HUELLA", default=None,
                    help="rotación: quita de authorized_keys de root las líneas de la clave con esa huella SHA256")
    ap.add_argument("--maquina", metavar="NOMBRE", default=None,
                    help="0.7.1: instala el receptor en esta máquina (sin Proxmox) con ese nombre")
    ap.add_argument("--libre", action="store_true",
                    help="0.7.1: modo libre, solo la clave (sin command=) en authorized_keys de este usuario")
    ap.add_argument("--ssh-usuario", default="",
                    help="0.7.3: usuarios (separados por coma) en cuyo authorized_keys la bóveda puede poner y quitar "
                         "SUS claves (líneas boveda:<secreto>); nada más de ese fichero")
    ap.add_argument("--kubernetes", default="", metavar="ESPACIOS",
                    help="0.15.0: con --maquina, los espacios de nombres (separados por coma, o «todos») cuyos Secret puede "
                         "leer y escribir la bóveda. Los del sistema (kube-*) no se pueden dar")
    ap.add_argument("--kubeconfig", default="", metavar="RUTA",
                    help="0.15.0: el kubeconfig de esta máquina (por defecto, el de k3s, rke2 o kubeadm)")
    ap.add_argument("--nivel", action="append", default=[], metavar="OBJ=NIVEL",
                    help="0.9.1: el nivel de la bóveda en un objetivo (nodo, local o un CT): lectura, secretos o root. "
                         "Va solo, sin las opciones de instalar")
    ap.add_argument("--passkey", action="append", default=[], metavar="DATOS",
                    help="0.9.2: registra una passkey (la orden de la web, Configuración › Firma). Va sola")
    ap.add_argument("--quitar-passkey", action="append", default=[], metavar="ID",
                    help="0.9.2: deja de aceptar la firma de esa passkey. Va sola")
    ap.add_argument("--raiz", default="/", help="prefijo de las rutas: solo para pruebas (sin él, root)")
    a = ap.parse_args(argv)
    if a.passkey or a.quitar_passkey:
        otras = (a.nodo, a.clave_pub, a.firmante_pub, a.ip_boveda, a.ct, a.raices, a.raices_nodo, a.reemplazar_firmante,
                 a.anadir_firmante, a.retirar_clave_ssh, a.maquina, a.ssh_usuario, a.nivel)
        if any(otras) or a.libre or a.excluir:
            print("instalar_nodo: --passkey y --quitar-passkey van solas", file=sys.stderr)
            return 2
        if a.raiz == "/" and os.geteuid() != 0:
            print("instalar_nodo: hay que ser root", file=sys.stderr)
            return 2
        try:
            cambios = cambiar_passkeys(a.raiz, a.passkey, a.quitar_passkey, registrar=_registrar_syslog)
        except ErrorInstalacion as e:
            print(f"instalar_nodo: {e}", file=sys.stderr)
            return 2
        print("instalar_nodo: " + ("passkeys: " + "; ".join(cambios) if cambios else "las passkeys ya estaban así"))
        return 0
    if a.nivel:
        otras = (a.nodo, a.clave_pub, a.firmante_pub, a.ip_boveda, a.ct, a.raices, a.raices_nodo, a.reemplazar_firmante,
                 a.anadir_firmante, a.retirar_clave_ssh, a.maquina, a.ssh_usuario)
        if any(otras) or a.libre or a.excluir:
            print("instalar_nodo: --nivel va solo", file=sys.stderr)
            return 2
        if a.raiz == "/" and os.geteuid() != 0:
            print("instalar_nodo: hay que ser root", file=sys.stderr)
            return 2
        try:
            cambios = cambiar_niveles(a.raiz, a.nivel, registrar=_registrar_syslog)
        except ErrorInstalacion as e:
            print(f"instalar_nodo: {e}", file=sys.stderr)
            return 2
        print("instalar_nodo: " + (f"niveles: {', '.join(cambios)}" if cambios else "los niveles ya estaban así"))
        return 0
    if a.libre or a.maquina is not None:
        return _main_maquina(a)
    if a.raiz == "/" and os.geteuid() != 0:
        print("instalar_nodo: hay que ser root en el nodo", file=sys.stderr)
        return 2
    rotacion = [m for m in (a.reemplazar_firmante, a.anadir_firmante, a.retirar_clave_ssh) if m is not None]
    if len(rotacion) > 1:
        print("instalar_nodo: --reemplazar-firmante, --anadir-firmante y --retirar-clave-ssh van de uno en uno",
              file=sys.stderr)
        return 2
    try:
        if rotacion:
            if a.firmante_pub is not None or a.nodo or a.clave_pub or a.ip_boveda or a.ct or a.raices or a.raices_nodo \
                    or a.ssh_usuario:
                print("instalar_nodo: las operaciones de rotación no se combinan con las de instalación",
                      file=sys.stderr)
                return 2
            if a.reemplazar_firmante is not None or a.anadir_firmante is not None:
                modo, fichero = (("reemplazar", a.reemplazar_firmante) if a.reemplazar_firmante is not None
                                 else ("anadir", a.anadir_firmante))
                cambios = cambiar_firmante(a.raiz, fichero, modo, registrar=_registrar_syslog)
                print("instalar_nodo: " + ("firmante cambiado" if cambios else "el firmante ya estaba así"))
                return 0
            n = retirar_clave_ssh(a.raiz, a.retirar_clave_ssh, registrar=_registrar_syslog)
            print(f"instalar_nodo: retiradas {n} línea(s) de la clave {a.retirar_clave_ssh}")
            return 0
        faltan = [nombre for nombre, valor in (("--nodo", a.nodo), ("--clave-pub", a.clave_pub),
                                                ("--ip-boveda", a.ip_boveda), ("--ct", a.ct),
                                                ("--raices", a.raices)) if valor is None]
        if faltan:
            print("instalar_nodo: faltan " + ", ".join(faltan), file=sys.stderr)
            return 2
        cts = "todos" if a.ct == "todos" else _lista(a.ct, "--ct", lambda c: bool(CT.fullmatch(c)))
        excluidos = _lista(a.excluir, "--excluir", lambda c: bool(re.fullmatch(r"[1-9][0-9]{0,8}", c)), vacia_ok=True)
        if cts == "todos" and not excluidos:
            # M3: con «todos», la bóveda llegaría a su propio CT si no se excluye. arranque-proxmox.sh siempre lo pasa.
            print("instalar_nodo: con --ct todos hace falta --excluir con el CT de la bóveda (al menos)",
                  file=sys.stderr)
            return 2
        raices = _lista(a.raices, "--raices", lambda r: of.raiz_valida(r, False))
        raices_nodo = _lista(a.raices_nodo, "--raices-nodo", lambda r: of.raiz_valida(r, True), vacia_ok=True)
        cambios = instalar(a.raiz, a.clave_pub, a.ip_boveda, cts, raices, nodo=a.nodo,
                           firmante_pub=a.firmante_pub, raices_nodo=raices_nodo, registrar=_registrar_syslog,
                           excluidos=excluidos, ssh_usuarios=_usuarios(a))
    except ErrorInstalacion as e:
        print(f"instalar_nodo: {e}", file=sys.stderr)
        return 2
    print("instalar_nodo: " + (f"cambió: {', '.join(cambios)}" if cambios else "ya estaba todo"))
    return 0


def _usuarios(a) -> list:
    return _lista(a.ssh_usuario, "--ssh-usuario", lambda u: bool(of.USUARIO_SSH.fullmatch(u)), vacia_ok=True)


def _main_maquina(a) -> int:
    """0.7.1: `--maquina` o `--libre` (los dos, del programa de alta de «Destinos»)."""
    otras = (a.nodo, a.ct, a.raices_nodo, a.reemplazar_firmante, a.anadir_firmante, a.retirar_clave_ssh)
    if (a.libre and a.maquina is not None) or any(otras) or a.excluir:
        print("instalar_nodo: --maquina y --libre van solos (con --clave-pub, --ip-boveda y, en --maquina, "
              "--firmante-pub y --raices)", file=sys.stderr)
        return 2
    try:
        if a.libre:
            if a.clave_pub is None or a.ip_boveda is None or a.raices or a.firmante_pub or a.ssh_usuario or a.kubernetes:
                print("instalar_nodo: --libre lleva --clave-pub y --ip-boveda, nada más", file=sys.stderr)
                return 2
            import pwd
            casa = pwd.getpwuid(os.getuid()).pw_dir
            cambios = instalar_libre(a.raiz, a.clave_pub, a.ip_boveda, casa)
        else:
            if a.raiz == "/" and os.geteuid() != 0:
                print("instalar_nodo: el receptor se instala como root (o usa el modo libre)", file=sys.stderr)
                return 2
            faltan = [n for n, v in (("--clave-pub", a.clave_pub), ("--firmante-pub", a.firmante_pub),
                                     ("--ip-boveda", a.ip_boveda),
                                     ("--raices", a.raices or a.kubernetes or None)) if v is None]
            if faltan:
                print("instalar_nodo: faltan " + ", ".join(faltan), file=sys.stderr)
                return 2
            raices = _lista(a.raices or "", "--raices", of.raiz_valida_maquina, vacia_ok=bool(a.kubernetes))
            cambios = instalar_maquina(a.raiz, a.clave_pub, a.ip_boveda, raices, nombre=a.maquina,
                                       firmante_pub=a.firmante_pub, registrar=_registrar_syslog,
                                       ssh_usuarios=_usuarios(a), kubernetes=_pedido_kubernetes(a))
    except ErrorInstalacion as e:
        print(f"instalar_nodo: {e}", file=sys.stderr)
        return 2
    print("instalar_nodo: " + (f"cambió: {', '.join(cambios)}" if cambios else "ya estaba todo"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
