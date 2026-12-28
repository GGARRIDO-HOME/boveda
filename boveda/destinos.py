"""Los destinos de la bóveda (0.7.1, docs/DESTINOS.md): máquinas a las que entra por SSH directo con su propia clave,
sin Proxmox. Lo escribe la web (página «Destinos») y lo lee el motor (boveda/conectores/elegir.py). Como
`nodos_conexion`, no importa nada del motor.

En el estado de la bóveda (`BOVEDA_ESTADO`):

  destinos.json                {"version": 1, "destinos": {"vps-web": {"host": "192.0.2.20", "puerto": 22,
                                                                     "usuario": "root", "modo": "restringido"}}}
  .ssh/known_hosts_destinos    la clave de servidor de cada destino, la que confirmó la persona
  destinos-altas.json          las altas preparadas y aún no usadas: por la huella de su código (nunca el código),
                               con su caducidad y la huella del programa que se enseñó

La clave con la que entra es la misma de los nodos (`.ssh/id_ed25519_nodos`): es la clave de la bóveda.

Dos modos (docs/DISENO-0.7.md):
  · restringido: en el destino, la orden forzada en modo `maquina` (boveda/conectores/orden_forzada.py) con sus
    límites y la configuración firmada; la clave solo puede pedir operaciones de la lista. Siempre como root.
  · libre: solo la clave, sin `command=`: quien la tenga tiene una shell de ese usuario. La web lo marca en rojo.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import secrets

from . import nodos_conexion as NC
from .conectores import orden_forzada as of

FICHERO = "destinos.json"
KNOWN_HOSTS = ".ssh/known_hosts_destinos"
ALTAS = "destinos-altas.json"
MODOS = ("restringido", "libre")
USUARIO = re.compile(r"^[a-z_][a-z0-9_-]{0,31}\Z")
VIDA_ALTA = 15 * 60
TOPE_ALTAS = 20


class ErrorDestinos(Exception):
    pass


def validar_nombre(nombre: str) -> str:
    nombre = (nombre or "").strip()
    # El de la orden forzada (of.NODO): el nombre viaja firmado en su configuración y en sus límites.
    if not of.NODO.fullmatch(nombre) or nombre in ("local", "nodo"):
        raise ErrorDestinos("el nombre del destino: minúsculas, cifras y guion, empezando por letra (p. ej. vps-web)")
    return nombre


def validar_host(host: str) -> str:
    try:
        return NC.validar_host(host)
    except NC.ErrorNodos:
        raise ErrorDestinos("la dirección del destino: una IP (192.0.2.20) o un nombre, sin espacios") from None


def validar_puerto(puerto) -> int:
    try:
        p = int(str(puerto).strip() or "22")
    except ValueError:
        raise ErrorDestinos("el puerto: un número de 1 a 65535") from None
    if not 1 <= p <= 65535:
        raise ErrorDestinos("el puerto: un número de 1 a 65535")
    return p


def validar_usuario(usuario: str, modo: str) -> str:
    usuario = (usuario or "root").strip()
    if not USUARIO.match(usuario):
        raise ErrorDestinos("el usuario: minúsculas, cifras, guion y guion bajo")
    if modo == "restringido" and usuario != "root":
        # La orden forzada escribe ficheros de servicios y les pone su dueño: corre como root (decisión de la 0.7).
        raise ErrorDestinos("en modo restringido se entra como root (el receptor escribe los ficheros de los servicios)")
    return usuario


def validar_modo(modo: str) -> str:
    if modo not in MODOS:
        raise ErrorDestinos("el modo es restringido o libre")
    return modo


def validar_ssh_usuarios(texto: str) -> list:
    """0.7.3: los usuarios cuyo authorized_keys podrá tocar la bóveda en ese destino (solo sus líneas boveda:*).
    Opcional: vacía, ninguno."""
    usuarios = sorted({u.strip() for u in re.split(r"[,\s]+", texto or "") if u.strip()})
    malos = [u for u in usuarios if not of.USUARIO_SSH.fullmatch(u)]
    if malos:
        raise ErrorDestinos(f"esos usuarios no valen ({', '.join(malos)}): nombres de usuario del sistema")
    return usuarios


def validar_espacios(texto: str):
    """0.15.0: los espacios de nombres de Kubernetes cuyos Secret podrá tocar la bóveda: «todos», una lista o ninguno."""
    espacios = sorted({e.strip() for e in re.split(r"[,\s]+", texto or "") if e.strip()})
    if espacios == ["todos"]:
        return "todos"
    malos = [e for e in espacios if not of.ESPACIO_KUBERNETES.fullmatch(e) or of.espacio_vetado(e) or e == "todos"]
    if malos:
        raise ErrorDestinos(f"esos espacios de nombres no valen ({', '.join(malos)}): nombres separados por comas, o «todos» "
                            "solo. Los del sistema (kube-…) no se pueden dar")
    return espacios


def validar_kubeconfig(texto: str) -> str:
    ruta = (texto or "").strip()
    if ruta and not of.ruta_ok(ruta):
        raise ErrorDestinos("el kubeconfig: una ruta absoluta de esa máquina (vacío: el de k3s)")
    return ruta


def validar_raices(texto: str, opcional: bool = False) -> list:
    raices = sorted({r.strip().rstrip("/") for r in re.split(r"[,\s]+", texto or "") if r.strip()})
    if not raices and not opcional:
        raise ErrorDestinos("hace falta al menos una carpeta donde estén los ficheros de los servicios (p. ej. /srv)")
    malas = [r for r in raices if not of.raiz_valida_maquina(r)]
    if malas:
        raise ErrorDestinos(f"esas carpetas no valen ({', '.join(malas)}): rutas absolutas que no sean del sistema "
                            "(/etc, /usr, /root… enteros no; /etc/postfix o /root/app sí)")
    return raices


# ── lo guardado ─────────────────────────────────────────────────────────────────────────────────────

def cargar(estado: pathlib.Path) -> dict:
    """{nombre: {"host", "puerto", "usuario", "modo"}}. Un fichero que no tiene la forma esperada falla cerrado."""
    ruta = pathlib.Path(estado) / FICHERO
    if not ruta.exists():
        return {}
    try:
        d = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ErrorDestinos(f"{FICHERO} no se puede leer") from None
    if not isinstance(d, dict) or d.get("version") != 1 or not isinstance(d.get("destinos"), dict):
        raise ErrorDestinos(f"{FICHERO} no tiene la forma esperada")
    salida = {}
    for nombre, x in d["destinos"].items():
        if not isinstance(x, dict) or set(x) != {"host", "puerto", "usuario", "modo"} \
                or isinstance(x["puerto"], bool) or not isinstance(x["puerto"], int):
            raise ErrorDestinos(f"{FICHERO}: el destino {nombre!r} no tiene la forma esperada")
        modo = validar_modo(x["modo"])
        salida[validar_nombre(nombre)] = {"host": validar_host(x["host"]), "puerto": validar_puerto(x["puerto"]),
                                          "usuario": validar_usuario(x["usuario"], modo), "modo": modo}
    return salida


def cargar_seguro(estado) -> dict:
    """Como `cargar`, pero vacío si no se puede leer (para enseñar nombres; el motor sí falla cerrado)."""
    try:
        return cargar(estado)
    except ErrorDestinos:
        return {}


def _known_hosts(estado: pathlib.Path) -> list:
    ruta = pathlib.Path(estado) / KNOWN_HOSTS
    return ruta.read_text(encoding="utf-8").splitlines() if ruta.exists() else []


def _guardar_todo(estado: pathlib.Path, destinos: dict, lineas: list) -> None:
    NC._escribir(pathlib.Path(estado) / KNOWN_HOSTS, "\n".join(lineas) + ("\n" if lineas else ""))
    NC._escribir(pathlib.Path(estado) / FICHERO,
                 json.dumps({"version": 1, "destinos": destinos}, indent=2, sort_keys=True) + "\n")


def _en_uso(destinos: dict, sin: str = "") -> set:
    """Las entradas de known_hosts («host» o «[host]:puerto») que usa algún destino (menos `sin`)."""
    return {NC._clave_known_hosts(d["host"], d["puerto"]) for n, d in destinos.items() if n != sin}


def choque_de_modo(destinos: dict, nombre: str, host: str, puerto: int, usuario: str, modo: str) -> str | None:
    """0.7.2 (ensayo real): la clave de la bóveda es una sola, y sshd aplica UNA línea por clave en el authorized_keys
    de un usuario. Dos destinos con la misma máquina y el mismo usuario y modos distintos se pisan: el alta del
    segundo cambia lo que puede hacer el primero (un «restringido» que pasa a dar una shell, o un «libre» que deja de
    funcionar). -> el nombre del destino con el que choca, o None."""
    for n, d in destinos.items():
        if n != nombre and d["host"] == host and d["puerto"] == puerto and d["usuario"] == usuario \
                and d["modo"] != modo:
            return n
    return None


def guardar(estado: pathlib.Path, nombre: str, *, host: str, puerto: int, usuario: str, modo: str, tipo: str,
            blob: str) -> None:
    """Da de alta (o vuelve a dar) un destino con la clave de servidor que confirmó la persona. Sustituye lo que
    hubiera de ese destino y de esa dirección en known_hosts; lo demás no se toca."""
    nombre, host, puerto = validar_nombre(nombre), validar_host(host), validar_puerto(puerto)
    modo = validar_modo(modo)
    usuario = validar_usuario(usuario, modo)
    if not NC.LINEA_CLAVE.match(f"{tipo} {blob}"):
        raise ErrorDestinos("la clave de servidor no tiene la forma esperada")
    try:
        NC.huella(blob)
    except NC.ErrorNodos as e:
        raise ErrorDestinos(str(e)) from None
    destinos = cargar(estado)
    otro = choque_de_modo(destinos, nombre, host, puerto, usuario, modo)
    if otro:
        raise ErrorDestinos(f"{usuario}@{host} ya es el destino {otro} en modo {destinos[otro]['modo']}: la misma clave "
                            f"no puede ser restringida y libre para el mismo usuario. Usa el mismo modo, u otro usuario.")
    anterior = destinos.get(nombre)
    destinos[nombre] = {"host": host, "puerto": puerto, "usuario": usuario, "modo": modo}
    quitar_de = {NC._clave_known_hosts(host, puerto)}
    if anterior:
        quitar_de.add(NC._clave_known_hosts(anterior["host"], anterior["puerto"]))
    quitar_de -= _en_uso(destinos, sin=nombre) - {NC._clave_known_hosts(host, puerto)}
    lineas = [x for x in _known_hosts(estado) if x.split(" ", 1)[0] not in quitar_de]
    lineas.append(f"{NC._clave_known_hosts(host, puerto)} {tipo} {blob}")
    _guardar_todo(estado, destinos, lineas)


def quitar(estado: pathlib.Path, nombre: str) -> dict | None:
    """Deja de usar un destino. -> lo que tenía guardado, o None si no estaba."""
    destinos = cargar(estado)
    d = destinos.pop(validar_nombre(nombre), None)
    if d is None:
        return None
    clave = NC._clave_known_hosts(d["host"], d["puerto"])
    if clave in _en_uso(destinos):
        clave = None                       # otro destino entra en la misma máquina: su clave de servidor se queda
    lineas = [x for x in _known_hosts(estado) if x.split(" ", 1)[0] != clave]
    _guardar_todo(estado, destinos, lineas)
    return d


def ocupados(estado: pathlib.Path) -> set:
    """Los nombres que ya son de un nodo conectado: un destino no puede llamarse igual (sus operaciones irían allí)."""
    try:
        return set(NC.cargar(estado))
    except NC.ErrorNodos:
        return set()


# ── las altas preparadas (código de un solo uso) ────────────────────────────────────────────────────

def _huella_codigo(codigo: str) -> str:
    return hashlib.sha256(codigo.encode("ascii", "replace")).hexdigest()


def _altas(estado: pathlib.Path, ahora: float) -> dict:
    try:
        d = json.loads((pathlib.Path(estado) / ALTAS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    return {h: a for h, a in d.items() if isinstance(a, dict) and isinstance(a.get("caduca"), (int, float))
            and a["caduca"] > ahora and re.fullmatch(r"[0-9a-f]{64}", h)}


def _guardar_altas(estado: pathlib.Path, altas: dict) -> None:
    NC._escribir(pathlib.Path(estado) / ALTAS, json.dumps(altas, indent=2, sort_keys=True) + "\n")


def preparar_alta(estado: pathlib.Path, ahora: float, *, nombre: str, host: str, puerto: int, usuario: str, modo: str,
                  raices: list, ip: str, sha: str, ssh_usuarios: list = (), espacios=(), kubeconfig: str = "") -> str:
    """Apunta un alta y devuelve su código (de un solo uso, caduca en VIDA_ALTA). Se guarda la huella del código, no el
    código. Una nueva para el mismo destino sustituye a la anterior."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha or ""):
        raise ErrorDestinos("la huella del programa no es válida")
    altas = {h: a for h, a in _altas(estado, ahora).items() if a.get("nombre") != nombre}
    if len(altas) >= TOPE_ALTAS:
        raise ErrorDestinos("hay demasiadas altas preparadas sin usar: espera a que caduquen (15 min)")
    codigo = secrets.token_urlsafe(24)
    altas[_huella_codigo(codigo)] = {"nombre": nombre, "host": host, "puerto": puerto, "usuario": usuario,
                                     "modo": modo, "raices": list(raices), "ip": ip, "sha": sha,
                                     "ssh_usuarios": list(ssh_usuarios), "kubeconfig": kubeconfig,
                                     "espacios": espacios if espacios == "todos" else list(espacios),
                                     "caduca": ahora + VIDA_ALTA}
    _guardar_altas(estado, altas)
    return codigo


def tomar_alta(estado: pathlib.Path, codigo: str, ahora: float) -> dict | None:
    """El alta de ese código, y la borra (un solo uso). None si no existe o caducó."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", codigo or ""):
        return None
    altas = _altas(estado, ahora)
    a = altas.pop(_huella_codigo(codigo), None)
    if a is not None:
        _guardar_altas(estado, altas)
    return a


def ip_hacia(host: str, puerto: int = 22) -> str:
    """La IP de esta máquina por la que sale el tráfico hacia `host` (la que verá el destino si no hay NAT por medio).
    Sin abrir sockets (la web no los abre: tests/test_web_seguridad.py): `getent ahosts` resuelve el nombre e
    `ip route get` dice la IP de salida, sin enviar nada. Vacío si no se sabe: la página deja escribirla a mano.
    `puerto` no cambia la ruta; se queda en la firma por quien la llama."""
    import ipaddress
    import subprocess
    del puerto
    try:
        try:
            destino = str(ipaddress.ip_address(host))
        except ValueError:
            r = subprocess.run(["getent", "ahosts", "--", host], capture_output=True, text=True, timeout=5)
            destino = r.stdout.split()[0] if r.returncode == 0 and r.stdout.split() else ""
            destino = str(ipaddress.ip_address(destino)) if destino else ""
        if not destino:
            return ""
        r = subprocess.run(["ip", "-o", "route", "get", destino], capture_output=True, text=True, timeout=5)
        if r.returncode != 0:
            return ""
        partes = r.stdout.split()
        ip = partes[partes.index("src") + 1] if "src" in partes[:-1] else ""
        return str(ipaddress.ip_address(ip)) if ip else ""
    except (OSError, ValueError, subprocess.SubprocessError, IndexError):
        return ""
